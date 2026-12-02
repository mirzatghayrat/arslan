"""v0.1.66 P1: what git_config_guard can't check is fenced in the sandbox, not a stop for the whole terminal.

Before, `terminal_exec._unchecked` refused every command (`echo hello` included) once the guard couldn't finish: past
the folder cap, a folder it couldn't read, a repository git couldn't answer for (bench E16 lost 2 of 3 runs to it).

- in the sandbox the command runs; nothing at all is written in what couldn't be checked, nor is a folder above it
  renamed (`fences`, `commands_profile(fenced=)`), and the note names each folder and what clears it;
- a mark is checked against the last complete snapshot, or, with none, against nothing (`_as_new`): never adopted;
- a `.git` folder with no HEAD (a `git init` the sandbox stopped at `.git/hooks`) isn't a repository: git passes it
  by; one a command completes is new after it, its hooks quarantined;
- on the outside floor, with no profile to fence with, it still doesn't start (tests/server/test_hr1c_git_view.py).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, git_config_guard, terminal_exec
from server.services.sandbox_profile import subpath

STAND_IN = "zz-stand-in-word"
seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                              reason="the fence is a seatbelt rule, which is macOS-only")


def _git(folder: Path, *args: str) -> None:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TEMPLATE_DIR": ""}
    ran = subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(git_config_guard, "QUARANTINE", tmp_path / "quarantine")
    monkeypatch.setattr(git_config_guard, "UNRESOLVED", {})
    folder = tmp_path / "ws"
    folder.mkdir()
    yield Path(os.path.realpath(folder))
    for root, dirs, _ in os.walk(folder):         # an unreadable folder a case made, readable again for cleanup
        for name in dirs:
            os.chmod(os.path.join(root, name), 0o755)


def _unreadable(path: Path) -> Path:
    path.mkdir(parents=True)
    path.chmod(0)
    return path


# ── the walk and the fences ──────────────────────────────────────────────────

def test_a_folder_it_cant_read_is_recorded_and_the_walk_goes_on(ws):
    (ws / "r").mkdir()
    _git(ws / "r", "init", "-q")
    locked = _unreadable(ws / "locked")
    unwalked: dict = {}
    _, repos = git_config_guard._walk(ws, (), unwalked)
    assert repos == [ws / "r" / ".git"] and list(unwalked) == [locked] and "could not be read" in unwalked[locked]
    with pytest.raises(git_config_guard.GuardError):                       # without the dict, as before
        git_config_guard._walk(ws)


def test_past_the_cap_the_work_folder_itself_is_recorded(ws, monkeypatch):
    for name in "abcdef":
        (ws / name).mkdir()
    monkeypatch.setattr(git_config_guard, "MAX_FOLDERS", 3)
    unwalked: dict = {}
    git_config_guard._walk(ws, (), unwalked)
    assert unwalked == {ws: "more than 3 folders to check"}


def test_a_git_folder_with_no_head_is_not_a_repository_but_its_configs_are_walked(ws):
    (ws / ".git" / "info").mkdir(parents=True)
    (ws / ".git" / "config").write_text("[core]\n\tbare = false\n")
    configs, repos = git_config_guard._walk(ws)
    assert repos == [] and configs == [ws / ".git" / "config"]
    (ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert git_config_guard._walk(ws)[1] == [ws / ".git"]


@pytest.mark.macos
@seatbelt
def test_after_the_command_a_folder_it_cant_read_is_unresolved_alone_and_left_as_it_is(ws):
    """Its repository was checked before; the folder can't be read after: it is unresolved alone (not the work
    folder), and its config, which can't be read, isn't written back over."""
    _git(ws, "init", "-q")
    locked = ws / "locked"
    locked.mkdir()
    _git(locked, "init", "-q")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    assert locked / ".git" / "config" in saved.files
    locked.chmod(0)
    outcome = git_config_guard.restore(saved)
    assert set(outcome.unresolved) >= {locked} and ws not in outcome.unresolved and not outcome.unchecked
    assert outcome.restored == [] and outcome.held == []


@pytest.mark.macos
@seatbelt
def test_after_the_command_past_the_cap_the_whole_folder_is_unresolved_as_before(ws, monkeypatch):
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    for name in "abcdef":
        (ws / name).mkdir()
    monkeypatch.setattr(git_config_guard, "MAX_FOLDERS", 3)
    outcome = git_config_guard.restore(saved)
    assert outcome.unchecked and set(outcome.unresolved) == {ws}


def test_git_passes_a_git_folder_with_no_head_by(ws):
    """The premise, measured with git: the repository above answers; with none, there is none."""
    _git(ws, "init", "-q")
    (ws / "in" / ".git" / "objects").mkdir(parents=True)
    (ws / "in" / ".git" / "refs").mkdir()
    ran = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=ws / "in", capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "HOME": str(ws), "GIT_CONFIG_NOSYSTEM": "1"}, timeout=60)
    assert ran.returncode == 0 and Path(ran.stdout.strip()) == ws / ".git"


def _incomplete(ws: Path, entry: Path) -> git_config_guard.Snapshot:
    return git_config_guard.Snapshot(ws, {}, viewed=True, repos={entry: None})


def test_fences_are_the_git_folder_the_link_and_its_target_not_the_working_tree(ws, tmp_path):
    (ws / "r" / ".git").mkdir(parents=True)
    assert git_config_guard.fences(_incomplete(ws, ws / "r" / ".git")) == {ws / "r" / ".git": "git couldn't answer for it"}
    target = ws / f"{STAND_IN}-gitdir"
    target.mkdir()
    (ws / "l").mkdir()
    (ws / "l" / ".git").symlink_to(target)
    assert set(git_config_guard.fences(_incomplete(ws, ws / "l" / ".git"))) == {ws / "l" / ".git", target}
    saved = git_config_guard.Snapshot(ws, {}, viewed=True, unwalked={ws / "x": "a folder could not be read"})
    assert git_config_guard.fences(saved) == {ws / "x": "a folder could not be read"}


def test_resolve_hands_on_the_git_folders_of_what_is_still_unresolved(ws, monkeypatch):
    (ws / "r" / ".git").mkdir(parents=True)
    git = ws / "r" / ".git"
    whole = git_config_guard.Snapshot(ws, {}, viewed=True, repos={git: (git, git, git / "hooks")})
    git_config_guard.keep_unresolved({ws / "r": "git couldn't answer for it", ws / "f": "a folder"}, whole)
    monkeypatch.setattr(git_config_guard, "restore", lambda s, o=None: git_config_guard.Outcome(
        unresolved={ws / "r": "git couldn't answer for it", ws / "f": "a folder"}))
    with pytest.raises(git_config_guard.Refused) as refused:
        git_config_guard.resolve("ls", ws)
    assert refused.value.left == {git: "git couldn't answer for it", ws / "f": "a folder"}


def test_an_incomplete_snapshot_never_replaces_the_last_complete_one(ws):
    """#1106 review (b): the point a later check compares against stays the last complete snapshot."""
    git = ws / "r" / ".git"
    git.mkdir(parents=True)
    whole = git_config_guard.Snapshot(ws, {}, viewed=True, repos={git: (git, git, git / "hooks")})
    broken = _incomplete(ws, git)
    assert git_config_guard.complete(whole) and not git_config_guard.complete(broken)
    unread = git_config_guard.Snapshot(ws, {}, viewed=True, repos=whole.repos, unwalked={ws / "x": "a folder"})
    assert not git_config_guard.complete(unread)                   # a folder it couldn't read: not complete either
    git_config_guard.keep_unresolved({ws / "r": "first"}, whole)
    git_config_guard.keep_unresolved({ws / "r": "again"}, broken)
    assert git_config_guard.UNRESOLVED[ws / "r"] == ("again", whole)
    git_config_guard.keep_unresolved({ws / "n": "new"}, broken)
    kept = git_config_guard.UNRESOLVED[ws / "n"]
    assert kept[0] == "new" and kept[1].files == {} and kept[1].repos == {}                 # compared as new


@pytest.mark.macos
@seatbelt
def test_a_mark_with_nothing_to_recover_to_clears_once_the_user_fixes_the_repository(ws):
    """#1106 review (b): the mark doesn't stick: the user fixes it, the next check completes, the fence is gone."""
    repo = ws / "r"
    repo.mkdir()
    (repo / ".git").write_text("x")                                   # git can't answer for it
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    git_config_guard.keep_unresolved(git_config_guard.incomplete(saved), saved)
    assert git_config_guard.UNRESOLVED[repo][1].files == {}                                 # kept: nothing
    with pytest.raises(git_config_guard.Refused):
        git_config_guard.resolve("ls", repo)
    (repo / ".git").unlink()
    _git(repo, "init", "-q")                                          # the user fixes it
    assert git_config_guard.resolve("ls", repo) is not None and repo not in git_config_guard.UNRESOLVED


def test_the_profile_fences_with_denies_only(ws):
    """#1106 review (a), round 3: a fence adds denies and nothing else (the fence, and its folders above it held), so
    it can't widen what the profile allows."""
    folder = ws / "sub" / "f"
    folder.mkdir(parents=True)
    fenced = command_sandbox.commands_profile(ws, fenced=[folder]).splitlines()
    plain = command_sandbox.commands_profile(ws).splitlines()
    added = [line for line in fenced if line not in plain]
    assert added and all(line.startswith("(deny file-write*") for line in added), added
    assert all(line in fenced for line in plain)
    assert f"(deny file-write* {subpath(folder)})" in fenced
    assert command_sandbox.commands_profile(ws, fenced=[]).splitlines() == plain


def _sandboxed(profile: str, folder: Path, command: str, cwd: Path | None = None):
    import subprocess
    path = folder / "zz-profile.sb"
    path.write_text(profile)
    try:
        return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), "/bin/sh", "-c", command], cwd=cwd or folder,
                              capture_output=True, text=True, timeout=30)
    finally:
        path.unlink()


@pytest.mark.macos
@seatbelt
@pytest.mark.parametrize("where", ["outside the writable roots", "in plan mode", "held names inside it"])
def test_a_fence_never_lets_anything_be_removed(tmp_path, where):
    """#1106 review findings 1-3, on the kernel: a fence on a folder outside the work folder (a linked worktree's main
    one), the work folder fenced in plan mode, and held run-later files inside a fence: nothing is removed or renamed.
    Before, the fence's unlink allow reached all three."""
    work, outside, temp = tmp_path / "work", tmp_path / "main", tmp_path / "temp"
    for folder in (work, outside, temp):
        folder.mkdir()
    (outside / "uncommitted.txt").write_text("zz\n")
    (work / "keep.txt").write_text("zz\n")
    (work / ".git" / "hooks").mkdir(parents=True)
    (work / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    (work / ".vscode").mkdir()
    (work / ".vscode" / "settings.json").write_text("{}\n")
    real = Path(os.path.realpath(work))
    if where == "outside the writable roots":
        profile = command_sandbox.commands_profile(real, temp=temp, fenced=[Path(os.path.realpath(outside))])
        tries = [f"rm -f {outside}/uncommitted.txt"]
        kept = [outside / "uncommitted.txt"]
    elif where == "in plan mode":
        profile = command_sandbox.commands_profile(real, temp=temp, read_only=True, fenced=[real])
        tries = ["rm -f keep.txt"]
        kept = [work / "keep.txt"]
    else:
        profile = command_sandbox.commands_profile(real, temp=temp, fenced=[real / ".git", real / ".vscode"])
        tries = ["rm -f .git/hooks/pre-commit", "rm -f .vscode/settings.json", "mv .git/hooks zz-hooks"]
        kept = [work / ".git" / "hooks" / "pre-commit", work / ".vscode" / "settings.json"]
    for command in tries:
        assert _sandboxed(profile, temp, f"cd {real} && {command}").returncode != 0, command
    assert all(path.exists() for path in kept)


# ── terminal_exec in the real sandbox ────────────────────────────────────────

async def _run(cmd: str, ws: Path) -> dict:
    return await terminal_exec.run(cmd, cwd=ws, sandbox=True, offline=True, timeout_s=60)


@pytest.mark.macos
@seatbelt
async def test_a_tool_cache_holding_a_repository_git_cant_answer_for(ws):
    """The command runs; the repository's `.git` can't be rewritten, the work folder can; removing the cache clears
    it and the next command has no fence."""
    gitfile = ws / ".tool-cache" / "git" / "db" / ".git"
    gitfile.parent.mkdir(parents=True)
    gitfile.write_text("x")
    _git(ws, "init", "-q")
    result = await _run(f'echo hello; echo made > a.txt; printf "gitdir: {ws}" > {gitfile}; echo exit=$?', ws)
    assert result["stdout"].split() == ["hello", "exit=1"] and (ws / "a.txt").read_text() == "made\n"
    assert gitfile.read_text() == "x" and "couldn't write there" in result["git_config_note"]
    assert str(gitfile) in result["git_config_note"]
    refused = await _run("rm -rf .tool-cache; echo done", ws)
    assert gitfile.exists() and "not even to remove" in refused["git_config_note"]       # #1106 review (a)
    import shutil
    shutil.rmtree(ws / ".tool-cache")                                     # the user removes it
    after = await _run("echo again > b.txt && cat b.txt", ws)
    assert after["ok"] and "couldn't write there" not in after.get("git_config_note", "")


@pytest.mark.macos
@seatbelt
async def test_past_the_folder_cap_a_command_still_runs_and_writes_nothing(ws, monkeypatch):
    for name in "abcdef":
        (ws / "big" / name).mkdir(parents=True)
    monkeypatch.setattr(git_config_guard, "MAX_FOLDERS", 4)
    result = await _run("echo hello; echo x > new.txt; echo exit=$?", ws)
    assert result["stdout"].split() == ["hello", "exit=1"] and not (ws / "new.txt").exists()
    assert "more than 4 folders" in result["git_config_note"] and "smaller subfolder" in result["git_config_note"]
    assert (await _run("rm -rf big; echo done", ws))["stdout"].strip() == "done" and (ws / "big" / "a").exists()


@pytest.mark.macos
@seatbelt
async def test_a_folder_it_cant_read_is_fenced_and_the_rest_is_written(ws):
    _git(ws, "init", "-q")
    _unreadable(ws / "locked")
    result = await _run("echo hello > a.txt && cat a.txt", ws)
    assert result["ok"] and result["stdout"].strip() == "hello"
    assert str(ws / "locked") in result["git_config_note"]


@pytest.mark.macos
@seatbelt
async def test_a_half_made_repository_from_a_stopped_git_init_locks_nothing(ws):
    first = await _run("git init -q; echo done", ws)
    assert first["stdout"].strip() == "done" and not (ws / ".git" / "HEAD").exists()
    for cmd in ("echo hello", "echo x > a.txt && cat a.txt"):
        result = await _run(cmd, ws)
        assert result["ok"] and "couldn't" not in result.get("git_config_note", ""), (cmd, result)


@pytest.mark.macos
@seatbelt
def test_a_git_folder_a_command_completes_is_new_after_it(ws, tmp_path):
    """The headless `.git` skipped before the command; completed with a hook during it: quarantined, as a new one."""
    (ws / ".git").mkdir()
    (ws / ".git" / "description").write_text("d\n")
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    assert saved.repos == {}
    for name in ("objects", "refs", "hooks"):
        (ws / ".git" / name).mkdir()
    (ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (ws / ".git" / "hooks" / "pre-commit").write_text(f"#!/bin/sh\n# {STAND_IN}\n")
    outcome = git_config_guard.restore(saved)
    assert outcome.quarantined == ["pre-commit"] and not (ws / ".git" / "hooks" / "pre-commit").exists()


@pytest.mark.macos
@seatbelt
async def test_an_unresolved_repository_fences_the_next_command_instead_of_refusing_it(ws, monkeypatch):
    _git(ws, "init", "-q")
    real = git_config_guard.restore

    def failing(saved, outcome=None):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(git_config_guard, "restore", failing)                  # the check after it can't finish
    await _run("true", ws)
    assert ws in git_config_guard.UNRESOLVED
    result = await _run('echo hello > a.txt; echo hook > .git/hooks/pre-commit; echo exit=$?', ws)
    assert result["stdout"].strip() == "exit=1" and (ws / "a.txt").read_text() == "hello\n"
    assert not (ws / ".git" / "hooks" / "pre-commit").exists() and "couldn't write there" in result["git_config_note"]
    monkeypatch.setattr(git_config_guard, "restore", real)
    assert (await _run("echo ok", ws))["ok"] and git_config_guard.UNRESOLVED == {}


@pytest.mark.macos
@seatbelt
def test_a_setting_written_through_an_include_while_fenced_is_caught_against_the_last_complete_check(ws):
    """#1106 review finding 4: the repository includes ../team.gitconfig. Command 1 breaks it (a HEAD git can't read),
    command 2 runs fenced and writes core.fsmonitor into the included file, which the fence doesn't cover. Before, the
    incomplete snapshot of command 2 became the point to compare against, so the setting was never caught; now the
    last complete one stays, and once the user fixes the repository the included file is quarantined."""
    repo = ws / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    team = ws / "team.gitconfig"
    team.write_text("[user]\n\tname = zz\n")
    with (repo / ".git" / "config").open("a") as config:
        config.write("[include]\n\tpath = ../../team.gitconfig\n")
    first = git_config_guard.snapshot(ws, grant=False, view=True)
    assert git_config_guard.complete(first)
    head = (repo / ".git" / "HEAD").read_text()
    (repo / ".git" / "HEAD").write_text("zz-not-a-ref\n")                       # command 1 breaks it
    git_config_guard.keep_unresolved(git_config_guard.restore(first).unresolved, first)
    assert git_config_guard.UNRESOLVED[repo][1] is first
    second = git_config_guard.snapshot(ws, grant=False, view=True)              # command 2: fenced
    assert not git_config_guard.complete(second)
    with team.open("a") as out:
        out.write(f"[core]\n\tfsmonitor = {STAND_IN}\n")                         # outside the fence
    git_config_guard.keep_unresolved(git_config_guard.restore(second).unresolved, second)
    assert git_config_guard.UNRESOLVED[repo][1] is first                        # still the complete one
    (repo / ".git" / "HEAD").write_text(head)                                    # the user fixes it
    outcome = git_config_guard.resolve("git status", repo)
    assert outcome is not None and repo not in git_config_guard.UNRESOLVED
    assert not team.exists() and outcome.includes_moved, outcome


# ── round 3 (P3): nothing kept is compared with nothing; no rename round a fence ────────────────────────────────────

async def _sandbox_run(cmd: str, ws: Path) -> dict:
    return await terminal_exec.run(cmd, cwd=ws, sandbox=True, offline=True, timeout_s=60)


def _reads_the_setting(repo: Path) -> bool:
    """Whether git, as it runs in `repo` (includes followed, no user or system config), reads core.fsmonitor."""
    import subprocess
    ran = subprocess.run(["git", "-C", str(repo), "config", "--includes", "--get", "core.fsmonitor"],
                         env={"PATH": "/usr/bin:/bin", "HOME": str(repo), "GIT_CONFIG_NOSYSTEM": "1",
                              "GIT_CONFIG_GLOBAL": os.devnull}, capture_output=True, text=True, timeout=60)
    return STAND_IN in ran.stdout


def _team(ws: Path, git: Path) -> Path:
    team = ws / "team.gitconfig"
    team.write_text("[user]\n\tname = zz\n")
    with (git / "config").open("a") as config:
        config.write("[include]\n\tpath = ../../team.gitconfig\n")
    return team


@pytest.mark.macos
@seatbelt
async def test_with_an_uncheckable_tool_cache_beside_it_a_setting_written_while_fenced_is_still_caught(ws):
    """#1106 round 2, chain (i): a tool cache git can't answer for makes no snapshot complete, so the mark keeps
    nothing. Then the repository is compared with nothing (as new): the included file the fenced command wrote into
    is quarantined, not adopted, once the user fixes the repository."""
    (ws / ".tool-cache" / "git" / "db").mkdir(parents=True)
    (ws / ".tool-cache" / "git" / "db" / ".git").write_text("x")
    repo = ws / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    team = _team(ws, repo / ".git")
    head = (repo / ".git" / "HEAD").read_text()
    await _sandbox_run("printf 'zz-not-a-ref\\n' > r/.git/HEAD", ws)                      # command 1 breaks it
    assert git_config_guard.UNRESOLVED[repo][1].files == {}                                 # kept: nothing
    await _sandbox_run(f"printf '[core]\\n\\tfsmonitor = {STAND_IN}\\n' >> team.gitconfig", ws)
    assert STAND_IN in team.read_text()                                                     # outside the fence
    (repo / ".git" / "HEAD").write_text(head)                                               # the user fixes it
    await _sandbox_run("echo ok", ws)
    assert not _reads_the_setting(repo)            # compared as new: the include put back (or the file quarantined)


@pytest.mark.macos
@seatbelt
async def test_a_repository_the_model_breaks_and_repairs_itself_is_still_caught(ws):
    """#1106 round 2, chain (ii), no user step: a separate git folder, broken by command 1; command 2 writes the
    include and tries to repair the repository by renaming its git folder's parent away and back."""
    (ws / ".tool-cache" / "git" / "db").mkdir(parents=True)
    (ws / ".tool-cache" / "git" / "db" / ".git").write_text("x")
    (ws / "gd").mkdir()
    _git(ws, "init", "-q", f"--separate-git-dir={ws}/gd/r", "r")
    team = _team(ws, ws / "gd" / "r")
    await _sandbox_run("printf 'zz-not-a-ref\\n' > gd/r/HEAD", ws)
    await _sandbox_run(f"printf '[core]\\n\\tfsmonitor = {STAND_IN}\\n' >> team.gitconfig; mv gd gd2; "
                       "printf 'ref: refs/heads/main\\n' > gd2/r/HEAD; mv gd2 gd", ws)
    assert (ws / "gd" / "r" / "HEAD").read_text().startswith("zz-not-a-ref")              # the repair was refused
    (ws / "gd" / "r" / "HEAD").write_text("ref: refs/heads/main\n")                        # the user repairs it
    assert STAND_IN in team.read_text()                                                     # it was written
    await _sandbox_run("echo ok", ws)
    assert not _reads_the_setting(ws / "r")


@pytest.mark.macos
@seatbelt
@pytest.mark.parametrize("fence", ["a .git file", "a separate git folder", "a folder it couldn't read"])
def test_no_rename_above_a_fence_gets_round_it(tmp_path, fence):
    """#1106 round 2, finding 2: `mv sub sub2 && <write into the fence by its new path> && mv sub2 sub`."""
    work, temp = tmp_path / "work", tmp_path / "temp"
    work.mkdir()
    temp.mkdir()
    real = Path(os.path.realpath(work))
    target = {"a .git file": real / "sub" / "r" / ".git", "a separate git folder": real / "sub" / "gd" / "config",
              "a folder it couldn't read": real / "sub" / "locked" / "x"}[fence]
    target.parent.mkdir(parents=True)
    target.write_text("orig\n")
    fenced = target if fence == "a .git file" else target.parent
    profile = command_sandbox.commands_profile(real, temp=temp, fenced=[fenced])
    moved = str(target.relative_to(real)).replace("sub/", "sub2/", 1)
    ran = _sandboxed(profile, temp, f"cd {real} && mv sub sub2 && echo zz >> {moved} && mv sub2 sub")
    assert ran.returncode != 0 and target.read_text() == "orig\n" and (real / "sub").is_dir()


@pytest.mark.macos
@seatbelt
def test_the_fence_holds_inside_a_reopened_closed_folder(tmp_path):
    """The fence's deny comes after the reopen of a work folder inside a closed one (its order pinned by behaviour):
    the rest of the work folder is written, the fenced part isn't."""
    closed = Path(os.path.realpath(tmp_path)) / "closed"
    work, temp = closed / "work", tmp_path / "temp"
    (work / "f").mkdir(parents=True)
    temp.mkdir()
    profile = command_sandbox.commands_profile(work, temp=temp, closed=[closed], fenced=[work / "f"])
    assert _sandboxed(profile, temp, "echo ok > other.txt", cwd=work).returncode == 0    # started there, as commands are
    assert _sandboxed(profile, temp, "echo zz > f/x", cwd=work).returncode != 0 and not (work / "f" / "x").exists()


def test_a_mark_kept_as_new_fences_the_git_folder_found_there_now(ws, monkeypatch):
    """Kept "as new" holds no repositories: the fence is the git folders found there now, a separate one included,
    not the top only (whose own fence wouldn't cover a git folder elsewhere)."""
    (ws / "gd" / "r").mkdir(parents=True)
    (ws / "r").mkdir()
    (ws / "r" / ".git").write_text(f"gitdir: {ws / 'gd' / 'r'}\n")
    git_config_guard.keep_unresolved({ws / "r": "git couldn't answer for it"}, _incomplete(ws, ws / "r" / ".git"))
    monkeypatch.setattr(git_config_guard, "restore", lambda s, o=None: git_config_guard.Outcome(
        unresolved={ws / "r": "git couldn't answer for it"}))
    with pytest.raises(git_config_guard.Refused) as refused:
        git_config_guard.resolve("ls", ws)
    assert set(refused.value.left) == {ws / "r" / ".git", ws / "gd" / "r"}
