"""Tests for GET /api/v1/runs and /runs/{id} — the run list and replay endpoints."""
from __future__ import annotations


from server.db.models import Run, RunStep


async def test_get_run_returns_steps_and_no_score(client):
    async with client.db_maker() as db:
        run = Run(conversation_id="c1", spawn_name="Mermer", user_message="x",
                  status="scored", task_tokens=42, total_ms=1500)
        db.add(run)
        await db.commit()
        await db.refresh(run)
        db.add(RunStep(run_id=run.id, seq=0, kind="route", ref={"spawn_name": "Mermer"},
                       detail={}, duration_ms=80))
        await db.commit()
        run_id = run.id

    resp = await client.get(f"/api/v1/runs/{run_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["run"]["status"] == "scored"
    assert body["steps"][0]["kind"] == "route"
    # v0.1.67: the run-score display is gone (nothing has written a score since C7c-5a).
    assert "evaluations" not in body
    assert {"overall_score", "overall_badge", "spawn_id"}.isdisjoint(body["run"])


async def test_get_run_carries_final_output(client):
    """M4 final review I-1: a scheduled run's deliverable is read via the
    Diagnostics → history → RunReplay chain, so the detail endpoint must expose
    final_output (null for plain live runs — they never persist it)."""
    async with client.db_maker() as db:
        sched = Run(conversation_id="scheduled-1", spawn_name="M", user_message="晚报",
                    status="recorded", task_tokens=0, kind="scheduled",
                    final_output="完整交付物全文")
        live = Run(conversation_id="c1", spawn_name="M", user_message="x",
                   status="recorded", task_tokens=0)
        db.add_all([sched, live])
        await db.commit()
        await db.refresh(sched)
        await db.refresh(live)
        sched_id, live_id = sched.id, live.id

    body = (await client.get(f"/api/v1/runs/{sched_id}")).json()
    assert body["run"]["final_output"] == "完整交付物全文"
    body = (await client.get(f"/api/v1/runs/{live_id}")).json()
    assert body["run"]["final_output"] is None


async def test_get_missing_run_404(client):
    resp = await client.get("/api/v1/runs/9999")
    assert resp.status_code == 404


async def test_list_runs_returns_recent_desc_and_filters(client):
    async with client.db_maker() as db:
        await db.flush()
        for i, sid in enumerate([1, 1, 2]):
            db.add(Run(conversation_id="c", spawn_name=f"S{sid}",
                       user_message=f"task {i}", status="scored", task_tokens=0,
                       total_ms=100))
        await db.commit()

    r = await client.get("/api/v1/runs")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 3
    assert body[0]["id"] > body[1]["id"]
    assert {"id", "spawn_name", "status", "total_ms", "user_message"} <= set(body[0])
    assert {"overall_score", "overall_badge", "spawn_id"}.isdisjoint(body[0])

    r3 = await client.get("/api/v1/runs", params={"limit": 1})
    assert len(r3.json()) == 1


async def test_list_runs_filters_by_conversation_id(client):
    async with client.db_maker() as db:
        await db.flush()
        for conv, msg in [("c1", "a"), ("c1", "b"), ("c2", "c")]:
            db.add(Run(conversation_id=conv, spawn_name="S1",
                       user_message=msg, status="scored", task_tokens=0,
                       total_ms=100))
        await db.commit()

    r = await client.get("/api/v1/runs", params={"conversation_id": "c1"})
    assert r.status_code == 200
    assert sorted(item["user_message"] for item in r.json()) == ["a", "b"]

    # Unknown conversation → empty list, not an error.
    r2 = await client.get("/api/v1/runs", params={"conversation_id": "nope"})
    assert r2.json() == []

    # No filter → everything still comes back.
    assert len((await client.get("/api/v1/runs")).json()) == 3


async def test_list_runs_excludes_replay_runs(client):
    """FIX 5 (E2): GET /runs lists only kind='live' runs; replay runs are the gate's internal
    two-arm evidence and never surface in the list. get_run detail stays reachable for them."""
    async with client.db_maker() as db:
        await db.flush()
        live = Run(conversation_id="c", spawn_name="S1", user_message="live task",
                   status="scored", kind="live", epoch=1, task_tokens=0, total_ms=100)
        replay = Run(conversation_id="c", spawn_name="S1", user_message="replay arm",
                     status="replayed", kind="replay", epoch=1, task_tokens=0, total_ms=100)
        db.add_all([live, replay])
        await db.commit()
        await db.refresh(replay)
        replay_id = replay.id

    body = (await client.get("/api/v1/runs")).json()
    msgs = [item["user_message"] for item in body]
    assert "live task" in msgs
    assert "replay arm" not in msgs          # replay run excluded from the list

    # but the replay run's detail is still directly retrievable (card links into it)
    detail = await client.get(f"/api/v1/runs/{replay_id}")
    assert detail.status_code == 200
    assert detail.json()["run"]["user_message"] == "replay arm"


async def test_the_score_views_are_gone(client):
    """v0.1.67: the run-score summary and the per-expert catalog and timeline went with the run scores.
    A path that is no route falls through to /runs/{run_id}, which refuses a non-number."""
    for view in ("summary", "catalog", "timeline"):
        assert (await client.get(f"/api/v1/runs/{view}")).status_code == 422, view
    assert (await client.get("/api/v1/runs/vitals")).status_code == 200
