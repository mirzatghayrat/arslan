"""The card of an MCP tool whose server says it may destroy something offers "In this conversation" beside "this time"
(hands-off design, D3): one yes covers later calls of that tool of that server in that conversation, whatever their
arguments. These tests hold the limits: which surface may give it, what it is keyed on, what still asks."""
import ast
import json
from pathlib import Path

import pytest
import sqlalchemy as sa

from server.db.models import MCPServer, PermissionGrant, Tool, Toolset
from server.mcp import discovery
from server.orchestrator import untrusted
from server.services import approvals, hard_rules, mcp_service, permission_store, permissions
from server.services import personal_context as pc
from server.ws import protocol
from tests.server.test_s1_mcp_approval import Asker, _rows, _run, mcp, no, yes  # noqa: F401 — the fixture

KEY, OTHER = "mcp_2__delete_file", "mcp_2__wipe"
HARMFUL = {"destructiveHint": True}
ROOT = Path(__file__).resolve().parents[2]


async def _grant(key=KEY, **kw):
    """One call whose card is answered "In this conversation"."""
    asker = Asker(yes("conversation"))
    with permissions.asking_with(asker):
        out = await _run(key, **kw)
    assert out["ok"] is True and len(asker.frames) == 1
    return asker.frames[0]


async def _asks(key=KEY, args=None) -> bool:
    """Whether a call shows a card (answered no, so nothing more is stored)."""
    asker = Asker(no())
    with permissions.asking_with(asker):
        out = await _run(key, args)
    assert out["ok"] is not bool(asker.frames)
    return bool(asker.frames)


async def _hints(maker, key, hints):
    async with maker() as db:
        (await db.get(Tool, key)).annotations = hints
        await db.commit()


async def _stored(maker):
    async with maker() as db:
        return {(g.conversation_id, g.kind, g.target) for g in (await db.execute(sa.select(PermissionGrant))).scalars()}


async def test_one_yes_for_the_conversation_covers_later_calls_whatever_their_arguments(mcp):  # noqa: F811
    maker, calls = mcp
    frame = await _grant()
    assert frame["options"] == ["once", "conversation"] and frame["perm_kind"] == "destructive"
    assert frame["always_label"] == "" and "delete or overwrite" in frame["title"]
    asker = Asker()
    with permissions.asking_with(asker):
        out = await _run(KEY, {"path": "/something/else"})
    assert out["ok"] is True and asker.frames == [] and calls[-1] == ("delete_file", {"path": "/something/else"})
    rows = await _rows(maker)
    assert [(r.kind, r.target, r.decided_by, r.decision, r.scope) for r in rows] == [
        ("destructive", KEY, "user", "allow", "conversation"), ("destructive", KEY, "grant", "allow", "conversation")]
    assert rows[1].grant_id == rows[0].grant_id is not None
    assert json.loads(rows[1].detail) == {"path": "/something/else"}          # the ledger keeps what ran unshown


async def test_a_yes_for_this_time_stores_nothing(mcp):  # noqa: F811
    maker, _ = mcp
    with permissions.asking_with(Asker(yes("once"))):
        await _run(KEY)
    assert await _stored(maker) == set() and await _asks()


async def test_always_is_never_offered_and_an_answer_naming_it_is_this_time(mcp):  # noqa: F811
    maker, _ = mcp
    with permissions.asking_with(Asker(yes("always"))):
        await _run(KEY)
    async with maker() as db:
        assert await permission_store.list_rules(db) == []
        await permission_store.add_rule(db, "destructive", KEY, label="x")     # a stray rule answers nothing either
        await db.commit()
    assert await _stored(maker) == set() and await _asks()


@pytest.mark.parametrize("by", approvals.SOURCES)
async def test_only_a_mac_window_gives_more_than_this_time(mcp, by):  # noqa: F811
    maker, _ = mcp
    asker = Asker({**yes("conversation"), "by": by})
    with permissions.asking_with(asker):
        await _run(KEY)
    assert await _stored(maker) == set() and await _asks()
    assert approvals.island_may_answer(asker.frames[0]) is False and approvals.phone_can_approve(asker.frames[0]) is False


async def test_the_grant_is_that_tools_of_that_server_in_that_conversation(mcp):  # noqa: F811
    maker, _ = mcp
    async with maker() as db:
        db.add(MCPServer(id=12, label="other", command="x", args=[], env=None, status="connected", state="ready"))
        db.add(Toolset(key="mcp_12", name="other", description="d", tier="orchestrator", status="registered"))
        db.add(Tool(key="mcp_12__delete_file", toolset_key="mcp_12", description="d", tier="orchestrator", status="wired",
                    input_schema={}, external_name="delete_file", annotations=HARMFUL))
        await db.commit()
    await _grant()
    assert await _stored(maker) == {("conv-1", "destructive", KEY)}
    assert await _asks(OTHER) and await _asks("mcp_12__delete_file")
    with pc.bind(pc.TaskMemoryContext(task_id="t2", run_id="r2", conversation_id="conv-2")):
        assert await _asks()
    assert not await _asks()


async def test_hints_that_change_after_a_yes_never_carry_an_ordinary_yes_to_a_destructive_tool(mcp):  # noqa: F811
    maker, _ = mcp
    await _grant("mcp_2__write_file")
    assert not await _asks("mcp_2__write_file")
    await _hints(maker, "mcp_2__write_file", HARMFUL)
    assert await _asks("mcp_2__write_file")                 # the ordinary card's yes isn't this card's
    await _grant()
    await _hints(maker, KEY, None)
    assert await _asks()                                    # and the other way round: its own card, once
    await _hints(maker, KEY, HARMFUL)
    assert not await _asks()                                # destructive again: the yes given for that stands


async def test_removing_the_server_takes_the_yes_with_it(mcp):  # noqa: F811
    """A server's number has no AUTOINCREMENT: the next one added may get it, with a tool of the same name."""
    maker, _ = mcp
    async with maker() as db:
        await permission_store.add_grant(db, "conv-1", "", "destructive", "mcp_21__delete_file")
        await permission_store.add_grant(db, "conv-1", "", "mcp_tool", "mcp_2__write_file")
        await db.commit()
    await _grant()
    await mcp_service.delete_server(2)
    # another server's yes (its number starts with this one's) and the ordinary kind's stay as they were
    assert await _stored(maker) == {("conv-1", "destructive", "mcp_21__delete_file"),
                                    ("conv-1", "mcp_tool", "mcp_2__write_file")}


@pytest.mark.parametrize("reused", [False, True])
async def test_a_yes_given_after_the_server_was_removed_is_not_kept(mcp, reused):  # noqa: F811
    maker, calls = mcp

    class Removed(Asker):
        async def __call__(self, frame):
            await mcp_service.delete_server(2)
            if reused:
                async with maker() as db:
                    db.add(MCPServer(id=2, label="new", command="y", args=[], env=None, state="ready"))
                    await db.commit()
            return await super().__call__(frame)
    with permissions.asking_with(Removed(yes("conversation"))):
        out = await _run(KEY)
    assert out["ok"] is False and calls == [] and await _stored(maker) == set()


async def test_arguments_too_long_to_show_are_refused_under_the_grant_too(mcp):  # noqa: F811
    _, calls = mcp
    await _grant()
    asker = Asker()
    with permissions.asking_with(asker):
        out = await _run(KEY, {"padding": "x" * protocol.DETAIL_MAX, "path": "/important"})
    assert out["code"] == "too_long_to_show" and out["executed"] is False and asker.frames == [] and len(calls) == 1


async def test_with_nobody_to_ask_the_grant_answers_nothing(mcp):  # noqa: F811
    maker, calls = mcp
    await _grant()
    out = await _run(KEY)                                   # no card surface: a scheduled run
    assert out["code"] == "no_one_to_ask" and len(calls) == 1
    assert [(r.decided_by, r.decision) for r in await _rows(maker)][-1] == ("policy", "deny")


async def test_a_job_shares_its_conversations_yes_and_a_sub_session_has_its_own(mcp):  # noqa: F811
    """As an ordinary MCP tool's grant: both cases are run for both kinds."""
    from server.services import background_jobs
    maker, _ = mcp
    for key in (KEY, "mcp_2__write_file"):
        await _grant(key)
        token = background_jobs._inside_job.set("job-1")
        try:
            assert not await _asks(key)
        finally:
            background_jobs._inside_job.reset(token)
        assert (await _rows(maker))[-1].job_id == "job-1"
        with pc.bind(pc.TaskMemoryContext(task_id="t3", run_id="r3", conversation_id="sub-1")):
            assert await _asks(key)


async def test_after_outside_content_the_grant_still_answers_as_an_ordinary_tools_does(mcp):  # noqa: F811
    """The accepted exposure, pinned so that a change to it is noticed: a page read this turn can steer a later call."""
    for key in (KEY, "mcp_2__write_file"):
        await _grant(key)
        untrusted.mark_external("read from a page")
        assert untrusted.external_seen() and not await _asks(key)


@pytest.mark.parametrize("mode, cards", [("ask", 1), ("ask_risky", 1), ("full_access", 1)])
async def test_no_mode_answers_the_card_and_a_grant_answers_in_each(mcp, monkeypatch, mode, cards):  # noqa: F811
    """Full access asked for such a call before this change (its request was once only); it still does."""
    async def mode_for(conversation_id, *, check_save=False):
        return permissions.Mode(mode, mode)
    monkeypatch.setattr(permissions, "mode_for", mode_for)
    asker = Asker(yes("once"), yes("conversation"))
    with permissions.asking_with(asker):
        await _run(KEY)
        assert len(asker.frames) == cards
        await _run(KEY)
        await _run(KEY)
    assert len(asker.frames) == cards + 1


async def test_plan_mode_still_refuses_it_under_a_grant(mcp, monkeypatch):  # noqa: F811
    await _grant()

    async def plan(conversation_id):
        return "plan"
    monkeypatch.setattr(permissions, "_chosen", plan)
    assert (await permissions.plan_refusal(KEY, {}, "conv-1"))["code"] == "plan_mode"


def test_a_request_marked_user_only_is_never_automatic():
    def req(**kw):
        return permissions.Request(kind="destructive", target=KEY, title="t", **kw)
    assert hard_rules.never_auto(req(user_only=True)) is True
    assert hard_rules.never_auto(req(user_only="no")) is True                       # malformed fails closed
    assert permissions.options_for(req(user_only=True, always_label="x")) == ["once", "conversation"]


async def test_taking_it_back_on_the_remembered_answers_page_asks_again(mcp):  # noqa: F811
    from server.api import permissions as api
    maker, _ = mcp
    await _grant()
    async with maker() as db:
        [row] = await api.list_grants(None, db)
    assert (row["what"], row["name"], row["server"], row["server_gone"]) == ("destructive", "delete_file", "files", False)
    async with maker() as db:
        await api.delete_grant(row["id"], db)
    assert await _asks()


def test_only_the_mcp_card_asks_as_destructive():
    """The kind offers "In this conversation" now: anything else that builds one must decide that for itself."""
    found = []
    for path in sorted((ROOT / "server").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg == "kind" and any(
                    isinstance(n, ast.Constant) and n.value == "destructive" for n in ast.walk(node.value)):
                found.append(str(path.relative_to(ROOT)))
    assert found == ["server/mcp/executor.py"]
    assert not permissions.grant_is_live("destructive", "/a/file") and permissions.grant_is_live("destructive", KEY)
    assert discovery.mcp_tool_key(2, "delete_file") == KEY
