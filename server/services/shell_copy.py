"""A shorter copy of a command Arslan doesn't understand. It gives the rules one more look (`terminal_policy._assessed`,
`_ask_found`), which can only add a reason to refuse or to ask, and is used for nothing else: what it leaves out is
missed as it would be without that look. It never decides that a command is safe."""
from __future__ import annotations

import functools
import re
from types import SimpleNamespace

from server.services.shell_text import _in_expression, _normalize_command_for_detection, _separated, _squeeze_blank_runs

# One piece of shell text outside double quotes (an escape, a single-quoted text, a comment, a here-document's `<<` and
# its word, a character that means something, plain words), and one inside them or in a here-document's text.
_SHELL_PIECE = re.compile(
    r"""\\.|(?P<ansi>\$'(?:\\.|[^\\'])*')|(?P<single>'[^']*')|(?P<comment>(?<![^ \t\n;&|()<>])\#[^\n]*)"""
    r"""|(?<!<)<<(?P<tabs>-?)[ \t]*(?P<quote>['"\\]?)(?P<word>(?<=['"])[^'"\n]+|[^\s;&|()<>'"`\\]+)['"]?|\$[({]|[^\\'"`$(){}\#<;&|\n]+|.""", re.S)
_QUOTED_PIECE = re.compile(r"""\\.|\$\(|[^"\\$`]+|.""", re.S)
#: What closes each thing that opens.
_CLOSES = {'"': '"', "(": ")", "$(": ")", "`": "`", "${": "}"}
#: Programs that take a text as data, never as code. An allowlist: with any other, the text stays in the copy.
_TAKES_TEXT = frozenset({"cat", "tee", "echo", "printf", "read", "grep", "egrep", "fgrep", "wc", "head", "tail", "cut", "tr",
                         "jq", "git", "gh", "ls", "chmod", "cp", "mv", "rm", "open"})
#: Programs, and files, whose code isn't shell. The first look judges it; here it is as data, so its words ask nothing new.
_OTHER_LANGUAGE = re.compile(r"python[\d.]*|node|deno|bun|-|.+\.(?:py|[cm]?js|ts)")
_A_SHELL = re.compile(r"\s*(?:\S*/)?(?:source|\.|\w*sh)\s|.*[\s/](?:ba|z|da|k)?sh\s")      # `time bash x.py` too
_QUOTES_CLOSE = re.compile(r"""(?:[^'"\\]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")*+""", re.S)
_PROGRAM = re.compile(r"(?:[\s!{]|(?:if|then|else|elif|do|while|until|time|(?:uv|poetry)\s+run)\s|\w+=\S*\s)*(?:[^\s/;&|()]*/)*([\w.+-]*)")
_ONE_PIPE = re.compile(r"(?<!\|)\|(?!\|)")
_WRITTEN_FILE = re.compile(r"""(?:>\s*|\btee\s+(?:-a\s+)?)["']?([^\s;&|<>"']+)""")


def _takes_text(command: str, start: int = 0) -> bool:
    program = _PROGRAM.match(command, start).group(1)
    return program in _TAKES_TEXT or bool(_OTHER_LANGUAGE.fullmatch(program))


def _closed(text: str) -> str:
    """A text that hides nothing of what comes after it: if its quotes don't close, its open lines go without theirs."""
    return text if _QUOTES_CLOSE.fullmatch(text) else "".join(
        line if _QUOTES_CLOSE.fullmatch(line) else re.sub("['\"]", "", line) for line in text.splitlines(True))


def _body_is_data(before: str, beside: str, rest: str) -> bool:
    """A here-document's text no shell runs: its command, and those it is piped to, take it as data, and no other program
    in the `rest` names the file it goes to (`cat > r.sh <<'EOF'` … `bash r.sh`); for a script in another language, no shell."""
    line = before + beside
    rest = re.sub(r"^[^;&|]*", "", beside) + "\n" + rest
    names = [name.rsplit("/", 1)[-1] for name in _WRITTEN_FILE.findall(line)]
    return all(map(_takes_text, _ONE_PIPE.split(line))) and not any(
        name in part and not _takes_text(part) and (not _OTHER_LANGUAGE.fullmatch(name) or _A_SHELL.match(part))
        for name in names if name in rest for part in re.split(r"[;&|\n(]", rest))


def without_data(command: str) -> str:
    """The shorter copy (`_shorter`)."""
    return _shorter(command)[0]


@functools.lru_cache(maxsize=64)        # `without_data` and `every_start` ask, several times a call
def _shorter(command: str) -> tuple[str, bool]:
    """A shorter copy of a command Arslan doesn't understand, in which the rules look for one more reason to refuse or to
    ask. It is used for nothing else, so what it leaves out is missed as before. Out go comments, and what a program takes as
    data (`_TAKES_TEXT`): a here-document, a quoted text with a line break, the backticks in one. What a substitution
    runs goes on a line of its own, `$X` in its place, so nothing is nested. One pass that knows quoting. And whether a
    quote or a bracket in the command never closes."""
    def opened(kind: str, start: int, word: bool = False, letters: bool = False) -> SimpleNamespace:
        # start: of the command read now; word: it is a part of a word; letters: a # in it is one (`${…}`, `((…))`)
        return SimpleNamespace(kind=kind, start=start, word=word, letters=letters, out=[], waiting=[])

    def close(depth: int, end: str = "") -> None:
        while len(frames) > depth:
            done = frames.pop()
            text = "".join(done.out)
            if done.kind in ("$(", "`"):
                runs.append(f"({_closed(text)}\n)")
                text = "$X"
            elif done.kind == "run":
                runs.append(_closed(text))
            elif done.kind == '"':
                text = '""' if re.search(r"\\`|\n", text) and _takes_text(command, done.start) else f'"{text}"'
            elif done.kind == "(":
                text = f"({text})"
            elif done.kind == "${":
                text = "${" + text + end        # one that never closes stays open: a word up to a far end is read again and again
            frames[-1].out.append(text if done.kind not in ("<<", "run") else "")

    frames, runs, bodies, i, in_word = [opened("", 0)], [], [], 0, -1       # in_word: a # there is a letter
    never_closes = False
    while bodies or i < len(command):
        depth, end, after = bodies[-1] if bodies else (0, len(command), 0)
        if i >= end:                    # a here-document's end
            bodies.pop()
            close(depth)
            i = frames[-1].start = after
            continue
        now = frames[-1]
        if now.waiting and command[i - 1] == "\n":
            here, at, *around = now.waiting.pop(0)
            ends = re.compile("^" + "\t*" * len(here["tabs"]) + re.escape(here["word"]) + "$", re.M).search(command, i, end)
            if ends is None:            # as bash 3.2: the rest is its text
                now.waiting.clear()
                continue
            after = min(ends.end() + 1, end)
            data = _body_is_data(*around, command[after:])
            now.out[at] = ""
            if not data or not here["quote"]:      # maybe shell, or a text whose substitutions run
                bodies.append((len(frames), ends.start(), after))
                frames.append(opened("<<" if data else "run", i))
                continue
            i = now.start = after
            continue
        quoted = now.kind in ('"', "<<")
        piece = (_QUOTED_PIECE if quoted else _SHELL_PIECE).match(command, i, end)
        at, text, i = i, piece.group(), piece.end()
        if not quoted and piece["comment"]:
            if at == in_word or now.letters or _in_expression(command, at):
                now.out.append("#")
                i = at + 1
                continue
            if any(frame.kind == "`" for frame in frames) and (ends := re.search(r"(?<!\\)`", text)):    # its text ends there first
                i = at + ends.start()
        elif not quoted and text[0] == "\\" and (text != "\\\n" or at == in_word or at and command[at - 1] not in " \t\n;&|()<>"):
            in_word = i                 # after `\ `, or a line joined inside a word
        if text == _CLOSES.get(now.kind):
            close(len(frames) - 1, text)
            in_word = i if now.word else in_word
            continue
        if text in ("$(", "`") or text in ('"', "(", "${") and not quoted and (text != "(" or now.kind != "${"):
            frames.append(opened(text, now.start if text in ('"', "${") or command[i - 2:i] == "<(" else i,     # `bash <(cat …)`
                                 text in ("$(", "`", "${") or text == "(" and i > 1 and command[i - 2] in "<>=",
                                 text == "${" or text == "(" and (now.letters or i > 1 and command[i - 2] == "(")))
            continue
        if not quoted and piece["ansi"]:   # `$'don\'t'`: a plain text, its escaped quote out
            text = re.sub(r"\\(.)", lambda m: "" if m[1] == "'" else m[0], text[1:], flags=re.S)
        if quoted:
            pass
        elif text == "'":
            never_closes = never_closes or not bodies
        elif piece["comment"] or text == "\\\n":     # a line that goes on is one line
            text = ""
        elif piece["ansi"] or piece["single"]:
            text = "''" if re.search(r"[`\n]|\$\(", text) and _takes_text(command, now.start) else text
        elif piece["word"]:
            stop = command.find("\n", i)
            now.waiting.append((piece, len(now.out), command[now.start:piece.start()], command[i:stop if stop >= 0 else end]))
        elif text in ";&|\n":
            now.start = i
        now.out.append(text)
    never_closes = never_closes or len(frames) > 1
    close(1)
    return _squeeze_blank_runs("\n".join(["".join(frames[0].out), *runs])), never_closes


def every_start(command: str, forms: tuple[str, ...]) -> tuple[str, ...]:
    """Each word that could start a command, on a line of its own: of the shorter copy where that is past a limit (it has
    no `forms`), and of a command in which a quote or a bracket never closes. bash complains there, and may run the rest."""
    short, never_closes = _shorter(command)
    return tuple(_squeeze_blank_runs(_separated(_normalize_command_for_detection(text)))
                 for text, wanted in ((short, not forms), (command, never_closes)) if wanted)
