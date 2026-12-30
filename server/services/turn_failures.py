"""How a chat turn that ended without its answer ended, and what a stopped one had said, read off its run.

Such a turn stores no message of its own: its user message is the last row it left. What happened is on the run
(`Run.status`, `Run.error_text`), so a reopened conversation (ws/arslan `_history`, `of`) and the conversation list
(`phone_reads.describe`, `last`) read it from there, by the one judgement of `_ended`, and nothing is stored twice. The
model's own history is not built from this: it learns of a failed or stopped turn as it did (`turn_context_facts.failed_turn`)."""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
from operator import attrgetter

from sqlalchemy import Row, bindparam, exists, func, or_, select, text

from arslan.companion.content_policy import masked
from server.db.models import ArslanMessage, Run, RunStep
from server.orchestrator.turn_context_facts import NOT_A_CHAT_TURN
from server.services import run_redact

#: The run's status, as the conversation list's `outcome` names it. A turn the user stopped is not one of these.
ENDED = ("failed", "interrupted")
#: The reason of a turn that ended because Arslan did: a task code. Also the `error_text` of a cancelled run nobody stopped.
INTERRUPTED = "process_interrupted"
#: How much of a stopped turn's text its conversation shows; the run's details hold all of it.
STOPPED_CHARS = 32_000
#: Until v0.1.68 an erase of a run's details left the run's copy of what it had said. A run from before this day (UTC) whose
#: prompt and steps are cleared may be one of those; a later one was cleared by its age alone (`run_redact.sweep`).
_ERASED_WHOLE_SINCE = datetime(2026, 12, 30)
#: The task each run was an attempt of. Resuming a turn's task runs its words again, with no new message.
_TASK_OF = text("SELECT j.value, a.task_id FROM companion_tasks AS t JOIN task_attempts AS a ON a.task_id = t.id, "
                "json_each(a.run_ids) AS j WHERE t.conversation_id IN :cids").bindparams(bindparam("cids", expanding=True))


async def _ended(db, messages: list[ArslanMessage], statuses: tuple[str, ...] = ENDED) -> dict[int, Row]:
    """By the id of the user message that started it, the run each turn among `messages` (in id order) ended in, where
    it ended in one of `statuses`: failed, or cut short by a restart."""
    from server.orchestrator.arslan import typed_text
    asked = [m for m in messages if m.role == "user" and m.run_id is None]   # with a run: read by that turn as it ran
    if not asked:
        return {}
    # The list asks for every conversation at each of its polls: only those with such a run are looked into.
    ran = (Run.kind == "host", Run.started_at >= min(m.timestamp for m in asked))
    cids = (await db.execute(select(Run.conversation_id).distinct().where(
        Run.conversation_id.in_({m.conversation_id for m in asked}), Run.status.in_(statuses), *ran))).scalars().all()
    if not cids:
        return {}
    runs, task_of, last_of = defaultdict(list), {}, {}
    for run_id, task_id in await db.execute(_TASK_OF, {"cids": cids}):
        task_of[run_id] = task_id
    for run in await db.execute(
            select(Run.id, Run.conversation_id, Run.started_at, Run.status, Run.error_kind, Run.error_text, Run.user_message)
            .where(Run.conversation_id.in_(cids), *ran).order_by(Run.started_at, Run.id)):
        runs[run.conversation_id].append(run)
        last_of[task_of.get(run.id, run.id)] = run
    ended, later = {}, {}
    for message in reversed(asked):
        cid = message.conversation_id
        words = typed_text(message.display_content or message.content)
        # Nothing stored names a message's run (only a saved-files record and an answer's receipt name the message), but
        # a message is stored as its turn begins, under the conversation's turn lock: its run is the one that started
        # after it, before the next message, with its words. The words too: undoing a turn deletes its messages and keeps
        # its run. Several such runs are one turn when they are one task's, resumed, and its last run is how it ended;
        # otherwise which is its own isn't known, and nothing is said.
        since, until = (bisect_left(runs[cid], at, key=attrgetter("started_at")) if at else None
                        for at in (message.timestamp, later.get(cid)))
        own = {task_of.get(run.id, run.id) for run in runs[cid][since:until] if typed_text(run.user_message) == words}
        later[cid] = message.timestamp
        if len(own) == 1 and (run := last_of[own.pop()]).status in statuses:
            ended[message.id] = run
    if ended:
        others = set((await db.execute(NOT_A_CHAT_TURN, {"run_ids": [run.id for run in ended.values()], "cids": cids})).scalars())
        ended = {message_id: run for message_id, run in ended.items() if run.id not in others}
    return ended


async def of(db, messages: list[ArslanMessage]) -> dict[int, dict]:
    """By the id of the user message that started it, each turn among `messages` (in id order) that failed or that a
    restart cut short, and has no reply: `{"run_id", "outcome", "reason"}`. `reason` is what the live view showed:
    the error's sentence, or a task code the window has words for.

    A service's own words can quote the key it refused, and this copy is read long after: a key in it is masked, here
    and not as the run is stored, since the runs of earlier versions are read too."""
    ended = await _ended(db, messages)
    answered = {m.run_id for m in messages if m.role != "user"}
    return {message_id: {"run_id": run.id, "outcome": run.status,
                         "reason": INTERRUPTED if run.status == "interrupted" else masked(run.error_text or "")}
            for message_id, run in ended.items() if run.id not in answered}


async def stopped(db, messages: list[ArslanMessage]) -> dict[int, dict]:
    """By the id of the user message that started it, each turn among `messages` (in id order) that was cut short and has no
    reply: `{"run_id", "by", "text", "after"}`. `by`: `user`, `limit` (its own time was up) or `shutdown`. `text`: what it had
    said, the run's own copy; of a longer one the beginning (`STOPPED_CHARS`), with `cut: True`. `after`: the message it
    stands under, the last one stored while it ran.

    For the window alone: it is no message, and nothing here reaches the model. None once the run's details are erased,
    which takes that copy (`run_redact.erase`; before v0.1.68 it didn't, `_ERASED_WHOLE_SINCE`)."""
    ended = await _ended(db, messages, ("cancelled", "failed"))
    answered = {m.run_id for m in messages if m.role != "user"}
    cut = {run.id: message_id for message_id, run in ended.items()
           if run.id not in answered and not run_redact.was_erased(run.id)}
    kept = exists().where(RunStep.run_id == Run.id, or_(*(RunStep.detail[key].as_string().is_not(None)
                                                          for key in ("args_full", "result_raw"))))
    out = {}
    for run in await db.execute(select(
            Run.id, Run.status, Run.error_text, Run.ended_at, func.substr(Run.final_output, 1, STOPPED_CHARS).label("text"),
            (func.length(Run.final_output) > STOPPED_CHARS).label("longer"),
            Run.execution_budget["stop_reason"].as_string().label("stop_reason")).where(
            Run.id.in_(cut), Run.final_output.is_not(None),
            or_(Run.started_at >= _ERASED_WHOLE_SINCE, Run.system_prompt.is_not(None), kept))):
        if run.status == "failed" and (run.error_text != "task_budget_exhausted" or run.stop_reason not in (None, "wall_seconds")):
            continue                    # it failed, or a count ended it: its error took its text off the window
        after = cut[run.id]
        for m in messages:
            if m.id <= cut[run.id]:
                continue
            if m.role == "user" and m.run_id is None:
                break                   # the next turn's
            if m.run_id == run.id or m.timestamp and run.ended_at and m.timestamp <= run.ended_at:
                after = m.id
        out[cut[run.id]] = {"run_id": run.id, "text": run.text, "after": after, **({"cut": True} if run.longer else {}),
                            "by": "limit" if run.status == "failed" or run.stop_reason == "wall_seconds"
                            else "shutdown" if run.error_text == INTERRUPTED else "user"}
    return out


async def last(db, ids: list[str]) -> dict[str, tuple[int, str]]:
    """How the last turn of each conversation in `ids` ended, where it failed or a restart cut it short, without its
    reply or with one that broke off partway (K8a): its user message's id and the outcome."""
    asked = (await db.execute(select(ArslanMessage).where(ArslanMessage.id.in_(
        select(func.max(ArslanMessage.id)).where(ArslanMessage.conversation_id.in_(ids), ArslanMessage.role == "user",
                                                 ArslanMessage.run_id.is_(None))
        .group_by(ArslanMessage.conversation_id))).order_by(ArslanMessage.id))).scalars().all()
    ended = await _ended(db, asked)
    if not ended:
        return {}
    replied = dict((await db.execute(select(ArslanMessage.conversation_id, func.max(ArslanMessage.run_id)).where(
        ArslanMessage.conversation_id.in_({run.conversation_id for run in ended.values()}), ArslanMessage.role != "user",
        ArslanMessage.run_id.is_not(None)).group_by(ArslanMessage.conversation_id))).all())
    # A later run's reply (a schedule's) is the conversation's last word; an earlier attempt's isn't.
    return {run.conversation_id: (message_id, run.status) for message_id, run in ended.items()
            if (reply := replied.get(run.conversation_id, 0)) < run.id
            or reply == run.id and run.error_kind == "model_error_after_text"}
