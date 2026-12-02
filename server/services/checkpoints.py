"""S3 (v0.1.63): a turn's file changes can be undone (card S3; ⓪Plan's answers in the S3 plan).

Before this, nothing kept the OLD contents: `file_tools._snapshot_write` stores what a run wrote, as a
deliverable. Now the first write_file, edit_file or run_command of a run (one Run, `execution_context`)
saves the working folder first, once; the earliest copy is the one an undo goes back to.

- **Where:** `<data dir>/checkpoints/<run_id>/`: a `manifest.json` and one copy per folder. The data
  folder is closed to sandboxed commands (`command_sandbox.arslan_protected`). A command the user let
  out of the sandbox can still write here, so `finish` records each copied file's sha256 and a restore
  checks it before writing back (Q3); a change made inside the same run before `finish` is not caught.
- **How:** a walk that never follows links, cloning each regular file with `clonefile(2)` on APFS (almost
  no space: the copy shares blocks until the original changes), else copying it (≤ 50 MB). Folders that
  can be rebuilt are left out and listed: by name (EXCLUDED), and any folder holding a `pyvenv.cfg`, a
  Python environment whatever its name (M3 #8). One rule everywhere (count, copy, finish, per-file saves,
  restore): such a folder is left out when it held the marker at the save (recorded as `marked`, so a run
  that deletes the marker does not turn its files into "made by the run"), or holds it now and the copy does
  not hold it (an environment the run made; a folder that was saved stays undoable even if the run makes it
  an environment, ⓪Plan's review). One the run made is recorded too, at its first write_file or at `finish`.
  The marker is never read through a link, `.git` is never left out, nor anything in it. So are Arslan's own paths, and secret-shaped files (`.env`, keys:
  never copied into checkpoints, so never undone, ⓪Plan's review). FIFOs,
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
- **Putting back** (`restore_files`), path by path, only what is still as its run left it: the saved
  copy (bytes, mode, mtime) after checking its hash, or the Trash for what the run made; anything changed
  since is kept and listed. Every path read from the manifest must stay inside its folder (🔴1, 🟠3: commands
  outside the sandbox can write the manifest). A try with failures can be tried again for what failed. No folder of a path is followed through a link. `.git` goes back whole or
  not at all. Later runs on the same folder are undone first, newest first. Refused while a run is
  changing the folder, for a run that never finished, and a second time. Nested repositories
  (`sub/.git`) go back file by file, like any folder.
- **How much, how long:** what all checkpoints hold apart from the originals, measured when each run
  ends, stays under QUOTA_BYTES (oldest out first); older than KEEP_S goes (checked at most hourly).
  Never a run still going, nor the one that just ended. `summary` is what the API shows.
"""
from __future__ import annotations

import asyncio
import contextlib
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
from datetime import datetime, timezone
from pathlib import Path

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
_CLONE_NOFOLLOW = 0x0001
_CLONE_NAME = re.compile(r"copy-\d+")   # a folder copy's own name in the manifest; nothing else is read
_TM_EXCLUDE = b"com.apple.metadata:com_apple_backup_excludeItem"

_locks: dict[int, asyncio.Lock] = {}
#: Which runs are changing which folder, in this process: a restore waits for a folder's runs to end,
#: and runs that overlap are listed on each other's manifest.
_touching: dict[str, set[int]] = {}
#: Runs that saved in this process and have not finished. A copy on disk under the id of a run not in
#: here is an earlier run's (a database made anew gives ids out again): never taken for this run's.
_live: set[int] = set()

#: v0.1.66 (the user's rule of 2026-12-02; design v5.1 at the top of #1094): which changes an undo takes back.
#: Each path `finish` lists gets a reason (`by`), in one of three groups the user reads apart:
#: - CERTAIN, "certainly written by this turn": `wrote` (write_file/edit_file claimed it), `named` (an output of a
#:   command by the reads table, `_read_command`, while the path changed in that command's run), `sent` (attach_file
#:   sent a file the run made).
#: - INCLUDED, "included because it changed where this turn's commands worked", always within the covering command's
#:   own run: `in_command_folder` (directly in its folder, in the folder of one of its outputs, or in a folder it made
#:   a file or a folder in during its run), `in_named_folder` (under a folder given to a program the table doesn't
#:   read), `named_maybe` (a word of such a program), `extracted` (under what an unzip or `tar -x` unpacked into),
#:   `made_during` (made while a command ran), `move` (half of a move whose other half is the turn's), `repository`
#:   (git tracks it and a command that ran git, or changed `.git`, moved it), `in_repository_folder` (untracked, changed
#:   in the repository's folder while such a command ran: put back on its own).
#: - Not tied: `unknown`, `other_run` (another Arslan run claimed it), `unsorted` (its folder couldn't be labelled).
#: The default undo takes CERTAIN and INCLUDED; the rest only when picked. Changes of several paths (`units`) go back
#: whole or stay whole. ctime, not mtime: a read changes neither, a rename moves ctime only, no writer sets it back.
CERTAIN = frozenset({"wrote", "named", "sent"})
INCLUDED = frozenset({"in_command_folder", "in_named_folder", "named_maybe", "extracted", "made_during", "move",
                      "repository", "in_repository_folder"})
TURN_LABELS = CERTAIN | INCLUDED


def group(reason: str | None) -> str:
    """"certain", "included" or "unrelated", for the list and the undo box."""
    return "certain" if reason in CERTAIN else "included" if reason in INCLUDED else "unrelated"


#: The most "other" paths the undo box lists to pick from (the rest stay; "everything" takes them all).
OTHER_SHOWN = 200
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
    from server.services import command_sandbox
    return [Path(p).resolve() for p in command_sandbox.default_protected()]


def _skip_dir(path: Path, name: str, protected: list[Path], in_git: bool = False) -> bool:
    # Inside `.git` nothing is left out: a branch `feature/build/x` is a folder named `build`.
    return (name in EXCLUDED and not in_git) or any(path == p or p in path.parents for p in protected)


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


def _clone_file(src: Path, dst: Path, size: int) -> str:
    """'clonefile' or 'copy'; raises OSError when neither can be done (too big to copy)."""
    if sys.platform == "darwin":
        libc = _libc()
        libc.clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
        if libc.clonefile(os.fsencode(src), os.fsencode(dst), _CLONE_NOFOLLOW) == 0:
            return "clonefile"
        err = ctypes.get_errno()
        if err not in (errno.ENOTSUP, errno.EXDEV, errno.EPERM):
            raise OSError(err, os.strerror(err), str(src))
    if size > COPY_MAX:
        raise OSError(errno.EFBIG, "too large to copy", str(src))
    # A copy goes in under a temporary name and takes its own only when whole: copy2 writes the target
    # before it can fail (ENOSPC, EIO, copystat), and half a file in the copy would be put back over an
    # untouched one (⓪Plan's re-check). A crash in between leaves no manifest entry, so nothing restores it.
    part = dst.with_name(f".{dst.name[:200]}.{secrets.token_hex(4)}.part")
    try:
        shutil.copy2(src, part, follow_symlinks=False)
        os.replace(part, dst)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(part)
        raise
    return "copy"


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
    from server.services.workspace_paths import is_secret_name
    not_regular: list[str] = []
    failed: list[str] = []
    secret: list[str] = []
    folders: list[str] = []
    unreadable: list[str] = []
    # What existed but is not in the copy, by size and mtime only (never its content): a file that could
    # not be copied, or a secret-shaped one, which is never copied (⓪Plan's review). Undo never treats
    # either as made by the run (🔴2), and lists it as not saved when the run changed it.
    unsaved: dict[str, list[int]] = {}
    methods: set[str] = set()
    started = time.monotonic()
    dest.mkdir(parents=True)
    marked: list[str] = []
    for rel, path, st in _walk(root, protected, excluded, not_regular, folders, unreadable=unreadable, found=marked):
        if is_secret_name(path.name):
            secret.append(rel)
            unsaved[rel] = [st.st_size, st.st_mtime_ns]
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            methods.add(_clone_file(path, target, st.st_size))
        except OSError:
            failed.append(rel)
            unsaved[rel] = [st.st_size, st.st_mtime_ns]
    for rel in folders:  # empty ones too: a folder missing from the copy is one the run made
        (dest / rel).mkdir(parents=True, exist_ok=True)
    return {"excluded": sorted(excluded), "marked": sorted(marked), "not_regular": sorted(not_regular),
            "failed": sorted(failed),
            "secret": sorted(secret), "unreadable": sorted(unreadable), "unsaved": unsaved,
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
    lock = _locks.setdefault(run_id, asyncio.Lock())
    async with lock:
        try:
            await asyncio.to_thread(_ensure_sync, int(run_id), [Path(r).resolve() for r in roots], written)
        except Exception:  # noqa: BLE001 — a save that fails never stops the change; the run has no undo
            logger.warning("checkpoints: saving for run %s failed", run_id, exc_info=True)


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
            _note_overlap(other, run_id)
        if _entry(data, root) is None:
            data["roots"].append(_save_root(run_id, root, len(data["roots"])))
            changed = True
    if written is not None and _save_written(run_id, data, written):
        changed = True
    if written is not None and _claim(data, written):
        changed = True
    if changed:
        _save(run_id, data)


def _claim(data: dict, path: Path) -> bool:
    """write_file or edit_file is about to write `path`: it is this run's (`wrote`), whatever else changes it."""
    for entry in data["roots"]:
        root = Path(entry["path"])
        if path.is_relative_to(root):
            rel = str(path.relative_to(root))
            claimed = entry.setdefault("claimed", [])
            if rel in claimed:
                return False
            claimed.append(rel)
            return True
    return False


#: Programs that only read their operands (their output goes to the terminal, or a redirection the reading lists).
_READERS = frozenset({"jq", "diff", "cmp", "md5", "md5sum", "shasum", "sha1sum", "sha256sum", "open", "cat", "less",
                      "more", "head", "tail", "wc"})
#: git verbs that change the working tree: `.git` and the tracked files they moved are one unit.
_GIT_TREE = frozenset({"stash", "reset", "checkout", "switch", "restore", "merge", "pull", "rebase", "cherry-pick",
                       "revert", "apply", "am", "clean"})
#: Options whose value is a file a program writes, whatever the program (curl -o, a compiler's -o).
_OUT_OPTS = frozenset({"-o", "--output", "--out", "--output-file", "--output-document"})
_EXTRACTORS = frozenset({"unzip", "7z", "7za", "7zz", "ditto"})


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
    """What a command line may write, from the policy's own reading (`terminal_policy.reading`). `outputs`: words that
    are its outputs by this table (redirections, `-o`, `sed -i`'s files, `tar -c`'s archive, a copy's or move's
    destination, `rm`'s targets: CERTAIN); `removes`: what it removes with everything under it; `out_dirs`: folders it
    copies or moves into (CERTAIN under them); `maybe`: the words of a program the table doesn't read, folders included
    (INCLUDED); `extract_dirs`: where it unpacks; `git`, `git_tree`. A line that only reads names nothing. Anything the
    reading can't place may write, and all its words are `maybe`."""
    import shlex

    from server.services import command_policy, terminal_policy
    out = {"may_write": False, "outputs": [], "removes": [], "out_dirs": [], "maybe": [], "extract_dirs": [],
           "git": False, "git_tree": False}
    try:
        reading = terminal_policy.reading(command)
    except Exception:  # noqa: BLE001 — an unreadable line may write
        reading = None
    if reading is None or reading.refused:
        try:
            words = shlex.split(command)
        except ValueError:
            words = command.split()
        git = bool(words) and os.path.basename(words[0]) == "git"
        out.update(may_write=True, outputs=_after(words, _OUT_OPTS), maybe=words[:_NAMES_MAX], git=git,
                   git_tree=git and bool(_GIT_TREE & set(words)))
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
            if "x" in mode:
                out["extract_dirs"].extend(_after(args, {"-C", "--directory"}) or ["."])
            writes = bool(set(mode) & set("cruxd"))
        elif program in _EXTRACTORS:
            if program == "ditto" and "-x" not in args:
                outputs.extend(ops[-1:])
                out["out_dirs"].extend(ops[-1:])
            else:
                dest = _after(args, {"-d"}) or [a[2:] for a in args if a.startswith("-o") and len(a) > 2] or (
                    ops[-1:] if program == "ditto" else ["."])
                out["extract_dirs"].extend(dest)
        elif program in ("cp", "rsync"):
            outputs.extend(ops[-1:])
            out["out_dirs"].extend(ops[-1:])
        elif program == "mv":
            outputs.extend(ops)
            out["removes"].extend(ops[:-1])
            out["out_dirs"].extend(ops[-1:])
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
            if writes := bool(_FIND_WRITES & set(args)):
                out["maybe"].extend(args)
        elif program == "git":
            if writes := command_policy.classify(program, args) != "LOW":
                out["maybe"].extend(args)
                out["git"] = True
                out["git_tree"] = out["git_tree"] or bool(ops) and ops[0] in _GIT_TREE
        elif command_policy.classify(program, args) == "LOW":
            writes = False
        else:
            outputs.extend(_after(args, _OUT_OPTS))
            out["maybe"].extend(args)
        if writes:
            out["may_write"] = True
    if not out["may_write"]:
        out.update(outputs=[], removes=[], out_dirs=[], maybe=[], extract_dirs=[])
    for key in ("outputs", "removes", "out_dirs", "maybe", "extract_dirs"):
        out[key] = out[key][:_NAMES_MAX]
    return out


async def note_command(run_id: int | None, cwd, started: float, ended: float, command: str) -> None:
    """A command of the run ran from `started` to `ended` (the process's own time, not a card's wait) in `cwd`:
    the window `finish` reads changes against. When it may write, up to _NAMES_MAX of its words (`_read_command`) are kept with it, in
    the manifest under the data folder (closed to sandboxed commands); the run's own record already holds the whole
    command, so this keeps nothing new."""
    if run_id is None or int(run_id) not in _live:
        return
    read = _read_command(command)
    lock = _locks.setdefault(int(run_id), asyncio.Lock())
    async with lock:
        data = manifest(int(run_id))
        if data is None:
            return
        data.setdefault("commands", []).append({"cwd": str(Path(cwd).resolve()), "start": float(started),
                                                "end": float(ended), **read})
        await asyncio.to_thread(_save, int(run_id), data)


def _save_written(run_id: int, data: dict, path: Path) -> bool:
    """A file about to be written under a left-out folder: cloned on its own, once. A new one is only listed."""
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
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                _clone_file(path, target, st.st_size)
            except OSError:
                entry["failed"].append(str(rel))
                entry["unsaved"][str(rel)] = [st.st_size, st.st_mtime_ns]
        return True
    return False


def _note_overlap(run_id: int, other: int) -> None:
    data = manifest(run_id)
    if data is not None and other not in data["overlap"]:
        data["overlap"].append(other)
        _save(run_id, data)


def _fingerprint(path: Path) -> dict | None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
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


def _finish_root(run_id: int, entry: dict) -> None:
    root = Path(entry["path"])
    clone = _run_dir(run_id) / entry["clone"]
    protected = _protected()
    saved_folders: list[str] = []
    now_folders: list[str] = []
    marked = frozenset(entry.get("marked", []))   # both sides leave out the same environments
    saved = {rel: st for rel, _, st in _walk(clone, [], set(), [], saved_folders, marked=marked, live=False)}
    made: list[str] = []                          # environments the run made, found by their marker
    now = {rel: st for rel, _, st in _walk(root, protected, set(), [], now_folders, marked=marked, found=made,
                                           copy=clone)}
    if made:                                      # the undo window lists them; a restore leaves them out
        entry["marked"] = sorted(marked | set(made))
        entry["excluded"] = sorted(set(entry["excluded"]) | set(made))
    for rel in entry["written"]:  # under left-out folders, which neither walk enters
        if not _contained(rel):
            continue
        for side, base in ((saved, clone), (now, root)):
            try:
                side[rel] = os.lstat(base / rel)
            except FileNotFoundError:
                pass
    finished, not_saved = {}, []
    for rel in sorted(set(saved) | set(now)):
        before, after = saved.get(rel), now.get(rel)
        if before is not None and after is not None and before.st_size == after.st_size \
                and before.st_mtime_ns == after.st_mtime_ns:
            continue
        # 🔴2: "made by the run" means absent when the folder was saved. What existed but is not in the copy
        # is never that: unchanged, it is nothing; changed or deleted, it is listed as not saved.
        if before is None and rel in entry["unsaved"]:
            if after is None or [after.st_size, after.st_mtime_ns] != entry["unsaved"][rel]:
                not_saved.append(rel)
            continue
        if before is None and _under(rel, entry["unreadable"]):
            not_saved.append(rel)              # it could not be read at save: whether it existed is unknown
            continue
        finished[rel] = {"now": _fingerprint(root / rel) if after is not None else None,
                         "saved": _sha256(clone / rel) if before is not None else None}
    entry["finished"], entry["not_saved"] = finished, not_saved
    saved_folders = [rel for rel in saved_folders if not _in_git(rel)]
    now_folders = [rel for rel in now_folders if not _in_git(rel)]
    entry["folders_made"] = sorted(set(now_folders) - set(saved_folders))
    entry["folders_removed"] = sorted(set(saved_folders) - set(now_folders))
    # Q3 for `.git`, which goes back whole: the saved one's files but objects, by hash.
    entry["git_saved"] = _git_hashes(clone / ".git") if any(_in_git(rel) for rel in finished) else {}


async def finish(run_id: int | None) -> None:
    """How the run left every path it changed, and the saved copies' hashes; releases its folders."""
    if run_id is None:
        return
    for runs in _touching.values():
        runs.discard(int(run_id))
    data = manifest(run_id) if int(run_id) in _live else None
    _live.discard(int(run_id))
    if data is None:
        _locks.pop(int(run_id), None)
        return

    attached = _attached()

    def work() -> None:
        for entry in data["roots"]:
            if entry["skipped"] is None:
                _finish_root(int(run_id), entry)
                _label(data, entry, attached)
        data["own_bytes"] = _own_bytes(int(run_id), data)
        _save(int(run_id), data)
        _tidy(int(run_id))
    try:
        await asyncio.to_thread(work)
    except Exception:  # noqa: BLE001 — a checkpoint never fails the run it belongs to
        logger.warning("checkpoints: finishing run %s failed", run_id, exc_info=True)
    _locks.pop(int(run_id), None)



def _attached() -> list[str]:
    """The paths attach_file sent in this run (the run trace; `finish` runs while it is still collected)."""
    from server.orchestrator import run_trace
    out = []
    for entry in run_trace.snapshot():
        if entry.get("tool") != "attach_file":
            continue
        try:
            args = json.loads(entry.get("args_full") or "{}")
        except ValueError:
            continue
        if isinstance(args, dict) and isinstance(args.get("path"), str):
            out.append(args["path"])
    return out


def _changed_at(root: Path, rel: str, state: dict) -> float | None:
    """When the path last changed (ctime, seconds): a deleted one by its folder's. None when that can't be read."""
    try:
        target = root / rel if state.get("now") is not None else (root / rel).parent
        return os.lstat(target).st_ctime_ns / 1e9
    except OSError:
        return None


def _born_at(path: Path) -> float | None:
    """When a folder was made (macOS keeps it), else its last change: a folder's ctime moves with every entry."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return getattr(st, "st_birthtime", None) or st.st_ctime_ns / 1e9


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


def _is(word: str, cwd: Path, target: Path, *, by_name: bool = True) -> bool:
    """The word is `target`: the same path from its folder, a glob matching it there (`*.jpg`, `logs/*.log`; a
    wildcard never matches `/` nor a leading dot, as the shell), or (`by_name`) the same file name as a whole word,
    at least 4 characters or with a dot, so `a` or `log` alone never matches."""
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
    name = Path(path).name
    return by_name and name == target.name and (len(name) >= 4 or "." in name)


def _in_word_folder(words, cwd: Path, target: Path, *, own_folder: bool) -> bool:
    """`target` is under a folder one of `words` names (with `own_folder`, `.` counts: `ruff format .`)."""
    for word in words or ():
        folder = _word_path(word, cwd) if isinstance(word, str) else None
        if folder is not None and Path(folder) in target.parents and (own_folder or Path(folder) != cwd):
            return True
    return False


def _reason(c: dict, target: Path, made: bool = False) -> str | None:
    """How a command that ran while `target` changed covers it, strongest first; None when it doesn't. A folder the
    command made files in covers what changed there, not the made files themselves (they are `made_during`)."""
    cwd = Path(c["cwd"])
    if any(_is(w, cwd, target) for w in c.get("outputs") or ()) \
            or _in_word_folder(c.get("out_dirs"), cwd, target, own_folder=False):
        return "named"
    if _in_word_folder(c.get("extract_dirs"), cwd, target, own_folder=True):
        return "extracted"
    if any(_is(w, cwd, target) for w in c.get("maybe") or ()):
        return "named_maybe"
    if _in_word_folder(c.get("maybe"), cwd, target, own_folder=True):
        return "in_named_folder"
    folders = {cwd, *(() if made else c.get("made_in", ()))} | {
        Path(p).parent for w in c.get("outputs") or () if (p := _word_path(w, cwd))}
    if target.parent in folders:
        return "in_command_folder"
    return None


def _removes(command: dict, target: Path) -> bool:
    """The command removes `target`, or a folder above it (`rm -r`, `rmdir`, `mv`'s source)."""
    cwd = Path(command["cwd"])
    return any(_is(w, cwd, folder, by_name=False) for w in command.get("removes") or ()
               for folder in (target, *target.parents))


def _index_paths(git_dir: Path) -> set[str] | None:
    """The paths a git index lists (versions 2 to 4), read from the file itself: no git process, so nothing the
    repository names runs (#1094 max review 2). An empty set for a repository with no index yet; None for an index
    this can't read: another version, a split index (`link`), a sparse one (a folder entry), one whose trailing
    checksum doesn't hold (which also tells a SHA-1 repository's 20-byte object ids from a SHA-256 one's 32: #1094 max
    review 3, round 1), one written with `index.skipHash`, or anything malformed. The caller fails closed on None."""
    import hashlib
    import struct
    index = git_dir / "index"
    try:
        if not index.exists():
            return set() if git_dir.is_dir() else None
        data = index.read_bytes()
        if data[:4] != b"DIRC":
            return None
        oid = next((size for size, algo in ((20, hashlib.sha1), (32, hashlib.sha256))
                    if len(data) > 12 + size and algo(data[:-size]).digest() == data[-size:]), None)
        if oid is None:
            return None
        version, count = struct.unpack(">II", data[4:12])
        if version not in (2, 3, 4):
            return None
        fixed = 40 + oid + 2              # stat fields, the object id, the flags
        at, paths, previous, end_of_entries = 12, set(), b"", len(data) - oid
        for _ in range(count):
            start = at
            flags = struct.unpack(">H", data[at + fixed - 2:at + fixed])[0]
            at += fixed + (2 if version >= 3 and flags & 0x4000 else 0)    # extended flags
            if version == 4:          # the previous name less its last `cut` bytes, plus this suffix; no padding
                byte = data[at]
                at += 1
                cut = byte & 0x7F
                while byte & 0x80:
                    byte = data[at]
                    at += 1
                    cut = ((cut + 1) << 7) | (byte & 0x7F)
                if cut > len(previous):
                    return None
                end = data.index(b"\0", at)
                name = previous[:len(previous) - cut] + data[at:end]
                at = end + 1
            else:                     # NUL-padded so the entry's length is a multiple of 8
                end = data.index(b"\0", at)
                name = data[at:end]
                at = start + ((end - start) // 8 + 1) * 8
            if not name or name.endswith(b"/") or at > end_of_entries:
                return None           # a sparse index's folder entry (what it holds isn't listed), or past the end
            paths.add(name.decode("utf-8", errors="surrogateescape"))
            previous = name
        while at + 8 <= end_of_entries:       # extensions, then the checksum
            signature, size = data[at:at + 4], struct.unpack(">I", data[at + 4:at + 8])[0]
            if signature == b"link":
                return None           # a split index: the rest of the list is in another file
            at += 8 + size
        return paths
    except (OSError, ValueError, IndexError, struct.error):
        return None


#: The smallest content a move is paired by (#1094 max review 2, round 1): an empty or tiny file's hash is shared by
#: unrelated files (an emptied log and a package's empty `__init__.py`), so it pairs nothing.
MOVE_MIN_BYTES = 32


def _moves(finished: dict) -> list[tuple[str, str]]:
    """(target, gone) pairs: a path whose content now is the saved content of a path that is now gone. A move or a
    rename, onto an existing file too, read from the hashes `finish` keeps. Files with the same content pair one each;
    content under MOVE_MIN_BYTES never pairs."""
    targets, gone = {}, {}
    for rel, state in sorted(finished.items()):
        if _in_git(rel):
            continue
        now = state.get("now")
        if isinstance(now, dict) and now.get("sha256") and now["sha256"] != state.get("saved") \
                and (now.get("size") or 0) >= MOVE_MIN_BYTES:
            targets.setdefault(state["now"]["sha256"], []).append(rel)
        elif state.get("now") is None and state.get("saved"):
            gone.setdefault(state["saved"], []).append(rel)
    return [pair for sha, ts in targets.items() for pair in zip(ts, gone.get(sha, ()))]


def _label(data: dict, entry: dict, attached: list[str]) -> None:
    """`by` for every path `finish` listed (CERTAIN/INCLUDED's comment) and `units` ({kind, paths}: a move, the
    repository, or an unsorted folder), which an undo takes whole or leaves whole. Fails closed: if labelling raises,
    the folder's changes are one `unsorted` unit, not undone unless picked."""
    finished = entry.get("finished") or {}
    try:
        entry["by"], entry["units"] = _labels(data, entry, finished, attached)
    except Exception:  # noqa: BLE001 — never a half-labelled folder
        logger.warning("checkpoints: labelling a folder of run %s failed", data.get("run_id"), exc_info=True)
        entry["by"] = {rel: "unsorted" for rel in finished}
        entry["units"] = [{"kind": "unsorted", "paths": sorted(finished)}] if finished else []


def _labels(data: dict, entry: dict, finished: dict, attached: list[str]) -> tuple[dict, list]:
    root = Path(entry["path"])
    claimed = set(entry.get("claimed", []))
    others: set[str] = set()
    for other in data.get("overlap", []):
        mine = _entry(manifest(other) or {"roots": []}, root)
        others |= set(mine.get("claimed", [])) if mine else set()
    commands = [dict(c) for c in data.get("commands", []) if c.get("may_write")]   # copies: the manifest keeps its own
    # #1094 max review 1, round 1: a command's folders are also those it made a file or a folder in during its own run
    # (an unknown program run with no folder argument: `ng generate`, a script that renames and edits), and a command
    # that changed `.git` during its run is git's, whatever its words (a script running `git checkout`).
    made: list[tuple[float | None, Path]] = [
        (_changed_at(root, rel, state), (root / rel).parent) for rel, state in finished.items()
        if state.get("saved") is None and not _in_git(rel)]
    made += [(_born_at(root / rel), (root / rel).parent) for rel in entry.get("folders_made") or ()]
    git_times = [_changed_at(root, rel, state) for rel, state in finished.items() if _in_git(rel)]
    for c in commands:
        c["made_in"] = {folder for when, folder in made if when is not None and _in_window(when, c)}
        if any(when is not None and _in_window(when, c) for when in git_times):
            c["git"] = c["git_tree"] = True
    sent = {os.path.normpath(Path(os.path.expanduser(raw)) if os.path.isabs(os.path.expanduser(raw)) else root / raw)
            for raw in attached}
    tracked: set[str] | None = set()
    if any(c.get("git_tree") for c in commands):     # the saved index and the one now: tracked before or after
        now, before = _index_paths(root / ".git"), _index_paths(_run_dir(data["run_id"]) / entry["clone"] / ".git")
        tracked = None if now is None or before is None else now | before
    by: dict[str, str] = {}
    repository: list[str] = []        # the repository unit: `.git` and the tracked paths a git command moved
    for rel, state in finished.items():
        target, made, deleted = root / rel, state.get("saved") is None, state.get("now") is None
        if _in_git(rel):
            by[rel] = "repository" if any(c.get("git") for c in commands) else "unknown"
            if by[rel] == "repository":
                repository.append(rel)
            continue
        when = _changed_at(root, rel, state)
        during = [c for c in commands if when is not None and _in_window(when, c)]
        reasons = [r for c in during if (r := _reason(c, target, made))]
        if rel in claimed:
            by[rel] = "wrote"
        elif rel in others:
            by[rel] = "other_run"
        elif made and os.path.normpath(target) in sent:
            by[rel] = "sent"
        elif "named" in reasons or deleted and any(
                _removes(c, target) or any(_is(w, Path(c["cwd"]), target, by_name=False) for w in c.get("outputs") or ())
                for c in commands):
            by[rel] = "named"         # a deletion is timed by the command that names it, not by its folder's ctime
        elif any(c.get("git_tree") for c in during) and (tracked is None or rel in tracked):
            by[rel] = "repository"    # git tracks it and git moved the tree: it goes back with `.git`
            repository.append(rel)
        elif reasons:
            by[rel] = min(reasons, key=["extracted", "named_maybe", "in_named_folder", "in_command_folder"].index)
        elif made and during:
            by[rel] = "made_during"
        elif any(c.get("git_tree") for c in during):
            by[rel] = "in_repository_folder"   # untracked, changed in the repository's folder while git ran: on its own
        else:
            by[rel] = "unknown"
    units = [{"kind": "move", "paths": sorted(pair)} for pair in _moves(finished)]
    for unit in units:                # the other half of a move that is the turn's goes with it
        if any(by.get(r) in TURN_LABELS for r in unit["paths"]):
            for r in unit["paths"]:
                if by.get(r) not in TURN_LABELS:
                    by[r] = "move"
    if repository and tracked is None:
        # git's index couldn't be read: which paths git moved is unknown, so the repository fails closed (C).
        for rel in repository:
            by[rel] = "unsorted"
        units.append({"kind": "unsorted", "paths": sorted(repository)})
    elif repository:
        units.append({"kind": "repository", "paths": sorted(repository)})
    return by, _joined(units)


def _joined(units: list[dict]) -> list[dict]:
    """Units that share a path are one (a move inside the repository): still whole or not at all. The kind is the
    first of unsorted, repository, move that any of them has."""
    out: list[dict] = []
    for unit in units:
        paths, kinds = set(unit["paths"]), {unit["kind"]}
        for other in [o for o in out if paths & set(o["paths"])]:
            paths |= set(other["paths"])
            kinds.add(other["kind"])
            out.remove(other)
        out.append({"kind": next(k for k in ("unsorted", "repository", "move") if k in kinds), "paths": sorted(paths)})
    return out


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
            rels = [rel for rel, left in entry["finished"].items() if left["saved"] is not None]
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
    keep = _live | {newest}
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
    `ci: true`. v0.1.66: each path says how it is the run's (`by`, and its `group`: CERTAIN's comment), in
    group order; a run
    recorded before has none and is `legacy` (its list is everything that changed in the folder while it ran). One
    manifest read; a caller runs it off the event loop."""
    from server.services import run_later
    data = manifest(run_id)
    if data is None or data["created_at"] < not_before:
        return None
    out, legacy, done = [], _legacy(data), set(data.get("restored_paths", []))
    for entry in data["roots"]:
        by = entry.get("by") or {}
        for rel, state in sorted((entry.get("finished") or {}).items()):
            if _in_git(rel):
                continue
            kind = "made" if state.get("saved") is None else "deleted" if state.get("now") is None else "edited"
            out.append({"folder": entry["path"], "path": rel, "kind": kind,
                        **({"by": by.get(rel, "unknown"), "group": group(by.get(rel))} if not legacy else {}),
                        **({"undone": True} if rel in done else {}),         # by an undo that left others
                        **({"ci": True} if run_later.is_ci_file(rel) else {})})
    order = ["certain", "included", "unrelated"]
    out.sort(key=lambda one: order.index(one.get("group", "certain")))      # stable: certain, included, the rest
    return {"paths": out, "undone": bool(data.get("restored_at")), "legacy": legacy}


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
        before = _read_side(_run_dir(run_id), (entry["clone"], *Path(rel).parts))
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


def summary(run_id: int, not_before: float) -> dict:
    """What GET /runs/{id}/checkpoint answers. A copy made before `not_before` (the run's start) is an
    earlier run's under the same id, so it is not this run's.
    v0.1.66: `changed`/`created` count exactly what "Undo this turn" puts back by default (an older client's box
    reads them, so the scope it gets is never wider than it says); `certain` of them are CERTAIN, and `included`
    lists the rest by name (INCLUDED: the box names them before the click); `other` is what it leaves unless picked
    (none for a legacy run). Paths an earlier undo of this run put back are none of these (`partly`)."""
    data = manifest(run_id)
    if data is None or data["created_at"] < not_before:
        return {"exists": False}
    roots, legacy = data["roots"], _legacy(data)
    left, certain, included, other, done = [], 0, [], [], set(data.get("restored_paths", []))
    for index, entry in enumerate(roots):
        by = entry.get("by") or {}
        # A change of several paths is one tick in the box (`unit`), never half of it.
        unit_of = {rel: (f"{index}:{n}", _unit_kind(unit))
                   for n, unit in enumerate(entry.get("units") or ()) for rel in _unit_paths(unit)}
        mine = _selected(data, entry, "turn", []) if not legacy else None
        shown_git: set[str] = set()       # `.git` is one row per unit: a tick of any part takes the whole unit
        for rel, one in sorted((entry["finished"] or {}).items()):
            if rel in done:
                continue
            kind = "made" if one["saved"] is None else "deleted" if one["now"] is None else "edited"
            if legacy or rel in mine:
                left.append(one)
                if legacy:
                    continue
                if by.get(rel) in CERTAIN:
                    certain += 1
                elif not _in_git(rel) or entry["path"] not in shown_git:
                    if _in_git(rel):
                        shown_git.add(entry["path"])
                    included.append({"folder": entry["path"], "path": ".git" if _in_git(rel) else rel, "kind": kind,
                                     "by": by.get(rel, "unknown")})
            elif _in_git(rel) and (rel not in unit_of or unit_of[rel][0] in shown_git):
                continue
            else:
                if _in_git(rel):
                    shown_git.add(unit_of[rel][0])
                other.append({"folder": entry["path"], "path": rel, "kind": kind, "by": by.get(rel, "unknown"),
                              **({"unit": unit_of[rel][0], "unit_kind": unit_of[rel][1]} if rel in unit_of else {})})
    saved = {entry["path"] for entry in roots if entry["skipped"] is None}
    return {
        "exists": True,
        "legacy": legacy,
        "partly": bool(data.get("partly_restored_at")) and not data.get("restored_at"),
        "certain": certain,
        "included": sorted(included, key=lambda one: (one["folder"], one["path"]))[:OTHER_SHOWN],
        "included_count": len(included),
        "other": sorted(other, key=lambda one: (one["folder"], one["path"]))[:OTHER_SHOWN],
        "other_count": len(other),
        "changed": sum(1 for one in left if one["saved"] is not None),
        "created": sum(1 for one in left if one["saved"] is None),
        "skipped": [{"path": entry["path"], "reason": entry["skipped"]} for entry in roots if entry["skipped"]],
        "excluded": sorted({name for entry in roots for name in entry["excluded"]}),
        "overlap": data["overlap"],
        "later": [] if data.get("restored_at") else [rid for rid, _ in _later(run_id, saved)],
        "running": run_id in _live,
        "restored_at": data.get("restored_at"),
        "expires_at": datetime.fromtimestamp(data["created_at"] + KEEP_S, timezone.utc)
                      .replace(tzinfo=None).isoformat(),
    }

# ── Putting files back (C2) ───────────────────────────────────────────────────────────────────────

class Refused(Exception):
    """`code`: none (nothing saved), already (put back before), running (`runs` are changing the
    folder now), not_finished (`runs` ended without `finish`: how they left the folder is unknown)."""

    def __init__(self, code: str, runs: list[int] | None = None) -> None:
        super().__init__(code)
        self.code, self.runs = code, runs or []


_restoring = threading.Lock()
# macOS 11+: no segment of the path may be a link at the open; elsewhere the last one (the folders are
# opened one by one below). As file_tools._NOFOLLOW.
_NOFOLLOW = getattr(os, "O_NOFOLLOW_ANY", 0) or os.O_NOFOLLOW


async def restore_files(run_id: int, scope: str = "turn", picked: list[tuple[str, str]] | None = None) -> dict:
    """Put the folders saved for `run_id` back as they were before it, the later runs that changed
    them first, newest first. Path by path, only what is still as its run left it. Raises Refused.
    v0.1.66: `scope` "turn" puts back what is the run's (TURN_LABELS) and the `picked` (folder, path) pairs it
    listed; "all" every path it listed, as before. A run recorded before v0.1.66 (`_legacy`) always goes back
    whole. The later runs go back with the same scope. The version a put-back replaces goes to the Trash."""
    return await asyncio.to_thread(_restore_sync, int(run_id), scope, list(picked or ()))


async def check_restore(run_id: int) -> None:
    """Raise Refused when `restore_files` would refuse now (S3b's "both" checks before it changes anything)."""
    await asyncio.to_thread(_check_sync, int(run_id))


def _check_sync(run_id: int) -> None:
    with _restoring:
        _chain(run_id)


def _chain(run_id: int) -> list[tuple[int, dict]]:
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
    unfinished = [rid for rid, d in chain if any(e["skipped"] is None and e["finished"] is None
                                                for e in d["roots"])]
    if unfinished:
        raise Refused("not_finished", unfinished)
    return chain


def _restore_sync(run_id: int, scope: str = "turn", picked: list[tuple[str, str]] | None = None) -> dict:
    with _restoring:
        chain = _chain(run_id)
        return {"run_id": run_id, "later": [rid for rid, _ in chain[:-1]],
                "runs": [_restore_run(rid, d, scope, picked if rid == run_id else []) for rid, d in chain]}


def _selected(data: dict, entry: dict, scope: str, picked: list[tuple[str, str]]) -> set[str] | None:
    """The paths of this folder to put back; None for all of them (scope "all", or a run from before v0.1.66).
    "turn": every path whose `by` is CERTAIN or INCLUDED, and the `picked` (folder, path) pairs. A unit goes back
    whole or stays whole: whole when any member is the turn's (a unit's group is its strongest member's) or any is
    picked; an `unsorted` one only when picked."""
    if scope == "all" or _legacy(data):
        return None
    finished, by = entry.get("finished") or {}, entry.get("by") or {}
    mine = {rel for rel in finished if by.get(rel, "unknown") in TURN_LABELS}
    ticked = {rel for folder, rel in picked if folder == entry["path"] and rel in finished}
    chosen = mine | ticked
    for unit in entry.get("units") or ():
        paths = set(_unit_paths(unit)) & set(finished)
        if paths & ticked or _unit_kind(unit) != "unsorted" and paths & mine:
            chosen |= paths
        else:
            chosen -= paths
    return chosen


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


def _restore_run(run_id: int, data: dict, scope: str = "turn", picked: list[tuple[str, str]] | None = None) -> dict:
    # `left`: changed while the run went, not tied to it, and not picked: left as they are (v0.1.66). `replaced`:
    # the versions a put-back replaced, now in the Trash.
    out = {"run_id": run_id, "restored": [], "trashed": [], "user_changed": [], "failed": [], "not_saved": [],
           "left": [], "replaced": [], "in_trash": {}, "kept_whole": [], "git": None}
    done = set(data.get("restored_paths", []))       # put back by an earlier try that had failures
    for entry in data["roots"]:
        if entry["skipped"] is None:
            _restore_root(run_id, entry, out, done, _selected(data, entry, scope, picked or []))
    done |= set(out["restored"]) | set(out["trashed"]) | ({".git"} if out["git"] in ("restored", "trashed") else set())
    data["restored_paths"], data["restore"] = sorted(done), out
    # A try with failures can be tried again for what failed (⓪Plan's review); a whole one cannot. v0.1.66 (audit P2):
    # one that left paths (not the turn's and not picked) stays undoable for them, path by path, each still checked
    # against how the run left it; it is undone (`restored_at`) once nothing is left.
    data["restore_failed_at" if out["failed"] else "partly_restored_at" if out["left"] else "restored_at"] = time.time()
    _save(run_id, data)
    return out


def _root_ok(root: Path) -> bool:
    """A folder the manifest names: absolute, not Arslan's data folder, not a protected path."""
    from server import config
    data = config.data_dir().resolve()
    return root.is_absolute() and not (root == data or data in root.parents) \
        and not any(root == p or p in root.parents for p in _protected())


def _restore_root(run_id: int, entry: dict, out: dict, done: set[str], selected: set[str] | None = None) -> None:
    root, finished = Path(entry["path"]), entry["finished"]
    if selected is not None:          # v0.1.66: what the run left that isn't its own, nor picked, stays
        out["left"].extend(rel for rel in finished if rel not in selected and rel not in done and not _in_git(rel))
        finished = {rel: left for rel, left in finished.items() if rel in selected}
    out["not_saved"].extend(entry.get("not_saved", []))
    if not _CLONE_NAME.fullmatch(str(entry.get("clone"))) or not _root_ok(root):
        out["failed"].extend(rel for rel in finished if rel not in done)     # a manifest not as saved
        return
    clone = _run_dir(run_id) / entry["clone"]
    marked = frozenset(entry.get("marked", []))
    for unit in entry.get("units") or ():
        members = [rel for rel in _unit_paths(unit) if rel in finished and rel not in done]
        if not members:
            continue
        # Both sides, before any member is touched: each live file still as the run left it, each saved copy still
        # what `finish` hashed, `.git` still as the run left it. Any miss: none of it goes back, never half a change.
        moved_on = [rel for rel in members if not _in_git(rel) and _fingerprint(root / rel) != finished[rel]["now"]]
        copy_changed = [rel for rel in members if not _in_git(rel) and not _copy_as_saved(clone, rel, finished[rel])]
        if any(_in_git(rel) for rel in members) and not _git_as_left(root, clone, entry["finished"]):
            moved_on.append(".git")
        if moved_on or copy_changed:
            out["kept_whole"].append({"paths": sorted(members), "changed_since": sorted(moved_on),
                                      "copy_changed": sorted(copy_changed)})
            out["user_changed"].extend(rel for rel in moved_on if rel != ".git")
            finished = {rel: left for rel, left in finished.items() if rel not in members}
    for rel in entry["folders_removed"]:
        # v0.1.66: a removed folder comes back only above a path being put back (all of them for a whole undo).
        if selected is not None and not any(path.startswith(rel + "/") for path in finished):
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
        if _fingerprint(root / rel) != left["now"]:
            out["user_changed"].append(rel)
            continue
        try:
            if left["saved"] is None:
                _trash_inside(root, rel)
                out["trashed"].append(rel)
            else:
                if _put_back(root, rel, clone / rel, left["saved"]):
                    out["replaced"].append(rel)
                out["restored"].append(rel)
        except (OSError, ValueError) as exc:
            out["failed"].append(rel)
            if isinstance(exc, _LeftInTrash):
                out["in_trash"][rel] = exc.where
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
            out["git"] = _restore_git(root, clone, entry)
        except OSError:
            out["git"] = "failed"


def _copy_as_saved(clone: Path, rel: str, left: dict) -> bool:
    """The saved copy of `rel` still has the hash `finish` recorded (or there is none to have)."""
    if left.get("saved") is None:
        return True
    try:
        return _contained(rel) and _sha256(clone / rel) == left["saved"]
    except OSError:
        return False


def _open_folder(root: Path, parts: tuple[str, ...], create: bool = True) -> int:
    """A descriptor for root/parts, each folder made where missing and opened without following a link."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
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


def _put_back(root: Path, rel: str, src: Path, saved: str) -> bool:
    """The saved copy back at `rel`: its bytes, mode and mtime, into a temp file in the opened folder,
    then os.replace (a link there is replaced, not followed; a hard link's other name keeps its content,
    as F4b). Raises ValueError when the copy no longer has the hash `finish` recorded (Q3).
    v0.1.66: what is at `rel` first goes to the Trash (`_trash_inside`), so an undo never destroys the version it
    replaces, whoever wrote it. True when there was one."""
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
                trashed = _trash_inside(root, rel) if replaced and _same_folder(root / rel, same) else None
                if replaced and (trashed is None or not _same_folder(root / rel, same)):
                    if trashed is not None:
                        shutil.move(str(trashed), str(root / rel))
                    raise OSError(errno.ESTALE, "the folder changed during the undo", rel)
                try:
                    os.replace(tmp, parts[-1], src_dir_fd=folder, dst_dir_fd=folder)
                except OSError:
                    if trashed is not None:     # the version it would have replaced goes back where it was
                        try:
                            shutil.move(str(trashed), str(root / rel))
                        except OSError:
                            raise _LeftInTrash(rel, str(trashed)) from None
                    raise
                return replaced
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp, dir_fd=folder)
                raise
    finally:
        os.close(folder)


class _LeftInTrash(OSError):
    """A put-back's replace failed after the version it replaced went to the Trash, and that version could not be
    moved back: `where` is where it is now (said on the undo's failure line)."""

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


def _trash_inside(root: Path, rel: str) -> Path:
    """To the Trash (moved, never deleted), only when no folder of the path is a link. Where it went; OSError when
    nothing was moved (never a quiet success)."""
    if not _contained(rel):
        raise ValueError(f"not a path inside the folder: {rel}")
    parent = (root / rel).parent
    if os.path.realpath(parent) != str(parent):
        raise OSError(errno.ELOOP, "a folder of the path is a link", rel)
    if not os.path.lexists(root / rel):
        raise FileNotFoundError(errno.ENOENT, "nothing to move to the Trash", rel)
    trash = Path.home() / ".Trash"
    trash.mkdir(parents=True, exist_ok=True)
    base = _trash_name((root / rel).name)
    target, n = trash / base, 1
    while os.path.lexists(target):
        n += 1
        target = trash / f"{base} {n}"
    shutil.move(str(root / rel), str(target))
    return target


def _git_hashes(git: Path) -> dict | None:
    """sha256 of every file of a `.git` but its objects; None when it holds a link or a special file."""
    odd: list[str] = []
    hashes = {f".git/{rel}": _sha256(path) for rel, path, _ in _walk(git, [], set(), odd, git=True)
              if not rel.startswith("objects/")}
    return None if odd else hashes


def _git_as_left(root: Path, clone: Path, finished: dict) -> bool:
    """Every file of `.git` but objects as the run left it (listed by `finish`, else as saved). A git
    command holding the index (`index.lock`) or any other new file there is a change since the run."""
    now = {f".git/{rel}": st for rel, _, st in _walk(root / ".git", [], set(), [], git=True)
           if not rel.startswith("objects/")}
    saved = {f".git/{rel}": st for rel, _, st in _walk(clone / ".git", [], set(), [], git=True)
             if not rel.startswith("objects/")}
    listed = {rel for rel in finished if _in_git(rel) and not rel.startswith(".git/objects/")}
    if not all(_contained(rel) for rel in listed):
        return False
    for rel in set(now) | set(saved) | listed:
        if rel in listed:
            if _fingerprint(root / rel) != finished[rel]["now"]:
                return False
        elif rel not in now or rel not in saved \
                or (now[rel].st_size, now[rel].st_mtime_ns) != (saved[rel].st_size, saved[rel].st_mtime_ns):
            return False
    return True


def _restore_git(root: Path, clone: Path, entry: dict) -> str:
    """`.git` back whole or not at all (a half-restored repository is worse than none): "restored",
    "trashed" when the run made it, "kept" (untouched) when anything in it changed since the run."""
    saved_git = clone / ".git"
    recorded = entry["git_saved"]
    if not _git_as_left(root, clone, entry["finished"]) or recorded is None \
            or _git_hashes(saved_git) != recorded:
        return "kept"
    if os.path.lexists(root / ".git"):
        _trash_inside(root, ".git")
    if not os.path.lexists(saved_git):
        return "trashed"
    folder = _open_folder(root, ())
    try:
        os.rename(saved_git, ".git", dst_dir_fd=folder)  # the same volume: checked when it was saved
    finally:
        os.close(folder)
    return "restored"
