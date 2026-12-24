"""A tool that waits for the user's card keeps its own time limit (0.1.53).

Measured on the user's Mac: the tool loop's 20 s default cut a Notes look while its
card was still open (twice), and an unanswered AppleScript card expired after 20 s,
so the model asked again — "it kept asking". v0.1.69: a card's wait is no longer in any
tool's limit; the loop's clock stops for it (test_two_minutes.py)."""
import asyncio

from server.orchestrator import tool_loop
from server.orchestrator.turn_state import ToolTurn


class _Slow:
    def __init__(self, seconds: float, timeout_s=None):
        self.seconds = seconds
        if timeout_s is not None:
            self.timeout_s = timeout_s

    async def execute(self, args):
        await asyncio.sleep(self.seconds)
        return {"ok": True, "external": False, "text": "done"}


async def _dispatch(monkeypatch, executor, *, loop_limit: float):
    monkeypatch.setitem(tool_loop.EXECUTORS, "desktop_open", executor)

    async def resolve():
        return [{"key": "desktop_open", "description": "look"}]
    return await tool_loop._run_tool(
        "desktop_open", {}, "{}", ToolTurn(resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=loop_limit,
        tool_trace=[], convo=[], conversation_id="c1"))


async def test_the_loop_limit_still_stops_a_tool_that_declares_none(monkeypatch):
    result = await _dispatch(monkeypatch, _Slow(0.3), loop_limit=0.05)
    assert result["ok"] is False and "timed out" in result["error"]


async def test_a_tool_that_declares_its_own_limit_is_given_it(monkeypatch):
    result = await _dispatch(monkeypatch, _Slow(0.3, timeout_s=2), loop_limit=0.05)
    assert result["ok"] is True


async def test_its_own_limit_is_still_a_limit(monkeypatch):
    result = await _dispatch(monkeypatch, _Slow(0.5, timeout_s=0.1), loop_limit=0.05)
    assert result["ok"] is False and "timed out" in result["error"]
