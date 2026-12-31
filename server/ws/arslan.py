"""WebSocket endpoint for the unified Arslan orchestrator conversation."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Coroutine
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import select

from server import security
from server.auth import is_ws_token_valid
from server.db import session as db_session
from server.db.models import ArslanMessage, ConversationEvent
from server.orchestrator import arslan
from server.services import approvals, background_jobs, desktop_status, host_run, permissions, steering, turn_failures, voice
from server.services import (
    opened_pages,
    presence,
    run_registry,
    turn_journal,
)
from server.services.recap_service import ATTACHED
from server.ws import protocol

logger = logging.getLogger(__name__)

# S3-M2 heartbeat interval (seconds). Module-level so tests can shrink it.
_HEARTBEAT_INTERVAL_S = 30
# 0.1.59: while a turn runs, every window on the conversation hears "still working" this often
# (a model writing one long tool call sends nothing for minutes; the window's 90 s watchdog then
# said "Interrupted" while the server was working — run 160). Module-level so tests can shrink it.
_WORKING_BEAT_S = 15

def _window_copy_after(pending, decision: dict, *, mine: int, typed: bool, stopped: bool) -> str | None:
    """What becomes of a window's own card once one of its waits there is done (`approvals.close_card` already ran):
    "share" it, "close" this window's copy (`card_resolved`), say there that it "expired", or None (leave it as it is).
    `mine` is how many of this window's own asks still wait on it."""
    if not pending.private:
        return None
    if not pending.future.done() and pending.waiters > mine and approvals.remaining(pending) > 0:
        # Someone else still waits on this window's own card (an identical ask from a job): it must not vanish with
        # this window's copy (the turn ended, a message was typed). Everyone sees it now, as on #154, unless its time
        # is up: the others' wait ends with it, and a card is never shown as it expires.
        return "share"
    if decision["by"] not in (None, "mac") or typed:
        return "close"             # answered from the Inbox or the island, or by typing: close this window's copy
    if pending.call_id not in approvals.known_ids():
        # Nothing waits on it any more, so its buttons must not stay live in the window: an answer would reach no turn.
        # One still registered (another ask of this window waits on it) stays.
        if stopped:
            return "close"         # #1260: Stop ended the turn while the card waited
        if decision["by"] is None:
            return "expired"       # The wait's clock stands still while the Mac sleeps, the window's doesn't.
    return None


# 0.1.59: one turn at a time per conversation. A message that arrives while another turn runs —
# on the same socket or another window's — waits here and runs next ("queued"), instead of
# starting a second turn that the task layer refuses as a conflict (and the message is lost).
_turn_locks: dict[str, asyncio.Lock] = {}


def _stop_code(exc: BaseException) -> str:
    """The review code for a budget stop or a timeout that left a turn (a resumed task's too: it runs in `_turn`): the code task_service recorded for a timeout
    (L7-5h), else an execution failure; a budget stop is always the budget's."""
    if isinstance(exc, TimeoutError):
        logger.warning("turn stopped by a timeout")
        return getattr(exc, "task_code", "task_execution_failed")
    return "task_budget_exhausted"


def _turn_lock(conversation_id: str) -> asyncio.Lock:
    lock = _turn_locks.get(conversation_id)
    if lock is None:
        lock = _turn_locks[conversation_id] = asyncio.Lock()
    return lock


def effective_risk(remote_host: str | None, command: str, argv: list, *, outside: bool = False) -> str:
    """The grade a confirmation is decided on.

    Remote is HIGH unconditionally (P3b 裁决③): the local rules describe this machine,
    and `git` at the other end of an ssh connection is a different program. Local
    (0.1.48): terminal_policy — run → LOW, ask → MEDIUM, forbid → HIGH."""
    from server.services import terminal_policy
    if remote_host:
        return "HIGH"
    return terminal_policy.risk_grade(terminal_policy.as_shell(command, argv), outside=outside)


async def reply_extras(db, run_ids: list[int]) -> dict[int, dict]:
    """What a reply shows besides its words, by its run: a reload's rows and a background job's result as it is posted
    (background_jobs._report) both carry it, so they show the same."""
    from server.services import artifact_store, run_process
    # 0.1.58 §1: each reply's footer row (steps, time, model, usage), so a reloaded
    # conversation shows what a live one showed.
    out = {run: {"process": row} for run, row in (await run_process.summaries(db, run_ids)).items()}
    # 0.1.58 §2: and the files each reply produced (its file cards after a reload).
    stored = await asyncio.to_thread(artifact_store.artifacts_by_run, run_ids, tool_pictures=True)
    for run, items in stored.items():
        if files := artifact_store.deliverables(items):
            out.setdefault(run, {})["files"] = files
        if pictures := [i for i in items if i.get("from_tool")]:
            out.setdefault(run, {})["pictures"] = pictures
    for run, pages in (await opened_pages.of_runs(db, run_ids)).items():
        out.setdefault(run, {})["opened_pages"] = pages
    return out


async def _history(conversation_id: str) -> list[dict]:
    async with db_session.AsyncSessionLocal() as db:
        rows = await db.execute(
            select(ArslanMessage)
            .where(ArslanMessage.conversation_id == conversation_id)
            .order_by(ArslanMessage.id)
        )
        msgs = rows.scalars().all()
        failures, stopped = await turn_failures.of(db, msgs), await turn_failures.stopped(db, msgs)
        made = await reply_extras(db, [m.run_id for m in msgs if m.run_id and m.role != "user"]
                                  + [cut["run_id"] for cut in stopped.values()])
        attached = {ref["message_id"]: ref["attached"] for ref in await db.scalars(select(ConversationEvent.ref).where(
            ConversationEvent.conversation_id == conversation_id, ConversationEvent.kind == ATTACHED))}
    pasted = await _pasted(conversation_id, msgs)
    return [
        {
            "message_id": m.id,
            "role": m.role,
            "content": m.display_content or m.content,  # DISPLAY copy
            "spawn_id": m.spawn_id,
            # S3-M2: run linkage (set at finalize) so RunReplay entry points
            # survive a reload. Key always emitted; None when unlinked.
            "run_id": m.run_id,
            # 0.1.42: a background job's result keeps its checked outcome.
            "job_outcome": m.job_outcome,
            # Mobile bridge: "phone" when a paired iPhone sent it (shown "from iPhone").
            "source": m.source,
            # 0110: a background command's end notice carries the program's record of it (one quiet line).
            **({"background_end": json.loads(m.background_end)} if m.background_end else {}),
            **(made.get(m.run_id, {}) if m.role != "user" else {}),
            # The pictures the user pasted into it that are still saved: their ids, for the window to show them.
            **({"pasted": pasted[m.id]} if m.id in pasted else {}),
            # The files the user attached to it, by name, and how each was read (`protocol.attached`).
            **({"attached": attached[m.id]} if m.id in attached else {}),
            # The turn this message started failed, or a restart cut it short: which, and why, from its run.
            **({"turn_failed": failures[m.id]} if m.id in failures else {}),
            # It was cut short: what it had said and done, as the live window keeps it. Nothing when that is nothing.
            **({"turn_stopped": cut} if (cut := _cut_short(stopped.get(m.id), made)) else {}),
        }
        for m in msgs
    ]


def _cut_short(cut: dict | None, made: dict[int, dict]) -> dict | None:
    if cut is None:
        return None
    extras = {k: v for k, v in made.get(cut["run_id"], {}).items() if k != "opened_pages"}     # those are a stored reply's
    return {**extras, **cut} if cut["text"] or extras.get("process", {}).get("steps") else None


async def _pasted(conversation_id: str, msgs) -> dict[int, list[dict]]:
    """By user message: what the window shows of its picture lines (`pasted_images.shown`), read off the stored text
    (`content`, which names where each picture was saved; the window's copy names the files only)."""
    from server.services import pasted_images, side_chats, sub_sessions
    # Never a row the user didn't type: a sub-session's brief (the commander's words) or a side chat's reply brought
    # back carrying outside content are user-role rows the model wrote, so a picture line in them names nothing to show
    # (as the model's own read of history leaves them, arslan._history_pictures). By the row's `source`, not its text.
    outside = (sub_sessions.BRIEF_SOURCE, side_chats.BACK_SOURCE)
    named = [m for m in msgs if m.role == "user" and m.source not in outside
             and pasted_images.PICTURE_LINE in (m.content or "")]
    if not named:
        return {}
    folders = await pasted_images.conversation_folders(conversation_id)

    def read() -> dict[int, list[dict]]:
        return {m.id: got for m in named if (got := pasted_images.shown(m.content, folders))}
    return await asyncio.to_thread(read)


def message_source(frame: dict) -> str | None:
    """Only the one known source is kept; anything else is the window (NULL)."""
    return "phone" if frame.get("source") == "phone" else None


def _files_apart(frame: dict) -> dict:
    """A message as what the user said, with the first line about a file and everything after it in front of the attached
    material (`arslan.split_files`): a file's name is outside content, whoever chose it. The window's too: its retry
    sends a stored message again as its own. `_whole`: the message as it came, to store and show."""
    content = frame.get("content")
    said, files = arslan.split_files(content) if isinstance(content, str) else (content, "")
    if not files:
        return {**frame, "_whole": None}
    more = str(frame.get("attached_context") or "").strip()
    return {**frame, "content": said, "attached_context": f"{files}\n\n{more}" if more else files, "_whole": content}


def _from_side_chat(frame: dict) -> str | None:
    """SIDE-2: the side chat whose reply the window's "Bring back to main" quoted (`from_side_chat`, a conversation id),
    re-checked by `side_chats.brought_back`. Only the window's own frames carry it; the phone's never do."""
    side = frame.get("from_side_chat")
    return side if isinstance(side, str) and side and message_source(frame) is None else None


async def phone_view_only(conversation_id: str) -> bool:
    """Whether a frame the phone sent (`message_source`) on this conversation's socket must do nothing. SUB5f (the
    user, 2026-11-15): the phone views a sub-session and never talks to one. The Bridge links one for a phone only by
    a bug (the history read it links on refuses one, `phone._off_the_phone`), and this socket can't tell the Bridge
    from a Mac window. Read for each frame the phone sends, with that read's own lookup (`sub_sessions.sub_ids`), so a
    side chat (SIDE-1) counts too. Fails closed: a read that fails, or a sub-session's id (`sub_sessions.CHILD_PREFIX`)
    whose row can't say what it is now (none, or a delete's tombstone), counts as one. One that a delete's "keep"
    promoted has a `chat` row and is an ordinary conversation, as on the phone's list. Never raises: the socket's
    reader takes any error for a closed socket."""
    from server.db.companion_models import ConversationContext
    from server.services import sub_sessions
    try:
        async with db_session.AsyncSessionLocal() as db:
            if await sub_sessions.sub_ids(db, [conversation_id]):
                return True
            if not conversation_id.startswith(sub_sessions.CHILD_PREFIX):
                return False
            row = await db.get(ConversationContext, conversation_id)
            return row is None or row.kind == sub_sessions.DELETED
    except Exception as exc:  # noqa: BLE001 — what can't be read is not the phone's to write to
        logger.warning("a phone frame refused: its conversation's kind could not be read: %s", type(exc).__name__)
        return True


async def arslan_endpoint(ws: WebSocket, conversation_id: str) -> None:
    # Reject a cross-site WebSocket open BEFORE accept (fail-closed): a browser page
    # on another origin must not drive spawn dispatch / roster edits over this socket.
    if not security.ws_origin_allowed(ws.headers.get("origin"), ws.headers.get("host")):
        await ws.close(code=4403)
        return
    if not is_ws_token_valid(ws.query_params.get("token")):
        await ws.close(code=4001)
        return

    await ws.accept()

    # S3-M2 heartbeat: deterministic dead-peer detection. The pinger only ever
    # SENDS — it never touches ws.receive, so the confirm_command flow below
    # (which temporarily OWNS ws.receive while a command card is pending) is
    # never raced by it. Client pong handling shipped in web/src/api/ws.ts;
    # inbound ping/pong frames are ignored by the receive loop here.
    async def _pinger() -> None:
        try:
            while True:
                await asyncio.sleep(_HEARTBEAT_INTERVAL_S)
                await ws.send_json(protocol.ping(int(time.time())))
        except Exception:  # noqa: BLE001 — socket closed/failing; receive loop owns teardown
            return

    keepalive = asyncio.create_task(_pinger())

    # Per-connection frame queue. `sink` is its ONLY writer and lives in the
    # run_registry sink registry (S3-M2): every frame producer in this endpoint
    # emits through the fan-out `emit` below, which delivers to EVERY sink
    # attached to this conversation — so frames outlive this socket (reattach)
    # and reach other tabs on the same conversation.
    queue: asyncio.Queue[dict] = asyncio.Queue()

    def sink(ev: dict) -> None:
        queue.put_nowait(ev)

    emit = run_registry.make_emit(conversation_id)
    drainer: asyncio.Task | None = None
    reader: asyncio.Task | None = None

    async def _drain() -> None:
        """Resident sender: the single consumer of `queue` for this socket's whole
        life (started AFTER the reattach replay below so a live frame that arrived
        during it — newer than every snapshot frame — is delivered after it; it is
        cancelled in the endpoint's finally). On send failure the sink detaches
        (idempotent — stops dead-queue growth) and the drainer switches to
        swallowing frames so the queue.join() flushes below can never deadlock;
        the receive loop sees the disconnect and tears the connection down."""
        dead = False
        while True:
            ev = await queue.get()
            try:
                if isinstance(ev, asyncio.Future):     # _sent_so_far's marker: everything before it has gone out
                    if not ev.done():
                        ev.set_result(None)
                elif not dead:
                    await ws.send_json(_to_frame(ev))
            except Exception:  # noqa: BLE001 — client gone
                dead = True
                run_registry.detach_sink(conversation_id, sink)
            finally:
                queue.task_done()

    async def _sent_so_far() -> None:
        """Wait until the frames queued so far have been sent (not the ones queued after: a busy turn keeps queueing, and
        queue.join() would wait for a quiet moment that may not come)."""
        marker = asyncio.get_running_loop().create_future()
        queue.put_nowait(marker)  # type: ignore[arg-type]
        if drainer is not None:
            await asyncio.wait({marker, drainer}, return_when=asyncio.FIRST_COMPLETED)   # a drainer that ends never sets it

    async def run_with_live_frames(coro: Coroutine[Any, Any, object]) -> None:
        outcome = "error"
        try:
            with desktop_status.working(conversation_id), host_run.watching_stop() as stopped:
                await coro
            outcome = "needs_review" if stopped else "ok"     # the loop stopped short of its answer
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            desktop_status.push("turn_finished", conversation_id=conversation_id, outcome=outcome, work="turn")
            # Flush: every frame the coroutine emitted is on the socket (or
            # swallowed by a dead drainer) before the caller's next direct
            # ws.send_json — same ordering guarantee the old sentinel gave.
            await queue.join()

    async def run_with_confirm_frames(coro: Coroutine[Any, Any, object], title: str | None = None) -> None:
        """Run a plain-message orchestration. run_command pauses mid-loop via the
        injected `confirm_command`, which OWNS ws.receive itself (see below) only
        while a command is pending — so there is never a blocked receiver to cancel,
        and the outer loop cleanly resumes receiving once orchestration finishes."""
        from server.services.task_repository import TaskError
        from arslan.companion.memory import MemoryError
        from arslan.execution_budget import BudgetExceeded
        outcome = "error"
        turn_unanswered["yes"] = False            # a new turn: the person may be back
        turn_tasks.clear()
        beat = asyncio.ensure_future(_working_beats())
        try:
            # 0.1.61: every turn asks on this window's cards (permissions.decide), Hands too.
            with desktop_status.working(conversation_id, title=title), permissions.asking_with(_window_asker), \
                    host_run.watching_stop() as stopped:
                await coro
            # The work limit, the no-progress breaker or a stream cut after part of the answer: not "done".
            outcome = "needs_review" if stopped else "ok"
        except (TaskError, MemoryError, BudgetExceeded, TimeoutError) as exc:
            # L7-5h: a timeout that leaves the turn is the task's to review (task_service records its code), never an
            # INTERNAL_ERROR that closes the socket.
            outcome = "needs_review"
            code = exc.code if isinstance(exc, (TaskError, MemoryError)) else _stop_code(exc)
            await _send_or_gone(protocol.error("TASK_REVIEW_REQUIRED", code, recoverable=True))
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            beat.cancel()
            # 0.1.61 §A5: what the user allowed "for this task" ends with the turn, as with a job.
            # A task given none returns at once, without the database (permissions.forget_task).
            for task_id in sorted(turn_tasks):
                try:
                    await permissions.forget_task(task_id)
                except Exception as exc:  # noqa: BLE001 — a resume or the next boot drops them
                    logger.warning("turn task grants not forgotten: %s", type(exc).__name__)
            turn_tasks.clear()
            desktop_status.push("turn_finished", conversation_id=conversation_id, outcome=outcome, title=title,
                                work="turn")
            await queue.join()

    async def _working_beats() -> None:
        """'Still working' for every window on the conversation while a turn runs (0.1.59).
        Through the fan-out, never the turn's journal: nothing to replay."""
        started = time.monotonic()
        while True:
            await asyncio.sleep(_WORKING_BEAT_S)
            emit({"type": "working", "elapsed_s": int(time.monotonic() - started)})

    @contextlib.asynccontextmanager
    async def _turn(data: dict):
        """Hold the conversation's turn lock; a message that had to wait is told when it starts."""
        from server.services import background_jobs
        lock = _turn_lock(conversation_id)
        told = bool(data.get("_queued"))
        if (lock.locked() or background_jobs.sub_session_turns(conversation_id)) and not told:
            await _send_or_gone({"type": "queued"})
            told = True
        async with lock:
            # SUB5b: in a sub-session, after its own background turn too (one turn at a time per conversation). Held
            # meanwhile, so no summary turn starts in it before this one (`sub_sessions._idle`).
            while running := background_jobs.sub_session_turns(conversation_id):
                await asyncio.wait(running)
            if told and (data.get("_his") is None or not data["_his"].unsaid):
                await _send_or_gone({"type": "dequeued"})
            # K9b: while this turn runs, a message sent meanwhile reaches it at its next tool boundary;
            # what it never took goes back to its sender's inbox, once (services/steering).
            steering.open_box(conversation_id)
            try:
                with steering.reading(data):
                    yield
            finally:
                steering.close_box(conversation_id)

    import uuid

    # 0.1.61: what a card allows beyond once ("in this conversation", "Always") is kept by
    # permissions.decide in the conversation's grants and rules — across sockets and reloads —
    # instead of per-connection sets (the old exact-text command set and the write/schedule flags).
    # Mobile bridge: whether the turn running on this socket was started by the iPhone
    # (only the Arslan Bridge's socket ever sends source "phone").
    phone_turn = {"on": False}
    # 0.1.59: this window's socket closed while its turn was still running (the app in the
    # background, the WebView suspended). The turn carries on; its cards become shared.
    socket_gone = {"yes": False}
    gone = asyncio.Event()
    # 0.1.59 resident reader: the ONLY reader of this socket, for its whole life. A turn runs
    # inside this endpoint's loop, so before this nothing read the socket during a turn except a
    # pending card: pongs went unread and uvicorn closed the socket on its keepalive (~35 s), and
    # a Hands card answered in this window was never read (③Hands' trace). Now: pings/pongs are
    # drained here, card answers go to approvals at once, everything else waits in `inbox`.
    inbox: asyncio.Queue = asyncio.Queue()
    _CLOSED = {"type": "__socket_closed__"}
    # The cards this window waits on (call_id → how many of its asks wait on it), and for each
    # wait a future a message typed meanwhile resolves: (its text, whether a job shares the card,
    # the surface that typed it — "mac", or "phone" during a phone turn).
    my_cards: dict[str, int] = {}
    typed_while_waiting: dict[str, list[asyncio.Future]] = {}
    # 0.1.61, as a job's surface: once a card in this turn went unanswered the person is away, and
    # later cards of the turn do not open and wait 30 minutes each (reset when a turn starts).
    turn_unanswered = {"yes": False}
    # The tasks this turn's cards were asked for: their "for this task" grants end with the turn.
    turn_tasks: set[str] = set()

    async def _reader() -> None:
        try:
            while True:
                data = await ws.receive_json()
                t = data.get("type") if isinstance(data, dict) else None
                if t in ("ping", "pong"):
                    continue
                if t == "user_message":        # kept on the frame through every wait until the message is stored
                    data = {**_files_apart(data), "_said_at": presence.said_at(data), "_his": None}
                if isinstance(data, dict) and message_source(data) == "phone" and await phone_view_only(conversation_id):
                    # SUB5f: on a sub-session's socket, nothing the phone sends does anything: ahead of answering a
                    # card, reaching a running turn (steering) or starting one. Its message is told why. A child's card
                    # asked in its commander's thread is answered on the commander's socket, as before.
                    if t == "user_message":
                        await _send_or_gone(protocol.error(
                            "SUB_SESSION_VIEW_ONLY", "On the iPhone a sub-session is view-only. Continue it on the Mac.",
                            recoverable=True))
                    continue
                if t in approvals.ANSWERS:
                    if approvals.answer(data) or data.get("source") == "phone":
                        continue
                    if my_cards and data.get("call_id") not in approvals.known_ids():
                        # A stale reply while a card waits: say so, as a window's turn always has.
                        await _send_or_gone(protocol.error(
                            "BUSY", "An action is awaiting your confirmation.", recoverable=True))
                        continue
                # Before the awaits below (answering a card empties it). Words he said are no answer to a card: it waits
                # on, and the running turn reads them (section 7 of docs/specs/2026-12-23-voice.md).
                had_cards = bool(my_cards) and protocol.came_in(data)[0] != "spoken"
                if t == "user_message" and had_cards:
                    # 0.1.61 §A4: typing while this window's card waits answers it No, the message
                    # being the note; the message itself is queued below and runs next. The phone
                    # types on this socket during its turn: the card says the phone answered.
                    # SIDE-2: a bring-back of a side chat's reply answers it too, but never as the note: what it quotes
                    # may be outside content, and the note reaches the turn waiting on the card.
                    _answered_by_typing("" if data.get("from_side_chat") else str(data.get("content") or ""),
                                        message_source(data) or "mac")
                waits = t == "user_message" and _turn_lock(conversation_id).locked()
                if waits:
                    data = {**data, "_queued": True}
                if t == "user_message" and protocol.came_in(data)[0] == "spoken":
                    if not voice.waits(conversation_id, data):
                        continue
                if waits:
                    await _send_or_gone({"type": "queued"})
                    # K9b: no card of this window waited (one that did keeps the rule above): the running
                    # turn reads it at its next tool boundary, and tells this socket `dequeued` + inserted.
                    if not had_cards and steering.insertable(data) and steering.put(
                            conversation_id, steering.Steer(str(data.get("content") or ""), message_source(data),
                                                            data, _send_or_gone, inbox, sink)):
                        continue
                await inbox.put(data)
        except Exception:  # noqa: BLE001 — disconnect (or a closed socket): the loop ends after the turn
            socket_gone["yes"] = True
            gone.set()
            # K9b: this socket's messages still waiting in the box run as turns of their own, as a queued
            # message always has: into its inbox ahead of the close; so do the ones a turn took and ends
            # without sending (review of #393).
            for steer in steering.withdraw(conversation_id, inbox):
                inbox.put_nowait(steer.frame)
            await steering.settled(inbox)
            await inbox.put(_CLOSED)

    def _answered_by_typing(note: str, by: str) -> None:
        """A message typed while this window's cards wait: a card only this window waits on is
        answered No with the message as the note; from a card a job also waits on (an identical
        ask, one card) this window only withdraws — the card stays open for the job. `by` is the
        surface that typed it ("mac", or "phone" during a phone turn): what every screen is told."""
        shared = {call_id for call_id, mine in my_cards.items() if approvals.waiters(call_id) > mine}
        approvals.decline_pending(set(my_cards), note, source=by, mine=dict(my_cards))
        for call_id, waits in typed_while_waiting.items():
            for typed in waits:
                if not typed.done():
                    typed.set_result((note, call_id in shared, by))

    def _window_gone(pending=None) -> None:
        """The window that asked is gone: its card (if any) becomes a shared one — answerable
        from the Inbox, the island or the window that reconnects (it is in pending_cards now) —
        instead of the next send on the closed socket ending the whole turn with HostError."""
        socket_gone["yes"] = True
        if pending is not None and pending.private:
            pending.private = False
            emit(pending.aged_frame())   # a window already re-attached gets it at once

    async def _receive() -> dict:
        data = await inbox.get()
        if data is _CLOSED:
            inbox.put_nowait(_CLOSED)      # every later read sees the close too
            raise WebSocketDisconnect(1000)
        return data

    async def _ask_everywhere(frame: dict, broadcast: bool = True) -> dict:
        """Wait for a registered card. A turn the iPhone started (`broadcast`) shows it
        on the phone (through this socket, the Bridge's) and in every Mac window open
        on the conversation; a window's own turn shows it here only. The first answer
        from anywhere decides — a window's reply through its receive loop, the phone's
        through this one, the Inbox's and the island's over HTTP — and `card_resolved`
        closes the copies nobody answered. Like every foreground card it is never
        journaled."""
        from server.services import task_service
        permissions.LAST_DECISION.set(None)
        if turn_unanswered["yes"]:
            # A card earlier in this turn went unanswered: the person is away. This one does not
            # open and wait 30 minutes more; it reads as expired at once ("NOT a refusal"). Marked
            # "away", as a job's (approvals.BroadcastAsker): decide records it so, and the Inbox
            # lists it (with "Always allow" where its card offered one). The install card is the one
            # that does not ask through decide: S7 gives it its row.
            approvals.LAST_OUTCOME.set("expired")
            return {"approved": False, "remember": False, "scope": None, "note": "", "by": None,
                    "extras": {}, "call_id": frame.get("call_id"), "away": True}
        loop = asyncio.get_running_loop()
        # S2a-1b: a turn the iPhone started runs on the Bridge's own socket (this one). A card only a Mac
        # window may approve (approvals.window_only: a command that would run with no sandbox, U11) skips
        # it: the phone shows "另有 N 项只能在 Mac 上处理" from the open approvals instead of an Allow it
        # cannot use and a No the Bridge would then refuse. Every Mac window still gets the card. A job's
        # cards still reach the Bridge (v0.1.64: the Bridge socket says what it is). CAP11: a capability card
        # reaches the phone, view-only (`approvals.skips_phone`).
        mac_only = sink if phone_turn["on"] and approvals.skips_phone(frame) else None
        pending = approvals.open_card(conversation_id, frame, broadcast=broadcast, skip=mac_only)
        # An ask identical to a card still waiting in this conversation joined it (0.1.61 §A4):
        # this window shows THAT card, with its own call_id, or nothing when it is on this screen
        # already (a job's card is on every window; this window's own card is here).
        joined = pending.call_id != frame.get("call_id")
        on_screen = joined and (not pending.private or pending.call_id in my_cards)
        # Registered with no await since the card opened, and undone in `finally` (a Stop during
        # the send below must not leave this window believing a card still waits).
        my_cards[pending.call_id] = my_cards.get(pending.call_id, 0) + 1
        typed = loop.create_future()
        typed_while_waiting.setdefault(pending.call_id, []).append(typed)
        watching = asyncio.ensure_future(gone.wait())
        stopped = False
        try:
            if joined and broadcast and pending.private:
                pending.private = False            # a phone turn's ask: everyone must see the card
                (emit if mac_only is None else run_registry.make_emit(conversation_id, skip=mac_only))(pending.aged_frame())
            elif not broadcast and not on_screen:
                if socket_gone["yes"]:
                    _window_gone(pending)
                else:
                    try:
                        # 0.1.66-final (spec D1): the window draws a card at the step running when it arrives, and that
                        # step's tool_call went through the queue: what is queued goes out first, so the card never
                        # overtakes its own step. Only once the drainer runs (before it, nothing live is queued).
                        if drainer is not None and not drainer.done():
                            await _sent_so_far()
                        await ws.send_json(pending.aged_frame())
                    except Exception:  # noqa: BLE001 — closed under us; the card is answered elsewhere
                        _window_gone(pending)
            # What is left of the card's own time: a card this ask joined expires when it said it
            # would, for every waiter together (PR 2b plan review), not a fresh 30 minutes later.
            deadline = loop.time() + approvals.remaining(pending)
            # The user's time, not the task's: the turn's wall clock stands still meanwhile.
            with task_service.paused_clock(), desktop_status.awaiting_approval(conversation_id):
                # The answer arrives through the resident reader (this window), the phone's
                # socket, the Inbox or the island; if this window goes away meanwhile, the card
                # becomes a shared one (#154) and the wait goes on.
                while not pending.future.done() and not typed.done() and loop.time() < deadline:
                    if gone.is_set():
                        _window_gone(pending)
                        await asyncio.wait({pending.future}, timeout=deadline - loop.time())
                        continue
                    await asyncio.wait({pending.future, watching, typed}, timeout=deadline - loop.time(),
                                       return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            stopped = True                     # #1260: Stop (or shutdown) ended the turn while the card waited
            raise
        finally:
            watching.cancel()
            my_cards[pending.call_id] -= 1
            if not my_cards[pending.call_id]:
                del my_cards[pending.call_id]
            waits = typed_while_waiting[pending.call_id]
            waits.remove(typed)
            if not waits:
                del typed_while_waiting[pending.call_id]
            decision = approvals.close_card(pending)
            if typed.done() and typed.result()[1] and not pending.future.done():
                # Typed while a card a job also waits on was shown: this window's answer is No,
                # with the message; the card stays the job's.
                decision = {"approved": False, "remember": False, "scope": None,
                            "note": str(typed.result()[0]).strip()[:500], "by": typed.result()[2]}
            after = _window_copy_after(pending, decision, mine=my_cards.get(pending.call_id, 0),
                                       typed=typed.done(), stopped=stopped)
            if after == "share":
                pending.private = False
                emit(pending.aged_frame())
            elif after is not None:
                outcome = "expired" if after == "expired" else "approved" if decision["approved"] else "declined"
                try:
                    await ws.send_json(protocol.card_resolved(pending.call_id, outcome, decision["by"]))
                except Exception:  # noqa: BLE001 — the window may be gone; the decision stands
                    pass
        if decision["by"] is None:
            turn_unanswered["yes"] = True      # nobody answered: the person is away
        approvals.LAST_OUTCOME.set("approved" if decision["approved"]
                                   else "expired" if decision["by"] is None else "declined")
        approvals.LAST_ANSWERED_BY.set(decision["by"])         # S2a-1: whose click (U11's bare run)
        return {"approved": bool(decision["approved"]), "remember": bool(decision["remember"]),
                "scope": decision.get("scope"), "note": decision.get("note") or "",
                "by": decision["by"], "extras": decision.get("extras") or {},
                # The card the user answered: an identical ask that joined one records that one.
                "call_id": pending.call_id}

    async def _window_asker(frame: dict) -> dict:
        """This window's card surface for permissions.decide (0.1.61): private to the window,
        answerable from the Inbox and the island; a turn the iPhone started shows it everywhere."""
        from server.services import personal_context
        current = personal_context.current()
        if current is not None and getattr(current, "task_id", None):
            # The task a "for this task" answer is kept for (decide reads the same context).
            turn_tasks.add(str(current.task_id))
        return await _ask_everywhere(frame, broadcast=phone_turn["on"])

    async def _send_or_gone(frame: dict, pending=None) -> None:
        if socket_gone["yes"]:
            return
        try:
            await ws.send_json(frame)
        except Exception:  # noqa: BLE001 — closed under us
            _window_gone(pending)

    # The one ladder (S4a), on the card surface this turn bound (`_window_asker`): the three callbacks the tool
    # loop expects are shells over it.
    from server.services import command_confirm
    ladder = command_confirm.Confirmations(conversation_id)

    async def confirm_workspace_write(action: str, path: str) -> bool:
        """0.1.61: "In this conversation" is a conversation grant for the folder: it holds across sockets
        and reloads."""
        return await ladder.workspace_write(action, path)

    async def confirm_schedule(name: str, when: str, prompt: str = "") -> bool:
        return await ladder.schedule(name, when, prompt)

    async def confirm_command(command: str, argv: list, *,
                              remote_host: str | None = None,
                              fingerprints: list | None = None,
                              sandbox: str | None = None, why: str = "", network: bool = False,
                              host: str | None = None, delete: str = "", outside: bool = False,
                              run_later=(), once: bool = False, let_out: bool = False, opens=(),
                              push_opens: tuple[str, str] | None = None) -> bool:
        """See `command_confirm.Confirmations.command`."""
        return await ladder.command(command, argv, remote_host=remote_host, fingerprints=fingerprints,
                                    sandbox=sandbox, why=why, network=network, host=host, delete=delete,
                                    outside=outside, run_later=run_later, once=once, let_out=let_out,
                                    opens=opens, push_opens=push_opens)

    async def confirm_capability(card: dict) -> dict:
        """0.1.57 §3.1: the install-and-retry card, in THIS window only (it may carry a key);
        v0.1.64 CAP2a: also the save-a-skill card (`kind: "authored"`, no keys or folders); CAP8b: the memory import
        card (`kind: "memory_import"`, `kept`: the lines the user kept).
        Returns {"approved", "keys", "folders", "kept", "note"}; the tool loop installs or saves on approval, and a no
        hands the model the user's reason (`note`, CAP11a)."""
        call_id = uuid.uuid4().hex
        decision = await _ask_everywhere(protocol.propose_capability(call_id, card), broadcast=False)
        extras = decision.get("extras") or {}
        return {"approved": decision["approved"], "call_id": call_id,
                "keys": extras.get("keys") or {}, "folders": extras.get("folders") or [],
                "kept": extras.get("kept") or [], "note": decision.get("note") or ""}

    # Reaches the tool loop on the callback every turn already carries (as the session
    # grants do), instead of a new parameter through four layers.
    confirm_command.ask_capability = confirm_capability

    try:
        # L7-6: the goal's card when no job of it runs (not started, paused, blocked, interrupted by a restart), read
        # before the history goes out: its database read awaits, and after the history a tab may already be asking
        # or answering cards, which the replay below must keep exactly as it was (no new wait in it).
        from server.services import goal_command
        goal_frames = await goal_command.open_frames(conversation_id)
        await ws.send_json({"type": "history", "messages": await _history(conversation_id)})

        # Reattach (S3-M2): snapshot the run journals + attach the sink in ONE
        # SYNCHRONOUS block — no await may sit between the two lines. A frame
        # broadcast concurrently is then either already in the snapshot (it was
        # journaled before) or delivered live to the freshly attached sink
        # (after) — never both, never neither.
        snapshots = run_registry.journal_snapshots(conversation_id)
        turn_events = turn_journal.snapshot(conversation_id)
        run_registry.attach_sink(conversation_id, sink)

        # Replay: announce each in-flight run, then its journaled frames. Live
        # frames arriving meanwhile buffer in `queue` (drainer not started yet)
        # so they follow the replay in order.
        for run_id, events in snapshots:
            await ws.send_json(protocol.run_in_progress(run_id, age_ms=events[0]["age_ms"] if events else 0))
            for ev in events:
                try:
                    await ws.send_json({**_to_frame(ev), "age_ms": ev["age_ms"]})
                except Exception:  # noqa: BLE001 — client gone mid-replay; receive loop sees it
                    break

        # Same replay for Arslan's own in-flight answer turn: the journaled
        # stream_start is the preamble without which the store discards every
        # live frame the freshly attached sink is about to deliver.
        for ev in turn_events:
            try:
                await ws.send_json(_to_frame(ev))
            except Exception:  # noqa: BLE001 — client gone mid-replay; receive loop sees it
                break

        # 0.1.42: background jobs outlive sockets — show this tab the cards of
        # jobs still running and any confirmation still waiting for an answer.
        # A finished job is already in the history as its labelled result.
        for job in background_jobs.jobs_for(conversation_id):
            if job.phase != "finished":
                await ws.send_json(job.frame())
        for frame in goal_frames:
            # L7-5b (#938 review): read before the history; a goal started meanwhile already sent its live frame
            # above, and its stale "not started" card would replace it until the next update.
            if background_jobs.goal_job(frame["job_id"]) is None:
                await ws.send_json(frame)
        for card in approvals.pending_cards(conversation_id):
            await ws.send_json(card)

        drainer = asyncio.create_task(_drain())
        reader = asyncio.create_task(_reader())

        while True:
            data = await _receive()
            msg_type = data.get("type")

            if msg_type in ("ping", "pong"):
                continue
            if msg_type in approvals.ANSWERS and approvals.answer(data):
                continue
            if msg_type in approvals.ANSWERS and data.get("source") == "phone":
                continue    # the phone answered a card the Mac had already decided; it got card_resolved
            if msg_type in approvals.ANSWERS:
                # #1260: an answer to a card that no longer waits (its turn was stopped or ended, another surface
                # answered first) is dropped quietly, never "Unknown message type", which the window shows as a
                # model error and which wipes the turn's steps. Its copy here is closed, unless a card of another
                # kind waits under that id (a mismatched reply must not hide a live card).
                call_id = data.get("call_id")
                logger.debug("answer to a card that no longer waits: %s", msg_type)
                if isinstance(call_id, str) and call_id and call_id not in approvals.known_ids():
                    await ws.send_json(protocol.card_resolved(call_id, "declined"))
                continue

            from server.services import task_context, temporary_turn
            if await task_context.is_temporary(conversation_id):
                if msg_type == "user_message":
                    phone_turn["on"] = message_source(data) == "phone"
                    with_context = await task_context.load(conversation_id)
                    from server.services.personal_context import bind
                    with bind(with_context):
                        async with _turn(data):
                            await run_with_confirm_frames(arslan.handle_user_message(
                                conversation_id, data.get("content", ""), emit,
                                attached_context=data.get("attached_context") or None,
                                images=data.get("images") or None,
                                source=message_source(data), whole=data.get("_whole"),
                            ), title=data.get("_whole") or data.get("content") or None)
                elif msg_type == "session_ended":
                    temporary_turn.clear(conversation_id)
                    await ws.send_json({"type": "session_ended_ack", "conversation_id": conversation_id})
                elif msg_type != "resume":
                    await ws.send_json(protocol.error("TEMPORARY_ACTION_UNAVAILABLE",
                        "Temporary conversations do not save memories or perform external actions."))
                continue

            if msg_type == "resume":
                last_id = int(data.get("last_message_id", 0))
                for m in await _history(conversation_id):
                    if m["message_id"] > last_id:
                        await ws.send_json(protocol.message(m["message_id"], m["content"], m["role"]))
                continue

            if msg_type == "resume_task":
                from server.services import task_service
                from server.services.task_repository import TaskError
                from arslan.execution_budget import BudgetExceeded
                task_id, version = data.get("task_id"), data.get("expected_version")
                if not isinstance(task_id, str) or not isinstance(version, int) or isinstance(version, bool) or version < 1:
                    await ws.send_json(protocol.error("INVALID_TASK_RESUME", "invalid_task_resume", recoverable=True))
                    continue
                phone_turn["on"] = False
                try:
                    async with _turn(data):
                        await run_with_confirm_frames(task_service.resume_turn(
                            task_id, version, conversation_id, emit, confirm_command=confirm_command,
                            confirm_workspace_write=confirm_workspace_write, confirm_schedule=confirm_schedule))
                except (TaskError, BudgetExceeded) as exc:
                    code = exc.code if isinstance(exc, TaskError) else "task_budget_exhausted"
                    await ws.send_json(protocol.error("TASK_REVIEW_REQUIRED", code, recoverable=True))
                continue

            if msg_type == "session_ended":
                # Ack only. Session-end distillation, the one thing this frame used to
                # start, was removed in C8-4 (v0.1.63); clients still send the frame and
                # wait for the ack, so the ack stays.
                await ws.send_json({"type": "session_ended_ack",
                                    "conversation_id": data.get("conversation_id")})
                continue

            if msg_type != "user_message":
                await ws.send_json(protocol.error("INVALID_INPUT", "Unknown message type"))
                continue

            content = data.get("content", "")
            phone_turn["on"] = message_source(data) == "phone"
            # Images ride in the frame itself (base64), not through /extract. D4 (v0.1.66 beta.4): the turn saves
            # them with the conversation (server/services/pasted_images.py) and later turns send them again.
            images = data.get("images") or []
            attached = (data.get("attached_context") or "").strip()

            async with _turn(data):
                if not voice.begins(data):
                    continue
                await run_with_confirm_frames(
                    arslan.handle_user_message(conversation_id, content, emit,
                                               attached_context=attached or None,
                                               images=images or None,
                                               source=message_source(data),
                                               from_side_chat=_from_side_chat(data),
                                               said_at=data.get("_said_at"),
                                               came_in=protocol.came_in(data), whole=data.get("_whole"),
                                               attached=protocol.attached(data), his=data["_his"],
                                               confirm_command=confirm_command,
                                               confirm_workspace_write=confirm_workspace_write,
                                               confirm_schedule=confirm_schedule),
                    title=data.get("_whole") or content or None,
                )
    except WebSocketDisconnect:
        return
    except Exception as exc:  # noqa: BLE001
        try:
            await ws.send_json(protocol.error("INTERNAL_ERROR", str(exc), recoverable=True))
            await ws.close(code=1011)
        except Exception:  # noqa: BLE001 — the socket is likely broken already; `finally` below still cleans up
            pass
        return
    finally:
        # Covers EVERY exit: normal return, WebSocketDisconnect (including one
        # surfacing mid-run through a confirm_command receive), internal errors,
        # and task cancellation (server shutdown). detach_sink is idempotent —
        # the drainer may already have detached on a send failure, and if the
        # history push raised before attach_sink ran this is a no-op.
        run_registry.detach_sink(conversation_id, sink)
        from server.services.temporary_turn import clear as clear_temporary
        clear_temporary(conversation_id)
        if drainer is not None:
            drainer.cancel()
        if reader is not None:
            reader.cancel()
        keepalive.cancel()


def _to_frame(ev: dict) -> dict:
    """Map an orchestration event dict to a wire frame (already frame-shaped here)."""
    t = ev.get("type")
    if t == "stream_start":
        # run_id must ride through the rebuild — it is the client's cancel handle (S3-M1).
        return protocol.stream_start_src(ev.get("source", "arslan"), ev.get("spawn_id"),
                                         run_id=ev.get("run_id"), answers=ev.get("answers"))
    if t == "fact_saved":
        return protocol.fact_saved(ev.get("content", ""), bool(ev.get("sensitive")),
                                   entry_id=ev.get("entry_id"), version=ev.get("version"),
                                   reply_message_id=ev.get("reply_message_id"), replaced=bool(ev.get("replaced")),
                                   out_of_view=bool(ev.get("out_of_view")), taken_out=bool(ev.get("taken_out")))
    if t == "tool_call":
        return protocol.tool_call(ev.get("tool", ""), ev.get("args_summary", ""), call=ev.get("call"), why=ev.get("why"))
    if t == "tool_result":
        return protocol.tool_result(ev.get("tool", ""), bool(ev.get("ok")),
                                    ev.get("summary", ""), ev.get("artifact"), ev.get("artifacts"),
                                    call=ev.get("call"), sandbox_denied=bool(ev.get("sandbox_denied")),
                                    exit_code=ev.get("exit_code"), pictures=ev.get("pictures"),
                                    refused=ev.get("refused"))
    return ev  # stream_chunk / stream_end / error already match the wire shape
