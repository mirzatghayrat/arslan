"""v0.1.66 privacy fix A: what a memory_note answer lists of a set follows the memory block's rules.

memory_note answers "the set is full" or "not in the set" with the set's entries, word for word, so the model can
replace or remove one. It listed every active and proposed entry whatever the context: a probe got a sensitive, waiting
entry back in a cloud model's conversation with memory off. Now: only active entries whose sensitivity and use the
context allows (personal_context.shown_to_model), and none where no memory may be shown (may_show_memory).
"""
import dataclasses

import pytest

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.services import memory_tools_v2
from server.services.memory_repository import repository
from tests.server.test_inb2_about_you_direct import _ctx, _write, memory  # noqa: F401  (the fixture)

USER = MemoryActor(origin="user")


@pytest.fixture
async def full_set(memory, monkeypatch):  # noqa: F811
    async def add(text, actor=USER, **fields):
        async with repository() as repo:
            return await repo.create(MemoryWrite(content=text, kind="preference", core="about_you",
                                                 scope=MemoryScope(kind="global"), **fields), actor)
    await add("Short answers", use_policy="cloud_allowed")
    await add("Lives near the station", use_policy="local_only")
    await add("Takes blood pressure pills", sensitivity="sensitive", sensitive_acknowledged=True,
              use_policy="local_only")
    waiting = await add("Has a sister in Lyon", MemoryActor(origin="host"), sensitivity="sensitive")
    assert waiting["status"] == "proposed"
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 1))     # any add is "full"
    return memory


async def _listed(ctx):
    out = await _write("memory_note", "Prefers tea", ctx=ctx)
    assert out["code"] == "core_set_full", out
    return sorted(row["text"] for row in out["entries"]), out["withheld"]


@pytest.mark.parametrize(("ctx", "shown"), [
    ({}, ["Lives near the station", "Short answers"]),                                   # local model
    ({"allow_sensitive": True}, ["Lives near the station", "Short answers", "Takes blood pressure pills"]),
    ({"model_is_local": False, "cloud_memory_default": True}, ["Short answers"]),        # cloud: cloud_allowed only
    ({"model_is_local": False, "cloud_memory_default": True, "cloud_memory_allowed": True, "allow_sensitive": True},
     ["Short answers"]),
    ({"model_is_local": False, "cloud_memory_default": False}, []),                      # cloud, cloud memory off
    ({"no_memory": True}, []),                                                           # memory off
], ids=["local", "local-sensitive", "cloud", "cloud-sensitive-allowed", "cloud-memory-off", "memory-off"])
async def test_the_listing_shows_only_what_the_memory_block_could(full_set, ctx, shown):
    entries, withheld = await _listed(dataclasses.replace(_ctx(), **ctx))
    assert entries == shown
    assert withheld == 4 - len(shown)                    # the waiting entry is never listed


async def test_the_probe_a_sensitive_waiting_entry_never_reaches_a_cloud_model_with_memory_off(full_set):
    out = await _write("memory_note", "Prefers tea",
                       ctx=dataclasses.replace(_ctx(), model_is_local=False, no_memory=True, allow_sensitive=True))
    assert "Lyon" not in str(out) and "pills" not in str(out)
    assert out["entries"] == [] and out["withheld"] == 4
