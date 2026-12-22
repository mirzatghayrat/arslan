"""Erasing a run's details (one run, all, the retention sweep) takes the texts of its cards too, and holds for a run
that is still going. What was decided stays: the kind, the answer, its scope and its times."""
import asyncio
import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import inspect, select

from server.db.models import ApprovalEvent, ArslanMessage, PermissionGrant, Run, RunStep
from server.orchestrator import run_trace
from server.services import permission_store, permissions, personal_context, progress, run_redact, run_recorder

WORDS = "Invented"                               # in every text below, and in nothing an erase leaves
KEPT = ("id", "created_at", "conversation_id", "job_id", "run_id", "kind", "mode", "decided_by", "decision", "scope",
        "rule_id", "grant_id", "wait_ms")
AWAY = {"decided_by": "away", "decision": "expired"}


async def _add(client, *rows):
    async with client.db_maker() as db:
        db.add_all(rows)
        await db.commit()
        return rows[0].id


async def _run(client, *, days_ago=0, status="completed"):
    at = datetime.utcnow() - timedelta(days=days_ago)
    return await _add(client, Run(conversation_id="c", kind="host", user_message="hi", started_at=at, created_at=at, status=status))


def _card(run_id, **fields):
    return ApprovalEvent(**{
        "created_at": datetime.utcnow(), "conversation_id": "c", "run_id": run_id and f"run:{run_id}", "kind": "command",
        "target": f"text:deploy {WORDS}", "detail": f"deploy {WORDS}", "mode": "ask", "decided_by": "user", "decision": "allow",
        "scope": "once", "wait_ms": 5, "reviewer": {"why": WORDS},
        "extra": {"label": WORDS, "items": [{"step": WORDS}], "always": [["app", WORDS, WORDS]]}, **fields})


async def _cards(client) -> list[ApprovalEvent]:
    async with client.db_maker() as db:
        return list((await db.execute(select(ApprovalEvent).order_by(ApprovalEvent.id))).scalars())


def _all_of(row) -> dict:
    return {column.key: getattr(row, column.key) for column in inspect(type(row)).columns}


async def _erase(client, how, run_id):
    if how == "sweep":
        await run_redact.sweep(30)
    else:
        path = "/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{run_id}/redact"
        assert (await client.post(path)).status_code == 200


# -- the cards ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["one", "all", "sweep"])
async def test_an_erase_takes_the_texts_of_the_runs_cards_and_leaves_what_was_decided(client, how):
    old, new = await _run(client, days_ago=40), await _run(client)
    mine = await _add(client, _card(old), _card(old, kind="network", target=f"network:{WORDS}.example"),
                      _card(old, target="", detail=""))
    other = await _add(client, _card(new))
    alone = await _add(client, _card(None, created_at=datetime.utcnow() - timedelta(days=40)))     # of no run
    before = {row.id: _all_of(row) for row in await _cards(client)}
    await _erase(client, how, old)
    after = {row.id: _all_of(row) for row in await _cards(client)}
    erased = {"one": {mine, mine + 1, mine + 2}, "all": set(before), "sweep": {mine, mine + 1, mine + 2, alone}}[how]
    for row_id, row in after.items():
        assert {key: row[key] for key in KEPT} == {key: before[row_id][key] for key in KEPT}
        if row_id in erased:
            assert (row["target"], row["detail"], row["extra"], row["reviewer"]) == ("", "", None, None)
        else:
            assert row == before[row_id]
    assert (other in erased) == (how == "all")
    await _erase(client, how, old)
    assert {row.id: _all_of(row) for row in await _cards(client)} == after


async def test_an_erased_refusal_is_listed_nowhere_and_allows_nothing(client):
    """Its "Always" set and its sites were its text: neither button has anything left to store, and an entry left out
    because it is allowed by now doesn't come back."""
    run = await _run(client)
    await _add(client, ArslanMessage(conversation_id="c", role="user", content="hi"))
    app = await _add(client, _card(run, **AWAY, kind="app", target="com.example.notes",
                                   extra={"always": [["app", "com.example.notes", "Notes"]]}))
    site = await _add(client, _card(run, **AWAY, kind="network", target="network:files.example", extra=None))
    assert {entry["id"] for entry in (await client.get("/api/v1/approvals/refused")).json()} == {app, site}
    async with client.db_maker() as db:
        assert await progress.waiting_reasons(db) == {"c": "away"}
        await permission_store.add_rule(db, "app", "com.example.notes", label="Notes")
        await db.commit()
    assert [entry["id"] for entry in (await client.get("/api/v1/approvals/refused")).json()] == [site]
    await _erase(client, "one", run)
    assert (await client.get("/api/v1/approvals/refused")).json() == []
    async with client.db_maker() as db:
        assert await progress.waiting_reasons(db) == {}
    always = await client.post("/api/v1/permissions/rules", json={"refused_id": app})
    here = await client.post("/api/v1/permissions/grants", json={"refused_id": site})
    assert [(got.status_code, got.json()["detail"]["code"]) for got in (always, here)] == [(409, "no_always"), (409, "no_site")]
    async with client.db_maker() as db:
        assert len(await permission_store.list_rules(db)) == 1 and await permission_store.list_conversation_grants(db) == []


async def test_a_yes_given_for_the_conversation_or_always_still_answers_and_keeps_its_name(client):
    """Both are rows of their own, which no erase touches. Settings names an app by the card that allowed it."""
    run = await _run(client)
    grant = PermissionGrant(conversation_id="c", task_id="", kind="app", target="com.example.mail")
    await _add(client, ArslanMessage(conversation_id="c", role="user", content="hi"))
    grant_id = await _add(client, grant)
    item = {"app": "Mail", "bundle_id": "com.example.mail", "step": WORDS}
    await _add(client, _card(run, kind="app", target="com.example.mail", grant_id=grant_id, extra={"items": [item], "label": WORDS}))
    async with client.db_maker() as db:
        await permission_store.add_rule(db, "app", "com.example.notes", label="Notes")
        await db.commit()
    await _erase(client, "all", run)
    assert (await _cards(client))[0].extra == {"items": [{"app": "Mail", "bundle_id": "com.example.mail"}]}
    assert [one["name"] for one in (await client.get("/api/v1/permissions/grants")).json()] == ["Mail"]

    async def never(frame):
        raise AssertionError("no card")
    with permissions.asking_with(never):
        for target, by in (("com.example.mail", "grant"), ("com.example.notes", "rule")):
            found = await permissions.decide(permissions.Request(kind="app", target=target, title="Use it?"), permissions.Context("c"))
            assert (found.allowed, found.by) == (True, by)


# -- a run still going --------------------------------------------------------------------------------------------

async def _start() -> run_recorder.RunRecorder:
    recorder = await run_recorder.RunRecorder.start(conversation_id="c", spawn_name="Arslan", user_message="hi", kind="host")
    recorder._events = [
        (datetime.utcnow(), {"type": "tool_call", "tool": "web_search", "args_summary": "{}"}),
        (datetime.utcnow(), {"type": "tool_result", "tool": "web_search", "ok": True, "summary": "5 results"})]
    return recorder


async def _end(client, recorder, *, answered=True):
    answer = answered and await _add(client, ArslanMessage(conversation_id="c", role="assistant", content="done", tool_results=WORDS,
                                              native_turn=WORDS, native_receipt=WORDS))
    with run_trace.collecting():
        run_trace.record(tool="web_search", args={"query": WORDS}, result=WORDS, ok=True, error=None, ms=9)
        await recorder.finalize(summary_message_id=answer or None, full_output="done", system_prompt=WORDS, injected_kb=WORDS,
                                injected_kb_sources=[WORDS])


async def _texts(client, run_id) -> tuple[bool, bool, bool]:
    """Whether the run's own row, its step and its answer's kept copies still hold the words."""
    async with client.db_maker() as db:
        run = await db.get(Run, run_id)
        step = (await db.execute(select(RunStep).where(RunStep.run_id == run_id, RunStep.kind == "tool_call"))).scalars().one()
        answer = (await db.execute(select(ArslanMessage).where(ArslanMessage.run_id == run_id))).scalars().one_or_none()
        assert run.status == "completed" and step.ref["ok"] is True
        return tuple(row is not None and WORDS in json.dumps(_all_of(row), default=str) for row in (run, step, answer))


async def _ask(run_id):
    async def yes(frame):
        return {"approved": True, "scope": "once", "by": "inbox", "call_id": "k"}
    context = personal_context.TaskMemoryContext(task_id="t", run_id=f"run:{run_id}", conversation_id="c")
    with permissions.asking_with(yes), personal_context.bind(context):
        assert (await permissions.decide(permissions.Request(
            kind="command", target="unsandboxed:*", title="Run it?", detail=f"deploy {WORDS}", extra={"label": WORDS}),
            permissions.Context("c"))).allowed


@pytest.mark.parametrize("how", ["one", "all"])
async def test_an_erase_while_the_run_is_going_holds_for_all_it_writes_when_it_ends(client, how):
    recorder = await _start()
    await _ask(recorder.run_id)
    await _erase(client, how, recorder.run_id)
    await _ask(recorder.run_id)
    assert [(row.kind, row.detail, row.extra, row.decision, row.scope) for row in await _cards(client)] == [
        ("command", "", None, "allow", "once")] * 2
    await _end(client, recorder)
    assert await _texts(client, recorder.run_id) == (False, False, False)
    assert not run_redact.erased_going(recorder.run_id)


async def test_an_erase_holds_for_the_runs_it_was_asked_for_only(client):
    erased, other = await _start(), await _start()
    await _erase(client, "one", erased.run_id)
    await _ask(other.run_id)
    await _end(client, other)
    assert await _texts(client, other.run_id) == (True, True, True) and WORDS in (await _cards(client))[0].detail
    await _erase(client, "all", None)
    later = await _start()
    await _end(client, later)
    assert await _texts(client, later.run_id) == (True, True, True)


@pytest.mark.parametrize("answered", [True, False])
async def test_an_erase_at_the_moment_the_run_ends_misses_nothing(client, monkeypatch, answered):
    """The run has looked for an erase and is about to commit its steps: the erase waits for them."""
    recorder, erasing = await _start(), []
    look, commit = run_redact.erased_going, client.db_maker.class_.commit

    def looked(run_id):
        found = look(run_id)
        erasing.append(asyncio.create_task(run_redact.redact_run(run_id)))
        return found

    async def slowly(db):
        if len(erasing) == 1 and not erasing[0].done():
            await asyncio.sleep(0.3)
        await commit(db)
    monkeypatch.setattr(run_redact, "erased_going", looked)
    monkeypatch.setattr(client.db_maker.class_, "commit", slowly)
    await _end(client, recorder, answered=answered)
    await asyncio.gather(*erasing)
    assert len(erasing) == 1 and await _texts(client, recorder.run_id) == (False, False, False)
