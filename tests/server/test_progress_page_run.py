# ruff: noqa: F811 (`world` is the list tests' fixture, taken by name)
"""One task on the progress page (`progress_page.detail`, GET /progress/runs/{id}): its time, its files, its undo, what
ran outside the sandbox and its moments, from what the run stored, with nothing shown that is hidden where it is shown
today (a secret in a command, a deleted memory, an erased detail)."""
import json
import os
import subprocess
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, select, update

from server import config
from server.db.companion_models import ConversationContext, MemoryEntry, MemoryRevision, MemorySource
from server.db.models import ApprovalEvent, Run, RunStep, TrashedItem
from server.services import artifact_store, checkpoints, progress_page, run_process, run_redact
from server.services.run_process import utc
from tests.server.test_progress_page import World, _card, local_time, world  # noqa: F401  (fixtures)

EIGHT = datetime(2026, 12, 22, 8)
SECRET = "curl -H 'Authorization: Bearer " + "sk-ant-" + "api03-" + "A1b2C3d4E5f6G7h8J9k0" * 3 + "' https://x.example"


def _at(seconds: float) -> datetime:
    return EIGHT + timedelta(seconds=seconds)


async def _get(world: World, run_id: int) -> dict:
    async with world.maker() as db:
        found = await progress_page.detail(db, run_id)
    json.dumps(found)
    return found


async def _step(world, run_id, at, tool="run_command", *, ok=True, args=None, took=1, ran_in=None, result=None, call=1,
                ref=None, **detail):
    await world.add(RunStep(
        run_id=run_id, seq=int(at * 10), kind="tool_call", started_at=_at(at), ended_at=_at(at + took),
        ref={"tool": tool, "ok": ok, **({"ran_in": ran_in} if ran_in else {}), **(ref or {})},
        detail={"args_full": json.dumps(args or {}), "result_raw": json.dumps(result or {"ok": ok}), "error": None,
                "call": call, **detail}))


async def _asked(world, run_id, at, *, kind="outside", detail="brew install jq", by="user", decision="allow", wait_ms=5000,
                 conversation="c", target="*", scope="once"):
    await world.add(ApprovalEvent(created_at=_at(at), conversation_id=conversation, run_id=f"run:{run_id}", kind=kind,
                                  target=target, detail=detail, mode="ask", decided_by=by, decision=decision, scope=scope,
                                  wait_ms=wait_ms))


def _of(found, kind) -> list[dict]:
    return [moment for moment in found["moments"] if moment["kind"] == kind]


async def test_the_same_row_as_the_list_whatever_is_folded_in(world, monkeypatch):
    """The detail counts a task as the list does: the summary, a sub-session's own, the helper calls, a waiting card."""
    root = await world.run(minutes=2)
    first = await world.sub("sub-1", "c", 1, minutes=5, started_by=root)
    await world.sub("sub-2", "sub-1", 2)
    summary = await world.summary("c", 8)
    await world.call(run_id=summary)
    await world.call(None, run_id=first)
    plain = await world.run("d", 20)
    waits = await world.run("e", 21, status="recording")
    _card(monkeypatch, {"conversation_id": "e", "frame": {"title": "Run it?"}})
    listed = {row["run_id"]: row for row in (await world.list())["rows"]}
    for run_id in (root, plain):
        found = await _get(world, run_id)
        assert {key: found[key] for key in listed[run_id]} == listed[run_id]
    found = await _get(world, root)
    assert found["usd"] is None and found["usd_known"] == 0.141
    assert found["usd_helpers"] == {"usd": 0.001, "calls": 2, "unknown": 1}
    assert [(use["run_id"], use["sub_session_id"], use["usd"]) for use in found["usage"]] == [
        (root, None, 0.1), (first, "sub-1", 0.01), (first + 1, "sub-2", 0.01), (summary, None, 0.02)]
    assert [(m["kind"], m.get("run_id"), m.get("cost")) for m in found["moments"]] == [
        ("start", None, None), ("sub_session", first, "unknown"), ("sub_session", first + 1, "known"),
        ("summary", summary, "known"), ("end", None, None)]
    found = await _get(world, waits)
    assert (found["state"], found["time"], found["steps"]) == (
        "waiting", None, {"recorded": False, "total": None, "failed": None})
    assert found["changed"]["outside"] == {"count": None, "items": [], "sandbox_off": None}


async def test_list_and_detail_hold_the_same_runs_when_a_sub_session_is_deleted(world):
    """The summary covers both turns' work, one of whose sub-sessions is gone: it stays a row of its own on both."""
    one = await world.run(minutes=1)
    await world.sub("sub-1", "c", 0, minutes=4, started_by=one)
    two = await world.run(start=2, minutes=1)
    await world.sub("sub-2", "c", 2, minutes=2, started_by=two)
    summary = await world.summary("c", 5)
    async with world.maker() as db:
        gone = await db.get(ConversationContext, "sub-1")
        gone.kind, gone.parent_id = "deleted", None
        await db.commit()
    rows, held = (await world.list())["rows"], []
    assert [row["run_id"] for row in rows] == [summary, two, one]
    for row in rows:
        found = await _get(world, row["run_id"])
        assert {key: found[key] for key in row} == row
        held += [use["run_id"] for use in found["usage"]]
    assert sorted(held) == [one, one + 1, two, two + 1, summary]


async def test_the_bar_says_what_waited_and_what_failed(world):
    root = await world.run(minutes=2)
    sub = await world.sub("sub-1", "c", 0, started_by=root)
    await _asked(world, root, 30, wait_ms=10_000)                          # 20 to 30
    await _asked(world, sub, 40, wait_ms=15_000, conversation="sub-1")     # 25 to 40: at once with the other
    await _step(world, sub, 40)
    await _asked(world, root, 50, by="mode", wait_ms=None)                 # no card was shown
    await _step(world, root, 60, "web_extract", ok=False, result={"error": "the page did not answer"})
    found = await _get(world, root)
    assert found["time"] == {"total_ms": 120_000, "working_ms": 100_000, "waiting_ms": 20_000,
                             "waits": [{"from_ms": 20_000, "to_ms": 40_000}], "failures": [{"at_ms": 60_000}]}
    assert [(card["at"], card["answered_at"], card["sub_session_id"], card["about"]) for card in _of(found, "card")] == [
        (utc(_at(20)), utc(_at(30)), None, "brew install jq"), (utc(_at(25)), utc(_at(40)), "sub-1", "brew install jq")]


async def test_the_bar_still_says_what_waited_when_the_ledgers_rows_are_gone(world):
    """Deleted with their conversation, or past the ledger's ninety days: the steps have what their cards waited, from the
    step's start. A part with rows goes by them."""
    root = await world.run(minutes=2)
    sub = await world.sub("sub-1", "c", 0, started_by=root)
    await _step(world, root, 20, card_wait_ms=10_000)
    await _step(world, sub, 25, card_wait_ms=15_000)                       # 25 to 40: at once with the other
    await _step(world, root, 50)
    await _step(world, root, 110, card_wait_ms=30_000)                     # cut at the end
    assert (await _get(world, root))["time"] == {
        "total_ms": 120_000, "working_ms": 90_000, "waiting_ms": 30_000,
        "waits": [{"from_ms": 20_000, "to_ms": 40_000}, {"from_ms": 110_000, "to_ms": 120_000}], "failures": []}
    await _asked(world, root, 32, wait_ms=9_000)                           # 23 to 32
    assert (await _get(world, root))["time"]["waits"] == [{"from_ms": 23_000, "to_ms": 40_000}]


async def test_failures_in_a_row_are_one_moment_and_a_refused_card_is_not_one(world):
    root = await world.run()
    for at in (1, 3):
        await _step(world, root, at, "web_extract", ok=False, result={"error": f"no answer {at}"})
    await _step(world, root, 4, "background_status")                       # no step anywhere it is counted or listed
    await _step(world, root, 5, "web_search")
    await _step(world, root, 6, ok=False, result={"error": "exit code 1"})
    await _step(world, root, 7, ok=False, result={"error": "stopped"}, sandbox_denied=True)
    await _step(world, root, 9, ok=False, result={"error": "user declined this command"}, not_started=True)
    found = await _get(world, root)
    assert [(m["at"], m["tool"], m["why"], m["count"], m["text"], m["next"]) for m in _of(found, "failure")] == [
        (utc(_at(1)), "web_extract", "error", 2, "no answer 3", {"tool": "web_search", "ok": True}),
        (utc(_at(6)), "run_command", "error", 1, "exit code 1", {"tool": "run_command", "ok": False}),
        (utc(_at(7)), "run_command", "sandbox", 1, "stopped", {"tool": "run_command", "ok": False})]
    assert found["steps"] == {"recorded": True, "total": 6, "failed": 5}


async def test_a_crashed_run_shows_what_is_known_and_no_more(world):
    root = await world.run(status="interrupted", usd=None, priced=None, model=None)
    found = await _get(world, root)
    assert (found["crashed"], found["time"], found["steps"]["recorded"], _of(found, "end")) == (True, None, False, [])
    assert (found["changed"]["complete"], found["changed"]["created"]["count"], found["changed"]["outside"]["count"]) == (
        False, None, None)
    assert found["undo"][0]["state"] == "interrupted"


async def test_unknown_runs_and_runs_that_are_not_the_users_are_not_found(client):
    async with client.db_maker() as db:
        db.add(Run(id=5, conversation_id="r", user_message="x", kind="replay", status="completed", started_at=EIGHT))
        await db.commit()
    for run_id in (5, 6):
        answer = await client.get(f"/api/v1/progress/runs/{run_id}")
        assert (answer.status_code, answer.json()["detail"]) == (404, {"code": "run_not_found"})


# -- outside the sandbox ------------------------------------------------------------------------------------------

async def _outside(world, run_id) -> tuple:
    out = (await _get(world, run_id))["changed"]["outside"]
    return out["count"], out["sandbox_off"], [
        (item["how"], item["command"], item["permission"] and item["permission"]["by"]) for item in out["items"]]


async def test_a_command_with_the_sandbox_off_counts_though_the_ledger_has_nothing(world):
    root = await world.run()
    await _step(world, root, 1, args={"command": "echo 1"}, ran_in="sandbox")          # the switch went off after this
    await _step(world, root, 3, args={"command": "echo 2"}, ran_in="sandbox_off")
    await _step(world, root, 5, "run_python", args={"code": "print(1)"}, ran_in="sandbox_off")
    assert await _outside(world, root) == (2, True, [("sandbox_off", "echo 2", None), ("sandbox_off", "print(1)", None)])


async def _recorded(world, monkeypatch, *calls, cut=False) -> int:
    """A real recording of these calls (tool, args, where it ran); `cut`: stopped inside the last one."""
    from arslan.llm import usage_sink
    from server.db import session as db_session
    from server.orchestrator import run_trace
    from server.services.card_purpose import args_summary
    from server.services.run_recorder import RunRecorder
    monkeypatch.setattr(db_session, "AsyncSessionLocal", world.maker)
    recorder = await RunRecorder.start(conversation_id="c", spawn_name="Arslan", user_message="x", kind="host")
    emit = recorder.tee(lambda event: None)
    with usage_sink.collecting(), run_trace.collecting():
        for n, (tool, args, where) in enumerate(calls, 1):
            with run_trace.handling_call():
                emit({"type": "tool_call", "tool": tool, "args_summary": args_summary(args)})
                if where:
                    run_trace.note_ran(where)
                if cut and n == len(calls):
                    break
                emit({"type": "tool_result", "tool": tool, "ok": bool(where), "summary": ""})
                run_trace.record(tool=tool, args=args, result={"ok": bool(where)}, ok=bool(where), error=None, ms=1)
        await recorder.finalize(summary_message_id=None, full_output="done", **({"status_override": "cancelled"} if cut else {}))
    return recorder.run_id


async def test_the_mark_a_real_recording_leaves_is_the_one_read(world, monkeypatch):
    run_id = await _recorded(world, monkeypatch, ("run_command", {"command": "ls"}, "sandbox"),
                             ("run_command", {"command": "whoami"}, "sandbox_off"), ("run_command", {"command": "rm x"}, None))
    assert await _outside(world, run_id) == (1, True, [("sandbox_off", "whoami", None)])


async def test_an_allowed_command_counts_only_when_it_ran_with_its_own_permission(world):
    root = await world.run()
    await _asked(world, root, 0.5, detail="brew install jq")
    await _step(world, root, 1, args={"command": "brew install jq"}, ok=False, not_started=True)
    await _asked(world, root, 3.5, by="grant", scope="conversation", detail="brew list")
    await _step(world, root, 3, args={"command": "brew list"}, ran_in="allowed")
    await _asked(world, root, 5.5, by="grant", scope="conversation", detail="brew list")
    await _step(world, root, 5, args={"command": "brew list"}, ran_in="allowed")
    await _asked(world, root, 7, by="mode", scope=None, detail="docker ps", wait_ms=None)   # Full access
    await _step(world, root, 7.5, args={"command": "docker ps"}, ran_in="allowed")
    await _step(world, root, 9, args={"command": "ls"}, ran_in="allowed")                   # no row: nothing is lent to it
    assert await _outside(world, root) == (4, False, [("allowed", "brew list", "grant"), ("allowed", "brew list", "grant"),
                                                      ("allowed", "docker ps", "mode"), ("allowed", "ls", None)])


@pytest.mark.parametrize("steps,count,off", [
    ([], 0, False),                                                        # no command at all: truly none, old or new
    ([{"tool": "web_search"}], 0, False),
    ([{}], None, None),                                                    # a command from before the mark
    ([{"ref": {"refused": "forbidden"}, "ok": False}], 0, False),          # refused before it ran, old or new
    ([{"ran_in": "sandbox_off"}, {}], None, True),
])
async def test_a_run_from_before_the_mark_is_not_called_none(world, steps, count, off):
    root = await world.run()
    for n, step in enumerate(steps):
        await _step(world, root, n * 2 + 1, args={"command": "ls"}, **step)
    assert (await _outside(world, root))[:2] == (count, off)


async def test_a_sub_sessions_commands_are_the_tasks(world):
    root = await world.run()
    sub = await world.sub("sub-1", "c", 0, started_by=root)
    await _step(world, sub, 2, args={"command": "ls"}, ran_in="sandbox_off")
    assert (await _outside(world, root))[0] == 1


async def test_erased_details_take_the_text_of_commands_and_cards_and_leave_the_count(world):
    root = await world.run()
    await _asked(world, root, 0.5)
    await _step(world, root, 1, args={"command": "brew install jq"}, ran_in="allowed", args_summary='{"command": "brew install jq"}')
    before = await _get(world, root)
    assert before["changed"]["outside"]["items"][0]["command"] == "brew install jq"
    await run_redact.redact_run(root)
    found = await _get(world, root)
    assert "brew install" not in json.dumps(found)
    item = found["changed"]["outside"]["items"][0]
    assert (found["changed"]["outside"]["count"], item["command"], item["hidden"], item["cut"]) == (1, None, "erased", False)
    assert (_of(found, "card")[0]["about"], _of(found, "card")[0]["hidden"]) == (None, "erased")


@pytest.mark.parametrize("tool,args,where", [
    ("run_command", {"command": "deploy --customer 'Invented name'"}, "allowed"), ("mac_app_action", {"text": "Invented name"}, None)])
async def test_a_step_that_was_cut_is_shown_until_the_run_is_erased(world, monkeypatch, tool, args, where):
    """Its only record is the call's summary: that is what an erase takes away, and only an erase."""
    from server.services import run_process
    run_id = await _recorded(world, monkeypatch, (tool, args, where), cut=True)
    now = datetime.utcnow()
    await world.add(ApprovalEvent(created_at=now, conversation_id="c", run_id=f"run:{run_id}", kind="outside", target="*",
                                  detail="Invented name", mode="ask", decided_by="user", decision="allow", scope="once", wait_ms=5))
    async with world.maker() as db:
        step = (await db.execute(select(RunStep).where(RunStep.run_id == run_id))).scalars().one()
        assert step.detail["args_full"] == step.detail["args_summary"] == json.dumps(args)
        assert run_process.entries([step], raw=True)[0]["raw"]["args"] == json.dumps(args)
    found = await _get(world, run_id)
    assert (_of(found, "card")[0]["about"], _of(found, "card")[0]["hidden"]) == ("Invented name", None)
    assert [item["command"] for item in found["changed"]["outside"]["items"]] == ([args["command"]] if where else [])
    await run_redact.redact_run(run_id)
    found = await _get(world, run_id)
    assert "Invented" not in json.dumps(found)
    # Its details have no result in either case, so an erase that leaves the step's summary there can't be told from none.
    assert {one["hidden"] for one in (*_of(found, "card"), *found["changed"]["outside"]["items"])} <= {"erased", "not_available"}


async def test_an_old_cut_step_does_not_say_that_something_was_erased(world):
    """Before v0.1.68 a step cut before its result kept its summary alone, as a run whose details went by the retention."""
    cut, erased = await world.run(), await world.run("d")
    await _step(world, cut, 1, ran_in="allowed", args_summary='{"command": "brew install jq"}')
    await _step(world, erased, 1, ran_in="allowed", args_summary='{"command": "brew install jq"}')
    await _asked(world, cut, 0.5)
    await _asked(world, erased, 0.5, conversation="d")
    async with world.maker() as db:
        for step in (await db.execute(select(RunStep))).scalars():
            gone = ("args_full", "result_raw", *(["error"] if step.run_id == cut else []))
            step.detail = {key: value for key, value in step.detail.items() if key not in gone}
        await db.commit()
    for run_id, hidden in ((cut, "not_available"), (erased, "erased")):
        found = await _get(world, run_id)
        assert [(one.get("about") or one.get("command"), one["hidden"]) for one in (
            *_of(found, "card"), *found["changed"]["outside"]["items"])] == [(None, hidden)] * 2
        assert found["changed"]["outside"]["count"] == 1


@pytest.mark.parametrize("detail,about,hidden", [
    ("x" * 487 + " --key sk-ant", "x" * 487 + " --key", None), ("y" * 499, "y" * 499, None), ("z" * 500, None, "not_available"),
    (" " + "x" * 486 + " --key sk-ant", "x" * 486 + " --key", None), ("\n" + "x" * 486 + " --key sk-ant", "x" * 486 + " --key", None)],
    ids=["words", "whole", "one word", "a space first", "a line break first"])
async def test_the_last_word_of_a_text_the_ledger_cut_is_not_given(world, detail, about, hidden):
    """It can be the first part of a key, which no longer looks like one."""
    root = await world.run()
    await _asked(world, root, 0.5, detail=detail)
    await _step(world, root, 1)
    [card] = _of(await _get(world, root), "card")
    assert (card["about"], card["hidden"]) == (about, hidden)


async def test_a_card_about_a_file_says_which_file_and_not_what_was_to_be_written(world):
    """Its ledger row keeps what the card showed: the text of a credential file, for one."""
    root = await world.run()
    await _asked(world, root, 0.5, kind="run_later", target="/w/.npmrc", detail="/w/.npmrc\nWrites:\nmode=made-up")
    await _step(world, root, 1)
    assert [(one["about"], one["hidden"]) for one in _of(await _get(world, root), "card")] == [("/w/.npmrc", None)]


async def test_a_card_of_the_same_number_in_another_conversation_is_not_this_runs(world):
    root = await world.run()
    await _asked(world, root, 0.5, conversation="other", detail="theirs")
    await _asked(world, root, 0.6, detail="mine")
    await _step(world, root, 1)
    assert [one["about"] for one in _of(await _get(world, root), "card")] == ["mine"]


async def test_no_card_names_its_run_and_not_its_conversation(client):
    """Why the page may ask by both: a card's row takes the two from one context. A server's tool called outside any task
    (mcp/executor.py) has neither, and its row is no run's."""
    from server.services import permissions, personal_context
    from server.services.personal_context import TaskMemoryContext
    bare = permissions._filled(permissions.Context(None))
    assert (bare.conversation_id, bare.run_id) == (None, None)
    with personal_context.bind(TaskMemoryContext(task_id="t", run_id="run:7", conversation_id="c")) as current:
        full = permissions._filled(permissions.Context(current.conversation_id))
    assert (full.conversation_id, full.run_id) == ("c", "run:7")


async def test_a_failures_text_that_is_not_given_always_says_why(world):
    root = await world.run()
    key = "sk-ant-api03-" + "a1B2c3D4" * 5
    for at, (tool, error) in enumerate((("web_fetch", "Not found"), ("write_file", f"bad key {key}"), ("edit_file", None)), 1):
        await _step(world, root, at, tool, ok=False, result={"ok": False, **({"error": error} if error else {})}, error=error)

    async def told():
        return [(one["why"], one["text"], one["hidden"]) for one in _of(await _get(world, root), "failure")]
    assert await told() == [("error", "Not found", None), ("error", None, "secret"), ("error", None, "not_available")]
    await run_redact.redact_run(root)
    assert await told() == [("error", None, "erased")] * 3


@pytest.mark.parametrize("result", [
    {"error": "x" * 285 + " --key sk-ant-api03-a1B2c3D4"}, {"error": "exit code 1", "stderr": "x" * 185 + " --key sk-ant-api03-a1B2c3D4"}])
async def test_the_last_word_of_a_failures_text_that_was_cut_is_not_given(world, result):
    root = await world.run()
    await _step(world, root, 1, ok=False, result={"ok": False, **result})
    [one] = _of(await _get(world, root), "failure")
    assert one["text"].endswith("x --key") and one["hidden"] is None


@pytest.mark.skipif(not hasattr(run_process, "outcome"), reason="`blocked` comes with fix/erase-means-erased")
async def test_a_step_an_erase_left_with_its_kind_alone_is_read_as_that_kind(world):
    """The user's no and a card nobody answered stay their card's moments when the error text is gone (`blocked`)."""
    root = await world.run()
    for at, kept in enumerate(({"blocked": "declined"}, {"blocked": "unanswered"}, {"blocked": "refused"}, {})):
        await _step(world, root, at + 1, "write_file", ok=False)
        async with world.maker() as db:
            step = (await db.execute(select(RunStep).order_by(RunStep.id.desc()))).scalars().first()
            step.detail = kept
            await db.commit()
    assert [one["why"] for one in _of(await _get(world, root), "failure")] == ["refused", "error"]


@pytest.mark.parametrize("erase", ["one", "all", "sweep"])
async def test_a_crashed_runs_card_never_gives_its_text_so_an_erase_leaves_none(world, client, erase):
    """It has no step, and an erase leaves no trace on such a run: before one and after it, it reads the same."""
    from server.services import run_reaper
    root = await world.run(at=datetime.utcnow() - timedelta(days=40), status="recording")
    await _asked(world, root, 1, detail="deploy --customer 'Invented name'")
    going = _of(await _get(world, root), "card")[0]
    assert (going["about"], going["hidden"]) == ("deploy --customer 'Invented name'", None)      # nothing is stored to erase yet
    assert await run_reaper.mark_interrupted_runs() == 1
    before = await _get(world, root)
    assert _of(before, "card") == [{**going, "about": None, "hidden": "not_kept"}]
    if erase == "sweep":
        assert await run_redact.sweep(30) == 1
    else:
        assert (await client.post("/api/v1/runs/redact-all" if erase == "all" else f"/api/v1/runs/{root}/redact")).status_code == 200
    after = await _get(world, root)
    assert after == before and "Invented" not in json.dumps(after)


@pytest.mark.parametrize("ended", ["interrupted", "cancelled"])
async def test_the_card_of_a_sub_session_that_left_no_step_never_gives_its_text_in_its_task(world, ended):
    root = await world.run(minutes=5)
    sub = await world.sub("sub-1", "c", 1, started_by=root, status=ended)
    await _asked(world, sub, 1, detail="deploy --customer 'Invented name'")
    assert [(one["about"], one["hidden"]) for one in _of(await _get(world, root), "card")] == [(None, "not_kept")]


async def test_a_secret_in_a_step_that_was_cut_is_never_given(world, monkeypatch):
    run_id = await _recorded(world, monkeypatch, ("run_command", {"command": SECRET}, "allowed"), cut=True)
    found = await _get(world, run_id)
    assert "sk-ant" not in json.dumps(found) and found["changed"]["outside"]["items"][0]["hidden"] == "secret"


async def test_a_secret_in_a_command_a_card_or_an_error_is_never_given(world, monkeypatch):
    from arslan.companion.content_policy import contains_secret_data
    assert contains_secret_data(SECRET)
    root = await world.run()
    await _asked(world, root, 0.5, detail=SECRET)
    await _step(world, root, 1, args={"command": SECRET}, ok=False, ran_in="allowed", result={"error": f"failed: {SECRET}"})
    found = await _get(world, root)
    assert "sk-ant" not in json.dumps(found)
    assert [found["changed"]["outside"]["items"][0]["hidden"], _of(found, "card")[0]["hidden"]] == ["secret", "secret"]
    await world.run("w", 5, status="recording")
    _card(monkeypatch, {"conversation_id": "w", "frame": {"title": f"Run `{SECRET}`?", "perm_kind": "outside"}})
    waiting = (await world.list())["waiting"]
    assert "sk-ant" not in json.dumps(waiting) and waiting[0]["ask_kind"] == "outside"


async def test_a_long_command_says_it_was_cut_and_cut_arguments_are_not_read(world):
    root = await world.run()
    await _step(world, root, 1, args={"command": "echo " + "x" * 900}, ran_in="sandbox_off")
    await _step(world, root, 3, ran_in="sandbox_off", args_full='{"command": "echo ' + "y" * 1980)     # cut mid value
    for at, detail in ((5, "echo " + "z" * 495), (7, "z" * 500)):          # the ledger's text, without the word it cut
        await _asked(world, root, at, detail=detail)
        await _step(world, root, at + 0.5, ran_in="allowed", args_full='{"command": "echo ' + "z" * 1980)
    items = (await _get(world, root))["changed"]["outside"]["items"]
    assert [(item["command"] and (item["command"][:6], len(item["command"])), item["cut"], item["hidden"]) for item in items] == [
        (("echo x", 500), True, None), (None, True, None), (("echo", 4), True, None), (None, True, None)]


async def test_a_scripts_code_is_cut_where_the_replay_cuts_it(world):
    root = await world.run()
    await _step(world, root, 1, "run_python", args={"code": "x = 1\n" * 90}, ran_in="sandbox_off")
    item = (await _get(world, root))["changed"]["outside"]["items"][0]
    assert (item["command"][:11], len(item["command"]), item["cut"]) == ("x = 1 x = 1", 200, True)


async def test_a_card_about_a_rule_shows_no_rule_name(world):
    root = await world.run()
    await _asked(world, root, 1, kind="command", target="rules:git-push", detail="")
    await _asked(world, root, 2, kind="shortcut", target="Weekly report", detail="")
    await _step(world, root, 3)
    await _asked(world, root, 4, kind="shortcut", target="Weekly report", detail="  \n")
    await _asked(world, root, 5, target="", detail="")                     # as an erase leaves it
    assert [(card["about"], card["hidden"]) for card in _of(await _get(world, root), "card")] == [
        (None, "not_available"), ("Weekly report", None), ("Weekly report", None), (None, "erased")]


async def test_what_a_run_still_going_said_before_it_was_erased_says_so(world):
    """Its later steps have their texts, so the run isn't erased as a whole."""
    root = await world.run(status="recording")
    for at in (1, 2, 3):
        await _step(world, root, at, ok=False, ran_in="allowed", args={} if at == 2 else {"command": "ls"}, result={
            "ok": False, **({"error": "exit code 1"} if at == 3 else {})})
    async with world.maker() as db:
        step = (await db.execute(select(RunStep).order_by(RunStep.id))).scalars().first()
        step.detail = {"call": 1}
        await db.commit()
    found = await _get(world, root)
    assert [(one["command"], one["cut"], one["hidden"]) for one in found["changed"]["outside"]["items"]] == [
        (None, False, "erased"), (None, False, "not_available"), ("ls", False, None)]
    for n, moment in enumerate(((None, "erased"), (None, "not_available"), ("exit code 1", None)), 1):
        async with world.maker() as db:
            await db.execute(update(RunStep).values(ref={"tool": "run_command", "ok": True}))
            await db.execute(update(RunStep).where(RunStep.seq == n * 10).values(ref={"tool": "run_command", "ok": False}))
            await db.commit()
        [one] = _of(await _get(world, root), "failure")
        assert (one["text"], one["hidden"]) == moment


async def test_an_old_cut_call_without_arguments_was_not_erased(world):
    root = await world.run()
    await _asked(world, root, 0.5)
    await world.add(RunStep(run_id=root, seq=1, kind="tool_call", started_at=_at(1), ref={"tool": "mac_app_action"}, detail={
        "args_summary": "", "summary": ""}))
    assert _of(await _get(world, root), "card")[0]["hidden"] == "not_available"


# -- memory -------------------------------------------------------------------------------------------------------

async def _note(world, run_id, name, content, *, at=5, status="active", sensitivity="normal", policy="cloud_allowed", **ref):
    async with world.maker() as db:
        db.add(MemoryEntry(id=name, kind="preference", scope_kind="global", status=status, current_revision_id=f"r-{name}",
                           sensitivity=sensitivity, use_policy=policy))
        db.add(MemoryRevision(id=f"r-{name}", entry_id=name, version=1, content=content, change_reason="new"))
        await db.flush()
        db.add(MemorySource(id=f"s-{name}", entry_id=name, revision_id=f"r-{name}", source_kind="model",
                            source_ref={"run_id": run_id, **ref}, created_at=_at(at)))
        await db.commit()


async def test_a_note_shows_as_the_memory_page_shows_it(world):
    root = await world.run()
    await _note(world, root, "plain", "\nLikes light laptops\nand quiet ones", at=1)
    await _note(world, root, "health", "Sees a doctor", at=2, sensitivity="sensitive", policy="local_only")
    await _note(world, root, "gone", "Old words", at=3, status="deleted")
    await _note(world, root, "key", None, at=4, sensitivity="secret")
    await _note(world, root, "again", "Seen before", at=5, merged=True)
    await _note(world, root + 1, "other", "Another run's", at=6)
    found = await _get(world, root)
    assert [(m["entry_id"], m["note"], m["hidden"], m["sensitive"], m["local_only"]) for m in _of(found, "memory")] == [
        ("plain", "Likes light laptops", None, False, False), ("health", "Sees a doctor", None, True, True),
        ("gone", None, "deleted", False, False), ("key", None, "secret", True, False)]
    assert "Old words" not in json.dumps(found)


async def test_a_note_changed_since_shows_no_words_the_run_did_not_write(world):
    root = await world.run()
    await _note(world, root, "edited", "Likes tea", at=1)
    await _note(world, root, "own", "Likes coffee", at=2)
    await _note(world, root, "kept", "Has a dog", at=3, sensitivity="secret")
    async with world.maker() as db:
        for name, by in (("edited", None), ("own", root)):
            db.add(MemoryRevision(id=f"r2-{name}", entry_id=name, version=2, content="Moved to Lisbon", change_reason="edited"))
            await db.flush()
            (await db.get(MemoryEntry, name)).current_revision_id = f"r2-{name}"
            db.add(MemorySource(id=f"s2-{name}", entry_id=name, revision_id=f"r2-{name}", source_kind="model",
                                source_ref={"run_id": by}, created_at=_at(20)))
        (await db.get(MemoryEntry, "kept")).owner_id = "local"
        db.add(MemoryEntry(id="theirs", kind="preference", scope_kind="global", status="active", current_revision_id="r-t",
                           sensitivity="normal", use_policy="cloud_allowed", owner_id="someone"))
        db.add(MemoryRevision(id="r-t", entry_id="theirs", version=1, content="Not this owner's", change_reason="new"))
        await db.flush()
        db.add(MemorySource(id="s-t", entry_id="theirs", revision_id="r-t", source_kind="model", source_ref={"run_id": root}, created_at=_at(4)))
        await db.commit()
    assert [(m["entry_id"], m["note"], m["hidden"], m["at"]) for m in _of(await _get(world, root), "memory")] == [
        ("edited", None, "changed", utc(_at(1))), ("kept", None, "secret", utc(_at(3))), ("own", "Moved to Lisbon", None, utc(_at(20)))]


async def test_a_title_that_holds_a_secret_is_not_given_for_the_task_or_its_sub_session(world):
    asked = "use sk-ant-" + "api03-" + "A1b2C3d4E5f6G7h8J9k0" * 3
    root = await world.run(minutes=5, user_message=asked)
    await world.sub("sub-1", "c", 1, started_by=root, user_message=asked)
    found = await _get(world, root)
    assert "sk-ant" not in json.dumps(found) and found["title"] is None and _of(found, "sub_session")[0]["title"] is None


async def test_moments_are_in_the_order_of_their_times(world, monkeypatch):
    """A note is judged after the answer, and a time with a fraction comes after the whole second."""
    root = await world.run(minutes=1)
    await _asked(world, root, 5.5, wait_ms=0)
    await _asked(world, root, 5, wait_ms=0, detail="first")
    await _step(world, root, 6)
    await _note(world, root, "late", "Likes tea", at=75)
    moments = (await _get(world, root))["moments"]
    assert [(m["kind"], m.get("about")) for m in moments] == [
        ("start", None), ("card", "first"), ("card", "brew install jq"), ("end", None), ("memory", None)]
    monkeypatch.setattr(progress_page, "LIST_MAX", 3)
    assert [m["kind"] for m in (await _get(world, root))["moments"]] == ["start", "card", "end"]


# -- files and undo -----------------------------------------------------------------------------------------------

@pytest.fixture
def work(tmp_path, monkeypatch):
    data = tmp_path / "data"
    folder = tmp_path / "work"
    data.mkdir()
    folder.mkdir()
    monkeypatch.setattr(config, "data_dir", lambda: data)
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    for name in ("notes.md", "old.md", "lost.md"):
        (folder / name).write_text(name)
    checkpoints._reset_for_tests()
    yield folder.resolve()
    checkpoints._reset_for_tests()


async def _worked(run_id, work, *, made="plan.md"):
    await checkpoints.ensure(run_id, [work])
    (work / made).write_text("new")
    (work / "notes.md").write_text("after")
    for name in ("old.md", "lost.md"):
        (work / name).unlink(missing_ok=True)
    await checkpoints.finish(run_id)


async def test_the_files_by_kind_and_whether_undo_holds_a_deleted_one(world, work, client):
    now = datetime.utcnow()
    root = await world.run(at=now - timedelta(minutes=1))
    await _worked(root, work)
    os.unlink(checkpoints.clone_of(root, work) / "lost.md")
    found = await _get(world, root)
    changed = found["changed"]
    assert {kind: (changed[kind]["count"], [(i["path"], i.get("copy")) for i in changed[kind]["items"]])
            for kind in ("created", "edited", "deleted", "no_copy", "trashed")} == {
        "created": (1, [("plan.md", None)]), "edited": (1, [("notes.md", None)]),
        "deleted": (2, [("lost.md", False), ("old.md", True)]), "no_copy": (0, []), "trashed": (0, [])}
    assert changed["complete"] is True
    same = (await client.get(f"/api/v1/runs/{root}/changes")).json()
    assert found["undo"] == [{"run_id": root, "sub_session_id": None, "state": same["state"], "undone": False,
                              "kept_until": found["undo"][0]["kept_until"], "expired_since": None, "excluded": [],
                              "skipped": []}]
    kept = datetime.fromisoformat(found["undo"][0]["kept_until"].removesuffix("Z")) - now
    assert abs(kept.total_seconds() - checkpoints.KEEP_S) < 60


async def test_what_the_delete_tool_moved_by_its_own_rows_and_not_known_once_they_are_gone(world, work, tmp_path):
    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "old").mkdir()
    root = await world.run(at=datetime.utcnow() - timedelta(minutes=1))
    assert (await _get(world, root))["changed"]["trashed"] == {"count": 0, "items": []}
    await world.add(RunStep(run_id=root, seq=0, kind="tool_call", ref={"tool": "move_to_trash", "ok": True}, detail={
        "args_full": "{}", "result_raw": "{}"}))
    await world.add(*[TrashedItem(run_id=root, path=str(work / name), trash_path=str(trash / name), is_folder=name == "old",
                                  inode=str(os.lstat(trash / "old").st_ino), confirmed=True, copy="none")
                      for name in ("old", "emptied.txt")])
    assert (await _get(world, root))["changed"]["trashed"] == {"count": 2, "items": [
        {"run_id": root, "path": f"{work}/old/", "in_trash": "there"},
        {"run_id": root, "path": f"{work}/emptied.txt", "in_trash": "gone"}]}
    await run_redact.redact_run(root)
    assert (await _get(world, root))["changed"]["trashed"] == {"count": None, "items": []}


async def test_a_folder_undo_left_out_is_named_and_adds_no_files(world, work, tmp_path, monkeypatch):
    root = await world.run(at=datetime.utcnow() - timedelta(minutes=1))
    large = (tmp_path / "large").resolve()
    large.mkdir()
    (large / "kept.md").write_text("before")
    count = checkpoints._count
    monkeypatch.setattr(checkpoints, "_count", lambda folder, protected: "too_many" if folder == large else count(folder, protected))
    await checkpoints.ensure(root, [large])
    (large / "kept.md").write_text("after")
    await _worked(root, work)
    found = await _get(world, root)
    assert [one["path"] for one in found["undo"][0]["skipped"]] == [str(large)]
    changed = found["changed"]
    assert changed["complete"] is False                                      # what changed in there isn't known
    assert str(large) not in {item["folder"] for kind in ("created", "edited", "deleted", "no_copy") for item in changed[kind]["items"]}
    assert (changed["edited"]["count"], changed["no_copy"]["count"]) == (1, None)


async def test_a_file_that_could_not_be_copied_is_its_own_list(world, work):
    root = await world.run(at=datetime.utcnow() - timedelta(minutes=1))
    await _worked(root, work)
    path = checkpoints.root_dir() / str(root) / "manifest.json"
    data = json.loads(path.read_text())
    data["roots"][0]["not_saved"] = ["film.mov"]
    path.write_text(json.dumps(data))
    assert (await _get(world, root))["changed"]["no_copy"] == {
        "count": 1, "items": [{"run_id": root, "folder": str(work), "path": "film.mov"}]}


NEVER = {".env": "INVENTED=1\n", "server.key": "INVENTED=2\n", "pkg/.env": "INVENTED=3\n", "pkg/a.md": "a\n"}


async def _commanded(world, work, command) -> int:
    """A turn that ran one real command in a folder with files that are never copied, because of their names."""
    for rel, text in NEVER.items():
        (work / rel).parent.mkdir(exist_ok=True)
        (work / rel).write_text(text)
    root = await world.run(at=datetime.utcnow() - timedelta(minutes=1))
    await checkpoints.ensure(root, [work])
    began = time.time()
    subprocess.run(command, shell=True, cwd=work, check=True)
    await checkpoints.note_command(root, work, began, time.time(), command)
    await checkpoints.finish(root)
    return root


def _rewrite(run_id, **fields) -> None:
    """The record's folder, with these fields as fix/undo-new-and-renamed writes them."""
    path = checkpoints.root_dir() / str(run_id) / "manifest.json"
    data = json.loads(path.read_text())
    data["roots"][0] |= fields
    path.write_text(json.dumps(data))


def _as_before(run_id) -> None:
    """The record as versions up to 0.1.67 wrote it: what was deleted with no copy is named nowhere."""
    path = checkpoints.root_dir() / str(run_id) / "manifest.json"
    data = json.loads(path.read_text())
    entry = data["roots"][0]
    gone = entry.pop("gone", [])
    entry["not_saved"] = [rel for rel in entry["not_saved"] if rel not in gone]
    for key in ("held", "unsure", "replaces", "unknown"):
        entry.pop(key, None)
    path.write_text(json.dumps(data))


def _kinds(found) -> dict:
    changed = found["changed"]
    return {"complete": changed["complete"], **{
        kind: (changed[kind]["count"], [(item["path"], *((item["copy"],) if "copy" in item else ())) for item in changed[kind]["items"]])
        for kind in ("created", "edited", "deleted", "no_copy")}}


@pytest.mark.parametrize("command,complete,deleted,no_copy", [
    ("rm .env server.key", False, (None, []), (None, [])),
    ("rm -r pkg", False, (1, [("pkg/a.md", True)]), (None, [])),
    ("echo B=2 >> .env", True, (0, []), (1, [(".env",)])),
    ("echo x > new.md", True, (0, []), (0, [])),
])
async def test_a_record_that_cannot_tell_whether_a_file_with_no_copy_was_deleted_says_so(world, work, command, complete, deleted, no_copy):
    """Files never copied because of their name, in a record from before `gone`: a count of none is not known."""
    root = await _commanded(world, work, command)
    _as_before(root)
    found = _kinds(await _get(world, root))
    assert (found["complete"], found["deleted"], found["no_copy"]) == (complete, deleted, no_copy)


async def test_a_file_with_no_copy_that_changed_after_the_turn_leaves_it_unknown(world, work):
    """Written again by someone: whether the turn had deleted the first one can't be told."""
    root = await _commanded(world, work, "echo x > new.md")
    _as_before(root)
    (work / ".env").write_text("SOMETHING=else and longer\n")
    assert _kinds(await _get(world, root))["deleted"] == (None, [])


async def test_a_record_that_names_what_was_deleted_with_no_copy_lists_it_there_once(world, work):
    root = await _commanded(world, work, "rm .env server.key lost.md && rm -r pkg")
    new = {"unsure": [], "held": [], "replaces": []}
    _rewrite(root, **new, not_saved=[".env", "film.mov", "pkg/.env", "server.key"], gone=[".env", "pkg/.env", "server.key"])
    found = await _get(world, root)
    assert _kinds(found) == {"complete": True, "created": (0, []), "edited": (0, []), "no_copy": (1, [("film.mov",)]), "deleted": (5, [
        (".env", False), ("pkg/.env", False), ("server.key", False), ("lost.md", True), ("pkg/a.md", True)])}
    assert found["changed"]["deleted"]["items"][0] == {
        "run_id": root, "folder": str(work), "path": ".env", "kind": "deleted", "copy": False}
    _rewrite(root, unsure=["pkg/.env"], not_saved=[], gone=[])
    assert (await _get(world, root))["changed"]["complete"] is False


async def test_a_file_with_no_copy_that_only_has_another_name_is_a_created_one(world, work):
    root = await _commanded(world, work, "mv .env settings.txt && mv pkg pkg2")
    data = json.loads((checkpoints.root_dir() / str(root) / "manifest.json").read_text())["roots"][0]
    finished = {rel: one for rel, one in data["finished"].items() if rel in ("pkg/a.md", "pkg2/a.md")}
    _rewrite(root, finished=finished, not_saved=[], gone=[], unsure=[], held=[
        {"path": "settings.txt", "from": ".env", "renamed": True}, {"path": "pkg2/", "from": "pkg", "renamed": False}])
    found = (await _get(world, root))["changed"]
    assert (found["complete"], found["created"]["count"], found["no_copy"]["count"]) == (True, 3, 0)
    assert [item for item in found["created"]["items"] if "from" in item] == [
        {"run_id": root, "folder": str(work), "path": "settings.txt", "kind": "made", "from": ".env", "renamed": True},
        {"run_id": root, "folder": str(work), "path": "pkg2/", "kind": "made", "from": "pkg", "renamed": False}]


@pytest.mark.parametrize("age,since", [(timedelta(days=8), True), (timedelta(hours=1), False)])
async def test_copies_that_are_gone_leave_the_counts_unknown(world, work, age, since):
    began = datetime.utcnow() - age
    root = await world.run(at=began)
    await world.add(RunStep(run_id=root, seq=1, kind="tool_call", ref={"tool": "write_file", "ok": True}, detail={},
                            started_at=began, ended_at=began))
    found = await _get(world, root)
    assert (found["changed"]["complete"], found["changed"]["edited"]["count"]) == (False, None)
    undo = found["undo"][0]
    assert (undo["state"], undo["kept_until"], undo["expired_since"]) == (
        "expired", None, utc(began + timedelta(seconds=checkpoints.KEEP_S)) if since else None)


async def test_a_run_that_touched_no_folder_changed_nothing(world, work):
    found = await _get(world, await world.run())
    assert (found["changed"]["complete"], found["changed"]["deleted"], found["undo"][0]["state"]) == (
        True, {"count": 0, "items": []}, "none")


async def test_a_sub_sessions_files_and_products_are_the_tasks(world, work):
    began = datetime.utcnow() - timedelta(minutes=2)
    root = await world.run(at=began)
    sub = await world.sub("sub-1", "c", 0, started_by=root, at=began)
    await _worked(sub, work, made="sub.md")
    artifact_store.store_bytes(sub, "prices.md", b"# Prices")
    found = await _get(world, root)
    assert [(item["run_id"], item["path"]) for item in found["changed"]["created"]["items"]] == [(sub, "sub.md")]
    assert (found["made"]["total"], [(item["run_id"], item["title"]) for item in found["made"]["items"]]) == (
        1, [(sub, "prices.md")])
    assert [(undo["run_id"], undo["sub_session_id"], undo["state"]) for undo in found["undo"]] == [
        (root, None, "none"), (sub, "sub-1", "kept")]


# -- bounds -------------------------------------------------------------------------------------------------------

async def test_the_queries_do_not_grow_with_the_sub_sessions_or_steps(world):
    count = [0]
    event.listen(world.maker.kw["bind"].sync_engine, "before_cursor_execute", lambda *_: count.__setitem__(0, count[0] + 1))
    asked = []
    for name, subs in (("few", 1), ("many", 12)):
        root = await world.run(name)
        for n in range(subs):
            sub = await world.sub(f"sub-{name}-{n}", name, 0, started_by=root)
            for at in range(subs):
                await _step(world, sub, at + 1, args={"command": "ls"}, ran_in="sandbox")
        count[0] = 0
        assert (await _get(world, root))["sub_sessions"] == subs
        asked.append(count[0])
    assert asked[0] == asked[1] <= 18


async def test_long_lists_are_cut_and_say_how_long_they_are(world, monkeypatch):
    monkeypatch.setattr(progress_page, "LIST_MAX", 3)
    root = await world.run()
    for n in range(5):
        await _step(world, root, n * 2 + 1, args={"command": f"echo {n}"}, ran_in="sandbox_off")
        await _asked(world, root, n * 2 + 1, detail=f"echo {n}")
    found = await _get(world, root)
    assert (found["changed"]["outside"]["count"], len(found["changed"]["outside"]["items"])) == (5, 3)
    assert (found["moments_total"], [moment["kind"] for moment in found["moments"]]) == (7, ["start", "card", "end"])
