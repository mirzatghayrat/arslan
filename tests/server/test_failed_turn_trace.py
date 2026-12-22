"""A chat turn that failed says so after the conversation is reopened, and in the list.

Found on main (04ed879c4): a model service that answered 400 left only the user's message. The live `error` frame and
the run's record said why; the reopened conversation and GET /conversations said nothing. Both are now read off the
run's record (`server/services/turn_failures.py`): nothing is stored a second time. Examples are synthetic.
"""
import asyncio
import threading
from datetime import datetime, timedelta

import pytest

from arslan.execution_budget import BudgetExceeded
from server.db.models import ArslanMessage, Run
from server.db.task_models import CompanionTask, TaskAttempt
from server.orchestrator import memory, tool_loop
from server.orchestrator.model_call import ModelCallError
from server.services import host_run
from tests.server.test_run_command_confirm_flow import _collect_until, app_client  # noqa: F401 (fixture)

NOW = datetime(2026, 12, 1, 9, 0)


def _refused() -> ModelCallError:
    return ModelCallError("input", status=400, excerpt="the request has an unsupported field", attempts=1,
                          waited_s=0, recoveries=[])


def _loop(monkeypatch, *answers):
    """Each turn takes the next answer: an exception to raise, or the reply's text."""
    left = list(answers)

    async def run_native(**kwargs):
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        kwargs["on_chunk"](answer)
        return {"final": answer, "escalation": None, "tool_trace": [], "stop_reason": None, "history_compacted": False}
    monkeypatch.setattr(tool_loop, "run_native", run_native)


def _turn(app_client, text, until):  # noqa: F811
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": text})
        frame = _collect_until(ws, until)[-1]
        _collect_until(ws, "task_state")          # the turn's last frame: it is over, its run is recorded
        return frame


def _reopened(app_client) -> list[dict]:  # noqa: F811
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        return ws.receive_json()["messages"]


def _row(app_client, cid="main") -> dict:  # noqa: F811
    return next(r for r in app_client.get("/api/v1/conversations").json() if r["conversation_id"] == cid)


def test_the_reopened_conversation_and_the_list_say_the_turn_failed_as_the_live_view_did(app_client, monkeypatch):  # noqa: F811
    _loop(monkeypatch, _refused(), "Here it is.")
    live = _turn(app_client, "sum up the notes", "error")
    [asked] = _reopened(app_client)
    assert asked["role"] == "user" and asked["turn_failed"]["outcome"] == "failed"
    assert asked["turn_failed"]["reason"] == live["message"] and "unsupported field" in live["message"]
    assert isinstance(asked["turn_failed"]["run_id"], int)
    row = _row(app_client)
    assert (row["state"], row["outcome"]) == ("failed", "failed")

    _turn(app_client, "sum up the notes", "stream_end")         # the same message again, and it works
    first, again, reply = _reopened(app_client)
    assert first["turn_failed"] == asked["turn_failed"]         # that turn did fail, and still says so
    assert "turn_failed" not in again and "turn_failed" not in reply
    row = _row(app_client)
    assert (row["state"], row["outcome"]) == ("done_unseen", None)


@pytest.mark.parametrize("words", [("go", "go"), ("read it", "and the other one")])
@pytest.mark.parametrize("failed", [0, 1])
def test_a_second_message_sent_while_the_first_still_runs_keeps_each_result_at_its_own(app_client, monkeypatch, failed, words):  # noqa: F811
    waiting = threading.Event()
    answers = ["Here it is.", "Here it is."]
    answers[failed] = _refused()
    _loop(monkeypatch, *answers)
    answered = tool_loop.run_native

    async def once_both_are_sent(**kwargs):
        await asyncio.to_thread(waiting.wait, 20)
        return await answered(**kwargs)
    monkeypatch.setattr(tool_loop, "run_native", once_both_are_sent)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": words[0]})
        _collect_until(ws, "stream_start")
        ws.send_json({"type": "user_message", "content": words[1]})
        _collect_until(ws, "queued")
        waiting.set()
        ends = ["stream_end", "stream_end"]
        ends[failed] = "error"
        _collect_until(ws, ends[0])
        _collect_until(ws, "dequeued")
        _collect_until(ws, ends[1])
        _collect_until(ws, "task_state")          # the second turn is over, its run is recorded
    asked = [m for m in _reopened(app_client) if m["role"] == "user"]
    assert [m["content"] for m in asked] == list(words)
    assert ["turn_failed" in m for m in asked] == [failed == 0, failed == 1]


async def test_what_the_model_reads_as_history_is_unchanged(client):
    await _seed(client, _asked(), _run("failed", error_kind="HostError", error_text="HTTP 400"))
    context = await memory.assemble_working_context("c-1")
    assert [m["content"] for m in context["history"]] == ["go"]


# --- the runs a message's turn could be ------------------------------------------------------------------------------

def _asked(content="go", *, at=0, **kw) -> ArslanMessage:
    return ArslanMessage(conversation_id="c-1", role="user", content=content, timestamp=NOW + timedelta(minutes=at), **kw)


def _run(status, *, text="go", at=1, **kw) -> Run:
    return Run(conversation_id="c-1", user_message=text, status=status, kind=kw.pop("kind", "host"),
               started_at=NOW + timedelta(minutes=at), **kw)


async def _seed(client, *rows) -> None:
    async with client.db_maker() as db:
        for row in rows:                 # one by one: their ids in this order
            db.add(row)
            await db.flush()
        await db.commit()


async def _list(client) -> tuple:
    row = (await client.get("/api/v1/conversations")).json()[0]
    return row["state"], row["outcome"]


async def _thread(client) -> list:
    from server.ws.arslan import _history
    return [(m["content"], m.get("turn_failed")) for m in await _history("c-1")]


async def test_a_turn_a_restart_cut_short_reads_interrupted(client):
    run = _run("interrupted")
    await _seed(client, _asked(), run)
    assert await _thread(client) == [
        ("go", {"run_id": run.id, "outcome": "interrupted", "reason": "process_interrupted"})]
    assert await _list(client) == ("unfinished", "interrupted")


@pytest.mark.parametrize("run", [
    lambda: _run("cancelled"),                                        # the user's own stop
    lambda: _run("recording"),                                        # still going
    lambda: _run("failed", text="another message", error_kind="HostError"),    # an undone turn's: undo keeps the run
    lambda: _run("failed", at=-1, error_kind="HostError"),            # before the message
    lambda: _run("failed", kind="replay", error_kind="HostError"),    # not a turn
])
async def test_other_runs_say_nothing_about_the_message(client, run):
    await _seed(client, _asked(), run())
    assert await _thread(client) == [("go", None)]
    assert await _list(client) == ("idle", None)


async def test_a_background_jobs_failed_run_is_not_the_turns(client):
    run = _run("failed", error_kind="HostError", error_text="job broke")
    await _seed(client, _asked(), run)
    await _seed(client, CompanionTask(id="t-job", conversation_id="c-1", attempt_id="a-job", budget={},
                                      privacy={"driver": {"kind": "background"}}),
                TaskAttempt(id="a-job", task_id="t-job", number=1, spec_revision=1, run_ids=[run.id]))
    assert await _thread(client) == [("go", None)]
    assert await _list(client) == ("idle", None)


async def test_a_later_message_with_the_same_words_keeps_its_own_result(client):
    await _seed(client, _asked(), _run("completed"), _asked(at=2), _run("failed", at=3, error_kind="HostError", error_text="no"))
    first, second = await _thread(client)
    assert first == ("go", None) and second[1]["reason"] == "no"


async def test_a_message_with_no_run_does_not_take_a_later_ones(client):
    await _seed(client, _asked(), _asked(at=2), _run("failed", at=3, error_kind="HostError", error_text="no"))
    assert [bool(failed) for _text, failed in await _thread(client)] == [False, True]


async def test_a_run_that_could_be_either_of_two_messages_is_shown_at_neither(client):
    """Not how the window stores them (a message waits for the turn before it), so nothing says which run is whose."""
    await _seed(client, _asked(), _asked(at=1), _run("failed", at=2, error_kind="HostError", error_text="no"),
                _run("completed", at=3))
    assert await _thread(client) == [("go", None), ("go", None)]
    assert await _list(client) == ("idle", None)


async def test_a_reply_broken_off_partway_is_a_failed_conversation_and_its_text_says_so(client):
    run = _run("failed", error_kind="model_error_after_text")
    await _seed(client, _asked(), run)
    await _seed(client, ArslanMessage(conversation_id="c-1", role="arslan", content="Half… (interrupted)", run_id=run.id))
    assert await _thread(client) == [("go", None), ("Half… (interrupted)", None)]
    assert await _list(client) == ("failed", "failed")


async def test_a_message_read_mid_turn_keeps_the_conversation_failed(client):
    run = _run("failed", error_kind="HostError", error_text="no")
    await _seed(client, _asked(), run)
    await _seed(client, _asked("and this too", at=2, run_id=run.id))
    assert [bool(failed) for _text, failed in await _thread(client)] == [True, False]
    assert await _list(client) == ("failed", "failed")


# Made-up keys, joined so no scanner reads one here.
_KEY = "AbCdEfGhIjKlMnOp" + "QrStUvWxYz0123456789"
_HEX = "0a1b2c3d4e5f6071" + "8293a4b5c6d7e8f9"
_UUID = "3f2b8c1e-55aa-4d0e" + "-9c1f-0a1b2c3d4e5f"


@pytest.mark.parametrize("said, kept", [
    ("HTTP 400: api_key=sk-proj-" + _KEY + " is not allowed", "HTTP 400: api_key=[removed] is not allowed"),
    ("HTTP 401: Incorrect API key provided: gsk_" + _KEY + ".", "HTTP 401: Incorrect API key provided: [removed]."),
    ("HTTP 401: invalid key xai-" + _KEY, "HTTP 401: invalid key [removed]"),
    ("no access for hf_" + _KEY + ", ask for it", "no access for [removed], ask for it"),
    ("HTTP 401 for url https://api.example.test/v1?key=" + _HEX + "&alt=json",
     "HTTP 401 for url https://api.example.test/v1?key=[removed]&alt=json"),
    ("HTTP 401 for url https://bob:hunter22pass@api.example.test/v1", "HTTP 401 for url https://[removed]@api.example.test/v1"),
    ("HTTP 401 for url https://bob:hun,ter22@api.example.test/v1", "HTTP 401 for url https://[removed]@api.example.test/v1"),
    ("see https://a.example.test,contact:support@b.example.test", "see https://a.example.test,[removed]@b.example.test"),
    ("x-api-key " + _HEX + " not allowed", "x-api-key [removed] not allowed"),
    ("header 'Bearer " + _HEX + "' refused", "header '[removed]' refused"),
    ("密钥" + _HEX + "无效", "密钥[removed]无效"),
    ("wrong password: hunter22", "wrong password: [removed]"),
    ("HTTP 401: Incorrect API key provided: " + _UUID + ".", "HTTP 401: Incorrect API key provided: [removed]."),
    ("HTTP 400 for url https://api.example.test/v1?key=" + "abcxyz" + "&alt=json",
     "HTTP 400 for url https://api.example.test/v1?key=[removed]&alt=json"),
    ("refused: {'Authorization': 'Basic " + "Ym9iOmJv" + "Yg=='}", "refused: {'Authorization': 'Basic [removed]'}"),
    ("model gpt-5 refused key " + _HEX, "model gpt-5 refused key [removed]"),
])
async def test_a_key_in_the_reason_is_masked_and_the_sentence_stays(client, said, kept):
    await _seed(client, _asked(), _run("failed", error_kind="HostError", error_text=said))
    [(_text, failed)] = await _thread(client)
    assert failed["reason"] == kept


@pytest.mark.parametrize("said", [
    "Error: api_key is required",
    "HTTP 401: Your API key is invalid or has been revoked",
    "Missing API key: set it in Settings",
    "HTTP 403: access token is expired",
    "The model claude-opus-5-6-20260901 is not available. See https://docs.example.test/errors/model_not_found",
    "ServiceQuotaExceededException: too many tokens for DeepSeek-V3.2 (request 3f2b8c1e-55aa-4d0e-9c1f-0a1b2c3d4e5f)",
    "Write to help@example.test, not https://example.test",
    "Model qwen3a1b2c3d4e5f6 not found",
    "The model `acme/tuned0a1b2c3d4e5f6a7b` does not exist",
    "Basic authentication is required, no Authorization: header was sent",
    "task_budget_exhausted",
])
async def test_a_reason_with_no_key_in_it_reads_as_it_was(client, said):
    await _seed(client, _asked(), _run("failed", error_kind="HostError", error_text=said))
    [(_text, failed)] = await _thread(client)
    assert failed["reason"] == said


# --- one judgement for the notice and the list -------------------------------------------------------------------------

def _task(*runs, task="t") -> list:
    """A chat turn's task: each resume is an attempt with a run of its own, with the same words and no new message."""
    return [CompanionTask(id=task, conversation_id="c-1", attempt_id=f"{task}-{len(runs)}", budget={}, privacy={}),
            *(TaskAttempt(id=f"{task}-{n}", task_id=task, number=n, spec_revision=1, run_ids=[run.id])
              for n, run in enumerate(runs, 1))]


def _said(content, *, at, **kw) -> ArslanMessage:
    return ArslanMessage(conversation_id="c-1", role="arslan", content=content, timestamp=NOW + timedelta(minutes=at), **kw)


#: What happened, in order, each step's runs flushed before the next (they need ids), and how the last turn ended.
LAST_TURNS = {
    "paused, resumed, failed": ([lambda _: [_asked(), _run("failed", error_kind="HostError", error_text="task_no_progress"),
                                            _run("failed", at=5, error_kind="HostError", error_text="HTTP 500")],
                                 lambda runs: _task(*runs)], ("failed", "HTTP 500")),
    "cut, resumed, failed": ([lambda _: [_asked(), _run("interrupted"), _run("failed", at=5, error_kind="HostError", error_text="HTTP 500")],
                              lambda runs: _task(*runs)], ("failed", "HTTP 500")),
    "cut twice": ([lambda _: [_asked(), _run("interrupted"), _run("interrupted", at=5)],
                   lambda runs: _task(*runs)], ("interrupted", "process_interrupted")),
    "cut, resumed, stopped by the user": ([lambda _: [_asked(), _run("interrupted"), _run("cancelled", at=5)],
                                           lambda runs: _task(*runs)], None),
    "cut, resumed, still going": ([lambda _: [_asked(), _run("interrupted"), _run("recording", at=5)],
                                   lambda runs: _task(*runs)], None),
    "failed, resumed, answered": ([lambda _: [_asked(), _run("failed", error_kind="HostError", error_text="no"), _run("completed", at=5)],
                                   lambda runs: [*_task(*runs), _said("Here it is.", at=6, run_id=runs[1].id)]], None),
    "broke off partway, resumed, failed": (
        [lambda _: [_asked(), _run("failed", error_kind="model_error_after_text")],
         lambda runs: [_said("Half… (interrupted)", at=2, run_id=runs[0].id), _run("failed", at=5, error_kind="HostError", error_text="no")],
         lambda runs: _task(*runs)], ("failed", "no")),
    "answered, then its run ended on an error": (
        [lambda _: [_asked(), _run("failed", error_kind="HostError", error_text="no")],
         lambda runs: [_said("Here it is.", at=2, run_id=runs[0].id)]], None),
    "two runs of two tasks": ([lambda _: [_asked(), _run("interrupted"), _run("failed", at=5, error_kind="HostError", error_text="no")],
                               lambda runs: [*_task(runs[0]), *_task(runs[1], task="u")]], None),
    "a job done, then a failed turn": ([lambda _: [_said("The job is done.", at=-5, job_outcome="done"), _asked(),
                                                   _run("failed", error_kind="HostError", error_text="no")]], ("failed", "no")),
    "a job done, then a turn cut short": ([lambda _: [_said("The job is done.", at=-5, job_outcome="done"), _asked(),
                                                      _run("interrupted")]], ("interrupted", "process_interrupted")),
    "a failed turn, then a background command's end": (
        [lambda _: [_asked(), _run("failed", error_kind="HostError", error_text="no"),
                    _said("sleep ended", at=3, background_end='{"task": "x"}')]], ("failed", "no")),
    "a message read mid-turn, then a restart": (
        [lambda _: [_asked(), _run("interrupted")], lambda runs: [_asked("and this too", at=2, run_id=runs[0].id)]],
        ("interrupted", "process_interrupted")),
    "the same words again read mid-turn, cut, resumed, failed": (
        [lambda _: [_asked(), _run("interrupted")],
         lambda runs: [_asked("go", at=2, run_id=runs[0].id), _run("failed", at=5, error_kind="HostError", error_text="no")],
         lambda runs: _task(*runs)], ("failed", "no")),
}


async def _play(client, steps) -> None:
    runs: list[Run] = []
    for step in steps:
        rows = step(runs)
        await _seed(client, *rows)
        runs += [row for row in rows if isinstance(row, Run)]


@pytest.mark.parametrize("case", list(LAST_TURNS))
async def test_the_list_and_the_notice_say_the_same_of_the_last_turn(client, case):
    steps, ended = LAST_TURNS[case]
    await _play(client, steps)
    said = [(text, failed["outcome"], failed["reason"]) for text, failed in await _thread(client) if failed]
    assert said == ([("go", *ended)] if ended else [])
    state, outcome = await _list(client)
    if ended:
        assert (state, outcome) == ({"failed": "failed", "interrupted": "unfinished"}[ended[0]], ended[0])
    else:
        assert state not in ("failed", "unfinished") and outcome is None


async def test_a_job_that_ends_after_the_failed_turn_keeps_its_own_outcome_in_the_list(client):
    await _seed(client, _asked(), _run("failed", error_kind="HostError", error_text="no"),
                _said("The job is done.", at=3, job_outcome="done"))
    assert [bool(failed) for _text, failed in await _thread(client)] == [True, False]
    assert await _list(client) == ("done_unseen", "done")


async def test_a_scheduled_reply_after_the_failed_turn_is_the_lists_last_word(client):
    """It has a run of its own and no `job_outcome`; the notice stays at the turn that failed."""
    await _play(client, [lambda _: [_asked(), _run("failed", error_kind="HostError", error_text="no"),
                                    _run("completed", text="Every morning: the news", at=5)],
                         lambda runs: [_said("The news.", at=6, run_id=runs[1].id)]])
    assert [bool(failed) for _text, failed in await _thread(client)] == [True, False]
    assert await _list(client) == ("done_unseen", None)


async def test_a_reply_saved_before_the_time_limit_is_a_new_reply_in_the_list(client):
    await _play(client, [lambda _: [_asked(), _run("failed", error_kind="HostError", error_text="task_budget_exhausted")],
                         lambda runs: [_said("Here it is.", at=2, run_id=runs[0].id)]])
    assert await _list(client) == ("done_unseen", None)


async def test_a_task_resumed_after_a_later_message_no_longer_reads_as_failed_once_it_answered(client):
    """The first message's task was resumed after the second message: its last run is still that turn's end."""
    await _play(client, [lambda _: [_asked(), _run("failed", error_kind="HostError", error_text="no"), _asked("thanks", at=2),
                                    _run("completed", text="thanks", at=3), _run("completed", at=5)],
                         lambda runs: _task(runs[0], runs[2])])
    assert await _thread(client) == [("go", None), ("thanks", None)]


@pytest.mark.parametrize("turns", [3, 60])
async def test_reading_the_failures_asks_the_database_as_often_for_a_long_conversation_as_for_a_short_one(client, turns):
    from sqlalchemy import event, select

    from server.services import turn_failures
    await _seed(client, *(row for n in range(turns) for row in (
        _asked(f"m{n}", at=2 * n), _run("failed", text=f"m{n}", at=2 * n + 1, error_kind="HostError", error_text="no"))))
    async with client.db_maker() as db:
        messages = (await db.execute(select(ArslanMessage).order_by(ArslanMessage.id))).scalars().all()
        asked = []
        event.listen(db.get_bind(), "before_cursor_execute", lambda *a: asked.append(a[2]))
        assert len(await turn_failures.of(db, messages)) == turns
    assert len(asked) <= 4


async def test_the_phone_is_sent_what_it_was(client):
    await _seed(client, _asked(), _run("failed", error_kind="HostError", error_text="no"))
    listed = (await client.get("/api/v1/phone/conversations?limit=50")).json()["conversations"]
    assert [row["state"] for row in listed] == ["idle"]
    history = (await client.get("/api/v1/phone/conversations/c-1/history")).json()
    assert "turn_failed" not in str(history) and "failed" not in str(history)


@pytest.mark.parametrize("exc, said", [
    (RuntimeError("the disk is full"), "the disk is full"),
    (TimeoutError(), "task_execution_failed"),                # the code the live frame carries (ws/arslan._stop_code)
    (BudgetExceeded("Execution budget exhausted: tool_calls."), "task_budget_exhausted"),
    (ValueError(), "ValueError"),
])
async def test_an_exception_that_ends_a_turn_is_recorded_as_failed_in_the_live_views_words(execution_db, exc, said):
    async def body(emit):
        raise exc

    with pytest.raises(type(exc)):
        await host_run.execute("c-1", "go", lambda event: None, body)
    async with execution_db() as db:
        run = await db.get(Run, 1)
    assert (run.status, run.error_text) == ("failed", said)


@pytest.mark.parametrize("ends, status", [(RuntimeError("its task was taken over"), "interrupted"), ("Here it is.", "completed")])
async def test_a_turn_still_ending_in_the_old_process_after_a_restart_stays_interrupted_unless_it_answered(execution_db, ends, status):
    """The new process marks every open run at its start; the old one may still be finishing its last step. What that
    ends in is the restart's doing: two conversations the same restart cut read the same."""
    from server.services.run_reaper import mark_interrupted_runs

    async def body(emit):
        assert await mark_interrupted_runs() == 1
        if isinstance(ends, Exception):
            raise ends
        return ends
    try:
        await host_run.execute("c-1", "go", lambda event: None, body)
    except RuntimeError:
        pass
    async with execution_db() as db:
        assert (await db.get(Run, 1)).status == status


def test_a_turn_its_own_time_limit_ended_says_what_the_live_view_said(app_client, monkeypatch):  # noqa: F811
    """The limit reaches the run as a cancellation, as the user's stop does; only the stop leaves no notice."""
    from arslan import execution_budget

    async def three_seconds():
        return execution_budget.Budget(execution_budget.Limits(wall_seconds=3))

    async def run_native(**_kwargs):
        await asyncio.sleep(60)
    monkeypatch.setattr(execution_budget, "_budget_factory", three_seconds)
    monkeypatch.setattr(tool_loop, "run_native", run_native)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "sum up"})
        live = _collect_until(ws, "error")[-1]           # the turn's last frame here: its run is recorded by then
    [asked] = _reopened(app_client)
    assert live["message"] == "task_budget_exhausted"
    assert (asked["turn_failed"]["outcome"], asked["turn_failed"]["reason"]) == ("failed", live["message"])
    assert _row(app_client)["state"] == "failed"


def test_a_turn_the_user_stopped_leaves_no_notice(app_client, monkeypatch):  # noqa: F811
    from server.services import run_registry

    async def run_native(**_kwargs):
        await asyncio.sleep(60)
    monkeypatch.setattr(tool_loop, "run_native", run_native)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "sum up"})
        _collect_until(ws, "stream_start")
        app_client.portal.call(run_registry.cancel, run_registry.active_for("main")[0])
        _collect_until(ws, "run_cancelled")
        _collect_until(ws, "task_state")
    [asked] = _reopened(app_client)
    assert "turn_failed" not in asked
    assert _row(app_client)["outcome"] is None
