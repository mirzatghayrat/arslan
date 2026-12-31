"""A reply carries the web pages Arslan opened for it (`opened_pages`): on the frame that ends it and in the window's
history, and nowhere else. The turns go over the window's own socket, on a stand-in model and a stand-in network."""
import asyncio
import json
import socket
import time
from datetime import datetime

import httpx
import pytest
from sqlalchemy import func, select, update

from arslan.models import LLMResponse
from server.db.models import ArslanMessage, Run, RunStep
from server.orchestrator import run_trace, tool_batch, tool_loop
from server.registry import net_pin
from server.services import (agent_browser, background_jobs, conversation_search, execution_context, opened_pages,
                             recap_service, run_redact, run_registry, sub_sessions)
from tests.server.conftest import undoable
from tests.server.test_pasted_images_across_turns import data_dir  # noqa: F401
from tests.server.test_side_chat_attachments import MAIN, _chat, _db, app  # noqa: F401
from tests.server.test_web_extract_page_fetch import _addrinfo, hermetic, serve  # noqa: F401

SITE = "https://pages.example"
TITLE = "Zebra quartz & co"
ENDED = {"url": f"{SITE}/walnut-ferry?q=1", "title": TITLE}
PLAIN = {"url": f"{SITE}/plain.txt", "title": None}


def _html(title: str) -> str:
    return f"<html><head><title>{title}</title></head><body><article><p>{'The body of the page. ' * 20}</p></article></body></html>"


def _site(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/start":
        return httpx.Response(302, headers={"location": "/walnut-ferry?q=1#part"})
    if path == "/signed":
        return httpx.Response(302, headers={"location": "/walnut-ferry?q=1&access_token=made-up"})
    if path == "/plain.txt":
        return httpx.Response(200, text="plain text", headers={"content-type": "text/plain"})
    if path == "/empty":
        return httpx.Response(200, html="<html><head><title>Empty</title></head><body></body></html>")
    if path == "/gone":
        return httpx.Response(404, html=_html("Gone"))
    return httpx.Response(200, html=_html("\n  Zebra quartz &amp; co "))


def _calls(*calls) -> LLMResponse:
    return LLMResponse(usage={}, content="", tool_calls=[
        {"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": args}}
        for n, (name, args) in enumerate(calls)])


def _open(path: str) -> tuple[str, dict]:
    return "web_extract", {"url": f"{SITE}{path}"}


@pytest.fixture
def model(monkeypatch):
    """`model(reply, …)`: the replies of the model, in order; returns what it was sent. Each may be a function."""
    serve(monkeypatch, _site)

    def scripted(*replies):
        sent, left = [], list(replies)

        class Adapter:
            async def chat(self, system, user, history=None, tools=None):
                sent.append(json.dumps([system, user, history], default=str))
                reply = left.pop(0)
                reply = await reply() if callable(reply) else reply
                return reply if isinstance(reply, LLMResponse) else LLMResponse(usage={}, content=reply)
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Adapter())
        return sent
    return scripted


def _say(app, cid: str = MAIN, until=("stream_end",)) -> dict:  # noqa: F811
    """One turn, waited for until its run is recorded; the frame it ended with."""
    with app.websocket_connect(f"/ws/arslan/{cid}") as ws:
        assert ws.receive_json()["type"] == "history"
        ws.send_json({"type": "user_message", "content": "look it up"})
        while (frame := ws.receive_json())["type"] not in until:
            pass

        async def ended(db):
            for _ in range(500):
                if "recording" not in (await db.scalars(select(Run.status))).all():
                    return True
                await db.rollback()
                await asyncio.sleep(0.01)
        assert _db(app, ended)
    return frame


def _replies(app, cid: str = MAIN) -> list[dict]:  # noqa: F811
    with app.websocket_connect(f"/ws/arslan/{cid}") as ws:
        return [m for m in ws.receive_json()["messages"] if m["role"] != "user"]


def _pages(app, cid: str = MAIN) -> list:  # noqa: F811
    return [reply.get("opened_pages") for reply in _replies(app, cid)]


def _steps(app) -> str:  # noqa: F811
    async def read(db):
        return json.dumps([list(row) for row in await db.execute(select(RunStep.ref, RunStep.detail))])
    return _db(app, read)


def _run(app) -> int:  # noqa: F811
    async def read(db):
        return await db.scalar(select(Run.id).order_by(Run.id.desc()))
    return _db(app, read)


@pytest.mark.parametrize("kind", ["main", "side"])
def test_the_reply_and_a_reload_have_the_pages_that_gave_text_where_they_ended(app, model, kind):  # noqa: F811
    model("Hello.")                  # to its parent, for a side chat
    cid = _chat(app, kind)
    model(_calls(_open("/start")), _calls(_open("/plain.txt")), _calls(_open("/gone")), _calls(_open("/empty")),
          _calls(_open("/walnut-ferry?q=1#other")), "Here it is.", "You are welcome.")
    assert _say(app, cid)["opened_pages"] == [ENDED, PLAIN]
    assert "opened_pages" not in _say(app, cid)
    first, second = _replies(app, cid)
    assert first["opened_pages"] == [ENDED, PLAIN] and "opened_pages" not in second


def test_pages_read_side_by_side_stand_in_the_order_asked(app, model):  # noqa: F811
    model(_calls(_open("/plain.txt"), _open("/start")), "Here it is.")
    assert _say(app)["opened_pages"] == [PLAIN, ENDED] == _pages(app)[0]


def test_an_address_that_names_a_secret_is_left_out_and_never_on_the_step(app, model):  # noqa: F811
    """Also one that a redirect made so: nothing of it is kept but what the call was asked for."""
    model(_calls(_open("/signed")), _calls(_open("/page?password=made-up")), _calls(_open("/start")), "Here it is.")
    assert _say(app)["opened_pages"] == [ENDED] == _pages(app)[0]

    async def read(db):
        return [ref.get("page") for ref in await db.scalars(select(RunStep.ref).where(
            RunStep.kind == "tool_call").order_by(RunStep.seq))]
    assert _db(app, read) == [None, None, ENDED] and "access_token" not in _steps(app)


CUT = {**ENDED, "partial": True}


def test_a_page_read_in_part_says_so_unless_it_was_read_whole_too(app, model):  # noqa: F811
    path, part = _open("/start")
    part = (path, {**part, "max_chars": 20})
    sent = model(_calls(part), "One.", _calls(part), _calls(_open("/start")), "Two.", _calls(_open("/start")), _calls(part), "Three.",
                 _calls(part), _calls(part), "Four.")
    assert [_say(app)["opened_pages"] for _ in range(4)] == [[CUT], [ENDED], [ENDED], [CUT]]
    assert _pages(app) == [[CUT], [ENDED], [ENDED], [CUT]]
    assert '"partial": true' not in "".join(sent).replace("\\", "")


def test_one_shortened_on_its_way_to_the_model_is_read_in_part(app, model, monkeypatch):  # noqa: F811
    """`tool_loop._web_read_feedback`: a text whose JSON is too long, though `web_extract` cut nothing."""
    async def fetch(url):
        run_trace.note_page(url, TITLE)
        return "\x01" * 39_000
    monkeypatch.setattr(net_pin, "_fetch_text", fetch)
    model(_calls(("web_extract", {"url": ENDED["url"], "max_chars": 40_000})), "Here it is.")
    assert _say(app)["opened_pages"] == [CUT] == _pages(app)[0]


@pytest.mark.parametrize("over", [0, 1])
def test_the_browsers_text_cut_at_its_limit_is_read_in_part(app, model, monkeypatch, over):  # noqa: F811
    head = f"### Page\n- Page URL: {ENDED['url']}\n- Page Title: {TITLE}\n### Snapshot\n"

    async def call(tool, arguments, *, who=None, on=None):
        return head + "x" * (agent_browser.TEXT_LIMIT - len(head) + over) if tool == "browser_snapshot" else ""
    monkeypatch.setattr(agent_browser._worker, "call", call)
    monkeypatch.setattr(agent_browser, "available", lambda: True)
    monkeypatch.setattr(agent_browser, "last_seen", lambda who: agent_browser.Page(SITE, "D1", ENDED["url"]))
    model(_calls(("browser_open", {"url": f"{SITE}/start"})), _calls(_open("/plain.txt")), "Here it is.")
    assert _say(app)["opened_pages"] == [CUT if over else ENDED, PLAIN] == _pages(app)[0]


def test_a_search_is_no_opened_page(app, model, monkeypatch):  # noqa: F811
    from server.registry import executors

    class Search:
        async def execute(self, args):
            return {"ok": True, "results": [{"title": TITLE, "url": ENDED["url"], "snippet": "x"}]}
    monkeypatch.setitem(executors.EXECUTORS, "web_search", Search())
    model(_calls(("web_search", {"query": "quartz"})), "Here it is.")
    assert "opened_pages" not in _say(app) and _pages(app) == [None]
    assert "web_search" in _steps(app)


def test_the_browsers_page_is_one_and_a_later_look_is_not(app, model, monkeypatch):  # noqa: F811
    at = {"url": ""}

    async def run(action, arguments, *, who=None, on=None):
        at["url"] = f"{SITE}/walnut-ferry?q=1" if action == "open" else f"{SITE}/moved"
        return f"### Page\n- Page URL: {at['url']}\n- Page Title: {TITLE}\n### Snapshot\n- text"
    monkeypatch.setattr(agent_browser, "run", run)
    monkeypatch.setattr(agent_browser, "available", lambda: True)
    monkeypatch.setattr(agent_browser, "last_seen", lambda who: agent_browser.Page(SITE, "D1", at["url"]))
    model(_calls(("browser_open", {"url": f"{SITE}/start"})), _calls(("browser_look", {})), "Here it is.")
    assert _say(app)["opened_pages"] == [ENDED] == _pages(app)[0]


def test_no_model_and_no_search_is_given_them_and_the_phone_has_only_the_link(app, model):  # noqa: F811
    sent = model(_calls(_open("/start")), "Here it is.", "And again.")
    _say(app)
    _say(app)
    assert _pages(app) == [[ENDED], None] and len(sent) == 3

    async def read(db):
        rows = [dict(row._mapping) for table in (ArslanMessage, Run)
                for row in (await db.execute(select(*table.__table__.c))).all()]
        return rows, await recap_service.get_recap(MAIN), [
            await conversation_search.search(word, for_model=model) for word in ("walnut", "Zebra") for model in (True, False)]
    phone = [app.get(f"/api/v1/phone/{path}") for path in (f"conversations/{MAIN}/history", f"runs/{_run(app) - 1}")]
    assert [got.status_code for got in phone] == [200, 200], [got.text for got in phone]
    said, shown = json.dumps([sent, _db(app, read)], default=str), json.dumps([got.json() for got in phone])
    assert "Here it is." in said and "The body of the page." in said
    for word in ("walnut-ferry", "Zebra", "opened_pages"):
        assert word not in said
    assert shown.count("walnut-ferry") == 1 and "Zebra" not in shown and "opened_pages" not in shown


def test_compaction_and_the_retention_sweep_leave_them(app, model):  # noqa: F811
    model(_calls(_open("/start")), "Here it is.")
    _say(app)

    async def compacted(db):
        await db.execute(update(ArslanMessage).values(tool_results=None, native_turn=None, native_receipt=None))
        await db.execute(update(Run).values(created_at=datetime(2020, 1, 1)))
        await db.commit()
    _db(app, compacted)
    assert app.portal.call(run_redact.sweep, 30) == 1
    assert _pages(app) == [[ENDED]]


@pytest.mark.parametrize("every", [False, True])
def test_erasing_the_details_takes_them(app, model, every):  # noqa: F811
    model(_calls(_open("/start")), "Here it is.")
    _say(app)
    assert "walnut-ferry" in _steps(app)
    app.portal.call(run_redact.redact_all) if every else app.portal.call(run_redact.redact_run, _run(app))
    assert _pages(app) == [None] and _replies(app)[0]["content"].startswith("Here it is.")
    assert "walnut-ferry" not in _steps(app) and "Zebra" not in _steps(app)


def test_a_turn_erased_while_it_goes_ends_without_them(app, model):  # noqa: F811
    async def erased():
        await run_redact.redact_run(execution_context.current_run_id())
        return "Here it is."
    model(_calls(_open("/start")), erased)
    assert "opened_pages" not in _say(app)
    assert _pages(app) == [None] and "walnut-ferry" not in _steps(app)


def test_deleting_the_conversation_takes_them_off_its_runs_alone(app, model):  # noqa: F811
    model(_calls(_open("/start")), "One.", _calls(_open("/start")), "Two.")
    _say(app)
    _say(app, "c-other")
    assert app.delete(f"/api/v1/conversations/{MAIN}").status_code == 200
    assert _steps(app).count("walnut-ferry") == 1 and _steps(app).count('"tool": "web_extract"') == 2
    assert _pages(app, "c-other") == [[ENDED]]


async def _job_result(db):
    """A background job's run and its posted result, as `background_jobs._report` leaves them."""
    run = Run(conversation_id=MAIN, user_message="x", status="completed", kind="host", epoch=1)
    db.add(run)
    await db.flush()
    db.add(RunStep(run_id=run.id, seq=0, kind="tool_call", ref={"tool": "web_extract", "ok": True, "page": ENDED}, detail={}))
    db.add(ArslanMessage(conversation_id=MAIN, role="arslan", content="The job's.", job_outcome="done", run_id=run.id))
    await db.commit()


def _kept(app) -> list[bool]:  # noqa: F811
    """For each run, in order: whether its step still has the page."""
    async def read(db):
        return [bool(ref.get("page")) for ref in await db.scalars(select(RunStep.ref).where(
            RunStep.kind == "tool_call", RunStep.ref["tool"].as_string() == "web_extract").order_by(RunStep.run_id))]
    return _db(app, read)


def test_an_undo_takes_them_off_the_runs_it_takes_back_a_jobs_too(app, model):  # noqa: F811
    model(*[part for word in ("One.", "Two.", "Three.") for part in (_calls(_open("/start")), word)])
    _say(app)
    _say(app)
    second = _run(app)
    _db(app, _job_result)
    _say(app)
    assert _kept(app) == [True] * 4

    async def last(db):
        return await db.scalar(select(func.max(ArslanMessage.id)))
    undo = {"what": "conversation", "last_message_id": _db(app, last)}
    undoable(app, second)
    assert app.post(f"/api/v1/runs/{second}/checkpoint/restore", json=undo).status_code == 200
    assert _kept(app) == [True, False, False, False] and _pages(app) == [[ENDED]]


def test_a_turn_that_ends_after_its_conversation_was_deleted_keeps_none(app, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sub_sessions, "_deleted", set())

    async def deleted():
        sub_sessions._deleted.add(MAIN)         # as `before_delete` marks it: its rows went while this turn ran
        return "Here it is."
    model(_calls(_open("/start")), deleted)
    _say(app)
    assert '"tool": "web_extract"' in _steps(app) and "walnut-ferry" not in _steps(app)


CHOICE = ("ask_user_choice", {"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]})


@pytest.mark.parametrize("text", ["", "I read it."])
def test_a_choice_card_has_them_only_with_a_text_of_its_own(app, model, monkeypatch, text):  # noqa: F811
    monkeypatch.setattr(tool_batch, "_shown", lambda _turn_text: text)      # what went out before the card (K8a)
    model(_calls(_open("/start")), _calls(CHOICE))
    frame, shown = _say(app), [ENDED] if text else None
    assert (frame["message_id"] is not None) == bool(text)
    assert frame.get("opened_pages") == shown and _pages(app) == [shown]


def test_the_retention_sweep_takes_them_off_a_run_that_no_reply_shows(app, model):  # noqa: F811
    """A question alone, a stopped turn: nothing would ever clear them. A job's result shows its run's."""
    async def stopped():
        run_registry.cancel(execution_context.current_run_id())
        await asyncio.sleep(5)
    model(_calls(_open("/start")), "One.", _calls(_open("/start")), _calls(CHOICE), _calls(_open("/start")), stopped,
          _calls(_open("/start")), _calls(CHOICE))
    _say(app)
    _say(app)
    _say(app, until=("run_cancelled",))
    _db(app, _job_result)
    _say(app)                                   # newer than the sweep's limit
    newest = _run(app)

    async def old(db):
        await db.execute(update(Run).where(Run.id != newest).values(created_at=datetime(2020, 1, 1)))
        await db.commit()
    _db(app, old)
    assert _kept(app) == [True] * 5
    app.portal.call(run_redact.sweep, 30)
    assert _kept(app) == [True, False, False, True, True]
    assert [pages for pages in _pages(app) if pages] == [[ENDED], [ENDED]]


def test_a_turn_that_fails_or_is_stopped_stores_no_reply_and_no_list(app, model):  # noqa: F811
    async def broken():
        raise ValueError("no")

    async def stopped():
        run_registry.cancel(execution_context.current_run_id())
        await asyncio.sleep(5)
    for last, end in (([broken] * 9, "error"), ([stopped], "run_cancelled")):
        model(_calls(_open("/start")), *last)
        frame = _say(app, until=("stream_end", "error", "run_cancelled"))
        assert frame["type"] == end and "opened_pages" not in frame
    assert _replies(app) == [] and _steps(app).count("walnut-ferry") == 2


def test_a_jobs_result_is_posted_with_its_own_runs_pages(app, model):  # noqa: F811
    model(_calls(_open("/start")), "Here it is.")
    _say(app)
    job = background_jobs.Job.__new__(background_jobs.Job)
    job.run_id, job.job_id = _run(app), "j"
    assert app.portal.call(background_jobs._made, job)["opened_pages"] == [ENDED]


@pytest.mark.parametrize("url, shown", [
    ("https://invented:key@a.example/x?q=1#part", "https://a.example/x?q=1"),
    ("https://invented@a.example", "https://a.example/"),
    ("HTTP://A.example:80/x", "http://a.example/x"),
    ("https://a.example:8443/x", "https://a.example:8443/x"),
    ("https://a.example/\u4e2d\u202e", "https://a.example/%E4%B8%AD%E2%80%AE"),
    (f"https://a.example/{'x' * 2100}", None),
    ("https://a.example/x?q=made-up&Access%5FToken=made-up", None), ("https://a.example/x?sort=token", "https://a.example/x?sort=token"),
    ("file:///etc/hosts", None), ("about:blank", None), ("chrome-error://chromewebdata/", None), ("https://", None),
    ("https://a.example/\n", None), ("", None), (None, None),
])
def test_the_address(url, shown):
    assert (opened_pages.page(url, None) or {}).get("url") == shown


@pytest.mark.parametrize("query, kept", [
    ("q=made-up", True), ("sort=token&q=key", True), ("q=what?session", True), ("q=key=made-up", True), ("page=2&monkey=1", True),
    ("design=1&encode=2&passage=3&author=4&spin=5", True), ("next=https%3A%2F%2Fb.example%2F%3Fpage%3D2", True),
    *[(f"{name}=made-up", False) for name in (
        "pass", "passwd", "pwd", "passcode", "pin", "otp", "sig", "sign", "auth", "key", "code", "session", "sid", "jwt", "ticket",
        "nonce", "state", "KEY", "auth_key", "sessionId", "authCode", "PHPSESSID", "authkey", "x-amz-sig", "login.code",
        "access_key", "user[pass]", "api_key", "X-Amz-Signature", "client_secret", "p%77d", "token[]")],
    ("a=1;token=made-up", False), ("a=1&amp;pwd=made-up", False), ("token=", False), ("next=/x?sid=made-up", False),
    ("next=https%3A%2F%2Fb.example%2F%3Ftoken%3Dmade-up", False), ("next=https%3A%2F%2Fb.example%2F%23code%3Dmade-up", False),
    ("a=https%3A%2F%2Fb.example%2F%3Fnext%3Dhttps%253A%252F%252Fc.example%252F%253Fx%253D1%2526pin%253Dmade-up", False),
])
def test_an_address_with_a_field_named_like_a_secret_is_left_out(query, kept):
    assert (opened_pages.page(f"https://a.example/x?{query}", None) is not None) is kept


@pytest.mark.parametrize("title, shown", [
    ("  two\r\nlines\t", "two lines"), ("a\u202eb\u200b\u2066c\x00\x07", "abc"), ("t" * 300, "t" * 200),
    ("\u4e2d\u6587 \u2013 caf\u00e9", "\u4e2d\u6587 \u2013 caf\u00e9"), ("<b>&lt;", "<b>&lt;"),
    ("\ufffd\ufffd read wrong", None), (" \u200b ", None), ("", None), (None, None),
])
def test_the_title(title, shown):
    assert opened_pages.page(SITE, title)["title"] == shown


@pytest.mark.parametrize("text, title", [
    (_html("A &lt;b&gt; &amp; c"), "A <b> & c"),
    ('<TITLE lang="en">Upper</TITLE><p>x', "Upper"),
    ("<html><body><svg><title>icon</title></svg></body></html>", None),
    ("<title>never closed" + "x" * 5000, "never closed" + "x" * 1988),
    ("<title-bar>no</title-bar>", None), ("no title", None), ("", None),
    ("<!-- <title>old</title> <body> --><title>true</title>", "true"),
    ("<script>'<title>old</title><body>'</script ><title>true</title>", "true"),
    ("<STYLE a='1'>/*<title>old</title>*/</style><title>true</title>", "true"),
    ("<svg viewBox='0'><title>icon</title></svg><title>true</title>", "true"),
    ("<template><title>old</title></template><noscript><title>old</title></noscript><title>true</title>", "true"),
    ("<svg><title>icon</title>", None), ("<!-- <title>old</title>", None), ("<svg-x></svg-x><title>true</title>", "true"),
    ("<title>1 <!-- 2</title>", "1 <!-- 2"),
])
def test_a_pages_own_title(text, title):
    assert opened_pages.html_title(text) == title


@pytest.mark.parametrize("piece", ["<!--", "<!-- -->", "<script ", "<script></script", "<svg></sv", "<svg></svg>", "<title", "<title a", "<title ",
                                   "<body", "<", "<noscript><script>"])
def test_a_title_is_looked_for_in_one_pass(piece):
    """A search that starts over at each piece takes minutes here, not a tenth of a second."""
    text, start = piece * (3_000_000 // len(piece)), time.monotonic()
    opened_pages.html_title(text)
    assert time.monotonic() - start < 10


@pytest.mark.parametrize("host", ["[2606:4700::1111]", "[2606:4700::1111]:8443", "a.example:8443", "a.example.", "xn--bcher-kva.example"])
async def test_the_address_read_is_the_hosts_own_whatever_its_form(monkeypatch, host):
    serve(monkeypatch, _site)
    monkeypatch.setattr(socket, "getaddrinfo", lambda name, *_a, **_k: _addrinfo(name if ":" in name else "93.184.216.34"))
    with run_trace.collecting() as calls:
        await net_pin._fetch_text(f"https://{host}/walnut-ferry?q=1#part")
        run_trace.record(tool="web_extract", args={}, result={}, ok=True, error=None, ms=None)
    assert calls[0]["page"] == {"url": f"https://{host}/walnut-ferry?q=1", "title": TITLE}


HEAD = "### Page\n- Page URL: {}\n- Page Title: {}\n### Snapshot\n"
LONG = f"{SITE}/{'x' * 400}"


@pytest.mark.parametrize("text, address, found", [
    (HEAD.format(f"{SITE}/a#b", "T"), f"{SITE}/a", (f"{SITE}/a", "T")),
    (f"### Page\n- Page URL: {SITE}/a\n### Snapshot\n- text", f"{SITE}/a", (f"{SITE}/a", None)),
    (HEAD.format(LONG, "T"), LONG[:300], (LONG, "T")),
    (HEAD.format("https://other.example/", "T"), f"{SITE}/a", None),
    (HEAD.format(f"{SITE}/ab", "T"), f"{SITE}/a", None),
    (HEAD.format("https://other.example/", "T"), LONG[:300], None),
    (HEAD.format("https://invented:key@pages.example/a", "T"), SITE, None),
    ("- text", f"{SITE}/a", None),
    (HEAD.format(f"{SITE}/a", "### Error: no") + HEAD.format(f"{SITE}/a", "T"), f"{SITE}/a", (f"{SITE}/a", "### Error: no")),
    (HEAD.format(f"{SITE}/a", "### Error: no") + HEAD.format("https://other.example/", "T"), "https://other.example/", None),
], ids=["short", "no title", "long", "moved", "moved to one that begins the same", "long, moved", "a sign-in part", "no head",
        "titles itself an error", "titles itself an error and leaves"])
def test_the_browsers_answer(text, address, found):
    assert opened_pages.in_browser(text, agent_browser.Page(SITE, "D1", address)) == found


@pytest.mark.parametrize("seen", [None, agent_browser.UNREAD, agent_browser.Page("", "D1", "")])
def test_a_page_the_browser_cannot_name_is_left_out(seen):
    assert opened_pages.in_browser(HEAD.format(f"{SITE}/a", "T"), seen) is None


def test_each_address_once_and_no_more_than_fifty():
    pages = [{"url": f"{SITE}/{n}", "title": None} for n in range(60)]
    assert opened_pages.once(pages) == pages[:50]
    named = {"url": f"{SITE}/0", "title": "T"}
    assert opened_pages.once([*pages[:2], named, pages[0]]) == [named, pages[1]]


async def test_a_page_that_cannot_be_noted_is_read_all_the_same(monkeypatch):
    serve(monkeypatch, _site)

    def broken(url, title):
        raise RuntimeError("no")
    monkeypatch.setattr(run_trace, "note_page", broken)
    assert "The body of the page." in await net_pin._fetch_text(f"{SITE}/start")


def test_a_mark_never_lands_on_another_call():
    with run_trace.collecting() as calls:
        run_trace.note_page(SITE, "T")
        run_trace.record(tool="web_extract", args={}, result={}, ok=False, error="no", ms=None)
        run_trace.record(tool="web_extract", args={}, result={}, ok=True, error=None, ms=None)
    assert not [call for call in calls if "page" in call]
