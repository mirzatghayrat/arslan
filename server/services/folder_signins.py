"""v0.1.69: whether the work folder holds a sign-in for a built-in site that takes uploads.

A command in the sandbox reaches the package registries and GitHub without a question, because the places that hold
sign-ins are closed to it. One that lies in the work folder isn't: a command has to read that folder. So there the site
is no built-in one for the run, and it asks (`net_policy.admits`).

Two parts:

- Files that hold nothing else (`CLOSED_NAMES`) are closed to a sandboxed command by the profile, at any depth of the
  work folder (`command_sandbox.commands_profile`). No build reads them.
- Files that builds do read (git's config, `.npmrc`, `.yarnrc.yml`, `.env` files) are looked at here, when a run first
  asks the proxy for one of those sites (`Folder.place`): the work folder with its dependency folders left out, the
  settings git, npm and Yarn read from the folders above it, and those under the home folder a build reads. Once a turn.

What counts: a value with the shape of a token of that site, under any name; and, for tokens without a shape, a value
under a name the common tools read. A name whose value only points to a variable (`${NPM_TOKEN}`) is none.

It fails closed: a folder too large to look through, or one that takes longer than `LOOK_S`, a file that can't be read,
or an error counts as holding one, and the card says which.

A value is compared and dropped. What leaves this module is the site and the place: a file and a line of it, and one of
the names written here, never text read from a file. The place goes on the user's card, not to the model.

Not seen: a token with no known shape under no known name or in another file, one written after the look in the same
turn, one a command's own text carries, one in another folder that commands can read (a project beside this one, the
folder above it), and one in the shell's start-up files under home (`.zshrc`, `.zshenv`, `.zprofile`, `.bash_profile`,
`.profile`).
"""
from __future__ import annotations

import asyncio
import os
import re
import stat
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

#: Closed to a sandboxed command by name at any depth of the work folder, as their twins under home are.
CLOSED_NAMES = (".pypirc", ".netrc", ".git-credentials")


@dataclass(frozen=True)
class Site:
    """A built-in site that takes uploads, with every host under it, and how its tokens are told."""
    hosts: tuple[str, ...]
    shape: re.Pattern[str]          # its tokens, wherever they stand
    names: frozenset[str]           # variables the common tools read one from
    real: Callable[[str], bool] | None = None               # of a word with that shape, where its form can be checked

    def token_in(self, text: str) -> bool:
        return any(self.real is None or self.real(match[0]) for match in self.shape.finditer(text))


def _shape(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9])(?:{pattern})")


_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _jsr_token(word: str) -> bool:
    """A JSR token ends in six characters that check the rest: its CRC-32 in base 62, filled up with zeros. As
    `generate_token` writes it: https://github.com/jsr-io/jsr/blob/main/api/src/token.rs"""
    check, end = zlib.crc32(word[:-6].encode()), ""
    for _ in range(6):
        check, digit = divmod(check, 62)
        end = _BASE62[digit] + end
    return word[-6:] == end


#: One row for each built-in site that takes uploads: a host goes on that list together with its row (a test).
SITES = (
    Site(("github.com",), _shape(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"),
         frozenset({"GITHUB_TOKEN", "GH_TOKEN", "GITHUB_PAT", "GH_PAT", "GITHUB_ACCESS_TOKEN", "GITHUB_API_TOKEN",
                    "HOMEBREW_GITHUB_API_TOKEN", "GITHUB_PERSONAL_ACCESS_TOKEN", "GIT_TOKEN"})),
    Site(("registry.npmjs.org", "registry.yarnpkg.com"), _shape(r"npm_[A-Za-z0-9]{30,}"),
         frozenset({"NPM_TOKEN", "NODE_AUTH_TOKEN", "NPM_AUTH_TOKEN", "YARN_NPM_AUTH_TOKEN", "YARN_NPM_AUTH_IDENT",
                    "NPM_CONFIG__AUTHTOKEN", "NPM_CONFIG__AUTH", "PNPM_CONFIG__AUTH",
                    "NPM_ACCESS_TOKEN", "NPM_PUBLISH_TOKEN"})),
    Site(("pypi.org",), _shape(r"pypi-[A-Za-z0-9_-]{16,}"),
         frozenset({"TWINE_PASSWORD", "UV_PUBLISH_TOKEN", "UV_PUBLISH_PASSWORD", "PYPI_TOKEN", "PYPI_API_TOKEN",
                    "PYPI_PASSWORD", "FLIT_PASSWORD", "HATCH_INDEX_AUTH", "POETRY_PYPI_TOKEN_PYPI",
                    "POETRY_HTTP_BASIC_PYPI_PASSWORD", "PDM_PUBLISH_PASSWORD", "MATURIN_PYPI_TOKEN", "MATURIN_PASSWORD"})),
    Site(("crates.io",), _shape(r"cio[A-Za-z0-9]{32,}"),
         frozenset({"CARGO_REGISTRY_TOKEN", "CARGO_REGISTRIES_CRATES_IO_TOKEN", "CRATES_IO_TOKEN", "CRATES_TOKEN"})),
    Site(("rubygems.org",), _shape(r"rubygems_[a-f0-9]{40,}"),
         frozenset({"GEM_HOST_API_KEY", "RUBYGEMS_API_KEY", "RUBYGEMS_AUTH_TOKEN"})),
    # The kinds (jsrp personal, jsrd device): https://jsr.io/docs/api; jsrw (web) and the form: `_jsr_token`'s source.
    # `deno publish` documents an option for its token and no variable.
    Site(("jsr.io",), _shape(r"jsr[dpw]_[0-9A-Za-z]{35}(?![0-9A-Za-z])"), frozenset(), _jsr_token),
)
_GITHUB, _NPM, _CRATES = SITES[0], SITES[1], SITES[3]

#: Folders a tool fills with other people's code or its own output: not looked through.
LEFT_OUT = frozenset({"node_modules", ".venv", "venv", "site-packages", "__pycache__", ".tox", ".nox", "bower_components",
                      "pods", ".gradle", ".mypy_cache", ".pytest_cache", ".ruff_cache"})
#: The look's bounds. Past one, the folder counts as holding a sign-in.
MAX_FOLDERS, MAX_ENTRIES, MAX_FILE = 20_000, 400_000, 1 << 20
#: How long a connection waits for the look. Past it the folder counts as holding one, until the look is done.
LOOK_S = 5.0
_MAX_INCLUDES = 20
TOO_LARGE = "it is too large to look through whole"
UNREADABLE = "a file or a folder in it can't be read"
NOT_KNOWN = "its folder isn't known"
TOO_LONG = "it took too long to look through"
#: Places that say no sign-in was seen: the card says "may hold".
UNSEEN = frozenset({TOO_LARGE, UNREADABLE, NOT_KNOWN, TOO_LONG})

#: Beside the home folder's closed sign-ins: settings there that installs and git read, which therefore stay open.
_HOME_FILES = ((".gitconfig", "git"), (".config/git/config", "git"), (".yarnrc.yml", "yarn"), (".yarnrc", "npm"),
               (".config/pnpm/rc", "npm"), ("Library/Preferences/pnpm/rc", "npm"),
               (".config/pnpm/auth.ini", "npm"), ("Library/Preferences/pnpm/auth.ini", "npm"),
               (".config/pnpm/config.yaml", "yarn"), ("Library/Preferences/pnpm/config.yaml", "yarn"),
               (".bunfig.toml", "bun"), (".cargo/config.toml", "cargo"), (".cargo/config", "cargo"))
#: What npm, pnpm and Yarn read from the folders above the one they run in.
_ABOVE = ((".npmrc", "npm"), (".yarnrc", "npm"), (".yarnrc.yml", "yarn"))
_ENV_EXAMPLE = re.compile(r"\.(?:example|sample|template|dist|defaults?)$")


def site_of(host: str) -> Site | None:
    """The row of a built-in host that takes uploads, or of one under it; None for a host that only serves downloads."""
    from server.services import net_policy
    if host in net_policy.UNREAD_HOSTS or host in net_policy.DOWNLOAD_HOSTS:
        return None
    return next((site for site in SITES if net_policy._covers(site.hosts, host)), None)


# ── a turn's look ────────────────────────────────────────────────────────────

class Folder:
    """The work folder of a run, and what a look at it found. Kept for the turn (`for_turn`), in memory."""

    def __init__(self, root: Path | None):
        self.root = root
        self._look: asyncio.Future | None = None
        self._until = 0.0

    async def place(self, host: str) -> str | None:
        """Where the folder holds a sign-in for the site of `host`, or None. The first question looks; every other one
        of the turn waits for that look, until `LOOK_S` after it began, and one asked later uses it once it is done."""
        site = site_of(host)
        if site is None:
            return None
        if self.root is None:
            return NOT_KNOWN
        if self._look is None:
            self._look = asyncio.ensure_future(asyncio.to_thread(_looked, self.root, Path.home()))
            self._until = asyncio.get_running_loop().time() + LOOK_S
        if not self._look.done():
            await asyncio.wait({self._look}, timeout=max(0.0, self._until - asyncio.get_running_loop().time()))
        return self._look.result().get(site.hosts[0]) if self._look.done() else TOO_LONG


def for_turn(root: Path | None) -> Folder:
    """The turn's one `Folder` for `root` (outside a turn, a new one: a run of its own)."""
    from server.orchestrator import untrusted
    kept = untrusted.turn_notes().setdefault("folder_signins", {})
    return kept.setdefault(str(root), Folder(root))


# ── the look ─────────────────────────────────────────────────────────────────

class _Found(dict):
    """A site's first host → the place, the first one found. `where` is a path with a line, and names from this file."""

    def add(self, site: Site | None, where: str) -> None:
        if site is not None:
            self.setdefault(site.hosts[0], where)

    def every(self, where: str) -> None:
        for site in SITES:
            self.add(site, where)


class _Bound(Exception):
    pass


def _looked(root: Path, home: Path) -> dict[str, str]:
    try:
        return look(root, home)
    except Exception:  # noqa: BLE001 — fails closed, and says nothing of what was read
        return {site.hosts[0]: UNREADABLE for site in SITES}


def look(root: Path, home: Path) -> dict[str, str]:
    """What `root` holds: a site's first host → the place."""
    found = _Found()
    root = Path(os.path.realpath(root))
    home = Path(os.path.realpath(home))
    if root == home or root in home.parents:        # never walked: too large, and macOS asks about folders in it
        found.every(TOO_LARGE)
        return found
    reader = _Reader(root, home, found)
    try:
        reader.walk()
        reader.above()
        for name, kind in _HOME_FILES:
            reader.file(home / name, kind)
    except _Bound:
        found.every(TOO_LARGE)
    return found


class _Reader:
    def __init__(self, root: Path, home: Path, found: _Found):
        self.root, self.home, self.found = root, home, found
        self.folders = self.entries = self.includes = 0
        self.seen: set[tuple[int, int]] = set()

    def shown(self, path) -> str:
        """`path` as the card names it. A folder or a file is named by whoever made it: a name that reads as a token
        isn't shown."""
        for base, short in ((self.root, ""), (self.home, "~/")):
            with_base = os.path.relpath(path, base)
            if not with_base.startswith(".."):
                text = short + with_base
                break
        else:
            text = str(path)
        if any(site.shape.search(text) for site in SITES):
            return "a file in it"
        return "".join(c if c.isprintable() else "?" for c in text)[-200:]

    def listing(self, folder) -> list[os.DirEntry]:
        self.folders += 1
        if self.folders > MAX_FOLDERS:
            raise _Bound
        try:
            with os.scandir(folder) as entries:
                out = []
                for entry in entries:
                    self.entries += 1
                    if self.entries > MAX_ENTRIES:
                        raise _Bound
                    out.append(entry)
                return out
        except OSError as exc:
            self.refused(folder, exc)
            return []

    def refused(self, path, exc: OSError) -> None:
        """What can't be opened counts, unless a command couldn't open it either: it isn't there, or another user's."""
        if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
            return
        try:
            info = os.stat(path)
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError:
            info = None
        if info is None or info.st_uid == os.getuid():
            self.found.every(f"{self.shown(path)}, which can't be read")

    def walk(self) -> None:
        left = [str(self.root)]
        while left:
            for entry in self.listing(left.pop()):
                name = entry.name.casefold()
                if name == ".git":
                    self.repository(entry.path)
                    continue
                kind = _kind(name)
                if kind is not None and not entry.is_dir(follow_symlinks=False):
                    self.file(entry.path, kind)
                elif name in CLOSED_NAMES:
                    self.closed(entry)
                elif name not in LEFT_OUT and entry.is_dir(follow_symlinks=False):
                    left.append(entry.path)

    def closed(self, entry: os.DirEntry) -> None:
        """The profile closes these by name. Through a link the kernel sees the other end's name, so a link to a file
        that isn't closed counts."""
        if entry.is_symlink() and os.path.basename(os.path.realpath(entry.path)).casefold() not in CLOSED_NAMES:
            self.found.every(self.shown(entry.path))

    def above(self) -> None:
        """What git and the package managers read from the folders above the work folder: the nearest repository, and
        each one's settings, up to the home folder."""
        repository = os.path.lexists(self.root / ".git")
        for folder in self.root.parents:
            if folder == self.home:
                break
            if not repository and os.path.lexists(folder / ".git"):
                repository = True
                self.repository(folder / ".git")
            for name, kind in _ABOVE:
                self.file(folder / name, kind)

    # git ─────────────────────────────────────────────────────────────────────

    def repository(self, git) -> None:
        """A repository's settings: its folder's, or, where `.git` is a file (a linked worktree, a submodule), those of
        the folder it names and of the one shared with the main checkout."""
        git = str(git)
        if not os.path.isdir(git):
            text = self.text(git)
            if text is None or not text.startswith("gitdir:"):
                return
            git = os.path.join(os.path.dirname(git), text[7:].strip())
            shared = self.text(os.path.join(git, "commondir"))
            if shared:
                self.settings(os.path.join(git, shared.strip()))
        self.settings(git)
        for name in ("worktrees", "modules"):
            left = [os.path.join(git, name)]
            while left:
                for entry in self.listing(left.pop()):
                    if entry.name in ("config", "config.worktree"):
                        self.file(entry.path, "git")
                    elif entry.name not in ("objects", "refs", "logs", "hooks") and entry.is_dir(follow_symlinks=False):
                        left.append(entry.path)

    def settings(self, git: str) -> None:
        for name in ("config", "config.worktree"):
            self.file(os.path.join(git, name), "git")

    # one file ────────────────────────────────────────────────────────────────

    def text(self, path) -> str | None:
        """A file's text, or None. Read through the file opened: one that isn't an ordinary file (a password manager
        may put a pipe there) or is too large counts, unread."""
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError as exc:
            self.refused(path, exc)
            return None
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) in self.seen:
                return None
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
                self.found.every(f"{self.shown(path)}, which can't be looked at")
                return None
            self.seen.add((info.st_dev, info.st_ino))
            try:
                return handle.read(MAX_FILE).replace(b"\0", b"").decode("utf-8", "replace")
            except OSError as exc:
                self.refused(path, exc)
                return None

    def file(self, path, kind: str) -> None:
        text = self.text(path)
        if text is None:
            return
        shown = self.shown(path)
        for number, line in enumerate(text.splitlines(), 1):
            for site in SITES:
                if site.token_in(line):
                    self.found.add(site, f"{shown}, line {number}")
        for number, site, what in _READERS[kind](self, text, path):
            self.found.add(site, f"{shown}, line {number}: {what}")


def _kind(name: str) -> str | None:
    if name in (".npmrc", ".yarnrc"):
        return "npm"
    if name == ".yarnrc.yml":
        return "yarn"
    if name == ".gitmodules":
        return "git"
    if name == ".env" or name.startswith(".env.") or name == ".envrc" or name.endswith(".env"):
        return "example" if _ENV_EXAMPLE.search(name) else "env"
    return None


# ── what stands under a known name ───────────────────────────────────────────

_POINTS = re.compile(r"\$\{?\w+(?::?-)?\}?\??|\$\(.*\)|%\w+%")


def _value(text: str) -> bool:
    """Whether a setting has a value: not empty, not a comment, and not only the name of a variable."""
    text = text.strip()
    if text[:1] in "\"'" and text[:1]:
        text = text[1:].partition(text[0])[0].strip()
    else:
        text = re.split(r"\s#", text)[0].strip()
    return bool(text) and not text.startswith("#") and _POINTS.fullmatch(text) is None


def _lines(text: str):
    return ((n, line) for n, line in enumerate(text.splitlines(), 1) if line.strip()[:1] not in ("", "#", ";"))


_ENV_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*[=:](.*)")


def _env(reader, text, path):
    for number, line in _lines(text):
        match = _ENV_LINE.match(line)
        if match is None:
            continue
        for site in SITES:
            named = next((name for name in site.names if name == match.group(1).upper()), None)
            if named is not None and _value(match.group(2)):
                yield number, site, named


_NPM_LINE = re.compile(r"""\s*["']?(?://([^/:\s]+)[^\s=]*?:)?(?:_authToken|_auth|_password)["']?(?:\s*=|\s)(.*)""", re.I)


def _npm(reader, text, path):
    for number, line in _lines(text):
        match = _NPM_LINE.match(line)
        if match is not None and _value(match.group(2)):
            yield number, _NPM if match.group(1) is None else _site(match.group(1)), "a registry's sign-in"


_YARN_LINE = re.compile(r"""(\s*)["']?(?:(?:https?:)?//([^/:"'\s]+)[^"'\s]*?|(npmAuthToken|npmAuthIdent|authToken)|[^"'\s]+)["']?\s*:(?:\s+(.*))?$""")


def _yarn(reader, text, path):
    """Yarn's settings and pnpm's `_auth` are YAML; of it only this is read: a setting, and the registry it is written
    under."""
    under: tuple[int, str] | None = None
    for number, line in _lines(text):
        match = _YARN_LINE.match(line)
        if match is None:
            continue
        depth = len(match.group(1))
        if under is not None and depth <= under[0]:
            under = None
        if match.group(2):
            under = depth, match.group(2)
        elif match.group(3) and _value(match.group(4) or ""):
            yield number, _NPM if under is None else _site(under[1]), "a registry's sign-in"


def _cargo(reader, text, path):
    """A `token` in Cargo's own settings: crates.io's, whatever table it stands in."""
    for number, line in _lines(text):
        if (match := re.match(r"\s*(?:[\w.-]*\.)?token\s*=(.*)", line)) and _value(match.group(1)):
            yield number, _CRATES, "a registry's sign-in"


def _bun(reader, text, path):
    for number, line in _lines(text):
        if (match := re.search(r"\b(?:token|password)\s*=(.*)", line)) and _value(match.group(1)):
            yield number, _NPM, "a registry's sign-in"


_GIT_SECTION = re.compile(r"""\s*\[\s*([\w.-]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\]""")
_ADDRESS = re.compile(r"""://[^/\s@"']*:([^@/\s"']+)@([^/\s:"'\]]+)""")
_HOST_IN = re.compile(r"(?:\w+://)?(?:[^/@]*@)?([^/:\s]+)")


def _git(reader, text, path):
    """git's settings: credentials in an address, a header that signs in, a store kept in an open file, and a helper
    that says the password itself. Files it includes are read as it reads them, whatever their condition."""
    section = sub = ""
    whole = re.sub(r"\\\r?\n", "", text)
    for number, line in _lines(whole):
        for match in _ADDRESS.finditer(line):
            if _value(match.group(1)):
                yield number, _site(match.group(2)), "a sign-in in an address"
        if (match := _GIT_SECTION.match(line)) is not None:
            section, sub, line = match.group(1).casefold(), match.group(2) or "", line[match.end():]
        key, _, value = line.partition("=")
        key, value = key.strip().casefold(), value.strip().strip('"')
        where = _HOST_IN.match(sub) if sub else None
        site = _site(where.group(1)) if where else _GITHUB
        if section == "http" and key == "extraheader" and re.search(r"auth|token|cookie", value, re.I):
            yield number, site, "a header that signs in"
        elif section == "credential" and key == "helper" and _open_store(value, path):
            yield number, site, "a store of sign-ins"
        elif section in ("include", "includeif") and key == "path" and reader.includes < _MAX_INCLUDES:
            reader.includes += 1
            reader.file(os.path.join(os.path.dirname(path), os.path.expanduser(value)), "git")


def _open_store(helper: str, path) -> bool:
    if helper.startswith("!"):
        return re.search(r"password", helper, re.I) is not None
    match = re.search(r"""--file[=\s]\s*["']?([^"'\s]+)""", helper)
    return match is not None and os.path.basename(match.group(1)).casefold() not in CLOSED_NAMES


def _site(host: str) -> Site | None:
    from server.services import net_policy
    name = net_policy.normalize(host)
    return None if name is None else next((site for site in SITES if net_policy._covers(site.hosts, name)), None)


_READERS = {"env": _env, "example": lambda *_: (), "npm": _npm, "yarn": _yarn, "git": _git, "cargo": _cargo, "bun": _bun}
