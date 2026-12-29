"""Per-turn full tool-call trace via a contextvar (mirrors usage_sink). Populated by the
tool loop, drained by RunRecorder.finalize into RunStep.detail — kept OUT of the WS stream
so full args/raw results never bloat client traffic."""
from __future__ import annotations

import itertools
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar

from server.services.run_recorder import RUN_RAW_CAP

_log = logging.getLogger(__name__)
_trace: ContextVar[list[dict] | None] = ContextVar("run_trace", default=None)
# SBX-7: a sandbox denial of the command being run, waiting for that call's entry. A dict, so a note made in a
# task the call awaits (asyncio.wait_for copies the context) still reaches it. S2a-3 step 3's offline mark rides with it.
_denial: ContextVar[dict | None] = ContextVar("run_denial", default=None)
_prompt: ContextVar[dict | None] = ContextVar("run_prompt", default=None)
# v0.1.64 INB2: whether the run's turns took in anything off the "about you" allowlist (untrusted.known_local,
# #475 F2); None until a turn of the run ends.
_outside: ContextVar[dict | None] = ContextVar("run_outside", default=None)
# RL1 (v0.1.66): the call being handled, an Arslan serial (never the model's call id, which some servers reuse from
# step to step). Its trace entry and its `tool_call` / `tool_result` events carry it, so the run's steps pair with
# their entries by it (`RunRecorder._merge_tool_trace`), not by order. The events themselves are not changed: the
# recorder reads it as each event passes (`RunRecorder.tee`); since v0.1.66 the frame it passes on to the window
# carries it as `call`, the key of the step's row (a card drawn at its step).
_call: ContextVar[int | None] = ContextVar("run_call", default=None)
_serial = itertools.count(1)
#: Whether the text of the write or edit being handled is kept nowhere but in the call and the file
#: (`file_tools.never_kept`), as its line found it. A dict, as `_denial` is; new for each call.
_unkept: ContextVar[dict | None] = ContextVar("run_unkept", default=None)


#: The tools that start a program for the model, each marked with where that program ran (`note_ran`). Not among them:
#: ssh_run (another machine), a connected server's tools, the desktop_* and browser_* tools, an installation and
#: Arslan's own fixed helpers (git, ps, a file converter).
COMMAND_TOOLS = frozenset({"run_command", "verify", "run_python", "mac_applescript", "mac_run_shortcut"})


def _cap(s: str) -> str:
    return s if len(s) <= RUN_RAW_CAP else s[:RUN_RAW_CAP]


def record(*, tool: str, args, result, ok: bool, error: str | None, ms: int | None) -> None:
    buf = _trace.get()
    if buf is None:
        return
    from server.services import tool_review
    args = tool_review.shown_args(tool, args, result if isinstance(result, dict) else None)
    try:
        args_full = json.dumps(args, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        args_full = str(args)
    result_str = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    entry = {
        "tool": tool,
        "args_full": _cap(args_full),
        "result_raw": _cap(result_str),
        "ok": bool(ok),
        "error": (_cap(error) if error else None),
        "ms": ms,
    }
    # INB6: the files a read read, whole. result_raw is cut at RUN_RAW_CAP, which loses most of a search's matches.
    if isinstance(result, dict) and result.get("ok") and tool in ("read_file", "search_files"):
        found = [result.get("path")] if tool == "read_file" else [m.get("path") for m in result.get("matches") or ()]
        paths = list(dict.fromkeys(path for path in found if path))
        if paths:
            entry["paths"] = paths
    held = _denial.get()
    denial = held.pop("code", None) if held is not None else None
    if denial:
        entry["denial"] = denial                     # SBX-7: kept whole however long the output result_raw cuts
    offline = held.pop("offline", None) if held is not None else None
    if offline:
        entry["offline"] = offline                   # S2a-3 step 3: SBX-8's count of unread commands run offline
    ran_in = held.pop("ran_in", None) if held is not None else None
    sites = held.pop("net_reached", None) if held is not None else None
    if sites is not None:
        entry["net_reached"] = sites                 # `note_net`: as it grows, for a command that outlives its call
    if tool in COMMAND_TOOLS:
        # v0.1.68 (`note_ran`). A call that started nothing says so too: with neither, a step is from before the mark.
        entry |= {"ran_in": ran_in} if ran_in else {"not_started": True}
    unfinished = held.pop("unfinished", None) if held is not None else None
    if unfinished:
        entry["unfinished"] = unfinished             # v0.1.69 (`note_unfinished`)
    page = held.pop("page", None) if held is not None else None
    cut = held.pop("cut", None) if held is not None else None
    if page and ok:                                  # `note_page`: a call that failed after it opened none
        source = result.get("source") if isinstance(result, dict) else None     # web_extract's receipt, as delivered
        cut = cut or isinstance(source, dict) and source.get("truncated") is True
        entry["page"] = {**page, "partial": True} if cut else page
    if isinstance(result, dict) and isinstance(result.get("exit_code"), int):
        entry["exit_code"] = result["exit_code"]
    if isinstance(result, dict) and result.get("sandbox_denied"):
        # v0.1.66 reply area: the sandbox stopped this command (terminal_exec.explain). Kept whole here, since
        # result_raw is cut at RUN_RAW_CAP, so the step's detail and the footer can say "stopped by the sandbox".
        entry["sandbox_denied"] = True
    if isinstance(result, dict) and isinstance(result.get("ran"), dict):
        # v0.1.66: run_command's own window (executors), whole: result_raw is cut at RUN_RAW_CAP, and `ran` comes last.
        entry["ran"] = {k: result["ran"][k] for k in ("started", "ended") if isinstance(result["ran"].get(k), (int, float))}
    card_wait = held.pop("card_wait", None) if held is not None else None
    if card_wait is not None:
        entry["card_wait_ms"] = card_wait            # v0.1.66: a card for this call was shown and answered
    if isinstance(result, dict) and not ok:
        # RL1: why it didn't run, for the step's label ("refused", not "ran and failed"): R5's `executed: False`, and
        # the refusal's own code.
        if result.get("executed") is False:
            entry["not_run"] = True
        if isinstance(result.get("code"), str):
            entry["code"] = result["code"]
    call = _call.get()
    if call is not None:
        entry["call"] = call
    buf.append(entry)


@contextmanager
def handling_call():
    """RL1: one call of a reply, from its first gate to its recorded result (`tool_batch`'s loop)."""
    token, unkept = _call.set(next(_serial)), _unkept.set({})
    try:
        yield
    finally:
        _call.reset(token)
        _unkept.reset(unkept)


def current_call() -> int | None:
    return _call.get()


def note_unkept(left_out: bool) -> None:
    held = _unkept.get()
    if held is not None:
        held["text"] = left_out


def unkept() -> bool:
    return bool((_unkept.get() or {}).get("text"))


def note_denial(code: str) -> None:
    """SBX-7: the sandbox stopped the command being run. The code goes on that call's entry, and from there on
    the run step's `ref`. It never goes on the result, which the model and every other payload read (card
    §"The two numbers"). The codes: `eperm` (SBX-3) and `proxy`, the local proxy's refusal (#668 ruling)."""
    held = _denial.get()
    if held is not None:
        held["code"] = code


def note_offline(reason: str) -> None:
    """S2a-3 step 3: the command being run ran offline in the sandbox with no card, because of `reason`
    (`unreadable`). Like a denial, it goes on that call's entry and the run step's `ref`, where SBX-8 counts it, and
    never into what the model reads."""
    held = _denial.get()
    if held is not None:
        held["offline"] = reason


def note_ran(where: str) -> None:
    """v0.1.68: a program for the call being handled has started, and where: `sandbox`, `allowed` (outside it, with a
    permission) or `sandbox_off` (outside it, because the sandbox is switched off or can't start). Made by the runner
    once the program runs, never from what the call asked for. Like the offline mark it goes on that call's entry and
    the run step's `ref`, never into what the model reads. A record for the progress page only: no decision reads it.
    Of several programs of one call (verify), one outside counts."""
    held = _denial.get()
    if held is not None and held.get("ran_in") in (None, "sandbox"):
        held["ran_in"] = where


def ran_unrecorded() -> str | None:
    """`note_ran` of a call that was stopped before its result was recorded: its step has no entry."""
    held = _denial.get()
    return held.get("ran_in") if held is not None else None


@contextmanager
def counting():
    """v0.1.69: around what is kept for a count (`note_net`): an error there leaves the count out, and never keeps a
    command from starting or a step or a run from being saved. Its kind is logged alone: its text could name a site."""
    try:
        yield
    except Exception as exc:  # noqa: BLE001 — as above
        _log.warning("the sites a command reached weren't kept (%s)", type(exc).__name__)


def note_net(reached: set) -> None:
    """v0.1.69: a program of the call being handled has network through Arslan's proxy, and `reached` is the proxy's own
    record of the sites it opened for it (`net_policy.Run.opened`), which grows while the program runs. It goes on that
    call's entry and the step's detail, whole however long the output `result_raw` cuts, and never into what the model
    reads. A record only: no decision reads it."""
    with counting():
        if (held := _denial.get()) is not None:
            held.setdefault("net_reached", []).append(reached)


def net_unrecorded() -> list[set] | None:
    """`note_net` of a call that was stopped before its result was recorded: its step has no entry."""
    held = _denial.get()
    return held.get("net_reached") if held is not None else None


def note_page(url: str, title: str | None) -> None:
    """The web page the call being handled got its text from: where it ended, and its title. Like the marks above it goes
    on that call's entry and the run step's `ref`, never into what the model reads (`opened_pages`)."""
    from server.services import opened_pages
    held = _denial.get()
    if held is not None:
        held["page"] = opened_pages.page(url, title)


def note_cut() -> None:
    """The text of the page being read was cut: the model gets its beginning alone (`note_page`)."""
    held = _denial.get()
    if held is not None:
        held["cut"] = True


def note_unfinished(fact: dict) -> None:
    """v0.1.69: the command being run had not ended by itself when its call returned or was stopped: what the line
    under the reply is drawn from (`background_tasks.fact`). Like the marks above it goes on that call's entry and the
    run step's `ref`, never into what the model reads."""
    held = _denial.get()
    if held is not None:
        held["unfinished"] = fact


def unfinished_unrecorded() -> dict | None:
    """`note_unfinished` of a call that was stopped before its result was recorded: its step has no entry."""
    held = _denial.get()
    return held.get("unfinished") if held is not None else None


def marks_apart() -> dict:
    """v0.1.69: for a command that may outlive its call, in the task that runs it: its marks go into a holder of its
    own. `join_marks` gives the call those there are by then; a later one (how it ended) belongs to no call any more,
    and in the turn's holder it would land on the next one."""
    _denial.set(held := {})
    return held


def join_marks(marks: dict) -> None:
    held = _denial.get()
    if held is None:
        return
    if marks.get("ran_in"):
        note_ran(marks["ran_in"])
    held.update({key: marks[key] for key in ("code", "offline") if marks.get(key)})
    held["net_reached"] = marks.setdefault("net_reached", [])       # the same list: one that starts later is in it too


def note_card_wait(ms: int) -> None:
    """v0.1.66 step list: a card for the call being handled was shown and answered after `ms` (permissions._ask, the
    ledger's own wait_ms). It goes on that call's entry and from there on the step's detail, so the list says the
    step waited for the user only where a card was really shown; other time before a run is never called a wait
    (#1096 audit). Several cards on one call add up."""
    held = _denial.get()
    if held is not None:
        held["card_wait"] = int(held.get("card_wait") or 0) + max(0, int(ms))


def snapshot() -> list[dict]:
    return list(_trace.get() or [])


def extend(entries: list[dict]) -> None:
    """K9a: a call that ran next to others recorded into a list of its own; its entries join the turn's
    trace in the reply's order (parallel_reads.Batch.take)."""
    buf = _trace.get()
    if buf is not None:
        # RL1: the call ran in a task of its own, started before its turn in the loop; it is that turn now.
        call = _call.get()
        buf.extend(entries if call is None else [{**entry, "call": call} for entry in entries])


def record_prompt(*, system_prompt: str | None, injected_kb: str | None = None,
                   injected_kb_sources: list | None = None) -> None:
    d = _prompt.get()
    if d is None:
        return
    d["system_prompt"] = system_prompt
    d["injected_kb"] = injected_kb
    d["injected_kb_sources"] = injected_kb_sources


def prompt_swapped(old: str, new: str) -> None:
    """W2: the recorded prompt names the system text really sent, once the turn knows its model."""
    d = _prompt.get()
    if d is not None and str(d.get("system_prompt") or "").startswith(old):
        d["system_prompt"] = new + d["system_prompt"][len(old):]


def prompt() -> dict:
    d = _prompt.get()
    return dict(d) if d else {"system_prompt": None, "injected_kb": None, "injected_kb_sources": None}


def record_outside(seen: bool) -> None:
    """A turn of this run ended (tool_loop.run_native): whether it took in anything off INB2's allowlist.
    Any turn that did makes the run's record yes."""
    holder = _outside.get()
    if holder is not None:
        holder["seen"] = bool(holder["seen"]) or bool(seen)


def outside() -> bool | None:
    """The run's record for `runs.read_outside`; None when no turn of the run ended (counts as yes)."""
    holder = _outside.get()
    return None if holder is None else holder["seen"]


@contextmanager
def collecting():
    buf: list[dict] = []
    prompt_bucket = {"system_prompt": None, "injected_kb": None, "injected_kb_sources": None}
    token = _trace.set(buf)
    ptoken = _prompt.set(prompt_bucket)
    otoken = _outside.set({"seen": None})
    dtoken = _denial.set({})
    try:
        yield buf
    finally:
        _trace.reset(token)
        _prompt.reset(ptoken)
        _outside.reset(otoken)
        _denial.reset(dtoken)
