"""D4 (v0.1.66 beta.4, reverses decision ③A): a picture pasted into a chat is kept across turns, as Claude Code does.

Each picture of a user turn is saved under the conversation's folder in the app's data folder
(`<data>/uploads/<conversation>/`, an asset folder a backup already carries: `backup.ASSET_DIRS`), never in the
user's working folder. The stored message names it on one line (`reference`), which the next turns read back
(`references`): the newest `KEPT` pictures of the conversation go to the model as images again, older ones stay that
line, and read_file can open any of them (`read_root`). Deleting the conversation deletes its folder (`delete`).

A model that refuses pictures (DeepSeek's API) gets what this Mac's text recognition read off them instead. That text
is kept beside the picture (`<picture>.ocr.txt`), so a picture is read once, not on every turn (`cached_ocr`). Once a
model refused pictures in a conversation, that conversation sends it the text instead of the pictures (`refused`, by
conversation AND model, in memory: after a restart the first turn finds out again); switched to a model that sees, the
next turn sends the pictures again.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from arslan.llm import trajectory

logger = logging.getLogger(__name__)

#: How a stored message starts each picture's line (`arslan.PICTURE_LINE`): this, the file's name, then "]" (a picture
#: that could not be saved) or ", saved at <path> (<mime>, <size>)]".
PICTURE_LINE = "[图片:"
#: The newest pasted pictures of a conversation that go to the model as images, this turn's included. The in-turn
#: screenshot bound (`trajectory.IMAGES_KEPT`): both keep the request's pictures few and recent.
KEPT = trajectory.IMAGES_KEPT
#: Larger pictures are not saved (the line then names the file only). A picture this size is far past what a provider
#: takes (Anthropic: 5 MB), so nothing re-sendable is lost.
MAX_BYTES = 20 * 1024 * 1024
OCR_SUFFIX = ".ocr.txt"

_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/gif": ".gif",
               "image/webp": ".webp", "image/heic": ".heic", "image/heif": ".heif", "image/bmp": ".bmp",
               "image/tiff": ".tiff", "image/avif": ".avif"}
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
#: name, path, mime, size. The name is greedy so a name holding ", saved at " still parses (the path is checked).
_LINE = re.compile(r"\[图片:(?P<name>.*), saved at (?P<path>/.*) \((?P<mime>image/[A-Za-z0-9.+-]+), [^()\n]*\)\]")
_FILE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}-[^/]*")

#: (conversation, model) pairs where that model refused pictures (see the module's note).
_refused: set[tuple[str, str]] = set()


def root() -> Path:
    from server import config
    return (Path(config.data_dir()) / "uploads").resolve()


def folder(conversation_id: str) -> Path:
    """The conversation's folder: its id when that is a plain name, else a digest of it (never a path piece)."""
    key = conversation_id if _SAFE_ID.fullmatch(conversation_id or "") else \
        "c-" + hashlib.sha256(str(conversation_id).encode()).hexdigest()[:32]
    return root() / key


def _one_line(name: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(name or "image")).strip() or "image"


def _size(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB" if n >= 1_000_000 else f"{max(1, round(n / 1000))} KB"


def save(conversation_id: str, images: list[dict] | None) -> list[dict | None]:
    """Write each picture of a turn to the conversation's folder; one entry per picture, None for one not saved (not
    base64, too large, a write that failed): it is still sent this turn, and named without a path."""
    out: list[dict | None] = []
    for img in images or ():
        try:
            data = base64.b64decode(img.get("data") or "", validate=False)
        except (binascii.Error, ValueError, TypeError):
            out.append(None)
            continue
        if not data or len(data) > MAX_BYTES:
            out.append(None)
            continue
        mime = str(img.get("mime_type") or "image/png").lower()
        name = _one_line(img.get("name"))
        stem = re.sub(r"[^\w.() -]", "_", Path(name).stem)[:60].strip(". ") or "image"
        try:
            where = folder(conversation_id)
            where.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = where / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}-{stem}{_EXTENSIONS.get(mime, '.img')}"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except OSError as exc:
            logger.warning("a pasted picture could not be saved: %s", type(exc).__name__)
            out.append(None)
            continue
        out.append({"name": name, "path": str(path), "mime_type": mime, "bytes": len(data)})
    return out


def reference(name: str, saved: dict | None) -> str:
    """The stored message's line for one picture."""
    if saved is None:
        return f"{PICTURE_LINE}{name}]"
    return f"{PICTURE_LINE}{saved['name']}, saved at {saved['path']} ({saved['mime_type']}, {_size(saved['bytes'])})]"


def _ours(path: Path) -> bool:
    """A file this module wrote: under the uploads folder, named as `save` names them, a regular file (no link)."""
    try:
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            return False
        real = path.resolve()
        base = root()
    except OSError:
        return False
    return real.is_relative_to(base) and real.parent != base and _FILE.fullmatch(real.name) is not None \
        and not real.name.endswith(OCR_SUFFIX)


def references(text: str) -> list[dict]:
    """The saved pictures a stored user message names, in order. Only files under the uploads folder that `save`
    wrote count: a line typed or quoted by hand never makes Arslan send another file of this Mac to a provider."""
    found = []
    for line in str(text or "").split("\n"):
        match = _LINE.fullmatch(line)
        if match and _ours(Path(match["path"])):
            found.append({"name": match["name"], "path": match["path"], "mime_type": match["mime"]})
    return found


def block(ref: dict) -> dict | None:
    """The picture as a neutral image block (what `arslan.build_user_blocks` makes of a pasted one), None when gone."""
    try:
        data = Path(ref["path"]).read_bytes()
    except OSError:
        return None
    return {"type": "image", "mime_type": ref["mime_type"], "data": base64.b64encode(data).decode()}


def read_root(user_path: str) -> Path | None:
    """read_file's allowance: the uploads folder when the path asked for is in it (read rules: like the saved tool
    outputs, a folder of Arslan's data read_file may open). Lexical; read_file's own checks then judge the real file."""
    raw = os.path.expanduser(str(user_path or "").strip())
    if not os.path.isabs(raw):
        return None
    base = root()
    return base if Path(os.path.normpath(raw)).is_relative_to(base) else None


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


def refused(conversation_id: str, model: str) -> bool:
    return (conversation_id, model) in _refused


def note_refused(conversation_id: str, model: str, refused_now: bool) -> None:
    (_refused.add if refused_now else _refused.discard)((conversation_id, model))


def delete(conversation_id: str) -> None:
    """The conversation's pictures go with it (DELETE /conversations/{id}), as its messages do: for good."""
    _refused.difference_update({pair for pair in _refused if pair[0] == conversation_id})
    where = folder(conversation_id)
    if where.is_symlink():
        where.unlink(missing_ok=True)
    elif where.is_dir():
        shutil.rmtree(where, ignore_errors=True)
