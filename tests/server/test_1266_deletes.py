"""#1266 batch 1, rows 1 and 2 (the user's decision of 2026-12-12: Arslan's defaults follow Claude Code).

Row 1: a delete written as an absolute path into the working folder takes exactly the rules a relative one takes, so
it shows no card where the relative one shows none (undo covers both).
Row 2: a delete outside the working folder is no longer refused: it asks a once-only card that lists the entries and
says the delete is permanent, and on the user's click Arslan deletes those entries itself (design B, the coordinator's
decision of 2026-12-12: `outside_delete`), never the shell's `rm`. Arslan's own data and Claude Code's critical paths
(the root folder, a folder directly in it, a volume, home, the working folder and the folders above it) stay refused.
"""
import os
import sys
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

async def _check(monkeypatch, work, command, *, sandbox_on=True, available=True, click=True, nobody=False,
                 during=None, **args):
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
        if during is not None:
            during()                 # what changes while the card waits, before the click
        if click:
            permissions.LAST_DECISION.set(permissions.Decision(True, "user", "once"))
        return click

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    turn = ToolTurn(resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=None if nobody else cards, conversation_id="c1266")
    plan = await command_gate.check("run_command", {"command": command, **args}, turn)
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


def _carried_out(result) -> bool:
    return isinstance(result, dict) and result["executed"] is True and "_carried_out" not in result


async def test_row_2_in_the_sandbox_a_delete_outside_asks_one_permanent_card_and_arslan_deletes_it(monkeypatch, tree):
    work, outside = tree
    (outside / "victim" / "f").write_text("x")
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim")
    assert _carried_out(result) and result["ok"] is True, result
    assert len(asked) == 1 and asked[0]["once"] is True and asked[0]["outside_delete"] is True
    assert asked[0]["delete"] == "permanent" and "sandbox" not in asked[0]
    real = Path(os.path.realpath(outside)) / "victim"
    assert str(real) in asked[0]["consequence"] and "permanently" in asked[0]["consequence"]
    assert not (outside / "victim").exists() and result["deleted"] == [str(real)]


async def test_row_2_a_no_runs_nothing(monkeypatch, tree):
    work, outside = tree
    refused, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", click=False)
    assert isinstance(refused, dict) and refused["executed"] is False and len(asked) == 1


@pytest.mark.parametrize("sandbox_on,available", [(False, True), (True, False)])
async def test_row_2_with_no_sandbox_the_command_card_asks_it_once(monkeypatch, tree, sandbox_on, available):
    work, outside = tree
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", sandbox_on=sandbox_on,
                                 available=available)
    assert _carried_out(result) and not (outside / "victim").exists(), result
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
    # review 7 (B3): `link` is a name in the working folder, which a sandboxed command can re-point before the click
    assert isinstance(plan, dict) and plan["ok"] is False and not asked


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


def test_a_find_over_a_critical_folder_is_refused_whatever_it_picks(tree, home, monkeypatch, tmp_path):
    """Review 4: what a find expression keeps can't be told from its text (`-mindepth 1`, `-delete -name x`, `-type f`),
    so a `find` over a critical folder is refused whatever it picks; over any other folder outside, it asks the card."""
    work, outside = tree
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [tmp_path / "zz-arslan-data"])
    for command in (f"find {home} -name .DS_Store -delete", "find ~ -name '*.tmp' -delete", f"find {home} -delete",
                    f"find {home} -delete -name x", f"find {home} -mindepth 1 -delete", f"find {work}/.. -type f -delete",
                    f"find {home} -exec rm -rf {{}} +"):
        assert dt.reach(command, work).critical, command
    for command in (f"find {outside} -name x -delete", f"find {outside} -mindepth 1 -delete"):
        found = dt.reach(command, work)                 # review 5: a `find` outside is refused too (`ALONE`)
        assert found.outside and found.critical and all(c.endswith(dt.ALONE) for c in found.critical), command


async def test_a_find_under_home_is_refused_and_one_elsewhere_asks(monkeypatch, tree, home, tmp_path):
    work, outside = tree
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [tmp_path / "zz-arslan-data"])
    refused, asked = await _check(monkeypatch, work, f"find {home} -name zz -delete")
    assert isinstance(refused, dict) and refused["ok"] is False and asked == []
    (outside / "zz").mkdir()
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/zz")
    assert _carried_out(result), result
    assert len(asked) == 1 and asked[0]["outside_delete"] is True
    refused, asked = await _check(monkeypatch, work, f"find {outside} -name zz -delete")    # review 5: not alone
    assert isinstance(refused, dict) and "on its own line" in refused["error"] and asked == []


@pytest.mark.parametrize("path", ["/System/Volumes/Data", "/System/Volumes/Data/", "/System/Volumes/Data/*",
                                  "/tmp/", "/tmp/*", "/var/", "/etc/", "/private/tmp"])
def test_the_data_volume_and_the_roots_links_are_critical(tree, path):
    """Review 2 and 6: the Data volume shares `/`'s device, so `ismount` misses it; `/tmp`, `/var` and `/etc` are
    links into `/private`, so their real folders aren't directly in the root."""
    work, _ = tree
    for command in (f"rm -rf {path}", f"find {path.rstrip('*')} -name x -delete"):
        found = dt.reach(command, work)
        assert found.critical or found.protected, command      # under /private/tmp it holds this test's own data


@pytest.mark.parametrize("path", ["/System/Volumes/Data", "/private/tmp", "/private/var", "/private/etc"])
def test_those_folders_are_critical_by_name_whatever_the_work_folder(path):
    from types import SimpleNamespace
    assert dt._critical(Path(path), SimpleNamespace(root=None))
    assert not dt._critical(Path(path) / "zz-1266" / "deeper", SimpleNamespace(root=None))


@pytest.mark.parametrize("command", [
    "find ~/proj/$'\\x2e\\x2e' -delete", "rm -rf ~/$'\\x2e'zz-arslan", "rm -rf ~/$'\\056'zz-arslan",
    "rm -rf $'\\x2e\\x2e'/outdir", "rm -rf $'\\xe9'", "find ~/proj/$'\\x{2e}\\x{2e}' -delete",
    "rm -rf $'\\x{2f}'Users", "rm -rf ~/$'\\0'", "find ~/$'\\c@' -delete", "rm -rf $'\\x2f'tmp/*",
    "rm -rf ~/proj/$'\\x{2e}\\x{2e}'/$'\\x{2e}'zz-arslan", "find $'\\x{2f}'System/Volumes/Data -delete",
    "rm -rf $'\\x2e'*/x", "rm -rf proj$'\\x2f'*/x"])
def test_a_delete_written_with_ansi_c_escapes_is_refused(tree, command):
    """Review 5 (two rounds): bash's `$'…'` escapes (octal, `\\xHH`, `\\x{HH}`, `\\cX`, a NUL that cuts the word)
    can spell any path; decoding them missed some each round, so a delete written with them is refused, never read."""
    work, _ = tree
    found = dt.reach(command, work)
    assert found.critical and all(p.endswith(dt.ESCAPED) for p in found.critical), (command, found)
    refused = dt.refusal(found)
    assert refused["ok"] is False and "$'" in refused["error"] and "plainly" in refused["note"]


@pytest.mark.parametrize("command", ["echo $'\\c'; find ~ -delete #'", "echo $'\\c'; rm -rf ~/.zz-arslan #'",
                                     "echo $'it\\'s'; rm -rf ~/.zz-arslan"])
def test_a_backslash_pairs_with_the_quote_as_in_bash(tree, home, monkeypatch, command):
    """Review 2-5(a): `$'\\c'` ends at its quote; what follows is read, not swallowed into the string."""
    work, _ = tree
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".zz-arslan"])
    found = dt.reach(command, work)
    assert (found.critical or found.protected) and not found.unsure, (command, found)     # read, not lost


def test_a_quoted_string_with_ansi_c_that_deletes_nothing_is_no_matter(tree):
    work, _ = tree
    assert not dt.reach("echo $'a\\tb'; rm -rf build", work).critical


@pytest.mark.parametrize("command", ["rm -rf /System/Volumes/D[a]ta", "rm -rf /System/Volumes/Dat*",
                                     "rm -rf /System/Volumes/*", "find /System/Volumes -delete",
                                     "find /System/Volumes -mindepth 1 -delete",
                                     "find /System/Volumes/Data/.. -name zz -delete"])
def test_review_2_2_the_volumes_folder_is_critical(tree, command):
    work, _ = tree
    assert dt.reach(command, work).critical, command


@pytest.mark.parametrize("command", ["find {wf} -delete", "find {wf}/ -delete", "find {wf}/sub/.. -delete",
                                     "find {wf}/sub/.* -delete"])
def test_review_2_4_a_find_over_the_work_folder_itself_is_refused(tree, command):
    work, _ = tree
    (work / "sub").mkdir(exist_ok=True)
    found = dt.reach(command.format(wf=work), work)
    assert found.critical and not found.outside, (command, found)


@pytest.mark.parametrize("command", [
    "X=../outdir; rm -rf {work}/$X", 'X="a {outside}/victim"; rm -rf {work}/$X', 'X=../outdir; rm -rf "{work}/$X"',
    'for X in "../outdir"; do rm -rf {work}/$X; done', "echo ../outdir; rm -rf {work}/$_", "rm -rf ~/proj/$X",
    "rm -rf {work}/`echo ..`", "rm -rf {work}/\\.\\."])
async def test_review_1_a_variable_or_escape_in_the_last_name_keeps_its_card(monkeypatch, tree, command):
    """With a stored grant to leave the sandbox, such a line ran outside with no card: an expansion anywhere in the
    word keeps it outside, as on main."""
    work, outside = tree
    command = command.format(work=work, outside=outside)
    assert "delete-outside" in tp.ask_rules(command, cwd=work, outside=True), command

    async def grant(conversation_id, command):
        return object()
    monkeypatch.setattr(command_gate, "_outside_grant", grant)
    plan, asked = await _check(monkeypatch, work, command)
    assert asked or isinstance(plan, dict) and plan["ok"] is False, (command, plan)     # a card, or refused


async def test_review_3_the_outside_sandbox_delete_card_is_once_only(monkeypatch, tree):
    work, outside = tree
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", outside_sandbox=True, why="clean up")
    assert _carried_out(result), result
    assert len(asked) == 1 and asked[0]["once"] is True and asked[0]["outside_delete"] is True
    assert "sandbox" not in asked[0] and asked[0]["why"] == "clean up"     # design B: nothing leaves the sandbox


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
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", sandbox_on=sandbox_on,
                                 available=available)
    assert _carried_out(result), result
    assert [kw.get("outside_delete") for kw in asked] == [True]
    # review 5: inside a substitution it is not alone on its line (`echo` beside it): refused, as on main
    refused, asked = await _check(monkeypatch, work, f"echo $(rm -rf {outside}/victim)", sandbox_on=sandbox_on,
                                  available=available)
    assert isinstance(refused, dict) and refused["ok"] is False and asked == []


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
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim")
    assert _carried_out(result), result
    assert [kw.get("outside_delete") for kw in asked] == [True]


# ── review 3 ─────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", ["git -C {work}/link clean -fdx", "git --work-tree={work}/link clean -fdx",
                                     "git -C ~/proj/link clean -fdx", "git -C {work} --work-tree=link clean -fdx",
                                     "find {work}/link -follow -delete", "find {work}/link -delete",
                                     "find -L {work}/link -name x -delete"])
def test_review_3_b1_a_folder_a_command_goes_into_is_read_through_its_last_name(tree, command):
    """B1, outside the sandbox (in it the kernel holds a clean, as on main): row 1's translation leaves a delete's last
    name unread (`rm` removes the link itself), but `git -C`, `--work-tree` and a `find` start go into it:
    `<work>/link` leads out, so it isn't inside."""
    work, _ = tree
    assert "delete-outside" in tp.ask_rules(command.format(work=work), cwd=work, outside=True), command


@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize("command", ["git -C {work}/sub clean -fdx", "find {work}/sub -delete",
                                     "find {work}/sub/old -name f -delete", "git --work-tree={work}/sub clean -fd"])
def test_review_3_b1_a_real_folder_inside_still_reads_inside(tree, command, outside):
    work, _ = tree
    assert "delete-outside" not in tp.ask_rules(command.format(work=work), cwd=work, outside=outside), command


@pytest.fixture
def arslan_data(home, monkeypatch):
    data = home / "Library" / "Application Support" / "Arslan"
    data.mkdir(parents=True)
    (home / "Library" / "Caches").mkdir()
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [data])
    return data


@pytest.mark.parametrize("command", ["rm -rf ~/Library/*", "rm -rf ~/Library/A*", "rm -rf ~/Library/*/Arslan",
                                     "find ~/Library/* -name x -delete", "find ~/Lib*/App* -delete",
                                     "find ~/Library -delete", "find ~/Library -mindepth 1 -delete",
                                     "find ~/Library -name Cache -delete",
                                     "find ~/Library/Application\\ Support -name '*.sqlite' -delete"])
def test_review_3_b2_a_glob_or_find_over_a_folder_that_holds_arslans_data_is_refused(tree, arslan_data, command):
    """B2: outside the working folder what a glob or `find` picks can't be told from the text: a folder that holds
    Arslan's data at any depth is refused, as main refused every delete outside."""
    work, _ = tree
    found = dt.reach(command, work)
    assert found.protected or found.critical, (command, found)     # a `find` at an outside glob: review 4
    assert dt.refusal(found)["ok"] is False


@pytest.mark.parametrize("command", ["rm -rf ~/Library/C*", "rm -rf ~/Library/Caches",
                                     "rm -rf ~/Library/Caches/*.tmp"])
def test_review_3_b2_what_cant_reach_arslans_data_still_asks_its_card(tree, arslan_data, command):
    work, out = tree
    found = dt.reach(command.format(out=out), work)
    assert found.outside and not found.protected and not found.critical, (command, found)


@pytest.mark.parametrize("command", [
    "rm -rf ~/Library/Caches/*/../../Application\\ Support/Arslan",    # names after an outside glob: `..`
    "rm -rf ~/Library/Caches/*/../../../proj",
    "rm -rf {out}/sub/x*/../../../home",
    "find ~/Library/Caches/*/../.. -name '*' -delete",
    "find ~/Library/C*/../Application\\ Support -name x -delete",
    "rm -rf {out}/sub/x*/",                                           # a glob ending in `/`: a link it matches
    "rm -rf {out}/.*/../home",                                        # bash 3.2's `.*` matches `.` and `..`
    "find {out}/s* -delete", "find ~/x* -delete", "find ~/L* -delete", # a `find` started at an outside glob
    "rm -rf ~/Library/Application\\ Support/{{Arslan,zz}}",         # a brace list the lexer didn't mark
    'rm -rf ~/Library/{{Caches,"Application Support"}}',
    'rm -rf ~/Library/"Application Support"/{{Arslan,zz}}',
    "rm -rf ~/Library/Application\\ Support/[^B]rslan",              # `[^…]` and classes, which fnmatch reads apart
    "rm -rf ~/Library/[[:alpha:]]pplication\\ Support",
    "rm -rf {out}/sub/[x]a",
])
def test_review_4_outside_a_pattern_gets_a_card_only_as_a_plain_glob_in_the_last_name(tree, arslan_data, command):
    """Review 4 (redesign, an allow shape): outside the working folder only `*` and `?` in the last name are read;
    anything else is refused, as main refused every delete outside."""
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    (out / "sub" / "xl").symlink_to(Path(os.environ["HOME"]))
    found = dt.reach(command.format(out=out), work)
    assert found.critical or found.protected, (command, found)
    assert dt.refusal(found)["ok"] is False


@pytest.mark.parametrize("command", ["rm -rf {out}/sub/x*", "rm -rf {out}/sub/?a", "rm -rf {out}/sub/xa",
                                     "rm -rf {out}/sub/*.log"])
def test_review_4_a_plain_glob_in_the_last_name_still_asks_its_card(tree, arslan_data, command):
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    found = dt.reach(command.format(out=out), work)
    assert found.outside and not found.critical and not found.protected, (command, found)


def test_review_4_the_refusal_says_what_shape_is_read(tree, arslan_data):
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    said = dt.refusal(dt.reach(f"rm -rf {out}/sub/x*/../q", work))
    assert "glob in the last name" in said["error"] and "plainly" in said["note"]


@pytest.mark.parametrize("command", ["find {up} -delete", "find {work}/ -depth -delete", "find {work} -print -delete",
                                     "find {work} -maxdepth 2 -delete", "find {work} -mindepth 0 -delete",
                                     "find ~/proj -depth -delete", "find {work}/sub/.. -d -delete"])
def test_review_3_find_over_the_work_folder_with_no_test_is_refused_however_spelled(tree, command):
    """BSD find removes its start once it is empty when no test leaves it out (`-delete` implies `-depth`); the
    working folder is told by identity, so another letter case reads the same."""
    work, _ = tree
    found = dt.reach(command.format(work=work, up=str(work).upper()), work)
    if not found.critical and str(work).upper() != str(work) and not os.path.exists(str(work).upper()):
        pytest.skip("a case-sensitive disk: the upper-case spelling is another folder")
    assert found.critical and not found.outside or found.critical, (command, found)


@pytest.mark.parametrize("command", ["find {work} -name '*.pyc' -delete", "find {work} -mindepth 1 -delete",
                                     "find {work} -type f -delete", "find . -delete"])
def test_review_3_a_find_whose_expression_may_leave_the_work_folder_out_stays_inside(tree, command):
    work, _ = tree
    found = dt.reach(command.format(work=work), work)
    assert not found.critical and not found.outside, (command, found)


@pytest.mark.parametrize("command", [
    "echo $$'\\'; rm -rf ~/.zz-arslan #'",                         # `$$` then a plain quote: the rm is read
    "echo ${zzunset:-$'\\'}'}; rm -rf ~/.zz-arslan #'",             # `$'` in a `${…}`: lost, never blind
    "cat <<$'E\\x4fF'\nx\nEOF\nrm -rf ~/.zz-arslan\nE\\x4fF"])      # a delimiter bash decodes: lost
def test_review_3_what_the_lexer_cant_delimit_as_bash_is_never_read_as_nothing(tree, home, monkeypatch, command):
    work, _ = tree
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".zz-arslan"])
    found = dt.reach(command, work)
    assert found.protected or found.critical or found.unsure, (command, found)


def test_review_3_the_pid_alone_changes_nothing(tree):
    work, _ = tree
    found = dt.reach("echo $$; rm -rf sub/old", work)
    assert not (found.outside or found.critical or found.unsure or found.protected)


@pytest.mark.parametrize("command", [
    "find . -maxdepth 0 -exec rm -rf {out}/sub/x*/ \\;",          # B1: an -exec operand with a glob and `/`
    "find . -maxdepth 0 -exec rm -rf {out}/sub/.*/ \\;",
    "find . -maxdepth 0 -ok rmdir {out}/sub/x*/ \\;",
    "find {out}/sub -maxdepth 0 -exec rm -rf {{}}/../ \\;",       # B2: `{{}}` with a suffix
    "find {out}/sub -maxdepth 1 -name 'x*' -exec rm -rf {{}}/ \\;",
    "find {out}/sub -follow -exec rm -rf {{}} +",                  # B3: -follow walks through links
    "find {out}/sub -name '*.log' -delete",                        # any find outside
    "ln -s ~ {out}/h && rm -rf {out}/h/",                         # B4: another command first
    "mkdir -p {out}/q; rm -rf {out}/q",
    "true && rm -rf {out}/sub/xa",
    "rm -rf {out}/sub/xa | cat",
    "echo $(rm -rf {out}/sub/xa)",
    "rm -rf {out}/sub/xa; `",                                     # a line the reader didn't follow
    "rm -rf {out}/sub/xa; case x in x) ln -s ~ q ;; esac",
])

def test_review_5_outside_the_card_is_only_for_one_plain_delete_on_its_own_line(tree, arslan_data, command):
    """Review 5 (redesign, narrower): a `find` outside the working folder is judged by its start, never by what its
    expression, `-follow` or an `-exec` operand reaches; another command on the line may change what a path is before
    the delete runs. Refused, as main refused every delete outside."""
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    (out / "sub" / "xl").symlink_to(Path(os.environ["HOME"]))
    found = dt.reach(command.format(out=out), work)
    assert found.critical or found.protected, (command, found)
    said = dt.refusal(found)
    assert said["ok"] is False


@pytest.mark.parametrize("command", ['rm -rf "$TMPDIR/x" {out}/sub/xa', 'rm -rf "${{HOME}}/zz-none" {out}/sub/xa',
                                     'rm -rf {out}/sub/xa "$HOME//"'])
def test_review_7_a_target_the_reader_cant_follow_refuses_the_others_card(tree, arslan_data, command):
    """Review 7 (B1, was review 5's "keeps the others their card"): a target `reach` can't place would ride on the
    others' outside card (`rm -rf ~/x "$HOME//"` deleted home's contents), so the whole line is refused."""
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    found = dt.reach(command.format(out=out), work)
    assert found.unsure and found.outside and found.critical, (command, found)


@pytest.mark.parametrize("command", ["rm -rf {out}/sub/xa", "rm {out}/sub/*.log", "cd {out} && rm -rf sub/xa",
                                     "rmdir {out}/sub/xa", "rm -rf {out}/sub/xa {out}/sub/xb"])
def test_review_5_one_plain_delete_alone_still_asks_its_card(tree, arslan_data, command):
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    found = dt.reach(command.format(out=out), work)
    assert found.outside and not found.critical and not found.protected, (command, found)


@pytest.mark.parametrize("last", [".*", ".?", ".*/", ".[.]"])
def test_review_5_a_last_name_glob_that_matches_dot_or_dotdot_is_refused(tree, arslan_data, last):
    """P3-3: bash hands `x/..` over for `.?` and `.*`; `trash` may take it."""
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    found = dt.reach(f"trash {out}/sub/{last}", work)
    assert found.critical, (last, found)


def test_review_5_the_refusal_says_to_run_the_delete_alone(tree, arslan_data):
    work, out = tree
    said = dt.refusal(dt.reach(f"find {out} -name x -delete", work))
    assert "on its own line" in said["error"] and "on its own" in said["note"]


@pytest.mark.parametrize("command", [
    "rm -rf {out}/l/ $(( $(ln -s ~ {out}/l) 0 ))",                 # review 6: a command inside arithmetic
    "rm -rf {out}/l/ $(( `ln -s ~ {out}/l` 0 ))",
    'rm -rf {out}/l/ "$(( $(ln -s ~ {out}/l) 0 ))"',
    "rm -rf {out}/l/ ${{u:-$(ln -s ~ {out}/l)}}",                  # inside `${…}`
    "trash {out}/l/ ${{u:-`ln -s ~ {out}/l`}}",
    "x='a[$(ln -s ~ {out}/l)]'; rm -rf {out}/l/ $((x))",           # a variable's value evaluated as arithmetic
    "rm -rf {out}/l/ $[x]",
    'rm -rf {out}/l/ "${{a[x]}}"',
    "{{ rm -rf {out}/l/; }} <<E\n$(( $(ln -s ~ {out}/l) 0 ))\nE",  # in a heredoc body
    'X=~; rm -rf {out}/sub/xa "$X"/',                              # an assignment is a command of the line
    "./cd; rm -rf {out}/sub/xa",                                   # a program named cd isn't the builtin
])
def test_review_6_a_command_hidden_in_substitution_or_arithmetic_syntax_refuses_the_outside_card(tree, arslan_data,
                                                                                               command):
    """Review 6: the reader doesn't count a command inside `$((…))`, `${…}` or a variable's arithmetic value, so a
    line with any substitution or arithmetic syntax gets no outside card (`_HIDDEN`), as main refused."""
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    found = dt.reach(command.format(out=out), work)
    assert found.critical or found.protected, (command, found)


@pytest.mark.parametrize("command", ['rm -rf "${{TMPDIR}}/x" {out}/sub/xa', 'rm -rf "$TMPDIR/x" {out}/sub/xa'])
def test_review_7_a_variable_is_refused_outside(tree, arslan_data, command):
    """Review 7 (B1): `reach` can't place a variable, so no `$` passes the allowlist (review 6 let `$HOME`/`$TMPDIR`)."""
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    found = dt.reach(command.format(out=out), work)
    assert found.outside and found.critical, (command, found)


_PLAIN_OK = ["rm -rf ~/Downloads/old", "rm ~/x/*.log", "rm -rf /tmp/zz-build", "cd ~/x && rm -rf old",
             "rm -rf ~/x/Application\\ Support/z", "cd ~ && rm -rf x", "rm -rf ~/",
             "rm -rf \"a b\" 'c d'", "rmdir ~/a/b", "unlink ~/x/l", "trash -v ~/x/a", 'rm -rf ~/x/"[draft]"',
             "rm -rf ~/x/a?c", "rm -rfv ~/x", "rm -f /tmp/zz-x 2>/dev/null", "rm -rf ~/x >/dev/null 2>&1",
             "rm -rf ~", 'rm -rf ~/x/"a*b"/c']             # a quoted `*` is a literal name
_PLAIN_REFUSED = [
    "rm -rf ~/x/l/ $(( $(ln -s ~ ~/x/l) 0 ))", "ln -s ~ x && rm -rf x/", "rm -rf x; ls", "rm -rf x | cat",
    "rm -rf x &", "X=~; rm -rf a", "rm -rf ~/x/l/ ${u:-x}", "rm -rf `x`", 'rm -rf "`x`"', "rm -rf ~/x/*/",
    "rm -rf ~/x/*/y", "rm -rf ~/x/.*", "rm -rf ~/x/.?", "rm -rf ~user/x", "rm -rf a~/b", "rm -rf ~/{a,b}",
    "rm -rf ~/[ab]", "find ~/x -delete", "./rm ~/x", "rm -- ~/x", "rm -rf > ~/y x", "rm -rf x\nls", "rmdir -p ~/a/b",
    "cd ~/a* && rm x", "cd ~/a && cd b && rm x", "rm $HOMEX/y", "rm -rf a\\", 'rm -rf "unterminated', "rm -rf $X",
    'rm "x$HOME"', "rm -rf ~/x #c", "rm\t~/x", "cd && rm x", "rm", "unlink -f x", 'rm -rf "a\\"b"', 'rm "!x"',
    "rm -rf x 2>~/y", "rm -rf x &> /dev/null", "rm -rf x\\\n/y", "nice rm -rf ~/x", "sudo rm -rf ~/x",
    "rm -rf ~/x &&", "&& rm -rf ~/x", "cd ~/x &&rm y", "rm -rf ~/x/a\x00b",
    "rm ~/x -rf",
    # review 7: no variable at all (B1); a `~` a quote, a backslash or another character follows, or one not first (B2)
    'rm -rf "$TMPDIR/x" ~/y', 'rm -rf "${HOME}/y"', "rm -rf $HOME/x", 'rm -rf ~/x "$HOME//"', "rm -rf ~\"\"/x",
    'rm -rf ~"/x"', "rm -rf ~'/x'", "rm -rf ~\\/x", "rm -rf ''~/x", 'rm -rf ""~/x', "cd ~\"\" && rm x", "rm -rf ~x",                                     # an option after an operand (a GNU rm would read it)
]


@pytest.mark.parametrize("line", _PLAIN_OK)
def test_review_6_allowlist_plain_lines(line):
    """The coordinator's allowlist (review 6): the whole line, as written, is one plain delete."""
    assert dt.plain_delete_line(line), line


@pytest.mark.parametrize("line", _PLAIN_REFUSED)
def test_review_6_allowlist_refuses_every_other_shape(line):
    assert not dt.plain_delete_line(line), line


@pytest.mark.parametrize("command,card", [("rm -rf {out}/sub/xa 2>/dev/null", True),
                                          ("rm -rf {out}/sub/xa > {out}/y", False),
                                          ("cd {out} && rm -rf sub/xa", True),
                                          ("nice rm -rf {out}/sub/xa", False)])
def test_review_6_the_allowlist_decides_the_outside_card(tree, arslan_data, command, card):
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    found = dt.reach(command.format(out=out), work)
    assert found.outside, (command, found)
    assert (not found.critical) is card, (command, found)


# ── review 7 ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_review_7_b1_a_budget_run_out_refuses_the_card(tree, arslan_data, monkeypatch):
    """B1: out of time, what wasn't read could be anything (`~//` after 1990 operands): unsure refuses the card."""
    work, out = tree
    (out / "sub" / "xa").mkdir(parents=True)
    real, calls = dt._tick, []

    def tick(ctx):                                      # the time runs out after the first target is read
        calls.append(1)
        if ctx.targets > 1:
            raise dt._Budget
        real(ctx)
    monkeypatch.setattr(dt, "_tick", tick)
    found = dt.reach(f"rm -rf {out}/sub/xa ~/zz-a ~/zz-b", work)
    assert found.unsure and found.critical, found


@pytest.mark.parametrize("command", ["rm -rf ~\"\"/zz-x", "rm -rf ~'/zz-x'", "rm -rf ~\\/zz-x"])
def test_review_7_b2_a_quoted_tilde_never_gets_a_card(tree, arslan_data, command):
    """B2: bash expands no `~` that a quote or backslash follows; the card would name home's `zz-x`, bash `./~/zz-x`."""
    work, _ = tree
    found = dt.reach(command, work)
    assert not found.outside or found.critical, (command, found)


@pytest.mark.parametrize("command", ["rm -rf l/", "rm -rf l/victim", "rm -rf {work}/l/victim", "cd l && rm -rf victim",
                                     "cd {work}/l && rm -rf victim", "rm -rf sub/../l/victim"])
def test_review_7_b3_a_path_through_a_name_in_the_working_folder_is_refused(tree, arslan_data, command):
    """B3: `l` (in the working folder) may be re-pointed by a sandboxed command between the card and the click."""
    work, out = tree
    (work / "l").symlink_to(out)
    (work / "sub").mkdir(exist_ok=True)
    found = dt.reach(command.format(work=work), work)
    assert found.outside and found.critical, (command, found)


def test_review_7_b3_through_the_runs_temp_too(tree, arslan_data, tmp_path):
    work, out = tree
    temp = tmp_path / "run-temp"
    temp.mkdir()
    (temp / "l").symlink_to(out)
    found = dt.reach(f"rm -rf {temp}/l/victim", work, (temp,))
    assert found.outside and found.critical, found


@pytest.mark.parametrize("command", ["rm -rf l", "rm -rf {out}/victim", "cd {out} && rm -rf victim",
                                     "rm -rf l {out}/victim"])
def test_review_7_b3_a_link_deleted_itself_or_a_path_outside_keeps_the_card(tree, arslan_data, command):
    """`rm -rf l` removes the link (inside, no card); a path that goes through nothing writable keeps its card."""
    work, out = tree
    (work / "l").symlink_to(out)
    found = dt.reach(command.format(out=out), work)
    assert not found.critical, (command, found)


# ── design B: Arslan deletes the card's entries itself ───────────────────────────────────────────────────────────────

from server.services import outside_delete as od  # noqa: E402


async def test_b_a_no_deletes_nothing_and_a_yes_by_anyone_but_the_user_deletes_nothing(monkeypatch, tree):
    work, outside = tree
    refused, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", click=False)
    assert refused["executed"] is False and (outside / "victim").exists() and len(asked) == 1

    async def by_mode(command, argv, **kw):
        permissions.LAST_DECISION.set(permissions.Decision(True, "mode"))
        return True
    from server.orchestrator.turn_state import ToolTurn as _T
    result = await command_gate.check("run_command", {"command": f"rm -rf {outside}/victim"}, _T(
        resolve_tools=None, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[], confirm_command=by_mode,
        conversation_id="c1266"))
    assert result["executed"] is False and (outside / "victim").exists()


def _swap_for_link(path: Path, to: Path):
    def swap():
        path.rename(path.with_name(path.name + ".moved"))
        path.symlink_to(to)
    return swap


async def test_b_a_link_put_in_place_of_the_entry_is_refused_and_its_target_kept(monkeypatch, tree, tmp_path):
    work, outside = tree
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "precious").write_text("x")
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim",
                                 during=_swap_for_link(outside / "victim", keep))
    assert result["executed"] is True and result["ok"] is False and "changed since the card" in result["stdout"]
    assert (keep / "precious").exists() and (outside / "victim").is_symlink()


async def test_b_a_link_put_in_place_of_a_folder_on_the_path_is_refused(monkeypatch, tree, tmp_path):
    work, outside = tree
    other = tmp_path / "other"
    (other / "victim").mkdir(parents=True)
    (other / "victim" / "precious").write_text("x")
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", during=_swap_for_link(outside, other))
    assert result["ok"] is False and "a folder on its path changed" in result["stdout"]
    assert (other / "victim" / "precious").exists()


async def test_b_another_folder_of_the_same_name_is_refused(monkeypatch, tree):
    work, outside = tree

    def replace():
        (outside / "victim").rename(outside / "victim.old")
        (outside / "victim").mkdir()
        (outside / "victim" / "new").write_text("x")
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", during=replace)
    assert result["ok"] is False and (outside / "victim" / "new").exists() and (outside / "victim.old").exists()


async def test_b_a_link_inside_the_folder_is_removed_never_followed(monkeypatch, tree, tmp_path):
    work, outside = tree
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "precious").write_text("x")
    (outside / "victim" / "lnk").symlink_to(keep)
    (outside / "victim" / "deep").mkdir()
    (outside / "victim" / "deep" / "lnk2").symlink_to(keep / "precious")
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim")
    assert result["ok"] is True and not (outside / "victim").exists() and (keep / "precious").read_text() == "x"


async def test_b_review_2_a_glob_or_a_cd_outside_is_refused_with_no_card(monkeypatch, tree):
    """Review 2 of design B (B-narrow): only the line `delete_to_trash.plan` reads gets the card; a glob, a `cd`, a
    backslash or a redirect outside the working folder is refused, as main refused it, and nothing is deleted."""
    work, outside = tree
    for n in ("g1", "g2"):
        (outside / n).write_text("x")
    for line in (f"rm -f {outside}/g*", f"cd {outside} && rm -f g1", f"rm -f {outside}/g\\1",
                 f"rm -f {outside}/g1 2>/dev/null", f"rm -rf {outside}/victim/"):
        result, asked = await _check(monkeypatch, work, line)
        assert asked == [] and result["executed"] is False, (line, result)
        assert (outside / "g1").exists() and (outside / "g2").exists() and (outside / "victim").exists(), line
    for line in (f"rm -f {outside}/g*", f"cd {outside} && rm -f g1", f"rm -f {outside}/g1 2>/dev/null"):
        with pytest.raises(od.Refused, match="written out"):
            od.resolve(line, work, [work])


def test_b_review_2_b1_an_escaped_space_before_a_discard_is_refused(tree):
    """B1: bash reads `My\\ 2>/dev/null Passport/*` as `My 2`, a redirect and `Passport/*`; the card read the volume.
    No such line is read now: the backslash, the redirect and the glob each refuse it."""
    work, outside = tree
    (outside / "My Passport").mkdir()
    (outside / "My Passport" / "Backups").mkdir()
    with pytest.raises(od.Refused):
        od.resolve(f"rm -rf {outside}/My\\ 2>/dev/null Passport/*", work, [work])
    with pytest.raises(od.Refused):
        od.resolve(f"rm -rf {outside}/My\\ Passport/Backups", work, [work])


def test_b_review_2_b2_a_cd_through_a_link_is_refused(tree, tmp_path):
    """B2: bash's `cd lnk/..` is logical; the card's reading was physical. No `cd` is read now."""
    work, outside = tree
    (tmp_path / "vol" / "Photos").mkdir(parents=True)
    (tmp_path / "vol" / "notes.txt").write_text("x")
    (outside / "lnk").symlink_to(tmp_path / "vol" / "Photos")
    with pytest.raises(od.Refused):
        od.resolve(f"cd {outside}/lnk/.. && rm -rf *", work, [work])
    with pytest.raises(od.Refused):
        od.resolve(f"cd {outside}/lnk/.. && rm -rf notes.txt", work, [work])
    assert (tmp_path / "vol" / "notes.txt").exists()


async def test_b_nothing_there_asks_no_card(monkeypatch, tree):
    work, outside = tree
    result, asked = await _check(monkeypatch, work, f"rm -f {outside}/nothing-here")
    assert asked == [] and result["ok"] is True and result["executed"] is True
    result, asked = await _check(monkeypatch, work, f"rm {outside}/nothing-here")
    assert asked == [] and result["ok"] is False and "no such file" in result["stdout"]


@pytest.mark.parametrize("line", ["rm -ri {outside}/victim", "rm -P {outside}/victim", "trash {outside}/victim",
                                  "unlink {outside}/victim {outside}/x"])
async def test_b_forms_it_doesnt_carry_out_are_refused(monkeypatch, tree, line):
    work, outside = tree
    result, asked = await _check(monkeypatch, work, line.format(outside=outside))
    assert result["executed"] is False and asked == [] and (outside / "victim").exists(), result


async def test_b_rm_without_r_keeps_a_folder_and_rmdir_keeps_a_full_one(monkeypatch, tree):
    work, outside = tree
    (outside / "victim" / "f").write_text("x")
    result, _ = await _check(monkeypatch, work, f"rm {outside}/victim")
    assert result["ok"] is False and "it is a folder" in result["stdout"] and (outside / "victim").exists()
    result, _ = await _check(monkeypatch, work, f"rmdir {outside}/victim")
    assert result["ok"] is False and (outside / "victim" / "f").exists()
    (outside / "victim" / "f").unlink()
    result, _ = await _check(monkeypatch, work, f"rmdir {outside}/victim")
    assert result["ok"] is True and not (outside / "victim").exists()


def test_b_resolve_refuses_a_path_into_or_holding_a_writable_folder(tree, tmp_path):
    work, outside = tree
    scratch = outside / "victim" / "run-temp"
    scratch.mkdir()
    with pytest.raises(od.Refused):
        od.resolve(f"rm -rf {outside}/victim", work, [work, scratch])          # holds the run's temp folder
    assert od.resolve(f"rm -rf {scratch}/x", work, [work, scratch]).entries == ()     # nothing there yet
    (scratch / "x").write_text("x")
    with pytest.raises(od.Refused):
        od.resolve(f"rm -rf {scratch}/x", work, [work, scratch])
    plan = od.resolve(f"rm -rf {outside}/victim", work, [work])
    assert plan.listed == (str(Path(os.path.realpath(outside)) / "victim"),)


def test_b_resolve_by_identity_another_spelling_of_the_working_folder(tree):
    work, outside = tree
    (work / "f").write_text("x")
    upper = str(work).replace("/proj", "/PROJ")
    if not os.path.exists(upper):
        pytest.skip("a case-sensitive volume")
    with pytest.raises(od.Refused):
        od.resolve(f"rm -f {upper}/f", work, [work])


def test_b_the_card_line_counts_and_cuts(tree):
    work, outside = tree
    for k in range(13):
        (outside / f"n{k:02d}").write_text("x")
    plan = od.resolve("rm -f " + " ".join(f"{outside}/n{k:02d}" for k in range(6)), work, [work])
    line = od.card_line(plan)
    assert "6 items" in line and "more" not in line and "n00" in line and "n05" in line
    # the cut itself, for a list no card is shown for now (more than `CARD_ENTRIES` is refused by `resolve`)
    many = od.Plan("rm", False, True, False, tuple(od.Entry(f"/x/n{k:02d}", (), (0, k), False) for k in range(13)))
    line = od.card_line(many)
    assert "13 items" in line and "and 3 more" in line and "n00" in line and "n12" not in line


async def test_b_the_same_entry_under_another_folder_of_that_name_is_refused(monkeypatch, tree):
    """The card listed a path: the entry reached through another folder now standing at that path is not it."""
    work, outside = tree

    def move():
        outside.rename(outside.with_name("outdir.old"))
        outside.mkdir()
        (outside.with_name("outdir.old") / "victim").rename(outside / "victim")
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", during=move)
    assert result["ok"] is False and "a folder on its path changed" in result["stdout"] and (outside / "victim").exists()


async def test_b_a_link_on_the_path_is_refused_even_to_the_same_folder(monkeypatch, tree):
    work, outside = tree
    real = outside.with_name("outdir.real")

    def relink():
        outside.rename(real)
        outside.symlink_to(real)
    result, asked = await _check(monkeypatch, work, f"rm -rf {outside}/victim", during=relink)
    assert result["ok"] is False and (real / "victim").exists()


async def test_b_another_file_of_the_same_name_is_refused(monkeypatch, tree):
    work, outside = tree
    (outside / "f").write_text("old")

    def replace():
        (outside / "f").rename(outside / "f.old")
        (outside / "f").write_text("new")
    result, asked = await _check(monkeypatch, work, f"rm {outside}/f", during=replace)
    assert result["ok"] is False and (outside / "f").read_text() == "new"


def test_b_tilde_is_home_and_a_quoted_space_is_one_path(tree, home):
    work, outside = tree
    (home / "elsewhere").mkdir()
    assert od.resolve("rm -rf ~/elsewhere", work, [work]).listed == (str(Path(os.path.realpath(home)) / "elsewhere"),)
    (outside / "a b").write_text("x")
    assert od.resolve(f'rm -f "{outside}/a b"', work, [work]).listed == (str(Path(os.path.realpath(outside)) / "a b"),)


async def test_b_the_card_arslan_carries_out_is_this_time_only_and_says_what_goes(tmp_path, monkeypatch):
    from server.services import command_confirm
    from tests.server.test_workspace_tool_gate import _wire
    await _wire(tmp_path, monkeypatch, workspace=str(tmp_path))
    seen = []

    async def decide(request, context):
        seen.append(request)
        return permissions.Decision(allowed=False, by="user")
    monkeypatch.setattr(permissions, "decide", decide)
    await command_confirm.Confirmations("c1").command("rm x", [], delete="permanent", outside_delete=True, once=True,
                                                      consequence="Deletes /o/x permanently.")
    (request,) = seen
    assert request.once_only and request.conversation_ok is False
    assert "Deletes /o/x permanently." in request.title_for_model


# ── design B, review 1 ──────────────────────────────────────────────────────────────────────────────────────────────

def test_b_review_1_f1_an_entry_on_another_volume_is_refused(tree, monkeypatch):
    """F1: a glob that matches a mount point listed it, and the click emptied the volume. An entry whose device isn't
    its folder's is a volume's root: refused at the card."""
    work, outside = tree
    (outside / "mnt").mkdir()
    real = os.lstat
    target = str(Path(os.path.realpath(outside)) / "mnt")

    def lstat(path, *a, **k):
        st = real(path, *a, **k)
        if str(path) == target:
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev + 1, *tuple(st)[3:10]))
        return st
    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(dt, "_critical", lambda got, ctx: False)     # the device check alone (ismount would see it too)
    for line in (f"rm -rf {outside}/mn*", f"rm -rf {outside}/mnt"):
        with pytest.raises(od.Refused):
            od.resolve(line, work, [work])


def test_b_review_1_f1_a_critical_path_written_out_is_refused(tree, home):
    work, outside = tree
    data = Path("/System/Volumes/Data")
    if not (data / "Applications").is_dir():
        pytest.skip("no Data volume here")
    # a folder directly in the Data volume's root, by its path: only the critical check refuses it (read, never deleted)
    with pytest.raises(od.Refused, match="critical"):
        od.resolve("rm -rf /System/Volumes/Data/Applications", work, [work])


@pytest.mark.parametrize("line", ['rm -rf "{outside}/My 2>/dev/null Disk"', "rm -rf '{outside}/My >/dev/null Disk'",
                                  'rm -rf "{outside}/My 2>&1 Disk"'])
async def test_b_review_1_f2_a_discard_inside_quotes_is_refused(monkeypatch, tree, line):
    """F2: the discards were dropped before quotes were read, so the lexer judged one path and the card another."""
    work, outside = tree
    (outside / "My Disk").mkdir()
    line = line.format(outside=outside)
    assert dt.without_discards(line) is None and not dt.plain_delete_line(line)
    with pytest.raises(od.Refused):
        od.resolve(line, work, [work])
    result, asked = await _check(monkeypatch, work, line)
    assert result["executed"] is False and asked == [] and (outside / "My Disk").exists()
    assert dt.without_discards(f"rm -f '{outside}/x' 2>/dev/null") == f"rm -f '{outside}/x'"


def test_b_review_1_a_folder_stopped_partway_says_so(tree, monkeypatch):
    work, outside = tree
    (outside / "victim" / "f").write_text("x")
    plan = od.resolve(f"rm -rf {outside}/victim", work, [work])

    def deep(*a, **k):
        raise RecursionError
    monkeypatch.setattr(od, "_empty", deep)
    result = od.carry_out(plan)
    assert result["ok"] is False and "stopped partway" in result["stdout"]


def test_b_review_2_a_path_is_read_as_the_kernel_reaches_it(tree, tmp_path):
    """Its folder by real path (a link on the way followed, `..` after it), then its own name, not followed."""
    work, outside = tree
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "f").write_text("x")
    (outside / "lnk").symlink_to(tmp_path / "other")
    (outside / "sub").mkdir()
    real = Path(os.path.realpath(tmp_path))
    assert od.resolve(f"rm -f {outside}/lnk/f", work, [work]).listed == (str(real / "other" / "f"),)
    assert od.resolve(f"rm -f {outside}/sub/../lnk", work, [work]).listed == (str(real / "outdir" / "lnk"),)


async def test_b_review_2_rm_d_removes_an_empty_folder_and_keeps_a_full_one(monkeypatch, tree):
    work, outside = tree
    (outside / "empty").mkdir()
    (outside / "full").mkdir()
    (outside / "full" / "f").write_text("x")
    result, asked = await _check(monkeypatch, work, f"rm -d {outside}/empty {outside}/full")
    assert len(asked) == 1 and not (outside / "empty").exists() and (outside / "full" / "f").exists(), result


@pytest.mark.parametrize("after", ['"-rf"', "'-r'", "-R", '"-"r', "-d"])
async def test_b_review_3_f1_a_flag_after_a_path_is_a_path_as_macos_rm_reads_it(monkeypatch, tree, after):
    """#1268 round 3, F1: macOS `rm` stops reading options at the first path, so `rm <dir> "-rf"` removes no folder.
    The card reads the line the same way: it never takes a flag written after a path."""
    work, outside = tree
    (outside / "dir").mkdir()
    (outside / "dir" / "f").write_text("x")
    from server.services import delete_to_trash as dt
    read = dt.plan(f"rm {outside}/dir {after}")
    assert read is not None and not read.recursive and not read.empty_dirs and len(read.targets) == 2
    await _check(monkeypatch, work, f"rm {outside}/dir {after}")
    assert (outside / "dir" / "f").read_text() == "x"


@pytest.mark.parametrize("through", ["missing/..", "file/..", "locked/.."])
async def test_b_review_3_f2_a_dotdot_after_a_name_the_kernel_cant_go_through_lists_nothing(monkeypatch, tree, through):
    """#1268 round 3, F2: the kernel refuses `missing/..`, `file/..` and a folder it can't search, so rm deletes
    nothing there; the card lists nothing either (`realpath` alone would have listed the folder beside it)."""
    work, outside = tree
    (outside / "dir4").mkdir()
    (outside / "dir4" / "f").write_text("x")
    (outside / "file").write_text("x")
    (outside / "locked").mkdir()
    (outside / "locked").chmod(0)
    try:
        assert od.resolve(f"rm -rf {outside}/{through}/dir4", work, [work]).entries == ()
        await _check(monkeypatch, work, f"rm -rf {outside}/{through}/dir4")
        assert (outside / "dir4" / "f").read_text() == "x"
    finally:
        (outside / "locked").chmod(0o755)


# ── #1279 (review 3 of design B, P3s 1, 2 and 7) ────────────────────────────────────────────────────────────────────

def test_1279_hard_links_are_two_entries_as_rm_removes_both_names(tree):
    """P3-1: `rm -f a b` with `a` and `b` two names of one file removes both names; the card listed `a` only (entries
    were told apart by inode) and the click left `b`."""
    work, outside = tree
    (outside / "a").write_text("x")
    os.link(outside / "a", outside / "b")
    plan = od.resolve(f"rm -f {outside}/a {outside}/b", work, [work])
    real = Path(os.path.realpath(outside))
    assert plan.listed == (str(real / "a"), str(real / "b"))
    result = od.carry_out(plan)
    assert result["ok"] is True and not (outside / "a").exists() and not (outside / "b").exists(), result
    # one path written twice is still one entry
    (outside / "c").write_text("x")
    assert od.resolve(f"rm -f {outside}/c {outside}/c", work, [work]).listed == (str(real / "c"),)


@pytest.mark.parametrize("line", ["rmdir {v}", "rm -d {v}"])
def test_1279_rmdir_of_a_full_folder_says_it_isnt_empty_not_partway(tree, line):
    """P3-2: `rmdir` or `rm -d` on a folder that isn't empty deletes nothing; the step said it "stopped partway" and
    that some of what it held may already be deleted."""
    work, outside = tree
    (outside / "victim" / "f").write_text("x")
    result = od.carry_out(od.resolve(line.format(v=f"{outside}/victim"), work, [work]))
    assert result["ok"] is False and "partway" not in result["stdout"] and "not empty" in result["stdout"], result
    assert (outside / "victim" / "f").exists()


def test_1279_an_entry_inside_one_deleted_before_it_is_reported_gone_with_it(tree):
    """P3-7: `rm -rf p p/c` reported `p/c` as "a folder on its path changed"; it went with `p`."""
    work, outside = tree
    (outside / "victim" / "c").mkdir()
    plan = od.resolve(f"rm -rf {outside}/victim {outside}/victim/c", work, [work])
    result = od.carry_out(plan)
    assert result["ok"] is True and "changed" not in result["stdout"] and not (outside / "victim").exists(), result
    assert "already deleted with" in result["stdout"]


# ── max review of 381d48d26, P2-1: a link planted in /tmp (D3) ─────────────────────────────────────────────────────

@pytest.fixture
def planted(tree):
    """A folder in the shared /tmp holding `c`, a link a sandboxed command could have made (D3 lets it write /tmp),
    to the folder outside that holds `victim`."""
    import shutil
    import tempfile
    work, outside = tree
    folder = Path(tempfile.mkdtemp(prefix="zz-1268-p2-", dir=command_sandbox.shared_tmp()[0].path))
    (folder / "c").symlink_to(outside)
    yield work, outside, folder
    shutil.rmtree(folder, ignore_errors=True)


@pytest.mark.parametrize("args", [{"outside_sandbox": True, "why": "w"}, {}])
async def test_p2_1_a_path_through_a_link_in_tmp_is_refused_where_sandboxed_commands_write_tmp(monkeypatch, planted,
                                                                                              args):
    """With the sandbox on, a sandboxed command may write /tmp (D3), so `/tmp/x/c` may be its link: a delete through
    it asked out of the sandbox is refused, as on main, and nothing is deleted."""
    work, outside, folder = planted
    plan, asked = await _check(monkeypatch, work, f"rm -rf {folder}/c/victim", **args)
    assert asked == [] and (outside / "victim").exists(), (plan, asked)
    assert isinstance(plan, dict) and plan.get("executed") is False, plan


def test_p2_1_resolve_refuses_a_written_path_through_a_link_in_a_writable_folder(planted):
    """Defence in depth: `outside_delete.resolve` itself refuses a path written through a link that sits in a folder
    a sandboxed command can write, whatever the gate passed."""
    work, outside, folder = planted
    with pytest.raises(od.Refused):
        od.resolve(f"rm -rf {folder}/c/victim", work, [work, Path(os.path.realpath(folder.parent))])
    plan = od.resolve(f"rm -rf {outside}/victim", work, [work, Path(os.path.realpath(folder.parent))])
    assert plan.listed == (str(Path(os.path.realpath(outside)) / "victim"),)


async def test_p2_1_the_card_names_the_resolved_entries_not_the_text(monkeypatch, tree):
    """The Mac card's delete targets are the entries Arslan will delete (resolved), not the command's words."""
    work, outside = tree
    (outside.parent / "lnk").symlink_to(outside)
    plan, asked = await _check(monkeypatch, work, f"rm -rf {outside.parent}/lnk/victim", sandbox_on=False, click=False)
    assert len(asked) == 1 and asked[0]["delete_listed"] == (str(Path(os.path.realpath(outside)) / "victim"),), asked
    from server.services import command_confirm
    keys = command_confirm._delete_keys("permanent", f"rm -rf {outside.parent}/lnk/victim",
                                        listed=asked[0]["delete_listed"])
    assert keys["delete_targets"] == [str(Path(os.path.realpath(outside)) / "victim")]


async def test_p2_1_the_gate_reads_tmp_as_swappable_before_any_card(monkeypatch, planted):
    """The first hold, before `resolve`: `reach` is told that a sandboxed command may write /tmp (`swappable`), so
    the line is refused even when `resolve` would list it."""
    work, outside, folder = planted
    shared = command_sandbox.shared_tmp()[0].path
    line = f"rm -rf {folder}/c/victim"
    assert dt.reach(line, work).critical == () and dt.reach(line, work, (), (shared,)).critical != ()
    real = od.resolve(f"rm -rf {outside}/victim", work, [work])
    monkeypatch.setattr(od, "resolve", lambda *a, **k: real)          # as if `resolve` let it through
    plan, asked = await _check(monkeypatch, work, line, outside_sandbox=True, why="w")
    assert asked == [] and isinstance(plan, dict) and plan.get("executed") is False and (outside / "victim").exists()


@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize("last", [".*", ".?", ".[.]", ".*/", "sub/.*"])
@pytest.mark.parametrize("verb", ["rm -rf", "trash"])
def test_p3_1_a_last_name_glob_bash_expands_to_dotdot_is_not_read_as_inside(tree, last, verb, outside):
    """Max review of 381d48d26, P3-1: bash 3.2 expands a pattern starting with `.` to `.` and `..` too, so
    `<work folder>/.*` names the folder above it; row 1 must not translate it to the relative `./.*`."""
    work, _ = tree
    assert "delete-outside" in tp.ask_rules(f"{verb} {work}/{last}", cwd=work, outside=outside), last
    assert "delete-outside" not in tp.ask_rules(f"{verb} {work}/sub/x*", cwd=work, outside=outside)


@pytest.mark.parametrize("outside", [False, True])
def test_p3_2_the_working_folder_reached_through_a_link_is_not_translated(tree, tmp_path, outside):
    """Max review of 381d48d26, P3-2: `/tmp/w` a link to the working folder (a sandboxed command may make one in
    /tmp, D3, and re-point it before the line runs): `rm -rf /tmp/w/sub/old` keeps main's reading (outside), never
    the relative spelling. The working folder spelled through the root's own links (`/tmp`, `/var`) still is."""
    work, _ = tree
    (tmp_path / "w").symlink_to(work)
    assert "delete-outside" in tp.ask_rules(f"rm -rf {tmp_path}/w/sub/old", cwd=work, outside=outside)
    assert "delete-outside" not in tp.ask_rules(f"rm -rf {work}/sub/old", cwd=work, outside=outside)


# ── delta max review of b18eb018c: links judged by identity, and a card names every entry ─────────────────────────

_MAC = pytest.mark.skipif(sys.platform != "darwin", reason="macOS's case-blind disk and its Data volume spellings")


def _respell(path: Path, how: str) -> str:
    text = str(path)
    if how == "upper-private":
        return text.replace("/private/", "/PRIVATE/", 1)
    if how == "upper-tmp":
        return text.replace("/private/tmp/", "/private/TMP/", 1).replace("/private/var/", "/private/VAR/", 1)
    if how == "data":
        return "/System/Volumes/Data" + text
    return text


@_MAC
@pytest.mark.parametrize("how", ["upper-private", "upper-tmp", "data"])
def test_delta_a_link_in_tmp_by_any_spelling_is_refused(planted, how):
    work, outside, folder = planted
    shared = command_sandbox.shared_tmp()[0].path
    line = f"rm -rf {_respell(Path(os.path.realpath(folder)), how)}/c/victim"
    assert dt.reach(line, work, (), (shared,)).critical != (), line
    with pytest.raises(od.Refused):
        od.resolve(line, work, [work, Path(shared)])
    assert (outside / "victim").exists()


@_MAC
@pytest.mark.parametrize("how", ["upper-private", "upper-tmp", "data", "dotdot"])
def test_delta_a_link_in_the_working_folder_by_any_spelling_is_refused(tree, how):
    work, outside = tree
    real = Path(os.path.realpath(work))
    line = (f"rm -rf ../{real.name.upper()}/link/victim" if how == "dotdot"
            else f"rm -rf {_respell(real, how)}/link/victim")
    assert dt.reach(line, work).critical != (), line
    with pytest.raises(od.Refused):
        od.resolve(line, work, [work])


def test_delta_a_card_names_every_entry_so_more_than_it_shows_is_refused(tree):
    """The Mac card shows `TOUCHES_MAX` targets and the phone the card line's first `SHOWN`: a line naming more than
    the smaller is refused, so no entry is deleted that the card didn't name."""
    work, outside = tree
    for i in range(11):
        (outside / f"f{i}").write_text("x")
    ok = od.resolve("rm -f " + " ".join(f"{outside}/f{i}" for i in range(od.CARD_ENTRIES)), work, [work])
    assert len(ok.entries) == od.CARD_ENTRIES
    for n in (od.CARD_ENTRIES + 1, 11):
        with pytest.raises(od.Refused, match="more than"):
            od.resolve("rm -f " + " ".join(f"{outside}/f{i}" for i in range(n)), work, [work])


def test_delta_the_card_limit_is_what_the_mac_card_shows():
    """A guard on the two numbers that must agree: the Mac card's `TOUCHES_MAX` and the server's `CARD_ENTRIES`
    (the phone's `SHOWN` is larger)."""
    import re as _re
    ts = (Path(__file__).resolve().parents[2] / "web/src/lib/commandRisk.ts").read_text()
    assert int(_re.search(r"TOUCHES_MAX = (\d+)", ts).group(1)) == od.CARD_ENTRIES <= od.SHOWN


@pytest.mark.parametrize("n", [7, 11])
async def test_delta_through_the_gate_a_line_with_more_entries_than_the_card_shows_is_refused(monkeypatch, tree, n):
    work, outside = tree
    for i in range(n):
        (outside / f"g{i}").write_text("x")
    plan, asked = await _check(monkeypatch, work, "rm -f " + " ".join(f"{outside}/g{i}" for i in range(n)),
                               sandbox_on=False)
    assert asked == [] and plan["executed"] is False and "more than 6 entries" in plan["error"], plan
    assert all((outside / f"g{i}").exists() for i in range(n))
