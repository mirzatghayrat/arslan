"""The workspace boundary for Arslan's file tools — a PURE-FUNCTION jail.

🔴 WHY THIS MODULE IS THE WHOLE BOUNDARY (spec 2026-08-20 P1 §0):
seatbelt wraps CHILD PROCESSES. The file tools read and write from inside the
sidecar process itself, so the kernel sandbox is not on this code path at all
and cannot be relied on here — unlike `run_command`, which does get wrapped.
Nothing in this module or its callers may imply otherwise in comments or UI
copy: an honest "this is a path check" beats a reassuring lie about a jail.

Rules, each one load-bearing:
  1. Resolve first, compare second. `Path.resolve()` follows symlinks, so a
     link whose NAME sits inside the workspace but whose TARGET does not is
     refused — the same realpath discipline seatbelt itself uses.
  2. Containment via `is_relative_to`, never `str.startswith`: a sibling named
     `/ws-evil` must not pass a `/ws` root.
  3. Writes are judged by the resolved PARENT (the file itself may not exist
     yet). A missing parent is refused by default; with `make_parents` the
     check moves to the DEEPEST EXISTING ancestor, and every missing component
     below it must be a plain name (no `..`) — components that do not exist yet
     cannot be symlinks, so that ancestor's realpath decides containment.
  4. Secret-looking names are refused even inside the workspace, with a
     DISTINCT exception: an escape is a mistake, a secret is a policy, and the
     user deserves to be told which.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache

import fnmatch
import os
import re
import stat
import sys
import threading
import unicodedata
from pathlib import Path


class PathEscape(Exception):
    """The path is outside the workspace (or cannot be proven inside)."""


class SecretFile(Exception):
    """The path names a credential-shaped file; refused by policy."""


class RunLater(PathEscape):
    """HR-2a: the path is a file that makes something run later (`run_later`): a write needs the user's click on
    this call's own card (`tool_gates.workspace_write`). A PathEscape, so every caller that refuses one refuses
    this too. `path` is the resolved path the card names."""

    def __init__(self, user_path, path: Path):
        super().__init__(f"refusing to write a file that runs later without your OK on its own card: {user_path}")
        self.path = path


class CredentialFile(RunLater):
    """#1131: the path is one of the user's credential or settings files, by the commands' own list
    (`terminal_policy.protected_home_name`, which covers every `command_sandbox.user_secrets()` name): a command
    writing it asks this time only, so a file tool's write needs the user's click on this call's own card too, in every
    mode, Full access included. A RunLater, so it rides HR-2a's card and token: no grant answers it, and the executor
    writes only the path that card named."""

    def __init__(self, user_path, path: Path):
        PathEscape.__init__(self, "refusing to write a file that holds sign-in details or settings another program "
                                  f"loads without your OK on its own card: {user_path}")
        self.path = path


class AppData(PathEscape):
    """SBX-5b: the path is at or inside another app's private data folder on the commands sandbox's named list
    (`command_sandbox.app_data_folders`): a read or write needs the user's click on this call's own once-only
    `app_data` card (`tool_gates.app_data`). A PathEscape, so every caller that refuses one refuses this too. `path`
    is the resolved path the card names, `folder` the listed folder, `app` its app."""

    def __init__(self, user_path, path: Path, app: str, folder: Path):
        super().__init__(f"refusing {user_path}: it is {app}'s private data, which needs your OK on its own card "
                         "each time")
        self.path, self.app, self.folder = path, app, folder


class ArslanData(PathEscape):
    """#1131: the path is at or inside Arslan's own data (`command_sandbox.arslan_protected()`: its data folder, its
    keys, Hands' folder) or the skill and plugin folders (CAP6b). No file tool writes there, in any mode, Full access
    included (SECURITY.md's "Absolute" list), as commands are forbidden it. A PathEscape, so every writer refuses it;
    `held_for_later` passes it on, so the gate refuses it before any card."""


class RunLaterUnknown(PathEscape):
    """HR-2a: whether the write is into a file that runs later can't be told (the repository's git config, or a
    folder on the way, can't be read), so it is refused: the gate refuses it before any card (`tool_gates`)."""


# Names that carry credentials often enough that reading one by accident is
# worse than the friction of refusing. Matched on the FILENAME, folded (`_named`).
#: What reading hides: refused by the file tools or shown masked, left out of listings and of the Changes view.
HIDDEN_ON_READ = (
    ".env", ".env.*", "*.key", "*.pem", "*.p12", "*.pfx", "*.p8", "*.ppk", "*.jks", "*.keystore",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
)
#: What undo's checkpoint never copies: all of that, and names that often hold a sign-in but read as any file does,
#: with a key's usual backup names (in lower case, as `_named` compares).
NEVER_COPIED_FOR_UNDO = (*HIDDEN_ON_READ, ".envrc", ".netrc", ".npmrc", ".env~", "credentials",
                         "*.key.bak", "*.key.old", "*.key.orig", "*.key~")


def _named(name: str, globs: tuple[str, ...]) -> bool:
    """Folded as a disk that ignores case may (casefold, not lower), and as its look-alikes read (NFKC); either counts."""
    forms = {(name or "").casefold(), unicodedata.normalize("NFKC", name or "").casefold()}
    return any(fnmatch.fnmatch(form, pat) for form in forms for pat in globs)


def is_secret_name(name: str) -> bool:
    return _named(name, HIDDEN_ON_READ)


def is_never_copied_name(name: str) -> bool:
    return _named(name, NEVER_COPIED_FOR_UNDO)


def goes_by(path: Path, on_list, fd: int | None = None) -> bool:
    """Whether `path` is on a list of names (`on_list`: `is_secret_name` and the others here) by the name asked for or by
    the name the disk has for it: the open file's (`fd`), so what is judged is what is read or copied, else the path's.
    An open file whose name can't be told counts as on it.
    The one check for a caller that was given a path. One that lists a folder has the disk's names already."""
    if on_list(path.name):
        return True
    if fd is None:
        return on_list(name_on_disk(path) or "")
    real = fd_path(fd)
    return real is None or on_list(real.name)


@lru_cache(maxsize=1)
def _libc():
    import ctypes
    return ctypes.CDLL(None)


def name_on_disk(path: Path) -> str | None:
    """The entry's own name, however `path` spells it; a link's own, never followed. macOS's `getattrlist`: metadata
    only, so nothing is opened. None when it isn't there or can't be told (Linux: a name opens only as it is spelt)."""
    if sys.platform != "darwin":
        return None
    import ctypes
    import struct
    want, buf = struct.pack("HHIIIII", 5, 0, 1, 0, 0, 0, 0), ctypes.create_string_buffer(1100)      # ATTR_CMN_NAME
    if _libc().getattrlist(os.fsencode(path), want, buf, ctypes.c_size_t(len(buf)), ctypes.c_uint(1)) != 0:
        return None                                                                                 # 1: FSOPT_NOFOLLOW
    at, length = struct.unpack_from("iI", buf, 4)
    return os.fsdecode(buf.raw[4 + at:4 + at + length].rstrip(b"\0"))


#: #1113 (the owner's decision of 2026-12-13): a project's `.env` and `.env.*` are shown as their masked view
#: (`masked`), no longer refused. The other names above stay refused by the file tools; every other reader of
#: `is_secret_name` (listings of Arslan's window, the Changes view, attach_file) keeps the whole list.
_ENV_GLOBS = (".env", ".env.*")


#: A project's package registry files, which often hold a token: masked in any folder too (#1330), and only their
#: sign-ins (`masked_view.mask(registry=True)`), since a project's registry and scopes are read from them.
_REGISTRY_FILES = (".npmrc", ".pypirc", ".yarnrc.yml")


def is_env_name(name: str) -> bool:
    return _named(name, _ENV_GLOBS)


def is_masked_name(name: str) -> bool:
    """A name shown as its masked view wherever it is."""
    return _named(name, (*_ENV_GLOBS, *_REGISTRY_FILES))


def own_registry_file(path: Path, asked: Path | None = None) -> bool:
    """Whether `path` is a project's package registry file, by its name or the one asked for (`asked`, as in `masked`).
    The user's own at home is one of their credential files, and one that is a `.env` too is read as that: every value in it
    stays hidden."""
    names = [p.name for p in (path, asked) if p]
    return (any(_named(name, _REGISTRY_FILES) for name in names) and not any(map(is_env_name, names))
            and not _on_secret_list(path, asked=asked))


def is_refused_name(name: str) -> bool:
    """A name the file tools refuse to read or write: key and certificate files (`HIDDEN_ON_READ`). Not `.env`, which is
    masked (#1113). A cloud service account's key has any name (`is_key_json`)."""
    return is_secret_name(name) and not is_env_name(name)


#: #1330: a cloud service account's key, by what it holds and not by its name: a JSON file with a field `private_key`
#: (or `privateKey`) whose value is a private key. A made-up body (`...`, `YOUR_KEY`) is none: a line of a real one is
#: 64 characters of base64. As the file has it, so a line break in the value is a backslash and an n.
_KEY_FIELD = re.compile(rb'"private[_-]?key"\s*:\s*"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----[^"]{0,400}?[A-Za-z0-9+/=\\]{40}',
                        re.IGNORECASE)
#: How much of a file is looked at. A service account's key is about 2 KB; a large file that holds one further on is
#: data, not a key.
KEY_JSON_BYTES = 1 << 20


def _first(data: bytes) -> bytes:
    """The first character past a byte-order mark and blank space; none for a start that is only those."""
    return data.lstrip(b"\xef\xbb\xbf\xff\xfe \t\r\n")[:1]


def is_key_json(data: bytes) -> bool:
    """Whether a file with these bytes is a cloud service account's key. Text of another width (UTF-16, as PowerShell
    writes it) is looked at without its NULs."""
    data = data[:KEY_JSON_BYTES].replace(b"\0", b"")
    return _first(data) in (b"{", b"[") and _KEY_FIELD.search(data) is not None


def holds_key_json(fd: int) -> bool:
    """`is_key_json` of an open file, whose place in it stays. Most files are told by their start."""
    def start(size: int) -> bytes:
        data = b""
        while len(data) < size and (piece := os.pread(fd, size - len(data), len(data))):
            data += piece
        return data
    return _first(start(4096).replace(b"\0", b"")) in (b"{", b"[", b"") and is_key_json(start(KEY_JSON_BYTES))


#: No private key is this large; a Keynote file with a picture in it is.
KEYNOTE_MIN_BYTES = 256 * 1024


def is_keynote(name: str, st: os.stat_result) -> bool:
    """`*.key` names a private key and a Keynote file. Which one it is, by the folder's own word (`st`, a link's its own)
    with nothing opened: a folder (a package), or a file of `KEYNOTE_MIN_BYTES`. Only a name that no other pattern of the
    list matches: `id_rsa_deck.key` isn't one. It is listed, and stays closed to every read, write and undo's copies."""
    return ([pattern for pattern in HIDDEN_ON_READ if _named(name, (pattern,))] == ["*.key"]
            and (stat.S_ISDIR(st.st_mode) or (stat.S_ISREG(st.st_mode) and st.st_size >= KEYNOTE_MIN_BYTES)))


def may_be_listed(name: str, st: os.stat_result) -> bool:
    """Whether list_dir and the search by name show a file or folder of this name."""
    return not is_refused_name(name) or is_keynote(name, st)


def _listed_keynote(asked: Path, resolved: Path, refuse_closed) -> bool:
    """Whether the refusal of `resolved` may say what it is: a Keynote file that a listing shows, in no closed place.
    `refuse_closed` raises for one, so nothing is told of a file there, not even that it exists."""
    try:
        refuse_closed()
        if masked(resolved):
            return False
        return all(is_keynote(resolved.name, os.lstat(path)) for path in (asked, resolved))      # `asked`: not a link
    except (PathEscape, OSError):
        return False


def masked(path: Path, *, secrets=None, asked: Path | None = None) -> bool:
    """#1113: whether the file tools give `path` (resolved) to the model only as its masked view
    (`masked_view`): a project's `.env`, `.env.*` or package registry file by name, or one of the user's credential files
    (`_secret_file`: the commands sandbox's list of the user's secrets, judged by the same identity machinery as
    `_credential`'s, which #1131's write card uses). Not the files that list adds for writes only (shell startup
    files, launch agents, other agents' settings and instructions such as ~/.claude/CLAUDE.md): they run things later,
    they aren't credentials, and they read whole as on main (the coordinator's ruling on audit property 2). Judged on
    the path as resolved and, when given, as asked (`asked`, absolute, links not followed: `~/.kube/config` that links
    out of ~/.kube is still in ~/.kube). A path whose identity can't be read counts as masked (closed); a listed secret
    whose own can't be read (a link to itself, a folder above it that can't be searched) is passed over, so ordinary
    files read as on main (`_judgeable`)."""
    return (goes_by(path, is_masked_name) or (asked is not None and is_masked_name(asked.name))
            or _on_secret_list(path, secrets=secrets, asked=asked))


def _on_secret_list(path: Path, *, secrets=None, asked: Path | None = None) -> bool:
    """`masked`, by the user's credential files alone."""
    if secrets is None:
        from server.services import command_sandbox
        secrets = command_sandbox.user_secrets()
    secrets = _judgeable(secrets)
    try:
        identities = _secret_identities(secrets)
        judged = [path]
        if asked is not None:
            # as asked, and at every link on the way, as a write is (`_link_hops`; round 2, P3-1)
            judged += [asked, *(read for _, read in _link_hops(asked, Path(asked.anchor)))]
        return any(_secret_file(p, secrets, identities) for p in judged)
    except PathEscape:
        return True


def _judgeable(secrets) -> list[Path]:
    """The listed secrets whose identity, and their folders', can be read (missing is fine). One that can't (a link to
    itself, an unsearchable folder above it) can't be matched against anything, and would make every judgement fail;
    it is passed over on the read side (max review of the redesign, (a)). The write card keeps refusing as on main."""
    usable = []
    for secret in secrets:
        try:
            for above in (secret, *secret.parents):
                _identity(above)
        except PathEscape:
            continue
        usable.append(secret)
    return usable


def whitespace_keys(path: Path) -> bool:
    """Whether a masked file's lines are `Keyword value` (an ssh config, a .netrc), as `masked_view.mask` reads them."""
    folded = _folded(path.parts)
    return ".ssh" in folded[:-1] or folded[-1:] in ((".netrc",), ("_netrc",), ("netrc",))


class CredentialList:
    """#1113: `masked` for the many files of one search, with the user's secrets read once (`user_secrets`, which
    resolves every name, is too slow to read again per file) and each file's identity and its folders' read once. For a
    file that exists this is `_secret_file`'s own test (`_within` by identity: a listed secret is among the file's
    folders); for one that doesn't, `_secret_file` itself."""

    def __init__(self):
        from server.services import command_sandbox
        self.secrets = _judgeable(command_sandbox.user_secrets())
        self.ids = {found for secret in self.secrets if (found := _identity(secret)) is not None}
        self.identities = _secret_identities(self.secrets)

    def masked(self, path: Path) -> bool:
        if is_masked_name(path.name):
            return True
        try:
            chain = [_identity(above) for above in (path, *path.parents)]
            if chain[0] is None:
                return _secret_file(path, self.secrets, self.identities)
        except PathEscape:
            return True
        return any(found in self.ids for found in chain) or chain[0] in self.identities


def resolve_in_workspace(user_path, ws_root: Path | None, *, for_write: bool = False,
                         make_parents: bool = False, pin=None, run_later_ok: Path | None = None,
                         walk_root: Path | None = None, app_data_ok: Path | None = None) -> Path:
    """Absolute, symlink-resolved path inside `ws_root`, or raise.

    `for_write=True` judges by the parent directory so a not-yet-existing file
    is allowed; the parent must itself exist and resolve inside — unless
    `make_parents`, where missing folders are allowed (the caller creates them)
    and the deepest existing ancestor must resolve inside (rule 3).
    A write into a file that runs later raises RunLater unless it resolves to `run_later_ok`, the path this
    call's card was clicked for (HR-2a).

    SBX-9: `pin` is the caller's pin of the working folder (`pin_root`), carried from this resolution to the write
    (Astra #855 P1: one identity, not a fresh one per step); without it, the folder is pinned for this call only.

    SBX-10 parity: `walk_root`, for a sub-session's write, is its commander's workspace: the run-later check walks it
    too (`_refuse_run_later`), pinned, and refuses (RunLaterUnknown) when it can't be pinned or doesn't hold `ws_root`.

    SBX-5b: a path at or inside another app's listed private data folder raises AppData, for a read or a write,
    unless it resolves to `app_data_ok`, the path this call's card was clicked for (`_refuse_app_data`).
    """
    if ws_root is None and pin is None:
        raise PathEscape("no workspace is configured")
    if not isinstance(user_path, str) or not user_path.strip():
        raise PathEscape("path is required")
    if pin is not None:
        return _resolve(user_path, pin.path, for_write=for_write, make_parents=make_parents,
                        run_later_ok=run_later_ok, walk_root=walk_root, app_data_ok=app_data_ok)
    from server.services import root_pin
    own = pin_root(ws_root)
    try:
        return _resolve(user_path, own.path, for_write=for_write, make_parents=make_parents,
                        run_later_ok=run_later_ok, walk_root=walk_root, app_data_ok=app_data_ok)
    finally:
        root_pin.release([own])


def _refuse_app_data(path: Path, user_path, ok: Path | None, folders=None) -> None:
    """SBX-5b (the user's "C lite"): the file tools refuse the same named list the commands sandbox closes
    (`command_sandbox.app_data_folders`, or `folders`, that list read once by a caller that checks many paths), and
    nothing more, for reads and writes alike: AppData, unless `path` is `ok`, the one path this call's card was
    clicked for. Judged by what is on disk (`_within`: a link, another letter case or NFD spelling of a listed folder
    is that folder)."""
    from server.services import command_sandbox
    for app, folder in command_sandbox.app_data_folders() if folders is None else folders:
        if _within(path, folder):
            if ok is not None and path == ok:
                return
            raise AppData(user_path, path, app, folder)


def _home_expanded(raw: str) -> Path:
    """beta.4: a leading `~` or `~/` is the home folder, as for reads (`resolve_for_read`) and as every read result
    prints paths; it was joined to the working folder as a folder named `~`. The result is judged by the same
    containment check as any absolute path. `~user` is left as a name (not something the model writes here)."""
    if raw == "~" or raw.startswith("~/"):
        return _home() / raw[2:].lstrip("/")          # `~//etc/x` is ~/etc/x, as expanduser reads it
    return Path(raw)


def as_asked(user_path, base: Path | None) -> Path | None:
    """#1113: the path the model asked for, absolute, its links not followed (`..` taken by name), for `masked`'s
    as-asked test; None when it can't be made absolute."""
    if not isinstance(user_path, str) or not user_path.strip():
        return None
    raw = _home_expanded(user_path.strip())
    if not raw.is_absolute():
        if base is None:
            return None
        raw = base / raw
    return Path(os.path.normpath(raw))


def _resolve(user_path: str, root: Path, *, for_write: bool, make_parents: bool,
             run_later_ok: Path | None = None, walk_root: Path | None = None,
             app_data_ok: Path | None = None) -> Path:
    if for_write and user_path.strip() in ("~", "~/"):
        raise PathEscape(f"not a file name: {user_path}")        # the home folder itself, before any other check
    raw = _home_expanded(user_path.strip())
    candidate = raw if raw.is_absolute() else (root / raw)
    if for_write and candidate.name in ("", ".", ".."):
        # 0.1.63 S3a (⓪Plan's review): `x/..` names a folder, never a file to write (`root/".build/.."` is
        # the root itself), and only the parent is judged below.
        raise PathEscape(f"not a file name: {user_path}")

    if for_write:
        probe, missing = candidate.parent, []
        while make_parents and not probe.exists() and not probe.is_symlink():
            if probe.name in ("", "..") or probe == probe.parent:
                raise PathEscape(f"path is outside the workspace: {user_path}")
            missing.append(probe.name)
            probe = probe.parent
        # SBX-9 (Astra #855 delta): the pinned root is already its own real path; never resolve it again.
        parent = root if probe == root else probe.resolve()
        resolved = parent.joinpath(*reversed(missing), candidate.name)
        # #1131 max review: where the bytes would land is judged against Arslan's own data first, before the checks
        # below refuse it another way (outside the folder, a credential-shaped link name), so the gate always sees
        # ArslanData and refuses before any card, and edit_file never reads it (it resolves with these checks).
        _refuse_arslan_data(resolved.resolve() if resolved.is_symlink() else resolved, user_path, [root],
                            verb="write")
        if not parent.is_dir():
            raise PathEscape(f"parent directory does not exist: {candidate.parent}")
        if not _contained(parent, root):
            raise PathEscape(f"path is outside the workspace: {user_path}")
        if resolved.is_symlink():
            # 0.1.62 F4b (R1): the last segment may itself be a link (is_symlink, not exists: a
            # dangling one would still create its target outside). Judge, and write, its target;
            # a credential name on either side is refused.
            if is_refused_name(resolved.name):
                raise SecretFile(f"refusing to touch a credential-shaped file: {resolved.name}")
            resolved = resolved.resolve()
            if not _contained(resolved, root):
                raise PathEscape(f"path is outside the workspace: {user_path}")
    else:
        resolved = candidate.resolve()
        _refuse_arslan_data(resolved, user_path, [root], verb="read")      # #1131: first, as for a write
        if not _contained(resolved, root):
            raise PathEscape(f"path is outside the workspace: {user_path}")

    # #1113: a project's .env is masked, not refused (`masked`)
    if is_refused_name(candidate.name) or goes_by(resolved, is_refused_name):
        raise SecretFile(f"refusing to touch a credential-shaped file: {resolved.name}")
    # SBX-5b (#877 review): the file tools' write path (write_file, edit_file) never honours a click: another app's
    # listed data is read-only once, as for commands (`open_once`), so `app_data_ok` is ignored here and a write or
    # edit there is always AppData. Only `resolve_for_read` takes the click.
    _refuse_app_data(resolved, user_path, None)
    if for_write:
        _refuse_cap6b(resolved, root, user_path)
        _refuse_run_later(resolved, candidate, root, user_path, run_later_ok, walk_root)
    return resolved


def held_for_later(user_path, ws_root: Path | None, *, walk_root: Path | None = None) -> Path | None:
    """`held_write`'s path (the run-later card's), or None."""
    held = held_write(user_path, ws_root, walk_root=walk_root)
    return None if held is None else held.path


def held_write(user_path, ws_root: Path | None, *, walk_root: Path | None = None) -> RunLater | None:
    """HR-2a: the path a write of `user_path` in `ws_root` would land on, when it is a file that runs later (what
    its card names), else None: an ordinary write, or one the executor refuses for another reason. The one test the
    gate (`tool_gates`) and `hard_rules.never_auto` share. RunLaterUnknown propagates: it can't be told.
    SBX-10 parity: `walk_root` (a sub-session's commander's workspace, `file_tools._write_roots`) is walked too, as
    `run_command`'s profile walks it; one that can't be pinned or doesn't hold `ws_root` is RunLaterUnknown."""
    try:
        resolve_in_workspace(user_path, ws_root, for_write=True, make_parents=True, walk_root=walk_root)
    except RunLater as held:                # #1131: a CredentialFile too, which its card names as such
        return held
    except (RunLaterUnknown, ArslanData):
        raise
    except (PathEscape, SecretFile):
        return None
    return None


def _refuse_run_later(path: Path, candidate: Path, root: Path, user_path, approved: Path | None,
                      walk_root: Path | None = None) -> None:
    """HR-2a: a write into a file that makes something run later (HR-1's list, `run_later.matches`, and the
    repository's `core.hooksPath` folder) needs the user's click on this call's own card: refused unless `path`
    (the resolved path, where the write lands) is the one that card named (`approved`). `matches` folds case and
    Unicode (casefold); the hooks folder is judged by identity (`_within`), whatever its spelling. The work folder's
    real path is `root`, so a dependency folder is exempt only below it (`run_later.exempts`). A config that can't be
    read is refused, as the kernel's profile is never built then.

    #813 review 9 and 10, as the kernel holds them (⓪Plan's and ③Hands' reviews of HR-2a):
      - the names are tested on the resolved path and on the path as read at every link on the way (`_link_hops`:
        the link as written with the rest of the path, then each link's target with the rest), so a held name or held
        folder that is a link to an ordinary name (`.vscode -> vsc`, `.envrc -> envrc.real`) is held;
      - a write at a link's target named otherwise (`vsc/tasks.json`) is held as the kernel's `link_filters` hold it:
        HR-1's own walk of the work folder (`run_later.held_folders`) gives each link at a held name, and the write's
        path mapped back through it is tested with `matches` (`_through_links`);
      - no dependency exemption when the path goes through a link at a held name (`run_later.held_link`), or HR-1's
        walk found an alias, couldn't finish, or skipped a private folder the path is in: the kernel's profile then
        has none (`aliased`);
      - the hooks folder of the work folder's repository (`hooks_path(root)`, what the kernel holds) and of the nearest
        repository above the file (a nested one's own).

    SBX-10 parity (#870, as `run_command`'s profile): `walk_root`, a sub-session's commander's workspace, is pinned
    (`_pin_walk_root`, which refuses one that can't be pinned or doesn't hold `root`) and walked after `root`
    (`held_folders(walk_roots=...)`), and its repository's hooks folder is held: a link at a held name there whose
    real path is in the sub-session's folder (`.git/hooks -> sub/kid/hk`) holds that target here too."""
    from server.services import root_pin, run_later
    outer = [_pin_walk_root(walk_root, root)] if walk_root is not None else []
    try:
        with root_pin.pinned(outer):
            try:
                hooks = [h for h in (run_later.hooks_path(path.parent), run_later.hooks_path(root),
                                     *(run_later.hooks_path(o.path) for o in outer)) if h is not None]
            except OSError as exc:
                raise RunLaterUnknown("refusing to write: can't read this repository's git config "
                                      f"({exc.strerror or exc})") from None
            try:
                walk = run_later.held_folders([root], walk_roots=[o.path for o in outer])
            except run_later.TooManyLinks as exc:
                raise RunLaterUnknown(f"refusing to write: {exc}") from None
    finally:
        root_pin.release(outer)
    hops = _link_hops(candidate, root)
    aliased = (any(run_later.held_link(link, root=root) for link, _ in hops) or bool(walk.aliases)
               or not walk.complete or any(path.is_relative_to(skipped) for skipped in walk.skipped))
    held = (any(run_later.matches(p, root=root, aliased=aliased) for p in (*(read for _, read in hops), path))
            or _through_links(path, walk.links, root, aliased)
            or any(_within(path, h) for h in hooks))
    if held and path != approved:
        raise RunLater(user_path, path)
    # #1131: the commands' list, on where the write lands and on the path as written through each link (the command
    # text `~/.ssh/config` asks even when ~/.ssh is a link), judged from the home folder by identity.
    if path != approved and any(_credential(p) for p in (*(read for _, read in hops), candidate, path)):
        raise CredentialFile(user_path, path)


#: The most entries `_secret_identities` reads; past it the rest of the listed folders' files are judged only by where
#: they are (`_within`), not also by what links to them (stated in SECURITY.md). Bounded so a large listed folder can't
#: slow every read.
SECRET_SCAN_CAP = 4096
#: Listed secrets too large to scan, and not settings a file tool would show: browser profiles, keychains, Safari's and
#: the cookies folder. Judged only by where they are. (glab-cli, Dart's pub and wrangler's files under ~/Library are
#: scanned.)
_UNSCANNED = ("Library/Keychains", "Library/Application Support/Google/Chrome", "Library/Application Support/Firefox",
              "Library/Application Support/BraveSoftware", "Library/Application Support/Microsoft Edge",
              "Library/Application Support/Arc", "Library/Safari", "Library/Cookies")
_scan_lock = threading.Lock()
#: The last scan: (the secrets it read, each folder it walked with its identity and mtime, the identities found).
_scan: tuple[tuple, tuple[tuple[str, int, int, int], ...], frozenset[tuple[int, int]]] | None = None


def _folder_stamp(folder: str) -> tuple[str, int, int, int] | None:
    try:
        st = os.stat(folder)
    except OSError:
        return None
    return folder, st.st_dev, st.st_ino, st.st_mtime_ns


def _secret_identities(secrets) -> frozenset[tuple[int, int]]:
    """The identities `(st_dev, st_ino)` of every file at or inside a listed secret, links followed: so a file a listed
    one links to (`~/.kube/config -> ~/Downloads/k3s.yaml`, a stow farm) or that shares its inode (a hard link into
    ~/.aws) is a credential file under any name (max review of #1322, P2). Not `_UNSCANNED`. At most `SECRET_SCAN_CAP`
    entries. Kept until a listed secret or a folder walked changes (its identity or mtime: a link added, removed or
    pointed elsewhere changes its folder's), so a read stats the folders, not every file (round 2, P3-2); the file tools
    warm it off the event loop first (`warm_secret_identities`)."""
    global _scan
    secrets = tuple(secrets)
    key = (secrets, SECRET_SCAN_CAP)
    with _scan_lock:
        cached = _scan
    if cached is not None and cached[0] == key and all(_folder_stamp(stamp[0]) == stamp for stamp in cached[1]):
        return cached[2]
    found: set[tuple[int, int]] = set()
    home = Path.home().resolve()
    skipped = {home / name for name in _UNSCANNED}
    stamps: list[tuple[str, int, int, int]] = []
    budget = SECRET_SCAN_CAP
    for secret in secrets:
        if budget <= 0:
            break
        if secret in skipped or any(above in skipped for above in secret.parents):
            continue
        parent = _folder_stamp(str(secret.parent))
        if parent is not None:
            stamps.append(parent)                       # the listed name made, removed or relinked
        try:
            st = os.stat(secret)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            found.add((st.st_dev, st.st_ino))
            budget -= 1
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        seen_dirs = {(st.st_dev, st.st_ino)}
        for top, dirs, files in os.walk(secret, followlinks=True):
            if (stamp := _folder_stamp(top)) is not None:
                stamps.append(stamp)
            kept = []
            for name in dirs:
                try:
                    inner = os.stat(os.path.join(top, name))
                except OSError:
                    continue
                if (inner.st_dev, inner.st_ino) not in seen_dirs:      # a link loop is walked once
                    seen_dirs.add((inner.st_dev, inner.st_ino))
                    kept.append(name)
            dirs[:] = kept
            for name in files:
                budget -= 1
                if budget <= 0:
                    break
                try:
                    inner = os.stat(os.path.join(top, name))
                except OSError:
                    continue
                if stat.S_ISREG(inner.st_mode):
                    found.add((inner.st_dev, inner.st_ino))
            if budget <= 0:
                break
    result = frozenset(found)
    with _scan_lock:
        _scan = (key, tuple(dict.fromkeys(stamps)), result)
    return result


def warm_secret_identities() -> None:
    """Scan (or check) the listed secrets' identities, for `asyncio.to_thread` before a file tool judges paths."""
    from server.services import command_sandbox
    try:
        _secret_identities(_judgeable(command_sandbox.user_secrets()))     # the list `masked` judges by
    except Exception:  # noqa: BLE001 — a warm-up that fails leaves the judging to scan (or fail) on its own
        pass


def _secret_file(path: Path, secrets=None, identities=None) -> bool:
    """#1113: whether `path` is one of the user's credential files: at or inside a path the commands sandbox closes as
    the user's secrets (`command_sandbox.user_secrets()`, real paths), judged by identity (`_within`: a link, another
    letter case, NFD, /System/Volumes/Data's spelling), or a file one of them is a link or hard link to
    (`_secret_identities`). The read side of `_credential`, which adds the write-only names."""
    from server.services import command_sandbox
    secrets = command_sandbox.user_secrets() if secrets is None else secrets
    if any(_within(path, secret) for secret in secrets):
        return True
    st = _stat(path)
    if st is None or not stat.S_ISREG(st.st_mode):
        return False
    return (st.st_dev, st.st_ino) in (_secret_identities(secrets) if identities is None else identities)


def _credential(path: Path, secrets=None) -> bool:
    """#1131: whether `path` is a credential or settings file: one the commands sandbox closes as the user's secrets
    (by real path), or at the home folder's top by the commands' own list (`terminal_policy.protected_home_name`). The home folder is found by identity among `path`'s ancestors (another
    letter case, NFD, /System/Volumes/Data's spelling); what follows it is folded (casefold, NFC) as written."""
    from server.services import terminal_policy
    # #1131 max review: the sandbox closes each user secret by its real path (`user_secrets()` resolves links), so a
    # write by that real name (~/.kube -> ~/dotfiles/kube, then ~/dotfiles/kube/config) is one too.
    if _secret_file(path, secrets):
        return True
    home = _identity(Path.home())
    if home is None:
        return False
    names: list[str] = []
    for above in (path, *path.parents):
        if _identity(above) == home:
            return terminal_policy.protected_home_name("/".join(_folded(reversed(names))))
        names.append(above.name)
    return False


def _pin_walk_root(walk_root: Path, root: Path):
    """SBX-10 parity: the commander's workspace pinned (`root_pin.pin`: no link in any component), as
    `command_sandbox.wrapper` pins a command's walk root, holding `root` (the sub-session's folder, a real path):
    the pin, which the caller releases. Otherwise RunLaterUnknown: closed, as the command doesn't start."""
    from server.services import root_pin
    try:
        pin = root_pin.pin(walk_root)
    except OSError as exc:                                  # root_pin.Swapped too
        raise RunLaterUnknown("refusing to write: the commander's workspace, whose run-later files this "
                              f"sub-session's writes are checked against, can't be checked ({exc})") from None
    if pin.path != root and pin.path not in root.parents:
        root_pin.release([pin])
        raise RunLaterUnknown("refusing to write: the commander's workspace, whose run-later files this "
                              "sub-session's writes are checked against, doesn't hold this sub-session's folder")
    return pin


def _through_links(path: Path, links, root: Path, aliased: bool) -> bool:
    """HR-2a: `path` is at or below the real path of a link at a held name (`HeldWalk.links`) and, read through that
    link as a consumer reads it, is a held name: the Python form of `run_later.link_filters`."""
    from server.services import run_later
    if not links:
        return False
    ancestors = [(above, _identity(above)) for above in (path, *path.parents)]
    for seen_as, target in links:
        rest = _rest_below(path, ancestors, target)
        if rest is not None and run_later.matches(seen_as.joinpath(*rest), root=root, aliased=aliased):
            return True
    return False


def _rest_below(path: Path, ancestors, folder: Path) -> tuple[str, ...] | None:
    """`path`'s components below `folder` when it is `folder` or inside it, else None. By identity where they exist
    (`ancestors`: `path` and each folder above it, with its identity; one of them is `folder` on disk, whatever the
    spelling, as `_within`), else by name, folded (a target that isn't there yet)."""
    target = _identity(folder)
    if target is not None:
        for above, identity in ancestors:
            if identity == target:
                return path.parts[len(above.parts):]
    width = len(folder.parts)
    if _folded(path.parts[:width]) == _folded(folder.parts):
        return path.parts[width:]
    return None


#: The links `_link_hops` follows before it refuses (Linux's own limit).
_MAX_HOPS = 40


def _link_hops(candidate: Path, root: Path) -> list[tuple[Path, Path]]:
    """HR-2a: each link on the way to `candidate`, followed as the file system follows it, from the work folder
    (`root`, a real path) when `candidate` is below it as written: (the link, by the real path of its folder and its
    own name; the path a consumer reads there, that link with the rest of the path as written). A link's target joins
    the rest, so each later link reads as the earlier link's target with the rest. A component that can't be read,
    or more than `_MAX_HOPS` links, refuses (RunLaterUnknown): it can't be told where the write lands."""
    if candidate.is_relative_to(root):
        here, pending = root, list(candidate.relative_to(root).parts)
    else:
        here, pending = Path(candidate.anchor), list(candidate.parts[1:])
    hops: list[tuple[Path, Path]] = []
    while pending:
        name = pending.pop(0)
        if name in ("", "."):
            continue
        if name == "..":
            here = here.parent
            continue
        step = here / name
        try:
            target = Path(os.readlink(step)) if stat.S_ISLNK(os.lstat(step).st_mode) else None
        except (FileNotFoundError, NotADirectoryError):
            target = None
        except OSError as exc:
            raise RunLaterUnknown(f"refusing to write: can't read a folder on the way ({exc.strerror or exc})") \
                from None
        if target is None:
            here = step
            continue
        if len(hops) >= _MAX_HOPS:
            raise RunLaterUnknown("refusing to write: too many links on the way")
        hops.append((step, step.joinpath(*pending)))
        if target.is_absolute():
            here, pending = Path(target.anchor), [*target.parts[1:], *pending]
        else:
            pending = [*target.parts, *pending]
    return hops


def pin_root(ws_root):
    """SBX-9: the working folder resolved once, with no link in any component of its real path, and pinned
    (`root_pin.Pin`: the real path, the identity and a descriptor, which the caller releases). `ws_root` was checked as
    a real folder (`settings_service.workspace_dir`), so it must still be that folder, not a link to another one now.
    PathEscape when it isn't."""
    from server.services import root_pin
    try:
        return root_pin.pin(ws_root)
    except root_pin.Swapped as exc:
        raise PathEscape(f"the working folder isn't the folder it was: {exc}") from None
    except OSError as exc:
        raise PathEscape(f"the working folder can't be checked ({exc.strerror or exc})") from None


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def open_inside(pin, parts, *, make: bool = False, mode: int = 0o777) -> int:
    """SBX-9: a descriptor on the folder `<pinned working folder>/parts...`, walked from the pin's own descriptor (never
    the root reopened by its path) one name at a time: each opened `O_NOFOLLOW` relative to the one before (a link at
    any step is refused, never followed), and with `make` a missing one made there first (`mkdir(dir_fd=...)`,
    mkdirat). PathEscape for a link, a file or another folder on the way; OSError when a folder can't be made. The
    caller closes the descriptor."""
    fd = os.dup(pin.fd)
    try:
        for part in parts:
            if part in ("", ".", "..") or "/" in part:
                raise PathEscape(f"not a folder name: {part!r}")
            if make:
                try:
                    os.mkdir(part, mode, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                inner = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except OSError as exc:
                raise PathEscape(f"refusing to write through {part}: it isn't a plain folder now "
                                 f"({exc.strerror or exc})") from None
            os.close(fd)
            fd = inner
    except BaseException:
        os.close(fd)
        raise
    return fd


def replace_in(dir_fd: int, source: str, target: str) -> None:
    """`os.replace(source, target)` inside the folder `dir_fd` (renameat): Python on macOS has no `dir_fd` for it."""
    if os.replace in os.supports_dir_fd:
        os.replace(source, target, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        return
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat(dir_fd, os.fsencode(source), dir_fd, os.fsencode(target)) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), target)


def check_root(pin) -> None:
    """SBX-9: right before a write, the pinned working folder's real path still opens, with no link in any component,
    as the same folder (the identity `pin_root` found, never a fresh one). PathEscape when not: the folder was
    renamed away, replaced or relinked since the resolution."""
    from server.services import root_pin
    try:
        root_pin.check([pin])
    except root_pin.Swapped as exc:
        raise PathEscape(f"the working folder isn't the folder it was: {exc}") from None


#: SUB5c: the folder under the workspace (or a parent sub-session's folder) that holds the sub-sessions' own folders.
SUB_DIR = "sub"


def sub_folder(ws_root: Path, names) -> Path:
    """SUB5c: a sub-session's own folder, `<ws_root>/sub/<name>`, a grandchild's `…/sub/<parent's name>/sub/<its
    name>`, made here (by the server, never the model) and checked each time it is asked for. Every folder on the way
    must be a plain folder spelled as named: an existing link, file or other spelling of the name (APFS ignores case)
    is refused, never followed or reused. The result then goes through `resolve_in_workspace`'s checks for a write
    (real path inside the workspace, links, Arslan's own folders). Raises PathEscape (or OSError when a folder can't
    be made). `names` come from `sub_sessions.folder_name`: plain names, refused here otherwise."""
    from server.services import root_pin
    pinned = pin_root(ws_root)                  # SBX-9: resolved once, and still the folder workspace_dir checked
    try:
        root = pinned.path
        parts = [part for name in names for part in (SUB_DIR, name)]
        if not parts or any(not part or part in (".", "..") or "/" in part or part != part.strip() for part in parts):
            raise PathEscape(f"not a sub-session folder name: {list(names)}")
        # #1228: made and walked through descriptors from the pin's own (mkdirat, then openat O_NOFOLLOW), never by
        # path: a sandboxed command can write the work folder, and what it left running can swap a folder on the way
        # for a link after a check by path. A link, a file or another folder on the way is refused (PathEscape).
        os.close(open_inside(pinned, parts, make=True, mode=0o755))
        path = root.joinpath(*parts)
        _same_spelling(path, parts)
        if resolve_in_workspace(str(path), root, for_write=True, pin=pinned) != path:
            raise PathEscape(f"refusing a sub-session folder that resolves elsewhere: {path}")
        return path
    finally:
        root_pin.release([pinned])


def _same_spelling(path: Path, parts: list[str]) -> None:
    """The folder's own name on disk, from its open descriptor (macOS's F_GETPATH; O_NOFOLLOW refuses a link in its
    last place), must end with `parts` as spelled: `Sub/AB` found for `sub/ab` is another folder's name on a
    case-insensitive disk. Elsewhere (Linux CI) names are case-sensitive, and the open's link check stays."""
    import fcntl
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if hasattr(fcntl, "F_GETPATH"):
            real = Path(os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]))
            if list(real.parts[-len(parts):]) != parts:
                raise PathEscape(f"refusing a sub-session folder spelled differently on disk: {real}")
    finally:
        os.close(fd)


def _refuse_cap6b(path: Path, root: Path, user_path) -> None:
    """SBX-5 CAP6b: write_file and edit_file never write the skill or plugin folders, even when the working folder
    contains them or is inside them (Arslan's own data, the data folder included, is `_resolve`'s first check:
    `_refuse_arslan_data`). SBX-5a (#772 review): judged by what is on disk (`_within`), not by spelling, since APFS
    folds case and Unicode normalization: `~/.agents/SKILLS` is the skills folder. A path whose identity can't be read
    (an error other than "not there") is refused, not taken as absent. #1131: ArslanData, so the gate refuses it before
    any card."""
    from server.services import command_sandbox
    for folder in command_sandbox.cap6b_folders():
        if _within(path, folder):
            raise ArslanData(f"refusing to write {user_path}: it is Arslan's own data (its keys, settings, skills, "
                             "plugins or data folder), which Arslan's file tools never change, in any mode")


def _refuse_arslan_data(path: Path, user_path, roots, *, verb: str, allowed: Path | None = None) -> None:
    """#1131: Arslan's own data (`command_sandbox.arslan_protected()`: its data folder, ~/.arslan with the secret key,
    the signing backup, Hands' folder), which commands are forbidden in every mode and SECURITY.md lists as absolute:
    no file tool reads or writes it, in any mode. Before, with the home folder as the working folder or a read root,
    the file tools reached all of it but the data folder (whose writes CAP6b refused), under Full access with no card.
    Judged by identity (`_within`), and by name for folders a write would make, so an absent path is refused as a
    present one is. What a restore keeps beside the data folder is refused like it, one that isn't there yet included
    (`command_sandbox.in_a_restore`). Two exemptions: `allowed` (read_file's saved tool outputs, which it pages), and the
    eval's marked folder (`<data>/workspace`, a real folder, not a link: #772 delta review) for a working folder inside
    it, lifted only inside that folder itself."""
    from server import config
    from server.services import command_sandbox
    if allowed is not None and _within(path, allowed):
        return
    data = Path(config.data_dir()).resolve()
    marker = _stat(data / "workspace", follow=False)
    marked = (marker.st_dev, marker.st_ino) if marker is not None and stat.S_ISDIR(marker.st_mode) else None
    if (marked is not None and any(_identity(a) == marked for root in roots for a in (root, *root.parents))
            and _within(path, data / "workspace")):
        return
    # #1158 P3-7: a write also never takes a folder that holds Arslan's data (no file tool moves a folder today;
    # a read may list one, a work folder holding it, so this is for writes only)
    if command_sandbox.in_a_restore(path) or any(
            _within(path, folder) or (verb == "write" and _within(folder, path))
            for folder in command_sandbox.arslan_protected()):
        what = "its keys, settings, skills, plugins or data folder" if verb == "write" else "its keys or settings"
        raise ArslanData(f"refusing to {verb} {user_path}: it is Arslan's own data ({what}), which Arslan's file "
                         "tools never read or change, in any mode")


def fd_path(fd: int) -> Path | None:
    """Where an open descriptor's file is now (macOS's F_GETPATH; /proc elsewhere), or None when it can't be told."""
    import fcntl
    try:
        if hasattr(fcntl, "F_GETPATH"):
            return Path(os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]))
        return Path(os.readlink(f"/proc/self/fd/{fd}"))
    except OSError:
        return None


def blocking(fd: int) -> None:
    """Clear O_NONBLOCK on a descriptor opened with it only to refuse a FIFO without waiting: a regular file's reads
    are then whole, also on a network or cloud volume (#1143 max review)."""
    import fcntl
    fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) & ~os.O_NONBLOCK)


@contextmanager
def open_checked(path: Path, user_path, roots, *, allowed: Path | None = None):
    """#1131 max review: open `path` (already through `resolve_for_read`) without a check-then-read race: opened with no
    link anywhere on it (O_NOFOLLOW_ANY where there is one), then judged again where the open file actually is (its
    descriptor's path): inside a read root (by identity), not Arslan's own data and not a key by its name there or by
    what it holds (`is_key_json`). Yields
    the open file (binary, at its start) and its fstat; every read after the check goes through it (#1135: read_file's
    sniff, image and text). PathEscape (ArslanData), SecretFile or OSError otherwise."""
    # O_NONBLOCK: a FIFO swapped in after the caller's is_file opens at once (S_ISREG then refuses it) instead of
    # blocking the event loop until a writer comes (#1135 max review). A regular file's reads are unaffected.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW_OPEN)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise PathEscape(f"refusing to read {user_path}: can't tell what was opened")
        judge_fd(fd, user_path, roots, allowed=allowed)
        if goes_by(path, is_refused_name, fd):
            raise SecretFile(f"refusing to read a credential-shaped file: {path.name}")
        blocking(fd)
        if holds_key_json(fd):
            raise SecretFile(f"refusing to read a service account's key: {path.name}")
        with os.fdopen(fd, "rb", closefd=False) as f:
            yield f, info
        if holds_key_json(fd):               # written into it since: what the caller read isn't given on
            raise SecretFile(f"refusing to read a service account's key: {path.name}")
    finally:
        os.close(fd)


#: macOS 11+: no component of the path may be a link at the open. Elsewhere only the last one: there the descriptor's
#: judgement (`judge_fd`, where the open object actually is) is what refuses a folder on the way swapped for a link.
_NOFOLLOW_OPEN = getattr(os, "O_NOFOLLOW_ANY", 0) or os.O_NOFOLLOW


def judge_fd(fd: int, user_path, roots, *, allowed: Path | None = None) -> Path:
    """#1131/#1195: the judgement made on what was opened, never on a name: the descriptor's own path (F_GETPATH,
    /proc elsewhere) is inside a read root by identity and isn't Arslan's own data. Returns that path; PathEscape
    (ArslanData) otherwise."""
    real = fd_path(fd)
    if real is None:
        raise PathEscape(f"refusing to read {user_path}: can't tell what was opened")
    _refuse_arslan_data(real, user_path, roots, verb="read", allowed=allowed)
    # By identity, not spelling: the descriptor's path is the disk's spelling, and a root may be saved in another
    # (letter case, Unicode form, /System/Volumes/Data's) on a volume that folds them (#1131 audit).
    if not any(_within(real, root) for root in roots) and not (allowed is not None and _within(real, allowed)):
        raise PathEscape(f"path is outside the readable folders: {user_path}")
    return real


@contextmanager
def open_folder_checked(path: Path, user_path, roots, *, allowed: Path | None = None):
    """#1195: `open_checked` for a folder: opened with no link on it, judged on the descriptor (`judge_fd`). Yields the
    descriptor and its judged path; a listing reads names from it (`os.scandir(fd)`) and each entry relative to it
    (`dir_fd`), never by the folder's name again. PathEscape or OSError otherwise."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | _NOFOLLOW_OPEN)
    try:
        yield fd, judge_fd(fd, user_path, roots, allowed=allowed)
    finally:
        os.close(fd)


#: A link target is opened for its metadata only: macOS's O_EVTONLY reads nothing and never waits on a FIFO;
#: elsewhere read-only and non-blocking.
_LOOK = (getattr(os, "O_EVTONLY", 0) or os.O_RDONLY) | os.O_NONBLOCK | os.O_CLOEXEC


def link_target(dir_fd: int, name: str) -> tuple[Path, os.stat_result] | None:
    """#1195: where the link `name` in the folder open on `dir_fd` leads, and its metadata, both read from the target
    the kernel opened (the link followed in one step, never by a path walked in Python): the caller judges the returned
    path (inside a root, not a refused place) before showing anything. None when it can't be opened (a dangling link, a
    loop, a target the user can't open) or where it is can't be told."""
    try:
        # #1202 review N1: only a plain file or a folder is opened. Opening a device runs its driver (a serial port
        # can reset the board on it), so a link to /dev/… is looked at, never opened, and shows nothing.
        seen = os.stat(name, dir_fd=dir_fd)
        if not (stat.S_ISREG(seen.st_mode) or stat.S_ISDIR(seen.st_mode)):
            return None
        fd = os.open(name, _LOOK, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        real, opened = fd_path(fd), os.fstat(fd)
        if real is None or (opened.st_dev, opened.st_ino) != (seen.st_dev, seen.st_ino):
            return None                     # swapped between the look and the open: nothing shown
        return real, opened
    finally:
        os.close(fd)


def own_identities(own) -> set[tuple[int, int]]:
    """(st_dev, st_ino) of each of Arslan's own folders, read once per listing: an entry is one of them by identity."""
    found = set()
    for folder in own:
        try:
            st = os.stat(folder)
        except OSError:
            continue
        found.add((st.st_dev, st.st_ino))
    return found


def read_checked(path: Path, user_path, roots, *, allowed: Path | None = None) -> str:
    """`open_checked`'s whole file, decoded as UTF-8 with replacements."""
    with open_checked(path, user_path, roots, allowed=allowed) as (f, _info):
        return f.read().decode("utf-8", errors="replace")


def is_arslan_data(path: Path, own: list[Path]) -> bool:
    """#1131: whether `path` is in `own` (`command_sandbox.arslan_data()`, read once by a caller that checks many
    paths: a listing, a search), by identity. A path that can't be checked counts as yes."""
    try:
        return any(_within(path, folder) for folder in own)
    except PathEscape:
        return True


def _stat(path: Path, *, follow: bool = True) -> os.stat_result | None:
    """`path`'s metadata, None when it isn't there. Any other error (I/O, permission, a link loop) raises
    PathEscape: the check can't tell whether the path is one of Arslan's folders, so the write is refused."""
    try:
        return os.stat(path) if follow else os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise PathEscape("refusing to write: can't check this path against Arslan's skills, plugins or data "
                         f"({exc.strerror or exc})") from None


def _identity(path: Path) -> tuple[int, int] | None:
    st = _stat(path)
    return None if st is None else (st.st_dev, st.st_ino)


def _folded(parts) -> tuple[str, ...]:
    return tuple(unicodedata.normalize("NFC", unicodedata.normalize("NFC", part).casefold()) for part in parts)


def _within(path: Path, folder: Path) -> bool:
    """Whether `path` is `folder` or inside it. Its existing part by identity: some existing ancestor (or itself)
    has the folder's `(st_dev, st_ino)`, whatever the spelling, a case or NFD one, or /System/Volumes/Data's. Its
    missing part (folders `make_parents` would make) by name: folded (casefold, NFC) and compared with the
    folder's names below the same existing ancestor, since a folder made by that name would be the protected one.
    On a case-sensitive volume the fold can refuse a different folder: closed, not open."""
    existing, missing = path, []
    while _identity(existing) is None and existing != existing.parent:
        missing.append(existing.name)
        existing = existing.parent
    missing.reverse()
    target, here = _identity(folder), _identity(existing)
    ancestors = [existing, *existing.parents]
    if target is not None and any(_identity(a) == target for a in ancestors):
        return True
    if not missing or here is None:
        return False
    for above in folder.parents:                       # the folder's part below `existing`, by name
        if _identity(above) == here:
            rest = folder.parts[len(above.parts):]
            return len(missing) >= len(rest) and _folded(missing[:len(rest)]) == _folded(rest)
    return False


def _contained(path: Path, root: Path) -> bool:
    """True when `path` is `root` or below it. is_relative_to — NOT startswith,
    which would let /ws-evil pass a /ws root."""
    return path == root or path.is_relative_to(root)


# ── Green ring: the folders read tools may see by default (spec 2026-08-24) ──────
#
# READS are multi-root; WRITES stay single-workspace (resolve_in_workspace above).
# The three user folders are read-default-open because macOS does NOT gate them for
# this app class (measured: arslan-tcc-packaged-probe) — so the boundary is THIS
# code, not the OS. is_secret_name pierces every root, exactly as it does for the
# single-workspace path.

GREEN_SUBDIRS = ("Desktop", "Documents", "Downloads")


def _home() -> Path:
    return Path.home()


def green_roots() -> list[Path]:
    """The default-readable folders that actually exist, symlink-resolved.

    A missing folder is simply absent from the list rather than an error — a Mac
    with no ~/Downloads is not a misconfiguration. Resolved here so containment
    is judged on realpaths, the same rule resolve_in_workspace uses."""
    out: list[Path] = []
    home = _home()
    for name in GREEN_SUBDIRS:
        p = (home / name)
        try:
            if p.is_dir():
                out.append(p.resolve())
        except OSError:            # pragma: no cover - filesystem-dependent
            continue
    return out


def read_roots(ws_root: Path | None, *, default_read: bool) -> list[Path]:
    """Every root a READ may land in: the green folders (when default-read is on)
    plus the configured workspace (always, when set).

    Deduplicated on realpath so a workspace that IS ~/Documents does not double it.
    Order is stable (green first, then workspace) so a listing of "everything I can
    see" reads the same each time."""
    roots: list[Path] = list(green_roots()) if default_read else []
    if ws_root is not None:
        wr = Path(ws_root).resolve()
        if wr not in roots:
            roots.append(wr)
    return roots


def resolve_for_read(user_path: str, roots: list[Path], *, base: Path | None = None,
                     app_data_ok: Path | None = None, app_data=None, allowed: Path | None = None) -> Path:
    """Absolute, symlink-resolved path contained in ONE of `roots`, or raise.

    Path forms:
      - absolute (``/Users/...``) or ``~/...`` → expanded and checked directly.
        This is how the model phrases "look at my desktop" (``~/Desktop/x``).
      - relative (``notes.md``) → resolved against ``base`` when given (the
        configured workspace, for backward-compatible workspace-relative reads).
        With no base a relative path is ambiguous across multiple roots and is
        refused rather than guessed.

    A path inside none of the roots is a PathEscape (this is the whole boundary);
    a key or certificate name (`is_refused_name`) is a SecretFile even inside a root; a credential file the caller
    shows masked (`masked`, #1113). SBX-5b: another app's listed private data is AppData
    unless it is `app_data_ok`, the path this call's card was clicked for (`_refuse_app_data`)."""
    if not roots:
        raise PathEscape("nothing is readable — default read is off and no workspace is set")
    if not isinstance(user_path, str) or not user_path.strip():
        raise PathEscape("path is required")
    raw = user_path.strip()
    p = Path(raw)
    if raw.startswith("~") or p.is_absolute():
        resolved = p.expanduser().resolve()
    elif base is not None:
        resolved = (base / p).resolve()
    else:
        raise PathEscape(
            f"give an absolute or ~/ path (e.g. ~/Desktop/{raw}) — a bare name is "
            "ambiguous across your folders")
    if not any(_contained(resolved, r) for r in roots):
        raise PathEscape(f"path is outside the readable folders: {user_path}")

    def refuse_closed() -> None:
        _refuse_arslan_data(resolved, user_path, roots, verb="read", allowed=allowed)
        _refuse_app_data(resolved, user_path, app_data_ok, app_data)
    if is_refused_name(p.name) or goes_by(resolved, is_refused_name):       # #1113: a project's .env is masked instead
        asked = p.expanduser() if base is None else base / p.expanduser()
        if _listed_keynote(asked, resolved, refuse_closed):
            raise SecretFile(f"Arslan can't read a Keynote file ({resolved.name}). Keynote can export it as PowerPoint "
                             "or PDF")
        raise SecretFile(f"refusing to read a credential-shaped file: {resolved.name}")
    refuse_closed()
    return resolved
