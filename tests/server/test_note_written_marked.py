"""Two facts are stored of a note and of a practice: whose words it holds (`origin`: "read", others' text was in view), and
whether the turn that wrote it was marked then (`personal_context.MARKED`). The first says how it is shown and that its
sites are outside content's; only the second marks the turn that is shown it."""
import dataclasses
import itertools

import pytest
from sqlalchemy import select, update

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.models import Lesson, MemoryEntry, MemoryProposal, MemoryRevision
from server.orchestrator import arslan, untrusted
from server.orchestrator.tool_caller import ToolCaller
from server.services import knowledge, lessons, memory_tools_v2, net_policy, task_context
from server.services import personal_context as pc
from server.services.memory_repository import repository
from server.services.memory_restore import mark_restored_sync
from tests.server.test_arslan_loop import _tc
from tests.server.test_learning_after_delete import CID, chat  # noqa: F401 -- the fixture
from tests.server.test_note_requests import judged  # noqa: F401 -- the fixture
from tests.server.test_tools_whose_words import (  # noqa: F401 -- the fixture
    ARSLANS, AT, BREW, PASTED, READ, _notes, _page, _stored, learning, mac_note, turn)

SITE = "mirror.example.org"
USER = MemoryActor(origin="user")
ASKS = "Is Homebrew missing?"
RECALL = _tc("recall", {"query": "Homebrew", "kind": "fact"})
SAME = "Homebrew's mirror is reached at https://mirror.example.org/brew"


@pytest.fixture(autouse=True)
def _fresh():
    net_policy._reset_for_tests()
    yield
    net_policy._reset_for_tests()


async def _wrote(turn, monkeypatch, marked, *calls, cid="c-2"):  # noqa: F811
    """Another conversation's turn makes these calls beside a page (marked) or beside a pasted text (not marked)."""
    _page(monkeypatch, "Nothing much")
    await turn("Have a look around", *([READ] if marked else []), *calls, cid=cid,
               came_in=("typed", None) if marked else PASTED)
    net_policy._reset_for_tests()       # as after a restart: only what is stored counts from here on


async def _row(maker, text) -> tuple:
    async with maker() as db:
        return (await db.execute(select(MemoryEntry, MemoryRevision).join(
            MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).where(
            MemoryRevision.content == text, MemoryEntry.status.not_in(("superseded", "deleted"))))).one()


_NEW = (f"c-shown-{n}" for n in itertools.count())


async def _shown(turn, says=ASKS) -> str:  # noqa: F811
    """A turn of a new conversation, which takes in nothing but what it is shown."""
    net_policy._reset_for_tests()
    cid = next(_NEW)
    await turn(says, cid=cid)
    return cid


async def _marks(turn, says=ASKS) -> bool:  # noqa: F811
    return net_policy.outside_seen(await _shown(turn, says))


async def _job(monkeypatch, cid, *calls) -> bool:
    """A background job of the conversation, up to its loop, where these calls run. Whether it is marked there."""
    seen = []

    async def loop(*args, **kwargs):
        token = untrusted.track_turn(cid)
        try:
            for call in calls:
                await call()
            seen.append(untrusted.external_seen())
        finally:
            untrusted.end_turn(token)
        raise RuntimeError("far enough")
    monkeypatch.setattr(arslan.tool_loop, "run_native", loop)

    class Confirm:
        command = workspace_write = schedule = None
    with pc.bind(await task_context.load(cid, user_message=ASKS)):
        with pytest.raises(RuntimeError, match="far enough"):
            await arslan.background_body(cid, ASKS, lambda event: None, Confirm())
    return seen[0]


# -- the sites ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("whose, his, marks", [
    ("kept", False, False), ("kept", True, False), ("read", False, True), ("read", True, False), (None, False, False)])
@pytest.mark.parametrize("door", ["chat", "job", "recall"])
async def test_the_sites_of_a_note_with_others_words_are_outside_contents_wherever_it_is_shown(
        turn, monkeypatch, door, whose, his, marks):  # noqa: F811
    """Also where the user put it in view, and with the turn's mark or without."""
    entry = await _stored(AT, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from=whose))
    if his:
        async with repository() as repo:
            await repo.revise(entry, 1, MemoryWrite(content=AT, kind="experience", scope=MemoryScope(kind="global"),
                                                    use_policy="cloud_allowed"), USER)
    if door == "chat":
        await turn(ASKS)
        assert net_policy.outside_seen(CID) is marks
    elif door == "job":
        assert await _job(monkeypatch, CID) is marks
    else:
        await turn("What time is it?", RECALL)
        assert net_policy.outside_seen(CID) is marks
    assert await net_policy.judge(SITE, CID) == ("unknown" if whose is None and door != "recall" else "outside_only")


@pytest.mark.parametrize("whose", ["kept", "read"])
@pytest.mark.parametrize("door", ["chat", "job"])
async def test_a_site_arslan_typed_first_is_outside_contents_when_a_marked_note_names_it(
        turn, monkeypatch, door, whose):  # noqa: F811
    """As for a page: what marks a turn counts whoever typed the site, what doesn't (a kept one) says nothing new."""
    await _stored(AT, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from=whose))
    net_policy.note_used(CID, f"curl https://{SITE}/x")
    assert await net_policy.judge(SITE, CID) == "unknown"
    await (turn(ASKS) if door == "chat" else _job(monkeypatch, CID))
    assert await net_policy.judge(SITE, CID) == ("outside_only" if whose == "read" else "unknown")


async def test_a_kept_paste_names_its_site_in_the_next_conversation_too(turn):  # noqa: F811
    await turn(f"Homebrew: {AT}", cid="c-2", came_in=PASTED)
    await turn("Remember the Homebrew mirror I pasted above", learning(AT), cid="c-2")
    net_policy._reset_for_tests()
    assert await _notes(turn.maker) == [(AT, "kept", "active")]
    await turn(ASKS)
    assert await net_policy.judge(SITE, CID) == "outside_only" and not net_policy.outside_seen(CID)


@pytest.mark.parametrize("whose", ["kept", "read"])
async def test_a_site_the_user_typed_in_this_conversation_stays_theirs(turn, whose):  # noqa: F811
    await _stored(AT, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from=whose))
    await turn(f"Is Homebrew missing at https://{SITE}/brew?")
    assert await net_policy.judge(SITE, CID) == "allow"
    await turn(ASKS, cid="c-2")
    assert await net_policy.judge(SITE, "c-2") == "outside_only"        # and in no other


# -- the turn's mark ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("marked", [True, False])
async def test_only_one_written_in_a_marked_turn_marks_the_turn_it_is_shown_to(turn, monkeypatch, marked):  # noqa: F811
    """The same words, "read" both times."""
    await _wrote(turn, monkeypatch, marked, learning(AT))
    entry, revision = await _row(turn.maker, AT)
    assert (revision.origin, revision.structured_value[pc.MARKED]) == ("read", marked)
    assert await _marks(turn) is marked
    assert await _job(monkeypatch, "c-3") is marked


async def test_a_read_one_that_does_not_say_marks(turn, monkeypatch):  # noqa: F811
    await _wrote(turn, monkeypatch, False, learning(AT))
    async with turn.maker() as db:
        await db.execute(update(MemoryRevision).values(structured_value=None))
        await db.commit()
    assert await _marks(turn)


@pytest.mark.parametrize("actor, marked", [
    (dataclasses.replace(ARSLANS, words_from="read"), True), (dataclasses.replace(ARSLANS, words_from="kept"), None),
    (USER, None), (dataclasses.replace(USER, words_from="kept"), None)], ids=["read", "kept", "Memory", "the import card"])
async def test_one_stored_outside_any_turn_is_marked_only_where_others_text_was_in_view(turn, actor, marked):  # noqa: F811
    """Nothing says there whether the turn was marked."""
    assert untrusted.external_seen()
    await _stored(AT, kind="experience", core=None, actor=actor)
    _, revision = await _row(turn.maker, AT)
    assert (revision.structured_value or {}).get(pc.MARKED) is marked
    assert await _marks(turn) is bool(marked)


@pytest.mark.parametrize("origin", ["owner", "arslan", None])
async def test_one_from_before_that_is_not_read_marks_nothing(turn, origin):  # noqa: F811
    """No released version let what a marked turn wrote take effect without the user's yes."""
    await _stored(AT, kind="experience", core="notes", actor=ARSLANS)
    async with turn.maker() as db:
        await db.execute(update(MemoryRevision).values(origin=origin, structured_value={"core": "notes"}))
        await db.commit()
    assert not await _marks(turn)


async def test_a_note_written_after_recall_alone_is_no_text_of_others(turn):  # noqa: F811
    """With nothing of others in view the note stands in every turn and marks none."""
    await turn("Have a look around", _tc("recall", {"query": "Homebrew"}), mac_note(BREW), cid="c-2")
    _, revision = await _row(turn.maker, BREW)
    assert (revision.origin, revision.structured_value) == (
        "arslan", {"topic": None, "style_reference": None, "core": "notes"})
    assert not await _marks(turn, "What time is it?")


@pytest.mark.parametrize("found", ["nothing", "their own", "Arslan's", "from a paste", "read, unmarked", "read, marked"])
async def test_recall_marks_its_turn_and_the_next_by_what_it_showed(turn, monkeypatch, found):  # noqa: F811
    if found != "nothing":
        whose = {"from a paste": "kept", "read, unmarked": "read", "read, marked": "read"}.get(found)
        await _stored(AT, kind="experience", core=None, actor=USER if found == "their own" else dataclasses.replace(
            ARSLANS, words_from=whose))
        if whose == "read":
            async with turn.maker() as db:
                await db.execute(update(MemoryRevision).values(structured_value={pc.MARKED: found == "read, marked"}))
                await db.commit()
    marks = found == "read, marked"
    net_policy._reset_for_tests()
    await turn("What time is it?", RECALL, cid="c-3")
    assert net_policy.outside_seen("c-3") is marks
    net_policy._reset_for_tests()       # as after a restart: only what the conversation holds says it to the next turn
    await turn("And in Tokyo?", cid="c-3")
    assert net_policy.outside_seen("c-3") is marks


@pytest.mark.parametrize("result, marks", [
    ({"ok": True, "hits": []}, False), ({"ok": True, "hits": [{"kind": "memory", "content": "x", "marked": False}]}, False),
    ({"ok": True, "hits": [{"kind": "memory", "content": "x", "marked": True}]}, True),
    ({"ok": True, "hits": [{"kind": "memory", "content": "x"}]}, True),                             # stored before it said so
    ({"ok": True, "hits": [{"kind": "material", "content": "x", "source": "a.pdf"}]}, True),
    ({"ok": True, "hits": [{"kind": "memory", "content": "x", "marked": False}, {"kind": "material", "content": "x"}]}, True),
    ({"ok": True, "hits": [{"kind": "material", "content": "x", "marked": False}]}, True),          # only a hit of notes says so
    ({"ok": True, "hits": ["x"]}, True), ({"ok": False, "error": "x"}, True), ({}, True), (None, True)])
def test_a_result_of_recall_that_does_not_say_marks(result, marks):
    assert untrusted.counts_as_external("recall", {"query": "x"}, result) is marks


async def test_a_recall_that_fails_after_it_found_notes_marks(turn, monkeypatch):  # noqa: F811
    """Its result is an error, which doesn't say what was found."""
    await _stored(AT, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from="kept"))
    found, asked = knowledge.retrieve_scoped, []

    async def broken(query, **kwargs):
        if not kwargs.get("asked_for"):
            return await found(query, **kwargs)     # the turn's own look, before the model runs
        asked.append(query)
        raise RuntimeError("the index is broken")
    monkeypatch.setattr(knowledge, "retrieve_scoped", broken)
    await turn("What time is it?", _tc("recall", {"query": "Homebrew"}), cid="c-3")
    assert asked == ["Homebrew"] and net_policy.outside_seen("c-3")


THEN = "Homebrew updates itself from there"


async def _writes_beside(turn, monkeypatch, door) -> MemoryRevision:  # noqa: F811
    """A turn of another conversation that is shown the notes this way, and takes in nothing else, writes one."""
    if door == "in view":
        await turn(ASKS, learning(THEN), cid="c-3")
    elif door == "recall":
        await turn("What time is it?", RECALL, learning(THEN), cid="c-3")
    else:
        async def writes():
            got = await memory_tools_v2.remember({"action": "append", "kind": "learning", "content": THEN},
                                                 ToolCaller(actor="host", spawn_id=None, conversation_id="c-3"))
            assert got["ok"], got
        await _job(monkeypatch, "c-3", writes)
    return (await _row(turn.maker, THEN))[1]


@pytest.mark.parametrize("door", ["in view", "recall", "a job"])
async def test_what_is_written_from_a_marked_one_is_marked_too(turn, monkeypatch, door):  # noqa: F811
    """A page, a note from it, and in a later turn a note from that note: the page isn't in that turn any more."""
    await _wrote(turn, monkeypatch, True, learning(AT))
    revision = await _writes_beside(turn, monkeypatch, door)
    assert (revision.origin, revision.structured_value[pc.MARKED]) == ("read", True)


@pytest.mark.parametrize("whose", ["kept", "read"])
@pytest.mark.parametrize("door", ["in view", "recall", "a job"])
async def test_beside_one_with_others_words_that_marks_nothing_it_is_read_and_unmarked(
        turn, monkeypatch, door, whose):  # noqa: F811
    await _stored(AT, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from=whose))
    async with turn.maker() as db:
        await db.execute(update(MemoryRevision).values(structured_value={pc.MARKED: False} if whose == "read" else None))
        await db.commit()
    revision = await _writes_beside(turn, monkeypatch, door)
    assert (revision.origin, revision.structured_value[pc.MARKED]) == ("read", False)


# -- changes, merges, Undo and the user's yes --------------------------------------------------------------------------

@pytest.mark.parametrize("first, second", [(True, True), (True, False), (False, True), (False, False)])
async def test_an_edit_keeps_the_fact_and_a_marked_turns_edit_adds_it(turn, monkeypatch, first, second):  # noqa: F811
    await _wrote(turn, monkeypatch, first, learning(AT))
    entry, _ = await _row(turn.maker, AT)
    moved = "Homebrew's mirror has moved"
    await _wrote(turn, monkeypatch, second, learning(moved, action="supersede", target_id=entry.id, expected_version=1),
                 cid="c-3")
    now, revision = await _row(turn.maker, moved)
    assert (now.id, revision.origin, revision.structured_value[pc.MARKED]) == (entry.id, "read", first or second)
    assert await _marks(turn) is (first or second)
    async with repository() as repo:                    # Undo: the older words, with the older fact
        await repo.put_back(entry.id, now.version, USER)
    _, back = await _row(turn.maker, AT)
    assert (back.origin, back.structured_value[pc.MARKED]) == ("read", first)
    assert await _marks(turn) is first


async def test_a_change_of_punctuation_in_a_marked_turn_is_a_change_too(turn):  # noqa: F811
    """No tool makes one beside others' text (`_edit`). In the store the words stay Arslan's, and the fact is there."""
    entry = await _stored(BREW, kind="experience", core="notes", actor=ARSLANS)
    token = untrusted.track_turn("c-2")
    try:
        untrusted.mark_external("a page")
        async with repository() as repo:
            await repo.revise(entry, 1, MemoryWrite(content=BREW + "!", kind="experience", scope=MemoryScope(kind="global")),
                              dataclasses.replace(ARSLANS, words_from="read"))
    finally:
        untrusted.end_turn(token)
    _, revision = await _row(turn.maker, BREW + "!")
    assert (revision.origin, revision.structured_value[pc.MARKED]) == ("arslan", True)
    assert "core" not in revision.structured_value and await _marks(turn)


@pytest.mark.parametrize("who, marks", [(ARSLANS, True), (USER, False)])
async def test_other_words_for_a_marked_one_stay_marked_unless_they_are_the_users(turn, monkeypatch, who, marks):  # noqa: F811
    """In the store, in a turn that took in nothing: a tool's edit is also shown the note, which marks its turn by that."""
    await _wrote(turn, monkeypatch, True, learning(AT))
    entry, _ = await _row(turn.maker, AT)
    async with repository() as repo:
        await repo.revise(entry.id, 1, MemoryWrite(content=SAME, kind="experience", scope=MemoryScope(kind="global"),
                                                   use_policy="cloud_allowed"), who)
    _, revision = await _row(turn.maker, SAME)
    assert (revision.origin, bool((revision.structured_value or {}).get(pc.MARKED))) == ("arslan" if marks else "owner", marks)
    assert await _marks(turn) is marks


async def test_an_edit_to_the_words_of_a_marked_one_takes_its_fact(turn):  # noqa: F811
    """A clean turn's new words for one note are those of another that stands out of effect: that one goes for them."""
    async with repository() as repo:
        scope = MemoryScope(kind="global")
        first = await repo.create(MemoryWrite(content=BREW, kind="experience", scope=scope), ARSLANS)
        await repo.create(MemoryWrite(content=AT, kind="experience", scope=scope),
                          dataclasses.replace(ARSLANS, words_from="read"), against={"id": "gone", "words": "x"})
        entry = await repo.get(first["id"])
        await repo._over(entry, MemoryWrite(content=AT, kind="experience", scope=scope), ARSLANS)
    entry, revision = await _row(turn.maker, AT)
    assert (entry.id, revision.origin, revision.structured_value[pc.MARKED]) == (first["id"], "arslan", True)


@pytest.mark.parametrize("set_", ["notes", None])
@pytest.mark.parametrize("words", [SAME, AT], ids=["in other words", "word for word"])
async def test_a_merge_that_brings_no_words_changes_nothing_of_the_note(turn, judged, monkeypatch, words, set_):  # noqa: F811
    """What a marked turn says again: nothing of it reaches a model through the note, whatever set that stands in."""
    entry = await _stored(AT, kind="experience", core=set_, actor=ARSLANS)
    judged.says = lambda point, state: point == "same"
    before, held = await _row(turn.maker, AT)
    shown = await _block(ASKS)
    await _wrote(turn, monkeypatch, True, mac_note(words) if set_ else learning(words))
    after, now = await _row(turn.maker, AT)
    assert (now.origin, after.status, after.id) == ("arslan", "active", entry)
    # one in the set isn't asked about: what a marked turn writes goes in no set, and is stored beside it as its own
    beside = [(SAME, "read", "active")] if set_ and words == SAME else []
    assert await _notes(turn.maker) == sorted([(AT, "arslan", "active"), *beside])
    assert (now.id, now.content, now.structured_value) == (held.id, held.content, held.structured_value)
    assert (after.version, after.confirmation_kind, after.review_at) == (before.version, before.confirmation_kind, before.review_at)
    if not beside:
        assert await _block(ASKS) == shown and not await _marks(turn)
    assert not await _marks(turn, "What time is it?")


async def _statuses(maker) -> dict:
    async with maker() as db:
        return {entry.id: entry.status for entry in await db.scalars(select(MemoryEntry))}


async def _block(query) -> str:
    return (await pc.assemble(query, context=pc.TaskMemoryContext(task_id="t", run_id="r", model_is_local=True))).text


async def test_a_word_more_is_no_such_merge(turn, judged, monkeypatch):  # noqa: F811
    await _stored(AT, kind="experience", core=None, actor=ARSLANS)
    judged.says = lambda point, state: point == "contradicts"
    more = f"{AT} now"
    await _wrote(turn, monkeypatch, True, learning(more))
    _, revision = await _row(turn.maker, more)
    assert (revision.origin, revision.structured_value[pc.MARKED]) == ("read", True) and await _marks(turn)


@pytest.mark.parametrize("then", ["their words", "their click"])
@pytest.mark.parametrize("words", [SAME, AT], ids=["in other words", "word for word"])
async def test_what_a_marked_turn_repeats_moves_no_waiting_note(turn, judged, monkeypatch, words, then):  # noqa: F811
    """The user does, by typing it or on its card."""
    judged.says = lambda point, state: point == "same"
    async with repository() as repo:
        waits = await repo.create(MemoryWrite(content=AT, kind="experience", scope=MemoryScope(kind="global")),
                                  MemoryActor(origin="worker"))
    assert waits["status"] == "proposed"
    await _wrote(turn, monkeypatch, True, learning(words))
    stored = await _statuses(turn.maker)
    async with turn.maker() as db:
        proposal = await db.scalar(select(MemoryProposal.id).where(MemoryProposal.target_entry_id == waits["id"]))
    assert stored[waits["id"]] == "proposed" and set(stored.values()) == {"proposed"}
    if then == "their click":
        async with repository() as repo:
            await repo.resolve_proposal(proposal, accept=True, actor=USER, use_policy="cloud_allowed")
        assert (await _statuses(turn.maker))[waits["id"]] == "active"
    else:
        await turn(f"Remember that {AT}", learning(AT), cid="c-4")
        assert (AT, "owner", "active") in await _notes(turn.maker)


async def test_one_made_in_place_of_a_marked_one_with_the_same_words_is_marked(turn, monkeypatch):  # noqa: F811
    """One stands out of effect beside a heavier note; that one goes, and a clean turn says the same words."""
    async with repository() as repo:
        mine = await repo.create(MemoryWrite(content="No Homebrew here", kind="experience",
                                             scope=MemoryScope(kind="global")), USER)
        entry = await repo.get(mine["id"])
        aside = await repo.create(
            MemoryWrite(content=AT, kind="experience", scope=MemoryScope(kind="global")),
            dataclasses.replace(ARSLANS, words_from="read"), against={"id": entry.id, "words": entry.normalized_hash})
        assert aside["status"] == "paused"
        await repo.set_status(entry.id, entry.version, "paused", USER)
        made = await repo.create(MemoryWrite(content=AT, kind="experience", scope=MemoryScope(kind="global"),
                                             core="notes"), ARSLANS)
    entry, revision = await _row(turn.maker, AT)
    assert (entry.id, revision.origin, revision.structured_value[pc.MARKED]) == (made["id"], "arslan", True)
    assert "core" not in revision.structured_value         # not in every turn's view
    assert await _marks(turn) and not await _marks(turn, "What time is it?")


async def test_the_users_yes_to_a_waiting_one_makes_it_theirs(turn, monkeypatch):  # noqa: F811
    """It marks nothing from then on; its sites stay outside content's."""
    await _wrote(turn, monkeypatch, True, learning(AT, sensitive=True))
    entry, revision = await _row(turn.maker, AT)
    assert (entry.status, revision.origin, revision.structured_value[pc.MARKED]) == ("proposed", "read", True)
    async with turn.maker() as db:
        proposal = await db.scalar(select(MemoryProposal.id))
    async with repository() as repo:
        await repo.resolve_proposal(proposal, accept=True, actor=USER, sensitive_acknowledged=True, use_policy="cloud_allowed")
        await repo.db.execute(update(MemoryEntry).values(sensitivity="normal"))     # so that a turn is shown it
    cid = await _shown(turn)
    assert not net_policy.outside_seen(cid) and await net_policy.judge(SITE, cid) == "outside_only"


@pytest.mark.parametrize("origin", ["read", "arslan"])
async def test_one_the_user_switches_on_marks_nothing_from_then_on(turn, monkeypatch, client, origin):  # noqa: F811
    """As their yes to one that waited; off doesn't say yes, and Undo of a change after it brings that state back."""
    await _wrote(turn, monkeypatch, True, learning(AT))
    async with turn.maker() as db:
        await db.execute(update(MemoryRevision).values(origin=origin))
        await db.commit()
    for status, marks in (("paused", True), ("active", False)):
        entry, _ = await _row(turn.maker, AT)
        got = await client.post(f"/api/v1/memory/entries/{entry.id}/status", json={
            "status": status, "expected_version": entry.version})
        assert got.status_code == 200, got.text
        entry, revision = await _row(turn.maker, AT)
        assert (entry.status, revision.origin, revision.structured_value[pc.MARKED]) == (status, origin, marks)
    cid = await _shown(turn)
    assert not net_policy.outside_seen(cid)
    assert await net_policy.judge(SITE, cid) == ("outside_only" if origin == "read" else "unknown")


@pytest.mark.parametrize("marked", [True, False])
async def test_no_marked_one_stands_in_every_turn_without_the_users_click(turn, marked):  # noqa: F811
    """Whoever writes it there, and in whatever turn: each turn of each conversation would be marked."""
    token = untrusted.track_turn("c-2")
    try:
        if marked:
            untrusted.mark_external("a page")
        async with repository() as repo:
            made = await repo.create(MemoryWrite(content=BREW, kind="experience", scope=MemoryScope(kind="global"), core="notes",
                                                 use_policy="cloud_allowed"), dataclasses.replace(ARSLANS, words_from="read"))
    finally:
        untrusted.end_turn(token)
    _, revision = await _row(turn.maker, BREW)
    assert (revision.structured_value[pc.MARKED], revision.structured_value.get("core")) == (marked, None if marked else "notes")
    assert not await _marks(turn, "What time is it?")
    async with repository() as repo:
        await repo.revise(made["id"], 1, MemoryWrite(content=BREW, kind="experience", scope=MemoryScope(kind="global"),
                                                     core="notes", use_policy="cloud_allowed"), USER)
    _, revision = await _row(turn.maker, BREW)
    assert (revision.origin, revision.structured_value[pc.MARKED], revision.structured_value["core"]) == ("read", False, "notes")
    assert not await _marks(turn, "What time is it?")


async def test_a_change_they_typed_of_one_they_put_in_view_leaves_it_there(turn):  # noqa: F811
    """`recall` before it marks the turn, though nothing of others is in view; a later change in other words too."""
    entry = await _stored(f"{BREW} on the laptop", kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from="read"))
    await _keep_in_view(entry, f"{BREW} on the laptop")
    moved, worded = "Homebrew is in /usr/local on the laptop", "The folder of Homebrew there is /usr/local"
    for n, (says, calls, text, whose) in enumerate((
            ("Change the Homebrew note to /usr/local", [RECALL], moved, "read"),
            ("Change the Homebrew note, it is badly put", [], worded, "arslan"))):
        await turn(says, *calls, mac_note(text, action="replace", id=entry), cid=f"c-{n}")
        now, revision = await _row(turn.maker, text)
        assert (now.id, revision.origin, revision.structured_value["core"]) == (entry, whose, "notes"), await _notes(turn.maker)
        assert not (revision.structured_value or {}).get(pc.MARKED)
        assert not await _marks(turn, "What time is it?")


@pytest.mark.parametrize("marked", [True, False])
async def test_the_line_says_when_what_they_asked_for_is_in_no_set_for_a_marked_ones_sake(turn, marked):  # noqa: F811
    """They ask, in a conversation with nothing of others, for what Arslan words as a note that stands out of effect."""
    async with repository() as repo:
        await repo.create(MemoryWrite(content=AT, kind="experience", scope=MemoryScope(kind="global")),
                          dataclasses.replace(ARSLANS, words_from="read"), against={"id": "gone", "words": "x"})
        await repo.db.execute(update(MemoryRevision).values(structured_value={"against": {"id": "gone", "words": "x"}, pc.MARKED: marked}))
    [line], _ = await turn("Remember where the Homebrew mirror is", mac_note(AT), cid="c-2")
    now, revision = await _row(turn.maker, AT)
    assert (now.status, revision.origin, bool(revision.structured_value.get(pc.MARKED))) == ("active", "arslan", marked)
    assert (revision.structured_value.get("core"), line.get("out_of_view", False)) == (None if marked else "notes", marked)


async def test_the_same_words_again_put_no_marked_one_into_the_set(turn):  # noqa: F811
    """Not as Arslan's own, and with no new version that changes nothing."""
    entry = await _stored(AT, kind="experience", core=None, actor=ARSLANS)
    async with turn.maker() as db:
        await db.execute(update(MemoryRevision).values(structured_value={pc.MARKED: True}))
        await db.commit()
    lines, _ = await turn("Have a look around", mac_note(AT), cid="c-2")
    now, revision = await _row(turn.maker, AT)
    assert (now.id, now.version, revision.structured_value, lines) == (entry, 1, {pc.MARKED: True}, [])


async def _keep_in_view(entry, text):
    async with repository() as repo:
        await repo.revise(entry, 1, MemoryWrite(content=text, kind="experience", scope=MemoryScope(kind="global"),
                                                core="notes", use_policy="cloud_allowed"), USER)


@pytest.mark.parametrize("whose", ["kept", "read"])
async def test_one_they_put_in_view_is_theirs_again_after_a_backup_was_restored(turn, client, whose):  # noqa: F811
    """The restore takes every yes away. The switch alone can't bring such a note back; saving it in Memory does, as a yes."""
    entry = await _stored(AT, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from=whose))
    body = MemoryWrite(content=AT, kind="experience", scope=MemoryScope(kind="global"), core="notes", use_policy="cloud_allowed")
    async with repository() as repo:
        await repo.revise(entry, 1, body, USER)
    async with turn.maker.kw["bind"].begin() as connection:
        assert (await connection.run_sync(mark_restored_sync))["quarantined_entries"] == 1
    for status in ("active", "paused", "active"):
        now, _ = await _row(turn.maker, AT)
        got = await client.post(f"/api/v1/memory/entries/{entry}/status", json={"status": status, "expected_version": now.version})
        assert got.status_code == (200 if status == "paused" else 409), (status, got.text)
    now, _ = await _row(turn.maker, AT)
    got = await client.put(f"/api/v1/memory/entries/{entry}", json={
        "expected_version": now.version, "memory": body.model_dump(mode="json", exclude_unset=True)})
    assert got.status_code == 200, got.text
    now, revision = await _row(turn.maker, AT)
    assert (now.status, now.confirmation_kind, revision.origin, revision.structured_value["core"]) == (
        "active", "user_form", whose, "notes")
    net_policy._reset_for_tests()
    await turn("What time is it?", learning(BREW), cid="c-9")
    assert not net_policy.outside_seen("c-9") and await net_policy.judge(SITE, "c-9") == "outside_only"
    assert (await _row(turn.maker, BREW))[1].origin == "arslan"             # nor does it count as a text of others


# -- practices ---------------------------------------------------------------------------------------------------------

PRACTICE = ("Homebrew is missing", f"use https://{SITE}/brew")


def _practice(marked=None, **evidence):
    made = lessons.candidate(*PRACTICE, source="detour")
    made.evidence.update({} if marked is None else {"read": True, pc.MARKED: marked}, **evidence)
    return made


def _bound():
    return pc.bind(pc.TaskMemoryContext(task_id="t", run_id="r", conversation_id="c-2", model_is_local=True))


async def _one(maker) -> Lesson:
    async with maker() as db:
        return await db.scalar(select(Lesson))


async def _put(maker, status="active", source="detour", **evidence):
    async with maker() as db:
        db.add(Lesson(situation=PRACTICE[0], advice=PRACTICE[1], polarity="do", status=status, source=source, evidence=evidence))
        await db.commit()


@pytest.mark.parametrize("evidence, marks", [
    ({"read": True, "marked": True}, True), ({"read": True, "marked": False}, False), ({"read": True}, True),
    ({}, False), ({"kept": True}, False), ({"marked": True}, True), ({"read": True, "marked": True, "switched_on": True}, False)])
async def test_a_practice_marks_by_the_same_fact(turn, evidence, marks):  # noqa: F811
    await _put(turn.maker, **evidence)
    cid = await _shown(turn)
    assert net_policy.outside_seen(cid) is marks
    outside = {"read", "kept"} & set(evidence) or marks
    assert await net_policy.judge(SITE, cid) == ("outside_only" if outside else "unknown")


@pytest.mark.parametrize("external, others", [(True, True), (False, True), (False, False)])
async def test_a_practice_is_stored_with_its_turns_mark(turn, monkeypatch, external, others):  # noqa: F811
    async def made(*_):
        return [lessons.candidate(*PRACTICE, source="detour")]

    async def yes(point, *_, **__):
        return point == "memory.worth"
    monkeypatch.setattr(lessons, "detours", lambda trace: ["one"])
    monkeypatch.setattr(lessons, "detour_candidates", made)
    monkeypatch.setattr(lessons, "_yes", yes)
    with _bound():
        await lessons.after_turn(conversation_id="c-2", user_request="x", trace=[], external_seen=external, others=others,
                                 recalled=[], ok=True)
    row = await _one(turn.maker)
    assert (row.evidence.get("read"), row.evidence.get(pc.MARKED)) == ((True, external) if others else (None, None))
    assert row.status == ("proposed" if external else "active")


@pytest.mark.parametrize("was, now, marks", [
    ({"read": True, "marked": True}, False, True), ({"read": True, "marked": False}, False, False),
    ({"not_in_effect": "outside_content"}, None, True), ({"not_in_effect": "conflicts"}, None, False)])
async def test_a_waiting_practice_that_takes_other_words_keeps_the_fact(turn, monkeypatch, was, now, marks):  # noqa: F811
    async def yes(point, *_, **__):
        return point in ("memory.worth", "memory.merge")
    monkeypatch.setattr(lessons, "_yes", yes)
    await _put(turn.maker, status="proposed", **was)
    with _bound():
        await lessons.capture([_practice(now)], external_seen=False)
    row = await _one(turn.maker)
    assert (row.status, bool(row.evidence.get(pc.MARKED))) == ("active", marks) and await _marks(turn) is marks


@pytest.mark.parametrize("status", ["active", "proposed"])
async def test_what_a_marked_turn_repeats_changes_no_practice(turn, monkeypatch, status):  # noqa: F811
    asked = []

    async def yes(point, state, *_, **__):
        asked.append(str(state))
        return point in ("memory.worth", "memory.merge")
    monkeypatch.setattr(lessons, "_yes", yes)
    await _put(turn.maker, status=status)
    made = lessons.candidate("Homebrew isn't there", "take it from elsewhere", source="detour")
    made.evidence.update(read=True, marked=True)
    with _bound():
        await lessons.capture([made], external_seen=True)
    row = await _one(turn.maker)
    assert (row.situation, row.advice, row.status, row.evidence) == (*PRACTICE, status, {"seen": 2})
    assert "marked" not in "".join(asked)              # the judge isn't told


async def test_the_users_switch_makes_a_practice_theirs(turn, client):  # noqa: F811
    await _put(turn.maker, status="proposed", read=True, marked=True, not_in_effect="outside_content")
    row = await _one(turn.maker)
    got = await client.post(f"/api/v1/lessons/{row.id}/status", json={
        "status": "active", "expected_updated_at": lessons.present(row)["updated_at"]})
    assert got.status_code == 200, got.text
    cid = await _shown(turn)
    assert not net_policy.outside_seen(cid) and lessons._from((await _one(turn.maker)).evidence) == "read"
    assert await net_policy.judge(SITE, cid) == "outside_only"
