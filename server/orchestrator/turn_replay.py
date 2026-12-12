"""T1b (2026-12-12): earlier turns replayed natively, byte for byte, to the model that ran them.

Claude Code sends a conversation append-only: each request starts with the previous one, so the prompt cache reads
everything already sent. Arslan's history replays an earlier turn as text (its reply and its tool results,
turn_tools.results), which differs from the turn as Claude saw it, so the first request of every new turn wrote the
previous turn's results to the cache again (about 1.5x a mainstream agent's input cost, measured on a synthetic task).

So each answer also stores its turn's messages as the provider got them (`capture`: the neutral trajectory from the
turn's request on, tool calls and results, kept status blocks, the continuation blocks K1 replays verbatim, and the
reply), in arslan_messages.native_turn (0108). The next turn sends them in place of the text replay when it runs on
the same endpoint, model and key (`endpoint_fingerprint`, as K1's continuation) and the native protocol
(`expand`), so its first request starts with the previous turn's last request. Anything else gets the text replay:
another model or endpoint, a turn compacted away (memory.maybe_compact drops the stored messages), results the history
cut for its budget, or a memory or knowledge store that changed since (`context_state`: the turn's request carries the
memory and knowledge it was shown, which must never come back once deleted or paused).

Only Claude on its native path, where the API clears old tool results itself (model_step._server_trims): nothing there
edits a sent message later. Not stored, for named risks: a turn with a picture (pictures are not stored with a turn),
one with screen or memory results (turn_tools._carried: never stored), or one past the result caps
(turn_tools.STORED_RESULT_CHARS a result, STORED_TURN_CHARS a turn; the stored copy must be exactly what was sent).
"""
from __future__ import annotations

import copy
import hashlib
import json

from arslan.llm import trajectory

VERSION = 1
PROTOCOL = "anthropic"
#: The tags `memory.assemble_working_context` puts on a turn's history messages that can be replayed natively: the
#: first carries the stored messages, the rest of that turn's messages are marked as replaced with it.
NATIVE, TAIL = "_native_turn", "_native_tail"
#: A whole turn's stored messages, at most (thinking blocks and tool inputs count, not only results).
MAX_JSON_CHARS = 400_000


def _provider_target(adapter) -> tuple[str, str] | None:
    """(protocol, endpoint fingerprint) of an adapter that replays natively, else None."""
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    from server.orchestrator.memory import _FreshTurn
    from server.orchestrator.model_step import _server_trims
    provider = getattr(adapter, "_provider", None)
    if not isinstance(provider, AnthropicProvider) or not _server_trims(adapter, _FreshTurn()):
        return None
    return PROTOCOL, provider.endpoint_fingerprint()


#: What of the turn's memory scope decides which memory its request may carry (personal_context.assemble); the task
#: and run ids, which change every turn, are not.
_SCOPE = ("owner_id", "project_id", "domain_id", "no_memory", "temporary", "model_is_local", "cloud_memory_allowed",
          "cloud_memory_default", "allow_sensitive")


async def context_state() -> str | None:
    """A digest of what a turn's request may carry from the memory, knowledge and project stores, and of the turn's
    memory scope (never any text): the deletion epoch, entries and their versions, chunks, collections, projects.
    Any change (an entry deleted, paused, edited or added; memory turned off; another project) and the earlier turns
    go as text, which never carries their turn context. None when it can't be read: nothing goes natively."""
    from sqlalchemy import func, select

    from server.db import session as db_session
    from server.db.companion_models import MemoryEntry, MemoryStoreState, Project
    from server.db.models import Collection, KnowledgeChunk
    from server.services import personal_context
    scope = personal_context.current()
    try:
        async with db_session.AsyncSessionLocal() as db:
            store = await db.get(MemoryStoreState, 1)
            entries = (await db.execute(select(func.count(MemoryEntry.id), func.coalesce(func.sum(MemoryEntry.version), 0),
                                               func.max(MemoryEntry.id)))).one()
            chunks = (await db.execute(select(func.count(KnowledgeChunk.id), func.max(KnowledgeChunk.id)))).one()
            collections = (await db.execute(select(func.count(Collection.id), func.max(Collection.id)))).one()
            projects = (await db.execute(select(func.count(Project.id), func.max(Project.updated_at)))).one()
    except Exception:  # noqa: BLE001 — no digest: nothing is replayed natively
        return None
    raw = json.dumps([(store.instance_id, store.deletion_epoch) if store else None, list(entries), list(chunks),
                      list(collections), list(projects),
                      [getattr(scope, name, None) for name in _SCOPE] if scope is not None else None], default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def capture(state, final_reply: dict | None) -> str | None:
    """The turn's native messages for arslan_messages.native_turn (JSON), or None where they can't be replayed."""
    from server.orchestrator import turn_tools
    adapter, convo, request_message = state.adapter, state.convo, state.current_request
    target = _provider_target(adapter) if not getattr(state.recovery, "legacy", False) else None
    if target is None or final_reply is None or state.context_state is None:
        return None
    at = next((i for i, m in enumerate(convo or ()) if m is request_message), None)
    if at is None:
        return None
    messages = [copy.deepcopy(m) for m in convo[at:]] + [copy.deepcopy(final_reply)]
    messages[0].pop(trajectory.TURN_REQUEST, None)
    content = messages[0].get("content")
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content):
        return None
    results = 0
    for m in messages:
        if m.get("_images"):
            return None
        if m.get("role") == "tool":
            name, text = str(m.get("name") or ""), str(m.get("content") or "")
            if not turn_tools._carried(name) or len(text) > turn_tools.STORED_RESULT_CHARS:
                return None
            results += len(text)
    if results > turn_tools.STORED_TURN_CHARS:
        return None
    try:
        stored = json.dumps({"v": VERSION, "protocol": target[0], "endpoint": target[1], "state": state.context_state,
                             "messages": messages}, ensure_ascii=False)
    except (TypeError, ValueError):
        return None
    return stored if len(stored) <= MAX_JSON_CHARS else None


def parsed(stored: str | None, state: str | None) -> dict | None:
    """A stored native turn that may be replayed while the stores are as they were (`state`), else None."""
    if not stored or state is None:
        return None
    try:
        value = json.loads(stored)
    except ValueError:
        return None
    if not isinstance(value, dict) or value.get("v") != VERSION or value.get("state") != state \
            or not isinstance(value.get("messages"), list) or not value["messages"]:
        return None
    return value


def size(native: dict) -> int:
    """Estimated tokens of a stored native turn as it is sent."""
    from arslan.context_budget import estimate_tokens
    return estimate_tokens(json.dumps(native["messages"], ensure_ascii=False))


def stored_size(stored: str | None) -> int:
    """Estimated tokens of a stored native turn whatever the stores' state (0 for none), for compaction's measure."""
    from arslan.context_budget import estimate_tokens
    if not stored:
        return 0
    try:
        value = json.loads(stored)
    except ValueError:
        return 0
    messages = value.get("messages") if isinstance(value, dict) else None
    return estimate_tokens(json.dumps(messages, ensure_ascii=False)) if isinstance(messages, list) else 0


def plain(history) -> list[dict]:
    """The history with the native tags taken off (the text replay), for paths that never replay natively."""
    return [{k: v for k, v in m.items() if k not in (NATIVE, TAIL)} if isinstance(m, dict) else m
            for m in history or ()]


def expand(history, adapter) -> list[dict]:
    """The history this turn sends: each tagged turn as its stored messages where the adapter is the endpoint, model
    and protocol that ran it, else as text (`plain`)."""
    target = _provider_target(adapter)
    out: list[dict] = []
    items = list(history or ())
    index = 0
    while index < len(items):
        item = items[index]
        native = item.get(NATIVE) if isinstance(item, dict) else None
        if native is None:
            out.extend(plain([item]))
            index += 1
            continue
        end = index + 1
        while end < len(items) and isinstance(items[end], dict) and items[end].get(TAIL):
            end += 1
        if target is not None and (native.get("protocol"), native.get("endpoint")) == target:
            out.extend(copy.deepcopy(native["messages"]))
        else:
            out.extend(plain(items[index:end]))
        index = end
    return out
