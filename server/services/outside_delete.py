"""#1266 row 2, design B (the coordinator's decision of 2026-12-12): a delete outside the working folder that asks its
once-only card is carried out by Arslan itself, never by the shell's `rm`.

When the card is shown (`resolve`), the delete line is read by `delete_to_trash.plan` only (review 2, B-narrow: one
`rm`, `rmdir` or `unlink`, literal paths, nothing else on the line: no `cd`, glob, backslash or redirect, so the gate,
bash and the card read the same paths). Each path is one entry: its folder by its real path, then its own name, not
followed. Each entry is recorded with the identity (device, inode) of every folder from `/` down to it and of the entry
itself. The card lists the entries, with a count, and says the delete is permanent. The entry is refused if it is a
critical path or another volume's root, by identity. An entry on a path into, or through, the working folder or another folder a sandboxed command can write is
refused there, by identity, as is one that holds such a folder.

On the click (`carry_out`), each entry is reached from `/` one folder at a time, opened with no link followed
(`O_NOFOLLOW`), each folder's identity compared with the card's; the entry itself is compared too. Any change (a link
now, another folder or file now) refuses that entry, which the step reports. A folder is emptied through descriptors
(no link followed, no other volume entered) and then removed. Nothing else is deleted.
"""
from __future__ import annotations

import errno
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

#: The programs this reads (their flags are `delete_to_trash.plan`'s). `trash` isn't read: such a line is refused, as
#: main refused every delete outside the working folder.
_PROGRAMS = frozenset({"rm", "rmdir", "unlink"})
#: How many entries a card names before "and N more".
SHOWN = 10
#: The most entries a delete card may name: every one must be on the card, and the Mac card shows `TOUCHES_MAX`
#: (web/src/lib/commandRisk.ts, 6) targets, the phone the card line's first `SHOWN` (delta max review of b18eb018c:
#: a seventh entry rode on "and 1 more"). A longer line is refused, with a note to delete in smaller groups.
CARD_ENTRIES = 6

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


def _link_in(folder: Path, place_ids: set) -> Path | None:
    """The first name on `folder`'s path, as written, that is a link sitting in one of the folders `place_ids` names
    by identity (device, inode), or in a folder inside one, or None. Read as the kernel goes: each name in the real
    folder before it. By identity (delta max review of b18eb018c): `realpath` keeps the spelling of names that aren't
    links, so `/PRIVATE/tmp`, `/System/Volumes/Data/private/tmp` or the working folder in another case would miss a
    comparison of paths. The root's own links (`/tmp`, `/var`, `/etc`) sit in `/`, which no sandboxed command writes."""
    here = Path("/")
    for part in folder.parts[1:]:
        nxt = here / part
        if os.path.islink(nxt) and _ancestor_ids(here) & place_ids:
            return nxt
        here = Path(os.path.realpath(nxt))
    return None


def resolve(line: str, cwd: Path, writable) -> Plan:
    """The entries the card lists for this plain delete, or `Refused` (see the module's text). `writable`: every
    folder a sandboxed command of this run can write (the working folder, the run's temp and cache folders)."""
    from server.services import delete_to_trash as dt
    # review 2 of design B (the coordinator's decision of 2026-12-12, B-narrow): only the line `delete_to_trash.plan`
    # reads (one `rm`, `rmdir` or `unlink`, flags from `-rRfdv`, literal paths and nothing else: no `cd`, glob,
    # backslash, variable, redirect or `;`), the reader design A and the Full access Trash path use. Each path then
    # names one entry, read as the kernel reads the path; any other line is refused, as main refused it.
    read = dt.plan(line)
    if read is None or read.verb not in _PROGRAMS:
        raise Refused("it isn't one plain `rm`, `rmdir` or `unlink` with its paths written out")
    program = read.verb
    flags = {"r"} if read.recursive else set()
    flags |= {"f"} if read.force else set()
    flags |= {"d"} if read.empty_dirs else set()
    base = Path(os.path.realpath(cwd))
    places = [p for p in writable if p is not None]
    writable_ids = {i for i in map(_safe_id, places) if i is not None}
    holds_writable: set = set()
    for p in places:
        holds_writable |= _ancestor_ids(p)
    entries, missing, refused, seen = [], [], [], set()
    for target in read.targets:
        path = Path(os.path.expanduser(target)) if target.startswith("~") else Path(target)
        path = path if path.is_absolute() else base / path
        name = path.name             # `plan` refuses a path ending in `.`, `..` or `/`; `/` itself is critical
        # max review of 381d48d26 (P2-1): the path as written must not go through a link in a folder a sandboxed
        # command can write (it may be that command's link, re-pointed before the click); the checks below see only
        # the real path, past the link
        planted = _link_in(path.parent, writable_ids)
        if planted is not None:
            refused.append(str(planted))
            continue
        real_folder = Path(os.path.realpath(path.parent))
        names = [name]
        # #1268 round 3, F2: `realpath` resolves `..` after a name the kernel can't go through (`missing/..`,
        # `file/..`, a folder that can't be searched, a loop of links); the kernel refuses such a path, so rm deletes
        # nothing there and the card lists nothing
        try:
            if _ident(os.stat(path.parent)) != _ident(os.stat(real_folder)):
                missing.append(target)
                continue
        except OSError:
            missing.append(target)
            continue
        try:
            chain = _chain(real_folder)
        except FileNotFoundError:
            missing.append(target)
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
            # #1279 (P3-1): told apart by path, not inode: two hard links to one file are two names rm removes
            if str(path) in seen:
                continue
            seen.add(str(path))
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
            if len(entries) > CARD_ENTRIES:
                raise Refused(f"it names more than {CARD_ENTRIES} entries, more than its card can show in full "
                              f"(delete them in groups of up to {CARD_ENTRIES})")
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
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError as exc:
        # #1279 (P3-2): `rmdir` or `rm -d` on a folder that isn't empty deletes nothing, as they do
        if exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
            return "not deleted, the folder is not empty"
        raise
    return None


def carry_out(plan: Plan) -> dict:
    """Delete the card's entries, each only if it is still what the card listed (see the module's text). The step's
    result: what was deleted, and each entry refused or that failed, with why."""
    deleted, failed, notes = [], [], []
    for entry in plan.entries:
        # #1279 (P3-7): `rm -rf p p/c`: `p/c` went with `p`; with `-f` rm says nothing about it, without it reports it
        holder = next((d for d in deleted if Path(entry.path).is_relative_to(d)), None)
        if holder is not None:
            (notes if plan.force else failed).append(f"{entry.path}: already deleted with {holder}")
            continue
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
    lines = [f"deleted: {p}" for p in deleted] + notes + failed
    return {"ok": not failed, "exit_code": 0 if not failed else 1, "stdout": "\n".join(lines), "stderr": "",
            "deleted": deleted, "not_deleted": failed,
            "note": f"Arslan deleted these entries itself (not `{plan.program}`), each only if it was still what the "
                    "card listed; nothing else was deleted."}
