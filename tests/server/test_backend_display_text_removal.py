"""The three allowlisted modules ship KEYS now, not sentences.

Gate item ①. The completion criterion the user set is exact: the three modules
come OUT of test_no_display_text_from_the_backend.ALLOWED and that guard stays
green — not the guard relaxed to accommodate them.

Each module had a different reason for being hard, and each is asserted here on
the shape that made it hard:

  runs.py             six sentences ASSEMBLED FROM NUMBERS, all in the anomaly
                      route, which had no caller left and went (#1362); the
                      module stays out of the allowlist.
  conversations.py    one composed sentence that was PERSISTED into
                      ConversationEvent.summary by manual distill. That route
                      went in C8-5 (v0.1.63), so nothing here writes one now;
                      the module stays out of the allowlist.
  scheduled_tasks.py  API errors that reach the user through HTTPException
                      detail, which nothing translates. FastAPI allows a dict
                      there, and the client already parses structured details
                      with a `code` (the evolve spend gate precedent).
"""
from __future__ import annotations

import re


CJK = re.compile(r"[一-鿿぀-ヿ가-힯]")


# ---------------------------------------------------------------------------
# scheduled_tasks.py — structured error details
# ---------------------------------------------------------------------------

def test_scheduled_errors_are_structured_codes():
    from server.api.scheduled_tasks import _err

    exc = _err(404, "scheduled.task_not_found", task_id=7)
    assert exc.status_code == 404
    assert exc.detail["code"] == "scheduled.task_not_found"
    assert exc.detail["params"]["task_id"] == 7
    assert not CJK.search(str(exc.detail))


def test_the_client_can_read_the_code_the_way_it_already_does():
    """The frontend's request() already prefers detail.code for structured
    details (the evolve spend-gate precedent) — the shape must match that, or
    the user sees 'HTTP 404' instead of a sentence."""
    from server.api.scheduled_tasks import _err

    detail = _err(422, "scheduled.cron_required").detail
    assert isinstance(detail, dict) and "code" in detail


# ---------------------------------------------------------------------------
# The gate criterion itself
# ---------------------------------------------------------------------------

def test_the_three_modules_are_out_of_the_allowlist():
    """The user's completion criterion, asserted directly rather than implied."""
    from tests.server.test_no_display_text_from_the_backend import ALLOWED

    for name in ("conversations.py", "runs.py", "scheduled_tasks.py"):
        assert name not in ALLOWED, f"{name} is still allowlisted"
    # registry.py stays: it is operator-facing, and the user placed it OUTSIDE
    # the gate deliberately.
    assert "registry.py" in ALLOWED
