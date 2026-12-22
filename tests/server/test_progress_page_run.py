# ruff: noqa: F811 (`world` is the list tests' fixture, taken by name)
"""One task on the progress page (`progress_page.detail`, GET /progress/runs/{id}): its time, its files, its undo, what
ran outside the sandbox and its moments, from what the run stored, with nothing shown that is hidden where it is shown
today (a secret in a command, a deleted memory, an erased detail)."""
import json
import os
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event

from server import config
from server.db.companion_models import MemoryEntry, MemoryRevision, MemorySource
from server.db.models import ApprovalEvent, Run, RunStep
from server.services import artifact_store, checkpoints, progress_page, run_redact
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
        detail={"args_full": json.dumps(args or {}), "result_raw": json.dumps(result or {"ok": ok}), "call": call, **detail}))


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


async def test_the_bar_says_what_waited_and_what_failed(world):
    root = await world.run(minutes=2)
    sub = await world.sub("sub-1", "c", 0, started_by=root)
    await _asked(world, root, 30, wait_ms=10_000)                          # 20 to 30
    await _asked(world, sub, 40, wait_ms=15_000, conversation="sub-1")     # 25 to 40: at once with the other
    await _asked(world, root, 50, by="mode", wait_ms=None)                 # no card was shown
    await _step(world, root, 60, "web_extract", ok=False, result={"error": "the page did not answer"})
    found = await _get(world, root)
    assert found["time"] == {"total_ms": 120_000, "working_ms": 100_000, "waiting_ms": 20_000,
                             "waits": [{"from_ms": 20_000, "to_ms": 40_000}], "failures": [{"at_ms": 60_000}]}
    assert [(card["at"], card["answered_at"], card["sub_session_id"], card["about"]) for card in _of(found, "card")] == [
        (utc(_at(20)), utc(_at(30)), None, "brew install jq"), (utc(_at(25)), utc(_at(40)), "sub-1", "brew install jq")]


async def test_failures_in_a_row_are_one_moment_and_a_refused_card_is_not_one(world):
    root = await world.run()
    for at in (1, 3):
        await _step(world, root, at, "web_extract", ok=False, result={"error": f"no answer {at}"})
    await _step(world, root, 5, "web_search")
    await _step(world, root, 7, ok=False, result={"error": "stopped"}, sandbox_denied=True)
    await _step(world, root, 9, ok=False, result={"error": "user declined this command"}, not_started=True)
    found = await _get(world, root)
    assert [(m["at"], m["tool"], m["why"], m["count"], m["text"], m["next"]) for m in _of(found, "failure")] == [
        (utc(_at(1)), "web_extract", "error", 2, "no answer 3", {"tool": "web_search", "ok": True}),
        (utc(_at(7)), "run_command", "sandbox", 1, "stopped", {"tool": "run_command", "ok": False})]
    assert found["steps"] == {"recorded": True, "total": 5, "failed": 4}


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


async def test_the_mark_a_real_recording_leaves_is_the_one_read(world, monkeypatch):
    from arslan.llm import usage_sink
    from server.db import session as db_session
    from server.orchestrator import run_trace
    from server.services.run_recorder import RunRecorder
    monkeypatch.setattr(db_session, "AsyncSessionLocal", world.maker)
    recorder = await RunRecorder.start(conversation_id="c", spawn_name="Arslan", user_message="x", kind="host")
    emit = recorder.tee(lambda event: None)
    with usage_sink.collecting(), run_trace.collecting():
        for command, where in (("ls", "sandbox"), ("whoami", "sandbox_off"), ("rm x", None)):
            with run_trace.handling_call():
                emit({"type": "tool_call", "tool": "run_command", "args_summary": "{}"})
                if where:
                    run_trace.note_ran(where)
                emit({"type": "tool_result", "tool": "run_command", "ok": bool(where), "summary": ""})
                run_trace.record(tool="run_command", args={"command": command}, result={"ok": bool(where)}, ok=bool(where),
                                 error=None, ms=1)
        await recorder.finalize(summary_message_id=None, full_output="done")
    assert await _outside(world, recorder.run_id) == (1, True, [("sandbox_off", "whoami", None)])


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
    await _asked(world, root, 5, detail="echo " + "z" * 495)
    await _step(world, root, 5.5, ran_in="allowed", args_full='{"command": "echo ' + "z" * 1980)
    items = (await _get(world, root))["changed"]["outside"]["items"]
    assert [(item["command"] and (item["command"][:6], len(item["command"])), item["cut"], item["hidden"]) for item in items] == [
        (("echo x", 500), True, None), (None, True, None), (("echo z", 500), True, None)]


async def test_a_card_about_a_rule_shows_no_rule_name(world):
    root = await world.run()
    await _asked(world, root, 1, kind="command", target="rules:git-push", detail="")
    await _asked(world, root, 2, kind="shortcut", target="Weekly report", detail="")
    assert [card["about"] for card in _of(await _get(world, root), "card")] == [None, "Weekly report"]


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


async def test_a_file_that_could_not_be_copied_is_its_own_list(world, work):
    root = await world.run(at=datetime.utcnow() - timedelta(minutes=1))
    await _worked(root, work)
    path = checkpoints.root_dir() / str(root) / "manifest.json"
    data = json.loads(path.read_text())
    data["roots"][0]["not_saved"] = ["film.mov"]
    path.write_text(json.dumps(data))
    assert (await _get(world, root))["changed"]["no_copy"] == {
        "count": 1, "items": [{"run_id": root, "folder": str(work), "path": "film.mov"}]}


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
