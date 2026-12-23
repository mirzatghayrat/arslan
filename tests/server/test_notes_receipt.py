"""v0.1.68: the receipt says why a turn or a recall got no saved note, and a recall that finds none stores its receipt.

Which notes go is as before: every one that shares a word with the request, up to the token limit.
"""
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.models import ContextReceiptRecord, Project
from server.orchestrator.tool_caller import ToolCaller
from server.services import memory_tools_v2, personal_context as pc
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository

CID = "notes-chat"
USER = MemoryActor(origin="user")
PAST = datetime.now(UTC) - timedelta(days=1)


@pytest.fixture
async def store(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    async with execution_db() as db:
        db.add(Project(id="project-a", name="A"))
        await db.commit()
    return execution_db


async def note(content, **kw):
    kw.setdefault("scope", MemoryScope(kind="global"))
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=content, **kw), USER)


def ctx():
    return pc.TaskMemoryContext(task_id="t", run_id="r", conversation_id=CID, model_is_local=True)


async def look(request, **kw):
    return await pc.assemble(request, context=ctx(), **kw)


def counts(result):
    return result.receipt.eligible, result.receipt.matched, result.receipt.chosen


# ── why no note went ───────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("request_text,why", [
    ("What is 2 + 2?", "no_terms"), ("Water the ferns", "no_shared_term"),
    ("Is the garage open", "no_shared_term"),                                         # only the note always in view
    ("Where is the zeppelin", None), ("Show my preferences", None)])
async def test_the_receipt_says_why_no_note_was_chosen(store, request_text, why):
    await note("The zeppelin is moored")
    await note("The garage opens by itself", kind="experience", core="notes")
    result = await look(request_text)
    assert set(result.receipt.filter_reasons) - {"irrelevant"} == ({why} if why else set())
    assert counts(result) == ((2, 1, 1) if why is None else (2, 0, 0))


async def test_the_receipt_counts_what_matched_and_what_went(store):
    for n in range(3):
        await note(f"zeppelin {n}x " + "hangar " * 50)
    result = await look("the zeppelin", limit_tokens=250)
    assert counts(result) == (3, 3, 2) and result.receipt.filter_reasons == ("budget",)


@pytest.mark.parametrize("withheld", [{"sensitivity": "sensitive", "sensitive_acknowledged": True},
                                      {"scope": MemoryScope(kind="project", id="project-a")},
                                      {"scope": MemoryScope(kind="project", id="project-a"), "review_at": PAST}])
async def test_a_request_that_matches_only_a_withheld_note_has_the_receipt_of_one_that_matches_nothing(store, withheld):
    await note("The kettle is blue")
    await note("The zeppelin is moored", **withheld)
    hidden, nothing = [(await look(text)).receipt for text in ("Where is the zeppelin", "Where is the submarine")]
    assert "no_shared_term" in hidden.filter_reasons and hidden.eligible == 1
    assert hidden.model_dump(exclude={"id"}) == nothing.model_dump(exclude={"id"})


async def test_the_reason_holds_nothing_of_the_request(store):
    receipt = (await look("Where is the zeppelin")).receipt
    assert receipt.filter_reasons == ("no_shared_term",) and "zeppelin" not in receipt.model_dump_json()


async def test_asking_for_the_whole_list_compares_no_words(store):
    result = await look("Show my preferences")
    assert counts(result) == (0, 0, 0) and result.receipt.filter_reasons == ()


async def test_nothing_is_counted_when_memory_is_off(store):
    await note("The zeppelin is moored")
    result = await pc.assemble("zeppelin", context=replace(ctx(), no_memory=True))
    assert (*counts(result), result.receipt.past_review) == (None,) * 4 and result.receipt.filter_reasons == ()


@pytest.mark.parametrize("kind", [None, "fact", "material"])
async def test_a_recall_that_finds_nothing_stores_its_receipt(store, kind):
    await note("The kettle is blue")
    with pc.bind(ctx()):
        answer = await memory_tools_v2.recall({"query": "Where is the zeppelin", "kind": kind},
                                              ToolCaller(actor="host", spawn_id=None, conversation_id=CID))
    assert answer == {"ok": True, "hits": []}
    async with store() as db:
        stored = [row.receipt for row in await db.scalars(select(ContextReceiptRecord))]
    assert [(receipt["filter_reasons"], receipt["used"]) for receipt in stored] == (
        [] if kind == "material" else [(["irrelevant", "no_shared_term"], [])])            # material: no memory was asked for


async def _fails(*_a, **_kw):
    raise RuntimeError("disk full")


async def test_a_recall_that_finds_nothing_does_not_need_its_receipt(store, monkeypatch):
    async def found(*_a, **_kw):
        return [("manual.pdf", "Ferns like shade")]
    monkeypatch.setattr("server.services.knowledge.retrieve_scoped", found)
    monkeypatch.setattr(pc, "record", _fails)
    with pc.bind(ctx()):
        answer = await memory_tools_v2.recall({"query": "ferns"}, ToolCaller(actor="host", spawn_id=None, conversation_id=CID))
    assert answer == {"ok": True, "hits": [{"kind": "material", "content": "Ferns like shade", "source": "manual.pdf"}]}


async def test_a_note_never_goes_without_its_receipt(store, monkeypatch):
    """The receipt is what lets a later delete find where the note went."""
    await note("The zeppelin is moored")
    monkeypatch.setattr(pc, "record", _fails)
    with pc.bind(ctx()), pytest.raises(RuntimeError):
        await memory_tools_v2.recall({"query": "zeppelin"}, ToolCaller(actor="host", spawn_id=None, conversation_id=CID))


# ── notes whose review date has passed ─────────────────────────────────────────────────────────────────────────────

async def test_the_count_of_notes_past_their_date_never_fails_a_turn(store, monkeypatch):
    await note("The zeppelin is moored")
    await note("The zeppelin is painted", review_at=PAST)
    monkeypatch.setattr(pc, "_words_key", lambda entry: (_ for _ in ()).throw(RuntimeError()) if entry.review_at else entry.id)
    result = await look("zeppelin")
    assert "moored" in result.text and result.receipt.past_review == 0


@pytest.mark.parametrize("request_text,left_out", [
    ("Where is the zeppelin", 2), ("Water the ferns", 1), ("What is 2 + 2?", 1), ("Show my preferences", 3)])
async def test_the_receipt_counts_the_notes_whose_review_date_has_passed(store, request_text, left_out):
    """Those that match the request, and those kept in view, which every request would have had."""
    await note("The kettle is blue")
    before = await look(request_text)
    await note("The zeppelin is moored", review_at=PAST)
    await note("The hangar is locked", review_at=PAST)
    await note("The zeppelin lives in the shed", kind="experience", core="notes", review_at=PAST)
    result = await look(request_text)
    assert (before.receipt.past_review, result.receipt.past_review) == (0, left_out)
    assert set(result.receipt.filter_reasons) - set(before.receipt.filter_reasons) == {"past_review"}
    assert (result.text, counts(result)) == (before.text, counts(before))                  # the block stays the same


async def test_a_note_past_its_review_date_that_has_nothing_to_do_with_the_request_is_not_counted(store):
    await note("The zeppelin is moored", review_at=PAST)
    receipt = (await look("Water the ferns")).receipt
    assert receipt.past_review == 0 and receipt.filter_reasons == ("no_shared_term",)


async def test_a_note_past_its_review_date_matches_as_a_live_one_does(store):
    """By meaning too: the index alone doesn't find "layout" for a design."""
    await note("Every layout is orange")
    await note("Every layout is wide", review_at=PAST)
    receipt = (await look("Please design a poster")).receipt
    assert (receipt.matched, receipt.past_review) == (1, 1)


async def test_a_copy_of_a_note_that_went_is_not_counted(store):
    """The same words, once past their date and once live, are one statement, and it went."""
    await note("The zeppelin is moored", review_at=PAST)
    async with repository() as repo:
        async def hidden(_entry_id):
            return False
        await repo.create(MemoryWrite(content="The zeppelin is moored", scope=MemoryScope(kind="global")), USER,
                          shows=hidden)
    result = await look("Where is the zeppelin")
    assert counts(result) == (1, 1, 1) and result.receipt.past_review == 0
