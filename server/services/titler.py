"""Generate a short conversation title from the first exchange.

Asks the conversation's own chat model for a 3-6 word title from the user's first
message (D8), in that message's language. Never raises — always returns some title.
"""
from __future__ import annotations

import re

import server.services.llm_factory as _llm_factory

_SYSTEM = (
    "You generate a very short title for a conversation — 3 to 6 words, "
    "in the SAME language as the user's message. "
    "Reply with ONLY the title: no quotes, no surrounding punctuation, "
    "no markdown, no prefix like 'Title:'."
)

_MAX_TITLE_LEN = 48
_FALLBACK_LEN = 24


def _clean(raw: str) -> str:
    """Defensively clean LLM output to a plain short title."""
    # Take only first line (collapse newlines)
    line = raw.split("\n")[0]
    # Strip surrounding whitespace, quotes, backticks
    line = line.strip().strip('"\'`').strip()
    # Remove trailing punctuation (. , ! ? ; : 。！？；：)
    line = re.sub(r'[\.,!?;:。！？；：]+$', '', line).strip()
    # Cap length
    if len(line) > _MAX_TITLE_LEN:
        line = line[:_MAX_TITLE_LEN]
    return line


def _fallback(first_message: str) -> str:
    """Derive a safe fallback title from the first_message."""
    # Strip markdown characters
    clean = re.sub(r'[#*_`~\[\]()>]', '', first_message).strip()
    if len(clean) > _FALLBACK_LEN:
        return clean[:_FALLBACK_LEN].rstrip() + "..."
    return clean or "New Conversation"



async def _adapter(conversation_id: str | None):
    """D8 (v0.1.63): the model this conversation already talks to — the one chosen for it, else the
    one a chat turn uses (tool_loop._get_adapter, role "execute"). No other model, and no slot:
    the turns give this one the first message too, so asking it for a title sends nothing new. Once a summary stands for
    that message they don't, and `conversation_titles._name` doesn't ask."""
    if conversation_id:
        try:
            chosen = await _llm_factory.build_conversation_adapter(conversation_id)
        except Exception:  # noqa: BLE001 — a broken choice falls back as the chat turn does
            chosen = None
        if chosen is not None:
            return chosen
    return await _llm_factory.build_adapter(role="execute")


async def _with_pictures(text: str, conversation_id: str | None) -> str:
    """The words, plus a sentence saying how many pictures the conversation's first message came with, not shown
    here. Unchanged when it had none or cannot be read."""
    if not conversation_id:
        return text
    try:
        from sqlalchemy import select

        from server.db import session as db_session
        from server.db.models import ArslanMessage
        from server.services import pasted_images, side_chats, sub_sessions
        async with db_session.AsyncSessionLocal() as db:
            row = (await db.execute(select(ArslanMessage.content, ArslanMessage.display_content,
                                           ArslanMessage.source).where(
                ArslanMessage.conversation_id == conversation_id, ArslanMessage.role == "user")
                .order_by(ArslanMessage.id).limit(1))).first()
        # Never a row the user didn't type (a sub-session's brief, a reply brought back), as the window's `pasted` rule.
        typed = row and row[2] not in (sub_sessions.BRIEF_SOURCE, side_chats.BACK_SOURCE)
        note = pasted_images.for_side_call((row[1] or row[0]) if typed else "")
    except Exception:  # noqa: BLE001 — a title without the note is still a title
        return text
    return f"{text}\n{note}" if note else text


async def _first_run(conversation_id: str | None) -> int | None:
    """The run the title is made for (its `usage_ledger` row): the conversation's only one, so the one its first message
    started. None with no run yet or with several: a title asked for later isn't known to be the first turn's."""
    if not conversation_id:
        return None
    from sqlalchemy import select

    from server.db import session as db_session
    from server.db.models import Run
    try:
        async with db_session.AsyncSessionLocal() as db:
            runs = (await db.execute(select(Run.id).where(Run.conversation_id == conversation_id).limit(2))).scalars().all()
    except Exception:  # noqa: BLE001 — a title without its run in the ledger is still a title
        return None
    return runs[0] if len(runs) == 1 else None


async def _taken_back(conversation_id: str | None) -> bool:
    """A call misheard the first message, and he took it back: it only names the conversation, in his own window."""
    from sqlalchemy import select

    from server.db import session as db_session
    from server.db.models import ArslanMessage
    from server.orchestrator.memory import not_taken_back
    try:
        async with db_session.AsyncSessionLocal() as db:
            return False is await db.scalar(select(not_taken_back()).where(
                ArslanMessage.conversation_id == conversation_id, ArslanMessage.role == "user").order_by(ArslanMessage.id).limit(1))
    except Exception:  # noqa: BLE001 — not known: then it is named as any other
        return False


async def generate_title(first_message: str, conversation_id: str | None = None, *, cut: bool = True) -> str | None:
    """Generate a short conversation title from the user's first message only (D8): never the
    reply, which may carry local-only memory, and never the host's turn-context block.

    The text goes to the model the chat turn uses for text. A first message that carried an image
    went to the vision slot's model when one is set (tool_loop._adapter_for_turn), so its words reach
    that turn's text model here for the first time — the words only, never the image.

    Returns a cleaned string — never raises. `cut` False: None where it would be the beginning of the message instead
    of a model's title, so that is never stored as one (`conversation_titles`).
    """
    from server.orchestrator.arslan import later_texts
    from server.orchestrator.turn_context import users_words
    first_message = str(users_words(first_message)).strip()
    beginning = _fallback(first_message) if cut else None
    if conversation_id:
        from server.services import task_context
        try:
            if await task_context.is_temporary(conversation_id):
                return "Temporary conversation" if cut else None
        except Exception:  # noqa: BLE001 — a failed check is not permission to transmit
            return beginning
    try:
        if conversation_id and await _taken_back(conversation_id):
            return beginning
        # S3-M3 usage ledger: the title call is a standalone LLM call (no Run row,
        # no surrounding collecting region) — ledger it under scope="titler".
        from server.services import usage_ledger

        async with usage_ledger.scope("titler", conversation_id, run_id=await _first_run(conversation_id)):
            adapter = await _adapter(conversation_id)
            response = await adapter.chat(_SYSTEM, await _with_pictures((await later_texts([first_message], []))[0], conversation_id))
        content = response.content
        if not content or not content.strip():
            return beginning
        cleaned = _clean(content)
        if not cleaned:
            return beginning
        return cleaned
    except Exception:  # noqa: BLE001
        return beginning
