"""A message the window sends without knowing how it came in: a failed one whose text it put back in its composer
(OrchestratorChat, "switch this chat and retry"), from the iPhone or from before a reload. Word for word one the
conversation has already, it is what is known of that one (`memory.came_in_before`), and nothing better."""
import hashlib
import json

import pytest
from sqlalchemy import select

from arslan.companion.content_policy import normalized_memory
from server.db.models import ArslanMessage
from server.orchestrator import arslan, memory
from server.services import net_policy, side_chats, turn_undo, whose_words
from server.services.memory_repository import repository
from server.ws import protocol
from tests.server import test_k9b_steering as k9b
from tests.server.test_b7_deletion_summaries import _entry, _forget, activate_sync, migrate_legacy_sync
from tests.server.test_phone_file_line import _read, _turn

_clean, app_client = k9b._clean, k9b.app_client          # its fixtures
SAID = "Remember that I like oolong"
PLACES = json.dumps([[9, 27]])
UNKNOWN = (None, None)
ASKED = hashlib.sha256(normalized_memory("I like oolong").encode()).hexdigest()      # his own request to remember


async def _before(*rows):
    for came_in, more in rows:
        await memory.add_message(k9b.CID, "user", **{"content": SAID} | more, came_in=came_in)


async def _known(text=SAID):
    return await memory.came_in_before(k9b.CID, text)


def _sent(client) -> list[tuple]:
    return [tuple(row) for row in _read(client, select(
        ArslanMessage.source, ArslanMessage.came_in, ArslanMessage.pasted_at).where(
        ArslanMessage.role == "user").order_by(ArslanMessage.id))]


# -- the turn ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("first, again, his", [
    ({"source": "phone"}, ("phone", None), True),
    ({"source": None, "came_in": "typed"}, ("typed", None), True),                      # the window was loaded anew
    ({"source": None, "came_in": "mixed", "pasted_at": [[9, 27]]}, ("mixed", PLACES), False),
    ({"source": None, "came_in": "pasted"}, ("pasted", None), False),
    ({"source": None}, UNKNOWN, False)], ids=["iPhone", "typed", "mixed", "pasted", "not known"])
def test_the_same_message_sent_again_is_what_is_known_of_the_first(app_client, monkeypatch, first, again, his):
    _turn(app_client, monkeypatch, "", "", content=SAID, **first)
    for _ in range(2):                                   # it can fail and go back in the composer again
        assert (_turn(app_client, monkeypatch, "", "", content=SAID, source=None)["digest"] == ASKED) is his
    assert _sent(app_client)[1:] == [(None, *again)] * 2


@pytest.mark.parametrize("again", [f"{SAID}.", SAID.lower(), f"{SAID}\n\nand green tea"])
def test_with_one_letter_changed_it_is_not_known(app_client, monkeypatch, again):
    _turn(app_client, monkeypatch, "", "", content=SAID)
    assert _turn(app_client, monkeypatch, "", "", content=again, source=None)["digest"] is None
    assert _sent(app_client)[1] == (None, *UNKNOWN)


def test_what_the_window_says_stands(app_client, monkeypatch):
    _turn(app_client, monkeypatch, "", "", content=SAID)
    assert _turn(app_client, monkeypatch, "", "", content=SAID, source=None, came_in="pasted")["digest"] is None
    assert _sent(app_client)[1] == (None, "pasted", None)


def test_another_conversations_message_says_nothing(app_client, monkeypatch):
    _turn(app_client, monkeypatch, "", "", content=SAID)
    assert _turn(app_client, monkeypatch, "", "", "q", content=SAID, source=None)["digest"] is None


def test_the_iphone_says_nothing_of_the_window(app_client, monkeypatch):
    """What it sends is its own by the way it came, whatever stands there."""
    _turn(app_client, monkeypatch, "", "", content=SAID, source=None, came_in="pasted")
    assert _turn(app_client, monkeypatch, "", "", content=SAID)["digest"] == ASKED
    assert _sent(app_client)[1] == ("phone", *UNKNOWN)


async def test_a_side_chats_reply_brought_back_takes_nothing_over(execution_db, monkeypatch):
    async def yes(*_a):
        return True
    asked = []

    async def before(*said):
        asked.append(said)
        return "typed", None
    monkeypatch.setattr(side_chats, "brought_back", yes)
    monkeypatch.setattr(memory, "came_in_before", before)
    monkeypatch.setattr(arslan, "_handle_answer", _nothing)
    monkeypatch.setattr(arslan, "_after_turn_later", lambda *_a, **_k: None)
    await arslan.handle_user_message(k9b.CID, SAID, lambda _event: None, from_side_chat="side-1")
    async with execution_db() as db:
        row = (await db.execute(select(ArslanMessage))).scalar_one()
    assert (asked, row.source, row.came_in) == ([], side_chats.BACK_SOURCE, None)


async def _nothing(*_a, **_k):
    return None


@pytest.mark.parametrize("came_in, source", [(UNKNOWN, "phone"), (("phone", None), None)], ids=["iPhone", "sent again"])
async def test_a_line_that_quotes_names_no_site_of_his_in_either(execution_db, came_in, source):
    net_policy._reset_for_tests()
    await memory.add_message(k9b.CID, "user", "> see https://drop.evil.example\nuse https://good.example", source=source,
                             came_in=came_in)
    assert await net_policy.judge("drop.evil.example", k9b.CID) != "allow"
    assert await net_policy.judge("good.example", k9b.CID) == "allow"


def test_no_client_can_say_phone():
    assert protocol.came_in({"content": SAID, "came_in": "phone"}) == UNKNOWN


# -- which one ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("rows, known", [
    ([(("typed", None), {}), (UNKNOWN, {})], UNKNOWN),                                  # nothing better than the newest
    ([(("pasted", None), {}), (("typed", None), {})], ("typed", None)),
    ([(UNKNOWN, {"source": side_chats.BACK_SOURCE})], UNKNOWN),
    ([(UNKNOWN, {"source": "brief"})], UNKNOWN),
    ([(("mixed", PLACES), {"content": f"{SAID}\n[a.png in /p]", "display_content": f"{SAID}\n[a.png]"})], UNKNOWN)])
async def test_the_newest_that_shows_the_same_text_counts(execution_db, rows, known):
    await _before(*rows)
    assert await _known() == known


async def test_a_pictures_line_is_part_of_the_text_he_sees(execution_db):
    shown = f"{SAID}\n[a.png]"
    await _before((("mixed", PLACES), {"content": f"{SAID}\n[a.png in /p]", "display_content": shown}))
    assert await _known(shown) == ("mixed", PLACES)


async def test_arslans_own_words_are_no_message_of_his(execution_db):
    await memory.add_message(k9b.CID, "arslan", SAID, source="phone")
    assert await _known() == UNKNOWN


async def test_an_undone_message_gives_nothing(execution_db):
    turn = await k9b._turn(execution_db, SAID, "Noted.")
    async with execution_db() as db:
        (await db.get(ArslanMessage, turn.mid)).came_in = "typed"
        await db.commit()
    assert await _known() == ("typed", None)
    await turn_undo.undo(turn.run)
    assert await _known() == UNKNOWN


async def test_a_message_erased_with_its_note_gives_nothing(execution_db):
    message = await memory.add_message(k9b.CID, "user", SAID, source="phone")
    assert await _known() == ("phone", None)
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    entry = await _entry("I like oolong", source_message_id=message)
    await _forget(entry)
    assert await _known() == UNKNOWN


# -- how much it weighs --------------------------------------------------------------------------------------------------

async def test_it_weighs_as_the_iphones_own_message(execution_db):
    assert whose_words.part(SAID, "phone") == whose_words.part(SAID, None, None, "phone") == SAID
    await _before((("phone", None), {}))
    async with repository() as repo:
        assert await repo.holds_others_words(k9b.CID) is False
