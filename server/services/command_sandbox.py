"""The sandbox run_command runs in (0.1.51 P3; SBX-3 v0.1.64).

macOS seatbelt. Since SBX-3 a command runs on SBX-2's default-deny base (`sandbox_profile.default_deny_profile`):
it may write only to the working folder, its run's temp, /tmp and /var/tmp (D3, v0.1.66-beta.4) and the tool caches; it reaches only the listed system
services, sockets and devices; online it may listen (#1266, as Claude Code; offline it can't); and it can neither read nor write
the user's credentials, other apps' data and Arslan's own data and keys. Reading elsewhere and running programs
stay open. Online, outbound TCP goes to any host with DNS until SBX-6's proxy (the user's D2); offline, no network.
The pre-SBX-3 allow-default text (`profile()`) and SBX-2's harness baseline built from it are gone (v0.1.64).

Seatbelt applies the LAST matching rule (measured 2026-10-03): the protected
paths come last, so they stay closed even inside a writable folder. It matches
real paths, so every path is resolved first, and written as an SBPL string so a
folder name cannot inject rules. The text is written with `sandbox_profile` (SBX-1).

A Unix socket is reached with connect(), which the file rule does not cover
(measured 2026-10-03: a sandboxed python3 connected to a 0600 socket inside a
protected folder). So every protected path is also closed to network-outbound,
which for a path means exactly that: connecting to a socket under it. 0.1.53's
Arslan Hands listens in such a folder.

0.1.59: while "Desktop, Documents, Downloads" is off in Settings, those folders are closed too
(`closed`), except the working folder and the project folders kept inside them (`reopen_*`).
Measured on this Mac (2026-10-10): a deny on a folder followed by an allow on a folder inside it
holds; the closed folder stays closed through /System/Volumes/Data/… and through a symlink; listing
its parent still shows its name. Before, the toggle closed only the file tools — a question from
the iPhone made Arslan scan the real ~/Downloads with ls/find/python while it was off.

Leaving the sandbox is per call (see tool_loop): the model asks with `outside_sandbox`, and the user clicks that
call's card, or under Full access the mode lets that one call out. Since v0.1.66-beta.4 (D2) no answer lets the
conversation's later commands out (`permissions._ONCE_ONLY`).
"""
from __future__ import annotations

import contextlib
import fnmatch
import functools
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import chain, repeat
from pathlib import Path

from server.mcp.spawn_env import path_so_far
from server.profile_paths import spelled_data_dir
from server.services import root_pin, run_later, write_also
from server.services.folder_signins import CLOSED_NAMES
from server.services.sandbox_profile import (BSD_PTYS, TTY_DEVICES, NetworkMode, Profile, any_case, beside, close_private,
                                             close_trash, default_deny_profile, file_or_folder, links_on_the_way,
                                             literal, mach_services, path_of,
                                             real as _real, regex, reported, subpath, written_devices)

_SANDBOX_EXEC = "/usr/bin/sandbox-exec"
_TRUST_SERVICE = '(global-name "com.apple.trustd.agent")'   # SBX-6a, the user's setting
#: v0.1.67 (measured on v0.1.66, macOS 27.2, Swift 6.4.2): swift-driver and xcrun ask opendirectoryd's membership
#: service whether the user is in a group, so without it `swiftc --version` and every compile printed "error:
#: permissionDenied" and failed in the commands sandbox (a user's run took four outside-sandbox cards just to compile).
#: Bisected over every MachServices name in /System/Library/Launch{Agents,Daemons}: this one alone makes `swiftc -O`
#: compile and run. What it gives (measured by the review): any user's membership in any group or SACL, and
#: translations between UIDs, GIDs, names and UUIDs (uid 0 -> root, gid 80 -> admin, other local accounts' names), so
#: it discloses local account names and group membership; and an unprivileged caller may flush its cache or set its
#: TTL (cache state only, refilled on demand, which any local process outside the sandbox can do too). No file, no
#: way out, no elevation: libinfo, authd and configd stay refused, sudo/su can't be started, and it hands out no port
#: rights. On a Mac bound to AD/LDAP a translation may be answered by the directory server (not measured). Commands
#: only, where the need is measured; run_python, the artifact checks and MCP servers keep the base list. Anthropic's
#: sandbox-runtime (Claude Code's sandbox) grants it in its base list.
_MEMBERSHIP_SERVICE = '(global-name "com.apple.system.opendirectoryd.membership")'
#: v0.1.71: who an account is (its names, home, shell and groups). Without it getpwuid, node's os.userInfo(), a signed
#: `git commit` and ssh-keygen fail, and the tools that ask as they start. For run_command's commands in the sandbox
#: (`commands_profile(account_lookup=...)`) and the outside floor with the network off; run_python, the artifact checks,
#: MCP servers and verify's runs keep it closed. With it no host name gets an address and no question goes out (measured on
#: macOS 27.2, from the resolver's log: Python's two calls). That holds because a host lookup goes to the resolver's
#: own socket, which the commands profile refuses in every mode: this service opens only beside that (a test holds it). On
#: a Mac bound to a directory server an account lookup may be answered by that server (not measured).
_ACCOUNT_LOOKUP = '(global-name "com.apple.system.opendirectoryd.libinfo")'
#: v0.1.69, for the outside floor with the network off only (measured on macOS 27.2). sysmond
#: tells which processes run: without it pgrep and pkill fail. So a command here sees every process's command line,
#: other users' included, and one can hold a key; with the network off, what it reads can only go into a file or
#: into its output, which the model reads. A request to it is a kind, flags and the columns wanted, the answer a table,
#: and it serves only programs with Apple's own entitlement for it. It isn't there to fetch or start anything.
_PROCESS_LOOKUP = '(global-name "com.apple.sysmond")'
#: What the start test said last: None while it has given no answer.
_available: bool | None = None
_CARRIED: ContextVar[bool | None] = ContextVar("sandbox_answer", default=None)       # `one_answer`
#: He clicked this command's own card (`tool_execute`). With no sandbox here it said so, and that holds (`_confines`).
CLICKED: ContextVar[bool] = ContextVar("sandbox_card_clicked", default=False)
_log = logging.getLogger(__name__)

# strerror(EPERM): what seatbelt returns for a denied file operation, and what
# sandbox-exec prints when it cannot start inside another sandbox.
# v0.1.66: npm prints a refused write as `npm error code EPERM` (with the errno text only in its log file).
_DENIED = re.compile(r"operation not permitted|\bcode EPERM\b", re.I)


# SBX-3 §1b: why a root is writable. The classifier (CLS) reads only IN_SCOPE: its "yes" covers effects inside
# the sandbox's writable area, which is the work folder plus, with SBX-3's private TMPDIR, the run's own temp.
# S4b-0: ALLOWED is one of the user's allowed folders (Settings); neither `in_scope` nor the classifier reads it.
# v0.1.66-beta.4 (D3): SHARED_TMP is the system's shared scratch, /tmp and /var/tmp; neither reads it either.
IN_SCOPE, SHARED_CACHE, DEVICE, ALLOWED = "in_scope", "shared_cache", "device", "allowed"
SHARED_TMP = "shared_tmp"
OPENED = "opened"        # a folder the user's click on this command's own card opened for it (`write_also`)


@dataclass(frozen=True)
class Root:
    """A place a sandboxed command may write, and why (§1b). `path` is resolved. `match` says how the profile
    names it: a file or a folder by what is on disk ("auto"), or exactly ("literal"), with everything under it
    ("subpath"), or as a regex over paths ("regex", the pty devices)."""
    path: str
    tag: str
    match: str = "auto"

    def filter(self) -> str:
        if self.match == "regex":
            return regex(self.path)
        return {"literal": literal, "subpath": subpath}.get(self.match, file_or_folder)(Path(self.path))


# SBX-3 §1: the devices a command may write, instead of all of /dev. The null and zero devices, the terminal and
# the descriptors (/dev/stdout and /dev/stderr point into /dev/fd); until v0.1.66 also ptys for tools that open one
# (the master /dev/ptmx and the /dev/ttysNNN it hands out). SBX-M (#592) ran the corpus on SBX-2's base, which has this
# list, and none of the rows that fail there alone is put down to a device, so /dev/dtracehelper stays out.
# v0.1.66: no terminal but its own (`default_deny_profile(terminals=False)`): another terminal's /dev/ttysNNN is closed,
# reads included, so a command reads, writes or sets no other terminal; a pty it opens through /dev/ptmx is its own (the
# `com.apple.sandbox.pty` extension), so Python's `pty` and `expect` work.
_DEVICES = (Root("/dev/null", DEVICE, "literal"), Root("/dev/zero", DEVICE, "literal"),
            Root("/dev/tty", DEVICE, "literal"), Root("/dev/fd", DEVICE, "subpath"))


def writable_roots(workspace: Path, temp: Path | None = None, cache: Path | None = None,
                   allowed: Sequence[Path] = (), shared: bool = False, opened: Sequence[Path] = ()) -> list[Root]:
    """Where a command in `workspace` may write, tagged (§1b). Temp is the run's own folder (`run_temp`, §1a),
    in scope like the work folder; no longer the shared per-user /var/folders/… parent (with the cache C).
    v0.1.66-beta.4 (the user's decision D3, 2026-12-12): /private/tmp and /private/var/tmp are writable again, tagged
    SHARED_TMP, as Codex's workspace-write sandbox has them (its writable roots include /tmp and $TMPDIR). Closing them
    named no concrete risk the default-deny base doesn't already hold (Arslan keeps nothing of its own there: the
    browsers' folders are in the server's temp area, which every profile closes), and it broke what hardcodes /tmp:
    bash 3.2 writes every here-document (`python3 - <<'PY'`) to /tmp, /var/tmp or the current folder and ignores
    $TMPDIR, so one run from a folder it can't write failed while the line still exited 0. What it costs: a command can
    leave or replace files in /tmp that a program outside the sandbox reads later (SECURITY.md). Only a run_command
    command gets them (`shared`, set by `wrapper` when the run is not verify's): verify's run keeps to its own area
    (#1188: what it leaves in /tmp would outlive it and be read by the user's tools), a plugin's hook to its temp
    folder, and plan mode's read-only commands write only their run's temp (`commands_profile(read_only=True)`). SBX-5 (§1c): the user's shared caches are read-only now
    (`shared_caches`); the one cache a command writes is Arslan's own for its work folder (`run_temp.cache_area`, or `cache`),
    which its tools are pointed at (`CACHE_ENV`). S4b-0: `allowed` (`commands_profile`) are tagged ALLOWED."""
    from server.services import run_temp
    # #1190 (PR 2) review: the work folder's area is never resolved (its root's parent is, by `cache_area`): a link
    # at its name, dangling or planted at any moment, is granted as that name, which seatbelt matches to nothing, never
    # where it leads; the command itself is refused before this (`wrapper`, `root_pin.Swapped`). A cache given by the
    # caller (verify's, a hook's) is resolved as before: it is in that caller's own area.
    own = run_temp.cache_area(workspace, temp) if cache is None else _real(cache)
    scope = [_real(workspace), *([_real(temp)] if temp is not None else [])]
    return [*(Root(str(p), IN_SCOPE) for p in scope), Root(str(own), SHARED_CACHE),
            *(Root(str(_real(p)), ALLOWED) for p in allowed), *(Root(str(p), OPENED, "subpath") for p in opened),
            *(shared_tmp() if shared else ()), *_DEVICES]


#: D3 (v0.1.66-beta.4): the system's shared scratch folders, as a command spells them.
SHARED_TMP_FOLDERS = ("/tmp", "/var/tmp")


def shared_tmp() -> list[Root]:
    """/tmp and /var/tmp by their real paths (/private/...), tagged SHARED_TMP, with everything under them."""
    return [Root(str(_real(Path(p))), SHARED_TMP, "subpath") for p in SHARED_TMP_FOLDERS]


# SBX-5 §1c: the user's caches, read-only to the commands and MCP presets. A tampered package written there would
# be installed later by an unsandboxed process (a hand-added MCP server through npx, the user's own terminal).
_SHARED_CACHES = ("Library/Caches", ".cache", ".npm")

#: The variables that point a tool's cache at a preset's own folder (§1c). Not measured (SBX-M could not, #592):
#: whether uv and Go honour theirs under the redirect; GOMODCACHE isn't redirected, so ~/go stays as before.
CACHE_ENV = ("npm_config_cache", "PIP_CACHE_DIR", "UV_CACHE_DIR", "XDG_CACHE_HOME", "GOCACHE")


def shared_caches() -> list[Path]:
    return _resolved(Path.home() / name for name in _SHARED_CACHES)


def _private_fd(name, *, dir_fd: int | None = None, shown: Path) -> int:
    """`name` (a path, or a name in the folder `dir_fd` holds) made a 0700 folder of ours, or refused when what is there
    isn't (a link, a file, or a folder someone else owns): a cache another account prepared could hand a tool its
    packages (SBX-5a review). Its descriptor, which the caller closes.

    #1227: made, checked and chmodded through descriptors (mkdirat, openat O_NOFOLLOW, fstat, fchmod), never by path
    again: a sandboxed command can write where these folders are, and what it left running can swap a link in after a
    check by path."""
    try:
        os.mkdir(name, 0o700, dir_fd=dir_fd)
    except FileExistsError:
        pass
    refused = OSError(f"refusing a cache folder that isn't a folder of ours: {shown}")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except PermissionError:
        fd = _reopen_unreadable(name, flags, dir_fd=dir_fd, shown=shown, refused=refused)
    except OSError:
        raise refused from None                         # a link (ELOOP), or not a folder (ENOTDIR)
    try:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise refused
        if stat.S_IMODE(info.st_mode) != 0o700:      # #1264 review: 0500/0600 too, or the tools' cache writes fail
            try:
                os.fchmod(fd, 0o700)
            except OSError as exc:                   # #1264: the uchg/uappnd flag; was a bare [Errno 1]
                # An ACL never refuses its owner's fchmod (measured by the #1307 max review), so none is blamed here.
                raise _cant_put_right(shown, exc, _fresh(lambda: os.fstat(fd)), acl=False) from None
    except BaseException:
        os.close(fd)
        raise
    return fd


def _reopen_unreadable(name, flags: int, *, dir_fd: int | None, shown: Path, refused: OSError) -> int:
    """#1264: a folder of ours that a sandboxed command chmodded to no read (000, 300) can't be opened to be checked,
    and was refused as "not ours", so every later command in that work folder stopped. A folder that is ours (looked
    at without following a link) is put back to 0700 without following a link, then opened as before, and
    `_private_fd`'s fstat still decides. A symlink swapped in between gets only its own mode changed, and the open
    refuses it (O_NOFOLLOW); a hard link to a file gets that file chmodded 0700 before the refusal, which is no more
    than the command could do itself (it can chmod a hard link in its own area, and seatbelt refuses it making one
    to a file it may not write). A folder of someone else's can't be chmodded. Where the platform can't chmod without
    following a link, the folder stays refused, naming the real cause. Not put right, but refused by name with the
    command that unlocks it (`_cant_put_right`): an ACL that denies listing, or the uchg/uappnd flag."""
    try:
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        raise refused from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise refused
    try:
        os.chmod(name, 0o700, dir_fd=dir_fd, follow_symlinks=False)
        return os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        raise _cant_put_right(shown, exc, _fresh(lambda: os.stat(name, dir_fd=dir_fd, follow_symlinks=False)),
                              acl=True) from None
    except (NotImplementedError, ValueError):     # ValueError: fchmodat without following returned ENOTSUP
        raise OSError(f"refusing a cache folder of ours that can't be read or put right: {shown}") from None


#: The file flags that refuse an owner's chmod, by the name `chflags` takes. The system ones need an administrator.
_LOCK_FLAGS = tuple((name, getattr(stat, bit)) for name, bit in
                    (("uchg", "UF_IMMUTABLE"), ("uappnd", "UF_APPEND"), ("schg", "SF_IMMUTABLE"),
                     ("sappnd", "SF_APPEND")) if hasattr(stat, bit))


def _fresh(look):
    """#1307 review: the folder's state where the step failed, not at the first look (a leftover process may have set a
    flag in between). None when it can't be looked at."""
    try:
        return look()
    except OSError:
        return None


def _cant_put_right(shown: Path, exc: OSError, info: os.stat_result | None, *, acl: bool) -> OSError:
    """#1264: a cache folder of ours that its owner can't chmod or open, refused by name with what unlocks it. A
    sandboxed command can set both locks on its own cache area (measured under real seatbelt): a file flag, which
    refuses the chmod, or an ACL that denies listing, which refuses the open (`acl`: only then is an ACL a possible
    cause). Neither is cleared here: the user sees which folder and how to unlock it, and the next command runs once they
    have. Advice only for a permission error (EPERM, EACCES); anything else is said as it is.

    🔴 #1307 review: the advice is in the forms that never follow a link (`chflags -h`, `chmod -h -N`; measured: the
    plain forms act on a link's target). A command can put a link at its own cache area's name, and a process it left
    can swap one in between the refusal and the user running the advice."""
    import errno
    import shlex
    where = shlex.quote(str(shown))
    if exc.errno not in (errno.EPERM, errno.EACCES):
        return OSError(f"refusing a cache folder of ours that can't be read or put right: {shown} "
                       f"({exc.strerror or exc})")
    flags = [name for name, bit in _LOCK_FLAGS if getattr(info, "st_flags", 0) & bit]
    if flags:
        admin = "sudo " if any(name.startswith("s") for name in flags) else ""
        cause = (f"it is locked with the {'/'.join(flags)} flag; "
                 f"`{admin}chflags -h {','.join('no' + name for name in flags)} {where}` unlocks it")
    elif acl:
        cause = f"an ACL on it may deny access; `ls -lde {where}` shows it and `chmod -h -N {where}` removes it"
    else:
        cause = "the system refused to change its permissions"
    return OSError(f"refusing a cache folder of ours that can't be read or put right: {shown} ({cause})")


def _private_folder(path: Path) -> None:
    """Make `path` a 0700 folder of ours, or refuse one that is already there and isn't (`_private_fd`)."""
    os.close(_private_fd(path, shown=path))


def cache_environment(folder: Path) -> dict[str, str]:
    """The environment that sends a preset's tools to `folder` instead of the user's caches. `folder` and its
    parent are made 0700 and must be ours (`_private_fd`); OSError otherwise. The folder is made and checked from
    the parent's own descriptor, never by its path again: a parent swapped for a link after its check can't send it
    elsewhere (#1227; verify's area, an MCP server's folder and a hook's run temp are writable where it is)."""
    parent = _private_fd(folder.parent, shown=folder.parent)
    try:
        os.close(_private_fd(folder.name, dir_fd=parent, shown=folder))
    finally:
        os.close(parent)
    return {name: str(folder / name.lower()) for name in CACHE_ENV}


#: v0.1.66 (E16): the folders uv and pipx write in the home folder even for a one-off run, which the commands profile
#: doesn't let a command write (measured: `uvx`/`uv tool run` make a lock file in `~/.local/share/uv/tools` first and
#: stop there). Pointed into the commands cache, set like CACHE_ENV before the shell starts, so a command's own
#: `UV_TOOL_DIR=…` still wins. Not CACHE_ENV: a capability server keeps its own home and installed Python
#: (`capability_install`). UV_PYTHON_INSTALL_DIR stays: no measured route writes it, and moving it would hide the
#: user's uv-managed Pythons. UV_TOOL_BIN_DIR and PIPX_BIN_DIR aren't added to PATH: an installed tool runs by its path.
#: v0.1.69: clang's module cache too, which the Swift compiler shares: its default is the per-user cache folder, closed to
#: commands, and a package that imports `CompilerPluginSupport` (one with macros) stopped there as its manifest was
#: compiled. `SWIFTPM_MODULECACHE_OVERRIDE` isn't needed beside it: it only names SwiftPM's own `-module-cache-path` for a
#: manifest, which without it takes the compiler's default, this one.
TOOL_ENV = ("UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "PIPX_HOME", "PIPX_BIN_DIR", "PIPX_MAN_DIR", "CLANG_MODULE_CACHE_PATH")


#: v0.1.69: the tools' own switches that turn their usage reports off, each as its documentation gives it, for every
#: command in the sandbox: such a report is no part of an install or a build, and the proxy would refuse some and let
#: others through by where they go. A command that sets one itself keeps what it sets.
TELEMETRY_OFF = {
    "NEXT_TELEMETRY_DISABLED": "1",               # https://nextjs.org/telemetry
    "ASTRO_TELEMETRY_DISABLED": "1",              # https://astro.build/telemetry/
    "STORYBOOK_DISABLE_TELEMETRY": "1",           # https://storybook.js.org/docs/configure/telemetry
    "TURBO_TELEMETRY_DISABLED": "1",              # https://turborepo.dev/docs/telemetry
    "NUXT_TELEMETRY_DISABLED": "1",               # https://github.com/nuxt/telemetry
    "EXPO_NO_TELEMETRY": "1",                     # https://docs.expo.dev/more/expo-cli/
    "WRANGLER_SEND_METRICS": "false",             # https://developers.cloudflare.com/workers/wrangler/
    "HF_HUB_DISABLE_TELEMETRY": "1",              # https://huggingface.co/docs/huggingface_hub/
    "GH_TELEMETRY": "false",                      # https://docs.github.com/en/github-cli/github-cli/github-cli-telemetry
    "HOMEBREW_NO_ANALYTICS": "1",                 # https://docs.brew.sh/Analytics
    "YARN_ENABLE_TELEMETRY": "0",                 # https://yarnpkg.com/advanced/telemetry, named as /configuration/yarnrc says
    "DOTNET_CLI_TELEMETRY_OPTOUT": "1",           # https://learn.microsoft.com/en-us/dotnet/core/tools/telemetry
    "CHECKPOINT_DISABLE": "1",                    # https://developer.hashicorp.com/terraform/cli/commands (its version check too)
    "PRISMA_DISABLE_TELEMETRY": "1",              # https://www.prisma.io/docs/cli/environment-variables
    "VERCEL_TELEMETRY_DISABLED": "1",             # https://vercel.com/docs/cli/about-telemetry
    "SUPABASE_TELEMETRY_DISABLED": "1",           # https://supabase.com/docs/guides/local-development/cli/getting-started
}


def tool_environment(folder: Path) -> dict[str, str]:
    """TOOL_ENV pointed into `folder` (the commands cache, which `cache_environment` made and checked)."""
    return {name: str(folder / name.lower()) for name in TOOL_ENV}


#: CAP6b: the plugin folder, which CAP7 fixes. SBX takes it as a parameter so CAP7 does not edit profiles.
PLUGIN_FOLDER: Path | None = None


def cap6b_folders(plugin_folder: Path | None = None) -> list[Path]:
    """CAP6b: the skill and plugin folders, never written by the model (and in the commands preset and the outside
    floor never read: `SKILL.md` goes through `read_skill`, scripts through `run_python`). Resolved, so a
    `~/.agents` that links into a writable folder is closed by its real path. Arslan's data folder, which holds
    the MCP config, is protected already."""
    return _resolved(cap6b_spellings(plugin_folder))


def cap6b_spellings(plugin_folder: Path | None = None) -> list[Path]:
    """The CAP6b folders as Arslan looks them up, not resolved: a link on the way is held too (`held_ancestors`)."""
    plugin = PLUGIN_FOLDER if plugin_folder is None else plugin_folder
    return [Path.home() / ".agents" / "skills", *([plugin] if plugin is not None else [])]


def held_ancestors(writable, protected, *, planted=(), kept=(), links=()) -> list[Path]:
    """SBX-5a (#772 review): the folders between a writable root and a protected path, root included, which the
    profiles deny `file-write*` as literals. A rule on a folder holds its contents but not its parents: a process
    that may write ~ could rename ~/.agents away, skills inside, and use them there. A literal is that one folder
    (rename, removal, mode, making it again, a link put there); creating, writing and removing things inside it
    still work (measured under seatbelt, test_sbx5a_aliases.py).

    `protected` paths count when they exist (nothing to move otherwise, and a missing ~/.config stays makeable).
    `planted` ones (CAP6b) count even when missing, since a folder made or linked where Arslan looks would be read
    as skills, and by their spelling as well as their real path, so a link on the way can't be retargeted. When the
    CAP6b folder itself is a link, that entry is held too (its target is closed as a folder, not reopened).

    Containment goes by `(st_dev, st_ino)` as well as by path (#772 delta review): `realpath` keeps the spelling it
    is given, so a work folder spelt `~/HOME` or in NFD is the same folder as the ~ the protected paths are under.
    A folder that doesn't exist yet is judged by its existing ancestors. Seatbelt matches the folder on disk, so a
    literal in either spelling holds it.

    HR-1 (#813 review 6): `kept` folders (the held run-later folders the walk found, `run_later_folders`) are held
    themselves as well as every folder above them, up to and including the root, when they exist.

    `links` (`arslan_links`) are held as they are, never followed, with every folder above them: a protected path's own
    rule names where it leads, and a link replaced on the way there would put another folder in its place."""
    roots = _resolved(writable)
    ids = {i for i in map(_identity, roots) if i is not None}
    seen: dict[Path, tuple[int, int] | None] = {}
    out: list[Path] = []
    judged: set[Path] = set()           # #813 review 7: membership by set, so the build is linear in `kept`

    def inside(folder: Path) -> bool:
        if any(folder == r or r in folder.parents for r in roots):
            return True
        for f in (folder, *folder.parents):
            if f not in seen:
                seen[f] = _identity(f)
            if seen[f] in ids:
                return True
        return False

    def hold(folder: Path) -> None:
        if folder in judged:
            return
        judged.add(folder)
        if inside(folder):
            out.append(folder)

    for path in [*(_real(p) for p in protected if _real(p).exists()), *(_real(p) for p in planted)]:
        for folder in reversed(path.parents):
            hold(folder)
    for path in planted:
        lexical = Path(os.path.abspath(os.path.expanduser(str(path))))
        for folder in reversed(lexical.parents):
            if folder != folder.parent:
                hold(_real(folder.parent) / folder.name)         # the name itself: a link there, not its target
        entry = _real(lexical.parent) / lexical.name
        if entry.is_symlink():
            hold(entry)                                          # the CAP6b folder is a link: hold the link
    for path in kept:
        folder = _real(path)
        if folder.exists():
            for each in (*reversed(folder.parents), folder):
                hold(each)
    for link in links:
        for each in (*reversed(link.parents), link):
            hold(each)
    return out


#: Work folders whose last commands-profile walk stopped at a cap (or an unlistable folder): their profile holds the
#: run-later folders by name. `note` says why (⓪Plan, #813 review 6). Keyed by the folder that walk started from and
#: set or cleared only by `commands_profile` (#813 review 7): an MCP server's walk covers its own folder as well, so
#: its outcome says nothing about the work folder's.
_TOO_LARGE: set[Path] = set()
#: #813 review 9: the aliases the last commands-profile walk of a work folder found, for `note`; set the same way.
_ALIASED: dict[Path, tuple[Path, ...]] = {}


def too_large_to_map(workspace: Path) -> bool:
    try:
        return _real(workspace) in _TOO_LARGE
    except OSError:
        return False


def aliases_in(workspace: Path) -> tuple[Path, ...]:
    try:
        return _ALIASED.get(_real(workspace), ())
    except OSError:
        return ()


@dataclass(frozen=True)
class RunLaterHold:
    """What `run_later_folders` found, for a profile."""
    kept: list[Path]                # for `held_ancestors(kept=...)`
    by_name: tuple[str, ...]        # filters to deny `file-write*` over
    complete: bool                  # the walk was complete
    aliases: tuple[Path, ...]       # #813 review 9: held names that link out of their folder (HR-1b: or at a hook name)
    #: #813 review 10: filters to deny `file-write*` over, the held names at the real path of each held name and held
    #: folder name the walk found as a link (`run_later.link_filters`)
    at_targets: tuple[str, ...] = ()
    links: tuple[tuple[Path, Path], ...] = ()       # those links themselves, as `HeldWalk.links`

    @property
    def aliased(self) -> bool:
        """#813 review 9: the profile drops the dependency exemption (`run_later.kernel_filters(aliased=...)`): an
        alias was found, or the walk couldn't finish, so one may be where it didn't look."""
        return bool(self.aliases) or not self.complete


def run_later_folders(folders, *, roots=(), closed=(), walk_roots=()) -> RunLaterHold:
    """HR-1's ancestor hold (#813 review 6): the held run-later folders that exist under `folders` and `roots` (the
    walk's) and each of `folders`' `core.hooksPath` target, as `run_later.kernel_filters` takes them, for
    `held_ancestors(kept=...)`; and the name filters to deny: inside each private folder the walk didn't list
    (#813 review 8: `closed` and the TCC home folders, `run_later.private_filters`), and everywhere when the walk was
    incomplete (`run_later.folder_filters`). A skipped private folder is kept too, so it and the folders above it
    stay in place and its by-name hold can't be renamed away. #813 review 9: the real paths of the aliases the walk
    found are kept too (a dependency's file a held name links to, and the folders above it, stay in place).
    #813 review 10: so are the real paths of every held name and held folder name the walk found as a link, and the
    held names at them are denied (`run_later.link_filters`: `.vscode -> vsc` holds `vsc/settings.json`).
    A hooksPath that can't be read raises, as in `kernel_filters`.
    SBX-10: `walk_roots` are walked too, and their hooksPath read, but grant nothing: a sub-session's commander's
    workspace, so a held name there that links into the sub-session's folder has its target held in that profile.
    The caps count over all of it; held folders outside the writable roots drop out in `held_ancestors`. Review
    delta 1: `folders` and `roots` are walked first, each from its own root with the full depth budget, and the walk
    roots after them without walking those again (`held_folders(walk_roots=...)`)."""
    folders, roots, walk_roots = list(folders), list(roots), list(walk_roots)
    walk = run_later.held_folders([*folders, *roots], roots=roots, closed=closed, walk_roots=walk_roots)
    kept = [*walk.skipped, *walk.folders, *walk.targets]
    for folder in [*folders, *walk_roots]:
        target = run_later.hooks_path(folder)
        if target is not None and run_later._is_folder(target):
            kept.append(_real(target))
    by_name = run_later.private_filters(walk.skipped)
    if walk.aliases:
        _log.warning("HR-1: %d run-later name(s) link out of their folder (%s); dependency folders get no exemption "
                     "in this run", len(walk.aliases), ", ".join(map(str, walk.aliases[:5])))
    if not walk.complete:
        _log.warning("HR-1: the held-folder walk stopped at a cap or an unlistable folder; held folders are held by "
                     "name in this run, so a new one (a .git, a first .vscode) can't be made, and dependency folders "
                     "get no exemption")
        by_name = (*by_name, *run_later.folder_filters(folders, roots=roots, aliased=True))
    return RunLaterHold(kept, by_name, walk.complete, walk.aliases, walk.link_filters, walk.links)


class KeptFromCommands:
    """What a sandboxed command in the work folder `work` can't move away because other programs run it or load it later,
    for a tool that moves things itself (`move_to_trash`): it asks first there, and goes without asking only where a
    command could have done the same. No list of its own: the names, folders and paths are the ones `commands_profile`
    denies, looked up by identity instead of by the kernel's filters. Held equal to the kernel by
    tests/server/sbx/test_move_to_trash_kernel.py; where the work folder couldn't be mapped whole, a folder that holds
    such a name or can't be seen whole is kept too, though a command could move it. Where they can't be told, no command
    starts there, and all is kept."""

    def __init__(self, work: Path) -> None:
        self.work, self.known = work, True
        try:
            self.hold = run_later_folders([work])
            denied = [*run_later.home_filters(Path.home()), *chain(*run_later.home_startup_filters(Path.home(), [_real(work)])),
                      *chain(*run_later.kernel_filters([work])[len(run_later.FAMILIES):])]
            self.itself = set(map(_identity, held_ancestors([work], [], kept=self.hold.kept)))
            self.and_below = set()
            for path, below in filter(None, map(path_of, denied)):
                (self.and_below if below else self.itself).add(_identity(Path(path)))
            self.and_below.discard(None)                        # what isn't there
        except (OSError, run_later.TooManyLinks):
            self.known = False

    def has(self, path: Path, ident: tuple[int, int], above, is_folder: bool) -> bool:
        """Whether the entry `path` (as the disk spells it; `ident`, and `above`, its folders' identities) is kept."""
        from server.services import workspace_paths
        if not self.known or ident in self.itself or not self.and_below.isdisjoint((ident, *above)):
            return True
        if (run_later.matches(path, self.work, aliased=self.hold.aliased)
                or workspace_paths._through_links(path, self.hold.links, self.work, self.hold.aliased)):
            return True
        if self.hold.complete:
            return False
        # The work folder couldn't be mapped whole: the kernel then holds the folder names wherever they are, in a
        # dependency folder too, and what else this folder holds is looked for by itself.
        if run_later.held_by_name(path):
            return True
        if not is_folder or run_later.in_dependency(path, self.work):
            return False
        try:
            walk = run_later.held_folders([path], roots=[self.work])
        except run_later.TooManyLinks:
            return True
        return bool(walk.folders) or not walk.complete


def _identity(path: Path) -> tuple[int, int] | None:
    """`(st_dev, st_ino)` of `path` itself (a link is not followed), or None when it isn't there. Any other error
    (I/O, permission) propagates, so no profile is built (#772 round 3): a root whose identity can't be read would
    otherwise drop out of the comparison and lose its holds. The command or server then doesn't start."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return st.st_dev, st.st_ino


def in_scope(path, roots: list[Root]) -> bool:
    """Whether `path`, resolved the way seatbelt matches it, is inside an in-scope root (§1b): a link in the work
    folder that points elsewhere is judged by where it points."""
    return _inside(_real(path), [Path(r.path) for r in roots if r.tag == IN_SCOPE])


def _resolved(paths) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        r = _real(p)
        if r not in out:
            out.append(r)
    return out


def _reported(paths) -> list[Path]:
    """`_resolved`, each as the kernel reports it, so a list compared by path finds it as a rule does."""
    return list(dict.fromkeys(map(reported, _resolved(paths))))


def _data_folders() -> list[Path]:
    """Arslan's data folder, by its real path, and where the installed app keeps it."""
    from server import config
    return [config.data_dir(), Path.home() / "Library" / "Application Support" / "Arslan"]


def _arslan_spellings() -> list[Path]:
    """`arslan_protected`, as Arslan spells each: a link on the way is not resolved."""
    from server.services import hands_client
    home = Path.home()
    return [*_data_folders(), home / ".arslan", home / ".arslan-updater.key", home / "arslan-signing-backup",
            # 0.1.53: Arslan Hands' socket, token and state (it holds Accessibility).
            hands_client.folder()]


def arslan_protected() -> list[Path]:
    """Arslan's own data, keys and Hands' folder (S2a-1), by their real paths: what every profile closes. A profile
    also holds the links that lead there (`arslan_links`) and closes what a restore keeps beside the data folder
    (`restore_filters`); a tool of Arslan's own refuses `arslan_data` and, where it moves things, those links too."""
    return _reported(_arslan_spellings())


def arslan_links() -> list[Path]:
    """The links Arslan's own places are reached through (`links_on_the_way`): a data folder kept on another disk, or a
    folder above one. None on most Macs. Never written, moved or replaced; reading one is left open, since it says only
    where the closed place is and what Arslan starts in there is found through it."""
    return list(dict.fromkeys(chain(*map(links_on_the_way, [spelled_data_dir(), *_arslan_spellings()]))))


#: What a restore leaves beside the data folder, each name followed by an id: the profile that was in use
#: (`profile_activation.switch_for_trial`), the one that takes its place (the desktop app's `recovery_ui`), the folder a
#: backup is unpacked in (`backup.restore`), and the lock and the records that say which profile starts
#: (`data_profile_lock`). Profiles hold whole old data folders, so they are closed as the data folder is, by name: one
#: made while a command runs is closed to it too.
#: Nothing removes a `.arslan-previous-` folder, in this version or an earlier one: `profile_activation.finalize` keeps
#: it on purpose, and no later start, update or setting deletes it. So these names stay closed for as long as one can
#: be there: until a version removes them itself, and then for the versions a user can still come from.
_RESTORE_NAMES = tuple(f".arslan-{what}-" for what in ("previous", "restored", "restore", "profile"))


def _beside_the_data() -> list[Path]:
    """The folders a restore works in: the data folder's own, as Arslan spells it and where a link leads. Every profile
    holds them in place with the folders above them (`held_ancestors`), a data folder in them or not: moved along with
    one, what a restore keeps would have a path no rule names."""
    return _reported(p for data in [spelled_data_dir(), *_data_folders()] for p in (data.parent, _real(data).parent))


def restore_filters() -> list[str]:
    """What a restore keeps beside the data folder, for a profile (`_RESTORE_NAMES`), there or not yet. But for the data
    folder in use when it is, or is in, a folder of such a name (a replaced profile gone back to by hand): its own rule
    closes it, and what a profile opens in it stays open. The rest of that folder and every other one stay closed."""
    names, live = f"({'|'.join(map(any_case, _RESTORE_NAMES))})", _live()
    return [f"(require-all {beside(folder, names)} (require-not {subpath(live)}))"
            if folder in live.parents and _is_restore_name(live.relative_to(folder).parts[0]) else beside(folder, names)
            for folder in _beside_the_data()]


def _live() -> Path:
    """The data folder in use, where it is."""
    from server import config
    return reported(_real(config.data_dir()))


def close_restores(rules: Profile) -> None:
    """Close them to files and sockets as the base closes a protected path, after every grant of the profile."""
    filters = restore_filters()
    rules.deny("file-read* file-write* file-map-executable", *filters)
    rules.deny("network-outbound", *filters)


def _is_restore_name(name: str) -> bool:
    return name.casefold().startswith(_RESTORE_NAMES)


def restore_folders() -> list[Path]:
    """The ones that are there now, for Arslan's own tools, which look when they act; not the data folder in use. None
    from a folder that can't be listed: who has a path asks `in_a_restore` too."""
    found, live = [], _live()
    for folder in _beside_the_data():
        try:
            found += [folder / name for name in sorted(os.listdir(folder))
                      if _is_restore_name(name) and folder / name != live]
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            continue
    return found


def in_a_restore(path: Path, own: OwnPlaces | None = None) -> bool:
    """Whether `path` (real) is one of them or in one, by name, so one that isn't there yet counts too, and one in a
    folder that can't be listed. Yes for such a name where it can't be told which folder it is in. Not for the data
    folder in use, which is closed by its own path. `own`: from a caller that asks about many paths."""
    from server.services import workspace_paths
    named = [p.parent for p in (path, *path.parents) if _is_restore_name(p.name)]
    if not named:
        return False                        # told by its name alone: nothing is looked up for it
    own = OwnPlaces() if own is None else own
    if own.live == path or own.live in path.parents:
        return False
    try:
        return not own.beside.isdisjoint(filter(None, map(workspace_paths._identity, named)))
    except workspace_paths.PathEscape:
        return True


class OwnPlaces:
    """Arslan's own places, each looked up when it is first asked for and kept: for a caller that judges many paths in
    one go, never from one go to the next."""

    @functools.cached_property
    def closed(self) -> list[Path]:
        """What no tool moves: the places and the links they are reached through."""
        return [*self.protected, *self.links]

    @functools.cached_property
    def protected(self) -> list[Path]:
        return arslan_protected()

    @functools.cached_property
    def links(self) -> list[Path]:
        return arslan_links()

    @functools.cached_property
    def live(self) -> Path:
        return _live()

    @functools.cached_property
    def beside(self) -> frozenset[tuple[int, int]]:
        """The folders a restore works in, by identity. PathEscape when one can't be told."""
        from server.services import workspace_paths
        return frozenset(filter(None, map(workspace_paths._identity, _beside_the_data())))

    @functools.cached_property
    def kept(self) -> list[Path]:
        return restore_folders()


def arslan_data() -> list[Path]:
    """`arslan_protected` and what a restore keeps beside the data folder, as it is now: what no tool of Arslan's own
    reads or changes."""
    return [*arslan_protected(), *restore_folders()]


# S2a-1: the user's credentials and browser profiles. Closed inside the sandbox; a command the user
# lets out of it (ssh, git push, gh, aws) needs them, so they are not part of `arslan_protected`.
#: Those of them that are another app's data: its keychain, its browser profile, its cookies.
_APP_SECRETS = ("Library/Keychains", "Library/Application Support/Google/Chrome", "Library/Application Support/Firefox",
                "Library/Application Support/BraveSoftware", "Library/Application Support/Microsoft Edge",
                "Library/Application Support/Arc", "Library/Safari", "Library/Cookies")
_SECRETS = (".ssh", *_APP_SECRETS, ".aws", ".config/gcloud", ".kube", ".docker/config.json", ".netrc",
            ".npmrc", ".pypirc", ".config/gh", ".git-credentials", ".gnupg", ".azure",
            ".config/rclone", ".rclone.conf", ".s3cfg", ".boto", ".gsutil",
            # Other agents' config, which can hold API keys in MCP entries, its backups and their sign-ins. `codex mcp
            # list` now stops with EPERM here; `codex exec` already did under this profile. A run outside can still read them.
            ".claude.json", ".claude/backups", ".claude/.credentials.json", ".codex/config.toml", ".codex/auth.json",
            # v0.1.66 (#1104's max review): publish tokens an ordinary build never reads, so closing them breaks no
            # install: cargo publish (`credentials`, `credentials.toml`), gem push, git's credential store under XDG,
            # dart pub publish, Terraform Cloud, and the GitLab and hub CLIs (as gh's). `.npmrc`, `.pypirc`,
            # `.docker/config.json` and `.netrc` are above.
            ".cargo/credentials", ".cargo/credentials.toml", ".gem/credentials", ".local/share/gem/credentials",
            ".config/git/credentials",
            ".pub-cache/credentials.json", ".terraform.d/credentials.tfrc.json", ".config/glab-cli", ".config/hub",
            # #1110 review: where current versions keep them on macOS (Dart's pub, glab), and stores that hold nothing
            # but credentials: Cloudflare wrangler's sign-in, Gemini CLI's, Hugging Face's tokens, GitHub Copilot,
            # 1Password CLI, Vault, App Store Connect API keys (every folder `altool` looks in but ./private_keys).
            "Library/Application Support/dart/pub-credentials.json", "Library/Application Support/glab-cli",
            "Library/Preferences/.wrangler/config/default.toml", ".gemini/oauth_creds.json",
            ".cache/huggingface/token", ".cache/huggingface/stored_tokens", ".huggingface/token",
            ".config/github-copilot", ".config/op", ".vault-token",
            ".appstoreconnect/private_keys", "private_keys", ".private_keys")


#: v0.1.66 (#1110 review): build configs that can hold a publish token but that installs and builds read, so a command
#: Arslan reads keeps reading them; closed for a command it can't read (#1104 hands `unread` to the profile): Yarn 2+'s
#: `npmAuthToken` (publishes to the npm and Yarn registries), Composer's tokens (private package hosts, GitHub), Poetry's
#: repository credentials, Dart's tokens for third-party pub servers.
_UNREAD_SECRETS = (".yarnrc.yml", ".composer/auth.json", ".config/composer/auth.json",
                   # #1110 round 2: Poetry stats its auth.toml at startup (a closed one fails every Poetry command:
                   # PermissionError on Python 3.9/3.11/3.12), and pub reads its third-party server tokens on install
                   "Library/Application Support/pypoetry/auth.toml", "Library/Application Support/dart/pub-tokens.json")


#: The one list of the protected places at home: `protected-write`'s card asks for each of them
#: (`terminal_policy._PROTECTED_HOME_NAME`) and the commands' profile holds each of them, with a project and with home
#: as the work folder, so in the sandbox no card rests on reading the command alone.
#: In the sandbox the user's own click on that card opens for writing the places the card names, for that command.
#: Never opened there is a place that
#:   (a) has a card of its own: what starts at login (`run_later.HOME_NAMES`), another app's data (`_APP_SECRETS`);
#:   (b) this user can't write anyway: `_SYSTEM_PLACES`;
#:   (c) lets somebody log in: everything in ~/.ssh but its two settings files.
#: Every other place opens, for writing where it is: it is never moved, replaced or linked.
#: A new name goes on this list; only one of those three reasons keeps it from opening.
HOME_PROTECTED = (*run_later.HOME_STARTUP_FILES, *run_later.HOME_STARTUP_FOLDERS, *run_later.HOME_TOOL_FOLDERS,
                  *run_later.HOME_NAMES, *_SECRETS)
_NEVER_OPENED = (*run_later.HOME_NAMES, "Library/LaunchDaemons", *_APP_SECRETS, ".ssh")
_SSH_SETTINGS = (".ssh/config", ".ssh/known_hosts")
_SYSTEM_PLACES = ("/etc", "/private/etc", "/Library/LaunchAgents", "/Library/LaunchDaemons", "/Library/StartupItems")


def opens_on_click(path: str) -> bool | None:
    """Whether the user's click opens `path` (absolute, `..` folded) for writing in the sandbox; None for a path that
    isn't on the list. By its name, in any letter case: a link is never followed."""
    if _within(_SYSTEM_PLACES, path):
        return False
    name = _home_name(path)
    if name is None or not _within(HOME_PROTECTED, name):
        return None
    return name in _SSH_SETTINGS or not _within(_NEVER_OPENED, name)


def in_tool_folder(path: str) -> bool:
    """Whether `path` is an AI tool's folder at home, or in one, and on the list for nothing else (a sign-in there is)."""
    name = _home_name(path) or ""
    return _within(run_later.HOME_TOOL_FOLDERS, name) and not _within(
        (n for n in HOME_PROTECTED if n not in run_later.HOME_TOOL_FOLDERS), name)


def _within(names, name: str) -> bool:
    return any(name.casefold() == n.casefold() or name.casefold().startswith(n.casefold() + "/") for n in names)


def _home_name(path: str) -> str | None:
    """`path` from home, folded; None for one that isn't there."""
    home = os.path.realpath(Path.home()).casefold() + "/"
    return path.casefold()[len(home):] if path.casefold().startswith(home) else None


def unread_secrets() -> list[Path]:
    """The files closed to a command Arslan can't read, on top of `user_secrets` (`_UNREAD_SECRETS`, resolved)."""
    return _resolved(Path.home() / name for name in _UNREAD_SECRETS)


def user_secrets() -> list[Path]:
    ours = arslan_protected()
    # Backups beside Claude Code's config carry a timestamp in their names, so they're listed for each run: one written
    # while a command runs is closed from the next command on. A regex would reach only the commands' profile, and the
    # file tools, checkpoints and capability sandbox read this list too.
    home = Path.home()
    return [p for p in _resolved([*(home / name for name in _SECRETS), *home.glob(".claude.json.backup*")]) if p not in ours]


def default_protected() -> list[Path]:
    """Never readable or writable from a sandboxed command, whatever else is allowed: Arslan's own
    paths and the user's secrets. A profile closes what a restore keeps by name besides (`close_restores`)."""
    return [*arslan_protected(), *user_secrets()]


def closed_to_tools() -> list[Path]:
    """`default_protected` for a tool of Arslan's own, which looks when it acts: with what a restore keeps, as it is now."""
    return [*default_protected(), *restore_folders()]


# SBX-3 §1 (the user's Q3, 2026-10-28): other apps' private data. Commands inherit Arslan's TCC grants, so
# with Full Disk Access open reads would reach these. They are closed to reads and writes the way
# Desktop/Documents/Downloads are while that setting is off (`closed`), except that these are always closed.
# Safari's data is a protected path already (`_SECRETS`). SBX-M didn't measure these folders (#592: the corpus
# leaves the final closed paths to SBX-3); that they are refused is SBX-3p's to test (Codex).
#
# SBX-5b (the user's "C lite", 2026-11-11): ONE named list, used by both sides: the commands sandbox closes these
# folders to reads and writes, and Arslan's file tools refuse them (`workspace_paths._refuse_app_data`). Nothing
# else: Application Support, Containers, Group Containers and Preferences are not closed wholesale, as mainstream
# agents leave reads open. The concrete risk this list stops, which is why it is stricter than mainstream: commands
# inherit Arslan's TCC grants, and with Full Disk Access TCC no longer stops a sandboxed command; these apps hold
# messages, credentials, contacts and private notes that a prompt-injected command could read and send out. A
# once-only `app_data` card reopens one folder for one call (file tools) or one command, read-only (`open_once`).
# Each entry is the app's own data folder as the app or macOS lays it out; an app installed another way (the Mac App
# Store build vs a direct download) keeps it in another place, so both are listed where known. Entries are closed
# whether or not they exist (a folder made later is closed too).
_APP_DATA: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Mail", ("Library/Mail", "Library/Containers/com.apple.mail")),
    ("Messages", ("Library/Messages", "Library/Containers/com.apple.MobileSMS")),
    ("Photos", ("Pictures/Photos Library.photoslibrary", "Library/Photos", "Library/Containers/com.apple.Photos")),
    # Browser profiles not already in `_SECRETS` (Chrome, Firefox, Brave, Edge, Arc and Safari are there).
    ("Chromium", ("Library/Application Support/Chromium",)),
    ("Vivaldi", ("Library/Application Support/Vivaldi",)),
    ("Opera", ("Library/Application Support/com.operasoftware.Opera",
               "Library/Application Support/com.operasoftware.OperaGX")),
    # Password managers. 1Password 8 keeps its data in the AgileBits team's group container (2BUA8C4S2C), 1Password 7
    # in the `agilebits` one; the sandboxed containers are the Mac App Store builds.
    ("1Password", ("Library/Group Containers/2BUA8C4S2C.com.1password",
                   "Library/Group Containers/2BUA8C4S2C.com.agilebits",
                   "Library/Containers/com.1password.1password", "Library/Containers/com.agilebits.onepassword7")),
    ("Bitwarden", ("Library/Application Support/Bitwarden", "Library/Containers/com.bitwarden.desktop")),
    # Chat apps: the direct download's Application Support folder, and the Mac App Store build's container.
    ("Slack", ("Library/Application Support/Slack", "Library/Containers/com.tinyspeck.slackmacgap")),
    ("Discord", ("Library/Application Support/discord",)),
    ("WhatsApp", ("Library/Containers/net.whatsapp.WhatsApp",
                  "Library/Group Containers/group.net.whatsapp.WhatsApp.shared",
                  "Library/Application Support/WhatsApp")),
    ("Telegram", ("Library/Application Support/Telegram Desktop",
                  "Library/Group Containers/6N38VWS5BX.ru.keepcoder.Telegram",
                  "Library/Containers/ru.keepcoder.Telegram")),
    ("Signal", ("Library/Application Support/Signal",)),
    ("WeChat", ("Library/Containers/com.tencent.xinWeChat",)),
    # Apple's personal-data apps.
    ("Notes", ("Library/Group Containers/group.com.apple.notes", "Library/Containers/com.apple.Notes")),
    ("Reminders", ("Library/Group Containers/group.com.apple.reminders",)),
    ("Calendar", ("Library/Calendars", "Library/Group Containers/group.com.apple.calendar")),
    ("Contacts", ("Library/Application Support/AddressBook",)),
)


def app_data_folders() -> list[tuple[str, Path]]:
    """SBX-5b: every listed folder, resolved, with its app's name: (app, folder). One already protected is left out."""
    protected = set(default_protected())
    out: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for app, names in _APP_DATA:
        for name in names:
            folder = _real(Path.home() / name)
            if folder not in protected and folder not in seen:
                seen.add(folder)
                out.append((app, folder))
    return out


#: What a sandboxed command can't read, as run_command's description and the stop notes say it.
CANT_READ = "~/.ssh, the keychain, apps' data (Mail, Photos), the Trash or Arslan's data"
_HOME = re.compile(r"^(?:~|\$HOME|\$\{HOME\})(?=/|$)")       # a word's start that is the home folder


def closed_classes(closed=()) -> dict[str, list[Path]]:
    """`closed_to_reads` by what each folder is, in the words `left_out` uses. Each has to be named in run_command's
    description too (a test). The user's own folders are said there when they are closed; verify's root is Arslan's.
    `TemporaryItems` isn't one: only its own listing is refused, and what is in it opens (`_temporary_items`)."""
    from server.services import run_temp
    from server.services.sandbox_profile import trash_paths
    return {"the folders closed in Settings": [*closed], "sign-ins and browsers' data": user_secrets(),
            "other apps' data": app_data(), "the Trash": trash_paths(),
            "Arslan's data": [*arslan_data(), _real(run_temp.verify_root())]}


def closed_to_reads(closed=()) -> list[Path]:
    """The folders a sandboxed command can't read, for server code that reads for it (`move_report`'s summary): the
    user's closed folders, the protected paths, other apps' data, (#1168 review) every Trash and (#1188 review, F1)
    verify's root."""
    return [path for paths in closed_classes(closed).values() for path in paths]


def left_out(command: str, cwd: Path, closed=(), opened=()) -> str | None:
    """What a finished command's output leaves out, said to the model: the kinds of closed place its own words name (at
    or below one) or hold (above one that is there). By the path only, whatever the program, and as text: a command
    `shell_grammar` doesn't read, or a relative word where it can't place the folder, gets no line. `opened`: what this
    command reads all the same inside a closed place (its work folder, project folders, saved outputs, an app's folder
    by a click)."""
    from server.services import shell_grammar
    from server.services.sandbox_profile import VOLUMES
    home, named = str(_real(Path.home())), set()

    def parts(path) -> tuple[str, ...]:
        return Path(os.path.normpath(path).casefold()).parts
    reading = shell_grammar.read(command)
    for (program, *words), folders in zip(reading.commands, reading.folders):
        # a bare / of tr or cut is a character, not a folder (awk isn't read at all)
        for word in () if program in ("cd", "pushd", "popd") else [w for w in words if w != "/" or program not in ("tr", "cut")]:
            for folder in folders or ("/dev/null",):        # not known: only a word that is a whole path counts
                named.add(parts(os.path.join(cwd, *(_HOME.sub(lambda _: home, part) for part in (folder, word)))))
    inside = [parts(p) for p in opened if p is not None]

    def missed(place: Path) -> bool:
        top = parts(place)
        kept = [p for p in inside if p[:len(top)] == top]
        for word in named:
            if word[:len(top)] == top:
                if not any(word[:len(p)] == p for p in kept):
                    return True
            # above it, or a pattern that matches it: only one that is there. Another disk is never looked at.
            elif (all(fnmatch.fnmatchcase(p, w) and (p[0] != "." or w[0] == ".") for w, p in zip(word, top))
                  and top not in kept and VOLUMES not in place.parents and os.path.lexists(place)):
                return True
        return False
    kinds = [kind for kind, places in closed_classes(closed).items() if any(map(missed, places))] if named else []
    return f"Commands can't read: {', '.join(kinds)}. What this one printed leaves that out." if kinds else None


def app_data() -> list[Path]:
    return [folder for _, folder in app_data_folders()]


def app_data_entry(path) -> tuple[str, Path] | None:
    """SBX-5b: the listed folder `path` is at or inside, by its real path, with its app: (app, folder); else None.
    The file tools judge by identity too (`workspace_paths._refuse_app_data`); this is what a command's card names."""
    here = _real(Path(path).expanduser())
    for app, folder in app_data_folders():
        if here == folder or folder in here.parents:
            return app, folder
    return None


def app_data_named(text: str) -> tuple[str, Path] | None:
    """SBX-5b: the first listed folder a command's text or output names, as a real path or as `~/...`; else None.
    Only for the note a stopped command gets (how to ask for its card), never a boundary."""
    home = _real(Path.home())
    for app, folder in app_data_folders():
        spellings = [str(folder)]
        if home in folder.parents:
            spellings.append("~/" + str(folder.relative_to(home)))
        if any(s in text for s in spellings):
            return app, folder
    return None


def _check_open_once(folder, writable: list[Path], protected: list[Path], shut: list[Path]) -> None:
    """SBX-5b, ③Hands' rules for `open_once`: ValueError unless `folder` is an existing real folder, at or inside a
    closed or app-data folder, neither inside nor holding a protected path, holding no other closed folder, and not
    already inside a writable root (only what is actually closed is reopened)."""
    if not isinstance(folder, Path) or _real(folder) != folder or not folder.is_dir():
        raise ValueError(f"open_once: not an existing real folder: {folder}")
    if any(p == folder or folder in p.parents or p in folder.parents for p in protected):
        raise ValueError(f"open_once: a folder inside or holding a protected path: {folder}")
    if not _inside(folder, shut):
        raise ValueError(f"open_once: not a closed or app-data folder: {folder}")
    if any(p != folder and folder in p.parents for p in shut):
        raise ValueError(f"open_once: a folder holding another closed folder: {folder}")
    if _inside(folder, writable):
        raise ValueError(f"open_once: already inside a writable folder: {folder}")


#: S4b-0 (⓪Plan, the mainstream rule): the system folders an allowed folder may be neither at, inside nor above, by
#: real path (/etc and /var are /private/...), so `/` is refused as above them all. Elsewhere, /Volumes/... and other
#: folders outside home included, is allowed. A module list, so tests can stand in for it (their temp is in /private).
SYSTEM_FOLDERS = tuple(map(Path, ("/System", "/Library", "/usr", "/bin", "/sbin", "/etc", "/private", "/var",
                                  "/Applications", "/opt", "/dev", "/cores")))
MAX_ALLOWED = 5     # S4b (the user, 2026-11-11): at most 5 allowed folders


def _check_allowed(allowed: list[Path], workspace: Path, protected: list[Path], closed: list[Path]) -> None:
    """S4b-0, as `_check_open_once`: ValueError unless there are at most MAX_ALLOWED and each allowed folder is an
    existing real folder, not the home folder, neither at, inside nor above a system folder, neither equal to, inside
    nor holding a user's shared cache (#881 review: their write deny comes after every grant anyway; this is the early
    "no", against poisoning packages that later run outside the sandbox), a `protected` path (the protected, CAP6b and
    app-data folders, Arslan's data folder among them) or one of the user's `closed` folders (unlike the work folder,
    not reopened inside one: #881 review), not in the work folder and overlapping no other allowed folder. By identity
    as well as path (`workspace_paths._within`: another case or Unicode form is the same folder). S4b's service
    filters first, so a raise is a bug upstream."""
    from server.services.workspace_paths import _within

    def overlap(a: Path, b: Path) -> bool:
        return _within(a, b) or _within(b, a)
    if len(allowed) > MAX_ALLOWED:
        raise ValueError(f"allowed: more than {MAX_ALLOWED} folders")
    for i, folder in enumerate(allowed):
        if not isinstance(folder, Path) or _real(folder) != folder or not folder.is_dir():
            raise ValueError(f"allowed: not an existing real folder: {folder}")
        if _identity(folder) == _identity(_real(Path.home())):      # the home folder (its own check: S4b may lift it)
            raise ValueError(f"allowed: the home folder: {folder}")
        if any(overlap(folder, s) for s in _resolved(SYSTEM_FOLDERS)):
            raise ValueError(f"allowed: at, inside or above a system folder: {folder}")
        if any(overlap(folder, c) for c in shared_caches()):
            raise ValueError(f"allowed: at, inside or holding a shared cache: {folder}")
        if any(overlap(folder, p) for p in [*protected, *closed]):
            raise ValueError(f"allowed: at, inside or holding a protected or closed folder: {folder}")
        if _within(folder, workspace) or any(overlap(folder, other) for other in allowed[:i]):
            raise ValueError(f"allowed: inside the work folder or another allowed folder: {folder}")


def _inside(path: Path, folders: list[Path]) -> bool:
    return any(path == folder or folder in path.parents for folder in folders)


#: v0.1.66 (the launchd gap): the system's launchctl, by its real path. launchd's disabled-services database (`launchctl
#: disable`/`enable`, and an override `unload -w` writes) is changed by launchd for its caller, so no file rule sees it,
#: and launchd lets a sandboxed caller do it (measured on macOS 27.2.1: `disable gui/UID/<label>` succeeded from the
#: commands profile). So the commands profile, and the outside floor where it holds the run-later files or the network
#: is off (v0.1.69), never start it: a link to it is judged by its real path. `LAUNCHCTL_ANY` adds every other
#: executable named launchctl, in any letter case (#1052 review: Xcode's simulator runtimes ship their own; on 27.2.1
#: none of them changed launchd's state even unsandboxed, and a copy under another name is killed by code signing,
#: both measured on 27.2.1 only, not on macOS 11-12). Not covered: another program that talks to launchd itself
#: through libxpc (an interpreter the system ships can), which no exec rule sees; it is open, assumed reachable (the
#: user's decision, 2026-12-01).
LAUNCHCTL = "/bin/launchctl"
#: Any letter case (#1052 round 2): APFS is case-insensitive, and SBPL's regex has no `(?i)` (measured on 27.2.1: with
#: it, the rule refused nothing, not even the lower-case name), so each letter is a class.
LAUNCHCTL_ANY = r"/[Ll][Aa][Uu][Nn][Cc][Hh][Cc][Tt][Ll]$"


def _no_launchctl() -> tuple[str, str]:
    """The two `process-exec` filters that keep launchctl from starting (`LAUNCHCTL`)."""
    return literal(Path(LAUNCHCTL)), regex(LAUNCHCTL_ANY)


#: v0.1.69: tools that work through a macOS service and don't say when it is closed to them. As measured on macOS
#: 27.2, `mdfind`, `mdimport` and `lsappinfo` print nothing or an empty value and `say` writes an empty sound file,
#: all with exit 0, and `mdls` says the file isn't there. The model passed that on as a fact. So where those services
#: are closed (in the sandbox, and outside it with the network off) they don't start, and the kernel's own words say
#: so, in a script too. By real path; a tool that isn't here behaves as before. Not here: a tool that fails by itself
#: (`pbcopy`, `pbpaste`, `afplay`), and one that is still right for some uses (`mdutil -t`, `softwareupdate
#: --schedule`).
SILENT_TOOLS = ("/usr/bin/mdfind", "/usr/bin/mdls", "/usr/bin/mdimport", "/usr/bin/lsappinfo", "/usr/bin/say")


#: v0.1.68: `_CS_DARWIN_USER_TEMP_DIR` in <unistd.h>, asked for by number: not every Python names it (`os.confstr_names`).
_USER_TEMP_CONFSTR = 65537


def per_user_temp() -> Path | None:
    """The folder `confstr` names, never TMPDIR's; None where there is no such name (not a Mac)."""
    try:
        folder = os.confstr(_USER_TEMP_CONFSTR)
    except (OSError, ValueError):
        return None
    return _real(Path(folder)) if folder else None


#: First on the PATH of a command in the sandbox (`terminal_exec._run`): our `mktemp` alone, which says why.
SANDBOX_BIN = Path(__file__).resolve().parent.parent / "resources" / "sandbox_bin"
#: The same folder as `terminal_exec.SANDBOX_PYTHON`, first on its PYTHONPATH.
SANDBOX_PYTHON = SANDBOX_BIN.with_name("sandbox_python")


def _temporary_items() -> Path | None:
    """v0.1.68: `TemporaryItems` in the per-user temp folder. Apple's Foundation makes the new version of a file there
    when it saves atomically (`textutil`, `swift build`, most Mac programs), then moves it over the old one. A command
    can't write there, so while it could see the folder the save failed (NSCocoaErrorDomain 513). When the folder can't
    be seen, or isn't there, Foundation uses a folder of its own beside the file and removes it after the save (measured
    on macOS 27.2.1). Its metadata decides: refusing only the listing changes nothing.

    Only the folder itself is refused, not what is in it: a path the user hands over (a screenshot dragged from its
    thumbnail lies there) still opens, and `cd` into an item's own folder works. What stops: resolving such a path's
    links first (`realpath`, Node, `ditto`); `sips` on it, which reports it not a valid file and exits 0, reading
    nothing (copy the file out first, or `cd` into its folder); and reaching `TemporaryItems` itself -- `ls -l` or
    `find` of the per-user temp folder, and from inside an item's folder `cd ..`, `git status` or `ls -la`.

    It is the folder `confstr` names, as Foundation finds it, never TMPDIR's, which Arslan moves (`run_temp`,
    `server_temp`). None where there is no such name (not a Mac): no rule."""
    folder = per_user_temp()
    return folder / "TemporaryItems" if folder else None


def _verify_root() -> Path:
    from server.services import run_temp
    return _real(run_temp.verify_root())


def commands_profile(workspace: Path, *, temp: Path | None = None, offline: bool = False, closed: list[Path] = (),
                     readable: list[Path] = (), copies: list[Path] = (), network: NetworkMode | None = None,
                     proxy_port: int | None = None, denied_ports: tuple[int, ...] = (),
                     ipc_prefix: str | None = None, bound_ports: list[int] | None = None,
                     system_proxies: list[str] | None = None, trust_service: bool = False,
                     cache: Path | None = None, peer_cache: Path | None = None,
                     plugin_folder: Path | None = None, plugin_read: Path | None = None,
                     git_config_ok: bool = False, walk_root: Path | None = None,
                     open_once: Path | None = None, allowed: Sequence[Path] = (), read_only: bool = False,
                     unread: bool = False, decided: dict | None = None, private: Path | None = None,
                     closed_again: Sequence[Path] = (), shared_tmp: bool = False, opens: Sequence[Path] = (),
                     also: Sequence[Path] = (), account_lookup: bool = False) -> str:
    """The profile a command in `workspace` runs under, with `temp` its run's folder, and the one `available()`
    starts (SBX-3). It is SBX-2's default-deny base (`default_deny_profile`): only the listed services, sockets,
    devices and IPC names, listening only online (#1266), and writes only to the writable roots.

    Network (SBX-6, the user's N-a): offline is NONE; online is PROXY, TCP only to `proxy_port` (the running
    `sandbox_proxy`) and to loopback for dev servers, with no DNS inside. Loopback excludes every port Arslan
    listens on (`bound_ports`, read now when not given) and the system proxies' loopback ports
    (`system_proxies`, likewise), so neither is a way out round the proxy. Online with no proxy port, or with
    Arslan's own ports or the system proxies unknown, is offline: closed, not open. `network` and `proxy_port` go to the base as given, and `denied_ports` adds to the
    excluded ports (SBX-3p's and SBX-6p's harness pass them). `trust_service` (the user's setting
    `sandbox_system_certificates`, default off) grants macOS's certificate trust service in proxy mode only, the
    one thing it adds, as sandbox-runtime's `enableWeakerNetworkIsolation` does: Swift, Xcode's and Go's tools
    check certificates through it, and it fetches certificate data itself, round the proxy.
    `ipc_prefix` is None for product runs, which permits no POSIX IPC (gate 4, option b: a stock
    multiprocessing Pool is refused, SBX-measurement.md); the harness passes a per-run one to test the rule.

    SBX-5: the CAP6b folders (`cap6b_folders`, with `plugin_folder`) close like a protected path, so a work folder
    inside them is not reopened; the user's caches are never written, even inside a writable work folder; the
    one cache written is `cache` (Arslan's commands cache by default), and `peer_cache` is closed when given. An
    MCP server's cache is under its folder, in Arslan's data folder, which is protected here already.

    HOOK-2 (rule 1): `plugin_read`, one plugin's own folder, read-only for that plugin's hook. It must be an existing
    folder, a resolved real path strictly inside the CAP6b plugin root (the root itself is refused), holding no
    closed or protected path (the allow comes after their denies, so it would reopen them), or no profile is built
    (ValueError). Writes there stay denied, and every other plugin folder stays closed. Seatbelt matches real paths,
    so a symlink in this folder to another plugin's file is judged by where it points; a hard link is not: it is that
    file, inside this folder, and readable. The install (CAP7 / HOOK-3) must refuse hard links in plugin folders.

    HR-1b: `git_config_ok`, the git_config grant, lifts the config names (`run_later.GIT_CONFIG`) where
    the work folder's own walk reaches (`run_later.kernel_filters`), links, flags and ACLs still denied. Nothing else
    changes; never the outside floor. #1266 row 12: nothing is put back after the command any more.

    SBX-10: `walk_root`, for a sub-session's command, is its commander's workspace (pinned by `wrapper`): HR-1's walk
    and hooksPath read cover all of it (`run_later_folders(walk_roots=...)`), writes stay in `workspace`. The
    git_config lift stays in `workspace`, never the rest of `walk_root`.

    SBX-5b: `open_once`, one closed folder (an app's listed folder, `app_data_entry`) reopened read-only for this one
    command, set only by the user's click on that command's once-only `app_data` card and never stored. One
    `(allow file-read* (subpath <folder>))`, after the closed, app-data and protected denies and before the run-later,
    held, ancestor and link blocks; never a write. It must be an existing real folder at or inside a closed or app-data
    folder, neither inside nor holding a protected path, holding no other closed folder, and not inside a writable
    root, or no profile is built (ValueError, `_check_open_once`). Seatbelt matches real paths, so a link inside it is
    judged by where it points; a hard link is that file. The rule names the path as it was when the profile was built:
    a folder swapped there afterwards is reached only through this same path, and a sandboxed command can't write
    under it (it stays closed to writes), so a swap after the build only narrows what is read.

    S4b-0: `allowed`, the user's allowed folders (pinned by `wrapper`), are writable roots too, tagged ALLOWED. HR-1's
    walk and holds cover each like the work folder (the git_config lift stays in `workspace`), and `open_once` refuses
    a folder inside one. Unsafe ones raise ValueError (`_check_allowed`; one in a closed folder is refused, not
    reopened): no profile is built. None leaves the profile byte for byte as it was.

    `opens`, the protected places the user's click on this command's own card opened for it (`HOME_PROTECTED`): the last
    rules, writes only (its size and dates are seen, and its folders'), each by its own path, so nothing beside it, nor a
    link's target; it isn't moved, replaced or linked. A place that never opens, or one not on the list, raises ValueError.

    `also`, the folders of this command's `write_also` card (`write_also`, pinned by `wrapper`): writable roots tagged
    OPENED, before every deny, so what is closed or held inside one stays so, and each is walked for run-later files as an
    allowed folder is. The folder itself isn't moved, replaced or linked. One that never opens (`write_also.refusal`), and
    any in plan mode's profile or in verify's, raises ValueError: no profile is built.

    `account_lookup`: for run_command's commands, `_ACCOUNT_LOOKUP` too.

    v0.1.66, in every mode (`default_deny_profile(terminals=False)`): no other terminal is read, written or set; a pty
    the command opens itself is its own.

    B5 (v0.1.66): `read_only`, a command run in plan mode. The only writable root is `temp` (none without it), plus the
    base's devices: the work folder, the allowed folders and the commands cache are read, never written. Everything else is as above, so it
    denies more, never less; the caller makes it offline.

    D3 (v0.1.66-beta.4): `shared_tmp`, /tmp and /var/tmp writable (`shared_tmp()`), only for a run_command command
    (`wrapper`, when `private` is None). Off by default, so verify's run (#1188), a plugin's hook and every other caller
    keep the profile they had; with `private` it raises ValueError. `read_only` drops it as it drops every other root.

    #1188, #1190: every command is closed out of the per-user temp folder's roots (`close_private`), last: verify's
    root, the server's temp, and the runs' root but for `temp`, its own run's folder. `private`, a
    verify run's own area there: its profile leaves that area as the rest of this profile has it (#1190: flags and ACLs
    included; the cleanup clears them, `project_verify._remove_tree`). `workspace`, `temp` and `cache` must all be in it, or no profile is built (ValueError)."""
    if not all(opens_on_click(str(place)) for place in opens):
        raise ValueError(f"not places a click opens: {', '.join(map(str, opens))}")
    root = PLUGIN_FOLDER if plugin_folder is None else plugin_folder
    if plugin_read is not None and (root is None or _real(plugin_read) != plugin_read or not plugin_read.is_dir()
                                    or _real(root) not in plugin_read.parents):
        raise ValueError(f"not a plugin's own folder inside the plugin root: {plugin_read}")
    allowed, also = list(allowed), list(also)
    if also and (read_only or private is not None):
        raise ValueError("write_also: no folder opens in plan mode or in a verify run")
    for folder in also:
        why = ("it isn't there" if _real(folder) != folder or not folder.is_dir() else
               write_also.refusal(folder, _real(workspace), closed=closed))
        if why is not None:
            raise ValueError(f"write_also: {folder}: {why}")
    if private is not None and not all(p is not None and _inside(_real(p), [_real(private)])
                                       for p in (workspace, temp, cache)):
        raise ValueError(f"a verify run's work folder, temp and cache must be in its own area: {private}")
    if shared_tmp and private is not None:      # #1188: verify's run never writes the shared scratch
        raise ValueError("a verify run's profile doesn't open /tmp")
    roots = writable_roots(workspace, temp, cache, allowed, shared=shared_tmp, opened=also)
    # #1190 (PR 2): its folder's area by its own name, never resolved (`sandbox_profile._own_cache_area`)
    from server.services import run_temp
    own_cache = cache if cache is not None else run_temp.cache_area(workspace, temp)
    writable = [Path(r.path) for r in roots if r.tag != DEVICE]   # the base writes its own device list
    if read_only:                       # B5: read where it would write, write only in the run's temp
        readable = [*readable, *(Path(r.path) for r in roots if r.tag in (IN_SCOPE, ALLOWED, SHARED_CACHE))]
        writable = [_real(temp)] if temp is not None else []
    protected = [*default_protected(), *cap6b_folders(plugin_folder), *(unread_secrets() if unread else ())]
    others = _resolved([*app_data(), *([peer_cache] if peer_cache is not None else [])])
    shut = _resolved([*closed, *others])
    if allowed:
        _check_allowed(allowed, _real(workspace), [*protected, *restore_folders(), *others], _resolved(closed))
    if plugin_read is not None and any(p == plugin_read or plugin_read in p.parents for p in [*protected, *shut]):
        raise ValueError(f"a plugin's folder holding a closed or protected path: {plugin_read}")
    if open_once is not None:
        _check_open_once(open_once, writable, protected, shut)
    if network is None:
        network = NetworkMode.NONE if offline or proxy_port is None else NetworkMode.PROXY
    network = NetworkMode(network)
    if network in (NetworkMode.PROXY, NetworkMode.PORT_22):
        from server.services import sandbox_proxy
        bound = sandbox_proxy.listening_ports() if bound_ports is None else list(bound_ports)
        system = None if bound is None else (sandbox_proxy.system_proxies() if system_proxies is None
                                             else list(system_proxies))
        if system is None:              # #1149 review: the Mac's proxies unknown is offline, as Arslan's ports are
            network, proxy_port, denied_ports = NetworkMode.NONE, None, ()
        else:
            denied_ports = tuple(sorted({*sandbox_proxy.excluded_ports(bound, system, proxy_port=proxy_port or 0),
                                         *denied_ports}))
    if network != NetworkMode.PROXY:
        proxy_port = None
    if decided is not None:             # #1149 review: whether it went online, for what the model is told
        decided["online"] = network == NetworkMode.PROXY
    text = default_deny_profile(writable, protected, closed=shut, network=network, proxy_port=proxy_port,
                                denied_ports=denied_ports, ipc_prefix=ipc_prefix,
                                terminals=False,    # v0.1.66: no terminal but the ptys it opens itself
                                verify_own=private, own_run=temp, own_cache=own_cache)
    # The base closes `closed` and then `protected` last, over every grant. Reopen what lives inside a closed
    # folder (0.1.59: the work folder read and write, project folders read only), close the protected paths
    # again so a reopened folder can't uncover them, then let the saved copies be read (S2a-1 piece 5).
    # Sockets stay closed under all of them: the base allows only its listed sockets.
    after = Profile("deny")
    open_rw = [p for p in map(_real, writable) if _inside(p, shut)]
    # #1193: a project folder reopens only what the setting closes (Desktop, Documents, Downloads), never another app's
    # data or Arslan's peer cache, which are in `shut` too
    user_closed = _resolved(closed)
    open_r = [p for p in map(_real, readable) if _inside(p, user_closed) and p not in open_rw]
    after.allow_paths("file-read* file-write* file-map-executable", open_rw, file_or_folder)
    after.allow_paths("file-read* file-map-executable", open_r, file_or_folder)
    if open_rw or open_r:
        after.deny("file-read* file-write* file-map-executable", *(file_or_folder(_real(p)) for p in protected))
    # #1185 follow-up (F1): folders closed again after those grants, as each was spelt: a verify run's project inside a
    # closed folder is granted by its literal path, and the closed folders it holds (`~/Downloads` a link to
    # `proj/dl`) stay closed under that grant
    if closed_again:
        after.deny("file-read* file-write* file-map-executable", *(file_or_folder(_real(p)) for p in closed_again))
    if plugin_read is not None:             # HOOK-2: after every CAP6b deny, reads only
        after.allow("file-read*", subpath(plugin_read))
    if open_once is not None:               # SBX-5b: after every closed and protected deny, reads only, this command
        after.allow("file-read*", subpath(open_once))
    # SBX-5 §1c: the user's caches stay readable and are never written, even inside a writable work folder (~).
    # But for a tool's own folder in ~/Library/Caches that the click opened (`write_also`).
    after.deny("file-write*", *(f"(require-all {file_or_folder(p)} {' '.join(f'(require-not {subpath(o)})' for o in inside)})"
                                if (inside := [o for o in also if p in o.parents]) else file_or_folder(p) for p in shared_caches()))
    # SBX-5a (#772 review): nor are the folders above them moved or replaced, when a writable root holds them.
    # HR-1 (#813 review 6): nor the held run-later folders in the work folder and every folder above them.
    # #813 review 8: the walk never lists the user's closed folders nor the TCC home folders (`closed` is the user's
    # list, before Arslan's own data is added); it holds the held folders inside them by name.
    walk = [walk_root] if walk_root is not None else []
    # S4b-0: the work folder and each allowed root, each from its own root with the full depth budget, also when one
    # holds another or the walk root holds them (#881 reviews 1 and 2, `held_folders`). One walk, one set of caps.
    hold = run_later_folders([workspace, *allowed, *also], closed=closed, walk_roots=walk)
    (_TOO_LARGE.discard if hold.complete else _TOO_LARGE.add)(_real(workspace))  # this walk's root only (review 7)
    if hold.aliases:                                                             # #813 review 9, for `note`
        _ALIASED[_real(workspace)] = hold.aliases
    else:
        _ALIASED.pop(_real(workspace), None)
    # HR-1: nor the files that make something run later (git hooks and config, editor tasks, agent and package
    # settings, the work folder's core.hooksPath), after every grant and reopen. Raises when hooksPath can't be read.
    # #813 review 9: with no dependency exemption when the walk found an alias (or couldn't finish), and no new link
    # at a held name or held folder name.
    after.deny("file-write-create", *run_later.symlink_filters())
    # HR-1b: under the git_config grant the repository config names are left out; at a link's target they stay held.
    # SBX-10: the walk root's hooksPath is held too, and the lift stays inside `workspace`, where the guard looks.
    # S4b-0: so do the allowed roots: their hooksPath held and the exemption judged with them, no lift there.
    # #1267 review 5: and none in a private or closed folder in the work folder, which the lift's check skips.
    for filters in run_later.kernel_filters([workspace], aliased=hold.aliased, git_config_ok=git_config_ok,
                                            walk_roots=[*walk, *allowed, *also], closed=closed):
        after.deny("file-write*", *filters)
    after.deny("file-write*", *run_later.home_filters(Path.home()))      # LaunchAgents and login items, always
    # v0.1.66-beta.4 (the max review of #1303, P3): shell startup files and git's, fish's and ssh's per-user config,
    # always, the work folder at home included, as Claude Code's sandbox-runtime does; no hard link to one either.
    startup, anchored = run_later.home_startup_filters(Path.home(), [_real(p) for p in writable])
    after.deny("file-write* file-link", *startup)
    if anchored:                            # ~/.config: made freely, never moved aside (`home_startup_filters`)
        after.deny("file-write-unlink", *anchored)
    if git_config_ok:
        # HR-1b delta 2: no hard link to or from a config (`file-link` refuses both, measured), no flags or ACL on one.
        after.deny("file-link file-write-flags file-write-acl", *run_later.git_config_filters())
    if hold.at_targets:                     # #813 review 10: the held names at a link's real path
        after.deny("file-write*", *hold.at_targets)
    # #1267 review 6: under the git_config grant every private or closed folder inside the work folder, whose configs
    # stay held above and which the lift's check doesn't look in, is held in place too: renamed, it would leave both.
    # The folders inside it aren't (a repository moved out of it is lifted unchecked: SECURITY.md, review 7).
    private_kept = run_later.inside_private([workspace], closed) if git_config_ok else []
    held = held_ancestors(writable, [*protected, *shut, *shared_caches(), _verify_root(), SANDBOX_BIN, SANDBOX_PYTHON],
                          planted=cap6b_spellings(plugin_folder),
                          kept=[*hold.kept, *private_kept, *_beside_the_data()], links=arslan_links())
    if held:
        after.deny("file-write*", *map(literal, held))
    if hold.by_name:
        after.deny("file-write*", *hold.by_name)
    after.allow("mach-lookup", _MEMBERSHIP_SERVICE)    # v0.1.67: swiftc and xcrun (`_MEMBERSHIP_SERVICE`)
    if account_lookup:
        after.allow("mach-lookup", _ACCOUNT_LOOKUP)
    if trust_service and network == NetworkMode.PROXY:
        after.allow("mach-lookup", _TRUST_SERVICE)
    after.deny("process-exec", *_no_launchctl())     # v0.1.66: launchd's state is never changed from here
    after.deny("process-exec", *map(literal, map(Path, SILENT_TOOLS)))      # v0.1.69: their services are closed here
    after.allow_paths("file-read*", given_copies(copies), literal)
    # also with Arslan in a closed folder, and written from nowhere
    after.allow("file-read*", subpath(SANDBOX_BIN), subpath(SANDBOX_PYTHON))
    after.deny("file-write*", subpath(SANDBOX_BIN), subpath(SANDBOX_PYTHON))
    # v0.1.69: files that hold nothing but a sign-in, by name at any depth of the work folder: not read, nor given another
    # name (a move, a hard link) under which they could be. Written as before, so that a clone that brings one works.
    for folder in _resolved([workspace, *walk, *allowed, *also]):
        after.deny("file-read-data file-link file-write-unlink", *(
            f"(require-all {regex(run_later.pattern_regex(name))} {subpath(folder)})" for name in CLOSED_NAMES))
    items = _temporary_items()
    if items is not None:                   # v0.1.68: out of sight, so an atomic save goes beside its file; after every allow
        after.deny("file-read* file-read-metadata", literal(items))
    close_restores(after)                   # after every grant and reopen above
    close_private(after, own_run=temp, own_verify=private, own_cache=own_cache)  # #1188, #1190: the temp roots, but its own run or area
    close_trash(after)                      # #1162: after every grant and reopen above
    if also:        # a sign-in an install reads is read as before, and not written in an opened folder either
        after.deny("file-write*", *map(file_or_folder, unread_secrets()))
        # each stays where it is: moved, it would leave its rules behind
        after.deny("file-write-unlink file-link", *map(literal, also))
    after.allow_paths("file-write* file-read-metadata", opens, literal)     # `cp` and `touch` look at the file first
    if opens:                               # and at the folders on the way; a link there would be written through later
        home = Path.home().resolve()
        after.allow_paths("file-read-metadata",
                          sorted({above for p in map(Path, opens) for above in p.parents if home in above.parents}), literal)
        after.deny("file-write-unlink file-link", *map(literal, opens))     # written where it is: a sign-in moved out could be read
        after.deny("file-write-create", *(f"(require-all (vnode-type SYMLINK) {literal(place)})" for place in opens))
    return text + "".join(after.text().splitlines(True)[2:])        # its rules, without a second header


# ── the profile as a file (#813 review 11) ───────────────────────────────────
#
# sandbox-exec takes the profile as a file (`-f`), not as an argument (`-p`): a profile holding thousands of link
# targets is past ARG_MAX (1 MiB with the environment). sandbox-exec reads the file when it starts, before anything
# of the command runs. The file is made new (O_CREAT | O_EXCL | O_NOFOLLOW, 0600: a file or a link already at its
# path fails the start, and is never followed) in `PROFILE_FOLDER` inside Arslan's data folder, which every preset
# closes (commands, the outside floor, MCP servers; the folders above it held), so no sandboxed command, floored
# command or MCP server can change it between its writing and its reading. The run's own temp, ⓪Plan's first
# choice, is written by the run's other commands (a background one could rewrite a later command's profile before
# sandbox-exec reads it), and an MCP server's own folders by that server. The caller removes the file when the
# process has exited (or, for an MCP server, once it has answered), on every path (`remove_profile`).

PROFILE_FOLDER = "sandbox-profiles"


def profile_folder() -> Path:
    """Where the profile files are written: a 0700 folder of ours in Arslan's data folder (`_private_folder`)."""
    from server import config
    folder = _real(config.data_dir()) / PROFILE_FOLDER
    folder.parent.mkdir(parents=True, exist_ok=True)
    _private_folder(folder)
    return folder


def _profile_name() -> str:
    import secrets
    return f"{os.getpid()}-{secrets.token_hex(12)}.sb"


#: SBX-9: the roots each profile file was built from (`root_pin`), checked right before the spawn (`check_pins`) and
#: released after it (`release_pins`, or with the file, `remove_profile`).
_PINS: dict[str, list[root_pin.Pin]] = {}


def write_profile(text: str, kind: str = "") -> Path:
    """A new file holding `text`, for `sandbox-exec -f`. Raises (FileExistsError for anything already at its path, a
    link included) without following it; on a failed write the file is removed. `kind`: what its name begins with."""
    path = profile_folder() / f"{kind}{_profile_name()}"
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode())
    except BaseException:
        remove_profile(path)
        raise
    return path


def write_pinned(text: str, pins: list[root_pin.Pin]) -> Path:
    """SBX-9: `write_profile`, with the pins the text was built from going with the file. Released on a failure."""
    try:
        path = write_profile(text)
    except BaseException:
        root_pin.release(pins)
        raise
    _PINS[str(path)] = list(pins)
    return path


def check_pins(path) -> None:
    """SBX-9: right before the spawn, the roots the profile file at `path` was built from are still those folders.
    Raises `root_pin.Swapped`: the caller doesn't start the process (`root_pin.note`)."""
    if path is not None:
        root_pin.check(_PINS.get(str(path), ()))


def release_pins(path) -> None:
    """SBX-9: after the spawn, close the descriptors on the roots the profile file at `path` was built from."""
    if path is not None:
        root_pin.release(_PINS.pop(str(path), ()))


def remove_profile(path) -> None:
    """Remove a profile file; one already gone is fine. Its pins are released too."""
    if path is not None:
        release_pins(path)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def profile_path(argv) -> Path | None:
    """The profile file a sandbox-exec argv (a prefix, or an MCP server's args) carries with `-f`, or None."""
    argv = list(argv or ())
    if argv[:1] == [_SANDBOX_EXEC]:
        argv = argv[1:]
    return Path(argv[1]) if len(argv) >= 2 and argv[0] == "-f" else None


async def in_thread(build, *args, profile_of=None, **kwargs):
    """`build(*args, **kwargs)` (a wrapper, or `capability_sandbox.wrap`) in a thread, off the event loop. When the
    caller is cancelled while it runs, the thread still finishes, and the profile file it wrote is removed then (the
    cancel path). `profile_of` finds that file in the result (default: `profile_path`, for a prefix)."""
    import asyncio
    profile_of = profile_path if profile_of is None else profile_of
    future = asyncio.ensure_future(asyncio.to_thread(build, *args, **kwargs))
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        def drop(done) -> None:
            if not done.cancelled() and done.exception() is None:
                remove_profile(profile_of(done.result()))
        future.add_done_callback(drop)
        raise


def wrapper(workspace: Path, *, temp: Path | None = None, offline: bool = False, closed: list[Path] = (),
            readable: list[Path] = (), copies: list[Path] = (), proxy_port: int | None = None,
            trust_service: bool = False, git_config_ok: bool = False,
            walk_root: Path | None = None, open_once: Path | None = None,
            allowed: Sequence[Path] = (), read_only: bool = False, unread: bool = False,
            decided: dict | None = None, private: Path | None = None,
            closed_again: Sequence[Path] = (), opens: Sequence[Path] = (),
            also: Sequence[write_also.Folder] = (), account_lookup: bool = False) -> list[str] | None:
    """The sandbox-exec prefix for a command in `workspace`, or None where seatbelt
    is missing or cannot start (then the caller runs as before and says so). #813 review 11: `-f` and a profile file
    (`write_profile`) the caller removes (`remove_profile(profile_path(prefix))`) once the process has exited.
    Raises `run_later.TooManyLinks` past the link cap: the command doesn't start.

    SBX-9: the work folder, `temp` and the commands cache are pinned first (`root_pin`) and the profile is built from
    their pinned real paths only; the caller checks them right before the spawn (`check_pins`). Raises
    `root_pin.Swapped` when one isn't the folder it was: the command doesn't start.

    SBX-10: `walk_root` (a sub-session's commander's workspace) is pinned last and must hold the pinned work folder,
    or `root_pin.Swapped`: the command doesn't start (closed).

    SBX-5b: `open_once` goes to `commands_profile` as given (its ValueError propagates: the command doesn't start).

    S4b-0: each of `allowed` is pinned after them, like the work folder (`root_pin.Swapped` for a link or a swap), and
    goes to `commands_profile` by its pinned real path (its ValueError propagates).

    `also`: the folders the user's click on this command's `write_also` card opened: made first where they aren't there
    yet (`write_also.make`), then pinned like the work folder. `root_pin.Swapped` when one isn't what it was on the card.

    #1149 review: `decided`, when given, gets `online`: whether the profile lets it out through the proxy.

    #1188: `private`, a verify run's own area (`project_verify`): its commands cache is `private/cache` (made already,
    pinned like the shared one) instead of the shared one, and `commands_profile` leaves only that area open in
    verify's root."""
    if not _confines():
        return None
    from server.services import run_temp
    cache = run_temp.cache_area(workspace, temp) if private is None else Path(private) / "cache"    # #1190: its folder's
    if os.path.islink(cache):       # #1190 (PR 2) review: a link (a dangling one too) is never pinned past, nor granted
        raise root_pin.Swapped(cache, "is a link")
    allowed = list(allowed)
    made = write_also.make(also)
    pins = _pin_all([workspace, *([temp] if temp is not None else [])],
                    extra=[*([cache] if cache.exists() else []), *([walk_root] if walk_root is not None else []),
                           *allowed])
    extra = pins[len(pins) - len(allowed):]
    opened: list[root_pin.Pin] = []
    try:
        for folder in also:
            opened.append(write_also.pin(folder, made))
        walk = pins[len(pins) - len(allowed) - 1].path if walk_root is not None else None
        if walk is not None and walk != pins[0].path and walk not in pins[0].path.parents:
            raise root_pin.Swapped(walk_root, "doesn't hold the sub-session's folder")
        with root_pin.pinned([*pins, *opened]):
            text = commands_profile(pins[0].path, temp=pins[1].path if temp is not None else None, offline=offline,
                                    closed=closed, readable=readable, copies=copies, proxy_port=proxy_port,
                                    trust_service=trust_service, git_config_ok=git_config_ok, walk_root=walk,
                                    open_once=open_once, allowed=[p.path for p in extra], read_only=read_only,
                                    unread=unread, decided=decided, private=private, closed_again=closed_again,
                                    opens=opens, also=[p.path for p in opened], account_lookup=account_lookup,
                                    shared_tmp=private is None,          # D3: run_command's commands only
                                    cache=pins[2 if temp is not None else 1].path
                                    if private is not None and cache.exists() else None)
    except BaseException:
        root_pin.release([*pins, *opened])
        raise
    # #1182: a caller's carried pins (verify's literal grant) are checked right before the spawn with these
    return [_SANDBOX_EXEC, "-f", str(write_pinned(text, [*pins, *opened, *root_pin.carried_pins()]))]


def _pin_all(names, *, extra=()) -> list[root_pin.Pin]:
    """SBX-9: pin each of `names` and `extra`, in that order; on a refusal the ones pinned already are released."""
    pins: list[root_pin.Pin] = []
    try:
        for name in [*names, *extra]:
            pins.append(root_pin.pin(name))
    except BaseException:
        root_pin.release(pins)
        raise
    return pins


#: Every operation on a terminal device, by name: a deny must name the exact operation an allow names (S1 table, note 8).
#: #1079 review: `file-revoke` too, since revoke() on a tty the user owns hangs that terminal up.
_TERMINAL_OPS = "file-read* file-read-data file-write* file-write-data file-ioctl file-revoke"


#: v0.1.69: what a command outside the sandbox may still do with the network off, by operation: files, its own
#: processes, signals, memory shared with other processes, reading preferences and ptys. Everything not named is
#: refused, so what a later macOS adds is refused too. No new operation names: a profile naming one an older macOS
#: doesn't know wouldn't start.
_OFFLINE_OPERATIONS = ("file-read* file-write* file-map-executable file-link file-revoke file-ioctl",
                       "process* signal sysctl-read",
                       "ipc-posix* ipc-sysv* pseudo-tty user-preference-read")


def _network_off(rules: Profile) -> None:
    """v0.1.69: the start of the outside floor with the network off, an allow list on `(deny default)`. Refusing the
    command's own sockets wasn't enough: work it handed to something outside its profile kept the network. So it also
    can't look up a macOS service but the ones a command in the sandbox may (`mach_services`, `_MEMBERSHIP_SERVICE`)
    and `_ACCOUNT_LOOKUP` and `_PROCESS_LOOKUP` (none of them fetches or starts anything), open an app or a file in one, run
    `launchctl`, mount a disk or a network share, drive hardware (a serial device still opens for reading), or write or
    set a device but its own descriptors and terminals (`written_devices`).

    Not held: launchd itself still answers a program that asks it directly (it lists the jobs; whether it starts one
    that exists wasn't tried). And files stay as on the online floor, so nor is what another program does later with a
    file it wrote (a synced folder, a mounted share, a file that runs later). SECURITY.md says both."""
    for operations in _OFFLINE_OPERATIONS:
        rules.allow(operations)
    rules.deny("file-write* file-write-data file-ioctl file-revoke",
               f"(require-all {subpath('/dev')} (require-not (require-any {' '.join(written_devices())})))")
    rules.allow("mach-lookup", *mach_services(NetworkMode.NONE), _MEMBERSHIP_SERVICE, _ACCOUNT_LOOKUP, _PROCESS_LOOKUP)


def minimal_profile(*, offline: bool = False, copies: list[Path] = (), plugin_folder: Path | None = None,
                    run_later_in: Path | None = None, closed: list[Path] = (), no_launchctl: bool = False,
                    temp: Path | None = None) -> str:
    """S2a-1 piece 4 (decision U11): what a command the user let out of the sandbox, or one run with
    the sandbox off, still may not do — send Apple Events, reach the network when offline, read or
    write Arslan's own data, keys and Hands' folder (files and sockets). The user's secrets stay open:
    ssh, git push, gh and aws need them out here. The saved copies this conversation was given stay
    readable, file by file (piece 5). An approved plain osascript or `shortcuts run` runs with no
    wrapper at all (`task_service.unwrapped_once`): any seatbelt wrapper blocks Apple Events.

    HR-1: `run_later_in` (the work folder) is given when the command left the sandbox under this conversation's
    grant, with no click on its own card: then the files that make something run later stay unwritable, anywhere,
    as inside the sandbox (ruling 2: only that click lifts them). `closed` (the user's closed folders) only tells
    that walk which folders it never lists (#813 review 8); nothing is closed by it out here.

    v0.1.66 (the launchd gap, the user's decision of 2026-12-01): launchctl never starts here unless the user clicked
    this command's own card: under a stored grant (`run_later_in`) and under Full access's yes with no click
    (`no_launchctl`), as in the sandbox (`LAUNCHCTL`). A launchd override changes what runs later, as a LaunchAgent
    file does, and a build tool that runs launchctl itself isn't read as launchctl.

    v0.1.66 (the user's decision of 2026-12-02): under the same condition, no other terminal either. Another terminal's
    /dev/ttysN and the BSD ptys are denied by their exact operations (their metadata stays readable); a pty the command
    opens is its own, through the `com.apple.sandbox.pty` extension (as in the sandbox); nor revoke
    another terminal. Measured before: such a run read and wrote another terminal, and `stty -f` took it as its own
    terminal and revoked it when it exited. After the user's click the terminals stay open as before.

    No floor, the clicked one included, mints the pty extension (`_pty_issue_ops`, pty class only: measured, a run
    could otherwise issue one for the user's terminal, consume it and open it, and a token saved by a clicked run would
    reach later runs nobody clicked). Other classes, Mach and IOKit issuing stay open. Not held here: a token minted by
    the user's own unsandboxed software and handed in (consumed, it opens that terminal); `open x.command` (Terminal
    runs it with no profile); a terminal server's socket (tmux, screen, wezterm's or kitty's control socket).

    #1190: the per-user temp folder's roots are closed out here too (`close_private`): another run's folder, verify's
    areas and the server's own temp. `temp`, the command's run folder (its TMPDIR), stays its own.

    v0.1.69: `offline` holds the network itself, not only the command's sockets: the floor is then an allow list
    (`_network_off`, which says what it doesn't hold), and the `launchctl` program never starts, the user's click on
    this command's card or not, since a job it starts has the network; nor do the tools that don't say their service is
    closed (`SILENT_TOOLS`). The online floor is unchanged."""
    rules = Profile("deny" if offline else "allow")
    if offline:
        _network_off(rules)
    rules.deny("appleevent-send")
    if offline:
        rules.deny("network*")
    ours = [*(file_or_folder(p) for p in arslan_protected()), *restore_filters()]
    rules.deny("file-read* file-write*", *ours)
    rules.deny("network-outbound", *ours)
    # SBX-5 CAP6b: the skill and plugin folders are closed outside too (CAP6a); the user's secrets stay open.
    rules.deny("file-read* file-write*", *(file_or_folder(p) for p in cap6b_folders(plugin_folder)))
    # SBX-5a (#772 review): everything is writable out here, so every folder above those is held. HR-1 (#813 review
    # 6): with `run_later_in`, so are the held run-later folders in the work folder and every folder above them.
    # Only those (#813 review 7): the walk covers the work folder, so a held folder elsewhere on disk keeps its files
    # held by name (`kernel_filters` below matches at any depth) but is not held in place. #813 review 8: the walk
    # never lists the closed and TCC home folders; the held folders inside them are held by name.
    hold = run_later_folders([run_later_in], closed=closed) if run_later_in is not None else None
    if hold is not None:
        # #813 review 9: no dependency exemption when the walk found an alias, and no new link at a held name.
        rules.deny("file-write-create", *run_later.symlink_filters())
        for filters in run_later.kernel_filters([run_later_in], aliased=hold.aliased):
            rules.deny("file-write*", *filters)
        rules.deny("file-write*", *run_later.home_filters(Path.home()))   # LaunchAgents and login items
        if hold.at_targets:                 # #813 review 10: the held names at a link's real path
            rules.deny("file-write*", *hold.at_targets)
    if hold is not None or no_launchctl or offline:     # no click on this card (`LAUNCHCTL`), or v0.1.69: offline
        rules.deny("process-exec", *_no_launchctl())
    if offline:
        rules.deny("process-exec", *map(literal, map(Path, SILENT_TOOLS)))      # their services are closed here
    if hold is not None or no_launchctl:
        ttys = TTY_DEVICES[2]               # 2026-12-02: nor another terminal; a pty it opens is its own
        rules.deny(_TERMINAL_OPS, ttys, BSD_PTYS)
        rules.allow("file-read-metadata", ttys, BSD_PTYS)
        rules.allow(_TERMINAL_OPS, f'(require-all {ttys} (extension "com.apple.sandbox.pty"))')
    # #1079 review round 2: no floor mints the pty extension, the clicked one included (a token is path-bound and
    # lasts until restart, so one click could otherwise save tokens that later runs nobody clicked consume). Only the
    # pty class: macOS frameworks issue other classes to hand a file to an app (`open`, Quick Look, Shortcuts).
    issuing = _pty_issue_ops()
    if issuing:                        # "" where this macOS compiles neither form: minting stays open there
        rules.deny(issuing, _PTY_CLASS)
    held = held_ancestors([Path("/")], arslan_protected(), planted=cap6b_spellings(plugin_folder),
                          kept=[*(hold.kept if hold is not None else ()), *_beside_the_data()], links=arslan_links())
    if held:
        rules.deny("file-write*", *map(literal, held))
    if hold is not None and hold.by_name:
        rules.deny("file-write*", *hold.by_name)
    rules.allow_paths("file-read*", given_copies(copies), literal)
    # #1162: the Trash is closed out here too, last; the user's secrets stay open, the Trash Arslan moves them to doesn't
    close_private(rules, own_run=temp)      # #1188, #1190: the temp roots are closed out here too, but its run's folder
    close_trash(rules)
    return rules.text()


def given_copies(copies) -> list[Path]:
    """The saved copies a profile opens to read, by real path. #1156 (the audit's C): each must be a saved tool output,
    a regular file (`lstat`: not a link) directly in `tool_outputs.outputs_dir()`, which is inside Arslan's data, so a
    profile never opens another file there (a browser's launch folder among them). One that isn't raises ValueError;
    one gone since it was given is left out."""
    from server.services import tool_outputs
    folder = os.path.realpath(tool_outputs.outputs_dir())
    opened = []
    for copy in copies:
        try:
            held = os.lstat(copy)
        except FileNotFoundError:
            continue
        real = os.path.realpath(copy)
        if not stat.S_ISREG(held.st_mode) or os.path.dirname(real) != folder:
            raise ValueError(f"{copy} isn't a saved tool output")
        opened.append(Path(real))
    return opened


def outside_wrapper(*, offline: bool = False, copies: list[Path] = (),
                    run_later_in: Path | None = None, closed: list[Path] = (),
                    no_launchctl: bool = False, temp: Path | None = None) -> list[str] | None:
    """The sandbox-exec prefix with the minimal profile, or None where seatbelt cannot start (then a
    command outside the sandbox runs as before). As `wrapper`: `-f` and a file the caller removes; `TooManyLinks`
    past the link cap when it holds the run-later files. SBX-9: the work folder it holds them in is pinned, as in
    `wrapper` (`root_pin.Swapped`)."""
    if not _confines():
        return None
    pins = _pin_all([run_later_in] if run_later_in is not None else [])
    try:
        with root_pin.pinned(pins):
            text = minimal_profile(offline=offline, copies=copies, closed=closed,
                                   run_later_in=pins[0].path if pins else None, no_launchctl=no_launchctl,
                                   temp=temp)
    except BaseException:
        root_pin.release(pins)
        raise
    return [_SANDBOX_EXEC, "-f", str(write_pinned(text, pins))]


_PTY_CLASS = '(extension-class "com.apple.sandbox.pty")'
#: sandbox-exec's exit when it can't apply the profile or start the command (err(71) on 27.2.1): not a compile failure.
_APPLY_FAILED = 71
_pty_issue: str | None = None


def _pty_issue_ops() -> str:
    """The operations the floor's pty-class issue deny names (#1079 review round 2), or "" for no deny. The floor that
    ships is one this macOS compiled (#1079 audit, P1): probed once per process, the deny with both operations, then
    with `file-issue-extension` alone, then none. Both by default: measured, `file-issue-extension` alone leaves
    `sandbox_extension_issue_generic`, and a generic pty token opens the user's terminal. Neither form is confirmed
    back to the oldest release Arslan supports (macOS 11): where `generic-issue-extension` doesn't compile, generic
    minting stays open; where the `extension-class` filter or `file-issue-extension` doesn't either, all pty minting
    stays open (SECURITY.md). Its only caller in the product, `outside_wrapper`, runs in a thread (`in_thread`), so the
    probe's starts never block the loop.

    What counts (#1092 review; sandbox-exec on 27.2.1, read without running it: a compile failure is errx(65), a
    sandbox_apply or execvp failure err(71), a usage error 64). A profile with nothing added must start first (the
    control). After a passing control, exit 0 compiles, and any other normal exit but 71 is a definite compile failure
    (also on a macOS that doesn't use 65); 71, a timeout, an OSError or a death by signal can't tell. Where it can't
    tell, the run keeps both operations and nothing is cached, so the next floor probes again; that includes a control
    that can't tell (on 27.2.1 a seatbelt that can't start exits 71). One case keeps a form just seen failing: when the
    deny with both operations fails and the file form can't tell, the run keeps both, so that run's floor doesn't start
    (fails closed) rather than run with no issue deny, and the next floor probes again."""
    global _pty_issue
    if _pty_issue is not None:
        return _pty_issue
    both, file_only = "file-issue-extension generic-issue-extension", "file-issue-extension"
    if not (sys.platform == "darwin" and Path(_SANDBOX_EXEC).exists()):
        _pty_issue = both
        return both

    def compiles(line: str) -> bool | None:
        """True; False on a definite compile failure (read after a passing control); None when it can't tell."""
        try:
            done = subprocess.run([_SANDBOX_EXEC, "-p", f"(version 1)(allow default){line}", "/usr/bin/true"],
                                  capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode == 0:
            return True
        return None if done.returncode < 0 or done.returncode == _APPLY_FAILED else False
    # Probe-timeout follow-up (#1079 audit): only a definite compile failure downgrades.
    if compiles("") is not True:
        return both                                 # the control can't tell: keep both, cache nothing
    for ops in (both, file_only):
        verdict = compiles(f"(deny {ops} {_PTY_CLASS})")
        if verdict is None:
            return both
        if verdict:
            _pty_issue = ops
            break
    else:
        _pty_issue = ""
    if _pty_issue != both:      # one line, so a report can tell an older macOS from a probe that timed out
        _log.warning("the outside floor's pty issue deny on this macOS: %s",
                     _pty_issue or "neither form compiles; pty minting stays open")
    return _pty_issue


def available() -> bool:
    """Whether commands run in the sandbox here. An open answer counts as yes: a command is judged and started as confined,
    and where the sandbox can't start after all, `sandbox-exec` ends before the command does anything
    (`terminal_exec.NOT_STARTED`). Only a definite no is "no sandbox": the test ran and came back with an error (it can't
    nest inside another sandbox, for one), or there is nothing to test (`_testable`). Never waits for the test."""
    carried = _CARRIED.get()
    return carried if carried is not None else _available is not False and _testable()


def sure() -> bool:
    """The test has started the sandbox here."""
    return _available is True


@contextlib.contextmanager
def one_answer():
    """One tool call keeps the answer it began with, from its gate to its command's start: what was judged as confined is
    started through `wrapper` or not at all, whatever the test says meanwhile."""
    token = _CARRIED.set(_available is not False and _testable())
    try:
        yield
    finally:
        _CARRIED.reset(token)


def _confines() -> bool:
    """Whether a command starting now is confined: as its call began, and also where the test has started the sandbox
    since then, unless he clicked a card that said it runs without one."""
    return available() or _CARRIED.get() is False and sure() and not CLICKED.get()


def _testable() -> bool:
    return sys.platform == "darwin" and Path(_SANDBOX_EXEC).exists()


#: What the names of the start test's own profile files begin with, and its time limit.
_START_TEST = "start-test-"
_START_TEST_S = 10


def _starts(begun=lambda child: None) -> bool | None:
    """Start the real commands profile (SBX-3), for a scratch working folder, so a profile this macOS can't start reads as
    no sandbox. None is no answer: out of time, it couldn't be started at all (too many processes, no folder to write
    in), or killed by a signal. `begun` is given the process, to end it sooner."""
    path = None
    try:
        with tempfile.TemporaryDirectory(prefix="arslan-sandbox-probe-") as scratch:
            path = write_profile(commands_profile(Path(scratch)), _START_TEST)     # as commands start (`-f`, review 11)
            child = subprocess.Popen([_SANDBOX_EXEC, "-f", str(path), "/usr/bin/true"], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                begun(child)
                code = child.wait(_START_TEST_S)
            finally:
                child.kill()                    # one that has ended is left alone
                with contextlib.suppress(subprocess.TimeoutExpired):
                    child.wait(1)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        remove_profile(path)
    return None if code < 0 else code == 0


#: How long after each test the next one starts, in seconds; the last from then on.
_AGAIN_S = (5, 15, 60, 300)


class _Asking(threading.Thread):
    """The one thread that tests: at once, then at `_AGAIN_S` until the sandbox started. After an error too: its cause can
    pass. `changed` is called, in this thread, when what the windows show about it is no longer right."""

    def __init__(self, changed):
        super().__init__(name="sandbox-start", daemon=True)
        self.changed, self.poke, self.stopped, self.child = changed, threading.Event(), False, None

    def begun(self, child) -> None:
        self.child = child
        if self.stopped:
            child.kill()

    def end(self) -> None:
        """The process of a test under way ends too, and its thread is given a moment to remove its files."""
        self.stopped = True
        self.poke.set()
        if self.child is not None:
            self.child.kill()
        if self.is_alive():
            self.join(1)

    def run(self) -> None:
        global _available
        with contextlib.suppress(Exception):            # what a server that was killed during a test left behind
            for left in profile_folder().glob(f"{_START_TEST}*"):
                remove_profile(left)
        for wait in chain(_AGAIN_S, repeat(_AGAIN_S[-1])):
            try:
                answer = _starts(self.begun)
            except Exception:  # noqa: BLE001 — a fault of Arslan's own is no answer, and never the end of the tests
                _log.warning("the sandbox's start test failed", exc_info=True)
                answer = None
            if self.stopped:
                return
            if answer is not None and answer is not _available:
                shown, _available = _available is not False, answer
                _log.info("the sandbox starts here: %s", answer)
                if shown is not answer:
                    with contextlib.suppress(Exception):       # a window's notice never ends the tests
                        self.changed()
            if answer:
                return
            self.poke.wait(wait)
            self.poke.clear()
            if self.stopped:
                return


_asking: _Asking | None = None


def start_asking(changed) -> None:
    """With the server. Nothing where there is nothing to test. Without a thread the answer stays open."""
    global _asking
    if not _testable() or _available is True:
        return
    stop_asking()
    _asking = _Asking(changed)
    try:
        _asking.start()
    except RuntimeError:
        _log.warning("no thread for the sandbox's start test", exc_info=True)


def stop_asking() -> None:
    global _asking
    if _asking is not None:
        _asking.end()
        _asking = None


def ask_now() -> None:
    """A command's sandbox didn't start: test now, not at the next turn."""
    if _asking is not None:
        _asking.poke.set()


def stopped_by_sandbox(result: dict) -> bool:
    """A sandboxed run that failed with EPERM, with a certificate check the closed trust service failed
    (`trust_check_failed`), or on the local proxy's refusal (`proxy_refused`); or one whose here-document bash couldn't
    write (`heredoc_refused`). Only a run that failed (exit code not 0): a here-document's line at exit 0 gets its note
    from `terminal_exec.explain` and stays a success (the cloud audit of #1303: the line may only be quoted). Heuristic
    on purpose (Codex does the same): a false positive only adds a note the model can ignore."""
    if result.get("sandbox") != "workspace" or result.get("ok") or result.get("exit_code") in (0, None):
        return False
    return (bool(_DENIED.search(f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"))
            or trust_check_failed(result) or proxy_refused(result) or heredoc_refused(result))


#: D3 (v0.1.66-beta.4): bash's line when it can't write a here-document's temp file (3.2: "here document", 5.x:
#: "here-document"). bash 3.2 ignores $TMPDIR for them (`terminal_exec._run`), and the command goes on without the
#: document's text, so the line can still exit 0: then `explain` adds the note and the run stays a success (its output
#: may only quote the line); a failed run is a sandbox stop. bash's own line starts a line of stderr, after the shell's
#: name and "line N:" if any, so a line that quotes it after other text (grep's `file:3:`, a log) is not it.
_HEREDOC_REFUSED = re.compile(r"^(?:[^\s:]*sh: )?(?:line \d+: )?cannot create temp file for here[- ]document",
                              re.I | re.M)
HEREDOC_NOTE = (" bash writes a here-document (<<) to a temp file in /tmp, /var/tmp or the current folder, never in "
                "$TMPDIR, and none of those could be written here, so the command ran without the document's text. "
                "Pass the text another way: printf '%s\\n' '...' | python3 -, or write it to a file in $TMPDIR with "
                "printf and run that file.")


def heredoc_refused(result: dict) -> bool:
    """D3: a sandboxed run whose stderr has bash's own line that it couldn't write a here-document's temp file, at any
    exit code (`stopped_by_sandbox` counts it only for a failed run)."""
    return result.get("sandbox") == "workspace" and bool(_HEREDOC_REFUSED.search(str(result.get("stderr") or "")))


#: SBX-6a (#668 ruling): the local proxy's refusal of a destination the sandbox keeps closed (`sandbox_proxy.DENIED`
#: and every other 403 there; v0.1.69: by the words they all begin with). Python prints its reason, and curl
#: without -f its body; curl and git print a refused CONNECT by its code only, which is enough because only those
#: refusals are a 403 from the proxy. A plain-http refusal under curl -f reads like any server's 403 and is not counted
#: (its run's note still names the host: `net_policy.Run.denied`).
_PROXY_REFUSED = re.compile(r"Forbidden by Arslan's sandbox: |CONNECT tunnel failed, response 403\b|"
                            r"Received HTTP code 403 from proxy after CONNECT")


def proxy_refused(result: dict) -> bool:
    """A sandboxed online run whose output carries the local proxy's refusal, whatever the exit code."""
    if result.get("sandbox") != "workspace" or result.get("offline"):
        return False
    return bool(_PROXY_REFUSED.search(f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"))


#: SBX-6a: the certificate errors a tool prints when Security.framework can't reach the trust service (URLSession
#: and Swift, Xcode's tools, Go on macOS, v0.1.71: rustup and other Rust programs), which only the user's setting opens
#: (`_TRUST_SERVICE`). Rust's own words for a site's fault (`invalid peer certificate: Expired`) carry no OSStatus.
_TRUST_SERVICE_FAILED = re.compile(r"NSURLErrorDomain[^\n]*-120[0-6]|NSURLErrorServerCertificate|"
                                   r"kCFStreamErrorDomainSSL|errSSL[A-Za-z]+|SecTrust[A-Za-z]*(?:Evaluate|failed)|"
                                   r"x509: OSStatus -?\d+|invalid peer certificate: [^\n]*OSStatus -\d+|"
                                   r"The certificate for this server is invalid", re.I)
#: v0.1.66-beta.4: and the ones Apple's /usr/bin/curl (exit 60) and the Command Line Tools' or Xcode's python3 print.
#: SBX-6a assumed their own CA bundles; measured on beta.3, both check certificates through macOS's
#: `com.apple.TrustEvaluationAgent`, closed then, so every HTTPS fetch of theirs failed here with no note.
#: `sandbox_profile.SYSTEM_MACH_SERVICES` opens that agent online now; these still read as a possible cause.
_TRUST_FAILED = re.compile(_TRUST_SERVICE_FAILED.pattern + r"|SSL certificate problem|CERTIFICATE_VERIFY_FAILED", re.I)


def trust_check_failed(result: dict) -> bool:
    """A sandboxed online run whose certificate check failed, in any of the tools' wordings (`_TRUST_FAILED`)."""
    if result.get("sandbox") != "workspace" or result.get("ok") or result.get("offline"):
        return False
    return bool(_TRUST_FAILED.search(f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"))


def trust_service_failed(result: dict) -> bool:
    """`trust_check_failed` in Security.framework's own wordings only: the failures the user's setting can fix, so the
    only ones its card is offered for (`trusted_devices.offer`). curl's and Python's go through the agent that is
    open online already, so their failure is likely the site's certificate: no card for a switch that won't help."""
    return trust_check_failed(result) and bool(
        _TRUST_SERVICE_FAILED.search(f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"))


#: v0.1.69: a program that says only that it couldn't connect to an https site, on one line with its address (Next.js's
#: build, fetching a font: "There was an issue establishing a connection while requesting https://…"). Where the proxy
#: had let that site through in the same run, the closed trust service may be why: with the user's setting on, the
#: same build passed. The words can't tell it from an ordinary network failure, so it is said as a possibility, with no
#: card. A line that names another cause isn't one.
_CANT_CONNECT = re.compile(r"\b(?:issue|error|fail(?:ed|ure)?|unable|cannot|can.t|couldn.t|could not)\b"
                           r"[^\n]{0,80}?\bconnect(?:ion|ing)?\b[^\n]{0,80}?\bhttps://([^\s/'\"`<>()]+)([^\n]*)", re.I)
_CONNECT_CAUSE = re.compile(r"timed? ?out|\breset\b|\brefused\b|\bresolve\b", re.I)
MAYBE_CERTIFICATE_NOTE = (
    "Arslan let the connection to {site} through, but the program says it failed. That may be the sandbox, which closes "
    "macOS's trust service (trustd): some programs check a site's certificate through it. It may also be an ordinary "
    "network failure. "
    "If the tool can use certificates of its own, by a variable or an option, try that. Otherwise the user can allow it "
    "in Settings (\"Allow system certificate checks in the sandbox\").")


def maybe_certificate(result: dict, reached: set[str]) -> str | None:
    """The site of `reached` (what the proxy opened in this run) that a sandboxed run's output says it couldn't connect
    to (`_CANT_CONNECT`), at any exit code; None also where it names a certificate (`trust_check_failed` has it)."""
    from server.services import net_policy
    text = f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"
    if result.get("sandbox") != "workspace" or result.get("offline") or _TRUST_FAILED.search(text):
        return None
    return next((site for said in _CANT_CONNECT.finditer(text) if not _CONNECT_CAUSE.search(said[0])
                 and (site := net_policy.normalize(said[1])) in reached), None)


#: HR-1 (#813 review 4): what may be a path in a line of git's, in any language. git translates its words (LANG,
#: LC_ALL) but never a path, so a run of characters that are none of white space, quotes, brackets, colons, commas and
#: semicolons, ASCII or full width (git's Chinese messages put a full-width colon right after a path), is a candidate.
_WIDE = "".join(map(chr, (0x2018, 0x2019, 0x201A, 0x201C, 0x201D, 0x201E, 0x00AB, 0x00BB, 0x2039, 0x203A, 0x300C,
                          0x300D, 0x300E, 0x300F, 0xFF08, 0xFF09, 0xFF1A, 0xFF0C, 0xFF1B, 0x3001, 0x3002)))
_PATH_RUN = re.compile("[^\\s'\"`()\\[\\]<>{}:,;" + _WIDE + "]+")
_GIT_WORD = re.compile(r"(?<![\w.-])git(?![\w.-])")


def _is_git(command: str) -> bool:
    """The command runs git, by its text or by the reader's words (quotes removed). Generous on purpose: a word `git`
    anywhere counts, since a false positive only adds a note."""
    if _GIT_WORD.search(command):
        return True
    from server.services import shell_grammar
    reading = shell_grammar.read(command)
    return reading.understood and any(os.path.basename(word) == "git" for words in reading.commands for word in words)


def _held_for_git(token: str, folder: Path, root: Path, target: Path | None) -> bool:
    """`token`, a path git printed (relative to the work folder or the repository's top, or absolute), names a file
    the kernel holds: a run-later name by the work folder's root rule (`.git/config`, `.git/hooks/...` and the work-tree
    names among them), or the work folder's `core.hooksPath` target or a file in it."""
    if run_later.matches(Path(os.path.normpath(os.path.join(folder, token))), root):
        return True
    if target is None:
        return False
    held = os.path.normpath(target)
    return any((path := os.path.normpath(os.path.join(base, token))) == held or path.startswith(held + os.sep)
               for base in (folder, *folder.parents))


def _refused_tokens(result: dict) -> list[str]:
    """What may be a path in a run's refusal lines, on either stream."""
    lines = [line for stream in (result.get("stderr") or "", result.get("stdout") or "")
             for line in stream.splitlines() if _DENIED.search(line)]
    return [t for line in lines for t in (run.rstrip(".") for run in _PATH_RUN.findall(line)) if t.strip(".")]


def git_refused_paths(result: dict, *, command: str, cwd: Path, hold: bool = False,
                      any_program: bool = False) -> list[str]:
    """HR-1 (#813 reviews 4 and 5): the held paths a git command's refusal lines name, whatever the exit code. A line
    counts only when it carries the EPERM text (`_DENIED`) and names a file the kernel holds from git; on stdout as well
    as stderr (`2>&1`). checkout and switch exit 0 with a held tracked file left as it was; a tracking checkout, `push
    -u` and `--set-upstream-to` exit 0 with the upstream unsaved (`.git/config`). git translates its own words (LANG,
    LC_ALL) but not the path, and macOS doesn't translate strerror, so "Operation not permitted" ends the line in
    every language git speaks. Without that text a held path is only named (a hook printing its own path, a hint, a
    pathspec error, a diff), not refused. In the workspace sandbox, and under the outside floor when it holds them
    (`hold`: let out under this conversation's grant with no click on its own card). `any_program` (v0.1.69): also of a
    command that doesn't name git, which a script or a build tool may have called."""
    where = result.get("sandbox")
    if not (where == "workspace" or (where == "outside" and hold)):
        return []
    tokens = _refused_tokens(result)
    if not tokens or not (any_program or _is_git(command)):
        return []
    folder = Path(os.path.abspath(cwd))
    try:
        target = run_later.hooks_path(folder)
    except OSError:
        target = None           # only a note: the profile itself failed closed on this already
    root = _real(folder)
    return [token for token in tokens if _held_for_git(token, folder, root, target)]


#: v0.1.69: what the model reads when a refusal line names a file of `folder_signins.CLOSED_NAMES`, and how to go on
#: where no other note says it. Fixed texts: the program's own line says which file it was.
SIGN_IN_KEPT_NOTE = ("`.netrc`, `.pypirc` and `.git-credentials` files hold only sign-ins, so the sandbox lets no command read, "
                     "move or delete one: the file named above was kept as it was, and what this command does isn't complete "
                     "there, even if it exited 0.")
SIGN_IN_KEPT_WAY = ("If it's needed, run what is missing (after a branch switch, `git restore` of that file: the same switch "
                    "again changes nothing) with outside_sandbox: true and a short why, which the user reads before "
                    "deciding, or tell the user.")


def sign_in_kept(result: dict, cwd: Path) -> bool:
    """A refusal line of a run in the sandbox names such a file, whatever the program and the exit code: `git checkout`
    leaves the old file in place and ends with 0. Not the ones at the home folder's top, which `_what_was_refused` names."""
    if result.get("sandbox") != "workspace":
        return False
    homes = {str(Path.home()), os.path.realpath(Path.home())}
    paths = [os.path.normpath(os.path.join(os.path.abspath(cwd), os.path.expanduser(t))) for t in _refused_tokens(result)]
    return any(os.path.basename(path).casefold() in CLOSED_NAMES and os.path.dirname(path) not in homes for path in paths)


def git_refused(result: dict, *, command: str, cwd: Path, hold: bool = False) -> bool:
    """`git_refused_paths` names one. Heuristic on purpose: a false positive only adds a note."""
    return bool(git_refused_paths(result, command=command, cwd=cwd, hold=hold))


#: HR-2b: conversations where git's refusal lines named a held file and the tree may be partly updated (terminal_exec
#: `explain`); their next `git add` or `git commit` asks first (command_gate._git_refused_card). In memory: a restart
#: forgets them.
GIT_REFUSED_IN: set[str] = set()


def git_setup_failed(result: dict, held: list[str]) -> bool:
    """HR-1 (#813 review 5): a git step that failed outright on the repository's own config or hooks only (clone,
    init, `remote add`, a `git config` write): a non-zero exit, and every held path git named is inside a `.git` folder.
    Nothing in the work tree moved, so the ordinary stop note (or, under the floor, the floor's) fits it, not the git
    note's partly updated tree."""
    # HR-1b: `.git` as a whole path component, case folded as APFS folds it; never a substring (`.gitmodules`).
    return bool(held) and not result.get("ok") and all(
        any(part.casefold() == ".git" for part in Path(token).parts) for token in held)


def _hooks_of_a_new_repository(token: str, cwd: Path) -> bool:
    """`token` is the `.git/hooks` folder itself, as git names it, by its whole path, when it can't copy its template
    into a repository it is making. That comes before git writes HEAD, and what a failed clone made is removed, so
    where a HEAD is, the repository isn't new."""
    if not token.rstrip("/").casefold().endswith("/.git/hooks"):
        return False
    bases = {os.path.abspath(cwd), os.path.realpath(cwd)}
    whole = [token] if os.path.isabs(token) else [      # or what is left of it after the last space in the work folder's
        base + token[len(last):] for base in bases if (last := base.split()[-1]) != base and token.startswith(last + "/")]
    return bool(whole) and not any(os.path.lexists(os.path.join(os.path.dirname(os.path.normpath(path)), "HEAD"))
                                   for path in (*whole, *(os.path.join(base, token) for base in bases)))


def git_config_only(held: list[str], cwd: Path) -> bool:
    """HR-1b: every held path git named is a repository config file (`run_later.GIT_CONFIG`), which this
    conversation's git_config grant would let git update. v0.1.69: or the hooks folder of a repository git was making,
    the first thing a refused `init` or `clone` names; under the grant git makes none (`terminal_exec.GIT_CONFIG_ENV`).
    Only in the work folder: the grant opens no other."""
    root = os.path.realpath(cwd).rstrip("/") + "/"
    paths = {token: os.path.normpath(os.path.join(os.path.abspath(cwd), token)) for token in held}
    return bool(held) and all(os.path.realpath(path).startswith(root) and (
        run_later.is_git_config(path) or _hooks_of_a_new_repository(token, cwd)) for token, path in paths.items())


#: HR-1b: what a refusal on the repository's config only adds, in the sandbox without the grant.
GIT_CONFIG_HINT = (" If git needed to update this repository's settings (.git/config: an upstream, a remote, "
                   "user.name), or a tool to clone what it needs into this folder (Swift's packages), call run_command "
                   "again with git_config: true and a short why: the user is asked once "
                   "for this conversation, for git or for the one other program the command runs. A command that runs "
                   "two of them, sets a variable, writes a file with > or holds inline code is asked for each time; "
                   "`git push -u origin NAME` alone, the branch written out, isn't. "
                   "Under it a command can set any setting there, including ones that name programs git runs later "
                   "(hooks, editors, filters, aliases), and nothing is put back.")


def git_note(*, git_config: bool = False) -> str:
    """HR-1 (#813 review 4): what the model reads when `git_refused` holds, in the sandbox or under the outside floor,
    at any exit code, except for a setup step that failed outright (`git_setup_failed`). Not the stop note: running it again outside the sandbox doesn't help (the floor holds these files
    too, and only the user's click on that command's own card lifts it), so it ends with the user, not outside_sandbox.
    `git_config` (HR-1b): the refusal was on the repository's config only, in the sandbox with no grant yet, so the
    note offers the grant (GIT_CONFIG_HINT)."""
    return ("Commands can't change files that make something run later (git config or hooks, editor or agent "
            "settings), and git needed to change some of them here, so it didn't update them, even if it exited 0: "
            "an upstream, remote or setting may not have been saved, and a tracked file may have kept its old "
            "content, leaving the work tree partly updated. Check `git status`, tell the user which files or settings "
            "weren't updated, and don't commit over them (a `commit -a` now would undo that change)."
            + (GIT_CONFIG_HINT if git_config else ""))


def links_note(workspace: Path) -> str:
    """#813 review 11: the stop note when the walk saw more links at held names than `run_later.WALK_LINKS`: no
    profile was built, so the command didn't start."""
    return (f"The sandbox didn't start this command: the working folder ({workspace}) has more than "
            f"{run_later.WALK_LINKS:,} links at the names of files that make something run later (git hooks and "
            "config, editor tasks, agent and package settings), too many for Arslan to protect, so no command starts "
            "in the sandbox there. Nothing ran. Tell the user: removing those links, or working in a smaller folder, "
            "lets commands run again.")


def refused_outside(result: dict) -> bool:
    """A command under the minimal outside profile that failed with EPERM (piece 4)."""
    return bool(_DENIED.search(f"{result.get('stderr') or ''}\n{result.get('stdout') or ''}"))


def note(workspace: Path, closed: list[Path] = (), *, trust: bool = False, proxy: bool = False,
         git_config: bool = False, read_only: bool = False, terminal: bool = False, refused: str = "",
         temp: str | None = None, opens: Sequence[str] = (), offered: Path | None = None) -> str:
    """`git_config` (HR-1b): git was refused on the repository's config only, so the note offers the grant.
    `read_only` (B5): a plan-mode command, which writes only in the run's temp folder and can't leave the sandbox: the
    note says so, offers neither, and the plan-mode note follows it (`terminal_exec.explain`).
    S1-R1 (run 766's note): `refused`, the run's output, names what the sandbox refused when it can: a here-document
    bash couldn't write (D3), or a credential folder from `_SECRETS` (and the tool whose sign-in it holds,
    `SECRET_TOOLS`). `temp`, the run's own temp folder, is named where the command may write.
    `opens`: the protected places the user's click opened for this command; it was refused all the same. `offered`
    (`write_also.offer`): the folder it was refused in, which a card can open; leaving the sandbox isn't named then, nor
    where it was refused a file that has a way of its own (`held_file`)."""
    refused = with_tilde(refused)
    if read_only:
        return ("The sandbox stopped this command: in plan mode commands write only in the run's temp folder "
                + (f"({temp}, $TMPDIR)" if temp else "($TMPDIR)") + ", not even /tmp, and "
                f"cannot read {CANT_READ}." + _closed_line(closed)
                + (HEREDOC_NOTE if _HEREDOC_REFUSED.search(str(refused or "")) else "")
                + " Find a way that works inside it if there is one.")
    shut = _closed_line(closed)
    if proxy:
        head = ("The sandbox stopped this command: its network goes through Arslan's proxy, which refused a local or "
                "non-public destination (this Mac, the local network or a link-local address).")
    else:
        head = ("The sandbox stopped this command: commands may write only inside the working folder "
                f"({workspace}), this run's temp folder (" + (f"{temp}, $TMPDIR" if temp else "$TMPDIR") + "), /tmp, "
                f"/var/tmp and Arslan's commands cache, and cannot read {CANT_READ}." + shut
                # HR-1: for these, not outside_sandbox.
                + " Commands also can't change files that make something run later (git hooks and config, "
                "editor tasks, agent and package settings), even in the working folder: if that is what it "
                "changed, use write_file, which asks the user, or tell the user what to change."
                + (GIT_CONFIG_HINT if git_config else ""))
        if too_large_to_map(workspace):
            # #813 review 7: true under HR-1 alone (git init and clone fail in every sandboxed folder); HR-1b revisits.
            head += (" This working folder is too large to map, so Arslan holds the folders those files live in "
                     "(such as .git and .vscode) by name everywhere in it.")
        if aliased := aliases_in(workspace):
            # #813 review 9: why a dependency's own editor or hook files are refused in this run.
            names = ", ".join(os.path.relpath(p, _real(workspace)) for p in aliased[:5])
            head += (f" Here some of them link out of their folder ({names}), so they are held inside dependency "
                     "folders (node_modules) too in this run.")
    return (head + _what_was_refused(refused, temp, opens, _real(workspace))
            + (" This looks like a failed certificate check. If the site's certificate is valid, the sandbox may be "
               "why: it closes macOS's trust service (trustd), which Swift, URLSession, Xcode's tools and Go use, "
               "unless the user allows it in Settings (\"Allow system certificate checks in the sandbox\")."
               if trust else "")
            + " Find a way that works inside it if there is one."
            # #1072 review: another terminal refused (`terminal`, TERMINAL_NOTE follows): no offer to leave the sandbox
            + ("" if terminal else WRITE_ALSO_WAY.format(folder=offered) if offered else "" if held_file(refused, opens, _real(workspace)) else
               " If it really has to run outside, run it again with outside_sandbox: true and a "
               "short why, which the user reads before deciding. That starts it over from the beginning, and whatever "
               "it already did stays.")
            + " Otherwise tell the user what you needed.")


#: The way named first where a folder can open: the command stays in the sandbox.
WRITE_ALSO = "run the same command again with write_also:"
#: The folder is what the command printed: in quotes, and said to be that.
WRITE_ALSO_WAY = (" If it has to write in \"{folder}\" (the command's own output names it), " + WRITE_ALSO + " [\"{folder}\"] and a short why: it "
                  "stays in the sandbox, and the user is asked to open that folder for it. A tool that writes all over its "
                  "own folder needs that folder named, not one in it. That starts it over from the beginning, and whatever "
                  "it already did stays.")


#: S1-R1 (run 766): whose sign-in each credential folder of `_SECRETS` holds, for the note. Keyed by `_SECRETS`' own
#: entries (a test holds every key to it), so there is one list of what is closed; an entry with no tool here is named
#: as a sign-in or a secret.
SECRET_TOOLS = {".ssh": "ssh", ".aws": "aws", ".config/gcloud": "gcloud", ".kube": "kubectl",
                ".docker/config.json": "docker", ".netrc": "curl, git and others", ".npmrc": "npm", ".pypirc": "twine",
                ".config/gh": "gh", ".git-credentials": "git", ".azure": "az", ".config/rclone": "rclone",
                ".rclone.conf": "rclone", ".s3cfg": "s3cmd", ".boto": "gsutil", ".gsutil": "gsutil"}


#: How a protected place that opens is written from the sandbox (`HOME_PROTECTED`).
PLACE_NOTE = (" To write it, name it by its whole path (`> ~/.name`, `>> ~/.name`, `cp file ~/.name`) in a command of its "
              "own, without `source`, `eval` or a script beside it: the user is asked, and their click opens it for that command.")
#: What the model reads when the user's click opened the place and the command was refused all the same.
OPENED_NOTE = (" The user opened {places} for this command, for writing only and by that name only. It still fails when the "
               "command reads the file first, writes a new file beside it, moves or replaces it, or when "
               "the name is a link to another file.")


#: For a file with a way of its own, after `PLACE_NOTE`: what stopped is most often a whole installer.
SWITCH_NOTE = (" An installer usually has a switch to leave such files alone (see its --help): run it again with that one, "
               "then change the file on its own as said above.")


#: macOS's own mktemp, called by its path (`SANDBOX_BIN` has the one a command finds by name).
_MKTEMP_REFUSED = re.compile(r"^mktemp: mk\w+ failed on ((?:/private)?/var/folders/[^/\s]+/[^/\s]+/T)/[^\n]*: Operation "
                             "not permitted$", re.M)
MKTEMP_NOTE = (" {folder}, macOS's temp folder for this user, is closed to sandboxed commands, and /usr/bin/mktemp called "
               "by its path without a template writes there whatever TMPDIR says. Call plain `mktemp`, or give it a template "
               "(`/usr/bin/mktemp \"$TMPDIR/name.XXXXXX\"`); in a script that isn't yours, change a copy of it.")


def with_tilde(output: str) -> str:
    """`output` with a home written `$HOME/…` as `~/…`, the way the notes read it."""
    return re.sub(r"\$(?:HOME|\{HOME\})(?=/)", "~", output)


#: What `held_file` reads of an output.
_READ_LINE, _READ_LINES = 2000, 200


def held_file(output: str, opens=(), work: Path | None = None) -> str | None:
    """The place that opens on a click by its own name (`HOME_PROTECTED`; not a sign-in) that a line of `output` says was
    refused: right before or after the refusal, not one the line only mentions. None for one in `opens`, and for a tool's
    folder that holds the working folder `work`, which isn't held there."""
    home, near = os.path.realpath(Path.home()), "|".join(map(re.escape, {str(Path.home()), os.path.realpath(Path.home()), "~"}))
    # what a command prints is as long as it likes, and every conversation waits here: refused lines alone, none long
    lines = [line for line in str(output or "").splitlines() if len(line) <= _READ_LINE and _DENIED.search(line)][:_READ_LINES]
    for entry in HOME_PROTECTED if lines else ():
        place = f"{home}/{entry}"
        if (entry in _SECRETS or not opens_on_click(place) or place in map(str, opens)
                or work is not None and _within([place], str(work))):
            continue
        path = rf"(?:{near})/{re.escape(entry)}(?:/[^'\"`’”:]*)?"
        form = re.compile(rf"(?:^|[\s'\"`‘“]){path}['\"`’”]?:?\s{{0,4}}(?:\[Errno 1\] |EPERM: )?operation not permitted"
                          rf"|operation not permitted(?: \(os error 1\))?[:,]?\s{{1,4}}(?:open|copyfile|rename|unlink|chmod|access|@ \w+ -)?\s{{0,4}}"
                          rf"(?:['\"`‘“][^'\"`]{{0,1000}}['\"`’”] -> )?['\"`‘“]?{path}['\"`’”]?\s{{0,4}}(?:$|\()", re.I)
        if any(map(form.search, lines)):
            return entry
    return None


def _what_was_refused(refused: str, temp: str | None, opens=(), work: Path | None = None) -> str:
    """What the click opened (`opens`) comes first where a refused line names it or nothing else can be told; then S1-R1 (run 766): what the sandbox refused, named from its EPERM lines, and what to do next; "" when it isn't one
    of these. Since D3 (v0.1.66-beta.4) /tmp is writable, so a write there is no longer named (it was S1-R1's first
    case); a here-document bash couldn't write is (`HEREDOC_NOTE`)."""
    lines = [line for line in str(refused or "").splitlines() if _DENIED.search(line)]
    held = held_file(refused, opens, work)
    said = HEREDOC_NOTE if _HEREDOC_REFUSED.search(str(refused or "")) else ""
    home = str(Path.home())
    names = [n for p in map(str, opens) for n in (p, *(f"{at}/{p[len(os.path.realpath(home)) + 1:]}" for at in ("~", home)))]
    others = [line for line in lines if not any(n in line for n in names)]
    opened = OPENED_NOTE.format(places=", ".join(map(str, opens))) if opens else ""
    if len(others) < len(lines):
        said += opened
    lines = others
    for entry in _SECRETS:
        spellings = (f"{home}/{entry}", f"~/{entry}")
        if any(any(f"{s}/" in line or line.rstrip("'\" :").endswith(s) or f"{s}'" in line or f"{s}:" in line
                   for s in spellings) for line in lines):
            whose = f"{SECRET_TOOLS[entry]}'s sign-in" if entry in SECRET_TOOLS else "a sign-in or a secret"
            said += (f" ~/{entry} holds {whose}, which stays closed to sandboxed commands: a command that needs it "
                     "has to run outside the sandbox, which the user is asked about."
                     + (PLACE_NOTE if opens_on_click(f"{os.path.realpath(home)}/{entry}") else ""))
            break
    else:
        if work is not None and in_tool_folder(f"{work}/"):     # that folder isn't held here: the run-later rule said no
            lines = [line for line in lines if f"{work}/" not in line]
        for entry in () if held else HOME_PROTECTED:
            if entry not in _SECRETS and any(f"{home}/{entry}" in line or f"~/{entry}" in line for line in lines):
                said += (f" ~/{entry} is held from sandboxed commands: other programs load it later."
                         + (PLACE_NOTE if opens_on_click(f"{os.path.realpath(home)}/{entry}") else ""))
                break
    if folder := _MKTEMP_REFUSED.search(str(refused or "")):
        said += MKTEMP_NOTE.format(folder=folder[1])
    if held:
        said += f" ~/{held} is held from sandboxed commands: other programs load it later." + PLACE_NOTE + SWITCH_NOTE
    return said or opened


def _closed_line(closed) -> str:
    if not closed:
        return ""
    names = ", ".join(f"~/{p.name}" if p.parent == Path.home() else str(p) for p in closed)
    return (f" The user keeps {names} closed (Settings: Desktop, Documents, Downloads is off), so commands cannot open "
            "them either.")


#: v0.1.66: another terminal the sandbox refused: in a failed run's stderr, an EPERM line naming one (`/dev/ttysN`, a BSD
#: pty), with the path before the text (sh, coreutils) or after it (Python's and Node's `…: '/dev/ttys003'`). Never a
#: mere mention (a `grep` that prints one), stdout, or a run that succeeded. A pty the command opens itself works.
_TERMINAL = r"/dev/(?:ttys\d+|(?:pty|tty)[p-w][0-9a-f])\b"
_PTY_DEVICE = re.compile(rf"{_TERMINAL}.*operation not permitted|operation not permitted.*{_TERMINAL}", re.I)
TERMINAL_NOTE = ("Other terminals are closed in the sandbox: a command can't read, write or set a terminal it didn't "
                 "open itself. In the sandbox, a pty it opens (Python's pty module, expect) is its own and works.")


#: #1079 review: another terminal refused on the outside floor (a run let out with no click): an EPERM line naming one,
#: with the path before or after the text, in a failed run's stderr. It is outside already, so no way out is offered.
_FLOOR_TERMINAL = re.compile(r"/dev/(?:ttys\d+|(?:pty|tty)[p-w][0-9a-f])\b.*operation not permitted"
                             r"|operation not permitted.*/dev/(?:ttys\d+|(?:pty|tty)[p-w][0-9a-f])\b", re.I)
FLOOR_TERMINAL_NOTE = ("Without the user's click on this command's own card, a command outside the sandbox can't read, "
                       "write or set another terminal (a pty it opens itself works). Tell the user what you needed, or "
                       "that this step needs their click.")


def floor_terminal_refused(result: dict, *, only: bool = False) -> bool:
    """#1079 review: a failed run on the outside floor whose stderr shows another terminal refused; `only`: and no other
    EPERM line (as the launchctl check)."""
    if result.get("sandbox") != "outside" or result.get("exit_code") in (0, None):
        return False
    lines = [line for line in str(result.get("stderr") or "").splitlines() if "operation not permitted" in line.lower()]
    named = [line for line in lines if _FLOOR_TERMINAL.search(line)]
    return bool(named) and (not only or len(named) == len(lines))


def pty_refused(result: dict) -> bool:
    """v0.1.66: a failed sandboxed run whose stderr shows another terminal refused (`_PTY_DEVICE`)."""
    return (result.get("sandbox") == "workspace" and result.get("exit_code") not in (0, None)
            and bool(_PTY_DEVICE.search(str(result.get("stderr") or ""))))


#: v0.1.69: how a program is named that something in the run couldn't start (EPERM), as measured: a shell, `env` or
#: make ("/bin/bash: /bin/ps: Operation not permitted", "build.sh: line 3: …"), zsh, Ruby, Python (only beside its
#: subprocess frame: the same words are an open() of a file) and Node. Perl names none.
_NOT_STARTED = (
    re.compile(r"^(?:\S+: line \d+|(?:\S*/)?(?:(?:ba|da|k)?sh|env|make|nice|nohup|time|xargs)): "
               r"([^:]+): Operation not permitted$"),
    re.compile(r"^\S+:\d+: operation not permitted: (.+)$"),
    re.compile(r": Operation not permitted - (\S+) \(Errno::EPERM\)$"),
    re.compile(r"\bspawn(?:Sync)? (\S+) EPERM\b"))
_PYTHON_NOT_STARTED = re.compile(r"^PermissionError: \[Errno 1\] Operation not permitted: '([^']+)'$")
_PYTHON_STARTING = re.compile(r"\b_execute_child\b|\bposix_spawnp?\b")


def _not_started(line: str, whole: str) -> str | None:
    """The program `line` of the output `whole` says couldn't be started, as it names it, or None."""
    for form in _NOT_STARTED:
        if found := form.search(line):
            return found.group(1)
    found = _PYTHON_NOT_STARTED.search(line)
    return found.group(1) if found and _PYTHON_STARTING.search(whole) else None


#: v0.1.69 (W7 6.2): a command that asked what is running and can't be told: ps and top, which no profile starts, or
#: the process list's service, closed in the sandbox (pgrep, pkill). The note names what was wanted, by whatever program.
_NO_PROCESS_LIST = re.compile(r"^(?:sysmon request failed\b|\w+: Cannot get process list$)", re.M)
LISTERS = ("ps", "top")
RUNNING_NOTE = ('To see what is running on this Mac, with its CPU, memory and ports, use process with action "running" '
                "(sort: cpu, memory or port; name: part of a name). It shows the user no card.")


_SYSTEM_FOLDER = re.compile(r"(?<![^\s;&|(])/(?:usr/)?s?bin/(?=\w)")


def _by_name(command: str):
    """`command` as the shell reader has it, `/bin/ps` read as `ps`: the reader takes no path as a program."""
    from server.services import shell_grammar
    return shell_grammar.read(_SYSTEM_FOLDER.sub("", command))


def asked_what_runs(result: dict, command: str) -> bool:
    """Read on stderr at any exit code: `ps aux | grep x` exits as grep does, with nothing found. And in the text, where
    Arslan reads it: with `2>/dev/null` the refusal isn't printed, and "nothing found" reads as "not running"."""
    if result.get("sandbox") not in ("workspace", "outside"):
        return False
    said = str(result.get("stderr") or "")
    closed = ("pgrep", "pkill") if result["sandbox"] == "workspace" else ()
    if any(words[0] in closed or words[0] in LISTERS and never_starts(words[0])
           for words in _by_name(command).commands):
        return True
    return bool(_NO_PROCESS_LIST.search(said)) or any(
        os.path.basename(_not_started(line, said) or "") in LISTERS for line in said.splitlines())


#: v0.1.69 (W7 6.3): what is said in place of the offer to leave the sandbox, or of its card.
CANT_START_NOTE = ("macOS starts {program} for no command of Arslan's, inside the sandbox or outside it (its file carries "
                   "the setuid or setgid bit), so running {program} outside the sandbox wouldn't help.")


def never_starts(program: str) -> bool:
    """Whether no profile of a command starts `program` (a path, or a name on the commands' PATH): its file carries the
    setuid or setgid bit, which macOS refuses under any sandbox profile (measured: the kernel's rule, not ours). Not for
    a file this user may write: the same EPERM line is then also a write to it refused, which leaving allows. The PATH is
    the one its commands have had (`path_so_far`): a program not found on it counts as one that may start."""
    if "/" in program and not os.path.isabs(program):
        return False
    try:
        found = shutil.which(program, path=path_so_far())
        mode = os.stat(found).st_mode if found else 0
    except (OSError, ValueError):
        return False
    return stat.S_ISREG(mode) and bool(mode & (stat.S_ISUID | stat.S_ISGID)) and not os.access(found, os.W_OK)


def only_cant_start(result: dict) -> str | None:
    """The program because of which leaving the sandbox wouldn't have helped a failed command: every EPERM line of its
    output says that a program couldn't be started, and `never_starts` says it of each. None when anything else was
    refused, or can't be told: then the way out stays. A line on stdout counts only at exit code 126, the shell's own for
    this (`2>&1`): elsewhere it may be a file that quotes one."""
    said, printed = str(result.get("stderr") or ""), str(result.get("stdout") or "")
    if result.get("ok") or (_DENIED.search(printed) and result.get("exit_code") != 126):
        return None
    if _NO_PROCESS_LIST.search(said) or trust_check_failed(result) or proxy_refused(result) or heredoc_refused(result):
        return None
    whole, first = f"{said}\n{printed}", None
    for line in whole.splitlines():
        if _DENIED.search(line):
            program = _not_started(line, whole)
            if program is None or not never_starts(program):
                return None
            first = first or os.path.basename(program)
    return first


#: What reads only the text piped to it, by the words it is given (each ending in NUL): grep with one pattern that is no
#: path and that the shell can't widen, the rest with plain options. A number counts only where an option takes it: any
#: other word may name a file.
_GREP = re.compile(r"(?:-[cinovwxEF]+\0)*(?:[^\0/~$*?{-][^\0/~$*?{]*\0)?")
_PLAIN = r"-[bcghklnruw]*[\d.,nr+]*\0"
_CUTS = {**dict.fromkeys(("cat", "uniq", "wc"), re.compile(f"(?:{_PLAIN})*")),
         **dict.fromkeys(("head", "tail"), re.compile(rf"(?:-[cn]\0\+?\d+\0|{_PLAIN})*")),
         "sort": re.compile(rf"(?:-[bghnru]*k\0\d[\d.,bnr]*\0|{_PLAIN})*")}
_ONLY_PIPED = {**dict.fromkeys(("grep", "egrep", "fgrep"), _GREP), **_CUTS}


def cant_work_outside(command: str) -> str | None:
    """Before the card to leave: the program for which leaving wouldn't help, when that is sure from the text. Arslan
    reads all of it, and it runs only such programs (`never_starts`), `cd`, and what reads only their output.
    Anything else keeps its card: one he didn't need costs less than one missing."""
    if not available():
        return None                     # no profile here: the command would run with none, and start it
    reading = _by_name(command)
    if not reading.understood or "<" in command or ">" in command.replace("2>&1", "").replace("2>/dev/null", ""):
        return None
    first = None
    for name, *args in reading.commands:
        if name == "cd" or (name in _ONLY_PIPED and _ONLY_PIPED[name].fullmatch("".join(f"{arg}\0" for arg in args))):
            continue
        if not never_starts(name):
            return None
        first = first or name
    return first


# ── "for the rest of this conversation" (memory only) ─────────────────────────

def _reset_for_tests() -> None:
    global _available
    stop_asking()
    _available = None
