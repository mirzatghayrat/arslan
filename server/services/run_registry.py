"""server/services/run_registry.py

In-flight run registry — the cancellation seam (S3-M1) and the conversation
sink registry (S3-M2).

`host_run.execute` registers the asyncio.Task executing each Run, keyed by
run_id with a conversation index; `POST /runs/{id}/cancel` resolves the task
and cancels it. The CancelledError surfaces inside host_run.execute, which
finalizes the Run as 'cancelled'. Process-local by design: a run only exists
in the process executing it (a run that died with a previous process is the
boot reaper's job — see run_reaper.mark_interrupted_runs).

S3-M2 sink registry: frames outlive any single socket. Each WS connection
attaches a sink (its queue-emit) per conversation; `make_emit(conversation_id)`
hands a turn a fan-out emit that delivers every frame to whatever
sinks are attached at that moment — zero sinks means frames drop here (the
RunRecorder journal still captures them via tee). Reattach contract: a
connecting socket must pair `journal_snapshots(conversation_id)` +
`attach_sink(...)` in ONE synchronous block (no await between) so a frame
broadcast concurrently is either in the snapshot or delivered live — never
both, never neither. `journal_snapshots` therefore stays synchronous.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, Callable

_tasks: dict[int, asyncio.Task] = {}
_by_conversation: dict[str, set[int]] = {}
_sinks: dict[str, set[Callable[[dict], None]]] = {}  # conversation -> live emit sinks
_recorders: dict[int, Any] = {}  # run_id -> RunRecorder (journal access for reattach)
# 0.1.42: runs that are not the conversation's own turn (background jobs). They
# stay cancellable and recorded, but a reconnecting tab must not replay them as
# if the chat itself were busy — the job's card is its only face.
_no_replay: set[int] = set()
_stopped: set[int] = set()  # live runs somebody stopped (`cancel`), until they are over


def register(
    run_id: int, conversation_id: str, task: asyncio.Task, *, recorder: Any | None = None,
    replay: bool = True,
) -> None:
    _tasks[run_id] = task
    if not replay:
        _no_replay.add(run_id)
    _by_conversation.setdefault(conversation_id, set()).add(run_id)
    if recorder is not None:
        _recorders[run_id] = recorder


def unregister(run_id: int, conversation_id: str) -> None:
    _tasks.pop(run_id, None)
    _recorders.pop(run_id, None)
    _no_replay.discard(run_id)
    _stopped.discard(run_id)
    runs = _by_conversation.get(conversation_id)
    if runs is not None:
        runs.discard(run_id)
        if not runs:
            _by_conversation.pop(conversation_id, None)


def get(run_id: int) -> asyncio.Task | None:
    return _tasks.get(run_id)


def began(run_id: int | None) -> float | None:
    """When a run still going started: before it read its conversation. None for one that isn't registered."""
    recorder = _recorders.get(run_id)
    return recorder.started_at.replace(tzinfo=UTC).timestamp() if recorder is not None else None


def active_for(conversation_id: str) -> list[int]:
    return sorted(_by_conversation.get(conversation_id, set()))


def cancel(run_id: int) -> bool:
    """Cancel the live task for run_id. False when unknown or already finished."""
    task = _tasks.get(run_id)
    if task is None or task.done():
        return False
    _stopped.add(run_id)
    task.cancel()
    return True


def was_stopped(run_id: int) -> bool:
    """Whether a run still registered was stopped by `cancel`, and not cut by a limit or by Arslan quitting."""
    return run_id in _stopped


def attach_sink(conversation_id: str, sink: Callable[[dict], None]) -> None:
    _sinks.setdefault(conversation_id, set()).add(sink)


def detach_sink(conversation_id: str, sink: Callable[[dict], None]) -> None:
    """Idempotent: discard the sink; drop the conversation entry once empty."""
    sinks = _sinks.get(conversation_id)
    if sinks is None:
        return
    sinks.discard(sink)
    if not sinks:
        _sinks.pop(conversation_id, None)


def watched() -> list[str]:
    """The conversations a window is open on."""
    return list(_sinks)


def make_emit(conversation_id: str, *, skip: Callable[[dict], None] | None = None) -> Callable[[dict], None]:
    """Fan-out emit for one conversation: delivers ev to every currently-attached
    sink. The sink set is snapshotted per call (a sink may detach mid-iteration)
    and each sink is isolated — a broken sink (dead socket) must not break the
    others or the dispatch. No sinks -> drop silently (journal has them via tee).
    `skip` (S2a-1b): one sink left out — the Bridge's, for a card only a Mac window may approve.
    """

    def _emit(ev: dict) -> None:
        for sink in tuple(_sinks.get(conversation_id, ())):
            if sink is skip:
                continue
            try:
                sink(ev)
            except Exception:  # noqa: BLE001 — a broken sink (a dead socket) never stops the others; the journal has the event
                pass

    return _emit


def journal_snapshots(conversation_id: str) -> list[tuple[int, list[dict]]]:
    """SYNC: [(run_id, copy of the recorder journal's events)] for the
    conversation's active runs, ascending run_id. Runs without a registered
    recorder are skipped. Must stay synchronous — the reattaching caller pairs
    this atomically (no await between) with attach_sink so no frame is lost
    or duplicated across the snapshot/live boundary.

    Each event is a copy with `age_ms`: how long ago it happened. An age, never a
    time, so a window whose clock is off still counts from the right moment.
    """
    now = datetime.utcnow()
    out: list[tuple[int, list[dict]]] = []
    for run_id in active_for(conversation_id):
        recorder = _recorders.get(run_id)
        if recorder is None or run_id in _no_replay:
            continue
        # Skip finalized runs: a finalized run's output is already in history
        # (its summary message persisted). During an auto-continue chain the
        # PARENT run stays registered (until the outer finally) after it has
        # already finalized and tee'd stream_end — replaying its journal would
        # duplicate the summary item (same message_id → duplicate React key)
        # on every reconnect for the whole of round 2+.
        if getattr(recorder, "_finalized", False):
            continue
        events = [{**ev, "age_ms": max(0, int((now - ts).total_seconds() * 1000))} for (ts, ev) in recorder._events]
        # 0.1.59: an answered run is in history too. A host run stays registered after its
        # stream_end through the post-answer work (lesson, task review) until finalize; replaying
        # it there showed the answer twice — and when the hidden window's socket dropped again
        # mid-replay, a frozen half copy plus a "working" row with a running timer.
        if any(ev.get("type") == "stream_end" for ev in events):
            continue
        out.append((run_id, events))
    return out
