"""write_file and edit_file keep what they write as the turn's file (`file_tools._snapshot_write`), in a store with no
end date. Never for a name that undo's store doesn't copy either. Every file here is made up."""
import os
from pathlib import Path

import pytest

from server.registry import file_tools
from server.services import artifact_store, execution_context, workspace_paths
from tests.server.test_file_tools import ws  # noqa: F811, F401 — the workspace fixture

OLD, NEW = "mode=one\ntoken=made-up\n", "mode=two\ntoken=made-up\n"
NAMES = ["credentials", "Credentials", ".npmrc", ".netrc", ".envrc", ".env~", "server.key.bak", "server.key~",
         "AuthKey_ABC123.p8"]


@pytest.fixture(autouse=True)
def _data(ws, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path / "data")


async def _do(tool: str, path: str, file: Path) -> dict:
    """The tool as after the user's click on its card: `.npmrc` is a file that runs later."""
    file_tools.approve_run_later(file.resolve())
    with execution_context.bind_run(7):
        if tool == "edit_file":
            done = await file_tools.EditFileExecutor().execute({"path": path, "old_string": "mode=one",
                                                                "new_string": "mode=two"})
        else:
            done = await file_tools.WriteFileExecutor().execute({"path": path, "content": NEW})
    assert done["ok"] is True, done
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
    done = await _do(tool.partition(",")[0], f"own/{name}", path)
    assert path.read_text() == NEW and "artifact" not in done and _kept() == []


@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_the_name_asked_for_counts_when_it_is_a_link(ws, tool):  # noqa: F811
    (ws / "dotfiles").mkdir()
    (ws / "dotfiles" / "npm").write_text(OLD)
    os.symlink("dotfiles/npm", ws / ".npmrc")
    assert "artifact" not in await _do(tool, ".npmrc", ws / ".npmrc") and _kept() == []


@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_the_name_the_disk_has_counts(ws, monkeypatch, tool):  # noqa: F811
    (ws / "a.txt").write_text(OLD)
    monkeypatch.setattr(workspace_paths, "name_on_disk", lambda path: "credentials")
    assert "artifact" not in await _do(tool, "a.txt", ws / "a.txt") and _kept() == []


@pytest.mark.parametrize("name", ["report.md", "credentials.md", "sort.key.ts", "cart.p8"])
@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
async def test_an_ordinary_file_is_kept_as_before(ws, tool, name):  # noqa: F811
    (ws / name).write_text(OLD)
    done = await _do(tool, name, ws / name)
    assert (artifact_store.root() / done["artifact"]["filename"]).read_text() == NEW
