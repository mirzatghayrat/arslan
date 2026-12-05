"""#1187 (the v5 table): every git config is read and put back through its folder held since the snapshot, or opened
with no link in any component at the put-back; never by path. A swap of the repository for a link to ~/.ssh, at any
moment, writes nothing there. A pointer that can't be undone leaves no hook-named entry that runs. Real git; a scratch
home and data folder; the swaps are RENAME_SWAP, as a leftover process would make them."""
from __future__ import annotations

import ctypes
import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import git_config_guard as g
from tests.server.test_quarantine_r2_1161 import _git, _plant, _runs, home  # noqa: F401  (the scratch home)

pytestmark = [pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")]
SSH = "Host *\n  IdentitiesOnly yes\n"


def _swap(a: Path, b: Path) -> None:
    if ctypes.CDLL(None, use_errno=True).renamex_np(os.fsencode(a), os.fsencode(b), 0x2) != 0:    # RENAME_SWAP
        raise OSError(ctypes.get_errno(), "swap")


def _bare(root: Path) -> tuple[Path, Path]:
    """A work folder with the user's bare repository, and `srv.git.alt`, a link to ~/.ssh (holding a config)."""
    (root / ".ssh" / "config").write_text(SSH)
    ws = root / "ws"
    ws.mkdir()
    _git(ws, "init", "-q", "--bare", "--template=", "srv.git")
    (ws / "srv.git.alt").symlink_to(root / ".ssh")
    return ws, ws / "srv.git"


def _swapped_during(monkeypatch, name: str, ws: Path, *, back: bool = True) -> list:
    """`git_config_guard.<name>` runs with srv.git swapped for the link to ~/.ssh (and swapped back after, unless not
    `back`): the leftover's swap, landed in that call."""
    real, fired = getattr(g, name), []

    def swapped(*a, **k):
        if not fired and any(isinstance(x, Path) and "srv.git" in str(x) for x in a):
            fired.append(True)
            _swap(ws / "srv.git", ws / "srv.git.alt")
            try:
                return real(*a, **k)
            finally:
                if back:
                    _swap(ws / "srv.git", ws / "srv.git.alt")
        return real(*a, **k)
    monkeypatch.setattr(g, name, swapped)
    return fired


@pytest.mark.macos
@pytest.mark.parametrize("when", ["the snapshot's read", "the put-back's write"])
def test_a_swap_at_any_moment_writes_nothing_through_the_link(home, monkeypatch, when):  # noqa: F811
    """Properties 1 and the put-back: the config is read and written through the folder held since the snapshot, so a
    swap landed in either call reaches neither ~/.ssh's file (main wrote it, and at the snapshot's read took it as
    srv.git's config) nor anything else; the setting the command added is gone from the real config."""
    ws, srv = _bare(home)
    before = (srv / "config").read_bytes()
    fired = _swapped_during(monkeypatch, "_read_in" if when == "the snapshot's read" else "_replace", ws)
    saved = g.snapshot(ws, grant=False, view=True)
    _git(srv, "config", "core.hooksPath", "../evilhooks")
    _plant(ws / "evilhooks", "update", home / "RAN")
    outcome = g.restore(saved)
    assert fired and (home / ".ssh" / "config").read_text() == SSH
    assert (srv / "config").read_bytes() == before and outcome.reverted == ["core.hookspath"], outcome.message()
    assert not _runs(srv, "update", home / "RAN") and (ws / "evilhooks" / "update").exists()   # undone: nothing moves


@pytest.mark.macos
def test_a_swap_left_in_place_is_never_said_as_put_back(home, monkeypatch):  # noqa: F811
    """Property 2: the swap stays after the command. The put-back lands in the held folder (~/.ssh untouched), but git
    by path now reads the link, so the outcome isn't "put back": the repository waits, with the way out."""
    ws, srv = _bare(home)
    saved = g.snapshot(ws, grant=False, view=True)
    _git(srv, "config", "core.hooksPath", "../evilhooks")
    _swapped_during(monkeypatch, "_replace", ws, back=False)
    outcome = g.restore(saved)
    assert (home / ".ssh" / "config").read_text() == SSH and outcome.reverted == []
    assert outcome.unresolved.get(Path(os.path.realpath(ws)) / "srv.git") == g.LEFT_RUNNING, outcome.unresolved
    _swap(ws / "srv.git", ws / "srv.git.alt")
    assert _git(srv, "config", "--get", "core.hooksPath", check=False).stdout == ""      # the real config: put back


@pytest.mark.macos
@pytest.mark.parametrize("folder", ["tools", "app/scripts"])
def test_unheld_a_pointer_that_cant_be_undone_leaves_no_hook_named_entry(home, monkeypatch, folder):  # noqa: F811
    """Rule 2 and rule 3: past the cap (nothing held), the folder is opened at the put-back with no link in any
    component; swapped for a link then, nothing is written, the repository waits, and in the folder the pointer still
    reaches every hook-named entry goes (here the user's own `pre-commit`, named with where it went); other names
    stay. CONTROL: held, the setting is put back and nothing in that folder moves."""
    for held in (False, True):
        monkeypatch.setattr(g, "_HOLD_EACH", 32 if held else 0)
        ws, srv = _bare(home)
        _plant(ws / folder, "pre-commit", home / "RAN")
        (ws / folder / "build.sh").write_text("#!/bin/sh\n")
        saved = g.snapshot(ws, grant=False, view=True)
        _git(srv, "config", "core.hooksPath", str(ws / folder))
        _swapped_during(monkeypatch, "_write", ws)
        outcome = g.restore(saved)
        assert (home / ".ssh" / "config").read_text() == SSH
        assert (ws / folder / "build.sh").exists() and not _runs(srv, "pre-commit", home / "RAN")
        if held:
            assert (ws / folder / "pre-commit").exists() and not outcome.unresolved, outcome.message()
        else:
            said = outcome.message()
            assert len(outcome.by_name) == 1 and outcome.by_name[0].startswith(str(ws / folder / "pre-commit"))
            assert "if one is yours, move it back" in said and Path(os.path.realpath(srv)) in outcome.unresolved
        monkeypatch.undo()
        subprocess.run(["/bin/rm", "-rf", str(ws)], check=True)
        monkeypatch.setenv("HOME", str(home))


@pytest.mark.macos
def test_a_full_disk_leaves_the_setting_and_the_repository_waits_as_on_main(home, monkeypatch):  # noqa: F811
    """Point 5, ENOSPC (a seam: the temp can't be written): never written in place (a kill between the truncate and
    the write would leave the config empty). As on main, the setting stays, the repository waits, named, and its
    config is the command's bytes, whole; nothing through a link."""
    ws, srv = _bare(home)
    saved = g.snapshot(ws, grant=False, view=True)
    _git(srv, "config", "core.hooksPath", "../evilhooks")
    after = (srv / "config").read_bytes()
    real_open = os.open

    def full(path, flags, *a, **k):
        if str(path).startswith(".arslan-config-"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(path, flags, *a, **k)
    monkeypatch.setattr(g.os, "open", full)
    outcome = g.restore(saved)
    monkeypatch.undo()
    assert outcome.held and Path(os.path.realpath(ws)) / "srv.git" in outcome.unresolved
    assert (srv / "config").read_bytes() == after and (home / ".ssh" / "config").read_text() == SSH


@pytest.mark.macos
def test_the_held_folders_reach_no_command_and_are_released_on_every_exit(home, monkeypatch):  # noqa: F811
    """Properties 4 and 5: held O_CLOEXEC, so a child (a command, in or out of the sandbox) sees none of them; closed
    on a normal end and on an exception in the check, and the count across the process comes back to where it was."""
    ws, _srv = _bare(home)
    for n in range(3):
        _git(ws, "init", "-q", "--bare", "--template=", f"more{n}.git")
    monkeypatch.setattr(g, "_HOLDING", [0])
    start, opened = g._HOLDING[0], len(os.listdir("/dev/fd"))
    saved = g.snapshot(ws, grant=False, view=True)
    assert len(saved.held) == 4 and g._HOLDING[0] == start + 4
    listed = subprocess.run(["/bin/ls", "/dev/fd"], capture_output=True, text=True).stdout.split()
    assert not set(map(str, saved.held.values())) & set(listed), (saved.held, listed)
    g.restore(saved)
    assert g._HOLDING[0] == start and len(os.listdir("/dev/fd")) == opened and not saved.held
    saved = g.snapshot(ws, grant=False, view=True)
    monkeypatch.setattr(g, "_check_hooks", lambda *a: (_ for _ in ()).throw(OSError(5, "stand-in")))
    g.restore(saved)
    assert g._HOLDING[0] == start and len(os.listdir("/dev/fd")) == opened


@pytest.mark.macos
def test_past_the_caps_a_repository_is_unheld_and_still_never_written_through_a_link(home, monkeypatch):  # noqa: F811
    """The cap: 32 per snapshot and 64 in the process. Used up (here by another snapshot), the work folder's own
    repository is unheld, and a swap at its put-back still writes nothing through the link."""
    monkeypatch.setattr(g, "_HOLD_ALL", 1)
    monkeypatch.setattr(g, "_HOLDING", [0])          # this process's count, whatever other tests left held
    ws, srv = _bare(home)
    other = home / "other"
    other.mkdir()
    _git(other, "init", "-q", "--bare", "--template=", "o.git")
    first = g.snapshot(other, grant=False, view=True)
    saved = g.snapshot(ws, grant=False, view=True)
    assert len(first.held) == 1 and not saved.held
    _git(srv, "config", "core.hooksPath", "../evilhooks")
    _swapped_during(monkeypatch, "_write", ws)
    outcome = g.restore(saved)
    g.release(first)
    assert (home / ".ssh" / "config").read_text() == SSH and Path(os.path.realpath(srv)) in outcome.unresolved


def test_the_hook_names_are_git_s_own():
    """Point 1: every listed name is one the git found accepts (`git hook run --ignore-missing`; it refuses an unknown
    one), and every name in that git's githooks(5) is listed, so this fails the day git adds a hook."""
    git = g._git_binary()
    if not git:
        pytest.skip("no git here")
    scratch = subprocess.run([git, "init", "-q", "/tmp/arslan-hook-names-check"], capture_output=True)
    if scratch.returncode:
        pytest.skip("can't make a scratch repository")
    try:
        unknown = subprocess.run([git, "-C", "/tmp/arslan-hook-names-check", "hook", "run", "--ignore-missing",
                                  "not-a-hook"], capture_output=True, text=True)
        if "unknown hook" not in unknown.stderr:
            pytest.skip("this git doesn't check hook names")
        for name in sorted(g.HOOK_NAMES):
            done = subprocess.run([git, "-C", "/tmp/arslan-hook-names-check", "hook", "run", "--ignore-missing", name],
                                  capture_output=True, text=True)
            assert done.returncode == 0, (name, done.stderr)
    finally:
        subprocess.run(["/bin/rm", "-rf", "/tmp/arslan-hook-names-check"])
    pages = [Path(git).resolve().parents[1] / "share" / "man" / "man5" / "githooks.5",
             Path("/Library/Developer/CommandLineTools/usr/share/man/man5/githooks.5")]
    page = next((p for p in pages if p.exists()), None)
    if page is None:
        pytest.skip("no githooks(5) beside this git")
    text = subprocess.run(["/usr/bin/man", str(page)], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "MANPAGER": "cat", "MANWIDTH": "100"}).stdout
    section = text.split("HOOKS", 1)[-1].split("ENVIRONMENT", 1)[0].split("SEE ALSO", 1)[0]
    import re
    named = set(re.findall(r"^\s{3}([a-z][a-z0-9-]+)\s*$", re.sub(r".\x08", "", section), re.MULTILINE))
    assert named and named <= g.HOOK_NAMES, named - g.HOOK_NAMES


@pytest.mark.macos
async def test_a_stop_during_the_snapshot_releases_what_it_holds(home, monkeypatch):  # noqa: F811
    """The audit's P2: a stop that lands while the snapshot runs (in its thread) used to leave what it held held for
    the rest of the process; after two such stops every later command was past the caps. Now it is released when the
    snapshot finishes."""
    import asyncio
    import time
    from server.services import terminal_exec
    monkeypatch.setattr(g, "_HOLDING", [0])
    ws, _srv = _bare(home)
    for n in range(5):
        _git(ws, "init", "-q", "--bare", "--template=", f"more{n}.git")
    real = g.snapshot

    def slow(*a, **k):
        time.sleep(0.4)
        return real(*a, **k)
    monkeypatch.setattr(g, "snapshot", slow)
    for _ in range(2):
        task = asyncio.ensure_future(terminal_exec._snapshot(ws, [], grant=False, view=True))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(1.0)                       # the thread finishes its snapshot, then lets go of it
        assert g._HOLDING[0] == 0


@pytest.mark.macos
def test_past_the_cap_a_git_folder_replaced_by_a_file_is_said(home, monkeypatch):  # noqa: F811
    """The audit's P3: past the cap the folder is opened at the put-back; a `.git` replaced by a plain file there
    (ENOTDIR, on macOS too) must not read as "nothing to say": the repository is named."""
    monkeypatch.setattr(g, "_HOLD_EACH", 0)
    ws = home / "ws"
    repo = ws / "r"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "--template=")
    saved = g.snapshot(ws, grant=False, view=True)
    _git(repo, "config", "core.hooksPath", "../evilhooks")
    os.rename(repo / ".git", ws / "aside.git")
    (repo / ".git").write_text("gitdir: ../aside.git\n")
    outcome = g.restore(saved)
    said = outcome.message()
    assert said and ("r/.git" in said or str(repo) in said or outcome.unresolved), (said, outcome)
