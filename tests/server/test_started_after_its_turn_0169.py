"""A command that was handed back while it was still being started: it runs, also when its turn is over by then, and one
that is stopped before it starts never runs. The run's temp folder stays for it and goes after it."""
from __future__ import annotations

import asyncio
import os
import signal
import subprocess

import pytest

from server.services import (background_tasks, command_sandbox, execution_context, host_run, run_redact, run_temp,
                             terminal_exec)
from tests.server.test_background_tasks_1266 import CONV, wired  # noqa: F401 — a fixture

RUN = 7


@pytest.fixture(params=["its sandbox", "its program"])
def starts(request, monkeypatch):
    """Every command stops here on its way (as its sandbox is made, or right before its program starts) until set."""
    go = asyncio.Event()
    where, name = ((command_sandbox, "in_thread") if request.param == "its sandbox" else (terminal_exec, "_execute"))
    real = getattr(where, name)

    async def held(*args, **kwargs):
        await go.wait()
        return await real(*args, **kwargs)
    monkeypatch.setattr(where, name, held)
    return go


async def handed_back(command: str, cwd) -> background_tasks.Task:
    """A turn that starts it, has it handed back before it started, and ends."""
    async def body(_emit):
        run_id = execution_context.current_run_id()
        task = background_tasks.begin(command, conversation_id=CONV, cwd=cwd, run_id=run_id, unattended=False,
                                      background=False)
        out = await background_tasks.run(task, lambda: terminal_exec.run(command, cwd=cwd, timeout_s=60, sandbox=True),
                                         wait=0.2)
        assert out["handed_back"] and not task.spawned.is_set()
        return "It goes on."
    await host_run.execute(CONV, "question", lambda _e: None, body)
    return background_tasks.get("b1")


def left() -> list[str]:
    """What is left of the runs' folders."""
    return sorted(path.name for path in run_temp.root().iterdir()) if run_temp.root().is_dir() else []


async def test_it_runs_though_its_turn_is_over(wired, starts, tmp_path):  # noqa: F811
    task = await handed_back('echo here > "$TMPDIR/a" && cat "$TMPDIR/a"; exit 3', tmp_path / "ws")
    starts.set()
    await asyncio.wait({task.future}, timeout=30)
    result = task.future.result()
    assert (result["exit_code"], result.get("code"), result["stdout"].strip()) == (3, None, "here"), result.get("error")
    assert left() == []


async def test_a_stop_before_it_starts_means_it_never_runs_and_says_so(wired, starts, tmp_path):  # noqa: F811
    task = await handed_back("echo ran > mark", tmp_path / "ws")
    assert await background_tasks.stop(task, by="user")
    starts.set()
    await asyncio.wait({task.ender}, timeout=30)
    assert task.state == "stopped" and task.group is None and not (tmp_path / "ws" / "mark").exists()
    assert [note for _id, note in wired["posted"]] == [
        "Background command b1 (`echo ran > mark`): the user stopped it before it had started, so nothing ran."]
    assert left() == []


async def test_a_quit_before_it_starts_is_told_so_at_the_next_start(wired, starts, monkeypatch, tmp_path):  # noqa: F811
    await handed_back("echo ran > mark", tmp_path / "ws")
    await background_tasks.stop_all()
    background_tasks._reset_for_tests()
    monkeypatch.setattr(run_redact, "_erased", set())
    said = []

    async def post(task, note, tail=None):
        said.append(note)
    monkeypatch.setattr(background_tasks, "_post", post)
    background_tasks.boot_sweep()
    await background_tasks.tell_left()
    [note] = said
    assert note.endswith("it was stopped when Arslan closed before it had started, so nothing ran.")


async def test_the_users_stop_of_the_turn_ends_one_that_hasnt_started(wired, starts, tmp_path):  # noqa: F811
    task = await handed_back("echo ran > mark", tmp_path / "ws")
    kept = await background_tasks.stop_run(task.run_id, CONV, by_user=True)
    starts.set()
    await asyncio.wait({task.ender}, timeout=30)
    assert kept == [(task, False)] and task.state == "stopped" and not (tmp_path / "ws" / "mark").exists()
    assert left() == []


async def test_one_that_is_refused_as_it_starts_leaves_no_folder(wired, starts, tmp_path):  # noqa: F811
    task = await handed_back("true", tmp_path / "ws")
    (tmp_path / "ws").rmdir()
    starts.set()
    await asyncio.wait({task.future}, timeout=30)
    assert task.future.exception() is not None or task.future.result()["exit_code"] is None
    assert left() == []


# ── the run's temp folder, by itself ────────────────────────────────────────────────────────────────────────────────

def test_the_folder_goes_with_the_last_command_under_way():
    with run_temp.for_command(RUN) as (key, path):
        with run_temp.for_command(RUN) as (_key, same):
            assert same == path
            run_temp.finish(RUN)
        assert path.is_dir()
    assert not path.exists() and key == RUN


def test_the_folder_goes_when_the_command_fails():
    with pytest.raises(OSError):
        with run_temp.for_command(RUN) as (_key, path):
            run_temp.finish(RUN)
            raise OSError("no program")
    assert not path.exists()


def test_what_a_late_command_leaves_running_keeps_the_folder():
    with run_temp.for_command(RUN) as (key, path):
        run_temp.finish(RUN)
        child = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)      # it doesn't hold the run's hold
        run_temp.started(key, child.pid, "sleep 60 &")
    try:
        assert path.is_dir()
    finally:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
    run_temp.finish(None)
    assert not path.exists()


def test_a_run_that_goes_on_keeps_its_folder():
    with run_temp.for_command(RUN) as (_key, path):
        pass
    assert path.is_dir()
    run_temp.finish(RUN)
    assert not path.exists()
