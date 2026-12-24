"""A background command's end is marked in its stored notice (0110), so the window draws one quiet event line.
What the model reads is unchanged, a notice from before 0110 has no mark, and the phone's history is the same."""
from __future__ import annotations

import json

from sqlalchemy import create_engine, text

from server.orchestrator import memory, untrusted
from server.services import background_tasks, run_registry
from server.ws.arslan import _history
from tests.server.test_arslan_loop import maker  # noqa: F401

CONV = "conv-bgend"


def _task(**kw) -> background_tasks.Task:
    task = background_tasks.Task(id="b7", conversation_id=CONV, command="npm test", cwd="/", run_id=None,
                                 unattended=False)
    task.state, task.exit_code, task.started, task.ended = "exited", 2, 1000.0, 1004.0
    task.log.write(b"one\ntwo\n")
    for key, value in kw.items():
        setattr(task, key, value)
    return task


async def _post(monkeypatch, task) -> list[dict]:
    frames: list[dict] = []
    monkeypatch.setattr(run_registry, "make_emit", lambda _cid: frames.append)
    await background_tasks._post(task, background_tasks.ended_note(task))
    return frames


async def test_the_stored_notice_and_its_live_frame_carry_the_programs_record(maker, monkeypatch):  # noqa: F811
    frames = await _post(monkeypatch, _task())
    record = {"id": "b7", "run_id": None, "command": "npm test", "state": "exited", "exit_code": 2,
              "stopped_by": None, "started": 1000.0, "ran_s": 4.0,
              "log": None}
    (stored,) = await _history(CONV)
    assert stored["background_end"] == record and frames[0]["background_end"] == record
    assert frames[0]["background_task"] == "b7" and frames[0]["role"] == "arslan"


async def test_what_the_model_reads_is_byte_for_byte_what_it_read_before(maker, monkeypatch):  # noqa: F811
    await _post(monkeypatch, _task())
    expected = ("Background command b7 (`npm test`): it ended with exit code 2 after 4 s. "
                "Its output wasn't saved to a file.\n\nIts last lines:\n" + untrusted.wrap_tool_output("one\ntwo"))
    shown = "Background command b7 (`npm test`): it ended with exit code 2 after 4 s. " \
            "Its output wasn't saved to a file.\n\n```\none\ntwo\n```"
    (stored,) = await _history(CONV)
    assert stored["content"] == shown                       # the window's copy, as before
    fed = (await memory.assemble_working_context(CONV))["history"]
    assert [m["content"] for m in fed] == [expected] and [m["role"] for m in fed] == ["assistant"]
    # and the same as a notice stored the way it was before the mark
    await memory.add_message("conv-old", "arslan", expected, display_content=shown)
    assert [m["content"] for m in (await memory.assemble_working_context("conv-old"))["history"]] == [expected]


async def test_a_notice_from_before_has_no_mark_and_is_listed_as_it_was(maker, monkeypatch):  # noqa: F811
    await memory.add_message(CONV, "arslan", "Background command b1 (`x`): it ended with exit code 0 after 1 s.",
                             display_content="shown")
    (old,) = await _history(CONV)
    assert "background_end" not in old and old["content"] == "shown" and old["source"] is None


async def test_the_phone_reads_a_marked_notice_as_it_read_one_before(maker, monkeypatch):  # noqa: F811
    from sqlalchemy import select

    from server.api.phone import _phone_message
    from server.db import session as db_session
    from server.db.models import ArslanMessage
    await _post(monkeypatch, _task())
    await memory.add_message(CONV, "arslan", "same", display_content="Background command b7: same words")
    async with db_session.AsyncSessionLocal() as db:
        marked, plain = (await db.execute(select(ArslanMessage).order_by(ArslanMessage.id))).scalars().all()
    shown = _phone_message(marked)
    assert set(shown) == set(_phone_message(plain)) == {"id", "role", "text", "ts", "attachments"}
    assert shown["role"] == "assistant" and shown["text"].startswith("Background command b7 (`npm test`)")


async def test_a_stopped_task_records_who_stopped_it_and_its_log(maker, monkeypatch, tmp_path):  # noqa: F811
    log = tmp_path / "log.txt"
    log.write_text("x")
    task = _task(state="stopped", exit_code=None, stopped_by="user")
    task.log.path = log
    (frame,) = await _post(monkeypatch, task)
    assert frame["background_end"] == {"id": "b7", "run_id": None, "command": "npm test", "state": "stopped", "exit_code": None,
                                           "stopped_by": "user", "started": 1000.0, "ran_s": 4.0, "log": str(log)}
    assert json.loads(json.dumps(frame["background_end"])) == frame["background_end"]


def test_0110_adds_the_column_once_and_keeps_every_row(tmp_path):
    from server.db.migrations import runner
    from server.db.migrations.versions._0110_message_background_end import upgrade_sync
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE arslan_messages (id INTEGER PRIMARY KEY, conversation_id TEXT, role TEXT,"
                             " content TEXT)")
        conn.exec_driver_sql("INSERT INTO arslan_messages VALUES (1, 'c', 'arslan', 'old notice')")
        upgrade_sync(conn)
        upgrade_sync(conn)                                    # idempotent
        assert conn.execute(text("SELECT content, background_end FROM arslan_messages")).all() == [("old notice", None)]
    assert "0110" in {version for version, _ in runner.MIGRATIONS}
    engine.dispose()
