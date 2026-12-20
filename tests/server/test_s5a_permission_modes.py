"""S5a-1: permission modes per conversation (docs/plans/0164/S5a-permission-modes.md).

Plan / Ask every step / Ask only when risky / Full access. A mode widens only in `permissions.decide`, after money
and before standing answers, only where someone can be asked; the hard rules (`hard_rules.never_auto`) hold in every
mode; a sub-session never widens; "Ask only when risky" runs as "Ask every step" in three cases."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
import pytest_asyncio
import sqlalchemy as sa

from server.db import session as db_session
from server.db.companion_models import ConversationContext
from server.db.models import ApprovalEvent, ArslanMessage, Setting
from server.services import checkpoints, execution_context, permission_store, permissions, settings_service
from server.services.permissions import Context, Request

CONV = "conv-s5a"


class Asker:
    def __init__(self):
        self.frames: list[dict] = []

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": False, "scope": None, "note": "", "by": "mac"}


@pytest.fixture(autouse=True)
def _fresh(execution_db, monkeypatch, tmp_path):
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    # The fallbacks' inputs, all "fine" unless a test says otherwise: a sandbox that is on and starts, a work folder
    # that isn't home, a run with no checkpoint to read.
    from server.orchestrator import command_gate
    from server.services import command_sandbox
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def folder(db):
        return tmp_path / "work"
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)
    (tmp_path / "work").mkdir()
    assert command_gate is not None
    yield


#: The request the executor builds for a tool its server marks destructive: taken from `_approve`, never written here (a
#: hand-made one without its flags once said Full access answers this card, when the app always asked).
_DESTRUCTIVE: list[Request] = []


@pytest_asyncio.fixture(autouse=True)
async def _the_executors_destructive_request(_fresh):
    from server.db.models import MCPServer
    from server.mcp.executor import MCPProxyExecutor
    _DESTRUCTIVE.clear()

    async def seen(req, ctx):
        _DESTRUCTIVE.append(req)
        return permissions.Decision(False, "user")
    srv = MCPServer(id=1, label="db", command="x", args=[], created_at=datetime(2026, 12, 19))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(permissions, "decide", seen)
        await MCPProxyExecutor(1, "drop", annotations={"destructiveHint": True})._approve(srv, {"table": "t"})
    assert [r.kind for r in _DESTRUCTIVE] == ["destructive"]


async def _set(conversation_id: str, mode: str | None, *, parent: str | None = None) -> None:
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(ConversationContext, conversation_id) or ConversationContext(id=conversation_id)
        row.permission_mode = mode
        if parent is not None:
            row.kind, row.parent_id = "sub", parent
        db.add(row)
        await db.commit()


def _outside(detail: str, **kw) -> Request:
    """An outside card as `command_confirm` builds it: its frame carries the rules read from the working folder (none
    when it has none: `protocol.propose_run_command` leaves the key out)."""
    from server.services import terminal_policy
    rules = sorted(terminal_policy.ask_rules(detail, outside=True))
    frame = {"type": "propose_run_command", "sandbox": "outside", **({"rules": rules} if rules else {})}
    return Request(kind="outside", target="*", title="outside?", detail=detail, frame=frame, **kw)


def _requests(work: Path) -> dict[str, Request]:
    def r(kind, target="*", detail="", **kw):
        if kind == "outside":
            return _outside(detail, **kw)
        return Request(kind=kind, target=target, title=f"{kind}?", detail=detail, **kw)
    return {
        "workspace_write": r("workspace_write", str(work), "notes.txt"),
        "app": r("app", "com.apple.Notes"),
        "mcp_tool": r("mcp_tool", "mcp_1__read"),
        "schedule": r("schedule"),
        "destructive": _DESTRUCTIVE[0],
        "command": r("command", "unsandboxed:*", "ls"),
        "command_rule": r("command", "rules:git-push", "git push"),
        "outside": r("outside", "*", "cp a.txt ~/Desktop/a.txt"),
        "outside_rule": r("outside", "*", "git push"),
        "outside_later": r("outside", "*", "echo x > .git/hooks/pre-commit"),
        "write_later": r("workspace_write", str(work), ".git/hooks/pre-commit"),
        "network": r("network", "network:*", "curl https://example.com"),
        "money": r("money", "shop", once_only=True),
        "send": r("send", "mail"),
        "site": r("site", "https://example.com"),
        "shortcut": r("shortcut", "Do it"),
        "run_later": r("run_later", "/x/.envrc", once_only=True),
        "git_config": r("git_config"),
        "git_refused": r("git_refused", once_only=True),
        "app_data": r("app_data", "/x/Library/Mail", once_only=True),
        "remote": r("remote", "remote:box"),
        "takeover": r("takeover", "screen"),
    }


# What full access answers without a card; everything else in the table still asks there. #1266 row 4: a command's
# layer ② card and an outside card with a layer ② rule too; a write that runs later still asks.
_FULL_ACCESS_ANSWERS = {"workspace_write", "app", "mcp_tool", "schedule", "command", "outside",
                        "command_rule", "outside_rule"}
_ANSWERED = {"plan": set(), "ask": set(), "ask_risky": {"workspace_write"}, "full_access": _FULL_ACCESS_ANSWERS}


@pytest.mark.parametrize("mode", list(_ANSWERED))
async def test_each_mode_answers_exactly_its_kinds_and_every_other_card_still_asks(mode, tmp_path):
    await _set(CONV, mode)
    for name, req in _requests(tmp_path / "work").items():
        asker = Asker()
        with permissions.asking_with(asker):
            decision = await permissions.decide(req, Context(CONV, task_id="t"))
        answered = name in _ANSWERED[mode]
        assert (len(asker.frames) == 0) is answered, (mode, name)
        assert decision.allowed is answered and (decision.by == "mode") is answered, (mode, name)


def test_the_executors_destructive_request_is_held_from_every_mode_twice():
    """By its own flag and by Full access's list, so losing either one alone still asks."""
    from server.services import hard_rules
    assert _DESTRUCTIVE[0].user_only is True and hard_rules.never_auto(_DESTRUCTIVE[0])
    assert "destructive" not in permissions._FULL_ACCESS_KINDS


#: #893 review 5: the user's list (2026-11-14): a schedule, an MCP tool (not a destructive one: since the user's decision
#: of 2026-12-19 it asks once per server in each conversation), an app, and a command with no layer ② rule (in the sandbox or leaving it), plus "Ask only when risky"'s edit in the work folder.
#: Written out, not derived: `folder` and `screen` are not on it.
_FULL_ACCESS_KINDS = {"schedule", "mcp_tool", "app", "command", "outside", "workspace_write"}


@pytest.mark.parametrize("kind", sorted(permissions.KINDS))
async def test_full_access_answers_exactly_the_users_list_over_every_kind(kind, tmp_path):
    await _set(CONV, "full_access")
    work = tmp_path / "work"
    if kind == "outside":
        req = _outside("ls")
    elif kind == "workspace_write":
        req = Request(kind=kind, target=str(work), title="t", detail="notes.txt")
    elif kind == "destructive":
        req = _DESTRUCTIVE[0]
    else:
        req = Request(kind=kind, target="x", title="t", detail="ls")
    asker = Asker()
    with permissions.asking_with(asker):
        decision = await permissions.decide(req, Context(CONV, task_id="t"))
    assert (decision.by == "mode") is (kind in _FULL_ACCESS_KINDS), kind
    assert (not asker.frames) is (kind in _FULL_ACCESS_KINDS), kind


@pytest.mark.parametrize("req", [
    Request(kind="outside", target="*", title="t", detail="ls"),                     # no frame: no rules to trust
    Request(kind="outside", target="*", title="t", detail="launchctl load x.plist",
            frame={"type": "propose_run_command", "rules": ["login-items"]}),        # #1266 row 4: launchctl asks
], ids=["no_frame", "launchctl"])
async def test_full_access_leaves_an_outside_card_it_cant_trust_to_the_user(req):
    await _set(CONV, "full_access")
    asker = Asker()
    with permissions.asking_with(asker):
        decision = await permissions.decide(req, Context(CONV, task_id="t"))
    assert decision.by != "mode" and asker.frames


async def test_what_the_mode_answers_is_one_ledger_row_naming_the_mode(tmp_path):
    await _set(CONV, "full_access")
    with permissions.asking_with(Asker()):
        await permissions.decide(_requests(tmp_path / "work")["app"], Context(CONV, task_id="t"))
        await permissions.decide(_requests(tmp_path / "work")["money"], Context(CONV, task_id="t"))
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(sa.select(ApprovalEvent).order_by(ApprovalEvent.id))).scalars().all()
    assert [(r.kind, r.mode, r.decided_by, r.decision) for r in rows] == [
        ("app", "full_access", "mode", "allow"), ("money", "full_access", "user", "deny")]


async def test_a_mode_never_answers_for_a_run_with_nobody_to_ask(tmp_path):
    await _set(CONV, "full_access")
    decision = await permissions.decide(_requests(tmp_path / "work")["app"], Context(CONV))
    assert (decision.allowed, decision.by) == (False, "policy")


async def test_the_default_is_the_settings_value_and_a_conversations_own_mode_wins():
    assert (await permissions.mode_for(CONV)).mode == "ask_risky"
    async with db_session.AsyncSessionLocal() as db:
        await settings_service.update_settings(db, {"default_permission_mode": "ask"})
    assert (await permissions.mode_for(CONV)).mode == "ask"
    await _set(CONV, "full_access")
    assert (await permissions.mode_for(CONV)).mode == "full_access"


@pytest.mark.parametrize("parent, own, expected", [
    ("ask", "full_access", "ask"),
    ("full_access", None, "full_access"),
    ("plan", "full_access", "plan"),
    ("full_access", "ask", "ask"),
    ("ask_risky", "full_access", "ask_risky"),
])
async def test_a_sub_session_takes_the_narrower_of_its_parents_mode_and_its_own(parent, own, expected):
    await _set("parent", parent)
    await _set("child", own, parent="parent")
    assert (await permissions.mode_for("child")).mode == expected


async def test_a_grandchild_never_widens_past_its_grandparent():
    await _set("top", "ask")
    await _set("mid", "full_access", parent="top")
    await _set("leaf", "full_access", parent="mid")
    assert (await permissions.mode_for("leaf")).mode == "ask"


async def test_an_unreadable_stored_mode_is_ask_never_the_parents_or_the_default():
    """#893 review 6: an invalid own value is "Ask every step", not unset (which would inherit full access)."""
    await _set("parent", "full_access")
    await _set("child", "garbage", parent="parent")
    assert (await permissions.mode_for("child")).mode == "ask"
    await _set("top", "FULL_ACCESS")
    assert (await permissions.mode_for("top")).mode == "ask"
    await _set("unset", None)
    assert (await permissions.mode_for("unset")).mode == "ask_risky"        # null is the default


# ── why it is "ask" though nobody chose that (v0.1.67): shown only, beside `fallback` ─────────────────────────────

async def _raw_default(value: str | None) -> None:
    async with db_session.AsyncSessionLocal() as db:
        await db.execute(sa.delete(Setting).where(Setting.key == "default_permission_mode"))
        if value is not None:
            db.add(Setting(key="default_permission_mode", value=value))
        await db.commit()


@pytest.mark.parametrize("default, own, expected", [
    ("ask", None, ("ask", "")), ("garbage", "ask", ("ask", "")), ("ask", "ask", ("ask", "")),      # someone chose it
    ("garbage", None, ("ask", "default_unread")), ("", None, ("ask", "default_unread")),
    ("full_access", "garbage", ("ask", "chain_unread")), ("garbage", "FULL_ACCESS", ("ask", "chain_unread")),
    ("garbage", "plan", ("plan", "")), ("garbage", "full_access", ("full_access", "")), (None, None, ("ask_risky", "")),
])
async def test_the_window_hears_why_a_conversation_asks_every_step_though_nobody_chose_it(client, default, own, expected):
    await _raw_default(default)
    if own is not None:
        await _set("c9", own)
    got = (await client.get("/api/v1/conversations/c9/permission-mode")).json()
    assert (got["chosen"], got["ask_reason"], got["own"]) == (*expected, own)
    assert got["chosen"] == (await permissions.mode_for("c9")).chosen


async def test_the_reason_follows_the_mode_that_holds_down_a_chain():
    await _raw_default("garbage")
    await _set("top", None)
    await _set("mid", "full_access", parent="top")
    assert await permissions.ask_reason("mid") == "default_unread"
    await _set("leaf", "plan", parent="mid")
    assert await permissions.ask_reason("leaf") == ""                        # its own plan, not the stand-in
    await _raw_default("full_access")
    await _set("bad", "garbage", parent="top")
    assert await permissions.ask_reason("bad") == "chain_unread"
    await _set("under", None, parent="bad")
    assert await permissions.ask_reason("under") == "chain_unread"
    await _set("asks", "ask", parent="top")
    assert await permissions.ask_reason("asks") == ""                        # chosen there


async def test_a_default_whose_reason_cant_be_read_says_so(monkeypatch):
    async def broken(db):
        raise OSError("stand-in read error")
    await _raw_default("garbage")
    monkeypatch.setattr(settings_service, "default_mode_unread", broken)
    assert await permissions.ask_reason("c9") == "default_unread"


async def test_settings_say_when_the_stored_default_isnt_a_mode_and_nothing_rewrites_it(client):
    async def stored():
        async with client.db_maker() as db:
            return (await db.get(Setting, "default_permission_mode")).value
    async with client.db_maker() as db:         # never set: nothing to call unreadable
        assert await db.get(Setting, "default_permission_mode") is None
    body = (await client.get("/api/v1/settings")).json()
    assert (body["default_permission_mode"], body["default_permission_mode_unread"]) == ("ask_risky", False)
    for value, unread in (("garbage", True), ("ask", False)):
        await _raw_default(value)
        body = (await client.get("/api/v1/settings")).json()
        assert (body["default_permission_mode"], body["default_permission_mode_unread"]) == ("ask", unread)
        # Reading a conversation and saving another setting leave it as stored.
        await client.get("/api/v1/conversations/c9/permission-mode")
        body = (await client.put("/api/v1/settings", json={"language": "en"})).json()
        assert (body["default_permission_mode"], await stored()) == ("ask", value)
    body = (await client.put("/api/v1/settings", json={"default_permission_mode": "plan"})).json()
    assert (body["default_permission_mode"], body["default_permission_mode_unread"]) == ("plan", False)


async def test_a_stored_ask_stays_ask_for_new_conversations_side_chats_and_sub_sessions(client):
    """v0.1.67: the window no longer offers it, the server keeps it. Nothing made under it starts wider."""
    from server.services import side_chats, sub_sessions
    await _raw_default("ask")
    assert (await permissions.mode_for("brand-new")).mode == "ask"
    await _raw_default("full_access")
    assert (await client.put("/api/v1/conversations/c8/permission-mode", json={"mode": "ask"})).json()["own"] == "ask"
    async with db_session.AsyncSessionLocal() as db:
        db.add(ArslanMessage(conversation_id="c8", role="user", content="hi"))
        await db.commit()
        side = (await side_chats.create(db, "c8", None))["conversation_id"]
        child = (await sub_sessions.create_child(db, "c8")).id
        await db.commit()
    for cid in ("c8", side, child):
        got = (await client.get(f"/api/v1/conversations/{cid}/permission-mode")).json()
        assert (got["mode"], got["ask_reason"]) == ("ask", ""), cid
    # Into plan and back: "ask" again, never the wider default.
    await client.put("/api/v1/conversations/c8/permission-mode", json={"mode": "plan"})
    got = (await client.post("/api/v1/conversations/c8/permission-mode/start")).json()
    assert (got["own"], got["mode"]) == ("ask", "ask")


# ── the three fallbacks: "Ask only when risky" runs as "Ask every step", and says why ─────────────────────────────

async def _write_card_shown(tmp_path) -> bool:
    asker = Asker()
    with permissions.asking_with(asker):
        await permissions.decide(_requests(tmp_path / "work")["workspace_write"], Context(CONV, task_id="t"))
    return bool(asker.frames)


async def test_fallback_when_the_sandbox_cant_start(monkeypatch, tmp_path):
    from server.services import command_sandbox
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    mode = await permissions.mode_for(CONV)
    assert (mode.mode, mode.chosen, mode.fallback) == ("ask", "ask_risky", "sandbox_off")
    assert await _write_card_shown(tmp_path)


async def test_fallback_when_the_sandbox_is_switched_off(tmp_path):
    await _set(CONV, "ask_risky")
    async with db_session.AsyncSessionLocal() as db:
        await settings_service.update_settings(db, {"terminal_sandbox_enabled": "false"})
    assert (await permissions.mode_for(CONV)).fallback == "sandbox_off"
    assert await _write_card_shown(tmp_path)


async def test_fallback_when_the_work_folder_is_home(monkeypatch, tmp_path):
    await _set(CONV, "ask_risky")

    async def home(db):
        return Path.home()
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", home)
    mode = await permissions.mode_for(CONV)
    assert (mode.mode, mode.fallback) == ("ask", "home_folder")
    assert await _write_card_shown(tmp_path)


async def test_no_fallback_when_the_checkpoint_cant_be_saved(monkeypatch, tmp_path):
    """#1266 row 3: undo that can't save the folder is a notice (`undo_off`), not a fallback to "Ask every step"."""
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(checkpoints, "root_dir", lambda: tmp_path / "checkpoints")
    checkpoints._reset_for_tests()
    for name in ("a", "b", "c"):
        (tmp_path / "work" / name).write_text(name)
    with execution_context.bind_run(4242):
        assert not await _write_card_shown(tmp_path)        # under the cap: saved, so the edit doesn't ask
        checkpoints._reset_for_tests()
        monkeypatch.setattr(checkpoints, "MAX_FILES", 2)     # over the cap: no undo, and still no card
        with execution_context.bind_run(4243):
            mode = await permissions.mode_for(CONV, check_save=True)
            assert (mode.mode, mode.fallback, mode.undo_off) == ("ask_risky", "", True)
            assert not await _write_card_shown(tmp_path)


def _raises(*a, **kw):
    raise OSError("stand-in read error")


async def _raising(*a, **kw):
    raise OSError("stand-in read error")


@pytest.mark.parametrize("target, name, fake, reason", [
    ("settings_service", "terminal_sandbox_enabled", _raising, "sandbox_off"),
    ("command_sandbox", "available", _raises, "sandbox_off"),
    ("command_gate", "_work_folder_holds_home", _raising, "home_folder"),
])     # #1266 row 3: a save check that fails is the undo notice, not a fallback (test_1266_undo_and_writes)
async def test_a_fallback_read_that_fails_is_that_fallback(monkeypatch, tmp_path, target, name, fake, reason):
    """#893 review 2: a check that raises (or whose error a helper swallows, as `command_gate._sandbox_enabled` reads
    an unreadable setting as on) is the fallback it checks, with its reason, never "Ask only when risky"."""
    from server.orchestrator import command_gate
    from server.services import command_sandbox
    modules = {"settings_service": settings_service, "command_sandbox": command_sandbox,
               "command_gate": command_gate, "checkpoints": checkpoints}
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(modules[target], name, fake)
    with execution_context.bind_run(4300):
        mode = await permissions.mode_for(CONV, check_save=True)
        assert (mode.mode, mode.chosen, mode.fallback) == ("ask", "ask_risky", reason)
        assert await command_gate._asks_for_everything()
        assert await _write_card_shown(tmp_path)


async def test_the_window_phone_and_status_see_no_checkpoint_from_the_last_save_check(monkeypatch, tmp_path):
    """#893 review 3 (S5a-2's ca36de82, moved into `mode_for`): a read that doesn't save a checkpoint (the mode API, the
    phone's details, the status, the ledger) shows the reason the conversation's last save-checking read found; a later
    one that could save clears it; one that didn't check the save keeps it."""
    from server.api.conversations import _permission_mode_out
    from server.services import phone_details, self_status

    async def shown(conversation_id=CONV):
        async with db_session.AsyncSessionLocal() as db:
            out = await _permission_mode_out(db, conversation_id)
            phone = (await phone_details.details(db, conversation_id))["mode"]
        status = (await self_status.snapshot(conversation_id))["safety"]["approvals"]
        return out["mode"], out["fallback"], phone, status, out["undo_off"]
    risky = ("ask_risky", "", "standard", self_status.APPROVALS["ask_risky"], False)
    await _set(CONV, "ask_risky")
    await _set("other", "ask_risky")
    monkeypatch.setattr(checkpoints, "root_dir", lambda: tmp_path / "checkpoints")
    checkpoints._reset_for_tests()
    for name in ("a", "b", "c"):
        (tmp_path / "work" / name).write_text(name)
    assert await shown() == risky
    monkeypatch.setattr(checkpoints, "MAX_FILES", 2)            # over the cap: no undo (#1266 row 3: a notice)
    with execution_context.bind_run(5001):
        assert not await _write_card_shown(tmp_path)
    assert await shown() == (*risky[:4], True)
    assert await shown("other") == risky                        # per conversation
    with permissions.asking_with(Asker()):                      # a command's decide doesn't check the save
        await permissions.decide(_requests(tmp_path / "work")["command"], Context(CONV, task_id="t"))
    assert (await shown())[4] is True
    assert (await permissions.mode_for(CONV, check_save=True)).undo_off is True   # no run: not a check
    checkpoints._reset_for_tests()
    monkeypatch.setattr(checkpoints, "MAX_FILES", 1000)         # under the cap again: saved
    with execution_context.bind_run(5002):
        assert not await _write_card_shown(tmp_path)
    assert await shown() == risky


async def test_no_fallback_for_the_other_modes(monkeypatch):
    from server.services import command_sandbox
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    for mode in ("ask", "full_access", "plan"):
        await _set(CONV, mode)
        assert (await permissions.mode_for(CONV)).mode == mode


# ── plan ─────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _run_tool(monkeypatch, tool_key: str, args: dict) -> tuple[dict, list]:
    from server.orchestrator import tool_loop
    from server.orchestrator.turn_state import ToolTurn
    ran: list = []

    class Executor:
        key = tool_key

        async def execute(self, args):
            ran.append(tool_key)
            return {"ok": True}
    monkeypatch.setitem(tool_loop.EXECUTORS, tool_key, Executor())

    async def resolve():
        return [{"key": tool_key, "description": tool_key}]

    async def card(*a, **kw):
        return True
    result = await tool_loop._run_tool(tool_key, args, "{}", ToolTurn(
        resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
        confirm_command=card, confirm_workspace_write=card, conversation_id=CONV))
    return result, ran


@pytest.mark.parametrize("tool_key, args", [
    ("write_file", {"path": "a.txt", "content": "x"}),
    ("edit_file", {"path": "a.txt", "old": "x", "new": "y"}),
    # B5 (v0.1.66): a command that needs no OK runs read-only in plan mode (test_b5_plan_mode_reads); one that asks
    # is refused, before any card.
    ("run_command", {"command": "git push origin main"}),
])
async def test_plan_refuses_writes_and_commands_with_a_message(monkeypatch, tool_key, args):
    await _set(CONV, "plan")
    result, ran = await _run_tool(monkeypatch, tool_key, args)
    assert ran == [] and result["ok"] is False and result.get("code") == "plan_mode"
    assert "Plan mode" in result["error"]


async def test_plan_lets_a_read_run(monkeypatch):
    await _set(CONV, "plan")
    result, ran = await _run_tool(monkeypatch, "list_dir", {"path": "."})
    assert ran == ["list_dir"], result


async def test_the_same_write_runs_when_not_in_plan(monkeypatch):
    await _set(CONV, "ask")
    _, ran = await _run_tool(monkeypatch, "run_command", {"command": "ls"})
    assert ran == ["run_command"]


# ── the API: the desktop window's, never the phone's ─────────────────────────────────────────────────────────────

async def test_the_mode_api_and_plans_start_restores_the_mode_before_plan(client):
    url = "/api/v1/conversations/c1/permission-mode"
    got = (await client.get(url)).json()
    assert (got["mode"], got["chosen"], got["own"], got["fallback"]) in {
        ("ask_risky", "ask_risky", None, ""), ("ask", "ask_risky", None, "sandbox_off"),
        ("ask", "ask_risky", None, "home_folder")}
    assert (await client.put(url, json={"mode": "everything"})).status_code == 422
    assert (await client.put(url, json={"mode": "ask"})).json()["own"] == "ask"
    assert (await client.put(url, json={"mode": "plan"})).json()["own"] == "plan"
    started = (await client.post(url + "/start")).json()
    assert started["own"] == "ask"
    assert (await client.post(url + "/start")).status_code == 409          # not in plan


async def test_start_from_plan_with_no_mode_before_goes_back_to_the_default_never_full_access(client):
    url = "/api/v1/conversations/c2/permission-mode"
    await client.put("/api/v1/settings", json={"default_permission_mode": "full_access"})
    await client.put(url, json={"mode": "plan"})
    assert (await client.post(url + "/start")).json()["own"] is None       # the default, by the user's own choice
    await client.put("/api/v1/settings", json={"default_permission_mode": "ask"})
    await client.put(url, json={"mode": "full_access"})
    await client.put(url, json={"mode": "plan"})
    assert (await client.post(url + "/start")).json()["own"] == "full_access"   # what it was, not wider
    await client.put(url, json={"mode": "ask_risky"})
    await client.put(url, json={"mode": "plan"})
    assert (await client.post(url + "/start")).json()["own"] == "ask_risky"


async def test_no_phone_route_or_bridge_call_or_island_request_sets_a_mode(client):
    from server.api import conversations, phone
    assert [r.path for r in conversations.router.routes if "permission-mode" in r.path]
    assert not [r.path for r in phone.router.routes if "mode" in r.path]
    root = Path(__file__).resolve().parents[2]
    for folder in (root / "desktop" / "bridge" / "Sources", root / "web" / "src" / "island"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in {".swift", ".ts", ".tsx"}:
                text = path.read_text(errors="ignore")
                assert "permission-mode" not in text and "default_permission_mode" not in text, path
    # The phone's one conversation write takes its own field only; a mode in its body changes nothing.
    await client.put("/api/v1/conversations/c3/permission-mode", json={"mode": "ask"})
    await client.post("/api/v1/phone/conversations/c3/update", json={"kind": "chat", "permission_mode": "full_access"})
    assert (await client.get("/api/v1/conversations/c3/permission-mode")).json()["own"] == "ask"


async def test_the_phones_details_keep_their_two_documented_values():
    from server.services import phone_details
    for mode, shown in (("ask", "careful"), ("plan", "careful"), ("ask_risky", "standard"), ("full_access", "standard")):
        await _set(CONV, mode)
        async with db_session.AsyncSessionLocal() as db:
            assert (await phone_details.details(db, CONV))["mode"] == shown


# ── settings and the migration ───────────────────────────────────────────────────────────────────────────────────

async def test_settings_carry_the_default_and_no_longer_the_old_policy(client):
    body = (await client.get("/api/v1/settings")).json()
    assert body["default_permission_mode"] == "ask_risky" and "shell_confirm_policy" not in body
    assert (await client.put("/api/v1/settings", json={"default_permission_mode": "nope"})).status_code == 422
    body = (await client.put("/api/v1/settings", json={"default_permission_mode": "ask"})).json()
    assert body["default_permission_mode"] == "ask" and "shell_confirm_policy" not in body
    # S5a-2: the window writes the mode; the old field is no longer mapped, so it changes nothing.
    body = (await client.put("/api/v1/settings", json={"shell_confirm_policy": "ask_risky"})).json()
    assert body["default_permission_mode"] == "ask"
    async with client.db_maker() as db:
        keys = set((await db.execute(sa.select(Setting.key))).scalars())
    assert "shell_confirm_policy" not in keys
    assert not hasattr(settings_service, "shell_confirm_policy")


@pytest.mark.parametrize("default", ["plan", "ask", "ask_risky", "full_access"])
@pytest.mark.parametrize("old", ["ask_all", "ask_risky", "garbage"])
async def test_the_old_policy_field_changes_nothing(client, default, old):
    """S5a-2 removed #893's legacy bridge (which only ever narrowed the default): the old field no longer moves the
    default either way, so it can't widen it."""
    await client.put("/api/v1/settings", json={"default_permission_mode": default})
    body = (await client.put("/api/v1/settings", json={"shell_confirm_policy": old})).json()
    assert body["default_permission_mode"] == default and "shell_confirm_policy" not in body


@pytest.mark.parametrize("stored, expected", [
    ("ask_all", "ask"), ("ask_risky", "ask_risky"), ("ASK_ALL", "ask_risky"), (None, None)])
def test_the_migration_maps_ask_all_to_ask_and_everything_else_to_ask_risky(tmp_path, stored, expected):
    from server.db.migrations.versions._0098_permission_modes import upgrade_sync
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE settings (key VARCHAR PRIMARY KEY, value TEXT)")
        c.exec_driver_sql("CREATE TABLE conversation_contexts (id VARCHAR(100) PRIMARY KEY)")
        if stored is not None:
            c.exec_driver_sql("INSERT INTO settings VALUES ('shell_confirm_policy', ?)", (stored,))
    for _ in range(2):                                  # idempotent
        with engine.begin() as c:
            upgrade_sync(c)
    with engine.begin() as c:
        rows = dict(c.exec_driver_sql("SELECT key, value FROM settings").fetchall())
        columns = {row[1] for row in c.exec_driver_sql("PRAGMA table_info(conversation_contexts)")}
    assert rows.get("default_permission_mode") == expected and "shell_confirm_policy" not in rows
    assert {"permission_mode", "previous_mode"} <= columns
