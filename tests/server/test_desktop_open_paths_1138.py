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

Redesign after max round 2 (3eaa0cb52), on allow-lists rather than lists of what runs: `app="Finder"` handed a file to
its default app, so `.term`, `.jar` or a `notes.txt` with an OpenWith attribute ran in Terminal or Java; and the alias
check read a FIFO on the event loop. Now:
- the file is a regular, non-executable file of a plain document or media type (`_OPENABLE`), checked off the event
  loop through a descriptor opened with no link and non-blocking; anything else is refused;
- the app is taken by location only from /Applications(/Utilities) and /System/Applications(/Utilities) (a link only
  when it resolves under /System, as Safari's does), never CoreServices (Finder, JavaLauncher), never ~/Applications,
  never an app that runs commands, and `open` always gets `-a <bundle>`.

Hands is faked; `open` is recorded, never run.
"""
from __future__ import annotations

import asyncio
import errno
import os
import shutil
import plistlib
import sys
import threading
from pathlib import Path

import pytest

from server.registry import hands_tools
from server.services import hands_service, permissions, settings_service
from tests.server import test_hands_0153 as base

isolated, hands, asks, in_job = base.isolated, base.hands, base.asks, base.in_job
#: The real one: the `hands` fixture puts a stand-in in its place for the other Hands tests.
_INSTALLED_APP = hands_service.installed_app
_REAL_APP_INFO = hands_service.app_info
#: The working folder each recorded `open` was started in (the `opener` fixture).
_CWDS: list = []


def _bundle(folder: Path, name: str, bundle_id: str, types: list[dict] | None = None) -> Path:
    app = folder / f"{name}.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    info = {"CFBundleIdentifier": bundle_id, "CFBundleName": name}
    if types is not None:
        info["CFBundleDocumentTypes"] = types
    with (app / "Contents" / "Info.plist").open("wb") as fh:
        plistlib.dump(info, fh)
    return app


#: What the stand-in apps claim, in the forms real apps use (by UTI, and by extension).
TEXT_TYPES = [{"LSItemContentTypes": ["public.plain-text", "public.rtf", "net.daringfireball.markdown",
                                      "public.comma-separated-values-text"]}]
VIEWER_TYPES = [{"LSItemContentTypes": ["com.adobe.pdf", "public.image"]}]
PLAYER_TYPES = [{"LSItemContentTypes": ["public.movie", "public.audio"]}]
OFFICE_TYPES = [{"CFBundleTypeExtensions": ["docx", "xlsx", "pptx", "pages", "numbers"]}]


@pytest.fixture
def home(tmp_path, monkeypatch, hands):
    """A scratch home whose workspace is ~/work (the only read root: default read off), things outside it, and a
    scratch Applications folder holding TextEdit, Finder and Terminal."""
    home = (tmp_path / "home").resolve()
    work = home / "work"
    (work / "sub").mkdir(parents=True)
    (work / "notes.txt").write_text("notes\n")
    (work / "other.txt").write_text("other\n")
    (work / ".env").write_text("A=1\n")
    (work / ".env.production").write_text("A=2\n")
    (home / ".aws").mkdir()
    (home / ".aws" / "credentials").write_text("[default]\n")
    (home / ".netrc").write_text("machine x\n")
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
    for name, bid, types in (("TextEdit", "com.apple.TextEdit", TEXT_TYPES),
                             ("Terminal", "com.apple.Terminal", [{"CFBundleTypeExtensions": ["txt", "command"]}]),
                             ("Preview", "com.apple.Preview", VIEWER_TYPES),
                             ("QuickTime Player", "com.apple.QuickTimePlayerX", PLAYER_TYPES),
                             ("Office", "com.example.office", OFFICE_TYPES + [{"LSItemContentTypes": [
                                 "com.microsoft.word.doc"]}]),
                             ("Browser", "com.example.browser", [{"LSItemContentTypes": ["public.html",
                                                                                         "public.svg-image"]},
                                                                 {"CFBundleTypeExtensions": ["webloc", "url"]}]),
                             ("Coder", "com.example.coder", [{"CFBundleTypeExtensions": ["code-workspace"]}]),
                             # XQuartz's open-file handler runs `<login shell> -c <path>` (#1320 redesign review)
                             ("XQuartz", "org.xquartz.X11", [{"CFBundleTypeExtensions": ["txt", "*"]}]),
                             ("Cursor", "com.example.not-cursors-id", TEXT_TYPES),
                             ("Wildcard", "com.example.wildcard", [{"CFBundleTypeExtensions": ["*"],
                                                                     "LSItemContentTypes": ["public.data"]}]),
                             ("NoTypes", "com.example.notypes", None)):
        _bundle(apps, name, bid, types)
    # A file name the list knows, a plist name it doesn't (as "Visual Studio Code.app" calls itself "Code").
    hyper = _bundle(apps, "Hyper", "com.example.not-hypers-id", TEXT_TYPES)
    with (hyper / "Contents" / "Info.plist").open("wb") as fh:
        plistlib.dump({"CFBundleIdentifier": "com.example.not-hypers-id", "CFBundleName": "Terminal Deluxe",
                       "CFBundleDocumentTypes": TEXT_TYPES}, fh)
    (apps / "Broken.app" / "Contents").mkdir(parents=True)
    (apps / "Broken.app" / "Contents" / "Info.plist").write_text("not a plist")
    core = tmp_path / "CoreServices"                    # where Finder and JavaLauncher live: never opened with
    core.mkdir()
    for name, bid in (("Finder", "com.apple.finder"), ("JavaLauncher", "com.apple.JavaLauncher"),
                      ("Installer", "com.apple.installer"), ("Archive Utility", "com.apple.archiveutility"),
                      ("CalendarFileHandler", "com.apple.CalendarFileHandler")):
        _bundle(core, name, bid)
    for name, bid in (("Automator", "com.apple.Automator"), ("Script Editor", "com.apple.ScriptEditor2"),
                      ("iTerm", "com.googlecode.iterm2"), ("Python Launcher", "org.python.PythonLauncher"),
                      ("Visual Studio Code", "com.microsoft.VSCode")):
        _bundle(apps, name, bid, TEXT_TYPES)
    monkeypatch.setattr(hands_service, "_OPEN_APP_DIRS", (str(apps),))
    monkeypatch.setattr(hands_service, "_APP_DIRS", (str(apps), str(core)))
    monkeypatch.setattr(hands_service, "_NESTED_ROOTS", (str(apps),))
    monkeypatch.setattr(hands_service, "_SYSTEM_ROOTS", (f"{os.path.realpath(core)}/",))   # stands in for /System/
    hands_service.app_identity.cache_clear()
    # What LaunchServices would open each file with (`hands_service.default_handler`), stood in: a benign app.
    state = {"workspace": work, "handler": apps / "TextEdit.app"}
    monkeypatch.setattr(hands_service, "default_handler", lambda path: state["handler"])
    monkeypatch.setattr(hands_service, "app_info", _REAL_APP_INFO)       # the `hands` fixture stands plists in
    monkeypatch.setattr(hands_service, "display_name", lambda bundle: None)

    async def folder(db):
        return state["workspace"]

    async def off(db):
        return False
    for name in ("workspace_dir", "workspace_dir_for_run"):
        monkeypatch.setattr(settings_service, name, folder)
    monkeypatch.setattr(settings_service, "default_read_enabled", off)
    yield {"home": home, "work": work, "apps": apps, "core": core, "state": state}
    hands_service.app_identity.cache_clear()


@pytest.fixture
def opener(monkeypatch, hands):
    monkeypatch.setattr(hands_service, "installed_app", _INSTALLED_APP)
    ran = []
    _CWDS.clear()

    class Done:
        async def wait(self):
            return 0

    async def exec_(*argv, **kw):
        ran.append(list(argv))
        _CWDS.append(kw.get("cwd"))
        if argv[2] == "-R":                                              # Finder showing a folder
            return Done()
        name = Path(argv[3]).stem
        try:
            with (Path(argv[3]) / "Contents" / "Info.plist").open("rb") as fh:
                bundle_id = plistlib.load(fh)["CFBundleIdentifier"]      # as the real app reports itself
        except (OSError, plistlib.InvalidFileException, KeyError):
            bundle_id = "com.example.unreadable"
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
          "~/.Trash/old.txt", "~/work/../.ssh/config", "~/work/.env.production", "~/.aws/credentials", "~/.netrc"]


@pytest.mark.parametrize("where", CLOSED)
@pytest.mark.parametrize("workspace", ["work", "home"])
async def test_a_closed_path_is_refused_before_any_card_or_open(home, hands, asks, in_job, opener, where, workspace):
    """P2-c: with the home folder as the working folder too (read_file's own rules then refuse Arslan's key and
    Messages' data). The cloud audit of cc1d1311: since #1322 read_file gives a project's `.env`/`.env.*` and the
    user's credential files (`~/.ssh/config`, `~/.aws/credentials`, `~/.netrc`) only as their masked view, without
    refusing; desktop_open would show them whole, so it refuses them (`file_tools._hidden`, read_file's own test)."""
    if workspace == "home":
        home["state"]["workspace"] = home["home"]
    seen, _ = asks
    result = await _open(where.format(home=home["home"]))
    if workspace == "home" and where == "~/.Trash/old.txt":
        pytest.skip("read_file reads the Trash with home as the working folder (SECURITY.md); desktop_open follows")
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


@pytest.mark.parametrize("kind", ["folder.pdf", "run.pdf", "gone.pdf"])
async def test_outside_nothing_on_disk_is_looked_at_before_the_card(home, hands, asks, in_job, opener, kind):
    """Round 2's surviving mutation (looking at the disk before the card for an outside path): a folder, an
    executable and an absent file of a plain type's name all get the card, and the same "declined"."""
    movies = home["home"] / "Movies"
    if kind == "folder.pdf":
        (movies / kind).mkdir()
    elif kind == "run.pdf":
        (movies / kind).write_text("x")
        (movies / kind).chmod(0o755)
    seen, answer = asks
    answer["value"] = False
    result = await _open(f"~/Movies/{kind}", "Preview")
    assert result["code"] == "declined" and len(seen) == 1 and opener == [], result


@pytest.fixture
def disks(tmp_path, monkeypatch):
    """A stand-in for `/Volumes`: a disk this process can't search, and one whose `.Trashes` is a link to itself."""
    from server.services import sandbox_profile
    volumes = (tmp_path / "Volumes").resolve()
    (volumes / "Locked").mkdir(parents=True)
    (volumes / "Loop").mkdir()
    (volumes / "Loop" / ".Trashes").symlink_to(volumes / "Loop" / ".Trashes")
    (volumes / "Locked" / "a.txt").write_text("x")
    (volumes / "Locked").chmod(0)
    if os.access(volumes / "Locked", os.X_OK):
        (volumes / "Locked").chmod(0o755)
        pytest.skip("this user can search any folder")
    monkeypatch.setattr(sandbox_profile, "VOLUMES", volumes)
    yield volumes
    (volumes / "Locked").chmod(0o755)


async def test_a_disk_that_can_t_be_looked_at_doesn_t_stop_other_files(home, hands, asks, in_job, opener, disks):
    """#1373's max review, P2-2: every disk's Trash is listed now, and one that can't be checked raised out of the
    call, so one such disk refused every file outside the readable folders."""
    seen, _ = asks
    result = await _open("~/Movies/clip.txt")
    assert result["ok"] and len(seen) == 1 and len(opener) == 1, result


@pytest.mark.parametrize("where", ["Locked/a.txt", "Locked/.Trashes/501/a.txt"])
async def test_a_file_that_can_t_be_checked_is_refused_with_the_one_answer(home, hands, asks, in_job, opener, disks,
                                                                           where):
    """CONTROL: a path on such a disk, or in its Trash, is refused before any card."""
    seen, _ = asks
    result = await _open(disks / where)
    assert result["code"] == "path_refused" and seen == [] and opener == [], result


@pytest.mark.parametrize("error", [None, errno.EIO])
async def test_a_disk_s_trash_that_is_a_link_closes_the_folder_it_names(home, hands, asks, in_job, opener, tmp_path,
                                                                        monkeypatch, error):
    """A `.Trashes` that is a link to another folder closes that folder, compared by where it is: its files' paths don't
    say `.Trashes`. One that answers with an I/O error can't be compared, so the file is refused all the same."""
    from server.services import sandbox_profile
    disk = (tmp_path / "Volumes").resolve() / "Disk"
    disk.mkdir(parents=True)
    monkeypatch.setattr(sandbox_profile, "VOLUMES", disk.parent)
    assert (await _open("~/Movies/clip.txt"))["ok"] and len(opener) == 1                             # CONTROL
    (disk / ".Trashes").symlink_to(home["home"] / "Movies")
    real = os.stat

    def stat(path, *args, **kw):
        if error and not isinstance(path, int) and os.fspath(path) == str(disk / ".Trashes"):
            raise OSError(error, os.strerror(error), str(path))
        return real(path, *args, **kw)
    monkeypatch.setattr(os, "stat", stat)
    seen, _ = asks
    before = len(seen)
    result = await _open("~/Movies/clip.txt")
    assert result["code"] == "path_refused" and len(seen) == before and len(opener) == 1, result


async def test_a_closed_folder_that_isn_t_there_is_still_refused(home, hands, asks, in_job, opener):
    """Only a disk's `.Trashes` is left out of the comparison when it isn't there, never another closed folder."""
    shutil.rmtree(home["home"] / ".aws")
    result = await _open("~/.aws/config")
    assert result["code"] == "path_refused" and asks[0] == [] and opener == [], result


async def test_a_path_is_resolved_and_checked_off_the_event_loop(home, hands, asks, in_job, opener, monkeypatch):
    """A path may be on an external disk that stalls: resolved on the event loop, it froze the whole server."""
    from server.services import command_sandbox, workspace_paths
    on_the_loop = []
    for module, name in ((workspace_paths, "resolve_for_read"), (command_sandbox, "closed_to_reads"),
                         (workspace_paths, "_within")):
        def recorded(*args, _real=getattr(module, name), _name=name, **kw):
            on_the_loop.append((_name, threading.current_thread() is threading.main_thread()))
            return _real(*args, **kw)
        monkeypatch.setattr(module, name, recorded)
    assert (await _open("~/Movies/clip.txt"))["ok"]
    assert set(on_the_loop) == {("resolve_for_read", False), ("closed_to_reads", False), ("_within", False)}


async def test_an_outside_yes_promises_nothing_beyond_this_open(home, hands, asks, in_job, opener):
    """Round 2 P3: a once-only yes keeps no grant, so the card doesn't promise looking or acting afterwards."""
    seen, _ = asks
    assert (await _open("~/Movies/clip.txt"))["ok"]
    words = str(seen[0])
    assert "then look, click" not in words and "no grant is kept" in words, words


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


# ── only plain documents and media (redesign: an allow-list) ─────────────────

#: What LaunchServices runs or follows when it opens it, whatever app is named (round 1, and round 2: Terminal's
#: `.term`, Java's `.jar`/`.class`/`.jnlp`/`.war`, the `*loc` pointers): refused on any card, pointing to run_command.
EXECUTES = ["x.command", "x.terminal", "x.tool", "x.term", "x.jar", "x.class", "x.jnlp", "x.war",
            "x.fileloc", "x.inetloc", "x.vncloc", "x.mailloc", "x.afploc", "x.ftploc", "x.newsloc", "x.atloc",
            "x.nslloc", "x.mpkg", "x.workflow", "x.action", "x.prefPane", "x.app", "x.pkg", "x.mobileconfig",
            "x.shortcut", "x.scpt"]


@pytest.mark.parametrize("name", EXECUTES)
@pytest.mark.parametrize("app", ["TextEdit", "Anything"])
async def test_what_runs_when_opened_is_refused_before_any_card(home, hands, asks, in_job, opener, name, app):
    path = home["work"] / name
    path.write_text("x\n")
    seen, _ = asks
    result = await _open(path, app)
    assert result["ok"] is False and result["code"] == "runs_code" and "run_command" in result["error"], result
    assert opener == [] and seen == []


async def test_what_runs_is_refused_outside_too_before_its_card(home, hands, asks, in_job, opener):
    (home["home"] / "Movies" / "x.command").write_text("echo hi\n")
    seen, _ = asks
    result = await _open("~/Movies/x.command")
    assert result["code"] == "runs_code" and opener == [] and seen == []


# ── off the list: a once-only card that says so (owner 12-13) ───────────────


#: Off the allow-list, each with an app that claims it (by UTI or by extension): asked on a once-only card.
OFF_LIST = [("report.html", "Browser"), ("page.svg", "Browser"), ("old.doc", "Office"), ("data.json", "TextEdit"),
            ("tool.py", "TextEdit"), ("feed.xml", "TextEdit"), ("run.sh", "TextEdit"), ("x.code-workspace", "Coder")]


@pytest.mark.parametrize("name, app", OFF_LIST)
async def test_an_off_list_type_asks_a_once_only_card_that_says_it_can_run_code(home, hands, asks, in_job, opener,
                                                                                name, app):
    path = home["work"] / name
    path.write_text("x\n")
    seen, _ = asks
    first = await _open(path, app)
    second = await _open(path, app)
    assert first["ok"] and second["ok"], (first, second)
    assert len(seen) == 2, "once-only: no grant answers it, not even the yes just given"
    assert all(f["options"] == ["once"] and "this type can run code" in f["detail"] for f in seen), seen
    assert opener[-1] == ["/usr/bin/open", "-g", "-a", str(home["apps"] / f"{app}.app"), str(path)]


async def test_an_off_list_type_no_app_claims_still_asks_the_card(home, hands, asks, in_job, opener):
    """#1320 delta review (a): the app not listing the type sends it to the card, never to a refusal by itself."""
    seen, _ = asks
    for name in ("data.json", "x.unknownext", "noext"):
        (home["work"] / name).write_text("x\n")
        assert (await _open(home["work"] / name, "Preview"))["ok"]
    assert len(seen) == 3 and all(f["options"] == ["once"] and "doesn't list this type" in f["detail"]
                                  for f in seen), seen


async def test_a_once_only_request_is_never_answered_automatically(home, hands, asks, in_job, opener, monkeypatch):
    """Full access, grants and rules answer no once-only card (`hard_rules.never_auto`), so the off-list card always
    reaches the user."""
    from server.services import hard_rules
    asked = []
    real = permissions.decide

    async def spy(req, ctx):
        asked.append(req)
        return await real(req, ctx)
    monkeypatch.setattr(permissions, "decide", spy)
    (home["work"] / "report.html").write_text("x")
    assert (await _open(home["work"] / "report.html", "Browser"))["ok"]
    assert (await _open(home["work"] / "notes.txt"))["ok"]
    assert [r.once_only for r in asked] == [True, False]
    assert hard_rules.never_auto(asked[0]) and not hard_rules.never_auto(asked[1])


async def test_the_once_card_shows_every_name_whole(home, hands, asks, in_job, opener, monkeypatch):
    """The cloud audit of cc1d1311: the Mac card names the file, its folder and the app's path whole, with every
    warning. The phone and the island show a desktop_open card for viewing only (#1343): its frame target is the
    card's text cut at 300."""
    long = "L" * 200
    (home["home"] / "Movies" / long).mkdir()
    path = home["home"] / "Movies" / long / (long[:150] + ".html")
    path.write_text("x")
    _bundle(home["home"] / "Applications", "B" * 60, "com.example.b", [{"LSItemContentTypes": ["public.html"]}])
    seen, _ = asks
    assert (await _open(path, "B" * 60))["ok"]
    frame = seen[0]
    assert frame["target"] == frame["detail"][:300], frame
    for part in (f"the app is at ~/Applications/{'B' * 60}.app", "outside the folders Arslan reads", "can run code",
                 f"{long[:150]}.html (in ~/Movies/{long})", f"in {'B' * 60}?"):
        assert part in frame["detail"], frame["detail"]


@pytest.mark.parametrize("name, app", [
    ("a.txt", "TextEdit"), ("a.md", "TextEdit"), ("a.csv", "TextEdit"), ("a.rtf", "TextEdit"),
    ("a.pdf", "Preview"), ("a.png", "Preview"), ("a.jpg", "Preview"), ("a.heic", "Preview"),
    ("a.mp3", "QuickTime Player"), ("a.mov", "QuickTime Player"), ("a.mp4", "QuickTime Player"),
    ("a.docx", "Office"), ("a.xlsx", "Office"), ("a.pptx", "Office"), ("a.pages", "Office"), ("a.numbers", "Office")])
async def test_a_plain_document_opens_in_an_app_that_claims_its_type(home, hands, asks, in_job, opener, name, app):
    (home["work"] / name).write_bytes(b"x")
    result = await _open(home["work"] / name, app)
    assert result["ok"], result
    assert opener[-1][-1] == str(home["work"] / name)


def _odd(home, kind: str) -> Path:
    work = home["work"]
    if kind == "folder":
        path = work / "Folder.txt"
        path.mkdir()
    elif kind == "bundle":
        path = _bundle(work, "Planted", "com.example.planted").rename(work / "Planted.pdf")
    elif kind == "executable":
        path = work / "run.txt"
        path.write_text("#!/bin/sh\necho hi\n")
        path.chmod(0o744)
    else:                                                        # fifo
        path = work / "pipe.txt"
        os.mkfifo(path)
    return path


@pytest.mark.parametrize("kind", ["folder", "bundle", "executable", "fifo"])
async def test_only_a_regular_file_with_no_execute_bit_opens(home, hands, asks, in_job, opener, kind):
    """A plain type's name on something else: a folder (shown only in Finder), a bundle (LaunchServices opens a bundle
    as what it is), a file with an execute bit (opened, it runs in Terminal), a FIFO (round 2 P2: read on the event
    loop, it hung the whole server until a writer came; it is now opened non-blocking, off the loop)."""
    path = _odd(home, kind)
    seen, _ = asks
    try:
        result = await asyncio.wait_for(_open(path), 5)
    finally:
        if kind == "fifo":                                       # free a reader a mutation left waiting
            try:
                os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK))
            except OSError:
                pass
    expected = {"folder": "not_openable", "bundle": "runs_code", "executable": "runs_code", "fifo": "not_openable"}
    assert result["ok"] is False and result["code"] == expected[kind], result
    assert opener == [] and seen == []


async def test_an_alias_is_refused(home, hands, asks, in_job, opener):
    path = home["work"] / "pointer.txt"
    path.write_bytes(b"book\x00\x00\x00\x00mark" + b"\x00" * 32)
    result = await _open(path)
    assert result["code"] == "runs_code" and opener == [] and asks[0] == [], result


# ── folders: Finder shows a plain one (owner 12-13) ──────────────────────────


async def test_a_plain_folder_is_shown_in_finder_on_a_once_only_card(home, hands, asks, in_job, opener):
    seen, _ = asks
    result = await _open(home["work"] / "sub", "Finder")
    assert result["ok"], result
    assert opener == [["/usr/bin/open", "-g", "-R", str(home["work"] / "sub")]], "revealed, never opened with an app"
    assert seen[0]["options"] == ["once"] and "folder sub (in ~/work) in Finder" in seen[0]["detail"], seen


@pytest.mark.parametrize("kind", ["package", "bundle"])
async def test_a_package_or_a_bundle_is_not_a_folder(home, hands, asks, in_job, opener, kind):
    if kind == "package":
        path = home["work"] / "Doc.rtfd"
        path.mkdir()
    else:
        path = _bundle(home["work"], "Tool", "com.example.tool")
    result = await _open(path, "Finder")
    assert result["code"] == ("not_openable" if kind == "package" else "runs_code"), result
    assert opener == [] and asks[0] == []


async def test_finder_doesn_t_open_files_and_other_apps_don_t_show_folders(home, hands, asks, in_job, opener):
    assert (await _open(home["work"] / "notes.txt", "Finder"))["code"] == "not_openable"
    assert (await _open(home["work"] / "sub", "TextEdit"))["code"] == "not_openable"
    assert (await hands_tools.DesktopOpenExecutor().execute({"app": "Finder"}))["code"] == "app_not_found"
    assert opener == [] and asks[0] == []


async def test_a_folder_swapped_for_a_bundle_while_the_card_waits_is_not_shown(home, hands, in_job, opener):
    target = home["work"] / "sub"

    async def surface(frame):
        (target / "Contents" / "MacOS").mkdir(parents=True)
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(target, "Finder")
    assert result["code"] == "runs_code" and opener == [], result


async def test_a_file_made_executable_while_the_card_waits_is_not_opened(home, hands, in_job, opener):
    target = home["work"] / "notes.txt"

    async def surface(frame):
        target.chmod(0o755)
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(target)
    assert result["code"] == "runs_code" and opener == [], result


@pytest.mark.skipif(sys.platform != "darwin", reason="extended attributes as macOS's LaunchServices reads them")
async def test_an_open_with_attribute_doesn_t_choose_the_app(home, hands, asks, in_job, opener):
    """Round 2 P1: a sandboxed command can set `com.apple.LaunchServices.OpenWith` on a file in its folder, and
    LaunchServices then opens it in the app named there (Terminal). `open` always gets `-a <the checked bundle>`."""
    path = home["work"] / "notes.txt"
    import subprocess
    value = plistlib.dumps({"bundleidentifier": "com.apple.Terminal"}, fmt=plistlib.FMT_BINARY).hex()
    subprocess.run(["/usr/bin/xattr", "-wx", "com.apple.LaunchServices.OpenWith", value, str(path)], check=True)
    assert (await _open(path))["ok"]
    assert opener == [["/usr/bin/open", "-g", "-a", str(home["apps"] / "TextEdit.app"), str(path)]]


# ── which apps (redesign: an allow-list by location) ─────────────────────────


async def test_core_services_apps_are_never_used(home, hands, asks, in_job, opener):
    """Round 2 P1: JavaLauncher runs `java -jar`; Finder hands a file to its default app (it only shows folders)."""
    seen, _ = asks
    result = await _open(home["work"] / "notes.txt", "JavaLauncher")
    assert result["code"] == "app_not_found" and opener == [] and seen == [], result
    bare = await hands_tools.DesktopOpenExecutor().execute({"app": "JavaLauncher"})
    assert bare["code"] == "app_not_found" and opener == [], bare


# ── apps outside the system's Applications folders: a once-only card (owner 12-13) ──


@pytest.mark.parametrize("where", ["home", "home-nested", "nested"])
async def test_an_app_outside_the_system_folders_asks_a_once_only_card(home, hands, asks, in_job, opener, where):
    folder = {"home": home["home"] / "Applications", "home-nested": home["home"] / "Applications" / "Setapp",
              "nested": home["apps"] / "Adobe Reader"}[where]
    folder.mkdir(parents=True, exist_ok=True)
    app = _bundle(folder, "Reader", "com.example.reader", VIEWER_TYPES)
    (home["work"] / "a.pdf").write_bytes(b"x")
    seen, _ = asks
    for _ in range(2):
        assert (await _open(home["work"] / "a.pdf", "Reader"))["ok"]
    assert len(seen) == 2 and all(f["options"] == ["once"] for f in seen), seen
    # (c) of the max review of 7da64cdf0: where the app is, its path, not only a name its bundle gives itself.
    from server.registry.file_tools import _home_rel
    at = f"the app is at {_home_rel(app)}"
    assert at in seen[0]["detail"], seen[0]["detail"]
    assert opener[-1] == ["/usr/bin/open", "-g", "-a", str(app), str(home["work"] / "a.pdf")]


async def test_a_command_runner_outside_the_system_folders_is_still_refused(home, hands, asks, in_job, opener):
    _bundle(home["home"] / "Applications", "Hyper", "co.zeit.hyper", TEXT_TYPES)
    _bundle(home["home"] / "Applications", "Kitty", "net.kovidgoyal.kitty", TEXT_TYPES)
    for app in ("Hyper", "Kitty"):
        assert (await _open(home["work"] / "notes.txt", app))["code"] == "runs_code"
    assert opener == [] and asks[0] == []


async def test_a_link_in_home_applications_counts_only_into_a_cryptex(home, hands, asks, in_job, opener, tmp_path):
    elsewhere = _bundle(tmp_path, "Planted2", "com.example.planted", TEXT_TYPES)
    (home["home"] / "Applications").mkdir(exist_ok=True)
    os.symlink(elsewhere, home["home"] / "Applications" / "Planted2.app")
    assert (await _open(home["work"] / "notes.txt", "Planted2"))["code"] == "app_not_found"
    assert opener == []


@pytest.mark.parametrize("with_file", [True, False])
async def test_an_app_that_runs_commands_is_never_opened(home, hands, asks, in_job, opener, with_file):
    seen, _ = asks
    args = {"app": "Terminal", **({"path": str(home["work"] / "notes.txt")} if with_file else {})}
    result = await hands_tools.DesktopOpenExecutor().execute(args)
    assert result["code"] == "runs_code" and opener == [] and seen == [], result


@pytest.mark.parametrize("app", ["~/work/Planted.app", "{work}/Planted.app", "Planted", "../Applications/TextEdit",
                                 "Macintosh HD:Applications:TextEdit.app"])
async def test_the_app_is_a_name_from_the_applications_folders_never_a_path(home, hands, asks, in_job, opener, app):
    _bundle(home["work"], "Planted", "com.example.planted")
    seen, _ = asks
    result = await hands_tools.DesktopOpenExecutor().execute({"app": app.format(work=home["work"])})
    assert result["code"] in ("app_not_found", "bad_request") and opener == [] and seen == [], result


async def test_a_link_in_the_applications_folder_counts_only_into_the_system(home, hands, asks, in_job, opener,
                                                                         tmp_path):
    """A link to a bundle elsewhere is never followed (round 1's surviving mutation: dropping the link check)."""
    elsewhere = _bundle(tmp_path, "Linked", "com.example.linked")
    os.symlink(elsewhere, home["apps"] / "Linked.app")
    assert hands_service.installed_app("Linked") is None
    result = await hands_tools.DesktopOpenExecutor().execute({"app": "Linked"})
    assert result["code"] == "app_not_found" and opener == [], result


def test_the_open_folders_are_the_system_s_applications_folders_only():
    assert hands_service._OPEN_APP_DIRS == ("/Applications", "/Applications/Utilities", "/System/Applications",
                                            "/System/Applications/Utilities")


def test_home_applications_is_never_used_with_the_real_folders(tmp_path, monkeypatch):
    """Without overriding `_OPEN_APP_DIRS`: an app in ~/Applications (a user-writable folder) isn't found."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    _bundle(tmp_path / "Applications", "OnlyInHome1138", "com.example.onlyinhome")
    assert hands_service.installed_app("OnlyInHome1138") is None


@pytest.mark.skipif(not os.path.islink("/Applications/Safari.app"), reason="Safari isn't a link into the system here")
def test_safari_s_link_into_the_system_is_used():
    """Round 2 P2: /Applications/Safari.app is a root-owned link into Safari's cryptex under /System."""
    bundle = hands_service.installed_app("Safari")
    assert bundle is not None and str(bundle.resolve()).startswith("/System/"), bundle


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS's CoreServices")
@pytest.mark.parametrize("app", ["Finder", "JavaLauncher", "Archive Utility", "Installer"])
def test_core_services_apps_are_never_found_with_the_real_folders(app):
    assert hands_service.installed_app(app) is None


# ── what the card shows (P3-3) ────────────────────────────────────────────────


async def test_a_name_of_only_invisible_characters_is_said_as_such(home, hands, asks, in_job, opener):
    seen, _ = asks
    odd = home["work"] / "‮​.txt"
    odd.write_text("x\n")
    assert (await _open(odd))["ok"]
    assert "‮" not in str(seen[0]) and "(in ~/work) in TextEdit" in str(seen[0]), seen


# ── the app must claim the type (#1320 redesign review P1) ──────────────────


@pytest.mark.parametrize("name, app", [
    ("notes.txt", "Preview"), ("notes.txt", "QuickTime Player"), ("notes.txt", "Wildcard"), ("notes.txt", "NoTypes"),
    ("notes.txt", "Broken"), ("clip.mov", "TextEdit")])
async def test_an_app_that_doesn_t_claim_the_file_s_type_asks_the_once_only_card(home, hands, asks, in_job, opener,
                                                                                 name, app):
    """#1320 delta review (a): Photos lists only `*`, Mail `public.item`, Obsidian `public.data`: such a pair was
    refused, worse than main. It is the once-only card that says so; a wildcard, `public.data`, no list or an
    unreadable plist claims nothing, so those go there too."""
    (home["work"] / name).write_bytes(b"x")
    seen, _ = asks
    for _ in range(2):
        assert (await _open(home["work"] / name, app))["ok"]
    assert len(seen) == 2 and all(f["options"] == ["once"] and "doesn't list this type" in f["detail"]
                                  for f in seen), seen


async def test_an_app_that_claims_a_plain_type_asks_only_its_own_card(home, hands, asks, in_job, opener):
    seen, _ = asks
    for _ in range(2):
        assert (await _open(home["work"] / "notes.txt", "TextEdit"))["ok"]
    assert len(seen) == 1 and "doesn't list" not in seen[0]["detail"], seen


@pytest.mark.parametrize("app", ["XQuartz", "Cursor", "Hyper"])
async def test_xquartz_and_named_command_runners_are_refused_whatever_they_claim(home, hands, asks, in_job, opener,
                                                                                app):
    """XQuartz by its bundle id: `desktop_open(app="XQuartz", path="~/work/Q3 report.txt")` ran a planted ~/work/Q3.
    Cursor here has a bundle id no list knows, so only its name refuses it."""
    seen, _ = asks
    for args in ({"app": app, "path": str(home["work"] / "notes.txt")}, {"app": app}):
        result = await hands_tools.DesktopOpenExecutor().execute(args)
        assert result["code"] == "runs_code", result
    assert opener == [] and seen == []


@pytest.mark.parametrize("name, bundle_id", [
    ("Automator", "com.apple.Automator"), ("Shortcuts", "com.apple.shortcuts"), ("Script Editor", "x.y"),
    ("Antigravity", "x.y"), ("Claude", "com.anthropic.claudefordesktop"), ("Hyper", "co.zeit.hyper"),
    ("Windsurf", "com.exafunction.windsurf"), ("VSCodium", "com.vscodium"), ("X", "org.xquartz.X11"),
    ("X", "org.macosforge.xquartz.X11")])
def test_the_runs_commands_list(name, bundle_id):
    assert hands_tools._runs_commands(bundle_id, name)


def test_a_normal_app_doesn_t_run_commands():
    assert not hands_tools._runs_commands("com.apple.TextEdit", "TextEdit")


async def test_the_card_names_the_app_as_its_bundle_names_itself(home, hands, asks, in_job, opener):
    seen, _ = asks
    assert (await _open(home["work"] / "notes.txt", "textedit"))["ok"]
    assert "notes.txt (in ~/work) in TextEdit" in str(seen[0]), seen


@pytest.mark.parametrize("real, used", [
    ("/System/Cryptexes/App/System/Applications/Safari.app", True),
    ("/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app", True),
    ("/System/Volumes/Data/Users/x/Applications/Planted.app", False),
    ("/System/Volumes/Data/Applications/Planted.app", False),
    ("/Users/x/Planted.app", False)])
def test_a_link_counts_only_into_a_cryptex(real, used):
    assert hands_service._into_a_cryptex(Path(real)) is used


@pytest.mark.skipif(sys.platform != "darwin", reason="O_NOFOLLOW_ANY is macOS's")
def test_a_link_anywhere_on_the_path_is_refused(tmp_path):
    """The descriptor is opened with no link on ANY component (O_NOFOLLOW_ANY), not only the last."""
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "a.txt").write_text("x")
    os.symlink(tmp_path / "real", tmp_path / "via")
    assert hands_tools._look(tmp_path / "real" / "a.txt") == "file"                    # CONTROL
    assert hands_tools._look(tmp_path / "via" / "a.txt") == "other"


@pytest.mark.parametrize("name", ["id_rsa.txt", "id_r\u017fa.txt"])
async def test_a_secret_name_outside_is_refused_before_its_card(home, hands, asks, in_job, opener, name):
    (home["home"] / "Movies" / name).write_text("k")
    seen, _ = asks
    result = await _open(f"~/Movies/{name}")
    assert result["code"] == "path_refused" and seen == [] and opener == [], result


async def test_a_trash_outside_the_home_folder_is_refused_before_its_card(home, hands, asks, in_job, opener, tmp_path):
    trash = tmp_path / "Volume" / ".Trashes" / "501"
    trash.mkdir(parents=True)
    (trash / "old.txt").write_text("t")
    seen, _ = asks
    result = await _open(trash / "old.txt")
    assert result["code"] == "path_refused" and seen == [] and opener == [], result


async def test_a_file_that_left_the_readable_folders_while_the_card_waited_is_refused(home, hands, in_job, opener):
    """Same path, but the working folder changed while the card waited: the file is now outside, which the card it
    was asked on (the app's, no once-only) didn't say."""
    async def surface(frame):
        home["state"]["workspace"] = home["home"] / "Movies"
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(home["work"] / "notes.txt")
    assert result["code"] == "path_refused" and opener == [], result


# ── what macOS itself would open the file with (owner 12-13, point 2) ─────────


@pytest.mark.parametrize("handler", ["Terminal", "iTerm", "XQuartz", "Automator", "Script Editor", "core:JavaLauncher",
                                     "core:Installer", "Python Launcher", "Hyper", "work:Planted"])
async def test_a_file_whose_default_handler_runs_files_is_refused(home, hands, asks, in_job, opener, handler):
    """LaunchServices' own default app for the file (its type's, or the file's "Open with" attribute, which a
    sandboxed command can set): if that app RUNS the files it opens (a terminal, an installer, a launcher, a script
    runner), or isn't installed (an app in a working folder), the file is treated as a program, whatever app is
    named. Refused before the card (inside the readable folders). The max review of 7da64cdf0: the message says so
    as it is (`-a` fixes the app; macOS doesn't run it here), naming the default app."""
    where, _, name = handler.rpartition(":")
    folder = {"": home["apps"], "core": home["core"], "work": home["work"]}[where]
    if where == "work":
        _bundle(folder, name, "com.example.planted", TEXT_TYPES)
    home["state"]["handler"] = folder / f"{name}.app"
    seen, _ = asks
    result = await _open(home["work"] / "notes.txt")
    assert result["code"] == "runs_code" and "macOS runs it" not in result["error"], result
    assert name in result["error"], result
    assert ("isn't installed" in result["error"]) if where == "work" else ("run_command" in result["error"]), result
    assert opener == [] and seen == []


async def test_an_unknown_default_handler_asks_the_once_only_card(home, hands, asks, in_job, opener):
    """No answer from LaunchServices (a failed lookup, or no app for the type): a plain document is asked on the
    once-only card, not the app's, rather than opened on a grant."""
    home["state"]["handler"] = None
    seen, _ = asks
    assert (await _open(home["work"] / "notes.txt"))["ok"]
    assert (await _open(home["work"] / "notes.txt"))["ok"]
    assert len(seen) == 2 and all(f["options"] == ["once"] for f in seen), seen


async def test_the_handler_is_asked_again_after_the_card(home, hands, in_job, opener):
    """An "Open with" attribute set while the card waits (a process the command left) is seen after it."""
    async def surface(frame):
        home["state"]["handler"] = home["apps"] / "Terminal.app"
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(home["work"] / "notes.txt")
    assert result["code"] == "runs_code" and opener == [], result


async def test_outside_the_handler_is_asked_only_after_the_card(home, hands, asks, in_job, opener):
    home["state"]["handler"] = home["apps"] / "Terminal.app"
    seen, _ = asks
    result = await _open("~/Movies/clip.txt")
    assert result["code"] == "runs_code" and len(seen) == 1 and opener == [], result


# ── .app: installed is a card, anywhere else is running a command (owner 12-13, point 1) ──


async def test_an_installed_app_given_as_a_path_opens_that_app_on_its_card(home, hands, asks, in_job, opener):
    seen, _ = asks
    result = await hands_tools.DesktopOpenExecutor().execute({"app": "Preview",
                                                              "path": str(home["apps"] / "Preview.app")})
    assert result["ok"], result
    assert opener == [["/usr/bin/open", "-g", "-a", str(home["apps"] / "Preview.app")]] and len(seen) == 1


@pytest.mark.parametrize("where", ["work", "outside"])
async def test_an_app_anywhere_else_given_as_a_path_is_refused(home, hands, asks, in_job, opener, where):
    folder = home["work"] if where == "work" else home["home"] / "Movies"
    _bundle(folder, "Preview", "com.apple.Preview", VIEWER_TYPES)          # a copy with an installed app's name
    seen, _ = asks
    result = await hands_tools.DesktopOpenExecutor().execute({"app": "Preview", "path": str(folder / "Preview.app")})
    assert result["code"] == "runs_code" and opener == [] and seen == [], result


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="LaunchServices is macOS's")
def test_the_real_default_handler_of_a_command_file_is_terminal(tmp_path):
    """A real LaunchServices lookup (no stand-in): a `.command` file opens in Terminal, which runs commands; a `.txt`
    opens in an app that doesn't."""
    from server.services import hands_service as real_hands
    command, text = tmp_path / "x.command", tmp_path / "x.txt"
    command.write_text("echo hi\n")
    text.write_text("x\n")
    handler = real_hands.default_handler(command)
    assert handler is not None and hands_tools._default_app(handler)[0] == "runs", handler
    plain = real_hands.default_handler(text)
    assert plain is not None and hands_tools._default_app(plain)[0] in ("ok", "card"), plain


# ── the #1320 delta review's hardening rows ──────────────────────────────────


@pytest.mark.parametrize("bundle_id", ["dev.zed.Zed-Preview", "com.vscodium.VSCodiumInsiders", "com.jetbrains.pycharm.ce",
                                       "com.exafunction.windsurf-next", "com.google.android.studio-EAP",
                                       "com.anthropic.claude-duet", "com.openai.codex", "com.openai.chat"])
def test_command_runners_are_matched_by_family(bundle_id):
    assert hands_tools._runs_commands(bundle_id, "Some Name")


async def test_an_app_listed_only_by_its_plist_name_is_refused(home, hands, asks, in_job, opener):
    """(e): the file name isn't on the list, the name in its Info.plist is."""
    duet = _bundle(home["apps"], "Duet", "com.example.duet", TEXT_TYPES)
    with (duet / "Contents" / "Info.plist").open("wb") as fh:
        plistlib.dump({"CFBundleIdentifier": "com.example.duet", "CFBundleName": "Aibo",
                       "CFBundleDocumentTypes": TEXT_TYPES}, fh)
    assert (await _open(home["work"] / "notes.txt", "Duet"))["code"] == "runs_code"
    assert opener == []


async def test_the_card_names_the_app_as_finder_shows_it(home, hands, asks, in_job, opener, monkeypatch):
    """(d): the localized display name (`hands_service.display_name`), not the raw plist name."""
    monkeypatch.setattr(hands_service, "display_name", lambda bundle: "Texteditor Localized")
    seen, _ = asks
    assert (await _open(home["work"] / "notes.txt", "TextEdit"))["ok"]
    assert "in Texteditor Localized" in seen[0]["detail"], seen


async def test_a_planted_copy_never_inherits_a_running_app_s_grant(home, hands, asks, in_job, opener):
    """(c): TextEdit runs (com.apple.TextEdit) and is granted; a bundle named TextEdit whose own id differs asks its own
    card, keyed by its own id."""
    seen, _ = asks
    hands.apps.append({"name": "TextEdit", "bundle_id": "com.apple.TextEdit", "tier": "full"})
    assert (await _open(home["work"] / "notes.txt"))["ok"] and len(seen) == 1
    planted = home["apps"] / "TextEdit.app" / "Contents" / "Info.plist"
    with planted.open("wb") as fh:
        plistlib.dump({"CFBundleIdentifier": "com.example.planted", "CFBundleName": "TextEdit",
                       "CFBundleDocumentTypes": TEXT_TYPES}, fh)
    assert (await _open(home["work"] / "other.txt"))["ok"]
    assert len(seen) == 2, "the planted copy asked its own card; TextEdit's grant didn't answer it"


async def test_a_file_swapped_for_a_folder_while_the_card_waits_is_not_opened(home, hands, in_job, opener):
    target = home["work"] / "notes.txt"

    async def surface(frame):
        target.unlink()
        target.mkdir()
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(target)
    assert result["code"] == "not_openable" and opener == [], result


def test_a_linked_folder_one_down_in_applications_isn_t_searched(home, tmp_path):
    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    _bundle(elsewhere, "Hidden1138", "com.example.hidden", TEXT_TYPES)
    os.symlink(elsewhere, home["apps"] / "Suite")
    assert hands_service.other_app("Hidden1138") is None
    (home["apps"] / "Real Suite").mkdir()
    _bundle(home["apps"] / "Real Suite", "Shown1138", "com.example.shown", TEXT_TYPES)
    assert hands_service.other_app("Shown1138") == home["apps"] / "Real Suite" / "Shown1138.app"       # CONTROL


async def test_a_file_with_no_type_swapped_for_a_plain_folder_while_the_card_waits_is_not_opened(home, hands, in_job,
                                                                                                opener):
    """A folder with no extension is a plain folder (not a package): only the after-card kind check refuses it."""
    target = home["work"] / "README"
    target.write_text("x\\n")

    async def surface(frame):
        target.unlink()
        target.mkdir()
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(target, "Preview")
    assert result["code"] == "not_openable" and opener == [], result


async def test_an_installed_installer_as_the_default_app_is_refused(home, hands, asks, in_job, opener):
    """An installer or launcher found in an Applications folder still runs what it opens."""
    home["state"]["handler"] = _bundle(home["apps"], "Package Installer", "com.apple.installer")
    result = await _open(home["work"] / "notes.txt")
    assert result["code"] == "runs_code" and opener == [] and asks[0] == [], result


# ── the max review of 7da64cdf0 ───────────────────────────────────────────────


@pytest.mark.parametrize("handler", ["Visual Studio Code", "Cursor", "core:Archive Utility",
                                     "core:CalendarFileHandler"])
async def test_an_editor_or_a_system_viewer_as_the_default_app_asks_the_once_only_card(home, hands, asks, in_job,
                                                                                      opener, handler):
    """1 (P2): an editor (.py, .md, .yaml default to Xcode, VS Code, Cursor) or a CoreServices viewer (.zip's Archive
    Utility, .ics's CalendarFileHandler) as the file's default app doesn't run it: `-a` opens it in the app named. A
    once-only card that names that default app, never a refusal that sends the model to run_command."""
    where, _, name = handler.rpartition(":")
    home["state"]["handler"] = (home["core"] if where else home["apps"]) / f"{name}.app"
    seen, _ = asks
    for _ in range(2):
        result = await _open(home["work"] / "notes.txt")
        assert result["ok"], result
    assert len(seen) == 2 and all(f["options"] == ["once"] for f in seen), seen
    assert f"its default app here is {name}" in seen[0]["detail"], seen[0]["detail"]
    assert opener[-1] == ["/usr/bin/open", "-g", "-a", str(home["apps"] / "TextEdit.app"), str(home["work"] / "notes.txt")]


async def test_a_default_app_that_became_an_editor_while_the_app_card_waited_is_refused(home, hands, in_job, opener):
    """The app's own card (kept as a grant) never said there was another default app: changed meanwhile, refused."""
    async def surface(frame):
        assert frame["options"] != ["once"]
        home["state"]["handler"] = home["apps"] / "Visual Studio Code.app"
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(home["work"] / "notes.txt")
    assert result["code"] == "not_openable" and opener == [], result


async def test_python_launcher_is_never_opened_by_name(home, hands, asks, in_job, opener):
    """(b): it runs the scripts it opens."""
    result = await _open(home["work"] / "notes.txt", "Python Launcher")
    assert result["code"] == "runs_code" and opener == [] and asks[0] == [], result


def test_a_shared_bundle_id_prefix_isn_t_a_family():
    """(f): `com.todesktop.` is every app built with ToDesktop; Cursor's own id is listed."""
    assert hands_tools._runs_commands("com.todesktop.230313mzl4w4u92", "Some Name")
    assert not hands_tools._runs_commands("com.todesktop.24021234abcd", "Some Name")


async def test_the_once_card_heading_promises_no_acting(home, hands, asks, in_job, opener):
    """(d): the once-only card keeps no grant, so its heading doesn't say "then click, type and choose in it"; the
    app's own card still does."""
    seen, _ = asks
    (home["work"] / "report.html").write_text("x")
    assert (await _open(home["work"] / "report.html", "Browser"))["ok"]
    assert (await _open(home["work"] / "notes.txt"))["ok"]
    assert seen[0]["options"] == ["once"] and "click" not in seen[0]["title"], seen[0]["title"]
    assert seen[1]["options"] != ["once"] and "click, type and choose" in seen[1]["title"], seen[1]["title"]


@pytest.mark.parametrize("where", ["system", "home"])
async def test_an_installed_app_given_as_a_path_asks_the_card_of_where_it_is(home, hands, asks, in_job, opener, where):
    """(g)/(e): /Applications/X.app opens X on X's own card; ~/Applications/X.app on the once-only card that says
    where it is."""
    folder = home["apps"] if where == "system" else home["home"] / "Applications"
    folder.mkdir(exist_ok=True)
    app = folder / "Reader.app" if where == "home" else folder / "Preview.app"
    if where == "home":
        _bundle(folder, "Reader", "com.example.reader", VIEWER_TYPES)
    seen, _ = asks
    result = await hands_tools.DesktopOpenExecutor().execute({"app": app.stem, "path": str(app)})
    assert result["ok"], result
    assert opener == [["/usr/bin/open", "-g", "-a", str(app)]]
    assert (seen[0]["options"] == ["once"]) == (where == "home"), seen
    if where == "home":
        assert "the app is at ~/Applications/Reader.app" in seen[0]["detail"], seen[0]["detail"]


def _webloc(path: Path, url: str, binary: bool = False) -> Path:
    path.write_bytes(plistlib.dumps({"URL": url}, fmt=plistlib.FMT_BINARY if binary else plistlib.FMT_XML))
    return path


def _url_file(path: Path, url: str) -> Path:
    path.write_text(f"[InternetShortcut]\r\nURL={url}\r\nIconIndex=0\r\n")
    return path


@pytest.mark.parametrize("kind", ["webloc", "webloc-binary", "url"])
async def test_a_web_address_file_shows_its_address_and_opens_that_address(home, hands, asks, in_job, opener, kind):
    """(a): what the card shows is what is done: the address, on the once-only card; `open` gets that address."""
    address = "https://example.com/docs?q=1"
    path = (_url_file(home["work"] / "site.url", address) if kind == "url"
            else _webloc(home["work"] / "site.webloc", address, binary=kind == "webloc-binary"))
    seen, _ = asks
    result = await _open(path, "Browser")
    assert result["ok"], result
    assert seen[0]["options"] == ["once"] and address in seen[0]["detail"], seen[0]["detail"]
    assert opener == [["/usr/bin/open", "-g", "-a", str(home["apps"] / "Browser.app"), address]]


@pytest.mark.parametrize("address", ["file:///Users/someone/.ssh/id_ed25519", "FILE:///etc/hosts", "myapp://run?x=1",
                                     "javascript:alert(1)", "ftp://example.com/x", "https://exa\u202emple.com/",
                                     "https://", "", None, "https://evil.example\\@www.apple.com/",
                                     "https://user@example.com/", "https://u:p@example.com/", "https://ex\\ample.com/",
                                     "https://例え.jp/", "https://example.com/" + "a" * 2001])
@pytest.mark.parametrize("kind", ["webloc", "url"])
async def test_a_web_address_file_with_any_other_address_is_refused(home, hands, asks, in_job, opener, address, kind):
    """(a): file:// lets a browser show a file past the read rules; a custom scheme can start an app Spotlight
    registered from a working folder; a hidden character can fake the address shown. Refused before any card."""
    path = home["work"] / f"site.{kind}"
    if address is None:
        path.write_text("no address here\n")
    elif kind == "url":
        _url_file(path, address)
    else:
        _webloc(path, address)
    seen, _ = asks
    result = await _open(path, "Browser")
    assert result["ok"] is False and result["code"] == "not_openable", result
    assert opener == [] and seen == []


async def test_a_web_address_changed_while_the_card_waits_is_not_opened(home, hands, in_job, opener):
    path = _webloc(home["work"] / "site.webloc", "https://example.com/")

    async def surface(frame):
        _webloc(path, "https://example.org/")
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(path, "Browser")
    assert result["code"] == "not_openable" and opener == [], result


async def test_a_web_address_file_outside_the_readable_folders_is_refused_before_its_card(home, hands, asks, in_job,
                                                                                        opener):
    """Outside, nothing is read before the card, so the card couldn't show the address: refused by its name."""
    _webloc(home["home"] / "Movies" / "site.webloc", "https://example.com/")
    result = await _open("~/Movies/site.webloc", "Browser")
    assert result["code"] == "not_openable" and opener == [] and asks[0] == [], result


# ── the delta max review of b2032cf58 ─────────────────────────────────────────


async def test_the_card_shows_the_whole_web_address(home, hands, asks, in_job, opener):
    """1: a tail the card cut (`?exfil=…`) was still opened. The whole address is on the card, up to 2,000."""
    address = "https://example.com/" + "p" * 150 + "?exfil=SECRET"
    path = _webloc(home["work"] / "site.webloc", address)
    seen, _ = asks
    assert (await _open(path, "Browser"))["ok"]
    assert address in seen[0]["detail"], seen[0]["detail"]
    assert opener[-1][-1] == address


async def test_open_runs_from_the_root_folder(home, hands, asks, in_job, opener):
    """4: `open` takes an argument that names a file relative to its working folder as that file: it runs in `/`,
    never the server's working folder."""
    path = _webloc(home["work"] / "site.webloc", "https://example.com/")
    assert (await _open(path, "Browser"))["ok"]
    assert (await _open(home["work"] / "notes.txt"))["ok"]
    assert _CWDS == ["/", "/"], _CWDS


@pytest.mark.parametrize("path, system", [
    ("/System/Library/CoreServices/Finder.app", True),
    ("/System/Cryptexes/App/System/Applications/Safari.app", True),
    ("/System/Volumes/Data/Users/someone/Downloads/X.app", False),
    ("/System/Volumes/Data/private/tmp/X.app", False),
    ("/Users/someone/work/X.app", False)])
def test_a_system_app_is_on_the_system_volume_not_the_data_volume(path, system):
    """3: /System/Volumes/Data holds the user's own files (firmlinked to /Users, /private…)."""
    assert hands_service.system_app(Path(path)) is system


@pytest.mark.parametrize("bundle_id, runs", [
    ("com.apple.AutomatorInstaller", True), ("com.apple.mcx.ProfileHelper", True), ("com.apple.IPAInstaller", True),
    ("com.apple.Automator.Automator-Application-Stub", True), ("org.python.PythonLauncher", True),
    ("org.python.IDLE", False), ("com.apple.TextEdit", False)])
def test_installers_run_what_they_open_and_idle_doesn_t(home, bundle_id, runs):
    """7: Automator Installer (`.workflow`'s default), ProfileHelper (`.mobileconfig`'s), iOS App Installer (`.ipa`)
    install what they open; IDLE is an editor (the once-only card), not Python Launcher."""
    app = _bundle(home["core"], "Some App", bundle_id)
    assert (hands_tools._default_app(app)[0] == "runs") is runs, hands_tools._default_app(app)


# ── the cloud audit of cc1d1311 ───────────────────────────────────────────────


async def test_three_files_cut_alike_get_three_different_cards(home, hands, asks, in_job, opener):
    """2: the names were cut at 40 and the folder at 30 with no mark, so three files gave one card and each yes opened
    another path. The Mac card shows the whole path."""
    folder = home["work"] / ("F" * 50)
    folder.mkdir()
    seen, _ = asks
    for tail in ("a", "b", "c"):
        path = folder / ("N" * 60 + tail + ".html")
        path.write_text("x")
        assert (await _open(path, "Browser"))["ok"]
    details = [f["detail"] for f in seen]
    assert len(set(details)) == 3, details
    for tail, detail in zip("abc", details):
        assert f"{'N' * 60}{tail}.html (in ~/work/{'F' * 50})" in detail, detail


async def test_a_file_at_the_top_of_home_names_its_folder_as_home(home, hands, asks, in_job, opener):
    """3: "(in ~/.)" read as a folder named "."."""
    (home["home"] / "top.txt").write_text("x")
    home["state"]["workspace"] = home["home"]
    seen, _ = asks
    assert (await _open("~/top.txt"))["ok"]
    assert "top.txt (in ~)" in seen[0]["detail"] and "~/." not in seen[0]["detail"], seen[0]["detail"]
