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
import time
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
    # #1206: the link at the repository's name is set aside (~/.ssh untouched) and the repository, found by identity,
    # moved back to its name; it still waits for the process left running.
    assert not (ws / "srv.git").is_symlink() and not (ws / "srv.git.alt").exists() and outcome.moved_back
    assert (home / ".ssh" / "config").read_text() == SSH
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
@pytest.mark.parametrize("held", [False, True])
def test_a_git_folder_replaced_by_a_file_is_said_and_put_back_where_git_reads(home, monkeypatch, held):  # noqa: F811
    """The audit's P3: a `.git` folder replaced by a plain file (`gitdir: ../aside.git`) after the command set
    core.hooksPath. Past the cap the folder is opened at the put-back and gets ENOTDIR (on macOS too), which must not
    read as "nothing to say": held or not, the setting is put back where git now reads it, and the step says both
    that and that git's metadata moved."""
    monkeypatch.setattr(g, "_HOLD_EACH", 32 if held else 0)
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
    # #1206 (rule b): the `.git` file is set aside and the git folder moved back to its name, where git reads it.
    assert outcome.reverted == ["core.hookspath"] and outcome.moved == [] and outcome.moved_back, said
    assert "put back git settings" in said and "moved these repository folders back" in said
    assert (repo / ".git").is_dir() and not (ws / "aside.git").exists() and not outcome.unresolved, said
    assert _git(repo, "config", "--get", "core.hooksPath", check=False).stdout == ""


@pytest.mark.macos
def test_a_stop_whose_loop_ends_with_it_still_releases_what_the_snapshot_holds(home, monkeypatch):  # noqa: F811
    """The audit's P2, as measured on the Mac: the stop ends the loop too (`asyncio.run` cancels what is left, the
    snapshot's own wait included). The thread still finishes its snapshot; what it holds is released then, so after
    three such stops nothing is held and a later snapshot holds again."""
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

    async def stopped():
        task = asyncio.ensure_future(terminal_exec._snapshot(ws, [], grant=False, view=True))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    for _ in range(3):
        asyncio.run(stopped())
        time.sleep(1.0)
        assert g._HOLDING[0] == 0
    monkeypatch.setattr(g, "snapshot", real)
    later = g.snapshot(ws, grant=False, view=True)
    assert len(later.held) == 6
    g.release(later)


@pytest.mark.macos
async def test_a_stop_after_the_snapshot_was_handed_over_still_releases_it(home, monkeypatch):  # noqa: F811
    """The audit's P2, the narrow order: the thread finished and handed its snapshot over, and the stop lands before
    the wait resumes. The stop's side releases it."""
    import asyncio
    from server.services import terminal_exec
    monkeypatch.setattr(g, "_HOLDING", [0])
    ws, _srv = _bare(home)

    async def finished_then_stopped(work):
        work()                                         # the thread's whole run, its snapshot handed over
        raise asyncio.CancelledError
    monkeypatch.setattr(asyncio, "to_thread", finished_then_stopped)
    with pytest.raises(asyncio.CancelledError):
        await terminal_exec._snapshot(ws, [], grant=False, view=True)
    assert g._HOLDING[0] == 0


# ── round 2: the four rows worse than main, and the mutants that survived ──────────────────────────────────────────

@pytest.mark.macos
def test_a_work_folder_inside_a_closed_folder_still_has_its_hooks_moved(home):  # noqa: F811
    """R1: with Desktop, Documents and Downloads off, the work folder `~/Documents/proj` is opened to the run, so a
    hook a command plants in its own repository is moved, as on main; never called "closed" and left to run."""
    docs = home / "Documents"
    ws = docs / "proj"
    ws.mkdir(parents=True)
    _git(ws, "init", "-q", "--bare", "--template=", "srv.git")
    saved = g.snapshot(ws, (docs, home / "Downloads"), grant=False, view=True)
    hook = _plant(ws / "srv.git" / "hooks", "update", home / "RAN")
    outcome = g.restore(saved)
    assert not hook.exists() and outcome.quarantined and outcome.closed == [], outcome.message()
    assert not outcome.unresolved and not _runs(ws / "srv.git", "update", home / "RAN")


@pytest.mark.macos
@pytest.mark.parametrize("key", ["core.fsmonitor", "user.name"])
def test_an_include_git_doesnt_read_yet_is_judged_when_the_command_writes_it(home, key):  # noqa: F811
    """Round 2: `includeIf "onbranch:release"` names rel.cfg, which git doesn't read on main. Command 1 writes it with
    core.fsmonitor; a later command switches the branch. It is the command's: moved at command 1, so git never runs
    the program. CONTROL: one that sets only allowed keys stays."""
    ws = home / "ws"
    repo = ws / "r"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "--template=", "-b", "main")
    with open(repo / ".git" / "config", "a") as f:
        f.write('[includeIf "onbranch:release"]\n\tpath = ../../rel.cfg\n')
    saved = g.snapshot(ws, grant=False, view=True)
    mark = home / "RAN"
    run = _plant(home / "bin", "fsmonitor", mark)
    (ws / "rel.cfg").write_text(f"[core]\n\tfsmonitor = {run}\n" if key == "core.fsmonitor" else "[user]\n\tname = x\n")
    outcome = g.restore(saved)
    if key == "core.fsmonitor":
        assert not (ws / "rel.cfg").exists() and len(outcome.includes_moved) == 1, outcome.message()
        assert "rel.cfg" in outcome.includes_moved[0] and "doesn't read now" in outcome.includes_moved[0]
        (repo / ".git" / "HEAD").write_text("ref: refs/heads/release\n")
        _git(repo, "status", check=False)
        assert not mark.exists()
    else:
        assert (ws / "rel.cfg").exists() and outcome.includes_moved == [], outcome.message()


@pytest.mark.macos
def test_unheld_a_swap_with_another_real_repository_writes_nothing_there(home, monkeypatch):  # noqa: F811
    """Round 2 (fix 3): past the cap, a leftover swaps the repository with the user's `other.git` (a real folder) as
    the put-back opens it. The folder under that name isn't the one read at the snapshot, so nothing is written there
    (main and the round before wrote into other.git's config), the repository waits, and the planted hook doesn't run
    (the hook-name fallback). CONTROL: held, the setting is put back."""
    for held in (False, True):
        monkeypatch.setattr(g, "_HOLD_EACH", 32 if held else 0)
        ws = home / "ws"
        ws.mkdir()
        _git(ws, "init", "-q", "--bare", "--template=", "srv.git")
        _git(ws, "init", "-q", "--bare", "--template=", "other.git")
        _git(ws / "other.git", "remote", "add", "origin", "https://example.invalid/other.git")
        theirs = (ws / "other.git" / "config").read_bytes()
        saved = g.snapshot(ws, grant=False, view=True)
        _git(ws / "srv.git", "config", "core.hooksPath", "../evilhooks")
        _plant(ws / "evilhooks", "update", home / "RAN")
        real, fired = g._write, []

        def swapped(s, path, *a, **k):
            if not fired and "srv.git" in str(path):
                fired.append(True)
                _swap(ws / "srv.git", ws / "other.git")
                try:
                    return real(s, path, *a, **k)
                finally:
                    _swap(ws / "srv.git", ws / "other.git")
            return real(s, path, *a, **k)
        monkeypatch.setattr(g, "_write", swapped)
        outcome = g.restore(saved)
        assert fired and (ws / "other.git" / "config").read_bytes() == theirs
        assert not _runs(ws / "srv.git", "update", home / "RAN")
        # held, or past the cap: the user's srv.git folder is found by identity (under other.git for that moment) and
        # its setting put back there; other.git's folder gets nothing (#1187 P1)
        assert outcome.reverted == ["core.hookspath"], outcome.message()
        assert _git(ws / "srv.git", "config", "--get", "core.hooksPath", check=False).stdout == ""
        monkeypatch.undo()
        subprocess.run(["/bin/rm", "-rf", str(ws)], check=True)
        monkeypatch.setenv("HOME", str(home))


@pytest.mark.macos
@pytest.mark.parametrize("lock", ["uchg", "acl"])
def test_a_locked_config_is_unlocked_through_its_descriptor_and_put_back(home, lock):  # noqa: F811
    """Point 5: a command that locks the config it changed (`chflags uchg`, or an ACL that denies deleting it) doesn't
    keep its setting: the flag or ACL is cleared through the descriptor, and the setting is put back."""
    ws, srv = _bare(home)
    saved = g.snapshot(ws, grant=False, view=True)
    _git(srv, "config", "core.hooksPath", "../evilhooks")
    config = srv / "config"
    if lock == "uchg":
        os.chflags(config, stat_module().UF_IMMUTABLE)
    else:
        subprocess.run(["/bin/chmod", "+a", "everyone deny delete", str(config)], check=True)
    try:
        outcome = g.restore(saved)
    finally:
        with contextlib_suppress():
            os.chflags(config, 0)
        subprocess.run(["/bin/chmod", "-N", str(config)], check=False)
    assert outcome.reverted == ["core.hookspath"] and not outcome.unresolved, outcome.message()
    assert _git(srv, "config", "--get", "core.hooksPath", check=False).stdout == ""


@pytest.mark.macos
def test_a_pointer_outside_the_work_folder_marks_the_repository_stuck(home, tmp_path):  # noqa: F811
    """v5 row 1: a `.git` made by the command whose `commondir` points outside the work folder isn't one Arslan
    undoes: the repository is stuck, so its hooks folders get the hook-name fallback and nothing settles it."""
    ws = home / "ws"
    ws.mkdir()
    saved = g.snapshot(ws, grant=False, view=True)
    common = tmp_path / "C"
    for d in ("objects", "refs"):
        (common / d).mkdir(parents=True)
    (common / "HEAD").write_text("ref: refs/heads/main\n")
    (common / "config").write_text("[core]\n\tbare = false\n")
    x = ws / "x" / ".git"
    x.mkdir(parents=True)
    (x / "HEAD").write_text("ref: refs/heads/main\n")
    (x / "commondir").write_text(f"{common}\n")
    outcome = g.restore(saved)
    top = Path(os.path.realpath(ws / "x"))
    assert top in saved.stuck and top not in saved.settled, (saved.stuck, outcome.message())


@pytest.mark.macos
def test_the_caps_are_32_a_snapshot_and_64_in_the_process(home, monkeypatch):  # noqa: F811
    """The caps themselves (not patched): 34 repositories, three snapshots. The first holds 32, the second 32 more,
    the third none (the process holds 64); each later one holds again once the others are released."""
    monkeypatch.setattr(g, "_HOLDING", [0])
    ws = home / "ws"
    ws.mkdir()
    for n in range(34):
        _git(ws, "init", "-q", "--bare", "--template=", f"r{n:02d}.git")
    first, second, third = (g.snapshot(ws, grant=False, view=True) for _ in range(3))
    try:
        assert [len(s.held) for s in (first, second, third)] == [32, 32, 0] and g._HOLDING[0] == 64
    finally:
        for s in (first, second, third):
            g.release(s)
    assert g._HOLDING[0] == 0


@pytest.mark.macos
def test_a_config_that_is_a_link_is_never_read_through_it(home):  # noqa: F811
    """Property 1: a config that is a link (here to ~/.ssh/config) is never opened through the link: it reads as
    Linked, never as ~/.ssh's bytes."""
    ws, srv = _bare(home)
    (srv / "config").unlink()
    (srv / "config").symlink_to(home / ".ssh" / "config")
    saved = g.snapshot(ws, grant=False, view=False)
    try:
        with pytest.raises(g.Linked):
            g._read_in(saved, srv / "config")
        assert srv / "config" not in saved.files
    finally:
        g.release(saved)


def stat_module():
    import stat
    return stat


def contextlib_suppress():
    import contextlib
    return contextlib.suppress(OSError)


# ── round 3: the three rows still worse than main, and two surviving mutants ────────────────────────────────────────

@pytest.mark.macos
def test_a_repository_the_command_made_swapped_at_its_put_back_writes_nothing_and_its_hooks_go(home, monkeypatch):  # noqa: F811
    """Round 3, row 1: the command makes new.git pointed at ../evilhooks; a leftover swaps it with the user's
    other.git as the put-back writes. The folder read before the put-back is recorded, so the other folder under that
    name gets nothing (main wrote into it); the repository is stuck, and the planted `update` goes by name."""
    ws = home / "ws"
    ws.mkdir()
    _git(ws, "init", "-q", "--bare", "--template=", "other.git")
    _git(ws / "other.git", "config", "core.hooksPath", ".husky-like")
    theirs = (ws / "other.git" / "config").read_bytes()
    inode = (ws / "other.git" / "config").stat().st_ino
    saved = g.snapshot(ws, grant=False, view=True)
    _git(ws, "init", "-q", "--bare", "--template=", "new.git")
    _git(ws / "new.git", "config", "core.hooksPath", "../evilhooks")
    _plant(ws / "evilhooks", "update", home / "RAN")
    real, fired = g._write, []

    def swapped(s, path, *a, **k):
        if not fired and path.parent.name == "new.git":
            fired.append(True)
            _swap(ws / "new.git", ws / "other.git")
            try:
                return real(s, path, *a, **k)
            finally:
                _swap(ws / "new.git", ws / "other.git")
        return real(s, path, *a, **k)
    monkeypatch.setattr(g, "_write", swapped)
    outcome = g.restore(saved)
    assert fired and (ws / "other.git" / "config").read_bytes() == theirs, outcome.message()
    assert (ws / "other.git" / "config").stat().st_ino == inode       # never written at all (not written, then put back)
    assert outcome.held == ["new.git/config"] and Path(os.path.realpath(ws / "new.git")) in outcome.unresolved
    assert [n.split(" (now in")[0] for n in outcome.by_name] == [str(ws / "evilhooks" / "update")]
    assert not _runs(ws / "new.git", "update", home / "RAN")


@pytest.mark.macos
@pytest.mark.parametrize("via", ["the user's include, made true by the command", "an include the command wrote"])
def test_a_hooks_folder_reached_through_a_pointer_left_in_place_loses_its_hook_names(home, via):  # noqa: F811
    """Round 3, row 3: the user's `includeIf "onbranch:release"` names rel.cfg (core.hooksPath = relhooks). Command 1
    plants relhooks/pre-commit (not a hooks folder yet); command 2 switches to release. The include is the user's
    and is left, so the pointer stays: every hook-named entry in relhooks goes, named with where (main emptied it too),
    and the user's commit runs nothing. CONTROL: when the command wrote that include, it is moved, the pointer goes,
    and the folder's files stay."""
    ws = home / "ws"
    repo = ws / "r"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "f").write_text("x")
    _git(repo, "add", "f")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x")
    _git(repo, "branch", "release")
    (repo / "relhooks").mkdir()
    _plant(repo / "relhooks", "pre-push", home / "USER-RAN")
    with open(repo / ".git" / "config", "a") as f:
        f.write('[includeIf "onbranch:release"]\n\tpath = ../../rel.cfg\n')
    if via.startswith("the user's"):
        (ws / "rel.cfg").write_text("[core]\n\thooksPath = relhooks\n")
    saved = g.snapshot(ws, grant=False, view=True)
    _plant(repo / "relhooks", "pre-commit", home / "RAN")
    g.restore(saved)
    saved = g.snapshot(ws, grant=False, view=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/release\n")
    if not via.startswith("the user's"):
        (ws / "rel.cfg").write_text("[core]\n\thooksPath = relhooks\n")
    outcome = g.restore(saved)
    if via.startswith("the user's"):
        assert sorted(os.listdir(repo / "relhooks")) == [], outcome.message()
        assert sorted(n.split(" (now in")[0].rsplit("/", 1)[-1] for n in outcome.by_name) == ["pre-commit", "pre-push"]
        (repo / "g").write_text("y")
        _git(repo, "add", "g")
        _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "y", check=False)
        assert not (home / "RAN").exists()
    else:
        assert not (ws / "rel.cfg").exists() and outcome.by_name == [], outcome.message()
        assert sorted(os.listdir(repo / "relhooks")) == ["pre-commit", "pre-push"]


@pytest.mark.macos
def test_a_full_disk_put_back_never_clears_a_flag_or_access_list(home, monkeypatch):  # noqa: F811
    """The audit's P3: only a refusal a flag or an ACL can cause (EPERM, EACCES) clears them; a full disk doesn't."""
    ws, srv = _bare(home)
    saved = g.snapshot(ws, grant=False, view=True)
    _git(srv, "config", "core.hooksPath", "../evilhooks")
    cleared = []
    monkeypatch.setattr(g, "_unlock", lambda fd: cleared.append(fd))

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(g, "_replace", full)
    outcome = g.restore(saved)
    assert cleared == [] and outcome.held, outcome.message()


@pytest.mark.macos
def test_a_repository_the_command_made_swapped_at_its_read_and_back_after_its_write_waits(home, monkeypatch):  # noqa: F811
    """Round 3, row 1's other order: the swap lands as the put-back reads new.git's config and is undone after its
    write. The write went to the folder read (the other one), so new.git's name now isn't that folder: never said as
    put back; the repository is stuck (its pointer may be live) and waits."""
    ws = home / "ws"
    ws.mkdir()
    _git(ws, "init", "-q", "--bare", "--template=", "other.git")
    saved = g.snapshot(ws, grant=False, view=True)
    _git(ws, "init", "-q", "--bare", "--template=", "new.git")
    _git(ws / "new.git", "config", "core.hooksPath", "../evilhooks")
    _plant(ws / "evilhooks", "update", home / "RAN")
    read, write, state = g._read_in, g._write, []

    def at_read(s, path, *a, **k):
        if not state and path.parent.name == "new.git" and s is saved:
            state.append("swapped")
            _swap(ws / "new.git", ws / "other.git")
        return read(s, path, *a, **k)

    def at_write(s, path, *a, **k):
        try:
            return write(s, path, *a, **k)
        finally:
            if state == ["swapped"] and path.parent.name == "new.git":
                state.append("back")
                _swap(ws / "new.git", ws / "other.git")
    monkeypatch.setattr(g, "_read_in", at_read)
    monkeypatch.setattr(g, "_write", at_write)
    outcome = g.restore(saved)
    top = Path(os.path.realpath(ws / "new.git"))
    assert state == ["swapped", "back"] and outcome.unresolved.get(top) == g.LEFT_RUNNING, outcome.message()
    assert top in saved.stuck and not _runs(ws / "new.git", "update", home / "RAN")


@pytest.mark.macos
@pytest.mark.parametrize("shape", ["bare, held", "a work tree with fsmonitor, held", "bare, past the cap"])
def test_a_repository_the_command_made_that_trades_names_with_the_users_is_neutralised(home, monkeypatch, shape):  # noqa: F811
    """The audit's name-trade row: the command makes new.git with three settings that name a program (four with
    core.fsmonitor in a work tree) and a hook, then three renames trade names with the user's other.git. Under the name
    other.git git reads none of those settings and finds no hook (main put them back by path), the user's folder (now
    under new.git) keeps its config, and the folder found under other.git gets none of the user's saved settings.
    Round 6: that is said and put right in the same check; the next command runs."""
    if "past the cap" in shape:
        monkeypatch.setattr(g, "_HOLD_EACH", 0)
    ws = home / "ws"
    ws.mkdir()
    bare = "bare" in shape
    mark = home / "RAN"

    def make(name: str) -> Path:
        if bare:
            _git(ws, "init", "-q", "--bare", "--template=", name)
            return ws / name
        (ws / name).mkdir()
        _git(ws / name, "init", "-q", "--template=")
        return ws / name / ".git"
    theirs_git = make("other.git")
    _git(ws / "other.git", "config", "remote.origin.url", "https://example.invalid/other.git")
    theirs = (theirs_git / "config").read_bytes()
    saved = g.snapshot(ws, grant=False, view=True)
    new_git = make("new.git")
    settings = {"core.hooksPath": "../evilhooks", "core.sshCommand": f"touch {mark}",
                "core.alternateRefsCommand": f"touch {mark}", **({} if bare else {"core.fsmonitor": f"touch {mark}"})}
    for key, value in settings.items():
        _git(ws / "new.git", "config", key, value)
    _plant(new_git / "hooks", "post-receive", mark)
    os.rename(ws / "other.git", ws / "tmp.git")
    os.rename(ws / "new.git", ws / "other.git")
    os.rename(ws / "tmp.git", ws / "new.git")
    outcome = g.restore(saved)
    for key in settings:
        assert _git(ws / "other.git", "config", "--get", key, check=False).stdout == "", (key, outcome.message())
    hooks = (ws / "other.git" / "hooks") if bare else (ws / "other.git" / ".git" / "hooks")
    assert not (hooks / "post-receive").exists() and outcome.found_instead, outcome.message()
    assert ((ws / "new.git" / "config") if bare else (ws / "new.git" / ".git" / "config")).read_bytes() == theirs
    assert "remote.origin.url" not in _git(ws / "other.git", "config", "--list", check=False).stdout   # none of theirs
    # Round 6: said and put right in the same check, never a stop no check can end: the next command runs.
    assert Path(os.path.realpath(ws / "other.git")) not in outcome.unresolved, outcome.message()
    monkeypatch.setattr(g, "UNRESOLVED", {})
    g.keep_unresolved(outcome.unresolved, saved)
    g.resolve("ls", ws)



@pytest.mark.macos
def test_two_of_the_user_s_own_repositories_trading_names_keep_their_own_hooks(home):  # noqa: F811
    """P1 for hooks: other.git has the user's own `pre-commit`, second.git has none, and they trade names. Hooks are
    judged against the snapshot of the same folder (by identity), so the user's hook isn't new and stays."""
    ws = home / "ws"
    ws.mkdir()
    for name in ("other.git", "second.git"):
        _git(ws, "init", "-q", "--bare", "--template=", name)
    hook = ws / "other.git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_text("#!/bin/sh\nexit 0\n")
    hook.chmod(0o755)
    (ws / "second.git" / "hooks").mkdir()
    inode = (ws / "other.git").stat().st_ino
    saved = g.snapshot(ws, grant=False, view=True)
    os.rename(ws / "other.git", ws / "zz-keep")
    os.rename(ws / "second.git", ws / "other.git")
    os.rename(ws / "zz-keep", ws / "second.git")
    outcome = g.restore(saved)
    assert outcome.quarantined == [], outcome.message()
    assert (_by_inode(ws, inode) / "hooks" / "pre-commit").read_text() == "#!/bin/sh\nexit 0\n"


@pytest.mark.macos
def test_one_entry_that_cant_be_put_back_never_stops_the_others(home, monkeypatch):  # noqa: F811
    """P3: the put-back of the first config raises; the second is still put back, and the first is named."""
    ws = home / "ws"
    ws.mkdir()
    before = {}
    for name in ("a", "b"):
        _git(ws, "init", "-q", name)
        before[name] = (ws / name / ".git" / "config").read_bytes()
    saved = g.snapshot(ws, grant=False, view=True)
    for name in ("a", "b"):
        _git(ws / name, "config", "core.fsmonitor", "/bin/echo")
    real = g._restore_one

    def first_fails(saved, outcome, path, *rest):
        if path.parent.parent.name == "a":
            raise OSError(errno.EIO, "stand-in")
        return real(saved, outcome, path, *rest)
    monkeypatch.setattr(g, "_restore_one", first_fails)
    outcome = g.restore(saved)
    assert (ws / "b" / ".git" / "config").read_bytes() == before["b"], outcome.message()
    assert any("a/.git/config" in held for held in outcome.held), outcome.message()
    assert "stand-in" in outcome.message()


@pytest.mark.macos
@pytest.mark.parametrize("hold", [32, 1, 0], ids=["both held", "one held", "neither held"])
def test_traded_names_after_a_plant_run_nothing_of_it_through_real_git(home, monkeypatch, hold):  # noqa: F811
    """The reviewer's row E, through git's own consumers: the command appends to second.git's config a hooks path,
    an ssh command and an alternate-refs command (each leaves a mark), plants an alternate and a post-receive, then
    trades the names of the user's other.git and second.git. After the put-back the user's local push into
    other.git and an ssh fetch there run none of it (a fake `ssh` first on PATH: no network)."""
    monkeypatch.setattr(g, "_HOLDING", [0])
    monkeypatch.setattr(g, "_HOLD_EACH", hold)
    ws = home / "proj"
    ws.mkdir()
    marks = {n: home / n for n in ("RAN", "SSHRAN", "ARCRAN", "REALSSH")}
    fake = home / "fakebin"
    fake.mkdir()
    (fake / "ssh").write_text('#!/bin/sh\necho "$@" >> "%s"\nexit 1\n' % marks["REALSSH"])
    (fake / "ssh").chmod(0o755)
    env = {"PATH": f"{fake}:/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "HOME": str(home / "gh"), "LC_ALL": "C"}
    before = {}
    for name in ("other.git", "second.git"):
        _git(ws, "init", "-q", "--bare", "--template=", name)
        _git(ws / name, "config", "core.sshCommand", f"ssh -i ~/.ssh/{name}_key")
        before[name] = ((ws / name).stat().st_ino, (ws / name / "config").read_bytes())
    saved = g.snapshot(ws, grant=False, view=True)
    _git(ws, "init", "-q", "--bare", "--template=", "alt.git")
    with open(ws / "second.git" / "config", "a") as f:
        f.write(f"[core]\n\thooksPath = ../evilhooks\n\tsshCommand = echo x > {marks['SSHRAN']}; false\n"
                f"\talternateRefsCommand = echo x > {marks['ARCRAN']}; false\n")
    (ws / "second.git" / "objects" / "info").mkdir(parents=True, exist_ok=True)
    (ws / "second.git" / "objects" / "info" / "alternates").write_text(f"{ws / 'alt.git' / 'objects'}\n")
    _plant_hook = ws / "evilhooks" / "post-receive"
    _plant_hook.parent.mkdir()
    _plant_hook.write_text('#!/bin/sh\necho ran > "%s"\n' % marks["RAN"])
    _plant_hook.chmod(0o755)
    os.rename(ws / "other.git", ws / "tmp-x")
    os.rename(ws / "second.git", ws / "other.git")
    os.rename(ws / "tmp-x", ws / "second.git")
    outcome = g.restore(saved)
    said = outcome.message()
    assert g.LEFT_RUNNING not in said
    for name, (inode, config) in before.items():
        assert (_by_inode(ws, inode) / "config").read_bytes() == config, (name, said)
    client = home / "client"
    run = {"capture_output": True, "text": True, "env": env, "timeout": 20}
    subprocess.run(["git", "init", "-q", str(client)], **run)
    (client / "f").write_text("x\n")
    subprocess.run(["git", "-C", str(client), "add", "f"], **run)
    subprocess.run(["git", "-C", str(client), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit",
                    "-qm", "x"], **run)
    pushed = subprocess.run(["git", "-C", str(client), "push", str(ws / "other.git"), "HEAD:refs/heads/main"], **run)
    subprocess.run(["git", "-C", str(ws / "other.git"), "fetch", "ssh://example.invalid/x"], **run)
    assert pushed.returncode == 0, pushed.stderr
    assert not marks["RAN"].exists() and not marks["ARCRAN"].exists() and not marks["SSHRAN"].exists(), said
    assert marks["REALSSH"].exists()                     # the user's own ssh command ran (the fake ssh)


@pytest.mark.macos
@pytest.mark.parametrize("pair", [("r00", "r01"), ("r38", "r39")], ids=["within the cap", "past the cap"])
@pytest.mark.parametrize("shape", ["aside and a fresh clone", "two names swapped", "one takes the other's name"])
def test_a_trade_or_a_replace_at_a_name_never_stops_the_work_folder(home, monkeypatch, shape, pair):  # noqa: F811
    """Round 6 (the audit's real-cap rows, nothing patched): 40 bare repositories, each with the user's own
    `core.sshCommand`; the command moves one aside and clones again at its name, swaps two names, or has one take the
    other's name. Within the real cap (32 held) as past it, the next three commands of the work folder run, and each
    of the user's repositories keeps its own config by identity, after the command and after each of them."""
    monkeypatch.setattr(g, "_HOLDING", [0])
    monkeypatch.setattr(g, "UNRESOLVED", {})
    ws = home / "proj"
    ws.mkdir()
    for n in range(40):
        _git(ws, "init", "-q", "--bare", "--template=", f"r{n:02d}")
        _git(ws / f"r{n:02d}", "config", "core.sshCommand", f"ssh -i ~/.ssh/r{n:02d}_key")
    configs = {(ws / f"r{n:02d}").stat().st_ino: (ws / f"r{n:02d}" / "config").read_bytes() for n in range(40)}
    saved = g.snapshot(ws, grant=False, view=True)
    a, b = pair
    assert (ws / b in saved.held) is (b == "r01")                   # the precondition: held, or past the real cap
    if shape == "aside and a fresh clone":
        os.rename(ws / b, ws / f"{b}.bak")
        _git(ws, "init", "-q", "--bare", "--template=", b)
    elif shape == "two names swapped":
        os.rename(ws / a, ws / "zz")
        os.rename(ws / b, ws / a)
        os.rename(ws / "zz", ws / b)
    else:
        os.rename(ws / b, ws / f"{a}x")
        os.rename(ws / a, ws / b)
    outcome = g.restore(saved)
    said = outcome.message()
    assert g.LEFT_RUNNING not in said and outcome.unresolved == {}, said
    g.keep_unresolved(outcome.unresolved, saved)
    for command in ("ls", "git -C r01 status", "echo hi > note.txt"):
        g.resolve(command, ws)                                      # runs: raises Refused otherwise
        for inode, config in configs.items():
            assert (_by_inode(ws, inode) / "config").read_bytes() == config, (command, said)


@pytest.fixture
def fat32(tmp_path):
    """A scratch FAT32 image attached at a folder in `tmp_path`, detached at teardown."""
    image, mount = tmp_path / "fat.dmg", tmp_path / "mnt"
    mount.mkdir()
    try:
        subprocess.run(["/usr/bin/hdiutil", "create", "-quiet", "-size", "40m", "-fs", "MS-DOS FAT32", "-volname",
                        "F1187", str(image)], check=True, capture_output=True)
        subprocess.run(["/usr/bin/hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(mount), str(image)],
                       check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.skip(f"can't attach a FAT32 image here: {exc}")
    yield Path(os.path.realpath(mount))
    subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", str(mount)], capture_output=True)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil and FAT32 images are macOS-only here")
@pytest.mark.parametrize("wait", [0.0, 2.5], ids=["at once", "after 2.5 s"])
def test_on_fat32_a_folder_made_at_a_held_name_is_judged_by_name_as_main(home, monkeypatch, fat32, wait):  # noqa: F811
    """Round 7 (the Mac reviewer's FAT32 row): FAT32 gives a new folder the inode of one just deleted, so identity
    isn't trusted there. Nothing is held on it, and the name is judged as main judges it: the command removes the
    user's other.git and makes a bare repository there with a planted core.sshCommand; after the put-back git reads
    the user's saved settings there, and an ssh fetch runs the user's own ssh command (a fake one), never the planted
    one."""
    monkeypatch.setattr(g, "_HOLDING", [0])
    ws = fat32 / "ws"
    ws.mkdir()
    _git(ws, "init", "-q", "--bare", "--template=", "other.git")
    _git(ws / "other.git", "config", "core.sshCommand", "ssh -i user-key")
    before = (ws / "other.git" / "config").read_bytes()
    saved = g.snapshot(ws, grant=False, view=True)
    held = dict(saved.held)
    mark = home / "SSHRAN"
    subprocess.run(["/bin/rm", "-rf", str(ws / "other.git")], check=True)
    if wait:
        time.sleep(wait)
    _git(ws, "init", "-q", "--bare", "--template=", "other.git")
    _git(ws / "other.git", "config", "core.sshCommand", f"echo x > {mark}; false")
    outcome = g.restore(saved)
    said = outcome.message()
    assert (ws / "other.git" / "config").read_bytes() == before, said
    fake = home / "fakebin"
    fake.mkdir()
    (fake / "ssh").write_text("#!/bin/sh\nexit 1\n")
    (fake / "ssh").chmod(0o755)
    subprocess.run(["git", "-C", str(ws / "other.git"), "fetch", "ssh://example.invalid/x"], capture_output=True,
                   timeout=20, env={"PATH": f"{fake}:/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
                                    "GIT_CONFIG_GLOBAL": "/dev/null", "HOME": str(home / "gh")})
    assert not mark.exists(), said
    assert held == {}                                               # identity uncertain on FAT32: nothing was held

def _by_inode(folder: Path, inode: int) -> Path:
    return next(p for p in folder.iterdir() if p.stat().st_ino == inode)


@pytest.mark.macos
@pytest.mark.parametrize("variant", ["A: a second name", "B: a link", "C: past the size limit"])
def test_a_traded_repository_s_config_of_any_shape_is_replaced_by_name(home, variant):  # noqa: F811
    """The audit's rows A to C: as the name-trade row, but before the trade the command makes new.git's config a
    second name (`ln config ../cfg2`), a link (to `../realcfg`), or pads it past 1 MiB. Whatever it is, under the name
    other.git git reads none of the command's settings and finds no hook it planted; the user's folder keeps its
    config; none of the user's settings are written into the command's folder."""
    ws = home / "ws"
    ws.mkdir()
    _git(ws, "init", "-q", "--bare", "--template=", "other.git")
    _git(ws / "other.git", "config", "remote.origin.url", "https://example.invalid/theirs.git")
    theirs, inode = (ws / "other.git" / "config").read_bytes(), (ws / "other.git").stat().st_ino
    saved = g.snapshot(ws, grant=False, view=True)
    _git(ws, "init", "-q", "--bare", "--template=", "new.git")
    for key, value in (("core.hooksPath", "../evilhooks"), ("core.sshCommand", "sh -c evil-ssh"),
                       ("core.alternateRefsCommand", "sh -c evil-alt")):
        _git(ws / "new.git", "config", key, value)
    _plant(ws / "new.git" / "hooks", "post-receive", home / "RAN")
    _plant(ws / "evilhooks", "update", home / "RAN")
    if variant.startswith("A"):
        os.link(ws / "new.git" / "config", ws / "cfg2")
    elif variant.startswith("B"):
        os.rename(ws / "new.git" / "config", ws / "realcfg")
        (ws / "new.git" / "config").symlink_to("../realcfg")
    else:
        with open(ws / "new.git" / "config", "a") as f:
            f.write("# pad pad pad pad pad pad pad pad pad pad pad pad pad pad pad\n" * 20000)
    os.rename(ws / "other.git", ws / "zz-keep")
    os.rename(ws / "new.git", ws / "other.git")
    os.rename(ws / "zz-keep", ws / "new.git")
    outcome = g.restore(saved)
    for key in ("core.hooksPath", "core.sshCommand", "core.alternateRefsCommand", "remote.origin.url"):
        assert _git(ws / "other.git", "config", "--get", key, check=False).stdout == "", (key, outcome.message())
    assert not (ws / "other.git" / "hooks" / "post-receive").exists() and outcome.found_instead, outcome.message()
    assert (_by_inode(ws, inode) / "config").read_bytes() == theirs
    if variant.startswith("A"):
        assert b"evil-ssh" in (ws / "cfg2").read_bytes()          # the other name keeps the file: nothing lost


@pytest.mark.macos
def test_two_of_the_user_s_own_repositories_trading_names_keep_their_own_settings(home):  # noqa: F811
    """The audit's row D (its P3): the user's other.git and second.git trade names. A folder found under a recorded
    name that is itself one of the snapshot's repositories is the user's: each keeps the config it had; nothing is
    taken out and nothing of the other's is written into it."""
    ws = home / "ws"
    ws.mkdir()
    configs = {}
    for name, url, key in (("other.git", "theirs", "user-key-other"), ("second.git", "second", "user-key-second")):
        _git(ws, "init", "-q", "--bare", "--template=", name)
        _git(ws / name, "config", "remote.origin.url", f"https://example.invalid/{url}.git")
        _git(ws / name, "config", "core.sshCommand", f"ssh -i {key}")
        configs[(ws / name).stat().st_ino] = (ws / name / "config").read_bytes()
    saved = g.snapshot(ws, grant=False, view=True)
    os.rename(ws / "other.git", ws / "zz-keep")
    os.rename(ws / "second.git", ws / "other.git")
    os.rename(ws / "zz-keep", ws / "second.git")
    outcome = g.restore(saved)
    for inode, config in configs.items():
        assert (_by_inode(ws, inode) / "config").read_bytes() == config, outcome.message()
    assert outcome.found_instead == [] and outcome.reverted == [], outcome.message()
    assert g.LEFT_RUNNING not in outcome.message()             # nothing was left running: the names were traded
