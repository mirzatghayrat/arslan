"""A successful call that can change something may return the same text 12 times before it ends a turn's research; a
read 4 times, the same failure 3 times. A key pressed in a connected browser returns the same text while the page
changes. The three endings are told apart on the turn's receipt and in its task's events."""
# ruff: noqa: F811
import pytest
from sqlalchemy import select

from arslan.runtime_policy import ProgressPolicy
from server.db.models import ContextReceiptRecord, MCPServer, TaskEvent, Tool, Toolset
from server.mcp.catalog import PLAYWRIGHT_TOOL_TIERS
from server.orchestrator import tool_loop
from server.services import task_service
from tests.server.scripted_turn import (  # noqa: F401 — the fixtures
    Reply, Turn, booted_db_fixture, call, card, run_turn, table, turn_db_fixture)
from tests.server.test_cut_answer_keeps_conversation import (  # noqa: F401 — the fixtures
    ASK, _clean, make_client, send, text_reply, tool_reply, world)
from tests.server.test_unfinished_turn_status import _run_as_task

SAME = {"ok": True, "summary": "pressed"}
PAGE = {"ok": True, "summary": "the page"}
FAIL = {"ok": False, "error": "fetch failed: http 403"}
PRESS = "mcp_9__browser_press_key"


def observe(policy, steps):
    """Each step: "a" an acting call with a seen result, "r" a read with one, "n"/"N" a new result of a read or an
    acting call, "f" the same failure. Returns the steps taken when the policy stopped, or None."""
    policy.observe("press", {}, SAME, acts=True)
    policy.observe("look", {}, PAGE)
    for at, step in enumerate(steps, 1):
        if step in "nN":
            policy.observe("look", {}, {"ok": True, "summary": f"new {at}"}, acts=step == "N")
        elif step == "f":
            policy.observe("fetch", {}, FAIL)
        else:
            policy.observe("press" if step == "a" else "look", {}, SAME if step == "a" else PAGE, acts=step == "a")
        if policy.stopped:
            return at
    return None


@pytest.mark.parametrize("steps,stops,why", [
    ("a" * 11, None, None), ("a" * 12, 12, "no_progress_actions"),
    ("r" * 3, None, None), ("r" * 4, 4, "no_progress_reads"),
    ("ff", None, None), ("fff", 3, "no_progress_failures"),
    ("aaaaar", None, None),                                 # a read after five presses doesn't end them
    ("a" * 11 + "rrr", None, None),                         # neither class uses up the other's limit
    ("a" * 11 + "rrr" + "a", 15, "no_progress_actions"), ("a" * 11 + "rrrr", 15, "no_progress_reads"),
    ("ar" * 10, 8, "no_progress_reads"),
    ("a" * 11 + "n" + "a" * 11, None, None), ("rrr" + "N" + "rrr", None, None),     # a new result starts both again
    ("a" * 11 + "n" + "a" * 12, 24, "no_progress_actions"),
    ("a" * 11 + "f" + "a", 13, "no_progress_actions"),      # a failure neither adds nor starts again
    ("faf" + "aaa" + "f", 7, "no_progress_failures"),
])
def test_each_class_has_its_own_limit(steps, stops, why):
    policy = ProgressPolicy()
    assert observe(policy, steps) == stops and policy.stopped_by == why


def test_the_count_and_the_limit_follow_the_call_just_observed():
    policy = ProgressPolicy()
    observe(policy, "aaaaar")
    assert (policy.count, policy.limit) == (1, 4)
    policy.observe("press", {}, SAME, acts=True)
    assert (policy.count, policy.limit) == (6, 12)
    policy.observe("fetch", {}, FAIL)
    assert (policy.count, policy.limit) == (1, 3)


# ---- the sequences measured with Playwright MCP 0.0.88 on 2026-12-20, the texts it returned ----

PRESSED = "### Ran Playwright code\n```js\n// Press ArrowRight\nawait page.keyboard.press('ArrowRight');\n```"


def _shot(page, n):
    return (f"### Result\n- [Screenshot of viewport](.playwright-mcp/page-2026-12-20T03-40-{n:02d}-786Z.png)\n"
            "### Ran Playwright code")


def _snapshot(page, n):
    head = f"### Page\n- Page URL: http://127.0.0.1:8932/{page}.html\n- Page Title: Deck\n"
    return head + (f'### Snapshot r{n}\n- heading "Slide {n}" [ref=e{n}]' if page == "text" else
                   '### Snapshot r1\n- heading "Deck" [ref=e2]')


RETURNS = {
    "browser_press_key": lambda page, n: PRESSED + (
        f"\n### Page\n- Page URL: http://127.0.0.1:8932/hash.html#{n}" if page == "hash" else ""),
    "browser_take_screenshot": _shot, "browser_snapshot": _snapshot,
    "browser_evaluate": lambda page, n: f"### Result\n{n}\n### Ran Playwright code"}
KEY, SHOT, SNAP, EVAL = RETURNS


@pytest.mark.parametrize("page,sequence,before,now,why", [
    ("hash", [KEY], None, None, None),                      # 1: the address changes, so the text does
    ("text", [KEY], 5, 13, "no_progress_actions"),
    ("text", [KEY, SHOT], None, None, None),                # 2
    ("text", [KEY, SNAP], None, None, None),                # 3
    ("text", [KEY, EVAL], None, None, None),                # 4
    ("colour", [KEY], 5, 13, "no_progress_actions"),        # 5: slides that differ only in colour
    ("colour", [KEY, SHOT], None, None, None),
    ("colour", [KEY, SNAP], 3, 5, "no_progress_reads"),
    ("stuck", [KEY, SHOT], None, None, None),               # 6: nothing happens; a screenshot's name hides it
    ("stuck", [KEY], 5, 13, "no_progress_actions"),
    ("stuck", [KEY, SNAP], 3, 5, "no_progress_reads"),
])
def test_the_measured_sequences_stop_in_this_round(page, sequence, before, now, why):
    def stops(policy, graded):
        policy.observe("browser_navigate", {}, {"ok": True, "summary": "opened"}, acts=graded)
        for n in range(1, 21):
            for tool in sequence:
                policy.observe(tool, {}, {"ok": True, "summary": RETURNS[tool](page, n)},
                               acts=graded and PLAYWRIGHT_TOOL_TIERS[tool] != "safe")
                if policy.stopped:
                    return n
        return None
    policy = ProgressPolicy()
    assert stops(ProgressPolicy(), False) == before          # every call held to the read limit: what was measured
    assert stops(policy, True) == now and policy.stopped_by == why


async def test_the_class_is_the_effect_the_journal_records(turn_db):
    async with turn_db() as db:
        db.add(MCPServer(id=9, label="playwright", transport="stdio", command="npx", args=["@playwright/mcp@latest"]))
        db.add(Toolset(key="t", name="t", description="", tier="orchestrator"))
        await db.flush()
        db.add(Tool(key="mcp_9__list_it", external_name="send_it", description="", tier="orchestrator",
                    annotations={"readOnlyHint": True}, toolset_key="t"))
        await db.commit()
    for tool, args, acts in [(PRESS, {}, True), ("mcp_9__browser_snapshot", {}, False), ("mcp_9__list_it", {}, False),
                             ("read_file", {"path": "a"}, False), ("write_file", {"path": "a"}, True),
                             ("run_command", {"command": "ls"}, False), ("run_command", {"command": "make"}, True)]:
        assert await tool_loop._can_change(tool, args) is acts, tool
        assert (await task_service.effect_of(tool, args) != "read") is acts


async def test_an_effect_that_cannot_be_read_is_not_a_read_and_fails_nothing(monkeypatch):
    async def broken(*_args):
        raise RuntimeError("no database")
    monkeypatch.setattr(task_service, "effect_of", broken)
    assert await tool_loop._can_change("read_file", {}) is True


# ---- the note ----

def test_the_note_of_each_class():
    policy = ProgressPolicy()
    observe(policy, "aa")
    said = tool_loop._progress_note(policy)
    assert said == ("\n[Host note: this tool has returned the same text 3 times. Arslan compares only the text; it can't "
                    "see the page, app or files itself. If something did change, go on. To check, read it again or take "
                    "a screenshot.]")
    for steps, at in (("rr", "2 of 4"), ("ff", "2 of 3"), ("aaff", "2 of 3")):    # reads and failures: as before
        policy = ProgressPolicy()
        observe(policy, steps)
        assert tool_loop._progress_note(policy) == (
            f"\n[Host note: no new progress — {at} steps without progress before this turn stops. Change approach, or "
            "answer with what you have.]")


def test_the_note_counts_this_text_not_every_repeat():
    """Two tools that both repeat: each note says how often its own text came back."""
    policy = ProgressPolicy()
    for _ in range(3):
        policy.observe("press", {}, SAME, acts=True)
        policy.observe("click", {}, SAME, acts=True)
    assert policy.count == 4 and "the same text 3 times" in tool_loop._progress_note(policy)


async def _presses(monkeypatch, turn_db, count, **own):
    turn = Turn()
    replies = [call(PRESS, {"key": "ArrowRight"}, f"p{n}") for n in range(count)] + [Reply("The deck is at its end.")] * 3
    await run_turn(turn, monkeypatch, turn_db, replies, tools=table(PRESS), answers={PRESS: SAME}, **own)
    return turn


async def test_a_key_pressed_twelve_times_goes_on_and_each_result_has_one_note(monkeypatch, turn_db):
    turn = await _presses(monkeypatch, turn_db, 12)
    assert len(turn.ran) == 12 and turn.returned["stop_reason"] is None
    results = [str(m["content"]) for m in turn.requests[-1]["messages"] if m.get("role") == "tool"]
    assert [text.count("[Host note:") for text in results] == [0, 0] + [1] * 10
    assert "the same text 12 times" in results[-1] and "no new progress" not in "".join(results)


async def test_the_twelfth_repeat_ends_the_research(monkeypatch, turn_db):
    turn = await _presses(monkeypatch, turn_db, 20)
    assert len(turn.ran) == 13 and turn.returned["stop_reason"] == "task_no_progress"
    assert turn.requests[-1]["tool_choice"] == "none"
    last = turn.added(len(turn.requests) - 1)
    assert "The same actions kept returning the same text" in last and "made no progress" not in last


async def test_a_read_still_ends_at_its_fourth_repeat(monkeypatch, turn_db):
    turn = Turn()
    await run_turn(turn, monkeypatch, turn_db, [call("read_file", {"path": "a"}, f"r{n}") for n in range(9)]
                   + [Reply("That is all it says.")] * 3, tools=table("read_file"))
    assert len(turn.ran) == 5 and turn.returned["stop_reason"] == "task_no_progress"
    assert "Repeated actions made no progress" in turn.added(len(turn.requests) - 1)


# ---- the three endings, told apart ----

async def _events(database):
    async with database() as db:
        return (await db.scalars(select(TaskEvent.kind).where(TaskEvent.kind.like("no_progress%")))).all()


async def test_a_job_that_repeats_a_command_to_its_limit_records_which_ending(monkeypatch, turn_db):
    """Through the real task and its journal: a command may repeat within a run."""
    asked = Turn()
    turn, row = await _run_as_task(
        monkeypatch, turn_db, [call("run_command", {"command": "python3 next_slide.py"}, f"c{n}") for n in range(20)]
        + [Reply("The slides are at the end.")] * 3, tools=table("run_command"),
        confirm_command=card(asked, "command"))
    assert turn.tools_ran == ["run_command"] * 13
    assert turn.returned["stop_reason"] == row.pause_reason == "task_no_progress"       # what the window reads: as before
    assert await _events(turn_db) == ["no_progress_actions"]


@pytest.mark.parametrize("answer,runs,kind", [(PAGE, 5, "no_progress_reads"), (FAIL, 3, "no_progress_failures")])
async def test_a_job_that_repeats_a_read_or_a_failure_records_that(monkeypatch, turn_db, answer, runs, kind):
    """With a save tool the turn goes on for a few steps to wrap up; the ending is recorded once all the same."""
    turn, row = await _run_as_task(
        monkeypatch, turn_db, [call("web_search", {"query": "q"}, f"c{n}") for n in range(9)]
        + [Reply("That is all there is.")] * 3, answers={"web_search": answer})
    assert len(turn.ran) == runs and row.pause_reason == "task_no_progress" and await _events(turn_db) == [kind]


@pytest.mark.parametrize("tool,result,runs,kind", [
    ("fixture_write", SAME, 13, "no_progress_actions"), ("web_search", PAGE, 5, "no_progress_reads"),
    ("web_search", FAIL, 3, "no_progress_failures"), ("web_search", None, 2, None)])
def test_the_receipt_of_a_chat_turn_names_the_ending(make_client, world, monkeypatch, tool, result, runs, kind):
    """A whole turn through the websocket. Its receipt names the ending, and the app is never served it. The action's
    arguments differ, since the journal refuses an identical one; the text that came back is the same."""
    wire, *_ = world
    ran = []

    class Executor:
        async def execute(self, args):
            ran.append(args)
            return dict(result or {"ok": True, "summary": f"page {len(ran)}"})

    async def tools():
        return [{"key": tool, "description": "One tool."}]
    from server.orchestrator import arslan
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    monkeypatch.setattr(arslan, "_callable_tools", tools)
    monkeypatch.setitem(tool_loop.EXECUTORS, tool, Executor())
    args = (lambda n: {"tag": str(n)}) if tool == "fixture_write" else lambda _n: {"query": "q"}
    wire([tool_reply(tool, args(n), f"c{n}") for n in range(runs)] + [text_reply("That is where it stands.")] * 3, False)
    client = make_client()
    send(client, "stop-1", ASK)
    assert len(ran) == runs

    async def stored():
        async with client.db_maker() as db:
            return (await db.scalars(select(ContextReceiptRecord.receipt).where(
                ContextReceiptRecord.conversation_id == "stop-1"))).all()
    [receipt] = client.portal.call(stored)
    assert receipt["stopped"] == kind and receipt["requests"]
    served = client.get("/api/v1/conversations/stop-1/context/receipts").json()
    assert served and all("stopped" not in item["receipt"] for item in served)
