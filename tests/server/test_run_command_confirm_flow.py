"""Integration tests for the WS run_command confirmation flow (Task 6).

Drives the /ws/arslan endpoint end-to-end: a plain user_message routes to
_handle_answer, whose tool_loop emits ONE run_command tool call. The scoped
receive-router in ws/arslan.py pauses the loop on the injected confirm_command
callback, emits a propose_run_command frame, and awaits an inbound
confirm/cancel frame before executing (or declining).

Harness modeled on tests/server/test_ws_arslan.py: fresh sqlite DB per test,
stubbed adapters, TestClient websocket.
"""
import pytest

import server.orchestrator.tool_loop as tool_loop_mod
import server.registry.executors as executors_mod
from server.services import permission_store
from tests.server.conftest import build_ws_client


# --------------------------------------------------------------------------- #
# Fake adapters
# --------------------------------------------------------------------------- #

class _ToolThenAnswerAdapter:
    """execute-role adapter for tool_loop: on the FIRST turn returns a run_command tool
    call; on every subsequent turn returns a plain final answer (so the loop terminates
    after the tool result comes back). Implements BOTH the legacy text-protocol
    `chat_stream` and the native tool-calling `chat` (run_native's actual entry point),
    since run_native drives `a.chat(..., tools=...)` and inspects `LLMResponse.tool_calls`."""

    def __init__(self, command: str, argv: list[str], answer: str = "done"):
        self._command = command
        self._argv = argv
        self._tool_json = (
            '{"tool": "run_command", "args": {"command": "%s", "argv": %s}}'
            % (command, _json_argv(argv))
        )
        self._answer = answer
        self._turn = 0

    async def chat_stream(self, system, user, history=None, tools=None,  # noqa: ANN001
                          temperature=0.7):
        self._turn += 1
        if self._turn == 1:
            yield self._tool_json
        else:
            yield self._answer

    async def chat(self, system, user, history=None, tools=None, temperature=0.7):  # noqa: ANN001
        from arslan.models import LLMResponse

        if not getattr(self, "_did_tool", False):
            self._did_tool = True
            return LLMResponse(
                content=None,
                tool_calls=[{
                    "id": "c1",
                    "function": {
                        "name": "run_command",
                        "arguments": {"command": self._command, "argv": self._argv},
                    },
                }],
                usage={},
            )
        return LLMResponse(content=self._answer, tool_calls=[], usage={})


def _json_argv(argv: list[str]) -> str:
    import json
    return json.dumps(argv)


class _FakeRunCommandExecutor:
    """Stand-in for RunCommandExecutor.execute — never touches the real sandbox."""

    key = "run_command"

    def __init__(self, result: dict | None = None):
        self.result = result or {"ok": True, "summary": "ran", "stdout": "x"}
        self.calls: list[dict] = []

    async def execute(self, args: dict) -> dict:
        self.calls.append(args)
        return dict(self.result)


# --------------------------------------------------------------------------- #
# Fixture: fresh DB + app client
# --------------------------------------------------------------------------- #

@pytest.fixture
def app_client(tmp_path, monkeypatch, portal):
    # Single-loop harness: schema seed + every websocket_connect + mid-test DB
    # reads all run on ONE portal loop over a NullPool engine (see
    # conftest.build_ws_client), so no pooled aiosqlite connection is reused
    # across event loops (the flake root). No row seed needed here — schema only.
    return build_ws_client(portal, tmp_path, monkeypatch, db_name="rc.db")


def _enable_shell(app_client, policy: str | None = None) -> None:
    """Enable the orchestrator shell (and optionally set the confirm policy).

    Runs the settings write on the client's portal loop (via the sessionmaker the
    factory attached), so this mid-test DB write shares the WS traffic's loop
    instead of spinning a throwaway one — which would reintroduce the cross-loop
    aiosqlite flake."""
    from server.services import settings_service

    data = {"orchestrator_shell_enabled": "true"}
    if policy is not None:
        data["default_permission_mode"] = "ask" if policy == "ask_all" else policy     # S5a: the mode replaced it

    async def _do():
        async with app_client.db_maker() as db:
            await settings_service.update_settings(db, data)

    app_client.portal.call(_do)


def _stub_answer_route(monkeypatch) -> None:
    """0.1.48: every message goes straight to _handle_answer (no router), so there is
    nothing to stub. Kept so the call sites still read as the precondition they state."""


def _stub_tool_loop_adapter(monkeypatch, command: str, argv: list[str]) -> None:
    adapter = _ToolThenAnswerAdapter(command, argv)
    monkeypatch.setattr(tool_loop_mod, "_get_adapter", lambda: adapter)


def _stub_run_command_executor(monkeypatch, result: dict | None = None) -> _FakeRunCommandExecutor:
    fake = _FakeRunCommandExecutor(result)
    # EXECUTORS is the dict resolve_executor consults for run_command.
    patched = dict(executors_mod.EXECUTORS)
    patched["run_command"] = fake
    monkeypatch.setattr(executors_mod, "EXECUTORS", patched)
    # tool_loop imported EXECUTORS by name; patch that binding too so the
    # `"run_command" in EXECUTORS` / resolve path both see the fake.
    monkeypatch.setattr(tool_loop_mod, "EXECUTORS", patched)
    return fake


def _remembered(card: dict) -> dict:
    """What the window sends to keep its answer: the widest choice the card offers ("Always", else
    "In this conversation"). C2c: a yes with no scope (the old "remember" tick, a client from before
    0.1.61) gets only the card's first choice; it is never widened."""
    options = card.get("options") or []
    assert options, f"a card from permissions.decide offers its choices: {card}"
    return {"scope": "always" if "always" in options else "conversation"}


def _collect_until(ws, want_type: str, max_frames: int = 40) -> list[dict]:
    """Drain frames until one of `want_type` is seen (inclusive). An error frame that ends a turn fails here at once,
    with its code: no `stream_end` follows it, and waiting on hung the test until its 120 s timeout."""
    frames: list[dict] = []
    for _ in range(max_frames):
        f = ws.receive_json()
        frames.append(f)
        if f.get("type") == want_type:
            break
        if f.get("type") == "error" and f.get("code") in ("TASK_REVIEW_REQUIRED", "INTERNAL_ERROR"):
            pytest.fail(f"the turn ended with {f['code']} ({f.get('message')}) before any {want_type!r} frame")
    return frames


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #

def test_confirm_run_command_executes(app_client, monkeypatch):
    _enable_shell(app_client, policy="ask_all")   # 0.1.48: harmless commands card only under ask_all
    _stub_answer_route(monkeypatch)
    _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
    fake_exec = _stub_run_command_executor(monkeypatch)

    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()  # history
        ws.send_json({"type": "user_message", "content": "check the repo"})

        frames = _collect_until(ws, "propose_run_command")
        propose = frames[-1]
        assert propose["type"] == "propose_run_command"
        # 0.1.48: the card shows the whole command line (one shell string).
        assert propose["command"] == "git status"
        assert propose["argv"] == []
        assert propose["pretty"] == "git status"
        call_id = propose["call_id"]

        # Approve → the executor runs, tool_result ok True, then the answer streams.
        ws.send_json({"type": "confirm_run_command", "call_id": call_id})
        after = _collect_until(ws, "stream_end")
        tool_results = [f for f in after if f.get("type") == "tool_result"]
        assert tool_results, f"expected a tool_result frame in {[f['type'] for f in after]}"
        assert tool_results[0]["ok"] is True

    assert len(fake_exec.calls) == 1
    assert fake_exec.calls[0]["command"] == "git"


def test_cancel_run_command_declines(app_client, monkeypatch):
    _enable_shell(app_client, policy="ask_all")
    _stub_answer_route(monkeypatch)
    _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
    fake_exec = _stub_run_command_executor(monkeypatch)

    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()  # history
        ws.send_json({"type": "user_message", "content": "check the repo"})

        frames = _collect_until(ws, "propose_run_command")
        call_id = frames[-1]["call_id"]

        # Cancel → executor never runs; tool_result ok False (declined); Arslan still answers.
        ws.send_json({"type": "cancel_run_command", "call_id": call_id})
        after = _collect_until(ws, "stream_end")
        tool_results = [f for f in after if f.get("type") == "tool_result"]
        assert tool_results, f"expected a tool_result frame in {[f['type'] for f in after]}"
        assert tool_results[0]["ok"] is False
        assert any(f.get("type") == "stream_end" for f in after)

    assert len(fake_exec.calls) == 0  # never executed


def test_ask_risky_auto_runs_low_no_card(app_client, monkeypatch):
    from server.services import command_sandbox
    # S2a-2 (R4): layer ③ runs with no card only where the sandbox can start; pinned so CI's Linux runs it too.
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    _enable_shell(app_client, policy="ask_risky")
    _stub_answer_route(monkeypatch)
    _stub_tool_loop_adapter(monkeypatch, "git", ["status"])  # LOW risk
    fake_exec = _stub_run_command_executor(monkeypatch)

    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()  # history
        ws.send_json({"type": "user_message", "content": "check the repo"})

        after = _collect_until(ws, "stream_end")
        types = [f["type"] for f in after]
        assert "propose_run_command" not in types, f"LOW+ask_risky must not prompt: {types}"
        tool_results = [f for f in after if f.get("type") == "tool_result"]
        assert tool_results and tool_results[0]["ok"] is True

    assert len(fake_exec.calls) == 1


def test_ask_risky_still_cards_medium(app_client, monkeypatch):
    _enable_shell(app_client, policy="ask_risky")
    _stub_answer_route(monkeypatch)
    _stub_tool_loop_adapter(monkeypatch, "rm", ["~/old.txt"])  # S2a-2: deleting outside the folder asks
    fake_exec = _stub_run_command_executor(monkeypatch)

    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()  # history
        ws.send_json({"type": "user_message", "content": "commit please"})

        frames = _collect_until(ws, "propose_run_command")
        assert frames[-1]["type"] == "propose_run_command", "MEDIUM must still prompt"
        call_id = frames[-1]["call_id"]
        ws.send_json({"type": "confirm_run_command", "call_id": call_id})
        after = _collect_until(ws, "stream_end")
        assert any(f.get("type") == "tool_result" for f in after)

    assert len(fake_exec.calls) == 1


def test_remember_auto_approves_same_shape(app_client, monkeypatch):
    _enable_shell(app_client, policy="ask_all")  # → both would normally card
    _stub_answer_route(monkeypatch)
    fake_exec = _stub_run_command_executor(monkeypatch)

    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()  # history

        # Turn 1: git status, confirm with remember=true.
        _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
        ws.send_json({"type": "user_message", "content": "check repo"})
        frames = _collect_until(ws, "propose_run_command")
        call_id = frames[-1]["call_id"]
        ws.send_json({"type": "confirm_run_command", "call_id": call_id, **_remembered(frames[-1])})
        after1 = _collect_until(ws, "stream_end")
        assert any(f.get("type") == "tool_result" for f in after1)

        # Turn 2: same-shape command (git status) → auto-approved, NO new card.
        _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
        ws.send_json({"type": "user_message", "content": "check repo again"})
        after2 = _collect_until(ws, "stream_end")
        types2 = [f["type"] for f in after2]
        assert "propose_run_command" not in types2, f"remembered shape must auto-run: {types2}"
        assert any(f.get("type") == "tool_result" and f.get("ok") for f in after2)

    assert len(fake_exec.calls) == 2


def test_remember_low_does_not_auto_approve_high(app_client, monkeypatch):
    """SECURITY regression: remembering a LOW command (git status) must NOT
    auto-approve a HIGH one (git push). The old _cmd_sig collapsed the git
    subcommand to '·', so both hashed to `git\\x1f·` and remembering status
    silently allowlisted push. Fix keeps the subcommand literal AND never
    remembers HIGH-risk commands — so git push must still show a fresh card."""
    _enable_shell(app_client, policy="ask_all")  # → LOW cards (so we can remember it)
    _stub_answer_route(monkeypatch)
    fake_exec = _stub_run_command_executor(monkeypatch)

    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()  # history

        # Turn 1: git status (LOW), confirm with remember=true.
        _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
        ws.send_json({"type": "user_message", "content": "check repo"})
        frames = _collect_until(ws, "propose_run_command")
        call_id = frames[-1]["call_id"]
        ws.send_json({"type": "confirm_run_command", "call_id": call_id, **_remembered(frames[-1])})
        after1 = _collect_until(ws, "stream_end")
        assert any(f.get("type") == "tool_result" for f in after1)

        # Turn 2: git push (HIGH) → must STILL card, never auto-approved.
        _stub_tool_loop_adapter(monkeypatch, "git", ["push"])
        ws.send_json({"type": "user_message", "content": "push it"})
        frames2 = _collect_until(ws, "propose_run_command")
        assert frames2[-1]["type"] == "propose_run_command", (
            "HIGH git push must card even after remembering git status "
            f"(got {[f['type'] for f in frames2]})"
        )
        assert frames2[-1]["command"] == "git push"
        assert frames2[-1]["argv"] == []
        call_id2 = frames2[-1]["call_id"]
        # Even confirm it with the widest choice it offers; a HIGH command must never be allowlisted.
        ws.send_json({"type": "confirm_run_command", "call_id": call_id2, **_remembered(frames2[-1])})
        after2 = _collect_until(ws, "stream_end")
        assert any(f.get("type") == "tool_result" for f in after2)

    assert len(fake_exec.calls) == 2


def test_confirm_card_private_to_originating_socket(app_client, monkeypatch):
    """The propose_run_command card must reach ONLY the socket that triggered it.
    Only the originating connection's confirm_command receive-router can answer
    this call_id — a card fanned out to a second tab is unanswerable there (the
    other tab's reply is just a stale-call_id BUSY). The second socket must see
    the shared run frames (tool_result, stream_end) but NO propose_run_command."""
    _enable_shell(app_client, policy="ask_all")
    _stub_answer_route(monkeypatch)
    _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
    fake_exec = _stub_run_command_executor(monkeypatch)

    # Both sockets already share app_client.portal's single loop (installed by
    # build_ws_client), so the two concurrent WS sessions run on one app event
    # loop — required because the registry fan-out queues are loop-bound.
    with app_client.websocket_connect("/ws/arslan/main") as ws1, \
         app_client.websocket_connect("/ws/arslan/main") as ws2:
        for ws in (ws1, ws2):
            assert ws.receive_json()["type"] == "history"

        ws1.send_json({"type": "user_message", "content": "check the repo"})

        # The originating socket gets the card…
        frames1 = _collect_until(ws1, "propose_run_command")
        propose = frames1[-1]
        assert propose["type"] == "propose_run_command"
        ws1.send_json({"type": "confirm_run_command", "call_id": propose["call_id"]})
        after1 = _collect_until(ws1, "stream_end")
        assert any(f.get("type") == "tool_result" for f in after1)

        # …the second tab gets the broadcast run frames but NEVER the card.
        frames2 = _collect_until(ws2, "stream_end")
        types2 = [f["type"] for f in frames2]
        assert "propose_run_command" not in types2, (
            f"confirm card leaked to a non-originating socket: {types2}"
        )
        assert "tool_result" in types2  # broadcast frames still fan out

    assert len(fake_exec.calls) == 1


# ── 0.1.48: standing answers and the floor ───────────────────────────────────

def test_a_rule_card_is_this_time_only_and_a_stored_always_no_longer_answers(app_client, monkeypatch):
    """S2a-2 (layer ②): a rule card offers only "this time", never remembers, and a `legacy_rule`
    "Always" stored before S2a-2 is not read: a new session asks again."""
    _enable_shell(app_client)
    _stub_answer_route(monkeypatch)

    async def remembered_before():
        async with app_client.db_maker() as db:
            await permission_store.add_rule(db, "legacy_rule", "delete-outside", created_from="card")
            await db.commit()
    app_client.portal.call(remembered_before)
    _stub_tool_loop_adapter(monkeypatch, "rm", ["~/old.txt"])
    fake_exec = _stub_run_command_executor(monkeypatch)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "delete old.txt"})
        card = _collect_until(ws, "propose_run_command")[-1]
        assert card["rule"] == "delete-outside" and card["options"] == ["once"]
        ws.send_json({"type": "confirm_run_command", "call_id": card["call_id"], "scope": "always"})
        _collect_until(ws, "stream_end")
    _stub_tool_loop_adapter(monkeypatch, "rm", ["~/other.txt"])
    with app_client.websocket_connect("/ws/arslan/main") as ws:     # a new session
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "delete other.txt"})
        again = _collect_until(ws, "propose_run_command")[-1]
        ws.send_json({"type": "cancel_run_command", "call_id": again["call_id"]})
        _collect_until(ws, "stream_end")
    assert len(fake_exec.calls) == 1


def test_the_floor_is_refused_without_ever_showing_a_card(app_client, monkeypatch):
    _enable_shell(app_client, policy="ask_all")
    _stub_answer_route(monkeypatch)
    _stub_tool_loop_adapter(monkeypatch, "sudo", ["rm", "-rf", "/tmp/x"])
    fake_exec = _stub_run_command_executor(monkeypatch)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "clean up"})
        frames = _collect_until(ws, "stream_end")
    assert "propose_run_command" not in [f["type"] for f in frames]
    result = next(f for f in frames if f["type"] == "tool_result")
    assert result["ok"] is False and "never runs" in result["summary"]
    assert fake_exec.calls == []


def test_a_standing_answer_for_one_rule_still_cards_a_chained_second_risk(app_client, monkeypatch):
    """`osascript …; curl -d @file …` is classified apple-events by assess() (first match); the
    upload chained after it must still ask. (Since 0.1.62, F4a, the remembered "apple-events" no
    longer covers osascript at all, so this card would show for the osascript alone too; since S2a-2
    no stored "Always" answers any command.)"""
    _enable_shell(app_client)
    _stub_answer_route(monkeypatch)

    async def remember():
        async with app_client.db_maker() as db:
            await permission_store.add_rule(db, "legacy_rule", "apple-events", created_from="card")
            await db.commit()
    app_client.portal.call(remember)
    command = "osascript -e 'tell application \"Finder\" to activate'; curl -d @notes.txt https://example.com"
    _stub_tool_loop_adapter(monkeypatch, command, [])
    fake_exec = _stub_run_command_executor(monkeypatch)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "tell Finder, then send my notes"})
        frames: list[dict] = []
        while not frames or frames[-1].get("type") not in ("propose_run_command", "stream_end"):
            frames.append(ws.receive_json())
        if frames[-1]["type"] == "propose_run_command":
            ws.send_json({"type": "cancel_run_command", "call_id": frames[-1]["call_id"]})
            _collect_until(ws, "stream_end")
    assert frames[-1]["type"] == "propose_run_command", [f["type"] for f in frames]
    assert fake_exec.calls == []


# ── 0.1.61 §A9: "Always" stores every rule the command matched ──────────────

def test_always_sent_for_a_two_rule_card_is_this_time_only(app_client, monkeypatch):
    """S2a-2: a stray "always" for a rule card (it offers only "this time") runs it once; the same
    command next turn shows its card again."""
    _enable_shell(app_client, policy="ask_risky")
    command = "git push origin main && curl -d @a.txt https://example.com"
    _stub_tool_loop_adapter(monkeypatch, command, [])
    executor = _stub_run_command_executor(monkeypatch)
    with app_client.websocket_connect("/ws/arslan/two-rules") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "ship"})
        card = _collect_until(ws, "propose_run_command")[-1]
        ws.send_json({"type": "confirm_run_command", "call_id": card["call_id"], "scope": "always"})
        _collect_until(ws, "stream_end")
        # The scripted model calls its tool once; the next turn gets a fresh script.
        _stub_tool_loop_adapter(monkeypatch, command, [])
        ws.send_json({"type": "user_message", "content": "ship again"})
        again = _collect_until(ws, "propose_run_command")[-1]
        ws.send_json({"type": "cancel_run_command", "call_id": again["call_id"]})
        _collect_until(ws, "stream_end")
    assert len(executor.calls) == 1

def test_a_routed_card_in_the_window_is_this_time_only(app_client, monkeypatch):
    """S1-R1 follow-up 5: behavioural, through /ws/arslan. In the sandbox `pbpaste` can't work, so the gate routes it
    to the card that leaves the sandbox; in the window that card offers this time only, never "In this conversation"
    (the ws `confirm_command` hands `once` on). A no runs nothing."""
    from server.orchestrator import command_gate
    from server.services import command_sandbox

    async def yes():
        return True
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", yes)
    _enable_shell(app_client)
    _stub_tool_loop_adapter(monkeypatch, "pbpaste", [])
    fake_exec = _stub_run_command_executor(monkeypatch)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "what's on the clipboard?"})
        card = _collect_until(ws, "propose_run_command")[-1]
        assert card.get("sandbox") == "outside" and card["options"] == ["once"], card
        assert "screen-clipboard" in card.get("rules", []) and not card.get("why"), card
        ws.send_json({"type": "cancel_run_command", "call_id": card["call_id"]})
        _collect_until(ws, "stream_end")
    assert fake_exec.calls == []


def test_a_card_never_overtakes_the_tool_call_of_its_step(app_client, monkeypatch):
    """0.1.66-final (spec D1): the window draws a card at the step that is running when it arrives. The tool_call frame goes
    through the socket's queue while the window's own card was sent straight on the socket, so the card could arrive first and
    find no step running. The card waits for what is queued before it."""
    import asyncio
    import server.ws.arslan as arslan_ws

    _enable_shell(app_client, policy="ask_all")
    _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
    _stub_run_command_executor(monkeypatch)

    class _SlowQueue(asyncio.Queue):
        """The socket's queue, drained slowly (a busy loop, a large frame ahead): what makes the race visible."""
        async def get(self):
            item = await super().get()
            await asyncio.sleep(0.05)
            return item

    class _Asyncio:                       # the endpoint's `asyncio`, with only its Queue slowed
        def __getattr__(self, name):
            return _SlowQueue if name == "Queue" else getattr(asyncio, name)

    monkeypatch.setattr(arslan_ws, "asyncio", _Asyncio())
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()  # history
        ws.send_json({"type": "user_message", "content": "check the repo"})
        frames = _collect_until(ws, "propose_run_command")
        types = [f.get("type") for f in frames]
        assert "tool_call" in types, types
        assert types.index("tool_call") < types.index("propose_run_command"), types
        ws.send_json({"type": "cancel_run_command", "call_id": frames[-1]["call_id"]})
        _collect_until(ws, "stream_end")
