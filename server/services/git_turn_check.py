"""#1266 row 12 (v0.1.66): git hooks and repositories that are new in a work folder, checked once at the end of a turn,
in place of the per-command snapshot and put-back (HR-1b/1c, #873, #1187, #1206). That cost 3–5 s before every
sandboxed command on a work folder with 290 repositories (#1196), and about 50 s after one that removed 100 (#1241).

What holds git, as Claude Code's sandbox does: the commands profile denies writes to `.git/config` and the hooks
folders at any depth in the kernel (`run_later`, family "git"), and only the `git_config` card lifts the config deny,
for one conversation, and only while a command runs (terminal_exec ends what a granted command leaves running in its
process group; one that leaves it is a residual), and not while a config has a second name (`lift_allowed`). Nothing
is snapshotted, put back, moved, quarantined or renamed around a command any more.

That kernel deny is the boundary. What this adds, beyond the mainstream, is a best-effort NOTICE, not a boundary: it
refuses nothing, and what it can't see is named below. At the end of a turn in which a command ran (`begin`, `note`,
`finish`), one walk of each work folder it ran in (at most `_WALK_S`) finds what is new since Arslan last looked at that
folder (its last check, or its inventory; whichever is older, the turn's start):
  - a repository that is new there: a git folder (a `.git` folder, a bare repository, a folder with HEAD and a
    `commondir`, a submodule's under `modules/`, the work folder itself) whose identity the folder's inventory, as this
    turn first saw it, doesn't hold, when its ctime, or a folder's above it in the work folder, is that recent (a rename
    sets the renamed folder's, and nothing can set it back; birthtime can be backdated with utime, so it is used only
    where there is no inventory);
  - a hook (a file named as git runs one, `HOOK_NAMES`) in a git folder's hooks folder, where `core.hooksPath` points or
    in the folder a `commondir` names, whose ctime is that recent; every hook of a new repository;
  - a hooks folder that is a link, a `.git` file or link, or a `commondir`, made or changed since (a pointer git
    follows to another git folder, whose hooks and config it then uses), a linked worktree's `commondir` included when
    it leads anywhere but back to its repository (main put that one back);
  - a `core.hooksPath` or a `hook.<name>.command` in a config changed since (the `git_config` card lifts the config
    deny; a bare repository's config isn't held).
Paths and values are read as git reads them (up to a NUL). A git folder it can't read marks the walk as stopped short
and the walk goes on; a check that fails says so on a card. If anything is found, or the walk stopped short (once,
until a walk completes again), the user gets one card
(`protocol.sandbox_card`, kind "git_hooks") naming each path and the start of a hook as inert text (and saying when it
is only the start), with two answers, each saying what follows: "Keep it" (nothing changes; not asked again unless it
changes) or "I'll delete it" (Arslan deletes nothing; the card comes back at each turn's end while it is there). Past
`_ITEMS_MAX` the card says how many more wait. Nothing is refused while it waits: a sandboxed git that runs the hook runs
it in the sandbox, and git outside the sandbox needs a card of its own; the card says not to run git there yourself
until it's answered.

The inventory (a work folder's git folders, by identity) is taken by the first command a process runs in that folder
(`note`, one walk) and renewed at each check; a turn judges against the inventory as it first saw it, so another turn
ending in the same folder meanwhile hides nothing. Residuals, named: what the walk doesn't open (node_modules, links,
past MAX_FOLDERS folders, a folder it can't read; the card says when it stopped short); what a process a command left
running writes after the check (any command outside the git_config card may leave one), and what the file tools write
in a turn with no command, until the next turn's end that runs a command in that folder; and in that window git run
there (a shell prompt's `git status`) runs it; what is written after the last check and before Arslan restarts (the
next inventory takes it as it is); a repository or hook the user makes reads as new (one "Keep it"); settings reached
through an included file, and config syntax the reader doesn't follow (a value continued with a backslash); settings
that name programs other than hooks; git outside Arslan and its other runners.
"""
from __future__ import annotations

import contextvars
import logging
import os
import re
import secrets
import stat
import threading
import time
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path

log = logging.getLogger(__name__)

#: How many folders one walk opens before it stops (the card then says it stopped short).
MAX_FOLDERS = 30_000
#: git's hook names (githooks(5)); a `.sample` is never run.
HOOK_NAMES = frozenset({
    "applypatch-msg", "commit-msg", "fsmonitor-watchman", "p4-changelist", "p4-post-changelist", "p4-pre-submit",
    "p4-prepare-changelist", "post-applypatch", "post-checkout", "post-commit", "post-index-change", "post-merge",
    "post-receive", "post-rewrite", "post-update", "pre-applypatch", "pre-auto-gc", "pre-commit", "pre-merge-commit",
    "pre-push", "pre-rebase", "pre-receive", "prepare-commit-msg", "proc-receive", "push-to-checkout",
    "reference-transaction", "sendemail-validate", "update"})
#: What makes a folder a git folder to git: HEAD with objects and refs, or HEAD with a `commondir` naming them.
_GIT_FOLDER, _LINKED_GIT_FOLDER = frozenset({"head", "objects", "refs"}), frozenset({"head", "commondir"})
#: What a card shows of a hook: at most this many non-blank lines, each cut to this many characters, from this many
#: bytes; a run of this many blanks or more is written as its count (text past it is never pushed out of sight).
_LINES, _LINE_MAX, _READ_MAX = 5, 160, 4096
_BLANKS = re.compile(r"[ \t]{8,}")
#: At most this many items on one card (the rest are counted and wait), and this many work folders remembered.
_ITEMS_MAX, _FOLDERS_MAX = 50, 256
_CONFIG_MAX = 1 << 20
_TARGET_MAX = 400
#: How long one walk may take before it stops (the card then says it stopped short), so nothing in a work folder can
#: hold a turn's end or a command's start for longer.
_WALK_S = 10.0
#: The kernel follows at most this many links in one path (macOS MAXSYMLINKS); past it, git's open fails too.
_LINKS_MAX = 32
#: A file's change time comes from the kernel's coarse clock, which can lag time.time() by a few milliseconds (Linux):
#: "since" starts this much before, so a write right after it isn't missed.
_SLACK_S = 0.05


@dataclass(frozen=True)
class Item:
    """One thing a card names. `kind`: repository, hook, hooks_link, pointer, hooks_path or config_hook. `path` is the
    real path; `identity` is (dev, ino, ctime_ns) when found, so a waiting item comes back only while it is the same
    file, and "Keep it" applies only to the file the card showed. `cut`: the lines are only the start of the file."""
    kind: str
    path: str
    identity: tuple[int, int, int]
    target: str = ""
    lines: tuple[str, ...] = ()
    cut: bool = False

    @property
    def key(self) -> str:
        return f"{self.kind}\0{self.path}\0{self.target}"

    def shown(self, folder: Path) -> dict:
        out = {"kind": self.kind, "path": _relative(Path(self.path), folder)}
        if self.target:
            out["target"] = _inert(self.target)
        if self.lines:
            out["lines"] = list(self.lines)
        if self.cut:
            out["cut"] = True
        return out


@dataclass
class Scan:
    repositories: set[tuple[int, int]] = field(default_factory=set)
    items: list[Item] = field(default_factory=list)
    partial: str = ""
    #: Each file or folder a card can name that the walk passed, by (dev, ino): its path and identity now, so a waiting
    #: item renamed or moved inside the work folder is found again where it is.
    ids: dict[tuple[int, int], tuple[str, tuple[int, int, int]]] = field(default_factory=dict)
    #: The configs the walk passed that are a link or have a second name (hard link): `lift_allowed`.
    linked: list[str] = field(default_factory=list)
    #: The hooks folders listed in this walk, by (dev, ino), and whether every hook in it was named: each is listed
    #: once, however many git folders point to it.
    listed: dict[tuple[int, int], bool] = field(default_factory=dict)
    deadline: float = float("inf")
    #: The folder's inventory this walk judges against (None: none), git folders and hooks folders by (dev, ino).
    known: set | None = None

    def passed(self, path, st: os.stat_result) -> None:
        self.ids[(st.st_dev, st.st_ino)] = (str(path), _identity(st))

    def late(self) -> bool:
        if time.monotonic() <= self.deadline:
            return False
        self.partial = self.partial or f"it took longer than {_WALK_S:g} s"
        return True


# ── one walk ─────────────────────────────────────────────────────────────────

def _identity(st: os.stat_result) -> tuple[int, int, int]:
    return st.st_dev, st.st_ino, st.st_ctime_ns


def _same(item: Item, identity: tuple[int, int, int] | None) -> bool:
    """Whether `identity` is still the file `item` named: a repository by its folder alone (git changes its folder's
    change time every time it runs), anything else also by its change time (a rewrite is a new version)."""
    if identity is None:
        return False
    return identity[:2] == item.identity[:2] if item.kind == "repository" else identity == item.identity


def _inert(text: str) -> str:
    """Untrusted text as the card shows it: control and format characters (bidi included) written as `\\u{XXXX}`."""
    return "".join(ch if ch == "\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
                   else f"\\u{{{ord(ch):04X}}}" for ch in text)


def _first_lines(path: Path) -> tuple[tuple[str, ...], bool]:
    """A hook's first non-blank lines, read without following a link at its own name and without blocking, and
    whether anything else is in the file (more lines, a longer line, past the bytes read)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return (), False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return (), False
        data = os.read(fd, _READ_MAX + 1)
    except OSError:
        return (), False
    finally:
        os.close(fd)
    cut = len(data) > _READ_MAX
    lines: list[str] = []
    for raw in data[:_READ_MAX].decode("utf-8", errors="replace").split("\n"):
        if not raw.strip():
            continue
        if len(lines) == _LINES:
            cut = True
            break
        line = _BLANKS.sub(lambda m: f" [{len(m.group())} blanks] ", raw)
        if len(line) > _LINE_MAX:
            line, cut = line[:_LINE_MAX], True
        lines.append(_inert(line))
    return tuple(lines), cut


def _read_small(path: Path) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return os.read(fd, _CONFIG_MAX).decode("utf-8", errors="surrogateescape")
    except OSError:
        return None
    finally:
        os.close(fd)


_SECTION = re.compile(r'\s*\[\s*([A-Za-z0-9.-]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\]')


def _as_git_reads(text: str) -> str:
    """A path or value as git reads it from a file: trailing newlines dropped, then up to the first NUL (git uses it
    as a C string), so a NUL can't hide from this check what git follows."""
    return text.rstrip("\r\n").split("\0", 1)[0]


def _resolve(path: str) -> str | None:
    """`path` with its links followed as the kernel follows them, without recursion: None past `_LINKS_MAX` links
    (where git's open fails too) or when a link can't be read. A part that doesn't exist ends the following."""
    pending = [part for part in reversed(path.split("/")) if part]
    resolved, links = "/", 0
    while pending:
        part = pending.pop()
        if part == ".":
            continue
        if part == "..":
            resolved = os.path.dirname(resolved)
            continue
        candidate = os.path.join(resolved, part)
        try:
            st = os.lstat(candidate)
        except OSError:
            return os.path.join(candidate, *reversed(pending))
        if not stat.S_ISLNK(st.st_mode):
            resolved = candidate
            continue
        links += 1
        if links > _LINKS_MAX:
            return None
        try:
            target = os.readlink(candidate)
        except OSError:
            return None
        if target.startswith("/"):
            resolved = "/"
        pending.extend(part for part in reversed(target.split("/")) if part)
    return resolved


def _readlink(path) -> str:
    try:
        return os.readlink(path)
    except OSError:              # gone or replaced since its stat: nothing to show
        return ""


def _config_entries(text: str):
    """(section, subsection, key, raw value or None) for each key in one config file's text, as git parses it closely
    enough here: sections ignore case, `[x "sub"]` and `[x.sub]` both, a header may share its line with another header
    or a key, a leading byte-order mark is skipped. Includes are not followed."""
    section = sub = ""
    for line in text.lstrip("\ufeff").split("\n"):          # git splits lines at a newline only
        pos = 0
        while (head := _SECTION.match(line, pos)) is not None:     # linear: each header read once, in place
            name = head.group(1).lower()
            section, sub = ((name.partition(".")[0], name.partition(".")[2]) if head.group(2) is None
                            else (name, head.group(2)))
            pos = head.end()
        line = line[pos:].strip()
        if not line or line[0] in "#;":
            continue
        key, eq, value = line.partition("=")
        yield section, sub, key.strip().lower(), (value if eq else None)


def _config_hooks(text: str) -> list[tuple[str, str]]:
    """The hooks a config defines (`hook.<name>.command`, git 2.46+: run for the events `hook.<name>.event` names), as
    (name, command)."""
    return [(sub, (value or "").strip()) for section, sub, key, value in _config_entries(text)
            if section == "hook" and key == "command"]


def _hooks_path(text: str) -> str | None:
    """The last `core.hooksPath` in one config file's text, as git reads it (up to a NUL), or None."""
    from server.services import run_later
    found = None
    for section, sub, key, value in _config_entries(text):
        if section == "core" and not sub and key == "hookspath" and value is not None:
            found = _as_git_reads(run_later._value(value))
    return found or None


#: A config's facts (its hooks, its hooksPath) by (dev, ino, ctime, size): a config that hasn't changed is read once.
_PARSED: dict[tuple[int, int, int, int], tuple[list[tuple[str, str]], str | None]] = {}
_PARSED_MAX = 4096
_PARSED_LOCK = threading.Lock()


def _config_facts(path: Path, st: os.stat_result) -> tuple[list[tuple[str, str]], str | None]:
    key = (st.st_dev, st.st_ino, st.st_ctime_ns, st.st_size)
    with _PARSED_LOCK:
        facts = _PARSED.get(key)
    if facts is not None:
        return facts
    text = _read_small(path) or ""
    facts = (_config_hooks(text), _hooks_path(text)) if text else ([], None)
    with _PARSED_LOCK:
        _PARSED[key] = facts
        while len(_PARSED) > _PARSED_MAX:
            del _PARSED[next(iter(_PARSED))]
    return facts


def _hooks_in(folder: Path, since_ns: int, every: bool, scan: Scan, seen: set[str]) -> None:
    """The hooks in one hooks folder (a link to it followed): each one changed since, or `every` one. Each folder is
    listed once per walk (again only to name every hook in it, if it wasn't)."""
    try:
        fst = os.stat(folder)
    except OSError:
        return
    listed = scan.listed.get((fst.st_dev, fst.st_ino))
    if listed is not None and (listed or not every):
        return
    scan.listed[(fst.st_dev, fst.st_ino)] = every
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    for entry in entries:
        if scan.late():
            return
        if entry.name.casefold() not in HOOK_NAMES:      # APFS ignores case: git's open finds it
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            continue
        scan.passed(entry.path, st)
        if (every or st.st_ctime_ns >= since_ns) and entry.path not in seen:
            seen.add(entry.path)
            target = _readlink(entry.path) if stat.S_ISLNK(st.st_mode) else ""
            lines, cut = _first_lines(Path(entry.path)) if not target else ((), False)
            scan.items.append(Item("hook", entry.path, _identity(st), target=target, lines=lines, cut=cut))


def _hooks_and_config(git: Path, top: Path, since_ns: int, every: bool, scan: Scan, seen: set[str]) -> None:
    """What git runs from one git folder: its hooks folder (a link to it named), its hooks, the hooks its config
    defines and where its `core.hooksPath` points (named when the config changed since, or `every`)."""
    hooks = git / "hooks"
    try:
        hst = os.lstat(hooks)
    except OSError:
        hst = None
    if hst is not None and stat.S_ISLNK(hst.st_mode):
        scan.passed(hooks, hst)
        if every or hst.st_ctime_ns >= since_ns:
            scan.items.append(Item("hooks_link", str(hooks), _identity(hst), target=_readlink(hooks)))
    if hst is not None:
        scan.repositories.add((hst.st_dev, hst.st_ino))      # the inventory holds hooks folders too
        # a hooks folder the inventory doesn't hold, changed since: renamed into place, so every hook in it (a rename
        # sets only the renamed folder's change time, not its files')
        moved_in = (hst.st_ctime_ns >= since_ns and scan.known is not None
                    and (hst.st_dev, hst.st_ino) not in scan.known)
        _hooks_in(hooks, since_ns, every or moved_in, scan, seen)
    for name in ("config", "config.worktree"):
        try:
            cst = os.lstat(git / name)
        except OSError:
            continue
        if stat.S_ISLNK(cst.st_mode) or cst.st_nlink > 1:
            scan.linked.append(str(git / name))
        if not stat.S_ISREG(cst.st_mode):
            continue
        scan.passed(git / name, cst)
        hooks_set, value = _config_facts(git / name, cst)
        changed = every or cst.st_ctime_ns >= since_ns
        if changed:
            for hook, command in hooks_set:
                scan.items.append(Item("config_hook", str(git / name), _identity(cst),
                                       target=f"{hook}: {command}"[:_TARGET_MAX]))
        if not value:
            continue
        target = Path(os.path.expanduser(value))
        target = target if target.is_absolute() else top / target
        if changed:
            scan.items.append(Item("hooks_path", str(git / name), _identity(cst), target=str(target)))
        _hooks_in(target, since_ns, every, scan, seen)


def _git_folder(git: Path, top: Path, st: os.stat_result, since_ns: int, known: set | None, scan: Scan,
                seen: set[str], moved: bool = False) -> None:
    """One git folder: whether it is new, what git runs from it, its `commondir` and what git runs from the folder it
    names. `moved`: a folder above it, below the work folder, changed since (a rename sets only the renamed folder's
    change time, not its contents')."""
    scan.repositories.add((st.st_dev, st.st_ino))
    scan.passed(git, st)
    born = getattr(st, "st_birthtime", None)           # macOS; elsewhere none: the change time alone
    changed = moved or st.st_ctime_ns >= since_ns
    new = changed and (known is not None and (st.st_dev, st.st_ino) not in known
                       or known is None and (born is None or born * 1e9 >= since_ns))
    if new:
        scan.items.append(Item("repository", str(git), _identity(st)))
    _hooks_and_config(git, top, since_ns, new, scan, seen)
    _commondir(git, None, top, since_ns, new, scan, seen)
    try:
        admins = [Path(e.path) for e in os.scandir(git / "worktrees") if e.is_dir(follow_symlinks=False)]
    except OSError:
        admins = []
    for admin in admins:         # a linked worktree's git folder: named when its commondir leads anywhere but here
        _commondir(admin, git, top, since_ns, new, scan, seen)
        _hooks_and_config(admin, top, since_ns, False, scan, seen)          # its own config.worktree


def _commondir(git: Path, home: Path | None, top: Path, since_ns: int, every: bool, scan: Scan,
               seen: set[str]) -> None:
    """A git folder's `commondir` (the folder git takes the rest from, its hooks and config included): named when made
    or changed since, or `every`, with what git runs from the folder it names. A linked worktree's (`home`, the git
    folder it belongs to) is left alone while it leads back to `home`, as `git worktree add` writes it."""
    try:
        cst = os.lstat(git / "commondir")
    except OSError:
        return
    scan.passed(git / "commondir", cst)
    named = _as_git_reads(_read_small(git / "commondir") or "")
    resolved = _resolve(named if named.startswith("/") else f"{git}/{named}") if named else None
    common = Path(resolved) if resolved is not None else None
    if home is not None and common is not None and common == Path(_resolve(str(home)) or home):
        return
    pointed = every or cst.st_ctime_ns >= since_ns
    if pointed:
        scan.items.append(Item("pointer", str(git / "commondir"), _identity(cst), target=named[:_TARGET_MAX]))
    if common is not None:
        _hooks_and_config(common, top, since_ns, pointed, scan, seen)


def _guarded(out: Scan, look, *args) -> None:
    """One git folder looked at: what it can't read (a NUL in a path, a file gone mid-read) marks the walk as stopped
    short and the walk goes on, so no file in one repository can switch the check off for the folder."""
    try:
        look(*args)
    except Exception as exc:  # noqa: BLE001 — whatever a crafted file makes it raise, the walk goes on
        out.partial = out.partial or f"a git folder it couldn't read ({type(exc).__name__})"


def scan(folder: Path, since: float, known: set | None = None, closed=()) -> Scan:
    """One walk of `folder`: its git folders (by identity), and what is new since `since` (a time.time()), judged
    against `known` (the folder's inventory; None: by birthtime alone). Never raises for what it can't read: that
    is `partial`, which the card says. It never lists the user's closed folders nor the home folder's private ones
    (`run_later.private_folders`), as main's walk didn't: what is in them isn't read or shown."""
    from server.services import run_later
    private = run_later._identities(run_later.private_folders(closed))
    since_ns = int(since * 1e9)
    out, seen, root = Scan(deadline=time.monotonic() + _WALK_S, known=known), set(), Path(folder)
    # (folder, below a git folder's `modules`, a folder on the way below the work folder changed since)
    stack, opened = [(root, False, False)], 0
    while stack:
        current, modules, moved = stack.pop()
        opened += 1
        if out.late():
            break
        if opened > MAX_FOLDERS:
            out.partial = f"more than {MAX_FOLDERS} folders"
            break
        try:
            entries = list(os.scandir(current))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            out.partial = out.partial or f"a folder it couldn't read ({exc.strerror or exc})"
            continue
        names = {entry.name.casefold() for entry in entries}
        if _GIT_FOLDER <= names or _LINKED_GIT_FOLDER <= names:
            try:
                st = os.lstat(current)
            except OSError:
                continue
            _guarded(out, _git_folder, current, current, st, since_ns, known, out, seen, moved)
            stack.append((current / "modules", True, moved))
            if current != root:
                continue                # the work folder itself made a repository: what is in it is walked too
        for entry in entries:
            name = entry.name.casefold()
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if name == ".git" and not modules:
                if stat.S_ISDIR(st.st_mode):
                    _guarded(out, _git_folder, Path(entry.path), current, st, since_ns, known, out, seen, moved)
                    stack.append((Path(entry.path) / "modules", True, moved))
                    continue
                out.passed(entry.path, st)
                if st.st_ctime_ns >= since_ns and not (stat.S_ISREG(st.st_mode) and st.st_size == 0):
                    target = (_readlink(entry.path) if stat.S_ISLNK(st.st_mode)
                              else _as_git_reads(_read_small(Path(entry.path)) or "").strip()[:_TARGET_MAX])
                    out.items.append(Item("pointer", entry.path, _identity(st), target=target))
                continue
            if not stat.S_ISDIR(st.st_mode) or (name == "node_modules" and not modules) \
                    or (st.st_dev, st.st_ino) in private:
                continue
            stack.append((Path(entry.path), modules, moved or st.st_ctime_ns >= since_ns))
    return out


def lift_allowed(cwd: Path, closed=()) -> tuple[bool, str]:
    """HR-1b, before a command under the git_config card: whether the lift may apply this run. Not when a config in
    the work folder is a link or has a second name (a hard link): the lift is by path, and a write there would land in
    the file's other name, outside the work folder too; nor when the walk stopped short (one it didn't see may be).
    Then it runs held, as without the card, and the note says why (as main did, `Linked`)."""
    try:
        found = scan(Path(os.path.realpath(cwd)), since=time.time() + 3600, closed=closed)
    except Exception:  # noqa: BLE001
        log.warning("the git configs of %s couldn't be looked through", cwd, exc_info=True)
        found = Scan(partial="it failed")
    if found.linked:
        return False, ("A git config file in the working folder has a second name (a hard link) or is a link, so git "
                       "couldn't update it this time, as without the git_config permission.")
    if found.partial:
        return False, ("Arslan couldn't look through the working folder's git settings before this command (" +
                       _inert(found.partial) + "), so git couldn't update them this time, as without the git_config "
                       "permission.")
    return True, ""


def _relative(path: Path, folder: Path) -> str:
    try:
        return _inert(str(path.relative_to(folder)))
    except ValueError:
        return _inert(str(path))


# ── the turn ─────────────────────────────────────────────────────────────────

@dataclass
class _Seen:
    """A work folder as Arslan last looked at it: its git folders by identity (None: unknown), when that walk started,
    and whether a walk that stopped short was told on a card (told once, until a walk completes again)."""
    known: set[tuple[int, int]] | None
    looked: float
    partial_told: bool = False


@dataclass
class _Turn:
    started: float
    done: bool = False
    #: Each folder a command ran in, in that order, as the turn first saw it (its own copy: another turn's check
    #: renewing the folder's inventory meanwhile changes nothing here).
    folders: dict[Path, _Seen] = field(default_factory=dict)


_TURN: contextvars.ContextVar[_Turn | None] = contextvars.ContextVar("git_turn_check", default=None)
_LOCK = threading.Lock()
#: Each work folder as Arslan last looked at it: from its first command in this process, then from each check. A walk
#: that stopped short adds what it saw and drops nothing.
_KNOWN: dict[Path, _Seen] = {}
#: The items a card named and nobody answered "Keep it" to, by work folder and item key: they come back while they
#: are the same file.
_WAITING: dict[Path, dict[str, Item]] = {}
#: What "Keep it" answered, by work folder and item key: the file's identity then. Found again as the same file (a
#: walk's slack overlaps the last check), it isn't asked about again; changed, it is.
_KEPT: dict[Path, dict[str, tuple[int, int, int]]] = {}
#: The user's closed folders as the latest command in each work folder had them: no walk lists them.
_CLOSED: dict[Path, tuple] = {}
#: Open cards: card id -> (work folder, conversation, the items it showed by key).
_CARDS: dict[str, tuple[Path, str, dict[str, Item]]] = {}


def begin() -> contextvars.Token | None:
    """A turn starts (tool_loop.run_native). Inside a turn already (a worker's run in it), the outer turn checks."""
    outer = _TURN.get()
    if outer is not None and not outer.done:
        return None
    return _TURN.set(_Turn(time.time()))


def _remember(table: dict, folder: Path, value) -> None:
    table.pop(folder, None)
    table[folder] = value
    while len(table) > _FOLDERS_MAX:
        del table[next(iter(table))]


def _copy(seen: _Seen) -> _Seen:
    return _Seen(set(seen.known) if seen.known is not None else None, seen.looked, seen.partial_told)


def note(cwd: Path, closed=()) -> None:
    """A command runs in `cwd` this turn (terminal_exec.run, before it starts; blocking: call it off the loop). The
    first in this process for that folder takes its inventory, so a repository already there is never new; the first
    in this turn keeps the folder as it was then."""
    turn = _TURN.get()
    if turn is None or turn.done:
        return
    folder = Path(os.path.realpath(cwd))
    with _LOCK:
        _remember(_CLOSED, folder, tuple(closed))   # the walks there skip what the user closed (the latest list)
        if folder in turn.folders:
            return
        seen = _KNOWN.get(folder)
        if seen is not None:
            turn.folders[folder] = _copy(seen)
            return
    looked = time.time()
    try:
        found = scan(folder, since=looked + 3600, closed=closed)    # nothing is new from a time to come: the inventory
    except Exception:  # noqa: BLE001 — no inventory: the turn's end judges by birthtime, and takes one then
        log.warning("the git inventory of %s failed", folder, exc_info=True)
        with _LOCK:
            turn.folders.setdefault(folder, _Seen(None, looked))
        return
    with _LOCK:
        seen = _KNOWN.get(folder)
        if seen is None:
            seen = _Seen(found.repositories, looked)
            _remember(_KNOWN, folder, seen)
        turn.folders.setdefault(folder, _copy(seen))


def _check(folder: Path, seen: _Seen, started: float) -> tuple[list[Item], str, bool]:
    """One folder at a turn's end: what is new since Arslan last looked (or the turn started, if earlier), judged
    against the inventory as the turn first saw it, with what still waits; the walk's `partial`, and whether a card
    must say it with nothing else to name (once, until a walk completes again)."""
    looked = time.time()
    with _LOCK:
        waiting = dict(_WAITING.get(folder, {}))
        kept = dict(_KEPT.get(folder, {}))
        closed = _CLOSED.get(folder, ())
    found = scan(folder, min(started, seen.looked) - _SLACK_S, seen.known, closed)
    items = {item.key: item for item in found.items if not _same(item, kept.get(item.key))}
    for key, item in waiting.items():           # still there and the same file: it comes back
        now = found.ids.get(item.identity[:2])
        if now is not None and now[0] != item.path:  # renamed or moved inside the work folder: named where it is
            item = replace(item, path=now[0], identity=now[1] if item.kind != "repository" else item.identity)
            key = item.key
        else:
            try:
                if not _same(item, _identity(os.lstat(item.path))):
                    continue
            except OSError:
                continue
        if key not in items:
            items[key] = item
    with _LOCK:
        kept = _KEPT.get(folder, {})                # a "Keep it" clicked while this walk ran
        items = {key: item for key, item in items.items() if not _same(item, kept.get(key))}
        last = _KNOWN.get(folder)
        known = found.repositories
        if found.partial and last is not None and last.known is not None:
            known = known | last.known                 # a short walk drops nothing it didn't see
        told = bool(found.partial) and last is not None and last.partial_told
        _remember(_KNOWN, folder, _Seen(known, looked, partial_told=bool(found.partial)))
        if items:
            _remember(_WAITING, folder, dict(items))
        else:
            _WAITING.pop(folder, None)
    return list(items.values()), found.partial, bool(found.partial) and not told


def _card(conversation: str, folder: Path, items: list[Item], partial: str) -> dict:
    from server.ws import protocol
    shown = items[:_ITEMS_MAX]
    with _LOCK:
        for card_id, (where, who, _named) in list(_CARDS.items()):
            if where == folder and who == conversation:
                del _CARDS[card_id]                    # the newer card replaces the one still waiting
        card_id = secrets.token_hex(16)
        _CARDS[card_id] = (folder, conversation, {item.key: item for item in shown})
        while len(_CARDS) > 4 * _FOLDERS_MAX:
            del _CARDS[next(iter(_CARDS))]
    return protocol.sandbox_card(card_id, "git_hooks", folder=_inert(str(folder)),
                                 items=[item.shown(folder) for item in shown], partial=_inert(partial),
                                 more=len(items) - len(shown))


def end(token: contextvars.Token | None) -> _Turn | None:
    """The turn ended (however it ended): it is no longer the current turn, at once and without waiting, so nothing
    later in the turn's ending can leave it set (tool_loop.run_native calls this first and `check` last)."""
    if token is None:
        return None
    turn = _TURN.get()
    _TURN.reset(token)
    if turn is not None:
        with _LOCK:
            turn.done = True     # a job started in this turn, with a copy of its context, checks for itself
    return turn


async def check(turn: _Turn | None, conversation_id: str | None, emit) -> None:
    """Each folder the ended turn's commands ran in is checked once, and a card shown for what is new or still
    waiting, or for a walk that stopped short. Never raises but for a stop; a failure is logged and the turn ends as
    it would. A folder a skipped check leaves is looked at from its last check at the next turn's end there."""
    if turn is None:
        return
    with _LOCK:
        folders = list(turn.folders.items())
    import asyncio
    for folder, seen in folders:
        try:
            items, partial, tell = await asyncio.to_thread(_check, folder, seen, turn.started)
            if items or tell:
                emit(_card(conversation_id or "", folder, items, partial))
        except Exception as exc:  # noqa: BLE001 — a notice: it never changes how the turn ends, but it says it failed
            log.warning("the end-of-turn git check failed in %s", folder, exc_info=True)
            try:
                emit(_card(conversation_id or "", folder, [], f"the check stopped: {type(exc).__name__}"))
            except Exception:  # noqa: BLE001
                log.warning("the card for a failed git check couldn't be shown", exc_info=True)


async def finish(token: contextvars.Token | None, conversation_id: str | None, emit) -> None:
    """`end` then `check`, for a caller with nothing in between."""
    await check(end(token), conversation_id, emit)


class NotPending(Exception):
    """No such card waits (answered, replaced or never shown)."""


def answer(card_id: str, keep: bool) -> None:
    """The user's click (only `POST /sandbox/git-cards/{card_id}` calls it). "Keep it": what the card showed is no
    longer waiting, each only while it is still the file the card showed (one changed since stays, and comes back as
    it is now). "I'll delete it": nothing is deleted; what the card showed waits and comes back while it is there."""
    with _LOCK:
        card = _CARDS.pop(card_id, None)
        if card is None:
            raise NotPending(card_id)
        folder, _, shown = card
        waiting = _WAITING.get(folder)
        if keep:
            kept = _KEPT.get(folder)
            if kept is None:
                kept = {}
                _remember(_KEPT, folder, kept)
            for key, item in shown.items():
                if waiting is not None and key in waiting and _same(waiting[key], item.identity):
                    del waiting[key]
                    kept[key] = item.identity
            return
        if waiting is None:
            waiting = {}
            _remember(_WAITING, folder, waiting)
        for key, item in shown.items():
            waiting.setdefault(key, item)
