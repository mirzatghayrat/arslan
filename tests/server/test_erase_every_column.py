"""Every text column of every table that names a run, a task or a conversation is, after "erase details", either rid of the
run's texts or on the list below with the reason it stays. A column added later is on neither: this fails until someone
decides."""
import json
import re
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, insert, select

from server.db.models import Base
from server.orchestrator import turn_tools

WORDS = "ZzInventedzZ"
TIES = {"run_id", "source_run_id", "conversation_id", "task_id"}
TABLES = Base.metadata.tables.values()
OWNERS = {"runs", "companion_tasks", "task_attempts", "task_actions", "scheduled_tasks", "arslan_messages"}

#: Why a column stays, and which do.
STAYS = {
    "what the user typed": "runs.user_message",
    "the answer the chat shows": "runs.final_output",
    "which memories a turn was given, by id": "context_receipts.receipt",
    "an id, or the name of a model or a tool":
        "*.id *.owner_id *.conversation_id *.run_id *.task_id *.attempt_id *.project_id *.checkpoint_id *.model *.provider "
        "approval_events.job_id proactive_items.job_id judgments.ref permission_grants.call_id runs.spawn_name task_attempts.run_ids "
        "task_actions.tool_key action_grants.connection_id action_grants.action_id action_grants.confirmation_ref",
    "a code, a time or counts the program writes":
        "*.kind *.status *.outcome *.mode approval_events.decided_by approval_events.decision approval_events.scope "
        "arslan_messages.role arslan_messages.job_outcome arslan_messages.source companion_tasks.phase companion_tasks.budget "
        "companion_tasks.privacy companion_tasks.pause_reason distilled_sessions.reason judgments.point judgments.error "
        "memory_proposals.table_name proactive_items.fingerprint proactive_items.title_key proactive_items.priority runs.error_kind "
        "runs.execution_budget scheduled_tasks.schedule_kind scheduled_tasks.cron task_actions.effect task_actions.error_code "
        "task_actions.intent_hash usage_ledger.scope action_grants.action action_grants.target_hash action_grants.diff_hash",
}
#: Those SECURITY.md tells the user of, by its own words.
TOLD = {
    "summaries": "arslan_summaries.summary",
    "events": "conversation_events.ref conversation_events.summary",
    "memories": "memory_proposals.target_entry_id memory_proposals.candidate memory_proposals.reason memory_proposals.provenance",
    "noticed items": "proactive_items.source_key proactive_items.params proactive_items.evidence proactive_items.goal "
                     "proactive_items.criteria proactive_items.diagnosis",
    "schedules": "scheduled_tasks.name scheduled_tasks.prompt scheduled_tasks.target scheduled_tasks.paused_reason",
    "permissions you gave": "permission_grants.target permission_rules.target permission_rules.label permission_rules.created_from",
    "a task's results, checkpoints, events and evidence":
        "companion_tasks.results task_checkpoints.data task_events.payload task_actions.evidence",
    "commands run on other machines over SSH":
        "ssh_audit.node_name ssh_audit.host ssh_audit.username ssh_audit.command ssh_audit.error",
}


def _tables():
    found, before = {table.name for table in TABLES if TIES & set(table.c.keys())}, None
    while found != before:
        before = set(found)
        found |= {table.name for table in TABLES
                  if {key.column.table.name for key in table.foreign_keys} & OWNERS}
    return [table for table in TABLES if table.name in found]


def _texts(table):
    return [column for column in table.c if isinstance(column.type, (String, JSON))]


def _listed(names: str) -> set[str]:
    out = set()
    for name in names.split():
        table, column = name.split(".")
        found = {f"{one.name}.{column}" for one in _tables() if table in ("*", one.name) and column in one.c}
        assert found, f"{name} is no column of these tables"
        out |= found
    return out


def _row(table, given: dict) -> dict:
    """A row with the words in every text column but those given."""
    row = {}
    for column in table.c:
        kind = next(kind for kind in (JSON, String, Boolean, DateTime, Integer, Float) if isinstance(column.type, kind))
        if column.name in given:
            row[column.name] = given[column.name]
        elif kind in (JSON, String):
            row[column.name] = {"x": [WORDS]} if kind is JSON else WORDS
        elif not column.nullable and column.name != "id":
            row[column.name] = {Boolean: False, DateTime: datetime.utcnow(), Integer: 1, Float: 1.0}[kind]
    return row


def _given(run: int, task: str) -> dict[str, list[dict]]:
    """The rows of a finished job's run, where a value has a form of its own; every other table gets one of only words."""
    said = {"run_id": run, "conversation_id": "c", "role": "arslan", "source": None}
    alone = said | {"run_id": None, "tool_results": None, "native_turn": None, "native_receipt": None}      # no answer of the run
    check = {"id": "criterion-1", "description": WORDS, "evaluator": "deterministic", "critical": False,
             "rule": {"kind": "file_saved", "target": WORDS}}
    note = json.dumps({"id": "b1", "run_id": run, "command": WORDS, "log": WORDS})
    return {
        "runs": [{"id": run, "status": "completed", "conversation_id": "c", "final_output": "Done.", "user_message": "typed"}],
        "arslan_messages": [
            {**alone, "id": 1, "role": "user", "content": "typed", "display_content": None, "background_end": None},
            {**said, "id": 2, "content": f"Done.\n\n{turn_tools.OPEN}\n- run_command command={WORDS}: ok\n{turn_tools.CLOSE}",
             "display_content": "Done.", "background_end": None}, {**alone, "id": 3, "background_end": note}],
        "companion_tasks": [{"id": task, "conversation_id": "c", "project_id": None, "privacy": {"driver": {"kind": "background"}}}],
        "task_attempts": [{"task_id": task, "run_ids": [run]}],
        "task_revisions": [{"task_id": task, "spec": {"instruction": WORDS, "acceptance": [check]}}],
        "approval_events": [{"run_id": f"run:{run}"}],
        "scheduled_tasks": [{"id": 1}],
        "task_actions": [{"effect": "read", "status": "succeeded"}],
    }


@pytest.mark.parametrize("how", ["one", "all"])
async def test_every_text_column_is_erased_or_stays_for_a_reason(client, how):
    run, task = 1, f"job-by-run9-{uuid.uuid4()}"
    given, tables = _given(run, task), _tables()

    async def held() -> set[str]:
        async with client.db_maker() as db:
            return {f"{table.name}.{column.name}" for table in tables for column in _texts(table)
                    if WORDS in str((await db.execute(select(column))).scalars().all())}
    async with client.db_maker.kw["bind"].connect() as db:
        await db.execution_options(isolation_level="AUTOCOMMIT")
        for pragma in ("foreign_keys = OFF", "ignore_check_constraints = ON"):          # one row of words, tied by its run alone
            await db.exec_driver_sql(f"PRAGMA {pragma}")
        for table in tables:
            for row in given.get(table.name, [{}]):
                own = {name: value for name, value in (("run_id", run), ("task_id", 1)) if isinstance(
                    table.c[name].type if name in table.c else None, Integer)}
                await db.execute(insert(table).values(_row(table, own | row)))
        for pragma in ("foreign_keys = ON", "ignore_check_constraints = OFF"):
            await db.exec_driver_sql(f"PRAGMA {pragma}")
    before = await held()
    everything = {f"{table.name}.{column.name}" for table in tables for column in _texts(table)}
    stays = set().union(*map(_listed, (*STAYS.values(), *TOLD.values())))
    assert everything - before - stays == set(), "the test puts no words there, so it must say why it stays"
    assert (await client.post("/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{run}/redact")).status_code == 200
    after = await held()
    assert after - stays == set(), "an erase leaves these: clear them, or say why they stay"
    assert (before - after) & stays == set(), "these are erased: they are not on the list"


def test_the_user_is_told_of_every_text_that_stays():
    told = re.search(r'### What "Erase details" removes\n+(.+?)\n#', Path("SECURITY.md").read_text(), re.S)[1]
    assert [words for words in TOLD if words not in told] == []
