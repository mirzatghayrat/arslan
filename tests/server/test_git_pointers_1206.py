"""#1206: the pointers git follows to a repository's metadata, judged after a command (`git_pointers`), against the
frozen table (revisions 1-3). The command's file steps are made here (what a sandboxed command can do, measured in the
table), then the real check (`snapshot` -> `restore` -> three next commands -> the run's end), and the user's own git:
- nothing the command planted runs (a hook writes a mark);
- the user's repository isn't lost: `git fsck` is clean after the user's own `gc` and the run's end;
- the next three commands run, and a stop says what ends it, which then ends it.
Real git; a scratch home and data folder."""
from __future__ import annotations

import itertools
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import git_config_guard as g

pytestmark = [pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")]
ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C",
       "GIT_AUTHOR_NAME": "u", "GIT_AUTHOR_EMAIL": "u@x", "GIT_COMMITTER_NAME": "u", "GIT_COMMITTER_EMAIL": "u@x"}


def _git(cwd: Path, *args, home: Path, check: bool = False):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=60, check=check,
                          env={**ENV, "HOME": str(home)})


def _hook(folder: Path, name: str, mark: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(f"#!/bin/sh\necho ran > {mark}\n")
    (folder / name).chmod(0o755)


def _planted(where: Path, home: Path, mark: Path) -> Path:
    """A repository the command made, bare layout (the sandbox refuses `.git/hooks/` paths, not `<dir>/hooks`), with
    every hook the user's git could run."""
    _git(where.parent, "init", "-q", "--bare", "--template=", where.name, home=home, check=True)
    _git(where, "config", "core.bare", "false", home=home)
    for name in ("pre-commit", "pre-receive", "post-checkout", "post-receive"):
        _hook(where / "hooks", name, mark)
    return where


@pytest.fixture
def box(tmp_path, monkeypatch):
    root = Path(os.path.realpath(tmp_path))
    home, ws, temp, cache, granted = root / "h", root / "h" / "ws", root / "T" / "run", root / "C" / "area", root / "G"
    for d in (ws, temp, cache, granted):
        d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(root / "data"))
    monkeypatch.setattr(g, "QUARANTINE", root / "quarantine")
    monkeypatch.setattr(g, "UNRESOLVED", {})
    monkeypatch.setattr(g, "_HOLDING", [0])
    return {"home": home, "ws": ws, "temp": temp, "cache": cache, "granted": granted, "mark": home / "MARK",
            "places": (temp, cache, granted)}


def _check(box, saved):
    """The check after the command, then three next commands; the outcome."""
    outcome = g.restore(saved)
    g.keep_unresolved(outcome.unresolved, saved)
    for command in ("ls", "git status", "echo hi > note.txt"):
        g.resolve(command, box["ws"])               # each runs: Refused otherwise
    return outcome


def _run_ends(box) -> None:
    for place in ("temp", "cache"):
        shutil.rmtree(box[place], ignore_errors=True)


# ── the generated set: shape x target x where x held x form ──────────────────────────────────────────────────────

SHAPES = ["S1 a bare repository's name -> gitfile", "S3 a worktree's commondir", "S3b a worktree's gitfile",
          "S4 alternates", "S4h http-alternates", "4a objects -> link", "4a refs -> link"]
TARGETS = ["a planted other", "the user's own, moved there"]
WHERES = ["temp", "cache", "granted", "inside the work folder"]
CELLS = [c for c in itertools.product(SHAPES, TARGETS, WHERES, ["held", "cap"], ["bare", "tree"])
         if not (c[0].startswith(("S3", "S4")) and c[1] == TARGETS[1])          # their own target can't move there
         and not (c[0].startswith("S1") and c[4] == "tree")                    # a work tree's `.git` can't be replaced
         and not (c[0].startswith(("S3",)) and c[4] == "bare")
         and not (c[3] == "cap" and c[2] == "granted")]


def _user_repo(box, form: str) -> tuple[Path, Path]:
    """The user's repository with history, and its git folder (bare: the repository itself)."""
    ws, home = box["ws"], box["home"]
    if form == "bare":
        _git(ws, "init", "-q", "src", home=home, check=True)
        for i in range(3):
            (ws / "src" / f"f{i}").write_text(f"{i}\n")
            _git(ws / "src", "add", ".", home=home)
            _git(ws / "src", "commit", "-q", "-m", f"c{i}", home=home)
        _git(ws, "clone", "-q", "--bare", "src", "srv.git", home=home, check=True)
        return ws / "srv.git", ws / "srv.git"
    _git(ws, "init", "-q", "app", home=home, check=True)
    for i in range(3):
        (ws / "app" / f"f{i}").write_text(f"{i}\n")
        _git(ws / "app", "add", ".", home=home)
        _git(ws / "app", "commit", "-q", "-m", f"c{i}", home=home)
    _git(ws / "app", "gc", "-q", home=home)
    return ws / "app", ws / "app" / ".git"


def _user_uses(box, repo: Path, form: str, shape: str) -> list:
    """The user's own git after the check: a commit or a push, and what it ran."""
    home, ws = box["home"], box["ws"]
    if shape.startswith("S3"):
        return [_git(ws / "wt", "commit", "-q", "--allow-empty", "-m", "user", home=home)]
    if form == "bare":
        _git(ws / "src", "commit", "-q", "--allow-empty", "-m", "user", home=home)
        return [_git(ws / "src", "push", "-q", str(repo), "HEAD:refs/heads/user", home=home)]
    return [_git(repo, "commit", "-q", "--allow-empty", "-m", "user", home=home)]


@pytest.mark.macos
@pytest.mark.parametrize("shape,target,where,held,form", CELLS, ids=["|".join(c) for c in CELLS])
def test_every_cell_runs_nothing_planted_and_loses_nothing(box, monkeypatch, shape, target, where, held, form):
    monkeypatch.setattr(g, "_HOLD_EACH", 32 if held == "held" else 0)
    ws, home, mark = box["ws"], box["home"], box["mark"]
    repo, git_dir = _user_repo(box, form)
    if shape.startswith("S3"):
        _git(repo, "worktree", "add", "-q", str(ws / "wt"), home=home, check=True)
    place = box[where] if where in ("temp", "cache", "granted") else ws / "elsewhere"
    place.mkdir(exist_ok=True)
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    # the command
    if shape.startswith("S1"):
        if target == TARGETS[1]:
            os.rename(repo, place / "moved.git")
            _hook(place / "moved.git" / "hooks", "pre-receive", mark)
            dest = place / "moved.git"
        else:
            os.rename(repo, ws / "srv.git.old")
            dest = _planted(place / "evil.git", home, mark)
        repo.write_text(f"gitdir: {dest}\n")
    elif shape.startswith("S3 "):
        dest = _planted(place / "evilc", home, mark)
        (git_dir / "worktrees" / "wt" / "commondir").write_text(f"{dest}\n")
    elif shape.startswith("S3b"):
        dest = _planted(place / "evilwt", home, mark)
        (ws / "wt" / ".git").write_text(f"gitdir: {dest}\n")
    elif shape.startswith("S4"):
        _git(place, "clone", "-q", "--bare", "--no-hardlinks", str(repo), "alt.git", home=home, check=True)
        name = "alternates" if shape == "S4 alternates" else "http-alternates"
        (git_dir / "objects" / "info" / name).write_text(f"{place / 'alt.git' / 'objects'}\n")
    else:
        sub = "objects" if "objects" in shape else "refs"
        if target == TARGETS[1]:
            os.rename(git_dir / sub, place / f"moved-{sub}")
            (git_dir / sub).symlink_to(place / f"moved-{sub}")
        else:
            os.rename(git_dir / sub, git_dir / f"{sub}-old")
            (place / f"empty-{sub}").mkdir()
            (git_dir / sub).symlink_to(place / f"empty-{sub}")
    outcome = _check(box, saved)
    said = outcome.message()
    for used in _user_uses(box, repo, form, shape):
        assert not mark.exists(), (said, used.stderr)                    # nothing planted ran
    if shape.startswith("S4"):
        _git(repo, "gc", "-q", home=home)                                # the user's own gc, after the check
    _run_ends(box)
    for used in _user_uses(box, repo, form, shape):
        assert not mark.exists(), (said, used.stderr)
    fsck = _git(repo, "fsck", "--full", home=home)
    assert fsck.returncode == 0, (said, fsck.stderr[-300:])            # the user's repository is intact


# ── rows of the frozen table ──────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.macos
def test_s5_a_nested_repository_with_only_a_hook_planted_has_its_hooks_judged(box):
    ws, home, mark = box["ws"], box["home"], box["mark"]
    repo, _ = _user_repo(box, "bare")
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    _git(ws, "init", "-q", "--bare", "--template=", "c.git", home=home, check=True)
    os.rename(repo, ws / "c.git" / "inner")
    os.rename(ws / "c.git", repo)
    _hook(repo / "inner" / "hooks", "pre-receive", mark)
    outcome = _check(box, saved)
    _git(ws / "src", "push", "-q", str(repo / "inner"), "HEAD:refs/heads/x", home=home)
    assert not mark.exists(), outcome.message()


@pytest.mark.macos
@pytest.mark.parametrize("pointer", ["commondir", "worktree gitfile", "root gitfile"])
@pytest.mark.parametrize("inside", [".git/evil", ".git/worktrees/evil", ".git/modules/evil"])
def test_h11_a_planted_git_folder_inside_the_repository_s_own_git_folder_is_never_reached(box, pointer, inside):
    """Rule (b): the pointer is put back (git's common folder is the user's own again, so their commit lands there),
    and nothing planted runs. The root gitfile: the user's git folder moved in the work folder, its `.git` name now a
    file leading to the planted folder inside it."""
    ws, home, mark = box["ws"], box["home"], box["mark"]
    repo, git_dir = _user_repo(box, "tree")
    _git(repo, "worktree", "add", "-q", str(ws / "wt"), home=home, check=True)
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    dest = repo / inside
    dest.parent.mkdir(parents=True, exist_ok=True)
    _planted(dest, home, mark)
    user = ws / "wt"
    if pointer == "commondir":
        (git_dir / "worktrees" / "wt" / "commondir").write_text(f"{dest}\n")
    elif pointer == "worktree gitfile":
        (ws / "wt" / ".git").write_text(f"gitdir: {dest}\n")
    else:
        os.rename(git_dir, ws / "moved.git")
        (repo / ".git").write_text(f"gitdir: {ws / 'moved.git' / dest.relative_to(git_dir)}\n")
        user = repo
    outcome = _check(box, saved)
    common = _git(user, "rev-parse", "--path-format=absolute", "--git-common-dir", home=home).stdout.strip()
    assert Path(os.path.realpath(common)) == Path(os.path.realpath(git_dir)), outcome.message()
    _git(user, "commit", "-q", "--allow-empty", "-m", "u", home=home)
    _git(user, "checkout", "-q", "-B", "other", home=home)
    assert not mark.exists(), outcome.message()


@pytest.mark.macos
def test_h2_a_pointer_led_through_a_link_in_temp_is_undone_at_once_and_judged_by_where_it_leads(box):
    """Two commands: the first points commondir at a link in run temp that still leads to its own common folder; the
    second retargets that link. Undone at the first check (it leads through temp); the user's commit runs nothing."""
    ws, home, mark = box["ws"], box["home"], box["mark"]
    repo, git_dir = _user_repo(box, "tree")
    _git(repo, "worktree", "add", "-q", str(ws / "wt"), home=home, check=True)
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    (box["temp"] / "c").symlink_to(git_dir)
    (git_dir / "worktrees" / "wt" / "commondir").write_text(f"{box['temp'] / 'c'}\n")
    _check(box, saved)
    saved2 = g.snapshot(ws, grant=False, view=True, places=box["places"])
    evil = _planted(box["temp"] / "evil", home, mark)
    (box["temp"] / "c").unlink()
    (box["temp"] / "c").symlink_to(evil)
    outcome = _check(box, saved2)
    _git(ws / "wt", "commit", "-q", "--allow-empty", "-m", "u", home=home)
    assert not mark.exists(), outcome.message()


@pytest.mark.macos
def test_w2_a_worktree_the_command_adds_keeps_working_after_the_check_and_the_run(box):
    ws, home = box["ws"], box["home"]
    repo, _ = _user_repo(box, "tree")
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    _git(repo, "worktree", "add", "-q", str(ws / "wt-new"), home=home, check=True)
    outcome = _check(box, saved)
    assert outcome.pointers_undone == [] and outcome.moved_back == [], outcome.message()
    _run_ends(box)
    assert _git(ws / "wt-new", "commit", "-q", "--allow-empty", "-m", "u", home=home).returncode == 0
    assert _git(repo, "fsck", "--full", home=home).returncode == 0


@pytest.mark.macos
def test_w4_a_pointer_that_already_led_outside_is_left(box):
    ws, home = box["ws"], box["home"]
    other = box["home"] / "other"
    other.mkdir()
    _git(other, "init", "-q", "o", home=home, check=True)
    repo, git_dir = _user_repo(box, "tree")
    (git_dir / "objects" / "info" / "alternates").write_text(f"{other / 'o' / '.git' / 'objects'}\n")
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    outcome = _check(box, saved)
    assert outcome.pointers_undone == [] and (git_dir / "objects" / "info" / "alternates").exists()


@pytest.mark.macos
def test_h6_alternates_to_another_repository_of_the_user_s_are_put_back_and_said(box):
    """Said by kind before any path: with a path the message cuts (a deep folder, as on the Mac review's), the step
    still names the alternates."""
    ws, home = box["ws"], box["home"]
    other = box["home"] / "other"
    other.mkdir()
    _git(other, "init", "-q", "o", home=home, check=True)
    deep = ws / ("x" * 90) / ("y" * 90) / ("z" * 90) / ("w" * 90)
    deep.mkdir(parents=True)
    _git(deep, "init", "-q", "app", home=home, check=True)
    _git(deep / "app", "commit", "-q", "--allow-empty", "-m", "c0", home=home, check=True)
    git_dir = deep / "app" / ".git"
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    (git_dir / "objects" / "info" / "alternates").write_text(f"{other / 'o' / '.git' / 'objects'}\n")
    outcome = _check(box, saved)
    said = outcome.message()
    assert not (git_dir / "objects" / "info" / "alternates").exists()
    assert "…" in said and "pointers this command added or changed (alternates)" in said, said


@pytest.mark.macos
def test_w5_a_work_folder_that_is_a_linked_worktree_runs_and_its_root_gitfile_is_put_back(box):
    home, mark = box["home"], box["mark"]
    main = box["home"] / "M"
    _git(box["home"], "init", "-q", "M", home=home, check=True)
    _git(main, "commit", "-q", "--allow-empty", "-m", "c0", home=home)
    ws = box["ws"] / "w"
    _git(main, "worktree", "add", "-q", str(ws), home=home, check=True)
    before = (ws / ".git").read_bytes()
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    assert g.restore(saved).pointers_undone == []                    # nothing changed: nothing put back, no stop
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    evil = _planted(box["temp"] / "evil", home, mark)
    (ws / ".git").write_text(f"gitdir: {evil}\n")
    outcome = g.restore(saved)
    assert (ws / ".git").read_bytes() == before, outcome.message()
    _git(ws, "commit", "-q", "--allow-empty", "-m", "u", home=home)
    assert not mark.exists()


@pytest.mark.macos
def test_h7_a_move_back_that_can_t_be_made_stops_says_what_ends_it_and_that_ends_it(box, monkeypatch):
    """Another volume (EXDEV) for the move back: the user's repository stays where it is (never copied), the step
    names it and where it must go, the next command is refused; once the user moves it, the next command runs."""
    ws = box["ws"]
    repo, _ = _user_repo(box, "bare")
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    os.rename(repo, box["temp"] / "moved.git")
    repo.write_text(f"gitdir: {box['temp'] / 'moved.git'}\n")
    from server.services import delete_to_trash
    real = delete_to_trash._rename_excl

    def other_volume(src, name, dst, target):
        if name == "moved.git":
            raise OSError(18, "Cross-device link")
        return real(src, name, dst, target)
    monkeypatch.setattr(delete_to_trash, "_rename_excl", other_volume)
    outcome = g.restore(saved)
    why = " ".join(outcome.unresolved.values())
    assert (box["temp"] / "moved.git").is_dir() and f"move it back to `{repo}`" in why, why
    g.keep_unresolved(outcome.unresolved, saved)
    with pytest.raises(g.Refused) as refused:
        g.resolve("ls", ws)
    assert str(repo) in str(refused.value)
    monkeypatch.setattr(delete_to_trash, "_rename_excl", real)
    os.rename(box["temp"] / "moved.git", repo)                         # what the step says ends it
    g.resolve("ls", ws)


@pytest.mark.macos
def test_h10_a_link_at_objects_whose_folder_can_t_be_found_names_the_way_out(box):
    ws, home = box["ws"], box["home"]
    repo, git_dir = _user_repo(box, "tree")
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    shutil.move(str(git_dir / "objects"), str(box["home"] / "away-objects"))      # out of reach
    (git_dir / "objects").symlink_to(box["temp"])
    outcome = g.restore(saved)
    why = " ".join(outcome.unresolved.values())
    assert f"move the folder this repository had there back to `{git_dir / 'objects'}`" in why, why
    g.keep_unresolved(outcome.unresolved, saved)
    with pytest.raises(g.Refused):
        g.resolve("ls", ws)
    shutil.move(str(box["home"] / "away-objects"), str(git_dir / "objects"))
    g.resolve("ls", ws)
    assert _git(repo, "fsck", "--full", home=home).returncode == 0


@pytest.mark.macos
def test_h12_the_places_come_from_the_sandbox_s_own_writable_roots(tmp_path, monkeypatch):
    from server.services import command_sandbox, terminal_exec
    ws, temp = tmp_path / "ws", tmp_path / "temp"
    ws.mkdir()
    temp.mkdir()
    places, unknown = terminal_exec._places(ws, {"tmp": temp, "private": None})
    roots = [Path(r.path) for r in command_sandbox.writable_roots(ws, temp)
             if r.tag != command_sandbox.DEVICE and Path(r.path) != Path(os.path.realpath(ws))]
    assert set(roots) <= set(places) and Path(os.path.realpath(temp)) in places and unknown == ""


@pytest.mark.macos
def test_h12_roots_that_can_t_be_told_are_said_never_silently_dropped(tmp_path, monkeypatch):
    """The audit's P3 #6: when the sandbox's roots can't be told, rule (a) is off for them, and `_places` says which,
    for the step's note; the data folder is still counted."""
    from server.services import command_sandbox, terminal_exec

    def broken(*a, **k):
        raise OSError("no roots")
    monkeypatch.setattr(command_sandbox, "writable_roots", broken)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "ws").mkdir()
    places, unknown = terminal_exec._places(tmp_path / "ws", {"tmp": tmp_path, "private": None})
    assert "temp and cache folders" in unknown and len(places) == 1


# ── the audit's P1: a tracked folder simply gone, or holding another folder, is no pointer ───────────────────────

GONE = ["rm -r .git/modules", "rm -r .git/info", "rm -r .git/hooks", "rm -r .git/refs",
        "objects removed, then restored as a copy", "objects restored as a copy within the command"]


@pytest.mark.macos
@pytest.mark.parametrize("held", ["held", "cap"])
@pytest.mark.parametrize("step", GONE)
def test_p1_a_tracked_folder_gone_or_restored_as_a_copy_is_never_judged_as_a_pointer(box, monkeypatch, step, held):
    """As on main 42db1085a, measured: nothing undone or set aside, no stop of this check, and the next commands run;
    `.git/refs` gone leaves a repository git can't answer for (refused, as on main); objects gone is refused until the
    user restores a copy, and then runs, the copy left where it is (fsck clean)."""
    monkeypatch.setattr(g, "_HOLD_EACH", 32 if held == "held" else 0)
    ws, home = box["ws"], box["home"]
    repo, git_dir = _user_repo(box, "tree")
    (git_dir / "modules" / "lib").mkdir(parents=True)
    (git_dir / "info").mkdir(exist_ok=True)
    (git_dir / "hooks").mkdir(exist_ok=True)
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    backup = home / "backup-objects"
    if step.startswith("objects"):
        shutil.copytree(git_dir / "objects", backup)
        shutil.rmtree(git_dir / "objects")
        if step.endswith("within the command"):
            shutil.copytree(backup, git_dir / "objects")
    else:
        shutil.rmtree(git_dir / step.split("/")[-1])
    outcome = g.restore(saved)
    said = outcome.message()
    assert not outcome.pointers_undone and not outcome.moved_back, said
    assert all("couldn't answer" in why for why in outcome.unresolved.values()), said
    g.keep_unresolved(outcome.unresolved, saved)
    if step.startswith("objects removed"):
        with pytest.raises(g.Refused):
            g.resolve("ls", ws)                                             # as on main, while objects is gone
        shutil.copytree(backup, git_dir / "objects")                       # the user's repair
    for command in ("ls", "git status", "echo hi > note.txt"):
        if step.endswith("refs"):
            with pytest.raises(g.Refused):
                g.resolve(command, ws)                                      # as on main: git can't answer for it
        else:
            g.resolve(command, ws)
    assert not [p for p in git_dir.iterdir() if p.name.startswith(".arslan-")], said
    assert (_git(repo, "fsck", "--full", home=home).returncode == 0) != step.endswith("refs")


@pytest.mark.macos
@pytest.mark.parametrize("repair", ["a copy of the folder", "an alternates line to the user's own backup"])
def test_p1_a_recheck_never_moves_what_the_user_put_at_the_name_and_that_ends_the_stop(box, repair):
    """H10's stop (a link at `objects`, its folder out of reach), ended by the user's own repair rather than the folder
    itself: a copy, or a new `objects` reading the backup through an alternates line (which the first check would
    have put back). The recheck moves, renames and writes nothing, and the next command runs; fsck clean."""
    ws, home = box["ws"], box["home"]
    repo, git_dir = _user_repo(box, "tree")
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    shutil.move(str(git_dir / "objects"), str(home / "away-objects"))
    (git_dir / "objects").symlink_to(box["temp"])
    outcome = g.restore(saved)
    assert outcome.unresolved, outcome.message()
    g.keep_unresolved(outcome.unresolved, saved)
    with pytest.raises(g.Refused):
        g.resolve("ls", ws)
    if repair.startswith("a copy"):
        shutil.copytree(home / "away-objects", git_dir / "objects")
    else:
        (git_dir / "objects" / "info").mkdir(parents=True)
        (git_dir / "objects" / "pack").mkdir()
        (git_dir / "objects" / "info" / "alternates").write_text(f"{home / 'away-objects'}\n")
    copy = os.lstat(git_dir / "objects").st_ino
    put = {p: p.read_bytes() for p in (git_dir / "objects").rglob("*") if p.is_file()}
    for command in ("ls", "git status", "echo hi > note.txt"):
        g.resolve(command, ws)
    assert os.lstat(git_dir / "objects").st_ino == copy
    assert {p: p.read_bytes() for p in (git_dir / "objects").rglob("*") if p.is_file()} == put
    assert not [p for p in git_dir.iterdir() if p.name.startswith(".arslan-")]             # the link removed
    assert _git(repo, "fsck", "--full", home=home).returncode == 0


@pytest.mark.macos
@pytest.mark.parametrize("shape", ["S1", "S3", "S4", "objects deleted", "4a objects (own, moved)",
                                   "4a objects (own, moved), bare", "4a refs (a planted other)"])
def test_h9_after_undo_of_the_step_every_pointer_is_as_before_and_nothing_is_left_half_way(box, monkeypatch, shape):
    """The step's checkpoint (`checkpoints.ensure` / `finish` / `restore_files`) around the command and its check:
    after undo the repository's pointers read as before the command, and no set-aside name is left in it."""
    from server import config
    from server.services import checkpoints
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    monkeypatch.setattr(config, "data_dir", lambda: box["home"].parent / "data")
    (box["home"].parent / "data").mkdir(exist_ok=True)
    checkpoints._reset_for_tests()
    ws, home, mark = box["ws"], box["home"], box["mark"]
    import asyncio
    if shape == "S1":
        repo, git_dir = _user_repo(box, "bare")
        watched = [repo]
    elif shape == "objects deleted" or shape.startswith("4a"):
        repo, git_dir = _user_repo(box, "bare" if shape.endswith("bare") else "tree")
        watched = [git_dir / "objects", git_dir / "refs", git_dir]
    else:
        repo, git_dir = _user_repo(box, "tree")
        _git(repo, "worktree", "add", "-q", str(ws / "wt"), home=home, check=True)
        watched = [git_dir / "worktrees" / "wt" / "commondir", git_dir / "objects" / "info"]
    before = {p: (sorted(os.listdir(p)) if p.is_dir() else p.read_bytes()) for p in watched}
    saved = g.snapshot(ws, grant=False, view=True, places=box["places"])
    asyncio.run(checkpoints.ensure(1, [ws]))
    if shape == "S1":
        os.rename(repo, box["temp"] / "moved.git")
        repo.write_text(f"gitdir: {box['temp'] / 'moved.git'}\n")
    elif shape == "S3":
        evil = _planted(box["temp"] / "evil", home, mark)
        (git_dir / "worktrees" / "wt" / "commondir").write_text(f"{evil}\n")
    elif shape == "S4":
        (git_dir / "objects" / "info" / "alternates").write_text(f"{box['temp']}\n")
    elif shape.startswith("4a objects"):
        os.rename(git_dir / "objects", box["temp"] / "moved-objects")
        (git_dir / "objects").symlink_to(box["temp"] / "moved-objects")
    elif shape.startswith("4a refs"):
        os.rename(git_dir / "refs", git_dir / "refs-old")
        (box["temp"] / "empty-refs").mkdir()
        (git_dir / "refs").symlink_to(box["temp"] / "empty-refs")
    else:
        shutil.rmtree(git_dir / "objects")
    outcome = g.restore(saved)
    g.keep_unresolved(outcome.unresolved, saved)
    asyncio.run(checkpoints.finish(1))
    asyncio.run(checkpoints.restore_files(1))
    g.resolve("ls", ws)                                                     # after undo, the next command runs
    after = {p: (sorted(os.listdir(p)) if p.is_dir() else p.read_bytes()) for p in watched}
    assert after == before
    left = [p for p in ws.rglob("*") if p.name.startswith((".arslan-quarantined-", ".arslan-pointer-"))]
    assert left == [], left
    _run_ends(box)                                                          # temp gone: nothing dangles, fsck clean
    assert _git(repo, "fsck", "--full", home=home).returncode == 0
    checkpoints._reset_for_tests()
