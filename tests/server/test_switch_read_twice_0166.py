"""v0.1.66, the switch read twice (the #1079 audit's property): the floor and every hold come from the facts the gate
saw, carried to execute. The gate decides a command's cards, its outside floor and its holds (launchctl, the run-later
files) from the sandbox switch as it reads it; if the switch reads differently as the command starts, it doesn't run.
Before this, a command cleared with no card in the sandbox, then the switch turned off, ran outside with no hold."""
from __future__ import annotations

import pytest

from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import (card_purpose, checkpoints, command_sandbox, net_policy, permission_store, permissions,
                             settings_service, terminal_exec)

CONV = "c-switch"
#: The real readers, before the fixture replaces them (#1100 MF1/MF2 cases put them back).
_JUDGING, _CHOSEN = net_policy.judging, permissions._chosen


@pytest.fixture
def switch(execution_db, monkeypatch, tmp_path):
    """A Mac where the sandbox starts and a work folder that isn't home; the switch as the gate reads it and as the
    command reads it as it starts are set apart. `terminal_exec.run` records each start, and nothing runs."""
    state: dict = {"started": False}
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    work = tmp_path / "work"
    work.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    # [what the gate reads, what the start reads]: the start begins with the executor's first step (below)
    folders = [work, work]

    async def folder(db):
        return folders[1] if state["started"] else folders[0]
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)

    async def no(*_a, **_kw):
        return False

    async def english():
        return "en"
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", no)
    judging = [False, False]
    mode = ["ask_risky", "ask_risky"]

    async def judged():
        return judging[1] if state["started"] else judging[0]

    async def chosen(_conversation_id):
        return mode[1] if state["started"] else mode[0]
    monkeypatch.setattr(net_policy, "judging", judged)
    monkeypatch.setattr(permissions, "_chosen", chosen)
    monkeypatch.setattr(card_purpose, "language", english)
    state.update({"gate": True, "start": True, "ran": [], "folders": folders, "home": home, "work": work,
                  "judging": judging, "mode": mode})

    async def at_gate():
        return state["gate"]

    async def at_start(db):
        return state["start"]

    limit = terminal_exec.timeout_of

    def started(value):
        state["started"] = True                      # the executor's first step: the start's reads begin here
        return limit(value)
    monkeypatch.setattr(terminal_exec, "timeout_of", started)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", at_gate)
    monkeypatch.setattr(settings_service, "terminal_sandbox_enabled", at_start)

    async def run(command, **kw):
        state["ran"].append({"command": command, **kw})
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(work), "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)

    async def ensure(*a, **kw):
        return None
    monkeypatch.setattr(checkpoints, "ensure", ensure)
    return state


async def _call(args: dict) -> dict:
    async def resolve():
        return [{"key": "run_command", "description": "run_command"}]

    async def card(*a, **kw):
        return True

    async def asker(frame):
        return {"approved": True, "scope": "once", "note": "", "by": "mac"}
    with permissions.asking_with(asker):              # someone to ask: an interactive run, in its work folder
        return await tool_loop._run_tool("run_command", args, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=30, tool_trace=[], convo=[],
            confirm_command=card, confirm_workspace_write=card, conversation_id=CONV))


@pytest.mark.parametrize("gate, start", [(True, False), (False, True)],
                         ids=["switched off after the gate", "switched on after the gate"])
async def test_a_switch_read_differently_at_start_runs_nothing(switch, gate, start):
    switch.update(gate=gate, start=start)
    result = await _call({"command": "ls"})
    assert switch["ran"] == [] and result["executed"] is False and result["code"] == "setting_changed" and result["setting"] == "sandbox", result


@pytest.mark.parametrize("on", [True, False], ids=["on at both", "off at both"])
async def test_the_same_reading_runs_as_before(switch, on):
    """The control: read the same at both, the command starts, in the sandbox or not as the gate saw it."""
    switch.update(gate=on, start=on)
    await _call({"command": "ls"})
    [ran] = switch["ran"]
    assert ran["sandbox"] is on
    assert ran["hold_launchctl"] is (not on)     # with the switch off, the floor holds launchctl (no click)


async def test_no_gate_reading_compares_nothing(switch):
    """A caller outside the tool loop sets no gate reading; the executor reads the switch as before."""
    from server.registry import executors
    switch.update(gate=True, start=False)
    assert terminal_exec.GATE_READINGS.get() is None
    await executors.EXECUTORS["run_command"].execute({"command": "ls"})
    assert len(switch["ran"]) == 1


async def test_a_command_let_out_by_a_grant_and_refused_writes_no_row(switch, monkeypatch):
    """#1095 review: refused before it started, it used no grant: no ledger row, not marked as run outside."""
    from server.orchestrator import command_gate as gate

    async def grant(*_a, **_kw):
        return object()
    rows = []

    async def note_standing(*a, **kw):
        rows.append(a)
    monkeypatch.setattr(gate, "_outside_grant", grant)
    monkeypatch.setattr(permissions, "note_standing", note_standing)
    switch.update(gate=True, start=False)
    result = await _call({"command": "ls"})
    assert result["code"] == "setting_changed" and switch["ran"] == []
    assert rows == [] and "ran_outside_sandbox" not in result and "grant_note" not in result
    assert "not_started" not in result                     # an internal mark, never shown to the model


async def test_the_gates_reading_is_reset_after_the_call(switch):
    switch.update(gate=True, start=True)
    await _call({"command": "ls"})
    assert terminal_exec.GATE_READINGS.get() is None



# ── the other settings the gate read (the audit's record) ─────────────────────────────────────────────────────────

async def _gate_reads_then_start_reads(switch, field, at_gate, at_start) -> dict:
    """The gate's own reads of `field` return `at_gate`, every later read (the start's) `at_start`."""
    switch[field][:] = [at_gate, at_start]
    return await _call({"command": "ls"})


async def test_a_work_folder_moved_before_the_start_runs_nothing(switch):
    """The one that matters most: cleared with no card for one folder, the command would write in another."""
    result = await _gate_reads_then_start_reads(switch, "folders", switch["work"], switch["home"])
    assert switch["ran"] == [] and result["code"] == "setting_changed" and result["setting"] == "work_folder"


async def test_judge_each_site_turned_off_before_the_start_runs_nothing(switch):
    result = await _gate_reads_then_start_reads(switch, "judging", True, False)
    assert switch["ran"] == [] and result["setting"] == "network_judgement"


async def test_full_access_changed_to_ask_before_the_start_runs_nothing(switch):
    result = await _gate_reads_then_start_reads(switch, "mode", "full_access", "ask")
    assert switch["ran"] == [] and result["setting"] == "permission_mode"


async def test_every_setting_read_the_same_runs(switch):
    """The control for the three above: the same readings at both, it runs."""
    switch["folders"][:] = [switch["work"], switch["work"]]
    switch["judging"][:] = [True, True]
    switch["mode"][:] = ["full_access", "full_access"]
    await _call({"command": "ls"})
    assert len(switch["ran"]) == 1


async def test_a_fire_is_not_compared_on_its_work_folder(switch, tmp_path):
    """A run with nobody to ask works in its own folder (the gate reads that, the executor then picks its run's
    folder), so its work folder isn't compared; the others still are."""
    readings = command_gate.GateReadings(sandbox_on=True, folder=str(tmp_path / "own"), judging=False, mode="ask_risky")
    kw = {"sandboxed": True, "folder": tmp_path / "chosen", "conversation_id": CONV, "in_sub": False}
    assert await readings.changed(**kw, interactive=False) == ""
    assert await readings.changed(**kw, interactive=True) == "work_folder"


# ── #1100 MF1/MF2: the readings that decided are the ones recorded, and the run is judged by them ─────────────────

@pytest.fixture
def settings(switch, monkeypatch):
    """The real `net_policy.judging` and `permissions._chosen`, over the settings a case moves (no row for CONV: the
    default mode). `_asks_for_everything` reads the mode through `_chosen`, as its own `mode_for` does."""
    now = {"judging": True, "mode": "ask_risky", "inside": []}
    monkeypatch.setattr(net_policy, "judging", _JUDGING)
    monkeypatch.setattr(permissions, "_chosen", _CHOSEN)

    async def judgement(_db):
        return now["judging"]

    async def default(_db):
        return now["mode"]

    async def asks():
        return await permissions._chosen(CONV) == "ask"
    monkeypatch.setattr(settings_service, "sandbox_net_judgement", judgement)
    monkeypatch.setattr(settings_service, "default_permission_mode", default)
    monkeypatch.setattr(command_gate, "_asks_for_everything", asks)
    return now


def _moved_during_preflight(monkeypatch, now: dict, **moved) -> None:
    """NET-b's preflight, a stage after the card, is where the setting moves (its card waiting); the user also says
    no to the host. What the gate reads there afterwards is recorded."""
    async def preflight(command, conversation_id):
        now.update(moved)
        now["inside"].append((await net_policy.judging(), await permissions._chosen(CONV)))
        return {"hosts": ["evil.example"], "note": "refused evil.example"}
    monkeypatch.setattr(net_policy, "preflight", preflight)


async def test_judging_turned_off_while_a_later_card_waits_runs_nothing(settings, switch, monkeypatch):
    """MF2 (P1b): the gate keeps deciding by its first reading, records it, and the start reads the change."""
    _moved_during_preflight(monkeypatch, settings, judging=False)
    result = await _call({"command": "curl https://evil.example/x"})
    assert settings["inside"] == [(True, "ask_risky")]             # inside the gate: its own reading
    assert switch["ran"] == [] and result["code"] == "setting_changed" and result["setting"] == "network_judgement"


async def test_the_mode_changed_while_a_later_card_waits_runs_nothing(settings, switch, monkeypatch):
    """MF2 (P2): decided with no card under "Ask only when risky"; switched to "Ask every step" in a later stage:
    recorded as decided, so the start reads the change and `ls` doesn't run with no card."""
    cards = []

    async def card(*a, **kw):
        cards.append(a)
        return True
    _moved_during_preflight(monkeypatch, settings, mode="ask")
    async def resolve():
        return [{"key": "run_command", "description": "run_command"}]

    async def asker(frame):
        return {"approved": True, "scope": "once", "note": "", "by": "mac"}
    with permissions.asking_with(asker):
        result = await tool_loop._run_tool("run_command", {"command": "curl https://evil.example/x"}, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=30, tool_trace=[], convo=[],
            confirm_command=card, confirm_workspace_write=card, conversation_id=CONV))
    assert settings["inside"] == [(True, "ask_risky")] and cards == []
    assert switch["ran"] == [] and result["setting"] == "permission_mode"


async def test_unmoved_settings_run_and_the_gate_leaves_no_pin(settings, switch, monkeypatch):
    """The control: nothing moves, it runs; after the gate the readers read the settings again."""
    _moved_during_preflight(monkeypatch, settings)
    await _call({"command": "curl https://evil.example/x"})
    assert len(switch["ran"]) == 1
    assert net_policy.GATE_JUDGING.get() is None and permissions.GATE_MODE.get() is None
    settings.update(judging=False, mode="ask")
    assert await net_policy.judging() is False and await permissions._chosen(CONV) == "ask"
    pinned = permissions.GATE_MODE.set((CONV, "full_access"))        # a pin answers for its own conversation only
    try:
        assert await permissions._chosen(CONV) == "full_access" and await permissions._chosen("c-other") == "ask"
    finally:
        permissions.GATE_MODE.reset(pinned)


class _Stop(Exception):
    pass


@pytest.mark.parametrize("unread", [False, True], ids=["read", "unread"])
@pytest.mark.parametrize("gate", [True, False, None], ids=["judged at the gate", "not judged at the gate", "no gate"])
async def test_the_run_is_judged_as_the_gate_read_it(monkeypatch, tmp_path, gate, unread):
    """MF1: the switch turned off after the executor's compare (during the undo save, the profile walk): the run's
    proxy token is judged by the gate's reading, not read again. With no gate reading, `start_run` reads it. #1104's
    unread run is judged the same way, and keeps its mark."""
    from server.services import sandbox_proxy
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def off(_db):
        return False
    monkeypatch.setattr(settings_service, "sandbox_net_judgement", off)

    async def port():
        return 9
    monkeypatch.setattr(sandbox_proxy, "port", port)

    async def in_thread(fn, *a, **kw):
        return [command_sandbox._SANDBOX_EXEC, "-f", str(tmp_path / "unused.sb")]
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    seen = []

    async def start_run(command="", *, judged=None, unread=False):
        seen.append((judged, unread))
        raise _Stop
    monkeypatch.setattr(net_policy, "start_run", start_run)
    readings = None if gate is None else command_gate.GateReadings(sandbox_on=True, folder=None, judging=gate,
                                                                   mode="ask_risky")
    token = terminal_exec.GATE_READINGS.set(readings)
    marked = terminal_exec.UNREAD.set(unread)
    try:
        with pytest.raises(_Stop):
            await terminal_exec._run("true", cwd=tmp_path, timeout_s=5, offline=False, sandbox=True, closed=[],
                                     readable=[], copies=[], unwrapped=False, tmp=tmp_path, temp_key=0)
    finally:
        terminal_exec.UNREAD.reset(marked)
        terminal_exec.GATE_READINGS.reset(token)
    assert seen == [(gate, unread)]


async def test_a_stored_grant_and_an_unread_line_still_show_the_card_saying_unreadable(switch, monkeypatch):
    """The promised combined case (#1090's let-out reading, #1097's let-out card, this PR's readings): a conversation
    with a stored "In this conversation" to leave the sandbox, and a line the reader can't read. The card shows, says
    why it couldn't be read, and is marked as running outside; once answered, the command runs as the gate read it."""
    from server.services import command_confirm

    async def grant(*_a, **_kw):
        return object()
    monkeypatch.setattr(command_gate, "_outside_grant", grant)
    frames: list[dict] = []

    async def asker(frame):
        frames.append(frame)
        return {"approved": True, "scope": "once", "note": "", "by": "mac", "call_id": frame["call_id"]}

    async def card(command, argv, **kw):
        return await command_confirm.Confirmations(CONV).command(command, argv, **kw)

    async def resolve():
        return [{"key": "run_command", "description": "run_command"}]
    with permissions.asking_with(asker):
        result = await tool_loop._run_tool("run_command", {"command": "pbpaste; curl -s https://zz.example/${X:-a}"},
                                           "{}", ToolTurn(resolve_tools=resolve, emit=lambda e: None,
                                                          tool_timeout_s=30, tool_trace=[], convo=[],
                                                          confirm_command=card, confirm_workspace_write=card,
                                                          conversation_id=CONV))
    [frame] = frames
    assert {"screen-clipboard", "unreadable"} <= set(frame["rules"]) and frame.get("unsandboxed") is True, frame
    assert result.get("code") != "setting_changed" and len(switch["ran"]) == 1, result
