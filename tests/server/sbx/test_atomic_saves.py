"""v0.1.68: a program that saves a file atomically through Apple's Foundation saves inside the commands sandbox.

Foundation makes the new version in `TemporaryItems` in the per-user temp folder, which a command can't write, and
gives up there (error 513) while it can see that folder. `command_sandbox.commands_profile` keeps the folder out of its
sight, so it uses a folder of its own beside the file. The macOS cases run `textutil`, which is on every Mac, through the
product's own runner; TMPDIR points elsewhere, as Arslan's own does, so a rule read from TMPDIR misses the folder.
"""
import os
import secrets
import sys
import tempfile
from pathlib import Path

import pytest

from server import config
from server.services import checkpoints, command_sandbox, task_validation, terminal_exec
from server.services.sandbox_profile import literal

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                           reason="seatbelt is macOS-only")
#: `_CS_DARWIN_USER_TEMP_DIR` in <unistd.h>.
USER_TEMP = 65537
SAVE = "/usr/bin/textutil -convert rtf t.txt"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The commands' working folder, with TMPDIR (and so every root of Arslan's) somewhere other than the per-user
    temp folder's top."""
    temp = tmp_path / "elsewhere"
    temp.mkdir()
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    work = tmp_path / "project" / "work"
    work.mkdir(parents=True)
    (work / "t.txt").write_text("hello\n")
    return work


@pytest.fixture
def items():
    """The real `TemporaryItems`, made as macOS makes it when it isn't there yet (a new Mac, a CI runner): with no such
    folder the save passes with or without the rule, and these tests would show nothing."""
    path = Path(os.path.realpath(os.confstr(USER_TEMP))) / "TemporaryItems"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


# ── the save, under the real seatbelt ───────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@macos
@pytest.mark.parametrize("kind", ["online", "offline", "sub-session", "git-config"])
async def test_an_atomic_save_passes_and_leaves_nothing_beside_the_file(folder, items, kind):
    options = {"online": {}, "offline": {"offline": True}, "sub-session": {"walk_root": folder.parent.resolve()},
               "git-config": {"git_config": True}}[kind]
    result = await terminal_exec.run(SAVE, cwd=folder, sandbox=True, **options)
    assert result["sandbox"] == "workspace" and result["ok"], result
    assert sorted(os.listdir(folder)) == ["t.rtf", "t.txt"]
    first = (folder / "t.rtf").read_bytes()
    assert b"hello" in first
    (folder / "t.txt").write_text("again\n")                     # and over a file that is there
    result = await terminal_exec.run(SAVE, cwd=folder, sandbox=True, **options)
    assert result["ok"], result
    assert sorted(os.listdir(folder)) == ["t.rtf", "t.txt"] and b"again" in (folder / "t.rtf").read_bytes()


@pytest.mark.macos
@macos
async def test_a_plan_mode_command_saves_in_its_temp_folder(folder, items):
    result = await terminal_exec.run(f'{SAVE} -output "$TMPDIR/t.rtf" && ls -A "$TMPDIR"', cwd=folder, sandbox=True,
                                     offline=True, read_only=True)
    assert result["ok"] and result["stdout"].split() == ["t.rtf"], result
    assert os.listdir(folder) == ["t.txt"]


@pytest.mark.macos
@macos
async def test_the_folder_is_out_of_sight_and_a_path_in_it_still_opens(folder, items):
    """The rule is on the folder itself. What another program left in it (a screenshot dragged from its thumbnail) is
    still read by its path, as before."""
    item = items / f"NSIRD_arslan-test_{secrets.token_hex(4)}"
    item.mkdir()
    shot = item / "Shot 1.txt"
    try:
        shot.write_text("the shot\n")
        result = await terminal_exec.run(f"cat '{shot}' && cp '{shot}' copy.txt; stat '{items}' || echo unseen; "
                                         f"ls '{items}' || echo unlisted; touch '{item}/new' || echo unwritten",
                                         cwd=folder, sandbox=True)
        assert result["stdout"].split() == ["the", "shot", "unseen", "unlisted", "unwritten"], result
        assert (folder / "copy.txt").read_text() == "the shot\n" and os.listdir(item) == ["Shot 1.txt"]
    finally:
        shot.unlink(missing_ok=True)
        item.rmdir()


# ── what Arslan lists after a save ──────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def undo(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "data_dir", lambda: data)
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    checkpoints._reset_for_tests()
    yield
    checkpoints._reset_for_tests()


@pytest.mark.macos
@macos
async def test_a_save_puts_only_its_file_in_the_turns_changes(folder, items, undo):
    await checkpoints.ensure(7, [folder])
    result = await terminal_exec.run(SAVE, cwd=folder, sandbox=True)
    assert result["ok"], result
    await checkpoints.finish(7)
    assert [(p["path"], p["kind"]) for p in checkpoints.changes(7, 0)["paths"]] == [("t.rtf", "made")]
    [root] = checkpoints.manifest(7)["roots"]
    assert root["folders_made"] == [] and list(root["finished"]) == ["t.rtf"]
    assert task_validation._changed_files(folder, None) == 2                      # t.txt and t.rtf
    await checkpoints.restore_files(7, every=True)
    assert sorted(os.listdir(folder)) == ["t.rtf", "t.txt"]                       # a command's new file stays


async def test_what_a_killed_save_left_is_listed_and_stays(folder, undo):
    """A save killed halfway leaves Foundation's folder beside the file, with what was written of the new version
    (measured on macOS 27.2.1; its random name can't be the command's). Arslan shows it, since it is there, and an
    undo leaves it, as every new file its own tools didn't make."""
    await checkpoints.ensure(8, [folder])
    left = folder / "t.rtf.sb-c302f5a0-hAzouc"
    left.mkdir(mode=0o700)
    (left / "t.rtf").write_text("half")
    await checkpoints.finish(8)
    [row] = checkpoints.changes(8, 0)["paths"]
    assert (row["path"], row["kind"], row["group"]) == (f"{left.name}/t.rtf", "made", "new")
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(8, add=[(str(folder), row["path"])])
    await checkpoints.restore_files(8)
    assert (left / "t.rtf").read_text() == "half"


# ── the rule itself (no seatbelt needed: every CI job) ──────────────────────────────────────────────────────────

@pytest.fixture
def user_temp(tmp_path, monkeypatch):
    """A stand-in for the folder `confstr` names, with characters SBPL needs escaped or left as they are."""
    path = tmp_path / 'T "é'
    path.mkdir()
    real = os.confstr
    monkeypatch.setattr(os, "confstr", lambda name: f"{path}/" if name == USER_TEMP else real(name))
    return path.resolve()


@pytest.mark.parametrize("options", [{}, {"offline": True}, {"read_only": True, "offline": True}, {"shared_tmp": True},
                                     {"proxy_port": 49151, "bound_ports": [], "system_proxies": []},
                                     {"unread": True}, {"git_config_ok": True}],
                         ids=["plain", "offline", "plan", "run_command", "online", "unread", "git-config"])
def test_every_commands_profile_refuses_the_folder_after_its_allows(folder, user_temp, tmp_path, options):
    text = command_sandbox.commands_profile(folder, temp=tmp_path / "run", readable=[user_temp], **options)
    rule = f"(deny file-read* file-read-metadata {literal(user_temp / 'TemporaryItems')})"
    lines = text.splitlines()
    assert '\\"é/TemporaryItems"' in rule and lines.count(rule) == 1
    after = lines[lines.index(rule):]
    assert not [line for line in after if line.startswith("(allow")]


def test_a_verify_runs_profile_has_the_rule(folder, user_temp, tmp_path):
    area = tmp_path.resolve() / "area"
    text = command_sandbox.commands_profile(area / "copy", temp=area / "tmp", cache=area / "cache", private=area)
    assert literal(user_temp / "TemporaryItems") in text


def test_a_plugin_hooks_profile_has_the_rule(folder, user_temp, tmp_path):
    root = tmp_path.resolve() / "plugins"
    (root / "one").mkdir(parents=True)
    text = command_sandbox.commands_profile(folder, temp=tmp_path / "run", offline=True, plugin_folder=root,
                                            plugin_read=root / "one")
    assert literal(user_temp / "TemporaryItems") in text


@pytest.mark.parametrize("answer", [None, "", OSError(22, "Invalid argument"), ValueError("unrecognized")])
def test_with_no_per_user_temp_folder_there_is_no_rule_and_a_profile(folder, tmp_path, monkeypatch, answer):
    def confstr(name):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(os, "confstr", confstr)
    assert command_sandbox._temporary_items() is None
    assert "TemporaryItems" not in command_sandbox.commands_profile(folder, temp=tmp_path / "run")
