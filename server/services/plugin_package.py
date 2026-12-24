"""CAP7b: a plugin (Claude Code's format; Codex's manifest and `mcp.json` read the same way) as one install.

A plugin is read at one pinned commit from one archive of its own repository. Only skills and MCP servers are
accepted: hooks, commands, agent definitions or anything not recognised refuse the whole plugin. Everything is prepared
before one card (each skill as `skill_import` prepares it, each package locked by `capability_install.prepare`), so a
yes adds exactly what was shown, or nothing stays.

What's installed is ordinary: a `capability_sources` row of kind "plugin", its skills with `SkillPack.source_id` set to
that row, and each MCP server its own `kind="mcp"` row (`candidate_id` "plugin:<parent id>:<name>"), which keeps the
per-server lock, scan, test, tool pin and sign-in. No folder of the plugin's is kept: every file lands where a single
install's does, inside Arslan's data folder, so what needs `${CLAUDE_PLUGIN_ROOT}` is refused. The group switches and
goes as one, and a changed tool list on any server stops the whole plugin.

The one-click list applies to its connections, as it does to a single one (`capability_allowlist`): a package by the
plugin's own repository, a remote by its address. One off the list makes the whole plugin "add by hand". Skills aren't
held to the list, as a single skill isn't.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import posixpath
import re
import tarfile
import unicodedata
import uuid
import zlib
from dataclasses import dataclass
from datetime import datetime

import httpx
from sqlalchemy import select, update

from server.db import session as db_session
from server.db.models import CapabilitySource, MCPServer, SkillPack
from server.orchestrator import untrusted
from server.services import (capability_allowlist, capability_install, capability_runtime, connection_secrets, mcp_pin,
                             osv_check, plugin_hooks, skill_import)

logger = logging.getLogger(__name__)

MANIFESTS = (".claude-plugin/plugin.json", "plugin.json", ".codex-plugin/plugin.json")
MCP_FILES = (".mcp.json", "mcp.json")
#: Manifest keys that describe a plugin and add nothing to what it does. Any key not here and not `skills` or
#: `mcpServers` refuses it: an allowlist, so a new kind of part isn't installed by not being recognised.
_ABOUT = frozenset({"$schema", "name", "displayName", "version", "description", "author", "homepage", "repository",
                    "license", "keywords", "metadata", "defaultEnabled", "icon", "documentationUrl", "supportUrl",
                    "privacyPolicyUrl", "termsOfServiceUrl"})
_KEY_CODES = {"hooks": "hooks", "commands": "commands", "agents": "agents", "lspServers": "lsp"}
#: What a plugin's folders hold when it carries a part Arslan doesn't take, as (path or folder, code).
_PARTS = (("hooks/", "hooks"), ("commands/", "commands"), ("agents/", "agents"), (".lsp.json", "lsp"),
          ("output-styles/", "other"), ("themes/", "other"), ("workflows/", "other"), ("monitors/", "other"),
          ("bin/", "other"), ("settings.json", "other"), (".app.json", "other"))
#: CAP8-2's hook rule (the user's, 2026-11-10), for a plugin imported from Claude Code only: a hook is judged by its
#: event's name, never by what it runs. On these 16 a hook can't block or stop anything, so a plugin whose hooks all
#: fire on them comes in with its hooks never registered or run (HOOK-1 stores them, still "won't run"). Any other
#: event, or one not recognised (names are matched exactly), refuses the whole plugin; PreToolUse, UserPromptSubmit
#: and Stop are read for the refusal's display first (`plugin_hooks.GUARD_EVENTS`), until HOOK-3 runs them.
#: Events: https://code.claude.com/docs/en/hooks
QUIET_HOOK_EVENTS = frozenset({
    "SessionStart", "Setup", "PermissionDenied", "PostToolUse", "PostToolUseFailure", "Notification", "MessageDisplay",
    "SubagentStart", "StopFailure", "InstructionsLoaded", "CwdChanged", "DirectoryAdded", "FileChanged", "PostCompact",
    "PostModelSwitch", "SessionEnd"})
HOOKS_FILE = "hooks/hooks.json"
#: The names Claude Code opens by one fixed spelling, inside a plugin ("/" at the end: a folder). The default macOS
#: disk opens each for any letter case or Unicode form that folds to it, so each is found that way (`_one_spelling`).
_FIXED = (*MANIFESTS, *MCP_FILES, HOOKS_FILE, *(part for part, _ in _PARTS), "skills/", ".claude-plugin/",
          ".codex-plugin/")
_FOLDER_VARS = re.compile(r"\$\{?(?:CLAUDE_PLUGIN_ROOT|CLAUDE_PLUGIN_DATA|CLAUDE_SKILL_DIR|PLUGIN_ROOT|PLUGIN_DATA)\b")
_ANY_VAR = re.compile(r"\$\{")
_WHOLE_VAR = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_HEADER_NAME = re.compile(r"[A-Za-z0-9_-]+")
#: Env a plugin's connection can't set, fixed or asked for: it would load other code into the program the card shows,
#: send the program's traffic somewhere else, or stop checking who answers. Any case. The card's fixed values show the
#: rest, and the lock only holds what the runtime is told to load.
_UNSAFE_ENV = re.compile(
    r"(DYLD_|LD_|GIT_|NPM_CONFIG_).*|.*_PROXY"
    r"|NODE_(OPTIONS|PATH|COMPILE_CACHE|TLS_REJECT_UNAUTHORIZED|EXTRA_CA_CERTS|USE_ENV_PROXY)"
    r"|PYTHON(PATH|HOME|STARTUP|USERBASE|WARNINGS|BREAKPOINT|INSPECT|PYCACHEPREFIX|EXECUTABLE|HTTPSVERIFY)"
    r"|PATH|BASH_ENV|ENV|ZDOTDIR|PERL5(OPT|LIB)|RUBY(OPT|LIB)|_?JAVA_(TOOL_)?OPTIONS|JDK_JAVA_OPTIONS|CLASSPATH"
    r"|SHELLOPTS|BASHOPTS|PS4|PROMPT_COMMAND|OPENSSL_(CONF|MODULES|ENGINES)|__PYVENV_LAUNCHER__"
    r"|SSL_CERT_(FILE|DIR)|REQUESTS_CA_BUNDLE|CURL_CA_BUNDLE"
    r"|(UV|PIP)_(INDEX|INDEX_URL|DEFAULT_INDEX|EXTRA_INDEX_URL|FIND_LINKS|CONFIG_FILE)", re.I)
#: Headers that ask the remote's front end to route the call somewhere other than the address on the card.
_UNSAFE_HEADER = re.compile(r"host|forwarded|x-forwarded-host|x-original-url|x-rewrite-url", re.I)
_PINNED = re.compile(r"(@?[^@=\s]+)(?:@|==)([^@=\s]+)")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_SHA = re.compile(r"[0-9a-f]{40}")
_REMOTE_TYPES = (None, "http", "streamable-http")
_RUNTIMES = {"npx": ("node", "npm"), "uvx": ("uv", "pypi")}

CODELOAD = "https://codeload.github.com"
ARCHIVE_TIMEOUT_S = 30.0
MAX_ARCHIVE_BYTES = 30 * 1024 * 1024
MAX_UNPACKED_BYTES = 120 * 1024 * 1024
MAX_FILE_BYTES = 1_000_000
MAX_CONNECTIONS = 10
MAX_VALUE_CHARS = 500         # an argument's limit too (`capability_install.start_arguments`)


class Refused(Exception):
    """This plugin can't be added: `code` says why, `part` names which part. `by_hand`: why the one-click list doesn't
    cover that part, when the code is "add_by_hand". `rows` (HOOK-1): a protection refused it, and these are its
    hooks as read, for the refusal to show (`plugin_hooks.rows`)."""

    def __init__(self, code: str, part: str = "", by_hand: str | None = None, rows: list[dict] | None = None):
        super().__init__(f"{code}: {part}" if part else code)
        self.code, self.part, self.by_hand, self.rows = code, part, by_hand, rows


@dataclass
class Snapshot:
    """One commit of a repository, read whole: every file is what the card shows and the install writes, so nothing
    is fetched a second time and GitHub's API (60 calls an hour without a token) isn't touched."""
    repo: str
    sha: str
    files: dict[str, bytes]

    def text(self, path: str) -> str:
        return self.files[path].decode("utf-8", "replace")


def read_archive(repo: str, data: bytes) -> Snapshot:
    """Plain files only, by plain paths: a link or an odd name isn't a file of this plugin. The archive's pax header
    names the commit it was made from (GitHub writes it there), as `capability_search.index_archive` reads it."""
    files: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            for member in archive:
                total += member.size
                if total > MAX_UNPACKED_BYTES:
                    raise Refused("too_large", repo)
                rel = member.name.split("/", 1)[1] if "/" in member.name else ""
                if member.isfile() and member.size <= MAX_FILE_BYTES and skill_import._plain_path(rel):
                    content = archive.extractfile(member)
                    if content is not None:
                        files[rel] = content.read()
            sha = (archive.pax_headers or {}).get("comment") or ""
    except (tarfile.TarError, EOFError, OSError, zlib.error) as exc:       # a download cut short, or not an archive
        raise Refused("unreadable", repo) from exc
    if not _SHA.fullmatch(sha):
        raise Refused("not_pinned", repo)
    return Snapshot(repo=repo, sha=sha, files=files)


async def snapshot(repo: str, ref: str | None = None) -> Snapshot:
    """The repository at the commit its default branch points at now. A marketplace's pinned commit (`ref`) has to be
    that commit, else the plugin is refused (`moved`): GitHub serves a commit of any fork under the repository's own
    name, so an archive read at `ref` could hold files the repository's owner never had, while the one-click list
    checks that owner. A redirect isn't followed: it would read another repository than the one checked."""
    if not _REPO.fullmatch(repo or "") or not skill_import._plain_path(repo):      # `..` fits the pattern's characters
        raise Refused("not_github", str(repo))
    if ref and not _SHA.fullmatch(ref):
        raise Refused("not_pinned", ref)
    body = bytearray()
    try:
        async with httpx.AsyncClient(timeout=ARCHIVE_TIMEOUT_S, follow_redirects=False) as client:
            async with client.stream("GET", f"{CODELOAD}/{repo}/tar.gz/HEAD") as r:
                if r.status_code != 200:
                    raise Refused("unreachable", repo)
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_ARCHIVE_BYTES:
                        raise Refused("too_large", repo)
    except httpx.HTTPError as exc:
        raise Refused("unreachable", repo) from exc
    snap = await asyncio.to_thread(read_archive, repo, bytes(body))
    if ref and snap.sha != ref:
        raise Refused("moved", ref)
    return snap


def _join(root: str, rel: str) -> str:
    return f"{root}/{rel}" if root and rel else root or rel


def _inside(value) -> str:
    """A manifest's path as a path inside the plugin, without the `./`. `.` is the plugin's own folder."""
    text = str(value)
    plain = text[2:] if text.startswith("./") else text
    if plain in ("", "."):
        return ""
    if not skill_import._plain_path(plain):
        raise Refused("path_outside", text)
    return plain


def fold(path: str) -> str:
    """A path as a disk that ignores letter case and Unicode form compares it (APFS, the macOS default): `Hooks`,
    `HOOKS`, `hooKs` (KELVIN SIGN) and `hookſ` (LONG S) are all `hooks`."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", path).casefold())


def _under(path: str, name: str) -> bool:
    return path == name or (name.endswith("/") and path.startswith(name))


def _one_spelling(snap: Snapshot, root: str, names: tuple = _FIXED) -> None:
    """Raises Refused("unreadable", naming the file) for a file that disk opens as one of `names` (or inside one) by
    another spelling, which Claude Code would read and Arslan's exact lookup wouldn't, and for two files it would open
    as one, of which Claude Code reads either."""
    prefix = f"{root}/" if root else ""
    seen: dict[str, str] = {}
    for path in snap.files:
        rel = path[len(prefix):] if path.startswith(prefix) else None
        if rel is None:
            continue
        if seen.setdefault(fold(rel), rel) != rel or any(_under(fold(rel), fold(name)) and not _under(rel, name)
                                                         for name in names):
            raise Refused("unreadable", rel)


def _manifest(snap: Snapshot, root: str) -> dict:
    for name in MANIFESTS:
        path = _join(root, name)
        if path in snap.files:
            try:
                manifest = json.loads(snap.text(path))
            except ValueError as exc:
                raise Refused("unreadable", name) from exc
            if not isinstance(manifest, dict):
                raise Refused("unreadable", name)
            return manifest
    raise Refused("not_a_plugin", snap.repo)


def _only_skills_and_connections(manifest: dict, snap: Snapshot, root: str, hooks: bool = False) -> None:
    """`hooks` (an import): the hook rule judges them instead (`quiet_hooks`)."""
    for key in manifest:
        if key == "hooks" and hooks:
            continue
        if key in _KEY_CODES:
            raise Refused(_KEY_CODES[key], key)
        if key not in _ABOUT and key not in ("skills", "mcpServers"):
            raise Refused("other", key)
    prefix = _join(root, "")
    prefix = f"{prefix}/" if prefix else ""
    for path in sorted(snap.files):
        if not path.startswith(prefix):
            continue
        rel = path[len(prefix):]
        for part, code in _PARTS:
            if (rel == part or (part.endswith("/") and rel.startswith(part))) and not (hooks and part == "hooks/"):
                raise Refused(code, rel)


def _reader(snap: Snapshot, root: str, skill_dir: str = "") -> plugin_hooks.Reader:
    """A hook's `${CLAUDE_PLUGIN_ROOT}/…` (or, in a skill's frontmatter, `${CLAUDE_SKILL_DIR}/…`) file of this plugin,
    for its digest (`plugin_hooks._scripts`)."""
    def read(var: str, rel: str) -> tuple[str, bytes] | None:
        inside = rel if var == "CLAUDE_PLUGIN_ROOT" else _join(skill_dir, rel)
        data = snap.files.get(_join(root, inside))
        return (inside, data) if data is not None else None
    return read


def quiet_hooks(manifest: dict, snap: Snapshot, root: str, connections: dict[str, str],
                gathered: plugin_hooks.Gathered) -> None:
    """Every hook of an imported plugin, one row each (`plugin_hooks.rows`), into `gathered`, from where Claude Code
    reads them: `hooks/hooks.json` and the manifest's `hooks` (a path, the event map itself, or a list of either; a
    file wraps the map in `hooks`). Raises Refused; a protection's refusal is held in `gathered` until every place is
    read, and raised by its `done` (`judged_hooks`)."""
    read = _reader(snap, root)

    def of_file(rel: str) -> list[dict]:
        path = _join(root, rel)
        if not rel.endswith(".json") or path not in snap.files:
            raise Refused("unreadable", rel)
        try:
            data = json.loads(snap.text(path))
        except (ValueError, RecursionError) as exc:
            raise Refused("unreadable", rel) from exc
        return plugin_hooks.rows(data.get("hooks") if isinstance(data, dict) else None, rel, connections, read)

    if _join(root, HOOKS_FILE) in snap.files:
        gathered.add(lambda: of_file(HOOKS_FILE))
    declared = manifest.get("hooks")
    for value in declared if isinstance(declared, list) else [declared] if declared is not None else []:
        gathered.add(lambda value=value: plugin_hooks.rows(value, "hooks", connections, read) if isinstance(value, dict)
                     else of_file(_inside(value)))


def skill_hooks(manifest: dict, snap: Snapshot, root: str, connections: dict[str, str],
                gathered: plugin_hooks.Gathered) -> None:
    """Each of this plugin's skills' frontmatter hooks, through the one reader every skill's goes through
    (`skill_import.frontmatter_hook_rows`), into `gathered`. A SKILL.md that doesn't parse is refused later."""
    prefix = f"{root}/" if root else ""
    for path in _skill_files(manifest, snap, root):
        raw = snap.text(path)
        if skill_import.parse_skill_md(raw, path) is None:
            continue
        rel = path[len(prefix):]

        def read(raw=raw, rel=rel) -> list[dict]:
            try:
                return skill_import.frontmatter_hook_rows(raw, connections, where=rel,
                                                          read=_reader(snap, root, posixpath.dirname(rel)))
            except skill_import.HookRefused as exc:
                raise Refused(exc.code, exc.part, rows=exc.rows) from None
        gathered.add(read)


def _connection_names(manifest: dict, snap: Snapshot, root: str) -> dict[str, str]:
    """{each name Claude Code gives a connection of this plugin in `mcp__<name>__<tool>`: its name}: its own, and
    `plugin_<plugin>_<server>`. None when they can't be read: `parts` refuses that plugin afterwards."""
    try:
        servers = _servers(manifest, snap, root)
    except Refused:
        return {}
    plugin = manifest.get("name")
    return {**{name: name for name in servers},
            **({f"plugin_{plugin}_{name}": name for name in servers} if isinstance(plugin, str) and plugin else {})}


def judged_hooks(snap: Snapshot, root: str = "") -> list[dict]:
    """Every hook of an imported plugin (CAP8-2, HOOK-1), one row each with its id, judged before any other part can
    refuse it, so no other refusal hides a blocking one (an update is judged again by this verdict): `quiet_hooks`,
    then each skill's frontmatter hooks (`skill_hooks`). Raises Refused, as `plugin_hooks.rows`: a protection's
    refusal carries every hook read (`Refused.rows`)."""
    _one_spelling(snap, root)
    manifest = _manifest(snap, root)
    connections = _connection_names(manifest, snap, root)
    gathered = plugin_hooks.Gathered()
    quiet_hooks(manifest, snap, root, connections, gathered)
    skill_hooks(manifest, snap, root, connections, gathered)
    return gathered.done()


def _skill_files(manifest: dict, snap: Snapshot, root: str) -> list[str]:
    extra = manifest.get("skills")
    folders = ["skills", *(_inside(v) for v in (extra if isinstance(extra, list) else [extra] if extra else []))]
    _one_spelling(snap, root, tuple(f"{folder}/" for folder in folders if folder))
    found: list[str] = []
    for folder in folders:
        base = _join(root, folder)
        prefix = f"{base}/" if base else ""
        for path in sorted(snap.files):
            rel = path[len(prefix):] if path.startswith(prefix) else None
            leaf = (rel or "").rsplit("/", 1)[-1]
            if rel is not None and rel.count("/") <= 1 and fold(leaf) == fold("SKILL.md") and leaf != "SKILL.md":
                raise Refused("unreadable", path)                      # Claude Code's disk opens it as SKILL.md
            if rel is not None and (rel == "SKILL.md" or (rel.endswith("/SKILL.md") and rel.count("/") == 1)):
                if path not in found:
                    found.append(path)
    if len(found) > skill_import._MAX_SKILLS_PER_SCAN:
        raise Refused("too_many", "skills")
    return found


def _servers(manifest: dict, snap: Snapshot, root: str) -> dict[str, dict]:
    """The plugin's MCP servers: its config file, then the manifest's, a later one of a name replacing an earlier one
    (as Claude Code reads them)."""
    def of(data) -> dict:
        data = data.get("mcpServers", data) if isinstance(data, dict) else None
        if not isinstance(data, dict):
            raise Refused("unreadable", "mcpServers")
        return data

    def from_file(rel: str) -> dict:
        path = _join(root, rel)
        if not rel.endswith(".json") or path not in snap.files:      # a .mcpb bundle or an address: nothing to read here
            raise Refused("cannot_pin", rel)
        try:
            return of(json.loads(snap.text(path)))
        except ValueError as exc:
            raise Refused("unreadable", rel) from exc

    servers: dict[str, dict] = {}
    for name in MCP_FILES:
        if _join(root, name) in snap.files:
            servers.update(from_file(name))
    declared = manifest.get("mcpServers")
    for value in declared if isinstance(declared, list) else [declared] if declared else []:
        servers.update(of(value) if isinstance(value, dict) else from_file(_inside(value)))
    if len(servers) > MAX_CONNECTIONS:
        raise Refused("too_many", "mcpServers")
    return servers


def _license(snap: Snapshot, root: str) -> tuple[str | None, str | None]:
    """The plugin's own license file, else its repository's: read at the pinned commit, by its wording."""
    for folder in ([root, ""] if root else [""]):
        for name in skill_import._LICENSE_NAMES:
            path = _join(folder, name)
            if path in snap.files:
                return skill_import.detect_license(snap.text(path)), path
    return None, None


def _part_candidate(plugin: dict, name: str, **fields) -> dict:
    """An MCP server of a plugin, shaped as the search shapes a candidate: `capability_install` takes it as it is."""
    return {"id": f"plugin-part:{name}", "kind": "mcp", "name": name, "summary": plugin.get("summary") or "",
            "source": "plugin", "source_url": plugin.get("source_url"), "repo": plugin.get("repo"), "not_here": None,
            "path": None, "stars": None, "pushed_days": None,
            "license": {"spdx": None, "read_from": None, "verdict": "unknown"}, **fields}


def _whole(name: str, value) -> str:
    """A value a connection starts with, which the card shows as it runs: one the card couldn't show whole (hidden
    characters, or too long to show) refuses the plugin, since nothing is cut or cleaned between the two."""
    if not isinstance(value, str) or untrusted.clean_name(value, MAX_VALUE_CHARS) != value:
        raise Refused("unreadable", name)
    return value


def setting_names(name: str, settings, valid: re.Pattern, unsafe: re.Pattern | None) -> dict:
    """A connection's `env` or `headers`: its shape, and no name `unsafe` holds. Absent is none. CAP8-1 shares this: it
    never shows a value, so the values aren't read here."""
    if settings is None:
        return {}
    if not isinstance(settings, dict):
        raise Refused("unreadable", name)
    for key in settings:
        if not valid.fullmatch(key):
            raise Refused("unreadable", name)
        if unsafe is not None and unsafe.fullmatch(key):
            raise Refused("unsafe_setting", f"{name}: {key}")
    return settings


def _settings(name: str, settings, valid: re.Pattern, unsafe: re.Pattern) -> dict[str, str]:
    """A plugin's `env` or `headers`, which its card shows, so each value has to show whole."""
    for value in setting_names(name, settings, valid, unsafe).values():
        _whole(name, value)
    return settings or {}


def _env_keys(name: str, env) -> tuple[list[dict], dict]:
    """What the config asks the user for, and what it says itself. Only a value that is wholly one variable can be
    asked for: anything else with a variable in it can't be read."""
    keys, fixed = [], {}
    for key, value in _settings(name, env, _ENV_NAME, _UNSAFE_ENV).items():
        if _WHOLE_VAR.fullmatch(value):
            keys.append({"name": key, "required": True, "secret": True, "description": ""})
        elif _ANY_VAR.search(value):
            raise Refused("cannot_pin", name)
        else:
            fixed[key] = value
    return keys, fixed


def remote_url(name: str, spec: dict) -> str:
    """A remote's address, as written: one that names a variable can't be pinned to the card or the sheet."""
    url = spec.get("url")
    if spec.get("type") not in _REMOTE_TYPES or not isinstance(url, str) or _ANY_VAR.search(url):
        raise Refused("cannot_pin", name)
    return _whole(name, url)


def _remote(plugin: dict, name: str, spec: dict, allow: dict) -> dict:
    url = remote_url(name, spec)
    why = capability_allowlist.listed_remote(url, allow) if allow is not None else None     # None: an import (CAP8-2)
    if why:
        raise Refused("add_by_hand", name, by_hand=why)
    keys, fixed = [], {}
    for header, value in _settings(name, spec.get("headers"), _HEADER_NAME, _UNSAFE_HEADER).items():
        if _ANY_VAR.search(value):
            keys.append({"name": header, "required": True, "secret": True, "description": value})
        else:
            fixed[header] = value
    return {"candidate": _part_candidate(plugin, name, runtime="remote", version=None, package=None,
                                         remote={"url": url}, needs={"keys": keys, "network": True}), "env": fixed}


def package_line(name: str, spec: dict) -> tuple[str, list[str]]:
    """`npx` or `uvx`, by those bare names, and one package: the command, and its package then the package's arguments.
    Only the plain form is read: its options decide which argument is the package, and a variable in an argument can't
    be locked or asked for."""
    command = spec.get("command")
    if not isinstance(command, str) and command is not None:
        raise Refused("unreadable", name)
    if command not in _RUNTIMES:
        raise Refused("runs_from_source", name)
    args = spec.get("args", [])
    if not isinstance(args, list):
        raise Refused("unreadable", name)
    args = [_whole(name, a) for a in args]
    if any(_ANY_VAR.search(a) for a in args):
        raise Refused("cannot_pin", name)
    while args and args[0] in ("-y", "--yes"):
        args.pop(0)
    if not args or args[0].startswith("-"):
        raise Refused("cannot_pin", name)
    return command, args


async def pinned_package(parent: dict, name: str, command: str, args: list[str], keys: list[dict], fixed: dict) -> dict:
    """That line, locked as a Registry package is: its candidate, and the `env` it starts with."""
    try:
        pinned = (await mcp_pin.pin(command, [args[0]], fixed))[0]
    except mcp_pin.PinRefused as exc:
        raise Refused("cannot_pin", name) from exc
    match = _PINNED.fullmatch(pinned)
    if match is None:
        raise Refused("cannot_pin", name)
    runtime, registry = _RUNTIMES[command]
    package = {"registry_type": registry, "identifier": match.group(1), "version": match.group(2),
               "arguments": [{"type": "positional", "value": a} for a in args[1:]]}
    return {"candidate": _part_candidate(parent, name, runtime=runtime, version=match.group(2), package=package,
                                         remote=None, needs={"keys": keys, "network": None}), "env": fixed}


async def _package(plugin: dict, name: str, spec: dict, allow: dict) -> dict:
    """A package has no Registry publisher here, so the plugin's own repository answers to the list."""
    command, args = package_line(name, spec)
    keys, fixed = _env_keys(name, spec.get("env"))
    why = await capability_allowlist.confirm_repository(plugin, allow) if allow is not None else None
    if why:
        raise Refused("add_by_hand", name, by_hand=why)
    return await pinned_package(plugin, name, command, args, keys, fixed)


async def _skills(snap: Snapshot, paths: list[str], spdx_and_path: tuple, prepare_one=None) -> list[dict]:
    """`prepare_one`: how one skill is prepared, `skill_import.prepare_skill` unless the plugin is imported (CAP8-2)."""
    prepared: list[dict] = []
    keys: set[str] = set()
    for path in paths:
        try:
            skill = await (prepare_one or skill_import.prepare_skill)(f"{snap.repo}@{snap.sha}", path, snapshot=snap,
                                                                      repo_license=spdx_and_path[0])
        except skill_import.HookRefused as exc:
            raise Refused("skill", str(exc)[:200], rows=exc.rows) from exc
        except ValueError as exc:
            raise Refused("skill", str(exc)[:200]) from exc
        key = skill["key"]
        if key in keys:
            raise Refused("name_clash", key)
        keys.add(key)
        if _FOLDER_VARS.search("\n".join((skill["skill_md"], *skill["scripts"].values(),
                                          *skill["references"].values()))):
            raise Refused("needs_plugin_folder", key)
        skill["scan"] = skill_import.scan_prepared(skill)
        if skill["scan"]["level"] == "blocked":
            raise Refused("scan", key)
        prepared.append(skill)
    return prepared


def discard(prepared: dict | None) -> None:
    """A card that was not a yes: the locks' staging folders go; nothing was installed."""
    for connection in (prepared or {}).get("connections") or []:
        capability_install.discard(connection.get("locked"))


def _file_hashes(snap: Snapshot, prefix: str) -> dict[str, str]:
    return {path[len(prefix):]: hashlib.sha256(data).hexdigest() for path, data in snap.files.items()
            if path.startswith(prefix)}


async def prepare(candidate: dict) -> dict:
    """Everything before the card. Raises Refused, naming the part, with nothing kept."""
    repo = candidate.get("repo") or ""
    # The card and the ledger show `source_url`, the list checks `repo`, and the files come from `repo`: one names the
    # other, or the card could point at a repository nothing was read from.
    if candidate.get("source_url") != f"https://github.com/{repo}":
        raise Refused("not_github", str(candidate.get("source_url")))
    snap = await snapshot(repo, candidate.get("ref"))
    return await prepare_read(candidate, snap, candidate.get("path") or "")


def parts(snap: Snapshot, root: str = "", *, hooks: bool = False) -> tuple[dict, list[str], dict[str, dict]]:
    """The manifest, its skills' SKILL.md paths and its MCP servers, or Refused: hooks, commands, agents or anything
    not recognised refuse the whole plugin, before anything is prepared. `hooks` (an import, CAP8-2): hooks are left to
    the hook rule, which the caller applies (`judged_hooks`); every other part refuses it as before."""
    _one_spelling(snap, root)
    manifest = _manifest(snap, root)
    _only_skills_and_connections(manifest, snap, root, hooks)
    paths = _skill_files(manifest, snap, root)
    servers = _servers(manifest, snap, root)
    for name, spec in servers.items():
        if not isinstance(spec, dict):
            raise Refused("unreadable", name)
        if _FOLDER_VARS.search(json.dumps(spec)):
            raise Refused("needs_plugin_folder", name)
    return manifest, paths, servers


async def prepare_read(candidate: dict, snap: Snapshot, root: str, *, imported=None) -> dict:
    """`prepare` on a plugin already read. `imported` (CAP8-2): a plugin copied in from the user's other tool by the
    user's click, and how each of its skills is prepared. Its connections then aren't held to the one-click list or
    the license gate, as CAP8-1's aren't, and its hooks go by the hook rule (`hooks`: one event per hook, its skills'
    frontmatter hooks included, which `imported` judges and Arslan's own SKILL.md leaves out); everything else is as
    above. A refused hook refuses before anything is prepared or locked, and before any other part refuses it.
    Either way `hook_rows` is every hook as stored (HOOK-1; CAP7b's from its skills' frontmatter only)."""
    hooks = judged_hooks(snap, root) if imported else []
    manifest, paths, servers = parts(snap, root, hooks=imported is not None)
    license_ = _license(snap, root)
    skills = await _skills(snap, paths, license_, imported)
    if not imported:
        # CAP7b: `parts` refused hooks.json and the manifest's hooks above; its skills' frontmatter hooks go by the
        # hook rule (a protection refused it in `_skills`), through the same reader, and are stored with the plugin.
        gathered = plugin_hooks.Gathered()
        skill_hooks(manifest, snap, root, _connection_names(manifest, snap, root), gathered)
        hooks = gathered.done()
    allow = None if imported else await capability_allowlist.current()
    prefix = f"{root}/" if root else ""
    # HOOK-1: `hook_rows` is every hook as stored (none runs here); `hooks` its events, as CAP8-2's card had them.
    prepared = {"repo": snap.repo, "commit": snap.sha, "license": license_, "skills": skills, "connections": [],
                "manifest": manifest, "files": await asyncio.to_thread(_file_hashes, snap, prefix),
                "hooks": [row["event"] for row in hooks], "hook_rows": hooks}
    try:
        for name, spec in servers.items():
            connection = (_remote(candidate, name, spec, allow) if spec.get("url") or spec.get("type")
                          else await _package(candidate, name, spec, allow))
            if imported:
                connection["candidate"]["source"] = "import"      # `capability_install.prepare`'s license gate
            try:
                # Its license is the plugin's, read at the pinned commit, not the repository's at a tag or HEAD.
                connection["locked"] = await capability_install.prepare(connection["candidate"], license_=license_)
            except (capability_install.InstallFailure, capability_runtime.RuntimeFailure) as exc:
                raise Refused(exc.code, name) from exc
            prepared["connections"].append(connection)          # before OSV: a stop there discards this lock too
            # CAP9, as a single install's card has it: what OSV.dev knows of this lock. Facts only: a hit refuses
            # nothing, and the card makes No the default (the user's decision 5).
            connection["vulns"] = await osv_check.check(connection["candidate"], connection["locked"])
    except BaseException:
        discard(prepared)
        raise
    return prepared


def card_fields(prepared: dict) -> dict:
    """What the card adds to `capability_flow.card_for`: every part, by its own name, and each connection with what it
    is started with: its fixed `env` or `headers` and its arguments (a credential's value masked, as SEC1 masks one) and
    the `keys` it gets (a key two of them name is asked for once),
    the package locked for it, and what OSV.dev knows of that lock (`vulns`). Who published it is the plugin's own
    repository, which the list checked, never a Registry name's."""
    from server.services import capability_search
    spdx, read_from = prepared["license"]
    keys: dict[str, dict] = {}
    connections = []
    for connection in prepared["connections"]:
        c, locked = connection["candidate"], connection["locked"]
        for key in c["needs"]["keys"]:
            keys.setdefault(key["name"], key)
        remote = c["runtime"] == "remote"
        package = c.get("package")
        # ⓪Plan's ruling: a fixed credential (the plugin author's) is named on the card, its value masked here, so it
        # never reaches a frame; the install reads `connection["env"]` itself, never the card.
        shown = {name: connection_secrets.shown_setting(name, value) for name, value in connection["env"].items()}
        connections.append({"name": untrusted.clean_name(c["name"], 120), "runtime": c["runtime"],
                            "package": {"identifier": package["identifier"], "version": package["version"]}
                                       if package else None, "vulns": connection["vulns"],
                            "version": c.get("version"), "remote_host": (c.get("remote") or {}).get("url"),
                            "network": capability_install.grants_for([], c["needs"])["network"],
                            "arguments": connection_secrets.shown(None, [a["value"] for a in (c.get("package") or {})
                                                                         .get("arguments") or []])[1],
                            "env": {} if remote else shown, "headers": shown if remote else {},
                            "keys": [key["name"] for key in c["needs"]["keys"]],
                            "lock": capability_install.lock_summary(locked)})
    skills = [{"key": s["key"], "name": s["info"]["name"], "summary": s["info"]["description"],
               "scripts": sorted(s["scripts"]), "references": sorted(s["references"]), "skipped": s["skipped"],
               "scan": s["scan"],
               "hidden": untrusted.hidden_summary("\n".join([s["info"]["body"], *s["references"].values()]))}
              for s in prepared["skills"]]
    return {"commit": prepared["commit"], "license": {"spdx": spdx, "read_from": read_from}, "skills": skills,
            "connections": connections, "keys": list(keys.values())[:12], "folders": [],
            "publisher": capability_search.publisher_of({"repo": prepared["repo"]}),
            # CAP8-2's hook rule: one event per hook (its skills' frontmatter hooks too). None runs in this version.
            "hooks": prepared.get("hooks") or [],
            # HOOK-1: each hook's row (when it fires, what it matches, its command, what Arslan will do with it).
            "hook_rows": plugin_hooks.card_rows(prepared.get("hook_rows") or [])}


def parent_of(candidate_id: str | None) -> str | None:
    """The plugin an MCP server's capability source belongs to, or None for one installed by itself."""
    parts = (candidate_id or "").split(":", 2)
    return parts[1] if len(parts) == 3 and parts[0] == "plugin" else None


async def _children(source_id: str) -> list[CapabilitySource]:
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(CapabilitySource).where(
            CapabilitySource.kind == "mcp", CapabilitySource.state != "removed",
            CapabilitySource.candidate_id.like(f"plugin:{source_id}:%")))).scalars().all()
    return list(rows)


async def _skill_keys(source_id: str) -> list[str]:
    async with db_session.AsyncSessionLocal() as db:
        return list((await db.execute(select(SkillPack.key).where(SkillPack.source_id == source_id))).scalars().all())


async def _plugin(source_id: str) -> CapabilitySource | None:
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(CapabilitySource, source_id)
    return row if row is not None and row.kind == "plugin" else None


async def _held(db, source_id: str) -> CapabilitySource | None:
    """A plugin's row, read once this transaction may write: the plugin's last commit and a stop (`stop_for`) both read
    `test` and store it again, and the later of the two has to read what the earlier one stored."""
    await db.execute(update(CapabilitySource).where(CapabilitySource.id == source_id).values(state=CapabilitySource.state))
    return await db.get(CapabilitySource, source_id)


async def _undo(source_ids: list[str], skill_keys: list[str]) -> None:
    """An install that didn't finish: as much of it goes as can, one failure not keeping the others."""
    from server.services import capability_list
    steps = [*(capability_install.remove(source_id) for source_id in source_ids),
             *(capability_list._remove_skill(key) for key in skill_keys)]
    for step in steps:
        try:
            await step
        except Exception:  # noqa: BLE001 — the rest still goes
            logger.warning("a plugin's part could not be removed after a failed install", exc_info=True)


async def install(candidate: dict, prepared: dict, keys: dict, owner_id: str = "local", *,
                  source_id: str | None = None) -> dict:
    """Every part, connections first (the test is what most often fails). One that doesn't pass takes the others with
    it: "on" here means the whole plugin, or `failed` / `blocked` with nothing kept. A connection's tool list changing
    while the rest go in stops the plugin as it would later (`stop_for`): `stopped`, installed with every part off.
    `source_id`: the new row's id, when a swap recorded it beforehand (`replace`)."""
    from server.services import capability_flow
    source_id = source_id or uuid.uuid4().hex
    spdx, read_from = prepared["license"]
    manifest = prepared["manifest"]
    now = datetime.utcnow()
    worst = "blocked" if any(s["scan"]["level"] == "blocked" for s in prepared["skills"]) else (
        "warn" if any(s["scan"]["level"] != "clean" for s in prepared["skills"]) else "clean")
    if prepared.get("hook_rows"):       # HOOK-1: every hook as its card showed it, kept on its row (none runs)
        candidate = {**candidate, "hooks": prepared["hooks"], "hook_rows": prepared["hook_rows"]}
    done: list[str] = []
    written: list[str] = []
    tools: list[str] = []
    waiting: list[str] = []

    async def failed(result: dict) -> dict:
        async with db_session.AsyncSessionLocal() as db:        # unfinished again, should the server die in here
            row = await _held(db, source_id)
            removed = row is not None and row.state == "removed"
            if row is not None:
                row.state = "proposed"
            await db.commit()
        # The skills by their rows, not `written`: a stop right after a row commits never reaches the list.
        await _undo([*done, *[child.id for child in await _children(source_id) if child.id not in done]],
                    await _skill_keys(source_id))
        discard(prepared)
        async with db_session.AsyncSessionLocal() as db:
            row = await db.get(CapabilitySource, source_id)
            if row is None:                     # stopped before it was stored
                return result
            row.state, row.error = ("removed", None) if removed else (
                "failed", f"{result.get('part')}: {result.get('stage') or result['state']}"[:1000])
            await db.commit()
        return {**result, "source_id": source_id}

    part_name = str(candidate.get("name"))
    try:
        async with db_session.AsyncSessionLocal() as db:
            db.add(CapabilitySource(
                id=source_id, owner_id=owner_id, kind="plugin", name=str(candidate.get("name"))[:120],
                candidate_id=str(candidate.get("id"))[:300], source_url=candidate.get("source_url"),
                repo=candidate.get("repo"), version=untrusted.clean_name(manifest.get("version") or prepared["commit"][:12], 80),
                commit_sha=prepared["commit"], license_spdx=spdx, license_path=read_from, stars=candidate.get("stars"),
                pushed_days=candidate.get("pushed_days"), checked_at=now, runtime="plugin",
                needs={"keys": card_fields(prepared)["keys"], "network": None}, grants={}, candidate=candidate,
                scan={"level": worst, "findings": [f for s in prepared["skills"] for f in s["scan"]["findings"]]},
                files=prepared["files"], state="proposed", created_at=now))
            await db.commit()
        for connection in prepared["connections"]:
            part_name = connection["candidate"]["name"]
            part = {**connection["candidate"], "id": f"plugin:{source_id}:{part_name}"}
            wanted = {k["name"] for k in part["needs"]["keys"]}
            out = await capability_flow.install_mcp(part, folders=[], prepared=connection["locked"],
                                                    keys={**connection["env"],
                                                          **{k: v for k, v in (keys or {}).items() if k in wanted}})
            if out.get("source_id"):
                done.append(out["source_id"])
            if out["state"] not in ("on", "needs_sign_in"):
                return await failed({**out, "part": part_name})
            tools += out.get("tools") or []
            if out["state"] == "needs_sign_in":
                waiting.append(part_name)
        for skill in prepared["skills"]:
            part_name = skill["key"]
            written.append((await skill_import.install_prepared(skill, source_id=source_id))["key"])
        async with db_session.AsyncSessionLocal() as db:
            row = await _held(db, source_id)
            removed = row.state == "removed"
            stopped = (row.test or {}).get("stopped")
            if not removed:
                row.state, row.installed_at = "installed", datetime.utcnow()
                row.test = {**(row.test or {}), "ok": True, "stage": "parts", "at": datetime.utcnow().isoformat() + "Z"}
            if not removed and not stopped:     # every part was off until now: they go on with the whole, or not at all
                on = [child.mcp_server_id for child in await _children(source_id)
                      if child.mcp_server_id and not (child.test or {}).get("needs_sign_in")]
                await db.execute(update(MCPServer).where(MCPServer.id.in_(on)).values(host_allowed=True))
                await db.execute(update(SkillPack).where(SkillPack.source_id == source_id).values(enabled=True))
            await db.commit()
        if removed:                             # by the user, while it went in: the parts that came after go too
            return await failed({"state": "failed", "stage": "install", "code": "removed", "part": part_name})
        if stopped:                             # the parts that went in after the stop stop with the rest
            await _switch_parts(source_id, False)
            return {"state": "stopped", "stage": "tools_changed", "source_id": source_id}
    except asyncio.CancelledError:              # half a plugin would be parts nothing can reach: no row holds them
        await asyncio.shield(failed({"state": "failed", "stage": "install", "part": part_name}))
        raise
    except Exception as exc:  # noqa: BLE001 — whatever stopped it, nothing stays
        return await failed({"state": "failed", "stage": "install", "detail": str(exc)[:400] or type(exc).__name__,
                             "part": part_name})
    return {"state": "on", "source_id": source_id, "tools": tools, "skills": written, "needs_sign_in": waiting}


async def _all_off(db, source_id: str, *, except_server: int | None = None) -> None:
    """Every part's switch, in the caller's commit. What runs is `_switch_parts`'s, after it."""
    servers = [child.mcp_server_id for child in await _children(source_id)
               if child.mcp_server_id and child.mcp_server_id != except_server]
    await db.execute(update(MCPServer).where(MCPServer.id.in_(servers)).values(host_allowed=False))
    await db.execute(update(SkillPack).where(SkillPack.source_id == source_id).values(enabled=False))


async def _switch_parts(source_id: str, on: bool, *, except_server: int | None = None) -> None:
    from server.services import mcp_service
    for child in await _children(source_id):
        if child.mcp_server_id == except_server or not child.mcp_server_id:
            continue
        # A connection still waiting for its sign-in stays off until the first listing after it (#724).
        if on and (child.test or {}).get("needs_sign_in"):
            continue
        await mcp_service.set_host_allowed(child.mcp_server_id, on)
    async with db_session.AsyncSessionLocal() as db:
        for pack in (await db.execute(select(SkillPack).where(SkillPack.source_id == source_id))).scalars():
            pack.enabled = on
        await db.commit()


async def switch(source_id: str, on: bool) -> bool:
    """The group's one switch. False when there is no such plugin. Switching on ends a stop: the rest come back, and
    the part whose tool list changed stays parked by its own pin (`discovery.held`) until the user reviews it. A plugin
    whose update added a blocking hook (`hooks_added`, CAP8-2) never goes on here: only its card brings it back."""
    row = await _plugin(source_id)
    if row is None or row.state != "installed" or (on and (row.test or {}).get("hooks_added")):
        return False
    await _switch_parts(source_id, on)
    if on:
        async with db_session.AsyncSessionLocal() as db:
            stored = await db.get(CapabilitySource, source_id)
            stored.test = {k: v for k, v in (stored.test or {}).items() if k != "stopped"}
            await db.commit()
    return True


async def remove(source_id: str) -> bool:
    """The whole group, and only what this plugin installed. False when there is no such plugin."""
    row = await _plugin(source_id)
    if row is None:
        return False
    # Not `_undo`: a failure here leaves what's left in the group, and a retry completes it.
    from server.services import capability_list
    for child in await _children(source_id):
        await capability_install.remove(child.id)
    for key in await _skill_keys(source_id):
        await capability_list._remove_skill(key)
    async with db_session.AsyncSessionLocal() as db:
        stored = await db.get(CapabilitySource, source_id)
        stored.state = "removed"
        await db.commit()
    return True


async def finish_interrupted() -> None:
    """At boot, before any server starts. A plain Quit kills the server, so an install it cut short ran no undo: its
    row is still `proposed`, and only a group's switch and delete reach a plugin's finished parts, which a row
    that never finished doesn't have. They go now, and so does a server of its own (`capability_install.undo`). One
    that can't is tried again at the next boot, and until then it is off, a plugin's parts too: they're switched off
    first, in one commit, before the supervisor reads them."""
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(CapabilitySource).where(CapabilitySource.state == "proposed"))).scalars().all()
    for row in rows:
        source_id = row.id
        if row.kind == "mcp" and parent_of(row.candidate_id):
            continue                            # it goes with its plugin
        try:
            if row.kind != "plugin":
                await capability_install.undo(source_id)
                continue
            async with db_session.AsyncSessionLocal() as db:
                await _all_off(db, source_id)
                await db.commit()
            await remove(source_id)
            async with db_session.AsyncSessionLocal() as db:
                row = await db.get(CapabilitySource, source_id)
                row.state, row.error = "failed", "interrupted"
                await db.commit()
        except Exception as exc:  # noqa: BLE001 — never a reason to stop the boot, or the next one
            logger.warning("an install cut short was not undone at boot (%s): %s", source_id, exc)


async def hooks_added(source_id: str, event: str, code: str = "hooks") -> None:
    """CAP8-2's hook rule after an update: the other tool's copy of this imported plugin now has a hook on a blocking
    or unknown event, or is refused for anything else (`code`, which may hide one), or (HOOK-1, code `hooks_changed`)
    added, removed or changed any hook since its card. Every part goes off, and `switch`
    keeps it off; only its card on the import sheet brings it back (`replace`: the new group goes in, then this one
    goes). Marked once."""
    row = await _plugin(source_id)
    if row is None or row.state != "installed" or (row.test or {}).get("hooks_added"):
        return
    await _switch_parts(source_id, False)
    async with db_session.AsyncSessionLocal() as db:
        stored = await db.get(CapabilitySource, source_id)
        stored.test = {**(stored.test or {}), "hooks_added": {"event": event, "code": code,
                                                              "at": datetime.utcnow().isoformat() + "Z"}}
        await db.commit()


# ── CAP8-2: install, then swap ─────────────────────────────────────────────────────────────────────────────────────
#
# An imported group switched off for a hook (`hooks_added`) is replaced by its card's yes (`replace`). The new group's
# skills share the old one's keys, so the old skills are set aside first; the new group goes in whole; only then does
# the old one go. The swap is recorded when it starts, on the old group's row (`test["swap"]`: the new group's id; for
# each old skill its row's values, manifest entry, what Arslan wrote and its set-aside name; and each new skill's key
# and file names, before any of its folders is written), and `settle` reads only that record: the new group's row
# `installed` means finish, anything else means put back. It clears the record last, and only once the old group is
# whole again. The restart matrix, the steps of `replace` and what a stop at each leaves (`finish_swaps`, first at
# start):
#  1. Before the first commit: nothing changed, and no record. Nothing to do.
#  2. The first commit: the record and the old skill rows' removal, together. Their folders and manifest entries are
#     still where they were. Put back: each row from the record (the rest are already in place).
#  3. Each folder renamed to its set-aside name (`.arslan-swap-<key>`, which no reader of the folder takes): some moved,
#     some not. Put back: each moved one renamed back.
#  4. Each manifest entry forgotten: some gone. Put back: each entry from the record.
#  5. The new group's install, under the id the record names: no row yet; its row `proposed` with parts going in,
#     a new skill's folder perhaps written (whole or in part, with or without its entry) and its row not yet; or
#     `failed` after its own undo. Not complete: a `proposed` one is removed and marked `failed` (as
#     `finish_interrupted` would), each new skill's folder the record names that has no row goes to the Trash with its
#     entry (only a folder holding nothing but that skill's file names, and under an old skill's key only once the old
#     folder is set aside), then the old group is put back as in 2-4.
#  6. Its row `installed` (or `stopped`, also `installed`): complete. Finish: the old group is removed and the set-aside
#     folders go to the Trash.
#  7. The old group's removal, part or all done. Finish, as in 6: `remove` takes what is left.
#  8. The set-aside folders to the Trash, some or all. Finish, as in 6.
#  9. The record cleared, last. Before it, a stop finishes (or puts back) again: each step is safe to run twice.
# A stop during `settle` itself is one of these states, so the next start finishes it. If an old folder can't go back
# (its key holds a folder that isn't the new skill's), or the record names a path outside the skills folder, nothing
# more is done: the record stays, the start logs it, and the next start tries again. A new swap of that group is
# refused while a record is there.

_SWAP = ".arslan-swap-"


def _aside(held: list[dict], back: bool = False) -> list[str]:
    """Each held skill's folder to its set-aside name, or back. Only what is there moves, onto nothing. Blocking.
    Returns the keys whose folder couldn't go back."""
    from server.services import agent_skills
    stuck = []
    for one in held:
        here, aside = agent_skills.folder(one["row"]["key"]), agent_skills.root() / one["aside"]
        source, target = (aside, here) if back else (here, aside)
        if os.path.lexists(source) and not os.path.lexists(target):
            os.rename(source, target)
        elif back and os.path.lexists(source):
            stuck.append(one["row"]["key"])
    return stuck


def _only(base, names: set[str]) -> bool:
    """A plain folder holding no link and no file but these (or none): what a new skill's install wrote, whole or in
    part. Blocking."""
    if not os.path.isdir(base) or os.path.islink(base):
        return False
    for current, dirs, files in os.walk(base):
        if any(os.path.islink(os.path.join(current, name)) for name in [*dirs, *files]) or any(
                os.path.relpath(os.path.join(current, name), base) not in names for name in files):
            return False
    return True


def _drop_new(swap: dict, rowed: set[str]) -> None:
    """Step 5 put back: each new skill's folder the record names, with no row, to the Trash. Blocking."""
    from server.services import agent_skills
    aside = {one["row"]["key"]: one["aside"] for one in swap["held"]}
    for new in swap.get("new_skills") or []:
        key = new["key"]
        if key in rowed or (key in aside and not os.path.lexists(agent_skills.root() / aside[key])):
            continue                                    # a row's, or the old folder never set aside: not the new one
        if _only(agent_skills.folder(key), set(new["files"])):
            capability_install.to_trash(agent_skills.folder(key), prefix="Arslan failed skill import")


def _inside_skills(swap: dict) -> bool:
    """Every key and set-aside name the record holds is one folder right inside the skills folder."""
    from server.services import agent_skills
    try:
        held, new = swap["held"], swap.get("new_skills") or []
        keys = [one["row"]["key"] for one in held] + [one["key"] for one in new]
        names = keys + [one["aside"] for one in held]
        base = os.path.realpath(agent_skills.root())
        return (all(agent_skills.plain_key(key) for key in keys)
                and all(one["aside"] == _SWAP + one["row"]["key"] for one in held)
                and all(os.path.dirname(os.path.realpath(agent_skills.root() / name)) == base for name in names))
    except (KeyError, TypeError, AttributeError):
        return False


def _trash_aside(held: list[dict]) -> None:
    from server.services import agent_skills
    for one in held:
        capability_install.to_trash(agent_skills.root() / one["aside"], prefix="Arslan replaced skill")


async def _set_aside(old_id: str, new_id: str, skills: list[dict]) -> None:
    """Steps 2-4 of the matrix above. The record and the rows' removal are one commit; the folders and entries after.
    `skills`: the new group's, named in the record before any of their folders is written."""
    from server.services import agent_skills
    new = [{"key": s["key"], "files": ["SKILL.md", *(f"scripts/{n}" for n in s["scripts"]),
                                       *(f"references/{n}" for n in s["references"])]} for s in skills]
    async with agent_skills.manifest_lock():
        known, written = agent_skills.entries(), agent_skills._written()
        async with db_session.AsyncSessionLocal() as db:
            old = await db.get(CapabilitySource, old_id)
            if (old.test or {}).get("swap"):            # one a stop left that a start couldn't settle yet
                raise Refused("swap_pending", old_id)
            packs = (await db.execute(select(SkillPack).where(SkillPack.source_id == old_id))).scalars().all()
            held = [{"row": {c.name: getattr(p, c.name) for c in SkillPack.__table__.columns},
                     "entry": known.get(p.key), "written": written.get(p.key), "aside": f"{_SWAP}{p.key}"}
                    for p in packs]
            old.test = {**(old.test or {}), "swap": {"new": new_id, "held": held, "new_skills": new}}
            for pack in packs:
                await db.delete(pack)
            await db.commit()                                                   # step 2
        await asyncio.to_thread(_aside, held)                                   # step 3
        for one in held:
            agent_skills.forget(one["row"]["key"])                              # step 4


async def _put_back(swap: dict) -> list[str]:
    """Steps 2-5 undone, from the record: the new skills' folders with no row out, then each old folder, entry and row
    as it was. Safe to run twice. Returns the keys whose old folder couldn't go back."""
    from server.services import agent_skills
    held, new_keys = swap["held"], [one["key"] for one in swap.get("new_skills") or []]
    async with agent_skills.manifest_lock():
        async with db_session.AsyncSessionLocal() as db:
            rowed = set((await db.execute(select(SkillPack.key).where(SkillPack.key.in_(new_keys)))).scalars().all())
        await asyncio.to_thread(_drop_new, swap, rowed)
        for key in new_keys:
            if key not in rowed:
                agent_skills.forget(key)                # an old one's comes back from the record below
        stuck = await asyncio.to_thread(_aside, held, True)
        for one in held:
            if one["entry"] is not None:
                agent_skills.record(one["row"]["key"], by=one["entry"]["by"], files=one["entry"].get("files"),
                                    written=one["written"], hooks=one["entry"].get("hooks") or [])
        async with db_session.AsyncSessionLocal() as db:
            for one in held:
                if await db.get(SkillPack, one["row"]["key"]) is None:
                    db.add(SkillPack(**one["row"]))
            await db.commit()
    return stuck


async def _clear_record(old_id: str) -> None:
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(CapabilitySource, old_id)
        row.test = {k: v for k, v in (row.test or {}).items() if k != "swap"}
        await db.commit()


async def settle(old_id: str) -> None:
    """Finish or put back the swap recorded on this group's row, by the record alone; the record is cleared last, and
    only once the old group is whole again. A record naming a path outside the skills folder is left as it is."""
    async with db_session.AsyncSessionLocal() as db:
        old = await db.get(CapabilitySource, old_id)
        swap = (old.test or {}).get("swap") if old is not None else None
        new = await db.get(CapabilitySource, swap["new"]) if isinstance(swap, dict) and swap.get("new") else None
    if not swap:
        return
    if not isinstance(swap, dict) or not _inside_skills(swap):
        logger.warning("a plugin swap's record names a path outside the skills folder; nothing was moved (%s)", old_id)
        return
    if new is not None and new.state == "installed":                          # steps 6-8: finish
        await remove(old_id)
        await asyncio.to_thread(_trash_aside, swap["held"])
    else:                                                                      # steps 2-5: put back
        if new is not None and new.state == "proposed":     # cut short with its parts in: they go, as at boot
            await remove(new.id)
            async with db_session.AsyncSessionLocal() as db:
                row = await db.get(CapabilitySource, new.id)
                row.state, row.error = "failed", "interrupted"
                await db.commit()
        if stuck := await _put_back(swap):
            logger.warning("a set-aside skill folder could not go back, its key holding another folder; the swap's "
                           "record stays for the next start (%s)", ", ".join(stuck))
            return
    await _clear_record(old_id)                                                # step 9


async def replace(old_id: str, candidate: dict, prepared: dict, keys: dict) -> dict:
    """CAP8-2: an imported group switched off for a hook, replaced by its card's yes: install, then swap (the matrix
    above). An install that doesn't finish (`failed`, `blocked`, a cancel) puts the old group back as it was, off,
    marked, with its card; its connections are never touched until the new group is in.
    HOOK-4 (#853 review): each hook exactly as before keeps the switch the user left it at (`plugin_hooks.carry`, by
    the digest `changed` compares); a hook that is new or changed takes the default the card showed."""
    async with db_session.AsyncSessionLocal() as db:
        old = await db.get(CapabilitySource, old_id)
        before = ((old.candidate if old is not None else None) or {}).get("hook_rows")
    if prepared.get("hook_rows"):
        prepared = {**prepared, "hook_rows": plugin_hooks.carry(before, prepared["hook_rows"])}
    new_id = uuid.uuid4().hex
    await _set_aside(old_id, new_id, prepared["skills"])
    try:
        return await install(candidate, prepared, keys, source_id=new_id)
    finally:
        await asyncio.shield(settle(old_id))


async def finish_swaps() -> None:
    """At start, before `finish_interrupted`, the export and the folder's first read: each swap a stop cut short is
    finished or put back by its record (the matrix above). First, because a set-aside skill whose folder is still under
    its key, with no row and no entry, would read as another tool's skill at `agent_skills.sync`; and because putting
    the old group back needs the new group's skills, which share its keys, out first, which this does itself."""
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(CapabilitySource).where(CapabilitySource.kind == "plugin"))).scalars().all()
        ids = [row.id for row in rows if (row.test or {}).get("swap")]
    for old_id in ids:
        try:
            await settle(old_id)
        except Exception as exc:  # noqa: BLE001 — never a reason to stop the boot; the next one tries again
            logger.warning("a plugin swap cut short was not settled at boot (%s): %s", old_id, exc)


async def stop_for(child: CapabilitySource, server_id: int) -> None:
    """CAP5a's pin found a changed tool list on this connection: if it belongs to a plugin, the whole plugin stops. The
    connection itself is parked by the pin raising; the rest are switched off, here. The mark and the switches are one
    commit, so a crash leaves both or neither; a plugin still going in reads the mark in its last commit, which would
    otherwise switch everything on after this. Then what runs is stopped."""
    source_id = parent_of(child.candidate_id)
    if source_id is None or await _plugin(source_id) is None:
        return
    async with db_session.AsyncSessionLocal() as db:
        stored = await _held(db, source_id)
        stored.test = {**(stored.test or {}), "stopped": {"connection": child.name,
                                                          "at": datetime.utcnow().isoformat() + "Z"}}
        await _all_off(db, source_id, except_server=server_id)
        await db.commit()
    await _switch_parts(source_id, False, except_server=server_id)
