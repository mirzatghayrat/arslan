"""v0.1.66 loosening (3), #1102 (docs/plans/0166/own-files-not-outside.md, whose invariants I1-I5 this keeps): whether
a file a read tool read is the user's own, which the network rules don't count as outside content
(`untrusted.mark_own_files`).

A file is own when it is a regular file reached by its real path in the run's work folder, on the work folder's device,
which is APFS or HFS+ (`statfs`, read per scope), and either
- its ctime is older than the root conversation's first message (a sub-session or side chat counts from the top of its
  chain), and so is the date added (ATTR_CMN_ADDEDTIME) of every folder from the work folder itself down to it: nothing
  changed it since, and neither it nor a folder holding it, the work folder included, was moved in since (a moved
  folder's files keep their ctime; the folder gets a new date added); or
- the only thing that changed it since is this same conversation's own file tools (`note_written`): its identity and
  times are still what that write left, and it was own, or absent, right before it. The text came from the model.

Where things are is decided by identity (device and inode along the real parents), never path text, so `~/downloads`,
`/System/Volumes/Data/Users/…` or a link spell nothing new. Nothing is own in a wide work folder: the home folder, one
that is, holds or is inside Downloads, Desktop or Documents, or one inside ~/Library or a Trash; and no file inside
~/Library or a Trash is. Anything unreadable on the way means not own.

On APFS and HFS+ ctime can't be set back; on FAT or exFAT it is the mtime, which `touch`, `curl -R` or `unzip` set.
Measured on macOS: the checkpoint's clone at a run's first write doesn't move the source files' ctime; nor do reading,
a Spotlight read or a Quick Look thumbnail; renaming a folder in place keeps its date added. The record of the file
tools' writes is in memory: after a restart such a file is newer than the start, so outside.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import stat
import struct
from dataclasses import dataclass
from datetime import timezone
from pathlib import Path

#: Root conversation -> its first message's time, in ns (an earlier start is the stricter one, so it is kept).
_START: dict[str, int] = {}
#: Conversation -> {(device, inode): (device, inode, ctime_ns, mtime_ns, size)} as its own file tools left them.
_WRITTEN: dict[str, dict[tuple[int, int], tuple[int, ...]]] = {}
_WRITTEN_MAX = 2000          # files per conversation; the oldest record goes first (a forgotten one reads as outside)
_CONVERSATIONS_MAX = 200
#: The file systems whose ctime nothing can set back.
_CTIME_KEPT = frozenset({"apfs", "hfs"})
_WIDE = ("Downloads", "Desktop", "Documents")
_TRASHES = frozenset({".trash", ".trashes"})


@dataclass(frozen=True)
class Scope:
    conversation: str        # the conversation reading or writing (its file tools' record)
    root: str                # the top of its chain (its start)
    start_ns: int            # the root's first message
    folder: Path             # the run's work folder, resolved
    folder_id: tuple[int, int]               # its device and inode
    private: frozenset[tuple[int, int]]      # ~/Library and ~/.Trash, by identity


def _id(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _ids_up(path: Path) -> set[tuple[int, int]]:
    """The identities of `path` and every folder above it."""
    return {i for p in (path, *path.parents) if (i := _id(p)) is not None}


async def scope() -> Scope | None:
    """This run's conversation and work folder; None (nothing is own) when either can't be read, its file system can
    keep no ctime (I3), or it is wide (I5), all by identity (I1)."""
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
            start = int(first.replace(tzinfo=timezone.utc).timestamp() * 1e9)     # stored as naive UTC
            _keep(_START, root, start)
    if folder is None:
        return None
    try:
        folder, home = Path(folder).resolve(strict=True), Path.home().resolve()
    except (OSError, RuntimeError):
        return None
    folder_id = _id(folder)
    if folder_id is None or _id(home) is None or _fs_type(folder) not in _CTIME_KEPT:
        return None
    up = _ids_up(folder)                                       # the work folder and every folder above it
    wide = {i for name in _WIDE if (i := _id(home / name)) is not None}
    private = frozenset(i for name in ("Library", ".Trash") if (i := _id(home / name)) is not None)
    holds = folder_id in _ids_up(home) or any(folder_id in _ids_up(home / name) for name in _WIDE
                                              if _id(home / name) is not None)        # the home folder or above it
    if up & (wide | private) or holds \
            or any(part.casefold() in _TRASHES for part in folder.parts):
        return None
    return Scope(conversation, root, start, folder, folder_id, private)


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
    if not stat.S_ISREG(st.st_mode) or st.st_dev != where.folder_id[0]:
        return False
    chain = []                                # the folders from the file's up to the work folder, by identity (I1)
    for folder in Path(path).parents:
        try:
            fst = os.lstat(folder)
        except OSError:
            return False
        fid = (fst.st_dev, fst.st_ino)
        if fst.st_dev != where.folder_id[0] or fid in where.private or folder.name.casefold() in _TRASHES:
            return False                      # another volume mounted inside (I2), ~/Library or a Trash (I5)
        chain.append(folder)
        if fid == where.folder_id:
            break
    else:
        return False                          # not inside the work folder
    if _WRITTEN.get(where.conversation, {}).get((st.st_dev, st.st_ino)) == _identity(st):
        return True
    if st.st_ctime_ns >= where.start_ns:
        return False
    return all((added := _added_ns(folder)) is not None and added < where.start_ns for folder in chain)    # I2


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
    written = _WRITTEN.setdefault(where.conversation, {})
    key = (after.st_dev, after.st_ino)
    written.pop(key, None)
    if not (was_own and same and stat.S_ISREG(after.st_mode) and _identity(before) == _identity(after)):
        return
    written[key] = _identity(after)
    while len(written) > _WRITTEN_MAX:
        written.pop(next(iter(written)))
    if len(_WRITTEN) > _CONVERSATIONS_MAX:
        _WRITTEN.pop(next(iter(_WRITTEN)))


# ── macOS: when a folder was added to its parent, and what file system a folder is on ──────────────────────────────

class _AttrList(ctypes.Structure):
    _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16), ("commonattr", ctypes.c_uint32),
                ("volattr", ctypes.c_uint32), ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32),
                ("forkattr", ctypes.c_uint32)]


class _StatFs(ctypes.Structure):          # struct statfs (64-bit inodes, the default on arm64 and current x86_64)
    _fields_ = [("f_bsize", ctypes.c_uint32), ("f_iosize", ctypes.c_int32), ("f_blocks", ctypes.c_uint64),
                ("f_bfree", ctypes.c_uint64), ("f_bavail", ctypes.c_uint64), ("f_files", ctypes.c_uint64),
                ("f_ffree", ctypes.c_uint64), ("f_fsid", ctypes.c_int32 * 2), ("f_owner", ctypes.c_uint32),
                ("f_type", ctypes.c_uint32), ("f_flags", ctypes.c_uint32), ("f_fssubtype", ctypes.c_uint32),
                ("f_fstypename", ctypes.c_char * 16), ("f_mntonname", ctypes.c_char * 1024),
                ("f_mntfromname", ctypes.c_char * 1024), ("f_flags_ext", ctypes.c_uint32),
                ("f_reserved", ctypes.c_uint32 * 7)]


_ATTR_CMN_ADDEDTIME, _ATTR_CMN_RETURNED_ATTRS, _FSOPT_NOFOLLOW = 0x10000000, 0x80000000, 0x1


def _libc():
    return ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)


def _added_ns(path: Path) -> int | None:
    """When `path` was added to its folder (macOS's "Date Added"), in ns; None where it can't be read or isn't
    returned (then not own: I2)."""
    attrs = _AttrList(5, 0, _ATTR_CMN_ADDEDTIME | _ATTR_CMN_RETURNED_ATTRS, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(64)
    try:
        if _libc().getattrlist(os.fsencode(path), ctypes.byref(attrs), buf, len(buf), _FSOPT_NOFOLLOW) != 0:
            return None
    except (AttributeError, OSError):
        return None
    common = struct.unpack_from("<I", buf.raw, 4)[0]          # after the length: the attributes returned
    if not common & _ATTR_CMN_ADDEDTIME:
        return None
    sec, nsec = struct.unpack_from("<qq", buf.raw, 4 + 20)
    return sec * 1_000_000_000 + nsec


def _fs_type(folder: Path) -> str | None:
    """The file system `folder` is on ("apfs", "hfs", "msdos", "exfat"…), read now (I3: device numbers are reused
    after a detach, so it is never cached); None if unknown."""
    fs = _StatFs()
    try:
        return fs.f_fstypename.decode() if _libc().statfs(os.fsencode(folder), ctypes.byref(fs)) == 0 else None
    except (AttributeError, OSError, UnicodeDecodeError):
        return None


def _keep(table: dict, key: str, value) -> None:
    table[key] = value
    if len(table) > _CONVERSATIONS_MAX:
        table.pop(next(iter(table)))


def _reset_for_tests() -> None:
    _START.clear()
    _WRITTEN.clear()
