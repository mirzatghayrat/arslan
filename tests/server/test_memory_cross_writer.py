"""The cross-writer differential (the audit on #1117 round 3). Two calls by any two writers, the second with any reason
it might wait (its own sensitive mark, the user away, outside content read this turn) and as an add, a replace or a
remove, against a hidden entry with the same words in any restricted state, made as either writer's kind: the model's
answers are the same with or without that entry. A `waits` flag failed exactly this (the second write was a proposal
against a visible entry of another set in one world, a same-words landing in the other) and was dropped: every answer
is {ok, id, recorded}. A file of its own: about 1,260 cases, which CI's per-file workers run beside the rest.
Every value is synthetic.
"""
from __future__ import annotations

import dataclasses

import pytest

from tests.server.test_inb2_about_you_direct import _ctx, _write, memory  # noqa: F401  (the fixture)
from tests.server.test_memory_hidden_repeats import (PLACEHOLDER, REASONS, STATES, TEXT, UNBOUND, WRITERS,
                                                     _hidden_twin, _normalized, _own, _reset)


async def _pair(first, second, op, reason, ctx):
    """`first` writes the words; `second` adds them, replaces its own placeholder with them, or removes the first
    write's entry from its set, with `reason`."""
    out = []
    if op == "replace":
        out.append(await _own(second, "none", ctx, PLACEHOLDER))
    out.append(await _own(first, "none", ctx))
    if op == "add":
        out.append(await _own(second, reason, ctx))
    else:
        _, extra, _, _ = WRITERS[second]
        kw = dict(REASONS[reason])
        entry = {**extra, **kw.pop("entry", {})}
        target = out[0]["id"] if op == "replace" else out[-1].get("id", "none")
        out.append(await _write("memory_note", TEXT, ctx=ctx, action=op, entry={**entry, "id": target}, **kw))
    return out


CROSS = [(first, second, op, twin)
         for first in WRITERS for second in WRITERS
         for op in (("add", "replace", "remove") if WRITERS[second][0] == "memory_note" else ("add",))
         for twin in dict.fromkeys((first, second))]


@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("reason", list(REASONS))
@pytest.mark.parametrize("first,second,op,twin", CROSS)
async def test_two_writers_get_the_same_answers_with_or_without_a_hidden_entry(
        memory, first, second, op, twin, reason, state):  # noqa: F811
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    without = _normalized(await _pair(first, second, op, reason, ctx))
    await _reset(memory)
    hidden_id = await _hidden_twin(memory, twin, state)
    with_twin = _normalized(await _pair(first, second, op, reason, ctx), hidden_id)
    assert all(set(out) == {"ok", "id", "recorded"} for out in without + with_twin if out.get("ok"))
    if op != "add" and first == second and state not in UNBOUND:
        # The one accepted difference (I1 wins over I2, as in the two-worlds test above): where the hidden entry binds
        # the first write, a remove of it, or a replace in its set, reads what became of the model's own write (gone
        # from its listing, so `memory_note_not_in_set`; or not in effect, so no `memory_already_stored`), as if the
        # user had tightened it in the meantime. Everything before that call is the same.
        assert with_twin[:-1] == without[:-1]
        return
    assert with_twin == without
