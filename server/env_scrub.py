"""#1214: the secrets this server was given in its environment, taken off the environment block other processes read.

macOS lets any process of the same user read another's arguments and environment (`sysctl(KERN_PROCARGS2)`), and no
sandbox rule refuses it (measured on macOS 27.2: not a `sysctl-read` deny by name, prefix, regex or for every name, not
a `process-info` deny, not Arslan's own commands profile without its `sysctl-read` allow). So a command Arslan runs in
the sandbox could read `ARSLAN_SECRET_KEY` or `ARSLAN_API_TOKEN` off this server whenever they were given to it in its
environment (a source install, a dev server, a login session that sets them).

What another process reads is the block of strings the process was started with, not the C `environ` array: unsetting
a variable (`os.environ.pop`) or setting it again only moves pointers, and the bytes from the start stay readable. So
`scrub()` finds the variables in that block itself, on macOS by reading this process's own `KERN_PROCARGS2` and
finding where those strings are in memory (`_place`, which confirms the place by the arguments' and variables'
addresses before reading anything there but `argv[0]`), whatever was done to `os.environ` before it ran. Off
macOS it doesn't: there the pass over the current `environ` reaches only the strings still in that block, so a variable
unset or set again before the scrub stays readable (`/proc/<pid>/environ` on Linux). For each
variable whose name reads as a secret (`_SECRET`: by name, see there) it:
- overwrites the value's bytes in place, in that block and in the current `environ`, so another process reads `x…`;
- removes the name from the current `environ` (`unsetenv`, called directly), so a child started without an
  environment of its own inherits neither the value nor the name.
It runs as the server starts, before it starts any other process: first in the frozen entry, first in the lifespan.
Between the process's start and the scrub, another process of the user can still read the values.

Python's `os.environ`, a copy made at start, is left as it is: every later read in this process (settings, the secret
key's bootstrap, crypto) gets the value read at start. A child that runs server code and would need the secret key or
the API token doesn't get them that way either: `MARKER` names what was taken off, and `config` refuses to start such a
child (`refuse_if_scrubbed`) rather than let it run with no key or another one. C code in this process that reads one
of these names with `getenv` no longer finds it (`os.environ` still does); none in product code does. Never raises:
the two passes run apart, and a name it couldn't overwrite where other processes read it is logged once, by name (on
Linux, by reading `/proc/self/environ` back: a variable unset or set again before the scrub is found there).
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import sys
from pathlib import Path

#: A name that reads as a secret, by name only: one ending in a key, a token, a secret, a password, a credential, a
#: personal access token (`_PAT`), an auth value (`_AUTH`, npm's `_authToken`) or a cookie, after `_` or alone; one ending
#: in PASSWORD or PASSWD anywhere (`PGPASSWORD`); and `MYSQL_PWD`. Not a secret by this rule, though it may hold one: a
#: URL with a password in it (`DATABASE_URL`, a proxy address), or a name that says nothing of it (`MY_SERVICE_AUTHZ`,
#: the 1Password CLI's `OP_SESSION_<account>`).
_SECRET = re.compile(r"(?i)(?:(?:^|_)(?:API_?KEY|ACCESS_?KEY|SECRET_?KEY|PRIVATE_?KEY|KEY|TOKEN|AUTHTOKEN|SECRET|PAT|"
                     r"AUTH|COOKIE|CREDENTIALS?)|PASSWORD|PASSWD)$|^MYSQL_PWD$")
#: What was taken off, by name, for a child that runs server code (`refuse_if_scrubbed`).
MARKER = "ARSLAN_ENV_SCRUBBED"
#: What a child that runs server code would need from this server's environment.
NEEDED = ("ARSLAN_SECRET_KEY", "ARSLAN_API_TOKEN")

_done: list[str] | None = None


def secret_names(names) -> list[str]:
    return sorted({n for n in names if _SECRET.search(n) and n != MARKER})


def _procargs(libc, pid: int) -> bytes:
    libc.sysctl.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.c_size_t]
    mib = (ctypes.c_int * 3)(1, 49, pid)            # CTL_KERN, KERN_PROCARGS2
    size = ctypes.c_size_t(0)
    if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0:
        return b""
    buf = ctypes.create_string_buffer(size.value)
    if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        return b""
    return buf.raw[:size.value]


def _place(raw: bytes, argv: list[int], environ: list[int]) -> list[tuple[int, bytes]]:
    """Each string after the arguments in `raw` (this process's `KERN_PROCARGS2`: argc, the executable's path, padding,
    the arguments, its environment, then the system's own `key=value` strings), with its address in memory, placed by
    `argv` (the arguments' addresses, `_NSGetArgv`); none unless the placement is confirmed without reading memory
    beyond `argv[0]`'s own string:
    - `argv[0]`'s string there, read to its own NUL (never past a shorter one), reads as the block says;
    - every other argument's address is where the block puts it;
    - no address in `environ` (the current one) falls inside the block anywhere but at the start of one of its strings;
    - and one of those, an argument or a variable nothing has moved, confirms the placement beyond `argv[0]`'s content
      (an identical copy of it elsewhere would place everything wrong)."""
    if len(raw) < 8:
        return []
    argc = int.from_bytes(raw[:4], sys.byteorder)
    if argc < 1 or len(argv) < argc or not argv[0]:
        return []
    at = raw.index(b"\0", 4)                          # past the executable's path
    while at < len(raw) and raw[at] == 0:            # and its padding
        at += 1
    offsets, pos = [], at
    for _ in range(argc):
        offsets.append(pos)
        pos = raw.index(b"\0", pos) + 1
    found = []
    while pos < len(raw):
        if raw[pos] == 0:
            pos += 1
            continue
        end = raw.find(b"\0", pos)
        end = len(raw) if end < 0 else end
        found.append((pos, raw[pos:end]))
        pos = end + 1
    base = argv[0] - at                              # the address of offset 0, were raw in memory from there
    if ctypes.string_at(argv[0]) != raw[at:raw.index(b"\0", at)]:    # up to its own NUL: never past a shorter one
        return []
    if any(argv[i] != base + offsets[i] for i in range(1, argc)):
        return []
    starts = {base + o for o in offsets} | {base + o for o, _ in found}
    inside = [p for p in environ if base + 4 <= p < base + len(raw)]
    if any(p not in starts for p in inside):
        return []
    if argc == 1 and not inside:
        return []                                    # nothing beyond argv[0]'s content confirms where the block is
    return [(base + o, text) for o, text in found]


def _exec_strings(libc) -> list[tuple[int, bytes]]:
    """macOS: the block this process was started with, placed (`_place`); none when it can't be. The current
    environ's addresses help confirm the place, but pass 2 doesn't need pass 1's reading of them: if they can't be read,
    the arguments alone confirm it (with one argument, nothing does, and nothing is placed)."""
    if sys.platform != "darwin":
        return []
    raw = _procargs(libc, os.getpid())
    if len(raw) < 8:
        return []
    argc = int.from_bytes(raw[:4], sys.byteorder)
    libc._NSGetArgv.restype = ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
    pointers = libc._NSGetArgv().contents
    argv = [pointers[i] or 0 for i in range(argc)]
    try:
        environ = [address for address, _ in _current(libc)]
    except Exception:  # noqa: BLE001 — not needed: then only the arguments confirm the place (with one, nothing does)
        environ = []
    return _place(raw, argv, environ)


def _after_args(raw: bytes) -> bytes:
    """The strings after the arguments in a `KERN_PROCARGS2` block (the environment, then the system's own)."""
    argc = int.from_bytes(raw[:4], sys.byteorder)
    pos = raw.index(b"\0", 4)
    while pos < len(raw) and raw[pos] == 0:
        pos += 1
    for _ in range(argc):
        pos = raw.index(b"\0", pos) + 1
    return raw[pos:]


def _current(libc) -> list[tuple[int, bytes]]:
    """The current `environ`: each string's address and bytes."""
    environ = _environ(libc)
    slots = ctypes.cast(environ, ctypes.POINTER(ctypes.c_void_p))
    current, i = [], 0
    while environ[i]:
        current.append((slots[i], environ[i]))
        i += 1
    return current


def _environ(libc):
    """The C `environ` (char **): `_NSGetEnviron()` on macOS, the `environ` symbol elsewhere."""
    if sys.platform == "darwin":
        libc._NSGetEnviron.restype = ctypes.POINTER(ctypes.POINTER(ctypes.c_char_p))
        return libc._NSGetEnviron().contents
    return ctypes.POINTER(ctypes.c_char_p).in_dll(libc, "environ")


def _overwrite(entries, wanted: set[bytes]) -> set[bytes]:
    """In place: the value of each `NAME=VALUE` at its address whose name is wanted, if the bytes there are still it.
    The names whose value now reads as `x…` there (overwritten now, or already)."""
    done = set()
    for address, entry in entries:
        key, sep, value = entry.partition(b"=")
        if not (sep and value and key in wanted):
            continue
        now = ctypes.string_at(address, len(entry))
        if now == entry:
            ctypes.memset(address + len(key) + 1, ord("x"), len(value))
            now = ctypes.string_at(address, len(entry))
        if now == key + b"=" + b"x" * len(value):
            done.add(key)
    return done


def scrub() -> list[str]:
    """Take this process's secret-looking variables off its environment, as the module says; the names taken off.
    Once per process; never raises, whatever any step does (it runs first in the frozen entry and the lifespan, and a
    raise there would stop the server). Two passes, each on its own: the current `environ` (what a child inherits,
    and on every platform the strings still in the block from the start), then on macOS the block from the start
    itself; that block is then read back (`KERN_PROCARGS2` on macOS, `/proc/self/environ` on Linux), the last word on what
    is still there. A name counts as taken off only if it was in the environment and was removed, or its value from the
    start now reads `x…`; a name it couldn't vouch for is logged once (`_unsure`), never its value."""
    global _done
    if _done is not None:
        return _done
    _done = []
    try:
        _scrub(_done)
    except Exception:  # noqa: BLE001 — a step that raised: say what may be left
        try:
            _unsure([n for n in secret_names(os.environ) if n not in _done])
        except Exception:  # noqa: BLE001 — never raises, not even while saying what may be left
            pass
    return _done


def _scrub(done: list[str]) -> None:
    try:
        # The process's own symbols (dlopen(NULL)), libc's among them: no lookup. On Linux `find_library` runs
        # `ldconfig`, and its gcc fallback a temp file, both before the server's temp area exists (#1190).
        libc = ctypes.CDLL(None, use_errno=True)
    except Exception:  # noqa: BLE001 — no libc: say so, take nothing off
        _unsure(secret_names(os.environ))
        return
    started: list[tuple[int, bytes]] = []
    try:
        started = _exec_strings(libc)
    except Exception:  # noqa: BLE001 — the second pass then says so
        pass
    # On Linux, what another process reads (/proc/self/environ) also names what was unset before the scrub: the
    # read-back after pass 1 must look for those names too (the audit on 4233244c4).
    block = b""
    if sys.platform.startswith("linux"):
        try:
            block = Path("/proc/self/environ").read_bytes()
        except Exception:  # noqa: BLE001 — the read-back then says so
            pass
    # Names as the OS has them: one that isn't UTF-8 is a str with surrogates here (os.fsencode gives its bytes back).
    names = secret_names([*os.environ, *(os.fsdecode(e.partition(b"=")[0]) for _, e in started),
                          *(os.fsdecode(e.partition(b"=")[0]) for e in block.split(b"\0") if b"=" in e)])
    if not names:
        return
    wanted = {os.fsencode(n) for n in names}
    unsure: set[str] = set()
    removed: list[str] = []
    try:                                             # 1. the current environ, whatever the block from the start does
        current = _current(libc)
        present = {e.partition(b"=")[0] for _, e in current}
        _overwrite(current, wanted)
        libc.unsetenv.argtypes = [ctypes.c_char_p]
        libc.setenv.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        for name in names:                           # unsetenv succeeds on a name that isn't set: only what is
            if os.fsencode(name) in present and libc.unsetenv(os.fsencode(name)) == 0:
                removed.append(name)
        needed = [n for n in removed if n in NEEDED]   # never the names of the user's own secrets
        if needed:
            libc.setenv(MARKER.encode(), ",".join(needed).encode(), 1)
    except Exception:  # noqa: BLE001 — pass 1 failed: what it didn't remove is named below
        pass
    done.extend(removed)
    unsure.update(n for n in names if n not in removed and n in os.environ)
    if sys.platform.startswith("linux"):              # read back: what another process reads there (/proc)
        try:
            unsure.update(os.fsdecode(k) for k in _leftover(Path("/proc/self/environ").read_bytes(), wanted))
        except Exception:  # noqa: BLE001 — the read-back failed: every name is named
            unsure.update(names)
    if sys.platform == "darwin":                     # 2. the block from the start, what another process reads
        try:
            if not started:
                raise LookupError("the block from the start wasn't found or couldn't be placed")
            hit = _overwrite(started, wanted)
            there = {e.partition(b"=")[0] for _, e in started}
            # Read back what another process reads, the last word on what is still there.
            left = _leftover(_after_args(_procargs(libc, os.getpid())), wanted)
            unsure.update(n for n in names if os.fsencode(n) in there and (os.fsencode(n) not in hit or
                                                                             os.fsencode(n) in left))
            done.extend(n for n in names if n not in done and os.fsencode(n) in hit and os.fsencode(n) not in left)
        except Exception:  # noqa: BLE001 — pass 2 failed: every name is named
            unsure.update(names)
    if unsure:
        _unsure(sorted(unsure))


def _leftover(block: bytes, wanted: set[bytes]) -> set[bytes]:
    """The wanted names whose value in `block` (`NAME=VALUE` strings, NUL-separated) isn't all `x`."""
    left = set()
    for entry in block.split(b"\0"):
        key, sep, value = entry.partition(b"=")
        if sep and key in wanted and value.strip(b"x"):
            left.add(key)
    return left


def _unsure(names: list[str]) -> None:
    if names:
        logging.getLogger(__name__).warning(
            "Couldn't take %s off this process's environment where other processes of this user read it (#1214): "
            "they may stay readable there while the server runs",
            ", ".join(os.fsencode(n).decode("ascii", "backslashreplace") for n in names))


def inherited(drop=(), keep=()) -> dict[str, str]:
    """This process's environment for a child given one built from it (`os.environ`, which `scrub` leaves whole): less
    `drop`, and less every name that reads as a secret (`_SECRET`, whether or not `scrub` could take it off), but for
    `keep`, a secret the child is started for (gh's own token)."""
    off = (set(secret_names(os.environ)) | set(_done or ())) - set(keep)
    return {k: v for k, v in os.environ.items() if k not in off and k not in drop}


def refuse_if_scrubbed(name: str) -> None:
    """For server code starting in a child of a scrubbed server: `name` (one of NEEDED) was taken off the parent's
    environment, so it can't be had from there. Raise rather than run with no key, or with the key file's (another)
    key: a wrong secret key would leave the stored provider keys unreadable, or write new ones under it."""
    if not os.environ.get(name) and name in (os.environ.get(MARKER) or "").split(","):
        raise RuntimeError(f"{name} was given to the parent server in its environment, which isn't passed on to a "
                           f"child: give it to this process by file ({name}_FILE) or in its own environment")
