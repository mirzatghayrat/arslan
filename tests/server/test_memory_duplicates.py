"""Duplicates (v0.1.66, plan :215): what MEM1 catches at write time, beyond "the same words".

1. A write that contradicts an active entry goes by its weight (test_note_levels.py): at the older one's level or above
   it takes its place, and the user's Undo puts that one back. A private one waits against it in "To sort".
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
from tests.server.test_inb2_about_you_direct import _ctx, _write, memory  # noqa: F401  (the fixture)
from tests.server.test_s64_0_outside_content_gaps import judge  # noqa: F401  (the fixture)
from tests.server.memory_outcome import became, version_of  # noqa: F401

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
async def test_a_contradiction_of_the_same_weight_replaces_the_older_entry(memory, judge, tool):  # noqa: F811
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    first = await _write(tool, FIRST)
    out = await _write(tool, OPPOSITE)
    assert ((await became(out)), out["id"], await version_of(out)) == ("active", first["id"], 2)
    [entry] = await _live(memory)
    async with repository() as repo:
        assert (await repo.present(entry))["content"] == OPPOSITE


async def test_a_private_contradiction_waits_and_the_users_yes_replaces_the_older_entry(memory, judge):  # noqa: F811
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    first = await _write("remember", FIRST)
    out = await _write("remember", OPPOSITE, entry={"sensitive": True}, ctx=_ctx(allow_sensitive=True))
    assert ((await became(out)), out["id"]) == ("proposed", first["id"])
    [entry] = await _live(memory)                                   # nothing added, nothing replaced yet
    async with repository() as repo:
        assert (await repo.present(entry))["content"] == FIRST
        [proposal] = await _pending(memory, entry.id)
        assert (proposal.reason, proposal.candidate["content"]) == ("contradicts", OPPOSITE)
        await repo.resolve_proposal(proposal.id, accept=True, actor=USER, use_policy="local_only",
                                    sensitive_acknowledged=True)
        assert (await repo.present(await repo.get(entry.id)))["content"] == OPPOSITE    # the newer one stays


async def test_dismissing_a_contradiction_keeps_the_older_entry(memory, judge):  # noqa: F811
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    first = await _write("remember", FIRST)
    await _write("remember", OPPOSITE, entry={"sensitive": True}, ctx=_ctx(allow_sensitive=True))
    [proposal] = await _pending(memory, first["id"])        # the model's answer carries no proposal id (#1064)
    async with repository() as repo:
        await repo.resolve_proposal(proposal.id, accept=False, actor=USER)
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


@pytest.mark.parametrize(("text", "actor", "kind", "dated"), [
    ("Arslan 0.1.61 needs the sidecar restarted after an update", MemoryActor(origin="host"), "experience", True),
    ("Arslan version 1.0.0 moved the export button to the menu", MemoryActor(origin="host"), "experience", True),
    ("Arslan v0.1.64 needs a restart after an update", MemoryActor(origin="host"), "experience", True),
    ("The router's version 0.9.3 drops idle links", MemoryActor(origin="host"), "experience", False),  # another product
    ("The build machine runs macOS 15.2 and Python v0.4.1", MemoryActor(origin="host"), "experience", False),
    ("Arslan 0.1.61 needs the sidecar restarted after an update", USER, "experience", False),         # the user's words
    ("The user tried Arslan 0.1.61 first", MemoryActor(origin="host"), "preference", False),          # not a note
])
async def test_a_note_that_names_an_arslan_version_leaves_the_context_after_a_while(memory, text, actor, kind,  # noqa: F811
                                                                                   dated):
    async with repository() as repo:
        out = await repo.create(MemoryWrite(content=text, kind=kind, scope=MemoryScope(kind="global")), actor)
        entry = await repo.get(out["id"])
    if not dated:
        assert entry.review_at is None
        return
    expected = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=VERSION_NOTE_REVIEW_DAYS)
    assert abs((entry.review_at - expected).total_seconds()) < 60


# -- #1058 review, round 1 --------------------------------------------------------------------------------

def _recording(judge, answers):  # noqa: F811
    """Every judge call, by point; `answers` maps point -> answer or function, as the fake judge takes them."""
    calls = []
    for point, answer in answers.items():
        judge.answers[point] = (lambda a, p: lambda state: calls.append((p, state)) or (a(state) if callable(a) else a))(
            answer, point)
    return calls


@pytest.fixture
def cloud_models(monkeypatch):
    from server.services import llm_factory

    async def cloud(db):
        return False
    monkeypatch.setattr(llm_factory, "memory_models_are_local", cloud)


async def _form(text, **fields):
    from server.api.companion import create_memory
    async with repository() as repo:
        return await create_memory(MemoryWrite(content=text, scope=MemoryScope(kind="global"), **fields), repo)


async def test_a_local_only_form_write_never_reaches_a_cloud_judge(memory, judge, cloud_models):  # noqa: F811
    await _form(FIRST, use_policy="cloud_allowed")
    calls = _recording(judge, {"memory.same": _pair(FIRST, SAME), "memory.contradicts": False})
    out = await _form(SAME)                                           # the form's default: local only
    assert calls == [] and out["status"] == "active"
    out = await _form(SAME, use_policy="cloud_allowed")               # positive control: one it may send
    assert calls and out["status"] == "proposed"


async def test_a_sensitive_form_write_is_never_judged(memory, judge, local_models):  # noqa: F811
    await _form(FIRST)
    calls = _recording(judge, {"memory.same": True, "memory.contradicts": True})
    out = await _form(SAME, sensitivity="sensitive", sensitive_acknowledged=True)
    assert calls == [] and out["status"] == "active"


async def test_a_credential_is_screened_before_any_judge_call(memory, judge):  # noqa: F811
    from tests.server.test_inb2_about_you_direct import _ctx
    await _write("remember", "The user's preferred API is the OpenAI one")
    calls = _recording(judge, {"memory.same": True, "memory.contradicts": True})
    token = "sk-" + "proj-" + "a1B2c3D4" * 4                         # token-shaped, built so no scanner reads a literal
    assert await memory_merge.same_meaning(f"The user's OpenAI api key: {token}",
                                           ctx=_ctx(), kind="preference", scope=MemoryScope(kind="global"),
                                           core=None, sensitive=False) is None
    assert calls == []


async def test_a_contradiction_keeps_the_reason_it_would_have_waited_for(memory, judge):  # noqa: F811
    """INB2: a sensitive write from a turn that read outside content waits as that; a contradiction says both."""
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    first = await _write("remember", FIRST)
    await _write("remember", OPPOSITE, outside=True, entry={"sensitive": True}, ctx=_ctx(allow_sensitive=True))
    [proposal] = await _pending(memory, first["id"])
    assert (proposal.reason, proposal.provenance.get("waits_because")) == ("contradicts", "external_seen")
    frames = [f for f in memory.frames if f["type"] == "memory_proposed"]
    assert frames and (frames[-1]["reason"], frames[-1]["waits_because"]) == ("contradicts", "external_seen")


async def test_the_proposals_list_names_both_reasons(memory, judge):  # noqa: F811
    from server.api.companion import memory_proposals
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    await _write("remember", FIRST)
    await _write("remember", OPPOSITE, outside=True, entry={"sensitive": True}, ctx=_ctx(allow_sensitive=True))
    async with repository() as repo:
        [row] = await memory_proposals(limit=200, offset=0, repo=repo)
    assert (row["reason"], row["waits_because"]) == ("contradicts", "external_seen")


async def test_an_entry_past_its_review_date_is_not_matched(memory, judge):  # noqa: F811
    from sqlalchemy import update
    judge.answers["memory.same"] = _pair(FIRST, SAME)
    first = await _write("remember", FIRST)
    async with memory() as session:
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == first["id"])
                              .values(review_at=datetime(2020, 1, 1)))
        await session.commit()
    out = await _write("remember", SAME)
    assert out["id"] != first["id"]                                   # a new entry, not merged into a hidden one


async def test_a_note_past_its_review_date_takes_no_room_in_the_set(memory, monkeypatch):  # noqa: F811
    from sqlalchemy import update
    from server.services import memory_tools_v2
    from server.services.memory_stats import core_budgets
    async with repository() as repo:
        old = await repo.create(MemoryWrite(content="x" * 50, kind="experience", core="notes",
                                            scope=MemoryScope(kind="global")), USER)
    async with memory() as session:
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == old["id"])
                              .values(review_at=datetime(2020, 1, 1)))
        await session.commit()
        assert (await core_budgets(session))["notes"]["used"] == 0
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "notes", ("experience", 55))
    out = await _write("memory_note", "Uses zsh", entry={"set": "notes"})
    assert out["ok"] is True                                          # 50 hidden + 8 new would not fit in 55


async def test_the_form_write_is_saved_when_its_check_is_slow_even_if_the_answer_would_be_yes(
        memory, local_models, monkeypatch):  # noqa: F811
    from server.services import judgment
    await _form(FIRST)

    async def slow_yes(*args, **kwargs):
        await asyncio.sleep(5)
        return judgment.Verdict(True, 0.99, 1)
    monkeypatch.setattr(memory_merge, "USER_WRITE_BUDGET_S", 0.05)
    monkeypatch.setattr(judgment, "judge", slow_yes)
    assert (await _form(SAME))["status"] == "active" and len(await _live(memory)) == 2


async def test_the_form_write_is_saved_when_its_check_fails(memory, local_models, monkeypatch):  # noqa: F811
    from server.services import judgment
    await _form(FIRST)

    async def broken(*args, **kwargs):
        raise RuntimeError("judge down")
    monkeypatch.setattr(judgment, "judge", broken)
    assert (await _form(SAME))["status"] == "active"


async def test_unattended_writes_leave_a_share_of_the_cap_for_the_users_own(memory, judge, local_models,  # noqa: F811
                                                                         monkeypatch):
    from server.services import judgment
    point = judgment.REGISTRY["memory.same"]

    async def spent(db, budget="judgment"):
        return int(point.daily_cap * memory_merge.UNATTENDED_CAP_SHARE)
    monkeypatch.setattr(judgment, "_tokens_today", spent)
    calls = _recording(judge, {"memory.same": _pair(FIRST, SAME), "memory.contradicts": False})
    await _write("remember", FIRST)
    await _write("remember", SAME)                                    # unattended: not asked past its share
    assert calls == []
    await _form(SAME)                                                 # the user's own: still asked
    assert calls


def test_contradicts_shares_the_same_budget_and_cap():
    from server.services import judgment
    same, contradicts = judgment.REGISTRY["memory.same"], judgment.REGISTRY["memory.contradicts"]
    assert (contradicts.budget, contradicts.daily_cap) == (same.budget, same.daily_cap)


async def test_a_write_asks_at_most_two_questions_of_each_of_the_nearest(memory, judge):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": False})   # six separate entries
    for n in range(6):
        await _write("remember", f"The user prefers short answers, case {n}")
    calls = _recording(judge, {"memory.same": False, "memory.contradicts": False})
    await _write("remember", "The user prefers short answers, again")
    assert len(calls) == 2 * memory_merge.NEAREST


async def test_kinds_are_crossed_only_for_global_entries(memory, judge):  # noqa: F811
    from tests.server.test_inb2_about_you_direct import _ctx
    async with memory() as session:
        from server.db.companion_models import Project
        session.add(Project(id="p-1", name="Game"))
        await session.commit()
    async with repository() as repo:
        await repo.create(MemoryWrite(content=FIRST, kind="experience", scope=MemoryScope(kind="project", id="p-1")),
                          USER)
    calls = _recording(judge, {"memory.same": True, "memory.contradicts": True})
    assert await memory_merge.same_meaning(SAME, ctx=_ctx(project_id="p-1"), kind="preference",
                                           scope=MemoryScope(kind="project", id="p-1"), core=None,
                                           sensitive=False) is None
    assert calls == []


async def test_a_contradicted_entry_that_is_not_active_takes_no_proposal(memory, judge):  # noqa: F811
    judge.answers["memory.same"] = False
    judge.answers["memory.contradicts"] = _pair(FIRST, OPPOSITE)
    first = await _write("remember", FIRST)
    async with repository() as repo:
        await repo.set_status(first["id"], (await version_of(first)), "paused", USER)
    out = await _write("remember", OPPOSITE)
    assert out["id"] != first["id"] and await _pending(memory, first["id"]) == []


async def test_a_yes_below_the_threshold_is_no_match(memory, monkeypatch):  # noqa: F811
    from server.services import judgment
    from tests.server.test_inb2_about_you_direct import _ctx
    await _write("remember", FIRST)

    async def unsure(point, state, **kwargs):
        return judgment.Verdict(True, judgment.REGISTRY[point].threshold - 0.01, 1)
    monkeypatch.setattr(judgment, "judge", unsure)
    assert await memory_merge.same_meaning(SAME, ctx=_ctx(), kind="preference", scope=MemoryScope(kind="global"),
                                           core=None, sensitive=False) is None
