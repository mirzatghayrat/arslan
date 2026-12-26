"""The title call and the memory-style facts call never see a picture, so they are told one came with the message: a
sentence saying N were attached and are not shown to them. No name, no path, no id."""
from datetime import datetime

import pytest
from sqlalchemy import update

from arslan.models import LLMResponse

from server.db.models import ArslanMessage, MemoryRead
from server.services import memory_history, pasted_images, task_context, titler, turn_facts

C = "pics-1"
SAVED = {"name": "shot.png", "path": "/data/uploads/pics-1/20261221-101010-abcdef12-shot.png",
         "mime_type": "image/png", "bytes": 3000, "id": "pics-1/20261221-101010-abcdef12-shot.png"}
FULL = pasted_images.reference("shot.png", SAVED)       # what `content` stores
WINDOW = pasted_images.reference("shot.png", None)      # what `display_content` stores
ASK = "What is in this picture?"


def _no_leak(text: str) -> None:
    for bit in ("shot.png", pasted_images.PICTURE_LINE, "saved at", "/data/uploads", "id pics-1", "abcdef12", "image/png"):
        assert bit not in text


async def _say(maker, content, display=None, source=None):
    async with maker() as db:
        db.add(ArslanMessage(conversation_id=C, role="user", content=content, display_content=display,
                             source=source, came_in="typed", timestamp=datetime(2026, 12, 21, 8, 0, 0)))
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
    assert sent == (f"{ASK}\n(1 picture was attached to this message and not shown to you: treat it as a message that came "
                    "with a picture.)")
    _no_leak(sent)


async def test_a_first_message_sent_again_with_its_lines_gives_the_title_no_name(execution_db, title_model):
    """The window's retry sends a message's lines as text."""
    await titler.generate_title(f"{ASK}\n{WINDOW}")
    assert title_model.prompts == [f"{ASK}\n[A picture came with this message. There is no saved copy of it here.]"]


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
    assert sent.endswith(f"Not read yet:\n1. {ASK} (Attached and not shown to you: 1 picture.)")
    assert "shot.png" not in sent              # a file's name is not the user's words
    _no_leak(sent)


async def test_the_latest_note_goes_only_with_the_message_that_had_the_picture(execution_db, monkeypatch):
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    await _say(execution_db, f"{ASK}\n{FULL}", f"{ASK}\n{WINDOW}")
    async with execution_db() as db:
        await memory_history.pass_over(db, C)
        await db.execute(update(MemoryRead).values(passed=False))           # read by the turn before
        await db.commit()
    await _say(execution_db, "thanks")
    await turn_facts.extract(C, "thanks")
    before, latest = model.prompts[0].split("Not read yet:\n")
    assert latest == "1. thanks" and f"- {ASK} (Attached and not shown to you: 1 picture.)" in before
    assert "shot.png" not in before            # a file's name is not the user's words
    _no_leak(before)


async def test_a_framed_row_is_not_shown(execution_db, monkeypatch):
    """What a sub-session was given or a side chat said, framed as outside content, whatever its `source` says."""
    from server.orchestrator import untrusted
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    for frame in untrusted.USER_FRAMES:
        await _say(execution_db, f"{frame}look\n{WINDOW}\nthen summarize")
    await _say(execution_db, ASK)
    await turn_facts.extract(C, ASK)
    assert model.prompts[0].endswith(f"Not read yet:\n1. {ASK}") and "summarize" not in model.prompts[0]


async def test_the_facts_call_without_a_picture_is_unchanged(execution_db, monkeypatch):
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    await _say(execution_db, ASK)
    await turn_facts.extract(C, ASK)
    sent = model.prompts[0]
    assert sent.endswith(f"Not read yet:\n1. {ASK}") and "picture" not in sent.replace(ASK, "")


def test_a_line_that_does_not_parse_never_brings_its_saved_path():
    from server.services import pasted_images
    odd = f"{pasted_images.PICTURE_LINE}x.png, saved at /secret/uploads/c/f.png (weird/type, 1 KB, id c/f.png)]"
    out = pasted_images.for_side_call(f"hi\n{odd}\n{pasted_images.PICTURE_LINE}{'a' * 20000}]")
    assert "saved at" not in out and "/secret" not in out and "2 pictures were attached" in out
    assert len(out) < 1000



async def test_a_picture_is_counted_with_its_own_message(execution_db, monkeypatch):
    model = _Model()

    async def adapter():
        return model
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    await _say(execution_db, f"{ASK}\n{FULL}")
    await _say(execution_db, "ok")
    await turn_facts.extract(C, "ok")
    assert model.prompts[0].endswith(f"1. {ASK} (Attached and not shown to you: 1 picture.)\n2. ok")



async def test_the_title_call_skips_a_first_row_the_user_did_not_type(execution_db, title_model):
    from server.services import sub_sessions
    await _say(execution_db, f"{ASK}\n{FULL}", f"{ASK}\n{WINDOW}", source=sub_sessions.BRIEF_SOURCE)
    await titler.generate_title(ASK, conversation_id=C)
    assert title_model.prompts == [ASK]
