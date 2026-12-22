"""What became of a file is asked again when the undo sheet opens and at the click, not only when the turn ended; a file
is known before it is rewritten; a stopped turn keeps its record; and the sheet says what the click does. All files here
are made up."""
import asyncio
import sys
import threading
import time
from pathlib import Path

import pytest

from server.services import checkpoints
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture
from tests.server.test_undo_by_identity import _edit
from tests.server.test_undo_new_and_renamed import SECRET, _checkpoints, _from, _paths, _run, _turn, top  # noqa: F401

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="a file's number only ever grows on macOS's own disks")

APP = "the user's app\nits second line\n"


def _boxes(info: dict) -> list[str]:
    return _paths(info["listed"]["certain"] + info["listed"]["changed"])


async def _undo(run_id: int, **asked) -> list[dict]:
    return (await checkpoints.restore_files(run_id, **asked))["runs"]


# ── A later turn, or the user, takes the original away ────────────────────────────────────────────

LATER = {
    "a secret deleted": ("cp .env out.txt", "rm .env", "out.txt", ".env"),
    "a secret changed": ("cp .env out.txt", "echo MORE=1 >> .env", "out.txt", ".env"),
    "a build deleted": ("cp dist/app.js app.js", "rm -r dist", "app.js", "dist/app.js"),
    "a new build": ("cp dist/app.js app.js", "rm -r dist && mkdir dist && echo new > dist/app.js", "app.js",
                    "dist/app.js"),
    "an archive of a deleted folder": ("tar -czf b.tgz dist", "rm -r dist", "b.tgz", "dist"),
    "an archive of a folder made again": ("tar -czf b.tgz dist", "rm -r dist && mkdir dist", "b.tgz", "dist"),
}


@pytest.mark.parametrize("name", LATER)
async def test_a_copy_that_became_the_only_one_after_the_turn_stays_and_is_named(top, name):  # noqa: F811
    first, then, made, source = LATER[name]
    (top / "dist" / "app.js").write_text(APP)
    await _edit(1, top, "notes.md", "the model's notes")
    assert made in _boxes(await _turn(1, top, first))                        # the original is still there
    before = (top / made).read_bytes()
    await _turn(2, top, then)
    info = checkpoints.summary(1, 0.0)
    assert _from(info["kept"]["maybe"]) == {made: source} and made not in _boxes(info)
    assert made not in _paths(checkpoints.changes(1, 0.0)["paths"])
    [_, out] = await _undo(1)
    assert (top / made).read_bytes() == before and out["held"] == [{"path": made, "from": source, "renamed": False}]
    assert (top / "notes.md").read_text() == "the user's notes" and out["trashed"] == []


async def test_it_is_asked_again_at_the_click(top):  # noqa: F811
    assert _boxes(await _turn(1, top, "cp .env out.txt")) == ["out.txt"]
    (top / ".env").unlink()                                                  # the user, with the sheet open
    [out] = await _undo(1)
    assert (top / "out.txt").read_text() == SECRET and [one["path"] for one in out["held"]] == ["out.txt"]


async def test_one_that_undoing_a_later_turn_brings_back_is_named_before_and_stays(top):  # noqa: F811
    await _turn(1, top, "cp .env out.txt")
    await _turn(2, top, "mv out.txt final.txt && rm .env")
    assert _from(checkpoints.summary(1, 0.0)["kept"]["maybe"])["out.txt"] == ".env"
    await _undo(1)
    assert (top / "out.txt").read_text() == SECRET


async def test_one_the_user_deleted_since_is_not_named(top):  # noqa: F811
    await _turn(1, top, "cp .env out.txt")
    (top / ".env").unlink()
    (top / "out.txt").unlink()
    assert checkpoints.summary(1, 0.0)["kept_counts"] == {"renamed": 0, "maybe": 0, "replaces": 0}


async def test_one_put_over_a_saved_file_is_named_before_and_after(top):  # noqa: F811
    await _turn(1, top, "cp .env notes.md")
    assert checkpoints.summary(1, 0.0)["kept"]["replaces"] == []
    (top / ".env").unlink()
    assert _from(checkpoints.summary(1, 0.0)["kept"]["replaces"]) == {"notes.md": ".env"}
    [out] = await _undo(1)
    assert (top / "notes.md").read_text() == "the user's notes" and list(out["only_copy"].values()) == [".env"]


async def test_the_later_turns_of_an_undo_are_asked_again_too(top):  # noqa: F811
    await _turn(1, top, "echo one > one.txt")
    await _turn(2, top, "cp .env out.txt")
    (top / ".env").unlink()
    assert _from(checkpoints.summary(1, 0.0)["kept"]["maybe"]) == {"out.txt": ".env"}
    await _undo(1)
    assert (top / "out.txt").exists() and not (top / "one.txt").exists()


async def test_asking_again_writes_nothing(top):  # noqa: F811
    await _turn(1, top, "cp .env out.txt")
    (top / ".env").rename(top / "aside")
    record = (checkpoints.root_dir() / "1" / "manifest.json").read_bytes()
    assert checkpoints.summary(1, 0.0)["kept"]["maybe"]
    assert (checkpoints.root_dir() / "1" / "manifest.json").read_bytes() == record
    (top / "aside").rename(top / ".env")                                     # back again: the turn's copy can go
    [out] = await _undo(1)
    assert out["trashed"] == ["out.txt"]


# ── Known before it is rewritten ──────────────────────────────────────────────────────────────────

HIDDEN = {
    "cd first": "cd dist && mv app.js ../app.js",
    "git mv": "git init -q && git add -f dist/app.js && git mv dist/app.js app.js",
    "a loop": "for f in dist/app.js; do mv $f app.js; done",
    "a program": "{python} -c \"import os; os.rename('dist/app.js', 'app.js')\"",
}
REWRITES = {
    "sed": ("sed -i.bak s/app/APP/ app.js && rm app.js.bak", "app.js"),
    "sort": ("sort -o app.js app.js", "app.js"),
    "another name": ("cat app.js > main.js && rm app.js", "main.js"),
    "moved on": ("sort -o app.js app.js && mv app.js sub/", "sub/app.js"),
}


@pytest.mark.macos
@on_a_mac
@pytest.mark.parametrize("move", HIDDEN)
@pytest.mark.parametrize("rewrite", [None, *REWRITES])
async def test_a_file_moved_out_of_sight_and_then_rewritten_stays(top, move, rewrite):  # noqa: F811
    (top / "dist" / "app.js").write_text(APP)
    await _run(1, top, HIDDEN[move].format(python=sys.executable))
    line, now = REWRITES[rewrite] if rewrite else ("true", "app.js")
    if rewrite is None:
        await _edit(1, top, "app.js", APP.replace("app", "APP"))
    info = await _turn(1, top, line)
    assert now not in _boxes(info) and now in _paths(info["listed"]["new"] + info["kept"]["maybe"])
    [out] = await _undo(1)
    assert "its second line" in (top / now).read_text() and now not in out["trashed"]


@pytest.mark.macos
@on_a_mac
async def test_what_it_was_is_named_when_the_save_met_it(top):  # noqa: F811
    await _run(1, top, "cd sub && mv ../.env ../settings.txt")
    await _edit(1, top, "settings.txt", "MODE=edited\n")
    info = await _turn(1, top, "true")
    assert _from(info["kept"]["maybe"]) == {"settings.txt": ".env"}
    await _undo(1)
    assert (top / "settings.txt").read_text() == "MODE=edited\n"


@pytest.mark.macos
@on_a_mac
async def test_one_moved_onto_a_saved_file_and_rewritten_is_named_as_what_the_undo_moves(top):  # noqa: F811
    (top / "dist" / "app.js").write_text(APP)
    await _run(1, top, "cd dist && mv app.js ../notes.md")
    await _edit(1, top, "notes.md", APP + "more\n")
    info = await _turn(1, top, "true")
    assert _paths(info["kept"]["replaces"]) == ["notes.md"]
    [out] = await _undo(1)
    assert (top / "notes.md").read_text() == "the user's notes" and len(out["only_copy"]) == 1


@pytest.mark.macos
@on_a_mac
async def test_one_that_the_turn_wrote_first_and_a_move_replaced(top):  # noqa: F811
    """The path is this turn's by its first write; what lies there at the second one is the user's."""
    (top / "dist" / "app.js").write_text(APP)
    await _edit(1, top, "app.js", "the model's")
    await _run(1, top, "cd dist && mv app.js ../app.js")
    await _edit(1, top, "app.js", APP + "more\n")
    assert "app.js" not in _boxes(await _turn(1, top, "true"))
    await _undo(1)
    assert (top / "app.js").exists()


@pytest.mark.macos
@on_a_mac
async def test_an_archive_of_a_folder_moved_out_of_sight_stays(top):  # noqa: F811
    (top / "dist" / "app.js").write_text(APP)
    info = await _turn(1, top, "cd sub && mv ../dist ../release", "tar -czf b.tgz release && rm -r release")
    assert "b.tgz" in _paths(info["listed"]["new"])
    await _undo(1)
    assert (top / "b.tgz").exists()


@pytest.mark.macos
@on_a_mac
async def test_a_saved_file_moved_out_of_sight_and_rewritten_is_undone(top):  # noqa: F811
    await _run(1, top, "cd sub && mv ../notes.md ../plan.md")
    await _edit(1, top, "plan.md", "the model's")
    assert sorted(_boxes(await _turn(1, top, "true"))) == ["notes.md", "plan.md"]
    [out] = await _undo(1, add=[(str(top), "notes.md")])
    assert out["trashed"] == ["plan.md"] and (top / "notes.md").read_text() == "the user's notes"


async def test_what_was_saved_or_made_is_still_undone_after_two_writes(top):  # noqa: F811
    await _edit(1, top, "notes.md", "one")
    await _edit(1, top, "notes.md", "two")
    await _edit(1, top, "new.txt", "one")
    await _edit(1, top, "new.txt", "two")
    info = await _turn(1, top, "sort -o notes.md notes.md", "sort -o new.txt new.txt")
    assert sorted(_boxes(info)) == ["new.txt", "notes.md"]
    [out] = await _undo(1)
    assert out["trashed"] == ["new.txt"] and (top / "notes.md").read_text() == "the user's notes"


@pytest.mark.parametrize("numbers", ["as they are", "tell nothing"])
async def test_an_edited_file_in_a_moved_folder_stays(top, monkeypatch, numbers):  # noqa: F811
    """It was there when the tool wrote it, so the tool didn't make it."""
    if numbers == "tell nothing":
        monkeypatch.setattr(checkpoints, "_mark", lambda run_id: None)
    (top / "dist" / "app.js").write_text(APP)
    await _run(1, top, "mv dist release")
    await _edit(1, top, "release/app.js", APP + "more\n")
    info = await _turn(1, top, "true")
    assert _from(info["kept"]["renamed"]) == {"release/": "dist"} and _boxes(info) == []
    await _undo(1)
    assert (top / "release" / "app.js").exists()


# ── A turn that is stopped ────────────────────────────────────────────────────────────────────────

def _slow(monkeypatch, name: str) -> tuple[threading.Event, threading.Event]:
    """`name` of checkpoints, held up in its thread until the second event is set."""
    begun, go, real = threading.Event(), threading.Event(), getattr(checkpoints, name)

    def slow(*args):
        begun.set()
        go.wait(60)
        return real(*args)
    monkeypatch.setattr(checkpoints, name, slow)
    return begun, go


async def _stop(task: asyncio.Task) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("stops", [1, 2])
@pytest.mark.parametrize("held", ["_note_sources", "_ensure_sync"])
async def test_stop_loses_no_record(top, monkeypatch, held, stops):  # noqa: F811
    """Stop just after a big command (its note goes on), or while the folder is saved; and Stop again meanwhile."""
    await _edit(1, top, "notes.md", "the model's")
    await checkpoints.finish(1)
    if held == "_note_sources":
        await _edit(2, top, "notes.md", "the model's second")
    begun, go = _slow(monkeypatch, held)
    now = time.time()
    going = asyncio.create_task(
        checkpoints.note_command(2, top, now, now, "mv a.txt b.txt") if held == "_note_sources"
        else checkpoints.ensure(2, [top], command="mv a.txt b.txt"))
    await asyncio.to_thread(begun.wait, 60)
    await _stop(going)
    end = asyncio.create_task(checkpoints.finish(2))
    await asyncio.sleep(0.05)
    assert not end.done() and checkpoints.holding(2)                         # it waits, and says so meanwhile
    if stops == 2:
        await _stop(end)
    go.set()
    async with asyncio.timeout(60):
        while checkpoints._going:                                            # a stopped wait leaves nothing to await
            await asyncio.sleep(0.02)
    assert not checkpoints.holding(2) and checkpoints._going == set()
    assert checkpoints.manifest(2)["roots"][0]["finished"] is not None and not checkpoints.summary(2, 0.0)["running"]
    await _undo(1)
    assert (top / "notes.md").read_text() == "the user's notes"


async def test_a_note_that_comes_after_the_end_changes_nothing(top, monkeypatch):  # noqa: F811
    await _edit(1, top, "notes.md", "the model's")
    begun, go = _slow(monkeypatch, "_tidy")
    end = asyncio.create_task(checkpoints.finish(1))
    await asyncio.to_thread(begun.wait, 60)
    record = checkpoints.manifest(1)
    late = asyncio.create_task(checkpoints.note_command(1, top, 1.0, 2.0, "mv a.txt b.txt"))
    await asyncio.sleep(0.05)
    with pytest.raises(checkpoints.Refused) as refused:                       # not "it ended without recording"
        checkpoints._chain(1)
    during = checkpoints.summary(1, 0.0)["running"]
    go.set()
    await asyncio.gather(end, late)
    assert during and refused.value.code == "running"
    assert checkpoints.manifest(1) == record and not checkpoints.holding(1)


async def test_a_turn_that_begins_during_another_ones_note_is_in_both_records(top, monkeypatch):  # noqa: F811
    await _edit(1, top, "notes.md", "the model's")
    begun, go = _slow(monkeypatch, "_note_sources")
    now = time.time()
    note = asyncio.create_task(checkpoints.note_command(1, top, now, now, "mv a.txt b.txt"))
    await asyncio.to_thread(begun.wait, 60)
    await checkpoints.ensure(2, [top])
    go.set()
    await note
    await checkpoints.finish(1)
    await checkpoints.finish(2)
    assert checkpoints.manifest(1)["overlap"] == [2] and checkpoints.manifest(2)["overlap"] == [1]
    assert len(checkpoints.manifest(1)["commands"]) == 1


# ── The sheet says what the click does ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line", ["cp -R dist/. public/ && rm -r dist", "rm -rf public && mv dist public"])
async def test_a_saved_file_under_a_copied_or_moved_folder_is_named_as_what_the_undo_moves(top, line):  # noqa: F811
    (top / "public").mkdir()
    (top / "public" / "app.js").write_text("the older one")
    (top / "dist" / "app.js").write_text(APP)
    (top / "dist" / "new.js").write_text(APP)
    info = await _turn(1, top, line)
    assert _from(info["kept"]["replaces"]) == {"public/app.js": "dist/app.js"}
    stays = _paths(info["kept"]["renamed"] + info["kept"]["maybe"] + info["listed"]["new"])
    assert "public/new.js" in stays and "public/" not in stays              # not the folder: part of it is moved
    [out] = await _undo(1, add=[(str(top), "public/app.js")])
    assert (top / "public" / "app.js").read_text() == "the older one"
    assert list(out["only_copy"].values()) == ["dist/app.js"]
    assert (top / "public" / "new.js").read_text() == APP


async def test_a_moved_folder_with_a_new_file_of_the_turns_is_named_file_by_file(top):  # noqa: F811
    (top / "dist" / "app.js").write_text(APP)
    (top / "dist" / ".env").unlink()
    await _run(1, top, "mv dist release")
    await _edit(1, top, "release/new.js", "the model's")
    info = await _turn(1, top, "true")
    assert _boxes(info) == ["release/new.js"] and info["kept"]["renamed"] == []
    assert _from(info["kept"]["maybe"]) == {"release/app.js": "dist/app.js"}
    [out] = await _undo(1)
    assert out["trashed"] == ["release/new.js"] and (top / "release" / "app.js").exists()


@pytest.mark.parametrize("files", [1, checkpoints.TREE_MIN + 5])
async def test_a_file_of_a_turn_at_the_same_time_is_not_said_to_stay(top, files):  # noqa: F811
    await checkpoints.ensure(1, [top])
    await checkpoints.ensure(2, [top])
    (top / "made").mkdir()
    for n in range(files):
        await _edit(2, top, f"made/{n}.txt", "the other turn's")
    await _edit(2, top, "notes.md", "the other turn's")
    await _run(1, top, "echo made > \"$PWD/made/hidden.txt\"")
    await checkpoints.finish(2)
    await checkpoints.finish(1)
    info = checkpoints.summary(1, 0.0)
    said = _paths(info["listed"]["new"] + info["listed"]["changed"])
    assert info["later"] == [2] and said == ["made/hidden.txt"]
    await _undo(1)
    assert [path.name for path in (top / "made").iterdir()] == ["hidden.txt"]
    assert (top / "notes.md").read_text() == "the user's notes"


async def test_what_a_later_turn_only_changed_is_still_listed(top):  # noqa: F811
    """Undoing the later turn brings back what this one left there, so it is said here."""
    (top / "do.sh").write_text("echo made > made.txt; echo changed > notes.md")
    await _turn(1, top, "sh do.sh")
    for name in ("made.txt", "notes.md"):
        await _edit(2, top, name, "the later turn's")
    await checkpoints.finish(2)
    info = checkpoints.summary(1, 0.0)
    assert _paths(info["listed"]["changed"]) == ["notes.md"] and _paths(info["listed"]["new"]) == ["made.txt"]
    await _undo(1)
    assert (top / "made.txt").read_text() == "made\n" and (top / "notes.md").read_text() == "changed\n"


async def test_a_turn_with_only_files_no_undo_takes_away_is_undone(top):  # noqa: F811
    await _turn(1, top, "echo one > one.txt")
    (top / "do.sh").write_text("echo made > made.txt")
    await _edit(2, top, "notes.md", "the model's")
    await _turn(2, top, "sh do.sh")
    [out] = await _undo(2)
    info = checkpoints.summary(2, 0.0)
    assert out["left"] == ["made.txt"] and info["restored_at"] and not info["partly"]
    assert checkpoints.changes(2, 0.0)["undone"] and checkpoints.summary(1, 0.0)["later"] == []


async def test_one_with_an_unticked_change_left_can_still_be_undone(top):  # noqa: F811
    (top / "do.sh").write_text("echo made > made.txt; echo changed > notes.md")
    await _turn(1, top, "sh do.sh")
    await _undo(1)
    info = checkpoints.summary(1, 0.0)
    assert not info["restored_at"] and info["partly"]
    await _undo(1, add=[(str(top), "notes.md")])
    assert (top / "notes.md").read_text() == "the user's notes" and checkpoints.summary(1, 0.0)["restored_at"]


# ── What a later look must not forget ─────────────────────────────────────────────────────────────

@pytest.mark.macos
@on_a_mac
async def test_a_secret_edited_moved_out_of_sight_and_written_anew_is_known_after_another_move(top):  # noqa: F811
    await _run(1, top, "sed -i.bak s/=/=9/ .env && rm .env.bak")
    info = await _turn(1, top, "cd sub && mv ../.env ../a.txt", "echo NEW=1 > .env", "mv a.txt b.txt")
    assert _from(info["kept"]["maybe"]) == {"b.txt": ".env"}
    await _undo(1)
    assert (top / "b.txt").read_text() == SECRET.replace("=", "=9")


async def test_a_file_from_a_disk_whose_numbers_tell_nothing(top, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checkpoints, "_mark", lambda run_id: None)
    (away := tmp_path / "home" / "Down").mkdir()
    (away / "x.pdf").write_text("the user's pdf")
    time.sleep(0.05)
    info = await _turn(1, top, f"cp {away}/x.pdf new.txt && rm {away}/x.pdf")
    assert _from(info["kept"]["maybe"]) == {"new.txt": str(away / "x.pdf")}
    await _undo(1)
    assert (top / "new.txt").exists()


async def test_the_first_command_past_the_limit_counts(top, monkeypatch):  # noqa: F811
    (top / "public").mkdir()
    for n in range(9):
        (top / "dist" / f"{n}.jpg").write_text(f"user {n}")
    monkeypatch.setattr(checkpoints, "_LOOK_MAX", 5)
    line = "cp dist/*.jpg public/"
    await _run(1, top, line)
    line, later = "cp public/*.jpg sub/", time.time() + 60                    # past the limit as well
    await checkpoints.ensure(1, [top], command=line)
    await checkpoints.note_command(1, top, later, later + 1, line)
    await checkpoints.finish(1)
    assert checkpoints.summary(1, 0.0)["counts"] == {"certain": 0, "changed": 0, "new": 9}
    [out] = await _undo(1)
    assert out["trashed"] == [] and len(list(Path(top / "public").iterdir())) == 9


# ── What each part of the look and of the origins is for ──────────────────────────────────────────

async def test_the_folders_the_user_closed_reach_the_look(top, tmp_path):  # noqa: F811
    (shut := tmp_path / "home" / "Shut").mkdir()
    (shut / "a.txt").write_text("x")
    for run_id, closed in ((1, [shut]), (2, [])):
        await checkpoints.ensure(run_id, [top], command=f"mv {shut}/*.txt .", closed=closed)
        [look] = checkpoints._looked[run_id].values()
        assert bool(look.files) != bool(closed)


def test_names_that_do_not_match_count_towards_the_limit_too(top, monkeypatch):  # noqa: F811
    for n in range(9):
        (top / "dist" / f"{n}.jpg").write_text("x")
    monkeypatch.setattr(checkpoints, "_LOOK_MAX", 5)
    assert not checkpoints._look("mv dist/*.png sub/", top).whole and checkpoints._look("mv sub/*.png dist/", top).whole


ORIGINS = {
    # the lines -> the only copies the sheet names
    "the second of two sources goes": (["cat notes.md dist/app.js .env > all.txt && rm .env"], {"all.txt": ".env"}),
    "a copy out of a moved folder": (["mv dist release", "cp release/app.js app.js && rm -r release"],
                                     {"app.js": "dist/app.js"}),
    "a changed secret, renamed": (["echo MORE=1 >> .env", "mv .env a.txt"], {"a.txt": ".env"}),
    "a changed secret in a moved folder": (["echo MORE=1 >> sub/.env", "mv sub part"],
                                           {"part/.env": "sub/.env"}),
    "a copied folder whose original is there": (["cp -R dist release"], {}),
}


@pytest.mark.parametrize("name", ORIGINS)
async def test_what_a_file_may_be_the_only_copy_of(top, monkeypatch, name):  # noqa: F811
    """By what the lines say alone: on a disk whose numbers tell nothing there is no second way to know it."""
    monkeypatch.setattr(checkpoints, "_mark", lambda run_id: None)
    (top / "dist" / "app.js").write_text(APP)
    (top / "sub" / "code.py").rename(top / "sub" / ".env")                    # the only file in there, and not saved
    lines, named = ORIGINS[name]
    info = await _turn(1, top, *lines)
    before = {path: (top / path).read_bytes() for path in named}
    assert _from(info["kept"]["maybe"]) == named
    await _undo(1)
    assert {path: (top / path).read_bytes() for path in named} == before


async def test_a_copy_with_a_hidden_source_stays_once_a_file_with_no_copy_is_gone(top, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checkpoints, "_mark", lambda run_id: None)
    line = "f=.env; cp $f out.txt"
    assert _boxes(await _turn(1, top, line)) == ["out.txt"]
    info = await _turn(2, top, line.replace("out", "two"), "rm .env")
    assert _paths(info["listed"]["new"]) == ["two.txt"] and _boxes(info) == []
    await _undo(1)
    assert (top / "out.txt").read_text() == SECRET == (top / "two.txt").read_text()
