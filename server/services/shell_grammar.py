"""What Arslan understands of a command's text (S2a-3 c, the user's decision of 2026-10-22).

"Understood" is an allowlist: a small part of bash 3.2, the shell terminal_exec runs (`/bin/bash -p -c`). A command
is understood only when all of its text is in that part; otherwise `why` says what stopped the reader. Refusing costs
little, so a form bash reads in a way that is hard to follow is refused, not modelled. The named policy rules read
its commands and folders; the command gate asks when the reader does not understand the text.

It reads:
  - words of unquoted characters, backslash escapes, '…' and "…"; $NAME, ${NAME}, the special parameters and $( … ),
    quoted or not; glob characters in arguments;
  - ; & && || | ! and newlines; comments outside $( … ); a line continuation with a blank before it;
  - redirections to a file that is written out, here-strings, and here-documents outside $( … ), whose bodies hold
    only $NAME and ${NAME} when the delimiter is unquoted;
  - ( … ), { …; }, if, for, while, until and case (case outside $( … ));
  - NAME=value before a command or on its own, except the names in CODE_VARIABLES;
  - SAFE_BUILTINS, with export, unset, read, printf and set in their plain forms, and test and [ without -v;
  - these wrappers, read through to the command they start, with no options: sudo, doas, nohup, time, nice, caffeinate,
    command (also command -v), exec, env NAME=value…, timeout DURATION, npx / bunx [-y|--yes];
  - bash or sh -c or -lc with its script written out, read again as a command;
  - Python -m MODULE, and find without -exec and its relatives. Every word that decides this is written out.

Everything else is not understood: other quoting forms, backquotes, arithmetic, brace expansion (bash 3.2 does it in the
quotes in a "$( … )" too: `_braces_expand`), ${…} with operators, process substitution, function definitions, [[ … ]],
other builtins, a program named by an expansion or a pattern, any / in a program word (`commands_by_name` reads one plain
form of it), a shell or interpreter running a file, any wrapper option, xargs, awk and other launchers.

`commands` lists, when understood, every simple command in the text, on every branch whether or not a condition skips
it, and each wrapper's command after the wrapper. It goes by name, and in any case, because the default macOS disk
ignores case. It does not say what a named program goes on to start by itself: `make`, `git`, a Python module or a shell's
startup files may start anything, and a copy of bash under another name is just that name.

`folders` says, for each entry of `commands`, every folder it may run in, and `writes` every file a redirection writes
with the folders it is opened in: "" is the work folder, and anything else is where a `cd` or `pushd` with a written-out
target leads from it, joined as text and folded logically (`.` dropped, `x/..` cancelled). Each call starts a fresh
shell in the work folder. A change that may fail (after `;`, `||`, a newline or `!`) leaves both folders possible;
only `&&` gives the new one alone.
A change in a pipeline segment, a ( … ), a $( … ), a bash -c or a backgrounded list stays there. A change the reader
can't follow makes folder observations unknown for the rest of the text, without changing command parsing.
An empty folder tuple means unknown; prefix parsing never follows folder changes.

A read stops at MAX_TEXT characters, MAX_COMMANDS entries in `commands` and MAX_DEPTH levels; past any of them the
command is not understood and `capped` is set. Its time grows linearly with the text: nothing is read again except a
`bash -c` script, once per level.
"""
from __future__ import annotations

import posixpath
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable

MAX_TEXT = 8000             # terminal_policy.MAX_COMMAND_CHARS forbids anything longer
MAX_COMMANDS = 256
MAX_DEPTH = 8               # a level is a $( … ), a ( … ), any other compound command, a bash -c or a wrapper
MAX_FOLDERS = 8             # folders a command may run in
_FOLDER_CHANGES = frozenset({"cd", "pushd", "popd"})

_META = frozenset(" \t\n;&|()<>")
_REDIRECTIONS = ("&>", "<<<", "<<-", "<<", "<>", "<&", ">>", ">&", ">|", "<", ">")
_FILE_DESCRIPTOR = re.compile(r"[0-9]+(?=[<>])")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=")
_PARAMETER_TEXT = r"[A-Za-z_][A-Za-z0-9_]*|[0-9#?$!@*-]"
_PARAMETER = re.compile(_PARAMETER_TEXT)
_BRACED_PARAMETER = re.compile(r"\{(?:" + _PARAMETER_TEXT + r")\}")
# What runs or continues in an unquoted here-document's body. A backslash doesn't save it: refusing costs nothing.
_BODY_RUNS = re.compile(r"`|\$[(\[]|\$\{(?!(?:" + _PARAMETER_TEXT + r")\})|\\$")
# No `=` and no leading `-`, so a wrapper's option or `sudo A=1` is not a program. A tilde is only `~/`: `~-` is $OLDPWD.
_PROGRAM = re.compile(r"\[|~/[A-Za-z0-9_.+/~@:,-]*|[A-Za-z0-9_./@:][A-Za-z0-9_.+/~@:,-]*")
# `commands_by_name`: where the system and Homebrew keep programs, as they are written, in this case.
_PROGRAM_FOLDERS = frozenset({"/bin", "/sbin", "/usr/bin", "/usr/sbin", "/usr/local/bin", "/opt/homebrew/bin"})
# What bash 3.2 expands between two braces with no comma: two whole numbers or two letters.
_SEQUENCE = re.compile(r"\{(?:\s*[-+]?[0-9]+\s*\.\.\s*[-+]?[0-9]+\s*|[^\W\d_]\.\.[^\W\d_])\}")
_BLANKS = (" ", "\t", "\n", "")
_DURATION = re.compile(r"[0-9.]+[smhd]?")

_THEN = frozenset({"then"})
_ARMS = frozenset({"elif", "else", "fi"})
_FI = frozenset({"fi"})
_DO = frozenset({"do"})
_DONE = frozenset({"done"})
_RBRACE = frozenset({"}"})
_ESAC = frozenset({"esac"})
_CLOSERS = frozenset({"then", "elif", "else", "fi", "do", "done", "esac", "}", "in"})
_UNREAD_KEYWORDS = frozenset({"function", "select", "coproc", "[["})

# Builtins that only run, print or test. export, unset, read, printf and set can assign: _check_builtin holds them to
# their plain forms. Every other bash builtin changes how later text is read or runs text of its own.
SAFE_BUILTINS = frozenset({"cd", "echo", "printf", "test", "[", "true", "false", ":", "pwd", "read", "exit", "return",
                           "shift", "wait", "umask", "type", "kill", "times", "ulimit", "break", "continue", "dirs",
                           "pushd", "popd", "export", "unset", "set"})
_ASSIGNING_BUILTINS = frozenset({"export", "unset", "read", "printf", "set"})
_OTHER_BUILTINS = frozenset({"alias", "unalias", "eval", "source", ".", "trap", "declare", "typeset", "local", "readonly",
                             "let", "shopt", "enable", "hash", "fc", "bind", "complete", "compgen", "compopt", "caller",
                             "disown", "fg", "bg", "suspend", "logout", "history", "help", "mapfile", "readarray",
                             "builtin", "getopts", "jobs"})
_SET_FLAGS = re.compile(r"[-+](?=.)[eux]*o?")
_SET_OPTIONS = frozenset({"errexit", "nounset", "xtrace", "pipefail"})

# Variables the shell itself reads, and known ones programs take code or a command from: assigning one changes what the
# rest of the text means, which this reader does not follow. Not a complete list of the second kind, which can't be.
CODE_VARIABLES = frozenset({
    "PATH", "IFS", "ENV", "BASH_ENV", "SHELLOPTS", "BASHOPTS", "GLOBIGNORE", "CDPATH", "PS4", "HOME", "PWD", "OLDPWD",
    "LANG", "LC_ALL", "LC_CTYPE", "PROMPT_COMMAND", "POSIXLY_CORRECT", "EXECIGNORE", "PAGER", "GIT_PAGER", "MANPAGER",
    "EDITOR", "VISUAL", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS", "SSH_ASKPASS",
    "GIT_PROXY_COMMAND", "GIT_EXTERNAL_DIFF", "GIT_EXEC_PATH", "GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG", "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM", "GIT_CONFIG_PARAMETERS", "LESSOPEN", "LESSCLOSE", "BROWSER", "ZDOTDIR", "LUA_INIT", "PERL5OPT",
    "PERL5LIB", "PERLLIB", "NODE_OPTIONS", "NODE_PATH", "PYTHONSTARTUP", "PYTHONPATH", "PYTHONHOME", "RUBYOPT", "RUBYLIB",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS"})
_CODE_VARIABLE_PREFIXES = ("BASH_FUNC_", "LD_", "DYLD_", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")

_PLAIN_WRAPPERS = frozenset({"sudo", "doas", "nohup", "time", "nice", "caffeinate", "command", "exec"})
# Programs that take a command from their own syntax or from data. osascript and shortcuts are not read here: layer ②
# always asks for them by name (`apple-events`, `shortcuts`), and U11 runs an approved plain call by that name.
_LAUNCHERS = frozenset({"watch", "script", "tmux", "screen", "parallel", "concurrently", "su", "sg", "runuser", "flock",
                        "entr", "nodemon", "arch", "xcrun", "stdbuf", "setsid", "sandbox-exec", "xargs", "gxargs", "gfind",
                        "awk", "gawk", "nawk", "mawk", "lockf", "expect"})
# Programs whose code is not in the command text, except the inline shells and Python modules read below.
_INTERPRETER = re.compile(r"(?:bash|sh|zsh|ksh|mksh|dash|ash|fish|csh|tcsh|pwsh|nu|xonsh|elvish|yash|rc|python|pypy|node"
                          r"|nodejs|deno|bun|perl|ruby|php|rscript|lua|luajit|tclsh|swift|julia)[0-9.-]*")
_PYTHONS = ("python", "pypy")
_NON_SCRIPT_SUBCOMMANDS = {"swift": {"build"}, "bun": {"install"}, "deno": {"info"}}
_FIND_RUNS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})


@dataclass(frozen=True, kw_only=True)
class Reading:
    understood: bool
    why: str = ""
    capped: bool = False       # past MAX_TEXT, MAX_COMMANDS or MAX_DEPTH: nothing more of it should be built
    # Each command as its words with quotes removed (an expansion shows as written). Empty unless `understood`.
    commands: tuple[tuple[str, ...], ...] = ()
    folders: tuple[tuple[str, ...], ...] = ()                   # one per command; "" is the work folder
    writes: tuple[tuple[str, tuple[str, ...]], ...] = ()        # (file, its folders) for each redirection that writes
    fixed: tuple[bool, ...] = ()        # one per command: the shell passes each of its words on as `commands` has it

    # Ordered effect observations; None is a write or an assignment of unknown effect.
    effects: tuple[tuple[str, ...] | None, ...] = ()
    # Events in [start, end) also depend on [other_start, other_end), e.g. another pipeline segment.
    effect_scopes: tuple[tuple[int, int, int, int], ...] = ()


class _Out:
    __slots__ = ("commands", "folders", "writes", "fold_partial", "fold_guard", "effects", "effect_scopes", "backgrounds",
                 "track_folders", "folders_known", "owners", "carriers", "named_unreadable", "fixed", "programs", "by_name",
                 "braces_expand")

    def __init__(self, fold_partial: bool = True, fold_guard=None, *, track_folders=False, programs=False, by_name=False):
        self.by_name = by_name                                          # `commands_by_name`
        self.track_folders = track_folders
        self.programs: list[int] | None = [] if programs else None      # `programs`: the indexes in `commands`
        self.folders_known = True
        self.fold_partial = fold_partial
        self.fold_guard = fold_guard
        self.effects = []
        self.effect_scopes = []
        self.backgrounds = []
        self.commands: list[tuple[str, ...]] = []
        self.fixed: list[bool] = []
        self.braces_expand = False           # `_braces_expand`, of a word that isn't a setting before a command
        self.named_unreadable = ""
        self.folders: list[tuple[str, ...]] = []
        self.writes: list[tuple[str, tuple[str, ...]]] = []
        self.owners: list[int] = []          # one per write: the index in `commands` it is on, or -1
        self.carriers: set[int] = set()      # indexes in `commands` that only start the ones after them


@dataclass(frozen=True, kw_only=True)
class PrefixReading:
    """Commands parsed before a refusal, for additive policy checks only.

    This is never evidence that the whole input is understood. In particular,
    nothing after the first grammar refusal is scanned or treated as a command
    (`_braces_expand` refuses the text at its end, so there every command is kept).
    An unreadable operation can still retain later argv for the forbid floor;
    named_unreadable records why named ask rules cannot describe the whole input.

    For the card's steps (card_purpose, LOOP1 d2b), read only when not `refused`: `writes` is each file a redirection
    writes, with the index in `commands` of the simple command it is on (-1: on a compound command, or with no
    command), and `carriers` the indexes of entries that only start the entries after them (a wrapper read through to
    its command, or bash -c with its script). Neither changes what is read or refused. A text refused for
    `_braces_expand` keeps its `carriers` too, for `terminal_policy.run_later_targets`.
    """
    commands: tuple[tuple[str, ...], ...] = ()
    refused: bool = False
    why: str = ""
    capped: bool = False
    writes: tuple[tuple[str, int], ...] = ()
    carriers: frozenset[int] = frozenset()
    named_unreadable: str = ""  # Keep reading later argv for additive forbids.


class _NotUnderstood(Exception):
    def __init__(self, why: str, capped: bool = False):
        super().__init__(why)
        self.why = why
        self.capped = capped


class _Word:
    __slots__ = ("chars", "assigns", "expanded", "globbed", "tilde", "quoted", "braces_expand")

    def __init__(self):
        self.chars: list[str] = []
        self.assigns: str | None = None  # NAME of a word that starts NAME=, unquoted
        self.expanded = False            # holds $NAME, ${NAME}, a special parameter or $( … )
        self.globbed = False             # holds an unquoted * ? or [
        self.tilde = False               # holds an unquoted ~
        self.quoted = False              # any part was quoted or escaped
        self.braces_expand = False       # bash 3.2 expands braces in a "$( … )" of it

    @property
    def text(self) -> str:
        return "".join(self.chars)

    @property
    def literal(self) -> str | None:
        """Its value, when the text alone fixes it."""
        return None if self.expanded or self.globbed else self.text

    @property
    def keyword(self) -> str | None:
        """Its text, when a reserved word could be written that way."""
        return None if self.quoted else self.text


class _Reader:
    def __init__(self, text: str, depth: int, out: _Out, in_substitution: bool = False,
                 here: frozenset[str] = frozenset({""}), closed: dict[int, int] | None = None):
        self.s = text
        self.closed = {} if closed is None else closed      # where each $( … ) read so far starts and ends
        self.i = 0
        self.depth = depth
        self._check_depth()
        self.out = out                       # shared by every nested reading
        self.commands = out.commands
        self.in_substitution = in_substitution
        self.here = here                     # the folders the next command may run in
        self.failed: frozenset[str] = frozenset()   # where it is instead if a change of folder since failed
        self.loops = 0
        self.moves = 0                       # changes of folder in this shell, not in a subshell of it
        self.heredocs: list[tuple[str, bool, bool]] = []    # (delimiter, quoted, strip tabs) waiting for a newline
        self.peeked = None

    def _check_depth(self) -> None:
        if self.depth > MAX_DEPTH:
            raise _NotUnderstood("it nests commands deeper than Arslan reads", capped=True)

    # ── lexing ──────────────────────────────────────────────────────────────

    def _blank(self) -> None:
        s, n = self.s, len(self.s)
        while self.i < n:
            c = s[self.i]
            if c in " \t":
                self.i += 1
            elif c == "\\" and s.startswith("\n", self.i + 1):
                if self.i and s[self.i - 1] not in " \t\n":
                    raise _NotUnderstood("a line continuation touches a token")
                self.i += 2
            elif c == "#":
                self._no_hash_here()
                end = s.find("\n", self.i)
                self.i = n if end == -1 else end     # a comment runs to the end of its line
            else:
                return

    def _no_hash_here(self) -> None:
        if self.in_substitution:
            raise _NotUnderstood("it has a # inside $( … ), which bash 3.2 can read as ending it")

    def peek(self):
        if self.peeked is None:
            self.peek_effect_start = len(self.out.effects)
            self.peeked = self._token()
        return self.peeked

    def take(self, setting: bool = False):
        """`setting`: it is one before a command, the one place where bash leaves a word's braces alone for sure."""
        token = self.peek()
        self.peeked = None
        if token[0] == "word" and token[1].braces_expand and not setting:
            self.out.braces_expand = True
        return token

    def _skip_newlines(self) -> None:
        while self.peek()[0] == "nl":
            self.take()

    def _at(self, keyword: str) -> bool:
        token = self.peek()
        return token[0] == "word" and token[1].keyword == keyword

    def _token(self):
        self._blank()
        s, n, i = self.s, len(self.s), self.i
        if i >= n:
            return ("eof",)
        c = s[i]
        if c == "\n":
            self.i += 1
            self._heredoc_bodies()
            return ("nl",)
        if s.startswith((";;&", ";&", "|&", "&>>"), i):
            raise _NotUnderstood("it uses bash 4 operators the shell here (bash 3.2) does not have")
        if s.startswith(("&&", "||", ";;"), i):
            self.i += 2
            return ("op", s[i:i + 2])
        if s.startswith("&>", i) or c in "<>":
            return self._redirect_operator()
        if c in ";&|()":
            self.i += 1
            return ("op", c)
        descriptor = _FILE_DESCRIPTOR.match(s, i)
        if descriptor:
            self.i = descriptor.end()
            return self._redirect_operator()
        return ("word", self._word())

    def _redirect_operator(self):
        s, i = self.s, self.i
        if s.startswith(("<(", ">("), i):
            raise _NotUnderstood("it uses process substitution")
        op = next(op for op in _REDIRECTIONS if s.startswith(op, i))
        self.i = i + len(op)
        return ("redir", op)

    def _word(self) -> _Word:
        s, n = self.s, len(self.s)
        w = _Word()
        start = self.i
        assignment = _ASSIGNMENT.match(s, start)
        if assignment:
            w.assigns = assignment.group(1)
        while self.i < n:
            c = s[self.i]
            if c in _META:
                break
            if c == "'":
                end = s.find("'", self.i + 1)
                if end == -1:
                    raise _NotUnderstood("its quoting does not close")
                w.chars.append(s[self.i + 1:end])
                w.quoted = True
                self.i = end + 1
            elif c == '"':
                self._double_quoted(w)
            elif c == "\\":
                nxt = s[self.i + 1:self.i + 2]
                if not nxt:
                    raise _NotUnderstood("it ends in a lone backslash")
                if nxt == "\n":
                    raise _NotUnderstood("a line continuation splits a word")
                w.chars.append(nxt)
                w.quoted = True
                self.i += 2
            elif c == "$":
                self._dollar(w)
            elif c == "`":
                raise _NotUnderstood("it uses backquotes")
            elif c in "{}":
                nxt = s[self.i + 1:self.i + 2]
                if self.i != start or (nxt and nxt not in _META):
                    raise _NotUnderstood("it uses brace expansion")
                w.chars.append(c)                    # a group's opening or closing word
                self.i += 1
            else:
                if c == "#":
                    self._no_hash_here()             # `\ #` reads as a comment to bash 3.2's scan
                elif c in "*?[":
                    w.globbed = True
                elif c == "~":
                    if (self.i == start or s[self.i - 1] in "=:") and s[self.i + 1:self.i + 2] in tuple("+-0123456789"):
                        raise _NotUnderstood("it uses ~+, ~- or ~ and a number, the shell's own folders")
                    w.tilde = True
                w.chars.append(c)
                self.i += 1
        if w.chars == ["["]:
            w.globbed = False                        # the test builtin's name
        w.braces_expand = w.braces_expand and self._braces_expand(start)
        return w

    def _braces_expand(self, start: int) -> bool:
        """Whether bash 3.2 expands braces in the word from `start`, which has a "$( … )". It does that before it looks at
        what a quoted $( … ) holds: a quote in there ends the outer one to it, so in `"$(echo "{a,b}")"` the braces stand
        in no quotes and the whole word runs twice. As bash's own scan of the word's text (braces.c)."""
        s, i, end, quote = self.s, start, self.i, ""
        first = s.find("{", start, end)
        if first < 0:
            return False
        comma = s.find(",", first, end)
        # For each level of braces still open, innermost last: -1 no brace there that counts, 0 one, 1 one and a comma or two
        # dots after it. Two dots do when any comma stands before the closing brace, also one in quotes or in a $( … ).
        opened = [-1]
        while i < end:
            c = s[i]
            if quote != "'" and (c == "\\" or s.startswith("${", i)):
                i += 2
                continue
            if quote:
                quote = "" if c == quote else quote
            elif c in "\"'`":
                quote = c
            elif s.startswith("$(", i):
                if i not in self.closed:             # text to the shell that runs it, but not to this scan: unsure
                    return True
                i = self.closed[i]
                continue
            elif c == "{":
                if _SEQUENCE.match(s, i, end):
                    return True
                opened.append(-1 if s[i - 1] in _BLANKS and s[i + 1:i + 2] in (*_BLANKS, "}") else 0)
            elif (c == "," or s.startswith("..", i)) and opened[-1] >= 0:
                opened[-1] = 1
            elif c == "}":
                if opened[-1] == 1 and 0 <= comma < i:
                    return True
                if len(opened) > 1:                  # the brace itself still waits for its comma
                    opened[-2:] = [max(opened[-2:])]
            i += 1
        return False

    def _double_quoted(self, w: _Word) -> None:
        s, n = self.s, len(self.s)
        w.quoted = True
        self.i += 1
        while True:
            if self.i >= n:
                raise _NotUnderstood("its quoting does not close")
            c = s[self.i]
            if c == '"':
                self.i += 1
                return
            if c == "\\":
                nxt = s[self.i + 1:self.i + 2]
                if nxt == "\n":
                    raise _NotUnderstood("a line continuation splits a word")
                if nxt in ("$", "`", '"', "\\"):
                    w.chars.append(nxt)
                    self.i += 2
                else:
                    w.chars.append("\\")
                    self.i += 1
            elif c == "$":
                w.braces_expand = w.braces_expand or s.startswith("$(", self.i)      # `_word` looks closer
                self._dollar(w)
            elif c == "`":
                raise _NotUnderstood("it uses backquotes")
            else:
                w.chars.append(c)
                self.i += 1

    def _dollar(self, w: _Word) -> None:
        s, i = self.s, self.i
        nxt = s[i + 1:i + 2]
        if nxt in ("'", '"'):
            raise _NotUnderstood("it uses $'…' or $\"…\" quoting")
        if not nxt.isascii():
            raise _NotUnderstood("it has a $ before a character that isn't ASCII")
        if nxt == "$" and s[i + 2:i + 3] in ("{", "(", "[", "'"):
            raise _NotUnderstood("it has $$ before a bracket or a quote")
        if nxt == "[" or s.startswith("((", i + 1):
            raise _NotUnderstood("it uses shell arithmetic")
        if nxt == "(":
            inner = _Reader(s, self.depth + 1, self.out, in_substitution=True, here=self.here, closed=self.closed)
            inner.i = i + 2
            inner.list_until(closing=True, may_be_empty=True)
            inner.take()
            end = self.closed[i] = inner.i
        elif nxt == "{":
            m = _BRACED_PARAMETER.match(s, i + 1)
            if not m:
                raise _NotUnderstood("it uses ${…} with an operator")
            end = m.end()
        else:
            m = _PARAMETER.match(s, i + 1)
            if not m:
                w.chars.append("$")                  # a $ before anything else is a plain character
                self.i += 1
                return
            end = m.end()
        w.chars.append(s[i:end])
        w.expanded = True
        self.i = end

    def _heredoc_bodies(self) -> None:
        """The bodies of the here-documents opened on the line that just ended, in order."""
        pending, self.heredocs = self.heredocs, []
        s = self.s
        for delimiter, quoted, strip in pending:
            while True:
                if self.i >= len(s):
                    raise _NotUnderstood("its here-document does not end")
                end = s.find("\n", self.i)
                line = s[self.i:] if end == -1 else s[self.i:end]
                self.i = len(s) if end == -1 else end + 1
                if not quoted and _BODY_RUNS.search(line):
                    raise _NotUnderstood("its here-document runs a command or continues a line")
                if (line.lstrip("\t") if strip else line) == delimiter:
                    break

    # ── grammar ─────────────────────────────────────────────────────────────

    def read_all(self) -> None:
        self.list_until(may_be_empty=True)
        if self.heredocs:
            raise _NotUnderstood("its here-document does not end")

    def list_until(self, stops: frozenset[str] = frozenset(), closing: bool = False, may_be_empty: bool = False) -> None:
        """Commands up to a reserved word in `stops`, the `)` when `closing`, or the end of the text. Only the end of a
        case arm stops at `;;`. What stopped it is left unread."""
        empty = separated = True
        while True:
            token = self.peek()
            if token[0] == "nl":
                self.take()
                separated = True
                continue
            if token[0] == "eof" and (stops or closing):
                raise _NotUnderstood("a compound command in it does not close")
            if (token[0] == "eof" or (closing and token == ("op", ")"))
                    or (token[0] == "word" and token[1].keyword in stops)
                    or (stops is _ESAC and token == ("op", ";;"))):
                if empty and not may_be_empty:
                    raise _NotUnderstood("its syntax is not one Arslan reads")
                return
            if not separated:
                raise _NotUnderstood("its syntax is not one Arslan reads")
            effect_start = self.peek_effect_start
            before = (self.here, self.failed, self.moves)
            self._and_or()
            empty = separated = False
            if self.peek() in (("op", ";"), ("op", "&")):
                if self.take() == ("op", "&"):
                    self.out.backgrounds.append((effect_start, len(self.out.effects)))
                    self.here, self.failed, self.moves = before      # a backgrounded list runs in a subshell
                separated = True

    def _settle(self) -> None:
        self.here, self.failed = self.here | self.failed, frozenset()

    def _and_or(self) -> None:
        self._pipeline()
        exact = True                             # every pipeline so far succeeded, if the next one runs
        while self.peek() in (("op", "&&"), ("op", "||")):
            exact = self.take() == ("op", "&&") and exact
            if not exact:
                self._settle()
            self._skip_newlines()
            self._pipeline()
        self._settle()

    def _pipeline(self) -> None:
        self.peek()
        start = self.peek_effect_start
        negated = self._at("!")
        if negated:
            self.take()
        before = (self.here, self.failed, self.moves)
        self._command()
        segments = [(start, len(self.out.effects))]
        while self.peek() == ("op", "|"):
            self.here, self.failed, self.moves = before      # each segment runs in a subshell of its own
            self.take()
            self._skip_newlines()
            start = self.peek_effect_start
            self._command()
            segments.append((start, len(self.out.effects)))
            self.here, self.failed, self.moves = before
        for start, end in segments:
            if end < segments[-1][1]:
                self.out.effect_scopes.append((start, end, end, segments[-1][1]))
        if negated:
            self._settle()

    def _command(self) -> None:
        token = self.peek()
        if token[0] == "word":
            keyword = token[1].keyword
            if keyword in _UNREAD_KEYWORDS:
                raise _NotUnderstood(f"it uses `{keyword}`, which Arslan does not read")
            if keyword in _CLOSERS:
                raise _NotUnderstood(f"its `{keyword}` stands where no compound command opened")
            compound = self._COMPOUNDS.get(keyword)
        elif token == ("op", "("):
            compound = _Reader._subshell
        elif token[0] == "redir":
            compound = None
        else:
            raise _NotUnderstood("its syntax is not one Arslan reads")
        if compound is None:
            self._simple()
            return
        start = len(self.out.effects)
        self.depth += 1
        self._check_depth()
        compound(self)
        self.depth -= 1
        end = len(self.out.effects)
        while self.peek()[0] == "redir":
            self._redirection()
        self.out.effect_scopes.append((start, end, end, len(self.out.effects)))

    def _subshell(self) -> None:
        self.take()
        if self.s.startswith("(", self.i):
            raise _NotUnderstood("it uses shell arithmetic")
        before = (self.here, self.failed, self.moves)
        self.list_until(closing=True)
        self.take()
        self.here, self.failed, self.moves = before

    def _group(self) -> None:
        self.take()
        self.list_until(_RBRACE)
        self.take()

    def _if(self) -> None:
        self.take()
        while True:
            self.list_until(_THEN)
            self.take()
            self.list_until(_ARMS)
            arm = self.take()[1].keyword
            if arm == "fi":
                return
            if arm == "else":
                self.list_until(_FI)
                self.take()
                return

    def _for(self) -> None:
        self.take()
        name = self.take()
        if name[0] != "word" or not _NAME.fullmatch(name[1].keyword or ""):
            raise _NotUnderstood("its for loop is not one Arslan reads")
        _check_assigned(name[1].text)
        if self.peek() == ("op", ";"):
            self.take()
        else:
            self._skip_newlines()
            if self._at("in"):
                self.take()
                while self.peek()[0] == "word":
                    self.take()
                if self.peek()[0] != "nl" and self.peek() != ("op", ";"):
                    raise _NotUnderstood("its for loop is not one Arslan reads")
                self.take()
        self._skip_newlines()
        if not self._at("do"):
            raise _NotUnderstood("its for loop is not one Arslan reads")
        self.take()
        self._rounds(_DONE)

    def _loop(self) -> None:
        self.take()
        self._rounds(_DO, _DONE)

    def _rounds(self, *parts: frozenset[str]) -> None:
        """What a loop runs, round after round. A change of folder in it moves again each time round, and from the second
        round on what stands before it runs there too: everything in the loop may be anywhere."""
        entries, writes, moves = len(self.out.folders), len(self.out.writes), self.moves
        self.loops += 1
        for stops in parts:
            self.list_until(stops)
            self.take()
        self.loops -= 1
        if self.moves != moves:
            self.out.folders[entries:] = [()] * (len(self.out.folders) - entries)
            self.out.writes[writes:] = [(target, ()) for target, _ in self.out.writes[writes:]]

    def _case(self) -> None:
        if self.in_substitution:
            raise _NotUnderstood("it puts a case inside $( … ), which bash 3.2 misreads")
        self.take()
        if self.take()[0] != "word":
            raise _NotUnderstood("its case is not one Arslan reads")
        self._skip_newlines()
        if not self._at("in"):
            raise _NotUnderstood("its case is not one Arslan reads")
        self.take()
        while True:
            self._skip_newlines()
            if self._at("esac"):
                self.take()
                return
            if self.peek()[0] == "eof":
                raise _NotUnderstood("a compound command in it does not close")
            if self.peek() == ("op", "("):
                self.take()
            while True:                              # pattern [| pattern]… )
                if self.take()[0] != "word":
                    raise _NotUnderstood("its case pattern is not one Arslan reads")
                after = self.take()
                if after == ("op", ")"):
                    break
                if after != ("op", "|"):
                    raise _NotUnderstood("its case pattern is not one Arslan reads")
            self.list_until(_ESAC, may_be_empty=True)
            if self.peek() == ("op", ";;"):
                self.take()

    _COMPOUNDS = {"{": _group, "if": _if, "for": _for, "while": _loop, "until": _loop, "case": _case}

    def _redirection(self) -> None:
        op = self.take()[1]
        here_document = op in ("<<", "<<-")
        if here_document and self.in_substitution:
            raise _NotUnderstood("it puts a here-document inside $( … ), which bash 3.2 misreads")
        target = self.take()
        if target[0] != "word":
            raise _NotUnderstood("its here-document has no delimiter" if here_document else "its redirection has no target")
        word = target[1]
        if here_document:
            if word.expanded:
                raise _NotUnderstood("its here-document delimiter is an expansion")
            self.heredocs.append((word.text, word.quoted, op == "<<-"))
        elif op != "<<<":
            if word.literal is None:
                raise _NotUnderstood("its redirection goes to an expansion or a pattern")
            if "/dev/tcp/" in word.text or "/dev/udp/" in word.text:
                raise _NotUnderstood("its redirection opens a network socket")
            if op in ("<&", ">&") and word.text.startswith("-") and (word.text != "-" or word.quoted):
                raise _NotUnderstood("its redirection has text after the -, which bash reads as a program")
            if op == ">&" and word.quoted and not re.fullmatch(r"\d+|[A-Za-z_./][\w./ +,:@%=-]*", word.text, re.A):
                raise _NotUnderstood("its redirection to a quoted name after >& is expanded twice by bash")
            if op != "<" and not (op in ("<&", ">&") and re.fullmatch("-|[0-9]+", word.text)):
                self.out.writes.append((word.text, tuple(sorted(self.here)) if self.out.folders_known else ()))
                self.out.owners.append(-1)           # a simple command's own: `_simple` says which
                self.out.effects.append(None)

    def _simple(self) -> None:
        words: list[_Word] = []
        own: list[int] = []                          # this command's writes, not a $( … )'s inside its words
        while True:
            token = self.peek()
            if token[0] == "redir":
                before = len(self.out.writes)
                self._redirection()
                own.extend(range(before, len(self.out.writes)))
                continue
            if token[0] != "word":
                break
            setting = not words and token[1].assigns is not None
            word = self.take(setting)[1]
            if setting:
                _check_assigned(word.assigns)
                self._no_setting()
                self.out.effects.append(None)
            else:
                words.append(word)
            if self.peek() == ("op", "("):
                raise _NotUnderstood("it defines a function or an array")
        if words:
            for k in own:                            # the entry `_started` adds first: every $( … ) in it is in
                self.out.owners[k] = len(self.commands)
            self._started(words)

    # ── what runs ───────────────────────────────────────────────────────────

    def _started(self, words: list[_Word]) -> None:
        """A simple command: the program it starts, read through the wrappers to the one that runs."""
        layers = 0
        while True:
            if self.out.by_name:
                _by_its_name(words[0])
            name = words[0].literal
            if name is None:
                raise _NotUnderstood("the program it runs comes from a variable, a substitution or a pattern")
            if "/" in name and self.out.programs is None:
                raise _NotUnderstood("its program word contains a path")
            if not _PROGRAM.fullmatch(name):
                raise _NotUnderstood("its program name, or a wrapper's option, is not one Arslan reads")
            if len(self.commands) >= MAX_COMMANDS:
                raise _NotUnderstood("it has more commands than Arslan reads before running", capped=True)
            self.commands.append(tuple(w.text for w in words))
            self.out.fixed.append(all(w.literal is not None and not w.tilde for w in words))
            self.out.effects.append(tuple(w.text for w in words))
            self.out.folders.append(tuple(sorted(self.here)) if self.out.folders_known else ())
            base = name.lower()
            args = words[1:]
            if base in ("export", "read") and args or base == "env" and args and "=" in args[0].text:
                self._no_setting()
            if self.out.programs is not None and ("/" in name or base in ("npx", "bunx")):
                self._named(base.rsplit("/", 1)[-1], args)
                return
            self.moves += base in _FOLDER_CHANGES          # counted when the folder is already unknown too: see _rounds
            if self.out.track_folders and self.out.folders_known and base in _FOLDER_CHANGES:
                self._change_folder(base, args, layers)
            if base in _OTHER_BUILTINS:
                raise _NotUnderstood(f"it uses `{base}`, which changes how the shell reads what follows")
            if base in SAFE_BUILTINS:
                if layers and base in _ASSIGNING_BUILTINS:      # `command export A=$x` splits $x, and assigns the rest
                    raise _NotUnderstood(f"it runs {base} through a wrapper")
                _check_builtin(base, args)
                return
            if base in _LAUNCHERS:
                raise _NotUnderstood(f"`{base}` takes a program of its own, which Arslan does not read")
            wrapped = _after_wrapper(base, args)
            if wrapped is None:
                (self._program if self.out.programs is None else self._named)(base, args)
                return
            if not wrapped:
                return
            self.out.carriers.add(len(self.commands) - 1)
            words = wrapped
            layers += 1
            if layers > MAX_DEPTH:
                raise _NotUnderstood("it nests commands deeper than Arslan reads", capped=True)

    def _change_folder(self, base: str, args: list[_Word], layers: int) -> None:
        """S2a-3 step 4: where a cd or pushd leads, from every folder the shell may be in."""
        value = args[0].literal if len(args) == 1 and base != "popd" else None
        if (layers or self.loops or not value or value.startswith(("-", "+"))
                or (value.startswith("~") and (args[0].quoted or not (value == "~" or value.startswith("~/"))))):
            self.out.folders_known = False
            return
        joined = (value if value.startswith(("/", "~")) or not f else f"{f.rstrip('/')}/{value}"
                  for f in self.here)
        def select(folder):
            normal = _logical_folder(folder)
            prefix = _fold_prefix(folder)
            # The optional policy guard runs at the move, not at a later endpoint. The first
            # reading has already collected effects from all concurrent segments and redirects.
            if (self.out.fold_guard is not None and ".." in folder.split("/") and normal != folder
                    and not normal.startswith(("/", "~")) and ".." not in normal.split("/")):
                return normal if self.out.fold_guard(prefix, len(self.out.effects)) else folder
            return normal if self.out.fold_partial or not prefix else folder

        moved = frozenset(select(f) for f in joined)
        if len(moved | self.here | self.failed) > MAX_FOLDERS:
            self.out.folders_known = False
            return
        self.failed, self.here = self.failed | self.here, moved

    def _no_setting(self) -> None:
        """For `programs`: any variable may name a program that one of them starts (`CC=./x make`), so none is set."""
        if self.out.programs is not None:
            raise _NotUnderstood("it sets a variable, which may change what a program runs")

    def _named(self, base: str, args: list[_Word]) -> None:
        """For `programs`: a program that isn't read through to another one. A wrapper by its path may be any program;
        inline code, and code a shell or interpreter reads from its input, has no name."""
        if base in _LAUNCHERS or base in _PLAIN_WRAPPERS or base in ("env", "timeout", "gtimeout"):
            raise _NotUnderstood(f"`{base}` takes a program of its own, which Arslan does not read")
        module = base.startswith(_PYTHONS) and args and args[0].text == "-m"
        if _INTERPRETER.fullmatch(base):
            if not _names_something(args[1:] if module else args) or args[0].text == "eval":
                raise _NotUnderstood(f"it runs a {base} script that is not a file")
        else:
            self._program(base, args)
        self.out.programs.append(len(self.commands) - 1)

    def _program(self, base: str, args: list[_Word]) -> None:
        # Prefix mode keeps later argv visible to the independent forbid floor.
        if base == "security" and security_operation(tuple(w.literal for w in args))[1]:
            self.out.named_unreadable = "its security reads operations from stdin"
            if self.out.track_folders:
                raise _NotUnderstood(self.out.named_unreadable)
        if base == "find":
            for w in args:
                if w.literal is None or w.text in _FIND_RUNS:
                    raise _NotUnderstood("its find runs a command, or may from an expansion")
        elif _INTERPRETER.fullmatch(base):
            first = args[0].literal if args else None
            if first in _NON_SCRIPT_SUBCOMMANDS.get(base, ()):
                return
            if base in ("bash", "sh") and first in ("-c", "-lc"):
                if not _names_something(args[1:]):
                    raise _NotUnderstood("it runs a shell script that is not written out")
                self.out.carriers.add(len(self.commands) - 1)
                _Reader(args[1].text, self.depth + 1, self.out, here=self.here).read_all()
            elif not (first == "-m" and base.startswith(_PYTHONS) and _names_something(args[1:])):
                raise _NotUnderstood(f"it runs a {base} script whose code the text does not say")


def _logical_folder(folder: str) -> str:
    """Bash's default logical cd, without resolving the work folder or home on disk.

    Home is an unknown anchor: a parent beyond it must remain outside, just like a leading parent beyond the work
    folder. This folds only the shell's folder; delete operands keep their own parent-component check.
    """
    home = folder == "~" or folder.startswith("~/")
    collapsed = re.sub(r"/+", "/", folder)
    normal = posixpath.normpath(collapsed[2:] if home else collapsed)
    if home:
        return "~" if normal == "." else f"~/{normal}"
    return "" if normal == "." else normal


def _fold_prefix(folder: str) -> str:
    """Work-relative prefix retained by a cancellation; empty means no containment check.

    Only surviving components retained at a cancellation need checking.
    Home, absolute and leading-parent destinations already remain outside the work anchor.
    This is text-only; policy decides whether a retained prefix is safe on disk.
    """
    normal = _logical_folder(folder)
    if not normal or normal.startswith(("/", "~")) or normal == ".." or normal.startswith("../"):
        return ""
    stack: list[str] = []
    kept = 0
    for part in folder.split("/"):
        if part in ("", "."):
            continue
        if part == ".." and stack and stack[-1] != "..":
            stack.pop()
            kept = len(stack)
        else:
            stack.append(part)
    return "/".join(stack[:kept])


def security_operation(args: tuple[str | None, ...]) -> tuple[tuple[str | None, ...], bool]:
    """The argv operation and whether security instead accepts operations on stdin.

    Shared with named policy rules so prompt values and option clusters have one
    interpretation. With no operation, even inherited stdin can supply commands.
    None preserves an unresolved word: before the operation is selected it can
    supply an option or disappear, including when consumed as a prompt value.
    """
    # -p consumes a prompt; -q/-v/-i are flags. Help never selects an operation.
    interactive = False
    i = 0
    while i < len(args):
        word = args[i]
        if word is None:
            return (), True
        if not word.startswith("-"):
            break
        if word == "--":
            return args[i + 1:], interactive or i + 1 == len(args) or args[i + 1] is None
        if word == "--help":
            return (), False
        i += 1
        if not word.startswith("--"):
            for offset, letter in enumerate(word[1:], 2):
                if letter == "i":
                    interactive = True
                if letter == "h":
                    return (), False
                if letter == "p":
                    if offset == len(word) and i < len(args) and args[i] is None:
                        return (), True
                    i += offset == len(word)
                    break
    return args[i:], interactive or i >= len(args)


def _names_something(args: list[_Word]) -> bool:
    """The first word is written out, can't be an option, and has no /dev/ in it, in any case: that path can be the
    text's own input. So a `bash -c` script or a printf format with /dev/ in it is refused too; that costs little."""
    value = args[0].literal if args else None
    return value is not None and value[:1] not in ("-", "+") and "/dev/" not in value.lower()


def _check_assigned(name: str) -> None:
    if name in CODE_VARIABLES or name.startswith(_CODE_VARIABLE_PREFIXES):
        raise _NotUnderstood(f"it sets {name}, which changes what the rest of it runs")


def _check_builtin(base: str, args: list[_Word]) -> None:
    if base in ("export", "unset", "read"):
        names = args[1:] if base == "read" and args and args[0].text == "-r" else args
        for w in names:
            name = w.text.split("=", 1)[0]
            if not _NAME.fullmatch(name):
                raise _NotUnderstood(f"its {base} is not one Arslan reads")
            _check_assigned(name)
    elif base == "printf":
        if args and not _names_something(args):
            raise _NotUnderstood("its printf is not one Arslan reads")
    elif base in ("test", "[") and any(w.text == "-v" for w in args):    # bash 4.2 and up evaluate an array subscript
        raise _NotUnderstood(f"its {base} uses -v, which can run a command in a newer bash")
    elif base == "set":
        k = 0
        while k < len(args):
            flag = args[k].text
            if flag == "--":
                return                               # the rest are positional parameters
            if not _SET_FLAGS.fullmatch(flag):
                raise _NotUnderstood("its set option is not one Arslan reads")
            k += 1
            if flag.endswith("o"):
                if k >= len(args) or args[k].text not in _SET_OPTIONS:
                    raise _NotUnderstood("its set option is not one Arslan reads")
                k += 1


def _by_its_name(program: _Word) -> None:
    """For `commands_by_name`: a program written out plainly by its path in one of _PROGRAM_FOLDERS, as its name alone.
    Never one of SAFE_BUILTINS: `/usr/bin/cd` is a program of its own, which moves nothing."""
    folder, _, name = program.text.rpartition("/")
    if not program.quoted and folder in _PROGRAM_FOLDERS and name.lower() not in SAFE_BUILTINS:
        program.chars = list(name)


def _after_wrapper(base: str, args: list[_Word]) -> list[_Word] | None:
    """The words of the command a wrapper starts, [] when it starts none, or None when `base` is not a wrapper."""
    if base in _PLAIN_WRAPPERS:
        return [] if base == "command" and args and args[0].text in ("-v", "-V") else args
    if base == "env":
        k = 0
        while k < len(args) and "=" in args[k].text:     # to env, any word with = in it is a setting
            name = args[k].text.split("=", 1)[0]
            if args[k].literal is None or not _NAME.fullmatch(name):
                raise _NotUnderstood("its env setting is not one Arslan reads")
            _check_assigned(name)
            k += 1
        return args[k:]
    if base in ("timeout", "gtimeout"):
        if not args or not _DURATION.fullmatch(args[0].literal or ""):
            raise _NotUnderstood(f"its {base} is not one Arslan reads")
        return args[1:]
    if base in ("npx", "bunx"):
        return args[1:] if args and args[0].text in ("-y", "--yes") else args
    return None


def _unseen(c: str) -> bool:
    """A control, format or unassigned character, or a space other than the plain one."""
    return c not in " \t\n" and unicodedata.category(c)[0] in "CZ"


def _read_commands(text: str, out: _Out, past_braces: bool = False) -> PrefixReading:
    """Read once into shared observations, retaining commands on refusal only for additive rules."""
    if not isinstance(text, str):
        return PrefixReading(refused=True, why="it is not text")
    if len(text) > MAX_TEXT:
        return PrefixReading(refused=True, why="it is longer than Arslan reads", capped=True)
    if any(map(_unseen, set(text))):
        return PrefixReading(refused=True, why="it contains control or invisible characters")
    try:
        _Reader(text, 0, out).read_all()
    except _NotUnderstood as exc:
        return PrefixReading(commands=tuple(out.commands), refused=True, why=exc.why, capped=exc.capped,
                             named_unreadable=out.named_unreadable)
    except RecursionError:
        return PrefixReading(commands=tuple(out.commands), refused=True,
                             why="it nests commands deeper than Arslan reads", capped=True,
                             named_unreadable=out.named_unreadable)
    if out.braces_expand and not past_braces:    # only now, so the rules still see every command of the text
        return PrefixReading(commands=tuple(out.commands), refused=True, why="it uses brace expansion",
                             carriers=frozenset(out.carriers), named_unreadable=out.named_unreadable)
    return PrefixReading(commands=tuple(out.commands), writes=tuple(zip((f for f, _ in out.writes), out.owners)),
                         carriers=frozenset(out.carriers), named_unreadable=out.named_unreadable)


def _read_prefix(text: str) -> PrefixReading:
    """Prefix mode has no folder-tracking side effects, including in nested readers."""
    return _read_commands(text, _Out())


def read_prefix(text: str) -> PrefixReading:
    """Read commands before a refusal for additive policy checks only."""
    return _read_prefix(text)


def programs(text: str) -> tuple[Reading, tuple[int, ...]]:
    """v0.1.69: the text read by the same rules, for the names of the programs it starts, and their indexes in
    `commands`. Not among them: SAFE_BUILTINS, and a wrapper read through to what it starts. Read here only, since
    what they run is not in the text: a program by its path, an interpreter's script file, and npx or bunx, as
    programs of their own. No verdict on what they do: only the git settings permission asks this (`git_config_lift`)."""
    out = _Out(track_folders=True, programs=True)
    prefix = _read_commands(text, out)
    if prefix.refused:
        return Reading(understood=False, why=prefix.why, capped=prefix.capped), ()
    return Reading(understood=True, commands=tuple(out.commands), folders=tuple(out.folders), writes=tuple(out.writes),
                   fixed=tuple(out.fixed)), tuple(out.programs)


def commands_by_name(text: str) -> tuple[tuple[str, ...], ...]:
    """v0.1.69: `commands` as `read` gives them, with a program in one of _PROGRAM_FOLDERS by its name too
    (`/usr/bin/curl` as `curl`); () where the text isn't understood. For the question about a site before the run alone
    (`net_policy._connects_to`), where one name too many costs a question. Never for a verdict, a rule, a permission or
    what a click opens: to those a line with a path stays unread, since the path says which file runs and its name only
    what that file is called."""
    out = _Out(track_folders=True, by_name=True)
    return () if _read_commands(text, out).refused else tuple(out.commands)


def read(text: str, *, fold_partial: bool = True,
         fold_guard: Callable[[str, int], bool] | None = None, past_braces: bool = False) -> Reading:
    """Read commands and folders; a refusal never exposes partial observations.

    past_braces: a text refused only for `_braces_expand` is read as if its braces stood as written. For what may only
    add a rule or a name to the refusal (`terminal_policy._after_moves`, `run_later_targets`), never for what allows or
    opens something: the words those braces make aren't known.

    With fold_partial=False, retain work-relative partial cancellations as written.
    Policy can supply fold_guard(prefix, effect_position) on a second reading to select
    candidates using the first reading's effect scopes. Filesystem checks belong to that
    optional policy callback; the default reader remains filesystem-free.
    """
    out = _Out(fold_partial, fold_guard, track_folders=True)
    prefix = _read_commands(text, out, past_braces)
    if prefix.refused:
        return Reading(understood=False, why=prefix.why, capped=prefix.capped)
    # A background part can still be running when any later part of this text starts.
    out.effect_scopes.extend((start, end, end, len(out.effects)) for start, end in out.backgrounds)
    return Reading(understood=True, commands=tuple(out.commands), folders=tuple(out.folders), writes=tuple(out.writes),
                   fixed=tuple(out.fixed), effects=tuple(out.effects), effect_scopes=tuple(out.effect_scopes))
