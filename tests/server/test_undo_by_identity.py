"""An undo never sends the only copy of a file to the Trash unseen, however the command that moved it was written: a
file's number on the disk says whether it was there before the turn, and a rename keeps it. Every file here is made up."""
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from server.services import checkpoints
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture
from tests.server.test_undo_new_and_renamed import SECRET, _checkpoints, _from, _paths, _run, _turn, top  # noqa: F401

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="a file's number only ever grows on macOS's own disks")


async def _edit(run_id: int, folder: Path, name: str, text: str) -> None:
    """What write_file and edit_file do: the save, then a new file in the old one's place."""
    path = folder / name
    await checkpoints.ensure(run_id, [folder], written=path)
    (part := path.with_name("part.tmp")).write_text(text)
    os.replace(part, path)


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


@pytest.mark.macos
@on_a_mac
@pytest.mark.parametrize("name", MOVES)
async def test_a_file_that_was_there_before_the_turn_stays_whatever_the_line_says(top, tmp_path, name):  # noqa: F811
    info = await _turn(1, top, _line(name, top, _setup(top, tmp_path)))
    assert "new.txt" in _paths(info["listed"]["new"] + info["kept"]["renamed"] + info["kept"]["maybe"])
    [out] = (await checkpoints.restore_files(1))["runs"]
    assert (top / "new.txt").read_text().startswith("the user's") and "new.txt" not in out["trashed"]


@pytest.mark.macos
@on_a_mac
@pytest.mark.parametrize("name", MOVES)
async def test_the_same_onto_a_saved_file_is_named_before_and_after(top, tmp_path, name):  # noqa: F811
    away = _setup(top, tmp_path)
    (top / "new.txt").write_text("the older one")
    info = await _turn(2, top, _line(name, top, away))
    assert _paths(info["kept"]["replaces"]) == ["new.txt"] and info["kept_counts"]["replaces"] == 1
    [row] = [row for rows in info["listed"].values() for row in rows if row["path"] == "new.txt"]
    [out] = (await checkpoints.restore_files(2, add=[(row["folder"], "new.txt")]))["runs"]
    assert (top / "new.txt").read_text() == "the older one" and len(out["only_copy"]) == 1


@pytest.mark.macos
@on_a_mac
async def test_a_move_by_another_letter_case(top):  # noqa: F811
    if not (top / "DIST").exists():
        pytest.skip("needs a disk that ignores case")
    (top / "dist" / "app.js").write_text("the user's app")
    info = await _turn(3, top, "mv Dist/app.js app.js")
    assert _paths(info["listed"]["new"]) == ["app.js"]
    [out] = (await checkpoints.restore_files(3))["runs"]
    assert (top / "app.js").exists() and out["trashed"] == []


async def test_the_same_line_in_two_folders_at_once(top, tmp_path):  # noqa: F811
    folders = [top / "sub" / name for name in ("one", "two")]
    for folder in folders:
        (folder / "dist").mkdir(parents=True)
        (folder / "dist" / "app.js").write_text("the user's app")
    line = "mv dist/app.js app.js"
    for folder in folders:
        await checkpoints.ensure(4, [folder], command=line)
    for folder in folders:
        started = time.time()
        await asyncio.to_thread(subprocess.run, ["/bin/sh", "-c", line], cwd=folder, check=True)
        await checkpoints.note_command(4, folder, started, time.time(), line)
    await checkpoints.finish(4)
    assert sorted(row["folder"] for row in checkpoints.summary(4, 0.0)["kept"]["renamed"]) == [str(f) for f in folders]
    [out] = (await checkpoints.restore_files(4))["runs"]
    assert out["trashed"] == [] and all((folder / "app.js").exists() for folder in folders)


@pytest.mark.macos
@on_a_mac
@pytest.mark.parametrize("line", ["cd dist && mv .env {top}/new.txt", "mv current/.env new.txt"])
async def test_an_edited_secret_moved_by_such_a_line_is_still_known(top, line):  # noqa: F811
    """An edit puts a new file in the old one's place, so its number is noted again before each command."""
    os.symlink("dist", top / "current")
    await _edit(5, top, "dist/.env", "MODE=edited\n")
    info = await _turn(5, top, line.format(top=top))
    assert _from(info["kept"]["maybe"]) == {"new.txt": "dist/.env"} and info["kept"]["renamed"] == []
    [out] = (await checkpoints.restore_files(5))["runs"]
    assert (top / "new.txt").read_text() == "MODE=edited\n" and out["trashed"] == []


@pytest.mark.macos
@on_a_mac
async def test_what_the_turn_made_or_has_a_copy_of_still_goes(top, tmp_path):  # noqa: F811
    away = _setup(top, tmp_path)
    (top / "draft.txt").write_text("the user's draft")
    info = await _turn(6, top, "mv draft.txt final.txt && echo more >> final.txt", "cp dist/app.js copy.js",
                       f"cp -p {away}/x.pdf kept.pdf", "tar -cf sub/a.tar notes.md",
                       f"tar -xf sub/a.tar -C {away} && rm sub/a.tar", f"mv {away}/notes.md unpacked.md")
    names = ["copy.js", "final.txt", "kept.pdf", "unpacked.md"]
    assert info["kept"] == {"renamed": [], "maybe": [], "replaces": []} and info["listed"]["new"] == []
    [out] = (await checkpoints.restore_files(6))["runs"]
    assert out["trashed"] == names and (top / "draft.txt").read_text() == "the user's draft"


@pytest.mark.macos
@on_a_mac
async def test_a_file_saved_on_its_own_and_moved_has_its_copy(top):  # noqa: F811
    (top / "dist" / "app.js").write_text("old app")
    await checkpoints.ensure(7, [top], written=top / "dist" / "app.js")
    with open(top / "dist" / "app.js", "w") as same:                       # written in place: the same file
        same.write("new app")
    await _turn(7, top, "mv dist/app.js app.js")
    [out] = (await checkpoints.restore_files(7))["runs"]
    assert out["trashed"] == ["app.js"] and (top / "dist" / "app.js").read_text() == "old app"


# ── The edited secret over a saved file ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", ["mv dist/.env config.txt", "cp dist/.env config.txt && rm dist/.env"])
async def test_an_edited_secret_over_a_saved_file_is_named_before_the_click_and_can_be_kept(top, command):  # noqa: F811
    (top / "config.txt").write_text("the user's config")
    await _edit(8, top, "dist/.env", "MODE=edited\n")
    info = await _turn(8, top, command)
    assert _from(info["kept"]["replaces"]) == {"config.txt": "dist/.env"}
    assert _paths(info["listed"]["certain"]) == ["config.txt"]                             # a tick, so it comes off
    [out] = (await checkpoints.restore_files(8, keep=[(str(top), "config.txt")]))["runs"]
    assert (top / "config.txt").read_text() == "MODE=edited\n" and out["only_copy"] == {} and out["trashed"] == []
    [out] = (await checkpoints.restore_files(8))["runs"]
    assert (top / "config.txt").read_text() == "the user's config" and list(out["only_copy"].values()) == ["dist/.env"]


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


# ── Many files, and no silent limit ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line", ["mv dist/f/* public/", "cp dist/f/* public/ && rm -r dist/f"])
async def test_five_hundred_moved_files_all_stay(top, line):  # noqa: F811
    (top / "dist" / "f").mkdir()
    (top / "public").mkdir()
    for n in range(500):
        (top / "dist" / "f" / f"{n}.jpg").write_text(f"user {n}")
    await _turn(11, top, line)
    [out] = (await checkpoints.restore_files(11))["runs"]
    assert out["trashed"] == [] and len(list((top / "public").iterdir())) == 500


async def test_past_the_limit_nothing_of_the_command_goes_and_the_sheet_lists_it(top, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checkpoints, "_LOOK_MAX", 5)
    (top / "public").mkdir()
    for n in range(9):
        (top / "dist" / f"{n}.jpg").write_text(f"user {n}")
    await checkpoints.ensure(12, [top], written=top / "written.txt")
    (top / "written.txt").write_text("the turn's")
    info = await _turn(12, top, "cp dist/*.jpg public/ && rm dist/*.jpg")
    assert len(info["listed"]["new"]) == info["counts"]["new"] == 9
    [out] = (await checkpoints.restore_files(12))["runs"]
    assert out["trashed"] == ["written.txt"] and len(list((top / "public").iterdir())) == 9


async def test_one_file_made_of_more_sources_than_are_kept(top):  # noqa: F811
    for n in range(checkpoints._SOURCES_MAX + 5):
        (top / "dist" / f"{n:02}.txt").write_text(f"user {n}")
    last = f"dist/{checkpoints._SOURCES_MAX + 4:02}.txt"
    info = await _turn(13, top, f"cat dist/*.txt > all.txt && rm {last}")
    assert _paths(info["listed"]["new"] + info["kept"]["maybe"]) == ["all.txt"]
    await checkpoints.restore_files(13)
    assert (top / "all.txt").exists()


async def test_noting_a_move_looks_at_each_file_a_few_times_only(top, monkeypatch):  # noqa: F811
    """It used to compare every file with every other: 8,000 took a minute and a half."""
    (top / "public").mkdir()
    looks = {}
    real = checkpoints._stat
    monkeypatch.setattr(checkpoints, "_stat", lambda path: looks.update({path: looks.get(path, 0) + 1}) or real(path))
    for n in range(60):
        (top / "dist" / f"{n}.jpg").write_text(f"user {n}")
    await _run(14, top, "mv dist/*.jpg public/")
    assert max(looks.values()) <= 6 and sum(looks.values()) < 60 * 8


# ── The look before a command ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line", ["mv {home}/Shut/* .", "mv {home}/*/*.txt .", "mv {link}/* .",
                                  "mv {home}/Shut/a.txt ."])
async def test_the_look_never_lists_a_folder_the_sandbox_closes(top, tmp_path, monkeypatch, line):  # noqa: F811
    shut = tmp_path / "home" / "Shut"
    (shut / "in").mkdir(parents=True)
    (shut / "a.txt").write_text("x")
    os.symlink(shut, tmp_path / "link")
    listed, real = [], os.scandir
    monkeypatch.setattr(checkpoints.os, "scandir", lambda path=".": listed.append(os.path.realpath(path)) or real(path))
    seen = checkpoints._look(line.format(home=tmp_path / "home", link=tmp_path / "link"), top, [shut])
    assert str(shut) not in listed and not [p for p in seen.files if p.endswith("a.txt")]
    monkeypatch.undo()
    assert [p for p in checkpoints._look(f"mv {shut}/* .", top, []).files if p.endswith("a.txt")]


async def test_run_command_gives_the_look_the_closed_folders(top, monkeypatch):  # noqa: F811
    from server.registry import executors
    given = []

    async def ensure(run_id, roots, written=None, command="", closed=()):
        given.append((command, list(closed)))
        raise RuntimeError("far enough")
    monkeypatch.setattr(checkpoints, "ensure", ensure)
    monkeypatch.setattr("server.services.workspace_paths.green_roots", lambda: [Path("/made/up")])
    with pytest.raises(RuntimeError, match="far enough"):
        await executors.RunCommandExecutor().execute({"command": "mv a b"})
    assert given and given[0] == ("mv a b", [Path("/made/up")])
