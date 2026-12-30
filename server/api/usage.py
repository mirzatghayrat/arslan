"""S3-M3 cost visibility: the usage items behind every cost figure, and their price (visibility only, no budgets).

Two sources: spawn runs keep their usage on the Run row (kind='live' as scope "spawn" and kind='scheduled' as scope
"scheduled"; scheduled fires burn real tokens in real conversations, so they count everywhere; kind='replay' only
behind include_replay), every other LLM call site writes usage_ledger rows.

Honesty rule (item_usd): an item is priced ONLY when its tokens are real (not estimated) AND the model has a known
price; otherwise it contributes tokens but usd stays None.
"""
from __future__ import annotations

from collections.abc import Collection
from datetime import datetime

from sqlalchemy import select

from arslan.llm import prices
from server.db import session as db_session
from server.db.models import Run, UsageLedger


def item_usd(model: str | None, tokens_in: int | None, tokens_out: int | None,
             estimated: bool, provider: str | None = None, *, stored: float | None = None,
             priced: bool | None = None) -> float | None:
    """USD for one run/ledger item, or None when it can't be known honestly.
    Estimated tokens are NEVER priced — even for a known-price model, and even when
    the sticky-estimated bucket left real-looking token fields behind. provider
    gates the local $0 table (review I1: hosted deepseek-r1 is paid, not free).
    #1299: `stored` is the row's own price by cache tier (`Run.usd`, `UsageLedger.usd`, migration 0107). A row
    written with it (`priced`) is that price, or unknown when it is None: never the token formula, which for
    Anthropic leaves out cache reads and writes. Only a row from before (priced NULL) is priced from its tokens."""
    if estimated:
        return None
    if priced or stored is not None:
        return stored
    return prices.usd(model, tokens_in, tokens_out, provider=provider)


class UsageItem(tuple):
    """#1299: one usage item, (scope, provider, model, tokens_in, tokens_out, estimated, tokens_total, ts) as before,
    carrying its stored price (`usd`, `priced`) beside the tuple so every reader's unpacking stays as it is."""
    usd: float | None = None
    priced: bool | None = None

    def __new__(cls, fields, usd: float | None = None, priced: bool | None = None):
        item = super().__new__(cls, fields)
        item.usd, item.priced = usd, priced
        return item


def item_cost(item) -> float | None:
    """#1299: `item_usd` for one usage item, its stored price first."""
    _scope, provider, model, tin, tout, est, _total, _ts = item
    return item_usd(model, tin, tout, est, provider, stored=getattr(item, "usd", None),
                    priced=getattr(item, "priced", None))


# Run.kind → usage scope. live and scheduled are ALWAYS included (Task-2 review I2:
# scheduled fires target real/dedicated conversations users open — unlike synthetic
# replay cids — so they count in BOTH the summary and the per-conversation view);
# replay stays behind the include_replay gate.
_KIND_SCOPES = {"live": "spawn", "host": "answer", "scheduled": "scheduled", "replay": "replay"}


async def fetch_usage_items(
    *, conversation_id: str | None = None, since: datetime | None = None,
    include_replay: bool = False, run_ids: Collection[int] | None = None,
) -> list[tuple]:
    """Runs (kind mapped per _KIND_SCOPES) + ledger rows, normalized to
    (scope, provider, model, tokens_in, tokens_out, estimated, tokens_total, ts).
    `run_ids`: only those runs and the ledger rows tied to them (IPB: one task's cost)."""
    # kind='replay' → scope "replay" only on the fleet-wide card (evolution arms are
    # the single largest burner — omitting them would break the card's own "never
    # pretends full coverage" contract). Replay rows carry synthetic conversation
    # ids ("evolution-replay"), so per-conversation queries never see them.
    kinds = ("live", "host", "scheduled", "replay") if include_replay else ("live", "host", "scheduled")
    run_q = select(Run.kind, Run.provider, Run.model, Run.tokens_in, Run.tokens_out,
                   Run.tokens_estimated, Run.task_tokens, Run.created_at, Run.usd, Run.priced
                   ).where(Run.kind.in_(kinds))
    led_q = select(UsageLedger.scope, UsageLedger.provider, UsageLedger.model,
                   UsageLedger.tokens_in, UsageLedger.tokens_out,
                   UsageLedger.tokens_estimated, UsageLedger.tokens_total, UsageLedger.ts, UsageLedger.usd,
                   UsageLedger.priced)
    if conversation_id is not None:
        run_q = run_q.where(Run.conversation_id == conversation_id)
        led_q = led_q.where(UsageLedger.conversation_id == conversation_id)
    if run_ids is not None:
        run_q = run_q.where(Run.id.in_(list(run_ids)))
        led_q = led_q.where(UsageLedger.run_id.in_(list(run_ids)))
    if since is not None:
        run_q = run_q.where(Run.created_at >= since)
        led_q = led_q.where(UsageLedger.ts >= since)
    async with db_session.AsyncSessionLocal() as db:
        runs = (await db.execute(run_q)).all()
        ledger = (await db.execute(led_q)).all()
    items = [UsageItem((_KIND_SCOPES.get(kind, kind),
                        provider, model, tin, tout, bool(est), task_tokens or 0, ts), usd, priced)
             for (kind, provider, model, tin, tout, est, task_tokens, ts, usd, priced) in runs]
    items += [UsageItem((scope, provider, model, tin, tout, bool(est), total or 0, ts), usd, priced)
              for (scope, provider, model, tin, tout, est, total, ts, usd, priced) in ledger]
    return items
