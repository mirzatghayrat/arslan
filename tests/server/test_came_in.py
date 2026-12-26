"""0114: how a message of the user's came in (`arslan_messages.came_in`): typed, pasted, spoken, mixed, or NULL for not
known; with "mixed", where the text that isn't his is (`pasted_at`).

The client reports both with the message (a `user_message` frame) and they are stored with the message whatever
way the message takes to the store. Rows from before it, clients that send nothing and text that isn't the user's stay
NULL. What reads it: services/whose_words.py (test_whose_words.py)."""
import asyncio
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy import select

from server.db.migrations import runner
from server.db.migrations.versions._0114_message_came_in import upgrade_sync
from server.db.models import ArslanMessage
from server.orchestrator import arslan, memory, tool_loop
from server.services import (background_jobs, backup, goal_command, phone_reads, settings_service, side_chats, steering,
                             sub_sessions, turn_undo)
from server.ws import protocol
from tests.server import test_k9b_steering as k9b, test_side_bring_back_mark as back
from tests.server.test_note_origin import ARCHIVE, _boot, _unpack
from tests.server.test_run_command_confirm_flow import _collect_until

STEER = k9b.STEER
_clean, app_client = k9b._clean, k9b.app_client          # its fixtures


@pytest.fixture
def fresh():
    back._reset()
    yield
    back._reset()


def _of(client, cid) -> list[tuple[str, str | None]]:
    """The user's messages of a conversation, each with how it came in, and with the places when it is mixed."""
    async def read():
        async with client.db_maker() as db:
            return [(row.content, row.came_in, *([json.loads(row.pasted_at)] if row.pasted_at else [])) for row in (await db.execute(select(ArslanMessage).where(
                ArslanMessage.conversation_id == cid, ArslanMessage.role == "user")
                .order_by(ArslanMessage.id))).scalars()]
    return client.portal.call(read)


async def _rows(maker, cid) -> list[tuple[str, str | None]]:
    async with maker() as db:
        return [(row.role, row.came_in) for row in (await db.execute(select(ArslanMessage).where(
            ArslanMessage.conversation_id == cid).order_by(ArslanMessage.id))).scalars()]


def _stored(path) -> list:
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT content, came_in, pasted_at FROM arslan_messages WHERE role = 'user' ORDER BY id").fetchall()


# -- what a client may say -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("frame, read", [
    *(({"came_in": value}, value) for value in ("typed", "pasted", "spoken")),
    *(({"came_in": value}, None) for value in ("Typed", " typed", "typed ", "unknown", "", "phone", None, True, 1,
                                               ["typed"], {"typed": 1})),
    ({}, None), ({"source": "typed"}, None), ({"came_in": "mixed"}, "mixed"),
    ({"came_in": "typed", "pasted_at": [[0, 1]]}, None)])
def test_only_the_exact_known_values_are_taken(frame, read):
    assert protocol.came_in({"content": "abcdef", **frame}) == (read, None)


@pytest.mark.parametrize("text, places", [
    ("abcdef", [[0, 1]]), ("abcdef", [[0, 2], [2, 3], [5, 6]]), ("\U0001f600\U00020bb7X", [[2, 3]]),
    ("ab" * protocol.MOST_PLACES, [[2 * n, 2 * n + 1] for n in range(protocol.MOST_PLACES)])],
    ids=["one", "several", "counted by characters", "the most"])
def test_good_places_are_kept_as_they_are(text, places):
    said, kept = protocol.came_in({"content": text, "came_in": "mixed", "pasted_at": places})
    assert said == "mixed" and json.loads(kept) == places


@pytest.mark.parametrize("places", [
    None, [], {}, "[[0, 1]]", 1, [0, 1], [[0]], [[0, 1, 2]], [["0", "1"]], [[0.0, 1.0]], [[False, True]], [[None, 1]],
    [{"0": 1}], ["ab"], [[-1, 1]], [[1, 1]], [[2, 1]], [[0, 7]], [[6, 7]], [[2, 3], [0, 1]], [[0, 3], [2, 4]],
    [[0, 1], [0, 1]], [[0, 1], "ab"], [[0, 1]] * (protocol.MOST_PLACES + 1)])
def test_with_bad_places_it_isnt_known_which_part_is_his(places):
    assert protocol.came_in({"content": "abcdef", "came_in": "mixed", "pasted_at": places}) == ("mixed", None)


def test_one_place_too_many_and_places_in_no_text():
    many = [[n, n + 1] for n in range(protocol.MOST_PLACES + 1)]
    assert protocol.came_in({"content": "a" * 999, "came_in": "mixed", "pasted_at": many}) == ("mixed", None)
    assert protocol.came_in({"came_in": "mixed", "pasted_at": [[0, 1]]}) == ("mixed", None)


# -- every way to the store, over the real socket --------------------------------------------------------------------

@pytest.mark.parametrize("sent, stored", [
    ({"came_in": "typed"}, "typed"), ({"came_in": "pasted"}, "pasted"), ({"came_in": "spoken"}, "spoken"), ({}, None),
    ({"came_in": "mixed", "pasted_at": [[1, 3]]}, ("mixed", [[1, 3]])), ({"came_in": "mixed", "pasted_at": [[1, 9]]}, "mixed"),
    ({"came_in": "Typed"}, None), ({"came_in": ["typed"]}, None), ({"source": "phone"}, None),
    ({"source": "phone", "came_in": "typed"}, "typed")])
def test_the_first_message_of_a_conversation_sent_directly(app_client, monkeypatch, sent, stored):
    k9b._wire(monkeypatch, k9b._Model())
    with app_client.websocket_connect("/ws/arslan/direct") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "hello", **sent})
        _collect_until(ws, "stream_end")
    assert _of(app_client, "direct") == [("hello", *(stored if isinstance(stored, tuple) else (stored,)))]


def test_a_message_read_by_the_running_turn(app_client, monkeypatch):
    model = k9b._Model()
    tool = k9b._wire(monkeypatch, model)
    with app_client.websocket_connect("/ws/arslan/inserted") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "WANTS-TOOLS: two waits", "came_in": "typed"})
        assert tool.started.wait(30)
        for text, sent in ((STEER, {"came_in": "mixed", "pasted_at": [[4, 9]]}), ("and quickly", {"came_in": "typed"}), ("please", {})):
            ws.send_json({"type": "user_message", "content": text, **sent})
            _collect_until(ws, "queued")
        tool.release.set()
        frames = _collect_until(ws, "stream_end")
    assert frames.count({"type": "dequeued", "inserted": True}) == 3
    assert _of(app_client, "inserted") == [("WANTS-TOOLS: two waits", "typed"), (STEER, "mixed", [[4, 9]]),
                                           ("and quickly", "typed"), ("please", None)]


@pytest.mark.parametrize("closes", [False, True], ids=["the socket stays", "the socket goes meanwhile"])
@pytest.mark.parametrize("more", [{}, {"attached_context": "a file's text"}], ids=["steerable", "waits for its turn"])
def test_a_message_that_waits_behind_the_running_turn(app_client, monkeypatch, closes, more):
    model = k9b._Model()
    k9b._wire(monkeypatch, model)
    k9b._answers_once_a_socket_went(monkeypatch, model)
    with app_client.websocket_connect("/ws/arslan/queued") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "WANTS-SLOW: one answer", "came_in": "pasted"})
        assert model.writing.wait(30)                       # it writes its answer: nothing is read any more
        ws.send_json({"type": "user_message", "content": STEER, "came_in": "mixed", "pasted_at": [[4, 9]], **more})
        _collect_until(ws, "queued")
        if closes:
            ws.send_text("the socket went")
        else:
            model.go.set()
        k9b._rows_reached(app_client, "queued", lambda rows: [row[0] for row in rows].count("arslan") == 2)
    assert _of(app_client, "queued") == [("WANTS-SLOW: one answer", "pasted"), (STEER, "mixed", [[4, 9]])]


def test_a_pictures_name_follows_the_text_the_places_are_in(app_client, monkeypatch):
    k9b._wire(monkeypatch, k9b._Model())
    with app_client.websocket_connect("/ws/arslan/picture") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "what is this", "came_in": "mixed", "pasted_at": [[5, 12]],
                      "images": [{"name": "a.png", "mime_type": "image/png", "data": "AAAA"}],
                      "attached_context": "a file's text"})
        _collect_until(ws, "stream_end")
    [(content, said, places)] = _of(app_client, "picture")
    assert (said, places) == ("mixed", [[5, 12]]) and content.startswith("what is this\n[")
    assert "a file's text" not in content


@pytest.mark.parametrize("said", ["pasted", "mixed"])
@pytest.mark.parametrize("text", ["what is this", "what is\n[\u56fe\u7247: b.png] this", "a\n\nAttached from iPhone: x\nb"],
                         ids=["one line", "a line like a picture's in it", "a line like a file's in it"])
def test_a_paste_sent_with_a_picture_ends_before_the_pictures_line(app_client, monkeypatch, text, said):
    k9b._wire(monkeypatch, k9b._Model())
    with app_client.websocket_connect("/ws/arslan/pasted-picture") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": text, "came_in": said,
                      "images": [{"name": "a.png", "mime_type": "image/png", "data": "AAAA"}]})
        _collect_until(ws, "stream_end")
    [(content, *stored)] = _of(app_client, "pasted-picture")
    assert stored == [said, [[0, len(text)]]] and content.startswith(f"{text}\n[")


@pytest.mark.parametrize("said, note", [(("typed", None), "typed"), (("pasted", None), "pasted"),
                                        (("mixed", "[[11, 14]]"), "mixed")])
async def test_a_note_to_a_running_goal(execution_db, monkeypatch, said, note):
    """`/goal note <text>` puts the user's text in the goal's own box, as a message of its own; the places are of the
    whole text, so of the note alone it isn't known which part is theirs when it is mixed."""
    async def on(_db):
        return True

    async def rows(_cid):
        return [SimpleNamespace(id="goal-1", phase="running", privacy={}, pause_reason=None)]
    monkeypatch.setattr(settings_service, "goal_mode", on)
    monkeypatch.setattr(goal_command, "_goal_rows", rows)
    monkeypatch.setattr(goal_command, "_open", lambda row: True)
    monkeypatch.setattr(goal_command, "publish", lambda *a, **k: asyncio.sleep(0))
    monkeypatch.setattr(background_jobs, "goal_job", lambda _id: SimpleNamespace(job_id="goal-1"))
    steering.open_box("goal-1")
    try:
        await arslan.handle_user_message("goal", "/goal note the list is in a.md", lambda event: None, came_in=said)
        await tool_loop._commit_steers(steering.take("goal-1"), "goal")
    finally:
        steering._open.clear()
    async with execution_db() as db:
        rows = (await db.execute(select(ArslanMessage.content, ArslanMessage.came_in, ArslanMessage.pasted_at).where(
            ArslanMessage.role == "user").order_by(ArslanMessage.id))).all()
    assert [tuple(row) for row in rows] == [("/goal note the list is in a.md", *said), ("the list is in a.md", note, None)]


# -- text that isn't the user's --------------------------------------------------------------------------------------

@pytest.mark.parametrize("marked, stored", [(True, (None, None)), (False, ("mixed", "[[0, 9]]"))], ids=["outside content", "clean"])
async def test_a_side_chats_reply_brought_back(execution_db, monkeypatch, fresh, marked, stored):
    side = await back._side(execution_db, marked=marked)
    back._real_loop(monkeypatch)
    await back._turn(back.PARENT, back.QUOTE, from_side_chat=side, came_in=("mixed", "[[0, 9]]"))
    async with execution_db() as db:
        row = (await db.execute(select(ArslanMessage).where(ArslanMessage.role == "user")
                                .order_by(ArslanMessage.id.desc()).limit(1))).scalar_one()
    assert (row.source, (row.came_in, row.pasted_at)) == (side_chats.BACK_SOURCE if marked else None, stored)


async def test_a_side_chat_keeps_its_own_and_copies_nothing(execution_db, monkeypatch, fresh):
    side = await back._side(execution_db, marked=False)
    before = await _rows(execution_db, back.PARENT)
    back._real_loop(monkeypatch)
    await back._turn(side, "What did you mean?", came_in=("typed", None))
    assert await _rows(execution_db, side) == [("user", "typed"), ("arslan", None)]
    assert await _rows(execution_db, back.PARENT) == before


async def test_a_brief_and_a_task_from_the_phone_stay_unknown(execution_db, monkeypatch, fresh):
    async def start(*_a, **_k):
        return SimpleNamespace(job_id="job-1")
    monkeypatch.setattr(background_jobs, "start", start)
    monkeypatch.setattr(background_jobs, "start_placed", lambda *a, **k: None)
    child = await sub_sessions.start("commander", "Draft the outline", outside_seen=False)
    task = await phone_reads.start_task("Water the plants", [])
    assert await _rows(execution_db, child) == await _rows(execution_db, task["conversation_id"]) == [("user", None)]


# -- it stays --------------------------------------------------------------------------------------------------------

async def _say(cid, *said):
    for text, *came_in in said:
        await memory.add_message(cid, "user", text, came_in=tuple(came_in))


async def test_an_undo_leaves_what_the_other_messages_say(execution_db):
    first = await k9b._turn(execution_db, "one", "1")
    async with execution_db() as db:
        (await db.get(ArslanMessage, first.mid)).came_in = "typed"
        await db.commit()
    second = await k9b._turn(execution_db, "two", "2")
    await turn_undo.undo(second.run)
    assert await _rows(execution_db, k9b.CID) == [("user", "typed"), ("arslan", None)]


async def test_a_backup_brings_it_along_and_a_restart_keeps_it(execution_db, tmp_path):
    said = [("a", "typed", None), ("b", "pasted", None), ("c", "spoken", None), ("d e", "mixed", "[[2, 3]]"), ("f", None, None)]
    await _say("kept", *said)
    backup.create(tmp_path, tmp_path / "new.zip", db_path=tmp_path / "execution.db")
    backup.restore(tmp_path / "new.zip", tmp_path / "restored")
    assert _stored(tmp_path / "restored" / "arslan.db") == said
    await _boot(tmp_path / "restored" / "arslan.db")
    assert _stored(tmp_path / "restored" / "arslan.db") == said


# -- the upgrade, and an archive v0.1.67 itself wrote ----------------------------------------------------------------

@pytest.mark.parametrize("way", ["upgraded", "restored", "restored beside the store it replaces"])
async def test_messages_from_before_are_unknown(tmp_path, way):
    path = _unpack(tmp_path / "profile")
    with closing(sqlite3.connect(path)) as db:
        before = [text for (text,) in db.execute("SELECT content FROM arslan_messages WHERE role = 'user' ORDER BY id")]
        assert before and not {"came_in", "pasted_at"} & {row[1] for row in db.execute(
            "PRAGMA table_info(arslan_messages)")}
    if way != "restored":
        await _boot(path)
    if way != "upgraded":
        beside = {"current_db_path": path} if "beside" in way else {}
        path = tmp_path / "restored" / "arslan.db"
        backup.restore(ARCHIVE, path.parent, **beside)
        await _boot(path)
    assert _stored(path) == [(text, None, None) for text in before]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT max(version) FROM schema_version").fetchone() == (runner.head(),)
        db.execute("UPDATE arslan_messages SET came_in = 'typed'")
        db.commit()
    await _boot(path)
    assert _stored(path) == [(text, "typed", None) for text in before]                 # once


def test_the_upgrade_adds_the_columns_once_and_leaves_a_database_without_the_table_alone(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'a.db'}")
    with engine.begin() as conn:
        upgrade_sync(conn)
        assert conn.exec_driver_sql("SELECT name FROM sqlite_master").all() == []
        conn.exec_driver_sql("CREATE TABLE arslan_messages (id INTEGER PRIMARY KEY)")
        upgrade_sync(conn)
        upgrade_sync(conn)
        assert [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(arslan_messages)")] == [
            "id", "came_in", "pasted_at"]
    engine.dispose()
