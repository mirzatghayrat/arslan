"""INB7-c2 (v0.1.64): where a run came from when a scheduled task fired it, and the phone's own reads (/phone/runs). The
chips over the runs list that this file was written for are gone with the list."""
from __future__ import annotations

from server.api.runs import run_origins
from server.db.models import ArslanMessage, Run, ScheduledTask, ScheduledTaskRun
from server.services import approvals


def _run(conversation_id: str, status: str = "recorded", **kw) -> Run:
    return Run(**{"conversation_id": conversation_id, "spawn_name": "Arslan", "user_message": "x", "status": status,
                  "kind": "host", "task_tokens": 0, **kw})


async def _seed(client) -> dict[str, int]:
    """A typed chat run, a failed one, a scheduled fire, a run waiting on a card, one running with none, and three turns sent from the phone into one
    conversation, between two typed ones there."""
    async with client.db_maker() as db:
        named = {"typed": _run("c", user_message="typed"), "failed": _run("c", "failed", user_message="failed"),
                 "fire": _run("scheduled-4", kind="scheduled", user_message="fire"),
                 "asking": _run("asking", "recording", user_message="asking"),
                 "busy": _run("c", "recording", user_message="busy"),            # running, no card: not waiting on you
                 "asked": _run("asking", user_message="asked")}                   # ended, in the asking conversation
        # Since C1 (0.1.63) a fire is a host turn in the task's conversation, linked only by scheduled_task_runs.run_id
        # (⓪Plan's review of PR 627).
        named["c1fire"] = _run("scheduled-5", user_message="c1fire")
        db.add_all(named.values())
        await db.flush()
        task = ScheduledTask(name="digest", prompt="sum up", schedule_kind="interval", interval_s=86_400)
        db.add(task)
        await db.flush()
        db.add_all([ScheduledTaskRun(task_id=task.id, run_id=named["c1fire"].id, outcome="ok"),
                    ScheduledTaskRun(task_id=task.id, run_id=None, outcome="skipped_overlap")])
        for i in range(5):
            run = _run("p", user_message=f"p{i}")
            db.add(run)
            await db.flush()
            named[f"p{i}"] = run
            phone = i in (0, 2, 4)
            db.add_all([ArslanMessage(conversation_id="p", role="user", content=f"ask {i}", source="phone" if phone else None),
                        ArslanMessage(conversation_id="p", role="arslan", content=f"answer {i}", run_id=run.id)])
        await db.commit()
        return {name: run.id for name, run in named.items()}


async def test_a_c1_fire_is_listed_as_scheduled(client):
    ids = await _seed(client)
    async with client.db_maker() as db:
        origin = await run_origins(db, [await db.get(Run, ids[name]) for name in ("c1fire", "fire", "typed")])
    assert [origin[ids[name]] for name in ("c1fire", "fire", "typed")] == ["scheduled", "scheduled", "chat"]


async def test_the_phones_own_run_read_is_unchanged(client, monkeypatch):
    """⓪Plan: the chips must leave /phone/runs and the Bridge's shapes alone. The keys the Bridge reads are pinned here."""
    monkeypatch.setattr(approvals, "all_pending", lambda: [])
    ids = await _seed(client)
    body = (await client.get(f"/api/v1/phone/runs/{ids['p0']}")).json()
    assert sorted(body) == PHONE_RUN_KEYS
    assert (await client.get(f"/api/v1/phone/runs/{ids['p0']}", params={"origin": "phone", "outcome": "failed"})).json() == body


PHONE_RUN_KEYS = sorted(["run_id", "conversation_id", "title", "state", "started_at", "duration_ms", "total", "steps", "files"])
