"""#1190: the server's own temp folder, closed to every sandboxed process.

Until #1190, everything the server wrote with `tempfile` and no `dir=` (about 14 places: the SSH key for an SSH command,
key generation, a backup's database snapshot, attachments being converted, run_python's files, the git guard's restore
and view folders, ...) went to the per-user temp folder, and so did SQLite's own temp files and the temp files of every
child the server starts outside the sandbox (ssh, ssh-keygen, git, textutil). Every sandboxed command could list that
folder and read all of it.

Now, first thing at start (`install`, before anything opens SQLite or starts a child), the server makes an area of its
own, `<per-user temp>/arslan-s-<tag>/<8 random>`, 0700, and points `tempfile.tempdir` and its own TMPDIR at it. Every
profile Arslan writes closes the root `arslan-s-<tag>` (`sandbox_profile.close_private`): reads, listing, writes,
running a program and connecting to a socket. A sandboxed helper of the server (run_python, the artifact check, the git
guard's view, ssh) gets back only its own scratch in the area, named by its profile (`own_server`).

The names are short so a Unix socket still binds in the area: the root is `arslan-s-` and 12 hex characters, the area 8
more (`tempfile.mkdtemp`), 87 bytes with the per-user temp folder; a socket name of up to 16 characters fits in 104.

The area is held for the process's life by an exclusive lock on `<area>.lock` beside it in the root (the root is closed
to commands, so no command can take or remove it). The packaged server also holds the data profile's lock for its life
(`packaging/server_entry.py`), so a second instance of the same data folder doesn't start at all; the area lock covers
a development server and the maintenance processes, which take an area of their own. At start the sweep removes each
area whose lock it can take and that hasn't changed for `RECENT_S`, never following a link, and logs each removal.
"""
from __future__ import annotations

import errno
import fcntl
import logging
import os
import shutil
import stat
import tempfile
import time
from pathlib import Path

logger = logging.getLogger(__name__)

#: An area younger than this is left by the sweep even when no process holds it: a start that made its area and hasn't
#: taken its lock yet, as #1192's sweep leaves recent entries.
RECENT_S = 600

_area: Path | None = None
_lock: int | None = None


def area() -> Path | None:
    """This process's area, once `install` ran."""
    return _area


def _private_root(path: Path) -> None:
    """`path` a 0700 folder of ours, or OSError: a link, a file, or someone else's folder is refused, never used."""
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(f"refusing a server temp root that isn't a folder of ours: {path}")
    if stat.S_IMODE(info.st_mode) & 0o077:
        os.chmod(path, 0o700)


def _take(lock: Path, *, create: bool) -> int | None:
    """An exclusive lock on `lock` (a regular file of ours, never a link), or None when another process holds it
    or it isn't one. The descriptor is the caller's to close."""
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | (os.O_CREAT if create else 0)
    try:
        fd = os.open(lock, flags, 0o600)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise OSError(errno.EPERM, "not a lock file of ours")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def sweep(root: Path, *, now: float | None = None) -> list[str]:
    """Remove what earlier processes left in `root`: each area no live process holds (its lock taken here) that
    hasn't changed for `RECENT_S`; a file or link that isn't a lock; a lock with no area. Nothing is followed: entries
    are judged by lstat and removed with `shutil.rmtree`, which never follows a link inside. Returns, and logs, what
    went; never raises for one entry."""
    now = time.time() if now is None else now
    removed: list[str] = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return removed
    for entry in entries:
        path = Path(entry.path)
        try:
            if entry.name.endswith(".lock"):
                continue
            info = entry.stat(follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode):
                os.unlink(path)                 # never ours to keep: a file or a link in the root
                removed.append(entry.name)
                continue
            if now - info.st_mtime < RECENT_S:
                continue
            lock = root / f"{entry.name}.lock"
            fd = _take(lock, create=True)
            if fd is None:
                continue                        # a live process's area
            try:
                shutil.rmtree(path)
                os.unlink(lock)
            finally:
                os.close(fd)
            removed.append(entry.name)
        except OSError as exc:
            logger.warning("server temp sweep: %s couldn't be removed: %s", path, exc)
    for entry in os.scandir(root):          # a lock whose area is gone (a crash between rmtree and unlink)
        name = entry.name
        if name.endswith(".lock") and not os.path.lexists(root / name[:-5]):
            fd = _take(Path(entry.path), create=False)
            if fd is not None:
                try:
                    os.unlink(entry.path)
                finally:
                    os.close(fd)
    if removed:
        logger.warning("server temp sweep: removed %d left by earlier processes in %s: %s",
                       len(removed), root, ", ".join(sorted(removed)))
    return removed


def install() -> Path:
    """Move this process's temp into an area of its own (see the module docstring). Called first at start, before
    SQLite opens or a child starts; idempotent. Raises OSError when the root isn't a folder of ours: the caller fails
    the start rather than leave the server's temp where every command reads it."""
    global _area, _lock
    if _area is not None:
        return _area
    from server.services import run_temp
    from server.services.sandbox_profile import real
    run_temp.anchor()                           # the roots stay in the per-user temp folder, not in the area
    named = run_temp.server_root()
    root = real(named.parent) / named.name      # never resolved itself: a link at its name is refused, not followed
    _private_root(root)
    sweep(root)
    path = Path(tempfile.mkdtemp(prefix="", dir=root))      # 0700, 8 random characters
    fd = _take(root / f"{path.name}.lock", create=True)
    if fd is None:
        shutil.rmtree(path, ignore_errors=True)
        raise OSError(f"the server temp area's lock couldn't be taken: {path}")
    _area, _lock = path, fd
    tempfile.tempdir = str(path)
    os.environ["TMPDIR"] = str(path)            # SQLite and every child the server starts
    return path


def _reset_for_tests() -> None:
    """Forget the area (its lock released), so a test can install again."""
    global _area, _lock
    if _lock is not None:
        os.close(_lock)
    _area = _lock = None
