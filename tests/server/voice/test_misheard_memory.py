"""What a call misheard is no note: "Misheard, stop" (POST /runs/{id}/cancel?only_own=1) also keeps the sentence that began
the run from being read for facts, after its own turn and after every later one."""
import asyncio
import contextlib

import pytest

from arslan.models import LLMResponse
from server.orchestrator import arslan, memory as history, tool_loop
from server.services import run_registry, sub_sessions, voice
from server.services.voice import call as calls
from tests.server.test_saving_notes_mark import _noticing_fails
from tests.server.test_learning_after_delete import CID, _live, chat  # noqa: F401  (the fixture)
from tests.server.test_sub5a_lifecycle import _fresh  # noqa: F401  (the autouse fixture)

RENT, CELLO = "I rent an allotment", "I play the cello"


@pytest.fixture(autouse=True)
async def on_a_call(chat, monkeypatch):  # noqa: F811
    """What he says here, he says on a call."""
    monkeypatch.setattr(voice, "_said", {})
    monkeypatch.setattr(history, "_unsaid_ids", set())
    turn = arslan.handle_user_message

    async def spoken(*args, **more):
        frame = {"sentence": len(voice._said) + 1}
        voice.waits(CID, frame)
        await turn(*args, **more | {"came_in": ("spoken", None), "his": frame["_his"]})
    monkeypatch.setattr(arslan, "handle_user_message", spoken)
    call = await calls.begin(CID, "call-1")
    yield call
    call.close()


async def _misheard(client, run_id=None, only_own="?only_own=1"):
    run_id = run_id or run_registry.active_for(CID)[-1]
    said = max(voice._said)                                           # the window shows the last one beside the button
    return (await client.post(f"/api/v1/runs/{run_id}/cancel{only_own}", json={"said": said})).status_code


def _clicks_while_it_works(monkeypatch, client, **how):
    """The turn's model works until he clicks."""
    codes = []

    class Works:
        async def chat(self, *args, **kwargs):
            clicked = asyncio.create_task(_misheard(client, **how))
            clicked.add_done_callback(lambda done: codes.append(done.result()))
            await asyncio.sleep(60)
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Works())
    return codes


@pytest.mark.parametrize("said", [RENT, f"Reply only yes or no: is it Monday? {RENT}"], ids=["a turn", "exact text only"])
async def test_a_misheard_sentence_is_never_read_for_facts(chat, monkeypatch, said):  # noqa: F811
    works = tool_loop._get_adapter
    codes = _clicks_while_it_works(monkeypatch, chat.client)
    assert await chat(said) == [] and codes == [202]
    assert chat.prompts == []
    monkeypatch.setattr(tool_loop, "_get_adapter", works)
    [after] = await chat(CELLO)                                       # what he does say is learned as before
    assert after["content"] == "Plays the cello" and chat.prompts[-1].endswith(f"Not read yet:\n1. {CELLO}")
    assert "misheard" not in chat.prompts[-1]                        # nor what stands in its place
    assert await _live(chat.client.db_maker) == ["Plays the cello"]


async def test_nor_a_misheard_goal(chat, monkeypatch):  # noqa: F811
    async def on(_db):
        return True

    clicks = []

    async def handle(*_a, **_k):
        clicks.append(asyncio.create_task(_misheard(chat.client)))     # a request of its own: this one is stopped by it
        await asyncio.sleep(60)
    monkeypatch.setattr("server.services.settings_service.goal_mode", on)
    monkeypatch.setattr("server.services.goal_command.handle", handle)
    assert await chat(f"/goal {RENT}") == []
    assert [await click for click in clicks] == [202]
    await chat(CELLO)
    assert "allotment" not in chat.prompts[-1]


async def test_a_click_while_the_facts_are_picked_out_saves_none(chat):  # noqa: F811
    """The run is over by then, and the answer says so; the note is not made all the same."""
    from sqlalchemy import func, select

    from server.db.models import Run

    async def click():
        async with chat.client.db_maker() as db:
            assert await _misheard(chat.client, await db.scalar(select(func.max(Run.id)))) == 409
    chat.during.append(click)
    assert await chat(RENT) == [] and "allotment" in chat.prompts[-1]
    await chat(CELLO)
    assert "allotment" not in chat.prompts[-1]
    assert await _live(chat.client.db_maker) == ["Plays the cello"]


@pytest.mark.parametrize("found", ["a note", "a practice"])
async def test_nor_a_click_while_what_was_found_is_judged(chat, monkeypatch, found):  # noqa: F811
    """A model is asked about each once more: whether a note says the same, whether a practice is worth keeping."""
    from sqlalchemy import func, select

    from server.db.models import Lesson, Run
    from server.services import judgment, memory_merge
    codes = []

    async def click():
        async with chat.client.db_maker() as db:
            codes.append(await _misheard(chat.client, await db.scalar(select(func.max(Run.id)))))

    async def same(*_a, **_k):
        await click()

    async def judge(point, *_a, **_k):
        if point == "memory.worth":
            await click()
        return judgment.Verdict(point == "memory.worth", 0.99, 1)
    if found == "a note":
        monkeypatch.setattr(memory_merge, "same_meaning", same)
    else:
        chat.practices.append({"situation": "answering", "advice": "answer in one sentence", "kind": "standing", "message": 1})
    monkeypatch.setattr(judgment, "judge", judge)
    await chat(RENT if found == "a note" else "From now on always answer in one sentence")
    await asyncio.sleep(0.2)
    async with chat.client.db_maker() as db:
        kept = (await db.scalars(select(Lesson.advice))).all()
    assert codes == [409] and kept == [] and await _live(chat.client.db_maker) == []


async def test_the_ordinary_stop_leaves_it_to_be_read_as_before(chat, monkeypatch):  # noqa: F811
    """He did say that one, and only wanted the work to end."""
    works = tool_loop._get_adapter
    codes = _clicks_while_it_works(monkeypatch, chat.client, only_own="")
    with contextlib.suppress(asyncio.CancelledError):
        await chat(RENT)
    assert codes == [202]
    monkeypatch.setattr(tool_loop, "_get_adapter", works)
    await chat(CELLO)
    assert await _live(chat.client.db_maker) == ["Plays the cello", "Rents an allotment"]


@pytest.mark.parametrize("while_it", ["works", "is picked out"])
async def test_what_he_did_say_before_it_is_still_read(chat, monkeypatch, while_it):  # noqa: F811
    """A message whose reading had failed waits for the next one. Only the misheard sentence is left out."""
    from sqlalchemy import func, select

    from server.db.models import Run
    await _noticing_fails(monkeypatch, chat, CELLO)
    works = tool_loop._get_adapter
    if while_it == "works":
        codes = _clicks_while_it_works(monkeypatch, chat.client)
    else:
        codes = []

        async def click():
            async with chat.client.db_maker() as db:
                codes.append(await _misheard(chat.client, await db.scalar(select(func.max(Run.id)))))
        chat.during.append(click)
    await chat(RENT)
    assert codes == [202 if while_it == "works" else 409]
    monkeypatch.setattr(tool_loop, "_get_adapter", works)
    await chat("Hello")
    assert "cello" in chat.prompts[-1] and "allotment" not in chat.prompts[-1]
    assert await _live(chat.client.db_maker) == ["Plays the cello"]


async def test_it_stays_out_after_a_restart(chat, monkeypatch, on_a_call):  # noqa: F811
    works = tool_loop._get_adapter
    _clicks_while_it_works(monkeypatch, chat.client)
    await chat(RENT)
    for held in (sub_sessions._taken_back, voice._said, history._unsaid_ids):      # what only the server's memory held
        held.clear()
    on_a_call.close()
    monkeypatch.setattr(tool_loop, "_get_adapter", works)
    await chat(CELLO)
    assert "allotment" not in chat.prompts[-1] and "misheard" not in chat.prompts[-1]
    assert await _live(chat.client.db_maker) == ["Plays the cello"]


async def test_a_click_while_a_later_turn_picks_out_facts_saves_none_of_it(chat, monkeypatch):  # noqa: F811
    """The reading of its own turn had failed, so the next one's job reads it, and he clicks just then."""
    from sqlalchemy import func, select

    from server.db.models import Run
    await _noticing_fails(monkeypatch, chat, RENT)
    codes = []

    async def click():
        async with chat.client.db_maker() as db:
            run_id = await db.scalar(select(func.min(Run.id)))
        codes.append((await chat.client.post(f"/api/v1/runs/{run_id}/cancel?only_own=1", json={"said": 1})).status_code)
    chat.during.append(click)
    assert await chat(CELLO) == [] and codes == [409]
    assert "allotment" in chat.prompts[-1] and await _live(chat.client.db_maker) == []
    await chat("Hello")                                               # what he did say there is read again
    assert "allotment" not in chat.prompts[-1] and await _live(chat.client.db_maker) == ["Plays the cello"]


async def _note(turns, entry_id=None) -> dict:
    listed = (await turns.client.get("/api/v1/memory/entries")).json()
    return next(note for note in listed if entry_id in (None, note["id"]))


@pytest.mark.parametrize("on_call", [True, False])
async def test_a_note_of_what_he_said_on_a_call_says_so_and_when(chat, monkeypatch, on_call):  # noqa: F811
    from sqlalchemy import select

    from server.db.models import ArslanMessage
    if not on_call:
        monkeypatch.setattr(voice, "waits", lambda _chat, frame: frame.setdefault("_his"))     # dictated or typed
    await chat(CELLO)
    async with chat.client.db_maker() as db:
        said = await db.scalar(select(ArslanMessage.timestamp).where(ArslanMessage.role == "user"))
    note = await _note(chat)
    assert note["content"] == "Plays the cello"
    assert note["from_call"] == (said.isoformat() + "Z" if on_call else None)


async def test_the_mark_goes_by_the_sentence_and_not_by_the_turn(chat, monkeypatch):  # noqa: F811
    """What one turn reads can hold a message typed before the call as well. Others' words, and what a sub-session writes in
    a run of its own, keep the label they have and get none of this."""
    from sqlalchemy import select

    from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
    from server.db.models import ArslanMessage, Run
    from server.services.memory_repository import repository
    spoken = voice.waits
    monkeypatch.setattr(voice, "waits", lambda _chat, frame: frame.setdefault("_his"))
    await chat("Hello")
    monkeypatch.setattr(voice, "waits", spoken)
    await chat("Hello again")
    async with chat.client.db_maker() as db:
        typed, said = (await db.scalars(select(ArslanMessage.id).where(ArslanMessage.role == "user").order_by(ArslanMessage.id))).all()
        before, run = (await db.scalars(select(Run.id).order_by(Run.id))).all()

    async def marked(origin, text, **more) -> bool:
        actor = MemoryActor(**{"origin": origin, "conversation_id": CID, "source_message_id": said, "source_run_id": run,
                               "auto_activate_noticed": True, **more})
        async with repository() as repo:
            made = await repo.create(MemoryWrite(content=text, scope=MemoryScope(kind="global"),
                                                  kind="preference" if origin == "extractor" else "experience"), actor)
        return (await _note(chat, made["id"]))["from_call"] is not None
    assert await marked("extractor", "Likes rain", let_in=(said, 0, 4))
    assert not await marked("extractor", "Likes snow", let_in=(typed, 0, 4))
    assert await marked("extractor", "Likes fog", let_in=(said, 0, 4), source_message_id=typed, source_run_id=before)
    assert await marked("host", "The build takes two steps")
    assert not await marked("host", "The page names three steps", words_from="read")
    assert not await marked("host", "The paste names four steps", words_from="kept")
    assert not await marked("worker", "The job took five steps", source_message_id=None, source_run_id=run + 100)
    assert await marked("host", "He joined a typed turn", source_message_id=typed)       # with a sentence of the call
    assert not await marked("extractor", "Likes hail", source_message_id=typed)          # no place known: by its turn's message


async def test_the_mark_stays_through_a_pause_and_goes_when_he_writes_the_note_anew(chat):  # noqa: F811
    await chat(CELLO)
    note = await _note(chat)
    at, where = note["from_call"], f"/api/v1/memory/entries/{note['id']}"
    for status in ("paused", "active"):
        note = (await chat.client.post(f"{where}/status", json={"expected_version": note["version"], "status": status})).json()
        assert at and note["from_call"] == at
    got = await chat.client.put(where, json={"expected_version": note["version"], "memory": {
        "content": "Plays the viola", **{name: note[name] for name in ("kind", "scope", "use_policy", "sensitivity")}}})
    assert got.status_code == 200, got.text
    assert (await _note(chat))["from_call"] is None


async def test_a_side_chat_beside_a_call_still_writes_no_note(chat, monkeypatch):  # noqa: F811
    """So none of it can say that it is from the call. The same tool on the call does write, and that note is marked."""
    from tests.server.test_native_loop import _NativeAdapter, _tc
    from tests.server.test_side1_side_chats import _start

    def notes(text):
        model = _NativeAdapter([
            LLMResponse(content="", usage={}, tool_calls=[_tc("memory_note", {"action": "add", "set": "notes", "text": text})]),
            LLMResponse(content="Noted.", usage={}, tool_calls=[])])
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda: model)
        return model
    notes("The build takes two steps")
    await chat("Look at the build")
    side = (await _start(chat.client.db_maker, CID))["conversation_id"]
    monkeypatch.setattr(voice, "waits", lambda _chat, frame: frame.setdefault("_his"))
    asked = notes("The page names three steps")
    await chat(CELLO, cid=side)                                       # the tool's note, and words that are noticed elsewhere
    assert len(asked.calls) == 2                                      # it did ask for the tool
    [note] = (await chat.client.get("/api/v1/memory/entries")).json()
    assert note["content"] == "The build takes two steps" and note["from_call"] is not None


async def test_saying_on_a_call_what_a_typed_note_says_already_marks_nothing(chat, monkeypatch):  # noqa: F811
    from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
    from server.services.memory_merge import Match
    from server.services.memory_repository import repository
    spoken = voice.waits
    monkeypatch.setattr(voice, "waits", lambda _chat, frame: frame.setdefault("_his"))
    await chat(CELLO)
    monkeypatch.setattr(voice, "waits", spoken)
    await chat("Hello")
    [said] = voice._said[max(voice._said)].messages
    note = await _note(chat)
    async with repository() as repo:
        got = await repo.place(Match(note["id"], note["version"], "same"), MemoryWrite(
            content="Cello is what the user plays", scope=MemoryScope(kind="global"), kind="preference"), MemoryActor(
            origin="extractor", conversation_id=CID, source_message_id=said, let_in=(said, 0, 4), auto_activate_noticed=True))
    after = await _note(chat)
    assert got["merged"] and len(after["sources"]) == 2 and after["from_call"] is None
