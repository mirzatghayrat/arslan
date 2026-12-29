"""Records one turn as a Run + ordered RunSteps.

A RunRecorder is created at the start of host_run.execute (an Arslan turn; replay
arms, the other creator, went with the expert dispatcher in C7b-4); its tee() wraps the EventSink so every
emitted event is both forwarded live AND timestamped for step derivation.
finalize() persists steps and links the summary message. (Judge scoring went in
C7c-5a: every run is kind="host", which was never scored.)
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Literal

from sqlalchemy import case, update

from arslan.llm import usage_sink
from server.db import session as db_session
from server.db.models import ArslanMessage, Run, RunStep
from server.services import background_tasks, memory_snapshot_guard, opened_pages, run_redact

RUN_RAW_CAP = 2000   # per-tool args_full / result_raw truncation cap
RUN_ERR_CAP = 2000   # error_text truncation cap
CHECKPOINT_INTERVAL = 0.5
CHECKPOINT_CHARS = 262_144

logger = logging.getLogger(__name__)


# E2: the `runs.continuation` column is now authoritative — start() persists the flag on the
# Run row and score() reads run.continuation directly (no extra query; the row is already loaded).
# This registry is retained only as a transitional in-memory mirror for any synchronous caller
# of is_continuation() (a run_id can be checked without a DB round-trip). start() keeps it in sync.
_continuation_run_ids: set[int] = set()


def is_continuation(run_id: int) -> bool:
    """True when this run was recorded as an auto-continue (continuation) round.

    Transitional sync shim. The authoritative source is the `runs.continuation` column,
    which score() reads directly; this mirror only exists for sync callers that hold a
    run_id but no DB session.
    """
    return run_id in _continuation_run_ids


def shown_text(events) -> str:
    """The answer the frames showed: the stream_chunk contents, where a stream_restart starts over from its `keep`
    (K8a: a guard that sends back a step's text which already went out replaces that step's text)."""
    parts: list[str] = []
    for ev in events:
        if ev.get("type") == "stream_restart":
            parts = [str(ev.get("keep") or "")]
        elif ev.get("type") == "stream_chunk":
            parts.append(str(ev.get("content") or ""))
    return "".join(parts)


def sites_reached(records: list[set] | None) -> dict:
    """The sites a command reached (`run_trace.note_net`, `net_policy.record_of`): none is an answer too, no
    record at all isn't, nor is one that failed (`run_trace.counting`)."""
    from server.orchestrator import run_trace
    from server.services import net_policy
    with run_trace.counting():
        return {"net_reached": net_policy.record_of(records)} if records else {}
    return {}


def _said(event: dict) -> dict:
    """The narration an escalation took with it (v0.1.66), as its step's detail carries it."""
    return {"narration": event["narration"]} if event.get("narration") else {}


class RunRecorder:
    def __init__(self, run_id: int, started_at: datetime,
                 spawn_name: str | None = None, continuation: bool = False, kind: str = "live",
                 memory_snapshot_token: tuple[str, int] | None = None) -> None:
        self.run_id = run_id
        self.started_at = started_at
        self.spawn_name = spawn_name
        self.continuation = continuation
        self.kind = kind
        self.memory_snapshot_token = memory_snapshot_token
        self._events: list[tuple[datetime, dict]] = []
        # RL1: the call serial (`run_trace.current_call`) each tool event arrived under, by its index in _events; and
        # each derived tool step's, by the step's id (steps are dicts written as RunStep rows, so no extra key).
        self._event_calls: dict[int, int] = {}
        self._step_calls: dict[int, int] = {}
        self._refused_steps: set[int] = set()
        # Two-flag finalize latch (review I1 + residual): _finalizing blocks true
        # re-entrancy from entry; _finalized flips only AFTER the commit landed, so a
        # pre-commit cancel (write rolled back) clears the latch and lets the cancel
        # handler's second finalize run against the clean state.
        self._finalizing = False
        self._finalized = False
        self._checkpoint_task: asyncio.Task | None = None
        self.refused: Exception | None = None       # why its task didn't take it (stopped meanwhile): the run ends with it

    @classmethod
    async def start(
        cls,
        *,
        conversation_id: str,
        spawn_name: str | None,
        user_message: str,
        continuation: bool = False,
        kind: str = "live",
        has_images: bool = False,
    ) -> "RunRecorder":
        started = datetime.utcnow()
        async with db_session.AsyncSessionLocal() as db:
            snapshot_token = await memory_snapshot_guard.capture(db)
            run = Run(
                conversation_id=conversation_id,
                spawn_name=spawn_name,
                user_message=user_message or "",
                # T11: recorded, never inferred. This run cannot be replayed
                # faithfully if it is True, and replay_gate.build_corpus keeps
                # it out of the exam on exactly this fact.
                has_images=has_images,
                started_at=started,
                status="recording",
                task_tokens=0,
                # E2: this is the live path — quarantine old data via epoch, mark real turns
                # kind='live', and persist the continuation flag on the row (authoritative;
                # score() reads run.continuation directly). E3: kind='replay' marks a hermetic
                # evolution arm — epoch stays 1 but the terminal status ('replayed', set in
                # finalize) keeps it out of every scoring/reaper query.
                kind=kind,
                epoch=1,
                continuation=continuation,
            )
            db.add(run)
            await db.commit()
            await db.refresh(run)
            run_id = run.id
        if continuation:
            _continuation_run_ids.add(run_id)
        from server.services.task_service import current as current_task
        recorder = cls(run_id, started, spawn_name, continuation, kind, snapshot_token)
        if current_task() is not None:
            try:
                await current_task().link_run(run_id)
            except Exception as exc:  # noqa: BLE001 — raised by `host_run.execute`, which writes the run's end first
                recorder.refused = exc
        return recorder

    def tee(self, emit: Callable[[dict], None]) -> Callable[[dict], None]:
        def _emit(ev: dict) -> None:
            self._events.append((datetime.utcnow(), ev))
            if ev.get("type") in ("tool_call", "tool_result"):
                from server.orchestrator import run_trace
                call = run_trace.current_call()
                if call is not None:
                    self._event_calls[len(self._events) - 1] = call
                    # v0.1.66 reply area: the window keys a step's row by it (a card drawn at its step). The recorded
                    # event stays as it was; only the frame passed on carries it.
                    ev = {**ev, "call": call}
            if (ev.get("type") == "stream_chunk" and not self._finalizing
                    and not self._finalized
                    and (self._checkpoint_task is None or self._checkpoint_task.done())):
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    pass  # Synchronous inspection/test clients cannot schedule a writer.
                else:
                    self._checkpoint_task = loop.create_task(self._checkpoint_later())
            emit(ev)

        return _emit

    async def _checkpoint_later(self) -> None:
        try:
            await asyncio.sleep(CHECKPOINT_INTERVAL)
            await self.flush_checkpoint()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Run %s partial-output checkpoint failed: %s", self.run_id, type(exc).__name__)

    async def flush_checkpoint(self) -> None:
        """Durable partial output, not an automatic side-effect replay checkpoint.

        Periodic writes preserve text up to the last successful checkpoint. Boot marks the row
        interrupted; it NEVER retries a tool that might already have had effects.
        """
        if self._finalizing or self._finalized:
            return
        text = shown_text(ev for _, ev in self._events)
        if len(text) > CHECKPOINT_CHARS:
            text = text[:CHECKPOINT_CHARS] + "\n[partial output checkpoint truncated]"
        values = {"final_output": text}
        from arslan.execution_budget import current
        if current() is not None:
            values["execution_budget"] = current().snapshot()
        async with db_session.AsyncSessionLocal() as db:
            await db.execute(update(Run).where(Run.id == self.run_id, Run.status == "recording").values(**values))
            await db.commit()

    def _derive_steps(self, full_output: str) -> list[dict]:
        steps: list[dict] = []
        dispatch_start: datetime | None = None
        dispatch_start_order: int = -1
        # (start_ts, event, arrival_index) — arrival_index is captured at the step's
        # START event so ties on started_at break by the order events streamed.
        pending_tool: tuple[datetime, dict, int] | None = None
        pending_esc: tuple[datetime, dict, int] | None = None
        # 0.1.58 §1: what Arslan said before a tool call (the tool loop's `note` frames) rides
        # on that call's step, so the folded process can be rebuilt after a reload without a
        # new step kind for every consumer of RunStep to learn.
        pending_notes: list[str] = []

        def narration() -> dict:
            if not pending_notes:
                return {}
            # 0.1.58: what Arslan said before one tool call, kept with the step whole. Each note is bounded where it is
            # sent (tool_batch.NOTE_CAP; #1128: a folded step's text only as the reply was), so the join is not cut:
            # a cap on it let progress updates crowd out a folded step's text (#1128 review).
            text = "\n\n".join(pending_notes)
            pending_notes.clear()
            return {"narration": text}

        self._step_calls, self._refused_steps = {}, set()

        def add(kind, ref, detail, start, end, order, duration_ms=None, call=None):
            ms = duration_ms
            if ms is None:
                ms = int((end - start).total_seconds() * 1000) if start and end else None
            steps.append({
                "seq": len(steps), "order": order, "kind": kind, "ref": ref, "detail": detail,
                "started_at": start, "ended_at": end, "duration_ms": ms,
            })
            if call is not None:
                self._step_calls[id(steps[-1])] = call

        for idx, (ts, ev) in enumerate(self._events):
            t = ev.get("type")
            if t == "stream_start" and ev.get("source") in {"spawn", "arslan"}:
                dispatch_start = ts
                dispatch_start_order = idx
            elif t == "note":
                text = str(ev.get("text") or "").strip()
                if text:
                    pending_notes.append(text)
            elif t == "tool_call":
                pending_tool = (ts, {**ev, **narration()}, idx)
            elif t == "tool_result" and self._refused_before_its_call(idx, pending_tool):
                # RL1: a call refused before it ran (cut off, arguments that aren't JSON or don't fit, a gate) has a
                # result and no `tool_call`. It is its own failed step, labelled refused (`_merge_tool_trace`).
                # v0.1.66 (#1091 review): the narration waiting for this call is its own, not the next step's.
                add("tool_call", {"tool": ev.get("tool"), "ok": False},
                    {"args_summary": "", "summary": ev.get("summary", ""), **narration()}, ts, ts, idx,
                    call=self._event_calls[idx])
                self._refused_steps.add(id(steps[-1]))
            elif t == "tool_result" and pending_tool is not None:
                call_ts, call_ev, call_idx = pending_tool
                detail = {"args_summary": call_ev.get("args_summary", ""), "summary": ev.get("summary", "")}
                if call_ev.get("target"):
                    detail["target"] = call_ev["target"]
                if ev.get("review"):
                    detail["review"] = ev["review"]        # the phone's quick review (tool_review)
                if call_ev.get("narration"):
                    detail["narration"] = call_ev["narration"]
                if isinstance(ev.get("plan"), list):
                    # v0.1.66 plan card: the accepted list whole (args_full is cut at 2000; 12 items of 160 aren't)
                    detail["plan"] = ev["plan"]
                add("tool_call", {"tool": ev.get("tool"), "ok": bool(ev.get("ok"))}, detail, call_ts, ts, call_idx,
                    call=self._event_calls.get(call_idx))
                pending_tool = None
            elif t == "escalation":
                pending_esc = (ts, {**ev, **narration()}, idx)
            elif t in ("escalation_resolved", "escalation_refused") and pending_esc is not None:
                esc_ts, esc_ev, esc_idx = pending_esc
                add("escalation",
                    {"kind": esc_ev.get("kind", "data"), "need": esc_ev.get("need", "")},
                    {"how": ev.get("how", ""), "detail": ev.get("detail", ""),
                     "why": ev.get("why", ""), **_said(esc_ev)},
                    esc_ts, ts, esc_idx)
                pending_esc = None
            elif t == "spawn_meta" and dispatch_start is not None:
                add("dispatch",
                    {"spawn_name": ev.get("spawn_name") or self.spawn_name},
                    {"output_preview": (full_output or "")[:500]},
                    dispatch_start, ts, dispatch_start_order)
                dispatch_start = None

        if pending_tool is not None:
            call_ts, call_ev, call_idx = pending_tool
            last_ts = self._events[-1][0] if self._events else call_ts
            add("tool_call",
                {"tool": call_ev.get("tool"), "ok": False},
                # Its arguments never reached the trace: the summary is all there is, so it is what an erase takes away.
                {"args_summary": call_ev.get("args_summary", ""), "args_full": call_ev.get("args_summary", ""), "summary": "",
                 **({"narration": call_ev["narration"]} if call_ev.get("narration") else {})},
                call_ts, last_ts, call_idx, call=self._event_calls.get(call_idx))
            self._cut_step = id(steps[-1])

        if pending_esc is not None:
            esc_ts, esc_ev, esc_idx = pending_esc
            last_ts = self._events[-1][0] if self._events else esc_ts
            add("escalation",
                {"kind": esc_ev.get("kind", "data"), "need": esc_ev.get("need", "")},
                {"how": "no_resolution", "detail": "", "why": "", **_said(esc_ev)},
                esc_ts, last_ts, esc_idx)

        # v0.1.66 (#1091 review): what Arslan said before a step that isn't a recorded call (a choice card ends the
        # turn with no tool step) is kept as a `note` step, so a reloaded reply reads what the live one showed.
        if pending_notes:
            last = len(self._events) - 1
            last_ts = self._events[-1][0] if self._events else self.started_at
            add("note", {}, narration(), last_ts, last_ts, last)

        # Normal path: finalize runs BEFORE spawn_meta is emitted, so spawn_meta is
        # usually absent here and the dispatch step is closed by the fallback below.
        if dispatch_start is not None:
            last_ts = self._events[-1][0] if self._events else dispatch_start
            add("dispatch", {"spawn_name": self.spawn_name},
                {"output_preview": (full_output or "")[:500]}, dispatch_start, last_ts,
                dispatch_start_order)

        # Tie-break by event-ARRIVAL order (the step's start-event index), NOT the
        # order steps happened to close. Steps close at a later event than they start
        # (tool_call at tool_result, escalation at escalation_resolved, dispatch at
        # spawn_meta), so append/close order (seq) diverges from arrival; under the
        # single-loop refactor equal started_at ties are common, making the tie-break
        # load-bearing. Re-number seq densely and drop the transient ordering key.
        steps.sort(key=lambda s: (s["started_at"] or self.started_at, s["order"]))
        for i, s in enumerate(steps):
            s["seq"] = i
            del s["order"]
        return steps

    async def finalize(self, *, summary_message_id: int | None, full_output: str,
                        model: str | None = None, provider: str | None = None,
                        tokens_in: int | None = None, tokens_out: int | None = None,
                        tokens_estimated: bool = False, input_total: int | None = None, usd: float | None = None,
                        priced: bool = False,
                        error_kind: str | None = None, error_text: str | None = None,
                        system_prompt: str | None = None, injected_kb: str | None = None,
                        injected_kb_sources: list | None = None,
                        replay: bool = False,
                        status_override: Literal["cancelled", "interrupted"] | None = None,
                        read_outside: bool | None = None,
                        ) -> int:
        """Persist steps + run metadata. Nothing is scored after this (C7c-5a).

        replay=True (S2 E3 hermetic replay): terminal status is 'replayed',
        kind='replay', and the arm's output is stored in final_output."""
        # S3-M1 (review I1 + residual): finalize must be idempotent — a cancel landing
        # during one of the awaits below re-enters finalize via host_run.execute's cancel
        # handler. _finalizing flips BEFORE any await (synchronously, same task context)
        # so a truly re-entrant call short-circuits; _finalized flips only AFTER the
        # commit returned. A cancel in the PRE-commit phase rolled the write back, so
        # the latch clears on the way out and the handler's second finalize runs
        # cleanly (a stuck latch would rot the row at 'recording' after a run_cancelled
        # frame already went out — frame/DB disagreement). Post-commit cancels stay
        # short-circuited by _finalized: no duplicated RunStep rows, no terminal-status
        # flip after the fact.
        if self._finalizing or self._finalized:
            return self.run_id
        self._finalizing = True
        if self._checkpoint_task is not None and not self._checkpoint_task.done():
            self._checkpoint_task.cancel()
            try:
                await self._checkpoint_task
            except asyncio.CancelledError:
                pass
        ended = datetime.utcnow()
        steps = self._derive_steps(full_output)
        self._merge_tool_trace(steps)
        total_ms = int((ended - self.started_at).total_seconds() * 1000)
        tokens = usage_sink.total()
        async def write() -> None:
            try:
                async with db_session.AsyncSessionLocal() as db:
                    run = await db.get(Run, self.run_id)
                    if run is not None:
                        run.ended_at = ended
                        run.total_ms = total_ms
                        run.task_tokens = tokens
                        run.read_outside = read_outside      # INB2: None (no record) counts as yes
                        # E2: belt-and-suspenders — the live recorder always finalizes a live run at
                        # epoch 1 and persists the continuation flag on the row (start() already set
                        # them; re-affirm here so no live finalize path can leave the columns unset).
                        # E3: a replay run finalizes to the quarantine terminal status + kind and
                        # persists its output on the row for judge-comparison/trace.
                        # S3-M1: status_override ("cancelled"/"interrupted") is a user/boot terminal
                        # state — it bypasses scoring entirely, so such runs can never enter the
                        # corpus (replay_set only collects status='scored').
                        # S3-M4: PRESERVE a non-live kind set at start() — the corpus filters key
                        # on kind=='live', so clobbering it back to 'live' here would leak those runs
                        # into the evolution corpus. The `or "live"` keeps the unset-column re-affirmation.
                        terminal = ("failed" if error_kind else "completed") if self.kind in {"host", "recipe", "recipe_step", "worker"} else "recorded"
                        # A restart marked it while the old process was still ending it (`mark_interrupted_runs`): an
                        # error there is the restart's doing, so it stays interrupted, as the turns that never ended.
                        if error_kind and run.status == "interrupted":
                            terminal = "interrupted"
                        run.status = status_override or ("replayed" if replay else terminal)
                        run.kind = "replay" if replay else (run.kind or "live")
                        run.epoch = 1
                        run.continuation = self.continuation
                        # M4 final review I-1: these kinds' run row carries the full text for
                        # RunReplay. Plain live runs still do NOT persist it (storage discipline —
                        # their output lives in the reachable conversation). 0.1.63 (C1c-1):
                        # 'scheduled' left this set; nothing has created a scheduled run since C1
                        # (fires are Arslan turns). Old kind='scheduled' rows are still read
                        # (usage, runs API, reaper).
                        if replay or status_override is not None or run.kind in {"host", "recipe", "recipe_step", "worker"}:
                            run.final_output = full_output
                        else:
                            run.final_output = None  # Completed live output is in its linked message.
                        run.model = model
                        run.provider = provider
                        run.tokens_in = tokens_in
                        run.input_total = input_total      # beta.4 (item 11): the whole input, cache included
                        run.usd = usd                      # #1299: by cache tier (`usage_sink.priced`), or None
                        run.priced = True if priced else None   # #1299 review: `usd` None is then unknown
                        run.tokens_out = tokens_out
                        run.tokens_estimated = tokens_estimated
                        run.error_kind = error_kind
                        run.error_text = (error_text[:RUN_ERR_CAP] if error_text else None)
                        # Evaluate in the UPDATE itself: a deletion committed after
                        # start must not be undone by this in-flight recorder's final
                        # write. Store identity also protects against replacement.
                        snapshot_allowed = memory_snapshot_guard.unchanged(self.memory_snapshot_token)
                        run.system_prompt = case((snapshot_allowed, system_prompt), else_=None)
                        run.injected_kb = case((snapshot_allowed, injected_kb), else_=None)
                        run.injected_kb_sources = injected_kb_sources
                        from arslan.execution_budget import current
                        budget = current()
                        if budget is not None:
                            if budget.remaining_seconds() <= 0:
                                budget.stop_reason = budget.stop_reason or "wall_seconds"
                            run.execution_budget = budget.snapshot()
                        for s in steps:
                            db.add(RunStep(run_id=self.run_id, **s))
                        if summary_message_id is not None:
                            msg = await db.get(ArslanMessage, summary_message_id)
                            if msg is not None:
                                msg.run_id = self.run_id
                    # Residual ambiguity accepted (final review): aiosqlite may land the
                    # commit on its worker thread even when THIS await is cancelled
                    # mid-flight — _finalized would then stay False and the pre-commit arm
                    # re-finalizes over an actually-committed row. Setting _finalized at
                    # the commit point makes every deterministic window safe; the
                    # thread-race window is analyzed-not-tested.
                    await db.commit()
                    # Flip HERE, not after the block: the except arm below also fires on a
                    # cancel during the POST-commit session close (__aexit__ awaits) —
                    # releasing _finalizing there must not reopen finalize once the commit
                    # landed; re-entry short-circuits on _finalized. A run cancelled in that
                    # window keeps the status written above.
                    self._finalized = True
                    await run_redact.ended(self.run_id)         # erased while it was going: what was written goes now
                    from server.services import sub_sessions
                    if run is not None and sub_sessions.deleted(run.conversation_id):       # and so with its conversation
                        await opened_pages.forget(db, [run.conversation_id])
                        await db.commit()
            except asyncio.CancelledError:
                # Pre-commit cancel: the session __aexit__ rolled everything back —
                # release the latch so the cancel handler's re-finalize is not blocked.
                # (A post-commit-close cancel lands here too; _finalized already holds, so
                # clearing _finalizing is then inert.)
                self._finalizing = False
                raise

        # 2026-10-08: the write runs in its own task and a cancel from outside (Stop, a
        # socket closing right after stream_end) waits for it instead of cutting it in half.
        # Cut mid driver call, SQLAlchemy terminates the aiosqlite connection from inside
        # the cancel and the cancel aborts that too: the connection is never checked in, and
        # when the garbage collector later finds it, it terminates it from whatever greenlet
        # is running — another request's DB call, which then fails (CI run 37676906940: the
        # next WebSocket session closed with 1011). A cancel raised by the write itself
        # (its own rollback) still propagates as before.
        persist = asyncio.create_task(write())
        cancelled_from_outside = False
        while True:
            try:
                await asyncio.shield(persist)
                break
            except asyncio.CancelledError:
                if persist.done():
                    raise
                cancelled_from_outside = True
        if any((s.get("ref") or {}).get("unfinished") for s in steps):
            # v0.1.69 (rule 6): one that ended while this was written is brought up to date, and the window told
            await background_tasks.settle(self.run_id)
        if cancelled_from_outside:
            raise asyncio.CancelledError()
        from server.services.task_service import current as current_task
        if current_task() is not None:
            current_task().record_run_output(self.run_id)
        return self.run_id

    def _refused_before_its_call(self, idx: int, pending_tool) -> bool:
        """RL1: a `tool_result` whose call emitted no `tool_call`: it has a serial, and no open call has it."""
        call = self._event_calls.get(idx)
        if call is None:
            return False                       # recorded without serials (another loop): paired as before
        return pending_tool is None or self._event_calls.get(pending_tool[2], call) != call

    def _merge_tool_trace(self, steps: list[dict]) -> None:
        """Fold the per-turn full tool trace (run_trace) into the derived tool_call steps. RL1: a step and an entry
        pair by their call serial; a step without one takes the next entry without one (the order, as before RL1).
        Best-effort: extra/mismatched entries are ignored."""
        from server.orchestrator import run_trace

        trace = run_trace.snapshot()
        calls = getattr(self, "_step_calls", {})
        refused_steps = getattr(self, "_refused_steps", set())
        by_call: dict[int, int] = {}
        for i, entry in enumerate(trace):
            if entry.get("call") is not None:
                by_call.setdefault(entry["call"], i)
        taken: set[int] = set()
        unpaired = iter([i for i, entry in enumerate(trace) if entry.get("call") is None])
        for s in steps:
            if s["kind"] != "tool_call":
                continue
            call = calls.get(id(s))
            if call is not None:
                at = by_call.get(call)
            else:
                at = next((i for i in unpaired if i not in taken), None)
            if at is None or at in taken:
                if id(s) == getattr(self, "_cut_step", None) and s["ref"].get("tool") in run_trace.COMMAND_TOOLS:
                    # v0.1.68: stopped while its program ran, or before it started one (run_trace.note_ran)
                    ran_in = run_trace.ran_unrecorded()
                    cut = run_trace.unfinished_unrecorded()
                    s["ref"] = {**s["ref"], **({"ran_in": ran_in} if ran_in else {}),
                                **({"unfinished": cut} if cut else {})}
                    s["detail"] = {**s["detail"], **({} if ran_in else {"not_started": True}),
                                   **sites_reached(run_trace.net_unrecorded())}
                continue
            taken.add(at)
            entry = trace[at]
            s["detail"] = {**s["detail"], "args_full": entry["args_full"],
                            "result_raw": entry["result_raw"], "error": entry.get("error")}
            if entry.get("paths"):
                s["detail"]["paths"] = entry["paths"]      # INB6: run_trace.record
            if entry.get("ran"):
                s["detail"]["ran"] = entry["ran"]          # v0.1.66: the process's window, whatever result_raw kept
            if entry.get("tool") == s["ref"].get("tool"):
                s["detail"].update(sites_reached(entry.get("net_reached")))
            if entry.get("card_wait_ms") is not None and entry.get("tool") == s["ref"].get("tool"):
                s["detail"]["card_wait_ms"] = entry["card_wait_ms"]   # v0.1.66: run_trace.note_card_wait
            # SBX-7: the denial code only lands on a step of the same tool (a guard from pairing by order).
            same = entry.get("tool") == s["ref"].get("tool")
            denial = entry.get("denial") if same else None
            offline = entry.get("offline") if same else None       # S2a-3 step 3, for SBX-8 (run_trace.note_offline)
            # RL1: a call that never ran says so, with the refusal's code: no `tool_call` before its result, or R5's
            # `executed: False` on it.
            refused = (entry.get("code") or "refused") if id(s) in refused_steps or entry.get("not_run") else None
            if entry.get("call") is not None:
                s["detail"]["call"] = entry["call"]         # v0.1.66 reply area: the step's key for a card at its row
            sandboxed = bool(entry.get("sandbox_denied")) and same
            if sandboxed:
                s["detail"]["sandbox_denied"] = True        # v0.1.66 reply area: run_trace.record
            if entry.get("code") == "time_limit" and same:
                s["detail"]["time_limit"] = True            # whole, like the exit code below: an erase keeps them
            if entry.get("exit_code") is not None and same:
                s["detail"]["exit_code"] = entry["exit_code"]
            ran_in = entry.get("ran_in") if same else None
            if same and not ran_in and entry.get("unfinished"):
                ran_in = background_tasks.started_in(self.run_id, entry["unfinished"])
            if entry.get("not_started") and same and not ran_in:
                s["detail"]["not_started"] = True           # v0.1.68: run_trace.record
            # v0.1.69 (slow commands, rule 6): as the command is now, which may have ended since its call returned
            unfinished = (background_tasks.as_now(self.run_id, entry["unfinished"])
                          if same and entry.get("unfinished") else None)
            s["ref"] = {**s["ref"], "ok": entry["ok"], **({"ran_in": ran_in} if ran_in else {}), **({"denial": denial} if denial else {}),
                        **({"sandbox_denied": True} if sandboxed else {}),
                        **({"offline": offline} if offline else {}), **({"refused": refused} if refused else {}),
                        **({"unfinished": unfinished} if unfinished else {}),
                        **({"page": entry["page"]} if entry.get("page") else {})}
