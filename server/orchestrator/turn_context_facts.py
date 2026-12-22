"""I1 (v0.1.66 plan §4): facts Arslan owes the model about this turn, as turn-note lines.

Plain facts, no judgement and no new permission: the user's previous chat turn failed and why
(`failed_turn`), nobody is at the Mac when the user is on the phone (`phone_steps`), and which of
Arslan Hands' macOS permissions are off (`mac_permissions`). Each is its own function returning one
line or None, so I2 can measure each one alone (H10): `ARSLAN_I1_OFF` names the facts to leave out
("failed_turn,phone_steps,mac_permissions", or "all"). A fact that can't be read is left out; it never
fails the turn.

DELETE-BY: v0.1.68, the `ARSLAN_I1_OFF` switch, once I2 has measured each fact (H10); a fact I2
doesn't keep goes with it. (Was v0.1.67: I2 has measured none of them yet.)
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from datetime import datetime, timedelta

from sqlalchemy import bindparam, select, text

from arslan.aio import within

logger = logging.getLogger(__name__)

FACTS = ("failed_turn", "phone_steps", "mac_permissions")


def enabled(fact: str) -> bool:
    off = {part.strip() for part in os.environ.get("ARSLAN_I1_OFF", "").lower().split(",")}
    return fact not in off and "all" not in off


# failed_turn: Arslan's own words for why the turn failed. The stored text is only matched against the
# window's own sentences, never classified or quoted: raw provider text can carry key fragments and
# account ids, and an unrecognised failure reads as "it ended with an error".
_REASONS = {
    "payment": "the model provider reported no credit left",
    "key_limit": "the API key reached its usage limit",
    "auth": "the model provider rejected the API key",
    "rate": "the model provider was limiting requests",
    "region": "the model is not available in the user's region",
    "context": "the conversation was longer than the model's context limit",
    "transport": "the connection to the model provider failed",
    "not_configured": "no model was set up",
}
_STOPPED = "the user stopped it"
_RESTARTED = "Arslan was restarted while it ran"
_BROKE_OFF = "the model's reply broke off partway"
_UNKNOWN = "it ended with an error"
#: An older failure is no longer what the user's message is about.
MAX_AGE = timedelta(hours=24)
#: Runs of this chat that aren't the user's own turns: a background job, a goal or sub-session job (a
#: task whose driver is `background`), and a scheduled fire. A job's run is in its task's `run_ids` from
#: the run's start (`RunRecorder.start` → `link_run`). A fire's `run_id` is written when the fire ends
#: (`scheduler.record_outcome`), just after its run row. `scheduled_task_runs.run_id` has no index (one row per fire).
#: Of `run_ids`, runs of the conversations `cids`, it returns the ids of those.
NOT_A_CHAT_TURN = text(
    "SELECT run_id FROM scheduled_task_runs WHERE run_id IN :run_ids "
    "UNION SELECT j.value FROM task_attempts AS a JOIN companion_tasks AS t ON t.id = a.task_id, "
    "json_each(a.run_ids) AS j WHERE t.conversation_id IN :cids AND j.value IN :run_ids "
    "AND json_extract(t.privacy, '$.driver.kind') = 'background'"
).bindparams(bindparam("run_ids", expanding=True), bindparam("cids", expanding=True))
#: The moment before `record_outcome` writes a fire's `run_id`: the fire's row is still open (`finished_at` null), and
#: a run of its conversation that started after the fire did, and ended just now, may be the fire's. Then nothing is
#: said: no older turn is reported in its place (a later answer may have cleared it). Bounded twice, so a row left
#: open (record_outcome raised; the startup sweep failed) hides nothing after that moment: the run must have ended
#: within `FIRE_RECORDING`, and the fire must be younger than `MAX_AGE`.
_FIRE_BEING_RECORDED = text(
    "SELECT 1 FROM scheduled_task_runs AS f JOIN scheduled_tasks AS s ON s.id = f.task_id "
    "WHERE f.finished_at IS NULL AND f.started_at <= :started AND f.started_at >= :oldest "
    "AND COALESCE(s.conversation_id, 'scheduled-' || s.id) = :cid LIMIT 1")
#: How long after its run ends a fire's outcome can still be unwritten (`record_outcome` follows at once).
FIRE_RECORDING = timedelta(minutes=2)
#: How many of the latest runs are looked through for the last chat turn.
_LOOK_BACK = 5
#: OpenAI's code for an account out of credit, which the window's own reading (`llm_errors.classify`) misses.
_OUT_OF_QUOTA = re.compile(r"\binsufficient_quota\b")


def _reason(status: str, error_kind: str | None, error_text: str | None) -> str | None:
    if status == "cancelled":
        return _STOPPED
    if status == "interrupted":
        return _RESTARTED
    if status != "failed":
        return None
    if error_kind == "model_error_after_text":
        return _BROKE_OFF
    from server.services import provider_error_messages
    stored = (error_text or "").strip()
    # A recognised failure is stored as the window's sentence, in the UI's language, sometimes with a
    # retry note after it.
    for messages in provider_error_messages.MESSAGES.values():
        for category, reason in _REASONS.items():
            sentence = messages.get(category)
            if sentence and stored.startswith(sentence):
                return reason
    # Stored raw, the window had no sentence for it. Only a provider's own error code, matched whole, is read.
    if _OUT_OF_QUOTA.search(stored):
        return _REASONS["payment"]
    return _UNKNOWN


async def failed_turn(conversation_id: str, current_run_id: int | None) -> str | None:
    """The user's previous chat turn in this conversation, when it ended without its answer."""
    if not enabled("failed_turn"):
        return None
    try:
        reason = await _last_chat_turn(conversation_id, current_run_id)
    except Exception:  # noqa: BLE001 — an unreadable fact is left out, never a failed turn
        logger.warning("previous turn not read for the turn note", exc_info=True)
        return None
    if reason is None:
        return None
    return (f"The user's previous turn in this chat ended without its answer: {reason}. "
            "Their message may be about that.")


async def _last_chat_turn(conversation_id: str, current_run_id: int | None) -> str | None:
    from server.db import session as db_session
    from server.db.models import Run
    query = (select(Run.id, Run.status, Run.error_kind, Run.error_text, Run.started_at, Run.ended_at)
             .where(Run.conversation_id == conversation_id, Run.kind == "host", Run.status != "recording",
                    Run.started_at >= datetime.utcnow() - MAX_AGE)
             .order_by(Run.id.desc()).limit(_LOOK_BACK))
    if current_run_id is not None:
        query = query.where(Run.id < current_run_id)
    now = datetime.utcnow()
    async with db_session.AsyncSessionLocal() as db:
        for run_id, status, error_kind, error_text, started, ended in (await db.execute(query)).all():
            if ended is not None and ended >= now - FIRE_RECORDING and started is not None and (await db.execute(
                    _FIRE_BEING_RECORDED, {"cid": conversation_id, "started": _stored(started),
                                           "oldest": _stored(now - MAX_AGE)})).first() is not None:
                return None                  # maybe a fire's run: say nothing rather than an older turn's failure
            if (await db.execute(NOT_A_CHAT_TURN, {"run_ids": [run_id], "cids": [conversation_id]})).first() is None:
                return _reason(status, error_kind, error_text)
    return None


def _stored(when: datetime) -> str:
    """A time as SQLAlchemy stores a DateTime in SQLite (microseconds always), so a text comparison holds."""
    return when.strftime("%Y-%m-%d %H:%M:%S.%f")


PHONE_STEPS = ("Nobody is at the Mac: a step that needs someone there (a system dialog, signing in, granting "
               "a permission) is proposed to the user, not attempted.")


def phone_steps() -> str | None:
    """Added after PHONE_NOTE (arslan.py) on a phone turn."""
    return PHONE_STEPS if enabled("phone_steps") else None


_PERMISSIONS = {
    "accessibility": "Accessibility (clicking and typing in apps)",
    "screen_recording": "Screen Recording (window screenshots)",
}
#: The whole read, lost-reply recovery included (`hands_client._recover` waits up to 12 s more).
STATUS_TIMEOUT = 2.0
#: A turn never waits for Hands: it reads the last answer, at most this old, and an older one is fetched in
#: the background for the turns after it. A permission the user just turned on can read as off this long.
STATUS_MAX_AGE = 120.0
_status: dict = {"at": None, "reply": None, "task": None}


async def _refresh() -> None:
    try:
        from server.services import hands_client
        reply = await within(hands_client.call("status", {}, timeout=STATUS_TIMEOUT, start=False), STATUS_TIMEOUT)
    except Exception:  # noqa: BLE001 — an unanswered status is no fact, never a failed turn
        logger.info("Hands status not read for the turn note", exc_info=True)
        reply = None
    _status.update(at=time.monotonic(), reply=reply if isinstance(reply, dict) else None)


async def mac_permissions() -> str | None:
    """The permissions Arslan Hands reports off, read the way Settings reads them (server/api/hands.py,
    `_status`). Only while Hands is turned on and already running: it is never started for this. A
    permission Hands doesn't report is not named. Automation isn't in Hands' status, so it isn't here.
    Never awaits Hands (`STATUS_MAX_AGE`): the first turn after Hands starts has no fact yet."""
    if not enabled("mac_permissions"):
        return None
    try:
        from server.services import hands_client, hands_service
        if not hands_service.settings()["enabled"] or not hands_client.running():
            return None
    except Exception:  # noqa: BLE001 — unreadable settings are no fact, never a failed turn
        logger.info("Hands settings not read for the turn note", exc_info=True)
        return None
    fresh = _status["at"] is not None and time.monotonic() - _status["at"] < STATUS_MAX_AGE
    if not fresh and (_status["task"] is None or _status["task"].done()):
        _status["task"] = asyncio.create_task(_refresh())
    reply = _status["reply"] if fresh else None
    off = [label for key, label in _PERMISSIONS.items() if reply is not None and reply.get(key) is False]
    if not off:
        return None
    return (f"On this Mac, Arslan Hands doesn't have {' or '.join(off)}. Steps that need it fail until "
            "someone at the Mac turns it on in System Settings.")
