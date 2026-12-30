"""Files that make something run later (v0.1.64 HR-1): the list, and the two forms that hold it.

The user's test for a name on this list: another program runs it, or loads it as configuration. A write to one of
these, made by a sandboxed command or an MCP server now, would run later outside the sandbox: a git hook, an editor
task, an agent's hooks and MCP servers, a package manager's settings. Instruction files (AGENTS.md, CLAUDE.md,
CLAUDE.local.md, GEMINI.md, .cursorrules and any other instruction `.md`) are ordinary files here, by the user's
ruling: Claude Code and Codex don't guard them separately either. #1131 (the user's decision, 2026-12-03): the ones at
home in another AI tool's own folder (~/.claude/CLAUDE.md, its skills, ~/.codex/AGENTS.md, ~/.gemini/GEMINI.md) do ask
on a once-only card, Full access included, through `terminal_policy`'s `protected-write` list, which holds those
folders for commands too (`workspace_paths.CredentialFile`); in a project folder they stay ordinary. Package scripts and Makefiles are out of scope (HR's
design). CI files are recognised (`CI_FILES`, `is_ci_file`) but not denied, by the user's list decision: a CI job
runs on the CI service after a push, so their guard is the push card (HR-2b).

Each name matches at any depth. It has two forms, which tests/server/test_hr1_run_later.py keeps in agreement:
  `kernel_filters` SBPL regexes built only from the constants here (never a path from outside), written after the
                   writable roots in the commands and MCP profiles, so the last rule wins (command_sandbox,
                   capability_sandbox); plus the work folder's `core.hooksPath` target, as a path;
  `matches`        the same names for Python, for HR-2's file tools.
The folders above them are held in place by literal (`held_folders`, the ancestor hold, #813 review 6), so a rename
can't take a held name out of its path.

APFS ignores letter case, so both forms do too: the regex spells each letter as a class, `matches` folds case.
Whether the kernel needs the classes was not measured here (a write in another case to an existing name may reach
the vnode by its stored name); the classes cost nothing and hold either way. Codex's bypass corpus measures case and
Unicode forms (`matches` folds with casefold, which the regex can't: a name only Unicode folding makes equal is
held by the file tools and not by the kernel, if APFS folds it at all).

At home (`HOME_NAMES`, `SYSTEM_NAMES`, `home_filters`): the folders launchd loads login jobs from, and the login-items
store, anchored at the user's home (and at /Library), not at any depth. Every profile holds them: the commands and
MCP profiles always, the outside floor with the run-later hold. They are held by path: the literal spelling and its
real path, so a LaunchAgents that is a link elsewhere is held where launchd reads it, and the folders above them up
to home by literal, so a rename can't move one aside and a fresh one in. The indirect writers named here (`git
maintenance start` and `register`, `brew services start` and `restart`) have reader rows
(`terminal_policy.run_later_targets`, `LAUNCH_AGENTS`), so wherever they would run outside the sandbox they get the
once-only, never-auto run-later card, which says what keeps starting at every login, and only the user's click on it
lifts the hold; in the sandbox, and under the outside floor without that click, the kernel refuses the write.
Residuals: with the sandbox off or unavailable
only the reader guards them; other indirect writers (an installer, `pm2 startup`, an app's own SMAppService) get no
card there; /Library/LaunchDaemons needs root, which `sudo` forbids anyway. The paths are literal; another letter
case was refused too on a case-insensitive volume, also for a fresh `mkdir ~/Library/launchagents` (measured on
macOS 26, tests/server/sbx/test_hr1_launch_agents_kernel.py).

Not on the list, and why: the rest of `.git` (commit, branch, checkout and stash must keep working); the user's
other home-level files (shell startup, global git config: the commands profile doesn't make them writable unless the
work folder is ~; a separate set, not this one); a submodule's git folder deeper than one name under
`.git/modules`, and a bare repository's hooks (Codex's corpus). A `.git` (or any held name or held folder) that is a
link to a path named otherwise is held at that path (`link_filters`, #813 review 10).
"""
from __future__ import annotations

import fnmatch
import itertools
import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePath

#: The names, by family. A pattern is path components; `*` in one is any run of characters but `/`, and a final
#: `**` is the folder itself and everything below it.
FAMILIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # git runs hooks and loads config (which can name programs: core.hooksPath, core.fsmonitor, filters, aliases).
    ("git", (".git/hooks/**", ".git/config", ".git/config.worktree", ".git/worktrees/*/config.worktree",
             ".git/modules/*/hooks/**", ".git/modules/*/config", ".git/modules/*/config.worktree", ".gitmodules")),
    ("envrc", (".envrc",)),                                     # direnv runs it on cd
    # Editors run tasks and launch configs, and load settings and MCP servers (VS Code reads .vscode/mcp.json).
    ("editor", (".vscode/tasks.json", ".vscode/launch.json", ".vscode/settings.json", ".vscode/mcp.json",
                "*.code-workspace")),
    # Agents' settings (hooks, MCP servers, permissions) and launch configs; never their instruction files.
    ("agent", (".claude/settings*.json", ".claude/launch.json", ".mcp.json", ".codex/config.toml",
               ".gemini/settings.json", ".cursor/*.json")),
    # Package managers' settings: registries, scripts to run (yarn's yarn-path), install hooks.
    ("package", (".npmrc", ".yarnrc", ".yarnrc.yml", "pip.conf", "uv.toml")),
    ("hooks", (".pre-commit-config.yaml", ".husky/**")),
)

#: HR-1b (ruling 1): git's sample hooks (git never runs a `.sample` file), exempt below each hooks pattern as the whole
#: last component, in the kernel's filter and in `family`; an exact hook name stays held, a rename into one too.
SAMPLE_HOOKS: dict[str, str] = {".git/hooks/**": ".git/hooks/*.sample",
                                ".git/modules/*/hooks/**": ".git/modules/*/hooks/*.sample"}

#: HR-1b (ruling 2): the config names the git_config grant lifts in the commands profile only (`kernel_filters`), and
#: nothing else (#1266 row 12: nothing is put back after it any more). The file tools keep them (`matches`).
GIT_CONFIG: tuple[str, ...] = (".git/config", ".git/config.worktree", ".git/worktrees/*/config.worktree",
                               ".git/modules/*/config", ".git/modules/*/config.worktree")    # #1267 review 7

#: CI files: recognised, not denied (the user's list decision, #813 review 3). A CI job runs only after a push, on
#: the CI service and not on this Mac, so their guard moves to the push card (HR-2b), which uses `is_ci_file` to name
#: a pushed change to one. The same pattern form as FAMILIES; not in the kernel's profiles nor in `matches`.
CI_FILES: tuple[str, ...] = (".github/workflows/**", ".gitlab-ci.yml", ".circleci/**", "azure-pipelines.yml",
                             "Jenkinsfile", "bitbucket-pipelines.yml")

#: Dependency folders: a package installed there ships its own CI, editor and hook files, which nothing runs or loads
#: from there, so they pass the user's test as ordinary files. Without this a dependency install fails (#813 review).
#: Matched as a path component on the real path the kernel sees, so a link named so elsewhere gains nothing. Only
#: below the root (the work folder, or an MCP server's own and granted folders): when a root's real path already
#: passes through one (a repository kept inside node_modules), its profile has no exemption and every name stays
#: held (`exempts`, #813 review 2). Nor when a held name or held folder below a root is a link out of its folder (the
#: consumer reads the dependency's file through it), or the walk couldn't look everywhere (`held_folders`, #813 review
#: 9). The tool caches (.venv, uv and pip unpack folders) wait for Codex's measurement.
DEPENDENCY_FOLDERS = ("node_modules",)

#: Login jobs and login items, anchored at home (not at any depth, unlike FAMILIES): launchd loads every plist in
#: LaunchAgents at login (`git maintenance start` and `brew services start` write one). StartupItems is ignored by
#: launchd since macOS 10.10; the reader lists it, so it's here. The per-user background task manager folder is an
#: older layout, held in case it exists: on macOS 26 it doesn't, and the login-items store is root-owned under
#: /private/var/db, written only by the manager's own daemon (an app's SMAppService call goes through it), which no
#: profile here can hold or needs to (#940 review). A hard link made into a held folder before the command is not
#: held: its other name is an ordinary file (a residual; making one during the command is refused).
HOME_NAMES: tuple[str, ...] = ("Library/LaunchAgents", "Library/StartupItems",
                               "Library/Application Support/com.apple.backgroundtaskmanagementagent")
#: The same, system-wide: root-owned today, so a literal costs nothing.
SYSTEM_NAMES: tuple[str, ...] = ("/Library/LaunchAgents", "/Library/LaunchDaemons")


#: v0.1.66-beta.4 (the max review of #1303, P3): the files under the home folder that the shell and git run or read
#: on their own (shell startup files, git's global config) and the per-user config folders of git, fish and ssh. Held
#: from every sandboxed command (`home_startup_filters`), whatever its work folder, home included, as Claude Code's
#: sandbox-runtime holds its DANGEROUS_FILES (`.gitconfig .gitmodules .bashrc .bash_profile .zshrc .zprofile .profile
#: .ripgreprc .mcp.json`; it at the cwd and below, these where the shell and git read them). The other shells' startup
#: files and `.claude.json` are added from `terminal_policy._HOME_RUN_LATER`, the reader's list of the same names.
#: The concrete risk: a line appended to ~/.zshrc or an alias in ~/.gitconfig runs later, outside the sandbox, in the
#: user's own terminal. With /tmp writable (D3) nothing else changed here; this is the hold under it.
HOME_STARTUP_FILES: tuple[str, ...] = (
    ".zshrc", ".zshenv", ".zprofile", ".zlogin", ".zlogout", ".bashrc", ".bash_profile", ".bash_login", ".bash_logout",
    ".profile", ".kshrc", ".cshrc", ".tcshrc", ".login", ".logout", ".gitconfig", ".gitmodules", ".ripgreprc",
    ".mcp.json", ".claude.json", ".inputrc",
    # what curl and wget load at every start: a proxy, a file to write, a header to send
    ".curlrc", ".config/curlrc", ".config/.curlrc", ".wgetrc", ".wget2rc", ".config/wget/wget2rc")
HOME_STARTUP_FOLDERS: tuple[str, ...] = (".config/git", ".config/fish", ".ssh", "Library/LaunchDaemons")
#: Other AI tools' own folders: their settings start programs, and their instructions are read at every start. Held as
#: the folders above are, but for a work folder in one (Codex keeps its worktrees in ~/.codex), where commands write.
HOME_TOOL_FOLDERS: tuple[str, ...] = (".cursor", ".codex", ".claude", ".gemini", ".hermes", ".continue",
                                      "Library/Application Support/Claude")


def home_startup_filters(home: Path, roots: Iterable[Path] = ()) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(held, anchored): the SBPL filters a sandboxed command's profile holds for HOME_STARTUP_FILES (each file by
    literal) and HOME_STARTUP_FOLDERS (each with everything in it) under `home`. `held` is denied writes and hard links:
    each by the name the shell reads and, when that differs, by its real path (a dotfiles manager's link: the file it
    points to is what gets read). `anchored` is denied only removal and renaming (`file-write-unlink`): every folder
    between home and a held name (~/.config), and the folders above a link's real path, so none is moved aside and a
    fresh one put in, while a command may still make ~/.config, or a folder in it, that isn't there yet (round 2 of
    the max review of #1303: `mkdir -p ~/.config/foo` was refused). A hard link made before the command is not held
    (its other name is an ordinary file), as for HOME_NAMES. HOME_TOOL_FOLDERS are held the same way, each but where
    one of `roots` (the writable folders, by real path) is that folder or in it."""
    from server.services.sandbox_profile import literal, subpath
    home = Path(os.path.abspath(home))
    held: list[str] = []
    anchored: list[str] = []
    tools = [name for name in HOME_TOOL_FOLDERS
             if not any(Path(os.path.realpath(home / name)) in (root, *root.parents) for root in roots)]

    def add(rules: list[str], rule: str) -> None:
        if rule not in rules and rule not in held:
            rules.append(rule)
    for names, hold in ((HOME_STARTUP_FILES, literal), ((*HOME_STARTUP_FOLDERS, *tools), subpath)):
        for name in names:
            path = home / name
            resolved = Path(os.path.realpath(path))
            for spelling in dict.fromkeys((path, resolved)):
                add(held, hold(spelling))
            for above in path.parents:
                if home in above.parents:
                    add(anchored, literal(above))
            if resolved != path:            # the linked file's folders, so the file isn't moved aside either
                for above in resolved.parents:
                    if above != above.parent:
                        add(anchored, literal(above))
    return tuple(held), tuple(a for a in anchored if a not in held)


def home_filters(home: Path) -> tuple[str, ...]:
    """The SBPL filters a profile denies `file-write*` over for HOME_NAMES under `home` and SYSTEM_NAMES: each folder
    and everything in it by its literal path and, when that differs, by its real path (a link elsewhere is held where
    launchd reads it); then every folder between home and a home name by literal (~/Library, ~/Library/Application
    Support), and every folder above a differing real path, so a rename can't move a held folder aside and a fresh one
    in. Paths go in as SBPL strings (`sbpl_string`), never into a regex."""
    from server.services.sandbox_profile import literal, subpath
    home = Path(os.path.abspath(home))
    held: list[str] = []
    above: list[str] = []
    for name, anchored in [*((home / n, True) for n in HOME_NAMES), *((Path(n), False) for n in SYSTEM_NAMES)]:
        resolved = Path(os.path.realpath(name))
        for spelling in dict.fromkeys((name, resolved)):
            if subpath(spelling) not in held:
                held.append(subpath(spelling))
        ancestors = [p for p in name.parents if anchored and home in p.parents]
        if resolved != name:
            ancestors += [p for p in resolved.parents if p != p.parent]
        # A link inside the folder (a dotfiles manager's plist, an old `ln -sfv`): launchd reads its target, so the
        # target is held too (#940 review 1), and the folders above it by literal, as for the folder's real path.
        # Always by literal: launchd loads only plist files there, and a link to a folder (~, /) held as a subpath
        # would close the whole tree, the work folder included (#940 review 2); the literal keeps the entry itself
        # from being renamed or replaced.
        for target in _linked_targets(resolved):
            spelling = literal(target)
            if spelling not in held:
                held.append(spelling)
            ancestors += [p for p in target.parents if p != p.parent]
        above += [literal(p) for p in ancestors if literal(p) not in above]
    return (*held, *above)


#: How many entries of one held folder `_linked_targets` reads; past it the rest are not looked at (a residual).
LINK_SCAN_LIMIT = 4096


def _linked_targets(folder: Path) -> list[Path]:
    """The real path of each link directly in `folder` (where launchd looks), a dangling one's included: a write
    through it lands at that path. A folder that can't be read gives none."""
    out: list[Path] = []
    try:
        with os.scandir(folder) as entries:
            for i, entry in enumerate(entries):
                if i >= LINK_SCAN_LIMIT:
                    break
                if entry.is_symlink():
                    target = Path(os.path.realpath(entry.path))
                    if target not in out:
                        out.append(target)
    except OSError:
        pass
    return out

_ALLOWED = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_*")


def _component(glob: str) -> str:
    """One component as an SBPL (POSIX extended) regex: a letter as its two cases, `.` as `[.]`, `*` as `[^/]*`."""
    if not glob or not set(glob) <= _ALLOWED:
        raise ValueError("a run-later name is letters, digits, '.', '-', '_' and '*'")
    out = []
    for ch in glob:
        if ch == "*":
            out.append("[^/]*")
        elif ch == ".":
            out.append("[.]")
        elif ch.isalpha():
            out.append(f"[{ch.upper()}{ch.lower()}]")
        else:
            out.append(ch)
    return "".join(out)


def _pattern_body(pattern: str) -> str:
    parts = pattern.split("/")
    below = parts[-1] == "**"
    if below:
        parts = parts[:-1]
    return "/".join(map(_component, parts)) + ("(/.*)?" if below else "")


def pattern_regex(pattern: str) -> str:
    """`pattern` at any depth of an absolute path."""
    return "^.*/" + _pattern_body(pattern) + "$"


def _fits(parts: tuple[str, ...], names: tuple[str, ...]) -> bool:
    if names[-1] == "**":
        names = names[:-1]
        if len(parts) < len(names):
            return False
    elif len(parts) != len(names):
        return False
    return all(fnmatch.fnmatchcase(part.casefold(), name.casefold()) for part, name in zip(parts, names))


def dependency_regex() -> str:
    """A path with a dependency folder as one of its folders (not as its last component)."""
    return "^.*/(" + "|".join(map(_component, DEPENDENCY_FOLDERS)) + ")/.*$"


#: HR-1b (review delta 2): a path below a `.git` folder's own `.git` folder, where the grant lifts nothing.
_NESTED_GIT = "^.*/" + _component(".git") + "/(.*/)?" + _component(".git") + "/.*$"


def git_config_filters() -> tuple[str, ...]:
    """HR-1b review delta 2: the GIT_CONFIG names as bare filters (the grant's link, flag and ACL denies)."""
    from server.services.sandbox_profile import regex
    return tuple(regex(pattern_regex(p)) for p in GIT_CONFIG)


def _parts(path) -> tuple[str, ...]:
    return tuple(p for p in PurePath(os.fspath(path)).parts if p not in ("/", ""))


_FOLDED_DEPENDENCIES = frozenset(name.casefold() for name in DEPENDENCY_FOLDERS)


def exempts(roots: Iterable) -> bool:
    """Whether a profile (or a check) for these roots exempts dependency folders: only when no root's path has one
    as a component, itself included. Callers pass real paths, as the kernel matches them."""
    return not any(part.casefold() in _FOLDED_DEPENDENCIES for root in roots for part in _parts(root))


def _exempted(parts: tuple[str, ...], root) -> bool:
    """A path with components `parts` is inside a dependency folder that `root` exempts (`family`'s rule)."""
    return (root is None or exempts([root])) and any(part.casefold() in _FOLDED_DEPENDENCIES for part in parts[:-1])


def in_dependency(path, root) -> bool:
    """`path` is a dependency folder that `root` exempts, or inside one."""
    return _exempted((*_parts(path), ""), root)


def family(path, root=None, *, aliased: bool = False) -> str | None:
    """The family of the first name `path` matches at any depth, or None. None inside a dependency folder too, unless
    `root` is given and its own path has one (`exempts`): the same rule as the kernel's for that root, which HR-2
    passes (the work folder, by its real path). Without `root` a dependency folder anywhere on the path exempts.
    `aliased` drops the exemptions, as `kernel_filters(aliased=True)` does (the dependency folders, and HR-1b's
    SAMPLE_HOOKS): HR-2a passes it when the write's path goes through a link at a held name (`held_link`)."""
    parts = _parts(path)
    if not aliased and _exempted(parts, root):
        return None
    for name, patterns in FAMILIES:
        for pattern in patterns:
            sample = not aliased and pattern in SAMPLE_HOOKS and _anywhere(parts, SAMPLE_HOOKS[pattern])
            if _anywhere(parts, pattern) and not sample:
                return name
    return None


def _anywhere(parts: tuple[str, ...], pattern: str) -> bool:
    names = tuple(pattern.split("/"))
    return any(_fits(parts[i:], names) for i in range(len(parts)))


def _at_hook_name(parts: tuple[str, ...]) -> bool:
    """HR-1b: the path is a hooks folder or a name in one (SAMPLE_HOOKS' folders), at any depth, case folded."""
    return any(_anywhere(parts, pattern) for pattern in SAMPLE_HOOKS)


def is_git_config(path) -> bool:
    """Whether `path` names one of the repository config files (GIT_CONFIG) at any depth, letter case folded: what
    the git_config grant lifts, and what git's refusal note offers it for (HR-1b)."""
    parts = _parts(path)
    return any(_anywhere(parts, pattern) for pattern in GIT_CONFIG)


def matches(path, root=None, *, aliased: bool = False) -> bool:
    """Whether a write to `path` (as given: HR-2 passes the resolved path and the path as read at each link on the
    way, and the work folder's real path as `root`) is a write into a file that runs later. The names only; the work
    folder's `core.hooksPath` target is `hooks_path`'s. `aliased`: as `family`'s."""
    return family(path, root, aliased=aliased) is not None


def held_link(path, root=None) -> bool:
    """HR-2a (#813 review 9 and 10, for the file tools): whether `path`, a link, is at a held name or a held folder
    name (`_below`, as `held_folders` judges the links it lists), where the kernel's walk would list it: not inside a
    dependency folder that `root` exempts, which the walk skips."""
    parts = _parts(path)
    return not _exempted(parts, root) and bool(_below(parts))


def is_ci_file(path) -> bool:
    """Whether `path` (relative to a repository, or absolute) names a CI file (CI_FILES) at any depth, letter case
    folded. For HR-2b's push card; nothing is refused by it."""
    parts = _parts(path)
    return any(_fits(parts[i:], tuple(pattern.split("/"))) for pattern in CI_FILES for i in range(len(parts)))


# ── core.hooksPath: read, never run ─────────────────────────────────────────

def _value(raw: str) -> str:
    """A git config value: comments (`#`, `;`) outside quotes end it, quotes are removed, escapes decoded, and
    surrounding white space trimmed (inner white space outside quotes kept, as git does closely enough here)."""
    out, quoted, i = [], False, 0
    while i < len(raw):
        ch = raw[i]
        if ch == '"':
            quoted = not quoted
        elif ch == "\\" and i + 1 < len(raw):
            i += 1
            out.append({"n": "\n", "t": "\t", "b": "\b"}.get(raw[i], raw[i]))
        elif ch in "#;" and not quoted:
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out).strip()


def _core_hooks_path(text: str) -> str | None:
    """The last `core.hooksPath` in one config file's text, or None. Sections and keys ignore case; a subsection
    (`[core "x"]`) is another section. Includes are not followed (not covered: Codex's corpus)."""
    section, found = "", None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            head, _, line = line[1:].partition("]")
            section = head.strip().lower()
            line = line.strip()
        if not line or line[0] in "#;" or section != "core":
            continue
        key, eq, raw = line.partition("=")
        if eq and key.strip().lower() == "hookspath":
            found = _value(raw)
    return found or None


def _is_folder(path: Path) -> bool:
    """`path` is a folder (a link followed). Only a missing one is False: any other error propagates, where
    `Path.is_dir` and `os.path.lexists` would read it as absent and the hold would drop out."""
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


_MAX_CONFIG = 1 << 20


def _read(path: Path) -> str | None:
    """A regular file's text, or None when it is missing. Opened without blocking and checked once open, so a
    FIFO or a device put where a config is expected can't stall the profile; that, and any other error, raises."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except (FileNotFoundError, NotADirectoryError):
        return None
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"not a regular file: {path}")
        return handle.read(_MAX_CONFIG).decode("utf-8", errors="surrogateescape")


def _config_files(top: Path, git: Path) -> list[Path] | None:
    """The config files git reads for the repository whose `.git` entry is `git`, in order (later wins), or None
    when it is not a repository Arslan can place. A `.git` file (a worktree) names its git folder, whose
    `commondir` names the shared one. Written for worktrees but not tested here: Codex's corpus has `.git` files."""
    if _is_folder(git):
        return [git / "config", git / "config.worktree"]
    try:
        line = (_read(git) or "").strip()
    except OSError:
        if not stat.S_ISREG(os.lstat(git).st_mode) and not os.path.islink(git):
            return None                                         # a FIFO or the like named .git: no repository
        raise
    if not line.startswith("gitdir:"):
        return None
    own = Path(os.path.expanduser(line.removeprefix("gitdir:").strip()))
    own = own if own.is_absolute() else top / own
    shared = (_read(own / "commondir") or "").strip()
    common = own / shared if shared else own
    return [common / "config", own / "config.worktree"]


def hooks_path(folder: Path) -> Path | None:
    """Where git runs hooks from for `folder`, when its repository's config sets `core.hooksPath`: the nearest
    `.git` at or above `folder`, read as text (git itself never runs). Relative values are taken from the
    repository's top, as git takes them for a work tree; `~` is the user's home. None when there's no repository
    or no setting. An error other than a missing file (permission, I/O) propagates, so no profile is built and the
    command doesn't start (as `command_sandbox._identity`)."""
    folder = Path(os.path.abspath(folder))
    for top in (folder, *folder.parents):
        git = top / ".git"
        try:
            os.lstat(git)
        except (FileNotFoundError, NotADirectoryError):
            continue
        found = None
        for config in _config_files(top, git) or ():
            text = _read(config)
            found = (_core_hooks_path(text) if text is not None else None) or found
        if found is None:
            return None
        target = Path(os.path.expanduser(found))
        return target if target.is_absolute() else top / target
    return None


def kernel_filters(folders: Iterable[Path], *, roots: Iterable[Path] = (),
                   aliased: bool = False, git_config_ok: bool = False,
                   walk_roots: Iterable[Path] = (), closed: Iterable[Path] = ()) -> list[tuple[str, ...]]:
    """The SBPL filters a profile denies `file-write*` over, one tuple per family in FAMILIES' order, then one for
    the `core.hooksPath` targets of `folders` (the work folder, or an MCP server's granted folders) when any is
    set: the folder by its real path and by its name in its real parent, so a link there can't be swapped.
    Each name is wrapped to exempt dependency folders only when `exempts` holds for the real paths of `folders`
    and `roots` (an MCP server's own folder) and not `aliased` (#813 review 9: the walk found a held name that links
    out of its folder, or couldn't finish); otherwise it is the bare regex. HR-1b: a hooks name exempts SAMPLE_HOOKS
    unless `aliased`; `git_config_ok` lifts GIT_CONFIG only in `folders` (not in
    a held dependency folder nor below a nested `.git`, nor in a private or closed folder inside them
    (`private_folders` of `closed`), which `git_config_lift.lifted` doesn't look in either, #1267 review 5; at a
    link's target it stays held). Built from constants.
    SBX-10: `walk_roots` (a sub-session's commander's workspace) count for the exemption and have their hooksPath
    targets held, but lift nothing: the git_config lift stays in `folders`."""
    from server.services.sandbox_profile import real, regex, subpath
    folders, walk_roots = list(folders), list(walk_roots)
    unless = ([f"(require-not {regex(dependency_regex())})"]
              if _exempt([*folders, *walk_roots], roots) and not aliased else [])
    outside = " ".join(f"(require-not {subpath(real(Path(os.path.abspath(f))))})" for f in folders)
    unwalked = [f"(require-all {outside})", regex(_NESTED_GIT)] + ([] if unless else [regex(dependency_regex())])
    if git_config_ok:
        unwalked += [subpath(p) for p in inside_private(folders, closed)]

    def name(pattern: str) -> str:
        sample = ([f"(require-not {regex(pattern_regex(SAMPLE_HOOKS[pattern]))})"]
                  if pattern in SAMPLE_HOOKS and not aliased else [])
        lifted = [f"(require-any {' '.join(unwalked)})"] if git_config_ok and pattern in GIT_CONFIG and folders else []
        parts = [regex(pattern_regex(pattern)), *sample, *lifted, *unless]
        return parts[0] if len(parts) == 1 else f"(require-all {' '.join(parts)})"
    out = [tuple(name(p) for p in patterns) for _, patterns in FAMILIES]
    targets: list[str] = []
    for folder in [*folders, *walk_roots]:
        target = hooks_path(folder)
        if target is None:
            continue
        lexical = Path(os.path.abspath(target))
        for spelling in (real(lexical), real(lexical.parent) / lexical.name):
            if subpath(spelling) not in targets:
                targets.append(subpath(spelling))
    if targets:
        out.append(tuple(targets))
    return out


def inside_private(folders: Iterable[Path], closed: Iterable[Path] = ()) -> list[Path]:
    """#1267 reviews 5 and 6: the private and closed folders (`private_folders`) strictly inside one of `folders`, by
    real path: the ones `git_config_lift.lifted` doesn't look in. Under the git_config grant the profile keeps the
    config names held in them and holds each in place (`command_sandbox`), so it can't be renamed out from under that."""
    from server.services.sandbox_profile import real
    reals = [real(Path(os.path.abspath(f))) for f in folders]
    return [p for p in private_folders(closed) if any(f in p.parents for f in reals)]


def _exempt(folders: Iterable[Path], roots: Iterable[Path]) -> bool:
    from server.services.sandbox_profile import real
    return exempts(real(Path(os.path.abspath(p))) for p in (*folders, *roots))


def _filter(pattern: str, exempt: bool) -> str:
    """One regex filter, wrapped to leave dependency folders out when `exempt`."""
    from server.services.sandbox_profile import regex
    if not exempt:
        return regex(pattern)
    return f"(require-all {regex(pattern)} (require-not {regex(dependency_regex())}))"


# ── the ancestor hold (#813 review 6, ⓪Plan's option B) ─────────────────────
#
# The names above match by path. A command could rename a folder above one (`.git`, `.git/hooks`, `.vscode`, a
# submodule's `.git/modules`), write inside it under the new name, where no regex sees a held path, and rename it
# back. So the profiles also deny `file-write*` as a literal on every existing folder that is a held folder
# (`HELD_FOLDERS`) and on every folder above it up to the root (`command_sandbox.held_ancestors`, SBX-5a's
# mechanism): a literal holds that one folder in place (rename, removal, mode) while files inside are created,
# written and removed as before. The files themselves are the regexes' (writes), never literals here.
#
# A held folder that doesn't exist yet needs nothing, by design: `git init`, `git clone` and a first `.vscode` are
# made by mkdir. The residual is a folder prepared elsewhere, outside every held name, and renamed into a fresh place
# (SECURITY.md); git's consumer-view check is HR-1b's.

def _held_folder_tree() -> dict[str, dict]:
    """The held folders as a tree of case-folded names: each pattern's leading components that are plain names (up to
    its first `*`), the last component left out unless the pattern ends in `**` (then that folder is one).
    {".git": {"hooks": {}, "worktrees": {}, "modules": {}}, ".vscode": {}, ...}"""
    tree: dict[str, dict] = {}
    for _, patterns in FAMILIES:
        for pattern in patterns:
            parts = pattern.split("/")
            parts = parts[:-1]                      # a file, or the `**` after a folder that is held itself
            node = tree
            for part in parts:
                if "*" in part:
                    break                           # renaming a `*` component keeps the path matching
                node = node.setdefault(part.casefold(), {})
    return tree


HELD_FOLDERS = _held_folder_tree()

#: #1267 review 6: each submodule's git folder one name under `.git/modules`, held in place as a held folder is: by the
#: walk (`inside_held`), and by name when the walk is incomplete (`folder_filters`), where a new one then can't be made.
HELD_SUBMODULE = ".git/modules/*"

#: The walk's caps (#813 review 6). Past any of them, or on a folder it can't list, the walk is incomplete and the
#: profile holds the held folders by name instead (`folder_filters`): closed and constant in size, at the cost of
#: making a new one (a `.git`, a first `.vscode`) in that run. Measured on APFS tmp trees, warm (2026-11-11): the walk
#: takes about 10 ms for 5,000 entries and 90 ms for 49,500 (4,500 folders), where the whole commands profile took
#: about 110 ms.
WALK_ENTRIES = 50_000
WALK_DEPTH = 32
#: #813 review 7: every held folder found, and every folder above it, becomes a literal in the profile, which went to
#: `sandbox-exec -p` on the command line (ARG_MAX is 1 MiB on macOS, the environment included; a file since review 11)
#: and is built for every command. Uncapped, 2,000 small repositories took 23 s to build and the command couldn't
#: start at all (E2BIG, a 1.2 MB profile). So the walk also stops after `WALK_HELD` held folders, and after
#: `WALK_HELD_BYTES` of literals for them and the folders above them inside the walk (the count alone doesn't bound
#: that: 256 folders each 32 deep under long names could still pass ARG_MAX). Either keeps the profile well under the
#: limit: measured at the cap with 2,000 repositories in a pytest tmp folder, the commands profile is about 73 KB
#: (19 KB with none) and builds in about 0.03 s; the byte cap bounds the held literals to 128 KiB whatever the layout.
WALK_HELD = 256
WALK_HELD_BYTES = 128 * 1024
#: #813 review 11: links at held names and held folder names have their own cap, outside the two above: every one the
#: walk sees has its target held (`link_filters`, and the target and the folders above it in place) whatever the
#: held-folder cap did, since the by-name fallback can't name a target with an ordinary name. Only links at held names
#: count (a pnpm node_modules full of ordinary links doesn't). Past this cap no profile is built (`TooManyLinks`): the
#: command or the server doesn't start in the sandbox. The profile goes to sandbox-exec as a file (`-f`), so ARG_MAX
#: no longer bounds it; what bounds it is sandbox-exec's own compiler, which this cap stays inside. Measured on macOS
#: 26.6.2 (2026-11-11, `.vscode -> vsc` links in a pytest tmp folder, the commands profile): Python builds the profile
#: in ~0.2 s for 200 links and ~0.9 s for 1,000, but sandbox-exec's start (its compile) grows with the square of it:
#: 0.02 s with none, 0.09 s for 50, 1.0 s for 200, 4.8 s for 400, 10 s for 600, and at 800 it refuses the profile
#: ("data object length 65588 exceeds maximum (65535)"); at 4,096 it ran 4 min and aborted. ⓪Plan ruled 4,096 on the
#: build alone; 256 keeps the start near 1.5 s (#813 review 11, for ⓪Plan to confirm).
WALK_LINKS = 256


class TooManyLinks(RuntimeError):
    """#813 review 11: the walk saw more than `WALK_LINKS` links at held names: fail closed, no profile."""

    def __init__(self, limit: int):
        super().__init__(f"the folder has more than {limit:,} links at names of files that make something run later; "
                         "too many to hold, so nothing starts in the sandbox there")
        self.limit = limit


#: #813 review 8: the home folders macOS's privacy controls (TCC) protect. Listing one can raise a privacy prompt, so
#: the walk never lists them, nor the folders the user keeps closed (`private_folders`); their contents are held by
#: name instead (`private_filters`).
PRIVATE_HOME_FOLDERS = ("Desktop", "Documents", "Downloads", "Library", "Pictures", "Movies", "Music")


def private_folders(closed: Iterable[Path] = ()) -> list[Path]:
    """The folders the walk never lists, by real path (`~` may itself be a link): the user's closed folders and
    `PRIVATE_HOME_FOLDERS` in the home folder. Whether they exist is not checked here."""
    from server.services.sandbox_profile import real
    home = Path.home()
    out = [real(Path(os.path.abspath(os.path.expanduser(str(p))))) for p in closed]
    out += [real(home / name) for name in PRIVATE_HOME_FOLDERS]
    return list(dict.fromkeys(out))


def _identities(folders: Iterable[Path]) -> set[tuple[int, int]]:
    """`(st_dev, st_ino)` of each folder that exists (the folder's own metadata: reading it lists nothing). A
    folder whose metadata can't be read is left out: nothing reaches it through the walk's listing either way."""
    out = set()
    for folder in folders:
        try:
            st = os.stat(folder)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            out.add((st.st_dev, st.st_ino))
    return out


@dataclass(frozen=True)
class HeldWalk:
    folders: tuple[Path, ...]       # the held folders found, by real path, each after the ones above it
    complete: bool                  # False: a cap was reached or a folder couldn't be listed
    #: #813 review 8: the private folders (`private_folders`) the walk met inside a walked folder and didn't list,
    #: by real path; the profiles hold the held folders inside them by name (`private_filters`).
    skipped: tuple[Path, ...] = ()
    #: #813 review 9: the held names and held folder names the walk listed that are links whose real path leaves the
    #: folder the link is in (`aliases`, by their own path). #813 review 10: the real paths of every held name and
    #: held folder name the walk listed as a link, wherever they are (`targets`, each once, held in place), and the
    #: filters that hold the held names at them (`link_filters`: the profiles deny `file-write*` over them).
    aliases: tuple[Path, ...] = ()
    targets: tuple[Path, ...] = ()
    link_filters: tuple[str, ...] = ()
    #: HR-2a: each of those links as (the path a consumer reads it by, its real path), in the walk's order: the file
    #: tools map a write at or below the real path back through the link and test that with `matches`, the Python
    #: form of `link_filters` (workspace_paths._refuse_run_later).
    links: tuple[tuple[Path, Path], ...] = ()


class _Incomplete(Exception):
    pass


def _listing(folder: Path, budget: list[int]) -> list[os.DirEntry]:
    """The folder's entries, counted against `budget`. A folder gone since it was seen lists as empty; any other
    error, or the budget running out, ends the walk incomplete."""
    entries = []
    try:
        with os.scandir(folder) as found:
            for entry in found:
                budget[0] -= 1
                if budget[0] < 0:
                    raise _Incomplete
                entries.append(entry)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        raise _Incomplete from None
    return entries


def _is_folder_entry(entry: os.DirEntry) -> bool:
    """A folder itself, links not followed (a link's target is matched by its real path already)."""
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        raise _Incomplete from None


#: What `(literal "…")` and the space before it add to a path in the profile.
_LITERAL_BYTES = len('(literal "")') + 1


def held_folders(folders: Iterable[Path], *, roots: Iterable[Path] = (), closed: Iterable[Path] = (),
                 max_entries: int | None = None, max_depth: int | None = None, max_held: int | None = None,
                 max_held_bytes: int | None = None, max_links: int | None = None,
                 walk_roots: Iterable[Path] = ()) -> HeldWalk:
    """The existing held folders under `folders` (the work folder, or an MCP server's granted folders and its own),
    found by a bounded walk of real paths (caps `WALK_ENTRIES`, `WALK_DEPTH`, `WALK_HELD` and `WALK_HELD_BYTES`
    unless given). Links aren't followed. Dependency folders are skipped when `exempts` holds for `folders` and
    `roots`, as `kernel_filters` exempts them; otherwise they are walked too. A held folder with held folders of its
    own (`.git`) is searched for those only, never walked (git's objects).

    #813 review 8: a private folder (`private_folders(closed)`: the closed ones and the TCC home folders) met below
    a walked folder is never listed, nor anything under it; it is returned in `skipped`. It is recognised by its
    `(st_dev, st_ino)`, so a spelling in another case or Unicode form is the same folder. A walked folder that is one
    of them or lies inside one (a work folder in ~/Documents) is walked: Arslan works there already.

    #813 review 9: a held name or held folder name the walk lists as a link (from the listing's type: one call more,
    `realpath`, only for those) is an alias when its real path leaves the folder it is in; it is returned in
    `aliases`. A held folder with no held folders of its own (`.git/hooks`) is listed for its links too.

    #813 review 10: every such link, alias or not (`.vscode -> vsc`, `.envrc -> envrc.real`, a repository can check
    one out), has its real path in `targets` and the held names at that path in `link_filters` (`link_filters`); a
    target that is a folder is listed for links at held names as the consumer sees them through it (`through`), its
    entries counted as the walk's, except inside a private folder no walked folder lies in.

    #813 review 11: links are outside the held-folder caps (`WALK_HELD`, `WALK_HELD_BYTES`). Past those the walk goes
    on, keeping no further held folder (they are held by name: `complete` is False) but every link it sees at a held
    name, with its target and filters; only the entry and depth caps, or a folder it can't list, end it. Those links
    have their own cap, `max_links` (`WALK_LINKS`), past which `TooManyLinks` is raised: no profile, closed.

    SBX-10 review delta 1: `walk_roots` (a sub-session's commander's workspace) are walked after `folders`, each from
    its own root, skipping the folders of `folders` (by spelling or `(st_dev, st_ino)`): those were walked first, each
    with the full depth budget from its own root, as before SBX-10, so a link deep in the sub-session's folder isn't
    lost to the depth counted from the commander's root, nor walked twice. One walk, so every cap counts over both.
    A walk root at or inside one of `folders` adds nothing. A folder a link leads to is listed once for each set of
    held names the consumer reads in it (`_below` of the link's path), not once in all: two families' aliases of one
    folder (`.vscode -> shared`, `.claude -> shared`) each have their names mapped through it.

    S4b-0 (#881 review 2): one of `folders` inside another is still its own start, with its own depth budget, and the
    enclosing one skips it the same way (the work folder inside an allowed folder)."""
    from server.services.sandbox_profile import real
    max_entries = WALK_ENTRIES if max_entries is None else max_entries
    max_depth = WALK_DEPTH if max_depth is None else max_depth
    max_held = WALK_HELD if max_held is None else max_held
    max_held_bytes = WALK_HELD_BYTES if max_held_bytes is None else max_held_bytes
    max_links = WALK_LINKS if max_links is None else max_links
    folders = [real(Path(os.path.abspath(p))) for p in folders]
    outer = [real(Path(os.path.abspath(p))) for p in walk_roots]
    skip = _exempt([*folders, *outer], roots)
    private_list = private_folders(closed)
    private_paths = set(map(str, private_list))
    private = _identities(private_list)
    private_inodes = {ino for _, ino in private}
    skipped: list[Path] = []
    # S4b-0 (#881 review 2): each of `folders` is its own start with the full depth budget, one inside another too (the
    # work folder inside an allowed folder); the enclosing one skips it, as the walk roots skip them all.
    inner = list(dict.fromkeys(folders))
    nested = any(o != f and o in f.parents for f in inner for o in inner)
    # SBX-10 review delta 1: the walk roots after `folders`' own, none at or inside one of those.
    outer = [w for w in dict.fromkeys(outer) if not any(o != w and o in w.parents for o in outer)
             and not any(s == w or s in w.parents for s in inner)]
    starts = [*inner, *outer]
    inner_paths = set(map(str, inner)) if outer or nested else set()
    inner_ids = _identities(inner) if outer or nested else set()
    inner_inodes = {ino for _, ino in inner_ids}
    budget = [max_entries]
    found: list[Path] = []
    aliases: list[Path] = []
    targets: list[Path] = []
    filters: list[str] = []
    seen: list[tuple[Path, Path]] = []
    through_seen: set[tuple[Path, tuple]] = set()   # (a folder, the held names read in it): review delta 1 (c)
    counted: set[Path] = set(starts)          # the folders whose literal is counted (the starts: by the caller)
    held_bytes = [0]
    full = [False]                            # #813 review 11: a held-folder cap was reached; the walk goes on
    links = [0]

    def keep(path: Path) -> None:
        """`path` is a held folder: count it and the folders above it in the walk (each once) against the held-folder
        caps. Past either it isn't kept, nor is any later one (`full`), and the walk goes on for links."""
        if full[0] or len(found) >= max_held:
            full[0] = True
            return
        added = 0
        for folder in (path, *path.parents):
            if folder in counted:
                break                         # it, and every folder above it, is counted already
            added += len(os.fsencode(folder)) + _LITERAL_BYTES
        if held_bytes[0] + added > max_held_bytes:
            full[0] = True
            return
        for folder in (path, *path.parents):
            if folder in counted:
                break
            counted.add(folder)
        held_bytes[0] += added
        found.append(path)

    def alias(entry: os.DirEntry, folder: Path, seen_as: Path | None = None) -> None:
        """`entry` is a link. When a held name lies at it or below it (`_below`: it is a held name or a held folder
        name, at any depth, `*` components included; by `seen_as`, the path a consumer reads it by, when the walk
        reached `folder` through a link), #813 review 10: its real path is held in place, as a held folder
        (`targets`, for `held_ancestors(kept=...)`), the held names at that path are denied (`link_filters`), and a
        folder there is listed for further links (`through`). #813 review 9: when that real path leaves `folder`,
        it is an alias too: the profile drops the dependency exemption. #813 review 11: counted against `max_links`
        only, never the held-folder caps; past it, `TooManyLinks`."""
        path = folder / entry.name
        seen_as = seen_as or path
        below = _below(_parts(seen_as))
        if not below:
            return
        links[0] += 1
        if links[0] > max_links:
            raise TooManyLinks(max_links)
        if links[0] > max_links:
            raise TooManyLinks(max_links)
        target = Path(os.path.realpath(path))
        targets.append(target)
        seen.append((seen_as, target))
        filters.extend(link_filters(target, below))
        # HR-1b (⓪Plan): a link at a hook name (or the hooks folder) is an alias wherever it points (no sample exemption).
        if target.parent != folder or _at_hook_name(_parts(seen_as)):
            aliases.append(path)
        try:
            listed = _is_folder(target)
        except OSError:                         # a loop, a folder it can't read: not mapped, so closed
            raise _Incomplete from None
        if listed:
            through(target, seen_as)

    def through(folder: Path, seen_as: Path) -> None:
        """#813 review 10: `folder`, the real path of a link a consumer reads as `seen_as`, listed for the links in it
        at held names by that path (`.claude -> c`, `c/settings.local.json -> ../x.json`): the folders on the way to
        a held name are listed too, a held folder (`**`) for its own entries only, as `inside_held` lists
        `.git/hooks`. Each folder once for each set of held names read in it (SBX-10 review delta 1: another family's
        alias of the same folder maps its own names; a link loop reads the same set again and stops); never one the
        walk doesn't list (`private_folders`)."""
        below = _below(_parts(seen_as))
        if (folder, below) in through_seen or not listable(folder):
            return
        through_seen.add((folder, below))
        further = any(rest for rest, _ in below)
        for entry in _listing(folder, budget):
            if _is_link_entry(entry):
                alias(entry, folder, seen_as / entry.name)
            elif further and _is_folder_entry(entry) and _below(_parts(seen_as / entry.name)):
                through(folder / entry.name, seen_as / entry.name)
            else:
                hard_linked(entry, seen_as / entry.name)

    def hard_linked(entry: os.DirEntry, seen_as: Path) -> None:
        """HR-1b review delta 2: a file at a hook name with another name (a hard-linked sample) is an alias too."""
        if not _at_hook_name(_parts(seen_as)):
            return
        try:
            st = entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            return
        except OSError:
            raise _Incomplete from None
        if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
            aliases.append(Path(entry.path))

    #: The private folders no walked folder lies at or inside (Arslan works in those), as strings: `listable`'s test,
    #: by prefix (#813 review 11: `Path.parents` per link was most of a large walk's time).
    unlisted = [str(p) for p in private_list if not any(s == p or p in s.parents for s in starts)]

    def listable(folder: Path) -> bool:
        """Not inside a private folder, unless a walked folder lies at or inside that one (Arslan works there)."""
        text = str(folder)
        return not any(text == p or text.startswith(p.rstrip("/") + "/") for p in unlisted)

    def inside_held(folder: Path, tree: dict) -> None:
        for entry in _listing(folder, budget):
            if _is_link_entry(entry):
                alias(entry, folder)
                continue
            sub = tree.get(entry.name.casefold())
            if sub is not None and _is_folder_entry(entry):
                keep(folder / entry.name)
                inside_held(folder / entry.name, sub)       # an empty `sub` too (.git/hooks): for its links
            elif sub is None and _is_folder_entry(entry) and _below(_parts(folder / entry.name)):
                # HR-1b: a folder behind a `*` (`.git/modules/<name>`), listed for links at its hook names, as `through`.
                # #1267 review 6: a submodule's git folder is held in place too, as Claude Code's sandbox holds the
                # folders above each name it protects: renaming it away, writing its hooks or config under the new
                # name and renaming it back would otherwise go unseen. Not a linked worktree's (`git worktree remove`).
                if folder.name.casefold() == "modules":
                    keep(folder / entry.name)
                through(folder / entry.name, folder / entry.name)
            else:
                hard_linked(entry, folder / entry.name)

    stack = [(start, 0) for start in reversed(starts)]
    try:
        while stack:
            folder, depth = stack.pop()
            for entry in _listing(folder, budget):
                if _is_link_entry(entry):
                    alias(entry, folder)
                    continue
                if not _is_folder_entry(entry):
                    continue
                name = entry.name.casefold()
                if skip and name in _FOLDED_DEPENDENCIES:
                    continue
                path = folder / entry.name
                if inner_paths and _is_private(entry, path, inner_ids, inner_inodes, inner_paths):
                    continue                  # SBX-10 review delta 1: walked from its own root already
                if _is_private(entry, path, private, private_inodes, private_paths):
                    skipped.append(path)
                    continue
                tree = HELD_FOLDERS.get(name)
                if tree is not None:
                    keep(path)
                    if tree:
                        inside_held(path, tree)
                        continue
                if depth + 1 > max_depth:
                    raise _Incomplete
                stack.append((path, depth + 1))
    except _Incomplete:
        complete = False
    else:
        complete = not full[0]
    return HeldWalk(tuple(dict.fromkeys(found)), complete, tuple(dict.fromkeys(skipped)),
                    tuple(dict.fromkeys(aliases)), tuple(dict.fromkeys(targets)), tuple(dict.fromkeys(filters)),
                    tuple(dict.fromkeys(seen)))


def _is_link_entry(entry: os.DirEntry) -> bool:
    """A link, from the listing's own type (no further call where the file system reports it)."""
    try:
        return entry.is_symlink()
    except OSError:
        raise _Incomplete from None


#: FAMILIES' patterns as (components, whether everything below them is held): `.husky/**` is ((".husky",), True).
_SPLIT: tuple[tuple[tuple[str, ...], bool], ...] = tuple(
    (tuple(p.split("/")[:-1]), True) if p.endswith("/**") else (tuple(p.split("/")), False)
    for _, patterns in FAMILIES for p in patterns)

#: Each pattern's first component, case-folded, as one regex (`_below`'s quick test).
_FIRST_COMPONENT = re.compile("|".join(sorted({fnmatch.translate(fixed[0].casefold()) for fixed, _ in _SPLIT})))


def _matcher(name: str):
    """A test of one case-folded component against a pattern component: equality for a plain name, else its glob."""
    name = name.casefold()
    if not any(ch in name for ch in "*?["):
        return name.__eq__
    return lambda part, pattern=re.compile(fnmatch.translate(name)): pattern.match(part) is not None


_SPLIT_MATCHERS = tuple(tuple(map(_matcher, fixed)) for fixed, _ in _SPLIT)


def _below(parts: tuple[str, ...]) -> tuple[tuple[tuple[str, ...], bool], ...]:
    """#813 review 10: the held names at and below a path with components `parts`, by the patterns' own components,
    relative to it: `((), False)` is the path itself (a held file), `((), True)` the path and everything below it,
    `(("tasks.json",), False)` that name in it, `(("hooks",), True)` that folder and everything below it,
    `(("modules", "*", "config"), False)` a `*` component on the way. Empty: no held name at or below it.
    For `.vscode` that is its four files; for `.git` its hooks, configs, worktrees' and modules' ones.
    #813 review 11: every match needs a component of `parts` to match some pattern's first component, so a path with
    none (a pnpm node_modules' links) is answered by one regex per component; the rest compares case-folded components
    with each pattern's compiled ones (`_SPLIT_MATCHERS`), the same test as `fnmatchcase` on folded names."""
    folded = tuple(part.casefold() for part in parts)
    if not any(_FIRST_COMPONENT.match(part) for part in folded):
        return ()
    out: list[tuple[tuple[str, ...], bool]] = []
    n = len(folded)
    for (fixed, below), matchers in zip(_SPLIT, _SPLIT_MATCHERS):
        width = len(matchers)
        if below and any(all(m(folded[i + j]) for j, m in enumerate(matchers)) for i in range(n - width + 1)):
            out.append(((), True))             # at or below a `**` folder: everything below the path is held
            continue
        for k in range(1, min(width, n) + 1):     # the path is the pattern's k-th component
            if all(m(part) for part, m in zip(folded[n - k:], matchers)):
                out.append((fixed[k:], below))
    return tuple(dict.fromkeys(out))


#: A component in a regex: a run of characters but `/`.
_ANY_COMPONENT = "/[^/]+"


def link_filters(target: Path, below: Iterable[tuple[tuple[str, ...], bool]]) -> tuple[str, ...]:
    """#813 review 10: the filters that hold, at `target` (the real path of a link at a held name or held folder
    name), the held names `below` (`_below`) the link: what a consumer reads through the link, whatever `target` is
    named and wherever it is. A fixed name as a `literal` (a file) or a `subpath` (`**`), each by its real path and by
    its spelling under `target` when another link in there leads elsewhere; a name with a `*` component as
    `(require-all (subpath <folder>) (regex …))`, the folder before its first `*` by its real path, and the regex
    built from the pattern's components with that folder's depth counted in `[^/]+` components (never its path), so
    it holds that name exactly under that folder and nothing deeper (`.claude -> c`: `c/settings.json`, not
    `c/x/settings.json`; past `MAX_REGEX`, any depth below the folder: closed, not open); that folder itself as a
    literal too, so it stays in place or, missing, isn't made. And, for a path in there that doesn't exist (a broken
    link's target, a name not made yet), its first missing component as a literal: nothing can be made there, a link
    included, that would carry the name elsewhere. Paths go in as SBPL strings (`sbpl_string`), never into a regex."""
    from server.services.sandbox_profile import literal, regex, reported, subpath
    out: list[str] = []
    for rest, everything in below:
        fixed = tuple(itertools.takewhile(lambda part: "*" not in part, rest))
        wild = rest[len(fixed):]
        lexical = target.joinpath(*fixed)
        anchor = reported(_real_below(target, fixed))           # as `subpath` writes it, since its depth is counted
        spellings = tuple(dict.fromkeys((anchor, lexical)))
        if not wild:
            out += [subpath(s) if everything else literal(s) for s in spellings]
        else:
            body = "/".join(map(_component, wild)) + ("(/.*)?" if everything else "")
            counted = "^" + _ANY_COMPONENT * len(_parts(anchor)) + "/" + body + "$"
            pattern = counted if len(counted) <= MAX_REGEX else "^.*/" + body + "$"
            out += [f"(require-all {subpath(anchor)} {regex(pattern)})", *map(literal, spellings)]
        missing = _first_missing(anchor)
        if missing is not None:
            out.append(literal(missing))
    return tuple(dict.fromkeys(out))


def _real_below(target: Path, fixed: tuple[str, ...]) -> Path:
    """`realpath(target/fixed...)` for `target`, a real path already (#813 review 11: one `lstat` per component
    instead of `realpath`'s walk from the root, which was much of a large walk's time). Only when a component is a link
    does it take `realpath`; a missing one ends it, as `realpath` keeps the rest as written."""
    path = target
    for name in fixed:
        path = path / name
        try:
            info = os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return target.joinpath(*fixed)
        if stat.S_ISLNK(info.st_mode):
            return Path(os.path.realpath(target.joinpath(*fixed)))
    return path


def _first_missing(path: Path) -> Path | None:
    """The first component of `path`, from the top, that doesn't exist (a link counts as existing), or None."""
    if os.path.lexists(path):
        return None
    while not os.path.lexists(path.parent) and path.parent != path:
        path = path.parent
    return path


def _is_private(entry: os.DirEntry, path: Path, private: set[tuple[int, int]], inodes: set[int],
                paths: set[str]) -> bool:
    """`entry` (a folder) is a private folder: by its real path's spelling, or by `(st_dev, st_ino)` (the inode from
    the listing, the device read only when the inode is one of theirs)."""
    if str(path) in paths:
        return True
    try:
        if entry.inode() not in inodes:
            return False
        st = entry.stat(follow_symlinks=False)
    except OSError:
        raise _Incomplete from None
    return (st.st_dev, st.st_ino) in private


def _chains(tree: dict, above: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    out = []
    for name, sub in tree.items():
        out.append((*above, name))
        out.extend(_chains(sub, (*above, name)))
    return out


#: What `folder_filters` holds, and `held_by_name` tells: every held folder, as a pattern of FAMILIES' form.
HELD_FOLDER_NAMES: tuple[str, ...] = (*map("/".join, _chains(HELD_FOLDERS)), HELD_SUBMODULE)


def folder_filters(folders: Iterable[Path], *, roots: Iterable[Path] = (), aliased: bool = False) -> tuple[str, ...]:
    """The fallback when the walk is incomplete: every held folder held by its name at any depth (the folder itself,
    not what's inside), with the same dependency exemption as `kernel_filters` (none when `aliased`). Making one is
    then refused too."""
    exempt = _exempt(list(folders), roots) and not aliased
    return tuple(_filter(pattern_regex(name), exempt) for name in HELD_FOLDER_NAMES)


def held_by_name(path) -> bool:
    """Whether `path` is one of the names `folder_filters(aliased=True)` holds: its Python form (`move_to_trash`)."""
    return any(_anywhere(_parts(path), name) for name in HELD_FOLDER_NAMES)


def held_name_regex() -> str:
    """Every held folder by its name at any depth, as one regex (the alternation of `folder_filters`' names)."""
    return "^.*/(" + "|".join("/".join(map(_component, chain)) for chain in _chains(HELD_FOLDERS)) + ")$"


#: sandbox-exec refuses a string past about 1,000 bytes ("Error reading string", measured on macOS 26.6.2: 1,005
#: read, 1,032 not), so a regex here stays under this.
MAX_REGEX = 960


def held_path_regexes() -> tuple[str, ...]:
    """Every held folder by its name (`held_name_regex`) and every held name (FAMILIES, one regex per family) at any
    depth: the regexes that, together, match a held path."""
    out = (held_name_regex(),
           *("^.*/(" + "|".join(map(_pattern_body, patterns)) + ")$" for _, patterns in FAMILIES))
    if max(map(len, out)) > MAX_REGEX:
        raise ValueError("a held-path regex is past what sandbox-exec reads")
    return out


def symlink_filters() -> tuple[str, ...]:
    """#813 review 9, part 2: a link made at a held name or a held folder name, anywhere (a dependency folder too), by
    `symlink` or by renaming a link made elsewhere onto it, which profiles deny `file-write-create` over. An ordinary
    file or folder of those names is another vnode type and stays as it was (measured on macOS 26.6.2)."""
    from server.services.sandbox_profile import regex
    return tuple(f"(require-all (vnode-type SYMLINK) {regex(r)})" for r in held_path_regexes())


def private_filters(skipped: Iterable[Path]) -> tuple[str, ...]:
    """#813 review 8: the by-name hold inside the private folders the walk didn't list (`HeldWalk.skipped`):
    `(require-all (subpath <folder>) <regex>)` for each of `held_path_regexes`. The path goes into a `subpath` string
    literal, never into the regex. Making a held folder in there is refused too; elsewhere in the walked folders it is
    not. #813 review 9: with no dependency exemption, the held names in there too: the walk can't see an alias there."""
    from server.services.sandbox_profile import regex, subpath
    return tuple(f"(require-all {subpath(folder)} {regex(r)})"
                 for folder in dict.fromkeys(skipped) for r in held_path_regexes())
