import pytest
from server.orchestrator import tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.orchestrator import command_gate


async def _resolve():
    return [{"key": "run_command", "description": "shell"}]


@pytest.mark.asyncio
async def test_run_command_refused_without_confirm_cb(monkeypatch):
    calls = []

    class _Stub:
        async def execute(self, args):
            calls.append(args)
            return {"ok": True, "summary": "ran"}

    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", _Stub())

    async def _yes():
        return True
    # 0.1.48: under the default policy a harmless command runs without a card, so
    # pin "ask for every command" — this test is about the missing callback.
    monkeypatch.setattr(command_gate, "_asks_for_everything", _yes)
    trace, convo = [], []
    r = await tool_loop._run_tool(
        "run_command", {"command": "git", "argv": ["status"]}, "{}",
        ToolTurn(resolve_tools=_resolve, emit=lambda e: None, tool_timeout_s=5,
                 tool_trace=trace, convo=convo, confirm_command=None))
    assert r["ok"] is False
    assert "nobody to ask" in r["error"]  # S1 (U14 c): a scheduled run's refusal says what decide() says
    assert calls == []


@pytest.mark.asyncio
async def test_run_command_declined_by_user(monkeypatch):
    class _Stub:
        async def execute(self, args):
            return {"ok": True, "summary": "ran"}
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", _Stub())

    async def _deny(cmd, argv, **_kw):
        return False

    trace, convo = [], []
    r = await tool_loop._run_tool(
        "run_command", {"command": "git", "argv": ["status"]}, "{}",
        ToolTurn(resolve_tools=_resolve, emit=lambda e: None, tool_timeout_s=5,
                 tool_trace=trace, convo=convo, confirm_command=_deny))
    assert r["ok"] is False
    assert "declined" in r["error"].lower()


@pytest.mark.asyncio
async def test_run_command_approved_runs(monkeypatch):
    ran = []

    class _Stub:
        async def execute(self, args):
            ran.append(args)
            return {"ok": True, "summary": "ran"}
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", _Stub())

    async def _approve(cmd, argv, **_kw):
        return True

    trace, convo = [], []
    r = await tool_loop._run_tool(
        "run_command", {"command": "git", "argv": ["status"]}, "{}",
        ToolTurn(resolve_tools=_resolve, emit=lambda e: None, tool_timeout_s=5,
                 tool_trace=trace, convo=convo, confirm_command=_approve))
    assert r["ok"] is True
    assert ran == [{"command": "git", "argv": ["status"]}]


@pytest.mark.asyncio
async def test_other_tools_unaffected_by_confirm_cb(monkeypatch):
    class _Stub:
        async def execute(self, args):
            return {"ok": True, "summary": "searched"}
    monkeypatch.setitem(tool_loop.EXECUTORS, "web_search", _Stub())

    async def _resolve_ws():
        return [{"key": "web_search", "description": "x"}]

    async def _deny(cmd, argv, **_kw):
        raise AssertionError("confirm_command must not gate non-run_command tools")

    trace, convo = [], []
    r = await tool_loop._run_tool(
        "web_search", {"query": "x"}, "{}", ToolTurn(resolve_tools=_resolve_ws,
        emit=lambda e: None, tool_timeout_s=5, tool_trace=trace, convo=convo,
        confirm_command=_deny))
    assert r["ok"] is True
