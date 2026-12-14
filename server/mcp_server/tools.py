"""The two v1 read-only, METADATA-ONLY inbound MCP tools.

Each wraps an existing read service-seam and returns metadata only — never a run's
output body, a spawn's answer/persona text, or brain content. The no-body golden test
in tests/server/test_mcp_server_tools.py enforces this structurally: adding a body
field here breaks the build. Tools open their own DB session (read at call time so a
monkeypatched maker is honored)."""
from __future__ import annotations

from server.db import session as db_session
from server.db.models import Run
from server.mcp_server import audit
from server.registry import service as registry_service
from server.services import mcp_service

# Metadata projection of a Run row — the spec's fixed field list (spec §4).
# Deliberately EXCLUDES every content/output body: final_output, user_message,
# system_prompt, injected_kb, injected_kb_sources, error_text.
def _run_status(r: Run) -> dict:
    return {
        "run_id": r.id,
        "spawn_name": r.spawn_name,
        "status": r.status,
        "kind": r.kind,
        "model": r.model,
        "provider": r.provider,
        "tokens_in": r.tokens_in,
        "tokens_out": r.tokens_out,
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "ended_at": r.ended_at.isoformat() if r.ended_at else None,
    }


async def list_capabilities() -> dict:
    """Built-in tools, connected MCP servers, and skills. Labels/descriptions only."""
    menu = await registry_service.safe_menu()
    servers = await mcp_service.list_servers()
    result = {
        "builtin_tools": [
            {"key": t["key"], "description": t["description"], "tier": t["tier"]}
            for t in menu["toolsets"]
        ],
        # the legacy status follows the shown state (`mcp_service._to_dict`, final review M-1):
        # `connected` only for a server that is ready in this process
        "mcp_servers": [
            {"label": s.get("label"), "status": s.get("status")} for s in servers
        ],
        "skills": [
            {"key": sk["key"], "description": sk["description"]} for sk in menu["skills"]
        ],
    }
    audit.record(tool="list_capabilities", status="ok")
    return result


async def get_run_status(run_id: int) -> dict:
    """Run status/metadata by run_id.
    Metadata only — never final_output / answer text / trace / injected KB bodies."""
    async with db_session.AsyncSessionLocal() as db:
        r = await db.get(Run, run_id)
        result = _run_status(r) if r is not None else {"found": False, "run_id": run_id}
    audit.record(tool="get_run_status", status="ok")
    return result
