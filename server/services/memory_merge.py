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

Cost: at most 2 x NEAREST judge calls per write (memory.same, then memory.contradicts when that says no), each about
300 tokens in and 15 out on the user's fast model slot, under `memory.same`'s daily cap, which both points share
(judgment.MEMORY_SAME_DAILY_CAP). They run on unattended writes too (after-turn facts, background jobs): a contradiction
there only makes a proposal; those stop asking at UNATTENDED_CAP_SHARE of the cap, so the rest stays for the user's own
form writes. A form write's calls together get USER_WRITE_BUDGET_S (8 s, the longest the editor waits), and none at
all when the judge is a cloud model and the write is local only. No answer (judging off, the cap, a timeout, no model) is no match, never a match on a
guess: the write is stored as it is today.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select, true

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
    relation: str = "same"        # "same" | "contradicts"


async def same_meaning(content: str, *, ctx, kind: str, scope, core: str | None, sensitive: bool,
                       contradictions: bool = True, unattended: bool = True) -> Match | None:
    """The live entry (active, proposed or paused, and not past its review date) that says the same as `content` or,
    with `contradictions`, that it contradicts; or None. Never asked about: a credential (screened here, before any
    judge call; decide_write refuses it later anyway), or, for an `unattended` write, anything once
    UNATTENDED_CAP_SHARE of the daily cap is spent."""
    from datetime import datetime

    from sqlalchemy import or_

    from arslan.companion import memory_relevance
    from arslan.companion.content_policy import contains_credential
    from arslan.companion.memory import sensitive_words
    from server.db import session as db_session
    from server.db.models import MemoryEntry, MemoryRevision
    from server.services import judgment
    from server.services import personal_context as pc
    if not pc.may_show_memory(ctx) or ctx.explicit_save_ref is not None or contains_credential(content):
        return None
    sensitivities, uses = pc.shown_to_model(ctx)
    if (sensitive or sensitive_words(content)) and "sensitive" not in sensitivities:
        return None
    wanted = memory_relevance.terms(content) - _ABOUT_EVERYONE
    if not wanted:
        return None
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(MemoryEntry.id, MemoryEntry.version, MemoryRevision.content,
                                        MemoryRevision.structured_value).join(
            MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).where(
            MemoryEntry.owner_id == ctx.owner_id, MemoryEntry.scope_kind == scope.kind,
            true() if scope.kind == "global" else MemoryEntry.kind == kind,
            MemoryEntry.scope_id.is_(None) if scope.id is None else MemoryEntry.scope_id == scope.id,
            MemoryEntry.status.in_(("active", "proposed", "paused")), MemoryEntry.superseded_by.is_(None),
            MemoryEntry.sensitivity.in_(sensitivities), MemoryEntry.use_policy.in_(uses),
            # One past its review date is out of the context (personal_context): a write merged into it never shows.
            or_(MemoryEntry.review_at.is_(None), MemoryEntry.review_at > datetime.utcnow()),
        ).order_by(MemoryEntry.updated_at.desc()).limit(SCAN_LIMIT))).all()
        point = judgment.REGISTRY["memory.same"]
        if unattended and await judgment._tokens_today(db, point.budget) >= UNATTENDED_CAP_SHARE * point.daily_cap:
            return None
    scored = [(len(wanted & memory_relevance.terms(text or "")), entry_id, version, text)
              for entry_id, version, text, structured in rows if (structured or {}).get("core") == core]
    nearest = sorted((row for row in scored if row[0] > 0), key=lambda row: -row[0])[:NEAREST]
    questions = ("same", "contradicts") if contradictions else ("same",)
    for _, entry_id, version, text in nearest:
        for relation in questions:
            name = f"memory.{relation}"
            verdict = await judgment.judge(name, {"candidate": content, "existing": text},
                                           ref=f"memory:{entry_id}", conversation_id=ctx.conversation_id)
            if verdict is None:
                return None                               # no answer: no match on a guess
            if verdict.yes(judgment.REGISTRY[name].threshold):
                return Match(entry_id, version, relation)
    return None


async def for_user_write(write) -> Match | None:
    """The user's own write from Memory's form: the same question, in a context built as a conversation's would be
    (the memory models' locality and "Remember me and use it in conversations"; sensitive entries are never shown).
    Not asked at all when the judge is a cloud model and the write is not cloud-allowed: the form's default is local
    only, and its words must not leave the machine to be compared (#1058 review). All its judge calls together get
    USER_WRITE_BUDGET_S; past that, or on any error, the write is stored as it is."""
    from server.db import session as db_session
    from server.services import personal_context as pc
    from server.services import settings_service
    from server.services.llm_factory import memory_models_are_local
    from arslan.aio import within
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
