"""What a sandboxed command can't read, said to the model: run_command's description and the stop note name every kind
of closed place, and a finished command whose own words name one, or a folder above one, carries a line."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.registry.tool_defs.terminal import TERMINAL
from server.services import background_tasks, command_sandbox, sandbox_profile, terminal_exec
from tests.server.test_background_tasks_1266 import CONV, _ended, _run, wired  # noqa: F401 — a fixture

SETTINGS, SIGN_INS, APPS, TRASH, OURS = ("the folders closed in Settings", "sign-ins and browsers' data",
                                         "other apps' data", "the Trash", "Arslan's data")
#: How the description says each kind. A kind of its own has to be added here, with its words there.
SAID = {SETTINGS: "Desktop, Documents and Downloads closed (Settings)", SIGN_INS: "~/.ssh, the keychain",
        APPS: "apps' data (Mail, Photos)", TRASH: "the Trash", OURS: "Arslan's data"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home folder with one closed place of each kind, a disk beside it and a work folder."""
    home = tmp_path.resolve() / "home"
    for folder in (".ssh", ".Trash", "Library/Mail", "Library/Application Support/Arslan", "Library/Caches", "Projects/app",
                   "Documents/notes", "Desktop"):
        (home / folder).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "Library/Application Support/Arslan"))
    (home.parent / "volumes" / "One" / ".Trashes").mkdir(parents=True)
    monkeypatch.setattr(sandbox_profile, "VOLUMES", home.parent / "volumes")
    return home


def _kinds(command: str, cwd: Path, **kw) -> list[str]:
    line = command_sandbox.left_out(command, cwd, **kw)
    if line is None:
        return []
    assert line.startswith("Commands can't read: ") and line.endswith(". What this one printed leaves that out.")
    return line[len("Commands can't read: "):line.index(". What this one")].split(", ")


def test_the_description_and_the_stop_notes_name_every_kind_of_closed_place(home):
    said = TERMINAL[0].description(SimpleNamespace(fire=False, folders_open=False))
    for kind in command_sandbox.closed_classes([home / "Desktop"]):
        assert SAID[kind] in said, kind
        if kind != SETTINGS:
            for note in (command_sandbox.note(home / "Projects"), command_sandbox.note(home / "Projects", read_only=True)):
                assert SAID[kind] in note, kind


def test_the_closed_list_is_those_kinds_and_nothing_else(home):
    kinds = command_sandbox.closed_classes([home / "Desktop"])
    every = [path for paths in kinds.values() for path in paths]
    assert all(kinds.values()) and set(command_sandbox.closed_to_reads([home / "Desktop"])) == set(every)
    assert {*command_sandbox.default_protected(), *command_sandbox.app_data(), *sandbox_profile.trash_paths(),
            command_sandbox._verify_root()} <= set(every)
    assert command_sandbox._temporary_items() not in every      # its own listing only: what is in it opens


@pytest.mark.parametrize("command,kinds", [
    ("du -shx ~/.Trash 2>/dev/null", [TRASH]),
    ("cd ~ && du .Trash", [TRASH]),
    ("cd ~; ls .trash/old", [TRASH]),
    ('ls "$HOME/Library/Mail/V10"', [APPS]),
    ("ls ${HOME}/.ssh | wc -l", [SIGN_INS]),
    ("sudo ls ~/.ssh", [SIGN_INS]),
    ("bash -c 'cat ~/.ssh/config'", [SIGN_INS]),
    ("du -sh ~/Library/Appl*/Arslan", [OURS]),
    ("du -sh ../../.Trash ~/Library/Mail", [APPS, TRASH]),
    ("ls /.Trashes", [TRASH]),
    ("cut -d / -f1 ~/.ssh/config", [SIGN_INS]),
    ("du -d1 /", [SIGN_INS, APPS, TRASH, OURS]),
])
def test_a_closed_place_a_command_names(home, command, kinds):
    assert _kinds(command, home / "Projects" / "app") == kinds


@pytest.mark.parametrize("command,kinds", [
    ("du ~", [SIGN_INS, APPS, TRASH, OURS]),
    ("find ~ -name '*.zip'", [SIGN_INS, APPS, TRASH, OURS]),
    ("ls ~", [SIGN_INS, APPS, TRASH, OURS]),
    ("du -d1 ~/Library", [APPS, OURS]),
    ("cd ~ && du .", [SIGN_INS, APPS, TRASH, OURS]),
    ("cd ~ && du -sh *", [APPS, OURS]),                 # `*` leaves out .ssh and .Trash itself
    ("cd ~ && du -sh .[a-z]*", [SIGN_INS, TRASH]),
    ("du ~/Library/Messages/..", [APPS, OURS]),
])
def test_a_folder_above_a_closed_place_that_is_there(home, command, kinds):
    assert _kinds(command, home / "Projects" / "app") == kinds


@pytest.mark.parametrize("command", [
    "du ~/Projects", "cd ~ && ls Documents", "du ~/Library/Caches", "ls", "cd ~/.Trash", "cd ~ && ls", "echo .Trash",
    "ls ~/Library/Messages-old", "du ~/Library/Cach*",
    'cd "$D" && du .Trash', "du $D/.Trash",             # where it is isn't in the text
    "echo a/b | tr / _", "cut -d / -f1 list", "awk -F '/' '{print $1}' list",       # a character, not a folder
    "for f in ~/.Trash/*; do [[ -f $f ]]; done",        # a command Arslan can't read
])
def test_no_line_without_a_closed_place(home, command):
    assert _kinds(command, home / "Projects" / "app") == []


def test_a_folder_that_is_not_in_the_text_is_not_taken_for_the_work_folder(home):
    assert _kinds("du .Trash", home) == [TRASH]
    assert _kinds('cd "$D" && du .Trash', home) == []


def test_what_this_command_could_read_all_the_same(home):
    documents, notes, mail = home / "Documents", home / "Documents/notes", home / "Library/Mail"
    closed = {"closed": [documents], "opened": [notes, None]}
    assert _kinds("ls . ~/Documents/notes/a", notes, **closed) == []
    assert _kinds("ls ~/Documents", notes, **closed) == _kinds("ls ../other", notes, **closed) == [SETTINGS]
    assert _kinds("ls ~/Library/Mail", notes, opened=[notes, mail]) == []
    assert _kinds("ls ~/Library/Mail ~/Library/Messages", notes, opened=[notes, mail]) == [APPS]
    assert _kinds("ls ~/Library", notes, opened=[notes, mail]) == [OURS]
    saved = home / "Library/Application Support/Arslan/tool-outputs/a.txt"
    assert _kinds(f"tail '{saved}'", notes, opened=[saved]) == []


def test_another_disk_is_named_but_never_looked_at(home, monkeypatch):
    volumes, seen, looks = home.parent / "volumes", [], os.path.lexists
    monkeypatch.setattr(os.path, "lexists", lambda path: seen.append(str(path)) or looks(path))
    assert _kinds(f"ls {volumes}/One/.Trashes", home) == [TRASH]
    assert _kinds(f"du {volumes}/One", home) == []
    assert not any(path.startswith(str(volumes)) for path in seen)


def test_a_background_command_says_it_when_it_ends():
    line = "Commands can't read: the Trash. What this one printed leaves that out."
    assert background_tasks.fixed_told({"note": "", "left_out": line}, "run_command") == line
    # `verify`'s field of that name is another text: its result has it, the end note doesn't
    assert background_tasks.fixed_told({"note": "", "left_out": "1 folder(s)"}, "verify") is None
    assert background_tasks._outcome(SimpleNamespace(tool="run_command", adds=False), {"left_out": line}) == {"left_out": line}


# ── the real sandbox, in a scratch home folder ──────────────────────────────────────────────────────────────────────

needs_seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                                    reason="seatbelt is macOS-only")
HIDDEN = "Commands can't read: the Trash. What this one printed leaves that out."


@pytest.mark.macos
@pytest.mark.sbx_mac
@needs_seatbelt
async def test_the_line_is_there_when_the_refusal_was_thrown_away_and_only_then(home):
    (home / ".Trash" / "big.bin").write_bytes(b"x" * 4096)
    run = lambda command, **kw: terminal_exec.run(command, cwd=home / "Projects/app", sandbox=True, offline=True, **kw)  # noqa: E731
    quiet = await run("cd ~ && ls .Trash 2>/dev/null")
    assert quiet["stdout"] == "" and quiet["left_out"] == HIDDEN and "note" not in quiet
    ended_well = await run("ls ~/.Trash 2>/dev/null; echo done")
    assert ended_well["ok"] and ended_well["left_out"] == HIDDEN
    shown = await run("ls ~/.Trash")
    assert "the Trash" in shown["note"] and "left_out" not in shown             # its own note says it already
    assert "left_out" not in await run("ls ~/Projects")
    outside = await terminal_exec.run("ls ~/.Trash", cwd=home / "Projects/app", sandbox=False)
    assert "left_out" not in outside


@pytest.mark.macos
@pytest.mark.sbx_mac
@needs_seatbelt
async def test_a_folder_opened_by_a_click_has_no_line(home):
    mail = home / "Library/Mail"
    (mail / "a.txt").write_text("letter")
    kw = {"cwd": home / "Projects/app", "sandbox": True, "offline": True}
    closed = await terminal_exec.run("cat ~/Library/Mail/a.txt 2>/dev/null", **kw)
    assert closed["stdout"] == "" and APPS in closed["left_out"]
    opened = await terminal_exec.run("cat ~/Library/Mail/a.txt 2>/dev/null", **kw, open_once=mail)
    assert opened["stdout"] == "letter" and "left_out" not in opened


@pytest.mark.macos
@pytest.mark.sbx_mac
@needs_seatbelt
async def test_a_work_folder_inside_a_closed_one_has_no_line(home):
    kw = {"cwd": home / "Documents/notes", "sandbox": True, "offline": True, "closed": [home / "Documents"]}
    assert "left_out" not in await terminal_exec.run("ls . 2>/dev/null", **kw)
    assert SETTINGS in (await terminal_exec.run("ls .. 2>/dev/null", **kw))["left_out"]


@pytest.mark.macos
@pytest.mark.sbx_mac
@needs_seatbelt
async def test_a_command_started_in_the_background_says_it_in_both_places(wired, home):  # noqa: F811
    out = await _run({"command": "sleep 1; ls ~/.Trash 2>/dev/null", "run_in_background": True})
    task = await _ended(out["background_task"], within=15)
    assert background_tasks.read(task)["left_out"] == HIDDEN
    assert HIDDEN in wired["posted"][0][1] and background_tasks.get(task.id, CONV) is task
