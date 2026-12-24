"""A clock for tests of long waits: `time.monotonic` and `time.time` jump to the next timer as soon as the event loop
has nothing else to do, so half an hour of a card costs milliseconds."""
from __future__ import annotations

import asyncio
import time

import pytest


@pytest.fixture
async def clock(monkeypatch):
    """`clock()` is the seconds passed since the test began. What a thread does gets 20 ms of real time to report
    before the clock jumps."""
    loop, real = asyncio.get_running_loop(), (time.monotonic, time.time)
    ahead = {"by": 0.0}
    monkeypatch.setattr(time, "monotonic", lambda: real[0]() + ahead["by"])
    monkeypatch.setattr(time, "time", lambda: real[1]() + ahead["by"])
    select = loop._selector.select

    def jumping(timeout=None):
        if timeout is None or timeout <= 0.02:
            return select(timeout)
        events = select(0.02)
        if not events:
            ahead["by"] += timeout - 0.02
        return events
    monkeypatch.setattr(loop._selector, "select", jumping)
    began = time.monotonic()
    return lambda: time.monotonic() - began
