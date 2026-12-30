"""Smoke-harness ASGI app: the REAL production app with exactly ONE seam patched.

`server.services.llm_factory.build_adapter` is replaced with a deterministic,
network-free mock BEFORE `server.main` is imported — every consumer module does
`from server.services.llm_factory import build_adapter` at import time, so the
patch must land first (this file's import order is load-bearing).

Everything else is the true production path: uvicorn boot, the migration chain in
main.py's lifespan, the /ws/arslan WebSocket, the router, persistence.

Run (scripts/smoke_main_link.py does this for you):
    ARSLAN_DATA_DIR=<tmp> .venv/bin/python -m uvicorn scripts.smoke_app:app --port <p>

A marker word in a message plays a state (for work on the UI: run scripts/companion_smoke_app.py). The rest of the
message is free, and the next message without a marker gets the ordinary reply:
    UI_FAILED_TURN  the model request is refused with a 400: the turn fails with no answer
    UI_CARD_WAIT    a command (`mkdir -p ui-card-demo`, in the working folder) asks to leave the sandbox: its card
                    waits, up to 30 minutes, until it is answered
    UI_SLOW_STEP    a command runs for ARSLAN_SMOKE_STEP_SECONDS (default 60), then the answer comes
    UI_FAILED_STEP  three steps, the second one fails (`ls no-such-folder`), then the answer comes
    UI_BG_JOB       a background job of ARSLAN_SMOKE_JOB_SECONDS (default 8); needs ARSLAN_SMOKE_BACKGROUND=1
    UI_BROKEN_FILE  the reply links a file that is missing; needs ARSLAN_SMOKE_VALIDATION=1
"""
from __future__ import annotations

import os

# --- 1. patch the adapter factory BEFORE any server module imports it ---------
from server.services import llm_factory  # noqa: E402  (only import that may precede the patch)

SMOKE_REPLY = "SMOKE_REPLY_OK — deterministic answer from the smoke adapter."
ROUTER_JSON = '{"action": "answer", "reason": "smoke: deterministic answer turn"}'
_SLOW = int(os.environ.get("ARSLAN_SMOKE_STEP_SECONDS", "60"))
#: The steps each marker plays before the reply. Every command only looks, waits, or makes one folder in the working folder.
STEPS = {
    "UI_FAILED_TURN": [],
    "UI_CARD_WAIT": [("run_command", {"command": "mkdir -p ui-card-demo", "outside_sandbox": True,
                                      "why": "Make a demo folder, to show a card that waits"})],
    "UI_SLOW_STEP": [("run_command", {"command": f"sleep {_SLOW}", "timeout_s": _SLOW + 30,
                                      "why": "Wait a while, to show a step in progress"})],
    "UI_FAILED_STEP": [("list_dir", {"path": "."}),
                       ("run_command", {"command": "ls no-such-folder", "why": "Look in a folder that isn't there"}),
                       ("search_files", {"query": "demo"})],
}


class _SmokeAdapter:
    """Mirrors tests/server/conftest.MockAdapter's surface (chat + chat_stream).

    role="router" gets valid router JSON → a clean persisted "answer" decision;
    every other role gets plain text (JSON-parsing side consumers like
    storage-intent/titler fail-open by design — the main link is what we assert).
    """

    def __init__(self, role: str | None):
        self._role = role
        self._marker: str | None = None       # this turn's (an adapter is built for each turn)
        self._played = 0

    def _state(self, user):
        """The next step of the state this turn's message names, or None."""
        from arslan.models import LLMResponse
        if self._marker is None:
            self._marker = next((marker for marker in STEPS if marker in str(user)), "")
        if self._marker == "UI_FAILED_TURN":
            import httpx
            request = httpx.Request("POST", "http://127.0.0.1/v1/chat/completions")
            raise httpx.HTTPStatusError("400 Bad Request: the request has an unsupported field", request=request,
                                        response=httpx.Response(400, request=request))
        steps = STEPS.get(self._marker, [])[self._played:]
        if not steps:
            return None
        self._played += 1
        name, arguments = steps[0]
        return LLMResponse(content="", usage={}, tool_calls=[{
            "id": f"synthetic-{self._played}", "type": "function",
            "function": {"name": name, "arguments": arguments}}])

    async def chat(self, system, user, history=None, tools=None, temperature=0.7):  # noqa: ANN001
        from arslan.models import LLMResponse
        if os.environ.get("ARSLAN_SMOKE_VALIDATION") == "1":
            self._broken_fixture = getattr(self, "_broken_fixture", False) or "UI_BROKEN_FILE" in str(user)
            if self._broken_fixture:
                return LLMResponse(content="[Synthetic missing file](/api/v1/runs/999/artifacts/run_999_missing.pdf)",
                                   tool_calls=[], usage={})
        if os.environ.get("ARSLAN_SMOKE_BACKGROUND") == "1" and self._role != "router":
            # 0.1.42 UI harness: "UI_BG_JOB" starts a background job; the job
            # itself takes ARSLAN_SMOKE_JOB_SECONDS so its live card can be seen.
            if "work in the BACKGROUND" in system:
                import asyncio
                await asyncio.sleep(float(os.environ.get("ARSLAN_SMOKE_JOB_SECONDS", "8")))
                return LLMResponse(content="整理完成：已把合成笔记归成三节（结论、依据、待办）。UI_BG_DONE",
                                   tool_calls=[], usage={})
            started = any("start_background_work" in str(turn) for turn in history or [])
            if ("UI_BG_JOB" in str(user) and not started and tools and
                    any(item.get("function", {}).get("name") == "start_background_work" for item in tools)):
                return LLMResponse(content="", usage={}, tool_calls=[{
                    "id": "synthetic-background", "type": "function", "function": {
                        "name": "start_background_work", "arguments": {
                            "goal": "把合成笔记整理成一份三节报告",
                            "criteria": [{"kind": "mentions", "target": "UI_BG_DONE",
                                          "description": "报告写明已完成"}]}}}])
            if started:
                return LLMResponse(content="好，我在后台整理，完成标准在卡片上。你可以接着聊别的。",
                                   tool_calls=[], usage={})
        if tools and self._role != "router" and (step := self._state(user)) is not None:
            return step
        content = ROUTER_JSON if self._role == "router" else SMOKE_REPLY
        return LLMResponse(content=content, tool_calls=[], usage={})

    async def chat_stream(self, system, user, history=None, tools=None, temperature=0.7):  # noqa: ANN001
        yield ROUTER_JSON if self._role == "router" else SMOKE_REPLY


async def _smoke_build_adapter(role: str | None = None):
    return _SmokeAdapter(role)


llm_factory.build_adapter = _smoke_build_adapter

# --- 2. only now import the real app (consumers bind the patched factory) -----
from server.main import create_app  # noqa: E402

app = create_app()
