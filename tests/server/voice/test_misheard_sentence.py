"""Which sentence a click on "Misheard, stop" takes back: the one the window shows beside the button, and no other. It may
have begun the work, joined it, or still wait. And when: before anything is stopped, so that nothing reads it meanwhile."""
import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from arslan.models import LLMResponse
from server.db.models import ArslanMessage, Run
from server.orchestrator import memory as history
from server.services import run_registry, runtime_messages, steering, sub_sessions, titler, voice
from server.services.voice import call as calls
from server.ws import arslan as ws_arslan
from tests.server.test_k9b_steering import _call, _wire
from tests.server.test_run_command_confirm_flow import _collect_until
from tests.server.test_s64_0_outside_content_gaps import memory  # noqa: F401  (the fixture)
from tests.server.test_sub4_report import ROOT, runs  # noqa: F401  (the fixture)
from tests.server.test_sub5_commander_stop import api  # noqa: F401  (the fixture)
from tests.server.test_sub5a_lifecycle import _fresh  # noqa: F401  (the autouse fixture)
from tests.server.voice.test_misheard_stop import app_client, command, turn  # noqa: F401  (the fixtures)

CHAT, REAL, WRONG = "misheard", "find me a train to Berlin", "delete the old holiday folder"


class Answers:
    """Uses the tool on its first request, and holds the others as long as it is told to."""
    def __init__(self, holds=()):
        self.given, self.holds, self.held = [], holds, asyncio.Event()

    async def chat(self, system, user, history=None, tools=None, temperature=0.7, **_):
        self.given.append(json.dumps([*(history or []), {"role": "user", "content": user}], ensure_ascii=False, default=str))
        if len(self.given) == 1:
            return LLMResponse(content="", usage={}, tool_calls=[_call("fixture_wait", {"tag": "a"}, "c1")])
        if len(self.given) in self.holds:
            await asyncio.sleep(60)
        return LLMResponse(content=f"Answer {len(self.given)}.", tool_calls=[], usage={})


@pytest.fixture(autouse=True)
def _nothing_left(monkeypatch):
    monkeypatch.setattr(voice, "_said", {})
    monkeypatch.setattr(history, "_unsaid_ids", set())


def _until(seen):
    end = time.monotonic() + 10
    while not seen():
        assert time.monotonic() < end
        time.sleep(0.01)


def _frame(text, number=1):
    return {"type": "user_message", "content": text, "came_in": "spoken", "sentence": number}


def _say(ws, text, number=0):
    ws.send_json(_frame(text, number))


def _begins(number=1, text=WRONG):
    """He says it, and it is about to become part of a run."""
    frame = _frame(text, number)
    assert voice.waits(ROOT, frame) and voice.begins(frame)
    return frame["_his"]


async def _stored(its, run_id=None, text=WRONG):
    return await voice.stored(its, history.add_message(ROOT, "user", text, came_in=("spoken", None), run_id=run_id), run_id)


async def _run_7(maker):
    async with maker() as db:
        db.add(Run(id=7, conversation_id=ROOT, user_message=REAL, status="recording"))
        await db.commit()


def _click(app_client, run_id, number):  # noqa: F811
    return app_client.post(f"/api/v1/runs/{run_id}/cancel?only_own=1", json={"said": number})


def _his(app_client):  # noqa: F811
    async def read():
        from sqlalchemy import select
        async with app_client.db_maker() as db:
            return [(m.content, m.display_content) for m in (await db.scalars(select(ArslanMessage).where(
                ArslanMessage.role == "user").order_by(ArslanMessage.id))).all()]
    return app_client.portal.call(read)


@pytest.fixture
def on_a_call(app_client):  # noqa: F811
    call = app_client.portal.call(calls.begin, CHAT, "call-1")
    yield call
    app_client.portal.call(call.close)


def test_the_wrong_one_had_joined_and_the_right_one_stays_his(app_client, monkeypatch, on_a_call):  # noqa: F811
    model = Answers(holds=(2,))
    tool = _wire(monkeypatch, model)
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        _say(ws, REAL)
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        assert tool.started.wait(5)
        _say(ws, WRONG, 2)
        _collect_until(ws, "queued")
        tool.release.set()
        _until(lambda: len(model.given) == 2)
        assert WRONG in model.given[1]
        answer = _click(app_client, run_id, 2)
        assert (answer.status_code, answer.json()) == (202, {"ok": True})
        _collect_until(ws, "run_cancelled")
        _say(ws, "go on")
        _collect_until(ws, "stream_end")
    assert _his(app_client) == [(REAL, None), (history.UNSAID, WRONG), ("go on", None)]
    assert REAL in model.given[2] and history.UNSAID in model.given[2] and WRONG not in model.given[2]


def test_the_wrong_one_still_waits_and_is_dropped_and_the_work_goes_on(app_client, monkeypatch, on_a_call):  # noqa: F811
    model = Answers()
    tool = _wire(monkeypatch, model)
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        _say(ws, REAL)
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        assert tool.started.wait(5)
        for number, text in ((2, WRONG), (3, "by night"), (4, WRONG)):       # he says it twice, and it was once misheard
            _say(ws, text, number)
            _collect_until(ws, "queued")
        answer = _click(app_client, run_id, 4)
        assert (answer.status_code, answer.json()) == (202, {"ok": True, "dropped": True})
        tool.release.set()
        assert not [f for f in _collect_until(ws, "stream_end") if f["type"] == "run_cancelled"]
        _say(ws, "thank you")
        _collect_until(ws, "stream_end")
    assert _his(app_client) == [(REAL, None), (WRONG, None), ("by night", None), ("thank you", None)]


@pytest.mark.parametrize("said", ["the only one", "after another"])
def test_one_that_waits_for_other_work_never_begins(app_client, monkeypatch, on_a_call, said):  # noqa: F811
    """A turn that takes nothing in holds the conversation, a sub-session's summary say."""
    model = Answers()
    tool = _wire(monkeypatch, model)
    monkeypatch.setattr(ws_arslan, "_turn_locks", {})               # another test's belongs to that test's event loop
    lock = ws_arslan._turn_lock(CHAT)
    app_client.portal.call(lock.acquire)
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        for number, text in [(1, "good morning")] * (said == "after another") + [(2, WRONG)]:
            _say(ws, text, number)
            _collect_until(ws, "queued")
        time.sleep(0.1)
        assert _click(app_client, 0, 2).json() == {"ok": True, "dropped": True}
        app_client.portal.call(lock.release)
        if said == "the only one":                                  # told that it begins, the window would wait for an answer
            _until(lambda: not lock.locked() and not lock._waiters)
        _say(ws, "thank you")
        told = _collect_until(ws, "queued") if said == "after another" else []      # that work goes on until this has come
        tool.release.set()
        _until(lambda: any("thank you" in given for given in model.given))
        told = [f["type"] for f in told + _collect_until(ws, "stream_end")]
    assert told.count("dequeued") == (2 if said == "after another" else 0)
    assert WRONG not in "".join(model.given) and WRONG not in str(_his(app_client))


async def test_a_click_as_it_begins_waits_for_it_to_be_known(runs, api, monkeypatch, turn):  # noqa: F811
    """Taken to be part of the work, and not stored yet: it can't be dropped any more, so it is marked."""
    said = _begins()
    clicked = asyncio.create_task(api.post("/api/v1/runs/0/cancel?only_own=1", json={"said": 1}))
    await asyncio.sleep(0.05)
    assert not clicked.done()
    stops, cancel = [], run_registry.cancel
    monkeypatch.setattr(run_registry, "cancel", lambda run: stops.append(run) or cancel(run))
    its = await _stored(said)
    voice.began(said, turn[0])
    assert ((await clicked).status_code, stops) == (202, [turn[0]])    # stopped once: a second stop would cut its cleanup short
    assert await _row(runs, its) == history.UNSAID and turn[1].cancelling() + turn[1].cancelled()


@pytest.mark.parametrize("busy", [False, True], ids=["", "and the database is busy for the mark too"])
def test_it_is_taken_back_however_long_it_takes_to_be_stored(app_client, monkeypatch, on_a_call, busy):  # noqa: F811
    """The click has long had its answer when the sentence is stored and its run begins."""
    model, stores, adds = Answers(), asyncio.Event(), history.add_message
    _wire(monkeypatch, model).release.set()
    monkeypatch.setattr(voice, "_KNOWN_S", 0.05)

    async def slow(conversation_id, role, content, **more):
        if content == WRONG:
            await stores.wait()
        return await adds(conversation_id, role, content, **more)
    monkeypatch.setattr(history, "add_message", slow)
    marks = history.unsaid

    async def marks_late(conversation_id, message_id):
        history._unsaid_ids.add((conversation_id, message_id))
        await asyncio.sleep(0.4)
        await marks(conversation_id, message_id)
    if busy:
        monkeypatch.setattr(history, "unsaid", marks_late)
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        _say(ws, WRONG, 1)
        _until(lambda: 1 in voice._said and voice._said[1].begins)
        assert _click(app_client, 0, 1).json() == {"ok": True}
        app_client.portal.call(stores.set)
        _collect_until(ws, "run_cancelled")
        _until(lambda: _his(app_client) == [(history.UNSAID, WRONG)])
    assert WRONG not in "".join(model.given)


@pytest.mark.parametrize("on_the_call", [True, False], ids=["still on the call", "he hung up"])
async def test_one_taken_back_before_its_run_is_known(runs, api, monkeypatch, turn, on_the_call):  # noqa: F811
    """The click takes back that one. It stops nothing else meanwhile, not even the run the window named."""
    monkeypatch.setattr(voice, "_KNOWN_S", 0.05)
    call = await calls.begin(ROOT, "call-1")
    said = _begins()
    answer = await api.post(f"/api/v1/runs/{turn[0]}/cancel?only_own=1", json={"said": 1})
    assert (answer.status_code, answer.json()) == (202, {"ok": True}) and not turn[1].cancelling()
    if not on_the_call:
        call.close()
    its = await _stored(said)
    async with asyncio.timeout(5):
        while (await _row(runs, its)) != history.UNSAID:              # also when no run ever comes of it
            await asyncio.sleep(0.01)
        assert not turn[1].cancelling()
        voice.began(said, turn[0])
        await asyncio.wait({turn[1]})
    assert turn[1].cancelled()
    call.close()


async def _row(runs, its):  # noqa: F811
    async with runs() as db:
        return (await db.get(ArslanMessage, its)).content


async def test_one_that_is_stored_and_got_no_run(runs, api, monkeypatch, turn):  # noqa: F811
    monkeypatch.setattr(voice, "_KNOWN_S", 0.05)
    its = await _stored(_begins())
    assert (await api.post(f"/api/v1/runs/{turn[0]}/cancel?only_own=1", json={"said": 1})).json() == {"ok": True}
    assert await _row(runs, its) == history.UNSAID and not turn[1].cancelling()


async def test_a_turn_that_ends_before_it_has_a_run(runs, api, monkeypatch):  # noqa: F811
    """What it stored is known to the call, and can be taken back."""
    from server.orchestrator import arslan
    monkeypatch.setattr(voice, "_KNOWN_S", 0.05)

    async def refused(*_a, **_k):
        raise RuntimeError("no budget")
    monkeypatch.setattr(arslan, "_handle_answer", refused)
    said = _begins()
    with pytest.raises(RuntimeError):
        await arslan.handle_user_message(ROOT, WRONG, lambda _e: None, came_in=("spoken", None), his=said)
    assert (await api.post("/api/v1/runs/0/cancel?only_own=1", json={"said": 1})).json() == {"ok": True}
    assert [await _row(runs, its) for its in said.messages] == [history.UNSAID]


def test_a_frame_brings_no_marks_of_its_own(app_client, monkeypatch, on_a_call):  # noqa: F811
    _wire(monkeypatch, Answers()).release.set()
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": REAL, "came_in": "typed", "_his": {"unsaid": True}})
        _until(lambda: _his(app_client) == [(REAL, None)])
        _collect_until(ws, "stream_end")


async def test_one_that_is_dropped_does_not_begin():
    frame = _frame(WRONG)
    assert voice.waits(ROOT, frame) and not (await voice.misheard(1)).runs
    assert not voice.begins(frame) and not voice._said[1].begins


async def test_one_that_is_dropped_does_not_cut_the_work_short():
    """The rest of a batch of tools is left out for a message that waits (K9b), and this one never comes."""
    frame = _frame(WRONG)
    voice.waits(ROOT, frame)
    steering.open_box(ROOT)
    steering.put(ROOT, steering.Steer(WRONG, None, frame, None, asyncio.Queue()))
    assert steering.waiting(ROOT)
    await voice.misheard(1)
    assert not steering.waiting(ROOT) and steering.take(ROOT) == []
    steering.close_box(ROOT)


async def test_one_that_a_turn_took_and_handed_back_waits_again(monkeypatch):
    monkeypatch.setattr(voice, "_KNOWN_S", 600)                      # nothing is waited for
    frame, inbox = _frame(WRONG), asyncio.Queue()
    voice.waits(ROOT, frame)
    steering.open_box(ROOT)
    steering.put(ROOT, steering.Steer(WRONG, None, frame, None, inbox))
    [steer] = steering.take(ROOT)
    steer.hand_back()
    assert not (await asyncio.wait_for(voice.misheard(1), 30)).runs
    assert not voice.begins(inbox.get_nowait())
    steering.close_box(ROOT)


async def test_the_work_it_became_part_of_stops_not_the_one_the_window_named(runs, api, turn):  # noqa: F811
    """A run may have ended and the next one begun while he moved to the button."""
    await _stored(_begins(), turn[0])
    assert (await api.post(f"/api/v1/runs/{turn[0] + 1}/cancel?only_own=1", json={"said": 1})).status_code == 202
    assert turn[1].cancelling() + turn[1].cancelled()


async def test_what_was_read_while_it_is_written_is_known_to_be_old(execution_db, monkeypatch):
    """Before the write and until it is through, a job may read the words; each of the two sees that something changed."""
    its = await history.add_message(ROOT, "user", WRONG)
    before, during, maker = history.times_unsaid(ROOT), [], history.db_session.AsyncSessionLocal

    def opened():
        during.append(history.times_unsaid(ROOT))
        return maker()
    monkeypatch.setattr(history.db_session, "AsyncSessionLocal", opened)
    await history.unsaid(ROOT, its)
    assert len({before, during[0], history.times_unsaid(ROOT)}) == 3


@pytest.mark.parametrize("fails", [False, True], ids=["it stops", "it cannot be stopped"])
async def test_it_is_no_longer_his_before_anything_is_stopped(runs, api, monkeypatch, turn, fails):  # noqa: F811
    """What waits for the work to end reads the history as soon as it has."""
    its = await _stored(_begins(), turn[0])
    works, seen = sub_sessions.stop_started_by, []

    async def stopping(*args):
        async with runs() as db:
            seen.append((await db.get(ArslanMessage, its)).content)
        if fails:
            raise RuntimeError("no")
        return await works(*args)
    monkeypatch.setattr(sub_sessions, "stop_started_by", stopping)
    asked = api.post(f"/api/v1/runs/{turn[0]}/cancel?only_own=1", json={"said": 1})
    if fails:
        with pytest.raises(RuntimeError):
            await asked
    else:
        assert (await asked).status_code == 202
    assert seen == [history.UNSAID] and turn[1].cancelling() + turn[1].cancelled()


async def test_a_mark_that_takes_long_does_not_hold_up_the_stop(runs, api, monkeypatch, turn):  # noqa: F811
    await _stored(_begins(), turn[0])
    marked, stopped = asyncio.Event(), asyncio.Event()

    async def slow(*_a):
        await stopped.wait()
        marked.set()
    monkeypatch.setattr(history, "unsaid", slow)
    asked = asyncio.create_task(api.post(f"/api/v1/runs/{turn[0]}/cancel?only_own=1", json={"said": 1}))
    await asyncio.wait({turn[1]}, timeout=30)
    assert turn[1].cancelled() and not marked.is_set()
    stopped.set()
    assert (await asked).status_code == 202 and marked.is_set()


async def test_a_conversation_is_named_by_what_its_window_shows(execution_db, monkeypatch):
    from server.api import conversations, permissions, projects
    from server.db.companion_models import ConversationContext
    from server.services import conversation_titles
    first = await history.add_message(ROOT, "user", WRONG)
    await history.unsaid(ROOT, first)
    async with execution_db() as db:
        [item] = await conversations.list_conversations(db=db)
        assert item.title == WRONG
        assert await permissions._titles(db, {ROOT}) == {ROOT: WRONG}
        assert await conversation_titles.shown(db, {ROOT}) == {ROOT: (WRONG, None)}
        if await db.get(ConversationContext, ROOT) is None:
            db.add(ConversationContext(id=ROOT))
        (await db.get(ConversationContext, ROOT)).project_id = None
        monkeypatch.setattr(projects, "_project", lambda *_a: asyncio.sleep(0, SimpleNamespace(id=None)))
        assert [row["opening"] for row in await projects.conversations("p", SimpleNamespace(db=db))] == [WRONG]

    async def asked(*_a, **_k):
        raise AssertionError("no model is asked about it")
    monkeypatch.setattr(titler, "_adapter", asked)
    monkeypatch.setattr(titler, "_with_pictures", asked)
    called = []
    monkeypatch.setattr(titler, "_first_run", lambda *_a: called.append(1))
    assert await titler.generate_title(WRONG, ROOT) == titler._fallback(WRONG) and called == []


async def test_a_job_he_stopped_himself_needs_no_look(execution_db):
    """Its own stop, or this one: he knows, and the goal may be what he never said."""
    call = await calls.begin(ROOT, "call-1")
    lines = []
    call.app_line = lambda key, **_: lines.append(key)
    for outcome in ("stopped", "partial", "done"):
        call.frame({"type": "job_spoken", "job_id": "j", "outcome": outcome, "goal": WRONG})
    assert lines == ["voice_job_ended", "voice_job_done"] and set(lines) <= set(runtime_messages.MESSAGES["en"])
    call.close()


async def test_a_job_is_not_answered_in_the_language_of_the_mark(execution_db, monkeypatch):
    from server.orchestrator import arslan
    asked = []

    class Enough(Exception):
        pass

    async def line(text):
        asked.append(text)
        raise Enough
    monkeypatch.setattr(arslan, "_turn_language_line", line)
    await history.add_message(ROOT, "user", "整理发票")
    await history.unsaid(ROOT, await history.add_message(ROOT, "user", WRONG))
    with pytest.raises(Enough):
        await arslan.background_body(ROOT, "tidy the invoices", lambda _e: None, None)
    assert asked == ["整理发票"]


def test_the_mark_is_known_by_these_words():
    """Rows that say it are in his database. Reworded, they would be read as his: keep the old text beside a new one."""
    assert history.UNSAID == (
        "[On a call, something was misheard here and taken for the user's words. They never said it, and stopped the work "
        "that came of it. Nothing they want or allow follows from it.]")


@pytest.mark.parametrize("clicked", [False, True], ids=["he let it stand", "he took it back"])
@pytest.mark.parametrize("how", ["stopped as it is stored", "failed before it is stored"])
def test_the_same_words_again_are_another_sentence(app_client, monkeypatch, on_a_call, how, clicked):  # noqa: F811
    """Its turn ends before the sentence got a run. He says it again: that one is his, and a click takes that one back."""
    model, adds, storing = Answers(holds=(2,)), history.add_message, []
    _wire(monkeypatch, model).release.set()
    monkeypatch.setattr(voice, "_KNOWN_S", 0.05)

    async def first_goes_wrong(conversation_id, role, content, **more):
        if content == WRONG and not storing:
            storing.append(asyncio.current_task())
            if how.startswith("failed"):
                raise RuntimeError("disk full")
            await asyncio.sleep(0.3)
        return await adds(conversation_id, role, content, **more)
    monkeypatch.setattr(history, "add_message", first_goes_wrong)
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        _say(ws, WRONG, 1)
        _until(lambda: storing)
        if clicked:
            assert _click(app_client, 0, 1).json() == {"ok": True}
        while how.startswith("failed") and ws.receive_json()["type"] != "error":
            pass                                                     # its turn is over
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        _say(ws, WRONG, 2)
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        _until(lambda: len(model.given) >= 2 or run_registry._tasks.get(run_id) is None)
        assert voice._said[2].runs == {run_id: None} and not voice._said[2].unsaid
        [its] = voice._said[2].messages                              # the first one may be stored after it
        assert app_client.portal.call(_row, app_client.db_maker, its) == WRONG
        assert _click(app_client, run_id, 2).json() == {"ok": True}
        _collect_until(ws, "run_cancelled")
        assert app_client.portal.call(_row, app_client.db_maker, its) == history.UNSAID


def test_he_repeats_himself_and_takes_back_both(app_client, monkeypatch, on_a_call):  # noqa: F811
    """The second only waited. The window then shows the first beside the button, and a click takes that one back too."""
    model = Answers(holds=(2,))
    _wire(monkeypatch, model)
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        _say(ws, WRONG, 1)
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        _say(ws, WRONG, 2)
        _collect_until(ws, "queued")
        assert _click(app_client, run_id, 2).json() == {"ok": True, "dropped": True}
        assert run_registry._tasks.get(run_id) is not None and _his(app_client) == [(WRONG, None)]
        assert _click(app_client, run_id, 1).json() == {"ok": True}
        _collect_until(ws, "run_cancelled")
    assert _his(app_client) == [(history.UNSAID, WRONG)]


def test_taken_back_before_it_came_it_stops_nothing_and_never_begins(app_client, monkeypatch, on_a_call):  # noqa: F811
    """The window's connection was down as he said it, and brings it when it is back; he may have hung up by then."""
    model = Answers()
    tool = _wire(monkeypatch, model)
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        _say(ws, REAL, 1)
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        assert tool.started.wait(5)
        assert _click(app_client, run_id, 2).json() == {"ok": True, "dropped": True}
        app_client.portal.call(on_a_call.close)
        _say(ws, WRONG, 2)
        tool.release.set()
        assert not {"queued", "run_cancelled"} & {f["type"] for f in _collect_until(ws, "stream_end")}
        _say(ws, "thank you", 3)
        _collect_until(ws, "stream_end")
    assert _his(app_client) == [(REAL, None), ("thank you", None)] and WRONG not in "".join(model.given)


def test_no_request_goes_out_with_one_that_joins_late(app_client, monkeypatch, on_a_call):  # noqa: F811
    """Storing it takes longer than the click waits. Another sentence that waits beside it is his, and begins its own work."""
    model, stores, adds = Answers(), asyncio.Event(), history.add_message
    tool = _wire(monkeypatch, model)
    monkeypatch.setattr(voice, "_KNOWN_S", 0.05)

    async def slow(conversation_id, role, content, **more):
        if content == WRONG:
            await stores.wait()
        return await adds(conversation_id, role, content, **more)
    monkeypatch.setattr(history, "add_message", slow)
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        _say(ws, REAL, 1)
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        assert tool.started.wait(5)
        for number, text in ((2, WRONG), (3, "by night")):
            _say(ws, text, number)
            _collect_until(ws, "queued")
        tool.release.set()
        _until(lambda: voice._said[2].begins)
        assert _click(app_client, run_id, 2).json() == {"ok": True}
        app_client.portal.call(stores.set)
        _collect_until(ws, "run_cancelled")
        _collect_until(ws, "stream_end")
    assert WRONG not in "".join(model.given) and "by night" in model.given[1]
    assert _his(app_client) == [(REAL, None), (history.UNSAID, WRONG), ("by night", None)]


@pytest.mark.parametrize("joins", [False, True], ids=["it begins the work", "it joins"])
async def test_a_stop_as_it_is_stored_leaves_it_known(runs, api, monkeypatch, joins):  # noqa: F811
    """An ordinary stop. The message is there afterwards, so he can still take it back."""
    from server.orchestrator import arslan, tool_loop
    from server.services import personal_context
    monkeypatch.setattr(voice, "_KNOWN_S", 0.05)
    await _run_7(runs)
    adds, inside, goes_on = history.add_message, asyncio.Event(), asyncio.Event()

    async def slow(*args, **more):
        inside.set()
        await goes_on.wait()
        return await adds(*args, **more)
    monkeypatch.setattr(history, "add_message", slow)
    said = _begins()
    if joins:
        monkeypatch.setattr(personal_context, "current", lambda: SimpleNamespace(source_run_id=7))
        steer = steering.Steer(WRONG, None, {**_frame(WRONG), "_his": said}, None, asyncio.Queue())
        work = tool_loop._commit_steers([steer], ROOT)
    else:
        work = arslan.handle_user_message(ROOT, WRONG, lambda _e: None, came_in=("spoken", None), his=said)
    working = asyncio.create_task(work)
    await inside.wait()
    working.cancel()
    await asyncio.sleep(0.05)
    assert not working.done()                                            # what he says next is stored after it
    goes_on.set()
    with pytest.raises(asyncio.CancelledError):
        await working
    [its] = said.messages
    assert await _row(runs, its) == WRONG and list(said.runs) == [7] * joins
    assert (await api.post("/api/v1/runs/0/cancel?only_own=1", json={"said": 1})).status_code == (409 if joins else 202)
    assert await _row(runs, its) == history.UNSAID


@pytest.mark.parametrize("fails", [False, True], ids=["busy", "the mark fails"])
async def test_no_turn_is_given_it_while_the_database_is_busy(execution_db, monkeypatch, fails):
    its = await history.add_message(ROOT, "user", WRONG)
    maker, busy = history.db_session.AsyncSessionLocal, asyncio.Event()

    class Busy:
        async def __aenter__(self):
            await busy.wait()
            raise RuntimeError("database is locked")

        async def __aexit__(self, *_a):
            return False
    monkeypatch.setattr(history.db_session, "AsyncSessionLocal", Busy)
    marking = asyncio.create_task(history.unsaid(ROOT, its))
    await asyncio.sleep(0)
    monkeypatch.setattr(history.db_session, "AsyncSessionLocal", maker)
    if fails:
        busy.set()
        with pytest.raises(RuntimeError):
            await marking
    context = json.dumps(await history.assemble_working_context(ROOT))
    assert WRONG not in context and history.UNSAID in context
    marking.cancel()


async def test_the_same_number_in_another_conversation_is_another_sentence(execution_db):
    """A copy of the data that is put back can hand a message the number of a later one."""
    its = await history.add_message(ROOT, "user", REAL)
    history._unsaid_ids.add(("another", its))
    assert REAL in json.dumps(await history.assemble_working_context(ROOT))


async def test_a_click_after_one_that_did_not_go_through_tries_again(runs, api, monkeypatch, turn):  # noqa: F811
    monkeypatch.setattr(voice, "_KNOWN_S", 0.05)
    said, marks, unsaid = _begins(), [], history.unsaid

    async def fails_at_first(*args):
        marks.append(args)
        if len(marks) <= 2:                                          # as it is stored, and as its run is stopped
            raise RuntimeError("no")
        await unsaid(*args)
    assert (await api.post("/api/v1/runs/0/cancel?only_own=1", json={"said": 1})).json() == {"ok": True}
    monkeypatch.setattr(history, "unsaid", fails_at_first)
    its = await _stored(said, turn[0])
    [stop] = said.runs.values()
    await asyncio.wait({stop})
    assert stop.exception() is not None and await _row(runs, its) == WRONG
    again = await api.post("/api/v1/runs/0/cancel?only_own=1", json={"said": 1})
    assert again.status_code == 409 and await _row(runs, its) == history.UNSAID


async def test_sent_again_by_the_window_it_is_still_one_sentence(runs, api, turn):  # noqa: F811
    """"Switch this chat and retry" sends the last message once more: both are what he never said. Taken back, it goes no more."""
    first = await _stored(_begins())
    second = await _stored(_begins(), turn[0])
    assert (await api.post("/api/v1/runs/0/cancel?only_own=1", json={"said": 1})).status_code == 202
    assert [await _row(runs, its) for its in (first, second)] == [history.UNSAID] * 2
    assert turn[1].cancelling() + turn[1].cancelled() and not voice.waits(ROOT, _frame(WRONG))


@pytest.fixture
async def first(runs, turn):  # noqa: F811
    """The run that a sentence began, which works beside `turn`; its message."""
    async with runs() as db:
        run = Run(conversation_id=ROOT, user_message=WRONG, status="recording")
        db.add(run)
        await db.commit()
    task = asyncio.create_task(asyncio.sleep(60))
    run_registry.register(run.id, ROOT, task)
    said = _begins()
    its = await _stored(said)
    voice.began(said, run.id)
    yield SimpleNamespace(run=run.id, task=task, message=its)
    task.cancel()
    run_registry.unregister(run.id, ROOT)


@pytest.mark.parametrize("second", ["waits", "joins it", "joins another", "begins its own", "is being stored"])
async def test_sent_again_while_the_first_works_a_click_takes_back_both(runs, api, turn, first, second):  # noqa: F811
    frame, adds = _frame(WRONG), {}
    assert voice.waits(ROOT, frame)                                   # it is read: a retry is there for that
    if second != "waits":
        assert voice.begins(frame)
    if second in ("joins it", "joins another"):
        adds["its"] = await _stored(frame["_his"], first.run if second == "joins it" else turn[0])
    if second == "begins its own":
        adds["its"] = await _stored(frame["_his"])
        voice.began(frame["_his"], turn[0])
        assert voice.beginning(turn[0]).number == 1
    assert voice.beginning(first.run).number == 1                     # the button stays beside the first one's work
    assert (await api.post(f"/api/v1/runs/{first.run}/cancel?only_own=1", json={"said": 1})).json() == {"ok": True}
    if second == "waits":
        assert not voice.begins(frame)
    if second == "is being stored":
        adds["its"] = await _stored(frame["_his"], first.run)
        async with asyncio.timeout(5):
            while await _row(runs, adds["its"]) != history.UNSAID:
                await asyncio.sleep(0.01)
    assert [await _row(runs, its) for its in (first.message, *adds.values())] == [history.UNSAID] * (1 + len(adds))
    assert first.task.cancelling() + first.task.cancelled()
    assert bool(turn[1].cancelling() + turn[1].cancelled()) == (second in ("joins another", "begins its own"))


@pytest.mark.parametrize("left", ["nothing", "a command of it"])
async def test_sent_again_when_the_first_is_over_both_are_looked_at(runs, api, turn, command, first, left):  # noqa: F811
    first.task.cancel()
    run_registry.unregister(first.run, ROOT)
    still = command(first.run) if left == "a command of it" else None
    await _stored(_begins(), turn[0])
    assert (await api.post(f"/api/v1/runs/{turn[0]}/cancel?only_own=1", json={"said": 1})).status_code == 202
    assert turn[1].cancelling() + turn[1].cancelled() and (still is None or still.stopped_by == "user")


async def test_the_second_begins_its_work_after_the_click(runs, api, turn, first, monkeypatch):  # noqa: F811
    """It was being stored as he clicked. The click has its answer from the first; the second stops as soon as it is known."""
    second = _begins()
    monkeypatch.setattr(voice, "_KNOWN_S", 600)                      # the answer waits for nothing
    asked = api.post(f"/api/v1/runs/{first.run}/cancel?only_own=1", json={"said": 1})
    assert (await asyncio.wait_for(asked, 30)).status_code == 202
    assert first.task.cancelling() + first.task.cancelled() and not turn[1].cancelling()
    its = await _stored(second)
    voice.began(second, turn[0])
    await asyncio.wait({turn[1]}, timeout=5)
    assert turn[1].cancelled() and await _row(runs, its) == history.UNSAID


@pytest.mark.parametrize("second", ["stored before", "stored after"])
async def test_no_copy_is_his_while_the_first_mark_is_being_written(runs, monkeypatch, second):  # noqa: F811
    writes, marks = asyncio.Event(), history.unsaid

    async def slow(*args):
        await writes.wait()
        await marks(*args)
    monkeypatch.setattr(history, "unsaid", slow)
    said = _begins()
    copies = [await _stored(said) for _ in range(2 if second == "stored before" else 1)]
    marking = asyncio.create_task(voice.unsaid(await voice.misheard(1)))
    if second == "stored after":
        copies.append(await _stored(said))
    context = json.dumps(await history.assemble_working_context(ROOT))
    assert WRONG not in context and context.count(history.UNSAID) == 2
    writes.set()
    await marking
    await asyncio.wait(voice._at_work or {asyncio.create_task(asyncio.sleep(0))})
    assert [await _row(runs, its) for its in copies] == [history.UNSAID] * 2


async def test_it_is_not_his_while_the_click_waits_for_its_run(runs, monkeypatch):  # noqa: F811
    """It is stored, and its run is not known yet: what reads the conversation just then goes by the click."""
    before = history.times_unsaid(ROOT)
    await _stored(_begins())
    clicked = asyncio.create_task(voice.misheard(1))
    await asyncio.sleep(0)
    assert WRONG not in json.dumps(await history.assemble_working_context(ROOT)) and history.times_unsaid(ROOT) != before
    assert not clicked.done()
    clicked.cancel()


async def test_a_click_that_goes_away_does_not_end_the_stop(runs, api, monkeypatch, turn):  # noqa: F811
    its = await _stored(_begins(), turn[0])
    works, inside, goes_on, through = sub_sessions.stop_started_by, asyncio.Event(), asyncio.Event(), []

    async def slow(*args):
        inside.set()
        await goes_on.wait()
        through.append(await works(*args))
        return through[0]
    monkeypatch.setattr(sub_sessions, "stop_started_by", slow)
    clicked = asyncio.create_task(voice.taken_back(await voice.misheard(1)))
    await inside.wait()
    clicked.cancel()
    await asyncio.wait({clicked})
    goes_on.set()
    [stop] = voice._said[1].runs.values()
    assert clicked.cancelled() and await stop and len(through) == 1 and await _row(runs, its) == history.UNSAID


@pytest.mark.parametrize("times", [2, 100], ids=["for a while", "too long"])
async def test_a_busy_database_does_not_keep_it_his(runs, api, monkeypatch, turn, times):  # noqa: F811
    """Another writer holds it longer than one write waits. The window has no button any more once the work has stopped."""
    from sqlalchemy.exc import OperationalError
    monkeypatch.setattr(voice, "_AGAIN_S", 0.001)
    its, tries, marks = await _stored(_begins(), turn[0]), [], history.unsaid

    async def busy(*args):
        tries.append(args)
        if len(tries) <= times:
            raise OperationalError("UPDATE", {}, Exception("database is locked"))
        await marks(*args)
    monkeypatch.setattr(history, "unsaid", busy)
    asked = api.post(f"/api/v1/runs/{turn[0]}/cancel?only_own=1", json={"said": 1})
    if times == 2:
        assert (await asked).status_code == 202 and await _row(runs, its) == history.UNSAID
    else:
        with pytest.raises(OperationalError):
            await asked
    assert len(tries) == (3 if times == 2 else voice._TRIES) and turn[1].cancelling() + turn[1].cancelled()


@pytest.mark.parametrize("number", [None, "1", True, 1.5, [1]])
def test_one_without_a_number_is_a_message_like_any_other(number):
    """Dictated, on the iPhone say, and not said on a call."""
    frame = _frame(WRONG, number)
    assert voice.waits(ROOT, frame) and voice.begins(frame) and voice._said == {}
