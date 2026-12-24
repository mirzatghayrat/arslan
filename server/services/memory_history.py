"""Deletion-aware model history. Display history remains untouched."""
from datetime import datetime

from sqlalchemy import Integer, String, and_, cast, exists, func, insert, literal, or_, select, update

from server.db import session as db_session
from server.db.models import (
    ArslanMessage, ArslanSummary, CompanionTask, MemoryDeletion, MemoryStoreState, MemorySuppression,
)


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
