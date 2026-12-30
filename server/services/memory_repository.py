"""One transactional repository for v2 personal memory.

Methods stage changes in the supplied session. API/task boundaries commit once;
they must roll back on errors. No LLM, embedding service, or network is used here.
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import Integer, cast, delete, false, func, or_, select, text, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import aliased

from arslan.companion.content_policy import normalized_memory
from arslan.companion.design import reference_data
from arslan.companion.memory import MemoryActor, MemoryError, MemoryScope, MemoryWrite, asks_for, decide_write, made_of, naive_utc, names, own_words, same_but_punctuation
from server.db import session as db_session
from server.db.models import (
    ArslanMessage, ArslanSummary, ConversationEvent, Judgment, MemoryDeletion, MemoryEntry, MemoryProposal,
    MemoryRevision, MemorySource, MemoryStoreState, MemorySuppression, Project, Run,
)
from server.services import fact_dedup, voice, whose_words


# B7: tools whose answer is other conversations' words (a search snippet, another conversation's brief): no
# receipt can cite them, so a tree that called one loses its summaries when any memory is deleted.
CARRIER_TOOLS = ("conversation_search", "progress_report")
# B7: tools whose answer can hand stored memory to the model, and which write a receipt citing it (recall: the
# memory block's own record; remember and memory_note: personal_context.record_returned). Every other built-in tool
# is declared in tests/server/test_b7_tool_carriers.py as handing over none, so a new tool fails there until it is
# placed in one of the three.
RECEIPTED_TOOLS = ("recall", "remember", "memory_note")
# Duplicates (v0.1.66): an experience note Arslan writes that names an Arslan version ("Arslan 0.1.61", "Arslan
# v0.1.64", "Arslan version 1.0.0") goes stale with the next release, so it leaves the context after
# VERSION_NOTE_REVIEW_DAYS (`review_at`; personal_context skips an entry past it). 14 days: about the gap between recent
# releases. Only "Arslan" followed by a version: another product's "version 0.9.3" is not dated. The user's own words
# (`memory.own_words`) never are.
_NAMES_A_VERSION = re.compile(r"(?i)\barslan\W{0,3}(?:v(?:ersion)?\s*)?\d+\.\d+\.\d+\b")
VERSION_NOTE_REVIEW_DAYS = 14
# How far apart the rule's date and the row written with it may be, when `_dated` asks whether a date is the rule's: they
# are computed in one transaction, which may wait for the database's lock.
_SAME_WRITE = timedelta(minutes=1)
_WAITS_BECAUSE = frozenset({"external_seen", "sensitive"})
# `MemoryRevision.origin` (0113): whose words a note holds. Only the user's are shown to the step that reads what they
# said for new notes (`turn_facts._known`). Two by two: what they asked for is OWNER where the words are theirs and KEPT
# where they are a text they pasted; what Arslan notes unasked is ARSLAN where no text of others was in view and READ
# where one was (`others_in_view`). What they asked for in Arslan's words goes as the second two, a paste alone not
# counted (`whose` compares with it); and their paste is READ with more than that in view, for up to half of the note's
# words may come from there. Whatever asks about one asks about both (OUTSIDE).
OWNER, ARSLAN, KEPT, READ = "owner", "arslan", "kept", "read"
OUTSIDE = (READ, KEPT)
_BY_ITS_WRITER = "by its writer"
# In a revision's `structured_value`, both gone with the next edit. AGAINST: the note stands beside one of more weight that
# it goes against (that one's id, and the digest of its words) and is out of effect for that alone; the user never turned
# it off. BEFORE: the entry's own fields under the words this version replaced, for the user's Undo (`put_back`).
AGAINST, BEFORE = "against", "before"
_FIELDS = ("kind", "confirmation_kind", "sensitivity", "use_policy")
# How many messages that hold others' words are looked through for the text a note came from, the newest first.
_PASTES_READ = 50
# How much of each. Without a bound, "remember this" beside fifty long pastes held the server for seconds. The cost: words
# that stand further back in a paste, or in an older one, count as Arslan's and not as pasted.
_PASTE_CHARS = 24_000
_MESSAGE = (ArslanMessage.content, ArslanMessage.came_in, ArslanMessage.pasted_at, ArslanMessage.source)


def _id() -> str:
    return str(uuid.uuid4())


def _iso(value):
    return value.isoformat() + "Z" if value else None


def _left(entry) -> bool:
    """Whether its review date has passed: no context shows it (`personal_context`)."""
    return entry.review_at is not None and entry.review_at <= datetime.utcnow()


def _kept(entry) -> dict:
    """The entry's own start and expiry, for a write that takes its place: Arslan never sets either, and losing an expiry
    would keep alive what the user wanted gone."""
    return {name: value.replace(tzinfo=UTC) if value else None
            for name, value in (("valid_from", entry.valid_from), ("expires_at", entry.expires_at))}


def _his(content: str, came_in: str | None, pasted_at: str | None, source: str | None) -> str:
    """The user's own part of a stored message (`whose_words`), without the lines that name its files."""
    from server.orchestrator.arslan import typed_text
    return whose_words.part(content, came_in, pasted_at, source)[:len(typed_text(content))]


def tokens(value: str) -> frozenset[str]:
    """The words of a text that say what it is about, and its numbers."""
    from arslan.companion.memory_relevance import terms
    from server.services.memory_merge import _ABOUT_EVERYONE
    return frozenset().union(*(terms(value[at:at + 8000]) for at in range(0, len(value), 8000)),
                             re.findall(r"\d+", value)) - _ABOUT_EVERYONE


def _marked(value: dict, actor: MemoryActor, origin: str | None, *made_of, stays: bool = False) -> dict:
    """A version's `structured_value` with MARKED, for one of this origin, made or changed from those. The turn's mark is
    read here, where the version is written, and only where Arslan wrote it READ: without others' text
    there is nothing to mark it for. The user's own words have none; their yes to Arslan's makes the row theirs, and so
    does a change they typed of one they put in view (`stays`). A marked one stands in no set."""
    from server.orchestrator import untrusted
    from server.services.personal_context import MARKED, written_marked
    if origin == OWNER or actor.origin == "user" or stays:
        return value | ({MARKED: False} if origin == READ else {})
    if READ in (origin, actor.words_from) and untrusted.external_seen() or any(
            written_marked(one.origin, one.structured_value) for one in made_of):
        return {name: held for name, held in value.items() if name != "core"} | {MARKED: True}
    return value | ({MARKED: False} if origin == READ else {})


def level(origin: str | None) -> int:
    """How much a note weighs, by whose words it holds and nothing else. One not known (from before 0113) counts as the
    user's. What a new note contradicts, or an edit changes, goes for it at the same level or below; above it, the new one
    is stored beside, out of effect. With others' text in view or without, a note Arslan wrote weighs the same: it corrects
    its own; the origin says where the note may stand."""
    return {KEPT: 2, ARSLAN: 1, READ: 1}.get(origin, 3)


def _wrote(writer: str | None, own: bool = False, words_from: str | None = None) -> str | None:
    """Whose words a writer's are: the user's own, and what was noticed in them; None when the writer isn't known. `own`:
    the user asked for these very words. `words_from`: `MemoryActor.words_from`."""
    if words_from in OUTSIDE:
        return words_from
    if own or writer in ("user", "extractor"):
        return OWNER
    return ARSLAN if writer in ("host", "worker") else None


def _whose(previous, content: str, by: str | None) -> str | None:
    """Whose the words are after an edit by `by`: one that changes punctuation, case or white space at most brought no
    words."""
    return previous.origin if same_but_punctuation(previous.content or "", content) else by


def _version_date(write: MemoryWrite) -> datetime | None:
    """The review date the rule above gives Arslan's text: none unless it is a note that names an Arslan version."""
    if write.kind != "experience" or not _NAMES_A_VERSION.search(write.content):
        return None
    return datetime.now(UTC) + timedelta(days=VERSION_NOTE_REVIEW_DAYS)


def _structured(write: MemoryWrite) -> dict:
    value = {"topic": write.topic, "style_reference": reference_data(write.style_reference)}
    if write.core:
        value["core"] = write.core
    return value


async def is_active(db=None) -> bool:
    if db is None:
        async with db_session.AsyncSessionLocal() as own:
            return await is_active(own)
    return await db.scalar(select(MemoryStoreState.phase).where(MemoryStoreState.id == 1)) == "active"


_SENSITIVITY = ("normal", "unknown", "sensitive", "secret")
_USE = ("cloud_allowed", "local_only", "never")
# Which copy a Memory-list row shows (`list_entries`): the most exposed one, most live status first.
_LEAD = {status: rank for rank, status in enumerate(("active", "paused", "proposed", "quarantined", "superseded"))}

#: `MemoryRevision.change_reason` of a version that never was in effect.
_OUT_OF_EFFECT = ("proposed", "paused", "status_paused", "status_quarantined", "backup_restore_review_required")


def _stricter(order: tuple[str, ...], kept: str | None, new: str) -> str:
    """The stricter of an entry's value and a new one; a value outside `order` counts as the strictest."""
    rank = {value: i for i, value in enumerate(order)}
    return kept if rank.get(kept, len(order)) > rank.get(new, len(order)) else new


def _is_stricter(one, other) -> bool:
    """Whether an entry, a write or a decision is more restricted than another, in sensitivity or in use."""
    return (_stricter(_SENSITIVITY, one.sensitivity, other.sensitivity) != other.sensitivity
            or _stricter(_USE, one.use_policy, other.use_policy) != other.use_policy)


@asynccontextmanager
async def repository():
    async with db_session.AsyncSessionLocal() as db:
        repo = MemoryRepository(db)
        try:
            yield repo
            await db.commit()
        except OperationalError as exc:
            await db.rollback()
            # Concurrent SQLite read→write upgrades may lose their snapshot even
            # with a busy timeout. Never leak SQL or silently overwrite/retry a CAS.
            if any(code in str(exc.orig).lower() for code in ("locked", "busy")):
                raise MemoryError("memory_version_conflict") from exc
            raise
        except BaseException:
            await db.rollback()
            raise
        if repo.deletions_changed:
            from server.services.memory_deletion_ledger import sync
            await sync(db)


class MemoryRepository:
    def __init__(self, db):
        self.db = db
        self.deletions_changed = False
        #: Each edit that took effect here: (entry id, the version it replaced, the version it made). A task moves its own
        #: registered versions by it once committed (memory_tools_v2._own_edits); a proposal adds nothing.
        self.edits: list[tuple[str, int, int]] = []

    async def state(self) -> MemoryStoreState:
        state = await self.db.get(MemoryStoreState, 1)
        if state is None:
            state = MemoryStoreState(id=1, instance_id=_id(), phase="prepared",
                                     deletion_epoch=0, digest_key=secrets.token_hex(32))
            self.db.add(state)
            await self.db.flush()
        return state

    async def digest(self, content: str) -> str:
        state = await self.state()
        return hmac.new(bytes.fromhex(state.digest_key), normalized_memory(content).encode(),
                        hashlib.sha256).hexdigest()

    async def _sync_index(self, entry_id: str):
        # A schema-only test/prepare database may not have FTS; production activation does.
        exists = await self.db.scalar(text(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_entries_fts'"))
        if not exists:
            return
        await self.db.execute(text("DELETE FROM memory_entries_fts WHERE entry_id=:id"), {"id": entry_id})
        await self.db.execute(text("""
            INSERT INTO memory_entries_fts(entry_id,content)
            SELECT e.id,r.content FROM memory_entries e JOIN memory_revisions r ON r.id=e.current_revision_id
            WHERE e.id=:id AND e.status!='deleted' AND e.sensitivity!='secret' AND r.content IS NOT NULL
        """), {"id": entry_id})

    async def _scope_exists(self, scope: MemoryScope, actor: MemoryActor):
        if scope.kind == "project":
            project = await self.db.get(Project, scope.id)
            if project is None or project.owner_id != actor.owner_id or project.status != "active":
                raise MemoryError("project_not_available")

    async def get(self, entry_id: str, *, owner_id: str = "local") -> MemoryEntry:
        entry = await self.db.get(MemoryEntry, entry_id)
        if entry is None or entry.owner_id != owner_id:
            raise MemoryError("memory_not_found")
        return entry

    async def _source(self, entry, revision_id, actor: MemoryActor, decision=None, merged: dict | None = None):
        ref = {key: value for key, value in {
            "task_id": actor.task_id, "project_id": actor.project_id,
            "expert_id": actor.expert_id, "message_id": actor.source_message_id,
            "run_id": actor.source_run_id, "explicit_save_ref": actor.explicit_save_ref,
            "conversation_id": actor.conversation_id, "tool": actor.tool, "let_in": actor.let_in,
            "call": await self._on_a_call(actor) if merged is None else None,
        }.items() if value is not None}
        if merged is not None:
            ref["merged"] = merged or True                    # MEM1: seen again, and what that changed (history)
        # #475 recheck, J1: the user's own words only when this write is the save the user asked for, word for word
        # (decide_write's explicit_user_request); any other write in that turn stays Arslan's. The decision is
        # passed in because `entry` is stale inside revise.
        source_kind = "manual" if actor.origin == "user" else (
            "user_message" if decision is not None and decision.confirmation_kind == "explicit_user_request"
            else actor.origin)
        self.db.add(MemorySource(
            id=_id(), entry_id=entry.id, revision_id=revision_id, source_kind=source_kind,
            source_ref=ref, author="user" if source_kind in {"manual", "user_message"} else actor.origin,
            observed_at=datetime.utcnow(),
        ))

    async def _on_a_call(self, actor: MemoryActor) -> str | None:
        """When the user said what this write comes from, if that was on a call: the ear may have written down another voice in
        the room. What is noticed goes by the message its words stand in, or its turn's where no place is known; what a tool
        writes, also by a sentence that joined its turn. None for others' words, which have a label of their own."""
        if actor.origin == "user" or actor.words_from in OUTSIDE:
            return None
        message = voice.said_in(actor.let_in[0]) if actor.let_in else voice.said_in(
            actor.source_message_id, None if actor.origin == "extractor" else actor.source_run_id)
        return None if message is None else _iso(await self.db.scalar(
            select(ArslanMessage.timestamp).where(ArslanMessage.id == message)))

    async def _from_a_call(self, sources, revision) -> str | None:
        """When that was, as long as the note still says what was written then: through a pause, the user's yes and an Undo,
        not past a change of its words."""
        for source in sources:
            if said := (source.source_ref or {}).get("call"):
                then = await self.db.get(MemoryRevision, source.revision_id)
                if then is not None and revision is not None and same_but_punctuation(then.content or "", revision.content or ""):
                    return said
        return None

    async def _said_at(self, write: MemoryWrite, actor: MemoryActor) -> datetime | None:
        """When the user said what this write holds, for the two that go by it: what is noticed in the user's words, and
        what the user asks to remember, in the message's own words or in others that name the same thing (what the model
        adds on its own comes from all it read). None for any other write, and when it isn't known."""
        from arslan.companion.memory_relevance import terms
        from server.orchestrator.memory import not_taken_back
        from server.services.memory_history import sent_before_a_delete
        asked = actor.origin == "host" and actor.explicit_save_ref is not None
        if actor.source_message_id is None or not (asked or actor.origin == "extractor"):
            return None
        said = (await self.db.execute(select(ArslanMessage.timestamp, *_MESSAGE).where(
            ArslanMessage.id == actor.source_message_id, not_taken_back(), ~sent_before_a_delete()))).first()
        if said is None or (asked and not terms(write.content) & terms(_his(*said[1:]))):
            return None
        return said.timestamp

    async def _not_suppressed(self, write: MemoryWrite, actor: MemoryActor):
        """Refuses what would bring a deleted memory back. Its text is refused in its scope, and its message and run
        never teach again. What is noticed was said after it, in any conversation (memory_history.teaches). Its
        conversation and task teach nothing said up to it, as the history leaves that out (`suppressed_message` there).
        What the user asks to remember after the delete is saved, that text too."""
        from server.services import memory_history
        digest = await self.digest(write.content)
        if actor.origin != "user":
            await memory_history.hold_deletes(self.db)
        said = await self._said_at(write, actor)
        deleted = select(MemoryDeletion.id).where(
            MemoryDeletion.content_digest == digest,
            MemoryDeletion.scope_kind == write.scope.kind,
            MemoryDeletion.scope_key == (write.scope.id or ""),
        )
        if said is not None and actor.origin == "host":
            deleted = deleted.where(MemoryDeletion.created_at >= said)
        if await self.db.scalar(deleted.limit(1)):
            raise MemoryError("memory_previously_deleted")
        if actor.origin == "extractor" and not await memory_history.teaches(self.db, actor.source_message_id):
            raise MemoryError("memory_source_deleted")
        if actor.origin != "user":
            source_tests, row = [], aliased(MemorySuppression)
            stored = select(cast(row.source_id, Integer)).where(    # by the message's id where the delete kept one
                row.source_kind == "stored_by_a_delete", row.entry_id == MemorySuppression.entry_id).scalar_subquery()
            for kind, value in (("message_id", actor.source_message_id), ("task_id", actor.task_id),
                                ("run_id", actor.source_run_id), ("conversation_id", actor.conversation_id)):
                if value is not None:
                    test = (MemorySuppression.source_kind == kind) & (MemorySuppression.source_id == str(value))
                    if said is not None and kind in ("task_id", "conversation_id"):
                        test &= func.coalesce(stored >= actor.source_message_id, MemorySuppression.cutoff_at >= said)
                    source_tests.append(test)
            if source_tests and await self.db.scalar(select(MemorySuppression.entry_id).where(
                or_(*source_tests)).limit(1)):
                raise MemoryError("memory_source_deleted")
        return digest

    async def already(self, write: MemoryWrite, actor: MemoryActor) -> str | None:
        """CAP8b: "deleted" when the user deleted these words before, "stored" when an entry says them, else None.
        What `create` would find, for a card to say before anything is written."""
        try:
            digest = await self._not_suppressed(write, actor)
        except MemoryError:
            return "deleted"
        same = await self.db.scalar(select(MemoryEntry.id).where(
            MemoryEntry.owner_id == actor.owner_id, MemoryEntry.kind == write.kind,
            MemoryEntry.scope_kind == write.scope.kind, MemoryEntry.scope_id == write.scope.id,
            MemoryEntry.normalized_hash == digest, MemoryEntry.status != "deleted").limit(1))
        return "stored" if same else None

    @staticmethod
    def _dedup_key(write: MemoryWrite, owner_id: str, digest: str) -> str:
        return hashlib.sha256(json.dumps([owner_id, write.kind, write.scope.kind,
                                         write.scope.id, digest]).encode()).hexdigest()

    async def create(self, write: MemoryWrite, actor: MemoryActor, *, shows=None, known=None, also=(),
                     wait: bool = False, against: dict | None = None) -> dict:
        """`shows` marks a write that is not the user's own action in Memory (a model's tool, the after-turn
        extractor): whether its context may show an entry id. `known`: whether its writer already holds that id (the
        model got it in this conversation); `also`: ids the write was matched to otherwise (MEM1's judge), which bind it
        as its same-words entries do. The invariants (#1071 design note):
        I1, it never makes or loosens an entry to be less restricted than an entry it is matched to: in sensitivity
        (`_SENSITIVITY`; secret binds as unknown, the edit paths' spelling), in use (`_USE`), and in status (a match
        that waits, is paused, quarantined or superseded never yields an active entry: INB2's "a waiting one keeps
        waiting", the user's no, a review). I1 wins over I2.
        I2, what its writer is answered (`memory_tools_v2._answer`: that it was recorded, the id, and `waits` from its
        own decision) never depends on an entry its context can't show: it lands on a same-words entry it may see;
        else, unchanged, on the newest hidden one its writer already holds (those match one for one whatever else is
        hidden); else it is a fresh entry, with no `dedup_key` beside a same-words one. A hidden entry's id never
        reaches the writer. `wait` (an entry that would take effect waits for the user, "To sort") and I1's binds set
        only a fresh entry's state. So waits what the user asked to remember in a message sent before a memory was
        deleted: it may be that memory in other words, and nothing in code can tell.
        `against` (AGAINST): stored out of effect beside that note. The same words again, at the level of a copy stored so
        or below, stay out with it while that note stands; above it, or asked for by the user, they go as if that copy
        weren't there."""
        own = await self._own(write, actor)
        if not own and write.review_at is None:
            write = write.model_copy(update={"review_at": _version_date(write)})
        decision = decide_write(write, actor)
        asked = own or decision.confirmation_kind == "explicit_user_request"
        origin = self._origin(own, decision, actor)
        await self._scope_exists(write.scope, actor)
        digest = await self._not_suppressed(write, actor)
        if actor.origin == "host" and actor.explicit_save_ref is not None:
            from server.services.memory_history import teaches
            wait = wait or not await teaches(self.db, actor.source_message_id)
        duplicates = (await self.db.scalars(select(MemoryEntry).where(
            MemoryEntry.owner_id == actor.owner_id, MemoryEntry.kind == write.kind,
            MemoryEntry.scope_kind == write.scope.kind, MemoryEntry.scope_id == write.scope.id,
            MemoryEntry.normalized_hash == digest, MemoryEntry.status != "deleted",
        ).order_by(MemoryEntry.created_at))).all()
        matched = [row for row in [await self.db.get(MemoryEntry, i) for i in also]
                   if row is not None and row.status != "deleted" and row not in duplicates]
        matched += [row for row in await self._turned_off(write, actor, digest) if row not in (*duplicates, *matched)]
        aside, outweighed = {}, []
        if actor.origin != "user" and decision.status == "active":
            aside = {row.id: found for row in [*duplicates, *matched] if (found := await self._aside(row))}
            outweighed = [row for row in [*duplicates, *matched] if row.id in aside and (
                row.status == "superseded" or await self._stands(aside[row.id]) is None
                or await self._outweighs(row, asked or actor.asked, origin))]
        for row in outweighed:
            row.status, row.dedup_key = "superseded", None           # it goes for these words, whatever becomes of them
        await self.db.flush()
        for row in outweighed if against is None else ():
            rival = await self._stands(aside[row.id])
            if rival is not None and (shows is None or await shows(rival.id)) and (placed := await self._over(
                    rival, write, actor, shows=shows, known=known, also=also)) is not None:
                return placed
        duplicates = [row for row in duplicates if row not in outweighed]
        if own:
            await self._asked_again(duplicates, write, actor, decision, shows, wait)
        # #475 review, F3: the same words again are never a way round the user's answer or a wait. A paused entry (the
        # user said no) comes back only with the user's own confirmation, and "about you" taking effect directly (INB2)
        # is for a new entry only: a waiting one keeps waiting for its own proposal.
        user_confirmed = decision.confirmation_kind in ("user_form", "explicit_user_request")

        from server.services.personal_context import written_marked

        async def fate(row) -> str:
            if (row.status == "paused" and not user_confirmed) or (
                    decision.confirmation_kind == "arslan_about_you" and row.status != "active"):
                return "refuses"
            previous = await self.db.get(MemoryRevision, row.current_revision_id)
            # Others' words, or a marked note, go into a set only by the user's own hand, or once they are the user's.
            core_changed = "core" in write.model_fields_set and (previous.structured_value or {}).get("core") != write.core and (
                origin == OWNER or not (previous.origin in OUTSIDE or written_marked(previous.origin, previous.structured_value)))
            return "revives" if (decision.status == "active" and row.status != "active") or core_changed else "same"

        duplicate, beside, use, held = (duplicates[0] if duplicates else None), False, None, False
        if shows is not None:
            visible = [row for row in duplicates if await shows(row.id)]
            if visible:
                duplicate = visible[0]
            else:
                bound = [*duplicates, *matched, *(row for row in outweighed if row not in matched)]
                sensitivity = write.sensitivity
                for row in bound:                                                          # I1
                    sensitivity = _stricter(_SENSITIVITY, {"secret": "unknown"}.get(row.sensitivity, row.sensitivity),
                                            sensitivity)
                    use = _stricter(_USE, row.use_policy, use or row.use_policy)
                    if row.id in aside:
                        against = against or (None if row in outweighed else aside[row.id])
                    else:
                        held = held or row.status in ("proposed", "paused", "quarantined", "superseded")
                if sensitivity != write.sensitivity:
                    write = MemoryWrite.model_validate({**write.model_dump(exclude_unset=True), "sensitivity": sensitivity})
                held_decision = decide_write(write, actor)
                if held_decision.confirmation_kind in ("user_form", "explicit_user_request"):
                    held = False                     # the user's own yes to these words (as #475's F3 allows)
                # The newest the writer already holds takes it, unchanged: those match one for one whatever is hidden,
                # so the landing never depends on it (I2), and nothing hidden is revived or restricted further.
                duplicate = None
                for row in reversed(duplicates):
                    # What the user asks for never lands on one that left (`_asked_again`), was folded into another, or
                    # that they turned off.
                    if known is not None and await known(row.id) and not (own and (_left(row) or row.status in (
                            "paused", "superseded"))):
                        duplicate = row
                        break
                beside, decision = bool(duplicates), held_decision
                if duplicate is not None:
                    return await self._as_said(duplicate, asked, write, actor, shows)
        if duplicate is not None:
            if write.style_reference:
                previous = await self.db.get(MemoryRevision, duplicate.current_revision_id)
                if (previous.structured_value or {}).get("style_reference") != reference_data(write.style_reference):
                    raise MemoryError("style_reference_conflict")
            if await fate(duplicate) == "revives":
                return await self.revise(duplicate.id, duplicate.version, write, actor, shows=shows,
                                         replaces=actor.origin != "user" and duplicate.status == "active",
                                         **({"origin": OWNER} if origin == OWNER else {}))
            asked = asked or origin == OWNER and duplicate.status == "active"      # noticed in what they typed: theirs too
            return await self._as_said(duplicate, asked, write, actor, shows)
        if against is not None and decision.status == "active":
            write = write.model_copy(update={"core": None})          # out of every turn's view, also once switched on
        elif (wait or held) and decision.status == "active":
            decision = dataclasses.replace(decision, status="proposed", confirmation_kind=None,
                                           reason="confirmation_required")
        if use is not None:
            decision = dataclasses.replace(decision, use_policy=_stricter(_USE, use, decision.use_policy))
        status = "paused" if against is not None and decision.status == "active" else decision.status
        if write.topic and status == "active":
            # Same-scope conflicts never silently replace an existing confirmed rule.
            candidates = (await self.db.execute(select(MemoryEntry, MemoryRevision).join(
                MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id,
            ).where(MemoryEntry.owner_id == actor.owner_id, MemoryEntry.scope_kind == write.scope.kind,
                    MemoryEntry.scope_id == write.scope.id, MemoryEntry.status == "active"))).all()
            if any((revision.structured_value or {}).get("topic") == write.topic for _, revision in candidates):
                status = "proposed"
        entry_id, revision_id = _id(), _id()
        now = datetime.utcnow()
        entry = MemoryEntry(
            id=entry_id, owner_id=actor.owner_id, kind=write.kind,
            scope_kind=write.scope.kind, scope_id=write.scope.id, status=status,
            current_revision_id=revision_id, version=1, normalized_hash=digest,
            dedup_key=None if beside else self._dedup_key(write, actor.owner_id, digest),
            sensitivity=decision.sensitivity, use_policy=decision.use_policy,
            confirmation_kind=decision.confirmation_kind if status != "proposed" else None,
            confirmed_at=now if status != "proposed" else None,
            valid_from=naive_utc(write.valid_from), review_at=naive_utc(write.review_at),
            expires_at=naive_utc(write.expires_at), created_at=now, updated_at=now,
        )
        self.db.add(entry)
        await self.db.flush()
        self.db.add(MemoryRevision(
            id=revision_id, entry_id=entry_id, version=1, content=write.content.strip(),
            structured_value=_marked(_structured(write), actor, origin, *[await self._revision(row) for row in outweighed]) | (
                {AGAINST: against} if status == "paused" else {}),
            previous_version=None, change_reason="created" if status == "active" else status, origin=origin,
        ))
        await self.db.flush()
        await self._source(entry, revision_id, actor, decision)
        proposal_id, reason = None, None
        if status == "proposed":
            # INB2: why it waits (decision.reason; a topic clash with a confirmed rule is still "confirmation_required").
            reason = decision.reason if decision.status == "proposed" and decision.reason else "confirmation_required"
            proposal_id = await self._proposal(entry, actor, candidate=None, reason=reason)
        await self.db.flush()
        await self._sync_index(entry.id)
        return await self.present(entry, **({"proposal_id": proposal_id, "reason": reason} if proposal_id else {}))

    async def _as_said(self, entry, asked: bool, write: MemoryWrite, actor: MemoryActor, shows) -> dict:
        """The user typed or asked for the very words this entry already has: they are theirs from now on, whoever
        wrote them first (`MemoryRevision.origin`). In effect, that is a new version with their message as its source,
        which an Undo takes back. One that waits, or is private, has no version to make without a card, and one from before
        0113 counts as theirs already: whose it is changes on it."""
        if asked:
            lighter = level((await self._revision(entry)).origin) < level(OWNER)
            if lighter and entry.status == "active" and entry.sensitivity == "normal":
                return await self.revise(entry.id, entry.version, write, actor, shows=shows,
                                         replaces=actor.origin != "user", origin=OWNER)
            await self.db.execute(update(MemoryRevision).where(MemoryRevision.id == entry.current_revision_id)
                                  .values(origin=OWNER))
        return await self.present(entry, deduplicated=True)

    @staticmethod
    def _origin(own: bool, decision, actor: MemoryActor) -> str | None:
        """Whose words a write holds (`MemoryRevision.origin`)."""
        return OWNER if own or decision.confirmation_kind == "explicit_user_request" else _wrote(
            actor.origin, words_from=actor.words_from)

    async def _revision(self, entry) -> MemoryRevision:
        return await self.db.get(MemoryRevision, entry.current_revision_id)

    async def _aside(self, row) -> dict | None:
        """AGAINST, for a note that is out of effect for that alone, or was and gave way since."""
        return ((await self._revision(row)).structured_value or {}).get(AGAINST) if row.status in (
            "paused", "superseded") else None

    async def _turned_off(self, write: MemoryWrite, actor: MemoryActor, digest: str) -> list[MemoryEntry]:
        """The notes with these words that the user turned off, of any kind: no note Arslan writes brings them back. Only
        an edit of its own to these very words does, with its line and Undo (`revise`)."""
        return [row for row in await self.db.scalars(select(MemoryEntry).where(
            MemoryEntry.owner_id == actor.owner_id, MemoryEntry.status == "paused", MemoryEntry.normalized_hash == digest,
            MemoryEntry.scope_kind == write.scope.kind, MemoryEntry.scope_id == write.scope.id))
            if await self._aside(row) is None]

    async def _stands(self, against: dict) -> MemoryEntry | None:
        """The note another is stored beside, while it is in effect and still says what it said."""
        rival = await self.db.get(MemoryEntry, against["id"])
        return rival if rival is not None and rival.status == "active" and rival.normalized_hash == against["words"] else None

    async def _outweighs(self, row, asked: bool, origin: str | None) -> bool:
        return asked or level(origin) > level((await self._revision(row)).origin)

    async def _own(self, write: MemoryWrite, actor: MemoryActor) -> bool:
        """Whether these are the user's words: written in the app, or asked for (`memory.own_words`) in the user's own
        part of what they sent for this turn."""
        if actor.origin != "host":
            return actor.origin == "user" and not actor.words_from
        return any(own_words(write.content, message) for message in await self._asked_with(actor))

    async def _asked_with(self, actor: MemoryActor) -> list[str]:
        """The user's own part of the message the turn answers, and of those sent while it ran. A turn nobody typed (a
        schedule, a job, a background command's end) has none; nor has a sub-session's brief or a side chat's reply
        brought back, by their source."""
        typed = [column == value for column, value in ((ArslanMessage.id, actor.asked_message_id),
                                                       (ArslanMessage.run_id, actor.source_run_id)) if value is not None]
        from server.orchestrator.memory import not_taken_back
        return [_his(*row) for row in await self.db.execute(select(*_MESSAGE).where(
            ArslanMessage.conversation_id == actor.conversation_id, ArslanMessage.role == "user", not_taken_back(),
            or_(ArslanMessage.source.is_(None), ArslanMessage.source == "phone"), or_(false(), *typed)))]

    async def his_edit(self, content: str, actor: MemoryActor, note: MemoryRevision) -> str | None:
        """Whose the words of a note are after a change they asked for in words they typed, when none came from elsewhere
        (`memory.made_of`): theirs; over a pasted or a page's text only when they typed all of them, else it stays that
        one's. None: some came from elsewhere."""
        made = made_of(content, "\n".join(await self._asked_with(actor)), note.content or "")
        return made and (note.origin if made == "both" and note.origin in OUTSIDE else OWNER)

    async def only_remembers(self, content: str, note: str, actor: MemoryActor) -> bool:
        """Whether the user asks to remember this, and for no change of that note."""
        said = await self._asked_with(actor)
        return any(asks_for(content, message) for message in said) and not any(
            asks_for(f"{note}\n{content}", message, change=True) for message in said)

    async def whose(self, content: str, actor: MemoryActor, edits: str | None = None) -> str | None:
        """What a tool's note is, by what the user's own words ask for in this turn: OWNER, their very words; KEPT, a text
        they pasted somewhere in the conversation (most of what the note says beyond their request stands there); ARSLAN,
        something else they asked for, in Arslan's words. None: they asked for nothing like it. `edits`: the words of the
        note this changes, or takes out when `content` is empty; a request to remember asks for neither."""
        said = await self._asked_with(actor)
        if any(own_words(content, message) for message in said):
            return OWNER
        if not any(asks_for(content, message) if edits is None else asks_for(
                f"{edits}\n{content}", message, change=True) for message in said):
            return None
        new = tokens(content) - tokens("\n".join(said))
        pasted = (await self.db.execute(select(*_MESSAGE).where(
            ArslanMessage.conversation_id == actor.conversation_id, self._others()).order_by(
            ArslanMessage.id.desc()).limit(_PASTES_READ))).all()
        return KEPT if new and any(2 * len(new & tokens(whose_words.part(*row, his=False)[:_PASTE_CHARS])) >= len(new)
                                   for row in pasted) else ARSLAN

    @staticmethod
    def _others():
        """The messages in the user's role that hold a text not known to be theirs (`whose_words.spans`). Not what a call
        misheard and they took back: that says nothing of what else was in view."""
        from server.orchestrator.memory import not_taken_back
        return (ArslanMessage.role == "user") & not_taken_back() & func.coalesce(ArslanMessage.came_in, "").not_in(whose_words.HIS) & ~(
            ArslanMessage.came_in.is_(None) & (func.coalesce(ArslanMessage.source, "") == "phone"))

    async def holds_others_words(self, conversation_id: str | None) -> bool:
        """Whether the conversation holds a text the user pasted, or one that isn't known to be theirs."""
        return await self.db.scalar(select(ArslanMessage.id).where(
            ArslanMessage.conversation_id == conversation_id, self._others()).limit(1)) is not None

    async def others_in_view(self, conversation_id: str | None, *, now: bool, run: int | None = None,
                             pastes: bool = True) -> bool:
        """The one question about whose words a note may hold: whether the turn took in a text that is neither the user's
        typed words nor Arslan's own (`now`, `untrusted.others_in_view`), or the conversation did before: another run than
        this one, a posted job result, or (`pastes`) a text they pasted. With no conversation to ask about, yes."""
        from server.services.side_chats import took_in_others
        from server.services.skill_forge import conversation_read_outside
        return now or not conversation_id or await took_in_others(self.db, conversation_id, but=run) or (
            await conversation_read_outside(conversation_id)) or pastes and await self.holds_others_words(conversation_id)

    async def _asked_again(self, rows, write: MemoryWrite, actor: MemoryActor, decision, shows, wait: bool) -> None:
        """The user asks for words Arslan has noted before: that note's review date goes, so one that had left comes
        back. Not a date the user set that is still ahead, not beside a copy the user turned off or a stricter one, and
        not when what is saved now is itself stricter (`create`, I1). When the save waits, only a waiting note's: the
        user's yes brings back one that left (`resolve_proposal`)."""
        for row in rows:
            if row.review_at is None or _is_stricter(decision, row) or any(
                    other.status in ("paused", "quarantined") or _is_stricter(other, row) for other in rows) or (
                    not _left(row) and await self._users_date(row)):
                continue
            if row.status == "active" and (wait or decision.status != "active"):
                continue
            date, row.review_at = row.review_at, None
            await self.db.flush()
            if row.status == "active" and shows is not None and not await shows(row.id):
                row.review_at = date
                await self.db.flush()

    async def _proposal(self, entry, actor, candidate, reason: str = "confirmation_required",
                        waits_because: str | None = None, own: bool = False):
        proposal = MemoryProposal(
            kind="memory_v2", table_name="memory_entries", old_id=None, new_id=None,
            target_entry_id=entry.id, target_version=entry.version, candidate=candidate,
            reason=reason, status="pending",
            provenance={"source_kind": actor.origin, "task_id": actor.task_id,
                        **({"waits_because": waits_because} if waits_because else {}),
                        **({"own_words": True} if own else {}),                     # for `_dated` at the user's yes
                        **({"words_from": actor.words_from} if actor.words_from else {})},      # and whose words it is then
            conversation_id=actor.task_id,
        )
        self.db.add(proposal)
        await self.db.flush()
        return proposal.id

    async def _users_date(self, entry) -> bool:
        """Whether the user set the entry's review date. It is the rule's when it is VERSION_NOTE_REVIEW_DAYS after
        Arslan wrote a version of the entry or a proposal for it, or after the user's yes to one (`resolve_proposal`
        dates it again). The store keeps no mark of who set it, and the author of the current version doesn't tell: the
        user's yes, and an edit on the Memory page, carry the rule's date over."""
        if entry.review_at is None:
            return False
        ruled = entry.review_at - timedelta(days=VERSION_NOTE_REVIEW_DAYS)
        window = (ruled, ruled + _SAME_WRITE)
        return not (await self.db.scalar(select(MemoryRevision.id).join(
            MemorySource, MemorySource.revision_id == MemoryRevision.id).where(
            MemoryRevision.entry_id == entry.id, MemorySource.source_kind != "manual",
            MemoryRevision.created_at.between(*window)).limit(1)) or await self.db.scalar(
            select(MemoryProposal.id).where(
                MemoryProposal.target_entry_id == entry.id, or_(
                    MemoryProposal.created_at.between(*window),
                    (MemoryProposal.status == "accepted") & MemoryProposal.resolved_at.between(*window)),
                func.json_extract(MemoryProposal.provenance, "$.source_kind") != "user").limit(1)))

    async def _dated(self, entry, write: MemoryWrite, origin: str, own: bool) -> MemoryWrite:
        """Arslan's new words for an entry, with the dates they get, whatever the write carries: the entry's own
        start and expiry (`_kept`), and a review date. One the user set is kept (`_users_date`), any other follows the
        rule a new entry's does: none for the user's words (`own`), else `_version_date`. An entry without one whose words stay
        (taken out of the set) gets none: they may be the user's. The user's own write (`origin`) is unchanged."""
        if origin == "user":
            return write
        kept = _kept(entry)
        if await self._users_date(entry) and not (own and _left(entry)):
            return write.model_copy(update={**kept, "review_at": entry.review_at.replace(tzinfo=UTC)})
        undated = own or entry.review_at is None and await self.digest(write.content) == entry.normalized_hash
        return write.model_copy(update={**kept, "review_at": None if undated else _version_date(write)})

    async def place(self, match, write: MemoryWrite, actor: MemoryActor, *, wait: bool = False, **seen) -> dict | None:
        """Where a write memory_merge matched goes (None: store it as a new entry). Arslan's write that says the same
        merges (MEM1, `merge_into`): that takes no note's place, for the one stored may say more. The user's own words never
        merge into a note of less weight: the very same make it theirs, others are stored beside it (None). One that
        contradicts goes by its weight (`_over`). The user's own, from the Memory page's form, waits as a proposal
        against the older entry (`propose_over`, v0.1.66 duplicates). `seen`: `create`'s `shows` and `known`; `wait`: the
        set has no room for one more. The answer names the note it stands against in `beside`."""
        if actor.origin == "user":
            return await self.propose_over(match.id, match.version, write, actor,
                                           reason="same_as_existing" if match.relation == "same" else "contradicts")
        entry = await self.db.get(MemoryEntry, match.id)
        if (entry is not None and entry.version != match.version and entry.status == "active" and not actor.asked
                and await self.outweighs(entry, write, actor)):
            return await self._over(entry, write, actor, **seen)            # changed since the judge read it: no answer
        if match.relation == "same":
            decision = decide_write(write, actor)
            if (entry is not None and entry.version == match.version and entry.status == decision.status == "active"
                    and self._origin(await self._own(write, actor), decision, actor) == OWNER
                    and level((await self._revision(entry)).origin) < level(OWNER)):
                return await self._over(entry, write, actor, **seen) if (
                    await self.digest(write.content) == entry.normalized_hash) else None
            merged = await self.merge_into(match.id, match.version, write, actor)
            return merged if merged is not None or entry is None or not await self._aside(entry) else (
                await self.create(write, actor, also=(match.id,), wait=wait, **seen))
        if entry is None or entry.version != match.version:
            return None
        placed = await self._over(entry, write, actor, **seen)
        if placed is None and actor.asked and entry.status == "active":
            placed = {**await self.create(write, actor, wait=wait, **seen), "beside": entry.id, "both": True}
        return placed

    async def weight(self, revision, asked: bool) -> int:
        """How much a note weighs against a new one: its `level`, or the user's where they put it in view themselves and
        asked for no change. In view is one in a set and in effect: a yes to one that waited puts it there."""
        if not asked and (revision.structured_value or {}).get("core"):
            theirs = select(MemorySource.id).where(MemorySource.revision_id == MemoryRevision.id,
                                                   MemorySource.source_kind == "manual").exists()
            made = {row.version: row for row in (await self.db.execute(select(
                MemoryRevision.version, MemoryRevision.previous_version, MemoryRevision.structured_value,
                MemoryRevision.change_reason, theirs.label("by_user")).where(MemoryRevision.entry_id == revision.entry_id)))}
            at, put = made.get(revision.version), None
            while at and (at.structured_value or {}).get("core") and at.change_reason not in _OUT_OF_EFFECT:
                put, at = at, made.get(at.previous_version)         # one that an Undo made comes from where the older one did
            if put and put.by_user:
                return level(OWNER)
        return level(revision.origin)

    async def outweighs(self, entry, write: MemoryWrite, actor: MemoryActor) -> bool:
        """Whether this note weighs more than the write; one the user put in view does beside others' text, also where they
        asked."""
        own = await self._own(write, actor)
        return level(self._origin(own, decide_write(write, actor), actor)) < await self.weight(
            await self._revision(entry), own or actor.asked and actor.words_from not in OUTSIDE)

    async def _over(self, entry, write: MemoryWrite, actor: MemoryActor, **seen) -> dict | None:
        """`write` contradicts this note (docs/specs/2026-12-22-saving-notes.md, section 9): at its level or above it
        takes the note's place, as a new version the user can undo (`put_back`); below, it is stored beside, out of
        effect. None, so stored as a note of its own, when the user asked for it in words they typed, when the note is
        not in effect, when another note says these words already, or when the note is of another scope: only a heavier
        global one stands above a project's. What would wait anyway (a private note, a full set) still waits, as a
        proposal against this one, but never against one that weighs more: it waits by itself then."""
        here = (entry.scope_kind, entry.scope_id) == (write.scope.kind, write.scope.id)
        if entry.owner_id != actor.owner_id or entry.status != "active" or not (here or entry.scope_kind == "global"):
            return None
        decision, own, stored = decide_write(write, actor), await self._own(write, actor), await self._revision(entry)
        holds = stored.structured_value or {}
        mine = level(self._origin(own, decision, actor))
        if await self.outweighs(entry, write, actor):
            return None if actor.asked or decision.status != "active" else {**await self.create(write, actor, against={
                "id": entry.id, "words": entry.normalized_hash}, **seen), "beside": entry.id}
        kinds = {write.kind, entry.kind}
        write = self._in_its_set(write, entry, stored) if mine == level(OWNER) else write
        if decision.status == "active" and entry.sensitivity == "normal" and not holds.get("style_reference"):
            if not here:
                return None
            digest = await self.digest(write.content)
            same = (await self.db.scalars(select(MemoryEntry).where(
                MemoryEntry.owner_id == actor.owner_id, MemoryEntry.id != entry.id, MemoryEntry.kind.in_(kinds),
                MemoryEntry.scope_kind == write.scope.kind, MemoryEntry.scope_id == write.scope.id,
                MemoryEntry.normalized_hash == digest, MemoryEntry.status != "deleted"))).all()
            if [row for row in same if _is_stricter(row, decision) or not (await self._aside(row) or (
                    row.status == "active" and level((await self._revision(row)).origin) < mine) or (
                    row.status in ("paused", "superseded") and decision.confirmation_kind == "explicit_user_request"))] or (
                    mine < level(OWNER) and await self._turned_off(write, actor, digest)):
                return None
            try:
                await self._fits_its_set(entry, write.model_copy(update={
                    "core": None if actor.words_from in OUTSIDE else holds.get("core")}), actor)
            except MemoryError:
                pass
            else:
                for row in same:
                    if row.status != "paused" or await self._aside(row):        # one they turned off stays so: an Undo may come
                        row.status, row.dedup_key = "superseded", None
                await self.db.flush()
                return await self.revise(entry.id, entry.version, write, actor, shows=seen.get("shows"), replaces=True,
                                         origin=self._origin(own, decision, actor),
                                         made_of=[await self._revision(row) for row in same])
        return await self.propose_over(entry.id, entry.version, write, actor, reason="contradicts")

    @staticmethod
    def _in_its_set(write: MemoryWrite, entry, stored: MemoryRevision) -> MemoryWrite:
        """The user's own words for a note that is always in view keep it there, also where they wait for a yes."""
        core = (stored.structured_value or {}).get("core")
        return write.model_copy(update={"kind": entry.kind, "core": core}) if core else write

    async def propose_over(self, entry_id: str, expected_version: int, write: MemoryWrite, actor: MemoryActor, *,
                           reason: str) -> dict | None:
        """Duplicates (v0.1.66): `write` waits as a proposal against an active entry it contradicts, or that the
        user's own write repeats. "To sort" shows both (the entry and the proposal's candidate); accepting puts the
        write's words on the entry (`resolve_proposal` → `revise`: the newer replaces the older), dismissing keeps the
        older. Nothing changes until the user answers. None when the entry is not active or moved on, is of another
        scope, or the write is the user's explicit request to remember (its words are theirs, M1): the caller stores
        the write as a new entry, as before."""
        entry = await self.db.get(MemoryEntry, entry_id)
        if (entry is None or entry.owner_id != actor.owner_id or entry.version != expected_version
                or entry.status != "active" or (entry.scope_kind, entry.scope_id) != (write.scope.kind, write.scope.id)):
            return None
        decision = decide_write(write, actor)
        if decision.confirmation_kind == "explicit_user_request":
            return None
        await self._scope_exists(write.scope, actor)
        await self._not_suppressed(write, actor)
        # INB2's own reason, when the write would have waited anyway (it read outside content, nobody was there, it
        # is sensitive), stays beside `reason`: "To sort" and the chat line say both (#1058 review).
        waits_because = decision.reason if decision.status == "proposed" and decision.reason in _WAITS_BECAUSE else None
        own = await self._own(write, actor)
        write = await self._dated(entry, write, actor.origin, own)
        proposal_id = await self._proposal(entry, actor, write.model_dump(mode="json"), reason=reason,
                                           waits_because=waits_because, own=own)
        return {"proposal_id": proposal_id, "status": "proposed", "target_id": entry.id, "id": entry.id,
                "version": entry.version, "target_version": entry.version, "content": write.content.strip(),
                "sensitivity": decision.sensitivity, "reason": reason, "waits_because": waits_because}

    async def merge_into(self, entry_id: str, expected_version: int, write: MemoryWrite, actor: MemoryActor) -> dict | None:
        """MEM1: `write` says the same as this entry (memory_merge.same_meaning). None when the entry moved on
        since (another version, deleted): the caller stores the write as a new entry. Otherwise the entry stays:
        - paused (the user said no): nothing changes, as the same words again (#475 F3). One that is out of effect only
          for a note of more weight stops no write of more weight than its own (None), and none once that one is gone;
        - active, and the write weighs less (`outweighs`): nothing changes, and one that would wait does so by itself (None);
        - active, and the write would wait (a private one, or noticed with "Remember me" off): the
          active entry is not touched; the write waits as a proposal against it, or joins the one already
          pending (②Main's review: refreshing an active entry is a write that takes effect);
        - otherwise (active and the write may take effect, or a proposal waiting anyway): the date is refreshed,
          the stricter sensitivity and narrower use are kept, and the write's source is added to the current
          revision, so a turn off the list stays traceable (#475 H1, as J2 for lessons). The words stay: the judge's
          `memory.same` asks whether the write adds nothing (②Main's review of #559, M1).
        The added source is marked `merged` with what changed, so the entry's history shows it (M2), with no new
        version: a pending proposal's target version still holds (G3). The user's explicit request to remember
        something is never merged (None): its words are theirs (M1)."""
        if actor.origin == "user":
            raise MemoryError("invalid_memory_actor")         # the user's own words are never folded away
        entry = await self.db.get(MemoryEntry, entry_id)
        if (entry is None or entry.owner_id != actor.owner_id or entry.version != expected_version
                or entry.status not in ("active", "proposed", "paused")):
            return None
        if (entry.scope_kind, entry.scope_id) != (write.scope.kind, write.scope.id):
            # C7c-5c guard (c): never fold a write into an entry of another scope, whoever matched them
            # (memory_merge filters by scope; memory_tools_v2 and turn_facts build their own writes).
            return None
        decision = decide_write(write, actor)
        if decision.confirmation_kind == "explicit_user_request":
            return None
        await self._not_suppressed(write, actor)
        pending, own = None, await self._own(write, actor)
        origin = self._origin(own, decision, actor)
        if entry.status == "paused":
            if (aside := await self._aside(entry)) and (await self._stands(aside) is None or await self._outweighs(
                    entry, own or actor.asked, origin)):
                return None
            return await self.present(entry, deduplicated=True)
        if entry.status == "active" and await self.outweighs(entry, write, actor):
            return await self.present(entry, merged=True) if decision.status == "active" else None
        if entry.status == "active" and decision.status != "active":
            pending = await self.db.scalar(select(MemoryProposal).where(
                MemoryProposal.target_entry_id == entry.id, MemoryProposal.status == "pending").limit(1))
            if pending is not None and pending.candidate and await self._own(
                    write.model_copy(update={"content": pending.candidate["content"]}), actor):      # the card's words
                pending.provenance = {**(pending.provenance or {}), "own_words": True}
            write = self._in_its_set(write, entry, await self._revision(entry)) if origin == OWNER else write
            proposal_id = pending.id if pending is not None else await self._proposal(
                entry, actor, (await self._dated(entry, write, actor.origin, own)).model_dump(mode="json"),
                reason=decision.reason or "confirmation_required", own=own)
            # The chat line names this proposal (INB2's memory_proposed, ②Main's L2), in the write's own words.
            return {"proposal_id": proposal_id, "status": "proposed", "target_id": entry.id, "id": entry.id,
                    "version": entry.version, "target_version": entry.version, "merged": True,
                    "content": write.content.strip(), "sensitivity": decision.sensitivity,
                    "reason": pending.reason if pending is not None else decision.reason}
        before = (entry.sensitivity, entry.use_policy)
        entry.sensitivity = _stricter(_SENSITIVITY, entry.sensitivity, decision.sensitivity)
        entry.use_policy = _stricter(_USE, entry.use_policy, decision.use_policy)
        entry.updated_at = datetime.utcnow()
        if own and (_left(entry) or not await self._users_date(entry)):
            entry.review_at = None                            # what the user asked to keep stands in this entry now
        changed = {key: value for key, old, value in (("sensitivity", before[0], entry.sensitivity),
                                                      ("use_policy", before[1], entry.use_policy)) if old != value}
        await self._source(entry, entry.current_revision_id, actor, decision, merged=changed)
        await self.db.flush()
        await self._sync_index(entry.id)
        if entry.status != "proposed":
            return await self.present(entry, merged=True)
        pending = await self.db.scalar(select(MemoryProposal).where(
            MemoryProposal.target_entry_id == entry.id, MemoryProposal.status == "pending").limit(1))
        return await self.present(entry, merged=True, **({"proposal_id": pending.id, "reason": pending.reason}
                                                         if pending is not None else {}))

    async def revise(self, entry_id: str, expected_version: int, write: MemoryWrite,
                     actor: MemoryActor, *, confirm_scope_change: bool = False, shows=None, replaces: bool = False,
                     origin: str | None = _BY_ITS_WRITER, stays: bool = False, made_of=()) -> dict:
        """`shows` marks a model's edit (as for `create`). I3 (#1071 design note): an entry the model can't see never
        refuses its edit; where one holds the words' key, the edited entry takes none. `replaces`: Arslan's edit, told
        in the chat with an Undo, for which it keeps BEFORE. `origin` (0113): whose words the new text is,
        where the caller knows better than the writer tells: the user's yes to a proposal doesn't make Arslan's words
        theirs. Otherwise an edit that keeps the words (a setting, punctuation) keeps whose they are, and other words are
        their writer's. `stays`: a change the user typed of a note they put in view, which it stays in. `made_of`: the
        versions of other notes that go into this one (`_marked`)."""
        entry = await self.get(entry_id, owner_id=actor.owner_id)
        if entry.status == "deleted":
            raise MemoryError("memory_deleted")
        if entry.version != expected_version:
            raise MemoryError("memory_version_conflict")
        previous = await self.db.get(MemoryRevision, entry.current_revision_id)
        reference = (previous.structured_value or {}).get("style_reference")
        if "style_reference" not in write.model_fields_set:
            if reference:
                if write.kind != "style_rule" or write.scope.kind != "project":
                    raise MemoryError("style_reference_project_required")
                write = MemoryWrite.model_validate({**write.model_dump(), "style_reference": reference})
        if "core" not in write.model_fields_set and (previous.structured_value or {}).get("core"):
            try:
                write = MemoryWrite.model_validate({**write.model_dump(exclude_unset=True),
                                                    "core": previous.structured_value["core"]})
            except ValueError:
                pass  # a kind or scope change leaves the always-in-view set
        if actor.words_from in OUTSIDE and not stays:         # such a note stands in every turn only by the user's own click
            write = write.model_copy(update={"core": None})
        own = origin == OWNER or await self._own(write, actor)
        if actor.origin != "user":
            # #475 recheck, G1: the write carries the entry's stricter sensitivity (as the edit paths spell it:
            # secret → unknown), so a proposal made here asks about what the entry already is, and the user's yes
            # keeps it so. Use needs no fold: Arslan's writes never ask for cloud use, and the update below keeps
            # the narrower use when an automatic path takes the entry into effect.
            write = MemoryWrite.model_validate({**write.model_dump(), "sensitivity": _stricter(
                _SENSITIVITY, {"secret": "unknown"}.get(entry.sensitivity, entry.sensitivity), write.sensitivity)})
            write = await self._dated(entry, write, actor.origin, own)
        elif (write.review_at is not None and naive_utc(write.review_at) == entry.review_at
                and not await self._users_date(entry)):
            # The Memory page sends the entry's date back. The rule's date was for Arslan's words: it goes when the user
            # writes others, or files the note as something the rule doesn't date.
            if not same_but_punctuation(previous.content or "", write.content) or _version_date(write) is None:
                write = write.model_copy(update={"review_at": None})
        decision = decide_write(write, actor)
        if origin == _BY_ITS_WRITER:
            asked = actor.origin != "user" and (own or decision.confirmation_kind == "explicit_user_request")
            origin = OWNER if asked else _whose(previous, write.content, _wrote(actor.origin, words_from=actor.words_from))
        await self._scope_exists(write.scope, actor)
        digest = await self._not_suppressed(write, actor)
        scope_changed = (entry.scope_kind, entry.scope_id) != (write.scope.kind, write.scope.id)
        if scope_changed and not (actor.origin == "user" and confirm_scope_change):
            raise MemoryError("memory_scope_confirmation_required")
        if actor.origin != "user" and decision.status == "active":
            try:
                await self._fits_its_set(entry, write, actor)
            except MemoryError:                 # the always-in-view set is full: the user decides what gives way
                decision = dataclasses.replace(decision, status="proposed")
        if decision.status != "active" or (actor.origin != "user" and reference != reference_data(write.style_reference)):
            proposal_id = await self._proposal(entry, actor, write.model_dump(mode="json"), own=own)
            return {"proposal_id": proposal_id, "status": "proposed", "target_id": entry.id,
                    "target_version": entry.version}
        if actor.origin == "user":
            await self._fits_its_set(entry, write, actor)
        dedup_key = self._dedup_key(write, actor.owner_id, digest)
        holder = await self.db.scalar(select(MemoryEntry).where(
            MemoryEntry.dedup_key == dedup_key, MemoryEntry.id != entry_id).limit(1))
        if holder is not None and shows is not None and not await shows(holder.id):
            dedup_key, holder = None, None                                               # I3
            # The refusal below then follows what the writer sees, never which entry holds the key: an entry it sees
            # with these words in this scope refuses as the holder would. One made beside a hidden entry has no key
            # (`create`), so without this the hidden entry's presence decided the answer (#1117 round 4, the
            # cross-writer differential: a replace onto the model's own words beside an expired entry).
            for row in (await self.db.scalars(select(MemoryEntry).where(
                    MemoryEntry.owner_id == actor.owner_id, MemoryEntry.id != entry_id, MemoryEntry.kind == write.kind,
                    MemoryEntry.scope_kind == write.scope.kind, MemoryEntry.scope_id == write.scope.id,
                    MemoryEntry.normalized_hash == digest, MemoryEntry.status != "deleted",
            ).order_by(MemoryEntry.created_at))).all():
                if await shows(row.id):
                    holder = row
                    break
        if holder is not None and digest == entry.normalized_hash and (write.kind, write.scope.kind, write.scope.id) == (
                entry.kind, entry.scope_kind, entry.scope_id):
            # An edit that keeps the entry's own words, kind and scope while another entry holds their key (one made
            # beside a hidden entry, `create`; one 0103 moved) keeps its own key, unless that other entry is live in the
            # same set: then the yes would leave two live entries saying the same (review of #1071, round 1, F3).
            other = await self.db.get(MemoryRevision, holder.current_revision_id)
            if holder.status != "active" or (other.structured_value or {}).get("core") != write.core:
                dedup_key, holder = entry.dedup_key, None
        if holder is not None:
            # Another entry already says these words in this scope (dedup_key is unique; deleted entries have
            # none). C7c-5c review: accepting a moved expert entry whose words a global entry gained after 0103
            # was an IntegrityError (a 500); it is a known refusal now, as for any edit onto another entry's words.
            raise MemoryError("memory_already_stored")
        revision_id = _id()
        version = expected_version + 1
        now = datetime.utcnow()
        before = self._before(entry) if replaces else {}
        result = await self.db.execute(update(MemoryEntry).where(
            MemoryEntry.id == entry_id, MemoryEntry.version == expected_version,
            MemoryEntry.status != "deleted",
        ).values(
            current_revision_id=revision_id, version=version, kind=write.kind,
            normalized_hash=digest, dedup_key=dedup_key,
            scope_kind=write.scope.kind, scope_id=write.scope.id,
            # #475 review, F3: only the user widens an entry's use (the automatic paths set it from the setting,
            # whatever the write says); its sensitivity already came in with the write (G1).
            sensitivity=decision.sensitivity,
            use_policy=decision.use_policy if actor.origin == "user" else _stricter(
                _USE, entry.use_policy, decision.use_policy),
            status="active", superseded_by=None, confirmation_kind=entry.confirmation_kind if stays else decision.confirmation_kind, confirmed_at=now,
            valid_from=naive_utc(write.valid_from), review_at=naive_utc(write.review_at),
            expires_at=naive_utc(write.expires_at), updated_at=now,
        ).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            raise MemoryError("memory_version_conflict")
        self.db.add(MemoryRevision(
            id=revision_id, entry_id=entry_id, version=version, content=write.content.strip(),
            structured_value=_marked(_structured(write), actor, origin, previous, *made_of, stays=stays) | before,
            previous_version=expected_version,
            change_reason="replaced" if replaces else "user_confirmed", origin=origin,
        ))
        self.edits.append((entry_id, expected_version, version))
        await self.db.flush()
        await self._source(entry, revision_id, actor, decision)
        await self.db.refresh(entry)
        await self._sync_index(entry.id)
        return await self.present(entry, **({"replaced": True} if replaces else {}))

    async def put_back(self, entry_id: str, expected_version: int, actor: MemoryActor) -> dict:
        """The user's Undo on a note that took another's place (`replaces`): the words it replaced are in effect again."""
        if actor.origin != "user":
            raise MemoryError("user_confirmation_required")
        entry = await self.get(entry_id, owner_id=actor.owner_id)
        if entry.version != expected_version or entry.status != "active" or not await self._put_back(entry):
            raise MemoryError("memory_version_conflict")
        return await self.present(entry)

    async def take_out(self, words: str, actor: MemoryActor, new=frozenset()) -> dict | None:
        """The user asked in these words to take a note out of its always-in-view set: the only one that they name
        (`memory.names`), whoever wrote it. It gets a version without the set, which an Undo takes back; nothing else of
        it changes, so it is still found where it fits. None: they name no note, or more than one, or it is in no set.
        One whose review or expiry date has passed is shown to no conversation, so it is neither the one nor a second; nor
        is a second one that the same reading has just stored (`new`)."""
        rows = (await self.db.execute(select(MemoryEntry, MemoryRevision).join(
            MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).where(
            MemoryEntry.owner_id == actor.owner_id, MemoryEntry.status == "active",
            or_(MemoryEntry.expires_at.is_(None), MemoryEntry.expires_at > (now := datetime.utcnow())),
            or_(MemoryEntry.review_at.is_(None), MemoryEntry.review_at > now),
            or_(MemoryEntry.scope_kind == "global", MemoryEntry.scope_id == actor.project_id)))).all()
        found = [row for row in rows if names(words, row[1].content or "")]
        found = [row for row in found if row[0].id not in new] or found
        if len(found) != 1 or not (found[0][1].structured_value or {}).get("core"):
            return None
        entry, revision = found[0]
        value = {name: held for name, held in revision.structured_value.items() if name != "core"}
        await self._again(entry, revision, value | self._before(entry), entry.version, "replaced")
        return await self.present(entry, replaced=True, taken_out=True)

    @staticmethod
    def _before(entry) -> dict:
        return {BEFORE: {**{name: getattr(entry, name) for name in _FIELDS}, "review_at": _iso(entry.review_at)}}

    async def _again(self, entry, older, value: dict | None, previous: int | None, why: str) -> None:
        """A new version with the words of an older one, whose they are and where they came from."""
        revision = MemoryRevision(
            id=_id(), entry_id=entry.id, version=entry.version + 1, content=older.content, origin=older.origin,
            structured_value=value, previous_version=previous, change_reason=why)
        self.db.add(revision)
        entry.version, entry.current_revision_id, entry.updated_at = entry.version + 1, revision.id, datetime.utcnow()
        await self.db.flush()
        for source in (await self.db.scalars(select(MemorySource).where(MemorySource.revision_id == older.id))).all():
            self.db.add(MemorySource(id=_id(), entry_id=entry.id, revision_id=revision.id, source_kind=source.source_kind,
                                     source_ref=source.source_ref, author=source.author, observed_at=source.observed_at))
        await self.db.flush()
        await self._sync_index(entry.id)

    async def _put_back(self, entry) -> bool:
        """The version before this one again, as a new one: its words, whose they are, where they came from and what the
        entry said of them, so that an Undo gives no note more weight or trust than it had."""
        now = await self._revision(entry)
        before = (now.structured_value or {}).get(BEFORE)
        if not before:
            return False
        older = await self.db.scalar(select(MemoryRevision).where(
            MemoryRevision.entry_id == entry.id, MemoryRevision.version == now.previous_version))
        digest = await self.digest(older.content or "")
        write = MemoryWrite(content=older.content, kind=before["kind"],
                            scope=MemoryScope(kind=entry.scope_kind, id=entry.scope_id))
        key = self._dedup_key(write, entry.owner_id, digest)
        taken = await self.db.scalar(select(MemoryEntry.id).where(MemoryEntry.dedup_key == key, MemoryEntry.id != entry.id))
        for name in _FIELDS:
            setattr(entry, name, before[name])
        entry.review_at = datetime.fromisoformat(before["review_at"][:-1]) if before["review_at"] else None
        entry.normalized_hash, entry.dedup_key = digest, None if taken else key
        await self._again(entry, older, older.structured_value, older.previous_version, "undone")
        return True

    async def resolve_proposal(self, proposal_id: int, *, accept: bool, actor: MemoryActor,
                               sensitive_acknowledged: bool = False,
                               use_policy: str = "local_only", expected_version: int | None = None) -> dict:
        if actor.origin != "user":
            raise MemoryError("user_confirmation_required")
        proposal = await self.db.get(MemoryProposal, proposal_id)
        if proposal is None or proposal.kind != "memory_v2":
            raise MemoryError("proposal_not_found")
        if proposal.status != "pending":
            raise MemoryError("proposal_already_resolved")
        entry = await self.get(proposal.target_entry_id, owner_id=actor.owner_id)
        # The chat line names the version it showed (INB2, #475 review): its "No" for an entry that changed
        # since is refused too, so the line never says "not remembered" about one that took effect.
        if expected_version is not None and entry.version != expected_version:
            raise MemoryError("memory_version_conflict")
        if accept and entry.version != proposal.target_version:       # in addition, never instead (#475 recheck, G3)
            raise MemoryError("memory_version_conflict")
        if entry.status == "deleted":
            raise MemoryError("memory_deleted")
        if accept:
            revision = await self.db.get(MemoryRevision, entry.current_revision_id)
            said = proposal.provenance or {}
            wrote = _wrote(said.get("source_kind"), bool(said.get("own_words")), said.get("words_from"))
            if proposal.candidate:
                data = dict(proposal.candidate)
                origin = _whose(revision, data["content"], wrote)
            else:
                origin = revision.origin or wrote                # waiting since before 0113: the proposal tells
                data = {"content": revision.content or "", "kind": entry.kind,
                        "scope": {"kind": entry.scope_kind, "id": entry.scope_id},
                        "sensitivity": entry.sensitivity if entry.sensitivity != "secret" else "unknown",
                        "topic": (revision.structured_value or {}).get("topic"),
                        "style_reference": (revision.structured_value or {}).get("style_reference"),
                        "core": (revision.structured_value or {}).get("core"),
                        "valid_from": _iso(entry.valid_from), "review_at": _iso(entry.review_at),
                        "expires_at": _iso(entry.expires_at)}
            data.update(sensitive_acknowledged=sensitive_acknowledged, use_policy=use_policy)
            if data.get("style_reference"):
                data["style_reference"] = {**data["style_reference"], "interpretation": "confirmed"}
            write = MemoryWrite.model_validate(data)
            if decide_write(write, actor).status != "active":
                raise MemoryError("sensitive_confirmation_required")
            # Arslan's words are dated from the yes, not from when they were proposed: a yes two weeks later hid the note
            # at once. The entry's own start and expiry hold, also for a proposal stored before proposals carried them.
            provenance = proposal.provenance or {}
            write = await self._dated(entry, write, provenance.get("source_kind") or "user",
                                      bool(provenance.get("own_words")))
            # A yes to words an older note has that left the context brings that one back; `revise` would refuse it.
            older = None if entry.status != "proposed" or proposal.candidate else await self.db.scalar(select(MemoryEntry).where(
                MemoryEntry.id != entry.id, MemoryEntry.owner_id == entry.owner_id, MemoryEntry.kind == entry.kind,
                MemoryEntry.scope_kind == entry.scope_kind, MemoryEntry.scope_id == entry.scope_id,
                MemoryEntry.normalized_hash == entry.normalized_hash, MemoryEntry.status == "active",
                MemoryEntry.review_at <= datetime.utcnow(),
                or_(MemoryEntry.expires_at.is_(None), MemoryEntry.expires_at > datetime.utcnow()),
            ).order_by(MemoryEntry.created_at.desc()).limit(1))
            if older is not None and _is_stricter(older, write):
                older = None
            if older is not None:
                write = write.model_copy(update=_kept(older))
                before = await self.db.get(MemoryRevision, older.current_revision_id)
                origin = OWNER if OWNER in (before.origin, origin) else before.origin or origin
            taker = older or entry
            result = await self.revise(taker.id, taker.version, write, actor, origin=origin)    # meets the room check
            if older is not None:
                entry.status, entry.superseded_by, proposal.target_entry_id = "superseded", older.id, older.id
        else:
            result = {"id": entry.id, "status": "dismissed"}
            if entry.status == "proposed" and proposal.candidate is None and entry.version == proposal.target_version:
                await self.set_status(entry.id, entry.version, "paused", actor)
            if proposal.candidate and (proposal.provenance or {}).get("source_kind") == "extractor":
                # The "No" holds for these words against this version of the note (turn_facts._live_contents). Kept as a
                # digest, never the words, and erased with the note. Only for what was noticed in the user's words: a No to
                # what a tool wrote says nothing about them.
                refused = await self.digest(fact_dedup.norm(proposal.candidate["content"]))
                proposal.provenance = {**(proposal.provenance or {}), "refused": refused}
        proposal.status = "accepted" if accept else "dismissed"
        proposal.resolved_at = datetime.utcnow()
        # Resolved proposals need no second copy of the proposed content.
        proposal.candidate = None
        await self.db.flush()
        return result

    async def _fits_its_set(self, entry, write: MemoryWrite, actor: MemoryActor) -> None:
        """The user's yes, edit or "keep in view" that puts an entry into an always-in-view set, or grows it there, meets
        the room check memory_note's add meets (`core_set_full`): the user decides what gives way and sees that the set
        is full. An add held because the set was full where memory was off waits for this (review of #1071); before, a
        yes overfilled the set and the memory block, which keeps each set newest first within its budget, dropped the
        user's older entries. An edit that doesn't grow an entry already in the set is never refused, so a set that is
        over its budget can still be shortened. Entries past their review date take no room, as in memory_note."""
        from server.services import personal_context as pc
        caps = {"about_you": pc.CORE_ABOUT_YOU_CHARS, "notes": pc.CORE_NOTES_CHARS}
        if write.core not in caps or write.scope.kind != "global":
            return
        now = datetime.utcnow()
        rows = (await self.db.execute(select(MemoryEntry.id, MemoryRevision.content, MemoryRevision.structured_value)
                                      .join(MemoryEntry, MemoryEntry.current_revision_id == MemoryRevision.id).where(
            MemoryEntry.owner_id == actor.owner_id, MemoryEntry.status == "active",
            MemoryEntry.scope_kind == "global", MemoryEntry.kind == pc.CORE_KIND[write.core],
            or_(MemoryEntry.review_at.is_(None), MemoryEntry.review_at > now)))).all()
        size = {row_id: len(" ".join((content or "").split())) for row_id, content, structured in rows
                if (structured or {}).get("core") == write.core}
        new = len(" ".join(write.content.split()))
        if sum(n for row_id, n in size.items() if row_id != entry.id) + new <= caps[write.core]:
            return
        if entry.id in size and new <= size[entry.id]:
            return
        raise MemoryError("core_set_full")

    async def set_status(self, entry_id: str, expected_version: int, status: str, actor: MemoryActor) -> dict:
        if actor.origin != "user" or status not in {"active", "paused"}:
            raise MemoryError("user_confirmation_required")
        from server.services.personal_context import MARKED, written_marked
        entry = await self.get(entry_id, owner_id=actor.owner_id)
        if entry.scope_kind == "expert":
            # C7c-5c guard (a): the expert scope is retired. 0103 moves every such entry to global and its trigger
            # refuses the scope; this covers a row written around the trigger. DELETE-BY: with the 0103 trigger.
            raise MemoryError("memory_scope_retired")
        if entry.status == "deleted":
            raise MemoryError("memory_deleted")
        if status == "active" and not entry.confirmation_kind:
            raise MemoryError("memory_confirmation_required")
        if status == "active" and (entry.sensitivity == "secret" or entry.use_policy == "never"):
            raise MemoryError("restricted_memory")
        if status == "active" and entry.expires_at and entry.expires_at <= datetime.utcnow():
            raise MemoryError("memory_expired")
        previous = await self.db.get(MemoryRevision, entry.current_revision_id)
        # The user's switch, either way: from here on it isn't out of effect for another note's sake.
        value = {name: held for name, held in (previous.structured_value or {}).items() if name not in (AGAINST, BEFORE)}
        if status == "active" and written_marked(previous.origin, value):
            value[MARKED] = False                       # switched on by the user, it marks no turn (`lessons.switched_on`)
        revision_id = _id()
        result = await self.db.execute(update(MemoryEntry).where(
            MemoryEntry.id == entry_id, MemoryEntry.version == expected_version,
        ).values(status=status, version=expected_version + 1, current_revision_id=revision_id,
                 updated_at=datetime.utcnow())
            .execution_options(synchronize_session=False))
        if result.rowcount != 1:
            raise MemoryError("memory_version_conflict")
        self.db.add(MemoryRevision(
            id=revision_id, entry_id=entry_id, version=expected_version + 1, content=previous.content,
            structured_value=value,
            previous_version=expected_version, change_reason=f"status_{status}", origin=previous.origin,
        ))
        await self.db.flush()
        await self._source(entry, revision_id, actor)
        await self.db.refresh(entry)
        await self._sync_index(entry.id)
        return await self.present(entry)

    async def present(self, entry, **extra) -> dict:
        revision = await self.db.get(MemoryRevision, entry.current_revision_id)
        sources = (await self.db.execute(select(MemorySource).where(
            MemorySource.entry_id == entry.id,
        ))).scalars().all()
        return {
            "id": entry.id, "kind": entry.kind,
            "scope": {"kind": entry.scope_kind, "id": entry.scope_id},
            "status": entry.status, "version": entry.version,
            "revision_id": entry.current_revision_id,
            "content": revision.content if revision and entry.status != "deleted" else None,
            "origin": revision.origin if revision else None,
            "topic": (revision.structured_value or {}).get("topic") if revision else None,
            "style_reference": (revision.structured_value or {}).get("style_reference") if revision and entry.status != "deleted" else None,
            "core": (revision.structured_value or {}).get("core") if revision and entry.status != "deleted" else None,
            "sensitivity": entry.sensitivity, "use_policy": entry.use_policy,
            "confirmation_kind": entry.confirmation_kind, "confirmed_at": _iso(entry.confirmed_at),
            "valid_from": _iso(entry.valid_from), "review_at": _iso(entry.review_at),
            "expires_at": _iso(entry.expires_at), "created_at": _iso(entry.created_at),
            "updated_at": _iso(entry.updated_at), "brought_back": self._brought_back(entry),
            "against": await self._told_against(entry), "from_call": await self._from_a_call(sources, revision),
            "sources": [{"id": row.id, "revision_id": row.revision_id, "kind": row.source_kind, "reference": row.source_ref,
                         "author": row.author, "observed_at": _iso(row.observed_at)} for row in sources],
            **extra,
        }

    async def _told_against(self, entry) -> dict | None:
        """The note this one is out of effect for (AGAINST): its id, and its words while it still says them."""
        if entry.status != "paused" or (against := await self._aside(entry)) is None:
            return None
        rival = await self._stands(against)
        return {"id": against["id"], "content": (await self._revision(rival)).content if rival else None}

    @staticmethod
    def _brought_back(entry) -> bool:
        """Whether 0112 put this note back in use and nothing has changed it since (`MemoryEntry.brought_back`)."""
        return entry.status == "active" and entry.brought_back == entry.version

    async def keep_brought_back(self, *, owner_id="local") -> dict:
        """The user's "Keep all" on what came back: the marks go, the notes stay as they are."""
        result = await self.db.execute(update(MemoryEntry).where(
            MemoryEntry.owner_id == owner_id, MemoryEntry.status == "active",
            MemoryEntry.brought_back == MemoryEntry.version).values(brought_back=None))
        return {"kept": result.rowcount}

    async def list_entries(self, *, owner_id="local", scope: MemoryScope | None = None,
                           include_deleted=False, limit=200, offset=0, brought_back=False,
                           in_view=False) -> list[dict]:
        """`brought_back`: only the rows that carry 0112's mark, `in_view`: only those with an active copy that is
        always in view; both however old (the page loads the list in parts)."""
        query = select(MemoryEntry).where(MemoryEntry.owner_id == owner_id)
        if not include_deleted:
            query = query.where(MemoryEntry.status != "deleted")
        if scope:
            query = query.where(MemoryEntry.scope_kind == scope.kind, MemoryEntry.scope_id == scope.id)
        # I5, the user's side (the user, 2026-12-03): one row per statement. Copies of the same words of the same kind
        # in the same scope are one row, newest first by their newest copy; `delete_entry` takes them all.
        # #1116 round 3 (P3 redesign; design note in the PR): no single copy can stand for a row, so its tags are
        # aggregates over its copies (`_aggregate`), and the copy it shows (the lead, `_exposure`) is only what Edit,
        # Keep in view and Pause act on: that copy's own `sensitivity`, `use_policy` and `core` stay on the row for
        # them, and the tags never read those three on a collapsed row.
        rows = (await self.db.execute(query.order_by(MemoryEntry.updated_at.desc(), MemoryEntry.id))).scalars().all()
        groups: dict = {}
        for entry in rows:
            key = (entry.kind, entry.scope_kind, entry.scope_id, entry.normalized_hash) if entry.normalized_hash else entry.id
            groups.setdefault(key, []).append(entry)
        if brought_back:
            groups = {key: rows for key, rows in groups.items() if any(map(self._brought_back, rows))}
        if in_view:
            placed = set(await self.db.scalars(select(MemoryEntry.id).join(
                MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).where(
                MemoryEntry.owner_id == owner_id, MemoryEntry.status == "active",
                MemoryRevision.structured_value["core"].as_string().is_not(None))))
            groups = {key: rows for key, rows in groups.items() if any(row.id in placed for row in rows)}
        start = max(offset, 0)
        page = list(groups.values())[start:start + min(max(limit, 1), 500)]
        # 0.1.55 §13: "used N times this week", counted from the turn receipts.
        from server.services.memory_stats import usage
        used, _totals = await usage(self.db, owner_id=owner_id)
        out = []
        for copies in page:
            core = await self._cores(copies)
            # One that came back leads: an edit of the row is an edit of the note in use, not of a copy that left.
            lead = next(filter(self._brought_back, copies), None) or min(copies, key=self._exposure(core))
            out.append({**await self.present(lead, **self._usage(used.get(lead.id))),
                        **await self._aggregate(copies, lead, core)})
        return out

    async def _cores(self, copies) -> dict:
        """Each copy's always-in-view set ("about_you", "notes") or None, by id."""
        core = {}
        for row in copies:
            revision = await self.db.get(MemoryRevision, row.current_revision_id)
            core[row.id] = (revision.structured_value or {}).get("core") if revision else None
        return core

    @staticmethod
    def _exposure(core):
        """The lead order, least first: status (`_LEAD`), in view before not, the loosest use, then the newest (`copies`
        come newest first and `min` keeps the first of a tie)."""
        use = {value: rank for rank, value in enumerate(_USE)}
        return lambda row: (_LEAD.get(row.status, len(_LEAD)), not core[row.id], use.get(row.use_policy, len(_USE)))

    async def _aggregate(self, copies, lead, core) -> dict:
        """A Memory-list row's tags, from its copies (#1116 round 3). Over the effective copies (the active ones, or the
        lead alone when none is): `in_view`, the set when ANY is in view; `loosest_use`, the loosest use, what is in
        effect, so "Local only" only when every one is local only or never. Over all copies: `strictest_sensitivity`, a
        warning; `copies_differ`, when they differ in use or in view. `in_view_copies`: each effective in-view copy as
        presented (its own values, id and version), which "Take out of view" sends back one by one; `active_copies`:
        each active copy, which Pause pauses one by one (the audit on round 3: pausing the lead alone left the statement
        in effect). Both empty for a single entry, whose row is itself."""
        # A note 0112 put back in use stands for itself: Arslan's copy that left is not in effect.
        effective = [row for row in copies if row.status == "active" and not (
            self._brought_back(lead) and _left(row))] or [lead]
        sensitivity, use = lead.sensitivity, None
        for row in copies:
            sensitivity = _stricter(_SENSITIVITY, sensitivity, row.sensitivity)
        for row in effective:
            use = row.use_policy if use is None else min(use, row.use_policy, key=lambda v: _USE.index(v) if v in _USE else len(_USE))
        in_view = [row for row in effective if core[row.id]]
        return {"copies": len(copies), "strictest_sensitivity": sensitivity, "loosest_use": use,
                "in_view": core[in_view[0].id] if in_view else None,
                "in_view_copies": [await self.present(row) for row in in_view] if len(copies) > 1 else [],
                "active_copies": [await self.present(row) for row in copies if row.status == "active"]
                if len(copies) > 1 else [],
                "copies_differ": len({(row.use_policy, core[row.id]) for row in copies}) > 1}

    @staticmethod
    def _usage(seen: dict | None) -> dict:
        return {"uses_this_week": (seen or {}).get("uses", 0), "last_used_at": (seen or {}).get("last_used_at")}

    async def history(self, entry_id: str, *, owner_id="local") -> list[dict]:
        entry = await self.get(entry_id, owner_id=owner_id)
        revisions = (await self.db.execute(select(MemoryRevision).where(
            MemoryRevision.entry_id == entry_id,
        ).order_by(MemoryRevision.version.desc()))).scalars().all()
        if entry.status == "deleted":
            return []
        out = [{"id": row.id, "version": row.version, "content": row.content,
                "style_reference": (row.structured_value or {}).get("style_reference"),
                "change_reason": row.change_reason, "created_at": _iso(row.created_at)} for row in revisions]
        # MEM1 (②Main's review of #559, M2): each time Arslan noticed the same again, from which conversation, and
        # the stricter sensitivity or narrower use that brought. A row of its own, newest first with the versions.
        by_id = {row.id: row for row in revisions}
        seen = (await self.db.execute(select(MemorySource).where(MemorySource.entry_id == entry_id))).scalars().all()
        for source in seen:
            merged = (source.source_ref or {}).get("merged")
            if merged and source.revision_id in by_id:
                revision = by_id[source.revision_id]
                out.append({"id": source.id, "version": revision.version, "content": revision.content,
                            "style_reference": None, "change_reason": "merged",
                            "created_at": _iso(source.observed_at),
                            "merged": {"conversation_id": (source.source_ref or {}).get("conversation_id"),
                                       **(merged if isinstance(merged, dict) else {})}})
        return sorted(out, key=lambda row: row["created_at"] or "", reverse=True)

    async def delete_entry(self, entry_id: str, expected_version: int, actor: MemoryActor, *,
                           expected_copies: int | None = None) -> dict:
        """Delete (Forget) an entry and, with it, every other copy of the same words of the same kind in the same
        scope: I5, the user's side (the user, 2026-12-03: delete them together). The Memory list shows those copies as
        one row (`list_entries`), so one Delete has to take them all, or the same sentence would stay in memory, maybe
        still in view. Each copy is erased in full, as one entry is (`_erase`).
        `expected_copies`: how many entries the user was told go (the row's `copies`, its confirmation says the
        number: the audit, 2026-12-03). Any other number now, a copy made or gone since, is a version conflict, so the
        delete never removes more than it said. A caller naming none (the chat line's Undo, any internal caller) means
        this entry alone: a copy in effect or waiting refuses that, one out of effect stays as it is."""
        entry, copies = await self._to_delete(entry_id, expected_version, actor, expected_copies)
        if entry.status == "deleted":
            return {"id": entry.id, "status": "deleted", "version": entry.version}
        state = await self._erase_all([entry, *copies])
        await self.db.refresh(entry)
        return {"id": entry_id, "status": "deleted", "version": entry.version,
                "deletion_epoch": state.deletion_epoch, "copies_deleted": [row.id for row in copies]}

    async def delete_entries(self, rows, actor: MemoryActor) -> dict:
        """Several of the user's deletes at once: `rows` of (entry id, expected version, expected copies), each as
        `delete_entry` takes it. One that changed since the page showed it is left, and named: also one the user has kept
        since, which makes no new version, so a delete still on its way never takes it. One already gone counts as
        deleted. What the runs stored is cleared once for all of them."""
        going, left = [], []
        # Takes the store's write lock before the marks are read, so a "Keep all" at the same moment comes before or after.
        await self.db.execute(update(MemoryEntry).where(false()).values(brought_back=None))
        for entry_id, expected_version, expected_copies in rows:
            try:
                entry, copies = await self._to_delete(entry_id, expected_version, actor, expected_copies)
                if entry.status == "deleted":
                    going.append((entry_id, []))
                elif self._brought_back(entry):              # the row's lead, see `list_entries`
                    going.append((entry_id, [entry, *copies]))
                else:
                    left.append(entry_id)
            except MemoryError as exc:
                if exc.code not in ("memory_version_conflict", "memory_not_found"):
                    raise
                row = await self.db.get(MemoryEntry, entry_id)
                gone = row is not None and row.owner_id == actor.owner_id and row.status == "deleted"
                going.append((entry_id, [])) if gone else left.append(entry_id)
        if entries := {row.id: row for _, found in going for row in found}:
            await self._erase_all(entries.values())
        return {"deleted": [entry_id for entry_id, _ in going], "left": left}

    async def _to_delete(self, entry_id: str, expected_version: int, actor: MemoryActor, expected_copies: int | None):
        """The entry and its copies when the delete is the one the user was shown; nothing is changed yet."""
        if actor.origin != "user":
            raise MemoryError("user_confirmation_required")
        entry = await self.get(entry_id, owner_id=actor.owner_id)
        if entry.version != expected_version:
            raise MemoryError("memory_version_conflict")
        if entry.status == "deleted":
            return entry, []
        copies = (await self.db.execute(select(MemoryEntry).where(
            MemoryEntry.owner_id == entry.owner_id, MemoryEntry.id != entry.id, MemoryEntry.kind == entry.kind,
            MemoryEntry.scope_kind == entry.scope_kind, MemoryEntry.scope_id == entry.scope_id,
            MemoryEntry.normalized_hash == entry.normalized_hash, MemoryEntry.status != "deleted",
        ).order_by(MemoryEntry.id))).scalars().all() if entry.normalized_hash else []
        if expected_copies is None:
            expected_copies, copies = 1, [row for row in copies if row.status not in ("paused", "superseded")]
        if expected_copies != 1 + len(copies):
            raise MemoryError("memory_version_conflict")
        return entry, copies

    async def _erase_all(self, entries) -> MemoryStoreState:
        state = await self.state()
        state.deletion_epoch += 1
        for row in entries:
            await self._erase(row, state)
        # Run prompts are still all cleared, as the user decided (B7, 2026-12-01: keep wiping them all). So are the words
        # an older version kept in the recap's "memory" lines, up to three notes in one; nothing shows them.
        await self.db.execute(update(Run).values(system_prompt=None, injected_kb=None))
        await self.db.execute(update(ConversationEvent).where(ConversationEvent.kind == "memory").values(summary=""))
        self.deletions_changed = True
        return state

    async def _erase(self, entry: MemoryEntry, state) -> None:
        """One entry's full erase (Delete): a deletion record per digest it ever had, its sources' suppressions, the
        entry emptied to a `deleted` revision, its sources, revisions, proposals' candidates and judge rows gone, the
        summaries that may hold it cleared, its memory v1 copy erased."""
        entry_id, version = entry.id, entry.version
        revisions = (await self.db.execute(select(MemoryRevision).where(
            MemoryRevision.entry_id == entry_id))).scalars().all()
        sources = (await self.db.execute(select(MemorySource).where(
            MemorySource.entry_id == entry_id))).scalars().all()
        digests = {await self.digest(row.content) for row in revisions if row.content}
        if entry.normalized_hash:
            digests.add(entry.normalized_hash)
        now = datetime.utcnow()
        for digest in digests:
            await self.db.execute(sqlite_insert(MemoryDeletion).values(
                id=_id(), instance_id=state.instance_id, entry_id=entry_id, epoch=state.deletion_epoch,
                content_digest=digest, scope_kind=entry.scope_kind, scope_key=entry.scope_id or "", created_at=now,
            ).on_conflict_do_update(index_elements=["instance_id", "content_digest", "scope_kind", "scope_key"],
                                    set_={"created_at": now}))              # deleted again: the newest delete counts
        suppressions = {(key, str(value)) for source in sources for key, value in source.source_ref.items()
                        if key in {"task_id", "message_id", "conversation_id", "run_id"} and value is not None}
        for kind, source_id in suppressions:
            self.db.add(MemorySuppression(source_kind=kind, source_id=source_id,
                                          entry_id=entry_id, cutoff_at=now))
        self.db.add(MemorySuppression(               # memory_history.sent_since_every_delete
            source_kind="stored_by_a_delete", entry_id=entry_id, cutoff_at=now,
            source_id=str(await self.db.scalar(select(func.max(ArslanMessage.id))) or 0)))
        revision_id = _id()
        result = await self.db.execute(update(MemoryEntry).where(
            MemoryEntry.id == entry_id, MemoryEntry.version == version,
        ).values(status="deleted", version=version + 1, current_revision_id=revision_id,
                 normalized_hash=None, dedup_key=None, confirmed_at=None, confirmation_kind=None,
                 updated_at=now).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            raise MemoryError("memory_version_conflict")
        self.db.add(MemoryRevision(id=revision_id, entry_id=entry_id, version=version + 1,
                                  content=None, previous_version=None, change_reason="deleted"))
        await self.db.flush()
        await self.db.execute(delete(MemorySource).where(MemorySource.entry_id == entry_id))
        await self.db.execute(delete(MemoryRevision).where(
            MemoryRevision.entry_id == entry_id, MemoryRevision.id != revision_id))
        await self.db.execute(update(MemoryProposal).where(MemoryProposal.target_entry_id == entry_id)
                              .values(candidate=None, provenance=None, status="dismissed", reason="target_deleted"))
        # MEM1 (JUDGE1's rule): the judge's rows about this entry go too (they keep digests, never its text).
        await self.db.execute(delete(Judgment).where(Judgment.ref == f"memory:{entry_id}"))
        # B7 (v0.1.66): only the summaries that may hold this memory are cleared (`_summaries_that_may_hold`), so an
        # old summary cannot silently bring deleted memory back and the rest of every conversation's history stays.
        stale = await self._summaries_that_may_hold(entry_id, suppressions)
        if stale:
            await self.db.execute(delete(ArslanSummary).where(ArslanSummary.id.in_(stale)))
        # T1b: and every turn kept for native replay whose context carried it or one of those summaries, at rest
        from server.orchestrator import turn_replay
        await turn_replay.forget(self.db, entries=[entry_id], summaries=stale)
        await self._erase_v1_copy(entry_id)
        await self._sync_index(entry_id)

    async def _erase_v1_copy(self, entry_id):
        """An install 0104 held (some v1 row had no copy) still has memory v1 and its map: erase this entry's v1 row
        too, or its text would stay there and go into the next upgrade backup (review of PR4, round 2). Nothing to do
        once 0104 dropped v1."""
        if not await self.db.scalar(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_legacy_map'")):
            return
        from server.services.memory_migration import MemoryLegacyMap
        mapping = (await self.db.execute(select(MemoryLegacyMap).where(
            MemoryLegacyMap.c.entry_id == entry_id))).mappings().first()
        if not mapping or mapping["migration_note"] == "v2_alias":
            return
        state = await self.state()
        previous_phase = state.phase
        state.phase = "maintenance"                   # past the guard triggers on `legacy_` tables
        await self.db.flush()
        if mapping["source_table"] in {"user_facts", "learnings"}:
            for table in ("legacy_" + mapping["source_table"], mapping["source_table"]):
                if await self.db.scalar(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:name"),
                                        {"name": table}):
                    await self.db.execute(text(f"DELETE FROM {table} WHERE id=:id"),
                                          {"id": int(mapping["source_key"])})
                    break
        elif mapping["source_table"] == "spawns" and "memory_facts" in {
                row[1] for row in (await self.db.execute(text("PRAGMA table_info(spawns)"))).all()}:
            # C7c-5c: 0103 drops `spawns` (an upgraded install may keep an empty `spawns(id)` stub, no memory_facts).
            spawn_id, index = map(int, mapping["source_key"].split(":"))
            raw = await self.db.scalar(text("SELECT memory_facts FROM spawns WHERE id=:id"), {"id": spawn_id})
            values = json.loads(raw) if isinstance(raw, str) else list(raw or [])
            if index < len(values):
                values[index] = ""
                await self.db.execute(text("UPDATE spawns SET memory_facts=:values WHERE id=:id"),
                                      {"values": json.dumps(values), "id": spawn_id})
        state.phase = previous_phase
        await self.db.flush()

    async def turn_entries(self, conversation_id: str, message_ids: set[int], run_ids: set[int]):
        """S3b: what undone turns of `conversation_id` taught: entries every source of which is one of those
        turns, and the entries something else backs too (the user's acceptance, another conversation's save,
        an older turn), each with those turns' sources: ([(entry, sources)], same) (⓪Plan's ruling, 🟠3)."""
        if not message_ids and not run_ids:
            return [], []
        matched = (await self.db.execute(select(MemorySource).where(
            func.json_extract(MemorySource.source_ref, "$.conversation_id") == conversation_id,
            or_(func.json_extract(MemorySource.source_ref, "$.message_id").in_(sorted(message_ids)),
                func.json_extract(MemorySource.source_ref, "$.run_id").in_(sorted(run_ids))),
        ))).scalars().all()
        mine = {source.id for source in matched}
        taught, trimmed = [], []
        for entry_id in sorted({source.entry_id for source in matched}):
            entry = await self.db.get(MemoryEntry, entry_id)   # a deleted entry has no sources left to match
            if entry is None:
                continue
            every = (await self.db.execute(select(MemorySource.id).where(
                MemorySource.entry_id == entry_id))).scalars().all()
            (taught if set(every) <= mine else trimmed).append(
                (entry, [source for source in matched if source.entry_id == entry_id]))
        return taught, trimmed

    async def forget_turns(self, conversation_id: str, message_ids: set[int], run_ids: set[int]) -> int:
        """S3b (turn_undo): take back what undone turns taught; returns how many entries went. Unlike
        `delete_entry` (Forget): no tombstone of the text, no suppression beyond these turns' own messages
        and runs, summaries and run prompts kept. An entry something else backs too loses just their sources
        (⓪Plan's Q4 and its ruling on the review)."""
        taught, trimmed = await self.turn_entries(conversation_id, message_ids, run_ids)
        now = datetime.utcnow()
        for entry, sources in taught:
            # These turns' own messages and runs, for this entry (as `delete_entry` keys them): a writer still
            # holding one is refused (`_not_suppressed`). Never the conversation or the task.
            for kind, value in {(key, source.source_ref[key]) for source in sources for key in ("message_id", "run_id")
                                if source.source_ref.get(key) in (message_ids if key == "message_id" else run_ids)}:
                await self.db.execute(sqlite_insert(MemorySuppression).values(
                    source_kind=kind, source_id=str(value), entry_id=entry.id, cutoff_at=now, created_at=now,
                ).on_conflict_do_nothing())
            revision_id = _id()
            result = await self.db.execute(update(MemoryEntry).where(
                MemoryEntry.id == entry.id, MemoryEntry.version == entry.version,
            ).values(status="deleted", version=entry.version + 1, current_revision_id=revision_id,
                     normalized_hash=None, dedup_key=None, confirmed_at=None, confirmation_kind=None,
                     updated_at=now).execution_options(synchronize_session=False))
            if result.rowcount != 1:
                raise MemoryError("memory_version_conflict")
            self.db.add(MemoryRevision(id=revision_id, entry_id=entry.id, version=entry.version + 1,
                                       content=None, previous_version=None, change_reason="turn_undone"))
            await self.db.flush()
            await self.db.execute(delete(MemorySource).where(MemorySource.entry_id == entry.id))
            await self.db.execute(delete(MemoryRevision).where(
                MemoryRevision.entry_id == entry.id, MemoryRevision.id != revision_id))
            await self.db.execute(update(MemoryProposal).where(MemoryProposal.target_entry_id == entry.id)
                                  .values(candidate=None, provenance=None, status="dismissed", reason="turn_undone"))
            await self.db.execute(delete(Judgment).where(Judgment.ref == f"memory:{entry.id}"))
            await self._sync_index(entry.id)
        if taught:
            # T1b: the turns kept for native replay whose context carried what the undone turns taught, at rest
            from server.orchestrator import turn_replay
            await turn_replay.forget(self.db, entries=[entry.id for entry, _ in taught])

        def undone(source) -> bool:
            ref = source.source_ref or {}
            return ref.get("conversation_id") == conversation_id and (
                ref.get("message_id") in message_ids or ref.get("run_id") in run_ids)
        for entry, _sources in trimmed:
            of = select(MemorySource).where(MemorySource.entry_id == entry.id)
            # Words an undone turn put in an older note's place: the older ones are in effect again.
            while entry.status == "active" and (backing := (await self.db.scalars(of.where(
                    MemorySource.revision_id == entry.current_revision_id))).all()) and all(map(undone, backing)) and (
                    await self._put_back(entry)):
                from server.orchestrator import turn_replay
                await turn_replay.forget(self.db, entries=[entry.id])
            for source in (await self.db.scalars(of)).all():
                if undone(source):
                    await self.db.delete(source)
        await self.db.flush()
        return len(taught)

    async def _summaries_that_may_hold(self, entry_id: str, origins: set[tuple[str, str]]) -> list[int]:
        """B7: the ids of the summaries a deleted memory may have reached. A conversation's history reaches its whole
        parent tree (`ConversationContext.parent_id`: a side chat reads its parent's summary and messages, a
        sub-session's or side chat's result is brought back), so the unit is the tree. A summary is cleared when
        (a) a context receipt anywhere in its tree cites the entry: that turn's memory block or recall carried it;
        (b) the entry came from its tree: `origins` are its sources' (kind, id) pairs (conversation, message, task,
            run), whose messages are suppressed from now on, but a summary may have folded them in already;
        (c) its tree has a message older than the first receipt ever written: that history can't be vouched for; or
        (d) its history called a tool that brings other conversations' words in with no receipt to cite them
            (CARRIER_TOOLS, from the runs' recorded steps), or has a run never finished, whose steps were not recorded.
        When (a), (b) or (d) involves a conversation since deleted, or a sub-session one let live on as a chat, every
        summary is cleared, as before B7: a deleted conversation keeps no link to those sub-sessions.
        Receipts are written by the memory block and `recall` before the model call (`personal_context.record`), and
        by the tool answers that hand stored memory back (`personal_context.record_returned`: memory_note's listing,
        remember landing on an existing entry); receipts are never pruned. A no-memory or temporary context writes
        no memory receipt, so those answers must carry no memory there (memory_note's listing, privacy fix A). A tree
        with none of (a)-(d) keeps its summaries."""
        from server.db.models import ContextReceiptRecord, ConversationContext
        summaries = (await self.db.execute(select(ArslanSummary.id, ArslanSummary.conversation_id))).all()
        if not summaries:
            return []
        rows = (await self.db.execute(select(ConversationContext.id, ConversationContext.parent_id,
                                             ConversationContext.kind))).all()
        links = {conversation_id: parent for conversation_id, parent, _ in rows}
        tombstones = {conversation_id for conversation_id, _, kind in rows if kind == "deleted"}

        def root(conversation_id: str) -> str:
            seen = {conversation_id}
            while (parent := links.get(conversation_id)) and parent not in seen:   # a cycle ends the walk
                seen.add(parent)
                conversation_id = parent
            return conversation_id

        cited = (await self.db.execute(text(
            "SELECT DISTINCT r.conversation_id FROM context_receipts r, json_each(r.receipt, '$.used') u "
            "WHERE json_extract(u.value, '$.kind') = 'memory' AND json_extract(u.value, '$.id') = :entry"),
            {"entry": entry_id})).scalars().all()
        reached = set(cited)
        ids = {kind: [value for key, value in origins if key == kind]
               for kind in ("conversation_id", "message_id", "task_id", "run_id")}
        reached |= set(ids["conversation_id"])
        numbers = {kind: [int(value) for value in ids[kind] if value.isdigit()] for kind in ("message_id", "run_id")}
        if numbers["message_id"] or numbers["run_id"]:          # a run id may be a runs.id, kept on its messages
            reached |= set((await self.db.execute(select(ArslanMessage.conversation_id).where(or_(
                ArslanMessage.id.in_(numbers["message_id"]), ArslanMessage.run_id.in_(numbers["run_id"]))))).scalars())
        if ids["task_id"] or ids["run_id"]:
            reached |= set((await self.db.execute(select(ContextReceiptRecord.conversation_id).where(
                or_(ContextReceiptRecord.task_id.in_(ids["task_id"]),
                    ContextReceiptRecord.run_id.in_(ids["run_id"]))))).scalars())
        # (d) A run never finished has no recorded steps: still recording, or reaped at the next start ('interrupted',
        # run_reaper), whose partial output a resumed task reads.
        carried = (await self.db.execute(text(
            "SELECT DISTINCT r.conversation_id FROM runs r WHERE r.status IN ('recording', 'interrupted') OR EXISTS "
            "(SELECT 1 FROM run_steps s WHERE s.run_id = r.id AND s.kind = 'tool_call' AND "
            f"json_extract(s.ref, '$.tool') IN ({', '.join(repr(tool) for tool in CARRIER_TOOLS)}))"))).scalars().all()
        # A deleted conversation keeps no link to the sub-sessions it let live on as chats (`sub_sessions._promote`
        # clears their parent_id; the tombstone, its own): which of them its history reached can't be told. So when
        # what reached the entry, or carried other words in, is a deleted conversation, or a sub-session left a chat
        # by one (its root still has the `sub-` id it was made with: a sibling may share its history through the
        # deleted parent), every summary is cleared, as before B7.
        from server.services.sub_sessions import CHILD_PREFIX
        involved = set(reached) | set(carried)
        if involved & tombstones or any(root(c).startswith(CHILD_PREFIX) and links.get(root(c)) is None
                                        for c in involved):
            return [identity for identity, _ in summaries]
        touched = {root(conversation_id) for conversation_id in involved}
        floor = await self.db.scalar(select(func.min(ContextReceiptRecord.created_at)))
        if floor is None:
            return [identity for identity, _ in summaries]      # no receipt was ever written: nothing is vouched for
        oldest = (await self.db.execute(select(ArslanMessage.conversation_id, func.min(ArslanMessage.timestamp))
                                        .group_by(ArslanMessage.conversation_id))).all()
        for conversation_id, first in oldest:
            if first is None or first < floor:
                touched.add(root(conversation_id))
        return [identity for identity, conversation_id in summaries if root(conversation_id) in touched]

