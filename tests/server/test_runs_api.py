"""Tests for GET /api/v1/runs/{id}, the replay endpoint."""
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


async def test_the_score_views_are_gone(client):
    """v0.1.67: the run-score summary and the per-expert catalog and timeline went with the run scores.
    A path that is no route falls through to /runs/{run_id}, which refuses a non-number."""
    for view in ("summary", "catalog", "timeline"):
        assert (await client.get(f"/api/v1/runs/{view}")).status_code == 422, view
    assert (await client.get("/api/v1/runs/vitals")).status_code == 200
