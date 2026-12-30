"""The delete tool (spec 8.9, the owner's decision of 2026-12-22): what the model deletes goes to the Mac's Trash. It
takes literal paths, no patterns and no shell, and has one outcome for each: the Trash, or left where it is.

- `judge` says for each item whether it is inside the work folder (moved with no card: the Trash and, where a copy was
  saved, undo bring it back), needs the user's card, or is refused. It asks by identity (device and inode of the item
  and of every folder above it), never by spelling. Inside, it goes without a card only where a command in the sandbox
  could have done the same: what the sandbox keeps in place because other programs run it later
  (`command_sandbox.KeptFromCommands`) needs the card too.
- The card (`request`, asked by the tool's gate) is one for the whole call. It lists every item that would move, with its
  size and date (`look_at`), and a yes covers that list, once (`approve`). An item then goes only as it was shown
  (`changed`); the others go without it.
- `run` moves what may move, one at a time, by the mover undo uses (`delete_to_trash.into_trash`): from the folder held
  open, only the very item that was judged, never over an item in the Trash, never to another disk. Finder's "Put Back"
  doesn't know these items, so each result names both places.
- `trashed_items` keeps one row per item (`TrashedItem`), written before it moves. The rows are details of their run:
  erasing the run's details (`run_redact`) or deleting its conversation takes them.

Arslan takes nothing out of the Trash."""
from __future__ import annotations

import asyncio
import ctypes
import dataclasses
import errno
import functools
import logging
import os
import stat
import sys
import time
import uuid
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, select, update

from arslan.aio import within
from server.db import session as db_session
from server.db.models import Run, TrashedItem
from server.services import checkpoints, delete_to_trash, execution_context, sub_sessions, workspace_paths

logger = logging.getLogger(__name__)

MAX_ITEMS = 200
#: No new item is started after this long; the tool call itself ends at TIMEOUT_S.
STOP_AFTER_S, TIMEOUT_S = 90, 120
#: What has not moved by then is answered as not known, before the call would end with no word of what did move.
ANSWER_AFTER_S = 110
#: Judging a list takes this long at most: a disk that doesn't answer must not hold the call.
JUDGE_S = 20
#: How long measuring a whole list may take before its card opens, and how many characters of paths one card shows.
LOOK_S, CARD_MAX = 5, 40_000

INSIDE, CARD, REFUSED = "inside", "card", "refused"

#: The home folder's own folders: never an item, and as the work folder too broad to delete in without the card.
_HOME_FOLDERS = ("Desktop", "Documents", "Downloads", "Library", "Pictures", "Movies", "Music", "Public", "Applications",
                 "Library/Mobile Documents/com~apple~CloudDocs")
#: Under ~/Library, the places whose content comes back by itself: a yes covers a folder in one, not what was in it when
#: it was asked (decided on 2026-12-22, else the cache of a running app would be left every time). By place, never by name.
_COMES_BACK = ("Caches", "Logs", "Developer/Xcode/DerivedData", "Developer/Xcode/iOS DeviceSupport",
               "Developer/CoreSimulator/Caches")
#: Under ~/Library, only what is inside one of these may move. (An archive doesn't come back.)
_LIBRARY = (*_COMES_BACK, "Developer/Xcode/Archives")

#: Where the Finder keeps how a folder's window looks. It writes one, a regular file, when the user opens the folder.
_FINDERS = ".DS_Store"

Ident = tuple[int, int]
_NOWHERE: Ident = (-1, -1)              # stands for a folder that isn't there: no item is in it


@dataclass(frozen=True)
class Judged:
    asked: str
    verdict: str
    why: str = ""                       # why it is refused
    path: Path | None = None            # the entry itself, its folder resolved, as the disk spells it
    ident: Ident | None = None          # its device and inode, which the move holds it to
    is_folder: bool = False
    rel: str = ""                       # below the work folder, for an item in it; one that needs the card has it too
    within: Path | None = None          # the listed folder it goes with, so it isn't moved on its own
    comes_back: bool = False            # a real folder in one of `_COMES_BACK`


@dataclass(frozen=True)
class Seen:
    """What there is of an item: what its line on the card says, and what is compared before it moves."""
    size: int                           # bytes, a folder's files added up; no link is followed
    newest: int                         # the newest date in it, its own included (ns)
    own: int                            # its own date (ns)
    content: int = 0                    # stands for each thing in it, at any depth: where, which, its size and date
    listing: int | None = None          # stands for the things directly in it; None: they weren't all read
    whole: bool = True                  # False: the time ran out first
    unread: bool = False                # part of it can't be read


@dataclass(frozen=True)
class Listed:
    """A call's list with what its card shows of each item that would move."""
    judged: list[Judged]
    seen: dict[Path, Seen]
    work: Path                          # the work folder it was judged for


def _ident(path) -> Ident | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_dev, info.st_ino


def _idents(paths: Iterable[Path], look=_ident) -> set[Ident]:
    return {found for path in paths if (found := look(path)) is not None}


def _entry_ident(path) -> Ident | None:
    """The entry's own: a link's, not what it leads to."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return info.st_dev, info.st_ino


def _mounts() -> list[tuple[Path, bool]]:
    """Where each disk is mounted, and whether it is this Mac's own (not a network share), as the system remembers them:
    no disk is asked, so one that doesn't answer holds nothing up."""
    if sys.platform != "darwin":
        return []
    libc = ctypes.CDLL(None)
    size, nowait, local = 2168, 2, 0x1000                  # struct statfs with 64-bit inodes; MNT_NOWAIT; MNT_LOCAL
    buf = ctypes.create_string_buffer((libc.getfsstat(None, 0, nowait) + 8) * size)
    found = [buf.raw[n * size:(n + 1) * size] for n in range(libc.getfsstat(buf, len(buf), nowait))]
    return [(Path(os.fsdecode(one[88:1112].split(b"\0", 1)[0])), bool(int.from_bytes(one[64:68], "little") & local))
            for one in found]


class _Places:
    """The folders an item is judged against, read once for a list."""

    def __init__(self, work: Path) -> None:
        from server.services import command_sandbox
        home = Path.home()
        self.kept_from_commands = functools.cache(lambda: command_sandbox.KeptFromCommands(work))
        self.work = _ident(work) or _NOWHERE
        self.above_work = [_ident(folder) for folder in (work, *work.parents)]
        self.library = _ident(home / "Library") or _NOWHERE
        self.above_home = _idents((home, *Path(os.path.realpath(home)).parents))
        folders = [home / name for name in _HOME_FOLDERS]
        self.home_folders = _idents(folders) | _idents(folders, _entry_ident)       # one may be a link to elsewhere
        self.library_open = _idents(home / "Library" / name for name in _LIBRARY)
        # the place's own identity: one that is a link to elsewhere makes nothing there a cache
        self.comes_back = _idents((home / "Library" / name for name in _COMES_BACK), _entry_ident)
        self.system = _idents(command_sandbox.SYSTEM_FOLDERS)
        self.broad = self.work in self.above_home | self.home_folders or os.path.ismount(work)
        self.kept: dict[Ident, str] = {}         # a folder or file that never moves -> what it is
        self.holds: dict[Ident, str] = {}        # each folder above one -> the same
        for label, paths in (
                ("Arslan's own data", [*command_sandbox.arslan_data(), *command_sandbox.cap6b_folders()]),
                ("a place credentials are kept", [*command_sandbox.user_secrets(), *command_sandbox.unread_secrets()]),
                *((f"{app}'s own data", [folder]) for app, folder in command_sandbox.app_data_folders())):
            for path in paths:
                if (found := _ident(path)) is not None:
                    self.kept.setdefault(found, label)
                    for above in _idents(path.parents):
                        self.holds.setdefault(above, label)
        links = command_sandbox.arslan_links()                  # each by its own entry: never what it leads to
        self.ways = _idents(links, _entry_ident)
        for above in _idents(folder for link in links for folder in link.parents):
            self.holds.setdefault(above, "Arslan's own data")
        # A disk goes along with the folder it is mounted in. Only the folders above it are looked at, never the disk
        # itself, and none on a network share, which may not answer.
        mounts = _mounts()
        shares = {where for where, own in mounts if not own}
        for where, _ in mounts:
            for above in _idents(one for one in where.parents if shares.isdisjoint((one, *one.parents))):
                self.holds.setdefault(above, "another disk: eject that disk, or leave this folder out")

    def refusal(self, path: Path, ident: Ident, is_folder: bool, above: list[Ident | None], inside: bool) -> str | None:
        """Why the entry `path` never moves, with no card either; None when it may. `above`: its folders, from its own
        up. `inside`: it is in a work folder where no card is needed."""
        from server.services import command_sandbox

        def own(folder: Ident) -> bool:
            """The work folder is in `folder`, and `path` in the work folder: in a project below ~/Library or a system
            folder, the project's own files are the project's."""
            return self.work in above and folder in self.above_work[1:]
        chain = (ident, *above)
        if ident in self.above_work:
            return "it is the working folder, or holds it"
        if ident in self.above_home or ident in self.home_folders:
            return "it is the home folder, one of its standard folders, or holds them"
        if any(part.casefold() in (".trash", ".trashes") for part in path.parts):
            return "it is a Trash, or already in one; emptying the Trash is the user's step"
        for one in chain:
            if one in self.kept:
                return f"it is {self.kept[one]}, or in it"
        if command_sandbox.in_a_restore(path):                  # also where its folder can't be listed
            return "it is Arslan's own data, or in it"
        if ident in self.ways:
            return "it is the way to Arslan's own data"         # also in the work folder, where a link is an item
        if ident in self.holds:
            return f"it holds {self.holds[ident]}"
        if not inside and (leads_to := self.kept.get(_ident(path))):
            return f"it is the way to {leads_to}"               # ~/.ssh as a link to where it is really kept
        if path.parent == Path("/") or any(one in chain and not own(one) for one in self.system):
            return "it belongs to the system"
        if self.library in above and not own(self.library) and not self.library_open & set(above):
            return "it is in the Library, outside the caches, logs and build products that may move"
        if ident[0] != os.lstat(path.parent).st_dev or os.path.ismount(path):
            return "it is another disk, or on another disk than its folder"
        if not inside and any(one.name.casefold().endswith(".app") and (
                self.comes_back.isdisjoint(above[n:]) or _is_bundle(one)) for n, one in enumerate((path, *path.parents))):
            return "it is an application, or in one"
        if not inside and not is_folder and workspace_paths.is_never_copied_name(path.name):
            return "its name says it may hold secrets"
        return None


async def in_time(read, *args):
    """`judge` or `look_at`, off the event loop; None when it takes longer than `JUDGE_S` (the answer is then `NO_ANSWER`)."""
    try:
        return await within(asyncio.to_thread(read, *args), JUDGE_S)
    except TimeoutError:
        return None


def _is_bundle(path: Path) -> bool:
    """In `_COMES_BACK`, whether what is named `.app` is an application: an app whose bundle id ends so has a cache folder
    of that name. Yes for what isn't a real folder and for one that can't be read; no link is followed."""
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):
            return True
        if not stat.S_ISDIR(os.lstat(path / "Contents").st_mode):
            return False
        os.lstat(path / "Contents" / "Info.plist")
    except OSError as exc:
        return not isinstance(exc, FileNotFoundError)
    return True


def judge(paths: list, work: Path, for_card: bool = False) -> list[Judged]:
    """What may happen to each of `paths` (as the model gave them, relative to `work`), in their order. `for_card`: a card
    is about to ask, so what needs it may move too, with what is listed inside it. Reads the disk: never on the event
    loop."""
    work = Path(os.path.realpath(work))
    places = _Places(work)
    found = [_judge(asked, work, places) for asked in paths]
    folders = {one.path for one in found if one.is_folder and (one.verdict == INSIDE or for_card and one.verdict == CARD)}
    return [_with_its_folder(item, found[:n], folders) for n, item in enumerate(found)]


def _judge(asked, work: Path, places: _Places) -> Judged:
    text = str(asked).encode("utf-8", "replace").decode()             # half a character pair is no text: no name, no record
    if text != asked or not text.strip() or "\0" in text:
        return Judged(text, REFUSED, "it isn't a path")
    path = workspace_paths._home_expanded(asked)
    if path.name in ("", ".."):
        return Judged(asked, REFUSED, "it names no item of its own")
    path = Path(os.path.realpath((work / path).parent)) / path.name
    try:
        held = delete_to_trash._open_held(path.parent)
    except OSError as exc:
        return _unread(asked, exc, path)
    try:
        entry = os.lstat(path.name, dir_fd=held)
        folder = workspace_paths.fd_path(held)
        if folder is None:
            return Judged(asked, REFUSED, "where it is can't be told")
        path = folder / _own_name(folder / path.name)
        above = [_ident(one) for one in path.parents]
        ident, is_folder = (entry.st_dev, entry.st_ino), stat.S_ISDIR(entry.st_mode)
        inside = places.work in above and not places.broad
        why = places.refusal(path, ident, is_folder, above, inside)
        if why is None:
            delete_to_trash.trash_folder(path)            # NoTrash: this disk has none
            if not delete_to_trash.renames_excl(held):
                why = "this disk can't move it into its Trash without risking an item already there"
    except OSError as exc:
        return _unread(asked, exc, path)
    finally:
        os.close(held)
    if why is not None:
        return Judged(asked, REFUSED, why, path, ident, is_folder)
    rel = "/".join(path.parts[len(path.parts) - 1 - above.index(places.work):]) if inside else ""
    free = inside and not places.kept_from_commands().has(path, ident, above, is_folder)
    return Judged(asked, INSIDE if free else CARD, "", path, ident, is_folder, rel,
                  comes_back=is_folder and not places.comes_back.isdisjoint(above))


def _unread(asked: str, exc: OSError, path: Path) -> Judged:
    """An item that couldn't be looked at, with its path unless it isn't there: it may go with a listed folder."""
    return Judged(asked, REFUSED, _said(exc), None if isinstance(exc, _ABSENT) else path)


_ABSENT = (FileNotFoundError, NotADirectoryError)


def _said(exc: OSError) -> str:
    if isinstance(exc, _ABSENT):
        return "it isn't there (paths are taken as they are: no patterns)"
    return exc.strerror or str(exc)


def _own_name(path: Path) -> str:
    """The entry's name as the disk spells it. A hard link may answer with its file's other name: then as asked."""
    real = workspace_paths.name_on_disk(path)
    return real if real and workspace_paths._folded([real]) == workspace_paths._folded([path.name]) else path.name


def _with_its_folder(item: Judged, before: list[Judged], folders: set[Path]) -> Judged:
    """An item listed twice, or below another listed folder that may move, goes with that one. So does one that is refused
    by itself: its own reason stands only where that folder stays. What has no path isn't there, or is no path."""
    if item.path is None:
        return item
    top = next((folder for folder in reversed(item.path.parents) if folder in folders), None)
    if top is None and any(one.path == item.path for one in before):
        top = item.path
    return dataclasses.replace(item, within=top) if top is not None else item


# ── the card ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def look(path: Path, until: float) -> Seen:
    """Measures an item, a folder up to `until` (time.monotonic). Raises OSError when it isn't there."""
    info = os.lstat(path)
    is_folder = stat.S_ISDIR(info.st_mode)
    size, newest, content, whole, unread = 0 if is_folder else info.st_size, info.st_mtime_ns, 0, True, False
    listing, direct = None, 0
    folders = [str(path)] if is_folder else []
    while folders and whole:
        folder = folders.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if time.monotonic() > until:
                        whole = False
                        break
                    one = entry.stat(follow_symlinks=False)
                    newest, below = max(newest, one.st_mtime_ns), stat.S_ISDIR(one.st_mode)
                    if not below:
                        size += one.st_size
                    elif one.st_dev == info.st_dev:
                        folders.append(entry.path)
                    else:                                  # a disk mounted in it since it was judged: not all is counted
                        whole = False
                    if entry.name == _FINDERS and stat.S_ISREG(one.st_mode):
                        continue
                    # A folder's date isn't in it: the Finder's file changes that too, and all else that does is here.
                    content ^= hash((entry.path, one.st_ino, None if below else (one.st_size, one.st_mtime_ns)))
                    if folder == str(path):
                        direct ^= hash((entry.name, one.st_ino))
            if folder == str(path) and whole:
                listing = direct
        except OSError:
            unread = True
    return Seen(size, newest, info.st_mtime_ns, content, listing, whole, unread)


def _moving(judged: list[Judged]) -> list[Judged]:
    return [item for item in judged if item.verdict != REFUSED and item.within is None]


def look_at(judged: list[Judged], work: Path) -> Listed:
    """The list, judged for the work folder `work`, with what its card shows, in `LOOK_S` for all of it. An item that is
    gone by now isn't on the card."""
    moving, seen, start = _moving(judged), {}, time.monotonic()
    for n, item in enumerate(moving):
        now = time.monotonic()
        try:
            seen[item.path] = look(item.path, now + (start + LOOK_S - now) / (len(moving) - n))     # each its share
        except OSError as exc:
            judged = [dataclasses.replace(one, verdict=REFUSED, why=_said(exc)) if one is item else one for one in judged]
    return Listed(judged, seen, work)


def size_text(size: int, lang: str = "en") -> str:
    """As the Finder counts: thousands, not 1024s."""
    for unit, step in (("TB", 10 ** 12), ("GB", 10 ** 9), ("MB", 10 ** 6)):
        if size >= step:
            text = f"{size / step:.1f} {unit}"
            break
    else:
        text = f"{max(1, round(size / 1000)) if size else 0} KB"
    if lang == "fr":
        text = text.replace("B", "o")
    return text.replace(".", ",") if lang in ("es", "de", "fr") else text


def _size_shown(size: int, whole: bool, lang: str, key: str = "") -> str:
    from server.services import card_purpose
    said = size_text(size, lang)
    if not whole:
        said = card_purpose.heading("trashAtLeast", lang, size=said)
    return card_purpose.heading(key, lang, size=said) if key else said


def _path_shown(path: Path) -> str:
    """The path as a card shows it: what shows nothing or turns the text around is marked, a line break too. Not the
    narrow space the Mac itself writes in a screenshot's name."""
    from server.services import card_purpose
    return "\u202f".join(map(card_purpose.shown_code, _shown(path).split("\u202f"))).replace("\n", "[U+000A]").replace("\t", "[U+0009]")


def request(listed: Listed, why: str, lang: str):
    """The card's `permissions.Request`. Only its frame's `items` name what would move, and only a window shows them: the
    sentence that is stored and goes to the phone, the island and the Inbox says how many and how much."""
    from server.services import card_purpose, permissions
    from server.ws import protocol
    items = [{"size": _size_shown(seen.size, seen.whole and not seen.unread, lang, "trashNow" if item.comes_back else ""),
              "date": datetime.fromtimestamp(seen.newest / 10 ** 9).strftime("%Y-%m-%d"), "path": _path_shown(item.path),
              **({"changing": True} if item.comes_back else {}), **({"unread": True} if seen.unread else {})}
             for item in _moving(listed.judged) if (seen := listed.seen[item.path])]
    size, whole = _sum(listed.seen.values())
    runs_later = any(item.verdict == CARD and item.rel for item in _moving(listed.judged))

    def title(lang: str) -> str:
        ask = card_purpose.heading("trash" if len(items) > 1 else "trashOne", lang, count=len(items),
                                   size=_size_shown(size, whole, lang))
        return card_purpose.heading("trashRunsLater", lang, ask=ask) if runs_later else ask
    frame = protocol.propose_action(uuid.uuid4().hex, "trash", title(lang), "")
    return permissions.Request(kind="trash", target=title(lang), title=title(lang), model_title=title("en"), why=why,
                               once_only=True, frame={**frame, "items": items})


def _sum(seen: Iterable[Seen]) -> tuple[int, bool]:
    """How much it is together, and whether that is all of it."""
    seen = list(seen)
    return sum(one.size for one in seen), all(one.whole and not one.unread for one in seen)


#: This call's list, from its card's yes to its executor. The gate takes back the last call's before it does anything else.
_YES: ContextVar[Listed | None] = ContextVar("trash_yes", default=None)


def approve(listed: Listed | None) -> None:
    """The gate: the user's yes covers this list (None: no yes for this call)."""
    _YES.set(listed)


def changed(was: Judged, seen: Seen, now: Judged, seen_now: Seen) -> bool:
    """Whether an item isn't what its card showed any more. The one comparison there is: the same item always; in a place
    whose content comes back by itself (`_COMES_BACK`) that is enough for a folder; anywhere else a file's size and date
    too, and everything in a folder. Where the time ran out before all of a folder was seen, its own date, or that what
    is directly in it is the same. Never the Finder's own file (`_FINDERS`): a look into the folder writes it."""
    if (now.path, now.ident, now.is_folder, now.verdict) != (was.path, was.ident, was.is_folder, was.verdict):
        return True
    if was.comes_back and now.comes_back:
        return False
    if not seen.whole:
        return seen_now.own != seen.own and (seen.listing is None or seen_now.listing != seen.listing)
    if not was.is_folder:
        return seen_now != seen
    return (seen_now.content, seen_now.whole, seen_now.unread) != (seen.content, seen.whole, seen.unread)


# ── the move ─────────────────────────────────────────────────────────────────────────────────────────────────────────

NEEDS_CARD = ("outside the working folder (or with a whole home folder or disk as the working folder), and for what other "
              "programs run or load as settings (a repository's .git, editor and agent settings, git hooks), a delete needs "
              "the user's yes on a card, and this call had none for it. Tell the user its path")
CHANGED = ("it isn't as the card showed it any more (the item itself, its size or its date), so it was left. If an app is "
           "writing to it, the user can quit that app, and you can ask again")
NO_ANSWER = {"ok": False, "code": "no_answer",
             "error": f"Nothing was moved: a folder or disk these paths are on didn't answer within {JUDGE_S} seconds. Try "
                      "fewer items, or tell the user which disk it is."}
LATE = ("the move hadn't finished when the call's time ran out: it may still go to the Trash. Look whether it is still "
        "there before you say anything about it")
SLOW = "the folder or disk it is on didn't answer in time"
NOT_BY_OTHER_MEANS = ("Don't delete the rest with rm, mv or a script: tell the user which items are left or not certain, "
                      "and why.")
MOVED_NOTE = ("Tell the user how many items went to the Trash, how much that was ({size}) and where they were. Emptying the "
              "Trash frees the space and is their step.")


async def run(paths: list[str], work: Path) -> dict:
    """The tool call: judge the list, save the work folder for undo, move what may move one at a time: the inside items,
    or the list its card's yes covers. One result per item, never one for the list."""
    run_id = execution_context.current_run_id()
    started = time.monotonic()
    listed = _YES.get()
    judged = listed.judged if listed else await in_time(judge, paths, work)
    if judged is None:
        return dict(NO_ANSWER)
    work = listed.work if listed else work                # the folder the card was about, whatever is chosen by now
    moving = _moving(judged)
    if any(item.rel for item in moving):
        await checkpoints.ensure(run_id, [work])
    done: dict[Path, dict] = {}
    went: list[Seen] = []
    for item in moving:
        if time.monotonic() - started > STOP_AFTER_S:
            done[item.path] = {"result": "not tried", "why": "the call ran out of time"}
            continue
        shown = listed.seen[item.path] if listed else None
        try:
            why, now = await within(asyncio.to_thread(_again, item, shown, work, started, len(moving)),
                                    started + ANSWER_AFTER_S - time.monotonic())
        except TimeoutError:
            why, now = SLOW, None
        if why:
            done[item.path] = {"result": "not moved", "why": why}
            continue
        # a task of its own: a call that is stopped, or answers before it, still settles the row of the item it was moving
        move = asyncio.ensure_future(_take(run_id, work, item, now))
        ended, _ = await asyncio.wait({move}, timeout=started + ANSWER_AFTER_S - time.monotonic())
        done[item.path] = move.result() if ended else {"result": "unconfirmed", "why": LATE}
        if done[item.path]["result"] == "moved":
            done[item.path] |= _went(shown, now)
            went.append(now)
    items = []
    for item in judged:
        result = done.get(item.within or item.path)
        if item.within is not None and result and result["result"] == "moved":
            result = {"result": f"went with {_shown(item.within)}"}
        elif result is None or (item.verdict == REFUSED and result["result"] != "unconfirmed"):
            result = {"result": "not moved", "why": item.why or NEEDS_CARD}
        items.append({"path": _shown(item.path) if item.path else item.asked, **result})
    count = sum(one["result"] == "moved" for one in done.values())
    left = sum(item["result"] in ("not moved", "not tried") for item in items)
    unsure = sum(item["result"] == "unconfirmed" for item in items)
    short = "; ".join(([f"{left} of {len(items)} items did not go to the Trash as asked"] if left else [])
                      + ([f"for {unsure} of {len(items)} items it isn't certain yet"] if unsure else []))
    note = " ".join(([MOVED_NOTE.format(size=_size_shown(*_sum(went), "en"))] if count else [])
                    + ([NOT_BY_OTHER_MEANS] if short else []))
    return {"ok": not short, **({"error": short} if short else {}), "moved": count, "items": items, "note": note}


def _shown(path: Path) -> str:
    try:
        return f"~/{path.relative_to(Path.home())}"
    except ValueError:
        return str(path)


def _again(item: Judged, shown: Seen | None, work: Path, started: float, count: int) -> tuple[str, Seen | None]:
    """Right before its move an item is judged once more, as it is now, and compared with what its card showed. Why it is
    left ("": it goes), and what there is of it now."""
    (now,) = judge([str(item.path)], work)
    if now.verdict == REFUSED:
        return now.why, None
    if shown is None and now.verdict != INSIDE:
        return NEEDS_CARD, None
    compared = shown is not None and shown.whole and not item.comes_back
    try:
        seen = look(item.path, started + STOP_AFTER_S if compared else time.monotonic() + LOOK_S / count)
    except OSError as exc:
        return _said(exc), None
    # no card: `into_trash` holds the move to the very item that was judged
    return (CHANGED if shown is not None and changed(item, shown, now, seen) else ""), seen


def _went(shown: Seen | None, now: Seen) -> dict:
    """The size that really moved, and in words when it is more than double what a card showed."""
    size = _size_shown(now.size, now.whole and not now.unread, "en")
    if shown is None or not shown.whole or now.size <= 2 * shown.size:
        return {"size": size}
    return {"size": size, "grew": f"the card showed {size_text(shown.size)}: more than double that went to the Trash. "
                                  "Tell the user"}


async def _take(run_id: int | None, work: Path, item: Judged, now: Seen) -> dict:
    """One item to the Trash. Its row is written first, with the place it is about to take, and confirmed by the move: a
    crash at any moment leaves none in the Trash that nobody knows of. A move that didn't happen takes its row away."""
    inside = bool(item.rel)
    copy = await checkpoints.copy_of(run_id, work, item.rel, item.is_folder) if inside else "none"
    row, confirmed = None, True
    try:
        folder = await asyncio.to_thread(delete_to_trash.trash_folder, item.path)
        for name in delete_to_trash.numbered(item.path.name):
            try:
                row = await _planned(row, run_id, item, folder / name, copy, now)
            except Exception:  # noqa: BLE001 — whatever the reason: nothing goes to the Trash without its row
                logger.warning("move_to_trash: a row couldn't be written", exc_info=True)
                return {"result": "not moved", "why": "Arslan couldn't write down where it would go, so it was left"}
            try:
                trash = await asyncio.to_thread(_move, item, name)
            except FileExistsError:           # taken: the next one
                continue
            except delete_to_trash.Unconfirmed as exc:
                trash, confirmed = Path(exc.where), False
            break
        else:
            raise OSError(errno.ENOSPC, "no free name for it in the Trash")
    except OSError as exc:
        if row is not None:
            await _settled(delete(TrashedItem).where(TrashedItem.id == row))
        return {"result": "not moved", "why": _said(exc)}
    if confirmed:
        await _settled(update(TrashedItem).where(TrashedItem.id == row).values(confirmed=True, trash_path=str(trash)))
    try:
        if inside:
            await checkpoints.note_trashed(run_id, work, item.rel)
    except Exception:  # noqa: BLE001 — it has moved: the answer says where; undo then offers it without a tick
        logger.warning("move_to_trash: the undo record couldn't be brought up to date", exc_info=True)
    out = {"result": "moved" if confirmed else "unconfirmed", "trash": _shown(trash)}
    if not confirmed:
        out["why"] = "something was moved, but what is there now isn't the item that was checked"
    if copy != "whole":
        out["undo"] = {"part": "brings back only part of it; the rest is in the Trash",
                       "older": "brings back an earlier version of it; the newest is in the Trash",
                       "none": "can't bring it back; it is in the Trash"}[copy]
    return out


def _move(item: Judged, name: str) -> Path:
    held = delete_to_trash._open_held(item.path.parent)
    try:
        return delete_to_trash.into_trash(held, item.path.name, [name], expect=item.ident)
    finally:
        os.close(held)


# ── the record ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def _planned(row: int | None, run_id: int | None, item: Judged, place: Path, copy: str,
                   now: Seen) -> int:
    """The row of an item about to move to `place`: a new one, or `row` with its new place. Raises when it can't be
    written, also for a run that is over and erased, or whose conversation was deleted: nothing of it is written any more.
    (One erased while it goes on may still move items; their rows go when it ends, `run_redact.ended`.)"""
    from server.services import run_redact
    async with db_session.AsyncSessionLocal() as db:
        if row is not None:
            moved = await db.execute(update(TrashedItem).where(TrashedItem.id == row).values(trash_path=str(place)))
            await db.commit()
            if not moved.rowcount:
                raise LookupError("its row was erased")
            return row
        run = await db.get(Run, run_id) if run_id is not None else None
        if run is None:
            raise LookupError("its run isn't there any more")
        conversation = run.conversation_id
        new = TrashedItem(run_id=run_id, path=str(item.path), trash_path=str(place), inode=str(item.ident[1]),
                          is_folder=item.is_folder, confirmed=False, copy=copy,
                          size=now.size if now.whole and not now.unread else None)
        db.add(new)
        await db.flush()        # takes the write lock: an erase or a delete is over by now, or will find the row
        if sub_sessions.is_deleted(conversation, None) or (
                run_redact.was_erased(run_id) and not run_redact.erased_going(run_id)):
            raise LookupError("its details were erased, or its conversation deleted")
        await db.commit()
        return new.id


async def _settled(statement) -> None:
    """What the move came to, in its row. Where it can't be written, the row still says the place, and the look-up by
    identity (`_in_trash`) the rest."""
    try:
        async with db_session.AsyncSessionLocal() as db:
            await db.execute(statement)
            await db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("move_to_trash: a row couldn't be brought up to date", exc_info=True)


async def rows(db, run_ids: Iterable[int], *, copy_kept: bool) -> list[dict]:
    """What these runs moved to the Trash, for the undo box and the progress page. `in_trash`: whether it is there now
    ("there", "gone", or "unknown"), looked up now and never stored. `undo`: how much of it undo can bring back
    ("whole", "part", "none"); `copy_kept`: the runs' saved copies are still there."""
    from server.services.run_process import utc
    found = (await db.execute(select(TrashedItem).where(TrashedItem.run_id.in_(run_ids))
                              .order_by(TrashedItem.id))).scalars().all()

    def read() -> list[dict]:
        return [{"run_id": row.run_id, "path": row.path, "trash": row.trash_path, "is_folder": row.is_folder,
                 "at": utc(row.moved_at), "in_trash": state,
                 "undo": row.copy if copy_kept else "none"} for row in found if (state := _in_trash(row))]
    return await asyncio.to_thread(read)


def _in_trash(row: TrashedItem) -> str | None:
    """None: it never moved (Arslan ended between its row and its move, and it is where it was)."""
    if _is(row.trash_path, row.inode):
        return "there"
    if not row.confirmed:
        return None if _is(row.path, row.inode) else "unknown"
    try:
        os.lstat(row.trash_path)
    except (FileNotFoundError, NotADirectoryError):
        # a disk that isn't connected takes its Trash with it
        return "gone" if os.path.isdir(os.path.dirname(row.trash_path)) else "unknown"
    except OSError:
        return "unknown"
    return "gone"


def _is(path: str, inode: str) -> bool:
    try:
        return str(os.lstat(path).st_ino) == inode       # not the device: its number changes at a mount
    except OSError:
        return False


async def forget(db, run_ids) -> None:
    """The rows of these runs (a list, or a select of ids) go, as the other details of a run do. The caller commits."""
    await db.execute(delete(TrashedItem).where(TrashedItem.run_id.in_(run_ids)))
