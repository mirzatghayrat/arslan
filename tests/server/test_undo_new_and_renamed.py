"""What an undo may touch (spec 8.8): a path with a saved copy goes back; a new file
goes to the Trash only when it is still as write_file or edit_file left it (test_undo_tool_versions.py); a file that
wasn't saved and has another name now stays and is named; every other new file is listed and stays, whoever asks."""
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from server.services import checkpoints
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture
from tests.server.undo_tools import tool_write

SECRET = "MODE=made-up\n"


@pytest.fixture(autouse=True)
def _checkpoints(ws, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    monkeypatch.setattr(checkpoints, "root_dir", lambda: tmp_path / "checkpoints")    # each case its own: runs have numbers
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "home").mkdir(exist_ok=True)
    checkpoints._reset_for_tests()
    yield
    checkpoints._reset_for_tests()


@pytest.fixture
def top(ws):  # noqa: F811
    root = ws.resolve()
    for name in ("dist", "sub"):
        (root / name).mkdir(exist_ok=True)
    (root / ".env").write_text(SECRET)
    (root / "dist" / ".env").write_text(SECRET + "PLACE=dist\n")
    (root / "notes.md").write_text("the user's notes")
    return root


async def _run(run_id: int, folder: Path, command: str) -> None:
    """What run_command does: the save, the command, then the note of when it ran."""
    await checkpoints.ensure(run_id, [folder])
    started = time.time()
    time.sleep(0.02)          # Linux stamps files by a clock some ms behind: these commands are over before it moves on
    subprocess.run(["/bin/sh", "-c", command], cwd=folder, check=True)
    await checkpoints.note_command(run_id, folder, started, time.time(), command)


async def _turn(run_id: int, folder: Path, *commands: str) -> dict:
    for command in commands:
        await _run(run_id, folder, command)
    await checkpoints.finish(run_id)
    return checkpoints.summary(run_id, 0.0)


def _paths(rows: list[dict]) -> list[str]:
    return [row["path"] for row in rows]


def _from(rows: list[dict]) -> dict[str, str]:
    return {row["path"]: row["from"] for row in rows}


def _script(folder: Path, text: str) -> str:
    (folder / "do.sh").write_text(text)
    return "sh do.sh"


# ── Rule 3: the renamed half of a file with no saved copy ─────────────────────────────────────────

@pytest.mark.parametrize("command, target", [
    ("mv .env .env.old", ".env.old"),
    ("mv .env settings.txt", "settings.txt"),
    ("mv .env sub/", "sub/.env"),
    ("mv .env one.tmp && mv one.tmp two.txt", "two.txt"),
    ("mv .env .ENV", ".ENV"),
])
@pytest.mark.parametrize("by_script", [False, True], ids=["command", "script"])
async def test_a_renamed_secret_is_named_with_where_it_came_from_and_never_moved(top, command, target, by_script):
    if command.endswith(".ENV") and not os.path.exists(top / ".ENV"):
        pytest.skip("needs a disk that ignores case")
    info = await _turn(1, top, _script(top, command) if by_script else command)
    assert _from(info["kept"]["renamed"]) == {target: ".env"} and info["kept"]["maybe"] == []
    assert target not in _paths(info["listed"]["certain"] + info["listed"]["changed"] + info["listed"]["new"])
    assert info["unsaved"]["secret"] == []                     # not also "can't be brought back"
    with pytest.raises(checkpoints.Refused) as refused:
        await checkpoints.restore_files(1, add=[(str(top), target)])
    assert refused.value.code == "not_listed"
    [out] = (await checkpoints.restore_files(1))["runs"]
    assert (top / target).read_text() == SECRET and target not in out["trashed"]
    assert out["held"] == [{"path": target, "from": ".env", "renamed": True}]


@pytest.mark.parametrize("by_script", [False, True], ids=["command", "script"])
async def test_a_renamed_file_over_the_size_limit(top, monkeypatch, by_script):
    monkeypatch.setattr(checkpoints, "COPY_MAX", 10)
    real = checkpoints.sys
    monkeypatch.setattr(checkpoints, "sys", type("S", (), {"platform": "linux"}))      # no clone: a copy, with its limit
    (top / "big.bin").write_bytes(b"x" * 50)
    line = "mv big.bin big-2.bin"
    await checkpoints.ensure(2, [top])
    monkeypatch.setattr(checkpoints, "sys", real)
    info = await _turn(2, top, _script(top, line) if by_script else line)
    assert _from(info["kept"]["renamed"]) == {"big-2.bin": "big.bin"} and info["unsaved"]["other"] == []
    await checkpoints.restore_files(2)
    assert (top / "big-2.bin").exists()


async def test_a_file_moved_out_of_a_folder_that_isnt_saved_cant_be_ticked(top):
    """Nobody looked in `dist`, so where it came from isn't known: rule 4."""
    info = await _turn(4, top, "mv dist/.env settings.txt")
    assert _paths(info["listed"]["new"]) == ["settings.txt"] and info["kept"]["renamed"] == []
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(4, add=[(str(top), "settings.txt")])
    assert (top / "settings.txt").exists()


async def test_a_file_already_renamed_back_is_not_named_again(top):
    await _turn(27, top, "mv .env settings.txt")
    (top / "settings.txt").rename(top / ".env")
    assert checkpoints.summary(27, 0.0)["kept"]["renamed"] == []
    [out] = (await checkpoints.restore_files(27))["runs"]
    assert out["held"] == [] and (top / ".env").read_text() == SECRET


async def test_a_renamed_file_edited_since_is_not_called_the_renamed_one(top):
    info = await _turn(5, top, "mv .env settings.txt", "echo MORE=1 >> settings.txt")
    assert info["kept"]["renamed"] == [] and _from(info["kept"]["maybe"]) == {"settings.txt": ".env"}
    assert _paths(info["unsaved"]["secret"]) == [".env"]
    await checkpoints.restore_files(5)
    assert (top / "settings.txt").exists()


async def test_a_name_taken_again_since_is_not_offered_for_renaming_back(top):
    info = await _turn(6, top, "mv .env settings.txt && echo NEW=1 > .env")
    assert info["kept"]["renamed"] == [] and _from(info["kept"]["maybe"]) == {"settings.txt": ".env"}


async def test_a_secret_in_a_renamed_folder_that_is_saved(top):
    (top / "conf").mkdir()
    (top / "conf" / ".env").write_text(SECRET)
    (top / "conf" / "app.ini").write_text("saved")
    info = await _turn(8, top, "mv conf conf2")
    assert _from(info["kept"]["renamed"]) == {"conf2/.env": "conf/.env"}
    await checkpoints.restore_files(8, add=[(str(top), "conf/app.ini")])
    assert (top / "conf" / "app.ini").read_text() == "saved" and (top / "conf2" / ".env").exists()


# ── Over a saved file ─────────────────────────────────────────────────────────────────────────────

async def test_a_saved_file_keeps_its_tick_whatever_was_moved_onto_it(top):
    (top / "config.txt").write_text("the user's config")
    info = await _turn(28, top, "A=dist/.env; mv $A config.txt")
    assert _paths(info["listed"]["certain"]) == ["config.txt"]
    await checkpoints.restore_files(28)
    assert (top / "config.txt").read_text() == "the user's config"


@pytest.mark.parametrize("command, known", [("mv .env config.txt", ".env"), ("cp .env config.txt; rm .env", None),
                                            ("mv dist/.env config.txt", None)])
async def test_a_file_moved_onto_a_saved_one(top, tmp_path, command, known):
    """The saved one goes back (rule 1). What the move left there goes to the Trash as any replaced version does, and is
    named before the click and after it."""
    (top / "config.txt").write_text("the user's config")
    info = await _turn(13, top, command)
    assert _paths(info["listed"]["certain"]) == ["config.txt"]
    assert _from(info["kept"]["over"]) == {"config.txt": known}
    [out] = (await checkpoints.restore_files(13))["runs"]
    assert (top / "config.txt").read_text() == "the user's config"
    assert SECRET in (tmp_path / "home" / ".Trash" / out["trash"]["config.txt"]).read_text()
    assert out["only_copy"] == ({out["trash"]["config.txt"]: known} if known else {})


# ── Rule 1 stays, rule 4 is new ───────────────────────────────────────────────────────────────────

async def test_what_a_script_changed_deleted_or_moved_can_still_be_undone_by_ticking(top):
    for name in ("a.txt", "b.txt", "c.txt"):
        (top / name).write_text(f"the user's {name}")
    info = await _turn(15, top, _script(top, "echo x > a.txt; rm b.txt; mv c.txt d.txt; echo made > made.txt"))
    assert _paths(info["listed"]["changed"]) == ["a.txt", "b.txt", "c.txt"]
    assert _paths(info["listed"]["new"]) == ["d.txt", "made.txt"] and info["counts"]["new"] == 2
    [out] = (await checkpoints.restore_files(15, add=[(str(top), p) for p in ("a.txt", "b.txt", "c.txt")]))["runs"]
    assert out["restored"] == ["a.txt", "b.txt", "c.txt"] and out["trashed"] == []
    assert out["left"] == ["d.txt", "made.txt"]
    assert (top / "made.txt").exists() and (top / "d.txt").exists()


@pytest.mark.parametrize("asked", [("made.txt",), ("a.txt", "made.txt"), ("clone/",), ("clone/1.txt",)])
async def test_the_server_refuses_a_new_file_no_tool_made(top, monkeypatch, asked):
    """Nothing is changed by a refused one, whatever else was asked for with it."""
    monkeypatch.setattr(checkpoints, "TREE_MIN", 3)
    (top / "a.txt").write_text("the user's")
    info = await _turn(16, top, _script(top, "echo x > a.txt; echo made > made.txt; mkdir clone; cd clone; "
                                             "for n in 1 2 3; do echo $n > $n.txt; done"))
    assert _paths(info["listed"]["new"]) == ["clone/", "made.txt"] and info["listed"]["new"][0]["count"] == 3
    with pytest.raises(checkpoints.Refused) as refused:
        await checkpoints.restore_files(16, add=[(str(top), path) for path in asked])
    assert refused.value.code == "not_listed" and (top / "a.txt").read_text() == "x\n" and (top / "made.txt").exists()
    [out] = (await checkpoints.restore_files(16, every=True))["runs"]
    assert out["restored"] == ["a.txt"] and out["trashed"] == [] and (top / "clone" / "1.txt").exists()


async def test_undoing_later_turns_too_never_reaches_one(top):
    (top / "a.txt").write_text("one")
    await _turn(17, top, _script(top, "echo two > a.txt"))
    await _turn(18, top, _script(top, "echo made > later.txt"))
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(17, add=[(str(top), "a.txt"), (str(top), "later.txt")])
    out = await checkpoints.restore_files(17, add=[(str(top), "a.txt")])
    assert out["later"] == [18] and (top / "later.txt").exists() and (top / "a.txt").read_text() == "one"


def _texts(top: Path, tmp_path: Path, out: dict) -> tuple[dict[str, str], list[str]]:
    """Every file of the folder with its text, and the texts this undo put in the Trash."""
    trash = tmp_path / "home" / ".Trash"
    files = {str(p.relative_to(top)): p.read_text() for p in top.rglob("*") if p.is_file() and p.name != "do.sh"}
    return files, sorted((trash / name).read_text() for run in out["runs"] for name in run["trash"].values())


LATER_LEFT = {
    # what turn 1 did, what a later turn's commands left at the same paths, what goes back, what goes to the Trash
    "a draft moved to the name": ("rm notes.md", "mv draft.md notes.md", {"notes.md": "notes"}, ["draft"]),
    "a build after the folder went": ("rm -r public", "mkdir public && echo new > public/a.txt",
                                      {"public/a.txt": "page"}, ["new\n"]),
    "both halves of a move": ("mv a.md b.md", "echo new > a.md", {"a.md": "A", "b.md": "B"}, ["A", "new\n"]),
    "a script's change, ticked": ("sh do.sh", "echo someone > notes.md", {"notes.md": "notes"}, ["someone\n"]),
    "the tool's file, then a command": ("rm notes.md", None, {"notes.md": "notes"}, ["model, changed\n"]),
}


@pytest.mark.parametrize("name", LATER_LEFT)
async def test_a_saved_file_goes_back_over_what_a_later_turns_command_left(top, tmp_path, name):
    """Rule 1. Where each text is afterwards: the user's in its place, the later one in the Trash, named before."""
    first, second, back, trashed = LATER_LEFT[name]
    (top / "public").mkdir()
    for path, text in {"notes.md": "notes", "draft.md": "draft", "a.md": "A", "b.md": "B", "public/a.txt": "page",
                       "do.sh": "rm notes.md"}.items():
        (top / path).write_text(text)
    await _turn(19, top, first)
    if second is None:
        await tool_write(20, top, top / "notes.md", "model\n")
    await _turn(20, top, second or "sed 's/$/, changed/' notes.md > part && cat part > notes.md && rm part")
    info = checkpoints.summary(19, 0.0)
    by_hand = [(str(top), path) for path in _paths(info["listed"]["changed"])]
    assert {row["path"]: row.get("waits", False) for row in info["kept"]["over"]} \
        == {path: bool(by_hand) for path in back}
    out = await checkpoints.restore_files(19, add=by_hand)
    there, in_trash = _texts(top, tmp_path, out)
    assert {path: there[path] for path in back} == back and in_trash == trashed
    assert out["runs"][1]["again"] == [] and checkpoints.summary(19, 0.0)["restored_at"]


async def _saves_between(top: Path, tmp_path: Path) -> None:
    await checkpoints.ensure(20, [top])
    (top / "notes.md").write_text("the user's new notes")
    time.sleep(0.02)
    await _turn(20, top, "echo x > other.txt")


def _a_command_then(does: str, name: str = "notes.md"):
    """The user saves between two commands, and the next one only touches or moves that file."""
    async def then(top: Path, tmp_path: Path) -> None:
        await _run(20, top, "echo x > other.txt")
        time.sleep(0.02)
        (top / name).write_text("the user's new notes")
        time.sleep(0.02)
        await _turn(20, top, does)
    return then


async def _saves_after(top: Path, tmp_path: Path) -> None:
    await _turn(20, top, "echo x > notes.md")
    (top / "notes.md").write_text("the user's new notes")


async def _turn_undone_before(top: Path, tmp_path: Path) -> None:
    (top / "draft.md").write_text("the user's new notes")
    await _turn(20, top, "mv draft.md notes.md")
    await checkpoints.restore_files(20)


async def _turn_in_a_folder_above(top: Path, tmp_path: Path) -> None:
    """It isn't undone with this one: undo goes by the folder a turn saved."""
    await checkpoints.ensure(20, [top.parent])
    t0 = time.time()
    subprocess.run(["sh", "-c", "printf \"the user's new notes\" > notes.md"], cwd=top, check=True)
    await checkpoints.note_command(20, top, t0, time.time(), "printf x > notes.md")
    await checkpoints.finish(20)


async def _an_only_copy(top: Path, tmp_path: Path) -> None:
    """A file that was never saved, under another name: rule 3."""
    (top / ".env").write_text("the user's new notes")
    await _turn(20, top, "mv .env notes.md")


@pytest.mark.parametrize("then", [
    _saves_between, _saves_after, _turn_undone_before, _turn_in_a_folder_above, _an_only_copy,
    _a_command_then("chmod +x notes.md"), _a_command_then("ln notes.md link.md"),
    _a_command_then("mv notes.md away.md && mv away.md notes.md"), _a_command_then("mv draft.md notes.md", "draft.md")])
async def test_nothing_else_is_ever_replaced_and_the_turn_stays_open(top, tmp_path, then):
    """What the user saved after the turn, also while a later one ran, and what a turn left that isn't undone in the
    same click: it stays, byte for byte. The saved text isn't lost either: with that file moved away it goes back."""
    (top / "notes.md").write_text("the old notes")
    await _turn(19, top, "rm notes.md")
    await then(top, tmp_path)
    assert checkpoints.summary(19, 0.0)["kept"]["over"] == []
    out = await checkpoints.restore_files(19)
    assert (top / "notes.md").read_text() == "the user's new notes"
    assert out["runs"][-1]["again"] == ["notes.md"] and _texts(top, tmp_path, out)[1] == []
    info = checkpoints.summary(19, 0.0)
    assert info["restored_at"] is None and info["partly"] and _paths(info["listed"]["certain"]) == ["notes.md"]
    (top / "notes.md").rename(top / "mine.md")
    await checkpoints.restore_files(19)
    assert (top / "notes.md").read_text() == "the old notes" and (top / "mine.md").exists()
    assert checkpoints.summary(19, 0.0)["restored_at"]


@pytest.mark.parametrize("command", ["echo model > notes.md", "mv draft.md notes.md"])
async def test_a_file_the_user_changed_after_the_turn_gives_way_only_once_it_is_moved(top, command):
    """An edited one, on its own and as half of a move. Deleting it isn't undone by the first try either."""
    (top / "notes.md").write_text("the old notes")
    (top / "draft.md").write_text("a draft")
    await _turn(19, top, command)
    (top / "notes.md").write_text("the user's new notes")
    await checkpoints.restore_files(19)
    assert (top / "notes.md").read_text() == "the user's new notes"
    (top / "notes.md").unlink()
    await checkpoints.restore_files(19)
    assert (top / "notes.md").read_text() == "the old notes" and (top / "draft.md").read_text() == "a draft"
    (top / "notes.md").write_text("the old notes")
    await _turn(20, top, "echo model > notes.md")
    (top / "notes.md").unlink()                                              # the user, before any undo
    [out] = (await checkpoints.restore_files(20))["runs"]
    assert not (top / "notes.md").exists() and out["again"] == ["notes.md"]


async def test_a_repository_changed_since_keeps_the_turn_open(top):
    """It goes back whole, so the turn's change to it can still be undone once it is as the turn left it again."""
    head = top / ".git" / "HEAD"
    head.parent.mkdir()
    head.write_text("ref: refs/heads/main\n")
    await _turn(19, top, "echo ref: refs/heads/other > .git/HEAD")
    boxes = [(str(top), ".git")]
    aside = head.rename(top.parent / "HEAD-aside")
    head.write_text("ref: refs/heads/mine\n")
    [out] = (await checkpoints.restore_files(19, add=boxes))["runs"]
    assert out["git"] == "kept" and head.read_text() == "ref: refs/heads/mine\n"
    assert checkpoints.summary(19, 0.0)["restored_at"] is None
    aside.replace(head)
    await checkpoints.restore_files(19, add=boxes)
    assert head.read_text() == "ref: refs/heads/main\n" and checkpoints.summary(19, 0.0)["restored_at"]


async def test_a_move_whose_saved_copy_is_damaged_keeps_the_turn_open(top):
    """Neither half goes back, and the other one's text is still only in the saved copy."""
    for name in "ab":
        (top / f"{name}.md").write_text(name.upper())
    await _turn(19, top, "mv a.md b.md")
    (checkpoints._run_dir(19) / checkpoints.manifest(19)["roots"][0]["clone"] / "a.md").write_text("damaged")
    [out] = (await checkpoints.restore_files(19))["runs"]
    assert out["kept_whole"][0]["copy_changed"] == ["a.md"] and (top / "b.md").read_text() == "A"
    assert checkpoints.summary(19, 0.0)["restored_at"] is None


async def test_the_sheet_follows_the_later_turns_one_by_one(top, tmp_path):
    """Three turns after it: a file tool's edit on what a command left, then a deletion. The path isn't there now, and
    the command's text goes to the Trash. In the middle one's own sheet it is this turn's; in the first's, a later's."""
    (top / "keep.txt").write_text("k")
    (top / "notes.md").write_text("notes")
    (top / "draft.md").write_text("draft")
    await _turn(18, top, "echo x >> keep.txt")
    await _turn(19, top, "rm notes.md")
    await _turn(20, top, "mv draft.md notes.md")
    await tool_write(21, top, top / "notes.md", "model")
    await checkpoints.finish(21)
    row = {"folder": str(top), "path": "notes.md", "from": None}
    assert checkpoints.summary(19, 0.0)["kept"]["over"] == [row]
    await _turn(22, top, "rm notes.md")
    assert checkpoints.summary(19, 0.0)["kept"]["over"] == [row]
    assert row | {"later": True} in checkpoints.summary(18, 0.0)["kept"]["over"]
    out = await checkpoints.restore_files(18)
    there, in_trash = _texts(top, tmp_path, out)
    assert there["notes.md"] == "notes" and in_trash == ["draft", "k" + "x\n", "model"]


async def test_a_box_that_also_undoes_a_later_turns_move_names_what_that_replaces(top, tmp_path):
    """One box, two turns: ticking `a.txt` here undoes the whole move a script of the later turn made with it."""
    for name in ("a.txt", "b.txt"):
        (top / name).write_text(f"the user's {name}")
    await _turn(19, top, _script(top, "echo one > a.txt"))
    await _turn(20, top, _script(top, "mv a.txt b.txt"))
    info = checkpoints.summary(19, 0.0)
    assert [(one["path"], one.get("tick"), one["waits"]) for one in info["kept"]["over"]] \
        == [("a.txt", None, True), ("b.txt", "a.txt", True)]
    await checkpoints.restore_files(19, add=[(str(top), "a.txt")])
    assert [(top / name).read_text() for name in ("a.txt", "b.txt")] == ["the user's a.txt", "the user's b.txt"]


async def test_every_listed_box_has_its_name_with_hundreds_written_over(top, monkeypatch):
    """The count is whole from the start, and the ones that wait for a tick are cut as their boxes are."""
    monkeypatch.setattr(checkpoints, "SHOWN", 3)
    names = [f"{group}{n}.txt" for group in "ab" for n in range(8)]
    for name in names:
        (top / name).write_text("the user's")
    await _run(19, top, " && ".join(f"echo x > a{n}.txt" for n in range(8)))
    await _turn(19, top, _script(top, "for n in 0 1 2 3 4 5 6 7; do echo y > b$n.txt; done"))
    info = checkpoints.summary(19, 0.0)
    waits = [row["path"] for row in info["kept"]["over"] if row.get("waits")]
    assert info["kept_counts"]["over"] == 8 and len(info["kept"]["over"]) == 6
    assert waits == _paths(info["listed"]["changed"]) == ["b0.txt", "b1.txt", "b2.txt"]


async def test_a_folder_undo_leaves_out_is_named_when_the_turn_made_it(top):
    info = await _turn(19, top, "mkdir -p web/node_modules/m && echo x > web/node_modules/m/i.js")
    assert "node_modules" in info["excluded"]
    assert not any("node_modules" in path for path in _paths(info["listed"]["new"]))


async def test_a_repository_made_while_the_turn_ran_cant_be_ticked(top):
    info = await _turn(21, top, "git init -q . && git add notes.md")
    assert ".git" in _paths(info["listed"]["new"]) and ".git" not in _paths(info["listed"]["changed"])
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(21, add=[(str(top), ".git")])
    [out] = (await checkpoints.restore_files(21, every=True))["runs"]
    assert (top / ".git").is_dir() and out["git"] is None


async def test_a_folder_that_couldnt_be_sorted_never_takes_a_new_file(top, monkeypatch):
    (top / "a.txt").write_text("one")

    def broken(*_):
        raise RuntimeError
    monkeypatch.setattr(checkpoints, "_labels", broken)
    info = await _turn(23, top, "echo two > a.txt; echo x > made.txt")
    assert _paths(info["listed"]["changed"]) == ["a.txt"] and _paths(info["listed"]["new"]) == ["made.txt"]
    await checkpoints.restore_files(23, add=[(str(top), "a.txt")])
    assert (top / "a.txt").read_text() == "one" and (top / "made.txt").exists()


# ── Records of older versions ─────────────────────────────────────────────────────────────────────

async def test_an_older_record_cant_say_whose_a_new_file_is_so_it_stays(top):
    """Records from before `made`: a file tool's version then changed by the user, and a command's output."""
    (top / "docs").mkdir()
    (top / "docs" / "a.md").write_text("the user's")
    await tool_write(24, top, top / "draft.md", "the model's")
    await _turn(24, top, "mv docs/a.md b.md && echo x > log.txt")
    path = checkpoints._run_dir(24) / "manifest.json"
    data = json.loads(path.read_text())
    [entry] = data["roots"]
    for key in ("held", "made", "over", "ids", "unsure"):
        entry.pop(key, None)
    entry["by"].update({"b.md": "named", "log.txt": "named"})
    entry["units"] = [{"kind": "move", "paths": ["b.md", "docs/a.md"]}]
    path.write_text(json.dumps(data))
    info = checkpoints.summary(24, 0.0)
    assert _paths(info["listed"]["certain"]) == ["docs/a.md"] and "unit" not in info["listed"]["certain"][0]
    assert _paths(info["listed"]["new"]) == ["b.md", "draft.md", "log.txt"]
    [out] = (await checkpoints.restore_files(24, every=True))["runs"]
    assert (top / "docs" / "a.md").exists() and (top / "b.md").exists() and out["trashed"] == []


# ── Rule 5 ────────────────────────────────────────────────────────────────────────────────────────

async def test_a_turn_with_no_saved_folder_says_so(top, monkeypatch):
    monkeypatch.setattr(checkpoints, "MAX_FILES", 1)
    info = await _turn(25, top, "echo x > notes.txt")
    assert info["exists"] and info["saved"] is False and info["skipped"][0]["reason"] == "too_large"
    with pytest.raises(checkpoints.Refused) as refused:
        await checkpoints.restore_files(25)
    assert refused.value.code == "none" and (top / "notes.txt").exists()
    monkeypatch.undo()


async def test_a_turn_with_a_saved_folder_says_that(top):
    assert (await _turn(26, top, "echo x > notes.txt"))["saved"] is True
