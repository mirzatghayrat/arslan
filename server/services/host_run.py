"""Host-answer lifecycle: persisted Run, shared cancellation, trace and reconnect.

The callback contains conversational behavior; this module owns execution state.
Host runs are not spawn evolution samples and never schedule an automatic judge.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import replace

from arslan.aio import first_step, uncut
from arslan.llm import usage_sink
from arslan.execution_budget import BudgetExceeded, governed, wall_clock_expired
from server.orchestrator import run_trace
from contextvars import ContextVar

from server.services import (background_tasks, checkpoints, execution_context, opened_pages, run_recorder, run_redact,
                             run_registry, run_temp, steering, turn_failures)

# K8a: a failure the run's answer did not end with an `error` frame for (a holder per run: a child task
# writes into the same dict).
_failure: ContextVar[dict | None] = ContextVar("host_run_failure", default=None)


def _said(exc: Exception) -> str:
    """What the window's error frame says for an exception that ends a turn (ws/arslan `run_with_confirm_frames`). Never
    empty: a run with no error text is recorded as completed."""
    if isinstance(exc, BudgetExceeded):
        return "task_budget_exhausted"
    if isinstance(exc, TimeoutError):
        return "task_execution_failed"
    return str(exc) or type(exc).__name__


def note_failure(kind: str, text: str = "") -> None:
    """K8a (⓪Plan Q2): the run failed though its answer ended normally (the model stopped after part of it
    was shown). It is recorded as failed, with no `error` frame: the window would drop the text the phone
    kept, and the stored answer is what was shown."""
    holder = _failure.get()
    if holder is not None:
        holder.setdefault("kind", kind)
        holder.setdefault("text", text or kind)


# v0.1.69: set once the model's own final text is the run's reply; nothing else is an answer (background_tasks.over).
_accepted: ContextVar[dict | None] = ContextVar("host_run_accepted", default=None)


def note_answered() -> None:
    """The model's own final text was accepted as this run's reply (`turn_answer.finish`, the one caller). A text of
    Arslan's own that closes a turn never says so, so a new kind of it counts as no answer by itself."""
    holder = _accepted.get()
    if holder is not None:
        holder["answer"] = True


# A chat turn the tool loop stopped short of its answer (its `stop_reason`: the work limit, the no-progress breaker,
# or a stream the model ended after part of the answer): the window's turn then ends as "needs_review", as a
# background job does, never "ok" (`ws.arslan.run_with_confirm_frames`). A holder per turn, opened by the socket
# around the turn: the run's child task shares the same dict. In process only.
_turn_stop: ContextVar[dict | None] = ContextVar("host_turn_stop", default=None)


@contextmanager
def watching_stop() -> Iterator[dict]:
    """The holder for one turn: it names the loop's stop reason once the turn has one, and is empty otherwise."""
    holder: dict = {}
    token = _turn_stop.set(holder)
    try:
        yield holder
    finally:
        _turn_stop.reset(token)


def note_stop(reason: object) -> None:
    """The turn's answer came back with this stop reason (None: it finished). No-op outside `watching_stop`."""
    holder = _turn_stop.get()
    if holder is not None and isinstance(reason, str) and reason:
        holder.setdefault("reason", reason)


@governed
async def execute(conversation_id: str, user_message: str, emit: Callable[[dict], None],
                  body: Callable[[Callable[[dict], None]], Awaitable[str | None]],
                  *, has_images: bool = False, kind: str = "host", name: str = "Arslan",
                  announce: bool = True) -> str | None:
    # A stop may land at any await, and a run whose row exists gets its end: `run` below writes it.
    recorder, stopped = await uncut(run_recorder.RunRecorder.start(
        conversation_id=conversation_id, spawn_name=name,
        user_message=user_message, kind=kind, has_images=has_images,
    ))
    began = False
    tee = recorder.tee(emit)
    chunks: list[str] = []
    summary_id = None
    error = None
    failure: dict = {}
    accepted: dict = {}
    answered = False
    stopping = None

    def capture(event: dict) -> None:
        nonlocal summary_id, error
        event = {**event, "run_id": recorder.run_id}
        if event.get("type") == "stream_start":
            return  # The lifecycle emits the preamble before context retrieval begins.
        if event.get("type") == "stream_chunk":
            chunks.append(event.get("content") or "")
        if event.get("type") == "stream_restart":
            chunks[:] = [event.get("keep") or ""]      # K8a: earlier steps' text stays; the replaced step goes
        if event.get("type") == "stream_end":
            summary_id = event.get("message_id")
            # As a reload has it (`reply_extras`): a stored reply alone, and none once its run's details were erased.
            if run_redact.erased_going(recorder.run_id):
                event.pop("links_text", None)
            elif type(summary_id) is int and (pages := opened_pages.live()):
                event["opened_pages"] = pages
        if event.get("type") == "error":
            error = event.get("message") or "host execution failed"
        tee(event)

    async def finalize(output: str, *, cancelled: bool = False) -> None:
        usage = usage_sink.detail()
        prompt = run_trace.prompt()
        await recorder.finalize(
            summary_message_id=summary_id, full_output=output,
            model=usage["model"], provider=usage["provider"],
            tokens_in=usage["tokens_in"], tokens_out=usage["tokens_out"], input_total=usage["input_total"],
            usd=usage_sink.priced(usage["buckets"]), priced=True,   # #1299: by cache tier, as the chat footer
            tokens_estimated=usage["tokens_in"] is None,
            error_kind="HostError" if error else failure.get("kind"), error_text=error or failure.get("text"),
            system_prompt=prompt["system_prompt"], injected_kb=prompt["injected_kb"],
            injected_kb_sources=prompt.get("injected_kb_sources"),
            status_override="cancelled" if cancelled else None,
            read_outside=run_trace.outside(),         # INB2: None when no turn of the run ended
        )

    async def stop_background(*, by_user: bool) -> None:
        nonlocal stopping
        stopping = background_tasks.stop_run(recorder.run_id, conversation_id, by_user=by_user)
        try:
            await asyncio.shield(stopping)
        except asyncio.CancelledError:
            pass                    # stopped twice: that goes on, and the run's record is still written

    async def run() -> str | None:
        nonlocal error, answered, began
        began = True
        _failure.set(failure)
        _accepted.set(accepted)
        from server.services import personal_context
        ctx = personal_context.current()
        memory_scope = personal_context.bind(replace(ctx, run_id=f"run:{recorder.run_id}",
            source_run_id=recorder.run_id)) if ctx else nullcontext()
        with memory_scope, usage_sink.collecting(), run_trace.collecting(), execution_context.bind_run(recorder.run_id):
            if announce:  # background jobs (0.1.42) show a card, never a typing bubble
                tee({"type": "stream_start", "source": "arslan", "run_id": recorder.run_id, "answers": steering.answers()})
            try:
                if stopped or getattr(recorder.refused, "code", None) == "task_cancelled":
                    raise asyncio.CancelledError
                if recorder.refused is not None:
                    raise recorder.refused
                output = await body(capture)
                await finalize(output or "".join(chunks))
                answered = bool(accepted) and not error      # an error after it: its text was not the reply
                return output
            except asyncio.CancelledError:
                # The turn's own time limit cancels it as the user's stop does: a limit is a failure, as a budget stop
                # in the loop is, with the code the window is sent for it.
                if limit := wall_clock_expired():
                    error = "task_budget_exhausted"
                # v0.1.69: what stops with it in the background (`stop_run`), as a command its call still waited for does
                from server.services import background_jobs, sub_sessions, task_service
                by_user = not limit and (sub_sessions.was_stopped(recorder.run_id) or background_jobs.was_stopped())
                await stop_background(by_user=by_user)
                task = task_service.current()
                by = ("limit" if limit else "user" if by_user or run_registry.was_stopped(recorder.run_id)
                      or task is not None and task.stopped or getattr(recorder.refused, "code", None) == "task_cancelled"
                      else "shutdown")
                if by == "shutdown":        # only said beside the status, which stays what a stop's is
                    failure["text"] = turn_failures.INTERRUPTED
                await finalize("".join(chunks), cancelled=not limit)
                tee({"type": "run_cancelled", "run_id": recorder.run_id, "by": by,
                     **({"erased": True} if run_redact.was_erased(recorder.run_id) else {})})
                raise
            except Exception as exc:
                error = _said(exc)
                # #1378: a material was taken out of its project, or the project changed: a stop as the user's own is, so
                # what it had in the background ends with it, and nothing that is left wakes a turn
                if getattr(exc, "code", None) == "task_project_changed":
                    await stop_background(by_user=True)
                await finalize("".join(chunks))
                raise
            finally:
                # v0.1.69: a command whose end a wait of this run returned is told by the model's answer, or now
                background_tasks.over(recorder.run_id, answered=answered)
                if stopping is not None:
                    background_tasks.say_left(stopping)
                # 0.1.63 S3: how the run left its folder, however it ended, while its id is bound.
                await checkpoints.finish(recorder.run_id)
                # SBX-3 §1a: the run's own temp folder goes with it, unless a process it started is left (#1263: also
                # one that left its group, `run_temp._Uses`).
                run_temp.finish(recorder.run_id)

    try:
        while True:
            task = asyncio.create_task(run())
            # A background job (announce=False) is not the chat's turn: never replayed on reconnect.
            run_registry.register(recorder.run_id, conversation_id, task, recorder=recorder, replay=announce)
            if stopped:
                await first_step()
            try:
                return await task
            except asyncio.CancelledError:
                if began:
                    raise
                stopped = True      # cancelled before its first step, so nothing in `run` ran: once more, for the end alone
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            task.cancel()
            raise
        if not task.cancelled():
            task.cancel()
            raise
        return None  # User cancelled this Run; keep the WebSocket receive loop alive.
    finally:
        run_registry.unregister(recorder.run_id, conversation_id)
