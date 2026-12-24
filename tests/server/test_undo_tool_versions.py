"""The one rule for new files: an undo moves one to the Trash only while it is still exactly a version that write_file
or edit_file left, made where nothing was or from the tool's own earlier version. Every other new file is listed and
stays, and nobody can have it taken away. A saved file that also holds somebody else's words is named before the click.
The rule needs no line of a command and no file number, so each case runs with the numbers and without. Every file here
is made up."""
import os
import subprocess
import time
from pathlib import Path

import pytest

from server.registry import file_tools
from server.services import checkpoints, execution_context, workspace_paths
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture
from tests.server.test_undo_new_and_renamed import SECRET, _checkpoints, _from, _paths, _run, top  # noqa: F401
from tests.server.test_write_what_was_read import chat
from tests.server.undo_tools import tool_write


@pytest.fixture(params=["file numbers", "no file numbers"])
def disk(request, monkeypatch):
    """The second: a disk whose numbers tell nothing, neither which file is which nor what was there before."""
    if request.param == "no file numbers":
        monkeypatch.setattr(checkpoints, "_identity", lambda st: (st.st_size, st.st_mtime_ns, 0, 0))
        monkeypatch.setattr(checkpoints, "_known", lambda data: checkpoints._Known({}, {}))


async def _tool(run_id: int, tool: str, **args) -> None:
    """The real write_file or edit_file."""
    executor = {"write": file_tools.WriteFileExecutor, "edit": file_tools.EditFileExecutor}[tool]()
    with execution_context.bind_run(run_id):
        done = await executor.execute(args)
    assert done["ok"] is True, done


async def _write(run_id: int, path: str, content: str) -> None:
    await _tool(run_id, "write", path=path, content=content)


async def _edit(run_id: int, path: str, old: str, new: str) -> None:
    await _tool(run_id, "edit", path=path, old_string=old, new_string=new)


async def _end(run_id: int) -> dict:
    await checkpoints.finish(run_id)
    return checkpoints.summary(run_id, 0.0)


async def _stays(run_id: int, top: Path, name: str) -> None:  # noqa: F811
    """`name` is on the sheet with no box, asking for it is refused, and an undo of everything leaves it as it is."""
    info, before = checkpoints.summary(run_id, 0.0), (top / name).read_bytes()
    assert name in _paths(info["listed"]["new"] + info["kept"]["renamed"] + info["kept"]["maybe"])
    assert name not in _paths(info["listed"]["certain"] + info["listed"]["changed"])
    with pytest.raises(checkpoints.Refused) as refused:
        await checkpoints.restore_files(run_id, add=[(str(top), name)])
    assert refused.value.code == "not_listed"
    out = (await checkpoints.restore_files(run_id, every=True))["runs"]
    assert (top / name).read_bytes() == before and not any(name in one["trashed"] for one in out)


# ── What an undo takes away ───────────────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("disk")
async def test_what_the_tools_made_goes_after_edits_and_a_move(top):  # noqa: F811
    await _write(1, "draft.md", "one two")
    await _edit(1, "draft.md", "one", "ONE")
    await _write(1, "draft.md", "three four")
    await _write(1, "dist/made.js", "made")
    await _write(1, "plan.md", "a plan")
    await _run(1, top, "mv plan.md sub/plan.md")
    info = await _end(1)
    assert _paths(info["listed"]["certain"]) == ["dist/made.js", "draft.md", "sub/plan.md"] and info["created"] == 3
    [out] = (await checkpoints.restore_files(1))["runs"]
    assert out["trashed"] == ["dist/made.js", "draft.md", "sub/plan.md"] and not (top / "draft.md").exists()


COMMANDS = {
    # everything a command made stays, whatever its line looks like, and whatever became of what it was made from
    "a copy": "cp notes.md out.txt",
    "a copy, and its original deleted": "cp dist/app.js out.txt && rm -r dist",
    "a backup, and the original rewritten": "cp .env out.txt && echo NEW=1 > .env",
    "redirected": "cat .env notes.md > out.txt && rm .env",
    "through a pipe": "cat .env | tee out.txt; rm .env",
    "a source that is a link": "cp cfg.json out.txt && rm sub/real.json",
    "a folder that is a link": "cp out/app.js out.txt && rm -r dist",
    "an archive": "tar -cf out.txt dist && rm -r dist",
    "an archive of a link's folder": "tar -cf out.txt out/ && rm -r dist",
    "an archive of a folder rewritten in place": "tar -cf out.txt dist; echo new > dist/app.js",
    "a move": "cd dist && mv app.js ../out.txt",
    "a saved file moved": "mv notes.md out.txt",
    "a move, then a rewrite": "mv dist/app.js out.txt; sort -o out.txt out.txt",
    "a variable": "f=.env; cp $f out.txt; rm $f",
    "made from nothing": "echo made > out.txt",
}


@pytest.mark.usefixtures("disk")
@pytest.mark.parametrize("name", COMMANDS)
async def test_a_new_file_a_command_made_stays_and_is_named(top, name):  # noqa: F811
    (top / "dist" / "app.js").write_text("the user's build\n")
    (top / "sub" / "real.json").write_text("the user's settings\n")
    os.symlink("sub/real.json", top / "cfg.json")
    os.symlink("dist", top / "out")
    await _run(2, top, COMMANDS[name])
    await _end(2)
    await _stays(2, top, "out.txt")


@pytest.mark.usefixtures("disk")
@pytest.mark.parametrize("ends", ["before the turn", "after the turn"])
@pytest.mark.parametrize("line", ["tar -cf b.tar dist && rm -r dist", "cat .env > b.tar && rm .env",
                                  "cp .env b.tar && echo K=2 > .env"])
async def test_what_a_command_in_the_background_made_stays(top, line, ends):  # noqa: F811
    """It is noted when it goes to the background and again when it ends, if the turn still runs then."""
    (top / "dist" / "app.js").write_text("the user's build\n")
    await checkpoints.ensure(3, [top])
    started, (make, then) = time.time(), line.split(" && ")
    subprocess.run(["/bin/sh", "-c", make], cwd=top, check=True)
    await checkpoints.note_command(3, top, started, time.time(), line)
    if ends == "after the turn":
        await _end(3)
    subprocess.run(["/bin/sh", "-c", then], cwd=top, check=True)
    await checkpoints.note_command(3, top, started, time.time(), line)
    await _end(3)
    await _stays(3, top, "b.tar")


@pytest.mark.usefixtures("disk")
@pytest.mark.parametrize("first_out", [4, 5])
async def test_two_turns_at_once(top, first_out):  # noqa: F811
    """Neither takes away what the other's command made, nor a file of the other's tools that it moved or edited."""
    for run_id in (4, 5):
        await checkpoints.ensure(run_id, [top])
    await _run(4, top, "cp .env out.txt")
    await _run(5, top, "mv out.txt keep.txt && rm .env")
    await _write(4, "one.md", "turn 4's words")
    await _edit(5, "one.md", "words", "words and turn 5's")
    await _write(4, "two.md", "turn 4's")
    await _run(5, top, "mv two.md three.md")
    for run_id in (4, 5):
        await checkpoints.finish(run_id)
    assert _paths(checkpoints.summary(5, 0.0)["listed"]["certain"]) == []
    await checkpoints.restore_files(first_out, every=True)
    assert (top / "keep.txt").read_text() == SECRET and (top / "one.md").read_text() == "turn 4's words and turn 5's"
    assert (top / "three.md").exists() == (first_out == 5)                    # as turn 4's own tool left it


# ── What the user saves while the turn runs ───────────────────────────────────────────────────────

def _user(path: Path, text: str) -> None:
    """An editor's save in place."""
    time.sleep(0.01)
    path.write_text(text)


MID_TURN = {
    # what the user saves (his words in it), then what the turn does with it, and the file that must stay
    "mv": ("d.csv", "mkdir data && mv d.csv data/", "data/d.csv"),
    "mv from elsewhere": ("../away.csv", "mv ../away.csv d.csv", "d.csv"),
    "cp, and he deletes his": ("d.csv", "cp d.csv data.csv && rm d.csv", "data.csv"),
    "sort -o": ("d.csv", "sort -o d.csv d.csv", "d.csv"),
    ">>": ("d.csv", "echo row >> d.csv", "d.csv"),
}


@pytest.mark.usefixtures("disk")
@pytest.mark.parametrize("name", MID_TURN)
async def test_a_file_saved_meanwhile_and_changed_by_a_command_stays(top, name):  # noqa: F811
    saved, line, stays = MID_TURN[name]
    await _write(6, "first.txt", "the model's")
    _user(top / saved, "the user's row\n")
    await _run(6, top, line)
    await _end(6)
    await _stays(6, top, stays)
    assert "the user's row" in (top / stays).read_text() and not (top / "first.txt").exists()


@pytest.mark.usefixtures("disk")
async def test_a_file_saved_meanwhile_and_edited_by_the_tool_stays(top):  # noqa: F811
    await _write(7, "first.txt", "the model's")
    _user(top / "d.csv", "nmae\nthe user's row\n")
    await _edit(7, "d.csv", "nmae", "name")
    await _edit(7, "d.csv", "name", "NAME")                                # not its own version the second time either
    await _end(7)
    await _stays(7, top, "d.csv")


@pytest.mark.usefixtures("disk")
@pytest.mark.parametrize("then", ["the turn ends", "the tool edits it", "the tool edits it and a command renames it"])
async def test_the_users_words_in_a_file_the_tool_made_stay(top, then):  # noqa: F811
    await _write(8, "d.md", "the model's text\n")
    _user(top / "d.md", "the model's text\nthe user's own words\n")
    if then != "the turn ends":
        await _edit(8, "d.md", "the model's text", "the model's second text")
    if then.endswith("renames it"):
        await _run(8, top, "mv d.md e.md")
    await _end(8)
    await _stays(8, top, "e.md" if then.endswith("renames it") else "d.md")


@pytest.mark.usefixtures("disk")
@pytest.mark.parametrize("then", [None, "echo hi"])
async def test_the_users_words_in_a_file_a_command_made_stay(top, then):  # noqa: F811
    await _run(9, top, "echo model > todo.md")
    _user(top / "todo.md", "model\nthe user's own words\n")
    if then:
        await _run(9, top, then)
    await _end(9)
    await _stays(9, top, "todo.md")


# ── Which version is the tool's ───────────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("disk")
async def test_a_save_right_after_the_tools_write_is_the_users(top, monkeypatch):  # noqa: F811
    """The tool's version is known by the file it had open, not by what is at the path a moment later."""
    real = workspace_paths.replace_in

    def replace_in(folder, source, target):
        real(folder, source, target)
        _user(top / target, "the user's own words")
    monkeypatch.setattr(workspace_paths, "replace_in", replace_in)
    await _write(10, "d.md", "the model's")
    await _end(10)
    await _stays(10, top, "d.md")


@pytest.mark.usefixtures("disk")
async def test_a_save_just_before_the_tools_write_is_seen(top, monkeypatch):  # noqa: F811
    """After undo's own save for this write, before the write itself: only the write can tell what it replaced."""
    real = file_tools._snapshot_write

    def snapshot(root, path, data):
        _user(path, "the user's own words")
        return real(root, path, data)
    with monkeypatch.context() as patch:
        patch.setattr(file_tools, "_snapshot_write", snapshot)
        await _write(11, "d.md", "the model's")
    await _edit(11, "d.md", "the model's", "the model's second")
    await _end(11)
    assert checkpoints.manifest(11)["roots"][0]["made"] == []


@pytest.mark.parametrize("then", [None, "edit"])
async def test_a_disk_that_keeps_whole_seconds(top, monkeypatch, then):  # noqa: F811
    """Two versions of one size in the same second look the same there, so the content decides."""
    monkeypatch.setattr(checkpoints, "_identity", lambda st: (st.st_size, st.st_mtime_ns // 10 ** 12, 0, 0))
    await _write(12, "d.md", "the model's\n")
    _user(top / "d.md", "THE USER'S.\n")
    if then:
        await _edit(12, "d.md", "THE", "the")
    await _end(12)
    await _stays(12, top, "d.md")


async def test_a_file_made_from_a_saved_one_stays_under_a_new_name(top):  # noqa: F811
    """The tool's version of the user's own notes: its new name isn't made from nothing. The notes go back."""
    await _edit(13, "notes.md", "the user's", "the user's best")
    await _run(13, top, "mv notes.md plan.md")
    await _end(13)
    await _stays(13, top, "plan.md")
    assert (top / "notes.md").read_text() == "the user's notes"


async def test_the_tools_own_env_file_goes_under_another_name(top):  # noqa: F811
    """A command deleted the user's `.env` and the tool wrote one of its own there: that one isn't the user's."""
    await _run(22, top, "rm .env")
    await _write(22, ".env", "MODE=example\n")
    await _run(22, top, "mv .env example.txt")
    info = await _end(22)
    assert _paths(info["listed"]["certain"]) == ["example.txt"] and info["kept"]["maybe"] == []
    assert _paths(info["unsaved"]["secret"]) == [".env"]                      # the user's own is still named as gone


async def test_nothing_is_kept_in_memory_after_the_turn(top):  # noqa: F811
    await _write(14, "d.md", "the model's")
    await _end(14)
    with open(top / "late.txt", "wb") as f:                                   # a write that lands after the end
        checkpoints.left(14, os.fstat(f.fileno()), b"", True)
    assert checkpoints._versions == {}


# ── A saved file with somebody else's words in it ─────────────────────────────────────────────────

OVER = {
    "a command": "echo more >> notes.md",
    "a command, with the only copy of another": "cp dist/app.js notes.md && rm -r dist",
    "a move": "mv dist/app.js notes.md",
    "in place": "sort -o notes.md notes.md",
}


@pytest.mark.usefixtures("disk")
@pytest.mark.parametrize("name", OVER)
async def test_a_saved_file_a_command_wrote_over_is_named_before_the_click(top, tmp_path, name):  # noqa: F811
    (top / "dist" / "app.js").write_text("the user's build\n")
    (top / "notes.md").write_text("b\na\n")
    await _run(15, top, OVER[name])
    info, now = await _end(15), (top / "notes.md").read_text()
    assert _from(info["kept"]["over"]) == {"notes.md": None} and info["kept_counts"]["over"] == 1
    assert _paths(info["listed"]["certain"])[-1] == "notes.md"
    [out] = (await checkpoints.restore_files(15))["runs"]
    assert (top / "notes.md").read_text() == "b\na\n"
    assert (tmp_path / "home" / ".Trash" / out["trash"]["notes.md"]).read_text() == now
    assert checkpoints.summary(15, 0.0)["kept"]["over"] == []                 # it went back: nothing more to say


@pytest.mark.usefixtures("disk")
@pytest.mark.parametrize("when", ["before the edit", "before it, the same length", "after it", "between two", "never"])
async def test_a_saved_file_the_user_saved_again_is_named_once_the_model_edits_it(top, when):  # noqa: F811
    (top / "notes.md").write_text("teh older words")
    await _write(16, "first.txt", "the model's")
    if when == "before the edit":
        _user(top / "notes.md", "teh user's newer words")
    if when == "before it, the same length":
        _user(top / "notes.md", "teh newer words")
    await _edit(16, "notes.md", "teh", "the")
    if when in ("after it", "between two"):
        _user(top / "notes.md", "the user's newer words")
    if when != "after it":
        await _edit(16, "notes.md", "words", "WORDS")
    info = await _end(16)
    assert _paths(info["listed"]["certain"]) == ["first.txt", "notes.md"]
    assert _paths(info["kept"]["over"]) == ([] if when == "never" else ["notes.md"])
    await checkpoints.restore_files(16)
    assert (top / "notes.md").read_text() == "teh older words"


@pytest.mark.usefixtures("disk")
async def test_undoing_an_edit_of_a_file_changed_since_its_read_keeps_the_change(top):  # noqa: F811
    """The save is of the moment of the edit, not of the version the conversation last read."""
    his = b"\xffteh user's\r\nnewer words, no line end"
    with chat("undo"):
        assert (await file_tools.ReadFileExecutor().execute({"path": "notes.md"}))["ok"]
        (top / "notes.md").write_bytes(his)
        await _edit(124, "notes.md", "teh", "the")
        await _edit(124, "notes.md", "newer", "NEWER")
    assert (top / "notes.md").read_bytes() == his.replace(b"teh", b"the").replace(b"newer", b"NEWER")
    await _end(124)
    await checkpoints.restore_files(124)
    assert (top / "notes.md").read_bytes() == his


@pytest.mark.usefixtures("disk")
async def test_a_change_made_after_the_turns_save_is_named_and_goes_to_the_trash(top, tmp_path):  # noqa: F811
    """The folder is saved once, at the turn's first change: undo goes back to that, but says so first and keeps his."""
    with chat("undo later"):
        await file_tools.ReadFileExecutor().execute({"path": "notes.md"})
        await _write(125, "first.txt", "the model's")
        _user(top / "notes.md", "teh user's newer words")
        await _edit(125, "notes.md", "teh", "the")
    info = await _end(125)
    assert _paths(info["kept"]["over"]) == ["notes.md"]
    [out] = (await checkpoints.restore_files(125))["runs"]
    assert (top / "notes.md").read_text() == "the user's notes"
    assert (tmp_path / "home" / ".Trash" / out["trash"]["notes.md"]).read_text() == "the user's newer words"


@pytest.mark.parametrize("text", ["teh newer words", "teh older words"])
async def test_a_saved_file_on_a_disk_that_keeps_whole_seconds(top, monkeypatch, text):  # noqa: F811
    """The user's save looks the same as the saved file there, by size and time: the content decides."""
    monkeypatch.setattr(checkpoints, "_identity", lambda st: (st.st_size, st.st_mtime_ns // 10 ** 12, 0, 0))
    (top / "notes.md").write_text("teh older words")
    await _write(17, "first.txt", "the model's")
    (top / "notes.md").write_text(text)
    await _edit(17, "notes.md", "teh", "the")
    info = await _end(17)
    assert _paths(info["kept"]["over"]) == ([] if text == "teh older words" else ["notes.md"])
    await checkpoints.restore_files(17)
    assert (top / "notes.md").read_text() == "teh older words"


@pytest.mark.usefixtures("disk")
async def test_a_command_moves_the_tools_file_onto_a_saved_one(top, tmp_path):  # noqa: F811
    """The saved one goes back. Every word of the other is the tool's, and it goes to the Trash."""
    await _write(18, "draft.md", "the model's draft")
    await _run(18, top, "mv draft.md notes.md")
    info = await _end(18)
    assert _paths(info["listed"]["certain"]) == ["notes.md"]
    [out] = (await checkpoints.restore_files(18))["runs"]
    assert (top / "notes.md").read_text() == "the user's notes" and not (top / "draft.md").exists()
    assert (tmp_path / "home" / ".Trash" / out["trash"]["notes.md"]).read_text() == "the model's draft"


async def test_one_that_waits_for_a_tick_is_told_apart_and_a_later_turns_too(top):  # noqa: F811
    """What another program changed isn't ticked at first: it is named once it is. A later turn is undone first, by its
    own default, so what waits there isn't named."""
    for name in ("a-log.txt", "z-log.txt"):
        (top / name).write_text("before")
    await _write(17, "first.txt", "the model's")
    _user(top / "a-log.txt", "another program's")
    info = await _end(17)
    assert info["kept"]["over"] == [{"folder": str(top), "path": "a-log.txt", "from": None, "waits": True}]
    assert info["kept_counts"]["over"] == 0 and _paths(info["listed"]["changed"]) == ["a-log.txt"]
    await checkpoints.ensure(18, [top])
    _user(top / "z-log.txt", "another program's")
    await _run(18, top, "echo more >> notes.md")
    await _end(18)
    info = checkpoints.summary(17, 0.0)
    assert info["kept"]["over"] == [{"folder": str(top), "path": "notes.md", "from": None, "later": True},
                                    {"folder": str(top), "path": "a-log.txt", "from": None, "waits": True}]
    assert info["kept_counts"]["over"] == 1
    assert [sorted(row) for row in checkpoints.summary(18, 0.0)["kept"]["over"]] == [
        ["folder", "from", "path"], ["folder", "from", "path", "waits"]]


# ── A file that wasn't saved, followed by its number ──────────────────────────────────────────────

@pytest.mark.parametrize("rewrite", ["sed s/=/=9/ .env > part && mv part .env", None])
async def test_a_secret_rewritten_and_then_moved_is_known_by_its_new_number(top, rewrite):  # noqa: F811
    """A rewrite puts another file in its place; its number is noted before the next change (`_follow`)."""
    if rewrite:
        await _run(19, top, rewrite)
    else:
        await tool_write(19, top, top / ".env", "MODE=edited\n")
    await _run(19, top, "cd sub && mv ../.env ../settings.txt")
    info = await _end(19)
    assert _from(info["kept"]["maybe"]) == {"settings.txt": ".env"} and info["kept"]["renamed"] == []


# ── After an undo of a part of a later turn ───────────────────────────────────────────────────────

async def test_what_an_earlier_undo_put_back_is_not_done_first_again(top):  # noqa: F811
    """Two turns at once wrote notes.md. Undoing the later one put it back; the first one's change then shows again."""
    (top / "log.txt").write_text("before")
    for run_id in (20, 21):
        await checkpoints.ensure(run_id, [top])
    await _write(21, "notes.md", "turn 21's")
    _user(top / "log.txt", "another program's")
    for run_id in (20, 21):
        await checkpoints.finish(run_id)
    first = checkpoints.summary(20, 0.0)
    assert first["later"] == [21] and _paths(first["listed"]["changed"]) == ["log.txt"]    # notes.md: turn 21's undo
    await checkpoints.restore_files(21)                                      # log.txt stays: it can still be undone
    after = checkpoints.summary(20, 0.0)
    assert after["later"] == [21] and _paths(after["listed"]["changed"]) == ["log.txt", "notes.md"]


async def test_a_moved_secret_that_a_later_turns_undo_brings_back_is_named_and_stays(top):  # noqa: F811
    await _run(23, top, "mv .env settings.txt")
    await checkpoints.finish(23)
    await _run(24, top, "rm settings.txt")
    await checkpoints.finish(24)
    assert _from(checkpoints.summary(23, 0.0)["kept"]["renamed"]) == {"settings.txt": ".env"}
    await checkpoints.restore_files(23, every=True)
    assert (top / "settings.txt").read_text() == SECRET
