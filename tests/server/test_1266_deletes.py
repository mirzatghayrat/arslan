"""#1266 batch 1, rows 1 and 2 (the user's decision of 2026-12-12: Arslan's defaults follow Claude Code).

Row 1: a delete written as an absolute path into the working folder takes exactly the rules a relative one takes, so
it shows no card where the relative one shows none (undo covers both).
Row 2: a delete outside the working folder is no longer refused: it asks a once-only card that says the delete is
permanent, and on the user's click runs outside the sandbox. Arslan's own data and Claude Code's critical paths (the
root folder, a folder directly in it, a volume, home, the working folder and the folders above it) stay refused.
"""
import os
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.orchestrator.turn_state import ToolTurn
from server.services import command_sandbox, delete_to_trash as dt, permissions, terminal_policy as tp


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def tree(home, tmp_path):
    """home/proj is the working folder: sub/old in it, `link` in it pointing at a folder outside, and `outdir` beside."""
    work = home / "proj"
    (work / "sub" / "old").mkdir(parents=True)
    (work / "sub" / "old" / "f").write_text("x")
    outside = tmp_path / "outdir"
    (outside / "victim").mkdir(parents=True)
    (work / "link").symlink_to(outside)
    return work, outside


# ── row 1: the policy reads an absolute path into the working folder as its relative spelling ──────────────────────

@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize("relative", ["sub/old", "sub", "sub/old/f", "sub/*", "link", "./sub/old"])
def test_an_absolute_path_inside_reads_as_its_relative_spelling(tree, relative, outside):
    work, _ = tree
    for verb in ("rm -rf", "rmdir", "unlink", "trash"):
        absolute = f"{verb} {work}/{relative.removeprefix('./')}"
        assert tp.ask_rules(absolute, cwd=work, outside=outside) == tp.ask_rules(f"{verb} {relative}", cwd=work,
                                                                                outside=outside), absolute
    assert "delete-outside" not in tp.ask_rules(f"rm -rf {work}/{relative}", cwd=work, outside=outside)
    assert "delete-outside" not in tp.ask_rules(f"find {work}/sub -delete", cwd=work, outside=outside)


@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize("target", [
    "{work}",                    # the working folder itself
    "{work}/",
    "{work}/link/victim",        # through a link that leads out
    "{work}/link/",              # through it, trailing slash
    "{work}/../outdir",          # `..`
    "{work}/sub/../../x",
    "{work}/*/old",              # a glob before the last name
    "{outside}/victim",          # simply outside
    "{work}-other/x",            # a sibling whose name starts with the working folder's
])
def test_anything_else_absolute_still_deletes_outside(tree, target, outside):
    work, out = tree
    Path(f"{work}-other").mkdir(exist_ok=True)
    assert "delete-outside" in tp.ask_rules("rm -rf " + target.format(work=work, outside=out), cwd=work,
                                            outside=outside)


def test_with_no_working_folder_or_home_as_it_absolute_paths_read_as_before(tree, home):
    work, _ = tree
    assert "delete-outside" in tp.ask_rules(f"rm -rf {work}/sub")                      # no folder: no anchor
    assert "delete-outside" in tp.ask_rules(f"rm -rf {home}/proj/sub", cwd=home)       # home: S1 keeps asking


def test_outside_the_sandbox_the_same_line_property_holds_for_an_absolute_path(tree):
    """#1109 round 3's rule for a relative path outside the sandbox: another command on the line that may re-point
    where the path leads makes it read as outside. The absolute spelling takes the same rule (`mv` then `ln` would
    swap the working folder for a link to ~/Documents)."""
    work, _ = tree
    line = f"mv {work} {work}.bak && ln -s ~/Documents {work} && rm -rf {work}/sub"
    assert "delete-outside" in tp.ask_rules(line, cwd=work, outside=True)
    assert "delete-outside" in tp.ask_rules("mv x y && rm -rf sub", cwd=work, outside=True)       # the relative one
    assert "delete-outside" not in tp.ask_rules(f"ls && rm -rf {work}/sub", cwd=work, outside=True)


def test_the_anchor_does_not_leak_past_the_reading(tree):
    work, _ = tree
    tp.ask_rules("rm -rf sub", cwd=work)
    assert tp._INSIDE.get() is None
    assert tp._outside_target(f"{work}/sub")                                          # no reading: as before


# ── the gate: which card, if any, and where it runs ─────────────────────────────────────────────────────────────────

async def _check(monkeypatch, work, command, *, sandbox_on=True, available=True, click=True, nobody=False):
    async def sandbox():
        return sandbox_on

    async def no():
        return False

    async def no_network(*a, **k):
        return {}

    async def folder():
        return work
    monkeypatch.setattr(command_gate, "_sandbox_enabled", sandbox)
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)
    monkeypatch.setattr(command_gate, "_network_after_outside_content", no_network)
    monkeypatch.setattr(command_gate, "run_folder", folder)
    monkeypatch.setattr(command_sandbox, "available", lambda: available)
    asked: list[dict] = []

    async def cards(command, argv, **kw):
        asked.append(kw)
        if click:
            permissions.LAST_DECISION.set(permissions.Decision(True, "user", "once"))
        return click

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    turn = ToolTurn(resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=None if nobody else cards, conversation_id="c1266")
    plan = await command_gate.check("run_command", {"command": command}, turn)
    return plan, asked


@pytest.mark.parametrize("sandbox_on", [True, False])
async def test_row_1_an_absolute_delete_inside_gets_what_the_relative_one_gets(monkeypatch, tree, sandbox_on):
    work, _ = tree
    rel, rel_asked = await _check(monkeypatch, work, "rm -rf sub/old", sandbox_on=sandbox_on)
    ab, ab_asked = await _check(monkeypatch, work, f"rm -rf {work}/sub/old", sandbox_on=sandbox_on)
    assert isinstance(ab, command_gate.CommandPlan) and isinstance(rel, command_gate.CommandPlan)
    assert ab_asked == rel_asked and (ab.run_outside, ab.deletes_outside) == (rel.run_outside, rel.deletes_outside)
    if sandbox_on:
        assert ab_asked == [] and not ab.run_outside                          # no card in the sandbox


async def test_row_2_in_the_sandbox_a_delete_outside_asks_one_permanent_card_and_runs_outside(monkeypatch, tree):
    work, outside = tree
    plan, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim")
    assert isinstance(plan, command_gate.CommandPlan), plan
    assert plan.run_outside and plan.deletes_outside
    assert asked == [{"sandbox": "outside", "why": "", "once": True, "outside_delete": True, "delete": "permanent"}]
    assert (outside / "victim").exists()                                     # the gate deletes nothing itself


async def test_row_2_a_no_runs_nothing(monkeypatch, tree):
    work, outside = tree
    refused, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", click=False)
    assert isinstance(refused, dict) and refused["executed"] is False and len(asked) == 1


@pytest.mark.parametrize("sandbox_on,available", [(False, True), (True, False)])
async def test_row_2_with_no_sandbox_the_command_card_asks_it_once(monkeypatch, tree, sandbox_on, available):
    work, outside = tree
    plan, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", sandbox_on=sandbox_on,
                               available=available)
    assert isinstance(plan, command_gate.CommandPlan), plan
    assert len(asked) == 1 and asked[0]["outside_delete"] is True and asked[0]["delete"] == "permanent"


async def test_row_2_with_nobody_to_ask_it_is_refused(monkeypatch, tree):
    work, outside = tree
    refused, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", nobody=True)
    assert isinstance(refused, dict) and refused["ok"] is False and asked == []
    assert (outside / "victim").exists()


async def test_row_2_text_the_policy_reads_as_inside_routes_by_where_it_resolves(monkeypatch, tree):
    """`rm -rf link/victim` (link leads out): the routing follows `reach`, so the card names `delete-outside` itself."""
    work, outside = tree
    plan, asked = await _check(monkeypatch, work, "rm -rf link/victim")
    assert isinstance(plan, command_gate.CommandPlan) and plan.run_outside
    assert asked and asked[0]["outside_delete"] is True


@pytest.mark.parametrize("sandbox_on", [True, False])
@pytest.mark.parametrize("target", ["{work}", "{work}/..", "{home}/", "/zz-1266-top", "/zz-1266-top/",
                                    "{work}/link/../.."])
async def test_row_2_critical_paths_are_refused_before_any_card(monkeypatch, tree, home, target, sandbox_on):
    work, _ = tree
    command = "rm -rf " + target.format(work=work, home=home)
    refused, asked = await _check(monkeypatch, work, command, sandbox_on=sandbox_on)
    assert isinstance(refused, dict) and refused["ok"] is False and asked == [], (command, refused)


async def test_row_2_the_critical_refusal_says_why(monkeypatch, tree):
    work, _ = tree
    refused, asked = await _check(monkeypatch, work, f"rm -rf {work}/..")
    assert "never deletes" in refused["error"] and asked == []


def test_critical_paths_by_identity_and_volumes(tree, home, monkeypatch, tmp_path):
    work, outside = tree
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [tmp_path / "zz-arslan-data"])
    found = dt.reach(f"rm -rf {work}/../../home", work)
    assert found.critical and found.critical == found.outside
    found = dt.reach(f"rm -rf {outside}/victim", work)
    assert found.outside and not found.critical
    real_ismount = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda p: str(p) == str(outside) or real_ismount(p))
    assert dt.reach(f"rm -rf {outside}", work).critical                    # a volume's root
    assert dt.reach(f"rm -rf {home}/p*", work).critical                     # a glob into home
    assert dt.reach("rm -rf /zz-1266-top", work).critical                  # a folder directly in the root
    assert not dt.reach(f"rm -rf {outside}/victim/*", work).critical


def test_a_find_that_picks_what_it_deletes_is_not_a_critical_path(tree, home, monkeypatch, tmp_path):
    """`find ~ -name x -delete` deletes what matches, as `rm ~/x` would: outside, a card; `find ~ -delete` deletes all
    of home, which is critical."""
    work, _ = tree
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [tmp_path / "zz-arslan-data"])
    for command in (f"find {home} -name .DS_Store -delete", "find ~ -name '*.tmp' -delete",
                    f"find {work}/.. -type f -name x -delete"):
        found = dt.reach(command, work)
        assert found.outside and not found.critical, command
    for command in (f"find {home} -delete", "find ~ -delete", f"find {work}/.. -delete"):
        found = dt.reach(command, work)
        assert found.critical, command


async def test_a_find_under_home_asks_its_card(monkeypatch, tree, home, tmp_path):
    work, _ = tree
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [tmp_path / "zz-arslan-data"])
    plan, asked = await _check(monkeypatch, work, f"find {home} -name zz -delete")
    assert isinstance(plan, command_gate.CommandPlan), plan
    assert len(asked) == 1 and asked[0]["outside_delete"] is True


def test_the_refusal_names_only_what_is_critical():
    refused = dt.refusal(dt.Reach(("/a", "/b"), (), False, ("/b",)))
    assert "`/b`" in refused["error"] and "`/a`" not in refused["error"] and refused["executed"] is False


@pytest.mark.parametrize("sandbox", [None, "outside"])
async def test_the_card_names_delete_outside_once_only_whatever_the_text_reads(tmp_path, monkeypatch, sandbox):
    """`outside_delete`: the gate resolved a target outside, so the card carries `delete-outside` even where the text's
    own reading found none (here a plain `rm x`), and no grant, rule or mode answers it."""
    from server.services import command_confirm, hard_rules
    from tests.server.test_workspace_tool_gate import _wire
    await _wire(tmp_path, monkeypatch, workspace=str(tmp_path))
    seen = []

    async def decide(request, context):
        seen.append(request)
        return permissions.Decision(allowed=False, by="user")
    monkeypatch.setattr(permissions, "decide", decide)
    kw = {"sandbox": sandbox, "once": True} if sandbox else {}
    await command_confirm.Confirmations("c1").command("rm x", [], delete="permanent", outside_delete=True, **kw)
    await command_confirm.Confirmations("c1").command("rm x", [], delete="permanent", **kw)
    with_rule, without = seen
    assert "delete-outside" in with_rule.frame.get("rules", []) and "delete-outside" not in without.frame.get("rules", [])
    assert with_rule.once_only and hard_rules.never_auto(with_rule)


@pytest.mark.parametrize("sandbox_on,available", [(False, True), (True, False)])
async def test_row_2_outside_the_sandbox_a_delete_only_reach_places_outside_still_asks(monkeypatch, tree, sandbox_on,
                                                                                      available):
    work, outside = tree
    plan, asked = await _check(monkeypatch, work, f"echo $(rm -rf {outside}/victim)", sandbox_on=sandbox_on,
                               available=available)
    assert isinstance(plan, command_gate.CommandPlan), plan
    assert [kw.get("outside_delete") for kw in asked] == [True]


@pytest.mark.parametrize("line", ["HOME={outside}; rm -rf ~/proj/sub", "HOME={outside} && rm -rf ~/proj/sub",
                                  "cd ~ && HOME={outside}; rm -rf {home}/proj/sub"])
def test_a_line_that_names_home_is_read_as_before(tree, home, line):
    """The reading folds the home folder into `~`, which a line that sets HOME moves: no translation there."""
    work, outside = tree
    assert "delete-outside" in tp.ask_rules(line.format(outside=outside, home=home), cwd=work)


def test_as_inside_translates_only_a_plain_path_through_real_folders(tree, home, tmp_path):
    work, outside = tree
    (work / "file").write_text("x")
    with tp._reading_from(work, "x"):
        assert tp._as_inside(f"{work}/sub/old") == "./sub/old"
        assert tp._as_inside(f"{work}/sub/old/") == "./sub/old/"
        assert tp._as_inside("~/proj/sub") == "./sub"
        assert tp._as_inside(f"{work}/link") == "./link"                       # the link itself, not through it
        for same in (f"{work}/link/victim", f"{work}/link/", f"{work}/file/x", f"{work}/nothere/x", f"{work}",
                     f"{work}/", f"{work}/*/x", f"{work}/../proj/sub", f"{outside}/victim", "sub", "~other/x"):
            assert tp._as_inside(same) == same, same
    assert tp._as_inside(f"{work}/sub") == f"{work}/sub"                       # outside a reading


async def test_row_2_a_delete_reach_places_outside_asks_even_when_the_text_reads_none(monkeypatch, tree):
    """Defence in depth: should the text's reading miss a delete that `reach` resolves outside, the command still asks
    its once-only card wherever it runs (the policy here is stubbed to read nothing)."""
    work, outside = tree
    from server.services import terminal_policy
    monkeypatch.setattr(terminal_policy, "assess", lambda *a, **k: terminal_policy.Assessment("run"))
    monkeypatch.setattr(terminal_policy, "ask_rules", lambda *a, **k: set())

    async def grant(conversation_id, command):
        return object()              # this conversation may run its commands outside the sandbox (S4a)
    monkeypatch.setattr(command_gate, "_outside_grant", grant)
    plan, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim")
    assert isinstance(plan, command_gate.CommandPlan), plan
    assert [kw.get("outside_delete") for kw in asked] == [True]
