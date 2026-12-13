"""#1113 (v0.1.66, the owner's decisions of 2026-12-13): the masked view of a credential file.

A file on the credential list (`workspace_paths.masked`: the user's secrets the commands sandbox closes, judged by the
same identity machinery as #1131's write card, `workspace_paths._secret_file`, plus a project's `.env` and `.env.*`)
reaches the model only through this view. Files that list holds for writes only (shell startup files, launch agents,
other agents' settings and instructions) aren't credentials and read whole, as before. Every route that hands such a file's text to the model goes through it: read_file (offset and limit too),
search_files (matched on the view), edit_file (matched on the view; an edit touching a hidden line is refused),
write_file over such a file, and the link check that reads an edited file back (`tool_loop._read_saved`).

Why stricter than Claude Code's Read, which shows these files whole (#1266: the risk is named): what the model reads
goes to a cloud provider and into the conversation's kept history (the tool result, the trace, a saved long output),
and a turn that read web content can be steered to read a token file and send it on. The commands sandbox already
closes these home files to every command, so the file tools were the one way in.

The rules (the cloud audit's properties 1-6 and 10):
  - Fail closed by file, not by value shape. Every value is hidden unless it is plainly harmless (empty, or a
    true/false/yes/no/on/off/null/none word: `spawn_env`'s floor). A line this module can't read as `key = value`,
    `key: value`, a section header or a bracket is hidden whole, comments included. A file whose lines are mostly not
    like that is not a recognised format and is shown by its name and size only (`View.lines` None).
  - Hidden spans come from this pass over the real bytes (`Line.hidden`), never from looking for the placeholder.
  - An edit matches the view; one that touches a hidden line, or would change one (its key, its place at a line's
    start), is refused, never merged back (`edit`).
  - The values hidden here are remembered in memory only and replaced wherever they turn up in a later tool result
    (`scrub`, at the front of `tool_loop._record_tool_result`), with `spawn_env.secret_forms` and `mask`, reused.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass

from server.mcp import spawn_env

#: What a hidden value reads as in the view, and a line hidden whole.
HIDDEN = "<hidden>"
HIDDEN_LINE = "<hidden line>"

_STRUCTURAL = re.compile(r"^[\[\]{}(),]+$|^---$|^\.\.\.$")
_SECTION = re.compile(r"^[ \t]*\[\[?[ \t]*[A-Za-z0-9_.\- \"']{1,100}[ \t]*\]\]?[ \t]*$")
# `KEY=value`, `export KEY=value`, `"key" = value` (TOML), npm's `//registry.npmjs.org/:_authToken=...`
_KEY_EQ = re.compile(r"^(?P<lead>[ \t]*(?:export[ \t]+)?)(?P<key>\"[^\"\n]{1,100}\"|'[^'\n]{1,100}'"
                     r"|@?[A-Za-z0-9_.\-/:]{1,100})(?P<sep>[ \t]*=[ \t]*)(?P<value>.*?)[ \t]*$")
# `key: value` (YAML, a JSON line), `- key: value`
_KEY_COLON = re.compile(r"^(?P<lead>[ \t]*(?:-[ \t]+)?)(?P<key>\"[^\"\n]{1,100}\"|'[^'\n]{1,100}'"
                        r"|[A-Za-z0-9_.\-]{1,100})(?P<sep>[ \t]*:(?:[ \t]+|$))(?P<value>.*?)[ \t]*$")
# `Keyword value` (ssh config, .netrc): only for those files (`whitespace_keys`), never for prose
_KEY_SPACE = re.compile(r"^(?P<lead>[ \t]*)(?P<key>[A-Za-z][A-Za-z0-9_\-]{0,39})(?P<sep>[ \t]+)(?P<value>\S.*?)[ \t]*$")
_BLOCK = re.compile(r"^[|>][+-]?[0-9]?$")
_OPENERS = frozenset({"{", "[", "{}", "[]", "{,", "[,", "{},", "[],"})
_RUN = re.compile(r"[A-Za-z0-9]+")


@dataclass(frozen=True)
class Line:
    start: int          # where the line starts in the real text
    real: str           # the line as it is, its newline included
    shown: str          # the line in the view, its newline included
    hidden: bool        # it holds something hidden (a value, or the whole line)


@dataclass(frozen=True)
class View:
    #: The view's lines, or None when the file isn't a recognised text format: only its name and size are shown.
    lines: tuple[Line, ...] | None
    values: tuple[str, ...] = ()
    whitespace_keys: bool = False

    @property
    def text(self) -> str | None:
        return None if self.lines is None else "".join(line.shown for line in self.lines)

    @property
    def any_hidden(self) -> bool:
        return self.lines is None or any(line.hidden for line in self.lines)


def _key_ok(key: str) -> bool:
    """A key is shown only when it reads as a name: no `user@` part, and no run of letters and digits long or mixed
    enough to be a token (a line keyed by one is hidden whole). Shape only ever hides more here, never shows more."""
    bare = key[1:-1] if key[:1] in "\"'" else key
    if "@" in bare[1:]:
        return False
    for run in _RUN.findall(bare):
        if len(run) >= 24 or (len(run) >= 16 and any(c.isdigit() for c in run) and any(c.isalpha() for c in run)):
            return False
    return True


def _unquoted(value: str) -> str:
    v = value[:-1] if value.endswith(",") else value
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v


def _closes(text: str, quote: str) -> bool:
    """Whether `text` holds the closing `quote` (a `\\"` inside double quotes doesn't close them)."""
    if len(quote) == 3:
        return quote in text
    escaped = False
    for ch in text:
        if escaped:
            escaped = False
        elif ch == "\\" and quote == '"':
            escaped = True
        elif ch == quote:
            return True
    return False


def _opens(value: str) -> str | None:
    """The quote a value opens and leaves open at its line's end (a value going on over the next lines), or None."""
    for triple in ('"""', "'''"):
        if value.startswith(triple):
            return None if triple in value[3:] else triple
    if value[:1] in ("\"", "'") and not _closes(value[1:], value[0]):
        return value[0]
    return None


def mask(text: str, *, whitespace_keys: bool = False) -> View:
    """The view of `text`, a credential file's whole text. `whitespace_keys`: the file is an ssh config or a .netrc,
    whose lines are `Keyword value`."""
    lines: list[Line] = []
    values: list[str] = []
    state: tuple[str, object] | None = None      # ("quote", the open quote) or ("block", the block key's indent)
    parsed = other = 0
    offset = 0
    for real in text.splitlines(keepends=True):
        body = real.rstrip("\r\n")
        end = real[len(body):]
        stripped = body.strip()
        indent = body[:len(body) - len(body.lstrip(" \t"))]
        whole = Line(offset, real, indent + HIDDEN_LINE + end, True)
        line: Line | None = None
        if state is not None and state[0] == "block":
            if not stripped:
                line = Line(offset, real, real, False)
            elif len(indent) > state[1]:
                line, parsed = whole, parsed + 1
                values.append(stripped)
            else:
                state = None
        elif state is not None:
            line, parsed = whole, parsed + 1
            values.append(stripped)
            if _closes(body, state[1]):
                state = None
        if line is None:
            if not stripped:
                line = Line(offset, real, real, False)
            elif _STRUCTURAL.match(stripped) or _SECTION.match(body):
                line, parsed = Line(offset, real, real, False), parsed + 1
            else:
                match = None
                for rule in (_KEY_EQ, _KEY_COLON, *((_KEY_SPACE,) if whitespace_keys else ())):
                    found = rule.match(body)
                    if found and _key_ok(found["key"]):
                        match = found
                        break
                if match is None:
                    if not stripped.startswith(("#", ";", "//")):
                        other += 1
                    line = whole
                    values.append(stripped)
                else:
                    parsed += 1
                    value = match["value"]
                    plain = _unquoted(value)
                    if not value or plain.lower() in spawn_env._TRIVIAL or value in _OPENERS:
                        line = Line(offset, real, real, False)
                    elif match.re is _KEY_COLON and _BLOCK.match(value):
                        line = Line(offset, real, real, False)
                        state = ("block", len(indent))
                    else:
                        values += [value, plain]
                        line = Line(offset, real, match["lead"] + match["key"] + match["sep"] + HIDDEN + end, True)
                        opened = _opens(value)
                        if opened is not None:
                            state = ("quote", opened)
        lines.append(line)
        offset += len(real)
    if other > parsed:            # mostly lines that aren't settings: not a format this reads, so nothing is shown
        return View(None, tuple(values), whitespace_keys)
    return View(tuple(lines), tuple(values), whitespace_keys)


def edit(view: View, real: str, old: str, new: str) -> tuple[str, int] | str:
    """The file's new text and the line the edit starts on, or why it is refused. `old` must appear once in the view;
    no line it touches may hold anything hidden, and every hidden line must come out of the edit as it was: whole, at a
    line's start, and hidden the same way (text inserted at a hidden line's start would rename its key)."""
    if view.lines is None:
        return ("this file is shown by its name and size only (it isn't a format Arslan can show with its values "
                "hidden), so edit_file can't change it")
    shown = view.text or ""
    hits = shown.count(old)
    if hits == 0:
        return "'old_string' does not appear in this file as read_file shows it (its values hidden)"
    if hits > 1:
        return (f"'old_string' appears {hits} times in this file as read_file shows it; give a longer, unique snippet "
                "so the right one is edited")
    begin = shown.index(old)
    finish = begin + len(old)
    real_begin = real_end = None
    at = 0
    for line in view.lines:
        line_end = at + len(line.shown)
        if at < finish and begin < line_end:
            if line.hidden:
                return ("this edit touches a line whose value is hidden; Arslan never changes, moves or removes a "
                        "hidden value. Edit only lines read_file shows in full, or ask the user to make this change")
            if real_begin is None:
                real_begin = line.start + (begin - at)
            real_end = line.start + (finish - at)
        at = line_end
    if real_begin is None or real_end is None:          # pragma: no cover - a non-empty match touches a line
        return "'old_string' does not appear in this file as read_file shows it (its values hidden)"
    updated = real[:real_begin] + new + real[real_end:]
    after = mask(updated, whitespace_keys=view.whitespace_keys)
    if after.lines is None:
        return ("after this edit the file would no longer read as settings, so its hidden values couldn't stay "
                "hidden; the edit is refused")
    moved = len(new) - (real_end - real_begin)
    by_start = {line.start: line for line in after.lines}
    for line in view.lines:
        if not line.hidden:
            continue
        kept = by_start.get(line.start if line.start < real_begin else line.start + moved)
        if kept is None or kept.real != line.real or kept.shown != line.shown or not kept.hidden:
            return ("this edit would change a line whose value is hidden (its key, or where it starts); Arslan never "
                    "changes, moves or removes a hidden value. Edit only lines read_file shows in full")
    return updated, shown[:begin].count("\n") + 1


def mask_file(text: str, *, whitespace_keys: bool) -> View:
    """`mask`, with the values it hid remembered for the tool-result gate (`remember`)."""
    view = mask(text, whitespace_keys=whitespace_keys)
    remember(view.values)
    return view


# ── The tool-result gate: the exact values the masked view hid (the audit's property 10) ──────────────────────────

#: The most forms kept; the oldest go first. In memory only: a restart forgets them (no file ever holds them).
MAX_FORMS = 4096
_forms: dict[str, None] = {}
_lock = threading.Lock()
_DOMAIN = re.compile(r"^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")


def _too_common(value: str) -> bool:
    """A value the gate leaves alone, since replacing it everywhere would garble ordinary output; the masked view still
    hides it: a host name alone (`github.com`), a file path, a number under 8 digits. `secret_forms`' own floor (under
    4 characters, a true/false word) applies on top. The gate is against accident; the masked view is the wall."""
    return bool(_DOMAIN.match(value)) or value.startswith(("/", "~/")) or (value.isdigit() and len(value) < 8)


def remember(values) -> None:
    """Keep the forms in which these hidden values could turn up (`spawn_env.secret_forms`: as written and URL-encoded
    three ways), for `scrub`. A value with spaces in it (a whole hidden line) is kept as written, and each word of it
    that is 8 characters or more and not only letters is kept on its own too."""
    single: dict[str, str] = {}
    whole: list[str] = []
    for value in values:
        value = value.strip()
        if not value:
            continue
        if any(ch.isspace() for ch in value):
            whole.append(value)
            for word in value.split():
                if len(word) >= 8 and not word.isalpha() and not _too_common(word):
                    single[str(len(single))] = word
        elif not _too_common(value):
            single[str(len(single))] = value
    forms = spawn_env.secret_forms({"env": single}) + [v for v in whole if len(v) >= 4]
    if not forms:
        return
    with _lock:
        for form in forms:
            _forms.pop(form, None)
            _forms[form] = None
        while len(_forms) > MAX_FORMS:
            _forms.pop(next(iter(_forms)))


def scrub(value):
    """`value` (a tool result, its arguments, a text: dicts, lists, strings) with every remembered form replaced by
    `****` (`spawn_env.mask`)."""
    with _lock:
        forms = sorted(_forms, key=len, reverse=True)
    if not forms:
        return value

    def walk(item):
        if isinstance(item, str):
            return spawn_env.mask(item, forms) if any(form in item for form in forms) else item
        if isinstance(item, dict):
            return {key: walk(inner) for key, inner in item.items()}
        if isinstance(item, (list, tuple)):
            return type(item)(walk(inner) for inner in item)
        return item
    return walk(value)


def _reset_for_tests() -> None:
    with _lock:
        _forms.clear()
