"""write_file and edit_file keep what they write as the turn's file (`file_tools._snapshot_write`), in a store with no
end date, and parts of it in the record of the run's changes (`tool_review.capture`). Neither for a name that undo's
store doesn't copy, nor for the user's credential files. Every file here is made up."""
import os
import threading
from pathlib import Path

import pytest

from server.registry import file_tools
from server.services import artifact_store, execution_context, tool_review, workspace_paths
from tests.server.test_file_tools import ws  # noqa: F811, F401 — the workspace fixture

OLD, NEW = "mode=one\ntoken=made-up\n", "mode=two\ntoken=made-up\n"
NAMES = ["credentials", "Credentials", ".npmrc", ".netrc", ".envrc", ".env~", "server.key.bak", "server.key~",
         "AuthKey_ABC123.p8", "cart.p8"]


@pytest.fixture(autouse=True)
def _data(ws, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path / "data")


async def _do(tool: str, path: str, file: Path, *, ok: bool = True) -> dict:
    """The tool as after the user's click on its card: `.npmrc` is a file that runs later. `ok` is whether it works."""
    file_tools.approve_run_later(file.resolve())
    with execution_context.bind_run(7):
        if tool == "edit_file":
            done = await file_tools.EditFileExecutor().execute({"path": path, "old_string": "mode=one",
                                                                "new_string": "mode=two"})
        else:
            done = await file_tools.WriteFileExecutor().execute({"path": path, "content": NEW})
    assert done["ok"] is ok, done
    return done


def _kept() -> list[str]:
    return [p.name for p in artifact_store.root().rglob("*") if p.is_file()] if artifact_store.root().exists() else []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("tool", ["write_file", "edit_file", "write_file, new"])
async def test_what_a_turn_writes_under_such_a_name_is_not_kept_as_its_file(ws, tool, name):  # noqa: F811
    path = ws.resolve() / "own" / name
    path.parent.mkdir()
    if not tool.endswith("new"):
        path.write_text(OLD)
    # a key file is refused, and so is writing whole over a registry file with a sign-in in it (#1330)
    ok = not (name.endswith(".p8") or tool == "write_file" and name == ".npmrc")
    done = await _do(tool.partition(",")[0], f"own/{name}", path, ok=ok)
    assert (path.read_text() if path.exists() else None) == (NEW if ok else None if tool.endswith("new") else OLD)
    assert "artifact" not in done and _kept() == []


@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_the_name_asked_for_counts_when_it_is_a_link(ws, tool):  # noqa: F811
    (ws / "dotfiles").mkdir()
    (ws / "dotfiles" / "npm").write_text(OLD)
    os.symlink("dotfiles/npm", ws / ".npmrc")
    assert "artifact" not in await _do(tool, ".npmrc", ws / ".npmrc", ok=tool == "edit_file") and _kept() == []
    assert (ws / "dotfiles" / "npm").read_text() == (NEW if tool == "edit_file" else OLD)


@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_the_name_the_disk_has_counts(ws, monkeypatch, tool):  # noqa: F811
    (ws / "a.txt").write_text(OLD)
    monkeypatch.setattr(workspace_paths, "name_on_disk", lambda path: "credentials")
    assert "artifact" not in await _do(tool, "a.txt", ws / "a.txt") and _kept() == []


@pytest.mark.parametrize("name", ["report.md", "credentials.md", "sort.key.ts"])
@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_an_ordinary_file_is_kept_as_before(ws, tool, name):  # noqa: F811
    (ws / name).write_text(OLD)
    done = await _do(tool, name, ws / name)
    assert (artifact_store.root() / done["artifact"]["filename"]).read_text() == NEW


# ── The record of the run's changes goes by what the tool says ────────────────────────────────────

async def _try(tool: str, asked: str, file: Path, old: str = "mode=one") -> dict:
    """The tool's result and the record made of it, whether the call worked or not."""
    args = {"path": asked, **({"content": NEW} if tool == "write_file" else
                              {"old_string": old, "new_string": "mode=two"})}
    file_tools.approve_run_later(file.resolve())
    run = file_tools.WriteFileExecutor if tool == "write_file" else file_tools.EditFileExecutor
    with execution_context.bind_run(7):
        done = await run().execute(args)
    return {**done, "record": tool_review.capture(tool, args, done)}


@pytest.fixture
def home(ws, tmp_path, monkeypatch):  # noqa: F811
    (home := (tmp_path / "home").resolve()).mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    async def root():
        return home
    monkeypatch.setattr(file_tools, "_workspace_root", root)
    return home


@pytest.mark.parametrize("name", [".kube/config", ".docker/config.json", ".aws/config", ".config/gh/hosts.yml",
                                  ".git-credentials", ".pypirc", ".cargo/credentials.toml", ".ssh/config"])
@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
@pytest.mark.parametrize("by", ["its place", "a link"])
async def test_a_credential_file_known_by_its_place(home, tool, name, by):
    (home / name).parent.mkdir(parents=True, exist_ok=True)
    (home / name).write_text("mode=one\n")
    if by == "a link":
        os.symlink(home / name, home / "plain.txt")
    done = await _try(tool, name if by == "its place" else "plain.txt", home / name)
    assert done["no_copy"] is True and done["record"]["left_out"] == "name" and _kept() == []
    assert "mode=" not in str(done["record"])


async def test_an_ordinary_file_beside_them_keeps_its_text(home):
    (home / ".config").mkdir()
    done = await _try("write_file", ".config/notes.txt", home / ".config" / "notes.txt")
    assert "no_copy" not in done and done["record"]["head"] == NEW and _kept() != []


LINKS = {
    # name: (the links, what they lead to, the path asked for, whether its text is kept)
    "the name in the middle": ({"plain.txt": ".npmrc", ".npmrc": "conf/npm"}, "conf/npm", "plain.txt", False),
    "the name at the end": ({"plain.txt": "real/credentials"}, "real/credentials", "plain.txt", False),
    "a key that is always refused": ({"plain.txt": "real/id_rsa"}, "real/id_rsa", "plain.txt", False),
    "a folder link with such a name": ({"credentials": "real"}, "real/notes.txt", "credentials/notes.txt", True),
    "a folder with such a name": ({}, "credentials/notes.txt", "credentials/notes.txt", True),
    "a space at the end": ({}, ".npmrc", ".npmrc ", False),
}


@pytest.mark.parametrize("name", LINKS)
@pytest.mark.parametrize("tool, old", [("write_file", ""), ("edit_file", "mode=one"), ("edit_file", "not in there")])
async def test_links_on_the_way_and_calls_that_failed(ws, tool, old, name):  # noqa: F811
    links, file, asked, kept = LINKS[name]
    (ws / file).parent.mkdir(exist_ok=True)
    (ws / file).write_text(OLD)
    for link, to in links.items():
        os.symlink(to, ws / link)
    done = await _try(tool, asked, ws / file, old)
    whole = tool == "write_file" and file == ".npmrc"          # over a registry file with a sign-in in it: refused (#1330)
    assert done["ok"] == (old != "not in there" and "id_rsa" not in file and not whole)
    assert ("left_out" in done["record"], done.get("no_copy")) == ((False, None) if kept else (True, True))
    assert bool(_kept()) == (kept and done["ok"])


async def test_links_that_cant_be_followed_keep_nothing(ws, monkeypatch):  # noqa: F811
    (ws / "a.txt").write_text(OLD)

    def broken(*_):
        raise workspace_paths.RunLaterUnknown("made up")
    monkeypatch.setattr(workspace_paths, "_link_hops", broken)
    assert file_tools._never_kept(ws / "a.txt", "a.txt", ws) == {"no_copy": True}


@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_it_is_told_off_the_loop_and_a_call_that_ends_there_lets_the_folder_go(ws, monkeypatch, tool):  # noqa: F811
    (ws / "a.txt").write_text(OLD)
    seen, let_go, release = [], [], file_tools.root_pin.release

    def ends(*_):
        seen.append(threading.current_thread() is threading.main_thread())
        raise RuntimeError("made up")
    monkeypatch.setattr(file_tools, "_never_kept", ends)
    monkeypatch.setattr(file_tools.root_pin, "release", lambda pins: let_go.extend(pins) or release(pins))
    with pytest.raises(RuntimeError):
        await _try(tool, "a.txt", ws / "a.txt")
    assert seen == [False] and len(let_go) == 1


@pytest.mark.parametrize("asked, left", [(".npmrc", True), (".npmrc ", True), ("sub/Credentials", True),
                                         ("credentials/notes.txt", False)])
def test_a_call_the_tool_never_got_is_told_by_its_name(asked, left):
    record = tool_review.capture("write_file", {"path": asked, "content": NEW}, {"ok": False, "error": "declined"})
    assert ("left_out" in record) == left and ("made-up" in str(record)) != left


def test_the_model_and_the_salvaged_answer_are_not_told():
    from server.orchestrator import answer_salvage, tool_loop
    frames, trace, convo = [], [], []
    args, done = {"path": "plain.txt", "content": NEW}, {"ok": True, "path": "plain.txt", "bytes": 1, "no_copy": True}
    tool_loop._record_tool_result("write_file", args, done, frames.append, trace, None, convo)
    assert frames[0]["review"]["left_out"] == "name" and "no_copy" not in trace[0]["sent"]
    assert "no_copy" not in answer_salvage._evidence_digest(trace)
    said = answer_salvage._clean_findings(trace)
    assert "plain.txt" in said and "no_copy" not in said
