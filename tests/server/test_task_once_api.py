"""The routes of a task that runs once (v0.1.69; the task itself: test_task_once.py)."""
import asyncio
import time
from datetime import datetime, timedelta

import pytest

from server.db import session as db_session
from server.db.models import ScheduledTask, ScheduledTaskRun
from server.orchestrator import arslan
from server.services import scheduler

API = "/api/v1/scheduled-tasks"


@pytest.fixture(autouse=True)
def shanghai(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture(autouse=True)
def turns(monkeypatch):
    ran = []

    async def answer(conversation_id, user_message, emit, **kw):
        ran.append(user_message)
    monkeypatch.setattr(arslan, "_handle_answer", answer)
    return ran


def _at(ahead: timedelta) -> str:
    return (datetime.utcnow() + ahead).replace(microsecond=0).isoformat() + "Z"


async def _make(client, ahead=timedelta(hours=1), **more) -> dict:
    answer = await client.post(API, json={"name": "Call", "prompt": "p", "schedule_kind": "once", "run_at": _at(ahead), **more})
    assert answer.status_code == 201, answer.text
    return answer.json()


async def _set(task_id, **values) -> None:
    async with db_session.AsyncSessionLocal() as db:
        task = await db.get(ScheduledTask, task_id)
        for key, value in values.items():
            setattr(task, key, value)
        await db.commit()


async def _come(task_id) -> None:
    """Its time comes, and the scheduler looks."""
    past = datetime.utcnow() - timedelta(minutes=9)
    await _set(task_id, run_at=past, next_due_at=past)
    await scheduler.tick()
    while scheduler._tasks:
        await asyncio.gather(*scheduler._tasks)


async def _listed(client, task_id) -> dict:
    [task] = [task for task in (await client.get(API)).json() if task["id"] == task_id]
    return task


def _code(answer) -> tuple:
    return answer.status_code, answer.json()["detail"]["code"]


async def test_waiting_then_finished_with_when_and_how(client):
    task = await _make(client, cron="0 9 * * *", interval_s=5)
    assert (task["schedule_kind"], task["cron"], task["interval_s"], task["once_state"]) == ("once", None, None, "waiting")
    assert task["next_due_at"] == task["run_at"] and (task["finished_at"], task["ran_late"]) == (None, False)
    await _come(task["id"])
    done = await _listed(client, task["id"])
    assert (done["enabled"], done["once_state"], done["last_outcome"], done["paused_reason"], done["ran_late"]) == (
        False, "finished", "ok", None, True)
    [run] = (await client.get(f"{API}/{task['id']}/runs")).json()
    assert done["finished_at"] == run["finished_at"] is not None


async def test_an_offset_is_the_same_instant(client):
    at = (datetime.utcnow() + timedelta(hours=1)).replace(microsecond=0)
    there = (at + timedelta(hours=8)).isoformat() + "+08:00"
    assert (await _make(client, run_at=there))["run_at"] == at.isoformat() == (await _make(client, run_at=at.isoformat()))["run_at"]


@pytest.mark.parametrize("run_at, code", [
    (None, "scheduled.run_at_required"), (_at(timedelta(minutes=-1)), "scheduled.run_at_past"),
    (_at(timedelta(days=367)), "scheduled.run_at_too_far")])
async def test_a_time_that_cannot_be_is_refused_when_made_and_when_moved(client, run_at, code):
    new = {"schedule_kind": "once", "run_at": run_at}
    assert _code(answer := await client.post(API, json={"name": "n", "prompt": "p", **new})) == (422, code)
    if "past" in code:
        assert answer.json()["detail"]["params"]["now"] == f"{datetime.utcnow() + timedelta(hours=8):%Y-%m-%d %H:%M}"
    task = await _make(client)
    assert _code(await client.put(f"{API}/{task['id']}", json=new)) == (422, code)
    assert await _listed(client, task["id"]) == task


async def test_a_finished_one_is_not_resumed_and_a_new_time_makes_it_wait_again(client, turns):
    task = await _make(client)
    url = f"{API}/{task['id']}"
    await _come(task["id"])
    assert _code(await client.post(f"{url}/resume")) == (409, "scheduled.once_finished")
    assert (await client.put(url, json={"name": "Call again"})).json()["once_state"] == "finished"      # a name is no new time
    at = _at(timedelta(hours=2))
    again = (await client.put(url, json={"run_at": at})).json()
    assert (again["once_state"], again["enabled"], again["finished_at"], again["ran_late"]) == ("waiting", True, None, False)
    assert again["next_due_at"] == again["run_at"] == at.removesuffix("Z")
    await _come(task["id"])
    assert turns == ["p", "p"] and (await _listed(client, task["id"]))["once_state"] == "finished"


async def test_a_finished_one_can_become_one_that_repeats_and_the_other_way_round(client):
    task = await _make(client)
    url = f"{API}/{task['id']}"
    await _come(task["id"])
    weekly = (await client.put(url, json={"schedule_kind": "cron", "cron": "30 15 * * 4,1"})).json()
    assert (weekly["enabled"], weekly["run_at"], weekly["once_state"], weekly["last_fired_at"]) == (True, None, None, None)
    assert (weekly["cron_days"], weekly["cron_time"]) == ([1, 4], "15:30")
    once = (await client.put(url, json={"schedule_kind": "once", "run_at": _at(timedelta(hours=1))})).json()
    assert (once["once_state"], once["cron"], once["cron_days"], once["next_due_at"]) == ("waiting", None, None, once["run_at"])


async def test_paused_and_its_time_passed_it_needs_a_new_one(client, turns):
    task = await _make(client)
    url = f"{API}/{task['id']}"
    assert (await client.post(f"{url}/pause")).json()["once_state"] == "paused"
    assert (await client.post(f"{url}/resume")).json()["once_state"] == "waiting"
    await client.post(f"{url}/pause")
    await _set(task["id"], run_at=datetime.utcnow() - timedelta(minutes=1))
    assert _code(await client.post(f"{url}/resume")) == (422, "scheduled.run_at_past")
    await scheduler.tick()
    assert turns == [] and (await _listed(client, task["id"]))["enabled"] is False


async def test_fire_now_runs_a_finished_one_again_and_changes_nothing_else(client, turns):
    task = await _make(client)
    await _come(task["id"])
    before = await _listed(client, task["id"])
    assert (await client.post(f"{API}/{task['id']}/fire-now")).status_code == 202
    while scheduler._tasks:
        await asyncio.gather(*scheduler._tasks)
    after = await _listed(client, task["id"])
    assert turns == ["p", "p"] and after.pop("finished_at") > before.pop("finished_at") and after == before
    async with db_session.AsyncSessionLocal() as db:            # while a run of it goes, it is running, not finished
        db.add(ScheduledTaskRun(task_id=task["id"]))
        await db.commit()
    assert (await _listed(client, task["id"]))["once_state"] == "running"


async def test_the_limit_holds_for_waiting_ones_and_when_a_finished_one_gets_a_new_time(client):
    done = await _make(client)
    await _come(done["id"])
    for _ in range(scheduler.MAX_ENABLED):
        await _make(client)
    refused = (409, "scheduled.enabled_limit_reached")
    new = {"run_at": _at(timedelta(hours=1))}
    assert _code(await client.post(API, json={"name": "n", "prompt": "p", "schedule_kind": "once", **new})) == refused
    assert _code(await client.put(f"{API}/{done['id']}", json=new)) == refused
    assert (await _listed(client, done["id"]))["once_state"] == "finished"
