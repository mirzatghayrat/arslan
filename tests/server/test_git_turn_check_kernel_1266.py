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
