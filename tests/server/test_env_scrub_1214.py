"""#1214 item 1: the server's own secrets come off the environment block other processes read (`server/env_scrub.py`).

Each row starts a fresh process with synthetic secrets in its environment (low-entropy values, never a token's shape)
and reads that process the way any other process of the user can (`sysctl(KERN_PROCARGS2)`); a sandboxed command reads
the same bytes (tests/server/sbx/test_procargs_token_1214.py: `READ True`). The rows:
- another process reads `x…` where each secret was, and the server still works with the values it was given;
- later reads in the server (the settings' reload, the secret key's bootstrap) get the value read at start;
- a child that runs server code refuses to start rather than run with no key; with no scrub (CONTROL) it gets the value;
- a child that isn't server code inherits neither a value nor a name;
- git and gh, started with an environment built from the server's, don't get them back.
"""
from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from server import env_scrub
from server.env_scrub import _overwrite, _place
from server.services import git_changes

ROOT = Path(__file__).resolve().parents[2]
_MAC_ONLY = pytest.mark.skipif(sys.platform != "darwin", reason="KERN_PROCARGS2 and _NSGetEnviron are macOS's")
#: Synthetic, low-entropy: never a token's shape.
KEY, TOKEN, USERS = "k" * 40, "t" * 40, "u" * 40
SECRETS = {"ARSLAN_SECRET_KEY": KEY, "ARSLAN_API_TOKEN": TOKEN, "MY_SERVICE_API_KEY": USERS}


def _read_environment(pid: int) -> dict[str, str]:
    """`pid`'s environment as another process of the user reads it (KERN_PROCARGS2: argc, the executable's path, the
    arguments, then the environment). Only names that have a value matter here."""
    libc = ctypes.CDLL(None, use_errno=True)
    buf = ctypes.create_string_buffer(1 << 20)
    size = ctypes.c_size_t(1 << 20)
    mib = (ctypes.c_int * 3)(1, 49, pid)
    assert libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) == 0, ctypes.get_errno()
    raw = buf.raw[:size.value]
    argc = int.from_bytes(raw[:4], "little")
    strings = [s for s in raw[4:].split(b"\0") if s]
    return dict(s.decode(errors="replace").split("=", 1) for s in strings[1 + argc:] if b"=" in s)


def _environment(tmp_path: Path) -> dict[str, str]:
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    return {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "PYTHONPATH": str(ROOT), "ARSLAN_DATA_DIR": str(data),
            "ARSLAN_SECRET_KEY_FILE": "", "MY_SERVICE_TOKEN_FILE": "/somewhere/token", "PLAIN": "kept", **SECRETS}


#: The server's start as far as #1214 goes: the scrub (or not, the CONTROL), the settings read after it and read again,
#: then a child that isn't server code and one that is, both started with no environment of their own.
_SERVER = r"""
import importlib, json, subprocess, sys
from server import env_scrub
taken = env_scrub.scrub() if sys.argv[1] == "scrub" else []
import server.config
first = server.config.settings
again = importlib.reload(server.config).settings
plain = subprocess.run([sys.executable, "-I", "-c", "import json, os; print(json.dumps(dict(os.environ)))"],
                       capture_output=True, text=True)
server_code = subprocess.run([sys.executable, "-c", "from server.config import settings; print(settings.secret_key)"],
                             capture_output=True, text=True)
print(json.dumps({"taken": taken, "key": first.secret_key, "token": first.api_token, "key_again": again.secret_key,
                  "token_again": again.api_token, "plain": json.loads(plain.stdout),
                  "server_code": [server_code.returncode, server_code.stdout.strip(), server_code.stderr[-400:]]}),
      flush=True)
sys.stdin.read()
"""


def _start(tmp_path: Path, mode: str) -> tuple[dict, dict[str, str]]:
    """Run `_SERVER`; what it says, and its environment read from outside while it is still running."""
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, mode], cwd=ROOT, env=_environment(tmp_path),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline()
        assert line, proc.stderr.read()[-2000:]
        return json.loads(line), _read_environment(proc.pid)
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)


@pytest.mark.macos
@_MAC_ONLY
def test_another_process_reads_xs_where_the_servers_secrets_were_and_the_server_keeps_them(tmp_path):
    said, seen = _start(tmp_path, "scrub")
    assert said["taken"] == sorted(SECRETS)
    for name, value in SECRETS.items():
        assert seen[name] == "x" * len(value), name           # the bytes are gone, not just the pointer
        assert value not in json.dumps(seen), name
    assert seen["MY_SERVICE_TOKEN_FILE"] == "/somewhere/token" and seen["PLAIN"] == "kept"
    # This process's later reads (the settings, read again on reload; the key's bootstrap) get what it was given.
    assert (said["key"], said["token"], said["key_again"], said["token_again"]) == (KEY, TOKEN, KEY, TOKEN)


#: Before the scrub, a secret unset (as the frozen entry pops ARSLAN_API_TOKEN) and one set again: both moved only
#: pointers, so their bytes from the start are still in the block.
_MOVED = r"""
import os, sys
os.environ.pop("ARSLAN_API_TOKEN")
os.environ["ARSLAN_SECRET_KEY"] = "r" * 40
from server import env_scrub
print(",".join(env_scrub.scrub()), flush=True)
sys.stdin.read()
"""


@pytest.mark.macos
@_MAC_ONLY
def test_a_secret_unset_or_set_again_before_the_scrub_still_reads_as_xs(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", _MOVED], cwd=ROOT, env=_environment(tmp_path), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        taken = proc.stdout.readline().strip().split(",")
        seen = _read_environment(proc.pid)
        raw = json.dumps(seen)
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
    assert sorted(taken) == sorted(SECRETS)
    for name, value in SECRETS.items():
        assert seen[name] == "x" * len(value), name
    assert "r" * 40 not in raw and TOKEN not in raw


@pytest.mark.macos
@_MAC_ONLY
def test_control_without_the_scrub_another_process_reads_every_secret(tmp_path):
    said, seen = _start(tmp_path, "plain")
    assert said["taken"] == []
    assert {name: seen.get(name) for name in SECRETS} == SECRETS


@pytest.mark.macos
@_MAC_ONLY
def test_a_child_that_isnt_server_code_inherits_neither_the_values_nor_the_names(tmp_path):
    said, _ = _start(tmp_path, "scrub")
    child = said["plain"]
    assert not set(SECRETS) & set(child), sorted(set(SECRETS) & set(child))
    assert not any(v in json.dumps(child) for v in SECRETS.values())
    assert child["MY_SERVICE_TOKEN_FILE"] == "/somewhere/token" and child["PLAIN"] == "kept"
    # What it does see names only what server code would need: never the user's own secrets' names.
    assert child[env_scrub.MARKER] == "ARSLAN_API_TOKEN,ARSLAN_SECRET_KEY"


@pytest.mark.macos
@_MAC_ONLY
def test_a_child_that_runs_server_code_refuses_rather_than_run_with_no_key(tmp_path):
    said, _ = _start(tmp_path, "scrub")
    code, out, err = said["server_code"]
    assert code != 0 and out == "", said["server_code"]
    assert "ARSLAN_SECRET_KEY was given to the parent server in its environment" in err


@pytest.mark.parametrize("taken", ["ARSLAN_SECRET_KEY", "ARSLAN_API_TOKEN"])
def test_server_code_refuses_for_each_needed_name_taken_off_alone(tmp_path, taken):
    """Each refusal on its own: a parent given only the key (or only the token) in its environment."""
    env = {**_environment(tmp_path), env_scrub.MARKER: taken}
    for name in SECRETS:
        env.pop(name)
    done = subprocess.run([sys.executable, "-c", "import server.config"], cwd=ROOT, env=env, capture_output=True,
                          text=True)
    assert done.returncode != 0 and f"{taken} was given to the parent server" in done.stderr, done.stderr[-600:]


@pytest.mark.macos
@_MAC_ONLY
def test_control_without_the_scrub_a_server_code_child_gets_the_real_key(tmp_path):
    said, _ = _start(tmp_path, "plain")
    assert said["server_code"][:2] == [0, KEY], said["server_code"]


#: A scrubbed process's children started with no environment: the default, and with close_fds=False.
_SPAWNS = r"""
import json, subprocess, sys
from server import env_scrub
env_scrub.scrub()
show = [sys.executable, "-I", "-c", "import json, os; print(json.dumps(sorted(os.environ)))"]
print(json.dumps([json.loads(subprocess.run(show, capture_output=True, text=True, close_fds=c).stdout)
                  for c in (True, False)]))
"""


@pytest.mark.macos
@_MAC_ONLY
def test_why_the_spawn_guard_exists_close_fds_false_hands_the_secrets_back(tmp_path):
    """CPython on macOS starts a child with `posix_spawn` when close_fds=False, passing `os.environ`, which the scrub
    leaves whole, instead of the C block (Mac max review on #1217). tests/server/test_spawn_env_guard_1214.py keeps
    product code from doing that; this row pins why, and fails if CPython stops doing it."""
    done = subprocess.run([sys.executable, "-c", _SPAWNS], cwd=ROOT, env=_environment(tmp_path), capture_output=True,
                          text=True)
    default, posix_spawn = json.loads(done.stdout)
    assert not set(SECRETS) & set(default)
    assert set(SECRETS) <= set(posix_spawn)


#: A scrub with its macOS pass made to fail (`how`: it raises, or finds no block), then a child with no environment.
_FAILING = r"""
import json, logging, subprocess, sys
logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(message)s")
from server import env_scrub
def broken(libc):
    if sys.argv[1] == "raises":
        raise OSError("injected")
    return []
env_scrub._exec_strings = broken
taken = env_scrub.scrub()
show = [sys.executable, "-I", "-c", "import json, os; print(json.dumps(sorted(os.environ)))"]
child = json.loads(subprocess.run(show, capture_output=True, text=True).stdout)
print(json.dumps({"taken": taken, "child": child}), flush=True)
sys.stdin.read()
"""


def test_on_every_platform_the_scrub_takes_every_secret_off_what_a_child_inherits(tmp_path):
    """Not macOS-only (the audit on 70b4e8b1d: on Linux the scrub had removed nothing): the pass over the current
    environment runs wherever the scrub does."""
    done = subprocess.run([sys.executable, "-c", _NEUTRAL], cwd=ROOT, env=_environment(tmp_path), capture_output=True,
                          text=True)
    taken, child = json.loads(done.stdout)
    assert sorted(taken) == sorted(SECRETS), done.stderr[-800:]
    assert not set(SECRETS) & set(child)
    assert child["PLAIN"] == "kept" and "MY_SERVICE_TOKEN_FILE" in child
    assert child[env_scrub.MARKER] == "ARSLAN_API_TOKEN,ARSLAN_SECRET_KEY"     # on every platform
    assert "Couldn't take" not in done.stderr


#: Scrub (after `sys.argv[1]`, a step made to raise, or "-"), then a child with no environment of its own: what each
#: says. The child's environment as escaped text, since a name may not be UTF-8.
_NEUTRAL = r"""
import json, logging, os, subprocess, sys
logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(message)s")
from server import env_scrub
step = sys.argv[1] if len(sys.argv) > 1 else "-"
if step == "pop":
    os.environ.pop("ARSLAN_API_TOKEN")
elif step == "set":
    os.environ["ARSLAN_SECRET_KEY"] = "r" * 40
elif step != "-":
    def broken(*a, **k):
        raise RuntimeError("injected")
    owner, _, name = step.rpartition(".")
    import ctypes, ctypes.util
    where = {"ctypes": ctypes, "ctypes.util": ctypes.util, "os": os}.get(owner, env_scrub)
    kept = getattr(where, name)
    setattr(where, name, broken)
taken = env_scrub.scrub()
if step not in ("-", "pop", "set"):
    setattr(where, name, kept)                 # for what this script does next
show = [sys.executable, "-I", "-c", "import json, os; print(json.dumps({os.fsencode(k).decode('ascii', "
        "'backslashreplace'): os.fsencode(v).decode('ascii', 'backslashreplace') for k, v in os.environ.items()}))"]
child = json.loads(subprocess.run(show, capture_output=True, text=True).stdout)
print(json.dumps([[os.fsencode(n).decode("ascii", "backslashreplace") for n in taken], child]), flush=True)
"""


@pytest.mark.parametrize("odd", [b"AA\xff_TOKEN", b"\xff_TOKEN"], ids=["sorts-first", "sorts-last"])
def test_a_name_that_isnt_utf8_doesnt_stop_the_scrub_on_any_platform(tmp_path, odd):
    """The audit on 485abe073, measured on Linux: such a name made the scrub raise, and the server didn't start."""
    env = {**_environment(tmp_path), os.fsdecode(odd): "z" * 30}
    done = subprocess.run([sys.executable, "-c", _NEUTRAL], cwd=ROOT, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-800:]
    taken, child = json.loads(done.stdout)
    escaped = odd.decode("ascii", "backslashreplace")
    assert set(SECRETS) <= set(taken)
    assert escaped in taken or escaped in done.stderr                      # taken off, or named in the warning
    assert not set(SECRETS) & set(child) and escaped not in child and "z" * 30 not in json.dumps(child)


@pytest.mark.parametrize("step", ["ctypes.CDLL", "_exec_strings", "secret_names", "_current", "_overwrite",
                                  "_leftover", "_place", "_unsure", "os.fsencode"])
def test_the_scrub_never_raises_whatever_step_does(tmp_path, step):
    """Each step made to raise in turn: the scrub returns, so the server still starts (it runs first in the frozen
    entry and the lifespan), and what it could take off is still off."""
    done = subprocess.run([sys.executable, "-c", _NEUTRAL, step], cwd=ROOT, env=_environment(tmp_path),
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-800:]
    taken, child = json.loads(done.stdout)
    if step in ("_exec_strings", "_leftover", "_place", "_unsure"):          # after or beside the environ pass
        assert sorted(taken) == sorted(SECRETS) and not set(SECRETS) & set(child)


@pytest.mark.skipif(sys.platform != "linux", reason="/proc/self/environ is Linux's")
def test_on_linux_a_secret_unset_before_the_scrub_is_named_in_the_warning(tmp_path):
    """Off macOS the block from the start isn't overwritten past the environ pass: what's left there is said."""
    done = subprocess.run([sys.executable, "-c", _NEUTRAL, "pop"], cwd=ROOT, env=_environment(tmp_path),
                          capture_output=True, text=True)
    warning = [line for line in done.stderr.splitlines() if "Couldn't take" in line]
    assert len(warning) == 1 and "ARSLAN_API_TOKEN" in warning[0] and TOKEN not in done.stderr, done.stderr[-800:]


def test_a_secret_set_again_before_the_scrub_is_overwritten_or_named_on_any_platform(tmp_path):
    """Unmarked, so the Linux job runs it whatever the pop row does: set again, the value from the start is left where
    another process reads it unless the scrub reaches it there. macOS overwrites it (pass 2), so nothing is said;
    Linux doesn't, so the read-back names it. Never a value in the log."""
    done = subprocess.run([sys.executable, "-c", _NEUTRAL, "set"], cwd=ROOT, env=_environment(tmp_path),
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-800:]
    taken, child = json.loads(done.stdout)
    assert sorted(taken) == sorted(SECRETS) and not set(SECRETS) & set(child)
    warning = [line for line in done.stderr.splitlines() if "Couldn't take" in line]
    if sys.platform == "darwin":
        assert warning == [], done.stderr[-800:]
    else:
        assert len(warning) == 1 and "ARSLAN_SECRET_KEY" in warning[0], done.stderr[-800:]
    assert KEY not in done.stderr and "r" * 40 not in done.stderr


def test_the_scrub_looks_nothing_up_to_reach_libc(tmp_path):
    """No `ctypes.util.find_library`: on Linux it starts `ldconfig`, and its fallback writes a temp file, before the
    server's temp area exists (#1190). With it made to raise, everything is still taken off."""
    done = subprocess.run([sys.executable, "-c", _NEUTRAL, "ctypes.util.find_library"], cwd=ROOT,
                          env=_environment(tmp_path), capture_output=True, text=True)
    taken, child = json.loads(done.stdout)
    assert sorted(taken) == sorted(SECRETS) and not set(SECRETS) & set(child), done.stderr[-800:]


def test_the_warning_names_a_name_that_isnt_utf8_without_raising(caplog):
    env_scrub._unsure([os.fsdecode(b"MY_\xff_TOKEN")])
    (record,) = [r for r in caplog.records if "Couldn't take" in r.getMessage()]
    assert "MY_\\xff_TOKEN" in record.getMessage()


@pytest.mark.skipif(sys.platform != "linux", reason="/proc/<pid>/environ is Linux's")
def test_on_linux_the_values_from_the_start_read_as_xs(tmp_path):
    """Off macOS there is no pass over the block from the start, but a variable nothing unset or set again still
    points into it, so the pass over the current environment overwrites it there."""
    proc = subprocess.Popen([sys.executable, "-c", "import sys\nfrom server import env_scrub\n"
                             "print(env_scrub.scrub(), flush=True)\nsys.stdin.read()\n"], cwd=ROOT,
                            env=_environment(tmp_path), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        proc.stdout.readline()
        raw = Path(f"/proc/{proc.pid}/environ").read_bytes()
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
    seen = dict(e.decode().split("=", 1) for e in raw.split(b"\0") if b"=" in e)
    for name, value in SECRETS.items():
        assert seen[name] == "x" * len(value), name


@pytest.mark.macos
@_MAC_ONLY
@pytest.mark.parametrize("how", ["raises", "finds-nothing"])
def test_when_the_block_from_the_start_cant_be_read_the_rest_still_runs_and_says_so(tmp_path, how):
    proc = subprocess.Popen([sys.executable, "-c", _FAILING, how], cwd=ROOT, env=_environment(tmp_path),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        said = json.loads(proc.stdout.readline())
        seen = _read_environment(proc.pid)
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
        err = proc.stderr.read()
    assert sorted(said["taken"]) == sorted(SECRETS)
    assert not set(SECRETS) & set(said["child"])
    for name, value in SECRETS.items():        # untouched since the start: the first pass reached them there too
        assert seen[name] == "x" * len(value), name
    warning = [line for line in err.splitlines() if "Couldn't take" in line]
    assert len(warning) == 1 and all(name in warning[0] for name in SECRETS), err[-800:]
    assert not any(value in err for value in SECRETS.values())


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(port: int, path: str, token: str) -> int:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=5) as answer:
            return answer.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return 0                                    # not listening yet


def _children(pid: int) -> list[int]:
    done = subprocess.run(["/usr/bin/pgrep", "-P", str(pid)], capture_output=True, text=True)
    return [int(p) for p in done.stdout.split()]


def _serve(tmp_path: Path, how: list[str]):
    """uvicorn serving `server.main:app` with `how`, once every worker has started; its log in `tmp_path`."""
    port = _free_port()
    workers = 2 if how[:1] == ["--workers"] else 1
    log = tmp_path / "server.log"
    with open(log, "w") as out:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "server.main:app", "--host", "127.0.0.1", "--port",
                                 str(port), *how], cwd=ROOT, env=_environment(tmp_path), stdout=out,
                                stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 60
    while log.read_text().count("Application startup complete") < workers or \
            _get(port, "/api/v1/health", TOKEN) != 200:
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            raise AssertionError(log.read_text()[-3000:])
        time.sleep(0.2)
    return proc, port


@pytest.mark.macos
@_MAC_ONLY
@pytest.mark.parametrize("how", [[], ["--reload", "--reload-dir", "server"], ["--workers", "2"]],
                         ids=["one-process", "reload", "two-workers"])
def test_the_dev_server_scrubs_as_it_starts_and_still_takes_its_token(tmp_path, how):
    """The real server as a dev run starts it (uvicorn), so its lifespan's scrub is the one measured. With `--reload`
    or `--workers`, uvicorn's own parent never runs the lifespan and keeps the values (a dev-only residual); each worker
    it starts is server code, gets the real values from it, and scrubs itself as it starts."""
    if how[:1] == ["--workers"]:
        first, _ = _serve(tmp_path, [])        # two workers would both create the new database's tables at once
        first.terminate()
        first.wait(timeout=30)
    proc, port = _serve(tmp_path, how)
    try:
        servers = [c for c in _children(proc.pid) if _listens(c)] if how else [proc.pid]
        assert len(servers) == (2 if how[0:1] == ["--workers"] else 1), servers
        for pid in servers:
            seen = _read_environment(pid)
            for name, value in SECRETS.items():
                assert seen[name] == "x" * len(value), (pid, name)
        for _ in range(4):                                  # whichever worker answers took the real token
            assert _get(port, "/api/v1/settings/providers", TOKEN) == 200
        assert _get(port, "/api/v1/settings/providers", "x" * len(TOKEN)) == 401
    finally:
        proc.terminate()
        proc.wait(timeout=30)


def _listens(pid: int) -> bool:
    """uvicorn's workers, not its other helpers: a worker serves, so it has the listening socket."""
    done = subprocess.run(["/usr/sbin/lsof", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-Fn"], capture_output=True,
                          text=True)
    return "n" in done.stdout


# ── children given an environment built from the server's ──────────────────────────────────────────────────────────

@pytest.fixture
def scrubbed(monkeypatch):
    """As after the scrub: the names taken off, while os.environ keeps the values (env_scrub's design)."""
    for name, value in {**SECRETS, "GH_TOKEN": "g" * 40}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(env_scrub, "_done", sorted([*SECRETS, "GH_TOKEN"]))


def test_git_never_gets_the_servers_secrets_back(scrubbed, monkeypatch, tmp_path):
    seen = {}

    def run(args, **kw):
        seen.update(kw["env"])
        return subprocess.CompletedProcess(args, 0, b"", b"")
    monkeypatch.setattr(git_changes, "_git_exe", lambda: "/usr/bin/true")
    monkeypatch.setattr(git_changes.subprocess, "run", run)
    git_changes._git(tmp_path, "status")
    assert not set(seen) & {*SECRETS, "GH_TOKEN"}
    assert seen["GIT_TERMINAL_PROMPT"] == "0"


def test_gh_gets_its_own_token_and_none_of_the_servers(scrubbed, monkeypatch):
    seen = []

    def run(args, **kw):
        seen.append(kw["env"])
        return subprocess.CompletedProcess(args, 1, b"", b"")
    monkeypatch.setattr(git_changes.shutil, "which", lambda *a, **k: "/usr/bin/false")
    monkeypatch.setattr(git_changes.subprocess, "run", run)
    git_changes._pr_cache.clear()
    git_changes.prs("owner/name", "branch-1214")
    (env,) = seen
    assert env["GH_TOKEN"] == "g" * 40
    assert not set(env) & set(SECRETS)


def test_a_secret_the_scrub_couldnt_take_off_still_isnt_handed_on(monkeypatch):
    """`inherited` drops by the name rule, not by what the scrub managed (the audit on 485abe073: with the environ pass
    failed, git and gh got every secret)."""
    monkeypatch.setenv("MY_SERVICE_API_KEY", USERS)
    monkeypatch.setenv("PLAIN", "kept")
    monkeypatch.setattr(env_scrub, "_done", [])
    env = env_scrub.inherited()
    assert "MY_SERVICE_API_KEY" not in env and env["PLAIN"] == "kept"
    assert env_scrub.inherited(keep=("MY_SERVICE_API_KEY",))["MY_SERVICE_API_KEY"] == USERS


@pytest.mark.parametrize(("name", "secret"), [
    ("ARSLAN_SECRET_KEY", True), ("ARSLAN_API_TOKEN", True), ("OPENAI_API_KEY", True), ("AWS_SECRET_ACCESS_KEY", True),
    ("GH_TOKEN", True), ("DB_PASSWORD", True), ("GOOGLE_APPLICATION_CREDENTIALS", True), ("PRIVATE_KEY", True),
    ("ARSLAN_SECRET_KEY_FILE", False), ("SSH_AUTH_SOCK", False), ("KEYCHAIN_PATH", False), ("TOKEN_URL", False),
    ("MONKEY", False), ("PATH", False), ("HOME", False), (env_scrub.MARKER, False),
    # Widened after the audit (#1214): each one measured as missed before.
    ("PGPASSWORD", True), ("MYSQL_PWD", True), ("GITHUB_PAT", True), ("NPM_AUTH", True),
    ("npm_config__authToken", True), ("SESSION_COOKIE", True),
    # Still not by name: a URL that may hold a password, the working folder, other ordinary names.
    ("DATABASE_URL", False), ("HTTPS_PROXY", False), ("PWD", False), ("OLDPWD", False), ("SSH_AUTH_SOCK", False),
    ("XPC_SERVICE_NAME", False), ("OAUTH_CALLBACK_URL", False), ("COMPAT", False), ("MY_SERVICE_AUTHZ", False),
])
def test_which_names_read_as_secrets(name, secret):
    assert (env_scrub.secret_names([name]) == [name]) is secret


# ── names the OS has that aren't UTF-8 ─────────────────────────────────────────────────────────────────────────────

ODD = os.fsdecode(b"MY_\xff_TOKEN")          # a secret's name that isn't UTF-8 (the Mac max review on 70b4e8b1d)


@pytest.mark.macos
@_MAC_ONLY
def test_a_name_that_isnt_utf8_neither_stops_the_scrub_nor_stays_readable(tmp_path):
    env = {**_environment(tmp_path), ODD: "z" * 30}
    script = ("import json, subprocess, sys\nfrom server import env_scrub\ntaken = env_scrub.scrub()\n"
              "show = [sys.executable, '-I', '-c', 'import os, sys; sys.stdout.write(repr(sorted(os.environb)))']\n"
              "print(json.dumps([len(taken), subprocess.run(show, capture_output=True, text=True).stdout]),"
              " flush=True)\nsys.stdin.read()\n")
    proc = subprocess.Popen([sys.executable, "-c", script], cwd=ROOT, env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        taken, child = json.loads(proc.stdout.readline())
        raw = _raw_block(proc.pid)
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
    assert taken == len(SECRETS) + 1
    assert "b'MY_\\xff_TOKEN'" not in child and "b'ARSLAN_SECRET_KEY'" not in child, child
    assert b"z" * 30 not in raw and KEY.encode() not in raw and TOKEN.encode() not in raw
    assert b"MY_\xff_TOKEN=" + b"x" * 30 in raw


def _raw_block(pid: int) -> bytes:
    libc = ctypes.CDLL(None, use_errno=True)
    buf = ctypes.create_string_buffer(1 << 20)
    size = ctypes.c_size_t(1 << 20)
    mib = (ctypes.c_int * 3)(1, 49, pid)
    assert libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) == 0, ctypes.get_errno()
    return buf.raw[:size.value]


# ── placing the block from the start (`_place`), and writing only what is still there (`_overwrite`) ───────────────

def _block(args: list[bytes], env: list[bytes]):
    """A block laid out as KERN_PROCARGS2 gives it, in memory: (raw, the buffer, each argument's and variable's
    address)."""
    path = b"/usr/bin/exe\0\0\0\0"
    strings = path + b"".join(a + b"\0" for a in args) + b"".join(e + b"\0" for e in env) + \
        b"\0ptr_munge=\0"
    raw = len(args).to_bytes(4, sys.byteorder) + strings
    buf = ctypes.create_string_buffer(strings, len(strings))
    base = ctypes.addressof(buf) - 4                 # raw offset o is at base + o
    first = 4 + len(path)
    addresses, pos = [], first
    for text in [*args, *env]:
        addresses.append(base + pos)
        pos += len(text) + 1
    return raw, buf, addresses[:len(args)], addresses[len(args):]


def test_the_block_is_placed_when_its_arguments_and_variables_are_where_it_says():
    raw, buf, argv, env = _block([b"exe", b"-c"], [b"PLAIN=1", b"A_TOKEN=abc"])
    placed = _place(raw, argv, [env[0]])
    texts = {text: address for address, text in placed}
    assert texts[b"A_TOKEN=abc"] == env[1] and ctypes.string_at(env[1], 11) == b"A_TOKEN=abc"
    assert b"ptr_munge=" in texts


def test_with_argv0_reading_otherwise_nothing_is_placed():
    raw, buf, argv, env = _block([b"exe", b"-c"], [b"A_TOKEN=abc"])
    other = ctypes.create_string_buffer(b"not\0")
    assert _place(raw, [ctypes.addressof(other), argv[1]], env) == []


def test_with_argv0_changed_in_memory_since_it_was_read_nothing_is_placed():
    """Its address is right, but what is there isn't what the block read (rewritten in place since, as a process title
    can be): nothing is trusted to be where it was read."""
    raw, buf, argv, env = _block([b"exe", b"-c"], [b"A_TOKEN=abc"])
    ctypes.memmove(argv[0], b"EXE", 3)
    assert _place(raw, argv, env) == []


def test_with_argv0_at_an_identical_copy_nothing_is_placed():
    raw, buf, argv, env = _block([b"exe", b"-c"], [b"A_TOKEN=abc"])
    copy = ctypes.create_string_buffer(b"exe\0")
    assert _place(raw, [ctypes.addressof(copy), argv[1]], env) == []           # its argument isn't where it says
    raw1, buf1, argv1, env1 = _block([b"exe"], [b"A_TOKEN=abc"])
    assert _place(raw1, [ctypes.addressof(copy)], env1) == []                  # one argument: nothing else agrees


def test_a_variable_pointing_inside_the_block_but_not_at_a_string_places_nothing():
    raw, buf, argv, env = _block([b"exe", b"-c"], [b"A_TOKEN=abc"])
    assert _place(raw, argv, [env[0] + 2]) == []


def test_with_one_argument_a_variable_where_the_block_says_confirms_it():
    raw, buf, argv, env = _block([b"exe"], [b"PLAIN=1", b"A_TOKEN=abc"])
    assert [t for _, t in _place(raw, argv, [env[0]])][:2] == [b"PLAIN=1", b"A_TOKEN=abc"]
    assert _place(raw, argv, []) == []


def test_only_bytes_still_as_read_are_overwritten():
    buf = ctypes.create_string_buffer(b"K_TOKEN=abc")
    address = ctypes.addressof(buf)
    assert _overwrite([(address, b"K_TOKEN=xyz")], {b"K_TOKEN"}) == set()     # not what was read: nothing written
    assert buf.value == b"K_TOKEN=abc"
    assert _overwrite([(address, b"K_TOKEN=abc")], {b"K_TOKEN"}) == {b"K_TOKEN"}
    assert buf.value == b"K_TOKEN=xxx"
    assert _overwrite([(address, b"K_TOKEN=abc")], {b"K_TOKEN"}) == {b"K_TOKEN"}  # already: vouched for, not rewritten


def test_the_frozen_entry_scrubs_before_it_does_anything_else():
    """`main()`'s first two statements: the import and the call, before `_sanitize_env` and every mode (#1217)."""
    import ast
    tree = ast.parse((ROOT / "packaging" / "server_entry.py").read_text())
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    first, second = main.body[:2]
    assert isinstance(first, ast.ImportFrom) and first.module == "server" and first.names[0].name == "env_scrub"
    call = second.value
    assert isinstance(call, ast.Call) and ast.unparse(call.func) == "env_scrub.scrub"


# ── the follow-up to #1217 (the Mac max review's and the audit's last P3s) ─────────────────────────────────────────

def test_argv0_is_read_to_its_own_nul_not_to_the_length_the_block_says():
    """In memory it runs on past where the block ends it: read to its own NUL, it doesn't match, and nothing is placed
    (read to the block's length, it would, and the rest would be trusted)."""
    raw, buf, argv, env = _block([b"exe", b"-c"], [b"A_TOKEN=abc"])
    ctypes.memmove(argv[0] + 3, b"X", 1)            # its NUL gone: "exeX-c" in memory, "exe" in the block
    assert _place(raw, argv, env) == []


def test_a_popped_name_is_not_in_the_marker_a_child_sees(tmp_path):
    """unsetenv succeeds on a name that isn't set: only what was in the environment counts as taken off it, so a name
    the process itself dropped before the scrub (as the frozen entry drops ARSLAN_API_TOKEN) isn't in the marker."""
    done = subprocess.run([sys.executable, "-c", _NEUTRAL, "pop"], cwd=ROOT, env=_environment(tmp_path),
                          capture_output=True, text=True)
    taken, child = json.loads(done.stdout)
    assert child[env_scrub.MARKER] == "ARSLAN_SECRET_KEY", child.get(env_scrub.MARKER)
    assert "ARSLAN_API_TOKEN" not in child


#: macOS: a scrub with one step changed (`sys.argv[1]`), then its own block read as another process reads it.
_STEP = r"""
import json, logging, os, sys
logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(message)s")
from server import env_scrub
real = env_scrub._overwrite
if sys.argv[1] == "pass2-claims":
    os.environ.pop("ARSLAN_API_TOKEN")
    calls = []
    def claims(entries, wanted):
        calls.append(1)
        return real(entries, wanted) if len(calls) == 1 else set(wanted)    # pass 2 says done, writes nothing
    env_scrub._overwrite = claims
elif sys.argv[1] == "current-raises":
    def broken(libc):
        raise RuntimeError("injected")
    env_scrub._current = broken
print(json.dumps(env_scrub.scrub()), flush=True)
sys.stdin.read()
"""


def _step(tmp_path, step):
    proc = subprocess.Popen([sys.executable, "-c", _STEP, step], cwd=ROOT, env=_environment(tmp_path),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        taken = json.loads(proc.stdout.readline())
        seen = _read_environment(proc.pid)
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
        err = proc.stderr.read()
    return taken, seen, [line for line in err.splitlines() if "Couldn't take" in line], err


@pytest.mark.macos
@_MAC_ONLY
def test_what_pass_2_claims_is_checked_by_reading_the_block_back(tmp_path):
    taken, seen, warning, err = _step(tmp_path, "pass2-claims")
    assert seen["ARSLAN_API_TOKEN"] == TOKEN                    # pass 2 wrote nothing: the popped value is there
    assert len(warning) == 1 and "ARSLAN_API_TOKEN" in warning[0] and TOKEN not in err
    assert "ARSLAN_API_TOKEN" not in taken


@pytest.mark.macos
@_MAC_ONLY
def test_pass_2_doesnt_need_the_environ_pass(tmp_path):
    """With the current environ unreadable, pass 1 does nothing; pass 2, placed by the arguments alone, still
    overwrites every value where another process reads it, and the warning names what is still in the environ."""
    taken, seen, warning, err = _step(tmp_path, "current-raises")
    for name, value in SECRETS.items():
        assert seen[name] == "x" * len(value), name
    assert len(warning) == 1 and all(name in warning[0] for name in SECRETS)
