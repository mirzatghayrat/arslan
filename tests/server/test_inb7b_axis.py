"""INB7-b (v0.1.64): a run's steps say when each one started, the run says when it ran and how it ended, and where a turn
came from is read from its own message."""
from __future__ import annotations

from datetime import datetime

from server.api.runs import run_origins
from server.db.models import ArslanMessage, Run, RunStep


def _run(conversation_id: str, status: str, **kw) -> Run:
    return Run(**{"conversation_id": conversation_id, "spawn_name": "Arslan", "user_message": "x", "status": status, "kind": "host",
                  "task_tokens": 0, **kw})


async def test_each_step_says_when_it_started_and_the_run_says_when_it_ran(client):
    async with client.db_maker() as db:
        done = _run("c", "recorded", started_at=datetime(2026, 11, 1, 9, 0, 0), ended_at=datetime(2026, 11, 1, 9, 2, 30),
                    total_ms=150_000)
        running = _run("c", "recording", started_at=datetime(2026, 11, 1, 9, 5, 0))
        db.add_all([done, running])
        await db.flush()
        db.add_all([
            RunStep(run_id=done.id, seq=0, kind="tool_call", ref={"tool": "read_file", "ok": True}, detail={},
                    started_at=datetime(2026, 11, 1, 9, 0, 5)),
            RunStep(run_id=done.id, seq=1, kind="tool_call", ref={"tool": "run_command", "ok": False}, detail={},
                    started_at=datetime(2026, 11, 1, 9, 1, 40)),
            # A row written before steps kept their time: listed, with no place on the axis.
            RunStep(run_id=done.id, seq=2, kind="tool_call", ref={"tool": "list_dir", "ok": True}, detail={}),
        ])
        await db.commit()
        done_id, running_id = done.id, running.id
    body = (await client.get(f"/api/v1/runs/{done_id}/process")).json()
    assert (body["started_at"], body["ended_at"]) == ("2026-11-01T09:00:00Z", "2026-11-01T09:02:30Z")
    assert [(e["tool"], e["at"]) for e in body["entries"]] == [
        ("read_file", "2026-11-01T09:00:05Z"), ("run_command", "2026-11-01T09:01:40Z"), ("list_dir", None)]
    still = (await client.get(f"/api/v1/runs/{running_id}/process")).json()
    assert (still["started_at"], still["ended_at"], still["entries"]) == ("2026-11-01T09:05:00Z", None, [])


async def test_where_a_turn_came_from_is_still_its_own_message_when_many_turns_are_asked_about_at_once(client):
    """Progress asks about many runs at once, so the phone lookup reads each conversation once, not once per run
    (⓪Plan's review of PR 622, 8). Same answers as before: the turn's own message, skipping one read mid-turn (K9b tags it)."""
    async with client.db_maker() as db:
        runs = [_run(conv, "recorded", user_message=f"{conv}{i}") for conv, i in (("p", 1), ("p", 2), ("p", 3), ("q", 1))]
        db.add_all(runs)
        await db.flush()
        p1, p2, p3, q1 = (run.id for run in runs)
        db.add_all([
            ArslanMessage(conversation_id="p", role="user", content="from the phone", source="phone"),
            ArslanMessage(conversation_id="p", role="arslan", content="a", run_id=p1),
            ArslanMessage(conversation_id="p", role="user", content="typed"),
            ArslanMessage(conversation_id="p", role="user", content="read mid-turn", source="phone", run_id=p2),
            ArslanMessage(conversation_id="p", role="arslan", content="b", run_id=p2),
            ArslanMessage(conversation_id="p", role="user", content="from the phone again", source="phone"),
            ArslanMessage(conversation_id="p", role="arslan", content="c", run_id=p3),
            ArslanMessage(conversation_id="q", role="user", content="typed in q"),
            ArslanMessage(conversation_id="q", role="arslan", content="d", run_id=q1),
        ])
        await db.commit()
    async with client.db_maker() as db:
        found = await run_origins(db, [await db.get(Run, run_id) for run_id in (p1, p2, p3, q1)])
    origin = dict(zip(("p1", "p2", "p3", "q1"), (found[run_id] for run_id in (p1, p2, p3, q1))))
    assert origin == {"p1": "phone", "p2": "chat", "p3": "phone", "q1": "chat"}


async def test_process_says_how_a_run_ended_and_whether_it_kept_a_plan(client):
    """v0.1.66 plan card: a stopped run's card shows its unfinished items as not done; a planned turn opens with it."""
    async with client.db_maker() as db:
        stopped = _run("c", "cancelled")
        done = _run("c", "recorded")
        db.add_all([stopped, done])
        await db.flush()
        db.add(RunStep(run_id=done.id, seq=0, kind="tool_call", ref={"tool": "update_plan", "ok": True},
                       detail={"plan": [{"text": "a", "status": "done"}]}))
        await db.commit()
        stopped_id, done_id = stopped.id, done.id
    stopped_body = (await client.get(f"/api/v1/runs/{stopped_id}/process")).json()
    done_body = (await client.get(f"/api/v1/runs/{done_id}/process")).json()
    assert (stopped_body["ended"], done_body["ended"]) == ("stopped", "done")
    assert done_body["plan"] is True and stopped_body["plan"] is False
    assert done_body["entries"][0]["detail"]["items"] == [{"text": "a", "status": "done"}]
