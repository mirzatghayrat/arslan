"""Deletes outside the working folder (v0.1.66, the user's rule 2): Arslan no longer moves them to the Trash (SMART-8,
removed). The gate reads where each target of each delete in a command resolves (`reach`); one that is Arslan's own
data or keys, or a critical path (#1266 row 2, `_critical`), isn't run, and the step names the path. One that resolves
elsewhere outside the working folder asks a once-only card that says the delete is permanent (#1266 row 2). A delete
whose every target resolves inside runs as any command there (undo where its checkpoint saved it); one whose targets
can't be told from the words keeps the card it had ("permanent", or the sandbox's).

What stays here serves undo and the git-hook quarantine (an item of the working folder renamed into its volume's
Trash through descriptors: `into_trash`, `move_held`, `_open_held`), `plan` (the one-`rm` reading that `command_confirm`
and the batch gate use to list a delete's targets) and `card_note` (the card's delete sentence).
"""
from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import errno
import os
import sys
import re
import shlex
import stat
from dataclasses import dataclass, field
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
            options = False               # macOS rm (BSD getopt) stops at the first path: `rm dir "-rf"` removes no
            #                               folder, and a `-rf` after it is a path (#1268 round 3, F1)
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
#: Words before a command that don't change where it deletes (`if rm …`, `{ rm …; }`, `time rm …`).
_KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "{", "!", "time", "builtin", "nohup", "sudo"}
#: Words that start what this reader doesn't follow (a pattern's `)`, arithmetic's `<<`, a function body, a
#: condition's `<`, a name made to mean something else): it stops there, and what follows adds nothing.
_LOST = {"case", "function", "select", "coproc", "[[", "let", "alias", "((", "esac"}
#: The shell's own variables a line may change, which change what `~` or `cd` reaches after it.
_STATE = {"HOME", "CDPATH", "PWD", "OLDPWD"}
_UNSURE = re.compile(r"[$`*?\[{]")
_UNSURE_LITERAL = re.compile(r"[$`{]")      # a word whose glob characters are literal (`_Word.literal`)


def _cant_tell(text: str, word: "_Word") -> bool:
    return bool((_UNSURE_LITERAL if word.literal else _UNSURE).search(text))
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\+?=")
SHOWN = 10
#: Targets read in one command at most, and substitutions in substitutions: past either, what follows adds nothing.
_MAX_TARGETS = 4096
_MAX_DEPTH = 8


@dataclass(frozen=True)
class Reach:
    outside: tuple[str, ...]       # targets resolved outside the working folder (or the working folder itself)
    protected: tuple[str, ...]     # targets that are, are inside, or hold Arslan's own data or keys
    unsure: bool                   # something the reader couldn't follow (it adds nothing to the two above)
    #: #1266 row 2: of `outside`, those on Claude Code's critical paths (`_critical`), which a command never deletes
    critical: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Word:
    text: str                      # after quote removal
    tilde: bool                    # starts with a `~` the shell expands (not quoted, not escaped)
    brace: bool = False            # holds a brace expansion the shell would make (`{a,b}`, `{1..3}`)
    #: #1207 (round 4): its `*`, `?` and `[` are literal, as bash takes them: each came from quoted or escaped text, or
    #: the word is a name a glob matched (never a pattern again).
    literal: bool = False
    #: Quoted and live glob characters in one word (`"a*"*`): not followed, so unsure (main's card).
    mixed: bool = False
    #: #1266 review 2-5: part of it is written with `$'…'`, whose escapes (octal, `\xHH`, `\x{HH}`, `\cX`, a NUL that
    #: cuts the word) can spell any path; Arslan doesn't decode them, and refuses the delete (`_judge`).
    escaped: bool = False
    #: #1266 review 3-4: a glob that reaches outside the working folder is never listed there (`_walk`): the word is
    #: that folder, and this is the pattern it held there (`*` in `~/*/x`). Outside, such a word is refused (`_judge`):
    #: what bash hands over past the folder can't be read.
    walked: str = ""


@dataclass(frozen=True)
class _Sub:
    text: str                      # a command substitution's or process substitution's own command line


_OPS = ("&&", "||", "|&", ";;", ";", "&", "|", "(", ")", "\n")


class _TooDeep(ValueError):
    """Nesting past what the reader follows (`_MAX_NEST`): the line is lost from there, never an error."""


_MAX_NEST = 64


def _scan(command: str, k: int, modes: list[str]) -> int:
    """From `k`, the index just past where `modes` (each the closer awaited: `)`, `}` or `"`) all close; -1 when the
    text ends first. Quotes, escapes and backquotes are skipped; `$(` inside double quotes, and `(`/`{` inside their
    own kind, open another level. Iterative, with its own bound on nesting (`_TooDeep`), so no input recurses."""
    n = len(command)
    while k < n:
        if len(modes) > _MAX_NEST:
            raise _TooDeep
        c, top = command[k], modes[-1]
        if c == "\\":
            k += 2
            continue
        if c == "`":
            q = command.find("`", k + 1)
            k = n if q < 0 else q + 1
            continue
        if top == '"':
            if c == '"':
                modes.pop()
            elif c == "$" and command.startswith("$(", k):
                modes.append(")")
                k += 1
        elif c == "'":
            q = command.find("'", k + 1)
            k = n if q < 0 else q + 1
            continue
        elif c == '"':
            modes.append('"')
        elif c == "(" and top == ")" or c == "{" and top == "}":
            modes.append(top)
        elif c == top:
            modes.pop()
        k += 1
        if not modes:
            return k
    return -1


def _balanced(command: str, j: int, open_: str, close: str) -> int:
    """The index just past the `close` that matches the `open_` at `j`, quotes and escapes skipped; len when none."""
    end = _scan(command, j + 1, [close])
    return len(command) if end < 0 else end


def _dquote_end(command: str, i: int) -> int:
    """The index just past the double quote that closes the one at `i` (a `$(…)` or backquote inside skipped whole)."""
    end = _scan(command, i + 1, ['"'])
    return len(command) + 1 if end < 0 else end


def _lex(command: str) -> tuple[list, bool]:
    """The command as the shell splits it (#1207): `_Word`s, `_Sub`s (each `$(…)`, backquote, `<(…)` or `>(…)` and
    each one in an unquoted heredoc's body, read as a subshell where it stands) and operators (`;`, `&&`, `||`, `|`,
    `&`, `(`, `)`, newline). A newline ends a command only where the shell ends one: not inside quotes, not after a
    backslash (a continued line), and not in a heredoc's body (data). A redirect and its file are no word of the
    command. `#` starts a comment only at the start of a word. `$'…'` is read with its escapes. Returns (tokens, lost):
    where the reader can't follow (an open quote, a NUL byte, `case`, `((`, a `(` inside a command), the tokens stop at
    the last whole command before it, and `lost` is True."""
    out: list = []
    i, n = 0, len(command)
    buf: list[str] = []
    started = tilde = brace = quoted = False
    qglob = aglob = False          # a glob character from quoted text / a live one, in the word being read
    ansi = False                   # the word being read has `$'…'` text (`_Word.escaped`)
    skip = False                   # the next word is a redirect's file
    heredocs: list[tuple[bool, str, bool]] = []      # (strip tabs, delimiter, the body expands)
    want_delim: bool | None = None
    cmd_start = 0                  # where the command being read starts in `out`

    def lost() -> tuple[list, bool]:
        del out[cmd_start:]
        return out, True

    def end_word() -> None:
        nonlocal buf, started, tilde, skip, want_delim, brace, quoted, qglob, aglob, ansi
        if started:
            text = "".join(buf)
            if want_delim is not None:
                # #1266 review 3: bash decodes a `$'…'` delimiter, which isn't decoded here: None, so the line is lost
                heredocs.append((want_delim, None if ansi else text, not quoted))
                want_delim = None
            elif skip:
                skip = False
            else:
                out.append(_Word(text, tilde, brace, qglob and not aglob, qglob and (aglob or brace), ansi))
        buf, started, tilde, brace, quoted, qglob, aglob, ansi = [], False, False, False, False, False, False, False

    def quoted_text(text: str) -> None:
        nonlocal qglob
        buf.append(text)
        qglob = qglob or any(g in text for g in "*?[")

    def words_since() -> int:
        return sum(1 for t in out[cmd_start:] if isinstance(t, _Word))

    if "\x00" in command:
        return out, True
    try:
        while i < n:
            c = command[i]
            if c in " \t":
                end_word()
                i += 1
            elif c == "\\":
                if i + 1 < n and command[i + 1] == "\n":
                    i += 2                                     # a continued line
                    continue
                quoted_text(command[i + 1] if i + 1 < n else "")
                started = quoted = True
                i += 2
            elif c == "'":
                q = command.find("'", i + 1)
                if q < 0:
                    return lost()
                quoted_text(command[i + 1:q])
                started = quoted = True
                i = q + 1
            elif c == "$" and i + 1 < n and command[i + 1] == "$":
                buf.append("$$")                               # the shell's PID: `$$'…'` is `$$` then a plain `'…'`
                started = True
                i += 2
            elif c == "$" and i + 1 < n and command[i + 1] == "'":
                # $'…': delimited as bash's lexer does (a backslash pairs with the next character; the first unpaired
                # `'` ends it), its body kept as written and the word marked: its escapes are never decoded here
                # (#1266 review 2-5: two rounds of decoding them missed `\c'`, `\x{HH}` and NUL), so a delete of it
                # is refused (`_judge`)
                j = i + 2
                while j < n and command[j] != "'":
                    j += 2 if command[j] == "\\" else 1
                if j >= n:
                    return lost()
                quoted_text(command[i + 2:j])
                started = quoted = ansi = True
                i = j + 1
            elif c == '"' or c == "$" and i + 1 < n and command[i + 1] == '"':
                start = i + 1 if c == '"' else i + 2
                end = _dquote_end(command, start - 1)
                if end > n:
                    return lost()
                inner = command[start:end - 1]
                k = 0
                while k < len(inner):                          # its substitutions, read as subshells
                    if inner[k] == "\\":
                        k += 2
                    elif inner.startswith("$((", k):
                        k = _balanced(inner, k + 1, "(", ")")
                    elif inner.startswith("$(", k):
                        e = _balanced(inner, k + 1, "(", ")")
                        out.append(_Sub(inner[k + 2:e - 1]))
                        k = e
                    elif inner[k] == "`":
                        q = inner.find("`", k + 1)
                        e = len(inner) if q < 0 else q + 1
                        out.append(_Sub(inner[k + 1:e - 1]))
                        k = e
                    else:
                        k += 1
                quoted_text(re.sub(r'\\([$`"\\])', r"\1", inner.replace("\\\n", "")))
                started = quoted = True
                i = end
            elif c == "#" and not started:
                nl = command.find("\n", i)
                i = n if nl < 0 else nl
            elif c == "$" and command.startswith("$((", i):
                j = _balanced(command, i + 1, "(", ")")        # arithmetic: no command in it
                buf.append(command[i:j])
                started = True
                i = j
            elif c == "$" and i + 1 < n and command[i + 1] in "({":
                j = _balanced(command, i + 1, command[i + 1], ")" if command[i + 1] == "(" else "}")
                if command[i + 1] == "{" and "$'" in command[i:j]:
                    return lost()                              # review 3: `${x:-$'\'}'}`, not delimited here
                if command[i + 1] == "(":
                    out.append(_Sub(command[i + 2:j - 1]))
                buf.append(command[i:j])
                started = True
                i = j
            elif c == "`":
                q = command.find("`", i + 1)
                if q < 0:
                    return lost()
                out.append(_Sub(command[i + 1:q]))
                buf.append(command[i:q + 1])
                started = True
                i = q + 1
            elif c in "<>" and i + 1 < n and command[i + 1] == "(":
                j = _balanced(command, i + 1, "(", ")")        # a process substitution: a subshell, never a file
                out.append(_Sub(command[i + 2:j - 1]))
                buf.append(command[i:j])
                started = True
                i = j
            elif c in "<>" or c == "&" and i + 1 < n and command[i + 1] == ">":
                if started and "".join(buf).isdigit():
                    buf, started = [], False                   # `2>`: the fd number belongs to the redirect
                end_word()
                for op in ("<<<", "<<-", "&>>", "<<", ">>", ">|", ">&", "<&", "<>", "&>", "<", ">"):
                    if command.startswith(op, i):
                        break
                if op == "&>>":
                    return lost()                              # bash 4's; a syntax error in the Mac's bash 3.2
                i += len(op)
                if op in ("<<", "<<-"):
                    want_delim = op == "<<-"
                else:
                    skip = True
            elif c == "~" and not started:
                buf.append(c)
                started = tilde = True
                i += 1
            elif c == "{" and not quoted:
                end = i + 1                                    # a brace expansion lies within its word: no blank in it
                while end < n and command[end] not in " \t\n;&|<>()":
                    end += 1
                inner = command[i + 1:end]
                close = inner.find("}")
                if close > 0 and ("," in inner[:close] or ".." in inner[:close]):
                    brace = True                               # a brace expansion (`{a,b}`, `{1..3}`)
                buf.append(c)
                started = True
                i += 1
            else:
                op = next((o for o in _OPS if command.startswith(o, i)), None)
                if op is None:
                    buf.append(c)
                    aglob = aglob or c in "*?["
                    started = True
                    i += 1
                    continue
                if op == "(" and (started or words_since()):
                    return lost()                              # `name()`, `x=(…)`: not a subshell
                if op == "(" and command.startswith("((", i):
                    return lost()                              # arithmetic, whose `<<` is no heredoc
                if op in ("|&", ";;"):
                    return lost()                              # bash 3.2 (the Mac's /bin/bash) can't parse either here
                end_word()
                out.append(";" if op == ";;" else op)
                i += len(op)
                cmd_start = len(out)
                if op == "\n":
                    if any(delim is None for _, delim, _ in heredocs):
                        return lost()
                    for strip, delim, expands in heredocs:     # each heredoc's body: data, up to its delimiter line
                        body_start = i
                        while i < n:
                            nl = command.find("\n", i)
                            line = command[i:n if nl < 0 else nl]
                            i = n if nl < 0 else nl + 1
                            if (line.lstrip("\t") if strip else line) == delim:
                                break
                        if expands:                            # its substitutions run, where the command runs
                            body, _ = _lex_subs(command[body_start:i])
                            out[cmd_start - 1:cmd_start - 1] = body
                            cmd_start = len(out)
                    heredocs = []
        end_word()
        if want_delim is not None or skip:
            return lost()
        return out, False
    except _TooDeep:
        return lost()                                      # nesting past the bound: the last whole command stands


def _lex_subs(text: str) -> tuple[list, bool]:
    """The substitutions in an unquoted heredoc's body (the rest of it is data)."""
    subs, k = [], 0
    while k < len(text):
        if text[k] == "\\":
            k += 2
        elif text.startswith("$((", k):
            k = _balanced(text, k + 1, "(", ")")
        elif text.startswith("$(", k):
            e = _balanced(text, k + 1, "(", ")")
            subs.append(_Sub(text[k + 2:e - 1]))
            k = e
        elif text[k] == "`":
            q = text.find("`", k + 1)
            e = len(text) if q < 0 else q + 1
            subs.append(_Sub(text[k + 1:e - 1]))
            k = e
        else:
            k += 1
    return subs, False


@dataclass
class _Ctx:
    root: Path | None
    root_id: tuple | None
    scratch: list
    scratch_ids: set
    protected: list
    protected_ids: set
    outside: list = field(default_factory=list)
    held: list = field(default_factory=list)
    critical: list = field(default_factory=list)    # #1266 row 2: `Reach.critical`
    unsure: bool = False
    targets: int = 0
    changed: set = field(default_factory=set)       # HOME, CDPATH… set on the line: `~` or a bare `cd` not read after
    deadline: float = 0.0                           # `_BUDGET_S` from the start of the call
    listed: int = 0                                 # folder entries a glob walk has looked at, over the whole line
    chained: bool = False                           # a `cd` after `&&` moved the folder for the rest of its chain only
    only_cds: bool = True                           # every element of the current `&&` chain so far is a `cd`
    private_ids: set | None = None                  # the folders macOS asks before listing (`_private_ids`), lazily
    plain: list = field(default_factory=list)       # outside targets that would get the card (none refused)


class _Budget(Exception):
    """`reach` ran out of its time or listing budget: what it read so far stands; the rest adds nothing."""


#: What one `reach` may spend: a time budget, and folder entries listed by glob walks over the whole line (never in a
#: folder outside the work folder). Past either, the line is unsure (main's card).
_BUDGET_S = 0.5
_MAX_LISTED = 4096


#: #1207 (round 4): folders macOS protects with a privacy prompt on listing, below home. The walk never lists one, or
#: anything inside one: judged by identity (a link to one, another spelling, a case variant), so a walk that needs one
#: is unsure (main's card).
_PRIVATE = ("Desktop", "Documents", "Downloads", "Pictures", "Movies", "Music", "Library/Mobile Documents",
            "Library/Mail", "Library/Messages", "Library/Safari", "Library/Containers", "Library/Group Containers",
            "Library/Application Support/AddressBook", "Library/Calendars")


def _private_ids(ctx: "_Ctx") -> set:
    """The identities of `_PRIVATE`, except one that holds the working folder (the run already works there)."""
    if ctx.private_ids is None:
        home = Path(os.path.expanduser("~"))
        holding = {_id(p) for p in (ctx.root, *ctx.root.parents)} if ctx.root is not None else set()
        ctx.private_ids = {i for i in (_id(home / name) for name in _PRIVATE) if i and i not in holding}
    return ctx.private_ids


def _in_private(real: Path, ctx: "_Ctx") -> bool:
    ids = _private_ids(ctx)
    return any(_id(p) in ids for p in (real, *real.parents))


def _names(folder: str, ctx: "_Ctx") -> list[str]:
    """`folder`'s names, streamed: past `_MAX_LISTED` entries over the line it stops at once (`_Budget`), whatever the
    folder's size."""
    names = []
    with os.scandir(folder) as found:
        for entry in found:
            ctx.listed += 1
            if ctx.listed > _MAX_LISTED:
                raise _Budget
            names.append(entry.name)
    _tick(ctx)
    return names


def _tick(ctx: "_Ctx") -> None:
    import time
    if time.monotonic() > ctx.deadline:
        raise _Budget


def reach(command: str, cwd: Path | None, also: tuple = (), swappable: tuple = ()) -> Reach:
    """Where each target of each delete in `command` resolves, as the kernel would reach it from the working folder's
    real path. The line is split as the shell splits it (`_lex`); `cd`, `pushd` and subshells set the folder a later
    delete runs in, kept as the shell keeps it (logical: `cd link && cd ..` is back where it started) and resolved only
    to judge a target; a substitution is read as a subshell where it stands. A target's folder is resolved, links and
    then `..`, and the name kept (a link is the entry itself; `link/` reaches through it); a glob's or a `find`'s
    folder is what it deletes inside. Inside, outside and Arslan's own data are told by path and by identity. What the
    reader can't follow adds nothing to `outside` or `protected` (the gate then shows main's card), and what it read
    before that keeps its verdict. `also`: folders that count as inside too (the run's own temp folder and the commands
    cache, whose deletes keep main's rules). `swappable`: more folders a sandboxed command can write, which count only
    for `_swappable` (D3's /tmp and /var/tmp for a command that leaves the sandbox: outside for it, but a link a
    sandboxed command planted there may be re-pointed before the click; max review of 381d48d26, P2-1)."""
    root = Path(os.path.realpath(cwd)) if cwd is not None else None
    scratch = [Path(os.path.realpath(a)) for a in also if a]
    protected = _protected()
    import time
    ctx = _Ctx(root, _id(root) if root is not None else None, scratch, {i for i in map(_id, scratch) if i},
               protected, {i for i in map(_id, protected) if i}, deadline=time.monotonic() + _BUDGET_S)
    try:
        _read(command, root, ctx, 0)
    except _Budget:
        ctx.unsure = True                           # out of budget: what was read stands, the rest adds nothing
    except Exception:  # noqa: BLE001 — #1207 (P-b): nothing in the reader raises out of the gate
        import logging
        logging.getLogger(__name__).exception("reach: the delete reader failed; the line is unsure")
        ctx.unsure = True
    if ctx.plain and (ctx.unsure or not plain_delete_line(command) or _swappable(command, root, [*scratch, *(Path(os.path.realpath(a)) for a in swappable if a)])):
        # #1266 review 6 (the coordinator's allowlist, replacing reviews 5-6's command count, a denylist of shell
        # shapes that kept missing a command hidden where the reader doesn't count one): outside the working folder
        # the card is only for a line that is, as written, one plain delete (`plain_delete_line`). Anything else
        # there (a `find`, another command, a substitution, arithmetic, a redirect, an assignment...) is refused, as
        # main refused every delete outside. Review 7: nor when a target couldn't be placed (B1: `rm -rf ~/x "$HOME//"`
        # would ride on `~/x`'s card; out of time too), or a path goes through a folder a sandboxed command can write
        # (B3, `_swappable`: a link there may be re-pointed between the card and the click).
        ctx.critical.extend(shown + ALONE for shown in ctx.plain)
    return Reach(tuple(ctx.outside), tuple(ctx.held), ctx.unsure, tuple(ctx.critical))


def _read(command: str, here: Path | None, ctx: _Ctx, depth: int) -> None:
    """Read `command` from the folder `here` (logical), adding to `ctx`. A subshell's changes of folder stay in it; so
    do a pipeline part's and a background job's, a compound command (`{ }`, a loop, `if`) included; a `cd` that may not
    run (in a loop or `if`, after `&&`, `||` or `!`) leaves the folder unknown after it."""
    if depth > _MAX_DEPTH:
        ctx.unsure = True
        return
    tokens, lost = _lex(command)
    ctx.unsure |= lost
    stack: list[Path | None] = []
    blocks: list[tuple[str, Path | None, bool]] = []    # (kind, the folder before it, whether it is piped into)
    words: list[_Word] = []
    before = None                                   # the operator before the command being read
    for token in tokens:
        _tick(ctx)
        if isinstance(token, _Sub):
            _read(token.text, here, ctx, depth + 1)
            continue
        if isinstance(token, _Word):
            words.append(token)
            continue
        here, stop = _command(words, here, ctx, before, token, blocks)
        words = []
        if stop:
            ctx.unsure = True
            return
        if token in (";", "\n", "&") and ctx.chained:
            here, ctx.chained = None, False          # the chain ended: whether its `cd` ran isn't known
        if token == "(":
            stack.append(here)
        elif token == ")":
            if not stack:
                ctx.unsure = True
                return
            here = stack.pop()
        before = token
    if _command(words, here, ctx, before, None, blocks)[1]:
        ctx.unsure = True


def _command(words: list[_Word], here: Path | None, ctx: _Ctx, before, after, blocks: list) -> tuple[Path | None, bool]:
    """A simple command with the compound words around it: `if`/`while`/`until`/`for`/`{` open a block, `fi`/`done`/`}`
    close one (a block piped into, or out of, or run in the background, leaves the folder as it was before it)."""
    piped = before in ("|", "|&")
    i, negated = 0, False
    while i < len(words):
        t = words[i].text
        if t in ("if", "while", "until"):
            blocks.append(("cond", here, piped))
        elif t in ("for", "select"):
            blocks.append(("cond", here, piped))
            return here, False                      # the loop's own words: no command
        elif t == "{":
            blocks.append(("group", here, piped))
        elif t in ("fi", "done", "}"):
            if not blocks:
                return here, True                   # a closer with nothing open: not followed
            _kind, was, piped_in = blocks.pop()
            if piped_in or after in ("|", "|&", "&"):
                here = was                          # the whole block ran in a subshell
            elif after == "||" and here != was:
                here = None                         # what follows runs only if the block failed: where isn't known
        elif t == "!":
            negated = True
        elif t not in ("then", "do", "else", "elif"):
            break
        i += 1
    cond = negated or before == "||" or any(kind == "cond" for kind, _, _ in blocks)
    rest = words[i:]
    is_cd = bool(rest) and os.path.basename(rest[0].text) in ("cd", "pushd", "popd")
    if before == "&&" and is_cd:
        if ctx.only_cds:
            ctx.chained = True                      # it moves the folder for the rest of this `&&` chain
        else:
            cond = True                             # after a command whose outcome isn't known: it may not run
    if before in ("&&", "||"):
        ctx.only_cds = ctx.only_cds and is_cd
    elif rest:
        ctx.only_cds = is_cd                        # a new chain
    return _act(rest, here, ctx, before, after, cond)


def _act(words: list[_Word], here: Path | None, ctx: _Ctx, before, after, cond: bool = False) -> tuple[Path | None, bool]:
    """One simple command: (the folder after it, whether the reader stops here)."""
    if not words:
        return here, False
    names = _command_words(words)
    if names is None:
        return here, True                           # `env -C`, `sudo -u`: where it runs isn't read
    assigned = {m.group(1) for w in words if (m := _ASSIGN.match(w.text))} & _STATE
    if not names:
        ctx.changed |= assigned                     # `HOME=x;`: from here on, `~` (or a bare `cd x`) isn't read
        return here, False
    first = names[0]
    name = os.path.basename(first.text)
    if name in _LOST or first.brace:
        return here, True
    alone = before in ("|", "|&") or after in ("|", "|&", "&")    # a pipeline's part or a background job: a subshell
    if name in ("export", "declare", "typeset", "readonly", "local", "unset"):
        ctx.changed |= {(m.group(1) if (m := _ASSIGN.match(w.text)) else w.text) for w in names[1:]} & _STATE
        return here, False
    if name in ("cd", "pushd", "popd"):
        if alone:
            return here, False
        if name == "pushd" and any(w.text == "-n" for w in names[1:]):
            return here, False                      # -n: the stack only
        moved = None if name == "popd" or assigned & {"CDPATH", "HOME"} else _changed_to(names[1:], here, ctx.changed)
        return (None if after == "||" or cond else moved), False    # it may not have run, or not have moved
    phys = Path(os.path.realpath(here)) if here is not None else None
    if name == "xargs" and any(os.path.basename(w.text) in _DELETERS for w in names[1:]):
        ctx.unsure = True
    elif name in _DELETERS:
        for given in _operands(names[1:]):
            words_ = _expanded(given, phys, ctx)
            if words_ is None:
                ctx.unsure = True
                continue
            for word in words_:
                if not _judge(word, phys, ctx, inner=False):
                    return here, True
    elif name == "find":
        starts, deletes, follows, only, execs, execdir, heads = _find(names[1:])
        if deletes or execs or execdir:
            if follows or execdir:
                ctx.unsure = True                   # -L walks through links; -execdir's names are each match's
            for word in _find_starts(starts, phys, ctx) if deletes and not follows else []:
                if word is None:
                    ctx.unsure = True
                    continue
                spelt = os.path.join(phys or "/", os.path.expanduser(word.text) if word.tilde else word.text)
                if not heads and not word.text.endswith("/") and os.path.islink(spelt):
                    if not _judge(word, phys, ctx, inner=False):    # a start that is a link: find removes the link
                        return here, True
                    continue
                got, kind = _resolved(dataclasses.replace(word, text=word.text.rstrip("/") + "/"
                                                          if word.text != "/" else "/"), phys)
                if word.escaped:
                    _judge(word, phys, ctx, inner=False)        # refused: see `_Word.escaped`
                elif got is not None and only and word.text not in (".", "./") and (
                        got == ctx.root or ctx.root_id is not None and _id(got) == ctx.root_id):
                    # `find <it> -delete` removes it too: the working folder is a critical path (#1266 review 2-4),
                    # however it is spelled (by identity, review 3: another letter case, `/System/Volumes/Data/…`)
                    ctx.critical.append(f"{got} (the working folder itself)")
                elif not _judge(word, phys, ctx, inner=True, resolved=(got, kind)):
                    return here, True
            for word in execs:
                if not _judge(word, phys, ctx, inner=False):
                    return here, True
    return here, False


def _find_starts(starts: list[_Word], cwd: Path | None, ctx: _Ctx) -> list[_Word | None]:
    """find's start paths as bash hands them over: a glob walked on disk (`_walk`: each match, never the folder it is
    in; none: bash passes it as it is, and find finds nothing), a brace list as `_expanded` reads it. None for one that
    can't be read."""
    out: list[_Word | None] = []
    for word in starts:
        words = _expanded(word, cwd, ctx)
        if words is None:
            out.append(None)
            continue
        for w in words:
            raw = os.path.expanduser(w.text) if w.tilde and (w.text == "~" or w.text.startswith("~/")) else w.text
            if w.literal or not _GLOBBED.search(raw) or "$" in raw or "`" in raw:
                out.append(w)
                continue
            walked = _walk(raw, cwd, ctx)
            out += [None] if walked is None else [_Word(w.text + ("/" if raw.endswith("/") else ""), False, literal=True,
                                                        walked=w.walked) for w in walked]
    return out


_BRACE = re.compile(r"^([^{}]*)\{([^{}]*,[^{}]*)\}(.*)$")
_MAX_EXPANDED = 256


def _expanded(word: _Word, cwd: Path | None, ctx: _Ctx, depth: int = 0) -> list[_Word] | None:
    """`word` as bash expands it before `rm` sees it, where that can be read: a brace list (`{build,/x}`, each part then
    expanded as its own word: a leading `~` included), and a glob in a folder on the way (`*/name`, matched on disk
    now, as bash will; with no match bash passes it as it is, and that deletes nothing). Anything else is returned as
    it is (a glob in the last name is judged by the folder it reaches into). None when it can't be read (nested or
    ranged braces, a variable, too many matches)."""
    text = word.text
    if word.escaped:
        return [word]                               # judged as written, so refused (`_Word.escaped`)
    if word.mixed:
        return None
    if word.brace:
        m = _BRACE.match(text)
        if m is None or depth > 3 or ".." in m.group(2) and "," not in m.group(2):
            return None
        out = []
        for part in m.group(2).split(","):
            spelt = m.group(1) + part + m.group(3)
            sub = _Word(spelt, word.tilde or not m.group(1) and part.startswith("~"), "{" in spelt and "," in spelt)
            got = _expanded(sub, cwd, ctx, depth + 1)
            if got is None:
                return None
            out += got
        return out if len(out) <= _MAX_EXPANDED else None
    raw = os.path.expanduser(text) if word.tilde and (text == "~" or text.startswith("~/")) else text
    parts = raw.rstrip("/").split("/")
    if word.literal or not (_GLOBBED.search("/".join(parts[:-1])) or raw.endswith("/") and _GLOBBED.search(parts[-1])) \
            or "$" in raw or "`" in raw:
        return [word]                               # a glob in the last name: judged by the folder it reaches into
    walked = _walk(raw, cwd, ctx)
    return None if walked is None else [_Word(w.text + ("/" if raw.endswith("/") else ""), False, literal=True,
                                              walked=w.walked) for w in walked]


_GLOBBED = re.compile(r"[*?\[]")


def _walk(raw: str, cwd: Path | None, ctx: _Ctx) -> list[_Word] | None:
    """A glob's matches on disk, walked as bash walks it (a pattern starting with `.` also matches `.` and `..`, as
    the Mac's bash 3.2 does), bounded over the whole line (`_MAX_LISTED` entries, and the time budget). A folder is
    listed only inside the work folder (or the run's temp and cache): a glob whose fixed folder resolves outside is
    judged outside from the pattern alone (that folder, as a target), never listed. #1207 (audit, round 4): a folder the
    walk reached through a match (a link inside leading outside) is never listed either, and only a listing there could
    tell what bash hands over, so the word is unsure (None), never refused. A pattern ending in `/` matches folders only
    (links to folders included), as bash's does. None when it can't be read."""
    import fnmatch
    if not os.path.isabs(raw) and cwd is None or ctx.root is None:
        return None
    parts = (raw if os.path.isabs(raw) else os.path.join(cwd, raw)).rstrip("/").split("/")
    first = next(i for i, part in enumerate(parts) if _GLOBBED.search(part))
    found = ["/".join(parts[:first]) or "/"]
    for k in range(first, len(parts)):
        part, step = parts[k], []
        for folder in found:
            if not _GLOBBED.search(part):
                step.append(f"{folder.rstrip('/')}/{part}")
                continue
            real = Path(os.path.realpath(folder))
            if not (_within(real, ctx.root) or _under(real, {ctx.root_id})
                    or any(_within(real, a) for a in ctx.scratch) or _under(real, ctx.scratch_ids)):
                if k > first:
                    return None                                 # reached through a match: unsure, never listed
                return [_Word(str(real) + "/", False, literal=True, walked=part)]  # never listed: the folder itself
            if _in_private(real, ctx):
                return None                                     # macOS would ask first: never listed, unsure
            try:
                names = _names(folder, ctx)
            except OSError:
                continue
            if part.startswith("."):
                names += [".", ".."]
            step += [f"{folder.rstrip('/')}/{name}" for name in names
                     if (part.startswith(".") or not name.startswith(".")) and fnmatch.fnmatchcase(name, part)]
        found = step if k == len(parts) - 1 and not raw.endswith("/") else [f for f in step if os.path.isdir(f)]
    return [_Word(f, False, literal=True) for f in sorted(found) if os.path.lexists(f)]


def _judge(word: _Word, cwd: Path | None, ctx: _Ctx, *, inner: bool, resolved=None) -> bool:
    """Add `word`'s verdict to `ctx`; False past the bound on targets read. Raises `_Budget` past the time budget."""
    ctx.targets += 1
    _tick(ctx)
    if ctx.targets > _MAX_TARGETS:
        ctx.unsure = True
        return False
    if word.tilde and "HOME" in ctx.changed:
        ctx.unsure = True                           # `~` after `HOME=…` on the same line
        return True
    if word.escaped:
        ctx.critical.append(word.text + ESCAPED)
        return True
    got, kind = resolved if resolved is not None else _resolved(word, cwd)
    if got is None:
        ctx.unsure = True
        return True
    inner = inner or kind == "glob"
    root, root_id = ctx.root, ctx.root_id
    if any(_within(got, p) for p in ctx.protected) or _under(got, ctx.protected_ids) or \
            not inner and touches_protected(got) or kind == "glob" and _matches_protected(word, got, ctx):
        ctx.held.append(str(got))
    elif any(_within(got, a) for a in ctx.scratch) or _under(got, ctx.scratch_ids):
        return True                                 # the run's temp or cache: main's rules
    elif root is None or not (_within(got, root) or _under(got, {root_id})) or \
            not inner and (got == root or root_id is not None and _id(got) == root_id):
        shown = (f"{got}/{word.text.rsplit('/', 1)[-1]}" if kind == "glob"
                 else str(got) + {"link": " (a link)", "via": " (through a link)"}.get(kind, ""))
        if inner and kind != "glob" and not word.walked and touches_protected(got):
            # #1266 review 3 (B2): outside the working folder a `find` walks all of `got`, and what its expression
            # picks there can't be told from the text, so a start that holds Arslan's data at any depth is refused
            # (`find ~/Library -name Cache -delete`), as a delete of it. A glob: `_matches_protected`.
            ctx.held.append(str(got))
            return True
        ctx.outside.append(shown)
        if _critical(got, ctx):
            ctx.critical.append(shown)
        elif word.walked or _UNFOLLOWED.search(word.text) or _dots(word.text):
            # #1266 review 4 (redesign, an allow shape): outside the working folder a pattern gets a card only in the
            # one shape read whole: a glob in the last name alone, `*` and `?` only (`_matches_protected` then
            # compares it as bash does, dot names aside, the safe way). Anything else is refused, as main refused
            # every delete outside: a glob with names after it (`*/../..`, a link it matches) or a `find` started at
            # one (`_Word.walked`, which a glob ending in `/` is too: a link it matches would be followed), and `[`, `]`, `{`, `}`
            # anywhere (`[^…]`, `[[:upper:]]`, a brace list the lexer didn't mark).
            # Review 5 (P3-3): a last name that matches `.` or `..` (`.*`, `.?`): bash hands those over.
            ctx.critical.append(shown + UNFOLLOWED)
        else:
            ctx.plain.append(shown)
    return True


def _dots(text: str) -> bool:
    import fnmatch
    last = text.rstrip("/").rsplit("/", 1)[-1]
    return last.startswith(".") and any(c in last for c in "*?") and (
        fnmatch.fnmatchcase(".", last) or fnmatch.fnmatchcase("..", last))


#: How `reach` marks a target written with `$'…'` in `critical` (`_Word.escaped`), for `refusal`'s words.
ESCAPED = " (written with $'…' escapes)"
#: #1266 review 4: how it marks an outside pattern it doesn't follow (`_judge`), and what that is.
UNFOLLOWED = " (a pattern Arslan doesn't follow outside the working folder)"
_UNFOLLOWED = re.compile(r"[\[\]{}]")
#: #1266 review 5: how it marks an outside target on a line that isn't one plain delete (`reach`).
ALONE = " (outside the working folder, only a delete on its own line is asked)"

#: #1266 review 6 (the coordinator's allowlist): outside the working folder the card is only for a line of exactly
#: this shape, decided on the raw text alone: optionally `cd <literal path> &&`, then one `rm`, `rmdir`, `unlink`
#: or `trash` with flags from `_PLAIN_FLAGS` and literal operands (`_plain_operand`). Anything else outside is refused, as main
#: refused every delete outside.
_PLAIN_PROGRAMS = ("rm", "rmdir", "unlink", "trash")
_PLAIN_FLAGS = {"rm": re.compile(r"-[rRfvidIPx]+"), "rmdir": re.compile(r"-v"), "unlink": None, "trash": re.compile(r"-v")}
#: Plain characters a word may hold outside quotes; `*` and `?` (a glob), `\` (escaping the next character), quotes
#: and `~` are read on their own. Review 7 (B1): no `$` at all, not even `$HOME`: `reach` can't place a variable's
#: value, and an operand it can't place must never ride on another's card.
_PLAIN_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._/+=,:@%-")
#: Redirects that only discard output, read as whole words: `rm -f x 2>/dev/null`.
_DISCARDS = frozenset({"2>/dev/null", ">/dev/null", "2>&1"})


def without_discards(line: str) -> str | None:
    """The line with its discarding redirects (`_DISCARDS`) taken out, each only as a whole word outside any quote;
    None when one is written inside a quote (#1268 design B review 1, F2: `"/Volumes/My 2>/dev/null Passport"` was
    one path to the lexer and another once the words were dropped)."""
    kept, single, double = [], False, False
    for word in line.strip(" ").split(" "):
        if word in _DISCARDS:
            if single or double:
                return None
            continue
        kept.append(word)
        k = 0
        while k < len(word):
            c = word[k]
            if c == "'" and not double:
                single = not single
            elif c == '"' and not single:
                double = not double
            elif c == "\\" and not single:
                k += 1
            k += 1
    return " ".join(kept)


def _plain_words(line: str) -> list[list[tuple[str, bool]]] | None:
    """The line's words, each a list of (character, quoted), or the `&&` token as [("&&", False)]; None for anything
    outside the allowlist: a control character or newline, a character outside `_PLAIN_CHARS` unquoted, a backquote,
    a backslash, `$` or `!` in double quotes, a `~` unquoted anywhere but at a word's start before an unquoted `/`, a
    space or the end (review 7, B2: bash expands no `~` a quote or backslash follows, `~""/x` is `./~/x`), an
    unterminated quote, an `&` other than a lone `&&`."""
    if any(ord(c) < 0x20 or c == "\x7f" for c in line):
        return None
    words: list[list[tuple[str, bool]]] = []
    word: list[tuple[str, bool]] | None = None
    i, n = 0, len(line)

    def start():
        nonlocal word
        if word is None:
            word = []
            words.append(word)
        return word

    while i < n:
        c = line[i]
        if c == " ":
            word = None
            i += 1
        elif c == "&":
            if line[i:i + 2] != "&&" or word is not None or (i + 2 < n and line[i + 2] != " "):
                return None
            words.append([("&&", False)])
            i += 2
        elif c == "'":
            end = line.find("'", i + 1)
            if end < 0:
                return None
            w = start()
            w.extend((ch, True) for ch in line[i + 1:end])
            i = end + 1
        elif c == '"':
            end = line.find('"', i + 1)
            if end < 0:
                return None
            inner = line[i + 1:end]
            if any(ch in inner for ch in "`\\!$"):
                return None
            start().extend((ch, True) for ch in inner)
            i = end + 1
        elif c == "\\":
            if i + 1 >= n:
                return None
            start().append((line[i + 1], True))
            i += 2
        elif c == "~" and (word is not None or line[i + 1:i + 2] not in ("/", " ", "")):
            return None
        elif c in _PLAIN_CHARS or c in "*?~":
            start().append((c, False))
            i += 1
        else:
            return None
    return words


def _plain_operand(word: list[tuple[str, bool]], *, glob: bool) -> bool:
    """A literal operand: `~` only as the first character and followed by `/` or the end (not `~user`; `_plain_words`);
    `*`/`?` unquoted only in the last name (`glob`), which then must not match `.` or `..` nor
    end in `/`; never empty, never starting with `-`."""
    if not word or word[0][0] == "-" and not word[0][1]:
        return False
    text = [c for c, _ in word]
    for k, (c, quoted) in enumerate(word):
        if c == "~" and not quoted:
            if k != 0 or (len(word) > 1 and word[1][0] != "/"):
                return False
    globbed = [k for k, (c, quoted) in enumerate(word) if c in "*?" and not quoted]
    if not globbed:
        return True
    if not glob:
        return False
    slashes = [k for k, (c, _) in enumerate(word) if c == "/"]
    if slashes and slashes[-1] > globbed[0]:
        return False                                  # a glob with names after it, or ending in `/`
    import fnmatch
    last = "".join(text[(slashes[-1] + 1 if slashes else 0):])
    return not last.startswith(".") or not (fnmatch.fnmatchcase(".", last) or fnmatch.fnmatchcase("..", last))


def plain_delete_line(line: str) -> bool:
    """Whether the whole line is one plain delete Arslan may ask for outside the working folder (see `_PLAIN_FLAGS`).
    The only redirects read are whole words that discard output (`_DISCARDS`); any other is refused."""
    return _plain_parts(line) is not None


def _plain_parts(line: str) -> tuple[tuple[str, bool] | None, list[tuple[str, bool]]] | None:
    """`plain_delete_line`'s reading: (the `cd` path or None, the operands), each as (its text, whether it starts
    with a `~` bash expands); None when the line isn't one plain delete."""
    plain = without_discards(line)
    words = _plain_words(plain) if plain is not None else None
    if not words:
        return None
    texts = ["".join(c for c, _ in w) for w in words]
    bare = [all(not q for _, q in w) for w in words]
    cd = None
    if texts[0] == "cd" and bare[0]:
        if len(words) < 4 or texts[2] != "&&" or not _plain_operand(words[1], glob=False) or texts[1].startswith("-"):
            return None
        cd = (texts[1], words[1][0] == ("~", False))
        words, texts, bare = words[3:], texts[3:], bare[3:]
    if "&&" in texts or not words or not bare[0] or texts[0] not in _PLAIN_PROGRAMS:
        return None
    flags, k = _PLAIN_FLAGS[texts[0]], 1
    while k < len(words) and texts[k].startswith("-") and bare[k]:
        if flags is None or not flags.fullmatch(texts[k]):
            return None
        k += 1
    operands = words[k:]
    if not operands or not all(_plain_operand(w, glob=True) for w in operands):
        return None
    return cd, [(texts[m], words[m][0] == ("~", False)) for m in range(k, len(words))]


def _swappable(line: str, root: Path | None, scratch) -> bool:
    """#1266 review 7 (B3): whether a path of this plain delete (`_plain_parts`) goes through a name in a folder a
    command in the sandbox can write (the working folder, the run's temp and cache folders): what is there when the
    card is read may be a link to somewhere else when the click runs the line (a command left running re-points it),
    so such a delete outside is refused, as main refused every delete outside. A name the line deletes itself is
    not gone through (`rm -rf link` removes the link), unless written with a `/` after it. True when unsure."""
    parts = _plain_parts(line)
    if parts is None:
        return True
    # delta max review of b18eb018c: by identity (`_under`), never by spelling: `/PRIVATE/tmp`, `/private/TMP` and
    # `/System/Volumes/Data/private/tmp` are /tmp, and `../PROJ` the working folder, on the Mac's case-blind disk
    place_ids = {i for i in (_id(p) for p in (root, *scratch) if p is not None) if i is not None}

    def through(text: str, tilde: bool, start: Path | None, *, whole: bool) -> Path | None:
        if tilde:
            text = os.path.expanduser("~") + text[1:]
        here = Path("/") if text.startswith("/") else start
        if here is None:
            return None                                     # relative, with no folder to start from
        names = [n for n in text.split("/")]
        last = len(names) - 1
        while last > 0 and names[last] == "":
            last, whole = last - 1, True                    # a `/` after the last name: it is gone through
        for k, name in enumerate(names[:last + 1]):
            if name in ("", "."):
                continue
            if name == "..":
                here = here.parent
                continue
            if k == last and not whole:
                break
            if _under(here, place_ids):
                return None
            here = Path(os.path.realpath(here / name))
        return here

    base = root
    if parts[0] is not None:
        base = through(*parts[0], root, whole=True)
        if base is None:
            return True
    return any(through(text, tilde, base, whole=False) is None for text, tilde in parts[1])


_ROOT_FOLDERS = (Path("/System/Volumes"), Path("/System/Volumes/Data"), Path("/private/var"), Path("/private/etc"),
                 Path("/private/tmp"))


def _critical(got: Path, ctx: _Ctx) -> bool:
    """#1266 row 2 (the user's decision of 2026-12-12): Claude Code's critical paths for `rm` and `rmdir`, which no
    mode, card or rule lets a command delete here (https://code.claude.com/docs/en/permission-modes, "Critical
    paths"): the root folder, any folder directly in it, the home folder, a volume's root (a drive root's analogue on
    a Mac, the Data volume's included), and the working folder and every folder above it. For a glob or a `find`,
    `got` is the folder whose contents go, so `~/*`, `/usr/*` and `find ~ -name x -delete` are critical: what a find
    expression keeps can't be told from its text (`-mindepth 1`, `-delete -name x`, `-type f`), so a `find` over one is
    refused whatever it picks (#1266 review 4); a glob inside the working folder is inside and never gets here. The
    Data volume's own root (`/System/Volumes/Data`, which `ismount` doesn't report: it shares `/`'s device) and the
    real folders of the root's links (`/private/var`, `/private/etc`, `/private/tmp`) count by name (review 2, 6). Told by path and by identity, as `_judge` tells inside from outside."""
    home = Path(os.path.realpath(os.path.expanduser("~")))
    folders = {Path("/"), home, *_ROOT_FOLDERS, *(ctx.root.parents if ctx.root is not None else ()),
               *((ctx.root,) if ctx.root is not None else ())}
    ids = {i for i in map(_id, folders) if i}
    if got in folders or (got_id := _id(got)) is not None and got_id in ids:
        return True
    if os.path.ismount(got) or got.parent == Path("/") or _id(got.parent) == _id(Path("/")):
        return True                 # a volume's root, or a folder directly in the root folder
    return got.parent == Path("/System/Volumes/Data") or (
        (data := _id(Path("/System/Volumes/Data"))) is not None and _id(got.parent) == data)


def _matches_protected(word: _Word, got: Path, ctx: _Ctx) -> bool:
    """A glob's last name could match Arslan's own data, or a folder that holds it at any depth, in the folder it
    reaches into (`.arsl*`, `.[a-z]*`, `Application Support/*`, and `~/Library/*`, #1266 review 3 B2), compared
    without case, as the Mac's disk finds them."""
    import fnmatch
    pattern = word.text.rstrip("/").rsplit("/", 1)[-1].casefold()
    got_id = _id(got)
    for p in ctx.protected:
        for entry in (p, *p.parents):
            if entry.parent == entry:
                break
            if entry.parent == got or got_id is not None and _id(entry.parent) == got_id:
                if fnmatch.fnmatchcase(entry.name.casefold(), pattern):
                    return True
                break
    return False


def _command_words(words: list[_Word]) -> list[_Word] | None:
    """The command's own words: assignments and the words before a command that don't change where it deletes
    (`if`, `{`, `!`, `sudo`, `nice -n 5`, `timeout 5`, `env A=1`, `command`, `exec`) dropped. None when one of those
    changes where the command runs in a way not read (`env -C`, `sudo -u x`)."""
    i, assigned = 0, set()
    while i < len(words):
        text = words[i].text
        if (m := _ASSIGN.match(text)) and not words[i].brace:
            assigned.add(m.group(1))
            i += 1
        elif text == "time" and i + 1 < len(words) and words[i + 1].text == "-p":
            i += 2
        elif text == "nice":
            i += 1
            if i < len(words) and words[i].text == "-n":
                i += 2
            elif i < len(words) and re.fullmatch(r"-n?-?\d+", words[i].text):
                i += 1
        elif text == "timeout":
            i += 1
            while i < len(words) and words[i].text.startswith("-"):
                i += 2 if words[i].text in ("-s", "-k") else 1
            i += 1                                          # the duration
        elif text in ("env", "sudo"):
            i += 1
            if i < len(words) and words[i].text.startswith("-"):
                return None
        elif text == "command":
            i += 1
            if i < len(words) and words[i].text in ("-v", "-V"):
                return []                                   # a lookup: nothing runs
            if i < len(words) and words[i].text == "-p":
                i += 1
        elif text in ("caffeinate", "arch"):            # macOS launchers: their own options, then the command
            i += 1
            while i < len(words) and words[i].text.startswith("-"):
                i += 2 if words[i].text in ("-t", "-w", "-arch", "-e") else 1
        elif text == "exec":
            i += 1
            while i < len(words) and words[i].text in ("-a", "-c", "-l", "-cl", "-lc"):
                i += 2 if words[i].text == "-a" else 1
        elif text in _KEYWORDS:
            i += 1
        else:
            break
    return words[i:]


def _changed_to(args: list[_Word], here: Path | None, changed=frozenset()) -> Path | None:
    """Where `cd`/`pushd` goes, kept as the shell keeps it: logical (`..` taken from the folder as spelt, so `cd link
    && cd ..` is back where it started) unless `-P` (links first). None when it can't be told: `cd -`, `pushd +1`, a
    variable, or a place that isn't a folder (it fails, or bash falls back to another reading)."""
    physical, operands = False, []
    for k, word in enumerate(args):
        if word.text == "--":
            operands = args[k + 1:]
            break
        if word.text == "-P":
            physical = True
        elif word.text == "-L":
            physical = False
        elif word.text.startswith(("-", "+")) and word.text != "-":
            if word.text[1:].isdigit():
                return None                                 # pushd +1 / -1: the stack
            continue                                        # -e, -@: no effect on where
        else:
            operands = args[k:]
            break
    target = operands[0] if operands else _Word("~", True)
    if target.text == "-" or target.brace:
        return None
    if target.tilde and "HOME" in changed or "CDPATH" in changed and not os.path.isabs(target.text) and \
            not target.text.startswith((".", "~")):
        return None                                 # `HOME=…` or `CDPATH=…` set on the line before it
    text = target.text
    if target.tilde and (text == "~" or text.startswith("~/")):
        text = os.path.expanduser(text)
    elif text.startswith("~") and target.tilde or target.mixed or _cant_tell(text, target) or \
            here is None and not os.path.isabs(text):
        return None
    base = here if here is not None else Path("/")
    if physical:
        went = os.path.realpath(os.path.join(os.path.realpath(base), text))
        return Path(went) if os.path.isdir(went) else None
    went = os.path.normpath(os.path.join(base, text))
    return Path(went) if os.path.isdir(went) else None


def _find(args: list[_Word]) -> tuple[list[_Word], bool, bool, bool, list[_Word], bool, bool]:
    """BSD and GNU find's reading: its leading options (`-H`, `-L`, `-P`, `-E`, `-X`, `-d`, `-s`, `-x`, `-f path`),
    then its start paths up to the expression. (starts, whether it deletes what it finds (`-delete`, or an `-exec`/`-ok`
    deleter given `{}`), whether it follows links
    (`-L`), whether `-delete` is its whole expression, the operands of an `-exec`/`-ok` deleter (each read as `rm`'s,
    `{}` aside), whether an `-execdir`/`-okdir` runs a deleter)."""
    starts, mode, k = [], "P", 0
    while k < len(args) and (args[k].text == "-f" or re.fullmatch(r"-[HLPEXdsx]+", args[k].text)):
        if args[k].text == "-f":
            if k + 1 < len(args):
                starts.append(args[k + 1])
                k += 1
        else:
            for letter in args[k].text[1:]:                 # BSD find: the last of -H, -L, -P wins (`-HP`, `-H -P`)
                mode = letter if letter in "HLP" else mode
        k += 1
    follows, heads = mode == "L", mode == "H"           # -H: the start paths' links are followed
    while k < len(args) and not args[k].text.startswith("-") and args[k].text not in ("!", "(", ")"):
        starts.append(args[k])
        k += 1
    rest = args[k:]
    texts = [w.text for w in rest]
    execs, execdir, found, j = [], False, False, 0
    while j < len(rest):
        if texts[j] in ("-exec", "-execdir", "-ok", "-okdir") and j + 1 < len(rest) and \
                os.path.basename(texts[j + 1]) in _DELETERS:
            end = next((m for m in range(j + 2, len(rest)) if texts[m] in (";", "+")), len(rest))
            if texts[j] in ("-execdir", "-okdir"):
                execdir = True
            else:
                operands = _operands(rest[j + 2:end])
                execs += [w for w in operands if "{}" not in w.text]
                found = found or any("{}" in w.text for w in operands)
            j = end
        j += 1
    return (starts or [_Word(".", False)], "-delete" in texts or found, follows, _takes_start(texts), execs, execdir,
            heads)


#: find's primaries that test nothing, so they can't leave the start folder out of what `-delete` removes.
_NO_TEST = frozenset({"-delete", "-depth", "-d", "-print", "-print0", "-ls", "-x", "-xdev", "-mount"})


def _takes_start(texts: list[str]) -> bool:
    """#1266 review 3: whether find's expression deletes its start folder too: no test that could leave it out
    (`-delete`, `-depth -delete`, `-print -delete`, `-maxdepth 3 -delete`; `-delete` implies `-depth`, so the folder
    goes once it is empty), and no `-mindepth` of 1 or more. An expression with any test (`-name`, `-type`, an unknown
    primary) isn't read as taking it."""
    k = 0
    while k < len(texts):
        if texts[k] in ("-maxdepth", "-mindepth") and k + 1 < len(texts):
            if texts[k] == "-mindepth" and not (texts[k + 1].isdigit() and int(texts[k + 1]) == 0):
                return False
            k += 2
            continue
        if texts[k] not in _NO_TEST:
            return False
        k += 1
    return True


def _operands(words: list[_Word]) -> list[_Word]:
    """BSD rm's reading: options end at the first operand, or at `--`."""
    out, options = [], True
    for word in words:
        if options and word.text == "--":
            options = False
        elif options and word.text.startswith("-") and word.text != "-":
            continue
        else:
            options = False
            out.append(word)
    return out


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _id(path: Path | None) -> tuple[int, int] | None:
    try:
        st = os.stat(path) if path is not None else None
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino) if st else None


def _under(path: Path, ids: set) -> bool:
    """Whether `path` is, or is inside, a folder of `ids` by identity: the same folder in another letter case or by
    another spelling (`/System/Volumes/Data/…`) that a comparison of paths misses."""
    if not ids:
        return False
    for p in (path, *path.parents):
        if (i := _id(p)) is not None and i in ids:
            return True
    return False


def _protected() -> list[Path]:
    from server.services import command_sandbox
    return [Path(os.path.realpath(p)) for p in command_sandbox.arslan_protected()]


def _resolved(word: _Word, cwd: Path | None) -> tuple[Path | None, str]:
    """(where `word` reaches, "entry" | "link" | "via" | "glob"), or (None, "") when that can't be told. Resolved as
    the kernel reaches it: the folder's links first, then `..` (`link/../x` is beside where the link points, never
    `./x`); "via" when a folder on the way, below the working folder, is a link. A glob only in the last name reaches
    into its folder; one in a folder on the way (`lin*/x`, `*/name`) or a brace expansion can't be told."""
    raw = word.text
    if word.brace or word.mixed:
        return None, ""
    if raw.startswith("~"):
        if not word.tilde:
            return None, ""                                              # a quoted ~ is a folder named ~
        if raw != "~" and not raw.startswith("~/"):
            return None, ""                                              # ~user
        raw = os.path.expanduser(raw)
    if not raw or cwd is None and not os.path.isabs(raw):
        return None, ""                                                  # no folder to start from
    if _cant_tell(raw, word):
        parts = raw.rstrip("/").split("/")
        cut = next(i for i, part in enumerate(parts) if _cant_tell(part, word))
        if "$" in parts[cut] or "`" in parts[cut] or cut != len(parts) - 1:
            return None, ""                                              # a variable; a glob in a folder on the way
        base = "/".join(parts[:cut]) or ("/" if raw.startswith("/") else ".")
        return Path(os.path.realpath(os.path.join(cwd or "/", base))), "glob"   # the folder it reaches into
    joined = os.path.join(cwd or "/", raw)
    name = os.path.basename(raw.rstrip("/"))
    if raw.endswith("/") or name in (".", ".."):                         # through it, link or not
        got = Path(os.path.realpath(joined))
        return got, "link" if os.path.islink(joined.rstrip("/")) else _via(raw, cwd, got)
    got = Path(os.path.realpath(os.path.dirname(joined) or "/")) / name
    return got, "link" if os.path.islink(got) else _via(raw, cwd, got)


def _via(raw: str, cwd: Path | None, got: Path) -> str:
    """ "via" when a folder named on the way to a relative target is a link (`link/sub`), else "entry"."""
    if cwd is None or os.path.isabs(raw):
        return "entry"
    p = Path(cwd)
    for part in Path(raw.rstrip("/")).parts[:-1]:
        p = p / part
        if os.path.islink(p):
            return "via"
    return "entry"


def refusal(found: Reach) -> dict:
    """The gate's refusal of a delete that reaches Arslan's own data or a critical path (#1266 row 2): the paths, at
    most `SHOWN` and how many more; nothing ran."""
    def shown(paths) -> str:
        more = len(paths) - SHOWN
        return "; ".join(f"`{p}`" for p in paths[:SHOWN]) + (f"; and {more} more" if more > 0 else "")
    if found.protected:
        return {"ok": False, "executed": False,
                "error": "Not run: this deletes Arslan's own data or keys, which a command never deletes: "
                         f"{shown(found.protected)}. Nothing was deleted.",
                "note": "Tell the user. Don't run this delete again in another form."}
    escaped = [p for p in found.critical if p.endswith(ESCAPED)]
    if escaped:
        return {"ok": False, "executed": False,
                "error": "Not run: a path this deletes is written with $'…' escapes, which can spell any path and which "
                         f"Arslan doesn't decode: {shown(escaped)}. Nothing was deleted.",
                "note": "Write the path plainly, in plain or double quotes, and run it again."}
    unfollowed = [p for p in found.critical if p.endswith(UNFOLLOWED)]
    alone = [p for p in found.critical if p.endswith(ALONE)]
    if alone and len(alone) + len(unfollowed) == len(found.critical):
        return {"ok": False, "executed": False,
                "error": "Not run: outside the working folder Arslan asks only for a delete on its own line, one `rm`, "
                         "`rmdir` or `unlink` with its paths written out (no `cd`, glob or `find`, and no other command "
                         f"beside it): {shown(alone + unfollowed)}. Nothing was "
                         "deleted.",
                "note": "Run the delete on its own, naming each path (list them first if you need to)."}
    if unfollowed and len(unfollowed) == len(found.critical):
        return {"ok": False, "executed": False,
                "error": "Not run: outside the working folder Arslan reads a pattern only as a glob in the last name "
                         f"(`*`, `?`), and this one goes further: {shown(unfollowed)}. Nothing was deleted.",
                "note": "Name each path plainly, or list them first and delete the ones you mean."}
    # #1266 row 2: only a critical path is refused now; any other delete outside the working folder asks its card
    return {"ok": False, "executed": False,
            "error": "Not run: this deletes the root folder, a folder directly in it, a volume, the home folder, or "
                     "the working folder or a folder above it, which a command never deletes: "
                     f"{shown(found.critical)}. Nothing was deleted.",
            "note": "Tell the user what you wanted to delete and why; they can delete it themselves. Don't run this "
                    "delete again in another form for these paths."}
