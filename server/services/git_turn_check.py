"""#1266 row 12 (v0.1.66): git hooks and repositories that are new in a work folder, checked once at the end of a turn,
in place of the per-command snapshot and put-back (HR-1b/1c, #873, #1187, #1206). That cost 3–5 s before every
sandboxed command on a work folder with 290 repositories (#1196), and about 50 s after one that removed 100 (#1241).

What holds git, as Claude Code's sandbox does: the commands profile denies writes to `.git/config` and the hooks
folders at any depth in the kernel (`run_later`, family "git"), and only the `git_config` card lifts the config deny,
for one conversation. Nothing is snapshotted, put back, moved, quarantined or renamed around a command any more.

What this adds, beyond the mainstream: at the end of a turn in which a command ran (`begin`, `note`, `finish`), one
walk of each work folder it ran in finds
  - a repository that is new there: a git folder (a `.git` folder, a bare repository, a submodule's under `modules/`)
    whose identity the folder's inventory doesn't hold, when its ctime, or a folder's above it in the work folder, is
    from this turn (a rename sets the renamed folder's, and nothing can set it back; birthtime can be backdated with
    utime, so it is used only where there is no inventory);
  - a hook (a file named as git runs one, `HOOK_NAMES`) in a git folder's hooks folder, or where `core.hooksPath`
    points, whose ctime is from this turn; every hook of a new repository;
  - a hooks folder that is a link, a `.git` file or link, or a `commondir`, made or changed this turn (a pointer git
    follows to another git folder, whose hooks and config it then uses);
  - a `core.hooksPath` in a config changed this turn (the `git_config` card lifts the config deny).
If anything is found, the user gets one card (`protocol.sandbox_card`, kind "git_hooks") naming each path and a hook's
first lines as inert text, with two answers, each saying what follows: "Keep it" (nothing changes; not asked again
unless it changes) or "I'll delete it" (Arslan deletes nothing; the card comes back at each turn's end while it is
there). Nothing is refused while it waits: a sandboxed git that runs the hook runs it in the sandbox, and git outside
the sandbox needs a card of its own; the card says not to run git there yourself until it's answered.

The inventory (a work folder's git folders, by identity) is taken by the first command a process runs in that folder
(`note`, one walk) and renewed at each turn's end. Residuals, named: what the walk doesn't open (node_modules, links,
past MAX_FOLDERS folders, a folder it can't read; the card says when it stopped short); a repository or hook the user
makes during the turn reads as new (one "Keep it"); git outside Arslan and its other runners.
"""
from __future__ import annotations

import contextvars
import logging
import os
import secrets
import stat
import threading
import time
import unicodedata
from dataclasses import dataclass, field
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
_GIT_FOLDER = frozenset({"head", "objects", "refs"})
#: What a card shows of a hook: at most this many lines, each cut to this many characters, from this many bytes.
_LINES, _LINE_MAX, _READ_MAX = 5, 160, 4096
#: At most this many items on one card, and this many work folders remembered (inventory and waiting items).
_ITEMS_MAX, _FOLDERS_MAX = 50, 32
_CONFIG_MAX = 1 << 20
#: A file's change time comes from the kernel's coarse clock, which can lag time.time() by a few milliseconds (Linux):
#: "this turn" starts this much before the turn did, so a write right after the start isn't missed.
_SLACK_S = 0.05


@dataclass(frozen=True)
class Item:
    """One thing a card names. `kind`: repository, hook, hooks_link, pointer or hooks_path. `path` is the real path;
    `identity` is (dev, ino, ctime_ns) when found, so a waiting item comes back only while it is the same file."""
    kind: str
    path: str
    identity: tuple[int, int, int]
    target: str = ""
    lines: tuple[str, ...] = ()

    def shown(self, folder: Path) -> dict:
        out = {"kind": self.kind, "path": _relative(Path(self.path), folder)}
        if self.target:
            out["target"] = _inert(self.target)
        if self.lines:
            out["lines"] = list(self.lines)
        return out


@dataclass
class Scan:
    repositories: set[tuple[int, int]] = field(default_factory=set)
    items: list[Item] = field(default_factory=list)
    partial: str = ""


# ── one walk ─────────────────────────────────────────────────────────────────

def _identity(st: os.stat_result) -> tuple[int, int, int]:
    return st.st_dev, st.st_ino, st.st_ctime_ns


def _inert(text: str) -> str:
    """Untrusted text as the card shows it: control and format characters (bidi included) written as `\\u{XXXX}`."""
    return "".join(ch if ch == "\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
                   else f"\\u{{{ord(ch):04X}}}" for ch in text)


def _first_lines(path: Path) -> tuple[str, ...]:
    """A hook's first lines, read without following a link at its own name and without blocking."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return ()
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return ()
        data = os.read(fd, _READ_MAX)
    except OSError:
        return ()
    finally:
        os.close(fd)
    lines = data.decode("utf-8", errors="replace").split("\n")[:_LINES]
    return tuple(_inert(line[:_LINE_MAX]) for line in lines if line.strip())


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


def _hooks_in(folder: Path, since_ns: int, every: bool, scan: Scan, seen: set[str]) -> None:
    """The hooks in one hooks folder (a link to it followed): each one changed this turn, or `every` one."""
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    for entry in entries:
        if entry.name.casefold() not in HOOK_NAMES:      # APFS ignores case: git's open finds it
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        real = os.path.realpath(entry.path) if not stat.S_ISLNK(st.st_mode) else entry.path
        if (every or st.st_ctime_ns >= since_ns) and entry.path not in seen:
            seen.add(entry.path)
            target = os.readlink(entry.path) if stat.S_ISLNK(st.st_mode) else ""
            scan.items.append(Item("hook", entry.path, _identity(st), target=target,
                                   lines=_first_lines(Path(real)) if not target else ()))


def _git_folder(git: Path, top: Path, st: os.stat_result, since_ns: int, known: set | None, scan: Scan,
                seen: set[str], moved: bool = False) -> None:
    """One git folder: whether it is new, its hooks, its hooks folder link, its `commondir`, its `core.hooksPath`.
    `moved`: a folder above it, below the work folder, changed this turn (a rename sets only the renamed folder's
    change time, not its contents')."""
    scan.repositories.add((st.st_dev, st.st_ino))
    born = getattr(st, "st_birthtime", None)           # macOS; elsewhere none: the change time alone
    changed = moved or st.st_ctime_ns >= since_ns
    new = changed and (known is not None and (st.st_dev, st.st_ino) not in known
                       or known is None and (born is None or born * 1e9 >= since_ns))
    if new:
        scan.items.append(Item("repository", str(git), _identity(st)))
    hooks = git / "hooks"
    try:
        hst = os.lstat(hooks)
    except OSError:
        hst = None
    if hst is not None and stat.S_ISLNK(hst.st_mode) and (new or hst.st_ctime_ns >= since_ns):
        scan.items.append(Item("hooks_link", str(hooks), _identity(hst), target=os.readlink(hooks)))
    if hst is not None:
        _hooks_in(hooks, since_ns, new, scan, seen)
    try:
        cst = os.lstat(git / "commondir")
    except OSError:
        cst = None
    if cst is not None and (new or cst.st_ctime_ns >= since_ns):
        scan.items.append(Item("pointer", str(git / "commondir"), _identity(cst),
                               target=(_read_small(git / "commondir") or "").strip()[:400]))
    from server.services import run_later
    for name in ("config", "config.worktree"):
        try:
            cst = os.lstat(git / name)
        except OSError:
            continue
        text = _read_small(git / name)
        value = run_later._core_hooks_path(text) if text else None
        if not value:
            continue
        target = Path(os.path.expanduser(value))
        target = target if target.is_absolute() else top / target
        if new or cst.st_ctime_ns >= since_ns:
            scan.items.append(Item("hooks_path", str(git / name), _identity(cst), target=str(target)))
        _hooks_in(target, since_ns, new, scan, seen)


def scan(folder: Path, since: float, known: set | None = None) -> Scan:
    """One walk of `folder`: its git folders (by identity), and what is new since `since` (a time.time()), judged
    against `known` (the folder's inventory; None: by birthtime alone). Never raises for what it can't read: that
    is `partial`, which the card says."""
    since_ns = int(since * 1e9)
    out, seen = Scan(), set()
    # (folder, below a git folder's `modules`, a folder on the way below the work folder changed this turn)
    stack, opened = [(Path(folder), False, False)], 0
    while stack:
        current, modules, moved = stack.pop()
        opened += 1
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
        if _GIT_FOLDER <= names and current != Path(folder):
            try:
                st = os.lstat(current)
            except OSError:
                continue
            _git_folder(current, current, st, since_ns, known, out, seen, moved)
            stack.append((current / "modules", True, moved))
            continue
        for entry in entries:
            name = entry.name.casefold()
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if name == ".git" and not modules:
                if stat.S_ISDIR(st.st_mode):
                    _git_folder(Path(entry.path), current, st, since_ns, known, out, seen, moved)
                    stack.append((Path(entry.path) / "modules", True, moved))
                elif st.st_ctime_ns >= since_ns and not (stat.S_ISREG(st.st_mode) and st.st_size == 0):
                    target = (os.readlink(entry.path) if stat.S_ISLNK(st.st_mode)
                              else (_read_small(Path(entry.path)) or "").strip()[:400])
                    out.items.append(Item("pointer", entry.path, _identity(st), target=target))
                continue
            if not stat.S_ISDIR(st.st_mode) or (name == "node_modules" and not modules):
                continue
            stack.append((Path(entry.path), modules, moved or st.st_ctime_ns >= since_ns))
    return out


def _relative(path: Path, folder: Path) -> str:
    try:
        return _inert(str(path.relative_to(folder)))
    except ValueError:
        return _inert(str(path))


# ── the turn ─────────────────────────────────────────────────────────────────

@dataclass
class _Turn:
    started: float
    done: bool = False
    folders: dict[Path, None] = field(default_factory=dict)      # in the order the turn's commands ran there


_TURN: contextvars.ContextVar[_Turn | None] = contextvars.ContextVar("git_turn_check", default=None)
_LOCK = threading.Lock()
#: A work folder's git folders by identity, from its first command in this process or its last turn's end. A walk
#: that stopped short keeps what it saw: one not seen and changed this turn reads as new (one "Keep it" too many).
_KNOWN: dict[Path, set[tuple[int, int]] | None] = {}
#: The items a card named and nobody answered "Keep it" to, by work folder: they come back while they are there.
_WAITING: dict[Path, dict[str, Item]] = {}
#: Open cards: card id -> (work folder, conversation, the paths it named).
_CARDS: dict[str, tuple[Path, str, frozenset[str]]] = {}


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


def note(cwd: Path) -> None:
    """A command runs in `cwd` this turn (terminal_exec.run, before it starts; blocking: call it off the loop). The
    first in this process for that folder takes its inventory, so a repository already there is never new."""
    turn = _TURN.get()
    if turn is None:
        return
    folder = Path(os.path.realpath(cwd))
    turn.folders[folder] = None
    with _LOCK:
        if folder in _KNOWN:
            return
    found = scan(folder, since=time.time() + 3600)        # nothing is new from a time to come: the inventory only
    with _LOCK:
        if folder not in _KNOWN:
            _remember(_KNOWN, folder, found.repositories)


def _check(folder: Path, since: float) -> tuple[list[Item], str]:
    with _LOCK:
        known = _KNOWN.get(folder)
        waiting = dict(_WAITING.get(folder, {}))
    found = scan(folder, since, known)
    items = {item.path: item for item in found.items}
    for path, item in waiting.items():           # still there and the same file: it comes back
        try:
            same = _identity(os.lstat(path)) == item.identity
        except OSError:
            same = False
        if same and path not in items:
            items[path] = item
    shown = list(items.values())[:_ITEMS_MAX]
    with _LOCK:
        _remember(_KNOWN, folder, found.repositories)
        if shown:
            _remember(_WAITING, folder, {item.path: item for item in shown})
        else:
            _WAITING.pop(folder, None)
    return shown, found.partial


def _card(conversation: str, folder: Path, items: list[Item], partial: str) -> dict:
    from server.ws import protocol
    paths = frozenset(item.path for item in items)
    with _LOCK:
        for card_id, (where, who, named) in list(_CARDS.items()):
            if where == folder and who == conversation:
                del _CARDS[card_id]                    # the newer card replaces the one still waiting
        card_id = secrets.token_hex(16)
        _CARDS[card_id] = (folder, conversation, paths)
        while len(_CARDS) > 4 * _FOLDERS_MAX:
            del _CARDS[next(iter(_CARDS))]
    return protocol.sandbox_card(card_id, "git_hooks", folder=_inert(str(folder)),
                                 items=[item.shown(folder) for item in items], partial=partial)


async def finish(token: contextvars.Token | None, conversation_id: str | None, emit) -> None:
    """The turn ended (however it ended): each folder a command ran in is checked once, and a card shown for what is
    new or still waiting. Never raises but for a stop; a failure is logged and the turn ends as it would."""
    if token is None:
        return
    turn = _TURN.get()
    _TURN.reset(token)
    if turn is not None:
        turn.done = True         # a job started in this turn, with a copy of its context, checks for itself
    if turn is None or not turn.folders:
        return
    import asyncio
    for folder in turn.folders:
        try:
            items, partial = await asyncio.to_thread(_check, folder, turn.started - _SLACK_S)
            if items:
                emit(_card(conversation_id or "", folder, items, partial))
        except Exception:  # noqa: BLE001 — the check is a notice: it never changes how the turn ends
            log.warning("the end-of-turn git check failed in %s", folder, exc_info=True)


class NotPending(Exception):
    """No such card waits (answered, replaced or never shown)."""


def answer(card_id: str, keep: bool) -> None:
    """The user's click (only `POST /sandbox/git-cards/{card_id}` calls it). "Keep it": what the card named is no
    longer waiting. "I'll delete it": nothing is deleted; it stays waiting and comes back while it is there."""
    with _LOCK:
        card = _CARDS.pop(card_id, None)
        if card is None:
            raise NotPending(card_id)
        folder, _, paths = card
        if keep and folder in _WAITING:
            for path in paths:
                _WAITING[folder].pop(path, None)
