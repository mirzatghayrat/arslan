"""The delete tool (spec 8.9, the owner's decision of 2026-12-22): what the model deletes goes to the Mac's Trash. It
takes literal paths, no patterns and no shell, and has one outcome for each: the Trash, or left where it is.

- `judge` says for each item whether it is inside the work folder (moved with no card: the Trash and, where a copy was
  saved, undo bring it back), needs the user's card, or is refused. It asks by identity (device and inode of the item
  and of every folder above it), never by spelling. Inside, it goes without a card exactly where a command in the sandbox
  could have done the same: what the sandbox keeps in place because other programs run it later
  (`command_sandbox.KeptFromCommands`) needs the card too.
- `run` moves the inside ones, one at a time, by the mover undo uses (`delete_to_trash.into_trash`): from the folder held
  open, only the very item that was judged, never over an item in the Trash, never to another disk. Finder's "Put Back"
  doesn't know these items, so each result names both places.
- `trashed_items` keeps one row per item (`TrashedItem`), written before it moves. The rows are details of their run:
  erasing the run's details (`run_redact`) or deleting its conversation takes them.

The card isn't built yet: until it is, an item that needs it isn't moved. Arslan takes nothing out of the Trash."""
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
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select, update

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

INSIDE, CARD, REFUSED = "inside", "card", "refused"

#: The home folder's own folders: never an item, and as the work folder too broad to delete in without the card.
_HOME_FOLDERS = ("Desktop", "Documents", "Downloads", "Library", "Pictures", "Movies", "Music", "Public", "Applications",
                 "Library/Mobile Documents/com~apple~CloudDocs")
#: Under ~/Library, only what is inside one of these may move.
_LIBRARY = ("Caches", "Logs", "Developer/Xcode/DerivedData", "Developer/Xcode/Archives",
            "Developer/Xcode/iOS DeviceSupport", "Developer/CoreSimulator/Caches")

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
        self.system = _idents(command_sandbox.SYSTEM_FOLDERS)
        self.broad = self.work in self.above_home | self.home_folders or os.path.ismount(work)
        self.kept: dict[Ident, str] = {}         # a folder or file that never moves -> what it is
        self.holds: dict[Ident, str] = {}        # each folder above one -> the same
        for label, paths in (
                ("Arslan's own data", [*command_sandbox.arslan_protected(), *command_sandbox.cap6b_folders()]),
                ("a place credentials are kept", [*command_sandbox.user_secrets(), *command_sandbox.unread_secrets()]),
                *((f"{app}'s own data", [folder]) for app, folder in command_sandbox.app_data_folders())):
            for path in paths:
                if (found := _ident(path)) is not None:
                    self.kept.setdefault(found, label)
                    for above in _idents(path.parents):
                        self.holds.setdefault(above, label)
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
        if not inside and any(part.casefold().endswith(".app") for part in path.parts):
            return "it is an application, or in one"
        if not inside and not is_folder and workspace_paths.is_never_copied_name(path.name):
            return "its name says it may hold secrets"
        return None


async def judged_in_time(paths: list, work: Path) -> list[Judged] | None:
    """`judge` off the event loop; None when it takes longer than `JUDGE_S` (the answer is then `NO_ANSWER`)."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(judge, paths, work), JUDGE_S)
    except TimeoutError:
        return None


def judge(paths: list, work: Path) -> list[Judged]:
    """What may happen to each of `paths` (as the model gave them, relative to `work`), in their order. Reads the disk:
    never on the event loop."""
    work = Path(os.path.realpath(work))
    places = _Places(work)
    found = [_judge(asked, work, places) for asked in paths]
    return [_with_its_folder(item, found[:n], found) for n, item in enumerate(found)]


def _judge(asked, work: Path, places: _Places) -> Judged:
    text = str(asked).encode("utf-8", "replace").decode()             # half a character pair is no text: no name, no record
    if text != asked or not text.strip() or "\0" in text:
        return Judged(text, REFUSED, "it isn't a path")
    path = workspace_paths._home_expanded(asked)
    if path.name in ("", ".."):
        return Judged(asked, REFUSED, "it names no item of its own")
    try:
        held = delete_to_trash._open_held(Path(os.path.realpath((work / path).parent)))
    except OSError as exc:
        return Judged(asked, REFUSED, _said(exc))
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
        return Judged(asked, REFUSED, _said(exc), path if path.is_absolute() else None)
    finally:
        os.close(held)
    if why is not None:
        return Judged(asked, REFUSED, why, path, ident, is_folder)
    rel = "/".join(path.parts[len(path.parts) - 1 - above.index(places.work):]) if inside else ""
    free = inside and not places.kept_from_commands().has(path, ident, above, is_folder)
    return Judged(asked, INSIDE if free else CARD, "", path, ident, is_folder, rel)


def _said(exc: OSError) -> str:
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return "it isn't there (paths are taken as they are: no patterns)"
    return exc.strerror or str(exc)


def _own_name(path: Path) -> str:
    """The entry's name as the disk spells it. A hard link may answer with its file's other name: then as asked."""
    real = workspace_paths.name_on_disk(path)
    return real if real and workspace_paths._folded([real]) == workspace_paths._folded([path.name]) else path.name


def _with_its_folder(item: Judged, before: list[Judged], everything: list[Judged]) -> Judged:
    """An item listed twice, or below another listed folder that may move, goes with that one. So does one that is refused
    by itself: its own reason stands only where that folder stays."""
    if item.ident is None:
        return item
    folders = {one.path for one in everything if one.verdict == INSIDE and one.is_folder}
    top = next((folder for folder in reversed(item.path.parents) if folder in folders), None)
    if top is None and any(one.path == item.path for one in before):
        top = item.path
    return dataclasses.replace(item, within=top) if top is not None else item


# ── the move ─────────────────────────────────────────────────────────────────────────────────────────────────────────

NEEDS_CARD = ("outside the working folder (or with a whole home folder or disk as the working folder), and for what other "
              "programs run or load as settings (a repository's .git, editor and agent settings, git hooks), a delete needs "
              "the user's yes on a card, and that card isn't there yet; tell the user its path, so they can delete it "
              "themselves")
NO_ANSWER = {"ok": False, "code": "no_answer",
             "error": f"Nothing was moved: a folder or disk these paths are on didn't answer within {JUDGE_S} seconds. Try "
                      "fewer items, or tell the user which disk it is."}
LATE = ("the move hadn't finished when the call's time ran out: it may still go to the Trash. Look whether it is still "
        "there before you say anything about it")
NOT_BY_OTHER_MEANS = "Don't delete the rest with rm, mv or a script: tell the user which items are left, and why."
MOVED_NOTE = ("Tell the user how many items went to the Trash and where they were. Emptying the Trash frees the space "
              "and is their step.")


async def run(paths: list[str], work: Path) -> dict:
    """The tool call: judge the list, save the work folder for undo, move the inside items one at a time. One result
    per item, never one for the list."""
    run_id = execution_context.current_run_id()
    started = time.monotonic()
    judged = await judged_in_time(paths, work)
    if judged is None:
        return dict(NO_ANSWER)
    moving = [item for item in judged if item.verdict == INSIDE and item.within is None]
    if moving:
        await checkpoints.ensure(run_id, [work])
    done: dict[Path, dict] = {}
    for item in moving:
        if time.monotonic() - started > STOP_AFTER_S:
            done[item.path] = {"result": "not tried", "why": "the call ran out of time"}
            continue
        # a task of its own: a call that is stopped, or answers before it, still settles the row of the item it was moving
        move = asyncio.ensure_future(_take(run_id, work, item))
        ended, _ = await asyncio.wait({move}, timeout=started + ANSWER_AFTER_S - time.monotonic())
        done[item.path] = move.result() if ended else {"result": "unconfirmed", "why": LATE}
    items = []
    for item in judged:
        result = done.get(item.within or item.path)
        if item.within is not None and result and result["result"] == "moved":
            result = {"result": f"went with {_shown(item.within)}"}
        elif result is None or (item.verdict == REFUSED and result["result"] != "unconfirmed"):
            result = {"result": "not moved", "why": item.why or NEEDS_CARD}
        items.append({"path": _shown(item.path) if item.path else item.asked, **result})
    count = sum(one["result"] == "moved" for one in done.values())
    left = sum(item["result"] in ("not moved", "not tried", "unconfirmed") for item in items)
    note = " ".join(([MOVED_NOTE] if count else []) + ([NOT_BY_OTHER_MEANS] if left else []))
    return {"ok": not left, **({"error": f"{left} of {len(items)} items did not go to the Trash as asked"} if left else {}),
            "moved": count, "items": items, "note": note}


def _shown(path: Path) -> str:
    try:
        return f"~/{path.relative_to(Path.home())}"
    except ValueError:
        return str(path)


async def _take(run_id: int | None, work: Path, item: Judged) -> dict:
    """One item to the Trash. Its row is written first, with the place it is about to take, and confirmed by the move: a
    crash at any moment leaves none in the Trash that nobody knows of. A move that didn't happen takes its row away."""
    copy = await checkpoints.copy_of(run_id, work, item.rel, item.is_folder)
    row, confirmed = None, True
    try:
        folder = await asyncio.to_thread(delete_to_trash.trash_folder, item.path)
        for name in delete_to_trash.numbered(item.path.name):
            try:
                row = await _planned(row, run_id, item, folder / name, copy)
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

async def _planned(row: int | None, run_id: int | None, item: Judged, place: Path, copy: str) -> int:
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
                          is_folder=item.is_folder, confirmed=False, copy=copy)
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
