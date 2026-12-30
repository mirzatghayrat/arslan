"""A command card's plain purpose, as the server's own `title` (v0.1.64 SMART-8; the card mock the user OK'd on
2026-11-02, its iPhone board included). The iPhone shows a card's title as the approval's heading, and the Inbox lists
a refused card by it. Until now it was English,
"Run `<first 80 characters>`?", which cut the user's card mid-flag ("…-o StrictH").

The model keeps reading the command itself: each card's `model_title` is the old sentence with the command in it,
which its refusal and expiry texts quote (the user's own words are about the card, and the model needs to know which
command it was).

The title is Arslan's own reason for the step when it gave one (`run_command`'s `why`), cleaned as a name is (UNI1);
else a summary read from the command by code (`summarize`, held to tests/fixtures/card_purpose_vectors.json), which
the Mac card shows too: it comes on the `propose_run_command` frame as `summary` (LOOP1 d1). It is in the user's language (the `language`
setting), from web/src/locales/card-purposes.json, which the packaged app carries in server/resources.

LOOP1 d2b (the user approved the title change on 2026-11-11): a line shell_grammar understands is read from the
policy's one pass over it, so the steps the card names are the commands the rules read; only a line the grammar does
not understand is read by this module's own reader (`_parse`), as before.

What the step touches and its risk are not in the title: the Mac card shows them in its own rows, and the phone its
risk word. Where it runs (outside the sandbox, with no sandbox, on another machine) and whether it uses the network
are the code's facts, so they lead the title in a fixed form ("Outside the sandbox · Uses the network · …"), and only
the purpose is cut to fit the phone's heading (#689 review 1).
"""
from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

from server.orchestrator import untrusted
from server.services import git_read, shell_grammar, terminal_policy

_SERVER = Path(__file__).resolve().parent.parent
_TEXT_PATH = _SERVER / "resources/card-purposes.json"
if not _TEXT_PATH.exists():
    _TEXT_PATH = _SERVER.parent / "web/src/locales/card-purposes.json"
TEXT = {lang: value for lang, value in json.loads(_TEXT_PATH.read_text(encoding="utf-8")).items() if lang != "about"}
TITLE_MAX = 300
#: The phone shows a title as the approval's heading, cut at 200 (FrameMapper.swift); the whole title fits in it.
PHONE_MAX = 200
#: The facts' separator and the marks that look like it (U+00B7, U+2022, U+2027, U+2219, U+22C5, U+30FB, U+FF65),
#: which the model's words may not use.
_SEPARATORS = re.compile("[" + "".join(map(chr, (0xB7, 0x2022, 0x2027, 0x2219, 0x22C5, 0x30FB, 0xFF65))) + "]")
#: How deep a line is read inside another: a `$(…)`, a shell's `-c`, `eval`, `watch`, `trap`, `env -S` or find's
#: `-exec`, each one level, all counted together. Each level is Python frames, so past it the card says Arslan could
#: not read the whole line ("Run <program>: Arslan couldn't read the whole command").
READ_DEPTH = 64
#: How much reading a line may read again, as a multiple of its length, so its cost stays linear in it. A line inside
#: another is shorter than it, so lines read inside one another READ_DEPTH deep stay under this; find's `-exec` reads
#: the rest of its line, so some parts of a line can be read more than once.
READ_WORK = READ_DEPTH


class _TooDeep(Exception):
    """A line read past READ_DEPTH or READ_WORK: `summarize` says Arslan could not read all of it."""


def _deeper(work: dict, line: str, depth: int) -> None:
    """Before `line` is read `depth` lines deep: its length is taken from what is left of the reading's READ_WORK.
    Raises _TooDeep past READ_DEPTH, or once nothing is left."""
    work["left"] -= len(line)
    if depth > READ_DEPTH or work["left"] < 0:
        raise _TooDeep

QUIET = {"echo", "printf", "true", "false", ":", "cd", "pushd", "popd", "sleep", "set", "export", "unset", "test", "[",
         "read", "wait", "clear"}
#: Programs that run the rest of their words as another program, each with its options that take a value.
WRAPPERS = {"sudo": "CDghpRrTUu", "env": "CSu", "command": "", "exec": "a", "nohup": "", "time": "", "nice": "n",
            "builtin": "",
            "timeout": "ks", "xargs": "adEILnPs", "caffeinate": "tw", "stdbuf": ""}
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_FD_DUP = re.compile(r"^[0-9]*[<>]&(?:[0-9]+|-)$")
_OUT = re.compile(r"^(?:[0-9]*|&)>>?\|?$")
_OUT_ATTACHED = re.compile(r"^(?:[0-9]*|&)>>?\|?([^>&|].*)$")
_IN = re.compile(r"^[0-9]*<(?:<<?|>)?-?$")
_IN_ATTACHED = re.compile(r"^[0-9]*<{1,3}-?\S")
_NOT_A_FILE = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"}
_INSTALLERS = {"brew", "pip", "pip3", "npm", "pnpm", "yarn", "uv", "cargo", "gem", "pipx"}
_SCRIPT_RUNNERS = {"python", "python3", "node", "ruby", "bash", "sh", "zsh", "perl", "deno", "bun"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
_RUNS_CODE = _SHELLS | {"python", "python2", "python3", "node", "perl", "ruby", "php", "deno", "bun", "source", ".",
                        "eval"}
_FETCHERS = {"curl", "wget", "http", "https", "xh"}
_DELETERS = {"rm", "rmdir", "unlink", "trash", "srm"}
_PATH_LIKE = re.compile(r"^(?:/|~|\.{1,2}/|\$HOME\b|\$\{HOME\})", re.A)
_URL_LIKE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)
_REMOTE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):")
_REMOTE_PATH = re.compile(r"^[^/:\s]+:")
#: What is most at stake in a step, by its purpose: the step with the most names the line (ties: the first).
STAKES = {"overNetwork": 9, "delete": 9, "deleteSome": 9, "findDelete": 9, "gitPush": 7, "kill": 6, "appleScript": 5,
          "shortcut": 5, "install": 5, "write": 4, "move": 4, "open": 3, "copyLocal": 3, "gitClone": 3, "gitFetch": 2,
          "script": 2}


def _closing(text: str, open_at: int) -> int:
    """The index of the `)` that closes the `(` at `open_at`, quotes skipped, or -1."""
    depth, quote, j = 1, None, open_at + 1
    while j < len(text):
        c = text[j]
        if quote:
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"':
                j += 1
        elif c in "'\"":
            quote = c
        elif c == "\\":
            j += 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _parse(text: str, depth: int = 0) -> list[dict] | None:
    """The line's steps (`tokens`, `piped`, and `subs`: the steps it runs inside it), or None when a quote or a `$(`
    is never closed. Raises _TooDeep at a `$(…)` nested past READ_DEPTH, where it reads
    no further. Only for a line shell_grammar does not understand (LOOP1 d2b): an understood one's steps are the
    grammar's (`_read_understood`). It has no comments, here-documents, compound commands or `!`; it stays because
    the grammar gives no steps for a line it refuses, and such a card still says what its steps look like."""
    steps: list[dict] = []
    step = {"tokens": [], "piped": False, "subs": []}
    token, in_token, quote, i = "", False, None, 0

    def end_token():
        nonlocal token, in_token
        if in_token:
            step["tokens"].append(token)
        token, in_token = "", False

    def end_step(piped: bool):
        nonlocal step
        end_token()
        if step["tokens"] or step["subs"]:
            steps.append(step)
        step = {"tokens": [], "piped": piped, "subs": []}

    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if quote != "'":
            opens = nxt == "(" and text[i + 2:i + 3] != "(" and (
                ch == "$" or (not quote and (ch in "<>" or (ch == "=" and not in_token))))
            if opens or ch == "`":
                end = text.find("`", i + 1) if ch == "`" else _closing(text, i + 1)
                if end < 0:
                    return None
                if depth >= READ_DEPTH:
                    raise _TooDeep
                inner = _parse(text[i + 1 if ch == "`" else i + 2:end], depth + 1)
                if inner is None:
                    return None
                step["subs"].extend(inner)
                token += text[i:end + 1]
                in_token, i = True, end + 1
                continue
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < len(text):
                i += 1
                token += text[i]
            else:
                token += ch
        elif ch in "'\"":
            quote, in_token = ch, True
        elif ch == "\\" and i + 1 < len(text):
            i += 1
            token += text[i]
            in_token = True
        elif ch == "&" and (re.search(r"[0-9]?>$", token) or (not in_token and nxt == ">")):
            token += ch
            in_token = True
        elif ch in ";\n|&":
            end_step(ch == "|" and nxt != "|")
            if ch in "|&" and (nxt == ch or (ch == "|" and nxt == "&")):
                i += 1
        elif ch in " \t":
            end_token()
        else:
            token += ch
            in_token = True
        i += 1
    if quote:
        return None
    end_step(False)
    return steps


def _base(word: str) -> str:
    return word[word.rfind("/") + 1:]


def _program_of(word: str) -> str:
    """A program word by its file name; one that is itself a substitution (`$(curl …)`) is kept whole."""
    return word if re.match(r"^(?:\$\(|`)", word) else _base(word)


def _plain(args: list[str]) -> list[str]:
    return [a for a in args if not a.startswith("-")]


def _unique(items) -> list:
    return list(dict.fromkeys(items))


def _words(tokens: list[str]) -> dict:
    """A step's program and arguments with the noise taken off: redirects (an output one's file is kept as a write),
    assignments and wrappers with their options. `listed`: xargs gives it its operands."""
    rest, writes, inputs, i = [], [], [], 0

    def write(target):
        if target and target not in _NOT_A_FILE:
            writes.append(target)

    def read_from(source):
        if source and source not in _NOT_A_FILE and source != "/dev/stdin":
            inputs.append(source)
    while i < len(tokens):
        tk = tokens[i]
        if re.match(r"^[<>]\(", tk):
            rest.append(tk)
        elif _FD_DUP.match(tk):
            pass
        elif _OUT.match(tk):
            i += 1
            write(tokens[i] if i < len(tokens) else None)
        elif _IN.match(tk):
            if re.match(r"^[0-9]*<$", tk):                                # a heredoc's word is no file
                read_from(tokens[i + 1] if i + 1 < len(tokens) else None)
            i += 1
        elif m := _OUT_ATTACHED.match(tk):
            write(m.group(1))
        elif _IN_ATTACHED.match(tk):
            m = re.match(r"^[0-9]*<([^<].*)$", tk)
            read_from(m.group(1) if m else None)
        else:
            rest.append(tk)
        i += 1
    i, listed, assigns = 0, False, []
    raw = _program_of(next((tk for tk in rest if not _ASSIGNMENT.match(tk)), ""))
    while True:
        while i < len(rest) and _ASSIGNMENT.match(rest[i]):
            assigns.append(rest[i].split("=", 1)[0])
            i += 1
        name = _base(rest[i]) if i < len(rest) else ""
        if name not in WRAPPERS:
            break
        # `env -S "…"` runs the string as a command line; keep env so _inline_line reads it (Astra r2, 1).
        if name == "env" and (rest[i + 1] if i + 1 < len(rest) else "") in ("-S", "--split-string"):
            break
        if name == "command" and re.match(r"^-[vV]$", rest[i + 1] if i + 1 < len(rest) else ""):
            break
        i += 1
        listed = listed or name == "xargs"
        while i < len(rest) and rest[i].startswith("-") and rest[i] != "-":
            flag = rest[i]
            i += 1
            if flag == "--":
                break
            if not flag.startswith("--") and len(flag) == 2 and flag[1] in WRAPPERS[name]:
                i += 1
        if name == "timeout" and i < len(rest):
            i += 1                                                         # its duration
    return {"program": _program_of(rest[i]) if i < len(rest) else "", "args": rest[i + 1:], "writes": writes,
            "inputs": inputs, "assigns": assigns, "raw": raw, "listed": listed}


def _inline_line(w: dict) -> str | None:
    """The command line a shell's `-c` (or `watch`) runs, or None."""
    if w["program"] in _SHELLS:
        at = next((k for k, a in enumerate(w["args"]) if re.match(r"^-[a-z]*c[a-z]*$", a, re.I)), -1)
        return w["args"][at + 1] if 0 <= at < len(w["args"]) - 1 else None
    if w["program"] == "watch":
        args = list(w["args"])
        while args and args[0].startswith("-"):
            flag = args.pop(0)
            if re.match(r"^-[ndq]$", flag) and args:
                args.pop(0)
        return " ".join(args) if args else None
    if w["program"] == "eval":
        return " ".join(w["args"]) if w["args"] else None
    if w["program"] == "trap" and w["args"] and w["args"][0] != "-":
        return w["args"][0]
    if w["program"] == "env":
        at = next((k for k, a in enumerate(w["args"]) if a in ("-S", "--split-string")), -1)
        if at >= 0:
            return w["args"][at + 1] if at + 1 < len(w["args"]) else None
    return None


def _reads_code(w: dict) -> bool:
    """Whether a program reads the code it runs from its input (`| sh`, `| python3 -`), not a file or `-c`."""
    if w["program"] not in _RUNS_CODE:
        return False
    for a in w["args"]:
        if a == "--":
            return True
        if (re.match(r"^-[a-z]*[cme]$", a, re.I) and w["program"] not in _SHELLS) or re.match(r"^-[a-z]*c[a-z]*$", a, re.I):
            return False
        if a in ("-s", "-"):
            return True
        if not a.startswith("-"):
            return False                                                   # a script file
    return True


def _reading(key: str, params: dict, hosts=(), local=(), inner: dict | None = None, *, unsure: bool = False) -> dict:
    purpose = {"key": key, "params": params}
    if inner is not None:
        purpose["inner"] = inner
    return {"purpose": purpose, "hosts": list(hosts), "local": list(local), "unsure": unsure}


def _run(program: str) -> dict:
    return _reading("run", {"program": program})


def _over_network(program: str) -> dict:
    """SMART-8 (#688/#689 reviews, Astra's two rounds; the user asked for the simpler version): a step that reaches another machine is
    read only as a fixed line — no host, no file — because what it sends cannot be told from the command. `unsure` is
    set, so the risk row and the card say so, and the Mac card shows the whole command."""
    return _reading("overNetwork", {"program": program}, unsure=True)


#: Programs that reach another machine; a step of one is never read past "uses the network".
_NETWORK = {"curl", "wget", "http", "https", "xh", "nc", "ncat", "netcat", "socat", "telnet", "ftp", "tftp", "lftp",
            "smbclient", "sftp", "ssh", "mosh", "autossh", "scp", "rsync", "mail", "mailx", "sendmail", "msmtp",
            "mutt", "aws", "gcloud", "gsutil", "gh", "az", "rclone", "s3cmd", "dig", "nslookup", "host", "ping",
            "traceroute", "openssl", "ssh-copy-id", "docker", "podman", "kubectl", "twine", "azcopy"}
#: Interpreters whose inline code (`-c`, `-e`, `--eval` in any attached form) could reach the network (Astra 7).
_INLINE_CODE = {"python": r"^-[A-Za-z]*c", "python2": r"^-[A-Za-z]*c", "python3": r"^-[A-Za-z]*c",
                "node": r"^(?:-[A-Za-z]*[ep]|--eval|--print)", "perl": r"^-[A-Za-z]*[eE]", "ruby": r"^-[A-Za-z]*e",
                "php": r"^-[A-Za-z]*r", "bun": r"^(?:-e|--eval)", "deno": r"^eval$"}


_NAMES_ONLY = {"echo", "printf", "grep", "egrep", "fgrep", "rg", "man", "which", "type", "whence", "apropos"}


def _names_only(w: dict) -> bool:
    """A step whose own program only names things (`grep curl`, `command -v curl`) does not run its arguments."""
    program, args = w["program"], w["args"]
    if program in _NAMES_ONLY:
        return True
    if program == "command" and re.match(r"^-[vV]$", args[0] if args else ""):
        return True
    if program == "brew" and (args[0] if args else "") in ("info", "search"):
        return True
    return False


#: Common commands whose operands are files or data, never programs — their reading is kept, not scanned (Astra r2).
_BENIGN_LOCAL = {"ls", "touch", "chmod", "chown", "chgrp", "mkdir", "ln", "tar", "stat", "file", "head", "tail", "wc",
                 "sort", "uniq", "cut", "du", "basename", "dirname", "realpath", "readlink", "cmp", "diff", "nl", "tac",
                 "rev", "vim", "vi", "nano", "emacs", "code", "subl", "pico", "ed", "vimdiff", "mate"}
#: A benign command's option that makes it run another program (tar's compressor, an editor's command): the step may
#: run anything, so it reads overNetwork; the value is not parsed (Astra r2 delta).
_BENIGN_EXEC = {"tar": r"^(?:-I|(?:--use-compress-program|--to-command)(?:=|$))",
                "vim": r"^(?:-c|--cmd|\+)", "vi": r"^(?:-c|--cmd|\+)", "vimdiff": r"^(?:-c|--cmd|\+)",
                "emacs": r"^--eval(?:=|$)", "sort": r"^--compress-program(?:=|$)", "ed": r"^!"}


def _requote(tok: str) -> str:
    """Re-quote a token so a slice of tokens can be read as a command line again (for `find -exec`): a word with a
    space or other shell metacharacter is single-quoted; a plain word is left as is (Astra r2 delta³)."""
    return tok if re.match(r"^[A-Za-z0-9_@%^:=+,./~-]+$", tok) else "'" + tok.replace("'", "'\\''") + "'"


def _buried_network(w: dict) -> str | None:
    """The network program a step runs, wherever it sits (a wrapper option not modeled, `find -exec`, a compound);
    each token is matched by its basename, lower-cased, so `Curl` is caught too (Astra r2, F1/F2). A path or URL
    operand is not a program."""
    toks = [w["program"], *w["args"]]
    for i, tok in enumerate(toks):
        if i > 0 and ("/" in tok or _URL_LIKE.match(tok)):
            continue
        name = _base(tok).lower()
        if name in _NETWORK:
            return name
        if name in _INLINE_CODE and i + 1 < len(toks) and re.match(_INLINE_CODE[name], toks[i + 1]):
            return name
    return None


def _step(w: dict, depth: int, work: dict) -> dict:
    """One step's purpose and what it touches. A step that reaches another machine is read only as overNetwork.
    `depth`, `work`: as `_flatten`'s."""
    program = w["program"].lower()                                         # the binary a case-insensitive volume runs
    args = w["args"]
    plain = _plain(args)
    if not program:
        return _over_network(w.get("raw") or "command")                   # a wrapper took everything (Astra r2, 1)
    if program in _NETWORK:
        return _over_network(program)                                      # the program itself reaches the network
    if program in _INLINE_CODE and any(re.match(_INLINE_CODE[program], a) for a in args):
        return _over_network(program)
    if program == "cat":
        return _reading("run", {"program": program}, [], plain)
    if program in _DELETERS:
        if plain or not w["listed"]:
            return _reading("delete", {"count": len(plain)}, [], plain)
        return _reading("deleteSome", {})
    if program == "find":
        end = next((k for k, a in enumerate(args) if re.match(r"^[-(!)]", a)), -1)
        roots = args if end < 0 else args[:end]
        # Every -exec/-execdir/-ok/-okdir action (up to its ;/+) is a command find runs; read each as its own line so
        # a wrapper, a shell, a second action or an interpreter flag anywhere in it is caught (Astra r2 delta³).
        deletes = "-delete" in args
        for i, a in enumerate(args):
            if not re.match(r"^-(?:exec|execdir|ok|okdir)$", a):
                continue
            slice_: list[str] = []
            j = i + 1
            while j < len(args) and args[j] not in (";", "+"):
                slice_.append(args[j])
                j += 1
            if not slice_:
                continue
            line = " ".join(_requote(t) for t in slice_)
            _deeper(work, line, depth + 1)
            r = _read(line, depth + 1, work)
            if r and r["unsure"]:
                return _over_network(str(r["purpose"]["params"].get("program") or program))
            if r and r["purpose"]["key"] in ("delete", "deleteSome", "findDelete"):
                deletes = True
        if deletes:
            return _reading("findDelete", {"where": ", ".join(roots) or "."}, [], roots)
        return _reading("run", {"program": program}, [], roots)
    if program == "mv":
        return _reading("move", {"count": max(len(plain) - 1, 1)}, [], plain)
    if program == "cp":
        return _reading("copyLocal", {"count": max(len(plain) - 1, 1)}, [], plain)
    if program == "tee":
        return _reading("write", {"target": plain[0]}, [], plain) if plain else _run(program)
    if program == "git":
        if (any(re.match(r"^-c$", a) or re.match(r"^--(?:config|upload-pack|receive-pack)(?:=|$)", a) for a in args)
                or any(re.match(r"^GIT_(?:SSH|SSH_COMMAND|PROXY_COMMAND)$", v) for v in w.get("assigns", []))):
            return _over_network("git")                                    # -c / hooks can run any program (Astra r2, 3)
        own = [a for k, a in enumerate(args) if not re.match(r"^-[Cc]$", a)
               and not (k and re.match(r"^-[Cc]$", args[k - 1]))]
        sub, *rest = _plain(own) or [None]
        if sub == "push":
            return _reading("gitPush", {"remote": rest[0] if rest else "origin"})
        if sub == "clone" and rest:
            return _reading("gitClone", {"repo": rest[0]}, [rest[0]])
        if sub in ("pull", "fetch"):
            return _reading("gitFetch", {"remote": rest[0] if rest else "origin"})
        return _reading("git", {"sub": sub or ""})
    if program == "open":
        if not plain:
            return _run(program)
        target = plain[-1]
        url = bool(_URL_LIKE.match(target))
        return _reading("open", {"target": target}, [target] if url else [], [] if url else [target])
    if program == "osascript":
        return _reading("appleScript", {})
    if program == "shortcuts":
        if len(plain) > 1 and plain[0] == "run":
            return _reading("shortcut", {"name": plain[1]})
        return _run(program)
    if program in ("kill", "killall", "pkill"):
        return _reading("kill", {"target": " ".join(plain)})
    if program in _BENIGN_EXEC and any(re.match(_BENIGN_EXEC[program], a) for a in args):
        return _over_network(program)                                      # an option that runs another program
    sub = plain[0] if plain else None
    if (program in ("npm", "pnpm", "yarn", "cargo") and sub == "publish") or (program == "gem" and sub == "push"):
        return _over_network(program)                                      # uploads to a registry
    if program in _INSTALLERS and sub in ("install", "add"):
        names = [n for n in plain[1:] if "/" not in n or n.startswith("@")]
        return _reading("install", {"packages": ", ".join(names[:3]) or program})
    if (program in _SCRIPT_RUNNERS and sub and not any(a in ("-c", "-e", "-m") for a in args)
            and not re.match(r"^(?:[<>$]\(|`)", sub)):
        return _reading("script", {"program": program, "file": _base(sub)}, [], [sub])
    # Astra r2: scan only an unknown program — a launcher, a compound, a function body, a keyword — for a network
    # program it runs. A names-only step and the file-reading commands in _BENIGN_LOCAL keep their reading.
    if not _names_only(w) and program not in _BENIGN_LOCAL:
        buried = _buried_network(w)
        if buried:
            return _over_network(buried)
    return _reading("run", {"program": program}, [], [a for a in plain if _PATH_LIKE.match(a)])


def _rebase(folder: str | None, path: str) -> str:
    """`path` as seen from `folder` (a `cd` before it), unless it is absolute, from home, a variable or remote."""
    if not folder or re.match(r"^(?:/|~|\$)", path) or _URL_LIKE.match(path) or _REMOTE_PATH.match(path):
        return path
    out: list[str] = []
    for part in f"{folder.rstrip('/')}/{path}".split("/"):
        if part == "." or (part == "" and out):
            continue
        if part == ".." and out and out[-1] not in ("..", "~", ""):
            out.pop()
        else:
            out.append(part)
    return "/".join(out) or "/"


def _flatten(steps: list[dict], container: dict | None, out: list[dict], ctx: dict, depth: int, work: dict) -> None:
    """`ctx`: the shell a step runs in; a `$(…)` or `sh -c '…'` starts its own, so a `cd` inside it stays there.
    `depth`: how many lines these steps are read inside; `work`: what is left of the reading's READ_WORK."""
    prev = None
    for step in steps:
        node = {"w": _words(step["tokens"]), "from": prev if step["piped"] else None, "container": container,
                "merged": False, "run": False, "ctx": ctx}
        line = _inline_line(node["w"])
        if line is not None:
            _deeper(work, line, depth + 1)
        inner = None if line is None else _parse(line)
        if inner:
            _flatten(inner, container, out, {"parent": ctx}, depth + 1, work)   # `sh -c '…'`: its line, read once
        else:
            if step["subs"]:
                _deeper(work, "", depth + 1)                              # parsed with this line: nothing read again
                _flatten(step["subs"], node, out, {"parent": ctx}, depth + 1, work)   # what runs inside it runs first
            out.append(node)
        prev = node


def _code_readers(nodes: list[dict]):
    """For a node, the first step down its pipe that runs its input as code (`| sh`), or None. Each step's next one is
    looked up once, and each answer is kept for every step on the way, so a pipe of many downloads is read in linear
    time (LOOP1 d2; the scan before it searched every node for each step of each download's pipe, cubic)."""
    after: dict[int, dict] = {}
    for m in nodes:
        if m["from"] is not None:
            after.setdefault(id(m["from"]), m)                             # the first, as the scan's next() found
    found: dict[int, dict | None] = {}

    def reader(n: dict) -> dict | None:
        path = []
        while id(n) not in found:
            path.append(n)
            nxt = after.get(id(n))
            if nxt is None or _reads_code(nxt["w"]):
                found[id(n)] = nxt
                break
            n = nxt
        for p in path:
            found[id(p)] = found[id(n)]
        return found[id(n)]
    return reader


#: Programs that read a here-document's body as data, never as code (#828 review). An allowlist: with any other program
#: in the line, the body may be run, so the line keeps this module's own reading. `git commit -F -` reads a message.
_DATA_SINKS = frozenset({"cat", "tee", "grep", "egrep", "fgrep", "wc", "head", "tail", "cut", "tr", "jq", "pbcopy",
                         "base64", "ls", "pwd", "date", "echo", "printf", "true", "false", ":", "test", "[", "read",
                         "cd", "pushd", "popd"})


def _reads_as_data(words: tuple[str, ...]) -> bool:
    """A step that reads its input only as data (`_DATA_SINKS`), or a write with no program."""
    name = words[0].lower() if words else ""
    if not words or name in _DATA_SINKS:
        return True
    rest = list(words[1:])
    return name == "git" and rest[:1] == ["commit"] and any(
        a == "--file=-" or (a in ("-F", "--file") and b == "-") for a, b in zip(rest, rest[1:] + [""]))


def _read_understood(text: str, outside: bool = False) -> dict | None:
    """LOOP1 d2b: a line shell_grammar understands, read from the policy's one pass over it (`terminal_policy.reading`),
    so the card's steps are the commands the rules read: a comment, a here-document's body, a compound command's
    keywords and a `!` are not steps. Each command is a step with the files its own redirections write (one on a
    compound command, or with no command, is a write of its own, after the commands); a wrapper the grammar read
    through, and a bash -c, are not steps: the commands they start are. None when the grammar does not understand the
    whole line, which `_read` then reads as before. The lead is the step a once-only rule or outside-reach asks for
    (`terminal_policy.asks_once`), then the most at stake.
    Where each step runs after a `cd`, `pushd` or `popd` is the grammar's too: only then is the line read again, by
    `shell_grammar.read`, whose folders follow the shell a change is made in (a `$( … )`, a ( … ), a pipe's part, a
    bash -c); the policy's pass leaves folders out. A step whose folders the grammar can't follow (`cd "$X"`) is read
    from the folders the `cd`s before it name, in order, as this module's own reader does.
    `outside`: the command runs outside the sandbox, as the gate read it; only then may a step that reaches outside
    lead, and only where the policy asks `outside-reach` for the text."""
    reading = terminal_policy.reading(text)
    if reading.refused:
        return None
    reach = outside and terminal_policy.OUTSIDE_REACH[0] in terminal_policy.ask_rules(text, outside=True)
    commands, carriers = reading.commands, reading.carriers
    folders: tuple = ()
    if any(words[0].lower() in ("cd", "pushd", "popd") for words in commands):
        full = shell_grammar.read(text)
        if full.understood and len(full.folders) == len(commands) and len(full.writes) == len(reading.writes):
            folders = (full.folders, tuple(where for _, where in full.writes))
    shells = {i for i in carriers if commands[i][0].lower() in _SHELLS}       # bash -c: its own writes stand alone
    owned: dict[int, list[str]] = {}
    alone: list[tuple[str, int]] = []
    for k, (target, owner) in enumerate(reading.writes):
        while owner in carriers and owner not in shells:
            owner += 1                                     # a wrapper's redirection is its command's
        if owner < 0 or owner in shells:
            alone.append((target, k))
        else:
            owned.setdefault(owner, []).append(target)
    ctx: dict = {"parent": None}                           # one shell: a `cd` holds for every step after it
    steps = [(words, owned.get(i, []), folders[0][i] if folders else ())
             for i, words in enumerate(commands) if i not in carriers]
    steps += [((), [target], folders[1][k] if folders else ()) for target, k in alone]
    levels = [terminal_policy.asks_once(words, tuple(writes), reach=reach) for words, writes, _ in steps]
    # #828 review: a here-document's body (or a here-string) is data only when every program in the line reads its
    # input as data. Any other program may run it (an interpreter by `-m` or a runner, a scheduler, a REPL), or run a
    # file it was written into, so that line keeps this module's own reading, as on main.
    if "<<" in text and not all(_reads_as_data(words) and level < 2 for (words, _, _), level in zip(steps, levels)):
        return None
    nodes, once = [], {}
    for (words, writes, where), level in zip(steps, levels):
        name = words[0] if words else ""
        # A wrapper with no command after it (`sudo`, `timeout 5`) took its program, as `_words` reads it.
        took = name in WRAPPERS and not (name == "command" and words[1:2] in (("-v",), ("-V",)))
        node = {"w": {"program": "" if took else name, "args": list(words[1:]), "raw": name, "listed": False,
                      "writes": [f for f in writes if f not in _NOT_A_FILE], "assigns": []},
                "from": None, "container": None, "merged": False, "run": False, "ctx": ctx, "where": list(where)}
        nodes.append(node)
        once[id(node)] = level
    # With no real step, the program of the first step, or of a bash -c with an empty script (`bash -c ''`).
    first = next((n["w"]["program"] for n in nodes if n["w"]["program"]), commands[0][0] if commands else "")
    return _summed(nodes, 0, {"left": READ_WORK * len(text)}, once, first)


def _read(text: str, depth: int = 0, work: dict | None = None) -> dict | None:
    """The line read by this module's own reader, for a line shell_grammar does not understand (and a find -exec
    action inside one): its purpose, what it touches, how many real steps it has, and whether a transfer in it was not
    fully read (`unsure`). `depth`, `work`: as `_flatten`'s; a line read on its own may read READ_WORK times its
    length again. Raises _TooDeep past READ_DEPTH or READ_WORK."""
    steps = _parse(text)
    if steps is None:
        return None
    if work is None:
        work = {"left": READ_WORK * len(text)}
    nodes: list[dict] = []
    _flatten(steps, None, nodes, {"parent": None}, depth, work)
    # #688 review 6e: a download whose output a program runs as code is one step.
    reader = _code_readers(nodes)
    for node in nodes:
        if node["w"]["program"] not in _FETCHERS:
            continue
        nxt = reader(node)
        if nxt is not None:
            node["run"], nxt["merged"] = True, True
        host = node["container"]
        if host is not None and (host["w"]["program"] in _RUNS_CODE or re.match(r"^[$`]", host["w"]["program"])
                                 or host["w"]["program"] == ""):
            node["run"], host["merged"] = True, True
    return _summed(nodes, depth, work)


def _summed(nodes: list[dict], depth: int, work: dict, once: dict[int, int] | None = None,
            first: str | None = None) -> dict:
    """The steps' reading: each real step's purpose; the lead the step that asks most (`once`: node id to
    `terminal_policy.asks_once`'s level; only an understood line has them), then the one with the most at stake, ties
    the first. `first`: the program a line with no real step runs, when not the first node's."""
    once = once or {}
    dirs: dict[int, str | None] = {}

    def dir_of(ctx):
        if ctx is None:
            return None
        return dirs[id(ctx)] if id(ctx) in dirs else dir_of(ctx["parent"])
    real = []
    for node in nodes:
        w = node["w"]
        program, args, writes = w["program"], w["args"], w["writes"]
        folder = dir_of(node["ctx"])
        if program in ("cd", "pushd"):
            to = next((a for a in args if a == "-" or not a.startswith("-")), "~")   # `cd -`: a folder not named
            dirs[id(node["ctx"])] = None if to == "-" else _rebase(folder, to)
            continue
        if program == "popd":
            dirs[id(node["ctx"])] = None
            continue
        wrapped = not program and w.get("raw", "") in WRAPPERS         # `sudo`, `timeout 5` alone (Astra r2, 1)
        quiet = program in QUIET or (not program and not wrapped)
        if node["merged"] or (quiet and not writes):
            continue
        r = _reading("write", {"target": writes[0]}) if quiet else _step(w, depth, work)
        # The grammar's folders when it followed them ("" is the work folder; the last one is where a change led):
        # each path is shown from each; else the folder the `cd`s before it name.
        where = [f or None for f in node.get("where") or ()] or [folder]
        local = _unique([_rebase(f, p) for p in [*r["local"], *writes] for f in reversed(where)])
        if r["purpose"]["key"] == "write":
            r["purpose"] = {"key": "write",
                            "params": {"target": _rebase(where[-1], str(r["purpose"]["params"]["target"]))}}
        r["local"] = local
        r["once"] = once.get(id(node), 0)
        real.append(r)
    if not real:
        if first is None:
            first = next((n["w"]["program"] for n in nodes if n["w"]["program"]), "")
        return {"purpose": {"key": "run", "params": {"program": first}}, "hosts": [], "local": [], "real": 0,
                "unsure": False}
    lead = real[0]
    for r in real[1:]:
        if (r["once"], STAKES.get(r["purpose"]["key"], 1)) > (lead["once"], STAKES.get(lead["purpose"]["key"], 1)):
            lead = r
    return {"purpose": lead["purpose"], "hosts": _unique(h for r in real for h in r["hosts"]),
            "local": _unique(p for r in real for p in r["local"]), "real": len(real),
            "unsure": any(r["unsure"] for r in real)}


def shown(value):
    """HR-3, the one point where a typed url's credentials come off on their way to a card: its userinfo is removed
    (`git_read.without_credentials`: a `scheme://` url's `user:pass@`, a token alone, a plain ssh user; an
    scp-like `user@host:path` stays as written), and nothing else changes. A str is a title's param, a list a touches
    row, and a reading is both: each text param of its purpose (an inner purpose's too) and each touches item, listed
    once. `summarize` returns every reading through it, whichever step read the line, so a reading added later can't
    miss it; a run-later fact names its file or git setting through it (`phrase`), and command_confirm what it puts on
    a touches row (the push card's lines, a delete card's targets). Review round 1: so do the two texts a card shows as
    they are given, Arslan's reason and the label of the machine a command runs on, word by word (`shown_words`; for
    the title and the frame's `why`, `shown_name`; the frame's `remote_host`, protocol.propose_run_command).
    Not covered: a url the reader has already cut so that it no longer reads as one (run as the program, or given to a
    script runner, with no path after its host: its last part, `user:pass@host`, `_base`; a path after `cd <url>`:
    joined to it with its `//` collapsed, `_rebase`); the command as typed, which the Mac card shows whole; and in a
    reason or a label, a credential that isn't a url's userinfo (`shown_words`)."""
    if isinstance(value, str):
        return git_read.without_credentials(value)
    if isinstance(value, list):
        return [git_read.without_credentials(item) for item in value]
    return {**value, "purpose": _shown_purpose(value["purpose"]), "touches": _unique(shown(list(value["touches"])))}


def _shown_purpose(purpose: dict) -> dict:
    out = {**purpose, "params": {k: shown(v) if isinstance(v, str) else v for k, v in purpose["params"].items()}}
    if "inner" in purpose:
        out["inner"] = _shown_purpose(purpose["inner"])
    return out


_WORD = re.compile(r"\S+")
_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")
_AUTHORITY_END = re.compile(r"[/?#]")
#: What stands for a cut that took words of prose with it (one that took only a userinfo leaves nothing, as `shown`).
HIDDEN = "…"


def _next_scheme(text: str, lo: int) -> tuple[int, int] | None:
    """The next `scheme://` at or after `lo`: (where its scheme starts, where its authority starts), or None. Found by
    its `://` and read back over the scheme's characters, never below `lo`, so the whole pass stays linear (a regex
    search for a scheme is quadratic on a long run of letters). A scheme starts with a letter."""
    while (colon := text.find("://", lo)) >= 0:
        start = colon
        while start > lo and text[start - 1] in _SCHEME_CHARS:
            start -= 1
        while start < colon and not text[start].isalpha():
            start += 1
        if start < colon:
            return start, colon + 3
        lo = colon + 3
    return None


def _authority_off(text: str) -> str:
    """v0.1.66 (#1041's verdict on #1012): a `scheme://` url's userinfo in prose, wherever white space splits it, with
    no host grammar deciding where a url ends.

    - The authority runs from the `://` to the next `/`, `?` or `#`, or to the next url's scheme, or to the end of the
      text, white space included, since prose can split a userinfo (`https://user pass@host`).
    - With an `@` in it, everything up to its last `@` comes off: as `shown` does when that part is one word. When it
      held white space, it shows as `HIDDEN`, and the word after that `@` goes too, since it may be a later word's
      host rather than this url's. The cost is over-hiding: after a url with no path, prose up to and including the
      word after a later `@` (an ssh login, an e-mail address) goes, never the other way round.
    - With no `@`, its first word is hidden when a letter follows its first `:` (`user:pass` can't be a host and a
      port). Not covered: a numeric password with no `@` after it.

    The command itself is never changed here (the Mac card shows it whole)."""
    out, pos = [], 0
    while (found := _next_scheme(text, pos)) is not None:
        start = found[1]
        end_at = _AUTHORITY_END.search(text, start)
        end = end_at.start() if end_at is not None else len(text)
        after = _next_scheme(text, start)
        if after is not None and after[0] < end:
            end = after[0]
        at = text.rfind("@", start, end)
        out.append(text[pos:start])
        if at >= 0:
            crossed = any(ch.isspace() for ch in text[start:at])
            out.append(HIDDEN if crossed else "")
            pos = at + 1
            if crossed:
                # #1042 review: the word after that `@` may be a later word's host (`ssh deploy@10.0.0.5`, an e-mail
                # address), not this url's, so it goes too: kept, it would read as the url's host.
                pos += len(re.match(r"\S*", text[pos:end]).group())
            continue
        first = re.match(r"\S*", text[start:end]).group()
        colon = first.find(":")
        if colon >= 0 and any(ch.isalpha() for ch in first[colon + 1:]):
            out.append(HIDDEN)
            pos = start + len(first)
        else:
            pos = start
    out.append(text[pos:])
    return "".join(out)


def shown_label(text: str) -> str:
    """HR-3 review round 1: `shown` for each word of a text, white space as it is. The machine label's own form
    (`protocol.propose_run_command`'s `remote_host`, the title's fact): its last `@` is always the ssh login's, and the
    address after it is the one the user approves, so `_authority_off` never runs on the whole label; its free-form
    name is scrubbed with `shown_words` where the label is built (tool_gates)."""
    return _WORD.sub(lambda word: shown(word.group()), text)


def machine_label(name, user: str, host: str) -> str:
    """The label a remote card names its machine by: `user@host`, or the enrolled machine's free-form name before it.
    v0.1.66 (#1042 review): the name is free text, so it passes `shown_words` here; the login and the address, which
    the user approves, are as given."""
    login = f"{user}@{host}"
    return f"{shown_words(str(name))} ({login})" if name else login


def shown_words(text: str) -> str:
    """`shown` for free text a card or an event shows as given (Arslan's reason for a step, a machine's free-form
    name): each word through `shown` (what main took off, by construction), then `_authority_off`,
    which takes a url's userinfo off even where white space splits it, then each word again. White space as it is.
    Not covered: a credential that isn't a `scheme://` url's userinfo (a token as a word of its own, a password in a
    url's query), nor a userinfo holding an unencoded `/`, `?` or `#` (the authority ends there)."""
    return shown_label(_authority_off(shown_label(text)))


def args_summary(args, limit: int = 200) -> str:
    """The `tool_call` event's `args_summary`: the call's arguments as JSON, cut to `limit`, byte for byte as before
    v0.1.66 (`json.dumps(args, ensure_ascii=False)[:200]`). It reaches the phone as a progress line, the Mac's replay
    and the run log.

    Every value passes as given (the user's decision, 2026-12-01, after #1042): a list of the keys whose value runs
    can't be complete (an MCP tool's own keys, a nested argument, a file's content), and scrubbing a value that runs
    by a url heuristic let whoever wrote it pick the host the record showed. Not covered: credentials in a tool's
    arguments the credential screen doesn't recognise (a url's userinfo) show as typed, as before v0.1.66. A call with
    a secret the screen does recognise is refused before its line is made (`tool_loop._start_call`, the one place that
    makes it), and a write to a credential file comes here without its text (`tool_review.shown_args`). Follow-up: over
    every value of a record, it never names a host the command doesn't contact, and credentials in it are hidden.
    Half a character pair, which no window's frame can carry, is a question mark."""
    return json.dumps(args, ensure_ascii=False)[:limit].encode("utf-8", "replace").decode()


def shown_label_name(text, limit: int) -> str:
    """`shown_name` for the machine's label: `shown_label` (each word, never `_authority_off`) before the cut."""
    whole = untrusted.clean_name(text, len(str(text or "")))
    return untrusted.clean_name(shown_label(whole), limit)


def shown_name(text, limit: int) -> str:
    """HR-3 review round 1: such a text as the title shows it (Arslan's reason, the machine's label in its fact) and the
    frame's `why` (the Mac card's heading), and the reason the gate hands on to both: cleaned as `untrusted.clean_name`
    cleans a name, but through `shown_words` before the cut to `limit`, so a cut never leaves part of a url's userinfo,
    and a character the cleaning drops (a zero-width one inside `://`) can't hide one from it."""
    whole = untrusted.clean_name(text, len(str(text or "")))
    return untrusted.clean_name(shown_words(whole), limit)


def summarize(text: str, *, outside: bool = False) -> dict:
    """What a shell line is for and what it touches: `{"purpose": {key, params[, inner]}, "touches": [...], "more": n,
    "unsure": bool}`, the frame's `summary` the Mac card shows (held to tests/fixtures/card_purpose_vectors.json).
    `unsure`: a transfer in it was not fully read, so it may send local data. Read from the line alone: the rules a
    card lists for it change nothing here (#817 review). A line shell_grammar understands is read from the policy's
    one pass over it (`_read_understood`, LOOP1 d2b); any other keeps this module's own reader. A line that reader
    cannot read (a quote never closed) reads as "Run <its first word>"; one read past READ_DEPTH or READ_WORK says
    Arslan could not read all of it, still with its first word (`notAllRead`, #770 review), and is `unsure`: the part
    not read may send local data, so its card keeps that warning. `outside`: it runs outside the sandbox, as the gate
    read it (`_read_understood`). HR-3: returned through `shown`, the one point a typed url's userinfo comes off (what
    it can't see: its docstring)."""
    return shown(_summary(text, outside))


_FIRST_COMMENTS = re.compile(r"\A(?:[ \t\n]*#[^\n]*(?:\n|\Z))+")       # comment lines before the first command


def _summary(text: str, outside: bool) -> dict:
    """`summarize`'s reading, before `shown`. A comment before the first command is no part of it."""
    line = _FIRST_COMMENTS.sub("", text)
    program = _base((line.strip().split() or [""])[0])
    try:
        r = _read_understood(text, outside)
        if r is None:
            r = _read(line)
    except _TooDeep:
        return {"purpose": {"key": "notAllRead", "params": {"program": program}}, "touches": [], "more": 0,
                "unsure": True}
    if r is None:
        return {"purpose": {"key": "run", "params": {"program": program}}, "touches": [], "more": 0, "unsure": False}
    outside = [p for p in r["local"] if re.match(r"^(?:/|~|\$|\.\.(?:/|$))", p) or _REMOTE_PATH.match(p)]
    return {"purpose": r["purpose"], "touches": _unique([*r["hosts"], *outside, *r["local"]]),
            "more": max(r["real"] - 1, 0), "unsure": r["unsure"]}


def _say(lang: str, group: str, key: str, params: dict) -> str:
    """One string of the table in `lang` (English when it has none), `{{name}}` filled, i18next's `_one` form when
    the count is 1."""
    table = TEXT.get(lang, TEXT["en"])[group]
    if params.get("count") == 1 and f"{key}_one" in table:
        key = f"{key}_one"
    text = table.get(key) or TEXT["en"][group][key]
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(params.get(m.group(1), "")), text)


#: How much of one outside value (an app's, a site's, a tool's or an element's name) a heading keeps.
HEADING_PART_MAX = 128


def heading(key: str, lang: str = "en", **params) -> str:
    """ACM (P2, SMART-8): the heading of a card that is not a command's, from the `card` group in `lang`: it names
    the action and what a yes allows. Every value is cleaned as a name is (no line break, control, bidi or
    zero-width character) and cut to HEADING_PART_MAX; the whole heading fits the phone's (PHONE_MAX)."""
    shown = {k: untrusted.clean_name(v, HEADING_PART_MAX) for k, v in params.items()}
    return untrusted.clean_name(_say(lang, "card", key, shown), PHONE_MAX)


def names_heading(key: str, lang: str = "en", **names) -> str:
    """`heading` for a sentence that must stay whole whatever its names are (an MCP card's "The server says it may change
    or delete things" comes last, so a cut heading lost it): only the names are shortened, each shown cut ("…"), to the
    room the sentence leaves. A short name keeps its length, and the longer ones share the rest."""
    shown = {k: untrusted.clean_name(v, HEADING_PART_MAX) for k, v in names.items()}
    room, left = PHONE_MAX - len(_say(lang, "card", key, {k: "" for k in shown})), len(shown)
    for k in sorted(shown, key=lambda k: len(shown[k])):
        share = max(room // left, 1)
        if len(shown[k]) > share:
            shown[k] = shown[k][:share - 1].rstrip() + "…"
        room, left = room - len(shown[k]), left - 1
    return untrusted.clean_name(_say(lang, "card", key, shown), PHONE_MAX)


def _mark(ch: str) -> str:
    return f"[U+{ord(ch):04X}]"


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _gaps(space: str) -> list[str]:
    """Spaces and tabs in words, in their order: `2 spaces`, `1 tab`."""
    return [_count(len(list(run)), "tab" if ch == "\t" else "space") for ch, run in itertools.groupby(space)]


def _blank_lines(m: re.Match) -> str:
    """A block of lines that show nothing, in words; lines that differ in their spaces and tabs are said apart."""
    said = [(len(list(same)), _gaps(line)) for line, same in itertools.groupby(m.group(1).split("\n")[:-1])]
    return "\n" + "".join(f"[{_count(n, 'line')} of {', '.join(gaps)}]\n" if gaps else f"[{_count(n, 'empty line')}]\n"
                          for n, gaps in said)


# What `shown_code` writes for something else: where the code itself has these words, their bracket is marked.
_SHOWN_MARK = re.compile(r"\[(?=U\+[0-9A-F]{4,6}\]|\d+ (?:space|tab|empty line)s?\]|\d+ lines? of )")


def shown_code(text: str) -> str:
    """Code as a card shows it: its own line breaks and tabs, and every character that shows nothing or would move the
    text around it (control, format, bidi, zero-width, an odd space, a stack of combining marks) as `[U+202E]`. A long run
    of spaces and tabs or of blank lines, which could push the rest out of sight, is said by what it holds. Two texts that
    differ are shown differently, but for how a line break is written (one and the same to JavaScript, in a string too).
    Only for showing: what is sent is the code as given."""
    import unicodedata
    out, marks = [], 0
    for ch in _SHOWN_MARK.sub(_mark("["), text.replace("\r\n", "\n").replace("\r", "\n")):
        category = unicodedata.category(ch)
        marks = marks + 1 if category[0] == "M" else 0
        if ch in "\n\t ":
            out.append(ch)
        elif category in ("Zl", "Zp"):                      # JavaScript ends a line there, so a comment too
            out.append(_mark(ch) + "\n")
        elif category[0] in "CZ" or marks > untrusted._MARKS_MAX or untrusted._in(ord(ch), untrusted._HIDDEN):
            out.append(_mark(ch))
        else:
            out.append(ch)
    said = re.sub(r"\n((?:[ \t]*\n){5,})", _blank_lines, "".join(out))
    return re.sub(r"[ \t]{41,}", lambda m: "".join(f"[{gap}]" for gap in _gaps(m.group())), said)


#: How much of a server's name a card's choices say (`short_name`), so their own words stay in sight.
CHOICE_NAME_MAX = 40


def short_name(text) -> str:
    """An outside name for a card's choices: cleaned as a name is, and shown cut ("…") past CHOICE_NAME_MAX."""
    name = untrusted.clean_name(text, HEADING_PART_MAX)
    return name if len(name) <= CHOICE_NAME_MAX else name[:CHOICE_NAME_MAX - 1].rstrip() + "…"


def _purpose(lang: str, purpose: dict) -> str:
    """A purpose in `lang`: a step run on another machine says that step inside its own sentence."""
    params = dict(purpose["params"])
    if "inner" in purpose:
        params["what"] = _purpose(lang, purpose["inner"])
    return _say(lang, "purpose", purpose["key"], params)


async def language() -> str:
    """The user's language (the `language` setting), as one of the six the app speaks."""
    from sqlalchemy import select

    from server import locale_codes
    from server.db import session as db_session
    from server.db.models import Setting
    try:
        async with db_session.AsyncSessionLocal() as db:
            return locale_codes.normalize(await db.scalar(select(Setting.value).where(Setting.key == "language")))
    except Exception:  # noqa: BLE001 — no settings to read (a probe, a test without a database): English
        return "en"


#: v0.1.66: the longest reason the phone shows as its own row ("Arslan says"; `approval.request`'s `said`).
SAID_MAX = 300


def said_on_phone(frame: dict, why: str) -> None:
    """v0.1.66 (the user's decision of 2026-12-02): on a card whose heading is the code's reading (the card that leaves
    the sandbox, a command with no sandbox around it), Arslan's reason goes to the phone as its own row, in the frame's
    `phone` fields (the Bridge passes them on: `approval.request`'s `said`): cleaned as a name is (`shown_name`: one
    line, no bidi or zero-width character, no url userinfo), at most `SAID_MAX`. An empty reason sends nothing."""
    said = shown_name(why, SAID_MAX)
    if said:
        frame["phone"] = {**(frame.get("phone") or {}), "said": said}


def phrase(shell: str, why: str = "", *, lang: str = "en",
           outside: bool = False, unsandboxed: bool = False, host: str | None = None, shortcut_as_you: bool = False,
           network: bool = False, delete_mode: str = "", reading: dict | None = None, run_later=()) -> str:
    """The card's title in `lang`: first the code's facts, where it runs when that is not this Mac's sandbox and
    whether it uses the network, in a fixed form; then the code's reading of `shell`; then Arslan's reason when it
    gave one. The reason is cut first, then the reading, so the whole title fits the phone's heading (PHONE_MAX) and
    no fact is pushed off it (#689 review 1 and its second round). Cleaned as a name is, so neither the model's words
    nor the command's carry a bidi or zero-width character into the heading. HR-3 review round 1: the reason and the
    machine's label (`host`) lose a url's userinfo before either is cut (`shown_name`).
    `reading`: `summarize(shell)` when the caller already has it (the card's frame `summary`, read from the same
    text), so a long command is read once per card (#817 review); it is not changed. The reading
    does not depend on the command's rules (#817 review).
    `run_later` (HR-3 part 1): what `terminal_policy.run_later_targets` found, on a card the gate asks because the
    command writes a file that runs later where the kernel's hold doesn't stand; a fact names the first file (or the
    git setting), or, for a line the reader understood but couldn't pin down, says it may."""
    facts = []
    s = dict(reading) if reading is not None else summarize(shell, outside=outside or unsandboxed)
    # A delete card says the delete is permanent ("permanent", or the sandbox's); v0.1.66 moves nothing to the Trash.
    if delete_mode in _DELETE_FACTS:
        facts.append(_say(lang, "fact", _DELETE_FACTS[delete_mode], {}))
    on_network = s["purpose"]["key"] == "overNetwork"              # the reading already says it uses the network
    if shortcut_as_you:
        facts.append(_say(lang, "fact", "shortcutAsYou", {}))
    elif outside:
        facts.append(_say(lang, "fact", "outside", {}))
    elif unsandboxed:
        facts.append(_say(lang, "fact", "noSandbox", {}))
    if host:
        facts.append(_say(lang, "fact", "onHost", {"host": shown_label_name(host, 80)}))
    if run_later:
        facts.extend(_run_later_fact(lang, shell, run_later))
    if network and not on_network:
        facts.append(_say(lang, "fact", "network", {}))
    if s["unsure"] and not on_network:                            # a step behind the lead uses the network
        facts.append(_say(lang, "fact", "unsure", {}))
    join = _say(lang, "fact", "join", {})
    lead = untrusted.clean_name(join.join(facts), PHONE_MAX) if facts else ""
    reading = untrusted.clean_name(
        _purpose(lang, s["purpose"]) + (_say(lang, "purpose", "more", {"count": s["more"]}) if s["more"] else ""), TITLE_MAX)
    # The model's words never take the facts' form: a separator, or one that looks like it, is a comma in them.
    said = _SEPARATORS.sub(",", shown_name(why, TITLE_MAX)) if why else ""
    room = PHONE_MAX - (len(lead) + len(join) if lead else 0)
    # #689 review, the second round: Arslan's words are never the only description, so the code's reading comes
    # before them; the reason is cut first, then the reading, never the facts.
    if said and room - len(reading) - len(join) >= 2:
        text = reading + join + _cut(said, room - len(reading) - len(join))
    else:
        text = _cut(reading, room)
    return f"{lead}{join}{text}" if lead else text


def _run_later_fact(lang: str, shell: str, targets) -> list[str]:
    """HR-3 part 1: the card's one line for a write into a file that runs later: the file, else the git setting, else
    (a line the reader understood) that it may; for a line it doesn't understand only what that line names, since
    its card says already that Arslan can't read it.
    The file or setting is named through `shown`, before it is cut to fit."""
    file = terminal_policy.run_later_file(targets)
    if file:
        return [_say(lang, "fact", "runsLater", {"file": untrusted.clean_name(shown(file), 80)})]
    setting = next((t for t in targets if t.startswith(terminal_policy.RUN_LATER_SETTING)), "")
    if setting:
        name = setting.removeprefix(terminal_policy.RUN_LATER_SETTING)
        return [_say(lang, "fact", "runsLaterGit", {"name": untrusted.clean_name(shown(name), 80)})]
    return [] if terminal_policy.reading(shell).refused else [_say(lang, "fact", "runsLaterUnsure", {})]


def consequence(shell: str, lang: str = "en") -> str:
    """A publish, deploy or secret-write card's consequence line in `lang` (`terminal_policy.consequence`): what it
    publishes where, what it deploys where, which secret it sets where. "" when the line has no such step."""
    found = terminal_policy.consequence(shell)
    if found is None:
        return ""
    key, params = found
    return _say(lang, "fact", key, {k: untrusted.clean_name(v, 80) for k, v in params.items()})


def launch_agent(targets, lang: str = "en") -> str:
    """A run-later card's consequence line in `lang` for a LaunchAgent its indirect writers write (`brew services
    start`, `git maintenance start`; `terminal_policy.launch_agent`): what keeps starting at every login. "" for none."""
    found = terminal_policy.launch_agent(targets)
    if found is None:
        return ""
    key, params = found
    return _say(lang, "fact", key, {k: untrusted.clean_name(shown(v), 80) for k, v in params.items()})


def opens(places, lang: str = "en") -> str:
    """The line in `lang` on the card of a command that writes protected places in the sandbox: each path the user's click
    opens for it, whole."""
    return _say(lang, "fact", "opensOnce", {"places": ", ".join(untrusted.clean_name(shown(p), 1000) for p in places)})


def write_also(folders, sites=(), lang: str = "en") -> list[str]:
    """The lines in `lang` on the card of a command that asks to write other folders too: one for each folder, by its whole
    path (`write_also.read` refuses one that wouldn't be shown as it is), what that means, and one for each site."""
    return [*(_say(lang, "card", "alsoNew" if folder.new else "alsoWrites", {"folder": str(folder.path)}) for folder in folders),
            _say(lang, "card", "alsoLater", {}), *(_say(lang, "card", "alsoConnects", {"host": site}) for site in sites)]


def frame_reading(frame: dict | None, shell: str) -> dict | None:
    """A `propose_run_command` frame's `summary` when it was read from `shell` itself (its `pretty` is that text), for
    `phrase(reading=…)`; else None, and the title reads `shell` on its own (#817 review)."""
    return frame.get("summary") if frame and frame.get("pretty") == shell else None


_DELETE_FACTS = {"permanent": "permanent", "sandboxed": "permanentSandbox"}


def _cut(text: str, room: int) -> str:
    return text if len(text) <= room else text[:max(room - 1, 0)].rstrip() + "\u2026"


async def title(shell: str, why: str = "", **where) -> str:
    """`phrase` in the user's language."""
    return phrase(shell, why, lang=await language(), **where)
