"""The progress page's list (`progress_page.listing`, GET /progress/runs): a task is one run with what works for it folded
in, counted and costed once, on the owner's own day. Money that no task holds has its own place, so that everything adds
up to what the usage page's records say. The invented runs here are stored as the recorder stores them."""
import asyncio
import json
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, event, select, update

from arslan import execution_budget
from arslan.companion.contracts import CheckResult
from arslan.execution_budget import current as current_budget
from arslan.llm import prices
from server import config
from server.db.companion_models import ConversationContext
from server.db.models import ArslanMessage, Run, RunStep, ScheduledTask, ScheduledTaskRun, UsageLedger
from server.db.task_models import CompanionTask, TaskAttempt, TaskEvent, TaskRevision
from server.services import (
    approvals,
    background_jobs,
    host_run,
    personal_context,
    progress,
    progress_page,
    sub_sessions,
    task_service,
    task_validation,
)
from server.services.progress import _job_stuck
from server.services.task_repository import TaskError, repository
from server.services.task_restore import quarantine_sync
from tests.server.test_task_repository import evidence, spec
from tests.server.test_task_service import Crash
from tests.server.test_task_service import run as run_turn

NOW = datetime(2026, 12, 22, 12, 0, 0)


@pytest.fixture(autouse=True)
def local_time(monkeypatch):
    """The Mac's time zone, as the server's process reads it."""
    def use(zone: str) -> None:
        monkeypatch.setenv("TZ", zone)
        time.tzset()
    use("UTC")
    yield use
    monkeypatch.undo()
    time.tzset()


class World:
    """Runs, sub-sessions and helper calls, by the minute after 08:00 of 22 December."""

    def __init__(self, maker):
        self.maker, self.now = maker, NOW

    async def add(self, *rows):
        async with self.maker() as db:
            db.add_all(rows)
            await db.commit()
            return rows[0]

    async def run(self, conversation="c", start=0, minutes=1, *, status="completed", usd=0.1, **kw) -> int:
        began = kw.pop("at", None) or datetime(2026, 12, 22, 8) + timedelta(minutes=start)
        live = status == "recording"
        run = await self.add(Run(**{
            "conversation_id": conversation, "kind": "host", "spawn_name": "Arslan", "user_message": "Compare laptops",
            "started_at": began, "created_at": began, "ended_at": None if live else began + timedelta(minutes=minutes),
            "status": status, "model": "model-x", "provider": "example", "tokens_in": 10, "tokens_out": 5,
            "usd": None if live else usd, "priced": None if live else True, **kw}))
        return run.id

    async def sub(self, name, parent, start, minutes=1, *, started_by=None, usd=0.01, **kw) -> int:
        """A sub-session and its first run. `started_by`: the run whose step names it."""
        at = kw.get("at") or datetime(2026, 12, 22, 8) + timedelta(minutes=start)
        await self.add(ConversationContext(id=name, kind="sub", parent_id=parent, created_at=at))
        if started_by is not None:
            await self.add(RunStep(run_id=started_by, seq=start, kind="tool_call", ref={"tool": "start_sub_session", "ok": True},
                                   detail={"args_full": "{}", "result_raw": json.dumps({"ok": True, "sub_session_id": name})}))
        return await self.run(name, start, minutes, usd=usd, **{"user_message": "Find prices", **kw})

    async def summary(self, conversation, start, minutes=1, *, usd=0.02, **kw) -> int:
        run_id = await self.run(conversation, start, minutes, usd=usd, user_message="Sum up", **kw)
        task = f"{sub_sessions.SUMMARY_JOB}{run_id}"
        await self.add(CompanionTask(id=task, conversation_id=conversation, attempt_id="a", budget={}, phase="succeeded"),
                       TaskAttempt(id=f"at-{run_id}", task_id=task, number=1, spec_revision=1, status="succeeded", run_ids=[run_id]),
                       TaskEvent(task_id=task, sequence=1, attempt_id=f"at-{run_id}", kind="state_changed", payload={"phase": "succeeded"}))
        return run_id

    async def call(self, usd=0.001, *, run_id=None, conversation="c", start=1, **kw):
        await self.add(UsageLedger(scope="titler", ts=datetime(2026, 12, 22, 8) + timedelta(minutes=start), usd=usd,
                                   conversation_id=conversation, run_id=run_id, **{"priced": True, **kw}))

    async def list(self, days=7) -> dict:
        async with self.maker() as db:
            return await progress_page.listing(db, days, self.now)


@pytest.fixture
def world(client, tmp_path, monkeypatch):
    # Its own data folder: the runs here have small ids and a fixed start, so a folder copy that another test left under
    # the same id in the session's shared one would read as this run's.
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path / "data")
    return World(client.db_maker)


def _card(monkeypatch, *cards):
    monkeypatch.setattr(approvals, "all_pending", lambda: [
        {"call_id": f"card-{n}", "opened_at": 1_766_390_400.0 + n, "expires_at": 1_766_394_000.0 + n, "island_ok": True, **card}
        for n, card in enumerate(cards)])


def _brief(rows) -> list[tuple]:
    return [(row["run_id"], row["state"], row["usd"], row["sub_sessions"]) for row in rows]


async def _adds_up(world, found: dict) -> None:
    """Everything in the answer is what the usage page's own records hold for the same days."""
    from server.api.usage import fetch_usage_items, item_cost
    since = progress_page._utc(progress_page._local_day(world.now) - timedelta(days=found["days"] - 1))
    prices = [item_cost(item) for item in await fetch_usage_items(since=since)]
    totals = found["totals"]
    assert (totals["usd"] + totals["usd_partial"] + totals["not_in_tasks"]["usd"] + found["left_out"]["side_chats"]["usd"]
            == pytest.approx(sum(price or 0.0 for price in prices), abs=1e-6))
    states = ("done", "stopped", "failed", "ended", "running", "waiting")
    assert totals["tasks"] == sum(totals[state] for state in states) == found["rows_total"] + totals["waiting"]
    for key in ("tasks", "cost_unknown", *states):
        assert totals[key] == sum(day[key] for day in found["by_day"]), key
    assert totals["usd"] == pytest.approx(sum(row["usd"] or 0.0 for row in found["rows"]), abs=1e-6)
    assert (sum(model["usd"] for model in found["by_model"])
            == pytest.approx(totals["usd"] + totals["usd_partial"] + totals["not_in_tasks"]["usd"], abs=1e-6))


# -- folding ------------------------------------------------------------------------------------------------------

async def test_a_task_holds_its_sub_sessions_their_own_and_every_helper_call(world):
    root = await world.run(minutes=2)
    first = await world.sub("sub-1", "c", 1, minutes=10, started_by=root)
    await world.sub("sub-2", "sub-1", 3, minutes=1)                       # no step names it: the run going when it began
    await world.call(run_id=root)
    await world.call(run_id=first, conversation="sub-1")
    found = await world.list()
    assert _brief(found["rows"]) == [(root, "done", 0.122, 2)]
    row = found["rows"][0]
    assert (row["ended_at"], row["duration_ms"]) == ("2026-12-22T08:11:00Z", 11 * 60_000)
    assert found["totals"]["tasks"] == 1 and found["totals"]["not_in_tasks"] == {"usd": 0.0, "calls": 0, "unknown": 0}
    await _adds_up(world, found)


async def test_what_the_user_types_into_a_sub_session_later_is_a_task_of_its_own(world):
    root = await world.run()
    await world.sub("sub-1", "c", 0, started_by=root)
    later = await world.run("sub-1", 30)
    assert _brief((await world.list())["rows"]) == [(later, "done", 0.1, 0), (root, "done", 0.11, 1)]


async def test_a_deleted_sub_session_stays_in_its_task_and_one_nothing_names_is_never_guessed(world):
    root = await world.run()
    await world.sub("sub-1", None, 1, started_by=root)                    # a tombstone: no parent any more
    alone = await world.sub("sub-9", None, 2)
    await world.summary("c", 4)
    async with world.maker() as db:
        for name in ("sub-1", "sub-9"):
            (await db.get(ConversationContext, name)).kind = "deleted"
        await db.commit()
    found = await world.list()
    assert _brief(found["rows"]) == [(alone, "done", 0.01, 0), (root, "done", 0.13, 1)]
    await _adds_up(world, found)


async def test_the_summary_turn_is_the_end_and_the_outcome_of_the_task_whose_sub_sessions_it_sums_up(world):
    root = await world.run()
    await world.sub("sub-1", "c", 0, minutes=5, started_by=root)
    await world.summary("c", 6, minutes=2, status="failed", error_kind="ProviderError", error_text="boom")
    row = (await world.list())["rows"][0]
    assert (row["run_id"], row["state"], row["reason"]) == (root, "failed", {"code": "error", "detail": None, "text": "boom"})
    assert (row["usd"], row["ended_at"]) == (0.13, "2026-12-22T08:08:00Z")


async def test_two_summaries_close_together_each_go_to_their_own_task(world):
    """The second sub-session ends while the first summary is being written: that summary took its reports before, so it
    covers the first one only, and the next covers the second."""
    one = await world.run(minutes=1)
    await world.sub("sub-1", "c", 0, minutes=4, started_by=one)           # ends 08:04
    two = await world.run(start=2, minutes=1)
    await world.sub("sub-2", "c", 2, minutes=4, started_by=two)           # ends 08:06
    await world.summary("c", 5, minutes=2, usd=0.02)                      # 08:05 to 08:07
    await world.summary("c", 7, minutes=1, usd=0.04)
    assert _brief((await world.list())["rows"]) == [(two, "done", 0.15, 1), (one, "done", 0.13, 1)]


async def test_a_summary_of_two_tasks_is_a_row_of_its_own(world):
    one, two = await world.run(minutes=1), await world.run(start=2, minutes=1)
    await world.sub("sub-1", "c", 0, minutes=4, started_by=one)
    await world.sub("sub-2", "c", 2, minutes=2, started_by=two)
    summary = await world.summary("c", 5)
    found = await world.list()
    assert _brief(found["rows"]) == [(summary, "done", 0.02, 0), (two, "done", 0.11, 1), (one, "done", 0.11, 1)]
    assert [row["origin"] for row in found["rows"]] == ["summary", "chat", "chat"]
    await _adds_up(world, found)


FAILED = {"status": "failed", "error_kind": "X", "error_text": "boom"}


async def test_later_work_in_an_old_sub_session_and_its_summary_are_no_part_of_the_old_task(world):
    old = datetime(2026, 12, 17, 9)
    root = await world.run(at=old)
    await world.sub("sub-1", "c", 0, minutes=3, started_by=root, at=old)
    await world.summary("c", 0, at=old + timedelta(minutes=5))
    typed = await world.run("sub-1", 0, 5, usd=0.05)                      # the user wrote there today
    await world.summary("c", 6, usd=0.04, **FAILED)
    found = await world.list()
    assert _brief(found["rows"]) == [(typed, "done", 0.09, 0), (root, "done", 0.13, 1)]
    await _adds_up(world, found)


async def test_the_last_summary_in_the_tasks_own_conversation_is_its_outcome(world):
    """The first summary started another sub-session, so the next one is part of that summary's work; and a summary written
    inside a sub-session is never the task's last word."""
    root = await world.run(minutes=1)
    first = await world.sub("sub-1", "c", 0, minutes=2, started_by=root)
    await world.sub("sub-2", "sub-1", 0, started_by=first)
    await world.summary("sub-1", 1, **FAILED)
    again = await world.summary("c", 3)
    assert _brief((await world.list())["rows"]) == [(root, "done", 0.16, 2)]
    await world.sub("sub-3", "c", 3, minutes=2, started_by=again)
    await world.summary("c", 6, **FAILED)
    assert _brief((await world.list())["rows"]) == [(root, "failed", 0.19, 3)]


async def test_a_parent_is_never_guessed_with_two_runs_going_and_the_sub_session_still_counts(world):
    chat = await world.run(minutes=5)
    job = await world.run(start=1, minutes=30)
    alone = await world.sub("sub-1", "c", 2)                              # either could have started it
    await world.sub("sub-2", "c", 3, started_by=job)
    both = await world.summary("c", 40)                                   # it covers the untied one too
    found = await world.list()
    assert _brief(found["rows"]) == [(both, "done", 0.02, 0), (alone, "done", 0.01, 0), (job, "done", 0.11, 1), (chat, "done", 0.1, 0)]
    await world.sub("sub-3", "c", 50, started_by=None)                    # nothing was going at all
    assert (await world.list())["totals"]["tasks"] == 5


async def test_a_sub_session_kept_when_its_parent_was_deleted_stays_in_its_task(world):
    root = await world.run()
    await world.sub("sub-1", "c", 0, started_by=root)
    async with world.maker() as db:
        kept = await db.get(ConversationContext, "sub-1")
        kept.kind, kept.parent_id = "chat", None
        await db.commit()
    typed = await world.run("sub-1", 9)
    assert _brief((await world.list())["rows"]) == [(typed, "done", 0.1, 0), (root, "done", 0.11, 1)]


async def test_a_summary_covers_what_ended_in_the_week_before_it_and_a_restart_cut_gave_it_no_report(world):
    """A report a restart lost is never summed up, so the old sub-session doesn't make a later summary one of two tasks."""
    old = datetime(2026, 12, 10, 9)
    lost = await world.run(at=old)
    await world.sub("sub-1", "c", 0, started_by=lost, at=old)
    root = await world.run(minutes=1)
    await world.sub("sub-2", "c", 0, minutes=2, started_by=root)
    other = await world.run(start=1, minutes=1)
    await world.sub("sub-3", "c", 1, started_by=other, status="interrupted")
    await world.summary("c", 5)
    rows = {row["run_id"]: row["usd"] for row in (await world.list(30))["rows"]}
    assert rows == {lost: 0.11, root: 0.13, other: 0.11}


async def test_a_sub_session_that_ended_two_days_before_the_first_day_still_counts_for_a_summary(world):
    """Not found, it would leave the summary with one task's work alone, and tie it there."""
    before = datetime(2026, 12, 14, 9)
    one, two = await world.run(at=before), await world.run(at=before + timedelta(days=2))
    await world.sub("sub-1", "c", 0, started_by=one, at=before)
    await world.sub("sub-2", "c", 0, started_by=two, at=before + timedelta(days=2))
    summary = await world.summary("c", 0, at=before + timedelta(days=3))
    assert [row["run_id"] for row in (await world.list(7))["rows"]] == [summary, two]


async def test_a_summary_is_tied_the_same_whichever_days_are_asked_for(world):
    """What it covers ended before the seven days began: it still sums up two tasks."""
    before = datetime(2026, 12, 15, 23, 50)
    one, two = await world.run(at=before), await world.run(at=before + timedelta(minutes=2))
    await world.sub("sub-1", "c", 0, started_by=one, at=before)
    await world.sub("sub-2", "c", 0, minutes=9, started_by=two, at=before + timedelta(minutes=2))
    summary = await world.summary("c", 0, at=datetime(2026, 12, 16, 0, 2))
    assert [row["run_id"] for row in (await world.list(7))["rows"]] == [summary]
    assert summary in {row["run_id"] for row in (await world.list(30))["rows"]}


# -- money --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("what", ["its run", "its sub-session", "a helper call"])
async def test_one_unknown_part_makes_the_cost_unknown_never_zero(world, what):
    root = await world.run(usd=None if what == "its run" else 0.1)
    await world.sub("sub-1", "c", 0, started_by=root, usd=None if what == "its sub-session" else 0.01)
    await world.call(None if what == "a helper call" else 0.001, run_id=root)
    priced = await world.run("d", 5, usd=0.2)
    found = await world.list()
    rows = {row["run_id"]: row for row in found["rows"]}
    known = {"its run": 0.011, "its sub-session": 0.101, "a helper call": 0.11}[what]
    assert (rows[root]["usd"], rows[root]["cost"], rows[root]["usd_known"]) == (None, "unknown", known)
    assert (rows[priced]["usd"], rows[priced]["cost"]) == (0.2, "known")
    assert (found["totals"]["usd"], found["totals"]["cost_unknown"], found["totals"]["usd_partial"]) == (0.2, 1, known)
    await _adds_up(world, found)


async def test_what_no_task_holds_is_named_apart_and_so_are_side_chats(world):
    await world.run()
    await world.call(0.005)                                                # before the ledger named runs
    await world.call(None, conversation=None)
    side = await world.run("side-1", 3, usd=0.07)
    await world.call(0.002, run_id=side, conversation="side-1")
    await world.call(0.003, conversation="side-1")
    await world.call(9.0, start=-60 * 24 * 30)                            # not in these days
    found = await world.list()
    assert found["totals"]["tasks"] == 1 and found["totals"]["usd"] == 0.1
    assert found["totals"]["not_in_tasks"] == {"usd": 0.005, "calls": 2, "unknown": 1}
    assert found["left_out"]["side_chats"] == {"runs": 1, "usd": 0.075, "calls": 3, "unknown": 0}
    await _adds_up(world, found)


async def test_a_sub_sessions_run_whose_task_began_before_these_days_is_not_lost(world):
    root = await world.run(at=datetime(2026, 12, 15, 23, 59))              # the day before the first of the seven
    await world.add(ConversationContext(id="sub-1", kind="sub", parent_id="c", created_at=datetime(2026, 12, 15, 23, 59, 30)))
    await world.run("sub-1", at=datetime(2026, 12, 16, 0, 1), usd=0.03)
    found = await world.list()
    assert found["rows"] == [] and found["totals"]["not_in_tasks"] == {"usd": 0.03, "calls": 1, "unknown": 0}
    await _adds_up(world, found)
    assert _brief((await world.list(30))["rows"]) == [(root, "done", 0.13, 1)]


async def test_a_summary_just_after_midnight_goes_where_its_task_went(world):
    """Its task and the sub-session were the day before these days: it is no task of its own."""
    before = datetime(2026, 12, 15, 23, 50)
    root = await world.run(at=before)
    await world.sub("sub-1", "c", 0, started_by=root, at=before)
    await world.summary("c", 0, at=datetime(2026, 12, 16, 0, 1))
    found = await world.list()
    assert found["rows"] == [] and found["totals"]["not_in_tasks"] == {"usd": 0.02, "calls": 1, "unknown": 0}


def _model(model, tokens, usd, unknown=0, *, estimated=False, provider="example") -> dict:
    return {"provider": provider, "model": model, "tokens": tokens, "estimated": estimated, "usd": usd, "unknown": unknown}


async def test_each_models_share_is_every_run_and_call_once(world):
    """A run that used two models is stored with its whole cost and the one that read and wrote the most."""
    root = await world.run(usd=0.3, task_tokens=900)
    await world.sub("sub-1", "c", 0, started_by=root, usd=0.05, task_tokens=70, model="model-y")
    await world.summary("c", 3, usd=0.02, task_tokens=30)
    await world.call(0.004, run_id=root, model="model-y", provider="example", tokens_total=11)
    await world.call(None, run_id=root, model="model-y", provider="example", tokens_total=5)          # no known price
    await world.call(0.001, model="model-z", provider="example", tokens_total=2000)                   # no task holds it
    await world.run("d", 5, usd=None, task_tokens=40, tokens_estimated=True)
    await world.run("e", 6, usd=None, model=None, provider=None, status="interrupted")
    side = await world.run("side-1", 7, usd=7.0, task_tokens=5000, model="model-s")
    await world.call(0.5, run_id=side, conversation="side-1", model="model-s", tokens_total=9)
    await world.call(0.5, conversation="side-1", model="model-s", tokens_total=9)
    for days in (7, 30):
        found = await world.list(days)
        assert found["by_model"] == [
            _model("model-x", 970, 0.32, 1, estimated=True), _model("model-y", 86, 0.054, 1), _model("model-z", 2000, 0.001),
            _model(None, 0, 0.0, 1, provider=None)]
        await _adds_up(world, found)


async def test_the_same_model_of_two_providers_is_two_and_ties_have_one_order(world):
    for start, (provider, model, tokens) in enumerate((
            ("b", "model-x", 5), ("a", "model-y", 5), (None, None, 5), ("a", "model-x", 5), ("a", "model-w", 9))):
        await world.run(f"c{start}", start, provider=provider, model=model, task_tokens=tokens)
    found = await world.list()
    assert [(one["provider"], one["model"]) for one in found["by_model"]] == [
        ("a", "model-w"), (None, None), ("a", "model-x"), ("a", "model-y"), ("b", "model-x")]


async def test_a_run_still_going_has_no_model_yet_and_its_helper_calls_count(world):
    root = await world.run(status="recording", model=None, provider=None, task_tokens=0)
    await world.call(0.004, run_id=root, model="model-y", provider="example", tokens_total=11)
    found = await world.list()
    assert found["by_model"] == [_model("model-y", 11, 0.004)]
    await _adds_up(world, found)


@pytest.mark.parametrize("days,before,first", [(7, "2026-12-16T04:59", "2026-12-16T05:00"), (30, "2026-11-23T04:59", "2026-11-23T05:00")])
async def test_each_models_share_starts_where_the_owners_first_day_does(world, local_time, days, before, first):
    local_time("America/New_York")
    await world.run(at=datetime.fromisoformat(before), model="model-before", task_tokens=3)
    root = await world.run("d", at=datetime.fromisoformat(first), usd=0.2, task_tokens=4)
    found = await world.list(days)
    assert [row["run_id"] for row in found["rows"]] == [root] and found["by_model"] == [_model("model-x", 4, 0.2)]
    await _adds_up(world, found)


# -- days ---------------------------------------------------------------------------------------------------------

async def test_a_run_belongs_to_the_owners_day_across_the_clock_change(world, local_time):
    """New York puts its clocks back on 1 November 2026: that day has 25 hours, and midnight is 04:00 UTC before it and
    05:00 after."""
    local_time("America/New_York")
    world.now = datetime(2026, 11, 3, 17)
    for at in ("2026-10-28T03:59", "2026-10-28T04:00", "2026-11-01T03:59", "2026-11-01T04:00", "2026-11-02T04:59",
               "2026-11-02T05:00", "2026-11-03T04:59"):
        await world.run(at=datetime.fromisoformat(at))
    found = await world.list()
    assert (found["from"], found["today"]) == ("2026-10-28", "2026-11-03")
    assert {day["day"]: day["tasks"] for day in found["by_day"]} == {
        "2026-10-28": 1, "2026-10-29": 0, "2026-10-30": 0, "2026-10-31": 1, "2026-11-01": 2, "2026-11-02": 2, "2026-11-03": 0}
    assert [row["day"] for row in found["rows"]] == [
        "2026-11-02", "2026-11-02", "2026-11-01", "2026-11-01", "2026-10-31", "2026-10-28"]


async def test_a_run_just_before_a_midnight_that_does_not_exist_is_the_day_befores(world, local_time):
    """Havana puts its clocks forward at midnight, so 8 March starts at 01:00: `_utc` names a moment of 7 March."""
    local_time("America/Havana")
    world.now = datetime(2026, 3, 14, 17)
    await world.run(at=datetime(2026, 3, 8, 4, 30))                       # 23:30 on 7 March there
    found = await world.list()
    assert (found["from"], found["rows"], found["totals"]["tasks"]) == ("2026-03-08", [], 0)
    await _adds_up(world, found)


async def test_a_waiting_task_from_before_these_days_is_shown_and_its_money_stays_outside(world, monkeypatch):
    root = await world.run(at=datetime(2026, 12, 15, 23, 50), status="recording")
    await world.sub("sub-1", "c", 0, usd=0.5, started_by=root, at=datetime(2026, 12, 15, 23, 55))
    await world.sub("sub-2", "c", 0, usd=0.03, started_by=root, at=datetime(2026, 12, 22, 8))
    await world.call(0.005, run_id=root)
    _card(monkeypatch, {"conversation_id": "c", "frame": {"title": "Run it?"}})
    found = await world.list()
    assert [(one["run_id"], one["title"], one["day"]) for one in found["waiting"]] == [(root, "Compare laptops", None)]
    assert found["totals"]["not_in_tasks"] == {"usd": 0.035, "calls": 2, "unknown": 0}
    assert (found["totals"]["waiting"], found["totals"]["tasks"]) == (0, 0)
    await _adds_up(world, found)


async def test_a_card_of_a_sub_session_whose_task_is_from_before_these_days_is_still_shown(world, monkeypatch):
    before = datetime(2026, 12, 15, 23, 50)
    root = await world.run(at=before)
    await world.sub("sub-1", "c", 0, started_by=root, at=before, status="recording")
    _card(monkeypatch, {"conversation_id": "c", "frame": {"title": "Run it?", "sub_session": True, "dedupe": "sub:sub-1:k"}})
    found = await world.list()
    assert [(one["run_id"], one["sub_session_id"], one["ask"]) for one in found["waiting"]] == [(None, "sub-1", "Run it?")]


# -- how it stands ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("run,state,code,detail", [
    ({"status": "cancelled"}, "stopped", "user", None),
    ({"status": "failed", "error_kind": "X", "error_text": "Traceback"}, "failed", "error", None),
    ({"status": "failed", "error_kind": "X", "error_text": "HTTP 429 insufficient_quota"}, "failed", "provider", "payment"),
    ({"status": "failed", "error_kind": "model_error_after_text", "error_text": "cut"}, "failed", "broke_off", None),
    ({"status": "completed", "execution_budget": {"stop_reason": "tokens"}}, "stopped", "limit", "tokens"),
    ({"status": "cancelled", "execution_budget": {"stop_reason": "wall_seconds"}}, "stopped", "limit", "wall_seconds"),
    ({"status": "failed", "error_kind": "X", "execution_budget": {"stop_reason": "tool_calls"}}, "stopped", "limit", "tool_calls"),
])
async def test_why_a_run_ended_short_is_a_code(world, run, state, code, detail):
    await world.run(**run)
    row = (await world.list())["rows"][0]
    assert (row["state"], row["reason"]["code"], row["reason"]["detail"], row["crashed"]) == (state, code, detail, False)
    assert row["ended_at"] == "2026-12-22T08:01:00Z"


async def test_the_windows_own_sentence_about_a_provider_is_told_by_its_code_in_every_language(world):
    from server.services.provider_error_messages import MESSAGES
    for locale in MESSAGES:
        for category, sentence in MESSAGES[locale].items():
            assert progress_page._provider_problem(sentence.format(status=401)) == category, locale
    assert progress_page._provider_problem("The network is down") is None and progress_page._provider_problem(None) is None


async def test_a_crash_has_no_end_and_no_known_cost(world):
    """Its zero tokens would be a price of 0 for a model that has one."""
    assert prices.usd("gpt-5.6-terra", 0, 0, provider="openai") == 0
    await world.run(status="interrupted", usd=None, priced=None, model="gpt-5.6-terra", provider="openai", tokens_in=0,
                    tokens_out=0)
    row = (await world.list())["rows"][0]
    assert (row["state"], row["crashed"], row["reason"]["code"]) == ("stopped", True, "interrupted")
    assert [row[key] for key in ("ended_at", "duration_ms", "usd", "cost")] == [None, None, None, "unknown"]


async def test_a_task_whose_sub_session_was_cut_by_a_restart_is_cut_though_a_summary_followed(world):
    """The restart lost that sub-session's report: the summary is of the others, and its "done" is not the task's."""
    root = await world.run()
    await world.sub("sub-1", "c", 0, started_by=root, status="interrupted")
    assert (await world.list())["rows"][0]["crashed"] is True
    await world.sub("sub-2", "c", 2, started_by=root)
    await world.summary("c", 9)
    [row] = (await world.list())["rows"]
    assert (row["state"], row["crashed"], row["reason"]["code"], row["ended_at"]) == ("stopped", True, "interrupted", None)


def _task(name, phase, reason, *attempts) -> list:
    """A task as it was recorded before v0.1.68: no event says why."""
    return [CompanionTask(id=name, conversation_id="c", attempt_id=f"{name}-{len(attempts)}", budget={}, phase=phase, pause_reason=reason),
            *(TaskAttempt(id=f"{name}-{n}", task_id=name, number=n, spec_revision=1, status=status, run_ids=runs)
              for n, (status, runs) in enumerate(attempts, 1)),
            *(TaskEvent(task_id=name, sequence=n, attempt_id=f"{name}-{n}", **(
                {"kind": "cancel_requested", "payload": {"phase": status}} if status == "cancelled" else
                {"kind": "state_changed", "payload": {"phase": status}})) for n, (status, _) in enumerate(attempts, 1))]


#: Every way an attempt can be recorded, and what the page says of its last run by how that run ended. An attempt's status, the
#: phase of its last `state_changed` event and whether it has a `process_interrupted` one are what the steps leave, all through
#: task_repository (r) or task_restore (t): start r:234, finish r:386 (its two callers: task_service.py:1320, 1352), cancel r:404,
#: accept (up to v0.1.67; written by `_step` here), recover r:618, restore t:45. `boot` is the cancel a background job gets after a cut (background_jobs.py:818).
#: No step leaves `verifying` or a phase without its status: test_the_table_has_every_attempt_there_can_be.
#: `-`: that run can't have that attempt. A run's row is closed before its attempt is (host_run.py:91), and at the start all runs
#: are closed before any attempt (main.py:501); only a cancel is written first, and then the run is stopped (task_service.py:1050). A time limit cancels the run from
#: outside, so that one is `cancelled` with an attempt that says `budget`.
ATTEMPTS = """
status       | phase        | cut | steps                 | completed | at a limit | failed | cancelled | interrupted | recording
running      |              |     |                       | running   | running    | failed | user      | cut         | running
succeeded    | succeeded    |     | succeed               | done      | done       | failed | -         | -           | -
succeeded    | waiting_user |     | review accept         | done      | done       | failed | -         | -           | -
waiting_user | waiting_user |     | review                | done      | limit      | failed | -         | -           | -
waiting_user | waiting_user |     | ask                   | done      | limit      | failed | -         | -           | -
waiting_user | waiting_user |     | budget                | limit     | limit      | limit  | limit     | -           | -
waiting_user | waiting_user |     | stuck                 | blocked   | limit      | blocked | -         | -           | -
failed       | failed       |     | fail                  | failed    | failed     | failed | -         | -           | -
interrupted  |              | yes | recover               | cut       | cut        | failed | user      | cut         | -
cancelled    |              |     | cancel                | user      | user       | failed | user      | cut         | running
cancelled    | succeeded    |     | succeed restore cancel | done     | done       | failed | -         | -           | -
cancelled    | waiting_user |     | review cancel         | done      | limit      | failed | -         | -           | -
cancelled    | waiting_user |     | stuck cancel          | blocked   | limit      | blocked | -         | -           | -
cancelled    | failed       |     | fail cancel           | failed    | failed     | failed | -         | -           | -
cancelled    |              | yes | recover boot          | cut       | cut        | failed | user      | cut         | -
cancelled    |              | yes | recover cancel        | cut       | cut        | failed | user      | cut         | -
restored     |              |     | restore               | ended     | limit      | failed | user      | cut         | -
restored     | succeeded    |     | succeed restore       | done      | done       | failed | -         | -           | -
restored     | waiting_user |     | review accept restore | done      | done       | failed | -         | -           | -
restored     | waiting_user |     | stuck restore         | blocked   | limit      | blocked | -         | -           | -
restored     | failed       |     | fail restore          | failed    | failed     | failed | -         | -           | -
restored     |              | yes | recover restore       | cut       | cut        | failed | user      | cut         | -
"""
RUNS, *CASES = [[cell.strip() for cell in line.split("|")] for line in ATTEMPTS.strip().splitlines()]
SAYS = {"running": ("running", None), "done": ("done", None), "ended": ("ended", None), "user": ("stopped", "user"),
        "cut": ("stopped", "interrupted"), "limit": ("stopped", "limit"), "blocked": ("stopped", "blocked"), "failed": ("failed", "error")}
FINISH = {"succeed": ("succeeded", None), "review": ("waiting_user", "acceptance_review_required"), "ask": ("waiting_user", "task_input_required"),
          "budget": ("waiting_user", "task_budget_exhausted"), "stuck": ("waiting_user", "task_no_progress"), "fail": ("failed", "execution_failed")}


async def _step(world, name, step) -> None:
    if step == "recover":
        async with repository() as repo:
            if await repo.recover_interrupted() != 1:
                raise TaskError("nothing_to_recover")
        return
    if step == "restore":
        async with world.maker.kw["bind"].begin() as connection:
            await connection.run_sync(quarantine_sync)
        return
    async with repository() as repo:
        row = await repo.get(name)
        if step in FINISH:
            phase, reason = FINISH[step]
            await repo.finish(name, row.attempt_id, phase=phase, reason=reason, results=(CheckResult(
                check_id="openable", status="passed", evaluator="human", evidence=(evidence(),)),) if step == "succeed" else ())
        elif step in ("cancel", "boot"):
            await repo.cancel(name, reason="process_interrupted" if step == "boot" else "user_cancelled")
        elif step == "accept":                      # an accepted review, as recorded up to v0.1.67
            if row.pause_reason != "acceptance_review_required":
                raise TaskError("task_not_awaiting_acceptance")
            await repo._advance(row, "human_acceptance", changes={"phase": "succeeded", "pause_reason": None})
            (await repo.db.get(TaskAttempt, row.attempt_id)).status = "succeeded"
        elif step == "resume":
            await repo.start(name, row.version, explicit_resume=True)
        elif step == "park":
            await repo.park_goal(name, {})
        else:
            await repo.revise(name, row.version, _asks(name, revision=row.spec_revision + 1, instruction="Create another document"))


def _asks(name, **changes):
    return spec(name, acceptance=[{"id": "openable", "description": "It reads well", "evaluator": "human", "critical": True}], **changes)


async def _attempt(world, name, *steps, **run) -> int:
    """A task's first attempt with its run, after these steps of the real repository."""
    run_id = await world.run(name, **run)
    async with repository() as repo:
        made = await repo.create(_asks(name), name, privacy={"driver": {"kind": "background", "goal": True}})
        made = await repo.start(name, made["version"])
        await repo.link_run(name, made["state"]["run_id"], run_id)
    for step in steps:
        await _step(world, name, step)
    return run_id


async def _recorded(world, name) -> tuple[str, str, str]:
    """A task's first attempt, in the table's first three columns."""
    async with world.maker() as db:
        attempt = (await db.execute(select(TaskAttempt).where(TaskAttempt.task_id == name, TaskAttempt.number == 1))).scalar_one()
        events = (await db.execute(select(TaskEvent).where(TaskEvent.attempt_id == attempt.id).order_by(TaskEvent.sequence))).scalars().all()
    phases = [one.payload["phase"] for one in events if one.kind == "state_changed"]
    return attempt.status, phases[-1] if phases else "", "yes" if any(one.kind == "process_interrupted" for one in events) else ""


async def _told(world) -> dict[int, tuple[str, str | None]]:
    return {row["run_id"]: (row["state"], row["reason"] and row["reason"]["code"]) for row in (await world.list())["rows"]}


@pytest.mark.parametrize("status,phase,cut,steps,says", [
    pytest.param(*case[:4], case[4:], id=case[3] or "going") for case in CASES])
async def test_what_the_page_says_of_an_attempt_and_its_run(world, status, phase, cut, steps, says):
    runs = {"at a limit": {"execution_budget": {"stop_reason": "tool_calls"}}, "failed": {"status": "failed", "error_kind": "HostError"},
            "cancelled": {"status": "cancelled"}, "interrupted": {"status": "interrupted"}, "recording": {"status": "recording"}}
    run_id = await _attempt(world, "job", *steps.split())
    assert await _recorded(world, "job") == (status, phase, cut)
    async with world.maker() as db:
        task, usual = await db.get(CompanionTask, "job"), {"status": "completed", "error_kind": None, "execution_budget": None}
    for ended, say in zip(RUNS[4:], says, strict=True):
        async with world.maker() as db:
            await db.execute(update(Run).values({**usual, **runs.get(ended, {})}))
            await db.commit()
        if say != "-":
            assert await _told(world) == {run_id: SAYS[say]}, ended
        if ended == "completed" and steps in ("", *FINISH, "review accept", "recover", "recover boot", "cancel"):
            # Nothing was done since, so the task's row still tells of this attempt: the Running card reads that.
            assert _job_stuck(task) == {"cut": "interrupted", "user": "stopped", "limit": "blocked"}.get(
                say, say if say in ("failed", "blocked") else None)


async def test_the_table_has_every_attempt_there_can_be(world):
    """Every order of the steps, as far as anything new comes of it: what the first attempt is then is in the table. Every
    write goes to the task's current attempt, so a resume is the last step that can matter to the first."""
    steps = ("succeed", "review", "stuck", "fail", "recover", "boot", "cancel", "accept", "restore", "revise", "park", "resume")
    seen, found, going = set(), set(), [()]
    while going:
        done = going.pop(0)
        async with world.maker() as db:
            for table in (TaskEvent, TaskAttempt, TaskRevision, CompanionTask, Run):
                await db.execute(delete(table))
            await db.commit()
        try:
            await _attempt(world, "job", *done)
        except TaskError:                               # refused there, or nothing to recover
            continue
        async with repository() as repo:
            row = await repo.get("job")
        recorded = await _recorded(world, "job")
        found.add(recorded)
        if "resume" not in done and (left := (recorded, row.phase, row.pause_reason)) not in seen:
            seen.add(left)
            going += [(*done, step) for step in steps]
    assert found == {tuple(case[:3]) for case in CASES}


@pytest.mark.parametrize("broken,says", [("raises", "failed"), ("cut", "cut"), ("stopped", "user")])
async def test_a_turn_whose_check_broke_after_its_run_ended_is_not_done(world, monkeypatch, broken, says):
    """A whole turn: its run is written, then the finish-time check raises, Arslan ends in it, or the user stops it."""
    checking = asyncio.Event()

    async def check(*args, **kwargs):
        checking.set()
        if broken == "raises":
            raise RuntimeError("the check broke")
        if broken == "cut":
            raise Crash()
        await asyncio.sleep(60)

    async def turn(conversation, message, emit):
        async def body(sink):
            return "Done"
        return await host_run.execute(conversation, message, emit, body)
    monkeypatch.setattr(task_validation, "validate_output", check)
    world.now = datetime.utcnow()
    job = asyncio.ensure_future(run_turn(turn))
    await checking.wait()
    if broken == "stopped":
        assert set((await _told(world)).values()) == {SAYS["running"]}
        job.cancel()
    with pytest.raises({"raises": RuntimeError, "cut": Crash, "stopped": asyncio.CancelledError}[broken]):
        await job
    if broken == "cut":
        await task_service.recover_interrupted()
    async with world.maker() as db:
        assert (await db.execute(select(Run.status))).scalars().all() == ["completed"]
        task = (await db.execute(select(CompanionTask))).scalar_one()
    assert set((await _told(world)).values()) == {SAYS[says]}
    assert _job_stuck(task) == {"cut": "interrupted", "user": "stopped"}.get(says, says)


@pytest.mark.parametrize("driver", [{"kind": "background"}, None])
@pytest.mark.parametrize("broken,recorded,says", [
    ("clock", "wall_seconds", ("stopped", "limit", "wall_seconds")),
    ("count", "tool_calls", ("stopped", "limit", "tool_calls")),
    ("memory", None, ("stopped", "blocked", "task_memory_changed"))])
async def test_a_limit_that_ended_the_run_itself_is_told_as_one(world, driver, broken, recorded, says):
    """A whole turn: the clock cancels it from outside, whatever status its run is stored with; a count, or a memory changed under it, raises out of it."""
    async def turn(conversation, message, emit):
        async def body(sink):
            if broken == "clock":                       # its time is up now, however long the start took
                for clock in execution_budget._clocks.get():
                    clock.budget.started -= clock.budget.limits.wall_seconds
                    clock.timeout.reschedule(asyncio.get_running_loop().time())
                await asyncio.Event().wait()
            if broken == "count":
                current_budget().stop("tool_calls")
            raise TaskError("task_memory_changed")
        return await host_run.execute(conversation, message, emit, body)
    world.now = datetime.utcnow()
    await world.add(ArslanMessage(conversation_id="live", role="user", content="Create a verified result"))
    context = personal_context.TaskMemoryContext(task_id="live-task", run_id="initial", conversation_id="live")
    with pytest.raises((Exception, asyncio.CancelledError)), personal_context.bind(context):
        await task_service.run_turn(turn, "live", "Create a verified result", lambda event: None, _driver=driver)
    async with world.maker() as db:
        run = (await db.execute(select(Run))).scalar_one()
        assert run.status in ("cancelled", "failed") and (run.execution_budget or {}).get("stop_reason") == recorded
        if broken != "memory":                          # the run alone doesn't say it, so a chat turn's card reads "failed" there
            assert set((await progress.stuck(db, world.now)).why.values()) == {"blocked"}
    [row] = (await world.list())["rows"]
    assert (row["state"], row["reason"]["code"], row["reason"]["detail"]) == says


@pytest.mark.parametrize("status,limit,says", [("cancelled", "wall_seconds", "limit"), ("failed", "tool_calls", "limit"),
                                               ("cancelled", None, "user"), ("failed", None, "failed")])
async def test_where_the_attempt_no_longer_says_how_the_run_says_whether_a_limit_ended_it(world, status, limit, says):
    run_id = await _attempt(world, "job", "restore", status=status, execution_budget=limit and {"stop_reason": limit},
                            error_kind="HostError" if status == "failed" else None)
    assert await _told(world) == {run_id: SAYS[says]}


@pytest.mark.parametrize("later", ["cancel", "resume", "restore", "revise cancel"])
async def test_an_attempt_a_backup_caught_at_work_is_ended_whatever_the_user_does_after(world, later):
    run_id = await _attempt(world, "job", "restore")
    for step in later.split():
        await _step(world, "job", step)
        assert await _told(world) == {run_id: SAYS["ended"]}


@pytest.mark.parametrize("later", ["resume", "revise", "revise park", "cancel", "restore"])
@pytest.mark.parametrize("ended", ["review", "ask", "budget", "stuck"])
async def test_how_an_attempt_ended_is_never_changed_by_what_was_done_later(world, ended, later):
    run_id = await _attempt(world, "job", ended)
    before = await _told(world)
    assert before == {run_id: SAYS[next(case[4] for case in CASES if case[3] == ended)]}
    for step in later.split():
        await _step(world, "job", step)
    assert await _told(world) == before


@pytest.mark.parametrize("ended,later,says", [("review", "accept", "done"), *((ended, later, "ended") for ended in (
    "review", "stuck") for later in ("resume", "revise", "revise park", "cancel", "restore"))])
async def test_an_attempt_recorded_without_its_reason_is_ended_once_something_was_done_since(world, ended, later, says):
    """From before v0.1.68: the task's row had the reason, and the next step wrote over it. Neither done nor stopped is known,
    unless the user accepted it."""
    run_id = await _attempt(world, "job", ended)
    async with world.maker() as db:
        for one in (await db.execute(select(TaskEvent).where(TaskEvent.kind == "state_changed"))).scalars():
            one.payload = {key: value for key, value in one.payload.items() if key != "reason"}
        await db.commit()
    assert await _told(world) == {run_id: SAYS["done" if ended == "review" else "blocked"]}
    for step in later.split():
        await _step(world, "job", step)
    found = await world.list()
    assert await _told(world) == {run_id: SAYS[says]} and found["totals"][says] == 1
    await _adds_up(world, found)


@pytest.mark.parametrize("steps,sub,says", [
    ("stuck", None, "blocked"), ("restore", None, "ended"), ("restore", "recover", "cut"), ("review", "recover", "cut"), ("fail", "recover", "failed")])
@pytest.mark.parametrize("summed", [False, True])
async def test_a_task_that_ended_without_a_word_still_says_what_its_other_parts_do(world, steps, sub, says, summed):
    """A sub-session cut in the check after its run gave no report either. A summary that got done says nothing of the task's own end."""
    root = await _attempt(world, "job", steps)
    child = await world.sub("sub-1", "job", 0, started_by=root)
    await world.sub("sub-2", "job", 1, started_by=root)
    if sub:
        async with repository() as repo:
            made = await repo.create(_asks("child"), "sub-1")
            made = await repo.start("child", made["version"])
            await repo.link_run("child", made["state"]["run_id"], child)
        await _step(world, "child", sub)
    if summed:
        await world.summary("job", 9)
    assert await _told(world) == {root: SAYS[says]}


async def test_a_summary_that_failed_is_the_word_of_a_task_that_has_none(world):
    root = await _attempt(world, "job", "restore")
    await world.sub("sub-1", "job", 0, started_by=root)
    await world.summary("job", 9, status="failed", error_kind="X")
    assert await _told(world) == {root: SAYS["failed"]}


async def test_a_job_that_stopped_short_says_its_own_reason_and_an_earlier_attempt_none(world):
    runs = [await world.run(start=n) for n in range(9)]
    await world.add(*_task("job-1", "waiting_user", "tool_result_uncertain", ("waiting_user", runs[:1]), ("waiting_user", [runs[2], runs[1]])),
                    *_task("job-2", "waiting_user", "task_budget_exhausted", ("waiting_user", [runs[3]])),
                    *_task("job-3", "waiting_user", "task_input_required", ("waiting_user", [runs[4]])),
                    *_task("job-4", "succeeded", None, ("waiting_user", [runs[5]]), ("succeeded", [runs[6]])),
                    *_task("job-5", "waiting_user", "task_no_progress", ("waiting_user", [])),
                    *_task("job-6", "waiting_user", "task_no_progress", ("cancelled", [runs[8]]), ("waiting_user", [])))
    rows = {row["run_id"]: (row["state"], row["reason"] and (row["reason"]["code"], row["reason"]["detail"]))
            for row in (await world.list())["rows"]}
    assert [rows[run] for run in runs] == [
        ("ended", None), ("done", None), ("stopped", ("blocked", "tool_result_uncertain")),
        ("stopped", ("limit", None)), ("done", None), ("ended", None), ("done", None), ("done", None),
        ("stopped", ("user", None))]                    # its run had ended, and it was stopped in the check that follows


async def test_a_title_or_a_reason_that_holds_a_secret_is_not_given(world, monkeypatch):
    key = "sk-ant-" + "api03-" + "A1b2C3d4E5f6G7h8J9k0" * 3
    root = await world.run(user_message=f"use {key}", status="failed", error_kind="X", error_text=f"401 for {key}")
    waits = await world.run("d", 5, status="recording", user_message=f"use {key}")
    await world.add(ArslanMessage(conversation_id="e", role="user", content=f"use {key}"))
    _card(monkeypatch, {"conversation_id": "d", "frame": {"title": "Run it?"}}, {"conversation_id": "e", "frame": {"title": "Run it?"}})
    found = await world.list()
    assert "sk-ant" not in json.dumps(found) and [one["run_id"] for one in found["waiting"]] == [waits, None]
    row = found["rows"][0]
    assert (row["run_id"], row["title"], row["reason"]) == (root, None, {"code": "error", "detail": None, "text": None})


async def test_the_next_start_is_never_the_end_of_a_task_that_failed(world):
    root = await world.run(status="failed", error_kind="X", error_text="boom")
    await world.sub("sub-1", "c", 0, minutes=300, started_by=root, status="interrupted")
    row = (await world.list())["rows"][0]
    assert (row["state"], row["ended_at"]) == ("failed", "2026-12-22T08:01:00Z")


async def test_a_running_sub_session_keeps_its_task_running(world):
    root = await world.run(minutes=1)
    await world.sub("sub-1", "c", 0, started_by=root, status="recording")
    found = await world.list()
    row = found["rows"][0]
    assert (row["state"], row["ended_at"], row["duration_ms"], row["usd"], row["cost"], row["usd_known"]) == (
        "running", None, None, None, "running", 0.1)
    assert found["totals"]["cost_unknown"] == 0 and found["totals"]["running"] == 1
    await _adds_up(world, found)


async def test_a_task_whose_sub_session_waits_for_a_card_waits_exactly_once(world, monkeypatch):
    root = await world.run(minutes=1)
    sub = await world.sub("sub-1", "c", 0, started_by=root, status="recording")
    other = await world.run("d", 5, status="recording")
    frame = {"sub_session": True, "background": True, "title": "Delete 14 files?", "perm_kind": "destructive"}
    _card(monkeypatch, {"conversation_id": "c", "frame": {**frame, "dedupe": "sub:sub-1:k1"}},
          {"conversation_id": "c", "frame": {**frame, "dedupe": "sub:sub-1:k2"}})
    found = await world.list()
    assert [(one["run_id"], one["sub_session_id"], one["title"], one["ask"], one["ask_kind"], one["more"], one["day"])
            for one in found["waiting"]] == [(root, "sub-1", "Compare laptops", "Delete 14 files?", "destructive", 1, "2026-12-22")]
    assert (found["waiting"][0]["since"], found["waiting"][0]["expires_at"]) == ("2025-12-22T08:00:00Z", "2025-12-22T09:00:00Z")
    assert [row["run_id"] for row in found["rows"]] == [other] and sub not in {row["run_id"] for row in found["rows"]}
    assert (found["totals"]["waiting"], found["totals"]["running"], found["totals"]["tasks"]) == (1, 1, 2)
    await _adds_up(world, found)


async def test_a_card_goes_to_the_turn_or_to_the_job_that_asks_and_to_neither_when_two_jobs_could(world, monkeypatch):
    turn = await world.run(status="recording")
    job = await world.run(start=1, status="recording")
    jobs = [job]
    monkeypatch.setattr(background_jobs, "active", lambda: [type("Job", (), {"run_id": run_id}) for run_id in jobs])
    await world.add(ArslanMessage(conversation_id="c", role="user", content="Plan my week"))
    for background, run_id in ((False, turn), (True, job)):
        _card(monkeypatch, {"conversation_id": "c", "frame": {"title": "Run it?", "background": background}})
        found = await world.list()
        assert [one["run_id"] for one in found["waiting"]] == [run_id]
    assert [(row["run_id"], row["origin"]) for row in found["rows"]] == [(turn, "chat")]
    jobs.append(await world.run(start=2, status="recording"))
    found = await world.list()
    assert [(one["run_id"], one["title"], one["day"]) for one in found["waiting"]] == [(None, "Plan my week", None)]
    assert found["totals"]["waiting"] == 0 and found["totals"]["running"] == 3


async def test_a_sub_sessions_card_that_does_not_say_whose_it_is_is_named_for_no_run(world, monkeypatch):
    """`SubSessionAsker` passes an ask without a key on as it came."""
    root = await world.run(status="recording")
    _card(monkeypatch, *({"conversation_id": "c", "frame": {"title": "Run a command?", "sub_session": True, **key}}
                         for key in ({}, {"dedupe": None}, {"dedupe": ""})))
    found = await world.list()
    assert [(card["run_id"], card["sub_session_id"]) for card in found["waiting"]] == [(None, None)] * 3
    assert [(row["run_id"], row["state"]) for row in found["rows"]] == [(root, "running")]


async def test_where_a_run_came_from(world):
    scheduled = await world.run()
    old_scheduled = await world.run("d", 1, kind="scheduled")
    await world.add(ScheduledTask(id=1, name="n", prompt="p", schedule_kind="cron", cron="0 9 * * *"), ScheduledTaskRun(task_id=1, run_id=scheduled))
    assert {row["run_id"]: row["origin"] for row in (await world.list())["rows"]} == {
        scheduled: "scheduled", old_scheduled: "scheduled"}


# -- the route ----------------------------------------------------------------------------------------------------

async def test_the_route_needs_the_token_and_offers_seven_or_thirty_days(client, monkeypatch):
    from server import auth
    with monkeypatch.context() as patch:
        patch.setattr(auth, "active_token", lambda: "synthetic-token")
        for path in ("runs", "runs/1"):
            for headers in ({}, {"Authorization": "Bearer wrong"}):
                assert (await client.get(f"/api/v1/progress/{path}", headers=headers)).status_code == 401
        right = {"Authorization": "Bearer synthetic-token"}
        assert (await client.get("/api/v1/progress/runs", headers=right)).status_code == 200
    assert (await client.get("/api/v1/progress/runs?days=8")).status_code == 422
    assert ((await client.get("/api/v1/progress/runs")).json()["days"],
            (await client.get("/api/v1/progress/runs?days=30")).json()["days"]) == (7, 30)


async def test_the_queries_do_not_grow_with_the_runs(world):
    count = [0]
    engine = world.maker.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", lambda *_: count.__setitem__(0, count[0] + 1))

    async def fill(n: int, start: int) -> int:
        for i in range(n):
            root = await world.run(f"c{start + i}", i)
            await world.sub(f"sub-{start + i}", f"c{start + i}", i, started_by=root)
            await world.summary(f"c{start + i}", i + 2)
        count[0] = 0
        assert len((await world.list())["rows"]) == start + n
        return count[0]
    assert await fill(2, 0) == await fill(20, 2) <= 12


async def test_a_cut_list_says_how_many_there_are_and_still_counts_them_all(world, monkeypatch):
    monkeypatch.setattr(progress_page, "ROWS_MAX", 2)
    runs = [await world.run(start=n) for n in range(4)]
    found = await world.list()
    assert [row["run_id"] for row in found["rows"]] == [runs[3], runs[2]]
    assert (found["rows_total"], found["totals"]["tasks"], found["totals"]["usd"]) == (4, 4, 0.4)
