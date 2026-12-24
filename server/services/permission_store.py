"""Where Arslan's permissions are kept (0.1.61 §A5, §A8).

Standing answers ("Always", `PermissionRule`), answers for one task or one conversation
(`PermissionGrant`), and the ledger of every decision that crossed a boundary
(`ApprovalEvent`). Plain storage: what a request means and when to ask is `permissions`'
business. Nothing here commits — the caller owns the transaction.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from server.db.companion_models import ConversationContext
from server.db.models import ApprovalEvent, PermissionGrant, PermissionRule

#: Ledger rows are kept this long (spec §A8).
LEDGER_DAYS = 90
#: The ledger rows of what could not be asked, as (decided_by, decision): the Inbox lists them, an
#: away one with "Always allow" for next time (§A4, `refused_groups`), a scheduled run's never (S1).
#: - ("policy", "deny"): refused because the run had nobody to ask (a scheduled run);
#: - ("away", "expired"): a card that never opened because the person is away — an earlier card
#:   of the same job or chat turn went unanswered (0.1.61, F3). An expiry, never a denial: a
#:   count of the user's "no" (decided_by "user", decision "deny") never includes it, and a card
#:   that was shown and ran out ("expired", "expired") is not one of these.
NOT_ASKED = (("policy", "deny"), ("away", "expired"))
#: What Progress lists: those, and (INB8) a card nobody answered in time, or a hushed card would just vanish. It's listed and
#: nothing more: it records no "Always" set, and `could_not_ask` keeps "Always allow" to NOT_ASKED.
LISTED = (*NOT_ASKED, ("expired", "expired"))
#: How a card ends that was decided: by an answer, a rule, the mode, or nobody in time. Every reader keeps to these
#: (`settled`): a card's row is there from its opening on (`permissions._card_row`), "open", and "stopped" when its turn
#: or the server ended first, which is no answer and no expiry.
SETTLED = ("allow", "deny", "expired")
#: A task grant's turn or job never comes back; its row is pruned after this.
TASK_GRANT_HOURS = 24
#: Pruning runs at most once an hour, on a write.
_PRUNE_EVERY_S = 3600
_last_prune = {"at": 0.0}


async def find_rule(db, kind: str, target: str) -> PermissionRule | None:
    return (await db.execute(select(PermissionRule).where(
        PermissionRule.kind == kind, PermissionRule.target == target))).scalar_one_or_none()


async def add_rule(db, kind: str, target: str, *, label: str = "",
                   created_from: str = "", conversation_id: str | None = None) -> PermissionRule:
    """The rule for (kind, target), added if it is not there yet. Another session adding the
    same one at the same moment is fine: whichever insert comes second does nothing, and both
    get the one row. (An insert, even one that does nothing, holds SQLite's write lock until
    the caller commits, so nobody can delete the row before it is read back.)"""
    await db.execute(sqlite_insert(PermissionRule).values(
        kind=kind, target=target, label=label[:500], created_from=created_from[:80],
        created_at=datetime.utcnow(), use_count=0, conversation_id=(conversation_id or None),
    ).on_conflict_do_nothing(index_elements=["kind", "target"]))
    return await find_rule(db, kind, target)


async def touch_rule(db, row: PermissionRule) -> None:
    row.last_used_at = datetime.utcnow()
    row.use_count = (row.use_count or 0) + 1


async def list_rules(db, kind: str | None = None) -> list[PermissionRule]:
    query = select(PermissionRule).order_by(PermissionRule.created_at.desc(), PermissionRule.id.desc())
    if kind is not None:
        query = query.where(PermissionRule.kind == kind)
    return list((await db.execute(query)).scalars().all())


async def delete_rule(db, rule_id: int) -> bool:
    row = await db.get(PermissionRule, rule_id)
    if row is None:
        return False
    await db.delete(row)
    return True


async def delete_rule_by(db, kind: str, target: str) -> bool:
    row = await find_rule(db, kind, target)
    if row is None:
        return False
    await db.delete(row)
    return True


#: v0.1.66-beta.4 (the user's decision D2): kinds whose stored grants are never read again, by `find_grant` or
#: `list_conversation_grants`, whatever `permissions` says of the kind now or later. "outside": the conversation grants
#: to run every command outside the sandbox, which D2 ended. They stay in the database (no data is deleted without the
#: user's yes) and stay dead even if a later version lets "outside" be answered for a conversation again
#: (`permissions._ONCE_ONLY`): such a version stores its grants under a new kind name. Tests of the old path (`by_grant`)
#: lift this with the rest (tests/server/pre_d2.py); that path is removed in 0.1.67 with the follow-up PR.
RETIRED_KINDS: frozenset[str] = frozenset({"outside"})


async def find_grant(db, conversation_id: str | None, task_id: str | None, kind: str,
                     target: str) -> PermissionGrant | None:
    """A conversation grant (task_id "") or a grant for exactly this task; none of a RETIRED_KINDS kind."""
    if not conversation_id or kind in RETIRED_KINDS:
        return None
    tasks = [""] + ([task_id] if task_id else [])
    return (await db.execute(select(PermissionGrant).where(
        PermissionGrant.conversation_id == conversation_id,
        PermissionGrant.task_id.in_(tasks),
        PermissionGrant.kind == kind,
        PermissionGrant.target == target).limit(1))).scalar_one_or_none()


async def add_grant(db, conversation_id: str, task_id: str, kind: str, target: str, *,
                    call_id: str = "") -> PermissionGrant:
    await _prune(db)
    task_id = task_id or ""
    await db.execute(sqlite_insert(PermissionGrant).values(
        conversation_id=conversation_id, task_id=task_id, kind=kind, target=target,
        call_id=call_id[:64], created_at=datetime.utcnow(),
    ).on_conflict_do_nothing(
        index_elements=["conversation_id", "task_id", "kind", "target"]))
    # Exactly this key, not find_grant's "this task or the whole conversation".
    return (await db.execute(select(PermissionGrant).where(
        PermissionGrant.conversation_id == conversation_id, PermissionGrant.task_id == task_id,
        PermissionGrant.kind == kind, PermissionGrant.target == target))).scalar_one()


async def list_conversation_grants(db, kind: str | None = None) -> list[PermissionGrant]:
    """Every "in this conversation" grant (task_id ""), newest first, but a RETIRED_KINDS one; of one kind when `kind`
    is given.
    A task's grants end with it, so they are not listed."""
    query = select(PermissionGrant).where(PermissionGrant.task_id == "")
    if RETIRED_KINDS:
        query = query.where(PermissionGrant.kind.not_in(RETIRED_KINDS))
    if kind is not None:
        query = query.where(PermissionGrant.kind == kind)
    return list((await db.execute(query.order_by(PermissionGrant.id.desc()))).scalars().all())


async def delete_conversation_grant(db, grant_id: int) -> bool:
    """Take back one "in this conversation" grant. A task's grant is not one: it ends with its task."""
    result = await db.execute(delete(PermissionGrant).where(
        PermissionGrant.id == grant_id, PermissionGrant.task_id == ""))
    return bool(result.rowcount)


async def delete_mcp_grants(db, server_id: int) -> None:
    """Every yes given for an MCP server, in every conversation: for one tool (`discovery.mcp_tool_key`) and for all its
    destructive ones (`mcp_server_key`). They go with the server, since the next one added may get its number
    (mcp_servers.id has no AUTOINCREMENT) and a tool of the same name."""
    await db.execute(delete(PermissionGrant).where(
        PermissionGrant.kind.in_(("mcp_tool", "destructive")),
        or_(*(PermissionGrant.target.startswith(prefix, autoescape=True)
              for prefix in (f"mcp_{server_id}__", f"mcp_server:{server_id}:")))))


async def delete_task_grants(db, task_id: str) -> int:
    """Every grant for this one task (a turn or a job). A conversation grant (task_id "") is never
    one of them, so an empty id deletes nothing."""
    if not task_id:
        return 0
    result = await db.execute(delete(PermissionGrant).where(PermissionGrant.task_id == task_id))
    return result.rowcount or 0


async def delete_every_task_grant(db) -> int:
    """Every "for this task" grant, of every task (task_id not ""): what boot drops, since no turn
    or job survives a restart. The conversation grants stay."""
    result = await db.execute(delete(PermissionGrant).where(PermissionGrant.task_id != ""))
    return result.rowcount or 0


async def record(db, **fields) -> ApprovalEvent:
    """One row, in the caller's transaction. A deleted conversation's rows went with it, and one written later goes at once:
    the tombstone is read after the insert, which holds SQLite's write lock, so either it is there or the delete finds
    this row."""
    await _prune(db)
    row = ApprovalEvent(created_at=datetime.utcnow(), **fields)
    db.add(row)
    await db.flush()
    await db.execute(delete(ApprovalEvent).where(ApprovalEvent.id == row.id, ApprovalEvent.conversation_id.in_(_deleted()))
                     .execution_options(synchronize_session=False))
    return row


def _deleted():
    """The conversations that were deleted, by their tombstones."""
    from server.services import sub_sessions
    return select(ConversationContext.id).where(ConversationContext.kind == sub_sessions.DELETED)


def settled():
    return ApprovalEvent.decision.in_(SETTLED)


async def end_card(db, row_id: int, **fields) -> bool:
    """The answer, the expiry or the stop of a card, on the row its opening wrote; False when that row is not open any
    more, so whichever end comes first is the one it keeps."""
    return bool((await db.execute(update(ApprovalEvent).where(
        ApprovalEvent.id == row_id, ApprovalEvent.decision == "open").values(**fields))).rowcount)


async def close_open_cards(db) -> None:
    """At a start: the cards still open when the last run ended. Nobody saw when: no `wait_ms`, and `created_at` stays
    the opening."""
    await db.execute(update(ApprovalEvent).where(ApprovalEvent.decision == "open").values(
        decision="stopped", decided_by="server_stopped"))


#: What an erased row holds in place of its texts (`erase_texts`, and `permissions` for a run erased while it goes). `target`
#: too: it can be a command, a folder or a site.
NO_TEXTS = {"target": "", "detail": "", "extra": None, "reviewer": None}
#: A row that still has its texts. The lists of what could not be asked leave an erased one out: it has nothing to show,
#: and nothing "Always allow" or "In this conversation" could store.
HAS_TEXTS = or_(ApprovalEvent.target != "", ApprovalEvent.detail != "")


async def erase_texts(db, where) -> None:
    """The user's erase, or the retention sweep (run_redact): what these rows say about a step goes, and what was decided
    stays (kind, answer, scope, who, when). No standing answer is lost: rules and grants are rows of their own. The names
    of the apps a grant that still stands was given for stay, since Settings names it by them (`_app_names` in
    server/api/permissions.py)."""
    named = (await db.execute(select(ApprovalEvent.id, ApprovalEvent.extra).where(
        where, ApprovalEvent.grant_id.in_(select(PermissionGrant.id).where(
            PermissionGrant.kind == "app", PermissionGrant.task_id == ""))))).all()
    await db.execute(update(ApprovalEvent).where(where).values(**NO_TEXTS))
    for row_id, extra in named:
        names = [{key: item[key] for key in ("app", "bundle_id")} for item in app_items(extra)]
        if names:
            await db.execute(update(ApprovalEvent).where(ApprovalEvent.id == row_id).values(extra={"items": names}))


def app_items(extra) -> list[dict]:
    """The apps a row's `extra` names, a many-app card's items included."""
    items = [extra, *(extra.get("items") or [])] if isinstance(extra, dict) else []
    return [item for item in items if isinstance(item, dict) and isinstance(item.get("bundle_id"), str)
            and isinstance(item.get("app"), str)]


async def recent(db, *, limit: int = 200) -> list[ApprovalEvent]:
    return list((await db.execute(select(ApprovalEvent).where(settled()).order_by(
        ApprovalEvent.created_at.desc(), ApprovalEvent.id.desc()).limit(limit))).scalars().all())


async def refused_by_user(db, conversation_id: str | None, kind: str) -> set[str]:
    """The targets of `kind` the user answered no to in this conversation (a card for several holds them in one row)."""
    rows = await db.execute(select(ApprovalEvent.target).where(
        ApprovalEvent.conversation_id == conversation_id, ApprovalEvent.kind == kind,
        ApprovalEvent.decided_by == "user", ApprovalEvent.decision == "deny"))
    return {target for joined in rows.scalars() for target in joined.split("\x1e")}


def could_not_ask(row: ApprovalEvent) -> bool:
    """Whether this ledger row is one of `NOT_ASKED`: what the Inbox lists, and the only kind of
    row "Always allow" may be given for."""
    return (row.decided_by, row.decision) in NOT_ASKED


def _listed():
    return or_(*(and_(ApprovalEvent.decided_by == decided_by, ApprovalEvent.decision == decision)
                 for decided_by, decision in LISTED))


async def refused_groups(db, since: datetime, *, limit: int = 500, conversation_id: str | None = None
                         ) -> list[tuple[ApprovalEvent, int, datetime]]:
    """Boundaries that could not be asked (`NOT_ASKED`) since `since`: a run with nobody to ask (a
    scheduled run), or a card that never opened while the person was away. One entry per (kind,
    target, who refused it): its latest row, how many times it was refused, and when first — newest
    first, at most `limit` groups. The Inbox offers "Always allow" for next time over an away entry
    (spec §A4); never over a scheduled run's, which no "Always" answers (S1, ⓪Plan's review: grouped
    together, an away row's set would have been offered over both).

    `conversation_id` (INB3): only that conversation's rows, picked before grouping. Grouped first, two
    conversations that refused the same thing would make one group whose latest row names one of them.

    A row whose texts were erased is in none (`HAS_TEXTS`)."""
    where = [_listed(), HAS_TEXTS, ApprovalEvent.created_at >= since]
    if conversation_id is not None:
        where.append(ApprovalEvent.conversation_id == conversation_id)
    # The latest by its end, not its id: a card's id is from its opening.
    newest = (ApprovalEvent.created_at.desc(), ApprovalEvent.id.desc())
    group = (ApprovalEvent.kind, ApprovalEvent.target, ApprovalEvent.decided_by)
    ranked = select(ApprovalEvent.id, func.count().over(partition_by=group).label("times"),
                    func.min(ApprovalEvent.created_at).over(partition_by=group).label("first"),
                    func.row_number().over(partition_by=group, order_by=newest).label("place")).where(*where).subquery()
    return [tuple(found) for found in await db.execute(
        select(ApprovalEvent, ranked.c.times, ranked.c.first).join(ranked, ranked.c.id == ApprovalEvent.id)
        .where(ranked.c.place == 1).order_by(*newest).limit(limit))]


async def _prune(db) -> None:
    now = time.monotonic()
    if _last_prune["at"] and now - _last_prune["at"] < _PRUNE_EVERY_S:
        return
    _last_prune["at"] = now
    cutoff = datetime.utcnow()
    await db.execute(delete(ApprovalEvent).where(
        ApprovalEvent.created_at < cutoff - timedelta(days=LEDGER_DAYS)))
    await db.execute(delete(PermissionGrant).where(
        PermissionGrant.task_id != "",
        PermissionGrant.created_at < cutoff - timedelta(hours=TASK_GRANT_HOURS)))
    # Given after its conversation was deleted: nothing asks for it, and no list shows it.
    await db.execute(delete(PermissionGrant).where(PermissionGrant.conversation_id.in_(_deleted())))


def _reset_for_tests() -> None:
    _last_prune["at"] = 0.0
