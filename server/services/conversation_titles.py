"""What a conversation is called (v0.1.69, `conversation_titles`, migration 0119): one name, kept here, for the window and
the iPhone.

The user's name beats Arslan's, and Arslan's beats none; that stands in the one statement that writes (`_store`), because
a rename can land while the model that names the conversation is still answering. With none stored the lists show the
beginning of the first message (`beginning`)."""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Collection
from datetime import datetime

from sqlalchemy import case, delete, exists, func, literal, or_, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from server.db import session as db_session
from server.db.companion_models import ConversationContext
from server.db.models import ArslanMessage, ArslanSummary, ConversationTitle, ScheduledTask
from server.orchestrator.memory import OPENING, not_taken_back
from server.services import phone_ids, side_chats, sub_sessions

logger = logging.getLogger(__name__)

USER, ARSLAN = "user", "arslan"
#: The longest name the user may give one.
MAX_CHARS = 200
#: How much of the first message the lists show for a conversation with no name.
BEGINNING_CHARS = 60
NAMING_SECONDS = 120
#: How often a model is asked for one conversation's name until the app starts again.
TRIES = 3
_tried: Counter[str] = Counter()
#: The namings still running, one a conversation.
_naming: dict[str, asyncio.Task] = {}


def cleaned(title: str) -> str:
    """A name on one line, with no control character."""
    from server.services.phone_stats import clean_text
    return clean_text(title)


def beginning(text: str | None) -> str:
    return " ".join((text or "").split())[:BEGINNING_CHARS]


def _typed(text: str) -> str:
    """The message without its pictures' lines."""
    from server.services import pasted_images
    return "\n".join(line for line in text.split("\n") if not line.startswith(pasted_images.PICTURE_LINE))


async def openings(db: AsyncSession, ids: Collection[str]) -> dict[str, tuple[int, str]]:
    """Each conversation's first message from the user (its id and its words as a window shows them). Not simply the first message, which is often Arslan's greeting. A sub-session's is its
    brief, without the frame a model gets it in."""
    first = select(func.min(ArslanMessage.id)).where(ArslanMessage.role == "user", ArslanMessage.conversation_id.in_(
        ids)).group_by(ArslanMessage.conversation_id)
    words = case((ArslanMessage.source == sub_sessions.BRIEF_SOURCE,
                  func.coalesce(ArslanMessage.display_content, ArslanMessage.content)), else_=OPENING)
    return {cid: (message, text or "") for cid, message, text in (await db.execute(
        select(ArslanMessage.conversation_id, ArslanMessage.id, words).where(ArslanMessage.id.in_(first)))).all()}


async def stored(db: AsyncSession, ids: Collection[str]) -> dict[str, tuple[str, str]]:
    """The names given to these conversations, and by whom."""
    return {row.conversation_id: (row.title, row.by) for row in (await db.execute(select(
        ConversationTitle.conversation_id, ConversationTitle.title, ConversationTitle.by).where(
        ConversationTitle.conversation_id.in_(ids)))).all()}


async def shown(db: AsyncSession, ids: Collection[str]) -> dict[str, tuple[str, str | None]]:
    """What every list and page calls these conversations, and who named them (None: nobody yet, it is the first
    message's beginning). One with neither isn't in it."""
    if not ids:
        return {}
    names: dict[str, tuple[str, str | None]] = {
        cid: (beginning(text), None) for cid, (_, text) in (await openings(db, ids)).items()}
    names.update(await stored(db, ids))
    # A scheduled task's own conversation is named after the task: its runs put no message of the user's there, and one
    # typed there later isn't what it is about. One the user chose for a task keeps its own name, and so does one he named.
    if any(cid.startswith("scheduled-") for cid in ids):
        for task_id, cid, name in (await db.execute(
                select(ScheduledTask.id, ScheduledTask.conversation_id, ScheduledTask.name))).all():
            cid = cid or f"scheduled-{task_id}"
            if cid.startswith("scheduled-") and cid in ids and names.get(cid, ("", None))[1] != USER:
                names[cid] = (beginning(name), None)
    return names


async def _store(db: AsyncSession, conversation_id: str, title: str, by: str, *, over: tuple[str, ...],
                 after: tuple[int, str] | None = None) -> bool:
    """One statement: the name goes in where there is none, or over one given by somebody in `over`; never into a
    conversation that was deleted (as `memory.add_message`) or is temporary, nor when the message it is named `after`
    (its id and words) isn't there any more: undone, or taken back. False when it didn't. The caller commits."""
    column = ConversationTitle.__table__.c
    row = {"conversation_id": conversation_id, "title": title, "by": by, "updated_at": datetime.utcnow()}
    keeps_none = select(ConversationContext.id).where(ConversationContext.id == conversation_id, or_(
        ConversationContext.kind == sub_sessions.DELETED, ConversationContext.temporary.is_(True)))
    still = () if after is None else (exists(select(ArslanMessage.id).where(
        ArslanMessage.id == after[0], ArslanMessage.conversation_id == conversation_id, OPENING == after[1], not_taken_back())),)
    statement = insert(ConversationTitle).from_select(
        list(row), select(*(literal(value, column[name].type) for name, value in row.items())).where(~exists(keeps_none), *still))
    statement = statement.on_conflict_do_update(
        index_elements=[column.conversation_id], where=column.by.in_(over),
        set_={name: statement.excluded[name] for name in ("title", "by", "updated_at")})
    return await db.scalar(statement.returning(column.conversation_id)) is not None


async def rename(db: AsyncSession, conversation_id: str, title: str) -> bool:
    """The user's name for it, whatever it was called. False: it was deleted, or is temporary."""
    kept = await _store(db, conversation_id, title, USER, over=(USER, ARSLAN))
    await db.commit()
    return kept


async def forget(db: AsyncSession, ids: list[str]) -> None:
    """These conversations go, or one becomes temporary. In the caller's transaction."""
    await db.execute(delete(ConversationTitle).where(ConversationTitle.conversation_id.in_(ids)))


async def first_message_goes(db: AsyncSession, conversation_id: str, message_id: int) -> None:
    """This message of his and what came after it are undone, or he never said it: the name Arslan gave by it goes, when it
    was the first. His own stays. In the caller's transaction."""
    await db.execute(delete(ConversationTitle).where(
        ConversationTitle.conversation_id == conversation_id, ConversationTitle.by == ARSLAN,
        ~exists(select(ArslanMessage.id).where(ArslanMessage.conversation_id == conversation_id,
                                               ArslanMessage.role == "user", ArslanMessage.id < message_id))))


async def _to_name(db: AsyncSession, conversation_id: str) -> tuple[int, str] | None:
    """The message Arslan names this conversation by; None for one it gives no name: temporary, a sub-session, a side
    chat, a quick question, a scheduled task's own (it has the task's), one with no message the user typed, and one
    whose first sentence a call misheard."""
    row = await db.get(ConversationContext, conversation_id)
    if conversation_id.startswith("scheduled-") or sub_sessions.is_deleted(conversation_id, row) or (
            row is not None and row.temporary) or phone_ids.kind_of(conversation_id, row.kind if row else None) in (
            "quick", *sub_sessions.UNDER):
        return None
    opening = (await openings(db, [conversation_id])).get(conversation_id)
    typed = opening and await db.scalar(select(ArslanMessage.id).where(
        ArslanMessage.id == opening[0], not_taken_back(),
        func.coalesce(ArslanMessage.source, "") != side_chats.BACK_SOURCE))
    return opening if typed else None


def name_later(conversation_id: str) -> None:
    """A turn ended here: if the conversation has no name, Arslan gives it one, after the turn and apart from it (as
    `arslan._after_turn_later`). A model that fails stores nothing, and the next turn's end tries again, `TRIES` times in all."""
    from server.services import task_service
    loop = asyncio.get_running_loop()
    going = _naming.get(conversation_id)
    if going is not None and not going.done() and going.get_loop() is loop:
        return
    task = _naming[conversation_id] = loop.create_task(_name(conversation_id), context=task_service.detached_context())

    def done(finished: asyncio.Task) -> None:
        if _naming.get(conversation_id) is finished:
            del _naming[conversation_id]
    task.add_done_callback(done)


async def _name(conversation_id: str) -> None:
    from server.services import titler
    from server.services.memory_history import eligible_messages
    if _tried[conversation_id] >= TRIES:
        return
    try:
        async with asyncio.timeout(NAMING_SECONDS):
            async with db_session.AsyncSessionLocal() as db:
                if await stored(db, [conversation_id]) or (opening := await _to_name(db, conversation_id)) is None:
                    return
                # A model is never given a message that a memory the user deleted came from, nor one that the turns
                # themselves no longer give it: the model may have been switched since, and never had that one.
                folded = select(ArslanSummary.id).where(ArslanSummary.conversation_id == conversation_id,
                                                        ArslanSummary.up_to_message_id >= opening[0])
                if await db.scalar(eligible_messages(conversation_id).with_only_columns(ArslanMessage.id)
                                   .where(ArslanMessage.id == opening[0], ~exists(folded))) is None:
                    return
            _tried[conversation_id] += 1
            # The titler says itself how many pictures came with it.
            title = cleaned(await titler.generate_title(_typed(opening[1]), conversation_id, cut=False) or "")
            if title:
                async with db_session.AsyncSessionLocal() as db:
                    await _store(db, conversation_id, title, ARSLAN, over=(), after=opening)
                    await db.commit()
    except Exception as exc:  # noqa: BLE001 — a conversation with no name still shows its first words
        logger.warning("naming %s failed: %s", conversation_id, type(exc).__name__)


async def hand_over(db: AsyncSession, names: list[tuple[str, str, str]]) -> None:
    """The names a window kept itself until v0.1.69 (conversation, name, whose), each window once. The user's goes over
    Arslan's, never over one he gave here since; Arslan's goes where there is none, unless it is only the beginning of
    the message, as the lists or the titler cut it. DELETE-BY: v0.1.75, with its route and `web/src/lib/handOverTitles.ts`."""
    from server.services import titler
    for n, (conversation_id, title, by) in enumerate(names, 1):
        if n % 100 == 0:
            await db.commit()                     # so a long list doesn't keep the database from everybody else
        title = cleaned(title)[:MAX_CHARS].strip()
        if not title or not conversation_id.strip() or len(conversation_id) > 100:
            continue
        if by == ARSLAN:
            opening = await _to_name(db, conversation_id)
            if opening is None or title in (beginning(opening[1]), cleaned(titler._fallback(_typed(opening[1])))):
                continue
        await _store(db, conversation_id, title, by, over=(ARSLAN,) if by == USER else ())
    await db.commit()
