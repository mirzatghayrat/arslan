"""Tests for GET /api/v1/runs/anomalies — deterministic threshold rules (Task 3 of the
agent diagnosis dashboard plan)."""
from __future__ import annotations

import re

from server.db.models import Run


async def test_anomalies_flags_high_error(client):
    async with client.db_maker() as db:
        await db.flush()
        # 4 runs, 2 errored (50% > ERR_RED=0.15).
        runs = []
        for i in range(4):
            r = Run(
                conversation_id="c", spawn_name="Bad",
                user_message=f"bad {i}", status="scored", task_tokens=100,
                total_ms=500 + i * 10,
                error_kind="timeout" if i < 2 else None,
            )
            db.add(r)
            runs.append(r)
        await db.commit()

    resp = await client.get("/api/v1/runs/anomalies", params={"range": "all"})
    assert resp.status_code == 200
    out = resp.json()

    assert [(a["kind"], a["severity"], a["spawn_name"]) for a in out] == [("error_rate", "red", "Bad")]
    assert all({"severity", "kind", "spawn_name", "title_key", "params"} <= set(a) for a in out)
    # Discriminating: `title_key` merely EXISTING would still pass if a rule
    # went back to putting an assembled Chinese sentence in it. What must hold
    # is that it is a key — the server does not know the reader's language.
    cjk = re.compile(r"[\u4e00-\u9fff]")
    for a in out:
        assert not cjk.search(a["title_key"]), a["title_key"]
        assert not cjk.search(a.get("detail_key") or "")
        assert isinstance(a["params"], dict)  # the numbers travel beside the key


async def test_anomalies_empty_when_healthy(client):
    async with client.db_maker() as db:
        await db.flush()
        for i in range(3):
            db.add(Run(
                conversation_id="c", spawn_name="Good",
                user_message=f"good {i}", status="scored", task_tokens=50,
                total_ms=200 + i * 10,
                error_kind=None,
            ))
        await db.commit()

    resp = await client.get("/api/v1/runs/anomalies", params={"range": "all"})
    assert resp.status_code == 200
    assert resp.json() == []
