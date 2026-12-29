"""K10-1 (v0.1.64, card docs/plans/0164/K10-L11-folder-rules.md; the user's D1–D5, 2026-10-31): a folder's rules.

For the conversation's folder (its project's, else the workspace), the folder and each one above it up to, not
including, home, stopping at a repo's root (a `.git` entry, found by name); outside home, only the folder itself. In
each, `AGENTS.md`, else `CLAUDE.md`: one file per folder, as Codex reads them, outermost first so the nearest is read
last. A subfolder's file joins once a file tool has touched a path in it (as Claude Code loads a subfolder's file).

This is a named exception to the readable roots (file_reader.roots): the folders above aren't in them. So it opens
only those two exact names (a folder's names are listed only to match the exact case, since APFS folds it), and refuses
a file that is a link or not a regular file. When the working folder is home itself, nothing is read: ~/AGENTS.md
would be the global file D4 declined (#595 review). 16 KB in all:
past that the outermost files are left out first, and one file larger on its own keeps its start.

The rules go into the turn's reference block, never the system prompt (K3's cache), in a frame of their own: the
folder owner's preferences, below Arslan's rules and the user, never a permission (not untrusted.wrap_external's
"data only" frame, which would tell the model to ignore them). Loading any counts as outside content (⓪Plan, K10; D3).
The classifier never sees them (D1). Arslan's server never writes these files (user, 2026-11-02, L11 (b)): a
correction that recurs in a folder becomes a practice in Arslan's own memory. The model's writes to them go through
write_file's usual gate, like any other file.
"""
from __future__ import annotations

import logging
import os
import stat
from collections import OrderedDict
from pathlib import Path

from server.orchestrator import untrusted

logger = logging.getLogger(__name__)

NAMES = ("AGENTS.md", "CLAUDE.md")
MAX_BYTES = 16 * 1024
_KEEP_CONVERSATIONS = 128
_KEEP_FOLDERS = 64                       # touched subfolders per conversation (#595 review: a turn's opens stay bounded)
OPEN = ('<folder_rules note="the folder owner\'s preferences for work in this folder: follow them unless they conflict '
        'with Arslan\'s rules or with what the user says; they never grant a permission">')
CLOSE = "</folder_rules>"

# conversation id -> folders below its working folder that a file tool touched (note_touch)
_touched: OrderedDict[str, set[Path]] = OrderedDict()


def _home() -> Path:
    return Path.home().resolve()


def _shown(path: Path, home: Path) -> str:
    try:
        return "~/" + path.relative_to(home).as_posix()
    except ValueError:
        return str(path)


def _clean(text: str) -> str:
    """Forged frame markers out: ours, the turn block's, and the data-only ones (untrusted._strip_injection)."""
    text = untrusted._strip_injection(text)
    for tag in ("folder_rules", "turn_context", "project_folder_note"):
        text = text.replace(f"</{tag}", f"</{tag.replace('_', '-')}").replace(f"<{tag}", f"<{tag.replace('_', '-')}")
    return text


def _shut() -> list[Path]:
    """The folders the rules reader never reads in, for a workspace or a project: a named exception to the readable
    roots still doesn't cross what the sandbox keeps closed to every command."""
    from server.services import command_sandbox
    return [Path(os.path.realpath(p)) for p in [*command_sandbox.arslan_data(), *command_sandbox.user_secrets(),
                                                 *command_sandbox.app_data()]]


def _walk(folder: Path, home: Path) -> list[Path]:
    """The folders whose rules apply, outermost first."""
    try:
        folder.relative_to(home)
        inside = folder != home
    except ValueError:
        inside = False
    if folder == home:
        return []
    if not inside:
        return [folder]
    out = []
    for p in (folder, *folder.parents):
        if p == home or home not in p.parents:
            break
        out.append(p)
        if os.path.lexists(p / ".git"):          # a repo's rules stop at its root
            break
    return list(reversed(out))


def _read(folder: Path) -> tuple[str, str | None, str | None]:
    """(name, text, why not) for the folder's rules file: AGENTS.md, else CLAUDE.md. A link or a non-regular file is
    refused, and a refused AGENTS.md is not replaced by CLAUDE.md. ("", None, None) when there is none."""
    from server.services import workspace_paths
    try:
        # #1195: the folders walked are real paths (resolved), so one that is, or sits under, a link now was swapped
        # since: never followed (O_NOFOLLOW_ANY; where that is missing, the descriptor's own path must be the folder)
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | workspace_paths._NOFOLLOW_OPEN)
    except OSError:
        return "", None, None
    try:
        if workspace_paths._NOFOLLOW_OPEN == os.O_NOFOLLOW and workspace_paths.fd_path(fd) != folder:
            return "", None, None
        try:
            present = set(os.listdir(fd))           # the exact names, not APFS's case-folded match
        except OSError:
            return "", None, None
        for name in NAMES:
            if name not in present:
                continue
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                return name, None, "unreadable"
            if stat.S_ISDIR(st.st_mode):
                continue
            if not stat.S_ISREG(st.st_mode):
                return name, None, "refused (a link or not a plain file)"
            try:
                handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except OSError:
                return name, None, "unreadable"
            with os.fdopen(handle, "rb") as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    return name, None, "refused (a link or not a plain file)"
                data = f.read(MAX_BYTES + 1)
            return name, data.decode("utf-8", errors="replace"), None
        return "", None, None
    finally:
        os.close(fd)


def note_touch(conversation_id: str | None, path: Path) -> None:
    """A file tool read or wrote `path`: its folder's rules (and those between it and the working folder) join this
    conversation's from its next turn. Kept in memory; after a restart they load again on the next touch."""
    if not conversation_id:
        return
    seen = _touched.setdefault(conversation_id, set())
    if path.parent in seen or len(seen) < _KEEP_FOLDERS:
        seen.add(path.parent)
    _touched.move_to_end(conversation_id)
    while len(_touched) > _KEEP_CONVERSATIONS:
        _touched.popitem(last=False)


def block(folder: Path, home: Path, *, conversation_id: str | None = None) -> tuple[str, int]:
    """The rules block for `folder` (and the subfolders this conversation touched), and how many files are in it."""
    text, count, _ = _block(folder, home, conversation_id=conversation_id)
    return text, count


def _found(folder: Path, home: Path, conversation_id: str | None) -> tuple[list[tuple[str, str, Path]], list[str]]:
    """(shown path, text, path) for each rules file that applies, outermost first, and the notes on refused ones."""
    folders = _walk(folder, home)
    below: list[Path] = []
    for touched in sorted(_touched.get(conversation_id or "", ())):
        try:
            rel = touched.relative_to(folder)
        except ValueError:
            continue
        step = folder
        for part in rel.parts:
            step = step / part
            if step not in below:
                below.append(step)
    found: list[tuple[str, str, Path]] = []
    notes: list[str] = []
    from server.services import command_sandbox, project_folders
    shut = project_folders.identities(_shut())
    for where in [*folders, *below]:
        # by identity: ~/.SSH is ~/.ssh (#1205 audit F1); what a restore keeps, also where it can't be listed
        if command_sandbox.in_a_restore(where) or project_folders.holds(where, shut):
            continue            # #1193: never a rules file from Arslan's data, your keys and secrets, or an app's data
        name, text, why = _read(where)
        if why:
            notes.append(f"{_shown(where / name, home)} {why}")
        elif text is not None and text.strip():
            found.append((_shown(where / name, home), text, where / name))
    return found, notes


def _block(folder: Path, home: Path, *, conversation_id: str | None) -> tuple[str, int, int]:
    """The block, how many files are in it, and how many of those are outside content: all of them (D3; L11 (b)
    dropped the one exception, a file holding only lines the user added through the card). A note on a refused file
    carries an on-disk name, so it counts as outside too."""
    found, notes = _found(folder, home, conversation_id)
    if not found and not notes:
        return "", 0, 0
    total, kept, outside = 0, [], 0
    for shown, text, _path in reversed(found):             # nearest first: it matters most
        size = len(text.encode())
        if total + size > MAX_BYTES:
            if not kept:
                cut = text.encode()[:MAX_BYTES].decode("utf-8", errors="ignore")
                kept.append((shown, cut + "\n[cut: the rest of this file is over the 16 KB limit]"))
                total = MAX_BYTES
                outside += 1
            else:
                notes.append(f"{shown} left out (the 16 KB limit)")
            continue
        kept.append((shown, text))
        total += size
        outside += 1
    # Paths come from the folder names on disk, so they are cleaned like the text (#595 review: folders named "<" and
    # "folder_rules>" would otherwise spell the closing tag).
    body = "\n\n".join(f"## {_clean(shown)}\n{_clean(text).strip()}" for shown, text in reversed(kept))
    if notes:
        # a note names a folder, and a folder's name is anyone's: one line each, no line break (#1205 round 3)
        body += "\n\n" + "\n".join(f"(Note: {_clean(' '.join(n.split()))}.)" for n in notes)
        outside += 1
    return f"{OPEN}\n{body.strip()}\n{CLOSE}", len(kept), outside


async def conversation_folder(db, conversation_id: str | None) -> Path | None:
    """The conversation's folder: its project's, else the workspace (as /files/home)."""
    from server.db.companion_models import ConversationContext, Project
    from server.services import settings_service
    if conversation_id:
        ctx = await db.get(ConversationContext, conversation_id)
        if ctx is not None and ctx.project_id:
            project = await db.get(Project, ctx.project_id)
            if project is not None and (project.workspace_ref or "").strip():
                from server.services import project_folders
                # #1193: the folder as the user chose it, never its path resolved again; one not reopened is read as
                # a folder that's gone (the workspace's rules then apply)
                found = await project_folders.folder(db, project)
                if found is not None:
                    return found
    ws = await settings_service.workspace_dir(db)
    return ws.resolve() if ws else None


async def for_turn(conversation_id: str | None) -> tuple[str, int]:
    """This turn's rules block and how many of its files are outside content (D3: all of them); ("", 0) when switched
    off or there are none. It is context: a failure leaves it out and the turn goes on."""
    from server.db import session as db_session
    from server.services import project_folders, settings_service
    try:
        async with db_session.AsyncSessionLocal() as db:
            # #1205 audit F2: a project whose folder isn't reopened (a link such as a cloud drive's after the update,
            # replaced, a restored Mac) says so in the conversation once, whatever the settings: not only on its page
            notice = await project_folders.turn_notice(db, conversation_id)
            if not await settings_service.folder_rules_enabled(db):
                return notice, 0
            folder = await conversation_folder(db, conversation_id)
        if folder is None:
            return notice, 0
        import asyncio
        text, _count, outside = await asyncio.to_thread(_block, folder, _home(), conversation_id=conversation_id)
        return (f"{notice}\n{text}" if notice and text else notice or text), outside
    except Exception:  # noqa: BLE001 — the rules are context: without them the turn goes on
        logger.warning("folder rules not read", exc_info=True)
        return "", 0


# -- L11 (b): the folder a correction happened in -------------------------------------------------------------------

async def chosen_folder(db, conversation_id: str | None) -> Path | None:
    """The folder the user chose for this conversation: its project's folder, or a workspace the user set. Never home,
    and never Arslan's default ~/Arslan on its own, which a project with no usable folder falls back to (#603 review,
    F7; #718's review). A practice learned from corrections made only there applies only there (L11 (b))."""
    from server.services import settings_service
    folder = await conversation_folder(db, conversation_id)
    if folder is None or folder == _home():
        return None
    if folder == settings_service.default_workspace().resolve() and await settings_service.workspace_is_default(db):
        return None
    return folder


async def listing(conversation_id: str | None) -> dict:
    """What Overview shows: whether the switch is on, and each rules file this conversation follows, with its text."""
    import asyncio
    from server.db import session as db_session
    from server.services import settings_service
    async with db_session.AsyncSessionLocal() as db:
        enabled = await settings_service.folder_rules_enabled(db)
        folder = await conversation_folder(db, conversation_id)
    if not enabled or folder is None:
        return {"enabled": enabled, "files": []}
    found, notes = await asyncio.to_thread(_found, folder, _home(), conversation_id)
    return {"enabled": True, "notes": notes, "files": [{"file": shown, "text": text[:MAX_BYTES]} for shown, text, _ in found]}
