"""#1131: Arslan's file tools never write Arslan's own data, in any mode, Full access included.

SECURITY.md's "Absolute" list says Arslan's own data stays closed under the least strict settings. Commands already
get that: `terminal_policy` forbids a write there, and both sandbox profiles close `command_sandbox.arslan_protected()`.
The file tools refused only the data folder (CAP6b). With the home folder as the working folder, `write_file` and
`edit_file` wrote the rest of `arslan_protected()` (`~/.arslan`, which holds the secret key, the signing backup,
Arslan Hands' folder): after the folder's card, or with no card at all under Full access. Now every path of
`arslan_protected()` is refused like the data folder, before any card, through a link, a `..` or another letter case.

Driven through the real gate (`tool_gates.workspace_write`) and the real executors in a scratch HOME with fake files.
"""
import sys
from pathlib import Path

import pytest

from server.db import session as db_session
from server.db.companion_models import ConversationContext
from server.orchestrator import tool_gates
from server.registry import file_tools
from server.services import hands_client, permission_store, permissions, settings_service, workspace_paths
from server.services.permissions import Context, Request

CONV = "conv-1131"
MODES = ("ask", "ask_risky", "full_access")
#: Arslan's own paths under a home that is the working folder: (the path written, the folder it is in).
OWN = (".arslan/secret_key", ".arslan/new-file.txt", "arslan-signing-backup/notes.txt",
       "Library/Application Support/Arslan Hands/state.json", "Library/Application Support/Arslan/settings.json")


class Asker:
    def __init__(self):
        self.frames: list[dict] = []

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": True, "scope": "conversation", "note": "", "by": "mac"}


@pytest.fixture
def home(execution_db, monkeypatch, tmp_path):
    """A scratch HOME that is also the working folder the user chose, holding fake copies of Arslan's own files."""
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    home = (tmp_path / "home").resolve()
    for rel in OWN:
        if rel.endswith(("secret_key", "notes.txt", "state.json", "settings.json")):
            (home / rel).parent.mkdir(parents=True, exist_ok=True)
            (home / rel).write_text("original")
    (home / "work").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    # The packaged layout: the data folder is ~/Library/Application Support/Arslan, Hands' beside it.
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "Library/Application Support/Arslan"))
    monkeypatch.setattr(hands_client, "folder", lambda: home / "Library/Application Support/Arslan Hands")
    from server.services import command_sandbox
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def folder(db):
        return home

    async def chosen(db):
        return False                        # the user chose this folder: not Arslan's own ~/Arslan
    for name in ("workspace_dir", "workspace_dir_for_run"):
        monkeypatch.setattr(settings_service, name, folder)
    monkeypatch.setattr(settings_service, "workspace_is_default", chosen)
    from server.orchestrator import command_gate
    monkeypatch.setattr(command_gate, "_folder_for_run", folder)
    return home


async def _mode(mode):
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(ConversationContext, CONV) or ConversationContext(id=CONV)
        row.permission_mode = mode
        db.add(row)
        await db.commit()


def _args(tool, path):
    return ({"path": path, "content": "changed"} if tool == "write_file"
            else {"path": path, "old_string": "original", "new_string": "changed"})


async def _gate(tool, path, home):
    """The gate's answer for this call and the cards it showed (the folder's card answers yes for the conversation)."""
    from server.orchestrator.turn_state import ToolTurn

    async def confirm(action, target):
        return (await permissions.decide(Request(kind="workspace_write", target=str(home), title="write?",
                                                 detail=target), Context(CONV, task_id="t"))).allowed
    asker = Asker()
    with permissions.asking_with(asker):
        result = await tool_gates.workspace_write(tool, _args(tool, path), ToolTurn(
            resolve_tools=None, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_workspace_write=confirm, conversation_id=CONV))
    return result, asker.frames


async def _execute(tool, path):
    executor = file_tools.WriteFileExecutor() if tool == "write_file" else file_tools.EditFileExecutor()
    return await executor.execute(_args(tool, path))


def _unchanged(home):
    for rel in OWN:
        p = home / rel
        assert not p.exists() or p.read_text() == "original", rel


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("rel", OWN)
async def test_arslans_own_data_is_refused_before_any_card_in_every_mode(home, mode, rel):
    await _mode(mode)
    for tool in ("write_file", "edit_file"):
        if tool == "edit_file" and not (home / rel).exists():
            continue
        result, frames = await _gate(tool, str(home / rel), home)
        assert result is not None and result["ok"] is False and not frames, (tool, rel, result, frames)
        assert "Arslan's own data" in result["error"]
        executed = await _execute(tool, str(home / rel))        # the executor refuses on its own too
        assert executed["ok"] is False and "Arslan's own data" in executed["error"], (tool, rel, executed)
    _unchanged(home)


@pytest.mark.parametrize("route", [
    "{home}/work/../.arslan/secret_key",                        # a `..` out of a folder and back in
    "work/../.arslan/secret_key",                               # the same, relative to the working folder
    "{home}/Arslan-Signing-Backup/notes.txt",
    "{home}/via-link/secret_key",                               # a link in the working folder to ~/.arslan
    "{home}/via-link/sub/new.txt",                              # a folder made under it
    "{home}/.arslan/deeper/still/new.txt",                      # folders made inside it
])
@pytest.mark.parametrize("mode", MODES)
async def test_no_route_reaches_it(home, mode, route):
    (home / "via-link").symlink_to(home / ".arslan", target_is_directory=True)
    await _mode(mode)
    path = route.format(home=home)
    result, frames = await _gate("write_file", path, home)
    assert result is not None and result["ok"] is False and not frames, (route, result, frames)
    executed = await _execute("write_file", path)
    assert executed["ok"] is False and "Arslan's own data" in executed["error"], (route, executed)
    _unchanged(home)
    assert not (home / ".arslan/deeper").exists() and not (home / ".arslan/sub").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="macOS volumes fold letter case")
@pytest.mark.parametrize("mode", MODES)
async def test_no_route_reaches_it_in_another_letter_case(home, mode):
    """`~/.ARSLAN/secret_key` is ~/.arslan's key on a volume that folds case (macOS's default): the macOS job runs it."""
    await test_no_route_reaches_it(home, mode, "{home}/.ARSLAN/secret_key")


@pytest.mark.parametrize("mode", MODES)
async def test_an_ordinary_file_in_the_same_folder_is_written_as_before(home, mode):
    await _mode(mode)
    result, frames = await _gate("write_file", str(home / "work/notes.txt"), home)
    assert result is None
    assert bool(frames) is (mode != "full_access")              # the folder's card, as before (none in Full access)
    assert (await _execute("write_file", str(home / "work/notes.txt")))["ok"] is True
    assert (home / "work/notes.txt").read_text() == "changed"


async def test_a_name_that_only_starts_like_it_is_not_refused(home):
    """`~/.arslan-notes` and `~/.arslanx` are the user's own files, not inside ~/.arslan."""
    await _mode("full_access")
    for rel in (".arslan-notes/a.txt", ".arslanx"):
        assert (await _gate("write_file", str(home / rel), home))[0] is None, rel
        assert (await _execute("write_file", str(home / rel)))["ok"] is True, rel


def test_the_refusal_is_one_the_resolver_raises_for_every_writer(home):
    """Every caller of the write resolver refuses it (a PathEscape), and `held_for_later` passes it to the gate."""
    with pytest.raises(workspace_paths.ArslanData):
        workspace_paths.resolve_in_workspace(str(home / ".arslan/secret_key"), home, for_write=True)
    with pytest.raises(workspace_paths.ArslanData):
        workspace_paths.held_for_later(str(home / ".arslan/secret_key"), home)
    assert issubclass(workspace_paths.ArslanData, workspace_paths.PathEscape)


@pytest.mark.parametrize("data", ["Library/Application Support/Arslan", ".arslan/data"])
def test_the_evals_marked_folder_inside_the_data_folder_stays_writable(home, monkeypatch, data):
    """CAP6b's one exemption (`<data>/workspace`, an eval's working folder) holds: the data folder and what holds it
    (~/.arslan, for a data folder set inside it) are lifted there, the rest of Arslan's own data isn't."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / data))
    work = home / data / "workspace"
    work.mkdir(parents=True)
    assert workspace_paths.resolve_in_workspace(str(work / "notes.txt"), work, for_write=True) == work / "notes.txt"
    with pytest.raises(workspace_paths.ArslanData):
        workspace_paths.resolve_in_workspace(str(home / ".arslan/secret_key"), work, for_write=True)


def test_a_write_request_into_it_is_never_automatic_and_never_raises(home):
    from server.services import hard_rules
    request = Request(kind="workspace_write", target=str(home), title="write?", detail=str(home / ".arslan/secret_key"))
    assert hard_rules.never_auto(request) is True


# ── reads (the audit's run: read_file, list_dir and search_files reached it with the home folder as a read root) ──

async def _read(tool, args):
    executor = {"read_file": file_tools.ReadFileExecutor, "list_dir": file_tools.ListDirExecutor,
                "search_files": file_tools.SearchFilesExecutor}[tool]()
    return await executor.execute(args)


@pytest.mark.parametrize("rel", [".arslan/secret_key", ".arslan/absent.txt", "arslan-signing-backup/notes.txt",
                                 "Library/Application Support/Arslan/settings.json",
                                 "Library/Application Support/Arslan Hands/state.json"])
async def test_read_file_refuses_it_and_says_the_same_whether_or_not_it_exists(home, rel):
    result = await _read("read_file", {"path": str(home / rel)})
    assert result["ok"] is False and "Arslan's own data" in result["error"], (rel, result)
    assert "original" not in str(result) and "not found" not in result["error"]


@pytest.mark.parametrize("route", ["{home}/via-link/secret_key", "{home}/.ARSLAN/secret_key",
                                   "{home}/work/../.arslan/secret_key", "{home}/work/../.arslan"])
async def test_no_read_route_reaches_it(home, route):
    (home / "via-link").symlink_to(home / ".arslan", target_is_directory=True)
    path = route.format(home=home)
    for tool in ("read_file", "list_dir"):
        result = await _read(tool, {"path": path})
        assert result["ok"] is False and "original" not in str(result), (tool, route, result)


async def test_list_dir_refuses_it_and_leaves_it_out_of_a_listing(home):
    assert (await _read("list_dir", {"path": str(home / ".arslan")}))["ok"] is False
    listed = await _read("list_dir", {"path": str(home)})
    names = {e["name"] for e in listed["entries"]}
    assert ".arslan" not in names and "arslan-signing-backup" not in names and "work" in names
    support = await _read("list_dir", {"path": str(home / "Library/Application Support")})
    assert support["ok"] is True and not {e["name"] for e in support["entries"]} & {"Arslan", "Arslan Hands"}


async def test_search_files_finds_nothing_in_it(home):
    (home / "work/notes.txt").write_text("needle in the user's notes")
    for rel in (".arslan/secret_key", "Library/Application Support/Arslan/settings.json",
                "Library/Application Support/Arslan Hands/state.json", "arslan-signing-backup/notes.txt"):
        (home / rel).write_text("original needle")
    found = await _read("search_files", {"query": "needle"})
    assert [m["path"] for m in found["matches"]] == ["~/work/notes.txt"], found


async def test_a_saved_tool_output_stays_readable(home):
    """read_file pages a long result from Arslan's data folder (`tool_outputs`): that one folder stays readable."""
    from server.services import tool_outputs
    saved = tool_outputs.outputs_dir(create=True) / "abc.txt"
    saved.write_text("the whole output")
    result = await _read("read_file", {"path": str(saved)})
    assert result["ok"] is True and "the whole output" in str(result), result


# ── max review round 1 ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("old", ["original", "absent text"])
async def test_edit_file_through_a_credential_named_link_never_reads_it(home, mode, old):
    """`ln -s .arslan d && ln -s d/secret_key k.pem`, then edit_file k.pem: refused as Arslan's own data before any
    card, and before any read, so the answer is the same whatever old_string is (no substring oracle)."""
    (home / "d").symlink_to(home / ".arslan", target_is_directory=True)
    (home / "k.pem").symlink_to(home / "d/secret_key")
    await _mode(mode)
    args = {"path": str(home / "k.pem"), "old_string": old, "new_string": "changed"}
    from server.orchestrator.turn_state import ToolTurn
    asker = Asker()

    async def confirm(action, target):
        return (await permissions.decide(Request(kind="workspace_write", target=str(home), title="w", detail=target),
                                         Context(CONV, task_id="t"))).allowed
    with permissions.asking_with(asker):
        gate = await tool_gates.workspace_write("edit_file", args, ToolTurn(
            resolve_tools=None, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_workspace_write=confirm, conversation_id=CONV))
    assert gate is not None and gate.get("code") == "arslan_data" and not asker.frames, (gate, asker.frames)
    executed = await file_tools.EditFileExecutor().execute(args)
    assert executed["ok"] is False and "Arslan's own data" in executed["error"]
    assert "appear" not in executed["error"] and "artifact" not in executed
    _unchanged(home)


@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_a_link_outside_the_working_folder_into_it_is_refused_before_any_card(home, tool, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "k.txt").symlink_to(home / ".arslan/secret_key")
    await _mode("ask")
    result, frames = await _gate(tool, str(outside / "k.txt"), home)
    assert result is not None and result.get("code") == "arslan_data" and not frames, (result, frames)
    executed = await _execute(tool, str(outside / "k.txt"))
    assert executed["ok"] is False and "appear" not in executed["error"]
    _unchanged(home)


def _swap_after_check(monkeypatch, module, checked: Path, home: Path):
    """After the real check passes on `checked`, its folder becomes a link to ~/.arslan holding a file of the same
    name (the race a forced swap won)."""
    real = module.resolve_for_read

    def swapped(raw, roots, **kw):
        path = real(raw, roots, **kw)
        if path == checked and not (home / "work.kept").exists():
            (home / ".arslan" / checked.name).write_text("needle original secret")
            (home / "work").rename(home / "work.kept")
            (home / "work").symlink_to(home / ".arslan", target_is_directory=True)
        return path
    monkeypatch.setattr(module, "resolve_for_read", swapped)


async def test_read_file_never_reads_through_a_swap_after_its_check(home, monkeypatch):
    (home / "work/notes.txt").write_text("the user's notes")
    _swap_after_check(monkeypatch, file_tools, home / "work/notes.txt", home)
    result = await _read("read_file", {"path": str(home / "work/notes.txt")})
    assert result["ok"] is False and "secret" not in str(result), result


async def test_search_files_never_reads_through_a_swap_after_its_check(home, monkeypatch):
    (home / "work/notes.txt").write_text("needle in the user's notes")
    _swap_after_check(monkeypatch, file_tools, home / "work/notes.txt", home)
    found = await _read("search_files", {"query": "needle"})
    assert "secret" not in str(found), found


async def test_edit_file_never_reads_through_a_swap_after_its_check(home, monkeypatch):
    """The folder becomes a link to ~/.arslan between edit_file's check and its read: the read goes through the pinned
    working folder one name at a time, so the link is refused, never followed (no count of the secret's text)."""
    (home / "work/notes.txt").write_text("the user's notes")
    real = file_tools._pinned

    async def swapped(args, **kw):
        result = await real(args, **kw)
        (home / ".arslan/notes.txt").write_text("needle secret")
        (home / "work").rename(home / "work.kept")
        (home / "work").symlink_to(home / ".arslan", target_is_directory=True)
        return result
    monkeypatch.setattr(file_tools, "_pinned", swapped)
    result = await file_tools.EditFileExecutor().execute(
        {"path": str(home / "work/notes.txt"), "old_string": "absent text", "new_string": "x"})
    assert result["ok"] is False and "appear" not in result["error"], result
    assert (home / ".arslan/notes.txt").read_text() == "needle secret"


async def test_list_dir_leaves_out_links_to_anything_inside_it(home):
    (home / "k").symlink_to(home / ".arslan/secret_key")
    (home / "d").symlink_to(home / ".arslan", target_is_directory=True)
    names = {e["name"] for e in (await _read("list_dir", {"path": str(home)}))["entries"]}
    assert not names & {"k", "d", ".arslan"} and "work" in names


def test_a_path_that_cant_be_checked_counts_as_arslans_data(home, monkeypatch):
    def unreadable(path, folder):
        raise workspace_paths.PathEscape("can't check")
    monkeypatch.setattr(workspace_paths, "_within", unreadable)
    assert workspace_paths.is_arslan_data(home / "work", [home / ".arslan"]) is True


async def test_list_dir_lists_a_folder_holding_a_link_loop(home):
    """Max review round 2: resolving each entry raised on a link loop (RuntimeError on Python 3.11), and the whole
    listing failed; main listed it. The entry that can't be resolved is left out, the rest is listed."""
    (home / "work/loop-a").symlink_to(home / "work/loop-b")
    (home / "work/loop-b").symlink_to(home / "work/loop-a")
    (home / "work/notes.txt").write_text("the user's notes")
    listed = await _read("list_dir", {"path": str(home / "work")})
    assert listed["ok"] is True, listed
    assert "notes.txt" in {e["name"] for e in listed["entries"]}
