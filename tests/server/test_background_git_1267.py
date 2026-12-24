"""#1267 (after #1271, the audit's two properties for L6's background commands):
(a) what Arslan's check of a background command's result says when it ends is told to the model and shown to the user:
    HR-1's git note (git couldn't change a protected file, so the tree may be partly updated, and the conversation's
    next `git add` or `commit` asks first) is in the end note, as it is beside a foreground command's output; and
(b) a change the user made to a repository's settings or hooks while it ran is not undone when it ends: it exits, it
    was handed back after the wait and exits, it reaches its unattended time limit, the user or the model stops it,
    its conversation is deleted, or Arslan quits. Main's per-command put-back (`terminal_exec._guarded`) would have
    undone it.

These drive the real `terminal_exec.run` through `RunCommandExecutor`, as `test_background_tasks_1266.py` does."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import pytest

from server.services import background_tasks, command_sandbox, terminal_exec
from tests.server.test_background_tasks_1266 import CONV, _ended, _run, wired  # noqa: F401, F811 — a fixture

HOOK = "#!/bin/sh\necho zz-user-hook\n"
SLOW = "python3 -c \"import time\nprint('started', flush=True)\ntime.sleep({s})\""


def _git(ws, *args, home):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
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


ENDINGS = ["exits", "moved_then_exits", "time_limit", "user_stop", "model_stop", "conversation_deleted", "app_quit"]


@pytest.mark.parametrize("ending", ENDINGS)
async def test_the_users_git_changes_while_a_background_command_runs_stay_when_it_ends(
        wired, ending, tmp_path, monkeypatch):  # noqa: F811 — the fixture imported above
    from server.services import background_jobs
    ws, home = wired["ws"], tmp_path / "git-home"
    home.mkdir()
    _git(ws, "init", "-q", home=home)
    _git(ws, "config", "user.name", "zz-before", home=home)
    if ending == "time_limit":        # started where nobody sent the turn: unattended, stopped at its life limit
        monkeypatch.setattr(background_tasks, "UNATTENDED_LIFE_S", 4)
        monkeypatch.setattr(background_jobs, "inside_job", lambda: True)
    if ending == "moved_then_exits":
        # 10 seconds between the move and the end: with 3, a busy CI machine let the command end before the look below
        monkeypatch.setattr(terminal_exec, "WAIT_S", 5)
        out = await _run({"command": SLOW.format(s=15)})
        assert out["handed_back"] is True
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
    elif ending == "conversation_deleted":
        await background_tasks.stop_conversation(CONV)
    elif ending == "app_quit":
        await background_tasks.stop_all()
    task = await _ended(task.id, within=30)
    assert task.state == {"exits": "exited", "moved_then_exits": "exited", "time_limit": "time_limit"}.get(
        ending, "stopped")
    # (b): nothing undone
    assert (ws / ".git" / "config").read_bytes() == config
    assert _git(ws, "config", "user.name", home=home).strip() == "zz-user-name"
    hook = ws / ".git" / "hooks" / "pre-commit"
    assert hook.read_text() == HOOK and os.access(hook, os.X_OK)
    # Nothing Arslan checked had anything to say here, so the end note is how it ended (the refusal case below is where
    # a check speaks); quitting, and deleting the conversation, post none
    assert task.note is None
    if ending in ("app_quit", "conversation_deleted"):
        assert wired["posted"] == []
    else:
        assert wired["posted"] == [(task.id, background_tasks.ended_note(task))]
        said = wired["posted"][0][1].split(" Its whole output is in ")[0].lower()        # the log's path names the test
        assert not any(word in said for word in (" git", "hook", "put back", "restor", "setting"))


def _envrc_repo(ws, home):
    """main has `.envrc` = A, `other` has `.envrc` = B, a protected name: in the sandbox `git checkout other` moves HEAD,
    exits 0 and leaves `.envrc` as it was (SECURITY.md, "What git is told")."""
    _git(ws, "init", "-q", "-b", "main", home=home)
    (ws / ".envrc").write_text("export A=1\n")
    _git(ws, "add", "-A", home=home)
    _git(ws, "commit", "-q", "-m", "one", home=home)
    _git(ws, "checkout", "-q", "-b", "other", home=home)
    (ws / ".envrc").write_text("export A=2\n")
    _git(ws, "commit", "-q", "-am", "two", home=home)
    _git(ws, "checkout", "-q", "main", home=home)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
@pytest.mark.parametrize("how", ["run_in_background", "moved"])
async def test_a_git_refusal_in_a_background_command_is_told_in_its_end_note(
        wired, how, tmp_path, monkeypatch):  # noqa: F811 — the fixture imported above
    """(a): the check that runs on a command's result (HR-1, `terminal_exec.explain`) runs when a background command
    ends; what it says reaches the end note the user sees in the conversation and the turn it wakes, as the same
    command's note does in the foreground. More output after git's refusal line keeps it out of the last lines shown."""
    ws, home = wired["ws"], tmp_path / "git-home"
    home.mkdir()
    _envrc_repo(ws, home)
    woken = []

    async def wake(task, note):
        woken.append(note)
    monkeypatch.setattr(background_tasks, "_wake", wake)
    command_sandbox.GIT_REFUSED_IN.discard(CONV)
    try:
        if how == "moved":
            monkeypatch.setattr(terminal_exec, "WAIT_S", 5)
            out = await _run({"command": "python3 -c 'import time; time.sleep(7)' && git checkout other && seq 1 20"})
            assert out["handed_back"] is True
        else:
            out = await _run({"command": "python3 -c 'import time; time.sleep(1)' && git checkout other && seq 1 20",
                              "run_in_background": True})
        assert CONV not in command_sandbox.GIT_REFUSED_IN
        task = await _ended(out["background_task"], within=60)
        assert (task.state, task.exit_code) == ("exited", 0)
        assert _git(ws, "rev-parse", "--abbrev-ref", "HEAD", home=home).strip() == "other"
        assert (ws / ".envrc").read_text() == "export A=1\n"                    # git was refused it
        assert "Operation not permitted" not in task.log.tail_text()            # not in the last lines shown
        note = background_tasks.ended_note(task)
        assert command_sandbox.git_note() in note
        assert wired["posted"] == [(task.id, note)] and woken == [note]
        assert CONV in command_sandbox.GIT_REFUSED_IN                            # its next add or commit asks first
    finally:
        command_sandbox.GIT_REFUSED_IN.discard(CONV)


@pytest.mark.parametrize("said", ["git", "git_config", "git_and_more", "held_output", "sandbox", "none",
                                  "network_off", "network_off_ask"])
async def test_only_the_git_note_of_a_background_result_reaches_its_end_note(wired, said):  # noqa: F811
    """Review 11: the end note carries HR-1's git note (fixed text) and nothing else of the result's note: #1252's
    held-output note is written for a call that returns, and the sandbox's notes can name files or hosts unframed.
    v0.1.69: nor but the note that it ran with the network off, fixed text too."""
    git, offer = command_sandbox.git_note(), command_sandbox.git_note(git_config=True)
    note = {"git": git, "git_config": offer, "git_and_more": f"{git} {terminal_exec.HELD_OUTPUT_NOTE}",
            "held_output": terminal_exec.HELD_OUTPUT_NOTE,
            "sandbox": "The sandbox refused `zz-a-file-named-by-the-command`. Run it again with outside_sandbox.",
            "none": None, "network_off": terminal_exec.NETWORK_OFF_NOTE,
            "network_off_ask": f"zz-a-file-named {terminal_exec.NETWORK_OFF_ASK_NOTE}"}[said]
    task = background_tasks.begin("true", conversation_id=CONV, cwd=wired["ws"], run_id=None, unattended=False,
                                  background=True)
    task.future = asyncio.get_running_loop().create_future()
    task.future.set_result({"exit_code": 0, "ok": True, "note": note})
    await background_tasks._ended(task)
    expected = {"git": git, "git_config": offer, "git_and_more": git, "network_off": terminal_exec.NETWORK_OFF_NOTE,
                "network_off_ask": terminal_exec.NETWORK_OFF_ASK_NOTE}.get(said)
    assert task.note == expected
    posted = wired["posted"][0][1]
    assert posted == background_tasks.ended_note(task)
    if expected:
        assert expected in posted
    assert terminal_exec.HELD_OUTPUT_NOTE not in posted and "zz-a-file-named" not in posted
