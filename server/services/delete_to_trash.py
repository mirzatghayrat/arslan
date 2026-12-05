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
# sandbox: the card's decision (`decide`), which the executor acts on instead of running the command. "trash",
# "protected" and "renamed" move the targets to the Trash; "permanent" (read with certainty, every target structurally
# unable to go to a Trash) deletes them through the folders held (`delete_held`). None: the command runs as written.
TRASH: contextvars.ContextVar["Decision | None"] = contextvars.ContextVar("delete_to_trash", default=None)

_VERBS = {"rm", "rmdir", "unlink", "trash"}
_VERB_PATHS = {"/bin/rm": "rm", "/bin/rmdir": "rmdir", "/bin/unlink": "unlink", "/usr/bin/unlink": "unlink",
               "/usr/bin/trash": "trash"}
# Anything a shell could expand or redirect, even quoted: a target is only ever the literal text.
_NOT_LITERAL = re.compile(r"[*?\[\]{}$`!;&|<>()\\\n\r#\x00]")
# A `~` the shell would not expand (`'~/x'` is the literal folder `./~/x`): quotes strip away in the parse, so
# such a delete is not read as one (#686 review F2).
_QUOTED_TILDE = re.compile(r"[\"']~|~[\"']")
# #1181 redo: bash expands a `~` after `=` or `:` in a word that reads as an assignment (`a=~/x`, `p:~/x`), so its
# target isn't the literal text: not read with certainty.
_ASSIGNED_TILDE = re.compile(r"[=:]~")
_RM_SHORT = set("rRfdv")


@dataclass(frozen=True)
class Plan:
    verb: str
    recursive: bool
    force: bool
    empty_dirs: bool          # rm -d
    targets: tuple[str, ...]  # as written (~ not yet expanded)
    verbose: bool = False     # rm -v


def plan(command: str) -> Plan | None:
    """The delete, when the whole command is one `rm`/`rmdir`/`unlink` with literal targets; else None. #1181 redo:
    options end at the first operand, as BSD rm's getopt reads them (`rm x -rf` names the files `x` and `-rf`)."""
    text = str(command or "").strip()
    if not text or _NOT_LITERAL.search(text) or _QUOTED_TILDE.search(text) or _ASSIGNED_TILDE.search(text):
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
            options = False               # the first operand ends the options (BSD getopt)
            targets.append(word)
    if not targets or any(not _literal_target(t) for t in targets):
        return None
    if verb == "unlink" and len(targets) != 1:
        return None
    if verb == "trash":
        flags = {"r"}                     # it takes folders whole, as a move does
    return Plan(verb, recursive=bool(flags & {"r", "R"}), force="f" in flags, empty_dirs="d" in flags,
                targets=tuple(targets), verbose="v" in flags)


def _literal_target(word: str) -> bool:
    if not word or word.endswith("/"):
        return False                      # `link/` reaches through the link: not what a move of `link` does
    if word.startswith("~") and not (word == "~" or word.startswith("~/")):
        return False                      # ~user
    return os.path.basename(word) not in (".", "..")


# ── the card's decision (#1173, #1181 redo) ──────────────────────────────────────────────────────────────────────────

#: #1181 redo, rule 1 by positive evidence: the closed list of reasons Arslan itself observed that make a target's
#: delete permanent (the card says so before the click). Anything else that keeps a target from its Trash, an error,
#: a refusal or an unknown, is refused before the card (`REFUSED`), never "permanent".
STRUCTURAL = {
    "no_trash": "its disk has no Trash folder (no `.Trashes`)",
    "trash_elsewhere": "its disk's Trash is on another disk",
    "trash_link": "its disk's Trash, or a folder on the way to it, is a link",
    "target_link": "a folder on the way to it is a link",
}

#: #1181 review and redo: what `decide` refuses before any card, and the gate's words for each.
REFUSED = {
    "in_trash": "This deletes something in the Trash, which Arslan never deletes from (the Trash is closed to commands "
                "too). Nothing ran.",
    "mixed": "This delete names targets that can go to the Trash together with ones that can't (or with Arslan's own "
             "data), so no single card could say what allow does to each. Nothing ran.",
    "no_folder": "This delete names a relative path, and the folder it would run in isn't known here, so where it would "
                 "go can't be told. Nothing ran.",
    "trash_unusable": "This `trash` puts things in a Trash Arslan can't use on that disk (the Trash is closed to "
                      "commands too). Nothing ran.",
    "unreachable": "A folder on the way to a target can't be opened, so whether it can go to the Trash can't be told. "
                   "Nothing ran.",
    "trash_unwritable": "Its Trash won't take it (Arslan tried making an entry there and was refused), so allow couldn't "
                        "move it there. Nothing ran.",
    "read_only_folder": "A folder to delete can't be written itself, so it can't be moved to the Trash (moving a folder "
                        "rewrites it). Nothing ran.",
    "mount_point": "A target is a whole disk mounted there; Arslan doesn't erase disks. Nothing ran.",
    "unknown": "Whether a target can go to the Trash couldn't be told for certain. Nothing ran.",
}
REFUSED_NOTE = {
    "in_trash": "Tell the user: to remove something from the Trash, or empty it, use the Finder.",
    "mixed": "Run it again as separate deletes: one for the targets that go to the Trash, one for each that can't.",
    "no_folder": "Run it again with absolute paths.",
    "trash_unusable": "Tell the user the item stays where it is; deleting it there would be permanent.",
    "unreachable": "Tell the user which folder can't be opened; they can fix its permissions, or delete it in the "
                   "Finder.",
    "trash_unwritable": "Tell the user their Trash refused the move; they can check its permissions, or delete it in "
                        "the Finder.",
    "read_only_folder": "Tell the user the folder is read-only; they can make it writable, or delete it in the Finder.",
    "mount_point": "Tell the user: that's a whole disk; use Disk Utility, or delete what's inside it.",
    "unknown": "Tell the user what couldn't be told (below); nothing was changed.",
}
_MOVES = ("trash", "renamed")


@dataclass(frozen=True)
class Target:
    """One target as the card judged it. `folder` and `entry`: the identities (device, inode) of the folder held and
    of the entry in it (None: missing), which the execute stage requires again (`same_as_card`). `outcome`: "trash",
    "renamed" (on a disk with no exclusive rename, it goes in under a changed name), "protected", "missing" (rm's own
    error), a `STRUCTURAL` key, or a `REFUSED` key. `why`: words for the user."""
    word: str
    path: Path
    folder: tuple[int, int] | None
    entry: tuple[int, int] | None
    outcome: str
    why: str = ""


@dataclass(frozen=True)
class Decision:
    """The card's decision for a delete, made once (`decide`): `mode` is "trash", "protected", "renamed",
    "permanent", or a `REFUSED` key; `targets`, each as judged (empty when the command can't be read with certainty);
    `found`, the command as read."""
    mode: str
    targets: tuple[Target, ...] = ()
    found: Plan | None = None

    @property
    def renamed(self) -> bool:
        return any(t.outcome == "renamed" for t in self.targets)

    def note(self) -> str:
        """For a refusal: what each target was judged, so the model can say which goes where."""
        said = []
        for t in self.targets:
            if t.outcome in _MOVES:
                said.append(f"{t.word}: can go to the Trash")
            elif t.outcome == "protected":
                said.append(f"{t.word}: Arslan's own data, which stays where it is")
            elif t.outcome == "missing":
                said.append(f"{t.word}: not there")
            elif t.outcome in STRUCTURAL:
                said.append(f"{t.word}: can't go to the Trash ({STRUCTURAL[t.outcome]})")
            elif t.why:
                said.append(f"{t.word}: {t.why}")
        base = REFUSED_NOTE.get(self.mode, "")
        return f"{base} Each target: " + "; ".join(said) + "." if said else base


def decide(command: str, cwd: Path | None = None) -> Decision:
    """#1173: what an allowed delete of `command` does, decided before the click by the checks the move makes again
    after it. #1181 review: every target is looked at first, and no target makes another's delete less recoverable than
    it would be alone, or takes away the refusal for Arslan's data or the Trash. #1181 redo (the user's four rules and
    the audit's):
    - "permanent" only for a reason in `STRUCTURAL`, which Arslan observed; any other "no" is refused before the card;
    - a missing target (or one whose folder is missing) is rm's own error, and takes no part;
    - "renamed": every target that is there can go to its Trash, one of them under a changed name (a disk with no
      exclusive rename, exFAT and FAT, as beta.1 moved them);
    - a command that can't be read with certainty: "permanent", run as written (no targets are held).
    Refused before any card: "in_trash", "no_folder", "trash_unusable", "mixed", and each of rule 1's refusals."""
    found = plan(command)
    if found is None:
        return Decision("permanent")
    targets: list[Target] = []
    for word in found.targets:
        if cwd is None and not word.startswith(("/", "~")):
            return Decision("no_folder", found=found)
        try:
            path = _absolute(word, cwd or Path("/"))
        except OSError as exc:
            targets.append(Target(word, Path(word), None, None, "unreachable",
                                  f"its folder can't be told ({exc.strerror or exc})"))
            continue
        if in_a_trash(path):
            return Decision("in_trash", (Target(word, path, None, None, "in_trash",
                                                "it is in the Trash; Arslan never deletes from the Trash"),), found)
        targets.append(_judge(word, path))
    refused = next((t.outcome for t in targets if t.outcome in REFUSED), "")
    if refused:
        return Decision(refused, tuple(targets), found)
    protected = any(t.outcome == "protected" for t in targets)
    there = [t for t in targets if t.outcome not in ("protected", "missing")]
    moving = [t for t in there if t.outcome in _MOVES]
    if len(moving) == len(there):
        mode = "protected" if protected else "renamed" if any(t.outcome == "renamed" for t in moving) else "trash"
        return Decision(mode, tuple(targets), found)
    if found.verb == "trash":
        return Decision("trash_unusable", tuple(targets), found)
    if protected or moving:
        return Decision("mixed", tuple(targets), found)
    return Decision("permanent", tuple(targets), found)


def _judge(word: str, path: Path) -> Target:
    """One target, for the card: through its folder held (no link in any component), so what is judged is what the
    execute stage holds again. See `decide` for the outcomes."""
    if touches_protected(path):
        return Target(word, path, None, _key(_identity(path)), "protected")
    try:
        folder = _open_held(path.parent)
    except (FileNotFoundError, NotADirectoryError):
        return Target(word, path, None, None, "missing")
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return Target(word, path, None, None, "target_link")
        if exc.errno in (errno.EACCES, errno.EPERM):
            return Target(word, path, None, None, "unreachable", f"its folder can't be opened ({exc.strerror})")
        return Target(word, path, None, None, "unknown", f"its folder can't be opened ({exc.strerror or exc})")
    try:
        held = _key(os.fstat(folder))
        try:
            entry = os.lstat(path.name, dir_fd=folder)
        except FileNotFoundError:
            return Target(word, path, held, None, "missing")
        except OSError as exc:
            return Target(word, path, held, None, "unknown", f"it can't be looked at ({exc.strerror or exc})")
        found = _key(entry)
        if entry.st_dev != held[0]:
            return Target(word, path, held, found, "mount_point",
                          f"that's a whole disk ({path.name}); Arslan doesn't erase disks. Use Disk Utility, or "
                          "delete what's inside it")
        outcome, why = _trash_for(path, entry, held[0])
        # moving a folder to another one rewrites it (its `..`): one that can't be written itself can't go to a Trash
        # (n07), though `rm -r` would delete it; only a move asks this
        if outcome in _MOVES and stat.S_ISDIR(entry.st_mode) and entry.st_uid == os.getuid() \
                and not entry.st_mode & stat.S_IWUSR:
            return Target(word, path, held, found, "read_only_folder", "a folder that can't be written itself")
        return Target(word, path, held, found, outcome, why)
    finally:
        os.close(folder)


def _key(st: os.stat_result | None) -> tuple[int, int] | None:
    return (st.st_dev, st.st_ino) if st is not None else None


def _trash_for(path: Path, entry: os.stat_result, device: int) -> tuple[str, str]:
    """Where `path` (`entry` its lstat, `device` its folder's disk) would go: ("trash" | "renamed", "") when its Trash
    takes it, a `STRUCTURAL` key, or a `REFUSED` key with the words. Nothing outlives the look: the check entry
    (`_check_entry`) is made and removed, and `.Trashes/<uid>` is never made here (the move makes it)."""
    home_trash = Path(os.path.realpath(Path.home())) / ".Trash"
    try:
        home_device = os.lstat(home_trash.parent).st_dev
    except OSError as exc:
        return "unknown", f"the home folder can't be looked at ({exc.strerror or exc})"
    if device == home_device:
        spots = [home_trash]
    else:
        root = _volume_root(path.parent)
        try:
            shared = os.lstat(root / ".Trashes")
        except FileNotFoundError:
            return "no_trash", STRUCTURAL["no_trash"]
        except OSError as exc:
            return "unknown", f"its disk's Trash can't be looked at ({exc.strerror or exc})"
        if stat.S_ISLNK(shared.st_mode):
            return "trash_link", STRUCTURAL["trash_link"]
        spots = [root / ".Trashes", root / ".Trashes" / str(os.getuid())]
    for spot in spots:
        try:
            if stat.S_ISLNK(os.lstat(spot).st_mode):
                return "trash_link", STRUCTURAL["trash_link"]
        except FileNotFoundError:
            pass
        except OSError as exc:
            return "unknown", f"its Trash can't be looked at ({exc.strerror or exc})"
    trash = spots[-1]
    # the user's own folder on that disk (`.Trashes/<uid>`) is judged from `.Trashes` itself while it is missing:
    # the right the first move needs to make it; it is never made before the click
    missing_home = trash == home_trash and not os.path.lexists(trash)
    # the home Trash, when it's missing, is made by the move (0700, as Finder makes it); the check entry is never made
    # anywhere but a Trash, so only the home folder's disk is read then
    held_path = trash.parent if missing_home or not os.path.lexists(trash) else trash
    try:
        held = _open_held(held_path)
    except FileNotFoundError:
        return "unknown", "its Trash can't be found"
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return "trash_link", STRUCTURAL["trash_link"]
        return ("trash_unwritable" if exc.errno in (errno.EACCES, errno.EPERM) else "unknown",
                f"its Trash can't be opened ({exc.strerror or exc})")
    try:
        if os.fstat(held).st_dev != device:
            return "trash_elsewhere", STRUCTURAL["trash_elsewhere"]
        exclusive = _exclusive_rename(held)
        if exclusive is None:
            return "unknown", "whether its disk can move without replacing can't be read"
        if missing_home:
            return ("trash" if exclusive else "renamed"), ""
        try:
            # into `.Trashes` itself, the first move makes a folder (`<uid>`): that's the right to check there
            _check_entry(held, folder=stat.S_ISDIR(entry.st_mode) or held_path != trash)
        except OSError as exc:
            return ("trash_unwritable" if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS) else "unknown",
                    f"its Trash refused an entry ({exc.strerror or exc})")
        return ("trash" if exclusive else "renamed"), ""
    finally:
        os.close(held)


#: The check entry's name (`_check_entry`): recognisable, and random, so nothing can sit there in advance.
CHECK_PREFIX = ".arslan-trash-check-"


def _check_entry(held: int, *, folder: bool) -> None:
    """#1181 redo, measured: whether a Trash takes an item is told by making one entry of the item's kind there, as the
    move would (a rename into a folder needs the same right as making an entry in it); `access()` answered wrong for
    ACLs and seatbelt denies. Made exclusively (`O_EXCL|O_NOFOLLOW`, or mkdir) in the held folder only, and removed
    only if what is there is the entry just made, by identity. A Trash that lets an entry be added but not removed
    (append-only, an add-only ACL) keeps it, empty: the one trace (SECURITY.md). OSError when the entry can't be
    made."""
    import secrets
    name = CHECK_PREFIX + secrets.token_hex(16)
    if folder:
        os.mkdir(name, 0o700, dir_fd=held)
        made = os.lstat(name, dir_fd=held)
    else:
        fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=held)
        try:
            made = os.fstat(fd)
        finally:
            os.close(fd)
    with contextlib.suppress(OSError):
        now = os.lstat(name, dir_fd=held)
        if os.path.samestat(now, made):
            (os.rmdir if folder else os.unlink)(name, dir_fd=held)


def _exclusive_rename(fd: int) -> bool | None:
    """Whether the disk holding `fd` renames with RENAME_EXCL (macOS's VOL_CAP_INT_RENAME_EXCL; measured on scratch
    images: APFS and HFS+ do, exFAT and FAT32 don't). #1181 redo: None when it can't be told (the call fails, or the bit
    isn't marked valid): an unknown, refused before the card. The non-macOS answer is for the Linux tests only (Arslan
    runs on macOS); remove it if the tests stop running on Linux."""
    if sys.platform != "darwin":
        return True

    class _AttrList(ctypes.Structure):
        _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16), ("commonattr", ctypes.c_uint32),
                    ("volattr", ctypes.c_uint32), ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32),
                    ("forkattr", ctypes.c_uint32)]
    wanted = _AttrList(5, 0, 0, 0x80000000 | 0x00020000, 0, 0, 0)       # ATTR_VOL_INFO | ATTR_VOL_CAPABILITIES
    buf = ctypes.create_string_buffer(64)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.fgetattrlist.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
    libc.fgetattrlist.restype = ctypes.c_int
    if libc.fgetattrlist(fd, ctypes.byref(wanted), buf, len(buf), 0) != 0:
        return None
    return _rename_excl_bit(buf.raw)


def _rename_excl_bit(raw: bytes) -> bool | None:
    """From fgetattrlist's answer (a u_int32 length, then vol_capabilities_attr_t: capabilities[4], valid[4], each
    [format, interfaces, reserved, reserved]): RENAME_EXCL there (True) or not (False), when the bit is marked valid;
    None when it isn't (unknown)."""
    interfaces, valid = int.from_bytes(raw[8:12], "little"), int.from_bytes(raw[24:28], "little")
    if not valid & _RENAME_EXCL_CAP:
        return None
    return bool(interfaces & _RENAME_EXCL_CAP)


_RENAME_EXCL_CAP = 0x00080000          # VOL_CAP_INT_RENAME_EXCL, in the capabilities' "interfaces" word


def card_note(mode: str) -> str:
    """The card's sentence for its delete mode (⑤CAP's shared component words the Mac card itself)."""
    return {"trash": "Allow moves them to the Trash.",
            "renamed": "Allow moves them to the Trash on their own disk, under a changed name (that disk can't move "
                       "an item without risking one already there, so each gets a random ending).",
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
    # #1161 review: `<uid>` is made, if missing, through the held `.Trashes` (`_open_trash`), not by path here
    return _real_folder(shared, create=False) / str(os.getuid())


class NoTrash(OSError):
    """#1161: the disk an item is on has no Trash Arslan can use (a network share, a disk without `.Trashes`). Nothing
    is moved, and nothing is ever copied to another disk's Trash. #1181 redo: a disk with no exclusive rename (exFAT,
    FAT) has one again, as in beta.1: the item goes in under a random name (`move_held`)."""


def _real_folder(path: Path, *, create: bool) -> Path:
    """`path` itself as a folder, never through a link (#686 review): made 0o700 when missing and `create`."""
    if create and not os.path.lexists(path):
        os.mkdir(path, 0o700)
    if os.path.islink(path) or not stat.S_ISDIR(os.lstat(path).st_mode):
        raise OSError(f"{path} is a link or not a folder, so Arslan doesn't use it as a Trash; nothing was moved")
    return path


def in_a_trash(path: Path) -> bool:
    """Whether `path` is inside a Trash (or is one): Arslan never deletes from the Trash. #1181 review: whatever the
    case (`.TRASH`), and the home folder's Trash by identity (`sandbox_profile.is_trash`)."""
    from server.services.sandbox_profile import is_trash
    resolved = Path(os.path.realpath(path.parent)).joinpath(path.name)
    return any(part.casefold() in (".trash", ".trashes") for part in resolved.parts) or is_trash(resolved)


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
    """`name`, then `stem 2.ext`, `stem 3.ext`, ...: the names a Trash item may take, each cut to fit a name's 255
    bytes (#1181 review: a 255-byte name already in the Trash made "File name too long"), as undo's are."""
    yield _fit(name)
    stem, dot, ext = name.partition(".") if not name.startswith(".") else (name, "", "")
    for n in range(2, 10_000):
        yield _fit(f"{stem} {n}{dot}{ext}")


def _fit(name: str) -> str:
    raw = name.encode("utf-8", errors="surrogateescape")
    if len(raw) <= 255:
        return name
    import hashlib
    return raw[:255 - 13].decode("utf-8", errors="ignore") + f"… {hashlib.sha256(raw).hexdigest()[:8]}"


def _move(path: Path, card: Target | None = None) -> Path:
    """#1158 review: through its folder opened with no link in any component of its path (`_open_held`: one that
    became a link since `_absolute` resolved it is refused, not followed), never by its path. #1178 review (P3-1): held
    for search when it can't be read (a write-only folder, 0o300), as beta.1 allowed: the move needs no listing.
    #1181 redo: with `card`, the folder held and the entry in it must be the ones the card judged (by identity), or
    nothing moves."""
    folder = _open_held(path.parent)
    try:
        if card is not None and _key(os.fstat(folder)) != card.folder:
            raise OSError(errno.ESTALE, CHANGED, path.name)
        return into_trash(folder, path.name, _numbered(path.name), expect=card.entry if card is not None else None)
    finally:
        os.close(folder)


#: #1181 redo: what a target that isn't the one the card judged gets, after the click.
CHANGED = "it isn't the one the card named (it was changed or replaced since), so nothing was moved or deleted"


def held_identity(entry: os.stat_result) -> bool:
    """Whether `entry` (an lstat) is Arslan's data (`arslan_protected()`) or a folder that holds it, by identity."""
    from server.services import command_sandbox
    for protected in command_sandbox.arslan_protected():
        for folder in (protected, *protected.parents):
            mine = _identity(folder)
            if mine is not None and os.path.samestat(mine, entry):
                return True
    return False


def into_trash(folder: int, name: str, names=None, *, expect: tuple[int, int] | None = None) -> Path:
    """`name` in the opened folder `folder` to the same volume's Trash, decided and moved through descriptors
    (`move_held`); the Trash is opened with no link in any component of its path. #1158 review: both Trash movers had
    checked a path and then moved by path, and a sandboxed process that swapped a folder of the path with a link to the
    one holding Arslan's data won the window. Across disks it is refused: nothing is copied, then deleted. `names`: the
    Trash names to try in turn (default: `name`, numbered). OSError when nothing moved; `Unconfirmed` (an OSError)
    when something moved but what is in the Trash under that name now isn't the item checked. `expect`: the entry's
    identity the card judged (#1181 redo); another entry there is refused, nothing moved."""
    from server.services import workspace_paths
    where = workspace_paths.fd_path(folder)
    if where is None:
        raise OSError(errno.EPERM, "where its folder is can't be told, so nothing was moved", name)
    trash = trash_folder(where / name)      # which Trash only: a wrong pick fails the rename (another disk)
    # held as the source is: opened as `trash_folder` checked it, never resolved again, so a `.Trash` or `.Trashes`
    # swapped for a link since is refused, not followed
    into = _open_trash(trash)
    try:
        return trash / move_held(folder, name, into, names if names is not None else _numbered(name), expect=expect)
    except Unconfirmed as exc:              # the path a person can find it at
        raise Unconfirmed(name, trash / exc.where) from None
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


def move_held(folder: int, name: str, into: int, names, *, expect: tuple[int, int] | None = None) -> str:
    """The entry `name` of the open folder `folder` into the open folder `into`, under the first free name of
    `names`; the name it took. Decided and moved through the descriptors, so whatever a path says now changes nothing:
    refused (EPERM) when the folder's real place now (`F_GETPATH`) and `name` are, are inside, or hold Arslan's data
    (`touches_protected`), or the entry by identity is that data or holds it. Moved with RENAME_EXCL (never over an
    item there), once.

    #1161 (the design approved after #1158's max round 2): exactly one rename, of the checked name in the held folder.
    Afterwards the item at the new name is looked at again; if it isn't the one checked (the entry changed between the
    check and the rename, or the item was swapped where it landed), `Unconfirmed` names where it went, and nothing is
    moved again: a move back by name would move whatever is there now, from a folder a leftover process may write into
    one it may not. Never a rename whose source is `into`.

    #1181 redo: on a disk with no exclusive rename (exFAT, FAT: `_exclusive_rename` says no), the item goes in once,
    under its name with a 128-bit random ending (`_suffixed`), after a look that the name is free (`rename_free`): a name
    nobody can guess, so the look-then-rename gap can't be aimed, and a collision only fails closed. `expect`: the
    entry's identity as the card judged it; another entry is refused (ESTALE), nothing moved."""
    from server.services import workspace_paths
    where = workspace_paths.fd_path(folder)
    if where is None:
        raise OSError(errno.EPERM, "where its folder is can't be told, so nothing was moved", name)
    entry = os.lstat(name, dir_fd=folder)
    if expect is not None and _key(entry) != expect:
        raise OSError(errno.ESTALE, CHANGED, name)
    if touches_protected(where / name) or held_identity(entry):
        raise OSError(errno.EPERM, "it is or holds Arslan's own data, which Arslan never moves or deletes", name)
    if _exclusive_rename(into) is False:
        target = _suffixed(name)
        rename_free(folder, name, into, target)
    else:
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


def _suffixed(name: str) -> str:
    """`name` with a 128-bit random ending, cut to a name's 255 bytes on a character boundary (the ending kept)."""
    import secrets
    ending = f" {secrets.token_hex(16)}"
    raw = name.encode("utf-8", errors="surrogateescape")[:255 - len(ending)]
    return raw.decode("utf-8", errors="ignore") + ending


def rename_free(src: int, name: str, dst: int, target: str) -> None:
    """`name` in folder `src` to `target` in folder `dst`, never over an item: RENAME_EXCL where the disk has it; on a
    disk without it (exFAT, FAT), a look that `target` is free, then a plain rename, which is only safe for a `target`
    nobody can guess (a random one), and then a collision fails closed (FileExistsError). Shared with the git-hook
    quarantine's neutral names (#1161)."""
    try:
        _rename_excl(src, name, dst, target)
        return
    except OSError as exc:
        if isinstance(exc, FileExistsError) or exc.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP):
            raise
    try:
        os.lstat(target, dir_fd=dst)
    except FileNotFoundError:
        os.rename(name, target, src_dir_fd=src, dst_dir_fd=dst)
        return
    raise FileExistsError(errno.EEXIST, "taken", target)


def summary(result: dict) -> str:
    """The step's one line for `move`'s result. #1161 review: an unconfirmed move moved too, so it is counted, never
    "moved 0 item(s)" alone."""
    unsure = len(result.get("unconfirmed") or [])
    return (f"moved {len(result.get('trashed') or [])} item(s) to the Trash"
            + (f"; {unsure} moved but not confirmed" if unsure else ""))


def same_as_card(card: Decision, now: Decision) -> bool:
    """#1181 redo, rule 2: the decision made again right before the delete is the card's: the same mode, and every
    target the same entry in the same folder (by identity), judged the same way."""
    return card.mode == now.mode and _seen(card) == _seen(now)


def _seen(decision: Decision) -> list[tuple]:
    return [(t.word, t.folder, t.entry, t.outcome) for t in decision.targets]


def move(command: str, cwd: Path, card: Decision | None = None) -> dict:
    """Move what `command` would delete to the Trash, checking each target as the command would; run nothing.
    A result in run_command's shape, with `trashed` listing where each target went. #1181 redo: `card`, the decision
    the user's card showed; it is made again now, and anything that differs (a target changed, replaced or moved
    since, or judged otherwise) moves nothing at all."""
    found = plan(command)
    if found is None:
        return {"ok": False, "exit_code": None, "stdout": "", "stderr": "", "cwd": str(cwd),
                "error": "this delete can't be read with certainty, so it was not moved to the Trash; nothing ran"}
    now = decide(command, cwd)
    if card is not None and not same_as_card(card, now):
        return {"ok": False, "exit_code": 1, "stdout": "", "stderr": f"{CHANGED}\n", "cwd": str(cwd), "trashed": [],
                "note": f"Not moved, and not deleted: {CHANGED}.", "unconfirmed": [],
                "error": "changed since the card: nothing was moved or deleted"}
    moved: list[dict] = []
    errors: list[str] = []
    unsure: list[str] = []
    for target in now.targets:
        word, path = target.word, target.path
        if target.outcome == "missing":                 # rule 4: rm's own error
            if not (found.verb == "rm" and found.force):
                errors.append(f"{word}: No such file or directory")
            continue
        if target.outcome not in (*_MOVES, "protected"):
            # #1173: the card refused these, or said "permanent": a move never gets here for them; said if it does
            errors.append(f"{word}: not moved to the Trash ({target.why or target.outcome}); nothing was deleted")
            continue
        why = _refusal(found, path)
        if why == "skip":
            continue
        if why:
            errors.append(f"{word}: {why}")
            continue
        try:
            moved.append({"from": str(path), "to": str(_move(path, target))})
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
