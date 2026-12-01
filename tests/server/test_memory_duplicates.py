"""Duplicates (v0.1.66, plan :215): what MEM1 catches at write time, beyond "the same words".

1. A write that contradicts an active entry waits against it in "To sort" (reason `contradicts`); the user's yes puts
   the newer words on that entry, and nothing changes before.
2. For a global entry the nearest are looked for in every kind: an experience note that says what a preference
   says merges into it.
3. The user's own write from the form is asked too; a match there waits (same_as_existing / contradicts), never a
   merge. No answer, or no answer in time, stores it as before.
4. An experience note Arslan writes that names an Arslan version leaves the context after VERSION_NOTE_REVIEW_DAYS.
"""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.companion_models import MemoryEntry
from server.db.models import MemoryProposal
from server.services import memory_merge
from server.services.memory_repository import VERSION_NOTE_REVIEW_DAYS, repository
from tests.server.test_inb2_about_you_direct import _write, memory  # noqa: F401  (the fixture)
from tests.server.test_s64_0_outside_content_gaps import judge  # noqa: F401  (the fixture)

FIRST = "The user prefers short answers"
SAME = "The user likes brief replies"
OPPOSITE = "The user prefers long, detailed answers"
USER = MemoryActor(origin="user")


def _pair(a, b):
    return lambda state: {state["candidate"], state["existing"]} == {a, b}


async def _live(db):
    async with db() as session:
        return (await session.scalars(select(MemoryEntry).where(MemoryEntry.status != "deleted")
                                      .order_by(MemoryEntry.created_at))).all()


async def _pending(db, entry_id):
    async with db() as session:
        return (await session.scalars(select(MemoryProposal).where(
            MemoryProposal.target_entry_id == entry_id, MemoryProposal.status == "pending"))).all()


@pytest.mark.parametrize("tool", ["remember", "memory_note"])
async def test_a_contradiction_waits_against_the_older_entry_and_the_users_yes_replaces_it(memory, judge, tool):  # noqa: F811
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    first = await _write(tool, FIRST)
    out = await _write(tool, OPPOSITE)
    assert (out["status"], out["id"]) == ("proposed", first["id"])
    [entry] = await _live(memory)                                   # nothing added, nothing replaced yet
    async with repository() as repo:
        assert (await repo.present(entry))["content"] == FIRST
        [proposal] = await _pending(memory, entry.id)
        assert (proposal.reason, proposal.candidate["content"]) == ("contradicts", OPPOSITE)
        await repo.resolve_proposal(proposal.id, accept=True, actor=USER, use_policy="local_only")
        assert (await repo.present(await repo.get(entry.id)))["content"] == OPPOSITE    # the newer one stays


async def test_dismissing_a_contradiction_keeps_the_older_entry(memory, judge):  # noqa: F811
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    first = await _write("remember", FIRST)
    out = await _write("remember", OPPOSITE)
    async with repository() as repo:
        await repo.resolve_proposal(out["proposal_id"], accept=False, actor=USER)
        assert (await repo.present(await repo.get(first["id"])))["content"] == FIRST
    assert len(await _live(memory)) == 1


async def test_no_answer_on_a_contradiction_stores_the_write_as_before(memory, judge):  # noqa: F811
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = None
    await _write("remember", FIRST)
    await _write("remember", OPPOSITE)
    assert len(await _live(memory)) == 2


async def test_a_global_experience_note_that_says_what_a_preference_says_merges_into_it(memory, judge):  # noqa: F811
    judge.answers["memory.same"] = _pair(FIRST, SAME)
    first = await _write("remember", FIRST)
    out = await _write("remember", SAME, entry={"kind": "learning"})        # an experience note
    assert out["id"] == first["id"]
    assert [entry.kind for entry in await _live(memory)] == ["preference"]


@pytest.fixture
def local_models(monkeypatch):
    from server.services import llm_factory

    async def local(db):
        return True
    monkeypatch.setattr(llm_factory, "memory_models_are_local", local)


async def _user_write(text):
    from server.api.companion import create_memory
    async with repository() as repo:
        return await create_memory(MemoryWrite(content=text, scope=MemoryScope(kind="global")), repo)


@pytest.mark.parametrize(("text", "reason"), [(SAME, "same_as_existing"), (OPPOSITE, "contradicts")])
async def test_the_users_own_write_that_repeats_or_contradicts_waits_never_merges(memory, judge, local_models,  # noqa: F811
                                                                                   text, reason):
    judge.answers["memory.same"] = _pair(FIRST, SAME)
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    first = await _user_write(FIRST)
    out = await _user_write(text)
    assert (out["status"], out["reason"], out["id"]) == ("proposed", reason, first["id"])
    [entry] = await _live(memory)
    async with repository() as repo:
        assert (await repo.present(entry))["content"] == FIRST          # the user's words wait; nothing is folded
        await repo.resolve_proposal(out["proposal_id"], accept=True, actor=USER, use_policy="local_only")
        assert (await repo.present(await repo.get(entry.id)))["content"] == text


async def test_the_users_write_is_stored_when_the_judge_does_not_answer_in_time(memory, judge, local_models,  # noqa: F811
                                                                              monkeypatch):
    await _user_write(FIRST)

    async def slow(*args, **kwargs):
        await asyncio.sleep(5)
    monkeypatch.setattr(memory_merge, "USER_WRITE_BUDGET_S", 0.05)
    from server.services import judgment
    monkeypatch.setattr(judgment, "judge", slow)
    out = await _user_write(SAME)
    assert out["status"] == "active" and len(await _live(memory)) == 2


async def test_the_import_asks_only_whether_it_is_the_same(memory, judge):  # noqa: F811
    from tests.server.test_inb2_about_you_direct import _ctx
    asked = []
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = lambda state: asked.append(state) or True
    await _write("remember", FIRST)
    assert await memory_merge.same_meaning(OPPOSITE, ctx=_ctx(), kind="preference", scope=MemoryScope(kind="global"),
                                           core=None, sensitive=False, contradictions=False) is None
    assert asked == []


@pytest.mark.parametrize(("text", "actor", "dated"), [
    ("Arslan 0.1.61 needs the sidecar restarted after an update", MemoryActor(origin="host"), True),
    ("On version 0.1.64 the export button moved to the menu", MemoryActor(origin="host"), True),
    ("The build machine runs macOS 15.2", MemoryActor(origin="host"), False),           # not an Arslan version
    ("Arslan 0.1.61 needs the sidecar restarted after an update", USER, False),          # the user's own words
])
async def test_a_note_that_names_an_arslan_version_leaves_the_context_after_a_while(memory, text, actor, dated):  # noqa: F811
    async with repository() as repo:
        out = await repo.create(MemoryWrite(content=text, kind="experience", scope=MemoryScope(kind="global")), actor)
        entry = await repo.get(out["id"])
    if not dated:
        assert entry.review_at is None
        return
    expected = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=VERSION_NOTE_REVIEW_DAYS)
    assert abs((entry.review_at - expected).total_seconds()) < 60
