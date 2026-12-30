"""The gate in front of `run_command` (LOOP1 c2), in the order it has always asked: what never runs, leaving the sandbox,
the command's own card, then the network after outside content. Since S2a-3 step 3 a command whose only rule is
`unreadable` runs offline in the sandbox with no card where it can (`_runs_offline_unread`). `check` answers with the
refusal the model reads, or with what it settled for the execute stage."""
from __future__ import annotations

import asyncio

import contextlib
import contextvars
import os
import re
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path

from server.orchestrator.tool_gates import _not_run, _unattended
from server.orchestrator.turn_state import ToolTurn


#: The user's yes to a command's `write_also` card, by the whole call (`CommandPlan.yes`), kept while its runs fail: True, or
#: the background task whose end tells. In memory, for one turn (`tool_loop.run_native`); any no ends it (`_run_tool`).
FOLDER_YES: ContextVar[dict | None] = ContextVar("command_gate_folder_yes", default=None)
#: S5a: the conversation whose command `check` is deciding, for `_asks_for_everything` (and the command card that
#: `check` asks through, `command_confirm`). Set for the length of `check`; None outside it (the default mode).
_CONVERSATION: ContextVar[str | None] = ContextVar("command_gate_conversation", default=None)


async def _asks_for_everything() -> bool:
    """The conversation runs in "Ask every step" (S5a): its own choice, or "Ask only when risky" falling back to it
    (`permissions.mode_for`, which saves this run's folder first to know whether undo holds). Unknown counts as yes
    (then nothing runs unasked).

    A scheduled task's own fire (ASK1-b) reads the mode of the conversation the task runs in (its own, else the
    default). There "Full access" is no wider than "Ask only when risky", with the same fallbacks: with nobody to ask,
    a mode never answers for the run, so the fire's ceiling stays ASK1-b's (the merge of #890 into S5a-1)."""
    from server.services import permissions
    try:
        conversation_id = _CONVERSATION.get()
        state = await permissions.mode_for(conversation_id, check_save=True)
        if state.mode == "full_access" and fire_runs_commands(conversation_id):
            return bool(await permissions._fallback(True))
        return state.mode == "ask"
    except Exception:  # noqa: BLE001 — fails closed: unreadable means ask for every command
        return True


async def _full_access() -> bool:
    """T3: the conversation runs in "Full access" now (`permissions.mode_for`, after its fallbacks). Not for a scheduled
    task's own fire, where Full access is no wider than "Ask only when risky" (ASK1-b). Unknown counts as no."""
    from server.services import permissions
    try:
        conversation_id = _CONVERSATION.get()
        if fire_runs_commands(conversation_id):
            return False
        return (await permissions.mode_for(conversation_id)).mode == "full_access"
    except Exception:  # noqa: BLE001 — fails closed: unknown keeps the card
        return False


async def _chose_ask_every_step(conversation_id: str | None) -> bool:
    """Whether "Ask every step" is the conversation's chosen mode, not "Ask only when risky" falling back to it (a
    fire's note says where to switch only for the user's own choice). Unknown counts as yes."""
    from server.services import permissions
    try:
        return (await permissions.mode_for(conversation_id)).chosen == "ask"
    except Exception:  # noqa: BLE001 — the note only; the refusal is already decided
        return True


def _nobody_to_ask(confirm_command) -> bool:
    """A run with no card callback and no card surface: a scheduled fire, the heartbeat, a sub-session's turn with
    nobody to ask."""
    from server.services import permissions
    return confirm_command is None and permissions.current_asker() is None


#: ASK1-b (v0.1.64): the conversation of the scheduled task's fire running now, set by `scheduler._fire` only (never
#: for the heartbeat). The gate reads it, not `_nobody_to_ask`, which is wider.
_FIRE: contextvars.ContextVar[str | None] = contextvars.ContextVar("scheduled_fire", default=None)
#: ASK1-b: whether a fire's commands may write in Arslan's own folder. False cuts a fire back to read-only commands:
#: they start in the run's temp folder, the only place besides the cache they can write (`executors.RunCommand`).
_FIRE_WRITES = True


@contextlib.contextmanager
def scheduled_fire(conversation_id: str):
    token = _FIRE.set(conversation_id)
    try:
        yield
    finally:
        _FIRE.reset(token)


def fire_runs_commands(conversation_id: str | None) -> bool:
    """A scheduled task's own fire: its turn, in its own conversation, with nobody to ask and not a sub-session."""
    from server.services import permissions, settings_service
    return (conversation_id is not None and _FIRE.get() == conversation_id and permissions.current_asker() is None
            and settings_service.run_sub_folder() == ())


def refuses_commands(confirm_command, conversation_id: str | None) -> bool:
    """A run with nobody to ask that isn't a scheduled task's own fire runs no command."""
    return _nobody_to_ask(confirm_command) and not fire_runs_commands(conversation_id)


#: What the model is told when a run with nobody to ask that isn't a scheduled task's own fire names run_command.
SCHEDULED_COMMAND_NOTE = ("This run doesn't run commands: nobody is there to approve them. Save what you found with "
                          "write_file (it writes in Arslan's own folder), or tell the user what to run themselves.")
#: ASK1-b: what a fire is told when a command that would ask was refused and listed.
FIRE_REFUSED_NOTE = ("A scheduled run runs only commands that need no OK, inside the sandbox; this one was refused and "
                     "listed under the task on the user's Scheduled page. Do the rest without it, or say what to run.")
#: ASK1-b: under "Ask every step" (S5a) every command of a fire is refused; this says where to switch: this
#: conversation's own mode button by its input, or the default's control in Settings. Since v0.1.67 "Ask every step"
#: can't be chosen: it was kept from before, or stands in for a mode that can't be read.
FIRE_ASK_ALL_NOTE = ("This conversation asks before every step, so a scheduled run runs no commands. To let "
                     "scheduled runs run commands in the sandbox, the user can pick “Ask only when risky” from the mode "
                     "button by this conversation's input, or, if it has no mode of its own, in Settings › Permissions "
                     "› New chats start in › “Ask only when risky”. The window no longer offers "
                     "“Ask every step”, so it can't be picked again after that.")


async def fire_sandbox_refused(command: str) -> str:
    """ASK1-b G2: a fire's command whose sandbox went after the gate (switched off, or seatbelt can't start or gave no
    wrapper) is refused and listed under the fire's conversation, as the no-sandbox card would have read. What the
    model is told."""
    from server.services import approvals
    return await _unattended("a scheduled run's command runs only in the sandbox, which is switched off or can't start "
                             "now", approvals._command_request(command, [], None, unsandboxed=True), _FIRE.get())


async def _scheduled_command_refused(args: dict, conversation_id: str | None) -> dict:
    """The refusal of a command in a run with nobody to ask that isn't a scheduled task's own fire, listed as the
    card would have read under "ask for every command" (U14 c): policy, deny, no "Always"."""
    from server.services import approvals, terminal_policy
    command = terminal_policy.as_shell(args.get("command"), args.get("argv"))
    # R5: the tool loop answers with this before any gate or executor, so nothing ran.
    return {"ok": False, "executed": False, "error": await _unattended("this run runs no commands",
                                                    approvals._command_request(command, [], None, ask_all=True),
                                                    conversation_id),
            "note": SCHEDULED_COMMAND_NOTE}


#: v0.1.66: what the model reads for launchctl in the sandbox. An acting verb the reader reads goes straight to the card
#: that leaves the sandbox (S1-R1, `ROUTER_RULES`, which replaced #1052's refusal before any card); terminal_exec adds
#: RAN_NOTE, then NOTE, to the notes of a run the kernel refused it in (a spelling the reader doesn't read), where other
#: parts of the command may have run.
LAUNCHCTL_RAN_NOTE = ("launchctl doesn't start inside the sandbox (launchd would change its own state for it), so the "
                      "launchctl part of this command failed; other parts of it may have run.")
LAUNCHCTL_NOTE = ("If the user's request needs it, run the same command again with outside_sandbox: true and a why; "
                  "launchctl starts outside the sandbox only when the user clicks that command's own card. In a "
                  "sub-session or an unattended run there is no card to ask on: tell the user what to run instead.")
#: v0.1.66 (the user's decision of 2026-12-01): terminal_exec's note when the outside floor refused launchctl, in a run
#: let out with no click on its own card (Full access's yes, or a stored grant).
LAUNCHCTL_CLICK_NOTE = ("launchctl starts outside the sandbox only when the user clicks this command's own card, and "
                        "this run was let out without that click (Full access, or a stored permission). The launchctl "
                        "part of this command failed; other parts of it may have run. Tell the user what to run, or "
                        "that this step needs their click.")


#: B5 (v0.1.66): what the model reads in plan mode. A command runs only where it needs no OK (read outside the sandbox,
#: so a program that hands its work to a macOS service asks), read-only and offline in the sandbox; anything else is
#: refused before any card (ASKS, NO_SANDBOX: nothing ran), and a run that failed is told plan mode may be why (RAN).
PLAN_ASKS = ("Plan mode: this command would need the user's OK ({why}), so it was not run. Nothing ran. In plan mode "
             "only commands that need no OK run, read-only and offline. Put this step in the plan; the user presses "
             "Start to carry it out.")
PLAN_NO_SANDBOX = ("Plan mode runs commands only read-only and offline in the sandbox, and {why}. Nothing ran. Put "
                   "this step in the plan; the user presses Start to carry it out.")
PLAN_RAN_NOTE = ("Plan mode: commands run read-only and offline in the sandbox (only the run's temp folder can be "
                 "written), which may be why this one failed: it can't change files elsewhere or reach the network. "
                 "Put any change in the plan; the user presses Start to carry it out.")


def _outside_request(command: str, title: str = ""):
    """S4a: what running `command` outside the sandbox asks (`outside` / `*`). Since v0.1.66-beta.4 (D2) the kind is
    once only (`permissions._ONCE_ONLY`): the card lets this one command out, never the conversation's later ones.
    `title`, where it is shown (SMART-8): its plain purpose."""
    from server.services import permissions
    old = f"Run `{command[:80]}` outside the sandbox?"
    return permissions.Request(kind="outside", target="*", detail=command, title=title or old,
                               model_title=old if title else "", mark_only=False)     # asked for, or routed by its rules


async def _outside_grant(conversation_id: str | None, command: str):
    """S4a: this conversation's stored grant to run its commands outside the sandbox (`permissions.standing`,
    which finds nothing where nobody can be asked), or None. No ledger row yet: `note_standing` writes it.

    v0.1.66-beta.4 (the user's decision D2): always None. "outside" is once only now, so `standing` finds no grant for
    it, a stored one included (ignored where it is read, not deleted), and leaving the sandbox is per call, as in Claude
    Code: the call's own card (`_outside_card`), or under Full access the mode's yes for that call. What follows a
    found grant here (`by_grant`, read again at execute in `tool_execute`) no longer runs; the stored rows stay retired
    even if "outside" leaves `_ONCE_ONLY` (`permission_store.RETIRED_KINDS`). Remove that path in 0.1.67 with the
    follow-up PR, with tests/server/pre_d2.py."""
    from server.services import background_jobs, permissions
    return await permissions.standing(_outside_request(command), permissions.Context(
        conversation_id, job_id=background_jobs._inside_job.get()))


async def _network_after_outside_content(command: str, args: dict, *, sandbox_on: bool, run_outside: bool,
                                         unwrapped: bool, conversation_id: str | None) -> dict:
    """S2a-1 piece 2. After this turn read outside content (a page, a file, an MCP tool), a command
    outside the sandbox runs offline under the kernel's rule, which the minimal profile carries (card, piece 4; the
    internal review's case: a script refused inside for reading a secret, let out by its outside card, must
    not get the network with it). One that reaches the network (by its text, or the model's `network: true`)
    asks first, this time only: the user's secrets are readable there (a stored grant does not count).
    The island never answers it. With nobody to ask: offline. An approved plain
    osascript (U11) runs with no wrapper and is not a network command; an approved bare Shortcut asks for
    the network, this time only, and does not run without it. Where seatbelt cannot start nothing is
    wrapped, so only the card holds.

    NET-a: in the sandbox a command stays online, through the proxy that judges each site it reaches (net_policy), with
    no card here. Not a scheduled task's own fire (ASK1-b, ⓪Plan's ruling): after outside content (a page its turn read, or an
    `outside_seen` task's prompt carried in marked) it stays offline, as above with nobody to ask. Nobody is there to
    answer a site's card, and a site the creating turn read but the prompt doesn't name would pass the proxy as unknown.

    Its cards say `mark_only`: without the mark none of this is judged, and none comes.

    Returns {"offline": bool, "note": str} or {"refused": model text}."""
    from server.orchestrator import untrusted as _untrusted
    from server.services import approvals, background_jobs, command_sandbox, permissions, task_service, terminal_exec
    if not _untrusted.external_seen():
        return {}
    if unwrapped:
        # ⓪Plan's S-gate review: a bare osascript (one of four apps, no URL) is not a network command,
        # but a Shortcut can do anything, the network included, and a bare run has no offline rule. It
        # asks first, this time only; with nobody to ask, or on a no, it does not run.
        if not task_service.bare_shortcut(command):
            return {}
        from server.services import card_purpose
        why = str(args.get("why") or "").strip()[:300]
        # SMART-8: the title is the command's plain purpose (the iPhone's heading). Never the model's `why` (#689
        # review 3): the Mac's action card shows the title as the server's own words under it.
        request = permissions.Request(
            kind="network", target="network:*", title=card_purpose.phrase(
                command, lang=await card_purpose.language(), network=True),
            model_title=f"Let the Shortcut `{command[:80]}` use the network?",
            detail=command, why=why, conversation_ok=False, once_only=True, mark_only=True)
        if permissions.current_asker() is None:
            return {"refused": await _unattended("", request, conversation_id)}
        decision = await permissions.decide(request, permissions.Context(
            conversation_id, job_id=background_jobs._inside_job.get()))
        return {} if decision.allowed else {
            "refused": decision.model_text or "the user did not allow this Shortcut to use the network",
            **approvals.unanswered()}
    wrapped = command_sandbox.available()
    inside = sandbox_on and not run_outside and wrapped
    # NET-a: online in the sandbox, judged at the proxy; a scheduled fire stays offline below (ASK1-b, the docstring).
    if inside and not fire_runs_commands(conversation_id):
        return {}
    if terminal_exec.OFFLINE.get() or not (args.get("network") is True or _untrusted.reaches_network(command)
                                           # v0.1.69: nor while wrapping up. No click on the command's card gave the
                                           # network, so the floor holds launchctl: a yes here would change nothing.
                                           or _hands_work_over(command, launchctl=not wrapped)):
        return {"offline": True} if wrapped else {}
    if wrapped and permissions.current_asker() is None:
        return {"offline": True, "note": "ran without network: this turn read outside content, and there was "
                                         "nobody to allow the network for it"}
    from server.services import card_purpose
    why = str(args.get("why") or "").strip()[:300]
    decision = await permissions.decide(permissions.Request(   # SMART-8: the plain purpose, never `why` (as above)
        kind="network", target="network:*", title=card_purpose.phrase(
            command, lang=await card_purpose.language(), network=True), detail=command,
        model_title=f"Let `{command[:80]}` use the network?", why=why, conversation_ok=False, once_only=True, mark_only=True),
        permissions.Context(conversation_id, job_id=background_jobs._inside_job.get()))
    if decision.allowed:
        return {}
    return {"refused": decision.model_text or "the user did not allow this command to use the network",
            **approvals.unanswered()}


def _hands_work_over(command: str, *, launchctl: bool = True) -> bool:
    """v0.1.69: this command, about to run outside the sandbox after outside content, asks for the network from the
    start (`terminal_policy.hands_work_over`): on its own card, or alone where no click on that card answers (a stored
    yes, the mode's). With nobody to ask it runs with the network off, and the plain note says so."""
    from server.services import permissions, terminal_policy
    return permissions.current_asker() is not None and terminal_policy.hands_work_over(command, launchctl=launchctl)


def _network_card_due(command: str, args: dict, *, sandboxed: bool = False) -> bool:
    """S2a-2: whether `_network_after_outside_content` would ask for the network, known before the
    command's own card, so that card asks for both (one card, not two). A click on it stands for the
    network this time; a grant or rule that answers it does not, and the network card still comes.
    NET-a: `sandboxed`, the command runs in the sandbox, where the proxy judges each site and nothing asks here.
    v0.1.69: never while wrapping up, when commands run with the network off whatever a card answered."""
    from server.orchestrator import untrusted as _untrusted
    from server.services import task_service, terminal_exec
    if not _untrusted.external_seen():
        return False
    if task_service.unwrapped_once(command):
        return task_service.bare_shortcut(command)       # a bare osascript is not a network command
    return not sandboxed and not terminal_exec.OFFLINE.get() and (
        args.get("network") is True or _untrusted.reaches_network(command) or _hands_work_over(command))


def _bare_once(command: str, *, by_user: bool, cwd=None) -> tuple[bool, bool]:
    """S2a-1 piece 4, decision U11: (run with no wrapper, kept wrapped) for an approved command. Only
    a command with an Apple Events or Shortcuts rule, approved by the user's click on its card (a
    once-only card: no grant or rule ever answers it), and one plain call runs bare, this once.
    Approved but not plain (a script that acts beyond its app): kept under the sandbox's profiles."""
    from server.services import task_service, terminal_policy
    if not (by_user and terminal_policy.ask_rules(command, cwd=cwd) & terminal_policy.BARE_RULES):
        return False, False
    bare = task_service.unwrapped_once(command)
    return bare, not bare


async def _sandbox_enabled() -> bool:
    """Settings › Permissions › "Keep commands in the sandbox" (0.1.51 P3), default on."""
    from server.db import session as db_session
    from server.services import settings_service
    try:
        async with db_session.AsyncSessionLocal() as db:
            return await settings_service.terminal_sandbox_enabled(db)
    except Exception:  # noqa: BLE001 — unreadable means the default: sandboxed
        return True


async def _folder_for_run(db):
    """Where this run's commands start, as the executor reads it: a scheduled fire, with nobody to ask, works in Arslan's
    own folder (`executors.RunCommand`), any other run in `workspace_dir_for_run` (SUB5c: a sub-session's own). The
    other runs with nobody to ask never reach the gate (`refuses_commands`)."""
    from server.services import permissions, settings_service
    if _FIRE.get() is not None and permissions.current_asker() is None and settings_service.run_sub_folder() == ():
        return settings_service.default_workspace().resolve()
    return await settings_service.workspace_dir_for_run(db)


async def _work_folder_holds_home() -> bool:
    """S2a-3 step 3 (⓪Plan's ruling 7): whether the working folder is the home folder or holds it, read on every
    call. There the sandbox may write all of home, so an unread command asks instead of running with no card. Compared
    case-insensitively (the default macOS disk ignores case). No folder, or one that cannot be read, counts as yes."""
    return await _where_the_work_folder_is() != "elsewhere"


async def _where_the_work_folder_is() -> str | None:
    """"home" (the working folder is home or holds it), "elsewhere", or None when it can't be told (no folder, or one
    that can't be read). T3 lifts the card only for "home" under Full access: unknown still asks (the cloud audit of
    #1303 kept that branch fail-closed: an unknown folder may be anything, `/` included)."""
    from pathlib import Path
    from server.db import session as db_session
    try:
        async with db_session.AsyncSessionLocal() as db:
            folder = await _folder_for_run(db)     # SUB5c: where this run's commands write
        if folder is None:
            return None
        home = [part.casefold() for part in Path.home().resolve().parts]
        work = [part.casefold() for part in Path(folder).resolve().parts]
        return "home" if home[:len(work)] == work else "elsewhere"
    except Exception:  # noqa: BLE001 — fails closed: unknown means it may hold home, so the command asks
        return None


async def run_folder():
    """S2a-3 step 4b: the folder this run's command starts in, read as the executor reads it (`workspace_dir_for_run`),
    so the policy follows a change of folder from there. The gate, its card and the island read this one folder. None
    when it can't be read: the policy then reads the text alone, as before."""
    from server.db import session as db_session
    try:
        async with db_session.AsyncSessionLocal() as db:
            return await _folder_for_run(db)
    except Exception:  # noqa: BLE001 — unknown reads as before step 4b (no folder)
        return None


#: S2a-3 step 3: what the model reads when an unread command ran offline in the sandbox with no card.
OFFLINE_UNREAD_NOTE = ("ran offline in the sandbox: Arslan can't fully read this command ({why}), so it ran with no "
                       "network and no card. If it needs the network, call run_command again with network: true; "
                       "the user is asked first.")
#: v0.1.66 (loosening 2): what the model reads when an unread command ran online, judged by destination.
UNREAD_ONLINE_NOTE = ("ran in the sandbox with no card, online through Arslan's proxy: Arslan can't fully read this "
                      "command ({why}), so it may reach only sites the user approved (Settings › Permissions › Sites commands may always reach, "
                      "sites named in this conversation, remembered sites) and a few built-in download hosts. Any "
                      "other site it tried is refused, and the user is asked about it after the run. Servers on this Mac (localhost, 127.0.0.1, ::1), "
                      "such as a dev server or a local database, it can reach, except Arslan's own ports and a proxy "
                      "set in the Mac's settings.")
#: #1149 review: what the model reads instead when such a command ran offline after all: Arslan's proxy couldn't start,
#: or the ports it closes on this Mac (its own, the Mac's proxies) couldn't be read (closed, not open).
UNREAD_FELL_OFFLINE_NOTE = ("ran offline in the sandbox, with no card: Arslan can't fully read this command, and it "
                            "couldn't start its proxy or read which ports on this Mac to close, so the command had no "
                            "network. A network error in its output is that, not the site.")
#: The follow-up to #1149 (audit P2-3): the same, for a command Arslan reads.
FELL_OFFLINE_NOTE = ("ran offline in the sandbox: Arslan couldn't start its proxy or read which ports on this Mac to "
                     "close, so the command had no network. A network error in its output is that, not the site.")


async def _unread_goes_online(d) -> bool:
    """v0.1.66 (the restriction review's loosening 2, docs/plans/0166/unread-commands-online.md): an unread command
    with no card runs online, judged by destination (`net_policy.Run.unread`), where a card can follow its run:
    someone can be asked (not a scheduled fire), and it isn't a sub-session's. Plan
    mode stays offline on its own path (B5's read-only plan); so does wrap-up (#1104 review: its offline mark,
    `terminal_exec.OFFLINE`, is read here, so the gate doesn't say it ran online). A scheduled fire has nobody to ask."""
    from server.services import permissions, terminal_exec
    return not d.own and permissions.current_asker() is not None and not terminal_exec.OFFLINE.get()


async def _runs_offline_unread(rules, args: dict, verdict, *, confined: bool, outside_grant,
                               online: bool = False, can_ask: bool = True) -> bool:
    """S2a-3 step 3 (design point 1): a command whose only rule is `unreadable` runs in the sandbox, offline, with no
    card, when all of these hold: the sandbox is on and can start; no "ask for every command"; the working folder is
    not home and does not hold it; the call has no `network: true` (that call gets today's card); and the
    conversation has no grant to leave the sandbox (⓪Plan's ruling 2: then it gets a card). A background job with no
    card callback takes this branch too (ruling 5).

    T3 (v0.1.66-beta.4, the user's decision of 2026-12-12, "Full access = the trust model"): under Full access the
    working folder holding home no longer brings the card back. There a command Arslan reads already runs in the
    sandbox with no card, writing all of home as this one would; the card only made Full access ask what it trusts
    (29 such cards in the user's data). Everything else here still holds under Full access: in the sandbox, the
    network as for any unread command (judged by destination, or offline), `network: true` where it can't go online
    keeps its card, a named rule beside `unreadable`, leaving the sandbox, or no sandbox still asks, and so does a
    working folder that can't be told (`_where_the_work_folder_is`)."""
    from server.services import terminal_policy
    # Hidden option commands intentionally share this shortcut: the sandbox kernel bounds their offline run.
    # v0.1.66 (the audit): where it can go online, `network: true` takes the same path (the flag never makes it worse);
    # so it does with nobody to ask (#1104 review), where its card would only be refused: it runs offline as without it
    return (verdict.level == "ask" and rules == {terminal_policy.UNREADABLE}
            and confined and outside_grant is None
            and (online or args.get("network") is not True or not can_ask)
            and not await _asks_for_everything() and await _no_card_for_where_it_writes())


async def _no_card_for_where_it_writes() -> bool:
    """`_runs_offline_unread`'s folder condition: a working folder that doesn't hold home; under Full access (T3) one
    that does too, but never one that can't be told, which asks in every mode."""
    if not await _work_folder_holds_home():
        return True
    return await _full_access() and await _where_the_work_folder_is() == "home"


def _git_config_request(name: str | None = "git", command: str = "", why: str = ""):
    """HR-1b: one card for one name (`git_config_lift.program`), for this conversation only, whichever the working folder
    is when a command runs. Git's yes is stored under `*`, as every one was before v0.1.69; another program's under its
    name. None: this one line, asked for each time."""
    from server.services import git_config_lift, permissions
    git = name == git_config_lift.GIT
    who = "git" if git else name or "this command"
    how_long = "For the rest of this conversation" if name else "This time only"
    may = "git commands in the sandbox may" if git else f"{who} and what it starts may, in the sandbox,"
    unchecked = "" if git else (f" This yes covers {who} for this conversation, and" if name else ""
                                ) + " Arslan doesn't check what it runs."
    return permissions.Request(
        kind="git_config", target="*" if git else name or "(no name)", once_only=name is None,
        title=f"Let {who} update this repository's settings?",
        detail=(f"{command}\n\n" if name is None else "") + (
                f"{how_long}, {may} change the git settings of the repositories in the working folder, and "
                f"{'git ' if git else ''}can make new repositories there (clone, init). That includes settings that name a "
                "program git runs later (core.hooksPath, core.fsmonitor, hooks set in the settings, filters, aliases): "
                "Arslan doesn't put any back. Commands still can't write .git/hooks, but a hooks folder a setting points "
                f"somewhere else isn't held.{unchecked}"),
        model_title=f"Let {who} update this repository's settings (git_config) "
                    + ("in this conversation?" if name else "this time?"), why=why)


async def _has_to_run_alone(d: _Draft, args: dict, conversation_id: str | None) -> dict | None:
    """v0.1.69 (rule 3): a command under the git_config permission, or with an app's folder to open once, doesn't start
    beside one Arslan can't read. The refusal comes before any card here, and again as the command starts
    (`background_tasks.beside`), or None."""
    from server.services import background_jobs, background_tasks, git_config_lift, permissions
    refused = background_tasks.beside("run_command", conversation_id, "git_config")
    if refused is None or not d.confined or d.run_outside or d.wants_out:       # nothing runs, or it has neither there
        return None
    if args.get("git_config") is True:
        return refused
    if args.get("app_data_once") is not None:
        return background_tasks.beside("run_command", conversation_id, "app_data")
    name = git_config_lift.program(d.command, d.cwd)
    if not name:
        return None
    try:
        stored = await permissions.standing(_git_config_request(name), permissions.Context(
            conversation_id, job_id=background_jobs._inside_job.get()))
    except Exception:  # noqa: BLE001 — as `_git_config` reads it: no grant, so the command isn't under it
        stored = None
    return refused if stored is not None else None


async def _git_config(args: dict, conversation_id: str | None, command: str, cwd=None) -> bool | dict:
    """HR-1b: whether this command runs under a git_config grant, or the refusal the model reads. v0.1.69: a yes is to
    one name, git's or another program's, and stands with no card for a command where only that program counts
    (`git_config_lift.program`; a failed lookup is no yes). Otherwise `git_config: true` with a why asks: one card."""
    from server.orchestrator import untrusted as _untrusted
    from server.services import approvals, background_jobs, git_config_lift, permissions
    context = permissions.Context(conversation_id, job_id=background_jobs._inside_job.get())
    name = git_config_lift.program(command, cwd)
    if name == "":
        return False                    # nothing in it could write them
    request = _git_config_request(name, command)
    try:
        found = await permissions.standing(request, context)
    except Exception:  # noqa: BLE001 — fails closed: no grant read means the configs stay held
        found = None
    if found is not None:
        await permissions.note_standing(request, context, found)
        return True
    if args.get("git_config") is not True:
        return False
    why = _untrusted.clean_name(args.get("why"), 300)
    if not why:
        return {"ok": False, "external": False, "executed": False,
                "error": "git_config needs a why: one short sentence on why git has to update this repository's "
                         "settings. The user reads it on the card."}
    decision = await permissions.decide(replace(request, why=why), context)
    if decision.allowed:
        return True
    return {"ok": False, "error": decision.model_text or "the user did not let this command update this repository's settings",
            **approvals.unanswered()}


#: HR-2b: a `git add` or `git commit` in the text, generously (a false positive is one more card in a marked
#: conversation only). Not across `;`, `&` or `|`, so `git status; echo commit` isn't one.
_ADD_OR_COMMIT = re.compile(r"(?<![\w.-])git(?![\w.])[^\n;&|]*?\s(?:add|commit)(?![\w-])")


async def _git_refused_card(command: str, conversation_id: str | None) -> dict | None:
    """HR-2b: after git's refusal lines named a held file in this conversation (`command_sandbox.GIT_REFUSED_IN`),
    its next `git add` or `git commit` asks first: one card, this time only (kind `git_refused`, never automatic; the
    island never answers it; with nobody to ask it is refused and listed in the Inbox). The risk it names: a commit
    over a half-updated tree. The user's answer, yes or no, clears the mark. None: it runs."""
    from server.services import approvals, background_jobs, command_sandbox, permissions
    key = conversation_id or ""
    if key not in command_sandbox.GIT_REFUSED_IN or not _ADD_OR_COMMIT.search(command):
        return None
    request = permissions.Request(
        kind="git_refused", target="git_refused:*", title="Some files weren't updated last time. Check git status?",
        detail=(f"{command[:300]}\n\nAn earlier git command in this conversation couldn't update some files (the "
                "sandbox held them), so the tree may be half updated. Check `git status` before adding or committing."),
        model_title="Run git add or commit after an earlier git command left some files not updated?",
        conversation_ok=False, once_only=True)
    decision = await permissions.decide(request, permissions.Context(
        conversation_id, job_id=background_jobs._inside_job.get()))
    if decision.by == "user":
        command_sandbox.GIT_REFUSED_IN.discard(key)
    if decision.allowed:
        return None
    return {"ok": False, "error": decision.model_text or "the user did not let git add or commit yet: an earlier git "
                                                          "command left some files not updated; check git status",
            **approvals.unanswered()}


@dataclass(frozen=True, slots=True)
class GateReadings:
    """v0.1.66 (the read-twice follow-up, the audit's shape): the settings the gate decided a command's cards, floor and
    holds by, as it read them. The executor reads them again as the command starts (`changed`); one that reads
    differently means nothing runs (`executors.RunCommand`, code `setting_changed`). A setting found later to be read
    twice is one more field here, not a new mechanism."""
    sandbox_on: bool                # the sandbox switch
    folder: str | None              # the work folder (`run_folder`); None when it couldn't be read
    mode: str                       # the permission mode the conversation chose (`permissions._chosen`)

    async def changed(self, *, sandboxed: bool, folder, conversation_id: str | None, in_sub: bool,
                      interactive: bool) -> str:
        """The first field read differently now, or "". A sub-session always runs in the sandbox, so its switch isn't
        compared; the work folder is compared only for a run with someone to ask (a fire works in its own folder)."""
        from pathlib import Path
        from server.services import permissions
        if not in_sub and self.sandbox_on != sandboxed:
            return "sandbox"
        if interactive and self.folder is not None and folder is not None \
                and Path(self.folder).resolve() != Path(folder).resolve():
            return "work_folder"
        if self.mode != await permissions._chosen(conversation_id):
            return "permission_mode"
        return ""


@dataclass(frozen=True, slots=True)
class CommandPlan:
    """What the command gate settled, for the execute stage. Any other tool runs with `NOT_A_COMMAND`."""
    command: str = ""
    run_outside: bool = False       # it leaves the sandbox
    by_grant: bool = False          # this conversation's stored grant lets it out: read again at execute
    sandbox_on: bool = False
    unwrapped: bool = False         # an approved Apple Events or Shortcuts call runs bare
    kept_wrapped: bool = False
    kept_for_comment: bool = False  # kept wrapped only for its comments, outside a sub-session: the hint says so
    network: dict = field(default_factory=dict)     # {"offline", "note"} after outside content
    deletes_outside: bool = False
    confined: bool = False
    offline_reason: str = ""        # S2a-3 step 3: why it runs offline with no card (`unreadable`), for SBX-8's count
    #: v0.1.66 (loosening 2): an unread command with no card runs online, judged by destination (`net_policy.Run.unread`)
    unread_online: bool = False
    # HR-1 (ruling 2): out under the grant with no click on its own card, so the outside floor keeps the run-later
    # files unwritable. Only the user's click on this command's own card lifts that.
    holds_run_later: bool = False
    # v0.1.66 (the launchd gap, the user's decision of 2026-12-01): it runs without the commands profile (let out of
    # the sandbox, or the sandbox setting off) with no click on its own card (a stored grant, Full access's yes), so
    # the outside floor never starts launchctl. Only that click lifts it. Where seatbelt can't start there is no floor.
    holds_launchctl: bool = False
    clicked: bool = False           # he clicked this command's own card: what it said of the sandbox holds
    git_config: bool = False        # HR-1b: in the sandbox under a git_config grant of this conversation
    #: SBX-5b: one app's listed private data folder reopened read-only for this one command in the sandbox
    #: (`commands_profile(open_once=...)`), by the user's click on its once-only `app_data` card. Never stored.
    open_once: Path | None = None
    #: The protected places at home the user's click on this command's own card opened for it, for writing, in the
    #: sandbox (`commands_profile(opens=...)`): the ones that card named. Never stored.
    opens: tuple[str, ...] = ()
    #: The folders (`write_also.Folder`) the yes to this command's own card opened for it, in the sandbox: the ones that
    #: card named. Never stored.
    write_also: tuple = ()
    #: What that yes was given for, byte for byte (`FOLDER_YES`): (); or the command, the folders as named and as
    #: read, the working folder and the sandbox's mode.
    yes: tuple = ()
    #: v0.1.69: the sites this command's own card was about, which the user's click on it opens to it
    #: (`_opened_by_the_click`)
    sends: frozenset[str] = frozenset()
    #: ASK1-b round 1 (G2): a scheduled fire's command. The executor runs it in the sandbox or not at all: a setting
    #: switched off, or seatbelt gone, after this gate is a refusal listed for the user, never the outside runner.
    sandbox_only: bool = False
    #: B5 (v0.1.66): a plan-mode command (`_plan_mode`): in the sandbox, offline, writing only in its run's temp folder.
    #: The executor also reads the mode again as the command starts.
    read_only: bool = False
    #: v0.1.66: the settings the gate read (`GateReadings`), compared again as the command starts. None: not compared.
    readings: GateReadings | None = None


NOT_A_COMMAND = CommandPlan()


async def _app_data(d: "_Draft", args: dict, confirm_command, conversation_id: str | None) -> dict | Path | None:
    """SBX-5b: `app_data_once`, a folder the model asks this command (in the sandbox) to read once, after the sandbox
    stopped it there (`terminal_exec.explain`'s note). Only one of the listed apps' folders, by its real path: the
    card names the app and reopens that app's listed folder, never a parent; anything else is refused before any card.
    The card is once only (`app_data`: never a grant or a rule, never automatic, never the island); with nobody to ask
    `decide` refuses and lists it in the Inbox. Only the user's own click counts. Outside the sandbox the listed
    folders aren't closed (the outside floor doesn't close them), so there is nothing to reopen and no card.
    The reopened folder (a Path) or the refusal; None: not asked for, or nothing to reopen."""
    raw = args.get("app_data_once")
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        return {"ok": False, "executed": False, "error": "app_data_once must be the path of one app's data folder. "
                                                         "Nothing ran."}
    if d.run_outside or not d.confined:
        return None
    from server.services import approvals, background_jobs, command_sandbox, permissions
    from server.ws import protocol
    found = command_sandbox.app_data_entry(Path(raw.strip()).expanduser())
    if found is None:
        return {"ok": False, "executed": False,
                "error": f"app_data_once names {raw.strip()[:200]}, which isn't one of the other apps' private data "
                         "folders the sandbox keeps closed. Nothing ran.",
                "note": "Leave app_data_once out: other folders are readable in the sandbox already."}
    app, folder = found
    if not folder.is_dir():
        return {"ok": False, "executed": False, "error": f"{app}'s data folder isn't on this Mac. Nothing ran."}
    home = Path.home()
    shown = f"~/{folder.relative_to(home)}" if home in folder.parents else str(folder)
    request = permissions.Request(
        kind="app_data", target=str(folder), once_only=True, conversation_ok=False,
        title=f"Run this command again so it can read {app}'s private data, just this once?",
        detail=f"{d.command[:2000]}\n\n{shown}", why=str(args.get("why") or "").strip()[:300],
        frame=protocol.propose_action(uuid.uuid4().hex, "app_data_command", app, f"{d.command[:2000]}\n\n{shown}"))
    decision = await permissions.decide(request, permissions.Context(
        conversation_id, job_id=background_jobs._inside_job.get()))
    if decision.allowed and decision.by == "user":
        return folder
    return {"ok": False, "executed": False,
            "error": decision.model_text or f"the user did not let this command read {app}'s private data",
            **approvals.unanswered()}


def _run_later_refused(targets) -> dict:
    """HR-3 part 1: a command that writes a file that runs later, outside the sandbox, approved by anything but the
    user's own click on its card (a remembered answer, a callback that recorded no click): it doesn't run."""
    from server.services import terminal_policy
    named = terminal_policy.run_later_file(targets) or "a file that runs later"
    return {"ok": False, "executed": False,
            "error": f"This command writes {named[:120]}, which makes something run later. Outside the sandbox only "
                     "the user's own click on this command's card allows that, and there was none. Nothing ran.",
            "note": "Tell the user what you wanted to write and why, or run it without leaving the sandbox."}


async def check(tool_key, args: dict, turn: ToolTurn) -> dict | CommandPlan:
    """The refusal to record, or the plan to run with.

    A command requires per-command user confirmation via the injected
    confirm_command(command, argv) -> bool callback. No callback → refuse (safety default).
    Since 0.1.51 it also runs inside the workspace sandbox; leaving it is a click
    (confirm_command(..., sandbox="outside")), never the model's say-so.

    The stages, in the order it has always asked (LOOP1 c4): what never runs, where it runs, the card, the network
    after outside content. Each answers with the refusal to record, or None to go on."""
    token = _CONVERSATION.set(turn.conversation_id)       # S5a: the mode `_asks_for_everything` reads
    try:
        settled = await _check(args, turn)
    finally:
        _CONVERSATION.reset(token)
    # R5 (v0.1.66): every refusal here comes before the executor (`tool_loop._run_tool` calls the gate first), so the
    # command never started, whichever stage refused it: a card's no, nobody to ask, a rule. Said once, here, so no
    # stage can leave it out. A refusal without it marked the turn as having read outside content when the command
    # looked like a network one (`tool_loop._record_tool_result`, S64-0c). A command that ran and failed is the
    # executor's result, never this one, and stays marked.
    return {**settled, "executed": False} if isinstance(settled, dict) else settled


async def _check(args: dict, turn: ToolTurn) -> dict | CommandPlan:
    """#1100 MF2: the chosen mode is read once, here, and every stage decides by that reading (`permissions.GATE_MODE`),
    which `GateReadings` records: a card waiting meanwhile can't make the decision and the record differ. The executor
    reads it again as the command starts (`changed`)."""
    from server.services import permissions
    mode = await permissions._chosen(turn.conversation_id)
    chosen = permissions.GATE_MODE.set((turn.conversation_id, mode))
    try:
        return await _stages(args, turn, mode)
    finally:
        permissions.GATE_MODE.reset(chosen)


async def _stages(args: dict, turn: ToolTurn, mode: str) -> dict | CommandPlan:
    # 0.1.48: one shell string; a forbidden command is refused here, before any
    # card, so nobody is ever asked to approve wiping the disk.
    from server.services import terminal_policy
    command = terminal_policy.as_shell(args.get("command"), args.get("argv"))
    cwd = await run_folder()        # S2a-3 step 4b: a change of folder is judged from where the command starts
    draft = _Draft(command=command, cwd=cwd, verdict=terminal_policy.assess(command, cwd=cwd))
    refused = _never_runs(draft)
    if refused is not None:
        return refused
    planned = await _plan_mode(draft, args, turn.conversation_id)
    if planned is not None:
        return planned
    refused = await _where_it_runs(draft, args, turn.conversation_id)
    if refused is not None:
        return refused
    refused = await _has_to_run_alone(draft, args, turn.conversation_id)
    if refused is not None:
        return refused
    refused = await _write_also(draft, args)
    if refused is not None:
        return refused
    if draft.write_also:        # taken out here: it is there again when this run has failed
        draft.yes = (command, *map(str, args["write_also"]), "", *(str(f.path) for f in draft.write_also), str(cwd),
                     draft.sandbox_on, mode)
        draft.said_yes = _still_yes((FOLDER_YES.get() or {}).pop(draft.yes, None))
    refused = await _card(draft, args, turn.confirm_command, turn.conversation_id)
    if refused is not None:
        return refused
    # HR-1b: after the card (its click is read before this replaces LAST_DECISION), in the sandbox only.
    git_config = (await _git_config(args, turn.conversation_id, command, cwd)
                  if draft.confined and not draft.run_outside else False)
    if isinstance(git_config, dict):
        return git_config
    refused = await _git_refused_card(command, turn.conversation_id)    # HR-2b
    if refused is not None:
        return refused
    opened = await _app_data(draft, args, turn.confirm_command, turn.conversation_id)   # SBX-5b: in the sandbox
    if isinstance(opened, dict):
        return opened
    refused = await _network(draft, args, turn.conversation_id)
    if refused is not None:
        return refused
    _own_folder_holds(draft)
    readings = GateReadings(sandbox_on=draft.sandbox_on, folder=str(draft.cwd) if draft.cwd is not None else None, mode=mode)
    return replace(draft.plan(), git_config=git_config, open_once=opened if draft.confined and not draft.run_outside
                   else None, sandbox_only=fire_runs_commands(turn.conversation_id), readings=readings)


@dataclass(slots=True)
class _Draft:
    """What `check`'s stages settled so far (LOOP1 c4), each stage reading what the earlier ones left. The frozen
    `CommandPlan` is made from it once every stage has passed."""
    command: str
    verdict: object                    # terminal_policy's verdict, read again as outside where it runs outside
    cwd: object = None                 # S2a-3 step 4b: the run's working folder (`run_folder`); every reading takes it
    argv: list = field(default_factory=list)
    own: bool = False                  # SUB5c: a sub-session's command, which writes only in its own folder
    sandbox_on: bool = False
    deletes_outside: bool = False      # terminal_policy's `delete-outside` read where it runs (the card's delete wording)
    confined: bool = False
    wants_out: bool = False            # the call asks to leave the sandbox (`outside_sandbox: true`)
    outside_grant: object = None       # S4a: this conversation's stored grant to leave the sandbox, as first read
    run_outside: bool = False          # 0.1.51 P3: this command leaves the sandbox (a click said so)
    by_grant: bool = False             # S4a: that grant is what lets this command run outside (read again at execute)
    outside: bool = False              # S2a-3 step 5: it runs outside the sandbox, so `outside-reach` asks
    out_kw: dict = field(default_factory=dict)
    later: tuple = ()                  # HR-3 part 1: what `run_later_targets` found (a hit, or unknown)
    later_line: tuple = ()             # what the card names: `later`, except for a refused text that names nothing (a rules card)
    lift: bool = False                 # HR-3 part 1: a hit where it runs outside; only its own card's click lets it run
    net_due: bool = False
    net_kw: dict = field(default_factory=dict)
    net_clicked: bool = False          # the command's own card, clicked, asked for the network too
    clicked: bool = False              # HR-1: the user clicked this command's own card
    opens: tuple = ()                  # the protected places its card names, which that click opens in the sandbox
    write_also: tuple = ()             # the folders its card names (`write_also.Folder`), which that yes opens in the sandbox
    yes: tuple = ()                    # `CommandPlan.yes`
    said_yes: bool = False             # that yes was given in this turn and holds: the folders ask nothing more
    by_mode: bool = False              # Full access answered its card, which showed nothing
    sends: frozenset[str] = frozenset()        # v0.1.69: `CommandPlan.sends`
    unwrapped: bool = False            # S2a-1 piece 4 (U11): an approved AE/Shortcut call runs bare
    kept_wrapped: bool = False
    network: dict = field(default_factory=dict)   # S2a-1 piece 2: {"offline", "note"} after outside content
    offline_reason: str = ""           # S2a-3 step 3: an unread command runs offline in the sandbox, with no card
    unread_online: bool = False        # v0.1.66 (loosening 2): it runs online instead, judged by destination

    def _kept_for_comment(self) -> bool:
        """#1001 review MF2: in a sub-session even a plain script stays sandboxed (SUB5c, `_own_folder_holds`), so
        there dropping the comments would change nothing and the hint must not promise it."""
        from server.services import task_service
        return self.kept_wrapped and not self.own and task_service.kept_for_comment(self.command)

    def plan(self) -> CommandPlan:
        return CommandPlan(command=self.command, run_outside=self.run_outside, by_grant=self.by_grant,
                           sandbox_on=self.sandbox_on, unwrapped=self.unwrapped, kept_wrapped=self.kept_wrapped,
                           kept_for_comment=self._kept_for_comment(),
                           network=self.network, deletes_outside=self.deletes_outside, confined=self.confined,
                           offline_reason=self.offline_reason, unread_online=self.unread_online,
                           opens=self.opens if self.clicked else (),
                           write_also=self.write_also if not self.run_outside and (
                               self.clicked or self.by_mode or self.said_yes) else (),
                           yes=self.yes if self.clicked or self.said_yes else (),
                           holds_run_later=self.run_outside and self.by_grant and not self.clicked,
                           holds_launchctl=(self.run_outside or not self.sandbox_on) and not self.clicked,
                           clicked=self.clicked, sends=self.sends)


def _delete_kw(d: _Draft, outside: bool) -> dict:
    """v0.1.66: the card's delete wording for a delete `reach` didn't refuse (its targets inside, or not told):
    "permanent" outside the sandbox, "sandboxed" in it. Nothing goes to the Trash any more."""
    return {"delete": "permanent" if outside or not d.confined else "sandboxed"} if d.deletes_outside else {}


def _never_runs(d: _Draft) -> dict | None:
    """The first stage: what is refused before any card, whatever the user would say."""
    from server.services import terminal_policy
    command, verdict = d.command, d.verdict
    if verdict.level == "forbid":
        result = {"ok": False, "error": f"Arslan never runs this: {verdict.reason}",
                  "note": "Tell the user what you wanted to do and let them run it themselves."}
        if terminal_policy.forbidden_by_its_text(command):
            result["note"] = ("If what is refused is only text this command writes to a file, write that file with "
                              "write_file. If it is meant to run: ") + result["note"]
        return result
    if terminal_policy.heredoc_in_substitution(command):
        # No card either: it would show text that reads as data, and some of that text would run.
        result = {"ok": False, "error": "A here-document inside $( ) can't run here: in bash 3.2 its text can end the "
                  "substitution early, and the rest of the text runs as commands. Nothing ran.",
                  "note": "A multi-line commit message goes as repeated -m, one paragraph each (git commit -m "
                          "\"Title\" -m \"Body\"), or written to a file with write_file and passed with "
                          "git commit -F <file>. For other text, write it to a file with write_file and use the "
                          "file: for a variable, NOTE=$(cat <file>)."}
        return result
    if terminal_policy.other_osa_language(command):
        # S2a-2 (K5's gate, T1): a JXA script cannot reach an app from here, inside the sandbox or out (its
        # Apple Events are blocked; only plain AppleScript runs bare, U11), so no card is shown for it.
        result = {"ok": False, "error": "JXA (osascript -l JavaScript) cannot control apps from run_command: "
                  "Apple Events are blocked in the sandbox and outside it, and only plain AppleScript runs "
                  "outside the sandbox.",
                  "note": "Write it as plain AppleScript (osascript -e or a heredoc) for Reminders, Calendar, "
                          "Notes or Contacts, without outside_sandbox; or use mac_applescript."}
        return result
    return None


async def _plan_mode(d: _Draft, args: dict, conversation_id: str | None) -> dict | CommandPlan | None:
    """B5 (v0.1.66), in plan mode only (None otherwise): the plan to run with, or the refusal. Decided here, so no
    stage after this one runs: no card, no Inbox row, no ledger row, whatever the command.

    It runs only where "Ask only when risky" would run it with no card, read as if outside the sandbox (so the
    `outside-reach` rule asks for a program that hands its work to a macOS service): layer ③'s `run`, or an
    `unreadable` command alone (`_runs_offline_unread`; not whether the work folder holds home, since nothing is
    written). It runs in the sandbox, offline, writing only in its run's temp folder
    (`command_sandbox.commands_profile(read_only=True)`); the kernel holds "no writes", the text picks only the words.
    Anything else is refused: a rule that asks, "outside_sandbox", "network", "git_config", "app_data_once" or
    "write_also" (each a card), or no sandbox to run in. A stored grant to leave the sandbox isn't read: the command stays in."""
    from server.services import command_sandbox, permissions, settings_service, terminal_policy
    if not await permissions.in_plan_mode(conversation_id):
        return None
    given = [name for name in ("outside_sandbox", "network", "git_config") if args.get(name) is True]
    given += [name for name in ("app_data_once", "write_also") if args.get(name) is not None]
    if given:
        return {"ok": False, "code": "plan_mode", "error": PLAN_NO_SANDBOX.format(
            why=f"{given[0]} would need the user's OK")}
    own = settings_service.run_sub_folder() != ()
    if not ((own or await _sandbox_enabled()) and command_sandbox.available()):
        return {"ok": False, "code": "plan_mode", "error": PLAN_NO_SANDBOX.format(
            why="the sandbox is switched off or can't start here")}
    verdict = terminal_policy.assess(d.command, cwd=d.cwd, outside=True)
    unread = (verdict.level == "ask"
              and terminal_policy.ask_rules(d.command, cwd=d.cwd, outside=True) == {terminal_policy.UNREADABLE})
    if verdict.level != "run" and not unread:
        return {"ok": False, "code": "plan_mode", "error": PLAN_ASKS.format(why=str(verdict.reason)[:200])}
    return CommandPlan(command=d.command, sandbox_on=True, confined=True, network={"offline": True},
                       offline_reason=terminal_policy.UNREADABLE if unread else "", read_only=True)


async def _where_it_runs(d: _Draft, args: dict, conversation_id: str | None) -> dict | None:
    """The second stage: the sandbox, a stored grant to leave it, and how the command reads where it runs. The refusal
    to record (a sub-session's command that can't stay in the sandbox), or None."""
    from server.services import command_sandbox, terminal_policy
    command = d.command
    # SUB5c: a sub-session's command runs in the sandbox, writing only in its own folder, whatever the switch, a grant
    # or a card says. Asked to leave it, or with no sandbox that can start, it doesn't run (the executor holds too).
    from server.services import settings_service
    d.own = settings_service.run_sub_folder() != ()
    if d.own and (args.get("outside_sandbox") is True or not command_sandbox.available()):
        result = {"ok": False, "executed": False,
                  "error": "a sub-session's commands run only in the sandbox, where they write only in its own folder; "
                           + ("they can't run outside it" if args.get("outside_sandbox") is True
                              else "the sandbox can't start here") + ". Nothing ran.",
                  "note": "Run it without outside_sandbox, or say in your report what the commander should run."}
        return result
    d.sandbox_on = d.own or await _sandbox_enabled()
    d.confined = d.sandbox_on and command_sandbox.available()   # where it runs unless something lets it out
    from server.services import task_service as _task_service
    # S2a-2: a plain osascript that U11 runs bare takes its own card, the one way it works; asking to run it
    # outside the sandbox would show a card that cannot help (its Apple Events stay blocked there).
    d.wants_out = (d.sandbox_on and args.get("outside_sandbox") is True
                   and not _task_service.unwrapped_once(command))
    # S4a: this conversation's stored grant to run its commands outside the sandbox (the outside card
    # answered "In this conversation"), found as decide finds one: in a chat turn and a background job
    # alike. With nobody to ask (a scheduled run) nothing stands, and the command starts inside the
    # sandbox. Its ledger row is written below, once the command is cleared to run.
    d.outside_grant = None if d.own else await _outside_grant(conversation_id, command)   # SUB5c: its grant never lets it out
    d.run_outside = d.sandbox_on and d.outside_grant is not None
    d.by_grant = d.run_outside        # the grant is what lets this command run outside the sandbox
    # S2a-3 step 5: with a grant, or no sandbox to run in, it runs outside, and `outside-reach` asks. Its card reads it
    # the same way (`outside=True` to confirm_command, only where that changes the reading; an outside_sandbox card
    # says so itself).
    d.outside = d.outside_grant is not None or not d.confined
    if d.outside:
        d.verdict = terminal_policy.assess(command, cwd=d.cwd, outside=True)
    # #1109 round 3: read where it runs (outside: S1-R1's let-out, or the outside card asked for), as the card's rules are.
    d.deletes_outside = "delete-outside" in terminal_policy.ask_rules(command, cwd=d.cwd,
                                                                      outside=d.outside or d.wants_out)
    from server.services import delete_to_trash
    if d.deletes_outside or delete_to_trash.DELETES.search(command):
        # v0.1.66 (the user's rule 2, SMART-8 removed): a delete whose target resolves outside the working folder, or
        # is Arslan's own data or keys (a relative `rm -rf .arslan` included), isn't run, in the sandbox or out, and
        # the step names the path for the user. One whose targets are inside, or can't be told, keeps its card
        # ("permanent", or the sandbox's) and runs. With no working folder known, only Arslan's own data is refused
        # here: the executor refuses that run anyway, and "outside the working folder" would name none.
        if "\x00" in command:                # #1207 round 2: no shell can be given it (it crashed the reading)
            return {"ok": False, "executed": False, "error": "Not run: the command has a NUL byte, which no shell "
                    "can run. Nothing was deleted.", "note": "Write the command again without it."}
        from pathlib import Path
        from server.services import execution_context, run_temp
        run_id = execution_context.current_run_id()
        # What counts as inside besides the working folder: the run's own temp folder, the commands cache and, since D3
        # (v0.1.66-beta.4), /tmp and /var/tmp for a command that surely runs in the sandbox (`_stays_in_the_sandbox`),
        # which lets it write there
        # (`command_sandbox.shared_tmp`): `rm /tmp/x` there runs as `echo > /tmp/x` does instead of being refused as
        # outside. Outside the sandbox (or asking to leave it) they stay outside, as before D3: that is no new strictness,
        # only D3's widening kept to where D3 widened. Not yet
        # the user's allowed folders (S4b-0's `allowed`, which the sandbox profile accepts but no caller passes): once
        # they are wired, a delete in one would be refused here as outside unless they join this list. Whether they
        # should is the user's decision (#1207 round 2).
        # #1190 (PR 2): the commands cache is the working folder's own area (in the run's temp on a volume with no
        # lasting one), never another folder's
        run_folder_path = run_temp.folder(run_id) if run_id is not None else None
        own_cache = run_temp.cache_area(Path(d.cwd), run_folder_path) if d.cwd is not None else None
        shared = command_sandbox.shared_tmp() if _stays_in_the_sandbox(d, command) else []
        scratch = (own_cache, run_folder_path, *(Path(r.path) for r in shared))
        # #1207 round 3: off the event loop (each target is a few stats; a long line holds up to a few thousand)
        found = await asyncio.to_thread(delete_to_trash.reach, command, Path(d.cwd) if d.cwd is not None else None,
                                        scratch)
        if found.protected or found.outside and d.cwd is not None:
            return delete_to_trash.refusal(found)
    d.out_kw = {"outside": True} if d.verdict.rule == terminal_policy.OUTSIDE_REACH[0] else {}
    # HR-3 part 1, the click-lift rule: in the sandbox the kernel holds the files that run later (HR-1). Wherever this
    # command would run outside it (a grant, the setting off, seatbelt unable to start), a write into one, by a direct
    # form or one `run_later_targets` can't read, is let through only by the user's click on this command's own card:
    # never by the conversation's grant, a stored grant or rule, or the mode. Its card is this time only and names the
    # file (`run_later`, the confirm callback's), and so is the outside card when the model asks to leave.
    # Text the reader doesn't understand is unknown there, so a hit too, all the way to the lift (⓪Plan's review,
    # blocker 2): only the user's click on its own card lets it run, never a yes recorded as a grant. Its card is a
    # rules card already (`unreadable` or a named layer ② rule), once-only, so the card itself takes a file line only where the
    # text names a file all the same.
    d.later = tuple(terminal_policy.run_later_targets(command))
    unread = d.later == (terminal_policy.RUN_LATER_UNKNOWN,) and terminal_policy.reading(command).refused
    d.later_line = () if unread else d.later
    d.lift = bool(d.later) and d.outside        # the command's own click is the only thing that lets it run
    d.net_due = _network_card_due(command, args, sandboxed=d.confined and not d.wants_out and not d.run_outside)
    d.net_kw = {"network": True} if d.net_due else {}
    return None


def _stays_in_the_sandbox(d: _Draft, command: str) -> bool:
    """Whether this command will run in the sandbox whatever its card answers, as `_card` decides: it can start there,
    doesn't ask to leave, no grant lets it out, no S1-R1 router rule sends it to the outside card (`defaults write`,
    a launchctl verb that acts…), and it isn't an Apple Events or Shortcuts call a click runs bare (U11). Only then are
    /tmp and /var/tmp scratch for a delete (D3): the max review of #1303 (P2) found `defaults write … && rm -rf /tmp/x/`
    let out by its routed card with the delete counted as inside, where a link swapped in before it runs could take
    it to the home folder."""
    from server.services import task_service, terminal_policy
    return (d.confined and not d.wants_out and d.outside_grant is None
            and not _routers(command, terminal_policy.ask_rules(command, cwd=d.cwd))
            and not task_service.unwrapped_once(command))


def yes_left(result: dict):
    """What keeps the yes to a command's folders after a run of it (`FOLDER_YES`): True where the run failed, or
    the task it was handed to. A run that succeeded ends it, and one that never started, or whose end isn't known."""
    from server.services import terminal_exec
    return result.get("background_task") or (result.get("exit_code") is not None and not terminal_exec.succeeded(result))


def _still_yes(left) -> bool:
    if isinstance(left, str):
        from server.services import background_tasks
        task = background_tasks.get(left)
        return task is not None and task.state in ("exited", "time_limit") and bool(
            yes_left({**task.outcome, "exit_code": task.exit_code}))
    return bool(left)


async def _write_also(d: _Draft, args: dict) -> dict | None:
    """`write_also`, folders this command asks to write in the sandbox besides its own places (`write_also.read`): what
    its card will name, or the refusal, before any card. Left out where the command doesn't run in the sandbox whatever
    its card answers (`_stays_in_the_sandbox`): there is nothing to open there."""
    from server.db import session as db_session
    from server.services import card_purpose, execution_context, run_temp, settings_service, workspace_paths, write_also
    named = args.get("write_also")
    if named is None or named == []:
        return None

    def refused(why: str, note: str) -> dict:
        return {"ok": False, "external": False, "executed": False, "error": f"{why}. Nothing ran.", "note": note}
    if d.own:
        return refused("a sub-session's commands write only in its own folder, and write_also opens no other",
                       "Run it without write_also, or say in your report what the commander should run.")
    if args.get("outside_sandbox") is True:
        return refused("write_also keeps a command in the sandbox and outside_sandbox takes it out: give one of them",
                       "Try write_also first.")
    if d.cwd is None or not _stays_in_the_sandbox(d, d.command):
        return None
    try:
        async with db_session.AsyncSessionLocal() as db:
            closed = [] if await settings_service.default_read_enabled(db) else workspace_paths.green_roots()
    except Exception:  # noqa: BLE001 — not known: closed
        closed = workspace_paths.green_roots()
    run_id = execution_context.current_run_id()
    try:
        d.write_also = await asyncio.to_thread(write_also.read, named, Path(d.cwd), closed=closed,
                                               temp=run_temp.folder(run_id) if run_id is not None else None)
    except write_also.Refused as exc:
        return refused(str(exc), "Name only the tool's own folder. If the command really needs that place, tell the user.")
    if d.write_also and not card_purpose.shown_name(args.get("why"), 300):
        return refused("write_also needs a why: one short sentence on why this command writes there",
                       "The user reads it on the card.")
    return None


async def _card(d: _Draft, args: dict, confirm_command, conversation_id: str | None) -> dict | None:
    """The third stage: the card, if any, in today's order; the first branch that applies answers. The refusal to
    record, or None. A new card branch (HR-1b's `git_config` card is not one: it follows this stage) is one more
    branch here, in its place in the order."""
    from server.services import command_sandbox, terminal_policy
    if d.wants_out and not d.run_outside:
        return await _outside_card(d, args, confirm_command, conversation_id)
    inside = d.confined and not d.run_outside      # in the sandbox, not let out by a grant (`d.outside` then)
    rules = terminal_policy.ask_rules(d.command, cwd=d.cwd)
    routed = _routers(d.command, rules) if inside else ()
    if inside and "protected-write" in rules and not routed:
        if not d.own and (refused := _protected(d)) is not None:
            return refused
        if not d.opens and (held := terminal_policy.held_reading(d.command, cwd=d.cwd)) is not None:
            d.verdict, rules = held                # a yes could open nothing, and the sandbox holds the places: no card
    online = await _unread_goes_online(d)
    if await _runs_offline_unread(rules, args, d.verdict, confined=d.confined, outside_grant=d.outside_grant,
                                  online=online, can_ask=confirm_command is not None):
        # with folders to open it asks, and that yes changes nothing of how a line Arslan can't read runs
        asks = _command_card(d, args, confirm_command, conversation_id) if d.write_also and not d.said_yes else None
        if online:
            # v0.1.66 (loosening 2): no card, in the sandbox, online through the proxy, reaching only approved sites
            d.unread_online = True
            d.network = {"note": UNREAD_ONLINE_NOTE.format(why=d.verdict.reason[:200])}
            return await asks if asks else None
        # S2a-3 step 3: no card, in the sandbox, offline. The note says why and how to ask for the network.
        d.offline_reason = terminal_policy.UNREADABLE
        d.network = {"offline": True, "note": OFFLINE_UNREAD_NOTE.format(why=d.verdict.reason[:200])}
        return await asks if asks else None
    folders = d.write_also and not d.said_yes       # they still have to be asked about
    if inside:
        if routed:
            # S1-R1: the kernel holds these inside, so the command can't work there: straight to the card that leaves
            # the sandbox (the user's click is the boundary, S1), never a card that runs it inside and fails. That card
            # carries every rule the command matched and no reason of the model's. v0.1.66: this replaces #1052's
            # refusal of a launchctl verb that acts; only that click still starts launchctl.
            return await _outside_card(d, args, confirm_command, conversation_id, routed=routed)
        if _is_go(d.command, rules, d.cwd) and not d.lift and not folders and not await _asks_for_everything():
            # S1-R1: the kernel holds what these rules guard inside the sandbox (the S1 table's "go"), so no card.
            return None
    if (d.verdict.level == "run" and not d.lift and not folders and not await _asks_for_everything()
            and (d.outside_grant is not None or (d.sandbox_on and command_sandbox.available()))):
        # S2a-2 layer ③: no card, and decided here only. In the sandbox only when it can start (R4: with
        # seatbelt unavailable the command would run unwrapped). Outside it under this conversation's
        # stored grant to leave the sandbox, which is the user's yes (S4a) — with the sandbox switched
        # off or unable to start too: that card asks the same thing (⓪Plan, S4a Q3). A layer ② card and
        # "ask for every command" still ask, whatever the grant.
        d.by_grant = d.outside_grant is not None
        return None
    return await _command_card(d, args, confirm_command, conversation_id)


def _protected(d: _Draft) -> dict | None:
    """A command in the sandbox that writes a protected place at home (`command_sandbox.HOME_PROTECTED`) by its name. What
    can't work there is refused at once, with no card: a place that never opens, an edit in place, which puts a new
    file where the named one was, and one that is moved, replaced or linked. Otherwise None, and the card names the places
    its click opens (`d.opens`). With none that Arslan can tell from the line, nothing could open, and `_card` drops the
    card."""
    from server.services import command_sandbox, terminal_policy
    written, edited = terminal_policy.protected_writes(d.command, d.cwd)
    closed = next((p for p in (*written, *edited) if not command_sandbox.opens_on_click(p)), None)
    leave = "run this again with outside_sandbox: true and a short why: the user is asked."
    if closed is not None:
        system = not closed.startswith(os.path.realpath(Path.home()) + "/")
        return {"ok": False, "executed": False,
                "error": f"{closed[:200]} stays closed to commands in the sandbox. Nothing ran.",
                "note": "Only an administrator can change it on this Mac, and Arslan never runs sudo. Tell the user what to "
                        "change." if system else
                        f"If the user needs it, {leave} Otherwise tell them what to change."}
    if edited:
        # git writes its own file, and a folder isn't written: outside, the same command works at once
        same = edited[0].endswith("/.gitconfig") or os.path.isdir(edited[0])
        inside = d.cwd is not None and Path(os.path.realpath(d.cwd)) in Path(edited[0]).parents
        return {"ok": False, "executed": False,
                "error": f"{edited[0][:200]} can't be edited in place, moved or replaced in the sandbox. "
                         "Nothing ran.",
                "note": f"For this, {leave}" if same else
                        ("Change it with edit_file or write_file, which ask the user; or w" if inside else "W")
                        + "rite the whole file (`> file`, `cp new file`) or add to it (`>> file`) in a command, which asks the user too. "
                          f"To move or link it, {leave}"}
    d.opens = tuple(written)
    return None


#: S1-R1 (the S1 table, the user's decision of 2026-11-30, #1041): inside the sandbox these rules only repeat what the
#: kernel holds, so they show no card there. `delete-outside` only for a delete whose every target is in the run's own
#: temp folder or the commands cache (`_deletes_only_in_run_temp`): the user's allowed folders are writable roots too
#: (S4b-0), real folders where a delete is permanent, so a delete the kernel would let through anywhere else keeps its
#: card (the audit's narrowing of S1-R1).
GO_RULES = frozenset({"force-kill", "delete-outside"})
#: S1-R1: the kernel holds these inside, so the command can't work there and goes straight to the card that leaves the
#: sandbox. `outside-reach` is read inside only for launchctl (#1052). `login-items` routes for launchd and `defaults`,
#: not crontab, which keeps its own card. `apple-events` and `shortcuts` aren't routers here (their card is the bare run).
ROUTER_RULES = frozenset({"login-items", "keychain-write", "system-settings", "open-app", "screen-clipboard",
                          "outside-reach"})
#: S1-R1: what the model reads when a routed command can't leave the sandbox (nobody to click, a sub-session).
ROUTED_NOTE = ("This command can't work inside the sandbox ({rules}); only the user's click on its card runs it "
               "outside. Tell the user what you needed, or do it another way.")


#: A stand-in for the run's temp folder inside the work folder, for the policy's second reading
#: (`_deletes_only_in_run_temp`).
_RUN_TEMP_STAND_IN = "./.arslan-run-temp"
#: #1085 review LOW 3: the one form of the run's temp folder this reads, strictly literal: `"$TMPDIR"`, `"${TMPDIR}"`,
#: or either followed by one plain name (no `$`, glob, escape, `.` or `..`), in double quotes, then a word's end.
#: S1-R1 follow-up A: one name and no trailing slash. On macOS `rm -rf link/` removes what a link points to, and a
#: deeper path can pass through a link the same line plants (`tar -x -C "$TMPDIR" … && rm -rf "$TMPDIR/r/l/x"`); a
#: single name, even a link's, removes only that entry.
_TMPDIR_LITERAL = re.compile(r'"\$(?:\{TMPDIR\}|TMPDIR)((?:/(?!\.\.?")[A-Za-z0-9_.+@-]+)?)"(?=$|[\s;&|)])')
#: Every path the stand-in reaches after the substitutions (the cache and run-temp paths written out too): at most one
#: plain name under it, with no trailing slash (as `_TMPDIR_LITERAL`).
_STAND_IN_PATH = re.compile(re.escape(_RUN_TEMP_STAND_IN) + r"""([^\s"';&|)]*)""")
_ONE_NAME = re.compile(r"(?:/(?!\.\.?$)[A-Za-z0-9_.+@-]+)?")
#: What the rest of the line (the temp paths taken out) may not hold: any other expansion, a glob, an escape or a
#: quote trick, and a word that sets, reads in or sources the environment or moves a file into the temp folder.
#: The commands that set, read in or source the environment, move or link a file into the temp folder, or change
#: folder: in the raw text (`_NOT_LITERAL`) and as the reader gives a command's first word, quotes removed (#1090 review
#: round 2: `"cd"`, `c"d"`, `cd""` read as `cd`).
_NOT_LITERAL_WORDS = frozenset({"export", "declare", "typeset", "local", "readonly", "read", "source", ".", "eval", "env",
                                "exec", "set", "unset", "mv", "ln", "cp", "rsync", "install", "ditto", "cd", "pushd",
                                "popd", "builtin", "command"})
_NOT_LITERAL = re.compile(r"""[$\\`'*?\[\]{}]|\bBASH_ENV\b|\bENV=|\bTMPDIR\b"""
                          r"""|(?:^|[\s;&|(!])(?:""" + "|".join(sorted(map(re.escape, _NOT_LITERAL_WORDS))) +
                          r""")(?=$|[\s;&|)])""")


def _deletes_only_in_run_temp(command: str, cwd) -> bool:
    """S1-R1: every delete `delete-outside` saw in `command` is in the run's own temp folder or the commands cache.
    #1085 review LOW 3: only a strictly literal form counts (`_TMPDIR_LITERAL`), and nothing else in the line may
    expand, glob, escape, set or source anything (`_NOT_LITERAL`). The command is then read again with those paths, the
    run's temp folder and the commands cache, written as a folder inside the work folder; it goes only if no rule
    but `force-kill` is left. Fails closed: any other form keeps its card."""
    from server.services import execution_context, run_temp, terminal_policy
    text = str(command or "")
    stand_in = _TMPDIR_LITERAL.sub(lambda m: f'"{_RUN_TEMP_STAND_IN}{m.group(1)}"', text)
    # #1190 (PR 2): its folder's own lasting area (named); a run's own cache is in its temp folder, below
    area = run_temp.cache_area(Path(cwd)) if cwd else None
    folders = [str(area)] if area is not None and run_temp.is_lasting_area(area) else []
    run_id = execution_context.current_run_id()
    if run_id is not None:
        folders.append(str(run_temp.folder(run_id)))
    for folder in sorted({f for f in folders if f}, key=len, reverse=True):
        stand_in = stand_in.replace(folder, _RUN_TEMP_STAND_IN)
    if stand_in == text or _NOT_LITERAL.search(stand_in) or ".." in stand_in:
        return False
    if not all(_ONE_NAME.fullmatch(m.group(1)) for m in _STAND_IN_PATH.finditer(stand_in)):
        return False                    # follow-up A: a deeper path or a trailing slash keeps its card
    if not _stand_in_words_hold(stand_in):
        return False
    return terminal_policy.ask_rules(stand_in, cwd=cwd) <= {"force-kill"}


def _stand_in_words_hold(stand_in: str) -> bool:
    """#1090 review: read as the shell reads it, every word that holds the stand-in starts with it and adds at most one
    plain name (a quote or a quoted blank can't carry a path on: `"<cache>"/l/`, `"<cache>/l /"`). The whole temp
    folder as a word goes only when it is the line's one command: deleting or recreating it mid-line could swap it for
    a link the rest of the line then reaches (the S4b revisit list holds the rest)."""
    from server.services import shell_grammar
    reading = shell_grammar.read(stand_in)
    if not reading.understood:
        return False
    # #1090 review round 2: as the shell reads it, quotes removed: no command starts with one of those words, and every
    # command runs in the work folder (a changed or unknown folder: the delete may land through a link)
    if any(words and words[0].rsplit("/", 1)[-1] in _NOT_LITERAL_WORDS for words in reading.commands):
        return False
    if any(folders != ("",) for folders in reading.folders):
        return False
    for words in reading.commands:
        for word in words:
            if _RUN_TEMP_STAND_IN not in word:
                continue
            if not word.startswith(_RUN_TEMP_STAND_IN) or not _ONE_NAME.fullmatch(word[len(_RUN_TEMP_STAND_IN):]):
                return False
            if word == _RUN_TEMP_STAND_IN and len(reading.commands) > 1:
                return False
    return True


def _is_go(command: str, rules: set[str], cwd) -> bool:
    """S1-R1: every rule is a go rule, and a `delete-outside` deletes only in the run's temp folder or the cache.
    #1085 review MUST 1: decided on the whole reading, not only the rules `ask_rules` names: a line the reader doesn't
    understand (its `unreadable` is dropped once a named rule matched) is never go. A launchctl verb that acts never
    gets here: `_routers` sends it out first."""
    from server.services import terminal_policy
    if not rules or not rules <= GO_RULES:
        return False
    if terminal_policy.reading(command).refused:
        return False
    return "delete-outside" not in rules or _deletes_only_in_run_temp(command, cwd)


def _routers(command: str, rules: set[str]) -> list[str]:
    """The router rules among `rules`, sorted; `login-items` not for a crontab command."""
    from server.services import terminal_policy
    found = rules & ROUTER_RULES
    if "login-items" in found and terminal_policy.runs_crontab(command):
        found = found - {"login-items"}
    if terminal_policy.launchctl_acts(command):    # #1085 review LOW 2: `outside-reach` is named only with no other rule
        found = found | {"outside-reach"}
    return sorted(found)


async def _outside_card(d: _Draft, args: dict, confirm_command, conversation_id: str | None,
                        routed: list[str] | None = None) -> dict | None:
    """The card for `outside_sandbox: true`: asked up front, always a card, even for a command that would just run,
    and one card covers the command's own reason too. S1-R1: `routed`, the router rules the gate sent it here for,
    raised by the gate itself with no reason of the model's; a sub-session can't leave the sandbox, so it's refused."""
    command, argv = d.command, d.argv
    if routed and d.own:
        return {"ok": False, "executed": False,
                "error": "a sub-session's commands run only in the sandbox, and this one can't work there "
                         f"({', '.join(routed)}). Nothing ran.",
                "note": "Say in your report what the commander should run."}
    from server.services import command_sandbox, terminal_exec
    if program := await asyncio.to_thread(command_sandbox.cant_work_outside, command):
        # v0.1.69 (W7 6.3): a card whose yes changes nothing isn't shown
        return {"ok": False, "external": False, "executed": False,
                "error": command_sandbox.CANT_START_NOTE.format(program=program),
                **({"note": command_sandbox.RUNNING_NOTE}
                   if program in command_sandbox.LISTERS and terminal_exec.PROCESS_USABLE.get() else {})}
    if confirm_command is None:
        from server.services import card_purpose, permissions
        result = {"ok": False, "error": await _unattended(
                      "running a command outside the sandbox needs the user's click, which is not "
                      "available here",
                      _outside_request(command, card_purpose.phrase(
                          command, "" if routed else card_purpose.shown_name(args.get("why"), 300),
                          lang=await card_purpose.language(), outside=True)),
                      conversation_id),
                  "note": ROUTED_NOTE.format(rules=", ".join(routed)) if routed
                  else "Run it without outside_sandbox, or tell the user what you needed."}
        return result
    # The reason as the card will show it (protocol.propose_run_command): one of invisible characters is none. HR-3
    # review round 1: a url's userinfo comes off before this cut too, so it never cuts one (`card_purpose.shown_name`).
    from server.services import card_purpose
    why = "" if routed else card_purpose.shown_name(args.get("why"), 300)     # S1-R1: never the model's on a routed one
    if not why and not routed:
        # Leaving the sandbox is a deliberate request (the calibration of 2026-11-07): the card shows why, under the
        # code's reading of the command, which leads (v0.1.66, the effect line).
        # Arslan's own words, and nothing ran: not outside content, whatever the command looks like.
        result = {"ok": False, "external": False, "executed": False,
                  "error": "outside_sandbox needs a why: one short sentence on why this has to run "
                           "outside the sandbox. The user reads it on the card."}
        return result
    from server.services import approvals as _approvals
    _approvals.LAST_OUTCOME.set(None)          # S2a-1: an earlier card's click never counts here
    _approvals.LAST_ANSWERED_BY.set(None)
    from server.services import permissions
    permissions.LAST_DECISION.set(None)        # v0.1.66: nor an earlier decision, for `clicked` below
    if routed:      # v0.1.69: read as in the sandbox until here; it leaves it, so its card asks for the network too
        d.net_due = _network_card_due(command, args)
        d.net_kw = {"network": True} if d.net_due else {}
    once = {"once": True} if routed else {}           # S1-R1: a routed card is this time only
    if not await confirm_command(command, argv, sandbox="outside", why=why, **once, **d.net_kw, **_delete_kw(d, True),
                                 **({"run_later": d.later_line} if d.later_line else {})):
        return _not_run("user declined running this command outside the sandbox", "running this command outside the sandbox")
    d.run_outside = True
    # ⓪Plan review, fix 2: the network is answered only by the user's own click on this card (as below for
    # the command's card), never by whatever else let the command out.
    decided = permissions.LAST_DECISION.get()
    d.net_clicked = d.net_due and decided is not None and decided.by == "user"
    d.clicked = decided is not None and decided.by == "user"     # v0.1.66: else the floor holds launchctl
    if d.later and not (decided is not None and decided.by == "user"):
        return _run_later_refused(d.later)         # HR-3 part 1: only the user's click on this card lifts it
    # S2a-1: the plain outside card records whose click approved it (approvals.LAST_ANSWERED_BY);
    # only the asking window's own ("mac") unlocks a bare run. A conversation grant shows no card.
    d.unwrapped, d.kept_wrapped = _bare_once(
        command, by_user=_approvals.LAST_OUTCOME.get() == "approved"
        and _approvals.LAST_ANSWERED_BY.get() == "mac", cwd=d.cwd)
    return None


async def _sends_to(d: _Draft) -> frozenset[str]:
    """v0.1.69: the sites this command publishes, pushes or uploads to, as the project's files stand now
    (`sent_to.sites`)."""
    from server.services import sent_to, terminal_policy
    if d.cwd is None or not terminal_policy.ask_rules(d.command, cwd=d.cwd) & terminal_policy.SENDS_RULES:
        return frozenset()
    try:
        return await asyncio.to_thread(sent_to.sites, d.command, Path(d.cwd))
    except Exception:  # noqa: BLE001 — not known: the click opens nothing, and the site's own card comes
        return frozenset()


async def _opened_by_the_click(d: _Draft, sites: frozenset[str], conversation_id: str | None) -> frozenset[str]:
    """v0.1.69: of `sites`, which the command's own card was about, those the user's click on it opens to this run: a
    push's always, since that card shows where it goes. Any other one not where only outside content named it: the
    site's own card says so."""
    from server.orchestrator import untrusted
    from server.services import net_policy, sent_to
    if not sites:
        return sites
    shown, seen, opened = await asyncio.to_thread(sent_to.pushes, d.command, Path(d.cwd)), untrusted.external_seen(), set()
    for site in sites:
        host, port = net_policy.split_port(site)
        if site in shown or await net_policy.judge(host, conversation_id, turn_seen=seen, port=port) != "outside_only":
            opened.add(site)
    return frozenset(opened)


async def _push_opens(d: _Draft, args: dict, conversation_id: str | None) -> dict:
    """v0.1.69: `push_opens` for the card of a push that isn't alone in its line, where that card asks for the push's site
    too (`net_policy.asked_with_a_push`), else {}. Not where every step asks: each question has its own card there. Only for
    a command that stays in the sandbox and doesn't ask to change the repository's settings: the kernel holds them there,
    so what they say now stands until the push. Not under a `git_config` yes given earlier, nor where a step points git
    at another repository's settings (`.git/commondir`, which isn't held): a push that then goes elsewhere meets that
    site's own card."""
    from server.services import net_policy, sent_to, terminal_policy
    if (d.cwd is None or d.outside or args.get("git_config") is True
            or "git-push" not in terminal_policy.ask_rules(d.command, cwd=d.cwd) or await _asks_for_everything()):
        return {}
    try:
        later = await asyncio.to_thread(sent_to.push_later, d.command, Path(d.cwd))
        key = await net_policy.asked_with_a_push(later[0], later[2], conversation_id, d.cwd) if later else None
    except Exception:  # noqa: BLE001 — not known: the push's card says nothing of the site, and the site's own comes
        return {}
    return {"push_opens": (key, later[1])} if key else {}


async def _also_asked(d: _Draft, conversation_id: str | None) -> dict:
    """What the card of a command with folders to open names besides the command: the folders, and the sites its text names
    that would each ask before it runs (`net_policy.asked_with_a_card`), so that one yes answers all of it."""
    from server.services import net_policy
    if not d.write_also:
        return {}
    offline = d.network.get("offline") or await _asks_for_everything()      # there each question has its own card
    try:
        sites = () if offline else await net_policy.asked_with_a_card(d.command, conversation_id, folder=d.cwd, unread=d.unread_online)
    except Exception:  # noqa: BLE001 — not known: the site's own card comes
        sites = ()
    return {"write_also": d.write_also, **({"also_sites": sites} if sites else {})}


async def _command_card(d: _Draft, args: dict, confirm_command, conversation_id: str | None) -> dict | None:
    """The command's own card: layer ②, `unreadable`, "ask for every command", or layer ③ with no sandbox to run it
    in."""
    from server.services import terminal_policy
    command, argv, verdict = d.command, d.argv, d.verdict
    if confirm_command is None:
        # Layer ②, `unreadable`, "ask for every command", or layer ③ with no sandbox to run it in.
        # Listed as the card would have read (approvals._command_request), U14 c.
        from server.services import approvals as _approvals, card_purpose
        ask_all = await _asks_for_everything()
        result = {"ok": False, "error": await _unattended(
            "run_command requires user confirmation, which is not available in this context"
            if verdict.level == "ask" or ask_all or d.write_also else
            "this command would run outside the sandbox here (it is switched off or cannot start), "
            "which needs the user's OK, and nobody can be asked here",
            _approvals._command_request(command, sorted(terminal_policy.ask_rules(command, cwd=d.cwd, outside=d.outside)),
                                        None,
                                        ask_all=ask_all or bool(d.write_also), unsandboxed=bool(d.out_kw), lang=await card_purpose.language(),
                                        why=card_purpose.shown_name(args.get("why"), 300),
                                        run_later=d.later_line if d.lift else ()),
            conversation_id)}
        if fire_runs_commands(conversation_id):     # ASK1-b: refused and listed; an "ask" mode says where to switch
            result["note"] = (FIRE_ASK_ALL_NOTE if ask_all and await _chose_ask_every_step(conversation_id) else
                              FIRE_REFUSED_NOTE)
        return result
    from server.services import card_purpose, permissions
    permissions.LAST_DECISION.set(None)        # S2a-1: only this call's own decision counts below
    # SMART-8: the model's reason reaches the ordinary card too (its purpose line, marked as Arslan's words). HR-3 review
    # round 1: as the card shows it, a url's userinfo off before the cut (`card_purpose.shown_name`).
    said = card_purpose.shown_name(args.get("why"), 300)
    about = await _sends_to(d)
    approved = await confirm_command(command, argv, **({"why": said} if said else {}), **d.net_kw,
                                     **_delete_kw(d, d.run_outside), **d.out_kw,
                                     **({"run_later": d.later_line} if d.lift and d.later_line else {}),
                                     **({"opens": d.opens} if d.opens else {}),
                                     **await _also_asked(d, conversation_id),
                                     **await _push_opens(d, args, conversation_id),
                                     **({"let_out": True} if d.outside else {}))   # v0.1.66: it runs outside already
    if not approved:
        return _not_run("user declined this command", "this command")
    # S2a-1 (the user, via ⓪Plan): only an explicitly recorded click unlocks the bare run — decide's
    # record of this card, answered by the user. Nothing recorded (a yes from any other path) keeps
    # the command wrapped.
    decided = permissions.LAST_DECISION.get()
    d.unwrapped, d.kept_wrapped = _bare_once(
        command, by_user=confirm_command is not None and decided is not None and decided.by == "user", cwd=d.cwd)
    d.run_outside = d.run_outside or d.unwrapped
    d.by_grant = d.by_grant and not d.unwrapped     # a bare run is the user's click on its card, not the grant
    d.net_clicked = d.net_due and decided is not None and decided.by == "user"
    d.clicked = decided is not None and decided.by == "user"
    d.by_mode = decided is not None and decided.by == "mode"
    if d.clicked and about:
        # a file that changed while the card stood takes the site out
        d.sends = await _opened_by_the_click(d, about & await _sends_to(d), conversation_id)
    if d.lift and not d.clicked:
        return _run_later_refused(d.later)          # a yes that wasn't the user's click on this card (fails closed)
    return None


async def _network(d: _Draft, args: dict, conversation_id: str | None) -> dict | None:
    """The last stage: the network after outside content, unless the card's click answered it."""
    if not d.offline_reason:     # an unread command already runs offline: nothing after outside content can add to it
        kept = d.network.get("note") if d.unread_online else None      # v0.1.66: the unread-online note stays
        d.network = {} if d.net_clicked else await _network_after_outside_content(
            d.command, args, sandbox_on=d.sandbox_on, run_outside=d.run_outside, unwrapped=d.unwrapped,
            conversation_id=conversation_id)
        if kept:
            d.network = {**d.network, "note": " ".join(filter(None, (kept, d.network.get("note"))))}
    if d.network.get("refused"):
        return {"ok": False, "error": d.network["refused"], **({"code": d.network["code"]} if "code" in d.network else {})}
    # NET-b: the pre-flight, beside NET-a's rule above (`_network_after_outside_content`, `_where_it_runs`):
    # a command that will run online in the sandbox, through the proxy that judges each site (not offline, not let out
    # of the sandbox, not bare), asks NET-a's card up front for a site its text names that only outside content named, or
    # that it will connect to and nobody approved (v0.1.69).
    # Here, after the command's own card, so a command refused anyway asks nothing more. The proxy stays the enforcement:
    # on a no (or with nobody to ask) the command still runs without the grant, told so (`network["note"]`), and the
    # card after the run isn't asked again for those hosts (`preflight_refused`, tool_execute).
    from server.services import command_sandbox, net_policy, terminal_exec
    if (not d.network.get("offline") and not d.offline_reason and not terminal_exec.OFFLINE.get()
            and d.sandbox_on and command_sandbox.available()
            and not d.run_outside and not d.unwrapped):
        refused = await net_policy.preflight(d.command, conversation_id, clicked=d.sends, folder=d.cwd,
                                             unread=d.unread_online)
        if refused:
            d.network = {**d.network, "note": " ".join(filter(None, (d.network.get("note"), refused["note"]))),
                         "preflight_refused": refused["hosts"]}
    return None


def _own_folder_holds(d: _Draft) -> None:
    """After every stage has passed: a sub-session's command stays in the sandbox (SUB5c)."""
    if d.own:          # SUB5c: an approved bare call stays in the sandbox too (its Apple Events stay blocked there)
        d.run_outside, d.by_grant, d.unwrapped, d.kept_wrapped = False, False, False, d.kept_wrapped or d.unwrapped
