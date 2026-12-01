"""I1 (v0.1.66 plan §4): the facts Arslan owes the model, as turn-note lines.

The previous run failed and why, in Arslan's fixed words and never the provider's text; nobody is at the
Mac on a phone turn; the macOS permissions Arslan Hands reports off. `ARSLAN_I1_OFF` leaves any of them out
for I2's comparison (H10). Examples are synthetic.
"""
import pytest

from server.db.models import Run
from server.orchestrator import arslan, tool_loop, turn_facts
from server.services import hands_client, hands_service, provider_error_messages

RAW_402 = ('Error code: 402 {"error":{"message":"This request requires more credits","metadata":'
           '{"key":"sk-or-v1-xxxxxxxx"}}}')


async def _run(db, conversation_id, status, error_kind=None, error_text=None, kind="host"):
    async with db() as session:
        run = Run(conversation_id=conversation_id, user_message="x", status=status, kind=kind,
                  error_kind=error_kind, error_text=error_text)
        session.add(run)
        await session.commit()
        return run.id


def _capture(monkeypatch) -> dict:
    seen = {}

    async def run_native(*, on_chunk, turn_notes=None, **kw):
        seen["notes"] = "\n".join(turn_notes or [])
        on_chunk("ok")
        return {"final": "ok", "tool_trace": []}
    monkeypatch.setattr(tool_loop, "run_native", run_native)
    return seen


# failed_turn

@pytest.mark.parametrize("locale", sorted(provider_error_messages.MESSAGES))
@pytest.mark.parametrize("category", sorted(turn_facts._REASONS))
def test_a_stored_window_sentence_reads_as_arslans_own_reason(locale, category):
    sentence = provider_error_messages.MESSAGES[locale][category]
    assert turn_facts._reason("failed", "HostError", sentence) == turn_facts._REASONS[category]
    # The window adds a retry note after it.
    assert turn_facts._reason("failed", "HostError", sentence + " (retried 3 times)") == turn_facts._REASONS[category]


def test_a_raw_provider_error_is_classified_and_never_quoted():
    assert turn_facts._reason("failed", "HostError", RAW_402) == "the model provider reported no credit left"
    assert turn_facts._reason("failed", "HostError", "something odd happened") == turn_facts._UNKNOWN
    assert turn_facts._reason("failed", "model_error_after_text", "model_error_after_text") == turn_facts._BROKE_OFF
    assert turn_facts._reason("cancelled", None, None) == turn_facts._STOPPED
    assert turn_facts._reason("interrupted", None, None) == turn_facts._RESTARTED
    assert turn_facts._reason("completed", None, None) is None


async def test_the_run_before_this_one_is_read(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", RAW_402)
    await _run(execution_db, "c-other", "completed")          # another chat, later: not this one's
    current = await _run(execution_db, "c-1", "recording")
    line = await turn_facts.failed_turn("c-1", current)
    assert line is not None and "no credit left" in line
    assert "sk-or" not in line and "402" not in line and "credits" not in line


async def test_a_later_answer_clears_it(execution_db):
    await _run(execution_db, "c-1", "failed", "HostError", RAW_402)
    await _run(execution_db, "c-1", "completed")
    current = await _run(execution_db, "c-1", "recording")
    assert await turn_facts.failed_turn("c-1", current) is None
    assert await turn_facts.failed_turn("c-new", None) is None


async def test_the_chat_turn_carries_it(execution_db, monkeypatch):
    await _run(execution_db, "c-2", "cancelled")
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-2", "go on", lambda e: None)
    assert "previous run in this chat ended without its answer: the user stopped it" in seen["notes"]


# phone_steps

async def test_a_phone_turn_is_told_nobody_is_at_the_mac(execution_db, monkeypatch):
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-3", "install it", lambda e: None, source="phone")
    assert arslan.PHONE_NOTE in seen["notes"] and turn_facts.PHONE_STEPS in seen["notes"]
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-4", "install it", lambda e: None)
    assert turn_facts.PHONE_STEPS not in seen["notes"]


# mac_permissions

def _hands(monkeypatch, reply, running=True, enabled=True):
    calls = []

    async def call(op, args=None, *, timeout=60.0, start=True):
        calls.append((op, timeout, start))
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(hands_client, "running", lambda: running)
    monkeypatch.setattr(hands_client, "call", call)
    monkeypatch.setattr(hands_service, "settings", lambda: {"enabled": enabled})
    return calls


async def test_only_the_permissions_that_are_off_are_named(monkeypatch):
    calls = _hands(monkeypatch, {"accessibility": True, "screen_recording": False})
    line = await turn_facts.mac_permissions()
    assert "Screen Recording" in line and "Accessibility" not in line
    assert calls == [("status", turn_facts._STATUS_TIMEOUT, False)]     # never starts Hands
    _hands(monkeypatch, {"accessibility": True, "screen_recording": True})
    assert await turn_facts.mac_permissions() is None
    _hands(monkeypatch, {"accessibility": True})                     # not reported: not named
    assert await turn_facts.mac_permissions() is None


async def test_hands_not_running_or_not_answering_gives_no_fact(monkeypatch):
    calls = _hands(monkeypatch, {"screen_recording": False}, running=False)
    assert await turn_facts.mac_permissions() is None and calls == []
    calls = _hands(monkeypatch, {"screen_recording": False}, enabled=False)
    assert await turn_facts.mac_permissions() is None and calls == []
    _hands(monkeypatch, TimeoutError())
    assert await turn_facts.mac_permissions() is None


async def test_a_quick_ask_is_not_told_about_hands(execution_db, monkeypatch):
    from server.db.companion_models import ConversationContext
    quick = "phone-5d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6"
    async with execution_db() as session:
        session.add(ConversationContext(id=quick, kind="quick", no_learning=True))
        await session.commit()
    calls = _hands(monkeypatch, {"screen_recording": False})
    seen = _capture(monkeypatch)
    await arslan._handle_answer(quick, "what's the weather", lambda e: None, source="phone")
    assert "Arslan Hands" not in seen["notes"] and calls == []


# the switch (H10)

async def test_each_fact_switches_off(execution_db, monkeypatch):
    await _run(execution_db, "c-5", "failed", "HostError", RAW_402)
    _hands(monkeypatch, {"screen_recording": False})
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-5", "topped up", lambda e: None, source="phone")
    assert all(text in seen["notes"] for text in ("no credit left", turn_facts.PHONE_STEPS, "Arslan Hands"))

    monkeypatch.setenv("ARSLAN_I1_OFF", "failed_turn, mac_permissions")
    await _run(execution_db, "c-5", "failed", "HostError", RAW_402)     # the turn above answered
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-5", "topped up", lambda e: None, source="phone")
    assert turn_facts.PHONE_STEPS in seen["notes"]
    assert "no credit left" not in seen["notes"] and "Arslan Hands" not in seen["notes"]

    monkeypatch.setenv("ARSLAN_I1_OFF", "all")
    await _run(execution_db, "c-5", "failed", "HostError", RAW_402)
    seen = _capture(monkeypatch)
    await arslan._handle_answer("c-5", "topped up", lambda e: None, source="phone")
    assert arslan.PHONE_NOTE in seen["notes"]
    assert not any(text in seen["notes"] for text in ("no credit left", turn_facts.PHONE_STEPS, "Arslan Hands"))
