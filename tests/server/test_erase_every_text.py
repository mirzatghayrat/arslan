"""The user's "erase details": afterwards no text of the run's tools or cards can be read back by any read path, nor found
in the database's files, and its saved long outputs are gone. The retention sweep stays weaker (`run_redact.sweep`)."""
import asyncio
import contextlib
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from server.db.models import ApprovalEvent, ArslanMessage, Judgment, Run, RunStep, SshAudit, TrashedItem
from server.orchestrator import turn_tools
from server.services import (background_tasks, desktop_status, execution_context, hands_service, lessons, look_diff, run_redact,
                             run_recorder, settings_service, tool_outputs, turn_undo)

WORDS = "ZzInventedzZ"                          # in every text of the run's tools and cards, and in nothing that stays
AT = datetime(2026, 1, 5, 12)
NONE = {"started": {"ended": 0, "going": 0, "older_unknown": False}}
BLOCK = turn_tools.block([
    {"tool": "run_command", "args": {"command": WORDS}, "result": {"ok": False, "exit_code": 1, "error": WORDS}},
    {"tool": "run_command", "args": {"command": f"ls {WORDS}"}, "result": {"ok": True, "full_output_path": f"/{WORDS}"}},
    {"tool": "list_dir", "args": {"path": f"/{WORDS}"}, "result": {"ok": True, "entries": [f"{WORDS}\u2028: ok"]}},
    {"tool": "web_extract", "args": {"url": f"https://{WORDS}.example/a: failed: b"}, "result": {"ok": True, "text": WORDS}},
    {"tool": "read_file", "args": {"path": WORDS}, "result": {"ok": False, "error": WORDS}}], outside=True)


@pytest.fixture(autouse=True)
def _data(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    for module in (background_tasks, desktop_status):
        module._reset_for_tests()
    yield
    for module in (background_tasks, desktop_status):
        module._reset_for_tests()


async def _add(client, *rows):
    async with client.db_maker() as db:
        db.add_all(rows)
        await db.commit()
        return rows[0].id


def _step(run_id, seq, tool, *, ok=True, kind="tool_call", ref=None, **detail):
    args = json.dumps({"command": WORDS, "path": WORDS, "query": WORDS, "why": WORDS, "key": WORDS, "old_string": WORDS})
    raw = json.dumps({"ok": ok, "error": WORDS, "stdout": WORDS, "stderr": WORDS, "path": WORDS, "summary": WORDS})
    review = {"kind": {"run_command": "command", "edit_file": "edit"}.get(tool, "other"), "command": WORDS, "path": WORDS,
              "old": "", "new": WORDS, "lines": [WORDS], "exit": 1, "added": 1, "removed": 0}
    return RunStep(run_id=run_id, seq=seq, kind=kind, ref={"tool": tool, "ok": ok, "sandbox_denied": not ok} if ref is None else ref,
                   started_at=AT, ended_at=AT + timedelta(seconds=2), duration_ms=2000, detail={
                       "args_summary": args, "args_full": args, "result_raw": raw, "summary": WORDS, "error": WORDS,
                       "narration": WORDS, "plan": [{"text": WORDS, "status": "done"}], "paths": [WORDS], "target": WORDS,
                       "review": review, "a_field_of_a_later_version": WORDS, "card_wait_ms": 7, "call": seq + 1,
                       "ran": {"started": 1.0, "ended": 2.5}, **detail})


async def _seed(client, conversation="c", *, days_ago=0, answer="The answer.") -> int:
    at = datetime.utcnow() - timedelta(days=days_ago, minutes=5)
    run_id = await _add(client, Run(
        conversation_id=conversation, kind="host", user_message="The question.", started_at=at, created_at=at, ended_at=at,
        status="failed", error_kind="HostError", error_text=WORDS, final_output=answer, system_prompt=WORDS, injected_kb=WORDS,
        injected_kb_sources=[WORDS], model="m", tokens_in=3, tokens_out=4, total_ms=9, read_outside=True))
    steps = [_step(run_id, seq, tool, ok=seq != 1) for seq, tool in enumerate(
        ("run_command", "run_command", "edit_file", "write_file", "web_search", "update_plan", "read_skill", "mcp_1_find", "ssh_run"))]
    await _add(client, *steps, _step(run_id, 9, "", kind="note", ref={}), _step(run_id, 10, "", kind="escalation", ref={
        "kind": "data", "need": WORDS}, how=WORDS, detail=WORDS, why=WORDS), _step(run_id, 11, "", kind="dispatch", ref={
            "spawn_name": "Arslan"}, output_preview=WORDS), _step(run_id, 12, "send", ref={
                "tool": "send", "ok": False, "refused": f"said {WORDS}"}), _step(run_id, 13, "send", ref={
                    "tool": "send", "ok": False, "refused": "cut_off"}))
    task = background_tasks.Task(id=f"b{run_id}", conversation_id=conversation, command=WORDS, cwd="/", run_id=run_id,
                                 unattended=False, state="exited", exit_code=0, ended=time.time())
    with execution_context.bind_run(run_id):
        task.log.write(WORDS.encode())
        task.log.spill()
        task.log.close()
        tool_outputs.save(WORDS, label="web_search")
    background_tasks._tasks[task.id] = task
    await _add(client,
               ArslanMessage(conversation_id=conversation, role="user", content="The question.", timestamp=at),
               ArslanMessage(conversation_id=conversation, role="arslan", content=f"The answer.\n\n{BLOCK}",
                             display_content="The answer.", run_id=run_id, timestamp=at, tool_results=WORDS, native_turn=WORDS, native_receipt=WORDS),
               ArslanMessage(conversation_id=conversation, role="arslan", content=WORDS, display_content=WORDS, timestamp=at,
                             background_end=json.dumps(background_tasks.ended_record(task))))
    await _add(client, ApprovalEvent(created_at=datetime.utcnow(), conversation_id=conversation, run_id=f"run:{run_id}",
                                     kind="command", target=WORDS, detail=WORDS, extra={"label": WORDS}, reviewer={"why": WORDS},
                                     mode="ask", decided_by="away", decision="expired", scope="once"))
    await _add(client, Judgment(point="p", mode="shadow", state={"goal": WORDS}, state_hash=WORDS, verdict=True, probability=0.9,
                                ref="r", conversation_id=conversation, run_id=run_id))
    await _add(client, TrashedItem(run_id=run_id, path=f"/{WORDS}", trash_path=f"/.Trash/{WORDS}", inode="1", is_folder=False,
                                   confirmed=True, copy="none"))
    look_diff.since_last(conversation, WORDS, WORDS, {"role": "button", "name": WORDS})
    lessons.note_turn(conversation, [{"tool": "run_command", "args": {"command": WORDS}, "result": {"ok": True}}])
    desktop_status.push("turn_finished", conversation_id=conversation, title=WORDS, summary="The answer.", work="job")
    hands_service.trace({"target": WORDS, "minutes": 3, "run_id": run_id, "conversation": conversation, "job": None,
                         "app": WORDS, "bundle_id": WORDS, "op": "click", "outcome": "ok", "ms": 4})
    return run_id


async def _read(client, run_id, conversation="c") -> dict[str, str]:
    """Everything that reads a run back, by name: the API, the socket's history, the phone, what a model is told, the
    diagnostics, the MCP server."""
    from server.mcp_server import tools as mcp_tools
    from server.orchestrator import memory, turn_context_facts
    from server.services import capability_list, phone_details, self_status
    from server.ws.arslan import _history
    out = {}
    for path in (f"/runs/{run_id}", f"/runs/{run_id}/process", f"/runs/{run_id}/checkpoint", f"/runs/{run_id}/changes",
                 f"/runs/{run_id}/artifacts", "/runs", "/runs?chip=failed", "/runs/vitals", "/runs/counts", "/usage/summary",
                 f"/conversations/{conversation}/recap", f"/conversations/{conversation}/changes", "/conversations",
                 "/approvals/refused", "/approvals/pending", "/permissions/rules", "/permissions/grants", "/hands/trace",
                 f"/background-tasks?conversation_id={conversation}", "/phone/conversations", "/phone/status", "/phone/live",
                 f"/phone/conversations/{conversation}/history", f"/phone/runs/{run_id}", f"/phone/runs/{run_id}/files",
                 f"/runs/{run_id}/redact", f"/conversations/search?q={WORDS}", "/island/feed", "/background-jobs"):
        got = await client.get(f"/api/v1{path}")
        assert got.status_code < 500, (path, got.text)
        out[path] = got.text
    out["what the next turn is sent"] = json.dumps(await memory.assemble_working_context(conversation), default=str)
    out["the last look and what worked"] = f"{dict(look_diff._last)}{lessons._WORKED}"
    out["history"] = json.dumps(await _history(conversation), default=str)
    out["failed turn"] = str(await turn_context_facts.failed_turn(conversation, None))
    out["skills last used"] = str(await capability_list._last_used())
    out["mcp server"] = str(await mcp_tools.get_run_status(run_id))
    async with client.db_maker() as db:
        out["phone changes"] = str(await phone_details._changes(db, conversation))
        out["self status"] = str(await self_status._failures(db))
    return out


def _bytes_hold(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file() and WORDS.encode() in path.read_bytes())


@pytest.mark.parametrize("how", ["one", "all", "quit in one", "quit in all"])
async def test_no_piece_of_a_text_stays_in_the_search_index(client, monkeypatch, tmp_path, how):
    """The index keeps every three letters with their place, also of a text that is gone, until it merges them: from those a
    command could be put together again. What an earlier version deleted goes too."""
    from server.db.migrations.versions._0059_messages_fts import upgrade_sync
    engine = client.db_maker.kw["bind"]
    async with engine.begin() as conn:
        await conn.run_sync(upgrade_sync)
    run_id = await _seed(client)

    def held():
        return sorted({piece for piece in ("ωψξ", "ψξж", "ξжщ", "юэя") for path in tmp_path.rglob("*") if path.is_file()
                       and piece.encode() in path.read_bytes()})
    old = await _add(client, ArslanMessage(conversation_id="d", role="user", content="juni ЮЭЯ"))
    for number in range(40):
        await _add(client, ArslanMessage(conversation_id="d", role="user", content=f"the garden, part {number}"))
    async with client.db_maker() as db:
        (await db.get(ArslanMessage, old)).content = "changed"
        await db.commit()
    await _add(client, ArslanMessage(conversation_id="c", role="arslan", content="ran ΩψξЖЩ", background_end=json.dumps(
        {"id": "b1", "run_id": run_id, "command": "ΩψξЖЩ", "log": None})))
    assert {"юэя", "ψξж"} <= set(held())
    if how.startswith("quit"):
        async def quits(db):
            raise KeyboardInterrupt
        with monkeypatch.context() as cut, pytest.raises(KeyboardInterrupt):
            cut.setattr(run_redact.db_session, "drop_index_pieces", quits)
            await (run_redact.redact_all() if how.endswith("all") else run_redact.redact_run(run_id))
        assert held() != []
        await run_redact.tidy()                                                        # the next start
    else:
        await (run_redact.redact_all() if how == "all" else run_redact.redact_run(run_id))
    assert held() == []
    async with client.db_maker() as db:
        found = (await db.execute(text("SELECT count(*) FROM arslan_messages_fts WHERE arslan_messages_fts MATCH 'garden'"))).scalar()
        await db.execute(text("INSERT INTO arslan_messages_fts(arslan_messages_fts, rank) VALUES ('integrity-check', 1)"))
    assert found == 40


async def _deletes(client, conversation):
    assert (await client.delete(f"/api/v1/conversations/{conversation}")).status_code == 200


async def _takes_back(client, conversation):
    """An undo that takes the turn's messages out of the chat too, from the first one on."""
    async with client.db_maker() as db:
        first, last = (await db.execute(select(func.min(ArslanMessage.id), func.max(ArslanMessage.id)).where(
            ArslanMessage.conversation_id == conversation))).one()
        run = Run(conversation_id=conversation, kind="turn", status="ok", user_message="x")
        db.add(run)
        await db.flush()
        (await db.get(ArslanMessage, last)).run_id = run.id
        await db.commit()
        run_id = run.id
    await turn_undo._commit_take_back(run_id, last)
    async with client.db_maker() as db:
        assert await db.get(ArslanMessage, first) is None


@pytest.mark.parametrize("how", ["", "a quit right after it", "while an erase merges"])
@pytest.mark.parametrize("gone", [_deletes, _takes_back])
async def test_nor_of_a_message_that_was_deleted(client, monkeypatch, tmp_path, gone, how):
    """The next minute merges the index: the delete itself waits for nothing."""
    from server.db.migrations.versions._0059_messages_fts import upgrade_sync
    async with client.db_maker.kw["bind"].begin() as conn:
        await conn.run_sync(upgrade_sync)
    chat = f"chat of {tmp_path.name}"            # a deleted one's id is refused from then on
    merge, wait = run_redact.db_session.drop_index_pieces, tool_outputs.wait

    def held():
        return any("ψξж".encode() in path.read_bytes() for path in tmp_path.rglob("*") if path.is_file())
    for number in range(40):
        await _add(client, ArslanMessage(conversation_id="d", role="user", content=f"the garden, part {number}"))
    await _add(client, ArslanMessage(conversation_id=chat, role="user", content="said ΩψξЖЩ"))
    await _add(client, ArslanMessage(conversation_id=chat, role="arslan", content="heard ΩψξЖЩ"))
    if how.startswith("a quit"):
        marked = []

        def quits(runs):
            if marked:
                raise RuntimeError("quit")
            marked.append(wait(runs))
        with monkeypatch.context() as cut, pytest.raises(RuntimeError, match="quit"):
            cut.setattr(tool_outputs, "wait", quits)
            await gone(client, chat)
    elif how:
        async def merges(db):
            done = await merge(db)
            await gone(client, chat)
            return done
        wait({run_redact._INDEX})
        with monkeypatch.context() as now:
            now.setattr(run_redact.db_session, "drop_index_pieces", merges)
            await run_redact.tidy()
    else:
        await gone(client, chat)
    assert held()
    await run_redact.tidy()
    assert not held() and tool_outputs.waiting() == set()


async def test_a_merge_that_ends_while_messages_go_leaves_the_mark(client):
    with run_redact.messages_go():
        await run_redact.tidy()                 # it began before the delete was committed
        assert tool_outputs.waiting() == set()
    assert tool_outputs.waiting() == {run_redact._INDEX}


async def test_other_writers_get_their_turn_between_the_steps_of_the_merge(tmp_path):
    """Each step holds the lock for 0.28 s here, as on a busy machine. Who waits asks again only every 0.1 s, and gives up
    after 5 s; so with a short pause it finds the lock taken again and again."""
    path, waited = tmp_path / "locks.db", []
    with contextlib.closing(sqlite3.connect(path)) as made:
        made.execute("CREATE TABLE said (word)")

    def write():
        with contextlib.closing(sqlite3.connect(path, timeout=5)) as other:
            for _ in range(8):
                since = time.monotonic()
                with other:
                    other.execute("INSERT INTO said VALUES ('hello')")
                waited.append(time.monotonic() - since)
    with contextlib.closing(sqlite3.connect(path, isolation_level=None, timeout=5)) as merging:
        class Steps:
            """The merge's session: real locks, and as many steps as the writer needs."""
            changes = 0

            async def scalar(self, statement):
                self.changes += 5 if not writer.done() else 0
                return self.changes

            async def execute(self, statement, values):
                merging.execute("BEGIN IMMEDIATE")
                await asyncio.sleep(0.28)

            async def commit(self):
                merging.execute("COMMIT")
        writer = asyncio.create_task(asyncio.to_thread(write))
        assert await run_redact.db_session.drop_index_pieces(Steps())
        await writer
    assert len(waited) == 8 and max(waited) < 1.5


@pytest.mark.parametrize("why", ["locked", "damaged"])
@pytest.mark.parametrize("how", ["one", "all"])
async def test_an_index_that_cant_be_merged_is_not_told_as_erased_and_keeps_no_file(client, monkeypatch, how, why):
    from server.db.migrations.versions._0059_messages_fts import upgrade_sync
    async with client.db_maker.kw["bind"].begin() as conn:
        await conn.run_sync(upgrade_sync)
    run_id, merge = await _seed(client), run_redact.db_session.drop_index_pieces
    _save(run_id)

    async def fails(db):
        if why == "damaged":
            await db.execute(text("UPDATE arslan_messages_fts_data SET block = x'0004ffff' WHERE id > 100"))
            await db.commit()
            return await merge(db)
        await db.execute(text("PRAGMA busy_timeout=10"))
        with contextlib.closing(sqlite3.connect(client.db_maker.kw["bind"].url.database)) as other:
            other.execute("BEGIN IMMEDIATE")
            return await merge(db)
    with monkeypatch.context() as cut:
        cut.setattr(run_redact.db_session, "drop_index_pieces", fails)
        got = await (run_redact.redact_all() if how == "all" else run_redact.redact_run(run_id))
    assert (got[1] if how == "all" else got["outputs"]) == "later"
    assert tool_outputs.copies() == [] and len(tool_outputs.waiting()) == 1
    async with client.db_maker() as db:
        if why == "damaged":
            await db.execute(text("INSERT INTO arslan_messages_fts(arslan_messages_fts) VALUES ('rebuild')"))
            await db.commit()
    await run_redact.tidy()                                                            # the next minute, or the next start
    assert tool_outputs.waiting() == set()


@pytest.mark.parametrize("how", ["one", "all"])
async def test_a_merge_that_fails_with_no_mark_to_come_back_by_is_told(client, monkeypatch, how):
    async def fails(db):
        return False
    run_id = await _seed(client)
    monkeypatch.setattr(run_redact.db_session, "drop_index_pieces", fails)
    monkeypatch.setattr(tool_outputs, "wait", lambda runs: None)                       # the disk is full
    got = await (run_redact.redact_all() if how == "all" else run_redact.redact_run(run_id))
    assert (got[1] if how == "all" else got["outputs"]) == "failed"


@pytest.mark.parametrize("how", ["one", "all"])
async def test_after_the_erase_no_text_of_its_tools_or_cards_is_read_back(client, tmp_path, how):
    async with client.db_maker() as db:
        await settings_service._set_raw(db, "show_technical_details", "true")
        await db.commit()
    run_id = await _seed(client)
    before = await _read(client, run_id)
    showed = {path for path, text in before.items() if WORDS in text}
    assert {f"/runs/{run_id}", f"/runs/{run_id}/process", "/approvals/refused", "/hands/trace", "history", "skills last used",
            "/background-tasks?conversation_id=c", "what the next turn is sent", "the last look and what worked",
            f"/conversations/search?q={WORDS}", "/island/feed", f"/phone/runs/{run_id}", "/phone/conversations/c/history"} <= showed
    assert _bytes_hold(tmp_path)
    got = await client.post("/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{run_id}/redact")
    assert got.json() == ({"redacted": 1, "outputs": "erased"} if how == "all" else {"redacted": True, "outputs": "erased", **NONE})
    after = await _read(client, run_id)
    after[f"/conversations/search?q={WORDS}"] = after[f"/conversations/search?q={WORDS}"].replace(f'"{WORDS}"', "")   # the question
    assert [path for path, text in after.items() if WORDS in text] == []
    assert _bytes_hold(tmp_path) == []                       # the database, its write-ahead log and every file beside it


async def test_the_erase_keeps_what_happened_when_and_how_it_went(client):
    run_id = await _seed(client)
    counts = json.loads((await _read(client, run_id))[f"/runs/{run_id}/process"])
    await run_redact.redact_run(run_id)
    async with client.db_maker() as db:
        run = await db.get(Run, run_id)
        steps = (await db.execute(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq))).scalars().all()
        messages = (await db.execute(select(ArslanMessage).order_by(ArslanMessage.id))).scalars().all()
        judged = (await db.execute(select(Judgment))).scalar_one()
    assert (run.user_message, run.final_output, run.status, run.error_kind, run.error_text) == (
        "The question.", "The answer.", "failed", "HostError", None)
    assert (run.model, run.tokens_in, run.tokens_out, run.total_ms, run.read_outside) == ("m", 3, 4, 9, True)
    marks = {"card_wait_ms": 7, "ran": {"started": 1.0, "ended": 2.5}}
    assert all(step.detail == marks | {"call": step.seq + 1} and step.duration_ms == 2000 for step in steps)
    assert [steps[at].ref for at in (1, 9, 10, 11, 12, 13)] == [
        {"tool": "run_command", "ok": False, "sandbox_denied": True}, {}, {"kind": "data"}, {"spawn_name": "Arslan"},
        {"tool": "send", "ok": False, "refused": "refused"}, {"tool": "send", "ok": False, "refused": "cut_off"}]
    assert (judged.state, judged.state_hash, judged.verdict, judged.probability, judged.ref) == ({}, "", True, 0.9, "r")
    assert [message.content for message in messages] == [
        "The question.", "\n".join(["The answer.\n", turn_tools.OPEN, "- run_command: failed: error", "- run_command: ok", "- list_dir: ok",
                                    "- web_extract: external content, source only", "- read_file: failed: error",
                                    turn_tools.OUTSIDE, turn_tools.CLOSE]), f"Background command b{run_id} ended. {background_tasks.ERASED}"]
    ended = json.loads(messages[2].background_end)
    assert (ended["command"], ended["log"], ended["state"], ended["exit_code"]) == ("", None, "exited", 0)
    process = (await client.get(f"/api/v1/runs/{run_id}/process")).json()
    assert {key: process[key] for key in ("steps", "failed", "ms", "tools", "usage", "ended")} == {
        key: counts[key] for key in ("steps", "failed", "ms", "tools", "usage", "ended")}
    entry = hands_service.read_trace()[0]
    assert {key: entry[key] for key in entry if key != "at"} == {
        "run_id": run_id, "conversation": "c", "job": None, "op": "click", "outcome": "ok", "ms": 4, "minutes": 3, "app": ""}


async def test_a_failed_step_keeps_the_kind_of_its_failure_as_a_code(client):
    """The kinds the window reads from a result's words are kept without them, also by a second erase."""
    run_id = await _seed(client)
    said = [({"code": "time_limit", "exit_code": 124, "error": WORDS}, {"exit_code": 124, "time_limit": True}),
            ({"exit_code": 0, "error": WORDS}, {"exit_code": 0}), ({"exit_code": WORDS, "error": WORDS}, {}),
            ({"exit_code": 1, "sandbox_denied": True, "error": WORDS}, {"exit_code": 1, "sandbox_denied": True}),
            ({"error": f"The user said no to {WORDS}"}, {"blocked": "declined"}),
            ({"error": f"Nobody answered the card {WORDS}"}, {"blocked": "unanswered"}),
            ({"error": f"Arslan never runs this {WORDS}"}, {"blocked": "refused"})]
    await _add(client, *[_step(run_id, 20 + at, "run_command", ok=False, error=result["error"], result_raw=json.dumps(
        {"ok": False, **result})) for at, (result, _) in enumerate(said)])
    for _ in range(2):
        await run_redact.redact_run(run_id)
        async with client.db_maker() as db:
            steps = (await db.execute(select(RunStep).where(RunStep.seq >= 20).order_by(RunStep.seq))).scalars().all()
        always = {"card_wait_ms", "call", "ran"}
        assert [{k: v for k, v in step.detail.items() if k not in always} for step in steps] == [kept for _, kept in said]
    rows = [row for row in (await client.get(f"/api/v1/runs/{run_id}/process")).json()["entries"] if row["kind"] == "tool"][-7:]
    assert [(row["detail"]["exit_code"], row["detail"].get("time_limit"), row.get("blocked")) for row in rows] == [
        (124, True, None), (0, None, None), (None, None, None), (1, None, None), (None, None, "declined"), (None, None, "unanswered"),
        (None, None, "refused")]


async def test_a_failed_command_with_long_output_keeps_its_exit_code_and_time_limit(client):
    """`result_raw` is cut, and then no JSON: both are kept whole beside it. A step from before then has the phone's copy."""
    from server.orchestrator import run_trace
    long = {"ok": False, "error": WORDS, "stdout": WORDS * 900, "stderr": WORDS}
    recorder = await _going(client)
    recorder._events = [(datetime.utcnow(), event) for _ in range(3) for event in (
        {"type": "tool_call", "tool": "run_command", "args_summary": "{}"}, {"type": "tool_result", "tool": "run_command", "ok": False,
                                                                              "summary": WORDS})]
    with run_trace.collecting():
        for result in (long | {"exit_code": 3}, long | {"exit_code": 124, "code": "time_limit"}, long):
            run_trace.record(tool="run_command", args={"command": WORDS}, result=result, ok=False, error=WORDS, ms=9)
        await recorder.finalize(summary_message_id=None, full_output="done")
    await _add(client, _step(recorder.run_id, 50, "run_command", ok=False, result_raw=json.dumps(long)[:2000]))

    async def shown():
        entries = (await client.get(f"/api/v1/runs/{recorder.run_id}/process")).json()["entries"]
        return [(row["detail"]["exit_code"], row["detail"].get("time_limit")) for row in entries if row["kind"] == "tool"]
    assert (await shown())[:3] == [(3, None), (124, True), (None, None)]
    await run_redact.redact_run(recorder.run_id)
    assert await shown() == [(3, None), (124, True), (None, None), (1, None)]


async def test_an_erased_step_gives_no_count_of_what_is_not_stored(client):
    from server.services import run_process
    calls = {"web_search": "count", "web_extract": "chars", "read_file": "chars", "list_dir": "entries", "search_files": "count",
             "recall": "count", "conversation_search": "count"}
    for tool, field in calls.items():
        assert run_process.plain(tool, {}, {}, ok=True)[field] is None, tool
    found = {"web_search": {"results": []}, "web_extract": {"text": ""}, "read_file": {"content": ""}, "list_dir": {"entries": []},
             "search_files": {"matches": []}, "recall": {"hits": [], "results": [1]}, "conversation_search": {"count": 0}}
    assert [run_process.plain(tool, {}, found[tool], ok=True)[field] for tool, field in calls.items()] == [0, 0, 0, 0, 0, 1, 0]
    assert {"added", "removed"} & run_process.plain("edit_file", {}, {}, ok=True)["diff"].keys() == set()
    assert run_process.plain("edit_file", {"old_string": "", "new_string": "a"}, {}, ok=True)["diff"] | {"lines": 0} == {
        "lines": 0, "more": 0, "numbered": False, "added": 1, "removed": 0}


async def test_a_tools_own_answer_cannot_put_a_text_in_the_code_of_its_refusal():
    for code, kept in (("browser.busy", True), ("TASK_ALREADY_RUNNING", True), ("cut_off", True), ("sk-abc", False),
                       ("Xk29fjQ0", False), ("two words", False), ("a" * 41, False), ("", False), ("cut_off\n", False)):
        assert run_redact._codes({"refused": code}) == {"refused": code if kept else "refused"}, code


async def test_an_erase_stands_though_someone_reads_the_database_meanwhile(client):
    run_id = await _seed(client)
    async with client.db_maker() as reader:
        await reader.execute(select(Run))
        assert (await run_redact.redact_run(run_id))["outputs"] == "erased"
    async with client.db_maker() as db:
        assert (await db.get(Run, run_id)).error_text is None


async def test_a_copy_of_the_answer_stays_only_where_the_chat_shows_it(client):
    """A page's preview keeps what it read there, and a turn that broke off its unfinished text; the chat shows neither."""
    kept, page = await _seed(client), await _seed(client, "browser:1", answer=json.dumps({"text": WORDS}))
    await run_redact.redact_all()
    async with client.db_maker() as db:
        assert ((await db.get(Run, kept)).final_output, (await db.get(Run, page)).final_output) == ("The answer.", None)


async def test_the_sweep_clears_no_more_of_an_old_run_than_before_but_its_cards_and_long_outputs(client):
    old, new = await _seed(client, days_ago=40), await _seed(client, "d")
    await run_redact.sweep(30)
    async with client.db_maker() as db:
        steps = {run: (await db.execute(select(RunStep).where(RunStep.run_id == run, RunStep.seq == 0))).scalar_one()
                 for run in (old, new)}
        run = await db.get(Run, old)
        cards = {row.run_id: row.detail for row in (await db.execute(select(ApprovalEvent))).scalars()}
    assert steps[old].detail == {k: v for k, v in steps[new].detail.items() if k not in ("args_full", "result_raw")} | {
        "review": {"kind": "command", "path": WORDS, "exit": 1, "added": 1, "removed": 0, "left_out": "erased"}}
    assert WORDS in steps[old].detail["args_summary"] and run.error_text == WORDS and run.system_prompt is None
    assert cards == {f"run:{old}": "", f"run:{new}": WORDS}
    assert {run for _, run in tool_outputs.copies()} == {new}
    assert WORDS in (await _read(client, old))["/background-tasks?conversation_id=c"]


async def test_the_sweep_leaves_nothing_it_cleared_in_the_databases_files(client, tmp_path):
    await _add(client, Run(conversation_id="c", kind="host", user_message="q", system_prompt=WORDS, status="completed",
                           created_at=datetime.utcnow() - timedelta(days=60)))
    assert _bytes_hold(tmp_path) != []
    assert await run_redact.sweep(30) == 1
    assert _bytes_hold(tmp_path) == []


async def test_the_sweep_leaves_an_old_run_that_is_still_going(client):
    run_id = await _add(client, Run(conversation_id="c", kind="host", user_message="q", system_prompt="p", status="recording",
                                    created_at=datetime.utcnow() - timedelta(days=60)))
    assert await run_redact.sweep(30) == 0
    async with client.db_maker() as db:
        assert (await db.get(Run, run_id)).system_prompt == "p"


async def test_a_row_that_holds_one_of_these_texts_alone_loses_it(client, tmp_path):
    """And a card whose run is gone, which only "all" reaches."""
    run_id = await _add(client, Run(conversation_id="c", kind="host", user_message="q", injected_kb=WORDS, status="completed"))
    await _add(client, ApprovalEvent(conversation_id="c", run_id="run:999", kind="command", target=WORDS, mode="ask",
                                     decided_by="user", decision="allow", scope="once"),
               *[ArslanMessage(conversation_id="c", role="arslan", content="a", run_id=run_id, **{name: WORDS})
                 for name in ("tool_results", "native_turn", "native_receipt")])
    assert (await run_redact.redact_all())[1] == "erased"
    assert _bytes_hold(tmp_path) == []


async def test_after_the_sweep_the_phone_shows_a_step_without_a_box_and_the_counts_stay(client):
    """What it kept of an old step's own texts goes as the window's does; "0 lines changed" would be false."""
    from server.services import phone_details, phone_reads, tool_review
    at = datetime.utcnow() - timedelta(days=40)
    run_id = await _add(client, Run(conversation_id="c", kind="host", user_message="q", started_at=at, created_at=at,
                                    ended_at=at, status="scored"))
    calls = (("edit_file", {"path": "/w/a.py", "old_string": f"{WORDS}\nb", "new_string": WORDS}, {"path": "/w/a.py"}),
             ("write_file", {"path": "/w/b.md", "content": f"{WORDS}\n{WORDS}"}, {"path": "/w/b.md", "artifact": {"filename": "f1"}}),
             ("run_command", {"command": f"echo {WORDS}"}, {"stdout": WORDS, "exit_code": 0}))
    await _add(client, *[RunStep(run_id=run_id, seq=seq, kind="tool_call", ref={"tool": tool, "ok": True}, detail={
        "review": tool_review.capture(tool, args, result)}) for seq, (tool, args, result) in enumerate(calls)])
    async with client.db_maker() as db:
        counted = await phone_details._changes(db, "c")
        assert ["diff" in step or "terminal" in step for step in (await phone_reads.run_detail(db, run_id))["steps"]] == [True] * 3
    await run_redact.sweep(30)
    async with client.db_maker() as db:
        assert await phone_details._changes(db, "c") == counted and counted["files"] == 2
        steps = (await phone_reads.run_detail(db, run_id))["steps"]
    assert WORDS not in str(steps) and not any("diff" in step or "terminal" in step for step in steps)
    assert [(step["kind"], step["target"], step.get("file_id")) for step in steps] == [
        ("edit", "/w/a.py", None), ("write", "/w/b.md", "f1"), ("command", "", None)]


# -- the saved long outputs ---------------------------------------------------------------------------------------------

def _save(run_id, label="command") -> Path:
    if run_id is None:
        return tool_outputs.save(WORDS, label=label)
    with execution_context.bind_run(run_id):
        return tool_outputs.save(WORDS, label=label)


async def test_an_erase_takes_only_its_own_copies_and_only_what_save_wrote(client, tmp_path):
    """No text names a copy's run: its file's own name does, and a label can't hold that part."""
    mine, other = await _seed(client), await _seed(client, "d")
    folder, outside = tool_outputs.outputs_dir(), tmp_path / "keep.txt"
    outside.write_text("mine")
    stamp = f"20260105-120000.run{mine}-command"
    (folder / f"{stamp}-0a1b2c3d.txt").symlink_to(outside)
    (folder / f"{stamp}-1a1b2c3d.txt").mkdir()
    (folder / "sub").mkdir()
    named = [folder / f"{stamp}-2a1b2c3d.md", folder / f"{stamp}-6a1b2c3d.txt.bak", folder / f"x{stamp}-3a1b2c3d.txt", folder / "sub" / f"{stamp}-4a1b2c3d.txt",
             folder / f"20260105-120000.run{mine}0-command-5a1b2c3d.txt"]
    for path in named:
        path.write_text("x")
    labelled, untied, theirs = _save(None, label=f".run{mine}-x"), _save(None), _save(other)
    long, ours = _save(mine, label="a" * 99), _save(mine)
    before = set(folder.iterdir())
    assert (await run_redact.redact_run(mine))["outputs"] == "erased"
    gone = before - set(folder.iterdir())
    assert {long, ours} <= gone and len(gone) == 4               # with the two `_seed` saved
    assert all(path.exists() for path in (*named, labelled, untied, theirs, outside))
    assert outside.read_text() == "mine"


async def test_erasing_all_takes_the_copies_that_name_no_run_too(client):
    await _seed(client)
    untied = _save(None)
    os.utime(untied, (time.time() - 5, time.time() - 5))
    assert (await run_redact.redact_all())[1] == "erased"
    assert tool_outputs.copies() == [] and list(tool_outputs.outputs_dir().iterdir()) == []


async def test_a_copy_that_cant_be_deleted_is_told_and_tried_again(client, monkeypatch):
    run_id, unlink = await _seed(client), Path.unlink
    stuck = _save(run_id)

    def refuses(path, *args, **kwargs):
        if path == stuck:
            raise PermissionError("held")
        unlink(path, *args, **kwargs)
    with monkeypatch.context() as held:
        held.setattr(Path, "unlink", refuses)
        assert (await client.post(f"/api/v1/runs/{run_id}/redact")).json() == {"redacted": True, "outputs": "failed", **NONE}
    async with client.db_maker() as db:
        assert (await db.get(Run, run_id)).system_prompt is None         # the rest is erased all the same
    assert [path for path, _ in tool_outputs.copies()] == [stuck]
    await run_redact.tidy()
    assert list(tool_outputs.outputs_dir().iterdir()) == []


async def test_a_mark_that_cant_be_written_does_not_stop_the_deletion(client, monkeypatch, tmp_path):
    """The disk is full, or something else has the mark's name. No link is followed, and one that has to wait, which nothing
    would come back to, doesn't say so."""
    run_id, theirs = await _seed(client), tmp_path / "theirs"
    folder = tool_outputs.outputs_dir()
    (folder / f"run{run_id}.erase").symlink_to(theirs)
    assert (await run_redact.redact_run(run_id))["outputs"] == "erased"                # nothing had to wait
    assert not theirs.exists() and tool_outputs.copies() == [] and tool_outputs.waiting() == set()
    assert WORDS not in str(hands_service.read_trace()) and background_tasks.get(f"b{run_id}") is None
    other = await _seed(client, "d")
    (folder / f"run{other}.erase").mkdir()
    task = await _command(client, other)
    assert (await run_redact.redact_run(other))["outputs"] == "failed" and len(tool_outputs.copies()) == 1
    assert (await run_redact.redact_all())[1] == "failed"
    task.future.set_result({"exit_code": 0})
    await asyncio.sleep(0)
    await task.ender


async def test_a_folder_that_cant_be_read_is_told_and_the_rest_is_erased(client, monkeypatch):
    run_id, scandir = await _seed(client), os.scandir

    def shut(path="."):
        if Path(path) == tool_outputs.outputs_dir():
            raise PermissionError("held")
        return scandir(path)
    with monkeypatch.context() as held:
        held.setattr(os, "scandir", shut)
        assert (await run_redact.redact_run(run_id))["outputs"] == "failed"
    async with client.db_maker() as db:
        assert (await db.get(Run, run_id)).system_prompt is None


async def test_a_hands_list_that_cant_be_written_is_told_and_tried_again(client, monkeypatch):
    run_id, other, replace = await _seed(client), await _seed(client, "d"), os.replace
    tool_outputs.erase(lambda run: run == run_id, keep=set())                  # it left nothing but its entry in that list

    def full(source, target):
        if str(target).endswith(".jsonl"):
            raise OSError(28, "no space left")
        replace(source, target)
    with monkeypatch.context() as held:
        held.setattr(os, "replace", full)
        assert (await run_redact.redact_run(run_id))["outputs"] == "failed"
        assert list(hands_service._trace_dir().glob("*.tmp")) == []                    # it holds the other runs' names
        assert (await run_redact.redact_all())[1] == "failed"
    assert tool_outputs.waiting() == {run_id, other} and tool_outputs.copies() == []
    await run_redact.tidy()
    assert WORDS not in str(hands_service.read_trace()) and list(tool_outputs.outputs_dir().iterdir()) == []


async def test_a_hands_list_that_cant_be_read_is_told_and_tried_again(client, monkeypatch):
    run_id, read = await _seed(client), Path.read_text

    def shut(path, *args, **kwargs):
        if path.suffix == ".jsonl":
            raise PermissionError("held")
        return read(path, *args, **kwargs)
    with monkeypatch.context() as held:
        held.setattr(Path, "read_text", shut)
        assert (await run_redact.redact_run(run_id))["outputs"] == "failed"
    assert tool_outputs.waiting() == {run_id}
    await run_redact.tidy()
    assert WORDS not in str(hands_service.read_trace()) and tool_outputs.waiting() == set()


async def test_an_entry_of_the_hands_list_is_found_whatever_its_names_hold(client):
    run_id, folder = await _seed(client), hands_service._trace_dir()
    [day] = folder.glob("*.jsonl")
    odd = [json.dumps({"run_id": run, "app": f"{WORDS}\u2028{WORDS}", "op": "type"}, ensure_ascii=False).encode() for run in (run_id, 999)]
    raw = b'{"run_id": %d, "app": "\xff%s", "op": "press"}' % (run_id, WORDS.encode())
    alone = json.dumps({"app": WORDS, "op": "scroll"}).encode()
    day.write_bytes(day.read_bytes() + b"\n".join([odd[0], raw, b"{ not json", odd[1], alone]) + b"\n")
    assert (await run_redact.redact_run(run_id))["outputs"] == "erased"
    lines = day.read_bytes().split(b"\n")
    assert lines[3:] == [b"{ not json", odd[1], alone, b""] and WORDS.encode() not in b"".join(lines[:3])
    assert [json.loads(line)["op"] for line in lines[:3]] == ["click", "type", "press"]
    assert (await run_redact.redact_all())[1] == "erased"                      # what names no run, or one that is gone, too
    assert WORDS.encode() not in day.read_bytes()


async def test_all_takes_the_ended_commands_that_name_no_run_too(client):
    task = background_tasks.Task(id="b9", conversation_id="c", command=WORDS, cwd="/", run_id=None, unattended=False, state="exited")
    background_tasks._tasks[task.id] = task
    await run_redact.redact_run(await _seed(client))
    assert background_tasks.get("b9") is task
    await run_redact.redact_all()
    assert background_tasks.get("b9") is None


async def _going(client):
    return await run_recorder.RunRecorder.start(conversation_id="c", spawn_name="Arslan", user_message="hi", kind="host")


async def tidy_while_busy(monkeypatch):
    """What still has to wait is not worked on again each minute."""
    async def again(runs):
        raise AssertionError(f"erased again: {runs}")
    with monkeypatch.context() as watched:
        watched.setattr(run_redact, "_redact", again)
        watched.setattr(run_redact.logger, "warning", lambda *said: pytest.fail(str(said)))
        await run_redact.tidy()


@pytest.mark.parametrize("how", ["one", "all"])
async def test_a_going_run_keeps_its_copies_until_it_ends(client, monkeypatch, how):
    recorder = await _going(client)
    first = _save(recorder.run_id)
    got = await run_redact.redact_all() if how == "all" else (0, (await run_redact.redact_run(recorder.run_id))["outputs"])
    assert got[1] == "later" and first.read_text() == WORDS
    second = _save(recorder.run_id)
    await tidy_while_busy(monkeypatch)
    with monkeypatch.context() as watched:
        watched.setattr(tool_outputs.logger, "warning", lambda *said: pytest.fail(str(said)))
        await run_redact.redact_run(recorder.run_id)                                   # pressed again: it is marked already
    assert first.exists() and second.exists()
    await recorder.finalize(summary_message_id=None, full_output="done")
    assert list(tool_outputs.outputs_dir().iterdir()) == []


async def test_a_crash_before_it_ended_does_not_lose_the_erase(client, monkeypatch):
    """What it had written by then goes at the next start: the partial answer, its cards, its copies."""
    from server.services import run_reaper
    recorder = await _going(client)
    copy = _save(recorder.run_id)
    await run_redact.redact_run(recorder.run_id)
    async with client.db_maker() as db:
        (await db.get(Run, recorder.run_id)).final_output = WORDS                       # the recorder's own save as it goes
        await db.commit()
    monkeypatch.setattr(run_redact, "_going", set())                      # a new process
    await run_reaper.mark_interrupted_runs()
    await run_redact.tidy()
    assert not copy.exists() and list(copy.parent.iterdir()) == []
    async with client.db_maker() as db:
        run = await db.get(Run, recorder.run_id)
        assert (run.status, run.final_output) == ("interrupted", None)


def test_a_start_finishes_what_waited_after_the_cut_runs_are_marked_and_before_the_sweep():
    text = (Path(run_redact.__file__).parents[1] / "main.py").read_text()
    steps = ["await run_reaper.mark_interrupted_runs()", "await run_redact.tidy()", "await run_redact.sweep("]
    assert sorted(steps, key=text.index) == steps


async def _command(client, run_id):
    """A background command of that run, still writing its log."""
    task = background_tasks.Task(id="b77", conversation_id="c", command=WORDS, cwd="/", run_id=run_id, unattended=False)
    task.future = asyncio.get_running_loop().create_future()
    with execution_context.bind_run(run_id):
        background_tasks.to_background(task, moved=False)
    task.log.write(WORDS.encode())
    return task


async def _notices(client):
    async with client.db_maker() as db:
        return list((await db.execute(select(ArslanMessage).where(ArslanMessage.background_end.like('%"b77"%')))).scalars())


async def test_a_background_command_keeps_its_log_until_it_ends(client, monkeypatch):
    """Its log isn't taken away under it, however quiet; it goes when the command ends, whose note then has no words of it."""
    woken = []

    async def wake(task, note):
        woken.append(task.id)
    monkeypatch.setattr(background_tasks, "_wake", wake)
    run_id = await _seed(client)
    task = await _command(client, run_id)
    log = task.log.path
    assert (await run_redact.redact_run(run_id))["outputs"] == "later"
    assert [path for path, _ in tool_outputs.copies()] == [log]
    os.utime(log, (time.time() - 9 * 86400,) * 2)
    await tidy_while_busy(monkeypatch)
    task.log.write(b" more")
    assert log.read_text() == f"{WORDS} more"
    late = _save(run_id)                                               # what the command's own end saves
    task.future.set_result({"exit_code": 0, "git_note": WORDS})
    await asyncio.sleep(0)
    await task.ender
    assert not log.exists() and not late.exists() and list(log.parent.iterdir()) == [] and background_tasks.get("b77") is None
    [notice] = await _notices(client)
    assert WORDS not in f"{notice.content}{notice.display_content}{notice.background_end}"
    assert "exit code 0" in notice.content and woken == []


async def test_a_command_that_ends_before_its_erased_run_does_waits_for_it(client, monkeypatch):
    async def wake(task, note):
        pass
    monkeypatch.setattr(background_tasks, "_wake", wake)
    recorder = await _going(client)
    task = await _command(client, recorder.run_id)
    log = task.log.path
    await run_redact.redact_run(recorder.run_id)
    task.future.set_result({"exit_code": 0})
    await asyncio.sleep(0)
    await task.ender
    assert log.exists() and WORDS in (await _notices(client))[0].content      # the run goes on, and may read it
    await recorder.finalize(summary_message_id=None, full_output="done")
    assert not log.exists() and background_tasks.get("b77") is None and WORDS not in (await _notices(client))[0].content


async def test_an_end_message_stored_as_the_erase_comes_names_nothing(client, monkeypatch):
    """The command had ended and its message was on the way to the database."""
    from server.orchestrator import memory
    from server.services import run_registry
    run_id, frames, add = await _seed(client), [], memory.add_message

    async def slowly(*args, **kwargs):
        await run_redact.redact_run(run_id)
        return await add(*args, **kwargs)
    monkeypatch.setattr(memory, "add_message", slowly)
    monkeypatch.setattr(run_registry, "make_emit", lambda conversation: frames.append)
    task = await _command(client, run_id)
    task.stopped_by = "user"
    task.future.cancel()
    await asyncio.sleep(0)
    await task.ender
    [notice] = await _notices(client)
    assert WORDS not in f"{notice.content}{notice.display_content}{notice.background_end}{frames}"
    assert notice.id in [frame.get("message_id", frame.get("id")) for frame in frames]


async def test_seven_days_mean_seven_days_though_nothing_is_saved(client, monkeypatch):
    from server.services import scheduler
    old, young = _save(None), _save(None)
    os.utime(old, (time.time() - 7 * 86400 - 60,) * 2)
    os.utime(young, (time.time() - 7 * 86400 + 600,) * 2)
    stop = asyncio.Event()
    loop = asyncio.create_task(scheduler.watch_loop(interval=0.01, stop_event=stop))
    for _ in range(200):
        if not old.exists():
            break
        await asyncio.sleep(0.02)
    stop.set()
    await loop
    assert not old.exists() and young.exists()


# -- commands on other machines ------------------------------------------------------------------------------------------

async def test_a_run_says_whether_the_history_of_other_machines_holds_some_of_its(client):
    run_id, without = await _seed(client), await _seed(client, "d")
    row = {"host": "192.0.2.7", "username": "u", "command": "uptime", "ok": True}
    await _add(client, SshAudit(created_at=AT + timedelta(seconds=1), conversation_id="c", **row),
               SshAudit(created_at=AT + timedelta(seconds=9), conversation_id="d", **row))       # no step of its was at work

    async def said(run):
        return (await client.get(f"/api/v1/runs/{run}/redact")).json()["ssh_history"]
    assert await said(run_id) is True and await said(without) is False
    local = await _add(client, Run(conversation_id="c", kind="host", user_message="q", started_at=AT, created_at=AT))
    await _add(client, _step(local, 0, "run_command"))                       # at work then too, but on this Mac
    assert await said(local) is False
    await run_redact.redact_run(run_id)
    assert await said(run_id) is True
    async with client.db_maker() as db:
        assert {row.command for row in (await db.execute(select(SshAudit))).scalars()} == {"uptime"}


async def test_a_run_that_wrote_no_steps_goes_by_its_own_time_for_that(client):
    """One still going, and one a crash cut."""
    at = datetime.utcnow() - timedelta(minutes=9)
    going = await _add(client, Run(conversation_id="c", kind="host", user_message="q", started_at=at, status="recording"))
    cut = await _add(client, Run(conversation_id="d", kind="host", user_message="q", started_at=at, status="interrupted",
                                 ended_at=at + timedelta(minutes=2)))
    row = {"host": "192.0.2.7", "username": "u", "command": "uptime", "ok": True}

    async def said(run):
        return (await client.get(f"/api/v1/runs/{run}/redact")).json()["ssh_history"]
    await _add(client, SshAudit(created_at=at - timedelta(seconds=1), conversation_id="c", **row),
               SshAudit(created_at=at + timedelta(minutes=3), conversation_id="d", **row))
    assert (await said(going), await said(cut)) == (False, False)
    await _add(client, SshAudit(created_at=at + timedelta(minutes=1), conversation_id="c", **row),
               SshAudit(created_at=at + timedelta(minutes=1), conversation_id="d", **row))
    assert (await said(going), await said(cut)) == (True, True)


# -- who reads a run in a way of their own ---------------------------------------------------------------------------------

async def test_the_progress_page_shows_an_erased_run_by_its_head_and_counts(client):
    run_id = await _seed(client)
    said = [f"The user said no to {WORDS}", f"Nobody answered the card {WORDS}"]           # their card's moment, never a failure
    await _add(client, *[_step(run_id, 20 + at, "write_file", ok=False, error=error, result_raw=json.dumps(
        {"ok": False, "error": error})) for at, error in enumerate(said)])
    await _add(client, ApprovalEvent(created_at=datetime.utcnow(), conversation_id="c", run_id=f"run:{run_id}", kind="write",
                                     target=WORDS, detail=WORDS, mode="ask", decided_by="user", decision="deny", scope="once"))
    paths = ["/api/v1/progress/runs", f"/api/v1/progress/runs/{run_id}"]
    before = [await client.get(path) for path in paths]
    await run_redact.redact_run(run_id)
    after = [await client.get(path) for path in paths]
    assert [got.status_code for got in before + after] == [200] * 4
    assert WORDS in before[1].text and all(WORDS not in got.text for got in after)
    (rows, told), (rows_before, was) = ([got.json() for got in gots] for gots in (after, before))
    for one in (*rows_before["rows"], was):
        assert one["reason"]["text"] == WORDS
        one["reason"]["text"] = None                                     # the state and its code stay
    assert rows == rows_before
    assert {key: told[key] for key in told if key not in ("moments", "changed")} == {
        key: was[key] for key in was if key not in ("moments", "changed")}
    assert [(one["kind"], one["at"]) for one in told["moments"]] == [(one["kind"], one["at"]) for one in was["moments"]]
    assert {one["hidden"] for one in told["moments"] if one["kind"] == "card"} == {"erased"}


async def test_an_erased_failed_turn_still_says_that_it_failed(client):
    from server.ws.arslan import _history
    at = datetime.utcnow()
    run_id = await _add(client, Run(conversation_id="c", kind="host", user_message="The question.", status="failed",
                                    started_at=at + timedelta(milliseconds=5), error_kind="HostError", error_text=WORDS))
    await _add(client, ArslanMessage(conversation_id="c", role="user", content="The question.", timestamp=at))
    assert WORDS in json.dumps(await _history("c"), default=str)
    await run_redact.redact_run(run_id)
    told = json.dumps(await _history("c"), default=str)
    assert WORDS not in told and '"outcome": "failed"' in told
