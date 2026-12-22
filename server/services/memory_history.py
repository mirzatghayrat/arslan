"""Deletion-aware model history. Display history remains untouched."""
from datetime import datetime

from sqlalchemy import Integer, String, and_, cast, exists, func, insert, literal, or_, select

from server.db import session as db_session
from server.db.models import ArslanMessage, ArslanSummary, CompanionTask, MemoryDeletion, MemorySuppression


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
    written by `MemoryRepository._erase`) goes by its id, whatever the clock did; a delete by an older version left only
    its time. Undoing a turn is no delete: what another conversation says stands."""
    deleted = select(func.max(MemoryDeletion.created_at)).scalar_subquery()
    stored = select(func.max(cast(MemorySuppression.source_id, Integer))).where(
        MemorySuppression.source_kind == "stored_by_a_delete").scalar_subquery()
    return or_(deleted.is_(None), and_(~sent_before_a_delete(), ArslanMessage.timestamp > deleted,
                                       ArslanMessage.id > func.coalesce(stored, 0)))


async def teaches(db, message_id: int | None) -> bool:
    """`sent_since_every_delete` for one message. One that is gone has no time: it does only when none was deleted."""
    return bool(await db.scalar(select(or_(
        ~exists(select(MemoryDeletion.id)),
        exists(select(ArslanMessage.id).where(ArslanMessage.id == message_id, sent_since_every_delete()))))))


async def mark_sent_before(db, message_id: int, said_at: datetime | None) -> None:
    """In the transaction that stores a user message: `sent_before_a_delete` holds for it when a memory was deleted since
    `said_at`, or ever, when that isn't known."""
    since = [MemoryDeletion.created_at >= said_at] if said_at is not None else []
    await db.execute(insert(MemorySuppression).from_select(
        ["source_kind", "source_id", "entry_id", "cutoff_at", "created_at"],
        select(literal("sent_before"), literal(str(message_id)), MemoryDeletion.entry_id, MemoryDeletion.created_at,
               literal(datetime.utcnow())).where(*since).order_by(MemoryDeletion.created_at.desc()).limit(1)))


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
