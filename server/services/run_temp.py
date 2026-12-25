"""Each run's own temp folder, handed to its commands as TMPDIR (SBX-3 §1a, v0.1.64).

Commands used to share the server process's temp folder, and the sandbox let them write the shared
per-user /var/folders/… parent (with the user cache C), /private/tmp and /private/var/tmp. Now a run
gets a 0700 folder of its own under the per-user T folder, and that folder is the only per-user temp a
sandboxed command may write (/tmp and /var/tmp are writable again since D3, v0.1.66-beta.4:
`command_sandbox.shared_tmp`). It sits outside every protected root, because the last rule wins and a
folder under Arslan's data would be denied. Every command of the run shares it.

The folder goes when the run ends, none of its commands is under way (`for_command`: one that was handed back may not
even have started) and nothing they started is left (`_Uses`). A command can leave a process
running (`cmd &`, `nohup`, a dev server, one that daemonizes itself): then the folder stays, and a later run's end or the
next start's `sweep()` removes it once those processes are gone. S3's checkpoint does not cover temp, so this is what
keeps anything a run left in temp from outliving it.

#1263: what counts as "left", so a folder never goes under a live process of its run:
- a process in a process group a command of the run started (recorded, `<folder>.groups`);
- a process holding the run's hold (`<folder>.hold`): each command inherits a descriptor of that file with a shared lock
  on it (`hold`). The lock belongs to the open file, so it lasts while any process that inherited the descriptor lives,
  whatever it does to its group or session (`setsid`, a double fork, `--daemon`), and across a restart of Arslan;
- a live process, started since the run's first command, whose environment carries the folder (or a folder inside it)
  as its TMPDIR, read where macOS lets it be read, or whose working folder is in it. For one that doesn't hold the
  hold: Python's `subprocess` and Node's `child_process` close every descriptor they don't name, so a child they start
  in a session of its own never inherits it;
- can't tell (the lock or the process list can't be read, a hold that couldn't be taken): kept, and logged.
Not seen: a process that left its group, doesn't hold the hold, whose environment can't be read (macOS hides it for its
own programs: `sh`, `bash`, `perl`, `ruby`, `sleep`) or no longer carries TMPDIR, and whose working folder is elsewhere
(a `/bin/sh` loop a Python or Node process started with `start_new_session`, writing to `$TMPDIR/x` from the work
folder). Its folder goes under it, as before #1263; its own temp writes fail, nothing of Arslan's (#1288).
The cost of keeping: a kept folder holds whatever its run wrote in temp until its last process ends, on disk, in the
per-user temp folder. Claude Code leaves `$TMPDIR` alone; this keeps the per-run cleanup and never deletes under a live
writer.

Each folder's records are next to it in the root (`<folder>.groups`, `<folder>.hold`), not inside it:
the folder is the command's to write, the root is not.
"""
from __future__ import annotations

import fcntl
import hashlib
import itertools
import logging
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

_folders: dict[int, Path] = {}
_one_off = itertools.count(-1, -1)          # keys for commands outside any run
#: The folders of commands under way, from before their start to their end, with how many; and those of them whose run
#: is over, which go with the last of these commands.
_busy: dict[Path, int] = {}
_over: set[Path] = set()
#: #1263: folders whose run ended while something of it was left: tried again at each later run's end.
_kept: set[Path] = set()
#: #1263: runs a command started in without a hold (its file couldn't be made): kept for this start, then judged by the
#: sweep without it.
_unheld: set[int] = set()
_unheld_kept: set[Path] = set()             # their folders: never retried in this start (`finish`), judged by `sweep`


#: #1190: the per-user temp folder, as it was before the server moved its own temp (`server_temp.install`), which
#: records it here first. None until then (tests, scripts): `user_temp` reads `tempfile` live, as before #1190.
_anchor: Path | None = None
#: #1190: the server's own temp root, one per data folder, beside the runs' root (`server_root`).
SERVER_PREFIX = "arslan-s-"


def user_temp() -> Path:
    """#1190: the per-user temp folder every root of Arslan's sits in. Once the server has moved its own temp into
    its closed area, `tempfile.gettempdir()` names that area, so the roots are anchored on what it was before
    (`anchor`). A process that inherited a TMPDIR inside a server area (a child of the server) is anchored above it,
    on the per-user temp folder that holds the area's root, never in the area itself."""
    from server.services.sandbox_profile import real
    if _anchor is not None:
        return _anchor
    temp = real(tempfile.gettempdir())
    from server.services.server_temp import is_root_name
    for folder in (temp, *temp.parents):
        if is_root_name(folder.name):           # a server temp root's exact name, nothing merely starting like it
            return folder.parent
    return temp


def anchor() -> Path:
    """Record the per-user temp folder, once, before `tempfile` moves (`server_temp.install`)."""
    global _anchor
    if _anchor is None:
        _anchor = user_temp()
    return _anchor


def _tag() -> str:
    """One per Arslan data folder, so two instances never sweep each other's folders. `config.data_dir` once
    configuration is loaded; before that (the packaged entry and the maintenance process install the server temp
    before it loads, `server_temp`), the pure resolver it calls itself (`profile_paths`): the same folder."""
    import sys
    from server.services.sandbox_profile import real
    if "server.config" in sys.modules:
        from server import config
        folder = config.data_dir()
    else:
        from server.profile_paths import resolve_data_dir
        folder = resolve_data_dir()
    return hashlib.sha256(str(real(folder)).encode()).hexdigest()[:12]


def root() -> Path:
    """Where the runs' folders live: under the per-user temp folder, one root per Arslan data folder,
    so two Arslan instances never sweep each other's runs. #1190: every profile closes it but for the command's own
    run folder (`sandbox_profile.close_private`)."""
    return user_temp() / f"arslan-runs-{_tag()}"


def _beside(prefix: str) -> Path:
    base = root()
    return base.parent / base.name.replace("arslan-runs-", prefix)


def server_root() -> Path:
    """#1190: the server's own temp root, beside the runs' root: each running server's area in it
    (`server_temp`), where `tempfile` and TMPDIR point. Every profile closes it but for a helper's own scratch."""
    return _beside(SERVER_PREFIX)


#: #1190 (PR 2): an area of the commands cache unused this long goes at a start (`sweep_caches`).
CACHE_UNUSED_DAYS = 30
#: An area's name: 16 hex characters of its work folder's identity. Anything else in the cache root (the shared
#: `commands` folder of v0.1.64 to beta.2 among them) is not trusted and goes at a start.
_AREA_NAME = re.compile(r"[0-9a-f]{16}")


def cache_root() -> Path:
    """#1190 (PR 2): the root of the commands caches, next to the runs' root, outside every protected root. Every profile
    closes it (`sandbox_profile.close_private`) but for the command's own area (`cache_area`)."""
    return _beside("arslan-cache-")


#: #1190 (PR 2): the file systems whose folder identity (volume UUID and inode) lasts: they never hand a removed folder's
#: inode to a new one. On any other (FAT, exFAT, SMB, NFS, AFP, one that can't be told) a work folder gets no lasting
#: cache: FAT hands a removed folder's inode on (measured 30 of 30), and a creation time doesn't help (a sandboxed
#: command can set it, and on APFS an ordinary `tar -x` moves it, the #1187 review measured).
_LASTING = frozenset({"apfs", "hfs"})


def _fstypename(fd: int) -> str | None:
    """The file system type of what `fd` holds (`fstatfs`, `f_fstypename`); None where it can't be told."""
    import ctypes
    import sys
    if sys.platform != "darwin":
        return None
    libc = ctypes.CDLL(None, use_errno=True)
    # struct statfs with 64-bit inodes, as arm64 has it: f_fstypename[16] at offset 72. The release is arm64 only; on
    # Intel (`fstatfs` would be the 32-bit-inode struct) the name read here wouldn't match `_LASTING`, so every folder
    # would get a cache of its run's own: slower, never less closed.
    buf = ctypes.create_string_buffer(4096)
    if libc.fstatfs(fd, buf) != 0:
        return None
    return buf.raw[72:88].split(b"\0", 1)[0].decode("ascii", "replace")


def _identity(workspace: Path) -> str | None:
    """A work folder's lasting identity: its volume's UUID and its inode (`project_folders.volume_uuid`), read on one
    descriptor of the folder, so every spelling of it, every link to it and the folder after a rename give the same.
    None, so no lasting cache, where that identity can't be trusted to last: a volume that isn't APFS or HFS+
    (`_LASTING`), a volume with no UUID, or a folder that can't be opened."""
    from server.services.project_folders import volume_uuid
    try:
        fd = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if _fstypename(fd) not in _LASTING:
            return None
        st = os.fstat(fd)
        volume = volume_uuid(fd)
    finally:
        os.close(fd)
    return f"{volume}:{st.st_ino}" if volume else None


#: The name a work folder with no lasting cache and no run gets: never an area's (16 hex), so nothing reopens it.
NO_LASTING_CACHE = "no-lasting-cache"


def cache_area(workspace: Path, temp: Path | None = None) -> Path:
    """#1190 (PR 2): the commands cache of the work folder `workspace`, one per work folder by identity (`_identity`),
    instead of one for every command of every conversation: what one work folder's commands write in it (a package, a
    build) is run only by commands in that same folder, which can already write each other's files. Named only, never
    raises (the profile and the gate name it): `<cache root, not resolved itself>/<16 hex>`. `use_cache_area` makes it
    ready for a command.

    A work folder with no lasting identity (a USB stick, an SD card, a network share, `_identity`) gets a fresh cache of
    its run's own (`run_cache`), in the cache root beside the lasting areas, not in the run's temp folder (where a file
    a command left at its name would stop the run's later commands), removed when the run ends: nothing outlives the
    run, so nothing can be inherited. With no `temp`, a name no profile reopens (`NO_LASTING_CACHE`)."""
    from server.services.sandbox_profile import real
    named = cache_root()
    key = _identity(workspace)
    if key is None:
        return run_cache(temp) if temp is not None else real(named.parent) / named.name / NO_LASTING_CACHE
    return real(named.parent) / named.name / hashlib.sha256(key.encode()).hexdigest()[:16]


def run_cache(temp: Path) -> Path:
    """#1190 (PR 2): the cache of the run whose temp folder is `temp`, for a work folder with no lasting cache:
    `<cache root>/<16 hex of the run folder>-run`, closed like every area and reopened for that run's commands by its
    own name (`sandbox_profile._own_cache_area`). No stamp: the run's end removes it (`finish`), and a start removes one
    a crash left (`sweep_caches`: not an area)."""
    from server.services.sandbox_profile import real
    named = cache_root()
    return real(named.parent) / named.name / (hashlib.sha256(str(real(temp)).encode()).hexdigest()[:16] + "-run")


def is_lasting_area(path: Path) -> bool:
    """`path` is a lasting cache area (`cache_area`'s 16-hex name in the cache root), not a run's own cache."""
    return _AREA_NAME.fullmatch(Path(path).name) is not None and Path(path).parent.name == cache_root().name


def use_cache_area(workspace: Path, temp: Path | None = None) -> Path:
    """`cache_area`, for a command about to run. A lasting area: the cache root made 0700 and ours (OSError when it
    isn't a folder of ours: a link or a file there; the command is refused and says so), and the use stamped beside the
    area, in the root (`<area>.used`, which no command can reach), for the 30-day sweep. A run's own cache needs neither.
    The area itself is made by `command_sandbox.cache_environment`, which refuses one that isn't a folder of ours."""
    area = cache_area(workspace, temp)
    if area.name == NO_LASTING_CACHE:
        raise OSError(f"no cache for a work folder with no lasting identity outside a run: {workspace}")
    base, name = area.parent, area.name
    _private_root(base)
    if not is_lasting_area(area):
        return area                     # a run's own: no stamp
    stamp = base / f"{name}.used"
    try:
        fd = os.open(stamp, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        os.close(fd)
        os.utime(stamp, follow_symlinks=False)
    except OSError:
        logger.warning("commands cache: the use of %s couldn't be stamped", area)
    return area


def _private_root(path: Path) -> None:
    """`path` a 0700 folder of ours, or OSError (a link, a file, someone else's folder is refused, never used)."""
    import stat
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(f"refusing a cache root that isn't a folder of ours: {path}")
    if stat.S_IMODE(info.st_mode) & 0o077:
        os.chmod(path, 0o700)


def sweep_caches(*, now: float | None = None, keep: frozenset[str] = frozenset()) -> tuple[list[str], list[str]]:
    """At start: in the cache root, opened once and never through a link, everything is judged by lstat and removed
    relative to that descriptor, flags and ACLs cleared first, never following a link (`project_verify._remove_tree`):
    - anything that isn't an area or an area's stamp: the shared cache of v0.1.64 to beta.2 (`commands`), which every
      command could write, so nothing in it is trusted;
    - an area whose stamp is older than `CACHE_UNUSED_DAYS`, or that has none, and its stamp; a stamp with no area.
    Whatever can't be removed stays in the root, which every profile closes, and is reported. Returns (removed, left);
    logs both. Never raises for one entry. `keep` (#1263): the names of runs' own caches whose temp folder is kept for a
    live leftover (`sweep`): kept with it."""
    import stat
    import time
    from server.services.project_verify import _remove_tree
    from server.services.sandbox_profile import real
    now = time.time() if now is None else now
    named = cache_root()
    removed: list[str] = []
    left: list[str] = []
    try:
        root_fd = os.open(real(named.parent) / named.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return removed, left
    except OSError as exc:      # a link or a file at its name: named once, here; each sandboxed command is refused
        logger.warning("commands cache: %s isn't a folder of ours (%s); every sandboxed command (its cache, lasting or "
                       "its run's own, is in there) is refused until it is removed", named, exc)
        return removed, left
    try:
        with os.scandir(root_fd) as entries:
            names = sorted(entry.name for entry in entries)
        stamps = {n[:-5] for n in names if n.endswith(".used") and _AREA_NAME.fullmatch(n[:-5])}
        for name in names:
            try:
                try:
                    info = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue                                    # a stamp removed with its area above
                if name in keep:
                    continue                                    # #1263: a kept run's own cache
                if name.endswith(".used") and name[:-5] in stamps:
                    if name[:-5] not in names:
                        os.unlink(name, dir_fd=root_fd)         # a stamp with no area
                    continue
                if _AREA_NAME.fullmatch(name) and stat.S_ISDIR(info.st_mode) and name in stamps:
                    used = os.stat(f"{name}.used", dir_fd=root_fd, follow_symlinks=False).st_mtime
                    if now - used < CACHE_UNUSED_DAYS * 86400:
                        continue                                # in use: kept
                if stat.S_ISDIR(info.st_mode):
                    gone = not _remove_tree(Path(name), parent=root_fd)
                else:
                    os.unlink(name, dir_fd=root_fd)
                    gone = True
                (removed if gone else left).append(name)
                if gone and name in stamps:
                    os.unlink(f"{name}.used", dir_fd=root_fd)
            except OSError as exc:
                left.append(name)
                logger.warning("commands cache sweep: %s couldn't be removed: %s", named / name, exc)
    finally:
        os.close(root_fd)
    if removed:
        logger.warning("commands cache sweep: removed %s from %s (an untrusted earlier cache, or unused for %d days)",
                       ", ".join(removed), named, CACHE_UNUSED_DAYS)
    if left:
        logger.warning("commands cache sweep: %s left in %s, closed to every command; tried again at the next start",
                       ", ".join(left), named)
    return removed, left


def verify_root() -> Path:
    """#1188: where verify keeps each run's own area (its copy of the project, its temp and its cache), next to the runs'
    root and named like it. Every profile Arslan writes closes it (`sandbox_profile.close_private`); a verify run's own
    profile reopens only its own area. Named, not made (`project_verify` makes it, 0700 and ours)."""
    return _beside("arslan-verify-")


def folder(key: int) -> Path:
    """The folder of run `key` (a run id), made on first use: 0700, resolved."""
    path = _folders.get(key)
    if path is None or not path.is_dir():
        base = root()
        base.mkdir(mode=0o700, exist_ok=True)
        path = Path(tempfile.mkdtemp(prefix=f"run-{key}-", dir=base)).resolve()     # mkdtemp makes it 0700
        _folders[key] = path
    return path


def _record(path: Path) -> Path:
    return path.with_name(path.name + ".groups")


def _hold_file(path: Path) -> Path:
    return path.with_name(path.name + ".hold")


def hold(key: int | None) -> int | None:
    """#1263: a new descriptor of run `key`'s hold file with a shared lock on it, for one command to inherit (`pass_fds`);
    the caller closes its own copy once the command has started. Close-on-exec here, so nothing else Arslan starts gets
    it. None outside a run's folder (a verify run's own area) or when the file can't be made: then the run is kept for
    this start (`_unheld`) and logged."""
    path = _folders.get(key) if key is not None else None
    if path is None:
        return None
    try:
        fd = os.open(_hold_file(path), os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError as exc:
        _unheld.add(key)
        logger.warning("run temp: %s's hold couldn't be made (%s); the folder is kept until the next start", path, exc)
        return None
    try:
        # Never waits: a command of the run can take its inherited descriptor's lock exclusive (seatbelt doesn't refuse
        # `flock`), and a wait here would stop the server's event loop while that process lives (#1286 review P2).
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        _unheld.add(key)
        logger.warning("run temp: %s's hold couldn't be locked (%s); the command starts without it and the folder is "
                       "kept until the next start", path, exc)
        return None
    return fd


def _held(path: Path) -> bool | None:
    """#1263: a live process still holds run `path`'s hold (a descriptor a command inherited). None: can't tell."""
    try:
        fd = os.open(_hold_file(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return False                    # no command of the run started with one
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False                    # released when the descriptor closes
    except BlockingIOError:
        return True
    except OSError:
        return None
    finally:
        os.close(fd)


def started(key: int, group: int, command: str | None = None) -> None:
    """A command of run `key` started process group `group`. L7-5i: the run's own record keeps when, and what it ran
    (`<group> <start> <command, base64>` per line), for a goal's host check that has to end a leftover process first
    and name one it can't (`leftover_processes`); per run, so a group id the system reuses for another run's command
    never takes this one's start time (#991 max review r2)."""
    import base64
    import time
    path = _folders.get(key)
    if path is not None:
        text = base64.b64encode((command or "")[:300].encode("utf-8", errors="replace")).decode("ascii")
        with open(_record(path), "a", encoding="utf-8") as out:
            out.write(f"{group} {time.time():.3f} {text}\n")


def _records(path: Path) -> dict[int, tuple[float | None, str | None]]:
    """Each recorded group of the run at `path`: when it started and its command (None for a line from before L7-5i,
    which has the group alone)."""
    import base64
    try:
        lines = _record(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    out: dict[int, tuple[float | None, str | None]] = {}
    for line in lines:
        words = line.split()
        if not words or not words[0].isdigit():
            continue
        start = command = None
        try:
            start = float(words[1]) if len(words) > 1 else None
            command = base64.b64decode(words[2]).decode("utf-8", errors="replace") if len(words) > 2 else None
        except ValueError:
            start = command = None
        out[int(words[0])] = (start, command)
    return out


def _groups(path: Path) -> list[int]:
    return list(_records(path))


def recorded(keys) -> tuple[dict[int, tuple[float | None, str | None]], list[Path]]:
    """L7-5i: the process groups the commands of runs `keys` started, each with when it started and its command (from
    that run's own record), and those runs' temp folders. A finished run's folder is still there while a group of it
    is (`finish`)."""
    base = root()
    folders: list[Path] = []
    for key in keys:
        path = _folders.get(key)
        if path is not None:
            folders.append(path)
        elif base.is_dir():
            folders += [p for p in base.glob(f"run-{key}-*") if p.is_dir() and not p.is_symlink()]
    groups: dict[int, tuple[float | None, str | None]] = {}
    for path in folders:
        groups.update(_records(path))
    return groups, folders


def _alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True             # someone else's group now (a reused id): keep the folder, the safe way
    return True


#: #1263: a process carrying a run's TMPDIR started at or after the run's first command; `ps` gives whole seconds.
_SINCE_SLACK_S = 2.0


class _Uses:
    """#1263: what is left of runs, read once for every folder judged at one moment (a run's end, a start)."""

    def __init__(self) -> None:
        self._procs = None
        self._failed: str | None = None

    def _processes(self):
        from server.services import leftover_processes
        if self._procs is None and self._failed is None:
            try:
                self._procs = leftover_processes.processes()
            except Exception as exc:  # noqa: BLE001 — can't tell: every folder judged now is kept
                self._failed = f"the process list couldn't be read ({exc})"
        return self._procs

    def why(self, path: Path) -> str | None:
        """Why run `path`'s folder must stay, or None when nothing of its run is left. Never raises: anything that goes
        wrong is "can't tell", and the folder stays."""
        try:
            return self._why(path)
        except Exception as exc:  # noqa: BLE001 — can't tell: kept
            return f"can't tell: {type(exc).__name__}: {exc}"

    def _why(self, path: Path) -> str | None:
        from server.services import leftover_processes
        records = _records(path)
        if any(_alive(group) for group in records):
            return "a process group its commands started is still there"
        held = _held(path)
        if held is None:
            return "can't tell: its hold couldn't be read"
        if held:
            return "a process its commands started is still running (it holds the run's hold)"
        starts = [start for start, _command in records.values() if start is not None]
        if not records:
            return None                 # no command of the run ever started
        procs = self._processes()
        if procs is None:
            return f"can't tell: {self._failed}"
        since = min(starts) - _SINCE_SLACK_S if len(starts) == len(records) else 0.0
        own = os.getpid()
        for proc in procs:
            if proc.pid == own or proc.started < since:
                continue
            if _inside(leftover_processes._tmpdir(proc.pid), path):
                return f"a process its commands started is still running (pid {proc.pid}, TMPDIR)"
            if _inside(leftover_processes.cwd(proc.pid), path):
                return f"a process its commands started is still running (pid {proc.pid}, working folder)"
        return None


def _inside(name: str | None, folder: Path) -> bool:
    """#1263: `name` (a process's TMPDIR or working folder, as it reports it) is the run folder `folder` or inside it, by
    the string alone: the folders handed out are resolved (`folder`), and nothing is resolved here, so a name a process
    crafted (a chain of links) costs nothing (#1286 review P2: `realpath` raised RecursionError)."""
    if not name:
        return False
    base = str(folder)
    name = name.rstrip("/") or "/"
    return name == base or name.startswith(base + "/")


def _remove(path: Path) -> None:
    """#1190: by descriptors, each entry's flags and ACL cleared first, never following a link the command left
    inside (`project_verify._remove_tree`), so a command can't make its run's cleanup fail by `chflags uchg` or an ACL
    (the profile no longer refuses those: a deny of them broke `shutil.copy2`). What is left keeps its record, so the
    next start's sweep tries again; it is logged."""
    from server.services.project_verify import _remove_tree
    if _remove_tree(path):
        logger.warning("run temp: %s couldn't be removed whole; the next start tries again", path)
        return
    _record(path).unlink(missing_ok=True)
    _hold_file(path).unlink(missing_ok=True)


def finish(key: int | None) -> None:
    """Run `key` ended, however it ended: its folder goes now, or once the last of its commands under way has ended
    (`for_command`), unless something its commands started is left (`_Uses`); then it is kept, logged, and tried again
    at each later run's end and at the next start (#1263). Folders kept earlier are tried again here too."""
    path = _folders.get(key) if key is not None else None
    if path in _busy:
        _over.add(path)
        path = None
    elif path is not None:
        del _folders[key]
    uses = _Uses()
    if path is not None:
        why = "can't tell: a command of it started without a hold" if key in _unheld else uses.why(path)
        if key in _unheld:
            _unheld_kept.add(path)
        _unheld.discard(key)
        if why is None:
            _remove(path)
            _remove_run_cache(path)
        else:
            _kept.add(path)
            logger.warning("run temp: %s kept: %s. It goes at %s once nothing of its run is left", path, why,
                           "the next start" if path in _unheld_kept else "a later run's end or the next start")
    for earlier in sorted(_kept - {path} - _unheld_kept):
        if not os.path.lexists(earlier):
            _kept.discard(earlier)
        elif uses.why(earlier) is None:
            _kept.discard(earlier)
            _remove(earlier)
            _remove_run_cache(earlier)


def _remove_run_cache(temp: Path) -> None:
    """#1190 (PR 2): the run's own cache (`run_cache`), when it has one, goes with its temp folder; removed relative to
    the cache root's descriptor, never following a link. What is left the next start removes."""
    from server.services.project_verify import _remove_tree
    area = run_cache(temp)
    try:
        root_fd = os.open(area.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return
    try:
        if os.path.lexists(area) and _remove_tree(Path(area.name), parent=root_fd):
            logger.warning("commands cache: the run's own cache %s couldn't be removed whole; the next start tries", area)
    except OSError:
        logger.warning("commands cache: the run's own cache %s couldn't be removed; the next start tries", area)
    finally:
        os.close(root_fd)


@contextmanager
def for_command(run_id: int | None) -> Iterator[tuple[int, Path]]:
    """The key and temp folder for one command: its run's, or, outside any run, a folder of its own that
    goes with it. A run that ends before this command does leaves it the folder (`finish`)."""
    key = run_id if run_id is not None else next(_one_off)
    path = folder(key)
    _busy[path] = _busy.get(path, 0) + 1
    try:
        yield key, path
    finally:
        _busy[path] -= 1
        if not _busy[path]:
            del _busy[path]
            if run_id is None or path in _over:
                _over.discard(path)
                finish(key)


def sweep() -> int:
    """At start: remove every folder (and its records) an earlier start left once nothing of its run is left (`_Uses`,
    #1263); a folder kept is logged with why. Returns how many folders went. #1190 (PR 2): the commands caches are
    swept too (`sweep_caches`), after the runs' folders, so a kept run keeps its own cache."""
    removed = 0
    try:
        removed = _sweep_runs()
    finally:
        try:
            sweep_caches(keep=frozenset(run_cache(path).name for path in (*_kept, *_folders.values())))
        except Exception:  # noqa: BLE001 — never blocks a start; logged
            logger.exception("commands cache sweep failed")
    return removed


def _sweep_runs() -> int:
    base = root()
    if not base.is_dir():
        return 0
    live = set(_folders.values())
    removed = 0
    uses = _Uses()
    for path in sorted(base.iterdir()):
        if path.suffix in (".groups", ".hold"):
            if not path.with_suffix("").exists():
                path.unlink(missing_ok=True)
            continue
        if path.is_symlink() or not path.is_dir() or path in live:
            continue
        why = uses.why(path)
        if why is None:
            _remove(path)
            _kept.discard(path)
            removed += 1
        elif path not in _kept:
            _kept.add(path)
            logger.warning("run temp: %s kept at start: %s", path, why)
    return removed


def _reset_for_tests() -> None:
    global _anchor
    _folders.clear()
    _busy.clear()
    _over.clear()
    _kept.clear()
    _unheld.clear()
    _unheld_kept.clear()
    _anchor = None
