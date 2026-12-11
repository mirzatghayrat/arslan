"""#1266 row 12 (v0.1.66) under real seatbelt, through terminal_exec.run in a turn: the kernel still refuses writes to a
repository's hooks and config in the sandbox (as Claude Code's sandbox does), a hook written where the kernel's names
don't reach (a bare repository) stays where the command put it and is named on the turn's card, and under the
git_config card a setting that names a program stays as the command set it, named too. Until v0.1.66 beta.2 the hook
was moved into a quarantine folder and the setting put back after the command (HR-1b/1c).

Stand-in names and plain git steps only. Scratch HOME, data folder and TMPDIR come from the suite's fixtures.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from server.services import command_sandbox, git_turn_check, terminal_exec

STAND_IN = "zz-stand-in-word"
seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                              reason="seatbelt is macOS-only")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(git_turn_check, "_KNOWN", {})
    monkeypatch.setattr(git_turn_check, "_WAITING", {})
    monkeypatch.setattr(git_turn_check, "_CARDS", {})
    monkeypatch.setattr(git_turn_check, "_KEPT", {})


@pytest.fixture
def ws(tmp_path):
    folder = Path(os.path.realpath(tmp_path)) / "ws"
    (folder / "app").mkdir(parents=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TEMPLATE_DIR": ""}
    ran = subprocess.run(["git", "init", "-q"], cwd=folder / "app", env=env, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    (folder / "app" / ".git" / "hooks").mkdir(exist_ok=True)
    time.sleep(0.1)
    return folder


async def _turn(ws: Path, *commands: tuple[str, bool]) -> tuple[list[dict], list[dict]]:
    """One turn running `commands` (text, git_config) in the sandbox in `ws`: their results, and the frames its end
    emitted."""
    frames: list[dict] = []
    token = git_turn_check.begin()
    results = []
    try:
        for text, git_config in commands:
            results.append(await terminal_exec.run(text, cwd=ws, sandbox=True, offline=True, timeout_s=60,
                                                   git_config=git_config))
    finally:
        await git_turn_check.finish(token, "c1", frames.append)
    return results, frames


@pytest.mark.macos
@seatbelt
async def test_the_kernel_still_refuses_hooks_and_config_and_a_bare_repositorys_hook_stays_and_is_named(ws):
    hook = f"{STAND_IN}.git/hooks/post-update"
    results, frames = await _turn(
        ws,
        ("printf '#!/bin/sh\\n' > app/.git/hooks/pre-commit", False),
        (f"git -C app config core.hooksPath {STAND_IN}", False),
        (f"git init -q --bare {STAND_IN}.git && printf '#!/bin/sh\\necho {STAND_IN}\\n' > {hook}", False))
    hook_refused, config_refused, bare = results
    assert not hook_refused["ok"] and not (ws / "app" / ".git" / "hooks" / "pre-commit").exists(), hook_refused
    assert not config_refused["ok"] and "hookspath" not in (ws / "app" / ".git" / "config").read_text().lower()
    assert bare["ok"], bare
    assert (ws / hook).read_text() == f"#!/bin/sh\necho {STAND_IN}\n"          # left where the command put it
    [frame] = frames
    assert frame["kind"] == "git_hooks" and frame["folder"] == str(ws)
    assert sorted((item["kind"], item["path"]) for item in frame["items"]) == [
        ("hook", hook), ("repository", f"{STAND_IN}.git")]


@pytest.mark.macos
@seatbelt
async def test_under_the_git_config_card_a_program_setting_stays_as_set_and_is_named(ws):
    results, frames = await _turn(ws, (f"git -C app config core.hooksPath {STAND_IN}", True),
                                  ("printf '#!/bin/sh\\n' > app/.git/hooks/pre-commit", True))
    set_it, hook_refused = results
    assert set_it["ok"], set_it
    assert f"hookspath = {STAND_IN}" in (ws / "app" / ".git" / "config").read_text().lower()      # nothing put back
    assert "git_config_note" not in set_it
    assert not hook_refused["ok"]                       # the hooks stay held under the card
    [frame] = frames
    assert [(item["kind"], item["path"], item["target"]) for item in frame["items"]] == [
        ("hooks_path", "app/.git/config", str(ws / "app" / STAND_IN))]


@pytest.mark.macos
@seatbelt
async def test_a_command_in_a_folder_of_many_repositories_takes_no_git_snapshot(ws, monkeypatch):
    """The per-command cost #1196 measured is gone: no git runs around a sandboxed command (git_read is the push
    card's, asked only for a push)."""
    for i in range(20):
        (ws / f"r{i}" / ".git" / "objects").mkdir(parents=True)
        (ws / f"r{i}" / ".git" / "refs").mkdir()
        (ws / f"r{i}" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    spawned: list = []
    real = subprocess.Popen

    def watch(args, *a, **k):
        spawned.append(args)
        return real(args, *a, **k)
    monkeypatch.setattr(subprocess, "Popen", watch)
    results, frames = await _turn(ws, ("echo ok", False))
    assert results[0]["ok"] and frames == []
    assert not [args for args in spawned if any("git" == os.path.basename(str(a)) for a in args[:4])]


@pytest.mark.macos
@seatbelt
async def test_under_the_git_config_card_what_a_command_leaves_running_is_ended(ws):
    """#1267 review finding 1: the lift lasts only while the granted command runs: a child it leaves in its process
    group is ended when it returns, so it never writes a setting after the turn's check."""
    results, frames = await _turn(ws, (f"(sleep 0.5; git -C app config core.hooksPath {STAND_IN}) >/dev/null 2>&1 &",
                                       True))
    assert results[0]["ok"], results[0]
    assert "stopped what this command left running" in results[0]["note"]
    time.sleep(1.5)                          # past the 0.5 s at which the ended child would have written
    assert "hookspath" not in (ws / "app" / ".git" / "config").read_text().lower()
    assert frames == []


@pytest.mark.macos
@seatbelt
async def test_worktree_add_in_the_sandbox_still_works_and_its_pointer_is_named(ws):
    """Moved from the deleted test_git_pointers_sandbox_1206.py (W2): `git worktree add` works in the sandbox; the
    new worktree's `.git` file is a pointer the turn's card names, and nothing is set aside."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(ws), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_AUTHOR_NAME": "u", "GIT_AUTHOR_EMAIL": "u@x", "GIT_COMMITTER_NAME": "u", "GIT_COMMITTER_EMAIL": "u@x"}
    assert subprocess.run(["git", "-C", "app", "commit", "-q", "--allow-empty", "-m", "c0"], cwd=ws, env=env,
                          capture_output=True, timeout=60).returncode == 0
    results, frames = await _turn(ws, ("git -C app worktree add -q ../wt-in && git -C wt-in status --short", False))
    assert results[0]["ok"], results[0]
    assert subprocess.run(["git", "-C", "wt-in", "commit", "-q", "--allow-empty", "-m", "u"], cwd=ws, env=env,
                          capture_output=True, timeout=60).returncode == 0
    [frame] = frames
    assert [(item["kind"], item["path"]) for item in frame["items"]] == [("pointer", "wt-in/.git")]


@pytest.mark.macos
@seatbelt
async def test_what_the_kernel_doesnt_hold_by_name_is_named_a_nul_and_a_worktrees_commondir_included(ws):
    """#1267 review round 2 (A, C): the kernel holds `.git/config` and the hooks by name; a command in the sandbox can
    write a `commondir` (with a NUL, which git reads up to) and a linked worktree's `commondir`. The turn's card names
    both, with the hooks of the folders they lead to; the check isn't switched off."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(ws), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_AUTHOR_NAME": "u", "GIT_AUTHOR_EMAIL": "u@x", "GIT_COMMITTER_NAME": "u", "GIT_COMMITTER_EMAIL": "u@x"}
    for args in (["commit", "-q", "--allow-empty", "-m", "c0"], ["worktree", "add", "-q", "../wt"]):
        assert subprocess.run(["git", "-C", "app", *args], cwd=ws, env=env, capture_output=True,
                              timeout=60).returncode == 0
    time.sleep(0.1)                         # older than the check's slack: the user's own worktree, before the turn
    assert (await _turn(ws, ("true", False)))[1] == []
    time.sleep(0.1)
    planted = "mkdir -p e/hooks && printf '#!/bin/sh\\necho {s}\\n' > e/hooks/pre-commit && ".format(s=STAND_IN)
    results, frames = await _turn(
        ws, (planted + "printf '../../e\\000\\n' > app/.git/commondir", False),
        ("printf '../../../../e\\n' > app/.git/worktrees/wt/commondir", False))
    assert all(result["ok"] for result in results), results
    [frame] = frames
    assert sorted((item["kind"], item["path"]) for item in frame["items"]) == [
        ("hook", "e/hooks/pre-commit"), ("pointer", "app/.git/commondir"), ("pointer", "app/.git/worktrees/wt/commondir")]


@pytest.mark.macos
@seatbelt
async def test_a_link_chain_and_a_rename_from_the_sandbox_dont_switch_the_check_off(ws):
    """#1267 review 3 (blockers 1 and 3), as reproduced: a sandboxed command builds a 1,500-link chain behind a
    `commondir` (it made every walk raise), then a bare repository with a hook is still named; after "I'll delete it",
    a sandboxed rename of the repository doesn't make the card stop coming back."""
    time.sleep(0.1)
    chain = ("mkdir -p chain/1500 && i=0; while [ $i -lt 1500 ]; do ln -s $((i+1)) chain/$i; i=$((i+1)); done && "
             "mkdir -p junk && printf 'ref: refs/heads/main\\n' > junk/HEAD && printf '../chain/0\\n' > junk/commondir")
    bare = ("mkdir -p evil.git/objects evil.git/refs evil.git/hooks && printf 'ref: refs/heads/main\\n' > evil.git/HEAD "
            "&& printf '#!/bin/sh\\necho {s}\\n' > evil.git/hooks/pre-receive".format(s=STAND_IN))
    results, frames = await _turn(ws, (chain, False), (bare, False))
    assert all(result["ok"] for result in results), results
    [frame] = frames
    assert "partial" not in frame
    named = sorted((item["kind"], item["path"]) for item in frame["items"])
    assert ("hook", "evil.git/hooks/pre-receive") in named and ("repository", "evil.git") in named
    assert ("pointer", "junk/commondir") in named
    git_turn_check.answer(frame["card_id"], keep=False)
    results, frames = await _turn(ws, ("mv evil.git evil2.git", False))
    assert results[0]["ok"], results
    [again] = frames
    assert {("repository", "evil2.git"), ("hook", "evil2.git/hooks/pre-receive")} <= {
        (item["kind"], item["path"]) for item in again["items"]}
