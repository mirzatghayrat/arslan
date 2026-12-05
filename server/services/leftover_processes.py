"""A goal's leftover processes, found and never signalled (L7-5i, #991 max review L1; detect-only, the user 11-18).

A command can leave a process running after it returns (`cmd &`, `nohup`, a dev server): `terminal_exec` starts each
command in a session of its own and ends it on a timeout or a stop, not on a normal return (`run_temp` keeps the run's
temp folder for such a process). Before a goal's host check runs a line that declares outputs, such a process could put
the outputs back right after the host removes them, and the host would accept the worker's bytes as its own run's. So
while one is there, the goal's check removes nothing and runs nothing: the goal stops for review, naming each one
(`goal_checks.run`). Nothing is ever signalled: a wrong attribution costs one stop, never another program's process.

What counts as the goal's (#991 max review r2):
- the members of a recorded process group whose leader is alive and started when that run's own record says (an id
  is not reused while any process of its group is left, so a live leader with the recorded start is the same group);
- any process whose environment carries one of the goal's runs' own TMPDIRs (`run_temp.folder`, one `mkdtemp` per
  run, so no other process has it), which also finds one that left its group (`setsid`) and was reparented.
A child that left its group and dropped TMPDIR while its parent lives needs no rule of its own: the parent is the goal's
and stops it (detect-only: one found process is enough).
A process in a recorded group that can't be attributed (the leader is gone and its environment doesn't carry the
run's TMPDIR or can't be read; or the record has no start time) is returned apart: it stops the goal too, named as one
that can't be told apart from another program's. A group whose live leader started at another time is someone else's
now: left alone.

Not found: a process that left its group, lost its parent, and whose environment can't be read (macOS hides it for its
own platform binaries such as /bin/sh) or no longer carries the TMPDIR. That is the disclosed residual: a full fix runs
the host's check where no leftover process can write.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

_SAME_START_S = 2.0


class Unreadable(RuntimeError):
    """The process table couldn't be read: nothing can be said to be gone."""


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    pgid: int
    started: float          # seconds since the epoch
    command: str


def _table(timeout: float = 20) -> list[Proc]:
    """Every live process (zombies write nothing). Raises Unreadable unless this server itself is in it."""
    try:
        out = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,ppid=,pgid=,stat=,lstart=,command="], capture_output=True,
                             text=True, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}, check=False,
                             timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unreadable(str(exc)) from exc
    procs, seen = [], set()
    for line in out.splitlines():
        words = line.split(None, 9)
        if len(words) < 9 or not all(w.isdigit() for w in words[:3]):
            continue
        seen.add(int(words[0]))
        if words[3].startswith("Z"):
            continue
        started = _lstart(words[4:9])
        if started is None:
            continue
        procs.append(Proc(int(words[0]), int(words[1]), int(words[2]), started, words[9] if len(words) > 9 else ""))
    if os.getpid() not in seen or not any(p.pid == os.getpid() for p in procs):
        raise Unreadable("this server is not in the process table, or its row didn't parse")
    return procs


_MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                                       "Dec"), start=1)}


def _lstart(words: list[str]) -> float | None:
    """`ps -o lstart` ("Sat Dec  6 01:29:08 2026", in English: `ps` runs with LC_ALL=C) as seconds since the epoch, by
    fixed tables, never `strptime`, which reads month names in this server's own locale (#1208 review, N3: with de, fr
    or zh no row parsed and the table came back empty)."""
    try:
        _day, month, mday, clock, year = words
        hour, minute, second = (int(x) for x in clock.split(":"))
        return time.mktime((int(year), _MONTHS[month], int(mday), hour, minute, second, 0, 0, -1))
    except (KeyError, ValueError):
        return None


_libc = None


def _tmpdir(pid: int) -> str | None:
    """The process's TMPDIR, read with sysctl(KERN_PROCARGS2) on macOS (/proc on Linux); None when it can't be read
    (another user's process, or a platform binary macOS hides it for)."""
    global _libc
    if not sys.platform.startswith("darwin"):
        try:
            entries = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        except OSError:
            return None
        return next((e[7:].decode("utf-8", errors="replace") for e in entries if e.startswith(b"TMPDIR=")), None)
    _libc = _libc or ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    mib = (ctypes.c_int * 3)(1, 49, pid)                    # CTL_KERN, KERN_PROCARGS2
    size = ctypes.c_size_t(0)
    if _libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value < 4:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if _libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        return None
    return _env_tmpdir(buf.raw[:size.value])


def _env_tmpdir(raw: bytes) -> str | None:
    """TMPDIR from a KERN_PROCARGS2 buffer: argc, the exec path and its NUL padding, then exactly argc strings (empty
    ones too), then the environment (#991 max review r2 S3: an empty argument used to shift it)."""
    if len(raw) < 4:
        return None
    argc = struct.unpack("i", raw[:4])[0]
    at = raw.find(b"\0", 4)
    if at < 0:
        return None
    while at < len(raw) and raw[at] == 0:          # the exec path's padding
        at += 1
    for _ in range(argc):                           # each argument, empty ones included
        end = raw.find(b"\0", at)
        if end < 0:
            return None
        at = end + 1
    for entry in raw[at:].split(b"\0"):
        if not entry:
            break
        if entry.startswith(b"TMPDIR="):
            return entry[7:].decode("utf-8", errors="replace")
    return None


def _ours(procs: list[Proc]) -> set[int]:
    """This server and its ancestors: never ended."""
    mine, pid = set(), os.getpid()
    parents = {p.pid: p.ppid for p in procs}
    while pid and pid not in mine:
        mine.add(pid)
        pid = parents.get(pid, 0)
    return mine


def find(groups: dict[int, tuple[float | None, str | None]], tmpdirs: list[Path], *, root: Path | None = None,
         keys=()) -> tuple[list[Proc], list[Proc]]:
    """(the goal's live processes, the live processes in its recorded groups that can't be attributed). `groups`: each
    recorded group id, with when it started and its command (`run_temp.recorded`). `root` and `keys` (#991 fix-check
    Later 1): a TMPDIR named `run-<key>-*` right under the runs' root is the goal's too, also once that run's folder is
    gone (a setsid'd process of a finished earlier attempt keeps the string)."""
    procs = _table()
    mine, by_pid = _ours(procs), {p.pid: p for p in procs}
    folders = {os.path.realpath(str(path)) for path in tmpdirs}
    base = os.path.realpath(str(root)) if root is not None else None
    prefixes = tuple(f"run-{key}-" for key in keys)

    def carries(pid: int) -> bool:
        tmp = _tmpdir(pid)
        if tmp is None:
            return False
        path = os.path.realpath(tmp.rstrip("/"))
        return path in folders or (base is not None and os.path.dirname(path) == base
                                   and os.path.basename(path).startswith(prefixes) and bool(prefixes))
    picked: set[int] = set()
    unknown: set[int] = set()
    for group, (recorded, _command) in groups.items():
        members = [p for p in procs if p.pgid == group]
        if not members:
            continue
        leader = by_pid.get(group)
        if leader is not None and leader.pgid == group:
            if recorded is not None and abs(leader.started - recorded) <= _SAME_START_S:
                picked |= {p.pid for p in members}
            elif recorded is None:
                unknown |= {p.pid for p in members if not carries(p.pid)}
                picked |= {p.pid for p in members if p.pid not in unknown}
            continue                                # a live leader started at another time: someone else's group
        for p in members:                           # the leader is gone: only what carries the run's TMPDIR
            (picked if carries(p.pid) else unknown).add(p.pid)
    for p in procs:
        if p.pid not in picked and p.pid not in mine and carries(p.pid):
            picked.add(p.pid)
    picked -= mine
    return [by_pid[pid] for pid in sorted(picked)], [by_pid[pid] for pid in sorted(unknown - picked - mine)]


# ── #1194: what one command left running, told on its step ──────────────────────────────────────────────────────────

class _BsdInfo(ctypes.Structure):
    """libproc's `struct proc_bsdinfo` (PROC_PIDTBSDINFO), as <sys/proc_info.h> lays it out."""
    _fields_ = [("flags", ctypes.c_uint32), ("status", ctypes.c_uint32), ("xstatus", ctypes.c_uint32),
                ("pid", ctypes.c_uint32), ("ppid", ctypes.c_uint32), ("uid", ctypes.c_uint32), ("gid", ctypes.c_uint32),
                ("ruid", ctypes.c_uint32), ("rgid", ctypes.c_uint32), ("svuid", ctypes.c_uint32),
                ("svgid", ctypes.c_uint32), ("rfu", ctypes.c_uint32), ("comm", ctypes.c_char * 16),
                ("name", ctypes.c_char * 32), ("nfiles", ctypes.c_uint32), ("pgid", ctypes.c_uint32),
                ("pjobc", ctypes.c_uint32), ("tdev", ctypes.c_uint32), ("tpgid", ctypes.c_uint32),
                ("nice", ctypes.c_int32), ("start_sec", ctypes.c_uint64), ("start_usec", ctypes.c_uint64)]


_SZOMB = 5


def _fast_table() -> list[Proc]:
    """Every live process from libproc (a few milliseconds where `ps` takes a couple of hundred): its command is its
    short name only. Raises OSError where libproc can't be loaded or listed (another platform, a frozen build without it):
    the caller then reads `_table`."""
    lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    size = lib.proc_listpids(1, 0, None, 0)                 # PROC_ALL_PIDS
    if size <= 0:
        raise OSError("proc_listpids failed")
    pids = (ctypes.c_int * (size // 4 + 256))()
    size = lib.proc_listpids(1, 0, pids, ctypes.sizeof(pids))
    info, procs = _BsdInfo(), []
    for pid in pids[:size // 4]:
        if pid and lib.proc_pidinfo(pid, 3, 0, ctypes.byref(info), ctypes.sizeof(info)) == ctypes.sizeof(info) \
                and info.status != _SZOMB:
            procs.append(Proc(info.pid, info.ppid, info.pgid, info.start_sec + info.start_usec / 1e6,
                              info.comm.decode("utf-8", "replace")))
    if not any(p.pid == os.getpid() for p in procs):
        raise OSError("this server is not in libproc's list")
    return procs


def _argv(pid: int) -> str | None:
    """The process's command line (KERN_PROCARGS2), or None."""
    global _libc
    if not sys.platform.startswith("darwin"):
        return None
    _libc = _libc or ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    mib = (ctypes.c_int * 3)(1, 49, pid)
    size = ctypes.c_size_t(0)
    if _libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value < 4:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if _libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        return None
    raw = buf.raw[:size.value]
    argc, at = struct.unpack("i", raw[:4])[0], raw.find(b"\0", 4)
    while 0 <= at < len(raw) and raw[at] == 0:
        at += 1
    words = []
    for _ in range(argc):
        end = raw.find(b"\0", at)
        if end < 0:
            break
        words.append(raw[at:end].decode("utf-8", "replace"))
        at = end + 1
    return " ".join(words) or None


def processes(timeout: float = 2.0) -> list[Proc]:
    """#1194: every live process, from libproc (a few milliseconds), or from `ps` where libproc isn't there (the frozen
    app, another platform), bounded by `timeout`. Raises Unreadable when neither can be read."""
    try:
        return _fast_table()
    except (OSError, AttributeError, ValueError):
        return _table(timeout)


#: Two start times of one process, read by libproc and `ps` (whole seconds), are within this.
_SAME_PROCESS_S = 1.1


def left_by(group: int, tmpdir: str | None, since: float, before: dict[int, float]) -> list[Proc]:
    """#1194: what one command left running when it returned, and only what that command started (the audit on
    d61eec095: never what a process alive before it started, such as a dev server an earlier step left, starts later).

    A candidate is a member of its process group (`group`, its shell's pid) or a process whose environment carries its
    run's TMPDIR (one that left the group with `setsid` but kept its environment), started after it (`since`, with a
    second's slack for `ps`'s whole seconds; for a group member this also closes a reused group id). It is the
    command's only if it wasn't running before the command began (`before`: pid to start time, `processes()` taken
    right before the spawn), no process above it was (its parents up to this server or launchd), and no process
    that was shares its group. The stated residual: a process that leaves its session isn't found if it clears its
    environment, or if it is one of macOS's own programs (sh, bash, perl, sleep…), whose environment macOS doesn't let
    another process read (#1208 review, N1). Detect only. Raises Unreadable when no process list can be read: the
    caller says it couldn't check."""
    procs = processes()
    mine, by_pid = _ours(procs), {p.pid: p for p in procs}

    def earlier(p: Proc) -> bool:
        started = before.get(p.pid)
        return started is not None and abs(started - p.started) <= _SAME_PROCESS_S
    old_groups = {p.pgid for p in procs if earlier(p) and p.pid not in mine}
    folder = os.path.realpath(tmpdir.rstrip("/")) if tmpdir else None

    def descends_from_earlier(p: Proc) -> bool:
        seen, pid = set(), p.ppid
        while pid > 1 and pid not in mine and pid not in seen:
            seen.add(pid)
            parent = by_pid.get(pid)
            if parent is None:
                return False
            if earlier(parent):
                return True
            pid = parent.ppid
        return False
    found = []
    for p in procs:
        if p.pid in mine or p.started < since - 1.0 or earlier(p) or (p.pgid != group and p.pgid in old_groups):
            continue
        ours = p.pgid == group
        if not ours and folder is not None:
            tmp = _tmpdir(p.pid)
            ours = tmp is not None and os.path.realpath(tmp.rstrip("/")) == folder
        if ours and not descends_from_earlier(p):
            found.append(p)
    return [Proc(p.pid, p.ppid, p.pgid, p.started, _argv(p.pid) or p.command) for p in found]
