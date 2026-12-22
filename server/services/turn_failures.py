"""How a chat turn that ended without its answer ended, read off its run.

Such a turn stores no message of its own: its user message is the last row it left. What happened is on the run
(`Run.status`, `Run.error_text`), so a reopened conversation (ws/arslan `_history`) and the conversation list
(`phone_reads.describe`) read it from there and nothing is stored twice. The model's own history is not built from
this: it learns of a failed turn as it did (`turn_context_facts.failed_turn`)."""
from __future__ import annotations

from sqlalchemy import select

from arslan.companion.content_policy import contains_credential
from server.db.models import ArslanMessage, Run
from server.orchestrator.turn_context_facts import NOT_A_CHAT_TURN

#: The run's status, as the conversation list's `outcome` names it. A turn the user stopped is not one of these.
ENDED = ("failed", "interrupted")


async def of(db, messages: list[ArslanMessage]) -> dict[int, dict]:
    """By the id of the user message that started it, each turn among `messages` (in id order) that failed or that a
    restart cut short, and has no reply: `{"run_id", "outcome", "reason"}`. `reason` is what the live view showed:
    the error's sentence, or a task code the window has words for."""
    from server.orchestrator.arslan import typed_text
    asked = [m for m in messages if m.role == "user"]
    if not asked:
        return {}
    answered = {m.run_id for m in messages if m.role != "user"}
    runs = (await db.execute(
        select(Run.id, Run.conversation_id, Run.started_at, Run.status, Run.error_text, Run.user_message)
        .where(Run.conversation_id.in_({m.conversation_id for m in asked}), Run.kind == "host",
               Run.started_at >= min(m.timestamp for m in asked)).order_by(Run.id))).all()
    ended = {}
    for at, message in enumerate(asked):
        later = next((m.timestamp for m in asked[at + 1:] if m.conversation_id == message.conversation_id), None)
        text = typed_text(message.display_content or message.content)
        # Nothing stored names a message's run (only a saved-files record and an answer's receipt name the message), but
        # a message is stored as its turn begins, under the conversation's turn lock: its run is the one that started
        # after it, before the next message, with its words. The words too: undoing a turn deletes its messages and keeps
        # its run. More than one such run: which is its own isn't known, and nothing is said.
        run, *others = [r for r in runs if r.conversation_id == message.conversation_id
                        and r.started_at >= message.timestamp and (later is None or r.started_at < later)
                        and typed_text(r.user_message) == text] or [None]
        if run is None or others or run.status not in ENDED or run.id in answered or (await db.execute(
                NOT_A_CHAT_TURN, {"run_id": run.id, "cid": run.conversation_id})).first() is not None:
            continue
        reason = "process_interrupted" if run.status == "interrupted" else run.error_text or ""
        ended[message.id] = {"run_id": run.id, "outcome": run.status,
                             # a provider's own words can quote the key it refused; this copy is read long after
                             "reason": "" if contains_credential(reason) else reason}
    return ended
