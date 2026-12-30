"""What is running on this Mac, read by Arslan itself (v0.1.69, W7 6.2): the `process` tool's `running`.

A command can't ask: `ps` and `top` are setuid root, which no sandbox profile starts, and the process list of `pgrep`
is closed in the sandbox. So the model asked to leave the sandbox, with a card the user can't judge. This answers with
no card, from libproc, in a fixed shape:

- any process: its name and number; for this user's own ones (macOS tells an ordinary program no more of another
  user's) its CPU, its memory and the local ports it listens on;
- one that a command of this conversation started: `started_here`, and the command as the model wrote it;
- one that only descends from such a one, or carries its marker: that, and no more. What the user opens later in an app
  or a server that a command launched is his, and the model must not take it for its own.

No process's arguments, environment or working folder are read here, this conversation's own ones included. A process
chooses its own name, so the answer is outside content (`untrusted.counts_as_external`). Nothing here is logged, and an
error names no process."""
from __future__ import annotations

import ctypes
import functools
import os
import struct
import sys
import threading
import time
from dataclasses import dataclass

from server.services import peer_process
from server.services.leftover_processes import _SZOMB, _BsdInfo, _ours

ROWS = 20                       # by what was asked; OWN_ROWS more of this conversation's own that didn't make them
OWN_ROWS = 10
PORTS = 10                      # of one process
SAMPLE_S = 0.4                  # CPU is what was used between two readings
WAIT_S = 5.0                    # for another reading to end
SORTS = ("cpu", "memory", "port")
#: libproc's struct rusage_info_v0: user and system time (mach units), the footprint Activity Monitor shows as Memory,
#: and when the process started.
_RUSAGE_SIZE, _TIMES, _FOOTPRINT, _BEGAN = 96, 16, 72, 80

#: {(pid, its start): (conversation, run, the command that started it, whether it led its process group by then)}; no
#: command: it only descends from one. In memory: Arslan stops its background commands when it quits, and what outlives
#: that shows its name only.
_started: dict[tuple[int, float], tuple[str, int | None, str | None, bool]] = {}
_one = threading.Lock()         # one reading at a time: one that hangs holds one thread, not one for each call


NOTE = "Arslan itself is left out."
DESCENDS_NOTE = (" started_here: a command of this conversation started it. descends_from_started: it only came from such a "
                 "process and may be the user's by now, so it isn't yours to stop.")
NAME_ONLY_NOTE = " Without CPU and memory: another user's process, of which macOS tells only name and pid."


class Unreadable(RuntimeError):
    """The process list couldn't be read. Its text names no process."""


@dataclass(frozen=True)
class _Proc:
    pid: int
    ppid: int
    pgid: int
    name: str
    start: float | None         # None: another user's, of which macOS gives name and number only


def _leads(pid: int) -> bool:
    try:
        return os.getpgid(pid) == pid
    except OSError:
        return False


def keep(conversation: str | None, run_id: int | None, command: str | None, procs) -> None:
    """`procs`, each (pid, its start), are processes this conversation's `command` started (None: that descend from one)."""
    for known in [one for one in list(_started) if peer_process.started_at(one[0]) != one[1]]:
        _started.pop(known, None)                       # ended
    if conversation:
        _started.update({(pid, start): (conversation, run_id, command, _leads(pid)) for pid, start in procs
                         if start is not None})


def keep_group(conversation: str | None, run_id: int | None, command: str, group: int) -> None:
    """A command's shell ended while its output is still held: its process group, now, while its number is its own."""
    keep(conversation, run_id, command, [(p.pid, p.start) for p in _table() if p.pgid == group])


def _text(raw: bytes) -> str:
    from server.orchestrator.untrusted import clean_name
    return clean_name(raw.decode("utf-8", "replace"), 32)


def _table() -> list[_Proc]:
    lib = peer_process._libproc()
    size = lib.proc_listpids(1, 0, None, 0)             # PROC_ALL_PIDS
    pids = (ctypes.c_int * (max(size, 0) // 4 + 256))()
    size = lib.proc_listpids(1, 0, pids, ctypes.sizeof(pids))
    info, short, procs = _BsdInfo(), ctypes.create_string_buffer(peer_process._SHORT_INFO_SIZE), []
    for pid in pids[:max(size, 0) // 4]:
        if pid <= 0:
            continue
        if lib.proc_pidinfo(pid, 3, 0, ctypes.byref(info), ctypes.sizeof(info)) == ctypes.sizeof(info):
            if info.status != _SZOMB:
                procs.append(_Proc(pid, info.ppid, info.pgid, _text(info.name or info.comm),
                                   info.start_sec + info.start_usec / 1e6))
        elif lib.proc_pidinfo(pid, peer_process._SHORT_BSD_INFO, 0, short, len(short)) == len(short):
            _, ppid, pgid, status, comm = struct.unpack_from("=IIII16s", short.raw)
            if status != _SZOMB:
                procs.append(_Proc(pid, ppid, pgid, _text(comm.split(b"\0", 1)[0]), None))
    if not any(p.pid == os.getpid() for p in procs):
        raise Unreadable("the process list can't be read")
    return procs


@functools.cache
def _ns_per_unit() -> float:
    base = (ctypes.c_uint32 * 2)()
    ctypes.CDLL(None).mach_timebase_info(base)
    return base[0] / base[1]


def _use(pid: int) -> tuple[float, int, int, int] | None:
    """(CPU time so far in ns, memory in bytes, when it began, when this was read in ns), or None."""
    raw = ctypes.create_string_buffer(_RUSAGE_SIZE)
    if peer_process._libproc().proc_pid_rusage(pid, 0, raw) != 0:
        return None
    user, system = struct.unpack_from("=QQ", raw.raw, _TIMES)
    return ((user + system) * _ns_per_unit(), struct.unpack_from("=Q", raw.raw, _FOOTPRINT)[0],
            struct.unpack_from("=Q", raw.raw, _BEGAN)[0], time.monotonic_ns())


def _ports(pid: int) -> list[int]:
    """The local TCP ports it listens on; no address, and nothing of a connection."""
    return sorted({local for state, _foreign, local, _raw in peer_process.tcp_sockets(pid)
                   if state == peer_process.LISTEN})


def listening(groups: set[int]) -> set[int]:
    """Those of these process groups in which a process listens on a TCP port now. Raises as `read` does."""
    if sys.platform != "darwin":
        raise Unreadable("only macOS is read")
    return {p.pgid for p in _table() if p.pgid in groups and _ports(p.pid)}


def _own(procs: list[_Proc], conversation: str | None) -> dict[int, tuple[str, int | None, str | None, bool]]:
    """{pid: its entry as `_started` has them}: the kept ones and, while its shell runs, a command's process group, which
    it started; and what descends from any of these. A group that a kept one made for itself later isn't the command's."""
    found: dict[int, tuple[str, int | None, str | None, bool]] = {}
    for p in sorted((p for p in procs if p.start is not None), key=lambda p: p.start):       # a parent before its child
        kept, lead = _started.get((p.pid, p.start)), found.get(p.pgid)
        if kept and kept[0] == conversation:
            found[p.pid] = kept
        elif lead and lead[2] is not None and lead[3]:
            found[p.pid] = lead
        elif parent := found.get(p.ppid):
            found[p.pid] = (*parent[:2], None, False)
    return found


def read(sort: str, name: str, conversation: str | None) -> dict:
    """The answer. Raises Unreadable, or whatever libproc's loading raises; the executor says neither's text."""
    if sys.platform != "darwin":
        raise Unreadable("only macOS is read")
    if not _one.acquire(timeout=WAIT_S):
        raise Unreadable("another reading hasn't ended")
    try:
        return _read(sort, name, conversation)
    finally:
        _one.release()


def _read(sort: str, name: str, conversation: str | None) -> dict:
    from server.services import run_redact, terminal_exec
    before = {p.pid: _use(p.pid) for p in _table() if p.start is not None}
    time.sleep(SAMPLE_S)
    procs = _table()
    own, arslan = _own(procs, conversation), _ours(procs) - {1}         # launchd is every app's ancestor
    wanted = name.casefold()
    rows = []
    for p in procs:
        if p.pid in arslan or (wanted and wanted not in p.name.casefold()):
            continue
        row: dict = {"pid": p.pid, "name": p.name}
        now, then = (_use(p.pid), before.get(p.pid)) if p.start is not None else (None, None)
        if now is not None:
            if then is not None and then[2] == now[2] and now[3] > then[3]:
                row["cpu_percent"] = round(max(0.0, now[0] - then[0]) / (now[3] - then[3]) * 100, 1)
            row["memory_mb"] = round(now[1] / 1048576, 1)
        rows.append((p, row))
    if sort == "port":
        for p, row in rows:
            if p.start is not None and (ports := _ports(p.pid)):
                row["ports"] = ports[:PORTS]
        rows = [one for one in rows if "ports" in one[1]]
        rows.sort(key=lambda one: one[1]["ports"][0])
    else:
        key = "memory_mb" if sort == "memory" else "cpu_percent"
        rows.sort(key=lambda one: -one[1].get(key, -1.0))
    shown = rows[:ROWS] + [one for one in rows[ROWS:] if one[0].pid in own][:OWN_ROWS]
    out: list[dict] = []
    for p, row in shown:
        if p.start is not None and peer_process.started_at(p.pid) != p.start:
            continue                                    # it ended while this was read
        if sort != "port" and p.start is not None and (ports := _ports(p.pid)):
            row["ports"] = ports[:PORTS]
        if p.pid in own:
            _, run_id, command, _ = own[p.pid]
            row["descends_from_started" if command is None else "started_here"] = True
            if command is not None and not run_redact.was_erased(run_id):
                row["command_as_written"] = terminal_exec.brief(command)
        out.append(row)
    answer = {"ok": True, "processes": out, "note": NOTE}
    if len(rows) > len(shown):
        answer["more"] = len(rows) - len(shown)
    if any("descends_from_started" in row for row in out):
        answer["note"] += DESCENDS_NOTE
    if any("memory_mb" not in row for row in out):
        answer["note"] += NAME_ONLY_NOTE
    return answer
