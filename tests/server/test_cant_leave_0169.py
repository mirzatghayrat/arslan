"""v0.1.69 (W7 6.3): no card, and no offer of one, where leaving the sandbox can't help.

The one case known before a card: a program file with the setuid or setgid bit, which macOS starts under neither
profile. Each has its look-alike, where leaving helps or can't be told to be useless, and the way out stays."""
from __future__ import annotations

import os
import re
import stat
import sys

import pytest

from server.orchestrator import recovery_hints
from server.services import command_sandbox, terminal_exec
from tests.server.test_running_now_0169 import SAID
from tests.server.test_s1r1_go_and_routers import _check, gate  # noqa: F401 — the fixture

only_macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS with seatbelt only")
OFFER = "run it again with outside_sandbox: true"
NO_USE = "outside the sandbox wouldn't help"


@pytest.fixture
def programs(tmp_path, monkeypatch):
    """`ps`, `top` and `quota` with the bit and `tool` and `grep` without, none of them this user's to change."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for name in ("ps", "top", "quota", "tool", "grep", "sort", "head", "pgrep"):
        (folder / name).write_text("#!/bin/sh\n")
        (folder / name).chmod(0o555 if name in ("tool", "grep", "sort", "head", "pgrep") else 0o4555)
    monkeypatch.setattr(command_sandbox, "path_so_far", lambda: str(folder))
    return folder


def _explained(tmp_path, *, stderr: str = "", stdout: str = "", exit_code: int = 126, mode: str = "workspace", **kw) -> dict:
    result = {"ok": False, "exit_code": exit_code, "sandbox": mode, "stdout": stdout, "stderr": stderr,
              "error": f"exit code {exit_code}"}
    return terminal_exec.explain(result, cwd=tmp_path, closed=[], mode=mode, timed_out=False, command="x", **kw)


# ── after it failed: the offer ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("said", [text for text, name in SAID if name not in ("pgrep", "node")],
                         ids=[name for _, name in SAID if name not in ("pgrep", "node")])
@pytest.mark.parametrize("read_only", [False, True])
def test_a_refused_setuid_program_gets_no_offer_and_is_told_why_in_one_line(tmp_path, programs, said, read_only):
    said = said.replace("/usr/bin/", f"{programs}/").replace("/bin/ps", f"{programs}/ps")
    result = _explained(tmp_path, stderr=said + "\n", read_only=read_only)
    assert NO_USE in result["note"] and "outside_sandbox" not in result["note"] and "\n" not in result["note"]
    assert re.search(r"macOS starts (ps|top|quota) for .* so running \1 outside the sandbox", result["note"])
    assert 'action "running"' in result["note"] and result["sandbox_denied"] is True
    assert recovery_hints.hint_for("run_command", result) is None       # it was no location


def test_on_stdout_only_where_the_shell_says_it_couldnt_start_it(tmp_path, programs):
    line = f"/bin/bash: {programs}/quota: Operation not permitted\n"
    assert NO_USE in _explained(tmp_path, stdout=line, exit_code=126)["note"]          # 2>&1
    assert OFFER in _explained(tmp_path, stdout=line, exit_code=1)["note"]             # a log that quotes it


def test_outside_it_is_told_the_same_and_not_that_files_are_closed(tmp_path, programs):
    result = _explained(tmp_path, stderr=f"/bin/bash: {programs}/quota: Operation not permitted\n", mode="outside")
    assert NO_USE in result["note"] and "Arslan's own data" not in result["note"]
    other = _explained(tmp_path, stderr=f"/bin/bash: {programs}/tool: Operation not permitted\n", mode="outside")
    assert "Arslan's own data" in other["note"] and NO_USE not in other["note"]


LOOK_ALIKES = {
    "the same name without the bit": "/bin/bash: {bin}/tool: Operation not permitted",
    "a write outside the folder": "cp: /Users/x/Shared/ps: Operation not permitted",
    "a file of that name opened": "PermissionError: [Errno 1] Operation not permitted: 'ps'",
    "a write refused beside it": "/bin/bash: {bin}/ps: Operation not permitted\ntouch: /Users/x/a: Operation not permitted",
    "another program refused beside it": "/bin/bash: {bin}/ps: Operation not permitted\n/bin/bash: {bin}/tool: Operation not permitted",
    "no network beside it": "/bin/bash: {bin}/ps: Operation not permitted\ncurl: (6) Could not resolve host: example.com",
    "a macOS service beside it": "/bin/bash: {bin}/ps: Operation not permitted\nError: DiskArbitration not available",
    "the process list beside it": "/bin/bash: {bin}/ps: Operation not permitted\npkill: Cannot get process list",
    "a program that isn't there": "/bin/bash: {bin}/gone: Operation not permitted",
    "a path from the work folder": "/bin/bash: bin/ps: Operation not permitted",
}


@pytest.mark.parametrize("name", list(LOOK_ALIKES))
def test_a_look_alike_keeps_the_offer(tmp_path, programs, monkeypatch, name):
    monkeypatch.chdir(tmp_path)             # where `bin/ps` is one of them: the server's folder isn't the command's
    note = _explained(tmp_path, stderr=LOOK_ALIKES[name].format(bin=programs) + "\n", exit_code=1)["note"]
    assert OFFER in note and NO_USE not in note


GUARDS = {
    "a certificate that couldn't be checked":
        "curl: (60) SSL certificate problem: unable to get local issuer certificate",
    "a site the proxy refused": "curl: (56) CONNECT tunnel failed, response 403",
    "a here-document that couldn't be written": "/bin/bash: line 1: cannot create temp file for here-document: No space left on device",
}


@pytest.mark.parametrize("name", list(GUARDS))
def test_another_refusal_beside_it_is_not_said_to_be_the_program(programs, name):
    """Each has a way out of its own, in the note or outside the sandbox."""
    refused = f"/bin/bash: {programs}/ps: Operation not permitted\n"
    result = {"ok": False, "exit_code": 1, "sandbox": "workspace", "stdout": "", "stderr": refused, "error": "exit code 1"}
    assert command_sandbox.only_cant_start(result) == "ps"
    beside = {**result, "stderr": refused + GUARDS[name] + "\n"}
    seen = [check.__name__ for check in (command_sandbox.trust_check_failed, command_sandbox.proxy_refused,
                                         command_sandbox.heredoc_refused) if check(beside)]
    assert len(seen) == 1 and command_sandbox.only_cant_start(beside) is None


def test_a_program_this_user_may_write_keeps_the_offer(tmp_path, programs):
    """The shell prints the same line for a redirection onto the file, which leaving allows."""
    if os.geteuid() == 0:
        pytest.skip("root may write any file")
    (programs / "quota").chmod(0o4755)
    assert OFFER in _explained(tmp_path, stderr=f"/bin/bash: {programs}/quota: Operation not permitted\n")["note"]


# ── before: the card ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", ["ps aux", "ps aux | grep -v grep | sort -k3 | head -5", "ps aux 2>&1 | head -5",
                                     "cd /tmp && ps", "top -l 1; quota", "quota",
                                     "/bin/ps aux 2>/dev/null | grep -c '[n]ode'", "ps aux | sort -nrk 3,3 | tail -n +2 | wc -l",
                                     "ps aux | sort -k 3nr -k2,2 | head -c 500 | uniq -c", "ps aux | sort -rn | tail -n 5"])
async def test_asking_to_leave_for_it_shows_no_card(gate, programs, command):  # noqa: F811
    cards = []
    refused = await _check(command, cards, outside_sandbox=True, why="to see what runs")
    assert cards == [] and refused["ok"] is False and refused["executed"] is False and NO_USE in refused["error"]
    assert ('action "running"' in refused.get("note", "")) is (command != "quota")


@pytest.mark.parametrize("command", [
    "tool aux",                                 # the same without the bit
    "ps aux > /Users/x/list.txt",               # a file it writes
    "ps aux; tool", "ps aux | tool",            # another program
    "ps aux; grep a ~/.ssh/config", "ps aux | grep a < ~/.ssh/config", "ps aux; grep a \"$HOME/x\"",     # a file it reads
    "cd ../other && ps aux; cat notes.txt", "ps aux; sed -i '' s,abc,xyz, notes.txt", "ps aux | sort -o list.txt",
    "ps aux; sort -o out in", "ps aux | grep -f names.txt", "ps aux | grep node notes.txt", "ps aux; grep -rn node",
    "ps aux; head -n 5 notes.txt", "ps aux; grep node *", "ps aux; tail -f log", "ps aux; wc -l notes.txt",
    "ps aux; uniq 1 2", "ps aux; cat 2024", "ps aux; sort 5", "ps aux; sort -n 5", "ps aux; tail 3",         # numbers that name
    "ps aux; head -n 5 6", "ps aux; uniq -c 1", "ps aux; wc -c 5", "ps aux | sort -no5", "ps aux; cat -n 5",          # files
    "ps aux; cut -d: -f1 names", "ps aux; uniq in out", "ps aux; grep *", "ps aux; grep $X", "ps aux | sort -olist",
    "ps aux | sed 'w list.txt'",                # by its name alone
    "ps -p $(pgrep node)",                      # one that works outside
    "ps aux | awk '{print $2}'", "./ps", "echo ps", "grep ps notes.txt", "gone aux"])                    # can't be told
async def test_anything_less_sure_keeps_its_card(gate, programs, command):  # noqa: F811
    cards = []
    await _check(command, cards, outside_sandbox=True, why="to see what runs")
    assert len(cards) == 1 and cards[0]["sandbox"] == "outside"


#: What a run of each inside prints, and the gate's answer to the same with outside_sandbox: it may never refuse what the
#: note offered.
AGREE = {"cd {other} && ps aux; sed -i '' s,abc,xyz, notes.txt": "sed: notes.txt: Operation not permitted",
         "cd {other} && ps aux": "/bin/bash: line 0: cd: {other}: Operation not permitted",
         "ps aux | head -3": "/bin/bash: /dev/zz: Operation not permitted", "ps aux; tool": "tool: x: Operation not permitted",
         "tool": "tool: x: Operation not permitted", "quota": ""}


@pytest.mark.parametrize("command", list(AGREE))
@pytest.mark.parametrize("starts", [True, False], ids=["with the program's line", "without"])
async def test_the_note_and_the_gate_never_contradict_each_other(gate, programs, tmp_path, command, starts):  # noqa: F811
    said = (f"/bin/bash: {programs}/ps: Operation not permitted\n" if starts else "") + AGREE[command].format(other=tmp_path)
    result = {"ok": False, "exit_code": 1, "sandbox": "workspace", "stdout": "", "stderr": said, "error": "exit code 1"}
    note = terminal_exec.explain(result, cwd=tmp_path, closed=[], mode="workspace", timed_out=False,
                                 command=command.format(other=tmp_path)).get("note") or ""
    cards = []
    answer = await _check(command.format(other=tmp_path), cards, outside_sandbox=True, why="another folder")
    if OFFER in note:
        assert len(cards) == 1, answer
    if not cards:
        assert OFFER not in note and (NO_USE in note or not said)


@pytest.mark.macos
@only_macos
@pytest.mark.parametrize("command", ["cd {other} && ps aux; sed -i '' s,abc,xyz, notes.txt",
                                     "cd {other} && ps aux; sort -o notes.txt notes.txt"])
async def test_a_file_that_leaving_lets_it_change_keeps_the_offer_and_the_card(tmp_path, command):
    ws, other = tmp_path / "ws", tmp_path / "other"
    ws.mkdir()
    other.mkdir()
    (other / "notes.txt").write_text("xyz\nabc\n")
    command = command.format(other=other)
    inside = await terminal_exec.run(command, cwd=ws, timeout_s=20, sandbox=True, offline=True)
    assert (other / "notes.txt").read_text() == "xyz\nabc\n" and OFFER in inside["note"], inside
    assert command_sandbox.cant_work_outside(command) is None
    await terminal_exec.run(command, cwd=ws, timeout_s=20)
    assert (other / "notes.txt").read_text() != "xyz\nabc\n"


async def test_the_refusal_names_process_only_where_the_model_can_use_it(gate, programs):  # noqa: F811
    token = terminal_exec.PROCESS_USABLE.set(False)
    try:
        refused = await _check("ps aux", [], outside_sandbox=True, why="to see what runs")
    finally:
        terminal_exec.PROCESS_USABLE.reset(token)
    assert NO_USE in refused["error"] and "note" not in refused


async def test_where_no_profile_can_start_the_card_stays(gate, programs):  # noqa: F811
    """There the command runs with no wrapper, and ps works."""
    gate.setattr(command_sandbox, "available", lambda: False)
    cards = []
    await _check("ps aux", cards, outside_sandbox=True, why="to see what runs")
    assert len(cards) == 1


# ── the kernel ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@only_macos
@pytest.mark.parametrize("command", ["ps -p 1", "top -l 1 -n 0", "crontab -l", "quota", "/usr/bin/write"])
async def test_macos_starts_it_under_no_profile(tmp_path, command):
    """The fact the notice rests on: sandboxed, and outside online and offline."""
    program = command_sandbox.shutil.which(command.split()[0])
    assert os.stat(program).st_mode & (stat.S_ISUID | stat.S_ISGID)
    for where in ({"sandbox": True, "offline": True}, {}, {"offline": True}):
        result = await terminal_exec.run(command, cwd=tmp_path, timeout_s=20, **where)
        assert result["exit_code"] == 126 and NO_USE in result["note"], result
        assert "outside_sandbox" not in result["note"]


@pytest.mark.macos
@only_macos
async def test_one_refused_inside_and_started_outside_keeps_its_offer(tmp_path):
    """mdfind: the same words from the shell, no such bit, and it runs outside."""
    command = "mdfind -count kMDItemFSName=zz-none"
    inside = await terminal_exec.run(command, cwd=tmp_path, timeout_s=20, sandbox=True, offline=True)
    assert "mdfind: Operation not permitted" in inside["stderr"] and NO_USE not in inside["note"] and OFFER in inside["note"]
    outside = await terminal_exec.run(command, cwd=tmp_path, timeout_s=20)
    assert "not permitted" not in outside["stderr"] and outside["exit_code"] != 126
