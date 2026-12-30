"""Background commands (L6, #1266): a command that keeps running after its `run_command` call returns.

Two ways in, as Claude Code's Bash tool (https://code.claude.com/docs/en/tools-reference, read 2026-12-12):
- `run_in_background`: the call returns once the command has started, with its task id and its log;
- a foreground command still running after the wait (`terminal_exec.WAIT_S`) is handed back: it goes on here, and the
  call returns what it printed so far (v0.1.69, docs/specs/2026-12-23-slow-commands.md; Claude Code does so at the
  command's time limit).

A task is the same `terminal_exec.run` the foreground command was: the same gate decision, sandbox profile, proxy
token and temp folder, all ended by that call's own cleanup when the process ends. Nothing in a repository is put back
when it ends (#1266 row 12, #1267): a change the user makes to a repository's settings or hooks while it runs stays.
When Arslan's check of its result (`terminal_exec.explain`) finds git couldn't change a protected file, HR-1's note,
which also makes the conversation's next `git add` or `commit` ask first, is in its end note (`git_told`), as it is
beside a foreground command's output. Nothing is re-judged and nothing is widened by running longer. What this adds
is bookkeeping: an id, a bounded log on disk, a life limit, a stop, the list the user sees, and what happens when it
ends.

Life (Claude Code's numbers): a task of a chat turn has no time limit but the `timeout_s` the model gave it, counted
from its start (v0.1.69; its output is kept), and the hour of the three kinds below; it runs until it ends, the
user or the model stops it, the user stops its turn while it listens on no port (`stop_run`), its conversation is
deleted, or Arslan quits. One started or handed back where nobody sent
the turn (a background job, the turn an earlier task's end woke, a scheduled run) is unattended: it stops 30 min after
it started in the background (for one handed back, 30 min after that). Ending a chat-started task posts one note in
its conversation and, when nothing else runs there, wakes one turn to look at it; an unattended one posts its note and
wakes nothing, so a woken turn can't keep a command alive by starting it again.

Handed back, with a rule on what starts beside it (v0.1.69, rule 3): three kinds were held until their limit, because
what each names outlived the call. Now it is the command's and ends with it: its profile, proxy token and process group
are its own, and the whole group is ended when its shell ends, is stopped or reaches a limit (`terminal_exec._execute`).
It is stopped after an hour (`ALONE_LIFE_S`), as long as it could be held before; for a command Arslan can't fully read
that is today's bound, not settled for good. Two run alone: nothing else starts in their conversation (`beside`), as
nothing did while they were held, and neither starts while one of the three runs:
- a command under a `git_config` permission (HR-1b; git's or another program's): it may write the repository's
  settings, which another command would run git under; nothing is put back;
- a command under a once-only app-data grant (SBX-5b): the folder is open to it alone.
The third is a command Arslan can't read (#1149): it reaches loopback, but for the ports Arslan had open when it
started, so nothing that may make Arslan open one starts beside it, and what it started never outlives it. Commands and
the file tools open none (`BESIDE_UNREAD`): Arslan's proxy is there before such a command starts, or the command has no
network, loopback included, and it stays where it is while one with network runs (`sandbox_proxy.port`). So they start
beside it, a second one it can't read included. What a command itself listens on was always in reach of the next one.

`verify` (`project_verify.run`) is handed back, read, waited for, stopped and ended as a command is, by the same
functions: its task carries what its call says of the run (`Task.about`) and tells its end in the call's own words
(`_outcome`). Its own limit stays, and the copy it runs on goes with it.

So is adding a capability, from the user's yes on (`capability_flow.propose`; `Task.adds`). It keeps no log, so what
it says is what its call would have said, and the names and texts in that from outside are shown framed (`_words`).
Stopped, or cut by a quit or a crash, it adds nothing: the installation undoes itself, at the latest at the next start
(`plugin_package.finish_interrupted`), and only then is its end told.

Never handed back: a goal's own check (`goal_checks`). The host runs it, not the model, and its verdict is how it
ended; it is stopped, its output kept, at `terminal_exec.DEFAULT_TIMEOUT_S`.

A background task's command ends when its output does: a server it started with `&` keeps the task running (listed,
stoppable, within its limit). A foreground call returns when its shell ends (#1252); what it left holding the output
is stopped at the call's time limit, or when Arslan quits or the conversation is deleted (`terminal_exec.end_held`).

Only this server's own tasks are listed or stopped: a stop cancels the task's `terminal_exec.run`, which ends the
process group that call started (`terminal_exec._kill_group`). Crash recovery stops a recorded group only when its
leader is alive with the recorded start time (`boot_sweep`), so a reused id is never signalled; what the last start
left behind is then told in its conversation (`tell_left`, v0.1.69). A child that leaves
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
WAIT_S = 100                         # rule 4: the longest one `process wait` lasts; its end too is within two minutes
ALONE_LIFE_S = 60 * 60               # the kinds of `ALONE`: what they were held for at most before v0.1.69
ANNOUNCE_S = 120                     # rule 5: after this long, counted from its start, the model is told once
STOP_ALL_S = 10.0

ACTIVE = ("starting", "running")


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
    #: Whether what it runs and prints counts as from outside though its own network use doesn't say so: the turn that
    #: started it had taken in outside content and left no reply, which would carry that mark. None: that turn goes on
    #: (`from_outside`), until its run is `over`.
    outside: bool | None = None
    seen: Callable[[], bool] = field(default=lambda: True, repr=False)      # that turn's mark, whenever asked
    said: tuple[int, bool] | None = None        # the message of its end, and whether it was framed as from outside
    tool: str = "run_command"        # or `verify` (`project_verify.run`), or `propose_capability` (`adds`)
    source_id: str | None = None     # `adds`: the capability's row, which says at the next start how it ended
    capability: dict | None = None   # `adds`: how it ended, as the window's line about a capability shows it
    about: dict = field(default_factory=dict)       # what `verify` says of its run before it starts, for `facts`
    log: Log = field(default_factory=Log)
    origin: str = "model"            # model (run_in_background) | moved (handed back after the wait)
    state: str = "starting"          # starting | running | exited | failed | stopped | time_limit
    #: user | model | conversation | undo | run_end | app_quit; found at the next start (`boot_sweep`): next_start |
    #: app_gone
    stopped_by: str | None = None
    exit_code: int | None = None
    started: float = field(default_factory=time.time)
    background_at: float | None = None
    ended: float | None = None
    life_s: int | None = None        # unattended: from the background start or the hand-back; None: no such limit
    limit_s: int | None = None       # from its start, where that ends it first: the model's `timeout_s` or the `hour`
    hour: bool = False               # `limit_s` is ALONE_LIFE_S, not the model's
    group: int | None = None
    mode: str | None = None          # its sandbox, as terminal_exec reports it
    offline: bool = False            # v0.1.69: it runs with the network off
    fell: bool | str = False         # and was to run online (`fell_offline`): the hand-back says why, as its call would
    net: object | None = field(default=None, repr=False)        # the proxy's record of it (`net_policy.Run`), live
    note: str | None = None          # HR-1's git note and the network-off one (`fixed_told`): in the end note
    left_note: str | None = None     # #1275: what its command left holding its output or running (`left_told`)
    left: dict = field(default_factory=dict, repr=False)        # the same, read as it was stopped: no result says it
    alone: str | None = None         # why not everything starts in its conversation while it runs (a key of `ALONE`)
    unread: bool = False             # Arslan can't read it: what it is asked about sites, whatever `alone` says
    erased: bool = False             # its run's details were erased: nothing it says names its command or its output
    group_started: float | None = None
    cursor: int = 0
    future: asyncio.Future | None = field(default=None, repr=False)
    ender: asyncio.Task | None = field(default=None, repr=False)
    recorded: asyncio.Event = field(default_factory=asyncio.Event, repr=False)     # how it ended is on this task
    outcome: dict = field(default_factory=dict, repr=False)     # what its call would have returned (`OUTCOME`)
    marks: dict = field(default_factory=dict, repr=False)       # `run_trace`'s, until its call returns
    waiters: list = field(default_factory=list, repr=False)     # the runs with a `process wait` on it now
    owed: set = field(default_factory=set, repr=False)  # the runs whose wait saw its end, until each is over (`over`)
    heard: set = field(default_factory=set, repr=False)         # the runs that were given its end inside their turn
    on_record: bool = False          # on disk (`_row`) until its end was said, now or at the next start
    in_call: bool = False            # its call still waits for it (`launch`), so its handle was given to nobody yet
    announced: bool = False          # rule 5: said once that it is still running
    noted: bool = False              # its window is on its run's saved copy (`checkpoints.note_command`)
    quiet: bool = False              # the user stopped its turn (`stop_run`): its end wakes no turn
    told: bool = False               # its end message is stored, and the turn it wakes has its place
    said_at: float | None = None     # when its end was in the conversation, for the turns that begin after
    spawned: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    @property
    def summary(self) -> str:
        from server.services import terminal_exec
        return "" if self.erased else terminal_exec.brief(self.command)

    @property
    def facts(self) -> dict:
        """What a result says of where its command ran, whether offline and what it reached, as far as known now: the
        one source for the hand-back, `read` and `wait`, the message of its end (`ended_note`) and the turn that wakes,
        and for the framing of its output wherever the model reads it (`untrusted`). What else a result says of that
        joins here."""
        about = self.about
        if self.fell and "network" in about:        # `verify`, allowed online: its result says it ran offline after all
            from server.services import project_verify
            about = about | {"network": project_verify.FELL_BACK}
        return {"sandbox": self.mode, **({"offline": True} if self.offline else {}),
                **({"net_reached": sorted(self.net.reached)} if self.net is not None else {}), **about}

    @property
    def adds(self) -> bool:
        """The installation of a capability, after its card."""
        return self.tool == "propose_capability"

    @property
    def ran_s(self) -> float | None:
        """How long it ran; None while it runs, and where nobody saw its end."""
        return round(self.ended - self.started, 1) if self.ended is not None and self.state not in ACTIVE else None

    @property
    def going(self) -> bool:
        return self.state in ACTIVE or bool(self.owed) or (self.ender is not None and not self.told)

    @property
    def wakes(self) -> bool:
        return not self.unattended and not self.quiet

    def row(self) -> dict:
        now = time.time()
        deadline = (self.started + self.limit_s if self.limit_s else
                    self.background_at + self.life_s if self.background_at and self.life_s else None)
        return {"id": self.id, "conversation_id": self.conversation_id, "command": self.summary, "state": self.state,
                "origin": self.origin, "stopped_by": self.stopped_by, "exit_code": self.exit_code,
                "started": self.started, "ended": self.ended, "unattended": self.unattended,
                "stops_at": deadline, "ran_s": round((self.ended or now) - self.started, 1),
                "log": str(self.log.path) if self.log.path else None,
                "last_lines": self.log.tail_text() if self.state not in ACTIVE else None, **_adding(self),
                **_added(self)}


def _adding(task: Task) -> dict:
    """For the window, which says "adding" where it says "running" of a command."""
    return {"adding": True} if task.adds else {}


def _added(task: Task) -> dict:
    return {"capability": task.capability} if task.capability else {}


_tasks: dict[str, Task] = {}
#: The commands whose call still waits for them: on record, for a crash, and in no list.
_in_call: dict[str, Task] = {}
#: Rule 3: the commands of the kinds of `ALONE`, from their launch (in the foreground too) to their end.
_alone: dict[str, Task] = {}
#: Why other work waits for them, as the refused call is told.
ALONE = {"git_config": "it may change the repository's settings",
         "unread": "Arslan can't fully read it",
         "app_data": "an app's private folder is open to it"}
#: What starts nothing such a command could reach, so it goes on beside it: waiting for it, reading files (a document's
#: sandboxed process gets its bytes and opens no file of his), Arslan's own state.
STARTS_NOTHING = frozenset({"process", "read_file", "list_dir", "my_status", "background_status", "update_plan",
                            "ask_user_choice", "find_tools"})
#: What starts beside a command Arslan can't read, and beside no other kind: none of these makes Arslan open a port. A
#: list of what is allowed, so any other tool, one added later too, is refused.
BESIDE_UNREAD = frozenset({"run_command", "search_files", "write_file", "edit_file", "move_to_trash", "attach_file"})
#: By kind, what starts beside it. A kind that isn't here, one added later too, lets nothing start.
BESIDE = {"unread": BESIDE_UNREAD}
#: What a foreground call's result says beside the output, given by `process read` and `wait` once it has ended.
OUTCOME = ("exit_code", "error", "code", "note", "sandbox_denied", "git_config_note", "network_note",
           "left_out", "output_held", "left_running", "left_running_more", "left_check", "net_refused")
_numbers = itertools.count(1)
#: Rule 6: the rows of commands the last start left behind, until their conversations were told (`tell_left`).
_left: list[dict] = []
_enders: set[asyncio.Task] = set()
#: The record as it is on disk: (its file, its text), so what is there already isn't written again.
_written: tuple[Path, str] | None = None
#: Stopped with its conversation, or with the turn an undo takes back: nobody is left to tell.
SILENT = ("conversation", "undo")
#: How a command on record ended.
ENDED = ("state", "stopped_by", "exit_code", "ended", "limit_s", "hour", "alone", "life_s", "left_note")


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


def _row(task: Task) -> dict | None:
    """What the disk keeps of a command until its end was said: its process group, what a start after a crash stops
    (`boot_sweep`), and what that start says of it (`tell_left`). No text of the user's or the command's: its words
    are read from its run's step, so an erase takes them. Only the group once the run's details were erased."""
    from server.services import run_redact
    row = {"id": task.id, "group": task.group, "started": task.group_started}
    if task.erased or not task.conversation_id or run_redact.was_erased(task.run_id):
        return row if task.state in ACTIVE and task.group and task.group_started else None
    row |= {"conversation_id": task.conversation_id, "run_id": task.run_id, "began": task.started,
            "log": task.log.path.name if task.log.path is not None else None}
    if task.in_call:
        row["in_call"] = True
    if task.offline:
        row["offline"] = task.mode
    row["outside"] = from_outside(task)
    if task.adds:
        row["adds"] = task.source_id
    return row if task.state in ACTIVE else row | {key: getattr(task, key) for key in ENDED}


def _write_records() -> None:
    """The commands on record, written when one starts, when it ends and when its end was said: never at shutdown,
    which a crash or a quit that kills the server doesn't have, and never inferred later. A foreground command costs
    two writes, at its start and at its end, of a few hundred bytes each; not synced, since a server that dies takes
    nothing the kernel already has."""
    global _written
    known = [*_in_call.values(), *(t for t in _tasks.values() if t.on_record)]
    rows = _left + [row for t in known if (row := _row(t)) is not None]
    path, text = _record_file(), json.dumps(rows) if rows else ""
    if _written == (path, text) and (not text or path.exists()):
        return
    try:
        if rows:
            temp = path.with_suffix(".tmp")
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(text)
            os.replace(temp, path)
        else:
            path.unlink(missing_ok=True)
        _written = path, text
    except OSError:
        _written = None
        logger.warning("background tasks: their record couldn't be written", exc_info=True)


def boot_sweep() -> int:
    """At start: what the last start left recorded (it crashed or was killed) is stopped, each group only when its
    leader is alive with the recorded start time (`_start_time`), so a group id reused by another program is never
    signalled. Returns how many groups were stopped. What was found goes on the record, for `tell_left`: stopped now,
    or gone already, its end seen by nobody."""
    from server.services import app_events
    global _numbers, _written
    _written, path = None, _record_file()
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 0
    except (OSError, ValueError):
        path.unlink(missing_ok=True)
        return 0
    stopped = 0
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        if "state" not in row:                  # not ended, as far as the last start knew
            killed = _stop_group(row)
            stopped += killed
            row |= {"state": "stopped", "stopped_by": "next_start" if killed else "app_gone"}
            if "adds" not in row:               # adding a capability is no command
                app_events.note("command_left", word="stopped" if killed else "gone", ref=row.get("id"),
                                conversation_id=row.get("conversation_id"))
        if row.get("conversation_id"):
            _left.append(row)
    if _left:       # a new command never has the handle of one that is about to be spoken of
        _numbers = itertools.count(1 + max(int(row["id"][1:]) for row in _left))
    _write_records()
    return stopped


def _stop_group(row: dict) -> bool:
    try:
        group, began = int(row["group"]), float(row["started"])
    except (KeyError, TypeError, ValueError):
        return False
    now = _start_time(group)
    if now is None or abs(now - began) > 0.01:
        return False
    try:
        os.killpg(group, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return False
    return True


async def tell_left() -> None:
    """Rule 6, at start: a command the last start left behind is told once, in its conversation, where the model reads
    it at its next turn too. A row goes only after that, and a message already there isn't written twice, so a crash
    anywhere in between neither loses one nor repeats it. What fails here is tried at the next start."""
    for row in list(_left):
        try:
            await _tell_left(row)
        except Exception:  # noqa: BLE001 — one that can't be told never keeps the others from it, nor the start
            logger.warning("background task %s of the last start: its end wasn't told", row.get("id"), exc_info=True)
            continue
        _left.remove(row)
        _write_records()


async def _tell_left(row: dict) -> None:
    from sqlalchemy import select

    from arslan.companion.memory import MemoryError
    from server.db import session as db_session
    from server.db.models import ArslanMessage, Run, RunStep
    from server.services import tool_outputs
    run_id, conversation_id = row["run_id"], row["conversation_id"]
    if run_id in tool_outputs.waiting():            # erased, and the crash came before its record went too
        return
    async with db_session.AsyncSessionLocal() as db:
        if run_id is not None and await db.get(Run, run_id) is None:
            return
        steps = (await db.execute(select(RunStep).where(
            RunStep.run_id == run_id, RunStep.kind == "tool_call"))).scalars().all()
        step = next((s for s in steps if _same((s.ref or {}).get("unfinished"), row)), None)
        # A turn the crash cut has no steps: its command is then told by its handle alone
        task = Task(id=row["id"], conversation_id=conversation_id, cwd="", run_id=run_id, unattended=False,
                    outside=row.get("outside", True),       # one written before this was kept: not known
                    command=step.ref["unfinished"]["command"] if step else "", started=row["began"])
        task.in_call = bool(row.get("in_call"))
        task.mode, task.offline = row.get("offline"), bool(row.get("offline"))
        task.group = row.get("group")
        for key in ENDED:
            setattr(task, key, row.get(key))
        if "adds" in row:
            await _tell_added(db, task, row["adds"])
        if row.get("log") and (log := tool_outputs.outputs_dir() / row["log"]).is_file():
            task.log.path = log
        ends = (await db.execute(select(ArslanMessage.background_end).where(
            ArslanMessage.conversation_id == conversation_id, ArslanMessage.background_end.is_not(None)))).scalars()
        if not any(_same(told := json.loads(end), row) and "left" not in told for end in ends):
            try:
                await _post(task, ended_note(task), tail=None if task.adds else "")
            except MemoryError as exc:
                if exc.code != "conversation_deleted":
                    raise
        if step is not None:
            _put(step, fact(task))
            await db.commit()


def named(name: str | None, version: str | None, kind: str) -> str:
    """A capability as its line and Arslan's words name it: letters, digits and `._/ -` alone, since the name is its
    publisher's. A skill's version is a commit."""
    from server.services.capability_flow import outside_label
    return " ".join(filter(None, (outside_label(name), outside_label(version, 12 if kind == "skill" else 40))))


async def _tell_added(db, task: Task, source_id: str) -> None:
    """How an installation the last start left ended: by its row, once what was unfinished has been undone."""
    from server.db.models import CapabilitySource
    task.tool = "propose_capability"
    source = await db.get(CapabilitySource, source_id)
    if source is not None and not task.command:         # its turn has no steps, or no longer calls it unfinished
        task.command = named(source.name, source.version, source.kind)
    test = (source.test if source is not None else None) or {}
    stopped = source is not None and source.state == "installed" and bool(test.get("stopped"))
    if source is not None and source.state == "installed" and not stopped:
        from server.services import plugin_package
        parts = await plugin_package._children(source_id) if source.kind == "plugin" else []
        waits = bool(test.get("needs_sign_in"))
        task.state, task.stopped_by, task.exit_code = "exited", None, 0
        task.outcome = {"needs_sign_in": True} if waits else {}
        task.capability = {"state": "needs_sign_in" if waits else "on", "source_id": source_id, "name": source.name,
                           "tools": sum(len((each or {}).get("tools") or []) for each in (test, *(p.test for p in parts)))}
    elif stopped or (task.state == "exited" and task.exit_code) or (
            source is not None and source.state == "failed" and source.error != "interrupted"):
        # In, but a connection's tools changed meanwhile (`STOPPED`); or tried, and not passed
        why = source.error if source is not None else None
        task.state, task.stopped_by, task.exit_code = "exited", None, 1
        task.outcome = {"tools_changed": True} if stopped else {"error": "it did not pass", "detail": why}
        task.capability = {"state": "stopped" if stopped else "failed", "source_id": source_id, "stage": "install",
                           "tools": 0, **({"name": source.name, "detail": why} if source is not None else
                                          {"name": task.command, "code": "skill_import"})}      # only a skill leaves none
    elif task.stopped_by == "app_gone":
        task.stopped_by = "next_start"


def _same(told: dict | None, row: dict) -> bool:
    return bool(told) and told.get("id") == row["id"] and told.get("started") == row["began"]


def begin(command: str, *, conversation_id: str | None, cwd, run_id: int | None, unattended: bool,
          background: bool) -> Task:
    """A task for a command about to run: listed once it is one (`run_in_background`, or handed back)."""
    from server.orchestrator import untrusted
    from server.services import terminal_exec
    task = Task(id=f"b{next(_numbers)}", conversation_id=conversation_id or "", command=command, cwd=str(cwd),
                run_id=run_id, unattended=unattended, alone=_alone_for(), unread=terminal_exec.UNREAD.get(),
                seen=untrusted.turn_so_far(),
                outside=True if run_id is None else None)       # no run says how its turn ends: not known
    if background:
        task.origin = "model"
    return task


def _alone_for() -> str | None:
    """The key of `ALONE` for the command of this call, as the tool loop marked it from the gate's plan. One that is of
    several kinds goes by the strictest: the one beside which the least starts (`BESIDE`)."""
    from server.services import terminal_exec
    marked = {"git_config": terminal_exec.GIT_CONFIG.get(), "unread": terminal_exec.UNREAD.get(),
              "app_data": terminal_exec.OPEN_ONCE.get() is not None}
    return min((kind for kind in ALONE if marked[kind]), key=lambda kind: len(BESIDE.get(kind, ())), default=None)


def kept_from_background() -> str | None:
    """Why the command of this call is held until it ends (the module's docstring), or None: every one of the model's
    is handed back."""
    from server.services import terminal_exec
    if terminal_exec.HOST_CHECK.get():
        return "a goal's check ends in its call: its verdict is how the command ended"
    return None


def beside(tool: str, conversation_id: str | None, kind: str | None = None) -> dict | None:
    """Rule 3: the refusal of `tool` while a command of the kinds of `ALONE` runs in this conversation, or None. Asked
    before any card, and again as the call starts (`tool_execute`, `RunCommandExecutor`), with nothing awaited between
    that and the start. `kind`, of a command about to run: as the call carries it, or as the gate knows it earlier."""
    running = [task for task in _alone.values() if conversation_id and task.conversation_id == conversation_id
               and task.future is not None and not task.future.done()]
    if not running or tool in STARTS_NOTHING:
        return None
    full = next((task for task in running if task.alone not in BESIDE), None)
    kind = (kind or _alone_for()) if tool == "run_command" else None
    if full is None and all(tool in BESIDE[task.alone] for task in running) and (kind is None or kind in BESIDE):
        return None
    from server.services import execution_context
    run_id = execution_context.current_run_id()
    named = [_own_words(task, run_id) for task in ([full] if full else running)]
    which, are, them = " and ".join(named), *(("is", "it") if len(named) == 1 else ("are", "them"))
    why = (f"and while it does nothing else starts in this conversation, because {ALONE[full.alone]}" if full else
           f"and this command has to run alone, because {ALONE[kind]}" if kind in ALONE else
           f"and beside {them} only commands and the file tools start in this conversation, because Arslan can't fully "
           f"read {them}")
    return {"ok": False, "executed": False, "external": False, "code": "command_running",
            "error": f"not started: {which} {are} still running, {why}. Look at {them} with the process tool, or stop "
                     f"{them} there if {'it' if them == 'it' else 'they'} {are}n't needed; then call this again."}


def started_result(task: Task, *, wait: int, moved: bool) -> dict:
    """What the call returns once its command runs in the background."""
    from server.services import terminal_exec
    if task.adds:
        return {"ok": True, "background_task": task.id, "state": "running", "handed_back": moved, "adding": task.command,
                "note": f"The user said yes, and it (`adding`) is still being added after {wait} s. That goes on in the "
                        f"background, as {task.id}: it is installed, scanned and tried before it is switched on, so it "
                        "isn't available yet. Don't say it is added, and don't propose it again. If the next step needs "
                        "it, wait for it with the process tool (action wait); you'll get a message when it ends. "
                        "Stopping it (action stop) adds nothing.",
                "summary": f"adding a capability in the background ({task.id})"}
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
    head = (f"The command hasn't finished after {wait} s. It is still running, in the background, as {task.id}."
            if moved else f"Started in the background as {task.id}.")
    alone = (f" While it runs, reading, the process tool, other commands and the file tools still work in this "
             "conversation; a command that has to run alone, and every other tool, doesn't start until it ends, because "
             f"{ALONE['unread']}." if task.alone == "unread" else
             f" It runs alone: nothing else starts in this conversation until it ends, because {ALONE[task.alone]}."
             if task.alone else "")
    life = (f" It is stopped {_duration(task.limit_s)} after its start, so split work that takes longer."
            if task.hour else
            f" It is stopped {task.limit_s} s after its start, {_given(task, 'you gave')}." if task.limit_s else
            f" It stops after {UNATTENDED_LIFE_S // 60} min in the background: nobody sent this run, so nobody is "
            "watching it." if task.unattended else "")
    way_out = (" Next time run a part that takes long and doesn't change git's settings as a command of its own."
               if task.alone == "git_config" else "")
    where = (f"Its output goes to {task.log.path}. With the process tool, wait for it (action wait) if the next step "
             "needs its result, or read what is new (action read); read_file reads the whole file."
             if task.log.path is not None else "Its output couldn't be saved to a file, so only its last "
             "lines will be shown when it ends.")
    note = (f"{head} {where} You'll get a message when it ends.{alone}{life}{way_out} Stop it with the process tool "
            "(action stop) once it isn't needed.")
    return {"ok": True, "exit_code": None, "background_task": task.id, "state": "running", "handed_back": moved,
            "log": str(task.log.path) if task.log.path is not None else None,
            "stdout": terminal_exec.fold_repeats(so_far), "stderr": "", "cwd": task.cwd,
            **task.facts, **({"fell_offline": task.fell} if task.fell else {}), "note": note,
            "summary": f"`{brief(task.command)}` → running in the background ({task.id})"}


def brief(command: str) -> str:
    """A command on its step's line."""
    return command if len(command) <= 80 else command[:77] + "…"


async def run(task: Task, start, *, wait: float | None) -> dict:
    """The call of a command that may outlive it: what `start()` returns when it ends within `wait` seconds, else the
    hand-back. None: started with `run_in_background`, handed back once it runs. A stop meanwhile stops it too."""
    from server.orchestrator import run_trace
    future = launch(task, start)
    try:
        if wait is None:
            await task.spawned.wait()       # started, or ended before it could
        else:
            await asyncio.wait({future}, timeout=wait)
    except BaseException:
        future.cancel()
        await asyncio.shield(asyncio.gather(future, return_exceptions=True))
        run_trace.note_unfinished(cut(task, "stopped", by="run_end"))
        raise
    finally:
        run_trace.join_marks(task.marks)
    if future.done():
        result = future.result()
        task.log.discard()                  # ended in its call: its output is in the result
        if result.get("code") == "time_limit":
            run_trace.note_unfinished(cut(task, "time_limit"))
        return result
    to_background(task, moved=wait is not None)
    run_trace.note_unfinished(fact(task))
    return started_result(task, wait=round(wait or 0), moved=wait is not None)


def launch(task: Task, start) -> asyncio.Future:
    """Run `start()` (the command's `terminal_exec.run`) as its own asyncio task, in a copy of this context, with its
    output going to the task's log and its process group recorded once it has started."""
    def spawned(pid: int, mode: str, offline: bool, fell: bool | str, net) -> None:
        task.group, task.mode, task.offline, task.fell, task.net = pid, mode, offline, fell, net
        task.group_started = _start_time(pid)
        if task.background_at is None:      # else it was handed back before it started: on record already
            task.in_call = True
            _in_call[task.id] = task
        _write_records()
        task.spawned.set()

    async def body():
        from server.orchestrator import run_trace
        from server.services import terminal_exec
        task.marks = run_trace.marks_apart()
        terminal_exec.OUTPUT_LOG.set(task.log)
        terminal_exec.ON_SPAWN.set(spawned)
        terminal_exec.LEFT_BY_STOP.set(lambda: None if task.in_call else task.left)
        return await start()

    task.future = asyncio.ensure_future(body())
    if task.adds:                       # from the start: a remote server and a skill start no program (`spawned`)
        task.in_call = True
        _in_call[task.id] = task
        _write_records()
    if task.alone and task.conversation_id:
        _alone[task.id] = task
        task.future.add_done_callback(lambda _f: _alone.pop(task.id, None))
    task.future.add_done_callback(lambda _f: _call_over(task))
    return task.future


def _call_over(task: Task) -> None:
    """It ended while its call waited: the call's result says how, so nothing of it stays on record."""
    task.spawned.set()
    if _in_call.pop(task.id, None) is not None:
        _write_records()


def to_background(task: Task, *, moved: bool) -> None:
    """From now on it runs in the background: listed, logged on disk, recorded for a crash, ended by `_ended`."""
    task.background_at = time.time()
    task.origin = "moved" if moved else "model"
    task.state = "running"
    task.on_record, task.in_call = True, False
    _in_call.pop(task.id, None)
    if task.unattended:
        task.life_s = UNATTENDED_LIFE_S
    # Listed and ended by `_ended` first, so a failure below never leaves a command running that nothing tracks
    _tasks[task.id] = task
    task.future.add_done_callback(lambda _f: _ending(task))
    try:
        if not task.adds:
            task.log.spill()
    except OSError as exc:      # its log stays in memory (head and tail), shown in the end note
        logger.warning("background task %s: its log couldn't be written (%s)", task.id, type(exc).__name__)
    try:
        _write_records()
    except OSError as exc:
        logger.warning("background task %s: not recorded for a crash (%s)", task.id, type(exc).__name__)
    _changed(task.conversation_id)


def fact(task: Task) -> dict | None:
    """Rule 6: what the line under its turn's reply is drawn from, kept on the step that started it (`RunStep.ref`).
    None once nothing is unfinished: it ended by itself, the model or the user stopped that one command (the message of
    its end names it, or the model's own `wait` was told), or its run's details were erased."""
    if task.erased or task.state == "exited" or task.stopped_by in ("model", "user"):
        return None
    return {"id": task.id, "command": task.summary, "state": "running" if task.state in ACTIVE else task.state,
            "stopped_by": task.stopped_by, "exit_code": None, "started": task.started, "ran_s": task.ran_s,
            **_adding(task)}


def cut(task: Task, state: str, *, by: str | None = None) -> dict | None:
    """The same for a command that was stopped while its call still waited for it."""
    task.state, task.stopped_by, task.ended = state, by, time.time()
    return fact(task)


def _own(run_id: int, stored: dict | None) -> Task | None:
    task = _tasks.get(stored["id"]) if stored else None
    return task if task is not None and task.run_id == run_id else None       # the ids start again with the server


def as_now(run_id: int, stored: dict | None) -> dict | None:
    """The stored fact as its command is now, while this process knows it."""
    task = _own(run_id, stored)
    return fact(task) if task is not None else stored


def started_in(run_id: int, stored: dict | None) -> str | None:
    """Where the program of a command that was handed back runs (`run_trace.note_ran`): it can start after its call's
    marks were taken (`run_trace.join_marks`)."""
    task = _own(run_id, stored)
    return task.marks.get("ran_in") if task is not None else None


def as_read(run_id: int, stored: dict | None) -> dict | None:
    """The stored fact as it is shown. A command written down as running that this process doesn't run went with the
    server that did, and nobody saw its end."""
    now = as_now(run_id, stored)
    if now is not None and now["state"] == "running" and _own(run_id, now) is None:
        return now | {"state": "stopped", "stopped_by": "app_gone"}
    return now


async def settle(run_id: int) -> None:
    """The facts on this run's steps as they are now, and the window told: once the steps are written, and when a
    command of the run ends. Each writes only what has ended, so neither can put back "running" after the other. A
    failure is logged: while this process runs, the line is read as the command is (`as_now`)."""
    try:
        await _settle(run_id)
    except Exception:  # noqa: BLE001 — never fails the run, nor stops the note of the command's end
        logger.warning("run %s: the line about its unfinished commands wasn't updated", run_id, exc_info=True)


async def _settle(run_id: int) -> None:
    from sqlalchemy import func, select, update

    from server.db import session as db_session
    from server.db.models import Run, RunStep
    from server.services import run_recorder, run_registry
    shown = []
    async with db_session.AsyncSessionLocal() as db:
        steps = (await db.execute(select(RunStep).where(
            RunStep.run_id == run_id, RunStep.kind == "tool_call",
            func.json_type(RunStep.ref, "$.unfinished") == "object").order_by(RunStep.seq))).scalars().all()
        for step in steps:
            stored = step.ref["unfinished"]
            now = as_now(run_id, stored)
            if now is None or now["state"] != "running":
                # In one write, by the row as it is now: an erase meanwhile took the fact, and nothing comes back to a
                # step without one.
                ref, detail = func.json_remove(RunStep.ref, "$.unfinished"), RunStep.detail
                if now:
                    ref = func.json_set(ref, "$.unfinished", func.json(json.dumps(now)))
                if ran_in := started_in(run_id, stored):
                    ref, detail = func.json_set(ref, "$.ran_in", ran_in), func.json_remove(detail, "$.not_started")
                task = _own(run_id, stored)
                if task is not None and task.net is not None and (kept := run_recorder.sites_reached([task.net.opened])):
                    # what it reached since its turn ended
                    detail = func.json_set(detail, "$.net_reached", func.json(json.dumps(kept["net_reached"])))
                await db.execute(update(RunStep).where(
                    RunStep.id == step.id, func.json_type(RunStep.ref, "$.unfinished") == "object").values(
                    ref=ref, detail=detail).execution_options(synchronize_session=False))
            if now:
                shown.append(now)
        conversation = await db.scalar(select(Run.conversation_id).where(Run.id == run_id)) if steps else None
        await db.commit()
    if conversation:
        run_registry.make_emit(conversation)({"type": "unfinished_commands", "run_id": run_id, "commands": shown})


def _put(step, now: dict | None) -> None:
    step.ref = {k: v for k, v in step.ref.items() if k != "unfinished"} | ({"unfinished": now} if now else {})


def stop_run(run_id: int, conversation_id: str, *, by_user: bool) -> asyncio.Task[list[tuple[Task, bool]]]:
    """Its turn was stopped. By the user: all it started in the background ends, handed back or asked for, and what a
    sub-session it started and that is over left there (`background_jobs.with_its_sub_sessions`), but for a command
    that listens on a port now (`_listening`), which he may be using. Nothing of it wakes a turn from here on, and what
    the stop ended gets no message. Any other way (its time limit): the commands it had handed back stop, and one
    started with `run_in_background` goes on. Gives, by the user, what may have something running still, each with
    whether it was kept (`say_left`)."""
    from server.services import background_jobs
    runs = background_jobs.with_its_sub_sessions(run_id, conversation_id) if by_user else {run_id}
    mine = [task for task in _tasks.values() if task.run_id in runs]
    for task in mine:                   # one that ends just now too: before anything is awaited
        task.quiet = task.quiet or by_user

    async def work() -> list[tuple[Task, bool]]:
        live = [task for task in mine if task.state in ACTIVE and (by_user or task.origin == "moved")]
        kept = await _listening(live) if by_user else []
        await asyncio.gather(*(stop(task, by="run_end") for task in live if task not in kept))
        return [(task, task in kept) for task in live] if by_user else []
    return _apart(work())


async def _listening(tasks: list[Task]) -> list[Task]:
    """Those the user's Stop keeps. Read in the command's process group, which is all a stop ends; where it can't be
    read, none. Never one that runs alone, whose permission was for that command alone, nor what isn't a command."""
    from server.services import running_now, terminal_exec
    asked = [task for task in tasks if task.tool == "run_command" and task.alone in (None, "unread") and task.group]
    try:
        groups = await terminal_exec._in_pool(running_now.listening, {task.group for task in asked}) if asked else ()
    except Exception:  # noqa: BLE001 — the process list couldn't be read, or not in time
        logger.warning("which commands of a stopped turn listen on a port isn't known: all are stopped", exc_info=True)
        groups = ()
    return [task for task in asked if task.group in groups]


def say_left(stopping: asyncio.Task[list[tuple[Task, bool]]]) -> None:
    """After the user's Stop, one line in the conversation for each thing of that turn that still runs."""
    _apart(_say_left(stopping))


async def _say_left(stopping: asyncio.Task[list[tuple[Task, bool]]]) -> None:
    for task, kept in await stopping:
        try:
            if kept and task.state in ACTIVE:
                await _post_left(task, "listens", task.summary, _which(task), _own_words(task, None))
            for left in task.left.get("left_running", ()):      # its name is the process's own: for the window alone
                pid = f"pid {left['pid']}"
                name = pid if task.erased else f"{os.path.basename(left['command'].split(' ')[0])[:32]} ({pid})"
                await _post_left(task, "outside", name, name, pid)
            if more := task.left.get("left_running_more"):
                await _post_left(task, "more", task.summary, str(more), str(more), more=more)
            if task.left.get("left_check") == "unreadable":
                await _post_left(task, "unknown", task.summary, _which(task), _own_words(task, None))
        except Exception:  # noqa: BLE001
            logger.warning("background task %s: what the stop left isn't said", task.id, exc_info=True)


#: What a stop left, as the model reads it: a kept command, with its Stop on the Background page; a process that left its
#: command's group, which nothing here can stop; how many more of those there are; or that it couldn't be read.
LEFT_BY = {
    "listens": "{} still runs, because it listens on a port. It can be stopped on the Background page.",
    "outside": "{} still runs: it had left its command's group, so the stop didn't reach it.",
    "more": "More processes still run that had left their command's group, so the stop didn't reach them: {}.",
    "unknown": "Arslan couldn't check whether {} left a process running.",
}


async def _post_left(task: Task, left: str, what: str, shown: str, told: str, **more: int) -> None:
    """One line about what `left` (a key of `LEFT_BY`) names: `what` in the window's own line, `shown` in its text."""
    from server.db import session as db_session
    from server.db.models import ArslanMessage
    from server.orchestrator import memory
    from server.services import run_redact, run_registry
    from server.ws import protocol
    shown, told = (f"The turn was stopped. {LEFT_BY[left].format(name)}" for name in (shown, told))
    record = ended_record(task) | {"command": "" if task.erased else what, "state": "running", "left": left, "ran_s": 0,
                                   **more, **({} if left == "listens" else {"log": None})}
    message_id = await memory.add_message(task.conversation_id, "arslan", told, display_content=shown,
                                          background_end=json.dumps(record))
    if task.erased and record["command"]:       # its run was erased while this was being stored
        async with db_session.AsyncSessionLocal() as db:
            if (message := await db.get(ArslanMessage, message_id)) is not None:
                run_redact.erase_notice(message)
                shown, record = message.display_content, json.loads(message.background_end)
                await db.commit()
    run_registry.make_emit(task.conversation_id)(protocol.message(message_id, shown, "arslan")
                                                 | {"background_task": task.id, "background_end": record})


def _apart(work) -> asyncio.Task:
    """In a task and a context of its own: no turn's stop cuts it, and a quit waits for it (`stop_all`)."""
    ender = asyncio.get_running_loop().create_task(work, context=contextvars.Context())
    _enders.add(ender)
    ender.add_done_callback(_enders.discard)
    return ender


def _ending(task: Task) -> None:
    task.ender = _apart(_ended(task))


async def _ended(task: Task) -> None:
    try:
        await _tell(task)
    finally:
        task.told = True
    await _erase_if_waiting(task)


async def _erase_if_waiting(task: Task) -> None:
    from server.services import run_redact, tool_outputs
    if task.run_id in tool_outputs.waiting() and not task.going:       # erased before its end was told
        await run_redact.resume()


def over(run_id: int, *, answered: bool) -> None:
    """This run is over. A command whose end one of its waits returned was told by its answer; with none (an error, a
    stop, Arslan's own closing text), nobody was told, so the message is posted after all, once, and wakes no turn.
    Until here it stays on record, so a crash loses it neither (`tell_left`). And what this run started is from outside
    or not from now on (`Task.outside`); an end that was told meanwhile is framed as that says. A job's answer carries
    no mark yet: it is posted once its goal was checked, and never when the job is stopped before."""
    from server.services import background_jobs
    if mine := [task for task in _tasks.values() if task.run_id == run_id and task.outside is None]:
        for task in mine:
            task.outside = (not answered or background_jobs.inside_job()) and task.seen()
            if task.said is not None and task.said[1] != task.outside:
                _apart(_frame_again(task))
        _write_records()
    for task in [task for task in _tasks.values() if run_id in task.owed]:
        task.owed = set() if answered else task.owed - {run_id}
        if not task.owed:
            task.told = answered
            _apart(_owed(task, say=not answered))


async def _owed(task: Task, *, say: bool) -> None:
    await asyncio.wait({task.ender})
    task.told = False
    try:
        await _say(task) if say else _off_record(task)
    finally:
        task.told = True
    await _erase_if_waiting(task)


async def _say(task: Task) -> str | None:
    """Its end, in its conversation; None where that failed: it stays on record, and the next start says it."""
    note = ended_note(task)
    try:
        await _post(task, note)
    except Exception:  # noqa: BLE001
        logger.warning("background task %s: its note wasn't posted", task.id, exc_info=True)
        return None
    _off_record(task)
    return note


def _outcome(task: Task, result: dict) -> dict:
    """What its call would have said, for `read` and `wait`: `verify`'s whole result but for what is the call's alone."""
    if task.tool == "verify":
        from server.services import project_verify
        return {key: value for key, value in result.items()
                if key not in project_verify.IN_CALL_ONLY and value is not None}
    if task.adds:
        return {key: value for key, value in result.items() if key not in ("ok", "refresh")}
    return {key: result[key] for key in OUTCOME if result.get(key) is not None}


async def _tell(task: Task) -> None:
    from server.services import run_redact, tool_outputs
    future = task.future
    task.ended = time.time()
    if future.cancelled():
        task.state = "stopped"
        task.left_note = left_told(task.left, logged=task.log.path is not None)
    elif future.exception() is not None:
        task.state = "failed"
        logger.warning("background task %s failed: %s", task.id, type(future.exception()).__name__)
    else:
        result = future.result() or {}
        task.exit_code = result.get("exit_code")
        task.note = fixed_told(result, task.tool)   # #1267 review 10: HR-1's git note, told as beside a foreground command
        task.left_note = left_told(result, logged=task.log.path is not None)
        task.state = "time_limit" if result.get("code") == "time_limit" else (
            "exited" if result.get("exit_code") is not None else "failed")
        task.outcome = _outcome(task, result)
        if task.adds:
            task.state, task.exit_code = "exited", 0 if result.get("ok") or result.get("needs_sign_in") else 1
    task.log.close()
    # Rule 4: a `wait` that is on it now returns this end to the model, so no message says it again, once that run has
    # answered (`over`)
    waited_for = set(task.waiters)
    if None not in waited_for:
        task.owed = set(waited_for)
    task.recorded.set()
    if task.run_id in tool_outputs.waiting() and not run_redact.erased_going(task.run_id):
        # erased while it ran: its log goes now, and its note says how it ended
        forget(task.run_id.__eq__)
    _write_records()
    _prune(task.conversation_id)
    _changed(task.conversation_id)
    from server.services import checkpoints
    try:
        # The folder changes its whole life may have made (undo), while its run is live; `verify` writes only its copy,
        # and an installation only Arslan's own folders
        if task.run_id is not None and task.tool == "run_command":
            await checkpoints.note_command(task.run_id, task.cwd, task.started, task.ended, task.command)
    except Exception:  # noqa: BLE001 — never stops the note
        logger.warning("background task %s: its window wasn't noted", task.id, exc_info=True)
    finally:
        task.noted = True
    try:        # rule 7: the run ended before its last command: its record is closed with what that one changed
        await checkpoints.commands_ended(task.run_id)
    except Exception:  # noqa: BLE001
        logger.warning("background task %s: its run's record wasn't closed", task.id, exc_info=True)
    if task.run_id is not None:
        await settle(task.run_id)
    if task.stopped_by == "app_quit":
        return                          # stays on record: the next start says it (`tell_left`)
    with_its_turn = task.quiet and task.stopped_by == "run_end" and task.state == "stopped" and not task.adds
    if task.stopped_by in SILENT or with_its_turn or not task.conversation_id:
        task.owed = set()
        _off_record(task)
        return
    if waited_for:
        if None in waited_for:
            _off_record(task)           # a wait outside any run; else `over` does, once that run is
        return
    if (note := await _say(task)) is None:
        return
    if task.wakes and not task.erased and task.stopped_by is None and _idle(task.conversation_id):
        await _wake(task, note)


def _off_record(task: Task) -> None:
    task.on_record, task.said_at = False, time.time()
    _write_records()


def open_logs() -> set[Path]:
    """The logs commands are still writing: no erase and no pruning takes one away under its command."""
    return {task.log.path for task in _tasks.values() if task.state in ACTIVE and task.log.path is not None}


def running_runs() -> set[int]:
    """The runs with a background command still running, or whose end is being told."""
    return {task.run_id for task in _tasks.values() if task.going and task.run_id is not None}


def unnoted(run_id: int) -> bool:
    """Whether a command of this run still runs, or ended and isn't on the run's saved copy yet."""
    return any(task.run_id == run_id and not task.noted for task in _tasks.values())


def of_runs(runs: set[int]) -> list[Task]:
    """The commands of these runs that still run, or aren't on record yet: what an undo stops first (rule 7)."""
    return [task for task in _tasks.values() if task.run_id in runs and not task.noted]


async def stop_for_undo(tasks: list[Task], *, taken_back: str | None) -> None:
    """Stopped, and what each changed recorded, before its files or its turn go back. No note in the conversation that
    is `taken_back`: it would be a new message about something that is no longer in it. Any other one is told."""
    await asyncio.gather(*(stop(task, by="undo" if taken_back and task.conversation_id == taken_back else "user")
                           for task in tasks))
    if ends := {task.ender for task in tasks if task.ender is not None}:
        await asyncio.wait(ends, timeout=STOP_ALL_S)


def forget(gone: Callable[[int | None], bool]) -> None:
    """The details of the runs that are `gone` were erased: their ended commands leave the list, with what they printed.
    One still running stays, so it can be seen and stopped, and one whose end is being told until that is done (`_ended`)."""
    for task in [task for task in _tasks.values() if gone(task.run_id) and task.state not in ACTIVE]:
        task.erased, task.note, task.left_note, task.log.path = True, None, None, None
        task.outcome, task.left, task.capability = {}, {}, None
        task.log.discard()
        if not task.going:
            del _tasks[task.id]
    _left[:] = [row for row in _left if not gone(row["run_id"])]
    _write_records()                    # of one still running, its process group alone is left there


def _given(task: Task, by: str) -> str:
    return "the check's own limit" if task.tool == "verify" else f"the timeout_s {by}"


def _said_outside(task: Task) -> dict:
    """What the outcome of an installation says in words from outside: names, a program's error."""
    return {key: value for key, value in task.outcome.items()
            if value and (isinstance(value, list) or key in ("skill", "detail"))}


def _words(task: Task) -> str:
    """The same, one a line."""
    return "\n".join(f"{key}: {', '.join(map(str, value)) if isinstance(value, list) else value}"
                     for key, value in _said_outside(task).items())


def _never_started(task: Task) -> bool:
    """macOS's sandbox didn't start for it (`terminal_exec.NOT_STARTED`): nothing of the command ran or printed."""
    return task.state == "failed" and task.outcome.get("code") == "sandbox_not_started"


def _tail(task: Task) -> str:
    return _words(task) if task.adds else "" if _never_started(task) else task.log.tail_text()


#: Of a plugin that went in, and was stopped as it did (`plugin_package.stop_for`).
STOPPED = ("but it is off: the tools of one of its connections changed while it went in, and the user has to look at it "
           "in Capabilities")


def _how_adding_ended(task: Task) -> str:
    ran = _duration(task.ended - task.started) if task.ended is not None else None
    after = f", after {ran}" if ran else ""
    if task.state == "exited" and task.erased:
        return f"it ended{after}"
    if task.state == "exited" and task.outcome.get("tools_changed"):
        return f"it was added{after}, {STOPPED}"
    if task.state == "exited" and task.exit_code:
        return f"it isn't on: {task.outcome.get('error')}{after}"
    if task.state == "exited":
        return ("it was added, but it stays off until the user signs in to it" if task.outcome.get("needs_sign_in") is True
                else "it was added, tested and switched on") + after
    if ran is None:
        return "Arslan stopped while it was being added, and nothing was added"
    if task.state == "stopped":
        return f"{_who_stopped(task)} after {ran}, and nothing was added"
    return f"it couldn't be added, after {ran}, and it isn't on"


def _who_stopped(task: Task) -> str:
    return {"user": "the user stopped it", "model": "you stopped it",
            "run_end": "it was stopped with the turn that started it",
            "app_quit": "it was stopped when Arslan closed,"}.get(task.stopped_by or "", "it was stopped")


def _stopped_first(task: Task) -> bool:
    """Handed back while it was still being started, and stopped before it was."""
    return task.state == "stopped" and task.ended is not None and task.group is None and not task.adds


def how_it_ended(task: Task) -> str:
    if task.adds:
        return _how_adding_ended(task)
    if task.ended is None:      # the server's end isn't known, so no length: the Mac may have been off meanwhile
        since = time.strftime("%Y-%m-%d %H:%M", time.localtime(task.started))
        return ("it was still running when Arslan stopped, and it was stopped when Arslan started again. "
                f"It had been running since {since}" if task.stopped_by == "next_start" else
                "it was no longer found when Arslan started again, and how it ended wasn't seen: it may have "
                f"finished, or left something running. It had started at {since}")
    ran = _duration((task.ended or time.time()) - task.started)
    if _stopped_first(task):
        return f"{_who_stopped(task).rstrip(',')} before it had started, so nothing ran"
    if task.state == "stopped":
        return f"{_who_stopped(task)} after {ran}"
    if task.state == "time_limit" and task.hour:
        which = "Arslan can't fully read" if task.alone == "unread" else "that runs alone"
        return f"it was stopped at its time limit ({_duration(task.limit_s)}), which every command {which} has"
    if task.state == "time_limit" and task.limit_s:
        return f"it was stopped at its time limit, {_given(task, 'it was given')} ({_duration(task.limit_s)})"
    if task.state == "time_limit":
        return (f"it was stopped after reaching its background time limit "
                f"({_duration(task.life_s or 0)} in the background), after {ran}")
    if _never_started(task):
        return "it never started, because macOS's sandbox didn't start: nothing ran, and it can be run again"
    if task.state == "failed":
        return f"it couldn't run on (after {ran})"
    return f"it ended with exit code {task.exit_code} after {ran}"


def git_told(result: dict) -> str | None:
    """HR-1's git note, when Arslan's check of the result (`terminal_exec.explain`) wrote one: the one git check that
    runs when a background command ends (it also makes the conversation's next `git add` or `commit` ask first), so its
    end note says it (#1267 review 10). Only that note, a fixed text: the result's other notes are written for a call
    that returns (#1252's held-output note), and some name files or hosts unframed (#1267 review 11). v0.1.69: or, of
    the note of a step that failed, how it gets the permission for git's settings, fixed text too."""
    from server.services import command_sandbox as box
    note = result.get("note") or ""
    return next((told for told in (box.git_note(git_config=True), box.git_note(), box.GIT_CONFIG_HINT.strip())
                 if told in note), None)


def fixed_told(result: dict, tool: str) -> str | None:
    """`git_told`, v0.1.69's note that the command ran with the network off and what it couldn't read
    (`command_sandbox.left_out`, a command's only: `verify`'s field of that name is another text): fixed texts all."""
    from server.services import terminal_exec
    note = result.get("note") or ""
    notes = (terminal_exec.NETWORK_OFF_ASK_NOTE, terminal_exec.NETWORK_OFF_NOTE)
    off = next((told for told in notes if told in note), None)
    return " ".join(filter(None, (git_told(result), off, result.get("left_out") if tool == "run_command" else None))) or None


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


def ended_note(task: Task, *, named: bool = True) -> str:
    """`named`: with an installation's name, which its publisher wrote: in what the window shows, and in what is framed
    whole (`_post`), never in Arslan's own words to the model."""
    if task.adds:
        return f"Adding {_which(task) if named else task.id}: {how_it_ended(task)}." + (f" {ERASED}" if task.erased else "")
    if task.erased:
        return f"Background command {task.id}: {how_it_ended(task)}. {ERASED}"
    kind = "Command" if task.in_call else "Background command"      # one its call still waited for, in a crash
    if _stopped_first(task) or _never_started(task):
        return f"{kind} {_which(task)}: {how_it_ended(task)}."
    whole = "Its whole output" if task.ended is not None else "What it printed until then"
    where = (f"{whole} is in {task.log.path} (read it with read_file)." if task.log.path is not None
             else "Its output wasn't saved to a file.")
    from server.services import terminal_exec
    off = terminal_exec.ran_offline(task.facts)     # v0.1.69: said however it ended and whatever it printed
    fact = f"{off}." if off and off not in (task.note or "") else None
    said = "".join(f" {told}" for told in (fact, task.note, task.left_note) if told)
    return f"{kind} {_which(task)}: {how_it_ended(task)}.{said} {where}"


def _which(task: Task) -> str:
    return f"{task.id} (`{task.summary}`)" if task.summary else task.id


def _own_words(task: Task, run_id: int | None) -> str:
    """The same in Arslan's own words to the model, which mark no turn: a command from outside by its handle alone."""
    return task.id if from_outside(task, run_id) else _which(task)


#: In place of a background command's own words, once its run's details were erased.
ERASED = "Its command and output were erased with the run's details."


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds // 3600} h {round(seconds % 3600 / 60)} min"


def from_outside(task: Task, run_id: int | None = None) -> bool:
    """`Task.outside`, or while the turn that started it goes on, that turn's mark so far. That turn itself (`run_id`)
    is marked already, and reads its command as before."""
    return task.outside if task.outside is not None else task.run_id != run_id and task.seen()


def _online(task: Task) -> bool:
    """Whether its output counts as outside content, as its own call's result would."""
    from server.orchestrator import untrusted
    return task.adds or from_outside(task) or untrusted.counts_as_external(task.tool, {"command": task.command}, task.facts)


def _framed(task: Task, text: str) -> str:
    from server.orchestrator import untrusted
    web = task.adds or from_outside(task) or untrusted.from_the_web(task.tool, {"command": task.command}, task.facts)
    return untrusted.wrap_external(text) if web else untrusted.wrap_tool_output(text)


async def _post(task: Task, note: str, tail: str | None = None) -> None:
    """One message in its conversation: Arslan's words, then the last lines (`tail`, or the log's) framed as the
    command's output (outside content where that command's own result would be: `_online`)."""
    from server.orchestrator import memory
    from server.services import run_registry
    from server.ws import protocol
    tail = _tail(task) if tail is None else tail
    shown = f"{note}\n\n```\n{tail}\n```" if tail else note
    outside, stored = from_outside(task), _stored(task, note, tail)
    record = ended_record(task)
    message_id = await memory.add_message(task.conversation_id, "arslan", stored, display_content=shown,
                                          background_end=json.dumps(record))
    task.said = message_id, outside
    if from_outside(task) != outside:           # its turn ended while this was being stored
        await _frame_again(task)
    if task.erased and record["command"]:       # its run was erased while this was being stored
        shown, record = ended_note(task), ended_record(task)
    run_registry.make_emit(task.conversation_id)(protocol.message(message_id, shown, "arslan")
                                                 | {"background_task": task.id, "background_end": record})


def _stored(task: Task, note: str, tail: str) -> str:
    """The message of its end as the model reads it."""
    from server.orchestrator import untrusted
    from server.services import net_policy
    if _online(task):
        # Review round 1: framed as a job's result is (S64-0b), so a later turn, and a summary folding it, count it
        # as outside content (`untrusted.outside_history`), as the same output does in the foreground
        return untrusted.job_result(f"{note}\n\nIts last lines:\n{tail}" if tail else note)
    net_policy.note_sites(task.conversation_id, tail)
    return f"{note}\n\nIts last lines:\n{_framed(task, tail)}" if tail else note


async def _frame_again(task: Task) -> None:
    """Its end was told while its turn still went, by that turn's mark then: the message is framed by how it ended."""
    from server.db import session as db_session
    from server.db.models import ArslanMessage
    try:
        async with db_session.AsyncSessionLocal() as db:
            if (message := await db.get(ArslanMessage, task.said[0])) is not None:
                message.content = _stored(task, ended_note(task), _tail(task))
                await db.commit()
    except Exception:  # noqa: BLE001 — never fails the run
        logger.warning("background task %s: its message wasn't framed again", task.id, exc_info=True)


def ended_record(task: Task) -> dict:
    """The program's own record of how a task ended, as the window's quiet line shows it (never model text)."""
    return {"id": task.id, "run_id": task.run_id, "command": task.summary, "state": task.state, "exit_code": task.exit_code,
            "stopped_by": task.stopped_by, "started": task.started, "ran_s": task.ran_s,
            "log": str(task.log.path) if task.log.path else None,
            **_adding(task), **_added(task)}


def _idle(conversation_id: str) -> bool:
    from server.services import sub_sessions
    return sub_sessions._idle(conversation_id)


#: What a woken turn is to do. For the model only: the job's goal, which the window shows, is `command_ended_goal`
#: or `capability_ended_goal`.
WOKEN = ("A background command ended. Look at how it went and tell the user briefly; start nothing again unless the user "
         "asked for it to keep running.")
WOKEN_ADDED = ("Adding a capability ended. Tell the user briefly how it went. If it is on, the step it was added for can be "
               "done now.")


async def _wake(task: Task, note: str) -> None:
    """One ordinary turn, as a background job of the conversation: what it starts in the background is unattended
    (it is inside a job), so its end wakes nothing. One a restart takes before it began is not told of: the command's
    end is, already."""
    from server.services import background_jobs, runtime_messages
    tail = _tail(task)
    if task.adds:
        note, tail = ended_note(task, named=False), f"adding: {task.summary}\n{tail}".strip()
    if tail:
        note = f"{note}\n\nIts last lines:\n{_framed(task, tail)}"
    try:
        goal = runtime_messages.render("capability_ended_goal" if task.adds else "command_ended_goal",
                                       await runtime_messages.selected_locale())
        await background_jobs.start(task.conversation_id, goal, [], outside_seen=_online(task),
                                    aside=f"{WOKEN_ADDED if task.adds else WOKEN}\n\n{note}", by_run=task.run_id,
                                    wait_told=False)
    except Exception:  # noqa: BLE001 — the note is posted; the user's next message reads it
        logger.warning("background task %s: no turn was woken", task.id, exc_info=True)


def added(conversation_id: str | None, since: float) -> set[str]:
    """The installations handed back here that switched something on since then: a turn's tools are read again."""
    return {task.id for task in for_conversation(conversation_id)
            if task.adds and task.state == "exited" and task.exit_code == 0 and task.ended >= since}


def _prune(conversation_id: str) -> None:
    from server.services import run_registry
    ended = [t for t in _tasks.values() if t.conversation_id == conversation_id and t.state not in ACTIVE
             and not t.on_record
             and (t.run_id is None or run_registry.get(t.run_id) is None)]      # else its steps aren't written yet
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


async def wait(task: Task, seconds: float, conversation_id: str | None = None) -> dict:
    """Rule 4: until it ends, `seconds` at most, then what `read` gives. A message the user sent meanwhile ends the
    wait too: the turn takes it at its next step (`steering`)."""
    from server.services import execution_context, steering
    until = time.monotonic() + seconds
    task.waiters.append(run := execution_context.current_run_id())
    try:
        while task.state in ACTIVE and (left := until - time.monotonic()) > 0:
            if conversation_id and steering.waiting(conversation_id):
                break
            await asyncio.wait({task.future}, timeout=min(left, 0.5))
            if task.future.done():
                await task.recorded.wait()
    finally:
        task.waiters.remove(run)
    return read(task) | {"ran_s": round((task.ended or time.time()) - task.started)}


def announce(conversation_id: str | None, run_id: int | None = None, *, since: float | None = None) -> list[str]:
    """Rule 5: Arslan's own words for each command of this conversation that has run ANNOUNCE_S and still runs, once
    each, and for each that ended while this turn did something else, once a turn: its message came after the turn had
    read the conversation (`since`, when the turn began). Another run's command is left to that run while it is going,
    so a job never takes the word meant for the chat."""
    from server.services import run_registry
    since = run_registry.began(run_id) or since
    said = []
    for task in for_conversation(conversation_id):
        ran = time.time() - task.started
        if task.run_id not in (None, run_id) and run_registry.get(task.run_id) is not None:
            continue
        # By its handle alone: an installation, whose name is its publisher's, and a command from outside
        which = f"Adding {task.id}" if task.adds else f"Command {_own_words(task, run_id)}"
        if task.state not in ACTIVE:
            unread = since is not None and (task.said_at is None or task.said_at >= since)
            if unread and run_id not in task.heard and task.stopped_by not in SILENT:
                task.heard.add(run_id)
                said.append(f"{which} has ended: {how_it_ended(task)}. Read it (process, action read) for what it is "
                            "and what came of it before you say how it went." if task.adds else
                            f"{which} isn't running any more: {how_it_ended(task)}. Read what it printed "
                            "(process, action read) before you say how it went.")
            continue
        if task.announced or task.state != "running" or ran < ANNOUNCE_S:
            continue
        task.announced = True
        if task.adds:
            said.append(f"{which} started {_duration(ran)} ago and is still going on. Wait for it (process, action "
                        "wait) if the next step needs it. Until it ends, don't say it is added: say it is still being "
                        "added.")
            continue
        said.append(f"{which} started {_duration(ran)} ago and is still running. Wait for it (process, "
                    "action wait) if you need its result, or stop it if it isn't needed. Until it ends, don't say it "
                    "is done: say it is still running.")
    return said


def read(task: Task) -> dict:
    """What it printed since this conversation's last read, at most READ_CHARS (repeats folded), with its state, and
    once it has ended what a call that saw its end returns (`OUTCOME`)."""
    from server.services import execution_context, terminal_exec
    if task.adds:
        return _read_adding(task)
    out = {"id": task.id, "state": task.state, "command": task.summary,
           "log": str(task.log.path) if task.log.path is not None else None, **task.facts}
    if task.state not in ACTIVE:
        task.heard.add(execution_context.current_run_id())
        out |= {"ended": how_it_ended(task), **task.outcome}
        # for one card (`tool_execute`), as after a foreground run
        if not terminal_exec.succeeded(out) and task.outcome.pop("net_refused", None):
            out |= {"net_refused_by": task.command, "net_unread": task.unread}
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


def _read_adding(task: Task) -> dict:
    """The same of an installation: what its call would have said, with the words from outside in `output`, which is
    framed (`untrusted._background`)."""
    from server.services import execution_context
    out = {"id": task.id, "state": task.state, "adding": task.summary}
    if task.state in ACTIVE:
        return out | {"note": "It is still being added, and isn't available yet."}
    task.heard.add(execution_context.current_run_id())
    outside = _said_outside(task)
    said = {key: value for key, value in task.outcome.items() if key not in ("installed", "added", *outside)}
    return out | {"ended": how_it_ended(task), **said, "output": _words(task)}


def _reset_for_tests() -> None:
    global _numbers, _written
    _written = None
    _tasks.clear()
    _in_call.clear()
    _alone.clear()
    _left.clear()
    _enders.clear()
    _numbers = itertools.count(1)
