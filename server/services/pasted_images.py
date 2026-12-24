"""D4 (v0.1.66 beta.4, reverses decision ③A): a picture pasted into a chat is kept across turns, as Claude Code does.

Each picture of a user turn is saved under the conversation's folder in the app's data folder
(`<data>/uploads/<conversation>/`), never in the user's working folder. The stored message names it on one line
(`reference`): where it is now, for the model and read_file, and its id (its path under `uploads/`), which is what is
read back (`references`), so a restore into another data folder still finds it. Later turns send the newest `KEPT`
pictures of the conversation (and of the chat a side chat branched from) to the model as images again; read_file can
open any of them (`read_root`). A later turn is told of each and where it is, not its file's name (`without_names`),
which is the file's words, not the user's. Deleting the conversation deletes its folder
(`delete`); a deleted conversation's folder left behind is removed at startup (`sweep`). The upgrade backup leaves `uploads/`
out (migrations never touch it); a regular backup skips it with a note when it would pass the backup's limits.

A model that refuses pictures gets what this Mac's text recognition read off them instead. That text is kept beside
the picture (`<picture>.ocr.txt`), so a picture is read once (`cached_ocr`). Once a model refused pictures in a
conversation, that conversation sends it the text instead (`refused`, by conversation AND model, in memory: after a
restart the first turn finds out again); switched to a model that sees, the next turn sends the pictures again.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import logging
import os
import re
import shutil
import stat
import time
import uuid
from pathlib import Path

from arslan.llm import trajectory

logger = logging.getLogger(__name__)

#: How a stored message starts each picture's line (`arslan.PICTURE_LINE`): this, the file's name, then "]" (a picture
#: that could not be saved) or ", saved at <path> (<mime>, <size>, id <folder>/<file>)]".
PICTURE_LINE = "[图片:"
#: The newest pasted pictures of a conversation that go to the model as images, this turn's included. The in-turn
#: screenshot bound (`trajectory.IMAGES_KEPT`): both keep the request's pictures few and recent.
KEPT = trajectory.IMAGES_KEPT
#: The largest picture saved as it came: Anthropic refuses an image over 5 MB of base64, which is this many bytes. A
#: larger one is saved re-encoded (JPEG, scaled down until it fits); one that can't be is not saved.
MAX_BYTES = 5 * 1024 * 1024 * 3 // 4
#: Pasted pictures are not kept past this size before re-encoding (a frame this big is not a screenshot).
MAX_INPUT_BYTES = 30 * 1024 * 1024
OCR_SUFFIX = ".ocr.txt"

_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/gif": ".gif",
               "image/webp": ".webp", "image/heic": ".heic", "image/heif": ".heif", "image/bmp": ".bmp",
               "image/tiff": ".tiff", "image/avif": ".avif"}
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
#: What a later turn is given for a picture's line (`without_names`): this, then where the picture is, when it is known.
PICTURE_NOTE = "[A picture came with this message."
#: How `save` names a file; before v0.1.69 a part of the user's file name stood between the random part and the ending.
#: No parentheses, which the line's id leaves out (`_LINE`): the two must agree.
_FILE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}(?:\.[a-z]{3,4}|-[\w. -]{1,80})")
#: name, path (shown), mime, size, id. The name is greedy so a name holding ", saved at " still parses.
_LINE = re.compile(r"\[图片:(?P<name>.*), saved at (?P<path>/.*) \((?P<mime>image/[A-Za-z0-9.+-]+), "
                   r"(?P<size>[^(),\n]*), id (?P<id>[A-Za-z0-9_-]{1,100}/[^/()\n]{1,120})\)\]")

#: (conversation, model) pairs where that model refused pictures (see the module's note).
_refused: set[tuple[str, str]] = set()


def root() -> Path:
    from server import config
    return (Path(config.data_dir()) / "uploads").resolve()


def folder_name(conversation_id: str) -> str:
    """The conversation's folder name: its id when that is a plain name, else a digest of it (never a path piece)."""
    return conversation_id if _SAFE_ID.fullmatch(conversation_id or "") else \
        "c-" + hashlib.sha256(str(conversation_id).encode()).hexdigest()[:32]


def folder(conversation_id: str) -> Path:
    return root() / folder_name(conversation_id)


async def conversation_folders(conversation_id: str | None) -> list[Path]:
    """The folders a conversation's turns may read pictures from: its own and, for a side chat, the chat it branched
    from (whose messages it reads), up the chain. Never another conversation's."""
    if not conversation_id:
        return []
    from server.db import session as db_session
    from server.db.companion_models import ConversationContext
    from server.services import sub_sessions
    out, seen, current = [folder(conversation_id)], {conversation_id}, conversation_id
    try:
        async with db_session.AsyncSessionLocal() as db:
            for _ in range(8):
                row = await db.get(ConversationContext, current)
                if row is None or row.kind != sub_sessions.SIDE or not row.parent_id or row.parent_id in seen:
                    break
                current = row.parent_id
                seen.add(current)
                out.append(folder(current))
    except Exception:  # noqa: BLE001 — unreadable: its own folder only
        logger.warning("pasted pictures: the conversation's parent could not be read", exc_info=True)
    return out


def _one_line(name: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(name or "image")).strip() or "image"


def _size(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB" if n >= 1_000_000 else f"{max(1, round(n / 1000))} KB"


def _fitted(data: bytes) -> bytes | None:
    """A picture over `MAX_BYTES` as a JPEG that fits, scaled down as needed; None when it can't be decoded."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            flat = img.convert("RGB")
    except Exception:  # noqa: BLE001 — not a picture Pillow reads: not saved
        return None
    while True:
        buf = io.BytesIO()
        flat.save(buf, format="JPEG", quality=85)
        if buf.tell() <= MAX_BYTES:
            return buf.getvalue()
        if min(flat.size) <= 64:
            return None
        flat = flat.resize((max(1, flat.width * 3 // 4), max(1, flat.height * 3 // 4)))


def save(conversation_id: str, images: list[dict] | None) -> list[dict | None]:
    """Write each picture of a turn to the conversation's folder; one entry per picture, None for one not saved (not
    base64, not a picture that fits, a write that failed): it is still sent this turn, and named without a path."""
    out: list[dict | None] = []
    for img in images or ():
        try:
            data = base64.b64decode(img.get("data") or "", validate=False)
        except (binascii.Error, ValueError, TypeError):
            out.append(None)
            continue
        mime = str(img.get("mime_type") or "image/png").lower()
        if not data or len(data) > MAX_INPUT_BYTES:
            out.append(None)
            continue
        if len(data) > MAX_BYTES:
            data, mime = _fitted(data), "image/jpeg"
            if data is None:
                out.append(None)
                continue
        try:
            where = folder(conversation_id)
            where.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = where / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}{_EXTENSIONS.get(mime, '.img')}"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except OSError as exc:
            logger.warning("a pasted picture could not be saved: %s", type(exc).__name__)
            out.append(None)
            continue
        out.append({"name": _one_line(img.get("name")), "path": str(path), "id": f"{where.name}/{path.name}", "mime_type": mime,
                    "bytes": len(data)})
    return out


def discard(saved: list[dict | None]) -> None:
    """Pictures saved for a message that was never stored (its conversation was deleted meanwhile)."""
    for got in saved:
        if got:
            for path in (got["path"], got["path"] + OCR_SUFFIX):
                try:
                    os.unlink(path)
                except OSError:
                    pass


def reference(name: str, saved: dict | None) -> str:
    """The stored message's line for one picture."""
    if saved is None:
        return f"{PICTURE_LINE}{_one_line(name)}]"
    return (f"{PICTURE_LINE}{saved['name']}, saved at {saved['path']} ({saved['mime_type']}, {_size(saved['bytes'])}, "
            f"id {saved['id']})]")


def count(stored: str) -> int:
    """How many pictures a stored user message names."""
    return sum(line.startswith(PICTURE_LINE) for line in str(stored or "").split("\n"))


def for_side_call(stored: str) -> str:
    """What the title call, which never sees pictures, is told of a stored user message's: how many were attached, not
    their names. "" when it has none."""
    n = count(stored)
    return (f"({n} picture{' was' if n == 1 else 's were'} attached to this message and not shown to you: "
            "treat it as a message that came with a picture.)") if n else ""


def without_names(text: str, folders: list[Path]) -> str:
    """A stored user message as a model gets it after its own turn: each picture's line is a sentence with where the
    picture is now (one of `folders`), so a file's name never stands there as the user's words. Every other line stays."""
    base = root()
    return "\n".join(line if not line.startswith(PICTURE_LINE) else f"{PICTURE_NOTE} It is saved at {found['path']}.]"
                     if (found := _reference(line, base, folders)) else f"{PICTURE_NOTE} There is no saved copy of it here.]"
                     for line in text.split("\n"))


def _ours(path: Path) -> bool:
    """A file `save` wrote: a regular file (no link) directly in a conversation's folder, named as `save` names them,
    never the text read off one."""
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            return False
    except OSError:
        return False
    return _FILE.fullmatch(path.name) is not None and not path.name.endswith(OCR_SUFFIX)


def references(text: str, folders: list[Path]) -> list[dict]:
    """The saved pictures a stored user message names, in order, found by their id under `uploads/` (so a restore
    into another data folder still finds them) and only in `folders` (this conversation's, `conversation_folders`): a
    line typed or quoted by hand never makes Arslan send another file of this Mac, or another chat's picture."""
    base = root()
    return [found for line in str(text or "").split("\n") if (found := _reference(line, base, folders))]


def _reference(line: str, base: Path, folders: list[Path]) -> dict | None:
    match = _LINE.fullmatch(line) if len(line) <= MAX_LINE else None
    path = base / match["id"] if match else None
    return {"path": str(path), "mime_type": match["mime"]} if match and path.parent in folders and _ours(path) else None


#: What a saved picture is sent to the window as (`served`), by its file's extension: a fixed list of picture types,
#: the ones `save` names a file by (`_EXTENSIONS`). No other file under `uploads/` is ever served (not the text read
#: off a picture, not a `.img` of an unknown type, never SVG).
SERVED_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
                ".heic": "image/heic", ".heif": "image/heif", ".bmp": "image/bmp", ".tiff": "image/tiff",
                ".avif": "image/avif"}


def served(picture_id: str) -> tuple[bytes, str] | None:
    """The window's read of one saved picture (GET /api/v1/pasted-pictures/{folder}/{file}), by the id its stored line
    names (`<conversation folder>/<file>`): its bytes and picture type, None for anything else. Only a file `save`
    could have written: the id's two parts shaped as `save` names them (`_SAFE_ID`, `_FILE`), a picture type of
    `SERVED_TYPES`, a regular file with one name (`save` writes it new, O_EXCL, so a hard link to another file is
    refused) of at most `MAX_INPUT_BYTES`. The folder is opened with no link on the way (O_NOFOLLOW_ANY where there is
    one) and judged where its descriptor really is (directly in `root()`, by identity, as
    `workspace_paths.open_checked` judges a read, #1195); the file is opened inside that open folder, with no link,
    and its bytes read from that descriptor. Read-only."""
    from server.services import workspace_paths
    folder_part, sep, name = str(picture_id or "").partition("/")
    if not sep or not _SAFE_ID.fullmatch(folder_part) or not _FILE.fullmatch(name) or name.endswith(OCR_SUFFIX):
        return None
    media_type = SERVED_TYPES.get(os.path.splitext(name)[1].lower())
    if media_type is None:
        return None
    base = root()
    where = base / folder_part
    if Path(os.path.realpath(where / name)).parent != where or where.parent != base:
        return None
    try:
        folder_fd = os.open(where, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | _NOFOLLOW_OPEN)
        try:
            real, opened, above = workspace_paths.fd_path(folder_fd), _identity(where, folder_fd), _identity(base)
            if real is None or opened is None or above is None or _identity(real) != opened \
                    or _identity(real.parent) != above:
                return None
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=folder_fd)
        finally:
            os.close(folder_fd)
        with os.fdopen(fd, "rb") as handle:
            st = os.fstat(handle.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > MAX_INPUT_BYTES:
                return None
            # #1143: O_NONBLOCK only kept a FIFO from waiting; a regular file is read whole (a network volume too).
            workspace_paths.blocking(handle.fileno())
            data = handle.read(MAX_INPUT_BYTES + 1)
    except OSError:
        return None
    # A read that came back empty-handed or not the size the file had when checked (a file being written or changed
    # meanwhile) is a 404 like any other refusal, never a partial picture or a 500.
    if not isinstance(data, bytes) or len(data) != st.st_size:
        return None
    return data, media_type


#: macOS 11+: no component of the path may be a link at the open; elsewhere only the last one, and the descriptor's
#: judgement (`served`: where the open folder really is) refuses a folder on the way swapped for a link.
_NOFOLLOW_OPEN = getattr(os, "O_NOFOLLOW_ANY", 0) or os.O_NOFOLLOW
#: A real stored picture line is under ~4.4 KB (a 120-character id, an 80-character file name, the saved path); a
#: longer one is never parsed (`shown`), so a crafted line can't make the line pattern's backtracking cost add up.
MAX_LINE = 8192


def _identity(path: Path, fd: int | None = None) -> tuple[int, int] | None:
    """(st_dev, st_ino) of the open descriptor when given, else of `path`; None when it can't be read."""
    try:
        st = os.fstat(fd) if fd is not None else os.stat(path)
    except OSError:
        return None
    return st.st_dev, st.st_ino


def shown(text: str, folders: list[Path]) -> list[dict]:
    """What the window shows of a stored user message's picture lines (its history row's `pasted`): one entry per line
    that starts as a picture's does, in order, with the picture's id when the line names one saved in `folders` (this
    conversation's) that is still there and is served (`served`), else None (shown as its name, as before). Empty when
    no line has an id. The stored text is not changed: the window's copy names the files only. A line longer than
    `MAX_LINE` is never parsed and gets no id; the name of a line that doesn't parse stops before ", saved at " (the
    stored path is never sent as a name)."""
    out, any_id = [], False
    base = root()
    for line in str(text or "").split("\n"):
        if not line.startswith(PICTURE_LINE):
            continue
        match = _LINE.fullmatch(line) if len(line) <= MAX_LINE else None
        picture_id = None
        if match:
            path = base / match["id"]
            if path.parent in folders and _ours(path) and path.suffix.lower() in SERVED_TYPES:
                picture_id = match["id"]
        name = match["name"] if match else \
            line[len(PICTURE_LINE):len(PICTURE_LINE) + MAX_LINE].removesuffix("]").split(", saved at ", 1)[0]
        out.append({"name": name, "id": picture_id})
        any_id = any_id or picture_id is not None
    return out if any_id else []


def block(ref: dict, *, resent: bool = True) -> dict | None:
    """The picture as a neutral image block (what `arslan.build_user_blocks` makes of a pasted one), None when gone.
    `_saved_path` (the text read off it is kept there) and `_resent` (a picture of an earlier turn) are for the loop
    (model_step): providers build their own blocks and never send these keys."""
    try:
        data = Path(ref["path"]).read_bytes()
    except OSError:
        return None
    return {"type": "image", "mime_type": ref["mime_type"], "data": base64.b64encode(data).decode(),
            "_saved_path": ref["path"], **({"_resent": True} if resent else {})}


def read_root(user_path: str, folders: list[Path]) -> Path | None:
    """read_file's allowance: the folder of `folders` (this conversation's) the path asked for is in, if any (read
    rules: like the saved tool outputs, a folder of Arslan's data read_file may open). Lexical; read_file's own checks
    then judge the real file."""
    raw = os.path.expanduser(str(user_path or "").strip())
    if not os.path.isabs(raw):
        return None
    asked = Path(os.path.normpath(raw))
    return next((f for f in folders if asked.is_relative_to(f)), None)


def cached_ocr(path: str | None) -> str | None:
    """What text recognition read off a saved picture before ("" when it found nothing); None when never read."""
    if not path:
        return None
    try:
        return Path(path + OCR_SUFFIX).read_text(encoding="utf-8")
    except OSError:
        return None


def keep_ocr(path: str | None, text: str) -> None:
    if not path:
        return
    try:
        fd = os.open(path + OCR_SUFFIX, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
    except OSError:
        pass


def model_key(adapter) -> str:
    """The model a refusal is remembered by: its provider, model and endpoint (as model_step._model_key)."""
    provider = getattr(adapter, "_provider", None)
    return "|".join((type(provider).__name__, str(getattr(provider, "model", "")),
                     str(getattr(provider, "base_url", ""))))


def refused(conversation_id: str, model: str) -> bool:
    return (conversation_id, model) in _refused


def note_refused(conversation_id: str | None, model: str, refused_now: bool) -> None:
    global refusals
    if conversation_id:
        (_refused.add if refused_now else _refused.discard)((conversation_id, model))
        refusals += bool(refused_now)


#: How many refusals were noted in this process: a turn that went through with no new one took its own pictures.
refusals = 0


def delete(conversation_id: str) -> None:
    """The conversation's pictures go with it (DELETE /conversations/{id}), as its messages do: for good."""
    _refused.difference_update({pair for pair in _refused if pair[0] == conversation_id})
    where = folder(conversation_id)
    if where.is_symlink():
        where.unlink(missing_ok=True)
    elif where.is_dir():
        shutil.rmtree(where, ignore_errors=True)


async def sweep() -> int:
    """At startup: remove the folders of deleted conversations (a tombstoned context row, `sub_sessions.tombstone`)
    whose pictures could not be removed when they were deleted. Only those: a conversation with no message left (every
    turn undone) still exists and keeps its pictures. Returns how many went."""
    base = root()
    if not base.is_dir():
        return 0
    from sqlalchemy import select

    from server.db import session as db_session
    from server.db.companion_models import ConversationContext
    from server.services import sub_sessions
    async with db_session.AsyncSessionLocal() as db:
        ids = (await db.execute(select(ConversationContext.id)
                                .where(ConversationContext.kind == sub_sessions.DELETED))).scalars().all()
    deleted = {folder_name(cid) for cid in ids}
    gone = 0
    for entry in base.iterdir():
        if entry.name not in deleted:
            continue
        if entry.is_symlink() or entry.is_file():
            entry.unlink(missing_ok=True)
        else:
            shutil.rmtree(entry, ignore_errors=True)
        gone += 1
    return gone
