"""S3a: where a run's first change saves its folder, and where its end is recorded (card S3).

- write_file saves before it creates any folder, so folders the run made are known to be new.
- edit_file saves only once the edit is accepted: a refused edit changes nothing and saves nothing.
- run_command saves before the command runs.
- A file written under a left-out folder (node_modules, …) is saved on its own just before its first write.
- A save that fails never stops the change: the run goes on, without an undo for it.
- host_run records how the run left its folder when it ends: normally, cancelled or with an error.
"""
import asyncio
import hashlib

import pytest

from server import config
from server.registry import file_tools
from server.registry.executors import RunCommandExecutor
from server.services import checkpoints, execution_context, host_run, terminal_exec
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture


@pytest.fixture(autouse=True)
def _plenty_of_disk(monkeypatch):
    # What a save holds is tested here, not free space. CI's /tmp is a small tmpfs that
    # fills as the suite runs; below MIN_FREE every save in this file would be skipped as
    # low_disk. The low-disk case has its own test in test_s3a_checkpoint_save.py.
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)


@pytest.fixture(autouse=True)
def _data(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "data_dir", lambda: data)
    checkpoints._reset_for_tests()
    yield
    checkpoints._reset_for_tests()


async def test_write_file_saves_before_it_makes_folders(ws):  # noqa: F811
    with execution_context.bind_run(21):
        out = await file_tools.WriteFileExecutor().execute({"path": "deep/new/file.md", "content": "x"})
    assert out["ok"] is True
    clone = checkpoints.clone_of(21, ws)
    assert (clone / "notes.md").read_text() == "hello world\nsecond line\n" and not (clone / "deep").exists()
    await checkpoints.finish(21)
    left = checkpoints.manifest(21)["roots"][0]["finished"]
    assert left["deep/new/file.md"]["saved"] is None


async def test_a_refused_edit_saves_nothing_and_an_accepted_one_saves_first(ws):  # noqa: F811
    with execution_context.bind_run(22):
        refused = await file_tools.EditFileExecutor().execute({"path": "notes.md", "old_string": "absent",
                                                              "new_string": "x"})
    assert refused["ok"] is False and checkpoints.manifest(22) is None
    with execution_context.bind_run(22):
        out = await file_tools.EditFileExecutor().execute({"path": "notes.md", "old_string": "second line",
                                                          "new_string": "SECOND"})
    assert out["ok"] is True
    assert (checkpoints.clone_of(22, ws) / "notes.md").read_text() == "hello world\nsecond line\n"


async def test_run_command_saves_before_the_command_runs(ws, monkeypatch):  # noqa: F811
    saved_first = []

    async def run(command, *, cwd, **kw):
        saved_first.append(checkpoints.manifest(23) is not None)
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(cwd), "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)
    with execution_context.bind_run(23):
        await RunCommandExecutor().execute({"command": "ls"})
    assert saved_first == [True]


async def test_a_file_written_under_a_left_out_folder_is_saved_on_its_own(ws):  # noqa: F811
    (ws / "node_modules").mkdir()
    (ws / "node_modules" / "lib.js").write_text("old")
    with execution_context.bind_run(24):
        edited = await file_tools.EditFileExecutor().execute({"path": "node_modules/lib.js", "old_string": "old",
                                                             "new_string": "new"})
        made = await file_tools.WriteFileExecutor().execute({"path": "node_modules/made.js", "content": "m"})
    assert edited["ok"] is True and made["ok"] is True
    clone = checkpoints.clone_of(24, ws)
    assert (clone / "node_modules" / "lib.js").read_text() == "old"
    assert not (clone / "node_modules" / "made.js").exists()
    await checkpoints.finish(24)
    left = checkpoints.manifest(24)["roots"][0]["finished"]
    assert left["node_modules/lib.js"]["saved"] == hashlib.sha256(b"old").hexdigest()
    assert left["node_modules/made.js"]["saved"] is None and left["node_modules/made.js"]["now"] is not None


async def test_a_later_write_in_the_same_run_never_saves_over_the_first_copy(ws):  # noqa: F811
    with execution_context.bind_run(26):
        await file_tools.WriteFileExecutor().execute({"path": "notes.md", "content": "one"})
        await file_tools.WriteFileExecutor().execute({"path": "notes.md", "content": "two"})
    assert (checkpoints.clone_of(26, ws) / "notes.md").read_text() == "hello world\nsecond line\n"
    [root] = checkpoints.manifest(26)["roots"]
    assert root["written"] == [] and root["failed"] == []     # only files in left-out folders are listed


async def test_a_save_that_fails_never_stops_the_write(ws, monkeypatch):  # noqa: F811
    def broken(*args):
        raise OSError("no space left")
    monkeypatch.setattr(checkpoints, "_ensure_sync", broken)
    with execution_context.bind_run(25):
        out = await file_tools.WriteFileExecutor().execute({"path": "a.md", "content": "x"})
    assert out["ok"] is True and (ws / "a.md").read_text() == "x"


@pytest.mark.parametrize("ending", ["done", "error", "cancel"])
async def test_the_run_records_its_end_however_it_ends(execution_db, monkeypatch, ending):
    finished = []

    async def finish(run_id):
        finished.append(run_id)
    monkeypatch.setattr(checkpoints, "finish", finish)

    async def body(emit):
        if ending == "error":
            raise RuntimeError("boom")
        if ending == "cancel":
            raise asyncio.CancelledError
        return "ok"
    try:
        await host_run.execute("conv-s3", "x", lambda e: None, body)
    except (RuntimeError, asyncio.CancelledError):
        pass
    assert len(finished) == 1 and isinstance(finished[0], int)


async def test_the_window_is_the_process_not_the_wait_for_a_card(ws, monkeypatch):  # noqa: F811
    """v0.1.66: a command's window (checkpoints.note_command) is the process's own run. The card is answered before
    the executor runs, so a write made meanwhile by another writer, to a file the command names, stays `changed` (not certain)."""
    import time

    from server.orchestrator import run_trace
    monkeypatch.setattr(checkpoints, "WINDOW_SLACK_S", 0.05)
    (ws / "data.json").write_text("v1")

    async def run(command, *, cwd, **kw):
        time.sleep(0.12)
        (ws / "out.json").write_text("made by the command")
        time.sleep(0.12)
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(cwd), "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)
    await checkpoints.ensure(25, [ws])
    (ws / "data.json").write_text("v2, while the card waited")
    time.sleep(0.12)
    asked = time.time()
    with execution_context.bind_run(25):
        # The stub runs in the default folder, so the output is named by its path in the workspace (#1094: certain is
        # the exact path, never the same name elsewhere).
        out = await RunCommandExecutor().execute({"command": f"jq . {ws}/data.json > {ws}/out.json"})
    with run_trace.collecting():
        await checkpoints.finish(25)
    assert checkpoints.manifest(25)["roots"][0]["by"] == {"data.json": "changed", "out.json": "named"}
    # One record of the window for both readers (the step list's run time, the checkpoint's attribution).
    ran, window = out["ran"], checkpoints.manifest(25)["commands"][0]
    assert asked <= ran["started"] < ran["ended"] and (window["start"], window["end"]) == (ran["started"], ran["ended"])


async def test_a_command_says_what_it_is_about_to_move(ws, monkeypatch):  # noqa: F811
    """run_command hands its line to the save, so a file it moves is known by what it was before (`came_from`)."""
    async def run(command, *, cwd, **kw):
        (ws / ".env").rename(ws / "settings.txt")
        (ws / "made.txt").write_text("made by the command, under another name first")
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(cwd), "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)
    (ws / ".env").write_text("MODE=made-up\n")
    await checkpoints.ensure(27, [ws])
    with execution_context.bind_run(27):
        await RunCommandExecutor().execute({
            "command": f"mv {ws}/.env {ws}/settings.txt && echo x > {ws}/one.tmp && mv {ws}/one.tmp {ws}/made.txt"})
    await checkpoints.finish(27)
    [(target, [one])] = checkpoints.manifest(27)["came_from"].items()
    assert target == str(ws.resolve() / "settings.txt")
    assert one["path"] == str(ws.resolve() / ".env") and one["was"][3] == (ws / "settings.txt").stat().st_ino


def test_the_window_is_kept_out_of_what_the_model_reads():  # noqa: F811
    from server.orchestrator import tool_loop
    convo: list = []
    tool_loop._record_tool_result("run_command", {"command": "true"},
                                  {"ok": True, "exit_code": 0, "stdout": "", "ran": {"started": 1.0, "ended": 2.0}},
                                  lambda _: None, [], "", convo)
    assert "ran" not in str(convo[-1]["content"]) and "exit_code" in str(convo[-1]["content"])



def test_the_window_survives_a_long_output_on_the_step():  # noqa: F811
    """result_raw is cut at RUN_RAW_CAP and `ran` comes last, so a long command's step keeps it in its own field."""
    from server.orchestrator import run_trace
    from server.services.run_recorder import RunRecorder
    steps = [{"kind": "tool_call", "ref": {"tool": "run_command", "ok": True}, "detail": {}}]
    with run_trace.collecting():
        run_trace.record(tool="run_command", args={"command": "yes | head"},
                         result={"ok": True, "stdout": "y\n" * 5000, "ran": {"started": 10.0, "ended": 12.5}},
                         ok=True, error=None, ms=None)
        RunRecorder._merge_tool_trace(None, steps)
    assert '"ran"' not in steps[0]["detail"]["result_raw"]                 # cut away with the long output
    assert steps[0]["detail"]["ran"] == {"started": 10.0, "ended": 12.5}


async def test_a_stopped_command_still_records_its_window(ws, monkeypatch):  # noqa: F811
    """#1094 review: Stop cancels the command mid-run; what it wrote before is still its own."""
    import asyncio

    from server.orchestrator import run_trace
    started = asyncio.Event()

    async def run(command, *, cwd, **kw):
        (ws / "partial.bin").write_bytes(b"half a download")
        started.set()
        await asyncio.Event().wait()                 # until the user stops it
    monkeypatch.setattr(terminal_exec, "run", run)
    await checkpoints.ensure(26, [ws])

    async def go():
        with execution_context.bind_run(26):
            await RunCommandExecutor().execute({"command": f"curl -o {ws}/partial.bin https://example.invalid/big"})
    task = asyncio.create_task(go())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(50):                              # the window's note is shielded from the cancel
        if checkpoints.manifest(26).get("commands"):
            break
        await asyncio.sleep(0.01)
    assert len(checkpoints.manifest(26)["commands"]) == 1
    with run_trace.collecting():
        await checkpoints.finish(26)
    assert checkpoints.manifest(26)["roots"][0]["by"] == {"partial.bin": "named"}
