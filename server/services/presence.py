"""When the user sent a message (v0.1.64, INB2)."""
from __future__ import annotations

from datetime import datetime, timezone


def _sent_at(frame: dict) -> datetime | None:
    try:
        sent = datetime.fromisoformat(str(frame.get("sent_at") or "").replace("Z", "+00:00"))
        return sent.astimezone(timezone.utc) if sent.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def said_at(frame: dict) -> datetime | None:
    """When the user sent this `user_message` frame, as it arrives (naive UTC, as the store's times): now, or its own
    `sent_at` when that is earlier (it waited on the phone, or in a window with no connection). None when a phone's
    says nothing: it may be hours old. It can be stored much later still (a turn runs), and a memory deleted in
    between must not come back from it (memory_history.mark_sent_before)."""
    now, sent = datetime.now(timezone.utc), _sent_at(frame)
    if sent is None and frame.get("source") == "phone":
        return None
    return min(now, sent or now).replace(tzinfo=None)
