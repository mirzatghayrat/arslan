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

#: Assembled, not written out: the repo's gitleaks scan fires on the header alone (see test_ssh_keys.py).
KEY_MARK = ("PRIVATE" + " KEY").encode()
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
    for binary in ("/usr/sbin/sshd", ssh_exec.SSH, ssh_exec.SSH_AGENT, ssh_exec.SSH_ADD, ssh_exec.SSH_KEYGEN):
        if not Path(binary).exists():
            pytest.skip(f"no {binary}")
    where = tmp_path / "sshd"
    where.mkdir(mode=0o700)
    subprocess.run([ssh_exec.SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-f", str(where / "host")], check=True)
    private, public = asyncio.run(ssh_keys._generate())
    (where / "authorized_keys").write_text(public + "\n")
    port = _free_port()
    (where / "config").write_text(
        f"Port {port}\nListenAddress 127.0.0.1\nHostKey {where / 'host'}\n"
        f"AuthorizedKeysFile {where / 'authorized_keys'}\nUsePAM no\nStrictModes no\n"
        f"PasswordAuthentication no\nKbdInteractiveAuthentication no\nPidFile {where / 'pid'}\n")
    proc = subprocess.Popen(["/usr/sbin/sshd", "-D", "-e", "-f", str(where / "config")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 5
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
        proc.wait(5)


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
                sockets.extend(os.path.join(top, f) for f in files if f == ssh_exec.AGENT_SOCKET)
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
        assert sockets, "the run's agent socket never appeared"
        folder = os.path.dirname(sockets[0])
        env = {"PATH": "/usr/bin:/bin", "SSH_AUTH_SOCK": ssh_exec.AGENT_SOCKET}
        for _ in range(100):                     # the socket listens before `ssh-add -` has handed the key over
            outside = subprocess.run([ssh_exec.SSH_ADD, "-L"], cwd=folder, env=env, capture_output=True, text=True)
            if outside.returncode == 0:
                break
            await asyncio.sleep(0.02)
        with execution_context.bind_run(9921):
            inside = await terminal_exec.run(f"cd '{folder}' && SSH_AUTH_SOCK={ssh_exec.AGENT_SOCKET} "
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
    assert sshd["public"].split()[1] in outside, outside                            # CONTROL: the agent held the key
    assert sshd["public"].split()[1] not in inside and "EXIT=0" not in inside, inside
    # CONTROL for the refusal: the same sandboxed command, same profile, reaches an agent in its own working folder.
    assert sshd["public"].split()[1] in await _sandboxed_agent_list(box, sshd["private"]), "control failed"
    assert seen == [], seen                                                         # origin/main: arslan-ssh-*/id_ed25519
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
