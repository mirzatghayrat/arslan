"""Run one shell command for Arslan (0.1.48).

A real shell (`bash -p -c`) in the user's folder, with the user's PATH (Homebrew
included, which a Finder-launched app does not inherit) and only the ambient
basics in its environment: provider keys and Arslan's own secret never reach a
command. S2a-3: bash because it's the one grammar shell_grammar reads, and
privileged mode because it skips $ENV and $BASH_ENV, imports no functions and
ignores SHELLOPTS, so nothing outside the command's text changes how it is read.
It was `zsh -c`, which read ~/.zshenv first. Whether a command may run at all is decided before this, by
terminal_policy and the confirmation card; this only runs it, bounded in time
and output — since 0.1.51 inside the workspace sandbox (command_sandbox) unless
the user clicked to let it out.
"""
from __future__ import annotations

import asyncio
import collections
import contextlib
import contextvars
import os
import re
import signal
import time
import uuid
from pathlib import Path

from server.mcp.spawn_env import child_environment, merged_path

# 0.1.50: set by the tool loop (never by the model) while a run is wrapping up:
# commands still run — processing files already fetched is how a deliverable gets
# made — but without network, so wrap-up cannot become more research.
OFFLINE: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_offline", default=False)
# v0.1.66 (loosening 2): set by the tool loop only, from the gate's plan: a command Arslan can't read, run online; its
# proxy run reaches only approved sites (`net_policy.Run.unread`).
#: #1149 round 2: what the model reads when a command Arslan can't read left something running and it was ended.
UNREAD_LEFT_NOTE = ("What this command left running in the background was stopped when it ended: Arslan can't fully "
                    "read it, so nothing it started outlives it. Run a job that must keep going in the foreground, "
                    "within this command.")
#: v0.1.69: the same for a command under a once-only app-data card (`OPEN_ONCE`), or with a protected place its own card
#: opened (`OPENS`, `WRITE_ALSO`): what is open is open to it alone.
APP_DATA_LEFT_NOTE = ("What this command left running was stopped when it ended: what the user opened for it was "
                      "open to this command only.")
#: #1194: what the model is told when a command left a process running; the user sees it on the step (run_process).
LEFT_NOTE = ("This command left {what} running: {which}. Arslan didn't stop it; it can go on doing what this command "
             "could. The user sees this on the step; mention it if they didn't ask for something to keep running. A "
             "process that left its group isn't found when its environment can't be read (macOS hides it for its own "
             "programs, such as sh, bash, perl or sleep) or no longer carries the command's marker (cleared, or removed "
             "on purpose).")
LEFT_UNCHECKED_NOTE = "Arslan couldn't check whether this command left a process running."
UNREAD: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_unread", default=False)

# 0.1.51 P3: set by the tool loop (never by the model), and only after the user
# clicked: this command runs outside the workspace sandbox.
OUTSIDE_SANDBOX: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_outside_sandbox", default=False)

# v0.1.69: set by the tool loop only, for one call whose network is off because the turn read outside content, where
# the user can be asked for it (not while a run wraps up, nor with nobody to ask): a failure may say so (`explain`).
ASK_NETWORK: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_ask_network", default=False)

# v0.1.69: set by the tool loop only: whether this step may call `process` (a sub-session has no such tool). Only
# then does a note name it.
PROCESS_USABLE: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_process_usable", default=True)

# S2a-1 piece 4 (U11): set by the tool loop only, for one call whose Apple Events or Shortcuts card
# the user approved and whose command is one plain call (task_service.unwrapped_once): no wrapper.
UNWRAPPED: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_unwrapped", default=False)

# HR-1: set by the tool loop only, for one call let out of the sandbox by this conversation's grant with no click on
# its own card: the outside floor keeps the files that make something run later unwritable (ruling 2).
HOLD_RUN_LATER: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_hold_run_later", default=False)
# v0.1.66 (the launchd gap, the user's decision of 2026-12-01): set by the tool loop only, for one call let out of the
# sandbox with no click on its own card (a stored grant, or Full access's yes): the outside floor never starts launchctl.
HOLD_LAUNCHCTL: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_hold_launchctl", default=False)

# HR-1b: set by the tool loop only, for one call in the sandbox under this conversation's git_config grant.
GIT_CONFIG: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_git_config", default=False)
# SBX-5b: set by the tool loop only, for one call in the sandbox whose once-only `app_data` card the user clicked: the
# one app's listed folder its profile reopens read-only (`command_sandbox.commands_profile(open_once=...)`).
OPEN_ONCE: contextvars.ContextVar[Path | None] = contextvars.ContextVar("terminal_open_once", default=None)
# The protected places the user's click on this command's own card opened for it, in the sandbox only, for writing
# (`command_gate._protected`, `command_sandbox.commands_profile(opens=...)`).
OPENS: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar("terminal_opens", default=())
# The folders of this command's `write_also` card (`write_also.Folder`), opened by the yes to it, in the sandbox only.
WRITE_ALSO: contextvars.ContextVar[tuple] = contextvars.ContextVar("terminal_write_also", default=())
#: v0.1.69: set by the tool loop only, for one call whose own card said that it publishes, pushes or uploads, and which
#: the user clicked: the sites that card was about (`sent_to.sites`), which the click opens to it, whatever sign-in the
#: work folder holds (`net_policy.Run.sends`).
SENDS: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar("terminal_sends", default=frozenset())
# ASK1-b round 1 (G2): set by the tool loop only, from the gate's plan, for a scheduled fire's command: it runs in the
# sandbox or not at all (`executors.RunCommand`).
SANDBOX_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_sandbox_only", default=False)
# v0.1.66 (the read-twice property, the #1079 audit): set by the tool loop only, from the gate's plan: the settings the
# gate read (`command_gate.GateReadings`: the sandbox switch, the work folder, the permission mode). Its
# cards, its floor and every hold were decided from them, so a command that finds one read differently as it starts
# doesn't run (`executors.RunCommand`). None: no gate reading (a caller outside the tool loop), so nothing is compared.
GATE_READINGS: contextvars.ContextVar[object | None] = contextvars.ContextVar("terminal_gate_readings", default=None)
# B5 (v0.1.66): set by the tool loop only. READ_ONLY, from the gate's plan: a plan-mode command, run in the sandbox,
# offline, writing only in its run's temp folder (`command_sandbox.commands_profile(read_only=True)`). CONVERSATION:
# whose command it is, so the executor reads the mode again when the command starts (`executors.RunCommand`).
READ_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_read_only", default=False)
CONVERSATION: contextvars.ContextVar[str | None] = contextvars.ContextVar("terminal_conversation", default=None)
# L7-5: set for a goal job (`background_jobs._run`), never by the model: each of its commands, the host's `check:` runs
# and the worker's alike, keeps Python's bytecode in a fresh, empty folder of its own under Arslan's data folder
# (`PYTHONPYCACHEPREFIX`), removed after it. So no `__pycache__` is written beside the protected tests, and none
# planted there, or left from an earlier command, is ever loaded in their place.
PYCACHE_APART: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_pycache_apart", default=False)
#: HR-1b: what a command under that grant gets in its environment (`_run`): no template folder for clone and init.
GIT_CONFIG_ENV = {"GIT_TEMPLATE_DIR": ""}

SHELL = ("/bin/bash", "-p")
#: v0.1.68: first on a sandboxed command's PYTHONPATH where PIP_USE_DEPRECATED is set (`_run`); only `pip` is in it.
SANDBOX_PYTHON = Path(__file__).resolve().parent.parent / "resources" / "sandbox_python"
DEFAULT_TIMEOUT_S = 120
MIN_TIMEOUT_S = 5
MAX_TIMEOUT_S = 3600        # the most `timeout_s` may give a command
#: v0.1.69 (docs/specs/2026-12-23-slow-commands.md, rule 1): how long a foreground command may hold the model. One
#: still running then goes on in the background and the call returns what it printed so far. One number for every
#: command; to be measured before it is final.
WAIT_S = 30
#: Ten minutes, for what isn't run_command's own limit: verify's test run, and how long a background start's shell may
#: leave something holding its output. Also what a command may always ask for near a run's wrap-up.
SHORT_MAX_TIMEOUT_S = 600
MAX_OUTPUT_CHARS = 30_000
# 0.1.62 F1: what one stream (stdout or stderr) may hold in memory while a command runs. Output
# used to be read whole at the end, so a command that floods its output could take all the
# memory. 8 MB keeps a long build or test log whole (the model sees 30,000 characters of it; the
# rest goes to disk) and bounds a runaway; past it the head and the tail are kept.
MAX_BUFFER_BYTES = 8 * 1024 * 1024
# After a time limit kills the process group, how long to wait for the output still in the
# pipes. A child that left the group can hold a pipe open forever; never wait on it unbounded.
DRAIN_AFTER_KILL_S = 5.0
# #1252 (#1266, L6): once the shell has exited, how long its output may still take to arrive. Something the command
# started in the background (`cmd &`, `a && b &`) keeps the pipes open; the call returns after this instead of waiting
# for that process to end (it waited to the time limit), and that process's later output is read and dropped, so it
# never blocks or dies on a full or closed pipe.
PIPE_GRACE_S = 1.0
GROUP_CHECK_S = 2.0          # L6 review: how often a background task's wait for its output sees whether its group is left
#: L6 review: the call's time limit, for a command kept past its call (`background_tasks`): what a foreground command
#: left holding its output is stopped when that limit would have stopped the command (as before #1252's fix).
HELD_LIMIT_S: contextvars.ContextVar[int | None] = contextvars.ContextVar("terminal_held_limit", default=None)
#: v0.1.68: the sandbox switch as the executor read it when it started the command; only for the step's record of where
#: it ran (`run_trace.note_ran`).
SANDBOX_SWITCHED_OFF: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_switched_off", default=False)
#: L6 review: set by the tool loop for a goal's own check (`goal_checks`): it ends in its call, never moved.
HOST_CHECK: contextvars.ContextVar[bool] = contextvars.ContextVar("terminal_host_check", default=False)
#: L6 review: the groups whose leftovers hold a returned call's output, each stopped at its call's limit
#: (`_end_held_at`), or at once by `end_held` (Arslan quits, the conversation is deleted).
_held: dict = {}
#: #1252: what the model reads when it returned that way. #1208's note (`_tell_left`) says which processes were left.
HELD_OUTPUT_NOTE = ("Something this command started in the background still holds its output, so the call returned "
                    "when the shell ended and what that process prints from now on isn't shown. It is stopped when "
                    "this call's time limit would have stopped the command. To keep a server or watcher running and "
                    "read its output, use run_in_background.")
# L6 (#1266): set by `background_tasks` only, never by the model, for a command it may keep running: where its output
# also goes as it comes (`background_tasks.Log`), and who is told, once it has started, its process group, its sandbox,
# whether it is offline, whether it only fell offline (`fell_offline`: "held" where the proxy only couldn't move) and the
# proxy's record of it (`net_policy.Run`, None with no proxy).
OUTPUT_LOG: contextvars.ContextVar[object | None] = contextvars.ContextVar("terminal_output_log", default=None)
ON_SPAWN: contextvars.ContextVar[object | None] = contextvars.ContextVar("terminal_on_spawn", default=None)
#: v0.1.69: the same, for a command that is stopped in the background: called then, it gives where to note what the
#: stop left running (`_tell_left`), since a stop has no result to say it. None: its call still waited, so nobody is.
LEFT_BY_STOP: contextvars.ContextVar[object | None] = contextvars.ContextVar("terminal_left_by_stop", default=None)
#: #1252: the reads left draining a pipe that outlived its command (`_execute`), held so they aren't collected.
_draining: set = set()


def clip(text: str, limit: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    """Head and tail of long output: the end of a log is usually where the error is."""
    if len(text) <= limit:
        return text, False
    half = limit // 2
    return text[:half] + f"\n… [{len(text) - limit} characters omitted] …\n" + text[-half:], True


def fold_repeats(text: str, min_run: int = 3) -> str:
    """0.1.52 S2 (borrowed from mu, which measured -51% characters on test logs): a run
    of identical consecutive lines shows once, with how many more there were. Only what
    the model sees; the full output, when long, still goes to disk untouched."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        j = i
        while j + 1 < len(lines) and lines[j + 1] == lines[i]:
            j += 1
        run = j - i + 1
        if run >= min_run and lines[i].strip():
            out.extend([lines[i], f"… (the line above repeated {run - 1} more times)"])
        else:
            out.extend(lines[i:j + 1])
        i = j + 1
    return "\n".join(out)


def limit_of(value) -> int | None:
    """The limit `timeout_s` gives a command, counted from its start; None where the model gave none: then nothing but
    its end, a stop or an unattended run's life ends it (rule 2)."""
    try:
        seconds = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return max(MIN_TIMEOUT_S, min(seconds, MAX_TIMEOUT_S))


def timeout_of(value) -> int:
    """The time a call may run for what the model asked: a command that is held until it ends, and what a returned
    call left holding its output."""
    return limit_of(value) or DEFAULT_TIMEOUT_S


class _Capped:
    """One stream's output, read as it comes, at most MAX_BUFFER_BYTES in memory: the head
    and the tail, and how many bytes in between were dropped."""

    def __init__(self, limit: int = MAX_BUFFER_BYTES):
        self.half = limit // 2
        self.head = bytearray()
        self.tail: collections.deque[bytes] = collections.deque()
        self.tail_len = 0
        self.dropped = 0
        self.closed = False         # #1252: its command returned; what a leftover process still prints is dropped

    def add(self, chunk: bytes) -> None:
        if self.closed:
            return
        room = self.half - len(self.head)
        if room > 0:
            self.head += chunk[:room]
            chunk = chunk[room:]
        if not chunk:
            return
        self.tail.append(chunk)
        self.tail_len += len(chunk)
        while self.tail_len > self.half:
            excess, first = self.tail_len - self.half, self.tail[0]
            if len(first) <= excess:
                self.tail.popleft()
                cut = len(first)
            else:
                self.tail[0] = first[excess:]
                cut = excess
            self.tail_len -= cut
            self.dropped += cut

    def data(self) -> bytes:
        gap = f"\n… [{self.dropped} bytes dropped while running] …\n".encode() if self.dropped else b""
        return bytes(self.head) + gap + b"".join(self.tail)


async def _pump(stream: asyncio.StreamReader, into: _Capped, log=None) -> None:
    while chunk := await stream.read(65536):
        into.add(chunk)
        if log is not None and not into.closed:     # L6: a command Arslan may keep running (`background_tasks.Log`)
            log.write(chunk)


async def _exited(proc) -> int | None:
    """#1252: the process's own exit. On Python 3.11 `proc.wait()` also waits until every pipe is closed, which a
    process the command left running keeps open; the protocol hears the exit itself (`process_exited`, called as the
    child is reaped). A process object without that protocol (a test's) is waited for as before."""
    protocol = getattr(proc, "_protocol", None)
    if proc.returncode is not None or not hasattr(protocol, "process_exited"):
        return await proc.wait()
    done = asyncio.get_running_loop().create_future()
    heard = protocol.process_exited

    def exited():
        heard()
        if not done.done():
            done.set_result(None)
    protocol.process_exited = exited
    if proc.returncode is not None:     # reaped meanwhile
        return proc.returncode
    await done
    return proc.returncode


def _keep_draining(pending, *buffers: _Capped) -> None:
    """#1252: the reads of a pipe a leftover process holds go on, into nothing, until that process closes it."""
    for buffer in buffers:
        buffer.closed = True
    for task in pending:
        _draining.add(task)
        task.add_done_callback(_draining.discard)


async def _end_held_at(proc, pending, delay: float) -> None:
    """L6 review: the call's leftovers that hold its output are stopped at its time limit, as the limit stopped them
    before #1252's fix (the group is Arslan's own: its pipes still open means a process of it may be left)."""
    try:
        _, pending = await asyncio.wait(pending, timeout=max(0.0, delay))
    except asyncio.CancelledError:
        # L6 review: cancelled when Arslan quits after `end_held` ran (a call that returned during the shutdown)
        # (the loop's teardown may cancel its reads first, so whether they are done says nothing here)
        if _group_alive(proc.pid):
            _kill_group(proc)
        raise
    if pending and _group_alive(proc.pid):
        _kill_group(proc)


def _hold(proc, pending, delay: float | None) -> None:
    if delay is None:
        return
    ender = asyncio.ensure_future(_end_held_at(proc, set(pending), delay))
    _held[ender] = (proc, CONVERSATION.get())
    ender.add_done_callback(lambda done: _held.pop(done, None))


def end_held(conversation_id: str | None = None) -> None:
    """Arslan quits (every conversation) or a conversation is deleted: what its calls left holding output stops now."""
    for ender, (proc, whose) in list(_held.items()):
        if conversation_id is None or whose == conversation_id:
            if _group_alive(proc.pid):
                _kill_group(proc)
            ender.cancel()


def _pid_taken(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_group(proc) -> None:
    if getattr(proc, "returncode", None) is not None and _pid_taken(proc.pid):
        # L6 review: the shell was reaped, so a live process with its pid is another's: the number was reused, and
        # so may be the group's (a group outlives its leader only while a process of it is left, which keeps the
        # number from being given out again)
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        # as `_group_alive` reads it: EPERM means no process left in the group that we can signal (on macOS, only
        # zombies), so there is nothing this kill could stop; raising it broke `run` on a command that had exited
        pass


async def _cancel(tasks) -> None:
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _reap_then_cancel(tasks) -> None:
    """After the kill on a cancel: wait for the process to be reaped (`tasks[0]` is `proc.wait()`), at most
    DRAIN_AFTER_KILL_S as after a time limit, then stop the reads. Until the kernel has reaped it a killed process
    still counts as alive, so `run_temp.finish` would keep the run's temp folder (SBX-3 §1a), and a command outside
    any run has no later finish: its folder stayed until the next start's sweep (#813 review 12)."""
    await asyncio.wait(tasks[:1], timeout=DRAIN_AFTER_KILL_S)
    await _cancel(tasks)


def _group_alive(pgid: int) -> bool:
    """A process of the group is left that can still run (EPERM on macOS: only zombies are left)."""
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


async def _end_group(proc) -> bool:
    """HR-1b: kills what is left of the group, waits until none can run (at most DRAIN_AFTER_KILL_S); was one left?"""
    left = _group_alive(proc.pid)
    _kill_group(proc)
    deadline = asyncio.get_running_loop().time() + DRAIN_AFTER_KILL_S
    while _group_alive(proc.pid) and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)
    return left


def _reads_a_saved_output(result: dict) -> bool:
    from server.services import tool_outputs
    folder = str(tool_outputs.outputs_dir())
    return folder in f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"


async def run(command: str, *, cwd: Path, timeout_s: int = DEFAULT_TIMEOUT_S,
              offline: bool = False, sandbox: bool = False, closed: list[Path] = (),
              readable: list[Path] = (), copies: list[Path] = (), unwrapped: bool = False,
              hold_run_later: bool = False, git_config: bool = False, walk_root: Path | None = None,
              open_once: Path | None = None, hold_launchctl: bool = False, read_only: bool = False,
              private: Path | None = None, closed_again: list[Path] = (), project: Path | None = None) -> dict:
    """`sandbox`: run inside the workspace sandbox. Where seatbelt is missing or
    cannot start, the command runs as before and the result says
    sandbox="unavailable" (offline mode still refuses without isolation).

    S2a-1 piece 4 (U11): outside the sandbox the command runs under the minimal profile
    (sandbox="outside"), except an approved plain osascript or `shortcuts run` (`unwrapped`, set by
    the tool loop for that one call), which runs with no wrapper (sandbox="off"), as does any
    command where seatbelt cannot start.

    SBX-3 §1a: TMPDIR is the run's own folder (`run_temp`), shared by the run's commands; a command
    outside any run gets one of its own that goes with it.

    HR-1b: `git_config`, the grant, lifts the config deny in the sandbox, unless a config there is a link or has a
    second name, or the work folder can't be looked through (`git_config_lift.lift_allowed`: then it runs held, with
    `git_config_note`). #1266 row 12: nothing is snapshotted or put back around a command any more.

    SBX-10: `walk_root`, a sub-session's commander's workspace, is walked for run-later files in the sandbox's
    profile (`command_sandbox.wrapper`); writes stay in `cwd`.

    SBX-5b: `open_once`, in the sandbox only, one app's listed folder the profile reopens read-only for this command
    (its once-only card's click, `command_gate._app_data`); a folder the profile refuses means the command doesn't
    start.

    B5 (v0.1.66): `read_only`, a plan-mode command: in the sandbox, offline, writing only in the run's temp folder. The
    caller passes `sandbox` and `offline` too; a write the kernel refused is told it was plan mode (`explain`).

    #1188: `private`, a verify run's own area (`project_verify`), in the sandbox only: its TMPDIR is `private/tmp` and
    its commands cache `private/cache`, not the run's temp or the shared cache, which other commands read; its profile
    closes the rest of verify's root and lets nothing in the area get an ACL or a flag; and its process group is ended
    when it ends, however it ends (`ended_left_running` when something was left). `project`: the work folder its copy
    is of, which is the one looked at for a sign-in (`folder_signins`)."""
    from server.services import execution_context, git_config_lift, run_temp
    if private is not None and not sandbox:
        raise ValueError("a verify run's own area is for a sandboxed run only")
    temp = (contextlib.nullcontext((None, Path(private) / "tmp")) if private is not None
            else run_temp.for_command(execution_context.current_run_id()))
    with temp as (temp_key, tmp), _pycache() as pycache:
        kw = dict(command=command, cwd=cwd, timeout_s=timeout_s, offline=offline, sandbox=sandbox, closed=closed,
                  readable=readable, copies=copies, unwrapped=unwrapped, tmp=tmp, temp_key=temp_key,
                  hold_run_later=hold_run_later, walk_root=walk_root, open_once=open_once if sandbox else None,
                  pycache=pycache, hold_launchctl=hold_launchctl, read_only=read_only and sandbox, private=private,
                  closed_again=closed_again, project=project)
        lift, held_note = True, ""
        if git_config and sandbox:     # HR-1b: a config with a second name keeps the run held, as on main
            lift, held_note = await asyncio.to_thread(git_config_lift.lift_allowed, cwd, closed)
        with contextlib.ExitStack() as until_over:
            result = await _run(**kw, git_config_ok=bool(git_config and sandbox and lift), until_over=until_over)
        if held_note:
            result["git_config_note"] = held_note
    return result


@contextlib.contextmanager
def _pycache():
    """L7-5 (`PYCACHE_APART`): the command's own bytecode folder, or None outside a goal job."""
    if not PYCACHE_APART.get():
        yield None
        return
    import shutil
    import tempfile
    from server.config import data_dir
    base = data_dir() / "goal-pycache"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = tempfile.mkdtemp(dir=base)
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


async def trust_service_allowed() -> bool:
    """SBX-6a: the user's "Allow system certificate checks in the sandbox" (default off), for commands and
    installed MCP servers online. Off when unreadable."""
    try:
        from server.db import session as db_session
        from server.services import settings_service
        async with db_session.AsyncSessionLocal() as db:
            return await settings_service.sandbox_system_certificates(db)
    except Exception:  # noqa: BLE001 — a setting that can't be read is the default: off
        return False


async def _run(command: str, *, until_over: contextlib.ExitStack, cwd: Path, timeout_s: int, offline: bool,
               sandbox: bool, closed: list[Path],
               readable: list[Path], copies: list[Path], unwrapped: bool, tmp: Path, temp_key: int,
               hold_run_later: bool = False, git_config_ok: bool = False, walk_root: Path | None = None,
               open_once: Path | None = None, pycache: str | None = None, hold_launchctl: bool = False,
               read_only: bool = False, private: Path | None = None, closed_again: list[Path] = (),
               project: Path | None = None) -> dict:
    # TMPDIR and a nested zsh's TMPPREFIX (`zsh -c`, a `#!/bin/zsh` script, which writes its here-documents there) stay
    # in the run's folder. bash 3.2 (/bin/bash) ignores TMPDIR for its here-documents (measured under seatbelt,
    # v0.1.66-beta.3): it tries /var/tmp, /tmp, /usr/tmp and then the current folder, which the commands profile lets
    # it write since D3 (`command_sandbox.shared_tmp`); plan mode's doesn't, and `explain` says so.
    # Off the event loop: before the supervisor's prewarm, the first call reads the login shell (#674 review).
    env = child_environment({}, {"PATH": await asyncio.to_thread(merged_path), "TERM": "dumb", "NO_COLOR": "1",
                                 "HOMEBREW_NO_AUTO_UPDATE": "1", "TMPDIR": str(tmp),
                                 # #1194: this command's own marker, inherited by what it starts (`_tell_left`)
                                 "ARSLAN_COMMAND_ID": uuid.uuid4().hex,
                                 "TMPPREFIX": os.path.join(tmp, "zsh")})
    from server.services import command_sandbox, net_policy, root_pin, run_later, run_temp, sandbox_proxy
    if pycache is not None:     # L7-5: a goal job's command; set after the child's environment, so nothing undoes it
        env["PYTHONPYCACHEPREFIX"] = pycache
    if git_config_ok:       # HR-1b: no template, so clone and init make no `.git/hooks` folder (it stays held)
        env.update(GIT_CONFIG_ENV)
    prefix: list[str] = []
    mode = "off"
    proxy_port, held = None, False
    decided: dict = {}          # #1149 review: whether its profile went online (`command_sandbox.wrapper`)
    if sandbox:
        # #1188: verify's own; #1190 (PR 2): else the work folder's own area of the commands cache
        try:
            cache = run_temp.use_cache_area(cwd, tmp) if private is None else Path(private) / "cache"
            env.update(command_sandbox.cache_environment(cache))     # SBX-5 §1c: its own cache
        except OSError as exc:      # #1190 (PR 2): a link or a file where its cache goes: refused, and it says so
            return {"ok": False, "exit_code": None, "stdout": "", "stderr": "", "cwd": str(cwd), "sandbox": "workspace",
                    "code": "cache_unusable", "error": f"not started: the commands cache isn't usable ({exc})"}
        env.update(command_sandbox.tool_environment(cache))      # E16: uv's, pipx's and clang's folders
        env.update(command_sandbox.TELEMETRY_OFF)
        # SBX-6: online, the sandbox lets TCP out only to Arslan's local proxy, and the child is told to use
        # it (below, with its token); dev servers on loopback are reached directly. No proxy means the profile is offline.
        proxy_port = None if offline else await sandbox_proxy.port()
        held = not offline and proxy_port is None and sandbox_proxy.held()
        if proxy_port is not None and UNREAD.get():     # from here on Arslan opens no other port for a command
            until_over.enter_context(net_policy.ports_closed())
        trust = proxy_port is not None and await trust_service_allowed()
        if not trust:
            # v0.1.66 (E16 routes): pip 26 checks certificates through macOS's trust service (truststore), which the
            # profile closes unless the user's setting opens it; its own bundled certifi then, as pip did before
            # truststore. Only where unset, and a command's own assignment wins.
            env.setdefault("PIP_USE_DEPRECATED", "legacy-certs")
            # v0.1.68: a pip older than 24.2 refuses that value and ends every command with exit 3; the `pip` in this
            # folder, imported first, takes the value back for one that doesn't know it.
            env.setdefault("PYTHONPATH", str(SANDBOX_PYTHON))
        # Off the event loop: a large work folder's walk takes a while (#813 review 11: about a second for 1,000 links
        # at held names). Past the link cap no profile is built and the command doesn't start.
        try:
            prefix = await command_sandbox.in_thread(
                command_sandbox.wrapper, cwd, temp=tmp, offline=offline, closed=closed, readable=readable,
                copies=copies, proxy_port=proxy_port, trust_service=trust, git_config_ok=git_config_ok,
                walk_root=walk_root, open_once=open_once, read_only=read_only,
                unread=UNREAD.get(), decided=decided, private=private, closed_again=closed_again,
                opens=() if read_only else OPENS.get(), also=() if read_only else WRITE_ALSO.get(),
                account_lookup=private is None) or []           # verify's run keeps the base list
        except run_later.TooManyLinks:
            return _not_started(cwd, "workspace", command_sandbox.links_note(cwd))
        except ValueError as exc:                       # SBX-5b: the profile refused the folder to reopen
            if open_once is None:
                if not WRITE_ALSO.get():
                    raise
                return {**_not_started(cwd, "workspace", "A folder its card named can't be opened now. Tell the user."),
                        "code": "write_also_refused", "error": f"not started: {exc}"}
            return {**_not_started(cwd, "workspace", f"The sandbox can't reopen {open_once} for this command "
                                   f"({exc}). Tell the user."), "code": "app_data_refused",
                    "error": "not started: the folder its card allowed can't be reopened read-only here"}
        except root_pin.Swapped as exc:                 # SBX-9: a root swapped while it was pinned
            return _swapped(cwd, "workspace", exc)
        mode = "workspace" if prefix else "unavailable"
        if prefix:
            env["PATH"] = f"{command_sandbox.SANDBOX_BIN}:{env['PATH']}"
        if not prefix and SANDBOX_ONLY.get():      # ASK1-b G2: a fire's command never runs unwrapped; refused, listed
            from server.orchestrator import command_gate
            return {"ok": False, "executed": False, "exit_code": None, "stdout": "", "stderr": "", "cwd": str(cwd),
                    "sandbox": mode, "error": await command_gate.fire_sandbox_refused(command)}
    elif not unwrapped:
        try:
            prefix = await command_sandbox.in_thread(
                command_sandbox.outside_wrapper, offline=offline, copies=copies,
                run_later_in=cwd if hold_run_later else None, closed=closed, no_launchctl=hold_launchctl,
                temp=tmp) or []
        except run_later.TooManyLinks:
            return _not_started(cwd, "outside", command_sandbox.links_note(cwd))
        except root_pin.Swapped as exc:
            return _swapped(cwd, "outside", exc)
        mode = "outside" if prefix else "off"
    # #813 review 11: sandbox-exec has read its profile file once the command is running; it goes when the process has
    # exited, on every path (success, failure, a time limit, a cancel, a start that failed).
    profile = command_sandbox.profile_path(prefix)
    run = pipe = None
    try:
        if proxy_port is not None:
            # NET-a: its own token in its proxy address, registered until it exits (whatever ended it), so the proxy
            # judges each site it reaches for this conversation (net_policy); bound to its process as that starts.
            run = await net_policy.start_run(command, unread=UNREAD.get(), folder=project or walk_root or cwd,
                                             sends=SENDS.get())
            from server.orchestrator import run_trace
            run_trace.note_net(run.opened)
            via = sandbox_proxy.proxy_url(proxy_port, run.token)
            env.update({name: via for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                                               "http_proxy", "https_proxy", "all_proxy")})
            env["NO_PROXY"] = env["no_proxy"] = "localhost,127.0.0.1,::1"
            # git hands a proxy's credentials to its credential helpers once they worked (macOS's git: the keychain,
            # closed here, which prints "fatal: failed to store" on every fetch): none is asked about this proxy.
            env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"credential.http://127.0.0.1:{proxy_port}.helper",
                        "GIT_CONFIG_VALUE_0": ""})
        # #1149 review: no proxy, or Arslan's ports or the Mac's proxies unknown: it runs offline after all
        fell = (bool(sandbox and prefix and not offline and (proxy_port is None or decided.get("online") is False))
                and ("held" if held else True))
        if prefix and not command_sandbox.sure():       # nobody knows yet whether the sandbox starts here
            pipe = os.pipe()
            os.set_blocking(pipe[0], False)
        result = await _execute(command, prefix=prefix, cwd=cwd, env=env, temp_key=temp_key, timeout_s=timeout_s,
                                begins=pipe and pipe[1],
                                offline=offline, closed=closed, mode=mode, hold_run_later=hold_run_later,
                                hold_launchctl=hold_launchctl, read_only=read_only,
                                git_config_ok=git_config_ok, net_run=run, end_group=private is not None, fell=fell)
        if pipe and result.get("code") != "root_swapped" and not _began(pipe[0]):
            command_sandbox.ask_now()
            return {"ok": False, "executed": False, "not_started": True, "exit_code": None, "stdout": "", "stderr": "",
                    "cwd": str(cwd), "sandbox": mode, "code": "sandbox_not_started", **NOT_STARTED}
        if mode == "workspace" and private is None and result.get("exit_code") is not None \
                and command_sandbox.CANT_READ not in (result.get("note") or ""):
            with contextlib.suppress(Exception):        # what it couldn't read, whatever it did with the refusal
                if said := await _in_pool(command_sandbox.left_out, command, cwd, closed,
                                          [cwd, *readable, *copies, open_once]):
                    result["left_out"] = said
        if fell and isinstance(result, dict):
            # the tool loop tells the model so (`command_gate`), for a command it reads as for one it can't (audit
            # P2-3: a read one was told nothing)
            result["fell_offline"] = fell
        if run is not None and isinstance(result, dict):
            # beta.4 (item 7): the sites its proxy let it reach; none means its output came from this Mac alone
            result["net_reached"] = sorted(run.reached)
            if not trust and (site := command_sandbox.maybe_certificate(
                    result, run.reached - {host for host, _case in run.closed})):
                result["note"] = f"{result.get('note') or ''} {command_sandbox.MAYBE_CERTIFICATE_NOTE.format(site=site)}".strip()
        return result
    finally:
        if pipe:
            os.close(pipe[0])
        net_policy.end_run(run)             # its connections too: none outlives it (Codex round 1, F2)
        command_sandbox.remove_profile(profile)


#: What he and the model read when `sandbox-exec` ended before the command began (`_began`).
NOT_STARTED = {"error": "not started: macOS's sandbox didn't start, so nothing ran",
               "note": "Nothing ran and nothing was changed. Run the same command again; if it still doesn't start, tell the "
                       "user that macOS's sandbox isn't starting on this Mac."}


def _began(fd: int) -> bool:
    """The shell inside the sandbox wrote its byte before anything of the command ran (`_execute`'s `begins`): what a
    command prints or its exit code can't stand in for that."""
    try:
        return bool(os.read(fd, 1))
    except BlockingIOError:         # still open in something: it began
        return True


def _not_started(cwd: Path, mode: str, note: str) -> dict:
    """#813 review 11: a command the sandbox didn't start (past the link cap), with the note that says why."""
    return {"ok": False, "exit_code": None, "stdout": "", "stderr": "", "cwd": str(cwd), "sandbox": mode,
            "code": "too_many_links", "error": "not started: too many links at protected names", "note": note}


def _swapped(cwd: Path, mode: str, exc) -> dict:
    """SBX-9: a command not started because a root it writes was swapped while the sandbox was starting."""
    from server.services import root_pin
    return {**_not_started(cwd, mode, root_pin.note(exc)), "code": "root_swapped",
            "error": "not started: a folder it may write was replaced while the sandbox was starting"}


async def _execute(command: str, *, prefix: list[str], cwd: Path, env: dict, temp_key: int, timeout_s: int,
                   offline: bool, closed: list[Path], mode: str, hold_run_later: bool,
                   git_config_ok: bool = False, net_run=None, hold_launchctl: bool = False,
                   read_only: bool = False, end_group: bool = False, fell: bool | str = False,
                   begins: int | None = None) -> dict:
    from server.services import command_sandbox, net_policy, root_pin, run_temp
    if offline and not prefix:
        return {"ok": False, "exit_code": None, "stdout": "", "stderr": "", "cwd": str(cwd),
                "error": "commands run without network now, and this run cannot isolate the network — "
                         "save the deliverable with write_file instead"}
    profile = command_sandbox.profile_path(prefix)
    shell = [*SHELL, "-c", command]
    if begins is not None:          # says so once it runs, closes its end, and becomes the command's shell (`_began`)
        shell = [*SHELL, "-c", f'echo >&{begins}; exec {begins}>&-; exec "$@"', "arslan", *shell]
    hold_fd = None
    try:
        command_sandbox.check_pins(profile)        # SBX-9: the roots are still the folders the profile names
        began = time.time()      # #1194: what it starts carries its marker and starts from here on (`_tell_left`)
        hold_fd = run_temp.hold(temp_key)   # #1263: inherited by all it starts; its run's folder stays while one holds it
        proc = await asyncio.create_subprocess_exec(
            *prefix, *shell, cwd=str(cwd), env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=True,      # its own process group, so a timeout can stop children too
            pass_fds=[fd for fd in (hold_fd, begins) if fd is not None])
    except root_pin.Swapped as exc:
        return _swapped(cwd, mode, exc)
    finally:
        for fd in (hold_fd, begins):
            if fd is not None:
                os.close(fd)
    # NET-a, Codex round 1 F1: its proxy token works only for this process's run (its session, and what descends from it)
    net_policy.bind(net_run, proc.pid)
    command_sandbox.release_pins(profile)
    run_temp.started(temp_key, proc.pid, command)  # §1a: the run's folder stays while this group has a process left
    from server.orchestrator import run_trace
    run_trace.note_ran("sandbox" if mode == "workspace" else
                       "allowed" if OUTSIDE_SANDBOX.get() and not SANDBOX_SWITCHED_OFF.get() else "sandbox_off")
    from server.services import execution_context, peer_process, running_now, tool_outputs
    whose = (tool_outputs.conversation.get(), execution_context.current_run_id(), command)      # v0.1.69: for `process`
    running_now.keep(*whose, [(proc.pid, peer_process.started_at(proc.pid))])
    if (spawned := ON_SPAWN.get()) is not None:     # L6: its group, for the task list and a stop
        spawned(proc.pid, mode, offline or bool(fell), fell, net_run)
    # 0.1.62 F1: output is read while the command runs (it used to be read in one go at the
    # end), so a time limit keeps what was already printed instead of losing it with the read.
    out_buf, err_buf = _Capped(), _Capped()
    log = OUTPUT_LOG.get()
    tasks = [asyncio.ensure_future(_exited(proc)), asyncio.ensure_future(_pump(proc.stdout, out_buf, log)),
             asyncio.ensure_future(_pump(proc.stderr, err_buf, log))]
    timed_out = held = False
    pending: set = set()
    # What a permission or a reason holds for this command alone ends with it, however it ends and wherever it ran by
    # then (v0.1.69: it may have been handed back), so its whole group does.
    app_data = OPEN_ONCE.get() is not None or bool(OPENS.get() or WRITE_ALSO.get())
    ends_group = git_config_ok or end_group or UNREAD.get() or HOST_CHECK.get() or app_data
    try:
        # #1252: the shell's own exit ends the wait (`timeout_s` None: no limit, a background task's), then its output
        # gets PIPE_GRACE_S to arrive; a pipe still open after that is held by something the command left running
        done, _ = await asyncio.wait(tasks[:1], timeout=timeout_s)
        if done:
            _, pending = await asyncio.wait(tasks[1:], timeout=PIPE_GRACE_S)
            if pending and not _group_alive(proc.pid):
                # L6 review: no process of its group is left, so a slow loop, not a leftover, kept the output back
                _, pending = await asyncio.wait(pending, timeout=DRAIN_AFTER_KILL_S)
            if pending and _group_alive(proc.pid):
                with contextlib.suppress(Exception):        # not kept: those show their name only
                    await _in_pool(running_now.keep_group, *whose, proc.pid)
            if pending and log is not None and getattr(log, "path", None) is not None and not ends_group:
                # L6 review: a background task's command ends when its output does (a server it started with `&`
                # keeps it running, listed and stoppable), within the task's own limit. Only while a process of its
                # group is left: one that moved to a session of its own isn't Arslan's to stop, and once the group is
                # empty its number may be given out again (round 2), so the output is let go as a foreground call's.
                end_at = None if timeout_s is None else began + timeout_s
                while pending and _group_alive(proc.pid) and (end_at is None or time.time() < end_at):
                    step = GROUP_CHECK_S if end_at is None else min(GROUP_CHECK_S, max(0.0, end_at - time.time()))
                    _, pending = await asyncio.wait(pending, timeout=step)
                if pending and end_at is not None and time.time() >= end_at and _group_alive(proc.pid):
                    done = set()
    except asyncio.CancelledError:
        # The job or turn was stopped (from the phone or the window): the command stops with it,
        # children included, instead of running on where nobody sees it.
        _kill_group(proc)
        await asyncio.shield(_reap_then_cancel(tasks))
        if ends_group:
            await asyncio.shield(_end_group(proc))       # HR-1b: nothing runs on under the lift; #1188
        if (told := LEFT_BY_STOP.get()) is not None and (left := told()) is not None:
            await asyncio.shield(_tell_left(left, proc.pid, env.get("ARSLAN_COMMAND_ID"), began, command))
        raise
    if not done:
        timed_out = True
        _kill_group(proc)
        _, pending = await asyncio.wait(tasks, timeout=DRAIN_AFTER_KILL_S)
        await _cancel(pending)
        pending = set()
    if pending and not ends_group:
        held = True                 # #1252: told below; stopped at the call's limit (#1208 names what was left)
        _keep_draining(pending, out_buf, err_buf)
        limit = HELD_LIMIT_S.get() or timeout_s
        _hold(proc, pending, None if limit is None else began + limit - time.time())
        pending = set()
    left_running = await _end_group(proc) if git_config_ok else False      # HR-1b: the lift ends with the command
    unread_left = False
    if UNREAD.get() and not git_config_ok:
        # #1149 review: a command Arslan can't read leaves nothing running in its group, where it could later find a
        # port Arslan opened after it started. One that moves to a group or session of its own (`set -m`, setpgid,
        # setsid) escapes this.
        unread_left = await _end_group(proc)
    if HOST_CHECK.get() and not (git_config_ok or UNREAD.get() or end_group):
        # L6 review: a goal's check leaves nothing running in its group, which could change what is verified next
        # (before #1252's fix the call waited, and its time limit ended it, before the host verified)
        await _end_group(proc)
    app_data_left = await _end_group(proc) if app_data and not (git_config_ok or UNREAD.get() or end_group) else False
    # #1188: a verify run leaves nothing running in its group, which could keep writing its area while it is removed.
    # One that moves to a group or session of its own escapes this; it keeps the run's profile (its area, offline).
    private_left = await _end_group(proc) if end_group and not git_config_ok else False
    if pending:     # the group was ended above, so its pipes close; one held from outside the group is let go
        _, pending = await asyncio.wait(pending, timeout=DRAIN_AFTER_KILL_S)
        await _cancel(pending)
    full_out = out_buf.data().decode("utf-8", errors="replace")
    full_err = err_buf.data().decode("utf-8", errors="replace")
    stdout, cut_out = clip(fold_repeats(full_out))
    stderr, cut_err = clip(fold_repeats(full_err))
    # `offline`: a network error here is the wrap-up rule, not the site. v0.1.69: where it ran and whether it was
    # offline come before the output, so the model reads both on every result, one too long to show whole included.
    result = {"ok": proc.returncode == 0 and not timed_out, "exit_code": proc.returncode, "sandbox": mode,
              **({"offline": True} if offline or fell else {}), "stdout": stdout, "stderr": stderr, "cwd": str(cwd)}
    if cut_out or cut_err:
        # 0.1.49 S9: the middle is not gone, it is on disk.
        from server.services import tool_outputs
        try:
            saved = tool_outputs.save(f"$ {command}\n--- stdout ---\n{full_out}\n--- stderr ---\n{full_err}",
                                      label="command")
            result["full_output_path"] = str(saved)
        except OSError:
            pass
    if out_buf.dropped or err_buf.dropped:
        result["dropped_bytes"] = out_buf.dropped + err_buf.dropped
    if timed_out:
        result["error"] = f"stopped after {timeout_s} s"     # M2 counts this exact text: keep it
        result["code"] = "time_limit"
    elif proc.returncode != 0:
        result["error"] = f"exit code {proc.returncode}"
    if cut_out or cut_err:
        result["truncated"] = True
    offered = await _folder_to_name(result, cwd=cwd, closed=closed, read_only=read_only)
    result = explain(result, cwd=cwd, closed=closed, offered=offered, mode=mode, timed_out=timed_out, command=command,
                     hold=hold_run_later, git_config=git_config_ok, no_launchctl=hold_launchctl or hold_run_later,
                     net_refused=tuple(net_run.refused) if net_run is not None else (),
                     net_pasted=frozenset(net_run.pasted) if net_run is not None else frozenset(), read_only=read_only,
                     temp=env.get("TMPDIR"), net_closed=tuple(net_run.closed) if net_run is not None else (),
                     net_denied=tuple(net_run.denied) if net_run is not None else ())
    if private_left and not timed_out:
        result["ended_left_running"] = True
    if unread_left and not timed_out:       # #1149 round 2: told what was ended
        result["note"] = f"{result.get('note') or ''} {UNREAD_LEFT_NOTE}".strip()
    if app_data_left and not timed_out:
        result["note"] = f"{result.get('note') or ''} {APP_DATA_LEFT_NOTE}".strip()
    if left_running and not timed_out:
        result["note"] = f"{result.get('note') or ''} {GIT_CONFIG_LEFT_NOTE}".strip()
        result["git_config_note"] = GIT_CONFIG_LEFT_NOTE          # on the step too, as on main
    if held:
        result["output_held"] = True
        result["note"] = f"{result.get('note') or ''} {HELD_OUTPUT_NOTE}".strip()
    await _tell_left(result, proc.pid, env.get("ARSLAN_COMMAND_ID"), began, command)
    return result


#: HR-1b (#1266 row 12 review): under the git_config lift nothing the command started runs on after it, with the lift.
GIT_CONFIG_LEFT_NOTE = ("Arslan stopped what this command left running: under the git_config permission nothing may run on "
                        "after the command.")


#: #1194 audit: the check's own threads, so a slow `ps` never holds the shared default executor.
_LEFT_POOL = None


async def _in_pool(fn, *args, bound: float = 2.0):
    global _LEFT_POOL
    if _LEFT_POOL is None:
        from concurrent.futures import ThreadPoolExecutor
        _LEFT_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="left-running")
    from arslan.aio import within
    return await within(asyncio.get_running_loop().run_in_executor(_LEFT_POOL, fn, *args), bound)


#: #1208 review round 2: a flag that names a secret and its value (`--token=v`, `--token v`, `--password v`,
#: `--api-key v`), a short `-p` with its value glued on (`mysql -psecret`), and HTTP Basic credentials.
_SECRET_FLAG = re.compile(r"(?i)(?<!\S)(--?[\w.-]*(?:token|password|passwd|secret|auth|api[_-]?key|apikey|key)[\w.-]*)"
                          r"(=|\s+)(?!-)\S+")
_SHORT_P = re.compile(r"(?<!\S)-p(?=[^\s=])\S+")
_BASIC = re.compile(r"(?i)\b(Basic|Bearer|Token)\s+[A-Za-z0-9+/=._~-]{4,}")
_OVERLAP = re.compile(r"(\[secret removed\])(?:[^\s]*\s*removed\])+")


def _cleaned(command: str, limit: int) -> str:
    """#1194 audit: a leftover's command line as the step shows it (the model gets pids only): a secret or a url's
    sign-in taken off, then cut. The flags and forms `_SECRET_FLAG`, `_SHORT_P` and `_BASIC` name first (#1208 review
    round 2), then content_policy's screen and card_purpose's `shown_words` (a url's sign-in, as the cards do); where
    two screens overlap one "[secret removed]" stands."""
    from arslan.companion.content_policy import REMOVED, without_credentials
    from server.services import card_purpose
    import unicodedata
    text = _SECRET_FLAG.sub(lambda m: f"{m.group(1)}{m.group(2)}{REMOVED}", command)
    text = _BASIC.sub(lambda m: f"{m.group(1)} {REMOVED}", _SHORT_P.sub(f"-p{REMOVED}", text))
    clean = _OVERLAP.sub(r"\1", card_purpose.shown_words(without_credentials(text)))
    # #1208 review (N4): no control or format character (a new line, a direction mark) the process chose reaches the step
    return "".join(" " if unicodedata.category(c) in ("Cc", "Cf") else c for c in clean)[:limit]


def brief(command: str) -> str:
    """A command's first 120 characters on one line, as the task list and `running_now` show it. Cleaned before it is
    cut, and up to a whole word: a key that the cut goes through isn't one the screens know."""
    one = " ".join(command.split())
    clean = _cleaned(one if len(one) <= 400 else one[:400].rsplit(" ", 1)[0], 400)
    return clean if len(one) <= 400 and len(clean) <= 120 else clean[:117] + "…"


async def _tell_left(result: dict, group: int, marker: str | None, began: float, command: str) -> None:
    """#1194: what this command left running, on its result (the step shows it, `run_process`; the model gets
    LEFT_NOTE). Detect only: nothing is signalled. A check that fails or takes too long never fails or delays the
    command beyond its bound: the result says it couldn't check (`left_check`), never that nothing was left. Not told:
    on a stop while its call waited, the command's group is ended and the stop is raised, with no result to carry it,
    so a process that left the group then isn't reported. A time limit returns its result, and a stop in the
    background is told in its end note (`LEFT_BY_STOP`), so there it is."""
    from server.services import leftover_processes
    try:
        left = await _in_pool(leftover_processes.left_by, group, marker, began)
    except Exception:  # noqa: BLE001 — Unreadable, a libproc or ps failure, the bound: said, never raised
        result["left_check"] = "unreadable"
        result["note"] = f"{result.get('note') or ''} {LEFT_UNCHECKED_NOTE}".strip()
        return
    if not left:
        return
    from server.services import execution_context, running_now, tool_outputs
    for words in (command, None):       # its group is what it started; one found by its marker alone only descends from it
        running_now.keep(tool_outputs.conversation.get(), execution_context.current_run_id(), words,
                         [(p.pid, p.started) for p in left if (p.pgid == group) is (words is not None)])
    shown = left[:5]
    result["left_running"] = [{"pid": p.pid, "command": _cleaned(p.command, 200)} for p in shown]
    if len(left) > len(shown):
        result["left_running_more"] = len(left) - len(shown)
    # #1208 review (N4): the model's note names pids only; the commands, which the process itself chose, stay in the
    # step's data (`left_running`), cleaned
    which = ", ".join(f"pid {p.pid}" for p in shown) + (", …" if len(left) > len(shown) else "")
    what = "a process" if len(left) == 1 else f"{len(left)} processes"
    result["note"] = f"{result.get('note') or ''} {LEFT_NOTE.format(what=what, which=which)}".strip()


def _launchctl_refused(command: str, result: dict) -> bool:
    """v0.1.66: the kernel refused launchctl in this run. The reader's launchctl words (a read verb, which the gate lets
    through), or the EPERM line of a spelling the reader doesn't read as launchctl (a path, a variable, an
    interpreter's subprocess), which names it."""
    from server.services import terminal_policy
    return terminal_policy.runs_launchctl(command) or _launchctl_eperm(result)


def _launchctl_eperm(result: dict, *, only: bool = False) -> bool:
    """An EPERM line that names launchctl as the program it couldn't start; `only`: and no other EPERM line."""
    lines = [line for line in str(result.get("stderr") or "").splitlines() if "operation not permitted" in line.lower()]
    named = [line for line in lines if _LAUNCHCTL_EPERM.search(line)]
    return bool(named) and (not only or len(named) == len(lines))


#: launchctl as the program an EPERM line names (`/bin/sh: /bin/launchctl: …`, Python's `…: 'launchctl'`), not a
#: folder or file whose name merely contains the word.
_LAUNCHCTL_EPERM = re.compile(r"""(?:^|[\s/'"])launchctl(?=[:'"]|$)""", re.IGNORECASE)


#: B5: a failed run's output that reads as a network call with no network (as project_verify's `_NETWORK`). A reading of
#: the output, so only whether the plan-mode note is added, never a verdict.
_OFFLINE_FAILED = re.compile(r"ENOTFOUND|EAI_AGAIN|ECONNREFUSED|getaddrinfo|Could not resolve host|nodename nor servname|"
                             r"Name or service not known|Temporary failure in name resolution|Network is unreachable|"
                             r"No route to host|urlopen error|NewConnectionError|connect EPERM|no such host", re.I)


def _went_offline(result: dict) -> bool:
    return not result.get("ok") and bool(_OFFLINE_FAILED.search(
        f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"))


#: v0.1.69: how tools print that a macOS service or another app couldn't be reached, as measured on the outside floor
#: with the network off (URLSession, simctl, diskutil, hdiutil, osascript, caffeinate, mount_*).
_SERVICE_FAILED = re.compile(
    r"NSURLErrorDomain|CoreSimulatorService|DiskArbitration|Connection (?:refused|invalid)|"
    r"(?:failed|unable|couldn.t|could not) (?:to )?connect\b|connect to host|"
    r"^hdiutil: \w+ failed|Can.t get application|Failed to create \w+ assertion|"
    r"^mount_\w+: |Unable to find application|\bLSOpen\w+|\bkLS\w+Err\b", re.I | re.M)
_SOCKET_CALL = re.compile(r"\b(?:socket|connect|bind)\b", re.I)
#: v0.1.69: how it ran, for a background command's end note. A result carries the same as `sandbox` and `offline`.
RAN_OFFLINE_OUTSIDE = "This command ran outside the sandbox with the network off"
RAN_OFFLINE_INSIDE = "This command ran in the sandbox with the network off"
#: v0.1.69: what the model reads then. It says how the command ran, which is known, and never that this is why it
#: failed. The second form where the user can be asked for the network (`ASK_NETWORK`). The output's patterns decide
#: only whether this note is added: that it ran this way is on every result, whatever it printed.
NETWORK_OFF_NOTE = f"{RAN_OFFLINE_OUTSIDE}, so it could reach neither the network nor other apps' services."
NETWORK_OFF_ASK_NOTE = (NETWORK_OFF_NOTE[:-1] + "; if it needs them, run it again with network: true and a why, "
                        "which shows the user a card.")


def ran_offline(result: dict) -> str | None:
    """The sentence for a result that says `offline`, or None. Offline is always one of the two profiles (`_execute`)."""
    return (RAN_OFFLINE_OUTSIDE if result["sandbox"] == "outside" else RAN_OFFLINE_INSIDE) if result.get("offline") else None


def _silent_tool_eperm(result: dict) -> bool:
    """v0.1.69: an EPERM line that names a tool the profile doesn't start (`command_sandbox.SILENT_TOOLS`)."""
    from server.services import command_sandbox
    names = "|".join(re.escape(Path(tool).name) for tool in command_sandbox.SILENT_TOOLS)
    return any(re.search(rf"""(?:^|[\s/'"])(?:{names})(?=[:'"]|$)""", line)
               for line in str(result.get("stderr") or "").splitlines() if "operation not permitted" in line.lower())


def _network_off_note() -> str:
    return NETWORK_OFF_ASK_NOTE if ASK_NETWORK.get() else NETWORK_OFF_NOTE


def _network_off_showed(result: dict) -> bool:
    """v0.1.69: a command outside the sandbox failed with the network off, and its output reads as a network call, a
    macOS service, launchctl or one of `SILENT_TOOLS` refused. An `Operation not permitted` alone (a file, a nested
    sandbox) doesn't."""
    if result.get("sandbox") != "outside" or not result.get("offline") or result.get("ok"):
        return False
    from server.services import command_sandbox
    text = f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"
    return (_went_offline(result) or bool(_SERVICE_FAILED.search(text)) or _launchctl_eperm(result)
            or _silent_tool_eperm(result)
            or command_sandbox.refused_outside(result) and bool(_SOCKET_CALL.search(text)))


def succeeded(result: dict) -> bool:
    """Whether the whole call ended with success, by its recorded exit status alone."""
    return result.get("exit_code") == 0 and result.get("code") != "time_limit"


#: How long a stopped command's note looks for the folder to name.
NAMING_S = 1.0


async def _folder_to_name(result: dict, *, cwd: Path, closed: list[Path], read_only: bool) -> Path | None:
    """`write_also.offer` for a stopped command's note, off the event loop and for `NAMING_S` at most: what it reads is
    the command's own output, and every other conversation waits on that loop. A sub-session's command and plan mode's
    open no folder."""
    from arslan import aio
    from server.services import command_sandbox, settings_service, write_also
    if read_only or settings_service.run_sub_folder() != () or not command_sandbox.stopped_by_sandbox(result):
        return None
    output = f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"
    try:
        return await aio.within(asyncio.to_thread(
            write_also.offer, output, cwd, opened=[f.path for f in WRITE_ALSO.get()], closed=closed,
            until=time.monotonic() + NAMING_S), NAMING_S)
    except TimeoutError:
        return None


def explain(result: dict, *, cwd: Path, closed: list[Path], mode: str, timed_out: bool, command: str,
            hold: bool = False, git_config: bool = False, net_refused: tuple[str, ...] = (),
            net_pasted: frozenset[str] = frozenset(), no_launchctl: bool = False, read_only: bool = False,
            temp: str | None = None, net_closed: tuple[tuple[str, str], ...] = (), net_denied: tuple[tuple[str, str], ...] = (),
            offered: Path | None = None) -> dict:
    """What the model reads beside a finished command's output: why the sandbox stopped it, if it did. Records the
    SBX-7 denial code through run_trace, never on the result, once per run. `hold`: the outside floor held the files
    that make something run later (HR-1). `git_config`: it ran under the git_config grant (HR-1b), so a refusal on the
    repository's config doesn't offer the grant again. `net_refused` (NET-a): the sites the proxy refused this run,
    named in its note (no `outside_sandbox` hint: leaving the sandbox is no way to reach them) and kept on the result
    for the tool loop's card (`net_refused`, which it takes off), or as the record of a run that succeeded (no card); `net_pasted`: those
    that stand in a text the user pasted (`Run.pasted`). `no_launchctl` (v0.1.66): the outside floor never
    started launchctl, because no click on its own card let this run out; an EPERM line that names it says so.
    `read_only` (B5): a plan-mode command. When its output shows the sandbox refused something, or a network call
    with no network, the note adds that plan mode may be why. Any other failure (`grep` with no match) gets no such
    note, and every other note stays. `net_closed` (#1104 audit follow-up): the allowed sites whose connections the
    proxy closed for what an unread command sent, by case; named after the refused ones, with no card. `net_denied`
    (v0.1.66-beta.4): the destinations the proxy refused outright (a local or non-public one, plain http behind fake-IP
    DNS), by case; named first, with no card, whether or not the command printed the refusal. `offered`: the folder the note
    names for `write_also` (`_folder_to_name`)."""
    from server.services import command_sandbox, net_policy, settings_service
    net = " ".join(filter(None, (net_policy.refusal_note(net_refused, unread=UNREAD.get(), pasted=net_pasted,
                                                           succeeded=succeeded(result)) if net_refused else "",
                                 net_policy.closed_note(net_closed, unread=UNREAD.get()))))
    denied = net_policy.denied_note(net_denied)
    # HR-1 (#813 reviews 4 and 5): git's refusal lines name a held file (in the sandbox, or under a floor that holds
    # them). A step that failed outright on the repository's own config or hooks (clone, init, remote add, a config
    # write) gets the stop note or the floor's instead: the git note is for a tree that may be partly updated, or a
    # step that exited 0 with its upstream or setting unsaved.
    held = command_sandbox.git_refused_paths(result, command=command, cwd=cwd, hold=hold)
    git = bool(held) and not command_sandbox.git_setup_failed(result, held)
    if git and not read_only:       # HR-2b: this conversation's next `git add`/`commit` asks first (B5: none changed)
        from server.services import tool_outputs
        command_sandbox.GIT_REFUSED_IN.add(tool_outputs.conversation.get() or "")
    # HR-1b: refused on the repository's config only, in the sandbox, without the grant: the note offers it.
    # v0.1.69: to any command with something in it the card could be for (`git_config_lift.program`).
    offer = result.get("sandbox") == "workspace" and not git_config and not read_only
    if offer:
        from server.services import git_config_lift
        offer = command_sandbox.git_config_only(held or command_sandbox.git_refused_paths(
            result, command=command, cwd=cwd, any_program=True), cwd) and git_config_lift.program(command, cwd) != ""
    # v0.1.69 (W7 6.3): leaving wouldn't help: what the gate would refuse to ask for (`_outside_card`) is never offered;
    # nor one whose output says so, unless a network or a macOS service is missing too
    stuck = command_sandbox.cant_work_outside(command) or (None if _went_offline(result) or _SERVICE_FAILED.search(
        f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}") else command_sandbox.only_cant_start(result))
    if command_sandbox.stopped_by_sandbox(result) and _reads_a_saved_output(result):
        # S2a-1 piece 5: a saved tool output this conversation was not given. read_file reads it;
        # running the command outside the sandbox would open far more than one copy, so no card.
        result["note"] = ("Saved tool outputs are read with read_file (path, offset, limit), not from a "
                          "command. A command may read only the copies saved in this conversation.")
    elif command_sandbox.stopped_by_sandbox(result):
        result["sandbox_denied"] = True
        # What a failed step shows the user, with no card now (the calibration of 2026-11-07), and what the model reads.
        # A time limit keeps its own text (M2 counts it).
        if not timed_out:
            result["error"] = f"the sandbox stopped this command ({result.get('error')})"
        # SBX-7: the denial's code (`eperm`, or `proxy` for the local proxy's refusal with no EPERM beside it) goes to
        # the run step's `ref` through run_trace, never onto this result: the model and every other payload read the
        # result. A failed certificate check is neither, so it alone records no code.
        trust = command_sandbox.trust_check_failed(result)
        proxy = (not git and command_sandbox.proxy_refused(result)
                 and not command_sandbox.refused_outside(result))                                     # EPERM text
        if git or proxy or not trust:
            from server.orchestrator import run_trace
            run_trace.note_denial("proxy" if proxy else "eperm")
        output = f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"
        result["note"] = (command_sandbox.CANT_START_NOTE.format(program=stuck) if stuck
                          else command_sandbox.git_note(git_config=offer) if git else net if net and proxy
                          else command_sandbox.note(cwd, closed, trust=trust, proxy=proxy, git_config=offer,
                                                    read_only=read_only, temp=temp,
                                                    terminal=command_sandbox.pty_refused(result), opens=OPENS.get(),
                                                    refused=output, offered=None if proxy else offered))
        if _launchctl_refused(command, result):   # v0.1.66: the kernel refused launchctl here; the other notes stay
            from server.orchestrator import command_gate      # B5: plan mode can't leave the sandbox, so no way out
            result["note"] = (f"{result.get('note') or ''} {command_gate.LAUNCHCTL_RAN_NOTE} "
                              f"{'' if read_only else command_gate.LAUNCHCTL_NOTE}").strip()
        # SBX-5b: a command that reached another app's listed private data is told how to ask for it, once (not in
        # plan mode, which refuses app_data_once).
        named = None if git or read_only else command_sandbox.app_data_named(
            f"{command}\n{result.get('stderr') or ''}\n{result.get('stdout') or ''}")
        if named is not None:
            app, folder = named
            result["note"] = (f"{result['note']} {app}'s private data ({folder}) is closed to commands: it can hold "
                              "messages, passwords or contacts. Only if the user's request needs it, run the same "
                              f"command again with app_data_once: \"{folder}\" and a why; the user is asked to let it "
                              "read that folder once, read-only.").strip()
    elif result["ok"] and command_sandbox.heredoc_refused(result):
        # D3 (v0.1.66-beta.4): bash went on without the here-document's text and the line's exit code is its last
        # command's. At exit 0 the line may also only be quoted (the cloud audit of #1303), so the run stays a success
        # and only the note says what may have happened.
        result["note"] = ("bash's line on stderr says it couldn't write a here-document's temp file:"
                          + command_sandbox.HEREDOC_NOTE + " If the command did what you needed, ignore this.")
    elif result["ok"] and command_sandbox.proxy_refused(result):
        # A client that printed the proxy's refusal and exited 0 (curl without -f on plain http): still a denial,
        # but not a failed step.
        from server.orchestrator import run_trace
        run_trace.note_denial("proxy")
        result["note"] = net or command_sandbox.note(cwd, closed, proxy=True)
    elif git:
        # HR-1 (#813 review 4): git exits 0 when the kernel refused a held file it had to change (checkout and switch:
        # HEAD moved, that file left as it was) or its config (a tracking checkout, push -u, --set-upstream-to: no
        # upstream saved); and under the outside floor at any exit code. The same note as in the stop above. In the
        # sandbox, not a failed step but one denial. Under the floor no denial (#813 review 5): SBX-7 counts the
        # workspace sandbox's denials, and the floor's other refusals record none either.
        if result.get("sandbox") == "workspace":
            from server.orchestrator import run_trace
            run_trace.note_denial("eperm")
        result["note"] = command_sandbox.git_note(git_config=offer)
    elif offer:                             # v0.1.69: it doesn't name git, so whether git was refused isn't known
        result["note"] = command_sandbox.GIT_CONFIG_HINT.strip()
    elif _network_off_showed(result):       # v0.1.69: before the floor's own note, which names files
        result["note"] = _network_off_note()
    elif mode == "outside" and stuck:
        result["note"] = command_sandbox.CANT_START_NOTE.format(program=stuck)
    elif (mode == "outside" and not result["ok"] and command_sandbox.refused_outside(result)
          and not (no_launchctl and _launchctl_eperm(result, only=True))
          and not (no_launchctl and command_sandbox.floor_terminal_refused(result, only=True))):
        result["note"] = ("Even outside the sandbox a command cannot read or write Arslan's own data, keys or "
                          "Arslan Hands' folder"
                          + (", nor, without the user's click on its own card, change files that make something run "
                             "later (git hooks and config, editor tasks, agent and package settings)" if hold else "")
                          + ". Tell the user what you needed."
                          + (f" {_network_off_note()}" if result.get("offline") else ""))    # v0.1.69: or this
    elif mode == "unavailable":
        result["sandbox_note"] = "ran without the sandbox: it is not available on this system"
    if mode == "outside" and no_launchctl and command_sandbox.floor_terminal_refused(result):   # #1079 review
        result["note"] = f"{result.get('note') or ''} {command_sandbox.FLOOR_TERMINAL_NOTE}".strip()
    if mode == "outside" and not result["ok"] and no_launchctl and _launchctl_eperm(result):
        from server.orchestrator import command_gate        # v0.1.66: the floor held launchctl (no click); added
        result["note"] = f"{result.get('note') or ''} {command_gate.LAUNCHCTL_CLICK_NOTE}".strip()
    if command_sandbox.sign_in_kept(result, cwd):   # v0.1.69: also at exit 0; the stop note says the way out already
        # a sub-session never leaves the sandbox: no way out there
        stays = read_only or result.get("sandbox_denied") or settings_service.run_sub_folder() != ()
        way = "" if stays else command_sandbox.SIGN_IN_KEPT_WAY
        result["note"] = f"{result.get('note') or ''} {command_sandbox.SIGN_IN_KEPT_NOTE} {way}".strip()
    if command_sandbox.pty_refused(result):         # v0.1.66: a terminal refused; any other note stays
        result["note"] = f"{result.get('note') or ''} {command_sandbox.TERMINAL_NOTE}".strip()
    if PROCESS_USABLE.get() and command_sandbox.asked_what_runs(result, command):   # v0.1.69: any other note stays
        result["note"] = f"{result.get('note') or ''} {command_sandbox.RUNNING_NOTE}".strip()
    if read_only and not timed_out and (command_sandbox.stopped_by_sandbox(result) or _went_offline(result)):
        from server.orchestrator import command_gate        # B5: added to the other notes, which stay
        result["note"] = f"{result.get('note') or ''} {command_gate.PLAN_RAN_NOTE}".strip()
    if denied:
        # v0.1.66-beta.4: which destination the proxy refused outright, and why. Beside the proxy's stop note when the
        # output showed the refusal; otherwise (curl -s, exit 0, nothing printed) with the network note.
        if command_sandbox.proxy_refused(result) and result.get("note"):
            result["note"] = f"{result['note']} {denied}"
        else:
            net = f"{denied} {net}".strip()
    if net:
        if net_refused:
            result["net_refused"] = list(net_refused)
        if result.get("note") != net:               # its output showed no refusal a reader above knows
            result["network_note"] = net
    return result
