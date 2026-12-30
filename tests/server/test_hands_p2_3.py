"""Hands v2 P2-3 (spec 2026-10-08-0157 §6.3), the backend side: the user's "borrow the front when
needed" switch reaches Hands with every action that may borrow, `front` only when the model asks,
and the model is told what a borrow did — or why nothing was done. Hands is faked."""
import pytest

from server.registry import hands_tools
from server.services import hands_client, hands_service
from tests.server import test_hands_0153 as base

_case = base._case
isolated, hands, asks, in_turn, in_job = base.isolated, base.hands, base.asks, base.in_turn, base.in_job



def answering(hands, op_name, reply):
    real = hands.call

    async def call(op, args=None, **kw):
        if op == op_name:
            hands.calls.append((op, dict(args or {})))
            return reply
        return await real(op, args, **kw)
    return call


async def test_the_users_switch_goes_with_every_action_that_may_borrow(hands, asks, in_job):
    await hands_tools.DesktopSelectExecutor().execute({"app": "Notes", "element": "Color", "ref": "@sfixture0:e5",
                                                      "value": "Blue"})
    await hands_tools.DesktopClickExecutor().execute({"app": "Notes", "element": "Save", "ref": "@sfixture0:e3"})
    hands_service.update_settings(borrow=False)
    await hands_tools.DesktopPressExecutor().execute({"app": "Notes", "keys": "tab"})
    sent = {op: a for op, a in hands.calls if op in ("select", "click", "press")}
    assert sent["select"]["borrow"] is True and sent["click"]["borrow"] is True
    assert sent["press"]["borrow"] is False
    assert not any("front" in a for a in sent.values()), "front only when the model asks"


async def test_front_goes_to_hands_only_when_the_model_asks(hands, asks, in_job):
    await hands_tools.DesktopClickExecutor().execute({"app": "Notes", "element": "Save", "ref": "@sfixture0:e3",
                                                     "front": True})
    await hands_tools.DesktopPressExecutor().execute({"app": "Notes", "keys": "tab", "front": "yes"})
    sent = [a for op, a in hands.calls if op in ("click", "press")]
    assert sent[0]["front"] is True and "front" not in sent[1]


async def test_the_model_is_told_what_a_borrow_did(hands, asks, in_job, monkeypatch):
    monkeypatch.setattr(hands_client, "call", answering(hands, "select", {
        "ok": True, "app": hands.apps[0], "tier": "full", "mode_used": "borrow", "outcome": "done",
        "envelope": _case("select")["envelope"],
        "borrow": {"front_restored": True, "keys_replayed": 6, "yielded_to_user": True, "waited_ms": 2250,
                   "borrowed_ms": 480}}))
    result = await hands_tools.DesktopSelectExecutor().execute(
        {"app": "Notes", "element": "Color", "ref": "@sfixture0:e5", "value": "Blue"})
    assert result["ok"] is True
    text = result["text"]
    assert "borrowed the front for 480 ms, after waiting 2250 ms for the user to pause typing" in text
    assert "6 key events the user typed meanwhile were held and given back" in text
    assert "The user moved the mouse while it ran" in text


@pytest.mark.parametrize("code, said", [
    ("borrow_off", "turned off"), ("waiting_for_pause", "kept typing"), ("secure_input", "typing a password")])
async def test_why_nothing_was_done_is_said(hands, asks, in_job, monkeypatch, code, said):
    monkeypatch.setattr(hands_client, "call", answering(hands, "select", {
        "ok": False, "refused": {"code": code, "message": "from Hands"}}))
    result = await hands_tools.DesktopSelectExecutor().execute(
        {"app": "Notes", "element": "Color", "ref": "@sfixture0:e5", "value": "Blue"})
    assert result["ok"] is False and result["code"] == code
    assert said in result["error"] and "Nothing was done" in result["error"]


# ── takeover (§6.4) ──────────────────────────────────────────────────────────

async def test_a_takeover_is_background_work_only_and_needs_why_and_minutes(hands, asks, in_turn):
    chat = await hands_tools.DesktopTakeoverExecutor().execute({"why": "drag the photos", "minutes": 5})
    assert chat["code"] == "act_in_background"
    assert hands.ops("takeover_begin") == []


async def test_a_takeover_asks_every_time_and_is_answered_in_arslan_not_the_island(hands, asks, in_job):
    """0.1.61 §A4: a takeover card opens Arslan; the island no longer answers it (it did in v2 §6.4)."""
    from server.services import approvals
    seen, _ = asks
    for _ in range(2):
        result = await hands_tools.DesktopTakeoverExecutor().execute({"why": "drag 12 photos into Keynote",
                                                                     "minutes": 5})
        assert result["ok"] is True and "up to 5 minutes" in result["text"]
    cards = [f for f in seen if f.get("kind") == "desktop_takeover"]
    assert len(cards) == 2 and "about 5 minutes" in cards[0]["detail"]
    # v0.1.66 (#1089 review): the why is its own labelled row, on the phone too; never in the target or detail
    assert cards[0]["why"] == "drag 12 photos into Keynote" and cards[0]["phone"]["said"] == cards[0]["why"]
    assert cards[0]["target"] == "5 min" and "drag 12 photos" not in cards[0]["detail"]
    assert [f["perm_kind"] for f in cards] == ["takeover", "takeover"]
    assert approvals.island_may_answer(cards[0]) is False
    assert [a["minutes"] for op, a in hands.calls if op == "takeover_begin"] == [5, 5]
    bad = await hands_tools.DesktopTakeoverExecutor().execute({"why": "x", "minutes": 31})
    assert bad["code"] == "bad_request"


async def test_a_declined_takeover_takes_nothing(hands, asks, in_job):
    _, answer = asks
    answer["value"] = False
    result = await hands_tools.DesktopTakeoverExecutor().execute({"why": "drag", "minutes": 5})
    assert result["code"] == "declined" and hands.ops("takeover_begin") == []


async def test_a_paused_takeover_waits_for_the_user_then_says_what_they_chose(hands, asks, in_job, monkeypatch):
    monkeypatch.setattr(hands_client, "call", answering(hands, "click", {
        "ok": False, "refused": {"code": "takeover_paused", "message": "touched"}}))
    real_sleep = hands_tools.asyncio.sleep
    monkeypatch.setattr(hands_tools.asyncio, "sleep", lambda s: real_sleep(0))
    hands.takeover = [{"active": True, "paused": True}, {"active": True, "paused": True},
                      {"active": True, "paused": False}]
    click = {"app": "Notes", "element": "Save", "ref": "@sfixture0:e3"}
    resumed = await hands_tools.DesktopClickExecutor().execute(click)
    assert resumed["code"] == "takeover_resumed" and "look again" in resumed["error"]
    hands.takeover = [{"active": True, "paused": True}, {"active": False}]
    ended = await hands_tools.DesktopClickExecutor().execute(click)
    assert ended["code"] == "takeover_ended" and "Nothing more was sent" in ended["error"]
    assert "takeover_end" in hands.ops()


async def test_a_jobs_takeover_ends_with_the_job(hands, asks, in_job):
    import asyncio
    await hands_tools.DesktopTakeoverExecutor().execute({"why": "drag", "minutes": 5})
    hands_tools.forget_job("job-1")
    for _ in range(1500):
        if "takeover_end" in hands.ops():
            break
        await asyncio.sleep(0.02)
    assert "takeover_end" in hands.ops()


async def test_the_islands_continue_and_end_reach_hands(hands, monkeypatch):
    from server.api import hands as api
    monkeypatch.setattr(hands_client, "running", lambda: True)
    hands.takeover = [{"active": True, "paused": True}]
    assert (await api.takeover_status())["paused"] is True
    assert (await api.takeover_continue())["ok"] is True
    assert (await api.takeover_end())["ended"] is True
    assert hands.ops("takeover_resume", "takeover_end") == ["takeover_resume", "takeover_end"]


# ── while the user is away (§6.5) ────────────────────────────────────────────

@pytest.mark.parametrize("switch, idle_ms, asked", [
    (True, 181_000, False),        # away and allowed: no card
    (True, 60_000, True),          # allowed, but they were here a minute ago
    (False, 3_600_000, True),      # away an hour, but the switch is off (the default)
    (True, None, True),            # Hands cannot tell: counts as here
])
async def test_a_takeover_skips_its_card_only_when_the_user_is_away_and_allowed_it(
        hands, asks, in_job, switch, idle_ms, asked):
    seen, _ = asks
    hands_service.update_settings(away=switch)
    hands.user_idle_ms = idle_ms
    result = await hands_tools.DesktopTakeoverExecutor().execute({"why": "drag the photos", "minutes": 5})
    assert result["ok"] is True
    assert bool([f for f in seen if f.get("kind") == "desktop_takeover"]) is asked
    assert ("The user is away" in result["text"]) is (not asked)


async def test_an_away_takeover_is_still_a_ledger_row_decided_by_the_mode(hands, asks, in_job):
    """0.1.61 §A8: no card, but the decision is counted — by the mode, marked `away_mode` (the row's
    own `mode` is the permission mode). A takeover the user allowed on its card is theirs."""
    from server.db import session as db_session
    from server.services import permission_store
    hands_service.update_settings(away=True)
    for idle_ms in (181_000, 1_000):
        hands.user_idle_ms = idle_ms
        assert (await hands_tools.DesktopTakeoverExecutor().execute({"why": "drag", "minutes": 5}))["ok"]
    async with db_session.AsyncSessionLocal() as db:
        rows = sorted(await permission_store.recent(db), key=lambda r: r.id)
    assert [(r.kind, r.decided_by, r.decision, (r.extra or {}).get("away_mode"), r.job_id) for r in rows] == [
        ("takeover", "mode", "allow", True, "job-1"), ("takeover", "user", "allow", None, "job-1")]


async def test_away_is_off_by_default():
    assert hands_service.settings()["away"] is False
