"""Workspace file tools (spec 2026-08-20 P1 §1.3).

T0 read-only (read_file / list_dir / search_files) is the proposal surface and
runs unconfirmed; T1 writes (write_file / edit_file) sit behind the session
grant the tool loop enforces — these executors do the work, not the gating.

EVERY path goes through workspace_paths, which is the ONLY boundary: these run
inside the sidecar process, so seatbelt is not on this path (P1 §0 fact 2).
Refusals return a readable {ok: False, error} — the tool loop should never
have to interpret an exception — and outputs are bounded, because an
unbounded read is a context bomb rather than a capability.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import errno
import base64
import codecs
import io
import json
import os
import hashlib
import secrets
import stat
import fnmatch
import re
import subprocess
import threading
import time
import unicodedata

import logging
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from arslan.aio import within
from server.db import session as db_session
from server.services import (
    checkpoints,
    document_reader,
    execution_context,
    last_read,
    masked_view,
    move_to_trash,
    root_pin,
    settings_service,
    workspace_paths,
)
from server.services.workspace_paths import (
    PathEscape,
    SecretFile,
    is_refused_name,
    read_roots,
    resolve_for_read,
    resolve_in_workspace,
)

logger = logging.getLogger(__name__)

THERE_NOW_CHARS = 2_000        # the lines a failed edit_file returns
MAX_ENTRIES = 400              # directory listing
MAX_MATCHES = 60               # search hits
MAX_SEARCH_FILE_BYTES = 2_000_000
# The green ring spans real user folders — Documents can be gigabytes, so a search MUST be bounded or it hangs.
# beta.4: by a budget per call (time, and bytes of text read), no longer by one file count shared by every folder;
# a search that spends it says where it stopped (`complete: false`). The skip-list prunes traversal bombs that are
# never what a person means by "search my documents".
SEARCH_SECONDS = 10.0
MAX_SEARCH_BYTES = 200_000_000
_SKIP_DIRS = frozenset({
    "node_modules", ".git", ".hg", ".svn", "__pycache__", ".venv", "venv",
    "site-packages", "Library", ".Trash", ".cache", "DerivedData", ".npm",
    ".gradle", ".cargo", "Pods", ".next", "dist", "build", ".terraform",
})
_SNIPPET_CHARS = 240


async def _workspace_root() -> Path | None:
    """Where write_file and edit_file may write: the workspace, or a sub-session's own folder (SUB5c)."""
    async with db_session.AsyncSessionLocal() as db:
        return await settings_service.workspace_dir_for_run(db)


async def _write_roots() -> tuple[Path | None, Path | None]:
    """(root, walk_root): `_workspace_root`, and SBX-10 parity (HR-2a): in a sub-session its commander's workspace
    (`settings_service.workspace_dir`, the whole HR-1 root, as `run_command` passes it), whose run-later files its
    writes are checked against (`workspace_paths.held_for_later(walk_root=...)`); None outside one. A sub-session with
    a folder but no known commander's workspace: RunLaterUnknown (closed). The two are read one after the other; the
    check pins the walk root and refuses one that doesn't hold the folder (`workspace_paths._pin_walk_root`)."""
    root = await _workspace_root()
    if settings_service.run_sub_folder() == ():
        return root, None
    async with db_session.AsyncSessionLocal() as db:
        walk = await settings_service.workspace_dir(db)
    if root is not None and walk is None:
        raise workspace_paths.RunLaterUnknown("refusing to write: the commander's workspace, whose run-later files "
                                              "this sub-session's writes are checked against, isn't known")
    return root, walk


async def _read_ctx() -> tuple[list[Path], Path | None]:
    """(read roots, workspace) — reads span the green ring; the workspace is the
    base for backward-compatible relative paths. Reads and writes keep DIFFERENT
    boundaries: a widened read surface must never silently widen writes. SUB5c: a
    sub-session still reads the whole workspace; its relative paths start in its own
    folder, as its writes and commands do."""
    async with db_session.AsyncSessionLocal() as db:
        ws = await settings_service.workspace_dir(db)
        default_read = await settings_service.default_read_enabled(db)
        base = await settings_service.workspace_dir_for_run(db) if settings_service.run_sub_folder() != () else ws
    # Resolved by workspace_dir (or sub_folder, which checks its real path); SBX-9: not resolved again here.
    return read_roots(ws, default_read=default_read), base


def _home_rel(path: Path) -> str:
    """Display a path as ~/… when under home, else absolute. With multiple read
    roots there is no single base to make it relative to, and ~ is what the user
    typed and will recognise."""
    try:
        rel = path.relative_to(Path.home())
    except ValueError:
        return str(path)
    return "~" if rel == Path(".") else f"~/{rel}"        # the home folder itself reads "~", never "~/."


def _refusal(exc: Exception) -> dict:
    return {"ok": False, "error": str(exc)}


@dataclass
class _RunLaterToken:
    path: Path | None


#: HR-2a: the path the user's click on this call's run-later card named, set by the gate
#: (`tool_gates.workspace_write`) for the executor of the same call. One object per call, taken once:
#: a task the executor runs in copies the context, so taking it clears it for every copy.
_RUN_LATER: ContextVar[_RunLaterToken | None] = ContextVar("run_later_token", default=None)


def approve_run_later(path: Path | None) -> None:
    """The gate: this call's run-later card was clicked for `path` (None: no click for this call)."""
    _RUN_LATER.set(_RunLaterToken(path))


def _take_run_later() -> Path | None:
    token = _RUN_LATER.get()
    if token is None:
        return None
    path, token.path = token.path, None
    return path


#: SBX-5b: the path the user's click on this call's `app_data` card named (another app's listed private data), set by
#: the gate (`tool_gates.app_data`) for the executor of the same call, taken once, as HR-2a's token above.
_APP_DATA_OK: ContextVar[_RunLaterToken | None] = ContextVar("app_data_token", default=None)


def approve_app_data(path: Path | None) -> None:
    """The gate: this call's app-data card was clicked for `path` (None: no click for this call)."""
    _APP_DATA_OK.set(_RunLaterToken(path))


def _take_app_data() -> Path | None:
    token = _APP_DATA_OK.get()
    if token is None:
        return None
    path, token.path = token.path, None
    return path


def _app_data_refusal(exc: workspace_paths.AppData) -> dict:
    return {"ok": False, "code": "app_data", "error": str(exc),
            "note": f"Only the user's click on this call's own card opens {exc.app}'s private data, once. The card "
                    "was not answered yes. Don't try to reach it another way."}


async def app_data_at(tool_key: str, args: dict) -> workspace_paths.AppData | None:
    """SBX-5b: the AppData refusal this call would get (what its card names), else None: an ordinary path, or one
    refused for another reason, which the executor reports on its own. The executor's own resolution, read early."""
    raw = args.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        if tool_key in ("read_file", "list_dir"):
            roots, ws = await _read_ctx()
            if tool_key == "read_file":
                from server.services import tool_outputs
                roots = [*roots, tool_outputs.outputs_dir()]
            resolve_for_read(raw, roots, base=ws)
        else:
            root, _ = await _write_roots()
            write = tool_key == "write_file"
            resolve_in_workspace(raw, root, for_write=write, make_parents=write)
    except workspace_paths.AppData as exc:
        return exc
    except Exception:  # noqa: BLE001 — any other refusal or error is the executor's to report; no card
        return None
    return None


async def _resolved(args: dict, *, for_write: bool = False, make_parents: bool = False,
                    key: str = "path", default: str = ".",
                    run_later_ok: Path | None = None) -> tuple[Path | None, Path | None, dict | None]:
    """(root, path, error) — the shared prologue every tool needs."""
    root, _, pin, path, err = await _pinned(args, for_write=for_write, make_parents=make_parents, key=key,
                                            default=default, run_later_ok=run_later_ok)
    root_pin.release([pin] if pin is not None else [])
    return root, path, err


async def _pinned(args: dict, *, for_write: bool = False, make_parents: bool = False, key: str = "path",
                  default: str = ".", run_later_ok: Path | None = None, app_data_ok: Path | None = None,
                  ) -> tuple[Path | None, Path | None, root_pin.Pin | None, Path | None, dict | None]:
    """(root, walk_root, pin, path, error): `_resolved` with the working folder's pin kept (SBX-9, Astra #855 P1),
    which a writing tool carries to the write and releases, and the walk root (`_write_roots`), which it passes to the
    write's own check (`_write_inside`). The pin is None whenever the error isn't."""
    own = settings_service.run_sub_folder() != ()      # SUB5c: a sub-session's job, in its own folder
    try:
        root, walk = await _write_roots()
    except PathEscape as exc:                          # RunLaterUnknown: no commander's workspace known (closed)
        return None, None, None, None, _refusal(exc)
    if root is None:
        return None, None, None, None, {"ok": False, "error": "this sub-session's own folder can't be used, so "
                                        "nothing is written" if own else
                                        "no workspace is configured — set one in Settings first"}
    pin = None
    try:
        pin = workspace_paths.pin_root(root)
        return root, walk, pin, resolve_in_workspace(args.get(key, default), root, for_write=for_write,
                                                     make_parents=make_parents, pin=pin, run_later_ok=run_later_ok,
                                                     walk_root=walk, app_data_ok=app_data_ok), None
    except workspace_paths.AppData as exc:              # SBX-5b: its own refusal, the card's
        root_pin.release([pin] if pin is not None else [])
        return root, None, None, None, _app_data_refusal(exc)
    except (PathEscape, SecretFile) as exc:
        root_pin.release([pin] if pin is not None else [])
        refused = _refusal(exc)
        return root, None, None, None, ({**refused, "note": f"A sub-session writes only in its own folder ({root}); "
                                         "the commander merges the work."}
                                        if own and isinstance(exc, PathEscape) else refused)
    except OSError as exc:      # SBX-9: a link swapped while it was resolved (realpath's EINVAL): refused, not raised
        root_pin.release([pin] if pin is not None else [])
        return root, None, None, None, {"ok": False, "error": f"cannot check this path now: {exc.strerror or exc}"}
    except BaseException:       # #874 review G2: any other failure (ValueError, RuntimeError, cancellation) releases
        root_pin.release([pin] if pin is not None else [])   # the pin too; it is handed over only on a return
        raise


# macOS 11+: no segment of the path may be a link at the moment of the open. Where it is
# missing (Linux CI), O_NOFOLLOW covers the last segment and the second resolve in
# _write_inside the folders. Never both: macOS refuses O_NOFOLLOW | O_NOFOLLOW_ANY (EINVAL).
_NOFOLLOW = getattr(os, "O_NOFOLLOW_ANY", 0) or os.O_NOFOLLOW


class NotAsRead(Exception):
    """The file isn't one this conversation was shown, as it is now and to its end. Nothing is written."""

    def __init__(self, rel: str, code: str, error: str):
        super().__init__(f"{rel} {error}")
        self.code = code


def _refused_unread(exc: NotAsRead) -> dict:
    return {"ok": False, "executed": False, "code": exc.code, "error": str(exc)}


def _check_as_read(folder: int, path: Path, seen: last_read.Seen | None, edit: bool) -> None:
    """NotAsRead unless the file now at `path`, in the open folder `folder`, is the version in `seen`, shown to its end
    (`last_read.last`; for edit_file, the version its text was taken from). No file there is a new file, but for an edit;
    an empty one that was never read has nothing to lose. `seen` None: no version to compare with. And NotAsRead for a
    file that isn't text now, read or not: these tools write text, and a document read by read_file would be replaced."""
    name = path.name
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        if edit:
            raise NotAsRead(name, "changed_file", "was deleted just now, so nothing was written. Look with list_dir "
                                                  "or read_file before you go on.") from None
        return
    except OSError as exc:
        if seen is None:
            return
        raise NotAsRead(name, "unread_file", f"is there but can't be read ({exc.strerror or exc}), so nothing was "
                                             "written over it. read_file won't open it either: use another name, or "
                                             "ask the user.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            if seen is None:
                return
            raise NotAsRead(name, "unread_file", "isn't a file, so nothing was written over it. read_file won't open "
                                                 "it either: use another name.")
        if (what := _what_it_is(os.pread(fd, _SNIFF_BYTES, 0), name)) is not None:
            raise NotAsRead(name, "not_text", f"is {what}, not text, so nothing was written: write_file and edit_file "
                                              "would put plain text in its place. Use a new file name, or a command "
                                              "that writes that format. For text under this very name, the old file "
                                              "has to go to the Trash first, if the user wants that.")
        if seen is None or (seen == last_read.NEVER and st.st_size == 0):
            return
        if (same := last_read.version(fd) == seen.version) and seen.whole:
            return
    finally:
        os.close(fd)
    if seen == last_read.NEVER:
        raise NotAsRead(name, "unread_file", "already exists and this conversation hasn't read it, so nothing was "
                                             "written. Read it to its end with read_file first, then write it; or change "
                                             "a part of it with edit_file, or use a new file name.")
    if same:
        far = f"to line {seen.shown} of its {seen.of}" if seen.shown else f"none of its {seen.of} lines from the start"
        on = ("the next line is longer than read_file shows, so change a part of the file with edit_file, or use a "
              "command or a new file name" if seen.long else
              f"read it to its end with read_file ({f'offset {seen.shown} goes on' if seen.shown else 'without offset'}), "
              "then write it; or change a part of it with edit_file")
        raise NotAsRead(name, "unread_file", f"was shown to this conversation only in part, {far}, so nothing was "
                                             f"written: {on}.")
    raise NotAsRead(name, "changed_file", "changed while the edit was being made, so nothing was written. Read it again "
                                          "with read_file, then make your change." if edit else
                    "has changed since this conversation last read it, so nothing was written. Read it to its end again "
                    "with read_file, keep what changed, then write it; or change a part of it with edit_file.")


def _check_now(pin: root_pin.Pin, path: Path, seen: last_read.Seen | None) -> None:
    """`_check_as_read` before anything is asked, saved or made. A folder that isn't there yet, or can't be opened, is the
    write's own to answer for."""
    try:
        folder = workspace_paths.open_inside(pin, path.parent.relative_to(pin.path).parts)
    except (PathEscape, SecretFile, OSError):
        return
    try:
        _check_as_read(folder, path, seen, edit=False)
    finally:
        os.close(folder)


async def not_as_read(args: dict, run_later: Path | None = None) -> dict | None:
    """The refusal this write_file would get for a file this conversation hasn't read as it is now, before any card
    asks for it; None: none, or another refusal, which the executor reports. `run_later`: the path its card would name.
    The executor checks again: the file can change while a card waits."""
    try:
        root, _walk, pin, path, err = await _pinned(args, for_write=True, make_parents=True,
                                                    run_later_ok=run_later)
    except Exception:  # noqa: BLE001 — a folder that can't be read or a path that can't be checked: the executor's too
        return None
    if err is not None:
        return None
    try:
        if not _hidden(path, args.get("path"), root):          # a masked file has its own refusal
            await asyncio.to_thread(_check_now, pin, path, last_read.last(path))
        return None
    except NotAsRead as exc:
        return _refused_unread(exc)
    finally:
        root_pin.release([pin])


def _write_inside(pin: root_pin.Pin, path: Path, text: str | bytes, run_later_ok: Path | None = None,
                  walk_root: Path | None = None, app_data_ok: Path | None = None, *, seen: last_read.Seen | None = None,
                  edit: bool = False) -> str:
    """0.1.62 F4b (R1): write `text` to `path` without following a link out of the workspace.

    The path is resolved again now that its folders exist (a segment swapped for a link since
    the first check is caught), the text goes to a new file next to it (O_EXCL, and O_NOFOLLOW_ANY
    where there is one, else O_NOFOLLOW), and os.replace swaps the directory entry: a link
    there is replaced, not followed, and a hard link's other name keeps its old content. A new
    file is 0o666 under the umask (never executable); an overwritten one keeps its mode.
    HR-2a: a file that runs later is written only if it still resolves to `run_later_ok`, the path
    this call's card named: a link swapped since the click fails closed.
    Raises PathEscape, SecretFile or OSError; on failure the old file is untouched.

    SBX-9: `pin` is the working folder's pin from the tool's resolution (`_pinned`), never a fresh one (Astra #855
    P1); the file's folder is opened from the pin's own descriptor one name at a time, never through a link
    (`open_inside`), and the new file is made, and swapped in, relative to that folder's descriptor; right before
    each, the pinned path is checked to still name that same folder (`check_root`).
    SBX-10 parity: `walk_root`, a sub-session's commander's workspace (`_pinned`), is walked again in this check.
    SBX-5b: another app's private data is written only if it still resolves to `app_data_ok`, the path its card named.
    `seen`: the version it may replace (`_check_as_read`), looked at right before the swap: the save for undo, a card or
    the write itself can take seconds, in which somebody else saves the file. What is left is the moment between that look
    and the rename. Returns the version it left."""
    resolve_in_workspace(str(path), pin.path, for_write=True, pin=pin, run_later_ok=run_later_ok,
                         walk_root=walk_root, app_data_ok=app_data_ok)
    folder = workspace_paths.open_inside(pin, path.parent.relative_to(pin.path).parts)
    try:
        try:
            st = os.stat(path.name, dir_fd=folder, follow_symlinks=False)
            keep = stat.S_IMODE(st.st_mode) if stat.S_ISREG(st.st_mode) else None
        except FileNotFoundError:
            keep = None
        # A name already near the 255-byte limit cannot take the temp prefix and suffix: keep at most
        # 200 bytes of it (cut on a character boundary).
        stem = path.name.encode("utf-8")[:200].decode("utf-8", errors="ignore")
        tmp = f".{stem}.{secrets.token_hex(4)}.tmp"
        # #1317 review: `text` comes as bytes when it keeps a file's own encoding; else as UTF-8, as before.
        content = text if isinstance(text, bytes) else text.encode("utf-8")
        workspace_paths.check_root(pin)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o666, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(content)
                f.flush()
                if keep is not None:
                    os.fchmod(f.fileno(), keep)
                os.fsync(f.fileno())
                st = os.fstat(f.fileno())
            workspace_paths.check_root(pin)
            before = checkpoints.replacing(run_id := execution_context.current_run_id(), path.name, folder)
            _check_as_read(folder, path, seen, edit)
            workspace_paths.replace_in(folder, tmp, path.name)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=folder)
            except OSError:
                pass
            raise
        checkpoints.left(run_id, st, content, before)    # undo knows this version by the open file, not a later look
        return last_read.version_of(content, st)
    finally:
        os.close(folder)


def _read_inside(pin: root_pin.Pin, path: Path, limit: int = -1, version: list | None = None) -> bytes:
    """#1131 max review: edit_file's read of the file it just checked, through the pinned working folder one name at a
    time (`open_inside`: a link on the way is refused, never followed) and the file itself opened with no link: a
    folder or the file swapped since the check is never read. `limit`: at most that many bytes (the head). `version`:
    takes the file's version, from before the text: a save in between makes the write refuse, never pass."""
    folder = workspace_paths.open_inside(pin, path.parent.relative_to(pin.path).parts)
    try:
        # O_NONBLOCK: a FIFO swapped in after the check opens at once and S_ISREG refuses it, instead of blocking the
        # event loop (#1135 max review round 2).
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    finally:
        os.close(folder)
    try:
        # Checked on the descriptor before fdopen: a folder swapped in made fdopen raise first, and the descriptor
        # leaked (#1143 max review). Then blocking again, so a short read on a network or cloud volume can't cut
        # the text edit_file writes back.
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PathEscape(f"not a file: {path.name}")
        # A `.env` whose own name was asked for is read here and shown masked; one the asked name hid is refused.
        if workspace_paths.goes_by(path, workspace_paths.is_secret_name, fd) \
                and not workspace_paths.is_env_name(path.name):
            raise SecretFile(f"refusing to touch a credential-shaped file: {path.name}")
        workspace_paths.blocking(fd)
        if workspace_paths.holds_key_json(fd):
            raise SecretFile(f"refusing to touch a service account's key: {path.name}")
        if version is not None:
            version.append(last_read.version(fd))
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(limit)
        if workspace_paths.is_key_json(data):       # written into it since
            raise SecretFile(f"refusing to touch a service account's key: {path.name}")
        return data
    finally:
        os.close(fd)


def _make_folders(pin: root_pin.Pin, path: Path) -> None:
    """SBX-9: the missing folders above `path`, made from the pinned working folder's own descriptor one name at a
    time (mkdirat, then an `O_NOFOLLOW` open), so a folder on the way swapped for a link is refused, never followed: no
    folder is made outside. PathEscape for a link or a file on the way; OSError when one can't be made."""
    workspace_paths.check_root(pin)
    os.close(workspace_paths.open_inside(pin, path.parent.relative_to(pin.path).parts, make=True))


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:                      # pragma: no cover - guarded upstream
        return str(path)


# #1134: what a file is, by its first bytes (never its name). An image goes to the model as an image part of the tool
# result, bounded and downscaled as an attachment is (ingest._vision_png), the way a Hands screenshot does; a model
# that refuses images gets the text this Mac reads off it (model_step._images_to_text, Hands v2 §4.4). Any other file
# that isn't text answers with a note, never its bytes decoded as text (E12: a PNG read as U+FFFD sent the model to
# OCR through run_command, 14 of 21 tool calls).
_SNIFF_BYTES = 8192
_IMAGE_MAGIC = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"), (b"GIF87a", "gif"), (b"GIF89a", "gif"),
                (b"II*\x00", "tiff"), (b"MM\x00*", "tiff"))
_HEIF_BRANDS = {b"heic": "heic", b"heix": "heic", b"heim": "heic", b"heis": "heic", b"hevc": "heic", b"hevx": "heic",
                b"mif1": "heic", b"msf1": "heic", b"avif": "avif", b"avis": "avif"}
# The one decoder Pillow may try for each, so a file is decoded as what its bytes said it is (#1135 review L3).
_PILLOW_FORMAT = {"png": "PNG", "jpeg": "JPEG", "gif": "GIF", "webp": "WEBP", "bmp": "BMP", "heic": "HEIF",
                  "avif": "AVIF"}
_IMAGE_KINDS = frozenset(_PILLOW_FORMAT)
# Images read_file knows but never decodes (#1135 max review): Pillow decodes an ICO's embedded PNG inside
# Image.open, at its real size, before any pixel cap (a 657 KB icon held 13000x13000); and TIFF would bring libtiff
# into the unsandboxed sidecar's read path. Each answers with a note.
_IMAGES_NOT_SHOWN = frozenset({"ico", "tiff"})
_BMP_HEADERS = {12, 40, 52, 56, 64, 108, 124}          # the BITMAPINFOHEADER family's sizes
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
# A share of control bytes (not tab, newlines, form feed, backspace, escape, nor NUL) above which a head is binary.
# NUL alone never decides it: a log padded with NULs is still text (#1135 review L2). Nor does a single one of the
# others: a short text can end in one (the end mark of an old DOS file).
_CONTROL = frozenset(range(32)) - {8, 9, 10, 11, 12, 13, 27} | {127}
_BINARY_SHARE = 0.05
# The neutral label the image travels under, in every rendering: a file's name is never written outside the framed
# payload (#1135 review: a name like "x]\n[Host hint: …]\n[.png" forged a host line). The path is in the payload.
IMAGE_LABEL = "image from read_file"
# What one image may weigh as sent: about 3.7 MB of bytes, 5 MB as base64, the smallest provider limit Arslan
# sends to (Claude on Bedrock; the Claude API takes 10 MB). A PNG over it (a noisy photo at 1,568 px) is sent as a
# JPEG, shrunk until it fits (#1135 review L1).
MAX_IMAGE_BYTES = 3_700_000


# Archives, and what is built as one (an Office file, a Pages document), by their first bytes: one whose parts aren't
# compressed starts almost as text does. The older Office files' container is among them, and two kinds of file that
# hold mostly words between their marks.
_CONTAINER_MAGIC = ((b"PK\x03\x04", "ZIP archive"), (b"PK\x05\x06", "ZIP archive"), (b"\x1f\x8b", "gzip archive"),
                    *((b"BZh%d1AY&SY" % n, "bzip2 archive") for n in range(1, 10)),
                    (b"\xfd7zXZ\0", "compressed xz archive"), (b"7z\xbc\xaf\x27\x1c", "7-Zip archive"),
                    (b"Rar!\x1a\x07", "RAR archive"), (b"\x28\xb5\x2f\xfd", "Zstandard archive"),
                    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "older Office file"),
                    (b"bplist00", "binary property list"), (b"SQLite format 3\0", "SQLite database"))


def _container(head: bytes) -> str | None:
    if head[257:262] == b"ustar" and b"\0" in head[:257]:      # a tar begins with a name, filled up with NULs
        return "tar archive"
    return next((what for magic, what in _CONTAINER_MAGIC if head.startswith(magic)), None)


def _sniff(head: bytes) -> str | None:
    """An image's format, "pdf", or "binary" for any other file that isn't text; None for text."""
    for magic, kind in _IMAGE_MAGIC:
        if head.startswith(magic):
            return kind
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[4:8] == b"ftyp" and head[8:12] in _HEIF_BRANDS:
        return _HEIF_BRANDS[head[8:12]]
    if head[:2] == b"BM" and len(head) >= 18 and int.from_bytes(head[14:18], "little") in _BMP_HEADERS:
        return "bmp"
    if head[:4] == b"\0\0\x01\0" and len(head) >= 6 and int.from_bytes(head[4:6], "little") > 0:
        return "ico"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if _container(head) is not None:
        return "binary"
    if head.startswith(_UTF16_BOMS):
        return None                     # UTF-16 text: NUL bytes, but text
    rest = head.replace(b"\0", b"")
    if head and not rest:
        return "binary"                 # nothing but NUL
    # one alone is a text's (a terminal's bell, an old file's end), but not beside a NUL
    controls = sum(byte in _CONTROL for byte in rest)
    return "binary" if (controls > 1 or controls and b"\0" in head) and controls / len(rest) > _BINARY_SHARE else None


#: What a file with one of these endings is, when its first bytes are a container's: the kinds read_file doesn't read.
_BY_ENDING = {
    "doc": "an older Word document (.doc)", "xls": "an older Excel workbook (.xls)",
    "ppt": "an older PowerPoint deck (.ppt)", "docm": "a Word document with macros (.docm)",
    "xlsm": "an Excel workbook with macros (.xlsm)", "pptm": "a PowerPoint deck with macros (.pptm)",
    "xlsb": "a binary Excel workbook (.xlsb)", "pages": "a Pages document", "numbers": "a Numbers spreadsheet",
    "odt": "an OpenDocument text (.odt)", "ods": "an OpenDocument spreadsheet (.ods)",
    "odp": "an OpenDocument presentation (.odp)", "epub": "an e-book (.epub)"}


def _document_kind(head: bytes, name: str) -> str | None:
    """The kind `document_reader` reads this file as: a PDF by its first bytes (a file named .pdf may have a few before
    the mark, as the attachment readers allow); an Office file by its container and its name's ending."""
    ending = Path(name).suffix.lower().removeprefix(".")
    if head.startswith(b"%PDF-") or (ending == "pdf" and b"%PDF-" in head[:1024]):
        return "pdf"
    return ending if ending in ("docx", "xlsx", "pptx") and head.startswith(b"PK\x03\x04") else None


def _a(what: str) -> str:
    return f"{'an' if what[0] in 'aeioAEIO' else 'a'} {what}"


def _what_it_is(head: bytes, name: str) -> str | None:
    """A file that isn't text, in words ("a PDF"); None for text, by `_sniff`."""
    if (kind := _document_kind(head, name)) is not None:
        return _a(document_reader.KINDS[kind])
    if (kind := _sniff(head)) is None:
        return None
    if kind != "binary":
        return _a(f"{kind.upper()} image")
    container = _container(head)
    ending = Path(name).suffix.lower().removeprefix(".")
    if container is None:
        return "a binary file"
    if container == "older Office file" and ending in document_reader.KINDS:
        return f"{_a(document_reader.KINDS[ending])} locked with a password"
    return _BY_ENDING.get(ending) or _a(container)


# #1141: a text file that isn't valid UTF-8 is most often a legacy East Asian export (GBK/GB18030, Big5, Shift-JIS,
# EUC-KR, from Windows tools in those locales) or Windows-1252. Like a browser or an editor with encoding guessing on,
# read_file runs a charset detector (charset-normalizer, the one requests uses) over the file's head, limited to those
# encodings, and decodes with its pick. Short CJK text is often as good in two of them (GBK bytes decode as rare
# Hangul in CP949; Shift-JIS bytes as rare hanzi in GB18030), so a tie goes to the encoding whose everyday repertoire
# the text stays in; a tie that is still a tie is no guess: the UTF-8 reading is kept and the result says so.
_DETECT_BYTES = 65536
_LEGACY = ("gb18030", "big5", "cp932", "cp949", "cp1252")
_LEGACY_NAME = {"gb18030": "GB18030 (GBK)", "big5": "Big5", "cp932": "Shift-JIS (CP932)", "cp949": "EUC-KR (CP949)",
                "cp1252": "Windows-1252 (Latin-1)"}
# Per encoding: the strict codec of its core repertoire and the lead bytes of the rows in everyday use (GB2312's
# symbols and level-1/2 hanzi; Big5's symbols and frequent hanzi; JIS X 0208's symbols, kana and level-1 kanji;
# KS X 1001's symbols and Hangul, without Hanja).
_EVERYDAY = {"gb18030": ("gb2312", ((0xA1, 0xA9), (0xB0, 0xF7))), "big5": ("big5", ((0xA1, 0xC6),)),
             "cp932": ("shift_jis", ((0x81, 0x84), (0x88, 0x98))), "cp949": ("euc_kr", ((0xA1, 0xAC), (0xB0, 0xC8)))}


def _everyday_share(text: str, encoding: str) -> float:
    if encoding not in _EVERYDAY:
        return 1.0
    codec, rows = _EVERYDAY[encoding]
    wide = [ch for ch in text if ord(ch) > 127]
    if not wide:
        return 1.0
    fits = 0
    for ch in wide:
        try:
            encoded = ch.encode(codec)
        except UnicodeEncodeError:
            continue
        fits += len(encoded) == 2 and any(low <= encoded[0] <= high for low, high in rows)
    return fits / len(wide)


def _legacy_encoding(raw: bytes) -> str | None:
    """The legacy encoding `raw` is clearly in, or None."""
    from charset_normalizer import from_bytes
    head = raw[:_DETECT_BYTES]
    if len(raw) > _DETECT_BYTES and (cut := head.rfind(b"\n")) > 0:
        # #1317 review P2: cut on a line break, never inside a character (a cut lead byte failed every candidate). 0x0A
        # is never a trail byte in any of these encodings.
        head = head[:cut + 1]
    matches = list(from_bytes(head, cp_isolation=list(_LEGACY)))
    if not matches:
        return None
    # On short text the detector's mess ratio is noisy (a Shift-JIS config scored 0.05 against CP949's 0.0, whose reading
    # was all rare Hangul), so every reading near the best is weighed by how much of it stays in its everyday repertoire.
    least = min(match.chaos for match in matches)
    fits = [(_everyday_share(str(match), match.encoding), match.chaos, match.encoding)
            for match in matches if match.chaos <= least + 0.1]
    fits = [fit for fit in fits if fit[0] >= 0.9]
    if not fits:
        return None
    best = max(share for share, _, _ in fits)
    close = sorted((fit for fit in fits if fit[0] > best - 0.2), key=lambda fit: fit[1])
    if len(close) > 1 and close[1][1] - close[0][1] <= 0.01:
        return None                     # as good in two encodings: no guess
    return close[0][2]


_ASCII = bytes(range(128))
# #1317 review round 2: a byte no codec here reads is decoded losslessly (`surrogateescape`, PEP 383: U+DC80 to U+DCFF)
# and written back with the same handler, so an edit keeps it exactly. A lone surrogate can't travel through the tool
# result's JSON to every provider, so the model sees each such byte as this fixed marker, and edit_file maps a marker in
# old_string or new_string back to its byte.
_UNREAD = re.compile("[\udc00-\udcff]")
_UNREAD_RUNS = re.compile("([\udc00-\udcff]+)")
_MARKER = re.compile("\u27e80x([0-9A-F]{2})\u27e9")
# #1317 review round 3: markers are put in by str.translate with this fixed table (no Python call per byte), and only
# for the part a result returns (`_shown_part`), never the whole file.
_MARKERS = {0xDC00 + byte: f"\u27e80x{byte:02X}\u27e9" for byte in range(256)}


def _shown(text: str) -> str:
    """`text` with each byte no codec read (a surrogate) as its marker, ⟨0xNN⟩."""
    return text.translate(_MARKERS) if _UNREAD.search(text) else text


def _shown_part(text: str, limit: int) -> tuple[str, bool]:
    """At most `limit` characters of `_shown(text)`, cut at a marker's edge, never inside one; and whether it was cut.
    The work is bounded by `limit`, whatever the length of `text`."""
    shown = _shown(text[:limit])
    if len(shown) <= limit:
        return shown, len(text) > limit
    cut = shown.rfind("\u27e8", limit - 5, limit)
    if cut != -1 and shown.find("\u27e9", cut) >= limit:
        return shown[:cut], True
    return shown[:limit], True


def _json_chars(text: str) -> int:
    return len(json.dumps(text, ensure_ascii=False)) - 2


def _on_pages(lines: list[str], start: int, end: int, pages: tuple[int, tuple[int, ...]]) -> str:
    """" (pages 3-12 of 80)" for these lines of a PDF's text; `pages`: how many it has, and those with a place mark."""
    count, listed = pages
    first, last, at, marks = None, None, 0, dict(document_reader.marks(lines, listed))
    for i in range(end):
        at = marks.get(i, at)
        if i >= start and at:
            first, last = first or at, at
    if first is None:
        return ""
    return f" (page{'s' * (first != last)} {first}{f'-{last}' * (first != last)} of {count})"


def _pages_read(text: str, start: int, limit: int | None, about: dict,
                pages: tuple[int, tuple[int, ...]] = (0, ())) -> tuple[dict, tuple[int, int, int, bool]]:
    """read_file's result for the lines from `start` (from 0), `limit` of them: as many whole lines as one result holds
    for this turn's model, so the result isn't cut again on its way there (`tool_loop`). `pages_read` says which part of
    how much it is, and is there exactly when something was left out. The room is counted as the JSON it is sent as.
    And the lines it shows whole, as `last_read.note` takes them."""
    from server.orchestrator import context_window
    room = context_window.current().result_chars - len(json.dumps(about, ensure_ascii=False)) - 300     # `pages_read`
    lines = text.splitlines(keepends=True)
    stop = len(lines) if limit is None else min(len(lines), start + limit)
    shown, end, left = [], start, room
    while end < stop:
        piece, cut = _shown_part(lines[end], left)
        if cut or (size := _json_chars(piece)) > left:
            break
        shown.append(piece)
        left -= size
        end += 1
    count, long = len(lines), not shown and end < stop
    if long:                                    # not even one line fits: its start, and on with the next
        piece, _ = _shown_part(lines[end], room)
        while (size := _json_chars(piece)) > room:
            piece, _ = _shown_part(lines[end], len(piece) * room // size)
        shown, end = [piece], end + 1
        part = (f"the start of line {end} of {count}, which has {len(lines[start].splitlines()[0]):,} characters: "
                f"read_file can't show the rest of it{'' if about.get('masked') else ', a command can'}")
    elif start and start >= count:
        part = f"nothing: line {count} is the last" if count else "nothing: the file is empty"
    else:
        part = f"lines {start + 1}-{end} of {count}{_on_pages(lines, start, end, pages)}"
    if end < count:
        part += f"; offset {end} goes on"
    cut = long or end < count
    return ({**about, **({"pages_read": part} if start or cut else {}), "content": "".join(shown), "truncated": cut},
            (start, end - long, count, long))


def _shown_after(seen: last_read.Seen, text: str, updated: str) -> tuple[int, int, int, bool]:
    """The lines a conversation that was shown a part of `text` has been shown of `updated`, its own edit of it. An edit
    past them, or one that reaches past them, shows it nothing of what lies between."""
    old, new = text.splitlines(), updated.splitlines()
    first = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new)))
    most = min(len(old), len(new)) - first
    tail = next((i for i in range(most) if old[-1 - i] != new[-1 - i]), most)
    if len(old) - tail <= seen.shown:                               # the edit is inside what was shown
        return 0, seen.shown + len(new) - len(old), len(new), seen.long
    return 0, min(seen.shown, first), len(new), seen.long and first >= seen.shown


def _line_of(text: str, at: int, start: int = 0) -> int:
    """The line (from 0, as read_file's `offset` counts them) that position `at` is on, counted from `start`. By
    `str.count`, a line end at a time (those of `splitlines`): a large file is neither copied nor split."""
    if text[start - 1:start + 1] == "\r\n":
        start += 1                                  # one line end, counted before `start`
    return sum(text.count(end, start, at) for end in "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029") \
        - text.count("\r\n", start, at)


def _there_now(text: str, old: str, rel: str) -> dict:
    """edit_file's answer when `old` isn't in the file: the lines that are there now, around the longest of its own that
    is, for the next call to copy; none is there: read the file again."""
    failed = f"'old_string' does not appear in {rel}"
    wanted = old.splitlines()
    for index in sorted(range(len(wanted)), key=lambda i: -len(wanted[i].strip()))[:20]:
        at = text.find(wanted[index].strip()) if wanted[index].strip() else -1
        if at >= 0:
            lines = text.splitlines(keepends=True)
            start = max(0, _line_of(text, at) - index - 3)
            end = min(len(lines), start + len(wanted) + 6)
            shown, cut = _shown_part("".join(lines[start:end]), THERE_NOW_CHARS)
            return {"ok": False, "there_now": shown,
                    "error": f"{failed}. `there_now` is what lines {start + 1}-{end} of {len(lines)} hold"
                             f"{' (cut)' if cut else ''}: copy old_string from it, spaces and line endings included"}
    return {"ok": False, "error": f"{failed}, nor does any line of it: read the file again with read_file"}


def _which_lines(text: str, old: str, hits: int) -> str:
    """"on lines 3, 40, 77": where `old`'s `hits` matches start, the first eight."""
    found, line, last, at = [], 1, 0, -len(old)
    for _ in range(min(hits, 8)):
        at = text.index(old, at + len(old))
        line, last = line + _line_of(text, at, last), at
        found.append(str(line))
    return f"on lines {', '.join(found)}" + (f" and {hits - 8} more" if hits > 8 else "")


def _unshown(text: str) -> str:
    return _MARKER.sub(lambda m: chr(0xDC00 + int(m.group(1), 16)), text)


def _keep_bytes(exc: UnicodeError):
    """Decoding error handler for UTF-16 (whose `surrogateescape` can't take a byte under 0x80, such as the NUL of a
    lone surrogate or an odd last byte): each byte of the error is U+DC00 plus the byte (`_Encoding.encode` puts it
    back). UTF-16 errors are rare, so a call per error costs nothing; every other codec uses the built-in
    `surrogateescape` (in C)."""
    if isinstance(exc, UnicodeDecodeError):
        return "".join(chr(0xDC00 + byte) for byte in exc.object[exc.start:exc.end]), exc.end
    raise exc


codecs.register_error("arslan-keep-bytes", _keep_bytes)


@dataclass(frozen=True)
class _Encoding:
    """How a file's bytes are read and written back: the codec, the byte-order mark it starts with (kept as it was),
    and the name the result gives it ("" for UTF-8 and UTF-16 with a mark, which read as before)."""
    codec: str
    bom: bytes = b""
    name: str = ""

    @property
    def errors(self) -> str:
        return "arslan-keep-bytes" if self.codec.startswith("utf-16") else "surrogateescape"

    def decode(self, raw: bytes) -> str:
        return raw[len(self.bom):].decode(self.codec, self.errors)

    def encode(self, text: str) -> bytes:
        if self.codec.startswith("utf-16") and _UNREAD.search(text):
            # The UTF-16 encoder takes a handler's bytes only in whole code units (an odd last byte can't come back
            # through it), so kept bytes are put back here, run by run, and the text between encoded as it is.
            parts = _UNREAD_RUNS.split(text)
            return self.bom + b"".join(bytes(ord(ch) - 0xDC00 for ch in part) if i % 2
                                       else part.encode(self.codec) for i, part in enumerate(parts))
        return self.bom + text.encode(self.codec, self.errors)

    def keeps(self, raw: bytes) -> bool:
        """Whether decoding and encoding `raw` gives back every byte (CP932's duplicate mappings don't)."""
        if not raw.startswith(self.bom):
            return False
        try:
            return self.encode(self.decode(raw)) == raw
        except UnicodeError:
            return False


_UTF8 = _Encoding("utf-8")


def _utf16_order(raw: bytes, head: bytes) -> str | None:
    """UTF-16 with no byte-order mark, told by its NUL bytes (mostly-ASCII text: every other byte NUL, as VS Code tells
    it): "utf-16-le" or "utf-16-be", or None."""
    pairs = len(head) // 2
    if len(raw) % 2 or pairs < 2:
        return None
    even, odd = head[0:pairs * 2:2].count(0), head[1:pairs * 2:2].count(0)
    if odd >= 0.4 * pairs and even <= 0.02 * pairs:
        return "utf-16-le"
    if even >= 0.4 * pairs and odd <= 0.02 * pairs:
        return "utf-16-be"
    return None


def _encoding_of(raw: bytes, head: bytes) -> tuple[_Encoding, dict]:
    """The encoding that reads and writes back every byte of `raw`, and what the result says about it. One that can't
    give every byte back is passed over; UTF-8 with `surrogateescape` always can, so it is the last resort."""
    for bom, codec in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        # #1317 review round 3: a marked file whose bytes don't all decode (an odd last byte, a lone surrogate) stays
        # UTF-16; those bytes are kept (`_keep_bytes`) and shown as markers.
        if head.startswith(bom) and (found := _Encoding(codec, bom)).keeps(raw):
            return found, {}
    if not head.startswith(_UTF16_BOMS) and (order := _utf16_order(raw, head)):
        found = _Encoding(order, name="UTF-16 " + order[-2:].upper())
        if found.keeps(raw):
            return found, {"encoding": found.name}
    try:
        raw.decode("utf-8")
        return _UTF8, {}
    except UnicodeDecodeError:
        pass
    # Counted on bytes, in C (#1317 review P3: a count per character held the event loop 2 s on an 80 MB log): the
    # non-ASCII bytes that did decode, against the bytes that didn't (each at least one byte).
    # Told on the detection head, so the work doesn't grow with the file (#1317 review round 3).
    sample = raw[:_DETECT_BYTES]
    bad = len(_UNREAD.findall(sample.decode("utf-8", "surrogateescape")))
    if len(sample.translate(None, _ASCII)) - bad > 3 * bad:
        # Mostly valid UTF-8 (a cut log, a pasted fragment): a stray byte doesn't send the file through a legacy codec.
        return _UTF8, {"note": "Bytes that aren't valid UTF-8 are shown as \u27e80xNN\u27e9; edit_file keeps them as "
                               "they are."}
    encoding = _legacy_encoding(raw)
    if encoding is not None:
        name = _LEGACY_NAME[encoding]
        for codec in dict.fromkeys([_writing_codec(raw, encoding), encoding, *_LEGACY_FALLBACK.get(encoding, ())]):
            if (found := _Encoding(codec, name=name)).keeps(raw):
                return found, {"encoding": name}
    return _UTF8, {"note": "This file isn't valid UTF-8 and its encoding couldn't be told for sure: it is shown as "
                           "UTF-8, each byte that doesn't fit as \u27e80xNN\u27e9 (edit_file keeps them as they are), "
                           "and may use another encoding."}


#: Codecs tried after the detected one when it can't give a file's every byte back: CP932 maps some NEC and IBM
#: characters twice and writes the other pair back; Shift-JIS keeps them as unread bytes instead.
_LEGACY_FALLBACK = {"cp932": ("shift_jis",)}


def _writing_codec(raw: bytes, encoding: str) -> str:
    """The codec a legacy file is written back in: GBK for a file that is all GBK (what GBK-only readers take; GB18030
    would write a character GBK lacks as four bytes those readers misread), else the codec it was read with."""
    if encoding == "gb18030":
        try:
            raw.decode("gbk")
            return "gbk"
        except UnicodeDecodeError:
            pass
    return encoding


def _decoded(raw: bytes, head: bytes) -> tuple[str, dict, _Encoding]:
    """The file's text (a byte no codec read is a surrogate), what the result says about its encoding, the encoding."""
    found, about = _encoding_of(raw, head)
    text = found.decode(raw)
    if found.name and _UNREAD.search(text):
        about = {**about, "note": f"Bytes that aren't valid {found.name} are shown as \u27e80xNN\u27e9; edit_file keeps "
                                  "them as they are."}
    return text, about, found


def _decode_text(raw: bytes, head: bytes) -> tuple[str, dict]:
    """The file's text with each byte no codec read still a surrogate (`_shown_part` shows it as a marker), and what the
    result says about its encoding."""
    text, about, _ = _decoded(raw, head)
    return text, about


def _write_encoding(pin: root_pin.Pin, path: Path) -> tuple[_Encoding, dict]:
    """The encoding write_file keeps for the file at `path`, from its first _DETECT_BYTES (#1317 audit): a head that
    stops short is cut on its last line break (in UTF-16, to whole code units) so no character is split."""
    head = _read_inside(pin, path, _DETECT_BYTES)
    if len(head) == _DETECT_BYTES:
        cut = head.rfind(b"\n")
        if cut > 0:
            head = head[:cut + 1]
        even = head[:len(head) // 2 * 2]
        if head.startswith(_UTF16_BOMS) or _utf16_order(even, even):
            head = even
    return _encoding_of(head, head[:_SNIFF_BYTES])


class NotWritable(Exception):
    """#1317 review P1: new text the file's encoding can't hold. Nothing is written."""


def _as_written(text: str, found: _Encoding, rel: str) -> bytes:
    try:
        return found.encode(text)
    except UnicodeEncodeError as exc:
        name = found.name or found.codec
        chars = "".join(dict.fromkeys(exc.object[exc.start:exc.end]))[:20]
        raise NotWritable(f"{rel} is {name}, which can't hold {chars!r}; nothing was changed. Use characters {name} "
                          "has, or convert the file to UTF-8 first (for example with iconv in run_command).") from None


def _image_payload(data: bytes, kind: str, *, max_pixels: int | None = None, max_bytes: int | None = None,
                   ) -> tuple[bytes, str, tuple[int, int], tuple[int, int], bool]:
    """The image as it is sent (PNG, or JPEG over `max_bytes`, MAX_IMAGE_BYTES unless a caller asks for less), its MIME type, its original and shown sizes, and
    whether only the first frame is in it."""
    from PIL import Image

    from server.services import ingest
    # One decode of the original (#1143 max review: a separate probe kept its canvas alive while the second was built).
    max_bytes = max_bytes or MAX_IMAGE_BYTES
    png, multiple, original = ingest._vision_image(data, formats=(_PILLOW_FORMAT[kind],), max_pixels=max_pixels)
    with Image.open(io.BytesIO(png), formats=("PNG",)) as shown:
        size = shown.size
        if len(png) <= max_bytes:
            return png, "image/png", original, size, multiple
        flat = Image.new("RGB", shown.size, (255, 255, 255))
        flat.paste(shown, mask=shown.getchannel("A") if "A" in shown.getbands() else None)
    while True:
        buf = io.BytesIO()
        flat.save(buf, format="JPEG", quality=85)
        if buf.tell() <= max_bytes or min(flat.size) <= 64:
            return buf.getvalue(), "image/jpeg", original, flat.size, multiple
        flat = flat.resize((max(1, flat.width * 3 // 4), max(1, flat.height * 3 // 4)), Image.Resampling.LANCZOS)


#: #1393: a picture made this many times smaller, and left this narrow, is said to be hard to read: a whole page taken
#: as one tall screenshot (1280×16384 is sent as 122×1568). A large photo or a 5K screen stays wider than this.
_SHRUNK_TIMES, _NARROW = 2.5, 800


def _too_small_note(original: tuple[int, int], shown: tuple[int, int]) -> str:
    """What is said of a picture too small to read once shrunk, else nothing. The long sides are compared: a photo's
    stored size can be turned a quarter from how it is shown."""
    if max(original) < _SHRUNK_TIMES * max(shown) or min(shown) >= _NARROW:
        return ""
    return (f"It was shrunk {max(original) / max(shown):.0f} times, so text and small details in it may be unreadable: don't "
            "judge them from it; take a picture of one screen or of a part instead.")


_FORMAT_NAMES = {"png": "PNG", "jpeg": "JPEG", "gif": "GIF", "webp": "WebP", "bmp": "BMP", "heic": "HEIC",
                 "avif": "AVIF"}


def _shown_formats() -> str:
    """The formats this Mac can decode, in words. WebP and AVIF by Pillow's own features; HEIC by its plugin
    (pillow-heif, not a Pillow feature) being registered (#1143 max review)."""
    from PIL import Image, features
    Image.init()
    can = {"webp": features.check("webp"), "avif": features.check("avif"), "heic": "HEIF" in Image.OPEN}
    names = [name for kind, name in _FORMAT_NAMES.items() if can.get(kind, True)]
    return ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else "".join(names)


def _size_text(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB" if size >= 1_000_000 else f"{max(1, round(size / 1000))} KB"


async def _read_image(handle, head: bytes, size: int, rel: str, kind: str) -> dict:
    """`handle`: read_file's checked open file, past `head`; `size`: its fstat size. The image is read from it, at most
    one byte over the limit (a file that grew since the fstat is refused the same way)."""
    from server.services import ingest
    out = {"ok": True, "path": rel, "kind": "image", "format": kind}
    too_large = {**out, "note": f"This image is too large to show ({_size_text(size)}; read_file shows images up to "
                                f"{_size_text(ingest.IMAGE_MAX_INPUT_BYTES)})."}
    if size > ingest.IMAGE_MAX_INPUT_BYTES:
        return too_large
    data = head + handle.read(max(0, ingest.IMAGE_MAX_INPUT_BYTES + 1 - len(head)))
    if len(data) > ingest.IMAGE_MAX_INPUT_BYTES:
        return too_large
    try:
        sent, mime, (width, height), (shown_w, shown_h), multiple = await asyncio.to_thread(_image_payload, data, kind)
    except Exception as exc:  # noqa: BLE001 — a decoder's refusal (pixel limit, missing codec) is a note, never a crash
        logger.info("read_file: %s could not be decoded as an image: %s", kind, exc)
        return {**out, "note": f"This {kind} image could not be decoded here, so it can't be shown."}
    said = f"{width}×{height} px" + (f", shown at {shown_w}×{shown_h}" if (shown_w, shown_h) != (width, height) else "")
    # Never "attached": with more than IMAGES_KEPT in a step, the oldest is no longer shown, and its stub says so.
    return {**out, "width": shown_w, "height": shown_h,
            "content": " ".join(filter(None, [f"An image ({said}).", "Only its first frame is in it." if multiple else "",
                                              _too_small_note((width, height), (shown_w, shown_h))])),
            "images": [{"mime_type": mime, "data": base64.b64encode(sent).decode()}], "image_label": IMAGE_LABEL}


def _masked_of(data: bytes, path: Path, asked: Path | None = None) -> masked_view.View:
    """#1113: a masked file's view (`masked_view`), from its bytes: one that isn't text (an image, a PDF, any binary,
    by `_sniff`, never by its name) is shown by its name and size only, as is text that doesn't read as settings."""
    if len(data) > masked_view.MAX_BYTES or _sniff(data[:_SNIFF_BYTES]) is not None:
        return masked_view.View(None)
    text, _about, _found = _decoded(data, data[:_SNIFF_BYTES])      # #1317: the text edit_file writes back byte for byte
    return masked_view.mask(text, whitespace_keys=workspace_paths.whitespace_keys(path),
                            registry=workspace_paths.own_registry_file(path, asked))


def _hidden(path: Path, asked, base: Path | None) -> bool:
    """#1113: whether a file tool gives `path` (resolved) only as its masked view: by `workspace_paths.masked`, on the
    path as resolved and as asked (a link named `.env` that leads to a file named otherwise is still a .env;
    `~/.aws/credentials` that links out of ~/.aws is still a credential file)."""
    return (workspace_paths.masked(path, asked=workspace_paths.as_asked(asked, base))
            or (isinstance(asked, str) and workspace_paths.is_masked_name(Path(asked).name)))


#: Said of a masked file over `masked_view.MAX_BYTES` (cloud audit of #1322): not parsed at all, so never a stall.
_TOO_LARGE = (f"it is larger than {masked_view.MAX_BYTES // 1_000_000} MB, the most Arslan reads with its values hidden, "
              "so only its name and size are shown and the file tools can't change it")


def _masked_note(path: Path, *, shown: bool, asked=None, too_large: bool = False) -> str:
    """What the model is told about a masked file: what is hidden, and what still reads the file (the owner's words
    rule, property 7). A file reached as a `.env` (by its name or the name asked for: a link named `.env`) is told as one:
    any command can read it, sandboxed ones included."""
    names, registry = [path.name, *([Path(asked).name] if isinstance(asked, str) else [])], False
    name = next(filter(workspace_paths.is_env_name, names), None) or next(filter(workspace_paths.is_masked_name, names), path.name)
    if workspace_paths.is_env_name(name):
        kind, readers = (f"{name} is a project's environment file",
                         "Commands, sandboxed ones included, can still read a project's .env")
    elif registry := workspace_paths.own_registry_file(path, path.with_name(name)):
        kind, readers = (f"{name} is a project's package registry file", "Commands, sandboxed ones included, can still read "
                         "a project's .npmrc and .yarnrc.yml; one outside the sandbox reads its .pypirc too")
    else:
        kind, readers = (f"{name} is one of the user's credential files",
                         "Commands run outside the sandbox (after the user's yes on a card, or under Full access) can "
                         "still read it; sandboxed commands can't")
    if shown:
        hidden = (f"its tokens, passwords and other sign-ins hidden ({masked_view.HIDDEN}), and lines and comments it can't "
                  f"tell from one" if registry else
                  f"every value hidden ({masked_view.HIDDEN}) except empty and true/false-style ones, and lines it can't read as "
                  "settings, comments included,")
        what = f"so read_file shows it with {hidden} hidden whole ({masked_view.HIDDEN_LINE}). edit_file can change only lines shown in full"
    elif too_large:
        what = f"and {_TOO_LARGE}"
    else:
        what = ("and it isn't a format Arslan can show with its values hidden, so only its name and size are shown")
    return (f"{kind}, {what}. {readers}. Don't try to get the hidden values another way; a program that needs them "
            "reads the file itself.")


def _touch_rules(path: Path) -> None:
    """K10-1: a subfolder's rules (AGENTS.md / CLAUDE.md) join the conversation once a file tool works there."""
    from server.services import folder_rules, personal_context
    ctx = personal_context.current()
    folder_rules.note_touch(ctx.conversation_id if ctx is not None else None, path)


_CHANGED_SINCE = ("The file changed since this conversation last read it: read it from the start to its end before you rely "
                  "on what you saw of it before, or write it whole.")


class ReadFileExecutor:
    """Read a text file, an image, a PDF or an Office file from any readable folder (green ring + workspace)."""
    key = "read_file"
    # The two bounds of a document end it first, with words of their own. Longer than it was (60 s and 15): with 15 s to
    # wait, a reply that reads ten documents would have some of them refused.
    timeout_s = document_reader.WAIT + document_reader.SECONDS + 15

    async def execute(self, args: dict) -> dict:
        seen: list = []
        result = await self._read(args, seen)
        # With the lines a text's part showed: the version counts as read once its end was. A picture or "a binary file"
        # does at once: read_file gives no more of it.
        if result.get("ok") and seen:
            last_read.note(*seen)
        return result

    async def _read(self, args: dict, seen: list) -> dict:
        approved = _take_app_data()            # first: an early return leaves no click for a later call (SBX-5b)
        roots, ws = await _read_ctx()
        await asyncio.to_thread(workspace_paths.warm_secret_identities)    # #1113: the link scan, off the loop
        # Saved long tool outputs (0.1.49 S9) are always readable, never listable. So are the pictures pasted into
        # this conversation (D4, v0.1.66 beta.4; a side chat: and the chat it branched from), whose stored messages name
        # where each was saved, for the model to open again. Never another conversation's.
        from server.services import pasted_images, personal_context, tool_outputs
        ctx, asked = personal_context.current(), args.get("path", "")
        allowed = (pasted_images.read_root(asked, [pasted_images.root()]) and pasted_images.read_root(
            asked, await pasted_images.conversation_folders(ctx.conversation_id if ctx else None))) \
            or tool_outputs.outputs_dir()
        roots = [*roots, allowed]
        try:
            # #1131: Arslan's own data is refused, but for the saved outputs read_file pages and the pasted pictures
            path = resolve_for_read(args.get("path", ""), roots, base=ws, app_data_ok=approved, allowed=allowed)
        except workspace_paths.AppData as exc:
            return _app_data_refusal(exc)
        except (PathEscape, SecretFile) as exc:
            return _refusal(exc)
        if not path.is_file():
            return {"ok": False, "error": f"file not found: {_home_rel(path)}"}
        _touch_rules(path)
        rel = _home_rel(path)
        hide = _hidden(path, args.get("path"), ws)      # #1113: a credential file is read as its masked view
        try:
            # #1131 max review: no check-then-read race (a folder on the way swapped for a link after the check). #1135:
            # every read after the check goes through that one open file: the sniff, the size (its fstat), the image
            # and the text. Nothing re-opens or stats the path.
            with workspace_paths.open_checked(path, args.get("path", ""), roots,
                                              allowed=allowed) as (handle, info):
                # before the text, as `_read_inside`
                seen[:] = path, await asyncio.to_thread(last_read.version, handle.fileno())
                real = workspace_paths.fd_path(handle.fileno())
                hide = hide or real is None or workspace_paths.masked(real)    # and judged on what was opened
                head = handle.read(_SNIFF_BYTES)
                if hide:
                    # cloud audit of #1322: never more than the cap is read or parsed, and the parse runs off the loop
                    data = head + handle.read(max(0, masked_view.MAX_BYTES + 1 - len(head)))
                    large = len(data) > masked_view.MAX_BYTES
                    view = masked_view.View(None) if large else await asyncio.to_thread(
                        _masked_of, data, real or path, workspace_paths.as_asked(args.get("path"), ws))
                    if view.lines is None:          # an image too (#1135): never shown, only its name and size
                        return {"ok": True, "path": rel, "kind": "masked", "size": info.st_size,
                                "note": f"{_size_text(info.st_size)}. " + _masked_note(
                                    path, shown=False, asked=args.get("path"), too_large=large)}
                    raw = None
                kind = None if hide else _sniff(head)
                if kind in _IMAGE_KINDS:
                    return await _read_image(handle, head, info.st_size, rel, kind)
                if kind in _IMAGES_NOT_SHOWN:
                    article = "an" if kind == "ico" else "a"
                    return {"ok": True, "path": rel, "kind": "image", "format": kind,
                            "note": f"This is {article} {kind.upper()} image, a format read_file doesn't show; it shows "
                                    f"{_shown_formats()} images."}
                document = None if hide else _document_kind(head, path.name)
                if kind is not None and document is None:
                    return {"ok": True, "path": rel, "kind": kind,
                            "note": f"This is {_what_it_is(head, path.name)} ({_size_text(info.st_size)}), which "
                                    "read_file doesn't read; a command may convert it or list what is in it."}
                if document is not None:
                    return await _read_document(handle, head, info, document, path, rel, args, seen)
                if not hide:
                    raw = head + handle.read()
        except (PathEscape, SecretFile) as exc:
            return _refusal(exc)
        except OSError as exc:
            return {"ok": False, "error": f"cannot read {rel}: {exc}"}
        if hide:
            # #1113: the view is built from #1317's text (`_decoded`, every byte kept); no encoding name or byte-marker
            # note is returned for a masked file, so nothing is told about the bytes of what is hidden.
            text, about = view.text or "", {"masked": True,
                                               "note": _masked_note(path, shown=True, asked=args.get("path"))}
            if _UNREAD.search(text):
                # a shown part (a quoted key, a URL's host) holds a byte no codec reads: said without naming a charset
                about["note"] += (" Bytes that aren't valid text are shown as \u27e80xNN\u27e9; edit_file keeps them "
                                  "as they are.")
        else:
            text, about = _decode_text(raw, head)                    # #1141
        if (error := _bad_part(args)) is not None:
            return error
        return await _part(text, {"ok": True, "path": rel, **about}, path, args, seen)


def _bad_part(args: dict) -> dict | None:
    offset, limit = args.get("offset"), args.get("limit")
    if (offset is not None and (type(offset) is not int or offset < 0)) or \
            (limit is not None and (type(limit) is not int or limit < 1)):
        return {"ok": False, "error": "offset must be an integer >= 0 and limit an integer >= 1"}
    return None


async def _part(text: str, shown: dict, path: Path, args: dict, seen: list,
                pages: tuple[int, tuple[int, ...]] = (0, ())) -> dict:
    """The part of `text` the call asked for (`_pages_read`, off the loop: the lines of the whole file are counted), and
    in `seen` its lines. A part of a file that changed since this conversation last read it says so."""
    offset, limit = args.get("offset") or 0, args.get("limit")
    part, lines = await asyncio.to_thread(_pages_read, text, offset, limit, shown, pages)
    if "pages_read" in part and (before := last_read.last(path)) and before.version not in ("", seen[1]):
        told = {**shown, "note": f"{shown['note']} {_CHANGED_SINCE}" if "note" in shown else _CHANGED_SINCE}
        part, lines = await asyncio.to_thread(_pages_read, text, offset, limit, told, pages)
    seen += lines
    return part


async def _read_document(handle, head: bytes, info: os.stat_result, kind: str, path: Path, rel: str, args: dict,
                         seen: list) -> dict:
    """A PDF or an Office file, from read_file's checked open file (`handle`, past `head`), never by its path. Its text is
    kept for the next part (`last_read.keep_document`), by the version of the bytes it was read from."""
    from server.services import ocr_fallback
    if (error := _bad_part(args)) is not None:
        return error
    size = _size_text(info.st_size)
    out = {"ok": True, "path": rel, "kind": kind}
    languages = await ocr_fallback._ocr_settings()
    doc, before = last_read.document(key := (seen[1], kind, *languages)), None
    # Pages there was no time for are read by the call that starts at them, as the note tells the model, or at the start:
    # the lines after the first one move then, so a call for any other part gets the text its offset counts in.
    if doc is not None and doc.late and (args.get("offset") or 0) in (0, doc.goes_on):
        doc, before = None, doc
    why = ""
    if doc is None:
        most = document_reader.MAX_BYTES
        data = b"" if info.st_size > most else head + await asyncio.to_thread(handle.read, most + 1 - len(head))
        if info.st_size > most or len(data) > most:
            return {**out, "note": f"This {document_reader.KINDS[kind]} is too large to read ({size}; read_file reads "
                                   f"documents up to {_size_text(most)})."}
        same = await asyncio.to_thread(last_read.version_of, data, info) == seen[1]   # not one saved in between
        if not same:
            before = None
        try:
            doc = await document_reader.read(kind, data, ui_language=languages[0], ocr_languages=languages[1],
                                             before=before)
        except document_reader.NotRead as exc:
            why = document_reader.why_not(kind, exc.code, size)
            if before is None:
                # its turn didn't come, stopped, or not possible here: nothing was learnt of the file, so it isn't read
                return {"ok": False, "path": rel, "error": why} if exc.code in ("busy", "slow", "memory", "no_sandbox") \
                    else {**out, "note": why}
            # what the call before read is still there; only one whose turn didn't come is worth a third
            why = f"This is what an earlier call read. {why} "
            doc = before if exc.code == "busy" else document_reader.settled(before)
            same = last_read.document(key) is before        # another call may have got further meanwhile
        if same:
            last_read.keep_document(key, doc)
    missing = why + document_reader.left_out(kind, doc)
    if doc.pages:
        out["pages"] = doc.pages
    if not doc.text:
        no_text = (f"No text was {'read yet from' if doc.late else 'found in'} this {document_reader.KINDS[kind]} "
                   f"({size}{f', {doc.pages} pages' * bool(doc.pages)}).")
        return {**out, "note": f"{no_text} {missing}".strip()}
    return await _part(doc.text, {**out, **({"note": missing} if missing else {})}, path, args, seen,
                       (doc.pages, doc.listed))


#: Folders the Finder shows as one file.
_PACKAGE = re.compile(r"\.(app|bundle|plugin|kext|pkg|mpkg|prefpane|component|vst3?|saver|workflow|xcodeproj|xcworkspace"
                      r"|playground|xcarchive|photoslibrary|photolibrary|aplibrary|tvlibrary|musiclibrary|imovielibrary"
                      r"|fcpbundle|logicx|band|pages|numbers|key|rtfd|scriv|sparsebundle)$", re.I)


def _kind(name: str, st: os.stat_result) -> str:
    """What list_dir and the search by name call an entry that isn't a link."""
    if not stat.S_ISDIR(st.st_mode):
        return "file"
    return "package" if _PACKAGE.search(name) else "dir"


def _walked(name: str) -> bool:
    """Whether the search by name looks inside a folder of this name. Not one whose name isn't shown: the paths in it
    would give it."""
    return not (_skipped_dir(name) or _PACKAGE.search(name) or is_refused_name(name))


def _listed(fd: int, name: str, roots: list[Path], own: list[Path], own_ids: set, apps: list[Path]) -> dict | None:
    """One list_dir entry, read relative to the listed folder's descriptor. #1131: nothing that is, or leads into,
    Arslan's own data (an entry by its identity; a link by where it leads, and one that can't be followed is left
    out). #1195: a link's target size and kind are shown only when the target (`link_target`: the kernel follows it
    once) is inside a read root, not credential-shaped and not another app's data; else it is a "link"."""
    try:
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except OSError:
        return None
    if not workspace_paths.may_be_listed(name, st):
        return None
    if stat.S_ISLNK(st.st_mode):
        target = workspace_paths.link_target(fd, name)
        if target is None:
            return {"name": name, "type": "link", "size": None}
        real, st = target
        if workspace_paths.is_arslan_data(real, own):
            return None
        if (not any(workspace_paths._contained(real, r) for r in roots) or is_refused_name(real.name)
                or any(workspace_paths._contained(real, app) for app in apps)):
            return {"name": name, "type": "link", "size": None}
        kind = _kind(real.name, st)
    elif (st.st_dev, st.st_ino) in own_ids:
        return None
    else:
        kind = _kind(name, st)
    return {"name": name, "type": kind, "size": st.st_size if stat.S_ISREG(st.st_mode) else None}


class ListDirExecutor:
    """List one level of a readable folder. Key-shaped names are omitted (`workspace_paths.may_be_listed`: but a Keynote
    file; a `.env` is listed, as read_file shows it masked, #1113).

    With no path and more than one readable root, returns the ROOTS themselves —
    "here is what I can see" — which is the honest answer to a bare `list_dir()`
    when there is no single workspace to default into."""
    key = "list_dir"

    async def execute(self, args: dict) -> dict:
        approved = _take_app_data()            # SBX-5b: this call's click, taken first
        roots, ws = await _read_ctx()
        raw = (args.get("path") or "").strip()
        if not raw:
            if not roots:
                return {"ok": False,
                        "error": "nothing is readable — default read is off and no "
                                 "workspace is set"}
            if len(roots) == 1:
                path = roots[0]
            else:
                return {"ok": True, "path": "~",
                        "entries": [{"name": _home_rel(r), "type": "dir", "size": None}
                                    for r in roots],
                        "truncated": False}
        else:
            try:
                path = resolve_for_read(raw, roots, base=ws, app_data_ok=approved)
            except workspace_paths.AppData as exc:
                return _app_data_refusal(exc)
            except (PathEscape, SecretFile) as exc:
                return _refusal(exc)
        if not path.is_dir():
            return {"ok": False, "error": f"not a directory: {_home_rel(path)}"}
        from server.services import command_sandbox
        own, apps = command_sandbox.arslan_data(), command_sandbox.app_data()
        own_ids = workspace_paths.own_identities(own)
        try:
            # #1195: the folder judged is the folder listed: opened with no link on it, judged on its descriptor (inside a
            # root, not Arslan's data, not another app's data unless clicked), and its names and each entry read from
            # that descriptor, never from the folder's name again. Sorted by the kinds the descriptor gives (a link
            # sorts as a file) and judged in that order only until MAX_ENTRIES are kept, as before (#1202 review).
            with workspace_paths.open_folder_checked(path, raw or str(path), roots) as (fd, real):
                workspace_paths._refuse_app_data(real, raw or str(path), approved)
                with os.scandir(fd) as found:
                    # a name on that list may still be a Keynote file's: `_listed` looks
                    names = sorted((not e.is_dir(follow_symlinks=False), e.name.lower(), e.name) for e in found)
                entries = []
                for *_, name in names:
                    if (entry := _listed(fd, name, roots, own, own_ids, apps)) is not None:
                        entries.append(entry)
                        if len(entries) >= MAX_ENTRIES:
                            break
        except workspace_paths.AppData as exc:
            return _app_data_refusal(exc)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EPERM):
                return {"ok": False, "error": f"can't read {_home_rel(path)}: macOS doesn't let Arslan open this folder"}
            return {"ok": False, "error": f"{_home_rel(path)} changed while it was being listed; list it again"}
        except PathEscape:
            return {"ok": False, "error": f"{_home_rel(path)} changed while it was being listed; list it again"}
        entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
        return {"ok": True, "path": _home_rel(path), "entries": entries,
                "truncated": len(entries) >= MAX_ENTRIES}


class SearchFilesExecutor:
    """Two searches in one tool: for a text inside files (`query`), and for files and folders by their name (`glob`
    alone: `_find_names`), which opens no file and, with no path, looks in every folder Arslan may read.

    The text: a plain-substring search, as Claude Code's Grep: in `path` (a folder or a file), else in the
    conversation's working folder only; `glob` keeps the file names that match. The result always names what was searched.

    beta.4: with no path it used to walk Desktop, Documents and Downloads before the working folder, under one global
    cap of 4000 files, so a big ~/Documents used the cap up and a string that is in the working folder came back as no
    match with only `truncated: true`. Now (the coordinator's decision, following Claude Code) the default is the
    working folder alone; elsewhere is searched by passing `path`. Each call has a time and size budget
    (`SEARCH_SECONDS`, `MAX_SEARCH_BYTES`), and a search that stopped early says `complete: false` and where it
    stopped, so no match is never read as absence.

    ripgrep, when installed, only lists candidate files faster (`_rg_candidates`); every file is still judged and read
    here exactly as the walk's are (`_search_file`), so the read rules are the same whichever lists them."""
    key = "search_files"
    timeout_s = SEARCH_SECONDS + 5                   # its own budget ends it first, with what it found

    async def execute(self, args: dict) -> dict:
        query = args.get("query") or ""
        if not isinstance(query, str):
            return {"ok": False, "error": "query must be a string (a text inside files)"}
        query = query.strip()
        glob = args.get("glob")
        glob = glob.strip() if isinstance(glob, str) and glob.strip() else None
        if not query and not glob:
            return {"ok": False, "error": "give glob (a part of a file's name) or query (a text inside files)"}
        if glob and (bad := _glob_error(_glob_patterns(glob))):
            return {"ok": False, "error": bad}
        roots, base = await _read_ctx()
        if not roots:
            return {"ok": False,
                    "error": "nothing is readable — default read is off and no "
                             "workspace is set"}
        # SBX-5b: other apps' listed private data is never searched (no card: a search is not a click on one folder).
        from server.services import command_sandbox
        app_data = command_sandbox.app_data_folders()
        own = command_sandbox.arslan_data()                  # #1131: nor Arslan's own data; each file is checked too
        raw = args.get("path")
        if isinstance(raw, str) and raw.strip():
            def look() -> Path | dict:                       # off the loop: a disk may take its time to answer
                try:
                    top = resolve_for_read(raw, roots, base=base, app_data=app_data)
                except (PathEscape, SecretFile) as exc:      # AppData is a PathEscape
                    return _refusal(exc)
                if not top.exists():
                    return {"ok": False, "error": f"not found: {_home_rel(top)}"}
                if not query and not top.is_dir():
                    return {"ok": False, "error": f"{_home_rel(top)} is a file; path is the folder to look in"}
                return top
            top = await asyncio.to_thread(look)
            if isinstance(top, dict):
                return top
        elif not query:
            top = None                                       # every readable folder, the working folder first
        elif base is not None:
            top = base                                       # the working folder only, as Claude Code's Grep
        else:
            return {"ok": False, "error": "there is no working folder to search; pass path (e.g. ~/Documents)"}
        if not query:
            tops = [top] if top else list(dict.fromkeys([*([base] if base else []), *roots]))
            return {"ok": True, "glob": glob, **await _find_names(_NameSearch(glob, tops, roots, app_data, own))}
        result = await asyncio.to_thread(_search, query, glob, top, roots, app_data, own)
        return {"ok": True, "query": query, **({"glob": glob} if glob else {}), **result}


_WILDCARD = re.compile(r"[*?\[{]")
#: Left out or made plain when names are compared: the mark that asks for an emoji's colour form, and curly quotes.
_PLAIN = {0xFE0E: None, 0xFE0F: None, 0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'}


def _folded(path: str) -> str:
    """A name, or a path of names, as names are compared: no difference of letter case, of the two forms an accent is
    stored in, of full-width and ordinary characters. A `/` inside a name (the Finder shows a stored `:` as one, and a
    full-width one folds to it) is `:` here, so a `/` always parts two names."""
    if path.isascii():
        return path.lower()
    return "/".join(unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", name.translate(_PLAIN)).casefold())
                    .replace("/", ":") for name in path.split("/"))


def _holds(path: str, words: str) -> bool:
    """Whether the name at the end of `path` holds `words`, or, when they have a `/`, the path does with their last part
    in that name (both `_folded`)."""
    if words.replace("/", ":") in path.rsplit("/", 1)[-1]:
        return True
    return "/" in words and path.rfind(words) + len(words) > path.rfind("/") and words in path


def _glob_patterns(glob: str) -> list[str]:
    """`*.{py,ts}` → `*.py`, `*.ts` (one level of braces, as people write them). The whole of it is a pattern, spaces
    included (`Q3 deck*`); several may be given with spaces when each has a wildcard (`*.py *.ts`)."""
    out: list[str] = []
    parts = glob.split()
    for part in [glob, *(parts if len(parts) > 1 and all(map(_WILDCARD.search, parts)) else [])]:
        head, sep, rest = part.partition("{")
        body, sep2, tail = rest.partition("}")
        if sep and sep2:
            out += [head + alt + tail for alt in body.split(",")]
        else:
            out.append(part)
    return out


def _glob_error(patterns: list[str]) -> str | None:
    """Why a glob can't be used, or None. fnmatch reads any pattern (an empty range like `[z-a]` matches nothing), so
    only what no file name could match is refused: an empty pattern or segment (`a//b`), a whole path."""
    if patterns[0].startswith(("~/", "/Users/")):
        return "glob is a name, not a place: pass the folder as path"
    for pat in patterns:
        body = pat.lstrip("/")
        if not _folded(body) or "" in body.rstrip("/").split("/"):
            return f"invalid glob {pat!r}: an empty folder name"
    return None


def _segments_match(pats: list[str], parts: list[str]) -> bool:
    """`parts` (a path's folder and file names) against `pats` (a glob's), `**` being any number of names, none
    included. Iterative, with one backtrack point per `**` (the usual wildcard matcher), and each name matched by
    `fnmatch.fnmatchcase`, whose translation has no catastrophic backtracking: a long name against `*a*a*a*b` is quick
    (#1297 audit: a hand-made regex hung the worker thread)."""
    pi = si = 0
    star, mark = -1, 0
    while si < len(parts):
        if pi < len(pats) and pats[pi] == "**":
            star, mark = pi, si
            pi += 1
        elif pi < len(pats) and fnmatch.fnmatchcase(parts[si], pats[pi]):
            pi += 1
            si += 1
        elif star != -1:
            mark += 1
            pi, si = star + 1, mark
        else:
            return False
    while pi < len(pats) and pats[pi] == "**":
        pi += 1
    return pi == len(pats)


def _glob_ok(patterns: list[str] | None, rel: str) -> bool:
    """ripgrep's rule: a pattern with no `/` matches the file name anywhere; one with `/` the path from the top
    (a leading `/` or `**/` included). One with no wildcard is a part of the name (`_holds`)."""
    if not patterns:
        return True
    name = rel.rsplit("/", 1)[-1]
    for pat in patterns:
        if not _WILDCARD.search(pat):
            if _holds(_folded(rel), _folded(pat.strip("/"))):
                return True
        elif "/" in pat:
            if _segments_match(pat.strip("/").split("/"), rel.split("/")):
                return True
        elif fnmatch.fnmatchcase(name, pat):
            return True
    return False


def _rg_binary() -> str | None:
    """ripgrep, when the Mac has it (Homebrew's or on PATH); None: the walk."""
    import shutil
    return shutil.which("rg") or next((p for p in ("/opt/homebrew/bin/rg", "/usr/local/bin/rg")
                                       if os.access(p, os.X_OK)), None)


def _skipped_dir(name: str) -> bool:
    """The folders no search walks: traversal bombs, build and dependency folders, and every dot-folder."""
    return name in _SKIP_DIRS or name.startswith(".")


def _closed_folder(path: Path, skipped, own) -> bool:
    """Another app's listed private data (SBX-5b) or Arslan's own (#1131): never walked."""
    return path in skipped or workspace_paths.is_arslan_data(path, own)


def _walk_candidates(top: Path, patterns, deadline: float, skipped, own, *, links_only: bool = False, creds=None):
    """Every file under `top` the search may read, in ripgrep's `--sort path` order (each folder's entries, files and
    folders together, sorted by name, depth first), or None once out of time. A link to a folder is not followed; a
    link to a file is yielded and judged by `_search_file` (its target must be in a readable folder). `links_only`:
    only those links (what ripgrep, run without `--follow`, leaves out), and the masked files (`creds`, #1113), which
    ripgrep's list leaves out too."""
    stack = [top]
    while stack:
        if time.monotonic() > deadline:
            yield None
            return
        folder = stack.pop()
        if isinstance(folder, tuple):                  # a file, queued in order among its folder's entries
            yield folder[0]
            continue
        try:
            with os.scandir(folder) as found:
                entries = sorted(found, key=lambda e: os.fsencode(e.name))
        except OSError:
            continue
        queued = []
        for entry in entries:
            path = Path(entry.path)
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if not _skipped_dir(entry.name) and not _closed_folder(path, skipped, own):
                    queued.append(path)
            elif ((not links_only or entry.is_symlink() or (creds is not None and creds.masked(path)))
                  and _glob_ok(patterns, path.relative_to(top).as_posix())):
                queued.append((path,))
        stack.extend(reversed(queued))


def _glob_escape(text: str) -> str:
    return re.sub(r"([\\*?\[\]{}!])", r"\\\1", text)


def _rg_candidates(rg: str, query: str, top: Path, patterns, deadline: float, skipped, own, creds):
    """ripgrep's list of files under `top` that hold `query`, in path order, or None once out of time. Names only:
    nothing ripgrep read is shown. Each name is held to the walk's rules here (a skipped, dot- or linked folder on the
    way, the glob) and then judged and read by `_search_file`, so ripgrep finds no more than the walk could; it is told
    the same skips only to be fast. If ripgrep fails (exit status other than 0 or 1) before the deadline, the walk
    finishes the folder (#1297 review: an error must not read as "no match"). Run outside the commands sandbox, as
    Arslan's own reads are (this module is the boundary for them, module docstring).

    No `--follow` (#1297 review 2): it would let ripgrep read through a link to a folder outside the readable folders
    (`/`, ~/Library/Containers) before `_rg_admitted` dropped the names, and a loop or dangling link would make the
    walk fallback the normal case. ripgrep skips links to files, which the walk reads (judged by their target), so after
    ripgrep the walk lists just those links (`links_only`, names only) and they are searched as the walk's are: the same
    files are searched either way; the links come last.

    #1113: ripgrep matches a file's real bytes, so a masked file (`creds`) it lists is dropped and the walk lists every
    masked file after it, matched or not, and each is searched on its masked view: whether ripgrep found the query in one
    (a hidden value) never shows, not even in `files_searched`.

    ripgrep runs in `top` and searches `.` (#1297 audit): it reads a `--glob` with a `/` (`src/*.py`, and the anchored
    `!/<folder>/` excludes) from its working folder, which was the server's, so such a glob matched nothing. A query
    ripgrep can't be given (a NUL byte, longer than the argument limit) is searched by the walk."""
    cmd = [rg, "--files-with-matches", "--null", "--fixed-strings", "--text", "--hidden", "--no-ignore",
           "--no-messages", "--no-config", "--sort=path", f"--max-filesize={MAX_SEARCH_FILE_BYTES}",
           "--glob=!.*/"]
    cmd += [f"--glob=!{_glob_escape(d)}" for d in sorted(_SKIP_DIRS)]
    for folder in sorted(set(skipped) | {Path(f) for f in own}):
        try:
            rel = Path(folder).relative_to(top)
        except ValueError:
            continue
        if rel.parts:
            cmd.append(f"--glob=!/{_glob_escape(rel.as_posix())}/")
    if all(map(_WILDCARD.search, patterns or ())):       # else `_rg_admitted` alone keeps the names that match
        cmd += [f"--glob={pat}" for pat in patterns or ()]
    cmd += [f"--regexp={query}", "--", "."]
    seen: set[Path] = set()
    try:
        proc = subprocess.Popen(cmd, cwd=top, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env={"PATH": os.environ.get("PATH", ""), "LC_ALL": "C"})
    except (ValueError, OSError):            # a NUL in the query, an argument list too long, rg gone: the walk
        yield from _walk_candidates(top, patterns, deadline, skipped, own)
        return
    timer = threading.Timer(max(0.0, deadline - time.monotonic()), proc.kill)
    timer.start()
    try:
        buf = b""
        while chunk := proc.stdout.read1(65536):
            *names, buf = (buf + chunk).split(b"\0")
            for name in names:
                if time.monotonic() > deadline:
                    yield None
                    return
                path = _rg_admitted(top / os.fsdecode(name), top, patterns, skipped, own)
                if path is not None and not creds.masked(path):
                    seen.add(path)
                    yield path
        failed = proc.wait() not in (0, 1)
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
        proc.stdout.close()
        proc.wait()
    if time.monotonic() > deadline:          # ripgrep was stopped by the timer: its list is not whole
        yield None
        return
    if failed:
        logger.info("search_files: ripgrep failed under %s; walking it instead", top)
    for path in _walk_candidates(top, patterns, deadline, skipped, own, links_only=not failed, creds=creds):
        if path is None or path not in seen:
            yield path


def _rg_admitted(path: Path, top: Path, patterns, skipped, own) -> Path | None:
    """`path` from ripgrep, if the walk would have reached it: under `top`, through no skipped, dot-, closed or linked
    folder, matching the glob."""
    try:
        rel = Path(os.path.normpath(path)).relative_to(top)          # `./a/b` from ripgrep, joined to `top`
    except ValueError:
        return None
    path = top / rel
    for i in range(1, len(rel.parts)):
        folder = top.joinpath(*rel.parts[:i])
        if _skipped_dir(folder.name) or folder.is_symlink() or _closed_folder(folder, skipped, own):
            return None
    return path if _glob_ok(patterns, rel.as_posix()) else None


def _search_file(path: Path, query: str, roots, app_data, creds) -> tuple[list[tuple[int, str]], int] | None:
    """(the matching lines, bytes read) of one file, or None when it isn't to be read: a key-shaped name, not a
    plain file, too big, or refused by the read rules. The boundary re-check: a file reached through a link still has
    to resolve inside a read root, and its text is read from the judged descriptor (#1131: no race to a swap).
    #1113: a credential file (`creds`, on its path, its target and what was opened) is matched on its masked view."""
    if is_refused_name(path.name):
        return None
    try:
        if not path.is_file() or (size := path.stat().st_size) > MAX_SEARCH_FILE_BYTES:
            return None
        checked = resolve_for_read(str(path), roots, app_data=app_data)    # AppData is a PathEscape
        with workspace_paths.open_checked(checked, str(path), roots) as (handle, _info):
            real = workspace_paths.fd_path(handle.fileno())
            data = handle.read()
        if creds.masked(path) or creds.masked(checked) or real is None or creds.masked(real):
            text = _shown(_masked_of(data, real or checked, path).text or "")   # a byte no codec read: its marker
        else:
            text = data.decode("utf-8", errors="replace")
    except (OSError, PathEscape, SecretFile, UnicodeDecodeError):
        return None
    return [(i, line) for i, line in enumerate(text.splitlines(), start=1) if query in line], size


def _not_searched(path: Path, roots) -> str | None:
    """Why `_search_file` would pass over this one named file, or None: said, not shown as "no match" (#1297 audit)."""
    try:
        with workspace_paths.open_checked(path, str(path), roots):
            pass
    except SecretFile:
        return "it is a key file"
    except (PathEscape, OSError):
        pass                                 # said below, or by the search itself
    try:
        st = path.stat()
    except OSError as exc:
        return f"it can't be read ({exc.strerror or exc})"
    if not stat.S_ISREG(st.st_mode):
        return "it isn't a plain file"
    if st.st_size > MAX_SEARCH_FILE_BYTES:
        return f"it is larger than {MAX_SEARCH_FILE_BYTES // 1_000_000} MB; read it with read_file and offset/limit"
    return None


def _found_by_name(path: Path, top: Path, creds) -> bool:
    """Whether the search by name shows this file, which the walk for a text came by: that one looks into packages and
    folders whose names aren't shown."""
    try:
        st = path.lstat()
    except OSError:
        return False
    return (all(_walked(part) for part in path.relative_to(top).parts[:-1]) and not stat.S_ISLNK(st.st_mode)
            and workspace_paths.may_be_listed(path.name, st) and not creds.masked(path))


def _search(query: str, glob: str | None, top: Path, roots, app_data, own) -> dict:
    """The search itself, off the event loop: each file under `top` once, until done, `MAX_MATCHES` matches, or the
    budget (`SEARCH_SECONDS`, `MAX_SEARCH_BYTES` of file bytes) is spent."""
    patterns = _glob_patterns(glob) if glob else None
    skipped = {folder for _, folder in app_data}
    deadline = time.monotonic() + SEARCH_SECONDS
    rg = _rg_binary()
    creds = workspace_paths.CredentialList()        # #1113: read once for the whole search
    matches: list[dict] = []
    files = read = named = 0
    words = _folded(query) if glob is None and rg is None else ""       # rule 7: names, only where the walk goes anyway
    stopped: str | None = None                   # why it stopped early: "matches" or "budget"
    if not top.is_dir():                         # `path` named one file (resolved: never a link)
        why = _not_searched(top, roots)
        if why:
            return {"searched": [_home_rel(top)], "matches": [], "files_searched": 0, "complete": False,
                    "truncated": True, "note": f"{_home_rel(top)} was not searched: {why}."}
        candidates = iter([top] if _glob_ok(patterns, top.name) else [])
    elif rg:
        candidates = _rg_candidates(rg, query, top, patterns, deadline, skipped, own, creds)
    else:
        candidates = _walk_candidates(top, patterns, deadline, skipped, own)
    try:
        for path in candidates:
            if path is None or read >= MAX_SEARCH_BYTES or time.monotonic() > deadline:
                stopped = "budget"
                break
            if words and _holds(_folded(path.name), words) and _found_by_name(path, top, creds):
                named += 1
            found = _search_file(path, query, roots, app_data, creds)
            if found is None:
                continue
            lines, size = found
            files += 1
            read += size
            for i, line in lines:
                if len(matches) >= MAX_MATCHES:
                    stopped = "matches"
                    break
                matches.append({"path": _home_rel(path), "line": i, "text": line.strip()[:_SNIPPET_CHARS]})
            if stopped:
                break
    finally:
        if hasattr(candidates, "close"):
            candidates.close()                   # stops ripgrep now, not when it is collected
    where = _home_rel(top)
    out = {"searched": [where], "matches": matches, "files_searched": files,
           "complete": stopped is None, "truncated": stopped is not None}
    if stopped == "matches":
        out["note"] = (f"showing the first {MAX_MATCHES} matches; there are more. Pass a narrower path or a glob "
                       "to see the rest.")
    elif stopped == "budget":
        out["note"] = (f"stopped after {files} files under {where} (this call's time/size budget). No match here is "
                       "not evidence of absence; pass a narrower path or a glob.")
    elif not matches:
        out["note"] = f"searched only {where}; pass path to search elsewhere."
        if named:
            out["note"] += (f" {named} file {'names there hold' if named > 1 else 'name there holds'} it: to see "
                            f"{'them' if named > 1 else 'it'}, pass it as glob without query.")
        elif rg and glob is None:                # its list leaves names out, so they weren't counted
            out["note"] += " It looked at texts, not at names: to find a file by its name, pass it as glob without query."
    return out


# ── search_files by name ─────────────────────────────────────────────────────

MAX_NAMES = 100
#: <sys/stat.h> SF_DATALESS: the file or folder is only in the cloud, and macOS fetches it when it is opened.
_ONLY_IN_CLOUD = 0x40000000
#: How long after `SEARCH_SECONDS` a search by name waits for a folder that doesn't answer.
ANSWER_SECONDS = 2.0


class _NameSearch:
    """Files and folders under `tops` whose name matches `glob`, the newest first. It runs in a thread of its own; no file
    is opened. What list_dir may show, and no more: each top goes through its gate (`resolve_for_read`), each name through
    `_listed`, and a closed folder (Arslan's own data, another app's, a listed credential) is neither named nor looked
    in, by its identity. A folder is opened with no link on the way and must be the one that was listed. The nearest
    folders first, each once, until `SEARCH_SECONDS` are over or `stop` is set.

    macOS can hold an open for as long as a disk doesn't answer, and no thread ends from outside. So the state is kept
    here and `result` can be taken while `run` still waits: what was found, and the folder that didn't answer (`at`)."""

    def __init__(self, glob: str, tops: list[Path], roots, app_data, own):
        self.glob, self.tops, self.roots, self.app_data, self.own = glob, tops, roots, app_data, own
        self.stop = threading.Event()
        self.found: list[tuple[float, str, str, int | None]] = []      # last changed, path, kind, size
        self.looked: list[str] = []
        self.late: list[str] = []                                      # not reached in time
        self.missed: list[str] = []
        self.shut = self.cloud = 0
        self.left = [_home_rel(top) for top in tops]                   # not begun
        self.at = self.under = ""                                      # the folder it is in now, and its top

    def run(self) -> None:
        glob, roots, own, found, late, looked = self.glob, self.roots, self.own, self.found, self.late, self.looked
        words = _folded(glob.strip("/"))
        wild = [pat for pat in map(_folded, _glob_patterns(glob)) if _WILDCARD.search(pat)]
        deadline = time.monotonic() + SEARCH_SECONDS
        creds = workspace_paths.CredentialList()
        apps = [folder for _, folder in self.app_data]
        closed = workspace_paths.own_identities([*own, *apps]) | creds.ids | creds.identities
        seen: set[tuple[int, int]] = set()

        def over() -> bool:
            return self.stop.is_set() or time.monotonic() > deadline

        def look_in(fd: int, folder: Path, rel: str) -> list[tuple[Path, str, os.stat_result]] | None:
            """The names in one open folder: what matches goes to `found`; the folders to look in next, None out of
            time."""
            inner = []
            with os.scandir(fd) as entries:
                for entry in entries:
                    if over():
                        return None
                    name, path = rel + _folded(entry.name), folder / entry.name
                    # `name` starts with the top folder's own; a pattern may leave that out
                    wanted = _holds(name, words) or wild and (_glob_ok(wild, name.split("/", 1)[1])
                                                              or _glob_ok(wild, name))
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        if (wanted and not (is_dir and entry.name.startswith("."))
                                and (shown := _listed(fd, entry.name, roots, own, closed, apps)) is not None):
                            link = entry.is_symlink()              # named, never followed: no kind or size of its target
                            found.append((entry.stat(follow_symlinks=False).st_mtime, str(path),
                                          "link" if link else shown["type"], None if link else shown["size"]))
                        if is_dir and _walked(entry.name):
                            st = entry.stat(follow_symlinks=False)
                            if (st.st_dev, st.st_ino) not in closed:
                                inner.append((path, name + "/", st))
                    except OSError:                                # gone since
                        continue
            return inner

        for top in self.tops:
            where = self.at = self.under = _home_rel(top)
            self.left.pop(0)
            try:
                resolve_for_read(str(top), roots, app_data=self.app_data)
                queue = deque([(top, _folded(top.name) + "/", os.stat(top, follow_symlinks=False))])
            except (PathEscape, SecretFile):
                continue                                           # a closed place: not even named
            except OSError:
                self.missed.append(f"{where} (couldn't be opened)")
                continue
            looked.append(where)
            while queue:
                folder, rel, listed = queue.popleft()
                this = (listed.st_dev, listed.st_ino)
                if this in seen:
                    if folder is top:
                        looked.pop()                               # inside a folder that was looked through
                    continue
                if over():
                    late.append(where if folder is top else f"part of {where}")
                    if folder is top:
                        looked.pop()
                    break
                if getattr(listed, "st_flags", 0) & _ONLY_IN_CLOUD:
                    self.cloud += 1
                    continue
                self.at = _home_rel(folder)
                try:
                    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | workspace_paths._NOFOLLOW_OPEN)
                    try:
                        opened = os.fstat(fd)
                        if (opened.st_dev, opened.st_ino) != this:
                            continue                               # not the folder that was listed
                        seen.add(this)
                        inner = look_in(fd, folder, rel)
                    finally:
                        os.close(fd)
                except OSError as exc:
                    if folder is top:
                        looked.pop()
                        self.missed.append(f"{where} (couldn't be opened)")
                    elif exc.errno not in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):      # gone or replaced since
                        self.shut += 1
                    continue
                if inner is None:
                    late.append(f"part of {where}")
                    break
                queue.extend(inner)

    def result(self, done: bool) -> dict:
        """What was found and where it didn't look; not `done`: `run` is still in the folder `at`."""
        looked, missed, late = [*self.looked], [*self.missed], [*self.late]
        if not done:
            if self.at == self.under and self.under in looked:
                looked.remove(self.under)
            elif self.at != self.under:
                late.append(f"part of {self.under}")
            late += self.left
            missed.insert(0, f"{self.at or 'the folders'} (didn't answer)")
        if late:
            missed.insert(0, f"{', '.join(late)} (out of time: pass path to look there)")
        if self.shut:
            missed.append(f"{self.shut} folder{'s' if self.shut > 1 else ''} that couldn't be opened")
        if self.cloud:
            missed.append(f"{self.cloud} folder{'s' if self.cloud > 1 else ''} kept only in the cloud")
        note = "; ".join([*missed, "hidden, build and dependency folders, Library, private data, inside apps. "
                                   "Names that key files have (.key, .pem, id_rsa) may be left out."])
        return _newest([*self.found], {"searched": looked, "complete": not missed, "note": f"Not looked in: {note}"})


#: The searches by name whose thread hasn't ended; one whose call is over (`stop`) is held by a folder.
_searching: list[_NameSearch] = []
HELD_MOST = 3


async def _find_names(search: _NameSearch) -> dict:
    """`search`, until it is done or `ANSWER_SECONDS` after its time was up."""
    held = [earlier for earlier in _searching if earlier.stop.is_set()]
    if len(held) >= HELD_MOST:
        where = ", ".join(dict.fromkeys(earlier.at or "a folder" for earlier in held))
        return {"ok": False, "error": f"{len(held)} earlier searches still wait for {where}, which doesn't answer, so no "
                                      "new search by name was begun. list_dir still shows a folder that answers."}
    loop, done = asyncio.get_running_loop(), asyncio.Event()
    failed: list[BaseException] = []

    def work() -> None:
        _searching.append(search)
        try:
            search.run()
        except BaseException as exc:  # noqa: BLE001 - raised below, in the call
            failed.append(exc)
        finally:
            _searching.remove(search)
        with contextlib.suppress(RuntimeError):                    # the loop is gone
            loop.call_soon_threadsafe(done.set)
    # not the loop's own threads: one that a disk holds would be missing there for as long as it does
    threading.Thread(target=contextvars.copy_context().run, args=(work,), name="search-names", daemon=True).start()
    try:
        await within(done.wait(), SEARCH_SECONDS + ANSWER_SECONDS)
    except TimeoutError:
        pass
    finally:
        search.stop.set()                                          # the call was stopped, or waits no longer
    if failed:
        raise failed[0]
    return await asyncio.to_thread(search.result, done.is_set())


def _newest(found: list[tuple[float, str, str, int | None]], about: dict) -> dict:
    """The result of a search by name: `MAX_NAMES` at most, and as many as one result holds for this turn's model, so
    it isn't cut again on its way there (`tool_loop`); the note says how many there are when some are left out."""
    from server.orchestrator import context_window
    found.sort(key=lambda one: (-one[0], one[1]))
    room = context_window.current().result_chars - len(json.dumps(about, ensure_ascii=False)) - 400
    entries: list[dict] = []
    for changed, path, kind, size in found[:MAX_NAMES]:
        try:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(changed))
        except (OverflowError, ValueError, OSError):               # a time no calendar holds
            when = None
        entry = {"path": _home_rel(Path(path)), "type": kind, "size": size, "modified": when}
        room -= len(json.dumps(entry, ensure_ascii=False)) + 2
        if room < 0:
            break
        entries.append(entry)
    cut = len(entries) < len(found)
    if cut:
        about["note"] = (f"The {len(entries)} newest of {len(found)}: a longer part of the name, or path, narrows it. "
                         + about["note"])
    return {"entries": entries, **about, "truncated": cut}


class WriteFileExecutor:
    """Write (create or overwrite) a workspace file, creating missing folders —
    what every mainstream agent's write tool does; refusing them sent models off
    to `mkdir` through the terminal or, worse, to tell the user it cannot save."""
    key = "write_file"

    async def execute(self, args: dict) -> dict:
        approved = _take_run_later()          # first: an early return leaves no click for a later call (HR-2a)
        other_app = _take_app_data()          # SBX-5b, the same way
        content = args.get("content")
        if not isinstance(content, str):
            return {"ok": False, "error": "content must be a string"}
        await asyncio.to_thread(workspace_paths.warm_secret_identities)    # #1113: the link scan, off the loop
        root, walk, pin, path, err = await _pinned(args, for_write=True, make_parents=True, run_later_ok=approved,
                                                   app_data_ok=other_app)
        if err:
            return {**err, **await asyncio.to_thread(_never_kept, path, args.get("path"), root)}
        try:                                            # SBX-9: one pin from the resolution to the write
            no_copy = await asyncio.to_thread(_never_kept, path, args.get("path"), root)
            return {**await self._write(root, pin, path, content, approved, walk, other_app, asked=args.get("path"),
                                        keep=not no_copy), **no_copy}
        finally:
            root_pin.release([pin])

    async def _write(self, root: Path, pin: root_pin.Pin, path: Path, content: str,
                     approved: Path | None, walk: Path | None = None, other_app: Path | None = None,
                     asked=None, keep: bool = True) -> dict:
        hide = _hidden(path, asked, root)
        # cloud audit of #1322: the masking pass runs off the event loop, as an ordinary read does
        if hide and (refused := await asyncio.to_thread(_overwrites_hidden, pin, path, root, asked)) is not None:
            return refused
        seen = last_read.last(path)
        try:
            await asyncio.to_thread(_check_now, pin, path, seen)
        except NotAsRead as exc:
            return _refused_unread(exc)
        # 0.1.63 S3: the run's first change saves the folder first, before any folder is made.
        await checkpoints.ensure(execution_context.current_run_id(), [root], written=path)
        _touch_rules(path)
        try:
            _make_folders(pin, path)                   # SBX-9: never through a link (was mkdir(parents=True))
        except (PathEscape, SecretFile) as exc:
            return _refusal(exc)
        except OSError as exc:
            return {"ok": False, "error": f"cannot create folder {_rel(path.parent, root)}: {exc}"}
        # #1317 review P1: overwriting a legacy-encoded file keeps its encoding, as Claude Code's Write keeps an existing
        # file's; one that can't hold the new text is refused. A new file, or one that isn't legacy-encoded, is UTF-8.
        # #1317 audit: learnt from the old file's head only (the detector's own 64 KB), off the event loop; one that
        # can't be read, or whose head tells nothing, is written as UTF-8, as before.
        found, about = _UTF8, {}
        if os.path.isfile(path):
            try:
                old_found, old_about = await asyncio.to_thread(_write_encoding, pin, path)
            except (PathEscape, SecretFile, OSError, MemoryError):
                old_found, old_about = _UTF8, {}       # the write's own checks below answer for it
            if old_found.codec != "utf-8":
                found, about = old_found, {k: v for k, v in old_about.items() if k == "encoding"}
        try:
            data = _as_written(content, found, _rel(path, root))
        except NotWritable as exc:
            return {"ok": False, "error": str(exc)}
        artifact = _snapshot_write(root, path, data) if keep else None    # #1113: never a credential file's copy
        try:
            last_read.note(path, _write_inside(pin, path, data, approved, walk, other_app, seen=seen))
        except NotAsRead as exc:
            return _refused_unread(exc)
        except (PathEscape, SecretFile) as exc:
            return _refusal(exc)
        except OSError as exc:
            return {"ok": False, "error": f"cannot write {_rel(path, root)}: {exc}"}
        return {"ok": True, "path": _rel(path, root), "bytes": len(data), **about,
                **({"artifact": artifact} if artifact else {})}


def _overwrites_hidden(pin: root_pin.Pin, path: Path, root: Path, asked=None) -> dict | None:
    """#1113: write_file over a masked file that holds a hidden value (or isn't shown at all) is refused: the whole-file
    write would drop or replace values the model never saw. A new file, an empty one, or one whose every line is shown
    in full is written as any file is."""
    try:
        os.lstat(path)                       # not there (nor its folder): a new file, written as any file
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        pass                                 # anything else: the read below, through the pin, decides
    try:
        data = _read_inside(pin, path)
    except FileNotFoundError:
        return None
    except (PathEscape, SecretFile) as exc:
        return _refusal(exc)
    except OSError as exc:
        return {"ok": False, "error": f"cannot read {_rel(path, root)}: {exc}"}
    if len(data) > masked_view.MAX_BYTES:
        return {"ok": False, "code": "masked",
                "error": f"{_rel(path, root)} can't be written whole: {_TOO_LARGE}. Ask the user to make this change",
                "note": _masked_note(path, shown=False, asked=asked, too_large=True)}
    view = _masked_of(data, path, workspace_paths.as_asked(asked, root)) if data else None
    if view is not None and view.any_hidden:
        what = ("a comment that Arslan can't tell from a sign-in, so it is" if view.only_comments_hidden else "values that are")
        return {"ok": False, "code": "masked",
                "error": f"{_rel(path, root)} holds {what} hidden from you, and writing the whole file would "
                         "replace what is hidden; Arslan never changes or removes that. Use edit_file on lines "
                         "read_file shows in full, or ask the user to make this change",
                "note": _masked_note(path, shown=True, asked=asked)}
    return None


class MoveToTrashExecutor:
    """The delete tool (`services/move_to_trash.py`). It works in the folder this run's `rm` would: a schedule's own
    fire in Arslan's own folder, any other run in its work folder."""
    key = "move_to_trash"
    timeout_s = move_to_trash.TIMEOUT_S

    async def execute(self, args: dict) -> dict:
        from server.orchestrator import command_gate
        paths = args.get("paths")
        if not isinstance(paths, list) or not paths:
            return {"ok": False, "error": "'paths' must be a list of paths"}
        if len(paths) > move_to_trash.MAX_ITEMS:
            return {"ok": False, "error": f"{len(paths)} items: at most {move_to_trash.MAX_ITEMS} in one call, so nothing "
                                          "was moved. Name the folder they are in instead, or split the list."}
        work = await command_gate.run_folder()
        if work is None:
            return {"ok": False, "error": "there is no working folder, so nothing was moved"}
        return await move_to_trash.run(paths, Path(os.path.realpath(work)))


class EditFileExecutor:
    """Replace a UNIQUE occurrence of `old_string` with `new_string` (0.1.63 K5).

    Uniqueness is the whole point: a replace that silently takes the first of
    several matches is how an edit reports success while changing the wrong
    line. Ambiguity is refused, with the count, so the caller can disambiguate.
    """
    key = "edit_file"

    async def execute(self, args: dict) -> dict:
        approved = _take_run_later()          # first: an early return leaves no click for a later call (HR-2a)
        other_app = _take_app_data()          # SBX-5b, the same way
        old = args.get("old_string")
        new = args.get("new_string")
        if not isinstance(old, str) or not old:
            return {"ok": False, "error": "'old_string' must be a non-empty string"}
        if not isinstance(new, str):
            return {"ok": False, "error": "'new_string' must be a string"}
        # #1131 max review: resolved with the write's own checks (Arslan's data, credential files, run-later files), so
        # nothing is read, counted or snapshotted before they pass; before, only the write refused, after the read.
        await asyncio.to_thread(workspace_paths.warm_secret_identities)    # #1113: the link scan, off the loop
        root, walk, pin, path, err = await _pinned(args, for_write=True, run_later_ok=approved, app_data_ok=other_app)
        if err:
            return {**err, **await asyncio.to_thread(_never_kept, path, args.get("path"), root)}
        try:                                            # SBX-9: one pin from the resolution to the write
            no_copy = await asyncio.to_thread(_never_kept, path, args.get("path"), root)
            return {**await self._edit(root, pin, path, old, new, approved, walk, other_app, asked=args.get("path"),
                                       keep=not no_copy), **no_copy}
        finally:
            root_pin.release([pin])

    async def _edit(self, root: Path, pin: root_pin.Pin, path: Path, old: str, new: str,
                    approved: Path | None, walk: Path | None = None, other_app: Path | None = None,
                    asked=None, keep: bool = True) -> dict:
        if not path.is_file():
            return {"ok": False, "error": f"file not found: {_rel(path, root)}"}
        seen, now = last_read.last(path), []
        try:
            raw = _read_inside(pin, path, version=now)
        except (PathEscape, SecretFile) as exc:
            return _refusal(exc)
        except OSError as exc:
            return {"ok": False, "error": f"cannot read {_rel(path, root)}: {exc}"}
        # An `old_string` that appears exactly once is text this conversation was shown (by read_file, a command, a search,
        # an attachment), and every other byte stays: so an edit is made in a file that changed since, or was never read.
        # Neither then counts as read (below): write_file would replace what the model hasn't seen.
        if not (hide := _hidden(path, asked, root)) and (what := _what_it_is(raw[:_SNIFF_BYTES], path.name)) is not None:
            return {"ok": False, "executed": False, "code": "not_text",
                    "error": f"{_rel(path, root)} is {what}, not text, so edit_file can't change it. Use a command that "
                             "writes that format, or write a new file."}
        known = seen is not None and now[0] == seen.version
        changed = {"note": "The file had changed since this conversation last read it. Read it again before you rely on "
                           "the rest of it."} if seen and seen.version and not known else {}
        # #1317 review: read as read_file shows it (the file's own encoding; a byte no codec reads as its marker) and
        # written back the same way, so every byte outside the edit stays as it was.
        text, about, found = _decoded(raw, raw[:_SNIFF_BYTES])
        about = {k: v for k, v in about.items() if k == "encoding"}
        if hide:
            # #1113: matched on the masked view only; touching a hidden line is refused, never merged back. The view is
            # of this same text, so every hidden byte (a legacy codec's, one no codec reads) is written back as it was
            # (`_as_written`); no encoding name is returned for it.
            about = {}
            if _UNREAD.search(text):
                old, new = _unshown(old), _unshown(new)      # a marker copied from the view is the byte it names
            if len(raw) > masked_view.MAX_BYTES:
                return {"ok": False, "code": "masked", "error": f"{_rel(path, root)}: {_TOO_LARGE}",
                        "note": _masked_note(path, shown=False, asked=asked, too_large=True)}
            # cloud audit of #1322: the masking pass (and the edit's re-parses) run off the event loop
            done = await asyncio.to_thread(lambda: masked_view.edit(
                _masked_of(raw, path, workspace_paths.as_asked(asked, root)), text, old, new))
            if isinstance(done, str):
                return {"ok": False, "code": "masked", "error": f"{_rel(path, root)}: {done}",
                        "note": _masked_note(path, shown=True, asked=asked)}
            updated, line = done
        else:
            # Matched in the file's own text (round 3: no marker expansion of the whole file): a marker in old_string is the
            # byte it names, but only in a file that has such bytes (elsewhere a marker is text), and so in new_string.
            if _UNREAD.search(text):
                old, new = _unshown(old), _unshown(new)
            hits = text.count(old)
            if hits == 0:
                return {**await asyncio.to_thread(_there_now, text, old, _rel(path, root)), **changed}
            if hits > 1:
                where = await asyncio.to_thread(_which_lines, text, old, hits)
                return {"ok": False, **changed,
                        "error": f"'old_string' appears {hits} times in {_rel(path, root)}, {where}; "
                                 "give a longer, unique snippet so the right one is edited"}
            at = text.index(old)
            updated = text[:at] + new + text[at + len(old):]
            line = text[:at].count("\n") + 1      # v0.1.66: the step list numbers the edit's diff from here
        try:
            data = _as_written(updated, found, _rel(path, root))
        except NotWritable as exc:
            if hide:
                # #1113: no encoding name for a masked file (it would tell the hidden values' charset)
                return {"ok": False, "code": "masked",
                        "error": f"{_rel(path, root)}: its encoding can't hold some characters of new_string; nothing "
                                 "was changed. Use plain ASCII characters, or ask the user to make this change",
                        "note": _masked_note(path, shown=True, asked=asked)}
            return {"ok": False, "error": str(exc)}
        try:
            # #1131 max review: the write's final check before anything is saved or snapshotted
            resolve_in_workspace(str(path), pin.path, for_write=True, pin=pin, run_later_ok=approved, walk_root=walk,
                                 app_data_ok=other_app)
        except (PathEscape, SecretFile) as exc:
            return _refusal(exc)
        except OSError as exc:
            return {"ok": False, "error": f"cannot check {_rel(path, root)}: {exc}"}
        # 0.1.63 S3: saved once the edit is accepted; a refused one changed nothing.
        await checkpoints.ensure(execution_context.current_run_id(), [root], written=path)
        artifact = _snapshot_write(root, path, data) if keep else None    # #1113: never a credential file's copy
        try:
            left = _write_inside(pin, path, data, approved, walk, other_app, seen=last_read.Seen(now[0]),
                                 edit=True)
            if known:
                last_read.note(path, left, *(() if seen.whole else await asyncio.to_thread(
                    _shown_after, seen, text, updated)))
        except NotAsRead as exc:
            return _refused_unread(exc)
        except (PathEscape, SecretFile) as exc:
            return _refusal(exc)
        except OSError as exc:
            return {"ok": False, "error": f"cannot write {_rel(path, root)}: {exc}"}
        return {"ok": True, "path": _rel(path, root), "line": line, **about, **changed,
                **({"artifact": artifact} if artifact else {})}


# 0.1.63 D1: why a file was not attached, by file_reader's refusal code.
_ATTACH_REFUSED = {
    "invalid_path": "give the path of a file (absolute, ~/ or relative to the workspace)",
    "outside": "it is outside the folders Arslan can read (a project's folder is read only as you chose it: if this is "
               "in one, its notice says how to choose it again)",
    "hidden": "a hidden or credential-shaped file is never attached",
    "missing": "there is no such file",
}


class AttachFileExecutor:
    """0.1.63 D1: attach an existing file to the answer as this run's deliverable: a file card in
    the window, and the file itself on the user's paired iPhone (phone_reads.run_files). Only what
    the model attaches is registered, within the window reader's rules (file_reader.resolve:
    readable folders, no hidden or credential-shaped names, no link leading out), never anything
    under the command sandbox's protected folders (Arslan's own data, keychains, ssh keys), and the
    limits: PHONE_FILE_MAX a file, artifact_store.MAX_FILES a run, and the turn's artifact budget.
    A local effect: the file goes to this Mac's window and the user's own paired iPhone, as
    write_file's snapshots do. Every refusal says it never ran (`executed: False`)."""
    key = "attach_file"

    async def execute(self, args: dict) -> dict:
        from arslan.execution_budget import current
        from server.services import artifact_store, command_sandbox, execution_context, file_reader
        from server.services.phone_reads import PHONE_FILE_MAX

        def refused(error: str) -> dict:
            return {"ok": False, "executed": False, "error": error}
        run_id = execution_context.current_run_id()
        if run_id is None:
            return refused("no run to attach the file to: attach_file works inside a conversation turn "
                           "or background work")
        raw = args.get("path")
        if not isinstance(raw, str) or not raw.strip():
            return refused("path must be a non-empty string")
        path = Path(raw.strip()).expanduser()
        if not path.is_absolute():
            ws = await _workspace_root()
            if ws is None:
                return refused("a relative path needs a workspace; give an absolute or ~/ path")
            path = ws / path
        roots = await file_reader.roots()
        closed = file_reader._closed_ids()
        try:
            path, _ = file_reader.resolve(str(path), roots, closed)
        except file_reader.NotReadable as exc:
            if exc.closed is not None:      # #1193: a closed place below the root: say whose it is
                try:
                    workspace_paths._refuse_app_data(exc.closed, raw.strip(), None)
                except PathEscape as app:
                    name = app.app if isinstance(app, workspace_paths.AppData) else "another app"
                    return refused(f"cannot attach {_home_rel(exc.closed)}: it is {name}'s private data")
            return refused(f"cannot attach {raw.strip()}: {_ATTACH_REFUSED.get(exc.code, exc.code)}")
        # The bytes leave this Mac: a wide workspace (~) must not hand over Arslan's database or a keychain.
        from server.services import project_folders
        # #1205 round 1: by identity, so ~/library/application support/arslan is Arslan's data like the exact spelling
        if project_folders.holds(path, project_folders.identities(command_sandbox.closed_to_tools())):
            return refused(f"cannot attach {_home_rel(path)}: it is in a protected folder "
                           "(Arslan's own data, keychains, ssh keys)")
        # SBX-5b: nor another app's listed private data (its bytes would leave this Mac; no card here).
        try:
            workspace_paths._refuse_app_data(path, raw.strip(), None)
        except PathEscape as exc:
            app = exc.app if isinstance(exc, workspace_paths.AppData) else "another app"
            return refused(f"cannot attach {_home_rel(path)}: it is {app}'s private data")
        if len(artifact_store.list_artifacts(run_id)) >= artifact_store.MAX_FILES:
            return refused(f"this answer already has {artifact_store.MAX_FILES} files, the most one run can hold")
        too_big = f"{_home_rel(path)} is over 20 MB, the most the iPhone can receive"
        try:
            # The resolved path, opened without following a link that replaced it since, and without
            # waiting: a FIFO would block the event loop until someone wrote to it.
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW)
        except OSError as exc:
            return refused(f"cannot read {_home_rel(path)}: {exc.strerror or exc}")
        try:
            # #1195: judged again on what was opened (where O_NOFOLLOW_ANY is missing, Linux, a folder on the way
            # swapped for a link since the check is followed by the open, and only this refuses it)
            real = workspace_paths.judge_fd(fd, raw.strip(), roots)
            # the same refusals as for the name, judged on what was opened (#1202 review: on Linux a swap could land
            # the open on ~/.ssh/config, which the name's checks had never seen)
            if file_reader._hidden_where(real, roots, file_reader._closed_ids()):      # there now: read again
                raise PathEscape("hidden")
            if any(real == folder or folder in real.parents for folder in command_sandbox.closed_to_tools()):
                raise PathEscape("protected")
            workspace_paths._refuse_app_data(real, raw.strip(), None)
        except PathEscape:
            os.close(fd)
            return refused(f"cannot attach {raw.strip()}: {_ATTACH_REFUSED['outside']}")
        budget = current()

        def over_budget(size: int) -> str | None:
            if budget is None or budget.artifact_bytes + size <= budget.limits.artifact_bytes:
                return None
            left = max(0, budget.limits.artifact_bytes - budget.artifact_bytes)
            return (f"{_home_rel(path)} does not fit this turn's file budget "
                    f"({budget.limits.artifact_bytes // 2**20} MB in all, saved files included; "
                    f"{left // 2**20} MB left)")
        st = os.fstat(fd)
        problem = (f"{_home_rel(path)} is not a file" if not stat.S_ISREG(st.st_mode) else
                   too_big if st.st_size > PHONE_FILE_MAX else over_budget(st.st_size))
        if problem:
            os.close(fd)
            return refused(problem)
        with os.fdopen(fd, "rb") as stream:
            data = stream.read(PHONE_FILE_MAX + 1)          # one byte past: it grew since
        if workspace_paths.is_key_json(data):
            return refused(f"cannot attach {raw.strip()}: {_ATTACH_REFUSED['hidden']}")
        if len(data) > PHONE_FILE_MAX:
            return refused(too_big)
        if (problem := over_budget(len(data))) is not None:
            return refused(problem)
        given = args.get("title")
        title = given.strip() if isinstance(given, str) and given.strip() else path.name
        # The extension decides the media type; keep a two-part one (.tar.gz) whole.
        suffix = "".join(path.suffixes[-2:]) if path.suffixes[-2:-1] == [".tar"] else path.suffix
        if suffix and not title.lower().endswith(suffix.lower()):
            title += suffix
        # BR2 / M3 #12: the same key as write_file's snapshot of this path, so the turn offers it once.
        artifact = artifact_store.store_bytes(run_id, title, data, logical_key=_file_key(path))
        return {"ok": True, "path": _home_rel(path), "attached": artifact["title"], "bytes": len(data),
                "media_type": artifact["media_type"], "artifact": artifact}


def _never_kept(path: Path | None, asked, root: Path | None) -> dict:
    """#1113: {"no_copy": True} when the text of a write or an edit is kept nowhere but in the file and the call, else
    {}: not as the run's file, which has no end date, nor in the record of the run's changes (`tool_review.capture`,
    which goes by this). So for a file the tools show masked (`_hidden`: `.env`, and the user's credential files by
    their place) and for a name undo's store doesn't copy either: as asked for, as any link on the way, as resolved
    (`path`; None when it was refused) or as the disk has it. One that can't be told counts too."""
    on_list, at = workspace_paths.is_never_copied_name, workspace_paths.as_asked(asked, root)
    if at is None:
        return {"no_copy": True}
    try:
        path = path or Path(os.path.realpath(at))
        # The file's name at each link on the way, the one asked for first when that is a link; never a folder's.
        names = [read.name for _, read in workspace_paths._link_hops(at, Path(at.anchor))]
        kept = not (_hidden(path, asked, root) or workspace_paths.goes_by(path, on_list) or any(map(on_list, names)))
    except (PathEscape, OSError, ValueError):
        kept = False
    return {} if kept else {"no_copy": True}


async def never_kept(tool: str, args) -> bool:
    """`_never_kept` before the call, for the lines that show and store its arguments (`tool_review.shown_args`)."""
    from server.services import tool_review
    name, call = tool_review.write_call(tool, args)
    if call is None:
        return bool(name)
    await asyncio.to_thread(workspace_paths.warm_secret_identities)
    return bool(await asyncio.to_thread(_never_kept, None, call["path"], await _workspace_root()))


def _snapshot_write(root: Path, path: Path, content: str | bytes):
    """Preserve this output before applying it; a failed snapshot prevents a write.

    This is a deliverable snapshot, not proof of the workspace's later state.
    Scope/path authorization has already run; the model cannot choose its Run.
    """
    from server.services import artifact_store, execution_context
    run_id = execution_context.current_run_id()
    if run_id is None:
        return None  # Legacy direct executors without a recorded Run.
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    return artifact_store.store_bytes(run_id, _rel(path, root), data, logical_key=_file_key(path))


def _file_key(path: Path) -> str:
    """One file's identity across a run's snapshots and attachments (BR2 / M3 #12): its resolved
    path. Before v0.1.64 a snapshot's key was built from the workspace root plus the relative path
    and an attachment had none, so the window and the phone showed one card per write.
    Limitation: the path is not case-folded, so on a case-insensitive volume `docs/A.md` and
    `docs/a.md` (one file) are two keys and two cards; only when a turn spells the path both ways."""
    return hashlib.sha256(("file:" + str(path.resolve())).encode()).hexdigest()
