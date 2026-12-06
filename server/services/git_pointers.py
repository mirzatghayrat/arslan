"""#1206: the pointers git follows to reach a repository's metadata, judged after a command like its settings.

For each repository the guard recorded before the command (`git_config_guard.Snapshot.repos`), `record` keeps:
- the entry at its name: a folder (a bare repository, a `.git` folder) or a gitfile (its bytes), and the identity of
  the git folder it reached;
- each linked worktree's `commondir` under its common folder;
- `objects/info/alternates` and `objects/info/http-alternates`;
- the identity of `objects`, `refs`, `info` and `modules` in its common folder (a link at one of those names is a
  pointer too).

After the command, `judge` holds every recorded repository's pointers to three rules, by where they lead now, not
only when their text changed in this command:
(a) a pointer that now leads through a place this command could write other than the work folder (the writable
    roots its sandbox is given here: run temp and the commands cache area) or Arslan's data folder is undone; when
    what it leads to there is the repository's own git folder or objects (moved there), that folder is moved back to
    its name first, with one no-replace rename (never over anything, never copy-then-delete);
(b) a gitfile or `commondir` that leads to a git folder other than its recorded one is undone, unless it is a
    worktree's or module's git folder that git made for that repository (`worktrees/<n>` with a `gitdir` pointing
    back at the gitfile, `modules/<n>` for a submodule in `.gitmodules`); a worktree's `commondir` must lead to the
    recorded common folder and nowhere else, new worktrees included;
(c) any alternates line new or changed since the snapshot is put back, whatever it points to.

A repository the command made itself is its own business; an unchanged pointer that leads where it did is left; a
tracked folder that is simply gone, or holds another folder, is no pointer (only a link at its name is). What can't
be undone (another volume, a name taken) is left as it is and named with what ends it: the repository is unresolved
(`Outcome.unresolved`), so the next command that reaches it is checked again first. `judge` acts once, at the first
full check of a snapshot; a later check of it (`resolve`) never writes or moves anything: a stop holds while the
paths it names are as they were when it was made (`still`), so whatever the user, or undo, puts there ends it."""
from __future__ import annotations

import contextlib
import errno
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

#: The folders in a common folder where a link at the name would send git elsewhere (`hooks` is #1161's: a link there
#: is renamed aside by the hooks check).
_SUBDIRS = ("objects", "refs", "info", "modules")
_ALTERNATES = ("alternates", "http-alternates")
_MAX_POINTER = 4096


@dataclass
class Pointers:
    places: tuple[Path, ...] = ()
    #: the entry at each recorded repository's name: ("dir", None) or ("file", bytes); with its git folder's real path
    #: and identity when it was recorded
    names: dict[Path, tuple[str, bytes | None, Path, tuple | None]] = field(default_factory=dict)
    #: each common folder (real path) with its identity, its worktrees' `commondir` bytes and its alternates bytes
    commons: dict[Path, tuple | None] = field(default_factory=dict)
    commondirs: dict[Path, bytes] = field(default_factory=dict)
    alternates: dict[Path, bytes | None] = field(default_factory=dict)
    subdirs: dict[Path, tuple | None] = field(default_factory=dict)


def _id(path: Path) -> tuple | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_dev, st.st_ino


def _small(path: Path) -> bytes | None:
    """A regular file's bytes (never through a link, at most `_MAX_POINTER`), else None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return os.read(fd, _MAX_POINTER + 1)[:_MAX_POINTER + 1]
    finally:
        os.close(fd)


def _gitfile_written(entry: Path, data: bytes) -> Path | None:
    """A gitfile's `gitdir:` path as written, made absolute (relative to the gitfile's folder), or None."""
    text = data.decode("utf-8", errors="replace").strip()
    if not text.startswith("gitdir:"):
        return None
    target = Path(text[len("gitdir:"):].strip())
    return target if target.is_absolute() else entry.parent / target


def _gitfile_target(entry: Path, data: bytes) -> Path | None:
    """Where a gitfile's `gitdir:` line leads, resolved, or None."""
    written = _gitfile_written(entry, data)
    return Path(os.path.realpath(written)) if written is not None else None


def _commondir_written(worktree: Path, data: bytes) -> Path:
    target = Path(data.decode("utf-8", errors="replace").strip())
    return target if target.is_absolute() else worktree / target


def _commondir_target(worktree: Path, data: bytes) -> Path:
    return Path(os.path.realpath(_commondir_written(worktree, data)))


def _under(path: Path, places) -> bool:
    return any(path == p or p in path.parents for p in places)


def _through(written: Path, places) -> bool:
    """(a): whether a pointer written as `written` (absolute) leads through one of `places`: its path as written, each
    link on the way (its own target, before going on), or where it ends."""
    if _under(Path(os.path.normpath(written)), places) or _under(Path(os.path.realpath(written)), places):
        return True
    here = Path("/")
    for part in Path(os.path.normpath(written)).parts[1:]:
        here = here / part
        try:
            if not stat.S_ISLNK(os.lstat(here).st_mode):
                continue
            link = Path(os.readlink(here))
        except OSError:
            return False
        step = Path(os.path.normpath(link if link.is_absolute() else here.parent / link))
        if _under(step, places) or _under(Path(os.path.realpath(step)), places):
            return True
        here = Path(os.path.realpath(here))
    return False


def record(repos: dict, places=()) -> Pointers:
    """Before the command: the pointers of each repository git answered for (`repos`: entry -> (git folder, common
    folder, hooks folder))."""
    found = Pointers(tuple(Path(os.path.realpath(p)) for p in places))
    for entry, answer in repos.items():
        if answer is None:
            continue
        git_dir, common = Path(answer[0]), Path(answer[1])
        try:
            st = os.lstat(entry)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            found.names[entry] = ("dir", None, git_dir, _id(git_dir))
        elif stat.S_ISREG(st.st_mode) and (data := _small(entry)) is not None:
            found.names[entry] = ("file", data, git_dir, _id(git_dir))
        if common in found.commons:
            continue
        found.commons[common] = _id(common)
        with contextlib.suppress(OSError), os.scandir(common / "worktrees") as worktrees:
            for each in worktrees:
                if each.is_dir(follow_symlinks=False) and (data := _small(Path(each.path) / "commondir")) is not None:
                    found.commondirs[Path(each.path) / "commondir"] = data
        for name in _ALTERNATES:
            found.alternates[common / "objects" / "info" / name] = _small(common / "objects" / "info" / name)
        for name in _SUBDIRS:
            path = common / name
            try:
                is_dir = stat.S_ISDIR(os.lstat(path).st_mode)
            except OSError:
                is_dir = False
            found.subdirs[path] = _id(path) if is_dir else None
    return found


@dataclass
class Judged:
    undone: list[str] = field(default_factory=list)       # pointers put back or set aside, as "path (why)"
    moved_back: list[str] = field(default_factory=list)   # folders moved back to their names
    stops: dict[Path, str] = field(default_factory=dict)  # repository (top) -> what ends it
    #: repository (top) -> the paths each of its stops names, with their state then (`still`)
    holds: dict[Path, list] = field(default_factory=dict)
    changed: bool = False                  # a pointer to metadata put right: the hooks are judged again (not alternates)


def _state(path: Path) -> tuple | None:
    """What is at `path` now, for `still`: a folder by identity; anything else by identity, size and change time."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISDIR(st.st_mode):
        return stat.S_IFMT(st.st_mode), st.st_dev, st.st_ino
    return stat.S_IFMT(st.st_mode), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _stop(out: Judged, top: Path, why: str, *paths: Path) -> None:
    out.stops.setdefault(top, why)
    out.holds.setdefault(top, []).append([(path, _state(path)) for path in paths])


def still(holds: list) -> bool:
    """Whether a stop holds: some stop of the repository names paths that are all as they were when it was made."""
    return any(all(_state(path) == was for path, was in group) for group in holds)


def judge(found: Pointers, folder: Path, aside_name, top_of) -> Judged:
    """After the command (see the module's text). `aside_name(name)`: a name git never reads, for an entry set aside;
    `top_of(entry)`: the repository an entry belongs to, for a stop."""
    out = Judged()
    places = found.places
    # A common folder whose path now holds another folder (a trade, a nesting) is the settings check's (#1187, by
    # identity): its alternates, worktrees and subfolders here are that other folder's, not this repository's.
    same = {common for common, was in found.commons.items() if was is not None and _id(common) == was}
    for entry, (kind, data, git_dir, git_id) in found.names.items():
        try:
            _one_name(entry, kind, data, git_dir, git_id, places, out, aside_name, top_of, found, folder)
        except OSError as exc:
            _stop(out, top_of(entry), f"its git entry `{entry}` couldn't be put right ({exc.strerror or exc}); "
                  "put it back as it was before the command", entry)
    for path, data in found.commondirs.items():
        if path.parent.parent.parent not in same:
            continue
        try:
            _one_commondir(path, data, found, out)
        except OSError as exc:
            _stop(out, Path(os.path.realpath(path.parent.parent.parent)),
                  f"`{path}` couldn't be put back ({exc.strerror or exc}); write "
                  f"`{data.decode(errors='replace').strip()}` into it again", path)
    for common in same:                               # (b) new worktrees too: commondir leads to its common folder only
        with contextlib.suppress(OSError), os.scandir(common / "worktrees") as worktrees:
            for each in worktrees:
                path = Path(each.path) / "commondir"
                if path not in found.commondirs and each.is_dir(follow_symlinks=False) and \
                        (now := _small(path)) is not None and _commondir_target(Path(each.path), now) != common:
                    _write_over(path, b"../..\n")
                    out.undone.append(f"commondir: {path} (led to another repository)")
                    out.changed = True
    for path, data in found.alternates.items():
        if path.parents[2] not in same:
            continue
        now = _small(path) if path.exists() or path.is_symlink() else None
        if now == data and not path.is_symlink():
            continue
        try:
            if data is None:
                path.unlink()
            else:
                _write_over(path, data)
            out.undone.append(f"{path.name}: {path} (an objects source this command added or changed)")
            # no `changed`: an objects source changes no setting or hook git reads, so nothing is asked again (H8)
        except OSError as exc:
            _stop(out, Path(os.path.realpath(path.parents[2])),
                  f"`{path}` couldn't be put back ({exc.strerror or exc}); remove the line this command added", path)
    for path, was in found.subdirs.items():
        if was is None or path.parent not in same:
            continue
        try:
            _one_subdir(path, was, places, out, aside_name)
        except OSError as exc:
            _stop(out, Path(os.path.realpath(path.parent)),
                  f"`{path}` was replaced by a link ({exc.strerror or exc}); move the folder this repository had there "
                  f"back to `{path}`", path)
    return out


def _one_name(entry, kind, data, git_dir, git_id, places, out: Judged, aside_name, top_of, found: Pointers,
              folder: Path) -> None:
    try:
        st = os.lstat(entry)
    except FileNotFoundError:
        return                    # nothing at its name: gone, no pointer (the settings check says where it went)
    now_is_dir = stat.S_ISDIR(st.st_mode)
    if kind == "dir" and now_is_dir:
        return
    if kind == "file" and stat.S_ISREG(st.st_mode):
        now = _small(entry)
        target = _gitfile_target(entry, now) if now is not None else None
        through = now is not None and (written := _gitfile_written(entry, now)) is not None and \
            _through(written, places)
        own = target is not None and git_id is not None and _id(target) == git_id
        if target is not None and not through and (now == data or own):
            return                                    # leads where it did, or to its own git folder moved in reach
        if own:
            _move_back(target, git_dir, out)          # (a) the repository's own git folder, moved there: back first
        elif target is not None and not through and _made_by_git(entry, target, found):
            return
        _write_over(entry, data)
        out.undone.append(f"gitfile: {entry} (led to {target or 'nothing'})")
        out.changed = True
        return
    # A folder's name now holds a gitfile or a link (or a gitfile's name a link): set aside, never read through.
    target = None
    if stat.S_ISREG(st.st_mode) and (now := _small(entry)) is not None:
        target = _gitfile_target(entry, now)
    elif stat.S_ISLNK(st.st_mode):
        target = Path(os.path.realpath(entry))
    parent = os.open(entry.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        new = aside_name(entry.name)
        from server.services import delete_to_trash
        delete_to_trash._rename_excl(parent, entry.name, parent, new)
    finally:
        os.close(parent)
    what = "link" if stat.S_ISLNK(st.st_mode) else "gitfile"
    out.undone.append(f"{what}: {entry} (set aside as {new}; it led to {target or 'nothing'})")
    out.changed = True
    if kind != "dir" or git_id is None:
        return
    # The repository this name held, wherever it is now: behind the pointer (a), or renamed in the work folder (the
    # command put a pointer to another repository at its name, S1). Back to its name; nowhere to be found, it is said.
    own = target if target is not None and _id(target) == git_id else _find(Path(os.path.realpath(folder)), git_id)
    if own is not None:
        _move_back_or_stop(own, entry, out, top_of)
    else:
        out.undone.append(f"{what}: {entry} (the repository it held isn't in the working folder any more)")


#: How many folders `_find` looks at, at most (the guard's walk's own bound).
_MAX_FIND = 30_000


def _find(root: Path, want: tuple) -> Path | None:
    """The folder in `root` (at any depth, no link followed, not inside `objects` or `node_modules`) whose identity is
    `want`, or None; at most `_MAX_FIND` folders."""
    stack, seen = [root], 0
    while stack and seen < _MAX_FIND:
        here = stack.pop()
        seen += 1
        try:
            with os.scandir(here) as found:
                entries = list(found)
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if (st.st_dev, st.st_ino) == want:
                return Path(entry.path)
            if entry.name not in ("objects", "node_modules"):
                stack.append(Path(entry.path))
    return None


def _made_by_git(entry: Path, target: Path, found: Pointers) -> bool:
    """(b), H11: `target` is a worktree's or module's git folder git made for a recorded repository: `worktrees/<n>`
    whose `gitdir` leads back to `entry`, or `modules/<n>` for a submodule listed in that repository's `.gitmodules`."""
    for common in found.commons:
        if target.parent == common / "worktrees":
            back = _small(target / "gitdir")
            return back is not None and Path(os.path.realpath(back.decode(errors="replace").strip())) == \
                Path(os.path.realpath(entry))
        if common / "modules" in target.parents:
            listed = _small(common.parent / ".gitmodules") or b""
            return f"path = {os.path.relpath(entry.parent, common.parent)}".encode() in listed
    return False


def _one_commondir(path: Path, data: bytes, found: Pointers, out: Judged) -> None:
    common = path.parent.parent.parent
    now = _small(path)
    if now is None:
        return
    if _commondir_target(path.parent, now) == Path(os.path.realpath(common)) and \
            not _through(_commondir_written(path.parent, now), found.places):
        return
    _write_over(path, data)
    out.undone.append(f"commondir: {path} (led to {_commondir_target(path.parent, now)})")
    out.changed = True


def _one_subdir(path: Path, was: tuple, places, out: Judged, aside_name) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None
    if st is None or not stat.S_ISLNK(st.st_mode):
        return                    # gone, or a folder (its own or a copy, the user's repair or undo's): no pointer
    target = Path(os.path.realpath(path))              # a link at the name: set aside, never read through
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        new = aside_name(path.name)
        from server.services import delete_to_trash
        delete_to_trash._rename_excl(parent, path.name, parent, new)
        # a link holds nothing of the user's: removed, so no name is left in the git folder, which undo doesn't cover
        removed = stat.S_ISLNK(os.stat(new, dir_fd=parent, follow_symlinks=False).st_mode)
        if removed:
            os.unlink(new, dir_fd=parent)
    finally:
        os.close(parent)
    out.undone.append(f"{path.name} link: {path} ({'removed' if removed else f'set aside as {new}'}; it led to "
                      f"{target})")
    out.changed = True
    original = target if _id(target) == was else _beside(path, was)
    if original is None:
        raise OSError(errno.ENOENT, "the folder it replaced isn't in the repository or behind the link")
    _move_back(original, path, out)


def _beside(path: Path, was: tuple) -> Path | None:
    """The folder with identity `was` among `path`'s siblings (`objects-old`), or None."""
    with contextlib.suppress(OSError), os.scandir(path.parent) as found:
        for each in found:
            with contextlib.suppress(OSError):
                if each.is_dir(follow_symlinks=False) and (each.stat(follow_symlinks=False).st_dev,
                                                           each.inode()) == was:
                    return Path(each.path)
    return None


def _move_back_or_stop(source: Path, name: Path, out: Judged, top_of) -> None:
    """`_move_back`, or a stop that says where the repository is and where it must go (H7): both left as they are."""
    try:
        _move_back(source, name, out)
    except OSError as exc:
        _stop(out, top_of(name), f"your repository `{name.name}` is at `{source}`, where this command put it, and "
              f"couldn't be moved back ({exc.strerror or exc}): move it back to `{name}`", name, source)


def _move_back(source: Path, name: Path, out: Judged) -> None:
    """`source` (a folder, found by identity) to `name`, with one no-replace rename through descriptors: never over
    anything, never copied. OSError (EXDEV on another volume, EEXIST when the name is taken) leaves both as they are."""
    from server.services import delete_to_trash
    src = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        dst = os.open(name.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            delete_to_trash._rename_excl(src, source.name, dst, name.name)
        finally:
            os.close(dst)
    finally:
        os.close(src)
    out.moved_back.append(f"{name} (from {source})")
    out.changed = True


def _write_over(path: Path, data: bytes) -> None:
    """`data` at `path`, through a new file renamed over the name in its folder (a link there is replaced, not
    followed), owner-readable."""
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        temp = f".arslan-pointer-{os.getpid()}-{path.name}"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=folder)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.rename(temp, path.name, src_dir_fd=folder, dst_dir_fd=folder)
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(temp, dir_fd=folder)
            raise
    finally:
        os.close(folder)
