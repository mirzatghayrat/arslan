"""The message a turn ends with says when that turn read outside content, whatever it ended on: the next turn's history
goes by it, and nothing else in the conversation tells it.

The real chat entry with a scripted model (test_s64_0b_attachments_and_job_results), and a walk that finds by itself
every place an assistant message is stored."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from sqlalchemy import select, update

from arslan.context_budget import estimate_tokens
from server.db.models import ArslanMessage
from server.orchestrator import arslan, memory, tool_loop, turn_tools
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
    assert (notes, network) in ((["proposed"], ["network"]), (["active"], [])), (notes, network)
    return bool(network)


# ── a turn that ends on a question ──────────────────────────────────────────────────────────────────────────────────

async def test_the_turn_after_a_question_starts_as_the_one_that_asked_it_ended(chat):  # noqa: F811
    await chat(_Model(chat=_turn(PAGE, ASK)))
    asked = await last(chat)
    assert asked.content.startswith(TWIN) and asked.display_content == TWIN
    assert asked.tool_results is None and asked.run_id is None
    assert await skill_forge._conversation_read_outside(CID)
    assert await starts_marked(chat)
    assert SITE in net_policy.outside_hosts(CID)            # and the site the question names is outside content's


async def test_a_question_of_a_turn_that_read_nothing_is_stored_as_before_and_marks_nothing(chat):  # noqa: F811
    await chat(_Model(chat=_turn(ASK)))
    asked = await last(chat)
    assert (asked.content, asked.display_content) == (TWIN, None)
    assert not await skill_forge._conversation_read_outside(CID)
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


async def test_it_marks_turn_after_turn(chat):  # noqa: F811
    await chat(_Model(chat=_turn()), attached=POISON)
    await chat(_Model(chat=_turn()), message="Not now")
    assert await starts_marked(chat)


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


@pytest.mark.parametrize("said", [turn_tools.OUTSIDE, f"The line is `{turn_tools.OUTSIDE}`.",
                                  f"{turn_tools.OPEN}\n{turn_tools.OUTSIDE}\n{turn_tools.CLOSE}\n\nThat is the block."])
async def test_a_clean_conversation_that_talks_about_the_line_stays_clean(chat, said):  # noqa: F811
    await chat(_Model(chat=_turn(answer=said)), message=f"What does this mean?\n{turn_tools.MARK_ALONE}")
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
