"""RL1 (v0.1.66): a run's steps pair with its trace entries by an Arslan call serial, not by order.

Before RL1 a call refused before it ran (arguments that aren't JSON or don't fit the tool, a cut-off reply, a gate)
had a result and no `tool_call` event: RunRecorder dropped its step, and every later step took the previous call's
`args_full` and `result_raw` (docs/plans/2026-11-18-0165-other-followups.md, "Run log pairing"). Driven through the
real run_native, with a recorder's tee as the emit, as tests/server/test_k9a_parallel_reads.py does. Synthetic tools.
"""
import json
from datetime import datetime

import pytest

from arslan.models import LLMResponse
from server.orchestrator import run_trace, tool_loop
from server.services.run_recorder import RunRecorder


class _Tool:
    def __init__(self, result: dict | None = None):
        self.result = result

    async def execute(self, args):
        return self.result or {"ok": True, "text": f"result of {args.get('path') or args.get('tag')}"}


def _call(call_id: str, name: str, args) -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}


class _Script:
    """Each reply's calls in turn (ids as given), then an answer."""

    def __init__(self, *replies: list[dict]):
        self.replies = list(replies)

    async def chat(self, system, user, history=None, **kwargs):
        if self.replies:
            return LLMResponse(content="", usage={}, tool_calls=self.replies.pop(0))
        return LLMResponse(content="Done.", usage={})


_STRICT = {"type": "object", "properties": {"tag": {"type": "string"}}, "required": ["tag"],
           "additionalProperties": False}


async def _run(monkeypatch, *replies, tools=None):
    tools = tools or {"read_file": _Tool(), "list_dir": _Tool(), "fixture_write": _Tool()}
    frames: list[dict] = []
    recorder = RunRecorder(run_id=1, started_at=datetime(2026, 12, 2), route_ms=None)
    with run_trace.collecting():
        for key, executor in tools.items():
            monkeypatch.setitem(tool_loop.EXECUTORS, key, executor)

        async def resolve():
            return [{"key": key, "description": key, **({"input_schema": _STRICT} if key == "fixture_write" else {})}
                    for key in tools]
        await tool_loop.run_native(system="S", user_content="q", history=[], resolve_tools=resolve,
                                   emit=recorder.tee(frames.append), on_chunk=lambda _: None,
                                   adapter_override=_Script(*replies))
        steps = [s for s in recorder._derive_steps("Done.") if s["kind"] == "tool_call"]
        recorder._merge_tool_trace(steps)
    return steps, frames


@pytest.mark.parametrize("refused, code", [
    (_call("c1", "list_dir", "{not json"), "invalid_arguments_json"),
    (_call("c1", "fixture_write", {"wrong": 1}), "invalid_arguments"),
])
async def test_a_refused_call_between_two_good_ones_is_its_own_step(monkeypatch, execution_db, refused, code):
    steps, _ = await _run(monkeypatch, [_call("c0", "read_file", {"path": "A"}), refused,
                                        _call("c2", "list_dir", {"path": "B"})])
    assert [s["ref"]["tool"] for s in steps] == ["read_file", refused["function"]["name"], "list_dir"]
    first, middle, last = steps
    assert json.loads(first["detail"]["args_full"]) == {"path": "A"} and "result of A" in first["detail"]["result_raw"]
    assert json.loads(last["detail"]["args_full"]) == {"path": "B"} and "result of B" in last["detail"]["result_raw"]
    assert middle["ref"]["ok"] is False and middle["ref"]["refused"] == code
    assert middle["detail"]["args_summary"] == "" and "nothing was executed" in middle["detail"]["error"].lower()
    assert "refused" not in first["ref"] and "refused" not in last["ref"]


async def test_reads_that_ran_together_keep_their_own_entries_around_a_refusal(monkeypatch, execution_db):
    """K9a: reads run ahead in tasks of their own; each is recorded at its own place in the reply."""
    steps, _ = await _run(monkeypatch, [_call("c0", "read_file", {"path": "A"}), _call("c1", "list_dir", "{oops"),
                                        _call("c2", "read_file", {"path": "C"}), _call("c3", "list_dir", {"path": "D"})])
    assert [s["ref"].get("refused") for s in steps] == [None, "invalid_arguments_json", None, None]
    assert [json.loads(s["detail"]["args_full"]) for s in steps] == [{"path": "A"}, {}, {"path": "C"}, {"path": "D"}]


async def test_a_model_that_reuses_call_ids_from_step_to_step_still_pairs(monkeypatch, execution_db):
    steps, _ = await _run(monkeypatch, [_call("call_0", "fixture_write", {}), _call("call_1", "read_file", {"path": "A"})],
                          [_call("call_0", "list_dir", {"path": "B"})])
    assert [(s["ref"]["tool"], s["ref"].get("refused")) for s in steps] == [
        ("fixture_write", "invalid_arguments"), ("read_file", None), ("list_dir", None)]
    assert json.loads(steps[2]["detail"]["args_full"]) == {"path": "B"}


async def test_a_call_that_says_it_never_ran_is_labelled_refused(monkeypatch, execution_db):
    """R5: a refusal at the executor's door comes back with `executed: False`; the step says refused, with its code."""
    gate = _Tool({"ok": False, "executed": False, "code": "synthetic_refusal", "error": "Not run (synthetic)."})
    steps, _ = await _run(monkeypatch, [_call("c0", "fixture_write", {"tag": "W"})],
                          tools={"fixture_write": gate, "read_file": _Tool()})
    assert steps[0]["ref"] == {"tool": "fixture_write", "ok": False, "refused": "synthetic_refusal"}
    assert '"executed": false' in steps[0]["detail"]["result_raw"]


async def test_a_call_that_ran_and_failed_is_not_labelled_refused(monkeypatch, execution_db):
    failed = _Tool({"ok": False, "code": "synthetic_failure", "error": "It ran and failed."})
    steps, _ = await _run(monkeypatch, [_call("c0", "fixture_write", {"tag": "W"})],
                          tools={"fixture_write": failed, "read_file": _Tool()})
    assert steps[0]["ref"] == {"tool": "fixture_write", "ok": False}


async def test_only_the_step_frames_carry_the_serial(monkeypatch, execution_db):
    """The recorder reads the serial as each event passes. Since the v0.1.66 reply area the window's step frames carry
    it as `call` (the key of the step's row, a card drawn at its step), one serial per call; no other frame does.
    The phone's Bridge reads only `tool` and `args_summary` from a tool_call frame (FrameMapper.swift)."""
    _, frames = await _run(monkeypatch, [_call("c0", "read_file", {"path": "A"}), _call("c1", "list_dir", "{x")])
    assert frames and not any("call" in frame for frame in frames if frame.get("type") not in ("tool_call", "tool_result"))
    steps = [f for f in frames if f.get("type") in ("tool_call", "tool_result")]
    assert steps and all(isinstance(f.get("call"), int) for f in steps)
    assert {frozenset(f) for f in frames if f.get("type") == "tool_result"} == {
        frozenset({"type", "tool", "ok", "summary", "artifact", "artifacts", "review", "call"})}


def test_entries_without_a_serial_pair_by_order():
    """A run recorded without serials (another loop) pairs as before RL1."""
    steps = [{"kind": "tool_call", "ref": {"tool": "a", "ok": True}, "detail": {}},
             {"kind": "tool_call", "ref": {"tool": "b", "ok": True}, "detail": {}}]
    with run_trace.collecting():
        run_trace.record(tool="a", args={"n": 1}, result={"ok": True}, ok=True, error=None, ms=None)
        run_trace.record(tool="b", args={"n": 2}, result={"ok": True}, ok=True, error=None, ms=None)
        RunRecorder._merge_tool_trace(None, steps)
    assert [json.loads(s["detail"]["args_full"]) for s in steps] == [{"n": 1}, {"n": 2}]


def test_the_serial_is_reset_after_each_call():
    assert run_trace.current_call() is None
    with run_trace.handling_call():
        outer = run_trace.current_call()
        with run_trace.handling_call():
            assert run_trace.current_call() not in (None, outer)
        assert run_trace.current_call() == outer
    assert run_trace.current_call() is None
