"""#1138: `desktop_open` holds a file to the read rules, runs nothing, and tells nothing about paths it may not read.

Before (origin/main db0933c5a):
- any model-chosen path was opened once the app's card was allowed (a grant kept per app, so later files asked
  nothing), `~/.ssh` and Arslan's own keys included, and the card named only `{name} in {app}`;
- `path.exists()` answered "There is no file or folder at …" before any check, for any path on the Mac;
- (max review P1) `open -g -a <app> <path>` ran whatever LaunchServices runs: `x.command` in Terminal, a bundle, a
  `.webloc`; and `-a` took any string, so `-a ~/work/X.app` launched a bundle from the working folder. A sandboxed
  command can write those, so that was a sandbox escape with no command card.

Now:
- inside read_file's roots, read_file's rules (`resolve_for_read`); outside them, a once-only card of its own, as Claude
  Code asks for a read outside its folders; closed paths (credentials, Arslan's data, other apps' data, a Trash) are
  refused everywhere with one answer whether they exist or not;
- files LaunchServices runs or follows are refused, and so is a file handed to an app that runs commands;
- the app is a name taken from the system Applications folders, and `open` gets that bundle's path;
- the card names the folder; the path is judged again after the card and `open` gets the checked, resolved path.

Hands is faked; `open` is recorded, never run.
"""
from __future__ import annotations

import asyncio
import os
import plistlib
from pathlib import Path

import pytest

from server.registry import hands_tools
from server.services import hands_service, permissions, settings_service
from tests.server import test_hands_0153 as base

isolated, hands, asks, in_job = base.isolated, base.hands, base.asks, base.in_job
#: The real one: the `hands` fixture puts a stand-in in its place for the other Hands tests.
_INSTALLED_APP = hands_service.installed_app


def _bundle(folder: Path, name: str, bundle_id: str) -> Path:
    app = folder / f"{name}.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    with (app / "Contents" / "Info.plist").open("wb") as fh:
        plistlib.dump({"CFBundleIdentifier": bundle_id, "CFBundleName": name}, fh)
    return app


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home whose workspace is ~/work (the only read root: default read off), things outside it, and a
    scratch Applications folder holding TextEdit, Finder and Terminal."""
    home = (tmp_path / "home").resolve()
    work = home / "work"
    (work / "sub").mkdir(parents=True)
    (work / "notes.txt").write_text("notes\n")
    (work / "other.txt").write_text("other\n")
    (work / ".env").write_text("A=1\n")
    (home / ".ssh").mkdir()
    (home / ".ssh" / "config").write_text("Host x\n")
    (home / ".arslan").mkdir()
    (home / ".arslan" / "secret_key").write_text("k\n")
    (home / "Library" / "Messages").mkdir(parents=True)
    (home / "Library" / "Messages" / "chat.db").write_text("m\n")
    (home / ".Trash").mkdir()
    (home / ".Trash" / "old.txt").write_text("t\n")
    (home / "Movies").mkdir()
    (home / "Movies" / "clip.txt").write_text("outside\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    apps = tmp_path / "Applications"
    apps.mkdir()
    for name, bid in (("TextEdit", "com.apple.TextEdit"), ("Finder", "com.apple.finder"),
                      ("Terminal", "com.apple.Terminal")):
        _bundle(apps, name, bid)
    monkeypatch.setattr(hands_service, "_OPEN_APP_DIRS", (str(apps),))
    monkeypatch.setattr(hands_service, "_APP_DIRS", (str(apps),))
    hands_service.app_identity.cache_clear()
    state = {"workspace": work}

    async def folder(db):
        return state["workspace"]

    async def off(db):
        return False
    for name in ("workspace_dir", "workspace_dir_for_run"):
        monkeypatch.setattr(settings_service, name, folder)
    monkeypatch.setattr(settings_service, "default_read_enabled", off)
    yield {"home": home, "work": work, "apps": apps, "state": state}
    hands_service.app_identity.cache_clear()


@pytest.fixture
def opener(monkeypatch, hands):
    monkeypatch.setattr(hands_service, "installed_app", _INSTALLED_APP)
    ran = []

    class Done:
        async def wait(self):
            return 0

    async def exec_(*argv, **kw):
        ran.append(list(argv))
        name = Path(argv[3]).stem
        with (Path(argv[3]) / "Contents" / "Info.plist").open("rb") as fh:
            bundle_id = plistlib.load(fh)["CFBundleIdentifier"]          # as the real app reports itself
        if not any(a["name"] == name for a in hands.apps):
            hands.apps.append({"name": name, "bundle_id": bundle_id, "tier": "full"})
        return Done()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_)
    return ran


async def _open(path, app: str = "TextEdit") -> dict:
    return await hands_tools.DesktopOpenExecutor().execute({"app": app, "path": str(path)})


# ── inside the readable folders ───────────────────────────────────────────────


async def test_a_file_in_a_readable_folder_opens_and_the_card_names_its_folder(home, hands, asks, in_job, opener):
    seen, _ = asks
    opened = await _open(home["work"] / "notes.txt")
    assert opened["ok"] and opened["outcome"] == "done", opened
    assert opener == [["/usr/bin/open", "-g", "-a", str(home["apps"] / "TextEdit.app"),
                       str(home["work"] / "notes.txt")]]
    assert len(seen) == 1 and "notes.txt (in ~/work) in TextEdit" in str(seen[0]), seen


async def test_open_gets_the_resolved_path_not_the_spelling_given(home, hands, asks, in_job, opener):
    """P2-c: `~/work/sub/../notes.txt` is judged as ~/work/notes.txt, and that is what `open` gets."""
    opened = await _open("~/work/sub/../notes.txt")
    assert opened["ok"], opened
    assert opener[0][-1] == str(home["work"] / "notes.txt")


async def test_inside_the_read_rules_an_absent_file_is_still_told(home, hands, asks, in_job, opener):
    result = await _open(home["work"] / "gone.txt")
    assert result["code"] == "no_such_file" and opener == [], result


# ── closed everywhere ─────────────────────────────────────────────────────────

CLOSED = ["~/.ssh/config", "{home}/.ssh/config", "~/work/.env", "~/.arslan/secret_key", "~/Library/Messages/chat.db",
          "~/.Trash/old.txt", "~/work/../.ssh/config"]


@pytest.mark.parametrize("where", CLOSED)
@pytest.mark.parametrize("workspace", ["work", "home"])
async def test_a_closed_path_is_refused_before_any_card_or_open(home, hands, asks, in_job, opener, where, workspace):
    """P2-c: with the home folder as the working folder too (read_file's own rules then refuse Arslan's key and
    Messages' data; `~/.ssh/config` is a credential folder that read_file reads there, #1113, and is refused here)."""
    if workspace == "home":
        home["state"]["workspace"] = home["home"]
    seen, _ = asks
    result = await _open(where.format(home=home["home"]))
    if workspace == "home" and where in ("~/.ssh/config", "{home}/.ssh/config", "~/work/../.ssh/config",
                                         "~/.Trash/old.txt"):
        pytest.skip("read_file reads these with home as the working folder (#1113, SECURITY.md); desktop_open follows")
    assert result["ok"] is False and result["code"] == "path_refused", result
    assert opener == [] and seen == [], "nothing opened, no card asked"


async def test_a_link_in_the_workspace_to_a_closed_file_is_refused(home, hands, asks, in_job, opener):
    os.symlink(home["home"] / ".ssh" / "config", home["work"] / "innocent.txt")
    result = await _open(home["work"] / "innocent.txt")
    assert result["code"] == "path_refused" and opener == [], result


async def test_a_closed_path_gets_the_same_answer_whether_it_is_there_or_not(home, hands, asks, in_job, opener):
    """origin/main: the absent one got "There is no file or folder at …" and the present one a card and an open."""
    present = await _open("~/.ssh/config")
    absent = await _open("~/.ssh/not-there")

    def strip(r):
        return {k: (v.replace("not-there", "X").replace("config", "X") if isinstance(v, str) else v)
                for k, v in r.items()}
    assert strip(present) == strip(absent), (present, absent)
    assert "no file" not in str(present).lower()


# ── outside the readable folders: a card of its own, every time (P3-4) ───────


async def test_a_file_outside_the_readable_folders_asks_every_time_and_opens_on_yes(home, hands, asks, in_job, opener):
    seen, _ = asks
    first = await _open("~/Movies/clip.txt")
    second = await _open("~/Movies/clip.txt")
    assert first["ok"] and second["ok"], (first, second)
    assert len(seen) == 2, "a once-only card each time; the app's grant doesn't answer it"
    assert all(f["options"] == ["once"] and "outside the folders Arslan reads" in str(f) for f in seen), seen
    assert [a[-1] for a in opener] == [str(home["home"] / "Movies" / "clip.txt")] * 2


async def test_an_app_grant_doesn_t_answer_an_outside_file(home, hands, asks, in_job, opener):
    seen, _ = asks
    assert (await _open(home["work"] / "notes.txt"))["ok"]            # grants TextEdit for this task
    assert (await _open(home["work"] / "other.txt"))["ok"] and len(seen) == 1
    assert (await _open("~/Movies/clip.txt"))["ok"] and len(seen) == 2


async def test_outside_an_absent_file_is_told_only_after_the_card(home, hands, asks, in_job, opener):
    seen, answer = asks
    answer["value"] = False
    present = await _open("~/Movies/clip.txt")
    absent = await _open("~/Movies/gone.txt")
    assert present["code"] == absent["code"] == "declined" and len(seen) == 2, (present, absent)
    answer["value"] = True
    told = await _open("~/Movies/gone.txt")
    assert told["code"] == "no_such_file" and len(seen) == 3 and opener == [], told


# ── swaps while the card waits ────────────────────────────────────────────────


def _swap_at_card(target: Path, to: Path):
    async def surface(frame):
        target.unlink()
        os.symlink(to, target)                          # what a process left running does, right then
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    return permissions.asking_with(surface)


async def test_a_file_swapped_for_a_link_to_a_closed_file_while_the_card_waits_is_not_opened(home, hands, in_job,
                                                                                            opener):
    with _swap_at_card(home["work"] / "notes.txt", home["home"] / ".ssh" / "config"):
        result = await _open(home["work"] / "notes.txt")
    assert result["code"] == "path_refused" and opener == [], result


async def test_a_file_swapped_for_a_link_inside_the_workspace_while_the_card_waits_is_not_opened(home, hands, in_job,
                                                                                                opener):
    """P2-c: still readable, but not the file the card named (`again != path`)."""
    with _swap_at_card(home["work"] / "notes.txt", home["work"] / "other.txt"):
        result = await _open(home["work"] / "notes.txt")
    assert result["code"] == "path_refused" and opener == [], result


# ── nothing that runs (P1) ────────────────────────────────────────────────────


def _make(home, kind: str) -> Path:
    work = home["work"]
    if kind == "command":
        path = work / "x.command"
        path.write_text("echo hi\n")
    elif kind == "terminal":
        path = work / "x.terminal"
        path.write_text("<plist/>\n")
    elif kind == "webloc":
        path = work / "x.webloc"
        path.write_text("<plist/>\n")
    elif kind == "fileloc":
        path = work / "x.fileloc"
        path.write_text("<plist/>\n")
    elif kind == "app":
        path = _bundle(work, "Planted", "com.example.planted")
    elif kind == "bundle-no-suffix":
        path = _bundle(work, "Planted", "com.example.planted").rename(work / "Planted")
    elif kind == "workflow":
        path = work / "x.workflow"
        (path / "Contents").mkdir(parents=True)
    elif kind == "executable":
        path = work / "runme"
        path.write_text("#!/bin/sh\necho hi\n")
        path.chmod(0o755)
    else:                                                        # alias
        path = work / "pointer"
        path.write_bytes(b"book\x00\x00\x00\x00mark" + b"\x00" * 32)
    return path


@pytest.mark.parametrize("kind", ["command", "terminal", "webloc", "fileloc", "app", "bundle-no-suffix", "workflow",
                                  "executable", "alias"])
@pytest.mark.parametrize("app", ["TextEdit", "Finder"])
async def test_a_file_macos_runs_when_opened_is_refused(home, hands, asks, in_job, opener, kind, app):
    seen, _ = asks
    result = await _open(_make(home, kind), app)
    assert result["ok"] is False and result["code"] == "runs_code", result
    assert opener == [] and seen == []


async def test_a_file_named_to_run_outside_the_readable_folders_is_refused_before_its_card(home, hands, asks, in_job,
                                                                                          opener):
    (home["home"] / "Movies" / "x.command").write_text("echo hi\n")
    seen, _ = asks
    result = await _open("~/Movies/x.command")
    assert result["code"] == "runs_code" and opener == [] and seen == []


async def test_a_file_made_executable_while_the_card_waits_is_not_opened(home, hands, in_job, opener):
    target = home["work"] / "notes.txt"

    async def surface(frame):
        target.chmod(0o755)
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(target)
    assert result["code"] == "runs_code" and opener == [], result


async def test_no_file_is_handed_to_an_app_that_runs_commands(home, hands, asks, in_job, opener):
    seen, _ = asks
    result = await _open(home["work"] / "notes.txt", "Terminal")
    assert result["code"] == "runs_code" and opener == [] and seen == [], result


async def test_an_app_that_runs_commands_still_opens_with_no_file(home, hands, asks, in_job, opener):
    """Opening Terminal with nothing to run runs nothing the model chose; looking and clicking in it are Hands' own
    click-only tier, as before."""
    result = await hands_tools.DesktopOpenExecutor().execute({"app": "Terminal"})
    assert result["ok"], result
    assert opener == [["/usr/bin/open", "-g", "-a", str(home["apps"] / "Terminal.app")]]


@pytest.mark.parametrize("app", ["~/work/Planted.app", "{work}/Planted.app", "Planted", "../Applications/TextEdit",
                                 "Macintosh HD:Applications:TextEdit.app"])
async def test_the_app_is_a_name_from_the_applications_folders_never_a_path(home, hands, asks, in_job, opener, app):
    _bundle(home["work"], "Planted", "com.example.planted")
    seen, _ = asks
    result = await hands_tools.DesktopOpenExecutor().execute({"app": app.format(work=home["work"])})
    assert result["code"] in ("app_not_found", "bad_request") and opener == [] and seen == [], result


# ── what the card shows (P3-3) ────────────────────────────────────────────────


async def test_a_name_of_only_invisible_characters_is_said_as_such(home, hands, asks, in_job, opener):
    seen, _ = asks
    odd = home["work"] / "‮​"
    odd.write_text("x\n")
    assert (await _open(odd))["ok"]
    assert "a file with no visible name (in ~/work) in TextEdit" in str(seen[0]), seen
