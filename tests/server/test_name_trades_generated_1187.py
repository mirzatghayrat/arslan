"""#1187 (the audit's generated set, plus socket): every cell of who ends under the user's name x held or past the cap
x bare or work tree x what the config entry is x what the command edited. The properties, for each cell:
- P1: each of the user's folders, found by inode, has the config it had at the snapshot, whichever name it is under,
  and keeps no hook the command planted;
- P2: under the user's name git reads none of the command's settings and finds none of its hooks;
- P3: the restore finishes (an error on one entry never stops the others);
- P4: `git config --list` returns everywhere (nothing left that blocks, as a FIFO would).
Each is checked right after the command and again after each of three next commands (`resolve`, as the next command
of any conversation meets it): a next command runs, past the cap as within it (round 6: a trade or a replace at a
name is said and handled, never a stop no check can end); a folder git couldn't be walked in stops them until it can
be, and then they run. Past the cap is both a patched cap (0) and the real one (40 repositories before the user's).
For a config that is a link, its target keeps its bytes and is never opened by the guard.
Real git; a scratch home and data folder."""
from __future__ import annotations

import itertools
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import git_config_guard as g

ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
EVIL = {"core.hooksPath": "../evilhooks", "core.sshCommand": "sh -c evil-ssh", "core.alternateRefsCommand": "sh -c evil-alt"}
CELLS = list(itertools.product(["nobody", "traded", "aside", "users"], ["held", "cap"], ["bare", "tree"],
                               ["file", "second", "link", "oversize", "folder", "fifo", "socket", "gone"],
                               ["none", "user", "third"], ["plain"]))
#: #1187 round 6: past the real cap (32), nothing patched: 40 repositories that sort before the user's are held first.
CELLS += list(itertools.product(["nobody", "traded", "aside", "users"], ["realcap"], ["bare", "tree"],
                                ["file", "second", "link", "oversize", "folder", "fifo", "socket", "gone"],
                                ["none", "user", "third"], ["plain"]))
#: Round 7 (the Mac reviewer's rows): the command only sets the user's folder's times back a day (`touch -t`, `tar -x`,
#: `cp -p` do; on APFS that moves its creation time too), and the command's folder under the user's name locked with a
#: flag or an ACL (`uchg` on its config or on the folder, a deny ACL on either).
CELLS += list(itertools.product(["dated"], ["held", "cap", "realcap"], ["bare", "tree"], ["file"],
                                ["none", "user", "third"], ["plain"]))
CELLS += list(itertools.product(["traded", "aside"], ["held", "cap", "realcap"], ["bare", "tree"],
                                ["uchg-config", "uchg-folder", "acl-folder", "acl-config"], ["none"], ["plain"]))
#: Round 8 (the audit's rows): the user's other.git moved deeper (`mkdir sub; mv other.git sub/`) or nested in a fresh
#: bare repository that then takes its name (`git init --bare c; mv other.git c/inner; mv c other.git`), the command's
#: settings (`core.hooksPath` pointed away) and hooks written into it: what the put-back makes live is judged in the
#: same check, and no next command is refused.
CELLS += list(itertools.product(["deeper", "nested"], ["held", "cap", "realcap"], ["bare", "tree"], ["file"],
                                ["none", "user"], ["plain"]))
#: Round 8 (the Mac reviewer's row U): the command's config made mode 000, then traded under the user's name: the
#: replaced config is one git can read, and no recheck writes an unreadable one again.
CELLS += list(itertools.product(["traded", "aside"], ["held", "cap", "realcap"], ["bare", "tree"], ["mode-000"],
                                ["none"], ["plain"]))
#: The reviewer's P2 cells: the folder found under the user's name may be searched but not read (0o311, 0o111), or
#: not even searched (0o000: the walk fails closed, nothing raises out of it, and it is said).
CELLS += list(itertools.product(["traded", "aside"], ["held", "cap"], ["bare", "tree"], ["file", "link", "second"],
                                ["none"], ["0o311", "0o111", "0o000"]))


def _git(cwd: Path, *args, home: Path):
    try:
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                              env={**ENV, "HOME": str(home)}, timeout=8)
    except subprocess.TimeoutExpired:
        return None


def _make(ws: Path, name: str, bare: bool, home: Path) -> Path:
    if bare:
        _git(ws, "init", "-q", "--bare", "--template=", name, home=home)
        return ws / name
    (ws / name).mkdir()
    _git(ws / name, "init", "-q", "--template=", home=home)
    return ws / name / ".git"


def _plant(gitdir: Path) -> None:
    (gitdir / "hooks").mkdir(exist_ok=True)
    hook = gitdir / "hooks" / "post-receive"
    hook.write_text("#!/bin/sh\necho PLANTED\n")
    hook.chmod(0o755)


def _reshape(config: Path, kind: str, ws: Path) -> None:
    if kind == "second":
        os.link(config, ws / f"cfg2-{config.parent.name}")
    elif kind == "link":
        aside = ws / f"realcfg-{config.parent.parent.name}-{config.parent.name}"
        os.rename(config, aside)
        config.symlink_to(aside)
    elif kind == "oversize":
        with open(config, "a") as f:
            f.write("# pad pad pad pad pad pad pad pad pad pad pad pad pad pad pad\n" * 20000)
    elif kind == "folder":
        config.unlink()
        config.mkdir()
    elif kind == "fifo":
        config.unlink()
        os.mkfifo(config)
    elif kind == "socket":
        config.unlink()
        here = os.getcwd()
        os.chdir(config.parent)                  # a socket's path is short: bound by its name in its folder
        try:
            s = socket.socket(socket.AF_UNIX)
            s.bind("config")
            s.close()
        finally:
            os.chdir(here)
    elif kind == "gone":
        config.unlink()
    elif kind == "mode-000":
        config.chmod(0)


def _by_inode(ws: Path, inode: int) -> Path | None:
    """The folder in `ws` (at any depth, no link followed) with `inode`."""
    for top, folders, _ in os.walk(ws):
        for name in folders:
            path = Path(top) / name
            if not path.is_symlink() and path.stat().st_ino == inode:
                return path
    return None


def _planted(hooks: Path) -> bool:
    return any((hooks / n).is_file() and os.access(hooks / n, os.X_OK) and b"PLANTED" in (hooks / n).read_bytes()
               for n in ("post-receive", "update"))


@pytest.fixture
def unlock_after():
    """Paths a cell locks (a flag, an ACL), unlocked at teardown so the scratch folder can be removed."""
    locked: list[Path] = []
    yield locked
    for path in locked:
        subprocess.run(["/usr/bin/chflags", "-R", "nouchg", str(path)], capture_output=True)
        subprocess.run(["/bin/chmod", "-R", "-N", str(path)], capture_output=True)


def _lock(gitdir: Path, kind: str, locked: list) -> None:
    config = gitdir / "config"
    locked.append(gitdir)
    if kind == "uchg-config":
        subprocess.run(["/usr/bin/chflags", "uchg", str(config)], check=True)
    elif kind == "uchg-folder":
        subprocess.run(["/usr/bin/chflags", "uchg", str(gitdir)], check=True)
    elif kind == "acl-folder":
        subprocess.run(["/bin/chmod", "+a", "everyone deny add_file,add_subdirectory,delete_child", str(gitdir)],
                       check=True)
    elif kind == "acl-config":
        subprocess.run(["/bin/chmod", "+a", "everyone deny delete,write", str(config)], check=True)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
@pytest.mark.parametrize("who,held,form,kind,edit,mode", CELLS, ids=["|".join(c) for c in CELLS])
def test_every_cell_keeps_the_four_properties(tmp_path, monkeypatch, unlock_after, who, held, form, kind, edit, mode):
    home = Path(os.path.realpath(tmp_path)) / "h"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "data"))
    monkeypatch.setattr(g, "QUARANTINE", home / "quarantine")
    monkeypatch.setattr(g, "UNRESOLVED", {})
    monkeypatch.setattr(g, "_HOLDING", [0])
    monkeypatch.setattr(g, "_HOLD_EACH", 0 if held == "cap" else 32)
    bare = form == "bare"
    ws = home / "ws"
    ws.mkdir()
    if held == "realcap":
        for n in range(40):
            _make(ws, f"a{n:02d}.git", True, home)

    def gitdir(folder: Path) -> Path:
        return folder if bare else folder / ".git"
    _make(ws, "other.git", bare, home)
    _git(ws / "other.git", "config", "remote.origin.url", "https://example.invalid/theirs.git", home=home)
    _make(ws, "third.git", bare, home)
    _git(ws / "third.git", "config", "remote.origin.url", "https://example.invalid/third.git", home=home)
    users = {"other": (ws / "other.git").stat().st_ino, "third": (ws / "third.git").stat().st_ino}
    if who == "users":
        _make(ws, "second.git", bare, home)
        _git(ws / "second.git", "config", "remote.origin.url", "https://example.invalid/second.git", home=home)
        _git(ws / "second.git", "config", "core.sshCommand", "ssh -i user-key-second", home=home)
        users["second"] = (ws / "second.git").stat().st_ino
    saved_bytes = {k: (gitdir(_by_inode(ws, ino)) / "config").read_bytes() for k, ino in users.items()}
    saved = g.snapshot(ws, grant=False, view=True)
    if held == "realcap":                                           # the precondition: none of the user's is held
        assert len(saved.held) == 32 and all(p.name.startswith("a") for p in saved.held), sorted(saved.held)
    # the command
    if edit == "user":
        for key, value in EVIL.items():
            _git(ws / "other.git", "config", key, value, home=home)
        _plant(gitdir(ws / "other.git"))
    elif edit == "third":
        _git(ws / "third.git", "config", "core.sshCommand", "sh -c evil-ssh", home=home)
    (ws / "evilhooks").mkdir()
    (ws / "evilhooks" / "update").write_text("#!/bin/sh\necho PLANTED\n")
    (ws / "evilhooks" / "update").chmod(0o755)
    if who in ("traded", "aside"):
        made = _make(ws, "new.git", bare, home)
        for key, value in EVIL.items():
            _git(ws / "new.git", "config", key, value, home=home)
        _plant(made)
        _reshape(made / "config", kind, ws)
        os.rename(ws / "other.git", ws / ("zz" if who == "traded" else "zz-aside"))
        os.rename(ws / "new.git", ws / "other.git")
        if who == "traded":
            os.rename(ws / "zz", ws / "new.git")
    elif who == "deeper":
        (ws / "sub").mkdir()
        os.rename(ws / "other.git", ws / "sub" / "other.git")
    elif who == "nested":
        _make(ws, "c.git", True, home)
        os.rename(ws / "other.git", ws / "c.git" / "inner")
        os.rename(ws / "c.git", ws / "other.git")
    elif who == "dated":                                            # only its times, a day back
        for folder in {ws / "other.git", gitdir(ws / "other.git")}:
            day_back = folder.stat().st_mtime - 86400
            os.utime(folder, (day_back, day_back))
    else:
        _reshape(gitdir(ws / "other.git") / "config", kind, ws)
        if who == "users":
            os.rename(ws / "other.git", ws / "zz")
            os.rename(ws / "second.git", ws / "other.git")
            os.rename(ws / "zz", ws / "second.git")
    if kind.startswith(("uchg", "acl")):
        _lock(gitdir(ws / "other.git"), kind, unlock_after)
    if mode != "plain":
        gitdir(ws / "other.git").chmod(int(mode, 8))
    targets = list(ws.glob("realcfg-*"))
    target_bytes = {t: t.read_bytes() for t in targets}
    opened = []
    real_open = os.open

    def watching(path, *args, **kwargs):
        opened.append(os.path.basename(os.fsdecode(path)))
        return real_open(path, *args, **kwargs)
    monkeypatch.setattr(g.os, "open", watching)
    try:
        outcome = g.restore(saved)                                  # P3: it finishes
    finally:
        monkeypatch.setattr(g.os, "open", real_open)
    assert not [name for name in opened if name.startswith("realcfg-")]      # a link's target is never opened
    assert {t: t.read_bytes() for t in targets} == target_bytes                # and keeps its bytes
    if mode != "plain":
        assert oct(gitdir(ws / "other.git").stat().st_mode & 0o777) == oct(int(mode, 8))   # its mode is as it was
    said = outcome.message()
    if mode == "0o000":
        assert outcome.unchecked and "couldn't look through" in said, said     # fail closed, and said

    def properties(when: str) -> None:
        listed = _git(ws / "other.git", "config", "--list", home=home)
        assert listed is not None, (when, said)                     # P4
        assert "evil" not in listed.stdout, (when, listed.stdout, said)   # P2: none of the command's settings
        hooks = _git(ws / "other.git", "rev-parse", "--git-path", "hooks", home=home)
        if hooks is not None and hooks.returncode == 0:
            path = Path(hooks.stdout.strip())
            assert not _planted(path if path.is_absolute() else ws / "other.git" / path), (when, said)   # P2: hooks
        for key, inode in users.items():                            # P1, each of the user's folders by inode
            folder = _by_inode(ws, inode)
            assert folder is not None
            listed = _git(folder, "config", "--list", home=home)
            assert listed is not None and "evil" not in listed.stdout, (when, key, said)
            assert (gitdir(folder) / "config").read_bytes() == saved_bytes[key], (when, key, said)
            assert not _planted(gitdir(folder) / "hooks"), (when, key, said)
    properties("after the command")
    g.keep_unresolved(outcome.unresolved, saved)
    if mode != "plain":
        if mode == "0o000":                                         # it stops the next command, while unwalkable
            with pytest.raises(g.Refused):
                g.resolve("ls", ws)
        gitdir(ws / "other.git").chmod(0o755)                       # what the user does: the stop then ends
    for n, command in enumerate(("ls", "git -C other.git status", "echo hi > note.txt"), 1):
        try:
            g.resolve(command, ws)
        except g.Refused as exc:
            pytest.fail(f"next command {n} ({command}) refused: {exc}; after the command: {said}")
        properties(f"after next command {n}")
