"""HR-1b (v0.1.66, #1266 row 12, #1267): before a command under the git_config card, whether the card's lift may apply
to this run.

The lift is by path: `run_later.kernel_filters(git_config_ok=True)` lets the command write each repository config name
(`run_later.GIT_CONFIG`: `.git/config`, `.git/config.worktree`, `.git/worktrees/*/config.worktree`,
`.git/modules/*/config` and `config.worktree`, any letter case) inside the work folder, except below a nested `.git`,
in a dependency folder, and in a private or closed folder (#1267 review 5; the profile keeps those held and in place,
but not the folders in them: a repository moved out of one in the command is lifted unchecked, a named residual,
review 7). A config there that is a link, or that has a second name (a hard link, made outside before the command; the
profile refuses a new one), would let a write through that name land in the other one, outside the work folder too. So
the run is held, as without the card, and the step says why. This is what main's `git_config_guard.Linked` did.

`lifted` enumerates exactly the files that lift reaches, independent of what looks like a repository: every folder of
the work folder is walked (no link followed, no dependency folder, no private or closed folder, where the profile holds
the configs anyway), and at each `.git` folder its config names are looked up as the kernel matches them. A walk that
can't finish (more than MAX_FOLDERS folders, a submodule's and worktree's folders included, or a folder it can't
list) holds the run too, as main's did. A folder at a config name (a submodule whose name ends in `config`) is no
config: the lift reaches nothing inside it, as main's guard skipped it (#1267 review 6).
"""
from __future__ import annotations

import os
import re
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


def _count(opened: list[int]) -> None:
    opened[0] += 1
    if opened[0] > MAX_FOLDERS:
        raise Unfinished(f"more than {MAX_FOLDERS} folders")


def _git_dir_configs(git: Path, opened: list[int]) -> list[Path]:
    """The names the lift reaches inside one `.git` folder, folded as APFS folds them (main's `_git_dir_configs`):
    its `config` and `config.worktree`, `worktrees/<id>/config.worktree` and `modules/<name>/config`. Whatever is
    there by that name is returned (a file, a link, a folder), whatever else the folders hold."""
    out: list[Path] = []
    for entry in _entries(git):
        name = entry.name.casefold()
        if name in ("config", "config.worktree"):
            out.append(Path(entry.path))
        elif name in ("worktrees", "modules") and _dir(entry):
            # #1267 review 7: a submodule's config.worktree too (git reads it once sparse-checkout sets
            # extensions.worktreeConfig), as the kernel names it.
            want = ("config.worktree",) if name == "worktrees" else ("config", "config.worktree")
            _count(opened)
            for each in _entries(Path(entry.path)):
                if _dir(each):
                    _count(opened)
                    out.extend(Path(inner.path) for inner in _entries(Path(each.path))
                               if inner.name.casefold() in want)
    return out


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
    if stat.S_ISDIR(st.st_mode):
        return False                # #1267 review 6: a folder at a config name holds no config the lift reaches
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


# ── whose yes a command runs under (v0.1.69) ─────────────────────────────────────────────────────────────────────────
#
# A yes on the card is to one name, `git` or another program's, and covers the lines where that program is the only one
# that counts. The name says which program the user let do it, not what the program then runs (SECURITY.md).

GIT = "git"
#: Programs that only read and start nothing, whatever their words, but for `_only_reads`' two. Written out: a program
#: that isn't here counts, at the price of one more card. The shell's own builtins never count (`SAFE_BUILTINS`).
_READERS = frozenset({"sleep", "cat", "head", "tail", "grep", "wc", "ls", "cut", "tr", "sort", "uniq"})
#: They make folders and empty files and write no text into a settings file: they don't count but in a `.git`.
_MAKERS = frozenset({"mkdir", "touch"})
#: What fetches a package and runs it: the package has the name, with these words ("npx git" is not git).
_PACKAGES = (("npx",), ("bunx",), ("pnpx",), ("uvx",), ("pnpm", "dlx"), ("yarn", "dlx"), ("npm", "exec"), ("npm", "x"),
             ("bun", "x"), ("pipx", "run"), ("uv", "tool", "run"))
#: Programs that run the program their line names: no name of their own.
_RUNS_ANOTHER = (("uv", "run"), ("poetry", "run"), ("pipenv", "run"), ("conda", "run"), ("pnpm", "exec"),
                 ("yarn", "exec"), ("bundle", "exec"), ("direnv", "exec"))
#: The git verbs whose line keeps git's name: none runs a program its line names, but for `_GIT_RUNS`' options. Written
#: out, in git's own letters: another verb (an alias, `bisect run`, a program of its own like `git x`) is asked for.
_GIT_VERBS = frozenset(
    "add am apply blame branch checkout cherry cherry-pick clean clone commit config describe diff fetch format-patch "
    "fsck gc grep init log ls-files ls-remote ls-tree merge merge-base mv notes pull push rebase reflog remote reset "
    "restore rev-list rev-parse revert rm shortlog show show-ref sparse-checkout stash status submodule switch "
    "symbolic-ref tag update-index update-ref version worktree".split())
_SUBMODULE_VERBS = frozenset({"add", "init", "update", "status", "sync", "deinit", "summary", "set-branch", "set-url",
                              "absorbgitdirs"})
#: git running a command its line gives: (short letters, long names) by verb. A merge strategy git doesn't have is a
#: program, `git-merge-<name>`; a template or a separate folder may hold hooks and settings, as a clone's `-c` sets one.
_GIT_RUNS = {"rebase": ("xs", ("exec", "strategy")), "cherry-pick": ("", ("strategy",)), "revert": ("", ("strategy",)),
             "pull": ("s", ("upload-pack", "strategy")), "merge": ("s", ("strategy",)), "push": ("", ("receive-pack", "exec")),
             "grep": ("O", ("open-files-in-pager",)), "clone": ("cu", ("config", "upload-pack", "template")),
             **dict.fromkeys(("fetch", "ls-remote"), ("", ("upload-pack", "exec"))), "submodule": ("", ()), "remote": ("", ()),
             "init": ("", ("template", "separate-git-dir"))}
#: The verbs that take an address, and the schemes git reads itself: any other one is a program, `git-remote-<scheme>`.
_GIT_CONNECTS = frozenset({"clone", "fetch", "ls-remote", "pull", "push", "remote", "submodule"})
_GIT_SCHEMES = frozenset({"http", "https", "ftp", "ftps", "ssh", "git", "file", "git+ssh", "ssh+git"})
#: `git remote` only writing or reading an address, whatever it is.
_REMOTE_WRITES = frozenset({"set-url", "get-url", "set-branches", "rename", "remove", "rm"})
_NAME_MAX = 300
#: What a line may write in a name, so that the card's title is one name and nothing else.
_PLAIN = re.compile(r"[\w@./:+~#=-]+")


def _has_option(args, letters: str, names: tuple[str, ...]) -> bool:
    """An option of `args` is one of these: a letter in a cluster (`-4c`, `-3O`), or a long name, shortened or not.
    Generous."""
    return any(set(re.match(r"[A-Za-z0-9()]*", word[1:]).group()) & set(letters) if word[1:2] != "-" else
               len(word) > 2 and any(name.startswith(word[2:].split("=", 1)[0]) for name in names)
               for word in args if word.startswith("-"))


def _only_reads(program: str, args, fixed: bool, folders, cwd) -> bool:
    if program in _MAKERS:
        return fixed and bool(folders) and cwd is not None and not any(
            ".git" in os.path.realpath(os.path.join(cwd, os.path.expanduser(folder), word)).casefold().split("/")
            for folder in folders for word in args)
    if program == "sort":           # -o writes, --compress-program runs
        return fixed and not _has_option(args, "o", ("output", "compress-program"))
    if program == "uniq":           # its second file is written
        return fixed and all(word.startswith("-") for word in args)
    return program in _READERS


def _helped(word: str) -> bool:
    """git starts a program for this address: `x::y`, or a scheme it doesn't know."""
    return "::" in word or any(scheme not in _GIT_SCHEMES
                               for scheme in re.findall(r"([A-Za-z0-9][A-Za-z0-9+.-]*)://", word))


def _git_elsewhere(before, folders, cwd) -> bool:
    """git takes its settings from a folder the line names (`--git-dir`), or works on files inside a `.git`. Read as git
    does: an option's value is never an option, each `-C` starts from the one before it, and links are followed."""
    from server.services import terminal_policy as policy
    given, moves, i = {}, [], 0
    while i < len(before):
        option, equals, value = before[i].partition("=")
        if option in policy._GIT_GLOBAL_VALUES:
            if not equals:
                i += 1
                value = before[i] if i < len(before) else ""
            if option == "-C":
                moves.append(os.path.expanduser(value))
            else:
                given[option] = value
        i += 1
    git_dir, tree = given.get("--git-dir"), given.get("--work-tree")
    if git_dir is not None and git_dir.rstrip("/").rsplit("/", 1)[-1].casefold() != ".git":
        return True                                     # `x/..` too: what it leads to depends on the links in it
    if not folders and (git_dir, tree) != (None, None):
        return True
    return any(".git" in os.path.realpath(os.path.join(cwd or "/", os.path.expanduser(folder), *moves, place)
                                          ).casefold().split("/")
               for folder in folders or ("",) for place in ("", tree or ""))


def _git_runs_another(args, fixed: bool, folders=(), cwd=None) -> bool:
    """git may start a program this line names. A word the shell still changes may be any option, or several."""
    from server.services import terminal_policy as policy
    verb = policy._verb(args, policy._GIT_VALUES)
    before = args[:len(args) - len(verb)]
    if (any(map(policy._expands, before)) or policy._git_targets(before, ("",))   # `-c`, by the policy's one list
            or _git_elsewhere(before, folders, cwd)):
        return True
    if not verb:
        return False
    if verb[0] not in _GIT_VERBS:
        return True
    if verb[0] == "submodule" and next((word for word in verb[1:] if not word.startswith("-")), "status"
                                       ) not in _SUBMODULE_VERBS:
        return True
    if verb[0] == "remote" and verb[1:2] and verb[1] in _REMOTE_WRITES:
        return False
    changed = not fixed and any(map(policy._expands, verb))         # not `HEAD~3`, and not a quoted '*'
    return verb[0] in _GIT_RUNS and (changed or verb[0] in _GIT_CONNECTS and any(map(_helped, verb))
                                     or _has_option(verb[1:], *_GIT_RUNS[verb[0]]))


def _place(word: str, folders, cwd) -> str | None:
    """Where a path of the line leads, or None when that isn't sure. Its folder's links are followed, not its own."""
    if cwd is None or len(folders) != 1 or word.startswith("~"):
        return None
    path = os.path.join(os.path.realpath(cwd), os.path.expanduser(folders[0]), word)
    folder, name = os.path.split(path)
    whole = os.path.join(os.path.realpath(folder), name)
    written = whole.removeprefix(os.path.realpath(cwd).rstrip("/") + "/")
    return whole if name not in ("", ".", "..") and _PLAIN.fullmatch(written) else None


def _name(words, folders, cwd, fixed: bool) -> str | None:
    from server.services import shell_grammar, terminal_policy
    program, args = words[0], words[1:]
    base = program.rsplit("/", 1)[-1].lower()
    lower = (base, *(word.lower() for word in args))
    if terminal_policy._option_command((words,)) or base == GIT and _git_runs_another(args, fixed, folders, cwd):
        return None
    if any(lower[:len(runs)] == runs for runs in _RUNS_ANOTHER):
        return None
    own = _place(program, folders, cwd) if "/" in program else base
    if own is None:
        return None
    for runs in _PACKAGES:
        if lower[:len(runs)] == runs:
            rest = words[len(runs):]
            rest = rest[1:] if rest[:1] and rest[0] in ("-y", "--yes", "--") else rest
            if not rest or rest[0][0:1] in ("-", ".", "/") or not (_PLAIN.fullmatch(rest[0]) and rest[0].isascii()):
                return None
            return " ".join((own, *runs[1:], rest[0]))
    if not shell_grammar._INTERPRETER.fullmatch(base):
        return own
    if args[0] == "-m":
        return f"{own} -m {args[1]}" if _PLAIN.fullmatch(args[1]) and args[1].isascii() else None
    if base in shell_grammar._NON_SCRIPT_SUBCOMMANDS and not re.search(r"[./]", args[0]):
        return own                                      # `swift test`: a word of its own, not a file
    script = _place(args[0], folders, cwd)
    return script if script is None or "/" not in program else f"{own} {script}"


def program(command: str, cwd) -> str | None:
    """The one name `command` would run under: "" when nothing in it counts, None when it has none, so that it is asked
    for each time: two programs, a file it writes to, inline code, a program that runs another one its line names, or
    a text Arslan's reading doesn't follow."""
    from server.orchestrator.untrusted import clean_name
    from server.services import shell_grammar
    reading, started = shell_grammar.programs(command)
    if not reading.understood or any(target != "/dev/null" for target, _ in reading.writes):
        return None
    names = {_name(words, reading.folders[i], cwd, reading.fixed[i]) for i in started
             if not _only_reads((words := reading.commands[i])[0].lower(), words[1:], reading.fixed[i],
                                reading.folders[i], cwd)}
    if len(names) > 1:
        return None
    name = names.pop() if names else ""
    return name if name is not None and clean_name(name, _NAME_MAX) == name else None
