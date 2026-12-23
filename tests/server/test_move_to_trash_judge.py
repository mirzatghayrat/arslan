"""Spec 8.9: `move_to_trash.judge()`, the one test of what the delete tool may move: inside the work folder, needs the
card, or refused. By identity, never by spelling. Nothing here moves anything."""
import os
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, delete_to_trash, move_to_trash, workspace_paths
from server.services.move_to_trash import CARD, INSIDE, REFUSED

TOPS = ("Desktop", "Documents", "Downloads", "Library", "Pictures", "Movies", "Music", "Public")
SYSTEM = "made-up-system"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home folder, and system folders of our own (the tests' own folder lies below one of the Mac's)."""
    home = tmp_path.resolve() / "home"
    for name in (*TOPS, ".Trash", "work/sub"):
        (home / name).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(workspace_paths, "_home", lambda: home)
    system = tmp_path.resolve() / SYSTEM
    system.mkdir()
    monkeypatch.setattr(command_sandbox, "SYSTEM_FOLDERS", (system,))
    return home


def put(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def one(work: Path, asked) -> move_to_trash.Judged:
    (item,) = move_to_trash.judge([str(asked)], work)
    return item


# ── inside ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_file_and_a_folder_in_the_work_folder_are_inside(home):
    work = home / "work"
    put(work / "sub" / "a.txt")
    for asked, rel, is_folder in (("sub/a.txt", "sub/a.txt", False), (work / "sub", "sub", True),
                                  ("~/work/sub/", "sub", True), ("sub/../sub/a.txt", "sub/a.txt", False)):
        item = one(work, asked)
        assert (item.verdict, item.rel, item.is_folder, item.path) == (INSIDE, rel, is_folder, work / rel)
        info = os.lstat(work / rel)
        assert item.ident == (info.st_dev, info.st_ino)


def test_another_spelling_of_the_work_folder_is_the_same_folder(home):
    """By identity: the work folder through a link."""
    put(home / "work" / "a.txt")
    (home / "alias").symlink_to(home / "work")
    assert one(home / "work", home / "alias" / "a.txt").verdict == INSIDE


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac's disk ignores letter case, Linux's doesn't")
def test_another_letter_case_of_the_work_folder_is_the_same_folder(home):
    put(home / "work" / "a.txt")
    item = one(home / "work", home / "WORK" / "A.TXT")
    assert (item.verdict, item.rel) == (INSIDE, "a.txt")            # the disk's own name


def test_a_link_is_the_item_itself_and_a_folder_reached_by_one_is_where_it_really_is(home):
    work = home / "work"
    put(home / "Documents" / "mine" / "a.txt")
    (work / "out").symlink_to(home / "Documents" / "mine")
    link = one(work, "out")
    assert (link.verdict, link.is_folder, link.path) == (INSIDE, False, work / "out")
    assert one(work, "out/").path == work / "out"
    through = one(work, "out/a.txt")
    assert (through.verdict, through.path) == (CARD, home / "Documents" / "mine" / "a.txt")


def test_what_goes_with_a_listed_folder_isnt_moved_twice(home):
    work = home / "work"
    put(work / "sub" / "deep" / "a.txt")
    put(work / "b.txt")
    folder, child, twice, other = move_to_trash.judge(["sub", "sub/deep/a.txt", str(work / "sub"), "b.txt"], work)
    assert [i.within for i in (folder, child, twice, other)] == [None, work / "sub", work / "sub", None]


def test_a_secret_named_file_in_the_work_folder_goes_and_a_credential_store_there_doesnt(home, monkeypatch):
    """The owner's line: `.env`, `credentials` and `*.key` in a project are files like any other; the places the Mac's
    credentials are kept, and another app's data, are refused wherever they lie."""
    work = home / "work"
    for name in (".env", "credentials", "server.key"):
        assert one(work, put(work / name)).verdict == INSIDE
    store, app = put(work / "store" / "id").parent, put(work / "app" / "data" / "db").parent
    monkeypatch.setattr(command_sandbox, "user_secrets", lambda: [store])
    monkeypatch.setattr(command_sandbox, "app_data_folders", lambda: [("Made-up Mail", app)])
    for asked in ("store", "store/id", "app/data", "app/data/db", "app"):
        assert one(work, asked).verdict == REFUSED, asked
    assert "Made-up Mail" in one(work, "app/data/db").why and "Made-up Mail" in one(work, "app").why
    assert one(work, ".env").verdict == INSIDE


def test_an_app_built_in_the_work_folder_is_a_file_there(home):
    work = home / "work"
    put(work / "build" / "Mine.app" / "Contents" / "Info.plist")
    assert one(work, "build/Mine.app").verdict == INSIDE


# ── the card ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_an_ordinary_item_elsewhere_needs_the_card(home):
    work = home / "work"
    for path in (put(home / "Downloads" / "old.zip"), put(home / "Desktop" / "folder" / "a.txt").parent,
                 put(home / "work2" / "a.txt"), put(home / "Library" / "Caches" / "x" / "db").parent,
                 put(home / "Library" / "Developer" / "Xcode" / "DerivedData" / "App-1" / "x").parent):
        item = one(work, path)
        assert (item.verdict, item.path, item.why) == (CARD, path, "")


@pytest.mark.parametrize("folder", ["", "..", "Downloads", "Documents"])
def test_in_a_broad_work_folder_everything_counts_as_outside(home, folder):
    work = (home / folder).resolve()
    path = put(home / "Documents" / "a.txt") if folder != "Downloads" else put(home / "Downloads" / "a.txt")
    assert one(work, path).verdict == CARD
    assert one(work, put(path.with_name(".env"))).verdict == REFUSED        # a secret-named file outside


def test_a_volumes_root_as_the_work_folder_counts_as_outside(home, monkeypatch):
    work = home / "work"
    put(work / "a.txt")
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) == work)
    assert one(work, "a.txt").verdict == CARD


def test_a_folder_that_only_holds_a_secret_named_file_or_has_such_a_name_goes_whole(home):
    put(home / "Downloads" / "project" / ".env")
    put(home / "Downloads" / "credentials" / "notes.txt")
    for name in ("project", "credentials"):
        assert one(home / "work", home / "Downloads" / name).verdict == CARD, name


# ── refused ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("asked", ["", ".", "..", "/", "sub/..", "sub/deep/..", "gone.txt", "*.txt", "gone/a.txt", "a\0b", None, 7])
def test_what_names_no_item_is_refused(home, asked):
    put(home / "work" / "sub" / "deep" / "a.txt")
    (item,) = move_to_trash.judge([asked], home / "work")
    assert item.verdict == REFUSED and item.why


def test_the_work_folder_and_what_holds_it(home):
    work = home / "Documents" / "projects" / "work"
    work.mkdir(parents=True)
    (home / "alias").symlink_to(work.parent)
    for asked in (work, work.parent, home / "alias" / "work"):
        assert "working folder" in one(work, asked).why
        assert one(work, asked).verdict == REFUSED


def test_home_and_its_standard_folders_as_items(home):
    work = home / "work"
    for path in (home, home.parent, *(home / name for name in TOPS)):
        assert one(work, path).verdict == REFUSED, path
    assert one(home / "Documents", home / "Desktop").verdict == REFUSED
    if (home / "DESKTOP").exists():
        assert one(work, home / "DESKTOP").verdict == REFUSED


def test_the_home_folder_when_the_work_folder_is_elsewhere(home):
    work = home.parent / "elsewhere"
    work.mkdir()
    item = one(work, home)
    assert item.verdict == REFUSED and "home folder" in item.why


def test_a_trash_and_what_is_in_one(home):
    work = home / "work"
    put(home / ".Trash" / "old.txt")
    put(work / ".Trashes" / "501" / "x")
    (home / "bin").symlink_to(home / ".Trash")
    for asked in (home / ".Trash", home / ".Trash" / "old.txt", home / "bin" / "old.txt", ".Trashes/501/x"):
        item = one(work, asked)
        assert item.verdict == REFUSED and "Trash" in item.why, asked


def test_arslans_data_in_it_and_what_holds_it(home, monkeypatch):
    data = put(home / "things" / "arslan" / "db").parent
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [data])
    (home / "alias").symlink_to(data)
    for work in (home / "work", home / "things"):
        for asked in (data, data / "db", home / "alias" / "db"):
            assert "Arslan" in one(work, asked).why, asked
    assert "Arslan" in one(home / "work", home / "things").why
    assert one(home / "work", put(home / "things" / "other")).verdict == CARD


def test_the_skill_folders(home, monkeypatch):
    skills = put(home / "skills" / "one" / "SKILL.md").parent.parent
    monkeypatch.setattr(command_sandbox, "cap6b_folders", lambda: [skills])
    assert one(home / "work", skills / "one").verdict == REFUSED


def test_credential_stores_and_other_apps_data_elsewhere(home):
    put(home / ".ssh" / "config")
    put(home / "Library" / "Messages" / "chat.db")
    for asked in (home / ".ssh", home / ".ssh" / "config", home / "Library" / "Messages"):
        assert one(home / "work", asked).verdict == REFUSED, asked


def test_a_link_that_is_the_way_to_one_of_them(home):
    """A home whose ~/.ssh or ~/Movies is a link: the link is that folder's entry. In the work folder a link is a link."""
    put(home / "dotfiles" / "ssh" / "config")
    (home / ".ssh").symlink_to(home / "dotfiles" / "ssh")
    (home / "Movies").rmdir()
    (home / "Movies").symlink_to(home / "dotfiles")
    for asked in (home / ".ssh", home / "Movies"):
        assert one(home / "work", asked).verdict == REFUSED, asked
    for name, target in (("keys", home / ".ssh"), ("docs", home / "Documents")):
        (home / "work" / name).symlink_to(target)
        assert one(home / "work", name).verdict == INSIDE, name


def test_a_secret_named_file_elsewhere(home):
    for name in (".env", "credentials", "server.key"):
        item = one(home / "work", put(home / "Downloads" / name))
        assert item.verdict == REFUSED and "secret" in item.why


def test_system_folders_what_is_in_them_and_the_top_of_the_disk(home, tmp_path):
    system = tmp_path.resolve() / SYSTEM
    put(system / "a" / "b")
    for asked in (system, system / "a", system / "a" / "b", "/opt"):         # /opt: on no list, on a Mac and on Linux
        item = one(home / "work", asked)
        assert item.verdict == REFUSED and "system" in item.why, asked


def test_a_work_folder_below_a_system_folder_is_still_a_work_folder(home, tmp_path):
    work = tmp_path.resolve() / SYSTEM / "work"
    put(work / "a.txt")
    assert one(work, "a.txt").verdict == INSIDE
    assert one(work, put(tmp_path.resolve() / SYSTEM / "b.txt")).verdict == REFUSED


def test_under_library_only_the_allow_list(home):
    library = home / "Library"
    for path in (put(library / "Preferences" / "a.plist"), put(library / "Application Support" / "X" / "a").parent,
                 library / "Caches", put(library / "Developer" / "Xcode" / "DerivedData" / "x").parent,
                 library / "Developer", put(library / "Developer" / "Xcode" / "UserData" / "x")):
        path.mkdir(exist_ok=True) if not path.exists() else None
        assert one(home / "work", path).verdict == REFUSED, path
    for name in ("Caches/x", "Logs/x", "Developer/Xcode/DerivedData/x", "Developer/Xcode/Archives/x",
                 "Developer/Xcode/iOS DeviceSupport/x", "Developer/CoreSimulator/Caches/x"):
        assert one(home / "work", put(library / name)).verdict == CARD, name


def test_a_work_folder_in_library_is_still_a_work_folder(home):
    drive = home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    put(drive / "project" / "a.txt")
    assert one(drive / "project", "a.txt").verdict == INSIDE
    assert one(drive, "project/a.txt").verdict == CARD                # all of iCloud Drive: as Documents
    assert one(home / "Library", put(home / "Library" / "Preferences" / "a")).verdict == REFUSED
    assert one(home / "work", drive).verdict == REFUSED


def test_an_application_elsewhere(home):
    app = put(home / "Applications" / "X.APP" / "Contents" / "a").parent.parent
    for asked in (app, app / "Contents" / "a"):
        assert one(home / "work", asked).verdict == REFUSED


def test_a_mount_point_or_another_device_than_its_folder(home, monkeypatch):
    """No second disk here: the item's device is what the look says it is."""
    path = put(home / "work" / "disk" / "x").parent
    real = os.lstat

    def look(target, **kw):
        info = real(target, **kw)
        if info.st_ino != real(path).st_ino:
            return info
        return os.stat_result((*info[:2], info.st_dev + 1, *info[3:]))
    monkeypatch.setattr(os, "lstat", look)
    item = one(home / "work", path)
    assert item.verdict == REFUSED and "disk" in item.why


def test_a_disk_without_a_trash(home, monkeypatch):
    def none(path):
        raise delete_to_trash.NoTrash("this disk has no Trash")
    monkeypatch.setattr(delete_to_trash, "trash_folder", none)
    for path in (put(home / "work" / "a.txt"), put(home / "Downloads" / "a.txt")):
        item = one(home / "work", path)
        assert item.verdict == REFUSED and "no Trash" in item.why and item.path == path


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="Linux has no exclusive rename to ask about")
def test_a_disk_whose_rename_could_replace_an_item(home, monkeypatch):
    path = put(home / "work" / "a.txt")
    assert one(home / "work", path).verdict == INSIDE                  # this disk can
    monkeypatch.setattr(delete_to_trash, "renames_excl", lambda fd: False)
    assert one(home / "work", path).verdict == REFUSED


def test_a_folder_it_cant_look_into(home):
    if os.geteuid() == 0:
        pytest.skip("root reads everything")
    shut = put(home / "work" / "shut" / "a").parent
    shut.chmod(0)
    try:
        assert one(home / "work", "shut/a").verdict == REFUSED
    finally:
        shut.chmod(0o700)


def test_one_list_gets_an_answer_for_each_item_in_its_order(home):
    put(home / "work" / "a.txt")
    put(home / "Downloads" / "b.txt")
    got = move_to_trash.judge(["a.txt", str(home / "Downloads" / "b.txt"), "gone", str(home)], home / "work")
    assert [i.verdict for i in got] == [INSIDE, CARD, REFUSED, REFUSED]
