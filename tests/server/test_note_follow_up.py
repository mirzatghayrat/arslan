"""Faults that the review of the saving of notes found and left for after it, and what no test had noticed (docs/specs/
2026-12-22-saving-notes.md, section 9)."""
import asyncio
import dataclasses
import json

import pytest
from sqlalchemy import select, update

from arslan.companion.memory import MemoryScope, MemoryWrite
from server.api.companion import put_back_memory
from server.db.models import Judgment, MemoryEntry, Project, Setting
from server.orchestrator import arslan, untrusted
from server.services import judgment, llm_factory, memory_merge
from server.services import personal_context as pc
from server.services.memory_repository import MemoryRepository, repository
from server.services.personal_context import CORE_KIND
from tests.server.test_learning_after_delete import chat  # noqa: F401  (the fixture)
from tests.server.test_note_guards import FRIDAYS, MONDAYS, _contradicts
from tests.server.test_note_replaces import ASKS, NEW, OLD
from tests.server.test_note_requests import ARSLANS, USER, _all, judged  # noqa: F401
from tests.server.test_tools_whose_words import _stored, learning, mac_note, turn  # noqa: F401
from tests.server.test_two_calls import fact


# -- the line's Undo beside an older copy of the same words that is out of effect

async def _beside_one_that_is_off(turn, judged) -> dict:  # noqa: F811
    """Arslan's note is set aside for the user's, theirs is deleted, and then they say the same words: Arslan's is out of
    use ("superseded") and theirs in effect. The line of that."""
    theirs = await _stored(MONDAYS, kind="experience", core=None)
    _contradicts(judged, MONDAYS)
    await turn("Have a look around", learning(FRIDAYS), cid="c-1")
    async with repository() as repo:
        await repo.delete_entry(theirs, 1, USER)
    [line], _ = await turn(f"Remember that {FRIDAYS}", learning(FRIDAYS), cid="c-2")
    return line


async def _becomes(status) -> None:
    """What the older copy is by now."""
    async with repository() as repo:
        await repo.db.execute(update(MemoryEntry).where(MemoryEntry.status == "superseded").values(status=status))


async def _statuses() -> list[str]:
    """Every entry that isn't deleted: here all have the same words."""
    async with repository() as repo:
        return sorted((await repo.db.scalars(select(MemoryEntry.status).where(MemoryEntry.status != "deleted"))).all())


@pytest.mark.parametrize("off", ["superseded", "paused"])
async def test_the_undo_takes_back_its_note_and_leaves_the_one_that_is_off(turn, chat, judged, off):  # noqa: F811
    line = await _beside_one_that_is_off(turn, judged)
    assert await _statuses() == ["active", "superseded"]
    await _becomes(off)
    undone = await chat.client.delete(f"/api/v1/memory/entries/{line['entry_id']}", params={"expected_version": line["version"]})
    assert (undone.status_code, undone.json().get("copies_deleted")) == (200, [])
    assert await _statuses() == [off]


async def test_the_memory_page_still_deletes_only_the_number_it_showed(turn, chat, judged):  # noqa: F811
    """A delete that says one is refused beside a second copy, also one that is off: he was told one goes, and the words
    would stay behind without his knowing."""
    line = await _beside_one_that_is_off(turn, judged)
    at, version = f"/api/v1/memory/entries/{line['entry_id']}", {"expected_version": line["version"]}
    assert (await chat.client.delete(at, params={**version, "expected_copies": 1})).status_code == 409
    both = await chat.client.delete(at, params={**version, "expected_copies": 2})
    assert both.status_code == 200 and len(both.json()["copies_deleted"]) == 1
    async with repository() as repo:
        assert await repo.list_entries() == []


@pytest.mark.parametrize("other", ["active", "proposed", "quarantined"])
async def test_the_undo_is_refused_beside_one_that_is_not_off(turn, chat, judged, other):  # noqa: F811
    line = await _beside_one_that_is_off(turn, judged)
    await _becomes(other)
    undone = await chat.client.delete(f"/api/v1/memory/entries/{line['entry_id']}", params={"expected_version": line["version"]})
    assert undone.status_code == 409 and await _statuses() == sorted(["active", other])


# -- the reading's limit of time (AFTER_TURN_SECONDS) falls between two notes: the first is changed, so its line comes

PARCELS = "The user sends parcels by rail"


@pytest.mark.parametrize("ends_by", ["its limit of time", "an error"])
async def test_what_was_changed_before_the_end_has_its_line(turn, monkeypatch, judged, ends_by):  # noqa: F811
    his, create, timeout, limits = await _stored(OLD), MemoryRepository.create, asyncio.timeout, []

    def limit(seconds):
        limits.append((seconds, timeout(seconds)))
        return limits[-1][1]

    async def slow(self, write, *args, **kw):
        if write.content == PARCELS:
            if ends_by == "an error":
                raise RuntimeError("down")
            for seconds, at in limits:
                if seconds == arslan.AFTER_TURN_SECONDS:
                    at.reschedule(asyncio.get_running_loop().time())   # it runs out here, however long the first note took
            await asyncio.sleep(30)
        return await create(self, write, *args, **kw)
    monkeypatch.setattr(arslan, "AFTER_TURN_SECONDS", 123.5)           # no other limit is that long
    monkeypatch.setattr(asyncio, "timeout", limit)
    monkeypatch.setattr(MemoryRepository, "create", slow)
    lines, _ = await turn("Change the coffee note to decaf. I send parcels by rail", reading=[{"new_facts": [
        {"content": NEW, "sensitive": False, "message": 1, "replaces": his},
        {"content": PARCELS, "sensitive": False, "message": 1}]}])
    assert set(await _all()) == {NEW}
    assert [(line["type"], line["content"], line.get("replaced")) for line in lines] == [("fact_saved", NEW, True)]


# -- one message changes a note and asks to forget another, and the words fit both: a change that waits stored nothing

MAY, JUNE = "The cake order of Acme is due in May", "The cake order of Acme is due in June"
SHOP, FORGET = "The cake order of Acme goes to the blue shop", "Forget the cake order note"


@pytest.mark.parametrize("private", [True, False], ids=["it waits as a card", "it took effect"])
async def test_two_notes_that_the_words_fit(turn, judged, private):  # noqa: F811
    due, _ = await _stored(MAY), await _stored(SHOP)
    lines, _ = await turn(f"The cake order is due in June now. {FORGET}", reading=[{
        "new_facts": [{"content": JUNE, "sensitive": private, "message": 1, "replaces": due}],
        "take_out": [{"message": 1, "words": FORGET}]}])
    assert [line["type"] for line in lines] == ["memory_proposed" if private else "fact_saved"]
    assert {text: note["core"] for text, note in (await _all()).items()} == {
        MAY if private else JUNE: "about_you", SHOP: "about_you"}


# -- a private change of a note that is always in view waits for a yes, and leaves it there

@pytest.mark.parametrize("how", ["named by the reading", "contradicts", "same"])
@pytest.mark.parametrize("core", ["about_you", "notes"])
async def test_a_yes_to_a_private_change_leaves_the_note_in_its_set(turn, judged, core, how):  # noqa: F811
    note = await _stored(MONDAYS, kind=CORE_KIND[core], core=core)
    judged.says = lambda point, state: point == how
    async with repository() as repo:
        repo.db.add(Setting(key="sensitive_memory_in_conversations", value="true"))        # so the judge is asked about it
    [line], _ = await turn(f"Update the note: {FRIDAYS}", reading=[{"new_facts": [
        {"content": FRIDAYS, "sensitive": True, "message": 1, **({"replaces": note} if how.startswith("named") else {})}]}])
    assert (line["type"], {text: one["core"] for text, one in (await _all()).items()}) == ("memory_proposed", {MONDAYS: core})
    async with repository() as repo:
        await repo.resolve_proposal(line["proposal_id"], accept=True, actor=USER, sensitive_acknowledged=True)
    assert {(text, one["id"], one["core"], one["kind"]) for text, one in (await _all()).items()} == {
        (FRIDAYS, note, core, CORE_KIND[core])}


@pytest.mark.parametrize("relation", ["same", "contradicts"])
async def test_a_yes_to_a_pages_private_words_puts_them_in_no_set(turn, relation):  # noqa: F811
    """Against a note of Arslan's that is always in view: only the user's own words keep its place."""
    note = await _stored(MONDAYS, kind="experience", core="notes", actor=ARSLANS)
    write = MemoryWrite(content=FRIDAYS, kind="experience", scope=MemoryScope(kind="global"), sensitivity="sensitive")
    async with repository() as repo:
        card = await repo.place(memory_merge.Match(note, 1, relation), write, dataclasses.replace(ARSLANS, words_from="read"))
        await repo.resolve_proposal(card["proposal_id"], accept=True, actor=USER, sensitive_acknowledged=True)
    assert {(text, one["id"], one["core"]) for text, one in (await _all()).items()} == {(FRIDAYS, note, None)}


# -- the user turned a note off, and Arslan writes the very same words unasked as a note of another kind

async def _yes() -> bool:
    return True


async def _in_effect() -> list[str]:
    async with repository() as repo:
        return [row["core"] or "-" for entry in await repo.list_entries() for row in (entry["active_copies"] or [entry])
                if entry["content"] == MONDAYS and row["status"] == "active"]


@pytest.mark.parametrize("call", [learning, mac_note])
@pytest.mark.parametrize("core", ["about_you", "notes", None])
async def test_the_same_words_as_another_kind_stay_off(turn, judged, core, call):  # noqa: F811
    note = await _stored(MONDAYS, kind=CORE_KIND.get(core, "preference"), core=core)
    async with repository() as repo:
        await repo.set_status(note, 1, "paused", USER)
    await turn("Have a look around", call(MONDAYS), cid="c-9")
    assert await _in_effect() == []


@pytest.mark.parametrize("core", ["about_you", None])
async def test_they_take_no_other_notes_place_either(turn, judged, core):  # noqa: F811
    off = await _stored(MONDAYS, kind="preference", core=core)
    async with repository() as repo:
        await repo.set_status(off, 1, "paused", USER)
    other = await _stored(FRIDAYS, kind="experience", core=None, actor=ARSLANS)
    _contradicts(judged, FRIDAYS)
    await turn("Have a look around", learning(MONDAYS), cid="c-9")
    assert await _in_effect() == [] and (await _all())[FRIDAYS]["id"] == other


@pytest.mark.parametrize("core", ["about_you", "notes", None])
async def test_their_own_request_brings_the_words_back(turn, judged, core):  # noqa: F811
    note = await _stored(MONDAYS, kind=CORE_KIND.get(core, "preference"), core=core)
    async with repository() as repo:
        await repo.set_status(note, 1, "paused", USER)
    await turn(f"Remember that {MONDAYS}", learning(MONDAYS), cid="c-9")
    assert len(await _in_effect()) == 1


@pytest.mark.parametrize("kind", ["experience", "preference"])
async def test_words_that_another_note_says_take_no_notes_place(turn, kind):  # noqa: F811
    """Or two notes in effect would say the same: one of their own kind, or of the kind of the note they contradict."""
    await _stored(FRIDAYS, kind=kind, core=None, actor=USER if kind == "preference" else ARSLANS)
    other = await _stored(MONDAYS, kind="preference", core=None, actor=ARSLANS)
    write = MemoryWrite(content=FRIDAYS, kind="experience", scope=MemoryScope(kind="global"))
    async with repository() as repo:
        await repo.db.execute(update(MemoryEntry).where(MemoryEntry.id == other).values(status="active"))   # one from before
        assert await repo.place(memory_merge.Match(other, 1, "contradicts"), write, ARSLANS) is None
    assert (await _all())[MONDAYS]["id"] == other


async def test_their_own_words_take_anothers_place_all_the_same(turn, judged):  # noqa: F811
    off, other = await _stored(MONDAYS), await _stored(FRIDAYS, kind="experience", core=None)
    async with repository() as repo:
        await repo.set_status(off, 1, "paused", USER)
    _contradicts(judged, FRIDAYS)
    await turn(f"Remember that {MONDAYS}", learning(MONDAYS), cid="c-9")
    async with repository() as repo:
        assert (await repo.present(await repo.get(other)))["content"] == MONDAYS


@pytest.mark.parametrize("scope, status", [("global", "proposed"), ("project", "active")])
async def test_they_stay_off_where_they_were_turned_off(turn, scope, status):  # noqa: F811
    note = await _stored(MONDAYS)
    async with turn.maker() as db:
        db.add(Project(id="p-1", name="A"))
        await db.commit()
    async with repository() as repo:
        await repo.set_status(note, 1, "paused", USER)
        made = await repo.create(MemoryWrite(content=MONDAYS, kind="experience", scope=MemoryScope(
            kind=scope, id="p-1" if scope == "project" else None)), dataclasses.replace(ARSLANS, project_id="p-1"),
            shows=lambda _id: _yes(), known=lambda _id: _yes())
    assert made["status"] == status


async def test_one_that_was_only_out_of_effect_stops_nothing_once_the_heavier_is_gone(turn):  # noqa: F811
    """That was never the user's no."""
    his, other = await _stored(FRIDAYS), await _stored("Invoices are paid at once", kind="experience", core=None, actor=ARSLANS)
    write = MemoryWrite(content=MONDAYS, kind="experience", scope=MemoryScope(kind="global"))
    async with repository() as repo:
        assert (await repo.place(memory_merge.Match(his, 1, "contradicts"), write, ARSLANS))["status"] == "paused"
        await repo.delete_entry(his, 1, USER)
        placed = await repo.place(memory_merge.Match(other, 1, "contradicts"), write, ARSLANS)
    assert (placed["id"], placed["content"]) == (other, MONDAYS)


# -- a reading names the note that new words replace: only where nothing connects the two is the judge asked

MOVED, LIVES = "The user moved to Berlin", "The user lives in Paris"


@pytest.mark.parametrize("says, replaced", [(True, True), (False, False), (None, True)], ids=["yes", "no", "no answer"])
async def test_the_judge_is_asked_about_a_named_note_that_shares_no_word(turn, judged, says, replaced):  # noqa: F811
    his = await _stored(LIVES)
    judged.says = lambda point, state: says
    lines, _ = await turn("I moved to Berlin", reading=[fact(MOVED, replaces=his, message=1, words="I moved to Berlin")])
    assert judged.asked == [("changes", LIVES)]
    assert set(await _all()) == ({MOVED} if replaced else {MOVED, LIVES})
    assert [line.get("replaced") for line in lines] == [True if replaced else None]


async def test_nothing_is_asked_where_their_words_name_it(turn, judged):  # noqa: F811
    his = await _stored(OLD)
    asks = "Change the coffee note to black tea"
    await turn(asks, reading=[fact("The user likes black tea", replaces=his, message=1, words=asks)])
    assert judged.asked == [] and set(await _all()) == {"The user likes black tea"}


async def test_a_wrongly_named_note_stays_and_the_right_one_is_found(turn, judged):  # noqa: F811
    """At most five questions: the named one, the three nearest and the lighter ones left."""
    wrong, right = await _stored(LIVES), await _stored(OLD)
    for more in ("The user drinks tea at noon", "The user drinks juice", "The user drinks water"):
        await _stored(more)
    await _stored("The user drinks coffee at night", kind="experience", core=None, actor=ARSLANS)
    await turn("Decaf from now on", reading=[fact(NEW, replaces=wrong, message=1, words="Decaf from now on")])
    assert [point for point, _ in judged.asked] == ["changes", *["contradicts"] * 4]
    notes = await _all()
    assert (notes[LIVES]["id"], notes[OLD]["id"]) == (wrong, right) and NEW in notes
    async with repository() as repo:
        await repo.delete_entry(notes[NEW]["id"], 1, USER)
    changed = f"{NEW} now"
    _contradicts(judged, OLD)
    await turn("Decaf from now on", cid="c-9", reading=[fact(changed, replaces=wrong, message=1, words="Decaf from now on")])
    notes = await _all()
    assert (notes[LIVES]["id"], notes[changed]["id"]) == (wrong, right)


@pytest.mark.parametrize("his, asks, new, changes", [
    ("The user likes espresso", "Tea from now on", "The user drinks tea from now on", True),
    ("The user lives in Paris", "I play the piano", "The user plays the piano", False)])
async def test_the_judge_is_shown_what_the_user_said(turn, monkeypatch, his, asks, new, changes):  # noqa: F811
    """As a strict judge answers: the two don't contradict each other; whether the words change the note, it can only
    tell from the words."""
    asked = []

    async def ask(point, state, *, ref=None, conversation_id=None):
        asked.append((point, state))
        yes = point == "memory.changes" and changes
        return judgment.Verdict(yes, 0.99 if yes else 0.01, 1, 1)

    async def local(_db):
        return True
    monkeypatch.setattr(judgment, "judge", ask)
    monkeypatch.setattr(llm_factory, "memory_models_are_local", local)
    note = await _stored(his)
    lines, _ = await turn(asks, reading=[fact(new, replaces=note, message=1, words=asks)])
    assert asked[0] == ("memory.changes", {"said": asks, "candidate": new, "existing": his})
    assert set(await _all()) == ({new} if changes else {new, his})
    assert [line.get("replaced") for line in lines] == [True if changes else None]


@pytest.mark.parametrize("cited", ["Tea from now on", "words that aren't in the message"])
async def test_their_words_reach_the_judges_model_and_not_its_record(turn, monkeypatch, cited):  # noqa: F811
    """Where the reading cites none that they typed, the new text stands for them."""
    prompts, new = [], "The user drinks tea from now on"

    class Model:
        model = "stand-in"

        async def chat(self, *, system, user, **_kw):
            prompts.append(json.loads(user.split("Facts (JSON):", 1)[1]))
            return type("Reply", (), {"content": '{"answer": true, "p": 0.99}', "usage": None})()

    async def adapter():
        return Model()

    async def local(_db):
        return True
    monkeypatch.setattr(judgment, "_adapter", adapter)
    monkeypatch.setattr(llm_factory, "memory_models_are_local", local)
    his = await _stored("The user likes espresso")
    await turn("Tea from now on", reading=[fact(new, replaces=his, message=1, words=cited)])
    said = "Tea from now on" if cited == "Tea from now on" else new
    assert prompts == [{"said": said, "candidate": new, "existing": "The user likes espresso"}]
    async with turn.maker() as db:
        row = await db.scalar(select(Judgment).where(Judgment.point == "memory.changes"))
    assert set(row.state) == {"said", "candidate", "existing"} and all(kept.startswith("sha256:") for kept in row.state.values())
    same, changes = judgment.REGISTRY["memory.same"], judgment.REGISTRY["memory.changes"]
    assert (changes.budget, changes.daily_cap) == (same.budget, same.daily_cap)


async def test_a_private_change_is_not_shown_to_the_judge(turn, judged):  # noqa: F811
    """By the reading's mark, where the words themselves don't show it and private notes are for no model."""
    his = await _stored(LIVES)
    lines, _ = await turn("I moved to Berlin", reading=[{"new_facts": [
        {"content": MOVED, "sensitive": True, "replaces": his, "message": 1, "words": "I moved to Berlin"}]}])
    assert judged.asked == [] and [line["type"] for line in lines] == ["memory_proposed"]


@pytest.mark.parametrize("why", ["the day's share is spent", "for this Mac only", "marked sensitive", "changed since",
                                 "their words are private"])
async def test_the_judge_is_not_asked(turn, monkeypatch, judged, why):  # noqa: F811
    async with repository() as repo:
        made = await repo.create(MemoryWrite(content=LIVES, kind="preference", scope=MemoryScope(kind="global"), core="about_you",
                                             use_policy="local_only" if "Mac" in why else "cloud_allowed",
                                             sensitivity="sensitive" if "sensitive" in why else "normal",
                                             sensitive_acknowledged=True), USER)

    async def cloud(_db):
        return False

    async def tokens(_db, _budget):
        return 10 ** 9 if "spent" in why else 0
    monkeypatch.setattr("server.services.llm_factory.memory_models_are_local", cloud)
    monkeypatch.setattr(judgment, "_tokens_today", tokens)
    note = memory_merge.Match(made["id"], 2 if "changed" in why else 1)
    ctx = pc.TaskMemoryContext(task_id="t", run_id="r", model_is_local=False, cloud_memory_default=True)
    said = "My salary comes from Berlin now" if "private" in why else ""
    assert await memory_merge.names_another(MOVED, said, note, ctx=ctx, sensitive=False) is False and judged.asked == []


# -- what no test noticed when it was broken

async def test_a_note_that_was_changed_before_is_replaced_too(turn, judged):  # noqa: F811
    """The reading names it with the version it was shown, whichever that is."""
    his = await _stored("The user drinks tea")
    async with repository() as repo:
        await repo.revise(his, 1, MemoryWrite(content=OLD, kind="preference", core="about_you", use_policy="cloud_allowed",
                                              scope=MemoryScope(kind="global")), USER)
    lines, prompts = await turn(ASKS, reading=[fact(NEW, replaces=his)])
    assert f"[{his} v2] {OLD}" in prompts[0][1]
    assert (await _all())[NEW]["version"] == 3 and [line.get("replaced") for line in lines] == [True]


async def test_of_many_notes_it_is_shown_the_ones_near_to_every_message_it_reads(turn, judged):  # noqa: F811
    """Also near to one that an earlier, failed reading left unread, and not only to the turn's own."""
    his = await _stored(OLD, core=None)
    for number in range(120):
        await _stored(f"Plant {number} in the greenhouse gets {number} drops of water every morning and none in winter", core=None)
    await turn(ASKS, reading=[RuntimeError("down"), RuntimeError("down")])
    _, prompts = await turn("What else is on today?", reading=[fact(NEW, replaces=his)])
    assert OLD in prompts[0][1] and prompts[0][1].count("Plant ") < 120
    assert (await _all())[NEW]["id"] == his


@pytest.mark.parametrize("kind", ["preference", "experience"])
async def test_a_named_note_keeps_its_kind(turn, judged, kind):  # noqa: F811
    his = await _stored(OLD, core=None, kind=kind)
    await turn(ASKS, reading=[fact(NEW, replaces=his)])
    assert [(note["id"], note["kind"]) for note in (await _all()).values()] == [(his, kind)]


async def test_the_very_words_of_their_own_note_make_no_new_version(turn, judged):  # noqa: F811
    text = "Homebrew is in /opt"
    note = await _stored(text, kind="experience", core=None)
    lines, _ = await turn(f"Remember that {text}", learning(text))
    now = (await _all())[text]
    assert (now["id"], now["version"], now["origin"], lines) == (note, 1, "owner", [])


def test_outside_a_turn_others_text_counts_as_in_view():
    assert untrusted.others_in_view() is True


# -- the first words again, after a note with them was turned off and the opposite was said

@pytest.mark.parametrize("whose", [USER, ARSLANS], ids=["their own", "Arslan's"])
@pytest.mark.parametrize("kind", ["experience", "preference"])
async def test_said_again_they_take_the_opposites_place(turn, judged, kind, whose):  # noqa: F811
    """Whichever kind the note they turned off has. That one stays off, also after the Undo."""
    off = await _stored(MONDAYS, kind=kind, core=None)
    async with repository() as repo:
        await repo.set_status(off, 1, "paused", USER)
    other = await _stored(FRIDAYS, kind="experience", core=None, actor=whose)
    _contradicts(judged, FRIDAYS)
    [line], _ = await turn(f"Remember that {MONDAYS}", learning(MONDAYS), cid="c-9")
    async with repository() as repo:
        assert ((await repo.present(await repo.get(other)))["content"], line.get("replaced")) == (MONDAYS, True)
        assert FRIDAYS not in [row["content"] for row in await repo.list_entries()]
        await put_back_memory(other, line["version"], repo)
        assert ((await repo.present(await repo.get(other)))["content"], (await repo.get(off)).status) == (FRIDAYS, "paused")


async def test_said_unasked_by_arslan_they_stay_off(turn, judged):  # noqa: F811
    off = await _stored(MONDAYS, kind="experience", core=None)
    async with repository() as repo:
        await repo.set_status(off, 1, "paused", USER)
    other = await _stored(FRIDAYS, kind="experience", core=None, actor=ARSLANS)
    _contradicts(judged, FRIDAYS)
    await turn("Have a look around", learning(MONDAYS), cid="c-9")
    assert (await _all())[FRIDAYS]["id"] == other


async def test_noticed_in_what_they_say_they_stay_off(turn):  # noqa: F811
    """Only a request takes up again what they turned off. The reading passes such words over by itself; here it doesn't."""
    off, other = await _stored(MONDAYS, core=None), await _stored(FRIDAYS, core=None)
    noticed = dataclasses.replace(USER, origin="extractor", auto_activate_noticed=True, cloud_memory_default=True)
    write = MemoryWrite(content=MONDAYS, kind="preference", scope=MemoryScope(kind="global"))
    async with repository() as repo:
        await repo.set_status(off, 1, "paused", USER)
        assert await repo.place(memory_merge.Match(other, 1, "contradicts"), write, noticed) is None


async def test_said_again_and_again_the_newest_words_hold(turn, judged):  # noqa: F811
    """A note with the first words that gave way for theirs stops them no more than one they turned off."""
    await _stored(MONDAYS, kind="experience", core=None, actor=ARSLANS)
    other = await _stored(FRIDAYS, kind="experience", core=None)
    judged.says = lambda point, state: point == "contradicts" and (
        next((n for n, text in enumerate(state["existing"], 1) if text != state["candidate"]), False)
        if isinstance(state["existing"], list) else state["existing"] != state["candidate"])
    for n, words in enumerate((MONDAYS, FRIDAYS, MONDAYS)):
        [line], _ = await turn(f"Remember that {words}", learning(words), cid=f"c-{n}")
        async with repository() as repo:
            assert ((await repo.present(await repo.get(other)))["content"], line.get("replaced")) == (words, True)
            assert [row["content"] for row in await repo.list_entries() if row["status"] == "active"] == [words]


@pytest.mark.parametrize("again", ["c-1", "c-2"], ids=["the same conversation", "another"])
@pytest.mark.parametrize("call", [learning, mac_note])
async def test_asked_for_again_after_they_turned_it_off_it_is_in_effect(turn, judged, call, again):  # noqa: F811
    [line], _ = await turn(f"Remember that {MONDAYS}", call(MONDAYS), cid="c-1")
    async with repository() as repo:
        await repo.set_status(line["entry_id"], line["version"], "paused", USER)
    lines, _ = await turn(f"Remember that {MONDAYS}", call(MONDAYS), cid=again)
    assert [one["type"] for one in lines] == ["fact_saved"]
    async with repository() as repo:
        assert "active" in [row["status"] for row in await repo.list_entries()]


async def test_asked_for_again_after_it_gave_way_it_is_in_effect(turn, judged):  # noqa: F811
    """Arslan's note with these words went out of use for theirs, in a conversation that still names it, and this time
    nothing says which note they contradict."""
    await turn("Have a look around", learning(MONDAYS), cid="c-1")
    await _stored(FRIDAYS, kind="experience", core=None)
    _contradicts(judged, MONDAYS, FRIDAYS)
    for n, words in enumerate((MONDAYS, FRIDAYS), 2):
        await turn(f"Remember that {words}", learning(words), cid=f"c-{n}")
    judged.says = lambda point, state: False
    lines, _ = await turn(f"Remember that {MONDAYS}", learning(MONDAYS), cid="c-1")
    async with repository() as repo:
        assert {row["content"] for row in await repo.list_entries() if row["status"] == "active"} == {MONDAYS, FRIDAYS}
    assert [line["type"] for line in lines] == ["fact_saved"]


@pytest.mark.parametrize("call", [learning, mac_note])
async def test_said_again_unasked_where_it_was_turned_off_no_card_comes(turn, judged, call):  # noqa: F811
    [line], _ = await turn(f"Remember that {MONDAYS}", call(MONDAYS), cid="c-1")
    async with repository() as repo:
        await repo.set_status(line["entry_id"], line["version"], "paused", USER)
    lines, _ = await turn("Have a look around", call(MONDAYS), cid="c-1")
    assert (lines, await _statuses()) == ([], ["paused"])
