"""S3 (v0.1.63): a turn's file changes can be undone (card S3; ⓪Plan's answers in the S3 plan).

Before this, nothing kept the OLD contents: `file_tools._snapshot_write` stores what a run wrote, as a
deliverable. Now the first write_file, edit_file, run_command or move_to_trash of a run (one Run, `execution_context`)
saves the working folder first, once; the earliest copy is the one an undo goes back to.

- **Where:** `<data dir>/checkpoints/<run_id>/`: a `manifest.json` and one copy per folder. The data
  folder is closed to sandboxed commands (`command_sandbox.arslan_protected`). A command the user let
  out of the sandbox can still write here, so `finish` records each copied file's sha256 and a restore
  checks it before writing back (Q3); a change made inside the same run before `finish` is not caught.
- **How:** a walk that never follows links, cloning each regular file with `fclonefileat(2)` on APFS (almost
  no space: the copy shares blocks until the original changes), else copying it (≤ 50 MB). Folders that
  can be rebuilt are left out and listed: by name (EXCLUDED), and any folder holding a `pyvenv.cfg`, a
  Python environment whatever its name (M3 #8). One rule everywhere (count, copy, finish, per-file saves,
  restore): such a folder is left out when it held the marker at the save (recorded as `marked`, so a run
  that deletes the marker does not turn its files into "made by the run"), or holds it now and the copy does
  not hold it (an environment the run made; a folder that was saved stays undoable even if the run makes it
  an environment, ⓪Plan's review). One the run made is recorded too, at its first write_file or at `finish`.
  The marker is never read through a link, `.git` is never left out, nor anything in it. So are Arslan's own
  paths, and files that may hold secrets by their name (`workspace_paths.NEVER_COPIED_FOR_UNDO`: never copied
  into checkpoints, so never undone, ⓪Plan's review). FIFOs,
  sockets, devices and symlinks are never opened or copied, only listed (a FIFO froze the backend once).
  Every folder kept is recreated, empty ones too: a folder missing from the copy is one the run made.
- **A file write_file or edit_file writes under a left-out folder** is cloned on its own just before
  its first write in the run, and listed under `written` (the card: "the folders saved and the files
  this turn wrote"). Commands that change left-out folders are not saved there.
- **A save that fails never stops the change** (logged; that run has no undo), as `finish` never fails
  the run. A copy under the id of a run that did not save in this process is never taken for it.
- **Not saved, and said so:** more than MAX_FILES files or MAX_BYTES (counted first), too little free
  disk, or a folder on another volume than the data folder.
- **When the run ends** (`finish`, from host_run, whatever way it ended): for every path the run changed,
  how it left it (size, mtime, sha256; None when deleted) and the saved copy's sha256 (None when the run
  created it). "Made by the run" means absent when the folder was saved: what existed but is not in the
  copy (a copy that failed, a secret-shaped file, an unreadable folder) is listed as not saved instead,
  never trashed (⓪Plan's review, 🔴2). Paths the run did not change are not hashed: a copy keeps size and
  mtime. Also the
  folders it made or removed, and for `.git` the saved one's files but objects, by hash.
- **A command that outlives its turn** (v0.1.69, slow commands, rule 7: handed back, or `run_in_background`): `finish`
  records the folders at the turn's end as always and releases them, so a server that never ends holds up nobody's
  undo, and the run stays `_open` until its last command has ended (`commands_ended`). Then only what changed while
  one of those commands ran is brought up to date (`_amend`): certain where the command names it as its output, else
  "changed" (unticked), and never what another run says it wrote. While a run is open its undo is refused
  (`commands`); the undo sheet offers to stop them first. After a crash the record of the turn's end stands.
- **Putting back** (`restore_files`), path by path, only what is still as its run left it, or, for a saved
  file, as a command of a later run undone in the same click did (`_Later`): the saved
  copy (bytes, mode, mtime) after checking its hash, or the Trash for a new file that is still as write_file or
  edit_file left it (CERTAIN's comment); every other new file stays, and anything changed since is kept; both are
  listed. Every path read from the manifest must stay inside its folder (🔴1, 🟠3: commands
  outside the sandbox can write the manifest). What can't be read now is a failure of that path, and the rest goes on.
  A try with failures can be tried again for what failed. No folder of a path is followed through a link. `.git` goes back whole or
  not at all. Later runs on the same folder are undone first, newest first. Refused while a run is
  changing the folder, for a run that never finished, and once nothing is left to undo. Nested repositories
  (`sub/.git`) go back file by file, like any folder.
- **How much, how long:** what all checkpoints hold apart from the originals, measured when each run
  ends, stays under QUOTA_BYTES (oldest out first); older than KEEP_S goes (checked at most hourly).
  Never a run still going, nor the one that just ended. `summary` is what the API shows.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import ctypes
import difflib
import errno
import hashlib
import json
import logging
import os
import plistlib
import re
import secrets
import shutil
import stat
import sys
import threading
import time
import unicodedata
from collections.abc import Awaitable, Callable, Collection, Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

logger = logging.getLogger(__name__)

#: Folders that can be rebuilt, left out of the copy (the undo box says so). `.git` is kept.
EXCLUDED = frozenset({"node_modules", ".venv", "venv", "__pycache__", "build", "dist", ".next", "target",
                      "DerivedData", ".build"})
#: A folder holding this file is a Python environment (PEP 405), left out like EXCLUDED whatever its name. M3 #8:
#: an environment Arslan made, not named venv or .venv, held 29,164 of a working folder's 35,119 files, so the
#: whole folder was over MAX_FILES and nothing could be undone.
VENV_MARKER = "pyvenv.cfg"
MAX_FILES = 20_000
MAX_BYTES = 5 * 1024 ** 3
MIN_FREE = 5 * 1024 ** 3
#: Without clonefile (Linux CI, a non-APFS volume) a file is copied only up to this size. DELETE-BY: when
#: CI no longer runs these tests on Linux and Arslan no longer supports non-APFS volumes (card S3).
COPY_MAX = 50 * 1024 ** 2
SLOW_S = 2.0                           # a folder copy that took longer is noted (the card's cost watch)
#: What all checkpoints hold apart from the originals stays under this; the oldest go first.
QUOTA_BYTES = 10 * 1024 ** 3
KEEP_S = 7 * 24 * 3600                 # a checkpoint older than this goes ...
TIDY_EVERY_S = 3600                    # ... checked at most this often (permission_store._prune's way)
_last_tidy = {"at": 0.0}
_AT_FDCWD = -2                         # macOS's: the clone's path is taken as given
_CLONE_NAME = re.compile(r"copy-\d+")   # a folder copy's own name in the manifest; nothing else is read
_TM_EXCLUDE = b"com.apple.metadata:com_apple_backup_excludeItem"

_locks: dict[int, asyncio.Lock] = {}
#: Which runs are changing which folder, in this process: a restore waits for a folder's runs to end,
#: and runs that overlap are listed on each other's manifest.
_touching: dict[str, set[int]] = {}
#: Runs that saved in this process and have not finished. A copy on disk under the id of a run not in
#: here is an earlier run's (a database made anew gives ids out again): never taken for this run's.
_live: set[int] = set()
#: Runs that ended and are recorded, with a command of theirs still running (v0.1.69): the record is amended once
#: more.
_open: set[int] = set()
#: The versions each live run's file tools left, by `_identity`: (content's sha256, whether nothing of anybody else's is
#: in it). A saved file as it was saved is one too, with no sha256: a tool's version made from it is all the turn's.
_versions: dict[int, dict[tuple, tuple[str | None, bool | None]]] = {}
#: The runs each live run met in one of its folders since its record was last saved.
_met: dict[int, set[int]] = {}

#: v0.1.66-beta.4 (the user's decision D1 of 2026-12-12, reversing the 2026-12-02 rule that undid everything): "Undo
#: this turn" puts back by default only what the turn certainly wrote, as Claude Code rewinds only its own file edits.
#: Each path says how sure it is that the turn wrote it (`by`), and that decides the default:
#: - CERTAIN, "certainly written by this turn", ticked and undone by default: only `wrote` (write_file/edit_file
#:   claimed it) and, for a saved file, `named` (a command's output by the reads table, `_read_command`, that changed
#:   during that command's own run: a deletion by its nearest folder's last change; or what the delete tool moved);
#: - `changed`, "changed while this turn ran (not undone)": everything else (a launchd job's files, a clone, the user's
#:   own edits). Listed, unticked, left as it is unless the user ticks it. Worded as when it changed, never as who.
#: A new file is certain only when it is still exactly a version that write_file or edit_file left, made where nothing
#: was or from the tool's own earlier version (`left`). Every other one, all that a command made included, is in a group
#: of its own, "new": listed, and no caller can tick it, since who made it and what else has its content can't be told
#: from the record, so it may be the only copy of something. It is moved in one case only: an earlier turn's saved file
#: goes back to the same path (`_Later`). One that is a file that wasn't saved, under another name, is `held` instead
#: (`_origin`), listed with its old name.
#: The user can untick a certain path or tick a changed one (`restore_files`' keep/add). A change of several paths
#: (`units`: a move, `.git`) is one tick, so a tick never splits it; a unit with any certain member is certain whole
#: (`_groups`). A large folder made during the turn is one row (`_trees`). Later runs undone first follow the same
#: rule. Every version an undo replaces goes to the Trash first. ctime, not mtime: a read changes neither, a rename
#: moves ctime only, no writer sets it back.
CERTAIN = frozenset({"wrote", "named"})


def group(reason: str | None) -> str:
    """"certain" or "changed", for the list and the undo box."""
    return "certain" if reason in CERTAIN else "changed"


#: The most paths of each group the undo box lists by name (the rest are counted).
SHOWN = 200
#: A folder made during the turn holding at least this many new files of one group is one row in the undo box (`dir/`
#: with a count) and one tick: a fresh clone listed file by file (3,220 rows) buried the turn's own writes.
TREE_MIN = 50


def _groups(entry: dict) -> dict[str, str]:
    """Each finished path's group (CERTAIN's comment): "certain", "changed" or "new".
    - A move onto a saved file is certain whole when any half is: one tick never splits it, and the default undo of a
      certain write must not leave half a change. It is paired by content (`_moves`), and what it replaces goes to the
      Trash. A new name stays when the old one comes back: it is a new file.
    - `.git` is never certain, not even when a file tool wrote inside it: the repository goes back whole, so it is
      always the user's explicit tick (Claude Code never rewinds a repository either). One made while the turn ran
      has no saved copy, so it is "new".
    - A record from before `made` can't tell whose version a new file is, so all its new files are "new"."""
    by, finished = entry.get("by") or {}, entry.get("finished") or {}
    out = {rel: "changed" if _in_git(rel) else group(by.get(rel)) for rel in finished}
    for unit in entry.get("units") or ():
        members = [rel for rel in _unit_paths(unit) if rel in out and not _in_git(rel)]
        if any(out[rel] == "certain" for rel in members):
            out.update(dict.fromkeys(members, "certain"))
    for rel, state in finished.items():
        if entry.get("git_saved") == {} if _in_git(rel) else \
                state.get("saved") is None and (by.get(rel) != "wrote" or "made" not in entry):
            out[rel] = "new"
    return out


def _trees(entry: dict, groups: dict[str, str], done: set[str]) -> dict[str, tuple[str, str, int]]:
    """Large new folders (TREE_MIN): rel -> (its top-most made folder + "/", group, how many) for every new file in one,
    per group. Never a unit's member nor `.git`."""
    finished = entry.get("finished") or {}
    made = set(entry.get("folders_made") or ())
    tops = [f for f in made if _contained(f) and not any(str(p) in made for p in Path(f).parents if str(p) != ".")]
    in_unit = {rel for unit in entry.get("units") or () for rel in _unit_paths(unit)}
    out: dict[str, tuple[str, str, int]] = {}
    for top in tops:
        by_group: dict[str, list[str]] = {}
        for rel, state in finished.items():
            if rel.startswith(top + "/") and state.get("saved") is None and rel not in in_unit and rel not in done:
                by_group.setdefault(groups.get(rel, "changed"), []).append(rel)
        for name, rels in by_group.items():
            if len(rels) >= TREE_MIN:
                out.update({rel: (top + "/", name, len(rels)) for rel in rels})
    return out
WINDOW_SLACK_S = 2.0
#: `find` options that write, delete or run something: a `find` with one of them is not only reading.
_FIND_WRITES = frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"})
_NAMES_MAX = 400


def root_dir() -> Path:
    from server import config
    return config.data_dir() / "checkpoints"


def _run_dir(run_id: int) -> Path:
    return root_dir() / str(int(run_id))


def manifest(run_id: int | None) -> dict | None:
    if run_id is None:
        return None
    try:
        return json.loads((_run_dir(run_id) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save(run_id: int, data: dict) -> None:
    data["overlap"] += sorted(_met.get(run_id, set()) - set(data["overlap"]))
    path = _run_dir(run_id) / "manifest.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _entry(data: dict, root: Path) -> dict | None:
    return next((r for r in data["roots"] if r["path"] == str(root)), None)


def clone_of(run_id: int, root: Path) -> Path | None:
    data = manifest(run_id)
    entry = _entry(data, Path(root).resolve()) if data else None
    if entry is None or entry["skipped"] is not None:
        return None
    return _run_dir(run_id) / entry["clone"]


def holding(run_id: int) -> bool:
    """Whether this process still holds the run: it saved a folder and has not finished it. Read only (INB7-c3: a run that
    ended while held is being finished; one no process holds, after a crash or a quit, will never be)."""
    return int(run_id) in _live or int(run_id) in _locks


def _reset_for_tests() -> None:
    _locks.clear()
    _touching.clear()
    _live.clear()
    _open.clear()
    _versions.clear()
    _met.clear()
    _last_tidy["at"] = 0.0


def _make_root() -> None:
    root = root_dir()
    root.mkdir(parents=True, exist_ok=True)
    if not _tm_excluded(root):        # put back when it went missing, not only at creation (⓪Plan's review)
        _tm_exclude(root)


def _tm_excluded(path: Path) -> bool:
    if sys.platform != "darwin":
        return True
    libc = _libc()
    libc.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t,
                              ctypes.c_uint32, ctypes.c_int]
    libc.getxattr.restype = ctypes.c_ssize_t
    return libc.getxattr(os.fsencode(path), _TM_EXCLUDE, None, 0, 0, 0) >= 0


def _tm_exclude(path: Path) -> None:
    # Kept out of Time Machine: these are copies of the user's own files, a week at most. The attribute
    # `tmutil addexclusion` writes, set directly: tmutil itself takes ~11 s (measured 2026-10-22).
    value = plistlib.dumps("com.apple.backupd", fmt=plistlib.FMT_BINARY)
    libc = _libc()
    libc.setxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t,
                              ctypes.c_uint32, ctypes.c_int]
    if libc.setxattr(os.fsencode(path), _TM_EXCLUDE, value, len(value), 0, 0) != 0:
        logger.warning("checkpoints: could not exclude %s from Time Machine", path)


def _same_volume(a: Path, b: Path) -> bool:
    return os.stat(a).st_dev == os.stat(b).st_dev


def other_volume(folder: Path | None) -> bool:
    """Settings' hint (S3b): changes in a folder on another volume than the data folder can't be undone."""
    from server import config
    try:
        return folder is not None and not _same_volume(folder, config.data_dir())
    except OSError:
        return False


def _free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def _protected() -> list[Path]:
    # #1162 audit: no Trash here. A checkpoint's copy of a work folder that holds the Trash sits in Arslan's data,
    # which every profile closes, so it reaches no command; undo puts back only what a run wrote.
    from server.services import command_sandbox
    return [Path(p).resolve() for p in command_sandbox.closed_to_tools()]


def _skip_dir(path: Path, name: str, protected: list[Path], in_git: bool = False) -> bool:
    # Inside `.git` nothing is left out: a branch `feature/build/x` is a folder named `build`.
    from server.services import command_sandbox
    return (name in EXCLUDED and not in_git) or any(path == p or p in path.parents for p in protected) \
        or command_sandbox.in_a_restore(path)


def _marked(folder: Path) -> bool:
    """`folder` itself holds a regular VENV_MARKER. lstat: a marker that is a link is not one."""
    try:
        return stat.S_ISREG(os.lstat(folder / VENV_MARKER).st_mode)
    except OSError:
        return False


def _marked_at(root: Path, rel: str) -> bool:
    """`root/rel` holds the marker, reached through no link: `rel` comes from a copy or the manifest, and a
    folder of it may have become a link since (the marker is only ever the folder's own)."""
    folder = root / rel
    return os.path.realpath(folder) == str(folder) and _marked(folder)


def _left_out_at(parts: tuple[str, ...], root: Path | None = None, marked: frozenset[str] = frozenset(),
                 copy: Path | None = None) -> str | None:
    """The folder of `parts` the copy leaves out, met before any `.git`, or None: a rebuildable name, or a
    Python environment, recorded in `marked` or holding the marker under `root` now where `copy` (the saved
    copy) does not hold it. A folder that was saved stays in, marker or not."""
    for i, part in enumerate(parts):
        if part == ".git":
            return None
        rel = "/".join(parts[:i + 1])
        if part in EXCLUDED or rel in marked:
            return rel
        if root is not None and _marked_at(root, rel) and not (copy is not None and os.path.isdir(copy / rel)):
            return rel
    return None


def _left_out(parts: tuple[str, ...], root: Path | None = None, marked: frozenset[str] = frozenset(),
              copy: Path | None = None) -> bool:
    return _left_out_at(parts, root, marked, copy) is not None


def _in_git(rel: str) -> bool:
    return rel == ".git" or rel.startswith(".git/")


def _contained(rel: str) -> bool:
    """A relative path that stays inside its folder: not absolute, no `.`/`..` part, not empty. Every path
    a restore reads from the manifest is checked (⓪Plan's review, 🔴1/🟠3: a command outside the sandbox can
    write the manifest, and `root/".build/.."` is the root itself)."""
    path = Path(rel)
    return bool(rel) and "\x00" not in rel and not path.is_absolute() \
        and not any(part in ("", ".", "..") for part in rel.split("/"))


def _under(rel: str, folders: list[str]) -> bool:
    return any(folder == "." or rel == folder or rel.startswith(folder + "/") for folder in folders)


def _walk(root: Path, protected: list[Path], excluded: set[str], not_regular: list[str],
          folders: list[str] | None = None, git: bool = False, unreadable: list[str] | None = None,
          marked: frozenset[str] = frozenset(), found: list[str] | None = None, copy: Path | None = None,
          live: bool = True):
    """(relative path, absolute path, lstat) for each regular file under `root`, never following a link.
    Skipped directories go into `excluded`, everything that is not a regular file into `not_regular`,
    every directory kept into `folders`, and what could not be read into `unreadable`, when given.
    `git`: `root` is a `.git`. A Python environment is skipped too, never `.git` or anything in it: a folder in
    `marked`, or, when `live`, one holding the marker now that `copy` (the saved copy) does not hold; those
    found by the marker go into `found`. A walk of the copy itself passes `live=False`: it has no markers."""
    def cannot_read(exc: OSError) -> None:
        if unreadable is not None and exc.filename:
            unreadable.append(str(Path(exc.filename).relative_to(root)))
    for top, dirs, files in os.walk(root, followlinks=False, onerror=cannot_read):
        here = Path(top)
        in_git = git or ".git" in here.relative_to(root).parts
        keep = []
        for name in dirs:
            path = here / name
            rel = str(path.relative_to(root))
            if os.path.islink(path):
                not_regular.append(rel)
            elif _skip_dir(path, name, protected, in_git):
                excluded.add(name if name in EXCLUDED else rel)
            elif not in_git and name != ".git" and (rel in marked or (
                    live and _marked(path) and not (copy is not None and os.path.isdir(copy / rel)))):
                excluded.add(rel)
                if found is not None and rel not in marked:
                    found.append(rel)
            else:
                keep.append(name)
                if folders is not None:
                    folders.append(str(path.relative_to(root)))
        dirs[:] = keep
        for name in files:
            path = here / name
            try:
                st = os.lstat(path)
            except OSError:
                if unreadable is not None:
                    unreadable.append(str(path.relative_to(root)))
                continue
            if stat.S_ISREG(st.st_mode):
                yield str(path.relative_to(root)), path, st
            else:
                not_regular.append(str(path.relative_to(root)))


def _libc():
    return ctypes.CDLL(None, use_errno=True)


#: A file git keeps for a branch or a tag, named after it.
_BRANCH_FILE = re.compile(r"/\.git/(modules/.+/)?(refs|logs)/")


class _MayHoldSecrets(Exception):
    """The file opened to be copied is one a checkpoint never copies, by its name on the disk."""


def _never_copied(rel: str, path: Path, fd: int | None = None) -> bool:
    """`workspace_paths.NEVER_COPIED_FOR_UNDO`; for a branch's file inside `.git`, a submodule's too, only the names
    reading hides, or a branch called `credentials` would be missing from the repository that goes back."""
    from server.services.workspace_paths import goes_by, is_never_copied_name, is_secret_name
    return goes_by(path, is_secret_name if _BRANCH_FILE.search(f"/{rel}") else is_never_copied_name, fd)


def _clone_file(src: Path, dst: Path, rel: str) -> str:
    """'clonefile' or 'copy'; raises OSError when neither can be done (too big to copy), _MayHoldSecrets for a file never
    copied. What is judged is what is copied: `src` is opened with no link on the way, and that open file has to be a
    regular one (`clonefile` by path copies a folder swapped in for it whole, whatever it holds)."""
    fd = os.open(src, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW)        # O_NONBLOCK: a pipe opens at once and is refused
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "not a regular file any more", str(src))
        if _never_copied(rel, src, fd):
            raise _MayHoldSecrets(rel)
        if sys.platform == "darwin":
            clone = _libc().fclonefileat
            clone.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            if clone(fd, _AT_FDCWD, os.fsencode(dst), 0) == 0:
                return "clonefile"
            err = ctypes.get_errno()
            if err not in (errno.ENOTSUP, errno.EXDEV, errno.EPERM):
                raise OSError(err, os.strerror(err), str(src))
        if st.st_size > COPY_MAX:
            raise OSError(errno.EFBIG, "too large to copy", str(src))
        # A copy goes in under a temporary name and takes its own only when whole: it can fail halfway (ENOSPC, EIO),
        # and half a file in the copy would be put back over an untouched one (⓪Plan's re-check). A crash in between
        # leaves no manifest entry, so nothing restores it. Its mode and times are what an undo puts back.
        part = dst.with_name(f".{dst.name[:200]}.{secrets.token_hex(4)}.part")
        try:
            os.set_blocking(fd, True)
            with os.fdopen(fd, "rb", closefd=False) as source, open(part, "xb") as target:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fchmod(target.fileno(), stat.S_IMODE(st.st_mode))
                os.utime(target.fileno(), ns=(st.st_atime_ns, st.st_mtime_ns))
            os.replace(part, dst)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(part)
            raise
        return "copy"
    finally:
        os.close(fd)


def _count(root: Path, protected: list[Path]) -> str | None:
    files = size = 0
    for _, _, st in _walk(root, protected, set(), []):
        files += 1
        size += st.st_size
        if files > MAX_FILES or size > MAX_BYTES:
            return "too_large"
    return None


def _copy_tree(root: Path, dest: Path, protected: list[Path]) -> dict:
    excluded: set[str] = set()
    not_regular: list[str] = []
    failed: list[str] = []
    secret: list[str] = []
    folders: list[str] = []
    unreadable: list[str] = []
    # What existed but is not in the copy, by size and mtime only (never its content): a file that could
    # not be copied, or one that may hold secrets, which is never copied (⓪Plan's review). Undo never treats
    # either as made by the run (🔴2), and lists it as not saved when the run changed it.
    unsaved: dict[str, list[int]] = {}
    ids: dict[str, list[int]] = {}            # ... and which file each was, so its new name is known (`_origin`)
    methods: set[str] = set()
    started = time.monotonic()
    dest.mkdir(parents=True)
    marked: list[str] = []
    for rel, path, st in _walk(root, protected, excluded, not_regular, folders, unreadable=unreadable, found=marked):
        target = dest / rel
        try:
            if _never_copied(rel, path):
                raise _MayHoldSecrets(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            methods.add(_clone_file(path, target, rel))
        except _MayHoldSecrets:
            secret.append(rel)
            unsaved[rel], ids[rel] = [st.st_size, st.st_mtime_ns], [st.st_dev, st.st_ino]
        except OSError:
            failed.append(rel)
            unsaved[rel], ids[rel] = [st.st_size, st.st_mtime_ns], [st.st_dev, st.st_ino]
    for rel in folders:  # empty ones too: a folder missing from the copy is one the run made
        (dest / rel).mkdir(parents=True, exist_ok=True)
    return {"excluded": sorted(excluded), "marked": sorted(marked), "not_regular": sorted(not_regular),
            "failed": sorted(failed),
            "secret": sorted(secret), "unreadable": sorted(unreadable), "unsaved": unsaved, "ids": ids,
            "method": "clonefile" if "clonefile" in methods else ("copy" if methods else None),
            "seconds": round(time.monotonic() - started, 3)}


def _save_root(run_id: int, root: Path, index: int) -> dict:
    entry = {"path": str(root), "clone": f"copy-{index}", "skipped": None, "excluded": [], "marked": [],
             "not_regular": [],
             "failed": [], "secret": [], "unreadable": [], "unsaved": {}, "written": [], "method": None,
             "seconds": 0.0, "slow": False, "finished": None}
    protected = _protected()
    if not _same_volume(root, root_dir()):
        entry["skipped"] = "other_volume"
    elif _free_bytes(root_dir()) < MIN_FREE:
        entry["skipped"] = "low_disk"
    else:
        entry["skipped"] = _count(root, protected)
    if entry["skipped"] is None:
        entry.update(_copy_tree(root, _run_dir(run_id) / entry["clone"], protected))
        entry["slow"] = entry["seconds"] > SLOW_S
        if entry["slow"]:
            logger.info("checkpoints: saving a folder for run %s took %.1f s", run_id, entry["seconds"])
    return entry


async def ensure(run_id: int | None, roots: list[Path], written: Path | None = None) -> None:
    """Before a run's first change in `roots`: save each folder once. No run, no save.
    `written` is the file write_file or edit_file is about to write: under a left-out folder
    (node_modules, …) it is saved on its own, before its first write in the run."""
    if run_id is None:
        return
    if written is not None:  # its folder resolved, never the file itself: it may be a link
        written = Path(written).parent.resolve() / Path(written).name

    async def work() -> None:
        try:
            await asyncio.to_thread(_ensure_sync, int(run_id), [Path(r).resolve() for r in roots], written)
        except Exception:  # noqa: BLE001 — a save that fails never stops the change; the run has no undo
            logger.warning("checkpoints: saving for run %s failed", run_id, exc_info=True)
    await _in_turn(int(run_id), work)


#: The work `_in_turn` started, held until it is done: the event loop keeps no task alive by itself.
_going: set[asyncio.Task] = set()


async def _in_turn(run_id: int, work: Callable[[], Awaitable[None]]) -> None:
    """The run's saves, notes and end, one at a time in the order they came. Stop ends the wait and never the work: a
    thread goes on whatever became of the task that waits for it, so an end recorded beside it would be written over."""
    async def one_at_a_time() -> None:
        async with _locks.setdefault(run_id, asyncio.Lock()):
            await work()
    task = asyncio.ensure_future(one_at_a_time())
    _going.add(task)
    task.add_done_callback(_going.discard)
    await asyncio.shield(task)


async def save_blocked(run_id: int | None, folder) -> bool:
    """S5a's fallback: whether this run's change in `folder` would have no undo: its save was skipped (over the file or
    size cap, low disk, another volume) or failed. Saves it first (`ensure`), as the run's first change would. No run
    or no folder: False (nothing is saved for it either way)."""
    if run_id is None or folder is None:
        return False
    root = Path(folder).resolve()
    await ensure(run_id, [root])
    entry = _entry(manifest(run_id) or {"roots": []}, root)
    return entry is None or entry.get("skipped") is not None


def _ensure_sync(run_id: int, roots: list[Path], written: Path | None = None) -> None:
    with _restoring:  # a first change waits for a restore in progress; restore checks the runs under it
        _ensure_locked(run_id, roots, written)


def _ensure_locked(run_id: int, roots: list[Path], written: Path | None) -> None:
    _make_root()
    data = manifest(run_id) if run_id in _live else None
    if data is None:
        from server.services import personal_context
        ctx = personal_context.current()
        _live.add(run_id)  # first: _tidy never removes a run that is going
        shutil.rmtree(_run_dir(run_id), ignore_errors=True)  # an earlier run's, if any: not this one's
        _run_dir(run_id).mkdir(parents=True, exist_ok=True)
        data = {"run_id": run_id, "created_at": time.time(), "roots": [], "overlap": [],
                "conversation_id": ctx.conversation_id if ctx else None,
                # The turn's user message (its row has no run id): S3b's conversation restore starts there.
                "message_id": getattr(ctx, "source_message_id", None) if ctx else None}
    changed = False
    for root in roots:
        others = _touching.setdefault(str(root), set()) - {run_id}
        _touching[str(root)].add(run_id)
        for other in others:
            if other not in data["overlap"]:
                data["overlap"].append(other)
                changed = True
            _met.setdefault(other, set()).add(run_id)       # in its record at its next save: it may be writing it now
        if _entry(data, root) is None:
            data["roots"].append(_save_root(run_id, root, len(data["roots"])))
            changed = True
    if written is not None and _save_written(run_id, data, written):
        changed = True
    if written is not None and _claim(data, written):
        changed = True
    if _follow(data):
        changed = True
    if changed:
        _save(run_id, data)


def _follow(data: dict) -> bool:
    """Before each change, note which file each path that wasn't saved is now: an edit puts a new one in the old one's
    place, and a later move is known by its number (`_known`). Whether anything was noted."""
    noted = False
    for entry in data["roots"]:
        for rel in entry["unsaved"]:
            st = _stat(str(Path(entry["path"]) / rel))
            if st is not None and [st.st_dev, st.st_ino] != entry.get("ids", {}).get(rel):
                have = entry.setdefault("later_ids", {}).setdefault(rel, [])
                if [st.st_dev, st.st_ino] not in have:
                    have.append([st.st_dev, st.st_ino])
                    noted = True
    return noted


def _claim(data: dict, path: Path) -> bool:
    """write_file or edit_file is about to write `path`: it is this run's (`wrote`), whatever else changes it."""
    for entry in data["roots"]:
        root = Path(entry["path"])
        if path.is_relative_to(root):
            rel = str(path.relative_to(root))
            now, copy = _stat(str(path)), _run_dir(data["run_id"]) / entry.get("clone", "") / rel
            if _as_saved(path, copy):
                _versions.setdefault(data["run_id"], {})[_identity(now)] = (None, False)
            claimed = entry.setdefault("claimed", [])
            if rel in claimed:
                return False
            claimed.append(rel)
            return True
    return False


def _as_saved(path: Path, copy: Path) -> bool:
    """Whether the live file is the one in the saved copy: by content too, for a disk that keeps whole seconds."""
    now, saved = _stat(str(path)), _stat(str(copy))
    if now is None or saved is None or _identity(now)[:2] != _identity(saved)[:2]:
        return False
    try:
        return _sha256(path) == _sha256(copy)
    except OSError:
        return False


def replacing(run_id: int | None, name: str, folder: int) -> bool | None:
    """Just before a file tool of the run puts its version at `name` in the open folder `folder`: what is there. True:
    nothing, or the tools' own version with nothing of anybody else's in it; False: a saved file as it was saved, or the
    tools' version made from it; None: anything else, so somebody else's words may be in the new version too."""
    try:
        st = os.stat(name, dir_fd=folder, follow_symlinks=False)
        sha, new = _versions.get(run_id, {}).get(_identity(st), ("", None))
        if sha:                             # a disk that keeps whole seconds can give two versions the same time
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            with os.fdopen(fd, "rb") as f:
                return new if hashlib.sha256(f.read()).hexdigest() == sha else None
        return new
    except FileNotFoundError:
        return True
    except OSError:
        return None


def left(run_id: int | None, st: os.stat_result, content: bytes, before: bool | None) -> None:
    """A file tool of the run put its version in place: the open file's `st`, its content, and what `replacing` said."""
    if run_id in _live:
        _versions.setdefault(run_id, {})[_identity(st)] = (hashlib.sha256(content).hexdigest(), before)


#: Programs that only read their operands (their output goes to the terminal, or a redirection the reading lists).
_READERS = frozenset({"jq", "diff", "cmp", "md5", "md5sum", "shasum", "sha1sum", "sha256sum", "open", "cat", "less",
                      "more", "head", "tail", "wc"})
#: Options whose value is a file a program writes, whatever the program (curl -o, a compiler's -o).
_OUT_OPTS = frozenset({"-o", "--output", "--out", "--output-file", "--output-document"})


def _operands(args: list[str]) -> list[str]:
    return [a for a in args if a and not a.startswith("-")]


def _after(args: list[str], options: frozenset[str] | set[str]) -> list[str]:
    """The values of `options` (`-o x`, `--output=x`)."""
    out = []
    for i, a in enumerate(args):
        if a in options and i + 1 < len(args):
            out.append(args[i + 1])
        elif "=" in a and a.split("=", 1)[0] in options:
            out.append(a.split("=", 1)[1])
    return out


def _read_command(command: str) -> dict:
    """What a command line names as its outputs, from the policy's own reading (`terminal_policy.reading`). It decides
    only which box is ticked at first for a file that was saved (`named`), never what an undo may take away. `outputs`:
    redirections, `-o`'s value, `sed -i`'s files, `tar -c`'s archive, a copy's or move's destination and, in it, each
    source's name (never the destination folder's other files), a move's sources, `rm`'s targets, `tee`'s operands;
    `removes`: what it removes with everything under it. A line that only reads has no window (`may_write` False).
    Anything the reading can't place may write, and names only its `-o` values."""
    import shlex

    from server.services import command_policy, terminal_policy
    out = {"may_write": False, "outputs": [], "removes": []}
    if re.search(r"\bgit\b", command):
        out["git"] = True               # a commit of its own may be what a repository's change is (`_amend`)
    try:
        reading = terminal_policy.reading(command)
    except Exception:  # noqa: BLE001 — an unreadable line may write
        reading = None
    if reading is None or reading.refused:
        try:
            words = shlex.split(command)
        except ValueError:
            words = command.split()
        out.update(may_write=True, outputs=_after(words, _OUT_OPTS)[:_NAMES_MAX])
        return out
    if reading.writes:
        out["may_write"] = True
        out["outputs"].extend(file for file, _ in reading.writes)
    for argv in reading.commands:
        if not argv:
            continue
        program, args = os.path.basename(argv[0]), list(argv[1:])
        ops, outputs, writes = _operands(args), out["outputs"], True
        if program in ("sed", "gsed"):
            if writes := any(a == "-i" or a.startswith("-i") or a.startswith("--in-place") for a in args):
                outputs.extend(ops[1:] if not _after(args, {"-e", "--expression", "-f", "--file"}) else ops)
        elif program == "sort":
            if writes := bool(_after(args, {"-o", "--output"})):
                outputs.extend(_after(args, {"-o", "--output"}))
        elif program == "xxd":
            if writes := len(ops) >= 2:
                outputs.append(ops[1])
        elif program == "tar":
            mode = (args[0].lstrip("-") if args and not args[0].startswith("--") else "") + "".join(
                a[1:] for a in args[1:] if a.startswith("-") and not a.startswith("--"))
            # `tar -cf a.tar src`: the archive follows the option bundle; `tar cf a.tar src`: the bundle is an operand.
            archive = _after(args, {"-f", "--file"}) or (
                (ops[:1] if args and args[0].startswith("-") else ops[1:2]) if "f" in mode else [])
            if set(mode) & set("cru"):
                outputs.extend(archive)
            writes = bool(set(mode) & set("cruxd"))
        elif program in ("cp", "rsync", "mv"):
            # The destination, and each source's name in it when it is a folder (`cp a.txt Reports/`). An rsync source
            # ending in `/` copies what it holds: those names aren't known, so none is certain.
            outputs.extend(ops[-1:] + [os.path.join(ops[-1], os.path.basename(src.rstrip("/"))) for src in ops[:-1]
                                       if not (program == "rsync" and src.endswith("/"))])
            if program == "mv":
                outputs.extend(ops[:-1])
                out["removes"].extend(ops[:-1])
        elif program in ("rm", "unlink", "trash"):
            outputs.extend(ops)
            if any(a in ("-r", "-R", "--recursive") or (a.startswith("-") and not a.startswith("--")
                                                         and set(a[1:]) & {"r", "R"}) for a in args):
                out["removes"].extend(ops)
        elif program == "rmdir":
            outputs.extend(ops)
            out["removes"].extend(ops)
        elif program == "tee":
            outputs.extend(ops)
        elif program in _READERS:
            writes = False
        elif program == "find":
            writes = bool(_FIND_WRITES & set(args))
        elif command_policy.classify(program, args) == "LOW":
            writes = False
        else:
            outputs.extend(_after(args, _OUT_OPTS))
        if writes:
            out["may_write"] = True
    if not out["may_write"]:
        out.update(outputs=[], removes=[])
    for key in ("outputs", "removes"):
        out[key] = out[key][:_NAMES_MAX]
    return out


async def note_command(run_id: int | None, cwd, started: float, ended: float, command: str) -> None:
    """A command of the run ran from `started` to `ended` (the process's own time, not a card's wait) in `cwd`:
    the window `finish` reads changes against. When it may write, up to _NAMES_MAX of its words (`_read_command`) are kept with it, in
    the manifest under the data folder (closed to sandboxed commands); the run's own record already holds the whole
    command, so this keeps nothing new."""
    if run_id is None or int(run_id) not in _live | _open:
        return
    read = _read_command(command)

    async def work() -> None:
        data = manifest(int(run_id)) if int(run_id) in _live | _open else None       # it may be over by now
        if data is None:
            return
        data.setdefault("commands", []).append({"cwd": str(Path(cwd).resolve()), "start": float(started),
                                                "end": float(ended), **read})
        await asyncio.to_thread(_save, int(run_id), data)
    await _in_turn(int(run_id), work)


# ── What the delete tool moved to the Trash (`move_to_trash`; `trashed` in the folder's entry, read by `_labels` and
#    `_restore_root`) ─────────────────────────────────────────────────────────────────────────────────────────────────

async def copy_of(run_id: int | None, root: Path, rel: str, is_folder: bool) -> str:
    """How much of the item at `rel`, about to be moved to the Trash, the run's saved copy holds, so that undo can bring
    it back: "whole", "older" (all of it, some of it changed since it was saved), "part" or "none". What the run itself
    made has no copy."""
    def look() -> str:
        data = manifest(run_id) if run_id is not None and int(run_id) in _live else None
        entry = _entry(data, root) if data is not None else None
        if entry is None or entry["skipped"] is not None or not os.path.lexists(
                there := _run_dir(run_id) / entry["clone"] / rel):
            return "none"

        def changed(saved: Path, now: os.stat_result) -> bool:
            was = os.lstat(saved)                      # a copy keeps its file's date (`_clone_file`)
            return (was.st_size, was.st_mtime_ns) != (now.st_size, now.st_mtime_ns)
        if not is_folder:
            return "older" if changed(there, os.lstat(root / rel)) else "whole"
        without: list[str] = []            # links, sockets, folders left out and what can't be read: not in the copy
        left_out: set[str] = set()
        older = False
        for one, _, now in _walk(root / rel, _protected(), left_out, without, git=_in_git(rel), unreadable=without):
            if not os.path.lexists(there / one):
                return "part"
            older = older or changed(there / one, now)
        return "part" if without or left_out else "older" if older else "whole"
    try:
        return await asyncio.to_thread(look)
    except Exception:  # noqa: BLE001 — never stops the move; said as what is certain
        logger.warning("checkpoints: looking for a copy for run %s failed", run_id, exc_info=True)
        return "none"


async def note_trashed(run_id: int | None, root: Path, rel: str) -> None:
    """The run moved `rel` of `root` to the Trash: what is gone there is certainly its doing, so undo ticks it."""
    if run_id is None:
        return

    async def work() -> None:
        data = manifest(int(run_id)) if int(run_id) in _live else None
        entry = _entry(data, root) if data is not None else None
        if entry is not None:
            entry.setdefault("trashed", []).append(rel)
            await asyncio.to_thread(_save, int(run_id), data)
    await _in_turn(int(run_id), work)


def _stat(path: str) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except (OSError, ValueError):
        return None


def _identity(st: os.stat_result) -> tuple[int, int, int, int]:
    return st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino


class _Known(NamedTuple):
    """The files a turn's saves met and didn't copy. `unchanged`: by `_identity`; `files`: by (device, number), with
    what each path was later (`_follow`)."""
    unchanged: dict[tuple, str]
    files: dict[tuple[int, int], str]


def _known(data: dict) -> _Known:
    known = _Known({}, {})
    for entry in data["roots"]:
        for rel, state in entry["unsaved"].items():
            path = str(Path(entry["path"]) / rel)
            if (one := entry.get("ids", {}).get(rel)) is not None:
                known.unchanged[*state, *one] = path
                known.files[tuple(one)] = path
            for one in entry.get("later_ids", {}).get(rel, ()):
                known.files.setdefault(tuple(one), path)
    return known


def _origin(entry: dict, rel: str, st: os.stat_result, known: _Known) -> dict | None:
    """The file that wasn't saved and is at `rel` now, by its number, which a rename keeps: {path, from, renamed}.
    `renamed` when it is that file unchanged and its old name is free: it only has another name. None for any other
    file. It trusts the number: the Mac's APFS never gives one out again, but Linux can give a deleted file's to the
    next new one, which is then left and named as the old file."""
    root, path = Path(entry["path"]), str(Path(entry["path"]) / rel)
    unchanged = known.unchanged.get(_identity(st))
    source = unchanged or known.files.get((st.st_dev, st.st_ino))
    if source is None or source == path:
        return None
    there = _stat(source)                                     # on a disk that ignores case, `.env` finds `.ENV`
    free = there is None or (there.st_dev, there.st_ino) == (st.st_dev, st.st_ino)
    return {"path": rel, "from": str(Path(source).relative_to(root)) if Path(source).is_relative_to(root) else source,
            "renamed": unchanged is not None and free}


def _save_written(run_id: int, data: dict, path: Path) -> bool:
    """A file about to be written under a left-out folder: cloned on its own, once. A new one is only listed; one that
    may hold secrets is never copied, only recorded as not saved, as in `_copy_tree`."""
    for entry in data["roots"]:
        root = Path(entry["path"])
        if entry["skipped"] is not None or not path.is_relative_to(root):
            continue
        rel = path.relative_to(root)
        marked = entry.setdefault("marked", [])
        left = _left_out_at(rel.parts[:-1], root, frozenset(marked), _run_dir(run_id) / entry["clone"]) \
            if _contained(str(rel)) else None
        if left is None or str(rel) in entry["written"]:
            return False
        if Path(left).name not in EXCLUDED and left not in marked:
            # An environment the run made: recorded before its folder appears in the copy, so `finish`, the
            # copy's walk and a restore keep leaving it out.
            marked.append(left)
            entry["excluded"] = sorted(set(entry["excluded"]) | {left})
        entry["written"].append(str(rel))
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return True
        if stat.S_ISREG(st.st_mode):
            target = _run_dir(run_id) / entry["clone"] / rel
            try:
                if _never_copied(str(rel), path):
                    raise _MayHoldSecrets(rel)
                target.parent.mkdir(parents=True, exist_ok=True)      # fails where the copy has a file (`build`)
                _clone_file(path, target, str(rel))
            except (_MayHoldSecrets, OSError) as exc:
                entry["secret" if isinstance(exc, _MayHoldSecrets) else "failed"].append(str(rel))
                entry["unsaved"][str(rel)] = [st.st_size, st.st_mtime_ns]
                entry.setdefault("ids", {})[str(rel)] = [st.st_dev, st.st_ino]
        return True
    return False


def _fingerprint(path: Path) -> dict | None:
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not stat.S_ISREG(st.st_mode):
        return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": None}
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": _sha256(path)}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb", buffering=0) as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _own_version(run_id: int, st: os.stat_result, now: dict) -> bool | None:
    """`left`'s word on the version at a path, when it is still exactly one of the file tools'; else None."""
    sha, new = _versions.get(run_id, {}).get(_identity(st), (None, None))
    return new if sha is not None and sha == now["sha256"] else None


def _finish_root(run_id: int, data: dict, entry: dict, known: _Known) -> None:
    """How the run left one folder, into its manifest entry. The progress page reads some of these too, so their shapes
    stay as they are (paths are relative to the folder):
    - `held`: [{"path", "from", "renamed"}], new files left alone because they are `from`, which wasn't saved, under
      another name: unchanged (`renamed` True) or not. `from` is absolute when it's in another folder.
    - `made`: [path], the new files that are still as write_file or edit_file left them: all an undo takes away.
    - `over`: [{"path", "from"}], saved files whose version now isn't only the file tools': a command wrote over it, or
      the user saved it again meanwhile. `from` as in `held`, when it's known to be a file that wasn't saved.
    - `unsure`: [path], what wasn't saved and couldn't be looked at, so whether it changed isn't known.
    - `in_command` (`_labels`): [path], the new files that a command of the run left, by their times.
    - `gone`: [path], those of `not_saved` (not in the copy, and not as they were) that were no longer there when the
      run ended; the others of `not_saved` were changed. A file that only has another name is in neither (`finish`)."""
    root = Path(entry["path"])
    clone = _run_dir(run_id) / entry["clone"]
    protected = _protected()
    saved_folders: list[str] = []
    now_folders: list[str] = []
    marked = frozenset(entry.get("marked", []))   # both sides leave out the same environments
    saved = {rel: st for rel, _, st in _walk(clone, [], set(), [], saved_folders, marked=marked, live=False)}
    made: list[str] = []                          # environments the run made, found by their marker
    left_out: set[str] = set()
    now = {rel: st for rel, _, st in _walk(root, protected, left_out, [], now_folders, marked=marked, found=made,
                                           copy=clone)}
    entry["excluded"] = sorted(set(entry["excluded"]) | left_out)       # the undo sheet names those the run made too
    if made:                                      # a restore leaves them out
        entry["marked"] = sorted(marked | set(made))
    for rel in entry["written"]:  # under left-out folders, which neither walk enters
        if not _contained(rel):
            continue
        for side, base in ((saved, clone), (now, root)):
            try:
                side[rel] = os.lstat(base / rel)
            except (FileNotFoundError, NotADirectoryError):
                pass
    finished, not_saved, unsure, gone = {}, [], [], []
    held, made_by_tools, over = [], [], []
    # What the copy lacks and the walk didn't meet: deleted, or behind a link or a folder that can't be read now. Only
    # "not there" is a deletion; one that can't be looked at is `unsure`. A record without `unsure` never looked for
    # deletions (neither walk meets them), so it can't tell.
    for rel in set(entry["unsaved"]) - set(now):
        try:
            now[rel] = os.lstat(root / rel)
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError:
            unsure.append(rel)
    for rel in sorted(set(saved) | set(now) | (set(entry["unsaved"]) - set(unsure))):
        before, after = saved.get(rel), now.get(rel)
        if before is not None and after is not None and before.st_size == after.st_size \
                and before.st_mtime_ns == after.st_mtime_ns:
            continue
        if rel == ".git/index" and before is not None and after is not None \
                and _same_index(clone / rel, root / rel):
            continue                    # #1259: a read-only git command's refresh, not a change of the turn
        # 🔴2: "made by the run" means absent when the folder was saved. What existed but is not in the copy
        # is never that: unchanged, it is nothing; changed or deleted, it is listed as not saved.
        if before is None and rel in entry["unsaved"]:
            if after is None or [after.st_size, after.st_mtime_ns] != entry["unsaved"][rel]:
                not_saved.append(rel)
                if after is None:
                    gone.append(rel)
            continue
        if before is None and _under(rel, entry["unreadable"]):
            not_saved.append(rel)              # it could not be read at save: whether it existed is unknown
            continue
        state = {"now": _fingerprint(root / rel) if after is not None else None,
                 "saved": _sha256(clone / rel) if before is not None else None}
        if after is not None and not _in_git(rel):
            version = _own_version(run_id, after, state["now"])
            origin = _origin(entry, rel, after, known) if not version else None
            if before is not None:
                if version is None or rel not in entry.get("claimed", ()):
                    over.append({"path": rel, "from": origin["from"] if origin is not None else None})
            elif origin is not None:
                held.append(origin)
                continue
            elif version:
                made_by_tools.append(rel)
        finished[rel] = state
    entry["finished"], entry["not_saved"], entry["unsure"], entry["gone"] = finished, not_saved, sorted(unsure), gone
    entry["held"], entry["made"], entry["over"] = held, made_by_tools, over
    saved_folders = [rel for rel in saved_folders if not _in_git(rel)]
    now_folders = [rel for rel in now_folders if not _in_git(rel)]
    entry["folders_made"] = sorted(set(now_folders) - set(saved_folders))
    entry["folders_removed"] = sorted(set(saved_folders) - set(now_folders))
    # Q3 for `.git`, which goes back whole: the saved one's files but objects, by hash.
    entry["git_saved"] = _git_hashes(clone / ".git") if any(_in_git(rel) for rel in finished) else {}


async def finish(run_id: int | None) -> None:
    """How the run left every path it changed, and the saved copies' hashes; releases its folders. Comes after what is
    still going for the run and nothing stops it (`_in_turn`); until it is done the run counts as running."""
    if run_id is not None and holding(run_id):
        await _in_turn(int(run_id), lambda: _finish(int(run_id)))


def _finish_roots(run_id: int, data: dict, roots: list[dict]) -> None:
    """A folder that a link leads away from (`_there`), at the start or by the end of the look, has nothing recorded: how the
    run left it isn't known, as for a run that never came to its end. Known limit: a link that comes and goes again within
    the look isn't noticed, so names and hashes from where it led can be recorded; an undo still opens the folder itself."""
    known = _known(data)
    for entry in roots:
        before = copy.deepcopy(entry)
        try:
            _there(entry["path"])
            _finish_root(run_id, data, entry, known)
            _there(entry["path"])
        except Refused:
            entry.clear()
            entry.update(before, finished=None)
            continue
        _label(data, entry)
    roots = [entry for entry in roots if entry["finished"] is not None]
    # A file that only has another name now isn't also one that can't be brought back.
    renamed = {str(Path(entry["path"]) / one["from"]) for entry in roots for one in entry["held"] if one["renamed"]}
    for entry in roots:
        for key in ("not_saved", "gone"):
            entry[key] = [rel for rel in entry[key] if str(Path(entry["path"]) / rel) not in renamed]


async def _finish(run_id: int) -> None:
    from server.services import background_tasks
    data = manifest(run_id) if run_id in _live else None

    def work() -> None:
        data["ended_at"] = time.time()
        _finish_roots(run_id, data, [entry for entry in data["roots"] if entry["skipped"] is None])
        data["own_bytes"] = _own_bytes(run_id, data)
        _save(run_id, data)
        _tidy(run_id)
    try:
        if data is not None:
            await asyncio.to_thread(work)
    except Exception:  # noqa: BLE001 — a checkpoint never fails the run it belongs to
        logger.warning("checkpoints: finishing run %s failed", run_id, exc_info=True)
    finally:
        for runs in _touching.values():
            runs.discard(run_id)
        _met.pop(run_id, None)
        if data is not None and background_tasks.unnoted(run_id):
            _open.add(run_id)
        _live.discard(run_id)
        if run_id not in _open:
            _let_go(run_id)


def _let_go(run_id: int) -> None:
    _open.discard(run_id)
    for kept in (_versions, _locks):
        kept.pop(run_id, None)


async def commands_ended(run_id: int | None) -> None:
    """A command of this run ended and was noted (`background_tasks`): once it was the last one, the record of a run
    that ended before it is brought up to date and closed. Nothing to do for a run still going: `finish` reads it
    all."""
    if run_id is not None and int(run_id) in _open:
        await _in_turn(int(run_id), lambda: _close(int(run_id)))


async def _close(run_id: int) -> None:
    from server.services import background_tasks
    if run_id not in _open or background_tasks.unnoted(run_id):
        return
    try:
        if (data := manifest(run_id)) is not None:
            await asyncio.to_thread(_amend, run_id, data)
    except Exception:  # noqa: BLE001 — the record of the turn's end stands
        logger.warning("checkpoints: run %s wasn't brought up to date with its commands", run_id, exc_info=True)
    finally:
        _let_go(run_id)


#: What `_finish_root` says of single paths, beside `finished`.
_SAYS = ("held", "over", "not_saved", "gone", "unsure")


def _said(entry: dict) -> dict[str, dict]:
    """Everything the record says, by path."""
    out: dict[str, dict] = {rel: {"finished": state} for rel, state in entry["finished"].items()}
    for key in _SAYS:
        for one in entry.get(key) or ():
            out.setdefault(one["path"] if isinstance(one, dict) else one, {})[key] = one
    return out


def _amend(run_id: int, data: dict) -> None:
    """The folders are looked at again, and a path is brought up to date where it, or whose it is, changed while a
    command ran that outlived the turn. Everything else stays as the turn left it: what anybody changed since is not
    this run's."""
    late = [c for c in data.get("commands", []) if c.get("may_write") and c["end"] > data.get("ended_at", 0)]
    roots = [entry for entry in data["roots"] if entry["skipped"] is None and entry.get("finished") is not None]
    if not late or not roots:
        return
    with _restoring:                    # not while an undo moves files in the same folder
        again = copy.deepcopy(roots)
        _finish_roots(run_id, data, again)
        for entry, new in zip(roots, again, strict=True):
            if new["finished"] is None:             # a link leads away from it now: the record of the turn's end stands
                continue
            _amend_root(data, entry, new, late, _written_by_others(run_id, entry["path"]))
        data["own_bytes"] = _own_bytes(run_id, data)
        _save(run_id, data)


def _written_by_others(run_id: int, folder: str) -> list[str]:
    """What the runs that came after this one, or still go, say they wrote themselves in this folder."""
    out: set[str] = set()
    for path in root_dir().iterdir():
        rid = int(path.name) if path.name.isdigit() else run_id
        other = manifest(rid) if rid > run_id or rid in _live and rid != run_id else None
        for entry in (e for e in (other or {}).get("roots", ()) if e["path"] == folder and e["skipped"] is None):
            out.update(entry.get("claimed", ()), entry.get("trashed", ()))
            out.update(rel for rel, name in _groups(entry).items() if name == "certain")
    return sorted(out)


def _amend_root(data: dict, entry: dict, new: dict, late: list[dict], others: list[str]) -> None:
    root, was, now = Path(entry["path"]), _said(entry), _said(new)
    # Written before the reply too, by a command that hadn't ended yet: only now is it known whose it was
    named, names = _groups(entry), _groups(new)

    def in_a_command(rel: str) -> bool:
        if _in_git(rel):        # whole or not at all, and only for a command that runs git: the user commits too
            return any(c.get("git") for c in late)
        if rel in others or _under(rel, others):
            return False
        when = _changed_at(root, rel, {"now": {} if os.path.lexists(root / rel) else None})
        return when is not None and any(_in_window(when, c) for c in late)
    taken = {rel for rel in {*was, *now}
             if (was.get(rel) != now.get(rel) or named.get(rel) != names.get(rel)) and in_a_command(rel)}
    if not taken:
        return
    said = {rel: one for rel in sorted({*was, *now}) if (one := (now if rel in taken else was).get(rel))}
    entry["finished"] = {rel: one["finished"] for rel, one in said.items() if "finished" in one}
    for key in _SAYS:
        entry[key] = [one[key] for one in said.values() if key in one]
    for key in ("made", "in_command"):
        entry[key] = sorted((set(entry.get(key) or ()) - taken) | (set(new[key]) & taken))
    for key in ("folders_made", "folders_removed"):     # those that hold something the commands changed
        entry[key] = sorted({*entry[key], *(f for f in new[key] if any(_under(rel, [f]) for rel in taken))})
    entry["excluded"], entry["marked"] = new["excluded"], new.get("marked", [])
    if any(_in_git(rel) for rel in taken):
        entry["git_saved"] = new["git_saved"]
    # A file tool's claim says who wrote the version the turn left, not this one: here the command has to name it.
    labels, by = dict(entry), entry.get("by") or {}
    labels["claimed"] = [rel for rel in entry.get("claimed", ()) if rel not in taken]
    _label(data, labels)
    entry["units"] = labels["units"]
    entry["by"] = {rel: (labels["by"] if rel in taken else by).get(rel, "changed") for rel in entry["finished"]}


def _changed_at(root: Path, rel: str, state: dict) -> float | None:
    """When the path last changed (ctime, seconds): a deleted one by its nearest folder still there (removing an entry
    changes a folder's ctime; a later change there moves it on). None when that can't be read."""
    target = root / rel if state.get("now") is not None else (root / rel).parent
    while state.get("now") is None and target != root and not os.path.lexists(target):
        target = target.parent
    try:
        return os.lstat(target).st_ctime_ns / 1e9
    except OSError:
        return None


def _in_window(when: float, command: dict) -> bool:
    return command["start"] - WINDOW_SLACK_S <= when <= command["end"] + WINDOW_SLACK_S


def _word_path(word: str, cwd: Path) -> str | None:
    """A command's word as a path from its folder (`--opt=value` gives its value); None for an option."""
    if word.startswith("-") and "=" in word:
        word = word.split("=", 1)[1]
    if not word or word.startswith("-"):
        return None
    given = Path(os.path.expanduser(word))
    return os.path.normpath(given if given.is_absolute() else cwd / given)


def _is(word: str, cwd: Path, target: Path) -> bool:
    """The word is `target`: the same path from the command's folder, or a glob matching it there (`*.jpg`,
    `logs/*.log`; a wildcard never matches `/` nor a leading dot, as the shell). Never the same name elsewhere."""
    import fnmatch
    if not isinstance(word, str):
        return False
    path = _word_path(word, cwd)
    if path is None:
        return False
    if path == os.path.normpath(target):
        return True
    if any(ch in word for ch in "*?["):
        want, have = Path(path).parts, Path(os.path.normpath(target)).parts
        return len(want) == len(have) and all(
            fnmatch.fnmatchcase(h, w) and (w.startswith(".") or not h.startswith(".")) for w, h in zip(want, have))
    return False


def _removes(command: dict, target: Path) -> bool:
    """The command removes `target`, or a folder above it (`rm -r`, `rmdir`, `mv`'s source)."""
    cwd = Path(command["cwd"])
    return any(_is(w, cwd, folder) for w in command.get("removes") or ()
               for folder in (target, *target.parents))


def _moves(finished: dict, made: set[str]) -> list[tuple[str, str]]:
    """(target, gone) pairs: a path whose content now is the saved content of a path that is now gone. A move onto an
    existing file, or into a new one of the file tools (`made`; any other new file stays, so there is nothing to split),
    read from the hashes `finish` keeps. Files with the same content pair one each; empty ones never pair (`size`:
    they'd tie unrelated files' ticks together)."""
    targets, gone = {}, {}
    for rel, state in sorted(finished.items()):
        if _in_git(rel):
            continue
        now = state.get("now")
        if isinstance(now, dict) and now.get("sha256") and now["sha256"] != state.get("saved") and now.get("size"):
            if state.get("saved") is None and rel not in made:
                continue
            targets.setdefault(now["sha256"], []).append(rel)
        elif now is None and state.get("saved"):
            gone.setdefault(state["saved"], []).append(rel)
    return [pair for sha, ts in targets.items() for pair in zip(ts, gone.get(sha, ()))]


def _label(data: dict, entry: dict) -> None:
    """`by` for every path `finish` listed (CERTAIN's comment) and `units` ({kind, paths}: a move, or `.git`), each one
    tick in the box. Fails closed: if labelling raises, the folder's changes are one `unsorted` tick, never split."""
    finished = entry.get("finished") or {}
    try:
        entry["by"], entry["units"], entry["in_command"] = _labels(data, entry, finished)
    except Exception:  # noqa: BLE001 — never a half-labelled folder
        logger.warning("checkpoints: labelling a folder of run %s failed", data.get("run_id"), exc_info=True)
        entry["by"], entry["in_command"] = {rel: "changed" for rel in finished}, []
        old = sorted(rel for rel, state in finished.items() if state["saved"] is not None or _in_git(rel))
        entry["units"] = [{"kind": "unsorted", "paths": old}] if old else []


def _labels(data: dict, entry: dict, finished: dict) -> tuple[dict, list, list]:
    root = Path(entry["path"])
    claimed, made = set(entry.get("claimed", [])), set(entry.get("made", []))
    commands = [c for c in data.get("commands", []) if c.get("may_write")]
    by: dict[str, str] = {}
    in_command = []
    for rel, state in finished.items():
        target, deleted = root / rel, state.get("now") is None
        when = None if _in_git(rel) else _changed_at(root, rel, state)
        if state["saved"] is None:
            by[rel] = "wrote" if rel in made else "changed"       # a new file (CERTAIN's comment)
            # By time alone, and exactly: one the user saved between the commands is theirs, whatever a command names, and
            # stays theirs when a command then only touches or moves it (chmod, ln, mv): its content isn't from a command's
            # time. Content from before the turn is an older file that a command put there.
            wrote = state["now"]["mtime_ns"] / 1e9 if state["now"] else None
            times = [when] if wrote is None or wrote < data["created_at"] else [when, wrote]
            if when is not None and all(any(c["start"] <= at <= c["end"] for c in commands) for at in times):
                in_command.append(rel)
        elif rel in claimed:
            by[rel] = "wrote"
        elif deleted and _under(rel, entry.get("trashed", [])):
            by[rel] = "named"         # the delete tool moved it, or the folder it was in
        elif when is not None and any(_in_window(when, c) and (
                any(_is(w, Path(c["cwd"]), target) for w in c.get("outputs") or ())
                or deleted and _removes(c, target)) for c in commands):
            by[rel] = "named"         # an output it names, changed during its own run
        else:
            by[rel] = "changed"
    units = [{"kind": "move", "paths": sorted(pair)} for pair in _moves(finished, made)]
    git = sorted(rel for rel in finished if _in_git(rel))
    if git:
        units.append({"kind": "repository", "paths": git})
    return by, units, in_command


def _own_bytes(run_id: int, data: dict) -> int:
    """What a checkpoint holds apart from the originals, when its run ends: a plain copy all of it; a
    clone the files whose original the run changed or deleted (they no longer share blocks). Changes
    made after the run are not counted."""
    total = 0
    for entry in data["roots"]:
        if entry["skipped"] is not None:
            continue
        clone = _run_dir(run_id) / entry["clone"]
        if entry["method"] == "copy":
            rels = [rel for rel, _, _ in _walk(clone, [], set(), [], marked=frozenset(entry.get("marked", [])),
                                               live=False)] + entry["written"]
        else:
            rels = [rel for rel, left in (entry["finished"] or {}).items() if left["saved"] is not None]
        for rel in rels:
            with contextlib.suppress(OSError):
                total += os.lstat(clone / rel).st_size
    return total


def _tidy(newest: int) -> None:
    """Older than KEEP_S out (at most every TIDY_EVERY_S), then the oldest out while over QUOTA_BYTES.
    Never a run still going, nor `newest`: the turn that just ended can always be undone. Never while a
    restore is reading copies (⓪Plan's review)."""
    with _restoring:
        _tidy_locked(newest)


def _tidy_locked(newest: int) -> None:
    ids = sorted(int(p.name) for p in root_dir().iterdir() if p.name.isdigit())
    keep = _live | _open | {newest}
    now = time.time()
    if now - _last_tidy["at"] >= TIDY_EVERY_S:
        _last_tidy["at"] = now
        for rid in ids:
            data = manifest(rid)
            if rid not in keep and (data is None or data["created_at"] < now - KEEP_S):
                shutil.rmtree(_run_dir(rid), ignore_errors=True)
    sizes = {rid: data.get("own_bytes", 0) for rid in ids if (data := manifest(rid)) is not None}
    total = sum(sizes.values())
    for rid in sorted(sizes):
        if total <= QUOTA_BYTES:
            break
        if rid not in keep:
            shutil.rmtree(_run_dir(rid), ignore_errors=True)
            total -= sizes[rid]


def changes(run_id: int, not_before: float) -> dict | None:
    """WB1-3: what this run did in the user's folders, path by path, for Overview's Changes: `made` (absent
    when the folder was saved), `deleted` (gone when the run ended) or `edited`; and whether it was undone.
    None when there is no copy, or the copy is an earlier run's under the same id (`not_before`): the same
    rule as `summary` and a restore, so the list covers exactly the turns an undo can still take back (②Main's
    review of #545: no separate age rule). Only what an undo can put back is listed: changes it could not save
    (`not_saved`) are not. `.git` is left out (it goes back whole); paths are relative to their folder, with
    the folder alongside. HR-2b: a CI file (`run_later.is_ci_file`, run by the CI service after a push) is marked
    `ci: true`. v0.1.66: each path says how sure it is that the run wrote it (`by`, and its `group`: CERTAIN's
    comment), the certain ones first and the new files an undo leaves ("new") last; a run recorded before has none and
    is `legacy` (its list is everything that changed in the folder while it ran). One manifest read; a caller
    runs it off the event loop."""
    from server.services import run_later
    data = manifest(run_id)
    if data is None or data["created_at"] < not_before:
        return None
    out, legacy, done = [], _legacy(data), set(data.get("restored_paths", []))
    for entry in data["roots"]:
        by, groups = entry.get("by") or {}, _groups(entry)
        for rel, state in sorted((entry.get("finished") or {}).items()):
            if _in_git(rel):
                continue
            kind = "made" if state.get("saved") is None else "deleted" if state.get("now") is None else "edited"
            out.append({"folder": entry["path"], "path": rel, "kind": kind,
                        **({"by": by.get(rel, "changed"), "group": groups[rel]} if not legacy else {}),
                        **({"undone": True} if rel in done else {}),         # by an undo that left others
                        **({"ci": True} if run_later.is_ci_file(rel) else {})})
    out.sort(key=lambda one: ("certain", "changed", "new").index(one.get("group", "certain")))      # stable
    return {"paths": out, "undone": bool(data.get("restored_at")), "legacy": legacy}


#: INB7-c3: the tools whose first call in a run saves its folder.
SAVING_TOOLS = ("write_file", "edit_file", "run_command", "move_to_trash")


def not_before(run) -> float:
    """A run's start, as `summary`, `changes` and `state` take it: a copy made before it is an earlier run's."""
    return run.started_at.replace(tzinfo=timezone.utc).timestamp() - 1


def state(run_id: int, not_before: float) -> tuple[str, dict]:
    """How this ended run's copies stand, with `changes` when they can be listed. File reads: off the event loop.
    - `kept`: the paths an undo can still take back, and whether it was undone;
    - `none`: it saved a folder and changed nothing in it;
    - `finishing`: it ended, but how it left a saved folder is not recorded yet (`finish` runs after);
    - `interrupted`: the same, but no process holds it any more (a crash, a quit mid-run), so it never will be;
    - `not_saved`: no folder could be saved (too many files, too little disk, another volume);
    - `missing`: it has no copy, or an earlier run's."""
    data = manifest(run_id)
    if data is None or data["created_at"] < not_before:
        return "missing", {}
    roots = data.get("roots") or []
    if roots and all(entry.get("skipped") for entry in roots):
        return "not_saved", {}
    if any(entry.get("skipped") is None and entry.get("finished") is None for entry in roots):
        # Being finished only while this process holds it; else finish will never run (⓪Plan's re-check of PR 629).
        return ("finishing" if holding(run_id) else "interrupted"), {}
    found = changes(run_id, not_before) or {"paths": [], "undone": False}
    return ("kept" if found["paths"] else "none"), found


def _legacy(data: dict) -> bool:
    """Recorded before v0.1.66: no `by` on a folder it finished. Its undo and its list stay as they were."""
    return any(entry.get("finished") is not None and "by" not in entry for entry in data["roots"])


#: DIFF1: a side larger than this, or with more lines, is not compared (the reader keeps just "Edited").
DIFF_MAX_BYTES = 1024 ** 2
DIFF_MAX_LINES = 20_000


class NoDiff(Exception):
    """Why a path has no line diff: `not_listed` (not a change an undo can still take back), `hidden` (a
    dot-path or a secret-shaped name, which the reader never shows), `too_big`, `not_text`, or `copy_changed`
    (the saved copy no longer has the hash `finish` recorded)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _read_side(base: Path, parts: tuple[str, ...]) -> bytes | None:
    """The file at base/parts, None when there is none. Every folder below `base` and the file itself are
    opened without following a link (②Main's review of PR 553: walking from a trusted base, never from a
    folder a link above it could redirect); a side that is not a regular file is not text. Any other error
    on the way (a folder now a link, unreadable) is a refusal, not a server error."""
    try:
        fd = _open_folder(base, parts[:-1], create=False)
    except FileNotFoundError:
        return None
    except OSError:
        raise NoDiff("not_listed") from None
    from server.services.workspace_paths import goes_by, is_secret_name
    try:
        try:
            handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            return None
        except OSError:                            # a link where the file was, or unreadable
            raise NoDiff("not_text") from None
        with os.fdopen(handle, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise NoDiff("not_text")
            if goes_by(Path(parts[-1]), is_secret_name, f.fileno()):
                raise NoDiff("hidden")
            if st.st_size > DIFF_MAX_BYTES:
                raise NoDiff("too_big")
            data = f.read(DIFF_MAX_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > DIFF_MAX_BYTES:                # grew between the fstat and the read
        raise NoDiff("too_big")
    return data


def _text_lines(data: bytes | None) -> list[str]:
    if data is None:
        return []
    if b"\0" in data:
        raise NoDiff("not_text")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise NoDiff("not_text") from None
    lines = text.splitlines()
    if len(lines) > DIFF_MAX_LINES:
        raise NoDiff("too_big")
    return lines


def diff(run_id: int, not_before: float, folder: str, rel: str, readable: list[Path]) -> dict:
    """DIFF1: one path a run changed, as lines: the saved copy (before the run) against the file now, the
    view Overview's Changes opens. Only a path `changes` lists for the run (same manifest, same
    `not_before` rule: it exists only while the turn can still be undone), never a dot-path or a
    secret-shaped name (file_reader's rule), and only inside one of `readable` (file_reader.roots), the folder
    taken as recorded (resolved) and the file opened by walking from that root with no link followed.
    `lines` is every line with its op (" ", "-", "+") and its old
    and new numbers, so the reader can fold what did not change; `since` is True when the file changed
    after the run ended (the diff is still against the file now). Read only; raises NoDiff. A caller runs
    it off the event loop."""
    from server.services import file_reader
    from server.services.workspace_paths import _contained as _within
    data = manifest(run_id)
    if data is None or data["created_at"] < not_before:
        raise NoDiff("not_listed")
    entry = next((r for r in data["roots"] if r["path"] == folder and r["skipped"] is None), None)
    state = (entry.get("finished") or {}).get(rel) if entry else None
    if state is None or not _contained(rel) or _in_git(rel):
        raise NoDiff("not_listed")
    # The folder as recorded (finish stores roots resolved): absolute, and still itself once resolved, so no
    # link and no `..` above it moved it; then the reader root it lies in, and the way down from there.
    where = Path(folder)
    try:
        if not where.is_absolute() or where.resolve(strict=True) != where:
            raise NoDiff("not_listed")
    except (OSError, RuntimeError):
        raise NoDiff("not_listed") from None
    root = next((r for r in readable if _within(where, r)), None)
    if root is None:
        raise NoDiff("not_listed")
    down = where.relative_to(root)
    if down.parts and not _contained(str(down)):
        raise NoDiff("not_listed")
    if file_reader._hidden(where / rel, root):          # the reader's own rule, so the two stay one
        raise NoDiff("hidden")
    before = None
    if state.get("saved") is not None:
        if not _CLONE_NAME.fullmatch(str(entry.get("clone"))):   # the manifest can be written outside the sandbox
            raise NoDiff("copy_changed")
        before = _read_side(Path(os.path.realpath(_run_dir(run_id))), (entry["clone"], *Path(rel).parts))
        if before is None or hashlib.sha256(before).hexdigest() != state["saved"]:
            raise NoDiff("copy_changed")
    after = _read_side(root, (*down.parts, *Path(rel).parts))
    now = state.get("now")
    since = (hashlib.sha256(after).hexdigest() if after is not None else None) != (now or {}).get("sha256")
    return {"kind": "made" if state.get("saved") is None else "deleted" if now is None else "edited",
            **line_diff(before, after), "since": since}


def line_diff(before: bytes | None, after: bytes | None) -> dict:
    """Two sides as lines with their op (" ", "-", "+") and old and new numbers, and the counts: DIFF1's shape,
    which DIFF2 (git_changes) shares so one reader draws both. None is an absent side. Raises NoDiff."""
    from server.services.workspace_paths import is_key_json
    if is_key_json(before or b"") or is_key_json(after or b""):
        raise NoDiff("hidden")
    old, new = _text_lines(before), _text_lines(after)
    lines: list[list] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            lines += [[" ", i + 1, j1 + k + 1, old[i]] for k, i in enumerate(range(i1, i2))]
            continue
        lines += [["-", i + 1, None, old[i]] for i in range(i1, i2)]
        lines += [["+", None, j + 1, new[j]] for j in range(j1, j2)]
    return {"added": sum(1 for line in lines if line[0] == "+"),
            "removed": sum(1 for line in lines if line[0] == "-"), "lines": lines}


def _unsaved(records: list[dict]) -> dict[str, list[dict]]:
    """What an undo of these runs can't bring back, by why, as (folder, path) rows; names only. `secret`: secret-shaped
    files that changed or were deleted while a run went (never copied). `maybe`: secret-shaped files of a record that
    can't tell whether they did (no `unsure`: an older one, or a run that ended before `finish`). `other`: what couldn't
    be read or copied, and changed or may have. `unreadable`: what couldn't be read when the folder was saved. `gone`
    in a row: deleted (True) or changed, as the newest of the runs left it; absent when its record doesn't tell."""
    found: dict[str, dict[tuple[str, str], None]] = {"secret": {}, "maybe": {}, "other": {}, "unreadable": {}}
    for data in records:
        for entry in data["roots"]:
            if entry["skipped"] is not None:
                continue
            secret, lost = set(entry.get("secret", [])), entry.get("not_saved", [])
            unsure = secret & set(entry["unsure"]) if "unsure" in entry else secret - set(lost)
            for name, rels in (("secret", [rel for rel in lost if rel in secret]), ("maybe", sorted(unsure)),
                               ("other", [rel for rel in lost if rel not in secret]),
                               ("unreadable", entry.get("unreadable", []))):
                found[name].update(dict.fromkeys((entry["path"], rel) for rel in rels))
    for pair in found["secret"]:
        found["maybe"].pop(pair, None)
    gone: dict[tuple[str, str], bool] = {}
    for data in [*records[1:], *records[:1]]:                 # newest first: the turn itself is the first of `records`
        for entry in data["roots"]:
            for rel in entry.get("not_saved", ()) if "gone" in entry else ():
                gone.setdefault((entry["path"], rel), rel in entry["gone"])
    return {name: [{"folder": pair[0], "path": pair[1], **({"gone": gone[pair]} if pair in gone else {})}
                   for pair in pairs] for name, pairs in found.items()}


def _first_undone(data: dict, later: list[tuple[int, dict]]) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """What undoing the later runs does first to files of this one, as (folder, path) pairs: those it takes (what they
    made, and what one that ran at the same time wrote), so they don't stay as this run left them; and those it brings
    back though they aren't there now."""
    taken, back = set(), set()
    for rid, other in later:
        at_once, done = rid in data["overlap"], set(other.get("restored_paths", []))
        for entry in other["roots"]:
            groups = _groups(entry) if entry["skipped"] is None else {}
            for rel, name in groups.items():
                state, pair = entry["finished"][rel], (entry["path"], rel)
                if rel in done or name != "certain" and not _legacy(other):
                    continue
                if at_once or state["saved"] is None:
                    taken.add(pair)
                if state["now"] is None and state["saved"] is not None:
                    back.add(pair)
    return taken, back


#: What the commands of the runs undone just before left as new files, by (folder, path): how each run left it. A saved
#: file of an older run goes back over exactly that (spec 8.8 rule 1), as over what a command of its own run wrote; the
#: version there goes to the Trash and is named before the click (`_over`). Never over anything else: what the user
#: saved between the commands or after a run, what a run that isn't undone in the same click left.
_Later = dict[tuple[str, str], list[dict]]


def _left_by_commands(data: dict, later: _Later) -> None:
    """Adds this run's to `later`."""
    for entry in data["roots"]:
        for rel in entry.get("in_command", ()) if entry["skipped"] is None else ():
            later.setdefault((entry["path"], rel), []).append(entry["finished"][rel]["now"])


def _over(records: list[dict], add: set[tuple[str, str]]) -> dict[tuple[str, str], int]:
    """The saved files whose going back moves a version to the Trash that a later one of these runs' commands left, as
    (folder, path): which of `records` puts it back. Follows the undo, newest run first, with `add` ticked; a file is
    known here by size and time, or by content once a run has put it back."""
    made = {(entry["path"], rel) for data in records[1:] for entry in data["roots"]
            for rel in entry.get("in_command", ())}
    later, here, found = {}, {}, {}
    for n in [*range(1, len(records)), 0] if made else ():
        data, done = records[n], set(records[n].get("restored_paths", []))
        for entry in data["roots"]:
            if entry["skipped"] is not None:
                continue
            chosen = _selected(data, entry, [], add)
            for rel, state in entry["finished"].items() if entry["finished"] else ():
                pair = (entry["path"], rel)
                if pair not in made or rel in done or chosen is not None and rel not in chosen:
                    continue
                if pair in here:
                    def same(one): return (one["sha256"] if one else None) == here[pair]
                else:
                    st = _stat(os.path.join(*pair))
                    def same(one, st=st):
                        return (st and (st.st_size, st.st_mtime_ns)) == (one and (one["size"], one["mtime_ns"]))
                if same(state["now"]):
                    here[pair] = state["saved"]
                elif state["saved"] is not None and any(same(one) for one in later.get(pair, ())):
                    found[pair], here[pair] = n, state["saved"]
        _left_by_commands(data, later)
    return found


def _kept(records: list[dict], back: set[tuple[str, str]]) -> dict[str, list[dict]]:
    """What the sheet says by name, as {folder, path, from}. The files that weren't saved and have another name now,
    which an undo leaves: `renamed`, unchanged, and `maybe`, changed as well. `over`: the saved files it puts back whose
    version now isn't only the file tools' (`_finish_root`, `_over`), so somebody else's words go to the Trash: `later`
    when a later run's undo does it whatever is ticked, `waits` when it is done only once the user ticks a box: its own
    path's, or `tick`'s. `back`: those that aren't there now and will be (`_first_undone`)."""
    found: dict[str, dict[tuple, dict]] = {"renamed": {}, "maybe": {}, "over": {}}
    boxes = {(entry["path"], ".git" if _in_git(rel) else rel) for entry in records[0]["roots"]
             for rel, name in _groups(entry).items() if name == "changed"}
    without, ticked = _over(records, set()), _over(records, boxes)
    chosen = [(entry, _selected(data, entry, [], boxes)) for data in records[1:] for entry in data["roots"]
              if entry["skipped"] is None]
    back_ticked = {(entry["path"], rel) for entry, rels in chosen for rel, state in (entry["finished"] or {}).items()
                   if state["now"] is None and (rels is None or rel in rels)}
    for n, data in enumerate(records):
        done = set(data.get("restored_paths", []))
        for entry in data["roots"]:
            if entry["skipped"] is not None:
                continue
            for one in entry.get("held", ()):
                pair = entry["path"], one["path"]
                if pair in back or os.path.lexists(os.path.join(*pair)):     # else renamed back, or deleted
                    found["renamed" if one["renamed"] else "maybe"][pair] = {
                        "folder": pair[0], "path": pair[1], "from": one["from"]}
            now, once = (_selected(data, entry, [], add) for add in ([], boxes))
            rows = {one["path"]: one["from"] for one in entry.get("over", ()) if one["path"] not in done}
            for rel in dict.fromkeys([*rows, *(rel for folder, rel in ticked if folder == entry["path"])]):
                pair = entry["path"], rel
                there = rel in rows and (pair in back or os.path.lexists(os.path.join(*pair)))
                if there and (now is None or rel in now) or without.get(pair) == n:
                    how = {"later": True} if n else {}
                elif (there or rel in rows and pair in back_ticked) and (once is None or rel in once) \
                        or ticked.get(pair) == n:
                    unit = next((_unit_paths(one) for one in entry.get("units") or () if rel in _unit_paths(one)), [])
                    tick = next((one for one in [rel, *unit] if (pair[0], one) in boxes), rel)
                    how = {"waits": True, **({"tick": tick} if tick != rel else {})}
                else:
                    continue
                if pair not in found["over"] or "later" in how or "waits" in found["over"][pair]:
                    found["over"][pair] = {"folder": pair[0], "path": rel, "from": rows.get(rel), **how}
    return {name: list(rows.values()) for name, rows in found.items()}


def _wrote_in(data: dict, entry: dict) -> bool:
    """Whether the run wrote into a folder that wasn't saved, as far as its record tells: a file tool's write there, or
    a command run in it that may write (`_read_command`)."""
    root = Path(entry["path"])
    return bool(entry.get("claimed")) or any(
        one.get("may_write") and Path(one["cwd"]).is_relative_to(root) for one in data.get("commands", []))


def summary(run_id: int, not_before: float, full: bool = False) -> dict:
    """What GET /runs/{id}/checkpoint answers. A copy made before `not_before` (the run's start) is an
    earlier run's under the same id, so it is not this run's.
    D1 (2026-12-12): `changed`/`created` count what "Undo this turn" puts back by default: the certain paths (CERTAIN's
    comment; a legacy run, everything). `listed` names the paths by group, at most SHOWN rows of each unless `full`
    (the box's "and N more" asks for all), with `counts` (rows); a change of several paths is one row with its `unit`,
    `.git` one row per folder, a large new folder one row (`dir/`, `count`: `_trees`).
    Paths an earlier undo of this run put back are none of these (`partly`). A legacy run lists none.
    `listed["new"]` are the new files that stay, which can't be ticked (`_groups`).
    `unsaved` names what the undo can't bring back (`_unsaved`), the later runs' that go back with it too; cut and
    counted (`unsaved_counts`) as `listed` is; `kept` what else it says by name (`_kept`), without those that wait in
    its counts.
    `saved`: whether any folder was; without one there are no files to undo."""
    data = manifest(run_id)
    if data is None or data["created_at"] < not_before:
        return {"exists": False}
    roots, legacy = data["roots"], _legacy(data)
    left, done = [], set(data.get("restored_paths", []))
    listed: dict[str, list] = {"certain": [], "changed": [], "new": []}
    saved = {entry["path"] for entry in roots if entry["skipped"] is None}
    later = [] if data.get("restored_at") else _later(run_id, saved)
    taken, back = _first_undone(data, later)
    for index, entry in enumerate(roots):
        by, groups = entry.get("by") or {}, _groups(entry)
        unit_of = {rel: (f"{index}:{n}", _unit_kind(unit)) for n, unit in enumerate(entry.get("units") or ())
                   if _unit_kind(unit) == "repository" or not any(groups.get(rel) == "new" for rel in _unit_paths(unit))
                   for rel in _unit_paths(unit)}
        # Not listed as left when a later run's undo takes it first (`undoLaterRuns` says that those go back).
        gone = {rel for folder, rel in taken if folder == entry["path"] and groups.get(rel) in ("changed", "new")}
        trees, trees_shown = _trees(entry, groups, done | gone) if not legacy else {}, set()
        git_shown = False
        for rel, one in sorted((entry["finished"] or {}).items()):
            if rel in done or _in_git(rel) and ".git" in done:
                continue
            if legacy or groups.get(rel) == "certain":
                left.append(one)
            if legacy or rel in gone or _in_git(rel) and git_shown:
                continue
            if rel in trees:
                top, name, count = trees[rel]
                if (top, name) not in trees_shown:
                    trees_shown.add((top, name))
                    listed[name].append({"folder": entry["path"], "path": top, "kind": "made",
                                         "by": by.get(rel, "changed"), "count": count})
                continue
            git_shown = git_shown or _in_git(rel)
            kind = "made" if one["saved"] is None else "deleted" if one["now"] is None else "edited"
            listed[groups.get(rel, "changed")].append({
                "folder": entry["path"], "path": ".git" if _in_git(rel) else rel, "kind": kind, "by": by.get(rel, "changed"),
                **({"unit": unit_of[rel][0], "unit_kind": unit_of[rel][1]} if rel in unit_of else {})})
    records = [data, *(other for _, other in later)]
    unsaved, kept = _unsaved(records), _kept(records, back)
    boxes = {(row["folder"], row["path"]) for row in listed["changed"][:SHOWN]}
    return {
        "exists": True,
        "saved": bool(saved),
        "legacy": legacy,
        "partly": bool(data.get("partly_restored_at")) and not data.get("restored_at"),
        "listed": {name: rows if full else rows[:SHOWN] for name, rows in listed.items()},
        "counts": {name: len(rows) for name, rows in listed.items()},
        "changed": sum(1 for one in left if one["saved"] is not None),
        "created": sum(1 for one in left if one["saved"] is None),
        "skipped": [{"path": entry["path"], "reason": entry["skipped"], "wrote": _wrote_in(data, entry)}
                    for entry in roots if entry["skipped"]],
        "excluded": sorted({name for entry in roots for name in entry["excluded"]}),
        "unsaved": {name: rows if full else rows[:SHOWN] for name, rows in unsaved.items()},
        "unsaved_counts": {name: len(rows) for name, rows in unsaved.items()},
        # Those that wait come with their boxes, so that each is named once its box is ticked.
        "kept": {name: rows if full else [*[one for one in rows if "waits" not in one][:SHOWN], *(
            one for one in rows if "waits" in one and (one["folder"], one.get("tick", one["path"])) in boxes)]
                 for name, rows in kept.items()},
        "kept_counts": {name: sum(not one.get("waits") for one in rows) for name, rows in kept.items()},
        "overlap": data["overlap"],
        "later": [rid for rid, _ in later],
        # #1258: how many of them ran in another conversation (a scheduled task's included), which the sheet names. A run
        # with no conversation recorded isn't known to share this one, so it counts as elsewhere (#1317 review P3).
        "later_elsewhere": sum(1 for _, other in later if other.get("conversation_id") is None
                               or other.get("conversation_id") != data.get("conversation_id")),
        "running": run_id in _live,
        "restored_at": data.get("restored_at"),
        "expires_at": datetime.fromtimestamp(data["created_at"] + KEEP_S, timezone.utc)
                      .replace(tzinfo=None).isoformat(),
    }

# ── Putting files back (C2) ───────────────────────────────────────────────────────────────────────

class Refused(Exception):
    """`code`: none (nothing saved), already (put back before), running (`runs` are changing the
    folder now), commands (a command of `runs` still runs, so what it changes isn't recorded yet: v0.1.69),
    not_finished (`runs` ended without `finish`: how they left the folder is unknown), not_listed (a `dir/` that is
    not one of this run's folder rows, `_rows_to_paths`; a path an undo never takes away, `_closed`), moved (a link leads
    away from where a folder was saved, `_there`)."""

    def __init__(self, code: str, runs: list[int] | None = None) -> None:
        super().__init__(code)
        self.code, self.runs = code, runs or []


_restoring = threading.Lock()
# macOS 11+: no segment of the path may be a link at the open; elsewhere the last one (the folders are
# opened one by one below). As file_tools._NOFOLLOW.
_NOFOLLOW = getattr(os, "O_NOFOLLOW_ANY", 0) or os.O_NOFOLLOW


async def restore_files(run_id: int, keep: list[tuple[str, str]] | None = None,
                        add: list[tuple[str, str]] | None = None, *, every: bool = False) -> dict:
    """Put the folders saved for `run_id` back as they were before it, the later runs that changed
    them first, newest first. Path by path, only what is still as its run left it. Raises Refused.
    D1 (2026-12-12): by default only what the run certainly wrote (CERTAIN's comment); `keep` are the (folder, path)
    pairs of those the user unticked, `add` the other paths the user ticked (`.git` for the repository, `dir/` for a
    large new folder's row: only this run's, in that group, else Refused("not_listed")), each taking its whole unit;
    `every` takes everything that can be ticked. A path an undo never takes away (`_closed`) is refused in `add`, whoever
    asks: Refused("not_listed"), before anything changes. A caller with no selection (an older client, the iPhone, a
    script) gets the default. Later runs go back by the same default, plus the paths in `add`. A run recorded before
    v0.1.66 (`_legacy`, no labels) always goes back whole. The version a put-back replaces goes to the Trash first."""
    return await asyncio.to_thread(_restore_sync, int(run_id), list(keep or ()), list(add or ()), every)


async def check_restore(run_id: int, *, commands: bool = True) -> None:
    """Raise Refused when `restore_files` would refuse now (S3b's "both" checks before it changes anything). Without
    `commands`: whatever still runs of those runs, for a caller that stops it next."""
    await asyncio.to_thread(_check_sync, int(run_id), commands)


def _check_sync(run_id: int, commands: bool) -> None:
    with _restoring:
        _chain(run_id, commands)


def undone_with(run_id: int) -> list[int]:
    """This run and the later ones whose files go back with its own."""
    data = manifest(run_id)
    roots = {e["path"] for e in data["roots"] if e["skipped"] is None} if data else set()
    return [run_id, *(rid for rid, _ in _later(run_id, roots))]


def _chain(run_id: int, commands: bool = True) -> list[tuple[int, dict]]:
    """The runs to put back, newest first, after the checks a restore makes. Raises Refused."""
    data = manifest(run_id) if run_id not in _live else None
    roots = {e["path"] for e in data["roots"] if e["skipped"] is None} if data else set()
    running = sorted({r for root in roots for r in _touching.get(root, set())} | ({run_id} & _live))
    if running:
        raise Refused("running", running)
    if not roots:
        raise Refused("none")
    if data.get("restored_at"):
        raise Refused("already")
    chain = _later(run_id, roots) + [(run_id, data)]
    if commands and (going := [rid for rid, _ in chain if rid in _open]):
        raise Refused("commands", going)
    unfinished = [rid for rid, d in chain if any(e["skipped"] is None and e["finished"] is None
                                                for e in d["roots"])]
    if unfinished:
        raise Refused("not_finished", unfinished)
    for path in {e["path"] for _, d in chain for e in d["roots"] if e["skipped"] is None
                 and (e["finished"] or e["folders_removed"] or e["folders_made"])}:
        _there(path)                    # every folder with something to undo, before anything changes in one
    return chain


def _held(folder: Path, search: bool = False) -> int:
    """The one way into a folder recorded by its real path: opened with no link in any part of the path, and where the open
    folder is now is that path. `search`: for search only when it can't be read. OSError otherwise."""
    from server.services import delete_to_trash, root_pin
    from server.services.workspace_paths import fd_path
    fd = delete_to_trash._open_held(folder) if search else root_pin.open_folder(str(folder))
    if (now := fd_path(fd)) is None or _spelled(now) != _spelled(folder):
        os.close(fd)
        raise OSError(errno.ESTALE, "the folder isn't where it was", str(folder))
    return fd


def _spelled(path: Path) -> str:
    """One spelling for what a Mac's disk takes as the same path: case, Unicode form, and the data volume's own name."""
    text = unicodedata.normalize("NFD", unicodedata.normalize("NFD", str(path)).casefold())
    return text.removeprefix("/system/volumes/data") or "/"


def _there(path: str) -> None:
    """Refused("moved") when a link leads away from a recorded path (`_held`). Not when no folder is there, or none that can
    be opened: what is done in it then fails by itself."""
    try:
        os.close(_held(Path(path), search=True))
    except (FileNotFoundError, PermissionError):
        pass
    except OSError:
        raise Refused("moved") from None


def _restore_sync(run_id: int, keep: list[tuple[str, str]] | None = None, add: list[tuple[str, str]] | None = None,
                  every: bool = False) -> dict:
    with _restoring:
        chain = _chain(run_id)
        data = chain[-1][1]
        keep, add = _rows_to_paths(data, keep or [], "certain"), _rows_to_paths(data, add or [], "changed")
        # One that this run's list offers may be asked for, though a later run has it as a new file: it is left there.
        offered = {(e["path"], ".git" if _in_git(rel) else rel) for e in data["roots"] if e["skipped"] is None
                   for rel, name in _groups(e).items() if name != "new"}
        asked = [pair for pair in add if pair not in offered]
        if asked and any(_closed(one, asked) for _, one in chain):
            raise Refused("not_listed")
        # Later runs: their own default (D1), plus the exact paths the user ticked here; what the user unticked here is
        # this run's only: a later run's own write to it is undone first, so the path ends as this turn left it (the
        # box says so: `undoLaterRuns`).
        runs, later = [], {}
        for rid, one in chain:
            runs.append(_restore_run(rid, one, keep if rid == run_id else [], add, every, later))
            _left_by_commands(one, later)
        return {"run_id": run_id, "later": [rid for rid, _ in chain[:-1]], "runs": runs}


def _closed(data: dict, asked: list[tuple[str, str]]) -> bool:
    """Whether `asked` names a path this run's undo never takes away, whoever asks: a new file that the file tools
    didn't leave as it is, or a file that wasn't saved under another name (`held`). Not for a legacy run, which has no
    groups and goes back whole."""
    if _legacy(data):
        return False
    for entry in (e for e in data["roots"] if e["skipped"] is None):
        rels = {rel for folder, rel in asked if Path(folder) == Path(entry["path"])}
        if rels and (any(name == "new" and (".git" if _in_git(path) else path) in rels
                         for path, name in _groups(entry).items())
                     or any(one["path"] in rels for one in entry.get("held", ()))):
            return True
    return False


def _rows_to_paths(data: dict, pairs: list[tuple[str, str]], name: str) -> list[tuple[str, str]]:
    """The (folder, path) pairs with each `dir/` (a large new folder's row, `_trees`) replaced by the exact paths of that
    row of this run in that group (`keep` names certain rows, `add` changed ones). A `dir/` that is not such a row (any
    other prefix an API client sends, a folder that existed before, a row of the other group) is refused: Refused
    ("not_listed") before anything changes. A legacy run has no rows."""
    done = set(data.get("restored_paths", []))
    out = []
    for folder, rel in pairs:
        if not (isinstance(rel, str) and rel.endswith("/")):
            out.append((folder, rel))
            continue
        entry = _entry(data, Path(folder)) if not _legacy(data) and isinstance(folder, str) else None
        found = []
        if entry is not None and entry.get("skipped") is None:
            trees = _trees(entry, _groups(entry), done)
            found = sorted(path for path, (top, group_name, _) in trees.items() if top == rel and group_name == name)
        if not found:
            raise Refused("not_listed")
        out.extend((folder, path) for path in found)
    return out


def _selected(data: dict, entry: dict, keep: list[tuple[str, str]], add: Collection[tuple[str, str]] | None = None,
              every: bool = False) -> set[str] | None:
    """The paths of this folder to put back; None for all of them (everything selected, or a run from before v0.1.66).
    D1: the certain ones (`_groups`), or with `every` all that can be ticked, never a "new" one; minus the `keep` pairs
    among them, plus the `add` pairs among the rest. A pair names an exact path or `.git` (the repository; `dir/` rows
    are exact paths by now, `_rows_to_paths`); a unit (a move, `.git`) goes whole either way."""
    finished = entry.get("finished") or {}
    if _legacy(data):
        return None
    groups = _groups(entry)
    open_to_ticks = {rel for rel, name in groups.items() if name != "new"}
    default = open_to_ticks if every else {rel for rel, name in groups.items() if name == "certain"}

    def named(pairs, among: set[str]) -> set[str]:
        names = {rel for folder, rel in pairs or () if folder == entry["path"] and isinstance(rel, str) and rel}
        hit = {rel for rel in among if rel in names or _in_git(rel) and ".git" in names}
        for unit in entry.get("units") or ():
            if hit & set(_unit_paths(unit)):
                hit |= set(_unit_paths(unit)) & among
        return hit
    chosen = (default | named(add, open_to_ticks - default)) - named(keep, default)
    return None if chosen == set(finished) else chosen


def _unit_paths(unit) -> list[str]:
    return list(unit.get("paths") or ()) if isinstance(unit, dict) else list(unit)


def _unit_kind(unit) -> str:
    if isinstance(unit, dict):
        return str(unit.get("kind"))
    return "repository" if any(_in_git(rel) for rel in unit) else "move"


def _later(run_id: int, roots: set[str]) -> list[tuple[int, dict]]:
    """Runs after `run_id` with a copy of one of `roots` not put back yet, newest first."""
    found = []
    for path in root_dir().iterdir() if root_dir().is_dir() else ():
        other = manifest(int(path.name)) if path.name.isdigit() and int(path.name) > run_id else None
        if other and not other.get("restored_at") \
                and roots & {e["path"] for e in other["roots"] if e["skipped"] is None}:
            found.append((int(path.name), other))
    return sorted(found, key=lambda pair: pair[0], reverse=True)


def _restore_run(run_id: int, data: dict, keep: list[tuple[str, str]] | None = None,
                 add: list[tuple[str, str]] | None = None, every: bool = False, later: _Later | None = None) -> dict:
    # `left`: what this undo did not select (D1: not certain and not ticked, or unticked), left as it is. `replaced`: the paths whose version a put-back replaced;
    # `trash`: every version this undo moved to the Trash (a replaced one, a made file, `.git`), by its name there.
    # `gone`: those of `not_saved` that the run deleted. `again`: the saved files that couldn't go back because
    # something else is there now; their text is only in this run's copy, so the run stays undoable for them.
    # `held`: what it left because it is, or may be, the only copy of a file that wasn't saved (`_origin`); `only_copy`:
    # what it moved to the Trash that may be one, by its name there, since a saved file goes back in its place.
    # `unconfirmed` (#1161): a failed path that did move to the Trash, where what is under that name now isn't the item
    # checked before the move; nothing was moved back, and that path's undo went no further. `no_trash` (#1161, the
    # user's "A"): failed paths on a disk with no Trash Arslan can use (a network share, exFAT, FAT); never copied.
    out = {"run_id": run_id, "restored": [], "trashed": [], "user_changed": [], "failed": [], "not_saved": [],
           "left": [], "replaced": [], "in_trash": {}, "unconfirmed": {}, "no_trash": [], "trash": {}, "kept_whole": [],
           "gone": [], "held": [], "only_copy": {}, "again": [], "git": None}
    done = set(data.get("restored_paths", []))       # put back by an earlier try that had failures
    more = False                                     # whether another try could still undo something this one left
    for entry in data["roots"]:
        if entry["skipped"] is None:
            had, changed = len(out["left"]), len(out["user_changed"])
            whole = len(out["kept_whole"])
            _restore_root(run_id, entry, out, done, _selected(data, entry, keep or [], add, every), later or {})
            closed = {".git" if _in_git(rel) else rel for rel, name in _groups(entry).items() if name == "new"}
            stuck = [rel for rel in dict.fromkeys([*out["user_changed"][changed:], *(
                rel for unit in out["kept_whole"][whole:] for rel in unit["paths"])])
                if (entry["finished"].get(rel) or {}).get("saved") is not None]
            entry["stuck"] = sorted({*entry.get("stuck", ()), *stuck})
            out["again"].extend(rel for rel in stuck if rel in out["user_changed"][changed:])
            more |= bool(set(out["left"][had:]) - closed) or bool(stuck)
    more |= out["git"] == "kept"
    done |= set(out["restored"]) | set(out["trashed"]) | ({".git"} if out["git"] in ("restored", "trashed") else set())
    data["restored_paths"], data["restore"] = sorted(done), out
    # A try with failures can be tried again for what failed (⓪Plan's review); a whole one cannot. v0.1.66 (audit P2):
    # one that left paths (unticked) stays undoable for them, path by path, each still checked
    # against how the run left it; it is undone (`restored_at`) once nothing is left but new files no undo takes away,
    # and no saved file is `stuck`, the repository included.
    # #1186 review: a `.git` that couldn't be put back is a failure too, so the run stays undoable for it
    failed = out["failed"] or out["git"] == "failed"
    data["restore_failed_at" if failed else "partly_restored_at" if more else "restored_at"] = time.time()
    _save(run_id, data)
    return out


def _root_ok(root: Path) -> bool:
    """A folder the manifest names: absolute, not Arslan's data folder, not a protected path."""
    from server import config
    from server.services import command_sandbox
    data = config.data_dir().resolve()
    return root.is_absolute() and not (root == data or data in root.parents) \
        and not command_sandbox.in_a_restore(root) and not any(root == p or p in root.parents for p in _protected())


def _restore_root(run_id: int, entry: dict, out: dict, done: set[str], selected: set[str] | None,
                  later: _Later) -> None:
    from server.services import delete_to_trash
    root, finished = Path(entry["path"]), entry["finished"]

    def as_left(rel: str) -> bool:
        """Still as the run left it. A saved file goes back over what a later run's command left there too (`_Later`),
        and where an earlier try met something else and nothing is now: that replaces nothing."""
        now, left = _fingerprint(root / rel), entry["finished"][rel]
        return now == left["now"] or left["saved"] is not None and (
            now in later.get((entry["path"], rel), ()) or now is None and rel in entry.get("stuck", ()))
    if selected is not None:          # D1: what this undo didn't select stays
        out["left"].extend(rel for rel in finished if rel not in selected and rel not in done and not _in_git(rel))
        if ".git" not in done and any(_in_git(rel) and rel not in selected for rel in finished):
            out["left"].append(".git")
        finished = {rel: left for rel, left in finished.items() if rel in selected}
    out["not_saved"].extend(entry.get("not_saved", []))
    out["gone"].extend(entry.get("gone", []))
    out["held"].extend(one for one in entry.get("held", []) if os.path.lexists(root / one["path"]))
    only = {one["path"]: one["from"] for one in entry.get("over", ()) if one["from"] is not None}
    if not _CLONE_NAME.fullmatch(str(entry.get("clone"))) or not _root_ok(root):
        out["failed"].extend(rel for rel in finished if rel not in done)     # a manifest not as saved
        return
    clone = _run_dir(run_id) / entry["clone"]
    marked = frozenset(entry.get("marked", []))
    for unit in entry.get("units") or ():
        members = [rel for rel in _unit_paths(unit) if rel in finished and rel not in done]
        if not members or all(_in_git(rel) for rel in members):
            continue                  # `.git` alone has its own whole-or-nothing check (_restore_git: "kept")
        # Both sides, before any member is touched: each live file still as the run left it, each saved copy still
        # what `finish` hashed, `.git` still as the run left it. Any miss: none of it goes back, never half a change.
        # One that can't be read (`unread`) can't be told: `failed`, and the others stay with it.
        moved_on, unread = [], set()
        for rel in members:
            try:
                if not _in_git(rel) and not as_left(rel):
                    moved_on.append(rel)
            except OSError:
                unread.add(rel)
                out["failed"].append(rel)
        copy_changed = [rel for rel in members if not _in_git(rel) and not _copy_as_saved(clone, rel, finished[rel])]
        if any(_in_git(rel) for rel in members):
            try:
                if not _git_as_left(root, clone, entry["finished"], _never_copied_in_git(entry)):
                    moved_on.append(".git")
            except OSError:
                unread.update(rel for rel in members if _in_git(rel))
                out["git"] = "failed"
        if moved_on or copy_changed or unread:
            out["kept_whole"].append({"paths": sorted(set(members) - unread), "changed_since": sorted(moved_on),
                                      "copy_changed": sorted(copy_changed)})
            out["user_changed"].extend(rel for rel in moved_on if rel != ".git")
            finished = {rel: left for rel, left in finished.items() if rel not in members}
    for rel in entry["folders_removed"]:
        # v0.1.66: a removed folder comes back only above a path being put back (all of them for a whole undo).
        # One the delete tool moved, empty or holding empty ones, comes back with this turn's default too.
        if selected is not None and not any(path.startswith(rel + "/") for path in finished) \
                and not _under(rel, entry.get("trashed", [])):
            continue
        if _contained(rel) and not _left_out(Path(rel).parts, root, marked, clone):
            with contextlib.suppress(OSError):
                os.close(_open_folder(root, Path(rel).parts))
    for rel, left in finished.items():
        if rel in done or _in_git(rel):
            continue
        if not _contained(rel):
            out["failed"].append(rel)
            continue
        # Never into a folder the copy left out, unless write_file saved that file on its own (M3 #8):
        # `finish` lists none, so one here comes from a manifest written since; the folder is left as it is.
        if rel not in entry["written"] and _left_out(Path(rel).parts[:-1], root, marked, clone):
            out["not_saved"].append(rel)
            continue
        try:
            if not as_left(rel):
                out["user_changed"].append(rel)
            elif left["saved"] is None:
                out["trash"][rel] = _trash_inside(root, rel).name
                out["trashed"].append(rel)
            else:
                if (moved := _put_back(root, rel, clone / rel, left["saved"])) is not None:
                    out["replaced"].append(rel)
                    out["trash"][rel] = moved.name
                    if rel in only:
                        out["only_copy"][moved.name] = only[rel]
                out["restored"].append(rel)
        except (OSError, ValueError) as exc:
            out["failed"].append(rel)
            if isinstance(exc, _LeftInTrash):
                out["in_trash"][rel] = exc.where
            elif isinstance(exc, delete_to_trash.Unconfirmed):
                out["unconfirmed"][rel] = str(exc.where)
            elif isinstance(exc, delete_to_trash.NoTrash):     # #1161: the user's "A": undo fails there, no copy
                out["no_trash"].append(rel)
    for rel in sorted(entry["folders_made"], reverse=True):  # deepest first, and only when empty
        if not _contained(rel) or _left_out(Path(rel).parts, root, marked, clone):
            continue
        with contextlib.suppress(OSError):
            fd = _open_folder(root, Path(rel).parts[:-1], create=False)
            try:
                os.rmdir(Path(rel).name, dir_fd=fd)
            finally:
                os.close(fd)
    if os.path.isfile(root / ".git") and not os.path.islink(root / ".git"):
        out["git"] = "outside"     # a worktree's or submodule's pointer: its repository, commits too, is elsewhere
    elif ".git" not in done and any(_in_git(rel) for rel in finished):
        try:
            out["git"] = _restore_git(root, clone, entry, out)
        except OSError as exc:
            out["git"] = "failed"
            if ".git" in out["trash"]:          # #1186 review: it went to the Trash, and the sheet says under what name
                out["in_trash"][".git"] = out["trash"][".git"]
            if isinstance(exc, delete_to_trash.Unconfirmed):      # #1161: the saved `.git` is not moved in
                out["unconfirmed"][".git"] = str(exc.where)
            elif isinstance(exc, delete_to_trash.NoTrash):
                out["no_trash"].append(".git")


def _copy_as_saved(clone: Path, rel: str, left: dict) -> bool:
    """The saved copy of `rel` still has the hash `finish` recorded (or there is none to have)."""
    if left.get("saved") is None:
        return True
    try:
        return _contained(rel) and _sha256(clone / rel) == left["saved"]
    except OSError:
        return False


def _open_folder(root: Path, parts: tuple[str, ...], create: bool = True) -> int:
    """A descriptor for root/parts, `root` by its real path (`_held`), each folder below it made where missing and opened
    without following a link."""
    fd = _held(root)
    try:
        for part in parts:
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, dir_fd=fd)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def _put_back(root: Path, rel: str, src: Path, saved: str) -> Path | None:
    """The saved copy back at `rel`: its bytes, mode and mtime, into a temp file in the opened folder,
    then os.replace (a link there is replaced, not followed; a hard link's other name keeps its content,
    as F4b). Raises ValueError when the copy no longer has the hash `finish` recorded (Q3).
    v0.1.66: what is at `rel` first goes to the Trash (`_trash_inside`), so an undo never destroys the version it
    replaces, whoever wrote it. Where it went, when there was one."""
    if not _contained(rel):
        raise ValueError(f"not a path inside the folder: {rel}")
    parts = Path(rel).parts
    folder = _open_folder(root, parts[:-1])
    tmp = f".{parts[-1].encode()[:200].decode(errors='ignore')}.{secrets.token_hex(4)}.undo"
    try:
        with os.fdopen(os.open(src, os.O_RDONLY | _NOFOLLOW), "rb") as source:
            st = os.fstat(source.fileno())
            digest = hashlib.sha256()
            out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
            try:
                with os.fdopen(out, "wb") as target:
                    for block in iter(lambda: source.read(1 << 20), b""):
                        digest.update(block)
                        target.write(block)
                    target.flush()
                    os.fchmod(target.fileno(), stat.S_IMODE(st.st_mode))
                    os.utime(target.fileno(), ns=(st.st_atime_ns, st.st_mtime_ns))
                if digest.hexdigest() != saved:
                    raise ValueError(f"the saved copy of {rel} was changed")
                try:
                    os.lstat(parts[-1], dir_fd=folder)
                    replaced = True
                except FileNotFoundError:
                    replaced = False
                # The Trash move goes by path, the replace by the opened folder: the same folder before and after
                # (#1094 review), so the version moved away is the one this replace takes the place of.
                same = os.fstat(folder)
                # #1161: an `Unconfirmed` move raises here, before the replace: that path's undo stops (fails closed)
                trashed = _trash_inside(root, rel, folder) if replaced and _same_folder(root / rel, same) else None
                if replaced and (trashed is None or not _same_folder(root / rel, same)):
                    if trashed is not None:     # #1161: never moved back; said where it is
                        raise _LeftInTrash(rel, str(trashed))
                    raise OSError(errno.ESTALE, "the folder changed during the undo", rel)
                try:
                    os.replace(tmp, parts[-1], src_dir_fd=folder, dst_dir_fd=folder)
                except OSError:
                    if trashed is not None:     # #1161: the version it would have replaced stays in the Trash
                        raise _LeftInTrash(rel, str(trashed)) from None
                    raise
                return trashed
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp, dir_fd=folder)
                raise
    finally:
        os.close(folder)


class _LeftInTrash(OSError):
    """A put-back moved the version at its path to the Trash and then couldn't replace it (the replace failed, or the
    folder changed): `where` is where that version is now (said on the undo's failure line). #1161: it is never moved
    back, since a rename out of the Trash by name moves whatever is there now; restoring it is the user's."""

    def __init__(self, rel: str, where: str) -> None:
        super().__init__(errno.EIO, "left in the Trash", rel)
        self.where = where


#: A name in the Trash stays under the file system's 255 bytes: a long one is cut and given a short hash (#1094 review).
_TRASH_NAME_MAX = 200


def _same_folder(path: Path, opened: os.stat_result) -> bool:
    try:
        now = os.lstat(path.parent)
    except OSError:
        return False
    return (now.st_dev, now.st_ino) == (opened.st_dev, opened.st_ino)


def _trash_name(name: str) -> str:
    whole = f"Arslan undo {name}"
    raw = whole.encode()
    if len(raw) <= _TRASH_NAME_MAX:
        return whole
    return raw[:_TRASH_NAME_MAX - 12].decode(errors="ignore") + f"… {hashlib.sha256(raw).hexdigest()[:8]}"


def _trash_inside(root: Path, rel: str, held: int | None = None) -> Path:
    """To the Trash (moved, never deleted), only when no folder of the path is a link. Where it went; OSError when
    nothing was moved (never a quiet success). #1158 review: through its folder, opened with no link in any component
    of its path (`_held`, for search only when it can't be read), and decided and moved there (`delete_to_trash.into_trash`), so a folder
    swapped for a link after a check can't change what moves: never Arslan's data, nor a folder that holds it. On
    another disk, that disk's Trash. #1161: one rename; `delete_to_trash.Unconfirmed` when what is in the Trash under
    that name now isn't what was checked (nothing is moved back). `held` (#1161 review): the caller's own descriptor on
    the folder, used instead of opening it again by path (`_put_back`: the folder it replaces in is the folder it moves
    from, so a folder swapped away and back between two checks changes nothing); the caller closes it."""
    if not _contained(rel):
        raise ValueError(f"not a path inside the folder: {rel}")
    from server.services import delete_to_trash
    parts = Path(rel).parts
    if held is not None:
        folder = held
    else:
        try:        # no link in any component, the work folder's own path included; for search only when it can't be
            # read (a folder that can be written but not read, 0o300, as beta.1 allowed)
            folder = _held(Path(root, *parts[:-1]), search=True)
        except OSError as exc:
            if exc.errno == errno.ELOOP or isinstance(exc, NotADirectoryError):
                raise OSError(errno.ELOOP, "a folder of the path is a link", rel) from None
            raise
    try:
        try:
            os.lstat(parts[-1], dir_fd=folder)
        except FileNotFoundError:
            raise FileNotFoundError(errno.ENOENT, "nothing to move to the Trash", rel) from None
        base = _trash_name(parts[-1])
        return delete_to_trash.into_trash(folder, parts[-1],
                                          (base if n == 1 else f"{base} {n}" for n in range(1, 10_000)))
    finally:
        if held is None:
            os.close(folder)


def _git_hashes(git: Path) -> dict | None:
    """sha256 of every file of a `.git` but its objects; None when it holds a link or a special file."""
    odd: list[str] = []
    hashes = {f".git/{rel}": _sha256(path) for rel, path, _ in _walk(git, [], set(), odd, git=True)
              if not rel.startswith("objects/")}
    return None if odd else hashes


# #1259: `.git/index` as git reads it, without the stat data it caches. A read-only git command (`git status`, `git diff`)
# rewrites the index when a file's cached stat no longer matches, with every entry the same; that is no change of the
# turn, so it is neither listed nor put back. Claude Code's rewind restores only its own file edits and never `.git`;
# Arslan keeps undoing a turn's real repository changes (`git add`, a commit), so only the refresh is told apart here.
def _index_entries(data: bytes) -> list[tuple] | None:
    """Each entry's (path, mode, object id, flags without the name length, extended flags), in order; None when
    `data` isn't an index this reads (a split index, an unknown version, a short or odd one): then it counts as changed,
    as before."""
    import struct
    if len(data) < 12 or data[:4] != b"DIRC":
        return None
    version, count = struct.unpack(">II", data[4:12])
    if version not in (2, 3, 4):
        return None
    for oid_len, digest in ((20, hashlib.sha1), (32, hashlib.sha256)):
        trailer = data[-oid_len:]
        if trailer != digest(data[:-oid_len]).digest() and trailer != bytes(oid_len):
            continue
        entries, at, previous = [], 12, b""
        try:
            for _ in range(count):
                start = at
                mode = data[at + 24:at + 28]
                oid = data[at + 40:at + 40 + oid_len]
                at += 40 + oid_len
                flags, = struct.unpack(">H", data[at:at + 2])
                at += 2
                extended = 0
                if flags & 0x4000:
                    if version < 3:
                        raise ValueError("extended flag in a version 2 index")
                    extended, = struct.unpack(">H", data[at:at + 2])
                    at += 2
                if version == 4:
                    strip, shift = 0, 0
                    while True:          # git's offset varint: 7 bits a byte, each continuation adds one
                        byte = data[at]
                        at += 1
                        strip = (strip << 7) | (byte & 0x7F) if shift else byte & 0x7F
                        if not byte & 0x80:
                            break
                        strip += 1
                        shift = 1
                    end = data.index(b"\0", at)
                    if strip > len(previous):
                        raise ValueError("bad prefix")
                    path = previous[:len(previous) - strip] + data[at:end]
                    at = end + 1
                else:
                    end = data.index(b"\0", at)
                    path = data[at:end]
                    at = start + ((end - start) // 8 + 1) * 8          # 1 to 8 NULs, to a multiple of 8
                if at > len(data) - oid_len:
                    raise ValueError("past the end")
                entries.append((path, mode, oid, flags & 0xB000, extended))
                previous = path
        except (ValueError, IndexError, struct.error):
            continue
        if b"link" in _index_extensions(data[at:len(data) - oid_len]):
            return None                  # a split index: its entries are in another file
        return entries
    return None


def _index_extensions(rest: bytes) -> list[bytes]:
    names, at = [], 0
    while at + 8 <= len(rest):
        names.append(rest[at:at + 4])
        at += 8 + int.from_bytes(rest[at + 4:at + 8], "big")
    return names


#: The largest `.git/index` read to tell a refresh from a change (#1317 audit); a bigger one counts as changed.
MAX_INDEX_BYTES = 256 * 1024 * 1024


def _index_bytes(path: Path) -> bytes | None:
    """`path`'s bytes if it is a regular file no bigger than MAX_INDEX_BYTES, else None. Opened with no link followed
    and without blocking (a FIFO swapped in since the walk opens at once and is refused), and read through that one
    descriptor, at most one byte past the cap (#1317 audit)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_INDEX_BYTES:
            return None
        os.set_blocking(fd, True)
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(MAX_INDEX_BYTES + 1)
        return data if len(data) <= MAX_INDEX_BYTES else None
    except OSError:
        return None
    finally:
        os.close(fd)


def _same_index(saved: Path, now: Path) -> bool:
    """Whether two `.git/index` files hold the same entries (#1259); False when either can't be read as one."""
    one_raw, two_raw = _index_bytes(saved), _index_bytes(now)
    if one_raw is None or two_raw is None:
        return False
    one, two = _index_entries(one_raw), _index_entries(two_raw)
    return one is not None and one == two


def _never_copied_in_git(entry: dict) -> list[str]:
    """What the saved repository lacks because of its name (`.git/credentials`): the user's, however it is now."""
    return [rel for rel in entry.get("secret", ()) if rel.startswith(".git/") and _contained(rel)]


def _git_as_left(root: Path, clone: Path, finished: dict, besides: Iterable[str] = ()) -> bool:
    """Every file of `.git` but objects, and but `besides`, as the run left it (listed by `finish`, else as
    saved). A git command holding the index (`index.lock`) or any other new file there is a change since the run."""
    now = {f".git/{rel}": st for rel, _, st in _walk(root / ".git", [], set(), [], git=True)
           if not rel.startswith("objects/")}
    saved = {f".git/{rel}": st for rel, _, st in _walk(clone / ".git", [], set(), [], git=True)
             if not rel.startswith("objects/")}
    listed = {rel for rel in finished if _in_git(rel) and not rel.startswith(".git/objects/")}
    if not all(_contained(rel) for rel in listed):
        return False
    for rel in (set(now) | set(saved) | listed).difference(besides):
        if rel in listed:
            if _fingerprint(root / rel) != finished[rel]["now"]:
                return False
        elif rel not in now or rel not in saved \
                or (now[rel].st_size, now[rel].st_mtime_ns) != (saved[rel].st_size, saved[rel].st_mtime_ns) \
                and not (rel == ".git/index" and _same_index(clone / rel, root / rel)):
            return False
    return True


def _restore_git(root: Path, clone: Path, entry: dict, out: dict) -> str:
    """`.git` back whole or not at all (a half-restored repository is worse than none): "restored",
    "trashed" when the run made it, "kept" (untouched) when anything in it changed since the run. What was never copied
    is then taken out of the one in the Trash; what can't be is `failed`, with its place there."""
    saved_git = clone / ".git"
    recorded = entry["git_saved"]
    if not _git_as_left(root, clone, entry["finished"], _never_copied_in_git(entry)) or recorded is None \
            or _git_hashes(saved_git) != recorded:
        return "kept"
    # #1186 review (P2-1): the work folder held once, for search only when it can't be read (0o300), and both the move
    # out and the move back go through that one hold; opened again to read after the move out, a write-only folder
    # refused it, and `.git` was gone with the saved copy never put back
    folder = _held(root, search=True)
    apart: dict[str, int] = {}                           # what was never copied -> its folder, open through the move
    try:
        try:
            os.lstat(".git", dir_fd=folder)
        except FileNotFoundError:
            pass
        else:
            for rel in _never_copied_in_git(entry) if os.path.lexists(saved_git) else ():
                with contextlib.suppress(FileNotFoundError):
                    apart[rel] = _open_folder(root, Path(rel).parts[:-1], create=False)
            out["trash"][".git"] = (moved := _trash_inside(root, ".git", folder)).name
        if not os.path.lexists(saved_git):
            return "trashed"
        os.rename(saved_git, ".git", dst_dir_fd=folder)  # the same volume: checked when it was saved
        for rel, there in apart.items():
            name = Path(rel).name
            try:
                here = _open_folder(root, Path(rel).parts[:-1])
                try:
                    with contextlib.suppress(FileNotFoundError):       # deleted before the undo
                        os.rename(name, name, src_dir_fd=there, dst_dir_fd=here)
                finally:
                    os.close(here)
            except OSError:
                logger.warning("checkpoints: a file never copied stays in the Trash with its repository", exc_info=True)
                out["failed"].append(rel)
                out["in_trash"][rel] = str(moved / Path(rel).relative_to(".git"))
    finally:
        for fd in (folder, *apart.values()):
            os.close(fd)
    return "restored"
