"""#1266 row 12 (v0.1.66), #1267, under real seatbelt through terminal_exec.run: with the per-command git snapshot and
put-back gone, the kernel still refuses writes to a repository's hooks and config in the sandbox (as Claude Code's
sandbox does); a hook written where the kernel's names don't reach (a bare repository) stays where the command put it
(a named residual, SECURITY.md); under the git_config card a setting that names a program stays as the command set it,
the hooks stay held and what a granted command leaves running is ended; and a config the lift reaches that has a second
name keeps a granted run held wherever it is (`git_config_lift`), as main's guard did, and more (#1267 review 4, B1).
Until v0.1.66 beta.2 the hook was moved into a quarantine folder and the setting put back after the command (HR-1b/1c).

Stand-in names and plain git steps only. Scratch HOME, data folder and TMPDIR come from the suite's fixtures.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from server.services import command_sandbox, terminal_exec

STAND_IN = "zz-stand-in-word"
seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                              reason="seatbelt is macOS-only")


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


async def _run(ws: Path, *commands: tuple[str, bool]) -> list[dict]:
    """`commands` (text, git_config) run in the sandbox in `ws`, in order: their results."""
    return [await terminal_exec.run(text, cwd=ws, sandbox=True, offline=True, timeout_s=60, git_config=git_config)
            for text, git_config in commands]


_GIT_ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "u", "GIT_AUTHOR_EMAIL": "u@x", "GIT_COMMITTER_NAME": "u", "GIT_COMMITTER_EMAIL": "u@x"}


@pytest.mark.macos
@seatbelt
async def test_the_kernel_still_refuses_hooks_and_config_and_a_bare_repositorys_hook_stays(ws):
    hook = f"{STAND_IN}.git/hooks/post-update"
    hook_refused, config_refused, bare = await _run(
        ws,
        ("printf '#!/bin/sh\\n' > app/.git/hooks/pre-commit", False),
        (f"git -C app config core.hooksPath {STAND_IN}", False),
        (f"git init -q --bare {STAND_IN}.git && printf '#!/bin/sh\\necho {STAND_IN}\\n' > {hook}", False))
    assert not hook_refused["ok"] and not (ws / "app" / ".git" / "hooks" / "pre-commit").exists(), hook_refused
    assert not config_refused["ok"] and "hookspath" not in (ws / "app" / ".git" / "config").read_text().lower()
    assert bare["ok"], bare
    assert (ws / hook).read_text() == f"#!/bin/sh\necho {STAND_IN}\n"   # a named residual: left where it was put


@pytest.mark.macos
@seatbelt
async def test_under_the_git_config_card_a_program_setting_stays_as_set_and_the_hooks_stay_held(ws):
    set_it, hook_refused = await _run(ws, (f"git -C app config core.hooksPath {STAND_IN}", True),
                                      ("printf '#!/bin/sh\\n' > app/.git/hooks/pre-commit", True))
    assert set_it["ok"], set_it
    assert f"hookspath = {STAND_IN}" in (ws / "app" / ".git" / "config").read_text().lower()      # nothing put back
    assert "git_config_note" not in set_it
    assert not hook_refused["ok"]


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
    [result] = await _run(ws, ("echo ok", False))
    assert result["ok"]
    assert not [args for args in spawned if any("git" == os.path.basename(str(a)) for a in args[:4])]


@pytest.mark.macos
@seatbelt
async def test_under_the_git_config_card_what_a_command_leaves_running_is_ended(ws):
    """#1267 review finding 1: the lift lasts only while the granted command runs: a child it leaves in its process
    group is ended when it returns."""
    [result] = await _run(ws, (f"(sleep 0.5; git -C app config core.hooksPath {STAND_IN}) >/dev/null 2>&1 &", True))
    assert result["ok"], result
    assert "stopped what this command left running" in result["note"]
    assert "stopped what this command left running" in result["git_config_note"]      # shown on the step
    time.sleep(1.5)                          # past the 0.5 s at which the ended child would have written
    assert "hookspath" not in (ws / "app" / ".git" / "config").read_text().lower()


@pytest.mark.macos
@seatbelt
async def test_worktree_add_in_the_sandbox_still_works(ws):
    """Moved from the deleted test_git_pointers_sandbox_1206.py (W2): `git worktree add` works in the sandbox, and
    nothing is set aside."""
    env = {**_GIT_ENV, "HOME": str(ws)}
    assert subprocess.run(["git", "-C", "app", "commit", "-q", "--allow-empty", "-m", "c0"], cwd=ws, env=env,
                          capture_output=True, timeout=60).returncode == 0
    [result] = await _run(ws, ("git -C app worktree add -q ../wt-in && git -C wt-in status --short", False))
    assert result["ok"], result
    assert subprocess.run(["git", "-C", "wt-in", "commit", "-q", "--allow-empty", "-m", "u"], cwd=ws, env=env,
                          capture_output=True, timeout=60).returncode == 0


def _layout(ws: Path, which: str) -> Path:
    """A config the lift reaches, in a layout that doesn't look like a repository where it is (#1267 review 4, B1)."""
    if which == "submodule without HEAD":
        config = ws / "app" / ".git" / "modules" / "x" / "config"
        config.parent.mkdir(parents=True)
    elif which in ("under HEAD+commondir", "under a bare-looking folder"):
        config = ws / "src" / "repo" / ".git" / "config"
        config.parent.mkdir(parents=True)
        (ws / "src" / "HEAD").write_text("ref: refs/heads/main\n")
        if which == "under HEAD+commondir":
            (ws / "src" / "commondir").write_text(".\n")
        else:
            (ws / "src" / "objects").mkdir()
            (ws / "src" / "refs").mkdir()
    else:
        config = ws / "app" / ".git" / "config"
    config.write_text("[core]\n\tbare = false\n") if not config.exists() else None
    return config


@pytest.mark.macos
@seatbelt
@pytest.mark.parametrize("which", ["work folder's own", "submodule without HEAD", "under HEAD+commondir",
                                   "under a bare-looking folder"])
async def test_a_config_the_lift_reaches_with_a_second_name_keeps_a_granted_run_held(ws, tmp_path, which):
    """#1267 review 4, B1: a write through a config's second name would land in a file outside the work folder. Every
    config the kernel lifts is looked at, not only those of folders that look like repositories (main held the first
    two; the last two it missed or lifted). Once the second name is gone, the same command runs lifted."""
    config = _layout(ws, which)
    outside = tmp_path / f"{STAND_IN}-outside"
    os.link(config, outside)
    before = outside.read_text()
    relative = config.relative_to(ws)
    [held] = await _run(ws, (f"printf '[core]\\n\\tfsmonitor = {STAND_IN}\\n' >> {relative}", True))
    assert not held["ok"] and outside.read_text() == before, held
    assert "a hard link" in held["git_config_note"]
    os.unlink(outside)
    [lifted] = await _run(ws, (f"printf '[core]\\n\\tfsmonitor = {STAND_IN}\\n' >> {relative}", True))
    assert lifted["ok"] and STAND_IN in config.read_text() and "git_config_note" not in lifted, lifted


def _submodule(ws: Path, path: str) -> Path:
    """A submodule added at `path` in app, from a local repository (no network): its git folder's path."""
    env = {**_GIT_ENV, "HOME": str(ws)}
    lib = ws.parent / f"{STAND_IN}-lib"
    for args in (["init", "-q", str(lib)], ["-C", str(lib), "commit", "-q", "--allow-empty", "-m", "c0"],
                 ["-C", "app", "commit", "-q", "--allow-empty", "-m", "c0"],
                 ["-C", "app", "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), path]):
        ran = subprocess.run(["git", *args], cwd=ws, env=env, capture_output=True, text=True, timeout=60)
        assert ran.returncode == 0, ran.stderr
    gitdir = ws / "app" / ".git" / "modules" / path
    assert (gitdir / "HEAD").is_file()
    time.sleep(0.1)
    return gitdir


@pytest.mark.macos
@seatbelt
@pytest.mark.parametrize("capped", [False, True])
async def test_a_submodules_hooks_and_config_are_held_and_its_git_folder_stays_in_place(ws, monkeypatch, capped):
    """#1267 review 6: a submodule one name under `.git/modules` (main's names) has its hooks and config held, and its
    git folder is held in place, as Claude Code's sandbox holds the folders above each name it protects: renamed away
    and back, a hook or config written under the other name would go unseen. With HR-1's walk capped (here after one
    entry) it is held by name instead. A sample hook and a branch named `feature/hooks` or `config` are not held; under
    the card its config is lifted, its hooks stay held and it stays in place."""
    from server.services import run_later
    gitdir = _submodule(ws, "foo")
    if capped:
        monkeypatch.setattr(run_later, "WALK_ENTRIES", 1)
    rel = gitdir.relative_to(ws)
    hook, config, moved, sample, branch, card_config, card_hook, card_moved = await _run(
        ws,
        (f"printf '#!/bin/sh\\n' > {rel}/hooks/post-checkout", False),
        (f"printf '[core]\\n\\tfsmonitor = {STAND_IN}\\n' >> {rel}/config", False),
        (f"mv {rel} {rel}-{STAND_IN}", False),
        (f"printf '#!/bin/sh\\n' > {rel}/hooks/post-checkout.sample", False),
        ("git -C app/foo branch feature/hooks && git -C app/foo branch config", False),
        (f"git -C app/foo config user.name {STAND_IN}-u", True),
        (f"printf '#!/bin/sh\\n' > {rel}/hooks/post-checkout", True),
        (f"mv {rel} {rel}-{STAND_IN}", True))
    assert not hook["ok"] and not (gitdir / "hooks" / "post-checkout").exists(), hook
    assert not config["ok"] and "fsmonitor" not in (gitdir / "config").read_text(), config
    assert not moved["ok"] and gitdir.is_dir(), moved
    assert sample["ok"] is not capped, sample           # a capped walk drops the sample exemption, as on main
    assert branch["ok"] and (gitdir / "refs" / "heads" / "feature" / "hooks").is_file(), branch
    assert card_config["ok"] and f"name = {STAND_IN}-u" in (gitdir / "config").read_text(), card_config
    assert not card_hook["ok"] and not (gitdir / "hooks" / "post-checkout").exists(), card_hook
    assert not card_moved["ok"] and gitdir.is_dir(), card_moved


@pytest.mark.macos
@seatbelt
async def test_a_submodules_worktree_config_is_held_and_lifted_by_the_card(ws):
    """#1267 review 7: `git sparse-checkout` in a submodule sets extensions.worktreeConfig, and git then reads the
    submodule's `config.worktree` (a `core.fsmonitor` there runs on a plain `git status` outside the sandbox). It is
    held as the submodule's config is, and lifted by the card."""
    gitdir = _submodule(ws, "foo")
    env = {**_GIT_ENV, "HOME": str(ws)}
    ran = subprocess.run(["git", "-C", "app/foo", "sparse-checkout", "set", "--no-cone", "/*"], cwd=ws, env=env,
                         capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0 and (gitdir / "config.worktree").is_file(), ran.stderr
    time.sleep(0.1)
    rel = gitdir.relative_to(ws)
    refused, lifted = await _run(ws, (f"printf '[core]\\n\\tfsmonitor = {STAND_IN}\\n' >> {rel}/config.worktree", False),
                                 (f"git -C app/foo config --worktree user.name {STAND_IN}-u", True))
    assert not refused["ok"] and "fsmonitor" not in (gitdir / "config.worktree").read_text(), refused
    assert lifted["ok"] and f"{STAND_IN}-u" in (gitdir / "config.worktree").read_text(), lifted


@pytest.mark.macos
@seatbelt
async def test_a_submodule_under_a_folder_is_a_named_residual(ws):
    """#1267 review 6: `git submodule add <url> libs/foo` keeps the git folder at `.git/modules/libs/foo`, deeper than
    the names reach (as in Claude Code's sandbox, which names no `.git/modules` at all): a hook written there stays
    where it was put (SECURITY.md, named residual). Until v0.1.66 beta.2 the per-command put-back removed it."""
    gitdir = _submodule(ws, "libs/foo")
    [hook] = await _run(ws, (f"printf '#!/bin/sh\\n' > {gitdir.relative_to(ws)}/hooks/post-checkout", False))
    assert hook["ok"] and (gitdir / "hooks" / "post-checkout").is_file(), hook


@pytest.mark.macos
@seatbelt
async def test_under_the_card_a_private_folder_in_the_work_folder_keeps_its_configs_held(ws, monkeypatch):
    """#1267 review 5: `git_config_lift` doesn't look in a private folder (here ~/Music, a link into the work folder),
    so the profile keeps the config names held there under the card, also when HR-1's walk stopped before it (here
    after 1 entry) and so never held its names itself; and holds it in place, so a rename can't leave both (review 6)."""
    from server.services import run_later
    home = ws.parent / "home"
    music = ws / "media" / "Music"
    (music / "r" / ".git").mkdir(parents=True)
    config = music / "r" / ".git" / "config"
    config.write_text("[core]\n\tbare = false\n")
    home.mkdir()
    (home / "Music").symlink_to(music)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(run_later, "WALK_ENTRIES", 1)
    held, moved, lifted = await _run(
        ws, (f"printf '[core]\\n\\tfsmonitor = {STAND_IN}\\n' >> media/Music/r/.git/config", True),
        (f"mv media/Music media/{STAND_IN}", True),                  # review 6: held in place under the card
        (f"git -C app config user.name {STAND_IN}", True))
    assert not held["ok"] and STAND_IN not in config.read_text(), held
    assert not moved["ok"] and music.is_dir(), moved
    assert lifted["ok"], lifted                                    # elsewhere in the work folder the card applies
