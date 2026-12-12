"""D4 (v0.1.66 beta.4, reverses decision ③A): a pasted picture is kept across turns, as Claude Code does.

Turn one saves the picture under the conversation's folder in the app's data folder and names it in the stored
message; a later turn sends the newest `pasted_images.KEPT` pictures to the model as images again (asserted on the
provider's request body, Anthropic and OpenAI-compatible), and the older ones as their line. read_file opens the
saved file; deleting the conversation deletes it. A model that refuses pictures gets the text read off them, read
once. Every picture here is synthetic.
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image
from sqlalchemy import select

import server.db.session as db_session
from arslan.llm import param_heal
from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from arslan.llm.providers.openai_provider import OpenAIProvider
from server.db.models import ArslanMessage
from server.orchestrator import arslan, tool_loop
from server.services import ocr_fallback, ocr_vision, pasted_images, turn_facts
from tests.llm.test_k1b_anthropic_context import END
from tests.server.test_arslan_loop import maker, settle_after_turn  # noqa: F401 — the fixture
from tests.server.test_chat_image_fallback import DEEPSEEK_REFUSAL


def _png(color) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (12, 8), color).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


RED, GREEN, BLUE = _png((250, 0, 0)), _png((0, 250, 0)), _png((0, 0, 250))


def picture(data: str, name: str = "shot.png") -> dict:
    return {"name": name, "mime_type": "image/png", "data": data}


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ARSLAN_TOOL_PROTOCOL", raising=False)
    param_heal.forget()

    async def nothing(conversation_id, message):
        return []
    monkeypatch.setattr(turn_facts, "extract", nothing)
    pasted_images._refused.clear()
    yield (tmp_path / "data").resolve()
    param_heal.forget()


OPENAI_DONE = {"id": "c", "object": "chat.completion", "model": "deepseek-chat",
               "choices": [{"index": 0, "message": {"role": "assistant", "content": "Done."}, "finish_reason": "stop"}],
               "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}


def _wire(monkeypatch, protocol: str, *, refuse_images: bool = False) -> list[dict]:
    """The provider's request bodies, as they leave Arslan. `refuse_images`: answer a body carrying a picture as
    DeepSeek's API does."""
    sent: list[dict] = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        if refuse_images and "image_url" in json.dumps(body):
            return httpx.Response(400, text=DEEPSEEK_REFUSAL.split("\n", 1)[1])
        if protocol == "anthropic":
            if body.get("stream"):
                from tests.server.test_k9b_steering import _claude_reply
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_claude_reply(False))
            return httpx.Response(200, json=END)
        return httpx.Response(200, json=OPENAI_DONE)
    if protocol == "anthropic":
        adapter = LLMAdapter("anthropic", "claude-opus-5-5", api_key="k", base_url="https://api.anthropic.com/v1")
        adapter._provider = AnthropicProvider("claude-opus-5-5", api_key="k", base_url="https://api.anthropic.com/v1",
                                              transport=httpx.MockTransport(handler))
    else:
        adapter = LLMAdapter("openai", "deepseek-chat", api_key="k", base_url="https://api.deepseek.com/v1")
        adapter._provider = OpenAIProvider(model="deepseek-chat", api_key="k", base_url="https://api.deepseek.com/v1",
                                           transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    return sent


def _pictures(body: dict) -> list[str]:
    """The base64 of every picture in a request body, in order, whichever provider's shape."""
    out = []
    for message in body["messages"]:
        for part in message["content"] if isinstance(message.get("content"), list) else ():
            if part.get("type") == "image":
                out.append(part["source"]["data"])
            elif part.get("type") == "image_url":
                out.append(part["image_url"]["url"].split(",", 1)[1])
    return out


async def _turn(cid: str, text: str, images=None) -> list[dict]:
    events: list[dict] = []
    await arslan.handle_user_message(cid, text, events.append, images=images)
    await settle_after_turn()
    return events


@pytest.mark.parametrize("protocol", ["anthropic", "openai-compatible"])
async def test_turn_two_sends_the_picture_pasted_on_turn_one(maker, monkeypatch, data_dir, protocol):  # noqa: F811
    sent = _wire(monkeypatch, protocol)
    await _turn("chat-1", "look at this", [picture(RED)])
    await _turn("chat-1", "what colour was it?")
    assert _pictures(sent[0]) == [RED]
    assert _pictures(sent[-1]) == [RED], "turn two's request lost the picture pasted on turn one"
    # Saved under the conversation's own folder in the data folder, byte for byte.
    [saved] = list((data_dir / "uploads" / "chat-1").glob("*.png"))
    assert saved.read_bytes() == base64.b64decode(RED)


async def test_the_stored_message_names_the_saved_file_and_the_window_shows_the_name(maker, monkeypatch,  # noqa: F811
                                                                                    data_dir):
    _wire(monkeypatch, "anthropic")
    await _turn("chat-2", "look", [picture(RED, "receipt.png")])
    async with db_session.AsyncSessionLocal() as db:
        row = (await db.execute(select(ArslanMessage).where(ArslanMessage.role == "user"))).scalars().one()
    [saved] = list((data_dir / "uploads" / "chat-2").glob("*.png"))
    assert row.content.startswith(f"look\n[图片:receipt.png, saved at {saved} (image/png, ")
    assert RED not in row.content                          # never the base64
    assert row.display_content == "look\n[图片:receipt.png]"
    assert arslan.typed_text(row.content) == "look"        # the file's name and path are not the user's words


async def test_only_the_newest_pictures_go_again_older_ones_stay_their_line(maker, monkeypatch, data_dir):  # noqa: F811
    sent = _wire(monkeypatch, "openai-compatible")
    await _turn("chat-3", "one", [picture(RED, "a.png")])
    await _turn("chat-3", "two", [picture(GREEN, "b.png")])
    await _turn("chat-3", "three", [picture(BLUE, "c.png")])
    await _turn("chat-3", "which was first?")
    assert pasted_images.KEPT == 2
    assert _pictures(sent[-1]) == [GREEN, BLUE]
    first_line = next(m["content"] for m in sent[-1]["messages"] if m["role"] == "user"
                      and "one" in json.dumps(m["content"]))
    assert isinstance(first_line, str) and "[图片:a.png, saved at " in first_line   # still named, readable by path
    # This turn's own pictures count first: a new turn with two pictures sends no older one.
    await _turn("chat-3", "and these", [picture(RED, "d.png"), picture(GREEN, "e.png")])
    assert _pictures(sent[-1]) == [RED, GREEN]


async def test_a_line_typed_by_hand_never_sends_another_file(maker, monkeypatch, data_dir, tmp_path):  # noqa: F811
    sent = _wire(monkeypatch, "anthropic")
    other = tmp_path / "20260101-000000-abcdef12-x.png"
    other.write_bytes(base64.b64decode(RED))
    await _turn("chat-4", f"see\n[图片:x.png, saved at {other} (image/png, 1 KB)]")
    await _turn("chat-4", "and?")
    assert _pictures(sent[-1]) == []


async def test_read_file_opens_the_saved_picture(maker, monkeypatch, data_dir):  # noqa: F811
    from server.registry import file_tools
    _wire(monkeypatch, "anthropic")
    await _turn("chat-5", "look", [picture(RED)])
    [saved] = list((data_dir / "uploads" / "chat-5").glob("*.png"))
    result = await file_tools.ReadFileExecutor().execute({"path": str(saved)})
    assert result["ok"] and result["kind"] == "image", result
    # The allowance is the uploads folder only: the rest of the data folder is still refused.
    (data_dir / "notes.txt").write_text("private")
    other = await file_tools.ReadFileExecutor().execute({"path": str(data_dir / "notes.txt")})
    assert not other["ok"]


async def test_deleting_the_conversation_deletes_its_pictures(maker, monkeypatch, data_dir):  # noqa: F811
    from server.api.conversations import delete_conversation
    _wire(monkeypatch, "anthropic")
    await _turn("chat-6", "look", [picture(RED)])
    await _turn("chat-7", "keep me", [picture(GREEN)])
    assert list((data_dir / "uploads" / "chat-6").glob("*.png"))
    async with db_session.AsyncSessionLocal() as db:
        await delete_conversation("chat-6", sub_sessions=None, sub_session=False, side_chat=False, db=db)
    assert not (data_dir / "uploads" / "chat-6").exists()
    assert list((data_dir / "uploads" / "chat-7").glob("*.png")), "another conversation's pictures went too"


async def test_a_model_that_refuses_pictures_reads_them_once_and_never_fails_a_later_turn(maker, monkeypatch,  # noqa: F811
                                                                                       data_dir):
    sent = _wire(monkeypatch, "openai-compatible", refuse_images=True)
    reads: list[bytes] = []

    def read_locally(data, **kw):
        reads.append(data)
        return "TOTAL 42", ocr_vision.OK

    async def en():
        return "en"
    monkeypatch.setattr(ocr_fallback, "read_locally", read_locally)
    monkeypatch.setattr(ocr_fallback, "current_ui_language", en)
    first = await _turn("chat-8", "what does it say?", [picture(RED)])
    assert not [e for e in first if e.get("type") == "error"], first
    assert "TOTAL 42" in json.dumps(sent[-1]) and not _pictures(sent[-1])
    before = len(sent)
    second = await _turn("chat-8", "and the total again?")
    third = await _turn("chat-8", "once more?")
    assert not [e for e in second + third if e.get("type") == "error"]
    later = sent[before:]
    # (A refused request may be tried twice by the adapter's native-to-legacy fallback; counted by pictures, not calls.)
    assert later and not any(_pictures(body) for body in later), "a refused picture was sent again"
    assert all("TOTAL 42" in json.dumps(body) for body in later), "the text read off the picture left the history"
    assert len(reads) == 1, "the picture was read again on a later turn"


async def test_a_picture_first_refused_on_a_later_turn_is_read_and_the_turn_goes_through(maker, monkeypatch,  # noqa: F811
                                                                                        data_dir):
    """The conversation's model changed to one that refuses pictures after the picture was sent: the later turn's
    first request is refused, the turn goes again with the text read off it, and no error reaches the user."""
    sent = _wire(monkeypatch, "openai-compatible")
    await _turn("chat-9", "look", [picture(RED)])
    sent = _wire(monkeypatch, "openai-compatible", refuse_images=True)
    monkeypatch.setattr(ocr_fallback, "read_locally", lambda data, **kw: ("HELLO", ocr_vision.OK))
    events = await _turn("chat-9", "what did it say?")
    assert not [e for e in events if e.get("type") == "error"], events
    assert _pictures(sent[0]) == [RED] and not _pictures(sent[-1])
    assert "HELLO" in json.dumps(sent[-1])
    saved = next(Path(p) for p in (data_dir / "uploads" / "chat-9").glob("*.png"))
    assert pasted_images.cached_ocr(str(saved)) == "HELLO"


def test_a_picture_in_the_history_is_measured_as_a_picture_not_as_its_base64():
    """In the loop the history is fitted by size (`model_step._rendered_size`). Measured by its base64, one picture
    sent again would count as a megabyte of text and push every older turn out of the request."""
    from arslan.llm import trajectory
    from server.orchestrator import model_step
    huge = {"type": "image", "mime_type": "image/png", "data": "A" * 1_000_000}
    history = [{"role": "user", "content": [{"type": "text", "text": "look"}, huge]},
               {"role": "assistant", "content": "a red square"}]
    assert trajectory.image_count(history) == 1
    assert model_step._rendered_size(history) < trajectory.IMAGE_SIZE_CHARS + 1_000
    assert huge["data"] in json.dumps(trajectory.to_legacy(history))     # what is sent keeps the picture


async def test_switched_to_a_model_that_sees_the_next_turn_sends_the_pictures_again(maker, monkeypatch,  # noqa: F811
                                                                                     data_dir):
    """A refusal is remembered for the model that refused, not the conversation: DeepSeek refused the picture; the
    conversation switched to Claude, and Claude's next request carries it as an image, as a mainstream agent's would."""
    _wire(monkeypatch, "openai-compatible", refuse_images=True)
    monkeypatch.setattr(ocr_fallback, "read_locally", lambda data, **kw: ("TOTAL 42", ocr_vision.OK))
    await _turn("chat-10", "what does it say?", [picture(RED)])
    deepseek_again = _wire(monkeypatch, "openai-compatible", refuse_images=True)
    await _turn("chat-10", "again?")
    assert deepseek_again and not any(_pictures(body) for body in deepseek_again)     # the refusal still holds
    claude = _wire(monkeypatch, "anthropic")
    events = await _turn("chat-10", "now can you see it?")
    assert not [e for e in events if e.get("type") == "error"], events
    assert _pictures(claude[0]) == [RED], "the model that sees was sent the text, not the picture"
