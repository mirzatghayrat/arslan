"""v0.1.64: a window closed while its turn is still finishing. The turn is cancelled and its cancel record is written
by a detached task (task_service._run), which outlives the turn lock. Until it commits, the task is still "running",
and the conversation's next turn would hit the one-active-turn index and be refused with `task_version_conflict`: a
window reopened and typed into at once lost its message. The next turn now waits for that record (bounded), and retries
a refused start once."""
import asyncio
import threading
import time

import pytest
from sqlalchemy import select

from server.db import session as db_session
from server.db.models import ArslanMessage, Run
from server.db.task_models import CompanionTask
from server.services import approvals, run_recorder, task_context, task_repository, task_service
from tests.server import test_cap8b_memory_import as base
from tests.server.conftest import SOON_S, build_ws_client
from tests.server.test_cap8b_registered_tool import _Model, _turn_on

post_turn, no_judge = base.post_turn, base.no_judge


@pytest.fixture
def window_client(tmp_path, monkeypatch, portal):
    approvals._reset_for_tests()
    yield build_ws_client(portal, tmp_path, monkeypatch, db_name="race.db")
    approvals._reset_for_tests()


def _frames_until_end(window, seconds=15.0):
    """Frames until `stream_end` or an error frame, read on a thread so a turn that never ends fails here in
    `seconds` rather than at the 120 s timeout. Returns (frames, still_waiting)."""
    frames = []

    def read():
        try:
            for _ in range(80):
                frame = window.receive_json()
                frames.append(frame)
                if frame.get("type") in ("stream_end", "error"):
                    return
        except Exception:  # noqa: BLE001 — the socket closed under the reader: the frames so far say why
            return
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(seconds)
    return frames, reader.is_alive()


async def _phases():
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(CompanionTask).order_by(CompanionTask.created_at))).scalars().all()
    return [row.phase for row in rows]


async def _user_messages():
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(ArslanMessage).where(ArslanMessage.role == "user"))).scalars().all()
    return [row.content for row in rows]


def _cut_short(window_client, portal, monkeypatch, held_record):
    """A turn whose window closes after its reply, while the task's finish is still running; its cancel record is
    `held_record`'s to write."""
    real_finish = task_repository.TaskRepository.finish
    held = {"finish": False}

    async def finish(self, *args, **kwargs):
        if not held["finish"]:
            held["finish"] = True
            await asyncio.Event().wait()          # cancelled when the window closes
        return await real_finish(self, *args, **kwargs)
    monkeypatch.setattr(task_repository.TaskRepository, "finish", finish)
    monkeypatch.setattr(task_service, "_record_cancel", held_record)
    with window_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "user_message", "content": "Hi"})
        frames, waiting = _frames_until_end(window)
        assert not waiting and frames[-1]["type"] == "stream_end", frames
        deadline = time.monotonic() + 10
        while not held["finish"]:
            assert time.monotonic() < deadline, "the turn never reached its finish"
            time.sleep(0.02)
    assert portal.call(_phases)[-1] == "running"   # the record is not written yet


def test_a_window_closed_as_the_run_is_written_down_closes_and_the_run_has_its_end(window_client, portal, post_turn,
                                                                                   monkeypatch):
    """The server's end of a socket is cancelled again on every turn of the loop until it is out."""
    _turn_on(monkeypatch, _Model("Hello."))
    start, written = run_recorder.RunRecorder.start, threading.Event()

    async def started(**kwargs):
        recorder = await start(**kwargs)
        written.set()
        await asyncio.sleep(0.3)                # the window closes meanwhile
        return recorder
    monkeypatch.setattr(run_recorder.RunRecorder, "start", started)

    def window():
        with window_client.websocket_connect("/ws/arslan/main") as socket:
            socket.receive_json()
            socket.send_json({"type": "user_message", "content": "Hi"})
            written.wait(15)
    closing = threading.Thread(target=window, daemon=True)
    closing.start()
    closing.join(20)
    assert written.is_set() and not closing.is_alive(), "the window never closed"

    async def ends():
        async with db_session.AsyncSessionLocal() as db:
            return (await db.execute(select(Run.status, Run.ended_at.is_not(None)))).all()
    assert portal.call(ends) == [("cancelled", True)]
    deadline = time.monotonic() + 10
    while portal.call(_phases) != ["cancelled"]:            # by a task of its own, which the window doesn't wait for
        assert time.monotonic() < deadline, portal.call(_phases)
        time.sleep(0.02)


def test_the_next_turn_starts_after_the_cancel_record(window_client, portal, post_turn, monkeypatch):
    """The record is let go once the next turn has begun (its context loaded), and then lingers while that turn could
    create its task. The task is created only after the earlier one reads "cancelled", and the turn answers."""
    _turn_on(monkeypatch, _Model("Hello.", "It is noon."))
    real_record, real_load = task_service._record_cancel, task_context.load
    gates = {}
    seen_at_create = []

    def gate(name):
        return gates.setdefault(name, asyncio.Event())

    async def held_record(task_id):
        await gate("next turn began").wait()
        try:      # long enough for a start that does not wait to create its task first
            await asyncio.wait_for(gate("created").wait(), timeout=2)
        except TimeoutError:
            pass
        return await real_record(task_id)

    async def load(*args, **kwargs):
        gate("next turn began").set()
        return await real_load(*args, **kwargs)

    real_create = task_repository.TaskRepository.create

    async def create(self, *args, **kwargs):
        seen_at_create.append(await _phases())
        gate("created").set()
        return await real_create(self, *args, **kwargs)
    _cut_short(window_client, portal, monkeypatch, held_record)
    monkeypatch.setattr(task_context, "load", load)
    monkeypatch.setattr(task_repository.TaskRepository, "create", create)
    with window_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "user_message", "content": "What is the time?"})
        frames, waiting = _frames_until_end(window)
    assert not waiting, f"the next turn never ended: {frames}"
    assert seen_at_create[0] == ["cancelled"], seen_at_create
    assert frames[-1]["type"] == "stream_end", frames
    assert portal.call(_phases)[0] == "cancelled"
    assert "What is the time?" in portal.call(_user_messages)


def test_a_record_that_never_commits_costs_a_bounded_wait_and_a_resend(window_client, portal, post_turn, monkeypatch):
    """The wait has a bound, and so has the retry. A start still refused after both says so: the message was not
    stored, and the frame is `task_version_conflict`, which the window shows as "this one did not start. Send it
    again" (web chatTaskErrorKey). The text is the window's to resend; the server keeps nothing of it."""
    _turn_on(monkeypatch, _Model("Hello.", "It is noon."))
    monkeypatch.setattr(task_service, "CANCEL_RECORD_WAIT_S", 0.3)
    stuck, waits, wait = {}, [], task_service._cancel_recorded

    async def timed(conversation_id):              # the wait alone: how long the whole turn takes is the machine's
        began = time.monotonic()
        await wait(conversation_id)
        waits.append(time.monotonic() - began)

    async def never_written(task_id):
        stuck["event"] = asyncio.Event()
        await stuck["event"].wait()
    _cut_short(window_client, portal, monkeypatch, never_written)
    monkeypatch.setattr(task_service, "_cancel_recorded", timed)
    with window_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "user_message", "content": "What is the time?"})
        frames, waiting = _frames_until_end(window, seconds=30)

    async def let_go():
        stuck["event"].set()
    portal.call(let_go)
    assert not waiting, f"the next turn waited on the record without a bound: {frames}"
    assert frames[-1] == {"type": "error", "code": "TASK_REVIEW_REQUIRED", "message": "task_version_conflict",
                          "recoverable": True}, frames
    assert len(waits) == 1 and waits[0] < SOON_S, waits
    assert "What is the time?" not in portal.call(_user_messages)


async def _paused_task(conversation_id: str) -> int:
    """An earlier task of the conversation, paused part-way and so resumable. Returns its version."""
    async def attempt(emit):
        task_service.current().pause_reason = "task_no_progress"
        return "Partial evidence, not completion"
    await task_context.execute_entry(conversation_id, "Check the report", lambda event: None, attempt,
                                     task_id="paused-task")
    async with task_repository.repository() as repo:
        row = await repo.get("paused-task")
    assert row.phase == "waiting_user"
    return row.version


def test_a_resume_starts_after_the_cancel_record(window_client, portal, post_turn, monkeypatch):
    """Resume pressed in the reopened window, on an earlier paused task, while the closed window's turn is still
    writing its cancel record: the resume waits for it, and the resumed turn answers."""
    _turn_on(monkeypatch, _Model("Hello.", "Checked."))
    version = portal.call(_paused_task, "main")
    real_record, real_load, real_start = task_service._record_cancel, task_context.load, task_repository.TaskRepository.start
    gates, seen_at_start = {}, []

    def gate(name):
        return gates.setdefault(name, asyncio.Event())

    async def held_record(task_id):
        await gate("resume began").wait()
        try:      # long enough for a resume that does not wait to start first
            await asyncio.wait_for(gate("started").wait(), timeout=2)
        except TimeoutError:
            pass
        return await real_record(task_id)
    _cut_short(window_client, portal, monkeypatch, held_record)

    async def load(*args, **kwargs):
        gate("resume began").set()
        return await real_load(*args, **kwargs)

    async def start(self, task_id, *args, **kwargs):
        if task_id == "paused-task":
            seen_at_start.append(await _phases())
            gate("started").set()
        return await real_start(self, task_id, *args, **kwargs)
    monkeypatch.setattr(task_context, "load", load)
    monkeypatch.setattr(task_repository.TaskRepository, "start", start)
    with window_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "resume_task", "task_id": "paused-task", "expected_version": version})
        frames, waiting = _frames_until_end(window)
    assert not waiting, f"the resumed turn never ended: {frames}"
    assert seen_at_start[0] == ["waiting_user", "cancelled"], seen_at_start
    assert frames[-1]["type"] == "stream_end", frames


def _counting_waits(monkeypatch) -> list[str]:
    """Each call of `_cancel_recorded` from here on, by conversation."""
    real, waits = task_service._cancel_recorded, []

    async def counted(conversation_id):
        waits.append(conversation_id)
        return await real(conversation_id)
    monkeypatch.setattr(task_service, "_cancel_recorded", counted)
    return waits


def test_a_start_refused_once_is_retried(window_client, portal, post_turn, monkeypatch):
    """A start refused once (the record committed just after the wait, or another writer held the lock) is tried
    again, and the turn answers. The retry does not wait for the record again: a start waits once at most."""
    _turn_on(monkeypatch, _Model("Hello."))
    waits = _counting_waits(monkeypatch)
    real_start, refused = task_repository.TaskRepository.start, []

    async def start(self, *args, **kwargs):
        if not refused:
            refused.append(1)
            raise task_repository.TaskError("task_version_conflict")
        return await real_start(self, *args, **kwargs)
    monkeypatch.setattr(task_repository.TaskRepository, "start", start)
    with window_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "user_message", "content": "Hi"})
        frames, waiting = _frames_until_end(window)
    assert refused and not waiting and frames[-1]["type"] == "stream_end", frames
    assert portal.call(_phases) != []
    assert waits == ["main"], waits


def test_a_resume_refused_once_is_retried_without_a_second_wait(window_client, portal, post_turn, monkeypatch):
    """As a turn's start: a resume refused once is tried again straight away, and the resumed turn answers."""
    _turn_on(monkeypatch, _Model("Checked."))
    version = portal.call(_paused_task, "main")
    waits = _counting_waits(monkeypatch)
    real_start, refused = task_repository.TaskRepository.start, []

    async def start(self, task_id, *args, **kwargs):
        if task_id == "paused-task" and not refused:
            refused.append(1)
            raise task_repository.TaskError("task_version_conflict")
        return await real_start(self, task_id, *args, **kwargs)
    monkeypatch.setattr(task_repository.TaskRepository, "start", start)
    with window_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "resume_task", "task_id": "paused-task", "expected_version": version})
        frames, waiting = _frames_until_end(window)
    assert refused and not waiting and frames[-1]["type"] == "stream_end", frames
    assert waits == ["main"], waits


@pytest.mark.parametrize("ending", ["written", "raises", "cancelled"])
def test_the_registry_forgets_a_record_once_it_is_done(monkeypatch, ending):
    """`_cancel_records` keeps a conversation's record only while it is being written: gone once it is written, once
    it raised, once it was cancelled, also when a start's bounded wait gave up on it first."""
    monkeypatch.setattr(task_service, "CANCEL_RECORD_WAIT_S", 0.05)
    monkeypatch.setattr(task_service, "_cancel_records", {})

    async def scenario():
        let_go = asyncio.Event()

        async def record():
            await let_go.wait()
            if ending == "raises":
                raise RuntimeError("the record failed")
            return {"phase": "cancelled"}
        recording = asyncio.ensure_future(record())
        task_service._pending_cancel("leak-check", recording)
        await task_service._cancel_recorded("leak-check")       # times out: the record is still being written
        assert not recording.done()
        assert task_service._cancel_records == {"leak-check": recording}
        if ending == "cancelled":
            recording.cancel()
        else:
            let_go.set()
        await asyncio.wait({recording})
        if not recording.cancelled():
            recording.exception()                                # retrieved, as `_kept` does
        await asyncio.sleep(0)                                   # its done callbacks run
        assert task_service._cancel_records == {}

        written = asyncio.ensure_future(asyncio.sleep(0, result={"phase": "cancelled"}))
        task_service._pending_cancel("leak-check", written)
        await task_service._cancel_recorded("leak-check")       # a normal finish, inside the wait
        await asyncio.sleep(0)
        assert task_service._cancel_records == {}
    asyncio.run(scenario())


def test_a_reused_conversation_keeps_its_newer_record(monkeypatch):
    """A record that finishes after a newer one was noted for its conversation leaves the newer one in place."""
    monkeypatch.setattr(task_service, "_cancel_records", {})

    async def scenario():
        older_go, newer_go = asyncio.Event(), asyncio.Event()
        older = asyncio.ensure_future(older_go.wait())
        newer = asyncio.ensure_future(newer_go.wait())
        task_service._pending_cancel("leak-check", older)
        task_service._pending_cancel("leak-check", newer)
        older_go.set()
        await older
        await asyncio.sleep(0)
        assert task_service._cancel_records == {"leak-check": newer}
        newer_go.set()
        await newer
        await asyncio.sleep(0)
        assert task_service._cancel_records == {}
    asyncio.run(scenario())
