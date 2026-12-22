"""Arslan editing its own notes (memory_note).

1. A turn that edits a note it was shown goes on: the task's own edit moves its own registered version
   (`TaskRuntime.memory_edited`), and nothing else does. Any other change to a shown entry still stops the next
   request (test_memory_inflight_revocation.py).
2. The review date follows an edit's text by the rule a new note's does; a date the user set stays, and so do the
   entry's start and expiry.
"""
import asyncio
import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import insert, select, update

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from arslan.llm.adapter import LLMAdapter
from server.db.companion_models import MemoryEntry, MemoryRevision
from server.db.models import ArslanMessage, MemoryProposal, ProviderConfig, Setting
from server.orchestrator import arslan, memory, tool_loop, turn_replay, untrusted
from server.orchestrator.tool_caller import ToolCaller, reset_caller, set_caller
from server.services import knowledge, memory_repository, memory_tools_v2, personal_context as pc, task_context, task_service
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import VERSION_NOTE_REVIEW_DAYS, repository
from server.services.task_repository import TaskError

USER = MemoryActor(origin="user")
GLOBAL = MemoryScope(kind="global")
OLD, NEW = "Homebrew lives in /usr/local", "Homebrew lives in /opt/homebrew"


@pytest.fixture
async def store(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    async with execution_db() as db:
        await db.execute(insert(ProviderConfig).values(label="Synthetic", provider="ollama", model="fixture",
            base_url="http://127.0.0.1:11434/v1", api_key="", is_primary=True))
        await db.commit()
    return execution_db


async def _note(text=OLD, **fields):
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=text, kind="experience", scope=GLOBAL, core="notes", **fields),
                                 USER)


def _calls(*calls):
    return {"choices": [{"message": {"content": "", "tool_calls": [
        {"id": f"call-{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        for i, (name, args) in enumerate(calls)]}}]}


@pytest.fixture
def turn(store, monkeypatch):
    """A whole chat turn (memory block, tool loop, task checkpoints) with a scripted model; returns the requests sent.
    A step is the model's answer, or a coroutine function run as the request arrives that returns it."""
    async def handler(request):
        run.requests.append(json.loads(request.content))
        step = run.steps.pop(0) if run.steps else None
        step = await step() if callable(step) else step
        return httpx.Response(200, json=step or {"choices": [{"message": {"content": "Done."}}]})
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**{**kw, "transport": httpx.MockTransport(handler)}))
    adapter = LLMAdapter("openai", "fixture", base_url="https://model-fixture.invalid")

    async def empty(*args, **kwargs):
        return []

    async def wired():
        return [{"key": key, "description": key} for key in ("memory_note", "remember", "recall")]
    monkeypatch.setattr(knowledge, "retrieve_scoped", empty)
    monkeypatch.setattr(arslan, "_arslan_tools", wired)
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)

    async def run(*steps, conversation="own-edit", events=None):
        run.steps, run.requests = list(steps), []

        @task_context.scoped_turn
        async def body(conversation_id, user_message, emit):
            task_context.source_message(await memory.add_message(conversation_id, "user", user_message))
            return await arslan._handle_answer(conversation_id, user_message, emit)
        await body(conversation, "Homebrew moved, fix your note", (events if events is not None else []).append)
        return run.requests
    return run


async def _stored(entry_id):
    async with repository() as repo:
        return await repo.present(await repo.get(entry_id))


async def test_a_turn_that_replaces_a_note_it_was_shown_goes_on(turn):
    note = await _note()
    sent = await turn(_calls(("memory_note", {"action": "replace", "set": "notes", "id": note["id"], "text": NEW})))
    assert f"[{note['id']} v1] {OLD}" in json.dumps(sent[0])
    stored = await _stored(note["id"])
    assert (stored["version"], stored["content"], stored["status"]) == (2, NEW, "active")
    assert len(sent) == 2


# -- the whole turn, with a scripted model ------------------------------------------------------------------------

def _replace(note, text):
    return "memory_note", {"action": "replace", "set": "notes", "id": note["id"], "text": text}


async def test_a_turn_that_removes_a_note_it_was_shown_goes_on(turn):
    note = await _note()
    sent = await turn(_calls(("memory_note", {"action": "remove", "set": "notes", "id": note["id"]})))
    assert (await _stored(note["id"]))["core"] is None and len(sent) == 2


async def test_a_turn_that_edits_the_same_note_again_and_again_goes_on(turn):
    note = await _note()
    sent = await turn(_calls(_replace(note, NEW), _replace(note, "Homebrew is in /opt")),
                      _calls(_replace(note, "Homebrew is gone")))
    stored = await _stored(note["id"])
    assert (stored["version"], stored["content"]) == (4, "Homebrew is gone") and len(sent) == 3


async def test_a_turn_that_keeps_a_shown_learning_in_view_goes_on(turn):
    """An add of the words of an entry outside the set edits that entry (`create` -> `revise`)."""
    async with repository() as repo:
        shown = await repo.create(MemoryWrite(content=OLD, kind="experience", scope=GLOBAL), USER)
    sent = await turn(_calls(("memory_note", {"action": "add", "set": "notes", "text": OLD})))
    assert f"[{shown['id']} v1] {OLD}" in json.dumps(sent[0])
    stored = await _stored(shown["id"])
    assert (stored["version"], stored["core"]) == (2, "notes") and len(sent) == 2


async def test_remembers_supersede_of_a_shown_learning_waits_and_the_turn_goes_on(turn):
    async with repository() as repo:
        shown = await repo.create(MemoryWrite(content=OLD, kind="experience", scope=GLOBAL), USER)
    sent = await turn(_calls(("remember", {"action": "supersede", "kind": "learning", "content": NEW,
                                           "target_id": f"[{shown['id']} v1]"})))
    async with repository() as repo:
        waiting = (await repo.db.scalars(select(MemoryProposal.candidate))).all()
    assert [candidate["content"] for candidate in waiting] == [NEW]
    assert (await _stored(shown["id"]))["version"] == 1 and len(sent) == 2


async def _the_user(change, entry_id):
    """One thing the user does to an entry, on its version now."""
    from server.db import session as db_session
    async with repository() as repo:
        entry = await repo.get(entry_id)
        if change == "edits":
            await repo.revise(entry_id, entry.version, MemoryWrite(content="Homebrew is not on this Mac",
                                                                   kind="experience", scope=GLOBAL), USER)
        elif change == "pauses":
            await repo.set_status(entry_id, entry.version, "paused", USER)
        elif change == "deletes":
            await repo.delete_entry(entry_id, entry.version, USER)
    if change == "turns the switch off":
        async with db_session.AsyncSessionLocal() as db:
            await db.merge(Setting(key="sensitive_memory_in_conversations", value="false"))
            await db.commit()


@pytest.mark.parametrize("change", ["edits", "pauses", "deletes"])
async def test_the_users_change_after_arslans_own_edit_in_the_same_turn_still_stops_it(turn, change):
    note = await _note()

    async def then_the_user():
        await _the_user(change, note["id"])
        return _calls(("recall", {"query": "homebrew"}))
    events = []
    with pytest.raises(TaskError, match="task_memory_changed"):
        await turn(_calls(_replace(note, NEW)), then_the_user, events=events)
    assert len(turn.requests) == 2          # the one after Arslan's own edit went out; none after the user's change
    assert any(e.get("phase") == "waiting_user" and e.get("pause_reason") == "task_memory_changed" for e in events)


async def test_later_turns_go_on_after_an_edit_and_hold_the_note_as_it_is_now(turn, store):
    """The turn that edited is stored as text only (turn_replay.capture keeps no turn that used a memory tool). A later one
    replayed natively registers its entries with the turn (turn_replay.watch), and an own edit moves those too."""
    note = await _note()
    await turn(_calls(_replace(note, NEW)))
    sent = await turn()
    assert OLD not in json.dumps(sent[0]) and f"[{note['id']} v2] {NEW}" in json.dumps(sent[0])
    async with store() as db:
        stored = [turn_replay.parsed(row) for row in await db.scalars(
            select(ArslanMessage.native_turn).where(ArslanMessage.native_turn.is_not(None)).order_by(ArslanMessage.id))]
    assert [item[1] for native in stored for item in native["receipt"]["memory"]["items"]] == [2]
    sent = await turn(_calls(_replace(note, "Homebrew is gone")))
    assert json.dumps(sent[0]).count(f"[{note['id']} v2]") == 2         # its own block, and the last turn's natively
    assert len(sent) == 2 and (await _stored(note["id"]))["version"] == 3


# -- what one task holds ------------------------------------------------------------------------------------------

def _ctx(task="task-a", **fields):
    return pc.TaskMemoryContext(**{"task_id": task, "run_id": f"run-{task}", "conversation_id": f"talk-{task}",
                                   "model_is_local": True, **fields})


@contextmanager
def _host():
    seen, token = untrusted.track_turn(), set_caller(ToolCaller(actor="host", spawn_id=None, conversation_id="c1"))
    try:
        yield
    finally:
        reset_caller(token)
        untrusted.end_turn(seen)


async def _in_task(body, ctx=None):
    """`body(runtime)` inside a running task that was shown its memory block."""
    async def function(conversation, message, emit):
        await pc.record(await pc.assemble("homebrew"))
        with _host():
            await body(task_service.current())
    ctx = ctx or _ctx()
    with pc.bind(ctx):
        await task_service.run_turn(function, ctx.conversation_id, "Fix the note", lambda event: None)


async def _edits(entry_id, text=NEW):
    from server.registry.memory_executors import MemoryNoteExecutor
    out = await MemoryNoteExecutor().execute({"action": "replace", "set": "notes", "id": entry_id, "text": text})
    assert out["ok"], out


def _held(runtime):
    return {ref for refs in runtime.memory_dependencies.values() for ref in refs}


async def _stopped(runtime):
    with pytest.raises(TaskError, match="task_memory_changed"):
        await runtime.check_memory()


async def test_the_users_edit_just_before_arslans_own_still_stops_the_task(store):
    """Arslan's edit then replaces a version the task was never shown: nothing it holds moves."""
    note = await _note()

    async def body(runtime):
        await _the_user("edits", note["id"])
        await _edits(note["id"])
        assert (await _stored(note["id"]))["version"] == 3 and _held(runtime) == {(note["id"], 1)}
        await _stopped(runtime)
    await _in_task(body)


async def test_an_edit_that_waits_for_the_user_moves_nothing_and_their_yes_stops_the_task(store):
    note = await _note()

    async def body(runtime):
        untrusted.mark_external()
        await _edits(note["id"])
        assert (await _stored(note["id"]))["version"] == 1 and _held(runtime) == {(note["id"], 1)}
        await runtime.check_memory()                                    # nothing changed: the turn goes on
        async with repository() as repo:
            proposal = await repo.db.scalar(select(MemoryProposal.id).where(MemoryProposal.status == "pending"))
            await repo.resolve_proposal(proposal, accept=True, actor=USER)
        await _stopped(runtime)                                         # the user's change, not the task's
    await _in_task(body)


async def test_an_edit_that_is_refused_moves_nothing(store):
    note = await _note()
    await _note(NEW)

    async def body(runtime):
        from server.registry.memory_executors import MemoryNoteExecutor
        held = _held(runtime)
        out = await MemoryNoteExecutor().execute({"action": "replace", "set": "notes", "id": note["id"], "text": NEW})
        assert out["code"] == "memory_already_stored" and _held(runtime) == held
        await runtime.check_memory()
    await _in_task(body)


@pytest.mark.parametrize("lands", [{"use_policy": "local_only"}, {"sensitivity": "sensitive"}])
async def test_an_own_edit_that_leaves_the_note_out_of_this_turns_reach_still_stops_it(store, monkeypatch, lands):
    note = await _note(use_policy="cloud_allowed")
    decide = memory_repository.decide_write

    async def body(runtime):
        monkeypatch.setattr(memory_repository, "decide_write", lambda *args: replace(decide(*args), **lands))
        await _edits(note["id"])
        assert _held(runtime) == {(note["id"], 2)}
        await _stopped(runtime)
    await _in_task(body, _ctx(model_is_local=False, cloud_memory_default=True))


async def test_the_sensitive_switch_turned_off_after_an_own_edit_still_stops_the_task(store):
    note = await _note()
    async with repository() as repo:
        await repo.create(MemoryWrite(content="The Homebrew backup is about a diagnosis", scope=GLOBAL,
                                      sensitivity="sensitive", sensitive_acknowledged=True), USER)
    async with store() as db:
        await db.merge(Setting(key="sensitive_memory_in_conversations", value="true"))
        await db.commit()

    async def body(runtime):
        await _edits(note["id"])
        await runtime.check_memory()
        await _the_user("turns the switch off", note["id"])
        await _stopped(runtime)
    await _in_task(body, _ctx(allow_sensitive=True))


async def test_one_tasks_edit_never_moves_what_another_running_task_holds(store):
    note = await _note()
    b_shown, a_edited = asyncio.Event(), asyncio.Event()

    async def a(runtime):
        await b_shown.wait()
        await _edits(note["id"])
        await runtime.check_memory()
        a_edited.set()

    async def b(runtime):
        b_shown.set()
        await a_edited.wait()
        assert _held(runtime) == {(note["id"], 1)}
        await _stopped(runtime)
    async with asyncio.timeout(20):
        await asyncio.gather(_in_task(a), _in_task(b, _ctx("task-b")))


async def test_an_edit_made_under_another_tasks_context_moves_nothing(store):
    note = await _note()

    async def body(runtime):
        with pc.bind(_ctx("task-b")):
            await _edits(note["id"])
        assert _held(runtime) == {(note["id"], 1)}
        await _stopped(runtime)
    await _in_task(body)


# -- the review date ----------------------------------------------------------------------------------------------

DATED, DATED_TOO, UNDATED = ("Arslan 0.1.61 needs a restart after an update", "Arslan 0.1.67 needs two restarts",
                             "The sidecar needs a restart after an update")
#: Far from the rule's date, as the Memory API takes it.
CHOSEN = datetime(2031, 5, 1, tzinfo=UTC)


async def _tool(name="memory_note", *, external=False, **args):
    with pc.bind(_ctx()), _host():
        if external:
            untrusted.mark_external()
        out = await getattr(memory_tools_v2, {"memory_note": "note", "remember": "remember"}[name])(
            args, ToolCaller(actor="host", spawn_id=None, conversation_id="c1"))
    assert out["ok"], out
    return out["id"]


async def _arslans_note(store, text=DATED, *, days_ago=5):
    """A note Arslan wrote `days_ago`, dated by the rule then."""
    entry_id = await _tool(action="add", set="notes", text=text)
    past = timedelta(days=days_ago)
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        entry.created_at -= past
        if entry.review_at:
            entry.review_at -= past
        for revision in await db.scalars(select(MemoryRevision).where(MemoryRevision.entry_id == entry_id)):
            revision.created_at -= past
        await db.commit()
    return entry_id


async def _review(store, entry_id):
    async with store() as db:
        return (await db.get(MemoryEntry, entry_id)).review_at


def _fresh(date):
    due = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=VERSION_NOTE_REVIEW_DAYS)
    return date is not None and abs((date - due).total_seconds()) < 60


async def _accept(store, entry_id):
    async with repository() as repo:
        proposal = await repo.db.scalar(select(MemoryProposal.id).where(
            MemoryProposal.target_entry_id == entry_id, MemoryProposal.status == "pending"))
        assert proposal is not None
        await repo.resolve_proposal(proposal, accept=True, actor=USER)


@pytest.mark.parametrize("waits", [False, True])
@pytest.mark.parametrize(("before", "after", "dated"), [
    (DATED, DATED_TOO, True), (DATED, UNDATED, False), (UNDATED, DATED, True), (UNDATED, NEW, False)])
async def test_an_edits_review_date_follows_its_words(store, before, after, dated, waits):
    """Taking effect at once, or by the user's yes to the proposal."""
    entry_id = await _arslans_note(store, before)
    await _tool(external=waits, action="replace", set="notes", id=entry_id, text=after)
    if waits:
        old = await _review(store, entry_id)
        assert (old is not None) == (before == DATED) and not _fresh(old)          # nothing changes before the yes
        await _accept(store, entry_id)
    assert (await _stored(entry_id))["content"] == after
    date = await _review(store, entry_id)
    assert _fresh(date) if dated else date is None


async def test_a_note_taken_out_of_view_still_expires(store):
    entry_id = await _arslans_note(store)
    await _tool(action="remove", set="notes", id=entry_id)
    assert _fresh(await _review(store, entry_id))


@pytest.mark.parametrize("waits", [False, True])
@pytest.mark.parametrize("before", [DATED, UNDATED])
@pytest.mark.parametrize("after", [DATED_TOO, NEW])
async def test_a_date_the_user_set_stays_through_arslans_edits(store, before, after, waits):
    entry_id = await _arslans_note(store, before)
    async with repository() as repo:
        await repo.revise(entry_id, 1, MemoryWrite(content=before, kind="experience", scope=GLOBAL, core="notes",
                                                   review_at=CHOSEN), USER)
    for text in (after, before):
        await _tool(external=waits, action="replace", set="notes", id=entry_id, text=text)
        if waits:
            await _accept(store, entry_id)
        assert await _review(store, entry_id) == CHOSEN.replace(tzinfo=None)


async def test_a_date_the_user_set_two_weeks_out_is_still_theirs(store):
    """As far from their edit as the rule's date is from Arslan's."""
    entry_id = await _arslans_note(store)
    chosen = datetime.now(UTC) + timedelta(days=VERSION_NOTE_REVIEW_DAYS)
    async with repository() as repo:
        await repo.revise(entry_id, 1, MemoryWrite(content=DATED, kind="experience", scope=GLOBAL, core="notes",
                                                   review_at=chosen), USER)
    await _tool(action="replace", set="notes", id=entry_id, text=UNDATED)
    assert await _review(store, entry_id) == chosen.replace(tzinfo=None)


async def test_the_users_own_words_against_an_older_note_are_not_dated(store):
    from types import SimpleNamespace
    note = await _note(UNDATED)
    async with repository() as repo:
        await repo.place(SimpleNamespace(id=note["id"], version=1, relation="contradicts"),
                         MemoryWrite(content=DATED, kind="experience", scope=GLOBAL), USER)
    await _accept(store, note["id"])
    assert (await _stored(note["id"]))["content"] == DATED and await _review(store, note["id"]) is None


@pytest.mark.parametrize(("after", "dated"), [(DATED_TOO, True), (UNDATED, False)])
async def test_remembers_supersede_follows_the_same_rule(store, after, dated):
    """It carried the entry's old date over, whatever the new words name."""
    entry_id = await _arslans_note(store)
    async with store() as db:
        await db.execute(update(MemoryRevision).values(structured_value={}))        # a learning outside the sets
        await db.commit()
    await _tool("remember", action="supersede", kind="learning", target_id=f"[{entry_id} v1]", content=after)
    await _accept(store, entry_id)
    date = await _review(store, entry_id)
    assert _fresh(date) if dated else date is None


@pytest.mark.parametrize("relation", ["same", "contradicts"])
@pytest.mark.parametrize("users_date", [False, True])
async def test_words_that_wait_against_an_older_note_carry_their_date(store, relation, users_date):
    """MEM1 and its contradictions (`MemoryRepository.place`): the user's yes puts those words on the older note."""
    from types import SimpleNamespace
    note = await _note(UNDATED, **({"review_at": CHOSEN} if users_date else {}))
    async with repository() as repo:
        out = await repo.place(SimpleNamespace(id=note["id"], version=1, relation=relation),
                               MemoryWrite(content=DATED, kind="experience", scope=GLOBAL, core="notes"),
                               MemoryActor(origin="host"))
        assert out["status"] == "proposed"
    await _accept(store, note["id"])
    date = await _review(store, note["id"])
    assert date == CHOSEN.replace(tzinfo=None) if users_date else _fresh(date)


async def test_the_users_own_edit_and_yes_keep_the_date_they_carry_and_arslans_next_edit_reads_it_as_the_rules(store):
    """The Memory page sends an entry's date back unchanged, whatever the new words say; a yes keeps a new note's. That
    makes neither one a date the user set."""
    entry_id = await _arslans_note(store)
    rule = await _review(store, entry_id)
    async with repository() as repo:
        await repo.revise(entry_id, 1, MemoryWrite(content=DATED + ", mostly", kind="experience", scope=GLOBAL,
                                                   core="notes", review_at=rule.replace(tzinfo=UTC)), USER)
        assert (await repo.get(entry_id)).review_at == rule
        await repo.revise(entry_id, 2, MemoryWrite(content=DATED + ", always", kind="experience", scope=GLOBAL,
                                                   core="notes"), USER)
        assert (await repo.get(entry_id)).review_at is None                 # a write of theirs with no date has none
        await repo.revise(entry_id, 3, MemoryWrite(content=DATED + ", mostly", kind="experience", scope=GLOBAL,
                                                   core="notes", review_at=rule.replace(tzinfo=UTC)), USER)
    await _tool(action="replace", set="notes", id=entry_id, text=UNDATED)
    assert await _review(store, entry_id) is None
    # a proposal's date, once the user said yes to it: the rule's too
    await _tool(external=True, action="replace", set="notes", id=entry_id, text=DATED)
    await _accept(store, entry_id)
    assert _fresh(await _review(store, entry_id))
    await _tool(action="replace", set="notes", id=entry_id, text=UNDATED)
    assert await _review(store, entry_id) is None


@pytest.mark.parametrize("way", ["replace", "replace, waiting", "remove", "supersede", "same", "contradicts"])
async def test_arslans_edit_keeps_the_start_and_expiry_of_the_note(store, way):
    """The Memory API sets both (and the v2 migration a start). A lost expiry kept a note the user wanted gone."""
    from types import SimpleNamespace
    start, end = datetime(2026, 1, 1, tzinfo=UTC), datetime(2032, 1, 1, tzinfo=UTC)
    in_view = {} if way == "supersede" else {"core": "notes"}
    async with repository() as repo:
        note = await repo.create(MemoryWrite(content=UNDATED, kind="experience", scope=GLOBAL, valid_from=start,
                                             expires_at=end, **in_view), USER)
    waits = way not in ("replace", "remove")
    if way in ("same", "contradicts"):
        async with repository() as repo:
            await repo.place(SimpleNamespace(id=note["id"], version=1, relation=way),
                             MemoryWrite(content=NEW, kind="experience", scope=GLOBAL, core="notes"),
                             MemoryActor(origin="host"))
    elif way == "supersede":
        await _tool("remember", action="supersede", kind="learning", target_id=f"[{note['id']} v1]", content=NEW)
    else:
        await _tool(external=waits, action=way.split(",")[0], set="notes", id=note["id"], text=NEW)
    if waits:
        await _accept(store, note["id"])
    async with store() as db:
        entry = await db.get(MemoryEntry, note["id"])
        assert (entry.version, entry.valid_from, entry.expires_at) == (
            2, start.replace(tzinfo=None), end.replace(tzinfo=None))


@pytest.mark.parametrize("waits", [False, True])
async def test_the_users_undated_words_stay_undated_when_arslan_takes_them_out_of_view(store, waits):
    """They name a version, but the user wrote them: the rule never dated them. Arslan's own new words are dated."""
    note = await _note(DATED)
    assert await _review(store, note["id"]) is None
    await _tool(external=waits, action="remove", set="notes", id=note["id"])
    if waits:
        await _accept(store, note["id"])
    stored = await _stored(note["id"])
    assert (stored["version"], stored["content"], stored["core"], stored["review_at"]) == (2, DATED, None, None)


async def _proposed_ago(store, entry_id, past):
    """As if the waiting proposal, and the entry when it is waiting itself, had been written `past` ago."""
    async with store() as db:
        proposal = await db.scalar(select(MemoryProposal).where(MemoryProposal.target_entry_id == entry_id,
                                                                MemoryProposal.status == "pending"))
        proposal.created_at -= past
        if proposal.candidate is not None:
            due = proposal.candidate["review_at"]
            proposal.candidate = {**proposal.candidate, "review_at": due and (
                datetime.fromisoformat(due.replace("Z", "+00:00")) - past).isoformat()}
        else:
            entry = await db.get(MemoryEntry, entry_id)
            entry.created_at, entry.review_at = entry.created_at - past, entry.review_at - past
            for revision in await db.scalars(select(MemoryRevision).where(MemoryRevision.entry_id == entry_id)):
                revision.created_at -= past
        await db.commit()


@pytest.mark.parametrize("before", [DATED, UNDATED])
@pytest.mark.parametrize("way", ["replace", "supersede", "same", "contradicts", "add"])
async def test_a_yes_two_weeks_later_dates_the_words_from_the_yes(store, way, before):
    """The note is in view after the yes, and Arslan's next edit still reads that date as the rule's."""
    from types import SimpleNamespace
    if way == "add":                                            # a new note that waits: the proposal has no candidate
        entry_id = await _tool(external=True, action="add", set="notes", text=DATED_TOO)
    else:
        entry_id = await _arslans_note(store, before)
    if way == "replace":
        await _tool(external=True, action="replace", set="notes", id=entry_id, text=DATED_TOO)
    elif way == "supersede":
        async with store() as db:
            await db.execute(update(MemoryRevision).values(structured_value={}))
            await db.commit()
        await _tool("remember", action="supersede", kind="learning", target_id=f"[{entry_id} v1]", content=DATED_TOO)
    elif way != "add":
        async with repository() as repo:
            await repo.place(SimpleNamespace(id=entry_id, version=1, relation=way),
                             MemoryWrite(content=DATED_TOO, kind="experience", scope=GLOBAL, core="notes"),
                             MemoryActor(origin="host"))
    await _proposed_ago(store, entry_id, timedelta(days=VERSION_NOTE_REVIEW_DAYS + 1))
    await _accept(store, entry_id)
    stored = await _stored(entry_id)
    assert (stored["content"], stored["status"]) == (DATED_TOO, "active") and _fresh(await _review(store, entry_id))
    assert entry_id in (await pc.assemble("arslan restarts", context=_ctx())).text
    async with repository() as repo:
        entry = await repo.get(entry_id)
        await repo.revise(entry_id, entry.version, MemoryWrite(content=NEW, kind="experience", scope=GLOBAL),
                          MemoryActor(origin="host", auto_activate_own_notes=True))
    assert (await _stored(entry_id))["content"] == NEW and await _review(store, entry_id) is None


async def test_a_no_to_a_proposal_doesnt_make_the_users_date_the_rules(store):
    """The user says no and, in the same minute, picks two weeks for the note."""
    note = await _note(UNDATED)
    await _tool(external=True, action="replace", set="notes", id=note["id"], text=DATED)
    async with store() as db:
        proposal = await db.scalar(select(MemoryProposal))
        proposal.created_at -= timedelta(days=1)
        await db.commit()
    chosen = datetime.now(UTC) + timedelta(days=VERSION_NOTE_REVIEW_DAYS)
    async with repository() as repo:
        await repo.resolve_proposal(proposal.id, accept=False, actor=USER)
        await repo.revise(note["id"], 1, MemoryWrite(content=UNDATED, kind="experience", scope=GLOBAL, core="notes",
                                                     review_at=chosen), USER)
    await _tool(action="replace", set="notes", id=note["id"], text=NEW)
    assert await _review(store, note["id"]) == chosen.replace(tzinfo=None)


async def test_the_users_own_proposal_isnt_dated_at_their_yes(store):
    """Its words are theirs, its dates as they were proposed. Two weeks out is still the user's date after that yes."""
    from types import SimpleNamespace
    note = await _note(UNDATED, expires_at=CHOSEN)
    chosen = datetime.now(UTC) + timedelta(days=VERSION_NOTE_REVIEW_DAYS)
    async with repository() as repo:
        await repo.place(SimpleNamespace(id=note["id"], version=1, relation="same"),
                         MemoryWrite(content=DATED, kind="experience", scope=GLOBAL, core="notes", review_at=chosen), USER)
    await _accept(store, note["id"])
    assert await _review(store, note["id"]) == chosen.replace(tzinfo=None)
    assert (await _stored(note["id"]))["expires_at"] is None
    await _tool(action="replace", set="notes", id=note["id"], text=NEW)
    assert await _review(store, note["id"]) == chosen.replace(tzinfo=None)


async def test_a_proposal_stored_before_proposals_carried_dates_keeps_the_notes_own(store):
    start, end = datetime(2026, 1, 1, tzinfo=UTC), datetime(2032, 1, 1, tzinfo=UTC)
    note = await _note(UNDATED, valid_from=start, expires_at=end, review_at=CHOSEN)
    await _tool(external=True, action="replace", set="notes", id=note["id"], text=NEW)
    async with store() as db:
        proposal = await db.scalar(select(MemoryProposal))
        proposal.candidate = {key: value for key, value in proposal.candidate.items()
                              if key not in ("valid_from", "review_at", "expires_at")}
        await db.commit()
    await _accept(store, note["id"])
    async with store() as db:
        entry = await db.get(MemoryEntry, note["id"])
    assert (entry.version, entry.valid_from, entry.expires_at, entry.review_at) == (
        2, start.replace(tzinfo=None), end.replace(tzinfo=None), CHOSEN.replace(tzinfo=None))


# -- the write itself ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("action", ["replace", "remove"])
@pytest.mark.parametrize("change", ["edits", "pauses", "deletes"])
async def test_the_users_change_after_the_set_was_listed_wins(store, monkeypatch, change, action):
    """Between memory_note's listing and its write. The model is told; the user's change is as they left it."""
    from server.registry.memory_executors import MemoryNoteExecutor
    note, listing, left = await _note(), memory_tools_v2._listing, []

    async def then_the_user(*args):
        shown = await listing(*args)
        await _the_user(change, note["id"])
        left.append(await _stored(note["id"]))
        return shown
    monkeypatch.setattr(memory_tools_v2, "_listing", then_the_user)
    with pc.bind(_ctx()), _host():
        out = await MemoryNoteExecutor().execute({"action": action, "set": "notes", "id": note["id"], "text": NEW})
    assert out == {"ok": False, "code": "memory_deleted" if change == "deletes" else "memory_version_conflict"}
    assert left[0]["version"] == 2 and await _stored(note["id"]) == left[0]


async def test_an_edit_whose_commit_fails_moves_nothing(store, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.ext.asyncio import AsyncSession

    from server.registry.memory_executors import MemoryNoteExecutor
    note = await _note()

    async def locked(self):
        raise OperationalError("COMMIT", {}, Exception("database is locked"))

    async def body(runtime):
        with monkeypatch.context() as patch:
            patch.setattr(AsyncSession, "commit", locked)
            out = await MemoryNoteExecutor().execute({"action": "replace", "set": "notes", "id": note["id"], "text": NEW})
        assert out == {"ok": False, "code": "memory_version_conflict"}
        assert (await _stored(note["id"]))["version"] == 1 and _held(runtime) == {(note["id"], 1)}
        await runtime.check_memory()                                    # nothing changed: the turn goes on
    await _in_task(body)


async def test_the_task_is_told_of_its_edit_only_once_it_is_committed(store, monkeypatch):
    """As another connection sees it, when the held version moves."""
    note = await _note()

    async def body(runtime):
        seen, commit = [], store.class_.commit

        async def committing(self):
            seen.append(_held(runtime))
            await commit(self)
            seen.append(_held(runtime))
        with monkeypatch.context() as patch:
            patch.setattr(store.class_, "commit", committing)
            await _edits(note["id"])
        assert seen and all(held == {(note["id"], 1)} for held in seen)
        assert _held(runtime) == {(note["id"], 2)}
    await _in_task(body)


async def test_every_scope_that_holds_the_note_moves(store):
    """A specialist of the task was shown it too, under its own scope."""
    note = await _note()

    async def body(runtime):
        with pc.bind(pc.worker_context(pc.current(), "7")):
            await pc.record(await pc.assemble("homebrew"), block=False)
        assert [set(refs) for refs in runtime.memory_dependencies.values()] == [{(note["id"], 1)}] * 2
        await _edits(note["id"])
        assert [set(refs) for refs in runtime.memory_dependencies.values()] == [{(note["id"], 2)}] * 2
        await runtime.check_memory()
        await _the_user("pauses", note["id"])
        await _stopped(runtime)
    await _in_task(body)
