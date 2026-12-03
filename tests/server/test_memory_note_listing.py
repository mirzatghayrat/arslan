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
    """The set's listing, through a replace aimed at no entry (a full set's refusal lists it too, but with memory off a
    full add is held for the user instead, review of #1071)."""
    out = await _write("memory_note", "Prefers tea", ctx=ctx, action="replace", entry={"id": "not-in-the-set"})
    assert out["code"] == "memory_note_not_in_set", out
    return sorted(row["text"] for row in out["entries"]), out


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
    entries, out = await _listed(dataclasses.replace(_ctx(), **ctx))
    assert entries == shown
    memory_off = ctx.get("no_memory") or ctx.get("cloud_memory_default") is False
    # Nothing is said of entries the model isn't shown (#1071 design note, I2): no count of them, and the room the
    # listing names is the shown entries' alone; with memory off, not even that.
    assert "withheld" not in out
    assert out.get("used_chars") == (None if memory_off else sum(len(text) for text in shown))


async def test_the_probe_a_sensitive_waiting_entry_never_reaches_a_cloud_model_with_memory_off(full_set):
    ctx = dataclasses.replace(_ctx(), model_is_local=False, no_memory=True, allow_sensitive=True)
    out = await _write("memory_note", "Prefers tea", ctx=ctx)
    # With memory off the set is not refused for what it holds (a refusal would bound the hidden entries' size), only
    # for an add longer than the whole set (here, the fixture's room of 1), and the answer lists nothing of it.
    assert "Lyon" not in str(out) and "pills" not in str(out)
    assert out["entries"] == [] and "withheld" not in out and "used_chars" not in out
    listed = await _write("memory_note", "Prefers tea", ctx=ctx, action="replace", entry={"id": "not-in-the-set"})
    assert listed["entries"] == [] and "withheld" not in listed and "used_chars" not in listed


# -- round 1 (max review) ------------------------------------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402

from tests.server.test_s64_0_outside_content_gaps import judge  # noqa: E402,F401  (the fixture)
from tests.server.memory_outcome import became, version_of  # noqa: E402,F401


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
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 20))     # "Short answers" + 11 > 20
    out = await _write("memory_note", "Prefers tea", ctx=_ctx())
    assert [row["text"] for row in out["entries"]] == ["Short answers"]
    assert "Initech" not in (block.text or "") and "withheld" not in out and out["used_chars"] == len("Short answers")


async def test_a_full_set_the_model_sees_whole_asks_it_to_make_room_itself(memory, monkeypatch):  # noqa: F811
    await _about_you("Short answers")
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 20))
    out = await _write("memory_note", "Prefers tea", ctx=_ctx())
    assert "withheld" not in out and out["next_action"].startswith("replace or remove")


async def test_a_full_set_says_nothing_of_entries_the_model_cannot_see(full_set):
    """#1071 design note, I2: before, `withheld` counted them and sent the model to ask the user to make room."""
    out = await _write("memory_note", "Prefers tea", ctx=_ctx())         # local: the sensitive one is not shown
    assert "withheld" not in out and "ask the user" not in out["next_action"]
    assert out["used_chars"] == len("Lives near the station") + len("Short answers")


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
    # Not "paused": the user's no is not something to tell the model; it answers as any write is answered (recorded,
    # with a fresh entry's id: #1071 design note, I2), and that entry waits: the user's no binds it (I1).
    assert out["id"] != paused["id"] and (await became(out)) == "proposed" and (await version_of(out)) == 1
    async with repository() as repo:
        assert (await repo.get(out["id"])).status == "proposed"          # the matched entry's no binds it (I1)
    assert "0601020304" not in str(out) and "Exemple" not in str(out)
    assert set(out) == {"ok", "id", "recorded"}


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
    assert await _pending(memory, hidden["id"]) == 0                  # and nothing was proposed against it


async def test_a_proposal_answer_names_its_version(memory):  # noqa: F811
    first = await _write("remember", "Prefers green tea")
    out = await _write("remember", "Prefers coffee", action="supersede",
                       entry={"target_id": first["id"], "expected_version": (await version_of(first))})
    assert (await became(out)) == "proposed" and (await version_of(out)) == (await version_of(first))


async def test_waiting_entries_alone_do_not_send_the_model_to_the_user(memory, monkeypatch):  # noqa: F811
    """A waiting entry takes no room, so a full set the model sees every active entry of asks it to make room."""
    await _about_you("Short answers")
    assert (await _about_you("Lives in Lyon", MemoryActor(origin="host")))["status"] == "proposed"
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 20))
    out = await _write("memory_note", "Prefers tea", ctx=_ctx())
    assert "withheld" not in out and out["next_action"].startswith("replace or remove")



# -- review of #1064, round 1 ---------------------------------------------------------------------------

import hashlib  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

from arslan.companion.memory import normalized_memory  # noqa: E402
from server.db.companion_models import MemoryEntry  # noqa: E402
from server.db.models import MemoryProposal  # noqa: E402

CLOUD_SWITCH_OFF = {"model_is_local": False, "cloud_memory_default": False}
CLOUD_ON = {"model_is_local": False, "cloud_memory_default": True}


def _fields(out):
    return ({k: out.get(k) for k in ("ok", "code", "status", "version", "saved", "requires_confirmation", "note")},
            sorted(out))


async def _pending(db, entry_id):
    async with db() as session:
        return len((await session.scalars(select(MemoryProposal.id).where(
            MemoryProposal.target_entry_id == entry_id, MemoryProposal.status == "pending"))).all())


async def _bump(entry_id):
    """The user pauses it and switches it back on: the same words at version 3."""
    async with repository() as repo:
        entry = await repo.get(entry_id)
        await repo.set_status(entry_id, entry.version, "paused", USER)
        entry = await repo.get(entry_id)
        await repo.set_status(entry_id, entry.version, "active", USER)
        return (await repo.get(entry_id)).version


@pytest.mark.parametrize("stored_status", ["proposed", "expired", "quarantined", "superseded"])
@pytest.mark.parametrize("ctxkw", [CLOUD_OFF, CLOUD_SWITCH_OFF], ids=["memory-off", "cloud-switch-off"])
async def test_a_note_repeating_an_inactive_note_answers_as_a_fresh_one(memory, ctxkw, stored_status):  # noqa: F811
    """F1: `create` sends a repeat of an inactive entry through `revise`, which marks nothing (it answered v2)."""
    async with repository() as repo:
        stored = await repo.create(MemoryWrite(content="Homebrew lives in /opt/homebrew", kind="experience",
                                               core="notes", scope=MemoryScope(kind="global")),
                                   MemoryActor(origin="host"))
    if stored_status != "proposed":
        async with memory() as session:
            await session.execute(update(MemoryEntry).where(MemoryEntry.id == stored["id"]).values(status=stored_status))
            await session.commit()
    ctx = dataclasses.replace(_ctx(), **ctxkw)
    hit = await _write("memory_note", "Homebrew lives in /opt/homebrew", ctx=ctx, entry={"set": "notes"})
    fresh = await _write("memory_note", "Python 3.12 is installed with pyenv", ctx=ctx, entry={"set": "notes"})
    assert _fields(hit) == _fields(fresh)


@pytest.mark.parametrize("present", [True, False], ids=["user-present", "user-not-present"])
async def test_about_you_repeating_a_hidden_preference_at_v3_answers_as_a_fresh_one(memory, present):  # noqa: F811
    """F1: a repeat in another set goes through `revise`; its proposal's target_version exposed v3."""
    stored = await _plain("Prefers aisle seats on long flights", sensitivity="sensitive", sensitive_acknowledged=True,
                          use_policy="local_only")
    await _bump(stored["id"])
    ctx = dataclasses.replace(_ctx(), **CLOUD_OFF)
    hit = await _write("memory_note", "Prefers aisle seats on long flights", ctx=ctx, present=present)
    fresh = await _write("memory_note", "Collects stamps from Portugal", ctx=ctx, present=present)
    assert _fields(hit) == _fields(fresh)


async def test_an_explicit_save_repeating_a_waiting_entry_answers_as_a_fresh_one(memory):  # noqa: F811
    waiting = await _plain("Prefers window seats", MemoryActor(origin="extractor", conversation_id="c-elsewhere"))
    assert waiting["status"] == "proposed"

    def ctx_for(text):
        digest = hashlib.sha256(normalized_memory(text).encode()).hexdigest()
        return dataclasses.replace(_ctx(), **CLOUD_OFF, explicit_save_ref="m-1", explicit_save_digest=digest,
                                   allow_global_save=True)
    hit = await _write("remember", "Prefers window seats", ctx=ctx_for("Prefers window seats"))
    fresh = await _write("remember", "Prefers oat milk", ctx=ctx_for("Prefers oat milk"))
    assert _fields(hit) == _fields(fresh)


@pytest.mark.parametrize("ctxkw", [CLOUD_OFF, CLOUD_ON], ids=["memory-off", "cloud-memory-on"])
async def test_a_supersede_of_a_withheld_id_answers_like_an_unknown_one(memory, ctxkw):  # noqa: F811
    """F2: a hidden id answered by version and got a proposal. The sequential compatibility ids went with 0104 (PR4);
    the entry id of a hidden entry still answers exactly as an unknown one."""
    hidden = await _plain("Takes blood pressure pills", sensitivity="sensitive", sensitive_acknowledged=True,
                          use_policy="local_only")
    ctx = dataclasses.replace(_ctx(), **ctxkw)

    async def supersede(target, expected):
        return await _write("remember", "Takes no pills", ctx=ctx, action="supersede",
                            entry={"target_id": target, "expected_version": expected})
    known, wrong_version = await supersede(hidden["id"], 1), await supersede(hidden["id"], 7)
    unknown = await supersede("00000000-0000-4000-8000-0000000000ff", 1)
    assert known == wrong_version == unknown and await _pending(memory, hidden["id"]) == 0


async def test_a_supersede_of_another_kinds_id_answers_like_an_unknown_one(memory):  # noqa: F811
    """PR4: the supersede takes the entry id the memory block shows. A learning's supersede aimed at a preference's id
    (or the reverse) answers exactly as an unknown id, and nothing is proposed."""
    shown = await _write("remember", "Prefers green tea")

    async def supersede(target, kind):
        return await _write("remember", "Prefers coffee", action="supersede",
                            entry={"kind": kind, "target_id": target, "expected_version": (await version_of(shown))})
    other_kind = await supersede(shown["id"], "learning")
    unknown = await supersede("00000000-0000-4000-8000-0000000000ff", "learning")
    assert other_kind == unknown and other_kind["code"] == "memory_not_found"
    assert await _pending(memory, shown["id"]) == 0
    assert await became(await supersede(shown["id"], "preference")) == "proposed"      # the right kind still works


async def test_a_merge_into_an_unseen_entry_meets_the_full_set_check(memory, judge, monkeypatch):  # noqa: F811
    """F3: with the judge saying "same" as a waiting entry, the merge answered ok where a fresh add was refused."""
    await _about_you("Short answers")
    waiting = await _about_you("Has a sister in Lyon", MemoryActor(origin="host"))
    assert waiting["status"] == "proposed"
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", len("Short answers") + 3))
    judge.answers["memory.same"] = True
    hit = await _write("memory_note", "User's sister lives in Lyon", ctx=_ctx())
    fresh = await _write("memory_note", "Prefers tea at breakfast", ctx=_ctx())
    assert _fields(hit) == _fields(fresh) and hit["code"] == "core_set_full"


async def test_withheld_ids_with_memory_on_answer_like_an_unknown_one(memory):  # noqa: F811
    hidden = await _about_you("Takes blood pressure pills", sensitivity="sensitive", sensitive_acknowledged=True,
                              use_policy="local_only")
    waiting = await _about_you("Has a sister in Lyon", MemoryActor(origin="host"))
    async with repository() as repo:
        other = await repo.create(MemoryWrite(content="Homebrew lives in /opt/homebrew", kind="experience",
                                              core="notes", scope=MemoryScope(kind="global")), USER)
    await _about_you("Short answers", use_policy="cloud_allowed")
    ctx = dataclasses.replace(_ctx(), **CLOUD_ON)
    for action in ("remove", "replace"):
        outs = [await _write("memory_note", "x" if action == "replace" else "", ctx=ctx, action=action,
                             entry={"id": entry_id}) for entry_id in (hidden["id"], waiting["id"], other["id"], "nope")]
        assert all(out == outs[-1] for out in outs)
    assert [await _pending(memory, e["id"]) for e in (hidden, waiting, other)] == [0, 1, 0]


@pytest.mark.parametrize("present", [True, False], ids=["user-present", "user-not-present"])
async def test_with_memory_off_even_a_normal_entry_answers_as_a_fresh_write(memory, present):  # noqa: F811
    """Pins `_shows`' memory-off gate: a normal, cloud-allowed entry at v3 is still not shown with memory off."""
    stored = await _plain("Prefers short answers", use_policy="cloud_allowed")
    await _bump(stored["id"])
    ctx = dataclasses.replace(_ctx(), **CLOUD_OFF)
    hit = await _write("remember", "prefers short answers", ctx=ctx, present=present)
    fresh = await _write("remember", "Collects stamps", ctx=ctx, present=present)
    assert _fields(hit) == _fields(fresh)


async def test_a_merge_into_a_waiting_entry_answers_as_a_fresh_write(memory, judge):  # noqa: F811
    waiting = await _plain("Sister lives in Lyon", MemoryActor(origin="extractor", conversation_id="c-elsewhere"))
    assert waiting["status"] == "proposed"
    judge.answers["memory.same"] = True
    hit = await _write("remember", "User's sister lives in Lyon", ctx=_ctx())
    judge.answers["memory.same"] = False
    fresh = await _write("remember", "Collects stamps", ctx=_ctx())
    assert _fields(hit) == _fields(fresh)


async def test_a_repeat_of_an_expired_entry_answers_as_a_fresh_one(memory, judge):  # noqa: F811
    await _about_you("Old flat at 3 Elm Street", expires_at=datetime.now(UTC) - timedelta(days=1))
    judge.answers["memory.same"] = False
    hit = await _write("memory_note", "Old flat at 3 Elm Street", ctx=_ctx())
    fresh = await _write("memory_note", "Prefers tea", ctx=_ctx())
    assert _fields(hit) == _fields(fresh)
