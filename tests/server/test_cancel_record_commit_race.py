"""A turn cut short while SQLite is committing one of its task writes.

A cancel ends the turn's await, not the COMMIT: aiosqlite's thread still runs it. Under a level-triggered cancel (an
anyio scope, as the TestClient's portal has) the turn doesn't wait for it either, so its cancel record reads the row
before that COMMIT, writes after it, and is refused (`task_version_conflict`). It was not tried again: the task stayed
"running", and the one-active-turn index refused every later turn of the conversation. In CI that was a test waiting
120 s for the `stream_end` of a refused turn.
"""
import asyncio
import logging
import threading
import time

import aiosqlite.core
import anyio
import pytest
from sqlalchemy import update

from server.db import session as db_session
from server.db.task_models import CompanionTask
from server.services import task_repository, task_service
from server.services.task_repository import TaskError, repository
from tests.server import test_cancel_record_race as race
from tests.server.test_cap8b_registered_tool import _Model, _turn_on
from tests.server.test_job_checks_0159 import _answer_check, run_contract
from tests.server.test_run_command_confirm_flow import _collect_until

window_client, post_turn, no_judge = race.window_client, race.post_turn, race.no_judge


@pytest.fixture
def slow_commit(monkeypatch):
    """The COMMIT of the first turn's `attempt_output` checkpoint takes 0.5 s; the event is set as it begins."""
    begun, armed = threading.Event(), []
    real_execute = aiosqlite.core.Connection._execute
    real_checkpoint = task_repository.TaskRepository.checkpoint

    async def execute(self, function, *args, **kwargs):
        if not armed or begun.is_set() or getattr(function, "__name__", "") != "commit":
            return await real_execute(self, function, *args, **kwargs)

        def slowly():
            begun.set()
            time.sleep(0.5)
            return function(*args, **kwargs)
        return await real_execute(self, slowly)

    async def checkpoint(self, *args, reason="checkpoint", **kwargs):
        value = await real_checkpoint(self, *args, reason=reason, **kwargs)
        if reason == "attempt_output":
            armed.append(reason)
        return value
    monkeypatch.setattr(aiosqlite.core.Connection, "_execute", execute)
    monkeypatch.setattr(task_repository.TaskRepository, "checkpoint", checkpoint)
    return begun


async def _row():
    async with repository() as repo:
        return await repo.get("job-checks")


@pytest.mark.parametrize("cancelled", ["once", "by a scope"])
async def test_a_turn_cancelled_during_a_commit_ends_cancelled(execution_db, slow_commit, cancelled):
    """Cancelled once, its rollback waits behind the COMMIT, and the record starts after both."""
    ended = {}

    async def turn():
        async def body(emit):
            return "Done."
        try:
            await run_contract([_answer_check()], body)
        except BaseException as exc:
            ended["with"] = type(exc)
            raise

    async def committing():
        while not slow_commit.is_set():
            await asyncio.sleep(0.005)
    async with asyncio.timeout(20):
        if cancelled == "by a scope":
            async with anyio.create_task_group() as group:
                group.start_soon(turn)
                await committing()
                group.cancel_scope.cancel()
        else:
            task = asyncio.ensure_future(turn())
            await committing()
            task.cancel()
            await asyncio.wait({task})
        while task_service._KEPT:
            await asyncio.wait(set(task_service._KEPT))
    assert (await _row()).phase == "cancelled"
    assert ended["with"] is asyncio.CancelledError              # as itself, not as the record's TaskError


def test_a_message_sent_in_the_reopened_window_is_answered(window_client, portal, post_turn, monkeypatch, slow_commit):
    _turn_on(monkeypatch, _Model("Hello.", "It is noon."))
    with window_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "user_message", "content": "Hi"})
        _collect_until(window, "stream_end")
        assert slow_commit.wait(10)
    with window_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "user_message", "content": "What is the time?"})
        frames, waiting = race._frames_until_end(window)
    assert not waiting and frames[-1]["type"] == "stream_end", frames
    assert portal.call(race._phases)[0] == "cancelled"


async def _running():
    """A task as its turn leaves it when cut short: running."""
    async def body(emit):
        return "Done."
    await run_contract([_answer_check()], body)
    await _set("running")


async def _set(phase):
    async with db_session.AsyncSessionLocal() as db:
        await db.execute(update(CompanionTask).values(phase=phase, pause_reason=None, cancel_requested=False,
                                                      version=CompanionTask.version + 1))
        await db.commit()


@pytest.fixture
def losing(monkeypatch):
    """`losing(n, then)`: the next n cancel records lose to another write, which leaves the task in `then`."""
    calls, real = [], task_repository.TaskRepository.cancel
    monkeypatch.setattr(task_service, "CANCEL_RECORD_PAUSE_S", 0)

    def lose(times, then="running"):
        async def cancel(self, *args, **kwargs):
            calls.append(args)
            if len(calls) <= times:
                await _set(then)
                raise TaskError("task_version_conflict")
            return await real(self, *args, **kwargs)
        monkeypatch.setattr(task_repository.TaskRepository, "cancel", cancel)
        return calls
    return lose


async def test_a_record_that_loses_is_tried_again_on_the_row_as_it_is_now(execution_db, losing):
    await _running()
    calls = losing(4)
    assert (await task_service._record_cancel("job-checks"))["state"]["phase"] == "cancelled"
    assert len(calls) == 5 and (await _row()).phase == "cancelled"


async def test_a_record_that_keeps_losing_is_given_up_and_logged(execution_db, losing, caplog):
    await _running()
    calls = losing(99)
    with caplog.at_level(logging.WARNING), pytest.raises(TaskError, match="task_version_conflict"):
        await task_service._kept(task_service._record_cancel("job-checks"), "cancelled task not recorded")
    await asyncio.sleep(0)
    assert len(calls) == task_service.CANCEL_RECORD_TRIES == 5
    assert "cancelled task not recorded: TaskError" in caplog.messages


@pytest.mark.parametrize("phase", ["succeeded", "failed", "cancelled"])
async def test_a_task_that_had_ended_keeps_its_end(execution_db, losing, phase):
    await _running()
    await _set(phase)
    calls, version = losing(0), (await _row()).version
    assert (await task_service._record_cancel("job-checks"))["state"]["phase"] == phase
    row = await _row()
    assert (row.phase, row.version, calls) == (phase, version, [])


@pytest.mark.parametrize("phase", ["succeeded", "failed", "cancelled", "waiting_user"])
async def test_a_task_ended_by_the_write_the_record_lost_to_keeps_that_end(execution_db, losing, phase):
    await _running()
    calls, version = losing(1, phase), (await _row()).version
    assert (await task_service._record_cancel("job-checks"))["state"]["phase"] == phase
    row = await _row()
    assert (row.phase, row.version, len(calls)) == (phase, version + 1, 1)


# -- the helper that hung -----------------------------------------------------------------------------------------

class _Window:
    def __init__(self, *frames):
        self.frames = list(frames)

    def receive_json(self):
        assert self.frames, "it read on past the frame that ended the turn"
        return self.frames.pop(0)


@pytest.mark.parametrize("code", ["TASK_REVIEW_REQUIRED", "INTERNAL_ERROR"])
def test_waiting_for_a_frame_fails_at_once_on_an_error_that_ends_the_turn(code):
    error = {"type": "error", "code": code, "message": "task_version_conflict"}
    with pytest.raises(pytest.fail.Exception, match=rf"{code} \(task_version_conflict\) before any 'stream_end'"):
        _collect_until(_Window({"type": "task_state"}, error), "stream_end")
    assert _collect_until(_Window(error), "error") == [error]                     # asked for
    busy, end = {"type": "error", "code": "BUSY"}, {"type": "stream_end"}
    assert _collect_until(_Window(busy, end), "stream_end") == [busy, end]        # the turn goes on
