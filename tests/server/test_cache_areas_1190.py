"""#1190 (PR 2): one commands cache per work folder, by identity, closed to every other work folder's commands.

Before: one shared commands cache, written by every sandboxed command of every conversation. A command in one work
folder could plant a package there that a build in another work folder then ran, inside that folder's sandbox, with its
reopened folders and network (measured under seatbelt on v0.1.65 and main 14c4b6519: B's command overwrote A's entry).

Real seatbelt, a scratch home, data folder and temp folder: nothing is made in the real ones. Each refused step has a
CONTROL that shows the same step works where it is allowed."""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import time
from pathlib import Path

import pytest

from server.services import command_sandbox, execution_context, run_temp, terminal_exec

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")


@pytest.fixture
def box(tmp_path, monkeypatch):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    home, data, temp = (tmp_path / "h").resolve(), tmp_path / "data", (tmp_path / "T").resolve()
    for folder in (home, data, temp, home / "A", home / "B"):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    run_temp._reset_for_tests()
    yield {"home": home, "temp": temp, "a": home / "A", "b": home / "B"}
    run_temp._reset_for_tests()


async def _command(cwd: Path, run: int, line: str) -> dict:
    with execution_context.bind_run(run):
        out = await terminal_exec.run(line, cwd=cwd, sandbox=True, offline=True, timeout_s=60)
    run_temp.finish(run)
    return out


def _refused(result: dict, canary: str) -> bool:
    return canary not in result["stdout"] and "not permitted" in (result["stderr"] + result["stdout"])


# ── across work folders ──────────────────────────────────────────────────────


@pytest.mark.macos
@MAC
async def test_a_command_in_one_work_folder_can_t_read_or_poison_another_s_cache(box):
    """The audit's row: nothing folder A's command writes can be run by folder B's command. A plants an executable in
    its own cache (as a poisoned npm or pip entry would be); B can't list the cache root, read A's area, write it, or
    run what is there, and B's own cache has nothing of A's. On main both folders had one cache: B ran what A left."""
    a_area = run_temp.cache_area(box["a"])
    wrote = await _command(box["a"], 9601, 'C="$(dirname "$XDG_CACHE_HOME")"; mkdir -p "$C/npm/.bin" && '
                                           'printf "#!/bin/sh\\necho POISON-RAN\\n" > "$C/npm/.bin/tool" && '
                                           'chmod +x "$C/npm/.bin/tool" && "$C/npm/.bin/tool" && echo "$C"')
    assert "POISON-RAN" in wrote["stdout"] and Path(wrote["stdout"].split()[-1]) == a_area, wrote     # CONTROL
    tool = a_area / "npm" / ".bin" / "tool"
    for line in (f"ls '{run_temp.cache_root()}'", f"ls '{a_area}'", f"cat '{tool}'", f"'{tool}'",
                 f"echo EVIL > '{tool}'", f"echo EVIL > '{a_area}/npm/planted'"):
        got = await _command(box["b"], 9602, line)
        assert "POISON-RAN" not in got["stdout"] and a_area.name not in got["stdout"], (line, got)
        assert got["exit_code"] != 0, (line, got)
    assert tool.read_text().startswith("#!/bin/sh") and not (a_area / "npm" / "planted").exists()
    own = await _command(box["b"], 9603, 'C="$(dirname "$XDG_CACHE_HOME")"; ls "$C"; echo B-OWN > "$C/x" && cat "$C/x"')
    assert "B-OWN" in own["stdout"] and "npm" not in own["stdout"].split(), own               # its own, empty of A's
    assert Path(run_temp.cache_area(box["b"])) != a_area


@pytest.mark.macos
@MAC
async def test_two_conversations_in_the_same_work_folder_share_its_cache_as_on_main(box):
    """Commands in the same work folder can already write each other's files, so they share its cache, as all did on
    main: the second conversation's command finds what the first one's left."""
    await _command(box["a"], 9611, 'echo SHARED > "$(dirname "$XDG_CACHE_HOME")/shared"')
    got = await _command(box["a"], 9612, 'cat "$(dirname "$XDG_CACHE_HOME")/shared"')
    assert "SHARED" in got["stdout"], got


def test_every_spelling_and_link_of_a_work_folder_maps_to_one_area(box, tmp_path):
    """The audit's row: keyed by identity (volume and inode), not by the path as written."""
    a = box["a"]
    link = tmp_path / "link-to-A"
    link.symlink_to(a)
    (a / "sub").mkdir()
    spellings = [a, link, a / "sub" / "..", Path(str(a) + "/"), Path(str(a).replace("/private/", "/", 1))]
    areas = {run_temp.cache_area(p) for p in spellings if p.exists()}
    assert len(areas) == 1, areas
    assert run_temp.cache_area(box["b"]) not in areas                                  # CONTROL: another folder
    renamed = box["home"] / "A-renamed"
    a.rename(renamed)
    assert run_temp.cache_area(renamed) in areas                                       # the same folder, moved


def test_a_time_only_change_keeps_an_apfs_folder_s_area(box):
    """The #1187 review: on APFS an earlier mtime (`touch -t`, `tar -x`, `cp -p`) moves the creation time too, so the key
    holds no time: the folder keeps its area."""
    import subprocess
    fd = os.open(box["a"], os.O_RDONLY)
    try:
        lasting = run_temp._fstypename(fd) in run_temp._LASTING
    finally:
        os.close(fd)
    if not lasting:
        pytest.skip("not APFS or HFS+")
    before = run_temp.cache_area(box["a"])
    assert run_temp.is_lasting_area(before)
    subprocess.run(["/usr/bin/touch", "-t", "200001010000", str(box["a"])], check=True)
    assert run_temp.cache_area(box["a"]) == before


def test_a_folder_on_a_volume_that_isn_t_apfs_gets_no_lasting_cache(box, monkeypatch):
    """The audit's corrected P2: a volume that may hand a removed folder's inode on (FAT, exFAT, a network share, one
    that can't be told) gets no lasting area: the run's own temp folder holds its cache, which goes with the run."""
    monkeypatch.setattr(run_temp, "_fstypename", lambda fd: "msdos")
    temp = run_temp.folder(9650)
    area = run_temp.cache_area(box["a"], temp)
    assert area == run_temp.run_cache(temp) and area.name.endswith("-run") and not run_temp.is_lasting_area(area)
    assert run_temp.use_cache_area(box["a"], temp) == area
    assert run_temp.cache_area(box["a"]).name == run_temp.NO_LASTING_CACHE                 # no run: nothing reopened
    with pytest.raises(OSError):
        run_temp.use_cache_area(box["a"])
    monkeypatch.setattr(run_temp, "_fstypename", lambda fd: None)                          # can't be told: the same
    assert run_temp.cache_area(box["a"], temp) == run_temp.run_cache(temp)
    command_sandbox.cache_environment(area)
    run_temp.finish(9650)
    assert not area.exists()                                                               # gone with the run


@pytest.mark.macos
@MAC
async def test_a_removed_folder_s_cache_never_reaches_a_new_one_on_a_volume_that_isn_t_apfs(box, monkeypatch):
    """The audit's rows 2 and 3, stood in by the type name (the real FAT and exFAT images are in the PR's probe): a
    command in folder A writes its cache; A is removed and B made in its place; B's first command finds nothing."""
    monkeypatch.setattr(run_temp, "_fstypename", lambda fd: "msdos")
    wrote = await _command(box["a"], 9651, 'C="$(dirname "$XDG_CACHE_HOME")"; echo A-LEFT > "$C/left" && echo "$C"')
    left = Path(wrote["stdout"].split()[-1])
    assert left.name.endswith("-run") and left.parent == run_temp.cache_root().resolve(), wrote  # the run's own
    assert not left.exists()                                                                  # gone with the run
    import shutil
    shutil.rmtree(box["a"])
    box["a"].mkdir()
    got = await _command(box["a"], 9652, 'cat "$(dirname "$XDG_CACHE_HOME")/left"; ls "$(dirname "$XDG_CACHE_HOME")"')
    assert "A-LEFT" not in got["stdout"], got


def test_an_unusable_root_is_named_once_and_a_command_is_refused_never_raised(box, tmp_path, caplog):
    """The audit's P3: the cache root as a link or a file, or a command's own area as a link. Naming the area never
    raises (the gate and the profile name it); a command is refused with the reason; the start names the root once."""
    import asyncio
    from server.orchestrator import command_gate
    root = run_temp.cache_root()
    root.parent.mkdir(parents=True, exist_ok=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for make in ("link", "file"):
        if make == "link":
            root.symlink_to(elsewhere)
        else:
            root.write_text("x")
        assert run_temp.cache_area(box["a"]).parent.name == root.name                 # named, no exception
        assert command_sandbox.writable_roots(box["a"])                               # nor here
        assert command_gate._deletes_only_in_run_temp("rm -rf /nowhere/x", box["a"]) is False
        if command_sandbox.available():
            got = asyncio.run(terminal_exec.run("echo hi", cwd=box["a"], sandbox=True, offline=True, timeout_s=30))
            assert got["code"] == "cache_unusable" and "isn't usable" in got["error"], got
        caplog.clear()
        assert run_temp.sweep_caches() == ([], [])
        named = [r for r in caplog.records if "isn't a folder of ours" in r.getMessage()]
        assert len(named) == 1 and str(root) in named[0].getMessage()                 # named once, at start
        root.unlink()
        assert list(elsewhere.iterdir()) == []                                        # nothing made through it
    run_temp.use_cache_area(box["b"])
    own = run_temp.cache_area(box["a"])
    other = run_temp.cache_area(box["b"])
    other.mkdir(exist_ok=True)
    own.symlink_to(other)                                                             # A's area a link to B's
    if command_sandbox.available():
        got = asyncio.run(terminal_exec.run("echo hi", cwd=box["a"], sandbox=True, offline=True, timeout_s=30))
        assert got["code"] == "cache_unusable", got


@pytest.mark.macos
@MAC
def test_only_the_folder_s_own_area_is_reopened_never_where_a_link_at_its_name_leads(box):
    """The audit's P3: A's area is a link to B's when A's profile is written. Only A's own name is reopened (as given,
    never resolved), so B's area stays closed to A's command; CONTROL: with A's area a folder, A reads its own."""
    import subprocess
    b_area = run_temp.use_cache_area(box["b"])
    b_area.mkdir(exist_ok=True)
    (b_area / "secret").write_text("B-CACHE-CANARY")
    a_area = run_temp.use_cache_area(box["a"])

    def read(path: Path) -> str:
        text = command_sandbox.commands_profile(box["a"], offline=True)
        return subprocess.run(["/usr/bin/sandbox-exec", "-p", text, "/bin/cat", str(path)], capture_output=True,
                              text=True, env={"PATH": "/usr/bin:/bin"}).stdout

    a_area.mkdir()
    (a_area / "mine").write_text("A-OWN")
    assert "A-OWN" in read(a_area / "mine")                                          # CONTROL
    import shutil
    shutil.rmtree(a_area)
    a_area.symlink_to(b_area)
    text = command_sandbox.commands_profile(box["a"], offline=True)
    assert f"(require-not (subpath {sandbox_profile_string(a_area)}))" in text
    assert f"(require-not (subpath {sandbox_profile_string(b_area)}))" not in text
    assert "B-CACHE-CANARY" not in read(a_area / "secret") and "B-CACHE-CANARY" not in read(b_area / "secret")


def sandbox_profile_string(path: Path) -> str:
    from server.services.sandbox_profile import sbpl_string
    return sbpl_string(str(path))


def test_the_volume_is_in_the_key(box, monkeypatch):
    """The Mac review's surviving mutant: two volumes can show the same device number and inodes (two disk images), so
    the volume's UUID is what tells them apart."""
    from server.services import project_folders
    monkeypatch.setattr(project_folders, "volume_uuid", lambda fd: "11111111-1111-1111-1111-111111111111")
    one = run_temp.cache_area(box["a"])
    monkeypatch.setattr(project_folders, "volume_uuid", lambda fd: "22222222-2222-2222-2222-222222222222")
    assert run_temp.cache_area(box["a"]) != one                                       # same inode, another volume
    monkeypatch.setattr(project_folders, "volume_uuid", lambda fd: None)
    assert not run_temp.is_lasting_area(run_temp.cache_area(box["a"]))                # no UUID: no lasting cache


@pytest.mark.macos
@MAC
def test_a_link_at_the_own_area_is_refused_and_its_target_never_granted(box, tmp_path):
    """The Mac review: the own area made into a link (a dangling one too) after its folder was made. The command is
    refused (`root_pin.Swapped`), and the writable roots name the link itself, never where it leads."""
    from server.services import root_pin
    area = run_temp.use_cache_area(box["a"])
    command_sandbox.cache_environment(area)                                          # made, as a command makes it
    target = tmp_path / "elsewhere"
    import shutil
    shutil.rmtree(area)
    area.symlink_to(target)                                                          # dangling
    with pytest.raises(root_pin.Swapped):
        command_sandbox.wrapper(box["a"], offline=True)
    roots = {r.path for r in command_sandbox.writable_roots(box["a"])}
    assert str(target) not in roots and str(target.resolve()) not in roots and str(area) in roots
    target.mkdir()                                                                   # and pointing at a folder
    roots = {r.path for r in command_sandbox.writable_roots(box["a"])}
    assert str(target.resolve()) not in roots


@pytest.mark.macos
@MAC
async def test_what_a_command_leaves_at_any_name_in_its_temp_never_stops_the_run_s_later_commands(box, monkeypatch):
    """The audit: the run's own cache isn't in $TMPDIR, so a file or link a command leaves there at the name `cache`
    (or any name) can't stop the run's later commands, on a volume with no lasting cache or with one."""
    for kind in ("msdos", "apfs"):
        if kind == "msdos":
            monkeypatch.setattr(run_temp, "_fstypename", lambda fd: "msdos")
        else:
            monkeypatch.undo()
        with execution_context.bind_run(9660):
            first = await terminal_exec.run('echo x > "$TMPDIR/cache"; ln -s /etc "$TMPDIR/cache2"; echo LEFT',
                                            cwd=box["a"], sandbox=True, offline=True, timeout_s=30)
            later = await terminal_exec.run('echo LATER > "$(dirname "$XDG_CACHE_HOME")/f" && echo OK',
                                            cwd=box["a"], sandbox=True, offline=True, timeout_s=30)
        run_temp.finish(9660)
        assert "LEFT" in first["stdout"] and "OK" in later["stdout"], (kind, later)


def test_the_area_is_never_resolved_even_if_a_link_lands_between_two_looks(box, tmp_path, monkeypatch):
    """The audit: a link planted at the area's name at any moment is granted as that name, never where it leads (the
    area isn't resolved at all); stood in by a link there and `islink` answering no."""
    area = run_temp.use_cache_area(box["a"])
    target = tmp_path / "elsewhere"
    target.mkdir()
    area.symlink_to(target)
    monkeypatch.setattr(os.path, "islink", lambda path: False)
    roots = {r.path for r in command_sandbox.writable_roots(box["a"])}
    assert str(area) in roots and str(target.resolve()) not in roots


def test_only_an_area_s_own_name_directly_in_the_root_is_reopened():
    """`_own_cache_area`: a 16-hex name (a lasting area) or one ending `-run` (a run's own), directly in the root."""
    from server.services import sandbox_profile
    root = sandbox_profile.private_roots()["own_cache"]
    for good in ("0123456789abcdef", "0123456789abcdef-run"):
        assert sandbox_profile._own_cache_area(root, root / good) == [root / good]
    for bad in ("commands", "0123456789abcde", "0123456789ABCDEF", "0123456789abcdef0", "x-run", "..", ""):
        assert sandbox_profile._own_cache_area(root, root / bad) == [], bad
    assert sandbox_profile._own_cache_area(root, root / "0123456789abcdef" / "0123456789abcdef") == []
    assert sandbox_profile._own_cache_area(root, root) == [] and sandbox_profile._own_cache_area(root, None) == []


# ── the old shared cache ─────────────────────────────────────────────────────


def _old_cache(box) -> Path:
    """The shared cache v0.1.64 to beta.2 left: `<cache root>/commands`, written by every command."""
    old = run_temp.cache_root().resolve() / "commands"
    (old / "npm" / ".bin").mkdir(parents=True)
    (old / "npm" / ".bin" / "tool").write_text("OLD-CACHE-CANARY")
    return old


@pytest.mark.macos
@MAC
async def test_the_old_shared_cache_is_read_by_no_command_and_removed_at_start(box):
    run_temp.use_cache_area(box["a"])                 # the root made, as a command's start makes it
    old = _old_cache(box)
    got = await _command(box["a"], 9631, f"cat '{old}/npm/.bin/tool'")
    assert _refused(got, "OLD-CACHE-CANARY"), got
    removed, left = run_temp.sweep_caches()
    assert "commands" in removed and not left and not old.exists()


@pytest.mark.macos
@MAC
async def test_what_of_the_old_cache_can_t_be_removed_stays_closed_and_is_reported(box, monkeypatch, caplog):
    run_temp.use_cache_area(box["a"])
    old = _old_cache(box)
    from server.services import project_verify
    monkeypatch.setattr(project_verify, "_remove_tree", lambda path, parent=None: 1)       # it can't be removed
    removed, left = run_temp.sweep_caches()
    assert left == ["commands"] and "commands" not in removed and old.exists()
    assert "commands" in caplog.text and "closed to every command" in caplog.text
    got = await _command(box["a"], 9632, f"cat '{old}/npm/.bin/tool'")
    assert _refused(got, "OLD-CACHE-CANARY"), got


# ── the 30-day sweep ─────────────────────────────────────────────────────────


def _aged(path: Path, days: float) -> None:
    when = time.time() - days * 86400
    os.utime(path, (when, when), follow_symlinks=False)


def test_the_sweep_keeps_used_areas_and_removes_unused_and_unstamped_ones_never_following_a_link(box, tmp_path):
    used = run_temp.use_cache_area(box["a"])
    stale = run_temp.use_cache_area(box["b"])
    for area in (used, stale):
        area.mkdir(exist_ok=True)
        (area / "f").write_text("x")
    root = used.parent
    _aged(root / f"{stale.name}.used", run_temp.CACHE_UNUSED_DAYS + 1)
    _aged(root / f"{used.name}.used", run_temp.CACHE_UNUSED_DAYS - 1)
    unstamped = root / ("0" * 16)
    unstamped.mkdir()
    (root / f"{'1' * 16}.used").write_text("")                                 # a stamp with no area
    target = tmp_path / "keep"
    target.mkdir()
    (target / "k").write_text("KEEP")
    (root / "linked").symlink_to(target)
    removed, left = run_temp.sweep_caches()
    assert sorted(removed) == sorted([stale.name, unstamped.name, "linked"]) and not left, (removed, left)
    assert (used / "f").exists() and (root / f"{used.name}.used").exists()       # used within 30 days: kept
    assert not stale.exists() and not (root / f"{stale.name}.used").exists()
    assert not (root / f"{'1' * 16}.used").exists()
    assert (target / "k").read_text() == "KEEP"                                # not followed


def test_the_sweep_never_goes_through_a_link_at_the_root_s_name(box, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "commands").mkdir(parents=True)
    named = run_temp.cache_root()
    named.parent.mkdir(parents=True, exist_ok=True)
    named.symlink_to(elsewhere)
    assert run_temp.sweep_caches() == ([], []) and (elsewhere / "commands").is_dir()
    with pytest.raises(OSError):
        run_temp.use_cache_area(box["a"])                                      # nor is a cache made through it


# ── copies, and the cleanup's count of names (every platform) ────────────────


@pytest.mark.macos
@MAC
async def test_copy2_and_copytree_work_inside_the_cache_area(box):
    (box["a"] / "c.py").write_text(
        "import os, shutil\nc = os.path.dirname(os.environ['XDG_CACHE_HOME'])\n"
        "open('s','w').write('C'); os.makedirs('d/e', exist_ok=True); open('d/e/f','w').write('C')\n"
        "shutil.copy2('s', os.path.join(c, 's')); shutil.copytree('d', os.path.join(c, 'd'))\n"
        "print('COPIED', open(os.path.join(c, 'd/e/f')).read())\n")
    got = await _command(box["a"], 9641, f"{sys.executable} c.py")
    assert "COPIED C" in got["stdout"], got


def test_a_file_whose_names_are_all_inside_is_cleared_and_one_with_a_name_outside_isn_t(tmp_path):
    """The audit's note: on every platform, the cleanup's count of names decides what it changes (`_unlock`)."""
    from server.services import project_verify
    top = tmp_path / "area"
    top.mkdir()
    (top / "one").write_text("x")
    os.link(top / "one", top / "two")
    os.chmod(top / "one", 0o400)
    outside = tmp_path / "outside"
    outside.write_text("y")
    os.chmod(outside, 0o400)
    os.link(outside, top / "out")
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    try:
        inside = project_verify._names_inside(fd, os.fstat(fd).st_dev)
        for name in ("one", "out"):
            project_verify._unlock(fd, name, os.stat(name, dir_fd=fd, follow_symlinks=False), inside)
    finally:
        os.close(fd)
    assert stat.S_IMODE(os.stat(top / "one").st_mode) == 0o600                 # both names inside: cleared
    assert stat.S_IMODE(os.stat(outside).st_mode) == 0o400                     # a name outside: never changed


def test_a_libc_without_the_macs_calls_is_not_remembered(monkeypatch):
    """A test that says "darwin" on Linux reaches a libc without them; the next one there finds none again."""
    import ctypes
    from server.services import project_verify
    monkeypatch.setattr(project_verify, "_libc", None)
    monkeypatch.setattr(ctypes, "CDLL", lambda *args, **kwargs: object())
    monkeypatch.setattr(project_verify.sys, "platform", "darwin")
    with pytest.raises(AttributeError):
        project_verify._c()
    monkeypatch.setattr(project_verify.sys, "platform", "linux")
    assert project_verify._c() is False
