"""Deletes outside the working folder (v0.1.66, the user's rule 2): Arslan no longer moves them to the Trash (SMART-8,
removed). The gate reads where each target of each delete in a command resolves (`reach`); one that resolves outside
the working folder, or is Arslan's own data or keys, isn't run, and the step names the path for the user to delete
themselves. A delete whose every target resolves inside runs as any command there (undo where its checkpoint saved
it); one whose targets can't be told from the words keeps the card it had ("permanent", or the sandbox's).

What stays here serves undo and the git-hook quarantine: an item of the working folder renamed into its volume's
Trash through descriptors (`into_trash`, `move_held`, `_open_held`), and `plan`, the card's list of targets.
"""
from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import sys
import re
import shlex
import stat
from dataclasses import dataclass
from pathlib import Path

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


def card_note(mode: str) -> str:
    """The card's sentence for its delete mode (⑤CAP's shared component words the Mac card itself)."""
    return {"sandboxed": "It runs in the sandbox; what it deletes there is deleted permanently.",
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
    # #1161 review: `<uid>` is made, if missing, through the held `.Trashes` (`_open_trash`), not by path here
    return _real_folder(shared, create=False) / str(os.getuid())


class NoTrash(OSError):
    """#1161: the disk an item is on has no Trash Arslan can use: none at all (a network share, a disk without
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
        if exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP):      # exFAT, FAT: no exclusive rename (#1161 review)
            raise NoTrash(exc.errno, "this disk can't move it into its Trash without risking an item already there, "
                                     "so nothing was moved", name) from None
        raise
    finally:
        os.close(into)


def _open_trash(trash: Path) -> int:
    """The Trash folder `trash`, held: no link in any component. A disk's `.Trashes/<uid>` is made, when missing,
    through the held `.Trashes` (0700). #1161 review: when opening a folder to read is refused (macOS's privacy
    protection may refuse the home folder's Trash to an app without Full Disk Access; not measured), it is opened for
    search only (`O_SEARCH`), which is all the rename into it and the look at the moved item need."""
    try:
        return _open_held(trash)
    except FileNotFoundError:
        if trash.parent.name != ".Trashes":
            raise
    # #1161 round 2 (P2-b): Finder makes a disk's `.Trashes` d-wx-wx-wt (0o1333, no read), so it is held the way the
    # Trash is, for search when a read open is refused; making a folder in it and opening one needs only that
    disk = _open_held(trash.parent)
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir(trash.name, 0o700, dir_fd=disk)
        return os.open(trash.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=disk)
    finally:
        os.close(disk)


def _open_held(folder: Path) -> int:
    """`folder`, held with no link in any component; for search only (`O_SEARCH`, still `O_NOFOLLOW_ANY`) when a read
    open is refused."""
    from server.services import root_pin
    try:
        return root_pin.open_folder(str(folder))
    except PermissionError:
        search = getattr(os, "O_SEARCH", 0)
        if not search:
            raise
        return os.open(str(folder), search | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW))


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




# ── v0.1.66 (the user's rule 2): where a delete reaches, for the gate ─────────────────────────────────────────────────

_DELETERS = {"rm", "unlink", "rmdir", "trash"}
#: Whether a command may hold a delete at all (the gate reads `reach` only then).
DELETES = re.compile(r"(?<![\w.-])(?:rm|rmdir|unlink|trash)(?![\w.-])|(?<![\w-])-delete\b")
_KEYWORDS = {"do", "then", "else", "{", "!", "time", "command", "builtin", "exec", "nohup"}
_UNSURE = re.compile(r"[$`*?\[{]")
SHOWN = 10


@dataclass(frozen=True)
class Reach:
    outside: tuple[str, ...]       # targets resolved outside the working folder (or the working folder itself)
    protected: tuple[str, ...]     # targets that are, are inside, or hold Arslan's own data or keys
    unsure: bool                   # a delete whose folder or a target can't be told from the words


def reach(command: str, cwd: Path | None, also: tuple = ()) -> Reach:
    """Where each target of each delete in `command` resolves, against the working folder's real path: `cd`,
    `pushd` and subshells set the folder a later delete runs in; a target's literal part (before a glob) is resolved,
    a name with its folder resolved (a link is the entry itself; `link/` reaches through it). A target that starts with
    a variable, a substitution or a loop's variable, a `cd` to such a place, and `xargs` can't be told. `also`: folders
    that count as inside too (the run's own temp folder and the commands cache, whose deletes keep main's rules)."""
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return Reach((), (), True)
    root = Path(os.path.realpath(cwd)) if cwd is not None else None
    scratch = [Path(os.path.realpath(a)) for a in also if a]
    tilde = not _QUOTED_TILDE.search(command)                       # a quoted ~ is a folder named ~, not home
    outside: list[str] = []
    held: list[str] = []
    unsure = False
    stack: list[Path | None] = []
    here = root
    words: list[str] = []

    def act() -> None:
        nonlocal here, unsure, words
        while words and words[0] in _KEYWORDS:
            words = words[1:]
        name = os.path.basename(words[0]) if words else ""
        if name in ("cd", "pushd"):
            target = words[1] if len(words) > 1 else "~"
            here = _resolved(target if target == "~" else target.rstrip("/") + "/", here, tilde)[0]
        elif name == "xargs" and any(os.path.basename(w) in _DELETERS for w in words[1:]):
            unsure = True
        elif name in _DELETERS or name == "find" and "-delete" in words:
            targets = _operands(words[1:]) if name != "find" else words[1:next(
                (i for i, w in enumerate(words) if i and (w.startswith("-") or w in ("!", "("))), len(words))]
            for word in targets:
                got, kind = _resolved(word, here, tilde)
                inner = kind == "glob" or name == "find"            # what it deletes is inside `got`, not `got`
                if got is None:
                    unsure = True
                elif any(_within(got, p) for p in _protected()) or not inner and touches_protected(got):
                    held.append(str(got))
                elif any(_within(got, a) for a in scratch):
                    continue                                        # the run's temp or cache: main's rules
                elif root is None or not _within(got, root) or got == root and kind != "glob":   # none to be inside
                    outside.append(f"{got}/{word.rsplit('/', 1)[-1]}" if kind == "glob"
                                   else str(got) + (" (a link)" if kind == "link" else ""))
        words = []

    for token in tokens:
        if token in (";", "&&", "||", "|", "&", "\n", "(", ")"):
            act()
            if token == "(":
                stack.append(here)
            elif token == ")" and stack:
                here = stack.pop()
        else:
            words.append(token)
    act()
    return Reach(tuple(outside), tuple(held), unsure)


def _operands(words: list[str]) -> list[str]:
    """BSD rm's reading: options end at the first operand, or at `--`."""
    out, options = [], True
    for word in words:
        if options and word == "--":
            options = False
        elif options and word.startswith("-") and word != "-":
            continue
        else:
            options = False
            out.append(word)
    return out


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _protected() -> list[Path]:
    from server.services import command_sandbox
    return [Path(os.path.realpath(p)) for p in command_sandbox.arslan_protected()]


def _resolved(word: str, cwd: Path | None, tilde: bool = True) -> tuple[Path | None, str]:
    """(where `word` reaches, "entry" | "link" | "glob"), or (None, "") when that can't be told."""
    if word.startswith("~") and not tilde:
        return None, ""
    raw = os.path.expanduser(word) if word == "~" or word.startswith("~/") else word
    if raw.startswith("~") or cwd is None and not os.path.isabs(raw):
        return None, ""                                                  # ~user, or no folder to start from
    if _UNSURE.search(raw):
        parts = raw.split("/")
        cut = next(i for i, part in enumerate(parts) if _UNSURE.search(part))
        if "$" in parts[cut] or "`" in parts[cut] or (cut == 0 and cwd is None):
            return None, ""                                              # a variable or substitution
        base = Path("/".join(parts[:cut]) or ("/" if raw.startswith("/") else "."))
        return Path(os.path.realpath(base if base.is_absolute() else cwd / base)), "glob"   # the folder it reaches into
    path = Path(os.path.abspath(raw if os.path.isabs(raw) else cwd / raw))
    if raw.endswith("/") and raw.rstrip("/"):                            # through it, link or not
        return Path(os.path.realpath(path)), "link" if os.path.islink(str(path)) else "entry"
    return Path(os.path.realpath(path.parent)) / path.name, "link" if os.path.islink(path) else "entry"


def refusal(found: Reach) -> dict:
    """The gate's refusal of a delete that reaches outside the working folder, or Arslan's own data: the paths, at most
    `SHOWN` and how many more, for the user to delete themselves; nothing ran."""
    def shown(paths) -> str:
        more = len(paths) - SHOWN
        return "; ".join(f"`{p}`" for p in paths[:SHOWN]) + (f"; and {more} more" if more > 0 else "")
    if found.protected:
        return {"ok": False, "executed": False,
                "error": "Not run: this deletes Arslan's own data or keys, which a command never deletes: "
                         f"{shown(found.protected)}. Nothing was deleted.",
                "note": "Tell the user. Don't run this delete again in another form."}
    return {"ok": False, "executed": False,
            "error": "Not run: this deletes outside the working folder, and Arslan doesn't delete or move anything "
                     f"there. Nothing was deleted or moved: {shown(found.outside)}.",
            "note": "Ask the user to delete these themselves (in the Finder or Terminal), and give them the paths "
                    "above. Don't run this delete again in another form for these paths."}
