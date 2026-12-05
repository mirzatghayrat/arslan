"""#1214: the secrets this server was given in its environment, taken off the environment block other processes read.

macOS lets any process of the same user read another's arguments and environment (`sysctl(KERN_PROCARGS2)`), and no
sandbox rule refuses it (measured on macOS 27.2: not a `sysctl-read` deny by name, prefix, regex or for every name, not
a `process-info` deny, not Arslan's own commands profile without its `sysctl-read` allow). So a command Arslan runs in
the sandbox could read `ARSLAN_SECRET_KEY` or `ARSLAN_API_TOKEN` off this server whenever they were given to it in its
environment (a source install, a dev server, a login session that sets them).

`scrub()` runs as the server starts, before it starts any other process. For each variable whose name reads as a
secret (`_SECRET`: it ends in one, so `…_KEY_FILE` or `…_TOKEN_URL`, where one is, doesn't) it:
- overwrites the value's bytes in place, in the C environment block that `KERN_PROCARGS2` copies, so another process
  reads `x…` there;
- removes the name from that block (`unsetenv`, called directly), so a child started without an environment of its
  own inherits neither the value nor the name.

Python's `os.environ`, a copy made at start, is left as it is: every later read in this process (settings, the secret
key's bootstrap, crypto) gets the value read at start. A child that runs server code and would need the secret key or
the API token doesn't get them that way either: `MARKER` names what was taken off, and `config` refuses to start such a
child (`refuse_if_scrubbed`) rather than let it run with no key or another one. Never raises: a block it can't reach
is left as it was.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import sys

#: A name that reads as a secret: a key, a token, a secret, a password, a credential.
_SECRET = re.compile(r"(?i)(?:^|_)(?:API_?KEY|ACCESS_?KEY|SECRET_?KEY|PRIVATE_?KEY|KEY|TOKEN|SECRET|PASSWORD|PASSWD|"
                     r"CREDENTIALS?)$")
#: What was taken off, by name, for a child that runs server code (`refuse_if_scrubbed`).
MARKER = "ARSLAN_ENV_SCRUBBED"
#: What a child that runs server code would need from this server's environment.
NEEDED = ("ARSLAN_SECRET_KEY", "ARSLAN_API_TOKEN")

_done: list[str] | None = None


def secret_names(names) -> list[str]:
    return sorted(n for n in names if _SECRET.search(n) and n != MARKER)


def _environ(libc):
    """The C `environ` (char **): `_NSGetEnviron()` on macOS, the `environ` symbol elsewhere."""
    if sys.platform == "darwin":
        libc._NSGetEnviron.restype = ctypes.POINTER(ctypes.POINTER(ctypes.c_char_p))
        return libc._NSGetEnviron().contents
    return ctypes.POINTER(ctypes.c_char_p).in_dll(libc, "environ")


def scrub() -> list[str]:
    """Take this process's secret-looking variables off its environment block, as the module says; the names taken
    off. Once per process; never raises."""
    global _done
    if _done is not None:
        return _done
    names = secret_names(os.environ)
    _done = []
    if not names:
        return _done
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c") or None, use_errno=True)
        environ = _environ(libc)
        slots = ctypes.cast(environ, ctypes.POINTER(ctypes.c_void_p))
        wanted = {n.encode(): n for n in names}
        i = 0
        while environ[i]:
            entry = environ[i]
            key = entry.split(b"=", 1)[0]
            if key in wanted:
                start, length = len(key) + 1, len(entry) - len(key) - 1
                if length > 0:
                    ctypes.memset(slots[i] + start, ord("x"), length)
            i += 1
        libc.unsetenv.argtypes = [ctypes.c_char_p]
        libc.setenv.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        for name in names:
            if libc.unsetenv(name.encode()) == 0:
                _done.append(name)
        needed = [n for n in _done if n in NEEDED]      # never the names of the user's own secrets
        if needed:
            libc.setenv(MARKER.encode(), ",".join(needed).encode(), 1)
    except Exception:  # noqa: BLE001 — never stops the server: what couldn't be reached stays as it was
        pass
    return _done


def inherited(drop=(), keep=()) -> dict[str, str]:
    """This process's environment for a child given one built from it (`os.environ`, which `scrub` leaves whole): less
    `drop`, and less what `scrub` took off, but for `keep`, a secret the child is started for (gh's own token)."""
    off = set(_done or ()) - set(keep)
    return {k: v for k, v in os.environ.items() if k not in off and k not in drop}


def refuse_if_scrubbed(name: str) -> None:
    """For server code starting in a child of a scrubbed server: `name` (one of NEEDED) was taken off the parent's
    environment, so it can't be had from there. Raise rather than run with no key, or with the key file's (another)
    key: a wrong secret key would leave the stored provider keys unreadable, or write new ones under it."""
    if not os.environ.get(name) and name in (os.environ.get(MARKER) or "").split(","):
        raise RuntimeError(f"{name} was given to the parent server in its environment, which isn't passed on to a "
                           f"child: give it to this process by file ({name}_FILE) or in its own environment")
