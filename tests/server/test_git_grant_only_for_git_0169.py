"""v0.1.69: the git settings permission of a conversation covers its git
commands and the ones called with `git_config: true`. Every other command runs as it would without the permission."""
from __future__ import annotations

import sys

import pytest

from server.db import session as db_session
from server.orchestrator import command_gate
from server.services import background_tasks, command_sandbox, permission_store, permissions, terminal_exec, tool_outputs
from tests.server.test_background_tasks_1266 import CONV, _run, wired  # noqa: F401 — a fixture
from tests.server.test_hr1b_git_config import _Asker, _dispatch, _rows, gate  # noqa: F401 — a fixture
from tests.server.test_s2a3_wire import STAND_IN, unread  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, carrying, quick, results, turn  # noqa: F401 — a fixture

needs_seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                                    reason="seatbelt is macOS-only")
AGAIN = "without a card"        # what the note says where the permission is there

GIT = ["git init", "GIT status", "env git status", "command git status", "sh -c 'git init'", "cd a && git init",
       "echo $(git log)", "for x in a b; do git add $x; done", "git init && npm run dev", "FOO=1 git status"]
NOT_GIT = ["ls .github", "gitleaks detect", "echo git", "brew install git", "npm run dev", "man git", "git-lfs pull",
           # Arslan's reading gives no list of what these run
           "/usr/bin/git status", "GIT_DIR=x git status", "xcrun git status", "ls | xargs git add"]


async def _permitted(conversation: str = CONV) -> None:
    """The row the code before this cut writes at the card's yes."""
    async with db_session.AsyncSessionLocal() as db:
        await permission_store.add_grant(db, conversation, "", "git_config", "*")
        await db.commit()


async def _no_card(*_args, **_kw):
    raise AssertionError("no card is due")


# ── which commands have it ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command,is_git", [*((c, True) for c in GIT), *((c, False) for c in NOT_GIT)])
async def test_under_the_permission_a_git_command_has_it_and_no_other(execution_db, gate, command, is_git):  # noqa: F811
    await _permitted("c1")
    with permissions.asking_with(_no_card):
        assert bool(await command_gate._git_config({}, "c1", command)) is is_git
        assert await command_gate._git_config({"git_config": True}, "c1", command) is True      # the way for the others
    assert await command_gate._git_config({}, "c2", command) is False                           # no permission there


async def test_the_ledger_has_a_row_only_for_a_command_that_has_it(execution_db, gate, monkeypatch):  # noqa: F811
    await _permitted("c1")
    asker = _Asker()
    with permissions.asking_with(asker):
        seen = [(await _dispatch(monkeypatch, {"command": command, **args}, "c1"))[0] for command, args in [
            ("npm run dev", {}), ("git status", {}), ("npm run dev", {"git_config": True})]]
    assert [bool(one[0]) for one in seen] == [False, True, True] and asker.frames == []
    assert [(r.decided_by, r.decision) for r in await _rows() if r.kind == "git_config"] == [("grant", "allow")] * 2


async def test_the_card_says_what_its_yes_opens():
    said = command_gate._git_config_request().detail
    assert "git commands in the sandbox, and commands Arslan runs because they call git, may change the git" in said


# ── what runs beside what ───────────────────────────────────────────────────────────────────────────────────────────

async def test_two_commands_without_git_run_side_by_side(quick):  # noqa: F811
    await _permitted()
    with permissions.asking_with(_no_card):
        out = await turn(Model([("run_command", {"command": "sleep 30", "run_in_background": True}),
                                ("run_command", {"command": "touch beside.txt"})]))
    first, second = results(out)
    assert background_tasks.get(first["background_task"]).alone is None and "runs alone" not in first["note"]
    assert second["ok"] is True and (quick["ws"] / "beside.txt").exists()


@pytest.mark.parametrize("args,starts", [({"command": "touch beside.txt"}, True), ({"command": "git status"}, False),
                                         ({"command": "touch beside.txt", "git_config": True}, False)],
                         ids=["no git", "git", "asked for"])
async def test_beside_a_command_arslan_cannot_read(quick, monkeypatch, args, starts):  # noqa: F811
    await _permitted()
    from tests.server.test_beside_unread import _unread
    task = await _unread()
    monkeypatch.setattr(command_sandbox, "available", lambda: True)     # the gate's question alone
    d = command_gate._Draft(command=args["command"], verdict=None, confined=True)
    with permissions.asking_with(_no_card):
        refused = await command_gate._has_to_run_alone(d, args, CONV)
    assert (refused is None) is starts
    if refused:
        assert task.id in refused["error"] and background_tasks.ALONE["git_config"] in refused["error"]


async def test_the_hand_back_of_a_command_under_it_says_the_way_out(quick):  # noqa: F811
    with carrying("git_config"):
        out = await _run({"command": "sleep 30"})
    assert background_tasks.get(out["background_task"]).alone == "git_config"
    assert "It runs alone" in out["note"] and "as a command of its own, without git in it" in out["note"]


# ── what a refusal says ─────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command,state,said", [
    ("git init x", False, command_sandbox.GIT_CONFIG_HINT), ("sh new.sh", None, AGAIN),
    ("/usr/bin/git init x", None, AGAIN)], ids=["no permission", "a script", "git by its path"])
@pytest.mark.parametrize("stderr,exit_code", [
    ("error: could not write config file .git/config: Operation not permitted\n", 0),
    ("error: could not lock config file x/.git/config: Operation not permitted\n", 128),
    ("x/.git/hooks/: Operation not permitted\n", 1)])       # what a refused `git init` names
def test_the_refusal_offers_the_flag_and_says_whether_a_card_is_asked(
        tmp_path, command, state, said, stderr, exit_code):
    mark = terminal_exec.GIT_CONFIG.set(state)
    try:
        result = {"ok": exit_code == 0, "exit_code": exit_code, "stdout": "", "stderr": stderr, "cwd": str(tmp_path),
                  "sandbox": "workspace"}
        terminal_exec.explain(result, cwd=tmp_path, closed=[], mode="workspace", timed_out=False, command=command)
    finally:
        terminal_exec.GIT_CONFIG.reset(mark)
    assert result["note"].count(said) == 1 and result["note"].count("git_config: true") == 1
    assert said.strip() in background_tasks.git_told(result)            # and its end note, for one in the background


def test_a_command_that_does_not_name_git_leaves_no_card_for_the_next_commit(tmp_path):
    """No file of the work tree was refused, and the line may only be quoted: its note says "if git needed it"."""
    out = {"ok": True, "exit_code": 0, "stdout": "error: x/.git/config: Operation not permitted", "stderr": "",
           "cwd": str(tmp_path), "sandbox": "workspace"}
    marks = [terminal_exec.GIT_CONFIG.set(None), tool_outputs.conversation.set("c-no-git")]
    try:
        terminal_exec.explain(out, cwd=tmp_path, closed=[], mode="workspace", timed_out=False, command="cat README.md")
        assert AGAIN in out["note"] and "it didn't update them" not in out["note"]
        assert "c-no-git" not in command_sandbox.GIT_REFUSED_IN
        by_path = {**out, "note": ""}
        terminal_exec.explain(by_path, cwd=tmp_path, closed=[], mode="workspace", timed_out=False,
                              command="/usr/bin/git push -u origin x")
        assert "c-no-git" in command_sandbox.GIT_REFUSED_IN                      # git's own refusal, as before
    finally:
        command_sandbox.GIT_REFUSED_IN.discard("c-no-git")
        tool_outputs.conversation.reset(marks[1])
        terminal_exec.GIT_CONFIG.reset(marks[0])


@pytest.mark.parametrize("exit_code", [0, 1])
def test_in_plan_mode_the_permission_changes_nothing_said(tmp_path, exit_code):
    said = []
    for state in (False, None):
        mark = terminal_exec.GIT_CONFIG.set(state)
        try:
            result = {"ok": not exit_code, "exit_code": exit_code, "stdout": "", "cwd": str(tmp_path),
                      "stderr": "sh: .git/config: Operation not permitted", "sandbox": "workspace"}
            terminal_exec.explain(result, cwd=tmp_path, closed=[], mode="workspace", timed_out=False,
                                  command="sh new.sh", read_only=True)
        finally:
            terminal_exec.GIT_CONFIG.reset(mark)
        said.append(result.get("note"))
    assert said[0] == said[1] and "git_config" not in str(said)


@pytest.mark.parametrize("path", [".vscode/tasks.json", ".git/hooks/pre-commit"])
def test_another_held_file_of_a_command_without_git_is_no_refusal_of_gits(tmp_path, path):
    """The permission would not open it, and nothing says git was there."""
    result = {"ok": False, "stdout": "", "stderr": f"sh: {path}: Operation not permitted", "sandbox": "workspace"}
    assert command_sandbox.git_refused_paths(result, command="sh new.sh", cwd=tmp_path, granted=True) == []
    config = {**result, "stderr": "sh: .git/config: Operation not permitted"}
    assert command_sandbox.git_refused_paths(config, command="sh new.sh", cwd=tmp_path) == []
    assert command_sandbox.git_refused_paths(config, command="sh new.sh", cwd=tmp_path, granted=True) == [".git/config"]


def test_the_end_note_of_a_background_command_keeps_it():
    note = command_sandbox.git_note(git_config=True, granted=True)
    for hint in (command_sandbox.GIT_CONFIG_AGAIN_HINT, command_sandbox.GIT_CONFIG_HINT):       # a step that failed
        assert background_tasks.git_told({"note": f"zz-a-file{hint} zz-another"}) == hint.strip()
    assert AGAIN in note and note not in (command_sandbox.git_note(), command_sandbox.git_note(git_config=True)) and background_tasks.git_told({"note": f"{note} more"}) == note


# ── the real sandbox ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@needs_seatbelt
async def test_a_script_that_calls_git_is_refused_once_and_needs_no_card(quick, unread):  # noqa: F811
    await _permitted()
    (quick["ws"] / "new.sh").write_text("git init -q made\n")
    plain, flagged = {"command": "sh new.sh"}, {"command": "sh new.sh", "git_config": True}
    with permissions.asking_with(_no_card):
        refused, made = results(await turn(Model([("run_command", plain)], [("run_command", flagged)])))
    assert not (refused["ok"]) and AGAIN in refused["note"], refused
    assert made["ok"] is True and (quick["ws"] / "made/.git/config").exists(), made


@pytest.mark.macos
@needs_seatbelt
async def test_the_settings_are_held_from_a_command_without_git(quick):  # noqa: F811
    await _permitted()
    (quick["ws"] / "write.sh").write_text("echo '[zz]' >> made/.git/config\n")
    with permissions.asking_with(_no_card):
        made, written, by_git = results(await turn(Model(
            [("run_command", {"command": "git init -q made"})], [("run_command", {"command": "sh write.sh"})],
            [("run_command", {"command": "git -C made config zz.name 1"})])))
    assert made["ok"] and not written["ok"] and by_git["ok"], (made, written, by_git)
    assert (quick["ws"] / "made/.git/config").read_text().count("[zz]") == 1            # git's own
