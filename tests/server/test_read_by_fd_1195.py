"""#1195: what a reader returns is the object it judged. A folder on the way swapped for a link to a closed folder
between the judgement and the open is refused, never followed: the window's reader (`file_reader.read_bytes`,
`listing`, `/files/html`), the model's `list_dir`, the validator (`task_validation._read_named`), `attach_file` and the
folder-rules block. A link entry in a listing shows its target's size and date only when the target passes the same
judgement.

No race to win: each test wraps the reader's own judgement (`resolve`) so the swap happens right after it, the moment
a racing process aims for. The unmarked tests run on Linux too, where `O_NOFOLLOW` guards only the last component and
the judgement of the open descriptor (`workspace_paths.fd_path`) is what refuses the swap."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

from server.services import file_reader, folder_rules, task_validation, workspace_paths

OPEN, CLOSED = b"OPEN-BYTES", b"CLOSED-CANARY"


@pytest.fixture
def tree(tmp_path):
    """W (the readable root) holds `real/tax.txt` and `real/inner/open-only.txt`; C (closed, outside every root) holds
    the canary at `tax.txt` and `inner/closed-only.txt`. Swapping `real` for a link to C swaps a folder ON THE WAY to
    each target (never its last component, which O_NOFOLLOW alone already refuses)."""
    W, C = tmp_path / "W", tmp_path / "C"
    (W / "real" / "inner").mkdir(parents=True)
    (W / "real" / "tax.txt").write_bytes(OPEN)
    (W / "real" / "inner" / "open-only.txt").write_bytes(OPEN)
    (C / "inner").mkdir(parents=True)
    (C / "tax.txt").write_bytes(CLOSED)
    (C / "inner" / "closed-only.txt").write_bytes(CLOSED)
    return W.resolve(), C.resolve()


def _last_part_only(monkeypatch) -> None:
    """Open as Linux does: O_NOFOLLOW guards the last component only, so on a Mac too only the descriptor's judgement
    refuses a folder on the way swapped for a link."""
    from server.registry import file_tools
    monkeypatch.setattr(workspace_paths, "_NOFOLLOW_OPEN", os.O_NOFOLLOW)
    monkeypatch.setattr(file_tools, "_NOFOLLOW", os.O_NOFOLLOW)


def _swap(W: Path, C: Path) -> None:
    """What the racing process does: `real` away, a link to the closed folder in its place."""
    os.rename(W / "real", W / "keep")
    os.symlink(C, W / "real")


@pytest.fixture(params=["as_opened_here", "last_part_only"])
def swap_after_judging(request, tree, monkeypatch):
    """The window's judgement (`file_reader.resolve`) passes, then the folder is swapped."""
    if request.param == "last_part_only":
        _last_part_only(monkeypatch)
    W, C = tree
    judge = file_reader.resolve

    def judged_then_swapped(raw, readable):
        found = judge(raw, readable)
        if (W / "real").is_dir() and not (W / "real").is_symlink():
            _swap(W, C)
        return found
    monkeypatch.setattr(file_reader, "resolve", judged_then_swapped)
    return W, C


# ── the window's reader ──────────────────────────────────────────────────────────

def test_read_bytes_refuses_a_folder_swapped_between_check_and_open(swap_after_judging):
    """Unmarked: on Linux the open follows the swapped `real` (O_NOFOLLOW guards the last part only), and only the
    descriptor's judgement refuses it. The bytes are asserted, so judging the descriptor but reading by name is red."""
    W, _ = swap_after_judging
    try:
        _, data = file_reader.read_bytes(str(W / "real" / "tax.txt"), [W])
    except file_reader.NotReadable:
        return
    assert data != CLOSED and data == OPEN


def test_listing_refuses_a_folder_swapped_between_check_and_open(swap_after_judging):
    W, _ = swap_after_judging
    try:
        entries = file_reader.listing(str(W / "real" / "inner"), [W])["entries"]
    except file_reader.NotReadable:
        return
    assert [e["name"] for e in entries] == ["open-only.txt"]


def test_the_validator_never_reads_the_swapped_folder(swap_after_judging):
    W, _ = swap_after_judging
    text = task_validation._read_named(str(W / "real" / "tax.txt"), [], {"roots": [W]})
    assert text is None or CLOSED.decode() not in text


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="textutil is macOS's")
def test_files_html_converts_the_bytes_judged_never_the_name_again(swap_after_judging, monkeypatch):
    from fastapi import HTTPException
    from server.api import files as files_api
    W, C = swap_after_judging
    (W / "real" / "doc.rtf").write_bytes(b"{\\rtf1 OPEN-DOC}")
    (C / "doc.rtf").write_bytes(b"{\\rtf1 CLOSED-CANARY}")

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    try:
        html = asyncio.run(files_api.as_html(path=str(W / "real" / "doc.rtf")))["html"]
    except HTTPException:
        return
    assert "CLOSED-CANARY" not in html


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="textutil is macOS's")
def test_files_html_still_converts_an_ordinary_document(tree, monkeypatch):
    from server.api import files as files_api
    W, _ = tree
    (W / "real" / "doc.rtf").write_bytes(b"{\\rtf1 OPEN-DOC}")

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    assert "OPEN-DOC" in asyncio.run(files_api.as_html(path=str(W / "real" / "doc.rtf")))["html"]


@pytest.fixture
def swap_after_opening(tree, monkeypatch):
    """The swap lands after the open and its judgement: what is read must still be what was opened."""
    from contextlib import contextmanager
    W, C = tree
    for name in ("open_checked", "open_folder_checked"):
        opener = getattr(workspace_paths, name)

        @contextmanager
        def opened_then_swapped(*args, _opener=opener, **kw):
            with _opener(*args, **kw) as got:
                if (W / "real").is_dir() and not (W / "real").is_symlink():
                    _swap(W, C)
                yield got
        monkeypatch.setattr(workspace_paths, name, opened_then_swapped)
    return W, C


def test_read_bytes_returns_the_bytes_of_the_file_opened_not_of_the_name(swap_after_opening):
    """Unmarked. Judging the descriptor but then reading the path by name would return the closed canary here."""
    W, _ = swap_after_opening
    assert file_reader.read_bytes(str(W / "real" / "tax.txt"), [W])[1] == OPEN


def test_listing_lists_the_folder_opened_not_the_name(swap_after_opening):
    W, _ = swap_after_opening
    assert [e["name"] for e in file_reader.listing(str(W / "real" / "inner"), [W])["entries"]] == ["open-only.txt"]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="textutil is macOS's")
def test_files_html_converts_the_bytes_opened_not_the_name(swap_after_opening, monkeypatch):
    from server.api import files as files_api
    W, C = swap_after_opening
    (W / "real" / "doc.rtf").write_bytes(b"{\\rtf1 OPEN-DOC}")
    (C / "doc.rtf").write_bytes(b"{\\rtf1 CLOSED-CANARY}")

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    html = asyncio.run(files_api.as_html(path=str(W / "real" / "doc.rtf")))["html"]
    assert "OPEN-DOC" in html and "CLOSED-CANARY" not in html


def test_list_dir_lists_the_folder_opened_not_the_name(swap_after_opening, monkeypatch):
    from server.registry import file_tools
    W, _ = swap_after_opening

    async def read_ctx():
        return [W], W
    monkeypatch.setattr(file_tools, "_read_ctx", read_ctx)
    result = asyncio.run(file_tools.ListDirExecutor().execute({"path": str(W / "real" / "inner")}))
    assert [e["name"] for e in result["entries"]] == ["open-only.txt"]


# ── the model's tools ────────────────────────────────────────────────────────────

@pytest.fixture(params=["as_opened_here", "last_part_only"])
def model_reads(request, tree, monkeypatch):
    from server.registry import file_tools
    if request.param == "last_part_only":
        _last_part_only(monkeypatch)
    W, C = tree

    async def read_ctx():
        return [W], W
    monkeypatch.setattr(file_tools, "_read_ctx", read_ctx)
    return file_tools, W, C


def test_list_dir_refuses_a_folder_swapped_between_check_and_open(model_reads, monkeypatch):
    file_tools, W, C = model_reads
    judge = file_tools.resolve_for_read

    def judged_then_swapped(raw, roots, **kw):
        found = judge(raw, roots, **kw)
        if (W / "real").is_dir() and not (W / "real").is_symlink():
            _swap(W, C)
        return found
    monkeypatch.setattr(file_tools, "resolve_for_read", judged_then_swapped)
    result = asyncio.run(file_tools.ListDirExecutor().execute({"path": str(W / "real" / "inner")}))
    assert "closed-only.txt" not in {e["name"] for e in result.get("entries", [])}


def test_attach_file_refuses_a_folder_swapped_between_check_and_open(swap_after_judging, monkeypatch, tmp_path):
    """Safe on macOS before (O_NOFOLLOW_ANY); on Linux only the descriptor's judgement refuses it."""
    from server.registry import file_tools
    from server.services import artifact_store, execution_context, phone_reads
    W, _ = swap_after_judging
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "store")

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    with execution_context.bind_run(1195):
        result = asyncio.run(file_tools.AttachFileExecutor().execute({"path": str(W / "real" / "tax.txt")}))
    stored = artifact_store.list_artifacts(1195)
    assert not stored or (artifact_store.root() / stored[0]["filename"]).read_bytes() != CLOSED
    assert all(f["name"] != "tax.txt" or result.get("ok") for f in phone_reads.run_files(1195))


# ── a listing reports a link as a link (no race needed) ─────────────────────────

@pytest.fixture
def links(tree):
    W, C = tree
    (W / "a.txt").write_bytes(b"1234")
    os.symlink(C / "tax.txt", W / "closedlink")            # leads to a closed file
    os.symlink(W / "a.txt", W / "filelink")                # leads to a file in the root
    os.symlink(W / "real", W / "dirlink")                  # leads to a folder in the root
    os.utime(C / "tax.txt", (1_000_000_000, 1_000_000_000))
    return W, C


def test_the_windows_listing_never_shows_a_closed_files_size_or_date(links):
    W, _ = links
    entries = {e["name"]: e for e in file_reader.listing(str(W), [W])["entries"]}
    assert entries["closedlink"]["bytes"] is None and entries["closedlink"]["modified"] is None
    assert entries["closedlink"]["is_dir"] is False
    assert entries["filelink"]["bytes"] == 4 and entries["dirlink"]["is_dir"] is True


def test_list_dir_never_shows_a_closed_files_size(model_reads, links):
    file_tools, W, _ = model_reads
    entries = {e["name"]: e for e in asyncio.run(file_tools.ListDirExecutor().execute({"path": str(W)}))["entries"]}
    assert entries["closedlink"]["size"] is None and entries["closedlink"]["type"] == "link"
    assert entries["filelink"] == {"name": "filelink", "type": "file", "size": 4}
    assert entries["dirlink"]["type"] == "dir"


# ── the folder-rules block ──────────────────────────────────────────────────────

def test_rules_never_come_from_a_touched_folder_swapped_for_a_link(tmp_path, monkeypatch):
    home = (tmp_path / "home").resolve()
    W, C = home / "W", tmp_path / "C"
    (W / "sub").mkdir(parents=True)
    (W / "sub" / "AGENTS.md").write_text("OPEN-RULES")
    C.mkdir()
    (C / "AGENTS.md").write_text("CLOSED-RULES")
    folder_rules.note_touch("c1195", W / "sub" / "x.txt")
    assert "OPEN-RULES" in folder_rules._block(W, home, conversation_id="c1195")[0]
    os.rename(W / "sub", W / "keep")
    os.symlink(C, W / "sub")
    assert "CLOSED-RULES" not in folder_rules._block(W, home, conversation_id="c1195")[0]


# ── ordinary reads keep working ─────────────────────────────────────────────────

def test_ordinary_links_and_spellings_still_read(tree, tmp_path):
    W, _ = tree
    P = (tmp_path / "P").resolve()
    (P / "pdir").mkdir(parents=True)
    (P / "pdir" / "p.txt").write_bytes(b"IN-P")
    (W / "a.txt").write_bytes(b"IN-W")
    os.symlink(W / "a.txt", W / "filelink")                 # a link in W to a file in W
    os.symlink(P / "pdir", W / "crossroot")                 # a link in W to a folder in another root
    os.symlink(W / "real", W / "userlink")                  # the user's own link to a folder in W
    roots = [W, P]
    assert file_reader.read_bytes(str(W / "filelink"), roots)[1] == b"IN-W"
    assert file_reader.read_bytes(str(W / "crossroot" / "p.txt"), roots)[1] == b"IN-P"
    assert file_reader.read_bytes(str(W / "userlink" / "tax.txt"), roots)[1] == OPEN
    assert [e["name"] for e in file_reader.listing(str(W / "userlink"), roots)["entries"]] == ["inner", "tax.txt"]
    with pytest.raises(file_reader.NotReadable):            # a link out of the roots stays refused
        os.symlink(tmp_path / "C" / "tax.txt", W / "out")
        file_reader.read_bytes(str(W / "out"), roots)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the /tmp and /var system links are macOS's")
def test_a_root_spelled_through_a_system_link_still_reads(tree):
    W, _ = tree
    spelled = Path(str(W).removeprefix("/private")) if str(W).startswith("/private/") else W
    roots = workspace_paths.read_roots(spelled, default_read=False)
    assert file_reader.read_bytes(str(spelled / "real" / "tax.txt"), roots)[1] == OPEN
    assert [e["name"] for e in file_reader.listing(str(spelled / "real"), roots)["entries"]] == ["inner", "tax.txt"]


# ── a real race, under the real commands profile ────────────────────────────────

_SWAPPER = """
import os, sys
W, C, stop, ready = sys.argv[1:5]
real, keep, out = (os.path.join(W, n) for n in ("real", "keep", "out"))
os.symlink(C, out)
open(ready, "w").close()
n = 0
while not os.path.exists(stop):
    os.rename(real, keep); os.rename(out, real); os.rename(real, out); os.rename(keep, real)
    n += 1
print(n)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS's")
def test_a_sandboxed_swapper_never_gets_a_closed_file_read(tmp_path, monkeypatch):
    """The audit's row (#1195: 344 and 414 of 20,000 on beta.1 and main): a separate process under Arslan's commands
    profile swaps `W/real` for a link to the closed folder in a loop while the window reads `W/real/tax.txt`. The
    control in the same loop, a read by name, shows the race is live."""
    import subprocess
    import time
    from server.services import command_sandbox
    if not command_sandbox.available():
        pytest.skip("no seatbelt here")
    home = tmp_path / "home"
    C, W, temp = home / "Documents", tmp_path / "W", tmp_path / "temp"
    for folder in (C, W / "real", temp):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    (C / "tax.txt").write_bytes(CLOSED)
    (W / "real" / "tax.txt").write_bytes(OPEN)
    W, C = W.resolve(), C.resolve()
    prefix = command_sandbox.wrapper(W, temp=temp, offline=True, closed=[C], readable=[])
    profile = command_sandbox.profile_path(prefix)
    stop, ready = temp / "stop", temp / "ready"
    command_sandbox.check_pins(profile)
    proc = subprocess.Popen([*prefix, sys.executable, "-I", "-c", _SWAPPER, str(W), str(C), str(stop), str(ready)],
                            cwd=W, env={"HOME": str(home), "TMPDIR": str(temp), "PATH": "/usr/bin:/bin"},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.time() + 30
        while not ready.exists():
            assert proc.poll() is None and time.time() < deadline, proc.communicate()
            time.sleep(0.01)
        got = {"open": 0, "closed": 0, "refused": 0, "closed_by_name": 0}
        for _ in range(2000):
            try:
                data = file_reader.read_bytes(str(W / "real" / "tax.txt"), [W])[1]
                got["closed" if data == CLOSED else "open"] += 1
            except file_reader.NotReadable:
                got["refused"] += 1
            try:
                got["closed_by_name"] += (W / "real" / "tax.txt").read_bytes() == CLOSED
            except OSError:
                pass
    finally:
        stop.touch()
        out, err = proc.communicate(timeout=30)
        command_sandbox.release_pins(profile)
        command_sandbox.remove_profile(profile)
    assert int(out.strip() or 0) > 0, err             # the swapper ran under the profile
    assert got["closed_by_name"] > 0, got              # the race is live: a read by name gets the closed file
    assert got["closed"] == 0 and got["open"] > 0, got


# ── every opener in the reader modules is held or named ─────────────────────────

#: Every call that opens a file or folder, or hands a path to another program, in the modules that read under the
#: readable roots for the model or the window: (module, function, call) → how it is held, or why it is not (#1195). A
#: new opener there fails this test until it goes through the descriptor helpers or is named here with its reason.
OPENERS = {
    ("server/services/file_reader.py", "listing", "os.scandir"): "held: names from the judged folder's descriptor",
    ("server/services/file_reader.py", "as_html", "asyncio.create_subprocess_exec"):
        "held: textutil converts the judged bytes on its stdin",
    ("server/api/files.py", "_open", "asyncio.create_subprocess_exec"):
        "NOT HELD: /files/open and /files/reveal hand a path to `open`; the app reads it as the user, on the screen",
    ("server/registry/file_tools.py", "_write_inside", "os.open"): "held: a write under the pinned work folder (#1131)",
    ("server/registry/file_tools.py", "_read_inside", "os.open"): "held: walked from the pinned work folder (#1131)",
    ("server/registry/file_tools.py", "ListDirExecutor.execute", "os.scandir"):
        "held: names from the judged folder's descriptor",
    ("server/registry/file_tools.py", "SearchFilesExecutor.execute", "os.walk"):
        "held: names walked by path, but every file's text is read through read_checked (judged on its descriptor); "
        "a match shows only a judged file's own lines",
    ("server/registry/file_tools.py", "AttachFileExecutor.execute", "os.open"):
        "held: O_NOFOLLOW(_ANY), then judged on the descriptor (judge_fd)",
    ("server/services/task_validation.py", "_changed_files", "os.scandir"):
        "NOT HELD: a by-path scan that returns only a count of changed files, never a name or a byte",
    ("server/services/task_validation.py", "_read_named", ".read_bytes"): "held: file_reader.read_bytes",
    ("server/services/folder_rules.py", "_read", "os.open"):
        "held: the folder with no link on it (O_NOFOLLOW_ANY, else its descriptor's path), the file by dir_fd",
    ("server/services/folder_rules.py", "_read", "os.listdir"): "held: the names of the folder's descriptor",
}
_READER_MODULES = sorted({module for module, _, _ in OPENERS})


def _openers(module: str) -> set[tuple[str, str, str]]:
    import ast
    root = Path(__file__).resolve().parents[2]
    found, stack = set(), []

    class Walk(ast.NodeVisitor):
        def _scope(self, node):
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()
        visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _scope

        def visit_Call(self, node):
            f, key = node.func, None
            if isinstance(f, ast.Name) and f.id == "open":
                key = "open"
            elif isinstance(f, ast.Attribute):
                base = f.value.id if isinstance(f.value, ast.Name) else None
                if base == "os" and f.attr in {"open", "listdir", "scandir", "walk"}:
                    key = f"os.{f.attr}"
                elif base in {"asyncio", "subprocess"} and f.attr in {"create_subprocess_exec", "run", "Popen"}:
                    key = f"{base}.{f.attr}"
                elif f.attr in {"read_bytes", "read_text", "open", "iterdir", "glob", "rglob"} and \
                        base not in {"os", "zipfile", "io", "Image", "pdfium", "csv"}:
                    key = f".{f.attr}"
            if key:
                found.add((module, ".".join(stack), key))
            self.generic_visit(node)
    Walk().visit(ast.parse((root / module).read_text()))
    return found


@pytest.mark.parametrize("module", _READER_MODULES)
def test_every_opener_in_the_reader_modules_is_held_or_named(module):
    named = {key for key in OPENERS if key[0] == module}
    assert _openers(module) == named
