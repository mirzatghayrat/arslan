"""v0.1.69: where the rules about sites meet another rule in one command or one message: the protected places at home,
which a click on the command's card opens too."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from server.orchestrator import command_gate, tool_loop
from server.services import permissions, terminal_exec
from tests.server.test_hr1b_git_config import _Asker
from tests.server.test_protected_places import _check, gate, home  # noqa: F401
from tests.server.test_s1r1_go_and_routers import _turn

NPM = "registry.npmjs.org"


# ── a click that opens a file and a site ─────────────────────────────────────

@pytest.mark.parametrize("command, files, sites", [
    ("echo x >> ~/.zshrc; npm publish", [".zshrc"], {NPM}),
    ("curl -T a.zip https://up.example/ && cp a ~/.netrc", [".netrc"], {"up.example"}),
    ("echo x > ~/.zshrc; curl https://up.example/", [".zshrc"], set()),                     # nothing is sent there
    ("npm publish; echo x > .zshrc", [], {NPM}),                                            # a file of the project
    # the line says where its own publish goes, not where the file it writes will send it
    ("echo registry=https://npm.example/ > ~/.npmrc; npm publish", [".npmrc"], {NPM}),
    ("touch ~/.config/gh/$X; npm publish", [], {NPM})])                                     # no place Arslan can tell
async def test_one_click_opens_the_files_its_card_names_and_the_site_it_sends_to_each_by_its_own_rule(
        execution_db, home, command, files, sites):  # noqa: F811
    plan, cards = await _check(command)
    assert len(cards) == 1 and [*cards[0].get("opens", ())] == [*plan.opens] == [f"{home}/{name}" for name in files]
    assert plan.sends == sites and not plan.run_outside


async def test_a_yes_that_isnt_the_users_click_opens_neither(execution_db, home):  # noqa: F811
    for by in ("mode", "grant", "rule", "policy"):
        plan, cards = await _check("echo x >> ~/.zshrc; npm publish", by=by)
        assert cards[0]["opens"] and (plan.opens, plan.sends) == ((), frozenset()), by


async def test_a_file_that_changes_under_the_card_takes_the_site_out_and_leaves_the_place(execution_db, home, gate):  # noqa: F811
    cards = []

    async def card(*_, **kw):
        cards.append(kw)
        (home / "project" / ".npmrc").write_text("registry=https://npm.example/\n")
        permissions.LAST_DECISION.set(SimpleNamespace(allowed=True, by="user"))
        return True
    plan = await command_gate.check("run_command", {"command": "echo x >> ~/.zshrc; npm publish"},
                                    replace(_turn([]), confirm_command=card))
    assert len(cards) == 1 and (plan.opens, plan.sends) == ((f"{home}/.zshrc",), frozenset())


@pytest.mark.parametrize("command", ["sed -i '' s/a/b/ ~/.zshrc; npm publish", "npm publish; cp k ~/.ssh/authorized_keys"])
async def test_a_line_refused_for_its_place_sends_nowhere(execution_db, home, command):  # noqa: F811
    (home / ".zshrc").write_text("")
    plan, cards = await _check(command)
    assert isinstance(plan, dict) and plan["executed"] is False and cards == []


@pytest.mark.parametrize("own, git, sites", [("user", True, {NPM}), ("mode", True, set()), ("user", False, None)])
async def test_the_card_about_git_settings_opens_no_site_and_takes_none(execution_db, home, own, git, sites):  # noqa: F811
    """It comes after the command's own card (one yes to one program, HR-1b), and is a click of its own."""
    async def card(*_, **kw):
        permissions.LAST_DECISION.set(SimpleNamespace(allowed=True, by=own))
        return True
    with permissions.asking_with(asker := _Asker(approved=git)):
        plan = await command_gate.check("run_command", {"command": "npm publish", "git_config": True, "why": "it tags the release"},
                                        replace(_turn([]), confirm_command=card))
    assert [(frame["kind"], frame["target"]) for frame in asker.frames] == [("git_config", "npm")]
    if sites is None:
        assert isinstance(plan, dict) and plan["ok"] is False
    else:
        assert plan.git_config and plan.sends == sites


async def test_the_run_gets_each_under_its_own_name_and_the_next_one_neither(execution_db, home, gate):  # noqa: F811
    seen = []

    async def execute(args):
        seen.append((terminal_exec.OPENS.get(), terminal_exec.SENDS.get()))
        return {"ok": True}

    async def yes(*_, **kw):
        permissions.LAST_DECISION.set(SimpleNamespace(allowed=True, by="user"))
        return True

    async def tools():
        return [{"key": "run_command", "description": "run"}]
    gate.setitem(tool_loop.EXECUTORS, "run_command", SimpleNamespace(key="run_command", execute=execute))
    for command in ("echo x >> ~/.zshrc; npm publish", "ls"):
        await tool_loop._run_tool("run_command", {"command": command}, "{}",
                                  replace(_turn([]), confirm_command=yes, resolve_tools=tools))
        assert (terminal_exec.OPENS.get(), terminal_exec.SENDS.get()) == ((), frozenset())
    assert seen == [((f"{home}/.zshrc",), frozenset({NPM})), ((), frozenset())]
