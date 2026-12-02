"""I1 (v0.1.66 plan §4): the facts Arslan owes the model, as turn-note lines.

The user's previous chat turn failed and why, in Arslan's fixed words and never the stored text; nobody is
at the Mac on a phone turn; the macOS permissions Arslan Hands reports off, in the status block only when it
renders anyway. A fact that can't be read is left out and the turn goes on. `ARSLAN_I1_OFF` leaves any of
them out for I2's comparison (H10). Examples are synthetic.
"""
import asyncio
import json
import os
import shutil
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from server.db.models import Run, ScheduledTask, ScheduledTaskRun
from server.db.task_models import CompanionTask, TaskAttempt
from server.orchestrator import agent_status, arslan, tool_loop
from server.orchestrator import turn_context_facts as facts
from server.services import hands_client, hands_service, provider_error_messages
from tests.server import test_trajectory_golden as golden

RAW_402 = ('Error code: 402 {"error":{"message":"This request requires more credits","metadata":'
           '{"key":"sk-or-v1-xxxxxxxx"}}}')
PAYMENT = provider_error_messages.MESSAGES["en"]["payment"]


async def _run(db, conversation_id, status, error_kind=None, error_text=None, kind="host", age=None, ended_ago=None):
    async with db() as session:
        run = Run(conversation_id=conversation_id, user_message="x", status=status, kind=kind,
                  error_kind=error_kind, error_text=error_text,
                  **({"started_at": datetime.utcnow() - age} if age else {}),
                  **({"ended_at": datetime.utcnow() - ended_ago} if ended_ago is not None else {}))
        session.add(run)
        await session.commit()
        return run.id


def _capture(monkeypatch) -> dict:
    seen = {}

    async def run_native(*, on_chunk, turn_notes=None, quiet_notes=None, **kw):
        seen["notes"] = "\n".join(turn_notes or [])
        seen["quiet"] = "\n".join(quiet_notes or [])
        on_chunk("ok")
        return {"final": "ok", "tool_trace": []}
    monkeypatch.setattr(tool_loop, "run_native", run_native)
    return seen


# failed_turn: the reason

@pytest.mark.parametrize("locale", sorted(provider_error_messages.MESSAGES))
@pytest.mark.parametrize("category", sorted(facts._REASONS))
def test_a_stored_window_sentence_reads_as_arslans_own_reason(locale, category):
    sentence = provider_error_messages.MESSAGES[locale][category]
    assert facts._reason("failed", "HostError", sentence) == facts._REASONS[category]
    # The window adds a retry note after it.
    assert facts._reason("failed", "HostError", sentence + " (retried 3 times)") == facts._REASONS[category]


def test_stored_text_that_is_not_a_window_sentence_is_never_read_or_quoted():
    # Raw text isn't classified: an unrelated "401" or "429" inside it would mislabel the failure.
    for raw in (RAW_402, "tool exited 401 times", "something odd happened"):
        assert facts._reason("failed", "HostError", raw) == facts._UNKNOWN
    # OpenAI's out-of-credit code, which the window doesn't recognise, matched whole.
    for raw in ('{"error":{"code":"insufficient_quota"}}', "Error: insufficient_quota."):
        assert facts._reason("failed", "HostError", raw) == facts._REASONS["payment"]
    assert facts._reason("failed", "HostError", "insufficient_quotas_unrelated") == facts._UNKNOWN
    assert facts._reason("failed", "model_error_after_text", "model_error_after_text") == facts._BROKE_OFF
    assert facts._reason("cancelled", None, None) == facts._STOPPED
    assert facts._reason("interrupted", None, None) == facts._RESTARTED
    assert facts._reason("completed", None, None) is None


# failed_turn: which run

async def test_the_chat_turn_before_this_one_is_read(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", PAYMENT)
    await _run(execution_db, "c-other", "completed")          # another chat, later: not this one's
    current = await _run(execution_db, "c-1", "recording")
    line = await facts.failed_turn("c-1", current)
    assert line is not None and "no credit left" in line and PAYMENT not in line


async def test_a_raw_error_reaches_the_note_only_as_arslans_words(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", RAW_402)
    current = await _run(execution_db, "c-1", "recording")
    line = await facts.failed_turn("c-1", current)
    assert line is not None and facts._UNKNOWN in line
    assert "sk-or" not in line and "402" not in line and "credits" not in line


async def test_a_later_answer_clears_it(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", PAYMENT)
    await _run(execution_db, "c-1", "completed")
    current = await _run(execution_db, "c-1", "recording")
    assert await facts.failed_turn("c-1", current) is None
    assert await facts.failed_turn("c-new", None) is None


async def test_only_host_runs_count(execution_db):
    await _run(execution_db, "c-1", "completed")
    await _run(execution_db, "c-1", "cancelled", kind="replay")
    current = await _run(execution_db, "c-1", "recording")
    assert await facts.failed_turn("c-1", current) is None


async def test_a_run_still_going_beside_this_one_is_passed_over(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", PAYMENT)
    await _run(execution_db, "c-1", "recording")              # a job still running, started before this turn
    current = await _run(execution_db, "c-1", "recording")
    assert "no credit left" in await facts.failed_turn("c-1", current)


async def test_a_run_started_after_this_one_is_not_the_previous_turn(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", PAYMENT)
    current = await _run(execution_db, "c-1", "recording")
    await _run(execution_db, "c-1", "completed")              # started after this turn
    assert "no credit left" in await facts.failed_turn("c-1", current)


async def test_an_old_failure_has_expired(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", PAYMENT, age=facts.MAX_AGE + timedelta(minutes=1))
    current = await _run(execution_db, "c-1", "recording")
    assert await facts.failed_turn("c-1", current) is None


async def test_a_background_job_or_scheduled_fire_is_not_the_users_turn(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", PAYMENT)
    job = await _run(execution_db, "c-1", "cancelled")
    fire = await _run(execution_db, "c-1", "cancelled")
    async with execution_db() as session:
        session.add(CompanionTask(id="t-job", conversation_id="c-1", attempt_id="a-job", budget={},
                                  privacy={"driver": {"kind": "background"}}))
        session.add(TaskAttempt(id="a-job", task_id="t-job", number=1, spec_revision=1, run_ids=[job]))
        task = ScheduledTask(name="daily", prompt="x", schedule_kind="interval")
        session.add(task)
        await session.flush()
        session.add(ScheduledTaskRun(task_id=task.id, run_id=fire, outcome="error"))
        await session.commit()
    current = await _run(execution_db, "c-1", "recording")
    # Not "the user stopped it": the stopped runs were a job and a scheduled fire.
    assert "no credit left" in await facts.failed_turn("c-1", current)


async def _fire(db, conversation_id, *, started_ago, finished=False, run_id=None):
    """A scheduled task of `conversation_id` (None: its own `scheduled-<id>` chat) with one fire row."""
    async with db() as session:
        task = ScheduledTask(name="daily", prompt="x", schedule_kind="interval", conversation_id=conversation_id)
        session.add(task)
        await session.flush()
        now = datetime.utcnow()
        session.add(ScheduledTaskRun(task_id=task.id, started_at=now - started_ago, run_id=run_id,
                                     finished_at=now if finished else None, outcome="ok" if finished else None))
        await session.commit()
        return task.id


async def test_a_fire_still_being_recorded_says_nothing(execution_db):
    """The moment before `record_outcome` writes the fire's run id: its row is open, and the run of its conversation
    that started after the fire did, and just ended, may be the fire's. Nothing is said: no older turn instead."""
    await _run(execution_db, "c-1", "failed", "HostError", PAYMENT, age=timedelta(minutes=10))
    await _fire(execution_db, "c-1", started_ago=timedelta(minutes=5))
    await _run(execution_db, "c-1", "cancelled", age=timedelta(minutes=4), ended_ago=timedelta(seconds=5))
    current = await _run(execution_db, "c-1", "recording")
    assert await facts.failed_turn("c-1", current) is None


async def test_a_fire_in_its_own_chat_is_matched_by_that_chats_id(execution_db):
    task_id = await _fire(execution_db, None, started_ago=timedelta(minutes=5))
    cid = f"scheduled-{task_id}"
    await _run(execution_db, cid, "failed", "HostError", PAYMENT, age=timedelta(minutes=10))
    await _run(execution_db, cid, "cancelled", age=timedelta(minutes=4), ended_ago=timedelta(seconds=5))
    current = await _run(execution_db, cid, "recording")
    assert await facts.failed_turn(cid, current) is None


@pytest.mark.parametrize("where, started_ago, finished", [
    ("c-2", timedelta(minutes=5), False),                       # another chat's fire
    ("c-1", timedelta(minutes=1), False),                       # a fire that began after the user's turn
    ("c-1", timedelta(minutes=5), True),                        # a fire already recorded (its run id written)
    ("c-1", facts.MAX_AGE + timedelta(minutes=5), False),       # a row left open longer than MAX_AGE
])
async def test_a_fire_never_hides_the_users_own_turn(execution_db, where, started_ago, finished):
    await _fire(execution_db, where, started_ago=started_ago, finished=finished)
    await _run(execution_db, "c-1", "cancelled", age=timedelta(minutes=4), ended_ago=timedelta(seconds=5))
    current = await _run(execution_db, "c-1", "recording")
    assert "the user stopped it" in await facts.failed_turn("c-1", current)


async def test_a_fire_row_left_open_never_resurrects_an_old_failure(execution_db):
    """Review of #1081: a fire whose row stayed open (record_outcome raised, or the startup sweep failed) once made every
    later turn look like the fire's, so the walk reached a failure the user's later answers had cleared."""
    await _run(execution_db, "c-1", "failed", "HostError", PAYMENT, age=timedelta(hours=3),
               ended_ago=timedelta(hours=3))
    await _fire(execution_db, "c-1", started_ago=timedelta(hours=2))
    await _run(execution_db, "c-1", "completed", age=timedelta(minutes=90), ended_ago=timedelta(minutes=89))
    await _run(execution_db, "c-1", "completed", age=timedelta(minutes=30), ended_ago=timedelta(minutes=29))
    current = await _run(execution_db, "c-1", "recording")
    assert await facts.failed_turn("c-1", current) is None


async def test_a_fire_row_left_open_never_swallows_a_later_failure(execution_db):
    await _fire(execution_db, "c-1", started_ago=timedelta(hours=2))
    await _run(execution_db, "c-1", "cancelled", age=timedelta(minutes=12), ended_ago=timedelta(minutes=10))
    current = await _run(execution_db, "c-1", "recording")
    assert "the user stopped it" in await facts.failed_turn("c-1", current)


async def test_a_task_the_user_started_in_chat_is_their_turn(execution_db):
    """Every chat turn runs as a task too (driver `host`): only a `background` driver is passed over."""
    await _run(execution_db, "c-1", "completed")
    stopped = await _run(execution_db, "c-1", "cancelled")
    async with execution_db() as session:
        session.add(CompanionTask(id="t-chat", conversation_id="c-1", attempt_id="a-chat", budget={},
                                  privacy={"driver": {"kind": "host"}}))
        session.add(TaskAttempt(id="a-chat", task_id="t-chat", number=1, spec_revision=1, run_ids=[stopped]))
        await session.commit()
    current = await _run(execution_db, "c-1", "recording")
    assert "the user stopped it" in await facts.failed_turn("c-1", current)


async def test_only_this_conversations_tasks_are_looked_at(execution_db):
    # The indexed conversation filter: another chat's background task never decides about this chat's run
    # (`link_run` keeps a task to its own conversation, so this row can't arise in practice).
    stopped = await _run(execution_db, "c-1", "cancelled")
    async with execution_db() as session:
        session.add(CompanionTask(id="t-else", conversation_id="c-2", attempt_id="a-else", budget={},
                                  privacy={"driver": {"kind": "background"}}))
        session.add(TaskAttempt(id="a-else", task_id="t-else", number=1, spec_revision=1, run_ids=[stopped]))
        await session.commit()
    current = await _run(execution_db, "c-1", "recording")
    assert "the user stopped it" in await facts.failed_turn("c-1", current)


async def test_the_chat_turn_carries_it(execution_db, monkeypatch):
    await _run(execution_db, "c-2", "cancelled")
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-2", "go on", lambda e: None)
    assert "previous turn in this chat ended without its answer: the user stopped it" in seen["notes"]


async def test_an_unreadable_history_leaves_the_fact_out_and_the_turn_goes_on(execution_db, monkeypatch):
    async def broken(*args):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(facts, "_last_chat_turn", broken)
    assert await facts.failed_turn("c-1", None) is None
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-3", "hi", lambda e: None)
    assert "notes" in seen


# phone_steps

async def test_a_phone_turn_is_told_nobody_is_at_the_mac(execution_db, monkeypatch):
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-3", "install it", lambda e: None, source="phone")
    assert arslan.PHONE_NOTE in seen["notes"] and facts.PHONE_STEPS in seen["notes"]
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-4", "install it", lambda e: None)
    assert facts.PHONE_STEPS not in seen["notes"]


# mac_permissions

@pytest.fixture(autouse=True)
async def _no_cached_status(monkeypatch):
    monkeypatch.setattr(facts, "_status", {"at": None, "reply": None, "task": None})
    yield
    task = facts._status["task"]
    if task is not None and not task.done():
        task.cancel()


def _hands(monkeypatch, reply, running=True, enabled=True):
    calls = []

    async def call(op, args=None, *, timeout=60.0, start=True):
        calls.append((op, timeout, start))
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(hands_client, "running", lambda: running)
    monkeypatch.setattr(hands_client, "call", call)
    monkeypatch.setattr(hands_service, "settings", lambda: {"enabled": enabled})
    return calls


async def _settled():
    """The background read the last turn started, finished."""
    if facts._status["task"] is not None:
        await facts._status["task"]


async def _read():
    """A first turn, which starts the read and has no fact yet, then the next turn's line."""
    assert await facts.mac_permissions() is None
    await _settled()
    return await facts.mac_permissions()


async def test_only_the_permissions_that_are_off_are_named(monkeypatch):
    calls = _hands(monkeypatch, {"accessibility": True, "screen_recording": False})
    line = await _read()
    assert "Screen Recording" in line and "Accessibility" not in line
    assert calls == [("status", facts.STATUS_TIMEOUT, False)]     # never starts Hands
    for reply in ({"accessibility": True, "screen_recording": True}, {"accessibility": True}):  # none off; not reported
        monkeypatch.setattr(facts, "_status", {"at": None, "reply": None, "task": None})
        _hands(monkeypatch, reply)
        assert await _read() is None


async def test_a_turn_never_waits_for_hands_and_the_answer_is_kept_a_while(monkeypatch):
    calls = _hands(monkeypatch, {"screen_recording": False})
    await _read()
    for _ in range(3):
        assert "Screen Recording" in await facts.mac_permissions()
    assert len(calls) == 1                                       # one read per STATUS_MAX_AGE
    facts._status["at"] -= facts.STATUS_MAX_AGE + 1             # too old: not used, read again behind the turn
    assert await facts.mac_permissions() is None
    await _settled()
    assert len(calls) == 2 and "Screen Recording" in await facts.mac_permissions()


async def test_hands_not_running_or_not_answering_gives_no_fact(monkeypatch):
    calls = _hands(monkeypatch, {"screen_recording": False}, running=False)
    assert await facts.mac_permissions() is None and calls == [] and facts._status["task"] is None
    calls = _hands(monkeypatch, {"screen_recording": False}, enabled=False)
    assert await facts.mac_permissions() is None and calls == [] and facts._status["task"] is None
    _hands(monkeypatch, TimeoutError())
    assert await _read() is None

    def unreadable():
        raise OSError("settings unreadable")
    monkeypatch.setattr(hands_service, "settings", unreadable)
    assert await facts.mac_permissions() is None


async def test_a_wedged_hands_never_holds_the_turn(monkeypatch):
    """A Hands that takes the request and never answers: the real client would then ask for the lost
    reply with a 12 s read (`_recover`). The turn doesn't wait at all; the background read gives up at
    STATUS_TIMEOUT."""
    folder = tempfile.mkdtemp(prefix="hs")        # short: a socket path has a length limit

    async def wedged(reader, writer):
        await reader.readline()
        await asyncio.sleep(60)
    server = await asyncio.start_unix_server(wedged, path=os.path.join(folder, "s.sock"))
    try:
        with open(os.path.join(folder, "ready.json"), "w") as f:
            json.dump({"token": "t", "pid": os.getpid()}, f)
        monkeypatch.setattr(hands_client, "folder", lambda: Path(folder))
        monkeypatch.setattr(hands_client.sys, "platform", "darwin")
        monkeypatch.setattr(hands_service, "settings", lambda: {"enabled": True})
        monkeypatch.setattr(facts, "STATUS_TIMEOUT", 0.3)
        started = time.monotonic()
        assert await facts.mac_permissions() is None
        assert time.monotonic() - started < 0.1
        await _settled()
        assert time.monotonic() - started < 1.5
        assert await facts.mac_permissions() is None
    finally:
        server.close()
        shutil.rmtree(folder, ignore_errors=True)


async def test_hands_is_asked_only_on_a_turn_that_offers_its_tools(execution_db, monkeypatch):
    from server.db.companion_models import ConversationContext
    quick, side = "phone-5d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6", "side-5d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6"
    async with execution_db() as session:
        session.add(ConversationContext(id=quick, kind="quick", no_learning=True))
        session.add(ConversationContext(id=side, kind="side"))
        await session.commit()
    calls = _hands(monkeypatch, {"screen_recording": False})
    for conversation in (quick, side):
        seen = _capture(monkeypatch)
        await arslan._handle_answer(conversation, "what's the weather", lambda e: None, source="phone")
        assert "Arslan Hands" not in seen["notes"] + seen["quiet"]
    assert calls == [] and facts._status["task"] is None
    await arslan._handle_answer("c-6", "click Save", lambda e: None)
    await _settled()
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-6", "click Save", lambda e: None)
    # A quiet line: never in the notes that turn the status block on.
    assert "Arslan Hands" in seen["quiet"] and "Arslan Hands" not in seen["notes"]


async def _loop(monkeypatch, replies, **kw):
    calls = []

    class _Adapter:
        def native_trajectory(self):
            return True

        async def chat_trajectory(self, system, messages, tools=None, tool_choice=None, **_):
            calls.append(json.dumps(messages, ensure_ascii=False, default=str))
            return replies.pop(0)
    adapter = _Adapter()
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    golden._pin_workspace(monkeypatch)
    from server.registry import executors

    class _Search:
        async def execute(self, args):
            return {"ok": True, "results": []}
    monkeypatch.setitem(executors.EXECUTORS, "web_search", _Search())

    async def resolve():
        return [{"key": "web_search", "description": "search"}]
    await tool_loop.run_native(system="SYS", user_content="hi", history=[], emit=lambda e: None,
                               on_chunk=lambda c: None, resolve_tools=resolve, **kw)
    return calls


async def test_a_quiet_line_never_turns_the_status_block_on(monkeypatch):
    quiet = "QUIET-LINE-SYNTHETIC"
    plain = await _loop(monkeypatch, [golden._Resp("Hello.")], quiet_notes=[quiet])
    assert len(plain) == 1 and quiet not in plain[0] and agent_status.OPEN not in plain[0]
    worked = await _loop(monkeypatch, [golden._Resp(None, [golden._tc("web_search", {"query": "q"}, "s1")]),
                                       golden._Resp("Done.")], quiet_notes=[quiet])
    assert quiet not in worked[0] and quiet in worked[1]


# the switch (H10)

async def test_each_fact_switches_off(execution_db, monkeypatch):
    _hands(monkeypatch, {"screen_recording": False})
    await _read()

    async def turn():
        await _run(execution_db, "c-5", "failed", "HostError", PAYMENT)
        seen = _capture(monkeypatch)
        await arslan._handle_answer("c-5", "topped up", lambda e: None, source="phone")
        return seen["notes"] + "\n" + seen["quiet"]

    shown = await turn()
    assert all(text in shown for text in ("no credit left", facts.PHONE_STEPS, "Arslan Hands"))
    monkeypatch.setenv("ARSLAN_I1_OFF", "failed_turn, mac_permissions")
    shown = await turn()
    assert facts.PHONE_STEPS in shown and "no credit left" not in shown and "Arslan Hands" not in shown
    monkeypatch.setenv("ARSLAN_I1_OFF", "all")
    shown = await turn()
    assert arslan.PHONE_NOTE in shown
    assert not any(text in shown for text in ("no credit left", facts.PHONE_STEPS, "Arslan Hands"))
