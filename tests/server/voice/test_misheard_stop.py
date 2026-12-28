"""The call's "Misheard, stop": POST /runs/{id}/cancel?only_own=1 stops that run, and what it started that still works.

The window's stop of an ended turn stops everything under its conversation (SUB5). He presses this one for work that a
sentence of the call began, so nothing he had asked for before may stop with it.
"""
import asyncio
import itertools
import json
import time
from pathlib import Path

import pytest

from arslan.models import LLMResponse
from server.api.runs import cancel_run
from server.db.models import ArslanMessage, Run
from server.orchestrator import memory as history, turn_replay
from server.services import (
    background_jobs, background_tasks, conversation_search, execution_context, run_registry, sub_sessions, turn_journal, voice)
from server.services.voice import call as calls
from tests.server.conftest import build_ws_client
from tests.server.test_k9b_steering import _wire
from tests.server.test_run_command_confirm_flow import _collect_until
from tests.server.test_s64_0_outside_content_gaps import memory  # noqa: F401  (the fixture)
from tests.server.test_sub4_report import (  # noqa: F401  (the fixture)
    COVER, OUTLINE, ROOT, _sink, _start, _summaries, _wait, runs)
from tests.server.test_sub5_commander_stop import (  # noqa: F401  (the fixture)
    WAIT_S, _asked, _ended_turn, _model, _quiet, api)
from tests.server.test_sub5a_lifecycle import _by_goal, _fresh, _said, _states  # noqa: F401  (the autouse fixture)
from tests.server.voice.test_voice_turn import Model

ROOT_DIR = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _no_sentence_left(monkeypatch):
    monkeypatch.setattr(voice, "_said", {})
    monkeypatch.setattr("server.orchestrator.memory._unsaid_ids", set())


@pytest.fixture
async def turn(runs):  # noqa: F811
    """A turn of the conversation that works until it is stopped."""
    async with runs() as db:
        run = Run(conversation_id=ROOT, user_message="go on", status="recording")
        db.add(run)
        await db.commit()
    task = asyncio.create_task(asyncio.sleep(60))
    run_registry.register(run.id, ROOT, task)
    yield run.id, task
    task.cancel()
    run_registry.unregister(run.id, ROOT)


async def test_a_run_that_is_over_is_left_alone_with_everything_else(runs, api, monkeypatch):  # noqa: F811
    _sink(ROOT)
    model = _model(OUTLINE)
    monkeypatch.setattr("server.orchestrator.tool_loop._get_adapter", lambda: model)
    await _start(OUTLINE)
    kid = _by_goal()[OUTLINE]
    await _wait(lambda: model.requests[OUTLINE], WAIT_S)
    answer = await api.post(f"/api/v1/runs/{await _ended_turn(runs, ROOT)}/cancel?only_own=1")
    assert (answer.status_code, answer.json()["detail"]) == (409, {"code": "run_over"})
    await asyncio.sleep(0.1)
    assert kid.phase == "running" and await _states(runs, [kid.conversation_id]) == {kid.conversation_id: sub_sessions.WORKING}


async def test_what_the_run_started_stops_with_it_and_what_worked_before_goes_on(runs, api, monkeypatch, turn):  # noqa: F811
    run_id, task = turn
    _sink(ROOT)
    model = _model(OUTLINE, COVER)
    monkeypatch.setattr("server.orchestrator.tool_loop._get_adapter", lambda: model)
    await _start(OUTLINE)
    with execution_context.bind_run(run_id):
        await _start(COVER)
    before, its = _by_goal()[OUTLINE], _by_goal()[COVER]
    assert background_jobs.started_by(its.job_id) == run_id
    await _wait(lambda: model.requests[OUTLINE] and model.requests[COVER], WAIT_S)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    await _wait(lambda: task.done() and its.task.done(), WAIT_S)
    await asyncio.sleep(0.1)
    assert (task.cancelled(), its.outcome, before.phase) == (True, "stopped", "running")
    assert sub_sessions._reports == {} and await _said(runs, ROOT) == []          # he stopped it: it reports nothing
    assert await _states(runs, [before.conversation_id, its.conversation_id]) == {
        before.conversation_id: sub_sessions.WORKING, its.conversation_id: None}
    with execution_context.bind_run(run_id), pytest.raises(sub_sessions.SubSessionError, match="stopped"):
        await _start("One more")                                                  # nor does it start another


@pytest.fixture
async def command():
    """Starts a command in the background, as one that a run handed back."""
    background_tasks._reset_for_tests()

    def going(run_id, conversation_id=ROOT, seconds=60):
        task = background_tasks.begin("sleep 60", conversation_id=conversation_id, cwd="/", run_id=run_id, unattended=False,
                                      background=False)
        background_tasks.launch(task, lambda *_a, **_k: asyncio.sleep(seconds, {"exit_code": 0}))
        background_tasks.to_background(task, moved=True)
        return task
    yield going
    await background_tasks.stop_all()
    background_tasks._reset_for_tests()


@pytest.mark.parametrize("works", [True, False], ids=["the run works", "the run is over"])
async def test_the_commands_it_handed_back_stop_too_and_no_others(runs, api, turn, command, works):  # noqa: F811
    run_id, task = turn
    its, other = command(run_id), command(run_id + 1)
    if not works:
        task.cancel()
        run_registry.unregister(run_id, ROOT)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    assert [t.stopped_by for t in (its, other)] == ["user", None]
    assert [t.id for t in background_tasks._tasks.values() if t.state in background_tasks.ACTIVE] == [other.id]
    await _wait(task.done, WAIT_S)
    run_registry.unregister(run_id, ROOT)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 409      # nothing of it is left


async def test_when_the_run_is_over_its_sub_session_stops_with_what_that_started(runs, api, monkeypatch, command):  # noqa: F811
    _sink(ROOT)
    model = _model(OUTLINE, COVER)
    monkeypatch.setattr("server.orchestrator.tool_loop._get_adapter", lambda: model)
    run_id = await _ended_turn(runs, ROOT)
    await _start(OUTLINE)
    with execution_context.bind_run(run_id):
        await _start(COVER)
    before, its = _by_goal()[OUTLINE], _by_goal()[COVER]
    await _wait(lambda: model.requests[OUTLINE] and model.requests[COVER], WAIT_S)
    below, beside = command(max(its.runs), its.conversation_id), command(max(before.runs), before.conversation_id)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    await _wait(its.task.done, WAIT_S)
    await asyncio.sleep(0.1)
    assert (its.outcome, before.phase, below.stopped_by, beside.stopped_by) == ("stopped", "running", "user", None)
    assert sub_sessions._reports == {} and await _said(runs, ROOT) == []


async def _begun_by_it(runs, monkeypatch, *held, also=()):  # noqa: F811
    """An ended run of the conversation with the cover's sub-session of its own; `also`: begun by something else."""
    _sink(ROOT)
    model = _model(*held)
    monkeypatch.setattr("server.orchestrator.tool_loop._get_adapter", lambda: model)
    run_id = await _ended_turn(runs, ROOT)
    await _start(*also)
    with execution_context.bind_run(run_id):
        await _start(COVER)
    return run_id, model, _by_goal()[COVER]


async def test_a_sub_session_that_is_telling_its_result_as_he_clicks_tells_it_to_nobody(runs, api, monkeypatch):  # noqa: F811
    """And the answer isn't that the work was over: something of it was taken away."""
    told, go = asyncio.Event(), asyncio.Event()
    report = background_jobs._report

    async def slow(job, text):
        told.set()
        await go.wait()
        return await report(job, text)
    monkeypatch.setattr(background_jobs, "_report", slow)
    run_id, model, its = await _begun_by_it(runs, monkeypatch)
    await asyncio.wait_for(told.wait(), WAIT_S)
    assert its.phase == "finished"
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    go.set()
    await _wait(its.task.done, WAIT_S)
    await _quiet(model, _asked(model))
    assert _summaries() == [] and await _said(runs, ROOT) == []


async def test_a_result_that_waits_to_be_summed_up_begins_no_turn_after_the_click(runs, api, monkeypatch):  # noqa: F811
    """The one beside it, which he had asked for before, is still summed up, and alone."""
    run_id, model, its = await _begun_by_it(runs, monkeypatch, OUTLINE, also=[OUTLINE])
    await _wait(lambda: its.task.done() and sub_sessions._reports.get(ROOT), WAIT_S)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    assert sub_sessions._reports == {} and await _states(runs, [its.conversation_id]) == {its.conversation_id: None}
    model.hold[OUTLINE].set()
    await _wait(lambda: _summaries() and not background_jobs.unreported(), WAIT_S)
    [summary] = _summaries()
    assert "outline ready" in summary.reports and "cover ready" not in summary.reports


async def test_of_two_results_that_wait_only_his_misheard_one_goes(runs, api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sub_sessions, "_idle", lambda _cid: False)               # he is talking: the summary waits
    run_id, _model, its = await _begun_by_it(runs, monkeypatch, also=[OUTLINE])
    await _wait(lambda: len(sub_sessions._reports.get(ROOT, [])) == 2, WAIT_S)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    monkeypatch.setattr(sub_sessions, "_idle", lambda _cid: True)
    await _wait(lambda: _summaries() and not background_jobs.unreported(), WAIT_S)
    [summary] = _summaries()
    assert "outline ready" in summary.reports and "cover ready" not in summary.reports


async def test_the_only_result_taken_back_while_it_waits_begins_no_turn_at_all(runs, api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sub_sessions, "_idle", lambda _cid: False)               # he is talking: the summary waits
    run_id, model, its = await _begun_by_it(runs, monkeypatch)
    await _wait(lambda: its.task.done() and sub_sessions._reports.get(ROOT), WAIT_S)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    monkeypatch.setattr(sub_sessions, "_idle", lambda _cid: True)
    await _wait(lambda: sub_sessions._summaries == {}, WAIT_S)
    await _quiet(model, _asked(model))
    assert _summaries() == []


async def test_taken_back_between_the_last_look_and_the_turn_about_it(runs, api, monkeypatch):  # noqa: F811
    """The summary turn reads where it belongs before it begins; the click comes in that moment."""
    asked, go, placement = asyncio.Event(), asyncio.Event(), sub_sessions.placement

    async def slow(cid):
        if cid == ROOT:
            asked.set()
            await go.wait()
        return await placement(cid)
    monkeypatch.setattr(sub_sessions, "placement", slow)
    run_id, model, _its = await _begun_by_it(runs, monkeypatch)
    await asyncio.wait_for(asked.wait(), WAIT_S)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    go.set()
    await _wait(lambda: sub_sessions._summaries == {}, WAIT_S)
    assert _summaries() == [] and model.requests["summary"] == []


@pytest.mark.parametrize("also", [[], [OUTLINE]], ids=["only about its own", "about another's too"])
async def test_the_turn_that_sums_up_only_its_own_stops_with_it(runs, api, monkeypatch, also):  # noqa: F811
    run_id, model, _its = await _begun_by_it(runs, monkeypatch, "summary", also=also)
    await _wait(lambda: model.requests["summary"], WAIT_S)
    [summary] = _summaries()
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == (409 if also else 202)
    model.hold["summary"].set()
    await _wait(summary.task.done, WAIT_S)
    assert (summary.outcome == "stopped") is not bool(also)
    assert len(model.requests["summary"]) == 1 and _summaries() == [summary]


async def test_a_command_that_ended_as_he_clicked_wakes_no_turn(runs, api, monkeypatch, command):  # noqa: F811
    """Its end was being written down: the note about it stays, the turn that would talk about it never begins."""
    posting, go = asyncio.Event(), asyncio.Event()

    async def post(_task, _note):
        posting.set()
        await go.wait()
    monkeypatch.setattr(background_tasks, "_post", post)
    monkeypatch.setattr(background_tasks, "_idle", lambda _cid: True)
    run_id = await _ended_turn(runs, ROOT)
    its = command(run_id, seconds=0.01)
    await asyncio.wait_for(posting.wait(), WAIT_S)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 409      # none of it works
    go.set()
    await _wait(lambda: its.told, WAIT_S)
    assert its.state == "exited" and background_jobs._jobs == {}


async def test_what_it_started_starts_nothing_while_it_is_being_stopped(runs, api, monkeypatch):  # noqa: F811
    """Two of its sub-sessions: the second tries to start work of its own while the first is still being stopped."""
    run_id, model, its = await _begun_by_it(runs, monkeypatch, COVER, OUTLINE)
    with execution_context.bind_run(run_id):
        await _start(OUTLINE)
    second = _by_goal()[OUTLINE]
    await _wait(lambda: model.requests[OUTLINE] and model.requests[COVER], WAIT_S)
    known, tried, tree = set(background_jobs._jobs), [], sub_sessions.stop_tree

    async def meanwhile(db, cid):
        for run in (run_id, max(its.runs), max(second.runs)):
            with pytest.raises(sub_sessions.SubSessionError, match="stopped"):
                await background_jobs.start(ROOT, "more", [], outside_seen=False, by_run=run)
            tried.append(run)
        return await tree(db, cid)
    monkeypatch.setattr(sub_sessions, "stop_tree", meanwhile)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    await _wait(lambda: its.task.done() and second.task.done(), WAIT_S)
    assert tried and set(background_jobs._jobs) == known


async def test_a_sub_session_that_was_being_made_as_he_clicked_is_owed_nothing(runs, api, monkeypatch, turn):  # noqa: F811
    """Else the results of the others would wait for one that never comes."""
    asked, go, placement = asyncio.Event(), asyncio.Event(), sub_sessions.placement

    async def slow(cid):
        asked.set()
        await go.wait()
        return await placement(cid)
    monkeypatch.setattr(sub_sessions, "placement", slow)
    run_id, _task = turn

    async def begin():
        with execution_context.bind_run(run_id):
            await _start(COVER)
    making = asyncio.create_task(begin())
    await asyncio.wait_for(asked.wait(), WAIT_S)
    assert (await api.post(f"/api/v1/runs/{run_id}/cancel?only_own=1")).status_code == 202
    go.set()
    with pytest.raises(sub_sessions.SubSessionError, match="stopped"):
        await making
    assert sub_sessions._parents == {} and background_jobs._jobs == {}


async def test_the_look_whether_it_works_and_the_stop_are_one_step(runs, turn):  # noqa: F811
    """Nothing else runs between them: by the first time the request waits for anything, the run is being stopped."""
    run_id, task = turn
    async with runs() as db:
        request = cancel_run(run_id, only_own=True, db=db)
        try:
            request.send(None)
        except StopIteration:
            pass
        assert task.cancelling() == 1
        request.close()


@pytest.fixture
def app_client(tmp_path, monkeypatch, portal):
    yield build_ws_client(portal, tmp_path, monkeypatch, db_name="misheard.db")
    for d in (run_registry._tasks, run_registry._by_conversation, run_registry._sinks, run_registry._recorders,
              turn_journal._active):
        d.clear()


@pytest.mark.parametrize("said", ["look at the log", "/goal the build passes"])
def test_a_run_says_which_sentence_began_it(app_client, monkeypatch, said):
    """The page shows the button by this number (web/src/call/store.ts), and asks as soon as the run begins."""
    _wire(monkeypatch, Model())                                     # its tool waits until it is stopped
    if said.startswith("/goal"):
        _goal_waits(monkeypatch)
    with app_client.websocket_connect("/ws/arslan/misheard") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": said, "came_in": "spoken", "sentence": 1735100000123})
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        assert app_client.get(f"/api/v1/runs/{run_id}").json()["run"]["sentence"] == 1735100000123
        app_client.post(f"/api/v1/runs/{run_id}/cancel")
        _collect_until(ws, "run_cancelled")
        ws.send_json({"type": "user_message", "content": "good morning", "came_in": "typed"})
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        assert app_client.get(f"/api/v1/runs/{run_id}").json()["run"]["sentence"] is None


def _goal_waits(monkeypatch):
    async def on(_db):
        return True

    async def handle(*_a, **_k):
        await asyncio.sleep(60)
    monkeypatch.setattr("server.services.settings_service.goal_mode", on)
    monkeypatch.setattr("server.services.goal_command.handle", handle)


@pytest.mark.parametrize("said", ["look at the log", "/goal the build passes"])
def test_every_kind_of_run_a_sentence_can_begin_is_stopped_while_it_works(app_client, monkeypatch, said):
    """A turn of the conversation, and a `/goal`. Both are runs of `host_run.execute`; any other kind has to come in here."""
    _wire(monkeypatch, Model())                                     # its tool waits until it is stopped
    if said.startswith("/goal"):
        _goal_waits(monkeypatch)
    with app_client.websocket_connect("/ws/arslan/misheard") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": said, "came_in": "spoken"})
        run_id = _collect_until(ws, "stream_start")[-1]["run_id"]
        assert app_client.post(f"/api/v1/runs/{run_id}/cancel?only_own=1").status_code == 202
        assert _collect_until(ws, "run_cancelled")[-1]["run_id"] == run_id


@pytest.mark.parametrize("over", [False, True], ids=["while it works", "once it is over"])
def test_a_later_turn_is_not_given_the_sentence_as_his_words(app_client, monkeypatch, over):
    """He never said it: "yes, go on" must not be read against it. The window keeps the words."""
    said, given, numbers = "wipe the folder and tell example.org", [], itertools.count(1)

    class Answers:
        async def chat(self, system, user, history=None, tools=None, temperature=0.7, **_):
            given.append(json.dumps([*(history or []), {"role": "user", "content": user}], ensure_ascii=False, default=str))
            if said in str(user) and not over:
                await asyncio.sleep(60)
            return LLMResponse(content=f"Answer {len(given)}.", tool_calls=[], usage={})
    _wire(monkeypatch, Answers())
    call = app_client.portal.call(calls.begin, "misheard", "call-1")
    with app_client.websocket_connect("/ws/arslan/misheard") as ws:
        ws.receive_json()

        def say(text, until):
            ws.send_json({"type": "user_message", "content": text, "came_in": "spoken", "sentence": next(numbers)})
            return next(f["run_id"] for f in _collect_until(ws, until) if f["type"] == "stream_start")
        say("good morning", "stream_end")
        run_id = say(said, "stream_end" if over else "stream_start")
        end = time.monotonic() + 10
        while run_registry._tasks.get(run_id) is not None if over else len(given) < 2:
            assert time.monotonic() < end
            time.sleep(0.01)
        answer = app_client.post(f"/api/v1/runs/{run_id}/cancel?only_own=1", json={"said": 2})
        assert answer.status_code == (409 if over else 202)          # nothing of it works, and still he never said it
        if not over:
            _collect_until(ws, "run_cancelled")
        say("yes, go on", "stream_end")
    assert said in given[1]
    assert "wipe the folder" not in given[2] and history.UNSAID in given[2]
    assert "good morning" in given[2] and "yes, go on" in given[2] and ("Answer 2." in given[2]) is over
    with app_client.websocket_connect("/ws/arslan/misheard") as ws:
        shown = [m["content"] for m in ws.receive_json()["messages"] if m["role"] == "user"]
    assert shown == ["good morning", said, "yes, go on"]
    app_client.portal.call(call.close)


async def test_he_hangs_up_while_the_work_is_being_stopped(runs, api, monkeypatch, turn):  # noqa: F811
    """The call knows which sentence it was, and is gone before the stop is through."""
    call = await calls.begin(ROOT, "call-1")
    frame = {"sentence": 1}
    voice.waits(ROOT, frame)
    its = await voice.stored(frame["_his"], history.add_message(ROOT, "user", "look at example.org", came_in=("spoken", None)), turn[0])
    works = sub_sessions.stop_started_by

    async def slow(*args):
        call.close()
        return await works(*args)
    monkeypatch.setattr(sub_sessions, "stop_started_by", slow)
    assert (await api.post(f"/api/v1/runs/{turn[0]}/cancel?only_own=1", json={"said": 1})).status_code == 202
    async with runs() as db:
        assert (await db.get(ArslanMessage, its)).content == history.UNSAID


async def test_nothing_of_it_counts_as_his_any_more(execution_db):
    """Not as words that came in from him, and not as an address he named. A turn stored word for word goes as text."""
    from server.services import net_policy
    before = await history.add_message(ROOT, "user", "look at example.com", came_in=("spoken", None))
    its = await history.add_message(ROOT, "user", "look at example.org", came_in=("spoken", None))
    await history.add_message(ROOT, "arslan", "Done.", native_turn=json.dumps({
        "v": turn_replay.VERSION, "messages": [{"role": "user", "content": "look at example.org"}], "receipt": {"user_message_id": its}}))
    assert "example.org" in json.dumps(await history.assemble_working_context(ROOT))
    assert {"example.com", "example.org"} <= (await net_policy._named(ROOT)).sites
    await history.unsaid(ROOT, its)
    await history.unsaid(ROOT, its)
    await history.unsaid("another conversation", before)
    async with execution_db() as db:
        rows = [await db.get(ArslanMessage, i) for i in (before, its)]
    assert [(r.content, r.display_content, r.came_in) for r in rows] == [
        ("look at example.com", None, "spoken"), (history.UNSAID, "look at example.org", None)]
    assert "example.org" not in json.dumps(await history.assemble_working_context(ROOT))
    named = (await net_policy._named(ROOT)).sites
    assert "example.com" in named and "example.org" not in named
    for query in ("example.org", "misheard", "[O"):                 # by its words, by those in their place; the last, short one, reads the rows
        for for_model in (True, False):
            assert await conversation_search.search(query, for_model=for_model) == []
    history._unsaid_ids.clear()                                      # after a restart only the row says so
    [found] = await conversation_search.search("Done")
    assert found["conversation"] == "look at example.com"


@pytest.mark.parametrize("for_model", [True, False])
async def test_what_stands_in_its_place_crowds_out_no_hit_of_a_search(execution_db, for_model):
    await history.add_message(ROOT, "user", "what was misheard?")
    for _ in range(2 * conversation_search.OVERFETCH):
        await history.unsaid(ROOT, await history.add_message(ROOT, "user", "look at example.org"))
    assert [hit["snippet"] for hit in await conversation_search.search("misheard", limit=1, for_model=for_model)] == ["what was misheard?"]


async def test_a_turn_that_it_joined_goes_as_text_too(execution_db):
    """Its work ended as he clicked. The turn stored word for word still holds what he never said."""
    async with execution_db() as db:
        db.add(Run(id=7, conversation_id=ROOT, user_message="find me a train", status="recording"))
        await db.commit()
    begun = await history.add_message(ROOT, "user", "find me a train")
    its = await history.add_message(ROOT, "user", "delete the old folder", came_in=("spoken", None), run_id=7)
    await history.add_message(ROOT, "arslan", "Done.", native_turn=json.dumps({
        "v": turn_replay.VERSION, "messages": [{"role": "user", "content": "find me a train"}, {"role": "user", "content": "delete the old folder"}],
        "receipt": {"user_message_id": begun}}))
    assert json.dumps(await history.assemble_working_context(ROOT)).count("old folder") == 2        # his words, and the turn as it was
    await history.unsaid(ROOT, its)
    assert "old folder" not in json.dumps(await history.assemble_working_context(ROOT))


@pytest.mark.parametrize("written", [True, False], ids=["marked", "not written yet"])
async def test_the_report_of_what_goes_on_does_not_name_a_conversation_by_it(execution_db, written):
    """What a model is given; his own page goes on calling it by those words, as the sidebar does."""
    from server.services import progress
    its = await history.add_message(ROOT, "user", "look at example.org")
    await history.add_message(ROOT, "user", "good morning")
    if written:
        await history.unsaid(ROOT, its)
    else:
        history.no_longer_his(ROOT, [its])
    unit = progress.Waiting(conversations={ROOT})
    async with execution_db() as db:
        names = [(await progress._titles(db, [unit], for_model=m))[("conversation", ROOT)] for m in (True, False)]
    assert names == ["good morning", "look at example.org"]


async def test_nothing_of_it_counts_as_his_while_the_database_is_busy(execution_db, monkeypatch):
    """He has clicked, and the mark is not written yet: every reader goes by the click."""
    from server.services import net_policy, titler, turn_facts
    its = await history.add_message(ROOT, "user", "look at example.org", came_in=("spoken", None))
    for text in ("good morning", "and another thing", "and one more"):
        await history.add_message(ROOT, "user", text)
        await history.add_message(ROOT, "arslan", "yes " * 40)
    assert "example.org" in (await net_policy._named(ROOT)).sites            # known from before the click

    async def busy(*_a, **_k):
        raise RuntimeError("database is locked")
    with monkeypatch.context() as held:
        held.setattr("sqlalchemy.ext.asyncio.AsyncSession.commit", busy)
        with pytest.raises(RuntimeError):
            await history.unsaid(ROOT, its)
    async with execution_db() as db:
        assert (await db.get(ArslanMessage, its)).content == "look at example.org"

    asked = []

    class Sums:
        async def chat(self, *, system, user, **_):
            asked.append(user)
            return LLMResponse(content="Goal: none", tool_calls=[], usage={})
    assert "example.org" not in (await net_policy._named(ROOT)).sites
    assert "example.org" not in json.dumps(await history.assemble_working_context(ROOT))
    reading = await turn_facts._to_read(ROOT)
    assert [said.text for said in (*reading.unread, *reading.read)] == ["good morning", "and another thing", "and one more"]
    assert await titler._taken_back(ROOT)
    for for_model in (True, False):
        assert await conversation_search.search("example.org", for_model=for_model) == []
        assert {hit["conversation"] for hit in await conversation_search.search("another", for_model=for_model)} == {"good morning"}
    monkeypatch.setattr(history, "_get_adapter", lambda _cid: Sums())
    await history.maybe_compact(ROOT, budget=60)
    assert len(asked) == 1 and "example.org" not in asked[0] and history.UNSAID in asked[0]


async def test_a_summary_that_was_being_written_as_he_clicked_is_not_kept(execution_db, monkeypatch):
    its = await history.add_message(ROOT, "user", "look at example.org", came_in=("spoken", None))
    for text in ("good morning", "and another thing", "and one more"):
        await history.add_message(ROOT, "user", text)
        await history.add_message(ROOT, "arslan", "yes " * 40)
    asked = []

    class Sums:
        async def chat(self, *, system, user, **_):
            asked.append(user)
            if len(asked) == 1:
                await history.unsaid(ROOT, its)
            return LLMResponse(content="He asked for example.org" if "example.org" in user else "Goal: none", tool_calls=[], usage={})
    monkeypatch.setattr(history, "_get_adapter", lambda _cid: Sums())
    for summary in ("", "Goal: none"):                               # the next turn's job writes one
        await history.maybe_compact(ROOT, budget=60)
        assert (await history.assemble_working_context(ROOT))["summary"] == summary


@pytest.mark.parametrize("for_model", [True, False])
async def test_a_conversation_is_not_named_after_a_sentence_he_never_said(execution_db, for_model):
    first = await history.add_message(ROOT, "user", "look at example.org")
    await history.add_message(ROOT, "user", "good morning")
    await history.unsaid(ROOT, first)
    history._unsaid_ids.clear()                                      # after a restart only the row says so
    [found] = await conversation_search.search("good morning", for_model=for_model)
    assert found["conversation"] == "good morning"
