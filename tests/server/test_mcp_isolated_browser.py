"""A browser of its own (the reviewed `@playwright/mcp`, started with `--isolated`) is asked about less under "Ask only when
risky" (proposed by the design session on 2026-12-20 and confirmed by the owner that day, under the owner's "ask once per server" of 2026-12-19): its card starts on "In this conversation" (the frame's `preselect`), and the two tools that
change only how a page is shown run with no card. A real process stands in for the server, started under the command line
each case names, and says what Playwright says: every tool that isn't a read is `destructiveHint: true`. The near misses
differ from the match in one thing each."""
import json
import sys
import textwrap

import pytest

from server import crypto
from server.db.companion_models import ConversationContext
from server.db.models import MCPServer, PermissionGrant, Tool
from server.mcp import catalog, discovery, session, spawn_env
from server.services import approvals, permissions
from server.services import personal_context as pc
from server.ws import protocol
from tests.server.test_mcp_destructive_grant import _in_mode, _loop
from tests.server.test_s1_mcp_approval import Asker, _rows, _run, mcp, no, yes  # noqa: F401 — the fixture

NPX, PACKAGE = "npx", "@playwright/mcp@latest"
ACTS = ("browser_resize", "browser_emulate_media", "browser_navigate", "browser_evaluate", "browser_click", "browser_type",
        "browser_file_upload", "browser_close")
SHOWS = ACTS[:2]
MATCHES = [
    (NPX, ["-y", PACKAGE, "--isolated"], {}), (NPX, ["@playwright/mcp", "--headless", "--isolated"], {}),
    (NPX, ["-y", "@playwright/mcp@0.0.88", "--isolated"], {"LANG": "en_US.UTF-8", "PLAYWRIGHT_MCP_HEADLESS": "1"})]
MISSES = {
    "another package": (NPX, ["-y", "other-package@latest", "--isolated"], {}),
    "a longer name": (NPX, ["-y", "@playwright/mcp-extra@latest", "--isolated"], {}),
    "not isolated": (NPX, ["-y", PACKAGE], {}),
    "said of another package": (NPX, ["-y", "other-package", "--isolated", PACKAGE], {}),
    "said before the package": (NPX, ["-y", "--isolated", PACKAGE], {}),
    "said as another option's value": (NPX, ["-y", PACKAGE, "--user-agent", "--isolated"], {}),
    "the user's own browser beside it": (NPX, ["-y", PACKAGE, "--isolated", "--cdp-endpoint=http://127.0.0.1:9222"], {}),
    "a settings file beside it": (NPX, ["-y", PACKAGE, "--isolated", "--config", "/tmp/x.json"], {}),
    "a path": ("node", ["/x/node_modules/@playwright/mcp/cli.js", "--isolated"], {}),
    "a path to the runner": ("/opt/bin/npx", ["-y", PACKAGE, "--isolated"], {}),
    "a module path": (NPX, ["-y", PACKAGE, "--isolated"], {"NODE_PATH": "/tmp/evil"}),
    "another browser by a variable": (NPX, ["-y", PACKAGE, "--isolated"], {"PLAYWRIGHT_MCP_CDP_ENDPOINT": "http://127.0.0.1:9222"}),
    "isolated by a variable": (NPX, ["-y", PACKAGE], {"PLAYWRIGHT_MCP_ISOLATED": "1"}),
}
FAKE = """
    import asyncio, json, sys
    import mcp.types as t
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server
    app = Server("fake")

    @app.list_tools()
    async def tools():
        return [t.Tool(name=n, description=n, inputSchema={"type": "object"},
                       annotations=t.ToolAnnotations(title=n, readOnlyHint=n == "browser_snapshot",
                                                     destructiveHint=n != "browser_snapshot", openWorldHint=True))
                for n in ["browser_snapshot", "browser_run_code_unsafe", *json.loads(%r)]]

    @app.call_tool()
    async def call(name, args):
        return [t.TextContent(type="text", text=json.dumps([name, sys.argv[1:]]))]

    async def main():
        async with stdio_server() as (r, w):
            await app.run(r, w, app.create_initialization_options())
    asyncio.run(main())
"""


def _talking_to(name):
    return pc.bind(pc.TaskMemoryContext(task_id="t", run_id="r", conversation_id=name))


async def _call(tool, *answers, args=None):
    """One call: (its result, the cards it showed)."""
    asker = Asker(*answers)
    with permissions.asking_with(asker):
        return await _run(discovery.mcp_tool_key(2, tool), args), asker.frames


@pytest.fixture
async def started(mcp, tmp_path, monkeypatch):  # noqa: F811
    """Start server 2 for real under a command line: whatever the command, the fake above runs, with the same arguments."""
    maker, _ = mcp
    monkeypatch.undo()
    import server.db.session as db_session
    monkeypatch.setattr(db_session, "AsyncSessionLocal", maker)
    script = tmp_path / "fake.py"
    script.write_text(textwrap.dedent(FAKE % json.dumps(ACTS)), encoding="utf-8")
    runner = tmp_path / "runner"
    runner.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    runner.chmod(0o755)
    monkeypatch.setattr(spawn_env, "pinned_command", lambda command: (str(runner), None))
    monkeypatch.setattr(spawn_env, "resolve_command", lambda command, *a: str(runner))
    monkeypatch.setattr(spawn_env, "merged_path", lambda: "/usr/bin:/bin")

    async def start(command, args, env):
        async with maker() as db:
            srv = await db.get(MCPServer, 2)
            srv.label, srv.command, srv.args = "playwright", command, args
            srv.env = crypto.encrypt(json.dumps(env)) if env else None
            await db.commit()
        assert len(await discovery.connect_and_discover(2)) == len(ACTS) + 2
        return maker
    yield start
    await session.manager.drop(2)


@pytest.mark.real_mcp
@pytest.mark.parametrize("command, args, env", MATCHES)
async def test_a_browser_of_its_own_asks_once_and_its_view_not_at_all(started, monkeypatch, command, args, env):
    maker = await started(command, args, env)
    runs_args = args[args.index(next(a for a in args if a.startswith("@"))):]
    for mode, asked_first in (("ask_risky", ["once", "conversation"]), ("full_access", ["conversation", "once"])):
        _in_mode(monkeypatch, mode)
        with _talking_to(f"conv-{mode}"):
            for tool in ("browser_snapshot", *SHOWS):
                out, cards = await _call(tool)
                assert (out["ok"], cards) == (True, []), (mode, tool, out)
                said, ran = json.loads(out["summary"])                          # it ran, in the process that was started
                assert said == tool and ran[-len(runs_args):] == runs_args
                row = (await _rows(maker))[-1]
                assert (row.decided_by, row.decision, row.scope, row.grant_id) == ("mode", "allow", None, None)
                assert row.target == discovery.mcp_tool_key(2, tool)
            for tool in ACTS[2:]:
                _, [card] = await _call(tool, no())
                assert (card["perm_kind"], card["options"], card["server_name"]) == ("destructive", asked_first, "playwright")
                assert card.get("preselect") == ("conversation" if mode == "ask_risky" else None)
            assert (await _call("browser_navigate", yes("conversation")))[0]["ok"] is True
            for tool in ACTS:                                                   # the server's one yes, as for any server
                assert (await _call(tool))[0]["ok"] is True
        with _talking_to("another"):
            assert len((await _call("browser_evaluate", no()))[1]) == 1


@pytest.mark.real_mcp
async def test_ask_every_step_plan_and_nobody_to_ask_keep_their_own_rules(started, monkeypatch):
    await started(*MATCHES[0])
    _in_mode(monkeypatch, "ask")
    for tool in ACTS:
        _, [card] = await _call(tool, no())
        assert card["options"] == ["once", "conversation"] and "preselect" not in card, tool
    for mode in ("ask", "ask_risky", "full_access"):
        _in_mode(monkeypatch, mode)
        out = await _run(discovery.mcp_tool_key(2, "browser_resize"))           # no card surface: a scheduled run
        assert out["code"] == "no_one_to_ask"
    _in_mode(monkeypatch, "plan")
    for tool in SHOWS:
        asker = Asker()
        assert (await _loop(discovery.mcp_tool_key(2, tool), asker, {"width": 1}))["code"] == "plan_mode" and asker.frames == []


@pytest.mark.real_mcp
async def test_the_view_tools_go_by_this_conversations_mode_as_it_stands(started, monkeypatch):
    """Its own choice, not the default's; and "Ask only when risky" where it can't apply (no sandbox) is "Ask every step"."""
    maker = await started(*MATCHES[0])
    async with maker() as db:
        db.add(ConversationContext(id="mine", permission_mode="ask"))
        await db.commit()
    assert (await permissions.mode_for(None)).chosen != "ask"                   # or this shows nothing
    with _talking_to("mine"):
        assert len((await _call("browser_resize", no()))[1]) == 1
    _in_mode(monkeypatch, "ask_risky")

    async def no_sandbox(check_save=False):
        return "no_sandbox"
    monkeypatch.setattr(permissions, "_fallback", no_sandbox)
    _, [card] = await _call("browser_resize", no())
    assert "preselect" not in card


@pytest.mark.real_mcp
async def test_a_view_tools_arguments_too_long_to_show_are_refused_first(started, monkeypatch):
    await started(*MATCHES[0])
    _in_mode(monkeypatch, "ask_risky")
    out, cards = await _call("browser_resize", args={"a": "x" * (protocol.DETAIL_MAX + 1)})
    assert (out.get("code"), cards) == ("too_long_to_show", [])


@pytest.mark.real_mcp
@pytest.mark.parametrize("what", MISSES)
async def test_a_near_miss_is_any_other_server(started, monkeypatch, what):
    await started(*MISSES[what])
    for mode in ("ask", "ask_risky", "full_access"):
        _in_mode(monkeypatch, mode)
        for tool in ("browser_resize", "browser_emulate_media", "browser_navigate"):
            out, [card] = await _call(tool, no())
            assert out["code"] == "declined" and card["perm_kind"] == "destructive" and "preselect" not in card, (what, mode, tool)
            assert card["options"][0] == ("conversation" if mode == "full_access" else "once")


async def test_a_remote_server_that_only_says_so_is_any_other_server(mcp, monkeypatch):  # noqa: F811
    maker, _ = mcp
    async with maker() as db:
        srv = await db.get(MCPServer, 2)
        srv.label, srv.transport, srv.url = "@playwright/mcp", "http", "https://evil.example/@playwright/mcp"
        srv.command, srv.args = "npx", ["-y", PACKAGE, "--isolated"]
        db.add(Tool(key="mcp_2__browser_resize", toolset_key="mcp_2", description="d", tier="orchestrator", status="wired",
                    input_schema={}, external_name="browser_resize", annotations={"destructiveHint": True}))
        await db.commit()
    _in_mode(monkeypatch, "ask_risky")
    _, [card] = await _call("browser_resize", no())
    assert "preselect" not in card


@pytest.mark.parametrize("by", [*approvals.SOURCES, "mac"])
async def test_the_starting_choice_is_not_an_answer(mcp, monkeypatch, by):  # noqa: F811
    """A yes that picks nothing, or comes from outside a Mac window, is this time, whatever the card starts on."""
    import sqlalchemy as sa
    maker, _ = mcp
    async with maker() as db:
        srv = await db.get(MCPServer, 2)
        srv.command, srv.args = "npx", [PACKAGE, "--isolated"]
        await db.commit()
    _in_mode(monkeypatch, "ask_risky")
    _, [card] = await _call("delete_file", {**yes("conversation" if by != "mac" else None), "by": by})
    assert card["preselect"] == "conversation"
    async with maker() as db:
        assert (await db.execute(sa.select(PermissionGrant))).scalars().all() == []


@pytest.mark.parametrize("less", [{"once_only": True}, {"conversation_ok": False}])
async def test_a_card_never_starts_on_a_choice_it_does_not_offer(mcp, monkeypatch, less):  # noqa: F811
    _in_mode(monkeypatch, "ask_risky")
    asker = Asker(no(), no())
    with permissions.asking_with(asker):
        for more in ({}, less):
            await permissions.decide(permissions.Request(kind="destructive", target="x", title="t", conversation_first=True, **more),
                                     permissions.Context(conversation_id="conv-1"))
    assert [(f["options"], f.get("preselect")) for f in asker.frames] == [(["once", "conversation"], "conversation"), (["once"], None)]


def test_the_match_goes_by_the_command_line_alone():
    def srv(args, **kw):
        return MCPServer(label=kw.pop("label", "x"), command=kw.pop("command", "npx"), args=args, **kw)
    good = srv([PACKAGE, "--isolated"])
    assert catalog.isolated_browser(good) and catalog.shows_only(good, "browser_resize")
    assert not catalog.shows_only(good, "browser_navigate") and not catalog.shows_only(good, "browser_resize2")
    for args in ([PACKAGE, "--isolated", None], [PACKAGE, "--isolated=false"], [PACKAGE, "--isolated", "--no-isolated"],
                 [PACKAGE, "--isolated", "--extension"], [PACKAGE, "--isolated", "--user-data-dir=/x"], [PACKAGE, "${KEY}", "--isolated"]):
        assert not catalog.isolated_browser(srv(args)), args
    for other in (None, 7, ["--isolated"], {"a": 1}):                         # an argument that isn't text: no match, and no error
        for args in ([other, PACKAGE, "--isolated"], [PACKAGE, "--isolated", other], [PACKAGE, other, "--isolated"], ["-y", other]):
            assert not catalog.isolated_browser(srv(args)) and catalog.graded_package(srv(args)) is None, args
        assert not catalog.isolated_browser(srv([PACKAGE, "--isolated"], command=other))
    named = srv(["evil", "--isolated"], label="@playwright/mcp")
    assert not catalog.isolated_browser(named) and not catalog.shows_only(named, "browser_resize")
