"""#1193: a project's folder is reopened only as the folder the user chose.

With "Desktop, Documents and Downloads" off, each active project's folder stays readable to sandboxed commands, verify,
the window's reader and the folder rules. Before, its `workspace_ref` was resolved again on every use, so a sandboxed
command that put a link in the folder's place (or above it) got that link's target reopened: Documents, another app's
data such as Messages. Now:

- **Recorded once, under one rule.** When the user saves the project (create, edit, un-archive), and at start-up for a
  project with no record, the folder's real path and identity (volume UUID, inode) are stored in the settings table as
  `project_folder_pin:<project id>` = {real, vol_uuid, ino, text}. No migration: an older Arslan opens the database and
  ignores the keys. The rule: a folder reached through any link but the system's own (/tmp, /var, /etc) is never
  recorded, wherever it leads; nor one at or inside Arslan's own data, your keys and secrets, or another app's data.
  A save that names such a path is refused with the real path shown; at start-up or un-archive it isn't recorded and
  the folder isn't reopened.
- **Reopened only as recorded.** At each use the stored real path is opened with no link in any component, and inside
  Desktop, Documents or Downloads it must still be the same folder (volume UUID and inode: the device number changes
  with mount order). It is then handed on as that path, never resolved again. A folder that fails is left out, the
  command still runs, and the step says why and how the user chooses it again.
- **A record that no longer matches is never a reason to fall back to the path.** It is ignored, then removed at the
  next save or start-up (its project gone or archived, or `workspace_ref` changed outside Arslan).
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select

PREFIX = "project_folder_pin:"
#: The links macOS itself makes at the root; a path may differ from its real form only through these. Elsewhere they
#: are real folders (#1205 audit F3).
_SYSTEM_LINKS = ("/tmp", "/var", "/etc") if sys.platform == "darwin" else ()


class Refused(Exception):
    """A folder the rule never records: `code` is `project_folder_through_link` or `project_folder_protected`."""

    def __init__(self, code: str, real: Path, why: str):
        super().__init__(why)
        self.code, self.real, self.why = code, real, why


def _literal(text: str) -> Path:
    path = Path(os.path.abspath(os.path.expanduser(text.strip())))
    for link in _SYSTEM_LINKS:
        if str(path) == link or str(path).startswith(link + "/"):
            return Path("/private" + str(path))
    return path


def identities(paths) -> set[tuple[int, int]]:
    """(st_dev, st_ino) of each existing path: a folder judged by identity, whatever its spelling (#1205 audit F1)."""
    found = set()
    for path in paths:
        try:
            st = os.stat(path)
        except OSError:
            continue
        found.add((st.st_dev, st.st_ino))
    return found


def holds(path: Path, ids: set, *, below: tuple[int, int] | None = None) -> bool:
    """Whether `path`, or a folder above it, is one of `ids`, by identity: a case, Unicode-form or
    /System/Volumes/Data spelling of a closed folder is that folder. With `below` (a root's identity), only up to and
    not including that root: a closed place strictly below it."""
    here = Path(path)
    while True:
        try:
            st = os.stat(here)
        except OSError:
            st = None
        if st is not None:
            if below is not None and (st.st_dev, st.st_ino) == below:
                return False
            if (st.st_dev, st.st_ino) in ids:
                return True
        if here.parent == here:
            return False
        here = here.parent


def _protected(real: Path) -> str | None:
    """What Arslan never opens for a project, by where it is (by identity): its own data, keys and secrets, another
    app's data."""
    from server.services import command_sandbox
    if command_sandbox.in_a_restore(real) or holds(real, identities(command_sandbox.arslan_data())):
        return "it is Arslan's own data"
    if holds(real, identities(command_sandbox.user_secrets())):
        return "it holds your keys and secrets"
    for app, folder in command_sandbox.app_data_folders():
        if holds(real, identities([folder])):
            return f"it is {app}'s private data"
    return None


def judge(text: str) -> Path:
    """The folder's real path when the rule lets it be recorded; Refused otherwise."""
    literal = _literal(text)
    real = Path(os.path.realpath(literal))
    if real != literal:
        raise Refused("project_folder_through_link", real,
                      f"this path goes through a link and leads to {real}. If that is the folder you mean, enter it "
                      "directly")
    if why := _protected(real):
        raise Refused("project_folder_protected", real, f"Arslan doesn't use this folder for a project: {why}")
    return real


_ATTR_BIT_MAP_COUNT, _ATTR_VOL_INFO, _ATTR_VOL_UUID = 5, 0x80000000, 0x00040000


class _AttrList(ctypes.Structure):
    _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16), ("commonattr", ctypes.c_uint32),
                ("volattr", ctypes.c_uint32), ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32),
                ("forkattr", ctypes.c_uint32)]


def volume_uuid(fd: int) -> str | None:
    """The UUID of the volume holding the folder open on `fd` (`fgetattrlist` ATTR_VOL_UUID, on the descriptor, so no
    window between the open and the read); None where there is none (devfs, a failure, not macOS)."""
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "fgetattrlist"):
        return None
    wanted = _AttrList(bitmapcount=_ATTR_BIT_MAP_COUNT, volattr=_ATTR_VOL_INFO | _ATTR_VOL_UUID)
    buf = ctypes.create_string_buffer(64)
    if libc.fgetattrlist(fd, ctypes.byref(wanted), buf, ctypes.c_size_t(len(buf)), ctypes.c_uint(0)) != 0:
        return None
    if int.from_bytes(buf.raw[:4], "little") < 20 or buf.raw[4:20] == bytes(16):
        return None
    return str(uuid.UUID(bytes=buf.raw[4:20]))


def _closed_places() -> list[Path]:
    """Desktop, Documents and Downloads, whatever the setting is now: inside them a folder's identity is checked."""
    from server.services import workspace_paths
    return [Path(os.path.realpath(p)) for p in workspace_paths.green_roots()]


def _inside_closed(real: Path) -> bool:
    return holds(real, identities(_closed_places()))


def _held(real: Path) -> tuple[int, os.stat_result, str | None]:
    """The folder at `real` opened with no link in any component, its fstat and its volume UUID. OSError otherwise."""
    from server.services import root_pin
    fd = root_pin.open_folder(str(real))
    try:
        return fd, os.fstat(fd), volume_uuid(fd)
    except BaseException:
        os.close(fd)
        raise


async def _set(db, project_id: str, value: dict | None) -> None:
    from server.db.models import Setting
    await db.execute(delete(Setting).where(Setting.key == PREFIX + project_id))
    if value is not None:
        db.add(Setting(key=PREFIX + project_id, value=json.dumps(value)))


async def record(db, project, *, typed: bool) -> str | None:
    """After a save of `project` (or at start-up): record its folder under the rule, or remove the record. `typed`: the
    user entered this path now, so a refusal goes back to them (Refused); otherwise (an un-archive, another field
    edited, start-up) nothing is recorded and the cause comes back as a note."""
    text = (project.workspace_ref or "").strip()
    _REFUSED.discard((project.id, text))            # a save, or the start-up, decides again
    if project.status != "active" or not text:
        await _set(db, project.id, None)
        return None
    try:
        real = judge(text)
    except Refused as exc:
        if typed:
            raise
        await _set(db, project.id, None)
        return note(project.name, text, _cause(exc))
    try:
        fd, st, vol = _held(real)
    except OSError:
        await _set(db, project.id, None)      # not there yet: recorded on its first use once it is (`opened`)
        return note(project.name, text, _NOT_YET) if _missing(text) else None
    from server.services import workspace_paths
    # #1205 audit F1: recorded as the system names the folder held (F_GETPATH), not as typed: `~/documents/proj` on a
    # case-folding disk is ~/Documents/proj, and the profile, the roots and every closed check then see that spelling
    where = workspace_paths.fd_path(fd)
    os.close(fd)
    if where is None:
        await _set(db, project.id, None)
        return None
    if why := _protected(where):
        if typed:
            raise Refused("project_folder_protected", where, f"Arslan doesn't use this folder for a project: {why}")
        await _set(db, project.id, None)
        return note(project.name, text, why)
    await _set(db, project.id, {"real": str(where), "vol_uuid": vol, "ino": st.st_ino, "text": text})
    return None


async def startup(db) -> None:
    """Before any command or request: remove records whose project is gone, archived or no longer names that path, and
    record, under the same rule, each active project's folder that has none (a legacy one, or after an older Arslan)."""
    from server.db.companion_models import Project
    from server.db.models import Setting
    projects = {p.id: p for p in (await db.execute(select(Project))).scalars()}
    pins = {row.key[len(PREFIX):]: row.value for row in
            (await db.execute(select(Setting).where(Setting.key.like(PREFIX + "%")))).scalars()}
    for pid, raw in pins.items():
        project = projects.get(pid)
        if project is None or project.status != "active" or _load(raw).get("text") != (project.workspace_ref or "").strip():
            await _set(db, pid, None)
            pins[pid] = None
    for pid, project in projects.items():
        if project.status == "active" and (project.workspace_ref or "").strip() and pins.get(pid) is None:
            await record(db, project, typed=False)


def _load(raw) -> dict:
    try:
        value = json.loads(raw or "")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


@dataclass
class Opened:
    project_id: str
    name: str
    real: Path
    identity: tuple[int, int]            # (st_dev, st_ino) now: what `root_pin.check` compares right before a spawn


_REPLACED = "since it was chosen it was replaced, moved or became a link, or this Mac was restored or migrated"
_NOT_YET = "it doesn't exist yet; Arslan opens it once it's there"


def _missing(text: str) -> bool:
    return not os.path.lexists(_literal(text))


#: (project id, folder text) the rule refused on a first use: not tried again until a save or a restart (#1205 round 2:
#: `roots()` runs on every read, and each try was a write).
_REFUSED: set[tuple[str, str]] = set()


async def _record_now(project_id: str) -> dict | None:
    """Record a project's folder under the rule (`record`, not typed) and return the record, or None. It writes in a
    session of its own, so a caller must not hold an uncommitted write on the database at the time (SQLite would wait
    on that write, then fail with "database is locked"); `opened`'s callers only read."""
    from server.db import session as db_session
    from server.db.companion_models import Project
    from server.db.models import Setting
    async with db_session.AsyncSessionLocal() as db:
        project = await db.get(Project, project_id)
        if project is None:
            return None
        await record(db, project, typed=False)
        await db.commit()
        value = await db.scalar(select(Setting.value).where(Setting.key == PREFIX + project_id))
    return _load(value) if value else None


async def opened(db, *, project_ids=None) -> tuple[list[Opened], list[str]]:
    """Each active project's folder as recorded and still that folder, and a note for each one left out."""
    from server.db.companion_models import Project
    from server.db.models import Setting
    query = select(Project).where(Project.status == "active", Project.workspace_ref.is_not(None))
    if project_ids is not None:
        query = query.where(Project.id.in_(list(project_ids)))
    projects = [p for p in (await db.execute(query)).scalars() if (p.workspace_ref or "").strip()]
    pins = {row.key[len(PREFIX):]: _load(row.value) for row in (await db.execute(select(Setting).where(
        Setting.key.in_([PREFIX + p.id for p in projects])))).scalars()}
    found, notes = [], []
    for project in projects:
        text = project.workspace_ref.strip()
        pin = pins.get(project.id) or {}
        if not pin:
            # #1205 round 1 (P2): never recorded, as when the folder didn't exist yet at the save: recorded now, under
            # the same rule as a save (no link, not a protected place), in a session of its own
            pin = None if (project.id, text) in _REFUSED else await _record_now(project.id)
            if pin is None and _missing(text):
                notes.append(note(project.name, text, _NOT_YET))
                continue
            if pin is None:
                _REFUSED.add((project.id, text))
            pin = pin or {}
        if pin.get("text") != text or not pin.get("real"):       # not recordable, or recorded for another path
            try:
                judge(text)
                cause, real = (_REPLACED if pin else "it hasn't been confirmed since this update"), None
            except Refused as exc:
                cause, real = _cause(exc), None
            notes.append(note(project.name, text, cause, real))
            continue
        real = Path(pin["real"])
        if why := _protected(real):
            notes.append(note(project.name, text, why))
            continue
        try:
            fd, st, vol = _held(real)
        except OSError:
            notes.append(note(project.name, text, _REPLACED))
            continue
        os.close(fd)
        if _inside_closed(real):
            if vol is None or pin.get("vol_uuid") is None:
                notes.append(note(project.name, text, "its disk doesn't report an identity Arslan can check"))
                continue
            if (vol, st.st_ino) != (pin["vol_uuid"], pin.get("ino")):
                notes.append(note(project.name, text, _REPLACED))
                continue
        found.append(Opened(project.id, project.name, real, (st.st_dev, st.st_ino)))
    return found, notes


async def folder(db, project) -> Path | None:
    """One project's folder for the window and the project's own readers (its files, its rules, its repo), as
    `opened` judges it; None when it isn't reopened."""
    found, _ = await opened(db, project_ids=[project.id])
    return found[0].real if found else None


_NOTICED: set[tuple[str, str, str]] = set()


async def turn_notice(db, conversation_id: str | None) -> str:
    """Once per conversation (and per folder text): the conversation's project folder isn't reopened, and why, for
    the model to tell the user. Arslan's own words, never a folder's content; "" when there is nothing to say."""
    from server.db.companion_models import ConversationContext, Project
    if not conversation_id:
        return ""
    ctx = await db.get(ConversationContext, conversation_id)
    project = await db.get(Project, ctx.project_id) if ctx is not None and ctx.project_id else None
    text = (project.workspace_ref or "").strip() if project is not None and project.status == "active" else ""
    if not text or (conversation_id, project.id, text) in _NOTICED:
        return ""
    _, notes = await opened(db, project_ids=[project.id])
    if not notes:
        return ""
    _NOTICED.add((conversation_id, project.id, text))
    return f"<project_folder_note>{notes[0].replace('for this command', 'in this conversation')}</project_folder_note>"


_LINKED = ("a link was put where the folder was, or on the way to it, and Arslan doesn't follow it. They check the "
           "folder in Finder and choose it again")


def _cause(exc: Refused) -> str:
    """A refusal's cause for a note built at use or at start-up (#1205 round 2, N1-N3): never where a link leads.
    Anyone who can write the folder chose that target: it could be a forged line for the turn, advice to open a closed
    folder, or the target of a link inside a folder the sandbox closes. Only a save the user typed names it (422)."""
    return _LINKED if exc.code == "project_folder_through_link" else exc.why


def _plain(text: str) -> str:
    """Folder text for a note: no tag, control character or line break, and no frame marker (`untrusted`)."""
    from server.orchestrator import untrusted
    # angle brackets and their look-alikes (fullwidth, single guillemets, CJK angle brackets) all go
    text = "".join(ch for ch in str(text) if ch.isprintable() and ch not in "<>\uff1c\uff1e\u2039\u203a\u3008\u3009")
    return untrusted._strip_injection(text)


def note(name: str, path: str, cause: str, real: Path | None = None) -> str:
    """What the model reads on the step, and tells the user (#1193 round 4). Every part that comes from a folder or
    the user is made plain (`_plain`); `real` is never set from a link's target (`_cause`)."""
    name, path = _plain(name), _plain(path)
    tail = (f" (if the folder is reached through a link, they enter its real path: {_plain(real)})"
            if real is not None else "")
    return (f"{name}'s folder ({path}) was not opened for this command: {_plain(cause)}. Don't change the project's "
            "folder or recreate it yourself, and don't work around this; tell the user. To use the folder again they "
            f"open Projects › {name} › Edit project, check \"Which folder?\" and Save{tail}.")
