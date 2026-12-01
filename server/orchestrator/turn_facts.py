"""I1 (v0.1.66 plan §4): facts Arslan owes the model about this turn, as turn-note lines.

Plain facts, no judgement and no new permission: the previous run in this chat failed and why
(`failed_turn`), nobody is at the Mac when the user is on the phone (`phone_steps`), and which of
Arslan Hands' macOS permissions are off (`mac_permissions`). Each is its own function returning one
line or None, so I2 can measure each one alone (H10): `ARSLAN_I1_OFF` names the facts to leave out
("failed_turn,phone_steps,mac_permissions", or "all").

DELETE-BY: v0.1.67, the `ARSLAN_I1_OFF` switch, once I2 has measured each fact (H10); a fact I2
doesn't keep goes with it.
"""
from __future__ import annotations

import logging
import os

from sqlalchemy import select

logger = logging.getLogger(__name__)

FACTS = ("failed_turn", "phone_steps", "mac_permissions")


def enabled(fact: str) -> bool:
    off = {part.strip() for part in os.environ.get("ARSLAN_I1_OFF", "").lower().split(",")}
    return fact not in off and "all" not in off


# failed_turn: Arslan's own words for why the run failed. The provider's raw error text never goes in
# the note: it can carry key fragments and account ids.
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


def _reason(status: str, error_kind: str | None, error_text: str | None) -> str | None:
    if status == "cancelled":
        return _STOPPED
    if status == "interrupted":
        return _RESTARTED
    if status != "failed":
        return None
    if error_kind == "model_error_after_text":
        return _BROKE_OFF
    from server.orchestrator import llm_errors
    from server.services import provider_error_messages
    text = (error_text or "").strip()
    # A recognised failure is stored as the window's sentence, in the UI's language, sometimes with a
    # retry note after it; an unrecognised one is stored raw, and classify() reads that.
    for messages in provider_error_messages.MESSAGES.values():
        for category in _REASONS:
            sentence = messages.get(category)
            if sentence and text.startswith(sentence):
                return _REASONS[category]
    return _REASONS.get(llm_errors.classify(text) or "", _UNKNOWN)


async def failed_turn(conversation_id: str, current_run_id: int | None) -> str | None:
    """The run before this one in the conversation, when it ended without its answer."""
    if not enabled("failed_turn"):
        return None
    from server.db import session as db_session
    from server.db.models import Run
    query = (select(Run.status, Run.error_kind, Run.error_text)
             .where(Run.conversation_id == conversation_id, Run.kind == "host", Run.status != "recording")
             .order_by(Run.id.desc()).limit(1))
    if current_run_id is not None:
        query = query.where(Run.id < current_run_id)
    async with db_session.AsyncSessionLocal() as db:
        row = (await db.execute(query)).first()
    reason = _reason(*row) if row is not None else None
    if reason is None:
        return None
    return (f"Arslan's previous run in this chat ended without its answer: {reason}. "
            "The user's message may be about that.")


PHONE_STEPS = ("Nobody is at the Mac: a step that needs someone there (a system dialog, signing in, granting "
               "a permission) is proposed to the user, not attempted.")


def phone_steps() -> str | None:
    """Added after PHONE_NOTE (arslan.py) on a phone turn."""
    return PHONE_STEPS if enabled("phone_steps") else None


_PERMISSIONS = {
    "accessibility": "Accessibility (clicking and typing in apps)",
    "screen_recording": "Screen Recording (window screenshots)",
}
#: Hands answers `status` at once; a slow answer leaves the fact out rather than holding the turn.
_STATUS_TIMEOUT = 2.0


async def mac_permissions() -> str | None:
    """The permissions Arslan Hands reports off, read the way Settings reads them (server/api/hands.py,
    `_status`). Only while Hands is turned on and already running: it is never started for this. A
    permission Hands doesn't report is not named. Automation isn't in Hands' status, so it isn't here."""
    if not enabled("mac_permissions"):
        return None
    from server.services import hands_client, hands_service
    if not hands_service.settings()["enabled"] or not hands_client.running():
        return None
    try:
        reply = await hands_client.call("status", {}, timeout=_STATUS_TIMEOUT, start=False)
    except Exception:  # noqa: BLE001 — an unanswered status is no fact, never a failed turn
        logger.info("Hands status not read for the turn note", exc_info=True)
        return None
    off = [label for key, label in _PERMISSIONS.items() if reply.get(key) is False]
    if not off:
        return None
    return (f"On this Mac, Arslan Hands doesn't have {' or '.join(off)}. Steps that need it fail until "
            "someone at the Mac turns it on in System Settings.")
