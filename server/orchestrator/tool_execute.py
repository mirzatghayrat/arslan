"""The execute stage of one tool call (LOOP1 c2): the call passed every gate, so run its executor with what the gates
settled, under its limit, and turn what can go wrong into what the model is told. It records nothing: `_run_tool` does."""
from __future__ import annotations

import asyncio
import logging

from arslan.execution_budget import BudgetExceeded, OverTime, own_work
from server.orchestrator import command_gate, parallel_reads
from server.orchestrator.turn_state import TOOL_TIMEOUT_S, ToolTurn
from server.registry import tool_time
from server.services import terminal_exec

logger = logging.getLogger(__name__)

# 0.1.62 F1: run_command's backstop stops this much before the turn's own timeout, so the order
# is fixed: the command's limit first (with its output), this backstop next, the turn last.
_RUN_COMMAND_BACKSTOP_RESERVE_S = 10.0
#: What to do instead, for a step refused over what looks like a secret: here, and before its line (`tool_loop`).
NO_SECRETS = ("Don't put secrets in files or commands: read them from an environment variable or a file the user "
              "names.")
# Task-record refusals that end one call, never the turn or the job (`run_executor`): what the model is told.
_REFUSED_STEP = {
    "task_reconciliation_required": "This exact action already ran and its outcome is unknown. Do not repeat it; "
                                    "tell the user to check whether it happened.",
    "task_action_already_completed": "This exact action already succeeded in an earlier run of this task. Do not "
                                     "repeat it.",
    # D6 (K3's Claude run, T2 r2): it used to stop the whole background job.
    "task_action_arguments_not_journalable": (
        "This step did not run: its arguments can't go into the task record. They are over 256 KB, or contain "
        f"something that looks like a secret (a password, key, token or cookie value). {NO_SECRETS} Split a very "
        "long write into several smaller ones."),
}


async def run_executor(tool_key, args, executor, plan: command_gate.CommandPlan, budget, turn: ToolTurn) -> dict:
    """Run `executor` for this call and return its result, or what the model is told instead."""
    tool_timeout_s, conversation_id, caller, turn_adapter = (
        turn.tool_timeout_s, turn.conversation_id, turn.caller, turn.turn_adapter)
    command, run_outside, by_grant, sandbox_on = plan.command, plan.run_outside, plan.by_grant, plan.sandbox_on
    unwrapped, kept_wrapped, network = plan.unwrapped, plan.kept_wrapped, plan.network
    # Caller identity (brain-P2 Task 1): set ONLY around the executor call so a
    # memory-write executor can read who is calling (host vs. spawn) and fail-closed
    # (refuse) when no caller was threaded through. Reset in finally — zero residual
    # pollution across dispatches/turns, including on the exception paths below.
    from server.orchestrator import tool_caller, turn_model
    _ct = tool_caller.set_caller(caller) if caller is not None else None
    # 0.1.63 D5: the model THIS turn runs on, for web_search's choice of the provider's own search. Always set
    # (None included) so a value from an outer context can't stand in for this turn's.
    _mt = turn_model.set_model(turn_adapter)
    try:
        from server.services.task_service import current as current_task
        from server.services.task_repository import TaskError
        # S4a (⓪Plan review, fixes 2 and 3, follow-up B): the grant was read before any card and may have been taken
        # back since. Read it again now — after every card, and before the task runtime's admission fence, inside
        # which nothing is awaited (task_service.execute_tool). Gone: the command runs in the sandbox, or, where none
        # can start (switched off, seatbelt unavailable), not at all. Its ledger row is written only once the
        # executor was invoked: never for a command that did not run.
        grant_use = {"found": None, "invoked": False}
        ran_outside, result = run_outside, None
        if by_grant:
            from server.services import command_sandbox
            grant_use["found"] = await command_gate._outside_grant(conversation_id, command)
            if grant_use["found"] is None:
                ran_outside = False
                if not (sandbox_on and command_sandbox.available()):
                    result = {"ok": False, "executed": False,
                              "error": "this conversation's permission to run commands outside the sandbox was "
                                       "taken back while this one waited; it did not run",
                              "note": "Ask the user again if it is still needed."}

        async def execute(admitted_args):
            # v0.1.69 (rule 3): read again as the call starts: a command may have started alone while it waited
            from server.services import background_tasks
            refused = background_tasks.beside(tool_key, conversation_id)
            if refused is not None:
                return refused | {"not_started": True}          # no grant used
            grant_use["invoked"] = True            # the executor is invoked now (no await before this line)
            # v0.1.69: the one cut. A call has its own work's time, `tool_time.most` at the longest; a card of it that
            # waits for the user stops that clock (`own_work`). A tool that works with something slow declares its own
            # limit (`timeout_s`): the default cut a Notes look on a real Mac (0.1.53).
            # A goal's own check ends in its call (`check_s`): the host waits for it, not the model.
            own = getattr(executor, "check_s" if turn.host_check else "timeout_s", None)
            # v0.1.66 (7): a tool's own limit wins over the user's setting, as Settings says; the setting is for the
            # rest. Its floor is the loop's limit capped at the built-in default: a tool's own limit under it gets
            # that, as before, and a raised setting doesn't stretch a tool that declares less.
            timeout = (max(min(tool_timeout_s, TOOL_TIMEOUT_S), float(own)) if isinstance(own, (int, float))
                       else tool_timeout_s)
            if not turn.host_check:
                timeout = min(timeout, float(tool_time.most(tool_key)))
            if tool_key == "run_command" and budget:
                timeout = max(0.0, min(timeout, budget.remaining_seconds() - _RUN_COMMAND_BACKSTOP_RESERVE_S))
            try:
                return await own_work(lambda: executor.execute(admitted_args), timeout)
            except OverTime:
                logger.error("tool %s hung: cut after %.0f s of its own work, it should have answered by itself",
                             tool_key, timeout)
                raise
        runtime = current_task()

        async def run_once(outside: bool) -> dict:
            from server.services import command_sandbox
            token = terminal_exec.OUTSIDE_SANDBOX.set(outside)
            clicked = command_sandbox.CLICKED.set(plan.clicked)
            bare = terminal_exec.UNWRAPPED.set(outside and unwrapped)
            later = terminal_exec.HOLD_RUN_LATER.set(outside and plan.holds_run_later)   # HR-1, the outside floor
            no_lctl = terminal_exec.HOLD_LAUNCHCTL.set(plan.holds_launchctl)   # v0.1.66: the floor, out or sandbox off
            git_config = terminal_exec.GIT_CONFIG.set(not outside and plan.git_config)   # HR-1b: the sandbox only
            once = terminal_exec.OPEN_ONCE.set(None if outside else plan.open_once)       # SBX-5b: the sandbox only
            opens = terminal_exec.OPENS.set(plan.opens)     # the protected places the click opened (the sandbox only)
            also = terminal_exec.WRITE_ALSO.set(() if outside else plan.write_also)       # as `opens`
            sends = terminal_exec.SENDS.set(plan.sends)                             # v0.1.69
            only = terminal_exec.SANDBOX_ONLY.set(plan.sandbox_only)                # ASK1-b G2: a fire's command
            unread = terminal_exec.UNREAD.set(tool_key == "run_command" and plan.unread_online)   # v0.1.66
            check = terminal_exec.HOST_CHECK.set(turn.host_check)      # L6 review: a goal's check is never moved
            # v0.1.66: the settings the gate read; none where no gate ran (`NOT_A_COMMAND`)
            switch = terminal_exec.GATE_READINGS.set(plan.readings if tool_key == "run_command" else None)
            # B5: a plan-mode command runs read-only; the executor reads this conversation's mode again as it starts.
            read_only = terminal_exec.READ_ONLY.set(plan.read_only)
            whose = terminal_exec.CONVERSATION.set(conversation_id if tool_key == "run_command" else None)
            # v0.1.69: whether asking for the network can turn it on: not in wrap-up, nor with nobody to ask
            from server.services import permissions
            cut_here = bool(network.get("offline")) and not terminal_exec.OFFLINE.get()
            ask_network = terminal_exec.ASK_NETWORK.set(cut_here and permissions.current_asker() is not None)
            # S2a-1 piece 2: offline after outside content (wrap-up may have set it too).
            cut = terminal_exec.OFFLINE.set(True) if network.get("offline") else None
            try:
                return (await runtime.execute_tool(tool_key, args, execute, host_check=turn.host_check) if runtime
                        else await execute(args))
            finally:
                if cut is not None:
                    terminal_exec.OFFLINE.reset(cut)
                terminal_exec.ASK_NETWORK.reset(ask_network)
                terminal_exec.CONVERSATION.reset(whose)
                terminal_exec.READ_ONLY.reset(read_only)
                terminal_exec.SANDBOX_ONLY.reset(only)
                terminal_exec.SENDS.reset(sends)
                terminal_exec.UNREAD.reset(unread)
                terminal_exec.HOST_CHECK.reset(check)
                terminal_exec.GATE_READINGS.reset(switch)
                terminal_exec.WRITE_ALSO.reset(also)
                terminal_exec.OPENS.reset(opens)
                terminal_exec.OPEN_ONCE.reset(once)
                terminal_exec.GIT_CONFIG.reset(git_config)
                terminal_exec.HOLD_LAUNCHCTL.reset(no_lctl)
                terminal_exec.HOLD_RUN_LATER.reset(later)
                terminal_exec.UNWRAPPED.reset(bare)
                command_sandbox.CLICKED.reset(clicked)
                terminal_exec.OUTSIDE_SANDBOX.reset(token)
        if result is None:
            try:
                async with parallel_reads.executing():      # K9a: the next read's gates may start now
                    result = await run_once(ran_outside)
            except asyncio.CancelledError:
                grant_use["found"] = None          # a stop: no row written while the task is being cancelled
                raise
            finally:
                found, grant_use["found"] = grant_use["found"], None
                # B5: a run the executor made read-only (plan mode as it started) stayed in the sandbox: no grant used.
                read_only = isinstance(result, dict) and bool(result.pop("read_only", False))
                # v0.1.66 (#1095 review): a command the executor refused before it started (`setting_changed`) ran
                # nowhere: no grant used, no ledger row, not run outside (the rule above: no row for a command that
                # did not run).
                not_started = isinstance(result, dict) and bool(result.pop("not_started", False))
                ran_outside = ran_outside and not read_only and not not_started
                if found is not None and grant_use["invoked"] and not read_only and not not_started:
                    from server.services import background_jobs, permissions
                    await permissions.note_standing(command_gate._outside_request(command), permissions.Context(
                        conversation_id, job_id=background_jobs._inside_job.get()), found)
            if by_grant and not ran_outside and not read_only and not not_started and isinstance(result, dict):
                result["grant_note"] = ("this conversation's permission to run commands outside the sandbox was "
                                        "taken back; it ran in the sandbox")
            # v0.1.69: a command that was handed back names the sites when `process` reads its end
            ended, unread = (result.pop("net_refused_by", ""), result.pop("net_unread", False)) \
                if tool_key == "process" and isinstance(result, dict) else ("", plan.unread_online)
            # and a site refused in a run that ended with success brings no card: the result keeps it, and its note says so.
            # With nobody to ask it is listed all the same: it may be what is missing later.
            from server.services import permissions
            if (tool_key in ("run_command", "verify") or ended) and isinstance(result, dict) \
                    and result.get("net_refused") and (
                        not terminal_exec.succeeded(result) or permissions.current_asker() is None):
                # NET-a: the proxy refused sites this run reached (a command's, or verify's smoke test: Codex round 1,
                # F8, named by its own command); the user is asked once whether commands in this conversation may
                # reach them (net_policy.offer), and the model reads the answer.
                # NET-b: a host the pre-flight card already asked about (and was refused) isn't asked again.
                from server.services import net_policy
                asked = set(network.get("preflight_refused") or ())
                answer = await net_policy.offer([host for host in result.pop("net_refused") if host not in asked],
                                                ended or command or result.get("command", ""), conversation_id,
                                                unread=unread)
                if answer:
                    result["network_note"] = f"{result.get('network_note') or ''} {answer}".strip()
        # A stop goes back to the model with its note, to find another way (the calibration of 2026-11-07).
        if tool_key == "run_command" and ran_outside and isinstance(result, dict):
            result["ran_outside_sandbox"] = True
        if tool_key == "run_command" and kept_wrapped and isinstance(result, dict):
            result["kept_wrapped"] = True      # the hint names mac_applescript (recovery_hints)
            if plan.kept_for_comment:
                result["kept_for_comment"] = True   # only its comments kept it wrapped: the hint says so
        # #1149 review: a command that ran offline after all isn't told it ran online; the runner's flag is the tool
        # loop's alone, taken off whatever the tool and the note (audit P2-4)
        fell = isinstance(result, dict) and result.pop("fell_offline", False)
        if tool_key == "run_command" and isinstance(result, dict) and (fell or network.get("note")):
            from server.services import sandbox_proxy
            note = (sandbox_proxy.HELD_NOTE if fell == "held" else
                    (command_gate.UNREAD_FELL_OFFLINE_NOTE if plan.unread_online else command_gate.FELL_OFFLINE_NOTE)
                    if fell else network["note"])
            result["network_note"] = " ".join(filter(None, (note, result.get("network_note"))))
        if tool_key == "run_command" and plan.offline_reason and isinstance(result, dict):
            # S2a-3 step 3: an unread command ran offline with no card. SBX-8 counts these from the run step (run_trace),
            # never from this result.
            result["offline_reason"] = plan.offline_reason
            from server.orchestrator import run_trace
            run_trace.note_offline(plan.offline_reason)
    except TaskError as exc:
        if exc.code not in _REFUSED_STEP:
            raise
        # 0.1.44: refuse the repeat, never the turn. The model is told why. D6: a step whose
        # arguments can't go into the task record is refused alone, before it runs; the task goes on.
        result = {"ok": False, "external": False, "code": exc.code, "error": _REFUSED_STEP[exc.code]}
    except BudgetExceeded:
        raise
    except TimeoutError:
        # M2 counts the run_command wording (0.1.62 F1): keep it as it is.
        from server.services.task_service import effect_of
        result = ({"ok": False, "code": "time_limit", "error": "stopped by the time limit; no output was captured"}
                  if tool_key == "run_command" else {"ok": False, "error": f"tool '{tool_key}' timed out" + (
                      "" if await effect_of(tool_key, args) == "read" else
                      ". It isn't known whether it finished: check what it did before you call it again")})
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": f"tool '{tool_key}' failed: {exc}"}
    finally:
        turn_model.reset_model(_mt)
        if _ct is not None:
            tool_caller.reset_caller(_ct)
    return result
