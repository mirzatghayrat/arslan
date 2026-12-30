"""Deletion-aware model history. Display history remains untouched."""
import logging
from datetime import datetime

from sqlalchemy import Integer, String, and_, cast, delete, exists, func, insert, literal, or_, select, update

from server.db import session as db_session
from server.db.models import (
    ArslanMessage, ArslanSummary, CompanionTask, MemoryDeletion, MemoryRead, MemoryStoreState, MemorySuppression,
)

logger = logging.getLogger(__name__)


def suppressed_message():
    """Whether a message (correlated to ArslanMessage) is a deleted memory's source, kept from any model from then on.
    A conversation source can have derived replies with no exact provenance: its pre-deletion context is excluded
    conservatively, not its later turns. `eligible_messages` (a conversation's own history) and conversation_search
    (any other conversation's words, v0.1.66 privacy fix B) both read it."""
    return exists(select(MemorySuppression.source_kind).where(or_(
        and_(MemorySuppression.source_kind == "message_id",
             MemorySuppression.source_id == cast(ArslanMessage.id, String)),
        and_(MemorySuppression.source_kind == "run_id",
             MemorySuppression.source_id == cast(ArslanMessage.run_id, String)),
        and_(or_(
             and_(MemorySuppression.source_kind == "conversation_id",
                  MemorySuppression.source_id == ArslanMessage.conversation_id),
             and_(MemorySuppression.source_kind == "task_id", exists(
                 select(CompanionTask.id).where(
                     CompanionTask.id == MemorySuppression.source_id,
                     CompanionTask.conversation_id == ArslanMessage.conversation_id
                 ).correlate(MemorySuppression, ArslanMessage))),
             ),
             or_(ArslanMessage.timestamp.is_(None),
                 ArslanMessage.timestamp <= MemorySuppression.cutoff_at)),
    )))


def sent_before_a_delete():
    """Whether a message (correlated to ArslanMessage) was sent before a memory was deleted and stored after it: it may
    have waited for a running turn, or hours on the phone. It teaches nothing, as those stored before the delete.
    Unlike them it stays in the model's history: a turn after the delete answered it."""
    return exists(select(MemorySuppression.source_kind).where(
        MemorySuppression.source_kind == "sent_before",
        MemorySuppression.source_id == cast(ArslanMessage.id, String)))


def sent_since_every_delete():
    """Whether a message (correlated to ArslanMessage) was sent after the newest delete of a memory, from whatever
    conversation: only such a message teaches facts or practices. Another conversation may have named the deleted thing
    too, and nothing records that (a fact known already is skipped). What was stored by then (`stored_by_a_delete`,
    written by `MemoryRepository._erase`) goes by its id, whatever the clock did or does; only a delete by an older
    version, which left no such row, goes by its time. Undoing a turn is no delete: what another conversation says
    stands."""
    ids = MemorySuppression.source_kind == "stored_by_a_delete"
    stored = select(func.max(cast(MemorySuppression.source_id, Integer))).where(ids).scalar_subquery()
    timed = select(func.max(MemoryDeletion.created_at)).where(
        MemoryDeletion.created_at.not_in(select(MemorySuppression.cutoff_at).where(ids))).scalar_subquery()
    return and_(~sent_before_a_delete(), ArslanMessage.id > func.coalesce(stored, 0),
                or_(timed.is_(None), ArslanMessage.timestamp > timed))


async def teaches(db, message_id: int | None) -> bool:
    """`sent_since_every_delete` for one message. One that is gone has no time: it does only when none was deleted."""
    return bool(await db.scalar(select(or_(
        ~exists(select(MemoryDeletion.id)),
        exists(select(ArslanMessage.id).where(ArslanMessage.id == message_id, sent_since_every_delete()))))))


async def turn_teaches(db) -> bool:
    """`teaches` for the message of the turn, or of the job after it, that is running."""
    from server.services import personal_context
    turn = personal_context.current()
    return await teaches(db, turn.source_message_id if turn is not None else None)


async def hold_deletes(db) -> None:
    """Before a check that what is stored next still teaches: SQLite's write lock, so that a delete was seen by the check
    or waits until this transaction ends."""
    await db.execute(update(MemoryStoreState).values(id=MemoryStoreState.id))


async def mark_sent_before(db, message_id: int, said_at: datetime | None) -> None:
    """In the transaction that stores a user message: `sent_before_a_delete` holds for it when a memory was deleted since
    `said_at`, or ever, when that isn't known or hasn't come yet: the clock was ahead then. So it was at a delete dated
    after now, which counts for no message whose time is known."""
    now = datetime.utcnow()
    since = [MemoryDeletion.created_at.between(said_at, now)] if said_at is not None and said_at <= now else []
    await db.execute(insert(MemorySuppression).from_select(
        ["source_kind", "source_id", "entry_id", "cutoff_at", "created_at"],
        select(literal("sent_before"), literal(str(message_id)), MemoryDeletion.entry_id, MemoryDeletion.created_at,
               literal(now)).where(*since).order_by(MemoryDeletion.created_at.desc()).limit(1)))


def eligible_messages(conversation_id):
    return select(ArslanMessage).where(
        ArslanMessage.conversation_id == conversation_id, ~suppressed_message())


async def dependencies_current(snapshot):
    async with db_session.AsyncSessionLocal() as db:
        for conversation_id, message_ids, summary_ids in snapshot:
            ids = tuple(message_ids)
            for offset in range(0, len(ids), 200):
                batch = ids[offset:offset + 200]
                found = set((await db.scalars(eligible_messages(conversation_id)
                    .with_only_columns(ArslanMessage.id)
                    .where(ArslanMessage.id.in_(batch)))).all())
                if found != set(batch):
                    return False
            if summary_ids:
                found = set((await db.execute(select(ArslanSummary.id, ArslanSummary.updated_at).where(
                    ArslanSummary.conversation_id == conversation_id,
                    ArslanSummary.id.in_([identity for identity, _ in summary_ids])))).all())
                if found != set(summary_ids):
                    return False
    return True


# -- up to where the user's messages were read for notes (0113, `MemoryRead`) ---------------------------------------

async def read_to(db, conversation_id: str) -> int:
    """The newest message a successful reading covered; 0 when nothing was read yet."""
    return await db.scalar(select(func.max(MemoryRead.read_to)).where(
        MemoryRead.conversation_id == conversation_id)) or 0


async def mark_read(db, conversation_id: str, newest: int) -> None:
    """The user's messages up to `newest` were read. Nothing when it is gone: its turn was undone, or its conversation
    deleted, while they were read."""
    await _read(db, ArslanMessage.id == newest, conversation_id)


async def pass_over(db, conversation_id: str, before: int | None = None) -> None:
    """What the user said here so far (`before`: only what came before that message) and no call has read never is: it
    was said while learning was off, or before it was and no call could read it. A row for each message, which also
    keeps it out of the context (`passed_over`)."""
    said = [ArslanMessage.id > await read_to(db, conversation_id)]
    given_up = await _read(db, and_(*said, *([ArslanMessage.id < before] if before is not None else [])),
                           conversation_id, passed=True)
    if given_up:
        logger.info("memory reads: %d messages are never read, learning is or was off", given_up)


def passed_over():
    """Whether a message (correlated to ArslanMessage) was said while learning was off (`pass_over`)."""
    return exists(select(MemoryRead.read_to).where(
        MemoryRead.conversation_id == ArslanMessage.conversation_id, MemoryRead.read_to == ArslanMessage.id,
        MemoryRead.passed))


async def _read(db, which, conversation_id: str, *, passed: bool = False) -> int:
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    done = await db.execute(sqlite_insert(MemoryRead).from_select(
        ["conversation_id", "read_to", "passed"], select(
            ArslanMessage.conversation_id, ArslanMessage.id, literal(passed)).where(
            ArslanMessage.conversation_id == conversation_id, ArslanMessage.role == "user", which))
        .on_conflict_do_nothing())
    return done.rowcount


async def unread_from(db, conversation_id: str, first: int) -> None:
    """The turns from message `first` on are undone, and what they taught with them. The mark goes back to where it
    was before them: an earlier message that only such a turn's reading had covered is read again."""
    await db.execute(delete(MemoryRead).where(
        MemoryRead.conversation_id == conversation_id, MemoryRead.read_to >= first))
