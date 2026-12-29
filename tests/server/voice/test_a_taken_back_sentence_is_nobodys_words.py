"""A sentence of a call that he took back ("Misheard, stop") is not his, and is not a text of others either: nothing is
asked for in it, and what Arslan notes from what he did say is weighed as if it had never been there. By the mark on its
row, and from his click on until that is written, which a busy database can hold up.

The walk goes over the server's source as tests/server/test_one_function_says_whose_words.py does, whose spellings it
shares, and fails on a place that could read his messages and does not ask."""
import ast
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from arslan.companion.memory import MemoryActor
from server.db.models import ArslanMessage
from server.orchestrator import memory
from server.services import judgment, memory_import, project_evidence, whose_words
from server.services.memory_repository import repository
from tests.server.test_learning_after_delete import CID, NOW, _asked, _stores, _suppress, chat  # noqa: F401  (the fixture)
from tests.server.test_one_function_says_whose_words import SERVER, _names, places
from tests.server.test_project_evidence import _active, _Judge, api  # noqa: F401
from tests.server.test_tools_whose_words import BREW, TEA, _notes, mac_note, remember, turn  # noqa: F401

SPOKEN = ("spoken", None)


@pytest.fixture(autouse=True)
def none_taken_back(monkeypatch):
    monkeypatch.setattr(memory, "_unsaid_ids", set())


@pytest.fixture(params=["clicked", "marked"])
def take_back(request, turn):  # noqa: F811
    async def one() -> int:
        async with turn.maker() as db:
            last = await db.scalar(select(func.max(ArslanMessage.id)).where(ArslanMessage.role == "user"))
        if request.param == "clicked":
            memory.no_longer_his(CID, [last])
        else:
            await memory.unsaid(CID, last)
        return last
    return one


async def test_a_note_from_what_he_did_say_takes_effect_as_before(turn, take_back):  # noqa: F811
    await turn("Is it Monday", came_in=SPOKEN)
    await take_back()
    await turn("Have a look around", mac_note(BREW), came_in=SPOKEN)
    await turn(f"Remember that {TEA}", remember(TEA), came_in=SPOKEN)
    assert await _notes(turn.maker) == sorted([(BREW, "arslan", "active"), (TEA, "owner", "active")])


async def test_nothing_is_asked_for_in_it(turn, take_back):  # noqa: F811
    await turn(f"Remember that {TEA}", came_in=SPOKEN)
    actor = MemoryActor(origin="host", conversation_id=CID, asked_message_id=(last := await _last(turn)))
    async with repository() as repo:
        assert await repo.whose(TEA, actor) == "owner"                         # as long as it is his
    await take_back()
    async with repository() as repo:
        assert await repo.whose(TEA, actor) is None and await repo._asked_with(actor) == []
        assert not await repo.holds_others_words(CID)
    assert await memory_import._this_turns_message(CID, last) == ("", None, "")


async def test_it_says_nothing_of_a_project(turn, take_back, monkeypatch):  # noqa: F811
    """The check goes by the message that began the work: he did say that when only the one after it was misheard."""
    asked = []

    async def level(_db, _project):
        asked.append(1)

    async def project(self, *_a, **_k):
        return object()
    await turn("The letter is written", came_in=SPOKEN)
    first = await _last(turn)
    await turn("The parcel is sent", came_in=SPOKEN)
    last = await _last(turn)
    monkeypatch.setattr(project_evidence, "_current_level", level)
    monkeypatch.setattr("sqlalchemy.ext.asyncio.AsyncSession.get", project)
    for expected in (2, 3):
        await project_evidence.check_said("p-1", CID, first)
        await project_evidence.check_said("p-1", CID, last)
        assert len(asked) == expected
        if expected == 2:
            await take_back()


async def test_nor_when_he_takes_it_back_while_that_is_judged(api, execution_db, monkeypatch):  # noqa: F811
    project, _ = await _active(api)
    its = await memory.add_message(CID, "user", "The fun test is done", came_in=SPOKEN)

    class Judge(_Judge):
        async def __call__(self, *args, **more):
            memory.no_longer_his(CID, [its])
            return await super().__call__(*args, **more)
    monkeypatch.setattr(judgment, "judge", judge := Judge(items=["Fun test"]))
    assert (await project_evidence.check_said(project, CID, its))["ticked"] == [] and judge.asked


@pytest.mark.parametrize("his", [True, False])
async def test_it_brings_nothing_back_that_he_deleted(execution_db, his):
    """What he asks to remember after a delete is saved, that text too."""
    its = await memory.add_message(CID, "user", "Remember that I rent an allotment", came_in=SPOKEN)
    async with execution_db() as db:
        await db.execute(update(ArslanMessage).where(ArslanMessage.id == its).values(timestamp=NOW + timedelta(minutes=1)))
        await db.commit()
    await _suppress(execution_db, "conversation_id", CID)
    if not his:
        memory.no_longer_his(CID, [its])
    assert await _stores(_asked(its)) is his


async def _last(turn) -> int:  # noqa: F811
    async with turn.maker() as db:
        return await db.scalar(select(func.max(ArslanMessage.id)).where(ArslanMessage.role == "user"))


def test_what_stands_in_its_place_holds_no_words_of_his_and_none_of_others():
    for came_in in (None, "spoken", "typed"):
        assert whose_words.spans(memory.UNSAID, came_in) == [] and whose_words.words(memory.UNSAID, came_in) == ""
        assert whose_words.pastes(memory.UNSAID, came_in) == []
        for his in (True, False):
            assert not any(map(str.isalnum, whose_words.part(memory.UNSAID, came_in, his=his)))


#: What asks: in the query, or of the rows that were read; `OPENING` is his words as a window shows them, on purpose.
ASKS = {"not_taken_back", "_in_their_place", "OPENING", "no_longer_his"}
SHOWS = "shows a window what it showed him before, which it goes on doing"
GIVEN = "is handed the text, or rows that were asked about"
FILES = "takes its files' lines, and a sentence of a call has none"
SAME = "looks for the same words again, whoever wrote them"
DOES_NOT_ASK = {
    "api/desktop.py _under_commanders": SHOWS,
    "api/phone.py _phone_message": SHOWS,
    "api/phone.py sub_trees": SHOWS,
    "orchestrator/arslan.py background_body": GIVEN,
    "orchestrator/arslan.py typed_text": GIVEN,
    "orchestrator/memory.py _natives": GIVEN,
    "orchestrator/memory.py _replayed": GIVEN,
    "orchestrator/memory.py add_message": "stores it",
    "services/memory_repository.py _his": GIVEN,
    "services/net_policy.py _read": GIVEN,
    "services/opened_pages.py links": "only whether the phone is shown links under the reply",
    "services/phone_reads.py describe": SHOWS,
    "services/run_redact.py _erase_told": SAME,
    "services/skill_forge.py conversation_read_outside": "looks for the marks Arslan put in it",
    "services/task_service.py _asked_in": FILES,
    "services/task_service.py resume_turn": "the task's own instruction again; a stopped task of a taken back sentence is over",
    "services/titler.py _with_pictures": FILES,
    "services/turn_facts.py own_words": GIVEN,
    "services/turn_facts.py _around_the_deletes": SAME,
    "services/turn_failures.py _ended": SAME,
    "services/turn_undo.py _keep_digests": SAME,
    "services/whose_words.py spans": GIVEN,
    "ws/arslan.py _files_apart": GIVEN,
    "ws/arslan.py _history": SHOWS,
    "ws/arslan.py _pasted": FILES,
}


def silent(source: str) -> set[str]:
    """The places that could take a message as his (`places`) and neither ask themselves nor through one of their module
    that does."""
    parts = {getattr(part, "name", f"line {part.lineno}"): _names(part) for node in ast.parse(source).body
             for part in (node.body if isinstance(node, ast.ClassDef) else [node])}
    asks = {name for name, names in parts.items() if names & ASKS}
    return {name for name in places(source) if not parts[name] & (ASKS | asks)}


def test_the_walk_sees_a_place_that_does_not_ask():
    reads = "async def reads(db):\n    return await db.scalar(select(M.content).where(M.role == 'user'{}))\n"
    assert silent(reads.format("")) == {"reads"}
    assert silent(reads.format(", memory.not_taken_back()")) == set()
    assert silent(reads.format("") + "async def other(db):\n    return M.content != UNSAID\n") == {"reads"}


def test_every_place_that_reads_his_messages_asks_whether_he_took_one_back():
    seen = {f"{path.relative_to(SERVER)} {name}" for path in sorted(SERVER.rglob("*.py")) if "migrations" not in path.parts
            for name in silent(path.read_text(encoding="utf-8"))}
    assert seen == set(DOES_NOT_ASK), sorted(seen ^ set(DOES_NOT_ASK))
