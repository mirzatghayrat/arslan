"""Guards of the saving of notes that the tests by rule don't notice when they are gone (docs/specs/2026-12-22-saving-notes.md,
section 9): each of these fails with its guard taken out of the code."""
import dataclasses

import pytest

from arslan.companion.memory import MemoryError, MemoryScope, MemoryWrite
from server.db.models import Run, Setting
from server.services import memory_tools_v2, personal_context, side_chats
from server.services.memory_merge import Match
from server.services.memory_repository import level, repository
from server.services.personal_context import CORE_KIND
from server.services.sub_sessions import BRIEF_SOURCE
from tests.server.test_arslan_loop import _tc
from tests.server.test_learning_after_delete import chat  # noqa: F401  (the fixture)
from tests.server.test_note_requests import ARSLANS, USER, _all, judged  # noqa: F401
from tests.server.test_tools_whose_words import (  # noqa: F401
    BREW, TEA, _notes, _stored, learning, mac_note, remember, turn)
from tests.server.test_two_calls import asked, fact
from tests.server.test_whose_words import mixed

MONDAYS, TUESDAYS, FRIDAYS = "Invoices are paid on Mondays", "Invoices are paid on Tuesdays", "Invoices are paid on Fridays"
UPLOADS = "Uploads go to files.example.net"


def _by(origin):
    """Who stored a note with this origin."""
    return USER if origin == "owner" else ARSLANS if origin == "arslan" else dataclasses.replace(ARSLANS, words_from=origin)


def _over(core="notes", content=MONDAYS):
    return MemoryWrite(content=content, kind="experience", core=core, scope=MemoryScope(kind="global"))


def _contradicts(judged, *texts):  # noqa: F811
    """The judge says "contradicts" of these notes, asked about one by one or in a list."""
    def says(point, state):
        there = state["existing"] if isinstance(state["existing"], list) else [state["existing"]]
        return point == "contradicts" and next((n for n, text in enumerate(there, 1) if text in texts), 0)
    judged.says = says


async def _origin_of(turn, text):  # noqa: F811
    return [origin for content, origin, _ in await _notes(turn.maker) if content == text]


# whether others' text was in view

async def test_with_no_conversation_to_ask_about_others_text_counts_as_there(turn):  # noqa: F811
    async with repository() as repo:
        assert await repo.others_in_view(None, now=False) is True


async def test_an_earlier_run_that_broke_off_counts(turn):  # noqa: F811
    async with turn.maker() as db:
        db.add(Run(conversation_id="c-9", read_outside=None))
        await db.commit()
    await turn("Have a look around", mac_note(BREW), cid="c-9")
    assert await _origin_of(turn, BREW) == ["read"]


@pytest.mark.parametrize("found, origin", [("read", "read"), ("kept", "read"), ("owner", "arslan")])
async def test_a_note_written_after_a_recall_goes_by_what_it_brought(turn, found, origin):  # noqa: F811
    await _stored(UPLOADS, kind="experience", core=None, actor=_by(found))
    await turn("Have a look around", _tc("recall", {"query": "Where do uploads go?"}), mac_note(BREW), cid="c-9")
    assert await _origin_of(turn, BREW) == [origin]


async def test_a_listed_pasted_note_that_they_put_in_view_marks_nothing(turn):  # noqa: F811
    note = await _stored(UPLOADS, kind="experience", core=None, actor=_by("kept"))
    async with repository() as repo:
        await repo.revise(note, 1, _over(content=UPLOADS).model_copy(update={"use_policy": "cloud_allowed"}), USER)
    await turn("Have a look around", mac_note("x", action="remove", id="not-in-the-set"), mac_note(BREW), cid="c-9")
    assert await _origin_of(turn, BREW) == ["arslan"]


# who asks

@pytest.mark.parametrize("came_in", [("typed", None), ("mixed", None), (None, None)], ids=["typed", "mixed", "unknown"])
@pytest.mark.parametrize("source", [BRIEF_SOURCE, side_chats.BACK_SOURCE])
async def test_a_brief_or_a_reply_brought_back_asks_for_nothing_however_it_came_in(turn, source, came_in):  # noqa: F811
    await turn(f"Remember that {TEA}", remember(TEA), came_in=came_in, source=source, cid="c-9")
    assert await _notes(turn.maker) == []


async def test_with_no_answer_what_they_asked_for_is_in_effect_and_no_note_is_named(turn, judged, monkeypatch):  # noqa: F811
    await _stored(MONDAYS)
    judged.says = lambda point, state: None
    told, real = [], memory_tools_v2.remember

    async def listening(args, caller):
        told.append(await real(args, caller))
        return told[-1]
    monkeypatch.setattr(memory_tools_v2, "remember", listening)
    await turn("Remember that my invoices go out on Fridays", remember("The user's invoices are paid on Fridays"), cid="c-9")
    assert (await _all())["The user's invoices are paid on Fridays"]["status"] == "active"
    assert [("goes_against" in one, one["ok"]) for one in told] == [(False, True)]


# others' words stand in no set by themselves

async def test_a_pasted_text_that_they_put_on_arslans_note_takes_it_out_of_its_set(turn, judged):  # noqa: F811
    note = await _stored(MONDAYS, kind="experience", core="notes", actor=ARSLANS)
    text, came_in = mixed(("Change the note on invoices to this: ", False), (FRIDAYS, True))
    await turn(text, mac_note(FRIDAYS, action="replace", id=note), came_in=came_in, cid="c-9")
    assert {(one["id"], text, one["origin"], one["core"]) for text, one in (await _all()).items()} == {
        (note, FRIDAYS, "kept", None)}


@pytest.mark.parametrize("in_view", [False, True], ids=["found where it fits", "put in view by them"])
async def test_a_second_pasted_text_takes_the_place_of_the_first_unless_that_one_is_in_view(turn, judged, in_view):  # noqa: F811
    """By the reading after the turn. A tool's note is Arslan's with others' text in view where it was shown the first."""
    note = await _stored(MONDAYS, kind="experience", core=None, actor=_by("kept"))
    if in_view:
        async with repository() as repo:
            await repo.revise(note, 1, _over(), USER)
    _contradicts(judged, MONDAYS)
    text, came_in = mixed(("Remember this: ", False), (FRIDAYS, True))
    lines, _ = await turn(text, came_in=came_in, cid="c-9", reading=[{"asked": [asked("Remember this")]}, fact(FRIDAYS)])
    assert {(text, one["id"] == note, one["origin"], one["core"]) for text, one in (await _all()).items()} == {
        (FRIDAYS, not in_view, "kept", None), *([(MONDAYS, True, "kept", "notes")] if in_view else [])}
    assert [(line["content"], bool(line.get("replaced"))) for line in lines] == [(FRIDAYS, not in_view)]
    if not in_view:
        async with repository() as repo:
            await repo.put_back(note, 2, USER)
        assert set(await _all()) == {MONDAYS}


async def test_a_pasted_text_that_takes_the_place_of_one_in_a_set_leaves_the_set(turn, monkeypatch):  # noqa: F811
    """So it needs no room there."""
    note, longer = await _stored(MONDAYS, kind="experience", core="notes", actor=ARSLANS), f"{FRIDAYS}, in cash"
    monkeypatch.setattr(personal_context, "CORE_NOTES_CHARS", len(MONDAYS))
    async with repository() as repo:
        await repo.place(Match(note, 1, "contradicts"), _over(None, longer), dataclasses.replace(_by("kept"), asked=True))
    assert {(one["id"], text, one["origin"], one["core"]) for text, one in (await _all()).items()} == {
        (note, longer, "kept", None)}


@pytest.mark.parametrize("said, put", [("Have a look around", None), (f"Remember that {BREW}", "notes")], ids=["unasked", "their very words"])
@pytest.mark.parametrize("whose", ["read", "kept"])
async def test_the_same_words_noted_again_put_a_note_of_others_in_no_set(turn, judged, whose, said, put):  # noqa: F811
    """In a clean turn, whose own note would go into the set; there it would stand in every conversation."""
    await _stored(BREW, kind="experience", core=None, actor=_by(whose))
    await turn(said, mac_note(BREW), cid="c-9")
    assert {(one["origin"], one["core"]) for one in (await _all()).values()} == {("owner" if put else whose, put)}


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("whose", ["read", "kept"])
async def test_the_user_puts_a_note_of_others_in_view_by_adding_its_words(turn, whose, private):  # noqa: F811
    """On the Memory page: by their own hand."""
    note = await _stored(BREW, kind="experience", core=None, actor=_by(whose))
    async with repository() as repo:
        if private:
            (await repo.get(note)).sensitivity = "sensitive"
        await repo.create(_over("notes", BREW), USER)
    assert {(one["id"], one["core"]) for one in (await _all()).values()} == {(note, "notes")}


@pytest.mark.parametrize("whose", ["owner", "arslan"])
@pytest.mark.parametrize("there, named", [("about_you", "notes"), ("notes", "about_you")])
async def test_their_words_take_the_place_of_a_note_in_the_other_set(turn, judged, there, named, whose):  # noqa: F811
    """The note stays in its set, whichever the call names."""
    note = await _stored(MONDAYS, kind=CORE_KIND[there], core=there)
    async with repository() as repo:
        (await repo._revision(await repo.get(note))).origin = whose
    _contradicts(judged, MONDAYS)
    [line], _ = await turn(f"Remember that {FRIDAYS}", mac_note(FRIDAYS, set=named), cid="c-9")
    assert {(one["id"], one["version"], text, one["origin"], one["core"], one["kind"]) for text, one in (await _all()).items()} == {
        (note, 2, FRIDAYS, "owner", there, CORE_KIND[there])}
    assert (line["content"], line["replaced"]) == (FRIDAYS, True)
    async with repository() as repo:
        await repo.put_back(note, line["version"], USER)
    assert {(text, one["core"]) for text, one in (await _all()).items()} == {(MONDAYS, there)}


# a change of one note reaches no other

async def test_a_change_stored_beside_leaves_a_note_with_its_words_in_its_set(turn, judged):  # noqa: F811
    theirs = await _stored(MONDAYS, kind="experience", core=None)
    same = await _stored(FRIDAYS, kind="experience", core="notes", actor=ARSLANS)
    await turn("Have a look around", learning(FRIDAYS, action="supersede", target_id=f"[{theirs} v1]"), cid="c-9")
    after = await _all()
    assert (after[FRIDAYS]["id"], after[FRIDAYS]["core"], after[MONDAYS]["version"]) == (same, "notes", 1)


@pytest.mark.parametrize("whose", ["kept", "read", "arslan"])
async def test_a_change_of_a_note_they_put_in_view_isnt_held_against_its_own_old_words(turn, judged, whose):  # noqa: F811
    note = await _stored(MONDAYS, kind="experience", core=None, actor=_by(whose))
    async with repository() as repo:
        await repo.revise(note, 1, _over().model_copy(update={"use_policy": "cloud_allowed"}), USER)
    _contradicts(judged, MONDAYS)
    await turn("Change the invoices note to Fridays", mac_note(FRIDAYS, action="replace", id=note), cid="c-9")
    assert {(text, one["id"], one["core"], one["status"]) for text, one in (await _all()).items()} == {
        (FRIDAYS, note, "notes", "active")}


# what is over, and what can't be undone any more

@pytest.mark.parametrize("how", ["turned off", "other words", "deleted"])
async def test_a_rule_of_theirs_that_is_gone_keeps_nothing_out_of_effect(turn, judged, how):  # noqa: F811
    theirs = await _stored(MONDAYS, kind="experience", core=None)
    _contradicts(judged, MONDAYS)
    await turn("Have a look around", learning(FRIDAYS), cid="c-9")
    assert (await _all())[FRIDAYS]["status"] == "paused"
    async with repository() as repo:
        if how == "turned off":
            await repo.set_status(theirs, 1, "paused", USER)
        elif how == "deleted":
            await repo.delete_entry(theirs, 1, USER)
        else:
            await repo.revise(theirs, 1, _over(None, "The shop is closed in August"), USER)
    judged.says = lambda point, state: False
    await turn("Have a look around", learning(FRIDAYS), cid="c-10")
    assert (await _all())[FRIDAYS]["status"] == "active"


@pytest.mark.parametrize("put_there, weighs", [(None, "owner"), ("notes", "arslan")], ids=["by them", "by Arslan"])
async def test_a_note_of_arslans_weighs_after_an_undo_what_it_did_before(turn, judged, put_there, weighs):  # noqa: F811
    """As theirs where they had put it in view; where Arslan had, their saving it once more changes nothing."""
    note = await _stored(MONDAYS, kind="experience", core=put_there, actor=ARSLANS)
    async with repository() as repo:
        await repo.revise(note, 1, _over().model_copy(update={"use_policy": "cloud_allowed"}), USER)

    async def weight():
        async with repository() as repo:
            return await repo.weight(await repo._revision(await repo.get(note)), asked=False)
    before = await weight()
    [line], _ = await turn("Forget the invoices note", reading=[{"take_out": [{"message": 1, "words": "Forget the invoices note"}]}], cid="c-10")
    assert (line["taken_out"], await weight()) == (True, level("arslan"))
    async with repository() as repo:
        await repo.put_back(note, line["version"], USER)
    assert await weight() == before == level(weighs)


async def test_an_undo_on_the_line_of_an_older_change_is_refused(turn, judged):  # noqa: F811
    note = await _stored(MONDAYS, kind="experience", core="notes", actor=ARSLANS)
    async with repository() as repo:
        for version, text in ((1, TUESDAYS), (2, FRIDAYS)):
            await repo.revise(note, version, _over(content=text), ARSLANS, replaces=True)
    async with repository() as repo:
        with pytest.raises(MemoryError, match="memory_version_conflict"):
            await repo.put_back(note, 2, USER)
    assert set(await _all()) == {FRIDAYS}


# what the model hears of two notes

@pytest.mark.parametrize("private", [False, True], ids=["in effect", "waits"])
async def test_the_model_never_hears_that_a_note_counts_that_may_still_wait(turn, judged, monkeypatch, private):  # noqa: F811
    await _stored(MONDAYS, kind="experience", core=None)
    async with turn.maker() as db:
        db.add(Setting(key="sensitive_memory_in_conversations", value="true"))      # else a private one is compared with none
        await db.commit()
    _contradicts(judged, MONDAYS)
    told, real = [], memory_tools_v2.remember

    async def listening(args, caller):
        told.append(await real(args, caller))
        return told[-1]
    monkeypatch.setattr(memory_tools_v2, "remember", listening)
    await turn("Remember that invoices don't wait for the first day of the week", learning(FRIDAYS, sensitive=private), cid="c-9")
    assert ((await _all())[FRIDAYS]["status"], [one["note"] for one in told]) == ("proposed" if private else "active", [
        "The user asked for this one, and the other one stayed, though the two go against each other. Tell them, and that "
        "they can name the one to take out. A private note waits for their yes first."])
