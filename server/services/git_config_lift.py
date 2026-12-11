"""HR-1b (v0.1.66, #1266 row 12, #1267): before a command under the git_config card, whether the card's lift may apply
to this run.

The lift is by path: `run_later.kernel_filters(git_config_ok=True)` lets the command write each repository config name
(`run_later.GIT_CONFIG`: `.git/config`, `.git/config.worktree`, `.git/worktrees/*/config.worktree`,
`.git/modules/**/config`, a submodule's name of any depth but not through its refs, logs or objects, any letter case)
inside the work folder, except below a nested `.git`, in a dependency folder, and in a private or closed folder. A config there that is a link, or that has a second name (a hard link, made outside before the command; the
profile refuses a new one), would let a write through that name land in the other one, outside the work folder too.
So the run is held, as without the card, and the step says why. This is what main's `git_config_guard.Linked` did.

`lifted` enumerates exactly the files that lift reaches, independent of what looks like a repository: every folder of
the work folder is walked (no link followed, no dependency folder, no private or closed folder, where the profile holds
the configs anyway, #1267 review 5), and at each `.git` folder its config names are looked up as the kernel matches
them. A walk that can't finish (more than MAX_FOLDERS folders, a submodule's git folders included, or a folder it
can't list) holds the run too, as main's did.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

#: How many folders one walk opens before it gives up (the run is then held), as main's walk did.
MAX_FOLDERS = 30_000


class Unfinished(Exception):
    """The walk couldn't look through the whole work folder."""


def _entries(folder: Path) -> list[os.DirEntry]:
    with os.scandir(folder) as it:
        return list(it)


def _dir(entry: os.DirEntry) -> bool:
    return entry.is_dir(follow_symlinks=False)


def _git_dir_configs(git: Path, opened: list[int]) -> list[Path]:
    """The names the lift reaches inside one `.git` folder, folded as APFS folds them (main's `_git_dir_configs`):
    its `config` and `config.worktree`, `worktrees/<id>/config.worktree`, and `config` in every folder below `modules`
    (#1267 review 5: a submodule's name may have any depth, `libs/foo`), never through a `refs`, `logs` or `objects`
    folder below the first name (`run_later.DEEP_DATA`) nor a nested `.git`, no link followed. Whatever is there by that name is returned
    (a file, a link, a folder), whatever else the folders hold. `opened` counts the folders opened (MAX_FOLDERS)."""
    from server.services import run_later
    data = {name.casefold() for name in run_later.DEEP_DATA}
    out: list[Path] = []
    for entry in _entries(git):
        name = entry.name.casefold()
        if name in ("config", "config.worktree"):
            out.append(Path(entry.path))
        elif name == "worktrees" and _dir(entry):
            for each in _entries(Path(entry.path)):
                if _dir(each):
                    out.extend(Path(inner.path) for inner in _entries(Path(each.path))
                               if inner.name.casefold() == "config.worktree")
        elif name == "modules" and _dir(entry):
            stack = [(Path(entry.path), 0)]
            while stack:
                folder, depth = stack.pop()
                _count(opened)
                for inner in _entries(folder):
                    folded = inner.name.casefold()
                    if depth >= 1 and folded == "config":
                        out.append(Path(inner.path))
                    if _dir(inner) and folded != ".git" and not (depth >= 1 and folded in data):   # nested: none
                        stack.append((Path(inner.path), depth + 1))
    return out


def _count(opened: list[int]) -> None:
    opened[0] += 1
    if opened[0] > MAX_FOLDERS:
        raise Unfinished(f"more than {MAX_FOLDERS} folders")


def _private(root: Path, closed) -> set[tuple[int, int]]:
    """The private and closed folders the walk doesn't open (the profile holds their configs, `private_filters`),
    except one the work folder is in."""
    from server.services import run_later
    return run_later._identities(p for p in run_later.private_folders(closed)
                                 if not (p == root or p in root.parents))


def lifted(cwd: Path, closed=()) -> list[Path]:
    """Every file name in the work folder the git_config lift reaches. Raises Unfinished."""
    from server.services import run_later
    from server.services.sandbox_profile import real
    root = real(Path(os.path.abspath(cwd)))
    gits = [i for i, part in enumerate(root.parts) if part.casefold() == ".git"]
    opened = [0]
    try:
        if gits:            # the work folder is inside a `.git`: only that one's names (any other would be nested)
            if len(gits) > 1:
                return []
            git = Path(*root.parts[:gits[0] + 1])
            return [p for p in _git_dir_configs(git, opened) if p == root or root in p.parents]
        private = _private(root, closed)
        skip = {name.casefold() for name in run_later.DEPENDENCY_FOLDERS}
        out: list[Path] = []
        stack = [root]
        while stack:
            folder = stack.pop()
            _count(opened)
            for entry in _entries(folder):
                if not _dir(entry):
                    continue
                name = entry.name.casefold()
                if name == ".git":
                    out.extend(_git_dir_configs(Path(entry.path), opened))
                    continue        # below a `.git`, any other `.git` is nested: nothing more is lifted
                if name in skip:
                    continue
                st = entry.stat(follow_symlinks=False)
                if (st.st_dev, st.st_ino) in private:
                    continue
                stack.append(Path(entry.path))
        return out
    except OSError as exc:
        raise Unfinished(f"a folder it couldn't read ({exc.strerror or type(exc).__name__})") from None


def _linked(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    return not stat.S_ISREG(st.st_mode) or st.st_nlink != 1


def lift_allowed(cwd: Path, closed=()) -> tuple[bool, str]:
    """Whether the lift may apply to this run, and the step's note when it may not. Blocking: call it off the loop."""
    try:
        linked = any(_linked(path) for path in lifted(cwd, closed))
    except Unfinished as exc:
        return False, ("Arslan couldn't look through the working folder's git settings before this command (" +
                       str(exc) + "), so git couldn't update them this time, as without the git_config permission.")
    except OSError:
        return False, ("Arslan couldn't look through the working folder's git settings before this command, so git "
                       "couldn't update them this time, as without the git_config permission.")
    if linked:
        return False, ("A git config file in the working folder has a second name (a hard link) or is a link, so git "
                       "couldn't update it this time, as without the git_config permission.")
    return True, ""
