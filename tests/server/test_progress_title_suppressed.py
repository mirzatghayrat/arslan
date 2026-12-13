"""v0.1.66 privacy fix B, part 2: progress_report never names a conversation by a deleted memory's source message.

Progress's brief calls a conversation by its first user message. A memory deleted from that conversation suppresses
its messages (memory_history.eligible_messages); conversation_search skips them (#1060), but the brief the model reads
through progress_report still used the raw first message as the title. The user's own Progress page keeps it, as the
sidebar does.
"""
from datetime import datetime, timedelta

import pytest

from server.db import session as db_session
from server.db.models import ArslanMessage, MemorySuppression, Run
from server.run_kinds import USER_RUN_KINDS
from server.services import progress

NOW = datetime.utcnow()
SOURCE = "My blood pressure pills are at 8am"


@pytest.fixture(autouse=True)
def _today_started_an_hour_ago(monkeypatch):
    """#1255: "today" starts at local midnight and each run here ends a minute before NOW, so in the first minute after
    midnight the run is yesterday's and `done_today` lists nothing. Pin the day's start an hour before NOW, as
    test_inb7f_progress_tool does, so the result doesn't depend on when the test runs."""
    monkeypatch.setattr(progress, "today_start", lambda now=None: NOW - timedelta(hours=1))


async def _seed(db_maker, *, later=None):
    async with db_maker() as db:
        db.add_all([
            ArslanMessage(conversation_id="c-src", role="user", content=SOURCE, timestamp=NOW - timedelta(minutes=30)),
            ArslanMessage(conversation_id="c-src", role="arslan", content="Noted.", timestamp=NOW - timedelta(minutes=29)),
            Run(conversation_id="c-src", user_message="x", status="completed", kind=sorted(USER_RUN_KINDS)[0],
                started_at=NOW - timedelta(minutes=30), ended_at=NOW - timedelta(minutes=1)),
        ])
        if later:
            db.add(ArslanMessage(conversation_id="c-src", role="user", content=later, timestamp=NOW + timedelta(minutes=1)))
        await db.commit()
        db.add(MemorySuppression(source_kind="conversation_id", source_id="c-src", entry_id="gone", cutoff_at=NOW))
        await db.commit()


async def _titles(hide_private):
    async with db_session.AsyncSessionLocal() as db:
        brief = await progress.brief(db, hide_private=hide_private)
    return [item["title"] for item in brief["done_today"]["items"] if item["id"] == "c-src"]


async def test_the_models_brief_does_not_name_a_conversation_by_a_suppressed_message(execution_db):
    await _seed(execution_db)
    assert await _titles(hide_private=True) == [""]          # still counted, never named by the deleted source


async def test_a_later_message_names_it_instead(execution_db):
    await _seed(execution_db, later="Plan the weekend trip")
    assert await _titles(hide_private=True) == ["Plan the weekend trip"]


async def test_the_users_own_progress_page_keeps_the_sidebars_title(execution_db):
    await _seed(execution_db)
    assert await _titles(hide_private=False) == [SOURCE]


async def test_the_title_is_the_first_eligible_message_the_user_wrote(execution_db):
    """Review of #1062: neither an earlier reply of Arslan's nor a later message of the user's names it."""
    async with execution_db() as db:
        db.add_all([
            ArslanMessage(conversation_id="c-two", role="arslan", content="Hello! How can I help?",
                          timestamp=NOW - timedelta(minutes=40)),
            ArslanMessage(conversation_id="c-two", role="user", content="Plan the weekend trip",
                          timestamp=NOW - timedelta(minutes=30)),
            ArslanMessage(conversation_id="c-two", role="user", content="Add a museum visit",
                          timestamp=NOW - timedelta(minutes=20)),
            Run(conversation_id="c-two", user_message="x", status="completed", kind=sorted(USER_RUN_KINDS)[0],
                started_at=NOW - timedelta(minutes=30), ended_at=NOW - timedelta(minutes=1)),
        ])
        await db.commit()
    async with db_session.AsyncSessionLocal() as db:
        brief = await progress.brief(db, hide_private=True)
    assert [item["title"] for item in brief["done_today"]["items"] if item["id"] == "c-two"] == ["Plan the weekend trip"]
