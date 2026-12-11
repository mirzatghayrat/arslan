"""HR-1b (v0.1.64): git may update a repository's config under this conversation's git_config grant. #1266 row 12:
nothing is put back after the command any more (the allowlist, the revert and the checks around each command are
gone, as no mainstream agent has them); the kernel deny is the boundary. A config the lift reaches with a second name
keeps a granted run held (`git_config_lift`, tests/server/test_git_config_lift_1267.py).

- terminal_exec: the lift reaches the commands profile in the sandbox only; the environment has no template folder.
- The profile: `git_config_ok` leaves the four config names out of the commands profile's denies and nothing else
  (not below a nested `.git` nor in a held dependency folder); the outside floor and the MCP preset never get it.
  git's sample hooks are exempt in both forms; a link or a hard link at a hook name is an alias.
- The gate: one card per conversation, offered for this conversation only; a second command needs none; another
  conversation doesn't get it; the island never answers it; with nobody to ask it is refused and listed in the Inbox;
  `never_auto` holds for the kind.
- git's notes: a refusal on the repository config only offers the grant; `.git` is a whole path component.

The real-seatbelt cases are in tests/server/sbx/test_hr1b_git_config_kernel.py. Stand-in names only.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from server.db import session as db_session
from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import (approvals, capability_sandbox, command_confirm, command_sandbox, hard_rules,
                             permission_store, permissions, run_later, terminal_exec)
from tests.server.test_hr1_run_later import DEPENDENCY_TEXT, KERNEL_TEXT, _by_regex, _explained, _git_noted

STAND_IN = "zz-stand-in-word"

# ── terminal_exec ────────────────────────────────────────────────────────────

async def test_terminal_exec_lifts_under_the_grant_in_the_sandbox_only(tmp_path, monkeypatch):
    """The product path: under the grant a sandboxed command runs with the lifted profile; outside the sandbox, or
    without the grant, it doesn't. Nothing about git settings is added to the result (#1266 row 12)."""
    ws = tmp_path / "ws"
    ws.mkdir()
    seen: list = []

    async def run(**kw):
        seen.append(kw.get("git_config_ok", False))
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "_run", run)
    result = await terminal_exec.run("true", cwd=ws, sandbox=True, git_config=True)
    assert seen == [True] and not any(key.startswith("git_config") for key in result)
    await terminal_exec.run("true", cwd=ws, sandbox=False, git_config=True)
    await terminal_exec.run("true", cwd=ws, sandbox=True, git_config=False)
    assert seen == [True, False, False]


def test_the_environment_under_the_grant_has_no_template_folder():
    assert terminal_exec.GIT_CONFIG_ENV == {"GIT_TEMPLATE_DIR": ""}


@pytest.mark.parametrize("hooks", [".git/hooks", f".git/modules/{STAND_IN}/hooks"])
def test_a_hard_linked_file_at_a_hook_name_is_an_alias(tmp_path, hooks):
    """Blocker 5: a hook enabled by hard-linking its sample makes both names aliases, as a link there is; the sample
    exemption is off. A sample with one name isn't one."""
    ws = tmp_path / "ws"
    folder = ws / hooks
    folder.mkdir(parents=True)
    (folder / "pre-commit.sample").write_text("#!/bin/sh\n")
    assert run_later.held_folders([ws]).aliases == ()
    os.link(folder / "pre-commit.sample", folder / "pre-commit")
    aliases = run_later.held_folders([ws]).aliases
    assert sorted(p.name for p in aliases) == ["pre-commit", "pre-commit.sample"]
    assert command_sandbox.run_later_folders([ws]).aliased


# ── the profile ──────────────────────────────────────────────────────────────

CONFIG_REGEXES = [run_later.pattern_regex(p) for p in run_later.GIT_CONFIG]


def _head(regex: str) -> str:
    """A config name's regex as the profile writes it first: a submodule's (any depth, #1267 review 5) with its refs,
    logs and objects left out."""
    data = f' (require-not (regex #"{run_later.deep_data_regex()}"))' if "[^/]+(" in regex else ""
    return f'(regex #"{regex}"){data}'


def _lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if "[Gg][Ii][Tt]" in line or "[Hh][Uu][Ss][Kk][Yy]" in line]


def _kernel_text(folder: Path, **kw) -> str:
    return "".join("(deny file-write* " + " ".join(f) + ")\n" for f in run_later.kernel_filters([folder], **kw))


def _unwalked(folder: Path, *, dependency: bool) -> str:
    """Review delta 2 (blocker 4): below a nested `.git`, or in a held dependency folder, the grant leaves a config held."""
    from server.services.sandbox_profile import real, regex, subpath
    terms = [f"(require-all (require-not {subpath(real(folder))}))", regex(run_later._NESTED_GIT)]
    return f"(require-any {' '.join(terms + ([regex(run_later.dependency_regex())] if dependency else []))})"


def test_the_grant_lifts_the_four_config_names_only_where_the_walk_looks_and_nothing_else(tmp_path):
    """Inside the work folder, not under a `.git` folder's own folders, and, on a profile that holds dependency
    folders (an alias was found), not under one either."""
    held, lifted = _kernel_text(tmp_path), _kernel_text(tmp_path, git_config_ok=True)
    assert held == KERNEL_TEXT
    expected = held
    for regex in CONFIG_REGEXES:
        assert f'(require-all {_head(regex)} {DEPENDENCY_TEXT})' in held
        expected = expected.replace(f'(require-all {_head(regex)} {DEPENDENCY_TEXT})',
                                    f'(require-all {_head(regex)} {_unwalked(tmp_path, dependency=False)} '
                                    f'{DEPENDENCY_TEXT})')
    assert lifted == expected and expected != held
    aliased, aliased_lifted = _kernel_text(tmp_path, aliased=True), _kernel_text(tmp_path, aliased=True,
                                                                                 git_config_ok=True)
    expected = aliased
    for regex in CONFIG_REGEXES:
        assert aliased.count(f'(regex #"{regex}")') == 1
        bare = f'(require-all {_head(regex)})' if "[^/]+(" in regex else _head(regex)
        expected = expected.replace(bare, f'(require-all {_head(regex)} {_unwalked(tmp_path, dependency=True)})')
    assert aliased_lifted == expected and expected != aliased
    # The hooks, .gitmodules and every other family stay.
    for pattern in (".git/hooks/**", ".git/modules/**/hooks/**", ".gitmodules", ".envrc", ".husky/**",
                    ".vscode/settings.json", ".npmrc", ".claude/settings*.json"):
        assert run_later.pattern_regex(pattern) in lifted


@pytest.mark.parametrize(("path", "lifted"), [
    (".git/config", True), (f"{STAND_IN}/.git/modules/{STAND_IN}/config", True),
    (f".git/{STAND_IN}/.git/config", False), (f".git/modules/{STAND_IN}/.git/config", False),
    (f"node_modules/{STAND_IN}/.git/config", False)])
def test_the_lift_skips_a_nested_git_folder_and_a_dependency_folder(tmp_path, path, lifted):
    """The nested-`.git` and dependency terms hold a config there under the grant too."""
    import re
    ws = tmp_path / "ws"
    target = ws / path
    target.parent.mkdir(parents=True)
    target.write_text("")
    real_path = os.path.realpath(target)
    held_by_a_term = bool(re.fullmatch(run_later._NESTED_GIT, real_path)
                          or re.fullmatch(run_later.dependency_regex(), real_path))
    assert held_by_a_term == (not lifted)


def test_only_the_commands_profile_takes_it(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "home" / "ws").mkdir(parents=True)
    ws = tmp_path / "home" / "ws"
    granted, held = command_sandbox.commands_profile(ws, git_config_ok=True), command_sandbox.commands_profile(ws)
    assert all(f'(require-all {_head(r)} (require-any ' in granted for r in CONFIG_REGEXES)
    assert all(f'(require-all {_head(r)} (require-any ' not in held for r in CONFIG_REGEXES)
    # Review delta 2 (blockers 2 and 3): even lifted, no hard link, file flag or ACL on a config.
    links = "(deny file-link file-write-flags file-write-acl " + " ".join(run_later.git_config_filters()) + ")"
    assert links in granted and "file-link" not in held
    # The outside floor and the MCP preset have no such parameter: they always hold them.
    floor = command_sandbox.minimal_profile(run_later_in=ws)
    mcp = capability_sandbox.profile(root=tmp_path / "home" / "mcp", folders=[str(ws)], network=False, read=[])
    assert all(f'(regex #"{r}")' in floor and f'(regex #"{r}")' in mcp for r in CONFIG_REGEXES)
    assert "(require-any (require-all (require-not" not in floor + mcp
    import inspect
    assert "git_config_ok" not in inspect.signature(command_sandbox.minimal_profile).parameters
    assert "git_config_ok" not in inspect.signature(capability_sandbox.profile).parameters


SAMPLE_EXEMPT = [f"/w/.git/hooks/{STAND_IN}.sample", "/w/.git/hooks/pre-commit.sample", "/w/a/.git/hooks/.sample",
                 f"/w/.git/modules/{STAND_IN}/hooks/pre-push.sample", "/w/.GIT/HOOKS/pre-commit.SAMPLE"]
SAMPLE_HELD = ["/w/.git/hooks/pre-commit", f"/w/.git/hooks/{STAND_IN}", "/w/.git/hooks",
               f"/w/.git/hooks/{STAND_IN}.sample.d/pre-commit", f"/w/.git/hooks/{STAND_IN}.sample-{STAND_IN}",
               f"/w/.git/hooks/{STAND_IN}.samples", f"/w/.git/hooks/sub/{STAND_IN}.sample",
               f"/w/.git/modules/{STAND_IN}/hooks/{STAND_IN}"]


@pytest.mark.parametrize("path", SAMPLE_EXEMPT)
def test_a_sample_hook_is_exempt_in_both_forms(path):
    assert not run_later.matches(path) and not _by_regex(path)


@pytest.mark.parametrize("path", SAMPLE_HELD)
def test_an_exact_hook_name_or_a_name_only_containing_sample_stays_held_in_both_forms(path):
    assert run_later.family(path) == "git" and _by_regex(path)


@pytest.mark.parametrize("link, to", [(".git/hooks/pre-commit", "pre-commit.sample"),
                                      (".git/hooks/pre-commit", f"../../{STAND_IN}"),
                                      (f".git/modules/{STAND_IN}/hooks/pre-push", "pre-push.sample"),
                                      (".git/hooks", f"../{STAND_IN}-hooks")])
def test_a_link_at_a_hook_name_is_an_alias_and_the_profile_drops_the_sample_exemption(tmp_path, link, to):
    """⓪Plan's ruling: a link at a hook name (any name in a hooks folder), or a hooks folder that is a link, is an
    alias wherever it points (inside its own folder too), a submodule's one level under `.git/modules` included:
    `aliased` holds, and the profile writes the hooks names with neither exemption. A link at an ordinary name
    outside the hooks folder, to a sample, is not one."""
    sample = "[Ss][Aa][Mm][Pp][Ll][Ee]"

    def denies(text: str) -> str:
        return "".join(line for line in text.splitlines() if line.startswith("(deny file-write* "))
    ws = tmp_path / "ws"
    (ws / ".git" / "modules" / STAND_IN / "hooks").mkdir(parents=True)
    (ws / ".git" / "hooks").mkdir()
    at = ws / link
    if at.is_dir():
        at.rmdir()
    at.symlink_to(to)
    hold = command_sandbox.run_later_folders([ws])
    assert [p.name for p in hold.aliases] == [at.name] and hold.aliased
    assert sample not in denies(command_sandbox.commands_profile(ws))
    plain = tmp_path / "plain"
    (plain / ".git" / "hooks").mkdir(parents=True)
    (plain / f"{STAND_IN}-note").symlink_to(".git/hooks/pre-commit.sample")
    assert run_later.held_folders([plain]).aliases == ()
    assert sample in denies(command_sandbox.commands_profile(plain))


def test_the_file_tools_keep_the_config_names_whatever_the_grant():
    assert all(run_later.matches(f"/w/{p.replace('*', STAND_IN)}") for p in run_later.GIT_CONFIG)
    assert all(run_later.is_git_config(f"/w/{p.replace('*', STAND_IN)}") for p in run_later.GIT_CONFIG)
    assert not run_later.is_git_config("/w/.git/hooks/pre-commit") and not run_later.is_git_config("/w/.gitmodules")


# ── the gate ─────────────────────────────────────────────────────────────────

@pytest.fixture
def gate(monkeypatch):
    command_sandbox._reset_for_tests()
    permissions._reset_for_tests()
    approvals._reset_for_tests()

    async def answer(value):
        return value
    monkeypatch.setattr(command_gate, "_asks_for_everything", lambda: answer(False))
    monkeypatch.setattr(command_gate, "_sandbox_enabled", lambda: answer(True))
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", lambda: answer(False))
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    yield
    command_sandbox._reset_for_tests()
    permissions._reset_for_tests()
    approvals._reset_for_tests()


class _Asker:
    def __init__(self, approved=True, scope="conversation", by="mac"):
        self.frames: list[dict] = []
        self.reply = {"approved": approved, "scope": scope, "note": "", "by": by}

    async def __call__(self, frame):
        self.frames.append(frame)
        return {**self.reply, "call_id": frame["call_id"]}


class _Exec:
    key = "run_command"

    def __init__(self):
        self.seen: list[bool] = []

    async def execute(self, args):
        self.seen.append(terminal_exec.GIT_CONFIG.get())
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}


async def _dispatch(monkeypatch, args, cid, *, cards=True):
    ex = _Exec()
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", ex)

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    result = await tool_loop._run_tool(
        "run_command", args, "{}", ToolTurn(resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[],
        convo=[], confirm_command=command_confirm.Confirmations(cid).command if cards else None, conversation_id=cid))
    return ex.seen, result


async def _rows():
    async with db_session.AsyncSessionLocal() as db:
        return list(reversed(await permission_store.recent(db)))


ASK = {"command": "git status", "git_config": True, "why": f"{STAND_IN} needs an upstream"}


async def test_the_card_asks_once_per_conversation_and_never_leaks_to_another(execution_db, gate, monkeypatch):
    asker = _Asker()
    with permissions.asking_with(asker):
        seen, _ = await _dispatch(monkeypatch, ASK, "c1")
        assert seen == [True] and len(asker.frames) == 1
        frame = asker.frames[0]
        assert (frame["perm_kind"], frame["options"], frame["type"]) == ("git_config", ["conversation"],
                                                                        "propose_action")
        assert frame["title"] == "Let git update this repository's settings?" and frame["why"] == ASK["why"]
        # A second command in the same conversation: no card, with the flag or without it.
        assert (await _dispatch(monkeypatch, ASK, "c1"))[0] == [True]
        assert (await _dispatch(monkeypatch, {"command": "git status"}, "c1"))[0] == [True]
        assert len(asker.frames) == 1
        # Another conversation: nothing without the flag, and its own card with it.
        assert (await _dispatch(monkeypatch, {"command": "git status"}, "c2"))[0] == [False]
        assert len(asker.frames) == 1
        assert (await _dispatch(monkeypatch, ASK, "c2"))[0] == [True] and len(asker.frames) == 2
    rows = [(r.kind, r.decided_by, r.decision, r.scope, r.conversation_id) for r in await _rows()
            if r.kind == "git_config"]
    assert rows == [("git_config", "user", "allow", "conversation", "c1"), ("git_config", "grant", "allow",
                    "conversation", "c1"), ("git_config", "grant", "allow", "conversation", "c1"),
                    ("git_config", "user", "allow", "conversation", "c2")]


async def test_a_no_runs_nothing_and_stores_nothing_and_a_why_is_needed(execution_db, gate, monkeypatch):
    asker = _Asker(approved=False, scope=None)
    with permissions.asking_with(asker):
        seen, result = await _dispatch(monkeypatch, ASK, "c1")
        assert seen == [] and result["ok"] is False
        seen, _ = await _dispatch(monkeypatch, {"command": "git status"}, "c1")
        assert seen == [False]
        seen, result = await _dispatch(monkeypatch, {"command": "git status", "git_config": True}, "c1")
        assert seen == [] and "needs a why" in result["error"] and len(asker.frames) == 1


async def test_outside_the_sandbox_it_is_never_asked_nor_applied(execution_db, gate, monkeypatch):
    async def answer(value):
        return value
    monkeypatch.setattr(command_gate, "_sandbox_enabled", lambda: answer(False))
    asker = _Asker()
    with permissions.asking_with(asker):
        seen, _ = await _dispatch(monkeypatch, ASK, "c1")
    assert all(f.get("perm_kind") != "git_config" for f in asker.frames)
    assert seen in ([], [False])


async def test_with_nobody_to_ask_it_is_refused_and_listed_in_the_inbox(execution_db, gate):
    refused = await command_gate._git_config(ASK, "c1")
    assert isinstance(refused, dict) and refused["ok"] is False and "nobody to ask" in refused["error"]
    rows = [(r.kind, r.decided_by, r.decision) for r in await _rows()]
    assert rows == [("git_config", "policy", "deny")]
    async with db_session.AsyncSessionLocal() as db:
        listed = await permission_store.refused_groups(db, datetime.utcnow() - timedelta(hours=1))
    assert [(row.kind, count) for row, count, _ in listed] == [("git_config", 1)]


def test_the_island_never_answers_it_and_it_is_never_auto():
    frame = {"type": "propose_action", "call_id": "x", "perm_kind": "git_config", "kind": "git_config"}
    assert not approvals.island_may_answer(frame)
    request = permissions.Request(kind="git_config", target="/w", title="t")
    assert hard_rules.never_auto(request) and "git_config" in hard_rules.NEVER_AUTO_KINDS
    assert permissions.options_for(request) == ["conversation"]
    assert "git_config" not in hard_rules.MAY_AUTO_KINDS


async def test_the_island_cannot_approve_its_pending_card(execution_db, gate):
    import asyncio
    with permissions.asking_with(approvals.BroadcastAsker("c1")):
        task = asyncio.ensure_future(command_gate._git_config(ASK, "c1"))
        for _ in range(50):
            await asyncio.sleep(0.01)
            pending = [p for p in approvals.all_pending() if p["frame"].get("perm_kind") == "git_config"]
            if pending:
                break
        assert pending and pending[0]["island_ok"] is False
        with pytest.raises(approvals.OpenInArslan):
            approvals.answer_by_id(pending[0]["call_id"], True, source="island")
        approvals.answer_by_id(pending[0]["call_id"], False, source="island")
        assert isinstance(await task, dict)


# ── git's notes ──────────────────────────────────────────────────────────────

CONFIG_REFUSED = "error: could not write config file .git/config: Operation not permitted\n"
HOOK_REFUSED = f"error: unable to create file .git/hooks/{STAND_IN}: Operation not permitted\n"
GITMODULES_REFUSED = "error: could not lock config file .gitmodules: Operation not permitted\n"


def test_a_config_only_refusal_offers_the_grant_and_nothing_else_does(tmp_path, monkeypatch):
    offered = command_sandbox.git_note(git_config=True)
    for exit_code in (0, 128):
        result, _, _ = _explained(tmp_path, monkeypatch, exit_code=exit_code, stderr=CONFIG_REFUSED,
                                  command="git push -u origin x")
        assert "git_config: true" in result["note"]
    assert _explained(tmp_path, monkeypatch, exit_code=0, stderr=CONFIG_REFUSED)[0]["note"] == offered
    for line in (HOOK_REFUSED, CONFIG_REFUSED + HOOK_REFUSED, GITMODULES_REFUSED):
        assert "git_config" not in _explained(tmp_path, monkeypatch, exit_code=0, stderr=line)[0]["note"]
    # Under the outside floor: the floor never lifts them, so nothing is offered.
    floor, _, _ = _explained(tmp_path, monkeypatch, exit_code=0, stderr=CONFIG_REFUSED, sandbox="outside", hold=True)
    assert floor["note"] == command_sandbox.git_note()


def test_under_the_grant_a_config_refusal_does_not_offer_it_again(tmp_path):
    result = {"ok": True, "exit_code": 0, "stdout": "", "stderr": CONFIG_REFUSED, "cwd": str(tmp_path),
              "sandbox": "workspace"}
    terminal_exec.explain(result, cwd=tmp_path, closed=[], mode="workspace", timed_out=False, command="git status",
                          git_config=True)
    assert result["note"] == command_sandbox.git_note()


def test_a_gitmodules_refusal_at_a_non_zero_exit_gets_the_git_note_not_the_stop_note(tmp_path, monkeypatch):
    """`.gitmodules` is a work-tree file, not inside `.git`: `git_setup_failed` takes `.git` as a whole path component,
    never as a substring, so a failed `submodule add` reads as a partly updated tree."""
    explained = _explained(tmp_path, monkeypatch, exit_code=128, stderr=GITMODULES_REFUSED,
                           command=f"git submodule add ../{STAND_IN}.git")
    assert _git_noted(explained) and explained[0]["sandbox_denied"] is True
    assert command_sandbox.git_setup_failed({"ok": False}, [".git/config", "x/.GIT/hooks/y"])
    assert not command_sandbox.git_setup_failed({"ok": False}, [".gitmodules"])
    assert not command_sandbox.git_setup_failed({"ok": False}, [f"{STAND_IN}.git/config"])
