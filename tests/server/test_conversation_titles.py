"""v0.1.69: a conversation's name is kept by the server (`conversation_titles`), so the window and the iPhone show the same
one. The user's name is never replaced; Arslan gives one when a turn ends, by the first message the user typed. The turns
go over the window's own socket, on a stand-in model; another stand-in answers for the name."""
import asyncio
import threading
from datetime import datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy import select

from arslan.models import LLMResponse
from server.db.companion_models import ConversationContext, Project
from server.db.migrations.versions import _0119_conversation_titles as m0119
from server.db.models import ArslanMessage, ArslanSummary, ConversationTitle, ScheduledTask
from server.orchestrator import memory, tool_loop
from server.services import (background_jobs, conversation_titles, llm_factory, phone_reads, run_registry, side_chats,
                             sub_sessions, titler)
from tests.server.conftest import undoable
from tests.server.test_run_command_confirm_flow import _collect_until
from tests.server.test_side_chat_attachments import _db, app  # noqa: F401

CID = "thread-1"
ASK = "Plan a three-day trip to the lakes, with a boat and a good bakery"
NAME = conversation_titles._name          # conftest pins it to nothing for the other tests
PHONE = "phone-0b0c6f0e-3a51-4c58-9d7e-1f2a3b4c5d6e"


class Model:
    """What answers for a name: each answer in turn, then the last one again. It waits while `held`."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []
        self.held, self.go = threading.Event(), threading.Event()
        self.go.set()

    async def chat(self, _system, user, **_kwargs):
        self.asked.append(user)
        self.held.set()
        while not self.go.is_set():
            await asyncio.sleep(0.01)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return LLMResponse(content=answer, tool_calls=[], usage={})


@pytest.fixture
def names(monkeypatch):
    """The turn's model says "Done."; returns what makes the model that answers for a name."""
    class Turn:
        async def chat(self, *_args, **_kwargs):
            return LLMResponse(content="Done.", tool_calls=[], usage={})
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Turn())
    monkeypatch.setattr(conversation_titles, "_name", NAME)
    monkeypatch.setattr(memory, "_unsaid_ids", set())            # ids of messages, and each test's database gives the same

    def answers(*said) -> Model:
        model = Model(*(said or ["Lake Trip Plan"]))

        async def adapter(_conversation_id):
            return model
        monkeypatch.setattr(titler, "_adapter", adapter)
        return model
    return answers


def _named(app) -> None:  # noqa: F811
    async def wait():
        while conversation_titles._naming:
            await asyncio.wait(set(conversation_titles._naming.values()))
    app.portal.call(wait)


def _say(app, text=ASK, cid=CID, *, wait=True, until="stream_end", **more) -> None:  # noqa: F811
    with app.websocket_connect(f"/ws/arslan/{cid}") as ws:
        assert ws.receive_json()["type"] == "history"
        ws.send_json({"type": "user_message", "content": text, **more})
        _collect_until(ws, until)
        ws.send_json({"type": "session_ended"})          # answered once the turn is over
        _collect_until(ws, "session_ended_ack")
    if wait:
        _named(app)


def _rows(app) -> dict[str, tuple[str, str]]:  # noqa: F811
    async def read(db):
        return {row.conversation_id: (row.title, row.by) for row in (await db.scalars(select(ConversationTitle))).all()}
    return _db(app, read)


def _add(app, *rows) -> None:  # noqa: F811
    async def add(db):
        db.add_all(rows)
        await db.commit()
    _db(app, add)


def _said(cid=CID, text=ASK, role="user", **more) -> ArslanMessage:
    return ArslanMessage(conversation_id=cid, role=role, content=text, **more)


def undo_last(app) -> None:  # noqa: F811
    async def last(db):
        return (await db.execute(select(sa.func.max(ArslanMessage.run_id), sa.func.max(ArslanMessage.id)))).one()
    run, message = _db(app, last)
    undoable(app, run)
    done = app.post(f"/api/v1/runs/{run}/checkpoint/restore", json={"what": "conversation", "last_message_id": message})
    assert done.status_code == 200, done.text


def _window(app) -> dict[str, str]:  # noqa: F811
    return {row["conversation_id"]: row["title"] for row in app.get("/api/v1/conversations").json()}


def _phone(app, **query) -> dict[str, str]:  # noqa: F811
    return {row["id"]: row["title"] for row in app.get("/api/v1/phone/conversations", params=query).json()["conversations"]}


def _rename(app, title, cid=CID):  # noqa: F811
    return app.put(f"/api/v1/conversations/{cid}/title", json={"title": title})


# ------------------------------------------------------------------ the user's name

def test_a_name_given_in_the_window_is_the_one_the_phone_shows(app):  # noqa: F811
    _add(app, _said())
    assert _phone(app) == _window(app) == {CID: ASK[:60]}
    assert _rename(app, "  Lake\n trip\x07 2027 ").json() == {"conversation_id": CID, "title": "Lake trip 2027"}
    assert _phone(app) == _window(app) == {CID: "Lake trip 2027"}
    assert _rename(app, "x" * 200).status_code == 200 and _phone(app) == {CID: "x" * 200}


@pytest.mark.parametrize("title", ["", " \n\t", "\x00\x07", "x" * 201])
def test_a_name_with_nothing_in_it_or_too_long_is_refused(app, title):  # noqa: F811
    _add(app, _said())
    assert _rename(app, title).status_code == 422 and _rows(app) == {}


def test_a_conversation_can_be_named_before_its_first_message(app, names):  # noqa: F811
    model = names()
    assert _rename(app, "Lakes").status_code == 200
    _say(app)
    assert _phone(app) == {CID: "Lakes"} and model.asked == []


async def test_the_routes_are_behind_the_windows_token(monkeypatch):
    import dataclasses

    from httpx import ASGITransport, AsyncClient

    from server import config
    from server.main import app as served
    monkeypatch.setattr(config, "settings", dataclasses.replace(config.settings, api_token="secret-tok"))
    async with AsyncClient(transport=ASGITransport(app=served), base_url="http://t") as client:
        assert (await client.put("/api/v1/conversations/c/title", json={"title": "x"})).status_code == 401
        assert (await client.post("/api/v1/conversations/titles", json={"titles": []})).status_code == 401


# ------------------------------------------------------------------ Arslan's name

def test_the_end_of_a_turn_names_the_conversation_by_the_first_message(app, names):  # noqa: F811
    model = names()
    _say(app)
    assert _rows(app) == {CID: ("Lake Trip Plan", "arslan")} and model.asked == [ASK]
    assert _phone(app) == _window(app) == {CID: "Lake Trip Plan"}
    _say(app, "and a second day")
    assert model.asked == [ASK]


def test_an_older_conversation_is_named_by_its_first_message_not_the_one_that_ended_now(app, names):  # noqa: F811
    model = names()
    _add(app, _said(text="Good morning.", role="arslan"), _said(), _said(text="Sure.", role="arslan"))
    _say(app, "and a second day")
    assert model.asked == [ASK]


@pytest.mark.parametrize("more", [{"source": "phone"}, {"came_in": "spoken"}])
def test_it_does_not_matter_where_it_began(app, names, more):  # noqa: F811
    names()
    _say(app, **more)
    assert _phone(app) == {CID: "Lake Trip Plan"}


def test_a_chat_the_phone_began_is_named(app, names):  # noqa: F811
    names()
    _add(app, ConversationContext(id=PHONE, kind="chat"))
    _say(app, cid=PHONE, source="phone")
    assert _phone(app) == {PHONE: "Lake Trip Plan"}


def test_a_task_the_phone_hands_over_is_named(app, names, monkeypatch):  # noqa: F811
    """Its work is a background job: no turn of the conversation's own ends."""
    names()

    async def start(*_args, **_kwargs):
        return SimpleNamespace(job_id="j")
    monkeypatch.setattr(background_jobs, "start", start)
    cid = app.portal.call(phone_reads.start_task, ASK, [])["conversation_id"]
    _named(app)
    assert _phone(app) == {cid: "Lake Trip Plan"}


def test_the_users_name_survives_a_titler_that_answers_later(app, names):  # noqa: F811
    model = names()
    model.go.clear()
    _say(app, wait=False)
    assert model.held.wait(10) and _rename(app, "My lakes").status_code == 200
    model.go.set()
    _named(app)
    assert _rows(app) == {CID: ("My lakes", "user")} and _phone(app) == {CID: "My lakes"}


def test_the_reply_and_the_next_turn_wait_for_no_name_and_one_is_asked_for_at_a_time(app, names):  # noqa: F811
    model = names()
    model.go.clear()
    _say(app, wait=False)
    assert model.held.wait(10)
    _say(app, "and a second day", wait=False)
    assert model.asked == [ASK] and _rows(app) == {}
    model.go.set()
    _named(app)
    assert _rows(app) == {CID: ("Lake Trip Plan", "arslan")}


@pytest.mark.parametrize("failure", [RuntimeError("model down"), "", '"."'])
def test_a_model_that_fails_stores_nothing_and_the_next_turn_tries_again(app, names, failure):  # noqa: F811
    model = names(failure, "Lake Trip Plan")
    _say(app)
    assert _rows(app) == {} and _phone(app) == {CID: ASK[:60]}
    _say(app, "and a second day")
    assert _rows(app) == {CID: ("Lake Trip Plan", "arslan")} and model.asked == [ASK, ASK]


def test_after_three_tries_that_gave_no_name_no_model_is_asked_again(app, names):  # noqa: F811
    model = names("")
    for more in (ASK, "one", "two", "three", "four"):
        _say(app, more)
    assert model.asked == [ASK] * 3 and _rows(app) == {}


@pytest.mark.parametrize("way", ["a goal's command", "a turn that only gives a text back"])
def test_a_turn_that_ends_on_another_way_names_it_too(app, monkeypatch, way):  # noqa: F811
    from server.orchestrator import arslan
    from server.services import personal_context, task_context
    later = []
    monkeypatch.setattr(conversation_titles, "name_later", later.append)

    async def goes(*_args, **_kwargs):
        return True
    if way == "a goal's command":
        monkeypatch.setattr(arslan, "_goal_command", goes)
    else:
        monkeypatch.setattr(arslan, "_handle_answer", goes)
        monkeypatch.setattr(task_context, "precise_text_request", lambda _text: True)
        context = personal_context.TaskMemoryContext("t", "r", CID)
        monkeypatch.setattr(personal_context, "current", lambda: context)

    async def turn():
        await arslan.handle_user_message(CID, ASK, lambda _event: None, came_in=("typed", None))
    app.portal.call(turn)
    assert later == [CID]


def test_a_turn_he_stopped_names_it_too(app, names, monkeypatch):  # noqa: F811
    names()

    class Slow:
        async def chat(self, *_args, **_kwargs):
            await asyncio.Event().wait()
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Slow())
    with app.websocket_connect(f"/ws/arslan/{CID}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": ASK})
        run = next(f for f in _collect_until(ws, "stream_start") if f["type"] == "stream_start")["run_id"]

        async def stop():
            assert run_registry.cancel(run)
        app.portal.call(stop)
        _collect_until(ws, "run_cancelled")
        ws.send_json({"type": "session_ended"})
        _collect_until(ws, "session_ended_ack")
    _named(app)
    assert _rows(app) == {CID: ("Lake Trip Plan", "arslan")}


def test_the_pictures_lines_are_not_part_of_what_it_is_named_by(app, names):  # noqa: F811
    from server.services import pasted_images
    model = names()
    _add(app, _said(text=f"{ASK}\n{pasted_images.PICTURE_LINE} map.png]"), _said(text="Nice.", role="arslan"))
    _say(app, "thanks")
    assert model.asked == [f"{ASK}\n{pasted_images.for_side_call(f'{pasted_images.PICTURE_LINE} map.png]')}"]


# ------------------------------------------------------------------ what Arslan gives no name

def _sub(_db):
    return [ConversationContext(id=CID), ConversationContext(id="sub-1", kind="sub", parent_id=CID),
            _said("sub-1", source=sub_sessions.BRIEF_SOURCE)]


NOT_NAMED = {
    "a sub-session": ("sub-1", _sub),
    "a side chat": ("side-1", lambda _: [_said(), ConversationContext(id="side-1", kind="side", parent_id=CID)]),
    "a quick question": (PHONE, lambda _: [ConversationContext(id=PHONE, kind="quick")]),
    "a quick question whose kind was not stored": (PHONE, lambda _: []),
    "a scheduled task's own": ("scheduled-1", lambda _: []),
    "a temporary one": (CID, lambda _: [ConversationContext(id=CID, temporary=True)]),
}


@pytest.mark.parametrize("what", NOT_NAMED)
def test_not_named(app, names, what):  # noqa: F811
    model = names()
    cid, rows = NOT_NAMED[what]
    _add(app, *rows(None))
    _say(app, cid=cid)
    _say(app, "and more", cid=cid)
    assert _rows(app) == {} and model.asked == []


def test_nor_one_with_no_message_he_typed(app, names):  # noqa: F811
    model = names()
    _add(app, _said(text="Reminder: water the plants", role="arslan"), _said("back", source=side_chats.BACK_SOURCE))

    async def ask(cid):
        conversation_titles.name_later(cid)
    for cid in (CID, "back"):
        app.portal.call(ask, cid)
        _named(app)
    assert _rows(app) == {} and model.asked == []


def test_a_first_message_he_took_back_gives_no_name_and_asks_no_model(app, names):  # noqa: F811
    """A call misheard it. The lists go on showing what they show him of it."""
    model = names()
    _add(app, _said(text=memory.UNSAID, display_content="Order thirty boats"), _said(text="Stopped.", role="arslan"))
    for more in ("good morning", "and another thing"):
        _say(app, more)
        assert _phone(app) == _window(app) == {CID: "Order thirty boats"}
    assert _rows(app) == {} and model.asked == []


def test_nor_does_a_temporary_one_keep_one(app):  # noqa: F811
    assert _rename(app, "Lakes").status_code == 200
    made = app.put(f"/api/v1/conversations/{CID}/context", json={"expected_version": 0, "temporary": True})
    assert made.status_code == 200, made.text
    assert _rows(app) == {}
    assert _rename(app, "Lakes").status_code == 404 and _rows(app) == {}


def test_a_message_a_deleted_memory_came_from_goes_to_no_model(app, names):  # noqa: F811
    from server.db.models import MemorySuppression
    model = names()

    async def suppress(db):
        first = _said()
        db.add(first)
        await db.flush()
        db.add(MemorySuppression(entry_id="gone", source_kind="message_id", source_id=str(first.id),
                                 cutoff_at=datetime(2027, 1, 1)))
        await db.commit()
    _db(app, suppress)
    _say(app, "good morning")
    assert _rows(app) == {} and model.asked == []


def test_a_first_message_the_model_no_longer_gets_itself_goes_to_none(app, names):  # noqa: F811
    """Of a long conversation the model gets a summary. It may have been switched since: the one asked now never had the
    first message."""
    model = names()

    async def folded(db):
        db.add_all(rows := [_said(), _said(text="Sure.", role="arslan")])
        await db.flush()
        db.add(ArslanSummary(conversation_id=CID, summary="A trip.", up_to_message_id=rows[-1].id))
        await db.commit()
    _db(app, folded)
    _say(app, "and a second day")
    assert _rows(app) == {} and model.asked == []
    app.post("/api/v1/conversations/titles", json={"titles": [{"conversation_id": CID, "title": "Lakes", "by": "arslan"}]})
    assert _rows(app) == {CID: ("Lakes", "arslan")}          # one the window has for it already is taken all the same


async def _first_id(db) -> int:
    return await db.scalar(select(sa.func.min(ArslanMessage.id)).where(ArslanMessage.role == "user"))


@pytest.mark.parametrize("when", ["before the name is there", "after it"])
def test_a_first_message_he_takes_back_takes_its_name_along(app, names, when):  # noqa: F811
    model = names()
    if when != "after it":
        model.go.clear()
    _say(app, "Order thirty boats", wait=when == "after it")
    assert model.held.wait(10)
    first = _db(app, _first_id)
    app.portal.call(memory.unsaid, CID, first)
    model.go.set()
    _named(app)
    assert _rows(app) == {} and _phone(app) == {CID: "Order thirty boats"}


def test_a_later_message_he_takes_back_leaves_the_name_and_so_it_is_with_his_own(app, names):  # noqa: F811
    names()
    _say(app)
    _say(app, "Order thirty boats")

    async def last(db):
        return await db.scalar(select(sa.func.max(ArslanMessage.id)).where(ArslanMessage.role == "user"))
    app.portal.call(memory.unsaid, CID, _db(app, last))
    assert _rows(app) == {CID: ("Lake Trip Plan", "arslan")}
    _rename(app, "My lakes")
    app.portal.call(memory.unsaid, CID, _db(app, _first_id))
    assert _rows(app) == {CID: ("My lakes", "user")}


def test_an_undone_first_turn_takes_its_name_along_and_the_next_one_gives_another(app, names):  # noqa: F811
    model = names("Boat Order", "Lake Trip Plan")
    _say(app, "Order thirty boats")
    assert _rows(app) == {CID: ("Boat Order", "arslan")}
    undo_last(app)
    assert _rows(app) == {}
    _say(app)
    assert _rows(app) == {CID: ("Lake Trip Plan", "arslan")} and model.asked == ["Order thirty boats", ASK]


def test_a_name_that_comes_after_the_undo_isnt_given_to_the_message_that_has_its_number_now(app, names):  # noqa: F811
    model = names("Boat Order")
    model.go.clear()
    _say(app, "Order thirty boats", wait=False)
    assert model.held.wait(10)
    before = _db(app, _first_id)
    undo_last(app)
    _add(app, _said(id=before))
    model.go.set()
    _named(app)
    assert _rows(app) == {}


# ------------------------------------------------------------------ the lists

def test_a_scheduled_conversation_shows_its_task_unless_the_user_named_it(app):  # noqa: F811
    _add(app, ScheduledTask(name="Read the news", prompt="p", schedule_kind="interval", interval_s=3600,
                            conversation_id="scheduled-own"),
         _said("scheduled-own", "Nothing new.", role="arslan"), _said("scheduled-own", "and tomorrow?"))
    assert _phone(app) == {"scheduled-own": "Read the news"}
    _rename(app, "Paper", "scheduled-own")
    assert _phone(app) == _window(app) == {"scheduled-own": "Paper"}


def test_so_does_one_whose_task_has_no_conversation_written_down(app):  # noqa: F811
    _add(app, ScheduledTask(id=7, name="Read the news", prompt="p", schedule_kind="interval", interval_s=3600),
         _said("scheduled-7", "Nothing new.", role="arslan"), _said("scheduled-7", "and tomorrow?"))
    assert _phone(app) == _window(app) == {"scheduled-7": "Read the news"}


def test_a_sub_session_is_called_the_same_on_both(app):  # noqa: F811
    _add(app, _said(), ConversationContext(id=CID), ConversationContext(id="sub-1", kind="sub", parent_id=CID),
         _said("sub-1", "FRAMED find a bakery", display_content="find a bakery", source=sub_sessions.BRIEF_SOURCE))

    def on_the_phone():
        details = app.get(f"/api/v1/phone/conversations/{CID}/history").json()["details"]
        return [row["title"] for row in details["sub_sessions"]]
    assert on_the_phone() == [_window(app)["sub-1"]] == ["find a bakery"]
    _rename(app, "Bakeries", "sub-1")
    assert on_the_phone() == [_window(app)["sub-1"]] == ["Bakeries"]


# ------------------------------------------------------------------ it goes with the conversation

def test_every_other_place_that_names_a_conversation_shows_the_same_name(app):  # noqa: F811
    """The island, the permission page, a project's list, and both lists of the Progress page."""
    from server.api import desktop, permissions, projects
    from server.services import desktop_status, progress, progress_page
    _add(app, _said(), _said("thread-2", "What is a sluice"))
    _rename(app, "Boats & bakeries")

    async def read(db):
        async def project(*_a):
            return SimpleNamespace(id="p")
        with pytest.MonkeyPatch.context() as patch:
            db.add(Project(id="p", name="Trips"))
            await db.flush()
            for cid in (CID, "thread-2"):
                await db.merge(ConversationContext(id=cid, project_id="p"))
            await db.flush()
            patch.setattr(projects, "_project", project)
            in_project = {row["conversation_id"]: row["opening"]
                          for row in await projects.conversations("p", SimpleNamespace(db=db))}

            async def commanders(_db, _ids):
                return {"sub-1": CID, "sub-2": "thread-2"}
            patch.setattr(sub_sessions, "commanders", commanders)
            patch.setattr(desktop_status, "under_commanders", lambda _feed, _tops, names: names)
            island = await desktop._under_commanders(db, {}, named=True)

            patch.setattr(progress_page, "_cards", lambda _runs: ({}, [{"conversation_id": CID}, {"conversation_id": "thread-2"}]))
            patch.setattr(progress_page, "_list", lambda *args: args[-1])
            page = await progress_page.listing(db, 7)
        waiting = await progress._titles(db, [SimpleNamespace(conversations={CID, "thread-2"}, projects=set(), scheduled=set())])
        rules = await permissions._titles(db, {CID, "thread-2"})
        return in_project, island, page, {cid: name for (_, cid), name in waiting.items()}, rules
    for names in _db(app, read):
        assert names == {CID: "Boats & bakeries", "thread-2": "What is a sluice"}


def test_a_deleted_conversation_takes_its_name_along_and_its_tree_s(app):  # noqa: F811
    _add(app, _said(), _said("other"), ConversationContext(id=CID),
         ConversationContext(id="sub-1", kind="sub", parent_id=CID),
         ConversationContext(id="side-1", kind="side", parent_id=CID),
         *(ConversationTitle(conversation_id=cid, title="A name", by="user") for cid in (CID, "sub-1", "side-1", "other")))
    assert app.delete(f"/api/v1/conversations/{CID}?sub_sessions=delete").status_code == 200
    assert _rows(app) == {"other": ("A name", "user")}
    assert _rename(app, "Back again").status_code == 404 and _rows(app) == {"other": ("A name", "user")}


def test_a_titler_that_answers_after_the_delete_brings_nothing_back(app, names):  # noqa: F811
    model = names()
    model.go.clear()
    _say(app, wait=False)
    assert model.held.wait(10) and app.delete(f"/api/v1/conversations/{CID}").status_code == 200
    model.go.set()
    _named(app)
    assert _rows(app) == {}


# ------------------------------------------------------------------ what a window kept itself until now

def _hand_over(app, *held) -> None:  # noqa: F811
    got = app.post("/api/v1/conversations/titles", json={"titles": [
        {"conversation_id": cid, "title": title, "by": by} for cid, title, by in held]})
    assert got.status_code == 200, got.text


def test_the_names_a_window_held_are_the_phones(app):  # noqa: F811
    _add(app, _said("a"), _said("b"))
    _hand_over(app, ("a", "My lakes", "user"), ("b", "Lake Trip Plan", "arslan"), ("empty", "For later", "user"))
    assert _rows(app) == {"a": ("My lakes", "user"), "b": ("Lake Trip Plan", "arslan"), "empty": ("For later", "user")}
    assert _phone(app) == {"a": "My lakes", "b": "Lake Trip Plan"}


def test_a_cut_of_the_message_is_not_handed_over_as_a_name_unless_he_typed_it(app):  # noqa: F811
    _add(app, *(_said(cid) for cid in "abcd"))
    _hand_over(app, ("a", ASK[:60], "arslan"), ("b", titler._fallback(ASK), "arslan"), ("c", ASK[:60], "user"),
               ("d", "New Session", "user"), ("x" * 101, "Too long an id", "user"), ("e", " \n", "user"))
    assert _rows(app) == {"c": (ASK[:60], "user"), "d": ("New Session", "user")}


def test_a_hand_over_never_replaces_a_name_he_gave_since(app):  # noqa: F811
    """Two windows hand theirs over, and he renames in between."""
    _add(app, _said())
    _hand_over(app, (CID, "Lake Trip Plan", "arslan"))
    _hand_over(app, (CID, "Another Trip", "arslan"))
    assert _rows(app) == {CID: ("Lake Trip Plan", "arslan")}
    _hand_over(app, (CID, "The first window's", "user"))
    assert _rows(app) == {CID: ("The first window's", "user")}
    _rename(app, "Lakes")
    _hand_over(app, (CID, "The second window's", "user"), (CID, "Lake Trip Plan", "arslan"))
    assert _rows(app) == {CID: ("Lakes", "user")}


def test_a_hand_over_gives_none_to_what_arslan_does_not_name_or_what_is_gone(app):  # noqa: F811
    _add(app, *_sub(None), _said("scheduled-1"), _said("gone"), _said("misheard", memory.UNSAID, display_content="Buy boats"))
    app.delete("/api/v1/conversations/gone")
    _hand_over(app, *((cid, "A name", "arslan") for cid in ("sub-1", "scheduled-1", "gone", "misheard")),
               ("gone", "A name", "user"))
    assert _rows(app) == {}


# ------------------------------------------------------------------ the table

def test_the_migration_only_adds_and_can_run_again(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        m0119.upgrade_sync(connection)
        connection.execute(sa.insert(ConversationTitle), {"conversation_id": "c", "title": "Lakes", "by": "user"})
        m0119.upgrade_sync(connection)
        assert connection.execute(select(ConversationTitle.title, ConversationTitle.by)).all() == [("Lakes", "user")]
        columns = {row[1]: (row[2], bool(row[3])) for row in connection.exec_driver_sql("PRAGMA table_info(conversation_titles)")}
    engine.dispose()
    assert columns == {column.name: (str(column.type), not column.nullable) for column in ConversationTitle.__table__.c}


async def test_the_model_asked_is_the_conversations_own(monkeypatch):
    """`generate_title` with `cut` off is the same request; only a cut is None."""
    built = []

    async def own(conversation_id):
        built.append(conversation_id)
        return Model("Lake Trip Plan")

    async def not_temporary(_conversation_id):
        return False
    monkeypatch.setattr(llm_factory, "build_conversation_adapter", own)
    from server.services import task_context
    monkeypatch.setattr(task_context, "is_temporary", not_temporary)
    assert await titler.generate_title(ASK, CID, cut=False) == "Lake Trip Plan" and built == [CID]
