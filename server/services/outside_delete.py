"""#1266 row 2, design B (the coordinator's decision of 2026-12-12): a delete outside the working folder that asks its
once-only card is carried out by Arslan itself, never by the shell's `rm`.

When the card is shown (`resolve`), the plain delete line (`delete_to_trash.plain_delete_line`: one `rm`, `rmdir` or
`unlink`, a `cd <path> &&` before it at most) is resolved to absolute entries: each operand's folder by its real
path, a glob in its last name listed then. Each entry is recorded with the identity (device, inode) of every folder
from `/` down to it and of the entry itself. The card lists the entries, with a count, and says the delete is
permanent. An entry on a path into, or through, the working folder or another folder a sandboxed command can write is
refused there, by identity, as is one that holds such a folder.

On the click (`carry_out`), each entry is reached from `/` one folder at a time, opened with no link followed
(`O_NOFOLLOW`), each folder's identity compared with the card's; the entry itself is compared too. Any change (a link
now, another folder or file now) refuses that entry, which the step reports. A folder is emptied through descriptors
(no link followed, no other volume entered) and then removed. Nothing else is deleted.
"""
from __future__ import annotations

import errno
import fnmatch
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

#: The programs this reads, and the flags each may carry. `rm`'s `-i`, `-I`, `-P`, `-x` and `trash` aren't read: such
#: a line is refused, as main refused every delete outside the working folder.
_FLAGS = {"rm": frozenset("rRfvd"), "rmdir": frozenset("v"), "unlink": frozenset()}
#: How many entries a card names before "and N more".
SHOWN = 10
#: The most entries one card may list (a glob over a large folder is refused, not listed in part).
MAX_ENTRIES = 1000

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class Entry:
    path: str                       # absolute: its folder's real path, then its own name, as the card lists it
    chain: tuple                    # (device, inode) of each folder from `/` down to the one holding it
    ident: tuple                    # (device, inode) of the entry itself, not followed
    is_dir: bool


@dataclass(frozen=True)
class Plan:
    program: str
    recursive: bool
    force: bool
    empty_dirs: bool                # `rm -d`
    entries: tuple
    missing: tuple = ()             # operands that name nothing (with `-f`, nothing to do)

    @property
    def listed(self) -> tuple:
        return tuple(e.path for e in self.entries)


class Refused(Exception):
    """Why the line isn't asked (refused as main refused every delete outside), and the paths it names."""

    def __init__(self, reason: str, paths=()):
        super().__init__(reason)
        self.reason, self.paths = reason, list(paths)


def _ident(st: os.stat_result) -> tuple:
    return (st.st_dev, st.st_ino)


def _words(line: str):
    from server.services import delete_to_trash as dt
    plain = dt.without_discards(line)
    words = dt._plain_words(plain) if plain is not None else None
    if not words:
        raise Refused("it isn't one plain delete")
    return words


def _text(word) -> str:
    return "".join(c for c, _ in word)


def _expand(word, base: Path) -> tuple[Path, str, bool, bool]:
    """(the folder the operand names its last name in, as written; that last name; whether the name holds an
    unquoted glob; whether a `/` follows it)."""
    if word[0] == ("~", False):
        word = [(c, True) for c in os.path.expanduser("~")] + list(word[1:])
    text = _text(word)
    trailing = len(text) > 1 and text.endswith("/")
    while len(word) > 1 and word[-1][0] == "/":
        word = word[:-1]
    text = _text(word)
    cut = text.rfind("/")
    name_chars = word[cut + 1:]
    name = text[cut + 1:]
    folder = (Path(text[:cut] or "/") if cut >= 0 else Path("."))
    folder = folder if folder.is_absolute() else base / folder
    globbed = any(c in "*?" and not quoted for c, quoted in name_chars)
    return folder, name, globbed, trailing


def _chain(path: Path) -> tuple:
    """The identity of each folder from `/` down to `path` (a real path), each read without following a link."""
    here = Path("/")
    out = [_ident(os.lstat(here))]
    for part in path.parts[1:]:
        here = here / part
        st = os.lstat(here)
        if not stat.S_ISDIR(st.st_mode):
            raise Refused("a folder on its path is a link or not a folder", [str(here)])
        out.append(_ident(st))
    return tuple(out)


def _ancestor_ids(path) -> set:
    """The identities of `path` and every folder above it (real path)."""
    ids, here = set(), Path(os.path.realpath(path))
    while True:
        try:
            ids.add(_ident(os.stat(here)))
        except OSError:
            pass
        if here == here.parent:
            return ids
        here = here.parent


def _safe_id(path) -> tuple | None:
    try:
        return _ident(os.stat(os.path.realpath(path)))
    except OSError:
        return None


def resolve(line: str, cwd: Path, writable) -> Plan:
    """The entries the card lists for this plain delete, or `Refused` (see the module's text). `writable`: every
    folder a sandboxed command of this run can write (the working folder, the run's temp and cache folders)."""
    from server.services import delete_to_trash as dt
    words = _words(line)
    texts = [_text(w) for w in words]
    bare = [all(not q for _, q in w) for w in words]
    base = Path(os.path.realpath(cwd))
    if texts[0] == "cd" and bare[0]:
        if len(words) < 4 or texts[2] != "&&" or not dt._plain_operand(words[1], glob=False):
            raise Refused("it isn't one plain delete")
        folder, name, _, _ = _expand(words[1], base)
        base = Path(os.path.realpath(folder / name if name else folder))
        words, texts, bare = words[3:], texts[3:], bare[3:]
    if not words or not bare[0] or texts[0] not in _FLAGS or "&&" in texts:
        raise Refused("it isn't one plain `rm`, `rmdir` or `unlink`")
    program, allowed, flags, k = texts[0], _FLAGS[texts[0]], set(), 1
    while k < len(words) and texts[k].startswith("-") and bare[k] and texts[k] != "-":
        if texts[k] == "--":
            k += 1
            break
        letters = set(texts[k][1:])
        if not letters or not letters <= allowed:
            raise Refused(f"`{program}` with `{texts[k]}` isn't read here")
        flags |= letters
        k += 1
    operands = words[k:]
    if not operands or not all(dt._plain_operand(w, glob=True) for w in operands):
        raise Refused("an operand isn't written out plainly")
    if program == "unlink" and len(operands) != 1:
        raise Refused("`unlink` takes one path")
    places = [p for p in writable if p is not None]
    writable_ids = {i for i in map(_safe_id, places) if i is not None}
    holds_writable: set = set()
    for p in places:
        holds_writable |= _ancestor_ids(p)
    entries, missing, refused, seen = [], [], [], set()
    for word in operands:
        folder, name, globbed, trailing = _expand(word, base)
        if name in ("", ".", ".."):
            raise Refused("an operand ends in `.` or `..`", [_text(word)])
        real_folder = Path(os.path.realpath(folder))
        if trailing:
            # `x/` reaches through a link at `x`: the entry is where it leads, as the kernel reaches it
            whole = Path(os.path.realpath(real_folder / name))
            real_folder, names = whole.parent, [whole.name]
        elif globbed:
            try:
                listing = sorted(os.listdir(real_folder))
            except OSError:
                listing = []
            names = [n for n in listing if fnmatch.fnmatchcase(n, name)
                     and (name.startswith(".") or not n.startswith("."))]
            if not names:
                missing.append(_text(word))
                continue
        else:
            names = [name]
        try:
            chain = _chain(real_folder)
        except FileNotFoundError:
            missing.append(_text(word))
            continue
        except OSError as exc:
            raise Refused(f"its folder can't be read ({exc.strerror})", [str(real_folder)]) from None
        for n in names:
            path = real_folder / n
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                missing.append(str(path))
                continue
            ident = _ident(st)
            if ident in seen:
                continue
            seen.add(ident)
            if writable_ids & set(chain) or ident in writable_ids or (
                    stat.S_ISDIR(st.st_mode) and ident in holds_writable):
                refused.append(str(path))
                continue
            if dt.touches_protected(path):
                raise Refused("it is, or holds, Arslan's own data or keys", [str(path)])
            # review 1 (F1): an entry on another volume than its folder is a volume's root (a mount point), and the
            # critical paths are checked again on what was resolved, by path and identity, not on the line's text
            if st.st_dev != chain[-1][0] or dt._critical(path, SimpleNamespace(root=Path(os.path.realpath(cwd)))):
                raise Refused("it is a critical path (the root folder, a folder directly in it, a volume, home, or "
                              "the working folder or a folder above it)", [str(path)])
            entries.append(Entry(str(path), chain, ident, stat.S_ISDIR(st.st_mode)))
            if len(entries) > MAX_ENTRIES:
                raise Refused(f"it names more than {MAX_ENTRIES} entries")
    if refused:
        raise Refused("it goes into, or through, the working folder or a folder a sandboxed command can write, where "
                      "what is there may change before the click", refused)
    return Plan(program, bool(flags & {"r", "R"}), "f" in flags, "d" in flags, tuple(entries), tuple(missing))


def card_line(plan: Plan, lang: str = "en") -> str:
    """The card's consequence line: how many entries, the first `SHOWN`, and that the delete is permanent."""
    from server.services import card_purpose
    listed = list(plan.listed)
    shown = ", ".join(card_purpose.shown(listed[:SHOWN]))
    more = len(listed) - SHOWN
    if more > 0:
        shown += card_purpose._say(lang, "fact", "deletesMore", {"count": more})
    return card_purpose._say(lang, "fact", "deletesListed", {"count": len(listed), "list": shown})


class _Changed(Exception):
    pass


def _open_chain(entry: Entry) -> int:
    """A descriptor of the folder holding `entry`, reached from `/` with no link followed, each folder the card's."""
    fd = os.open("/", _DIR_FLAGS)
    try:
        if _ident(os.fstat(fd)) != entry.chain[0]:
            raise _Changed()
        for part, want in zip(Path(entry.path).parent.parts[1:], entry.chain[1:], strict=True):
            try:
                nxt = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
                    raise _Changed() from None
                raise
            os.close(fd)
            fd = nxt
            if _ident(os.fstat(fd)) != want:
                raise _Changed()
        return fd
    except BaseException:
        os.close(fd)
        raise


def _empty(fd: int, dev: int, kept: list, shown: str) -> None:
    """Remove what folder `fd` holds, through descriptors: no link followed, no other volume entered (what is
    there is left and named in `kept`)."""
    for name in os.listdir(fd):
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISDIR(st.st_mode):
            os.unlink(name, dir_fd=fd)
            continue
        if st.st_dev != dev:
            kept.append(f"{shown}/{name} (another volume)")
            continue
        child = os.open(name, _DIR_FLAGS, dir_fd=fd)
        try:
            if _ident(os.fstat(child)) != _ident(st):
                kept.append(f"{shown}/{name} (changed while deleting)")
                continue
            _empty(child, dev, kept, f"{shown}/{name}")
        finally:
            os.close(child)
        try:
            os.rmdir(name, dir_fd=fd)
        except OSError as exc:
            kept.append(f"{shown}/{name} ({exc.strerror})")


def _one(plan: Plan, entry: Entry, parent: int) -> str | None:
    """Delete one entry held in folder `parent`; None when deleted, else why not."""
    name = Path(entry.path).name
    try:
        st = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return "already gone"
    if _ident(st) != entry.ident or stat.S_ISDIR(st.st_mode) != entry.is_dir:
        return "not deleted, it changed since the card (another file or folder now)"
    if not entry.is_dir:
        if plan.program == "rmdir":
            return "not deleted, not a folder"
        os.unlink(name, dir_fd=parent)
        return None
    if plan.program == "unlink" or plan.program == "rm" and not (plan.recursive or plan.empty_dirs):
        return "not deleted, it is a folder"
    if plan.program == "rm" and plan.recursive:
        fd = os.open(name, _DIR_FLAGS, dir_fd=parent)
        kept: list = []
        try:
            if _ident(os.fstat(fd)) != entry.ident:
                return "not deleted, it changed since the card"
            _empty(fd, entry.ident[0], kept, entry.path)
        finally:
            os.close(fd)
        if kept:
            return "partly deleted; left in place: " + "; ".join(kept)
        if _ident(os.stat(name, dir_fd=parent, follow_symlinks=False)) != entry.ident:
            return "emptied, but not removed: it changed since the card"
    os.rmdir(name, dir_fd=parent)
    return None


def carry_out(plan: Plan) -> dict:
    """Delete the card's entries, each only if it is still what the card listed (see the module's text). The step's
    result: what was deleted, and each entry refused or that failed, with why."""
    deleted, failed = [], []
    for entry in plan.entries:
        try:
            parent = _open_chain(entry)
        except _Changed:
            failed.append(f"{entry.path}: not deleted, a folder on its path changed since the card (a link now, or "
                          "another folder)")
            continue
        except OSError as exc:
            failed.append(f"{entry.path}: not deleted ({exc.strerror})")
            continue
        try:
            why = _one(plan, entry, parent)
        except (OSError, RecursionError) as exc:
            # review 1 (P3-2, P3-3): a folder emptied partway is reported so, not as untouched
            err = exc.strerror if isinstance(exc, OSError) else "folders nested too deep"
            why = (f"stopped partway ({err}); some of what it held may already be deleted" if entry.is_dir
                   else f"not deleted ({err})")
        finally:
            os.close(parent)
        (deleted.append(entry.path) if why is None else failed.append(f"{entry.path}: {why}"))
    if not plan.force:
        failed += [f"{m}: no such file or folder" for m in plan.missing]
    lines = [f"deleted: {p}" for p in deleted] + failed
    return {"ok": not failed, "exit_code": 0 if not failed else 1, "stdout": "\n".join(lines), "stderr": "",
            "deleted": deleted, "not_deleted": failed,
            "note": f"Arslan deleted these entries itself (not `{plan.program}`), each only if it was still what the "
                    "card listed; nothing else was deleted."}
