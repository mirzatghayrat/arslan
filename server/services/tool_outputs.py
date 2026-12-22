"""Full copies of long tool outputs (0.1.49 P1.5, design section 7 S9).

A long result used to be cut to fit the context — the middle of a command's
output, or the end of a JSON result — with nothing telling the model where the
rest went. Now the full text is saved here and the model gets the head, the
tail and the path, which read_file can page through (offset/limit).

Location: the app data directory (not the user's ~/Arslan folder), mode 0600,
pruned after RETENTION_DAYS. Local only; nothing is uploaded.

v0.1.68: a copy's name says which run it belongs to (`.run123`, from `execution_context`, never from a text), so erasing
that run's details finds its copies and no other's (`run_redact`). A copy from before that has no run in its name: it goes
with "erase all" and after RETENTION_DAYS.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
import uuid
from contextvars import ContextVar
from pathlib import Path

logger = logging.getLogger(__name__)

RETENTION_DAYS = 7
HEAD_CHARS = 6000
TAIL_CHARS = 1500

# S2a-1 piece 5: the copies each conversation was given, so a command may read those files (one by
# one, never the folder: it holds every conversation's copies for 7 days). Newest last, at most
# KEEP_PER_CONVERSATION, in memory only; after a restart the copy is still readable with read_file.
KEEP_PER_CONVERSATION = 64
conversation: ContextVar[str | None] = ContextVar("tool_outputs_conversation", default=None)
_given: dict[str, list[Path]] = {}
_lock = threading.Lock()


def given(conversation_id: str | None) -> list[Path]:
    """The copies this conversation was given that are still on disk, newest last."""
    if not conversation_id:
        return []
    with _lock:
        paths = list(_given.get(conversation_id, ()))
    return [p for p in paths if p.is_file()]


def _remember(path: Path) -> None:
    cid = conversation.get()
    if not cid:
        return
    with _lock:
        paths = _given.setdefault(cid, [])
        paths.append(path.resolve())
        del paths[:-KEEP_PER_CONVERSATION]


def outputs_dir(*, create: bool = False) -> Path:
    from server import config
    path = (config.data_dir() / "tool_outputs").resolve()
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


#: A copy's whole name, as `new_path` makes it. The run stands after a dot, which no label can hold.
_COPY = re.compile(r"[0-9]{8}-[0-9]{6}(?:\.run([0-9]+))?-[\w-]{1,40}-[0-9a-f]{8}\.txt")
#: "This run's copies are to go": left in the folder while they can't yet (the run, or a background command of it, goes on;
#: a deletion failed), so a quit or a crash doesn't lose it.
_WAITS = re.compile(r"run([0-9]+)\.erase")


def new_path(label: str) -> Path:
    from server.services import execution_context
    run = execution_context.current_run_id()
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in label)[:40] or "output"
    return outputs_dir(create=True) / (f"{time.strftime('%Y%m%d-%H%M%S')}{'' if run is None else f'.run{run}'}"
                                       f"-{safe}-{uuid.uuid4().hex[:8]}.txt")


def _files(named: re.Pattern) -> list[tuple[Path, int | None]]:
    """The regular files directly in the folder whose whole name is `named`, no link among them, each with its run."""
    folder = outputs_dir()
    if not folder.is_dir():
        return []
    with os.scandir(folder) as entries:
        found = [(entry, named.fullmatch(entry.name)) for entry in entries]
        return [(folder / entry.name, match[1] and int(match[1])) for entry, match in found
                if match and entry.is_file(follow_symlinks=False)]


def copies() -> list[tuple[Path, int | None]]:
    return _files(_COPY)


def waiting() -> set[int]:
    return {run for _, run in _files(_WAITS)}


def wait(runs: set[int]) -> None:
    for run in runs:
        (outputs_dir(create=True) / f"run{run}.erase").touch(mode=0o600)


def erase(runs: set[int], *, keep: set[Path], keep_runs: set[int], untied_before: float | None = None) -> set[int | None]:
    """Delete these runs' copies, but for the files in `keep`, and end the wait of each run but `keep_runs`. With
    `untied_before`, also the copies that name no run and were last written before then. Returns the runs with a copy that
    couldn't be deleted (None: one that names no run); such a run still waits."""
    left: set[int | None] = set()
    for path, run in copies():
        try:
            if path not in keep and (run in runs if run is not None else
                                     untied_before is not None and path.lstat().st_mtime < untied_before):
                path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("a saved output of run %s couldn't be erased: %s", run, type(exc).__name__)
            left.add(run)
    for run in runs - keep_runs - left:
        (outputs_dir() / f"run{run}.erase").unlink(missing_ok=True)
    return left


def prune(keep: set[Path]) -> None:
    """What is older than RETENTION_DAYS goes, but for `keep` (a background command's log can be quiet for longer)."""
    if outputs_dir().is_dir():
        _prune(outputs_dir(), keep)


def _prune(folder: Path, keep: set[Path]) -> None:
    cutoff = time.time() - RETENTION_DAYS * 86400
    for item in folder.glob("*.txt"):
        try:
            if item not in keep and item.lstat().st_mtime < cutoff:
                item.unlink()
        except OSError:
            pass


def save(text: str, *, label: str) -> Path:
    """Write the full text; returns its path. Raises OSError on failure."""
    from server.services import background_tasks
    path = new_path(label)
    prune(background_tasks.open_logs())
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    _remember(path)
    return path


def excerpt(text: str, path: Path | None, *, head: int = HEAD_CHARS, tail: int = TAIL_CHARS) -> str:
    """Head + an explicit omission marker + tail. The marker names the saved
    copy when there is one, so 'not shown' never reads as 'not there'."""
    if len(text) <= head + tail:
        return text
    omitted = len(text) - head - tail
    where = (f"full output ({len(text)} characters) saved to {path}; read it with read_file "
             f"(path, offset, limit in lines)" if path else "the full output could not be saved")
    return f"{text[:head]}\n… [{omitted} characters omitted — {where}] …\n{text[-tail:]}"
