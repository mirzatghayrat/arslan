"""PATH resolution for stdio MCP spawns.

A Finder-launched .app inherits LaunchServices' minimal PATH
(/usr/bin:/bin:/usr/sbin:/sbin) — Homebrew/nvm/volta dirs are absent, so a
`command: npx` server dies with [Errno 2] in the packaged build while dev,
which inherits the terminal's PATH, never reproduces it. The fix is twofold
because resolving the command alone is not enough: `npx` re-launches `node`
from the child's PATH, so the child env needs the merged PATH too.

The user's PATH is fetched once per process from an INTERACTIVE login shell (the user's dotfiles are where
Homebrew, nvm and installers like `claude`'s append themselves; SMART-1: a zsh login shell alone never reads
~/.zshrc), with hard fallbacks for when that resolution fails. It runs in the server, outside every sandbox, with a
minimal environment. The commands run later read none of the user's shell startup files (`bash -p -c`).
"""
from __future__ import annotations

import contextlib
import functools
import os
import re
import secrets
import shutil
import signal
import subprocess
import threading
import zipfile
from pathlib import Path

_FALLBACK_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
#: SMART-1: where user-level installers put their tools, under ~ (added even when the shell can't answer).
_HOME_FALLBACK_DIRS = (".local/bin", "bin", ".cargo/bin")
_SHELL_TIMEOUT = 5.0

# Ambient provider keys, the Arslan secret, SSH agents, NODE_OPTIONS and
# PYTHONPATH must not leak into every third-party MCP subprocess. This is
# least-privilege environment passing, NOT filesystem/process isolation.
_AMBIENT_KEYS = frozenset({
    "HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
    "TMPDIR", "TMP", "TEMP", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
    "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
})


def child_environment(additions: dict, explicit: dict) -> dict:
    """Only runtime basics and explicitly configured server credentials cross. #1190: the server's own temp area
    (`server_temp`) isn't one of them: a child that isn't one of the server's helpers (an MCP server, a terminal's
    command before its run's TMPDIR is set) gets the per-user temp folder, as before #1190, never the area, which
    every profile closes and the start's sweep removes. A capability server, a command and a hook set their own
    TMPDIR over this."""
    ambient = {key: value for key, value in os.environ.items() if key.upper() in _AMBIENT_KEYS}
    for key in [k for k in ambient if k.upper() in _TEMP_KEYS and _in_server_area(ambient[k])]:
        ambient[key] = _outside_temp()
    return {**ambient, **additions, **explicit}


_TEMP_KEYS = frozenset({"TMPDIR", "TMP", "TEMP"})


def _in_server_area(value: str) -> bool:
    from server.services import run_temp
    from server.services.sandbox_profile import real
    root = real(run_temp.server_root())
    path = real(value)
    return path == root or root in path.parents


def _outside_temp() -> str:
    from server.services import run_temp
    return str(run_temp.user_temp())


#: SMART-1 review: the only variables the PATH-resolving shell gets. The server's own environment holds the Arslan
#: secret and provider keys, which an rc file has no business seeing.
_RESOLVING_KEYS = ("HOME", "USER", "LOGNAME", "SHELL", "ZDOTDIR", "XDG_CONFIG_HOME", "LANG", "LC_ALL", "LC_CTYPE",
                   "TZ", "TMPDIR")
#: Set while Arslan reads the PATH, so an rc can skip slow or interactive steps (unlocking credentials, say):
#: `[[ -n $ARSLAN_RESOLVING_ENVIRONMENT ]] && return`. VS Code sets VSCODE_RESOLVING_ENVIRONMENT the same way.
RESOLVING_FLAG = "ARSLAN_RESOLVING_ENVIRONMENT"


def _resolving_environment() -> dict:
    env = {key: os.environ[key] for key in _RESOLVING_KEYS if os.environ.get(key)}
    if "TMPDIR" in env and _in_server_area(env["TMPDIR"]):        # #1190: a user's rc files aren't a helper
        env["TMPDIR"] = _outside_temp()
    env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", TERM="dumb", **{RESOLVING_FLAG: "1"})
    return env


def _shell_output(argv: list[str], env: dict) -> str:
    """What the shell printed on stdout within `_SHELL_TIMEOUT`. After the limit its whole process group is
    killed, and what it printed before the kill is still returned (an rc that leaves a child holding the pipe
    after the PATH was printed must not lose that PATH)."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    except Exception:  # noqa: BLE001 — a broken shell must never block a spawn
        return ""
    partial: bytes | str | None = None
    try:
        out, _ = proc.communicate(timeout=_SHELL_TIMEOUT)
        return _decoded(out)
    except subprocess.TimeoutExpired as exc:
        partial = exc.output
    except Exception:  # noqa: BLE001 — fails closed: the group is killed below and only what was read counts
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        out, _ = proc.communicate(timeout=1)     # everything read so far, the part before the limit included
        return _decoded(out)
    except subprocess.TimeoutExpired as exc:   # a child that left the group still holds the pipe: give up on it
        return _decoded(exc.output or partial)
    except Exception:  # noqa: BLE001 — the pipes are abandoned, not waited on
        return _decoded(partial)


def _decoded(out: bytes | str | None) -> str:
    if isinstance(out, bytes):
        return out.decode("utf-8", errors="replace")
    return out or ""


#: #674 review: one read at a time, so calls that overlap before the cache is filled (the supervisor's prewarm,
#: a command, the turn's environment note) run the user's rc once, not once each.
_RESOLVE_LOCK = threading.Lock()


def login_shell_path() -> str:
    """The user's interactive PATH (read once per process, see `_login_shell_path_once`). It may wait for the
    shell, up to about 12 s at worst, so callers on the event loop call it, or `merged_path`, in a thread."""
    with _RESOLVE_LOCK:
        return _login_shell_path_once()


@functools.lru_cache(maxsize=1)
def _login_shell_path_once() -> str:
    """The user's interactive PATH, or "" when the shell can't produce one in time.

    SMART-1: `-i -l`, so zsh reads ~/.zshrc as well as ~/.zprofile (the old `-l` alone never read ~/.zshrc). When
    that gives no PATH (an rc that hangs, say), `-l` alone is tried, so what ~/.zprofile adds isn't lost too. The
    PATH is printed between a marker made fresh for each try, so whatever the rc files print (a banner, a fake
    marker) is ignored; stdin is empty, so a prompt in them reads EOF; the environment is minimal
    (`_resolving_environment`); and the whole process group gets `_SHELL_TIMEOUT` seconds, then is killed, so an
    rc that hangs, or leaves a child holding the pipes, can't hold a spawn."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    env = _resolving_environment()
    for flags in (("-i", "-l"), ("-l",)):
        token = secrets.token_hex(8)
        script = f'printf "\\n__ARSLAN_PATH_{token}__%s__END_{token}__\\n" "$PATH"'
        start, end = f"__ARSLAN_PATH_{token}__", f"__END_{token}__"
        for line in _shell_output([shell, *flags, "-c", script], env).splitlines():
            if line.startswith(start) and line.endswith(end):
                found = line[len(start):-len(end)].strip()
                if found:
                    return found
    return ""


login_shell_path.cache_clear = _login_shell_path_once.cache_clear   # type: ignore[attr-defined]


def merged_path() -> str:
    """Current PATH first (dev behaviour unchanged), then login-shell additions,
    then hard fallbacks — deduplicated, order-preserving. Only absolute folders: a `.` or a relative entry (an rc
    that adds `.`) would let a file planted in a command's working folder shadow the real tool (#674 review)."""
    return _merged(login_shell_path())


def path_so_far() -> str:
    """`merged_path` for code on the event loop: with the login shell's additions once they have been read, else
    without them. It never waits for the shell."""
    return _merged(_login_shell_path_once() if _login_shell_path_once.cache_info().currsize else "")


def _merged(login: str) -> str:
    parts: list[str] = []
    home = os.environ.get("HOME") or os.path.expanduser("~")
    fallbacks = [*_FALLBACK_DIRS, *(os.path.join(home, d) for d in _HOME_FALLBACK_DIRS)]
    for chunk in (os.environ.get("PATH", ""), login, os.pathsep.join(fallbacks)):
        for p in chunk.split(os.pathsep):
            if p and "\0" not in p and os.path.isabs(p) and p not in parts:   # a NUL breaks every spawn
                parts.append(p)
    return os.pathsep.join(parts)


def resolve_command(command: str) -> str:
    """Absolute path for a bare command name, searched on the merged PATH.

    Commands already carrying a path separator are the user's explicit choice
    and pass through untouched. A miss raises with the actual cause — the bare
    [Errno 2] the OS produces reads as a broken server, not a PATH problem.
    """
    if os.path.sep in command:
        return command
    found = shutil.which(command, path=merged_path())
    if found is None:
        hint = (
            " — install Node.js (e.g. `brew install node`)"
            if command in ("npx", "node", "npm") else ""
        )
        raise FileNotFoundError(
            f"command '{command}' was not found on PATH. The packaged app does not "
            f"inherit your terminal's PATH; the login shell's PATH was searched too{hint}"
        )
    return found


# ── 0.1.61 §B1: Arslan's pinned Node and uv for bare npx/node/npm/uvx/uv ─────────────────

#: bare command → (runtime, the binary inside that runtime's folder)
_PINNED = {"node": ("node", "bin/node"), "npm": ("node", "bin/npm"), "npx": ("node", "bin/npx"),
           "uv": ("uv", "uv"), "uvx": ("uv", "uvx")}


def runtime_for(command: str) -> str | None:
    """'node' | 'uv' when `command` is a bare name Arslan pins, else None. (No key of _PINNED
    holds a path separator, so an explicit path is never a match.) Case-blind, as the Mac's file system finds
    `Npx` too (#623 review L-1)."""
    entry = _PINNED.get((command or "").lower())
    return entry[0] if entry else None


def pinned_command(command: str) -> tuple[str, str | None]:
    """(absolute pinned binary, its bin dir) when that exact binary is installed; else
    (command, None). Never downloads: the supervisor decides when to fetch (0.1.61 §B1). Case-blind (#623 L-1)."""
    entry = _PINNED.get((command or "").lower())
    if entry is None:
        return command, None
    from server.services import capability_runtime

    path = capability_runtime.binary(entry[0], entry[1])
    if not (capability_runtime.ready(entry[0]) and path.is_file()):
        return command, None
    return str(path), str(path.parent)


# ── what a launcher takes from its working folder ────────────────────────────────────────

#: launcher → names in its working folder, or in the one above, that can change what it starts. Kept by hand: it can
#: miss one. Seen to act, run offline: npm's (10 to 12; `.npm-extension.*` from 12), uv's (0.11), tsx's (4) and yarn 1's
#: `.yarnrc`. From their documentation or source only: pnpm's, bun's, ts-node's and yarn's others. `uvx` reads none.
_JS = (".npmrc", ".npm-extension.mjs", ".npm-extension.cjs", "package.json", "package.yaml", "package.json5",
       "node_modules", "pnpm-workspace.yaml", ".pnpmfile.cjs", ".pnpmfile.mjs", ".yarnrc", ".yarnrc.yml", ".env.yarn")
_BUN = (*_JS, "bunfig.toml", "tsconfig.json", "jsconfig.json")                 # and whatever starts with .env
_LAUNCHER_INPUTS = {
    **dict.fromkeys(("npx", "npm", "pnpm", "pnpx", "yarn", "corepack"), _JS),
    **dict.fromkeys(("bun", "bunx"), _BUN),
    **dict.fromkeys(("tsx", "ts-node"), ("tsconfig.json",)),
    "uv": ("uv.toml", "pyproject.toml", ".python-version", ".python-versions", ".venv", "pyvenv.cfg"),
}
#: Node then looks a module up from the working folder: in its `node_modules`, or by its `package.json`'s own name.
_NODE_BY_NAME = re.compile(r"-[rep].*|--(require|import|(experimental-)?loader|eval|print)")
_PYTHON = re.compile(r"(python|pypy)\w*")
_PYTHON_MODULE = re.compile(r"-[a-zA-Z]*[mc].*|--module")   # -m, -c, -um: Python then searches the working folder first
_PYTHON_SUFFIXES = (".py", ".pyc", ".so")
_SCAN_LIMIT = 500_000                                      # files and folders: about 0.4 s


def launcher_input(command: str, args: list, folder: Path) -> Path | None:
    """What in `folder`, or in the one above, can change what this command starts there, or None. A hand-added
    server's own tools can write to the folder it starts in, so what is there isn't the user's word on what to run.
    Every word of the command line is looked at, so a launcher behind `env` or `bash -c` is found too. What can't be
    listed counts: its files can still be read by name."""
    words = [word for part in (command, *args) for word in re.findall(r"[\w-]+", str(part))]    # /, @, =, ;, ' end one
    programs = {word.lower() for word in words}
    names = {name for program in programs for name in _LAUNCHER_INPUTS.get(program, ())}
    if programs & {"node", "nodejs", "tsx", "ts-node"} and any(_NODE_BY_NAME.fullmatch(word) for word in words):
        names |= {"node_modules", "package.json"}
    try:
        for place in (folder, folder.parent):
            for name in sorted(names):
                if os.path.lexists(place / name):          # the file system's own idea of the name (letter case)
                    return place / name
            if programs & {"bun", "bunx"}:
                for name in os.listdir(place):
                    if name.lower().startswith(".env"):
                        return place / name
        if "uv" in programs:                               # `uv run NAME` starts a program called NAME there first
            for path in (folder / word for word in words):
                if os.path.lexists(path / "__main__.py") or os.path.isfile(path) and zipfile.is_zipfile(path):
                    return path
            for path in (folder / word for part in args for word in re.findall(r"[\w.-]+", str(part))):
                if os.path.lexists(path / "__main__.py"):   # a name with a dot: a folder only, for a spreadsheet is a zip
                    return path
        if (any(program == "uv" or _PYTHON.fullmatch(program) for program in programs)
                and any(_PYTHON_MODULE.fullmatch(word) for word in words)):
            return _python_input(folder)
    except OSError as error:
        return Path(error.filename or folder)
    return None


def _python_input(folder: Path) -> Path | None:
    """The first file in `folder` that Python could load code from: at any depth, since a folder needs no `__init__`.
    With more in it than Arslan looks through, the folder itself."""
    waiting, left = [folder], _SCAN_LIMIT
    while waiting:
        # A folder gone since it was listed holds nothing.
        with contextlib.suppress(FileNotFoundError), os.scandir(waiting.pop()) as entries:
            for entry in entries:
                left -= 1
                if left < 0:
                    return folder
                if entry.name.endswith(_PYTHON_SUFFIXES):
                    return Path(entry)
                if not entry.is_file(follow_symlinks=False) and os.path.isdir(entry):
                    waiting.append(entry)
    return None


# ── 0.1.61 §B1: a server's own secrets never leave in its error text ──────────────────────

_TRIVIAL = frozenset({"true", "false", "yes", "no", "null", "none", "on", "off"})


def secret_forms(server: dict) -> list[str]:
    """Every form in which this server's own secrets could appear in its error text: its env
    values (header values for http, and the token after "Bearer"), the query values and the
    userinfo of its URL. `httpx.HTTPStatusError` prints the URL exactly as written, so the query
    values are taken both decoded and as written (`a+b/c==`, lower-case `%2f`, a partly encoded
    value all print differently from any re-encoding), and the userinfo both as written and
    decoded (a token may be the username alone). Each is added raw, `quote`d with the default
    safe set, `quote`d with none, and `quote_plus`'d. Longest first, so a short secret inside a
    longer one never leaves the longer one's tail behind. Under 4 characters, or a plain boolean
    word, is not a secret."""
    import urllib.parse

    values = [str(v) for v in (server.get("env") or {}).values() if v]
    moved = [str(v) for v in (server.get("secrets") or {}).values() if v]     # SEC1: moved secrets, as written
    values += moved + [urllib.parse.unquote(v) for v in moved]                  # and as a server may echo them
    url = urllib.parse.urlsplit(server.get("url") or "")
    values += [v for _, v in urllib.parse.parse_qsl(url.query) if v]
    values += [pair.partition("=")[2] for pair in url.query.split("&") if "=" in pair]
    for userinfo in (url.username, url.password):
        if userinfo:
            values += [userinfo, urllib.parse.unquote(userinfo)]
    forms: set[str] = set()
    for value in values:
        for part in (value, *value.split()[1:2]):
            if len(part) >= 4 and part.lower() not in _TRIVIAL:
                forms |= {part, urllib.parse.quote(part, safe=""), urllib.parse.quote(part),
                          urllib.parse.quote_plus(part)}
    return sorted(forms, key=len, reverse=True)


def mask(text: str, secrets: list[str]) -> str:
    """Replace every secret with ****, longest first."""
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        text = text.replace(secret, "****")
    return text
