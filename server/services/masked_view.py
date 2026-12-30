"""#1113 (v0.1.66, the owner's decisions of 2026-12-13): the masked view of a credential file.

A file on the credential list (`workspace_paths.masked`: the user's secrets the commands sandbox closes, judged by the
same identity machinery as #1131's write card, `workspace_paths._secret_file`, plus a project's `.env` and `.env.*`, and its package
registry files, with a rule of their own: `_shows`) reaches the model only through this view. Files that list holds for writes only (shell startup files, launch agents,
other agents' settings and instructions) aren't credentials and read whole, as before. Every route that hands such a file's text to the model goes through it: read_file (offset and limit too),
search_files (matched on the view), edit_file (matched on the view; an edit touching a hidden line is refused),
write_file over such a file, and the link check that reads an edited file back (`tool_loop._read_saved`).

Why stricter than Claude Code's Read, which shows these files whole (#1266: the risk is named): what the model reads
goes to a cloud provider and into the conversation's kept history (the tool result, the trace, a saved long output),
and a turn that read web content can be steered to read a token file and send it on. The commands sandbox already
closes these home files to every command, so the file tools were the one way in.

The rules (the cloud audit's properties 1-6):
  - Fail closed by file, not by value shape. Every value is hidden unless it is plainly harmless (empty, or a
    true/false/yes/no/on/off/null/none word: `spawn_env`'s floor). A line this module can't read as `key = value`,
    `key: value`, a section header or a bracket is hidden whole, comments included. A file whose lines are mostly not
    like that is not a recognised format and is shown by its name and size only (`View.lines` None).
  - Hidden spans come from this pass over the real bytes (`Line.hidden`), never from looking for the placeholder.
  - An edit matches the view; one that touches a hidden line, or would change one (its key, its place at a line's
    start), is refused, never merged back (`edit`).
  - Only the file tools apply it (the owner's redesign of 2026-12-13, after round 2 of the max review): nothing is
    remembered or replaced in other tools' results. A command that prints the file, Arslan Hands, or a value the model
    already saw elsewhere behave as on main, as in Claude Code, which masks nothing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from server.mcp import spawn_env

#: What a hidden value reads as in the view, and a line hidden whole.
HIDDEN = "<hidden>"
HIDDEN_LINE = "<hidden line>"
#: The largest file masked (cloud audit of #1322): one larger is shown by its name and size only, and never edited or
#: overwritten by the file tools. A credential file is a few KB; 2 MB is search's own cap on a file it reads.
MAX_BYTES = 2_000_000

_STRUCTURAL = re.compile(r"^[\[\]{}(),]+$|^---$|^\.\.\.$")
# Matched on a line with its leading and trailing spaces and tabs cut. Every run is possessive (`*+`, `{1,100}+`): runs that may hold the same characters
# (spaces) never trade them back and forth, so a line costs time linear in its length (cloud audit of #1322: `[` + 8 000
# spaces + `x` took 5 s).
_SECTION = re.compile(r"^\[\[?+[ \t]*+[A-Za-z0-9_.\- \"']{1,100}+[ \t]*+\]\]?$")
# The key rules are matched on a line with its trailing spaces and tabs cut (`cut` in `mask`), so a value runs to the line's end:
# no lazy value checked against a trailing run at each step, which was quadratic in a run of spaces inside the value.
# `KEY=value`, `export KEY=value`, `"key" = value` (TOML), npm's `//registry.npmjs.org/:_authToken=...`
_KEY_EQ = re.compile(r"^(?P<lead>[ \t]*(?:export[ \t]+)?)(?P<key>\"[^\"\n]{1,100}\"|'[^'\n]{1,100}'"
                     r"|@?[A-Za-z0-9_.\-/:]{1,100})(?P<sep>[ \t]*=[ \t]*)(?P<value>.*)$")
# `key: value` (YAML, a JSON line), `- key: value`
_KEY_COLON = re.compile(r"^(?P<lead>[ \t]*(?:-[ \t]+)?)(?P<key>\"[^\"\n]{1,100}\"|'[^'\n]{1,100}'"
                        r"|[A-Za-z0-9_.\-]{1,100})(?P<sep>[ \t]*:(?:[ \t]+|$))(?P<value>.*)$")
# `Keyword value` (ssh config, .netrc): only for those files (`whitespace_keys`), never for prose
_KEY_SPACE = re.compile(r"^(?P<lead>[ \t]*)(?P<key>[A-Za-z][A-Za-z0-9_\-]{0,39})(?P<sep>[ \t]+)(?P<value>\S.*)$")
# YAML block scalars: `|`, `>-`, `|2`, `|2-`, `>+1`, with an optional comment
_BLOCK = re.compile(r"^[|>](?:[+-]?[1-9]?|[1-9][+-])(?:[ \t]+#.*)?$")
# `scheme://userinfo@host…` on a line of its own: the userinfo is hidden
_USERINFO = re.compile(r"^(?P<lead>[ \t]*)(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<info>[^@/\s]+)@(?P<rest>\S*)$")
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
    registry: bool = False
    #: A quote or a block is still open at the text's end (it would run on into whatever follows).
    open_at_end: bool = False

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
    return "@" not in bare[1:] and "://" not in bare and not _holds_token(bare)


def _holds_token(text: str) -> bool:
    for run in _RUN.findall(text):
        if len(run) >= 24 or (len(run) >= 16 and any(c.isdigit() for c in run) and any(c.isalpha() for c in run)):
            return True
        # a base64-ish run: upper and lower case and digits (max review of #1322, P3: `RkFLRTEzMjI=` was shown)
        if len(run) >= 8 and any(c.isupper() for c in run) and any(c.islower() for c in run) \
                and any(c.isdigit() for c in run):
            return True
    return False


#: A package registry file (#1330): the keys a sign-in stands under (`//host/:_authToken`, `_auth`, `npmAuthIdent`,
#: `password`, `key`), and the values that can't hold one: plain words, paths and addresses, with an `@` only where a
#: scope begins. Not `${NAME:-value}`, a query, a list in braces, a comment.
_SIGN_IN_KEY = re.compile(r"auth|token|pass|secret|cookie|credential|otp|(?:^|[^a-z])key[\"']?$", re.IGNORECASE)
_PLAIN_VALUE = re.compile(r"(?!.*-----)(?:[\w .,:/+~*^$'\"\[\]-]|(?<![^ \"'/\[,])@)*+")
_FROM_ENV = re.compile(r"[\"']?\$\{[A-Z][A-Z0-9_]{0,99}\}[\"']?")


def _shows(key: str, value: str) -> bool:
    """Whether a package registry file's value is shown: the name of a variable, or no sign-in by its key or its look."""
    return bool(_FROM_ENV.fullmatch(value)) or not (
        _SIGN_IN_KEY.search(key) or _opens(value) or _holds_token(value) or not _PLAIN_VALUE.fullmatch(value))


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


def mask(text: str, *, whitespace_keys: bool = False, registry: bool = False, any_format: bool = False) -> View:
    """The view of `text`, a credential file's whole text. `whitespace_keys`: the file is an ssh config or a .netrc,
    whose lines are `Keyword value`. `registry`: a project's package registry file, of which only the sign-ins are
    hidden (`_shows`)."""
    lines: list[Line] = []
    values: list[str] = []
    #: ("quote", the open quote), ("block", the block key's indent) or ("under", a sign-in key's, `registry` only)
    state: tuple[str, object] | None = None
    parsed = other = 0
    offset = 0
    for real in text.splitlines(keepends=True):
        body = real.rstrip("\r\n")
        end = real[len(body):]
        stripped = body.strip()
        indent = body[:len(body) - len(body.lstrip(" \t"))]
        whole = Line(offset, real, indent + HIDDEN_LINE + end, True)
        line: Line | None = None
        if state is not None and state[0] in ("block", "under"):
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
            elif _STRUCTURAL.match(stripped) or (_SECTION.match(body.strip(" \t")) and _key_ok(stripped.strip("[] \t"))):
                line, parsed = Line(offset, real, real, False), parsed + 1
            elif found := _USERINFO.match(body):
                line, parsed = Line(offset, real, found["lead"] + found["scheme"] + HIDDEN + "@" + found["rest"] + end,
                                    True), parsed + 1
                values.append(found["info"])
            else:
                match = None
                cut = body.rstrip(" \t")
                for rule in (_KEY_EQ, _KEY_COLON, *((_KEY_SPACE,) if whitespace_keys else ())):
                    found = rule.match(cut)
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
                    if not value or plain.lower() in spawn_env._TRIVIAL or value in _OPENERS or (
                            registry and not _BLOCK.match(value) and _shows(match["key"], value)):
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
                    if registry and state is None and _SIGN_IN_KEY.search(match["key"]):
                        state = ("under", len(indent))      # what stands further in goes on with that value
        lines.append(line)
        offset += len(real)
    content = [n for n, line in enumerate(lines) if line.real.strip()]
    if len(content) == 1 and not lines[content[0]].hidden:
        # a file of one line that holds no value (a bare token, `RkFLRTEzMjI=`, a word): hidden whole, whatever its shape
        only = lines[content[0]]
        bare = only.real.strip()
        if bare.endswith(("=", ":")) or not re.search(r"[=:]", bare):
            body = only.real.rstrip("\r\n")
            indent = body[:len(body) - len(body.lstrip(" \t"))]
            lines[content[0]] = Line(only.start, only.real, indent + HIDDEN_LINE + only.real[len(body):], True)
            values.append(bare)
    if other > parsed and not any_format:  # mostly lines that aren't settings: not a format this reads, so nothing shown
        return View(None, tuple(values), whitespace_keys, registry, state is not None)
    return View(tuple(lines), tuple(values), whitespace_keys, registry, state is not None and state[0] != "under")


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
    after = mask(updated, whitespace_keys=view.whitespace_keys, registry=view.registry)
    if after.lines is None:
        return ("after this edit the file would no longer read as settings, so its hidden values couldn't stay "
                "hidden; the edit is refused")
    moved = len(new) - (real_end - real_begin)
    by_start = {line.start: line for line in after.lines}
    # #1113 (max review of #1322, P3): every line outside the edited lines comes out as it was, hidden or shown, and the
    # edited lines read as they would on their own. Otherwise how the new text parses would tell something hidden (an
    # inserted `Q="` above a hidden comment: whether that comment holds a `"` shows in the lines after it).
    touched = [line for line in view.lines
               if line.start < real_end and real_begin < line.start + len(line.real) or line.start == real_begin]
    region_start = touched[0].start if touched else real_begin
    region_end = (touched[-1].start + len(touched[-1].real) if touched else real_end) + moved
    for line in view.lines:
        if line.start + len(line.real) <= region_start or line.start >= region_end - moved:
            kept = by_start.get(line.start if line.start < region_start else line.start + moved)
            if kept is None or (kept.real, kept.shown, kept.hidden) != (line.real, line.shown, line.hidden):
                return ("after this edit the file's other lines would read differently (a quote or a block it opens "
                        "would run on into them), which could tell what a hidden value holds; the edit is refused. "
                        "Close any quote or block on the lines you change")
    alone_view = mask(updated[region_start:region_end], whitespace_keys=view.whitespace_keys, registry=view.registry,
                      any_format=True)
    if alone_view.open_at_end:
        return ("the lines this edit writes leave a quote or a block open, which would run on into the lines after "
                "them (and could tell what a hidden one holds); the edit is refused. Close it on the lines you change")
    alone = alone_view.lines or ()
    inside = [line for line in after.lines if region_start <= line.start < region_end]
    if [(x.shown, x.hidden) for x in inside] != [(x.shown, x.hidden) for x in alone]:
        return ("after this edit the lines you changed would read differently from how they read on their own (a "
                "hidden line before them leaves a quote or a block open), which could tell what it holds; the edit is "
                "refused")
    for line in view.lines:
        if not line.hidden:
            continue
        kept = by_start.get(line.start if line.start < real_begin else line.start + moved)
        if kept is None or kept.real != line.real or kept.shown != line.shown or not kept.hidden:
            return ("this edit would change a line whose value is hidden (its key, or where it starts); Arslan never "
                    "changes, moves or removes a hidden value. Edit only lines read_file shows in full")
    return updated, shown[:begin].count("\n") + 1
