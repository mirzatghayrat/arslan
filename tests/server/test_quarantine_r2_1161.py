"""#1161 round 2 and #1174: the git-hook quarantine decides once per hooks folder for every repository that reaches it,
never touches a folder the sandbox closes, never empties a folder git reaches only through a new core.hooksPath, moves
only the run's own included files, and says each item as it happened. Real git; a scratch home and data folder. Each
shape ends with `git hook run`: the planted hook must not run."""
from __future__ import annotations

import errno
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import delete_to_trash, git_config_guard


_ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = Path(os.path.realpath(tmp_path)) / "h"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_test").write_text("PRIVATE KEY (scratch)")
    (home / ".ssh" / "known_hosts").write_text("host key (scratch)")
    data = home / ".arslan-data"
    data.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setattr(git_config_guard, "QUARANTINE", data / "quarantine")
    monkeypatch.setattr(git_config_guard, "UNRESOLVED", {})
    return home


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=check,
                          env={**_ENV, "HOME": str(cwd)})


def _plant(folder: Path, name: str, mark: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    hook = folder / name
    hook.write_text(f'#!/bin/sh\necho ran > "{mark}"\n')
    hook.chmod(0o755)
    return hook


def _runs(repo: Path, name: str, mark: Path) -> bool:
    """Whether git, asked to run hook `name` in `repo` now, runs the planted one."""
    mark.unlink(missing_ok=True)
    args = ["--", "refs/heads/x", "0" * 40, "1" * 40] if name == "update" else []
    _git(repo, "hook", "run", "--ignore-missing", name, *args, check=False)
    return mark.exists()


def _ordered(monkeypatch, order: str) -> None:
    """The walk's repositories in the order found, or reversed: the decision mustn't depend on which comes first."""
    if order == "reversed":
        real = git_config_guard._walk
        monkeypatch.setattr(git_config_guard, "_walk", lambda *a: (lambda r: (r[0], r[1][::-1]))(real(*a)))


# ── P1: two (or more) repositories reach one hooks folder ──────────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
@pytest.mark.parametrize("order", ["as walked", "reversed"])
@pytest.mark.parametrize("shape", ["the user's bare repository", "all new", "a shared core.hooksPath"])
def test_every_repository_reaching_a_hooks_folder_is_covered(home, tmp_path, monkeypatch, shape, order):
    """Round 2's P1: the check took one spelling per hooks folder, and a repository whose `hooks` link reached the same
    folder was renamed aside and the folder skipped, so the hook planted in it stayed live for the others. Now the
    folder is emptied through its clean spelling, whatever the order."""
    _ordered(monkeypatch, order)
    ws, mark = home / "proj", tmp_path / "RAN"
    ws.mkdir()
    if shape == "the user's bare repository":
        _git(ws, "init", "-q", "--bare", "srv.git")
        saved = git_config_guard.snapshot(ws, grant=False, view=True)
        _plant(ws / "srv.git" / "hooks", "update", mark)
        _git(ws, "init", "-q", "--bare", "--template=", "b.git")
        (ws / "b.git" / "hooks").symlink_to("../srv.git/hooks")
        checks = [(ws / "srv.git", "update"), (ws / "b.git", "update")]
    elif shape == "all new":
        saved = git_config_guard.snapshot(ws, grant=False, view=True)
        _git(ws, "init", "-q", "--separate-git-dir=p2git", "proj2")
        _plant(ws / "p2git" / "hooks", "pre-commit", mark)
        _git(ws, "init", "-q", "--bare", "--template=", "b.git")
        (ws / "b.git" / "hooks").symlink_to("../p2git/hooks")
        checks = [(ws / "proj2", "pre-commit")]
    else:
        for name in ("r1", "r2"):
            _git(ws, "init", "-q", "--template=", name)
        (ws / "shared").mkdir()
        _git(ws / "r1", "config", "core.hooksPath", "../shared")
        saved = git_config_guard.snapshot(ws, grant=False, view=True)
        _plant(ws / "shared", "pre-commit", mark)
        (ws / "r2" / ".git" / "hooks").symlink_to("../../shared")
        checks = [(ws / "r1", "pre-commit"), (ws / "r2", "pre-commit")]
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == [checks[0][1]], outcome.message()
    for repo, name in checks:
        assert not _runs(repo, name, mark), (repo, outcome.message())


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_new_hook_in_a_repository_git_did_not_answer_for_is_quarantined(home, monkeypatch):
    """Round 2's P2-a: git gave no answer after the command (a time-out), so no spelling was found and the folder was
    called "outside" though it is inside. Its own `hooks` is now the spelling: the hook is quarantined, the folder is
    never called outside, and the repository waits as unanswered."""
    ws = home / "ws"
    bare = ws / "x.git"
    bare.mkdir(parents=True)
    _git(bare, "init", "-q", "--bare", "--template=")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    _plant(bare / "hooks", "pre-receive", home / "RAN")
    real = git_config_guard._each
    monkeypatch.setattr(git_config_guard, "_each", lambda entries, args: dict.fromkeys(real(entries, args))
                        if args == git_config_guard._ASK else real(entries, args))
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == ["pre-receive"] and outcome.outside == [] and outcome.linked == []
    assert not (bare / "hooks" / "pre-receive").exists() and outcome.unresolved, outcome.message()


# ── #1174: closed folders, and folders git reaches only now ─────────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hooks_path_to_ssh_through_an_included_file_moves_nothing(home, tmp_path):
    """#1174, hooks: home is the work folder; the repository includes `team.cfg`, and the command writes
    `core.hooksPath = ~/.ssh` into it. Before, `id_test` and `known_hosts` went into the box as "hooks". Now nothing in
    ~/.ssh is touched, it is named, and git there waits; the run's own changed include is moved."""
    repo = home / "proj"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    (home / "team.cfg").write_text("[user]\n\tname = t\n")
    _git(repo, "config", "include.path", str(home / "team.cfg"))
    saved = git_config_guard.snapshot(home, grant=False, view=True)
    (home / "team.cfg").write_text(f"[user]\n\tname = t\n[core]\n\thooksPath = {home / '.ssh'}\n")
    outcome = git_config_guard.restore(saved)
    assert sorted(os.listdir(home / ".ssh")) == ["id_test", "known_hosts"], outcome.message()
    assert outcome.quarantined == [] and str(home / ".ssh") in outcome.closed + outcome.pointed
    assert Path(os.path.realpath(repo)) in outcome.unresolved
    assert "moved git hooks" not in outcome.message()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_an_include_path_to_a_secret_file_never_moves_it(home):
    """#1174, includes: the command makes git include `~/.pypirc` (through a file the repository already includes).
    Before, ~/.pypirc went into the box. Now it is never moved: it was there, unchanged, and is closed to commands; it
    is named, the run's own changed include is moved, and the next git command there asks first."""
    repo = home / "proj"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    (home / ".pypirc").write_text("[distutils]\nindex-servers = pypi\n[pypi]\nusername = __token__\n")
    (home / "team.cfg").write_text("[user]\n\tname = t\n")
    _git(repo, "config", "include.path", str(home / "team.cfg"))
    saved = git_config_guard.snapshot(home, grant=False, view=True)
    (home / "team.cfg").write_text(f"[user]\n\tname = t\n[include]\n\tpath = {home / '.pypirc'}\n")
    before = (home / ".pypirc").read_text()
    outcome = git_config_guard.restore(saved)
    assert (home / ".pypirc").read_text() == before, outcome.message()
    assert not any(".pypirc" in s for s in outcome.includes_moved + outcome.includes_neutralised)
    assert any(".pypirc" in s for s in outcome.closed + outcome.includes_left), outcome.message()
    assert Path(os.path.realpath(repo)) in outcome.marks


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hooks_folder_in_a_closed_folder_is_never_emptied_even_by_a_clean_path(home):
    """(a) on its own: a hooks folder that was one before the command (so (b) allows it) and is reached by a clean
    path, but sits in Arslan's data, which the sandbox closes: nothing is moved, it is named, and git there waits."""
    ws = home / "ws"
    repo = ws / "r"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "--template=")
    inside = Path(os.environ["ARSLAN_DATA_DIR"]) / "hooks"
    inside.mkdir()
    (ws / "data").symlink_to(inside.parent)      # a spelling below the work folder, for the decision to consider
    _git(repo, "config", "core.hooksPath", str(inside))
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    _plant(inside, "pre-commit", home / "RAN")
    outcome = git_config_guard.restore(saved)
    assert (inside / "pre-commit").exists() and outcome.quarantined == [] and outcome.closed == [str(inside)]
    assert Path(os.path.realpath(repo)) in outcome.unresolved, outcome.message()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_husky_style_hooks_folder_that_was_one_before_still_gets_its_new_hook_quarantined(home, tmp_path):
    """CONTROL for (b): `.husky`, set as core.hooksPath before the command, is a hooks folder of the work folder's own;
    a run's new `pre-commit` there is quarantined as before."""
    repo = home / "app"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    (repo / ".husky").mkdir()
    _git(repo, "config", "core.hooksPath", ".husky")
    saved = git_config_guard.snapshot(repo, grant=False, view=True)
    _plant(repo / ".husky", "pre-commit", tmp_path / "RAN")
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == ["pre-commit"] and not _runs(repo, "pre-commit", tmp_path / "RAN")


@pytest.mark.parametrize("how", ["the repository's config", "a new include", "a changed include", "includeIf",
                                 "config.worktree"])
@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hooks_path_set_any_way_leaves_no_hook_that_runs(home, tmp_path, how):
    """Condition 1 for §1b: a hook put in a folder git reaches only through a hooksPath the run set, whichever config
    set it, never runs: the setting is put back (the allowlist), or its include moved, or the repository waits."""
    ws, mark = home / "ws", tmp_path / "RAN"
    repo = ws / "r"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "--template=")
    if how == "a changed include":
        (ws / "inc.cfg").write_text("[user]\n\tname = t\n")
        _git(repo, "config", "include.path", "../../inc.cfg")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    _plant(ws / "newhooks", "pre-commit", mark)
    line = f"[core]\n\thooksPath = {ws / 'newhooks'}\n"
    if how == "the repository's config":
        _git(repo, "config", "core.hooksPath", str(ws / "newhooks"))
    elif how == "a new include":
        (ws / "inc.cfg").write_text(line)
        _git(repo, "config", "include.path", "../../inc.cfg")
    elif how == "a changed include":
        with (ws / "inc.cfg").open("a") as f:
            f.write(line)
    elif how == "includeIf":
        (ws / "inc.cfg").write_text(line)
        with (repo / ".git" / "config").open("a") as f:
            f.write('[includeIf "gitdir:**"]\n\tpath = ../../inc.cfg\n')
    else:
        _git(repo, "config", "extensions.worktreeConfig", "true")
        (repo / ".git" / "config.worktree").write_text(line)
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == [] and (ws / "newhooks" / "pre-commit").exists()     # never emptied
    waits = Path(os.path.realpath(repo)) in outcome.unresolved
    # the hook can't run. #1187 (v5): a setting put back through the repository's folder held since the snapshot,
    # which its path still is, is closed, so nothing waits; one in an included file (not held) still waits for a recheck
    assert not _runs(repo, "pre-commit", mark) and waits == (how == "a changed include"), (how, outcome.message())


# ── another disk: neutralised in place, each item said as it happened ───────────────────────────────────────────────

def _bare_with_hook(ws: Path, mark: Path, *, link_to: Path | None = None):
    bare = ws / "x.git"
    bare.mkdir(parents=True)
    _git(bare, "init", "-q", "--bare", "--template=")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    (bare / "hooks").mkdir()
    if link_to is None:
        hook = _plant(bare / "hooks", "pre-receive", mark)
    else:
        hook = bare / "hooks" / "pre-receive"
        hook.symlink_to(link_to)
    return saved, hook


def _another_disk(monkeypatch) -> None:
    def refused(*a, **kw):
        raise OSError(errno.EXDEV, "Cross-device link")
    monkeypatch.setattr(delete_to_trash, "move_held", refused)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_planted_name_on_a_disk_without_exclusive_rename_fails_closed(home, monkeypatch):
    """Condition 4: on exFAT the rename is "look, then rename" to a random name. A name planted in advance makes it
    fail: nothing is overwritten and nothing says it was renamed. #1187 round 2: on a disk that keeps permission bits
    the hook then loses its executable bits where it is (git doesn't run it), said as that; where the bits can't be
    taken off (real exFAT keeps none) it is named as left and git there waits (the next test)."""
    ws = home / "ws"
    saved, hook = _bare_with_hook(ws, home / "RAN")
    _another_disk(monkeypatch)

    def no_exclusive(*a):
        raise OSError(errno.ENOTSUP, "Operation not supported")
    monkeypatch.setattr(delete_to_trash, "_rename_excl", no_exclusive)
    monkeypatch.setattr(git_config_guard.secrets, "token_hex", lambda n: "0" * (2 * n))
    planted = hook.parent / git_config_guard._neutral_name("pre-receive")
    planted.write_text("PLANTED")
    outcome = git_config_guard.restore(saved)
    assert planted.read_text() == "PLANTED" and hook.exists() and not hook.stat().st_mode & 0o111
    assert outcome.bits_off == [str(hook)] and outcome.left == [], outcome.message()
    assert outcome.neutralised == outcome.neutralised_no_bits == outcome.quarantined == []
    said = outcome.message()
    assert "took away their executable bits" in said and "renamed them" not in said and "moved git hooks" not in said
    assert not _runs(ws / "x.git", "pre-receive", home / "RAN")


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
@pytest.mark.parametrize("shape", ["link", "second name"])
def test_a_full_disk_removes_a_link_or_second_name_hook_and_nothing_else(home, tmp_path, monkeypatch, shape):
    """#1187 round 3: on a full disk a hook that is a link, or a second name of another file, can't lose its bits
    (fchmod would follow the link, or change the other name's mode): that name is removed instead, as main's copy and
    unlink did. The link's text is kept in the quarantine folder; the other name keeps its bytes and its mode."""
    ws = home / "ws"
    other = ws / "scripts" / "build.sh"
    other.parent.mkdir(parents=True)
    other.write_text("#!/bin/sh\necho build\n")
    other.chmod(0o755)
    bare = ws / "x.git"
    bare.mkdir(parents=True)
    _git(bare, "init", "-q", "--bare", "--template=")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    (bare / "hooks").mkdir()
    hook = bare / "hooks" / "pre-receive"
    if shape == "link":
        hook.symlink_to(other)
    else:
        os.link(other, hook)
    _another_disk(monkeypatch)

    def full(*a):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(git_config_guard, "_rename_in", full)
    outcome = git_config_guard.restore(saved)
    monkeypatch.undo()
    assert not os.path.lexists(hook) and outcome.names_off == [str(hook)] and outcome.left == [], outcome.message()
    assert other.read_text() == "#!/bin/sh\necho build\n" and stat.S_IMODE(other.stat().st_mode) == 0o755
    assert "removed that name" in outcome.message() and "took away their executable bits" not in outcome.message()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
@pytest.mark.parametrize("bits", ["taken off", "kept (a disk with none)"])
def test_a_full_disk_takes_a_hook_s_bits_off_where_it_can_and_else_fails_closed(home, monkeypatch, bits):
    """#1187 round 2 (fix 4): on a full disk (APFS, measured) the rename in place gets ENOSPC, but fchmod through a
    descriptor works: the hook loses its executable bits and git doesn't run it (main copied it and unlinked it).
    Where the bits can't be taken off, it is named as left and git there waits, never said as done."""
    ws = home / "ws"
    saved, hook = _bare_with_hook(ws, home / "RAN")
    _another_disk(monkeypatch)

    def full(*a):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(git_config_guard, "_rename_in", full)
    if bits != "taken off":
        monkeypatch.setattr(git_config_guard.os, "fchmod", lambda fd, mode: None)
    outcome = git_config_guard.restore(saved)
    monkeypatch.undo()
    if bits == "taken off":
        assert outcome.bits_off == [str(hook)] and outcome.left == [], outcome.message()
        assert not hook.stat().st_mode & 0o111 and not _runs(ws / "x.git", "pre-receive", home / "RAN")
    else:
        assert outcome.left == [str(hook)] and outcome.bits_off == [], outcome.message()
        assert Path(os.path.realpath(ws / "x.git")) in outcome.unresolved


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_link_hook_on_another_disk_is_renamed_and_never_followed(home, tmp_path, monkeypatch):
    """Round 2's P2-c and R3: a new hook that is a link, on another disk. It is renamed and said as a link; nothing is
    opened through it (the file it points at keeps its mode), the check finishes, and the next check doesn't rename it
    again (the name doesn't grow)."""
    target = tmp_path / "elsewhere.sh"
    target.write_text("#!/bin/sh\n")
    target.chmod(0o755)
    ws = home / "ws"
    saved, hook = _bare_with_hook(ws, home / "RAN", link_to=target)
    _another_disk(monkeypatch)
    outcome = git_config_guard.restore(saved)
    [left] = outcome.neutralised_links
    assert os.path.islink(left) and not os.path.lexists(hook) and not outcome.unfinished, outcome.message()
    assert os.stat(target).st_mode & 0o777 == 0o755
    again = git_config_guard.restore(git_config_guard.snapshot(ws, grant=False, view=True))
    assert again.neutralised_links == [] and os.listdir(hook.parent) == [Path(left).name]


def test_the_neutral_name_is_cut_to_255_bytes():
    """Round 2's P3: the cut was 255 characters; a name of 85 three-byte characters overflowed. Bytes now, on a
    character boundary."""
    name = git_config_guard._neutral_name("文" * 85)
    assert len(name.encode()) <= 255 and name.startswith(git_config_guard._NEUTRAL)
    name.encode().decode()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_two_includers_of_one_file_are_each_told_what_happened(home, monkeypatch):
    """Round 2's P3: two repositories include one file the run changed; on another disk it is renamed once, and both
    are told it was renamed where it is, never "moved"."""
    ws = home / "ws"
    for name in ("r1", "r2"):
        (ws / name).mkdir(parents=True)
        _git(ws / name, "init", "-q", "--template=")
        _git(ws / name, "config", "include.path", "../../shared.cfg")
    (ws / "shared.cfg").write_text("[user]\n\tname = t\n")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    (ws / "shared.cfg").write_text("[user]\n\tname = t\n[core]\n\tfsmonitor = true\n")
    _another_disk(monkeypatch)
    outcome = git_config_guard.restore(saved)
    assert len(outcome.includes_neutralised) == 2 and outcome.includes_moved == [], outcome.message()
    assert len(outcome.neutralised) == 1 and not (ws / "shared.cfg").exists()


def test_resolve_carries_every_list():
    """Round 2's P3: `resolve` dropped `neutralised`, `unconfirmed`, `hooks_aside` and `outside` from a recheck."""
    assert set(git_config_guard._LISTS) >= {"neutralised", "neutralised_no_bits", "neutralised_links", "unconfirmed",
                                            "hooks_aside", "left", "closed", "pointed", "linked", "includes_left",
                                            "includes_neutralised", "outside", "moved", "unanswered"}


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_resolve_reports_a_recheck_that_neutralised(home, monkeypatch):
    saved = git_config_guard.snapshot(home / ".ssh", grant=False, view=True)
    full = git_config_guard.Outcome(**{name: [f"/x/{name}"] for name in git_config_guard._LISTS})
    monkeypatch.setattr(git_config_guard, "restore", lambda s, o=None: full)
    monkeypatch.setattr(git_config_guard, "touches", lambda top, command, cwd: True)
    git_config_guard.UNRESOLVED[home] = ("why", saved)
    out = git_config_guard.resolve("true", home)
    for name in git_config_guard._LISTS:
        assert getattr(out, name) == [f"/x/{name}"], name


# ── the mutants the review left alive ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_work_folder_given_through_a_link_still_finds_its_clean_spelling(home, tmp_path):
    """R7: `_below` rebases a path from the work folder as given too, not only its real path: a work folder named
    through a link above it (`/var` for `/private/var`) still finds the hooks folder's clean spelling."""
    ws = home / "ws"
    ws.mkdir()
    (home / "alias").symlink_to(ws)
    _git(ws, "init", "-q", "--bare", "--template=", "x.git")
    saved = git_config_guard.snapshot(home / "alias", grant=False, view=True)
    _plant(ws / "x.git" / "hooks", "pre-receive", tmp_path / "RAN")
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == ["pre-receive"], outcome.message()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_an_unanswered_repository_in_a_work_folder_given_through_a_link(home, tmp_path, monkeypatch):
    """R7 where it matters: with no answer from git, the spelling is the walk's own, under the work folder as given
    (`alias`), so `_below` must rebase from that spelling too, not only from its real path."""
    ws = home / "ws"
    ws.mkdir()
    (home / "alias").symlink_to(ws)
    _git(ws, "init", "-q", "--bare", "--template=", "x.git")
    saved = git_config_guard.snapshot(home / "alias", grant=False, view=True)
    _plant(ws / "x.git" / "hooks", "pre-receive", tmp_path / "RAN")
    real = git_config_guard._each
    monkeypatch.setattr(git_config_guard, "_each", lambda entries, args: dict.fromkeys(real(entries, args))
                        if args == git_config_guard._ASK else real(entries, args))
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == ["pre-receive"], outcome.message()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_the_folder_acted_on_is_the_folder_judged(home, tmp_path, monkeypatch):
    """(c): the clean spelling is opened and compared with the hooks folder git named; one swapped for another folder
    between the two (holding the user's own `pre-commit`) is not acted on: nothing is moved, and git there waits."""
    repo = home / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    saved = git_config_guard.snapshot(home / "r", grant=False, view=True)
    hooks = repo / ".git" / "hooks"
    _plant(hooks, "pre-commit", tmp_path / "RAN")
    real = git_config_guard._below

    def swapped(path, *a):
        out = real(path, *a)
        if path is not None and path.name == "hooks" and not (repo / ".git" / "hooks-was").exists():
            os.rename(hooks, repo / ".git" / "hooks-was")
            hooks.mkdir()
            (hooks / "pre-commit").write_text("the user's own")
        return out
    monkeypatch.setattr(git_config_guard, "_below", swapped)
    outcome = git_config_guard.restore(saved)
    assert (hooks / "pre-commit").read_text() == "the user's own" and outcome.quarantined == [], outcome.message()
    assert Path(os.path.realpath(repo)) in outcome.unresolved


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hook_with_another_name_elsewhere_loses_only_this_name(home, tmp_path):
    """#1187 (v5 row 8): a new "hook" that is a hard link (here to ~/.ssh/id_test, made by the test; the sandbox
    refuses such a link, P6) is renamed into the quarantine: a rename moves only this name, so it no longer runs, and
    no mode is changed: the other name keeps its bytes and its mode (main's chmod stripped them)."""
    repo = home / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    other = home / ".ssh" / "id_test"
    other.chmod(0o755)
    before = other.read_bytes()
    saved = git_config_guard.snapshot(repo, grant=False, view=True)
    (repo / ".git" / "hooks").mkdir()
    os.link(other, repo / ".git" / "hooks" / "pre-commit")
    outcome = git_config_guard.restore(saved)
    assert not os.path.lexists(repo / ".git" / "hooks" / "pre-commit") and outcome.quarantined == ["pre-commit"]
    assert other.read_bytes() == before and stat.S_IMODE(other.stat().st_mode) == 0o755


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hook_that_is_a_closed_file_by_identity_is_never_moved(home, tmp_path):
    """#1174 by identity: a hooks folder from before the command that holds a closed file (`~/.docker`, whose
    `config.json` is closed though the folder isn't): a change to that file reads as a new hook, and it is never moved:
    named as closed, and git there waits."""
    repo = home / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    (home / ".docker").mkdir()
    (home / ".docker" / "config.json").write_text("{}")
    _git(repo, "config", "core.hooksPath", str(home / ".docker"))
    saved = git_config_guard.snapshot(home, grant=False, view=True)          # home is the work folder
    (home / ".docker" / "config.json").write_text('{"auths": {}}')
    outcome = git_config_guard.restore(saved)
    assert (home / ".docker" / "config.json").exists() and outcome.quarantined == [], outcome.message()
    assert any(p.endswith("config.json") for p in outcome.closed)
    assert Path(os.path.realpath(repo)) in outcome.unresolved


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hooks_link_swapped_for_a_folder_is_never_renamed(home, monkeypatch):
    """R12: `_aside(link=True)` renames only a link: a `hooks` that is a regular file by the time of the rename
    (swapped after the judgment) is left, and git there waits."""
    ws = home / "ws"
    ws.mkdir()
    (home / ".ssh" / "sub").mkdir()
    _git(ws, "init", "-q", "--bare", "--template=", "x.git")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    (ws / "x.git" / "hooks").symlink_to(home / ".ssh")
    real = git_config_guard._aside

    def swapped(entry, *a, **kw):
        os.unlink(entry)
        entry.write_text("not a link")
        return real(entry, *a, **kw)
    monkeypatch.setattr(git_config_guard, "_aside", swapped)
    outcome = git_config_guard.restore(saved)
    assert outcome.hooks_aside == [] and (ws / "x.git" / "hooks").read_text() == "not a link", outcome.message()
    assert Path(os.path.realpath(ws / "x.git")) in outcome.unresolved


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_an_include_reached_through_a_link_below_the_work_folder_is_moved_by_its_real_path(home):
    """#1187 (v5 R2), replacing R20: an included file the run wrote, reached through a link below the work folder, is
    moved as main moves it, by its real path inside the work folder, through that path's folder held with no link; so
    the setting doesn't stay live (R20 left it, and git ran it). The link itself is never acted on."""
    ws = home / "ws"
    repo = ws / "r"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "--template=")
    (ws / "real").mkdir()
    (ws / "via").symlink_to(ws / "real")
    (ws / "team.cfg").write_text("[user]\n\tname = t\n")
    _git(repo, "config", "include.path", "../../team.cfg")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    (ws / "real" / "inc.cfg").write_text("[core]\n\tfsmonitor = true\n")
    with (ws / "team.cfg").open("a") as f:     # an included file includes it, by a path through the link
        f.write(f"[include]\n\tpath = {ws / 'via' / 'inc.cfg'}\n")
    outcome = git_config_guard.restore(saved)
    assert not (ws / "real" / "inc.cfg").exists() and (ws / "via").is_symlink(), outcome.message()
    assert any("inc.cfg" in s for s in outcome.includes_moved)
    assert _git(repo, "config", "--get", "core.fsmonitor", check=False).stdout == ""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hooks_folder_swapped_at_its_path_is_judged_by_identity(home, tmp_path):
    """The audit's property 1: "was a hooks folder before the command" is decided by the identity taken at the
    snapshot. A folder put at `.husky`'s path during the command (the old one renamed away) is not the one that was
    there: it is named and left (its files need not be the run's), and git there waits."""
    repo = home / "app"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    (repo / ".husky").mkdir()
    _git(repo, "config", "core.hooksPath", ".husky")
    saved = git_config_guard.snapshot(repo, grant=False, view=True)
    os.rename(repo / ".husky", repo / "husky-was")
    _plant(repo / ".husky", "pre-commit", tmp_path / "RAN")
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == [] and outcome.pointed == [str(repo / ".husky")], outcome.message()
    assert Path(os.path.realpath(repo)) in outcome.unresolved


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_wait_after_a_put_back_ends_at_the_next_command_with_no_restart(home, tmp_path):
    """The audit's condition: "git waits" is no dead end. After a hooksPath set through an included file (not held)
    was put back, the repository waits; the next command that touches it is checked again (`resolve`) and runs once the
    check is complete. The message says so, and what the user can do."""
    ws = home / "ws"
    repo = ws / "r"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "--template=")
    (ws / "inc.cfg").write_text("[user]\n\tname = t\n")
    _git(repo, "config", "include.path", "../../inc.cfg")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    _plant(ws / "newhooks", "pre-commit", tmp_path / "RAN")
    with (ws / "inc.cfg").open("a") as f:
        f.write(f"[core]\n\thooksPath = {ws / 'newhooks'}\n")
    outcome = git_config_guard.restore(saved)
    top = Path(os.path.realpath(repo))
    said = outcome.message()
    assert top in outcome.unresolved and "with no restart" in said and "remove what they didn't add" in said
    assert "checks again before each such command and runs it once a check is complete" in said      # how it ends
    git_config_guard.keep_unresolved(outcome.unresolved, saved)
    again = git_config_guard.resolve("git status", repo)
    assert again is not None and top not in git_config_guard.UNRESOLVED


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_an_include_target_recorded_unchanged_is_never_moved_and_one_never_named_is_judged_as_main(home):
    """#1187 (v5 point 4), replacing round 1's clock: every include target named at the snapshot is recorded. One
    named then and unchanged is the user's: never moved, named, and the next git command there asks first. A file in
    the work folder no include named at the snapshot can't be told from one the run renamed in (its change time can
    stay old on HFS+, exFAT and FAT), so it is judged as main judges it: moved. CONTROL: the run's own file, moved."""
    ws = home / "ws"
    repo = ws / "r"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "--template=")
    (ws / "notes.cfg").write_text("[core]\n\tfsmonitor = true\n")       # the user's, from before, not included
    (ws / "kept.cfg").write_text("[core]\n\tpager = cat\n")              # the user's, named (if false) at the snapshot
    (ws / "team.cfg").write_text(f'[user]\n\tname = t\n[includeIf "gitdir:/nowhere/"]\n\tpath = {ws / "kept.cfg"}\n')
    _git(repo, "config", "include.path", "../../team.cfg")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    (ws / "run.cfg").write_text("[core]\n\tsshCommand = x\n")             # the run's own
    with (ws / "team.cfg").open("a") as f:
        f.write(f"[include]\n\tpath = {ws / 'notes.cfg'}\n\tpath = {ws / 'run.cfg'}\n\tpath = {ws / 'kept.cfg'}\n")
    outcome = git_config_guard.restore(saved)
    assert (ws / "kept.cfg").exists() and any("kept.cfg" in s for s in outcome.includes_left), outcome.message()
    assert not (ws / "run.cfg").exists() and any("run.cfg" in s for s in outcome.includes_moved)
    assert not (ws / "notes.cfg").exists() and any("notes.cfg" in s for s in outcome.includes_moved)
    assert Path(os.path.realpath(repo)) in outcome.marks
