"""#1190: the server's own temp folder, closed to every sandboxed process.

Until #1190, everything the server wrote with `tempfile` and no `dir=` (about 14 places: the SSH key for an SSH command,
key generation, a backup's database snapshot, attachments being converted, run_python's files, the git guard's restore
and view folders, ...) went to the per-user temp folder, and so did SQLite's own temp files and the temp files of the
helpers the server starts outside the sandbox (ssh, ssh-keygen, git). Every sandboxed command could list that folder and
read all of it.

Now, first thing at start (`install`, before anything opens SQLite or starts a child), the server makes an area of its
own, `<per-user temp>/arslan-s-<tag>/<8 random>`, 0700, and points `tempfile.tempdir` and its own TMPDIR at it. Every
profile Arslan writes closes the root `arslan-s-<tag>` (`sandbox_profile.close_private`): reads, listing, writes,
running a program and connecting to a socket. A sandboxed helper of the server (run_python, the artifact check, the git
guard's view, ssh) gets back only its own scratch in the area, named by its profile (`own_server`). A child that isn't
one of the server's helpers gets the per-user temp folder instead (`spawn_env.child_environment`).

The names are short so a Unix socket still binds in the area: the root is `arslan-s-` and 12 hex characters, the area 8
more: 87 bytes with the per-user temp folder, and a socket name of up to 15 characters still fits (103 of 104).

**Liveness is a lock on the area folder itself** (`flock` on its descriptor, held for the process's life), never a name
beside it: whatever happens to a name, a sweep can't take a live area. The packaged server also holds the data
profile's lock for its life (`packaging/server_entry.py`), so a second packaged instance of the same data folder
doesn't start; the area lock covers a development server and the maintenance process, which take an area of their own.
At start the sweep removes each area whose lock it can take and that hasn't changed for `RECENT_S`, clearing flags and
ACLs first and never following a link (`project_verify._remove_tree`), and reports what it removed and what is left.

**The area is kept for the server's life** (`keep`, every `KEEP_S` on a thread of its own). macOS's dirhelper removes
what in the per-user temp folder hasn't been used for 3 days (`com.apple.bsd.dirhelper`, daily at 03:35,
CLEAN_FILES_OLDER_THAN_DAYS=3), so the keeper touches the root and the area; and if the area is gone or isn't the folder
it locked (removed by anything), it makes it again at the same path, under the same checks, locks it and logs that it
did. Between the removal and the next tick `tempfile` raises FileNotFoundError: closed, never somewhere else.
"""
from __future__ import annotations

import fcntl
import logging
import os
import re
import stat
import tempfile
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

#: An area younger than this is left by the sweep even when no process holds it: a start that made its area and hasn't
#: locked it yet, as #1192's sweep leaves recent entries.
RECENT_S = 600
#: How often the keeper looks at the area.
KEEP_S = 60

_area: Path | None = None
_lock: int | None = None
_stop: threading.Event | None = None
_guard = threading.Lock()


def area() -> Path | None:
    """This process's area, once `install` ran."""
    return _area


def _private_folder(path: Path, *, make: bool = True) -> None:
    """`path` a 0700 folder of ours, or OSError: a link, a file, or someone else's folder is refused, never used."""
    if make:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(f"refusing a server temp folder that isn't a folder of ours: {path}")
    if stat.S_IMODE(info.st_mode) & 0o077:
        os.chmod(path, 0o700)


def _take(folder: Path) -> int | None:
    """An exclusive lock on the folder `folder` itself (never a link), or None when another process holds it or it
    isn't one. The descriptor is the caller's to close."""
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _take_at(root_fd: int, name: str) -> int | None:
    """`_take` for the folder `name` in the folder `root_fd` holds."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=root_fd)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def sweep(root: Path, *, now: float | None = None) -> list[str]:
    """Remove what earlier processes left in `root`: each area no live process holds (its folder's lock taken here)
    that hasn't changed for `RECENT_S`, and any file or link (never ours to keep, a lock file of an earlier build too).
    The root is opened once, never through a link, and everything in it is judged (lstat), locked and removed relative
    to that descriptor (`project_verify._remove_tree(parent=)`), flags and ACLs cleared first, never following a link:
    a folder above swapped for a link meanwhile can't send the removal elsewhere. Returns, and logs, what went; logs
    what is left, which the next start tries again. Never raises for one entry."""
    from server.services.project_verify import _remove_tree
    now = time.time() if now is None else now
    removed: list[str] = []
    left: list[str] = []
    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return removed
    try:
        with os.scandir(root_fd) as entries:
            names = [entry.name for entry in entries]
        for name in names:
            try:
                info = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode):
                    os.unlink(name, dir_fd=root_fd)     # a file or a link in the root
                    removed.append(name)
                    continue
                if now - info.st_mtime < RECENT_S:
                    continue
                fd = _take_at(root_fd, name)
                if fd is None:
                    continue                            # a live process's area
                try:
                    (left if _remove_tree(Path(name), parent=root_fd) else removed).append(name)
                finally:
                    os.close(fd)
            except OSError as exc:
                left.append(name)
                logger.warning("server temp sweep: %s couldn't be removed: %s", root / name, exc)
    finally:
        os.close(root_fd)
    if removed:
        logger.warning("server temp sweep: removed %d left by earlier processes in %s: %s",
                       len(removed), root, ", ".join(sorted(removed)))
    if left:
        logger.warning("server temp sweep: %d left in %s (tried again at the next start): %s",
                       len(left), root, ", ".join(sorted(left)))
    return removed


def _root() -> Path:
    from server.services import run_temp
    from server.services.sandbox_profile import real
    named = run_temp.server_root()
    return real(named.parent) / named.name      # never resolved itself: a link at its name is refused, not followed


def install() -> Path:
    """Move this process's temp into an area of its own (see the module docstring). Called first at start, before
    SQLite opens or a child starts; idempotent. Raises OSError when the root isn't a folder of ours: the caller fails
    the start rather than leave the server's temp where every command reads it."""
    global _area, _lock, _stop
    with _guard:
        if _area is not None:
            return _area
        from server.services import run_temp
        run_temp.anchor()                       # the roots stay in the per-user temp folder, not in the area
        root = _root()
        _private_folder(root)
        sweep(root)
        path = Path(tempfile.mkdtemp(prefix="", dir=root))      # 0700, 8 random characters
        fd = _take(path)
        if fd is None:
            os.rmdir(path)
            raise OSError(f"the server temp area couldn't be locked: {path}")
        _area, _lock = path, fd
        tempfile.tempdir = str(path)
        os.environ["TMPDIR"] = str(path)        # SQLite and the server's helpers
        _stop = threading.Event()
        threading.Thread(target=_keeper, args=(_stop,), name="arslan-server-temp", daemon=True).start()
        return path


def _keeper(stop: threading.Event) -> None:
    while not stop.wait(KEEP_S):
        try:
            keep()
        except Exception:  # noqa: BLE001 — the keeper never dies of one tick; the next tries again
            logger.exception("server temp: the area couldn't be kept")


def keep() -> bool:
    """One keeper tick: touch the root and the area (dirhelper), and when the area is gone or isn't the folder this
    process locked, make it again at the same path, as `install` made it, and lock it. Returns whether it re-made it."""
    global _lock
    with _guard:
        if _area is None or _lock is None:
            return False
        root = _root()
        try:
            here = os.lstat(_area)
            ours = os.fstat(_lock)
            same = stat.S_ISDIR(here.st_mode) and (here.st_dev, here.st_ino) == (ours.st_dev, ours.st_ino)
        except FileNotFoundError:
            same = False
        if same:
            for folder in (root, _area):
                os.utime(folder)
            return False
        _private_folder(root)
        try:
            os.mkdir(_area, 0o700)
        except FileExistsError:
            pass
        _private_folder(_area, make=False)
        fd = _take(_area)
        if fd is None:
            raise OSError(f"the server temp area was made again but couldn't be locked: {_area}")
        os.close(_lock)
        _lock = fd
        logger.warning("server temp: the area %s was gone (removed while the server ran): made again", _area)
        return True


_ROOT_NAME = re.compile(r"arslan-s-[0-9a-f]{12}")


def is_root_name(name: str) -> bool:
    """A server temp root's exact name (`run_temp.server_root`)."""
    return _ROOT_NAME.fullmatch(name) is not None


def _reset_for_tests() -> None:
    """Forget the area (its lock released, the keeper stopped), so a test can install again."""
    global _area, _lock, _stop
    with _guard:
        if _stop is not None:
            _stop.set()
        if _lock is not None:
            os.close(_lock)
        _area = _lock = _stop = None
