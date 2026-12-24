"""Companion persistence, registered through server.db.models.

Legacy personal-memory tables remain recovery inputs until the unified service
switch is verified. These tables never contain connection credential values.
"""
from datetime import datetime

from sqlalchemy import (
    JSON, CheckConstraint, Column, DateTime, Float, ForeignKey, ForeignKeyConstraint,
    Boolean, Integer, String, Text, UniqueConstraint,
)

from server.db.base import Base


class ConversationContext(Base):
    __tablename__ = "conversation_contexts"
    __table_args__ = (CheckConstraint("version > 0", name="ck_conversation_context_version"),)
    id = Column(String(100), primary_key=True)
    owner_id = Column(String(100), nullable=False, default="local")
    project_id = Column(String(36), ForeignKey("projects.id"), nullable=True)
    no_memory = Column(Boolean, nullable=False, default=False)
    no_learning = Column(Boolean, nullable=False, default=False)
    temporary = Column(Boolean, nullable=False, default=False)
    # v0.1.67: the dialog that set these two is gone. `allow_sensitive` decides nothing now (one switch in Settings does:
    # settings_service.sensitive_memory_allowed). `cloud_memory_allowed` still opens a project's materials to a cloud
    # model (knowledge, turn_replay), lets a run be learned from (run_recorder), and in a conversation that had it on
    # still lets a cloud model see normal entries with "Remember me" off (personal_context.cloud_memory_effective).
    # DELETE-BY: v0.1.69, both columns and what reads them (the four above, task_context, task_service,
    # task_repository, task_restore, goal_command, sub_sessions.INHERITANCE, memory_restore, api/companion). The user decided
    # on 2026-12-24 (#1378): putting materials in a project opens them to its conversations, cloud models included.
    cloud_memory_allowed = Column(Boolean, nullable=False, default=False)
    allow_sensitive = Column(Boolean, nullable=False, default=False)
    # 0071 (Q1, SUB): what the conversation is, stored (`quick`, `chat`; SUB adds `sub`). NULL reads as
    # today, worked out on each read. `parent_id`: SUB's link to the conversation that started it.
    kind = Column(String(20), nullable=True)
    parent_id = Column(String(100), nullable=True)
    # 0078 (Q1 #3): a quick question turned into a chat learns only from the messages after this one; so does a
    # conversation after a message that went to the memory import card (CAP8b). NULL is every other conversation
    # (all of its messages).
    learns_after_message_id = Column(Integer, nullable=True)
    # 0079 (SB1-2): pinned to the top of the sidebar. Set only by PUT /conversations/{id}/pin, never by the
    # context PUT, and never bumps `version`.
    pinned = Column(Boolean, nullable=False, default=False, server_default="0")
    # 0091 (SUB5a): what a sub-session owes its parent, kept for a restart (`sub_sessions.WORKING` and its siblings).
    # NULL: nothing owed (summed up, dropped, or not a sub-session).
    sub_state = Column(String(20), nullable=True)
    # 0098 (S5a): this conversation's permission mode (`permissions.MODES`; NULL = the default) and what plan's "Start"
    # goes back to. Set only by PUT /conversations/{id}/permission-mode and its /start, never by the context PUT.
    permission_mode = Column(String(20), nullable=True)
    previous_mode = Column(String(20), nullable=True)
    # 0101 (SIDE-1): a side chat's branch, the parent's message it reads up to, and whether it started as having read
    # outside content (NULL counts as yes). Written once, when it is made (`side_chats.create`); NULL on any other row.
    branch_message_id = Column(Integer, nullable=True)
    outside_at_start = Column(Boolean, nullable=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ContextReceiptRecord(Base):
    __tablename__ = "context_receipts"
    id = Column(String(36), primary_key=True)
    owner_id = Column(String(100), nullable=False, default="local")
    conversation_id = Column(String(100), nullable=False, index=True)
    task_id = Column(String(100), nullable=False, index=True)
    run_id = Column(String(100), nullable=False, index=True)
    receipt = Column(JSON, nullable=False)  # IDs/revisions, reason codes, estimates and request counters; no bodies.
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_project_version"),
        CheckConstraint("status IN ('active','archived')", name="ck_project_status"),
    )
    id = Column(String(36), primary_key=True)
    owner_id = Column(String(100), nullable=False, default="local")
    name = Column(String(200), nullable=False)
    kind = Column(String(30), nullable=False, default="general")
    summary = Column(Text, nullable=False, default="")
    workspace_ref = Column(String(200), nullable=True)
    collection_ids = Column(JSON, nullable=False, default=list)
    app_binding = Column(JSON, nullable=True)
    status = Column(String(20), nullable=False, default="active")
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    # 0.1.56 projects in two layers. Nullable, so migration 0063 only adds columns; NONE of
    # these writes bump `version` (a version bump fails every task pinned to the project).
    template = Column(String(30), nullable=True)
    finish_line = Column(Text, nullable=True)
    stage = Column(String(20), nullable=True)            # idea | active | done | dropped (NULL = idea)
    paused = Column(Boolean, nullable=True)
    done_at = Column(DateTime, nullable=True)
    plan_version = Column(Integer, nullable=True)        # the plan's own optimistic version


class ProjectLevel(Base):
    """One level of a project's plan (0.1.56). Its band says which board column it counts for."""
    __tablename__ = "project_levels"
    __table_args__ = (
        CheckConstraint("band IN ('shaping','doing','done')", name="ck_project_level_band"),
        CheckConstraint("state IN ('todo','current','cleared')", name="ck_project_level_state"),
    )
    id = Column(String(36), primary_key=True)
    project_id = Column(String(36), ForeignKey("projects.id"), nullable=False, index=True)
    position = Column(Integer, nullable=False)
    name = Column(String(120), nullable=False)
    description = Column(String(300), nullable=False, default="")
    band = Column(String(10), nullable=False)
    clear_condition = Column(String(400), nullable=False, default="")
    state = Column(String(10), nullable=False, default="todo")
    started_at = Column(DateTime, nullable=True)
    cleared_at = Column(DateTime, nullable=True)


class ProjectCheckpoint(Base):
    """A checkpoint inside a level; `expects` says what evidence ticks it by itself."""
    __tablename__ = "project_checkpoints"
    __table_args__ = (
        CheckConstraint("state IN ('todo','done')", name="ck_project_checkpoint_state"),
    )
    id = Column(String(36), primary_key=True)
    level_id = Column(String(36), ForeignKey("project_levels.id"), nullable=False, index=True)
    position = Column(Integer, nullable=False)
    text = Column(String(200), nullable=False)
    expects = Column(JSON, nullable=True)
    state = Column(String(10), nullable=False, default="todo")
    progress = Column(String(40), nullable=True)
    evidence = Column(JSON, nullable=True)
    done_at = Column(DateTime, nullable=True)
    done_by = Column(String(10), nullable=True)          # user | arslan


class ProjectEvent(Base):
    """What happened to a project's plan: ticks, proposals and their outcome, advances,
    plan changes, stage changes. Arslan's own entries are what "Arslan 最近做的" lists and
    what Undo reverses."""
    __tablename__ = "project_events"
    __table_args__ = (
        CheckConstraint("kind IN ('tick','untick','proposal','advance','plan_change','plan_proposal','stage','activity','handoff','retro')",
                        name="ck_project_event_kind"),
        CheckConstraint("actor IN ('user','arslan')", name="ck_project_event_actor"),
    )
    id = Column(String(36), primary_key=True)
    project_id = Column(String(36), ForeignKey("projects.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)
    actor = Column(String(10), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    outcome = Column(String(10), nullable=True)          # proposals: accepted|declined|undone|stale; others: undone
    undo_of = Column(String(36), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)


class MemoryEntry(Base):
    __tablename__ = "memory_entries"
    __table_args__ = (
        CheckConstraint("kind IN ('preference','project_fact','style_rule','experience')", name="ck_memory_kind"),
        # No 'expert' since C7c-5c. An upgraded install keeps its old CHECK (no rebuild: memory_entries has
        # NO ACTION children); 0103's memory_entries_scope_retired_* triggers refuse the scope there.
        CheckConstraint("scope_kind IN ('global','project','domain','task')", name="ck_memory_scope"),
        CheckConstraint("(scope_kind = 'global' AND scope_id IS NULL) OR "
                        "(scope_kind != 'global' AND scope_id IS NOT NULL)", name="ck_memory_scope_id"),
        CheckConstraint("status IN ('proposed','active','paused','superseded','expired','deleted','quarantined')",
                        name="ck_memory_status"),
        CheckConstraint("sensitivity IN ('normal','sensitive','unknown','secret')", name="ck_memory_sensitivity"),
        CheckConstraint("use_policy IN ('local_only','cloud_allowed','never')", name="ck_memory_use"),
        CheckConstraint("version > 0", name="ck_memory_version"),
        ForeignKeyConstraint(
            ["id", "current_revision_id"], ["memory_revisions.entry_id", "memory_revisions.id"],
            name="fk_memory_current_revision", deferrable=True, initially="DEFERRED",
        ),
    )
    id = Column(String(36), primary_key=True)
    owner_id = Column(String(100), nullable=False, default="local", index=True)
    kind = Column(String(30), nullable=False)
    scope_kind = Column(String(20), nullable=False, index=True)
    scope_id = Column(String(100), nullable=True, index=True)
    status = Column(String(20), nullable=False, index=True)
    current_revision_id = Column(String(36), nullable=False)
    normalized_hash = Column(String(64), nullable=True, index=True)
    dedup_key = Column(String(64), nullable=True, unique=True)
    version = Column(Integer, nullable=False, default=1)
    sensitivity = Column(String(20), nullable=False, default="unknown")
    use_policy = Column(String(20), nullable=False, default="local_only")
    confidence = Column(Float, nullable=True)
    confirmation_kind = Column(String(30), nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    valid_from = Column(DateTime, nullable=True)
    review_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    superseded_by = Column(String(36), ForeignKey("memory_entries.id"), nullable=True)
    # 0112: the version this note had when that upgrade step put it back in use. The mark holds while `version` is still
    # that one, so an edit, a replacement or a pause ends it. Written by that step; cleared by the user's "Keep all" only.
    brought_back = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class MemoryRevision(Base):
    __tablename__ = "memory_revisions"
    __table_args__ = (
        UniqueConstraint("entry_id", "version", name="uq_memory_revision_version"),
        UniqueConstraint("entry_id", "id", name="uq_memory_revision_identity"),
        CheckConstraint("version > 0", name="ck_memory_revision_version"),
    )
    id = Column(String(36), primary_key=True)
    entry_id = Column(String(36), ForeignKey("memory_entries.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    content = Column(Text, nullable=True)  # NULL only for erased/restricted revisions.
    structured_value = Column(JSON, nullable=True)
    previous_version = Column(Integer, nullable=True)
    change_reason = Column(String(100), nullable=False)
    # 0113: whose words `content` is. "owner": the user typed it, or it was noticed in what they typed. "arslan":
    # Arslan wrote it, also when the user said yes to it. NULL: not known, which counts as not theirs. No default
    # here: a store from before 0113 is written to before its migrations (memory_restore).
    origin = Column(String(10), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class MemoryRead(Base):
    """0113: one row per successful reading of the user's messages for notes (turn_facts): the newest one it covered.
    The newest row is the conversation's mark (`memory_history.read_to`); an undo removes the undone turns' rows, so
    the mark is again where it was before them. `passed`: this message was said while learning was off, so it was not
    read and never is, not even as context."""
    __tablename__ = "memory_reads"
    conversation_id = Column(String(100), primary_key=True)
    read_to = Column(Integer, primary_key=True, autoincrement=False)
    passed = Column(Boolean, nullable=False, default=False, server_default="0")


class MemorySource(Base):
    __tablename__ = "memory_sources"
    __table_args__ = (
        ForeignKeyConstraint(["entry_id", "revision_id"],
                             ["memory_revisions.entry_id", "memory_revisions.id"]),
    )
    id = Column(String(36), primary_key=True)
    entry_id = Column(String(36), nullable=False, index=True)
    revision_id = Column(String(36), nullable=False)
    source_kind = Column(String(30), nullable=False)
    source_ref = Column(JSON, nullable=False)
    locator = Column(String(500), nullable=True)
    author = Column(String(30), nullable=False, default="unknown")
    observed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class MemoryStoreState(Base):
    __tablename__ = "memory_store_state"
    id = Column(Integer, primary_key=True)
    instance_id = Column(String(36), nullable=False, unique=True)
    phase = Column(String(20), nullable=False, default="prepared")
    deletion_epoch = Column(Integer, nullable=False, default=0)
    digest_key = Column(String(64), nullable=False)  # Local tombstone HMAC key; never context.
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class MemoryDeletion(Base):
    __tablename__ = "memory_deletions"
    __table_args__ = (UniqueConstraint("instance_id", "content_digest", "scope_kind", "scope_key"),)
    id = Column(String(36), primary_key=True)
    instance_id = Column(String(36), nullable=False)
    entry_id = Column(String(36), nullable=False)
    epoch = Column(Integer, nullable=False)
    content_digest = Column(String(64), nullable=False)
    scope_kind = Column(String(20), nullable=False)
    scope_key = Column(String(100), nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class MemoryMigrationReport(Base):
    __tablename__ = "memory_migration_reports"
    id = Column(Integer, primary_key=True)
    source_version = Column(String(20), nullable=False)
    summary = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class MemorySuppression(Base):
    """Deleted source may remain in history but must not seed memory again. Three kinds are no source of an entry:
    `sent_before` (memory_history.mark_sent_before), `stored_by_a_delete` (sent_since_every_delete: `source_id` is the
    newest message there was) and `undone_words` (turn_undo: `source_id` is a keyed digest of an
    undone message's words, `entry_id` its conversation, `cutoff_at` when it was said)."""
    __tablename__ = "memory_suppressions"
    source_kind = Column(String(30), primary_key=True)
    source_id = Column(String(100), primary_key=True)
    entry_id = Column(String(36), primary_key=True)
    cutoff_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
