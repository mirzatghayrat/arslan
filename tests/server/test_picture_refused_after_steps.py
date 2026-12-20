"""A model that refuses the turn's picture after steps have started: the turn ends and says so. The host never runs the
tool loop again from the beginning then, because the new run would know nothing of the steps done and the model would do
them again (a message sent twice). With no step started it runs again without the picture, as before."""
import json

import httpx
import pytest
from sqlalchemy import select

from arslan.models import LLMResponse
from server.db.models import ArslanMessage, CompanionTask, ContextReceiptRecord, TaskAttempt, TaskEvent
from server.orchestrator import arslan, model_step, tool_loop
from server.registry import executors
from server.services import host_run, ocr_fallback, pasted_images, runtime_messages
from server.services.task_repository import repository
from tests.server.scripted_turn import (  # noqa: F401 — the fixtures
    LONG, Reply, Turn, booted_db_fixture, call, refusal, run_turn, table, turn_db_fixture)
from tests.server.test_s64_0b_attachments_and_job_results import CID, PICTURE, _turn, chat  # noqa: F401

SEND, PUSH = "mcp_9__send_message", ("run_command", {"command": "git push"})
REASON = "picture_refused_after_steps"
REFUSED = "this model does not support image input"


class _Model:
    """Asks for `steps`, one per request, then refuses the request `refusals` times, then answers. A request that
    carries no earlier result starts the steps again, as a real model would after a restart."""

    def __init__(self, *steps, refusals=2, first_words=REFUSED):
        self.steps, self.refusals, self.starts, self.words = list(steps), refusals, 0, first_words

    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        if not any(tool["function"]["name"] == SEND for tool in tools or []):
            return LLMResponse(usage={}, content="ok", tool_calls=[])
        done = (str(history) + str(user)).count("receipt-")
        if done < len(self.steps):
            self.starts += done == 0
            return _turn(self.steps[done])[0]
        if self.refusals:
            self.refusals -= 1
            words, self.words = self.words, REFUSED
            raise refusal(400, json.dumps({"error": {"message": words}}))
        return LLMResponse(usage={}, content="All done.", tool_calls=[])


@pytest.fixture
def ran(chat, monkeypatch):  # noqa: F811
    """What each executor ran. The model that refused a picture is forgotten before and after."""
    calls = []

    class Runs:
        def __init__(self, key):
            self.key = key

        async def execute(self, args):
            calls.append(self.key)
            return {"ok": True, "exit_code": 0, "stdout": f"receipt-{len(calls)}", "stderr": ""}

    async def tools():
        return [{"key": key, "description": "fixture"} for key in (SEND, "run_command", "read_file", "update_plan")]

    async def read(images):
        return "words on the picture"
    for key in (SEND, "run_command", "read_file"):
        monkeypatch.setitem(executors.EXECUTORS, key, Runs(key))
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    monkeypatch.setattr(arslan, "_callable_tools", tools)
    monkeypatch.setattr(arslan, "_read_images_locally", read)
    model_step._REFUSES_IMAGES.clear()
    pasted_images._refused.clear()
    yield calls
    model_step._REFUSES_IMAGES.clear()
    pasted_images._refused.clear()


async def _ended(db):
    """(the reply as shown, the task, how many attempts, the finishes on the turn's receipt)."""
    async with db() as session:
        reply = (await session.scalars(select(ArslanMessage).where(ArslanMessage.role == "arslan")
                                       .order_by(ArslanMessage.id.desc()))).first()
        task = (await session.scalars(select(CompanionTask).order_by(CompanionTask.created_at.desc()))).first()
        attempts = (await session.scalars(select(TaskAttempt).where(TaskAttempt.task_id == task.id))).all()
        receipt = (await session.scalars(select(ContextReceiptRecord.receipt))).all()
    finishes = [entry["finish"] for item in receipt for entry in
                (item if isinstance(item, dict) else json.loads(item)).get("requests", ())]
    return reply, task, len(attempts), finishes


@pytest.mark.parametrize("step", [(SEND, {"text": "hi"}), PUSH, ("read_file", {"path": "a.md"})],
                         ids=["send", "command", "read"])
async def test_a_picture_refused_after_a_step_ends_the_turn_and_runs_nothing_again(chat, ran, step):  # noqa: F811
    model = _Model(step)
    with host_run.watching_stop() as stopped:
        await chat(model, images=[PICTURE])
    reply, task, attempts, finishes = await _ended(chat.db)
    assert ran == [step[0]] and model.starts == 1 and attempts == 1
    assert reply.display_content == runtime_messages.render(REASON, "en", count=1)
    assert step[0] in reply.content                            # the next turn's history has the step
    assert (task.phase, task.pause_reason) == ("waiting_user", REASON) and stopped == {"reason": REASON}
    assert finishes.count(REASON) == 1


async def test_the_model_is_remembered_as_refusing_this_conversations_pictures(chat, ran):  # noqa: F811
    """The loop's own recovery does not remember a refusal in words it isn't sure of; the one that ends the turn is sure."""
    unsure = "No endpoints found that support image input"
    assert not ocr_fallback.model_refused_the_image(unsure)
    await chat(_Model((SEND, {"text": "hi"}), first_words=unsure), images=[PICTURE])
    _, task, _, _ = await _ended(chat.db)
    assert task.pause_reason == REASON and ran == [SEND]
    assert [conversation for conversation, _ in pasted_images._refused] == [CID]


async def test_the_count_is_the_steps_started_repeats_and_the_plan_included(chat, ran):  # noqa: F811
    plan = {"items": [{"text": "send it", "status": "in_progress"}]}

    class Plans(_Model):
        async def chat(self, system, user, history=None, tools=None, temperature=0.7):
            if any(tool["function"]["name"] == SEND for tool in tools or []) and not self.starts:
                self.starts = 1
                return _turn(("update_plan", plan))[0]
            return await super().chat(system, user, history, tools, temperature)
    await chat(Plans(PUSH, PUSH, ("read_file", {"path": "a.md"})), images=[PICTURE])
    reply, *_ = await _ended(chat.db)
    assert ran == ["run_command", "run_command", "read_file"]
    assert reply.display_content == runtime_messages.render(REASON, "en", count=4)
    async with chat.db() as db:
        assert len((await db.scalars(select(TaskEvent).where(TaskEvent.kind == "action_started"))).all()) == 3


async def test_a_picture_refused_before_any_step_starts_again_without_it(chat, ran):  # noqa: F811
    class Refuses(_Model):
        async def chat(self, system, user, history=None, tools=None, temperature=0.7):
            if tools and self.refusals:
                self.refusals -= 1
                raise refusal(400, json.dumps({"error": {"message": REFUSED}}))
            return await super().chat(system, user, history, tools, temperature)
    model = Refuses((SEND, {"text": "hi"}))
    await chat(model, images=[PICTURE])
    reply, task, _, finishes = await _ended(chat.db)
    assert ran == [SEND] and model.refusals == 0
    assert reply.display_content == "All done." and task.pause_reason != REASON and REASON not in finishes


@pytest.mark.parametrize("before_any_step", [False, True])
async def test_an_earlier_turns_picture_sent_again_follows_the_same_rule(chat, ran, monkeypatch,  # noqa: F811
                                                                         before_any_step):
    await chat(_Model(refusals=0), images=[PICTURE])                       # accepted, and kept with the conversation
    sent_again = []
    real = tool_loop.run_native

    async def native(**kwargs):
        sent_again.append(kwargs["has_images"])
        return await real(**kwargs)
    monkeypatch.setattr(tool_loop, "run_native", native)

    class First(_Model):
        async def chat(self, system, user, history=None, tools=None, temperature=0.7):
            if before_any_step and tools and self.refusals:
                self.refusals -= 1
                raise refusal(400, json.dumps({"error": {"message": REFUSED}}))
            return await super().chat(system, user, history, tools, temperature)
    await chat(First((SEND, {"text": "hi"})), message="and now send it")
    reply, task, _, _ = await _ended(chat.db)
    assert ran == [SEND]
    if before_any_step:
        assert sent_again == [True, False] and reply.display_content == "All done."
    else:
        assert sent_again == [True] and task.pause_reason == REASON
        assert reply.display_content == runtime_messages.render(REASON, "en", count=1)
        assert pasted_images._refused, "the next turn would send the refused picture again"


async def test_text_already_shown_stays_before_the_ending(monkeypatch, turn_db):
    turn = Turn()
    shown = call("read_file", {"path": "a.md"})
    shown.content = LONG
    await run_turn(turn, monkeypatch, turn_db, [shown, Reply(raises=refusal(400, REFUSED))], tools=table("read_file"),
                   has_images=True)
    ending = runtime_messages.render(REASON, "en", count=1)
    assert turn.returned["final"] == f"{LONG}\n\n{ending}" and turn.returned["stop_reason"] == REASON
    assert [step["tool"] for step in turn.returned["tool_trace"]] == ["read_file"]


@pytest.mark.parametrize("failure,pictures", [(refusal(400, "bad request"), True), (refusal(400, REFUSED), False)],
                         ids=["another-failure", "no-picture"])
async def test_any_other_failure_after_a_step_is_raised_as_before(monkeypatch, turn_db, failure, pictures):
    with pytest.raises(Exception, match="400|bad request|image"):
        await run_turn(Turn(), monkeypatch, turn_db, [call("read_file", {"path": "a.md"}), *[Reply(raises=failure)] * 6],
                       tools=table("read_file"), has_images=pictures)


async def test_only_this_attempts_steps_count(execution_db):
    from tests.server.test_task_repository import started
    first = (await started())["state"]["run_id"]
    async with repository() as repo:
        action = await repo.prepare_action("task-one", first, tool_key="send", arguments={}, effect="external_write")
        assert await repo.steps_started("task-one", first) == 0            # prepared is not started
        await repo.action_started("task-one", first, action["id"])
        await repo.action_finished("task-one", first, action["id"], status="succeeded")
        assert await repo.steps_started("task-one", first) == 1
        await repo.finish("task-one", first, phase="waiting_user", reason="task_input_required")
        again = await repo.start("task-one", (await repo.get("task-one")).version, explicit_resume=True)
        assert await repo.steps_started("task-one", again["state"]["run_id"]) == 0


def test_the_refusal_used_here_is_one_the_matcher_knows():
    assert ocr_fallback.model_refused_the_image(REFUSED) and isinstance(refusal(400, REFUSED), httpx.HTTPStatusError)
