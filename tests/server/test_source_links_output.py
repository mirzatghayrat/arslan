from sqlalchemy import select
import pytest

from server.db.models import ArslanMessage
from server.orchestrator import arslan, tool_loop
from server.services import knowledge, opened_pages


def _opened(monkeypatch, url):
    monkeypatch.setattr(opened_pages, "live", lambda: [{"url": url, "title": None}])


@pytest.mark.parametrize("precise", [False, True])
async def test_source_links_go_out_beside_the_reply_and_never_in_it(execution_db, monkeypatch, precise):
    """A page this turn read that the user didn't give is listed for the phone; the link the user gave isn't repeated
    back, and what is streamed, saved and answered is the model's reply alone."""
    async def no_knowledge(*args, **kwargs):
        return []
    async def native(**kwargs):
        _opened(monkeypatch, "https://example.com/b")
        return {"final": "A comparison without citations.", "tool_trace": [{"tool": "web_extract", "args": {}, "result": {"ok": True}}]}
    async def language():
        return "zh"
    monkeypatch.setattr(knowledge, "retrieve_scoped", no_knowledge)
    monkeypatch.setattr(tool_loop, "run_native", native)
    monkeypatch.setattr(arslan.ocr_fallback, "current_ui_language", language)
    events = []
    prompt = "比较 https://example.com/a" if not precise else "只输出 JSON：https://example.com/a"
    answer = await arslan._handle_answer("source-links", prompt, events.append)
    assert answer == "A comparison without citations."
    assert not any("https://" in event.get("content", "") for event in events)
    links = events[-1].get("links_text", "")
    assert events[-1]["type"] == "stream_end" and bool(links) is not precise
    if links:
        assert "https://example.com/b" in links and "本轮已读取" in links and "来源链接" in links
        assert "https://example.com/a" not in links                  # the user's own link
    async with execution_db() as db:
        saved = await db.scalar(select(ArslanMessage).where(ArslanMessage.conversation_id == "source-links"))
    # K2: with a tool step, `content` also carries the turn's tool block for the model; the reply is display_content
    assert saved.role == "arslan" and (saved.display_content or saved.content) == answer



async def test_a_reply_to_a_message_with_a_link_gets_no_footer_when_nothing_else_was_read(execution_db, monkeypatch):
    async def no_knowledge(*args, **kwargs):
        return []
    async def native(**kwargs):
        _opened(monkeypatch, "https://example.com/a")
        return {"final": "Here is the summary.", "tool_trace": []}
    async def language():
        return "zh"
    monkeypatch.setattr(knowledge, "retrieve_scoped", no_knowledge)
    monkeypatch.setattr(tool_loop, "run_native", native)
    monkeypatch.setattr(arslan.ocr_fallback, "current_ui_language", language)
    events = []
    answer = await arslan._handle_answer("source-links-2", "总结一下 https://example.com/a", events.append)
    assert answer == "Here is the summary." and "links_text" not in events[-1]
