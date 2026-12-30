"""Arslan's own tools treat two things as Arslan's own data: a link the data folder is reached through, and what a
restore keeps beside the data folder. And the text of the profiles that hold the same two (the kernel's own answers:
tests/server/sbx/test_arslan_places_as_spelled.py)."""
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

from server.services import (capability_sandbox, checkpoints, command_sandbox, delete_to_trash, file_reader, folder_rules,
                             move_to_trash, project_folders, project_verify, root_pin, sandbox_profile, workspace_paths)
from tests.server.test_file_tools_arslan_data_1131 import home as packaged  # noqa: F401 — ~ is the working folder
from tests.server.test_file_tools_arslan_data_1131 import _execute, _gate, _mode, _read

macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS's own disk layout")
ROOT = Path(__file__).resolve().parents[2]
SUPPORT = "Library/Application Support"
KEPT = (".arslan-previous-0a1b", ".arslan-restored-2", ".arslan-restore-x3", ".arslan-profile-4.lock", ".ARSLAN-Previous-5")
#: Names that only look alike, there and not in the place a restore works in: the user's own.
OWN_FILES = (f"{SUPPORT}/.arslan-notes", f"{SUPPORT}/arslan-previous-1", "work/.arslan-previous-1", ".arslan-previous-1")


@pytest.fixture
def home(packaged):  # noqa: F811
    """The data folder kept on another disk (a link in the usual place), a restore's folders at both ends."""
    data, disk = packaged / SUPPORT / "Arslan", packaged.parent / "disk/Arslan"
    disk.parent.mkdir()
    data.rename(disk)
    data.symlink_to(disk)
    for where in (data.parent, disk.parent):
        for name in KEPT:
            if name.endswith(".lock"):
                (where / name).write_text("original needle")
            else:
                (where / name).mkdir()
                (where / name / "arslan.db").write_text("original needle")
    for name in OWN_FILES:
        (packaged / name).mkdir(parents=True)
        (packaged / name / "a.txt").write_text("original needle")
    return packaged


def _kept(home) -> list[Path]:
    return [where / name for where in (home / SUPPORT, home.parent / "disk") for name in KEPT]


# ── the file tools ───────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_file_tools_neither_read_nor_change_what_a_restore_keeps(home):
    await _mode("full_access")
    for folder in _kept(home)[:len(KEPT)]:
        file = folder if folder.is_file() else folder / "arslan.db"
        read = await _read("read_file", {"path": str(file)})
        assert read["ok"] is False and "Arslan's own data" in read["error"], (file, read)
        for tool in ("write_file", "edit_file"):
            result, frames = await _gate(tool, str(file), home)
            assert result["ok"] is False and not frames and "Arslan's own data" in result["error"], (tool, file, result)
            assert (await _execute(tool, str(file)))["ok"] is False
        assert (await _read("list_dir", {"path": str(folder)}))["ok"] is False
        assert file.read_text() == "original needle"
    new = home / SUPPORT / ".arslan-restored-new/arslan.db"           # nor one that isn't there yet
    assert "Arslan's own data" in (await _execute("write_file", str(new)))["error"] and not new.parent.exists()
    for name in OWN_FILES:
        assert (await _read("read_file", {"path": str(home / name / "a.txt")}))["ok"], name
        assert (await _execute("edit_file", str(home / name / "a.txt")))["ok"], name


async def test_a_listing_and_a_search_leave_it_out(home):
    listed = await _read("list_dir", {"path": str(home / SUPPORT)})
    names = {e["name"] for e in listed["entries"]}
    assert listed["ok"] and not names & set(KEPT) and "arslan-previous-1" in names, names
    for where in (home / SUPPORT, home):
        found = await _read("search_files", {"query": "needle", "path": str(where)})
        assert not [m for m in found["matches"] for name in KEPT if f"{SUPPORT}/{name}" in m["path"]], found
        assert [m["path"] for m in found["matches"] if "arslan-previous-1" in m["path"]] or where == home, found
    found = await _read("search_files", {"glob": "*previous*", "path": str(home / SUPPORT)})
    assert "arslan-previous-1" in str(found) and not [name for name in KEPT if name in str(found)], found


def test_the_window_shows_nothing_of_a_link_into_it(home):
    (home / "work/plain.txt").write_text("original needle")
    for n, file in enumerate((_kept(home)[0] / "arslan.db", home / "work/plain.txt")):
        (home / f"work/link{n}").symlink_to(file)
    entries = {e["name"]: e["bytes"] for e in file_reader.listing(str(home / "work"), [home])["entries"]}
    assert entries["link0"] is None and entries["link1"] == len("original needle")


def test_the_descriptor_of_a_file_in_it_is_refused_too(home):
    """What was opened is judged by the place it has then: a folder swapped in after the look by name."""
    for folder in _kept(home):
        file = folder if folder.is_file() else folder / "arslan.db"
        with pytest.raises(workspace_paths.ArslanData):
            workspace_paths._refuse_arslan_data(file, file, [home, home.parent], verb="read")


# ── deletes ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_delete_of_the_link_or_of_what_a_restore_keeps_is_refused(home):
    link = home / SUPPORT / "Arslan"
    for target in (link, link.parent, *_kept(home), _kept(home)[0] / "arslan.db"):
        assert delete_to_trash.touches_protected(target), target
        assert delete_to_trash.reach(f"rm -rf '{target}'", home).protected, target
    for target in (link, link.parent):
        assert delete_to_trash.held_identity(os.lstat(target)), target
    into = os.open(home / "work", os.O_RDONLY)
    for target in (link, *_kept(home), _kept(home)[0] / "arslan.db"):        # nor moved, by its open folder
        folder = os.open(target.parent, os.O_RDONLY)
        with pytest.raises(PermissionError, match="Arslan's own data"):
            delete_to_trash.move_held(folder, target.name, into, ["away"])
        os.close(folder)
    os.close(into)
    for line in (f"rm -rf {SUPPORT}/{KEPT[0]}/*".replace(" S", "\\ S"), "rm -rf ~/Library/Application\\ Support/*lan"):
        for work in (home, home / "work"):
            assert delete_to_trash.reach(line.replace("rf L", f"rf {home}/L"), work).protected, (line, work)
    for line in ("rm -rf .arslan-prev*", "rm -rf Arsl*", "cd /; rm -rf ~/Library/Application\\ Support/.arslan-r*"):
        assert delete_to_trash.reach(line, home / SUPPORT).protected, line
    for name in OWN_FILES:
        assert not delete_to_trash.touches_protected(home / name), name
        found = delete_to_trash.reach(f"rm -rf '{home / name}'", home)
        assert not found.protected and not found.outside, name


def test_a_folder_above_a_link_is_held_itself_and_what_is_beside_it_isnt(home, tmp_path):
    """~/Library as the link: it stays; a file of the user's in the folder it leads to is the user's."""
    moved = tmp_path.resolve() / "Library"
    (home / "Library").rename(moved)
    (home / "Library").symlink_to(moved)
    (moved / "mine").mkdir()
    assert home / "Library" in command_sandbox.arslan_links()
    assert delete_to_trash.reach("rm -rf ~/Library", home).protected
    assert not delete_to_trash.reach("rm -rf ~/Library/mine", home).protected
    assert not delete_to_trash.touches_protected(moved / "mine")


def test_the_trash_tool_refuses_them(home):
    link = home / SUPPORT / "Arslan"
    for work in (home, home / "work"):
        for target in (link, link.parent, *_kept(home), _kept(home)[0] / "arslan.db"):
            (item,) = move_to_trash.judge([str(target)], work)
            assert item.verdict == move_to_trash.REFUSED and "Arslan's own data" in item.why, (work, target, item.why)
    (item,) = move_to_trash.judge([str(home.parent / "disk")], home / "work")
    assert item.verdict == move_to_trash.REFUSED and "Arslan's own data" in item.why
    (home / "work/link").symlink_to(home / "work/.arslan-previous-1")
    for name in ("link", ".arslan-previous-1"):
        (item,) = move_to_trash.judge([str(home / "work" / name)], home / "work")
        assert item.verdict == move_to_trash.INSIDE, (name, item.why)


def test_a_data_folder_link_in_the_work_folder_is_refused_by_the_trash_tool_as_the_way_there(home, monkeypatch):
    """Where a link in the work folder is otherwise an ordinary item."""
    link = home / "work/in/data"
    link.parent.mkdir()
    link.symlink_to(home.parent / "disk/Arslan")
    assert move_to_trash.judge([str(link)], home / "work")[0].verdict == move_to_trash.INSIDE
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(link))
    (item,) = move_to_trash.judge([str(link)], home / "work")
    assert item.verdict == move_to_trash.REFUSED and item.why == "it is the way to Arslan's own data"
    (item,) = move_to_trash.judge([str(link.parent)], home / "work")
    assert item.verdict == move_to_trash.REFUSED and item.why == "it holds Arslan's own data"


# ── the others that ask what is Arslan's ─────────────────────────────────────────────────────────────────────────

def test_the_other_readers_close_what_a_restore_keeps(home):
    ids = file_reader._closed_ids()
    for folder in _kept(home):
        file = folder if folder.is_file() else folder / "arslan.db"
        assert project_folders._protected(folder) == "it is Arslan's own data", folder
        assert folder in folder_rules._shut() and folder in checkpoints._protected() and folder in project_verify._closed()
        assert folder in command_sandbox.closed_classes()["Arslan's data"]
        assert project_folders.holds(file, ids), file
        with pytest.raises(file_reader.NotReadable):
            file_reader.read_bytes(str(file), [home, home.parent])
    assert project_folders._protected(home / "work/.arslan-previous-1") is None


# ── the names, and the profiles' text ────────────────────────────────────────────────────────────────────────────

def test_the_names_a_restore_makes_are_the_ones_closed():
    """Every `.arslan-<what>-` the server and the desktop app make beside the data folder is on the list."""
    made = set()
    for name in ("server/services/profile_activation.py", "server/services/data_profile_lock.py",
                 "server/services/backup.py", "desktop/src-tauri/src/recovery_ui.rs"):
        found = set(re.findall(r"\.arslan-[a-z]+-", (ROOT / name).read_text()))
        assert found, name
        made |= found
    assert made == set(command_sandbox._RESTORE_NAMES)


def _profiles(home):
    work, temp = home / "work", home.parent / "t"
    temp.mkdir(exist_ok=True)
    return {"sandbox": command_sandbox.commands_profile(work, temp=temp),
            "sandbox at home": command_sandbox.commands_profile(home, temp=temp),
            "floor": command_sandbox.minimal_profile(), "floor offline": command_sandbox.minimal_profile(offline=True),
            "MCP": capability_sandbox.profile(root=home.parent / "server", folders=[str(home)], network=False, read=[])}


@pytest.fixture
def temp_root(home, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(home.parent))
    (home.parent / "server").mkdir()
    return home


def test_every_profile_names_the_link_and_the_names_beside_both_ends(temp_root):
    home = temp_root
    link = f'(literal "{home / SUPPORT / "Arslan"}")'
    for kind, text in _profiles(home).items():
        held = [line for line in text.splitlines() if line.startswith("(deny file-write*") and link in line]
        assert held if kind != "sandbox" else True, kind             # its work folder holds no link
        for rule in ("(deny file-read* file-write*", "(deny network-outbound"):
            lines = [line for line in text.splitlines() if line.startswith(rule)]
            for one in command_sandbox.restore_filters():
                assert any(one in line for line in lines), (kind, rule, one)
        allowed = "".join(line for line in text.splitlines() if line.startswith("(allow"))
        assert ".arslan-" not in allowed.casefold().replace("[aa]", "a")


def test_no_such_folder_is_allowed_for_a_command(temp_root, monkeypatch):
    home = temp_root
    monkeypatch.setattr(command_sandbox, "SYSTEM_FOLDERS", ())
    own = home / OWN_FILES[-1]                              # the control: the same name in another place
    assert str(own) in command_sandbox.commands_profile(home / "work", allowed=[own])
    with pytest.raises(ValueError, match="protected or closed"):
        command_sandbox.commands_profile(home / "work", allowed=[_kept(home)[0]])


def test_both_ends_of_every_data_folder_are_where_a_restore_works(home, monkeypatch):
    """The installed app's place too when the data folder is set to another one."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "work/data"))
    assert set(command_sandbox._beside_the_data()) == {home / "work", home / SUPPORT, home.parent / "disk"}


def test_a_data_folder_with_no_link_adds_the_one_pattern_and_no_link(packaged):  # noqa: F811
    """The usual Mac: spelled and resolved are one, so each rule stands once."""
    support = packaged / SUPPORT
    assert command_sandbox.arslan_links() == [] and command_sandbox._beside_the_data() == [support]
    (one,) = command_sandbox.restore_filters()
    assert command_sandbox.restore_folders() == []
    depth = len(support.parts) - 1
    assert one == (f'(require-all (subpath "{support}") (regex #"^{"/[^/]+" * depth}/'
                   "([.][Aa][Rr][Ss][Ll][Aa][Nn]-[Pp][Rr][Ee][Vv][Ii][Oo][Uu][Ss]-"
                   "|[.][Aa][Rr][Ss][Ll][Aa][Nn]-[Rr][Ee][Ss][Tt][Oo][Rr][Ee][Dd]-"
                   "|[.][Aa][Rr][Ss][Ll][Aa][Nn]-[Rr][Ee][Ss][Tt][Oo][Rr][Ee]-"
                   '|[.][Aa][Rr][Ss][Ll][Aa][Nn]-[Pp][Rr][Oo][Ff][Ii][Ll][Ee]-)"))')
    held = command_sandbox.held_ancestors([packaged], command_sandbox.arslan_protected())
    assert held == command_sandbox.held_ancestors([packaged], command_sandbox.arslan_protected(),
                                                  links=command_sandbox.arslan_links())


def test_the_links_on_the_way_to_a_path(tmp_path):
    top = tmp_path.resolve()
    (top / "real/deep").mkdir(parents=True)
    (top / "one").symlink_to("two")                      # relative, and a link to a link
    (top / "two").symlink_to(top / "real")
    (top / "real/up").symlink_to("../real/deep")
    (top / "loop").symlink_to("loop")
    (top / "gone").symlink_to(top / "nowhere/x")
    ways = sandbox_profile.links_on_the_way
    assert ways(top / "real/deep") == [] and ways(top / "real/missing/x") == []
    assert ways(top / "one/up/x") == [top / "one", top / "two", top / "real/up"]
    (top / "slashes").symlink_to(f"/{top}/two/up")       # the root of such a path is `//` to Python
    assert ways(top / "slashes") == [top / "slashes", top / "two", top / "real/up"]
    assert ways(top / "loop") == [top / "loop"] and ways(top / "gone") == [top / "gone"]
    assert command_sandbox.held_ancestors([top], [], links=[top / "one"]) == [top, top / "one"]
    assert command_sandbox.held_ancestors([top / "real"], [], links=[top / "one"]) == []      # not where it may write


# ── the same disk by its other name ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def disk(tmp_path, monkeypatch):
    """A stand-in for `/System/Volumes/Data`: a folder that shows some of the others at their own place."""
    top = tmp_path.resolve()
    (top / "disk").mkdir()
    monkeypatch.setattr(sandbox_profile, "_DATA_DISK", f"{top}/disk/")
    monkeypatch.setattr(sandbox_profile, "_TOP", top)
    return top


def test_a_rule_drops_the_disk_only_where_the_path_without_it_is_the_same_place(disk):
    (disk / "own").mkdir()
    (disk / "disk/other").mkdir()                      # on that disk only
    (disk / "disk/twice").mkdir()
    (disk / "twice").mkdir()                           # another folder of that name
    said = sandbox_profile.reported
    for path in ("disk/other/x", "disk/twice/x", "disk/missing/x", "disk", "own/x", "missing"):
        assert said(disk / path) == disk / path, path
        assert sandbox_profile.literal(disk / path) == f'(literal "{disk / path}")', path


@pytest.mark.macos
@macos
def test_a_rule_names_a_place_as_the_kernel_does(tmp_path):
    top = tmp_path.resolve()
    (top / "there").mkdir()
    (top / "link").symlink_to("there")
    for name in ("there", "there/not/yet", "link", ""):
        for disk in ("/System/Volumes/Data", "/system/VOLUMES/data"):
            path, spelled = top / name, Path(f"{disk}{top}/{name}")
            assert sandbox_profile.reported(spelled) == path == sandbox_profile.reported(path)
            assert sandbox_profile.subpath(spelled) == sandbox_profile.subpath(path)
            assert sandbox_profile.literal(str(spelled)) == sandbox_profile.literal(path)
            assert sandbox_profile.beside(spelled, "x") == sandbox_profile.beside(path, "x")
    for path in ("/System/Volumes/Data", "/System/Volumes/Data/arslan-not-there/x", "/System/Volumes/Preboot/x"):
        assert sandbox_profile.reported(Path(path)) == Path(path)
    (top / "far").symlink_to(f"/System/Volumes/Data{top}/link")
    assert sandbox_profile.links_on_the_way(top / "far/x") == [top / "far", top / "link"]


@pytest.mark.macos
@macos
def test_arslans_own_places_go_by_the_same_spelling_in_its_tools(home, monkeypatch):
    """A list compared by path (a checkpoint's) finds them too."""
    link = home / SUPPORT / "Arslan"
    link.unlink()
    link.symlink_to(f"/System/Volumes/Data{home.parent}/disk/Arslan")
    assert home.parent / "disk/Arslan" in command_sandbox.arslan_protected()
    assert set(_kept(home)) <= set(checkpoints._protected()) and home.parent / "disk/Arslan" in checkpoints._protected()
    for folder in (home.parent / "disk/Arslan", *_kept(home)):
        assert delete_to_trash.reach(f"rm -rf '{folder}'", home).protected, folder


# ── the data folder in use bears such a name ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("below", ["", "in"])
def test_the_data_folder_in_use_isnt_one_a_restore_keeps(packaged, monkeypatch, below):  # noqa: F811
    live = packaged / SUPPORT / KEPT[0] / below
    live.mkdir(parents=True)
    (packaged / SUPPORT / KEPT[1]).mkdir()
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(live))
    kept = [packaged / SUPPORT / KEPT[1], *([live.parent] if below else [])]
    assert sorted(command_sandbox.restore_folders()) == sorted(kept)
    assert not command_sandbox.in_a_restore(live) and not command_sandbox.in_a_restore(live / "x")
    assert all(command_sandbox.in_a_restore(one) for one in (*kept, kept[0] / "x", live.with_name(".arslan-previous-0a1bc")))
    but = f'(require-not (subpath "{live}"))'
    assert [but in one for one in command_sandbox.restore_filters()].count(True) == 1
    for target in (live, live / "x", *kept):                              # closed all the same, as the data folder is
        assert delete_to_trash.touches_protected(target), target
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(packaged / SUPPORT / "Arslan"))
    assert not [one for one in command_sandbox.restore_filters() if "require-not" in one]


# ── one look for one line ────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line", ["rm -f {files}", "rm -f {globs}", "rm -f {kept}", "rm -f {own}", "rm -rf {files} {kept} {own} {globs}"])
def test_a_line_of_deletes_looks_arslans_places_up_once(home, monkeypatch, line):
    counted = dict.fromkeys(("arslan_protected", "arslan_links", "_beside_the_data", "restore_folders"), 0)
    for name in counted:
        def count(*args, _real=getattr(command_sandbox, name), _name=name):
            counted[_name] += 1
            return _real(*args)
        monkeypatch.setattr(command_sandbox, name, count)
    support = str(home / SUPPORT).replace(" ", "\\ ")

    def looked(n: int) -> dict:
        counted.update(dict.fromkeys(counted, 0))
        found = delete_to_trash.reach(line.format(
            files=" ".join(f"{home.parent}/f{i}" for i in range(n)), globs=" ".join(f"{support}/z{i}*" for i in range(n)),
            kept=" ".join(f"{support}/.arslan-previous-{i}" for i in range(n)),
            own=" ".join(f"{home.parent}/.arslan-previous-{i}" for i in range(n))), home / "work")
        assert not found.unsure and bool(found.protected) == ("{kept}" in line)
        return dict(counted)
    one, many = looked(1), looked(30)
    assert one == many and many["arslan_links"] == 1 and many["restore_folders"] <= 1, (one, many)


# ── a folder that can be entered and not listed ──────────────────────────────────────────────────────────────────

# Only macOS opens a path whole; elsewhere `root_pin.open_folder` opens each folder on the way, which this one refuses.
@pytest.mark.macos
@macos
@pytest.mark.skipif(os.geteuid() == 0, reason="root lists every folder")
def test_what_a_restore_keeps_is_known_where_its_folder_cant_be_listed(home):
    """The project check, the rules reader, a checkpoint, a verify run and the tool that moves to the Trash."""
    parent = home.parent / "disk"
    folder, own = parent / KEPT[0], parent / "own"
    for one in (folder, own):
        (one / "sub").mkdir(parents=True)
        for where in (one, one / "sub"):
            (where / "AGENTS.md").write_text("a rule")

    def known(one: Path) -> dict[str, bool]:
        fd = root_pin.open_folder(str(one))
        try:
            return {"project": project_folders._protected(one) == "it is Arslan's own data",
                    "rules": not folder_rules._found(one, home, None)[0],
                    "checkpoint": checkpoints._skip_dir(one, one.name, checkpoints._protected()),
                    "undo": not checkpoints._root_ok(one),
                    "verify": project_verify._overlaps_protected(one), "verify, held": project_verify._inside_closed(fd),
                    "trash": "Arslan's own data" in move_to_trash.judge([str(one)], home / "work")[0].why}
        finally:
            os.close(fd)
    for mode in (0o755, 0o311):
        os.chmod(parent, mode)
        try:
            assert os.access(parent, os.R_OK) == (mode == 0o755)
            for one in (folder, folder / "sub"):
                assert known(one) == dict.fromkeys(known(one), True), (oct(mode), one)
            for one in (own, own / "sub"):
                assert known(one) == dict.fromkeys(known(one), False), (oct(mode), one)
        finally:
            os.chmod(parent, 0o755)
