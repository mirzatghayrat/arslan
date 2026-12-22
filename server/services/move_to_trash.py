"""The delete tool (spec 8.9, the owner's decision of 2026-12-22): what the model deletes goes to the Mac's Trash. It
takes literal paths, no patterns and no shell, and has one outcome for each: the Trash, or left where it is.

- `judge` says for each item whether it is inside the work folder (moved with no card: the Trash and, where a copy was
  saved, undo bring it back), needs the user's card, or is refused. It asks by identity (device and inode of the item
  and of every folder above it), never by spelling.
- `run` moves the inside ones, one at a time, by the mover undo uses (`delete_to_trash.into_trash`): from the folder held
  open, only the very item that was judged, never over an item in the Trash, never to another disk. Finder's "Put Back"
  doesn't know these items, so each result names both places.
- `trashed_items` keeps one row per item (`TrashedItem`), written as soon as it has moved. The rows are details of their
  run: erasing the run's details (`run_redact`) or deleting its conversation takes them.

The card isn't built yet: until it is, an item that needs it isn't moved. Arslan takes nothing out of the Trash."""
from __future__ import annotations

import asyncio
import dataclasses
import os
import stat
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select

from server.db import session as db_session
from server.db.models import Run, TrashedItem
from server.services import checkpoints, delete_to_trash, execution_context, sub_sessions, workspace_paths

MAX_ITEMS = 200
#: No new item is started after this long; the tool call itself ends at TIMEOUT_S.
STOP_AFTER_S, TIMEOUT_S = 90, 120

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
    rel: str = ""                       # inside: below the work folder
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


class _Places:
    """The folders an item is judged against, read once for a list."""

    def __init__(self, work: Path) -> None:
        from server.services import command_sandbox
        home = Path.home()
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


def judge(paths: list, work: Path) -> list[Judged]:
    """What may happen to each of `paths` (as the model gave them, relative to `work`), in their order. Reads the disk:
    never on the event loop."""
    work = Path(os.path.realpath(work))
    places = _Places(work)
    found = [_judge(asked, work, places) for asked in paths]
    return [_with_its_folder(item, found[:n], found) for n, item in enumerate(found)]


def _judge(asked, work: Path, places: _Places) -> Judged:
    if not isinstance(asked, str) or not asked.strip() or "\0" in asked:
        return Judged(str(asked), REFUSED, "it isn't a path")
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
    return Judged(asked, INSIDE if inside else CARD, "", path, ident, is_folder, rel)


def _said(exc: OSError) -> str:
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return "it isn't there (paths are taken as they are: no patterns)"
    return exc.strerror or str(exc)


def _own_name(path: Path) -> str:
    """The entry's name as the disk spells it. A hard link may answer with its file's other name: then as asked."""
    real = workspace_paths.name_on_disk(path)
    return real if real and workspace_paths._folded([real]) == workspace_paths._folded([path.name]) else path.name


def _with_its_folder(item: Judged, before: list[Judged], everything: list[Judged]) -> Judged:
    """An item listed twice, or below another listed folder that may move, goes with that one."""
    if item.verdict == REFUSED:
        return item
    folders = {one.path for one in everything if one.verdict == item.verdict and one.is_folder}
    top = next((folder for folder in reversed(item.path.parents) if folder in folders), None)
    if top is None and any(one.path == item.path for one in before):
        top = item.path
    return dataclasses.replace(item, within=top) if top is not None else item


# ── the move ─────────────────────────────────────────────────────────────────────────────────────────────────────────

NEEDS_CARD = ("outside the working folder (or with a whole home folder or disk as the working folder) a delete needs the "
              "user's yes on a card, and that card isn't there yet; tell the user its path, so they can delete it "
              "themselves")
NOT_BY_OTHER_MEANS = "Don't delete the rest with rm, mv or a script: tell the user which items are left, and why."
MOVED_NOTE = ("Tell the user how many items went to the Trash and where they were. Emptying the Trash frees the space "
              "and is their step.")


async def run(paths: list[str], work: Path) -> dict:
    """The tool call: judge the list, save the work folder for undo, move the inside items one at a time. One result
    per item, never one for the list."""
    run_id = execution_context.current_run_id()
    started = time.monotonic()
    judged = await asyncio.to_thread(judge, paths, work)
    moving = [item for item in judged if item.verdict == INSIDE and item.within is None]
    if moving:
        await checkpoints.ensure(run_id, [work])
    done: dict[Path, dict] = {}
    stopped = ""
    for item in moving:
        if not stopped and time.monotonic() - started > STOP_AFTER_S:
            stopped = "the call ran out of time"
        if stopped:
            done[item.path] = {"result": "not tried", "why": stopped}
            continue
        # shielded: a call that is stopped here still writes down the item it was moving
        done[item.path] = await asyncio.shield(asyncio.ensure_future(_take(run_id, work, item)))
        if "recorded" in done[item.path]:
            stopped = "the item before it couldn't be written down"
    items = []
    for item in judged:
        if item.within is not None and item.within in done:
            result = done[item.within]
            if result["result"] == "moved":
                result = {"result": f"went with {_shown(item.within)}"}
        elif item.verdict == INSIDE:
            result = done[item.path]
        else:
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
    """One item to the Trash, then its row and what undo needs to know."""
    copy = await checkpoints.copy_of(run_id, work, item.rel, item.is_folder)
    try:
        trash, confirmed = await asyncio.to_thread(_move, item), True
    except delete_to_trash.Unconfirmed as exc:
        trash, confirmed = Path(exc.where), False
    except OSError as exc:
        return {"result": "not moved", "why": _said(exc)}
    out = {"result": "moved" if confirmed else "unconfirmed", "trash": _shown(trash)}
    if not confirmed:
        out["why"] = "something was moved, but what is there now isn't the item that was checked"
    if copy != "whole":
        out["undo"] = ("brings back only part of it; the rest is in the Trash" if copy == "part"
                       else "can't bring it back; it is in the Trash")
    try:
        await checkpoints.note_trashed(run_id, work, item.rel)
        await _record(run_id, item, trash, confirmed, copy)
    except Exception:  # noqa: BLE001 — it has moved: the answer says where, and nothing more is moved unrecorded
        out["recorded"] = "no: Arslan's own list of what went to the Trash doesn't show it"
    return out


def _move(item: Judged) -> Path:
    held = delete_to_trash._open_held(item.path.parent)
    try:
        return delete_to_trash.into_trash(held, item.path.name, expect=item.ident)
    finally:
        os.close(held)


# ── the record ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def _record(run_id: int | None, item: Judged, trash: Path, confirmed: bool, copy: str) -> None:
    if run_id is None:
        return
    async with db_session.AsyncSessionLocal() as db:
        run = await db.get(Run, run_id)
        if run is None or sub_sessions.is_deleted(run.conversation_id, None):
            return                      # its conversation was deleted while it ran: nothing of it is written any more
        db.add(TrashedItem(run_id=run_id, path=str(item.path), trash_path=str(trash),
                           inode=str(item.ident[1]), is_folder=item.is_folder, confirmed=confirmed, copy=copy))
        await db.commit()


async def rows(db, run_id: int, *, copy_kept: bool) -> list[dict]:
    """What this run moved to the Trash, for the undo box and the progress page. `in_trash`: whether it is there now
    ("there", "gone", or "unknown"), looked up now and never stored. `undo`: how much of it undo can bring back
    ("whole", "part", "none"); `copy_kept`: the run's saved copy is still there."""
    from server.services.run_process import utc
    found = (await db.execute(select(TrashedItem).where(TrashedItem.run_id == run_id)
                              .order_by(TrashedItem.id))).scalars().all()

    def read() -> list[dict]:
        return [{"path": row.path, "trash": row.trash_path, "is_folder": row.is_folder,
                 "at": utc(row.moved_at), "in_trash": _in_trash(row),
                 "undo": row.copy if copy_kept else "none"} for row in found]
    return await asyncio.to_thread(read)


def _in_trash(row: TrashedItem) -> str:
    if not row.confirmed:
        return "unknown"
    try:
        info = os.lstat(row.trash_path)
    except (FileNotFoundError, NotADirectoryError):
        # a disk that isn't connected takes its Trash with it
        return "gone" if os.path.isdir(os.path.dirname(row.trash_path)) else "unknown"
    except OSError:
        return "unknown"
    return "there" if str(info.st_ino) == row.inode else "gone"       # not the device: its number changes at a mount


async def forget(db, run_ids) -> None:
    """The rows of these runs (a list, or a select of ids) go, as the other details of a run do. The caller commits."""
    await db.execute(delete(TrashedItem).where(TrashedItem.run_id.in_(run_ids)))
