"""#1267 (v0.1.66, #1266 row 12): `git_config_lift`, which holds a run under the git_config card when a config the lift
reaches is a link or has a second name, or the work folder can't be looked through. It must find exactly what
`run_later.kernel_filters(git_config_ok=True)` lifts, wherever it is, not only in folders that look like repositories
(#1267 review 4, B1). The kernel side is tested under real seatbelt in test_git_guard_slim_kernel_1266.py.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from server.services import git_config_lift, run_later


@pytest.fixture
def ws(tmp_path, monkeypatch):
    folder = Path(os.path.realpath(tmp_path)) / "ws"
    folder.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: folder.parent / "home"))
    return folder


def _make(ws: Path, *names: str) -> list[Path]:
    out = []
    for name in names:
        path = ws / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[core]\n")
        out.append(path)
    return out


def _kernel_lifts(path: Path, ws: Path) -> bool:
    """What the profile's lift matches (kernel_filters' `lifted` part), with Python's re on the same patterns."""
    p = str(path)
    if not p.startswith(str(ws) + "/") or re.match(run_later._NESTED_GIT, p):
        return False
    if any(part.casefold() in {n.casefold() for n in run_later.DEPENDENCY_FOLDERS} for part in path.relative_to(ws).parts):
        return False
    data = re.match(run_later.deep_data_regex(), p) is not None          # a deep name's refs, logs and objects
    return any(re.match(run_later.pattern_regex(pattern), p) and not (data and run_later._deep(pattern))
               for pattern in run_later.GIT_CONFIG)


ALL_NAMES = ("app/.git/config", "app/.git/config.worktree", "app/.git/worktrees/w/config.worktree",
             "app/.git/modules/x/config", "deep/a/b/.git/config", "src/HEAD-only/.git/config",
             "Up/.GIT/CONFIG", "app/.git/modules/y/Config", "bare.git/config", "app/.git/modules/x/a/config",
             "app/.git/sub/.git/config", "app/.git/modules/x/.git/config", "node_modules/p/.git/config",
             "app/.git/worktrees/w/config", "app/.git/hooks/config",
             # #1267 review 5: a submodule's name of any depth, but not through its refs, logs or objects
             "app/.git/modules/libs/foo/config", "app/.git/modules/a/modules/b/Config", "app/.git/modules/refs/config",
             "app/.git/modules/x/refs/heads/config", "app/.git/modules/x/logs/refs/config",
             "app/.git/modules/x/objects/ab/config", "app/.git/modules/config", "app/.git/modules/x/hooks/config")


def test_it_finds_exactly_what_the_kernel_lifts(ws):
    made = _make(ws, *ALL_NAMES)
    (ws / "src" / "HEAD").write_text("ref: refs/heads/main\n")          # a parent that looks like a repository
    (ws / "src" / "commondir").write_text(".\n")
    found = set(git_config_lift.lifted(ws))
    assert found == {path for path in made if _kernel_lifts(path, ws)}
    assert {str(p.relative_to(ws)) for p in found} == {
        "app/.git/config", "app/.git/config.worktree", "app/.git/worktrees/w/config.worktree",
        "app/.git/modules/x/config", "deep/a/b/.git/config", "src/HEAD-only/.git/config", "Up/.GIT/CONFIG",
        "app/.git/modules/y/Config", "app/.git/modules/x/a/config", "app/.git/modules/libs/foo/config",
        "app/.git/modules/a/modules/b/Config", "app/.git/modules/refs/config", "app/.git/modules/x/hooks/config"}


def test_from_inside_a_git_folder_only_its_own_names(ws):
    made = _make(ws, "app/.git/config", "app/.git/modules/x/config", "other/.git/config")
    assert set(git_config_lift.lifted(ws / "app" / ".git" / "modules")) == {made[1]}
    assert set(git_config_lift.lifted(ws / "app" / ".git")) == {made[0], made[1]}


@pytest.mark.parametrize("name", ["app/.git/config", "app/.git/modules/x/config", "app/.git/worktrees/w/config.worktree",
                                  "src/repo/.git/config", "app/.git/modules/libs/foo/config"])
def test_a_second_name_or_a_link_holds_the_run_and_one_name_lets_it_lift(ws, tmp_path, name):
    [config] = _make(ws, name)
    (ws / "src" / "HEAD").parent.mkdir(exist_ok=True)
    (ws / "src" / "HEAD").write_text("ref: refs/heads/main\n")
    assert git_config_lift.lift_allowed(ws) == (True, "")
    os.link(config, tmp_path / "other")
    lift, note = git_config_lift.lift_allowed(ws)
    assert not lift and "a hard link" in note
    os.unlink(tmp_path / "other")
    config.rename(tmp_path / "real")
    config.symlink_to(tmp_path / "real")
    assert not git_config_lift.lift_allowed(ws)[0]


def test_what_the_profile_holds_anyway_is_not_walked(ws, tmp_path):
    """node_modules (the card changes nothing there), private and closed folders (`private_filters` hold them)."""
    for name in ("node_modules/p/.git/config", "shut/.git/config"):
        [config] = _make(ws, name)
        os.link(config, tmp_path / name.replace("/", "-"))
    assert git_config_lift.lift_allowed(ws, closed=[ws / "shut"]) == (True, "")
    assert not git_config_lift.lift_allowed(ws)[0]


def test_the_profile_holds_configs_in_a_private_folder_the_walk_skips(ws, monkeypatch):
    """#1267 review 5: the folders `lifted` skips as private or closed are the ones the profile keeps the config names
    denied in under the card, whether or not HR-1's walk listed them; not one the work folder is in."""
    from server.services.sandbox_profile import subpath
    music = ws / "media" / "Music"
    music.mkdir(parents=True)
    (ws.parent / "home").mkdir()
    (ws.parent / "home" / "Music").symlink_to(music)              # ~/Music is a link into the work folder
    [config] = _make(ws, "media/Music/r/.git/config")
    os.link(config, ws.parent / "other")
    assert git_config_lift.lift_allowed(ws, closed=[ws / "shut"]) == (True, "")       # skipped, as the profile holds it
    [git] = run_later.kernel_filters([ws], git_config_ok=True, closed=[ws / "shut"])[:1]
    lifted = [f for f in git if "config" in f and "require-any" in f]
    assert lifted and all(subpath(music) in f and subpath(ws / "shut") in f for f in lifted)
    assert all(subpath(ws.parent / "home" / "Documents") not in f for f in lifted)   # outside the work folder
    from server.services import command_sandbox                                 # the commands profile passes `closed`
    profile = command_sandbox.commands_profile(ws, git_config_ok=True, closed=[ws / "shut"])
    assert all(f" {subpath(ws / 'shut')}" in f for f in lifted) and all(f in profile for f in lifted)
    [inside] = run_later.kernel_filters([music], git_config_ok=True)[:1]         # working in it: lifted there
    assert all(f.count(subpath(music)) == 1 and f"(require-not {subpath(music)})" in f    # only as the work folder
               for f in inside if "config" in f and "require-any" in f)


def test_a_submodules_git_folders_count_toward_the_cap(ws, monkeypatch):
    _make(ws, "app/.git/modules/a/b/c/d/config")
    monkeypatch.setattr(git_config_lift, "MAX_FOLDERS", 4)
    lift, note = git_config_lift.lift_allowed(ws)
    assert not lift and "more than 4 folders" in note


def test_a_walk_that_cant_finish_holds_the_run(ws, monkeypatch):
    _make(ws, "a/b/c/.git/config")
    monkeypatch.setattr(git_config_lift, "MAX_FOLDERS", 2)
    lift, note = git_config_lift.lift_allowed(ws)
    assert not lift and "more than 2 folders" in note
    monkeypatch.setattr(git_config_lift, "MAX_FOLDERS", 30_000)
    os.chmod(ws / "a" / "b", 0)
    try:
        lift, note = git_config_lift.lift_allowed(ws)
    finally:
        os.chmod(ws / "a" / "b", 0o755)
    assert not lift and "couldn't read" in note


def test_no_link_is_followed(ws, tmp_path):
    [config] = _make(tmp_path / "elsewhere", "r/.git/config")
    os.link(config, tmp_path / "other")
    (ws / "link").symlink_to(tmp_path / "elsewhere")          # the kernel's lift is inside the work folder only
    assert git_config_lift.lift_allowed(ws) == (True, "")


@pytest.mark.parametrize("path, held", [
    (".git/modules/libs/foo/hooks/post-checkout", True), (".git/modules/a/modules/b/config", True),
    (".GIT/Modules/Libs/Foo/HOOKS/x", True), (".git/modules/refs/hooks/h", True), (".git/modules/x/hooks", True),
    (".git/modules/libs/foo/hooks/post-checkout.sample", False), (".git/modules/x/refs/remotes/o/feature/hooks", False),
    (".git/modules/x/logs/refs/heads/config", False), (".git/modules/x/objects/ab/config", False),
    (".git/modules/config", False), (".git/modules/x/info/exclude", False)])
def test_the_file_tools_hold_a_submodules_names_as_the_kernel_does(path, held):
    """#1267 review 5: a submodule's name of any depth under `.git/modules`, not through its refs, logs or objects:
    `run_later.matches` (the file tools) agrees with the profile's regexes for the same path."""
    full = f"/w/{path}"
    kernel = any(re.match(run_later.pattern_regex(p), full) and not (
                     run_later._deep(p) and re.match(run_later.deep_data_regex(), full))
                 and not (p in run_later.SAMPLE_HOOKS and re.match(run_later.pattern_regex(run_later.SAMPLE_HOOKS[p]), full))
                 for _, patterns in run_later.FAMILIES for p in patterns)
    assert run_later.matches(full) is held and kernel is held
