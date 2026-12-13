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
import os
import plistlib
import sys
from pathlib import Path

import pytest

from server.registry import hands_tools
from server.services import hands_service, permissions, settings_service
from tests.server import test_hands_0153 as base

isolated, hands, asks, in_job = base.isolated, base.hands, base.asks, base.in_job
#: The real one: the `hands` fixture puts a stand-in in its place for the other Hands tests.
_INSTALLED_APP = hands_service.installed_app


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
    for name, bid, types in (("TextEdit", "com.apple.TextEdit", TEXT_TYPES),
                             ("Terminal", "com.apple.Terminal", [{"CFBundleTypeExtensions": ["txt", "command"]}]),
                             ("Preview", "com.apple.Preview", VIEWER_TYPES),
                             ("QuickTime Player", "com.apple.QuickTimePlayerX", PLAYER_TYPES),
                             ("Office", "com.example.office", OFFICE_TYPES),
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
    for name, bid in (("Finder", "com.apple.finder"), ("JavaLauncher", "com.apple.JavaLauncher")):
        _bundle(core, name, bid)
    monkeypatch.setattr(hands_service, "_OPEN_APP_DIRS", (str(apps),))
    monkeypatch.setattr(hands_service, "_APP_DIRS", (str(apps), str(core)))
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


async def test_an_outside_yes_promises_nothing_beyond_this_open(home, hands, asks, in_job, opener):
    """Round 2 P3: a once-only yes keeps no grant, so the card doesn't promise looking or acting afterwards."""
    seen, _ = asks
    assert (await _open("~/Movies/clip.txt"))["ok"]
    words = str(seen[0])
    assert "then look, click" not in words and "keeps no grant" in words, words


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

#: Each refused by type, whatever app is named: what macOS runs or follows (round 1), what Finder's default handlers
#: run (round 2: Terminal's `.term`, Java's `.jar`/`.class`/`.jnlp`, Cursor's `.code-workspace`, the `*loc` pointers),
#: and what runs code inside the app (`.html`/`.svg` scripts, `.doc`/`.docm` macros), and a name with no type.
REFUSED_TYPES = ["x.command", "x.terminal", "x.tool", "x.term", "x.jar", "x.class", "x.jnlp", "x.code-workspace",
                 "x.webloc", "x.fileloc", "x.inetloc", "x.vncloc", "x.mailloc", "x.afploc", "x.ftploc", "x.newsloc",
                 "x.atloc", "x.nslloc", "x.html", "x.svg", "x.doc", "x.docm", "x.xlsm", "x.workflow", "x.pkg",
                 "x.mobileconfig", "x.sh", "x.py", "runme", "pointer", "x.unknownext"]


@pytest.mark.parametrize("name", REFUSED_TYPES)
async def test_a_file_not_of_a_plain_document_type_is_refused_before_any_card(home, hands, asks, in_job, opener, name):
    path = home["work"] / name
    path.write_text("x\n")
    seen, _ = asks
    result = await _open(path)
    assert result["ok"] is False and result["code"] == "not_openable", result
    assert opener == [] and seen == []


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
    """A plain type's name on something else: a folder or bundle (LaunchServices opens a bundle as what it is), a file
    with an execute bit (opened, it runs in Terminal), a FIFO (round 2 P2: read on the event loop, it hung the whole
    server until a writer came; it is now opened non-blocking, off the loop)."""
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
    assert result["ok"] is False and result["code"] == "not_openable", result
    assert opener == [] and seen == []


async def test_a_file_made_executable_while_the_card_waits_is_not_opened(home, hands, in_job, opener):
    target = home["work"] / "notes.txt"

    async def surface(frame):
        target.chmod(0o755)
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(target)
    assert result["code"] == "not_openable" and opener == [], result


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


@pytest.mark.parametrize("app", ["Finder", "JavaLauncher"])
async def test_an_app_outside_the_applications_folders_is_never_used(home, hands, asks, in_job, opener, app):
    """Round 2 P1: Finder hands a file to its default app (Terminal for `.term`), JavaLauncher runs `java -jar`."""
    seen, _ = asks
    result = await _open(home["work"] / "notes.txt", app)
    assert result["code"] == "app_not_found" and opener == [] and seen == [], result
    bare = await hands_tools.DesktopOpenExecutor().execute({"app": app})
    assert bare["code"] == "app_not_found" and opener == [], bare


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
async def test_an_app_that_doesn_t_claim_the_file_s_type_is_refused(home, hands, asks, in_job, opener, name, app):
    """A file goes only to an app whose own Info.plist claims its type (by UTI or extension; a wildcard, `public.data`,
    no list or an unreadable plist claims nothing). XQuartz's handler, for one, runs the path as a shell command."""
    (home["work"] / name).write_bytes(b"x")
    seen, _ = asks
    result = await _open(home["work"] / name, app)
    assert result["ok"] is False and result["code"] == "not_openable", result
    assert opener == [] and seen == []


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
    assert hands_tools._check_document(tmp_path / "real" / "a.txt") is None              # CONTROL
    assert hands_tools._check_document(tmp_path / "via" / "a.txt") not in (None, "absent")


async def test_a_secret_name_outside_is_refused_before_its_card(home, hands, asks, in_job, opener):
    (home["home"] / "Movies" / "id_rsa.txt").write_text("k")
    seen, _ = asks
    result = await _open("~/Movies/id_rsa.txt")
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
