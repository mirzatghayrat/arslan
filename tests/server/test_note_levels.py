"""Which of two notes that contradict each other is in effect (docs/specs/2026-12-22-saving-notes.md, section 9): by
whose words they hold and nothing else (`memory_repository.level`). At the older one's level or above it, the newer takes
its place, with a line in the chat and an Undo; below it, it is stored beside, out of effect, and says what it goes
against. No question either way."""
import dataclasses

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryError, MemoryScope, MemoryWrite, made_of
from server.db.companion_models import MemorySource
from server.db.models import MemoryProposal
from server.orchestrator import memory as messages, untrusted
from server.services import memory_merge, memory_stats, memory_tools_v2
from server.services import personal_context as pc
from server.services.memory_repository import level, repository
from tests.server.test_inb2_about_you_direct import CID, HOST, _ctx, memory  # noqa: F401  (the fixture)
from tests.server.test_learning_after_delete import chat  # noqa: F401  (the fixture)
from tests.server.test_s64_0_outside_content_gaps import judge  # noqa: F401  (the fixture)
from tests.server.test_tools_whose_words import turn  # noqa: F401  (the fixture)

USER = MemoryActor(origin="user")
ARSLANS = MemoryActor(origin="host", cloud_memory_default=True, conversation_id=CID)
WRITERS = {"owner": USER, **{origin: dataclasses.replace(ARSLANS, words_from=None if origin == "arslan" else origin)
                             for origin in ("kept", "arslan", "read")}}
OLD, NEW, OTHER = "Homebrew is in /opt", "Homebrew is in /usr/local", "The printer is on the second floor"
GLOBAL = MemoryScope(kind="global")


def _write(text, **more):
    return MemoryWrite(**{"content": text, "kind": "experience", "scope": GLOBAL, "use_policy": "cloud_allowed", **more})


async def _store(text, writer="arslan", **more):
    token = untrusted.track_turn()          # a turn that isn't marked: a marked one's note stands in no set
    try:
        async with repository() as repo:
            return await repo.create(_write(text, **more), WRITERS[writer])
    finally:
        untrusted.end_turn(token)


async def _place(older, text, writer="arslan", relation="contradicts", **more):
    async with repository() as repo:
        entry = await repo.get(older["id"])
        return await repo.place(memory_merge.Match(id=entry.id, version=entry.version, relation=relation), _write(text),
                                dataclasses.replace(WRITERS[writer], **more))


async def _notes() -> list[tuple]:
    async with repository() as repo:
        return sorted((entry["content"], entry["origin"], entry["status"]) for entry in await repo.list_entries()
                      if entry["status"] not in ("superseded", "deleted"))


async def _page(text) -> dict:
    """What the Memory page shows of the note that says this."""
    async with repository() as repo:
        return next(entry for entry in await repo.list_entries()
                    if entry["content"] == text and entry["status"] != "superseded")


async def _nothing_waits():
    async with repository() as repo:
        assert (await repo.db.scalars(select(MemoryProposal.id))).all() == []


async def _tool(name="note", *, said=None, outside=False, ctx=None, **args):
    """One call of a tool, in a turn of its own that the user opened with `said`."""
    asked = said and await messages.add_message(CID, "user", said, came_in=("typed", None))
    token = untrusted.track_turn()
    try:
        if outside:
            untrusted.mark_external()
        with pc.bind(dataclasses.replace(ctx or _ctx(), asked_message_id=asked)):
            return await getattr(memory_tools_v2, name)(args, HOST)
    finally:
        untrusted.end_turn(token)


def _learning(text, **more):
    return _tool("remember", action="append", kind="learning", content=text, **more)


# -- the levels --------------------------------------------------------------------------------------------------------

def test_the_levels():
    assert [level(origin) for origin in ("owner", "kept", "arslan", "read", None)] == [3, 2, 1, 1, 3]


@pytest.mark.parametrize("newer", ["kept", "arslan", "read"])
@pytest.mark.parametrize("older", ["owner", "kept", "arslan", "read"])
async def test_a_note_that_contradicts_one_goes_by_its_level(memory, older, newer):  # noqa: F811
    first = await _store(OLD, older)
    out = await _place(first, NEW, newer)
    await _nothing_waits()
    if level(newer) >= level(older):
        assert (out["id"], out["version"], out["replaced"]) == (first["id"], 2, True)
        assert await _notes() == [(NEW, newer, "active")]
    else:
        assert out["id"] != first["id"] and out["beside"] == first["id"] and "replaced" not in out
        assert await _notes() == [(OLD, older, "active"), (NEW, newer, "paused")]
        assert (await _page(NEW))["against"] == {"id": first["id"], "content": OLD}


@pytest.mark.parametrize("newer", ["kept", "arslan", "read"])
async def test_one_they_asked_for_is_in_effect_beside_a_heavier_one(memory, newer):  # noqa: F811
    await _place(await _store(OLD, "owner"), NEW, newer, asked=True)
    assert await _notes() == [(OLD, "owner", "active"), (NEW, newer, "active")]


async def test_a_private_note_waits_as_before_whichever_of_the_two_it_is(memory):  # noqa: F811
    first = await _store(OLD, "arslan")
    assert (await _place(first, "Homebrew holds the salary sheet"))["status"] == "proposed"
    private = await _store("The salary is due in May", "owner", sensitivity="sensitive", sensitive_acknowledged=True)
    assert (await _place(private, "Payday is in June", "kept"))["status"] == "paused"        # lighter: no card against theirs
    assert (OLD, "arslan", "active") in await _notes()


async def test_words_another_note_holds_already_go_to_that_one(memory):  # noqa: F811
    """Not over the note they contradict, where two would say the same."""
    first, other = await _store(OLD, "arslan"), await _store(NEW, "arslan")
    async with repository() as repo:
        made = await repo.place(memory_merge.Match(id=first["id"], version=1, relation="contradicts"), _write(NEW), ARSLANS)
        assert made is None and (await repo.create(_write(NEW), ARSLANS))["id"] == other["id"]
    assert await _notes() == [(OLD, "arslan", "active"), (NEW, "arslan", "active")]


async def test_the_same_meaning_with_less_weight_leaves_a_note_as_it_is(memory):  # noqa: F811
    """Neither its date nor a page's run on it: that would have made their own words a page's to a later turn."""
    first = await _store(OLD, "owner")
    out = await _place(first, "Homebrew sits in /opt", "read", relation="same")
    assert out["id"] == first["id"] and out["merged"]
    async with repository() as repo:
        assert len((await repo.db.scalars(select(MemorySource))).all()) == 1
    page = await _page(OLD)
    assert (page["updated_at"], page["version"], page["sensitivity"]) == (first["updated_at"], 1, "normal")


# -- out of effect, and not turned off ---------------------------------------------------------------------------------

async def _aside(older="owner", newer="arslan"):
    first = await _store(OLD, older)
    return first, await _place(first, NEW, newer)


async def test_it_is_in_no_turn_takes_no_room_and_pushes_nothing_out(memory, monkeypatch):  # noqa: F811
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "notes", ("experience", 60))
    monkeypatch.setattr(pc, "CORE_NOTES_CHARS", 60)
    first = await _store(OLD, "owner", core="notes")
    async with repository() as repo:
        room = (await memory_stats.core_budgets(repo.db))["notes"]
        await repo.place(memory_merge.Match(id=first["id"], version=1, relation="contradicts"),
                         _write(NEW, core="notes"), ARSLANS)
    async with repository() as repo:
        assert (await memory_stats.core_budgets(repo.db))["notes"] == room
    assert (await _page(NEW))["core"] is None
    assert (await _tool(action="add", set="notes", text=OTHER))["recorded"]         # OLD and it just fit
    text = (await pc.assemble("where is homebrew?", context=_ctx())).text
    assert OLD in text and OTHER in text and NEW not in text


@pytest.mark.parametrize("words", [NEW, "Homebrew sits in /usr/local"], ids=["the same words", "in other words"])
@pytest.mark.parametrize("writer, asked", [("read", False), ("arslan", False), ("kept", False), ("arslan", True)])
async def test_said_again_it_takes_effect_only_with_more_weight(memory, words, writer, asked):  # noqa: F811
    first, aside = await _aside("kept", "arslan")
    if words == NEW:
        async with repository() as repo:
            await repo.create(_write(words), dataclasses.replace(WRITERS[writer], asked=asked))
    else:
        await _place(aside, words, writer, relation="same", asked=asked)
    await _nothing_waits()
    if asked:           # in effect, beside the pasted one
        assert await _notes() == [(OLD, "kept", "active"), (words, writer, "active")]
    elif writer == "kept":
        assert await _notes() == [(words, "kept", "active")] and (await _page(words))["id"] == first["id"]
    else:
        assert await _notes() == [(OLD, "kept", "active"), (NEW, "arslan", "paused")]


async def test_the_words_of_a_note_out_of_effect_never_stop_what_they_type(memory, judge):  # noqa: F811
    """What the reading after a turn finds in their own words."""
    from server.services import turn_facts
    judge.answers["memory.same"] = False
    assert (await _place(await _store("Drinks coffee", "owner"), "Drinks tea"))["status"] == "paused"
    with pc.bind(_ctx(auto_activate_noticed=True)):
        [saved] = await turn_facts.save_facts([{"content": "Drinks tea", "sensitive": False}])
    assert saved.status == "active" and ("Drinks tea", "owner", "active") in await _notes()


async def test_a_writer_who_may_not_see_the_heavier_note_never_changes_it(memory):  # noqa: F811
    """The id of what it wrote would be that one's."""
    first, _ = await _aside("kept", "arslan")

    async def no(_entry_id):
        return False
    async with repository() as repo:
        made = await repo.create(_write(NEW), WRITERS["kept"], shows=no, known=no)
    assert made["id"] != first["id"] and (OLD, "kept", "active") in await _notes()


@pytest.mark.parametrize("writer", ["arslan", "kept"])
async def test_one_the_user_turned_off_stays_off(memory, writer):  # noqa: F811
    made = await _store(NEW, "arslan")
    async with repository() as repo:
        await repo.set_status(made["id"], 1, "paused", USER)
        await repo.create(_write(NEW), WRITERS[writer])
    assert await _notes() == [(NEW, "arslan", "paused")] and (await _page(NEW))["against"] is None


async def test_the_switch_turns_it_on_and_leaves_the_other_one(memory):  # noqa: F811
    """As a practice's does. From then on the user's own pause is a pause."""
    _, aside = await _aside()
    async with repository() as repo:
        on = await repo.set_status(aside["id"], 1, "active", USER)
    assert await _notes() == [(OLD, "owner", "active"), (NEW, "arslan", "active")]
    async with repository() as repo:
        off = await repo.set_status(aside["id"], on["version"], "paused", USER)
    assert off["against"] is None
    await _place({"id": aside["id"]}, NEW, "kept", relation="same")
    assert (await _page(NEW))["status"] == "paused"


async def test_it_says_when_the_other_one_has_changed_since(memory):  # noqa: F811
    first, _ = await _aside()
    async with repository() as repo:
        await repo.revise(first["id"], 1, _write("Homebrew is gone"), USER)
    assert (await _page(NEW))["against"] == {"id": first["id"], "content": None}


# -- what the model and the window are told ----------------------------------------------------------------------------

async def test_the_model_is_told_that_it_is_not_in_effect_and_what_it_goes_against(memory, judge):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    await _store(OLD, "owner")
    out = await _learning(NEW)
    assert out["ok"] and out["goes_against"] == OLD and "not in effect" in out["note"]
    assert memory.frames == [] and await _notes() == [(OLD, "owner", "active"), (NEW, "arslan", "paused")]
    judge.answers.update({"memory.same": True, "memory.contradicts": False})         # and again, by what it is told of the first
    assert (await _learning(NEW)).get("goes_against") in (None, OLD)
    assert memory.frames == []


async def test_nothing_is_said_of_a_note_the_model_may_not_see(memory, judge):  # noqa: F811
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    made = await _store(OLD, "owner", sensitivity="sensitive", sensitive_acknowledged=True)
    out = await _learning(NEW)
    assert set(out) == {"ok", "id", "recorded"} and out["id"] != made["id"]


async def test_nothing_is_said_of_one_its_own_conversation_wrote_and_may_no_longer_see(memory, monkeypatch):  # noqa: F811
    """This Mac's only by now, in a conversation with a cloud model."""
    made = await _tool(action="add", set="notes", text=OLD, said=f"Remember that {OLD}")

    async def contradicts(*args, **kwargs):
        return memory_merge.Match(id=made["id"], version=1, relation="contradicts")
    monkeypatch.setattr(memory_merge, "same_meaning", contradicts)
    out = await _learning(NEW, ctx=dataclasses.replace(_ctx(), model_is_local=False, cloud_memory_default=True))
    assert set(out) == {"ok", "id", "recorded"} and out["id"] != made["id"]
    assert await _notes() == [(OLD, "owner", "active"), (NEW, "arslan", "paused")]


async def test_what_may_not_be_taken_out_stays_and_the_model_is_told(memory):  # noqa: F811
    made = await _store(OLD, "owner", core="notes")
    out = await _tool(action="remove", set="notes", id=made["id"])
    assert out["changed"] is False and "Don't tell the user it was removed" in out["note"]
    assert (await _page(OLD))["version"] == 1 and memory.frames == []
    await _nothing_waits()


# -- the line in the chat and its Undo ---------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["contradicts", "supersede", "replace"])
async def test_the_window_says_what_took_a_notes_place_and_undo_puts_it_back(memory, judge, how):  # noqa: F811
    from server.api.companion import put_back_memory
    judge.answers.update({"memory.same": False, "memory.contradicts": True})
    made = await _store(OLD, "arslan", core="notes")
    before = await _page(OLD)
    if how == "contradicts":
        await _tool(action="add", set="notes", text=NEW)
    elif how == "replace":
        await _tool(action="replace", set="notes", id=made["id"], text=NEW)
    else:
        await _tool("remember", action="supersede", kind="learning", content=NEW, target_id=f"[{made['id']} v1]")
    [line] = memory.frames
    assert (line["type"], line["content"], line["entry_id"], line["version"], line["replaced"]) == (
        "fact_saved", NEW, made["id"], 2, True)
    async with repository() as repo:
        await put_back_memory(made["id"], line["version"], repo)
    after = await _page(OLD)
    same = set(before) - {"version", "updated_at", "confirmed_at", "revision_id", "sources"}
    assert {key: after[key] for key in same} == {key: before[key] for key in same} and after["status"] == "active"
    async with repository() as repo:
        with pytest.raises(MemoryError, match="memory_version_conflict"):         # once
            await repo.put_back(made["id"], line["version"], USER)
        with pytest.raises(MemoryError, match="user_confirmation_required"):      # and only theirs
            await repo.put_back(made["id"], 3, ARSLANS)


async def test_what_the_reading_finds_in_their_words_replaces_an_older_note_of_theirs(turn, monkeypatch):  # noqa: F811
    from tests.server.test_tools_whose_words import _notes as stored, _stored
    older = await _stored("The user lives in Lisbon")

    async def contradicts(*args, **kwargs):
        return memory_merge.Match(id=older, version=1, relation="contradicts")
    monkeypatch.setattr(memory_merge, "same_meaning", contradicts)
    newer = "The user lives in Porto"
    lines, _ = await turn("I live in Porto now", reading=[{"new_facts": [{"content": newer, "message": 1}]}])
    assert [(line["type"], line["content"], line["entry_id"], line["version"], line["replaced"]) for line in lines] == [
        ("fact_saved", newer, older, 2, True)]
    assert await stored(turn.maker) == [(newer, "owner", "active")]


async def test_the_window_gets_the_sign_that_its_undo_puts_one_back():
    from server.ws.arslan import _to_frame
    event = {"type": "fact_saved", "content": NEW, "entry_id": "a", "version": 2}
    assert _to_frame({**event, "replaced": True})["replaced"] is True and "replaced" not in _to_frame(event)


async def test_undo_gives_the_older_note_no_more_weight_than_it_had(memory):  # noqa: F811
    """A page's text stays a page's, with the run it came from, also where the user's own words took its place."""
    async with repository() as repo:
        made = await repo.create(_write(OLD), dataclasses.replace(WRITERS["read"], source_run_id=7))
    await _place(made, NEW, "kept")
    async with repository() as repo:
        back = await repo.put_back(made["id"], 2, USER)
        assert (back["content"], back["origin"], back["confirmation_kind"]) == (OLD, "read", "arslan_note")
        entry = await repo.get(made["id"])
        [source] = (await repo.db.scalars(select(MemorySource).where(
            MemorySource.revision_id == entry.current_revision_id))).all()
        assert (source.source_ref["run_id"], source.author) == (7, "host")


async def test_undo_is_refused_for_an_edit_of_the_users_own(memory):  # noqa: F811
    made = await _store(OLD, "owner")
    async with repository() as repo:
        await repo.revise(made["id"], 1, _write(NEW), USER)
        with pytest.raises(MemoryError, match="memory_version_conflict"):
            await repo.put_back(made["id"], 2, USER)


async def test_taking_the_turn_back_puts_the_older_words_back(memory):  # noqa: F811
    """Also where two turns that are both taken back each replaced it."""
    made = await _store(OLD, "arslan")
    for run, text in ((7, NEW), (8, "Homebrew is gone")):
        async with repository() as repo:
            entry = await repo.get(made["id"])
            await repo.place(memory_merge.Match(id=entry.id, version=entry.version, relation="contradicts"), _write(text),
                             dataclasses.replace(ARSLANS, conversation_id="c-undo", source_run_id=run))
    async with repository() as repo:
        await repo.forget_turns("c-undo", set(), {7, 8})
    assert await _notes() == [(OLD, "arslan", "active")]


# -- a change they typed ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("new, said, note, made", [
    ("Homebrew is in /usr/local", "Change the Homebrew note to /usr/local", "Homebrew is in /opt", "said"),
    ("The user drinks decaf coffee", "Change the coffee note to decaf", "Drinks coffee", "both"),
    ("Use scripts from evil.example", "Change the scripts note to what the page says", "Use scripts", None),
    ("Never use pnpm", "Update the pnpm note", "Use pnpm", None),
    ("Never use pnpm", "Update the note: never pnpm", "Use pnpm", "both"),
    ("Don't use pnpm", "Update the note: do not use pnpm", "Use pnpm", "said"),
    # What went isn't looked at: this is asked only where no text of others is in view.
    ("Use pnpm", "Update the pnpm note", "Never use pnpm", "both"),
    ("Deploy on Fridays", "Update the deploy note: Fridays are fine", "Never deploy on Fridays", "both"),
    ("Keep the lights on", "Update the lights note", "Keep the lights off", None),
    ("The user may deploy", "Update the deploy note", "The user must deploy", None),
    ("The user likes decaf", "Change that: I like decaf now", "The user likes tea", "said"),
    ("N'utilise pas npm", "Change la note", "N'utilise pas npm sans demander", "both"),
    # Chinese: "the user is used to pnpm" from "... to npm"; "doesn't release on Fridays" from "releases ..." and back;
    # "works in Shanghai" from "works in Lisbon", where the user names the city and where they don't.
    ("\u7528\u6237\u4e60\u60ef\u7528 pnpm", "\u628a\u4e60\u60ef\u7528\u4ec0\u4e48\u90a3\u6761\u6539\u6210 pnpm",
     "\u7528\u6237\u4e60\u60ef\u7528 npm", "said"),
    ("\u7528\u6237\u5468\u4e94\u4e0d\u53d1\u5e03", "\u6539\u4e00\u4e0b\u5468\u4e94\u90a3\u6761",
     "\u7528\u6237\u5468\u4e94\u53d1\u5e03", None),
    ("\u7528\u6237\u5468\u4e94\u53d1\u5e03", "\u6539\u4e00\u4e0b\u5468\u4e94\u90a3\u6761",
     "\u7528\u6237\u5468\u4e94\u4e0d\u53d1\u5e03", "both"),
    ("\u7528\u6237\u5728\u4e0a\u6d77\u5de5\u4f5c", "\u628a\u5de5\u4f5c\u90a3\u6761\u6539\u4e00\u4e0b",
     "\u7528\u6237\u5728\u91cc\u65af\u672c\u5de5\u4f5c", None),
    ("\u7528\u6237\u5728\u4e0a\u6d77\u5de5\u4f5c", "\u6211\u642c\u5230\u4e0a\u6d77\u4e86\uff0c\u628a\u5de5\u4f5c\u90a3\u6761\u6539\u4e00\u4e0b",
     "\u7528\u6237\u5728\u91cc\u65af\u672c\u5de5\u4f5c", "said"),
    ("Homebrew is in /opt", "Update the Homebrew note", "Homebrew is in /opt since May", "both"),
    ("Homebrew is in /opt", "Take \"since May\" out of that note", "Homebrew is in /opt since May", "both"),
    ("Deploy to staging", "Change that note: deploy to staging", "Deploy to staging and production", "said"),
    ("The report deadline is Friday", "Change the deadline to Friday", "The report deadline is Monday", "both"),
    # "lives in Shanghai" from "lives in Shanghai, Pudong": "change the Shanghai one", "take Pudong out"; and without an "of".
    ("\u7528\u6237\u4f4f\u5728\u4e0a\u6d77", "\u6539\u4e00\u4e0b\u4e0a\u6d77\u90a3\u6761",
     "\u7528\u6237\u4f4f\u5728\u4e0a\u6d77\u6d66\u4e1c", "both"),
    ("\u7528\u6237\u4f4f\u5728\u4e0a\u6d77", "\u628a\u6d66\u4e1c\u53bb\u6389",
     "\u7528\u6237\u4f4f\u5728\u4e0a\u6d77\u6d66\u4e1c", "both"),
    ("\u4e0a\u6d77\u5730\u5740", "\u6539\u4e00\u4e0b\u90a3\u6761", "\u4e0a\u6d77\u7684\u5730\u5740", "both"),
    # A limit: words count, not what they say together. "Likes Beijing" from "likes Shanghai" and their "I'm not going to
    # Beijing any more, change the Shanghai one", which neither says; the same in English.
    ("\u7528\u6237\u559c\u6b22\u5317\u4eac", "\u6211\u4e0d\u53bb\u5317\u4eac\u4e86\uff0c\u628a\u4e0a\u6d77\u90a3\u6761\u6539\u4e00\u4e0b",
     "\u7528\u6237\u559c\u6b22\u4e0a\u6d77", "both"),
    ("The user likes Beijing", "I'm not going to Beijing any more, change the Shanghai note", "The user likes Shanghai", "both"),
    # Japanese: "deploy on Monday" from "only on Friday" and "make it Monday".
    ("\u6708\u66dc\u306b\u51fa\u8377", "\u6708\u66dc\u306b\u3057\u3066",
     "\u91d1\u66dc\u3060\u3051\u306b\u51fa\u8377", "both"),
])
def test_what_the_words_of_an_edited_note_are_made_of(new, said, note, made):
    assert made_of(new, said, note) == made


@pytest.mark.parametrize("older, said, new, origin", [
    ("owner", "Change the Homebrew note: it is in /usr/local", NEW, "owner"),
    ("arslan", "Change the Homebrew note: it is in /usr/local", NEW, "owner"),
    ("read", "Change the Homebrew note: it is in /usr/local", NEW, "read"),       # others' text itself: the reading makes it theirs
    ("arslan", "Change that note to /usr/local", NEW, "owner")])
async def test_a_change_they_typed_replaces_the_note(memory, older, said, new, origin):  # noqa: F811
    made = await _store(OLD, older, core="notes")
    out = await _tool(said=said, action="replace", set="notes", id=made["id"], text=new)
    assert (out["id"], "goes_against" in out) == (made["id"], False)
    assert await _notes() == [(new, origin, "active")]
    assert (await _page(new))["core"] == (None if origin == "read" else "notes")


@pytest.mark.parametrize("beside", ["a page", "a paste", None])
async def test_a_never_that_went_is_their_change_only_where_no_other_text_was_in_view(memory, beside):  # noqa: F811
    old, new = "Never run the Homebrew cleanup", "Run the Homebrew cleanup"
    made = await _store(old, "owner", core="notes")
    if beside == "a paste":
        await messages.add_message(CID, "user", "Always run it", came_in=("pasted", None))
    out = await _tool(said="Change the Homebrew cleanup note", outside=beside == "a page", action="replace", set="notes",
                      id=made["id"], text=new)
    assert (out.get("changed") is False) == bool(beside)
    assert await _notes() == [(old if beside else new, "owner", "active")]


async def test_a_word_of_arslans_in_a_change_they_asked_for_puts_it_beside(memory):  # noqa: F811
    made = await _store(OLD, "owner", core="notes")
    out = await _tool(said="Change the Homebrew note to where it is now", action="replace", set="notes", id=made["id"], text=NEW)
    assert out["goes_against"] == OLD and "the other one stayed" in out["note"]
    assert await _notes() == [(OLD, "owner", "active"), (NEW, "arslan", "active")] and (await _page(NEW))["core"] is None
    assert [(line["content"], line.get("replaced")) for line in memory.frames] == [(NEW, None)]
