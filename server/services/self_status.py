"""SMART-2 (v0.1.64, docs/plans/0164/SMART-feels-smart.md): what Arslan knows about itself, read live each time the
`my_status` tool runs. Asked "which model are you on / is the sandbox on / what can you reach / what failed", it
answers from this, never from memory or from a folder it guessed on this Mac.

Nothing private leaves here: phones by the name the user gave them (no device id), SSH hosts by their enrolled name
(no address or user), failures by what failed and when (never the command, the file or the error text).
"""
from __future__ import annotations

from sqlalchemy import func, select

from server.db import session as db_session
from server.db.models import ApprovalEvent, ConversationModel, ProviderConfig, Run, RunStep, SshNode
from server.services import permissions, phone_bridge, release_notes, settings_service

FAILURES = 5
NOTES_MAX = 600
#: Where Arslan's own code and plans are: the public repository's main branch. A copy on this Mac may be old or
#: someone's work in progress, so it is not the default answer to "what is planned" or "how does this work"; beta.4
#: (toolcall): a local folder or repository the user points at comes first (run 879 fetched GitHub four times instead).
SOURCE = {
    "repository": "https://github.com/mirzatghayrat/arslan",
    "branch": "main",
    "plans": "docs/plans/ on main (the newest numbered folder is the version being planned)",
    "note": "GitHub main, unless the user points at a local folder or repository: then read that.",
}
#: S5a: the conversation's mode in effect (`permissions.mode_for`).
APPROVALS = {"plan": "plan: it only reads until the user presses Start (commands too: read-only and offline)",
             "ask": "every command asks",
             "ask_risky": "harmless commands run, the rest ask",
             "full_access": "full access: most commands run whatever their rules; an outside (MCP) server's tools that "
                            "may delete or change things, one that says nothing about itself too, ask once per server "
                            "per conversation (until the user answers \"In this conversation\"); money, launchctl, deletes it "
                            "can't place inside the working folder, open, crontab and login items, AppleScript and Shortcuts, changing credential files, outside the sandbox files that "
                            "run later and code a command downloads and runs at once, Hands' sending, sites, a command's connection to a site "
                            "nobody approved, outside the sandbox the network after outside content and the hard rules ask"}
#: v0.1.66-beta.4 (D2): whether a command leaves the sandbox, said as it is: per call, never for a whole conversation.
OUTSIDE = {"asks": "asks each time: only a command the model runs with outside_sandbox leaves it, after the user's "
                   "click on that command's card",
           "full_access": "Full access: runs outside unasked when the model asks for it (outside_sandbox), one call at "
                          "a time; what Full access still asks about (approvals) still asks",
           "plan": "never: in plan mode commands run in the sandbox, read-only and offline",
           "off": "always: the command sandbox is switched off",
           "unavailable": "always: the sandbox can't start on this Mac",
           "sub_session": "never: a sub-session's commands run only in the sandbox; say in your report what the "
                          "commander should run",
           "scheduled": "never in this scheduled task's run: leaving the sandbox needs the user's click and nobody "
                        "can be asked here, so such a command is refused",
           "scheduled_no_sandbox": "never in this scheduled task's run: with the sandbox off or unable to start, a "
                                   "command would run outside it and nobody can be asked, so no command runs at all"}


def _outside(sandbox_on: bool, mode: str, *, sub_session: bool = False, scheduled: bool = False) -> str:
    """`OUTSIDE`'s answer for the sandbox switch and the conversation's mode (`permissions.mode_for`), as the command
    gate decides it: a sub-session's command never leaves (SUB5c, the switch doesn't apply to it), and in a scheduled
    task's fire the outside card has nobody to click it, in every mode (`command_gate._outside_card`), and with no
    sandbox the gate refuses every command there (ASK1-b), so nothing runs outside it either."""
    from server.services import command_sandbox
    if sub_session:
        return OUTSIDE["sub_session"]
    if scheduled:
        return OUTSIDE["scheduled" if sandbox_on and command_sandbox.available() else "scheduled_no_sandbox"]
    if not sandbox_on:
        return OUTSIDE["off"]
    if not command_sandbox.available():
        return OUTSIDE["unavailable"]
    return OUTSIDE[mode] if mode in ("full_access", "plan") else OUTSIDE["asks"]


def _at(moment) -> str:
    return moment.replace(microsecond=0).isoformat() + "Z"


async def _model(db, config_id=None, model=None) -> dict | None:
    query = select(ProviderConfig.provider, ProviderConfig.model)
    query = query.where(ProviderConfig.id == config_id) if config_id is not None else query.where(ProviderConfig.is_primary)
    row = (await db.execute(query.limit(1))).first()
    return None if row is None else {"model": model or row.model, "provider": row.provider}


def _tool_failure(ref: dict) -> str:
    tool, code = ref.get("tool") or "call", ref.get("refused")
    if not code:
        return f"tool {tool} failed"
    # A gate's refusal with no code of its own is stored as "refused" (`RunRecorder._merge_tool_trace`): no "(refused)".
    return f"tool {tool} refused before it ran" + (f" ({code})" if code != "refused" else "")


async def _failures(db) -> list[dict]:
    """The newest failures of three kinds, merged: a tool call that failed, a card that was refused, a run that
    ended in an error."""
    at = func.coalesce(RunStep.started_at, Run.started_at)
    tools = (await db.execute(
        select(RunStep.ref, at).join(Run, Run.id == RunStep.run_id)
        .where(RunStep.kind == "tool_call", RunStep.ref["ok"].as_boolean().is_(False))
        .order_by(at.desc(), RunStep.id.desc()).limit(FAILURES))).all()
    refused = (await db.execute(
        select(ApprovalEvent.kind, ApprovalEvent.decided_by, ApprovalEvent.created_at)
        .where(ApprovalEvent.decision == "deny")
        .order_by(ApprovalEvent.created_at.desc(), ApprovalEvent.id.desc()).limit(FAILURES))).all()
    runs = (await db.execute(
        select(Run.error_kind, Run.started_at).where(Run.error_kind.is_not(None), Run.kind != "replay")
        .order_by(Run.started_at.desc(), Run.id.desc()).limit(FAILURES))).all()
    # RL1: a call refused before it ran (its arguments, a gate) says so, with the refusal's code; it never ran to fail.
    found = ([(when, _tool_failure(ref or {})) for ref, when in tools]
             + [(when, f"refused: {kind} (by {by})") for kind, by, when in refused]
             + [(when, f"run failed: {kind}") for kind, when in runs])
    found.sort(key=lambda item: item[0], reverse=True)
    return [{"what": what, "at": _at(when)} for when, what in found[:FAILURES]]


async def snapshot(conversation_id: str | None = None) -> dict:
    from server.orchestrator import command_gate
    async with db_session.AsyncSessionLocal() as db:
        models = {"chat": await _model(db), "quick_ask": "same as chat"}
        if conversation_id:
            picked = await db.get(ConversationModel, conversation_id)
            if picked is not None and (mine := await _model(db, picked.config_id, picked.model)) is not None:
                models["this_conversation"] = mine
        sandbox_on = await settings_service.terminal_sandbox_enabled(db)
        mode = (await permissions.mode_for(conversation_id)).mode
        safety = {
            "command_sandbox": "on" if sandbox_on else "off",
            # v0.1.66-beta.4 (D2): the switch alone said "on" while a conversation's grant ran every command outside it
            "commands_outside_sandbox": _outside(sandbox_on, mode, sub_session=settings_service.run_sub_folder() != (),
                                                 scheduled=command_gate.fire_runs_commands(conversation_id)),
            "approvals": APPROVALS[mode],
            "local_network_scan": "on" if await settings_service.lan_discovery_enabled(db) else "off",
        }
        hosts = list((await db.execute(select(SshNode.name).order_by(SshNode.name))).scalars())
        failures = await _failures(db)
    hub = phone_bridge.hub
    return {
        "version": release_notes.settings.app_version,
        "whats_new": [{"version": r["version"], "notes": r["notes"][:NOTES_MAX]} for r in release_notes.recent(1)],
        "models": models,
        "safety": safety,
        "reach": {"iphone_bridge": "connected" if hub.connected else "not connected",
                  "phones": [d.get("name") or "iPhone" for d in hub.devices], "ssh_hosts": hosts},
        "recent_failures": failures,
        "source": SOURCE,
    }
