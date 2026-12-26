"""MEM1 (v0.1.64, memory plan item A1): before a new memory entry is stored, is there one that says the same?
Duplicates (v0.1.66): or one it contradicts, across kinds for global entries, and for the user's own writes too.

`dedup_key` and fact_dedup catch the same words; the user's machine had the same meaning stored three times in
different words. So the nearest live entries of the same kind, scope and always-in-view set (at most NEAREST, by the
local relevance scorer) are asked about, one by one, with the judge's `memory.same` point: the same thing, the
candidate adding nothing (threshold 0.8, judgment.REGISTRY). The first "same" is the match; MemoryRepository.merge_into
then decides what the write may do to it (INB2: a write that would wait never refreshes an active entry).

What the judge is shown follows the rule for memory in any prompt (②Main's review of #559, H1): nothing when no memory
may be shown in this context (personal_context.may_show_memory), and only entries whose sensitivity and use that
context allows (personal_context.shown_to_model); a candidate the context could not show is not asked about either.
The judgments ledger keeps the entry's id (`ref=memory:<id>`) and digests, never either text (the point's
`redact`); deleting or forgetting the entry deletes those rows (MemoryRepository, JUDGE1's rule).

Not merged at all: the user's explicit request to remember something (its words are theirs, M1).

v0.1.66 (duplicates, plan :215): when `memory.same` says no, the same pair is asked `memory.contradicts`; a yes is a
Match with relation "contradicts", and MemoryRepository.place makes the newer write a proposal against the older entry
in "To sort" (the user picks one; nothing is replaced by itself). For a global entry the nearest are looked for in
every kind, since a preference and an experience note can say the same thing. The user's own write (POST
/memory/entries, `for_user_write`) is asked too: a match there is a proposal as well, never a merge.

v0.1.69: a tool's note, a new one and a change, is first held against what weighs more wherever that stands, in another
always-in-view set or, for a project, outside it: one memory.contradicts about the NEAREST such notes together, and only
where one shares a word with it. Where the judge gives no answer, a note that would weigh less than a near one of the user's comes back as "unanswered":
it is stored out of effect.
What is read in the user's own words is held against the nearest of every always-in-view set, and then the lighter ones
left, together. "The same" takes no note's
place: it asks whether the write adds nothing, so the stored one may say more. Only a contradiction does.
A note that the reading names is replaced without that search; `names_another` asks one question where the two share no word.

Cost: at most 2 x NEAREST judge calls per write (memory.same, then memory.contradicts when that says no), and that one
(about 100 tokens more, for its two more notes and the number asked for), each about 300 tokens in and 15 out on the
user's fast model slot, under `memory.same`'s daily cap, which both points share (judgment.MEMORY_SAME_DAILY_CAP).
They run on unattended writes too (after-turn facts, background jobs): a contradiction there only makes a proposal;
those stop asking at UNATTENDED_CAP_SHARE of the cap, so the rest stays for the user's own form writes. A form write's
calls together get USER_WRITE_BUDGET_S (8 s, the longest the editor waits), and none at all when the judge is a cloud
model and the write is local only. No answer (judging off, the cap, a timeout, no model) is no match, never a match on
a guess: the write is stored as it is today.
"""
from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import and_, func, or_, select, true

logger = logging.getLogger(__name__)

NEAREST = 3
SCAN_LIMIT = 200
USER_WRITE_BUDGET_S = 8           # the user waits on the form: past this (all its judge calls), it is stored as is
# Unattended writes (after-turn facts, tools, jobs) stop asking once this share of the daily cap is spent, so the rest
# stays for the user's own form writes (#1058 review: unattended writes could spend the whole cap first).
UNATTENDED_CAP_SHARE = 0.8
# Every "about you" entry is about the user: those words are no evidence that two entries say the same thing.
_ABOUT_EVERYONE = frozenset({"user", "users", "用户"})  # lang-check: allow (Chinese input to match)


@dataclass(frozen=True)
class Match:
    id: str
    version: int
    relation: str = "same"        # "same" | "contradicts" | "unanswered"


async def may_ask(content: str, *, ctx, sensitive: bool) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """The (sensitivities, use policies) of the entries the judge may be shown beside `content`; None when it may not be
    asked about it at all (`same_meaning` says when)."""
    from arslan.companion.content_policy import contains_credential
    from arslan.companion.memory import sensitive_words
    from server.db import session as db_session
    from server.services import personal_context as pc
    from server.services.llm_factory import memory_models_are_local
    if not pc.may_show_memory(ctx) or contains_credential(content):
        return None
    sensitivities, uses = pc.shown_to_model(ctx)
    if (sensitive or sensitive_words(content)) and "sensitive" not in sensitivities:
        return None
    async with db_session.AsyncSessionLocal() as db:
        judge_local = await memory_models_are_local(db)
    # #1071 design note, I4: an entry's words never go to a model that entry couldn't be shown to, the judge
    # included. The write's own words come from this conversation: a local one's never go to a judge that may be
    # cloud. Each candidate must be one the conversation's model and the judge's could both be shown.
    if ctx.model_is_local and not judge_local:
        return None
    judge_sensitivities, judge_uses = pc.shown_to_model(dataclasses.replace(ctx, model_is_local=judge_local))
    return (tuple(value for value in sensitivities if value in judge_sensitivities),
            tuple(value for value in uses if value in judge_uses))


async def _spent(db) -> bool:
    """Whether unattended writes have used up their share of the daily cap."""
    from server.services import judgment
    point = judgment.REGISTRY["memory.same"]
    return await judgment._tokens_today(db, point.budget) >= UNATTENDED_CAP_SHARE * point.daily_cap


async def names_another(content: str, said: str, note, *, ctx, sensitive: bool) -> bool:
    """Whether the note a reading names as the one these new words replace (a Match) is another one. Asked only where it
    shares no word with them, nor with what the user `said` for it: one memory.changes, and only a no counts. Without
    an answer the reading's word holds."""
    from arslan.companion import memory_relevance
    from server.db import session as db_session
    from server.db.models import MemoryEntry, MemoryRevision
    from server.services import judgment
    if (shown := await may_ask(f"{content}\n{said}", ctx=ctx, sensitive=sensitive)) is None:
        return False
    async with db_session.AsyncSessionLocal() as db:
        text = await db.scalar(select(MemoryRevision.content).join(
            MemoryEntry, MemoryEntry.current_revision_id == MemoryRevision.id).where(
            MemoryEntry.id == note.id, MemoryEntry.version == note.version, MemoryEntry.status == "active",
            MemoryEntry.sensitivity.in_(shown[0]), MemoryEntry.use_policy.in_(shown[1])))
        if not text or memory_relevance.terms(text) & memory_relevance.terms(f"{content}\n{said}") - _ABOUT_EVERYONE or (
                await _spent(db)):
            return False
    verdict = await judgment.judge("memory.changes", {"said": said or content, "candidate": content, "existing": text},
                                   ref=f"memory:{note.id}", conversation_id=ctx.conversation_id)
    return verdict is not None and not verdict.answer


async def same_meaning(content: str, *, ctx, kind: str, scope, core: str | None, sensitive: bool,
                       contradictions: bool = True, unattended: bool = True, weighs: int | None = None,
                       noticed: bool = False, edits: str | None = None, same: bool = True) -> Match | None:
    """The live entry (active and confirmed, waiting, or paused; within its valid, expiry and review dates; of a
    sensitivity and use this context allows) that says the same as `content` or, with `contradictions`, that it
    contradicts; or None. The dates and the confirmation are the memory block's own (`_eligible_statement`): before,
    an expired or not-yet-valid entry could match, and the model was handed its id (review of #1058).
    Never asked about: a credential (screened here, before any judge call; decide_write refuses it later anyway); in a
    conversation with a local model, anything when the judge may be a cloud model (`memory_models_are_local`, which
    fails closed): the judge runs on the router slot, not the conversation's model, so local-only words would leave
    the machine (review of #1058); or, for an `unattended` write, anything once UNATTENDED_CAP_SHARE of the daily cap
    is spent. `weighs`: how much a tool's note weighs (`memory_repository.level`). Whether it contradicts
    one that weighs more, in any set and, above a project, among the global ones, is asked first, so that no lighter one
    hides it; "unanswered" where nothing could be asked. Those that weigh the same are then looked for in the other sets
    too. `edits`: the note it is the new text of; only the heavier ones are asked about then. `same`: whether one that
    says the same matters: never to what the user asked for in these very words (`merge_into`), nor after
    `names_another`, so that both together ask at most five. `noticed`: read in the
    user's own words, which settle what every set says, so the nearest of any set are asked about, then the lighter ones
    left, and one that says the same ends the search only when none contradicts."""
    from datetime import datetime

    from arslan.companion import memory_relevance
    from server.db import session as db_session
    from server.db.models import MemoryEntry, MemoryRevision
    from server.services import judgment
    from server.services import personal_context as pc
    from server.services.memory_repository import ARSLAN, OUTSIDE, OWNER, MemoryRepository, level
    wanted = memory_relevance.terms(content) - _ABOUT_EVERYONE
    if not wanted:
        return None
    shown = await may_ask(content, ctx=ctx, sensitive=sensitive)
    if shown is None and (weighs is None or sensitive or not pc.may_show_memory(ctx)):
        return None
    sensitivities, uses = shown or pc.shown_to_model(ctx)
    together = [origin for origin in (OWNER, ARSLAN, *OUTSIDE) if (
        level(origin) > weighs if weighs is not None else noticed and level(origin) < level(OWNER))]
    async with db_session.AsyncSessionLocal() as db:
        now = datetime.utcnow()
        here = and_(MemoryEntry.scope_kind == scope.kind,
                    MemoryEntry.scope_id.is_(None) if scope.id is None else MemoryEntry.scope_id == scope.id)
        live = select(MemoryEntry.id, MemoryEntry.version, MemoryRevision.content, MemoryRevision.structured_value,
                      MemoryRevision.origin, MemoryEntry.status, MemoryRevision.entry_id).join(
            MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).where(
            MemoryEntry.owner_id == ctx.owner_id, MemoryEntry.id != (edits or ""),
            # Waiting and paused entries stay matchable on purpose: a repeat joins the waiting proposal, and a
            # rewording of what the user turned off stays off (MEM1). An active one must be confirmed, as the memory
            # block requires (`personal_context._eligible_statement`).
            or_(MemoryEntry.status.in_(("proposed", "paused")),
                and_(MemoryEntry.status == "active", MemoryEntry.confirmed_at.is_not(None))),
            MemoryEntry.superseded_by.is_(None), MemoryRevision.content.is_not(None),
            MemoryEntry.sensitivity.in_(sensitivities), MemoryEntry.use_policy.in_(uses),
            # Within its valid, expiry and review dates, as the memory block requires (review of #1058): a write merged
            # into one outside them never shows, and the model was handed its id.
            or_(MemoryEntry.valid_from.is_(None), MemoryEntry.valid_from <= now),
            or_(MemoryEntry.expires_at.is_(None), MemoryEntry.expires_at > now),
            or_(MemoryEntry.review_at.is_(None), MemoryEntry.review_at > now),
        ).order_by(MemoryEntry.updated_at.desc()).limit(SCAN_LIMIT)
        rows = (await db.execute(live.where(here, true() if scope.kind == "global" else MemoryEntry.kind == kind))).all()
        others = (await db.execute(live.where(
            # One in a set may weigh as the user's though Arslan wrote it: `weight` says.
            MemoryEntry.status == "active", or_(func.coalesce(MemoryRevision.origin, OWNER).in_(together),
                                                MemoryRevision.structured_value["core"].as_string().is_not(None)),
            or_(here, MemoryEntry.scope_kind == "global") if weighs is not None else here))).all() if together else []
        weight = {row.id: await MemoryRepository(db).weight(row, asked=False) for row in (*rows, *others)}
        spent = unattended and await _spent(db)

    def near(found, by_whose: bool = True) -> list:
        """The NEAREST that share a word with it: the heaviest first, then the most words."""
        scored = [(len(wanted & memory_relevance.terms(row.content or "")), row) for row in found]
        return [row for shared, row in sorted(scored, key=lambda one: (
            -weight[one[1].id] if by_whose else 0, -one[0])) if shared][:NEAREST]

    async def ask(relation: str, existing, entry_id: str):
        name = f"memory.{relation}"
        verdict = await judgment.judge(name, {"candidate": content, "existing": existing}, ref=f"memory:{entry_id}",
                                       conversation_id=ctx.conversation_id)
        return verdict, verdict is not None and verdict.yes(judgment.REGISTRY[name].threshold)

    async def one_of(found: list) -> tuple[bool, Match | None]:
        """One question about all of these: whether it was answered, and the one that is contradicted."""
        verdict, yes = await ask("contradicts", [row.content for row in found], found[0].id)
        row = found[verdict.which - 1 if yes and 1 <= verdict.which <= len(found) else 0]
        return verdict is not None, Match(row.id, row.version, "contradicts") if yes else None
    heavier = near(row for row in others if weight[row.id] > weighs) if weighs is not None else []
    unanswered = next((Match(row.id, row.version, "unanswered") for row in heavier if weight[row.id] == level(OWNER)), None)
    if shown is None or spent:
        return unanswered
    if heavier:
        answered, match = await one_of(heavier)
        if match is not None or not answered:
            return match or unanswered
    if edits is not None:
        return None
    found, settled = None, {row.id for row in heavier}
    nearest = near((row for row in rows if noticed or (row.structured_value or {}).get("core") == core or (
        weighs is not None and row.status == "active" and weight[row.id] == weighs)), by_whose=noticed)
    for row in nearest:
        its_set = same and (noticed or (row.structured_value or {}).get("core") == core)
        for relation in (*(("same",) if its_set else ()), *(("contradicts",) if contradictions and row.id not in settled else ())):
            verdict, yes = await ask(relation, row.content, row.id)
            if verdict is None:
                return found                              # no match on a guess
            if yes:
                if relation == "contradicts" or not noticed:
                    return Match(row.id, row.version, relation)
                found = found or Match(row.id, row.version, relation)
                break
    if noticed and (lighter := near(row for row in others if weight[row.id] < level(OWNER) and row not in nearest)):
        found = (await one_of(lighter))[1] or found
    return found


async def for_user_write(write) -> Match | None:
    """The user's own write from Memory's form: the same question, in a context built as a conversation's would be
    (the memory models' locality and "Remember me and use it in conversations"; sensitive entries are never shown).
    Not asked at all when the judge is a cloud model and the write is not cloud-allowed: the form's default is local
    only, and its words must not leave the machine to be compared (#1058 review). All its judge calls together get
    USER_WRITE_BUDGET_S; past that, or on any error, the write is stored as it is."""
    from arslan.aio import within
    from server.db import session as db_session
    from server.services import personal_context as pc
    from server.services import settings_service
    from server.services.llm_factory import memory_models_are_local
    try:
        async with db_session.AsyncSessionLocal() as db:
            local = await memory_models_are_local(db)
            remember = await settings_service.memory_in_conversations(db)
        if not local and write.use_policy != "cloud_allowed":
            return None
        identity = str(uuid4())
        ctx = pc.TaskMemoryContext(task_id=f"form-{identity}", run_id=f"form-{identity}", model_is_local=local,
                                   cloud_memory_default=remember)
        return await within(same_meaning(write.content, ctx=ctx, kind=write.kind, scope=write.scope, core=write.core,
                                         sensitive=write.sensitivity != "normal", unattended=False),
                            USER_WRITE_BUDGET_S)
    except Exception:  # noqa: BLE001 — a check that fails (timeout, read, judge) never stops the user's own save
        logger.info("memory_merge: the form write's check was skipped", exc_info=True)
        return None
