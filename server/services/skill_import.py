"""Faithful SKILL.md importer (P3).

This imports standard Agent-Skills-format skills VERBATIM (nothing is rewritten into house style):
parse frontmatter + body → registry, with the license gate the project treats as a red line, plus
bundled `scripts/*.py` stored for the P1 sandbox (run_python {"skill_script": "<key>/<file>"}).

Safety/discipline:
  • Fixed host api.github.com only (same as github_eval — not an SSRF surface).
  • LICENSE GATE enforced SERVER-SIDE on both scan and import: repo license must be in the
    permissive allowlist; no license / copyleft / unknown → not importable. 绝不捆绑未核实。
  • Attribution prepended into the imported body (source repo · license · date).
  • Scripts: .py only, per-file and per-skill caps, stored under ~/.agents/skills/<key>/scripts/ since v0.1.64
    CAP6a (before it, data_dir/skill_scripts/<key>/); they execute ONLY inside the P1 sandbox (network-denied,
    env-scrubbed, tmpdir), from copies run_python reads after checking their hashes (agent_skills.checked).
  • Import refuses keys that already exist (no silent overwrite of library content).
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import re
from urllib.parse import quote
from datetime import datetime, timezone

import httpx
import yaml
from sqlalchemy import select

from pathlib import Path

from server.db import session as db_session
from server.db.models import CapabilitySource, SkillPack
from server.services import github_eval
from server.services.skill_forge import MAX_SKILL_BYTES

_GITHUB_API = "https://api.github.com"
_TIMEOUT = 15.0
_MAX_SKILLS_PER_SCAN = 25
_MAX_SCRIPTS = 10
_MAX_SCRIPT_BYTES = 100_000
# References mirror the script caps exactly: a malicious skill must not write unbounded data.
_MAX_REFERENCES = 10
_MAX_REFERENCE_BYTES = 100_000

# Permissive licenses we may redistribute with attribution. Copyleft and "NONE" are refused.
ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC",
                    "Unlicense", "CC0-1.0", "0BSD"}

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
#: The most a SKILL.md frontmatter, and its name and description as YAML reads them, may hold before they are parsed
#: and cleaned (#795 review: a 5 MB plain scalar took seconds to parse and clean, on the event loop in the dossier
#: and at start). The open standard allows 64 characters for a name and 1,024 for a description, and the cleaner
#: keeps 100 and 300; these leave room for marks and escapes, never for megabytes. Past them: not a valid SKILL.md.
_MAX_FRONTMATTER = 20_000
_MAX_NAME = 1_000
_MAX_DESCRIPTION = 5_000


class _NoAliases(yaml.SafeLoader):
    """`safe_load` with no anchors or aliases (v0.1.64 CAP6a review). A few hundred bytes of chained aliases load as
    shared references and grow without bound once turned into text: a skill another tool puts in ~/.agents/skills,
    read at every start, could stall the server. Refused while composing, before anything is built."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent) or getattr(self.peek_event(), "anchor", None) is not None:
            raise yaml.YAMLError("anchors and aliases are not read in a SKILL.md frontmatter")
        return super().compose_node(parent, index)


def parse_skill_md(raw: str, path: str = "") -> dict | None:
    """Parse a standard SKILL.md: YAML frontmatter (needs name+description) + markdown body. The key is the
    name's ASCII letters and digits; a name with none (Chinese, for example) takes its folder's, else a short
    hash of `path`, never "" (#539 review 9: "" put the files at skill_scripts/'s root)."""
    m = _FRONTMATTER_RE.match(raw or "")
    if not m or len(m.group(1)) > _MAX_FRONTMATTER:
        return None
    try:
        meta = yaml.load(m.group(1), Loader=_NoAliases) or {}
    except (yaml.YAMLError, RecursionError):
        return None
    if not isinstance(meta, dict) or not meta.get("name") or not meta.get("description"):
        return None
    # And a name or description is a plain value, never a list or a mapping (only those are turned into text).
    if isinstance(meta["name"], (list, dict)) or isinstance(meta["description"], (list, dict)):
        return None
    if len(str(meta["name"])) > _MAX_NAME or len(str(meta["description"])) > _MAX_DESCRIPTION:
        return None                                  # before the cleaner, which walks every character
    # UNI1: the name and description through the one name cleaner; the body keeps ordinary text, and loses
    # only Tag and control characters (`cleaned` says whether it lost any).
    from server.orchestrator import untrusted
    written = raw[m.end():].strip()
    body = untrusted.clean_body(written).strip()
    name, description = untrusted.clean_name(meta["name"], 100), untrusted.clean_name(meta["description"], 300)
    if not body or not name or not description:
        return None
    key = _slug(name) or _slug(path.rsplit("/", 2)[-2] if path.count("/") else "") \
        or "skill-" + hashlib.sha256(path.encode("utf-8")).hexdigest()[:8]
    # Line endings are not hidden characters: a CRLF file read as LF lost nothing (#526 review 5).
    plain = written.replace("\r\n", "\n").replace("\r", "\n").strip()
    # `frontmatter`: the name and description as YAML decoded them, before the cleaner, for the scan only: a hidden
    # character the cleaner drops is still the sign of a skill that tried to hide one (#526 merged with #539).
    return {"key": key, "name": name, "description": description, "body": body, "cleaned": body != plain,
            "frontmatter": f"{meta['name']}\n{meta['description']}"}


class HookRefused(ValueError):
    """A SKILL.md whose frontmatter has a hook the user's hook rule refuses (`frontmatter_hooks`): `code` "hooks" (an
    event not on the quiet list, named in `part`) or "unreadable" (a `hooks` value of a shape Claude Code wouldn't
    load). The whole skill is refused. `rows` (HOOK-1): a protection refused it, and these are its hooks as read, for
    the refusal to show."""

    def __init__(self, code: str, part: str, rows: list[dict] | None = None):
        super().__init__(f"it has a hook that can block or stop actions ({part}), which Arslan doesn't run"
                         if code == "hooks" else "its hooks can't be read")
        self.code, self.part, self.rows = code, part, rows


def frontmatter_hooks(raw: str) -> list[str]:
    """The events of `frontmatter_hook_rows`, one per hook."""
    return [row["event"] for row in frontmatter_hook_rows(raw)]


def frontmatter_hook_rows(raw: str, connections: dict[str, str] | None = None, *, where: str = "SKILL.md hooks",
                          read=None) -> list[dict]:
    """The hooks a SKILL.md's frontmatter declares (Claude Code runs `hooks` there), one row each, by the user's hook
    rule (CAP8-2, 2026-11-10; `plugin_hooks.rows`). The one reader of a skill's hooks: the GitHub listing and import
    (CAP4's card, CAP7b's plugins), the import sheet's skills and plugins, and another tool's skill read in place all
    come through here. None is ever run here, and none is written on: every install writes Arslan's own SKILL.md,
    name and description only, and keeps these rows in its record in the data folder (a plugin's skill's, on the
    plugin's row). A protection, an event not on the quiet list or an unknown one raises HookRefused, so the skill is
    refused whole: dropping a guard silently is what the rule forbids. `where`: the SKILL.md's path, in each row's
    digest, so a moved hook is a change. Only called on one `parse_skill_md` took, so the frontmatter is capped and
    holds no alias."""
    from server.services import plugin_hooks, plugin_package
    text = _FRONTMATTER_RE.match(raw).group(1)
    node = yaml.compose(text, Loader=_NoAliases)
    if isinstance(node, yaml.MappingNode) and [getattr(key, "value", None) for key, _ in node.value].count("hooks") > 1:
        raise HookRefused("unreadable", "hooks")       # read by the last here, maybe by another or refused elsewhere
    meta = yaml.load(text, Loader=_NoAliases) or {}
    hooks = meta.get("hooks") if isinstance(meta, dict) else None
    if hooks is None:
        return []
    try:
        return plugin_hooks.numbered(plugin_hooks.rows(hooks, where, connections, read))
    except plugin_package.Refused as exc:
        raise HookRefused(exc.code, exc.part, rows=exc.rows) from None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def _license_gate(spdx: str | None) -> str | None:
    """None when importable; otherwise the human-readable refusal reason."""
    if not spdx or spdx == "NOASSERTION":
        return "no license — cannot bundle unverified content"
    if spdx not in ALLOWED_LICENSES:
        return f"license {spdx} is not in the permissive allowlist"
    return None


_LICENSE_NAMES = ("LICENSE", "LICENSE.txt", "LICENSE.md", "LICENCE", "COPYING")


def detect_license(text: str) -> str | None:
    """The SPDX id of a license FILE, from its text — only the permissive licenses
    we allow, recognised by their operative wording. Anything else (including
    "All rights reserved" terms) is None, which the gate refuses."""
    t = " ".join((text or "").split()).lower()
    if not t:
        return None
    if "apache license" in t and "version 2.0" in t:
        return "Apache-2.0"
    if "permission is hereby granted, free of charge" in t:
        return "MIT"
    if "redistribution and use in source and binary forms" in t:
        return "BSD-3-Clause" if "neither the name" in t else "BSD-2-Clause"
    if "permission to use, copy, modify, and/or distribute this software for any purpose" in t:
        return "ISC" if "with or without fee is hereby granted, provided that" in t else "0BSD"
    if "this is free and unencumbered software released into the public domain" in t:
        return "Unlicense"
    if "cc0 1.0 universal" in t:
        return "CC0-1.0"
    return None


async def _skill_license(owner: str, repo: str, skill_path: str, paths: list[str],
                         repo_spdx: str | None, sha: str | None = None, fetch=None) -> tuple[str | None, str]:
    """(SPDX, where it came from) for ONE skill. The skill's own license file wins
    over the repo's (0.1.55): anthropics/skills has no repo license, but every skill
    folder has a LICENSE.txt — Apache-2.0 for most, Anthropic's own terms for the
    document skills. Read at the source, never from frontmatter or package metadata."""
    folder = skill_path.rsplit("/", 1)[0] if "/" in skill_path else ""
    for name in _LICENSE_NAMES:
        candidate = f"{folder}/{name}" if folder else name
        if candidate in paths and folder:
            text = await fetch(candidate) if fetch else await _fetch_raw(owner, repo, candidate, sha)
            return detect_license(text), candidate
    return repo_spdx, "repo"


def _skill_license_block(spdx: str | None, source: str) -> str | None:
    if source == "repo":
        return _license_gate(spdx)
    if spdx is None:
        return f"this skill's own {source.rsplit('/', 1)[-1]} is not a permissive license — cannot bundle it"
    return _license_gate(spdx)


async def _get(path: str, *, raw: bool = False, params: dict | None = None) -> httpx.Response:
    token = await github_eval._token()
    headers = github_eval._headers(token)
    if raw:
        headers["Accept"] = "application/vnd.github.raw"
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        return await client.get(f"{_GITHUB_API}{path}", headers=headers, params=params)


async def head_sha(owner: str, repo: str) -> str:
    """The commit the default branch points at now — what an import pins to (0.1.57 §5.2)."""
    r = await _get(f"/repos/{owner}/{repo}")
    r.raise_for_status()
    branch = r.json().get("default_branch") or "main"
    r = await _get(f"/repos/{owner}/{repo}/commits/{branch}")
    r.raise_for_status()
    return r.json()["sha"]


async def _tree_paths(owner: str, repo: str, sha: str | None = None) -> list[str]:
    """All blob paths at `sha`, or in the default branch (recursive tree)."""
    if sha is None:
        r = await _get(f"/repos/{owner}/{repo}")
        r.raise_for_status()
        sha = r.json().get("default_branch") or "main"
    r = await _get(f"/repos/{owner}/{repo}/git/trees/{sha}?recursive=1")
    if r.status_code == 403 and "rate limit" in (r.text or "").lower():
        raise ValueError("GitHub rate-limited — set GITHUB_TOKEN in Settings")
    r.raise_for_status()
    return [e["path"] for e in r.json().get("tree") or [] if e.get("type") == "blob" and _plain_path(e.get("path"))]


#: A repository path the import fetches: no query, fragment, escape or backslash character, no control
#: character (#539 review 5: `?ref=` inside a path switched the fetch to another ref).
_ODD_PATH = re.compile(r"[?#%\\\x00-\x1f\x7f]")


def _plain_path(path) -> bool:
    """And no `.`, `..` or empty segment, no leading `/` (#539 recheck: httpx collapses `..`, so a path could
    name another repository)."""
    return (isinstance(path, str) and bool(path) and not _ODD_PATH.search(path) and not path.startswith("/")
            and all(segment not in ("", ".", "..") for segment in path.split("/")))


async def _fetch_raw(owner: str, repo: str, path: str, sha: str | None = None) -> str:
    if not _plain_path(path):
        raise ValueError("not a path the import can fetch")
    r = await _get(f"/repos/{owner}/{repo}/contents/{quote(path, safe='/')}", raw=True,
                   params={"ref": sha} if sha else None)
    r.raise_for_status()
    return r.text or ""


async def full_sha(owner: str, repo: str, sha: str) -> str:
    """A commit id as all 40 hex digits (#539 review 6: an abbreviation loses to a branch or tag of that name).
    An abbreviation is resolved by GitHub and must be a prefix of what comes back."""
    sha = (sha or "").lower()
    if not _SHA_RE.fullmatch(sha):
        raise ValueError("not a commit id")
    if len(sha) == 40:
        return sha
    r = await _get(f"/repos/{owner}/{repo}/commits/{sha}")
    r.raise_for_status()
    full = str(r.json().get("sha") or "").lower()
    if not (re.fullmatch(r"[0-9a-f]{40}", full) and full.startswith(sha)):
        raise ValueError(f"{sha} is not a commit of {owner}/{repo}")
    return full


def _scripts_for(skill_md_path: str, all_paths: list[str]) -> list[str]:
    """Bundled python scripts living beside this SKILL.md (scripts/ subdir, .py only)."""
    base = skill_md_path.rsplit("/", 1)[0] if "/" in skill_md_path else ""
    prefix = f"{base}/scripts/" if base else "scripts/"
    return sorted(p for p in all_paths if p.startswith(prefix) and p.endswith(".py"))


def _references_for(skill_md_path: str, all_paths: list[str]) -> list[str]:
    """Bundled text references living beside this SKILL.md (references/ subdir, .md/.txt only).
    startswith(prefix) also picks up nested references/**/… paths; storage flattens to basename."""
    base = skill_md_path.rsplit("/", 1)[0] if "/" in skill_md_path else ""
    prefix = f"{base}/references/" if base else "references/"
    return sorted(p for p in all_paths if p.startswith(prefix) and p.endswith((".md", ".txt")))


async def scan_skills(ref: str, subpath: str = "") -> dict:
    """Find standard SKILL.md skills in a repo and report per-skill importability.
    0.1.55: the license gate is per skill — its own license file, else the repo's."""
    from server.orchestrator import untrusted
    ref, _, pin = (ref or "").partition("@")
    parsed = github_eval.parse_repo_ref(ref)
    if parsed is None:
        raise ValueError("not a GitHub repo reference (owner/name)")
    owner, repo = parsed
    meta = await github_eval.fetch_repo(owner, repo)
    license_block = _license_gate(meta["license"])
    # CAP4a-1: the listing reads one pinned commit (it read HEAD) and says which; the import then pins to it.
    # A typed `@<sha>` is that commit (#539 review).
    sha = await full_sha(owner, repo, pin) if pin else await head_sha(owner, repo)
    paths = await _tree_paths(owner, repo, sha)
    sub = (subpath or "").strip("/")
    skill_paths = [p for p in paths if p.endswith("SKILL.md")
                   and (not sub or p.startswith(sub + "/") or p == f"{sub}/SKILL.md")]
    skill_paths = skill_paths[:_MAX_SKILLS_PER_SCAN]

    async with db_session.AsyncSessionLocal() as db:
        existing = {k for (k,) in (await db.execute(select(SkillPack.key))).all()}

    skills = []
    for p in skill_paths:
        raw = await _fetch_raw(owner, repo, p, sha)
        info = parse_skill_md(raw, p)
        entry: dict = {"path": p, "scripts": _scripts_for(p, paths),
                       "references": _references_for(p, paths)}
        if info is None:
            entry.update(importable=False, reason="not a valid SKILL.md (frontmatter name+description required)")
        else:
            entry.update(key=info["key"], name=info["name"], description=info["description"],
                         body_bytes=len(info["body"].encode("utf-8")),
                         # UNI1b: how many characters of its text show nothing (shown, never blocking).
                         hidden=untrusted.hidden_summary(info["body"]))
            spdx, source = await _skill_license(owner, repo, p, paths, meta["license"], sha)
            block = _skill_license_block(spdx, source)
            entry.update(license=spdx, license_source=source)
            # UNI1b (#586 review F3, re-check R3): the import's own scan of the SKILL.md, as written and as stored
            # (a YAML escape included), said here, so the panel does not offer what that will block. Scripts and
            # references are not fetched for a listing (#597 re-check N1: each is an API call, and an
            # unauthenticated listing of a large library would pass GitHub's hourly limit); the import scans them
            # and blocks there.
            scanned = scan_prepared({"skill_md": raw, "info": info, "scripts": {}, "references": {}})
            try:
                hooks = frontmatter_hooks(raw)
                entry.update(hooks=hooks)
            except HookRefused as exc:
                hooks = exc
                if exc.rows is not None:            # HOOK-1: a protection, shown with the refusal
                    from server.services import plugin_hooks
                    entry.update(hook_rows=plugin_hooks.card_rows(exc.rows))
            if block:
                entry.update(importable=False, reason=block)
            elif isinstance(hooks, HookRefused):
                entry.update(importable=False, reason=str(hooks))
            elif scanned["level"] == "blocked":
                rules = ", ".join(sorted({f["rule"] for f in scanned["findings"] if f["level"] == "high"}))
                entry.update(importable=False, reason=f"blocked by the safety check: {rules}")
            elif info["key"] in existing:
                entry.update(importable=False, reason="already in the library")
            elif entry["body_bytes"] > MAX_SKILL_BYTES:
                entry.update(importable=False,
                             reason=f"body {entry['body_bytes']}B exceeds the {MAX_SKILL_BYTES}B limit")
            else:
                entry.update(importable=True, reason=None)
        skills.append(entry)
    return {"repo": {"full_name": meta["full_name"], "html_url": meta["html_url"],
                     "license": meta["license"], "stars": meta["stars"]}, "commit": sha,
            "license_ok": license_block is None or any(e.get("importable") for e in skills),
            "license_note": license_block if not any(e.get("license_source", "repo") != "repo" for e in skills) else None,
            "skills": skills}


_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


async def import_skill(ref: str, path: str) -> dict:
    """Import ONE skill faithfully: `prepare_skill`, the same scan the install card runs, then `install_prepared`.
    Re-validates everything server-side (never trust the UI). A blocked scan writes nothing (#539 review 3: the
    import panel installed with no scan, and under the user's D2 its skills read unframed)."""
    prepared = await prepare_skill(ref, path)
    scan = scan_prepared(prepared)
    if scan["level"] == "blocked":
        rules = ", ".join(sorted({f["rule"] for f in scan["findings"] if f["level"] == "high"}))
        raise ValueError(f"blocked by the safety check: {rules}")
    return {**await install_prepared(prepared), "scan": scan}


def scan_prepared(prepared: dict) -> dict:
    """The one scan of a prepared skill, for the install card and the import panel alike: the whole SKILL.md as
    fetched, its name and description as YAML decodes them (what is stored and, under the user's D2, read
    unframed; a folded scalar or a quoted escape decodes to text the raw file does not show: #539 recheck), every
    script, dotfiles included, and every reference. The text is scanned both ways: as written and YAML-decoded,
    before UNI1a's cleaner (`frontmatter`; a hidden character the cleaner drops is the sign of a skill trying to
    hide one), and as stored, after it (the name, description and body; #526 recheck: a command split by a BEL
    or an ESC passed the raw scan, and the cleaner then removed the control character)."""
    from server.services import capability_scan
    info = prepared["info"]
    text = "\n".join((prepared["skill_md"], info["frontmatter"], info["name"], info["description"], info["body"]))
    return capability_scan.scan_skill(text, prepared["scripts"], prepared["references"])


async def _bundled(owner: str, repo: str, sha: str, found: list[str], cap: int, max_bytes: int, name_re: str,
                   skipped: list, keep, fetch=None) -> dict[str, str]:
    kept: dict[str, str] = {}
    taken: set[str] = set()                         # basenames ignoring case: APFS keeps one of two
    for n, file_path in enumerate(found):
        fname = file_path.rsplit("/", 1)[-1]
        if n >= cap:
            skipped.append({"path": file_path, "reason": f"more than {cap} files"})
            continue
        if not re.fullmatch(name_re, fname):
            skipped.append({"path": file_path, "reason": "not a file name the import keeps"})
            continue
        if fname.lower() in taken:
            skipped.append({"path": file_path, "reason": "the same file name as another"})
            continue
        content = await fetch(file_path) if fetch else await _fetch_raw(owner, repo, file_path, sha)
        if len(content.encode("utf-8")) > max_bytes:
            skipped.append({"path": file_path, "reason": f"larger than {max_bytes} bytes"})
            continue
        kept[fname] = keep(file_path, content)
        taken.add(fname.lower())
    return kept


async def _bundles(owner: str, repo: str, sha: str, path: str, paths: list[str], skipped: list,
                   keep=lambda file_path, content: content, fetch=None):
    """A skill's bundled scripts (flat names, .py only, capped) and references (flat basenames, .md/.txt only, the
    same per-file and per-skill caps; PC-3 mounts these read-only), as the import keeps them."""
    scripts = await _bundled(owner, repo, sha, _scripts_for(path, paths), _MAX_SCRIPTS, _MAX_SCRIPT_BYTES,
                             r"[A-Za-z0-9._-]+\.py", skipped, keep, fetch)
    references = await _bundled(owner, repo, sha, _references_for(path, paths), _MAX_REFERENCES,
                                _MAX_REFERENCE_BYTES, r"[A-Za-z0-9._-]+\.(md|txt)", skipped, keep, fetch)
    return scripts, references


async def prepare_skill(ref: str, path: str, *, snapshot=None, repo_license: str | None = None) -> dict:
    """Fetch ONE skill whole at one pinned commit, in memory: nothing is written (v0.1.64 CAP4a-1: the card is
    built from this, scanned and hashed, and a yes installs exactly it). `snapshot` (CAP7b): a plugin's repository
    already read at that commit, with `repo_license` read from it: no API call per file.

    0.1.57 §5.2: pinned. `ref` may name the commit (`owner/repo@<sha>`, what a dossier or the import panel's
    listing recorded); without one, the import pins to the commit the default branch points at now. Every file
    is fetched AT that commit and its SHA-256 kept, so the dossier can say exactly what was installed."""
    ref, _, sha = (ref or "").partition("@")
    parsed = github_eval.parse_repo_ref(ref)
    if parsed is None:
        raise ValueError("not a GitHub repo reference")
    if sha and not _SHA_RE.fullmatch(sha.lower()):
        raise ValueError("not a commit id")
    owner, repo = parsed
    fetch = None
    if snapshot is None:
        meta = await github_eval.fetch_repo(owner, repo)
        sha = await full_sha(owner, repo, sha) if sha else await head_sha(owner, repo)
        paths = await _tree_paths(owner, repo, sha)
    else:
        async def fetch(file_path: str) -> str:
            return snapshot.text(file_path)
        meta, sha, paths = {"license": repo_license, "full_name": snapshot.repo}, snapshot.sha, list(snapshot.files)
    spdx, source = await _skill_license(owner, repo, path, paths, meta["license"], sha, fetch)
    block = _skill_license_block(spdx, source)
    if block:
        raise ValueError(block)
    files: dict[str, str] = {}
    sizes: dict[str, int] = {}
    skipped: list[dict] = []           # what the folder holds that is not installed, and why (#539 review 7)

    def _keep(file_path: str, content: str) -> str:
        files[file_path] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        sizes[file_path] = len(content.encode("utf-8"))
        return content

    if path not in paths:                                     # a file of that commit's tree, nothing else
        raise ValueError("no such SKILL.md at that commit")
    raw = _keep(path, await fetch(path) if fetch else await _fetch_raw(owner, repo, path, sha))
    info = parse_skill_md(raw, path)
    if info is None:
        raise ValueError("not a valid SKILL.md (frontmatter name+description required)")
    if len(info["body"].encode("utf-8")) > MAX_SKILL_BYTES:
        raise ValueError(f"body exceeds the {MAX_SKILL_BYTES}B limit")
    hook_rows = frontmatter_hook_rows(raw, where=path)      # HookRefused (a ValueError): the whole skill is refused
    async with db_session.AsyncSessionLocal() as db:
        if await db.get(SkillPack, info["key"]) is not None:
            raise ValueError(f"skill '{info['key']}' already exists in the library")

    scripts, references = await _bundles(owner, repo, sha, path, paths, skipped, _keep, fetch)
    return {"key": info["key"], "info": info, "full_name": meta["full_name"], "commit": sha, "license": spdx,
            "license_source": source, "skill_md": raw, "scripts": scripts, "references": references,
            "files": files, "sizes": sizes, "skipped": skipped, "hooks": [row["event"] for row in hook_rows],
            "hook_rows": hook_rows}


async def install_prepared(prepared: dict, *, source_id: str | None = None, approved: bool = True,
                           dossier: CapabilitySource | None = None) -> dict:
    """Write exactly what `prepare_skill` fetched, then the row. No second fetch, so what was scanned and shown is
    what is installed (CAP4a-1). `source_id`: the plugin it belongs to (CAP7b), in the row's one commit, so a hard
    stop never leaves it outside its group; the row is off until the whole plugin is in (`plugin_package.install`).
    `dossier`: its own capability source, new, in that commit too. `approved=False` (CAP8-2, a skill copied in from
    another tool, which no card has shown yet): the row starts off and no hashes are recorded as approved, so its
    first switch-on shows CAP6a's card.

    v0.1.64 CAP6a: into ~/.agents/skills/<key>/ (agent_skills), the open standard's folder: a SKILL.md holding the
    row's text, its scripts under `scripts/` and references under `references/`. The hash of every file goes to
    Arslan's data folder, never the skill's. That folder is shared, so one already there under the key (another
    tool's skill) is refused, never replaced or moved.

    #539 review 2 and 8: a leftover under the key (a removed or failed import: in the data folder from before CAP6a,
    or a folder the manifest says Arslan installed) goes to the Trash first. Every file is created new, never through a link, then the folder is read back against the
    prepared hashes: exactly those files, those bytes. On any failure the folder goes to the Trash and no row is
    written.

    v0.1.69: the files are written beside their place (`agent_skills.NEW`), and the folder moves in whole once the
    manifest says it is going in, so a crash leaves nothing that reads as another tool's skill (`agent_skills.sync`
    clears both). A stop during the row's commit waits for it and takes the row away again."""
    from server.services import agent_skills, capability_install
    key, info, sha = prepared["key"], prepared["info"], prepared["commit"]
    async with db_session.AsyncSessionLocal() as db:
        if await db.get(SkillPack, key) is not None:
            raise ValueError(f"skill '{key}' already exists in the library")
    stored, stored_refs = list(prepared["scripts"]), list(prepared["references"])
    folder = agent_skills.folder(key)
    body = _body(prepared, key, info, sha, stored, stored_refs)
    # Under the manifest's lock from the folder to the row's commit: a reload in between (agent_skills.sync) would
    # find the folder and its hashes with no row yet, and take it for another tool's skill (#795 review).
    async with agent_skills.manifest_lock():
        # Asked again under the lock (#808 review): another install of the key may have taken the lock first and
        # committed its row meanwhile. Its folder is not a leftover; this one is refused before anything is touched.
        async with db_session.AsyncSessionLocal() as db:
            if await db.get(SkillPack, key) is not None:
                raise ValueError(f"skill '{key}' already exists in the library")
        if agent_skills.still_arslans(key):
            # Arslan's own folder with no row (a removal cut short), exactly as it installed it: a leftover too,
            # never joined to the new skill. One that differs from its hashes may be someone else's now: refused.
            capability_install.to_trash(folder, prefix="Arslan leftover skill files")
            agent_skills.forget(key)
        taken = ValueError(f"a skill folder named '{key}' is already in ~/.agents/skills (another tool's)")
        if os.path.lexists(folder):
            raise taken
        new = agent_skills.root() / f"{agent_skills.NEW}{key}"
        agent_skills.clear_unfinished()
        new.mkdir(parents=True)
        try:
            skill_md = agent_skills.skill_md(info["name"], info["description"], body)
            files = agent_skills.write_new(new, _expected(prepared, skill_md))
            # The hooks its frontmatter had, stripped from this copy: kept for its card (CAP6a's), never run. HOOK-1:
            # their rows too, switches included, in this record in the data folder; a plugin's skill's are its
            # plugin's (on the plugin's row), so they aren't kept twice.
            entry = dict(by=agent_skills.ARSLAN, files=files if approved else None, written=files,
                         hooks=prepared.get("hooks") or [],
                         hook_rows=[] if source_id else prepared.get("hook_rows") or [])
            agent_skills.record(key, **entry, going_in=True)
            try:
                new.rename(folder)              # never over a folder that holds anything, nor over a link
            except OSError as exc:
                raise taken from exc
            writing = asyncio.ensure_future(_install_row(prepared, key, info, body, stored, stored_refs, source_id,
                                                         enabled=approved and source_id is None, dossier=dossier))
            try:
                done = await asyncio.shield(writing)
            except asyncio.CancelledError:
                await asyncio.shield(_take_back(writing, key, dossier))
                raise
            with contextlib.suppress(OSError):      # its rows are stored: a mark left behind changes nothing then
                agent_skills.record(key, **entry)
            return done
        except BaseException:
            agent_skills.forget(key)
            capability_install.to_trash(new if os.path.lexists(new) else folder, prefix="Arslan failed skill import")
            raise


async def _take_back(writing: asyncio.Future, key: str, dossier: CapabilitySource | None) -> None:
    """The rows of a skill whose install was stopped while they were being stored."""
    await asyncio.wait({writing})
    if writing.exception() is not None:
        return
    async with db_session.AsyncSessionLocal() as db:
        await db.delete(await db.get(SkillPack, key))
        if dossier is not None:
            await db.delete(await db.get(CapabilitySource, dossier.id))
        await db.commit()


def _expected(prepared: dict, skill_md: str | None = None) -> dict[str, str]:
    expected = {f"scripts/{fname}": content for fname, content in prepared["scripts"].items()}
    expected.update({f"references/{fname}": content for fname, content in prepared["references"].items()})
    if skill_md is not None:
        expected["SKILL.md"] = skill_md
    return expected


def _write_folder(folder: Path, prepared: dict, skill_md: str | None = None) -> dict[str, str]:
    """The prepared files in a new folder, each created new (O_EXCL, never through a link), then read back: the
    folder holds exactly them, byte for byte."""
    from server.services import agent_skills
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.mkdir()
    return agent_skills.write_new(folder, _expected(prepared, skill_md))


def _body(prepared: dict, key: str, info: dict, sha: str, stored: list, stored_refs: list) -> str:
    spdx, source = prepared["license"], prepared["license_source"]
    today = datetime.now(timezone.utc).date().isoformat()
    # CAP8-2: copied from the user's other tool, so no repository, commit or license to name.
    where = prepared.get("imported_from") or (f"https://github.com/{prepared['full_name']} at {sha[:12]} "
                                              f"({spdx}{'' if source == 'repo' else ', ' + source})")
    # "verbatim" only when nothing went (UNI1: Tag and control characters do).
    attribution = (f"> Imported {'with hidden characters removed' if info.get('cleaned') else 'verbatim'} "
                   f"from {where} on {today}.\n\n")
    body = attribution + info["body"]
    if stored:
        body += ("\n\n## Bundled scripts\n"
                 "Run inside the sandbox via the run_python tool with "
                 f'{{"skill_script": "{key}/<file>"}} (no network; results via print):\n'
                 + "\n".join(f"- `{key}/{f}`" for f in stored))
    if stored_refs:
        body += ("\n\n## Bundled references\n"
                 "Reference docs shipped with this skill. Read one via the read_skill tool with "
                 '{"key": "' + key + '", "section": "references/<file>"}:\n'
                 + "\n".join(f"- `references/{f}`" for f in stored_refs))
    return body


async def _install_row(prepared: dict, key: str, info: dict, body: str, stored: list, stored_refs: list,
                       source_id: str | None = None, *, enabled: bool = True,
                       dossier: CapabilitySource | None = None) -> dict:
    spdx, source, sha = prepared["license"], prepared["license_source"], prepared["commit"]
    async with db_session.AsyncSessionLocal() as db:
        row = SkillPack(key=key, name=info["name"], category="imported",
                        description=info["description"], tier="safe",
                        status="registered", body=body, source_id=dossier.id if dossier else source_id, enabled=enabled)
        db.add_all([row, *([dossier] if dossier else [])])
        await db.commit()
    return {"key": key, "name": info["name"], "description": info["description"],
            "scripts": stored, "references": stored_refs, "license": spdx,
            "license_source": source, "commit": sha, "files": prepared["files"]}
