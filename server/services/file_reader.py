"""Reading files in Arslan's own window (0.1.58 §2–§3): the right panel's folder browser,
the reader, and clickable paths in replies.

The boundary is the same one Arslan's read tools use (workspace_paths.read_roots — the
workspace, plus Desktop/Documents/Downloads when "default read" is on), plus each active
project's folder and Arslan's own artifacts. Inside it:

* a path is resolved (symlinks followed) before it is judged, so a link cannot lead out; then it is opened with no
  link on it and judged again on the open descriptor, and the bytes and names come from that descriptor (#1195);
* dot-files and dot-folders are neither listed nor read, nor are credential-shaped names
  (workspace_paths.is_secret_name);
* bytes go to the page only through an authenticated fetch, never as a page served from
  Arslan's own origin (the API sends them as an attachment, see server/api/files.py).

Outside it Arslan does not read the file; the window can only reveal it in Finder.
"""
from __future__ import annotations

import asyncio
import csv
import errno
import io
import os
import re
import stat as _stat         # `stat` is this module's batch stat below
import zipfile
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from server.services import workspace_paths
from server.services.workspace_paths import _contained, is_secret_name, read_roots
from arslan.aio import within

MAX_BYTES = 50 * 1024 * 1024        # the reader's cap (as the artifact preview's)
LIST_LIMIT = 500                    # entries per folder, then "显示更多"
TABLE_ROWS = 1000                   # rows shown for csv/xlsx
STAT_LIMIT = 50                     # paths per batch stat (one message's worth)
PDF_PAGES = 30                      # pages rendered as images when WebKit cannot show a PDF


class NotReadable(Exception):
    """Outside the readable roots, hidden, credential-shaped, missing or too big."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
        self.closed: Path | None = None


async def roots() -> list[Path]:
    from server.db import session as db_session
    from server.services import artifact_store, settings_service
    from server.services import project_folders
    async with db_session.AsyncSessionLocal() as db:
        ws = await settings_service.workspace_dir(db)
        default_read = await settings_service.default_read_enabled(db)
        found, _ = await project_folders.opened(db)     # #1193: each as the user chose it, never resolved again
    out = read_roots(ws, default_read=default_read)
    out += [f.real for f in found if f.real not in out]
    for raw in [str(artifact_store.root())]:
        try:
            p = Path(str(raw).strip()).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if str(raw).strip() and p.is_dir() and p not in out:
            out.append(p)
    return out


def _hidden(path: Path, root: Path) -> bool:
    rel = _below(path, root)
    return any(part.startswith(".") for part in rel.parts) or workspace_paths.goes_by(path, is_secret_name)


def _below(path: Path, root: Path) -> Path:
    """`path` relative to `root`, also when the two are spelt differently (case, Unicode form, the Data volume's): from
    the folder above `path` that is `root` by identity."""
    if path == root:
        return Path()
    try:
        return path.relative_to(root)
    except ValueError:
        pass
    try:
        want = os.stat(root)
    except OSError:
        return path
    for above in path.parents:
        try:
            st = os.stat(above)
        except OSError:
            continue
        if (st.st_dev, st.st_ino) == (want.st_dev, want.st_ino):
            return path.relative_to(above)
    return path


def resolve(raw: str, readable: list[Path],
            closed: set[tuple[int, int]] | Callable[[], set[tuple[int, int]]] | None = None) -> tuple[Path, Path]:
    """(path, its root) for a readable path, or NotReadable. `closed`: `_closed_ids`, from a caller that judges more with
    it, or what reads it, asked only once the path is inside a root: nothing is looked at for one that is in none."""
    text = (raw or "").strip()
    if not text or "\x00" in text:
        raise NotReadable("invalid_path")
    p = Path(text).expanduser()
    if not p.is_absolute():
        raise NotReadable("invalid_path")
    try:
        resolved = p.resolve()
    except (OSError, RuntimeError):
        raise NotReadable("invalid_path") from None
    # The roots holding the path, by spelling or else by identity (#1205 round 2: a project typed as ~/documents/proj
    # is recorded as ~/Documents/proj, and its own files keep the typed spelling); the nearest one decides.
    from server.services import workspace_paths
    holding = [r for r in readable if _contained(resolved, r) or workspace_paths._within(resolved, r)]
    root = max(holding, key=lambda r: len(r.parts), default=None)
    if root is None:
        raise NotReadable("outside")
    if _closed_below(resolved, root, (closed or _closed_ids)() if closed is None or callable(closed) else closed):
        refused = NotReadable("outside")
        refused.closed = resolved           # for a caller that names the place (attach_file: whose data it is)
        raise refused
    if _hidden(resolved, root):
        raise NotReadable("hidden")
    if not resolved.exists():
        raise NotReadable("missing")
    return resolved, root


def _closed_ids() -> set[tuple[int, int]]:
    """What a root never opens below it (#1193), by identity (#1205 audit F1: a case, Unicode-form or
    /System/Volumes/Data spelling is that folder): Desktop, Documents and Downloads, Arslan's own data, your keys and
    secrets, other apps' data. As they are now: read once at the start of a call, which hands it down, and never kept for
    the next one, since a place can be made, or made again, at any moment."""
    from server.services import command_sandbox, project_folders
    from server.services.workspace_paths import green_roots
    return project_folders.identities([*green_roots(), *command_sandbox.arslan_protected(),
                                       *command_sandbox.user_secrets(), *command_sandbox.app_data()])


def _closed_below(path: Path, root: Path, closed: set[tuple[int, int]]) -> bool:
    """`path` is in a closed place strictly below the root holding it (a project or work folder at ~ doesn't open
    Documents or Messages); a root that is such a place, or inside one, is the user's own choice."""
    from server.services import project_folders
    try:
        st = os.stat(root)
    except OSError:
        return True
    return project_folders.holds(path, closed, below=(st.st_dev, st.st_ino))


def _home(path: Path) -> str:
    home = Path.home()
    return "~/" + str(path.relative_to(home)) if path != home and path.is_relative_to(home) else str(path)


def _allowed(readable: list[Path]) -> Path | None:
    """Arslan's artifacts are a root of the window's reader though they sit in Arslan's own data: the descriptor's
    judgement lets them be read when the caller's roots carry them (the window's and the validator's do). The roots
    decide in any case: `_hidden_where` refuses anything outside them."""
    from server.services import artifact_store
    store = artifact_store.root().resolve()
    return store if store in readable else None


def _hidden_where(real: Path, readable: list[Path], closed: set[tuple[int, int]]) -> bool:
    """`_hidden` and the closed places below a root (#1193), judged on where the open object is (its descriptor's
    path) under the nearest root holding it, by identity: what `resolve` judged by the path is judged again on what
    was opened, so a swap in between can't land in Documents or another app's data below a project at ~."""
    holding = [r for r in readable if workspace_paths._within(real, r)]
    root = max(holding, key=lambda r: len(r.parts), default=None)
    if root is None:
        return True
    rel = _below(real, root).parts
    return any(part.startswith(".") for part in rel) or is_secret_name(real.name) or _closed_below(real, root, closed)


_UNREADABLE = {errno.EACCES, errno.EPERM}


@contextmanager
def _judged(kind: str, path: Path, raw: str, readable: list[Path], closed: set[tuple[int, int]]):
    """#1195: open what `resolve` judged with no link on it, and judge the open object again where it is: inside a
    root, not hidden, not Arslan's data. A folder swapped for a link since the judgement is refused, never followed.
    One the user can't open (permissions) is `unreadable`, not taken for a change."""
    opener = workspace_paths.open_folder_checked if kind == "folder" else workspace_paths.open_checked
    try:
        with opener(path, raw, readable, allowed=_allowed(readable)) as (handle, info):
            real = info if kind == "folder" else workspace_paths.fd_path(handle.fileno())
            if real is None or _hidden_where(real, readable, closed):
                raise NotReadable("hidden")
            yield handle, info
    except workspace_paths.PathEscape:
        raise NotReadable("outside") from None
    except workspace_paths.SecretFile:
        raise NotReadable("hidden") from None
    except OSError as exc:
        raise NotReadable("unreadable" if exc.errno in _UNREADABLE else "missing") from None


def _entry(fd: int, path: Path, name: str, readable: list[Path], own: list[Path],
           closed: set[tuple[int, int]]) -> dict | None:
    """One listed entry, read relative to the listed folder's descriptor. A link's target size and date are shown only
    when where it leads (`link_target`: the kernel follows it once) is inside a root, not hidden and not Arslan's data;
    else it is listed with neither (a link to a closed file shows nothing of it)."""
    try:
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except OSError:
        return None
    if _stat.S_ISLNK(st.st_mode):
        target = workspace_paths.link_target(fd, name)
        if target is None or _hidden_where(target[0], readable, closed) or any(_contained(target[0], o) for o in own):
            return {"name": name, "path": _home(path / name), "is_dir": False, "bytes": None, "modified": None}
        st = target[1]
    is_dir = _stat.S_ISDIR(st.st_mode)
    return {"name": name, "path": _home(path / name), "is_dir": is_dir, "bytes": None if is_dir else st.st_size,
            "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()}


def listing(raw: str, readable: list[Path], *, offset: int = 0) -> dict:
    from server.services import command_sandbox
    closed = _closed_ids()
    path, root = resolve(raw, readable, closed)
    if not path.is_dir():
        raise NotReadable("not_a_folder")
    own = [Path(os.path.realpath(p)) for p in command_sandbox.arslan_protected()]
    with _judged("folder", path, raw, readable, closed) as (fd, _real):
        # Names and kinds from the descriptor (a link sorts as a file), sorted and cut to the page before any entry
        # is judged, so a big folder costs what one page does (#1202 review).
        with os.scandir(fd) as found:
            names = sorted((not e.is_dir(follow_symlinks=False), e.name.lower(), e.name) for e in found
                           if not e.name.startswith(".") and not is_secret_name(e.name))
        page = [c for c in (_entry(fd, path, name, readable, own, closed) for *_, name in names[offset:offset + LIST_LIMIT])
                if c is not None]
    crumbs = []
    cur = path
    while True:
        crumbs.append({"name": cur.name or _home(cur), "path": _home(cur)})
        if cur == root or cur.parent == cur:
            break
        cur = cur.parent
    return {"path": _home(path), "root": _home(root), "crumbs": list(reversed(crumbs)), "entries": page,
            "total": len(names), "more": offset + LIST_LIMIT < len(names)}


def read_bytes(raw: str, readable: list[Path], closed: set[tuple[int, int]] | None = None) -> tuple[Path, bytes]:
    closed = _closed_ids() if closed is None else closed
    path, _ = resolve(raw, readable, closed)
    if not path.is_file():
        raise NotReadable("not_a_file")
    with _judged("file", path, raw, readable, closed) as (handle, info):        # #1195: the bytes of what was judged
        if info.st_size > MAX_BYTES:
            raise NotReadable("too_big")
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise NotReadable("too_big")
    return path, data


def stat(paths: list[str], readable: list[Path]) -> list[dict]:
    out, closed = [], _closed_ids()
    for raw in paths[:STAT_LIMIT]:
        item = {"path": raw, "exists": False, "readable": False, "is_dir": False}
        try:
            p = Path((raw or "").strip()).expanduser()
            if p.is_absolute() and p.exists():
                item["exists"] = True
                item["is_dir"] = p.is_dir()
                try:
                    resolve(raw, readable, closed)
                    item["readable"] = True
                except NotReadable:
                    pass
        except (OSError, RuntimeError, ValueError):
            pass
        out.append(item)
    return out


def table(name: str, data: bytes) -> dict:
    """csv / tsv / xlsx as rows: {"sheets": [{"name", "rows", "truncated"}]}."""
    ext = name.rsplit(".", 1)[-1].lower()
    if ext in ("csv", "tsv"):
        text = data.decode("utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(text), delimiter="\t" if ext == "tsv" else ",")
        rows = []
        for row in reader:
            if len(rows) >= TABLE_ROWS:
                return {"sheets": [{"name": name, "rows": rows, "truncated": True}]}
            rows.append([c[:500] for c in row[:100]])
        return {"sheets": [{"name": name, "rows": rows, "truncated": False}]}
    if ext == "xlsx":
        return _xlsx(data)
    raise NotReadable("not_a_table")


def _col(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _xlsx(data: bytes) -> dict:
    from server.services.input_formats import NS, InputError, _xml
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            strings = (["".join(n.itertext()) for n in _xml(archive, "xl/sharedStrings.xml").findall("s:si", NS)]
                       if "xl/sharedStrings.xml" in names else [])
            titles: list[str] = []
            if "xl/workbook.xml" in names:
                titles = [s.get("name", "") for s in _xml(archive, "xl/workbook.xml").findall(".//s:sheets/s:sheet", NS)]
            sheets_xml = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                                key=lambda n: int(re.search(r"(\d+)\.xml", n)[1]))[:20]
            sheets = []
            for i, sheet in enumerate(sheets_xml):
                grid: dict[int, dict[int, str]] = {}
                truncated = False
                for cell in _xml(archive, sheet).findall(".//s:sheetData/s:row/s:c", NS):
                    m = re.fullmatch(r"([A-Z]{1,3})([1-9]\d{0,6})", cell.get("r", ""))
                    if not m:
                        continue
                    r, c = int(m[2]) - 1, _col(m[1])
                    if r >= TABLE_ROWS:
                        truncated = True
                        continue
                    if c >= 100:
                        continue
                    value = cell.findtext("s:v", "", NS)
                    if cell.get("t") == "s":
                        try:
                            value = strings[int(value)]
                        except (ValueError, IndexError):
                            value = ""
                    elif cell.get("t") == "inlineStr":
                        node = cell.find("s:is", NS)
                        value = "".join(node.itertext()) if node is not None else ""
                    grid.setdefault(r, {})[c] = value[:500]
                width = max((max(row) + 1 for row in grid.values() if row), default=0)
                rows = [[grid.get(r, {}).get(c, "") for c in range(width)] for r in range(max(grid, default=-1) + 1)]
                sheets.append({"name": titles[i] if i < len(titles) and titles[i] else f"Sheet{i + 1}",
                               "rows": rows, "truncated": truncated})
            return {"sheets": sheets}
    except (zipfile.BadZipFile, InputError, OSError, KeyError):
        raise NotReadable("unreadable") from None


#: textutil's input formats, by suffix (an .rtfd is a folder: `read_bytes` never returns one).
_DOCUMENTS = {".docx": "docx", ".doc": "doc", ".rtf": "rtf", ".odt": "odt", ".wordml": "wordml",
              ".webarchive": "webarchive"}


def _document_format(data: bytes) -> str | None:
    """What the bytes clearly are, as textutil names it; None when they don't say for sure (#1202 review: on stdin
    textutil doesn't sniff the content, as it does for a file, so a mislabelled document would come out blank)."""
    head = data[:512].removeprefix(b"\xef\xbb\xbf").lstrip()
    if head.startswith(b"{\\rtf"):
        return "rtf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                kind = package.read("mimetype") if "mimetype" in package.namelist() else b""
        except (zipfile.BadZipFile, KeyError, OSError):
            return None
        return "odt" if b"opendocument.text" in kind else "docx"
    if data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        return "doc"
    if data.startswith(b"bplist"):
        return "webarchive"
    if head[:64].lower().startswith((b"<!doctype html", b"<html")):
        return "html"
    return None


async def _textutil(args: list[str], data: bytes | None) -> str:
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/textutil", *args, stdin=asyncio.subprocess.PIPE if data is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await within(proc.communicate(data), 20)
    except asyncio.TimeoutError:
        proc.kill()
        raise NotReadable("unreadable") from None
    if proc.returncode != 0:
        raise NotReadable("unreadable")
    return out.decode("utf-8", errors="replace")


async def as_html(path: Path, data: bytes) -> str:
    """docx / doc / rtf / odt → HTML with macOS's own textutil (shown sandboxed, no scripts). #1195: it converts the
    bytes `read_bytes` read from the file it judged, never the path opened again by name: on its stdin when the bytes
    say what they are; otherwise from a private copy (0600, in a fresh folder in Arslan's own data, which every
    sandboxed command is closed out of), under the file's own suffix, so textutil sniffs it as it does on main, and the
    copy is removed. On every route textutil loads and writes no subsidiary resources (`-noload -nostore`): a
    webarchive's remote css, images and frames would otherwise be fetched by the server when the user opens it."""
    import shutil
    import tempfile
    from server import config
    if path.suffix.lower() not in _DOCUMENTS:
        raise NotReadable("not_a_document")
    quiet = ["-noload", "-nostore"]
    if (kind := _document_format(data)) is not None:
        return await _textutil(["-format", kind, *quiet, "-convert", "html", "-stdout", "-stdin"], data)
    area = Path(config.data_dir()) / "reader"
    area.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=area))
    try:
        copy = folder / ("document" + path.suffix.lower())
        fd = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        return await _textutil([*quiet, "-convert", "html", "-stdout", str(copy)], None)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def pdf_page(data: bytes, page: int) -> tuple[bytes, int]:
    """One PDF page as PNG (the fallback when WebKit cannot show the PDF itself)."""
    import pypdfium2 as pdfium

    from server.services.ingest import PDFIUM
    with PDFIUM:
        doc = pdfium.PdfDocument(data)
        try:
            count = len(doc)
            if not 0 <= page < min(count, PDF_PAGES):
                raise NotReadable("no_page")
            image = doc[page].render(scale=1.6).to_pil()
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue(), count
        finally:
            doc.close()
