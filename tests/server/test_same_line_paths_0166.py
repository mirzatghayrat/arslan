"""v0.1.66 (the audit's P1 on released v0.1.65, and Exec's baseline): a path reads as inside the working folder only
when the line itself can't have changed what it leads to.

- In the sandbox, an absolute `cd` written as a literal path whose real path is inside the working folder reads from
  there, as `cd sub` does: `cd <wf> && rm -rf x` no longer asks delete-outside (four of the baseline's cards).
- Outside the sandbox nothing is relaxed (#1109 round 3, fail closed): an absolute `cd` reads as main does, a `..` in
  any `cd` word reads as outside, and so does a delete with any other command in the line that isn't a known read-only
  program (`ln -s ~/Documents d && rm -rf d/*`, `npm run build && rm -rf dist`, a `mkdir`, another `rm`), or through a
  folder that isn't there or is a link. In the sandbox the kernel holds it, so those stay card-free there.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from server.services import terminal_policy as tp

DELETE = "delete-outside"


@pytest.fixture
def wf(tmp_path) -> Path:
    folder = Path(os.path.realpath(tmp_path)) / "wf"
    (folder / "sub" / "d").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    (folder / "out").symlink_to(tmp_path / "other")
    (folder / "inner").symlink_to(folder / "sub")
    (folder / "up").symlink_to("..")                      # a committed link to the folder above
    (folder / "realdir").mkdir()                          # a real folder: only the line's order can change it
    (folder / "Documents").write_text("a file, so bash retries `up/../Documents` through the link")
    (tmp_path / "Documents").mkdir()
    return folder


def _rules(command: str, wf: Path, *, outside: bool) -> set[str]:
    return set(tp.ask_rules(command.replace("<wf>", str(wf)), cwd=wf, outside=outside))


@pytest.mark.parametrize("command", [
    "cd <wf> && rm -rf x", "cd <wf> && rmdir d", "cd <wf>/sub && rm -rf x", "cd <wf>/sub/d && rm -rf x",
    "rm -rf x", "cd sub && rm -rf x", "cd . && rm -rf x",
    "mkdir -p new && cd new && rm -rf x", "mkdir new; cd new; rm -rf ./x", "ls && cd sub && rm -rf x",
    "cd '<wf>' && rm -rf x",                              # quotes the reader removed: the same literal path
    "rm -rf a && rm -rf sub/*"])                          # another delete changes no path
def test_in_the_sandbox_inside_the_working_folder_reads_inside(wf, command):
    assert DELETE not in _rules(command, wf, outside=False)


@pytest.mark.parametrize("command", [
    "rm -rf x", "cd sub && rm -rf x", "cd . && rm -rf x", "ls && cd sub && rm -rf x", "cd sub/d && rm -rf ./x",
    "rm -rf sub/*", "cd sub && pwd && rm -rf d/*", "rm -rf a b sub/d"])
def test_outside_the_sandbox_a_relative_path_through_real_folders_reads_inside(wf, command):
    assert DELETE not in _rules(command, wf, outside=True)


@pytest.mark.parametrize("command", [
    "cd <wf> && rm -rf x", "cd <wf> && rmdir d", "cd <wf>/sub && rm -rf x", "cd '<wf>' && rm -rf x",
    "mkdir -p new && cd new && rm -rf x", "mkdir new; cd new; rm -rf ./x", "rm -rf a && rm -rf sub/*"])
def test_outside_the_sandbox_an_absolute_cd_a_mkdir_or_another_delete_asks(wf, command):
    """#1109 round 3: outside the sandbox the line may have re-pointed an absolute folder; no `mkdir` or deleter
    exemption."""
    assert DELETE in _rules(command, wf, outside=True)


@pytest.mark.parametrize("command", [
    "cd <wf>/out && rm -rf x", "cd $X && rm -rf x", "cd ~/x && rm -rf y", "cd <wf>/../other && rm -rf x",
    "cd <wf>/s* && rm -rf x",
    "cd <wf>/inner && rm -rf x",                          # #1109 review 6: a link on the way, even back inside
    "cd <wf>/sub/.. && rm -rf x",                         # #1109 review 1: an absolute cd written with `..`
    "cd <wf>/up/../Documents && rm -rf *",                # ... which bash 3.2 retries unfolded through `up -> ..`
    "cd <wf>/Documents && rm -rf *"])                     # a part that isn't a directory
@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_a_cd_that_isnt_a_literal_path_inside_stays_as_today(wf, command, outside):
    """A link that leads out, a variable, `~`, `..` or a glob; an allowed folder elsewhere (S4b's) stays as today too."""
    assert DELETE in _rules(command, wf, outside=outside)


@pytest.mark.parametrize("command", [
    "ln -s ~/Documents d && rm -rf d/*", "ln -s ~/Documents d && cd d && rm -rf *", "ln -s ~/Documents d; cd d; rm -rf *",
    "ln -s ~/Documents d\ncd d\nrm -rf *", "ln -s ~/Documents d && cd d && find . -delete",
    "ln -s ~/Documents d && cd d && git clean -fdx", "ln -sfn ~/Documents sub && cd sub && rm -rf *",
    "mv lnk sub2 && cd sub2 && rm -rf *", "tar xf a.tar && cd pkg && rm -rf *", "npm run build && rm -rf dist/*",
    "mkdir -p out && cd out && rm -rf x", "cd out && rm -rf x",
    "cd inner && rm -rf x",                                # a link, even one that leads back inside
    "cd ghost && rm -rf x"])                               # a folder that isn't there and no mkdir made
def test_outside_the_sandbox_a_path_the_line_may_have_changed_reads_outside(wf, command):
    assert DELETE in _rules(command, wf, outside=True)


@pytest.mark.parametrize("command", [
    "ln -s ~/Documents d && rm -rf d/*", "tar xf a.tar && cd pkg && rm -rf *", "npm run build && rm -rf dist/*"])
def test_in_the_sandbox_the_kernel_holds_it_and_it_stays_card_free(wf, command):
    assert DELETE not in _rules(command, wf, outside=False)


def test_a_link_made_by_an_unread_command_is_asked_about_anyway(wf):
    assert tp.UNREADABLE in _rules("eval \"$(printf 'ln -s ~/D d')\" && rm -rf d/*", wf, outside=True)


@pytest.mark.parametrize("command", ["npm run build && rm -rf dist", "mv ~/Documents x; rm -rf x"])
def test_a_delete_through_no_folder_with_another_command_asks_outside_the_sandbox(wf, command):
    """#1109 round 3: any other command that isn't read-only counts, through a folder or not (`mv` brings the target
    in)."""
    assert DELETE in _rules(command, wf, outside=True)
    assert DELETE not in _rules(command, wf, outside=False)


# ── #1109 max review round 1 ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", [
    "cd up/../Documents && rm -rf *",                                        # 1: relative, the folded part a file
    "for i in 1 2; do rm -rf realdir/*; rm -rf realdir; ln -s ~/Documents realdir; done",          # 2: a loop
    "{ head -c 10 /dev/zero | wc -c; rm -rf realdir/*; } & rm -rf realdir; ln -s ~/Documents realdir; wait",  # 2: &
    "rm -rf sub/* && npm run build",                                         # 2: a later command counts too
    "ln -s ~/Documents d && find d/. -delete",                               # 3: `d/.` goes through d
    "ln -s ~/Documents d && find sub d/ -delete",                            # 3: every start, not the first
    "ln -s ~/Documents ./-x && rm -rf -- -x/* sub",                          # 3: what follows `--`
    "mkdir -p '*' && rm -rf */*",                                            # 3: a glob on the way
    "ln -s ~/repo d && git -C d clean -fdx",                                 # 4: git's -C as a cd
    "git -C /somewhere/else clean -fd", "cd /somewhere/else && git clean -fd", "git --work-tree=/elsewhere clean -fd",
    "cd inner && rm -rf x"])                                                 # 6: a link on the way
def test_review_round_1_outside_the_sandbox_reads_outside(wf, command):
    assert DELETE in _rules(command, wf, outside=True)


def test_a_committed_glob_named_folder_reads_outside(wf):
    (wf / "*").mkdir()
    assert DELETE in _rules("rm -rf */*", wf, outside=True)


@pytest.mark.parametrize("command", [
    "for i in 1 2; do rm -rf realdir/*; rm -rf realdir; ln -s ~/Documents realdir; done",
    "ln -s ~/repo d && git -C d clean -fdx", "git -C /somewhere/else clean -fd", "rm -rf sub/* && npm run build"])
def test_in_the_sandbox_these_stay_card_free(wf, command):
    """S1: in the sandbox the kernel holds a delete to the writable folders, so the line's own changes don't card."""
    assert DELETE not in _rules(command, wf, outside=False)


@pytest.mark.parametrize("command", ["git -C sub clean -fd", "cd sub && git clean -fd", "git clean -fd",
                                     "git clean -fd -e /build", "git clean -fdx -- sub"])
def test_a_git_clean_inside_the_working_folder_doesnt_ask(wf, command):
    assert DELETE not in _rules(command, wf, outside=True)


@pytest.mark.parametrize("command", ["find sub /etc -delete", "rm -rf -- /etc/x"])
@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_every_find_start_and_every_target_after_dashdash_is_read(wf, command, outside):
    assert DELETE in _rules(command, wf, outside=outside)


@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_a_cd_elsewhere_keeps_the_protected_write(wf, outside):
    """#1109 review 5 (M2): a cd to a folder outside the working folder is never read relative to it."""
    assert "protected-write" in _rules("cd /Users/someone && cp evil .zshrc", wf, outside=outside)


def test_a_working_folder_with_a_space_in_its_path(tmp_path):
    """#1109 review 5 (M1): a working folder with a space reads like any other: `cd '<wf>' && rm -rf x` doesn't ask."""
    folder = Path(os.path.realpath(tmp_path)) / "My Project"
    (folder / "sub").mkdir(parents=True)
    assert DELETE not in set(tp.ask_rules(f"cd '{folder}' && rm -rf x", cwd=folder, outside=False))
    assert DELETE not in set(tp.ask_rules(f"cd '{folder}/sub' && rm -rf x", cwd=folder, outside=False))
    assert DELETE not in set(tp.ask_rules("cd sub && rm -rf x", cwd=folder, outside=True))


# ── #1109 max review round 2 → round 3: fail closed outside the sandbox ────────────────────────────────────────────

@pytest.fixture
def link_to_wf(wf) -> Path:
    """A link elsewhere that leads to the working folder."""
    link = wf.parent / "to-wf"
    link.symlink_to(wf)
    return link


@pytest.mark.parametrize("command", [
    "mv <wf> <wf>.bak && ln -s ~/Documents <wf> && cd <wf> && rm -rf *",               # 1: the wf re-pointed
    "mv <wf> <wf>.bak && ln -s ~/Documents <wf> && git -C <wf> clean -fdx",
    "ln -sfn ~/Documents <link> && cd <link> && rm -rf *",                            # 1: a link to the wf re-pointed
    "cd <link> && rm -rf *",
    "git -C <wf> clean -fdx",
    "rm -rf Pics2; cd <wf> && cd up/../Pics2 && rm -rf *",                            # 2: a relative `..` in a cd
    "cd up/../Pics2 && rm -rf *",
    "pushd sub/../sub && rm -rf *",
    "cd up/../Pictures && rm -rf *; mkdir Pictures",                                  # 3: a mkdir after the delete
    "cd sub && rm -rf *; mkdir d",
    "mkdir -p sub/d && rm -rf sub/d/*",                                               # 3: a mkdir is no exemption
    "rm -rf sub/d; rm -rf sub/*",                                                     # nor another deleter
])
def test_review_round_2_outside_the_sandbox_reads_outside(wf, link_to_wf, command):
    assert DELETE in _rules(command.replace("<link>", str(link_to_wf)), wf, outside=True)


@pytest.mark.parametrize("command", [
    "cd <link> && rm -rf *", "cd <wf> && rm -rf x", "cd sub && rm -rf *; mkdir d", "rm -rf sub/d; rm -rf sub/*"])
def test_in_the_sandbox_round_2_stays(wf, link_to_wf, command):
    """S1: in the sandbox the kernel is the boundary; round 2's reading (an absolute cd reads inside) stays."""
    assert DELETE not in _rules(command.replace("<link>", str(link_to_wf)), wf, outside=False)


@pytest.mark.parametrize("command", [
    "find . '/etc' -delete", "find sub \"$HOME/x\" -delete", "find . sub '../x' -delete"])  # every start, quoted too
@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_every_find_start_is_read_in_both_paths(wf, command, outside):
    assert DELETE in _rules(command, wf, outside=outside)


@pytest.mark.parametrize("command", [
    "git clean -fd ../x", "git clean -fd :/", "git clean -fdx -- ../x", "git clean -fd /tmp/x", "git clean -fd ':!x' :/",
    "cd sub && git clean -fd ../../x"])
def test_a_git_clean_pathspec_that_may_reach_past_the_working_folder_reads_outside(wf, command):
    assert DELETE in _rules(command, wf, outside=True)


@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_git_work_tree_set_on_the_line_is_not_read(wf, outside):
    """GIT_WORK_TREE moves where a clean deletes, as `--work-tree` does: a line that sets it is one Arslan can't read."""
    assert tp.UNREADABLE in _rules("GIT_WORK_TREE=/elsewhere git clean -fdx", wf, outside=outside)


def test_a_relative_dotdot_in_a_cd_asks_even_when_its_folded_path_is_a_real_folder(wf):
    """Round 2 item 2: bash folds `up/../Pics2` to `Pics2`, but retries it through `up -> ..` once `Pics2` is gone (an
    earlier `rm` in the line, a loop, another process). Outside the sandbox any `..` in a cd word asks."""
    (wf / "Pics2").mkdir()
    for command in ("cd up/../Pics2 && rm -rf *", "cd sub/../Pics2 && rm -rf x", "pushd up/../Pics2 && rm -rf *"):
        assert DELETE in _rules(command, wf, outside=True), command


@pytest.mark.parametrize("home_at", [".", "sub"], ids=["the working folder is home", "it holds home"])
def test_a_working_folder_that_is_home_or_holds_it_reads_no_absolute_cd_as_inside(wf, monkeypatch, home_at):
    """The audit (S1): there the sandbox may write all of home and a delete is permanent, so `delete-outside` keeps
    asking in the sandbox too; the absolute-cd reading never reaches it."""
    monkeypatch.setenv("HOME", str(wf / home_at))
    for command in ("cd <wf> && rm -rf x", "cd <wf>/sub && rm -rf x", "cd '<wf>' && rm -rf x"):
        assert DELETE in _rules(command, wf, outside=False), command


# ── the gate (`command_gate.check`), with the real card: where it runs is S1-R1's, and an allowed delete's Trash ──

@pytest.fixture
def gate(monkeypatch, wf):
    """Ask for risky commands, the sandbox on, the working folder `wf`; `grant(True)` stores this conversation's grant
    to leave the sandbox. Returns (check, shown): the gate's answer and each card it would show (answered no)."""
    from server.orchestrator import command_gate, untrusted
    from server.orchestrator.turn_state import ToolTurn
    from server.services import command_confirm, command_sandbox, permissions, settings_service
    state = {"grant": None}

    async def answer(value):
        return value

    async def for_run(db):
        return wf
    monkeypatch.setattr(command_gate, "_sandbox_enabled", lambda: answer(True))
    monkeypatch.setattr(command_gate, "_asks_for_everything", lambda: answer(False))
    monkeypatch.setattr(command_gate, "_outside_grant", lambda conversation_id, command: answer(state["grant"]))
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(settings_service, "default_permission_mode", lambda db: answer("ask_risky"))
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", for_run)
    shown: list = []

    async def decide(request, context):
        shown.append(dict(request.frame))
        return permissions.Decision(False, "user", "once")
    monkeypatch.setattr(permissions, "decide", decide)

    async def check(command: str, *, granted: bool = False, **args):
        state["grant"] = object() if granted else None
        turn = untrusted.track_turn()
        try:
            return await command_gate.check("run_command", {"command": command.replace("<wf>", str(wf)), **args}, ToolTurn(
                resolve_tools=None, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
                confirm_command=command_confirm.Confirmations("c1").command, conversation_id="c1"))
        finally:
            untrusted.end_turn(turn)
    return check, shown


@pytest.mark.parametrize("command", [
    "cd <wf> && rm -rf x", "cd <wf>/sub && rm -rf x", "mkdir -p new && cd new && rm -rf x"])
async def test_execs_false_cards_run_in_the_sandbox_with_no_card(gate, command):
    """The audit's positive side (Exec's four false cards): in the sandbox, not let out, these run with no card."""
    from server.orchestrator import command_gate
    check, shown = gate
    plan = await check(command)
    assert isinstance(plan, command_gate.CommandPlan) and plan.confined and not plan.run_outside, plan
    assert shown == []


async def test_under_the_outside_grant_a_build_and_a_delete_asks_every_time(gate):
    """The cost (the audit): with the conversation's grant to leave the sandbox, `npm run build && rm -rf dist` asks
    `delete-outside` each time. That card says the delete is permanent: the Trash takes only a line that is one plain
    `rm` (`delete_to_trash.plan`)."""
    check, shown = gate
    for _ in range(2):
        result = await check("npm run build && rm -rf dist", granted=True)
        assert isinstance(result, dict) and result["ok"] is False, result
    assert len(shown) == 2 and all(DELETE in frame["rules"] for frame in shown)
    assert {frame.get("delete_mode") for frame in shown} == {"permanent"}


async def test_an_allowed_delete_the_outside_reading_asks_for_says_it_is_permanent(gate):
    """#1109 round 3: the gate reads `deletes_outside` where the command runs, as its card's rules are. A delete
    through a link inside the working folder (back inside) asks only outside the sandbox; its card says the delete is
    permanent (v0.1.66: nothing goes to the Trash; it was read in the sandbox's reading before, with no delete mode)."""
    check, shown = gate
    result = await check("rm -rf inner/x", granted=True)
    assert isinstance(result, dict) and result["ok"] is False, result
    await check("rm -rf inner/x", outside_sandbox=True, why="stand-in")      # the card that leaves the sandbox too
    assert len(shown) == 2 and all(frame.get("delete_mode") == "permanent" for frame in shown), shown
    assert DELETE in shown[0]["rules"]


async def test_the_sandbox_switched_off_reads_outside(gate, monkeypatch):
    """S1-R1's definition, reused: the sandbox off (or seatbelt unable to start) is outside, so `cd <wf> && rm -rf x`
    asks there."""
    from server.orchestrator import command_gate
    from server.services import command_sandbox
    check, shown = gate

    async def off():
        return False
    monkeypatch.setattr(command_gate, "_sandbox_enabled", off)
    await check("cd <wf> && rm -rf x")
    monkeypatch.setattr(command_gate, "_sandbox_enabled", lambda: _true())
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    await check("cd <wf> && rm -rf x")
    assert len(shown) == 2 and all(DELETE in frame["rules"] for frame in shown), shown


async def _true():
    return True


@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_every_find_start_is_read_not_only_the_first(wf, outside):
    """M18 (the round-2 reviewer's surviving mutant): `out` is a link leading outside the working folder. Read from
    its first start only, this find loses its card in the sandbox."""
    assert DELETE in _rules("find realdir out/ -delete", wf, outside=outside)
