"""A turn that was cut short keeps what it had said and done when its conversation is opened again (#1260).

Its text was only in the window that watched it: a reload showed the question and nothing under it. The question's
history row now carries it (`turn_stopped`), read off the run (`turn_failures.stopped`): it is no message, so the model,
the phone and the conversation list are told what they were told before. Examples are synthetic.
"""
import asyncio
import json
import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from arslan import execution_budget
from arslan.models import LLMResponse
from server.db.models import ArslanMessage, Run, RunStep
from server.orchestrator import tool_loop
from server.services import host_run, run_registry, turn_failures
from tests.server.conftest import SOON_S
from tests.server.test_run_command_confirm_flow import _collect_until, app_client  # noqa: F401 (fixture)

PART = "Half an answer about pears"
CHOICE = {"question": "Which pears?", "options": [{"label": "Green"}, {"label": "Red"}]}
#: A stopped turn as the next request's note has always told it.
TOLD = ("The user's previous turn in this chat ended without its answer: the user stopped it. "
        "Their message may be about that.")


class _Loop:
    """A turn that takes a step (`step`), says `text`, then waits to be cut short. `read`: messages it stores as it runs."""

    def __init__(self, monkeypatch, text=PART, step=True, notes=()):
        self.real, self.there, self.on = tool_loop.run_native, threading.Event(), True

        async def run_native(**kw):
            if not self.on:
                return await self.real(**kw)
            if step:
                kw["emit"]({"type": "tool_call", "tool": "web_search", "args_summary": "{}"})
                kw["emit"]({"type": "tool_result", "tool": "web_search", "ok": True, "summary": "1 result"})
            if text:
                kw["on_chunk"](text)
            for note in notes:
                await note(kw)
            self.there.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(tool_loop, "run_native", run_native)


def _stop(app_client, loop, text="tell me about pears", cid="main", then=None, more=None):  # noqa: F811
    """Ask, wait until the turn has said its part, stop it: its frames. `then(ws, run_id)`: between the two."""
    with app_client.websocket_connect(f"/ws/arslan/{cid}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": text, **(more or {})})
        frames = _collect_until(ws, "stream_start")
        run_id = frames[-1]["run_id"]
        assert loop.there.wait(30)
        if then:
            then(ws, run_id)
        assert app_client.post(f"/api/v1/runs/{run_id}/cancel").status_code == 202
        frames += _collect_until(ws, "run_cancelled")
        _collect_until(ws, "task_state")
    return frames


def _reopened(app_client, cid="main") -> list[dict]:  # noqa: F811
    with app_client.websocket_connect(f"/ws/arslan/{cid}") as ws:
        return ws.receive_json()["messages"]


def _db(app_client, read):  # noqa: F811
    async def go():
        async with app_client.db_maker() as db:
            out = await read(db)
            await db.commit()
            return out
    return app_client.portal.call(go)


def _row(app_client, cid="main") -> dict:  # noqa: F811
    return next(r for r in app_client.get("/api/v1/conversations").json() if r["conversation_id"] == cid)


def test_a_stopped_turn_keeps_its_text_and_steps_when_the_conversation_is_opened_again(app_client, monkeypatch):  # noqa: F811
    cancelled = _stop(app_client, _Loop(monkeypatch))[-1]
    assert cancelled["by"] == "user" and "erased" not in cancelled
    [asked] = _reopened(app_client)
    kept = asked["turn_stopped"]
    assert {k: kept[k] for k in ("run_id", "by", "text", "after")} == {
        "run_id": cancelled["run_id"], "by": "user", "text": PART, "after": asked["message_id"]}
    assert kept["process"]["steps"] == 1
    assert "turn_failed" not in asked
    # No message was stored, and the list says what it said: nothing failed, nothing is unread.
    assert _db(app_client, lambda db: _roles(db)) == ["user"]
    row = _row(app_client)
    assert (row["state"], row["outcome"]) == ("idle", None)


async def _roles(db):
    return list(await db.scalars(select(ArslanMessage.role).order_by(ArslanMessage.id)))


def test_a_stop_before_any_step_keeps_the_text(app_client, monkeypatch):  # noqa: F811
    _stop(app_client, _Loop(monkeypatch, step=False))
    assert _reopened(app_client)[0]["turn_stopped"]["text"] == PART


@pytest.mark.parametrize("step", [True, False])
def test_a_stop_without_text_keeps_the_steps_and_one_with_neither_keeps_nothing(app_client, monkeypatch, step):  # noqa: F811
    _stop(app_client, _Loop(monkeypatch, text="", step=step))
    [asked] = _reopened(app_client)
    if step:
        assert asked["turn_stopped"]["text"] == "" and asked["turn_stopped"]["process"]["steps"] == 1
    else:
        assert "turn_stopped" not in asked


def test_what_the_model_is_told_after_a_stop_is_what_it_was(app_client, monkeypatch):  # noqa: F811
    """Its next request: the question as history, the one line of the turn's note, and nothing of what the turn had said.
    The same on the commit before this one, where nothing of it was kept."""
    loop, seen = _Loop(monkeypatch), []
    _stop(app_client, loop)
    _reopened(app_client)

    class Model:
        async def chat(self, system, user, history=None, tools=None, temperature=0.7, **kwargs):
            seen.append((system, user, history))
            return LLMResponse(content="Fine.", tool_calls=[], usage={})
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Model())
    loop.on = False
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "and apples?"})
        _collect_until(ws, "stream_end")
        _collect_until(ws, "task_state")
    [(system, user, history)] = seen
    whole = json.dumps([system, user, history], ensure_ascii=False, default=str)
    assert PART not in whole and "turn_stopped" not in whole and "process_interrupted" not in whole
    assert whole.count("previous turn in this chat") == 1 and TOLD in whole
    assert [(m["role"], m["content"]) for m in history] == [("user", "tell me about pears")]


@pytest.mark.parametrize("error_text", [None, turn_failures.INTERRUPTED])
def test_the_line_about_a_cut_short_turn_does_not_depend_on_who_cut_it(error_text):
    from server.orchestrator import turn_context_facts
    assert turn_context_facts._reason("cancelled", None, error_text) == "the user stopped it"


def test_the_phones_history_after_a_stop_is_the_question_alone(app_client, monkeypatch):  # noqa: F811
    _stop(app_client, _Loop(monkeypatch))
    told = app_client.get("/api/v1/phone/conversations/main/history").json()
    assert [m["text"] for m in told["messages"]] == ["tell me about pears"]
    assert PART not in json.dumps(told)


def test_erased_details_take_it_away_now_in_an_open_window_and_later(app_client, monkeypatch):  # noqa: F811
    run_id = _stop(app_client, _Loop(monkeypatch))[-1]["run_id"]
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        assert "turn_stopped" in ws.receive_json()["messages"][0]
        assert app_client.post(f"/api/v1/runs/{run_id}/redact").status_code == 200
        assert _collect_until(ws, "run_erased")[-1] == {"type": "run_erased", "run_ids": [run_id]}
    [asked] = _reopened(app_client)
    assert "turn_stopped" not in asked and asked["content"] == "tell me about pears"


def test_after_a_restart_erased_details_are_still_gone(app_client, monkeypatch):  # noqa: F811
    """What says so is the run's row (`final_output` is None), not only what this process remembers."""
    from server.services import run_redact
    run_id = _stop(app_client, _Loop(monkeypatch, text=""))[-1]["run_id"]
    app_client.post(f"/api/v1/runs/{run_id}/redact")
    monkeypatch.setattr(run_redact, "was_erased", lambda run_id: False)
    assert "turn_stopped" not in _reopened(app_client)[0]


def test_erased_details_stay_gone_where_his_own_message_has_the_same_words(app_client, monkeypatch):  # noqa: F811
    """A message the turn read as it ran carries its run too, and is no reply: it keeps no copy of what the turn had said."""
    from server.orchestrator import memory
    from server.services import personal_context, run_redact

    async def note(_kw):
        await memory.add_message("main", "user", f"I said: {PART}", run_id=personal_context.current().source_run_id)
    run_id = _stop(app_client, _Loop(monkeypatch, notes=[note]))[-1]["run_id"]
    assert "turn_stopped" in _reopened(app_client)[0]
    app_client.post(f"/api/v1/runs/{run_id}/redact")
    monkeypatch.setattr(run_redact, "was_erased", lambda run_id: False)         # after a restart
    assert "turn_stopped" not in _reopened(app_client)[0]
    assert _db(app_client, lambda db: db.scalar(select(Run.final_output))) is None


def test_erasing_all_names_every_run_of_a_conversation(app_client, monkeypatch):  # noqa: F811
    runs = {_stop(app_client, _Loop(monkeypatch, text=text))[-1]["run_id"] for text in ("one", "two", "three")}
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        assert app_client.post("/api/v1/runs/redact-all").status_code == 200
        named = []
        while set(named) != runs:
            named += _collect_until(ws, "run_erased")[-1]["run_ids"]
    assert len(named) == 3


#: What an erase before v0.1.68 left of a run: its steps' summaries, and the text it had said.
_CLEARED = {"system_prompt": None, "injected_kb": None}
_THEN = turn_failures._ERASED_WHOLE_SINCE - timedelta(days=1)


@pytest.mark.parametrize("before, left, shown", [
    (True, {}, False),
    (True, {"system_prompt": "You are Arslan."}, True),         # a turn nobody erased
    (True, {"args_full": "{}"}, True),
    (True, {"result_raw": "{}"}, True),
    (False, {}, True),          # it is only old: an erase of today takes the text itself
], ids=["erased", "its prompt is there", "a step's input is there", "a step's output is there", "cleared by its age"])
def test_a_turn_an_older_version_erased_stays_gone(app_client, monkeypatch, before, left, shown):  # noqa: F811
    from server.services import run_redact
    run_id = _stop(app_client, _Loop(monkeypatch))[-1]["run_id"]

    async def age(db):
        for step in await db.scalars(select(RunStep).where(RunStep.run_id == run_id)):
            run_redact._without_bulk(step)
            step.detail = {**step.detail, **{k: v for k, v in left.items() if k != "system_prompt"}}
        await db.execute(update(Run).values(**_CLEARED, **{"started_at": _THEN} if before else {}))
        if "system_prompt" in left:
            await db.execute(update(Run).values(system_prompt=left["system_prompt"]))
        if before:
            await db.execute(update(ArslanMessage).values(timestamp=_THEN - timedelta(seconds=1)))
    _db(app_client, age)
    assert ("turn_stopped" in _reopened(app_client)[0]) is shown


@pytest.mark.parametrize("sent", [
    {"content": "", "images": [{"name": "a.png", "mime_type": "image/png", "data": "AAAA"}]},
    {"content": "tell me about pears", "came_in": "spoken", "sentence": 1},
    {"content": "tell me about pears"},
], ids=["a picture alone", "spoken", "typed"])
def test_every_stopped_turn_has_a_prompt_of_its_own(app_client, monkeypatch, sent):  # noqa: F811
    """What tells it from one an older version erased."""
    from server.services.voice import call as calls
    call = app_client.portal.call(calls.begin, "main", "call-1") if "sentence" in sent else None
    try:
        _stop(app_client, _Loop(monkeypatch), more=sent)
    finally:
        if call:
            app_client.portal.call(call.close)
    assert _db(app_client, lambda db: db.scalar(select(Run.system_prompt)))
    assert _reopened(app_client)[0]["turn_stopped"]["text"] == PART


@pytest.mark.parametrize("ends", [{"final": PART}, {"clarify": CHOICE, "final": PART}, {"clarify": CHOICE}],
                         ids=["a reply", "a choice card after a text", "a choice card alone"])
def test_a_stop_right_after_its_reply_was_stored_shows_nothing_twice(app_client, monkeypatch, ends):  # noqa: F811
    from server.orchestrator import memory
    loop, real = _Loop(monkeypatch), memory.add_message

    async def run_native(**kw):
        if "final" in ends:
            kw["on_chunk"](PART)
        return ends

    async def add_message(conversation_id, role, *args, **kw):
        stored = await real(conversation_id, role, *args, **kw)
        if role == "arslan":
            loop.there.set()
            await asyncio.Event().wait()
        return stored
    monkeypatch.setattr(tool_loop, "run_native", run_native)
    monkeypatch.setattr(memory, "add_message", add_message)
    cancelled = _stop(app_client, loop)[-1]
    asked, reply = _reopened(app_client)
    assert "turn_stopped" not in asked
    assert reply["content"] == ends.get("final") or reply["content"] == "Which pears?\n- Green\n- Red"
    assert reply["run_id"] == (cancelled["run_id"] if "final" in ends else None)       # a card alone has no footer


@pytest.mark.parametrize("more", [{"client_id": "sent-1"}, {}], ids=["the window's", "nobody's"])
def test_a_turn_says_as_it_begins_which_message_it_answers(app_client, monkeypatch, more):  # noqa: F811
    """So that the window that sent several finds the turn's own."""
    [begins] = [f for f in _stop(app_client, _Loop(monkeypatch), more=more) if f["type"] == "stream_start"]
    assert ("answers" in begins, begins.get("answers")) == (bool(more), more.get("client_id"))


def test_the_pages_it_opened_are_not_sent_along(app_client, monkeypatch):  # noqa: F811
    """They stand under a stored reply. Its steps, its files and its pictures come."""
    _stop(app_client, _Loop(monkeypatch))

    async def page(db):
        for step in await db.scalars(select(RunStep)):
            step.ref = {**step.ref, "page": {"url": "https://example.com/pears", "title": "Pears"}}
    _db(app_client, page)
    kept = _reopened(app_client)[0]["turn_stopped"]
    assert kept["process"]["steps"] == 1 and "opened_pages" not in kept


def test_a_cancelled_turn_whose_time_was_up_was_ended_by_its_limit(app_client, monkeypatch):  # noqa: F811
    """As earlier versions wrote a time limit down."""
    _stop(app_client, _Loop(monkeypatch))
    _db(app_client, lambda db: db.execute(update(Run).values(execution_budget={"stop_reason": "wall_seconds"})))
    assert _reopened(app_client)[0]["turn_stopped"]["by"] == "limit"


def test_details_being_erased_are_not_shown_until_they_are(app_client, monkeypatch):  # noqa: F811
    """Erased as it ran, a run's end is written first and erased right after: a window opened in between shows nothing."""
    from server.services import run_redact
    run_id = _stop(app_client, _Loop(monkeypatch))[-1]["run_id"]
    monkeypatch.setattr(run_redact, "was_erased", lambda erased: erased == run_id)
    assert "turn_stopped" not in _reopened(app_client)[0]


def test_details_erased_while_the_turn_still_runs_leave_nothing_of_it(app_client, monkeypatch):  # noqa: F811
    loop = _Loop(monkeypatch)
    frame = _stop(app_client, loop, then=lambda ws, run_id: app_client.post(f"/api/v1/runs/{run_id}/redact"))[-1]
    assert (frame["by"], frame["erased"]) == ("user", True)
    assert "turn_stopped" not in _reopened(app_client)[0]


@pytest.mark.parametrize("used", [0, 10_000], ids=["a clock around it", "its own clock"])
def test_a_turns_time_limit_says_so_beside_the_failure_it_was_told_as(app_client, monkeypatch, used):  # noqa: F811
    async def time_is_up(_kw):
        for clock in execution_budget._clocks.get():
            clock.budget.started -= used
            clock.timeout.reschedule(asyncio.get_running_loop().time())
    _Loop(monkeypatch, notes=[time_is_up])
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "tell me about pears"})
        frames = _collect_until(ws, "run_cancelled")
        _collect_until(ws, "error")
    assert frames[-1]["by"] == "limit"
    [asked] = _reopened(app_client)
    assert asked["turn_stopped"]["by"] == "limit" and asked["turn_stopped"]["text"] == PART
    assert (asked["turn_failed"]["outcome"], asked["turn_failed"]["reason"]) == ("failed", "task_budget_exhausted")
    assert (_row(app_client)["state"], _row(app_client)["outcome"]) == ("failed", "failed")


@pytest.mark.parametrize("counted", [False, True], ids=["the service failed", "out of tokens"])
def test_a_turn_that_failed_shows_no_text_of_its_own(app_client, monkeypatch, counted):  # noqa: F811
    """As live: its error takes the text off the window."""
    async def broke(**kw):
        kw["on_chunk"](PART)
        if counted:
            execution_budget.current().stop("tokens")
        raise RuntimeError("the service went away")
    monkeypatch.setattr(tool_loop, "run_native", broke)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "tell me about pears"})
        _collect_until(ws, "error")
        _collect_until(ws, "task_state")
    if counted:         # as `host_run` records it where nothing in between has put it in words
        _db(app_client, lambda db: db.execute(update(Run).values(error_text="task_budget_exhausted")))
    [asked] = _reopened(app_client)
    assert "turn_stopped" not in asked
    assert (asked["turn_failed"]["reason"] == "task_budget_exhausted") is counted, asked["turn_failed"]


async def test_arslan_quitting_is_told_apart_from_a_stop_and_the_status_stays(execution_db):
    """The turn's task is cancelled with nobody having asked for it, as a quitting server does."""
    entered, events = asyncio.Event(), []

    async def body(emit):
        emit({"type": "stream_chunk", "content": PART})
        entered.set()
        await asyncio.Event().wait()
    async with execution_db() as db:
        db.add(ArslanMessage(conversation_id="quit", role="user", content="tell me about pears"))
        await db.commit()
    task = asyncio.create_task(host_run.execute("quit", "tell me about pears", events.append, body))
    await entered.wait()
    run_id = run_registry.active_for("quit")[0]
    run_registry._tasks[run_id].cancel()
    await asyncio.wait({task}, timeout=SOON_S)
    assert events[-1] == {"type": "run_cancelled", "run_id": run_id, "by": "shutdown"}
    assert not run_registry._stopped
    async with execution_db() as db:
        run = await db.get(Run, run_id)
        assert (run.status, run.error_kind, run.error_text) == ("cancelled", None, "process_interrupted")
        messages = (await db.scalars(select(ArslanMessage))).all()
        [kept] = (await turn_failures.stopped(db, messages)).values()
        assert (kept["by"], kept["text"]) == ("shutdown", PART)
        assert await turn_failures.of(db, messages) == {}


@pytest.mark.parametrize("over", [False, True], ids=["whole", "too long"])
def test_a_long_text_is_cut_at_its_end_and_says_so_and_the_runs_details_have_it_whole(app_client, monkeypatch, over):  # noqa: F811
    assert turn_failures.STOPPED_CHARS == 32_000
    text = "a" * turn_failures.STOPPED_CHARS + "z" * over
    run_id = _stop(app_client, _Loop(monkeypatch, text=text))[-1]["run_id"]
    kept = _reopened(app_client)[0]["turn_stopped"]
    assert (kept["text"], kept.get("cut")) == ("a" * 32_000, True if over else None)
    assert app_client.get(f"/api/v1/runs/{run_id}").json()["run"]["final_output"] == text


def test_it_stands_under_what_the_turn_stored_and_above_what_came_after(app_client, monkeypatch):  # noqa: F811
    """`after`: a message the turn read as it ran and a note stored meanwhile are above it, the next message is not."""
    from server.orchestrator import memory
    from server.services import personal_context

    async def note(kw):
        run_id = personal_context.current().source_run_id
        await memory.add_message("main", "user", "only green ones", run_id=run_id)
        await memory.add_message("main", "arslan", "A command ended.")
    loop = _Loop(monkeypatch, notes=[note])
    _stop(app_client, loop)
    time.sleep(0.05)
    _db(app_client, lambda db: _later(db))
    asked, read, meanwhile, later, following = _reopened(app_client)
    assert asked["turn_stopped"]["after"] == meanwhile["message_id"]
    assert all("turn_stopped" not in m for m in (read, meanwhile, later, following))


async def _later(db):
    db.add_all([ArslanMessage(conversation_id="main", role="arslan", content="Said later."),
                ArslanMessage(conversation_id="main", role="user", content="next")])


def test_it_stands_above_the_next_message_even_one_stored_before_the_turn_was_over(app_client, monkeypatch):  # noqa: F811
    from server.orchestrator import memory

    async def note(_kw):
        await memory.add_message("main", "user", "next")
    _stop(app_client, _Loop(monkeypatch, notes=[note]))
    asked, following = _reopened(app_client)
    assert asked["turn_stopped"]["after"] == asked["message_id"] and "turn_stopped" not in following


def test_two_stops_of_the_same_words_are_each_their_own(app_client, monkeypatch):  # noqa: F811
    first = _stop(app_client, _Loop(monkeypatch, text="one"))[-1]["run_id"]
    second = _stop(app_client, _Loop(monkeypatch, text="two"))[-1]["run_id"]
    assert [(m["turn_stopped"]["run_id"], m["turn_stopped"]["text"]) for m in _reopened(app_client)] == [
        (first, "one"), (second, "two")]


def test_a_deleted_conversation_brings_nothing_back(app_client, monkeypatch):  # noqa: F811
    _stop(app_client, _Loop(monkeypatch))
    assert app_client.delete("/api/v1/conversations/main").status_code < 300
    assert PART not in json.dumps(_reopened(app_client))
