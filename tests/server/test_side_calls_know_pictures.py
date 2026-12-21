"""The title call and the memory-style facts call never see a picture, so they are told one came with the message:
the window's line (name only, no path, no id) and a sentence saying N were attached and are not shown to them."""
from datetime import datetime

import pytest
from arslan.models import LLMResponse

from server.db.models import ArslanMessage
from server.services import pasted_images, task_context, titler, turn_facts

C = "pics-1"
SAVED = {"name": "shot.png", "path": "/data/uploads/pics-1/20261221-101010-abcdef12-shot.png",
         "mime_type": "image/png", "bytes": 3000, "id": "pics-1/20261221-101010-abcdef12-shot.png"}
FULL = pasted_images.reference("shot.png", SAVED)       # what `content` stores
WINDOW = pasted_images.reference("shot.png", None)      # what `display_content` stores
ASK = "What is in this picture?"


def _no_leak(text: str) -> None:
    for bit in ("saved at", "/data/uploads", "id pics-1", "abcdef12", "image/png"):
        assert bit not in text


async def _say(maker, content, display=None, source=None):
    async with maker() as db:
        db.add(ArslanMessage(conversation_id=C, role="user", content=content, display_content=display,
                             source=source, timestamp=datetime(2026, 12, 21, 8, 0, 0)))
        await db.commit()


class _Model:
    def __init__(self):
        self.prompts = []

    async def chat(self, system, user, **kwargs):  # noqa: ARG002
        self.prompts.append(user)
        return LLMResponse(content='{"facts": []}', tool_calls=[], usage={})


@pytest.fixture
def title_model(monkeypatch):
    model = _Model()

    async def adapter(conversation_id):  # noqa: ARG001
        return model

    async def not_temporary(conversation_id):  # noqa: ARG001
        return False
    monkeypatch.setattr(titler, "_adapter", adapter)
    monkeypatch.setattr(task_context, "is_temporary", not_temporary)
    return model


async def test_the_title_call_is_told_of_the_picture(execution_db, title_model):
    await _say(execution_db, f"{ASK}\n{FULL}", f"{ASK}\n{WINDOW}")
    await titler.generate_title(ASK, conversation_id=C)
    sent = title_model.prompts[0]
    assert sent.startswith(ASK) and WINDOW in sent
    assert "1 picture was attached" in sent and "not shown to you" in sent
    _no_leak(sent)


async def test_the_title_call_reads_the_first_message(execution_db, title_model):
    await _say(execution_db, f"{ASK}\n{FULL}", f"{ASK}\n{WINDOW}")
    await _say(execution_db, "and another")
    await titler.generate_title(ASK, conversation_id=C)
    assert "1 picture was attached" in title_model.prompts[0]


async def test_the_title_call_without_a_picture_is_unchanged(execution_db, title_model):
    await _say(execution_db, ASK)
    await titler.generate_title(ASK, conversation_id=C)
    assert title_model.prompts == [ASK]


async def test_the_facts_call_is_told_of_the_picture(execution_db, monkeypatch):
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    await _say(execution_db, f"{ASK}\n{FULL}", f"{ASK}\n{WINDOW}")
    await turn_facts.extract(C, ASK)
    sent = model.prompts[0]
    recent, latest = sent.split("User's latest message:")
    assert WINDOW in recent and "1 picture was attached" in recent
    assert latest.strip().startswith(ASK) and "not shown to you: 1 picture." in latest
    assert "shot.png" not in latest            # a file's name is not the user's words
    _no_leak(sent)


async def test_the_latest_note_goes_only_with_the_message_that_had_the_picture(execution_db, monkeypatch):
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    await _say(execution_db, f"{ASK}\n{FULL}", f"{ASK}\n{WINDOW}")
    await _say(execution_db, "thanks")
    await turn_facts.extract(C, "thanks")
    latest = model.prompts[0].split("User's latest message:")[1]
    assert "not shown to you" not in latest


async def test_a_framed_row_keeps_its_frame(execution_db, monkeypatch):
    from server.orchestrator import untrusted
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    framed = untrusted.USER_FRAMES[0] + f"look\n{WINDOW}\nthen summarize"
    monkeypatch.setattr(turn_facts, "_own_words", _fixed([framed, ASK]))
    await turn_facts.extract(C, ASK)
    assert f"- {framed}" in model.prompts[0] and "picture was attached" not in model.prompts[0]


def _fixed(rows):
    async def own(conversation_id, history):  # noqa: ARG001
        return rows
    return own


async def test_the_facts_call_without_a_picture_is_unchanged(execution_db, monkeypatch):
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    await _say(execution_db, ASK)
    await turn_facts.extract(C, ASK)
    sent = model.prompts[0]
    assert f"- {ASK}\n" in sent and sent.endswith(f"User's latest message:\n{ASK}")


def test_a_line_that_does_not_parse_never_brings_its_saved_path():
    from server.services import pasted_images
    odd = f"{pasted_images.PICTURE_LINE}x.png, saved at /secret/uploads/c/f.png (weird/type, 1 KB, id c/f.png)]"
    out = pasted_images.for_side_call(f"hi\n{odd}\n{pasted_images.PICTURE_LINE}{'a' * 20000}]")
    assert "saved at" not in out and "/secret" not in out and "2 pictures were attached" in out
    assert len(out) < 1000



async def test_no_latest_note_when_the_last_row_is_an_earlier_message(execution_db, monkeypatch):
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    monkeypatch.setattr(turn_facts, "_own_words", _fixed([f"{ASK}\n{FULL}"]))   # this message not stored yet
    await turn_facts.extract(C, "ok")
    assert "not shown to you" not in model.prompts[0].split("User's latest message:")[1]



async def test_the_title_call_skips_a_first_row_the_user_did_not_type(execution_db, title_model):
    from server.services import sub_sessions
    await _say(execution_db, f"{ASK}\n{FULL}", f"{ASK}\n{WINDOW}", source=sub_sessions.BRIEF_SOURCE)
    await titler.generate_title(ASK, conversation_id=C)
    assert title_model.prompts == [ASK]
