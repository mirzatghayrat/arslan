"""What an undo may touch (spec 8.8, the owner's four rules of 2026-12-22): a path with a saved copy goes back; a new file
goes to the Trash only when the turn certainly made it; one that is, or may be, the only copy of a file that wasn't saved
stays and is named; a new file of unknown origin is listed and can't be ticked, whoever asks."""
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from server.services import checkpoints
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture

SECRET = "MODE=made-up\n"


@pytest.fixture(autouse=True)
def _checkpoints(ws, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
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
    await checkpoints.ensure(run_id, [folder], command=command)
    started = time.time()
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
    await checkpoints.ensure(2, [top], command=line if not by_script else "")
    monkeypatch.setattr(checkpoints, "sys", real)
    info = await _turn(2, top, _script(top, line) if by_script else line)
    assert _from(info["kept"]["renamed"]) == {"big-2.bin": "big.bin"} and info["unsaved"]["other"] == []
    await checkpoints.restore_files(2)
    assert (top / "big-2.bin").exists()


async def test_a_file_renamed_out_of_a_folder_that_isnt_saved(top):
    (top / "dist" / "app.js").write_text("old app")
    info = await _turn(3, top, "mv dist/app.js app.js", "mv dist/.env settings.txt")
    assert _from(info["kept"]["renamed"]) == {"app.js": "dist/app.js", "settings.txt": "dist/.env"}
    await checkpoints.restore_files(3)
    assert (top / "app.js").exists() and (top / "settings.txt").exists()


async def test_a_file_a_script_moved_out_of_a_folder_that_isnt_saved_cant_be_ticked(top):
    """Nobody looked in `dist`, so where it came from isn't known: rule 4."""
    info = await _turn(4, top, _script(top, "mv dist/.env settings.txt"))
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


@pytest.mark.parametrize("source", [".env", "dist/.env"])
async def test_a_renamed_file_edited_since_is_not_called_the_renamed_one(top, source):
    info = await _turn(5, top, f"mv {source} settings.txt", "echo MORE=1 >> settings.txt")
    assert info["kept"]["renamed"] == [] and _from(info["kept"]["maybe"]) == {"settings.txt": source}
    assert _paths(info["unsaved"]["secret"]) == ([".env"] if source == ".env" else [])
    await checkpoints.restore_files(5)
    assert (top / "settings.txt").exists()


async def test_a_name_taken_again_since_is_not_offered_for_renaming_back(top):
    info = await _turn(6, top, "mv .env settings.txt && echo NEW=1 > .env")
    assert info["kept"]["renamed"] == [] and _from(info["kept"]["maybe"]) == {"settings.txt": ".env"}


async def test_a_renamed_folder_that_isnt_saved_is_one_row(top):
    for n in range(3):
        (top / "dist" / f"{n}.js").write_text("app")
    info = await _turn(7, top, "mv dist release")
    assert _from(info["kept"]["renamed"]) == {"release/": "dist"}
    for path in ("release/", "release/0.js"):
        with pytest.raises(checkpoints.Refused) as refused:
            await checkpoints.restore_files(7, add=[(str(top), path)])
        assert refused.value.code == "not_listed"
    [out] = (await checkpoints.restore_files(7))["runs"]
    assert out["held"] == [{"path": "release/", "from": "dist", "renamed": True}] and out["trashed"] == []
    assert (top / "release" / "0.js").exists()


async def test_a_copied_folder_whose_original_is_gone_is_not_called_the_renamed_one(top):
    info = await _turn(30, top, "cp -R dist release && rm -r dist")
    assert info["kept"]["renamed"] == [] and _from(info["kept"]["maybe"]) == {"release/": "dist"}
    await checkpoints.restore_files(30)
    assert (top / "release" / ".env").exists()


async def test_a_secret_in_a_renamed_folder_that_is_saved(top):
    (top / "conf").mkdir()
    (top / "conf" / ".env").write_text(SECRET)
    (top / "conf" / "app.ini").write_text("saved")
    info = await _turn(8, top, "mv conf conf2")
    assert _from(info["kept"]["renamed"]) == {"conf2/.env": "conf/.env"}
    await checkpoints.restore_files(8, add=[(str(top), "conf/app.ini")])
    assert (top / "conf" / "app.ini").read_text() == "saved" and (top / "conf2" / ".env").exists()


# ── The only copy, when it isn't a rename ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("commands", [
    ("cp .env out.txt; rm .env",),
    ("cp .env out.txt", "rm .env"),
    ("cp .env out.txt", "echo NEW=1 > .env"),                  # a backup, then the change
    ("cat .env notes.md > out.txt && rm .env",),
    ("cat < .env > out.txt; rm .env",),
    ("cat .env | tee out.txt; rm .env",),
    ("cp .env one.tmp && cat one.tmp > out.txt && rm .env one.tmp",),
    ("cat .env > one.tmp && mv one.tmp out.txt && rm .env",),
    ("tar -cf out.txt .env && rm .env",),
    ("tar -cf out.txt sub ./ && rm .env",),                    # a folder that held it
])
async def test_a_new_file_that_may_hold_the_only_copy_is_left_and_named(top, commands):
    info = await _turn(9, top, *commands)
    assert _from(info["kept"]["maybe"]) == {"out.txt": ".env"} and info["kept"]["renamed"] == []
    [out] = (await checkpoints.restore_files(9))["runs"]
    assert (top / "out.txt").exists() and "out.txt" not in out["trashed"]
    assert {"path": "out.txt", "from": ".env", "renamed": False} in out["held"]


async def test_a_copy_of_a_file_that_is_still_there_goes_to_the_trash_as_before(top):
    info = await _turn(10, top, "cp .env out.txt", "cat dist/.env > two.txt", "cp notes.md three.txt; rm notes.md")
    assert info["kept"] == {"renamed": [], "maybe": [], "replaces": []}
    [out] = (await checkpoints.restore_files(10))["runs"]
    assert out["trashed"] == ["out.txt", "three.txt", "two.txt"] and out["held"] == []
    assert (top / "notes.md").read_text() == "the user's notes" and (top / ".env").read_text() == SECRET


async def test_a_chain_of_moves_between_two_disks_in_one_line(top):
    """`mv` between disks copies and deletes: nothing proves the pair, so it is held and not called renamed."""
    line = "mv dist/.env sub/one && mv sub/one settings.txt"
    await checkpoints.ensure(11, [top], command=line)
    started = time.time()
    (top / "settings.txt").write_bytes((top / "dist" / ".env").read_bytes())
    (top / "dist" / ".env").unlink()
    await checkpoints.note_command(11, top, started, time.time(), line)
    info = await _turn(11, top)
    assert info["kept"]["renamed"] == [] and _from(info["kept"]["maybe"]) == {"settings.txt": "dist/.env"}
    await checkpoints.restore_files(11)
    assert (top / "settings.txt").exists()


async def test_a_move_whose_source_cant_be_read_from_the_line(top):
    info = await _turn(12, top, "A=dist/.env; mv $A settings.txt")
    assert _paths(info["listed"]["new"]) == ["settings.txt"]
    await checkpoints.restore_files(12)
    assert (top / "settings.txt").exists()


async def test_a_saved_file_keeps_its_tick_whatever_was_moved_onto_it(top):
    (top / "config.txt").write_text("the user's config")
    info = await _turn(28, top, "A=dist/.env; mv $A config.txt")
    assert _paths(info["listed"]["certain"]) == ["config.txt"]
    await checkpoints.restore_files(28)
    assert (top / "config.txt").read_text() == "the user's config"


@pytest.mark.parametrize("command", ["mv dist/.env config.txt", "cp dist/.env config.txt; rm dist/.env"])
async def test_a_file_moved_onto_a_saved_one(top, tmp_path, command):
    """The saved one goes back (rule 1). What the move left there goes to the Trash as any replaced version does, and is
    named before the click and after it."""
    (top / "config.txt").write_text("the user's config")
    info = await _turn(13, top, command)
    assert _paths(info["listed"]["certain"]) == ["config.txt"]
    assert _from(info["kept"]["replaces"]) == {"config.txt": "dist/.env"}
    [out] = (await checkpoints.restore_files(13))["runs"]
    assert (top / "config.txt").read_text() == "the user's config"
    [name] = out["only_copy"]
    assert out["only_copy"][name] == "dist/.env" and "PLACE=dist" in (tmp_path / "home" / ".Trash" / name).read_text()


# ── Rule 1 stays, rule 4 is new ───────────────────────────────────────────────────────────────────

async def test_what_a_script_changed_deleted_or_moved_can_still_be_undone_by_ticking(top):
    for name in ("a.txt", "b.txt", "c.txt"):
        (top / name).write_text(f"the user's {name}")
    info = await _turn(15, top, _script(top, "echo x > a.txt; rm b.txt; mv c.txt d.txt; echo made > made.txt"))
    assert _paths(info["listed"]["changed"]) == ["a.txt", "b.txt", "c.txt", "d.txt"]
    assert _paths(info["listed"]["new"]) == ["made.txt"] and info["counts"]["new"] == 1
    [out] = (await checkpoints.restore_files(15, add=[(str(top), p) for p in ("a.txt", "b.txt", "c.txt")]))["runs"]
    assert out["restored"] == ["a.txt", "b.txt", "c.txt"] and out["trashed"] == ["d.txt"] and "made.txt" in out["left"]
    assert (top / "made.txt").exists()


@pytest.mark.parametrize("asked", [("made.txt",), ("a.txt", "made.txt"), ("clone/",), ("clone/1.txt",)])
async def test_the_server_refuses_a_new_file_of_unknown_origin(top, monkeypatch, asked):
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


async def test_a_path_that_is_new_only_in_a_later_run_is_left_there(top):
    """Ticked for this run, where it has a saved copy: allowed, and the later run's file of unknown origin stays."""
    (top / "a.txt").write_text("one")
    await _turn(19, top, _script(top, "rm a.txt"))
    await _turn(20, top, _script(top, "echo someone > a.txt"))
    later, this = (await checkpoints.restore_files(19, add=[(str(top), "a.txt")]))["runs"]
    assert later["trashed"] == [] and this["user_changed"] == ["a.txt"] and (top / "a.txt").read_text() == "someone\n"


async def test_a_repository_made_while_the_turn_ran_cant_be_ticked(top):
    info = await _turn(21, top, "git init -q . && git add notes.md")
    assert ".git" in _paths(info["listed"]["new"]) and ".git" not in _paths(info["listed"]["changed"])
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(21, add=[(str(top), ".git")])
    [out] = (await checkpoints.restore_files(21, every=True))["runs"]
    assert (top / ".git").is_dir() and out["git"] is None


async def test_what_a_command_names_is_still_undone_by_default(top):
    info = await _turn(22, top, "echo x > notes.txt", "rm -r dist && echo built > log.txt")
    assert _paths(info["listed"]["certain"]) == ["log.txt", "notes.txt"]
    [out] = (await checkpoints.restore_files(22))["runs"]
    assert out["trashed"] == ["log.txt", "notes.txt"]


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

def _as_v0167(run_id: int, change) -> None:
    path = checkpoints._run_dir(run_id) / "manifest.json"
    data = json.loads(path.read_text())
    data.pop("came_from", None)
    for entry in data["roots"]:
        for key in ("held", "replaces", "ids", "unsure"):
            entry.pop(key, None)
        change(entry)
    path.write_text(json.dumps(data))


@pytest.mark.parametrize("command, target", [("mv .env settings.txt", "settings.txt"), ("mv notes.md two.md", None)])
async def test_a_move_in_a_v0167_record_is_only_taken_back_when_its_other_half_was_saved(top, command, target):
    await _turn(24, top, command)

    def back(entry):
        if target:
            entry["finished"][target] = {"now": checkpoints._fingerprint(top / target), "saved": None}
            entry["by"][target] = "named"
    _as_v0167(24, back)
    info = checkpoints.summary(24, 0.0)
    assert _paths(info["listed"]["new"]) == ([target] if target else [])
    await checkpoints.restore_files(24)
    assert (top / "settings.txt").exists() if target else (top / "notes.md").exists() and not (top / "two.md").exists()


async def test_a_v0167_record_still_undoes_a_named_new_file_when_what_went_was_saved(top):
    (top / "docs").mkdir()
    (top / "docs" / "a.md").write_text("the user's")
    await _turn(29, top, "rm -r docs && echo x > log.txt")
    _as_v0167(29, lambda entry: None)
    assert _paths(checkpoints.summary(29, 0.0)["listed"]["certain"]) == ["docs/a.md", "log.txt"]
    await checkpoints.restore_files(29)
    assert (top / "docs" / "a.md").exists() and not (top / "log.txt").exists()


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
