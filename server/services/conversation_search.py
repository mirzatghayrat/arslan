"""Search the conversation history (0.1.52 S3, task book A2 layer 2).

Returns the ORIGINAL words — a snippet around the match — with when it was said, which
conversation, and an in-app link (`#conversation=<id>`), never a summary (summaries lose
the detail people search for). Temporary and "don't use memory" conversations and
sub-sessions are never searched. Uses the trigram FTS index (migration 0059); queries shorter than three
characters, or a database without the index, fall back to LIKE.

v0.1.66 (privacy fix B): a deleted memory's source messages are kept from every model from then on
(`memory_history.suppressed_message`, as a conversation's own history reads them); this search skips them too, and
never names a conversation by one. Before, any other conversation could read them word for word.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, text

from server.db import session as db_session
from server.db.models import ArslanMessage
from server.orchestrator.memory import UNSAID, not_taken_back
from server.services.memory_history import eligible_messages, suppressed_message

SNIPPET_CHARS = 240
MAX_LIMIT = 20
OVERFETCH = 4          # candidates per result asked for, so skipping suppressed ones still fills the answer
#: The conversations no other conversation may read, over `conversation_contexts c`: temporary and "don't use memory" ones,
#: and sub-sessions and side chats (SUB2, SIDE-1: their settings live along their chain, not on this row, and no list
#: shows one; nothing of a side chat reaches its parent unless the user brings it back). `search` leaves them out, and so
#: does progress_report (INB7-f, #862 review).
HIDDEN_SQL = "c.temporary = 1 OR c.no_memory = 1 OR c.kind IN ('sub', 'side')"


#: Over `context_receipts`: the turn used an entry kept on this Mac only (an old receipt, without the field, is judged by
#: what it has). No cloud model goes on with such a conversation (`task_context.load`), nor reads it from another one.
LOCAL_ONLY_SQL = """(json_extract(receipt,'$.local_only_used')=1
                  OR (json_type(receipt,'$.local_only_used') IS NULL
                      AND json_extract(receipt,'$.cloud_use')='not_sent'
                      AND json_array_length(receipt,'$.used')>0))"""


def _cloud() -> bool:
    """Whether what is read here goes to a cloud model. A model whose place isn't known counts as one."""
    from server.services import personal_context
    ctx = personal_context.current()
    return ctx is None or not ctx.model_is_local


def refusal(ctx) -> dict | None:
    """Why this turn may not use past conversations, or None: the memory block's permissions. Off in a temporary or "no
    memory" conversation, and off for a cloud model when the user turned memory off for conversations. The tools that read
    other conversations (conversation_search, progress_report) answer with this."""
    if ctx is not None and (ctx.no_memory or ctx.temporary):
        return {"ok": False, "external": False, "error": "memory is off for this conversation"}
    if ctx is not None and not ctx.model_is_local and not ctx.cloud_memory_default:
        return {"ok": False, "external": False, "error": "using past conversations is turned off (Settings › Memory)"}
    return None


async def hidden(db, ids) -> set[str]:
    """Which of these conversations no other conversation may read: HIDDEN_SQL, and with a cloud model those that used an
    entry kept on this Mac only."""
    from sqlalchemy.orm import aliased

    from server.db.companion_models import ContextReceiptRecord, ConversationContext
    if not ids:
        return set()
    c = aliased(ConversationContext, name="c")
    out = set((await db.execute(select(c.id).where(c.id.in_(list(ids)), text(HIDDEN_SQL)))).scalars())
    if _cloud():
        out |= set((await db.execute(select(ContextReceiptRecord.conversation_id).distinct().where(
            ContextReceiptRecord.conversation_id.in_(list(ids)), text(LOCAL_ONLY_SQL)))).scalars())
    return out


def _snippet(content: str, query: str) -> str:
    flat = " ".join((content or "").split())
    at = flat.lower().find(query.lower())
    if at < 0 or len(flat) <= SNIPPET_CHARS:
        return flat[:SNIPPET_CHARS]
    start = max(0, at - SNIPPET_CHARS // 3)
    piece = flat[start:start + SNIPPET_CHARS]
    return ("…" if start else "") + piece + ("…" if start + SNIPPET_CHARS < len(flat) else "")


def _fts_query(query: str) -> str:
    return '"' + query.replace('"', '""') + '"'          # one phrase: trigram substring match


async def search(query: str, *, since: datetime | None = None, until: datetime | None = None,
                 limit: int = 8, exclude_conversation: str | None = None, for_model: bool = True) -> list[dict]:
    """`for_model`: the answer goes to a model (conversation_search), so a deleted memory's sources are skipped, and with a
    cloud model the conversations that used an entry kept on this Mac only: a reply there may quote it. Only
    the sidebar's own search passes False: it shows the user their chats, which keep displaying those messages."""
    q = " ".join(str(query or "").split())[:200]
    if not q:
        return []
    limit = max(1, min(int(limit or 8), MAX_LIMIT))
    params: dict = {"limit": limit * OVERFETCH if for_model else limit, "like": f"%{q}%", "since": since, "until": until,
                    "exclude": exclude_conversation or "", "cloud": int(for_model and _cloud()), "unsaid": UNSAID}
    where = ("m.role IN ('user', 'arslan') "
             f"AND NOT EXISTS (SELECT 1 FROM conversation_contexts c WHERE c.id = m.conversation_id AND ({HIDDEN_SQL})) "
             # one list for the whole search: asked per message, a long conversation's receipts were read again for each hit
             f"AND (:cloud = 0 OR m.conversation_id NOT IN (SELECT conversation_id FROM context_receipts "
             f"WHERE {LOCAL_ONLY_SQL})) "
             "AND (:since IS NULL OR m.timestamp >= :since) AND (:until IS NULL OR m.timestamp <= :until) "
             "AND m.conversation_id != :exclude "
             # what a call misheard: the row's words are Arslan's note, and its display copy's were never his (`not_taken_back`
             # below also knows of one whose mark is not written yet)
             "AND m.content != :unsaid")
    async with db_session.AsyncSessionLocal() as db:
        has_fts = (await db.execute(text(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='arslan_messages_fts'"))).first() is not None
        if has_fts and len(q) >= 3:
            params["match"] = _fts_query(q)
            sql = (f"SELECT m.id, m.conversation_id, m.role, m.content, m.display_content, m.timestamp FROM arslan_messages_fts f "
                   f"JOIN arslan_messages m ON m.id = f.rowid WHERE arslan_messages_fts MATCH :match AND {where} "
                   f"ORDER BY m.timestamp DESC LIMIT :limit")
        else:
            sql = (f"SELECT m.id, m.conversation_id, m.role, m.content, m.display_content, m.timestamp FROM arslan_messages m "
                   f"WHERE m.content LIKE :like AND {where} ORDER BY m.timestamp DESC LIMIT :limit")
        rows = (await db.execute(text(sql), params)).all()
        if rows:
            allowed = set((await db.scalars(select(ArslanMessage.id).where(
                ArslanMessage.id.in_([r.id for r in rows]), not_taken_back(),
                *([~suppressed_message()] if for_model else [])))).all())
            rows = [r for r in rows if r.id in allowed][:limit]
        firsts: dict[str, str] = {}
        for cid in {r.conversation_id for r in rows}:
            messages = eligible_messages(cid) if for_model else select(ArslanMessage).where(
                ArslanMessage.conversation_id == cid)
            first = (await db.scalars(messages.with_only_columns(ArslanMessage.content)
                                      .where(ArslanMessage.role == "user", not_taken_back()).order_by(ArslanMessage.id).limit(1))).first()
            firsts[cid] = " ".join((first or "").split())[:60]
    out = []
    for r in rows:
        ts = r.timestamp if isinstance(r.timestamp, datetime) else (
            datetime.fromisoformat(str(r.timestamp)) if r.timestamp else None)
        out.append({"conversation": firsts.get(r.conversation_id) or r.conversation_id,
                    "conversation_id": r.conversation_id, "message_id": r.id,
                    "who": "you" if r.role == "user" else "Arslan",
                    "when": ts.strftime("%Y-%m-%d %H:%M") if ts else None,
                    # K2: the reply as shown, without the turn-tool summary in content.
                    "snippet": _snippet(r.display_content or r.content, q),
                    "link": f"#conversation={r.conversation_id}"})
    return out
