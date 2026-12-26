"""B7 (v0.1.66): deleting a memory clears only the conversation summaries that may hold it.

Before, any deletion cleared every summary in every conversation. Now a summary is cleared when its parent tree
(a) has a receipt citing the entry, (b) is where the entry came from, (c) has history older than the first receipt,
or (d) called a tool that brings other conversations' words in (or has a run never finished). When the entry reached
a conversation since deleted, every summary is cleared. Run prompts are still all cleared.

Trees here are built with sub-sessions (kind "sub"), as production makes them; summaries are written per conversation.
"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.companion_models import ConversationContext
from server.db.models import ArslanMessage, ArslanSummary, ContextReceiptRecord, Run, RunStep
from server.orchestrator import untrusted
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository
from tests.server.memory_outcome import became, version_of  # noqa: F401

T0 = datetime(2026, 11, 1)
NEW = T0 + timedelta(hours=1)
OLD = T0 - timedelta(days=30)
USER = MemoryActor(origin="user")


@pytest.fixture
async def store(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    async with execution_db() as db:
        db.add(_receipt("floor", at=T0))                              # receipts began at T0
        await db.commit()
    return execution_db


async def _entry(content="Prefers tea", **actor):
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=content, scope=MemoryScope(kind="global")),
                                 MemoryActor(origin="extractor", **actor) if actor else USER)


def _receipt(conversation, used=(), at=NEW, task=None, run="turn-x"):
    task = task or f"t-{conversation}"
    return ContextReceiptRecord(
        id=f"r-{conversation}-{task}", conversation_id=conversation, task_id=task, run_id=run, created_at=at,
        receipt={"id": "x", "task_id": task, "run_id": run, "memory_mode": "normal",
                 "used": [{"id": ref, "kind": "memory", "revision": 1} for ref in used]})


async def _conversation(db, conversation, *, at=NEW, parent=None, run_id=None, summary=True):
    if parent is not None:
        db.add(ConversationContext(id=conversation, kind="sub", parent_id=parent))
    message = ArslanMessage(conversation_id=conversation, role="user", content="hello", timestamp=at, run_id=run_id,
                            came_in="typed")
    db.add(message)
    await db.flush()
    if summary:
        db.add(ArslanSummary(conversation_id=conversation, summary=f"summary of {conversation}",
                             up_to_message_id=message.id))
    return message


async def _run(db, conversation, *, status="completed", tools=()):
    run = Run(conversation_id=conversation, status=status)
    db.add(run)
    await db.flush()
    for seq, tool in enumerate(tools):
        db.add(RunStep(run_id=run.id, seq=seq, kind="tool_call", ref={"tool": tool, "ok": True}))
    return run


async def _forget(entry, copies=1):
    async with repository() as repo:
        current = await repo.get(entry["id"])
        await repo.delete_entry(current.id, current.version, USER, expected_copies=copies)


async def _left(db):
    async with db() as session:
        return sorted((await session.scalars(select(ArslanSummary.conversation_id))).all())


# -- (a) a receipt cites it, anywhere in the tree -------------------------------------------------------

async def test_a_citing_receipt_clears_its_whole_tree_and_nothing_else(store):
    entry = await _entry()
    async with store() as db:
        await _conversation(db, "used")
        db.add(_receipt("used", used=[entry["id"]]))
        await _conversation(db, "parent")                             # a sub-session of it used the entry
        await _conversation(db, "child", parent="parent")
        db.add(_receipt("child", used=[entry["id"]]))
        await _conversation(db, "sibling", parent="parent")
        await _conversation(db, "kept")                               # its turns used another entry only
        db.add(_receipt("kept", used=["another-entry"]))
        await _run(db, "kept")
        (await db.scalars(select(Run))).one().system_prompt = "prompt with memory"
        await db.commit()
    await _forget(entry)
    assert await _left(store) == ["kept"]
    async with store() as db:                                         # run prompts: still every one
        assert (await db.scalars(select(Run.system_prompt))).all() == [None]


# -- (b) where it came from: each clause alone, and through the tree ------------------------------------

@pytest.mark.parametrize("through_tree", [False, True], ids=["own", "parent-of-source"])
@pytest.mark.parametrize("by", ["conversation", "message", "task", "run"])
async def test_the_tree_a_memory_came_from_loses_its_summaries(store, by, through_tree):
    """Each origin clause on its own (the source names only that), and each reaching the source's parent."""
    async with store() as db:
        if through_tree:
            await _conversation(db, "top")
        run = await _run(db, "source")
        source = await _conversation(db, "source", parent="top" if through_tree else None, run_id=run.id,
                                     summary=not through_tree)
        db.add(_receipt("source", task="task-9"))
        await _conversation(db, "elsewhere")
        await db.commit()
    actor = {"conversation": {"conversation_id": "source"}, "message": {"source_message_id": source.id},
             "task": {"task_id": "task-9"}, "run": {"source_run_id": run.id}}[by]
    entry = await _entry("Likes green", **actor)
    await _forget(entry)
    assert await _left(store) == ["elsewhere"]


# -- (c) history older than the first receipt -------------------------------------------------------------

async def test_old_history_anywhere_in_a_tree_clears_the_whole_tree(store):
    """A mixed tree: the parent's history is new, its sub-session's is from before receipts."""
    entry = await _entry()
    async with store() as db:
        await _conversation(db, "new-parent")
        await _conversation(db, "old-child", parent="new-parent", at=OLD, summary=False)
        await _conversation(db, "all-new")
        await _conversation(db, "old-alone", at=OLD)
        await db.commit()
    await _forget(entry)
    assert await _left(store) == ["all-new"]


async def test_with_no_receipt_ever_written_every_summary_goes(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    entry = await _entry()
    async with execution_db() as db:
        await _conversation(db, "a")
        await _conversation(db, "b")
        await db.commit()
    await _forget(entry)
    assert await _left(execution_db) == []


# -- (d) tools that carry other conversations' words, and unfinished runs ------------------------------

async def test_a_tree_that_called_a_carrier_tool_or_never_finished_a_run_loses_its_summaries(store):
    entry = await _entry()
    async with store() as db:
        for name, tools, status in (("searched", ("conversation_search",), "completed"),
                                    ("reported", ("progress_report",), "completed"),
                                    ("unfinished", (), "recording"),
                                    ("other-tool", ("web_search",), "completed")):
            await _conversation(db, name)
            await _run(db, name, status=status, tools=tools)
        await _conversation(db, "searched-child", parent="other-tool")
        await _run(db, "searched-child", tools=("conversation_search",))
        await _conversation(db, "quiet")
        await db.commit()
    await _forget(entry)
    assert await _left(store) == ["quiet"]


async def test_a_tool_answer_that_hands_memory_back_is_receipted(store, monkeypatch):
    """memory_note's listing (a set too full) and remember landing on a paused entry carry stored words to the model:
    each writes a receipt citing them, so their conversation's summary goes when that memory is deleted."""
    from server.orchestrator.tool_caller import ToolCaller, reset_caller, set_caller
    from server.registry.memory_executors import MemoryNoteExecutor
    from server.services import memory_tools_v2
    from server.services import personal_context as pc
    async with repository() as repo:
        listed = await repo.create(MemoryWrite(content="Uses zsh", kind="experience", core="notes",
                                               scope=MemoryScope(kind="global")), USER)
    async with store() as db:
        await _conversation(db, "noted")
        await _conversation(db, "untouched")
        await db.commit()
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "notes", (memory_tools_v2.NOTE_SETS["notes"][0], 1))
    token, seen = set_caller(ToolCaller(actor="host", spawn_id=None, conversation_id="noted")), untrusted.track_turn()
    try:
        with pc.bind(pc.TaskMemoryContext(task_id="t-noted", run_id="turn-n", conversation_id="noted",
                                          model_is_local=True)):
            out = await MemoryNoteExecutor().execute({"action": "add", "set": "notes", "text": "Prefers fish"})
    finally:
        reset_caller(token)
        untrusted.end_turn(seen)
    assert out["code"] == "core_set_full" and any(row["text"] == "Uses zsh" for row in out["entries"])
    await _forget(listed)
    assert await _left(store) == ["untouched"]


# -- a deleted parent that kept its sub-sessions --------------------------------------------------------

async def test_a_memory_that_reached_a_deleted_parent_clears_every_summary(store):
    """DELETE /conversations/{parent}?sub_sessions=keep promotes the sub-session to a chat (its parent_id goes) and
    tombstones the parent (its receipts stay): nothing links them any more, so every summary is cleared."""
    from server.api.conversations import delete_conversation
    entry = await _entry()
    async with store() as db:
        await _conversation(db, "parent")
        db.add(_receipt("parent", used=[entry["id"]]))
        await _conversation(db, "child", parent="parent")
        await _conversation(db, "unrelated")
        await db.commit()
    async with store() as db:
        await delete_conversation("parent", sub_sessions="keep", db=db)
    async with store() as db:
        child = await db.get(ConversationContext, "child")
        assert (child.kind, child.parent_id) == ("chat", None)
        assert (await db.get(ContextReceiptRecord, "r-parent-t-parent")) is not None
    assert await _left(store) == ["child", "unrelated"]
    await _forget(entry)
    assert await _left(store) == []


async def test_remember_landing_on_a_paused_entry_hands_nothing_back_and_cites_nothing(store):
    """The same words as an entry the user paused: the model is answered as for a fresh write (#1064), so nothing of
    that entry reached the conversation: no receipt cites it. Its repeat is a copy beside it, deleted with it."""
    from server.orchestrator.tool_caller import ToolCaller, reset_caller, set_caller
    from server.registry.memory_executors import RememberExecutor
    from server.services import personal_context as pc
    paused = await _entry("Prefers green tea")
    async with repository() as repo:
        paused = await repo.set_status(paused["id"], paused["version"], "paused", USER)
    async with store() as db:
        await _conversation(db, "remembered")
        await _conversation(db, "untouched")
        asked = ArslanMessage(conversation_id="remembered", role="user", content="Remember this", came_in="typed")
        db.add(asked)
        await db.commit()
    token = set_caller(ToolCaller(actor="host", spawn_id=None, conversation_id="remembered"))
    try:
        with pc.bind(pc.TaskMemoryContext(task_id="t-rem", run_id="turn-r", conversation_id="remembered", asked_message_id=asked.id,
                                          model_is_local=True)):
            out = await RememberExecutor().execute({"kind": "fact", "action": "append", "content": "Prefers green tea"})
    finally:
        reset_caller(token)
    assert out["id"] != paused["id"] and (await version_of(out)) == 1 and (await became(out)) != "paused"      # #1071, I2
    await _forget(paused, copies=2)
    # Deleting the paused entry also deletes the copy the model's repeat made beside it (I5, the user, 2026-12-03:
    # one row, deleted together), and that copy came from "remembered": its summary may hold it, so it goes.
    assert await _left(store) == ["untouched"]


# -- round 2 (max review) ------------------------------------------------------------------------------

async def test_a_run_the_boot_reaper_marked_interrupted_still_counts_as_unfinished(store):
    """A turn that crashed mid-way left no steps; at the next start the reaper marks it 'interrupted'."""
    from server.services import run_reaper
    entry = await _entry()
    async with store() as db:
        await _conversation(db, "crashed")
        await _run(db, "crashed", status="recording")
        await _conversation(db, "quiet")
        await db.commit()
    assert await run_reaper.mark_interrupted_runs() == 1
    await _forget(entry)
    assert await _left(store) == ["quiet"]


async def test_a_carrier_call_in_a_deleted_parent_clears_every_summary(store):
    """The parent searched other conversations, then was deleted keeping its sub-session (now a chat)."""
    from server.api.conversations import delete_conversation
    entry = await _entry()
    async with store() as db:
        await _conversation(db, "parent")
        await _run(db, "parent", tools=("conversation_search",))
        await _conversation(db, "sub-child", parent="parent")
        await _conversation(db, "unrelated")
        await db.commit()
    async with store() as db:
        await delete_conversation("parent", sub_sessions="keep", db=db)
    await _forget(entry)
    assert await _left(store) == []


async def test_memory_that_went_through_a_deleted_parent_to_a_sibling_clears_every_summary(store):
    """It reached kept sub-session 1, went back to the parent, and on in the parent's brief to kept sub-session 2."""
    from server.api.conversations import delete_conversation
    entry = await _entry()
    async with store() as db:
        await _conversation(db, "parent")
        await _conversation(db, "sub-1", parent="parent")
        db.add(_receipt("sub-1", used=[entry["id"]]))
        await _conversation(db, "sub-2", parent="parent")
        await _conversation(db, "unrelated")
        await db.commit()
    async with store() as db:
        await delete_conversation("parent", sub_sessions="keep", db=db)
        assert (await db.get(ConversationContext, "sub-1")).parent_id is None
    await _forget(entry)
    assert await _left(store) == []


@pytest.mark.parametrize("ctxkw", [{"model_is_local": False, "no_memory": True},
                                   {"model_is_local": False, "cloud_memory_default": False},
                                   {"model_is_local": False, "cloud_memory_default": True}, {}],
                         ids=["memory-off", "cloud-switch-off", "cloud-memory-on", "local"])
async def test_a_landing_on_an_entry_the_context_cannot_show_is_never_cited(store, ctxkw):
    """#1064 with #1056: a receipt never holds a hidden entry at its stored version (the review's probe)."""
    import dataclasses
    from tests.server.test_inb2_about_you_direct import _ctx, _write
    async with repository() as repo:
        stored = await repo.create(MemoryWrite(content="Takes blood pressure pills", kind="preference",
                                               scope=MemoryScope(kind="global"), sensitivity="sensitive",
                                               sensitive_acknowledged=True, use_policy="local_only"), USER)
    await _write("remember", "takes blood pressure pills", ctx=dataclasses.replace(_ctx(), **ctxkw))
    async with store() as db:
        cited = [(ref["id"], ref.get("revision")) for row in (await db.scalars(select(ContextReceiptRecord))).all()
                 for ref in row.receipt.get("used", []) if ref.get("kind") == "memory"]
    assert (stored["id"], stored["version"]) not in cited


@pytest.mark.parametrize("tool", ["remember", "memory_note"])
async def test_a_landing_on_an_entry_the_context_shows_is_cited(store, tool):
    """The other side of the test above: a repeat that lands on an entry the model is shown is receipted by id, so the
    conversation's summary goes when that entry is deleted. `memory_note` did not cite (review of #1058); `remember`'s
    cite had no test (review of #1064: a `cite = False` mutant survived)."""
    from tests.server.test_inb2_about_you_direct import _write
    async with repository() as repo:
        stored = await repo.create(MemoryWrite(content="Prefers green tea", kind="preference",
                                               core="about_you" if tool == "memory_note" else None,
                                               scope=MemoryScope(kind="global")), USER)
    out = await _write(tool, "Prefers green tea")
    assert out["id"] == stored["id"]
    async with store() as db:
        cited = [ref["id"] for row in (await db.scalars(select(ContextReceiptRecord))).all()
                 for ref in row.receipt.get("used", []) if ref.get("kind") == "memory"]
    assert stored["id"] in cited
