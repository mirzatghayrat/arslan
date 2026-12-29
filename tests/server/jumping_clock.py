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
    """`clock()` is the seconds passed since the test began. Only two things make them pass: a timer the loop waits for, and
    a `time.sleep`. What the machine needs for its own work counts nothing, so a runner that stops for seconds changes no
    test. What a thread does gets 20 ms of real time to report before the clock jumps; a step of the database gets the time
    it takes: a jump in the middle of one would count the seconds until the next limit as the step's."""
    loop, began = asyncio.get_running_loop(), (time.monotonic(), time.time())
    passed, steps, sleep = {"s": 0.0}, [], time.sleep

    def sleeping(seconds):
        sleep(seconds)
        passed["s"] += seconds
    monkeypatch.setattr(time, "monotonic", lambda: began[0] + passed["s"])
    monkeypatch.setattr(time, "time", lambda: began[1] + passed["s"])
    monkeypatch.setattr(time, "sleep", sleeping)
    select = loop._selector.select

    def jumping(timeout=None):
        still = timeout if timeout is None else min(timeout, STEP_S if steps else 0.02)
        events = select(still)
        if not events and timeout:
            passed["s"] += max(timeout, 1e-6)       # a wait too small to change the sum would be asked for for ever
        return events
    monkeypatch.setattr(loop._selector, "select", jumping)
    for name in ("_connect", "_execute"):
        monkeypatch.setattr(aiosqlite.Connection, name, _counted(getattr(aiosqlite.Connection, name), steps))
    return lambda: passed["s"]


def _counted(step, steps: list):
    async def counted(*args, **kwargs):
        steps.append(step)
        try:
            return await step(*args, **kwargs)
        finally:
            steps.remove(step)
    return counted
