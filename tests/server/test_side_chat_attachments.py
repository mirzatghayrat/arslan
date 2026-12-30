"""A side chat's `user_message` may carry `images` and `attached_context`, as a main chat's does.

Each claim is made of a main chat and of a side chat over the same socket (`/ws/arslan/{id}`), on a stand-in model:
what the provider's request carries, what is saved and shown again on reload, the limits on a picture, the mark of
outside content and what "Bring back to main" makes of it, and what deleting the conversation removes. Every picture
here is synthetic.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import random

import pytest
from PIL import Image
from sqlalchemy import select

from server.db.models import ArslanMessage, Run
from server.orchestrator import agent_status
from server.services import pasted_images, side_chats
from tests.server.conftest import build_ws_client
from tests.server.test_pasted_images_across_turns import (BLUE, GREEN, RED, _pictures, _wire, data_dir,  # noqa: F401
                                                          picture)
from tests.server.test_run_command_confirm_flow import _collect_until

PARENT = "c-parent"
MAIN = "c-main"
ATTACHED = "[report.txt]\nThe total is 42."
FRAMED = f"[Attached material]\n{ATTACHED}\n\n[User message]\nwhat is it"


@pytest.fixture
def app(tmp_path, monkeypatch, portal):
    async def _seed(maker):
        return None
    return build_ws_client(portal, tmp_path, monkeypatch, _seed, db_name="side-attach.db")


def _db(app, work):
    async def go():
        async with app.db_maker() as db:
            return await work(db)
    return app.portal.call(go)


def _say(app, cid: str, content: str, **more) -> None:
    """One turn over the window's socket, waited for until its run is recorded."""
    with app.websocket_connect(f"/ws/arslan/{cid}") as ws:
        assert ws.receive_json()["type"] == "history"
        ws.send_json({"type": "user_message", "content": content, **more})
        frames = _collect_until(ws, "stream_end")
    assert not [f for f in frames if f.get("type") == "error"], frames

    async def ended(db):
        for _ in range(500):
            states = (await db.execute(select(Run.status).where(Run.conversation_id == cid))).scalars().all()
            await db.rollback()
            if states and "running" not in states:
                return True
            await asyncio.sleep(0.01)
        return False
    assert _db(app, ended), "the turn's run never ended"


def _side(app) -> str:
    """A side chat of a parent that has read nothing from outside."""
    _say(app, PARENT, "hello")

    async def start(db):
        return (await side_chats.create(db, PARENT, None))["conversation_id"]
    return _db(app, start)


def _chat(app, kind: str) -> str:
    return _side(app) if kind == "side" else MAIN


def _marks(app, cid: str) -> list[bool | None]:
    async def read(db):
        return (await db.execute(select(Run.read_outside).where(Run.conversation_id == cid).order_by(Run.id))
                ).scalars().all()
    return _db(app, read)


def _user_rows(app, cid: str) -> list[tuple]:
    async def read(db):
        return [tuple(r) for r in (await db.execute(select(
            ArslanMessage.content, ArslanMessage.display_content, ArslanMessage.source)
            .where(ArslanMessage.conversation_id == cid, ArslanMessage.role == "user")
            .order_by(ArslanMessage.id))).all()]
    return _db(app, read)


def _reload(app, cid: str) -> list[dict]:
    with app.websocket_connect(f"/ws/arslan/{cid}") as ws:
        frame = ws.receive_json()
    assert frame["type"] == "history"
    return [m for m in frame["messages"] if m["role"] == "user"]


def _asked(body: dict) -> str:
    """The text of the newest user message of a request, not the host's status where that is a message of its own (#1311)."""
    content = [m["content"] for m in body["messages"]
               if m["role"] == "user" and not str(m["content"]).startswith(agent_status.OPEN)][-1]
    return content if isinstance(content, str) else "\n".join(p.get("text", "") for p in content)


@pytest.mark.parametrize("protocol", ["anthropic", "openai-compatible"])
@pytest.mark.parametrize("kind", ["main", "side"])
def test_a_picture_reaches_the_model_is_saved_and_shown_again(app, monkeypatch, data_dir, kind, protocol):  # noqa: F811
    sent = _wire(monkeypatch, protocol)
    cid = _chat(app, kind)
    before = len(sent)
    _say(app, cid, "look", images=[picture(RED, "a.png")])
    assert _pictures(sent[before]) == [RED]
    [saved] = list((data_dir / "uploads" / cid).glob("*.png"))
    assert saved.read_bytes() == base64.b64decode(RED)
    [row] = _reload(app, cid)
    assert row["content"] == f"look\n{pasted_images.PICTURE_LINE}a.png]"
    [shown] = row["pasted"]
    assert shown == {"name": "a.png", "id": f"{cid}/{saved.name}"}
    got = app.get(f"/api/v1/pasted-pictures/{shown['id']}")
    assert got.status_code == 200 and got.content == saved.read_bytes()
    _say(app, cid, "what colour was it?")
    assert _pictures(sent[-1]) == [RED]


@pytest.mark.parametrize("protocol", ["anthropic", "openai-compatible"])
@pytest.mark.parametrize("kind", ["main", "side"])
def test_attached_text_reaches_the_model_framed(app, monkeypatch, kind, protocol):
    sent = _wire(monkeypatch, protocol)
    cid = _chat(app, kind)
    before = len(sent)
    _say(app, cid, "what is it", attached_context=f"  {ATTACHED}\n")
    assert FRAMED in _asked(sent[before])
    # Not stored, in either: the row is the user's words.
    [row] = _reload(app, cid)
    assert row["content"] == "what is it" and ATTACHED not in json.dumps(_user_rows(app, cid))


def _noise() -> str:
    """A PNG over `pasted_images.MAX_BYTES`: noise does not compress."""
    buf = io.BytesIO()
    Image.frombytes("RGB", (1300, 1100), random.Random(1).randbytes(1300 * 1100 * 3)).save(buf, format="PNG")
    assert buf.tell() > pasted_images.MAX_BYTES
    return base64.b64encode(buf.getvalue()).decode()


@pytest.mark.parametrize("kind", ["main", "side"])
def test_an_oversized_picture_is_saved_and_sent_again_fitted(app, monkeypatch, data_dir, kind):  # noqa: F811
    sent = _wire(monkeypatch, "anthropic")
    cid = _chat(app, kind)
    _say(app, cid, "look", images=[picture(_noise())])
    [saved] = list((data_dir / "uploads" / cid).iterdir())
    assert saved.suffix == ".jpg" and saved.stat().st_size <= pasted_images.MAX_BYTES
    _say(app, cid, "and?")
    assert _pictures(sent[-1]) == [base64.b64encode(saved.read_bytes()).decode()]


@pytest.mark.parametrize("kind", ["main", "side"])
def test_a_picture_past_the_input_limit_is_not_saved(app, monkeypatch, data_dir, kind):  # noqa: F811
    _wire(monkeypatch, "anthropic")
    cid = _chat(app, kind)
    monkeypatch.setattr(pasted_images, "MAX_INPUT_BYTES", 20)
    _say(app, cid, "look", images=[picture(RED, "big.png")])
    assert not list((data_dir / "uploads" / cid).glob("*"))
    [row] = _reload(app, cid)
    assert row["content"] == f"look\n{pasted_images.PICTURE_LINE}big.png]" and not row.get("pasted")


@pytest.mark.parametrize("kind", ["main", "side"])
def test_only_the_newest_pictures_go_again(app, monkeypatch, kind):
    sent = _wire(monkeypatch, "anthropic")
    cid = _chat(app, kind)
    before = len(sent)
    _say(app, cid, "three", images=[picture(RED, "a.png"), picture(GREEN, "b.png"), picture(BLUE, "c.png")])
    assert _pictures(sent[before]) == [RED, GREEN, BLUE]      # the turn's own all go
    _say(app, cid, "and?")
    assert pasted_images.KEPT == 2 and _pictures(sent[-1]) == [GREEN, BLUE]


FRAMES = {
    "text": ({}, False),
    "picture": ({"images": [picture(RED)]}, True),
    "attached": ({"attached_context": ATTACHED}, True),
    "both": ({"images": [picture(RED)], "attached_context": ATTACHED}, True),
}


@pytest.mark.parametrize("what", list(FRAMES))
def test_a_side_turn_is_marked_as_a_main_turn_is_and_bringing_it_back_carries_that(app, monkeypatch, what):
    _wire(monkeypatch, "anthropic")
    more, marked = FRAMES[what]
    side = _side(app)
    for cid in (MAIN, side):
        _say(app, cid, "what is it", **more)
        _say(app, cid, "thanks")        # the next turn reads what the first one left
    main, beside = _marks(app, MAIN), _marks(app, side)
    assert (main, beside) == ([marked, marked], [marked, marked])
    _say(app, PARENT, "> a quote from the side chat", from_side_chat=side)
    source = _user_rows(app, PARENT)[-1][2]
    assert source == (side_chats.BACK_SOURCE if marked else None)
    assert _marks(app, PARENT)[-1] is marked


@pytest.mark.parametrize("kind", ["main", "side"])
def test_deleting_the_chat_removes_its_saved_pictures(app, monkeypatch, data_dir, kind):  # noqa: F811
    _wire(monkeypatch, "anthropic")
    cid = _chat(app, kind)
    keep = "c-keep"
    _say(app, keep, "keep me", images=[picture(GREEN)])
    _say(app, cid, "look", images=[picture(RED)])
    [shown] = _reload(app, cid)[0]["pasted"]
    got = app.delete(f"/api/v1/conversations/{cid}" + ("?side_chat=true" if kind == "side" else ""))
    assert got.status_code == 200, got.text
    assert not (data_dir / "uploads" / cid).exists()
    assert app.get(f"/api/v1/pasted-pictures/{shown['id']}").status_code == 404
    assert list((data_dir / "uploads" / keep).glob("*.png")), "another conversation's pictures went too"
