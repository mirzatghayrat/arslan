"""Writing seatbelt profiles: the one place Arslan turns paths and permissions into SBPL (SBX-1, v0.1.64).

The profiles Arslan starts processes under are written with this module: commands in and out of
the sandbox (`command_sandbox.commands_profile`, `minimal_profile`), `run_python` and the artifact checks
(`code_sandbox.computation_profile`), installed MCP servers (`capability_sandbox.profile`) and
`ssh_run` (`ssh_exec.ssh_profile`). Each of those keeps its own rules; SBX-1 moved how they are
written here without changing a byte of what they produce, and SBX-1b changed how a path is spelt
(below). SBX-2 adds the default-deny base that SBX-3 and SBX-4 move them onto
(docs/plans/0164/SBX-sandbox.md). `command_sandbox.available()` starts the real commands profile since SBX-3, and
`code_sandbox._SEATBELT_PROFILE` is gone (SBX-4).

What every profile relies on:

- Rule order matters for path and TCP rules alike (deny after allow), but for TCP port denies
  it is not enough: survival also depends on the exact set of TCP allows, not only on `*:*`.
  Proxy and port-22 are measured to hold on macOS 26.6.2 only with their allow pairs as built
  below. See #574, comment 6543830944. Compile checks complement real-kernel checks.
- Rules match real paths, so callers resolve every path before it goes in (`real`).
- A path is written as an SBPL string (`sbpl_string`): its own UTF-8, with `\\` and `"` escaped, so a
  folder name cannot add rules, and control characters as `\\xHH`. sandbox-exec decodes those but
  not `\\uXXXX`, which is how `json.dumps` wrote every non-ASCII character until SBX-1b: a rule on a
  CJK- or accent-named path then landed on a path that does not exist, so a deny on such a folder
  missed and an allow on one refused (②Main's review of #471; measured on macOS 26.6.2). Unicode
  normalization does not matter: a rule written in NFC matches a folder stored in NFD, and the other
  way round (measured).
- A rule without a filter matches everything: `(allow file-read*)` opens every file. So `allow_paths`
  leaves the rule out when its list is empty, instead of writing it bare. A deny is written as the
  profile asks: over no paths it denies everything, which fails closed.
"""
from __future__ import annotations

import errno
import os
import re
from collections.abc import Callable, Iterable
from enum import Enum
from pathlib import Path

from server.services import root_pin


def real(path) -> Path:
    """`path` with `~` expanded and every link resolved: what seatbelt compares against. SBX-9: a root pinned for the
    profile being built (`root_pin.pinned`) is its real path already and is never resolved again."""
    text = os.path.expanduser(str(path))
    if root_pin.is_pinned(text):
        return Path(text)
    return Path(os.path.realpath(text))


#: macOS's other name for the disk the user's folders are on: `/System/Volumes/Data/Users` is `/Users`.
_DATA_DISK = "/System/Volumes/Data/"
_TOP = Path("/")


def reported(path) -> Path:
    """`path` as the kernel reports it to seatbelt: never through `_DATA_DISK`, which `realpath` keeps when a link, a
    setting or a typed path has it, so a rule spelled that way matches nothing. Dropped only when the path without it is
    the same place, by device and inode of the deepest part of it that exists (a link by itself). Every other path is
    returned as it is. `subpath`, `literal` and `beside` write each rule so."""
    text = str(path)
    if text[:len(_DATA_DISK)].casefold() != _DATA_DISK.casefold():
        return path
    disk, names = Path(text[:len(_DATA_DISK)]), Path(text[len(_DATA_DISK):]).parts
    for n in range(len(names), 0, -1):
        try:
            there = os.lstat(disk.joinpath(*names[:n]))
        except (OSError, ValueError):
            continue                    # not there, or not to be told: the folder above it
        try:
            same = os.path.samestat(there, os.lstat(_TOP.joinpath(*names[:n])))
        except (OSError, ValueError):
            same = False
        return _TOP.joinpath(*names) if same else path
    return path


#: The characters `sbpl_string` changes. A text with none of them is returned as is, quoted: the same output, without
#: the loop (HR-1 #813 review 11: a profile with thousands of held paths spent most of its build time here).
_SBPL_SPECIAL = re.compile('[\\\\"\\x00-\\x1f\\x7f]')


def sbpl_string(text: str) -> str:
    """`text` as an SBPL string literal: its own characters, `\\` and `"` escaped, control characters
    (below U+0020, and U+007F) as `\\xHH`. For printable ASCII this is exactly what `json.dumps` wrote."""
    if _SBPL_SPECIAL.search(text) is None:
        return '"' + text + '"'
    out = []
    for ch in text:
        if ch in ('\\', '"'):
            out.append("\\" + ch)
        elif ch < " " or ch == "\x7f":
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def subpath(path) -> str:
    """The path and everything under it."""
    return f"(subpath {sbpl_string(str(reported(path)))})"


def literal(path) -> str:
    """Exactly this path."""
    return f"(literal {sbpl_string(str(reported(path)))})"


def path_of(rule: str) -> tuple[str, bool] | None:
    """The path of a `literal` or a `subpath` as written above, and whether the rule covers what is below it too; None
    for any other rule."""
    found = re.fullmatch(r'\((literal|subpath) "(.*)"\)', rule, re.DOTALL)
    if found is None:
        return None
    text = re.sub(r"\\(x[0-9a-f]{2}|.)", lambda one: chr(int(one[1][1:], 16)) if len(one[1]) == 3 else one[1], found[2])
    return text, found[1] == "subpath"


def file_or_folder(path: Path) -> str:
    """`literal` for an existing file, `subpath` for a folder or a path that does not exist (yet)."""
    return literal(path) if path.is_file() else subpath(path)


def regex(pattern: str) -> str:
    """Paths matching `pattern`, which is one of Arslan's own constants, never a path from outside (an SBPL
    regex literal has no escape for `"`)."""
    if '"' in pattern:
        raise ValueError("an SBPL regex cannot hold a double quote")
    return f'(regex #"{pattern}")'


def any_case(text: str) -> str:
    """`text` for a `regex` in any letter case: most Macs' disks ignore case, and SBPL has no switch for it."""
    return "".join(f"[{c.upper()}{c}]" if c.islower() else "[.]" if c == "." else c for c in text)


def beside(folder: Path, names: str) -> str:
    """What is directly in `folder` (its real path) by a name that starts with the regex `names`, and everything in it,
    whether or not it is there yet. The folder goes in as a `subpath`, so nothing in its name is read as a pattern; the
    regex only counts how deep it is."""
    folder = reported(folder)
    return f"(require-all {subpath(folder)} {regex('^' + '/[^/]+' * (len(folder.parts) - 1) + '/' + names)})"


#: The links `links_on_the_way` follows before it stops (Linux's own limit; a loop ends here).
_MAX_LINKS = 40


def links_on_the_way(path) -> list[Path]:
    """Every link `path` is reached through, itself included: the folders above it, and what a link leads to when that
    is reached through links again. Each by its folder's real path and its own name, which is what seatbelt compares
    when a link itself is removed, renamed or replaced (measured on macOS 27.2). A missing or unreadable part ends the
    walk, with what was found."""
    here, left = Path("/"), list(Path(os.getcwd(), os.path.expanduser(str(path))).parts[1:])
    found: list[Path] = []
    while left and len(found) < _MAX_LINKS:
        step = here.parent if left[0] == ".." else here / left[0]
        left = left[1:]
        try:
            target = Path(os.readlink(step))
        except OSError as exc:
            if exc.errno != errno.EINVAL:           # EINVAL: there, and no link
                break
            here = step
            continue
        found.append(reported(step))
        if target.is_absolute():
            here, left = Path("/"), [*target.parts[1:], *left]          # its root can be `//`
        else:
            left = [*target.parts, *left]
    return list(dict.fromkeys(found))


def remote_tcp(host: str, port: int) -> str:
    """An outbound TCP destination. The host must be `*` or `localhost`: sandbox-exec rejects an
    address (measured 2026-08-21, `ssh_exec`)."""
    return f"(remote tcp {sbpl_string(f'{host}:{port}')})"


class Profile:
    """Emit rules in the supplied order; source order is not an enforcement guarantee."""

    def __init__(self, default: str):
        self._lines = ["(version 1)", f"({default} default)"]

    def allow(self, operations: str, *filters: str) -> None:
        self._lines.append(_rule("allow", operations, filters))

    def deny(self, operations: str, *filters: str) -> None:
        self._lines.append(_rule("deny", operations, filters))

    def allow_paths(self, operations: str, paths: Iterable, kind: Callable[[Path], str] = subpath) -> None:
        """One allow rule over `paths`; none at all when there are none."""
        filters = [kind(path) for path in paths]
        if filters:
            self.allow(operations, *filters)

    def text(self) -> str:
        return "\n".join(self._lines) + "\n"


def _rule(verb: str, operations: str, filters: tuple[str, ...]) -> str:
    return "(" + " ".join((verb, operations, *filters)) + ")"


#: The tty devices the base opens (reads, data writes and ioctls), for presets that run a terminal. SBX-4a: one
#: definition, so computation and MCP, which run none, close exactly these after the base (#666 review, F2).
TTY_DEVICES = (literal("/dev/tty"), literal("/dev/ptmx"), '(regex #"^/dev/ttys[0-9]+$")')
#: v0.1.66: the old BSD pty pairs (/dev/ptyp0 … /dev/ttywf), readable by default; closed with the ptys.
BSD_PTYS = '(regex #"^/dev/(pty|tty)[p-w][0-9a-f]$")'


#: #1162: a disk's Trash, `.Trashes` at its root, wherever the disk is mounted (`/.Trashes`, `/Volumes/<disk>/.Trashes`,
#: or a mount point elsewhere): macOS keeps that name for a disk's Trash, so a folder of that name anywhere is closed.
_DISK_TRASHES = r"/\.[Tt][Rr][Aa][Ss][Hh][Ee][Ss](/|$)"
#: What a closed Trash refuses: reading, writing (renaming in or out, and linking out, included) and mapping as code.
#: #1168 review: `file-read-metadata` by name too, since the narrowed presets' explicit `(allow file-read-metadata)`
#: survives a wildcard deny (stat, readlink, listxattr and a folder's entry count were open there).
TRASH_OPERATIONS = "file-read* file-read-metadata file-write* file-map-executable"


def trash_filters(home: Path | None = None) -> list[str]:
    """#1162 (the user's option (a), 2026-12-04): every Trash a sandboxed process could reach. The home folder's
    `.Trash`, as spelt and by its real path, and every disk's `.Trashes` (`_DISK_TRASHES`). These are the only places
    `delete_to_trash.trash_folder` moves to: iCloud Drive is on the home folder's disk, so it gets `~/.Trash`.

    Measured on macOS 27 under seatbelt with a scratch home folder: a deny on `subpath ~/.Trash` refuses `.TRASH` and
    `.trash` too (the Mac's disk ignores case, and so does the match), a `/.vol/<dev>/<ino>` path, a symlink to it, a
    hard link out of it, and renaming it or an item in it; with no Trash there yet, making one in another case is
    refused as well. `.Trashes` is matched case by case in the pattern itself, so it doesn't rest on that."""
    spelt = (Path.home() if home is None else home) / ".Trash"
    return [*(subpath(p) for p in dict.fromkeys([spelt, real(spelt)])), regex(_DISK_TRASHES)]


def close_trash(rules: Profile) -> None:
    """Deny every Trash (`trash_filters`) to files, to running a program from it (#1168 review: an executable there
    ran, and a library injected into it read what it held), and to connecting to a socket left there. Each preset
    calls this last, after all its own allows, so no grant reopens a Trash; the base does too (`default_deny_profile`).
    """
    filters = trash_filters()
    rules.deny(TRASH_OPERATIONS, *filters)
    rules.deny("process-exec", *filters)
    rules.deny("network-outbound", *filters)


def private_roots() -> dict[str, Path]:
    """#1190: the roots in the per-user temp folder that every profile closes (`close_private`), by the name of the
    argument that reopens a profile's own area in each: the runs' root (`run_temp.root`), verify's root (#1188) and the
    server's own temp root (`run_temp.server_root`); PR 2: and the commands caches' root (`run_temp.cache_root`)."""
    from server.services import run_temp
    return {"own_run": real(run_temp.root()), "own_verify": real(run_temp.verify_root()),
            "own_server": real(run_temp.server_root()), "own_cache": real(run_temp.cache_root())}


def _own_areas(root: Path, owns: Iterable[Path | None]) -> list[Path]:
    """Each of `owns` that is strictly inside `root`, resolved. #1190 (fail closed): one that is the root, holds it, or
    is outside it reopens nothing; the root stays closed whole."""
    out = []
    for own in owns:
        if own is None:
            continue
        path = real(own)
        if root in path.parents and path not in out:
            out.append(path)
    return out


_CACHE_AREA = re.compile(r"[0-9a-f]{16}(-run)?")       # a lasting area, or a run's own (`run_temp.run_cache`)


def _own_cache_area(root: Path, own: Path | None) -> list[Path]:
    """#1190 (PR 2): a command's cache area is reopened only by its own name, as given (`run_temp.cache_area`, never
    resolved): a 16-hex name directly in the root. A link at that name to another folder's area reopens nothing of it
    (seatbelt judges the resolved path, which stays closed); anything else reopens nothing."""
    if own is None or own.parent != root or not _CACHE_AREA.fullmatch(own.name):
        return []
    return [own]


def close_private(rules: Profile, *, own_run: Path | None = None, own_verify: Path | None = None,
                  own_server: Iterable[Path] = (), own_cache: Path | None = None) -> None:
    """#1190, #1188's `close_verify` for every root Arslan keeps in the per-user temp folder (`private_roots`): each is
    closed to reading, listing, writing, running a program from it and connecting to a socket in it, but for the
    profile's own area there, which is left as the rest of the profile has it:

    - `own_run`: a command's run folder (`run_temp.folder`), its TMPDIR, so the run's later commands and the processes
      it leaves still read and write it; another run's folder, and the root's listing, stay closed;
    - `own_verify`: a verify run's own area (`project_verify`);
    - `own_server`: a sandboxed helper's own scratch in the server's temp area (run_python, the artifact check, the git
      guard's view, ssh's folder and its agent's socket);
    - `own_cache` (PR 2): a command's commands cache, its work folder's area (`run_temp.cache_area`); another work
      folder's area, and the shared cache an earlier version left, stay closed.

    Each is named as a subpath whether or not it is there yet, so a process started before it is made is closed out of
    it too. A root's own metadata stays readable (a step on the way to an own area), its listing doesn't. An own area
    must be strictly inside its root, or it reopens nothing (`_own_areas`): a profile that can't name its own area gets
    none, never the root. A process may set flags and ACLs in its own area as anywhere it writes (#1190: refusing them
    broke `shutil.copy2` and `copytree`, which always call chflags); its cleanup clears them first, outside the sandbox
    (`project_verify._remove_tree`), so they can't make it fail. The base and each preset call this after all their allows, just before `close_trash` (the Trash stays the last
    rule), so no grant reopens a root; `test_private_temp_1190` walks every function that writes a profile."""
    owns = {"own_run": [own_run], "own_verify": [own_verify], "own_server": list(own_server),
            "own_cache": [own_cache]}
    for name, root in private_roots().items():
        areas = _own_cache_area(root, own_cache) if name == "own_cache" else _own_areas(root, owns[name])
        inside = f"(require-all {subpath(root)} (require-not {literal(root)})"
        inside += "".join(f" (require-not {subpath(area)})" for area in areas) + ")"
        rules.deny(TRASH_OPERATIONS, inside)
        rules.deny("file-read-data file-write* file-map-executable", literal(root))
        rules.deny("process-exec", inside)
        rules.deny("network-outbound", inside)


#: Where macOS mounts disks. A module name, so a test can stand a scratch folder in for it.
VOLUMES = Path("/Volumes")


def _disk_trashes(volumes: Path) -> list[Path]:
    """`<disk>/.Trashes` for each entry in `volumes`, by name only: the entries are read from `volumes` itself (a
    folder on the boot disk) and nothing on a mounted disk is looked at, so a disk that stalls (a slow USB disk being
    written to) can't stall the caller, which may be on the event loop. Before, `volumes.glob("*/.Trashes")` stat'ed
    each disk's `.Trashes` and `real` resolved it there: one stalled disk froze the whole server for minutes. So a
    disk with no Trash yet is listed too: a caller that refuses a folder for holding a listed path checks that the path
    is there (`project_verify._overlaps_protected`). An error other than "not there" or "not allowed" is raised, as
    `glob` raised it: the list would otherwise lose every disk's Trash without a word. An entry that is a link (`Macintosh HD` to
    `/`) is read as a link on the boot disk (its kind comes with the folder's entry, and `readlink` reads the link,
    not what it names), and the folder it names is listed too, spelt from the link's text, never resolved."""
    try:
        with os.scandir(volumes) as found:
            entries = sorted((entry.name, entry.is_symlink()) for entry in found)
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return []
    out = []
    for name, link in entries:
        out.append(volumes / name / ".Trashes")
        if link:
            try:
                target = os.readlink(volumes / name)
            except OSError:
                continue
            out.append(Path(os.path.normpath(os.path.join(volumes, target))) / ".Trashes")
    return out


def trash_paths(home: Path | None = None, *, volumes: Path | None = None) -> list[Path]:
    """#1168 review: the Trash folders, for server code that copies, lists or reports what it reads outside any
    profile (`project_verify`, `move_report`): the home folder's `.Trash` as spelt and resolved, the boot disk's
    `.Trashes`, and each disk mounted in `volumes` (`VOLUMES`), whether or not it has one yet, named without looking
    at the disk (`_disk_trashes`). `is_trash` also judges by name, for a disk mounted elsewhere."""
    spelt = (Path.home() if home is None else home) / ".Trash"
    boot = Path("/.Trashes")
    disks = _disk_trashes(VOLUMES if volumes is None else volumes)
    return list(dict.fromkeys([spelt, real(spelt), boot, real(boot), *disks]))


def unreachable_trash(path: Path) -> bool:
    """A listed `.Trashes` that isn't there, or that this process may not reach (a disk it can't search, a link loop).
    No path leads into one, and a path that names one is a Trash by name (`is_trash`), so a caller that compares by
    identity leaves it out, as the list itself did while it was read with `glob`. Any other error is False: the caller
    looks, and refuses what it can't check. Looks at the disk: never on the event loop."""
    if path.name != ".Trashes":
        return False
    try:
        os.stat(path)
    except OSError as exc:
        return isinstance(exc, (FileNotFoundError, NotADirectoryError, PermissionError)) or exc.errno == errno.ELOOP
    return False


def is_trash(path: Path) -> bool:
    """`path` (resolved by the caller) is a Trash or inside one: a `.Trashes` component, whatever its case, or the
    home folder's `.Trash` or a folder in it, by identity (so another spelling of the path counts too)."""
    if any(part.casefold() == ".trashes" for part in path.parts):
        return True
    try:
        home_trash = os.stat(real(Path.home() / ".Trash"))
    except OSError:
        return False
    for folder in (path, *path.parents):
        try:
            if os.path.samestat(os.stat(folder), home_trash):
                return True
        except OSError:
            continue
    return False


class NetworkMode(str, Enum):
    NONE = "none"
    PROXY = "proxy"
    PORT_22 = "port-22"


# Exact names only, justified by corpus rows or a measurement; never import a system profile.
SYSTEM_MACH_SERVICES = {
    "com.apple.FSEvents": tuple(NetworkMode),  # node-watch-none-default-deny
    # v0.1.66-beta.4 (measured on beta.3): confstr(_CS_DARWIN_USER_CACHE_DIR) asks dirhelper, so without it `getconf
    # DARWIN_USER_CACHE_DIR` fails with "Input/output error" and every xcrun/xcodebuild (the /usr/bin/python3 stub too)
    # prints a DVTDeveloperPaths warning, which reads like a real failure. Codex's seatbelt policy grants it for this
    # lookup (in its network policy); here in every mode, since it is no way out: it answers where the per-user folders
    # are (and makes them), and opens none of them, which stay as the profile has them (the cache C read-only, the
    # temp roots closed by `close_private`).
    "com.apple.bsd.dirhelper": tuple(NetworkMode),
    # v0.1.66-beta.4 (measured on beta.3): Apple's /usr/bin/curl and the Command Line Tools' or Xcode's python3 check
    # a server's certificate through this agent, so online every HTTPS fetch of theirs failed (curl: exit 60, "SSL
    # certificate problem"; Python: CERTIFICATE_VERIFY_FAILED). Granted online (proxy mode) only, where a certificate
    # is checked at all; Codex's network policy grants the certificate services (trustd, ocspd) whenever it is online.
    # trustd itself (Swift, URLSession, Go) stays behind the user's setting (SBX-6a, `command_sandbox._TRUST_SERVICE`).
    "com.apple.TrustEvaluationAgent": (NetworkMode.PROXY,),
}


def mach_services(network: NetworkMode) -> list[str]:
    """The filters of the system services a command may look up in this network mode (`SYSTEM_MACH_SERVICES`). The
    outside floor with the network off uses the same list (`command_sandbox._network_off`)."""
    return [f"(global-name {sbpl_string(name)})" for name, modes in SYSTEM_MACH_SERVICES.items() if network in modes]


def written_devices(*, terminals: bool = True) -> list[str]:
    """The devices a command may write: the null and zero devices, its terminal and its descriptors; `terminals` adds
    the ptys. Shared with the outside floor with the network off (`command_sandbox._network_off`)."""
    tty, ptmx, ttys = TTY_DEVICES
    return [literal("/dev/null"), literal("/dev/zero"), tty, *([ptmx] if terminals else []), literal("/dev/stdout"),
            literal("/dev/stderr"), subpath("/dev/fd"), *([ttys] if terminals else [])]


def default_deny_profile(
    writable: Iterable[Path] = (),
    protected: Iterable[Path] = (),
    *,
    readable: Iterable[Path] | None = None,
    closed: Iterable[Path] = (),
    network: NetworkMode = NetworkMode.NONE,
    proxy_port: int | None = None,
    denied_ports: Iterable[int] = (),
    ipc_prefix: str | None = None,
    terminals: bool = True,
    verify_own: Path | None = None,
    own_run: Path | None = None,
    own_server: Iterable[Path] = (),
    own_cache: Path | None = None,
    bind_closed: Iterable[int] | None = None,
) -> str:
    """SBX-2's candidate preset; no product entry point uses it yet.

    #1188, #1190: the roots in the per-user temp folder are closed (`close_private`), but for the profile's own areas
    there: `verify_own`, a verify run's; `own_run`, a command's run folder; `own_server`, a helper's scratch.

    ``readable=None`` permits broad reads; an explicit list narrows reads for
    computation callers. Closed and protected paths override every grant.
    A caller supplies a fresh, unguessable ``/arslan-<16 hex>-`` IPC namespace
    per run; omitting it permits no POSIX IPC. This is name isolation, not an
    ownership check. Do not give two runs the same prefix.

    Network grants are TCP only, and no mode grants a Unix socket;
    online modes allow outbound localhost connections. Proxy and port-22 exclude
    supplied Arslan listener ports.
    Port-22 also rejects excluding port 22: its non-localhost allow covers that port.
    Online modes may listen (#1266, v0.1.66-beta.3, the user's mainstream-first decision of 2026-12-12): a TCP or
    UDP bind, and connections in, on any local address, as sandbox-runtime's `allowLocalBinding` writes it
    (`(local ip "*:*")`). Seatbelt can't hold a bind to loopback: its `localhost` filter admits `0.0.0.0`, `::`
    and this Mac's LAN address too (measured on macOS 27.2.1), so a server a command starts may be reachable
    from the LAN. Outbound is unchanged: written by remote end, so a listener grants no way out. A Unix-socket
    bind stays refused (`ip` is no Unix socket). Offline denies binds as before, with every other network call.
    #1266 review: macOS lets a listener take a port another program holds (SO_REUSEADDR on a specific address over a
    wildcard holder; `::1` beside a holder on `127.0.0.1` only, which a client naming `localhost` tries first), so
    binds are refused, on every address and with any option, on the ports Arslan itself talks to there:
    `denied_ports` (its own and the system proxies'), the proxy's, and `bind_closed` (default: the loopback model
    endpoints it has seen, `arslan.llm.locality.local_ports`). Every other port stays open to a bind.

    ``terminals=False`` (B5, plan mode's read-only commands; v0.1.66, every
    sandboxed command): no terminal but the ptys it opens itself. `/dev/ttysN`
    and the BSD ptys are denied (reads included; their metadata stays
    readable, as `ls -l /dev` stats them), so a command can't read another
    open terminal's input, write escape sequences into it or set it. A pty it
    opens (`/dev/ptmx`) is its own: seatbelt grants the process that made it
    the `com.apple.sandbox.pty` extension for that pty only, and the allow
    requires it (Codex's base policy does the same). Measured: Python's `pty`
    and `expect` work; another terminal, and a pty another sandboxed command
    holds, stay closed; holding a pty of its own opens no other terminal; a
    pty number it held and closed, reused by another terminal, stays closed.
    A child of the process that opened the pty reaches it too (the extension
    is inherited across fork), as `expect` needs. This depends on Apple's
    undocumented extension both ways: a macOS that stopped granting it would
    fail closed (own ptys fail, as before), and one that granted it more
    widely would open with it, which the kernel cases on each macOS in CI
    would catch. It keeps its own output: `/dev/null`, `/dev/zero`,
    `/dev/tty`, `/dev/stdout`, `/dev/stderr` and `/dev/fd`. The generated-Python
    and MCP presets close the ptys after the base instead (#666).
    """
    network = NetworkMode(network)
    denied_ports = tuple(denied_ports)
    for port in (*denied_ports, *((proxy_port,) if proxy_port is not None else ())):
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("ports must be integers from 1 to 65535")
    if network == NetworkMode.PORT_22 and 22 in denied_ports:
        raise ValueError("port-22 cannot exclude port 22; use proxy or none")
    if network == NetworkMode.PROXY and proxy_port is None:
        raise ValueError("proxy mode requires a proxy port")
    if network != NetworkMode.PROXY and proxy_port is not None:
        raise ValueError("proxy port requires proxy mode")
    if ipc_prefix is not None and re.fullmatch(r"/arslan-[0-9a-f]{16}-", ipc_prefix) is None:
        raise ValueError("IPC prefix must be /arslan-<16 lowercase hex digits>-")

    rules = Profile("deny")
    rules.allow("process-exec process-fork")
    rules.allow("signal", "(target same-sandbox)")
    rules.allow("process-info*", "(target self)")
    rules.allow("sysctl-read")
    rules.allow("user-preference-read")
    if readable is None:
        rules.allow("file-read* file-map-executable")
    else:
        rules.allow("file-read-metadata")
        rules.allow_paths("file-read* file-map-executable", map(real, readable), file_or_folder)
    rules.allow_paths("file-write*", map(real, writable), file_or_folder)

    tty, ptmx, ttys = TTY_DEVICES
    rules.allow("file-read* file-write-data", *written_devices(terminals=terminals))
    if terminals:
        rules.allow("pseudo-tty")
    rules.allow("file-ioctl", *(TTY_DEVICES if terminals else (tty,)))
    if ipc_prefix is not None:
        rules.allow("ipc-posix-shm* ipc-posix-sem*",
                    f"(ipc-posix-name-prefix {sbpl_string(ipc_prefix)})")
    for service in mach_services(network):
        rules.allow("mach-lookup", service)
    if network != NetworkMode.NONE:
        # v0.1.66 (the user's decision on #1104, 2026-12-04): every command, one Arslan can't read included, reaches
        # loopback minus `denied_ports`, so a script can test a local service. A local proxy this Mac doesn't announce
        # is reachable too (#1111, in SECURITY.md).
        rules.allow("network-outbound", '(remote tcp "localhost:*")')
        if network == NetworkMode.PROXY:
            # Load-bearing with localhost:*: removing this can drop TCP denies.
            # https://github.com/mirzatghayrat/arslan/pull/570#issuecomment-6538778801
            rules.allow("network-outbound", remote_tcp("localhost", proxy_port))
        elif network == NetworkMode.PORT_22:
            # Load-bearing with localhost:*: removing this can drop TCP denies.
            # https://github.com/mirzatghayrat/arslan/pull/570#issuecomment-6538778801
            rules.allow("network-outbound", remote_tcp("*", 22))
        for port in sorted(set(denied_ports)):
            rules.deny("network-outbound", remote_tcp("localhost", port))
    if network == NetworkMode.NONE:
        rules.deny("network-bind network-inbound")
    else:
        # #1266: listening, as sandbox-runtime (after its PR #316) writes it. `*:*` rather than `localhost:*`: the two
        # admit the same binds here (wildcard and LAN binds included, measured), and `*:*` also matches an IPv4-mapped
        # bind on a dual-stack socket. It is a local operation, so it adds no destination to the outbound rules above.
        rules.allow("network-bind network-inbound", '(local ip "*:*")')
        if bind_closed is None:
            from arslan.llm.locality import local_ports
            bind_closed = local_ports()
        closed_ports = {*denied_ports, *((proxy_port,) if proxy_port is not None else ()), *bind_closed}
        for port in sorted(closed_ports):
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise ValueError("ports must be integers from 1 to 65535")
            # #1266 review: the deny comes after the allow, so it wins (measured: refused on 127.0.0.1, ::1, 0.0.0.0
            # and ::, with SO_REUSEADDR too, while another port still binds).
            rules.deny("network-bind", f'(local ip "*:{port}")')
    # Explicit denials document boundaries that must survive future additions.
    rules.deny("appleevent-send")
    rules.deny("user-preference-write")
    if not terminals:
        # Reads are broad (`readable=None`), so the ptys are closed to reads too, not only left out. The exact
        # operations are named as well: a wildcard deny doesn't override an explicit allow of `file-write-data` (#666,
        # measured again for v0.1.66), so a later allow of one can't reopen another terminal.
        ops = "file-read* file-read-data file-write* file-write-data file-ioctl"
        rules.deny(ops, ttys, BSD_PTYS)
        rules.allow("file-read-metadata", ttys, BSD_PTYS)        # stat only: no content, no settings
        # v0.1.66: the ptys it opens itself (the extension seatbelt grants their creator), never another's.
        rules.allow("pseudo-tty")
        rules.allow(ops, ptmx)
        rules.allow(ops, f'(require-all {ttys} (extension "com.apple.sandbox.pty"))')
    if network == NetworkMode.NONE:
        rules.deny("network*")
    for paths in (closed, protected):
        filters = [file_or_folder(real(p)) for p in paths]
        if filters:
            rules.deny("file-read* file-write* file-map-executable", *filters)
            rules.deny("network-outbound", *filters)
    # #1188, #1190: the per-user temp folder's roots, whatever is writable or readable above
    close_private(rules, own_run=own_run, own_verify=verify_own, own_server=own_server, own_cache=own_cache)
    close_trash(rules)                  # #1162: every Trash, whatever is writable or readable above
    return rules.text()
