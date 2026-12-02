from sqlalchemy import select
import pytest

from server.db.models import ArslanMessage
from server.orchestrator import arslan, tool_loop
from server.services import knowledge


def _read(url):
    from arslan.companion.research import receipt
    text = "Public source text"
    return {"tool": "web_extract", "args": {"url": url}, "result": {
        "ok": True, "url": url, "text": text, "source": receipt(url, text, truncated=False).model_dump(mode="json")}}


@pytest.mark.parametrize("precise", [False, True])
async def test_source_navigation_is_streamed_and_saved_even_when_model_omits_links(execution_db, monkeypatch, precise):
    """v0.1.66 (restriction inventory item 6): a page this turn read that the user didn't give is listed, streamed and
    saved; the link the user gave isn't repeated back."""
    async def no_knowledge(*args, **kwargs):
        return []
    async def native(**kwargs):
        return {"final": "A comparison without citations.", "tool_trace": [_read("https://example.com/b")]}
    async def language():
        return "zh"
    monkeypatch.setattr(knowledge, "retrieve_scoped", no_knowledge)
    monkeypatch.setattr(tool_loop, "run_native", native)
    monkeypatch.setattr(arslan.ocr_fallback, "current_ui_language", language)
    events = []
    prompt = "比较 https://example.com/a" if not precise else "只输出 JSON：https://example.com/a"
    answer = await arslan._handle_answer("source-links", prompt, events.append)
    if precise:
        assert answer == "A comparison without citations."
    else:
        assert "https://example.com/b" in answer and "本轮已读取" in answer
        assert "https://example.com/a" not in answer                  # the user's own link
        assert any("来源链接" in event.get("content", "") for event in events)
    async with execution_db() as db:
        saved = await db.scalar(select(ArslanMessage).where(ArslanMessage.conversation_id == "source-links"))
    # K2: with a tool step, `content` also carries the turn's tool block for the model; the reply is display_content
    assert saved.role == "arslan" and (saved.display_content or saved.content) == answer



async def test_a_reply_to_a_message_with_a_link_gets_no_footer_when_nothing_else_was_read(execution_db, monkeypatch):
    async def no_knowledge(*args, **kwargs):
        return []
    async def native(**kwargs):
        return {"final": "Here is the summary.", "tool_trace": [_read("https://example.com/a")]}
    async def language():
        return "zh"
    monkeypatch.setattr(knowledge, "retrieve_scoped", no_knowledge)
    monkeypatch.setattr(tool_loop, "run_native", native)
    monkeypatch.setattr(arslan.ocr_fallback, "current_ui_language", language)
    answer = await arslan._handle_answer("source-links-2", "总结一下 https://example.com/a", lambda e: None)
    assert answer == "Here is the summary."
