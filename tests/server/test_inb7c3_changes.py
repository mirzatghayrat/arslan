"""INB7-c3 (v0.1.64): what one run changed, read from that run's own checkpoint manifest (⓪Plan's review of PR 629: no
conversation-wide scan), and which state it is in: running, finishing, interrupted, kept, none (nothing to list), expired
(the copy is gone) or not_saved (the folder could not be saved). Read through GET /progress/runs/{id}."""
from __future__ import annotations

from datetime import datetime
import json

import pytest

from server import config
from server.db.models import Run, RunStep
from server.services import checkpoints


@pytest.fixture(autouse=True)
def _plenty_of_disk(monkeypatch):
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "data_dir", lambda: data)
    work = tmp_path / "work"
    work.mkdir()
    (work / "notes.md").write_text("before")
    checkpoints._reset_for_tests()
    yield work.resolve()
    checkpoints._reset_for_tests()


async def _run(client, status="recorded", conversation_id="chat-7", wrote=False, kind="host", wrote_ok=True) -> int:
    async with client.db_maker() as db:
        run = Run(conversation_id=conversation_id, spawn_name="Arslan", user_message="x", status=status, kind=kind, task_tokens=0)
        db.add(run)
        await db.flush()
        if wrote:
            db.add(RunStep(run_id=run.id, seq=0, kind="tool_call", ref={"tool": "write_file", "ok": wrote_ok}, detail={},
                           started_at=datetime.utcnow()))
        await db.commit()
        return run.id


async def _task(client, run_id) -> dict:
    return (await client.get(f"/api/v1/progress/runs/{run_id}")).json()


async def _state(client, run_id) -> str:
    return (await _task(client, run_id))["undo"][0]["state"]


def _manifest_edit(run_id, **fields):
    path = checkpoints.root_dir() / str(run_id) / "manifest.json"
    data = json.loads(path.read_text())
    data.update(fields)
    path.write_text(json.dumps(data))


async def test_the_steps_read_names_the_runs_conversation(client):
    run_id = await _run(client)
    assert (await client.get(f"/api/v1/runs/{run_id}/process")).json()["conversation_id"] == "chat-7"


async def test_a_kept_run_lists_its_paths_and_whether_it_was_undone(client, ws):
    run_id = await _run(client)
    await checkpoints.ensure(run_id, [ws])
    (ws / "notes.md").write_text("after")
    (ws / "plan.md").write_text("new")
    await checkpoints.finish(run_id)
    body = await _task(client, run_id)
    assert (body["undo"][0]["state"], body["undo"][0]["undone"]) == ("kept", False)
    assert [[i["path"] for i in body["changed"][kind]["items"]] for kind in ("edited", "created")] == [["notes.md"], ["plan.md"]]
    _manifest_edit(run_id, restored_at="2026-11-01T10:00:00")
    assert (await _task(client, run_id))["undo"][0]["undone"] is True


async def test_a_run_recorded_before_v0166_says_so(client, ws):
    """#1094 review: a list recorded before v0.1.66 is flagged, so its legacy note can be shown."""
    run_id = await _run(client)
    await checkpoints.ensure(run_id, [ws])
    (ws / "notes.md").write_text("after")
    await checkpoints.finish(run_id)
    assert checkpoints.changes(run_id, 0)["legacy"] is False
    roots = [{k: v for k, v in r.items() if k != "by"} for r in checkpoints.manifest(run_id)["roots"]]
    _manifest_edit(run_id, roots=roots)                     # as v0.1.65 wrote it
    assert checkpoints.changes(run_id, 0)["legacy"] is True


async def test_a_running_run_and_one_still_being_saved(client, ws):
    running = await _run(client, status="recording")
    assert await _state(client, running) == "running"
    ended = await _run(client)
    await checkpoints.ensure(ended, [ws])                       # ended, but finish has not recorded how it left the folder
    (ws / "notes.md").write_text("after")
    assert await _state(client, ended) == "finishing"
    # The process that held it went (a crash, a quit mid-run): finish will never run, so it was interrupted, not finishing
    # (⓪Plan's re-check of PR 629).
    checkpoints._live.discard(ended)
    checkpoints._locks.pop(ended, None)
    assert await _state(client, ended) == "interrupted"


async def test_none_when_the_run_changed_nothing(client, ws):
    quiet = await _run(client)                                   # never wrote: no checkpoint was ever made
    assert await _state(client, quiet) == "none"
    looked = await _run(client)
    await checkpoints.ensure(looked, [ws])                       # saved the folder, then changed nothing
    await checkpoints.finish(looked)
    assert await _state(client, looked) == "none"


async def test_expired_when_a_run_that_wrote_has_no_copy_left(client, ws):
    gone = await _run(client, wrote=True)                        # KEEP_S or the quota removed its copy
    assert await _state(client, gone) == "expired"
    earlier = await _run(client, wrote=True)
    await checkpoints.ensure(earlier, [ws])
    await checkpoints.finish(earlier)
    _manifest_edit(earlier, created_at=0)                        # an earlier run's copy under the same id is not this run's
    assert await _state(client, earlier) == "expired"


async def test_none_when_every_write_failed(client):
    # A failed write_file or edit_file, or a refused command, never saves the folder: nothing was kept, nothing expired.
    failed = await _run(client, wrote=True, wrote_ok=False)
    assert await _state(client, failed) == "none"


async def test_a_run_with_one_folder_saved_and_one_not_lists_the_saved_one(client, ws, tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    real_same = checkpoints._same_volume
    monkeypatch.setattr(checkpoints, "_same_volume", lambda a, b: False if a.resolve() == other.resolve() else real_same(a, b))
    run_id = await _run(client)
    await checkpoints.ensure(run_id, [ws, other.resolve()])
    (ws / "notes.md").write_text("after")
    await checkpoints.finish(run_id)
    body = await _task(client, run_id)
    assert (body["undo"][0]["state"], [i["path"] for i in body["changed"]["edited"]["items"]]) == ("kept", ["notes.md"])


async def test_not_saved_when_no_folder_could_be_saved(client, ws, monkeypatch):
    monkeypatch.setattr(checkpoints, "_same_volume", lambda a, b: False)
    run_id = await _run(client)
    await checkpoints.ensure(run_id, [ws])
    await checkpoints.finish(run_id)
    assert await _state(client, run_id) == "not_saved"


async def test_an_unknown_run_and_a_replay_are_404(client):
    assert (await client.get("/api/v1/progress/runs/999999")).status_code == 404
    replay = await _run(client, kind="replay")                     # the gate's evidence, never listed
    assert (await client.get(f"/api/v1/progress/runs/{replay}")).status_code == 404
