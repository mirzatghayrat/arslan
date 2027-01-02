"""Numbers-only per-turn voice latency timings recorded in the call event."""
from __future__ import annotations

import asyncio
import json

import pytest

from server.services import recap_service
from server.services.voice import call as calls


@pytest.mark.asyncio
async def test_call_records_numeric_stage_timings_and_never_content(monkeypatch):
    logged: list[tuple[str, str, dict, str]] = []

    async def fake_log(conversation_id: str, kind: str, data: dict, summary: str):
        logged.append((conversation_id, kind, data, summary))

    monkeypatch.setattr(recap_service, "log_event", fake_log)
    c = calls.Call("conv-timing", "call-1", "zh-CN")
    try:
        # 1. Pause detection + second ear
        c.heard({"t": "paused", "ms": 912})
        c.heard({"t": "waited", "ms": 180, "took": 220})

        # 2. Model request sent -> first token -> first sentence
        c.step(101)
        await asyncio.sleep(0.02)
        c.frame({"type": "stream_start", "run_id": 101})
        c.frame({"type": "stream_chunk", "run_id": 101, "content": "SECRET_USER_TEXT_NEVER_LOGGED."})
        c.frame({"type": "stream_end", "run_id": 101})

        # Drain queued commands until the `say` command is produced (sets tts_ms)
        cmd = await asyncio.wait_for(c.out.get(), timeout=2.0)
        assert cmd["c"] == "say"
        await asyncio.sleep(0.02)

        # 3. Helper confirms playback started
        c.heard({"t": "speaking", "n": cmd["n"], "s": cmd["s"]})
    finally:
        c.close()

    await asyncio.sleep(0)
    for task in list(calls._keeping):
        await task

    assert len(logged) == 1
    conv_id, kind, data, summary = logged[0]
    assert conv_id == "conv-timing" and kind == "call" and summary == ""
    assert "SECRET_USER_TEXT_NEVER_LOGGED" not in json.dumps(data)
    assert len(data["timings"]) == 1
    row = data["timings"][0]
    assert set(row.keys()) == {
        "pause_ms", "ear_wait_ms", "ear_took_ms",
        "first_token_ms", "tts_ms", "first_audio_ms", "total_ms", "followup",
    }
    assert row["followup"] is False
    assert row["pause_ms"] == 912
    assert row["ear_wait_ms"] == 180
    assert row["ear_took_ms"] == 220
    assert isinstance(row["first_token_ms"], int) and row["first_token_ms"] >= 15
    assert isinstance(row["tts_ms"], int) and row["tts_ms"] >= 0
    assert isinstance(row["first_audio_ms"], int) and row["first_audio_ms"] >= 15
    assert isinstance(row["total_ms"], int) and row["total_ms"] >= 912


async def _next_say(c: calls.Call) -> dict:
    while True:
        cmd = await asyncio.wait_for(c.out.get(), timeout=2.0)
        if cmd.get("c") == "say":
            return cmd


@pytest.mark.asyncio
async def test_call_timings_record_multiple_turns_including_typed_turn_without_pause(monkeypatch):
    logged: list[dict] = []

    async def fake_log(_cid: str, _kind: str, data: dict, _summary: str):
        logged.append(data)

    monkeypatch.setattr(recap_service, "log_event", fake_log)
    c = calls.Call("conv-timing-2", "call-2", "en-US")
    try:
        # Turn 1: typed turn during a call (no paused/waited)
        c.step(1)
        c.frame({"type": "stream_start", "run_id": 1})
        c.frame({"type": "stream_chunk", "run_id": 1, "content": "Hello."})
        c.frame({"type": "stream_end", "run_id": 1})
        cmd1 = await _next_say(c)
        c.heard({"t": "speaking", "n": cmd1["n"], "s": cmd1["s"]})

        # Turn 2: spoken turn
        c.heard({"t": "paused", "ms": 905})
        c.step(2)
        c.frame({"type": "stream_start", "run_id": 2})
        c.frame({"type": "stream_chunk", "run_id": 2, "content": "On it."})
        c.frame({"type": "stream_end", "run_id": 2})
        cmd2 = await _next_say(c)
        c.heard({"t": "speaking", "n": cmd2["n"], "s": cmd2["s"]})
    finally:
        c.close()

    await asyncio.sleep(0)
    for task in list(calls._keeping):
        await task

    assert len(logged) == 1
    timings = logged[0]["timings"]
    assert len(timings) == 2
    assert timings[0]["pause_ms"] is None and timings[0]["ear_wait_ms"] is None
    assert isinstance(timings[0]["total_ms"], int) and timings[0]["total_ms"] >= 0
    assert timings[1]["pause_ms"] == 905
    assert isinstance(timings[1]["total_ms"], int) and timings[1]["total_ms"] >= 905
    assert timings[0]["followup"] is False and timings[1]["followup"] is False


@pytest.mark.asyncio
async def test_waited_arriving_after_step_merges_into_current_turn(monkeypatch):
    """The helper sends `final` before `waited`, so `step()` can run before `waited` arrives."""
    logged: list[dict] = []

    async def fake_log(_cid: str, _kind: str, data: dict, _summary: str):
        logged.append(data)

    monkeypatch.setattr(recap_service, "log_event", fake_log)
    c = calls.Call("conv-timing-3", "call-3", "zh-CN")
    try:
        c.heard({"t": "paused", "ms": 908})
        # final reached the server and started step() before `waited` arrived
        c.step(301)
        c.heard({"t": "waited", "ms": 215, "took": 240})
        await asyncio.sleep(0.015)
        c.frame({"type": "stream_start", "run_id": 301})
        c.frame({"type": "stream_chunk", "run_id": 301, "content": "Got it."})
        c.frame({"type": "stream_end", "run_id": 301})
        cmd = await _next_say(c)
        c.heard({"t": "speaking", "n": cmd["n"], "s": cmd["s"]})
    finally:
        c.close()

    await asyncio.sleep(0)
    for task in list(calls._keeping):
        await task

    assert len(logged) == 1
    timings = logged[0]["timings"]
    assert len(timings) == 1
    row = timings[0]
    assert row["pause_ms"] == 908
    assert row["ear_wait_ms"] == 215
    assert row["ear_took_ms"] == 240
    assert isinstance(row["first_token_ms"], int) and row["first_token_ms"] >= 10
    assert isinstance(row["total_ms"], int) and row["total_ms"] >= 908
    assert row["followup"] is False


@pytest.mark.asyncio
async def test_post_tool_followup_speech_in_same_turn_is_marked_followup(monkeypatch):
    """Speech after a tool call within the same run is tagged followup=True so it is not mixed with new turns."""
    logged: list[dict] = []

    async def fake_log(_cid: str, _kind: str, data: dict, _summary: str):
        logged.append(data)

    monkeypatch.setattr(recap_service, "log_event", fake_log)
    c = calls.Call("conv-timing-4", "call-4", "en-US")
    try:
        # Turn 1, step 1: narration before tool call
        c.heard({"t": "paused", "ms": 910})
        c.frame({"type": "stream_start", "run_id": 401})
        c.step(401)
        c.heard({"t": "waited", "ms": 175, "took": 210})
        c.frame({"type": "stream_chunk", "run_id": 401, "content": "Checking that now."})
        c.frame({"type": "tool_call", "run_id": 401})
        cmd1 = await _next_say(c)
        c.heard({"t": "speaking", "n": cmd1["n"], "s": cmd1["s"]})

        # Turn 1, step 2: follow-up answer in the same run after the tool returns
        c.step(401)
        c.frame({"type": "stream_chunk", "run_id": 401, "content": "It is done."})
        c.frame({"type": "stream_end", "run_id": 401})
        cmd2 = await _next_say(c)
        c.heard({"t": "speaking", "n": cmd2["n"], "s": cmd2["s"]})

        # Turn 2: fresh user turn must not inherit followup=True
        c.heard({"t": "paused", "ms": 902})
        c.frame({"type": "stream_start", "run_id": 402})
        c.step(402)
        c.frame({"type": "stream_chunk", "run_id": 402, "content": "Anything else."})
        c.frame({"type": "stream_end", "run_id": 402})
        cmd3 = await _next_say(c)
        c.heard({"t": "speaking", "n": cmd3["n"], "s": cmd3["s"]})
    finally:
        c.close()

    await asyncio.sleep(0)
    for task in list(calls._keeping):
        await task

    assert len(logged) == 1
    timings = logged[0]["timings"]
    assert len(timings) == 3

    first, followup, next_turn = timings
    assert first["followup"] is False
    assert first["pause_ms"] == 910 and first["ear_wait_ms"] == 175
    assert isinstance(first["total_ms"], int) and first["total_ms"] >= 910

    assert followup["followup"] is True
    assert followup["pause_ms"] is None and followup["ear_wait_ms"] is None
    assert isinstance(followup["first_token_ms"], int)
    assert isinstance(followup["total_ms"], int)

    assert next_turn["followup"] is False
    assert next_turn["pause_ms"] == 902
