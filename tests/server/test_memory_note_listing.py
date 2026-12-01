"""v0.1.66 privacy fix A: what a memory_note answer lists of a set follows the memory block's rules.

memory_note answers "the set is full" or "not in the set" with the set's entries, word for word, so the model can
replace or remove one. It listed every active and proposed entry whatever the context: a probe got a sensitive, waiting
entry back in a cloud model's conversation with memory off. Now: only active entries whose sensitivity and use the
context allows (personal_context.shown_to_model), and none where no memory may be shown (may_show_memory).
"""
import dataclasses

import pytest

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.services import memory_tools_v2
from server.services.memory_repository import repository
from tests.server.test_inb2_about_you_direct import _ctx, _write, memory  # noqa: F401  (the fixture)

USER = MemoryActor(origin="user")


@pytest.fixture
async def full_set(memory, monkeypatch):  # noqa: F811
    async def add(text, actor=USER, **fields):
        async with repository() as repo:
            return await repo.create(MemoryWrite(content=text, kind="preference", core="about_you",
                                                 scope=MemoryScope(kind="global"), **fields), actor)
    await add("Short answers", use_policy="cloud_allowed")
    await add("Lives near the station", use_policy="local_only")
    await add("Takes blood pressure pills", sensitivity="sensitive", sensitive_acknowledged=True,
              use_policy="local_only")
    waiting = await add("Has a sister in Lyon", MemoryActor(origin="host"), sensitivity="sensitive")
    assert waiting["status"] == "proposed"
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 1))     # any add is "full"
    return memory


async def _listed(ctx):
    out = await _write("memory_note", "Prefers tea", ctx=ctx)
    assert out["code"] == "core_set_full", out
    return sorted(row["text"] for row in out["entries"]), out.get("withheld")


@pytest.mark.parametrize(("ctx", "shown"), [
    ({}, ["Lives near the station", "Short answers"]),                                   # local model
    ({"allow_sensitive": True}, ["Lives near the station", "Short answers", "Takes blood pressure pills"]),
    ({"model_is_local": False, "cloud_memory_default": True}, ["Short answers"]),        # cloud: cloud_allowed only
    ({"model_is_local": False, "cloud_memory_default": True, "cloud_memory_allowed": True, "allow_sensitive": True},
     ["Short answers"]),
    ({"model_is_local": False, "cloud_memory_default": False}, []),                      # cloud, cloud memory off
    ({"no_memory": True}, []),                                                           # memory off
], ids=["local", "local-sensitive", "cloud", "cloud-sensitive-allowed", "cloud-memory-off", "memory-off"])
async def test_the_listing_shows_only_what_the_memory_block_could(full_set, ctx, shown):
    entries, withheld = await _listed(dataclasses.replace(_ctx(), **ctx))
    assert entries == shown
    memory_off = ctx.get("no_memory") or ctx.get("cloud_memory_default") is False
    # memory off: nothing said of what is stored; else the active entries not shown (the waiting one takes no room)
    assert withheld == (None if memory_off else 3 - len(shown))


async def test_the_probe_a_sensitive_waiting_entry_never_reaches_a_cloud_model_with_memory_off(full_set):
    out = await _write("memory_note", "Prefers tea",
                       ctx=dataclasses.replace(_ctx(), model_is_local=False, no_memory=True, allow_sensitive=True))
    assert "Lyon" not in str(out) and "pills" not in str(out)
    assert out["entries"] == [] and "withheld" not in out and "used_chars" not in out
    assert "ask the user" in out["next_action"]


# -- round 1 (max review) ------------------------------------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402

from tests.server.test_s64_0_outside_content_gaps import judge  # noqa: E402,F401  (the fixture)


async def _about_you(text, actor=USER, **fields):
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=text, kind="preference", core="about_you",
                                             scope=MemoryScope(kind="global"), **fields), actor)


async def test_the_listing_follows_the_memory_blocks_dates_too(memory, monkeypatch):  # noqa: F811
    """The review's probe: expired and review-due entries were listed while the memory block was empty."""
    from server.services import personal_context as pc
    now = datetime.now(UTC)
    await _about_you("Old flat at 3 Elm Street", expires_at=now - timedelta(days=1))
    await _about_you("Due for review: works at Initech", review_at=now - timedelta(days=1))
    await _about_you("Moves to Lisbon next year", valid_from=now + timedelta(days=30))
    await _about_you("Short answers")
    block = await pc.assemble("", context=_ctx())
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 1))
    out = await _write("memory_note", "Prefers tea", ctx=_ctx())
    assert [row["text"] for row in out["entries"]] == ["Short answers"]
    # v0.1.66 duplicates (#1058): an entry past its review date takes no room in the set, so it is not among the
    # withheld either; the expired and the not-yet-valid ones are.
    assert "Initech" not in (block.text or "") and out["withheld"] == 2


async def test_a_full_set_the_model_sees_whole_asks_it_to_make_room_itself(memory, monkeypatch):  # noqa: F811
    await _about_you("Short answers")
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 1))
    out = await _write("memory_note", "Prefers tea", ctx=_ctx())
    assert out["withheld"] == 0 and out["next_action"].startswith("replace or remove")


async def test_a_full_set_with_entries_the_model_cannot_see_asks_the_user(full_set):
    out = await _write("memory_note", "Prefers tea", ctx=_ctx())         # local: the sensitive one is not shown
    assert out["withheld"] > 0 and out["next_action"].startswith("ask the user")


async def _plain(text, actor=USER, **fields):
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=text, kind="preference", scope=MemoryScope(kind="global"),
                                             **fields), actor)


async def test_remember_landing_on_a_paused_entry_does_not_hand_back_its_text(memory, judge):  # noqa: F811
    paused = await _plain("Sister lives in Lyon at 12 rue Exemple, phone 0601020304")
    async with repository() as repo:
        await repo.set_status(paused["id"], paused["version"], "paused", USER)
    judge.answers["memory.same"] = True
    out = await _write("remember", "User's sister lives in Lyon", ctx=_ctx())
    # Not "paused": the user's no is not something to tell the model; it answers as a fresh write here would.
    assert out["id"] == paused["id"] and out["status"] == "active" and out["version"] == 1
    assert "0601020304" not in str(out) and "Exemple" not in str(out)
    assert set(out) <= {"ok", "id", "status", "version", "saved", "requires_confirmation", "proposal_id"}


async def test_remember_landing_on_a_waiting_entry_does_not_hand_back_its_text_or_sources(memory, judge):  # noqa: F811
    waiting = await _plain("Sister lives in Lyon at 12 rue Exemple",
                           MemoryActor(origin="extractor", conversation_id="c-elsewhere"))
    assert waiting["status"] == "proposed"
    judge.answers["memory.same"] = True
    out = await _write("remember", "User's sister lives in Lyon", ctx=_ctx())
    assert "Exemple" not in str(out) and "c-elsewhere" not in str(out) and "sources" not in out


async def test_remember_repeating_a_stored_entry_says_nothing_of_it_with_memory_off(memory):  # noqa: F811
    """The create dedup path answered with the existing entry, active, sensitive, local only: an existence oracle on a
    cloud model with memory off."""
    await _plain("Takes blood pressure pills", sensitivity="sensitive", sensitive_acknowledged=True,
                 use_policy="local_only")
    out = await _write("remember", "takes blood pressure pills",
                       ctx=dataclasses.replace(_ctx(), model_is_local=False, no_memory=True))
    assert not {"sensitivity", "use_policy", "content", "confirmation_kind", "sources", "deduplicated"} & set(out)


# -- review of #1059, round 2 (follow-up PR) -----------------------------------------------------------

CLOUD_OFF = {"model_is_local": False, "no_memory": True}


def _shape(out):
    return {key: out.get(key) for key in ("ok", "status", "version", "saved", "requires_confirmation")}, set(out)


@pytest.mark.parametrize("present", [True, False], ids=["user-present", "user-not-present"])
async def test_repeating_a_stored_entry_answers_as_a_fresh_write_would(memory, present):  # noqa: F811
    """The existence oracle: on cloud with memory off, a repeat answered "active, saved" where a fresh write answered
    "proposed" (the user not present). Now both answer with the write's own decision, field for field."""
    await _plain("Takes blood pressure pills", sensitivity="sensitive", sensitive_acknowledged=True,
                 use_policy="local_only")
    ctx = dataclasses.replace(_ctx(), **CLOUD_OFF)
    hit = await _write("remember", "takes blood pressure pills", ctx=ctx, present=present)
    fresh = await _write("remember", "Collects stamps", ctx=ctx, present=present)
    assert _shape(hit) == _shape(fresh)
    assert "proposal_id" not in hit and "proposal_id" not in fresh


@pytest.mark.parametrize("present", [True, False], ids=["user-present", "user-not-present"])
async def test_a_repeat_through_memory_note_answers_as_a_fresh_note_would(memory, present):  # noqa: F811
    await _about_you("Takes blood pressure pills daily", sensitivity="sensitive", sensitive_acknowledged=True,
                     use_policy="local_only")
    ctx = dataclasses.replace(_ctx(), **CLOUD_OFF)
    hit = await _write("memory_note", "takes blood pressure pills daily", ctx=ctx, present=present)
    fresh = await _write("memory_note", "Collects stamps", ctx=ctx, present=present)
    assert _shape(hit) == _shape(fresh)


@pytest.mark.parametrize("action", ["remove", "replace"])
async def test_a_withheld_id_answers_exactly_like_an_unknown_one(memory, action):  # noqa: F811
    hidden = await _about_you("Takes blood pressure pills daily", sensitivity="sensitive", sensitive_acknowledged=True,
                              use_policy="local_only")
    ctx = dataclasses.replace(_ctx(), **CLOUD_OFF)
    text = "Takes no pills" if action == "replace" else ""
    withheld = await _write("memory_note", text, ctx=ctx, action=action, entry={"id": hidden["id"]})
    unknown = await _write("memory_note", text, ctx=ctx, action=action, entry={"id": "not-in-the-set"})
    assert withheld == unknown and withheld["code"] == "memory_note_not_in_set"
    async with repository() as repo:                                  # and nothing was proposed against it
        assert (await repo.get(hidden["id"])).version == hidden["version"]


async def test_a_proposal_answer_names_its_version(memory):  # noqa: F811
    first = await _write("remember", "Prefers green tea")
    async with repository() as repo:
        legacy = await repo.compatibility_id(await repo.get(first["id"]), "user_facts")
    out = await _write("remember", "Prefers coffee", action="supersede",
                       entry={"target_id": legacy, "expected_version": first["version"]})
    assert out["status"] == "proposed" and out["version"] == first["version"]


async def test_waiting_entries_alone_do_not_send_the_model_to_the_user(memory, monkeypatch):  # noqa: F811
    """A waiting entry takes no room, so a full set the model sees every active entry of asks it to make room."""
    await _about_you("Short answers")
    assert (await _about_you("Lives in Lyon", MemoryActor(origin="host")))["status"] == "proposed"
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 1))
    out = await _write("memory_note", "Prefers tea", ctx=_ctx())
    assert out["withheld"] == 0 and out["next_action"].startswith("replace or remove")
