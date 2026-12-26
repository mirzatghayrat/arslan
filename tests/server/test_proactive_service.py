"""0.1.47 service: what gets stored, what interrupts, and that every way out of an
item (accept / snooze / dismiss) leaves the data in a state the next scan agrees with."""
import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from arslan.proactive_policy import Candidate, Evidence, ProactiveConfig
from server.db.models import ProactiveItem, ProactiveMute, ProactiveSpend, ProactiveWatch, Setting
from server.services import (background_jobs, desktop_status, proactive_detectors as det, proactive_service as svc,
                             runtime_messages)
from server.services.proactive_service import ProactiveError
from tests.server.conftest import begun

NOON = datetime(2026, 9, 30, 12, 0, 0)        # local == UTC in these tests; outside quiet hours
PAGE = "\n".join(f"Line {n} of the pricing page" for n in range(40))


def cand(n=1, *, kind="web_change", goal="Look at what changed", evidence=None, **over):
    base = dict(kind=kind, fingerprint=f"fp:{n}", source_key=f"watch:{n}", title_key=f"title.{kind}",
                evidence=tuple(evidence if evidence is not None else [Evidence("web.changed", {"n": 2})]), goal=goal)
    base.update(over)
    return Candidate(**base)


def found(*candidates, ack=None):
    return [det.Found(c, ack) for c in candidates]


async def ingest(items, now=NOON):
    return await svc.ingest(items, now_utc=now)


async def rows(execution_db):
    async with execution_db() as db:
        return (await db.execute(select(ProactiveItem).order_by(ProactiveItem.id))).scalars().all()


@pytest.fixture(autouse=True)
def events(monkeypatch):
    """Desktop notifications this test raised (the real queue is process-global)."""
    seen = []
    monkeypatch.setattr(desktop_status, "push", lambda kind, **kw: seen.append((kind, kw)))
    return seen


# ── config ───────────────────────────────────────────────────────────────────

async def test_config_defaults_spend_nothing(execution_db):
    config = await svc.load_config()
    assert config.enabled and config.diagnosis_daily_usd == 0


async def test_config_patch_merges_and_persists(execution_db):
    await svc.save_config({"quiet_start": "23:15"})
    saved = await svc.save_config({"watches": False})
    assert (saved.quiet_start, saved.watches) == ("23:15", False)
    assert (await svc.load_config()).quiet_start == "23:15"


# INB7-e: the morning brief's switch and time went with it, so a patch naming them is refused like any unknown key.
@pytest.mark.parametrize("patch", [{"quiet_start": "25:00"}, {"diagnosis_daily_usd": 50}, {"surprise": 1},
                                   {"brief_enabled": True}, {"brief_time": "08:30"}])
async def test_a_bad_config_patch_is_refused_and_changes_nothing(execution_db, patch):
    with pytest.raises(ProactiveError) as err:
        await svc.save_config(patch)
    assert err.value.code == "invalid_config"
    assert await svc.load_config() == ProactiveConfig()


async def test_unreadable_stored_config_falls_back_to_the_free_defaults(execution_db):
    async with execution_db() as db:
        db.add(Setting(key=svc.CONFIG_KEY, value="{not json"))
        await db.commit()
    assert await svc.load_config() == ProactiveConfig()


# ── ingest ───────────────────────────────────────────────────────────────────

async def test_a_passing_candidate_becomes_an_item_with_its_evidence(execution_db):
    result = await ingest(found(cand(1, evidence=[Evidence("web.changed", {"n": 2}, quote="Price: 9")])))
    [item] = await rows(execution_db)
    assert result["created"] == [item.id] and item.status == "new"
    assert item.evidence == [{"key": "web.changed", "params": {"n": 2}, "quote": "Price: 9"}]
    assert item.created_at == NOON and item.goal == "Look at what changed"


async def test_the_same_evidence_twice_is_one_item(execution_db):
    await ingest(found(cand(1)))
    again = await ingest(found(cand(1)))
    assert again["created"] == [] and again["rejected"] == {"duplicate": 1}
    assert len(await rows(execution_db)) == 1


async def test_rejections_are_counted_by_reason_not_swallowed(execution_db):
    result = await ingest(found(cand(1, evidence=[]), cand(2, goal=""), cand(3)))
    assert result["rejected"] == {"no_evidence": 1, "no_goal": 1} and len(result["created"]) == 1


async def test_a_muted_source_and_a_muted_kind_are_both_honoured(execution_db):
    async with execution_db() as db:
        db.add_all([ProactiveMute(key="watch:1", created_at=NOON), ProactiveMute(key="kind:folder_change", created_at=NOON)])
        await db.commit()
    result = await ingest(found(cand(1), cand(2, kind="folder_change"), cand(3)))
    assert result["rejected"] == {"muted_source": 1, "muted_kind": 1} and len(result["created"]) == 1


async def test_a_watch_baseline_moves_only_after_the_item_is_stored(execution_db):
    """The ack is what tells a detector 'you may forget the old page'. If it ran
    first, a crash between the two would lose the change for good."""
    at_ack = []

    async def ack():
        at_ack.append([i.fingerprint for i in await rows(execution_db)])

    await ingest(found(cand(1), ack=ack))
    assert at_ack == [["fp:1"]]


async def test_a_failing_ack_does_not_hide_the_stored_item_from_the_caller(execution_db):
    async def boom():
        raise RuntimeError("db went away")

    with pytest.raises(RuntimeError):
        await ingest(found(cand(1), ack=boom))
    assert len(await rows(execution_db)) == 1          # stored; the next scan sees a duplicate, not a loss


# ── notifications ─────────────────────────────────

async def test_nothing_it_notices_raises_a_notification(execution_db, events):
    """INB8: a stopped job and a failed schedule notify when they end, and a second ping would be noise. What it notices
    shows where it belongs."""
    await ingest(found(cand(1), cand(2, kind="folder_change"), cand(3, kind="job_followup")))
    assert events == [] and len(await rows(execution_db)) == 3


async def test_a_config_saved_before_inb8_keeps_the_users_other_choices(execution_db):
    """ProactiveConfig refuses a key it doesn't know, so these two would otherwise reset everything to the defaults."""
    async with execution_db() as db:
        db.add(Setting(key=svc.CONFIG_KEY, value=json.dumps({"notify": False, "notify_daily_cap": 2, "quiet_start": "23:15"})))
        await db.commit()
    assert (await svc.load_config()).quiet_start == "23:15"
    saved = await svc.save_config({"quiet_end": "07:00"})
    assert (saved.quiet_start, saved.quiet_end) == ("23:15", "07:00")


async def test_a_config_saved_with_the_retired_brief_fields_still_loads_and_drops_them_on_save(execution_db):
    """INB7-e: a config saved while the morning brief had a switch still holds brief_enabled and brief_time. It loads with the
    user's other choices, and the next save leaves the two out."""
    async with execution_db() as db:
        db.add(Setting(key=svc.CONFIG_KEY, value=json.dumps({"brief_enabled": True, "brief_time": "07:00", "quiet_start": "23:15",
                                                             "watches": False})))
        await db.commit()
    loaded = await svc.load_config()
    assert (loaded.quiet_start, loaded.watches) == ("23:15", False)
    await svc.save_config({"quiet_end": "07:00"})
    async with execution_db() as db:
        stored = json.loads((await db.get(Setting, svc.CONFIG_KEY)).value)
    assert not {"brief_enabled", "brief_time"} & set(stored)
    assert (stored["quiet_start"], stored["quiet_end"], stored["watches"]) == ("23:15", "07:00", False)


@pytest.mark.parametrize("stored", ["[]", "null", "1", '"x"', "{not json"])
async def test_a_config_that_isnt_an_object_reads_as_the_defaults(execution_db, stored):
    """The desktop status poll reads this: raising here would stop notifications, the tray and the Bridge's tick."""
    async with execution_db() as db:
        db.add(Setting(key=svc.CONFIG_KEY, value=stored))
        await db.commit()
    assert await svc.load_config() == ProactiveConfig()


@pytest.mark.parametrize("hour,quiet", [(23, True), (12, False)])
async def test_quiet_hours_follow_the_config_and_the_local_clock(execution_db, monkeypatch, hour, quiet):
    monkeypatch.setattr(svc, "local_now", lambda: datetime(2026, 9, 30, hour, 0))
    assert await svc.in_quiet_hours_now() is quiet


# ── the retired brief ────────────────────────────────────────────────────────

async def test_the_scan_makes_no_brief_even_when_it_was_switched_on(execution_db):
    """The user's Q9 (#605 review F2): the morning brief went (INB7-e). A config saved with it switched on makes none."""
    await ingest(found(cand(1)))
    async with execution_db() as db:
        db.add(Setting(key=svc.CONFIG_KEY, value=json.dumps({"brief_enabled": True, "brief_time": "08:30", "watches": False})))
        await db.commit()
    await svc.scan_once(now_utc=NOON, now_local=NOON)
    await svc.scan_once(now_utc=NOON + timedelta(hours=1), now_local=NOON + timedelta(hours=1))
    assert not any(i.kind == "brief" for i in await rows(execution_db))


# ── scanning ─────────────────────────────────────────────────────────────────

async def test_a_disabled_feature_scans_nothing_unless_asked(execution_db, monkeypatch):
    calls = []

    async def detector(ctx):
        calls.append(1)
        return []

    monkeypatch.setitem(det.DETECTORS, "job_followups", detector)
    await svc.save_config({"enabled": False})
    assert await svc.scan_once(now_utc=NOON, now_local=NOON) == {"skipped": "disabled"} and calls == []
    await svc.scan_once(now_utc=NOON, now_local=NOON, manual=True)
    assert calls == [1]


async def test_one_broken_detector_does_not_stop_the_others(execution_db, monkeypatch):
    async def broken(ctx):
        raise RuntimeError("boom")

    async def fine(ctx):
        return found(cand(7))

    monkeypatch.setitem(det.DETECTORS, "job_followups", broken)
    monkeypatch.setitem(det.DETECTORS, "scheduled_problems", fine)
    result = await svc.scan_once(now_utc=NOON, now_local=NOON)
    assert len(result["created"]) == 1


async def test_a_switched_off_source_is_not_even_consulted(execution_db, monkeypatch):
    called = []

    async def spy(ctx):
        called.append(1)
        return []

    monkeypatch.setitem(det.DETECTORS, "web_changes", spy)
    await svc.save_config({"watches": False})
    await svc.scan_once(now_utc=NOON, now_local=NOON)
    assert called == []


# ── accept / snooze / dismiss ────────────────────────────────────────────────

@pytest.fixture
def started(monkeypatch):
    """A job runner that records what it was asked, on a profile that has a model."""
    class Calls(list):
        pass
    calls = Calls()
    calls.kw = []

    async def configured():
        return True

    monkeypatch.setattr(svc, "model_configured", configured)

    async def start(conversation_id, goal, criteria, **kw):
        calls.append((conversation_id, goal, criteria))
        calls.kw.append(kw)
        return SimpleNamespace(job_id="job-42")

    monkeypatch.setattr(background_jobs, "start", start)
    return calls


async def one_item(execution_db, **over):
    await ingest(found(cand(1, **over)))
    return (await rows(execution_db))[0].id


async def test_accepting_starts_one_job_with_the_items_goal_and_criteria(execution_db, started):
    item_id = await one_item(execution_db, criteria=({"description": "Saved as r.md", "kind": "file_saved", "target": "r.md"},))
    out = await svc.accept(item_id, "conv-1")
    [item] = await rows(execution_db)
    assert out == {"job_id": "job-42", "conversation_id": "conv-1"}
    assert started == [("conv-1", "Look at what changed", [{"description": "Saved as r.md", "kind": "file_saved", "target": "r.md"}])]
    assert (item.status, item.job_id, item.conversation_id) == ("accepted", "job-42", "conv-1") and item.acted_at


@pytest.mark.parametrize("kind,key,values", [
    ("web_change", "proactive_goal_web", {"url": "https://a.example/"}),
    ("folder_change", "proactive_goal_folder", {"path": "/w/in", "count": 2}),
    ("job_followup", "proactive_goal_followup", {"goal": "Tidy my notes"})])
async def test_the_model_is_told_what_is_only_data_and_the_card_does_not_say_it(execution_db, started, kind, key, values):
    for locale in runtime_messages.MESSAGES:
        goal = runtime_messages.render(key, locale, **values)
        assert not any(word in goal.lower() for word in (
            "instruction", "指令", "指示", "instruccion", "anweisung")), locale
    await svc.accept(await one_item(execution_db, kind=kind, goal=goal), "c")
    assert started[0][1] == goal and started.kw == [{"outside_seen": True, "aside": svc.ONLY_DATA.get(kind)}]
    assert (kind in svc.ONLY_DATA) is (kind != "job_followup")


async def test_two_clicks_that_both_saw_the_item_open_start_one_job(execution_db, started, monkeypatch):
    """Force the bad interleaving instead of hoping for it: both calls have read
    the item as still open before either has claimed it. Only the conditional
    UPDATE keeps this to one job."""
    item_id = await one_item(execution_db)
    real_get, reads, both_read = svc._get, [], asyncio.Event()

    async def get_after_both_read(db, wanted):
        item = await real_get(db, wanted)
        if len(reads) < 2:
            reads.append(1)
            if len(reads) == 2:
                both_read.set()
            await both_read.wait()
        return item

    monkeypatch.setattr(svc, "_get", get_after_both_read)
    results = await asyncio.gather(svc.accept(item_id, "c"), svc.accept(item_id, "c"), return_exceptions=True)
    assert len(started) == 1
    assert sum(isinstance(r, ProactiveError) and r.code == "already_handled" for r in results) == 1


async def test_if_the_job_cannot_start_the_item_comes_back(execution_db, monkeypatch):
    async def start(*args, **kw):
        raise RuntimeError("no provider")

    async def configured():
        return True

    monkeypatch.setattr(background_jobs, "start", start)
    monkeypatch.setattr(svc, "model_configured", configured)
    item_id = await one_item(execution_db)
    with pytest.raises(RuntimeError):
        await svc.accept(item_id, "c")
    [item] = await rows(execution_db)
    assert item.status == "new" and item.acted_at is None and item.job_id is None


@pytest.mark.parametrize("conversation", ["", "x" * 51])
async def test_accept_needs_a_real_conversation(execution_db, started, conversation):
    item_id = await one_item(execution_db)
    with pytest.raises(ProactiveError) as err:
        await svc.accept(item_id, conversation)
    assert err.value.code == "invalid_conversation" and started == []


async def test_a_follow_up_reports_into_the_conversation_it_came_from(execution_db, started):
    item_id = await one_item(execution_db, kind="job_followup", conversation_id="origin-conv")
    assert (await svc.accept(item_id))["conversation_id"] == "origin-conv" and started[0][0] == "origin-conv"


async def test_a_chosen_conversation_wins_over_the_origin(execution_db, started):
    item_id = await one_item(execution_db, kind="job_followup", conversation_id="origin-conv")
    assert (await svc.accept(item_id, "other"))["conversation_id"] == "other"


async def test_with_no_origin_and_no_choice_there_is_nowhere_to_report(execution_db, started):
    item_id = await one_item(execution_db)
    with pytest.raises(ProactiveError) as err:
        await svc.accept(item_id)
    assert err.value.code == "invalid_conversation" and started == []


async def test_with_no_model_nothing_is_claimed_and_no_job_starts(execution_db, monkeypatch):
    starts = []

    async def start(*args, **kw):
        starts.append(args)

    monkeypatch.setattr(background_jobs, "start", start)
    item_id = await one_item(execution_db)
    with pytest.raises(ProactiveError) as err:
        await svc.accept(item_id, "c")
    [item] = await rows(execution_db)
    assert err.value.code == "no_model" and starts == []
    assert (item.status, item.acted_at, item.conversation_id) == ("new", None, None)


async def test_model_configured_asks_what_the_job_would_ask(execution_db):
    """Same first decision as llm_factory.build_adapter: a provider config, or the older
    single-provider setting. A blank setting is not a selection."""
    from server.db.models import ProviderConfig
    assert await svc.model_configured() is False
    async with execution_db() as db:
        db.add(Setting(key="llm_provider", value="  "))
        await db.commit()
    assert await svc.model_configured() is False
    async with execution_db() as db:
        (await db.get(Setting, "llm_provider")).value = "deepseek"
        await db.commit()
    assert await svc.model_configured() is True
    async with execution_db() as db:
        await db.delete(await db.get(Setting, "llm_provider"))
        db.add(ProviderConfig(label="x", provider="openai", model="gpt-5.6-luna", api_key="encrypted", is_primary=True))
        await db.commit()
    assert await svc.model_configured() is True


async def stored_brief(execution_db, *, created_at=NOON, status="new") -> int:
    """A row of the retired brief kind, as one made before INB7-e is still stored (no migration removes it)."""
    async with execution_db() as db:
        row = ProactiveItem(kind="brief", fingerprint=f"brief:{created_at:%Y-%m-%d}", source_key="brief", title_key="title.brief",
                            params={"day": f"{created_at:%Y-%m-%d}"}, evidence=[{"key": "brief.open", "params": {"count": 1}}],
                            goal="", criteria=[], priority="normal", status=status, created_at=created_at)
        db.add(row)
        await db.commit()
        return row.id


async def test_a_stored_brief_row_is_not_listed_counted_or_run(execution_db, started):
    """INB7-e: a brief row made before the brief went is read past: not in any list, not in the counts, never run."""
    brief_id = await stored_brief(execution_db)
    await ingest(found(cand(1)))
    for scope in ("open", "all", "done", "snoozed"):
        assert all(i["kind"] != "brief" for i in await svc.list_items(scope)), scope
    assert await svc.list_items("open", kind="brief") == []
    summary = await svc.summary()
    assert (summary["open"], summary["unread"]) == (1, 1)
    with pytest.raises(ProactiveError) as err:
        await svc.accept(brief_id, "c")
    assert err.value.code == "nothing_to_do" and started == []


async def test_a_stored_brief_row_expires_by_the_default_days_and_is_then_pruned(execution_db):
    """No migration: such a row goes the way of any open item, expired after the default 7 days, deleted 90 days on."""
    fresh, old = await stored_brief(execution_db, created_at=NOON - timedelta(days=6)), \
        await stored_brief(execution_db, created_at=NOON - timedelta(days=8))
    await svc.maintain(NOON)
    assert {i.id: i.status for i in await rows(execution_db)} == {fresh: "new", old: "expired"}
    await svc.maintain(NOON + timedelta(days=100))
    assert await rows(execution_db) == []


async def test_a_handled_item_cannot_be_accepted_again(execution_db, started):
    item_id = await one_item(execution_db)
    await svc.dismiss(item_id)
    with pytest.raises(ProactiveError) as err:
        await svc.accept(item_id, "c")
    assert err.value.code == "already_handled" and started == []


async def test_unknown_item(execution_db):
    for call in (svc.snooze(999, 1), svc.dismiss(999), svc.accept(999, "c")):
        with pytest.raises(ProactiveError) as err:
            await call
        assert err.value.code == "item_not_found"


async def test_snooze_hides_it_and_maintain_wakes_it(execution_db, monkeypatch):
    # One clock for the whole test: the item is created at NOON, so snoozing and waking run on
    # NOON too. With the real clock here the test turned red on 2026-10-10 — NOON + the stale
    # window had passed, and maintain expired the item instead of waking it.
    monkeypatch.setattr(svc, "utc_now", lambda: NOON)
    item_id = await one_item(execution_db)
    await svc.snooze(item_id, 3)
    assert await svc.list_items("open") == [] and (await svc.summary())["open"] == 0
    await svc.maintain(NOON + timedelta(days=2))
    assert (await rows(execution_db))[0].status == "snoozed"
    await svc.maintain(NOON + timedelta(days=4))
    [item] = await rows(execution_db)
    assert item.status == "new"
    assert (await svc.list_items("open"))[0]["snooze_until"] is None      # no longer set aside (the server keeps when it came back)


async def test_a_set_aside_item_is_not_expired_before_it_comes_back_and_counts_its_days_again_from_then(execution_db, monkeypatch):
    # PR 615 review F1: a job's reminder made 5 days ago and set aside for 7 read "expired" at the first scan past its kind's 7 days,
    # days before the date its row showed; and the scan that woke it would have expired it at once.
    monkeypatch.setattr(svc, "utc_now", lambda: NOON)
    await ingest(found(cand(1, kind="job_followup", source_key="job:1")), now=NOON - timedelta(days=5))
    [item] = await rows(execution_db)
    await svc.snooze(item.id, 7)                                       # until NOON + 7 days, day 12 of its life
    await svc.maintain(NOON + timedelta(days=3))                       # day 8: past its kind's 7 days, before that date
    assert (await rows(execution_db))[0].status == "snoozed"
    await svc.maintain(NOON + timedelta(days=7, hours=1))              # back on its date, with its kind's days ahead of it
    assert (await rows(execution_db))[0].status == "new"
    await svc.maintain(NOON + timedelta(days=13))                      # six days after it came back
    assert (await rows(execution_db))[0].status == "new"
    await svc.maintain(NOON + timedelta(days=14, hours=2))             # its kind's 7 days after it came back
    assert (await rows(execution_db))[0].status == "expired"


async def test_a_handled_item_says_when_it_was_handled(execution_db, monkeypatch):
    # PR 615 review F2: a handled row keeps its days from when it was handled, so the window is told when.
    item_id = await one_item(execution_db)                             # made at NOON
    assert (await svc.list_items("open"))[0]["acted_at"] is None
    monkeypatch.setattr(svc, "utc_now", lambda: NOON + timedelta(days=2))
    await svc.dismiss(item_id)
    [done] = await svc.list_items("done")
    assert (done["created_at"], done["acted_at"]) == ("2026-09-30T12:00:00Z", "2026-10-02T12:00:00Z")


async def test_only_the_offered_snooze_lengths_are_accepted(execution_db):
    item_id = await one_item(execution_db)
    with pytest.raises(ProactiveError) as err:
        await svc.snooze(item_id, 365)
    assert err.value.code == "invalid_snooze"


async def test_dismiss_can_mute_the_source_and_that_stops_its_watch(execution_db):
    async with execution_db() as db:
        db.add(ProactiveWatch(id=5, kind="web", target="https://example.com/", label="Example", interval_s=3600,
                              enabled=True, created_at=NOON))
        await db.commit()
    await ingest(found(cand(5)))
    await svc.dismiss((await rows(execution_db))[0].id, mute="source")
    assert await svc.list_mutes() == ["watch:5"]
    assert (await svc.list_watches())[0]["enabled"] is False
    again = await ingest(found(cand(5, fingerprint="fp:other")))
    assert again["rejected"] == {"muted_source": 1}


async def test_turning_a_watch_back_on_lifts_its_mute(execution_db):
    async with execution_db() as db:
        db.add(ProactiveWatch(id=5, kind="web", target="https://example.com/", label="E", interval_s=3600,
                              enabled=False, created_at=NOON))
        db.add(ProactiveMute(key="watch:5", created_at=NOON))
        await db.commit()
    await svc.update_watch(5, {"enabled": True})
    assert await svc.list_mutes() == []


async def test_dismiss_can_mute_a_whole_kind_and_unmute_undoes_it(execution_db):
    item_id = await one_item(execution_db)
    await svc.dismiss(item_id, mute="kind")
    assert await svc.list_mutes() == ["kind:web_change"]
    await svc.unmute("kind:web_change")
    assert await svc.list_mutes() == []
    with pytest.raises(ProactiveError):
        await svc.dismiss(item_id, mute="everything")


async def test_a_stored_mute_of_the_retired_brief_is_not_listed(execution_db):
    """INB7-e: "stop this kind" or "stop this source" on a brief left `kind:brief` or `brief`. Nothing raises a brief any more and
    the window has no words for one, so the silenced list leaves both out."""
    async with execution_db() as db:
        db.add_all([ProactiveMute(key=key, created_at=NOON) for key in ("kind:brief", "brief", "kind:web_change", "watch:5")])
        await db.commit()
    assert await svc.list_mutes() == ["kind:web_change", "watch:5"]


async def test_unread_and_high_counts_follow_the_user_reading(execution_db):
    await ingest(found(cand(1, priority="high"), cand(2)))
    assert await svc.summary() == {"open": 2, "unread": 2, "high": 1, "approvals": 0, "waiting": {"count": 0, "conversations": [], "projects": [], "scheduled": []}}
    await svc.mark_seen([i.id for i in await rows(execution_db)])
    assert await svc.summary() == {"open": 2, "unread": 0, "high": 0, "approvals": 0, "waiting": {"count": 0, "conversations": [], "projects": [], "scheduled": []}}


async def test_list_puts_the_urgent_first_and_scopes_done_items_apart(execution_db):
    await ingest(found(cand(1), cand(2, priority="high"), cand(3)))
    ids = [i["id"] for i in await svc.list_items("open")]
    assert ids[0] == (await rows(execution_db))[1].id
    await svc.dismiss(ids[0])
    assert [i["id"] for i in await svc.list_items("done")] == [ids[0]] and len(await svc.list_items("open")) == 2


# ── maintenance: everything is bounded ───────────────────────────────────────

async def test_stale_open_items_expire_but_are_kept(execution_db):
    await ingest(found(cand(1, kind="job_followup")), now=NOON - timedelta(days=8))
    await ingest(found(cand(2)), now=NOON - timedelta(days=8))
    await svc.maintain(NOON)
    assert {i.kind: i.status for i in await rows(execution_db)} == {"job_followup": "expired", "web_change": "new"}


async def test_old_finished_items_are_deleted_open_ones_never(execution_db):
    await ingest(found(cand(1), cand(2)), now=NOON - timedelta(days=100))
    async with execution_db() as db:
        first = (await db.execute(select(ProactiveItem).order_by(ProactiveItem.id))).scalars().first()
        first.status = "dismissed"
        await db.commit()
    await svc.prune(NOON)
    assert [i.fingerprint for i in await rows(execution_db)] == ["fp:2"]


async def test_the_row_cap_drops_finished_items_and_keeps_every_open_one(execution_db, monkeypatch):
    monkeypatch.setattr(svc, "MAX_ROWS", 5)
    async with execution_db() as db:
        for n in range(8):
            db.add(ProactiveItem(kind="web_change", fingerprint=f"f{n}", source_key="s", title_key="t",
                                 evidence=[{"key": "k"}], goal="g", status="new" if n < 2 else "dismissed",
                                 created_at=NOON))
        await db.commit()
    await svc.prune(NOON)
    left = await rows(execution_db)
    # The open items are the OLDEST rows, so a cap that ignored status would cut them first.
    assert len(left) == 5 and [i.fingerprint for i in left if i.status == "new"] == ["f0", "f1"]


async def test_old_spend_rows_are_trimmed(execution_db):
    async with execution_db() as db:
        db.add_all([ProactiveSpend(day="2026-01-01", micro_usd=5), ProactiveSpend(day="2026-09-29", micro_usd=7)])
        await db.commit()
    await svc.prune(NOON)
    async with execution_db() as db:
        assert [r.day for r in (await db.execute(select(ProactiveSpend))).scalars()] == ["2026-09-29"]


# ── watches ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", ["http://example.com/", "https://example.com:8443/", "ftp://x/", "https://u:p@example.com/", ""])
async def test_only_https_pages_can_be_watched(execution_db, url):
    with pytest.raises(ProactiveError) as err:
        await svc.add_watch("web", url)
    assert err.value.code == "invalid_url"


async def test_a_web_watch_gets_a_readable_default_label(execution_db):
    watch = await svc.add_watch("web", "https://example.com/pricing", interval_s=3600)
    assert (watch["label"], watch["interval_s"], watch["enabled"]) == ("example.com", 3600, True)


@pytest.mark.parametrize("interval", [59, 1799, 7 * 86400 + 1, "3600", True, None])
async def test_intervals_are_bounded(execution_db, interval):
    with pytest.raises(ProactiveError) as err:
        await svc.add_watch("web", "https://example.com/", interval_s=interval)
    assert err.value.code == "invalid_interval"


async def test_a_folder_watch_stays_inside_the_workspace(execution_db, tmp_path):
    inbox = tmp_path / "work" / "inbox"
    inbox.mkdir(parents=True)
    # 0.1.48: with nothing chosen the workspace is Arslan's own folder, so a folder
    # elsewhere is outside it (not "no workspace").
    with pytest.raises(ProactiveError) as err:
        await svc.add_watch("folder", str(inbox))
    assert err.value.code == "outside_workspace"
    async with execution_db() as db:
        db.add(Setting(key="workspace_dir", value=str(tmp_path / "work")))
        await db.commit()
    assert (await svc.add_watch("folder", str(inbox)))["label"] == "inbox"
    for outside in (str(tmp_path), str(tmp_path / "work" / "missing"), str(tmp_path / "work" / ".." / "x")):
        with pytest.raises(ProactiveError) as err:
            await svc.add_watch("folder", outside)
        assert err.value.code == "outside_workspace"


async def test_unknown_kind_and_the_watch_cap(execution_db, monkeypatch):
    with pytest.raises(ProactiveError) as err:
        await svc.add_watch("rss", "https://example.com/")
    assert err.value.code == "invalid_kind"
    monkeypatch.setattr(svc, "MAX_WATCHES", 2)
    await svc.add_watch("web", "https://a.example/")
    await svc.add_watch("web", "https://b.example/")
    with pytest.raises(ProactiveError) as err:
        await svc.add_watch("web", "https://c.example/")
    assert err.value.code == "too_many_watches"


async def test_update_and_delete_a_watch(execution_db):
    watch = await svc.add_watch("web", "https://example.com/")
    out = await svc.update_watch(watch["id"], {"interval_s": 7200, "label": "  My   page "})
    assert (out["interval_s"], out["label"]) == (7200, "My page")
    with pytest.raises(ProactiveError):
        await svc.update_watch(watch["id"], {"interval_s": 5})
    with pytest.raises(ProactiveError) as err:
        await svc.update_watch(999, {})
    assert err.value.code == "watch_not_found"
    await svc.delete_watch(watch["id"])
    assert await svc.list_watches() == []


async def test_what_the_api_returns_is_json_safe(execution_db):
    await ingest(found(cand(1, evidence=[Evidence("web.changed", {"n": 2}, quote="x")])))
    json.dumps(await svc.list_items("open"))
    await svc.add_watch("web", "https://example.com/")
    json.dumps(await svc.list_watches())


# ── the loop ─────────────────────────────────────────────────────────────────

async def test_the_loop_scans_repeatedly_survives_a_failure_and_stops_cleanly(execution_db, monkeypatch):
    runs = []

    async def scan(**kw):
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("first scan fails")

    monkeypatch.setattr(svc, "scan_once", scan)
    svc.start(interval=0.01, first_delay=0.01)
    svc.start(interval=0.01, first_delay=0.01)            # a second start is a no-op
    await begun(lambda: len(runs) >= 2, "the scan after the one that failed")
    await svc.stop()
    count = len(runs)
    assert count >= 2
    await asyncio.sleep(0.05)
    assert len(runs) == count and svc._loop_task is None


async def test_stop_before_the_first_scan_never_scans(execution_db, monkeypatch):
    runs = []

    async def scan(**kw):
        runs.append(1)

    monkeypatch.setattr(svc, "scan_once", scan)
    svc.start(interval=10, first_delay=30)
    await svc.stop()
    assert runs == []


# ── everything together, on real detector output ─────────────────────────────

async def test_every_detector_produces_items_the_gate_and_the_catalog_accept(execution_db, tmp_path):
    """No stubbed detectors: a stopped job, a failing schedule, a page that changed and a
    folder that got a file all travel scan -> gate -> inbox. A key the catalog did not know
    would be rejected here as `unknown_key`."""
    from server.db.models import CompanionTask, ProactiveWatch, TaskRevision
    from tests.server.test_proactive_detectors import add_schedule

    workspace = tmp_path / "work"
    (workspace / "inbox").mkdir(parents=True)
    async with execution_db() as db:
        db.add(Setting(key="workspace_dir", value=str(workspace)))
        old = NOON - timedelta(hours=2)
        db.add(CompanionTask(id="job-e2e", owner_id="local", conversation_id="c-e2e", phase="waiting_user",
                             attempt_id="a", budget={}, privacy={"driver": {"kind": "background"}},
                             pause_reason="task_budget_exhausted", updated_at=old, created_at=old))
        db.add(TaskRevision(task_id="job-e2e", revision=1, spec={"instruction": "Compare two phones", "acceptance": []}))
        await add_schedule(db, "Weekly digest", failures=3, paused="3 failures in a row")
        db.add(ProactiveWatch(id=1, kind="web", target="https://example.com/p", label="Pricing", interval_s=1800,
                              enabled=True, created_at=NOON - timedelta(days=2),
                              snapshot={"text": PAGE},
                              last_checked_at=NOON - timedelta(hours=3)))
        db.add(ProactiveWatch(id=2, kind="folder", target=str(workspace / "inbox"), label="Inbox", interval_s=1800,
                              enabled=True, created_at=NOON - timedelta(days=2), snapshot={"names": []},
                              last_checked_at=NOON - timedelta(hours=3)))
        await db.commit()
    (workspace / "inbox" / "invoice.pdf").write_text("x")
    page = PAGE.replace("Line 3 of the pricing page", "Line three was rewritten by the vendor").replace(
        "Line 7 of the pricing page", "Line seven was rewritten by the vendor")

    async def fetch(url):
        return page

    result = await svc.scan_once(now_utc=NOON, now_local=NOON, fetch=fetch)
    items = await rows(execution_db)
    assert result["rejected"] == {}, result["rejected"]
    assert sorted(i.kind for i in items) == ["folder_change", "job_followup", "scheduled_problem", "web_change"]
    assert {i.kind for i in items if i.goal} == {"folder_change", "job_followup", "scheduled_problem", "web_change"}
    job = next(i for i in items if i.kind == "job_followup")
    assert job.conversation_id == "c-e2e" and "Compare two phones" in job.goal
    # The same scan again finds nothing new: items dedupe, baselines moved only after storing.
    again = await svc.scan_once(now_utc=NOON + timedelta(minutes=10), now_local=NOON + timedelta(minutes=10), fetch=fetch)
    assert again["created"] == [] and len(await rows(execution_db)) == 4


async def test_the_inbox_counts_cards_waiting_and_never_memory(execution_db):
    """0.1.55 §12: the badge counts what waits for a decision, not only proactive items. INB1/INB2
    (v0.1.64): neither a learned practice nor a memory proposal waits for an OK; they are listed in
    Memory, so the badge counts neither."""
    import asyncio

    from server.db.models import Lesson, MemoryProposal
    from server.services import approvals
    from server.services import proactive_service as svc
    async with execution_db() as db:
        db.add(MemoryProposal(kind="memory_v2", table_name="memory", reason="sensitive", status="pending"))
        db.add(MemoryProposal(kind="merge", table_name="notes", reason="dup", status="dismissed"))
        now = __import__("datetime").datetime.utcnow()
        db.add(Lesson(situation="s", advice="a", polarity="do", source="detour", status="proposed",
                      evidence={}, created_at=now, updated_at=now))
        await db.commit()
    approvals._reset_for_tests()
    pending = approvals.open_card("c", {"type": "propose_schedule", "call_id": "x1"}, broadcast=False)
    try:
        got = await svc.summary()
        assert got["approvals"] == 1 and "memory" not in got
    finally:
        pending.future.cancel()
        approvals.close_card(pending)
        await asyncio.sleep(0)
