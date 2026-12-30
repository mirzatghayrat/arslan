"""What a reply did, folded and in plain words (0.1.58 §1).

Two views of one recorded Run, both built from what is already stored — the Run row and
its tool_call RunSteps (whose detail carries args_full / result_raw from run_trace, and
the narration Arslan said before the call):

* ``summary`` — the footer row under a reply: how many steps, how many did not work,
  how long, which model, what it used. Rides on every history row, so a reloaded
  conversation shows the same row as a live one.
* ``entries`` — the list that opens under it: narration and steps in order, each step
  with the few things a person wants to see (the query and the links, the file, the
  command and its first lines). Raw input/output is included only when the user turned
  on 设置 › 通用 › 显示技术细节; otherwise it is not sent at all.

The client draws the words (i18n); this module returns data, never sentences.
"""
from __future__ import annotations

import functools
import json
from datetime import datetime
from typing import Any

#: Starting, checking and stopping background work is shown by the job card itself, so a
#: successful one is not a step of the reply (web/src/stores/arslanStore.ts JOB_TOOLS —
#: the guard test test_run_process.py keeps the two lists equal).
JOB_TOOLS = frozenset({"start_background_work", "background_status", "stop_background_work"})

LINK_LIMIT = 5          # web_search links shown
HEAD_LINES = 5          # command / script output lines shown (Codex: 5 + "+N lines")
TEXT_CAP = 600          # any one shown value
ARGS_SHOWN = 6          # key/value rows for a tool without its own view
DIFF_LINES = 40         # an edit's diff lines shown (v0.1.66 step list); the rest is "+N lines"


def utc(when: datetime | None) -> str | None:
    """A stored time (naive UTC) marked as UTC, so a browser does not read it as local time; None stays None."""
    return when.isoformat() + "Z" if when else None


def _load(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None          # capped at RUN_RAW_CAP mid-value: not parseable, fall back


def _short(value: Any, cap: int = TEXT_CAP) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.split()) if "\n" not in text else text
    return text if len(text) <= cap else text[:cap] + "…"


def _cut(text: str, cap: int) -> str:
    """One line of code or output as it is (v0.1.66: indentation kept, unlike `_short`), cut at `cap`."""
    return text if len(text) <= cap else text[:cap] + "…"


def _head(text: Any) -> dict:
    lines = [ln for ln in str(text or "").splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    return {"lines": [_cut(ln, 300) for ln in lines[:HEAD_LINES]], "more": max(0, len(lines) - HEAD_LINES)}


def _args(step_detail: dict) -> dict:
    args = _load(step_detail.get("args_full"))
    if not isinstance(args, dict):
        args = _load(step_detail.get("args_summary"))
    return args if isinstance(args, dict) else {}


def _result(step_detail: dict) -> dict:
    result = _load(step_detail.get("result_raw"))
    return result if isinstance(result, dict) else {}


def outcome(step_detail: dict) -> dict:
    """What a call's result says of how it went, without a text: its exit code, the time limit, the sandbox, and what stopped
    it before it ran (`_blocked_kind`). An erase keeps this in place of the result (run_redact), and `entries` reads it back."""
    from server.orchestrator.answer_salvage import _blocked_kind
    result = _result(step_detail)
    blocked = _blocked_kind({"error": step_detail.get("error") or result.get("error")})
    exit_code = result.get("exit_code")
    if not result and isinstance(step_detail.get("review"), dict):
        exit_code = step_detail["review"].get("exit")       # a long result was cut (RUN_RAW_CAP) and reads as nothing
    return {**({"exit_code": exit_code} if isinstance(exit_code, int) else {}),
            **({"time_limit": True} if result.get("code") == "time_limit" else {}),
            **({"sandbox_denied": True} if result.get("sandbox_denied") else {}),
            **({"blocked": blocked} if blocked else {})}


def _kv(args: dict) -> list[list[str]]:
    return [[str(k), _short(v, 200)] for k, v in list(args.items())[:ARGS_SHOWN]]


def _len(result: dict, *keys: str) -> int | None:
    """How much a result holds under the first of these keys with something in it; None when none is there (an erased
    step, or one whose long result was cut), which is not 0."""
    held = [result[key] or "" for key in keys if key in result]
    return max(map(len, held)) if held else None


def plain(tool: str, args: dict, result: dict, *, ok: bool, summary: str = "") -> dict:
    """The step's own view: a `view` name the client knows how to draw, plus its data."""
    error = _short(result.get("error") or (summary if not ok else ""), 300) if not ok else None
    out: dict[str, Any]
    if tool == "web_search":
        links = [{"title": _short(r.get("title") or r.get("url") or "", 160), "url": r.get("url") or ""}
                 for r in (result.get("results") or []) if isinstance(r, dict) and r.get("url")][:LINK_LIMIT]
        out = {"view": "search", "query": _short(args.get("query") or "", 200),
               "count": _len(result, "results"), "links": links, "provider": result.get("provider")}
    elif tool == "web_extract":
        out = {"view": "page", "url": result.get("url") or args.get("url") or "",
               "title": _short(result.get("title") or "", 200), "chars": _len(result, "text")}
    elif tool in ("read_file", "list_dir"):
        out = {"view": "file", "path": result.get("path") or args.get("path") or "",
               "entries": _len(result, "entries") if tool == "list_dir" else None,
               "chars": _len(result, "content") if tool == "read_file" else None}
    elif tool == "write_file":
        out = {"view": "write", "path": result.get("path") or args.get("path") or "", "bytes": result.get("bytes"),
               "artifact": result.get("artifact")}
    elif tool == "edit_file":
        # K5: old_string / new_string; the output keys stay "old" / "new".
        out = {"view": "edit", "path": result.get("path") or args.get("path") or "",
               "old": _short(args.get("old_string") or "", TEXT_CAP),
               "new": _short(args.get("new_string") or "", TEXT_CAP),
               "artifact": result.get("artifact"),
               # A credential file's text isn't kept: the counts, with every line folded. By Arslan's own record of the
               # change (`tool_review.capture`), never by the call's arguments, which the model writes.
               "diff": {"lines": [["fold", None, None, str(unkept["added"] + unkept["removed"])]], "more": 0,
                        "numbered": False, "added": unkept["added"], "removed": unkept["removed"]}
               if (unkept := result.get("_left_out"))
               else diff(str(args.get("old_string") or ""), str(args.get("new_string") or ""),
                         result.get("line") if isinstance(result.get("line"), int) else None)}
        if not unkept and not {"old_string", "new_string"} & args.keys():
            del out["diff"]["added"], out["diff"]["removed"]    # erased: how much it changed isn't known, which is not 0
    elif tool == "search_files":
        out = {"view": "find", "query": _short(args.get("query") or args.get("glob") or "", 200),
               "count": _len(result, "matches", "entries")}
    elif tool in ("run_command", "ssh_run"):
        output = "\n".join(x for x in (result.get("stdout"), result.get("stderr"), result.get("output")) if x)
        out = {"view": "command", "command": _short(_shell(args), TEXT_CAP),
               "exit_code": result.get("exit_code"), "head": _head(output), **_command_title(args),
               # v0.1.66: it ran outside the sandbox, through the leave-sandbox card; the list reads it as that card did
               **({"outside": True} if result.get("sandbox") == "outside" else {}),
               # #1194: what it left running (detect only), or that Arslan couldn't check, never "nothing"
               **({"left_running": result["left_running"], "left_running_more": result.get("left_running_more", 0)}
                  if isinstance(result.get("left_running"), list) and result["left_running"] else {}),
               **({"left_check": "unreadable"} if result.get("left_check") == "unreadable" else {}),
               # v0.1.66 reply area: what the opened list's reason line reads for a failed step: a time limit, and
               # the program's own last stderr line. (`sandbox_denied` is set below, for every view.)
               **({"time_limit": True} if result.get("code") == "time_limit" else {}),
               **({"said": said} if (said := _last_line(result.get("stderr"))) and not ok else {})}
    elif tool == "run_python":
        out = {"view": "code", "head": _head(result.get("stdout") or result.get("output") or ""),
               "files": [a.get("title") or a.get("filename") for a in (result.get("artifacts") or []) if isinstance(a, dict)]}
    elif tool == "whats_new":
        out = {"view": "release", "version": result.get("version"),
               "releases": [r.get("version") for r in (result.get("releases") or []) if isinstance(r, dict)][:5]}
    elif tool in ("recall", "conversation_search"):
        out = {"view": "recall", "query": _short(args.get("query") or "", 200),
               "count": result["count"] if isinstance(result.get("count"), int) else _len(result, "hits", "results")}
    elif tool == "update_plan":
        from server.orchestrator.turn_plan import items_of
        # The step's own list (the frame's, kept whole by the recorder) first: args_full is cut at 2000 characters
        # and a plan of 12 items of 160 is longer, so its JSON no longer parses there (#1096 review).
        kept = result.get("_plan")
        out = {"view": "plan", "items": items_of({"items": kept}) if isinstance(kept, list) else items_of(args)}
    elif tool.startswith("mcp_"):
        # A result too long to be stored whole reads as {} here: its summary then, which names a picture not kept too.
        said = "\n".join(x for x in (result.get("picture_not_kept"), _mcp_text(result)) if isinstance(x, str) and x)
        out = {"view": "mcp", "args": _kv(args), "head": _head(said if result else summary)}
    else:
        out = {"view": "generic", "args": _kv(args), "head": _head(_generic_text(result, summary))}
    out["error"] = error
    # v0.1.66 reply area: the sandbox stopped it (terminal_exec.explain, project_verify), whatever the tool, so the
    # row's tag agrees with the history row's `sandboxed` count (the pill) after a reload (audit of #1338).
    if result.get("sandbox_denied"):
        out["sandbox_denied"] = True
    return out


def _last_line(text: Any) -> str:
    """The last line a program printed that says something, cut at 200 (a failed step's reason, in its own words)."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    return _cut(lines[-1], 200) if lines else ""


def _shell(args: dict) -> str:
    """The line that ran, as the executor and the gate read it: a legacy {command, argv} call joined (as_shell)."""
    from server.services.terminal_policy import as_shell
    command = args.get("command")
    if not isinstance(command, str):
        return ""
    try:
        return as_shell(command, args.get("argv"))
    except Exception:  # noqa: BLE001 — an argv that isn't a list of words: the command as given
        return command


@functools.lru_cache(maxsize=4096)
def _reading(command: str) -> str:
    """card_purpose's reading of one command line, once per line: GET /runs/{id}/process runs on the event loop and
    a progress replay fetches the same run again (#1093 review: 300 command steps took about 120 ms uncached)."""
    from server.services import card_purpose
    return json.dumps(card_purpose.summarize(command)["purpose"])


def _purpose(command: str) -> dict:
    return json.loads(_reading(command))       # a fresh dict each time: the cached value is never shared


def _wait_and_run(card_wait_ms: Any, ran: Any) -> dict:
    """v0.1.66 (user, 2026-12-02): the time a step waited for the user's click apart from the time it ran.
    - The wait is measured, never inferred: only a card for this step that was shown and answered counts (the
      permission ledger's own wait_ms, put on the step by run_trace.note_card_wait). Time before a run that no card
      took (a judge's model call, a first checkpoint copy, the sandbox wrapper) is never called a wait (#1096 audit).
    - The run is the command's own window (`ran`: {started, ended}, #1094), read from the step's `detail.ran`, kept
      whole there (result_raw is cut at 2000 and `ran` is its last key).
    {} when neither is there; either one alone when only it is."""
    out: dict = {}
    if isinstance(card_wait_ms, int) and card_wait_ms >= 0:
        out["wait_ms"] = card_wait_ms
    if isinstance(ran, dict):
        started, ended = ran.get("started"), ran.get("ended")
        if isinstance(started, (int, float)) and isinstance(ended, (int, float)) and ended >= started:
            out["run_ms"] = int((ended - started) * 1000)
    return out


def _command_title(args: dict) -> dict:
    """v0.1.66 step list: what a command step is titled by. `why` is Arslan's own one-sentence reason (the model's
    words, cleaned as a name is); the client uses it only for a step that finished, the exact command one click away.
    `purpose` is the code's reading of the command (card_purpose.summarize, the card's own reading, #1080), which a
    failed or refused step is titled by: never by what the model said it would do."""
    from server.services import card_purpose
    out: dict[str, Any] = {}
    why = args.get("why")
    if isinstance(why, str) and why.strip():
        out["why"] = card_purpose.shown_name(why, 200)
    command = _shell(args)
    if command.strip():
        try:
            out["purpose"] = _purpose(command)
        except Exception:  # noqa: BLE001 — a reading that fails leaves the client its own "Run <program>"
            pass
    return out


def diff(old: str, new: str, start: int | None) -> dict:
    """An edit as diff lines, the phone's own diff (phone_reads.change_lines: [op, old_no, new_no, text], op " " / "-"
    / "+" / "fold"), numbered from the file's line where the old text began (edit_file's `line`; when unknown, from 1
    and `numbered` is False), so the window and the phone draw the same change."""
    from server.services.phone_reads import change_lines
    rows, added, removed = change_lines(old, new)
    shift = (start or 1) - 1
    lines = [[op, o + shift if isinstance(o, int) else o, n + shift if isinstance(n, int) else n, text]
             for op, o, n, text in rows]
    shown = [[op, o, n, text if op == "fold" else _cut(text, 300)] for op, o, n, text in lines[:DIFF_LINES]]
    return {"lines": shown, "more": max(0, len(lines) - DIFF_LINES), "numbered": start is not None,
            "added": added, "removed": removed}


def _mcp_text(result: dict) -> str:
    content = result.get("content")
    if isinstance(content, list):
        parts = [c.get("text") for c in content if isinstance(c, dict) and isinstance(c.get("text"), str)]
        if parts:
            return "\n".join(parts)
    for key in ("text", "result", "summary"):
        if isinstance(result.get(key), str):
            return result[key]
    return ""


def _generic_text(result: dict, summary: str) -> str:
    for key in ("summary", "text", "body"):
        if isinstance(result.get(key), str) and result[key].strip():
            return result[key]
    return summary if summary and summary != "ok" else ""


def counts(tool_steps: list[tuple[str | None, bool]]) -> tuple[int, int]:
    """(steps, failed) as the footer shows them: a successful job tool is not a step."""
    shown = [(t, ok) for t, ok in tool_steps if not (t in JOB_TOOLS and ok)]
    return len(shown), sum(1 for _, ok in shown if not ok)


def entries(steps: list, *, raw: bool) -> list[dict]:
    """The opened list: narration and steps in order (RunStep rows of kind tool_call)."""
    out: list[dict] = []
    for s in steps:
        # v0.1.66: what Arslan said before an escalation, or before a choice card (a `note` step), reads where it was
        if s.kind in ("note", "escalation") and (s.detail or {}).get("narration"):
            out.append({"kind": "note", "text": s.detail["narration"]})
            continue
        if s.kind != "tool_call":
            continue
        ref, detail = s.ref or {}, s.detail or {}
        review = detail.get("review") or {}
        tool, ok = ref.get("tool") or "", bool(ref.get("ok"))
        if tool in JOB_TOOLS and ok:
            continue
        if detail.get("narration"):
            out.append({"kind": "note", "text": detail["narration"]})
        kept = ({"exit_code": detail["exit_code"]} if "exit_code" in detail else {}) | (
            {"code": "time_limit"} if detail.get("time_limit") else {})              # of an erased step (`outcome`)
        entry = {"kind": "tool", "tool": tool, "ok": ok, "ms": s.duration_ms, "at": utc(s.started_at),
                 **_wait_and_run(detail.get("card_wait_ms"), detail.get("ran")),
                 "args_summary": detail.get("args_summary") or "", "summary": detail.get("summary") or "",
                 "detail": plain(tool, _args(detail), _result(detail) | kept | ({"_plan": detail["plan"]} if isinstance(
                     detail.get("plan"), list) else {}) | ({"sandbox_denied": True} if detail.get("sandbox_denied")
                     else {}) | ({"_left_out": review} if review.get("left_out") == "name" else {}),
                                 ok=ok, summary=detail.get("summary") or "")}
        if isinstance(detail.get("call"), int):
            entry["call"] = detail["call"]                  # v0.1.66 reply area: the step's key (run_trace serial)
        if ref.get("refused"):
            entry["refused"] = str(ref["refused"])          # RL1: refused before it ran, with the refusal's code
        if detail.get("blocked"):
            entry["blocked"] = detail["blocked"]            # an erased step has no error text to read it from
        if raw:
            entry["raw"] = {"args": detail.get("args_full") or detail.get("args_summary") or "",
                            "result": detail.get("result_raw") or detail.get("summary") or ""}
        out.append(entry)
    return out


def tools_used(tool_steps: list[tuple[str | None, bool]], sandboxed: list[bool]) -> list[dict]:
    """Each tool the turn used, once, in order of first use, with whether any of its steps failed or was stopped by
    the sandbox (a step the footer counts: a successful job tool is not one). `_n` (popped by the caller): how many of
    its steps the sandbox stopped."""
    out: dict[str, dict] = {}
    for (tool, ok), walled in zip(tool_steps, sandboxed + [False] * (len(tool_steps) - len(sandboxed))):
        if not tool or (tool in JOB_TOOLS and ok):
            continue
        row = out.setdefault(tool, {"tool": tool, "failed": False, "sandbox": False, "_n": 0})
        if walled:
            row["sandbox"], row["_n"] = True, row["_n"] + 1
        elif not ok:
            row["failed"] = True
    return list(out.values())


async def summaries(db, run_ids: list[int]) -> dict[int, dict]:
    """The footer row for each run, in one pass (history rows)."""
    from sqlalchemy import select
    from server.api.usage import item_usd
    from server.db.models import Run, RunStep
    from server.services import background_tasks
    ids = [i for i in {*run_ids} if isinstance(i, int)]
    if not ids:
        return {}
    runs = {r.id: r for r in (await db.execute(select(Run).where(Run.id.in_(ids)))).scalars()}
    per: dict[int, list[tuple[str | None, bool]]] = {}
    walled: dict[int, list[bool]] = {}
    commands: dict[int, list[dict]] = {}
    for run_id, ref in (await db.execute(select(RunStep.run_id, RunStep.ref).where(
            RunStep.run_id.in_(ids), RunStep.kind == "tool_call").order_by(RunStep.run_id, RunStep.seq))).all():
        per.setdefault(run_id, []).append(((ref or {}).get("tool"), bool((ref or {}).get("ok"))))
        walled.setdefault(run_id, []).append(bool((ref or {}).get("sandbox_denied")))
        if unfinished := background_tasks.as_read(run_id, (ref or {}).get("unfinished")):
            commands.setdefault(run_id, []).append(unfinished)
    out: dict[int, dict] = {}
    for run_id, run in runs.items():
        steps, failed = counts(per.get(run_id, []))
        usd = item_usd(run.model, run.tokens_in, run.tokens_out, bool(run.tokens_estimated), run.provider,
                       stored=run.usd, priced=run.priced)     # #1299: its price by cache tier, where it kept one
        used = tools_used(per.get(run_id, []), walled.get(run_id, []))
        sandboxed = sum(t.pop("_n") for t in used)
        out[run_id] = {
            "steps": steps, "failed": failed, "ms": run.total_ms,
            # v0.1.66 reply area: the pill's icons (each tool once, in order of first use) and the steps the
            # sandbox stopped, which the pill names apart from the ones that failed ("1 步被沙盒拦下")
            "tools": used, "sandboxed": sandboxed,
            # v0.1.66: the turn kept a plan, so its reply opens with the plan card showing (the approved mock)
            "plan": any(tool == "update_plan" and ok for tool, ok in per.get(run_id, [])),
            # v0.1.69 (slow commands, rule 6): the turn's commands that run on, or were stopped before they ended
            **({"commands": commands[run_id]} if run_id in commands else {}),
            "usage": {"tokens_in": run.tokens_in, "tokens_out": run.tokens_out, "tokens_total": run.task_tokens or 0,
                      "estimated": bool(run.tokens_estimated), "usd": usd,
                      "models": [{"model": run.model, "provider": run.provider}] if run.model else []},
        }
    return out
