"""0.1.58 §7: where each run came from, and the judgments' paging."""
from __future__ import annotations

from datetime import datetime

from server.api.runs import run_origins
from server.db.models import ArslanMessage, Judgment, Run


async def _runs(client, *rows):
    async with client.db_maker() as db:
        objs = [Run(conversation_id=r.get("conv", "c"), spawn_name=r.get("name", "Arslan"),
                    user_message=r.get("msg", "x"), status="recorded", kind=r.get("kind", "host"),
                    task_tokens=r.get("tokens", 0), total_ms=100, model=r.get("model"),
                    created_at=r.get("at", datetime.utcnow())) for r in rows]
        db.add_all(objs)
        await db.commit()
        for o in objs:
            await db.refresh(o)
        return [o.id for o in objs]


async def _origins(client, ids: dict[str, int]) -> dict[str, str]:
    async with client.db_maker() as db:
        found = await run_origins(db, [await db.get(Run, run_id) for run_id in ids.values()])
    return {name: found[run_id] for name, run_id in ids.items()}


async def test_origin_of_each_run(client):
    chat, job, sched, browser, phone = await _runs(
        client, {"msg": "chat"}, {"msg": "job"}, {"msg": "sched", "kind": "scheduled"},
        {"msg": "browser", "name": "Browser preview"}, {"msg": "phone", "conv": "p"})
    async with client.db_maker() as db:
        db.add_all([
            ArslanMessage(conversation_id="c", role="user", content="chat"),
            ArslanMessage(conversation_id="c", role="arslan", content="a", run_id=chat),
            ArslanMessage(conversation_id="c", role="arslan", content="done", run_id=job, job_outcome="done"),
            ArslanMessage(conversation_id="p", role="user", content="from phone", source="phone"),
            ArslanMessage(conversation_id="p", role="arslan", content="a", run_id=phone),
        ])
        await db.commit()
    origin = await _origins(client, {"chat": chat, "job": job, "sched": sched, "browser": browser, "phone": phone})
    assert origin == {"chat": "chat", "job": "job", "sched": "scheduled", "browser": "browser", "phone": "phone"}


async def test_phone_origin_is_the_turns_own_message(client):
    """A conversation that once had a phone message: a later turn typed in the window is chat."""
    first, second = await _runs(client, {"msg": "first", "conv": "p"}, {"msg": "second", "conv": "p"})
    async with client.db_maker() as db:
        db.add_all([
            ArslanMessage(conversation_id="p", role="user", content="from phone", source="phone"),
            ArslanMessage(conversation_id="p", role="arslan", content="a", run_id=first),
            ArslanMessage(conversation_id="p", role="user", content="typed"),
            ArslanMessage(conversation_id="p", role="arslan", content="b", run_id=second),
        ])
        await db.commit()
    origin = await _origins(client, {"first": first, "second": second})
    assert origin == {"first": "phone", "second": "chat"}


async def test_judgments_page_back_by_id(client):
    async with client.db_maker() as db:
        rows = [Judgment(point="memory.worth", mode="shadow", state={}, state_hash="h") for _ in range(5)]
        db.add_all(rows)
        await db.commit()
        ids = sorted(r.id for r in rows)
    first = (await client.get("/api/v1/judgments", params={"limit": 2})).json()["items"]
    assert [r["id"] for r in first] == [ids[4], ids[3]]
    rest = (await client.get("/api/v1/judgments", params={"limit": 10, "before_id": ids[3]})).json()["items"]
    assert [r["id"] for r in rest] == [ids[2], ids[1], ids[0]]
