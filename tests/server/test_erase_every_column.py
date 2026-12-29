"""Every text column of every table that names a run, a task or a conversation is, after "erase details", either rid of the
run's texts or on the list below with the reason it stays. A column added later is on neither: this fails until someone
decides. These rows name their run; what the writers really write is looked through the same way, with `held` and `stays`, in
test_erase_what_a_run_started, where a writer that leaves the run out shows."""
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
TIES = {"run_id", "source_run_id", "conversation_id", "task_id", "job_id", "message_id", "step_id"}
TABLES = Base.metadata.tables.values()
OWNERS = {"runs", "run_steps", "companion_tasks", "task_attempts", "task_actions", "scheduled_tasks", "arslan_messages"}

#: Why a column stays, and which do. Each by its own name: a new column of a name listed here is decided on too.
STAYS = {
    "what the user typed":
        "runs.user_message",
    "what the lists call a conversation, by the user or by Arslan from its first message":
        "conversation_titles.title",
    "the answer the chat shows":
        "runs.final_output",
    "which memories a turn was given, by id":
        "context_receipts.receipt",
    "an id, or the name of a model or a tool":
        "action_grants.action_id,attempt_id,confirmation_ref,connection_id,id,owner_id,project_id,task_id "
        "app_events.conversation_id,ref approval_events.conversation_id,job_id,run_id arslan_messages.conversation_id arslan_summaries.conversation_id "
        "companion_tasks.attempt_id,checkpoint_id,conversation_id,id,owner_id,project_id "
        "context_receipts.conversation_id,id,owner_id,run_id,task_id conversation_events.conversation_id "
        "conversation_models.conversation_id,model conversation_seen.conversation_id conversation_titles.conversation_id distilled_sessions.conversation_id "
        "judgments.conversation_id,model,ref memory_proposals.conversation_id memory_reads.conversation_id "
        "permission_grants.call_id,conversation_id,task_id permission_rules.conversation_id "
        "proactive_items.conversation_id,job_id runs.conversation_id,model,provider,spawn_name "
        "scheduled_tasks.conversation_id ssh_audit.conversation_id task_actions.attempt_id,id,task_id,tool_key "
        "task_attempts.id,run_ids,task_id task_checkpoints.attempt_id,id,task_id task_events.attempt_id,task_id "
        "task_revisions.task_id usage_ledger.conversation_id,model,provider",
    "a code, a time, counts or places the program writes":
        "action_grants.action,diff_hash,target_hash app_events.kind,version,version_before,word approval_events.decided_by,decision,kind,mode,scope "
        "arslan_messages.came_in,job_outcome,pasted_at,role,source companion_tasks.budget,pause_reason,phase "
        "conversation_events.kind conversation_titles.by distilled_sessions.reason judgments.error,mode,outcome,point memory_proposals.kind,status,table_name "
        "permission_grants.kind permission_rules.kind proactive_items.fingerprint,kind,priority,status,title_key "
        "run_steps.kind runs.error_kind,execution_budget,kind,status scheduled_task_runs.outcome "
        "scheduled_tasks.cron,schedule_kind task_actions.effect,error_code,intent_hash,status task_attempts.status "
        "task_events.kind usage_ledger.scope",
}
#: Those SECURITY.md tells the user of, by its own words.
TOLD = {
    "summaries": "arslan_summaries.summary",
    "events": "conversation_events.ref,summary",
    "memories": "memory_proposals.target_entry_id,candidate,reason,provenance",
    "noticed items": "proactive_items.source_key,params,evidence,goal,criteria,diagnosis",
    "schedules with their prompts": "scheduled_tasks.name,prompt,target",
    "the text of a `/goal`, and the checks": "companion_tasks.privacy",
    "permissions you gave": "permission_grants.target permission_rules.target,label,created_from",
    "a task's results, checkpoints, events and evidence":
        "companion_tasks.results task_checkpoints.data task_events.payload task_actions.evidence",
    "commands run on other machines over SSH":
        "ssh_audit.node_name,host,username,command,error",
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
        table, columns = name.split(".")
        out |= {f"{table}.{column}" for column in columns.split(",")}
    return out


async def held(db, words: str) -> set[str]:
    """The text columns of these tables with `words` in a row, whatever run the row names, or none."""
    return {f"{table.name}.{column.name}" for table in _tables() for column in _texts(table)
            if words in str((await db.execute(select(column))).scalars().all())}


def stays() -> set[str]:
    return set().union(*map(_listed, (*STAYS.values(), *TOLD.values())))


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
        "scheduled_tasks": [{"id": 1, "paused_reason": f"连续失败 3 次:{WORDS}"}],
        "task_actions": [{"effect": "read", "status": "succeeded"}],
    }


@pytest.mark.parametrize("how", ["one", "all"])
async def test_every_text_column_is_erased_or_stays_for_a_reason(client, how):
    run, task = 1, f"job-by-run9-{uuid.uuid4()}"
    given, tables = _given(run, task), _tables()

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
    async with client.db_maker() as db:
        before = await held(db, WORDS)
    everything = {f"{table.name}.{column.name}" for table in tables for column in _texts(table)}
    assert stays() - everything == set(), "no such column of these tables"
    assert everything - before - stays() == set(), "the test puts no words there, so it must say why it stays"
    assert (await client.post("/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{run}/redact")).status_code == 200
    async with client.db_maker() as db:
        after = await held(db, WORDS)
    assert after - stays() == set(), "an erase leaves these: clear them, or say why they stay"
    assert (before - after) & stays() == set(), "these are erased: they are not on the list"


def test_the_user_is_told_of_every_text_that_stays():
    told = re.search(r'### What "Erase details" removes\n+(.+?)\n#', Path("SECURITY.md").read_text(), re.S)[1]
    assert [words for words in TOLD if words not in told] == []
