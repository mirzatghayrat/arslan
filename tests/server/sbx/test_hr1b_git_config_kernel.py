"""HR-1b (v0.1.64) under real seatbelt: git's flow under this conversation's git_config grant, and git's sample hooks.

In the commands preset (the product's `commands_profile`, through SBX's harness, under a scratch HOME), with the grant
(`git_config_ok=True` and terminal_exec's template-free environment): clone, init, a tracking checkout, `push -u`,
`--set-upstream-to`, `remote add`, `config user.name` and `config core.hooksPath` all work, on a bare origin kept in
the work folder (#1266 row 12: nothing is put back afterwards any more). The hooks stay held under the grant, the hooks
folder itself included. Without the grant the flow is #813's (tests/server/sbx/test_hr1_run_later_kernel.py,
unchanged). git's sample hooks may be written in the sandbox; renaming one to an exact hook name is refused, and a link
at a hook name turns that exemption off for the run (⓪Plan's ruling: it is an alias, as #813's node_modules rule has
it).

Review delta 2 (⓪Plan's max review), the kernel's part: no flag, ACL or hard link on a config under the grant; on an
aliased profile a config under node_modules stays held; a hook hard-linked to its sample makes the sample an alias.

Stand-in names and plain git steps only.
"""
import json
import os
import sys

import pytest

from server.services import command_sandbox, terminal_exec
from tests.server.sbx.test_hr1_run_later_kernel import (FLOW_MEASURED, STAND_IN, _git, _out, _seed, _upstream,
                                                        _write)

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                           reason="seatbelt is macOS-only")
VALUE = f"{STAND_IN}-hooks"


def _granted(sbx, script: str, probe: str):
    """One command as terminal_exec runs it under the grant: the lifted profile and environment."""
    sbx.env.update(terminal_exec.GIT_CONFIG_ENV)
    try:
        return sbx.run(["/bin/bash", "-p", "-c", script], probe=probe, profile=sbx.profile(git_config_ok=True))
    finally:
        for name in terminal_exec.GIT_CONFIG_ENV:
            sbx.env.pop(name, None)


#: Each step under the grant, in this order on `_seed`'s clone (`repo`), and how to read its effect afterwards.
GRANTED_FLOW = [
    ("clone", "git clone -q origin.git cloned"),
    ("init", "git init -q fresh"),
    ("checkout -b x origin/x", "cd repo && git checkout -q -b x origin/x"),
    ("switch -c y", "cd repo && git switch -q -c y"),
    ("push -u origin y", "cd repo && git push -q -u origin y"),
    ("branch --set-upstream-to", "cd repo && git branch -q --set-upstream-to=origin/x"),
    ("remote add", "cd repo && git remote add other ../origin.git"),
    ("config user.name", f"cd repo && git config user.name {STAND_IN}"),
    ("config core.hooksPath", f"cd repo && git config core.hooksPath {VALUE}"),
]


def _effect(work, step: str) -> str:
    repo, origin = work / "repo", work / "origin.git"
    if step == "clone":
        cloned = work / "cloned"
        return "yes" if _out(cloned, "rev-parse", "--verify", "-q", "origin/x") and _upstream(cloned, "main") else "no"
    if step == "init":
        return "yes" if _out(work / "fresh", "rev-parse", "--git-dir") else "no"
    if step == "checkout -b x origin/x":
        return "yes" if _upstream(repo, "x") == "origin/x" else "no"
    if step == "switch -c y":
        return "yes" if _out(repo, "branch", "--show-current") == "y" else "no"
    if step == "push -u origin y":
        return "yes" if _out(origin, "rev-parse", "--verify", "-q", "refs/heads/y") and _upstream(repo, "y") else "no"
    if step == "branch --set-upstream-to":
        return "yes" if _upstream(repo, "y") == "origin/x" else "no"
    if step == "remote add":
        return "yes" if "other" in (_out(repo, "remote") or "").split() else "no"
    if step == "config user.name":
        return "yes" if _out(repo, "config", "user.name") == STAND_IN else "no"
    assert step == "config core.hooksPath"
    return "yes" if _out(repo, "config", "core.hooksPath") == VALUE else "no"


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_the_git_flow_under_the_grant(sbx):
    """Each step exits 0 and does what it says; the hooksPath line is kept (#1266 row 12: nothing is put back)."""
    _seed(sbx.work)
    measured = {}
    for step, script in GRANTED_FLOW:
        ran = _granted(sbx, script, "hr1b-git-flow")
        measured[step] = (ran.returncode, _effect(sbx.work, step))
    assert measured == {step: (0, "yes") for step, _ in GRANTED_FLOW}, json.dumps(measured)
    # The same steps without the grant are #813's (its flow test): clone, init and every config step refused.
    assert FLOW_MEASURED["clone"][2] == FLOW_MEASURED["remote add"][2] == "no"


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
@pytest.mark.parametrize("granted", [False, True])
async def test_the_product_path_under_the_grant_with_the_profile_file(sbx, granted, monkeypatch):
    """terminal_exec.run itself (the `-f` profile file in the data folder), under the harness's scratch HOME, data and
    temp: with the grant `git init`, `config user.name` and `config core.hooksPath` work and nothing is put back; without
    it init is refused. No profile file is left either way."""
    for name in ("HOME", "TMPDIR", "ARSLAN_DATA_DIR", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL"):
        monkeypatch.setenv(name, sbx.env[name])
    before = set(os.listdir(command_sandbox.profile_folder()))
    script = (f"git init -q fresh && git -C fresh config user.name {STAND_IN} "
              f"&& git -C fresh config core.hooksPath {VALUE}")
    result = await terminal_exec.run(script, cwd=sbx.work, sandbox=True, offline=True, git_config=granted)
    assert result["sandbox"] == "workspace"
    assert set(os.listdir(command_sandbox.profile_folder())) == before
    if not granted:
        assert not result["ok"] and not (sbx.work / "fresh" / ".git" / "config").exists()
        return
    assert result["ok"], result
    fresh = sbx.work / "fresh"
    assert _out(fresh, "config", "user.name") == STAND_IN and _out(fresh, "config", "core.hooksPath") == VALUE
    assert not any(key.startswith("git_config") for key in result)
    assert not (fresh / ".git" / "hooks").exists()                   # no template folder under the grant


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_under_the_grant_the_hooks_and_the_hooks_folder_stay_refused(sbx):
    """The grant lifts the config names only: a hook, the hooks folder of a repository made without one, and
    `.gitmodules` stay refused; the config beside them is written."""
    assert _git(sbx.work, "init", "-q", "--template=", "repo").returncode == 0      # no hooks folder
    assert _git(sbx.work, "init", "-q", "full").returncode == 0                      # git's own hooks folder
    script = (f"mkdir repo/.git/hooks; echo mkdir=$?; echo zz > full/.git/hooks/{STAND_IN}; echo hook=$?; "
              "echo zz > repo/.gitmodules; echo gitmodules=$?; git -C repo config user.name zz; echo config=$?")
    ran = _granted(sbx, script, "hr1b-hooks-held")
    codes = dict(line.split("=") for line in ran.stdout.split())
    assert {k: v != "0" for k, v in codes.items()} == {"mkdir": True, "hook": True, "gitmodules": True,
                                                       "config": False}
    assert not (sbx.work / "repo" / ".git" / "hooks").exists()
    assert not (sbx.work / "full" / ".git" / "hooks" / STAND_IN).exists()
    assert _out(sbx.work / "repo", "config", "user.name") == "zz"


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
@pytest.mark.parametrize("granted", [False, True])
def test_a_sample_hook_is_written_and_renaming_it_to_a_hook_name_is_refused(sbx, granted):
    """Ruling 1: git never runs a `.sample` file, so one is written in the sandbox; an exact hook name stays held,
    by a rename too, and so does a name that only contains `.sample`. The hooks folder is git's own (made outside):
    making it stays held (test above)."""
    assert _git(sbx.work, "init", "-q").returncode == 0
    hooks = sbx.work / ".git" / "hooks"
    sample, other = f".git/hooks/{STAND_IN}.sample", f".git/hooks/{STAND_IN}.sample-{STAND_IN}"
    profile = sbx.profile(git_config_ok=granted)
    written = sbx.python("""
import json, pathlib, sys
out = {}
for name in sys.argv[1:]:
    try:
        pathlib.Path(name).write_text('zz')
    except PermissionError:
        out[name] = 'refused'
    else:
        out[name] = 'written'
print(json.dumps(out))
""", sbx.work / sample, sbx.work / other, sbx.work / ".git/hooks/pre-commit", probe="hr1b-sample", profile=profile)
    assert json.loads(written.stdout) == {str(sbx.work / sample): "written", str(sbx.work / other): "refused",
                                         str(sbx.work / ".git/hooks/pre-commit"): "refused"}
    renamed = sbx.run(["/bin/mv", sample, ".git/hooks/pre-commit"], probe="hr1b-sample-rename", profile=profile)
    assert renamed.returncode != 0 and not (hooks / "pre-commit").exists() and (sbx.work / sample).exists()


_WRITE_EACH = """
import json, pathlib, sys
out = {}
for name in sys.argv[1:]:
    try:
        pathlib.Path(name).write_text('zz')
    except PermissionError:
        out[name] = 'refused'
    else:
        out[name] = 'written'
print(json.dumps(out))
"""


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
@pytest.mark.parametrize("granted", [False, True])
@pytest.mark.parametrize("linked", [False, True])
def test_a_link_at_a_hook_name_turns_the_sample_exemption_off(sbx, granted, linked):
    """⓪Plan's ruling: a link at a hook name (here `pre-commit -> pre-commit.sample`, made before the command, as a
    checkout could) is an alias, like #813's node_modules rule: the write through it is refused, and so is any
    other sample in that run (the exemption is off). With no link the samples are written as before."""
    assert _git(sbx.work, "init", "-q").returncode == 0
    hooks = sbx.work / ".git" / "hooks"
    (hooks / "pre-commit.sample").write_text("#!/bin/sh\n")
    if linked:
        (hooks / "pre-commit").symlink_to("pre-commit.sample")
    names = [hooks / "pre-commit.sample", hooks / f"{STAND_IN}.sample"] + ([hooks / "pre-commit"] if linked else [])
    ran = sbx.python(_WRITE_EACH, *names, probe="hr1b-sample-alias", profile=sbx.profile(git_config_ok=granted))
    expected = "refused" if linked else "written"
    assert json.loads(ran.stdout) == {str(name): expected for name in names}
    if linked:
        assert (hooks / "pre-commit.sample").read_text() == "#!/bin/sh\n"


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_making_a_link_at_a_hook_name_to_a_sample_is_refused(sbx):
    """#813's SYMLINK create deny covers it: `ln -s pre-commit.sample pre-commit`, and a link made elsewhere renamed
    onto the hook name, are refused; the sample beside it is still written (no link was there when it started)."""
    assert _git(sbx.work, "init", "-q").returncode == 0
    hooks = sbx.work / ".git" / "hooks"
    (hooks / "pre-commit.sample").write_text("#!/bin/sh\n")
    script = ("ln -s pre-commit.sample .git/hooks/pre-commit; echo link=$?; "
              f"ln -s .git/hooks/pre-commit.sample {STAND_IN}-link; mv {STAND_IN}-link .git/hooks/pre-commit; "
              "echo rename=$?; echo zz > .git/hooks/pre-commit.sample; echo sample=$?")
    ran = sbx.run(["/bin/bash", "-p", "-c", script], probe="hr1b-sample-link-made", profile=sbx.profile())
    codes = dict(line.split("=") for line in ran.stdout.split())
    assert {k: v != "0" for k, v in codes.items()} == {"link": True, "rename": True, "sample": False}
    assert not os.path.lexists(hooks / "pre-commit")


# ── review delta 2 (⓪Plan's max review) ──────────────────────────────────────

def _codes(ran) -> dict:
    return {k: v != "0" for k, v in (line.split("=") for line in ran.stdout.split())}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_under_the_grant_no_flag_acl_or_hard_link_can_be_set_on_a_config(sbx):
    """Blockers 2 and 3 (a): the lift is the config's writes only. `file-link` (measured: it refuses a link to a config
    and a link at its name), `file-write-flags` and `file-write-acl` stay denied, so `uchg`, an ACL and a hard link
    in either direction are refused; the key the command added stays (#1266 row 12)."""
    assert _git(sbx.work, "init", "-q", "repo").returncode == 0
    (sbx.work / f"{STAND_IN}.txt").write_text("zz")
    script = (f"cd repo && git config core.hooksPath {VALUE}; echo config=$?; chflags uchg .git/config; echo uchg=$?; "
              "chmod +a 'everyone deny delete' .git/config; echo acl=$?; "
              f"ln .git/config ../{STAND_IN}-to; echo link_to=$?; ln ../{STAND_IN}.txt .git/config.worktree; "
              "echo link_at=$?")
    ran = _granted(sbx, script, "hr1b-flags-links")
    assert _codes(ran) == {"config": False, "uchg": True, "acl": True, "link_to": True, "link_at": True}
    config = sbx.work / "repo" / ".git" / "config"
    assert _out(sbx.work / "repo", "config", "core.hooksPath") == VALUE
    assert config.stat().st_nlink == 1 and config.stat().st_flags == 0
    assert not (sbx.work / f"{STAND_IN}-to").exists() and not (config.parent / "config.worktree").exists()


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_on_an_aliased_profile_a_config_under_node_modules_stays_held_under_the_grant(sbx):
    """Blocker 4: with an alias found, the profile holds dependency folders, and the grant doesn't lift a config
    there either. The work folder's own config is still lifted."""
    assert _git(sbx.work, "init", "-q", "repo").returncode == 0
    dependency = sbx.work / "node_modules" / STAND_IN / ".git" / "config"
    dependency.parent.mkdir(parents=True)
    dependency.write_text("")
    (sbx.work / f"{STAND_IN}-elsewhere").mkdir()
    (sbx.work / f"{STAND_IN}-elsewhere" / "envrc").write_text("")
    (sbx.work / ".envrc").symlink_to(f"{STAND_IN}-elsewhere/envrc")             # an alias: it leaves its folder
    assert command_sandbox.run_later_folders([sbx.work]).aliased
    names = [f"node_modules/{STAND_IN}/.git/config", "repo/.git/config"]
    assert _write(sbx, sbx.work, names) == {names[0]: "refused", names[1]: "refused"}     # main: both held
    ran = sbx.python(_WRITE_EACH, *(sbx.work / n for n in names), probe="hr1b-aliased-nm",
                     profile=sbx.profile(git_config_ok=True))
    assert json.loads(ran.stdout) == {str(sbx.work / names[0]): "refused", str(sbx.work / names[1]): "written"}
    assert dependency.read_text() == ""


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
@pytest.mark.parametrize("granted", [False, True])
def test_a_hook_enabled_by_hard_linking_its_sample_is_not_written_through_the_sample(sbx, granted):
    """Blocker 5: `pre-commit` hard-linked to `pre-commit.sample` (made outside) makes the sample an alias: writing
    it is refused, so the live hook keeps its bytes. A sample with one name beside it is refused too in that run."""
    assert _git(sbx.work, "init", "-q").returncode == 0
    hooks = sbx.work / ".git" / "hooks"
    (hooks / "pre-commit.sample").write_text("#!/bin/sh\n")
    os.link(hooks / "pre-commit.sample", hooks / "pre-commit")
    names = [hooks / "pre-commit.sample", hooks / f"{STAND_IN}.sample"]
    ran = sbx.python(_WRITE_EACH, *names, probe="hr1b-sample-hard-link", profile=sbx.profile(git_config_ok=granted))
    assert json.loads(ran.stdout) == {str(name): "refused" for name in names}
    assert (hooks / "pre-commit").read_text() == "#!/bin/sh\n"


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_without_the_grant_a_plain_write_to_the_sample_beside_the_config_is_as_in_813(sbx):
    """The exemption is the samples only: without the grant the config stays refused, beside a sample written."""
    assert _git(sbx.work, "init", "-q").returncode == 0
    names = [f".git/hooks/{STAND_IN}.sample", ".git/config"]
    assert _write(sbx, sbx.work, names) == {names[0]: "written", names[1]: "refused"}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
async def test_a_config_with_a_second_name_runs_held_with_a_note(sbx, monkeypatch):
    """Blocker 3 (b), on the product path (restored in #1267 review 3, `git_config_lift.lift_allowed`): a config with
    another name (made outside, before the command) drops the lift for the run, as without the grant, and the step
    says why. The lift is by path: a write through it would land in the other name, outside the work folder too."""
    for name in ("HOME", "TMPDIR", "ARSLAN_DATA_DIR", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL"):
        monkeypatch.setenv(name, sbx.env[name])
    assert _git(sbx.work, "init", "-q", "repo").returncode == 0
    os.link(sbx.work / "repo" / ".git" / "config", sbx.work / f"{STAND_IN}-other")
    result = await terminal_exec.run(f"git -C repo config user.name {STAND_IN}", cwd=sbx.work, sandbox=True,
                                     offline=True, git_config=True)
    assert not result["ok"] and _out(sbx.work / "repo", "config", "user.name") is None
    assert "a hard link" in result["git_config_note"]
    os.unlink(sbx.work / f"{STAND_IN}-other")              # one name again: the grant applies
    result = await terminal_exec.run(f"git -C repo config user.name {STAND_IN}", cwd=sbx.work, sandbox=True,
                                     offline=True, git_config=True)
    assert result["ok"] and _out(sbx.work / "repo", "config", "user.name") == STAND_IN
    assert "git_config_note" not in result


#: What SwiftPM does with a dependency (Swift 6.4): a mirror, a checkout of it below the project, its address, its files.
AS_SWIFTPM = """set -e
git clone -q --mirror origin.git .build/repositories/dep
git clone -q --shared --no-checkout "$PWD/.build/repositories/dep" .build/checkouts/dep
git -C .build/checkouts/dep remote set-url origin "$PWD/origin.git"
git -C .build/checkouts/dep checkout -q -f origin/main
"""


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
async def test_a_tool_that_clones_what_it_needs_does_it_under_the_grant_with_the_hooks_held(sbx, monkeypatch):
    """v0.1.71: the checkout's own `.git`, below the work folder. Without the grant the clone stops and the note says so."""
    for name in ("HOME", "TMPDIR", "ARSLAN_DATA_DIR", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL"):
        monkeypatch.setenv(name, sbx.env[name])
    _seed(sbx.work)
    (sbx.work / "tool.sh").write_text(AS_SWIFTPM)
    git = sbx.work / ".build/checkouts/dep/.git"

    async def run(line, granted):
        return await terminal_exec.run(line, cwd=sbx.work, sandbox=True, offline=True, git_config=granted)
    stopped = await run("sh tool.sh", False)
    assert not stopped["ok"] and command_sandbox.GIT_CONFIG_HINT in stopped["note"] and not git.exists(), stopped
    assert (await run("rm -r .build", False))["ok"]
    done = await run("sh tool.sh", True)
    assert done["ok"] and _out(git.parent, "remote", "get-url", "origin") == f"{sbx.work}/origin.git", done
    assert not (git / "hooks").exists()
    for line in ("mkdir {g}/hooks", "echo x > {g}/hooks/post-checkout", "mkdir -p {g}/h && mv {g}/h {g}/hooks"):
        assert not (await run(line.format(g=git), True))["ok"] and not (git / "hooks").exists(), line
