"""A message of the user's keeps its attached files (`attached` in chat.send): their names and how each was read stand
beside it in the history row, so a reload draws the same chips. No model and no other reader of `conversation_events` is
given them. The turns go over the window's own socket, on a stand-in model."""
import json

import pytest
from sqlalchemy import select

from server.db.companion_models import ConversationContext
from server.db.models import ArslanMessage, ConversationEvent, Run
from server.services import conversation_search, recap_service, run_redact, steering
from server.ws import protocol
from tests.server.conftest import undoable
from tests.server.test_pasted_images_across_turns import RED, _wire, data_dir, picture  # noqa: F401
from tests.server.test_run_command_confirm_flow import _collect_until
from tests.server.test_side_chat_attachments import MAIN, _chat, _db, _reload, _say, app  # noqa: F401

NAME = "zebra-quartz.txt"
FILES = [{"name": NAME}, {"name": "walnut-ferry.pdf", "status": "truncated"}, {"name": "opal.docx", "status": "empty"},
         {"name": "marble-kite.png", "status": "image_unavailable"}]


def _kept(app, cid: str = MAIN) -> list:  # noqa: F811
    async def read(db):
        return (await db.scalars(select(ConversationEvent.ref).where(
            ConversationEvent.conversation_id == cid, ConversationEvent.kind == "attached").order_by(ConversationEvent.id))).all()
    return _db(app, read)


def _undo_last(app) -> None:  # noqa: F811
    async def last(db):
        return (await db.scalars(select(ArslanMessage).where(ArslanMessage.role == "arslan").order_by(ArslanMessage.id.desc()))).first()
    reply = _db(app, last)
    undoable(app, reply.run_id)
    got = app.post(f"/api/v1/runs/{reply.run_id}/checkpoint/restore", json={"what": "conversation", "last_message_id": reply.id})
    assert got.status_code == 200, got.text


@pytest.mark.parametrize("kind", ["main", "side"])
def test_a_reload_has_each_file_with_how_it_was_read_in_the_order_attached(app, monkeypatch, kind):  # noqa: F811
    _wire(monkeypatch, "anthropic")
    cid = _chat(app, kind)
    _say(app, cid, "what is it", attached_context="[a]\nThe total is 42.", attached=FILES)
    _say(app, cid, "thanks")
    first, second = _reload(app, cid)
    assert first["attached"] == FILES and first["content"] == "what is it"
    assert "attached" not in second


def test_a_message_with_only_a_picture_has_it_too(app, monkeypatch, data_dir):  # noqa: F811
    _wire(monkeypatch, "anthropic")
    _say(app, MAIN, "look", images=[picture(RED, "a.png")], attached=[{"name": "a.png"}])
    [row] = _reload(app, MAIN)
    assert row["attached"] == [{"name": "a.png"}] and row["pasted"]


@pytest.mark.parametrize("sent, kept", [
    ([{"name": "a.txt", "status": "read"}, {"name": "b.txt", "status": ["empty"]}], [{"name": "a.txt"}, {"name": "b.txt"}]),
    ([{"name": "a.txt", "previewUrl": "blob:x", "kind": "doc"}], [{"name": "a.txt"}]),
    ([{"name": "/tmp/invented/plan.txt"}, {"name": "C:\\invented\\plan.txt"}], [{"name": "plan.txt"}, {"name": "plan.txt"}]),
    ([{"name": "https://example.com/a/page"}], [{"name": "https://example.com/a/page"}]),
    ([{"name": link} for link in ("https://example.com/a?key=invented/1", "https://example.com/a#key=invented",
                                  "https://invented:key@example.com/a", "HTTPS://example.com/a?key=invented/1")],
     [{"name": "https://example.com/a"}] * 3 + [{"name": "HTTPS://example.com/a"}]),
    ([{"name": "two\nlines\u202etxt"}], [{"name": "two linestxt"}]),
    ([{"name": "a" * 300}], [{"name": "a" * 255}]),
    ([{"name": f"{n}.txt"} for n in range(30)], [{"name": f"{n}.txt"} for n in range(20)]),
    (["a.txt", None, {}, {"name": 3}, {"name": " "}, {"name": "/"}, {"name": "b.txt"}], [{"name": "b.txt"}]),
    ({"name": "a.txt"}, []), ("a.txt", []), (7, []), (None, []),
], ids=["a status not on the list", "nothing else of it", "a path", "a link", "a link that may hold a key", "one line", "long", "many", "not a file",
        "not a list", "a string", "a number", "none"])
def test_what_is_taken_of_it(sent, kept):
    assert protocol.attached({"attached": sent}) == kept


def test_no_model_and_no_other_reader_is_given_the_names(app, monkeypatch):  # noqa: F811
    sent = _wire(monkeypatch, "anthropic")
    _say(app, MAIN, "what is it", attached_context="The total is 42.", attached=FILES)
    _say(app, MAIN, "and now?")
    assert _reload(app, MAIN)[0]["attached"] == FILES and len(sent) >= 2
    names = [file["name"] for file in FILES]

    async def read(db):
        rows = [dict(row._mapping) for table in (ArslanMessage, Run) for row in (await db.execute(select(*table.__table__.c))).all()]
        return rows, await recap_service.get_recap(MAIN), [
            await conversation_search.search(name.split(".")[0], for_model=model) for name in names for model in (True, False)]
    rows, recap, found = _db(app, read)
    phone = app.get(f"/api/v1/phone/conversations/{MAIN}/history")
    assert phone.status_code == 200, phone.text
    said = json.dumps([sent, rows, recap, found, phone.json()], default=str)
    assert "what is it" in said and not [name for name in names if name.split(".")[0] in said]
    assert recap["summary"] == {"run_count": 2, "growth_count": 0} and {item["kind"] for item in recap["items"]} == {"run"}


def test_an_undone_message_takes_its_files_with_it_and_the_one_sent_again_has_its_own(app, monkeypatch):  # noqa: F811
    _wire(monkeypatch, "anthropic")
    _say(app, MAIN, "one", attached=FILES[:1])
    _say(app, MAIN, "two", attached=FILES[1:])
    _undo_last(app)
    assert [kept["attached"] for kept in _kept(app)] == [FILES[:1]]
    _say(app, MAIN, "two, better", attached=FILES[1:])
    assert [row["attached"] for row in _reload(app, MAIN)] == [FILES[:1], FILES[1:]]
    assert [kept["attached"] for kept in _kept(app)] == [FILES[:1], FILES[1:]]


def test_messages_sent_one_behind_the_other_have_a_row_each(app, monkeypatch):  # noqa: F811
    _wire(monkeypatch, "anthropic")
    with app.websocket_connect(f"/ws/arslan/{MAIN}") as ws:
        assert ws.receive_json()["type"] == "history"
        for n, text in enumerate(("one", "two")):
            ws.send_json({"type": "user_message", "content": text, "attached": [FILES[n]]})
        for _ in range(2):
            _collect_until(ws, "stream_end")
    assert [(row["content"], row["attached"]) for row in _reload(app, MAIN)] == [("one", FILES[:1]), ("two", FILES[1:2])]
    assert len(_kept(app)) == 2


def test_one_with_a_file_waits_for_a_turn_of_its_own():
    """Read in the middle of a turn, it would be stored without its files."""
    assert steering.insertable({"content": "one"})
    assert not steering.insertable({"content": "one", "attached": FILES[:1]})


def test_a_temporary_chat_keeps_none(app, monkeypatch):  # noqa: F811
    _wire(monkeypatch, "anthropic")

    async def temporary(db):
        db.add(ConversationContext(id=MAIN, temporary=True, no_memory=True, no_learning=True))
        await db.commit()
    _db(app, temporary)
    with app.websocket_connect(f"/ws/arslan/{MAIN}") as ws:
        assert ws.receive_json()["type"] == "history"
        ws.send_json({"type": "user_message", "content": "one", "attached": FILES})
        _collect_until(ws, "stream_end")
    assert _kept(app) == []


def test_erasing_the_details_leaves_them_and_deleting_the_chat_does_not(app, monkeypatch):  # noqa: F811
    _wire(monkeypatch, "anthropic")
    _say(app, MAIN, "one", attached=FILES)

    async def run(db):
        return await db.scalar(select(Run.id))
    app.portal.call(run_redact.redact_run, _db(app, run))
    assert _reload(app, MAIN)[0]["attached"] == FILES
    assert app.delete(f"/api/v1/conversations/{MAIN}").status_code == 200
    assert _kept(app) == []


def test_none_is_kept_when_the_chat_was_deleted_meanwhile(app):  # noqa: F811
    from arslan.companion.memory import MemoryError
    from server.orchestrator import memory
    from server.services import sub_sessions

    async def gone(db):
        db.add(ConversationContext(id=MAIN, kind=sub_sessions.DELETED))
        await db.commit()
    _db(app, gone)
    with pytest.raises(MemoryError):
        app.portal.call(lambda: memory.add_message(MAIN, "user", "one", attached=FILES))
    assert _kept(app) == []
