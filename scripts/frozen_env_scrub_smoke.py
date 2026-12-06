"""#1214: the frozen sidecar takes the secrets it was given in its environment off the block other processes read.

    python scripts/frozen_env_scrub_smoke.py <candidate build>/dist/arslan-server/arslan-server

The sidecar starts in a disposable home folder (`frozen_sidecar_smoke.start`) with a synthetic secret key, a synthetic
access token and a synthetic user's key in its environment, as a login session that exports them would give it. The
frozen entry itself drops the access token (`_sanitize_env`), which only unlinks its pointer: its bytes from the start
must read as `x…` too (the audit's row on #1217). Once it serves (its API
answers with the token it minted, so it runs with the key it was given), this process reads the sidecar's environment
the way any process of the user can (`sysctl(KERN_PROCARGS2)`; a sandboxed command reads the same bytes,
tests/server/sbx/test_procargs_token_1214.py). Each value must read as `x…`. Only loopback; nothing is printed but the
outcome, never a value.

The controls: a sidecar frozen without the scrub (main before #1214), and one whose scrub ran after the entry dropped
the token and took its names from `os.environ` (#1217 at 3393a5df1): the smoke fails on both, with "readable".
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frozen_sidecar_smoke import start, stop  # noqa: E402

#: Synthetic, low-entropy: never a token's shape.
SECRET, TOKEN, USERS = "k" * 40, "t" * 40, "u" * 40


def environment_of(pid: int) -> dict[str, str]:
    libc = ctypes.CDLL(None, use_errno=True)
    buf = ctypes.create_string_buffer(1 << 20)
    size = ctypes.c_size_t(1 << 20)
    mib = (ctypes.c_int * 3)(1, 49, pid)
    if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        raise RuntimeError(f"KERN_PROCARGS2 refused: errno {ctypes.get_errno()}")
    raw = buf.raw[:size.value]
    argc = int.from_bytes(raw[:4], "little")
    strings = [s for s in raw[4:].split(b"\0") if s]
    return dict(s.decode(errors="replace").split("=", 1) for s in strings[1 + argc:] if b"=" in s)


def _descendants(pid: int) -> list[int]:
    found, todo = [], [pid]
    while todo:
        done = subprocess.run(["/usr/bin/pgrep", "-P", str(todo.pop())], capture_output=True, text=True)
        children = [int(c) for c in done.stdout.split()]
        found += children
        todo += children
    return found


def _listens(pid: int) -> bool:
    done = subprocess.run(["/usr/sbin/lsof", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-Fn"],
                          capture_output=True, text=True)
    return "n" in done.stdout


def main() -> None:
    binary = Path(sys.argv[1]).resolve()
    temp = Path(tempfile.gettempdir()).resolve()
    assert binary.is_relative_to(temp) and any(part.startswith(("arslan-candidate-build.", "arslan-native-candidate."))
                                               for part in binary.parts)
    assert binary.name == "arslan-server" and binary.is_file()
    with tempfile.TemporaryDirectory(prefix="arslan-frozen-scrub-") as folder:
        process, client, _token = start(binary, Path(folder), secret=SECRET, extra={"ARSLAN_API_TOKEN": TOKEN,
                                                                                        "MY_SERVICE_API_KEY": USERS})
        try:
            # The pid started is the one serving (no bootloader child does it in its place), and it and every
            # process under it read `x…` or nothing for each value.
            if not _listens(process.pid):
                raise SystemExit("FAIL: the process started isn't the one listening")
            for pid in [process.pid, *_descendants(process.pid)]:
                seen = environment_of(pid)
                for name, value in (("ARSLAN_SECRET_KEY", SECRET), ("ARSLAN_API_TOKEN", TOKEN),
                                    ("MY_SERVICE_API_KEY", USERS)):
                    if seen.get(name, "x" * len(value)) != "x" * len(value) or value in seen.values():
                        raise SystemExit(f"FAIL: {name} is readable in the frozen sidecar's environment (pid "
                                         f"{'started' if pid == process.pid else 'under it'})")
            assert client.get("/api/v1/settings").status_code == 200
        finally:
            client.close()
            stop(process)
    print("OK: the frozen sidecar's secrets read as x… from another process, and it serves")


if __name__ == "__main__":
    main()
