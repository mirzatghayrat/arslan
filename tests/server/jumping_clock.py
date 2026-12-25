"""A clock for tests of long waits: `time.monotonic` and `time.time` jump to the next timer as soon as the event loop
has nothing else to do, so half an hour of a card costs milliseconds."""
from __future__ import annotations

import asyncio
import time

import aiosqlite
import pytest

#: How long the clock stands still, in real seconds, for one step of the database.
STEP_S = 10


@pytest.fixture
async def clock(monkeypatch):
    """`clock()` is the seconds passed since the test began. What a thread does gets 20 ms of real time to report
    before the clock jumps; a step of the database gets the time it takes, however slow the machine is: a jump in the
    middle of one would count the seconds until the next limit as the step's."""
    loop, real = asyncio.get_running_loop(), (time.monotonic, time.time)
    ahead, steps = {"by": 0.0}, []
    monkeypatch.setattr(time, "monotonic", lambda: real[0]() + ahead["by"])
    monkeypatch.setattr(time, "time", lambda: real[1]() + ahead["by"])
    select = loop._selector.select

    def jumping(timeout=None):
        if timeout is None or timeout <= 0.02:
            return select(timeout)
        still = min(timeout, STEP_S if steps else 0.02)
        events = select(still)
        if not events:
            ahead["by"] += timeout - still
        return events
    monkeypatch.setattr(loop._selector, "select", jumping)
    for name in ("_connect", "_execute"):
        monkeypatch.setattr(aiosqlite.Connection, name, _counted(getattr(aiosqlite.Connection, name), steps))
    began = time.monotonic()
    return lambda: time.monotonic() - began


def _counted(step, steps: list):
    async def counted(*args, **kwargs):
        steps.append(step)
        try:
            return await step(*args, **kwargs)
        finally:
            steps.remove(step)
    return counted
