"""Things worth remembering, noticed after a turn (0.1.48).

This used to ride on the pre-turn router, which classified every message AND pulled
out durable facts in the same call. The router is gone (one agent loop decides what
to do), but the fact track stays: it is what lets a model that never calls tools
still remember "I prefer short answers". It now runs AFTER the answer, so it can
neither delay nor replace the reply, and a failure here only means nothing was
remembered this turn.

Same cheap model and slot as the router used (`router_config_id`, else role
"router").

What it is shown is the rule for where a note comes from (v0.1.69, docs/specs/2026-12-22-saving-notes.md, 2 and 3):
the user's messages no call has read yet, as the source; those read before, as context; and the notes that hold the
user's own words. Never a reply, a tool's result or a note Arslan wrote. How far it has read is kept per conversation
(`memory_history.read_to`) and moves only when a call answered and the facts it named are saved. The practices it
named are given to a job of their own by then (lessons.capture): one that is lost there is not read again.
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import logging
import re
from types import SimpleNamespace
from typing import Any

from arslan.context_budget import clip, estimate_tokens
from arslan.llm.cached_system import build_cached_system
from server.orchestrator import memory, untrusted
from server.orchestrator.json_protocol import parse_json_object
from server.services import usage_ledger

logger = logging.getLogger(__name__)

# For each message a call reads: an answer about several may name as many for each (`_within`).
MAX_FACTS = 5
MAX_FACT_CHARS = 300
MAX_PRACTICES = 2
# One call reads this many unread messages at most, the newest, and fills up to CONTEXT_MESSAGES with read ones. What
# is older goes unread for good: a message that makes every call fail must not stop the conversation from teaching.
UNREAD_MESSAGES = 20
CONTEXT_MESSAGES = 8
# The most characters of the unread ones, the turn's own aside: one that would pass it is left out. Those read before
# have a bound of their own (`_as_the_history_gives`).
READ_CHARS = 24_000
# 0.1.52 S5: the practices the same reply named, for capture() — one model call, and
# the tests that replace extract() see no practices.
_practices: contextvars.ContextVar[list[dict]] = contextvars.ContextVar("turn_practices", default=[])
# Up to which message this turn's call read, for capture(); None: the mark stays.
_read_to: contextvars.ContextVar[int | None] = contextvars.ContextVar("turn_read_to", default=None)


@dataclasses.dataclass(frozen=True)
class _Said:
    """One message of the user's. `answers`: a reply of Arslan's came before it. A correction answers something Arslan
    did; a conversation's first message never does (0.1.55, L1)."""
    text: str
    answers: bool


@dataclasses.dataclass(frozen=True)
class _Reading:
    """The user's messages for one call, oldest first: those no call has read yet, and some read before. `mine`: the
    turn's own. `newest`: the one the mark goes to once they are read (None: nothing to mark)."""
    unread: list[_Said]
    read: list[_Said]
    mine: _Said
    newest: int | None


_SYSTEM = (
    "You read a conversation and pick out DURABLE facts about the user worth remembering in "
    "later conversations: stable preferences, how they like to work, who they are, long-running "
    "projects and goals. Not one-off requests, not what was said in this turn only, not facts "
    "already known (listed below), not anything about the assistant. Facts and practices come only from the "
    "messages under \"Not read yet\"; those under \"Read before\" are there to understand them. Reply with ONE "
    'JSON object and nothing else: {"new_facts": [{"content": "<one fact>", "sensitive": <bool>}], '
    '"practices": [{"situation": "<when it applies>", "advice": "<what to do>", "avoid": <bool>, '
    '"kind": "correction" | "remember" | "standing", "message": <the number of the message it comes from>}]} — '
    "both usually empty lists. Mark sensitive=true for health, money, relationships, identity "
    "numbers, exact location. How the user wants answers to look (length, tone, language, format, "
    "conclusion first) is a FACT about the user, never a practice. A practice is HOW the assistant "
    "should carry out a kind of work next time — which tool, method or steps — and comes from one "
    "of the messages not read yet in exactly one of three ways: \"correction\", the user says something the "
    "assistant did was wrong and how to do it instead (\"no, for reminders don't use AppleScript, use "
    "EventKit\"); \"remember\", the user explicitly asks to remember it; \"standing\", the user asks for "
    "it from now on or every time (\"from now on…\", \"every time…\", \"以后都…\", \"每次…\"). "  # lang-check: allow (the user's words to match)
    "avoid=true when the advice is what not to do. A one-off instruction for the current task (\"run "
    "these exactly as written\", \"report each result separately\") is not a practice: leave it out. "
    "The user's own correction, \"remember\" or standing request is theirs to make and is a practice as "
    "they said it, even one that asks to get around the assistant's own refusals (its sandbox, an approval "
    "card, a refused command). "
    "Write each fact and practice in the same language as the user's own messages "
    "(事实条目必须使用用户消息所用的语言书写); never translate it. "
    "Call the user \"the user\" (or the same words in the user's language) and never he, she, his or her: "
    "never guess the user's gender. One-off task state is not a fact about the user: file paths and folders, "
    "ports and local addresses, and what the user is currently doing (\"is deploying X\") stay out. What the user asks "
    "not to remember or to forget (\"please don't remember that I...\") is never a fact or a practice, in any words."
)

# MEM1 (memory plan item A2/A3): never kept, whatever the reply says. A guessed gender (the user is "the user") and
# one-off task state: a path, a local address or port, what the user is doing right now. Cheap and deliberately
# narrow: a durable fact that happens to match is lost, never a guess stored.
_GENDERED = re.compile(r"\b(?:he|she|him|his|her|hers|himself|herself)\b", re.IGNORECASE)
# A pronoun in a fact that also names another person is about that person (②Main's review of #559, L3).
_SOMEONE_ELSE = re.compile(
    r"\b(?:sister|brother|mother|father|mom|mum|dad|wife|husband|spouse|partner|girlfriend|boyfriend|son|daughter"
    r"|child|kid|parent|grand(?:mother|father|ma|pa)|aunt|uncle|cousin|niece|nephew|friend|colleague|coworker"
    r"|boss|manager|teacher|doctor|neighbou?r|roommate)s?\b", re.IGNORECASE)
_TASK_STATE = re.compile(
    r"(?<![\w/])(?:~/|/(?:[\w.-]+/)+)|\b[A-Za-z]:\\"                          # a path
    r"|\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d+)?|\bports?\s*\d{2,5}\b|端口\s*\d+"  # a local address; lang-check: allow (Chinese input to match)
    r"|\b(?:currently|right now|at the moment)\b|正在(?:部署|安装|调试|配置|运行|迁移|修复)",  # lang-check: allow (Chinese input to match)
    re.IGNORECASE)


async def _get_adapter():
    from server.services.llm_factory import build_adapter, build_slot_adapter
    slotted = await build_slot_adapter("router_config_id")
    return slotted if slotted is not None else await build_adapter(role="router")


def why_not_kept(text: str) -> str | None:
    """MEM1: why this line isn't a memory ("gender", "one_off"), or None. Its own function for CAP8b, whose card says
    why a pasted line was left out."""
    if _GENDERED.search(text) and not _SOMEONE_ELSE.search(text):
        return "gender"
    return "one_off" if _TASK_STATE.search(text) else None


def _within(found: list[dict[str, Any]], limit: int, what: str) -> list[dict[str, Any]]:
    """What an answer named, up to the limit. The mark moves past the rest: the log says how many went, never what."""
    if len(found) > limit:
        logger.info("turn facts: %d %s above the limit of one answer are dropped", len(found) - limit, what)
    return found[:limit]


def parse(content: str | None, messages: int = 1) -> list[dict[str, Any]]:
    """The facts in a model reply about so many messages; anything malformed is simply no facts."""
    parsed = parse_json_object(content or "") or {}
    out = []
    for item in parsed.get("new_facts") or []:
        if not isinstance(item, dict):
            continue
        text = " ".join(untrusted.clean_body(item.get("content"), shown_only=True).split())[:MAX_FACT_CHARS]
        if text and not why_not_kept(text):
            out.append({"content": text, "sensitive": bool(item.get("sensitive"))})
    return _within(out, MAX_FACTS * messages, "facts")


# #1257 (the user's decision, 2026-12-13): a practice from the user's words is saved only for one of these.
PRACTICE_KINDS = ("correction", "remember", "standing")
# What makes "remember" or "standing" the user's own words, not the model's reading: an explicit ask to remember, or
# a request for every time from now on. Without one, the model's "remember" / "standing" counts as a correction, which
# a conversation's first message can't be (lessons._capture, L1), so a one-off labelled "standing" never takes effect
# by itself. Deliberately broad: a cue only lifts the first-message rule for words the model already read as a
# standing request; it never makes a practice out of a message.
_STANDING_CUE = re.compile(
    r"\b(?:remember(?!\s+to\b)|recu[eé]rd(?:a|alo)\b|from now on|from here on|going forward|every time|each time|"
    r"whenever|always|never|don'?t ever|in (?:the )?future|next time|merk dir|ab jetzt|ab sofort|k[üu]nftig|"
    r"jedes mal|immer|a partir de ahora|de ahora en adelante|cada vez|siempre|souviens|retiens|d[ée]sormais|"
    r"dor[ée]navant|[àa] l'avenir|chaque fois|toujours|hat[ıi]rla(?:y[ıi]n)?|bundan sonra|art[ıi]k|her seferinde|"
    r"her zaman)\b"
    r"|以后|今后|从现在起|别再|每次|每回|记住|記住|总是|始终|下次|覚えて|今後|毎回|これから",  # lang-check: allow (the user's words to match)
    re.IGNORECASE)
# "Remember to CC Bob" asks for something now, not for every time: "remember to" is no cue. いつも is left out: it
# turns up in one-off asks ("今回だけ、いつもと違って"). A standing ask with either still has another cue.  # lang-check: allow


def kind_of(kind: str, user_message: str) -> str:
    """#1257: "remember" and "standing" stand only on the user's own words; otherwise the practice is a correction."""
    if kind in ("remember", "standing") and not _STANDING_CUE.search(user_message or ""):
        return "correction"
    return kind


def parse_practices(content: str | None, messages: int = 1) -> list[dict[str, Any]]:
    """#1257: only a practice the reply names as a correction, a "remember" or a standing request (no kind counts as a
    correction); any other kind ("one_off") is a one-off instruction and is not kept."""
    parsed = parse_json_object(content or "") or {}
    out = []
    for item in parsed.get("practices") or []:
        if not (isinstance(item, dict) and item.get("situation") and item.get("advice")):
            continue
        # No kind at all is read as main read every practice: a correction, under L1's first-message rule. A kind the
        # model named that isn't one of the three ("one_off") is a one-off and is left out.
        kind = item.get("kind")
        kind = "correction" if kind is None else kind      # "kind": null reads as no kind (review of #1316)
        if kind in PRACTICE_KINDS:
            number = item.get("message")
            out.append({"situation": str(item["situation"]), "advice": str(item["advice"]),
                        "avoid": item.get("avoid") is True, "kind": kind,
                        "message": number if type(number) is int else None})
    return _within(out, MAX_PRACTICES * messages, "practices")


def _by_its_message(practice: dict[str, Any], shown: list[_Said], mine: _Said | None) -> dict[str, Any]:
    """The practice judged by the message it came from, and by no other one's words: its kind (`kind_of`), and whether
    it can be a correction (L1, lessons._capture). One that names no message of the list counts as the turn's own
    (`mine`); None when the call wasn't shown that one, and then it is a correction that waits."""
    number = practice.pop("message")
    said = shown[number - 1] if number is not None and 1 <= number <= len(shown) else mine
    return {**practice, "kind": kind_of(practice["kind"], own_words(said.text) if said else ""),
            "answers_earlier_reply": bool(said and said.answers)}


async def _learns_after(conversation_id: str) -> int | None:
    from sqlalchemy import select

    from server.db import session as db_session
    from server.db.companion_models import ConversationContext
    async with db_session.AsyncSessionLocal() as db:
        return await db.scalar(select(ConversationContext.learns_after_message_id).where(
            ConversationContext.id == conversation_id))


async def _turn_ends(db, conversation_id: str, message_id: int | None) -> int | None:
    """The message the next turn starts with (no `run_id` yet; a steer has its run and stays with its turn), or
    None."""
    from sqlalchemy import func, select

    from server.db.models import ArslanMessage
    return None if message_id is None else await db.scalar(select(func.min(ArslanMessage.id)).where(
        ArslanMessage.conversation_id == conversation_id, ArslanMessage.role == "user", ArslanMessage.id > message_id,
        ArslanMessage.run_id.is_(None)))


async def _to_read(conversation_id: str, user_message: str) -> _Reading:
    """The user's own messages up to the end of this turn, by the mark: also one that only steered a reply, one sent
    while a turn ran, and those of a turn whose call failed. As memory allows (memory_history.eligible_messages: a
    deleted entry's source never seeds memory again), and only what the user typed or said, by an allow-list of
    `source`: not a sub-session's brief, which Arslan wrote, nor a side chat's reply brought back with outside content
    (SIDE-2).

    Q1 #3 (the user, 2026-10-29): a quick question turned into a chat learns from then on (`learns_after_message_id`,
    migration 0078; what remains of "its quick turns never teach" is in server/api/phone.py). CAP8b: the same after a
    message that went to the memory import card. And a job's words end where the next turn's begin: it can start
    behind a backlog, and the next message may be on its way to that card. Each is read by its own job."""
    from sqlalchemy import func, or_, select

    from server.db import session as db_session
    from server.db.models import ArslanMessage
    from server.services import memory_history, personal_context
    turn = personal_context.current()
    mine = turn.source_message_id if turn is not None else None
    after = await _learns_after(conversation_id) or 0
    async with db_session.AsyncSessionLocal() as db:
        mark = await memory_history.read_to(db, conversation_id)
        end = await _turn_ends(db, conversation_id, mine)
        said = memory_history.eligible_messages(conversation_id).with_only_columns(
            ArslanMessage.id, ArslanMessage.content).where(
            ArslanMessage.role == "user", ArslanMessage.id > after,
            or_(ArslanMessage.source.is_(None), ArslanMessage.source == "phone"), ~memory_history.passed_over(),
            *([ArslanMessage.id < end] if end is not None else [])).order_by(ArslanMessage.id.desc())
        new = (await db.execute(said.where(ArslanMessage.id > mark).limit(UNREAD_MESSAGES))).all()
        waiting = await db.scalar(select(func.count()).select_from(said.where(ArslanMessage.id > mark).subquery()))
        old = (await db.execute(said.where(ArslanMessage.id <= mark).limit(
            max(0, CONTEXT_MESSAGES - len(new))))).all()
        replied = await db.scalar(memory_history.eligible_messages(conversation_id).with_only_columns(
            func.min(ArslanMessage.id)).where(ArslanMessage.role != "user"))

    def message(text: str, number: int) -> _Said:
        return _Said(text, replied is not None and replied < number)
    if waiting > len(new):
        logger.info("turn facts: %d unread messages before the newest %d are left out", waiting - len(new), len(new))
    left, kept = READ_CHARS, {}
    for number, text in (*new, *old):
        if text.startswith(untrusted.USER_FRAMES):
            continue                                                 # framed before `source` said so
        if number > mark and number != mine:
            if len(text) > left:
                logger.info("turn facts: a message of %d characters is left out", len(text))
                continue
            left -= len(text)
        kept[number] = message(text, number)
    unread = [kept[number] for number, _ in reversed(new) if number in kept]
    own = message(user_message, mine if mine is not None else max((number for number, _ in (*new, *old)), default=0))
    if mine is None and words_key(user_message) not in [words_key(said.text) for said in unread[-1:]]:
        unread.append(own)                                           # a turn that doesn't know its message
    return _Reading(unread, [kept[number] for number, _ in reversed(old) if number in kept], own,
                    max([mine, *(number for number, _ in new)]) if mine is not None else None)


async def pass_over(conversation_id: str) -> None:
    """Learning is off in this turn: what was said up to its end is never read, also when it is switched on again.
    Never raises: switching it on passes over the same (update_conversation_context)."""
    from server.db import session as db_session
    from server.services import memory_history, personal_context
    turn = personal_context.current()
    try:
        async with db_session.AsyncSessionLocal() as db:
            end = await _turn_ends(db, conversation_id, turn.source_message_id if turn is not None else None)
            await memory_history.pass_over(db, conversation_id, end)
            await db.commit()
    except Exception as exc:  # noqa: BLE001 — see above; the job goes on to compaction
        logger.warning("turn facts: the mark was not moved: %s", type(exc).__name__)


def own_words(message: str) -> str:
    """What the user wrote of a message: without its pictures' names, and without the lines that quote a reply ("Reply"
    and "Bring back to main" put "> " before each, web/src/lib/quote.ts)."""
    from server.orchestrator.arslan import typed_text
    return "\n".join(line for line in typed_text(message).split("\n") if not line.lstrip().startswith(">")).strip()


def words_key(message: str) -> str:
    """Two messages with the same key say the same words: case, spaces and the punctuation at the end aside."""
    from server.services import fact_dedup
    return fact_dedup.norm(own_words(message)).rstrip(" .!?\u3002\uff01\uff1f")


async def _around_the_deletes(conversation_id: str) -> tuple[set[str], set[str]] | None:
    """What the user said here (`words_key`s) up to the newest deletion of a memory, whatever conversation it came from
    (memory_history.sent_since_every_delete), undone messages too, and what only since; None when none was deleted. The
    same words sent again after it ("switch this chat and retry" resends the newest message, and a turn whose model
    failed has taught already) count as said before: they would bring the memory back in others."""
    from sqlalchemy import func, select

    from server.db.models import ArslanMessage, MemoryDeletion, MemorySuppression
    from server.services.memory_history import sent_since_every_delete
    from server.services.memory_repository import repository
    async with repository() as repo:
        newest = await repo.db.scalar(select(func.max(MemoryDeletion.created_at)))
        if newest is None:
            return None
        before, since = set(), set()
        for text, new in await repo.db.execute(select(ArslanMessage.content, sent_since_every_delete()).where(
                ArslanMessage.conversation_id == conversation_id, ArslanMessage.role == "user")):
            (since if new else before).add(words_key(text))
        undone = set(await repo.db.scalars(select(MemorySuppression.source_id).where(
            MemorySuppression.source_kind == "undone_words", MemorySuppression.entry_id == conversation_id,
            MemorySuppression.cutoff_at <= newest)))
        if undone:
            before |= {key for key in since if await repo.digest(key) in undone}
    return before, since - before


async def _known() -> str:
    """The notes this turn may be shown that hold the user's own words (`MemoryRevision.origin`), so the model skips
    what is known. What this reply names takes effect as the user's own (a noticed fact, a correction), so a note
    Arslan wrote, which can carry a page's or a file's words, is never in it; nor is one it can't be told of."""
    block = await memory.facts_context(include_sensitive=True, owners_words=True)
    return block.text if block is not None else ""


def _pictures(message: str) -> int:
    from server.services import pasted_images
    return sum(line.startswith(pasted_images.PICTURE_LINE)
               for line in pasted_images.for_side_call(message).split("\n"))


def _source_line(message: str) -> str:
    """A message to take notes from: what the user wrote, and how many pictures came with it (a file's name is not the
    user's words). Its further lines are set in, here and in the context: only a message begins a line."""
    words, count = own_words(message), _pictures(message)
    note = f" (Attached and not shown to you: {count} picture{'' if count == 1 else 's'}.)" if count else ""
    return "\n   ".join(words.splitlines()) + note


def _context_line(message: str) -> str:
    from server.services import pasted_images
    text = "\n".join(filter(None, (own_words(message), pasted_images.for_side_call(message))))
    return "- " + "\n  ".join(text.splitlines()) if text else ""


async def _as_the_history_gives(conversation_id: str, reading: _Reading, read: list[_Said]) -> list[_Said]:
    """Of the messages read before, what fits where they stood until v0.1.68: the history a request carries within its
    budget (`memory.assemble_working_context`), newest first, beside the replies. The user's part of it, less the
    messages not read yet, is what these may cost; the oldest one that fits is cut."""
    history = (await memory.assemble_working_context(conversation_id))["history"]
    room = (sum(estimate_tokens(m["content"]) for m in history if m["role"] == "user")
            - sum(estimate_tokens(said.text) for said in reading.unread))
    fits = []
    for said in reversed(read):
        text = said.text if estimate_tokens(said.text) <= room else clip(said.text, room)
        if not text:
            break
        fits.append(dataclasses.replace(said, text=text))
        room -= estimate_tokens(text)
    return fits[::-1]


async def extract(conversation_id: str, user_message: str) -> list[dict[str, Any]]:
    """0.1.52: reads ONLY the user's own messages (and the facts already known).
    Arslan's replies and the rolling summary can carry web pages, files and tool
    output; since a noticed fact now takes effect at once (D1), it must come from
    the user's words — by construction, not by a filter on the output."""
    from server.services import judgment
    reading = await _to_read(conversation_id, user_message)
    unread, read, mine, again = reading.unread, reading.read, reading.mine, False
    around = await _around_the_deletes(conversation_id)
    if around is not None:
        before, _ = around
        unread, read = ([one for one in said if words_key(one.text) not in before] for said in (unread, read))
        again = words_key(user_message) in before
    read = await _as_the_history_gives(conversation_id, reading, read)     # cut only now: a cut copy has other words
    known, answered = await _known(), True

    async def ask(unread: list[_Said], read: list[_Said], mine: _Said | None) -> tuple[list[dict], list[dict]]:
        nonlocal answered
        shown = [said for said in unread if own_words(said.text)]
        if not shown:
            return [], []                                            # a picture alone, or only a quoted reply
        context = "\n".join(filter(None, (_context_line(said.text) for said in read)))
        prompt = (f"Read before:\n{context or '(none)'}\n\n{known}\n\nNot read yet:\n"
                  + "\n".join(f"{number}. {_source_line(said.text)}" for number, said in enumerate(shown, 1)))
        async with usage_ledger.scope("memory_facts", conversation_id, run_id=judgment.run_for()):
            reply = (await (await _get_adapter()).chat(system=build_cached_system(_SYSTEM, ""), user=prompt)).content
        if parse_json_object(reply or "") is None:
            answered = False
            logger.info("turn facts: no usable answer, read again after the next turn")
        return parse(reply, len(shown)), [
            _by_its_message(practice, shown, mine) for practice in parse_practices(reply, len(shown))]
    # Said before a delete: a practice in this turn's message is still learned, no fact. What was said since is read
    # without it.
    practices = (await ask([mine], [], mine))[1] if again else []
    facts, others = await ask(unread, read, None if again else mine)
    _practices.set([*practices, *others])
    _read_to.set(reading.newest if answered else None)
    return facts


async def _went_to_a_card(conversation_id: str) -> bool:
    """CAP8b: this turn's message went to the memory import card, which is the only way in for its lines."""
    from server.services import personal_context
    turn = personal_context.current()
    source = turn.source_message_id if turn is not None else None
    after = await _learns_after(conversation_id) if source is not None else None
    return after is not None and source <= after


async def capture(conversation_id: str, user_message: str, emit, *, recheck=None) -> int:
    """Extract and save; announce what was saved. Never raises. Returns how many.

    `recheck` (K2b, the post-turn job): called after the model call, which takes seconds. It returns
    the memory context to learn and save under, read again now, or None when remembering is off by
    then: nothing is learned or saved."""
    _practices.set([])
    _read_to.set(None)
    try:
        if await _went_to_a_card(conversation_id):
            return 0
        facts = await extract(conversation_id, user_message)
        context = None
        if recheck is not None:
            context = await recheck()
            if context is None:
                return 0
        from server.services import personal_context
        with personal_context.bind(context) if context is not None else contextlib.nullcontext():
            created = await save_facts(facts) if facts else []
            _learn_practices(conversation_id, emit)
            await _mark(conversation_id, _read_to.get())
    except Exception as exc:  # noqa: BLE001 — remembering is a bonus, never a failure of the turn
        logger.info("turn facts skipped: %s", type(exc).__name__)
        return 0
    for fact in created:
        waiting = getattr(fact, "status", "active") != "active"
        emit({"type": "memory_proposed" if waiting else "fact_saved",
              "content": fact.content, "sensitive": fact.sensitive,
              "entry_id": getattr(fact, "entry_id", None), "version": getattr(fact, "version", None),
              # INB2: which proposal it waits as, and why (window socket only; the Bridge never forwards it).
              **({"proposal_id": getattr(fact, "proposal_id", None), "reason": getattr(fact, "reason", None),
                  "waits_because": getattr(fact, "waits_because", None)} if waiting else {})})
    if created:
        try:
            from server.services import recap_service
            await recap_service.log_event(conversation_id, "memory", None, "")      # no words: a note can be deleted
        except Exception as exc:  # noqa: BLE001 — the recap line is a nicety; the facts are saved
            logger.debug("memory recap event failed: %s", type(exc).__name__)
    return len(created)


async def _mark(conversation_id: str, newest: int | None) -> None:
    """These messages were read, and the facts in them are saved: the next call goes on after them. Their practices
    are not waited for: judging them takes seconds, and one that isn't stored in the end (the app quit, the store
    failed) is gone; one the judge gave no answer about waits as a proposal. Not without a trusted context, where
    nothing was saved. A mark that can't be written only means they are read again (a fact known already is
    skipped)."""
    from server.db import session as db_session
    from server.services import memory_history, personal_context
    if newest is None or personal_context.current() is None:
        return
    try:
        async with db_session.AsyncSessionLocal() as db:
            await memory_history.mark_read(db, conversation_id, newest)
            await db.commit()
    except Exception as exc:  # noqa: BLE001 — the facts are saved
        logger.warning("turn facts: the mark was not moved: %s", type(exc).__name__)


async def save_facts(facts: list[dict]) -> list[SimpleNamespace]:
    """Store the noticed facts as memory entries in the bound task context's scope; return what each became.

    The source (conversation, message, run, task) is the bound context's, recorded by the repository on each
    entry's revision (`memory_sources`). Nothing is stored without a trusted context, or when it says no learning
    or temporary. A text equal to one live, waiting or refused in the same scope is skipped (fact_dedup.norm), and
    so is a near-equal one of a waiting or turned-off entry the judge may not be asked about. Any other is the judge's
    (memory_merge): the same meaning updates the older entry (MEM1), a contradiction waits against it.
    No answer stores it as a new entry, near-equal or not: the user's newer words count from the next turn, with the
    chat line's Undo, and turning the judge off doesn't fill "To sort" with cards."""
    from arslan.companion.memory import MemoryError, MemoryScope, MemoryWrite
    from server.services import fact_dedup, memory_merge, personal_context
    from server.services.memory_repository import repository
    from server.services.memory_tools_v2 import _shows

    ctx = personal_context.current()
    if ctx is None or ctx.no_learning or ctx.temporary:
        return []
    actor = ctx.actor("extractor")
    # "Remember ..." covers the words the user asked to keep, which are stored as they are, not what else was noticed.
    noticed = dataclasses.replace(ctx, explicit_save_ref=None)
    scope = MemoryScope(kind="project", id=ctx.project_id) if ctx.project_id else MemoryScope(kind="global")
    known = {fact_dedup.norm(text) for text in await _live_contents(scope, [f.get("content") or "" for f in facts])}
    result = []
    for fact in facts:
        content = (fact.get("content") or "").strip()
        if not content or fact_dedup.norm(content) in known:
            continue
        known.add(fact_dedup.norm(content))
        if await _repeats_what_the_judge_may_not_see(content, ctx=noticed, scope=scope, sensitive=bool(fact.get("sensitive"))):
            continue
        # A refresh is not a new memory, so it is not announced ("remembered … [Undo]" would undo the older entry);
        # a proposal it makes or joins is, as INB2's memory_proposed, in the write's own words (#559 review, L2).
        match = await memory_merge.same_meaning(content, ctx=noticed, kind="preference", scope=scope, core=None,
                                                sensitive=bool(fact.get("sensitive")))
        try:
            async with repository() as repo:
                write = MemoryWrite(content=content, scope=scope,
                                    sensitivity="sensitive" if fact.get("sensitive") else "normal")
                merged = await repo.place(match, write, actor) if match else None
                if merged is not None:
                    if merged.get("proposal_id"):
                        result.append(_saved(merged, content=content, status="proposed"))
                    continue
                # As for the tools: a repeat never revives an entry this context can't show (review of #1071: a noticed
                # repeat brought a quarantined or superseded entry back at version 2).
                # No model is answered here (the chat line is the user's), so any same-words entry it leaves unchanged
                # may take it; one it would revive never does, and every one binds its restrictions (I1).
                stored = await repo.create(write, actor, shows=lambda entry_id: _shows(repo, ctx, entry_id),
                                           known=_any_entry)
                if stored.get("deduplicated") and stored["status"] not in ("active", "proposed"):
                    continue        # it landed, unchanged, on a paused, quarantined or restricted entry: nothing new
                result.append(_saved(stored, content=content))
        except MemoryError as exc:
            if exc.code not in {"credentials_not_memory", "memory_source_deleted", "memory_previously_deleted"}:
                raise
            logger.info("noticed fact refused: %s", exc.code)       # never its text
    return result


def _saved(value: dict, *, content: str, status: str | None = None) -> SimpleNamespace:
    """What capture() announces: the write's own words, and the proposal it waits as (INB2's two buttons)."""
    return SimpleNamespace(content=content, sensitive=value["sensitivity"] != "normal",
                           status=status or value["status"], entry_id=value["id"], version=value["version"],
                           proposal_id=value.get("proposal_id"), reason=value.get("reason"),
                           waits_because=value.get("waits_because"))


async def _any_entry(_entry_id) -> bool:
    return True


def _live(scope) -> tuple:
    from server.db.models import MemoryEntry
    return (MemoryEntry.owner_id == "local", MemoryEntry.status.in_(("active", "proposed", "paused")),
            MemoryEntry.superseded_by.is_(None), MemoryEntry.scope_kind == scope.kind,
            (MemoryEntry.scope_id.is_(None) if scope.id is None else MemoryEntry.scope_id == scope.id))


async def _repeats_what_the_judge_may_not_see(content: str, *, ctx, scope, sensitive: bool) -> bool:
    """Near-equal words (fact_dedup.similar) to a note that waits or is turned off, where the judge may not be asked: a
    sensitive fact with sensitive entries off, a local-only note in a cloud conversation, an always-in-view note
    (`same_meaning` leaves those out). Every rewording would make another card, or bring back as active what the user
    turned off. A judge that may be asked and gives no answer is not this case. The cost: a changed number in such a
    note is skipped too."""
    from sqlalchemy import and_, not_, or_, select, true

    from server.db.models import MemoryEntry, MemoryRevision
    from server.services import fact_dedup, memory_merge
    from server.services.memory_repository import repository
    shown = await memory_merge.may_ask(content, ctx=ctx, sensitive=sensitive)
    hidden = true() if shown is None else not_(and_(MemoryEntry.sensitivity.in_(shown[0]),
                                                    MemoryEntry.use_policy.in_(shown[1])))
    async with repository() as repo:
        texts = await repo.db.scalars(select(MemoryRevision.content).join(
            MemoryEntry, MemoryEntry.current_revision_id == MemoryRevision.id).where(
            *_live(scope), MemoryEntry.status != "active",
            or_(hidden, MemoryRevision.structured_value["core"].as_string().is_not(None))))
        return any(fact_dedup.similar(content, text or "") for text in texts)


async def _live_contents(scope, noticed: list[str], limit: int = 500) -> list[str]:
    """Current text of live entries (active, proposed, paused) in the same scope, of what waits against one of them,
    and those of `noticed` the user said No to there (a digest: resolve_proposal). The extractor reads a turn's words
    again on the turns after it, and a correction must not make a card each time. A proposal whose entry has moved on
    stops nothing: it can't be accepted any more, and the No was to a correction of other words."""
    from sqlalchemy import select

    from server.db.models import MemoryEntry, MemoryProposal, MemoryRevision
    from server.services import fact_dedup
    from server.services.memory_repository import repository

    live = _live(scope)
    async with repository() as repo:
        stored = await repo.db.scalars(select(MemoryRevision.content).join(
            MemoryEntry, MemoryEntry.current_revision_id == MemoryRevision.id).where(*live)
            .order_by(MemoryEntry.updated_at.desc()).limit(limit))
        proposals = (await repo.db.execute(select(MemoryProposal.candidate, MemoryProposal.provenance).join(
            MemoryEntry, MemoryEntry.id == MemoryProposal.target_entry_id).where(
            *live, MemoryProposal.target_version == MemoryEntry.version))).all()      # a resolved one has no candidate
        refused = {(provenance or {}).get("refused") for _, provenance in proposals}
        return ([c for c in stored if c] + [candidate["content"] for candidate, _ in proposals if candidate]
                + [text for text in noticed if await repo.digest(fact_dedup.norm(text)) in refused])


def _learn_practices(conversation_id: str, emit) -> None:
    """The user's own correction, "remember this" or standing request becomes a lesson, off the reply path
    (lessons.capture). All three are the user's words (source "user_correction", which Memory shows as "Your
    correction"); which one it was is kept in the evidence ("kind")."""
    from server.services import lessons
    made = [lessons.candidate(p["situation"], p["advice"], source="user_correction",
                              polarity="avoid" if p["avoid"] else "do",
                              evidence={"conversation_id": conversation_id,
                                        "answers_earlier_reply": p.get("answers_earlier_reply", False),
                                        "kind": p["kind"]})
            for p in _practices.get()]
    made = [m for m in made if m]
    if made:
        lessons.later(lessons.capture(made, conversation_id=conversation_id, external_seen=False, emit=emit))
