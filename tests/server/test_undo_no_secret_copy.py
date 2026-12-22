"""A file named like a secret is never copied into a checkpoint, wherever it is: in a saved folder (`_copy_tree`) and, just
before write_file or edit_file changes it, in a folder the checkpoint leaves out (`_save_written`, which didn't check the
name). It is recorded by name, so an undo leaves it as it is and says so. Every file here is made up."""
import os
from pathlib import Path

import pytest

from server.registry import file_tools
from server.services import checkpoints, execution_context
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture

OLD, NEW = "MODE=old-made-up\n", "MODE=new-made-up\n"


@pytest.fixture(autouse=True)
def _checkpoints(ws, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    checkpoints._reset_for_tests()
    yield
    checkpoints._reset_for_tests()


def _stored(run_id: int, text: str = "old-made-up") -> list[str]:
    """Every file of the run's checkpoint, the manifest too, that holds `text`."""
    top = checkpoints.root_dir() / str(run_id)
    return sorted(str(p.relative_to(top)) for p in top.rglob("*") if p.is_file() and text.encode() in p.read_bytes())


def _trash(tmp_path) -> list[str]:
    trash = tmp_path / "home" / ".Trash"
    return sorted(p.name for p in trash.iterdir()) if trash.exists() else []


async def _write(run_id: int, path: Path, text: str = NEW) -> None:
    """What write_file and edit_file do: the save, then the write."""
    await checkpoints.ensure(run_id, [next(p for p in path.parents if p.name == "ws")], written=path)
    path.write_text(text)


async def _edit(path: str, old: str, new: str) -> None:
    done = await file_tools.EditFileExecutor().execute({"path": path, "old_string": old, "new_string": new})
    assert done["ok"] is True, done


@pytest.mark.parametrize("name", [".env", ".ENV", ".env.local", ".Env.Production", "server.key", "SERVER.PEM", "id_rsa",
                                  "ID_ED25519.bak"])
@pytest.mark.parametrize("folder", ["node_modules/pkg", "sub"], ids=["left-out folder", "saved folder"])
async def test_a_secret_named_file_is_not_copied_and_undo_leaves_it_and_says_so(ws, tmp_path, folder, name):  # noqa: F811
    path = ws.resolve() / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(OLD)
    await _write(1, path)
    assert _stored(1) == []
    await checkpoints.finish(1)
    assert _stored(1) == [] and _stored(1, "new-made-up") == []
    [out] = (await checkpoints.restore_files(1, every=True))["runs"]
    assert path.read_text() == NEW and _trash(tmp_path) == []
    assert out["not_saved"] == [f"{folder}/{name}"] and out["restored"] == out["trashed"] == out["failed"] == []


async def test_the_file_tools_themselves_leave_no_copy(ws, tmp_path):  # noqa: F811
    folder = ws.resolve() / "dist"
    folder.mkdir()
    (folder / ".env").write_text("DEBUG=true\nKEY=old-made-up\n")
    (folder / "app.js").write_text("old app")
    with execution_context.bind_run(2):
        await _edit("dist/.env", "DEBUG=true", "DEBUG=false")
        await _edit("dist/app.js", "old app", "new app")
    await checkpoints.finish(2)
    assert _stored(2) == [] and _stored(2, "old app") == ["copy-0/dist/app.js"]
    [out] = (await checkpoints.restore_files(2))["runs"]
    assert (folder / ".env").read_text() == "DEBUG=false\nKEY=old-made-up\n" and (folder / "app.js").read_text() == "old app"
    assert out["not_saved"] == ["dist/.env"] and out["restored"] == ["dist/app.js"]


async def test_a_second_write_in_the_run_keeps_the_first_record(ws):  # noqa: F811
    path = ws.resolve() / "build" / ".env"
    path.parent.mkdir()
    path.write_text(OLD)
    for text in (NEW, "MODE=third\n"):
        await _write(3, path, text)
    [root] = checkpoints.manifest(3)["roots"]
    assert root["written"] == ["build/.env"] and "build/.env" in root["secret"]
    assert root["unsaved"]["build/.env"][0] == len(OLD) and _stored(3) == []


@pytest.mark.parametrize("folder", ["node_modules", "sub"], ids=["left-out folder", "saved folder"])
async def test_a_new_secret_named_file_goes_to_the_trash_as_before(ws, tmp_path, folder):  # noqa: F811
    path = ws.resolve() / folder / ".env"
    path.parent.mkdir(exist_ok=True)
    await _write(4, path)
    await checkpoints.finish(4)
    [out] = (await checkpoints.restore_files(4))["runs"]
    assert not path.exists() and out["trashed"] == [f"{folder}/.env"] and out["not_saved"] == []
    assert len(_trash(tmp_path)) == 1 and _stored(4, "new-made-up") == []


@pytest.mark.parametrize("folder", ["node_modules", "sub"], ids=["left-out folder", "saved folder"])
async def test_a_link_is_judged_by_the_file_it_leads_to(ws, folder):  # noqa: F811
    """The tools write the file a link leads to, so that file's own name decides, in both kinds of folder."""
    here = ws.resolve() / folder
    here.mkdir(exist_ok=True)
    (here / ".env").write_text("DEBUG=true\nKEY=old-made-up\n")
    os.symlink(".env", here / "notes.txt")                     # a harmless name for a secret-named file
    (here / "settings.txt").write_text("DEBUG=true\nMODE=plain-made-up\n")
    os.symlink("settings.txt", here / ".env.local")            # a secret name for a harmless-named one
    with execution_context.bind_run(5):
        for link in ("notes.txt", ".env.local"):
            await _edit(f"{folder}/{link}", "DEBUG=true", "DEBUG=false")
    assert _stored(5) == [] and _stored(5, "plain-made-up") == [f"copy-0/{folder}/settings.txt"]
    await checkpoints.finish(5)
    [out] = (await checkpoints.restore_files(5))["runs"]
    assert "DEBUG=false" in (here / ".env").read_text() and "DEBUG=true" in (here / "settings.txt").read_text()
    assert out["not_saved"] == [f"{folder}/.env"] and out["restored"] == [f"{folder}/settings.txt"]
    assert (here / "notes.txt").is_symlink() and (here / ".env.local").is_symlink()
