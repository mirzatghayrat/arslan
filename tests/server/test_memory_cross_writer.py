"""The cross-writer differential (the audit's spec, #1117 round 4). Property: for any sequence of non-user writes, the
list of answers is equal, after `_normalized`, in the world with a hidden same-words entry and the world without one;
ids are numbered by first appearance, and the hidden id never appears. With `waits` gone it holds with no exclusions.

Each test collects every differing case of its family before asserting, so one run shows them all; a hidden id that
reached the model is reported as its own kind of failure. A file of its own: CI's per-file workers run it beside the
rest. Every value is synthetic.
"""
from __future__ import annotations

import dataclasses

import pytest

from server.services import memory_tools_v2
from server.services import personal_context as pc
from tests.server.test_inb2_about_you_direct import _ctx, _write, memory  # noqa: F401  (the fixture)
from tests.server.test_memory_hidden_repeats import (REASONS, STATES, TEXT, WRITERS, _hidden_twin, _normalized, _own,
                                                     _reset, _stored)

# r1 is limited to {none, outside} for CI time (the audit's allowance); every r2 is kept.
FIRST_REASONS = ("none", "outside")
ELSE = "Synthetic: something else entirely"


class _Family:
    """Every case of one test that differs between the worlds, or that handed the model a hidden id."""

    def __init__(self):
        self.differ, self.leaked = [], []

    async def check(self, db, name, run, hidden):
        """`run()` makes the calls; `hidden(db)` stores the hidden entry and returns its id."""
        await _reset(db)
        without = _normalized(await run())
        await _reset(db)
        hidden_id = await hidden(db)
        answers = await run()
        try:
            with_hidden = _normalized(answers, hidden_id)
        except AssertionError:
            self.leaked.append(name)
            return
        if with_hidden != without:
            self.differ.append((name, without, with_hidden))

    def assert_none(self):
        assert not self.leaked, f"a hidden id reached the model in {len(self.leaked)} cases: {self.leaked}"
        assert not self.differ, f"{len(self.differ)} cases differ; first: {self.differ[0]}"


def _twin(kind, state):
    return lambda db: _hidden_twin(db, kind, state)


# -- Part A: crossed writers ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("w2", list(WRITERS))
@pytest.mark.parametrize("w1", list(WRITERS))
async def test_crossed_writers_answer_the_same_with_or_without_a_hidden_entry(memory, w1, w2, state):  # noqa: F811
    """`w1` with r1, `w2` with r2, then `w1` again (it reads what the second left behind), against a twin stored as
    either writer's kind (another kind takes another path in `create`)."""
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    family = _Family()
    for r1 in FIRST_REASONS:
        for r2 in REASONS:
            async def run():
                return [await _own(w1, r1, ctx), await _own(w2, r2, ctx), await _own(w1, "none", ctx)]
            for twin in dict.fromkeys((w1, w2)):
                await family.check(memory, (r1, r2, twin), run, _twin(twin, state))
    family.assert_none()


@pytest.mark.parametrize("state", ["sensitive", "local-only-on-cloud", "waiting", "paused", "quarantined",
                                   "superseded", "secret-never"])
async def test_regression_remember_then_about_you_at_a4c756ffe(memory, state):  # noqa: F811
    """One of the 56 cases that failed at a4c756ffe (`waits` on the second answer in one world only)."""
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    family = _Family()
    for r2 in REASONS:
        async def run():
            return [await _own("remember", "none", ctx), await _own("about_you", r2, ctx)]
        for twin in ("remember", "about_you"):
            await family.check(memory, (r2, twin), run, _twin(twin, state))
    family.assert_none()


# -- Part B: edits ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("writer", ["about_you", "notes"])
async def test_edits_answer_the_same_with_or_without_a_hidden_entry(memory, writer, state):  # noqa: F811
    """Add something else, replace it with the words (reason r), add the words (reason r), remove the first."""
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    _, extra, _, _ = WRITERS[writer]
    family = _Family()
    for reason in REASONS:
        kw = dict(REASONS[reason])
        flags = kw.pop("entry", {})

        async def run():
            first = await _write("memory_note", ELSE, ctx=ctx, entry=extra or None)
            return [first,
                    await _write("memory_note", TEXT, ctx=ctx, action="replace",
                                 entry={**extra, **flags, "id": first.get("id")}, **kw),
                    await _own(writer, reason, ctx),
                    await _write("memory_note", "x", ctx=ctx, action="remove", entry={**extra, "id": first.get("id")})]
        await family.check(memory, reason, run, _twin(writer, state))
    family.assert_none()


# -- the room, crossed; three writers ---------------------------------------------------------------------------------

async def test_a_full_set_answers_the_same_for_crossed_writers(memory, monkeypatch):  # noqa: F811
    """The hidden entry is a sensitive one filling the set (other words): writes that fit what the model is shown but
    not the set are held, and answered as any write."""
    for member, kind in (("about_you", "preference"), ("notes", "experience")):
        monkeypatch.setitem(memory_tools_v2.NOTE_SETS, member, (kind, 100))
    monkeypatch.setattr(pc, "CORE_ABOUT_YOU_CHARS", 100)
    monkeypatch.setattr(pc, "CORE_NOTES_CHARS", 100)
    ctx = _ctx()
    family = _Family()
    for w1 in WRITERS:
        for w2 in WRITERS:
            for r2 in FIRST_REASONS:
                async def run():
                    return [await _own(w1, "none", ctx), await _own(w2, r2, ctx), await _own(w1, "none", ctx)]
                for member in ("about_you", "notes"):
                    async def full(db, member=member):
                        _, _, kind, core = WRITERS[member]
                        made = await _stored("s" * 80, kind=kind, core=core, sensitivity="sensitive",
                                             sensitive_acknowledged=True)
                        return made["id"]
                    await family.check(memory, (w1, w2, r2, member), run, full)
    family.assert_none()


@pytest.mark.parametrize("state", list(STATES))
async def test_three_writers_answer_the_same_with_or_without_a_hidden_entry(memory, state):  # noqa: F811
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    family = _Family()

    async def run():
        return [await _own("remember", "none", ctx), await _own("notes", "none", ctx),
                await _own("about_you", "none", ctx)]
    for twin in WRITERS:
        await family.check(memory, twin, run, _twin(twin, state))
    family.assert_none()
