"""#1267 (after #1271, the audit's two properties for L6's background commands): no git check runs when a background
command ends, so there is nothing to tell beyond the task's own end note, and a change the user made to a repository's
settings or hooks while it ran is not undone when it ends: it exits, it was moved at its time limit and exits, the user
or the model stops it, or Arslan quits. Main's per-command put-back (`terminal_exec._guarded`) would have undone it.

These drive the real `terminal_exec.run` through `RunCommandExecutor`, as `test_background_tasks_1266.py` does."""
from __future__ import annotations

import asyncio
import os
import subprocess

import pytest

from server.services import background_tasks
from tests.server.test_background_tasks_1266 import _ended, _run, wired  # noqa: F401, F811 — `wired` is a fixture

HOOK = "#!/bin/sh\necho zz-user-hook\n"
SLOW = "python3 -c \"import time\nprint('started', flush=True)\ntime.sleep({s})\""


def _git(ws, *args, home):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-C", str(ws), *args], env=env, capture_output=True, text=True, timeout=30,
                          check=True).stdout


def _users_change(ws, home):
    """What the user does outside Arslan while the task runs: a setting, a new hook, a changed one."""
    _git(ws, "config", "user.name", "zz-user-name", home=home)
    _git(ws, "config", "core.editor", "zz-user-editor", home=home)
    hook = ws / ".git" / "hooks" / "pre-commit"
    hook.write_text(HOOK)
    hook.chmod(0o755)
    return (ws / ".git" / "config").read_bytes()


@pytest.mark.parametrize("ending", ["exits", "moved_then_exits", "user_stop", "model_stop", "app_quit"])
async def test_the_users_git_changes_while_a_background_command_runs_stay_when_it_ends(wired, ending, tmp_path):  # noqa: F811
    ws, home = wired["ws"], tmp_path / "git-home"
    home.mkdir()
    _git(ws, "init", "-q", home=home)
    _git(ws, "config", "user.name", "zz-before", home=home)
    if ending == "moved_then_exits":
        out = await _run({"command": SLOW.format(s=8), "timeout_s": 5})
        assert out["moved"] is True
    else:
        seconds = 3 if ending == "exits" else 60
        out = await _run({"command": SLOW.format(s=seconds), "run_in_background": True})
    task = background_tasks.get(out["background_task"])
    await asyncio.sleep(0.3)
    assert task.state in background_tasks.ACTIVE
    config = _users_change(ws, home)
    if ending == "user_stop":
        assert await background_tasks.stop(task, by="user") is True
    elif ending == "model_stop":
        assert await background_tasks.stop(task, by="model") is True
    elif ending == "app_quit":
        await background_tasks.stop_all()
    task = await _ended(task.id, within=30)
    assert task.state == ("stopped" if ending.endswith(("stop", "quit")) else "exited")
    # (b): nothing undone
    assert (ws / ".git" / "config").read_bytes() == config
    assert _git(ws, "config", "user.name", home=home).strip() == "zz-user-name"
    hook = ws / ".git" / "hooks" / "pre-commit"
    assert hook.read_text() == HOOK and os.access(hook, os.X_OK)
    # (a): no git check ran at the end, so the note is the task's own end note and nothing else; quitting posts none
    if ending == "app_quit":
        assert wired["posted"] == []
    else:
        assert wired["posted"] == [(task.id, background_tasks.ended_note(task))]
        said = wired["posted"][0][1].split(" Its whole output is in ")[0].lower()        # the log's path names the test
        assert not any(word in said for word in (" git", "hook", "put back", "restor", "setting"))
