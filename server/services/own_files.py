"""v0.1.66 loosening (3), #1102 (docs/plans/0166/own-files-not-outside.md): whether a file a read tool read is the
user's own, which the network rules don't count as outside content (`untrusted.mark_own_files`).

A file is own when it is a regular file in the run's work folder (`workspace_dir_for_run`) and either
- its ctime is older than the root conversation's first message (a sub-session or side chat counts from the top of its
  chain): nothing, a command of this conversation included, has changed it since; or
- the only thing that changed it since is this conversation's own file tools (`note_written`): its identity and times
  are still what that write left, and it was own, or absent, right before it. The text came from the model.

Anything else that changes a file moves its ctime (a command, an app, a sync, an extended attribute such as a download's
quarantine mark), so it is outside again. ctime can't be set back. Measured on macOS: the checkpoint's clone of the
work folder at a run's first write doesn't move the source files' ctime; nor do reading, a Spotlight read or a Quick
Look thumbnail.

The record of the file tools' writes is in memory: after a restart such a file is newer than the start, so outside.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from datetime import timezone
from pathlib import Path

#: Root conversation -> its first message's time, in ns (an earlier start is the stricter one, so it is kept).
_START: dict[str, int] = {}
#: Root conversation -> {(device, inode): (device, inode, ctime_ns, mtime_ns, size)} as its file tools left them.
_WRITTEN: dict[str, dict[tuple[int, int], tuple[int, ...]]] = {}
_WRITTEN_MAX = 2000          # files per conversation; the oldest record goes first (a forgotten one reads as outside)
_CONVERSATIONS_MAX = 200


@dataclass(frozen=True)
class Scope:
    root: str                # the root conversation
    start_ns: int            # its first message
    folder: Path             # the run's work folder, resolved


async def scope() -> Scope | None:
    """This run's conversation and work folder; None (nothing is own) when either can't be read."""
    from sqlalchemy import func, select

    from server.db import session as db_session
    from server.db.models import ArslanMessage
    from server.services import personal_context, settings_service, sub_sessions
    context = personal_context.current()
    conversation = context.conversation_id if context is not None else None
    if not conversation:
        return None
    async with db_session.AsyncSessionLocal() as db:
        folder = await settings_service.workspace_dir_for_run(db)
        root = await sub_sessions.root_of(db, conversation)
        start = _START.get(root)
        if start is None:
            first = (await db.execute(select(func.min(ArslanMessage.timestamp))
                                      .where(ArslanMessage.conversation_id == root))).scalar()
            if first is None:
                return None
            start = int(first.replace(tzinfo=timezone.utc).timestamp() * 1e9)
            _keep(_START, root, start)
    if folder is None:
        return None
    try:
        return Scope(root, start, Path(folder).resolve(strict=True))
    except (OSError, RuntimeError):
        return None


def _identity(st: os.stat_result) -> tuple[int, ...]:
    return (st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size)


def is_own(path: Path, where: Scope | None) -> bool:
    """`path` (as the read tool resolved it) is the user's own, by the module's rule, as it is now. A caller asks after
    reading, so a change during the read counts."""
    if where is None:
        return False
    try:
        if os.path.realpath(path) != str(path):
            return False                      # reached through a link: the file itself is judged, never the link
        st = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or where.folder not in Path(path).parents:
        return False
    return st.st_ctime_ns < where.start_ns \
        or _WRITTEN.get(where.root, {}).get((st.st_dev, st.st_ino)) == _identity(st)


def note_written(path: Path, where: Scope | None, was_own: bool, text: str) -> None:
    """write_file or edit_file just wrote `text` to `path`. Recorded as own only when the file was own (or absent)
    before, and holds exactly `text` now with the same identity before and after reading it back, so another writer
    between the write and this record is never taken for the file tools'."""
    if where is None:
        return
    try:
        before = os.lstat(path)
        with open(path, "rb") as f:
            same = f.read(len(text.encode("utf-8")) + 1) == text.encode("utf-8")
        after = os.lstat(path)
    except OSError:
        return
    written = _WRITTEN.setdefault(where.root, {})
    key = (after.st_dev, after.st_ino)
    if not (was_own and same and stat.S_ISREG(after.st_mode) and _identity(before) == _identity(after)):
        written.pop(key, None)
        return
    written.pop(key, None)
    written[key] = _identity(after)
    while len(written) > _WRITTEN_MAX:
        written.pop(next(iter(written)))
    if len(_WRITTEN) > _CONVERSATIONS_MAX:
        _WRITTEN.pop(next(iter(_WRITTEN)))


def _keep(table: dict, key: str, value) -> None:
    table[key] = value
    if len(table) > _CONVERSATIONS_MAX:
        table.pop(next(iter(table)))


def _reset_for_tests() -> None:
    _START.clear()
    _WRITTEN.clear()
