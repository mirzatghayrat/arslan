"""Background commands (L6, #1266): a command that keeps running after its `run_command` call returns.

Two ways in, as Claude Code's Bash tool (https://code.claude.com/docs/en/tools-reference, read 2026-12-12):
- `run_in_background`: the call returns once the command has started, with its task id and its log;
- a foreground command still running at its time limit is moved here instead of being stopped (Claude Code moves it
  unless it starts with `sleep`), and the call returns what it printed so far.

A task is the same `terminal_exec.run` the foreground command was: the same gate decision, sandbox profile, proxy
token and temp folder, all ended by that call's own cleanup when the process ends. Nothing in a repository is put back
when it ends (#1266 row 12, #1267): a change the user makes to a repository's settings or hooks while it runs stays.
When Arslan's check of its result (`terminal_exec.explain`) finds git couldn't change a protected file, HR-1's note,
which also makes the conversation's next `git add` or `commit` ask first, is in its end note (`git_told`), as it is
beside a foreground command's output. Nothing is re-judged and nothing is widened by running longer. What this adds
is bookkeeping: an id, a bounded log on disk, a life limit, a stop, the list the user sees, and what happens when it
ends.

Life (Claude Code's numbers): a task a chat turn started or moved has no time limit; it runs until it ends, the user or
the model stops it, its conversation is deleted, or Arslan quits. One started or moved where nobody sent the turn (a
background job, the turn an earlier task's end woke, a scheduled run) is unattended: it stops 30 min after it started
in the background (for a moved one, 30 min after the move). Ending a chat-started task posts one note in its
conversation and, when nothing else runs there, wakes one turn to look at it; an unattended one posts its note and
wakes nothing, so a woken turn can't keep a command alive by starting it again.

Never moved, and stopped at the time limit as before, because the risk each names outlives the call:
- a command under the `git_config` permission (HR-1b): the lift of the repository's settings is for its one call, and
  nothing it started runs on after it (`terminal_exec._end_group`); nothing is put back;
- a command Arslan can't read (#1149): what it left is ended when it returns, so it can't later reach a port Arslan
  opened after it started;
- a command under a once-only app-data grant (SBX-5b): the folder it reopens is for that one call;
- a goal's own check (`goal_checks`): its verdict is the command's end;
- `sleep …`, as Claude Code.

A background task's command ends when its output does: a server it started with `&` keeps the task running (listed,
stoppable, within its limit). A foreground call returns when its shell ends (#1252); what it left holding the output
is stopped at the call's time limit, or when Arslan quits or the conversation is deleted (`terminal_exec.end_held`).

Only this server's own tasks are listed or stopped: a stop cancels the task's `terminal_exec.run`, which ends the
process group that call started (`terminal_exec._kill_group`). Crash recovery stops a recorded group only when its
leader is alive with the recorded start time (`_boot_sweep`), so a reused id is never signalled. A child that leaves
the group (`setsid`, a double fork) is not stopped; #1208's notice names what a command left, as before.
"""
from __future__ import annotations

import asyncio
import collections
import codecs
import contextvars
import itertools
import json
import logging
import os
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

UNATTENDED_LIFE_S = 30 * 60          # Claude Code: unattended background commands, 30 min
LOG_CAP_BYTES = 64 * 1024 * 1024     # the log on disk: past this its head is kept and its last TAIL_BYTES added at the end
TAIL_BYTES = 1024 * 1024
MEMORY_BYTES = 1024 * 1024           # a foreground command's output before a move, head and tail
READ_CHARS = 30_000                  # one `process read`, as terminal_exec.MAX_OUTPUT_CHARS
NOTE_LINES = 5
NOTE_CHARS = 1500
KEEP_ENDED = 20                      # ended tasks listed per conversation
STOP_ALL_S = 10.0

ACTIVE = ("starting", "running")


def _not_moved(command: str) -> bool:
    """Claude Code: a command that starts with `sleep` is stopped at its time limit, not moved."""
    words = command.strip().split(None, 1)
    return bool(words) and words[0] == "sleep"


class Log:
    """One task's output as it comes: in memory (head and tail) until it is a background task, then on disk in the
    tool outputs folder (read with read_file, or `process read`), at most LOG_CAP_BYTES, then its last TAIL_BYTES."""

    def __init__(self):
        self.path: Path | None = None
        self._fd: int | None = None
        self.written = 0
        self.skipped = 0
        self.closed = False
        self._head = bytearray()
        self._tail: collections.deque[bytes] = collections.deque()
        self._tail_len = 0

    def _keep_tail(self, chunk: bytes, limit: int) -> None:
        self._tail.append(chunk)
        self._tail_len += len(chunk)
        while self._tail_len > limit:
            first = self._tail[0]
            cut = min(len(first), self._tail_len - limit)
            if cut == len(first):
                self._tail.popleft()
            else:
                self._tail[0] = first[cut:]
            self._tail_len -= cut
            self.skipped += cut

    def write(self, chunk: bytes) -> None:
        if self.closed or not chunk:
            return
        if self._fd is None:                    # before a move: head and tail in memory
            room = MEMORY_BYTES // 2 - len(self._head)
            if room > 0:
                self._head += chunk[:room]
                chunk = chunk[room:]
            if chunk:
                self._keep_tail(chunk, MEMORY_BYTES // 2)
            return
        room = LOG_CAP_BYTES - self.written
        if room > 0:
            part = chunk[:room]
            try:
                os.write(self._fd, part)
                self.written += len(part)
            except OSError:
                self.closed = True
                return
            chunk = chunk[room:]
        if chunk:
            self._keep_tail(chunk, TAIL_BYTES)

    def discard(self) -> None:
        """Its command ended in the foreground: nothing of it is kept."""
        self.closed = True
        self._head, self._tail, self._tail_len = bytearray(), collections.deque(), 0

    @property
    def capped(self) -> bool:
        return self._fd is not None and self.written >= LOG_CAP_BYTES

    def memory(self) -> bytes:
        gap = f"\n… [{self.skipped} bytes not kept] …\n".encode() if self.skipped else b""
        return bytes(self._head) + gap + b"".join(self._tail)

    def spill(self) -> Path:
        """To disk from now on, starting with what is in memory."""
        if self._fd is not None:
            return self.path
        from server.services import tool_outputs
        path = tool_outputs.new_path("background")
        self._fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND, 0o600)
        self.path = path            # round 2: only a file that exists is named
        tool_outputs._remember(self.path)       # the conversation's own copies: its commands may read the file too
        kept, self._head, self._tail, self._tail_len, self.skipped = self.memory(), bytearray(), collections.deque(), 0, 0
        self.write(kept)
        return self.path

    def close(self) -> None:
        """Ended: what was past the cap ends the file, after a line saying how much is not kept."""
        if self.closed:
            return
        self.closed = True
        if self._fd is None:
            return
        try:
            if self._tail_len:
                os.write(self._fd, f"\n… [{self.skipped} bytes not kept: the log keeps its first "
                                   f"{LOG_CAP_BYTES // (1024 * 1024)} MiB and its end] …\n".encode() + b"".join(self._tail))
        except OSError:
            pass
        finally:
            os.close(self._fd)
            self._tail.clear()
            self._tail_len = 0

    def tail_text(self, lines: int = NOTE_LINES, chars: int = NOTE_CHARS) -> str:
        if self.path is not None and self.path.is_file():
            try:
                with open(self.path, "rb") as handle:
                    handle.seek(max(0, self.path.stat().st_size - chars * 4))
                    data = handle.read()
            except OSError:
                data = b""
        else:
            data = self.memory()
        text = data.decode("utf-8", errors="replace").rstrip("\n")
        return "\n".join(text.splitlines()[-lines:])[-chars:]


@dataclass
class Task:
    id: str
    conversation_id: str
    command: str
    cwd: str
    run_id: int | None
    unattended: bool
    log: Log = field(default_factory=Log)
    origin: str = "model"            # model (run_in_background) | moved (at its time limit)
    state: str = "starting"          # starting | running | exited | failed | stopped | time_limit
    stopped_by: str | None = None    # user | model | conversation | app_quit
    exit_code: int | None = None
    started: float = field(default_factory=time.time)
    background_at: float | None = None
    ended: float | None = None
    life_s: int | None = None        # from the background start or the move; None: no limit
    group: int | None = None
    mode: str | None = None          # its sandbox, as terminal_exec reports it
    offline: bool = False            # v0.1.69: it runs with the network off
    note: str | None = None          # HR-1's git note and the network-off one (`fixed_told`): in the end note
    left_note: str | None = None     # #1275: what its command left holding its output or running (`left_told`)
    erased: bool = False             # its run's details were erased: nothing it says names its command or its output
    group_started: float | None = None
    cursor: int = 0
    future: asyncio.Future | None = field(default=None, repr=False)
    ender: asyncio.Task | None = field(default=None, repr=False)
    told: bool = False               # its end message is stored, and the turn it wakes has its place
    spawned: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    @property
    def summary(self) -> str:
        from server.services import terminal_exec
        if self.erased:
            return ""
        one = " ".join(self.command.split())
        return terminal_exec._cleaned(one if len(one) <= 120 else one[:117] + "…", 200)

    @property
    def going(self) -> bool:
        return self.state in ACTIVE or (self.ender is not None and not self.told)

    @property
    def wakes(self) -> bool:
        return not self.unattended

    def row(self) -> dict:
        now = time.time()
        deadline = (self.background_at + self.life_s) if self.background_at and self.life_s else None
        return {"id": self.id, "conversation_id": self.conversation_id, "command": self.summary, "state": self.state,
                "origin": self.origin, "stopped_by": self.stopped_by, "exit_code": self.exit_code,
                "started": self.started, "ended": self.ended, "unattended": self.unattended,
                "stops_at": deadline, "ran_s": round((self.ended or now) - self.started, 1),
                "log": str(self.log.path) if self.log.path else None,
                "last_lines": self.log.tail_text() if self.state not in ACTIVE else None}


_tasks: dict[str, Task] = {}
_numbers = itertools.count(1)
_enders: set[asyncio.Task] = set()


def _record_file() -> Path:
    from server import config
    return config.data_dir() / "background_tasks.json"


def _start_time(pid: int) -> float | None:
    """The process's start time from libproc, or None when it is gone or can't be read."""
    import ctypes
    from server.services.leftover_processes import _SZOMB, _BsdInfo
    try:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        info = _BsdInfo()
        if lib.proc_pidinfo(pid, 3, 0, ctypes.byref(info), ctypes.sizeof(info)) != ctypes.sizeof(info):
            return None
        if info.status == _SZOMB:
            return None
        return info.start_sec + info.start_usec / 1e6
    except OSError:
        return None


def _write_records() -> None:
    """The live background tasks' process groups, written when one starts or ends (never inferred later): what a start
    after a crash stops (`_boot_sweep`)."""
    rows = [{"id": t.id, "group": t.group, "started": t.group_started} for t in _tasks.values()
            if t.state == "running" and t.background_at is not None and t.group and t.group_started]
    path = _record_file()
    try:
        if not rows:
            path.unlink(missing_ok=True)
            return
        temp = path.with_suffix(".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(rows, out)
        os.replace(temp, path)
    except OSError:
        logger.warning("background tasks: their record couldn't be written", exc_info=True)


def boot_sweep() -> int:
    """At start: what the last start left recorded (it crashed or was killed) is stopped, each group only when its
    leader is alive with the recorded start time (`_start_time`), so a group id reused by another program is never
    signalled. Returns how many groups were stopped."""
    path = _record_file()
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 0
    except (OSError, ValueError):
        path.unlink(missing_ok=True)
        return 0
    stopped = 0
    for row in rows if isinstance(rows, list) else ():
        try:
            group, began = int(row["group"]), float(row["started"])
        except (KeyError, TypeError, ValueError):
            continue
        now = _start_time(group)
        if now is None or abs(now - began) > 0.01:
            continue
        try:
            os.killpg(group, signal.SIGKILL)
            stopped += 1
        except (ProcessLookupError, PermissionError):
            pass
    path.unlink(missing_ok=True)
    return stopped


def begin(command: str, *, conversation_id: str | None, cwd, run_id: int | None, unattended: bool,
          background: bool) -> Task:
    """A task for a command about to run: listed once it is a background task (`run_in_background`, or a move)."""
    task = Task(id=f"b{next(_numbers)}", conversation_id=conversation_id or "", command=command, cwd=str(cwd),
                run_id=run_id, unattended=unattended)
    if background:
        task.origin = "model"
    return task


def kept_from_background() -> str | None:
    """Why a command of this call may not outlive it (named in the module's docstring), or None."""
    from server.services import terminal_exec
    if terminal_exec.GIT_CONFIG.get():
        return ("under the git_config permission a command can't keep running: the permission holds for this "
                "conversation, but each command's lift of the repository's settings is for its one call, and nothing "
                "it starts may run on after it")
    if terminal_exec.UNREAD.get():
        return "Arslan can't read this command, so nothing it starts may outlive the call"
    if terminal_exec.OPEN_ONCE.get() is not None:
        return "the app folder you opened for it is open for this one call only"
    if terminal_exec.HOST_CHECK.get():
        return "a goal's check ends in its call: its verdict is how the command ended"
    return None


def movable(command: str) -> bool:
    """Whether a foreground command still running at its time limit is moved (else it is stopped, as before)."""
    return kept_from_background() is None and not _not_moved(command)


def started_result(task: Task, *, limit: int, moved: bool) -> dict:
    """What the call returns once its command runs in the background: Claude Code's words for a move."""
    from server.services import terminal_exec
    so_far = ""
    if moved and task.log.path is not None and task.log.path.is_file():
        try:
            size = task.log.path.stat().st_size
            with open(task.log.path, "rb") as handle:
                handle.seek(max(0, size - READ_CHARS * 4))
                so_far = handle.read().decode("utf-8", errors="ignore")[-READ_CHARS:]
            task.cursor = size
        except OSError:
            so_far = ""
    elif moved:                 # round 2: its log couldn't be written; what it printed so far is in memory
        so_far = task.log.memory().decode("utf-8", errors="ignore")[-READ_CHARS:]
    head = (f"Command did not complete within its {limit} s time limit and was moved to the background as {task.id}."
            if moved else f"Started in the background as {task.id}.")
    life = (f" It stops after {UNATTENDED_LIFE_S // 60} min in the background: nobody sent this run, so nobody is "
            "watching it." if task.unattended else "")
    where = (f"Its output goes to {task.log.path}; read what is new with the process tool (action read), or the file "
             "with read_file." if task.log.path is not None else "Its output couldn't be saved to a file, so only its "
             "last lines will be shown when it ends.")
    note = (f"{head} {where} You'll get a message when it ends.{life} Stop it with the process tool (action stop) once "
            "it isn't needed.")
    return {"ok": True, "exit_code": None, "background_task": task.id, "state": "running", "moved": moved,
            "log": str(task.log.path) if task.log.path is not None else None,
            "stdout": terminal_exec.fold_repeats(so_far), "stderr": "", "cwd": task.cwd,
            "sandbox": task.mode, **_offline_outside(task), "note": note}


def _offline_outside(task: Task) -> dict:
    """v0.1.69: a command outside the sandbox with the network off says so in each result about it."""
    return {"offline": True} if task.mode == "outside" and task.offline else {}


def launch(task: Task, start) -> asyncio.Future:
    """Run `start()` (the command's `terminal_exec.run`) as its own asyncio task, in a copy of this context, with its
    output going to the task's log and its process group recorded once it has started."""
    def spawned(pid: int, mode: str, offline: bool) -> None:
        task.group = pid
        task.mode = mode
        task.offline = offline
        task.group_started = _start_time(pid)
        task.spawned.set()

    async def body():
        from server.services import terminal_exec
        terminal_exec.OUTPUT_LOG.set(task.log)
        terminal_exec.ON_SPAWN.set(spawned)
        return await start()

    task.future = asyncio.ensure_future(body())
    task.future.add_done_callback(lambda _f: task.spawned.set())
    return task.future


def to_background(task: Task, *, moved: bool) -> None:
    """From now on it runs in the background: listed, logged on disk, recorded for a crash, ended by `_ended`."""
    task.background_at = time.time()
    task.origin = "moved" if moved else "model"
    task.state = "running"
    if task.unattended:
        task.life_s = UNATTENDED_LIFE_S
    # Listed and ended by `_ended` first, so a failure below never leaves a command running that nothing tracks
    _tasks[task.id] = task
    task.future.add_done_callback(lambda _f: _ending(task))
    try:
        task.log.spill()
    except OSError as exc:      # its log stays in memory (head and tail), shown in the end note
        logger.warning("background task %s: its log couldn't be written (%s)", task.id, type(exc).__name__)
    try:
        _write_records()
    except OSError as exc:
        logger.warning("background task %s: not recorded for a crash (%s)", task.id, type(exc).__name__)
    _changed(task.conversation_id)


def _ending(task: Task) -> None:
    ender = asyncio.get_running_loop().create_task(_ended(task), context=contextvars.Context())
    task.ender = ender
    _enders.add(ender)
    ender.add_done_callback(_enders.discard)


async def _ended(task: Task) -> None:
    from server.services import run_redact, tool_outputs
    try:
        await _tell(task)
    finally:
        task.told = True
    if task.run_id in tool_outputs.waiting():       # erased before that
        await run_redact.resume()


async def _tell(task: Task) -> None:
    from server.services import run_redact, tool_outputs
    future = task.future
    task.ended = time.time()
    if future.cancelled():
        task.state = "stopped"
    elif future.exception() is not None:
        task.state = "failed"
        logger.warning("background task %s failed: %s", task.id, type(future.exception()).__name__)
    else:
        result = future.result() or {}
        task.exit_code = result.get("exit_code")
        task.note = fixed_told(result)   # #1267 review 10: HR-1's git note, told as beside a foreground command
        task.left_note = left_told(result, logged=task.log.path is not None)
        task.state = "time_limit" if result.get("code") == "time_limit" else (
            "exited" if result.get("exit_code") is not None else "failed")
    task.log.close()
    if task.run_id in tool_outputs.waiting() and not run_redact.erased_going(task.run_id):
        # erased while it ran: its log goes now, and its note says how it ended
        forget(task.run_id.__eq__)
    _write_records()
    _prune(task.conversation_id)
    _changed(task.conversation_id)
    try:
        from server.services import checkpoints
        if task.run_id is not None:     # the folder changes its whole life may have made (undo), while its run is live
            await checkpoints.note_command(task.run_id, task.cwd, task.started, task.ended, task.command)
    except Exception:  # noqa: BLE001 — never stops the note
        logger.warning("background task %s: its window wasn't noted", task.id, exc_info=True)
    if task.stopped_by in ("app_quit", "conversation") or not task.conversation_id:
        return
    note = ended_note(task)
    try:
        await _post(task, note)
    except Exception:  # noqa: BLE001
        logger.warning("background task %s: its note wasn't posted", task.id, exc_info=True)
        return
    if task.wakes and not task.erased and task.stopped_by is None and _idle(task.conversation_id):
        await _wake(task, note)


def open_logs() -> set[Path]:
    """The logs commands are still writing: no erase and no pruning takes one away under its command."""
    return {task.log.path for task in _tasks.values() if task.state in ACTIVE and task.log.path is not None}


def running_runs() -> set[int]:
    """The runs with a background command still running, or whose end is being told."""
    return {task.run_id for task in _tasks.values() if task.going and task.run_id is not None}


def forget(gone: Callable[[int | None], bool]) -> None:
    """The details of the runs that are `gone` were erased: their ended commands leave the list, with what they printed.
    One still running stays, so it can be seen and stopped, and one whose end is being told until that is done (`_ended`)."""
    for task in [task for task in _tasks.values() if gone(task.run_id) and task.state not in ACTIVE]:
        task.erased, task.note, task.left_note, task.log.path = True, None, None, None
        task.log.discard()
        if not task.going:
            del _tasks[task.id]


def how_it_ended(task: Task) -> str:
    ran = _duration((task.ended or time.time()) - task.started)
    if task.state == "stopped":
        who = {"user": "the user stopped it", "model": "you stopped it"}.get(task.stopped_by or "", "it was stopped")
        return f"{who} after {ran}"
    if task.state == "time_limit":
        return (f"it was stopped after reaching its background time limit "
                f"({_duration(task.life_s or 0)} in the background), after {ran}")
    if task.state == "failed":
        return f"it couldn't run on (after {ran})"
    return f"it ended with exit code {task.exit_code} after {ran}"


def git_told(result: dict) -> str | None:
    """HR-1's git note, when Arslan's check of the result (`terminal_exec.explain`) wrote one: the one git check that
    runs when a background command ends (it also makes the conversation's next `git add` or `commit` ask first), so its
    end note says it (#1267 review 10). Only that note, a fixed text: the result's other notes are written for a call
    that returns (#1252's held-output note), and some name files or hosts unframed (#1267 review 11)."""
    from server.services import command_sandbox
    note = result.get("note") or ""
    return next((told for told in (command_sandbox.git_note(git_config=True), command_sandbox.git_note())
                 if told in note), None)


def fixed_told(result: dict) -> str | None:
    """`git_told`, and v0.1.69's note that the command ran with the network off: fixed texts both."""
    from server.services import terminal_exec
    note = result.get("note") or ""
    notes = (terminal_exec.NETWORK_OFF_ASK_NOTE, terminal_exec.NETWORK_OFF_NOTE)
    off = next((told for told in notes if told in note), None)
    return " ".join(filter(None, (git_told(result), off))) or None


#: #1275: a background task ends with its process group; a process it started that left the group (a session of its
#: own: setsid, a double fork) and still holds its output may still be running. The call's note (HELD_OUTPUT_NOTE) is
#: written for a call that returns, so the end note says it in its own words.
HELD_AT_END_NOTE = ("Something it started outside its process group still holds its output, so that process may still "
                    "be running: the task's end isn't its end. Arslan doesn't stop it, and what it prints from now on "
                    "isn't saved.")
#: #1275: #1208's list of what the command left, in the end note's words (the user reads this message itself).
LEFT_AT_END_NOTE = ("This command left {what} running: {which}. Arslan didn't stop it; it can go on doing what this "
                    "command could. Tell the user if they didn't ask for something to keep running.")


def left_told(result: dict, *, logged: bool) -> str | None:
    """#1275: the held-output notice and #1208's list of what the command left (pids only, as the call's own note:
    the commands, which the processes chose, stay off the model's text), from fixed texts. Not the result's `note`,
    which also holds notes written for a call that returns and some that name files or hosts unframed (`git_told`).
    `logged`: its log is on disk. Only then does the task wait while its group holds the output, so output still held
    when it ends is held from outside the group; with no log file the call returned as a foreground one does, and what
    holds the output is in its group, stopped at the call's limit (`terminal_exec._hold`), which the list names."""
    from server.services import terminal_exec
    told = [HELD_AT_END_NOTE] if result.get("output_held") and logged else []
    if left := result.get("left_running"):
        more = int(result.get("left_running_more") or 0)
        which = ", ".join(f"pid {int(p['pid'])}" for p in left) + (", …" if more else "")
        what = "a process" if len(left) + more == 1 else f"{len(left) + more} processes"
        told.append(LEFT_AT_END_NOTE.format(what=what, which=which))
    elif result.get("left_check") == "unreadable":
        told.append(terminal_exec.LEFT_UNCHECKED_NOTE)
    return " ".join(told) or None


def ended_note(task: Task) -> str:
    if task.erased:
        return f"Background command {task.id}: {how_it_ended(task)}. {ERASED}"
    where = (f"Its whole output is in {task.log.path} (read it with read_file)." if task.log.path is not None
             else "Its output wasn't saved to a file.")
    from server.services import terminal_exec
    off = terminal_exec.RAN_OFFLINE_OUTSIDE     # v0.1.69: said however it ended and whatever it printed
    fact = f"{off}." if _offline_outside(task) and off not in (task.note or "") else None
    said = "".join(f" {told}" for told in (fact, task.note, task.left_note) if told)
    return f"Background command {task.id} (`{task.summary}`): {how_it_ended(task)}.{said} {where}"


#: In place of a background command's own words, once its run's details were erased.
ERASED = "Its command and output were erased with the run's details."


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds // 3600} h {round(seconds % 3600 / 60)} min"


def _online(task: Task) -> bool:
    from server.orchestrator import untrusted
    return untrusted.counts_as_external("run_command", {"command": task.command})


async def _post(task: Task, note: str) -> None:
    """One message in its conversation: Arslan's words, then the last lines framed as the command's output (outside
    content when the command reaches the network, as `untrusted.counts_as_external` reads `run_command`)."""
    from server.orchestrator import memory, untrusted
    from server.services import run_registry
    from server.ws import protocol
    tail = task.log.tail_text()
    shown = f"{note}\n\n```\n{tail}\n```" if tail else note
    if _online(task):
        # Review round 1: framed as a job's result is (S64-0b), so a later turn, and a summary folding it, count it
        # as outside content (`untrusted.outside_history`), as the same output does in the foreground
        stored = untrusted.job_result(f"{note}\n\nIts last lines:\n{tail}" if tail else note)
    else:
        stored = f"{note}\n\nIts last lines:\n{untrusted.wrap_tool_output(tail)}" if tail else note
    record = ended_record(task)
    message_id = await memory.add_message(task.conversation_id, "arslan", stored, display_content=shown,
                                          background_end=json.dumps(record))
    if task.erased and record["command"]:       # its run was erased while this was being stored
        shown, record = ended_note(task), ended_record(task)
    run_registry.make_emit(task.conversation_id)(protocol.message(message_id, shown, "arslan")
                                                 | {"background_task": task.id, "background_end": record})


def ended_record(task: Task) -> dict:
    """The program's own record of how a task ended, as the window's quiet line shows it (never model text)."""
    return {"id": task.id, "run_id": task.run_id, "command": task.summary, "state": task.state, "exit_code": task.exit_code,
            "stopped_by": task.stopped_by, "ran_s": round((task.ended or time.time()) - task.started, 1),
            "log": str(task.log.path) if task.log.path else None}


def _idle(conversation_id: str) -> bool:
    from server.services import sub_sessions
    return sub_sessions._idle(conversation_id)


async def _wake(task: Task, note: str) -> None:
    """One ordinary turn, as a background job of the conversation: what it starts in the background is unattended
    (it is inside a job), so its end wakes nothing."""
    from server.orchestrator import untrusted
    from server.services import background_jobs
    goal = ("A background command ended. Look at how it went and tell the user briefly; start nothing again unless the "
            "user asked for it to keep running.")
    tail = task.log.tail_text()
    if tail:
        frame = untrusted.wrap_external if _online(task) else untrusted.wrap_tool_output
        note = f"{note}\n\nIts last lines:\n{frame(tail)}"
    try:
        await background_jobs.start(task.conversation_id, goal, [], outside_seen=_online(task), aside=note, by_run=task.run_id)
    except Exception:  # noqa: BLE001 — the note is posted; the user's next message reads it
        logger.warning("background task %s: no turn was woken", task.id, exc_info=True)


def _prune(conversation_id: str) -> None:
    ended = [t for t in _tasks.values() if t.conversation_id == conversation_id and t.state not in ACTIVE]
    for old in sorted(ended, key=lambda t: t.ended or 0)[:-KEEP_ENDED]:
        _tasks.pop(old.id, None)


def _changed(conversation_id: str) -> None:
    """The window's list is read again (`GET /api/background-tasks`)."""
    if not conversation_id:
        return
    try:
        from server.services import run_registry
        run_registry.make_emit(conversation_id)({"type": "background_tasks", "conversation_id": conversation_id})
    except Exception:  # noqa: BLE001 — a list that isn't refreshed is read again on the next poll
        pass


def for_conversation(conversation_id: str | None) -> list[Task]:
    return [t for t in _tasks.values() if conversation_id and t.conversation_id == conversation_id]


def listed(conversation_id: str | None) -> dict:
    mine = for_conversation(conversation_id)
    others = [t for t in _tasks.values() if t.conversation_id != conversation_id and t.state in ACTIVE]
    return {"tasks": [t.row() for t in sorted(mine, key=lambda t: (t.state not in ACTIVE, -t.started))],
            "other_conversations": [t.row() for t in others]}


def get(task_id: str, conversation_id: str | None = None) -> Task | None:
    task = _tasks.get(str(task_id or "").strip())
    if task is None or (conversation_id is not None and task.conversation_id != conversation_id):
        return None
    return task


async def stop(task: Task, *, by: str) -> bool:
    """Ends it (its call's own cleanup ends its process group), recorded as stopped by `by`. False: it had ended."""
    if task.state not in ACTIVE or task.future is None or task.future.done():
        if task.ender is not None and not task.ender.done():       # it ended a moment ago: its state is recorded now
            await asyncio.wait({task.ender}, timeout=STOP_ALL_S)
        return False
    task.stopped_by = by
    task.future.cancel()
    await asyncio.wait({task.future}, timeout=STOP_ALL_S)
    return True


async def stop_conversation(conversation_id: str) -> None:
    """Its conversation was deleted: its tasks stop, with no note, and what its calls left holding output."""
    from server.services import terminal_exec
    terminal_exec.end_held(conversation_id)
    for task in [t for t in for_conversation(conversation_id) if t.state in ACTIVE]:
        await stop(task, by="conversation")


async def stop_all() -> None:
    """Arslan quits: every task stops, before the proxy does, and what calls left holding output; no notes."""
    from server.services import terminal_exec
    terminal_exec.end_held()
    live = [t for t in _tasks.values() if t.state in ACTIVE and t.future is not None and not t.future.done()]
    for task in live:
        task.stopped_by = "app_quit"
        task.future.cancel()
    if live:
        await asyncio.wait({t.future for t in live}, timeout=STOP_ALL_S)
    if _enders:
        await asyncio.wait(set(_enders), timeout=STOP_ALL_S)


def read(task: Task) -> dict:
    """What it printed since this conversation's last read, at most READ_CHARS (repeats folded), with its state."""
    from server.services import terminal_exec
    out = {"id": task.id, "state": task.state, "command": task.summary,
           "log": str(task.log.path) if task.log.path is not None else None,
           **({"sandbox": task.mode} if _offline_outside(task) else {}), **_offline_outside(task)}
    if task.state not in ACTIVE:
        out["ended"] = how_it_ended(task)
    path = task.log.path
    if path is None:
        # #1275: its log couldn't be written; what it printed is kept in memory (its head and its end), as the moved
        # call's result showed (`started_result`). No cursor there, so each read gives its latest part and says so.
        kept = task.log.memory().decode("utf-8", errors="replace")[-READ_CHARS:]
        return out | {"output": terminal_exec.fold_repeats(kept),
                      "more": "its output couldn't be saved to a file: this is the latest of what it printed, kept in "
                              "memory, not only what is new since the last read"}
    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            handle.seek(task.cursor)
            data = handle.read(READ_CHARS)
    except OSError as exc:
        return out | {"output": "", "error": f"its log can't be read ({type(exc).__name__})"}
    # Review round 1: the cursor moves by the bytes read, not by what decoded (bytes that aren't UTF-8 are shown as
    # U+FFFD), keeping only a character cut at the end for the next read
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    text = decoder.decode(data)
    cut = len(decoder.getstate()[0])
    if cut and task.state not in ACTIVE and task.cursor + len(data) >= size:     # it ended mid-character
        text += decoder.decode(b"", final=True)
        cut = 0
    task.cursor += len(data) - cut
    out["output"] = terminal_exec.fold_repeats(text)
    if task.cursor < size:
        out["more"] = (f"{size - task.cursor} more bytes are in the log: read again, or read the log with read_file "
                       "(offset, limit)")
    elif task.log.capped and task.state in ACTIVE:
        out["more"] = (f"its log reached its {LOG_CAP_BYTES // (1024 * 1024)} MiB cap: its last "
                       f"{TAIL_BYTES // (1024 * 1024)} MiB is added when it ends")
    return out


def _reset_for_tests() -> None:
    global _numbers
    _tasks.clear()
    _numbers = itertools.count(1)
