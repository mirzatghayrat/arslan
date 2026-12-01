"""Deletion-aware model history. Display history remains untouched."""
from sqlalchemy import String, and_, cast, exists, or_, select

from server.db import session as db_session
from server.db.models import ArslanMessage, ArslanSummary, CompanionTask, MemorySuppression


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
