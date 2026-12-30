"""The links to the pages a reply read stand under it on the iPhone alone: in its history (`chat.history.result`) and in
the final `chat.event`, for which the Bridge puts `stream_end`'s `links_text` after the text it streamed. The reply
itself, as the window shows it and the next turn's model reads it, holds none. The turns go over the window's own
socket, on a stand-in model and a stand-in network."""
import asyncio
import json

import pytest
from sqlalchemy import select, update

from arslan.companion.source_links import LABELS
from server.db.models import ArslanMessage, Run, RunStep
from server.orchestrator import tool_batch, tool_loop
from server.services import execution_context, ocr_fallback, opened_pages, run_redact, scheduler, sub_sessions
from tests.server.test_keep_tool_context import _claude_turn_one
from tests.server.test_opened_pages import CHOICE, ENDED, SITE, _calls, _open, model  # noqa: F401
from tests.server.test_pasted_images_across_turns import data_dir  # noqa: F401
from tests.server.test_side_chat_attachments import MAIN, _chat, _db, app  # noqa: F401
from tests.server.test_web_extract_page_fetch import hermetic  # noqa: F401


def _footer(*pages, language="en") -> str:
    """As it was written into the reply until now."""
    heading, whole, _, partial = LABELS[language]
    return f"\n\n---\n\n{heading}\n\n" + "\n".join(
        f"- [{n}]({url}) — {partial if cut else whole}" for n, (url, cut) in enumerate(pages, 1))


FOOTER = _footer((ENDED["url"], False))


def _ended(app):  # noqa: F811
    async def ended(db):
        for _ in range(500):
            if "recording" not in (await db.scalars(select(Run.status))).all():
                return True
            await db.rollback()
            await asyncio.sleep(0.01)
    assert _db(app, ended)


def _say(app, content="look it up", cid=MAIN) -> tuple[str, dict]:  # noqa: F811
    """One turn: the text it streamed, and the frame it ended with."""
    streamed = ""
    with app.websocket_connect(f"/ws/arslan/{cid}") as ws:
        assert ws.receive_json()["type"] == "history"
        ws.send_json({"type": "user_message", "content": content})
        while (frame := ws.receive_json())["type"] != "stream_end":
            streamed += frame["content"] if frame["type"] == "stream_chunk" else ""
        _ended(app)
    return streamed, frame


def _phone(app, cid=MAIN, path="", **query) -> list[str]:  # noqa: F811
    """The replies' texts as the phone's history has them."""
    got = app.get(f"/api/v1/phone/conversations/{cid}{path}/history", params=query)
    assert got.status_code == 200, got.text
    return [m["text"] for m in got.json()["messages"] if m["role"] != "user"]


def _window(app, cid=MAIN) -> list[str]:  # noqa: F811
    with app.websocket_connect(f"/ws/arslan/{cid}") as ws:
        return [m["content"] for m in ws.receive_json()["messages"] if m["role"] != "user"]


def test_the_reply_holds_no_links_and_the_phone_has_them_live_and_in_its_history(app, model):  # noqa: F811
    sent = model(_calls(_open("/start")), "Here it is.", "And again.")
    streamed, end = _say(app)
    assert streamed == "Here it is." and end["links_text"] == FOOTER
    assert _phone(app) == [streamed + end["links_text"]]
    assert "links_text" not in _say(app)[1]
    assert _phone(app) == ["Here it is." + FOOTER, "And again."] and _window(app) == ["Here it is.", "And again."]

    async def read(db):
        return [list(row) for row in await db.execute(select(ArslanMessage.content, ArslanMessage.display_content,
                                                             Run.final_output).join(Run, Run.id == ArslanMessage.run_id))]
    held = json.dumps([sent, _db(app, read)])
    assert held.count("Here it is.") >= 3 and LABELS["en"][0] not in held


@pytest.mark.parametrize("language", ["zh", "ja", "de", "es", "fr"])
def test_in_the_language_of_the_app(app, model, monkeypatch, language):  # noqa: F811
    async def chosen():
        return language
    monkeypatch.setattr(ocr_fallback, "current_ui_language", chosen)
    model(_calls(_open("/start")), "Here it is.")
    streamed, end = _say(app)
    assert _phone(app) == [streamed + end["links_text"]] == ["Here it is." + _footer((ENDED["url"], False), language=language)]


def test_a_page_read_in_part_says_so_and_twelve_are_the_most(app, model, monkeypatch):  # noqa: F811
    model(_calls(("web_extract", {"url": f"{SITE}/p0", "max_chars": 1000})),
          *[_calls(_open(f"/p{n}")) for n in range(1, 14)], "Here it is.")
    streamed, end = _say(app)
    assert end["links_text"] == _footer(*[(f"{SITE}/p{n}", False) for n in range(12)])

    async def cut(db):
        step = (await db.scalars(select(RunStep).where(RunStep.kind == "tool_call").order_by(RunStep.seq))).first()
        step.ref = {**step.ref, "page": {**step.ref["page"], "partial": True}}
        await db.commit()
    _db(app, cut)
    assert _phone(app) == [streamed + _footer(*[(f"{SITE}/p{n}", n == 0) for n in range(12)])]


@pytest.mark.parametrize("asked", [
    "sum up https://pages.example/walnut-ferry?q=1", "sum up https://pages.example/walnut-ferry?q=1#part, please",
    "sum up http://www.pages.example/walnut-ferry/?q=1.", "(https://PAGES.example:443/walnut%2Dferry?q=1)",
    "Reply only with the title.",
    f"look\n\nAttached from iPhone: a.txt → /x/a.txt\n{SITE}/walnut-ferry?q=1",
])
def test_none_for_a_link_the_user_gave_or_a_reply_asked_for_word_for_word(app, model, asked):  # noqa: F811
    model(_calls(_open("/walnut-ferry?q=1")), "Here it is.")
    assert "links_text" not in _say(app, asked)[1]
    assert _phone(app) == _phone(app, limit=1) == ["Here it is."]


@pytest.mark.parametrize("asked", [
    "sum up https://pages.example/", "sum up https://pages.example/walnut-ferry", "https://other.example/walnut-ferry?q=1",
    "look\n\nAttached from iPhone: reply only.txt → /x/a.txt"])
def test_one_for_any_other_page(app, model, asked):  # noqa: F811
    model(_calls(_open("/walnut-ferry?q=1")), "Here it is.")
    streamed, end = _say(app, asked)
    assert _phone(app) == [streamed + end["links_text"]] == ["Here it is." + FOOTER]


def test_a_link_in_an_earlier_message_is_not_this_ones(app, model):  # noqa: F811
    model("Hello.", _calls(_open("/walnut-ferry?q=1")), "Here it is.")
    _say(app, f"keep {SITE}/walnut-ferry?q=1 in mind")
    assert _say(app)[1]["links_text"] == FOOTER and _phone(app) == ["Hello.", "Here it is." + FOOTER]


def test_a_scheduled_run_has_them_too_but_not_for_the_link_in_its_own_prompt(app, model):  # noqa: F811
    model(_calls(_open("/plain.txt"), _open("/start")), "Here it is.")
    app.portal.call(scheduler.run_arslan_turn, MAIN, f"read {SITE}/plain.txt")
    _ended(app)
    assert _phone(app) == ["Here it is." + FOOTER]


@pytest.mark.parametrize("text", ["", "I read it."])
def test_none_under_a_choice_card(app, model, monkeypatch, text):  # noqa: F811
    monkeypatch.setattr(tool_batch, "_shown", lambda _turn_text: text)
    model(_calls(_open("/start")), _calls(CHOICE))
    assert "links_text" not in _say(app)[1] and LABELS["en"][0] not in _phone(app)[0]


@pytest.mark.parametrize("what", [{"job_outcome": "done"}, {"background_end": "{}"}])
def test_none_under_a_jobs_result_or_a_commands_end(app, model, what):  # noqa: F811
    model(_calls(_open("/start")), "Here it is.")
    _say(app)

    async def post(db):
        db.add(ArslanMessage(conversation_id=MAIN, role="arslan", content="The job's.",
                             run_id=await db.scalar(select(Run.id)), **what))
        await db.commit()
    _db(app, post)
    assert _phone(app) == ["Here it is." + FOOTER, "The job's."]


@pytest.mark.parametrize("language", LABELS)
def test_a_reply_stored_with_them_in_its_text_has_them_once(app, model, language):  # noqa: F811
    model(_calls(_open("/start")), "Here it is.")
    _say(app)
    old = "Here it is." + _footer((f"{SITE}/start", False), language=language)

    async def before(db):
        await db.execute(update(ArslanMessage).where(ArslanMessage.role == "arslan").values(display_content=old))
        await db.commit()
    _db(app, before)
    assert _phone(app) == _window(app) == [old]


def test_erased_details_take_them(app, model):  # noqa: F811
    async def erased():
        await run_redact.redact_run(execution_context.current_run_id())
        return "Second."
    model(_calls(_open("/start")), "First.", _calls(_open("/start")), erased)
    _say(app)
    assert "links_text" not in _say(app)[1] and _phone(app) == ["First." + FOOTER, "Second."]
    app.portal.call(run_redact.redact_all)
    assert _phone(app) == ["First.", "Second."]


def test_a_sub_sessions_transcript_has_them_and_still_no_run(app, model):  # noqa: F811
    async def child(db):
        db.add(ArslanMessage(conversation_id=MAIN, role="user", content="the commander's words"))
        await sub_sessions.create_child(db, MAIN, "c-kid")
        await db.commit()
    _db(app, child)
    model(_calls(_open("/start")), "Here it is.")
    _say(app, cid="c-kid")
    assert _phone(app, path="/sub-sessions/c-kid") == ["Here it is." + FOOTER]
    got = app.get(f"/api/v1/phone/conversations/{MAIN}/sub-sessions/c-kid/history").json()["messages"]
    assert all("run_id" not in m and m["attachments"] == [] for m in got)


async def test_a_turn_that_read_pages_is_replayed_as_the_model_had_it(execution_db, monkeypatch):
    """Links added to the reply made it another than the model's, and every such turn went to the next one as text."""
    monkeypatch.setattr(opened_pages, "live", lambda: [ENDED])
    await _claude_turn_one(monkeypatch, "c-native", [])
    async with execution_db() as db:
        row = await db.scalar(select(ArslanMessage).where(ArslanMessage.role == "arslan"))
    assert row.native_turn and row.display_content == "The first boat is at 07:40."


@pytest.mark.parametrize("asked", ["is https://xn--n3h.net/x still up?", "I wrote https://xn--your-domain.com"])
def test_an_address_that_is_none_costs_nobody_the_reply(app, model, asked):  # noqa: F811
    model(_calls(_open("/start")), "Here it is.")
    streamed, end = _say(app, asked)
    assert _phone(app) == [streamed + end["links_text"]] == ["Here it is." + FOOTER] and _window(app) == ["Here it is."]


def test_links_that_cannot_be_written_cost_nobody_the_reply(app, model, monkeypatch):  # noqa: F811
    async def fails(*_):
        raise OSError("made up")
    monkeypatch.setattr(opened_pages, "links", fails)
    model(_calls(_open("/start")), "Here it is.")
    streamed, end = _say(app)
    assert streamed == "Here it is." and end["message_id"] and "links_text" not in end and _window(app) == ["Here it is."]


def test_a_model_that_writes_the_list_itself_gets_no_second_one(app, model):  # noqa: F811
    model(_calls(_open("/start")), "Here it is." + FOOTER)
    streamed, end = _say(app)
    assert "links_text" not in end and _phone(app) == [streamed] == ["Here it is." + FOOTER]


def test_none_under_an_empty_reply(app, monkeypatch):  # noqa: F811
    async def nothing(**_kwargs):
        return {"final": "", "tool_trace": []}
    monkeypatch.setattr(tool_loop, "run_native", nothing)
    monkeypatch.setattr(opened_pages, "live", lambda: [ENDED])

    async def opened(db, runs):
        return {run: [ENDED] for run in runs}
    monkeypatch.setattr(opened_pages, "of_runs", opened)
    assert "links_text" not in _say(app)[1] and _phone(app) == [""]


def test_a_side_chats_reply_holds_none_either_and_the_phone_still_has_no_side_chat(app, model):  # noqa: F811
    model("Hello.")
    side = _chat(app, "side")
    model(_calls(_open("/start")), "Here it is.")
    streamed, end = _say(app, cid=side)
    assert [streamed] == ["Here it is."] == _window(app, side) and end["opened_pages"] == [ENDED]
    assert app.get(f"/api/v1/phone/conversations/{side}/history").status_code == 404
