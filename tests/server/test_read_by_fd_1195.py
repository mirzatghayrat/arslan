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

    def judged_then_swapped(raw, readable, closed=None):
        found = judge(raw, readable, closed)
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


# ── round 2 (#1202 max review) ───────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="textutil is macOS's")
@pytest.mark.parametrize("make,name", [("rtf", "rtf-as.doc"), ("html", "html-as.doc"), ("docx", "docx-as.doc"),
                                       ("rtf", "rtf-as.docx"), ("odt", "odt-as.docx")])
def test_files_html_reads_what_the_bytes_are_not_the_suffix(tree, monkeypatch, tmp_path, make, name):
    """On stdin textutil doesn't sniff the content, as it does for a file: the format comes from the bytes."""
    import subprocess
    from server.api import files as files_api
    W, _ = tree
    src = tmp_path / "src.rtf"
    src.write_bytes(b"{\\rtf1 TEXTUTILOK}")
    if make == "rtf":
        data = src.read_bytes()
    elif make == "html":
        data = b"<html><body><p>TEXTUTILOK</p></body></html>"
    else:
        out = tmp_path / f"src.{make}"
        subprocess.run(["/usr/bin/textutil", "-convert", make, "-output", str(out), str(src)], check=True)
        data = out.read_bytes()
    (W / name).write_bytes(data)

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    assert "TEXTUTILOK" in asyncio.run(files_api.as_html(path=str(W / name)))["html"]


def test_a_link_to_a_fifo_never_hangs_a_listing(tree, monkeypatch):
    """Unmarked. A link target is opened only for its metadata, never waiting on a FIFO (O_EVTONLY / O_NONBLOCK)."""
    import threading
    from server.registry import file_tools
    W, _ = tree
    os.mkfifo(W / "pipe")
    os.symlink(W / "pipe", W / "pipelink")

    async def read_ctx():
        return [W], W
    monkeypatch.setattr(file_tools, "_read_ctx", read_ctx)
    done = {}
    worker = threading.Thread(target=lambda: done.update(
        window=file_reader.listing(str(W), [W]),
        model=asyncio.run(file_tools.ListDirExecutor().execute({"path": str(W)}))), daemon=True)
    worker.start()
    worker.join(10)
    assert "window" in done and "model" in done, "a listing waited on a FIFO"


def test_rules_never_come_from_a_folder_above_swapped_on_linux(tmp_path, monkeypatch):
    """Unmarked. Opened as Linux does (O_NOFOLLOW guards the last component only), only the descriptor's path check
    refuses a touched folder whose parent was swapped for a link."""
    _last_part_only(monkeypatch)
    home = (tmp_path / "home").resolve()
    W, C = home / "W", tmp_path / "C"
    (W / "sub" / "inner").mkdir(parents=True)
    (W / "sub" / "inner" / "AGENTS.md").write_text("OPEN-RULES")
    (C / "inner").mkdir(parents=True)
    (C / "inner" / "AGENTS.md").write_text("CLOSED-RULES")
    folder_rules.note_touch("c1195l", W / "sub" / "inner" / "x.txt")
    os.rename(W / "sub", W / "keep")
    os.symlink(C, W / "sub")
    assert "CLOSED-RULES" not in folder_rules._block(W, home, conversation_id="c1195l")[0]


def test_the_artifact_store_is_readable_only_when_the_caller_carries_it(tree, monkeypatch, tmp_path):
    """Unmarked. A swap that lands the open in the artifact store (Arslan's data) is refused for a caller whose roots
    don't carry it (the validator's), which only the descriptor's judgement can see on Linux."""
    from server.services import artifact_store
    W, _ = tree
    store = (tmp_path / "store").resolve()
    store.mkdir()
    (store / "tax.txt").write_bytes(CLOSED)
    monkeypatch.setattr(artifact_store, "root", lambda: store)
    _last_part_only(monkeypatch)
    judge = file_reader.resolve

    def judged_then_swapped(raw, readable, closed=None):
        found = judge(raw, readable, closed)
        os.rename(W / "real", W / "keep")
        os.symlink(store, W / "real")
        return found
    monkeypatch.setattr(file_reader, "resolve", judged_then_swapped)
    with pytest.raises(file_reader.NotReadable):
        file_reader.read_bytes(str(W / "real" / "tax.txt"), [W])


def test_attach_on_linux_refuses_what_the_name_would_have(tmp_path, monkeypatch):
    """Unmarked. A swap that lands the open in a hidden folder inside the root (the reviewer's ~/.ssh/config) is refused
    on the descriptor too."""
    from server.registry import file_tools
    from server.services import artifact_store, execution_context
    W = (tmp_path / "W").resolve()
    (W / "real").mkdir(parents=True)
    (W / "real" / "config").write_bytes(b"decoy")
    (W / ".ssh").mkdir()
    (W / ".ssh" / "config").write_bytes(b"SSH-CONFIG-CANARY")
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "store")
    _last_part_only(monkeypatch)

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    judge = file_reader.resolve

    def judged_then_swapped(raw, readable, closed=None):
        found = judge(raw, readable, closed)
        os.rename(W / "real", W / "keep")
        os.symlink(W / ".ssh", W / "real")
        return found
    monkeypatch.setattr(file_reader, "resolve", judged_then_swapped)
    with execution_context.bind_run(1202):
        result = asyncio.run(file_tools.AttachFileExecutor().execute({"path": str(W / "real" / "config")}))
    assert result["ok"] is False and not artifact_store.list_artifacts(1202)


def test_list_dir_on_linux_refuses_another_apps_data(tmp_path, monkeypatch):
    """Unmarked. A swap that lands the listed folder in another app's data inside the root is refused on the
    descriptor."""
    from server.registry import file_tools
    from server.services import command_sandbox
    W = (tmp_path / "W").resolve()
    (W / "real" / "inner").mkdir(parents=True)
    messages = W / "Library" / "Messages"
    (messages / "inner").mkdir(parents=True)
    (messages / "inner" / "chat.txt").write_bytes(CLOSED)
    monkeypatch.setattr(command_sandbox, "app_data_folders", lambda: [("Messages", messages)])
    _last_part_only(monkeypatch)

    async def read_ctx():
        return [W], W
    monkeypatch.setattr(file_tools, "_read_ctx", read_ctx)
    judge = file_tools.resolve_for_read

    def judged_then_swapped(raw, roots, **kw):
        found = judge(raw, roots, **kw)
        os.rename(W / "real", W / "keep")
        os.symlink(messages, W / "real")
        return found
    monkeypatch.setattr(file_tools, "resolve_for_read", judged_then_swapped)
    result = asyncio.run(file_tools.ListDirExecutor().execute({"path": str(W / "real" / "inner")}))
    assert "chat.txt" not in {e["name"] for e in result.get("entries", [])}


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
def test_a_folder_the_user_cant_open_is_unreadable_not_changed(tree, monkeypatch):
    from server.registry import file_tools
    W, _ = tree
    (W / "locked").mkdir()
    os.chmod(W / "locked", 0)

    async def read_ctx():
        return [W], W
    monkeypatch.setattr(file_tools, "_read_ctx", read_ctx)
    try:
        result = asyncio.run(file_tools.ListDirExecutor().execute({"path": str(W / "locked")}))
        assert result["ok"] is False and "can't read" in result["error"] and "again" not in result["error"]
        with pytest.raises(file_reader.NotReadable) as caught:
            file_reader.listing(str(W / "locked"), [W])
        assert caught.value.code == "unreadable"
    finally:
        os.chmod(W / "locked", 0o755)


def test_recent_files_never_show_a_closed_files_size_or_date(tree):
    from server.api import workspace as workspace_api
    W, C = tree
    os.symlink(C / "tax.txt", W / "closedlink")
    os.symlink(C, W / "closeddir")
    names = {f["name"] for f in workspace_api.recent_files(W)}
    assert "tax.txt" in names                                   # W/real/tax.txt, a plain file in the work folder
    assert "closedlink" not in names and "closed-only.txt" not in names


def test_a_dangling_link_is_listed_as_a_link(tree, monkeypatch):
    from server.registry import file_tools
    W, _ = tree
    os.symlink(W / "gone", W / "dangling")

    async def read_ctx():
        return [W], W
    monkeypatch.setattr(file_tools, "_read_ctx", read_ctx)
    window = {e["name"]: e for e in file_reader.listing(str(W), [W])["entries"]}
    assert window["dangling"]["bytes"] is None and window["dangling"]["is_dir"] is False
    model = {e["name"]: e for e in asyncio.run(file_tools.ListDirExecutor().execute({"path": str(W)}))["entries"]}
    assert model["dangling"] == {"name": "dangling", "type": "link", "size": None}


# ── round 3 (#1202 max review round 2) ──────────────────────────────────────

_RAW = {
    "bomhtml-as.doc": b"\xef\xbb\xbf<html><body><p>TEXTUTILOK</p></body></html>",
    "headhtml-as.doc": b"<head><title>t</title></head><body><p>TEXTUTILOK</p></body>",
    "mhtml-as.doc": (b"MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary=\"b\"\r\n\r\n--b\r\n"
                     b"Content-Type: text/html; charset=utf-8\r\n\r\n<html><body><p>TEXTUTILOK</p></body></html>\r\n"
                     b"--b--\r\n"),
    "txt-as.doc": b"TEXTUTILOK in plain text\n",
    "xhtml-as.doc": (b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
                     b'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>TEXTUTILOK</p></body></html>'),
}


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="textutil is macOS's")
@pytest.mark.parametrize("name", list(_RAW))
def test_files_html_converts_what_main_converts(tree, monkeypatch, name):
    """The bytes that don't say what they are go to textutil as a private copy under their own suffix, so it sniffs
    them as it does a file on main."""
    from server.api import files as files_api
    W, _ = tree
    (W / name).write_bytes(_RAW[name])

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    assert "TEXTUTILOK" in asyncio.run(files_api.as_html(path=str(W / name)))["html"]


def test_a_link_to_a_device_is_never_opened(tree, monkeypatch):
    """Unmarked. Opening a device runs its driver: a link to /dev/null shows nothing and is never opened."""
    from server.services import workspace_paths as wp
    W, _ = tree
    os.symlink("/dev/null", W / "devlink")
    opened = []
    real_open = os.open

    def watching(path, flags, mode=0o777, *, dir_fd=None):
        opened.append(str(path))
        return real_open(path, flags, mode, dir_fd=dir_fd)
    monkeypatch.setattr(wp.os, "open", watching)
    entries = {e["name"]: e for e in file_reader.listing(str(W), [W])["entries"]}
    assert entries["devlink"]["bytes"] is None and "devlink" not in opened


def test_recent_files_count_folders_toward_their_bound(tree, monkeypatch):
    from server.api import workspace as workspace_api
    W, _ = tree
    for i in range(60):
        (W / f"empty{i:02d}").mkdir()
    monkeypatch.setattr(workspace_api, "SCAN_LIMIT", 10)
    walked = []
    real_fwalk = os.fwalk

    def counting(*args, **kw):
        for item in real_fwalk(*args, **kw):
            walked.append(item[0])
            yield item
    monkeypatch.setattr(workspace_api.os if hasattr(workspace_api, "os") else os, "fwalk", counting)
    workspace_api.recent_files(W)
    assert len(walked) <= 2


@pytest.mark.parametrize("kind", ["secrets", "app_data"])
def test_attach_on_linux_refuses_secrets_and_app_data_on_the_descriptor(tmp_path, monkeypatch, kind):
    """Unmarked (M7c, M7d). A swap that lands the open in the user's secrets or another app's data inside the root."""
    from server.registry import file_tools
    from server.services import artifact_store, command_sandbox, execution_context
    W = (tmp_path / "W").resolve()
    (W / "real").mkdir(parents=True)
    (W / "real" / "config").write_bytes(b"decoy")
    closed = W / "Closed"
    closed.mkdir()
    (closed / "config").write_bytes(CLOSED)
    if kind == "secrets":
        monkeypatch.setattr(command_sandbox, "user_secrets", lambda: [closed])
    else:
        monkeypatch.setattr(command_sandbox, "app_data_folders", lambda: [("Messages", closed)])
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "store")
    _last_part_only(monkeypatch)

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    real_open = os.open

    def swapped_at_the_open(path, flags, mode=0o777, *, dir_fd=None):
        # after every check on the name, right before attach's own open of it
        if str(path).endswith("/real/config") and not (W / "real").is_symlink():
            os.rename(W / "real", W / "keep")
            os.symlink(closed, W / "real")
        return real_open(path, flags, mode, dir_fd=dir_fd)
    monkeypatch.setattr(os, "open", swapped_at_the_open)
    with execution_context.bind_run(1203):
        result = asyncio.run(file_tools.AttachFileExecutor().execute({"path": str(W / "real" / "config")}))
    assert result["ok"] is False and not artifact_store.list_artifacts(1203)


def test_the_window_shows_nothing_of_a_link_into_arslans_data(tree, monkeypatch):
    """M20: a link in the root to a file in Arslan's own data shows neither its size nor its date."""
    from server.services import command_sandbox
    W, _ = tree
    own = W / "ArslanData"
    own.mkdir()
    (own / "db.sqlite").write_bytes(b"x" * 99)
    os.symlink(own / "db.sqlite", W / "dblink")
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [own])
    entries = {e["name"]: e for e in file_reader.listing(str(W), [W])["entries"]}
    assert entries["dblink"]["bytes"] is None and entries["dblink"]["modified"] is None


def test_a_swap_between_the_look_and_the_open_of_a_link_shows_nothing(tree, monkeypatch):
    """M27: the target is judged on what was opened. A folder above it swapped for a link to the closed folder right
    before the open shows nothing of the closed file."""
    from server.services import workspace_paths as wp
    W, C = tree
    os.symlink(W / "real" / "tax.txt", W / "lnk")
    real_open = os.open

    def swap_first(path, flags, mode=0o777, *, dir_fd=None):
        if path == "lnk" and (W / "real").is_dir() and not (W / "real").is_symlink():
            _swap(W, C)
        return real_open(path, flags, mode, dir_fd=dir_fd)
    monkeypatch.setattr(wp.os, "open", swap_first)
    entries = {e["name"]: e for e in file_reader.listing(str(W), [W])["entries"]}
    assert entries["lnk"]["bytes"] is None


def test_recent_files_show_a_folders_own_files_beside_many_folders(tmp_path):
    """Round 3: the bound counts a folder's subfolders after its own files, so 5 files beside 2,500 folders show."""
    from server.api import workspace as workspace_api
    W = (tmp_path / "W").resolve()
    W.mkdir()
    for i in range(2500):
        (W / f"d{i:04d}").mkdir()
    for i in range(5):
        (W / f"top{i}.txt").write_text("x")
    assert {f"top{i}.txt" for i in range(5)} <= {f["name"] for f in workspace_api.recent_files(W)}


_STAND_IN = r"""
import json, os, stat, sys, time
mode, report, path = sys.argv[1], sys.argv[2], sys.argv[-1]
st, folder = os.stat(path), os.stat(os.path.dirname(path))
json.dump({"path": path, "mode": stat.S_IMODE(st.st_mode), "folder_mode": stat.S_IMODE(folder.st_mode),
           "bytes": open(path, "rb").read().hex(), "args": sys.argv[3:]}, open(report, "w"))
if mode == "fail":
    sys.exit(1)
if mode == "hang":
    time.sleep(30)
print("<p>CONVERTED</p>")
"""


@pytest.mark.parametrize("mode", ["ok", "fail", "hang"])
def test_the_private_copy_for_textutil(tree, monkeypatch, tmp_path, mode):
    """Unmarked (a textutil stand-in): bytes that don't say what they are go as a copy in a fresh folder under
    Arslan's data (`reader/`), 0600 in a 0700 folder, named `document` + the suffix, holding exactly the bytes read,
    and removed after a success, a non-zero exit and a timeout."""
    import json
    from server import config
    W, _ = tree
    data = b"TEXTUTILOK in plain text\n"
    (W / "notes.doc").write_bytes(data)
    script, report = tmp_path / "stand_in.py", tmp_path / "report.json"
    script.write_text(_STAND_IN)
    real_exec = asyncio.create_subprocess_exec

    async def stand_in(program, *args, **kw):
        assert program == "/usr/bin/textutil"
        return await real_exec(sys.executable, str(script), mode, str(report), *args, **kw)
    monkeypatch.setattr(file_reader.asyncio, "create_subprocess_exec", stand_in)
    if mode == "hang":
        real_within = file_reader.within
        monkeypatch.setattr(file_reader, "within", lambda awaitable, seconds: real_within(awaitable, 1))
    found, got = file_reader.read_bytes(str(W / "notes.doc"), [W])
    try:
        html = asyncio.run(file_reader.as_html(found, got))
        assert mode == "ok" and "CONVERTED" in html
    except file_reader.NotReadable as exc:
        assert mode != "ok" and exc.code == "unreadable"
    seen = json.loads(report.read_text())
    copy = Path(seen["path"])
    area = Path(config.data_dir()).resolve() / "reader"
    assert copy.parent.parent.resolve() == area and copy.name == "document.doc"
    assert seen["mode"] == 0o600 and seen["folder_mode"] == 0o700
    assert bytes.fromhex(seen["bytes"]) == got == data
    assert {"-noload", "-nostore"} <= set(seen["args"])
    assert not copy.exists() and not copy.parent.exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="textutil is macOS's")
@pytest.mark.parametrize("route", ["stdin", "copy"])
def test_a_webarchive_makes_no_requests_when_opened(tree, monkeypatch, route):
    """A webarchive's page names remote css, images and frames. On both routes (bytes starting with bplist go on
    stdin; a .webarchive whose bytes don't, an XML plist, goes as the private copy) textutil fetches none of them."""
    import http.server
    import plistlib
    import socketserver
    import threading
    import time
    from server.api import files as files_api
    W, _ = tree
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):
            pass
    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = (f'<html><head><link rel="stylesheet" href="http://127.0.0.1:{port}/css"></head><body><p>TEXTUTILOK</p>'
            f'<img src="http://127.0.0.1:{port}/img"><iframe src="http://127.0.0.1:{port}/frame"></iframe></body></html>')
    archive = {"WebMainResource": {"WebResourceData": page.encode(), "WebResourceMIMEType": "text/html",
                                   "WebResourceTextEncodingName": "UTF-8",
                                   "WebResourceURL": f"http://127.0.0.1:{port}/page", "WebResourceFrameName": ""}}
    data = plistlib.dumps(archive, fmt=plistlib.FMT_BINARY if route == "stdin" else plistlib.FMT_XML)
    assert data.startswith(b"bplist") == (route == "stdin")
    (W / "page.webarchive").write_bytes(data)

    async def roots():
        return [W]
    monkeypatch.setattr(file_reader, "roots", roots)
    try:
        html = asyncio.run(files_api.as_html(path=str(W / "page.webarchive")))["html"]
        time.sleep(1.5)
    finally:
        server.shutdown()
    assert "TEXTUTILOK" in html and hits == []


# ── every opener in the reader modules is held or named ─────────────────────────

#: Every call that opens a file or folder, or hands a path to another program, in the modules that read under the
#: readable roots for the model or the window: (module, function, call) → how it is held, or why it is not (#1195). A
#: new opener there fails this test until it goes through the descriptor helpers or is named here with its reason.
OPENERS = {
    ('server/api/files.py', '_open', 'asyncio.create_subprocess_exec'):
        'NOT HELD: /files/open and /files/reveal hand a path to `open`; the app reads it as the user, on the screen',
    ('server/api/files.py', 'reveal', '.exists'):
        'Show in Finder: Finder shows it, Arslan reads nothing',
    ('server/api/projects.py', 'files', '.is_dir'):
        "#1193's: the project folder itself (a swap below its top level is not listed: top level only)",
    ('server/api/projects.py', 'files', '.iterdir'):
        "NOT HELD here, #1193's: the project page's top-level names of the project folder, by path",
    ('server/api/workspace.py', '_open', 'asyncio.create_subprocess_exec'):
        'NOT HELD: /workspace/open and /reveal hand a path to `open`; the app reads it as the user, on the screen',
    ('server/api/workspace.py', 'inside', '.exists'):
        'the path checked before /workspace/open (see `_open`)',
    ('server/api/workspace.py', 'recent_files', 'os.fwalk'):
        'held: walked by folder descriptors, never following a link',
    ('server/api/workspace.py', 'recent_files', 'os.stat'):
        'held: each name read by dir_fd, no link followed; plain files only',
    ('server/orchestrator/env_snapshot.py', 'folder_counts', '.is_dir'):
        'NOT HELD: counts only (folders, files, by type), never a name or a byte',
    ('server/orchestrator/env_snapshot.py', 'folder_counts', 'os.scandir'):
        'NOT HELD: counts only (folders, files, by type), never a name or a byte',
    ('server/registry/file_tools.py', 'AttachFileExecutor.execute', 'os.open'):
        'held: O_NOFOLLOW(_ANY), then judged on the descriptor (judge_fd, hidden, protected, app data)',
    ('server/registry/file_tools.py', 'EditFileExecutor._edit', '.is_file'):
        'metadata of the path before the judged open, which decides; nothing of it is shown',
    ('server/registry/file_tools.py', 'ListDirExecutor.execute', '.is_dir'):
        'metadata of the path before the judged open, which decides; nothing of it is shown',
    ('server/registry/file_tools.py', 'ListDirExecutor.execute', 'os.scandir'):
        "held: names from the judged folder's descriptor",
    ('server/registry/file_tools.py', 'ReadFileExecutor._read', '.is_file'):
        'metadata of the path before the judged open, which decides; nothing of it is shown',
    ('server/registry/file_tools.py', 'SearchFilesExecutor.execute.look', '.exists'):
        "whether the judged `path` is there, for a readable 'not found' (metadata only)",
    ('server/registry/file_tools.py', 'SearchFilesExecutor.execute.look', '.is_dir'):
        "whether the judged `path` is a folder, to look at names in it (metadata only)",
    ('server/registry/file_tools.py', '_NameSearch.run', 'os.open'):
        "held: O_NOFOLLOW(_ANY), folders only, and only the one whose device and inode were listed: a top folder's by the "
        "stat after its gate, any other's by the scan of its parent, which leaves out the closed ones",
    ('server/registry/file_tools.py', '_NameSearch.run', 'os.stat'):
        "a judged top folder's identity, no link followed, which the opened one must have (metadata only)",
    ('server/registry/file_tools.py', '_NameSearch.run.look_in', '.is_dir'):
        "an entry's kind from scandir, no link followed (metadata only)",
    ('server/registry/file_tools.py', '_NameSearch.run.look_in', '.stat'):
        "an entry's time and identity from the judged folder's descriptor, no link followed (metadata only)",
    ('server/registry/file_tools.py', '_NameSearch.run.look_in', 'os.scandir'):
        "held: names from the descriptor that `run` opened and checked; each is shown only through _listed",
    ('server/registry/file_tools.py', '_found_by_name', '.lstat'):
        "NOT HELD: by path, no link followed: a file's kind and size, to count it or not in the hint about names (a number, "
        "never a name or a byte)",
    ('server/registry/file_tools.py', '_not_searched', '.stat'):
        "the judged named file's kind and size, to say why it is not searched (metadata only)",
    ('server/registry/file_tools.py', '_rg_candidates', 'subprocess.Popen'):
        "NOT HELD: ripgrep lists candidate file names only (nothing it read is shown); each goes through _search_file",
    ('server/registry/file_tools.py', '_search', '.is_dir'):
        "whether the judged `path` is one file or a folder to walk (metadata only)",
    ('server/registry/file_tools.py', '_search_file', '.is_file'):
        "a file's kind and size before read_checked, which judges the descriptor",
    ('server/registry/file_tools.py', '_search_file', '.stat'):
        "a file's kind and size before read_checked, which judges the descriptor",
    ('server/registry/file_tools.py', '_walk_candidates', '.is_dir'):
        "an entry's kind from scandir, no link followed (metadata only)",
    ('server/registry/file_tools.py', '_walk_candidates', 'os.scandir'):
        "names walked by path, but every file's text goes through read_checked (judged on its descriptor); a match shows only a judged file's own lines",
    ('server/registry/file_tools.py', '_check_as_read', 'os.open'):
        "held: from the pinned work folder's descriptor, no link followed; only its version is taken",
    ('server/registry/file_tools.py', '_image_payload', 'Image.open'):
        'the bytes read_file already read from the judged descriptor',
    ('server/registry/file_tools.py', '_listed', 'os.stat'):
        "held: each entry by dir_fd, no link followed; a link's target through link_target",
    ('server/registry/file_tools.py', '_overwrites_hidden', 'os.lstat'):
        "#1113: whether a masked file is there at all (a new one is written as any file); never read: the read is "
        "_read_inside's, through the pin",
    ('server/registry/file_tools.py', '_read_inside', 'os.open'):
        'held: walked from the pinned work folder (#1131)',
    ('server/registry/file_tools.py', '_write_inside', 'os.open'):
        'held: a write under the pinned work folder (#1131)',
    ('server/registry/file_tools.py', '_write_inside', 'os.stat'):
        'held: a write under the pinned work folder (#1131)',
    ('server/services/file_reader.py', '_below', 'os.stat'):
        'a root\'s identity, to find the folder above a path that is that root (metadata, no read)',
    ('server/services/file_reader.py', '_closed_below', 'os.stat'):
        'a root\'s identity, so a closed place below it is judged by identity (#1193; metadata, no read)',
    ('server/services/file_reader.py', '_document_format', 'zipfile.ZipFile'):
        'the bytes read_bytes read from the judged descriptor',
    ('server/services/file_reader.py', '_entry', 'os.stat'):
        "held: each entry by dir_fd, no link followed; a link's target through link_target",
    ('server/services/file_reader.py', '_xlsx', 'zipfile.ZipFile'):
        'the bytes read_bytes read from the judged descriptor',
    ('server/services/file_reader.py', '_textutil', 'asyncio.create_subprocess_exec'):
        'held: textutil converts the judged bytes, on its stdin or from a private copy of them in Arslan\'s data',
    ('server/services/file_reader.py', 'as_html', 'os.open'):
        'held: the private copy of the judged bytes (0600, O_EXCL, in a fresh folder in Arslan\'s own data)',
    ('server/services/file_reader.py', 'listing', '.is_dir'):
        'metadata of the path before the judged open, which decides; nothing of it is shown',
    ('server/services/file_reader.py', 'listing', 'os.scandir'):
        "held: names from the judged folder's descriptor",
    ('server/services/file_reader.py', 'pdf_page', 'pdfium.PdfDocument'):
        'the bytes read_bytes read from the judged descriptor',
    ('server/services/file_reader.py', 'read_bytes', '.is_file'):
        'metadata of the path before the judged open, which decides; nothing of it is shown',
    ('server/services/file_reader.py', 'resolve', '.exists'):
        'metadata of the path before the judged open, which decides; nothing of it is shown',
    ('server/services/file_reader.py', 'roots', '.is_dir'):
        "a root's existence; roots are judged by every read",
    ('server/services/file_reader.py', 'stat', '.exists'):
        "NOT HELD: the window's batch stat says whether a path exists and is a folder, by path (metadata only)",
    ('server/services/file_reader.py', 'stat', '.is_dir'):
        "NOT HELD: the window's batch stat says whether a path exists and is a folder, by path (metadata only)",
    ('server/services/folder_rules.py', '_read', 'os.listdir'):
        "held: the names of the folder's descriptor",
    ('server/services/folder_rules.py', '_read', 'os.open'):
        "held: the folder with no link on it (O_NOFOLLOW_ANY, else its descriptor's path), the file by dir_fd",
    ('server/services/folder_rules.py', '_read', 'os.stat'):
        'held: the rules file by dir_fd, no link followed',
    ('server/services/project_evidence.py', 'newest_change', '.stat'):
        "NOT HELD: a file's change time by path, for activity only (a time, never a name or a byte)",
    ('server/services/project_evidence.py', 'scan_folder', 'os.fwalk'):
        'held: walked by folder descriptors, never following a link',
    ('server/services/task_validation.py', '_changed_files', '.is_dir'):
        'NOT HELD: a by-path scan that returns only a count of changed files',
    ('server/services/task_validation.py', '_changed_files', '.is_file'):
        'NOT HELD: a by-path scan that returns only a count of changed files',
    ('server/services/task_validation.py', '_changed_files', '.stat'):
        'NOT HELD: a by-path scan that returns only a count of changed files',
    ('server/services/task_validation.py', '_changed_files', 'os.scandir'):
        'NOT HELD: a by-path scan that returns only a count of changed files',
    ('server/services/task_validation.py', '_file_saved_on_disk', '.is_dir'):
        "NOT HELD: whether a named file or folder is there, its size and file count, by path (metadata only, for the goal judge's verdict)",
    ('server/services/task_validation.py', '_file_saved_on_disk', '.is_file'):
        "NOT HELD: whether a named file or folder is there, its size and file count, by path (metadata only, for the goal judge's verdict)",
    ('server/services/task_validation.py', '_file_saved_on_disk', '.stat'):
        "NOT HELD: whether a named file or folder is there, its size and file count, by path (metadata only, for the goal judge's verdict)",
    ('server/services/task_validation.py', '_not_a_file', '.exists'):
        'NOT HELD: whether a named target is a folder, by path (one bit)',
    ('server/services/task_validation.py', '_not_a_file', '.is_file'):
        'NOT HELD: whether a named target is a folder, by path (one bit)',
    ('server/services/task_validation.py', '_read_named', '.read_bytes'):
        'held: file_reader.read_bytes',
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
                if base == "os" and f.attr in {"open", "listdir", "scandir", "walk", "fwalk", "stat", "lstat"}:
                    key = f"os.{f.attr}"
                elif base in {"asyncio", "subprocess"} and f.attr in {"create_subprocess_exec", "run", "Popen",
                                                                       "check_output", "call", "check_call"}:
                    key = f"{base}.{f.attr}"
                elif (base, f.attr) in {("Image", "open"), ("zipfile", "ZipFile"), ("pdfium", "PdfDocument")}:
                    key = f"{base}.{f.attr}"
                elif f.attr in {"read_bytes", "read_text", "open", "iterdir", "glob", "rglob", "stat", "lstat",
                                "is_dir", "is_file", "exists"} and \
                        base not in {"os", "zipfile", "io", "Image", "pdfium", "csv", "asyncio", "subprocess"}:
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
