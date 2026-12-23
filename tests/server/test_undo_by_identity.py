"""A file that a command moved stays, whatever its line looks like; one that wasn't saved is named with its old name,
which its number on the disk tells; and one that is gone is named as gone. Every file here is made up."""
import os
from pathlib import Path

import pytest

from server.services import checkpoints
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture
from tests.server.test_undo_new_and_renamed import SECRET, _checkpoints, _from, _paths, _turn, top  # noqa: F401
from tests.server.undo_tools import tool_write


async def _edit(run_id: int, folder: Path, name: str, text: str) -> None:
    await tool_write(run_id, folder, folder / name, text)


# ── A line that doesn't say which file it moves ───────────────────────────────────────────────────

def _setup(top: Path, tmp_path: Path) -> Path:  # noqa: F811
    away = tmp_path / "home" / "Down"
    away.mkdir(parents=True, exist_ok=True)
    (away / "x.pdf").write_text("the user's pdf")
    (top / "dist" / "app.js").write_text("the user's app")
    os.symlink("dist", top / "current")
    os.symlink(away, top / "data")
    return away


MOVES = {
    "cd first": "cd {away} && mv x.pdf {top}/new.txt",
    "a variable": "HOME={home}; mv \"$HOME/Down/x.pdf\" new.txt",
    "through a link in the folder": "mv current/app.js new.txt",
    "through a link to elsewhere": "mv data/x.pdf new.txt",
    "two moves in a row": "mv dist release && mv release/app.js new.txt",
    "in a loop": "for f in dist/app.js; do mv $f new.txt; done",
}


def _line(name: str, top: Path, away: Path) -> str:  # noqa: F811
    return MOVES[name].format(away=away, top=top, home=away.parent)


@pytest.mark.parametrize("name", MOVES)
async def test_a_file_that_was_there_before_the_turn_stays_whatever_the_line_says(top, tmp_path, name):  # noqa: F811
    info = await _turn(1, top, _line(name, top, _setup(top, tmp_path)))
    assert "new.txt" in _paths(info["listed"]["new"])
    [out] = (await checkpoints.restore_files(1))["runs"]
    assert (top / "new.txt").read_text().startswith("the user's") and "new.txt" not in out["trashed"]


@pytest.mark.parametrize("name", MOVES)
async def test_the_same_onto_a_saved_file_is_named_before_the_click(top, tmp_path, name):  # noqa: F811
    away = _setup(top, tmp_path)
    (top / "new.txt").write_text("the older one")
    info = await _turn(2, top, _line(name, top, away))
    [group] = [name for name, rows in info["listed"].items() if "new.txt" in _paths(rows)]
    [row] = info["kept"]["over"]
    assert row["path"] == "new.txt" and row.get("waits", False) == (group == "changed")
    await checkpoints.restore_files(2, add=[(str(top), "new.txt")])
    assert (top / "new.txt").read_text() == "the older one"


@pytest.mark.parametrize("line", ["cd dist && mv .env {top}/new.txt", "mv current/.env new.txt"])
async def test_an_edited_secret_moved_by_such_a_line_is_still_known(top, line):  # noqa: F811
    """An edit puts a new file in the old one's place, so its number is noted again before each change (`_follow`)."""
    os.symlink("dist", top / "current")
    await _edit(5, top, "dist/.env", "MODE=edited\n")
    info = await _turn(5, top, line.format(top=top))
    assert _from(info["kept"]["maybe"]) == {"new.txt": "dist/.env"} and info["kept"]["renamed"] == []
    [out] = (await checkpoints.restore_files(5))["runs"]
    assert (top / "new.txt").read_text() == "MODE=edited\n" and out["trashed"] == []


# ── The edited secret over a saved file ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("command, known", [("mv dist/.env config.txt", True),
                                            ("cp dist/.env config.txt && rm dist/.env", False)])
async def test_an_edited_secret_over_a_saved_file_is_named_before_the_click_and_can_be_kept(top, command,  # noqa: F811
                                                                                            known):
    (top / "config.txt").write_text("the user's config")
    await _edit(8, top, "dist/.env", "MODE=edited\n")
    info = await _turn(8, top, command)
    assert _from(info["kept"]["over"]) == {"config.txt": "dist/.env" if known else None}
    assert _paths(info["listed"]["certain"]) == ["config.txt"]                             # a tick, so it comes off
    [out] = (await checkpoints.restore_files(8, keep=[(str(top), "config.txt")]))["runs"]
    assert (top / "config.txt").read_text() == "MODE=edited\n" and out["only_copy"] == {} and out["trashed"] == []
    [out] = (await checkpoints.restore_files(8))["runs"]
    assert (top / "config.txt").read_text() == "the user's config"
    assert list(out["only_copy"].values()) == (["dist/.env"] if known else [])


# ── A file that is never copied and that the turn deleted ─────────────────────────────────────────

@pytest.mark.parametrize("name, command", [
    ("credentials", "rm credentials"),
    ("credentials", "mv credentials ../elsewhere"),
    ("config/credentials", "rm -r config"),
    ("config/.netrc", "rm -r config"),
    (".env", "rm .env"),
])
async def test_a_deleted_file_that_was_never_copied_is_named_as_gone(top, name, command):  # noqa: F811
    (top / name).parent.mkdir(exist_ok=True)
    (top / name).write_text(SECRET)
    (top / "config").mkdir(exist_ok=True)
    (top / "config" / "app.ini").write_text("saved")
    info = await _turn(9, top, command)
    assert [(row["path"], row["gone"]) for row in info["unsaved"]["secret"]] == [(name, True)]
    assert info["unsaved_counts"]["secret"] == 1
    [out] = (await checkpoints.restore_files(9))["runs"]
    assert out["not_saved"] == [name] and out["gone"] == [name] and not (top / name).exists()


async def test_a_changed_one_is_not_called_gone(top):  # noqa: F811
    info = await _turn(10, top, "echo MORE=1 >> .env")
    assert [(row["path"], row["gone"]) for row in info["unsaved"]["secret"]] == [(".env", False)]
    [out] = (await checkpoints.restore_files(10))["runs"]
    assert out["not_saved"] == [".env"] and out["gone"] == []
