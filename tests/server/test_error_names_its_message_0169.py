"""An error says which of the user's messages its turn answered (`answers`, the id the window sent along): the window can't
tell from the order it sent them in, because a message added to the running turn overtakes one that waits for its own.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from arslan.models import LLMResponse
from server.services import scheduler, steering
from tests.server.test_k9b_steering import _call, _clean, _wire, app_client  # noqa: F401 (fixtures)
from tests.server.test_run_command_confirm_flow import _collect_until


class _Fails:
    """Asks for one tool when told to (WANTS-TOOLS); fails on every other request. Keeps each failed request's text."""

    def __init__(self):
        self.failed: list[str] = []

    async def chat(self, system, user, history=None, tools=None, temperature=0.7, **kwargs):
        text = json.dumps([*(history or []), {"role": "user", "content": user}], default=str)
        if "WANTS-TOOLS" in str(user) and "waited a" not in text:
            return LLMResponse(content="", usage={}, tool_calls=[_call("fixture_wait", {"tag": "a"}, "c1")])
        self.failed.append(text)
        raise ValueError("no such luck")


def _send(ws, content, **more):
    ws.send_json({"type": "user_message", "content": content, "client_id": f"id-{content[-1]}", **more})


def _error(ws):
    return next(f for f in _collect_until(ws, "error", max_frames=80) if f["type"] == "error")


def test_a_message_added_to_the_turn_overtakes_one_that_waits_and_each_error_names_its_own(app_client, monkeypatch):  # noqa: F811
    model = _Fails()
    tool = _wire(monkeypatch, model)
    with app_client.websocket_connect("/ws/arslan/names-1") as ws:
        ws.receive_json()
        _send(ws, "WANTS-TOOLS A")
        assert tool.started.wait(5)
        _send(ws, "message B", attached_context="a file's text")            # waits for a turn of its own
        _collect_until(ws, "queued")
        _send(ws, "message C")                                              # read by the running turn
        _collect_until(ws, "queued")
        tool.release.set()
        first, second = _error(ws), _error(ws)
    assert "message C" in model.failed[0] and "message B" not in model.failed[0]
    assert (first["answers"], second["answers"]) == ("id-C", "id-B")


@pytest.mark.parametrize("given", [{}, {"client_id": None}, {"client_id": 7}, {"client_id": ""}, {"client_id": "x" * 65}])
def test_a_message_without_a_usable_id_is_named_as_none(app_client, monkeypatch, given):  # noqa: F811
    _wire(monkeypatch, _Fails())
    with app_client.websocket_connect("/ws/arslan/names-2") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "hello", **given})
        error = _error(ws)
    assert error["answers"] is None


def test_a_scheduled_tasks_error_names_none_while_a_turn_of_the_users_runs(app_client, monkeypatch):  # noqa: F811
    tool = _wire(monkeypatch, _Fails())
    with app_client.websocket_connect("/ws/arslan/names-3") as ws:
        ws.receive_json()
        _send(ws, "WANTS-TOOLS A")
        assert tool.started.wait(5)
        app_client.portal.call(scheduler.run_arslan_turn, "names-3", "the task")
        scheduled = _error(ws)
        tool.release.set()
        own = _error(ws)
    assert (scheduled["answers"], own["answers"]) == (None, "id-A")


async def test_what_a_turn_leaves_running_names_none_once_the_turn_is_over():
    over = asyncio.Event()

    async def left():
        during = steering.answers()
        await over.wait()
        return during, steering.answers()

    with steering.reading({"client_id": "id-A"}):
        task = asyncio.create_task(left())
        await asyncio.sleep(0)
        steering.read({"content": "from the iPhone"})
        assert steering.answers() == "id-A"
    over.set()
    assert await task == ("id-A", None) and steering.answers() is None
