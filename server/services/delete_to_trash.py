"""SMART-8 delete cards (the user's decision, 2026-11-02): when the user allows a
delete outside the working folder, the targets go to the Trash instead of being deleted outright, as Finder does.

Only a delete that reads with certainty is moved: the whole command is one `rm`, `rmdir`, `unlink` or `trash` with literal
targets (no glob, variable, substitution, operator, redirection or xargs). Anything else runs as it always has, and
its card says the delete is permanent; this never implies a safety net that isn't there.

Only outside the sandbox: a command the sandbox confines keeps its limits (the folders the user closed among them),
and the server never moves for it what the sandbox would refuse. So the tool loop sets `TRASH` only for a command
that runs outside the sandbox, and the executor then moves the targets here instead of running the command.

Each target is renamed into the Trash of its own volume (`~/.Trash`, or that disk's `.Trashes/<uid>`), never
copied and never followed: a link is moved itself. Arslan never deletes from the Trash or empties it
(`terminal_policy`'s `trash` rule refuses those commands); a permanent delete from the Trash is the user's own act.
"""
from __future__ import annotations

import contextlib
import contextvars
import ctypes
import errno
import os
import sys
import re
import shlex
import stat
from dataclasses import dataclass
from pathlib import Path

# Set by the tool loop only (never by the model), for one approved delete-outside command that runs outside the
# sandbox and reads with certainty: the executor moves its targets to the Trash and runs nothing.
TRASH: contextvars.ContextVar[bool] = contextvars.ContextVar("delete_to_trash", default=False)

_VERBS = {"rm", "rmdir", "unlink", "trash"}
_VERB_PATHS = {"/bin/rm": "rm", "/bin/rmdir": "rmdir", "/bin/unlink": "unlink", "/usr/bin/unlink": "unlink",
               "/usr/bin/trash": "trash"}
# Anything a shell could expand or redirect, even quoted: a target is only ever the literal text.
_NOT_LITERAL = re.compile(r"[*?\[\]{}$`!;&|<>()\\\n\r#\x00]")
# A `~` the shell would not expand (`'~/x'` is the literal folder `./~/x`): quotes strip away in the parse, so
# such a delete is not read as one (#686 review F2).
_QUOTED_TILDE = re.compile(r"[\"']~|~[\"']")
_RM_SHORT = set("rRfdv")


@dataclass(frozen=True)
class Plan:
    verb: str
    recursive: bool
    force: bool
    empty_dirs: bool          # rm -d
    targets: tuple[str, ...]  # as written (~ not yet expanded)


def plan(command: str) -> Plan | None:
    """The delete, when the whole command is one `rm`/`rmdir`/`unlink` with literal targets; else None."""
    text = str(command or "").strip()
    if not text or _NOT_LITERAL.search(text) or _QUOTED_TILDE.search(text):
        return None
    try:
        words = shlex.split(text, posix=True)
    except ValueError:
        return None
    if not words:
        return None
    verb = _VERB_PATHS.get(words[0], words[0])
    if verb not in _VERBS:
        return None
    flags: set[str] = set()
    targets: list[str] = []
    options = True
    for word in words[1:]:
        if options and word == "--":
            options = False
        elif options and word.startswith("-") and word != "-":
            letters = set(word[1:])
            if verb != "rm" or not letters <= _RM_SHORT:
                return None               # -i asks, -P overwrites, rmdir -p removes parents, BSD rm has no long options
            flags |= letters
        else:
            targets.append(word)
    if not targets or any(not _literal_target(t) for t in targets):
        return None
    if verb == "unlink" and len(targets) != 1:
        return None
    if verb == "trash":
        flags = {"r"}                     # it takes folders whole, as a move does
    return Plan(verb, recursive=bool(flags & {"r", "R"}), force="f" in flags, empty_dirs="d" in flags,
                targets=tuple(targets))


def _literal_target(word: str) -> bool:
    if not word or word.endswith("/"):
        return False                      # `link/` reaches through the link: not what a move of `link` does
    if word.startswith("~") and not (word == "~" or word.startswith("~/")):
        return False                      # ~user
    return os.path.basename(word) not in (".", "..")


def card_mode(command: str, *, outside: bool) -> str:
    """How allow deletes, for the card: "trash" when it moves the targets to the Trash; "protected" when one of
    them is Arslan's own data or keys, which stay where they are (the rest go to the Trash); "sandboxed" when the
    command runs in the sandbox, whose delete is permanent where it is allowed; "permanent" otherwise. A relative
    target is resolved only when allowed (the card doesn't know the folder yet), and `move` refuses it then too."""
    if not outside:
        return "sandboxed"
    found = plan(command)
    if found is None:
        return "permanent"
    for word in found.targets:
        if (word.startswith(("/", "~"))) and touches_protected(_absolute(word, Path("/"))):
            return "protected"
    return "trash"


def card_note(mode: str) -> str:
    """The card's sentence for its delete mode (⑤CAP's shared component words the Mac card itself)."""
    return {"trash": "Allow moves them to the Trash.",
            "protected": "Arslan's own data and keys are among them: those stay where they are, and are neither "
                         "moved nor deleted. Allow moves the rest to the Trash.",
            "sandboxed": "It runs in the sandbox; what it deletes there is deleted permanently.",
            "permanent": "This deletes permanently; it can't go to the Trash."}.get(mode, "")


def _absolute(word: str, cwd: Path) -> Path:
    path = Path(os.path.expanduser(word)) if word.startswith("~") else Path(word)
    path = path if path.is_absolute() else cwd / path
    # The folder it sits in is resolved (as the kernel would reach it); the name itself is not, so a link is moved.
    return Path(os.path.realpath(path.parent)) / path.name


def _volume_root(path: Path) -> Path:
    device = os.lstat(path).st_dev
    while path.parent != path and os.lstat(path.parent).st_dev == device:
        path = path.parent
    return path


def trash_folder(path: Path) -> Path:
    """The Trash on the same volume as `path`: `~/.Trash`, or that disk's `.Trashes/<uid>`. Raises OSError when
    that volume has none (nothing is ever copied to another disk's Trash)."""
    home_trash = _real_folder(Path(os.path.realpath(Path.home())) / ".Trash", create=True)   # the home: resolved once
    if os.lstat(path.parent).st_dev == os.lstat(home_trash).st_dev:
        return home_trash
    shared = _volume_root(path.parent) / ".Trashes"
    if not os.path.lexists(shared):
        raise NoTrash(errno.ENOENT, "this disk has no Trash, so nothing was moved", str(path.parent))
    # #1169 review: `<uid>` is made, if missing, through the held `.Trashes` (`_open_trash`), not by path here
    return _real_folder(shared, create=False) / str(os.getuid())


class NoTrash(OSError):
    """#1169: the disk an item is on has no Trash Arslan can use: none at all (a network share, a disk without
    `.Trashes`), or a file system whose rename can't refuse to replace an item (exFAT, FAT: no RENAME_EXCL). Nothing
    is moved, and nothing is ever copied to another disk's Trash."""


def _real_folder(path: Path, *, create: bool) -> Path:
    """`path` itself as a folder, never through a link (#686 review): made 0o700 when missing and `create`."""
    if create and not os.path.lexists(path):
        os.mkdir(path, 0o700)
    if os.path.islink(path) or not stat.S_ISDIR(os.lstat(path).st_mode):
        raise OSError(f"{path} is not a plain folder, so nothing was moved into it")
    return path


def in_a_trash(path: Path) -> bool:
    """Whether `path` is inside a Trash (or is one): Arslan never deletes from the Trash."""
    parts = Path(os.path.realpath(path.parent)).joinpath(path.name).parts
    return ".Trash" in parts or ".Trashes" in parts


def touches_protected(path: Path) -> bool:
    """Whether `path` is, is inside, or holds a path of `command_sandbox.arslan_protected()` (Arslan's data, keys
    and Hands' folder), which a command outside the sandbox can't touch either (#686 review F1). Compared without
    case, as the Mac's disk finds `.ARSLAN` too. A file by device and inode (`/.vol`) counts: what it is can't be read
    from its name."""
    from server.services import command_sandbox
    if path.parts[1:2] == (".vol",):
        return True
    mine = str(path).rstrip("/").casefold()
    ancestors = [info for info in map(_identity, (path, *path.parents)) if info]    # the link itself, if it is one
    target = _identity(path)
    for protected in command_sandbox.arslan_protected():
        theirs = str(protected).rstrip("/").casefold()
        if mine == theirs or theirs.startswith(mine + "/") or mine.startswith(theirs + "/"):
            return True
        # #686 review: the same folder by another name (/System/Volumes/Data…) only its identity gives away.
        own = _identity(protected)
        if own and any(os.path.samestat(own, info) for info in ancestors):
            return True
        if target and any(os.path.samestat(target, info) for info in filter(None, map(_identity, protected.parents))):
            return True
    return False


def _identity(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except OSError:
        return None


def _numbered(name: str):
    """`name`, then `stem 2.ext`, `stem 3.ext`, ...: the names a Trash item may take."""
    yield name
    stem, dot, ext = name.partition(".") if not name.startswith(".") else (name, "", "")
    for n in range(2, 10_000):
        yield f"{stem} {n}{dot}{ext}"


def _move(path: Path) -> Path:
    """#1158 review: through its folder opened with no link in any component of its path (`root_pin.open_folder`:
    one that became a link since `_absolute` resolved it is refused, not followed), never by its path."""
    from server.services import root_pin
    folder = root_pin.open_folder(str(path.parent))
    try:
        return into_trash(folder, path.name, _numbered(path.name))
    finally:
        os.close(folder)


def held_identity(entry: os.stat_result) -> bool:
    """Whether `entry` (an lstat) is Arslan's data (`arslan_protected()`) or a folder that holds it, by identity."""
    from server.services import command_sandbox
    for protected in command_sandbox.arslan_protected():
        for folder in (protected, *protected.parents):
            mine = _identity(folder)
            if mine is not None and os.path.samestat(mine, entry):
                return True
    return False


def into_trash(folder: int, name: str, names=None) -> Path:
    """`name` in the opened folder `folder` to the same volume's Trash, decided and moved through descriptors
    (`move_held`); the Trash is opened with no link in any component of its path. #1158 review: both Trash movers had
    checked a path and then moved by path, and a sandboxed process that swapped a folder of the path with a link to the
    one holding Arslan's data won the window. Across disks it is refused: nothing is copied, then deleted. `names`: the
    Trash names to try in turn (default: `name`, numbered). OSError when nothing moved."""
    from server.services import workspace_paths
    where = workspace_paths.fd_path(folder)
    if where is None:
        raise OSError(errno.EPERM, "where its folder is can't be told, so nothing was moved", name)
    trash = trash_folder(where / name)      # which Trash only: a wrong pick fails the rename (another disk)
    # held as the source is: opened as `trash_folder` checked it, never resolved again, so a `.Trash` or `.Trashes`
    # swapped for a link since is refused, not followed
    into = _open_trash(trash)
    try:
        return trash / move_held(folder, name, into, names if names is not None else _numbered(name))
    except Unconfirmed as exc:              # the path a person can find it at
        raise Unconfirmed(name, trash / exc.where) from None
    except OSError as exc:
        if exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP):      # exFAT, FAT: no exclusive rename (#1169 review)
            raise NoTrash(exc.errno, "this disk can't move it into its Trash without risking an item already there, "
                                     "so nothing was moved", name) from None
        raise
    finally:
        os.close(into)


def _open_trash(trash: Path) -> int:
    """The Trash folder `trash`, held: no link in any component. A disk's `.Trashes/<uid>` is made, when missing,
    through the held `.Trashes` (0700). #1169 review: when opening a folder to read is refused (macOS's privacy
    protection may refuse the home folder's Trash to an app without Full Disk Access; not measured), it is opened for
    search only (`O_SEARCH`), which is all the rename into it and the look at the moved item need."""
    from server.services import root_pin
    try:
        return _open_held(trash)
    except FileNotFoundError:
        if trash.parent.name != ".Trashes":
            raise
    disk = root_pin.open_folder(str(trash.parent))
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir(trash.name, 0o700, dir_fd=disk)
        return os.open(trash.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=disk)
    finally:
        os.close(disk)


def _open_held(folder: Path) -> int:
    from server.services import root_pin
    try:
        return root_pin.open_folder(str(folder))
    except PermissionError:
        search = getattr(os, "O_SEARCH", 0)
        if not search:
            raise
        return os.open(str(folder), search | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW))


def rename_in(folder: int, name: str, new: str) -> str:
    """#1169 review: `name` to `new` in the same held folder, never over an item (RENAME_EXCL). A file system with no
    exclusive rename (exFAT, FAT) gets a plain rename after a look that `new` is free: callers pass a name with a random
    part, which nothing else takes. `new`."""
    try:
        _rename_excl(folder, name, folder, new)
    except OSError as exc:
        if exc.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP):
            raise
        try:
            os.lstat(new, dir_fd=folder)
        except FileNotFoundError:
            os.rename(name, new, src_dir_fd=folder, dst_dir_fd=folder)
            return new
        raise FileExistsError(errno.EEXIST, "taken", new) from None
    return new


class Unconfirmed(OSError):
    """#1161: a move happened, but what is at its new name now isn't the item that was checked. `where` is that name.
    Nothing is moved back: a rename by name moves whatever is there now, which can't be bound to what was checked."""

    def __init__(self, name: str, where) -> None:
        super().__init__(errno.EAGAIN, f"moved as {where}, but what is there now isn't the item that was checked; "
                                       "nothing was put back", name)
        self.where = where


def move_held(folder: int, name: str, into: int, names) -> str:
    """The entry `name` of the open folder `folder` into the open folder `into`, under the first free name of
    `names`; the name it took. Decided and moved through the descriptors, so whatever a path says now changes nothing:
    refused (EPERM) when the folder's real place now (`F_GETPATH`) and `name` are, are inside, or hold Arslan's data
    (`touches_protected`), or the entry by identity is that data or holds it. Moved with RENAME_EXCL (never over an
    item there), once.

    #1161 (the design approved after #1158's max round 2): exactly one rename, of the checked name in the held folder.
    Afterwards the item at the new name is looked at again; if it isn't the one checked (the entry changed between the
    check and the rename, or the item was swapped where it landed), `Unconfirmed` names where it went, and nothing is
    moved again: a move back by name would move whatever is there now, from a folder a leftover process may write into
    one it may not. Never a rename whose source is `into`."""
    from server.services import workspace_paths
    where = workspace_paths.fd_path(folder)
    if where is None:
        raise OSError(errno.EPERM, "where its folder is can't be told, so nothing was moved", name)
    entry = os.lstat(name, dir_fd=folder)
    if touches_protected(where / name) or held_identity(entry):
        raise OSError(errno.EPERM, "it is or holds Arslan's own data, which Arslan never moves or deletes", name)
    for target in names:
        try:
            _rename_excl(folder, name, into, target)
        except FileExistsError:
            continue
        break
    else:
        raise OSError(errno.EEXIST, "no free name to move it to", name)
    try:
        moved = os.lstat(target, dir_fd=into)
    except OSError:
        moved = None
    if moved is None or not os.path.samestat(moved, entry):     # reported, never moved back (#1161)
        raise Unconfirmed(name, target)
    return target


def _rename_excl(src: int, name: str, dst: int, target: str) -> None:
    """renameat with RENAME_EXCL: `name` in folder `src` to `target` in folder `dst`, never over an existing item, the
    entry itself (a link is moved, not followed). FileExistsError when `target` is taken.

    The fallback below the macOS branch is for the Linux test platform only (Arslan runs on macOS): a check, then a
    plain rename, which is not exclusive. Remove it if the tests stop running on Linux."""
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renameatx_np(src, os.fsencode(name), dst, os.fsencode(target), 0x4) != 0:     # RENAME_EXCL
            code = ctypes.get_errno()
            raise (FileExistsError if code == errno.EEXIST else OSError)(code, os.strerror(code), name)
        return
    try:
        os.lstat(target, dir_fd=dst)
    except FileNotFoundError:
        os.rename(name, target, src_dir_fd=src, dst_dir_fd=dst)
        return
    raise FileExistsError(errno.EEXIST, "taken", target)


def summary(result: dict) -> str:
    """The step's one line for `move`'s result. #1169 review: an unconfirmed move moved too, so it is counted, never
    "moved 0 item(s)" alone."""
    unsure = len(result.get("unconfirmed") or [])
    return (f"moved {len(result.get('trashed') or [])} item(s) to the Trash"
            + (f"; {unsure} moved but not confirmed" if unsure else ""))


def move(command: str, cwd: Path) -> dict:
    """Move what `command` would delete to the Trash, checking each target as the command would; run nothing.
    A result in run_command's shape, with `trashed` listing where each target went."""
    found = plan(command)
    if found is None:
        return {"ok": False, "exit_code": None, "stdout": "", "stderr": "", "cwd": str(cwd),
                "error": "this delete can't be read with certainty, so it was not moved to the Trash; nothing ran"}
    moved: list[dict] = []
    errors: list[str] = []
    unsure: list[str] = []
    for word in found.targets:
        try:
            path = _absolute(word, cwd)
        except OSError as exc:
            errors.append(f"{word}: {exc.strerror or exc}")
            continue
        why = _refusal(found, path)
        if why == "skip":
            continue
        if why:
            errors.append(f"{word}: {why}")
            continue
        try:
            moved.append({"from": str(path), "to": str(_move(path))})
        except Unconfirmed as exc:          # #1161: it moved; what is in the Trash under that name now is unknown
            unsure.append(f"{word}: moved to the Trash as {exc.where}, but the item there now isn't the one that was "
                          "checked; nothing was put back")
        except OSError as exc:
            errors.append(f"{word}: not moved to the Trash ({exc.strerror or exc}); nothing was deleted")
    stdout = "".join(f"Moved to the Trash: {m['from']}\n" for m in moved)
    note = ""
    if moved:
        note = "The user allowed this delete; what was moved is in the Trash, where the user can restore it."
    if unsure:      # #1161: moved once, never moved back; said as it is
        note += (" " if note else "") + "Moved, but not confirmed: " + "; ".join(unsure) + "."
    if errors:
        note += (" " if note else "") + "Not moved, and not deleted: " + "; ".join(errors) + "."
    failed = [*unsure, *errors]
    result = {"ok": not failed, "exit_code": 0 if not failed else 1, "stdout": stdout,
              "stderr": "".join(f"{e}\n" for e in failed), "cwd": str(cwd), "trashed": moved, "note": note,
              "unconfirmed": unsure}
    if failed:      # a failure partway says so: some targets may be in the Trash already (#686 review)
        result["error"] = f"{len(moved)} moved to the Trash, {len(unsure)} moved but not confirmed, " \
                          f"{len(errors)} not moved" if unsure else f"{len(moved)} moved to the Trash, {len(errors)} not moved"
    return result


def _refusal(found: Plan, path: Path) -> str:
    """Why this target is not moved ("" to move it, "skip" for `rm -f` on nothing), as the command would fail."""
    if touches_protected(path):
        return "it is or holds Arslan's own data or keys, which Arslan never moves or deletes; nothing was deleted"
    if in_a_trash(path):
        return "it is in the Trash; Arslan never deletes from the Trash"
    if not os.path.lexists(path):
        return "skip" if found.verb == "rm" and found.force else "No such file or directory"
    is_dir = path.is_dir() and not path.is_symlink()
    if found.verb == "unlink" and is_dir:
        return "is a directory"
    if found.verb == "rmdir":
        if not is_dir:
            return "Not a directory"
        if any(os.scandir(path)):
            return "Directory not empty"
    if found.verb == "rm" and is_dir and not found.recursive:
        if not found.empty_dirs:
            return "is a directory"
        if any(os.scandir(path)):
            return "Directory not empty"
    return ""
