"""#1187 (the audit's generated set, plus socket): every cell of who ends under the user's name x held or past the cap
x bare or work tree x what the config entry is x what the command edited. The properties, for each cell:
- P1: each of the user's folders, found by inode, has the config it had at the snapshot, whichever name it is under,
  and keeps no hook the command planted;
- P2: under the user's name git reads none of the command's settings and finds none of its hooks;
- P3: the restore finishes (an error on one entry never stops the others);
- P4: `git config --list` returns everywhere (nothing left that blocks, as a FIFO would).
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


def _by_inode(ws: Path, inode: int) -> Path | None:
    return next((p for p in ws.iterdir() if p.stat().st_ino == inode), None)


def _planted(hooks: Path) -> bool:
    return any((hooks / n).is_file() and os.access(hooks / n, os.X_OK) and b"PLANTED" in (hooks / n).read_bytes()
               for n in ("post-receive", "update"))


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
@pytest.mark.parametrize("who,held,form,kind,edit,mode", CELLS, ids=["|".join(c) for c in CELLS])
def test_every_cell_keeps_the_four_properties(tmp_path, monkeypatch, who, held, form, kind, edit, mode):
    home = Path(os.path.realpath(tmp_path)) / "h"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "data"))
    monkeypatch.setattr(g, "QUARANTINE", home / "quarantine")
    monkeypatch.setattr(g, "UNRESOLVED", {})
    monkeypatch.setattr(g, "_HOLDING", [0])
    monkeypatch.setattr(g, "_HOLD_EACH", 32 if held == "held" else 0)
    bare = form == "bare"
    ws = home / "ws"
    ws.mkdir()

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
    else:
        _reshape(gitdir(ws / "other.git") / "config", kind, ws)
        if who == "users":
            os.rename(ws / "other.git", ws / "zz")
            os.rename(ws / "second.git", ws / "other.git")
            os.rename(ws / "zz", ws / "second.git")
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
    listed = _git(ws / "other.git", "config", "--list", home=home)
    assert listed is not None, said                                 # P4
    assert "evil" not in listed.stdout, (listed.stdout, said)        # P2: none of the command's settings
    hooks = _git(ws / "other.git", "rev-parse", "--git-path", "hooks", home=home)
    if hooks is not None and hooks.returncode == 0:
        path = Path(hooks.stdout.strip())
        assert not _planted(path if path.is_absolute() else ws / "other.git" / path), said   # P2: none of its hooks
    for key, inode in users.items():                                # P1, each of the user's folders by inode
        folder = _by_inode(ws, inode)
        assert folder is not None
        listed = _git(folder, "config", "--list", home=home)
        assert listed is not None and "evil" not in listed.stdout, (key, said)
        assert (gitdir(folder) / "config").read_bytes() == saved_bytes[key], (key, said)
        assert not _planted(gitdir(folder) / "hooks"), (key, said)
    if mode != "plain":
        gitdir(ws / "other.git").chmod(0o755)                          # (so the scratch folder can be removed)
