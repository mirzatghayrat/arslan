"""v0.1.66 P1: what git_config_guard can't check is fenced in the sandbox, not a stop for the whole terminal.

Before, `terminal_exec._unchecked` refused every command (`echo hello` included) once the guard couldn't finish: past
the folder cap, a folder it couldn't read, a repository git couldn't answer for (bench E16 lost 2 of 3 runs to it).

- in the sandbox the command runs; nothing is written in what couldn't be checked but removal (`fences`,
  `commands_profile(fenced=)`), and the note names each folder and what clears it;
- a `.git` folder with no HEAD (a `git init` the sandbox stopped at `.git/hooks`) isn't a repository: git passes it
  by; one a command completes is new after it, its hooks quarantined;
- on the outside floor, with no profile to fence with, it still doesn't start (tests/server/test_hr1c_git_view.py).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, git_config_guard, terminal_exec
from server.services.sandbox_profile import literal, subpath

STAND_IN = "zz-stand-in-word"
seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                              reason="the fence is a seatbelt rule, which is macOS-only")


def _git(folder: Path, *args: str) -> None:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TEMPLATE_DIR": ""}
    ran = subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(git_config_guard, "QUARANTINE", tmp_path / "quarantine")
    monkeypatch.setattr(git_config_guard, "UNRESOLVED", {})
    folder = tmp_path / "ws"
    folder.mkdir()
    yield Path(os.path.realpath(folder))
    for root, dirs, _ in os.walk(folder):         # an unreadable folder a case made, readable again for cleanup
        for name in dirs:
            os.chmod(os.path.join(root, name), 0o755)


def _unreadable(path: Path) -> Path:
    path.mkdir(parents=True)
    path.chmod(0)
    return path


# ── the walk and the fences ──────────────────────────────────────────────────

def test_a_folder_it_cant_read_is_recorded_and_the_walk_goes_on(ws):
    (ws / "r").mkdir()
    _git(ws / "r", "init", "-q")
    locked = _unreadable(ws / "locked")
    unwalked: dict = {}
    _, repos = git_config_guard._walk(ws, (), unwalked)
    assert repos == [ws / "r" / ".git"] and list(unwalked) == [locked] and "could not be read" in unwalked[locked]
    with pytest.raises(git_config_guard.GuardError):                       # without the dict, as before
        git_config_guard._walk(ws)


def test_past_the_cap_the_work_folder_itself_is_recorded(ws, monkeypatch):
    for name in "abcdef":
        (ws / name).mkdir()
    monkeypatch.setattr(git_config_guard, "MAX_FOLDERS", 3)
    unwalked: dict = {}
    git_config_guard._walk(ws, (), unwalked)
    assert unwalked == {ws: "more than 3 folders to check"}


def test_a_git_folder_with_no_head_is_not_a_repository_but_its_configs_are_walked(ws):
    (ws / ".git" / "info").mkdir(parents=True)
    (ws / ".git" / "config").write_text("[core]\n\tbare = false\n")
    configs, repos = git_config_guard._walk(ws)
    assert repos == [] and configs == [ws / ".git" / "config"]
    (ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert git_config_guard._walk(ws)[1] == [ws / ".git"]


@pytest.mark.macos
@seatbelt
def test_after_the_command_a_folder_it_cant_read_is_unresolved_alone_and_left_as_it_is(ws):
    """Its repository was checked before; the folder can't be read after: it is unresolved alone (not the work
    folder), and its config, which can't be read, isn't written back over."""
    _git(ws, "init", "-q")
    locked = ws / "locked"
    locked.mkdir()
    _git(locked, "init", "-q")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    assert locked / ".git" / "config" in saved.files
    locked.chmod(0)
    outcome = git_config_guard.restore(saved)
    assert set(outcome.unresolved) >= {locked} and ws not in outcome.unresolved and not outcome.unchecked
    assert outcome.restored == [] and outcome.held == []


@pytest.mark.macos
@seatbelt
def test_after_the_command_past_the_cap_the_whole_folder_is_unresolved_as_before(ws, monkeypatch):
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    for name in "abcdef":
        (ws / name).mkdir()
    monkeypatch.setattr(git_config_guard, "MAX_FOLDERS", 3)
    outcome = git_config_guard.restore(saved)
    assert outcome.unchecked and set(outcome.unresolved) == {ws}


def test_git_passes_a_git_folder_with_no_head_by(ws):
    """The premise, measured with git: the repository above answers; with none, there is none."""
    _git(ws, "init", "-q")
    (ws / "in" / ".git" / "objects").mkdir(parents=True)
    (ws / "in" / ".git" / "refs").mkdir()
    ran = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=ws / "in", capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "HOME": str(ws), "GIT_CONFIG_NOSYSTEM": "1"}, timeout=60)
    assert ran.returncode == 0 and Path(ran.stdout.strip()) == ws / ".git"


def _incomplete(ws: Path, entry: Path) -> git_config_guard.Snapshot:
    return git_config_guard.Snapshot(ws, {}, viewed=True, repos={entry: None})


def test_fences_are_the_git_folder_the_link_and_its_target_not_the_working_tree(ws, tmp_path):
    (ws / "r" / ".git").mkdir(parents=True)
    assert git_config_guard.fences(_incomplete(ws, ws / "r" / ".git")) == {ws / "r" / ".git": "git couldn't answer for it"}
    target = ws / f"{STAND_IN}-gitdir"
    target.mkdir()
    (ws / "l").mkdir()
    (ws / "l" / ".git").symlink_to(target)
    assert set(git_config_guard.fences(_incomplete(ws, ws / "l" / ".git"))) == {ws / "l" / ".git", target}
    saved = git_config_guard.Snapshot(ws, {}, viewed=True, unwalked={ws / "x": "a folder could not be read"})
    assert git_config_guard.fences(saved) == {ws / "x": "a folder could not be read"}


def test_resolve_hands_on_the_git_folders_of_what_is_still_unresolved(ws, monkeypatch):
    (ws / "r" / ".git").mkdir(parents=True)
    saved = _incomplete(ws, ws / "r" / ".git")
    git_config_guard.keep_unresolved({ws / "r": "git couldn't answer for it", ws / "f": "a folder"}, saved)
    monkeypatch.setattr(git_config_guard, "restore", lambda s, o=None: git_config_guard.Outcome(
        unresolved={ws / "r": "git couldn't answer for it", ws / "f": "a folder"}))
    with pytest.raises(git_config_guard.Refused) as refused:
        git_config_guard.resolve("ls", ws)
    assert refused.value.left == {ws / "r" / ".git": "git couldn't answer for it", ws / "f": "a folder"}


# ── the profile ──────────────────────────────────────────────────────────────

def test_the_profile_fences_writes_but_removal_and_keeps_a_fenced_folder_in_place(ws):
    folder, gitfile = ws / "f", ws / "g" / ".git"
    folder.mkdir()
    gitfile.parent.mkdir()
    gitfile.write_text("x")
    text = command_sandbox.commands_profile(ws, fenced=[folder, gitfile])
    rules = [f"(deny file-write* {subpath(folder)} {subpath(gitfile)})",
             f"(allow file-write-unlink {subpath(folder)} {subpath(gitfile)})",
             f"(deny file-write-unlink {literal(folder)})"]
    at = [text.index(rule) for rule in rules]
    assert at == sorted(at)
    # Before the denies that apply over every grant: the user's caches and the held run-later names.
    assert at[-1] < text.index("(deny file-write-create")
    assert command_sandbox.commands_profile(ws) == command_sandbox.commands_profile(ws, fenced=[])


def test_no_removal_where_a_fence_and_a_protected_path_hold_one_another(ws):
    protected = command_sandbox.default_protected()[0]
    text = command_sandbox.commands_profile(ws, fenced=[protected.parent])
    assert "(allow file-write-unlink" not in text and f"(deny file-write* {subpath(protected.parent)})" in text


# ── terminal_exec in the real sandbox ────────────────────────────────────────

async def _run(cmd: str, ws: Path) -> dict:
    return await terminal_exec.run(cmd, cwd=ws, sandbox=True, offline=True, timeout_s=60)


@pytest.mark.macos
@seatbelt
async def test_a_tool_cache_holding_a_repository_git_cant_answer_for(ws):
    """The command runs; the repository's `.git` can't be rewritten, the work folder can; removing the cache clears
    it and the next command has no fence."""
    gitfile = ws / ".tool-cache" / "git" / "db" / ".git"
    gitfile.parent.mkdir(parents=True)
    gitfile.write_text("x")
    _git(ws, "init", "-q")
    result = await _run(f'echo hello; echo made > a.txt; printf "gitdir: {ws}" > {gitfile}; echo exit=$?', ws)
    assert result["stdout"].split() == ["hello", "exit=1"] and (ws / "a.txt").read_text() == "made\n"
    assert gitfile.read_text() == "x" and "couldn't write there" in result["git_config_note"]
    assert str(gitfile) in result["git_config_note"]
    cleared = await _run("rm -rf .tool-cache && echo removed", ws)
    assert cleared["stdout"].strip() == "removed" and not (ws / ".tool-cache").exists()
    after = await _run("echo again > b.txt && cat b.txt", ws)
    assert after["ok"] and "couldn't write there" not in after.get("git_config_note", "")


@pytest.mark.macos
@seatbelt
async def test_past_the_folder_cap_a_command_still_runs_and_only_removes(ws, monkeypatch):
    for name in "abcdef":
        (ws / "big" / name).mkdir(parents=True)
    monkeypatch.setattr(git_config_guard, "MAX_FOLDERS", 4)
    result = await _run("echo hello; echo x > new.txt; echo exit=$?", ws)
    assert result["stdout"].split() == ["hello", "exit=1"] and not (ws / "new.txt").exists()
    assert "more than 4 folders" in result["git_config_note"] and "smaller subfolder" in result["git_config_note"]
    cleared = await _run("rm -rf big && echo removed", ws)
    assert cleared["stdout"].strip() == "removed" and ws.exists()
    assert (await _run("echo x > new.txt && cat new.txt", ws))["ok"]


@pytest.mark.macos
@seatbelt
async def test_a_folder_it_cant_read_is_fenced_and_the_rest_is_written(ws):
    _git(ws, "init", "-q")
    _unreadable(ws / "locked")
    result = await _run("echo hello > a.txt && cat a.txt", ws)
    assert result["ok"] and result["stdout"].strip() == "hello"
    assert str(ws / "locked") in result["git_config_note"]


@pytest.mark.macos
@seatbelt
async def test_a_half_made_repository_from_a_stopped_git_init_locks_nothing(ws):
    first = await _run("git init -q; echo done", ws)
    assert first["stdout"].strip() == "done" and not (ws / ".git" / "HEAD").exists()
    for cmd in ("echo hello", "echo x > a.txt && cat a.txt"):
        result = await _run(cmd, ws)
        assert result["ok"] and "couldn't" not in result.get("git_config_note", ""), (cmd, result)


@pytest.mark.macos
@seatbelt
def test_a_git_folder_a_command_completes_is_new_after_it(ws, tmp_path):
    """The headless `.git` skipped before the command; completed with a hook during it: quarantined, as a new one."""
    (ws / ".git").mkdir()
    (ws / ".git" / "description").write_text("d\n")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    assert saved.repos == {}
    for name in ("objects", "refs", "hooks"):
        (ws / ".git" / name).mkdir()
    (ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (ws / ".git" / "hooks" / "pre-commit").write_text(f"#!/bin/sh\n# {STAND_IN}\n")
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == ["pre-commit"] and not (ws / ".git" / "hooks" / "pre-commit").exists()


@pytest.mark.macos
@seatbelt
async def test_an_unresolved_repository_fences_the_next_command_instead_of_refusing_it(ws, monkeypatch):
    _git(ws, "init", "-q")
    real = git_config_guard.restore

    def failing(saved, outcome=None):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(git_config_guard, "restore", failing)                  # the check after it can't finish
    await _run("true", ws)
    assert ws in git_config_guard.UNRESOLVED
    result = await _run('echo hello > a.txt; echo hook > .git/hooks/pre-commit; echo exit=$?', ws)
    assert result["stdout"].strip() == "exit=1" and (ws / "a.txt").read_text() == "hello\n"
    assert not (ws / ".git" / "hooks" / "pre-commit").exists() and "couldn't write there" in result["git_config_note"]
    monkeypatch.setattr(git_config_guard, "restore", real)
    assert (await _run("echo ok", ws))["ok"] and git_config_guard.UNRESOLVED == {}
