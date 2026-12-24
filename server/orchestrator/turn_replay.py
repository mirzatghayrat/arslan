"""T1b (2026-12-12): earlier turns replayed natively, byte for byte, to the model that ran them.

Claude Code sends a conversation append-only: each request starts with the previous one, so the prompt cache reads
everything already sent. Arslan's history replays an earlier turn as text (its reply and its tool results,
turn_tools.results), which differs from the turn as Claude saw it, so the first request of every new turn wrote the
previous turn's results to the cache again (about 1.5x a mainstream agent's input cost, measured on a synthetic task).

So each answer also stores its turn's messages as the provider got them (`capture`: the neutral trajectory from the
turn's request on, tool calls and results, kept status blocks, the continuation blocks K1 replays verbatim, and the
reply), in arslan_messages.native_turn (0108). The next turn sends them in place of the text replay when it runs on
the same endpoint, model and key (`endpoint_fingerprint`, as K1's continuation) and the native protocol (`expand`), so
its first request starts with the previous turn's last request.

An earlier request carries its turn context: the memory entries, knowledge chunks, practices (lessons), project card,
folder rules and rolling summary it was shown, as Claude Code's earlier turns carry their system reminders. So a turn
also stores its receipt (`turn_receipt`: ids, versions and hashes of what it carried, never their text), and goes
natively only while that receipt is current (`current`): each memory entry still shown in this turn's scope at the
same version and text (expired, past review, a sensitivity or policy tightened, paused, deleted: not current), each
chunk with the same id and text in this project, each practice still active with the same text, the same card and
rules as this turn's, the summary still there. Anything else, or a memory write the receipt doesn't hold, changes
nothing. A turn not current goes as text, which never carries its turn context. Deleting a memory erases the stored
messages of every turn whose receipt holds it, at rest (`forget`).

Text replay, too, for: another model or endpoint, a turn compacted away (memory.maybe_compact drops the stored
messages), one the history's budget cut. Not stored at all, for named risks: a turn with a picture (pictures are not
stored with a turn); one with screen results, or results that carry memory or other conversations (turn_tools._carried:
never stored); one past the result caps (turn_tools.STORED_RESULT_CHARS a result, STORED_TURN_CHARS a turn: the stored
copy must be exactly what was sent); one with a credential in a call or a result (the K2 credential screen); a reply
the host added to (arslan.py).

Claude on its native path, where the API clears old tool results itself (model_step._server_trims), and an
OpenAI-compatible endpoint on the native protocol (DeepSeek and OpenAI cache by byte-identical prefix too; measured at
1.84x an append-only reference on text replay). There the step's status rides on the request's last message and is
never stored (agent_status.attach), so the next turn's first request repeats the last request up to that message; and
near the window the turn's own trimming (K4a) edits earlier messages, as compaction does.
"""
from __future__ import annotations

import copy
import hashlib
import json

from arslan.llm import trajectory

VERSION = 2
PROTOCOL = "anthropic"
#: The tags `memory.assemble_working_context` puts on a turn's history messages that can be replayed natively: the
#: first carries the stored messages, the rest of that turn's messages are marked as replaced with it.
NATIVE, TAIL = "_native_turn", "_native_tail"
#: A whole turn's stored messages, at most (thinking blocks and tool inputs count, not only results).
MAX_JSON_CHARS = 400_000


def _hash(*parts) -> str:
    raw = "\x00".join("" if part is None else str(part) for part in parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _provider_target(adapter) -> tuple[str, str] | None:
    """(protocol, endpoint fingerprint) of an adapter that replays natively, else None: Claude where the API clears
    old tool results itself (model_step._server_trims), and an OpenAI-compatible endpoint (DeepSeek, OpenAI, Kimi...),
    which caches by byte-identical prefix too, on the native protocol."""
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    from arslan.llm.providers.openai_provider import OpenAIProvider
    from server.orchestrator.memory import _FreshTurn
    from server.orchestrator.model_step import _server_trims
    provider = getattr(adapter, "_provider", None)
    if isinstance(provider, AnthropicProvider) and _server_trims(adapter, _FreshTurn()):
        return PROTOCOL, provider.endpoint_fingerprint()
    native = getattr(adapter, "native_trajectory", None)
    if isinstance(provider, OpenAIProvider) and callable(native) and native():
        return "openai", provider.endpoint_fingerprint()
    return None


# ── the receipt: what a turn's request carried from the stores ─────────────────────────────────────────────────────

async def turn_receipt(*, personal=None, card: str = "", rules: str = "", chunks=(), summary_ref=None) -> dict | None:
    """This turn's receipt, from what its turn context carried (arslan._answer_context): the memory entries the
    memory block cited (`personal.receipt.used`), the knowledge chunks (id, source, text), the card and folder rules,
    the summary (conversation, id, updated). None outside a chat turn's memory scope: nothing is stored natively."""
    from sqlalchemy import select

    from server.db import session as db_session
    from server.db.companion_models import MemoryEntry, MemoryRevision, MemoryStoreState
    from server.services import personal_context
    scope = personal_context.current()
    if scope is None or getattr(scope, "source_message_id", None) is None:
        return None
    receipt = getattr(personal, "receipt", None)
    if personal is not None and getattr(personal, "text", "") and receipt is None:
        return None                         # memory in the block that no receipt names: nothing to check it by
    refs = {ref.id: ref.revision for ref in (getattr(receipt, "used", None) or ()) if ref.kind == "memory"}
    items, instance = [], None
    if refs:
        async with db_session.AsyncSessionLocal() as db:
            store = await db.get(MemoryStoreState, 1)
            instance = store.instance_id if store else None
            rows = (await db.execute(select(MemoryEntry.id, MemoryEntry.version, MemoryRevision.content).join(
                MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).where(
                MemoryEntry.id.in_(sorted(refs))))).all()
        found = {entry_id: (version, content) for entry_id, version, content in rows}
        for entry_id, version in sorted(refs.items()):
            now = found.get(entry_id)
            # a ref whose entry changed since the block was rendered can never be current: no hash matches it
            items.append([entry_id, version, _hash(entry_id, now[1]) if now and now[0] == version else ""])
    return {"user_message_id": scope.source_message_id, "memory": {"instance": instance, "items": items},
            "chunks": [[chunk_id, _hash(chunk_id, source, text)] for chunk_id, source, text in chunks],
            "card": _hash(card or ""), "rules": _hash(rules or ""),
            "summary": list(summary_ref) if summary_ref else None, "lessons": []}


async def _memory_current(db, scope, memory: dict) -> bool:
    from server.db.companion_models import MemoryEntry, MemoryRevision, MemoryStoreState
    from server.services import personal_context
    items = memory.get("items") or []
    if not items:
        return True
    if not personal_context.may_show_memory(scope):
        return False
    store = await db.get(MemoryStoreState, 1)
    if (store.instance_id if store else None) != memory.get("instance"):
        return False
    from datetime import datetime
    statement = await personal_context._eligible_statement(db, scope, datetime.utcnow())
    rows = (await db.execute(statement.with_only_columns(MemoryEntry.id, MemoryEntry.version, MemoryRevision.content)
                             .where(MemoryEntry.id.in_([item[0] for item in items])))).all()
    shown = {entry_id: [entry_id, version, _hash(entry_id, content)] for entry_id, version, content in rows}
    return all(shown.get(item[0]) == list(item) for item in items)


async def _chunks_current(db, scope, chunks: list) -> bool:
    from sqlalchemy import select

    from server.db.companion_models import Project
    from server.db.models import KnowledgeChunk
    if not chunks:
        return True
    # knowledge.retrieve_scoped's gates: a memory scope, memory on, cloud allowed or a local model, an active project
    if scope is None or scope.no_memory or scope.temporary or not (scope.model_is_local or scope.cloud_memory_allowed):
        return False
    project = await db.get(Project, scope.project_id) if scope.project_id else None
    if project is None or project.owner_id != scope.owner_id or project.status != "active":
        return False
    collections = set(project.collection_ids or [])
    rows = (await db.execute(select(KnowledgeChunk.id, KnowledgeChunk.source, KnowledgeChunk.text,
                                    KnowledgeChunk.collection_id).where(
        KnowledgeChunk.id.in_([chunk[0] for chunk in chunks])))).all()
    now = {chunk_id: _hash(chunk_id, source, text) for chunk_id, source, text, collection in rows
           if collection in collections}
    return all(now.get(chunk_id) == digest for chunk_id, digest in chunks)


async def _lessons_current(db, scope, lessons: list) -> bool:
    from sqlalchemy import select

    from server.db.models import Lesson
    from server.services import lessons as lesson_service
    from server.services import personal_context
    if not lessons:
        return True
    if not personal_context.may_show_memory(scope):
        return False
    rows = (await db.scalars(select(Lesson).where(Lesson.id.in_([item[0] for item in lessons]),
                                                  Lesson.status == "active"))).all()
    now = {row.id: _hash(row.id, lesson_service.render(row)) for row in rows}
    return all(now.get(lesson_id) == digest for lesson_id, digest in lessons)


async def _summary_current(db, summary) -> bool:
    from server.db.models import ArslanSummary
    if not summary:
        return True
    row = await db.get(ArslanSummary, summary[1])
    return row is not None and row.conversation_id == summary[0] and _stamp(row.updated_at) == summary[2]


def _stamp(value) -> str | None:
    return value.isoformat() if value is not None else None


async def receipt_current(receipt: dict | None, now: dict | None) -> bool:
    """Whether a stored turn's receipt is current for this turn (`now`: this turn's own receipt)."""
    from server.db import session as db_session
    from server.services import personal_context
    if not isinstance(receipt, dict) or not isinstance(now, dict):
        return False
    if receipt.get("card") != now.get("card") or receipt.get("rules") != now.get("rules"):
        return False
    scope = personal_context.current()
    try:
        async with db_session.AsyncSessionLocal() as db:
            return (await _summary_current(db, receipt.get("summary"))
                    and await _memory_current(db, scope, receipt.get("memory") or {})
                    and await _chunks_current(db, scope, receipt.get("chunks") or [])
                    and await _lessons_current(db, scope, receipt.get("lessons") or []))
    except Exception:  # noqa: BLE001 — what can't be checked goes as text
        return False


async def current(history, now: dict | None) -> list[dict]:
    """The history with each native turn whose receipt isn't current for this turn untagged (it goes as text)."""
    items = list(history or ())
    stale: set[int] = set()
    for index, item in enumerate(items):
        native = item.get(NATIVE) if isinstance(item, dict) else None
        if native is not None and not await receipt_current(native.get("receipt"), now):
            stale.add(index)
    if not stale:
        return items
    out, dropping = [], False
    for index, item in enumerate(items):
        if index in stale:
            dropping = True
        elif not (isinstance(item, dict) and item.get(TAIL)):
            dropping = False
        out.append(plain([item])[0] if dropping else item)
    return out


# ── storing a turn ─────────────────────────────────────────────────────────────────────────────────────────────────

def _has_credential(message: dict) -> bool:
    """The K2 credential screen over what a turn would store: call arguments (the ones tool_loop._start_call refused
    stay in the model's message) and results."""
    from arslan.companion.content_policy import contains_credential, contains_credential_data
    if message.get("role") == "tool":
        return contains_credential(str(message.get("content") or ""))
    for call in message.get("tool_calls") or ():
        arguments = (call.get("function") or {}).get("arguments") if isinstance(call, dict) else None
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                pass
        if contains_credential(arguments) if isinstance(arguments, str) else contains_credential_data(arguments):
            return True
    continuation = message.get("_continuation")
    for block in (continuation.get("content") or ()) if isinstance(continuation, dict) else ():
        if isinstance(block, dict) and block.get("type") == "tool_use" and contains_credential_data(block.get("input")):
            return True
    return False


async def capture(request, state, *, outside: bool, took_in: bool, known_local: bool) -> str | None:
    """The turn's native messages and receipt for arslan_messages.native_turn (JSON), or None where they can't be
    replayed. `outside` / `took_in` / `known_local`: whether the turn was marked / these messages hold outside content /
    it took in only what is on INB2's allowlist; a later turn that sends it natively goes by them (`marks`)."""
    from server.orchestrator import turn_tools
    adapter, convo, request_message = state.adapter, state.convo, state.current_request
    target = _provider_target(adapter) if not getattr(state.recovery, "legacy", False) else None
    receipt = copy.deepcopy(getattr(request, "turn_receipt", None))
    if target is None or state.final_reply is None or not isinstance(receipt, dict):
        return None
    at = next((i for i, m in enumerate(convo or ()) if m is request_message), None)
    if at is None:
        return None
    messages = [copy.deepcopy(m) for m in convo[at:]] + [copy.deepcopy(state.final_reply)]
    messages[0].pop(trajectory.TURN_REQUEST, None)
    content = messages[0].get("content")
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content):
        return None
    results = 0
    for m in messages:
        if m.get("_images") or _has_credential(m):
            return None
        if m.get("role") == "tool":
            name, text = str(m.get("name") or ""), str(m.get("content") or "")
            if not turn_tools._carried(name) or len(text) > turn_tools.STORED_RESULT_CHARS:
                return None
            results += len(text)
    if results > turn_tools.STORED_TURN_CHARS:
        return None
    receipt["lessons"] = [[item["id"], _hash(item["id"], item["text"])] for item in state.recalled_lessons or ()
                          if isinstance(item, dict) and "id" in item]
    try:
        stored = json.dumps({"v": VERSION, "protocol": target[0], "endpoint": target[1], "receipt": receipt,
                             "outside": bool(outside), "took_in": bool(took_in), "off_list": not known_local,
                             "messages": messages},
                            ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    return stored if len(stored) <= MAX_JSON_CHARS else None


def parsed(stored: str | None) -> dict | None:
    """A stored native turn, else None (none, or one this version can't read)."""
    if not stored:
        return None
    try:
        value = json.loads(stored)
    except ValueError:
        return None
    if not isinstance(value, dict) or value.get("v") != VERSION or not isinstance(value.get("receipt"), dict) \
            or not isinstance(value.get("messages"), list) or not value["messages"]:
        return None
    return value


def size(native: dict) -> int:
    """Estimated tokens of a stored native turn as it is sent."""
    from arslan.context_budget import estimate_tokens
    return estimate_tokens(json.dumps(native["messages"], ensure_ascii=False))


def stored_size(stored: str | None) -> int:
    """Estimated tokens of a stored native turn whatever its receipt (0 for none), for compaction's measure."""
    from arslan.context_budget import estimate_tokens
    if not stored:
        return 0
    try:
        value = json.loads(stored)
    except ValueError:
        return 0
    messages = value.get("messages") if isinstance(value, dict) else None
    return estimate_tokens(json.dumps(messages, ensure_ascii=False)) if isinstance(messages, list) else 0


# ── sending ────────────────────────────────────────────────────────────────────────────────────────────────────────

def plain(history) -> list[dict]:
    """The history with the native tags taken off (the text replay), for paths that never replay natively."""
    from server.orchestrator.turn_tools import TAGS
    return [{k: v for k, v in m.items() if k not in (NATIVE, TAIL, *TAGS)} if isinstance(m, dict) else m
            for m in history or ()]


def _groups(history):
    """(native or None, the items it replaces) for each turn or message of the history, in order."""
    items = list(history or ())
    index = 0
    while index < len(items):
        item = items[index]
        native = item.get(NATIVE) if isinstance(item, dict) else None
        end = index + 1
        if native is not None:
            while end < len(items) and isinstance(items[end], dict) and items[end].get(TAIL):
                end += 1
        yield native, items[index:end]
        index = end


def expand(history, adapter) -> list[dict]:
    """The history this turn sends: each tagged turn as its stored messages where the adapter is the endpoint, model
    and protocol that ran it, else as text (`plain`)."""
    target = _provider_target(adapter)
    out: list[dict] = []
    for native, items in _groups(history):
        if native is not None and target is not None and (native.get("protocol"), native.get("endpoint")) == target:
            out.extend(copy.deepcopy(native["messages"]))
        else:
            out.extend(plain(items))
    return out


def watch(history, adapter) -> None:
    """The memory entries in the turns `expand` sends natively, checked before each model request as this turn's own are
    (`task_service.check_memory`): one deleted, kept to this Mac or switched off while this turn runs stops it. Before,
    they were judged once, when the turn opened (`current`)."""
    from types import SimpleNamespace

    from server.services import personal_context, task_service
    runtime, ctx, target = task_service.current(), personal_context.current(), _provider_target(adapter)
    if runtime is None or ctx is None or target is None or runtime.task_id != ctx.task_id:
        return
    refs = [SimpleNamespace(kind="memory", id=item[0], revision=item[1]) for native, _items in _groups(history)
            if native is not None and (native.get("protocol"), native.get("endpoint")) == target
            for item in ((native.get("receipt") or {}).get("memory") or {}).get("items") or ()]
    if refs:
        runtime.register_memory(personal_context.MemoryReadScope.from_context(ctx), refs)


def marks(history, adapter) -> tuple[bool, bool, bool, str]:
    """(outside, took it in, off the list, the outside text) of the turns `expand` sends natively: a turn that sends one
    starts marked when that turn ended so, and reads outside content again when that turn's own messages hold it (an
    attachment, a page, a card). So while turns are sent natively the mark goes on, also from a turn that only followed;
    that it ends with the replies of the turns that read (untrusted.FOLLOWED) holds where they are sent as text."""
    target = _provider_target(adapter)
    outside = took_in = off_list = False
    texts: list[str] = []
    for native, _items in _groups(history):
        if native is None or target is None or (native.get("protocol"), native.get("endpoint")) != target:
            continue
        if native.get("outside"):
            outside = True
            took_in = took_in or bool(native.get("took_in", True))
            texts.append(json.dumps(native["messages"], ensure_ascii=False))
        off_list = off_list or bool(native.get("off_list"))
    return outside, took_in, off_list, "\n".join(texts)


# ── erase at rest ──────────────────────────────────────────────────────────────────────────────────────────────────

def stored_columns(native_turn: str | None) -> dict:
    """The only way a row gets a native turn: with its receipt (`native_receipt`), which `forget` matches deletes
    against. Every other write clears both."""
    return {"native_turn": native_turn, "native_receipt": receipt_of(native_turn)}


def receipt_of(stored: str | None) -> str | None:
    """A stored native turn's receipt alone (arslan_messages.native_receipt), None for none. One this version can't
    read gets an unreadable mark, which `forget` erases on any delete: what it might hold is unknown."""
    if not stored:
        return None
    value = parsed(stored)
    return json.dumps(value["receipt"], ensure_ascii=False) if value is not None else "unreadable"


async def forget(db, *, entries=(), summaries=(), lessons=()) -> None:
    """A deleted memory entry or practice (or a summary cleared because it may hold a deleted memory): the stored
    messages of every turn whose receipt holds it go. Reads the receipts only (arslan_messages.native_receipt, a few
    hundred bytes a turn), never the stored messages: one pass over the rows, those with no native turn skipped by the
    `IS NOT NULL` test, so a delete costs about one small JSON parse per kept turn. A kept turn without a readable
    receipt (written some other way than `stored_columns`) is erased on any delete: what it holds is unknown.
    Tool results kept as text never hold memory: the tools that return it keep no row at all (turn_tools.results)."""
    from sqlalchemy import text
    entries, summaries, lessons = sorted(set(entries)), sorted(set(summaries)), sorted(set(lessons))
    held = []
    if entries:
        held.append("EXISTS (SELECT 1 FROM json_each(native_receipt, '$.memory.items') m "
                    "WHERE json_extract(m.value, '$[0]') IN (SELECT value FROM json_each(:entries)))")
    if summaries:
        held.append("json_extract(native_receipt, '$.summary[1]') IN (SELECT value FROM json_each(:summaries))")
    if lessons:
        held.append("EXISTS (SELECT 1 FROM json_each(native_receipt, '$.lessons') l "
                    "WHERE json_extract(l.value, '$[0]') IN (SELECT value FROM json_each(:lessons)))")
    if not held:
        return
    await db.execute(text(
        "UPDATE arslan_messages SET native_turn = NULL, native_receipt = NULL WHERE native_turn IS NOT NULL "
        "AND (CASE WHEN native_receipt IS NOT NULL AND json_valid(native_receipt) THEN (" + " OR ".join(held)
        + ") ELSE 1 END)"),
        {"entries": json.dumps(entries), "summaries": json.dumps(summaries), "lessons": json.dumps(lessons)})


FORGET_ALL = "UPDATE arslan_messages SET native_turn = NULL, native_receipt = NULL, tool_results = NULL"
