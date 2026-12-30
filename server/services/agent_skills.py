"""`~/.agents/skills` as a skill source (v0.1.64 CAP6a, docs/plans/0164/CAP-capabilities.md §CAP6a).

The open standard's folder, shared by several tools: a skill is `<name>/SKILL.md` with its `scripts/` and
`references/` beside it. Skills Arslan installs go there (skill_import.install_prepared), and skills another tool
put there are listed too, as "from another tool": a switch and no delete (capability_list refuses the delete on the
server), and a card before their first use.

What Arslan approved is kept in its own data folder, never in the skill's (`agent_skills.json`): for each skill
folder it reads, who put it there and the SHA-256 of every file at the time it was approved (`files`; None until a
card says yes). The folder is read at start and when the Capabilities list loads (`sync`), and again on every
`read_skill` and skill `run_python` (`checked`), which use exactly the bytes they hashed. A folder whose files no
longer match is switched off, and switching it on shows the card again.

The registry still lists skills from `SkillPack`: a folder skill has a row like any other (its text, as approved, in
`body`), and the manifest says which rows are backed by a folder. A row with no manifest entry has no scripts or
references: Arslan's old location for them (`<data>/skill_scripts/<key>/`, before CAP6a) is no longer read, and the
one-time export that moved them out of it is gone too (the owner's decision, 2026-12-14). No code reads, moves or
deletes anything there any more (#1362); a manifest's old `export` record is kept as it is and not read.

Every change to the manifest that goes with a commit of the rows holds `manifest_lock()` from its first write to its
last, and so does every switch-off after a reading of the folder (the reading itself is done before it): a reload
between an approval's commit and its hash write (#795 review) waits for the hashes instead of switching the
just-approved skill off.

Not read: a folder name that is not a plain key (lowercase letters, digits and hyphens, at most 60), a seed's key,
the key of a skill Arslan already has from elsewhere, a folder that is a link or holds one, one that holds a file
with another name on disk (a hard link: the other name may be another skill's file or one outside every skill, whose
bytes a yes would pin as this skill's), and one past the size caps. CAP6b (command_sandbox.cap6b_folders,
workspace_paths) keeps the model from reading or writing the folder by any other way.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import weakref
from pathlib import Path

import yaml
from sqlalchemy import select

from server.db import session as db_session
from server.db.models import SkillPack
from server.registry.skill_trust import OTHER_TOOL, SEEDED, is_seed

logger = logging.getLogger(__name__)

MANIFEST = "agent_skills.json"
MAX_SKILLS = 200
MAX_FILES = 100
MAX_BYTES = 5_000_000            # one skill's files together
_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
#: Files Finder writes into any folder it opens. Never read or run by anything, so never hashed: one would read as a
#: change and switch the skill off (#808 review).
_IGNORED = frozenset({".DS_Store"})
ARSLAN, OTHER = "arslan", "other"
#: What the model is told when a folder skill's files no longer match what was approved.
CHANGED = ("its files in ~/.agents/skills changed since they were approved, so it is switched off. The user can "
           "look at it again on the Capabilities page.")
# macOS 11+: no part of the path may be a link at the open (as file_tools._NOFOLLOW). Where it is missing (Linux CI),
# O_NOFOLLOW covers the last part only. Never both: macOS refuses O_NOFOLLOW | O_NOFOLLOW_ANY (EINVAL).
_NOFOLLOW = getattr(os, "O_NOFOLLOW_ANY", 0) or os.O_NOFOLLOW


class Unreadable(Exception):
    """A skill folder Arslan does not read (a link, a hard link, too large, no valid SKILL.md)."""


class Changed(Exception):
    """A folder skill whose files differ from what was approved (or that cannot be read now)."""


class NotApproved(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def root() -> Path:
    """The folder as Arslan looks it up, the one CAP6b closes (command_sandbox.cap6b_spellings, first entry)."""
    from server.services import command_sandbox
    return command_sandbox.cap6b_spellings(None)[0]


def folder(key: str) -> Path:
    return root() / key


def plain_key(key: str) -> bool:
    return bool(key) and _KEY.fullmatch(key) is not None


# ── the manifest, in Arslan's data folder ──────────────────────────────────────────────────────────────────────

def _manifest_path() -> Path:
    from server import config
    return Path(config.data_dir()) / MANIFEST


def _load() -> dict:
    try:
        data = json.loads(_manifest_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def entries() -> dict[str, dict]:
    """Every folder skill Arslan reads: {key: {"by": "arslan"|"other", "files": {path: sha256} | None}}. A missing
    or unreadable manifest is empty: then no row is folder-backed, and nothing reads as approved."""
    skills = _load().get("skills")
    return {k: v for k, v in (skills.items() if isinstance(skills, dict) else ()) if plain_key(k) and isinstance(v, dict)}


def _written() -> dict[str, dict]:
    """What Arslan wrote into each folder it installed, by its hashes, kept apart from what was approved (`files`): a
    skill CAP8-2 copied in from another tool is Arslan's copy before any card says yes. Only `still_arslans` reads
    it, to tell Arslan's own folder (which a delete may move to the Trash) from one changed since."""
    written = _load().get("written")
    return {k: v for k, v in (written.items() if isinstance(written, dict) else ()) if isinstance(v, dict)}


def _save(skills: dict[str, dict], written: dict | None = None) -> None:
    """The whole manifest in one atomic replace. `written` is kept as it is unless given; a key's `written` goes with
    its entry. The old export's record (`export`, from before the export was removed) is carried over unread."""
    path = _manifest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = {"version": 1, "skills": skills}
    if (old := _load().get("export")) is not None:
        data["export"] = old
    if mine := {k: v for k, v in (written if written is not None else _written()).items() if k in skills}:
        data["written"] = mine
    temp = path.with_name(f".{MANIFEST}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(temp, path)


_locks: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def manifest_lock() -> asyncio.Lock:
    """Held across a change of the manifest that goes with a commit of the rows (`approve`, `sync`, an install), and
    by `checked` before it switches a skill off: none of them sees another's half-done state. One per
    event loop (an asyncio.Lock belongs to the loop it first waits on)."""
    loop = asyncio.get_running_loop()
    lock = _locks.get(loop)
    if lock is None:
        lock = _locks[loop] = asyncio.Lock()
    return lock


def record(key: str, *, by: str, files: dict[str, str] | None, written: dict[str, str] | None = None,
           hooks: list[str] | None = None, hook_rows: list[dict] | None = None, going_in: bool = False) -> None:
    """Load, change and save with no await between, so two writers in the event loop never interleave. `written`:
    the hashes of what Arslan just wrote into the folder (an install); otherwise what is kept stays. `hooks` (an
    install): the events of the frontmatter hooks stripped from Arslan's copy, for its card; otherwise kept.
    `hook_rows` (HOOK-1): those hooks as stored, each with its switch (`plugin_hooks`); otherwise kept. Never run.
    `going_in`: an install whose row isn't stored yet, so `sync` knows what a crash left of one."""
    skills = entries()
    kept = hooks if hooks is not None else (skills.get(key) or {}).get("hooks")
    rows = hook_rows if hook_rows is not None else (skills.get(key) or {}).get("hook_rows")
    skills[key] = {"by": by, "files": files, **({"hooks": list(kept)} if kept else {}),
                   **({"hook_rows": list(rows)} if rows else {}), **({"going_in": True} if going_in else {})}
    mine = _written()
    if written is not None:
        mine[key] = written
    _save(skills, written=mine)


def forget(key: str) -> None:
    skills = entries()
    if skills.pop(key, None) is not None:
        _save(skills)


def is_folder_skill(key: str) -> bool:
    return key in entries()


def scripts_dir(key: str) -> Path | None:
    """Where a skill's bundled scripts are: `scripts/` in its folder. None for a skill with no folder (no manifest
    entry): it has none, and the data folder's old `skill_scripts/<key>/` is not read (the owner's decision,
    2026-12-14: skills left in the old location are no longer loaded)."""
    return folder(key) / "scripts" if is_folder_skill(key) else None


def references_dir(key: str) -> Path | None:
    """`references/` in the skill's folder; None as `scripts_dir`."""
    return folder(key) / "references" if is_folder_skill(key) else None


# ── reading one folder ─────────────────────────────────────────────────────────────────────────────────────────

def _read_file(path: Path, expect: os.stat_result | None = None) -> bytes:
    """A regular file's bytes, never through a link. Opened without blocking and checked as opened (#808 review): a
    FIFO swapped in after the caller's lstat would otherwise hold the open until something writes to it. With
    `expect`, the caller's lstat, the opened file must be that same file and have no other name on disk (#829 review:
    a second name swapped in between would bring in outside bytes; #816's `_read_tree` checks the same). Raises
    OSError for anything that is not a regular file, and TooLarge for one over MAX_BYTES, which is refused, never cut
    (#809 review: a cut file's hash covers only its start)."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        opened = os.fstat(handle.fileno())
        if not stat.S_ISREG(opened.st_mode):
            raise OSError(f"not a regular file: {path.name}")
        if expect is not None and ((opened.st_dev, opened.st_ino) != (expect.st_dev, expect.st_ino)
                                   or opened.st_nlink > 1):
            raise OSError(f"changed while it was read: {path.name}")
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise TooLarge(f"larger than {MAX_BYTES} bytes: {path.name}")
    return data


class TooLarge(OSError):
    """A file `_read_file` refuses for its size."""


def read_folder(key: str) -> dict:
    """Every file of the skill's folder, hashed, with the text of each that is UTF-8, and its SKILL.md parsed. A link
    anywhere in it (the folder itself included), or a file with another name on disk, is refused, and each file is
    opened without following a link and must be the file that was checked, so what was hashed is what is used. Raises
    Unreadable."""
    from server.services import skill_import
    files, texts = _read_tree(folder(key))
    raw = texts.get("SKILL.md")
    parsed = skill_import.parse_skill_md(raw, f"{key}/SKILL.md") if raw is not None else None
    if parsed is None:
        raise Unreadable("no valid SKILL.md")
    # CAP8-2's hook rule, here too: another tool's skill with a hook on a blocking or unknown event is never read
    # (so never switched on); one with quiet hooks is, and its card says they won't run. The folder isn't Arslan's.
    try:
        hook_rows = skill_import.frontmatter_hook_rows(raw, where=f"{key}/SKILL.md")
    except skill_import.HookRefused as exc:
        raise Unreadable(str(exc)) from None
    return {"files": files, "texts": texts, "info": parsed, "hooks": [row["event"] for row in hook_rows],
            "hook_rows": hook_rows}


def _read_tree(base: Path) -> tuple[dict[str, str], dict[str, str]]:
    # The folders above the skill's own may be links (~/.agents linked elsewhere is supported, command_sandbox
    # held_ancestors), and the opens below follow none: so they start from the real path. The skill's folder and
    # everything in it are still looked at as they are.
    base = base.parent.resolve() / base.name
    try:
        info = os.lstat(base)
    except OSError as exc:
        raise Unreadable("missing") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise Unreadable("not a folder")
    files: dict[str, str] = {}
    texts: dict[str, str] = {}
    total = 0
    for current, dirs, names in os.walk(base, followlinks=False):
        here = Path(current)
        # Python's own byte-code cache: never read or run (run_python takes only the `.py` texts), and written by
        # whatever ran a script, so it would read as a change.
        dirs[:] = [name for name in dirs if name != "__pycache__"]
        for name in sorted(dirs):
            if (here / name).is_symlink():
                raise Unreadable("holds a link")
        for name in sorted(names):
            if name in _IGNORED:
                continue
            path = here / name
            try:
                info = os.lstat(path)
            except OSError as exc:                  # gone between the listing and here
                raise Unreadable("a file can't be read") from exc
            if not stat.S_ISREG(info.st_mode):
                raise Unreadable("holds a link or a special file")
            if info.st_nlink > 1:
                raise Unreadable("a file has another name on disk (a hard link)")
            if len(files) >= MAX_FILES:
                raise Unreadable("too many files")
            # Opened as _read_file does, and it must be the file just looked at (its device and inode). O_NONBLOCK: a
            # FIFO swapped in can't hold the open. _NOFOLLOW: nor a folder on the way swapped for a link after the walk
            # looked at it, where O_NOFOLLOW_ANY exists. Not in _read_file: CAP8-2's import reads another tool's skills
            # with it, and whether a second name refuses those is that import's to decide.
            try:
                fd = os.open(path, os.O_RDONLY | _NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as handle:
                    opened = os.fstat(handle.fileno())
                    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                        raise Unreadable("a file changed while it was read")
                    data = handle.read(MAX_BYTES + 1)
            except OSError as exc:
                raise Unreadable("a file can't be read") from exc
            total += len(data)
            if total > MAX_BYTES:
                raise Unreadable("too large")
            rel = path.relative_to(base).as_posix()
            files[rel] = hashlib.sha256(data).hexdigest()
            try:
                texts[rel] = data.decode("utf-8")
            except UnicodeDecodeError:
                pass
    return files, texts


def digest(files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(sorted(files.items())).encode("utf-8")).hexdigest()


def _matches(read: dict | None, entry: dict | None) -> bool:
    """The hash check: the folder as read now is exactly what was approved."""
    return read is not None and entry is not None and entry.get("files") is not None and read["files"] == entry["files"]


def _read_or_none(key: str) -> dict | None:
    """The folder, or None when it can't be read for any reason (a file gone mid-read, a SKILL.md the YAML reader
    chokes on): that folder only counts as unreadable, and never stops the others' reading."""
    try:
        return read_folder(key)
    except Unreadable:
        return None
    except Exception as exc:  # noqa: BLE001 — one folder's failure is that folder's, read as unreadable
        logger.warning("skill folder %s could not be read: %s", key, type(exc).__name__)
        return None


def still_arslans(key: str) -> bool:
    """Whether the folder under `key` is still exactly what Arslan installed there: its entry says Arslan's and the
    files match the recorded hashes. Only then may a cleanup move it to the Trash; a folder that differs may be the
    user's or another tool's by now, and stays where it is."""
    entry = entries().get(key)
    if not entry or entry.get("by") != ARSLAN:
        return False
    # What was approved, or else what Arslan wrote (a CAP8-2 copy before its card).
    mine = entry.get("files") if entry.get("files") is not None else _written().get(key)
    return _matches(_read_or_none(key), {"files": mine})


async def _orphan(key: str) -> bool:
    """A row another tool's folder made, whose manifest entry is gone (the manifest lost, or a save that never
    happened): never approved, so it needs its card and is never read as Arslan's own (fail closed)."""
    async with db_session.AsyncSessionLocal() as db:
        pack = await db.get(SkillPack, key)
    return pack is not None and pack.category == OTHER_TOOL


# ── the registry's view ────────────────────────────────────────────────────────────────────────────────────────

def _list_and_read() -> tuple[list[str], dict[str, dict | None]]:
    """The folder's plain-named skills and each one read (None: unreadable). Blocking: run in a thread."""
    base = root()
    try:
        names = sorted(e.name for e in os.scandir(base) if plain_key(e.name))[:MAX_SKILLS] if base.is_dir() else []
    except OSError:
        names = []
    # Review of #1147: a seeded key is read too. Its row may be another tool's from before the key was seeded (the
    # seeder leaves it alone), and that row keeps its change check; _sync skips the key only for a real seed row.
    return names, {key: _read_or_none(key) for key in names}


async def sync() -> dict[str, str]:
    """Read the folder and bring the rows in line: a new skill folder becomes a row "from another tool", switched off
    until its card; one whose files changed is switched off; one another tool removed goes (Arslan's own stays, off,
    for the user to delete). Returns each folder skill's status: "ok", "new" (never approved), "changed" or "gone".

    The folder is listed and read in a worker thread, off the event loop: a slow disk or a large folder never holds
    up the server. The read is not under `manifest_lock()` (#808 review: one slow read held up every install, approval
    and folder-skill read). The rows and the manifest change under it, after it is taken: an approval or an install
    half done (its rows committed and its hashes not yet written, or the other way round) is waited for. A skill
    whose manifest entry changed while the folder was read (an install, an approval, a delete) is read again then."""
    before = entries()
    names, reads = await asyncio.to_thread(_list_and_read)
    async with manifest_lock():
        known = entries()
        moved = sorted(k for k in set(known) | set(before) if known.get(k) != before.get(k))
        if moved:
            names, reads = await asyncio.to_thread(_read_again, names, reads, moved)
        return await _sync(names, reads, known)


def _read_again(names: list[str], reads: dict, keys: list[str]) -> tuple[list[str], dict]:
    """`_list_and_read` again for `keys` only: what an Arslan writer changed while the folder was being read."""
    names, reads = set(names), dict(reads)
    for key in keys:
        if os.path.lexists(folder(key)):
            names.add(key)
            reads[key] = _read_or_none(key)
        else:
            names.discard(key)
            reads.pop(key, None)
    return sorted(names), reads


async def _sync(names: list[str], reads: dict, known: dict) -> dict[str, str]:
    status: dict[str, str] = {}
    # The manifest changes only after the rows' commit: a failure on the way leaves the rows as they were and the
    # manifest too, never a row whose entry is gone (and an entry with no row reads as nothing).
    from server.services import capability_install
    later: dict[str, dict | None] = {}
    clear_unfinished()
    async with db_session.AsyncSessionLocal() as db:
        keys = sorted(set(names) | set(known))
        packs = {p.key: p for p in (await db.execute(select(SkillPack).where(SkillPack.key.in_(keys)))).scalars()}
        for key in sorted(set(known) - set(names)):
            pack = packs.get(key)
            if known[key].get("by") == OTHER:
                if pack is not None and pack.category == OTHER_TOOL:
                    await db.delete(pack)
                later[key] = None
                continue
            if pack is None and known[key].get("going_in"):     # a crash came before its folder was in place
                later[key] = None
                continue
            if pack is not None:
                pack.enabled = False
            status[key] = "gone"
        for key in names:
            pack = packs.get(key)
            if key in SEEDED and (pack is None or is_seed(pack)):
                continue                       # Arslan's own bundled skill: the folder never shadows it
            if pack is not None and key not in known and pack.category != OTHER_TOOL:
                continue                       # a skill Arslan has from elsewhere: the folder never shadows it
            read = reads.get(key)
            if pack is None:
                if read is None:
                    continue
                if known.get(key, {}).get("going_in") and still_arslans(key):      # an install a crash cut short
                    capability_install.to_trash(folder(key), prefix="Arslan leftover skill files")
                    later[key] = None
                    continue
                info = read["info"]
                db.add(SkillPack(key=key, name=info["name"], category=OTHER_TOOL, description=info["description"],
                                 tier="safe", status="registered", body=info["body"], enabled=False))
                later[key] = {"by": OTHER, "files": None}
                status[key] = "new"
                continue
            entry = known.get(key)
            if entry is None:                  # the manifest was lost: read as never approved
                entry = {"by": OTHER, "files": None}
                later[key] = entry
            if _matches(read, entry):
                status[key] = "ok"
                continue
            if pack.enabled is not False:
                pack.enabled = False
                logger.warning("skill folder %s changed since it was approved; switched off", key)
            status[key] = "new" if entry.get("files") is None else "changed"
        await db.commit()
    for key, entry in later.items():
        if entry is None:
            forget(key)
        else:
            record(key, **entry)
    return status


async def _switch_off(key: str) -> None:
    async with db_session.AsyncSessionLocal() as db:
        pack = await db.get(SkillPack, key)
        if pack is not None and pack.enabled is not False:
            pack.enabled = False
            await db.commit()


async def checked(key: str) -> dict | None:
    """For read_skill and run_python: None for a skill that is not folder-backed; otherwise the folder as read now,
    when it matches what was approved. Raises Changed (and switches the skill off) when it doesn't."""
    known = entries()
    if key not in known and not await _orphan(key):
        return None
    read = await asyncio.to_thread(_read_or_none, key)      # any failure to read is a mismatch: switched off
    if _matches(read, entries().get(key)):
        return read
    # A mismatch: compared again under the lock, so an approval in progress (its row on, its hashes not yet written)
    # is waited for instead of switched off.
    async with manifest_lock():
        if not _matches(read, entries().get(key)):
            await _switch_off(key)
            raise Changed(key)
    return read


async def needs_card(key: str) -> bool:
    """Whether switching this skill on needs its card first: a folder skill never approved, or changed since, or
    another tool's whose manifest entry is gone."""
    known = entries()
    if key not in known:
        return await _orphan(key)
    return not _matches(await asyncio.to_thread(_read_or_none, key), known[key])


def card(key: str) -> dict:
    """The card before a folder skill's first use, or after its files changed (CAP4's facts: the whole SKILL.md, the
    scan's findings first, every file). It says the folder is shared. `digest` is what a yes approves. Raises
    Unreadable."""
    return _card(key, read_folder(key))


def _hook_rows(known: dict, read: dict) -> list[dict]:
    """A skill's hooks as stored (HOOK-1): those its folder declares, with the switches its record kept, or (Arslan's
    copy, whose SKILL.md holds none) its record's."""
    from server.services import plugin_hooks
    if read.get("hook_rows"):
        return plugin_hooks.carry(known.get("hook_rows"), read["hook_rows"])
    return known.get("hook_rows") or []


def _card(key: str, read: dict) -> dict:
    from server.services import capability_scan, plugin_hooks
    from server.orchestrator import untrusted
    known = entries().get(key) or {"by": OTHER, "files": None}
    texts, info = read["texts"], read["info"]
    references = {p: t for p, t in texts.items() if p.startswith("references/")}
    code = {p: t for p, t in texts.items() if p != "SKILL.md" and p not in references}
    scan = capability_scan.scan_skill("\n".join((texts["SKILL.md"], info["frontmatter"], info["name"],
                                                 info["description"], info["body"])), code, references)
    return {"kind": "skill_folder", "key": key, "name": info["name"], "description": info["description"],
            "origin": "installed" if known.get("by") == ARSLAN else "other_tool",
            "changed": known.get("files") is not None, "folder": f"~/.agents/skills/{key}",
            "skill_md": texts["SKILL.md"], "hidden": untrusted.hidden_summary(info["body"]),
            "files": sorted(read["files"]), "unscanned": sorted(p for p in read["files"] if p not in texts),
            "scan": scan, "digest": digest(read["files"]),
            # CAP8-2: hooks that won't run, the folder's own and those stripped from Arslan's copy at its install.
            "hooks": [*(known.get("hooks") or []), *(read.get("hooks") or [])],
            # HOOK-1: their rows, switches as stored: Arslan's copy keeps them in its record (stripped from the
            # folder); another tool's folder holds its own, each switch as its record last kept it.
            "hook_rows": plugin_hooks.card_rows(_hook_rows(known, read)),
            # The folder is shared by several tools: what is installed there, others may read and use (CAP6a).
            "shared_folder": True}


async def approve(key: str, shown: str) -> None:
    """The card's yes: record exactly the files the card showed (by `shown`, its digest) and switch the skill on, its
    row's text from that SKILL.md. Refused when the files changed after the card, or the scan blocks them."""
    from server.services import capability_list
    known = entries()
    if key not in known:
        raise NotApproved("not_found")
    if await capability_list._part_of_a_plugin(f"skill:{key}"):
        raise NotApproved("part_of_a_plugin")    # only its plugin's switch reaches a part (CAP7b)
    def read_and_card() -> tuple[dict, dict]:
        read = read_folder(key)                # one read: what is checked here is what is recorded
        return read, _card(key, read)
    try:
        read, now = await asyncio.to_thread(read_and_card)
    except Exception as exc:  # noqa: BLE001 — anything that stops the reading approves nothing
        raise NotApproved("unreadable") from exc
    if now["digest"] != shown:
        raise NotApproved("changed")
    if now["scan"]["level"] == "blocked":
        raise NotApproved("blocked")
    # #795 review: under the lock from the first hash write to the last, so a reload (`sync`) or a read (`checked`)
    # in between waits for the hashes instead of finding the skill on and unapproved, and switching it off.
    async with manifest_lock():
        async with db_session.AsyncSessionLocal() as db:
            pack = await db.get(SkillPack, key)
            if pack is None:
                raise NotApproved("not_found")
            info = read["info"]
            pack.name, pack.description, pack.body, pack.enabled = info["name"], info["description"], info["body"], True
            by = known[key].get("by") or OTHER
            # A re-approval clears the earlier hashes first: if the row commits and the new hashes never get
            # written, the folder (even back at the earlier files) reads as unapproved beside the new text, never as
            # approved.
            record(key, by=by, files=None)
            await db.commit()
        # After the commit: a commit that fails leaves the files unapproved. A stop before this line leaves them
        # unapproved too, and the next read switches the skill off (fail closed).
        # HOOK-1: a folder's own hooks are stored with what was approved, each switch as its record kept it.
        record(key, by=by, files=read["files"],
               **({"hook_rows": _hook_rows(known[key], read)} if read["hook_rows"] else {}))


#: A skill being written, beside its place until it is whole (`skill_import.install_prepared`): no reader takes it.
NEW = ".arslan-new-"


def clear_unfinished() -> None:
    """What a crash left of a skill being written. Under `manifest_lock()`, so none is being written now."""
    for leftover in root().glob(f"{NEW}*"):
        if not leftover.is_symlink():
            shutil.rmtree(leftover, ignore_errors=True)


def write_new(base: Path, expected: dict[str, str]) -> dict[str, str]:
    """Write a skill Arslan installs into its new folder (made by the caller): each file created new, never through
    a link, then the folder read back. Returns the hashes the manifest keeps; ValueError when the folder holds
    anything else."""
    for rel in sorted(expected):
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(expected[rel])
    try:
        found = _read_tree(base)[0]
    except Unreadable as exc:
        raise ValueError(f"the skill's folder does not match what was checked: {exc}") from exc
    want = _hashes(expected)
    if found != want:
        raise ValueError("the skill's folder does not match what was checked")
    return want


def _hashes(expected: dict[str, str]) -> dict[str, str]:
    return {rel: hashlib.sha256(text.encode("utf-8")).hexdigest() for rel, text in expected.items()}


def skill_md(name: str, description: str, body: str) -> str:
    """The SKILL.md Arslan writes for a skill it installs: the row's text under a name/description frontmatter."""
    head = yaml.safe_dump({"name": name, "description": description}, allow_unicode=True, sort_keys=False)
    return f"---\n{head}---\n\n{body}\n"
