"""The words of the materials, and finding a passage by them: one way for every language, model or build.

A passage and a question are cut by the same rules. Full-width letters count as ordinary ones, accents and case not at
all. Chinese has no spaces, so a run of it is taken in pairs of neighbouring characters; Japanese the same, its katakana
words whole and its bare hiragana (endings and particles) not at all. SQLite's own `trigram` tokenizer (used for the
search over conversations) can't be used here: it finds nothing by two characters, which most Chinese words have.

The index (migration 0117) is `knowledge_words`, one row per passage. A passage without a row isn't indexed yet, and that
is the only record of it: `complete` adds what is missing, whoever left it out (the update, a restored backup, a quit in
the middle), and a search calls it first."""
from __future__ import annotations

import asyncio
import logging
import math
import re

from sqlalchemy import bindparam
from sqlalchemy import text as sql

from arslan.companion import memory_relevance
from server.db import session as db_session

logger = logging.getLogger(__name__)

_HAN, _HIRAGANA, _KATAKANA = "\u3005\u3400-\u9fff\uf900-\ufaff", "\u3041-\u309f", "\u30a1-\u30fa\u30fc-\u30ff"
_RUN = re.compile(f"[{_HAN}{_HIRAGANA}]+|[{_KATAKANA}]+|[^\\W_{_HAN}{_HIRAGANA}{_KATAKANA}]+")
_IS_HAN = re.compile(f"[{_HAN}]")
_IS_HIRAGANA = re.compile(f"[{_HIRAGANA}]")

#: Characters that only join words in a Chinese or Japanese sentence: no pair is taken across one.
_JOINS = memory_relevance._normalize("的了吗呢吧啊呀嘛么我你您他她它们这那哪是在有和与就都也很太还又给把被让会能要想请个はがのをにでとへも")

#: Words said in any conversation, whatever it is about: a passage that shares only these answers nothing. The memory
#: search's own list, without the words that name something in a document ("work", "content"), and what else people say
#: to an assistant.
#: A change here, or to SHARE, ENOUGH or NEAR_BEST below, is judged on questions that weren't used to choose it, and that
#: number is the one reported. Each such change adds new unseen questions to evals/material_search; none moves from there
#: into the set the rules are tuned on. The list doesn't grow by complaint.
_EVERYDAY = (memory_relevance._STOP - frozenset(memory_relevance._normalize(
    "work task tasks tarea tareas tache taches aufgabe aufgaben 任务 内容 工作").split())) | frozenset(memory_relevance._normalize(
    "thanks thank ok okay hello hi hey bye goodbye welcome sorry fine nope yeah yep sure cool wow haha oops hmm "
    "no again more less very really just now then than so if there here also too some any anyway maybe perhaps all each every other others last "
    "same able such good great nice well long longer short shorter ahead far away around made making makes doing done got gets get give given gives go goes "
    "going gone come comes coming say says said see look looks think know knows mean means meant like let lets try works sound sounds "
    "many much few little big small whose after before since until between over under out up down off back still only even ever never always "
    "often day days today tomorrow yesterday thing things way lot kind right stop continue explain simple simply simpler happen happens "
    "happened ask asks asked asking name names called show shows them these three four five six seven eight nine ten problem idea "
    "question questions answer answers word words sentence text part "
    "gracias merci danke vale bueno bien gut si oui ja nein hola bonjour hallo "
    "什么 怎么 怎样 多少 多久 多长 多大 多高 多远 为什 为啥 为何 如何 哪里 哪个 哪些 什麼 怎麼 "  # what, how, how much, why, where, which
    "时候 时间 今天 昨天 明天 最近 刚才 以后 以前 之后 之前 几个 几天 几年 几月 几点 "  # when, today, before, how many days
    "一些 一样 一下 一点 有点 点儿 一种 一遍 一句 句话 换个 最大 最小 等于 "  # some, a little, once, one sentence, equals
    "不能 不会 没有 不对 不错 不用 不要 不过 不好 不起 对不 没关 没问 "  # can't, not, never mind, no problem
    "可能 应该 如果 因为 所以 但是 然后 已经 一直 还是 或者 以及 其实 真的 非常 特别 比较 "  # maybe, if, because, really, very
    "知道 觉得 告诉 问题 东西 事情 意思 方法 办法 方便 清楚 明白 了解 "  # know, tell, question, thing, meaning, way
    "短一 长一 改一 改成 等一 想想 看看 "  # a bit shorter, change it, wait, let me think
    "谢谢 謝謝 好的 很好 继续 抱歉 辛苦 哈哈 嘿嘿 好听 "  # thanks, fine, go on, sorry
    "上面 下面 这里 那里 这样 那样 那么 这么 再来 来一 起来 下来 出来 上来 过来 回来 "  # above, here, such, come back
    "お願 願い 良い 思い 思う 言う 教え 下さ 少し 何で 何時 何曜 今日 明日 昨日 続け "  # Japanese: please, good, think, say, when
    "行 好 对 是 嗯 不 来 去 哦 噢 喂 嘿").split())  # alone: all right, yes, no, hey

ASKED = 64                #: words looked up at each end of a long text, so that one pasted whole costs no more
BATCH = 200               #: passages indexed per transaction: other writers get their turn, and a quit loses at most these
#: (A change to the three numbers below: see the rule at `_EVERYDAY`.)
#: A turn's own message brings a passage only when it shares a fair part of what was said (`find`): this share of the
#: message's words, weighed by how rare they are, or of `ENOUGH` words found nowhere when the message says more than that.
SHARE, ENOUGH = 0.4, 3.5
#: And of what fits, only what fits at least half as well as the best.
NEAR_BEST = 0.5


def _runs(value: str) -> list[str]:
    return _RUN.findall(memory_relevance._normalize(value))


def index_words(value: str) -> str:
    """A passage as the index holds it. Each pair of a run, and its last character alone, so that a question of one
    character finds it as the start of a pair."""
    out: list[str] = []
    for run in _runs(value):
        if _IS_HAN.search(run):
            out += (run[i:i + 2] for i in range(len(run)) if _IS_HAN.search(run[i:i + 2]))
        elif not _IS_HIRAGANA.match(run):
            out.append(run)
    return " ".join(out)


def asked_words(value: str, *, everyday: bool = False) -> dict[str, float]:
    """The words a question is looked up by, with what each counts: a pair of characters half a word, since two pairs are
    about one word. `everyday`: with the words said in any conversation and the numbers up to 99."""
    out: dict[str, float] = {}
    for run in _runs(value):
        if _IS_HAN.search(run):
            parts = [run] if everyday else re.split(f"[{_JOINS}]", run)
            pairs = [part[i:i + 2] for part in parts for i in range(len(part) - 1) if _IS_HAN.search(part[i:i + 2])]
            for pair in pairs:
                if everyday or pair not in _EVERYDAY:
                    out.setdefault(pair, 0.5)
            if len(run) == 1 and (everyday or run not in _EVERYDAY and run not in _JOINS):
                out.setdefault(run, 1.0)
        elif not _IS_HIRAGANA.match(run) and (
                everyday or len(run) > 1 and run not in _EVERYDAY and not re.fullmatch(r"\d\d", run)):
            out.setdefault(run, 1.0)
    if len(out) > 2 * ASKED:
        words = list(out)
        out = {word: out[word] for word in words[:ASKED] + words[-ASKED:]}
    return out


def _bound(statement: str, params: dict):
    return sql(statement).bindparams(*(bindparam(name, expanding=True) for name, value in params.items()
                                       if isinstance(value, list)))


_MISSING = "FROM knowledge_chunks c WHERE NOT EXISTS (SELECT 1 FROM knowledge_words w WHERE w.rowid = c.id)"


async def complete(*, pause: float = 0) -> int:
    """Every stored passage is in the index when this returns; how many were added. `pause`: after each batch, so that
    others who write get their turn (one that waits asks again every 0.1 s, and gives up after 5 s).

    Each batch is read and written in one transaction that holds the write lock from its start: a passage deleted or
    indexed meanwhile by someone else is seen, so none comes in twice and none that is gone comes back."""
    added = 0
    while True:
        async with db_session.AsyncSessionLocal() as db:
            if await db.scalar(sql(f"SELECT 1 {_MISSING} LIMIT 1")) is None:
                return added
            await db.rollback()
            await db.execute(sql("BEGIN IMMEDIATE"))
            rows = (await db.execute(sql(f"SELECT c.id, c.text {_MISSING} LIMIT {BATCH}"))).all()
            for identity, passage in rows:
                await db.execute(sql("INSERT INTO knowledge_words (rowid, words) VALUES (:id, :words)"),
                                 {"id": identity, "words": index_words(passage or "")})
            await db.commit()
        added += len(rows)
        await asyncio.sleep(pause)


_filling: asyncio.Task | None = None


async def _fill() -> None:
    try:
        if added := await complete(pause=0.11):
            logger.info("the materials' index was filled: %d passage(s)", added)
    except Exception as exc:  # noqa: BLE001 — a search fills it itself, and says so when it can't
        logger.warning("the materials' index was not filled at start (a search does it): %s", exc)


def start() -> None:
    global _filling
    _filling = asyncio.create_task(_fill())


async def stop() -> None:
    global _filling
    if _filling is not None:
        _filling.cancel()
        await asyncio.gather(_filling, return_exceptions=True)
        _filling = None


async def find(query: str, where: str, params: dict, *, limit: int, share: float = 0.0, near_best: float = 0.0,
               everyday: bool = False) -> list[tuple[int, str, str, int | None, int | None]]:
    """The passages (id, source, text, collection, expert) of the scope `where` that hold words of the query, best first.
    A word counts the more the fewer passages of the scope hold it. `share` and `near_best` leave out what fits less."""
    words = asked_words(query, everyday=everyday)
    if not words:
        return []
    await complete()
    # one character stands in the index as the start of a pair
    terms = [f'"{word}"' + ("*" if len(word) == 1 and _IS_HAN.match(word) else "") for word in words]
    look = " UNION ALL ".join(
        f"SELECT {at}, kc.id FROM knowledge_words JOIN knowledge_chunks kc ON kc.id = knowledge_words.rowid "
        f"WHERE knowledge_words MATCH :word_{at} AND {where}" for at in range(len(terms)))
    async with db_session.AsyncSessionLocal() as db:
        size = await db.scalar(_bound(f"SELECT COUNT(*) FROM knowledge_chunks kc WHERE {where}", params), params)
        found = (await db.execute(_bound(look, params), {**params, **{f"word_{at}": term for at, term in enumerate(terms)}})).all()
        held: dict[int, list[int]] = {}
        for at, identity in found:
            held.setdefault(at, []).append(identity)
        size = max(size or 0, 50)                          # in a handful of passages a word's count says nothing yet
        rarest = math.log(1 + 2 * size)                    # what a word counts that no passage holds
        said, scores = 0.0, {}
        for at, (word, weight) in enumerate(words.items()):
            if at not in held:
                # a pair nobody holds is mostly two halves of neighbouring words, and says little about the question
                said += rarest * (weight / 4 if weight < 1 else weight)
                continue
            counts = weight * math.log(1 + size / len(held[at]))
            said += counts
            for identity in held[at]:
                scores[identity] = scores.get(identity, 0.0) + counts
        best = max(scores.values(), default=0.0)
        least = max(share * min(said, ENOUGH * rarest), near_best * best)
        order = sorted((identity for identity, score in scores.items() if score >= least),
                       key=lambda identity: (-scores[identity], identity))[:limit]
        if not order:
            return []
        rows = {row[0]: tuple(row) for row in (await db.execute(_bound(
            "SELECT kc.id, kc.source, kc.text, kc.collection_id, kc.spawn_id FROM knowledge_chunks kc "
            f"WHERE kc.id IN :ids AND {where}", {**params, "ids": order}), {**params, "ids": order})).all()}
    return [rows[identity] for identity in order if identity in rows]
