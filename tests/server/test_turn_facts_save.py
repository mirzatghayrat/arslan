"""turn_facts.save_facts: what a turn noticed is stored as memory entries, through the repository alone.

v0.1.66 (memory merge): the v1 facts layer (memory_compat, the /facts routes) is gone; these tests moved here from
test_memory_compat.py and keep its gates."""
import dataclasses

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.companion_models import MemoryEntry, Project
from server.db.models import MemoryProposal, MemorySource, UsageLedger
from server.orchestrator import memory
from server.services import personal_context as pc
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository
from server.services.turn_facts import save_facts
from tests.server.memory_seed import active_contents, add_manual_fact
from tests.server.test_s64_0_outside_content_gaps import judge  # noqa: F401  (the fixture)
from tests.server.test_usage_ledger import _ReportingAdapter


@pytest.fixture
async def active_memory(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    return execution_db


async def test_extraction_cannot_claim_manual_authority(active_memory):
    facts = [{"content": "Use examples", "source": "manual"}]
    assert await save_facts(facts) == []                       # no trusted task context: nothing is stored
    with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True)):
        created = await save_facts(facts)
        assert created[0].status == "proposed"
        assert await memory.facts_text(include_sensitive=True) == ""
    assert await active_contents() == []


async def test_legacy_prompt_helper_obeys_trusted_task_scope(active_memory):
    await add_manual_fact("Use compact answers")
    assert await memory.facts_text(include_sensitive=True) == ""
    with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True, query="Answer the question")):
        assert "Use compact answers" in await memory.facts_text()
    with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a", no_memory=True)):
        assert await memory.facts_text(include_sensitive=True) == ""


async def test_extraction_honors_learning_and_secret_gates(active_memory):
    for controls in ({"no_learning": True}, {"temporary": True}):
        with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a", **controls)):
            assert await save_facts([{"content": "Remember this"}]) == []
    with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a")):
        assert await save_facts([{"content": "password=veryprivatevalue"}]) == []


async def test_a_near_duplicate_noticed_fact_is_not_saved_twice(active_memory):
    """D1 (0.1.55): two almost identical facts minutes apart were both saved."""
    ctx = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True, auto_activate_noticed=True)
    with pc.bind(ctx):
        first = await save_facts([{"content": "用户关注并比较 Hermes、OpenClaw 等各类 AI agent 的取舍"}])
        again = await save_facts([{"content": "用户关注并比较 Hermes、OpenClaw 等各类 AI agent 的取舍。"},
                                  {"content": "用户在做一款水利调度解谜游戏"}])
    assert len(first) == 1
    assert [f.content for f in again] == ["用户在做一款水利调度解谜游戏"]


async def test_a_noticed_fact_records_the_turn_it_came_from(active_memory):
    """B1 provenance: the conversation, message, run and task of the turn, from the bound context (the extractor's
    old `provenance=` argument was never stored, and is gone)."""
    message_id = await memory.add_message("conv-p", "user", "I like tea")
    ctx = pc.TaskMemoryContext(task_id="task-p", run_id="run-p", conversation_id="conv-p", model_is_local=True,
                               auto_activate_noticed=True, source_message_id=message_id)
    with pc.bind(ctx):
        [fact] = await save_facts([{"content": "The user likes tea"}])
    assert (fact.status, fact.content, fact.version) == ("active", "The user likes tea", 1)
    async with repository() as repo:
        [source] = (await repo.db.execute(select(MemorySource).where(MemorySource.entry_id == fact.entry_id))).scalars()
    assert source.source_kind == "extractor"
    assert source.source_ref == {"task_id": "task-p", "message_id": message_id, "conversation_id": "conv-p"}
    assert source.created_at is not None


async def test_a_project_conversations_fact_stays_in_that_project(active_memory):
    """The scope is the bound context's: a fact noticed in a project's conversation is that project's, never global."""
    async with active_memory() as db:
        db.add(Project(id="p-1", name="Game"))
        await db.commit()
    with pc.bind(pc.TaskMemoryContext(task_id="task-p", run_id="run-p", project_id="p-1", model_is_local=True,
                                      auto_activate_noticed=True)):
        [fact] = await save_facts([{"content": "The user names levels after rivers"}])
    async with active_memory() as db:
        entry = await db.get(MemoryEntry, fact.entry_id)
    assert (entry.scope_kind, entry.scope_id) == ("project", "p-1")


FIRST, SAME = "The user prefers short answers", "The user likes brief replies"


async def test_a_mem1_refresh_is_not_announced(active_memory, judge):  # noqa: F811
    """A write that only refreshes an older entry (MEM1) is not a new memory: announcing it ("remembered … [Undo]")
    would hand Undo the older entry's id, and Undo would delete the user's older memory."""
    judge.answers["memory.same"] = lambda state: {state["candidate"], state["existing"]} == {FIRST, SAME}
    ctx = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True, auto_activate_noticed=True)
    with pc.bind(ctx):
        [first] = await save_facts([{"content": FIRST}])
        assert await save_facts([{"content": SAME}]) == []
    assert first.status == "active" and await active_contents() == [FIRST]


async def test_a_proposal_a_merge_makes_is_announced_with_the_writes_own_sensitivity(active_memory, judge):  # noqa: F811
    """v0.1.66: memory_proposed's `sensitive` is the write's own (it used to be the older entry's), as its words are."""
    judge.answers["memory.same"] = lambda state: {state["candidate"], state["existing"]} == {FIRST, SAME}
    ctx = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True, auto_activate_noticed=True,
                               allow_sensitive=True)
    with pc.bind(ctx):
        [first] = await save_facts([{"content": FIRST}])
        [again] = await save_facts([{"content": SAME, "sensitive": True}])
    assert first.sensitive is False
    assert (again.status, again.entry_id, again.content, again.sensitive) == ("proposed", first.entry_id, SAME, True)
    assert again.proposal_id is not None


def test_the_wire_frame_keeps_what_undo_needs():
    """D1: the socket rebuilds event frames (ws/arslan._to_frame); fact_saved used to
    keep only the text, so the chat line had nothing to undo with."""
    from server.ws.arslan import _to_frame
    frame = _to_frame({"type": "fact_saved", "content": "你关注 Hermes", "sensitive": False,
                       "entry_id": "e-1", "version": 1})
    assert frame == {"type": "fact_saved", "content": "你关注 Hermes", "sensitive": False,
                     "entry_id": "e-1", "version": 1}
    # INB2: a waiting one keeps the proposal its two buttons answer, and why it waits.
    waiting = {"type": "memory_proposed", "content": "血压", "sensitive": True, "entry_id": "e-2", "version": 1,
               "proposal_id": 7, "reason": "sensitive"}
    assert _to_frame(waiting) == waiting


# -- a correction is not a repeat ----------------------------------------------------------------------
# A noticed fact is skipped unasked when its text is equal to one that is stored or already waits. Any other goes to
# the judge, where it may be asked. It used to be skipped at a text ratio of 0.85, or when one text contained the other.

NOTICED = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", conversation_id="c-a", model_is_local=True,
                               auto_activate_noticed=True)
ASKS_FIRST = dataclasses.replace(NOTICED, auto_activate_noticed=False)          # "Remember me" is off: a card for each
MONDAY, TUESDAY = "The weekly meeting is on Monday at 10", "The weekly meeting is on Tuesday at 10"
CHANGED = [
    (MONDAY, TUESDAY),
    ("每周一上午开例会", "每周五上午开例会"),
    ("Projects are built with Python 3.12", "Projects are built with Python 3.14"),
    ("The team budget is 2000 euros a month", "The team budget is 3000 euros a month"),
    ("喜欢用深色主题", "不喜欢用深色主题"),
    ("Prefers tabs over spaces", "No longer prefers tabs over spaces"),
]
BOTH_WAYS = CHANGED + [(new, old) for old, new in CHANGED]


async def _notice(*contents, ctx=NOTICED):
    with pc.bind(ctx):
        return await save_facts([{"content": content} for content in contents])


async def _cards(db):
    async with db() as session:
        return [(p.target_entry_id, p.reason, p.candidate["content"]) for p in await session.scalars(
            select(MemoryProposal).where(MemoryProposal.status == "pending"))]


@pytest.mark.parametrize(("old", "new"), BOTH_WAYS)
async def test_a_noticed_correction_takes_the_older_notes_place(active_memory, judge, old, new):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    [first] = await _notice(old)
    [said] = await _notice(new)
    assert (said.status, said.replaced, said.content, said.entry_id, said.version) == ("active", True, new, first.entry_id, 2)
    assert await _cards(active_memory) == [] and await active_contents() == [new]


async def test_with_remember_me_off_a_correction_waits_against_the_older_note(active_memory, judge):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    (old, new), [first] = (MONDAY, TUESDAY), await _notice(MONDAY)
    [said] = await _notice(new, ctx=ASKS_FIRST)
    assert (said.status, said.reason, said.content, said.entry_id) == ("proposed", "contradicts", new, first.entry_id)
    assert await _cards(active_memory) == [(first.entry_id, "contradicts", new)]
    assert await active_contents() == [old]                    # the older note is used until the user answers


@pytest.mark.parametrize("unanswered", ["memory.same", "memory.contradicts"])
@pytest.mark.parametrize(("old", "new"), BOTH_WAYS)
async def test_a_correction_nobody_judged_is_stored_as_any_new_fact(active_memory, judge, old, new, unanswered):  # noqa: F811
    judge.answers.update({"memory.same": False, unanswered: None})      # off, no model, a timeout, the daily cap
    await _notice(old)
    [said] = await _notice(new)
    assert (said.status, said.content) == ("active", new)
    assert await _notice(new) == await _notice(new) == []               # noticed again, turn after turn
    assert sorted(await active_contents()) == sorted([old, new]) and await _cards(active_memory) == []


@pytest.mark.parametrize("again", [MONDAY, f"  {MONDAY.upper()} ", f"{MONDAY}.", f"{MONDAY}。", f"{MONDAY} !"])
async def test_an_equal_text_is_skipped_unasked(active_memory, judge, again):  # noqa: F811
    asked = []
    judge.answers["memory.same"] = lambda state: asked.append(state)
    [first] = await _notice(MONDAY, again)                               # twice in one reply
    assert first.content == MONDAY and await _notice(again) == []        # and on a later turn
    assert await active_contents() == [MONDAY] and asked == []


async def test_a_longer_version_adds_to_a_note_and_a_shorter_one_does_not(active_memory, judge):  # noqa: F811
    short, long = "The user lives in Berlin", "The user lives in Berlin near the old airport"
    judge.answers["memory.same"] = lambda state: state["candidate"] == short     # it adds nothing to the longer one
    await _notice(long)
    assert await _notice(short) == [] and await active_contents() == [long]
    judge.answers["memory.same"] = False
    [said] = await _notice(f"{long}, with two cats")
    assert said.status == "active" and len(await active_contents()) == 2


async def test_a_waiting_correction_noticed_again_makes_no_second_card(active_memory, judge):  # noqa: F811
    asked = []
    judge.answers.update({"memory.same": False, "memory.contradicts": lambda state: asked.append(state) or True})
    [first] = await _notice(MONDAY)
    assert [len(await _notice(TUESDAY, ctx=ASKS_FIRST)) for _ in range(3)] == [1, 0, 0]
    assert await _notice(f"{TUESDAY}.") == []
    assert len(await _cards(active_memory)) == 1 and len(asked) == 1             # nor a judge call for each turn
    # The note was edited since: that card can no longer be accepted, so the correction waits against the new version.
    async with repository() as repo:
        await repo.revise(first.entry_id, first.version, MemoryWrite(content=f"{MONDAY} sharp", scope=MemoryScope(
            kind="global")), MemoryActor(origin="user"))
    [said] = await _notice(TUESDAY, ctx=ASKS_FIRST)
    assert (said.status, said.version) == ("proposed", first.version + 1)


async def _say_no(fact):
    async with repository() as repo:
        await repo.resolve_proposal(fact.proposal_id, accept=False, actor=MemoryActor(origin="user"))


async def test_a_no_to_a_correction_holds_for_those_words_against_that_note(active_memory, judge):  # noqa: F811
    asked = []
    judge.answers.update({"memory.same": False,
                          "memory.contradicts": lambda state: asked.append(state["candidate"]) or True})
    wednesday = "The weekly meeting is on Wednesday at 10"
    [first] = await _notice(MONDAY)
    [said] = await _notice(TUESDAY, ctx=ASKS_FIRST)
    await _say_no(said)
    assert await _notice(TUESDAY) == await _notice(f" {TUESDAY.lower()}.") == []       # noticed on the next two turns
    assert await _cards(active_memory) == [] and asked == [TUESDAY]
    [other] = await _notice(TUESDAY, wednesday, ctx=ASKS_FIRST)                                        # another correction is asked about
    assert (other.reason, other.content) == ("contradicts", wednesday) and asked == [TUESDAY, wednesday]
    async with repository() as repo:
        await repo.revise(first.entry_id, first.version, MemoryWrite(content=f"{MONDAY} sharp", scope=MemoryScope(
            kind="global")), MemoryActor(origin="user"))
    [again] = await _notice(TUESDAY, ctx=ASKS_FIRST)                                                   # the note is another one now
    assert (again.status, again.version) == ("proposed", first.version + 1)


async def test_two_corrections_refused_stay_refused_together(active_memory, judge):  # noqa: F811
    """A refused text that ended in a full stop holds without it too."""
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    wednesday = "The weekly meeting is on Wednesday at 10"
    await _notice(MONDAY)
    for refused in (f"{TUESDAY}.", wednesday):
        [said] = await _notice(refused, ctx=ASKS_FIRST)
        await _say_no(said)
    assert await _notice(TUESDAY, wednesday) == [] and await _cards(active_memory) == []


async def test_a_no_to_what_a_tool_wrote_does_not_silence_the_users_words(active_memory, judge):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    [first] = await _notice(MONDAY)
    async with repository() as repo:
        card = await repo.propose_over(first.entry_id, first.version, MemoryWrite(content=TUESDAY, scope=MemoryScope(
            kind="global")), MemoryActor(origin="host"), reason="contradicts")
        await repo.resolve_proposal(card["proposal_id"], accept=False, actor=MemoryActor(origin="user"))
    [said] = await _notice(TUESDAY)
    assert (said.replaced, said.content) == (True, TUESDAY)


async def _project(db):
    async with db() as session:
        session.add(Project(id="p-1", name="Game"))
        await session.commit()
    return dataclasses.replace(NOTICED, project_id="p-1")


@pytest.mark.parametrize("answered", [False, True], ids=["waiting", "refused"])
async def test_a_correction_in_one_scope_stops_nothing_in_another(active_memory, judge, answered):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    project = await _project(active_memory)
    await _notice(MONDAY)
    [said] = await _notice(TUESDAY, ctx=ASKS_FIRST)
    if answered:
        await _say_no(said)
    [there] = await _notice(TUESDAY, ctx=project)
    assert (there.status, there.content) == ("active", TUESDAY)


async def test_a_correction_of_a_note_that_is_no_longer_live_stops_nothing(active_memory, judge):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    [first] = await _notice(MONDAY)
    await _notice(TUESDAY, ctx=ASKS_FIRST)
    async with active_memory() as db:                          # set aside with its version unchanged
        (await db.get(MemoryEntry, first.entry_id)).status = "quarantined"
        await db.commit()
    [said] = await _notice(TUESDAY)
    assert (said.status, said.content) == ("active", TUESDAY)


@pytest.mark.parametrize("status", ["proposed", "paused"])
async def test_an_equal_text_of_a_waiting_or_turned_off_note_is_skipped_unasked(active_memory, judge, status):  # noqa: F811
    asked = []
    judge.answers["memory.same"] = lambda state: asked.append(state)
    [first] = await _notice(MONDAY)
    async with repository() as repo:
        await repo.set_status(first.entry_id, first.version, "paused", MemoryActor(origin="user"))
    if status == "proposed":
        async with active_memory() as db:
            (await db.get(MemoryEntry, first.entry_id)).status = status
            await db.commit()
    assert await _notice(f"{MONDAY}.") == [] and asked == [] and await active_contents() == []


# -- where the judge may not be asked ------------------------------------------------------------------
PRESSURE, PRESSURE_AGAIN = "Blood pressure is 140/90 most mornings", "Blood pressure is 140/90 in most mornings"


@pytest.mark.parametrize("refused", [False, True], ids=["waiting", "refused"])
async def test_a_sensitive_fact_reworded_makes_one_card(active_memory, judge, refused):  # noqa: F811
    """"Use private things too" is off, so the judge may not be asked whether it is the same."""
    sensitive = [{"content": PRESSURE, "sensitive": True}], [{"content": PRESSURE_AGAIN, "sensitive": True}]
    with pc.bind(NOTICED):
        [first] = await save_facts(sensitive[0])
        assert first.status == "proposed"
        if refused:
            await _say_no(first)
        assert await save_facts(sensitive[1]) == []
        [other] = await save_facts([{"content": "Takes a tablet against hay fever in spring", "sensitive": True}])
    assert other.status == "proposed" and await active_contents() == []


CLOUD = dataclasses.replace(NOTICED, model_is_local=False, cloud_memory_default=True)


async def _turned_off(text, **write) -> None:
    async with repository() as repo:
        note = await repo.create(MemoryWrite(content=text, scope=MemoryScope(kind="global"), **write),
                                 MemoryActor(origin="user"))
        await repo.set_status(note["id"], note["version"], "paused", MemoryActor(origin="user"))


async def test_a_turned_off_local_only_note_stays_off_in_a_cloud_conversation(active_memory, judge):  # noqa: F811
    await _turned_off("Prefers tabs over spaces in Python", use_policy="local_only")
    assert await _notice("Prefers tabs over spaces in Python code", ctx=CLOUD) == []
    assert await active_contents() == []


@pytest.mark.parametrize("status", ["waiting", "turned off"])
async def test_an_always_in_view_note_reworded_is_skipped(active_memory, judge, status):  # noqa: F811
    """The judge is never asked about those notes, so what he turned off came back active in other words."""
    short, reworded = "Prefers short replies in the morning", "Prefers short replies in the mornings"
    if status == "waiting":
        async with repository() as repo:
            await repo.create(MemoryWrite(content=short, scope=MemoryScope(kind="global"), core="about_you"),
                              MemoryActor(origin="extractor"))
    else:
        await _turned_off(short, core="about_you")
    assert await _notice(reworded) == []
    assert await active_contents() == []


async def test_a_turned_off_sensitive_note_noticed_as_an_ordinary_fact_stays_off(active_memory, judge):  # noqa: F811
    """Nothing in the words says sensitive, so the judge may be asked about the fact, but not beside that note."""
    await _turned_off("Goes to the clinic on Harbour Street", sensitivity="sensitive", sensitive_acknowledged=True)
    assert await _notice("Goes to the clinic in Harbour Street") == []
    assert await active_contents() == []


@pytest.mark.parametrize("in_use", [True, False], ids=["in use", "waiting"])
async def test_a_correction_noticed_in_a_turn_that_asks_to_remember_is_judged(active_memory, judge, in_use):  # noqa: F811
    """"Remember ..." is about the words he asks to keep, not about the other facts of that turn."""
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    [first] = await _notice(MONDAY, ctx=dataclasses.replace(NOTICED, auto_activate_noticed=in_use))
    assert first.status == ("active" if in_use else "proposed")
    [said] = await _notice(TUESDAY, ctx=dataclasses.replace(NOTICED, explicit_save_ref="message:7",
                                                            explicit_save_digest="d" * 64))
    # Only a note in use is replaced: beside a waiting one the correction is stored as a new note.
    assert (said.status, said.content, said.replaced) == ("active", TUESDAY, in_use)


async def test_a_near_equal_text_is_only_skipped_where_the_judge_may_not_be_asked(active_memory, judge):  # noqa: F811
    """A turned-off note the judge may be shown goes to it, and one in use never stops a rewording."""
    judge.answers["memory.same"] = None                        # asked, no answer
    await _turned_off("Prefers tabs over spaces in Python", use_policy="cloud_allowed")
    [said] = await _notice("Prefers tabs over spaces in Python code", ctx=CLOUD)
    assert said.status == "active"
    async with repository() as repo:
        await repo.create(MemoryWrite(content=MONDAY, scope=MemoryScope(kind="global"), use_policy="local_only"),
                          MemoryActor(origin="user"))
    [said] = await _notice(TUESDAY, ctx=CLOUD)
    assert (said.status, said.content) == ("active", TUESDAY)


@pytest.mark.parametrize("erase", ["delete", "undo"])
async def test_what_a_no_keeps_is_a_digest_and_goes_with_the_note(active_memory, judge, erase):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    ctx = dataclasses.replace(NOTICED, source_message_id=77)
    [first] = await _notice(MONDAY, ctx=ctx)
    [said] = await _notice(TUESDAY, ctx=ASKS_FIRST)
    await _say_no(said)

    async def row():
        async with active_memory() as db:
            return await db.get(MemoryProposal, said.proposal_id)
    kept = await row()
    assert kept.provenance["source_kind"] == "extractor"               # who proposed it stays
    assert kept.candidate is None and len(kept.provenance["refused"]) == 64 and "tuesday" not in str(vars(kept)).lower()
    async with repository() as repo:
        if erase == "delete":
            await repo.delete_entry(first.entry_id, first.version, MemoryActor(origin="user"))
        else:
            assert await repo.forget_turns("c-a", {77}, set()) == 1
    assert (await row()).provenance is None


async def test_the_judges_calls_for_a_noticed_fact_are_in_the_usage(active_memory, monkeypatch):
    """Under their own name, beside the noticing step's, and counted against their daily cap."""
    from server.api.usage import usage_summary
    from server.services import judgment, llm_factory

    async def model():
        return _ReportingAdapter(content='{"answer": false, "p": 0.99}')         # 100 in, 40 out

    async def local(_db):
        return True
    monkeypatch.setattr(judgment, "_adapter", model)
    monkeypatch.setattr(llm_factory, "memory_models_are_local", local)
    await _notice(MONDAY)
    await _notice(TUESDAY)
    async with active_memory() as db:
        rows = (await db.scalars(select(UsageLedger))).all()
        assert await judgment._tokens_today(db, "judgment.memory_same") == 280
    assert [(r.scope, r.conversation_id, r.tokens_total) for r in rows] == [("judgment.memory_same", "c-a", 140)] * 2
    assert [(r.scope, r.tokens_total) for r in (await usage_summary("7d")).rows] == [("judgment.memory_same", 280)]
