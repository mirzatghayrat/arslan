"""#1216: Arslan's decrypted SSH private key is never written to disk.

Before: `ssh_keys.materialize()` wrote it to `<temp>/arslan-ssh-*/id_ed25519` for the whole of each `ssh_run`, and key
generation ran `ssh-keygen -f` into `<temp>/arslan-keygen-*`. Now the key is generated in memory, and for a run it is
handed on a pipe to an `ssh-agent` of that run's own (`ssh-add -`), whose socket sits in the run's folder in the server's
temp area, which every profile closes (#1190); `ssh` reaches it through `IdentityAgent`. `ssh -i /dev/fd/N` was measured
and doesn't work: ssh closes every inherited descriptor above 2 at start ("Bad file descriptor").

What tells the designs apart: a watcher scans the server's temp area for key bytes the whole time a real `ssh_run` (a
local sshd on a high port, real seatbelt) is connected, and key generation is run with the temp folder made unusable.
A command of another conversation, even one let out of the sandbox (the outside floor, the weakest profile Arslan
writes), can't use the run's agent; the same command reaches an agent in its own working folder, and a process with no
profile reaches the run's agent (CONTROLS).
"""
from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from server.services import (command_sandbox, execution_context, run_temp, server_temp, ssh_exec, ssh_keys,
                             terminal_exec)
from tests.server.conftest import SOON_S

#: Assembled, not written out: the repo's gitleaks scan fires on the header alone (see test_ssh_keys.py).
KEY_MARK = ("PRIVATE" + " KEY").encode()
#: The run's agent socket's name (`ssh_exec.AGENT_SOCKET`), spelled out so the test runs against main's code too.
SOCKET = "agent"
MAC = pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and the system ssh are macOS's here")


# ── generation ────────────────────────────────────────────────────────────────


async def test_generation_needs_no_temp_folder_and_makes_a_usable_ed25519_key(monkeypatch):
    """origin/main: `_generate` ran ssh-keygen into a folder from `tempfile.mkdtemp` and read the key back from disk."""
    def no_disk(*a, **k):
        raise AssertionError("key generation touched the temp folder")
    monkeypatch.setattr(tempfile, "mkdtemp", no_disk)
    monkeypatch.setattr(tempfile, "mkstemp", no_disk)
    private, public = await ssh_keys._generate()
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = serialization.load_ssh_private_key(private.encode(), password=None)
    assert isinstance(key, Ed25519PrivateKey)
    derived = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    assert public == f"{derived.decode()} {ssh_keys.KEY_COMMENT}"
    assert KEY_MARK in private.encode()


def test_the_module_no_longer_offers_to_write_the_key_to_disk():
    assert not hasattr(ssh_keys, "materialize")


# ── a real ssh_run, under real seatbelt, against a local sshd ─────────────────


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A scratch home, data folder and per-user temp folder, with the server's temp installed in it (as at start)."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    home, data, temp = (tmp_path / "h").resolve(), tmp_path / "data", (tmp_path / "T").resolve()
    for folder in (home, data, temp, home / "A"):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    run_temp._reset_for_tests()
    server_temp._reset_for_tests()
    area = server_temp.install()
    yield {"home": home, "temp": temp, "area": area, "a": home / "A"}
    server_temp._reset_for_tests()
    run_temp._reset_for_tests()


@pytest.fixture
def sshd(tmp_path):
    """A throwaway sshd for this user on 127.0.0.1 and a free high port, trusting one fresh Arslan-style identity."""
    # Literal paths, not ssh_exec's names: set back to main (no SSH_AGENT there), the run still reaches the watcher.
    for binary in ("/usr/sbin/sshd", "/usr/bin/ssh", "/usr/bin/ssh-agent", "/usr/bin/ssh-add", "/usr/bin/ssh-keygen"):
        if not Path(binary).exists():
            pytest.skip(f"no {binary}")
    where = tmp_path / "sshd"
    where.mkdir(mode=0o700)
    subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(where / "host")], check=True)
    private, public = asyncio.run(ssh_keys._generate())
    (where / "authorized_keys").write_text(public + "\n")
    port = _free_port()
    (where / "config").write_text(
        f"Port {port}\nListenAddress 127.0.0.1\nHostKey {where / 'host'}\n"
        f"AuthorizedKeysFile {where / 'authorized_keys'}\nUsePAM no\nStrictModes no\n"
        f"PasswordAuthentication no\nKbdInteractiveAuthentication no\nPidFile {where / 'pid'}\n")
    proc = subprocess.Popen(["/usr/sbin/sshd", "-D", "-e", "-f", str(where / "config")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            if proc.poll() is not None:
                pytest.skip(f"sshd didn't start: {proc.stderr.read().decode()[:200]}")
            time.sleep(0.05)
    else:
        proc.kill()
        pytest.skip("sshd didn't listen")
    host_line = (where / "host.pub").read_text().split()
    try:
        yield {"port": port, "private": private, "public": public,
               "known": f"[127.0.0.1]:{port} {host_line[0]} {host_line[1]}"}
    finally:
        proc.terminate()
        proc.wait(30)


def _key_files(root: Path) -> list[str]:
    """Every regular file under `root` holding private-key bytes."""
    found = []
    for top, _, files in os.walk(root):
        for name in files:
            path = os.path.join(top, name)
            try:
                with open(path, "rb") as fh:
                    if KEY_MARK in fh.read():
                        found.append(path)
            except OSError:
                pass
    return found


@pytest.mark.macos
@MAC
async def test_a_real_ssh_run_never_puts_the_key_on_disk_and_another_command_can_t_use_its_agent(box, sshd,
                                                                                                 monkeypatch):
    monkeypatch.setattr(ssh_exec, "SSH_PORT", sshd["port"])
    user = os.environ.get("USER") or subprocess.run(["/usr/bin/id", "-un"], capture_output=True,
                                                    text=True).stdout.strip()
    seen: list[str] = []
    sockets: list[str] = []
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            seen.extend(_key_files(box["temp"]))
            for top, _, files in os.walk(box["area"]):
                sockets.extend(os.path.join(top, f) for f in files if f == SOCKET)
            time.sleep(0.01)
    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()

    async def other_conversation() -> tuple[str, str]:
        """While the run is connected: the run's agent from a process with no profile (CONTROL), then from another
        conversation's command under the outside floor."""
        for _ in range(300):
            if sockets:
                break
            await asyncio.sleep(0.01)
        if not sockets:                          # no agent at all (main: the key file instead); judged below
            return "", ""
        folder = os.path.dirname(sockets[0])
        env = {"PATH": "/usr/bin:/bin", "SSH_AUTH_SOCK": SOCKET}
        for _ in range(100):                     # the socket listens before `ssh-add -` has handed the key over
            outside = subprocess.run(["/usr/bin/ssh-add", "-L"], cwd=folder, env=env, capture_output=True, text=True)
            if outside.returncode == 0:
                break
            await asyncio.sleep(0.02)
        with execution_context.bind_run(9921):
            inside = await terminal_exec.run(f"cd '{folder}' && SSH_AUTH_SOCK={SOCKET} "
                                             f"/usr/bin/ssh-add -L; echo EXIT=$?", cwd=box["a"], sandbox=False,
                                             timeout_s=30)
        run_temp.finish(9921)
        return outside.stdout, inside["stdout"] + inside["stderr"]

    try:
        ssh_exec.stage("127.0.0.1", [sshd["known"]])
        run = asyncio.ensure_future(ssh_exec.run("127.0.0.1", user, "/bin/sh", ["-c", "sleep 2; echo REMOTE-1216"],
                                                 private_pem=sshd["private"], timeout_s=30))
        outside, inside = await other_conversation()
        result = await run
    finally:
        stop.set()
        watcher.join(5)
    assert result["ok"] and "REMOTE-1216" in result["stdout"], result               # the run really authenticated
    assert seen == [], seen                                                         # origin/main: arslan-ssh-*/id_ed25519
    assert sshd["public"].split()[1] in outside, outside                            # CONTROL: the agent held the key
    assert sshd["public"].split()[1] not in inside and "EXIT=0" not in inside, inside
    # CONTROL for the refusal: the same sandboxed command, same profile, reaches an agent in its own working folder.
    assert sshd["public"].split()[1] in await _sandboxed_agent_list(box, sshd["private"]), "control failed"
    assert not [p for p in box["area"].iterdir() if p.name.startswith("arslan-sshrun-")]   # wiped after


async def _sandboxed_agent_list(box, private_pem: str) -> str:
    """`ssh-add -L` from a command let out of the sandbox (the outside floor, `minimal_profile`, the weakest profile
    Arslan writes; inside the sandbox no command reaches any unix socket) against an agent in its own working folder."""
    folder = box["a"]
    async with ssh_exec._agent(folder, private_pem, lifetime_s=60) as failed:
        assert failed is None, failed
        with execution_context.bind_run(9922):
            out = await terminal_exec.run(f"SSH_AUTH_SOCK={ssh_exec.AGENT_SOCKET} /usr/bin/ssh-add -L; echo EXIT=$?",
                                          cwd=folder, sandbox=False, timeout_s=30)
        run_temp.finish(9922)
    return out["stdout"] + out["stderr"]


# ── the agent's life (#1318 max review P3) ────────────────────────────────────

_HOLD = """
import asyncio, sys
from pathlib import Path
from server.services import ssh_exec
async def main():
    async with ssh_exec._agent(Path(sys.argv[1]), sys.stdin.read(), lifetime_s=600) as failed:
        print("READY" if failed is None else failed, flush=True)
        await asyncio.sleep(600)
asyncio.run(main())
"""


@pytest.mark.macos
@MAC
def test_the_agent_ends_when_the_server_is_killed(tmp_path):
    """Quit SIGKILLs the server (lib.rs). Before: the `-D` agent was reparented to launchd and kept the key until `-t`
    ran out, then stayed running. Now the agent goes with the server: its socket is gone and it answers no one."""
    if not Path("/usr/bin/ssh-agent").exists():
        pytest.skip("no ssh-agent")
    private, _ = asyncio.run(ssh_keys._generate())
    folder = tmp_path / "run"
    folder.mkdir(mode=0o700)
    repo = Path(__file__).resolve().parents[2]
    server = subprocess.Popen([sys.executable, "-c", _HOLD, str(folder)], cwd=repo, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True,
                              env={**os.environ, "HOME": str(tmp_path), "ARSLAN_DATA_DIR": str(tmp_path / "data")})
    server.stdin.write(private)
    server.stdin.close()
    assert server.stdout.readline().strip() == "READY"
    env = {"PATH": "/usr/bin:/bin", "SSH_AUTH_SOCK": SOCKET}
    held = subprocess.run(["/usr/bin/ssh-add", "-L"], cwd=folder, env=env, capture_output=True, text=True)
    assert held.returncode == 0, held                                         # CONTROL: the agent holds the key
    server.kill()
    server.wait(30)
    deadline = time.monotonic() + SOON_S
    while time.monotonic() < deadline and (folder / SOCKET).exists():
        time.sleep(0.05)
    after = subprocess.run(["/usr/bin/ssh-add", "-L"], cwd=folder, env=env, capture_output=True, text=True)
    try:
        assert not (folder / SOCKET).exists() and after.returncode != 0, after
    finally:
        # Nothing left behind, whatever the result: this row's agent, by the lifetime only it uses.
        subprocess.run(["/usr/bin/pkill", "-f", "ssh-agent -D -a agent -t 600"], capture_output=True)


@pytest.mark.macos
@MAC
async def test_stop_during_ssh_add_ends_ssh_add(tmp_path, monkeypatch):
    """Stop (the task cancelled) while `ssh-add -` waits: before, the ssh-add process was left running."""
    if not Path("/usr/bin/ssh-agent").exists():
        pytest.skip("no ssh-agent")
    pidfile = tmp_path / "pid"
    slow = tmp_path / "slow-ssh-add"
    slow.write_text(f"#!/bin/sh\necho $$ > '{pidfile}'\nexec /bin/sleep 30\n")
    slow.chmod(0o755)
    monkeypatch.setattr(ssh_exec, "SSH_ADD", str(slow))
    folder = tmp_path / "run"
    folder.mkdir(mode=0o700)

    async def hold():
        async with ssh_exec._agent(folder, "unused", lifetime_s=60):
            pass
    task = asyncio.ensure_future(hold())
    for _ in range(200):
        if pidfile.exists() and pidfile.read_text().strip():
            break
        await asyncio.sleep(0.02)
    pid = int(pidfile.read_text())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.2)
    try:
        os.kill(pid, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    if alive:
        os.kill(pid, 9)
    assert not alive, "ssh-add outlived the Stop"


@pytest.mark.macos
@MAC
async def test_the_agent_ends_even_when_its_keeper_was_killed_first(tmp_path, monkeypatch):
    """#1318 delta review: a process of this user may SIGKILL the keeper shell. Its agent and `cat` live on, holding
    the key, so the run's end must end the keeper's whole group whether or not the keeper is still there."""
    if not Path("/usr/bin/ssh-agent").exists():
        pytest.skip("no ssh-agent")
    private, _ = await ssh_keys._generate()
    folder = tmp_path / "run"
    folder.mkdir(mode=0o700)
    started = []
    real = asyncio.create_subprocess_exec

    async def watch(*args, **kwargs):
        proc = await real(*args, **kwargs)
        started.append(proc)
        return proc
    monkeypatch.setattr(ssh_exec.asyncio, "create_subprocess_exec", watch)
    env = {"PATH": "/usr/bin:/bin", "SSH_AUTH_SOCK": SOCKET}
    try:
        async with ssh_exec._agent(folder, private, lifetime_s=600) as failed:
            assert failed is None
            keeper = started[0]
            os.kill(keeper.pid, 9)                              # the outside process
            for _ in range(200):                                # its exit is seen; its pipes stay open (the agent)
                if keeper.returncode is not None:
                    break
                await asyncio.sleep(0.02)
            assert keeper.returncode is not None
            held = subprocess.run(["/usr/bin/ssh-add", "-L"], cwd=folder, env=env, capture_output=True, text=True)
            assert held.returncode == 0, held                   # CONTROL: the agent outlived its keeper
        deadline = time.monotonic() + SOON_S
        after = None
        while time.monotonic() < deadline:
            after = subprocess.run(["/usr/bin/ssh-add", "-L"], cwd=folder, env=env, capture_output=True, text=True)
            if after.returncode != 0:
                break
            await asyncio.sleep(0.05)
        assert after.returncode != 0, after
    finally:
        subprocess.run(["/usr/bin/pkill", "-f", "ssh-agent -D -a agent -t 600"], capture_output=True)
