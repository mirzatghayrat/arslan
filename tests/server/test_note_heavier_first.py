"""Whatever a tool writes is held against the notes that weigh more before anything else (docs/specs/2026-12-22-saving-notes.md,
section 9): a new note and a change alike, whatever lighter note stands nearer, and whatever else the message asks for."""
import dataclasses
import itertools

import pytest
from sqlalchemy import func, select

from arslan.companion.memory import MemoryScope, MemoryWrite
from server.db.models import ConversationContext, MemoryProposal, Project, Setting
from server.services import memory_merge
from server.services.memory_repository import repository
from tests.server.test_learning_after_delete import CID, chat  # noqa: F401  (the fixture)
from tests.server.test_note_requests import ARSLANS, AT_ONCE, RULE, USER, _all, judged  # noqa: F401
from tests.server.test_tools_whose_words import READ, _page, _stored, about_you, learning, mac_note, remember, turn  # noqa: F401
from tests.server.test_two_calls import fact

LIGHT, NEARER = "Invoices are paid at once a week", "Invoices are paid at once a month"


def _judge(judged, *against, same=()):  # noqa: F811
    """Contradicts these, says the same as those."""
    def says(point, state):
        if isinstance(state["existing"], list):
            return next((place for place, text in enumerate(state["existing"], 1) if text in against), False)
        return state["existing"] in (against if point == "contradicts" else same)
    judged.says = says


@pytest.mark.parametrize("how, where, beside", list(itertools.product(
    ["new", "new in a set", "replace", "supersede", "merge"], ["in a set", "in no set", "above a project"],
    ["nothing else", "a lighter one too", "remember in the message"])))
async def test_nothing_a_page_says_is_in_effect_beside_their_rule(turn, monkeypatch, judged, how, where, beside):  # noqa: F811
    _page(monkeypatch, AT_ONCE)
    project = where == "above a project"
    if project:
        async with turn.maker() as db:
            db.add(Project(id="p-1", name="A"))
            await db.flush()
            db.add(ConversationContext(id=CID, project_id="p-1"))
            await db.commit()
    rule = await _stored(RULE, core="about_you" if where == "in a set" else None)
    if beside == "a lighter one too":
        await _stored(NEARER, kind="experience", core=None, actor=ARSLANS)
    if project and how == "supersede":
        await turn("Have a look around", learning(LIGHT))                          # one of the project's own
        note = (await _all())[LIGHT]["id"]
    else:
        note = await _stored(LIGHT, kind="experience", core="notes" if how == "replace" else None, actor=ARSLANS)
    _judge(judged, RULE, NEARER, same=(LIGHT,) if how == "merge" else ())
    call = {"new in a set": mac_note(AT_ONCE), "replace": mac_note(AT_ONCE, action="replace", id=note),
            "supersede": remember(AT_ONCE, kind="learning", action="supersede", target_id=note, expected_version=1),
            }.get(how, learning(AT_ONCE))
    ask = "What does example.com say?"
    await turn(f"Remember that I like tea. {ask}" if beside.startswith("remember") else ask, READ, call)
    notes = await _all()
    assert (notes[RULE]["id"], notes[RULE]["version"], notes[RULE]["status"]) == (rule, 1, "active")
    assert notes[AT_ONCE]["status"] == "paused" and notes[LIGHT]["status"] == "active"
    async with repository() as repo:
        assert await repo.db.scalar(select(func.count()).select_from(MemoryProposal)) == 0
    assert judged.asked[-1] == ("contradicts", [RULE])                                    # one question settled it


@pytest.mark.parametrize("how", ["new", "replace"])
async def test_without_an_answer_it_waits_out_of_effect(turn, monkeypatch, judged, how):  # noqa: F811
    _page(monkeypatch, "x")
    await _stored(RULE)
    note = await _stored(LIGHT, kind="experience", core="notes", actor=ARSLANS)
    judged.says = lambda point, state: None
    await turn("Have a look", READ, learning(AT_ONCE) if how == "new" else mac_note(AT_ONCE, action="replace", id=note))
    notes = await _all()
    assert (notes[AT_ONCE]["status"], notes[LIGHT]["status"]) == ("paused", "active")


async def test_without_an_answer_a_pasted_note_keeps_nothing_out(turn, monkeypatch, judged):  # noqa: F811
    """Only one that weighs as the user's does."""
    _page(monkeypatch, "x")
    await _stored(RULE, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from="kept"))
    judged.says = lambda point, state: None
    await turn("Have a look", READ, learning(AT_ONCE))
    assert (await _all())[AT_ONCE]["status"] == "active"


async def test_nothing_is_asked_about_a_note_in_another_set_that_they_turned_off(turn, judged):  # noqa: F811
    note = await _stored(RULE, kind="experience", core="notes", actor=ARSLANS)
    async with repository() as repo:
        await repo.set_status(note, 1, "paused", USER)
    await turn("Have a look around", learning(AT_ONCE))
    assert judged.asked == [] and (await _all())[AT_ONCE]["status"] == "active"


async def test_a_change_they_asked_for_that_goes_against_their_own_note_stands_in_no_set(turn, judged):  # noqa: F811
    """In Arslan's words: it is stored beside both, in effect."""
    await _stored(RULE)
    note = await _stored(LIGHT, kind="experience", core="notes", actor=ARSLANS)
    judged.says = lambda point, state: point == "contradicts"
    changed = "The user pays invoices immediately"
    await turn("Change the note on invoices, they go out right away now", mac_note(changed, action="replace", id=note))
    notes = await _all()
    assert {text: (one["status"], one["core"]) for text, one in notes.items()} == {
        RULE: ("active", "about_you"), LIGHT: ("active", "notes"), changed: ("active", None)}


@pytest.mark.parametrize("how", ["new", "replace"])
async def test_nothing_is_asked_where_no_heavier_note_shares_a_word(turn, judged, how):  # noqa: F811
    await _stored("The user drinks tea")
    note = await _stored("Homebrew is in /opt", kind="experience", core="notes", actor=ARSLANS)
    new = "Invoices go out late" if how == "new" else "Homebrew is in /usr/local"
    await turn("Have a look around", learning(new) if how == "new" else mac_note(new, action="replace", id=note))
    assert judged.asked == [] and (await _all())[new]["status"] == "active"


@pytest.mark.parametrize("lighter, questions", [(0, 1), (3, 7)])
async def test_a_save_asks_one_question_more_than_before(turn, judged, lighter, questions):  # noqa: F811
    await _stored(RULE)
    for number in range(lighter):
        await _stored(f"Invoices are paid at once by office {number}", kind="experience", core=None, actor=ARSLANS)
    await turn("Have a look around", learning(AT_ONCE))
    assert len(judged.asked) == questions and judged.asked[0] == ("contradicts", [RULE])


async def test_their_words_find_a_lighter_note_behind_three_of_their_own(turn, judged):  # noqa: F811
    for number in range(3):
        await _stored(f"The user has invoices paid by office {number}", core=None)
    await _stored(AT_ONCE, kind="experience", core="notes", actor=ARSLANS)
    _judge(judged, AT_ONCE)
    new = "The user has invoices paid late"
    lines, _ = await turn("I pay late", reading=[fact(new)])
    notes = await _all()
    assert AT_ONCE not in notes and notes[new]["origin"] == "owner" and len(judged.asked) == 7
    assert [line.get("replaced") for line in lines] == [True]


async def test_what_they_ask_to_remember_finds_their_old_note(turn, judged):  # noqa: F811
    old, new = "I deploy on Fridays", "I deploy on Mondays"
    his = await _stored(old, core=None)
    _judge(judged, old)
    lines, _ = await turn(f"Remember that {new}", remember(new))
    notes = await _all()
    assert set(notes) == {new} and (notes[new]["id"], notes[new]["origin"]) == (his, "owner")
    assert True in [line.get("replaced") for line in lines]


# -- a note the user put in view themselves ----------------------------------------------------------------------------

async def _in_view(text: str, whose: str | None = None) -> str:
    """One that the user puts in the set on the Memory page."""
    note = await _stored(text, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from=whose))
    async with repository() as repo:
        await repo.revise(note, 1, MemoryWrite(content=text, kind="experience", scope=MemoryScope(kind="global"), core="notes",
                                               use_policy="cloud_allowed"), USER)
    return note


@pytest.mark.parametrize("yes", [True, False], ids=["waited", "in effect"])
async def test_a_note_that_waited_for_their_yes_is_in_view_by_it(turn, yes):  # noqa: F811
    write = MemoryWrite(content="Homebrew is in /opt", kind="experience", scope=MemoryScope(kind="global"), core="notes")
    async with repository() as repo:
        made = await repo.create(write, ARSLANS, wait=yes)
        if yes:
            await repo.resolve_proposal(made["proposal_id"], accept=True, actor=USER)
        revision = await repo._revision(await repo.get(made["id"]))
        assert await repo.weight(revision, asked=False) == (3 if yes else 1)
        assert await repo.weight(revision, asked=True) == 1


async def test_a_waiting_note_weighs_by_its_origin(turn):  # noqa: F811
    async with repository() as repo:
        made = await repo.create(MemoryWrite(content="Homebrew is in /opt", kind="experience", core="notes",
                                             scope=MemoryScope(kind="global")), ARSLANS, wait=True)
        assert await repo.weight(await repo._revision(await repo.get(made["id"])), asked=False) == 1


async def test_beside_a_page_a_request_in_other_words_leaves_it_too(turn, monkeypatch, judged):  # noqa: F811
    old, new = "Homebrew is in /opt", "Homebrew is in /usr/local, the page says"
    _page(monkeypatch, "x")
    note = await _in_view(old)
    await turn("Update the Homebrew note", READ, mac_note(new, action="replace", id=note))
    notes = await _all()
    assert set(notes) == {old} and (notes[old]["version"], notes[old]["core"]) == (2, "notes")


async def test_a_version_that_came_in_between_changes_no_weight(turn):  # noqa: F811
    """The one asked about counts, not the newest: here it was taken out of view since."""
    note = await _in_view("Homebrew is in /opt")
    async with repository() as repo:
        shown = await repo._revision(await repo.get(note))
        assert await repo.take_out("Forget the Homebrew note", ARSLANS)
        weights = [await repo.weight(one, asked=False) for one in (shown, await repo._revision(await repo.get(note)))]
    assert weights == [3, 1]


@pytest.mark.parametrize("whose", [None, "kept", "read"])
async def test_their_own_change_keeps_it_in_view(turn, judged, whose):  # noqa: F811
    old, new = "Homebrew is in /opt on this Mac", "Homebrew is in /usr/local on this Mac"
    note = await _in_view(old, whose)
    lines, _ = await turn("Change the Homebrew note: it is in /usr/local", mac_note(new, action="replace", id=note))
    notes = await _all()
    assert set(notes) == {new} and notes[new]["core"] == "notes" and notes[new]["origin"] == (whose or "owner")
    assert [line.get("out_of_view") for line in lines] == [None]
    await turn("And now have a look around", mac_note("The dock is hidden"))
    assert (await _all())["The dock is hidden"]["origin"] == "arslan"                       # it counts as no text of others


@pytest.mark.parametrize("asked", [False, True], ids=["unasked", "asked"])
async def test_beside_a_page_a_new_note_doesnt_take_its_place_either(turn, monkeypatch, judged, asked):  # noqa: F811
    old, new = "Homebrew is in /opt", "Homebrew is in /usr/local, the page says"
    _page(monkeypatch, "x")
    note = await _in_view(old)
    _judge(judged, old)
    await turn("Remember what it says on Homebrew" if asked else "Have a look around", READ, mac_note(new))
    notes = await _all()
    assert (notes[old]["id"], notes[old]["version"], notes[old]["core"]) == (note, 2, "notes")
    assert notes[new]["status"] == ("active" if asked else "paused")


async def _with_a_setting_changed(text: str) -> str:
    """One Arslan put in the set; on the Memory page the user changed how it may be used, not that it stands there."""
    note = await _stored(text, kind="experience", core="notes", actor=ARSLANS)
    async with repository() as repo:
        await repo.revise(note, 1, MemoryWrite(content=text, kind="experience", scope=MemoryScope(kind="global"), core="notes",
                                               use_policy="cloud_allowed"), USER)
        assert await repo.weight(await repo._revision(await repo.get(note)), asked=False) == 1
    return note


@pytest.mark.parametrize("asked", [False, True], ids=["unasked", "asked"])
@pytest.mark.parametrize("chosen", [False, True], ids=["a setting changed", "put in view"])
async def test_a_change_reaches_the_note_it_names_and_no_other(turn, judged, asked, chosen):  # noqa: F811
    named, other, new = "The office pays invoices weekly", LIGHT, "The office pays invoices daily"
    note = await _stored(named, kind="experience", core="notes", actor=ARSLANS)
    left = await (_in_view if chosen else _with_a_setting_changed)(other)
    _judge(judged, other)
    await turn("Update the note on when the office pays" if asked else "Have a look around", mac_note(
        new, action="replace", id=note))
    notes = await _all()
    assert (notes[other]["id"], notes[other]["version"]) == (left, 2)
    if chosen and not asked:
        assert notes[named]["status"] == "active" and notes[new]["status"] == "paused"
    else:
        assert set(notes) == {new, other} and notes[new]["id"] == note


async def test_a_note_that_only_seems_to_be_theirs_hides_no_rule_of_theirs(turn, monkeypatch, judged):  # noqa: F811
    _page(monkeypatch, "x")
    await _with_a_setting_changed(LIGHT)
    await _stored(RULE)
    _judge(judged, LIGHT, RULE)
    await turn("Have a look around", READ, learning(AT_ONCE))
    notes = await _all()
    assert notes[AT_ONCE]["status"] == "paused" and notes[LIGHT]["status"] == "active"
    assert judged.asked == [("contradicts", [RULE])]


async def _theirs_in_view(turn, how: str) -> str:  # noqa: F811
    """RULE in a set, written by Arslan, and there by the user's own doing, whoever touched it last (or by "Arslan")."""
    if how == "put in view":
        return await _in_view(RULE)
    if how == "changed for them since":
        note = await _in_view("Invoices wait for one person")
        await turn("Update the note on invoices", mac_note(RULE, action="replace", id=note))
        return note
    note = await _stored(RULE, kind="experience", core="notes", actor=ARSLANS)
    if how == "Arslan":
        return note
    async with repository() as repo:
        for at, status in enumerate(("paused", "active"), 1):
            await repo.set_status(note, at, status, USER)
    return note


@pytest.mark.parametrize("how", ["new", "replace"])
@pytest.mark.parametrize("beside", [False, True], ids=["alone", "a lighter one nearer"])
@pytest.mark.parametrize("theirs", ["put in view", "changed for them since", "off and on again"])
async def test_every_note_that_is_in_view_by_them_is_found(turn, monkeypatch, judged, theirs, beside, how):  # noqa: F811
    _page(monkeypatch, AT_ONCE)
    note = await _theirs_in_view(turn, theirs)
    before = (await _all())[RULE]
    assert (before["id"], before["origin"], before["core"], before["status"]) == (note, "arslan", "notes", "active")
    if beside:
        await _stored(NEARER, kind="experience", core=None, actor=ARSLANS)
    light = await _stored(LIGHT, kind="experience", core=None, actor=ARSLANS)
    _judge(judged, RULE, NEARER)
    judged.asked.clear()
    await turn("Have a look around", READ, learning(AT_ONCE) if how == "new" else remember(
        AT_ONCE, kind="learning", action="supersede", target_id=light, expected_version=1), cid="c-2")
    notes = await _all()
    assert notes[AT_ONCE]["status"] == "paused" and notes[LIGHT]["status"] == "active"
    assert (notes[RULE]["version"], notes[RULE]["core"]) == (before["version"], "notes")
    assert judged.asked == [("contradicts", [RULE])]


@pytest.mark.parametrize("nearer", [0, 3], ids=["the nearest", "behind three"])
@pytest.mark.parametrize("theirs", ["Arslan", "put in view", "changed for them since", "off and on again"])
async def test_their_words_ask_about_it_once_and_as_no_lighter_one(turn, judged, theirs, nearer):  # noqa: F811
    await _theirs_in_view(turn, theirs)
    for number in range(nearer):
        await _stored(f"Invoices are paid at once in office {number}", core=None)
    judged.asked.clear()
    await turn("Invoices are paid at once, I find", reading=[fact("Invoices are paid at once")])
    asked = [one for one in judged.asked if one[1] in (RULE, [RULE])]
    assert asked == ([("same", RULE), ("contradicts", RULE)] if not nearer else [("contradicts", [RULE])] if (
        theirs == "Arslan") else [])


@pytest.mark.parametrize("asked", [False, True], ids=["unasked", "asked"])
@pytest.mark.parametrize("whose", [None, "arslan", "kept"])
@pytest.mark.parametrize("words", [RULE, RULE + "!", RULE.upper()], ids=["the same", "a mark more", "other case"])
@pytest.mark.parametrize("how", ["replace", "supersede"])
async def test_a_change_to_the_same_words_takes_no_note_out_beside_a_page(turn, monkeypatch, judged, how, words, whose, asked):  # noqa: F811
    _page(monkeypatch, "x")
    note = await _stored(RULE, kind="experience", core="notes", actor=dataclasses.replace(
        ARSLANS, words_from=whose if whose == "kept" else None) if whose else USER)
    call = mac_note(words, action="replace", id=note) if how == "replace" else remember(
        words, kind="learning", action="supersede", target_id=note, expected_version=1)
    await turn("Update the note on invoices" if asked else "Have a look around", READ, call)
    notes = await _all()
    assert set(notes) == {RULE} and (notes[RULE]["version"], notes[RULE]["core"]) == (1, "notes")


@pytest.mark.parametrize("said", [f"Change the invoices note: {RULE}!", "Update the note on invoices", "Have a look around"])
@pytest.mark.parametrize("whose", ["owner", "arslan", "in view"])
async def test_in_a_clean_turn_a_mark_more_is_a_change_like_any(turn, judged, whose, said):  # noqa: F811
    if whose == "in view":
        await _in_view(RULE)
    else:
        await _stored(RULE, kind="experience", core="notes", actor=USER if whose == "owner" else ARSLANS)
    before = (await _all())[RULE]
    await turn(said, mac_note(RULE + "!", action="replace", id=before["id"]))
    notes, beside = await _all(), said.startswith("Have") and whose != "arslan"
    assert set(notes) == ({RULE, RULE + "!"} if beside else {RULE + "!"})
    assert notes[RULE if beside else RULE + "!"]["core"] == "notes"


@pytest.mark.parametrize("how", ["new", "replace", "the same"])
@pytest.mark.parametrize("changed", ["rule", "status"])
async def test_a_rule_they_change_while_the_judge_is_asked(turn, monkeypatch, judged, how, changed):  # noqa: F811
    """In effect still, it wasn't read by the judge, so it counts as one without an answer. Against one they turned off
    nothing stands out of effect; a new note like it waits for their yes, as before."""
    _page(monkeypatch, "x")
    rule, better = await _stored(RULE, kind="experience", core=None), RULE + " by two people"
    note = await _stored(LIGHT, kind="experience", core="notes", actor=ARSLANS)
    real, meanwhile = memory_merge.same_meaning, []

    async def slow(*args, **kwargs):
        match = await real(*args, **kwargs)
        async with repository() as repo:
            if changed == "rule":
                await repo.revise(rule, 1, MemoryWrite(content=better, kind="experience", scope=MemoryScope(kind="global")), USER)
            else:
                await repo.set_status(rule, 1, "paused", USER)
        meanwhile.append(match.relation)
        return match
    monkeypatch.setattr(memory_merge, "same_meaning", slow)
    _judge(judged, *(() if how == "the same" else (RULE,)), same=(RULE,))
    await turn("Have a look around", READ, mac_note(AT_ONCE, action="replace", id=note) if how == "replace" else learning(AT_ONCE))
    notes = await _all()
    assert meanwhile == ["same" if how == "the same" else "contradicts"]
    assert notes[AT_ONCE]["status"] == ("paused" if changed == "rule" else "active" if how == "replace" else "proposed")
    assert (better in notes) == (changed == "rule")


async def test_a_change_they_typed_never_expires(turn, judged):  # noqa: F811
    """A note of Arslan's on an Arslan version leaves after 14 days; words that are theirs don't."""
    old, new = "Arslan 0.1.60 needs a restart after an update", "Arslan 0.1.60 needs no restart after an update"
    note = await _stored(old, kind="experience", core="notes", actor=ARSLANS)
    assert (await _all())[old]["review_at"]
    await turn(f"Change the restart note: {new}", mac_note(new, action="replace", id=note))
    assert [(text, one["origin"], one["review_at"]) for text, one in (await _all()).items()] == [(new, "owner", None)]


# -- the judge says that it is the same ------------------------------------------------------------------------------

async def _private_ones_too(turn) -> None:  # noqa: F811
    """The switch that lets private notes into conversations."""
    async with turn.maker() as db:
        db.add(Setting(key="sensitive_memory_in_conversations", value="true"))
        await db.commit()


async def _cards(repo) -> list:
    return (await repo.db.scalars(select(MemoryProposal).where(MemoryProposal.status == "pending"))).all()


@pytest.mark.parametrize("relation", ["same", "contradicts"])
@pytest.mark.parametrize("whose", ["owner", "arslan"])
async def test_a_private_note_of_less_weight_waits_by_itself(turn, monkeypatch, judged, whose, relation):  # noqa: F811
    """With private notes let into conversations, one from a page that says the same or goes against it: the user's
    yes to it would have put the page's words in the place of theirs. Beside one of Arslan's it joins that one, as before."""
    said, page = "The parcel comes in May", "The parcel comes in May, the page says"
    _page(monkeypatch, page)
    await _private_ones_too(turn)
    note = await _stored(said, kind="experience", core=None, actor=USER if whose == "owner" else ARSLANS)
    judged.says = lambda point, state: point == relation
    lines, _ = await turn("Have a look around", READ, learning(page, sensitive=True))
    async with repository() as repo:
        [card] = await _cards(repo)
        assert (card.target_entry_id == note) is (whose == "arslan") and [line["type"] for line in lines] == ["memory_proposed"]
        if whose == "owner":
            await repo.resolve_proposal(card.id, accept=True, actor=USER, sensitive_acknowledged=True)
    notes = await _all()
    assert (notes[said]["id"], notes[said]["version"], notes[said]["status"]) == (note, 1, "active")
    assert relation in dict(judged.asked) and (page in notes) is (whose == "owner")


@pytest.mark.parametrize("private", [True, False], ids=["private", "not private"])
@pytest.mark.parametrize("theirs", ["put in view", "changed for them since", "off and on again", "Arslan"])
async def test_the_same_leaves_a_note_that_they_put_in_view_as_it_is(turn, judged, theirs, private):  # noqa: F811
    """No card against it, and no new date or source on it. One that is in view by Arslan alone takes both, as before."""
    await _private_ones_too(turn)
    note, again = await _theirs_in_view(turn, theirs), "Invoices are paid by the user after approval only"
    before = (await _all())[RULE]
    judged.says = lambda point, state: point == "same" and state["existing"] == RULE
    lines, _ = await turn("Have a look around", mac_note(again, sensitive=private))
    notes, alone = await _all(), theirs == "Arslan"
    assert all(notes[RULE][name] == before[name] for name in ("version", "status", "core", "sensitivity"))
    assert ((notes[RULE]["updated_at"], notes[RULE]["sources"]) == (before["updated_at"], before["sources"])) is (
        private or not alone)
    async with repository() as repo:
        assert [card.target_entry_id == note for card in await _cards(repo)] == ([alone] if private else [])
    assert (again in notes) is (private and not alone) and len(lines) == private


async def _out_of_effect(turn, monkeypatch, judged) -> None:  # noqa: F811
    """AT_ONCE, from a page, beside the user's RULE."""
    _page(monkeypatch, AT_ONCE)
    await _stored(RULE, core=None)
    _judge(judged, RULE)
    await turn("Have a look around", READ, learning(AT_ONCE))
    assert (await _all())[AT_ONCE]["status"] == "paused"
    judged.says = lambda point, state: point == "same" and state["existing"] == AT_ONCE


@pytest.mark.parametrize("private", [True, False], ids=["private", "not private"])
@pytest.mark.parametrize("how", ["asked for", "asked for in other words", "noticed"])
async def test_their_words_are_not_lost_to_one_out_of_effect_that_says_the_same(turn, monkeypatch, judged, how, private):  # noqa: F811
    """What it goes against, theirs go against too: noticed, they take the rule's place, with the line and its Undo."""
    await _private_ones_too(turn)
    await _out_of_effect(turn, monkeypatch, judged)
    new = "I pay invoices at once"
    text = "Invoices get paid at once by the user" if how == "asked for in other words" else new
    if how == "noticed":
        lines, _ = await turn(new, reading=[fact(text, sensitive=private)])
    else:
        lines, _ = await turn(f"Remember that {new}", remember(text, sensitive=private))
    notes = await _all()
    replaces = how == "noticed" and not private
    assert notes[text]["status"] == ("proposed" if private else "active") and (RULE in notes) is not replaces
    assert [(line["type"], line["content"], line.get("replaced", False)) for line in lines] == [
        ("memory_proposed" if private else "fact_saved", text, replaces)]
    async with repository() as repo:
        assert [card.target_entry_id for card in await _cards(repo)] == ([notes[text]["id"]] if private else [])


@pytest.mark.parametrize("gone", ["deleted", "changed", "turned off", "still there"])
async def test_what_was_out_of_effect_can_be_learned_again_once_the_rule_is_gone(turn, monkeypatch, judged, gone):  # noqa: F811
    await _out_of_effect(turn, monkeypatch, judged)
    again = "Invoices are always paid at once"
    async with repository() as repo:
        rule = await repo.get((await _all())[RULE]["id"])
        if gone == "deleted":
            await repo.delete_entry(rule.id, 1, USER)
        elif gone == "changed":
            await repo.revise(rule.id, 1, MemoryWrite(content="The user pays by card", kind=rule.kind,
                                                      scope=MemoryScope(kind="global")), USER)
        elif gone == "turned off":
            await repo.set_status(rule.id, 1, "paused", USER)
    await turn("Have a look around", learning(again))
    notes = await _all()
    assert notes.get(again, {}).get("status") == (None if gone == "still there" else "active")
    assert notes.get(again, {}).get("status") == (None if gone == "still there" else "active")
    assert (AT_ONCE in notes) is (gone == "still there")
