"""Unified-memory implementation of legacy recall/remember tool names."""
import logging
import re
from dataclasses import replace
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import func, or_, select

from arslan.companion.memory import MemoryError, MemoryScope, MemoryWrite
from server.db.companion_models import MemorySource
from server.db.models import MemoryEntry, MemoryRevision
from server.services import personal_context as pc
from server.services.memory_repository import repository

logger = logging.getLogger(__name__)


async def _about_you(actor, ctx):
    """INB2: the turn's own state for a new "about you" entry: the user present (the allowlist,
    server/services/presence.py) and the whole conversation clean: everything this turn took in is on the
    user's allowlist (untrusted.known_local: nothing attached, no project knowledge, only known-local tools;
    #475 F2), and every other run of the conversation recorded the same (`runs.read_outside`; no record,
    NULL, counts as off it: older runs, a crashed one, a job still running). Off the list too: a turn with a
    note or practice in view that came from a run off it, or with the project card (#475 H1/H2)."""
    from sqlalchemy import or_

    from server.db import session as db_session
    from server.db.models import Run
    from server.orchestrator import run_trace, untrusted
    from server.services import presence
    # This turn and every earlier turn of this run (#475 review, F5); with no conversation whose other runs can
    # be checked, nothing is known to be clean (F7).
    clean = untrusted.known_local() and run_trace.outside() is not True and bool(ctx.conversation_id)
    if clean:
        async with db_session.AsyncSessionLocal() as db:
            query = select(Run.id).where(Run.conversation_id == ctx.conversation_id,
                                         or_(Run.read_outside.is_(None), Run.read_outside.is_(True)))
            if ctx.source_run_id is not None:
                query = query.where(Run.id != ctx.source_run_id)
            clean = (await db.execute(query.limit(1))).first() is None
    return replace(actor, user_present=presence.present(), conversation_clean=clean)


# #475 H1 (the user, 2026-10-29): entries that took effect as the user's words or choice, or as an "about you"
# entry from a clean conversation. Every other entry in a turn's context (Arslan's notes, and any kind added
# later) is traced back to the run that wrote it.
USER_KINDS = frozenset({"user_form", "explicit_user_request", "legacy_user_edit", "legacy_manual", "auto_noticed",
                        "arslan_about_you"})


async def from_off_the_list(used) -> bool:
    """#475 H1 (the user, 2026-10-29): whether a memory entry in a turn's context (its receipt's `used`) came
    from a run off the list, which puts the turn off it too (untrusted.off_list_in), so what it writes or says
    counts the same later. The version in view is traced: one the user wrote or switched on (a source of
    theirs) is clean; otherwise every run its sources name must have recorded `runs.read_outside` false. No
    run named, a run that is not there, or NULL counts as off the list."""
    from server.db import session as db_session
    from server.db.companion_models import MemorySource
    from server.db.models import Run
    shown = {(ref.id, ref.revision) for ref in used if ref.kind == "memory"}
    if not shown:
        return False
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(MemoryEntry.id, MemoryEntry.confirmation_kind, MemoryRevision.id,
                                        MemoryRevision.version).join(
            MemoryRevision, MemoryRevision.entry_id == MemoryEntry.id).where(
            MemoryEntry.id.in_({entry for entry, _ in shown})))).all()
        traced = {revision for entry, kind, revision, version in rows
                  if (entry, version) in shown and kind not in USER_KINDS}
        if not traced:
            return False
        sources = (await db.scalars(select(MemorySource).where(MemorySource.revision_id.in_(traced)))).all()
        named = {source.source_ref.get("run_id") for source in sources} - {None}
        clean = set((await db.scalars(select(Run.id).where(Run.id.in_(named), Run.read_outside.is_(False)))).all())
    for revision in traced:
        mine = [source for source in sources if source.revision_id == revision]
        if any(source.author == "user" for source in mine):
            continue
        if not mine or any(source.source_ref.get("run_id") not in clean for source in mine):
            return True
    return False


def _flagged(args, sensitivity: str = "normal") -> str:
    """#475 F4 (the user, 2026-10-29): Arslan may add `sensitive: true` to a write. It only ever makes the
    write stricter: normal or unknown becomes sensitive; leaving it out or saying false changes nothing, and
    decide_write's keywords still apply. Judging sensitivity by category is later."""
    return "sensitive" if args.get("sensitive") and sensitivity in ("normal", "unknown") else sensitivity


async def _same_meaning(content: str, kind: str, scope, core, args, ctx):
    """MEM1: the entry this new one would repeat in other words (memory_merge), or None."""
    from server.services import memory_merge
    return await memory_merge.same_meaning(content, ctx=ctx, kind=kind, scope=scope, core=core,
                                           sensitive=_flagged(args) != "normal")


def _tell_the_window(ctx, result: dict) -> None:
    """INB2: the chat line after a turn. A new entry that took effect reads "remembered … [Undo]"
    (fact_saved); one that waits names its proposal, version, text and reason (memory_proposed), so a
    sensitive one's two buttons answer exactly that proposal. Window socket only; the Bridge never
    forwards these frames (desktop/bridge FrameMapper maps a fixed list of types)."""
    from server.services import run_registry
    if not ctx.conversation_id or not result.get("ok") or not result.get("id"):
        return
    if result.get("status") not in ("active", "proposed"):
        return          # #475 recheck, G2: it landed on a paused or quarantined entry: nothing was remembered
    waiting = result.get("status") == "proposed"
    frame = {"type": "memory_proposed" if waiting else "fact_saved", "content": result.get("content"),
             "sensitive": result.get("sensitivity", "normal") != "normal",
             "entry_id": result.get("id"), "version": result.get("version")}
    if waiting:
        frame |= {"proposal_id": result.get("proposal_id"), "reason": result.get("reason"),
                  "waits_because": result.get("waits_because")}
    run_registry.make_emit(ctx.conversation_id)(frame)     # each window is isolated there: a dead one breaks nothing


async def _context(caller):
    """The turn's context, with the switch for sensitive entries read again: an answer after it went off has none, also
    in a turn or job that began with it on."""
    ctx = pc.current()
    if ctx is None or caller is None or caller.actor not in {"host", "spawn"}:
        return None
    if caller.actor == "spawn":
        if caller.spawn_id is None:
            return None
        ctx = pc.worker_context(ctx, str(caller.spawn_id))
    if ctx.allow_sensitive:
        from server.db import session as db_session
        from server.services import settings_service
        async with db_session.AsyncSessionLocal() as db:
            ctx = replace(ctx, allow_sensitive=await settings_service.sensitive_memory_allowed(db))
    return ctx


async def recall(args, caller):
    ctx = await _context(caller)
    if ctx is None:
        return {"ok": True, "hits": [], "reason": "memory_context_unavailable"}
    query = str(args.get("query") or "")
    # beta.4 (item 9): the core sets the turn's block already shows aren't handed back
    result = await pc.assemble(query, context=ctx, leave_out=pc.in_view(ctx))
    # v0.1.65: assemble ranks every kind of entry together (facts, learnings, the user's notes), so `kind` only
    # chooses memory, material, or both (none given). `note` was offered and returned nothing; an unlisted kind
    # (a model copying remember's `preference`, say) reads memory too: the enum isn't checked (_schema_problem).
    # beta.4 (item 9): each entry is named once, as `[id vN]` in the text. The receipt (`used`) is stored by
    # `pc.record` for deletion and the Memory evidence view; the model's copy carried it twice more.
    # One that finds nothing is stored too: it says why. Only that one may be missing: it cites no memory.
    hits = []
    if args.get("kind") != "material":
        if result.text:
            hits.append({"kind": "memory", "content": result.text})
        try:
            with pc.bind(ctx):
                await pc.record(result, block=False)
        except Exception:  # noqa: BLE001
            if hits:
                raise
            logger.warning("receipt of an empty recall not written", exc_info=True)
    if query and args.get("kind") in {None, "material"}:
        from server.services import knowledge
        with pc.bind(ctx):
            materials = await knowledge.retrieve_scoped(query, spawn_id=caller.spawn_id, record_usage=False, asked_for=True)
            missed = not materials and await knowledge.has_materials()
        hits.extend({"kind": "material", "content": content, "source": source} for source, content in materials)
        if missed:
            return {"ok": True, "hits": hits, "note": NO_MATERIAL}
    return {"ok": True, "hits": hits}


#: The materials are found by their words (material_index), so a miss may only mean other words. The same line each time,
#: with nothing of the query in it, so that a miss after a miss is the same result again, and a turn that goes on missing
#: is ended by the rule for that (runtime_policy.ProgressPolicy, the fourth repeat).
NO_MATERIAL = ("The project's materials were searched and none holds these words. If the answer may be in one, try once or twice "
               "more with other words for it, also in the language the material may be written in.")


# How the memory block shows an entry, `[<id> vN]`; remember's description points the model at it (#1117). Exactly that,
# or without the brackets: an ASCII id, one ASCII space, an ASCII version from 1 with at most nine digits (so reading
# it never fails).
_SHOWN_TARGET = re.compile(r"([0-9A-Za-z-]+) v([1-9][0-9]{0,8})")


def _target(raw: str) -> tuple[str, int | None]:
    """The id, and the version the shown form names (None for a bare id). Anything else is a bare id, unknown if
    wrong."""
    raw = raw.strip()
    inner = raw[1:-1] if raw[:1] == "[" and raw[-1:] == "]" else raw
    shown = _SHOWN_TARGET.fullmatch(inner)
    return (shown[1], int(shown[2])) if shown else (raw, None)


def _own_edits(ctx, edits) -> None:
    """Once they are committed: the running task's own edits, told to that task alone (as `pc.record` registers).
    memory_note's only: what `remember` writes over an entry a turn was shown always waits for the user."""
    from server.services import task_service
    runtime = task_service.current()
    if runtime is not None and runtime.task_id == ctx.task_id:
        runtime.memory_edited(edits)


def _refused(exc: MemoryError) -> dict:
    """The model tells the user what a refusal says. After a delete it said "not possible", and the noticing step, which
    goes by when the user said it, then kept the same thing."""
    if exc.code not in {"memory_source_deleted", "memory_previously_deleted"}:
        return {"ok": False, "code": exc.code}
    return {"ok": False, "code": exc.code, "note": "This tool did not save it: a memory was deleted here. What the user "
            "says in their own words may still be remembered after your reply, and a line under it says so. Tell them "
            "neither that it was saved nor that it can't be."}


async def remember(args, caller):
    from server.orchestrator import untrusted
    ctx = await _context(caller)
    if ctx is None:
        return {"ok": False, "code": "memory_context_unavailable"}
    if ctx.no_learning or ctx.temporary:
        return {"ok": False, "code": "learning_disabled"}
    action = args.get("action")
    if action in {"delete", "mark_stale"}:
        return {"ok": False, "code": "user_confirmation_required",
                "next_action": "open_memory_settings"}
    if args.get("kind") not in {"fact", "learning", "preference"} or action not in {"append", "supersede"}:
        return {"ok": False, "code": "unsupported_memory_action"}
    if caller.actor != "host":
        # C7c-4: an expert's own memory (scope `expert`) takes no new writes. Refused here, never redirected to
        # the project or global scope: that would widen what a worker may write. decide_write refuses the scope too.
        return {"ok": False, "code": "memory_scope_denied"}
    actor = replace(ctx.actor("host"), tool="remember")
    scope = MemoryScope(kind="project", id=ctx.project_id) if ctx.project_id else MemoryScope(kind="global")
    kind = "experience" if args.get("kind") == "learning" else "preference"
    if action == "append" and caller.actor == "host" and kind == "preference":
        actor = await _about_you(actor, ctx)                  # INB2: a new "about you" entry only
    content = untrusted.clean_body(args.get("content"), shown_only=True)     # here: a click, a paste, any client
    match = await _same_meaning(content, kind, scope, None, args, ctx) if action == "append" else None
    write = None
    try:
        async with repository() as repo:
            if action == "append":
                write = MemoryWrite(content=content, kind=kind, scope=scope, sensitivity=_flagged(args))
                # MEM1 lands only on an entry the model may see or already holds (I2); any other match binds the
                # write's restrictions instead (I1).
                lands = match is not None and await _lands(repo, ctx, match.id)
                result = (await repo.place(match, write, actor) if lands else None) \
                    or await repo.create(write, actor, shows=lambda entry_id: _shows(repo, ctx, entry_id),
                                         known=lambda entry_id: _known(repo, ctx, entry_id),
                                         also=(match.id,) if match and not lands else ())
            else:
                # v0.1.66 (memory merge, 0104): the entry id the memory block shows (`[<id> vN]`), as memory_note takes
                # it. The numeric v1 alias it used to take went with memory_legacy_map, and the model never saw one.
                target = args.get("target_id")
                if not isinstance(target, str) or not target.strip():
                    return {"ok": False, "code": "memory_target_required"}
                target, shown_version = _target(target)
                entry = await repo.get(target, owner_id=ctx.owner_id)
                if not await _shows(repo, ctx, entry.id) or entry.kind != kind:
                    # An id the model may not see answers exactly as an unknown one, before any scope or version
                    # check, and nothing is proposed against it (review of #1064); so does a learning by a fact's id,
                    # or the reverse.
                    raise MemoryError("memory_not_found")
                if (entry.scope_kind, entry.scope_id) != (scope.kind, scope.id):
                    return {"ok": False, "code": "memory_scope_denied"}
                expected = args.get("expected_version")
                if shown_version is not None:
                    # The bracket's version stands for expected_version; the two disagreeing is refused, never
                    # resolved by picking one.
                    if expected is not None and (type(expected) is not int or expected != shown_version):
                        raise MemoryError("memory_version_conflict")
                    expected = shown_version
                if not isinstance(expected, int) or isinstance(expected, bool):
                    return {"ok": False, "code": "memory_version_required"}
                revision = await repo.db.get(MemoryRevision, entry.current_revision_id)
                # A model's supersede is an edit proposal, even when a previous
                # explicit save request exists. Replacing confirmed text needs UI
                # review of the exact old/new versions.
                result = await repo.revise(entry.id, expected, MemoryWrite(
                    content=content, kind=entry.kind, scope=scope,
                    sensitivity=_flagged(args, entry.sensitivity), use_policy=entry.use_policy,
                    topic=(revision.structured_value or {}).get("topic"),
                ), replace(actor, explicit_save_ref=None, allow_global_save=False),
                    shows=lambda entry_id: _shows(repo, ctx, entry_id))
            # The window's chat line reads the whole result (its words, sensitivity, proposal); the model is answered
            # only that its write was recorded (`_answer`).
            out = _answer(result)
            # B7 (#1056): it landed on an existing entry this context may show: receipted by id. One it may not show is
            # never cited, so no receipt holds a hidden entry at its stored version (review of #1064).
            cite = bool(result.get("deduplicated") or result.get("merged")) and await _shows(repo, ctx, out["id"])
        if cite:            # after the write commits: the receipt's own session must not wait on this one's lock
            await pc.record_returned(ctx, [result])
        window = {"ok": True, **result}
        # MEM1: a refresh is not a new memory; a proposal a merge made or joined is announced (②Main's L2).
        if action == "append" and kind == "preference" and caller.actor == "host" and (
                not result.get("merged") or result.get("proposal_id")):
            _tell_the_window(ctx, window)
        return out
    except MemoryError as exc:
        return _refused(exc)
    except ValidationError:
        return {"ok": False, "code": "invalid_memory_input"}


NOTE_SETS = {"about_you": ("preference", pc.CORE_ABOUT_YOU_CHARS), "notes": ("experience", pc.CORE_NOTES_CHARS)}


async def _listed(ctx, listing: dict, answer: dict) -> dict:
    """An answer that lists a set's entries, word for word: receipted (B7), like any memory the model is shown."""
    await pc.record_returned(ctx, listing["entries"])
    return {**answer, **listing}


async def _note_set(repo, owner_id: str, member: str) -> list[dict]:
    kind = NOTE_SETS[member][0]
    rows = (await repo.db.execute(select(MemoryEntry, MemoryRevision).join(
        MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id,
    ).where(MemoryEntry.owner_id == owner_id, MemoryEntry.kind == kind, MemoryEntry.scope_kind == "global",
            MemoryEntry.status.in_(("active", "proposed")),
            # One past its review date is out of the context: it takes no room in the set (#1058 review).
            or_(MemoryEntry.review_at.is_(None), MemoryEntry.review_at > datetime.utcnow()),
            ).order_by(MemoryEntry.updated_at.desc()))).all()
    return [{"id": entry.id, "version": entry.version, "status": entry.status,
             "text": " ".join((revision.content or "").split()),
             "sensitivity": entry.sensitivity, "use_policy": entry.use_policy}
            for entry, revision in rows if (revision.structured_value or {}).get("core") == member]


async def _listing(repo, ctx, member: str, cap: int, current: list[dict]) -> dict:
    """What a memory_note answer may show the model of a set: exactly what its memory block could (v0.1.66 privacy
    fix A): the entries `personal_context._eligible_statement` admits in this context, and nothing where no memory may
    be shown (`may_show_memory`). Its size is theirs alone: no count of entries it isn't shown, and no room they take
    (#1071 design note, I2: before, `withheld` and `used_chars` counted entries the model can't see)."""
    if not pc.may_show_memory(ctx):
        return {"set": member, "limit_chars": cap, "entries": []}
    eligible = await pc._eligible_statement(repo.db, ctx, datetime.utcnow())
    ids = [row["id"] for row in current]
    allowed = set((await repo.db.execute(eligible.with_only_columns(MemoryEntry.id).where(
        MemoryEntry.id.in_(ids)))).scalars()) if ids else set()
    shown = [{key: row[key] for key in ("id", "version", "status", "text")} for row in current if row["id"] in allowed]
    return {"set": member, "limit_chars": cap, "used_chars": sum(len(row["text"]) for row in shown), "entries": shown}


async def _lands(repo, ctx, entry_id) -> bool:
    """Whether a MEM1 match may take the write: an entry the model may see, or one it already holds (I2)."""
    return await _shows(repo, ctx, entry_id) or await _known(repo, ctx, entry_id)


async def _known(repo, ctx, entry_id) -> bool:
    """Whether this conversation's model already holds that entry id: one of its own tool writes made or met it (a
    source from this conversation's remember or memory_note). Such an entry may be landed on when hidden (I2: the id
    reaches the model only if it had it)."""
    if not entry_id or not ctx.conversation_id:
        return False
    return await repo.db.scalar(select(MemorySource.id).where(
        MemorySource.entry_id == entry_id,
        func.json_extract(MemorySource.source_ref, "$.conversation_id") == ctx.conversation_id,
        func.json_extract(MemorySource.source_ref, "$.tool").in_(("remember", "memory_note"))).limit(1)) is not None


async def _shows(repo, ctx, entry_id) -> bool:
    """Whether this context's memory block could show that entry (`personal_context._eligible_statement`)."""
    if not entry_id or not pc.may_show_memory(ctx):
        return False
    eligible = await pc._eligible_statement(repo.db, ctx, datetime.utcnow())
    return await repo.db.scalar(eligible.with_only_columns(MemoryEntry.id).where(MemoryEntry.id == entry_id)) is not None


def _answer(result: dict) -> dict:
    """What the model is told of its write: that it was recorded, and the entry's id (I2 keeps that id the same with or
    without entries it can't see). Nothing else, and the same fields whatever became of it: whether it took effect or
    waits for the user (To sort) can depend on entries the model can't see (I1, the room, a same-words entry in another
    set), so the answer never says which. No status, no version, no "saved", no "waits" (the audit's property after
    #1071: a write the user didn't make is answered only with what is true in both worlds; `waits` was tried in #1117
    and dropped after two failed rounds, the coordinator's call). The tools' descriptions say once that a recorded entry
    may wait for the user. Its text never comes back (privacy fix A); a proposal's id stays with the chat line."""
    return {"ok": True, "id": result.get("id") or result.get("target_id"), "recorded": True}


def _full(listing: dict, answer: dict) -> dict:
    """A full set: what the model is shown of it (I2: nothing about entries it isn't shown)."""
    return {**answer, **listing}


async def note(args, caller):
    """0.1.52 S4: memory_note — edit the two always-in-view sets by entry id.

    "about_you" follows the normal write rules: active only when it is the user's own
    explicit save request, otherwise a proposal. "notes" (facts about this Mac and
    setup) take effect at once only when this turn read nothing from outside
    (D2); after web, file or command output the same write is a proposal. "remove"
    takes an entry out of the set; deleting stays the user's (Brain)."""
    from server.orchestrator import untrusted
    if caller is None or caller.actor != "host":
        return {"ok": False, "code": "memory_note_host_only"}
    ctx = await _context(caller)
    if ctx is None:
        return {"ok": False, "code": "memory_context_unavailable"}
    if ctx.no_learning or ctx.temporary:
        return {"ok": False, "code": "learning_disabled"}
    action, member = args.get("action"), args.get("set")
    if action not in {"add", "replace", "remove"} or member not in NOTE_SETS:
        return {"ok": False, "code": "unsupported_memory_action"}
    kind, cap = NOTE_SETS[member]
    text = " ".join(untrusted.clean_body(args.get("text"), shown_only=True).split())
    if action != "remove" and not text:
        return {"ok": False, "code": "memory_text_required"}
    actor = replace(ctx.actor("host"), tool="memory_note")
    if member == "notes":
        actor = replace(actor, auto_activate_own_notes=not untrusted.external_seen())
    elif action == "add":
        actor = await _about_you(actor, ctx)                  # INB2: a new "about you" entry only
    match = await _same_meaning(text, kind, MemoryScope(kind="global"), member, args, ctx) if action == "add" else None
    try:
        async with repository() as repo:
            current = await _note_set(repo, ctx.owner_id, member)
            listing = await _listing(repo, ctx, member, cap, current)
            # The room: what the model is shown decides the answer (I2); what is stored decides whether the write
            # takes effect. A write that fits what it is shown but not the set waits for the user ("To sort") instead
            # of pushing the user's older entries out of the memory block, which keeps each set newest first within its
            # budget, and the model is answered as for one that fits (review of #1071, option B). With memory off it is
            # shown nothing, so an add longer than the whole set is the only one refused.
            used = sum(len(row["text"]) for row in current if row["status"] == "active")
            lands = match is not None and await _lands(repo, ctx, match.id)
            if action == "add" and not lands and listing.get("used_chars", 0) + len(text) > cap:
                return await _listed(ctx, listing, _full(listing, {
                    "ok": False, "code": "core_set_full",
                    "next_action": "shorten it to fit the set" if len(text) > cap else
                    "replace or remove an entry by id, then add"}))
            hold = action == "add" and not lands and used + len(text) > cap
            merged = await repo.place(match, MemoryWrite(
                content=text, kind=kind, scope=MemoryScope(kind="global"), core=member,
                sensitivity=_flagged(args)), actor) if lands else None
            if merged is not None:
                result = merged                               # MEM1: nothing added to the set (yet: a proposal)
                if member == "about_you" and merged.get("proposal_id"):
                    _tell_the_window(ctx, {"ok": True, **merged})
            elif action == "add":
                result = await repo.create(MemoryWrite(content=text, kind=kind, scope=MemoryScope(kind="global"),
                                                       core=member, sensitivity=_flagged(args)), actor,
                                           shows=lambda entry_id: _shows(repo, ctx, entry_id),
                                           known=lambda entry_id: _known(repo, ctx, entry_id),
                                           also=(match.id,) if match else (), wait=hold)
                if member == "about_you":
                    _tell_the_window(ctx, {"ok": True, **result})
            else:
                # An id the listing withholds answers exactly as an unknown one (review of #1059): the model may only
                # change what it may see.
                shown_ids = {row["id"] for row in listing["entries"]}
                target = next((row for row in current if row["id"] == args.get("id") and row["id"] in shown_ids), None)
                if target is None:
                    return await _listed(ctx, listing, {"ok": False, "code": "memory_note_not_in_set"})
                freed = len(target["text"]) if target["status"] == "active" else 0
                if action == "replace" and listing.get("used_chars", 0) - freed + len(text) > cap:
                    return await _listed(ctx, listing, _full(listing, {"ok": False, "code": "core_set_full"}))
                hold = action == "replace" and used - freed + len(text) > cap        # the room, as for an add
                entry = await repo.get(target["id"], owner_id=ctx.owner_id)
                revision = await repo.db.get(MemoryRevision, entry.current_revision_id)
                # Like remember's supersede: an earlier explicit save request never
                # covers a different text or leaving the set.
                edit = MemoryWrite(
                    content=text if action == "replace" else (revision.content or target["text"]),
                    kind=kind, scope=MemoryScope(kind="global"),
                    sensitivity=_flagged(args, entry.sensitivity if entry.sensitivity != "secret" else "unknown"),
                    use_policy=entry.use_policy if entry.use_policy != "never" else "local_only",
                    topic=(revision.structured_value or {}).get("topic"),
                    core=member if action == "replace" else None,
                )
                editor = replace(actor, explicit_save_ref=None, allow_global_save=False)
                # The version the listing read: a change by the user since then wins, and the model is told.
                result = await repo.revise(entry.id, target["version"], edit, editor, wait=hold,
                                           shows=lambda entry_id: _shows(repo, ctx, entry_id))
            out = _answer(result)
            # B7, as for `remember`: a landing on an existing entry this context may show is receipted by id
            # (review of #1058; only `remember` did).
            cite = bool(result.get("deduplicated") or result.get("merged")) and await _shows(repo, ctx, out["id"])
        _own_edits(ctx, repo.edits)
        if cite:            # after the write commits: the receipt's own session must not wait on this one's lock
            await pc.record_returned(ctx, [result])
        return out
    except MemoryError as exc:
        return _refused(exc)
    except ValidationError:
        return {"ok": False, "code": "invalid_memory_input"}
