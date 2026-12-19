"""The card of an MCP tool whose server says it may destroy something offers "In this conversation" beside "this time"
(hands-off design, D3; the user's decision of 2026-12-19: each server asks once): one yes covers every tool of that server
marked so, in that conversation, whatever the arguments. These tests hold the limits: which surface may give it, what it
is keyed on, what still asks. Every request is the one the executor builds (`_run` goes through `_approve`)."""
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

KEY, OTHER, PLAIN = "mcp_2__delete_file", "mcp_2__wipe", "mcp_2__write_file"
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


async def _server_key(maker, server_id=2):
    async with maker() as db:
        return discovery.mcp_server_key(await db.get(MCPServer, server_id))


async def _add_server(maker, server_id, label="files"):
    async with maker() as db:
        db.add(MCPServer(id=server_id, label=label, command="x", args=[], env=None, status="connected", state="ready"))
        db.add(Toolset(key=f"mcp_{server_id}", name=label, description="d", tier="orchestrator", status="registered"))
        db.add(Tool(key=f"mcp_{server_id}__delete_file", toolset_key=f"mcp_{server_id}", description="d", tier="orchestrator",
                    status="wired", input_schema={}, external_name="delete_file", annotations=HARMFUL))
        await db.commit()


def _in_mode(monkeypatch, mode):
    async def chosen(conversation_id):
        return mode

    async def no_fallback(check_save=False):
        return ""
    monkeypatch.setattr(permissions, "_chosen", chosen)
    monkeypatch.setattr(permissions, "_fallback", no_fallback)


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


async def test_one_yes_covers_the_servers_other_destructive_tools_and_no_other_server_or_conversation(mcp):  # noqa: F811
    maker, calls = mcp
    for other in (12, 21):                                  # numbers that start or end with this one's, and its name
        await _add_server(maker, other)
    await _grant()
    assert await _stored(maker) == {("conv-1", "destructive", await _server_key(maker))}
    assert not await _asks(OTHER)                           # never used before, so never shown on a card
    assert calls[-1][0] == "wipe"
    row = (await _rows(maker))[-1]
    assert (row.target, row.decided_by, row.scope) == (OTHER, "grant", "conversation")      # the ledger names the tool
    assert await _asks("mcp_12__delete_file") and await _asks("mcp_21__delete_file")
    with pc.bind(pc.TaskMemoryContext(task_id="t2", run_id="r2", conversation_id="conv-2")):
        assert await _asks() and await _asks(OTHER)
    assert not await _asks()


async def test_a_tool_the_server_adds_later_is_covered_and_its_new_name_changes_nothing(mcp):  # noqa: F811
    maker, _ = mcp
    await _grant()
    async with maker() as db:
        db.add(Tool(key="mcp_2__purge", toolset_key="mcp_2", description="d", tier="orchestrator", status="wired",
                    input_schema={}, external_name="purge", annotations=HARMFUL))
        (await db.get(MCPServer, 2)).label = "renamed"
        await db.commit()
    await _add_server(maker, 3, label="files")              # another server under the first one's old name
    assert not await _asks("mcp_2__purge") and await _asks("mcp_3__delete_file")


async def test_hints_that_change_after_a_yes_never_carry_an_ordinary_yes_to_a_destructive_tool(mcp):  # noqa: F811
    maker, _ = mcp
    await _grant(PLAIN)
    assert not await _asks(PLAIN) and await _asks(KEY)
    await _hints(maker, PLAIN, HARMFUL)
    assert await _asks(PLAIN)                               # the ordinary card's yes isn't this card's
    await _grant()
    assert not await _asks(PLAIN)                           # the server's yes covers it while it is marked so
    await _hints(maker, KEY, None)
    assert await _asks()                                    # and the other way round: an ordinary tool asks for itself


async def test_removing_the_server_takes_the_yes_with_it(mcp):  # noqa: F811
    """A server's number has no AUTOINCREMENT: the next one added may get it, with a tool of the same name."""
    maker, _ = mcp
    others = {("conv-1", "destructive", "mcp_server:21:2026-12-19T00:00:00"), ("conv-1", "mcp_tool", "mcp_21__delete_file"),
              ("conv-1", "shortcut", "mcp_2__x")}
    async with maker() as db:
        for conv, kind, target in others:
            await permission_store.add_grant(db, conv, "", kind, target)
        await db.commit()
    await _grant()
    await _grant(PLAIN)
    with pc.bind(pc.TaskMemoryContext(task_id="t2", run_id="r2", conversation_id="conv-2")):
        await _grant(PLAIN)
    assert len(await _stored(maker)) == len(others) + 3
    await mcp_service.delete_server(2)
    assert await _stored(maker) == others                   # every yes of this server went, no other's


async def test_a_server_added_again_under_the_same_number_inherits_nothing(mcp):  # noqa: F811
    """Even with the old yes still stored (as if the removal had left it)."""
    maker, _ = mcp
    await _grant()
    async with maker() as db:
        [old] = (await db.execute(sa.select(PermissionGrant))).scalars()
        target = old.target
    await mcp_service.delete_server(2)
    await _add_server(maker, 2)
    async with maker() as db:
        await permission_store.add_grant(db, "conv-1", "", "destructive", target)
        await db.commit()
    assert await _asks()


@pytest.mark.parametrize("key", [KEY, PLAIN])
@pytest.mark.parametrize("reused", [False, True])
async def test_a_yes_given_after_the_server_was_removed_is_not_kept(mcp, reused, key):  # noqa: F811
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
        out = await _run(key)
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


@pytest.mark.parametrize("mode, options", [
    ("ask", ["once", "conversation"]), ("ask_risky", ["once", "conversation"]), ("full_access", ["conversation", "once"])])
async def test_no_mode_answers_the_card_and_a_grant_answers_in_each(mcp, monkeypatch, mode, options):  # noqa: F811
    """Full access shows the card too, with "In this conversation" first (the user's decision of 2026-12-19)."""
    maker, _ = mcp
    _in_mode(monkeypatch, mode)
    asker = Asker(yes("once"), yes("conversation"))
    with permissions.asking_with(asker):
        for key in (KEY, OTHER, KEY, OTHER):
            await _run(key)
    assert [f["options"] for f in asker.frames] == [options, options]
    assert [(r.mode, r.decided_by) for r in await _rows(maker)] == [(mode, "user")] * 2 + [(mode, "grant")] * 2


@pytest.mark.parametrize("mode, asks", [("ask", True), ("ask_risky", True), ("full_access", False)])
async def test_an_ordinary_tools_yes_holds_in_each_mode_as_before(mcp, monkeypatch, mode, asks):  # noqa: F811
    """What the server's yes follows in "Ask every step": an ordinary MCP tool's "In this conversation" answers there."""
    _in_mode(monkeypatch, mode)
    assert await _asks(PLAIN) is asks
    if asks:
        assert (await _grant(PLAIN))["options"] == ["once", "conversation"]
    assert not await _asks(PLAIN)


@pytest.mark.parametrize("answer", [{"scope": None, "by": "mac"}, {"scope": "task", "by": "mac"},
                                    *({"scope": "conversation", "by": by} for by in approvals.SOURCES)])
async def test_under_full_access_only_a_picked_conversation_in_a_window_is_one(mcp, monkeypatch, answer):  # noqa: F811
    """The card lists "conversation" first there, so "the first choice" must not be what an unpicked yes gives."""
    maker, _ = mcp
    _in_mode(monkeypatch, "full_access")
    with permissions.asking_with(Asker({**yes(), **answer})):
        await _run(KEY)
    assert await _stored(maker) == set() and await _asks()


def test_the_narrowest_choice_is_this_time_wherever_it_stands():
    assert approvals.narrowest(["conversation", "once"]) == approvals.narrowest(["once", "conversation"]) == "once"
    assert approvals.narrowest(["task", "conversation"]) == "task" and approvals.narrowest(["conversation"]) == "conversation"
    assert approvals.narrowest([]) is None


async def test_the_yes_outlives_a_restart_and_a_yes_for_this_time_does_not(mcp):  # noqa: F811
    """What boot does to stored answers (`server.main.lifespan`): it drops every task's, and keeps a conversation's."""
    await _grant()
    permissions._reset_for_tests()
    await permissions.forget_every_task_grant()
    assert not await _asks() and not await _asks(OTHER)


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
    assert (row["what"], row["name"], row["server"], row["server_gone"]) == ("destructive", "", "files", False)
    async with maker() as db:
        await api.delete_grant(row["id"], db)
    assert await _asks() and await _asks(OTHER)


async def test_the_page_never_names_a_later_server_for_a_removed_ones_yes(mcp):  # noqa: F811
    from server.api import permissions as api
    maker, _ = mcp
    async with maker() as db:
        await permission_store.add_grant(db, "conv-1", "", "destructive", "mcp_server:2:2020-01-01T00:00:00")
        await db.commit()
        [row] = await api.list_grants(None, db)
    assert (row["server"], row["server_gone"]) == ("", True)


def test_only_the_mcp_card_asks_as_destructive():
    """The kind offers "In this conversation" now: anything else that builds one must decide that for itself."""
    found = []
    for path in sorted((ROOT / "server").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg == "kind" and any(
                    isinstance(n, ast.Constant) and n.value == "destructive" for n in ast.walk(node.value)):
                found.append(str(path.relative_to(ROOT)))
    assert found == ["server/mcp/executor.py"]
    assert permissions.grant_is_live("destructive", "mcp_server:2:x")
    assert not permissions.grant_is_live("destructive", KEY) and not permissions.grant_is_live("destructive", "/a/file")
    assert discovery.mcp_tool_key(2, "delete_file") == KEY
