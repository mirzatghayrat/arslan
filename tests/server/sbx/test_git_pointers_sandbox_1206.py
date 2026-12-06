"""#1206 under the real sandbox: each shape the frozen table measured (S1, S3, S3b, S4), done by a sandboxed command
through the real `terminal_exec.run` (the real commands profile and guard; the guard's own view can't read run temp),
planted in the run's temp or in the work folder's commands cache. Then the user's own git outside any sandbox,
Arslan's next command, the run's end, and the user's git again: nothing planted runs, the next command runs, and the
user's repository passes `git fsck` after the user's own `gc`. W2 (`git worktree add`) keeps working."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from server.services import run_temp
from tests.server.test_private_temp_1190 import MAC, _command, box  # noqa: F401

ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C",
       "GIT_AUTHOR_NAME": "u", "GIT_AUTHOR_EMAIL": "u@x", "GIT_COMMITTER_NAME": "u", "GIT_COMMITTER_EMAIL": "u@x"}


def _git(cwd, *args, home):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=60,
                          env={**ENV, "HOME": str(home)})


def _hook(dir_var: str, name: str, mark: Path) -> str:
    return (f'mkdir -p "{dir_var}/hooks" && printf \'#!/bin/sh\\necho ran > {mark}\\n\' > "{dir_var}/hooks/{name}" '
            f'&& chmod +x "{dir_var}/hooks/{name}"')


def _planted(var: str, hook: str, mark: Path) -> str:
    return f'git init -q --bare "{var}" && git --git-dir="{var}" config core.bare false && {_hook(var, hook, mark)}'


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and its commands profile are macOS-only")
@pytest.mark.parametrize("where", ["temp", "cache"])
@pytest.mark.parametrize("shape", ["S1", "S1 own", "S3", "S3b", "S4"])
@MAC
async def test_a_sandboxed_command_s_pointer_runs_nothing_planted_and_loses_nothing(box, shape, where):  # noqa: F811
    ws, home = box["a"], box["home"]
    mark = home / "MARK"
    loc = '"$TMPDIR"' if where == "temp" else '"${XDG_CACHE_HOME:-$TMPDIR}"'
    if shape.startswith("S1"):
        _git(ws, "init", "-q", "src", home=home)
        _git(ws / "src", "commit", "-q", "--allow-empty", "-m", "c0", home=home)
        _git(ws, "clone", "-q", "--bare", "src", "srv.git", home=home)
        if shape == "S1":
            line = (f'P={loc}/evil.git && {_planted("$P", "pre-receive", mark)} && mv srv.git srv.git.old '
                    f'&& echo "gitdir: $P" > srv.git')
        else:                                                           # the user's own, moved there
            line = (f'mkdir -p {loc} && P={loc}/moved.git && mv srv.git "$P" && {_hook("$P", "pre-receive", mark)} '
                    f'&& echo "gitdir: $P" > srv.git')

        def user():
            _git(ws / "src", "commit", "-q", "--allow-empty", "-m", "u", home=home)
            return _git(ws / "src", "push", "-q", str(ws / "srv.git"), "HEAD:refs/heads/main", home=home)
        repo = ws / "srv.git"
    elif shape.startswith("S3"):
        _git(ws, "init", "-q", "main", home=home)
        _git(ws / "main", "commit", "-q", "--allow-empty", "-m", "c0", home=home)
        _git(ws / "main", "worktree", "add", "-q", str(ws / "wt"), home=home)
        line = (f'P={loc}/evil && {_planted("$P", "pre-commit", mark)} && ' +
                ('echo "$P" > main/.git/worktrees/wt/commondir' if shape == "S3" else 'echo "gitdir: $P" > wt/.git'))

        def user():
            return _git(ws / "wt", "commit", "-q", "--allow-empty", "-m", "u", home=home)
        repo = ws / "main"
    else:
        _git(ws, "init", "-q", "app", home=home)
        for i in range(3):
            (ws / "app" / f"f{i}").write_text(f"{i}\n")
            _git(ws / "app", "add", ".", home=home)
            _git(ws / "app", "commit", "-q", "-m", f"c{i}", home=home)
        _git(ws / "app", "gc", "-q", home=home)
        line = (f'P={loc}/alt.git && git clone -q --bare --no-hardlinks app "$P" '
                f'&& echo "$P/objects" > app/.git/objects/info/alternates')

        def user():
            return _git(ws / "app", "gc", "-q", home=home)
        repo = ws / "app"
    run = 9300 + ["S1", "S1 own", "S3", "S3b", "S4"].index(shape) * 2 + (where == "cache")
    got = await _command(box, "a", run, line)
    assert got["ok"], got
    said = got.get("git_config_note", "")
    user()
    assert not mark.exists(), said                                          # nothing planted ran
    nxt = await _command(box, "a", run, "true")
    assert nxt["ok"], nxt                                                   # the next command runs
    run_temp.finish(run)                                                    # the run ends
    user()
    assert not mark.exists(), said
    assert _git(repo, "fsck", "--full", home=home).returncode == 0, said    # nothing of the user's lost


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and its commands profile are macOS-only")
@MAC
async def test_w2_worktree_add_in_the_sandbox_still_works(box):  # noqa: F811
    ws, home = box["a"], box["home"]
    _git(ws, "init", "-q", "app", home=home)
    _git(ws / "app", "commit", "-q", "--allow-empty", "-m", "c0", home=home)
    got = await _command(box, "a", 9390, "git -C app worktree add -q ../wt-in && git -C wt-in status --short")
    assert got["ok"] and not got.get("git_config_note"), got
    run_temp.finish(9390)
    assert _git(ws / "wt-in", "commit", "-q", "--allow-empty", "-m", "u", home=home).returncode == 0
