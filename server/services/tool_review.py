"""What the iPhone's quick review shows of one tool call (mobile bridge §5.3 run.result).

Recorded with the run's steps (RunStep.detail["review"]) at the moment the tool
finishes, because that is the only place that sees both the full arguments and the
result: an edit's old and new text, a command's exit code and output. Bounded on
purpose — a few kilobytes per step — so a finished task can be reviewed from the
phone later without re-running anything, and the run table does not grow with
whole files (a written file's bytes are already kept as a run artifact).

Never sent to a window: the frame builders rebuild tool_call/tool_result from named
fields only, so this key stays between the tool loop and the run recorder.
"""
from __future__ import annotations

import re
from pathlib import PurePath

from server.services.workspace_paths import is_never_copied_name

SNIPPET_CHARS = 6000        # an edit's old / new text, each
HEAD_CHARS = 2400           # the start of a newly written file
TAIL_LINES = 60             # a command's output: the last lines
TAIL_CHARS = 6000
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def _text(value, limit: int) -> str:
    text = value if isinstance(value, str) else ""
    return text if len(text) <= limit else text[:limit] + "\n…"


def _tail(text: str) -> list[str]:
    clean = _ANSI.sub("", text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = clean.rstrip("\n").split("\n") if clean.strip() else []
    lines = lines[-TAIL_LINES:]
    while sum(len(line) + 1 for line in lines) > TAIL_CHARS and len(lines) > 1:
        lines.pop(0)
    return [line[:400] for line in lines]


#: A changed middle whose two sides' line counts multiply to more than this is counted as all removed and all
#: added: difflib without autojunk is quadratic on repeated lines, and this runs on the event loop (#650 delta
#: reviews: 3.4 s at 20,000 lines, 7.3 s at 4,999). About 500 × 500 lines takes well under a tenth of a second.
FULL_DIFF_CELLS = 250_000


def _line_counts(old: str, new: str) -> tuple[int, int]:
    """Lines added and removed by one edit: the common first and last lines are set aside, and the changed middle
    is diffed as the phone's line diff does it (phone_reads.change_lines), so the counts usually match it. A
    middle too large to diff on the event loop is counted as all removed and all added, which can count more
    than a diff would."""
    import difflib
    a, b = old.splitlines(), new.splitlines()
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    end = 0
    while end < min(len(a), len(b)) - start and a[len(a) - 1 - end] == b[len(b) - 1 - end]:
        end += 1
    a, b = a[start:len(a) - end], b[start:len(b) - end]
    if len(a) * len(b) > FULL_DIFF_CELLS:
        return len(b), len(a)
    added = removed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag != "equal":
            added, removed = added + j2 - j1, removed + i2 - i1
    return added, removed


def _no_copy(args: dict, result: dict) -> bool:
    """Whether the file's text isn't kept here: the file tool says so (`file_tools._never_kept`: `no_copy`). A call it
    never got, one declined on its card, is told by the name asked for alone, read as the tool reads it."""
    asked = args.get("path")
    return result.get("no_copy") is True or (isinstance(asked, str)
                                             and is_never_copied_name(PurePath(asked.strip()).name))


def write_call(tool: str, args) -> tuple[str, dict | None]:
    """The file tool that a call names, by itself or in `use_tool`, and its arguments; ("", None) for any other call.
    The arguments are None when they aren't where that tool reads them (no path that is text, text beside them, a
    `use_tool` that names no tool): then which file is meant can't be told, so nothing of the call is shown or stored."""
    if tool == "use_tool" and isinstance(args, dict):
        if not isinstance(args.get("name"), str):
            return tool, None
        tool, args = args["name"].strip(), args.get("arguments") if len(args) == 2 else None
    if tool not in ("write_file", "edit_file"):
        return "", None
    path = args.get("path") if isinstance(args, dict) else None
    return tool, args if isinstance(path, str) and path.strip() else None


def shown_args(tool: str, args, result: dict | None = None):
    """The call's arguments as its line and its step hold them (`card_purpose.args_summary`, `run_trace.record`): as
    given, but for a write or an edit whose text isn't kept (`_no_copy`) only the path and the size, and nothing of
    one whose file can't be told."""
    name, call = write_call(tool, args)
    if name and call is None:
        return {}
    if not name or not _no_copy(call, result or {}):
        return args
    kept = capture(name, call, {"no_copy": True})
    shown = {"path": call["path"], **{k: kept[k] for k in ("bytes", "added", "removed") if k in kept}, "left_out": "name"}
    return {"name": name, "arguments": shown} if tool == "use_tool" else shown


def capture(tool: str, args: dict, result: dict) -> dict | None:
    """The review record for one finished tool call, or None for tools with nothing to show. `left_out`: "name" when a
    write's or an edit's text isn't in it because of which file it is; the counts are of the whole text."""
    args = args if isinstance(args, dict) else {}
    result = result if isinstance(result, dict) else {}
    path = args["path"][:500] if isinstance(args.get("path"), str) else ""
    if tool == "edit_file":
        # K5: old_string / new_string; the output keys stay "old" / "new", so the phone sees nothing new.
        # IPB (#650 review): the lines added and removed, counted once here on the whole edit, not on each
        # history fetch from the capped snippet.
        old, new = (v if isinstance(v, str) else "" for v in (args.get("old_string"), args.get("new_string")))
        added, removed = _line_counts(old, new)
        text = ({"left_out": "name"} if _no_copy(args, result) else
                {"old": _text(old, SNIPPET_CHARS), "new": _text(new, SNIPPET_CHARS)})
        return {"kind": "edit", "path": str(result.get("path") or path)[:500], **text,
                "added": added, "removed": removed}
    if tool == "write_file":
        content = args.get("content") if isinstance(args.get("content"), str) else ""
        artifact = result.get("artifact") if isinstance(result.get("artifact"), dict) else {}
        # IPB: `lines` counts the whole file, so the phone's changed-line total doesn't stop at the head.
        return {"kind": "write", "path": str(result.get("path") or path)[:500], "bytes": len(content.encode("utf-8")),
                "lines": content.count("\n") + (1 if content and not content.endswith("\n") else 0),
                **({"left_out": "name"} if content and _no_copy(args, result)
                   else {"head": _text(content, HEAD_CHARS)}),
                "file_id": artifact.get("filename")}
    if tool == "run_command":
        from server.services import terminal_policy
        output = "\n".join(part for part in (result.get("stdout"), result.get("stderr")) if isinstance(part, str) and part)
        exit_code = result.get("exit_code")
        return {"kind": "command", "command": terminal_policy.as_shell(args.get("command"), args.get("argv"))[:1000],
                "exit": exit_code if isinstance(exit_code, int) else None, "lines": _tail(output)}
    if tool in ("web_extract", "browser_open"):
        return {"kind": "web", "url": str(args.get("url") or "")[:500]}
    if tool == "web_search":
        return {"kind": "search", "query": str(args.get("query") or args.get("q") or "")[:300]}
    if tool in ("read_file", "list_dir"):
        return {"kind": "read", "path": path}
    return None
