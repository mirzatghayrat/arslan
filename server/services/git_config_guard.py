"""HR-1b (v0.1.64): git may update a repository's config under this conversation's git_config grant; what it may change
there is an allowlist, and everything else is put back after the command.

Under the grant the commands profile leaves the config names (`run_later.GIT_CONFIG`) writable where this walk looks.
terminal_exec calls `snapshot` before (every such config under the work folder, by a bounded walk; an error fails
closed: the command runs held) and `restore` after: a changed or new config is read by git's own reader in a fixed
environment; a key off ALLOWED added, changed or removed is put back (the pre-run bytes with only the allowed changes
replayed, or a new repository's file minus every key off the list), read back and compared, written atomically; any
step failing restores the pre-run bytes whole. Review delta 2: the group ends first; a snapshot starts from the last
put-back (`_BASELINES`); a config with a second name drops the lift (`Linked`); a put-back still refused once flags
and ACL are cleared is `held` and ends the grant. Review deltas 3 and 4: a process in its own session can write after
the put-back, so once any folder had the grant every command, of any conversation, is preceded by `recheck`, refused
if a walk or a put-back fails; a config removed alone is written back. Not covered (residuals): a writer after that
check, git outside Arslan or in its other runners (plugin hooks, MCP servers); the file tools run no git. The model
reads key names, never a value. Codex's corpus owns the adversarial shapes: see the PR body.

HR-1c, D: a path rule can't see a write to what git later reads through another name (a `.git` file or link,
`commondir`, a submodule at any depth, a bare repository, a hooks path or setting in an included file). So around
every command in the sandbox, and one under the outside floor that holds run-later files, where seatbelt can start,
`snapshot(view=True)` also records git's own view of each repository the same walk finds (`view`: git, common and
hooks folders, `rev-parse` only), each hooks folder's entries and the keys off ALLOWED reached through an include;
`restore` puts the configs git reads back through the allowlist above (with or without the grant; without it nothing
goes into HR-1b's baseline cache `_BASELINES` or into `WATCHED`, while D still walks, asks git, writes configs back,
quarantines, and keeps the last complete snapshot as the recovery point of a check that didn't finish), then
quarantines new or changed hooks inside the work folder, names a moved repository, renames aside a new `.git` pointing
outside, and checks the includes (`_check_includes`). Nothing a repository names runs: files are read directly, and
git runs only `rev-parse` and `config --list`/`--file` under `_env`, the first two in a read-only, no-network seatbelt
profile with a time limit. Review delta 1 (G2): an incomplete check fails closed per repository: before the command
it doesn't start (`incomplete`); after it, the repository stays unresolved (`UNRESOLVED`) and the next command that
reaches it is refused until `resolve` checks it again against the last complete snapshot and finishes. Without a git
binary at `_GITS` (nothing can run a hook through git) it is a note only.
"""
from __future__ import annotations

import contextlib
import ctypes
import errno
import hashlib
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field, fields
from pathlib import Path

#: The keys git may change under the grant: (section, has a subsection, variable), as git compares them: section and
#: variable names fold case, a subsection is kept verbatim. Nothing here names a program.
ALLOWED: frozenset[tuple[str, bool, str]] = frozenset({
    ("remote", True, "url"), ("remote", True, "fetch"), ("remote", True, "pushurl"),
    ("branch", True, "remote"), ("branch", True, "merge"), ("branch", True, "rebase"),
    ("user", False, "name"), ("user", False, "email"),
    ("core", False, "repositoryformatversion"), ("core", False, "filemode"), ("core", False, "bare"),
    ("core", False, "logallrefupdates"), ("core", False, "ignorecase"), ("core", False, "precomposeunicode"),
    ("init", False, "defaultbranch"),
    ("submodule", True, "url"), ("submodule", True, "active"),
    ("pull", False, "rebase"), ("push", False, "default"),
})

#: How many folders the walk opens before it gives up (fails closed). node_modules and `.git` folders aren't opened.
MAX_FOLDERS = 30_000
_MAX_CONFIG = 1 << 20
_TIMEOUT_S = 10
#: A real git first: /usr/bin/git is xcrun's shim, which under a fresh empty home takes about 0.9 s a run.
_GITS = ("/Library/Developer/CommandLineTools/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git",
         "/Applications/Xcode.app/Contents/Developer/usr/bin/git", "/usr/bin/git")
#: At most this many key names in what the model reads, each cut to this length.
_NAMES_SHOWN, _NAME_MAX = 20, 120
#: D: `view`'s limit for each batch of repositories (past it, those are unanswered: fail closed), the entries read in
#: one hooks folder, an included file's names in the message, and the sandbox git is asked in.
VIEW_TIMEOUT_S, _MAX_HOOKS, _PATH_MAX = 5, 1000, 400
_SANDBOX_EXEC = "/usr/bin/sandbox-exec"
#: Where moved hooks and included files go; None is Arslan's data folder (`quarantine/git-hooks`), closed to commands.
QUARANTINE: Path | None = None


class GuardError(Exception):
    """The check could not be done: the caller fails closed."""


Key = tuple[str, str | None, str]       # (section folded, subsection verbatim or None, variable folded)


def split_key(name: str) -> Key:
    """A key as git prints it (`section[.subsection].variable`), folded the way git compares it."""
    first, last = name.find("."), name.rfind(".")
    if first <= 0 or last == len(name) - 1:
        raise GuardError("a config key git printed has no section or variable")
    return name[:first].lower(), (name[first + 1:last] if last > first else None), name[last + 1:].lower()


def allowed(key: Key | str) -> bool:
    section, subsection, variable = split_key(key) if isinstance(key, str) else key
    return (section, subsection is not None, variable) in ALLOWED


def _entries(folder: Path) -> list[os.DirEntry]:
    with os.scandir(folder) as found:
        return list(found)


class _Named:
    """#1187 (the reviewer's P2 cells): an entry of a git folder the user may search but not read (0o311, 0o111),
    found by the name git opens it by, as git finds it there. Only `name`, `path` and `is_dir` are read."""

    def __init__(self, folder: Path, name: str, st: os.stat_result):
        self.name, self.path, self._dir = name, str(folder / name), stat.S_ISDIR(st.st_mode)

    def is_dir(self, follow_symlinks: bool = True) -> bool:
        return self._dir


def _by_name(folder: Path, names) -> list:
    """The entries of `folder` with these names, each looked up by its name (lstat): what git opens there."""
    out = []
    for name in names:
        try:
            out.append(_Named(folder, name, os.lstat(folder / name)))
        except FileNotFoundError:
            continue
    return out


def _git_entries(git: Path) -> list:
    try:
        return _entries(git)
    except PermissionError:                     # searchable, not readable: git still opens these by name
        return _by_name(git, ("config", "config.worktree", "worktrees", "modules"))


def _git_dir_configs(git: Path) -> list[Path]:
    """The config files the grant lifts inside one `.git` folder, names folded as APFS folds them."""
    out: list[Path] = []
    for entry in _git_entries(git):
        name = entry.name.casefold()
        if name in ("config", "config.worktree") and not entry.is_dir(follow_symlinks=False):
            out.append(Path(entry.path))
        elif name in ("worktrees", "modules") and entry.is_dir(follow_symlinks=False):
            want = "config.worktree" if name == "worktrees" else "config"
            for each in _entries(Path(entry.path)):
                if each.is_dir(follow_symlinks=False):
                    out.extend(Path(inner.path) for inner in _entries(Path(each.path))
                               if inner.name.casefold() == want and not inner.is_dir(follow_symlinks=False))
    return out


def _private(folder: Path, closed) -> set[tuple[int, int]]:
    """The private folders the walk doesn't open, as HR-1's doesn't (#813 review 8), except one `folder` is in; the
    profile holds their configs under the grant too (`run_later.private_filters`)."""
    from server.services import run_later
    from server.services.sandbox_profile import real
    inside = real(Path(os.path.abspath(folder)))
    return run_later._identities(p for p in run_later.private_folders(closed) if not (p == inside or p in inside.parents))


def config_files(folder: Path, closed=()) -> list[Path]:
    """Every config the grant lifts under `folder`, sorted (the profile lifts only where this walk looks)."""
    return _walk(folder, closed)[0]


_GIT_FOLDER = frozenset({"head", "objects", "refs"})


def _walk(folder: Path, closed=()) -> tuple[list[Path], list[Path]]:
    """The configs the grant lifts, and (D) each repository by the entry git is pointed at: a `.git` folder, file or
    link, a bare repository (a folder holding HEAD, objects and refs, not walked into), and a submodule's git folder
    under `modules/` at any depth, `/` in its name included. No link, node_modules, private folder or `.git` folder
    past its configs and modules is opened. Too many folders, or an error, raises."""
    found: list[Path] = []
    repos: list[Path] = []
    private = _private(folder, closed)
    stack, opened = [(Path(folder), False)], 0          # (folder, inside a git folder's `modules`)
    while stack:
        current, modules = stack.pop()
        opened += 1
        if opened > MAX_FOLDERS:
            raise GuardError(f"more than {MAX_FOLDERS} folders to check")
        try:
            entries = _entries(current)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except PermissionError as exc:          # #1187 (P2 cells): a git folder git reads by name is one here too
            try:
                entries = _by_name(current, ("HEAD", "objects", "refs"))
            except OSError:
                entries = []                    # not even searchable: fails closed below
            if len(entries) < len(_GIT_FOLDER):
                raise GuardError(f"a folder could not be read: {exc.strerror or exc}") from None
        except OSError as exc:
            raise GuardError(f"a folder could not be read: {exc.strerror or exc}") from None
        if _GIT_FOLDER <= {entry.name.casefold() for entry in entries}:
            repos.append(current)
            stack.append((current / "modules", True))
            continue
        for entry in entries:
            name = entry.name.casefold()
            if name == ".git" and not modules and not entry.is_dir(follow_symlinks=False) and not _stopper(entry):
                repos.append(Path(entry.path))
            if not entry.is_dir(follow_symlinks=False) or (name == "node_modules" and not modules):
                continue
            try:
                if private and (entry.stat(follow_symlinks=False).st_dev, entry.inode()) in private:
                    continue
            except OSError as exc:
                raise GuardError(f"a folder could not be read: {exc.strerror or exc}") from None
            if name == ".git" and not modules:
                try:
                    found.extend(_git_dir_configs(Path(entry.path)))
                except OSError as exc:
                    raise GuardError(f"a .git folder could not be read: {exc.strerror or exc}") from None
                repos.append(Path(entry.path))
                stack.append((Path(entry.path) / "modules", True))
            else:
                stack.append((Path(entry.path), modules))
    return sorted(found), repos


def _stopper(entry: os.DirEntry) -> bool:
    """v0.1.66 (E16): an empty regular `.git` file, which a tool cache leaves to stop git looking further up (uv puts
    one in its `sdists` folder). git refuses it ("invalid gitfile format") in that folder and everywhere below, so
    nothing runs through it and it isn't a repository to check. One a command writes into isn't empty after it: the
    check then finds it as a new `.git` (`_check_hooks`). One with a second name (a hard link) is checked as before:
    a write through the other name isn't seen here. Read with the walk's own `lstat`; an error reads as a repository
    (checked as before)."""
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size == 0 and st.st_nlink == 1     # #1105 review: one name only


#: #1187 (v5, rule 1): each config's folder is held from the snapshot, opened with no link in any component and
#: O_CLOEXEC (no command inherits it), and the config is read, unlocked and put back through it until `release`. At
#: most this many per snapshot and in the process (launchd's soft open-file limit is 256); past either, the folder is
#: opened the same way at put-back time (rule 2), and a link in any component means nothing is written.
_HOLD_EACH, _HOLD_ALL = 32, 64
_HOLDING = [0]
_HOLD_LOCK = threading.Lock()


def _real_spelling(path: Path, folder: Path) -> Path:
    """`path` spelt from the work folder's real path (v5 row 6: a link above the work folder is not a link here);
    outside it, as git spelt it (absolute and resolved)."""
    try:
        return Path(os.path.realpath(folder)) / Path(os.path.abspath(path)).relative_to(folder)
    except ValueError:
        return path


def _open_dir(path: Path) -> int:
    """A descriptor on the folder at `path`, no link in any component. #1187 (the reviewer's P2 cell): a folder the
    user may search but not read (mode 0o311, 0o111) is still one git reads `config` in by name, so it is opened for
    search only (`O_SEARCH`): enough to judge its identity and its entries by name, never to list it."""
    from server.services import root_pin
    try:
        return root_pin.open_folder(str(path))
    except PermissionError:
        if not (root_pin._NOFOLLOW_ANY and hasattr(os, "O_SEARCH")):
            raise
        return os.open(str(path), os.O_SEARCH | os.O_DIRECTORY | os.O_CLOEXEC | root_pin._NOFOLLOW_ANY)


def _hold(folders: list[Path], folder: Path) -> dict[Path, int]:
    held: dict[Path, int] = {}
    for where in dict.fromkeys(folders):                # the walk's order: the work folder's own repository first
        with _HOLD_LOCK:
            if len(held) >= _HOLD_EACH or _HOLDING[0] >= _HOLD_ALL:
                break
            _HOLDING[0] += 1
        try:
            fd = _open_dir(_real_spelling(where, folder))
        except OSError:
            fd = None
        if fd is not None and not _trusted(fd):     # round 7: identity uncertain there: judged by name, as main
            os.close(fd)
            fd = None
        if fd is None:
            with _HOLD_LOCK:
                _HOLDING[0] -= 1
            continue
        held[where] = fd
    return held


def release(saved: Snapshot) -> None:
    """Closes what `saved` holds: on every exit (`restore`'s end, and a command that never started). #1187 (round 6):
    each held folder's identity stays recorded by its name, so a later check against this snapshot (`resolve`) judges
    the folder under that name by identity, as it does past the cap, never whatever is there now."""
    with _HOLD_LOCK:
        for where, fd in saved.held.items():
            with contextlib.suppress(OSError):
                saved.unheld_ids.setdefault(where, _fid(os.fstat(fd)))
            os.close(fd)
        _HOLDING[0] -= len(saved.held)
        saved.held.clear()


def _folder_of(saved: Snapshot, path: Path) -> tuple[int, bool]:
    """The descriptor of `path`'s folder, and whether the caller closes it: held, else opened now (no link)."""
    if (fd := saved.held.get(path.parent)) is not None:
        return fd, False
    try:
        fd = _open_dir(_real_spelling(path.parent, saved.folder))
    except (FileNotFoundError, NotADirectoryError):
        # round 8: nothing under the name, and the folder it held is elsewhere in the work folder (moved deeper, nested
        # in another repository): that folder, found by identity, is where its settings are read and put back
        want = saved.snap_ids.get(path.parent)
        if path.parent in saved.away and want is not None and (elsewhere := _find_by_id(saved, want)) is not None:
            return elsewhere, True
        raise
    if path.parent not in saved.unheld_ids and not _trusted(fd):
        return fd, True                         # round 7: identity uncertain there: by name, as main
    # #1187 round 2: another folder under that name (past the cap, a swap) gets nothing. Round 3: the first open
    # records it, so a repository the command made is held to the folder read before its put-back too.
    want = saved.unheld_ids.setdefault(path.parent, _fid(os.fstat(fd)))
    if _fid(os.fstat(fd)) != want:
        os.close(fd)
        if want == saved.snap_ids.get(path.parent) and (elsewhere := _find_by_id(saved, want)) is not None:
            return elsewhere, True              # #1187 (P1): a folder recorded at the snapshot, under another name now
        raise OSError(errno.ELOOP, "not the folder the check before the command read")
    return fd, True


def _find_by_id(saved: Snapshot, want) -> int | None:
    """A descriptor on the folder whose identity is `want`, looked for under the restore's candidate names (each opened
    with no link in any component); None when it is under none of them."""
    for where in sorted(saved.candidates):
        try:
            fd = _open_dir(_real_spelling(where, saved.folder))
        except OSError:
            continue
        if _fid(os.fstat(fd)) == want:
            return fd
        os.close(fd)
    return _scan_for(saved, want)


def _locate(saved: Snapshot, want) -> None:
    """Round 8: the recorded folder `want` found by identity (held or not), so the check after the put-back surveys it
    too where the walk can't go (nested in a bare repository): its hooks are judged by identity."""
    if (fd := _find_by_id(saved, want)) is not None:
        os.close(fd)


def _scan_for(saved: Snapshot, want) -> int | None:
    """#1187 round 8: the folder whose identity is `want`, looked for in the whole work folder (inside bare
    repositories too, which the walk doesn't enter: a repository nested in another), no link followed, at most
    `MAX_FOLDERS` folders; a descriptor (opened with no link in any component), else None. Found once, its name joins
    the candidates."""
    root = Path(os.path.realpath(saved.folder))
    stack, seen = [root], 0
    while stack and seen < MAX_FOLDERS:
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
            if _fid(st) == want:
                try:
                    fd = _open_dir(Path(entry.path))
                except OSError:
                    return None
                if _fid(os.fstat(fd)) == want:
                    saved.candidates.add(Path(entry.path))
                    saved.located.add(Path(entry.path))
                    return fd
                os.close(fd)
                return None
            stack.append(Path(entry.path))
    return None


def _read_in(saved: Snapshot, path: Path) -> tuple[os.stat_result, bytes] | None:
    """v5 property 1: the config at `path`, one regular file with one name, read through one descriptor opened in its
    folder's (never by path); None when missing. Linked for a link or a second name; GuardError otherwise."""
    try:
        folder, own = _folder_of(saved, path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise GuardError(f"a config's folder could not be opened: {exc.strerror or exc}") from None
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise Linked("a config is a link") from None
        raise GuardError(f"a config could not be read: {exc.strerror or exc}") from None
    finally:
        if own:
            os.close(folder)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise Linked("a config has another name, or is a link")
        data = os.read(fd, _MAX_CONFIG + 1)
        while len(data) <= _MAX_CONFIG and (more := os.read(fd, _MAX_CONFIG + 1 - len(data))):
            data += more
    finally:
        os.close(fd)
    if len(data) > _MAX_CONFIG:
        raise GuardError("a config is larger than 1 MiB")
    return st, data


class Linked(GuardError):
    """A config is not a regular file with one name (a hard link, or a link): no lift this run (review delta 2)."""


def _single(path: Path) -> os.stat_result | None:
    """`path`'s own metadata when it is a regular file with one name, None when missing; else Linked."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise GuardError(f"a config could not be read: {exc.strerror or exc}") from None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Linked("a config has another name, or is a link")
    return st


#: Review delta 2: each config as the last put-back left it (bytes, mode; None: a new repository's it couldn't write),
#: taken instead of the file. Oldest out past the caps. Cost: a key the user set outside Arslan meanwhile goes too.
_BASELINES: dict[Path, tuple[bytes, int] | None] = {}
_MAX_BASELINES, _MAX_BASELINE_BYTES = 4096, 32 << 20


def _keep_baseline(path: Path, value: tuple[bytes, int] | None) -> None:
    _BASELINES.pop(path, None)
    _BASELINES[path] = value
    while len(_BASELINES) > _MAX_BASELINES or sum(len(v[0]) for v in _BASELINES.values() if v) > _MAX_BASELINE_BYTES:
        del _BASELINES[next(iter(_BASELINES))]


@dataclass(frozen=True)
class Snapshot:
    folder: Path
    files: dict[Path, bytes]
    closed: tuple[Path, ...] = ()
    modes: dict[Path, int] = field(default_factory=dict)
    grant: bool = True              # under the git_config grant: baselines kept (without it: none, no WATCHED)
    viewed: bool = False            # D: git's view was taken (`repos`, `hooks`, `included`)
    repos: dict[Path, Answer | None] = field(default_factory=dict)
    hooks: dict[Path, dict[str, Hook]] = field(default_factory=dict)
    included: dict[Path, Included] = field(default_factory=dict)
    git: bool = True                # a git binary was found (`_GITS`): without one nothing runs hooks, so a note only
    #: #1174, #1187 (v5 point 4): each include target named at the snapshot, by real path: (device, inode, sha256) of
    #: the file then, or None when it wasn't there. No clock: a target that wasn't there is the run's (`_run_wrote`).
    include_files: dict[Path, tuple[int, int, str] | None] = field(default_factory=dict)
    #: #1161 (the audit): each hooks folder there was at the snapshot, by (device, inode): "was a hooks folder before
    #: the command" is decided by identity, not by a path read again after it.
    hook_ids: frozenset[tuple[int, int]] = frozenset()
    #: #1187 (v5, rule 1): each config folder held since the snapshot, by its path as walked (`release` empties it).
    held: dict[Path, int] = field(default_factory=dict)
    #: v5: the folders whose configs were put back through the folder held, which their path still was afterwards.
    settled: set[Path] = field(default_factory=set)
    #: #1187 round 8: recorded names whose folder was already elsewhere (moved, nested, gone) when the check began:
    #: the command's doing, never a process left running; and whether the check wrote any setting back (`wrote`).
    away: set[Path] = field(default_factory=set)
    #: #1206: the pointers of each repository git answered for (`git_pointers.record`), and the places this command could
    #: write other than the work folder (its sandbox's writable roots, and Arslan's data folder)
    pointers: object = None
    places: tuple = ()
    #: #1206: after the first full check, each repository's pointer stops (`git_pointers.Judged.holds`): a later check
    #: of this snapshot (`resolve`) writes and moves nothing, it only asks whether each stop still holds
    pointer_holds: object = None
    located: set[Path] = field(default_factory=set)   # round 8: repositories `_scan_for` found (nested in a bare one)
    wrote: list = field(default_factory=list)
    #: v5 rule 3: the repositories (real top) whose put-back couldn't be written: their pointer is still there.
    stuck: set[Path] = field(default_factory=set)
    #: #1187 round 2: an unheld config folder's (device, inode) at the snapshot; the put-back writes there only if the
    #: folder under that name is still it (else the repository is stuck, as for a held one moved).
    unheld_ids: dict[Path, tuple[int, int]] = field(default_factory=dict)
    #: #1187 round 3, for the check after the command: hooks folders git reaches only now (core.hooksPath), whose
    #: hook-name rule waits for the include step; and the repositories whose pointer that step undid (its include moved).
    pointed: list = field(default_factory=list)
    undone: set = field(default_factory=set)
    #: The config folders' identities at the snapshot (held or not): a folder found under another recorded name that is
    #: one of these is the user's own repository, never the command's (`_found_instead`).
    repo_ids: set = field(default_factory=set)
    #: Each config folder's identity at the snapshot, by its name then (held or not).
    snap_ids: dict = field(default_factory=dict)
    #: Each hooks folder's entries at the snapshot by its identity, so a hooks folder is judged against its own
    #: snapshot whichever name it ends under (two of the user's repositories traded names).
    hooks_by_id: dict = field(default_factory=dict)
    #: At the restore: every folder under a recorded or walked config's name, where a recorded folder past the cap is
    #: looked for by identity when its own name no longer leads to it.
    candidates: set = field(default_factory=set)
    #: At the restore: config names that held a folder, renamed aside within their folder so a config could be written.
    configs_aside: list = field(default_factory=list)


def snapshot(folder: Path, closed=(), *, grant: bool = True, view: bool = False, places=()) -> Snapshot:
    """Before the command: each config's path, bytes and mode, its baseline when there is one (under the grant), and
    with `view` git's own view (D), whose configs join the walk's. Raises GuardError (no grant this run), Linked
    under the grant when a config isn't a regular file with one name (without it such a file is left alone)."""
    folder = Path(os.path.abspath(folder))
    closed = tuple(closed)
    walked, repos = _walk(folder, closed)
    seen = _survey(repos) if view else _Survey({}, {}, [], {}, set())
    files, modes = {}, {}
    paths = _merged(walked, seen.configs)
    saved = Snapshot(folder, files, closed, modes, grant, view, seen.answers, seen.hooks, seen.included,
                     any(os.access(path, os.X_OK) for path in _GITS),
                     {Path(os.path.realpath(path)): was for path in seen.origins
                      if (was := _file_now(path)) is not None},
                     frozenset(i for where in seen.hooks if (i := _folder_id(where)) is not None),
                     _hold([path.parent for path in paths], folder))
    try:
        for path in paths:
            try:
                found = _read_in(saved, path)
            except Linked:
                if grant:
                    raise
                continue
            if found is None or (grant and path in _BASELINES and _BASELINES[path] is None):
                continue                                  # gone, or a new repository's whose put-back failed
            files[path], modes[path] = (grant and _BASELINES.get(path)) or (found[1], stat.S_IMODE(found[0].st_mode))
            if path.parent not in saved.held and (i := _repo_id(_real_spelling(path.parent, folder))) is not None:
                saved.unheld_ids.setdefault(path.parent, i)
        saved.include_files.update(_include_targets(files) | saved.include_files)
        saved.snap_ids.update({where: _fid(os.fstat(fd)) for where, fd in saved.held.items()})
        saved.snap_ids.update(saved.unheld_ids)
        saved.repo_ids.update(saved.snap_ids.values())
        saved.hooks_by_id.update({i: entries for where, entries in saved.hooks.items()
                                  if (i := _repo_id(where)) is not None})
        if view:                                          # #1206: the pointers git follows, and where they led
            from server.services import git_pointers
            object.__setattr__(saved, "places", tuple(places))      # set once, here (a frozen snapshot)
            object.__setattr__(saved, "pointers", git_pointers.record(seen.answers, saved.places))
    except BaseException:
        release(saved)
        raise
    return saved


_INCLUDE_SECTION = re.compile(rb'\s*\[\s*include(?:if\s+"[^"]*")?\s*\]', re.IGNORECASE)
_INCLUDE_PATH = re.compile(rb'\s*path\s*=\s*"?([^"\r\n]*?)"?\s*(?:[#;].*)?$', re.IGNORECASE)
#: v5 point 4: at most this many include targets recorded per snapshot; past it, one is judged as main judges it.
_MAX_TARGETS = 256


def _include_targets(files: dict[Path, bytes]) -> dict[Path, tuple[int, int, str] | None]:
    """v5 point 4: every `include.path` and `includeIf.<cond>.path` named in `files` and, to git's depth of 10, in the
    files they name, whatever the condition says now: each target's real path, and what it was (None: not there). A
    relative path is relative to the file that names it, `~/` the user's home, as git reads them."""
    found: dict[Path, tuple[int, int, str] | None] = {}
    todo = [(data, path.parent, 0) for path, data in files.items()]
    while todo and len(found) < _MAX_TARGETS:
        data, base, depth = todo.pop()
        inside = False
        for line in data.splitlines():
            if line.lstrip().startswith(b"["):
                inside = bool(_INCLUDE_SECTION.match(line))
            elif inside and (named := _INCLUDE_PATH.match(line)) and named.group(1).strip():
                raw = os.fsdecode(named.group(1).strip())
                target = Path(os.path.realpath(os.path.expanduser(raw) if raw.startswith("~") else base / raw))
                if target in found or len(found) >= _MAX_TARGETS:
                    continue
                got = _file_read(target)
                found[target] = got[0] if got else None
                if got is not None and depth < 10:
                    todo.append((got[1], target.parent, depth + 1))
    return found


def _fid(st: os.stat_result) -> tuple:
    """A folder's identity: device and inode. #1187 round 7: trusted only where an inode isn't given again to a new
    folder (`_trusted`: APFS, HFS+); creation time isn't part of it (setting a folder's times back moves it)."""
    return st.st_dev, st.st_ino


class _StatFs(ctypes.Structure):
    _fields_ = [("f_bsize", ctypes.c_uint32), ("f_iosize", ctypes.c_int32), ("f_blocks", ctypes.c_uint64),
                ("f_bfree", ctypes.c_uint64), ("f_bavail", ctypes.c_uint64), ("f_files", ctypes.c_uint64),
                ("f_ffree", ctypes.c_uint64), ("f_fsid", ctypes.c_int32 * 2), ("f_owner", ctypes.c_uint32),
                ("f_type", ctypes.c_uint32), ("f_flags", ctypes.c_uint32), ("f_fssubtype", ctypes.c_uint32),
                ("f_fstypename", ctypes.c_char * 16), ("f_mntonname", ctypes.c_char * 1024),
                ("f_mntfromname", ctypes.c_char * 1024), ("f_flags_ext", ctypes.c_uint32),
                ("f_reserved", ctypes.c_uint32 * 7)]


#: #1187 round 7: the volumes whose inode numbers are never given again to a new folder while the old one's may still
#: be held; on any other (FAT32 reuses one at once, exFAT, network shares, unknown) a folder's identity isn't certain,
#: so its names are judged as main judges them: by name, with nothing held or recorded.
_STABLE_IDS = frozenset({b"apfs", b"hfs"})


def _trusted(where: int | Path) -> bool:
    """Whether identity can be trusted for the open folder (a descriptor) or path `where`: its volume is APFS or HFS+.
    When the volume can't be read: no (main's way, by name). Off macOS (tests only; Arslan runs on macOS): yes."""
    if sys.platform != "darwin":
        return True
    found = _StatFs()
    libc = ctypes.CDLL(None, use_errno=True)
    if isinstance(where, int):
        ok = libc.fstatfs(where, ctypes.byref(found)) == 0
    else:
        ok = libc.statfs(os.fsencode(where), ctypes.byref(found)) == 0
    return ok and found.f_fstypename in _STABLE_IDS


def _repo_id(path: Path) -> tuple | None:
    """`_folder_id` where identity can be trusted (`_trusted`), else None: the name is then judged as main judges it."""
    i = _folder_id(path)
    return i if i is not None and _trusted(path) else None


def _folder_id(path: Path) -> tuple | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return _fid(st) if stat.S_ISDIR(st.st_mode) else None


def _file_now(path: Path) -> tuple[int, int, str] | None:
    """(device, inode, sha256) of the regular file at `path` (no link followed), or None."""
    found = _file_read(path)
    return found[0] if found else None


def _file_read(path: Path) -> tuple[tuple[int, int, str], bytes] | None:
    """`_file_now` and the bytes it hashed, read through the one descriptor it checked (#1187 audit P3: never read
    again by path, where a FIFO swapped in would hang the thread)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_CONFIG:
            return None
        with os.fdopen(os.dup(fd), "rb") as handle:
            data = handle.read(_MAX_CONFIG + 1)
        return (st.st_dev, st.st_ino, hashlib.sha256(data).hexdigest()), data
    finally:
        os.close(fd)


def incomplete(saved: Snapshot) -> dict[Path, str]:
    """Review delta 1 (G2): the repositories (their top, a real path) D's snapshot couldn't fully check, and why.
    The command must not start there. None without a git binary (nothing can run a hook through git then)."""
    if not saved.git:
        return {}
    return {_top_real(entry): ("git couldn't answer for it" if answer is None else "git couldn't list its settings")
            for entry, answer in saved.repos.items() if answer is None or saved.included.get(entry, {}) is None}


def _top_real(entry: Path) -> Path:
    return Path(os.path.realpath(_top(entry)))


def _git_binary() -> str:
    for path in _GITS:
        if os.access(path, os.X_OK):
            return path
    raise GuardError("git was not found")


def _env(scratch: Path) -> dict[str, str]:
    """The pinned environment of every git run here: nothing of the caller's (no GIT_*), no system, global or XDG
    config, a home and temp folder of its own (`scratch`), C locale, no prompt, no repository above its folder."""
    return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(scratch), "TMPDIR": str(scratch),
            "XDG_CONFIG_HOME": "", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "LANG": "C", "GIT_CEILING_DIRECTORIES": str(scratch.parent)}


def _git(args: list[str], scratch: Path) -> subprocess.CompletedProcess:
    """git with the pinned environment (`_env`). No network: `git config --file` reads and writes that file only."""
    try:
        return subprocess.run([_git_binary(), *args], cwd=scratch, env=_env(scratch), capture_output=True,
                              timeout=_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GuardError(f"git could not run: {exc}") from None


# ── D: git's own view, never running anything from the repository ───────────

Answer = tuple[Path, Path, Path]        # the git folder, the common folder and the hooks folder, real paths
#: rev-parse runs no hook, filter or fsmonitor; `--git-path hooks` is git's own hooks folder, core.hooksPath (an
#: included one too) followed, so `-c core.hooksPath=/dev/null` would replace the very answer asked for.
_ASK = ("-c", "core.fsmonitor=false", "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir",
        "--git-path", "hooks")
#: The effective config, includes followed, each value with its file: `config --list` reads files only.
_LIST = ("config", "--list", "--includes", "--null", "--show-origin")
#: How many repositories are asked at once, one sandbox-exec each (measured 2026-11-11: one about 17 ms, three
#: together about 21 ms).
_AT_ONCE = 8


def _top(entry: Path) -> Path:
    """Where git runs a repository's hooks from: its top, or a bare one's folder."""
    return entry.parent if entry.name.casefold() == ".git" else entry


def _each(entries: list[Path], args: tuple[str, ...]) -> dict[Path, bytes | None]:
    """git's output for `args` for each repository, its git folder given (nothing discovered), from its top (so a
    relative hooksPath resolves as when git runs a hook); None where git failed or gave none in VIEW_TIMEOUT_S. In
    sandbox-exec with a read-only profile (default deny, no network, writes to its scratch only) and `_env`."""
    from server.services.sandbox_profile import default_deny_profile
    outputs: dict[Path, bytes | None] = dict.fromkeys(entries)
    with tempfile.TemporaryDirectory(prefix="arslan-git-view-") as name:
        scratch = Path(name)
        for start in range(0, len(entries), _AT_ONCE):
            running, deadline = [], time.monotonic() + VIEW_TIMEOUT_S
            try:
                # v0.1.66: no other terminal (an include naming /dev/ttysN can't read one), in a session of its own.
                argv = [_SANDBOX_EXEC, "-p", default_deny_profile(writable=[scratch], terminals=False,
                                                                         own_server=[scratch]), _git_binary()]
                for entry in entries[start:start + _AT_ONCE]:
                    running.append((entry, subprocess.Popen(
                        [*argv, f"--git-dir={entry}", *args], cwd=_top(entry), env=_env(scratch),
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        start_new_session=True)))
            except (OSError, GuardError):
                pass                                      # those not started stay unanswered
            for entry, process in running:
                try:
                    out, _ = process.communicate(timeout=max(0.0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    continue
                if process.returncode == 0:
                    outputs[entry] = out
    return outputs


def view(entries: list[Path]) -> dict[Path, Answer | None]:
    """git's answer for each repository (`_each`), None where it gave none (the caller fails closed)."""
    answers: dict[Path, Answer | None] = {}
    for entry, out in _each(entries, _ASK).items():
        lines = out.decode("utf-8", errors="surrogateescape").split("\n") if out is not None else []
        answers[entry] = (tuple(Path(os.path.realpath(line)) for line in lines[:3])
                          if len(lines) == 4 and lines[3] == "" and all(lines[:3]) else None)
    return answers


#: HR-2b: the files the outgoing commits change, names only (no external diff, no textconv), NUL-separated.
_OUTGOING = ("-c", "core.fsmonitor=false", "diff", "--name-only", "--no-ext-diff", "--no-textconv", "-z")
#: HR-2b: each local branch's upstream, the current one marked `*` (`*` alone: no upstream configured).
_UPSTREAM = ("for-each-ref", "--format=%(HEAD)%(upstream)", "refs/heads/")
#: The branch HEAD names (fails when detached): a refspec on the line is listed only when it is that branch.
_CURRENT = ("symbolic-ref", "-q", "HEAD")
#: A plain remote name, as the diff base `refs/remotes/<name>/HEAD` reads it.
_REMOTE_NAME = re.compile(r"[A-Za-z0-9][\w.-]*")
#: Push options that send refs other than the current branch's commits, or none: `outgoing_ci` reads only the current
#: branch, so with one of these it says it couldn't list. A short cluster with `d` deletes.
_OTHER_REFS = re.compile(r"--(?:all|mirror|tags|follow-tags|prune|delete)|-[46fnquv]*d[46dfnquv]*")


def _push_here(command: str) -> tuple[str, ...] | None:
    """The words after `push`, quotes removed, when `command` is a single `git push` of the repository in the folder it
    runs in, as `shell_grammar.read` reads it: understood; one simple command and nothing else in the text (anything
    run before it in the same text, a commit, a checkout or a remote change, would make a reading taken now stale);
    no assignment before it (one may change where git finds the repository or its config); `git push` with nothing
    between `git` and `push` (no option that names a repository, a work tree or a setting). Being the only command, it
    runs in the work folder itself. Else None: the push card's readers say they couldn't list (HR-2b,
    docs/sessions.md §12: the card states the real consequence or says it can't). It only reads: whether the push asks
    is decided elsewhere."""
    from server.services import shell_grammar
    reading = shell_grammar.read(command)
    if len(reading.commands) != 1 or reading.effects != reading.commands:
        return None
    [words] = reading.commands
    if len(words) < 2 or words[0].lower() != "git" or words[1] != "push":
        return None
    return words[2:]


def _outgoing_refs(args: tuple[str, ...]) -> tuple[str | None, str | None] | None:
    """The remote and the refspec a push's words name (each None when not written), when `outgoing_ci` can read what
    it sends: only options `_PUSH_FLAGS` reads past and none of `_OTHER_REFS`, at most a remote and one refspec, the
    remote a plain name. Else None. The refspec is compared with the current branch by the caller, so a `:` or `+`
    form never matches it."""
    named = []
    for word in args:
        if word.startswith("-"):
            if not _PUSH_FLAGS.fullmatch(word) or _OTHER_REFS.fullmatch(word):
                return None
        else:
            named.append(word)
    if len(named) > 2 or (named and not _REMOTE_NAME.fullmatch(named[0])):
        return None
    return (named[0] if named else None), (named[1] if len(named) == 2 else None)


#: Where git takes the work tree to be, asked with the repository given (`_each`): the folder itself, unless the
#: config names another (core.worktree); it fails for a bare repository.
_TOP = ("rev-parse", "--show-toplevel")
#: push.default values under which a `git push` with no refspec sends the current branch only (unset too).
_ONE_BRANCH = frozenset({"simple", "current", "upstream"})


def _pairs(listed: bytes | None) -> list[tuple[str, str]] | None:
    """The (key, value) pairs of a `_LIST` answer, in git's order; None when git gave none or the form is not read."""
    items = listed.split(b"\0") if listed is not None else []
    if items[-1:] != [b""] or len(items) % 2 != 1:
        return None
    return [item.decode("utf-8", errors="surrogateescape").partition("\n")[::2] for item in items[1:-1:2]]


def _own_repository(folder: Path) -> tuple[Path, bytes] | None:
    """The git folder of the repository whose top is `folder` itself, and its config as git lists it (`_LIST`), asked
    as `_each` asks; None when the push card's readers can't read its push from here: `folder` has no `.git` of its
    own (a folder below a repository's top, or below a repository it isn't part of: a parent's is never read), git's
    work tree is not `folder` (links resolved on both sides; a bare repository has none), git gave no answer, or
    push.default may send other branches than the current one (`_ONE_BRANCH`: `matching`, `nothing` and any other
    value read as not known)."""
    here = Path(os.path.realpath(folder))
    entry = here / ".git"
    if not os.path.lexists(entry):
        return None
    top = _each([entry], _TOP)[entry]
    if top is None or Path(os.path.realpath(top.decode("utf-8", errors="surrogateescape").rstrip("\n"))) != here:
        return None
    listed = _each([entry], _LIST)[entry]
    pairs = _pairs(listed)
    if pairs is None:
        return None
    default = [v for k, v in pairs if k == "push.default"]
    if default and default[-1] not in _ONE_BRANCH:
        return None
    return entry, listed


def outgoing_ci(folder: Path, command: str) -> list[str] | None:
    """HR-2b: the CI files (`run_later.is_ci_file`) the commits `command` (a `git push` run from `folder`) sends
    change, asked as `view` asks (`_each`: pinned environment, read-only seatbelt, time limit): `<upstream>..HEAD`
    when the current branch has an upstream configured (on the remote named, when one is), else
    `<remote>/HEAD..HEAD` for the remote it names (origin when none). Only the current branch is read: a refspec
    on the line must be `HEAD` or that branch. None: couldn't list (`folder` not a repository's top (`_own_repository`), a push this
    can't read as one of the current branch from this folder's repository (`_push_here`, `_outgoing_refs`), or git
    failed or timed out on any read); the caller says so and the card still shows."""
    from server.services import run_later
    args = _push_here(command)
    refs = _outgoing_refs(args) if args is not None else None
    repository = _own_repository(folder) if refs is not None else None
    if repository is None:
        return None
    entry = repository[0]
    remote, spec = refs
    if spec is not None and spec != "HEAD":
        current = _each([entry], _CURRENT)[entry]
        if current is None or current.decode("utf-8", errors="surrogateescape") != f"refs/heads/{spec}\n":
            return None
    marks = _each([entry], _UPSTREAM)[entry]
    if marks is None:
        return None
    lines = marks.decode("utf-8", errors="surrogateescape").split("\n")
    upstream = next((line[1:] for line in lines if line.startswith("*")), "")
    if upstream:
        if remote is not None and not upstream.startswith(f"refs/remotes/{remote}/"):
            return None             # its upstream is on another remote than the one named
        base = "@{upstream}"        # configured: a failed read is "couldn't list", never the remote HEAD instead
    else:
        base = f"refs/remotes/{remote or 'origin'}/HEAD"
    out = _each([entry], (*_OUTGOING, f"{base}..HEAD", "--"))[entry]
    if out is None:
        return None
    names = out.decode("utf-8", errors="surrogateescape").split("\0")
    return sorted({name for name in names if name and run_later.is_ci_file(name)})


#: HR-3: the remote git pushes each local branch to (pushRemote, remote.pushDefault, else its upstream's), the current
#: one marked `*` (`*` alone: none set). The push options read past (none takes a separate value or names the
#: repository; any other: not known), and a `scheme://` url's userinfo (`user:pass@`, or a token alone).
_PUSH_TO = ("for-each-ref", "--format=%(HEAD)%(push:remotename)", "refs/heads/")
_PUSH_FLAGS = re.compile(r"-[46dfnquv]+|--(?:no-[\w-]+|set-upstream|force(?:-with-lease(?:=\S*)?|-if-includes)?|tags"
                         r"|follow-tags|dry-run|quiet|verbose|all|delete|atomic|porcelain|progress|prune|mirror|thin)")
_CREDENTIALS = re.compile(r"(?<=://)[^/?#]*@")


def without_credentials(url: str) -> str:
    """`url` with a `scheme://` url's userinfo removed (`_CREDENTIALS`: `user:pass@`, a token alone, a plain ssh user
    as in `ssh://git@`); anything else as written, an scp-like `user@host:path` too (an ssh login: that form has no
    password). What the cards show: the push card's destination lines (`push_destination` strips the urls it reads,
    git's config's, or one typed that no remote is named after), and everything a card names from a command line,
    through card_purpose.shown, the one point on the way to a card (every reading's params and touches, a run-later
    fact, command_confirm's touches rows)."""
    return _CREDENTIALS.sub("", url)


def push_destination(folder: Path, command: str) -> list[str] | None:
    """HR-3: where the one `git push` in `command`, run in `folder` itself, sends its commits, as git picks it: the
    remote named on the line, else the one it pushes the current branch to (`_PUSH_TO`), else the only remote, else
    origin; that remote's pushurl values, else its url values, from the repository's config as git lists it (`_LIST`,
    includes followed; asked as `outgoing_ci` asks, `_each`); a url or path no remote is named after, as written. No
    `user:pass@`. None: not known (not one plain `git push` run in `folder`, the top of its own repository
    (`_own_repository`), git failed or timed out, no url); the card
    says so and still shows. Not applied: url rewriting (insteadOf) and the user's global config, which `_env` drops."""
    args = _push_here(command)
    repository = _own_repository(folder) if args is not None else None
    if repository is None:
        return None
    entry, listing = repository
    word = name = next((w for w in args if not _PUSH_FLAGS.fullmatch(w)), None)
    if word is None:
        marks = _each([entry], _PUSH_TO)[entry]
        lines = marks.decode("utf-8", errors="surrogateescape").split("\n") if marks is not None else []
        name = next((line[1:] for line in lines if line.startswith("*")), None)
    pairs = _pairs(listing) if name is not None and (word is None or word[:1] not in ("", "-")) else None
    if pairs is None:
        return None                                   # git gave no answer, or an option not read past
    pairs = [(k, v) for k, v in pairs if not k.startswith("remote./")]      # git ignores a remote named from "/"
    remotes = {key[7:].rpartition(".")[0] for key, _ in pairs if key.startswith("remote.")} - {""}
    name = name or (min(remotes) if len(remotes) == 1 else "origin")
    urls = [v for k, v in pairs if k == f"remote.{name}.pushurl"] or [v for k, v in pairs if k == f"remote.{name}.url"]
    if not urls and ("/" in name or name in (".", "..")):
        urls = [name]                                 # not a remote's name: git takes it as a url or a path
    return [without_credentials(url) for url in urls if url] or None


#: Off the allowlist, by key: the (file, value) pairs reached through an included file (not a config git reads
#: directly, which the allowlist covers). None: git couldn't list it.
Included = dict[Key, frozenset[tuple[Path, str]]] | None


def _parse_included(out: bytes | None, direct: set[Path]) -> Included:
    items = out.split(b"\0") if out is not None else []
    if items[-1:] != [b""] or len(items) % 2 != 1:
        return None
    found: dict[Key, set[tuple[Path, str]]] = {}
    try:
        for origin, item in zip(items[:-1:2], items[1:-1:2]):
            where = origin.decode("utf-8", errors="surrogateescape")
            name, _, value = item.decode("utf-8", errors="surrogateescape").partition("\n")
            key = split_key(name)
            if not where.startswith("file:"):
                return None                               # git reads no other origin here: unknown, unchecked
            # #1161 round 2 (R20): kept as git spelt it, so the quarantine judges the path git reaches it by
            path = Path(os.path.abspath(where[len("file:"):]))
            if Path(os.path.realpath(path)) not in direct and not allowed(key):
                found.setdefault(key, set()).add((path, value))
    except GuardError:
        return None
    return {key: frozenset(pairs) for key, pairs in found.items()}


def _fallback(entry: Path) -> Answer | None:
    """Where git gave no answer: the entry itself when it is a folder (a link followed), so its hooks and config are
    still compared. The repository is named as unchecked either way."""
    real = Path(os.path.realpath(entry))
    return (real, real, real / "hooks") if os.path.isdir(real) else None


def _configs(answer: Answer) -> list[Path]:
    """The config files git reads for a repository: the common config, the worktree configs, a linked worktree's."""
    git_dir, common, _ = answer
    paths = [common / "config", common / "config.worktree", git_dir / "config.worktree"]
    try:
        with os.scandir(common / "worktrees") as found:
            paths += [Path(e.path) / "config.worktree" for e in found if e.is_dir(follow_symlinks=False)]
    except OSError:
        pass
    return [p for p in dict.fromkeys(paths) if os.path.lexists(p)]


Hook = tuple[str, str, bool]            # kind, a file's hash or a link's target, executable


def _hooks(folder: Path) -> dict[str, Hook]:
    """A hooks folder's entries, by name. A missing folder has none; too many, or one unreadable, raises GuardError."""
    out: dict[str, Hook] = {}
    try:
        with os.scandir(folder) as found:
            for entry in found:
                if len(out) >= _MAX_HOOKS:
                    raise GuardError("a hooks folder has too many entries")
                mode = entry.stat(follow_symlinks=False).st_mode
                if stat.S_ISLNK(mode):
                    out[entry.name] = ("link", os.readlink(entry.path), False)
                elif stat.S_ISREG(mode):
                    fd = os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with os.fdopen(fd, "rb") as handle:
                        digest = hashlib.file_digest(handle, "sha256").hexdigest()
                    out[entry.name] = ("file", digest, bool(mode & 0o111))
                else:
                    out[entry.name] = ("folder" if stat.S_ISDIR(mode) else "other", "", False)
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except OSError as exc:
        raise GuardError(f"a hooks folder could not be read: {exc.strerror or exc}") from None
    return out


@dataclass
class _Survey:
    answers: dict[Path, Answer | None]
    hooks: dict[Path, dict[str, Hook]]
    configs: list[Path]
    included: dict[Path, Included]
    origins: set[Path] = field(default_factory=set)     # #1174: every file git read a setting from, as spelt
    #: #1161: each hooks folder's identity when it was surveyed: the folder held to act on must be that folder.
    hook_ids: dict[Path, tuple[int, int]] = field(default_factory=dict)


def _origins(out: bytes | None, direct: set[Path]) -> set[Path]:
    items = out.split(b"\0") if out is not None else []
    return {Path(os.path.abspath(origin.decode("utf-8", errors="surrogateescape")[len("file:"):]))
            for origin in items[:-1:2] if origin.startswith(b"file:")
            and Path(os.path.realpath(origin.decode("utf-8", errors="surrogateescape")[len("file:"):])) not in direct}


def _survey(repos: list[Path]) -> _Survey:
    """git's answers, each hooks folder's entries, the config paths and the included keys of `repos`. With none,
    git never starts."""
    answers = view(repos) if repos else {}
    used = [a for a in (answer or _fallback(entry) for entry, answer in answers.items()) if a]
    asked = [entry for entry, answer in answers.items() if answer is not None]
    listed = _each(asked, _LIST) if asked else {}
    direct = {entry: {Path(os.path.realpath(p)) for p in _configs(answers[entry])} for entry in asked}
    included = {entry: _parse_included(listed.get(entry), direct[entry]) for entry in asked}
    origins = {path for entry in asked for path in _origins(listed.get(entry), direct[entry])}
    hooks = {answer[2]: _hooks(answer[2]) for answer in used}
    return _Survey(answers, hooks, sorted({path for answer in used for path in _configs(answer)}), included, origins,
                   {where: i for where in hooks if (i := _folder_id(where)) is not None})


def _merged(walked: list[Path], seen: list[Path], keep=lambda path: True) -> list[Path]:
    """The walk's configs and the ones git reads (real paths), each file once, by its walk spelling."""
    reals = {Path(os.path.realpath(path)) for path in walked}
    return sorted(set(walked) | {path for path in seen if path not in reals and keep(path)})


Values = dict[Key, list[str]]


def parse(path: Path, scratch: Path) -> tuple[Values, dict[Key, str]]:
    """One config file as git reads it, includes not followed: each key's values in order (an implicit `true` reads
    as "true"), and the name git printed for it. A failed read raises GuardError."""
    ran = _git(["config", "--file", str(path), "--list", "--null", "--no-includes"], scratch)
    if ran.returncode != 0:
        raise GuardError("git could not read a config")
    values: Values = {}
    names: dict[Key, str] = {}
    for item in ran.stdout.split(b"\0")[:-1]:
        name, newline, value = item.decode("utf-8", errors="surrogateescape").partition("\n")
        key = split_key(name)
        values.setdefault(key, []).append(value if newline else "true")
        names.setdefault(key, name)
    return values, names


def _set(path: Path, scratch: Path, *args: str) -> None:
    ran = _git(["config", "--file", str(path), *args], scratch)
    # --unset-all exits 5 when the key is absent: nothing to remove.
    if ran.returncode != 0 and not (args[0] == "--unset-all" and ran.returncode == 5):
        raise GuardError("git could not update a config")


@dataclass
class Outcome:
    reverted: list[str] = field(default_factory=list)    # key names put back, as git prints them
    restored: list[str] = field(default_factory=list)    # configs restored whole (a check failed), relative paths
    unchecked: bool = False                               # the walk after the command failed
    held: list[str] = field(default_factory=list)         # configs that couldn't be written back, relative paths
    replaced: list[str] = field(default_factory=list)     # review delta 3: configs removed, written back
    # D: hook names quarantined; repositories whose metadata resolves elsewhere; `.git` entries renamed aside; hooks
    # folders outside the work folder with a new hook; repositories git couldn't answer for; "keys in file" of
    # included files quarantined, and of those outside; whether the check couldn't finish.
    quarantined: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    aside: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)
    includes_moved: list[str] = field(default_factory=list)
    includes_outside: list[str] = field(default_factory=list)
    #: #1161: hooks and included files that couldn't go to the quarantine folder (another disk), made unable to run
    #: where they are, by their new path: renamed to a name git never reads with their executable bits taken off; the
    #: same on a disk that keeps no permission bits (exFAT), where the name is what stops git; and links, renamed.
    neutralised: list[str] = field(default_factory=list)
    neutralised_no_bits: list[str] = field(default_factory=list)
    neutralised_links: list[str] = field(default_factory=list)
    #: #1187 round 2: new hooks that could be neither moved nor renamed (a full disk, a name taken), made not
    #: executable where they are, through a descriptor that is the file checked; git doesn't run them.
    bits_off: list[str] = field(default_factory=list)
    #: #1187 round 3: such hooks that were a link or a second name of another file: that name removed (`_name_off`).
    names_off: list[str] = field(default_factory=list)
    #: #1187 (the name-trade row): configs under a recorded name that is now another folder, whose program-naming
    #: settings were taken out (`_found_instead`).
    found_instead: list[str] = field(default_factory=list)
    #: #1187 round 6: recorded names now holding another of the repositories checked before the command (a trade, a
    #: rename onto it): each kept its own settings, found by identity wherever it is.
    traded: list[str] = field(default_factory=list)
    #: #1187 round 8: recorded names whose repository is nowhere in the working folder now (moved out, removed).
    left_folder: list[str] = field(default_factory=list)
    #: #1206: pointers put back or set aside, and folders moved back to their names (`git_pointers.judge`)
    pointers_undone: list[str] = field(default_factory=list)
    moved_back: list[str] = field(default_factory=list)
    #: #1187 (P3): config names that held a folder: that folder renamed aside where it is, and the config written.
    configs_aside: list[str] = field(default_factory=list)
    #: #1161: what is in the quarantine folder under a name where the item checked was expected but isn't.
    unconfirmed: list[str] = field(default_factory=list)
    #: #1161: a repository's own `hooks` that was a link, renamed aside where it is (new path); nothing it pointed at
    #: was moved.
    hooks_aside: list[str] = field(default_factory=list)
    #: #1161: new hooks (and included files) that could be neither moved nor renamed where they are: left as they are,
    #: named, and git there waits for a full check.
    left: list[str] = field(default_factory=list)
    #: #1174: hooks folders and included files in a folder the sandbox closes: never touched, named; git there waits.
    closed: list[str] = field(default_factory=list)
    #: #1161: hooks folders git only now reaches through a changed `core.hooksPath`: never emptied (their files need
    #: not be the run's), named; the setting is put back, and git there waits.
    pointed: list[str] = field(default_factory=list)
    #: #1161: hooks folders inside the working folder that git reaches only through a link: named; git there waits.
    linked: list[str] = field(default_factory=list)
    #: #1174: "keys in file" of included files that were already there and unchanged, now included: never moved,
    #: named; the next git command there asks first. And of included files renamed where they are (another disk).
    includes_left: list[str] = field(default_factory=list)
    includes_neutralised: list[str] = field(default_factory=list)
    #: #1187 (v5 rule 3, point 3): files with a git hook's name moved because a pointer to their folder couldn't be
    #: undone; they may be the user's, so each is named with where it went.
    by_name: list[str] = field(default_factory=list)
    quarantine_at: str = ""          # #1187 (E1): this check's quarantine folder, named in the message
    unfinished: bool = False
    #: Repositories (their top, a real path) whose next git command asks first, with what the card names.
    marks: dict[Path, str] = field(default_factory=dict)
    #: Review delta 1 (G2): repositories (top, real path; the work folder when the walk failed) this check couldn't
    #: finish, and why: the next command that touches one is refused until a full check succeeds (`UNRESOLVED`).
    unresolved: dict[Path, str] = field(default_factory=dict)

    def message(self) -> str:
        """What the model reads and the step shows: key names, hook names and paths only, never a value or content.
        "" when nothing was done."""
        parts = []
        # #1187 round 2: a folder whose hook-named files were moved (`by_name`) is said there, once, not also as left
        pointed = [f for f in self.pointed if not any(n.startswith(f.rstrip("/") + "/") for n in self.by_name)]
        if self.reverted:
            shown = [_clean(n) for n in self.reverted[:_NAMES_SHOWN]]
            more = len(self.reverted) - len(shown)
            parts.append("Arslan put back git settings the git_config permission doesn't cover (they can name programs "
                         "that run later): " + ", ".join(shown) + (f" and {more} more" if more > 0 else "")
                         + ". Upstreams, remotes and user.name/email it changed were kept.")
        if self.restored:
            parts.append(f"Arslan couldn't check the git settings changed in {len(self.restored)} config file(s), so "
                         "it restored them as they were (a new repository's config was removed), keeping none of it.")
        if self.unchecked:
            parts.append("Arslan couldn't look through the working folder after this command, so it restored the git "
                         "settings it had saved; a repository this command created may not have been checked.")
        if self.replaced:
            parts.append(f"A git config file was removed ({', '.join(map(_clean, self.replaced[:_NAMES_SHOWN]))}); "
                         "Arslan wrote it back as it was at its last check.")
        if self.held:
            parts.append(HELD_NOTE)
        for names, text in (
                (self.quarantined, "Arslan moved git hooks this command added or changed into its quarantine folder, "
                                   "where nothing runs them"),
                (self.by_name, "A setting this command made still points git at these files' folder (it couldn't be "
                               "put back), so Arslan moved every file there with a git hook's name into its quarantine "
                               "folder, whatever its age; if one is yours, move it back once the setting is gone"),
                (self.aside, "Arslan renamed aside new .git files or links that pointed outside the working folder"),
                (self.includes_moved, "Arslan moved config files git includes, changed by this command, into its "
                                      "quarantine folder, so git no longer reads them"),
                (self.neutralised, "These are on another disk than Arslan's quarantine folder, so Arslan renamed them "
                                   "where they are to a name git never reads and took away their executable bits"),
                (self.neutralised_no_bits, "These are on another disk than Arslan's quarantine folder, one that keeps "
                                           "no permission bits, so Arslan renamed them where they are to a name git "
                                           "never reads (they are still marked executable)"),
                (self.bits_off, "Arslan could neither move these new git hooks into its quarantine folder nor rename "
                                "them where they are (a full disk, or a name already there), so it took away their "
                                "executable bits where they are, and git doesn't run them"),
                (self.configs_aside, "A git config's name held a folder, so Arslan renamed that folder aside where it is "
                                     "(nothing in it was changed) and wrote the config"),
                (self.moved_back, "Arslan moved these repository folders back to their names, from where this command "
                                  "had put them (a folder that is deleted when the run ends, or behind a pointer)"),
                (self.pointers_undone, "Arslan put back, removed or set aside git pointers this command added or "
                                       f"changed ({', '.join(sorted({e.split(': ', 1)[0] for e in self.pointers_undone}))}),"
                                       " so git reaches no other repository and no folder that is deleted when the run "
                                       "ends through them"),
                (self.left_folder, "The repositories under these names before this command aren't in the working "
                                   "folder any more, so Arslan wrote their settings nowhere"),
                (self.traded, "Under these names is now another of the repositories Arslan checked before this command "
                              "(they were renamed or traded names); each kept its own settings, wherever it is now"),
                (self.found_instead, "Under these names is now another folder than the repository Arslan checked "
                                     "before this command, so Arslan wrote none of that repository's settings into it "
                                     "and took out its settings that name a program, as for a new repository"),
                (self.names_off, "Arslan could neither move these new git hooks into its quarantine folder nor rename "
                                 "them where they are, and each was a link or a second name of another file, so it "
                                 "removed that name (a link's target is noted in its quarantine folder; the other name "
                                 "keeps the file), and git doesn't run them"),
                (self.neutralised_links, "These links are on another disk than Arslan's quarantine folder, so Arslan "
                                         "renamed them where they are to a name git never reads"),
                (self.includes_neutralised, "Config files git includes, changed by this command, are on another disk "
                                            "than Arslan's quarantine folder, so Arslan renamed them where they are "
                                            "and git no longer reads them"),
                (self.unconfirmed, "Arslan moved a git hook or included file into its quarantine folder, but what is "
                                   "there now isn't what it checked"),
                (self.hooks_aside, "Arslan renamed aside hooks folders that were links, so git runs no hook from them "
                                   "(nothing they point to was moved)"),
                (self.left, "Arslan could neither move these new git hooks or included files nor rename them where "
                            "they are, so it left them as they are"),
                (self.closed, "These got a new git hook or setting but are in a folder closed to commands, so Arslan "
                              "left them as they are"),
                (pointed, "These folders only became hooks folders during this command (core.hooksPath), so "
                               "Arslan left their files as they are"),
                (self.linked, "These hooks folders got a new hook but git reaches them only through a link, so Arslan "
                              "left them as they are"),
                (self.includes_left, "During this command git started reading settings from files that were already "
                                     "there, unchanged; Arslan left them as they are, and the next git command there "
                                     "asks the user first"),
                (self.moved, "Where git finds these repositories' metadata or hooks changed during this command"),
                (self.outside, "These hooks folders outside the working folder got a new hook during this command"),
                (self.unanswered, "Arslan couldn't ask git about these repositories, so they weren't checked")):
            if names:
                wide = any(names is wide for wide in (self.includes_moved, self.neutralised, self.neutralised_no_bits,
                                                      self.bits_off, self.names_off, self.found_instead,
                                                      self.configs_aside,
                                                      self.neutralised_links, self.includes_neutralised,
                                                      self.unconfirmed, self.hooks_aside, self.left, self.closed,
                                                      pointed, self.linked, self.includes_left))
                parts.append(f"{text}: {_shown(names, _PATH_MAX if wide else _NAME_MAX)}.")
        if self.quarantine_at:
            parts.append(f"What Arslan moved is in {self.quarantine_at}, each under its name with a number in front "
                         "(0-pre-commit); to put one back, move it from there and drop the number.")
        if self.includes_outside:
            parts.append("During this command git settings changed through an included file outside the working "
                         f"folder: {_shown(self.includes_outside, _PATH_MAX)}. The next git command there asks the "
                         "user first.")
        if self.unfinished:
            parts.append("Arslan couldn't finish checking the git hooks and settings in the working folder after "
                         "this command.")
        if self.unresolved:
            parts.append(f"Until a full check of {_unresolved_names(self.unresolved)} succeeds, Arslan refuses the "
                         "next command that touches it. It checks again before each such command and runs it once a "
                         "check is complete, with no restart; if it stays refused, the user can look at the hooks or "
                         "settings named here, remove what they didn't add, and try again.")
        if self.unfinished or self.unresolved or any(getattr(self, name) for name in _REPORTED):
            parts.append("Tell the user, and don't run git there until they have checked.")
        return " ".join(parts)


#: Every list on `Outcome` (`resolve` carries them all), and the ones the model is told to report.
_LISTS = tuple(f.name for f in fields(Outcome) if f.default_factory is list)
_REPORTED = tuple(name for name in _LISTS if name not in ("reverted", "restored", "held", "replaced"))


def _shown(names: list[str], cut: int = _NAME_MAX) -> str:
    """Names for the message: printable characters only, each cut short, at most _NAMES_SHOWN of them."""
    shown = []
    for name in names[:_NAMES_SHOWN]:
        text = "".join(ch if ch.isprintable() else "?" for ch in name)
        shown.append(text if len(text) <= cut else text[:cut - 1] + "…")
    more = len(names) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


#: Review delta 2: conversations whose put-back couldn't be written; `command_gate._git_config` ends their grant.
ENDED: set[str] = set()
HELD_NOTE = ("Arslan couldn't put this repository's git settings back after this command, so it ended this "
             "conversation's git_config permission. Tell the user to check .git/config before running git outside Arslan.")


def _clean(name: str) -> str:
    """A key name for the message: printable characters only, cut short (a subsection is anyone's text)."""
    text = "".join(ch if ch.isprintable() else "?" for ch in name)
    return text if len(text) <= _NAME_MAX else text[:_NAME_MAX - 1] + "…"


def _write(saved: Snapshot, path: Path, data: bytes | None, mode: int | None = None) -> None:
    """#1187 (v5, rules 1 and 2): `_replace` through `path`'s folder held since the snapshot, else opened now with no
    link in any component (a link anywhere: ELOOP, nothing written); never by path. When refused, once more with the
    flags and ACL of the folder and the config cleared through their descriptors (review delta 2; v5 point 5)."""
    folder, own = _folder_of(saved, path)
    try:
        aside = lambda name: saved.configs_aside.append(str(path.parent / name))  # noqa: E731
        try:
            _replace(path, data, mode, folder, aside)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES):      # only what a flag or an ACL can cause (audit P3)
                raise
            _unlock(folder)
            with contextlib.suppress(FileNotFoundError, NotADirectoryError):
                fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
                try:
                    _unlock(fd)
                finally:
                    os.close(fd)
            _replace(path, data, mode, folder, aside)
    finally:
        if own:
            os.close(folder)


def _unlock(fd: int) -> None:
    """No file flags (`uchg` and the rest) and no extended ACL on the open file or folder, cleared through its
    descriptor (v5 point 5: never by path). Best effort: the write after it says whether it was enough."""
    if sys.platform != "darwin":                  # BSD flags and ACLs: macOS only (Linux CI has none to clear)
        return
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    if os.fstat(fd).st_flags:
        libc.fchflags(fd, 0)
    libc.acl_get_fd_np.restype = libc.acl_init.restype = ctypes.c_void_p
    if acl := libc.acl_get_fd_np(fd, 0x100):                        # ACL_TYPE_EXTENDED
        libc.acl_free(ctypes.c_void_p(acl))
        empty = libc.acl_init(0)
        libc.acl_set_fd_np(fd, ctypes.c_void_p(empty), 0x100)
        libc.acl_free(ctypes.c_void_p(empty))


def _replace(path: Path, data: bytes | None, mode: int | None, folder: int, on_aside=None) -> None:
    """Atomically in the open `folder`: a new file (made exclusively, no link followed) in `mode` (else 0644), renamed
    over `path`'s name (a link there is replaced, not followed). None removes it. #1187 (v5): on a full disk it fails
    like any other refusal (the repository waits, as on main): never written in place, which a kill between the
    truncate and the write would leave empty."""
    if data is None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path.name, dir_fd=folder)
        return
    with contextlib.suppress(OSError):
        if stat.S_ISDIR(os.lstat(path.name, dir_fd=folder).st_mode):
            aside = _rename_in(folder, path.name, _neutral_name(path.name))   # #1187 (P3): a folder at the name
            if on_aside is not None:
                on_aside(aside)
    temp = f".arslan-config-{secrets.token_hex(8)}"
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder)
        try:
            _write_all(fd, data)
            os.fsync(fd)
            os.fchmod(fd, 0o644 if mode is None else mode)
        finally:
            os.close(fd)
        os.rename(temp, path.name, src_dir_fd=folder, dst_dir_fd=folder)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(temp, dir_fd=folder)
        raise


def _write_all(fd: int, data: bytes) -> None:
    done = 0
    while done < len(data):
        done += os.write(fd, data[done:])


def _revised(path: Path, before: bytes | None, after: bytes, scratch: Path) -> tuple[bytes | None, list[str]]:
    """What to write at `path` and the keys reverted, or (None, []) when every change is on the allowlist (git's file
    stays). Raises GuardError when any step fails."""
    work = scratch / "work"
    work.write_bytes(after)
    new, new_names = parse(work, scratch)
    if before is None:
        old, old_names = {}, {}
    else:
        work.write_bytes(before)
        old, old_names = parse(work, scratch)
    changed = {key for key in (*old, *new) if old.get(key) != new.get(key)}
    reverted = sorted(key for key in changed if not allowed(key))
    if not reverted:
        return None, []
    if before is None:
        # A new repository: git's own file, every key off the allowlist removed.
        work.write_bytes(after)
        for key in (key for key in new if not allowed(key)):
            _set(work, scratch, "--unset-all", new_names[key])
        expected = {key: values for key, values in new.items() if allowed(key)}
    else:
        # The pre-run bytes, with only the allowlisted changes replayed onto them.
        work.write_bytes(before)
        for key in sorted(key for key in changed if allowed(key)):
            _set(work, scratch, "--unset-all", new_names.get(key) or old_names[key])
            for value in new.get(key, []):
                _set(work, scratch, "--add", "--", new_names[key], value)
        expected = {key: values for key, values in old.items() if not (key in changed and allowed(key))}
        expected.update({key: new[key] for key in changed if allowed(key) and key in new})
    result, _ = parse(work, scratch)
    if result != expected:
        raise GuardError("the revised config does not read as expected")
    names = {**old_names, **new_names}
    return work.read_bytes(), [names[key] for key in reverted]


def restore(saved: Snapshot, outcome: Outcome | None = None) -> Outcome:
    """After the command (see the module's text). A put-back that can't be written is `held`, not raised; what each
    config is left as becomes its baseline (`_BASELINES`). #1187 (v5 property 5): what the snapshot holds is released
    on every exit."""
    try:
        return _restore(saved, outcome)
    finally:
        release(saved)


def _restore(saved: Snapshot, outcome: Outcome | None) -> Outcome:
    outcome, unchecked, seen = Outcome() if outcome is None else outcome, False, None
    real = Path(os.path.realpath(saved.folder))
    try:
        now, repos = _walk(saved.folder, saved.closed)
        if saved.viewed:      # D: a new config git reads outside the work folder is left alone (its `.git` set aside)
            seen = _survey(repos)
            now = _merged(now, seen.configs, lambda path: path in saved.files or _inside(path, real))
    except GuardError:
        outcome.unchecked = unchecked = True
        if saved.viewed:
            outcome.unresolved[real] = "the working folder couldn't be looked through after a command"
        now = []
    paths = sorted(set(now) | set(saved.files))
    saved.candidates.update(path.parent for path in paths)
    with tempfile.TemporaryDirectory(prefix="arslan-git-config-") as scratch_name:
        scratch = Path(scratch_name) / "home"
        scratch.mkdir()
        for path in paths:
            try:
                _restore_one(saved, outcome, path, scratch, unchecked)
            except (OSError, GuardError) as exc:     # #1187 (P3): one entry's error never stops the others
                outcome.held.append(_relative(path, saved.folder))
                outcome.unresolved.setdefault(_owner(saved, path), "a setting couldn't be put back "
                                              f"({getattr(exc, 'strerror', None) or exc})")
                saved.stuck.add(_owner(saved, path))
        if saved.configs_aside:
            outcome.configs_aside.extend(saved.configs_aside)
    if saved.pointers is not None and not unchecked:     # #1206: before the hooks are judged (what it makes live)
        from server.services import git_pointers
        if saved.pointer_holds is None:                  # the first full check: the only one that acts
            judged = git_pointers.judge(saved.pointers, saved.folder, _neutral_name, lambda entry: _top_real(entry))
            outcome.pointers_undone.extend(judged.undone)
            outcome.moved_back.extend(judged.moved_back)
            if judged.changed:
                saved.wrote.append(saved.folder)
            object.__setattr__(saved, "pointer_holds", {top: (why, judged.holds.get(top, []))
                                                        for top, why in judged.stops.items()})
        for top, (why, holds) in saved.pointer_holds.items():   # a later check: whatever ends a stop is accepted
            if git_pointers.still(holds):
                outcome.unresolved.setdefault(top, why)
                saved.stuck.add(top)
    if seen is not None:
        first = seen
        if outcome.reverted or outcome.restored or outcome.replaced or outcome.found_instead or saved.wrote or \
                saved.located:                         # #1206 (S5): a nested repository found by identity is judged
            try:                                      # judged on what git reads after the put-back
                walked = _walk(saved.folder, saved.closed)[1]   # round 8: and the user's repositories found by identity
                seen = _survey(walked + sorted(p for p in saved.located if p not in walked))   # where the walk can't go
            except GuardError:
                _every(outcome, seen, real, "git couldn't be asked again after a setting was put back")
        try:
            box = _check_hooks(saved, seen, outcome, real)
            _check_includes(saved, seen, outcome, box, real)
            _staged_includes(saved, seen, outcome, box, real)
            _pointed_fallback(saved, seen, outcome, box, real)
            if seen is not first:
                _put_back_hooks_path(saved, first, seen, outcome)
        except (OSError, GuardError):
            outcome.unfinished = True
            _every(outcome, seen, real, "the check after a command couldn't finish")
    return outcome


def _recorded_as(saved: Snapshot, path: Path) -> Path | None:
    """#1187 round 6: the recorded config `path` is by identity, when its folder, under a name not recorded, is one of
    the repositories checked before the command (renamed, moved deeper, moved away and back): its own settings are
    judged against its own snapshot, never as a new repository's."""
    try:
        now = _folder_id(_real_spelling(path.parent, saved.folder))
    except OSError:
        return None
    if now is None or now not in saved.repo_ids:
        return None
    return next((p for p in saved.files if p.name == path.name and saved.snap_ids.get(p.parent) == now), None)


def _restore_one(saved: Snapshot, outcome: Outcome, path: Path, scratch: Path, unchecked: bool) -> None:
    """One config of the restore (see `_restore`)."""
    before, mode = saved.files.get(path), saved.modes.get(path)
    if path not in saved.files and (moved := _recorded_as(saved, path)) is not None:
        before, mode = saved.files[moved], saved.modes.get(moved)   # round 6: one of the user's, renamed or moved
    if path in saved.files:             # round 3 fix push: a recorded name now leads to another folder
        _found_instead(saved, outcome, path, scratch)
    if not saved.grant and before is None and _linked(path):
        return                                    # without the grant a hard link is accepted, as before it

    try:            # not one regular file now (a hard link, a link): restored whole below, as a new file
        after, unreadable = (found[1] if (found := _read_in(saved, path)) else None), False
    except GuardError:
        after, unreadable = None, True
    if after is None and before is not None and not unreadable and \
            (_folder_left(path, saved.folder) or _recorded_left(saved, path)):
        if _put(outcome, saved, path, before, mode):       # review delta 3: removed alone (`ln -f` onto it)
            outcome.replaced.append(_relative(path, saved.folder))
        return
    if not unreadable and (after is None or after == before):     # removed with its repository, or untouched
        if saved.grant:
            _BASELINES.pop(path, None) if after is None else _keep_baseline(path, (after, mode))
        return
    if unchecked:
        _put(outcome, saved, path, before, mode)
        return
    try:
        if after is None:
            raise GuardError("a config is unreadable after the command")
        data, reverted = _revised(path, before, after, scratch)
    except GuardError:
        if _put(outcome, saved, path, before, mode):     # fail closed: the pre-run bytes whole
            outcome.restored.append(_relative(path, saved.folder))
        return
    if _put(outcome, saved, path, after if data is None else data, mode):  # all allowed: git's bytes
        outcome.reverted.extend(reverted)


def _put_back_hooks_path(saved: Snapshot, first: _Survey, seen: _Survey, outcome: Outcome) -> None:
    """#1161 (the audit, with #1171): a repository the command pointed at another hooks folder holding hooks, which
    the put-back of its settings turned back. #1187 (v5): a repository whose settings went back through the folder held
    since the snapshot, which its path still was afterwards, is closed (`settled`); any other also waits, and is checked
    again before the next command that touches it (`resolve`)."""
    for entry, answer in first.answers.items():
        before = saved.repos.get(entry)
        if answer is not None and {Path(answer[0]), Path(answer[1])} & saved.settled:
            continue
        if answer is None or not any(not n.casefold().endswith(".sample") for n in first.hooks.get(answer[2], {})):
            continue
        moved = answer[2] != before[2] if before is not None else \
            os.path.realpath(answer[1] / "hooks") != str(answer[2])
        now = seen.answers.get(entry)
        if moved and (now is None or now[2] != answer[2]):
            outcome.unresolved.setdefault(_top_real(entry), "its hooks folder was changed during the command and put "
                                                            "back")


def _every(outcome: Outcome, seen: _Survey, folder: Path, why: str) -> None:
    """G2: each repository of `seen` unresolved (the work folder when there is none)."""
    for top in {_top_real(entry) for entry in seen.answers} or {folder}:
        outcome.unresolved.setdefault(top, why)


def _linked(path: Path) -> bool:
    try:
        _single(path)
    except Linked:
        return True
    except GuardError:
        pass
    return False


#: #1187 (v5 property 2): why a repository waits when its path isn't the folder held after the put-back.
LEFT_RUNNING = "a process a command left running is changing this repository; end that process, then try again"


def _owner(saved: Snapshot, path: Path) -> Path:
    """The repository `path` is a config of, spelt from the work folder's real path (never through a link that may
    stand at its name now)."""
    spelt = _real_spelling(path, saved.folder)
    where = spelt.parent                      # a repository the command made: its own folder (a bare one) or `.git`'s
    return next((_real_spelling(_top(entry), saved.folder) for entry, answer in saved.repos.items() if answer and any(
        spelt.is_relative_to(where) for where in answer[:2])), where.parent if where.name.casefold() == ".git" else where)


def _put(outcome: Outcome, saved: Snapshot, path: Path, data: bytes | None, mode: int | None) -> bool:
    """`_write` in the pre-run mode, and the baseline it leaves (under the grant); one that can't be written goes in
    `held`, its baseline the pre-run one (None for a new repository's), so a later snapshot doesn't adopt it.
    #1187 (v5 property 2): written through the folder held, whose path is then a link or another folder, isn't "put
    back": the repository waits, and git there is refused until a check succeeds."""
    try:
        _write(saved, path, data, mode)
    except OSError as exc:
        if path.parent in saved.away and exc.errno == errno.ELOOP:
            # round 8: the repository this name held is in the working folder under no name Arslan can find (moved out,
            # removed): nothing is written anywhere, nothing is put in the folder now under its name, and it is said
            if (said := _relative(path.parent, saved.folder)) not in outcome.left_folder:
                outcome.left_folder.append(said)
            return False
        outcome.held.append(_relative(path, saved.folder))
        saved.stuck.add(_owner(saved, path))
        if saved.viewed and not saved.grant:          # G2 (under the grant, HR-1b's recheck refuses instead)
            outcome.unresolved[_owner(saved, path)] = (LEFT_RUNNING if exc.errno == errno.ELOOP
                                                      else "a setting couldn't be put back")
        data, mode = saved.files.get(path), saved.modes.get(path)
        if saved.grant:
            _keep_baseline(path, None if data is None else (data, mode))
        return False
    saved.wrote.append(path)                    # round 8: what a put-back makes live is judged in this check
    held = saved.held.get(path.parent)
    recorded = held if held is not None else saved.unheld_ids.get(path.parent)
    if path.parent in saved.away:               # round 8: written through the recorded folder, wherever it is now
        pass
    elif not _still(saved, path.parent, recorded) and not _traded(saved, path.parent, recorded):
        outcome.unresolved[_owner(saved, path)] = LEFT_RUNNING
        saved.stuck.add(_owner(saved, path))        # #1187 round 3: its pointer may be live: the hook-name rule
        return False
    if held is not None:
        saved.settled.add(_real_spelling(path.parent, saved.folder))
    if saved.grant:
        _BASELINES.pop(path, None) if data is None else _keep_baseline(path, (data, 0o644 if mode is None else mode))
    return True


def _traded(saved: Snapshot, where: Path, recorded) -> bool:
    """#1187 (P1): the recorded folder (a descriptor, or its identity) is under another of the restore's names, and its
    own name holds a real folder (another repository: a trade, or the command's put in its place, which
    `_found_instead` judges): what was written there is what git reads under its new name, so it is put back."""
    if recorded is None:
        return False
    want = _fid(os.fstat(recorded)) if isinstance(recorded, int) else recorded
    if want != saved.snap_ids.get(where):
        return False                            # only the folder this name held at the snapshot trades names
    try:
        os.close(_open_dir(_real_spelling(where, saved.folder)))
    except OSError:
        return False                            # a link or nothing under its name: not a trade
    elsewhere = _find_by_id(saved, want)
    if elsewhere is None:
        return False
    os.close(elsewhere)
    return True


def _found_instead(saved: Snapshot, outcome: Outcome, path: Path, scratch: Path) -> None:
    """#1187 (the audit's name-trade rows): when `path`'s name now leads to another folder than the one read at the
    snapshot, the user's saved settings are never written into it. If that folder is itself one of the snapshot's
    repositories (by identity: two of the user's own traded names), its own settings are left as they are. Otherwise it
    is the command's, and whatever its config is (one file, a second name of another, a link, past the size limit,
    unreadable), the config entry under that name is replaced through a descriptor on that folder, never read through:
    by git's bytes with every setting that names a program taken out where it can be read, else by an empty config. A
    regular file's old bytes are kept in the quarantine folder (a second name's other name, or a link's target, is left
    as it is); the hooks check then sees the hooks folder git uses there. Its repository waits for a full check."""
    recorded = saved.held.get(path.parent)
    want = _fid(os.fstat(recorded)) if recorded is not None else \
        saved.unheld_ids.get(path.parent)
    if want is None:
        return
    try:
        fd = _open_dir(_real_spelling(path.parent, saved.folder))
    except (FileNotFoundError, NotADirectoryError):
        saved.away.add(path.parent)             # round 8: the recorded folder isn't under its name any more
        _locate(saved, want)
        return
    except OSError:
        return                                  # a link under its name: nothing git reads by that name
    try:
        found = _fid(os.fstat(fd))
        if found == want:
            return
        saved.away.add(path.parent)
        _locate(saved, want)
        owner = _owner(saved, path)
        if found in saved.repo_ids:              # the user's own, under another of their names: its settings are its own
            if (said := _relative(path.parent, saved.folder)) not in outcome.traded:
                outcome.traded.append(said)
            return
        saved.stuck.add(owner)                  # #1187 round 6: said and handled here, not a lasting stop (`resolve`)
        after, mode, what = None, 0o644, "it couldn't be read"
        try:
            entry = os.lstat(path.name, dir_fd=fd)
        except FileNotFoundError:
            return                              # no config there: git reads nothing of the command's
        if stat.S_ISLNK(entry.st_mode):
            what = f"it was a link to {os.readlink(path.name, dir_fd=fd)}"
        elif stat.S_ISREG(entry.st_mode):
            # round 8 (the Mac reviewer's row U): never a mode git can't read (000), which a recheck would write again
            mode = stat.S_IMODE(entry.st_mode) | stat.S_IRUSR | stat.S_IWUSR
            try:
                cfd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
            except OSError:
                cfd = None
            if cfd is not None:
                try:
                    st = os.fstat(cfd)
                    if os.path.samestat(st, entry) and st.st_size <= 4 * _MAX_CONFIG:
                        after = b""
                        while chunk := os.read(cfd, 1 << 20):
                            after += chunk
                finally:
                    os.close(cfd)
            if entry.st_nlink > 1:
                what = "it was a second name of another file, which keeps it"
        data = b""
        if after is not None and len(after) <= _MAX_CONFIG and entry.st_nlink == 1:
            try:
                data, reverted = _revised(path, None, after, scratch)
            except GuardError:
                data, reverted = b"", []
            if data is None and not reverted:
                return                          # nothing in it names a program: git's file stays
            outcome.reverted.extend(reverted)
        kept = ""
        if after is not None:
            from server.config import data_dir
            base = QUARANTINE or Path(os.path.abspath(data_dir())) / "quarantine" / "git-hooks"
            box = base / f"{time.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(4)}"
            box.mkdir(parents=True, mode=0o700)
            (box / "0-config").write_bytes(after)
            kept = f"its config as it was: {box / '0-config'}"
        aside = lambda name: saved.configs_aside.append(str(path.parent / name))  # noqa: E731
        try:                                    # renamed over the name: a link or a second name is replaced
            _replace(path, data or b"", mode, fd, aside)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES):
                raise
            # #1187 round 7: as `_write` does, the folder's and the config's flags (`uchg`) and ACL are cleared
            # through their descriptors; then (P2 cell, a folder made unwritable) the owner's write bit. Still refused:
            # it raises, and the entry is named and its repository stuck (`_restore`), never left as written.
            _unlock(fd)
            with contextlib.suppress(OSError):
                entry_fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
                try:
                    _unlock(entry_fd)
                finally:
                    os.close(entry_fd)
            was = stat.S_IMODE(os.fstat(fd).st_mode)
            os.fchmod(fd, was | stat.S_IRWXU)
            try:
                _replace(path, data or b"", mode, fd, aside)
            finally:
                os.fchmod(fd, was)
        if _still(saved, path.parent, fd):      # round 7: written through the folder still at the name: settled
            saved.settled.add(_real_spelling(path.parent, saved.folder))
        outcome.found_instead.append(f"{_relative(path, saved.folder)} ({kept or what})")
    finally:
        os.close(fd)


def _still(saved: Snapshot, where: Path, held) -> bool:
    """Whether `where`, opened again with no link in any component, is the folder held (a descriptor) or recorded
    (device, inode): what git will read. Nothing recorded (a config removed with its folder): True."""
    if held is None:
        return True
    try:
        fd = _open_dir(_real_spelling(where, saved.folder))
    except OSError:
        return False
    try:
        want = _fid(os.fstat(held)) if isinstance(held, int) else held
        return _fid(os.fstat(fd)) == want
    finally:
        os.close(fd)


def _named(path: Path, folder: Path) -> str:
    """A path for the message: relative inside the (real) work folder, whole outside it."""
    try:
        return str(Path(os.path.realpath(path.parent)).joinpath(path.name).relative_to(folder))
    except ValueError:
        return str(path)


def _inside(path: Path, folder: Path) -> bool:
    real = Path(os.path.realpath(path))
    return real == folder or folder in real.parents


def _closed_apart(saved: Snapshot, folder: Path) -> list[Path]:
    """#1187 round 2 (R1): the closed folders that don't hold the work folder. A work folder inside a closed one
    (`~/Documents/proj` with Documents off) is opened to the run, so its own hooks and includes aren't "closed"."""
    return [p for p in (Path(os.path.realpath(q)) for q in saved.closed) if not (p == folder or p in folder.parents)]


def _below(path: Path, saved: Snapshot, folder: Path) -> Path | None:
    """#1169 review: `path` (as git or the walk spelt it) spelt from the real work folder `folder`, with nothing below
    it resolved; None when it isn't below the work folder or a component below it is a link. The folder judged is then
    the folder acted on: opened by this path with no link in any component (`root_pin.open_folder`)."""
    spelt = Path(os.path.abspath(path))
    for start in (folder, Path(os.path.abspath(saved.folder))):
        try:
            here = folder / spelt.relative_to(start)
        except ValueError:
            continue
        return here if os.path.realpath(here) == str(here) else None
    return None


def _check_hooks(saved: Snapshot, seen: _Survey, outcome: Outcome, folder: Path) -> list[Path]:
    """D after the command: name a repository git couldn't answer for, or whose folders resolve elsewhere; rename
    aside a `.git` file or link now pointing at a new git folder outside the work folder; quarantine each hook entry
    that is new or changed and not `*.sample` (git never runs one) in a hooks folder inside it (one that newly resolves
    counts as all new), and name such a folder outside it. Returns the quarantine box (see `_quarantine`)."""
    skipped = set()
    for entry, answer in seen.answers.items():
        before, top = saved.repos.get(entry), _top_real(entry)
        if answer is None or (entry in saved.repos and before is None):
            outcome.unanswered.append(_named(entry, folder))
            if saved.git:                                 # G2: refused until a full check succeeds
                outcome.unresolved[top] = "git couldn't answer for it"
        elif before is not None and answer != before:
            outcome.moved.append(_named(entry, folder))
        not_a_folder = os.path.islink(entry) or not os.path.isdir(entry)
        if answer is not None and not_a_folder and (before is None or before[0] != answer[0]) \
                and not _inside(answer[0], folder):
            if _aside(entry, saved, folder) is not None:
                outcome.aside.append(_named(entry, folder))
            else:                                   # #1169 review: its folder isn't the one judged; nothing renamed
                outcome.unresolved[top] = "its .git entry couldn't be renamed aside where it was checked"
            skipped.add(answer[2])
        elif answer is not None and answer != before and not all(_inside(where, folder) for where in answer):
            # G2: what moved inside the work folder is checked there (its hooks count as new); outside it, not.
            # #1187 (v5 row 1): a pointer outside the work folder (`commondir`) isn't one Arslan undoes: stuck.
            saved.stuck.add(top)
            if before is not None:
                outcome.unresolved.setdefault(top, "where git finds its metadata or hooks moved outside the working "
                                                   "folder")
    box: list[Path] = []
    for where, entries in seen.hooks.items():
        i = _folder_id(where)
        prior = saved.hooks_by_id[i] if i in saved.hooks_by_id else saved.hooks.get(where, {})   # #1187 (P1)
        fresh = sorted(name for name, hook in entries.items()
                       if not name.casefold().endswith(".sample") and not name.startswith(_NEUTRAL)
                       and prior.get(name) != hook)
        if fresh and where not in skipped:
            _one_hooks_folder(where, fresh, saved, seen, outcome, folder, box)
    return box


#: #1187 (v5 point 1): the hook names git runs, casefolded: git 2.54's own list (`githooks(5)`, 24, and git-p4's 4),
#: which it refuses to go past without `--allow-unknown-hook-name`. A test checks it against the git found.
HOOK_NAMES = frozenset({
    "applypatch-msg", "commit-msg", "fsmonitor-watchman", "p4-changelist", "p4-post-changelist", "p4-pre-submit",
    "p4-prepare-changelist", "post-applypatch", "post-checkout", "post-commit", "post-index-change", "post-merge",
    "post-receive", "post-rewrite", "post-update", "pre-applypatch", "pre-auto-gc", "pre-commit", "pre-merge-commit",
    "pre-push", "pre-rebase", "pre-receive", "prepare-commit-msg", "proc-receive", "push-to-checkout",
    "reference-transaction", "sendemail-validate", "update"})

#: The name a neutralised entry gets (#1169): git never runs or reads it, and it is never "new" again (round 2 P2-c).
_NEUTRAL = ".arslan-quarantined-"


def _one_hooks_folder(where: Path, fresh: list[str], saved: Snapshot, seen: _Survey, outcome: Outcome, folder: Path,
                      box: list[Path]) -> None:
    """#1161 round 2 (P1, P2-a, #1174): a hooks folder (`where`, its real path) with new entries, decided once for
    every repository that reaches it, answered by git or not; no repository is skipped because another was handled.
    (a) In a folder the sandbox closes, by identity: nothing is touched; every repository waits. (b) Only a folder
    that was a hooks folder before the command, or a repository's own `<common>/hooks`, is emptied: one git reaches
    only now through a changed `core.hooksPath` holds files that need not be the run's (its setting is put back).
    (c) Through a spelling below the work folder with no link in any component, held open: what is judged is what is
    acted on, and the new entries are quarantined through it. (d) Otherwise a repository's own `hooks` that is a link is
    renamed aside; every other one waits."""
    from server.services import project_verify, root_pin
    reachers = []
    for entry, answer in seen.answers.items():
        used = answer if answer is not None else _fallback(entry)
        if used is None or used[2] != where:
            continue
        if answer is not None:
            spelt = _hooks_spelt(entry, answer)
        else:                   # git gave no answer: its own `hooks`, when the entry is a real folder (P2-a)
            spelt = entry / "hooks" if os.path.isdir(entry) and not os.path.islink(entry) else None
        reachers.append((entry, used, spelt))

    def wait(why: str, entries=None) -> None:
        for top in {_top_real(e) for e, _, _ in (entries if entries is not None else reachers)} or {folder}:
            outcome.unresolved.setdefault(top, why)

    # #1187 (v5 rule 3): a pointer that is still there (its put-back failed, or it is outside the work folder) leaves
    # this folder reachable, so every entry git would run from it goes, whatever its age; other names stay
    stuck = any(_top_real(e) in saved.stuck for e, _, _ in reachers)

    def by_name(fd: int, at: Path) -> None:
        for name in (n for n in fresh if stuck and n.casefold() in HOOK_NAMES):
            if _quarantine(fd, at, name, box, outcome, saved, wait) == "moved":
                outcome.by_name.append(f"{at / name} (now in {box[0]})")

    held = here = now_id = None
    for _entry, _used, spelt in reachers:           # (c): a clean spelling, held, and still the folder judged
        below = _below(spelt, saved, folder) if spelt is not None else None
        if below is None:
            continue
        try:
            fd = root_pin.open_folder(str(below))
        except OSError:
            continue
        if _same(fd, seen.hook_ids.get(where)):      # the folder surveyed, not whatever is at its path now
            held, here = fd, below
            break
        os.close(fd)
    try:
        probe = held
        if probe is None:
            with contextlib.suppress(OSError):
                probe = root_pin.open_folder(str(where))
        try:
            closed = probe is None or project_verify._inside_closed(probe, _closed_apart(saved, folder))
            if probe is not None:
                now_id = _fid(os.fstat(probe))
        finally:
            if probe is not None and probe != held:
                os.close(probe)
        if closed:                                                          # (a)
            outcome.closed.append(str(where))
            _links_aside(reachers, saved, outcome, folder, wait,
                         "its hooks folder is in a folder closed to commands, so its new hooks were left as they are")
            return
        if now_id not in saved.hook_ids and not any(os.path.realpath(used[1] / "hooks") == str(where)
                                                    for _, used, _ in reachers):     # (b), by identity
            outcome.pointed.append(str(where))
            if held is not None:            # round 3: decided after the include step (`_pointed_fallback`)
                saved.pointed.append((where, here, fresh, [e for e, _, _ in reachers]))
            wait("it reaches a new hooks folder through core.hooksPath, whose files were left as they are")
            return
        if held is not None:                                                # (c)
            for name in fresh:
                if _quarantine(held, here, name, box, outcome, saved, wait) == "moved":
                    outcome.quarantined.append(name)
            return
    finally:
        if held is not None:
            os.close(held)
    if stuck and _inside(where, folder):          # (d), v5 rule 3: the folder itself, by its own real path
        with contextlib.suppress(OSError):
            fd = root_pin.open_folder(str(where))
            try:
                if _same(fd, seen.hook_ids.get(where)) and not project_verify._inside_closed(fd, _closed_apart(saved, folder)):
                    by_name(fd, where)
            finally:
                os.close(fd)
    if _links_aside(reachers, saved, outcome, folder, wait,                  # (d)
                    "its hooks folder got a new hook that Arslan couldn't reach without a link, so git there waits"):
        (outcome.linked if _inside(where, folder) else outcome.outside).append(str(where))


def _links_aside(reachers, saved: Snapshot, outcome: Outcome, folder: Path, wait, why: str) -> bool:
    """Each repository whose own `hooks` is a link has the link renamed aside where it is (through its held folder):
    git there then finds no hooks folder, and nothing the link leads to is touched. Every other one waits. Whether
    any waits."""
    waiting = []
    for entry, used, spelt in reachers:
        if spelt is not None and spelt.name == "hooks" and os.path.islink(spelt) and \
                (aside := _aside(spelt, saved, folder, link=True)) is not None:
            outcome.hooks_aside.append(aside)
        else:
            waiting.append((entry, used, spelt))
    if waiting:
        wait(why, waiting)
    return bool(waiting)


def _same(fd: int, identity: tuple[int, int] | None) -> bool:
    """The folder held by `fd` is the one with `identity` (`_fid`), as surveyed."""
    st = os.fstat(fd)
    return identity is not None and _fid(st) == identity


def _aside(entry: Path, saved: Snapshot, folder: Path, *, link: bool = False) -> str | None:
    """#1169 review: rename a `.git` file or link (with `link`, a link only) aside in its own folder, through that
    folder held open as judged (`_below`), never by path. Its new path; None when its folder isn't that folder now or
    the entry is a folder now (nothing renamed)."""
    from server.services import root_pin
    here = _below(entry.parent, saved, folder)
    if here is None:
        return None
    try:
        held = root_pin.open_folder(str(here))
    except OSError:
        return None
    try:
        mode = os.lstat(entry.name, dir_fd=held).st_mode
        if stat.S_ISDIR(mode) or (link and not stat.S_ISLNK(mode)):
            return None
        new = _rename_in(held, entry.name,
                                        f"{entry.name}.arslan-aside-{time.strftime('%Y%m%dT%H%M%S')}")
        return str(here / new)
    except OSError:
        return None
    finally:
        os.close(held)


def _hooks_spelt(entry: Path, answer: Answer) -> Path | None:
    """#1169 review: the path git reaches a repository's hooks folder by, before it resolves it: its own `hooks` in its
    common git folder, or `core.hooksPath` as configured (relative to where git runs hooks, `_top`). None when that
    can't be told or doesn't lead to the folder git named (the caller acts on nothing then)."""
    default = answer[1] / "hooks"
    if os.path.realpath(default) == str(answer[2]):
        return default
    out = _each([entry], ("config", "--get", "core.hooksPath")).get(entry)
    if not out:
        return None
    value = os.path.expanduser(out.decode("utf-8", errors="surrogateescape").rstrip("\n"))
    spelt = Path(os.path.abspath(value if os.path.isabs(value) else _top(entry) / value))
    return spelt if os.path.realpath(spelt) == str(answer[2]) else None


def _quarantine(held: int, here: Path, name: str, box: list[Path], outcome: Outcome, saved: Snapshot,
                wait) -> str:
    """Move the entry `name` of the held folder `held` (spelt `here`) into this check's quarantine folder (made on first
    use, 0700), never to run: a file with one name loses its executable bits (one with another name, #1187 v5 row 8,
    keeps them: renaming moves only this name). What happened, said in `outcome`: "moved" (the box),
    "neutralised" (another disk: renamed where it is, `_neutralise`), "closed" (the entry is, by identity, in a folder
    the sandbox closes), "left" (neither could be done: named, and `wait` makes git there wait), or "gone". An
    `Unconfirmed` item is left inert in the box, named, and raised (the caller marks the check unfinished).
    #1161: one rename, never back out of the box (`move_held`)."""
    from server.services import delete_to_trash, project_verify, root_pin
    path = here / name
    try:
        entry = os.lstat(name, dir_fd=held)
    except FileNotFoundError:
        return "gone"
    if (entry.st_dev, entry.st_ino) in project_verify._identities([*project_verify._closed(), *saved.closed]):
        outcome.closed.append(str(path))                # #1174: never one of the closed files, by identity
        wait("a new hook there is in a folder closed to commands")
        return "closed"
    if not box:
        from server.config import data_dir
        base = QUARANTINE or Path(os.path.abspath(data_dir())) / "quarantine" / "git-hooks"
        box.append(base / f"{time.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(4)}")
        box[0].mkdir(parents=True, mode=0o700)
    first = len(os.listdir(box[0]))
    unconfirmed = None
    into = root_pin.open_folder(os.path.realpath(box[0]))
    try:
        moved = delete_to_trash.move_held(held, name, into, (f"{n}-{name}" for n in range(first, first + 10_000)))
    except delete_to_trash.Unconfirmed as exc:
        moved, unconfirmed = exc.where, exc
    except OSError as exc:
        if exc.errno == errno.ENOENT:            # gone before the one rename: nothing there to run or move
            return "gone"
        if exc.errno not in _ANOTHER_DISK:
            raise
        try:
            _neutralise(held, here, name, outcome)
        except OSError:
            if _bits_off(held, name, entry):      # #1187 round 2: a full disk refuses the rename, not fchmod
                outcome.bits_off.append(str(path))
                return "neutralised"
            if _name_off(held, name, entry, box):  # round 3: a link, or a file with another name: this name goes
                outcome.names_off.append(str(path))
                return "neutralised"
            outcome.left.append(str(path))      # round 2, condition 4: fails closed, never said as done
            wait("a new hook there could be neither moved nor renamed")
            return "left"
        return "neutralised"
    finally:
        os.close(into)
    target = box[0] / moved                 # in Arslan's data, which no profiled process writes
    outcome.quarantine_at = str(box[0])
    # #1187 (E1's way back): a file moved as checked keeps its mode, so moving it back restores it (the folder is closed
    # to commands, and git never runs from it); only what landed unchecked loses its executable bits, and never one
    # with another name (v5 row 8)
    with contextlib.suppress(FileNotFoundError):
        if unconfirmed is not None and stat.S_ISREG((landed := os.lstat(target)).st_mode) and landed.st_nlink == 1:
            os.chmod(target, stat.S_IMODE(landed.st_mode) & ~0o111)
    if unconfirmed is not None:
        outcome.unconfirmed.append(str(target))
        raise unconfirmed
    return "moved"


def _name_off(held: int, name: str, entry: os.stat_result, box: list[Path]) -> bool:
    """#1187 round 3 (the review's verified fix): when neither the move nor the rename can be made (a full APFS disk),
    a link (its text kept in the quarantine folder, as `link-<name>`) or a regular file with another name (its bytes
    stay under that name) loses this name, the entry checked: nothing is lost, and git has nothing to run there."""
    try:
        st = os.lstat(name, dir_fd=held)
        if not os.path.samestat(st, entry):
            return False
        if stat.S_ISLNK(st.st_mode):
            text = os.readlink(name, dir_fd=held)
            if box:
                with contextlib.suppress(OSError):
                    os.symlink(text, box[0] / f"link-{name}")
        elif not (stat.S_ISREG(st.st_mode) and st.st_nlink > 1):
            return False
        os.unlink(name, dir_fd=held)
        return True
    except OSError:
        return False


def _bits_off(held: int, name: str, entry: os.stat_result) -> bool:
    """The regular file `name` in `held`, the one checked (`entry`) and with one name, made not executable through a
    descriptor opened without following; whether its bits are now off."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=held)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not (stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and os.path.samestat(st, entry)):
            return False
        os.fchmod(fd, stat.S_IMODE(st.st_mode) & ~0o111)
        return not os.fstat(fd).st_mode & 0o111
    except OSError:
        return False
    finally:
        os.close(fd)


#: The rename into the box can't be made: another disk (EXDEV), or a disk whose rename has no RENAME_EXCL (exFAT, FAT).
_ANOTHER_DISK = (errno.EXDEV, errno.ENOTSUP, errno.EOPNOTSUPP)


def _neutral_name(name: str) -> str:
    """`.arslan-quarantined-<random>-<name>`, cut to 255 bytes (APFS's limit is in UTF-8 bytes, round 2 P3) on a
    character boundary. 16 random hex digits: a name planted in advance is a guess."""
    prefix = f"{_NEUTRAL}{secrets.token_hex(8)}-".encode()
    whole = prefix + name.encode("utf-8", errors="surrogateescape")
    return whole[:255].decode("utf-8", errors="ignore")


def _neutralise(held: int, here: Path, name: str, outcome: Outcome) -> str:
    """#1169, reworked in round 2 (P2-c, R3, the exFAT P3): the entry `name` of the held folder `held`, made unable to
    run where it is: renamed in that folder, never over an item (`_rename_in`), to a name git never runs or reads
    (it runs a hook, and reads an include, by its exact name). Then looked at without following: a regular file has
    its executable bits taken off through a descriptor opened without following that is the same file; a link is only
    renamed (nothing is opened through it). Said in `outcome` as it happened: bits taken, a disk that keeps none, or a
    link. The new name; OSError when the rename can't be made."""
    new = _rename_in(held, name, _neutral_name(name))
    path = str(here / new)
    st = os.lstat(new, dir_fd=held)
    if stat.S_ISLNK(st.st_mode):
        outcome.neutralised_links.append(path)
        return new
    executable = True
    if stat.S_ISREG(st.st_mode):
        fd = os.open(new, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=held)
        try:
            now = os.fstat(fd)
            if os.path.samestat(now, st):
                with contextlib.suppress(OSError):
                    os.fchmod(fd, stat.S_IMODE(now.st_mode) & ~0o111)
                executable = bool(os.fstat(fd).st_mode & 0o111)
        finally:
            os.close(fd)
    (outcome.neutralised_no_bits if executable else outcome.neutralised).append(path)
    return new


def _rename_in(folder: int, name: str, new: str) -> str:
    """`name` to `new` in the same held folder, never over an item: RENAME_EXCL. A file system with no exclusive rename
    (exFAT, FAT) gets a look that `new` is free, then a plain rename: `new` has 16 random hex digits, so only a name
    planted by guessing could be there, and then FileExistsError (the caller leaves the entry and says so). `new`."""
    from server.services import delete_to_trash
    try:
        delete_to_trash._rename_excl(folder, name, folder, new)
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


def _check_includes(saved: Snapshot, seen: _Survey, outcome: Outcome, box: list[Path], folder: Path) -> None:
    """HR-1c: a key off the allowlist that appeared or changed in git's effective config through an included file.
    The run's own such file inside the work folder is quarantined (git ignores a missing include; `_one_include`);
    any other is named and the repository marked, so its next git command asks first (`mark`). A repository git
    couldn't list is named as unchecked; a new one is compared with nothing; a removal is not acted on."""
    done: dict[Path, str] = {}
    for entry, now in seen.included.items():
        before = saved.included.get(entry) if entry in saved.repos else {}     # None: not listed before either
        if now is None or before is None:
            if _named(entry, folder) not in outcome.unanswered:
                outcome.unanswered.append(_named(entry, folder))
            if saved.git:                                 # G2: refused until a full check succeeds
                outcome.unresolved.setdefault(_top_real(entry), "git couldn't list its settings")
            continue
        changed: dict[Path, set[str]] = {}
        for key, pairs in now.items():
            for path, _value in pairs - before.get(key, frozenset()):
                changed.setdefault(path, set()).add(".".join(part for part in key if part is not None))
        for path, keys in sorted(changed.items()):
            said = f"{', '.join(sorted(keys))} in {_named(path, folder)}"
            if path not in done:            # round 2 (two includers): acted on once; each includer told what happened
                done[path] = _one_include(path, saved, outcome, box, folder)
            what = done[path]
            if what == "gone":                  # removed: git ignores a missing include, nothing reads it
                continue
            if what in ("moved", "neutralised"):
                (outcome.includes_moved if what == "moved" else outcome.includes_neutralised).append(said)
                if "core.hookspath" in {k.casefold() for k in keys}:
                    saved.undone.add(entry)         # round 3: the pointer it set is gone with it
                continue
            if what == "left":
                outcome.includes_left.append(said)
            elif what == "closed":
                outcome.closed.append(said)
            elif what != "unsafe":
                outcome.includes_outside.append(said)
            top = Path(os.path.realpath(_top(entry)))       # the next git command there asks first
            outcome.marks[top] = "; ".join(filter(None, (outcome.marks.get(top), said)))
            if what in ("unsafe", "closed"):    # never live: git there waits for a full check
                outcome.unresolved.setdefault(top, "an included file changed there could be neither moved nor renamed"
                                              if what == "unsafe" else "an included file there is in a closed folder")


def _pointed_fallback(saved: Snapshot, seen: _Survey, outcome: Outcome, box: list[Path], folder: Path) -> None:
    """#1187 round 3 (v5 rule 3, decided after the include step): a hooks folder git reaches only now through a
    pointer that is still there afterwards (its put-back failed, or an include Arslan leaves in place set it: the user's
    own `includeIf "onbranch:…"` whose condition the command made true) loses every new entry with a git hook's name,
    whatever its age, named with where it went; other names stay. One whose every pointer went (the setting put back,
    or its include moved) keeps its files."""
    from server.services import project_verify, root_pin
    for where, here, fresh, entries in saved.pointed:
        tops = {_top_real(e) for e in entries}
        if not tops & saved.stuck and all(e in saved.undone for e in entries):
            continue

        def wait(why: str) -> None:
            for top in tops or {folder}:
                outcome.unresolved.setdefault(top, why)
        with contextlib.suppress(OSError):
            fd = root_pin.open_folder(str(here))
            try:
                if not _same(fd, seen.hook_ids.get(where)) or \
                        project_verify._inside_closed(fd, _closed_apart(saved, folder)):
                    continue
                for name in (n for n in fresh if n.casefold() in HOOK_NAMES):
                    if _quarantine(fd, here, name, box, outcome, saved, wait) == "moved":
                        outcome.by_name.append(f"{here / name} (now in {box[0]})")
            finally:
                os.close(fd)


def _staged_includes(saved: Snapshot, seen: _Survey, outcome: Outcome, box: list[Path], folder: Path) -> None:
    """#1187 round 2: an include target named at the snapshot that git doesn't read now (its condition false, as
    `onbranch:` before a later switch), new or changed during the command inside the work folder, and setting a key
    off the allowlist, is the command's: quarantined now, as a read one is, so a later command can't make git read it.
    Read through the one descriptor checked (`_file_read`), and parsed from a copy."""
    read = {Path(os.path.realpath(p)) for p in seen.origins}
    for path, was in list(saved.include_files.items()):
        if path in read or not _inside(path, folder) or (got := _file_read(path)) is None or got[0] == was:
            continue
        with tempfile.TemporaryDirectory(prefix="arslan-git-staged-") as name:
            home, copy = Path(name) / "home", Path(name) / "staged.cfg"
            home.mkdir()
            copy.write_bytes(got[1])
            try:
                values, _ = parse(copy, home)
            except GuardError:
                values = None                   # unreadable: not shown safe
        if values is not None and all(allowed(key) for key in values):
            continue
        what = _one_include(path, saved, outcome, box, folder)
        if what in ("moved", "neutralised"):
            (outcome.includes_moved if what == "moved" else outcome.includes_neutralised).append(
                f"{_named(path, folder)} (named by an include git doesn't read now)")


def _one_include(path: Path, saved: Snapshot, outcome: Outcome, box: list[Path], folder: Path) -> str:
    """#1174: an included file whose settings changed during the command. It is moved (or, on another disk, renamed
    where it is) only when it is the run's own: changed since the snapshot, or newer than it; spelt below the work
    folder with no link (git's own spelling, R20), held open; and not in a folder the sandbox closes. One that was
    already there, unchanged, is "left": never moved (`~/.pypirc` included by a new `include.path`)."""
    from server.services import project_verify, root_pin
    here = _below(path.parent, saved, folder)
    if here is None and _inside(path, folder):
        # #1187 (v5 R2): reached through a link, but its file is in the work folder: as main, by its real path,
        # through that path's folder held with no link (the link itself, and anything outside, never acted on)
        path = Path(os.path.realpath(path))
        here = _below(path.parent, saved, folder)
    if here is None or not _inside(path, folder):
        return "outside"
    try:
        held = root_pin.open_folder(str(here))
    except OSError:
        return "outside"
    try:
        if project_verify._inside_closed(held, _closed_apart(saved, folder)):
            return "closed"
        try:
            os.lstat(path.name, dir_fd=held)
        except FileNotFoundError:
            return "gone"
        if not _run_wrote(path, saved):
            return "left"
        what = _quarantine(held, here, path.name, box, outcome, saved, lambda why: None)
        return {"left": "unsafe"}.get(what, what)
    finally:
        os.close(held)


def _run_wrote(path: Path, saved: Snapshot) -> bool:
    """The included file at `path` is the run's own: it wasn't there at the snapshot, or isn't the same file with the
    same bytes. #1187 (v5 point 4): one the snapshot never recorded (past `_MAX_TARGETS`) is judged as main judges it,
    the run's. No clock anywhere: a rename-in keeps its change time on HFS+, exFAT and FAT (the reviewer's table)."""
    key = Path(os.path.realpath(path))
    if key not in saved.include_files:
        return True
    was = saved.include_files[key]
    return was is None or _file_now(path) != was


def _recorded_left(saved: Snapshot, path: Path) -> bool:
    """#1187 (P1): the folder `path`'s name held at the snapshot is still in the work folder, under whatever name, and
    its config entry is gone (the command removed it, then names were traded): its saved bytes go back there."""
    want = saved.snap_ids.get(path.parent)
    if want is None or (fd := _find_by_id(saved, want)) is None:
        return False
    try:
        os.lstat(path.name, dir_fd=fd)
        return False
    except FileNotFoundError:
        return True
    finally:
        os.close(fd)


def _folder_left(path: Path, folder: Path) -> bool:
    """`path` is gone but its folder is left, a folder at each step from `folder` (no link followed)."""
    try:
        here = folder
        for part in path.parent.relative_to(folder).parts:
            here = here / part
            if not stat.S_ISDIR(os.lstat(here).st_mode):
                return False
        return not os.path.lexists(path)
    except (ValueError, OSError):
        return False


#: Review deltas 3/4: each folder a granted command ran in (any conversation's) and its closed folders, checked before
#: every command of any conversation or sub-session, wherever it runs (`git -C` reaches them). Kept while the server runs.
WATCHED: dict[Path, tuple[Path, ...]] = {}
RECHECKED = "Before this command Arslan checked the git settings again (an earlier command may have left a writer): "
REFUSED = ("Arslan couldn't put back git settings changed since its last check, so it didn't run this command. Tell the "
           "user to check the repository's git settings (.git/config) before running git.")
UNWALKED = ("Arslan couldn't look through a folder a git_config permission covered (one it can't read, or too many), "
            "so it couldn't check its git settings and didn't run this command. Tell the user.")


class Refused(GuardError):
    """`recheck`: the command must not start; the text is the note."""


def watch(folder: Path, closed=()) -> None:
    WATCHED[Path(os.path.abspath(folder))] = tuple(closed)


def recheck() -> str:
    """Each watched folder as `restore` checks it after a command, against the baselines (a config with none is a
    new repository's), never the file: the step's note. Refused when a walk or a put-back fails (fail closed)."""
    outcome = Outcome()
    for folder, closed in sorted(list(WATCHED.items())):
        if os.path.isdir(folder):
            kept = {path: value for path, value in list(_BASELINES.items()) if value and folder in path.parents}
            restore(Snapshot(folder, {p: v[0] for p, v in kept.items()}, closed,
                             {p: v[1] for p, v in kept.items()}), outcome)
    if outcome.unchecked or outcome.held:
        raise Refused(UNWALKED if outcome.unchecked else REFUSED)
    return RECHECKED + outcome.message() if outcome.message() else ""


#: HR-1c: repositories (real path of the top) whose effective settings changed through an included file outside the
#: work folder, per conversation, with what the card names (keys and files, never a value). command_gate asks before
#: the next git command there (`_git_include`). In memory: a restart forgets them (the step named them).
_MARKS: dict[str | None, dict[Path, str]] = {}
#: A command that runs git, by the word: `git`, a path to it, `git-<tool>`. Not a script that runs git itself.
_RUNS_GIT = re.compile(r"(?<![\w.-])git(?![\w.])")


def mark(conversation: str | None, repos: dict[Path, str]) -> None:
    if repos:
        _MARKS.setdefault(conversation, {}).update(repos)


def marked(conversation: str | None, folder: Path | None) -> dict[Path, str]:
    """This conversation's marked repositories inside `folder` or holding it; every one when `folder` is unknown."""
    marks = _MARKS.get(conversation) or {}
    if folder is None:
        return dict(marks)
    real = Path(os.path.realpath(folder))
    return {top: said for top, said in marks.items() if _inside(top, real) or _inside(real, top)}


def unmark(conversation: str | None, repos) -> None:
    for top in repos:
        (_MARKS.get(conversation) or {}).pop(top, None)


def runs_git(command: str) -> bool:
    return bool(_RUNS_GIT.search(command))


#: Review delta 1 (G2): repositories (top, real path; a work folder when its walk failed) whose check after a command
#: couldn't finish, with why and the last complete snapshot before it. A command that touches one (`touches`) is
#: refused until `resolve` checks it again against that snapshot, never against what is there now, and finishes.
#: Kept while the server runs; any conversation's command is checked against it.
UNRESOLVED: dict[Path, tuple[str, Snapshot]] = {}


def keep_unresolved(unresolved: dict[Path, str], saved: Snapshot) -> None:
    """Each key with the last complete snapshot; a repository's also under what shares its git metadata
    (`_sharing`), so a command through another worktree meets the same mark (review delta 2)."""
    for top, why in unresolved.items():
        for key in {top} | _sharing(top, saved):
            UNRESOLVED[key] = (why, saved)


def _sharing(top: Path, saved: Snapshot) -> set[Path]:
    """What shares the git common folder D's snapshot recorded for the repository at `top`: that folder, the main
    worktree above it, and each linked worktree it lists (`worktrees/*/gitdir`, read as a file, never run)."""
    out: set[Path] = set()
    for common in {answer[1] for entry, answer in saved.repos.items() if answer and _top_real(entry) == top}:
        out |= {common} | ({Path(os.path.realpath(common.parent))} if common.name.casefold() == ".git" else set())
        try:
            with os.scandir(common / "worktrees") as found:
                pointers = [Path(each.path) / "gitdir" for each in found if each.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for pointer in pointers:
            with contextlib.suppress(OSError):
                out.add(Path(os.path.realpath(pointer.parent / pointer.read_text(errors="replace").strip())).parent)
    return out - {top}


def touches(top: Path, command: str, cwd: Path) -> bool:
    """Whether a command run in `cwd` reaches the repository at `top`, as the include card reads it: the folder it
    runs in is inside it or holds it, or a word of the command (`git -C <dir>`, `--git-dir=<dir>`, a path) names a
    path inside it or holding it, relative to `cwd`. A command that can't be split into words touches every one."""
    import shlex
    here = Path(os.path.realpath(cwd))
    if _inside(here, top) or _inside(top, here):
        return True
    try:
        words = shlex.split(command)
    except ValueError:
        return True
    for word in words:
        for part in word.split("="):
            if "/" in part or part in (".", "..", "~"):
                path = Path(os.path.expanduser(part))
                real = Path(os.path.realpath(path if path.is_absolute() else here / path))
                if _inside(real, top) or _inside(top, real):
                    return True
    return False


def _unresolved_names(unresolved: dict[Path, str]) -> str:
    return _shown([f"{top} ({why})" for top, why in sorted(unresolved.items())], _PATH_MAX)


def resolve(command: str, cwd: Path) -> Outcome | None:
    """Before a command (every mode, any conversation): each unresolved repository it touches is checked again,
    `restore` against the last complete snapshot (so what the unfinished check missed is quarantined or put back,
    not adopted). Cleared when that finishes; else Refused, naming why. None when it touches none."""
    touched = [top for top in UNRESOLVED if touches(top, command, cwd)]
    if not touched:
        return None
    outcome = Outcome()
    for saved in {id(UNRESOLVED[top][1]): UNRESOLVED[top][1] for top in touched}.values():
        tops = [top for top, (_, kept) in UNRESOLVED.items() if kept is saved]
        try:
            result = restore(saved, Outcome())
        except Exception:  # noqa: BLE001 — fails closed: still unresolved
            result = Outcome(unresolved={top: UNRESOLVED[top][0] for top in tops})
        for top in tops:
            UNRESOLVED.pop(top, None)
        keep_unresolved(result.unresolved, saved)
        outcome.marks.update(result.marks)
        for name in _LISTS:                         # #1161 round 2 (P3): every list, the new ones included
            getattr(outcome, name).extend(getattr(result, name))
    # Review delta 2: every unresolved key now, old or new (a failed recheck can turn a repository's mark into its
    # folder's, or the folder's into its repositories'), each still holding the last complete snapshot.
    left = {top: why for top, (why, _) in UNRESOLVED.items() if touches(top, command, cwd)}
    if left:
        raise Refused(f"Arslan couldn't fully check git in {_unresolved_names(left)}, so it didn't run this command, "
                      "which reaches it: a hook or setting left there could run later. Tell the user; commands there "
                      "run again once a full check of that repository succeeds.")
    return outcome


def _relative(path: Path, folder: Path) -> str:
    try:
        return str(path.relative_to(folder))
    except ValueError:
        return path.name
