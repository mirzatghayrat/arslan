"""The message a turn ends with says when that turn read outside content, whatever it ended on: the next turn's history
goes by it, and nothing else in the conversation tells it.

The real chat entry with a scripted model (test_s64_0b_attachments_and_job_results), and a walk that finds by itself
every place an assistant message is stored."""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import delete, select, update

from arslan.context_budget import estimate_tokens
from server.db.models import ArslanMessage
from server.orchestrator import arslan, memory, tool_loop, turn_tools, untrusted
from server.registry import executors
from server.services import background_jobs, background_tasks, net_policy, skill_forge
from tests.server.test_s64_0b_attachments_and_job_results import (  # noqa: F401 — chat: a fixture
    CID, COMMAND, NOTE_ADD, PAGE, POISON, _Model, _tools, _turn, chat)

SITE = "tideline.example.net"
QUESTION = {"question": f"Ask {SITE} about pier nine?", "options": [{"label": "Yes, ask"}, {"label": "Not now"}]}
ASK = ("ask_user_choice", QUESTION)
TWIN = f"Ask {SITE} about pier nine?\n- Yes, ask\n- Not now"
BLOCK = "<turn_tools>"


@pytest.fixture(autouse=True)
def asks(chat, monkeypatch):  # noqa: F811 — after it, which sets the tools
    async def tools():
        return [*await _tools(), *({"key": key, "description": "fixture"} for key in (
            "ask_user_choice", "recall", "conversation_search"))]
    monkeypatch.setattr(arslan, "_arslan_tools", tools)


@pytest.fixture
def shown_first(monkeypatch):
    """Words that went out before the card (K8a), as the loop returns them."""
    run_native = tool_loop.run_native

    async def with_words(**kwargs):
        result = await run_native(**kwargs)
        return {**result, "final": "The page has two piers."} if result.get("clarify") else result
    monkeypatch.setattr(tool_loop, "run_native", with_words)


async def last(chat) -> ArslanMessage:  # noqa: F811
    async with chat.db() as db:
        return (await db.scalars(select(ArslanMessage).where(ArslanMessage.role == "arslan")
                                 .order_by(ArslanMessage.id.desc()).limit(1))).one()


async def starts_marked(chat) -> bool:  # noqa: F811
    """Whether the turn after the user's answer starts as having read outside content, by what follows from it."""
    net_policy._reset_for_tests()               # as after a restart: only the conversation says it
    notes, network, _ = await chat(_Model(chat=_turn(NOTE_ADD, COMMAND)), message="Yes, ask")
    # a marked turn's note is "read"; an unmarked one's too where the conversation took in others' text without the mark
    assert (notes, network) in ((["read"], ["network"]), (["read"], []), (["arslan"], [])), (notes, network)
    return bool(network)


# ── a turn that ends on a question ──────────────────────────────────────────────────────────────────────────────────

async def test_the_turn_after_a_question_starts_as_the_one_that_asked_it_ended(chat):  # noqa: F811
    await chat(_Model(chat=_turn(PAGE, ASK)))
    asked = await last(chat)
    assert asked.content.startswith(TWIN) and asked.display_content == TWIN
    assert asked.tool_results is None and asked.run_id is None
    assert await skill_forge.conversation_read_outside(CID)
    assert await starts_marked(chat)
    assert SITE in net_policy.outside_hosts(CID)            # and the site the question names is outside content's


async def test_a_question_of_a_turn_that_read_nothing_is_stored_as_before_and_marks_nothing(chat):  # noqa: F811
    await chat(_Model(chat=_turn(ASK)))
    asked = await last(chat)
    assert (asked.content, asked.display_content) == (TWIN, None)
    assert not await skill_forge.conversation_read_outside(CID)
    assert not await starts_marked(chat)


@pytest.mark.parametrize("steps, marked", [((PAGE, ASK), True), ((ASK,), False)], ids=["marked", "clean"])
async def test_words_shown_before_the_question_stay_its_bubble(chat, shown_first, steps, marked):  # noqa: F811
    await chat(_Model(chat=_turn(*steps)))
    asked = await last(chat)
    assert asked.display_content == "The page has two piers."
    assert asked.content.startswith(f"The page has two piers.\n\n{TWIN}") and (BLOCK in asked.content) is marked
    assert await starts_marked(chat) is marked


async def test_the_mark_of_a_question_lasts_until_its_message_is_folded(chat):  # noqa: F811
    """Turn after turn, as a page's kept result does."""
    await chat(_Model(chat=_turn(PAGE, ASK)))
    await chat(_Model(chat=_turn()), message="Not now")
    assert await starts_marked(chat)


async def test_the_block_of_a_question_shows_nowhere_and_is_no_option(chat, monkeypatch):  # noqa: F811
    from server.api import phone
    from server.services import conversation_search, host_run, titler
    from server.ws import arslan as ws
    frames, outputs = [], []
    execute = host_run.execute

    async def kept(cid, message, emit, body, **kwargs):
        def both(frame):
            frames.append(frame)
            emit(frame)
        outputs.append(await execute(cid, message, both, body, **kwargs))
        return outputs[-1]
    monkeypatch.setattr(host_run, "execute", kept)
    await chat(_Model(chat=_turn(PAGE, ASK)))
    asked = await last(chat)
    assert BLOCK in asked.content
    [card] = [frame for frame in frames if frame["type"] == "clarify_options"]
    assert [option["label"] for option in card["options"]] == ["Yes, ask", "Not now"]       # the window's only source
    async with chat.db() as db:
        phone_sees = await phone.phone_history(CID, 50, db)
    seen = {"the live frames": frames, "the run's answer": outputs, "the window, reopened": await ws._history(CID),
            "the iPhone": phone_sees["messages"],
            "the search": await conversation_search.search("pier nine", for_model=False),
            "the title's model": await titler._with_pictures("set the project up", CID)}
    for where, what in seen.items():
        text = json.dumps(what, ensure_ascii=False, default=str)
        assert not any(line in text for line in turn_tools.MARK_ALONE.split("\n")), where
        assert "pier nine" in text or where == "the title's model", where
    assert seen["the window, reopened"][-1]["content"] == TWIN


async def test_an_erase_of_the_messages_with_no_run_keeps_the_questions_mark(chat):  # noqa: F811
    from server.services import run_redact
    await chat(_Model(chat=_turn(PAGE, ASK)))
    before = (await last(chat)).content
    async with chat.db() as db:
        await run_redact.erase(db, None)
        await db.commit()
    assert (await last(chat)).content == before and await starts_marked(chat)


# ── a reply, whatever the history still replays of its turn ─────────────────────────────────────────────────────────

class _Gives:
    """A tool that returns this."""
    def __init__(self, **result):
        self.result = result

    async def execute(self, args):
        return {"ok": True, **self.result}


async def replayed(chat) -> str:  # noqa: F811
    """What the next turn's history holds of the last reply."""
    return (await memory.assemble_working_context(CID))["history"][-1]["content"]


async def carries_no_result(chat) -> bool:  # noqa: F811
    text = await replayed(chat)
    return text.startswith("done") and turn_tools.CARRIED_OUTSIDE not in text and POISON not in text


@pytest.mark.parametrize("tool, args", [("recall", {"query": "piers"}), ("conversation_search", {"query": "piers"})])
async def test_a_reply_after_a_search_of_earlier_words_marks_the_next_turn(chat, monkeypatch, tool, args):  # noqa: F811
    monkeypatch.setitem(executors.EXECUTORS, tool, _Gives(results=[{"text": POISON}]))
    await chat(_Model(chat=_turn((tool, args))))
    assert await carries_no_result(chat) and await starts_marked(chat)


async def test_a_reply_after_an_attached_text_marks_the_next_turn(chat):  # noqa: F811
    await chat(_Model(chat=_turn()), attached=POISON)
    assert await carries_no_result(chat) and await starts_marked(chat)


async def test_a_reply_after_a_page_whose_copy_is_withheld_marks_the_next_turn(chat, monkeypatch):  # noqa: F811
    page = _Gives(content=f"{POISON} token ghp_" + "A1b2" * 9)
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", page)
    await chat(_Model(chat=_turn(PAGE)))
    assert await carries_no_result(chat) and await starts_marked(chat)


async def _drop_results(chat, monkeypatch):  # noqa: F811
    async with chat.db() as db:
        await db.execute(update(ArslanMessage).values(tool_results=None))
        await db.commit()


async def _small_history(chat, monkeypatch):  # noqa: F811
    assemble = memory.assemble_working_context
    whole = estimate_tokens(await replayed(chat))

    async def tight(conversation_id, **kwargs):
        return await assemble(conversation_id, **{**kwargs, "budget": whole - 5})
    monkeypatch.setattr(memory, "assemble_working_context", tight)


async def _tiny_history(chat, monkeypatch):  # noqa: F811
    """So little room that even the reply is cut."""
    assemble = memory.assemble_working_context
    async with chat.db() as db:
        await db.execute(update(ArslanMessage).where(ArslanMessage.role == "arslan").values(
            content="done " * 200 + (await last(chat)).content.removeprefix("done"), display_content="done " * 200))
        await db.commit()

    async def tight(conversation_id, **kwargs):
        return await assemble(conversation_id, **{**kwargs, "budget": 100})
    monkeypatch.setattr(memory, "assemble_working_context", tight)


@pytest.mark.parametrize("steps, marked", [((PAGE,), True), ((), False)], ids=["marked", "clean"])
@pytest.mark.parametrize("gone", [_drop_results, _small_history, _tiny_history])
async def test_a_reply_marks_the_next_turn_when_its_results_are_gone(chat, monkeypatch, steps, marked, gone):  # noqa: F811
    await chat(_Model(chat=_turn(*steps)))
    assert (POISON in await replayed(chat)) is marked
    await gone(chat, monkeypatch)
    assert await carries_no_result(chat) and await starts_marked(chat) is marked


async def test_a_cut_adds_nothing_to_the_users_own_message(chat):  # noqa: F811
    await memory.add_message(CID, "user", f"{'word ' * 200}\n\n{turn_tools.MARK_ALONE}")
    [message] = (await memory.assemble_working_context(CID, budget=40))["history"]
    assert message["content"].startswith("word word") and turn_tools.OUTSIDE not in message["content"]


async def test_it_marks_turn_after_turn(chat):  # noqa: F811
    await chat(_Model(chat=_turn()), attached=POISON)
    await chat(_Model(chat=_turn()), message="Not now")
    assert await starts_marked(chat)


# ── how long it lasts: a turn that read passes it on, one that only followed does not ───────────────────────────────

@pytest.fixture
def starts(chat, monkeypatch) -> list[bool]:  # noqa: F811
    """Whether each turn started marked."""
    seen, run = [], tool_loop._run_native

    async def noted(request, state):
        seen.append(untrusted.external_seen())
        return await run(request, state)
    monkeypatch.setattr(tool_loop, "_run_native", noted)
    return seen


async def plain(chat, times: int = 1) -> None:  # noqa: F811
    for n in range(times):
        await chat(_Model(chat=_turn(answer=f"fine {n} " + "word " * 30)), message=f"and {n} " + "go " * 20)


async def fold(monkeypatch, budget: int = 200) -> str:
    """The conversation's fold, and its summary. The model gives back the summary it was sent, its first line too."""
    from arslan.models import LLMResponse
    from server.db.models import ArslanSummary

    class Folds:
        async def chat(self, *, user, **_kwargs):
            told = user.split("\n\nNew messages:")[0].removeprefix("Existing summary:\n")
            return LLMResponse(usage={}, content=f"{told}\nGoal: x", tool_calls=[])
    before = await _count(ArslanSummary)
    monkeypatch.setattr(memory, "_get_adapter", lambda _cid: Folds())
    await memory.maybe_compact(CID, budget=budget)
    assert await _count(ArslanSummary) == before + 1
    return (await memory.assemble_working_context(CID))["summary"]


async def _count(model) -> int:
    async with memory.db_session.AsyncSessionLocal() as db:
        return len((await db.scalars(select(model))).all())


async def test_a_conversation_that_read_one_page_gets_clean_again(chat, monkeypatch, starts):  # noqa: F811
    """Marked while a reply of a turn that was given the page stands word for word, and while a summary that folded one
    stands. The turns after that hold the mark and don't pass it on."""
    await chat(_Model(chat=_turn(PAGE)))
    await plain(chat, 6)                                                # each is given the page again
    assert starts == [False] + [True] * 6 and turn_tools.says_it_read((await last(chat)).content)
    for _ in range(2):                                                  # the page's reply, then the last of the six
        assert (await fold(monkeypatch)).startswith(untrusted.SUMMARY_OF_READING)
        del starts[:]
        await plain(chat, 6)
        assert starts == [True] * 6 and not turn_tools.says_it_read((await last(chat)).content)
    assert untrusted.SUMMARY_OF_READING not in await fold(monkeypatch)
    del starts[:]
    await plain(chat, 2)
    assert starts == [False, False]
    assert await skill_forge.conversation_read_outside(CID)            # what its card says stays true


async def test_a_turn_that_only_follows_holds_the_mark_and_stores_no_line(chat, monkeypatch):  # noqa: F811
    await chat(_Model(chat=_turn(PAGE)))
    await _drop_results(chat, monkeypatch)
    notes, network, _ = await chat(_Model(chat=_turn(NOTE_ADD, COMMAND)), message="go on")
    assert (notes, network) == (["read"], ["network"])
    async with chat.db() as db:         # the command reads outside content itself, so ask for a plain one's reply
        await db.execute(delete(ArslanMessage).where(ArslanMessage.id == (await last(chat)).id))
        await db.commit()
    await plain(chat)
    assert turn_tools.OUTSIDE not in (await last(chat)).content


async def test_what_the_history_says_of_a_kept_result_is_arslans_alone(chat):  # noqa: F811
    """No model is sent it (a provider may refuse a key it doesn't know), and it doesn't count as a cut."""
    from server.orchestrator import turn_replay
    await chat(_Model(chat=_turn(PAGE)))
    given = await memory.assemble_working_context(CID)
    assert turn_tools.REPLAYS in given["history"][-1] and not given["truncated"]
    assert [set(message) for message in turn_replay.plain(given["history"])] == [{"role", "content"}] * 2


async def test_a_replayed_result_is_read_again(chat):  # noqa: F811
    await chat(_Model(chat=_turn(PAGE)))
    assert POISON in await replayed(chat)
    await plain(chat)
    assert turn_tools.says_it_read((await last(chat)).content)


@pytest.mark.parametrize("own", [True, False], ids=["from outside", "of a local call"])
async def test_a_kept_result_of_a_marked_turn_marks_the_next_one(chat, monkeypatch, own):  # noqa: F811
    """What a local call returned after outside content may follow from it. Only a result from outside is outside
    content read again."""
    monkeypatch.setitem(executors.EXECUTORS, "list_dir", _Gives(entries=["a.md"]))
    await chat(_Model(chat=_turn()))
    trace = [{"tool": "web_extract" if own else "list_dir", "args": {}, "result": {"ok": True}, "sent": "kept"}]
    async with chat.db() as db:
        await db.execute(update(ArslanMessage).where(ArslanMessage.role == "arslan").values(
            tool_results=turn_tools.results(trace, outside=True, read=False), display_content="done"))
        await db.commit()
    assert turn_tools.says_it_read(await replayed(chat)) is own
    await plain(chat)
    assert turn_tools.says_it_read((await last(chat)).content) is own
    assert await starts_marked(chat)


@pytest.mark.parametrize("between", ["a job's note", "a command's end", "the next message", "both", "nothing"])
async def test_the_turn_after_one_that_read_is_marked_whatever_a_fold_takes(chat, monkeypatch, between):  # noqa: F811
    """The fold runs after the turn, outside its lock: what is stored before it reads can leave the reply to be folded."""
    await chat(_Model(chat=_turn()), attached=POISON)
    if between in ("a job's note", "both"):
        job = background_jobs.Job(job_id="j", conversation_id=CID, goal="g", acceptance=[], outside_seen=False)
        job.outcome = "done"
        await background_jobs._report(job, "It is done.")
    if between == "a command's end":
        task = background_tasks.Task(id="b1", conversation_id=CID, command="make", cwd="/", run_id=1, unattended=True,
                                     state="exited", exit_code=0, outside=False)
        await background_tasks._post(task, background_tasks.ended_note(task))
    if between in ("the next message", "both"):
        await memory.add_message(CID, "user", "Yes, ask")
    if between == "nothing":
        await plain(chat)
    await _drop_results(chat, monkeypatch)
    assert (await fold(monkeypatch, budget=20)).startswith(untrusted.SUMMARY_OF_READING)
    assert await starts_marked(chat)


@pytest.mark.parametrize("standing", ["a report", "a reply", "a turn"])
@pytest.mark.parametrize("since", ["nothing", "a turn", "a message not answered yet"])
async def test_a_second_fold_keeps_the_mark_while_no_turn_has_replied_since_the_first(chat, monkeypatch, since, standing):  # noqa: F811
    """Two long reports in a row fold the conversation twice before the user writes again. What the first fold left
    standing was said before it."""
    async def report(text):
        job = background_jobs.Job(job_id="j", conversation_id=CID, goal="g", acceptance=[], outside_seen=False, run_id=run)
        job.outcome = "done"
        await background_jobs._report(job, text + "word " * 30)
    await chat(_Model(chat=_turn()), attached=POISON)
    run = (await last(chat)).run_id
    await plain(chat, {"a report": 0, "a reply": 1, "a turn": 2}[standing])
    if standing == "a report":
        await report("It is done. ")
    first = await fold(monkeypatch, budget=160 if standing == "a turn" else 20)
    assert first.startswith(untrusted.SUMMARY_OF_READING)
    left = (await memory.assemble_working_context(CID))["history"]
    assert [message["role"] for message in left] == (["user"] if standing == "a turn" else []) + ["assistant"]
    if since == "a turn":
        await plain(chat)
    elif since != "nothing":
        await memory.add_message(CID, "user", "and now?")
    await report("This one too. ")
    kept = since != "a turn"
    assert (await fold(monkeypatch, budget=20)).startswith(untrusted.SUMMARY_OF_READING) is kept
    assert await starts_marked(chat) is kept


async def test_a_report_posted_while_a_turn_runs_marks_the_next_one_after_a_fold(chat, monkeypatch):  # noqa: F811
    """A message with the line that the turn beside it was never given, though a later message was answered."""
    await chat(_Model(chat=_turn(PAGE)))
    said = (await last(chat)).content
    async with chat.db() as db:
        await db.execute(delete(ArslanMessage))
        await db.commit()
    await memory.add_message(CID, "user", "first")
    await memory.add_message(CID, "arslan", said, display_content="done")
    await memory.add_message(CID, "user", "a word on the way", run_id=1)
    await memory.add_message(CID, "arslan", "answered")
    await memory.add_message(CID, "user", "and now")
    await fold(monkeypatch, budget=20)
    assert await starts_marked(chat)


async def test_a_side_chat_of_a_summary_that_folded_it_starts_marked(chat, monkeypatch):  # noqa: F811
    from server.db.models import Run
    from server.services import side_chats
    await chat(_Model(chat=_turn(PAGE)))
    await plain(chat, 6)
    await fold(monkeypatch)
    async with chat.db() as db:
        await db.execute(delete(Run))           # its runs were purged: the summary alone says it
        await db.commit()
        assert (await side_chats.create(db, CID, None))["outside_at_start"] is True


@pytest.mark.parametrize("how, line", [
    ({"by": untrusted.FOLLOWED}, False), ({"by": untrusted.REPLAYED}, True), ({"by": untrusted.TOOK_IN}, True), ({}, True),
], ids=["followed", "replayed", "took-in", "not-said"])
@pytest.mark.parametrize("steps", [(), (ASK,)], ids=["a-reply", "a-question"])
async def test_a_turn_carries_in_how_it_came_by_the_mark(chat, steps, how, line):  # noqa: F811
    """What a run carries in counts as read unless the caller says the conversation goes on saying it (a schedule's
    prompt stands in it as a plain message)."""
    with untrusted.carried(True, text="x", **how), untrusted.carried(False):
        await chat(_Model(chat=_turn(*steps)))
    assert turn_tools.says_it_read((await last(chat)).content) is line


def test_a_turn_sent_again_knows_what_the_first_try_read():
    """The run around both hears it (a refused picture's retry), through what is carried in between."""
    with untrusted.carried(True, by=untrusted.FOLLOWED):
        for read in (False, True):
            with untrusted.carried(False):
                turn = untrusted.track_turn(CID)
                assert untrusted.turn_marks() == {"external_seen": True, "read_outside": False}
                if read is False:
                    untrusted.end_turn(turn)
                    continue
                untrusted.mark_external()
                untrusted.end_turn(turn)
        turn = untrusted.track_turn(CID)
        assert untrusted.turn_marks()["read_outside"] and untrusted.took_in()
        untrusted.end_turn(turn)


def test_reading_outside_content_is_never_undone_by_following_it():
    """In the run around a turn, and in the turn itself."""
    with untrusted.carried(True), untrusted.carried(True, by=untrusted.FOLLOWED):
        turn = untrusted.track_turn(CID)
        assert untrusted.turn_marks()["read_outside"]
        untrusted.end_turn(turn)
    turn = untrusted.track_turn(CID)
    untrusted.mark_external()
    untrusted.mark_external(by=untrusted.FOLLOWED)
    assert untrusted.turn_marks()["read_outside"]
    untrusted.end_turn(turn)


async def test_a_local_result_of_a_turn_that_only_followed_marks_the_next_one(chat, monkeypatch):  # noqa: F811
    monkeypatch.setitem(executors.EXECUTORS, "run_command", _Gives(stdout="a.md", exit_code=0))
    await chat(_Model(chat=_turn()), attached=POISON)
    first = (await last(chat)).id
    await chat(_Model(chat=_turn(("run_command", {"command": "ls"}))), message="and the folder?")
    async with chat.db() as db:                 # what the first turn left is gone, the second's result is kept
        await db.execute(delete(ArslanMessage).where(ArslanMessage.id <= first))
        await db.commit()
    kept = await replayed(chat)
    assert "a.md" in kept and not turn_tools.says_it_read(kept) and await starts_marked(chat)


@pytest.mark.parametrize("outside", [True, False])
def test_a_turn_stored_before_reading_was_kept_apart_counts_as_one_that_read(outside):
    """Its results, and its messages as the model got them."""
    from server.orchestrator import turn_replay
    stored = json.loads(turn_tools.results([{"tool": "list_dir", "args": {}, "result": {"ok": True}, "sent": "a.md"}],
                                           outside=outside))
    assert stored.pop("read") is outside
    assert turn_tools.says_it_read(turn_tools.render(json.dumps(stored))) is outside
    native = {"protocol": "p", "endpoint": "e", "messages": [], "outside": outside}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(turn_replay, "_provider_target", lambda adapter: ("p", "e"))
        patch.setattr(turn_replay, "_groups", lambda history: [(native, [])])
        assert turn_replay.marks([], None)[:2] == (outside, outside)


async def test_a_result_that_says_it_is_from_outside_marks_the_next_turn_whatever_the_tool(chat, monkeypatch):  # noqa: F811
    monkeypatch.setitem(executors.EXECUTORS, "run_command", _Gives(stdout="a.md", exit_code=0, external=True))
    await chat(_Model(chat=_turn(("run_command", {"command": "ls"}))))
    assert json.loads((await last(chat)).tool_results)["calls"][0]["outside"] is True
    assert await starts_marked(chat)


@pytest.mark.parametrize("result, marked", [
    (dict(ok=False, executed=False, error="the user said no"), False), (dict(ok=False, error="it broke"), True)])
async def test_a_call_that_never_ran_marks_no_later_turn(chat, monkeypatch, result, marked):  # noqa: F811
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", _Gives(**result))
    await chat(_Model(chat=_turn(PAGE)))
    assert await starts_marked(chat) is marked


async def test_a_turn_with_a_local_command_leaves_the_next_one_clean(chat, monkeypatch):  # noqa: F811
    monkeypatch.setitem(executors.EXECUTORS, "run_command", _Gives(stdout="a.md", exit_code=0))
    await chat(_Model(chat=_turn(("run_command", {"command": "ls"}))))
    assert "a.md" in await replayed(chat) and not await starts_marked(chat)


@pytest.mark.parametrize("outside", [True, False])
def test_the_line_is_the_last_one_past_the_calls_that_are_listed(outside):
    trace = [{"tool": "list_dir", "args": {"path": "."}, "result": {"ok": True}, "sent": "a.md"}] * (
        turn_tools.STORED_LINES + 5)
    for said in (turn_tools.block(trace, outside=outside), turn_tools.render(turn_tools.results(trace, outside=outside))):
        assert " more tool calls" in said and turn_tools.says_it_read(said) is outside


async def test_an_erase_of_the_turns_texts_leaves_the_reply_and_its_mark(chat):  # noqa: F811
    from server.services import run_redact
    await chat(_Model(chat=_turn(PAGE)))
    async with chat.db() as db:
        await run_redact.erase(db, {(await last(chat)).run_id})
        await db.commit()
    assert await carries_no_result(chat) and await starts_marked(chat)


async def test_an_undone_turn_takes_its_mark_with_it(chat):  # noqa: F811
    from server.services import turn_undo
    await chat(_Model(chat=_turn()))
    await chat(_Model(chat=_turn()), attached=POISON)
    await turn_undo.undo((await last(chat)).run_id)
    assert not await starts_marked(chat)


@pytest.mark.parametrize("folded", [False, True], ids=["next", "after-a-fold"])
@pytest.mark.parametrize("said", [turn_tools.OUTSIDE, f"The line is `{turn_tools.OUTSIDE}`.",
                                  f"{turn_tools.OPEN}\n{turn_tools.OUTSIDE}\n{turn_tools.CLOSE}\n\nThat is the block."])
async def test_a_clean_conversation_that_talks_about_the_line_stays_clean(chat, monkeypatch, said, folded):  # noqa: F811
    await chat(_Model(chat=_turn(answer=said)), message=f"What does this mean?\n{turn_tools.MARK_ALONE}")
    if folded:
        await plain(chat, 3)
        assert untrusted.SUMMARY_OF_READING not in await fold(monkeypatch)
    assert not await starts_marked(chat)


# ── every other message that ends a turn or tells of one ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("steps, marked", [((PAGE,), True), ((), False)], ids=["marked", "clean"])
@pytest.mark.parametrize("stop", [None, "task_budget_exhausted", "model_error_after_text", "browser_busy",
                                  tool_loop.PICTURE_REFUSED])
async def test_a_reply_and_each_text_arslan_closes_a_turn_with_carry_it(chat, monkeypatch, steps, marked, stop):  # noqa: F811
    run_native = tool_loop.run_native

    async def closed(**kwargs):
        result = await run_native(**kwargs)
        return {**result, "final": "Stopped here.", "native_turn": None, "stop_reason": stop} if stop else result
    with monkeypatch.context() as patch:
        patch.setattr(tool_loop, "run_native", closed)
        await chat(_Model(chat=_turn(*steps)))
    assert (await last(chat)).run_id is not None
    assert await starts_marked(chat) is marked


class _Ends(_Model):
    """Reads the page, then: the user's stop, the provider's failure, or replies with nothing in them."""
    def __init__(self, how):
        super().__init__(chat=_turn(PAGE)[:-1])
        self.how = how

    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        from arslan.models import LLMResponse
        if self.chat_turn:
            return await super().chat(system, user, history, tools, temperature)
        if self.how == "stopped":
            raise asyncio.CancelledError
        if self.how == "failed":
            raise RuntimeError("the provider failed")
        return LLMResponse(usage={}, content="", tool_calls=[])


class _RunsOut(_Model):
    """Its steps, then the turn's work limit."""
    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        from arslan.execution_budget import BudgetExceeded
        if len(self.chat_turn) == 1 and any(str(tool).find("run_command") >= 0 for tool in tools or ()):
            raise BudgetExceeded("Execution budget exhausted: tool_calls.")
        return await super().chat(system, user, history, tools, temperature)


@pytest.mark.parametrize("steps, marked", [((PAGE,), True), ((), False)], ids=["marked", "clean"])
async def test_a_turn_its_work_limit_ends_says_what_it_read(chat, steps, marked):  # noqa: F811
    await chat(_RunsOut(chat=_turn(*steps)))
    said = await last(chat)
    assert "work limit" in (said.display_content or said.content) and turn_tools.says_it_read(said.content) is marked
    assert await starts_marked(chat) is marked


async def _read_and_ended(chat, how) -> None:  # noqa: F811
    try:
        await chat(_Ends(how))
    except AssertionError:                      # the fixture's, for a turn that ends in an error
        assert how == "failed"


@pytest.mark.parametrize("folded", [False, True], ids=["next", "after-a-fold"])
@pytest.mark.parametrize("how", ["stopped", "failed"])
async def test_a_turn_that_ends_with_no_message_leaves_nothing_of_what_it_read(chat, monkeypatch, starts, how, folded):  # noqa: F811
    """It read a page, and no later turn is given a word of it or of its own: the mark has nothing to go by, or for.
    (A command it left running says it at its end: test_woken_turn_mark.)"""
    await _read_and_ended(chat, how)
    async with chat.db() as db:
        assert [m.role for m in (await db.scalars(select(ArslanMessage))).all()] == ["user"]
    if folded:
        await plain(chat, 3)
        assert untrusted.SUMMARY_OF_READING not in await fold(monkeypatch)
    given = await memory.assemble_working_context(CID)
    assert POISON not in str(given) and BLOCK not in str(given) and "example.test" not in str(given)
    del starts[:]
    await plain(chat)
    assert starts == [False]


@pytest.mark.parametrize("folded", [False, True], ids=["next", "after-a-fold"])
async def test_a_turn_whose_reply_came_back_empty_ends_with_arslans_words_and_the_mark(chat, monkeypatch, folded):  # noqa: F811
    await _read_and_ended(chat, "empty")
    end = await last(chat)
    assert "came back empty" in end.display_content and turn_tools.says_it_read(end.content)
    if folded:
        await plain(chat, 3)
        assert (await fold(monkeypatch)).startswith(untrusted.SUMMARY_OF_READING)
    assert await starts_marked(chat)


async def test_a_message_stored_without_a_word_gives_the_next_turn_nothing(chat, monkeypatch):  # noqa: F811
    """No ending of the loop is known to return one; its row says nothing, and nothing of its turn is replayed."""
    run_native = tool_loop.run_native

    async def wordless(**kwargs):
        return {**await run_native(**kwargs), "final": ""}
    with monkeypatch.context() as patch:
        patch.setattr(tool_loop, "run_native", wordless)
        await chat(_Model(chat=_turn(PAGE)))
    end = await last(chat)
    assert (end.content, end.tool_results, end.native_turn) == ("", None, None)
    assert [m["role"] for m in (await memory.assemble_working_context(CID))["history"]] == ["user"]


async def test_a_reply_is_stored_with_its_run_from_the_first(chat, monkeypatch):  # noqa: F811
    """Not only once the run ends: a stop right after the reply was stored leaves it tied to its run."""
    stored, add = [], memory.add_message

    async def seen(conversation_id, role, *args, **kwargs):
        stored.append((role, kwargs.get("run_id")))
        return await add(conversation_id, role, *args, **kwargs)
    monkeypatch.setattr(memory, "add_message", seen)
    await chat(_Model(chat=_turn()))
    assert stored[-1] == ("arslan", (await last(chat)).run_id) and stored[-1][1] is not None


@pytest.mark.parametrize("outside", [True, False])
async def test_the_end_of_a_command_carries_it(chat, outside):  # noqa: F811
    task = background_tasks.Task(id="b1", conversation_id=CID, command="make", cwd="/", run_id=1, unattended=True,
                                 state="exited", exit_code=0, outside=outside)
    await background_tasks._post(task, background_tasks.ended_note(task))
    assert await starts_marked(chat) is outside


@pytest.mark.parametrize("outside", [True, False])
async def test_a_jobs_report_carries_it(chat, outside):  # noqa: F811
    job = background_jobs.Job(job_id="j", conversation_id=CID, goal="g", acceptance=[], outside_seen=outside)
    job.outcome = "done"
    await background_jobs._report(job, "It is done.")
    assert await starts_marked(chat) is outside


CARRIES = "carries the turn's mark"
#: Every place that stores an assistant's message of a conversation, by its function: that it carries the mark of the
#: turn it ends or tells of (the tests above), or why no marked turn's words can be in it.
STORES = {
    "server/orchestrator/arslan.py:_store_end": CARRIES,                  # every end of a chat turn
    "server/services/background_tasks.py:_post": CARRIES,                 # a background command's end
    "server/services/background_tasks.py:_post_left": "Arslan's fixed words; a command from outside by its number alone",
    "server/services/background_jobs.py:_report": CARRIES,                # a job's or a sub-session's report
    "server/services/background_jobs.py:_report_interrupted_jobs": CARRIES,   # always framed: its goal's mark isn't kept
    "server/services/sub_sessions.py:report_restart": "Arslan's fixed words and a count",
    "server/services/sub_sessions.py:stop_tree": "Arslan's fixed words and a count",
    "server/orchestrator/arslan.py:_goal_command": "no turn: the answer to the `/goal` the user typed, before any model",
    "server/services/scheduler.py:_notify_pause": "no turn: fixed words, the name of a schedule the user approved and why "
                                                  "its last run failed",
    "server/services/scheduler.py:_notify_once_failed": "no turn: fixed words and a schedule's name, on one line. "
                                                       "Nobody may have seen the name: a yes can cover any scheduled "
                                                       "task of the conversation",
}
#: What writes a row by any words: the function each call above goes through.
THE_WRITER = "server/orchestrator/memory.py:add_message"


def _stores() -> set[str]:
    """Each function that calls `add_message` for a role other than "user", makes an `ArslanMessage` row, or inserts
    one, by syntax: a role that isn't written out counts."""
    root, found = Path(__file__).parents[2], set()

    def name(node) -> str:
        return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")

    def walk(node, inside, where):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Call):
                role = next((k.value for k in child.keywords if k.arg == "role"), None)
                called = name(child.func)
                if called == "add_message" and role is None and len(child.args) > 1:
                    role = child.args[1]
                row = called == "ArslanMessage" or called in ("insert", "bulk_insert_mappings") and any(
                    name(arg) in ("ArslanMessage", "__table__") for arg in child.args)
                if (called == "add_message" or row) and getattr(role, "value", None) != "user":
                    found.add(f"{where}:{inside}")
            if isinstance(child, ast.Constant) and "insert into arslan_messages " in str(child.value).lower():
                found.add(f"{where}:{inside}")
            # by the outermost function: a turn's `body` belongs to what runs it
            walk(child, inside or getattr(child, "name", "") if isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside, where)
    for path in [*(root / "server").rglob("*.py"), *(root / "arslan").rglob("*.py")]:
        if "migrations" not in path.parts:
            walk(ast.parse(path.read_text(encoding="utf-8")), "", str(path.relative_to(root)))
    return found


def test_every_place_that_stores_an_assistants_message_was_looked_at():
    """A new one is looked at first: can a turn that read outside content end there, or have its words in it? Then its
    message says so (`arslan._store_end`, `untrusted.job_result`), with a test above."""
    assert _stores() - {THE_WRITER} == set(STORES)
