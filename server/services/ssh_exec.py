"""SSH transport (spec P3b §2.3). An INDEPENDENT code path.

Why independent: `command_policy`'s own module comment says that admitting a
fetcher (curl/wget/ssh) to the binary whitelist makes the whole risk tiering
decorative, because "run this LOW command" becomes "run arbitrary code". So ssh
is not added there. This module is the P3a shape repeated — a new capability
gets a new road, it does not widen an existing defence.

What the kernel can and cannot do here, MEASURED on 2026-08-21, not reasoned:

  * `(allow network-outbound (remote tcp "192.168.1.8:22"))` is REJECTED outright
    by sandbox-exec: "host must be * or localhost in network address". There is
    therefore NO kernel-level way to confine ssh to the one machine the user
    approved. Do not write, in code or in UI copy, that the sandbox keeps this to
    the approved host. The host boundary is `is_valid_host` plus the staged-key
    handshake below, and nothing else — the same pure-function situation as the
    P1 path guard.
  * The PORT can be confined, and it enforces. Under `(deny network*)` plus
    `(allow network-outbound (remote tcp "*:22"))`, a child connecting to tcp/80
    or udp/53 gets EPERM while tcp/22 proceeds normally. Two consequences, both
    load-bearing: the child has NO DNS (hence `is_valid_host` accepting only IPv4
    literals — which is exactly what LAN discovery hands us), and the child has no
    outbound channel on any other port to send what it read back out.

Trust model for this round: NOTHING is remembered. `probe()` reads a host key,
the tool loop shows its fingerprint on the confirmation card, and approval
`stage()`s that exact key for ONE upcoming run which `take()` consumes. A second
run finds an empty slot and must ask again. Persisting a known host is P3c, and
keeping the staging one-shot is what makes "P3b stores no trusted hosts" a
property of the code rather than a promise.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shlex
import signal
import tempfile
from collections.abc import Iterable
from pathlib import Path

from server.services import ssh_keys
from server.services.code_sandbox import _seatbelt_wrapper
from server.services.sandbox_profile import Profile, close_private, close_trash, real, remote_tcp, sbpl_string
from arslan.aio import within

logger = logging.getLogger(__name__)

SSH = "/usr/bin/ssh"
SSH_KEYSCAN = "/usr/bin/ssh-keyscan"
SSH_KEYGEN = "/usr/bin/ssh-keygen"
SSH_AGENT = "/usr/bin/ssh-agent"
SSH_ADD = "/usr/bin/ssh-add"

#: #1216: the run's agent socket, by a name relative to the run's folder, which is every agent, ssh-add and ssh
#: process's working folder. Relative because a socket's path must fit in 104 bytes, and the server's temp area alone
#: takes 88 of them on a real Mac (`test_private_temp_1190`), before the run's own folder.
AGENT_SOCKET = "agent"
AGENT_START_S = 5.0

SSH_PORT = 22
CONNECT_TIMEOUT_S = 10
PROBE_TIMEOUT_S = 15.0
RUN_TIMEOUT_S = 60.0
MAX_OUTPUT_CHARS = 20_000

#: Key types worth asking for. Deliberately no DSA.
KEY_TYPES = "ed25519,rsa,ecdsa"

_IPV4 = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")
#: POSIX-ish account names. Anything else is refused rather than escaped, because
#: the user part is spliced into `user@host` and a permissive rule here would be
#: a second place to get quoting right.
_USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def is_valid_host(host) -> bool:
    """True only for a dotted-quad IPv4 literal.

    Hostnames are refused BECAUSE OF the sandbox, not despite it: the profile
    denies UDP, so the child cannot resolve a name at all, and accepting one
    would produce a confusing failure at connect time instead of a clear refusal
    here. LAN discovery yields addresses, so nothing legitimate needs a name.
    """
    if not isinstance(host, str):
        return False
    m = _IPV4.match(host.strip())
    if not m:
        return False
    return all(0 <= int(g) <= 255 and (g == "0" or not g.startswith("0"))
               for g in m.groups())


def is_valid_user(user) -> bool:
    return isinstance(user, str) and bool(_USER.match(user.strip()))


def ssh_profile(own: Iterable[Path] = (), agent: Path | None = None) -> str:
    """Deny all network except outbound tcp/22. See the module docstring for the
    measurement behind the `*` — a literal address here is a hard sandbox-exec
    error, not a stricter policy. #1190: `own`, this run's folders in the server's
    temp area (its home), the only ones there it reads. #1216: `agent`, the run's
    agent socket, the one socket it may connect to (measured: without this rule
    ssh can't reach the agent and the login is refused)."""
    rules = Profile("allow")
    rules.deny("network*")
    rules.allow("network-outbound", remote_tcp("*", SSH_PORT))
    if agent is not None:
        rules.allow("network-outbound", f"(remote unix-socket (path-literal {sbpl_string(str(real(agent)))}))")
    close_private(rules, own_server=own)     # #1188, #1190: the per-user temp folder's roots, but for its own folders
    close_trash(rules)                      # #1162: the Trash is closed in every profile Arslan writes, this one too
    return rules.text()


def remote_command_line(command: str, argv: list[str]) -> str:
    """Quote the command for the REMOTE login shell.

    🔴 This is load-bearing and it is the one thing that does not carry over from
    local execution. Locally, argv goes straight to execve and no shell ever sees
    it, which is why `command_policy._SHELL_META` only has to cover a handful of
    characters. `ssh host cmd args` joins its arguments and hands the string to
    the remote user's login shell, where `*`, `?`, `~`, whitespace, quotes and
    backslashes all mean something — and none of those are in _SHELL_META. Every
    element is quoted here; removing this is a remote glob expansion.
    """
    return " ".join(shlex.quote(part) for part in [command, *argv])


# ── one-shot host-key staging ──────────────────────────────────────────────────
_staged: dict[str, list[str]] = {}


def stage(host: str, key_lines: list[str]) -> None:
    """Remember, for exactly one upcoming run, the host key the user just approved."""
    _staged[host] = list(key_lines)


def take(host: str) -> list[str] | None:
    """Consume the staged key. Returns None when nothing was approved for `host`."""
    return _staged.pop(host, None)


def clear_staged() -> None:
    _staged.clear()


def _bounded(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT_CHARS else text[:MAX_OUTPUT_CHARS] + "\n[truncated]"


async def _sandboxed(argv: list[str], *, timeout_s: float, home: Path, agent: bool = False) -> dict:
    """Run one ssh-family binary under the port-confined profile, `home` its own, and with `agent` the run's agent
    socket in it (`AGENT_SOCKET`) the one socket it may reach."""
    wrapper = _seatbelt_wrapper(ssh_profile([home], agent=home / AGENT_SOCKET if agent else None))
    if wrapper is None:
        return {"ok": False, "exit_code": None,
                "error": "the command sandbox is unavailable (macOS seatbelt required); "
                         "refusing to reach another machine without it"}
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home),
           "LC_ALL": "en_US.UTF-8"}
    try:
        proc = await asyncio.create_subprocess_exec(
            *wrapper, *argv, cwd=str(home), env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as exc:
        return {"ok": False, "exit_code": None, "error": f"could not start ssh: {exc}"}
    try:
        out_b, err_b = await within(proc.communicate(), timeout=timeout_s)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return {"ok": False, "exit_code": None,
                "error": f"timed out after {int(timeout_s)}s"}
    return {"ok": proc.returncode == 0, "exit_code": proc.returncode,
            "stdout": _bounded(out_b.decode("utf-8", "replace")),
            "stderr": _bounded(err_b.decode("utf-8", "replace"))}


async def _fingerprints(key_lines: list[str], home: Path) -> list[str]:
    """Turn known_hosts lines into human-comparable fingerprints via ssh-keygen -lf."""
    src = home / "scanned"
    src.write_text("\n".join(key_lines) + "\n")
    res = await _sandboxed([SSH_KEYGEN, "-l", "-f", str(src)],
                           timeout_s=PROBE_TIMEOUT_S, home=home)
    if not res.get("ok"):
        return []
    return [ln.strip() for ln in res.get("stdout", "").splitlines() if ln.strip()]


async def probe(host: str) -> dict:
    """Read a host's public key and report its fingerprint. No credentials, no
    execution — this is the read-only half of reaching a machine."""
    if not is_valid_host(host):
        return {"ok": False, "error": "host must be an IPv4 address like 192.168.1.8 "
                                      "(names cannot be resolved from here)"}
    host = host.strip()
    tmp = Path(tempfile.mkdtemp(prefix="arslan-sshprobe-"))
    try:
        res = await _sandboxed([SSH_KEYSCAN, "-T", str(CONNECT_TIMEOUT_S),
                                "-t", KEY_TYPES, host],
                               timeout_s=PROBE_TIMEOUT_S, home=tmp)
        if res.get("error"):
            return {"ok": False, "error": res["error"]}
        lines = [ln for ln in res.get("stdout", "").splitlines()
                 if ln.strip() and not ln.startswith("#")]
        if not lines:
            return {"ok": False, "host": host,
                    "error": f"no SSH service answered on {host}:{SSH_PORT} "
                             "(is Remote Login enabled on that machine?)"}
        return {"ok": True, "host": host, "keys": lines,
                "fingerprints": await _fingerprints(lines, tmp)}
    finally:
        ssh_keys._wipe(tmp)


async def run(host: str, user: str, command: str, argv: list[str], *,
              private_pem: str, timeout_s: float = RUN_TIMEOUT_S) -> dict:
    """Run one already-approved command on `host`.

    Refuses unless a host key was staged for this host by the confirmation the
    user just gave. That is what closes the gap between "the card showed me a
    fingerprint" and "ssh connected to that same machine": the staged key becomes
    the ONLY known_hosts entry, and StrictHostKeyChecking makes ssh itself refuse
    anything else. Checking a fingerprint at card time and letting ssh trust on
    first use at run time would leave exactly the window this closes.
    """
    if not is_valid_host(host):
        return {"ok": False, "error": "host must be an IPv4 address"}
    if not is_valid_user(user):
        return {"ok": False, "error": "invalid remote username"}
    host, user = host.strip(), user.strip()
    keys = take(host)
    if not keys:
        return {"ok": False,
                "error": f"no confirmed host key for {host}; this command was not "
                         "approved for this machine"}
    tmp = Path(tempfile.mkdtemp(prefix="arslan-sshrun-"))
    try:
        known = tmp / "known_hosts"
        known.write_text("\n".join(keys) + "\n")
        try:
            public = ssh_keys.public_line(private_pem)
        except (ValueError, TypeError, UnicodeError):
            return {"ok": False, "error": "Arslan's SSH identity can't be read; create it again in Settings"}
        selector = tmp / "identity.pub"         # the PUBLIC half: picks our key out of the agent
        selector.write_text(public + "\n")
        async with _agent(tmp, private_pem, lifetime_s=int(timeout_s) + 30) as failed:
            if failed:
                return {"ok": False, "host": host, "error": failed}
            res = await _sandboxed([
                SSH,
                "-F", "/dev/null",              # ignore any user ssh_config
                "-i", str(selector),
                "-o", "IdentitiesOnly=yes",     # our key or nothing
                "-o", f"IdentityAgent={AGENT_SOCKET}",   # #1216: the run's own agent, relative to `tmp`
                "-o", "BatchMode=yes",          # never prompt for anything
                "-o", "PasswordAuthentication=no",
                "-o", "KbdInteractiveAuthentication=no",
                "-o", "StrictHostKeyChecking=yes",
                "-o", f"UserKnownHostsFile={known}",
                "-o", f"ConnectTimeout={CONNECT_TIMEOUT_S}",
                "-p", str(SSH_PORT),
                f"{user}@{host}",
                remote_command_line(command, argv),
            ], timeout_s=timeout_s, home=tmp, agent=True)
        res["host"] = host
        return res
    finally:
        ssh_keys._wipe(tmp)


@contextlib.asynccontextmanager
async def _agent(home: Path, private_pem: str, *, lifetime_s: int):
    """#1216: an ssh-agent of this run's own, listening on `home/AGENT_SOCKET`, holding the key, which reaches it on
    a pipe (`ssh-add -`) and never on disk. Yields None when it holds the key, or why it doesn't.

    Its life is tied to this server's (#1318 review): it runs under a small `/bin/sh` that holds a pipe from this
    server on its stdin and ends the agent (SIGTERM, which removes its socket) when that pipe closes, which happens when
    the run ends, however it ends, and when this server dies, SIGKILL included (Quit; the kernel closes the pipe). The
    run's end also ends the shell's whole process group (SIGKILL after 2 s). `-t` drops the key after `lifetime_s`
    should both fail. Started with no seatbelt profile, as ssh-keygen was: it is Apple's binary, and it denies being
    traced (`PT_DENY_ATTACH`), so another process of this user can't read the key out of its memory by attaching to it.
    """
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "en_US.UTF-8"}
    keeper = ('"$0" -D -a "$1" -t "$2" & agent=$!; /bin/cat >/dev/null; kill "$agent" 2>/dev/null; wait "$agent"')
    try:
        proc = await asyncio.create_subprocess_exec(
            "/bin/sh", "-c", keeper, SSH_AGENT, AGENT_SOCKET, str(lifetime_s), cwd=str(home), env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True)
    except OSError as exc:
        yield f"could not start ssh-agent: {exc}"
        return
    add = None
    try:
        try:
            # It prints this line once its socket is listening (measured; -D: in the foreground, never forking).
            ready = await within(proc.stdout.readline(), timeout=AGENT_START_S)
        except TimeoutError:
            ready = b""
        if not ready.startswith(b"SSH_AUTH_SOCK="):
            yield "ssh-agent did not start"
            return
        add = await asyncio.create_subprocess_exec(
            SSH_ADD, "-q", "-", cwd=str(home), env={**env, "SSH_AUTH_SOCK": AGENT_SOCKET},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        pem = private_pem if private_pem.endswith("\n") else private_pem + "\n"
        try:
            _, err = await within(add.communicate(pem.encode("ascii")), timeout=AGENT_START_S)
        except TimeoutError:
            yield "ssh-add timed out"
            return
        if add.returncode != 0:
            yield f"ssh-add failed: {err.decode('utf-8', 'replace')[:200]}"
            return
        yield None
    finally:
        if proc.stdin is not None:
            proc.stdin.close()                              # first: the keeper ends the agent (SIGTERM: its socket goes)
        if add is not None and add.returncode is None:      # a time-out, or Stop while it waited (#1318 review)
            add.kill()
            await add.wait()
        if proc.returncode is None:
            with contextlib.suppress(TimeoutError):
                await within(proc.wait(), timeout=2)        # the keeper waits for the agent to end
        # Always, the keeper gone or not (#1318 delta review): a process of this user can SIGKILL the keeper, leaving
        # the agent and `cat` holding the key. Its group (start_new_session) still has them as members, so its id can't
        # have been given to another group; once they are gone this is a no-op.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(TimeoutError):
            await within(proc.wait(), timeout=2)
