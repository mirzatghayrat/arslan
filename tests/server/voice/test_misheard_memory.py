"""What a call misheard is no note: "Misheard, stop" (POST /runs/{id}/cancel?only_own=1) also keeps the sentence that began
the run from being read for facts, after its own turn and after every later one."""
import asyncio
import contextlib

import pytest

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
