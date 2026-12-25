"""What a test leaves of a background command never reaches the next one (`command_ends`)."""
from __future__ import annotations

import asyncio

import pytest

from server.services import background_tasks
from tests.server.test_background_tasks_1266 import CONV


@pytest.fixture
def said(tmp_path, monkeypatch):
    """The ends that were told, in a conversation; telling one takes a while."""
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path)
    background_tasks._reset_for_tests()
    told = []

    async def post(task, _note):
        await asyncio.sleep(0.2)
        told.append(task.id)
    monkeypatch.setattr(background_tasks, "_post", post)
    monkeypatch.setattr(background_tasks, "_idle", lambda _cid: False)
    yield told
    background_tasks._reset_for_tests()


async def handed_back(seconds: float) -> background_tasks.Task:
    task = background_tasks.begin("zz", conversation_id=CONV, cwd=".", run_id=None, unattended=False, background=True)

    async def runs():
        await asyncio.sleep(seconds)
        return {"ok": True, "exit_code": 0}
    background_tasks.launch(task, runs)
    background_tasks.to_background(task, moved=False)
    return task


async def being_told(task: background_tasks.Task) -> asyncio.Task:
    for _ in range(1000):
        if task.ender is not None:
            return task.ender
        await asyncio.sleep(0.01)
    raise AssertionError("nothing tells its end")


@pytest.mark.parametrize("how", ["left running", "forgotten", "called ended"])
def test_one_that_a_loop_closes_on_stops_and_leaves_no_task(said, how):
    async def test():
        task = await handed_back(60)
        await asyncio.sleep(0)
        if how == "forgotten":
            background_tasks._reset_for_tests()
        if how == "called ended":                   # as a test does that wants to see it so
            task.state = "exited"
        return task, asyncio.get_running_loop()
    with asyncio.Runner() as runner:
        task, loop = runner.run(test())
    assert task.future.cancelled() and task.ender is None and task.log.closed
    assert not asyncio.all_tasks(loop) and said == []


def test_an_end_that_is_being_told_as_the_loop_closes_is_waited_for(said):
    async def test():
        task = await handed_back(0)
        return await being_told(task), asyncio.get_running_loop()
    with asyncio.Runner() as runner:
        ender, loop = runner.run(test())
    assert ender.done() and not asyncio.all_tasks(loop)


async def test_an_end_before_that_is_told(said):
    task = await handed_back(0)
    await (await being_told(task))
    assert said == ["b1"] and task.state == "exited"
