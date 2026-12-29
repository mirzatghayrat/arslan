"""SQLAlchemy ORM models for the Arslan server."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import validates

from server.db.base import Base


def _clean_name(value, limit: int):
    """v0.1.64 UNI1 (#526 review 4): a name an outside source can set (a skill's name and description, an MCP
    server's label, a capability source's name) goes through the one name cleaner at every write, a constructor
    or an attribute set, whichever code writes it, so what is stored is what shows. `limit` is the column's, or
    for a Text column a bound above what any writer keeps. Bulk `update()` statements skip validators: none
    writes these columns (tests/server/test_uni1a_names_and_bodies.py). Stored rows from before: 0082."""
    if value is None:
        return None
    from server.orchestrator import untrusted
    return untrusted.clean_name(value, limit)


class DistilledSession(Base):
    """Idempotency marker: a (conversation, spawn) pair already distilled into prefs."""

    __tablename__ = "distilled_sessions"
    __table_args__ = (UniqueConstraint("conversation_id", "spawn_id", name="uq_distilled_conv_spawn"),)

    id = Column(Integer, primary_key=True)
    conversation_id = Column(String(50), nullable=False, index=True)
    spawn_id = Column(Integer, nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow)
    # NULL = a normal distillation marker. "curation_gave_up" = the background sweep
    # permanently abandoned this pair after repeated failures.
    # Nothing writes either any more: distill_service stopped writing markers with the
    # memory v2 path (C2a-2a), and the sweep was deleted in C8-3 (v0.1.63). Old rows
    # stay; deleting a conversation still purges them.
    # DELETE-BY: v0.1.70, with this table (the "review every N turns" card retires it; v0.1.66: that card hasn't
    # landed). Re-dated 2026-12-14 (owner): the "review every N turns" card not met (it is unscheduled).
    reason = Column(String(30), nullable=True)


class Setting(Base):
    """Settings as key/value text. 0070 (v0.1.63): a stored shell_confirm_policy of ask_risky moved to ask_all once.
    0086 (v0.1.64 ROUTE1): the routing strategy and the old model-role pins were cleared once.
    0095 (v0.1.64 ASK1-a): writes no policy; sets shell_policy_switch_notice once where the stored policy isn't ask_risky.
    0097 (v0.1.64 ASK1-b): sets scheduled_commands_note to pending once on an existing install."""
    __tablename__ = "settings"

    key = Column(String(100), primary_key=True)
    value = Column(Text, nullable=False)


class ArslanMessage(Base):
    """The orchestrator conversation (Layer 1). display != memory at the row level."""

    __tablename__ = "arslan_messages"
    # An id is never handed out twice (0069, v0.1.63 S3b): undoing a turn deletes the newest rows, and the
    # phone, the window's resume and summaries remember ids.
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    conversation_id = Column(String(50), nullable=False, index=True)
    role = Column(String(20), nullable=False)  # "user" | "arslan" | "spawn_summary"
    content = Column(Text, nullable=False)          # CONTEXT copy fed to Arslan's LLM
    display_content = Column(Text, nullable=True)   # DISPLAY copy rendered in the UI (full spawn output)
    # C7c-5b (v0.1.64): no foreign key in the model since the Spawn model went; an upgraded install keeps the
    # old REFERENCES in its table text until C7c-5c. Always NULL from then on (it is in the history row).
    spawn_id = Column(Integer, nullable=True)
    run_id = Column(Integer, ForeignKey("runs.id", ondelete="SET NULL"), nullable=True)
    timestamp = Column(DateTime, default=datetime.utcnow)
    # 0.1.42: set on a background job's result message — done|partial|blocked|stopped.
    job_outcome = Column(String(20), nullable=True)
    # Mobile bridge: "phone" for a user message forwarded from a paired iPhone; NULL = the window. NET-a: "brief" for a
    # sub-session's brief, the commander's words in the user's role (sub_sessions.BRIEF_SOURCE). SIDE-2: "side_back" for
    # a side chat's reply brought back carrying outside content, or a site only a tool named there (side_chats.BACK_SOURCE).
    source = Column(String(20), nullable=True)
    # 0114: how a message of the user's came in, as its client reported it (ws/protocol.came_in): "typed", "pasted",
    # "spoken", or "mixed" (his words around text that was pasted or that the app put there). NULL: not known (older
    # rows, clients that don't say, text that isn't the user's): counts as pasted for a note or a project's progress; a
    # site it names outside a quoted line still counts as the user's (`whose_words`, net_policy). It is about the text
    # he sent; `content` starts with that text, and only the names of pictures sent along follow it (a file's text isn't
    # stored).
    came_in = Column(String(10), nullable=True)
    # 0114: with "mixed", where the text that isn't his is: [[start, end], ...] as JSON, in characters (code points) of
    # that text. None there: not known where. All of what he sent, when pictures' lines follow it: "pasted", or not known where.
    pasted_at = Column(Text, nullable=True)
    # T1 (0108): on an answer, what its turn's tool calls returned, as the model was shown it (turn_tools.results,
    # JSON, capped per result and per turn). The history replays it while the conversation fits; compaction drops it
    # for the turns it folds (memory.maybe_compact). NULL: no calls, a row from before 0108, or folded.
    tool_results = Column(Text, nullable=True)
    # T1b (0108): on an answer, its turn's messages as the provider got them (server/orchestrator/turn_replay.py, JSON),
    # replayed byte for byte to the same endpoint and model; dropped with tool_results when compaction folds the turn.
    native_turn = Column(Text, nullable=True)
    # T1b (0108): that turn's receipt alone (turn_replay.turn_receipt: ids, versions, hashes; no text), which a deleted
    # memory or practice is matched against (turn_replay.forget) without reading the stored messages.
    # Set together with native_turn, only through turn_replay.stored_columns (memory.add_message's Core insert skips
    # ORM hooks); every other write clears both.
    native_receipt = Column(Text, nullable=True)
    # 0110: set only on the notice of a background command's end (background_tasks._post): the program's own record of it
    # (JSON: task, command, state, exit_code, stopped_by, ran_s, log) which the window draws as one quiet line. NULL on
    # every other row, and on notices from before 0110. Display only: `content`, what the model reads, never changes.
    background_end = Column(Text, nullable=True)


class ArslanSummary(Base):
    """Rolling compaction summary of older working memory."""

    __tablename__ = "arslan_summaries"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(String(50), nullable=False, index=True)
    summary = Column(Text, nullable=False)
    up_to_message_id = Column(Integer, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Toolset(Base):
    """Registry: a named executable tool group (a spawn's 'interface')."""

    __tablename__ = "toolsets"

    key = Column(String(50), primary_key=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=False)
    tier = Column(String(20), nullable=False)    # "safe" | "orchestrator"
    status = Column(String(20), nullable=False, default="registered")
    # "wired" | "registered" | "absorbed" | "infeasible"
    backend_note = Column(Text, nullable=True)


class Tool(Base):
    """Registry: one tool inside a toolset; READ/WRITE splits live at this level."""

    __tablename__ = "tools"

    key = Column(String(50), primary_key=True)
    toolset_key = Column(
        String(50), ForeignKey("toolsets.key", ondelete="CASCADE"), nullable=False, index=True
    )
    description = Column(Text, nullable=False)
    tier = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False, default="registered")
    input_schema = Column(JSON, default=dict)
    external_name = Column(String(120), nullable=True)   # original MCP tool name (NULL for built-ins)
    host_enabled = Column(Boolean, nullable=False, default=False, server_default="0")  # Arslan (host) may use this MCP tool
    # 0.1.61 §B4: the hints the MCP server declared. None is SQL NULL, never the JSON text 'null'.
    annotations = Column(JSON(none_as_null=True), nullable=True)


class SkillPack(Base):
    """Registry: SKILL.md-style capability pack (technique, not execution)."""

    __tablename__ = "skill_packs"

    key = Column(String(60), primary_key=True)
    name = Column(String(100), nullable=False)
    category = Column(String(40), nullable=False)
    description = Column(Text, nullable=False)
    tier = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False, default="registered")
    body = Column(Text, nullable=True)
    # 0.1.55 §14: the user's switch. Off = not in the index the model sees, read_skill refuses.
    enabled = Column(Boolean, nullable=False, default=True, server_default="1")
    # 0.1.57 §5.2: the capability source it was installed from (pinned commit + checksums).
    source_id = Column(String(36), nullable=True)

    @validates("name", "description")
    def _clean(self, field, value):
        return _clean_name(value, 100 if field == "name" else 2000)


class MCPServer(Base):
    __tablename__ = "mcp_servers"

    id = Column(Integer, primary_key=True)
    label = Column(String(80), nullable=False)
    transport = Column(String(20), nullable=False, default="stdio")
    command = Column(String(255), nullable=False)
    args = Column(JSON, nullable=False, default=list)
    env = Column(Text, nullable=True)                    # encrypted JSON string (dict[str,str])
    # SEC1 (migration 0081): the values behind `${NAME}` placeholders in url/args, encrypted JSON like env.
    secrets = Column(Text, nullable=True)
    url = Column(String(500), nullable=True)   # streamable-HTTP endpoint (transport="http")
    status = Column(String(20), nullable=False, default="registered")  # legacy, kept in step with `state` until PR 8: registered|connecting|connected|error
    # Server-level host consent (user ruling 2026-08-18): connect is the human
    # act; every discovered tool of an allowed server reaches Arslan's loop.
    host_allowed = Column(Boolean, nullable=False, default=True, server_default="1")
    last_error = Column(Text, nullable=True)
    last_checked_at = Column(DateTime, nullable=True)    # PB-4: last on-demand health probe
    health_status = Column(String(20), nullable=True)    # PB-4: ok|failing|NULL=never checked
    created_at = Column(DateTime, default=datetime.utcnow)
    # 0.1.57 §5.3: set for servers Arslan installed — {root, folders, network, read}: the
    # seatbelt profile it is started under. NULL = started as before (hand-added servers).
    sandbox = Column(JSON, nullable=True)
    # 0.1.61 §B1: one state per server — off|starting|ready|failed|needs_auth|parked. Written only
    # by server/mcp/supervisor.py (`_set`); `status`/`health_status` follow it for the old UI.
    state = Column(String(20), nullable=False, default="starting", server_default="starting")
    state_at = Column(DateTime, nullable=True)
    last_ok_at = Column(DateTime, nullable=True)
    next_retry_at = Column(DateTime, nullable=True)
    fail_count = Column(Integer, nullable=False, default=0, server_default="0")

    @validates("label")
    def _clean(self, field, value):
        return _clean_name(value, 80)


class CapabilitySource(Base):
    """0.1.57 §5.4 the dossier of one capability Arslan proposed or installed: where it came
    from, the license as read at the source, the pinned version and checksums, how it runs,
    what it may touch, and what the scan and the first test said."""
    __tablename__ = "capability_sources"
    __table_args__ = (
        CheckConstraint("kind IN ('mcp','skill','plugin')", name="ck_capability_source_kind"),
        CheckConstraint("state IN ('proposed','installed','failed','removed')", name="ck_capability_source_state"),
    )
    id = Column(String(36), primary_key=True)
    owner_id = Column(String(100), nullable=False, default="local")
    kind = Column(String(10), nullable=False)
    name = Column(String(120), nullable=False)
    candidate_id = Column(String(300), nullable=False)
    source_url = Column(String(500), nullable=True)
    repo = Column(String(200), nullable=True)
    version = Column(String(80), nullable=True)
    commit_sha = Column(String(64), nullable=True)
    artifact_sha256 = Column(String(64), nullable=True)
    lock_sha256 = Column(String(64), nullable=True)
    license_spdx = Column(String(40), nullable=True)
    license_path = Column(String(300), nullable=True)
    stars = Column(Integer, nullable=True)
    pushed_days = Column(Integer, nullable=True)
    checked_at = Column(DateTime, nullable=True)
    runtime = Column(String(10), nullable=True)            # uv | node | mcpb | remote | skill
    needs = Column(JSON, nullable=False, default=dict)     # {keys:[...], network}
    grants = Column(JSON, nullable=False, default=dict)    # {folders:[...], network: bool}
    scan = Column(JSON, nullable=True)
    test = Column(JSON, nullable=True)
    files = Column(JSON, nullable=True)                    # skills: {path: sha256}
    candidate = Column(JSON, nullable=True)                # the search result it came from (start arguments)
    state = Column(String(12), nullable=False, default="proposed")
    error = Column(Text, nullable=True)
    mcp_server_id = Column(Integer, nullable=True)
    skill_key = Column(String(60), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    installed_at = Column(DateTime, nullable=True)

    @validates("name")
    def _clean(self, field, value):
        return _clean_name(value, 120)


class ProviderConfig(Base):
    """Multi-key BYOK provider configuration (one row per configured LLM provider key)."""

    __tablename__ = "provider_configs"

    id = Column(Integer, primary_key=True)
    label = Column(String(80), nullable=False)
    provider = Column(String(40), nullable=False)   # catalog key
    model = Column(String(120), nullable=False)
    base_url = Column(String(255), nullable=True)
    api_key = Column(Text, nullable=False)           # encrypted
    is_primary = Column(Boolean, nullable=False, default=False)
    last_health = Column(String(20), nullable=True)      # ok|failed|NULL=never tested (writer: record_test_verdict)
    last_health_at = Column(DateTime, nullable=True)     # when that test ran
    last_health_detail = Column(Text, nullable=True)     # human-readable reason when failed
    created_at = Column(DateTime, default=datetime.utcnow)


class ConversationModel(Base):
    """0.1.58 §6: the model one conversation runs on (any model its provider config offers).
    No row = the default (the primary config and its model)."""

    __tablename__ = "conversation_models"

    conversation_id = Column(String(100), primary_key=True)
    config_id = Column(Integer, ForeignKey("provider_configs.id", ondelete="CASCADE"), nullable=False)
    model = Column(String(200), nullable=False)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class PermissionRule(Base):
    """0.1.61 §A5: a standing answer ("Always"): this kind of boundary, this target, no card."""

    __tablename__ = "permission_rules"
    # AUTOINCREMENT: the ledger keeps `rule_id` as a plain number, so an id is never given out twice.
    __table_args__ = (UniqueConstraint("kind", "target"), {"sqlite_autoincrement": True})

    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String(30), nullable=False)
    target = Column(Text, nullable=False)
    label = Column(Text, nullable=False, default="")
    created_from = Column(String(80), nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True)
    use_count = Column(Integer, nullable=False, default=0)
    #: v0.1.66 (0106): the conversation the "Always" was given in, which Remembered answers shows; None before 0106.
    conversation_id = Column(String(100), nullable=True)


class PermissionGrant(Base):
    """0.1.61 §A5: an answer for one task (task_id = the turn or job) or one conversation
    (task_id = ""). A job started from the conversation reads its conversation grants."""

    __tablename__ = "permission_grants"
    # AUTOINCREMENT, as for the rules: the ledger keeps `grant_id`.
    __table_args__ = (UniqueConstraint("conversation_id", "task_id", "kind", "target"),
                      {"sqlite_autoincrement": True})

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(100), nullable=False, index=True)
    task_id = Column(String(100), nullable=False, default="")
    kind = Column(String(30), nullable=False)
    target = Column(Text, nullable=False)
    call_id = Column(String(64), nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ApprovalEvent(Base):
    """0.1.61 §A8: one decision that crossed a boundary — who decided, how, how long the card
    waited. The number this round is judged by (cards per task) comes from here."""

    __tablename__ = "approval_events"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    conversation_id = Column(String(100), nullable=True, index=True)
    job_id = Column(String(100), nullable=True)
    run_id = Column(String(100), nullable=True)
    kind = Column(String(30), nullable=False)
    target = Column(Text, nullable=False)
    detail = Column(Text, nullable=False, default="")
    extra = Column(JSON, nullable=True)
    mode = Column(String(20), nullable=False)
    # floor | mode | rule | grant | reviewer | user | expired | policy (§A8), and "away": a card
    # that never opened because an earlier one of its job or turn went unanswered — an expiry
    # (decision "expired"), listed in the Inbox with a policy refusal (permission_store.NOT_ASKED).
    # The butler's records (spec 2026-12-23, 3.1): the row is there from the card's opening ("open", "open"), and the
    # answer or the expiry fills it in. A card that got neither is "stopped", by "turn_stopped" (its turn or job ended
    # first), "server_stopped" (closed at the next start) or "failed" (its answer couldn't be stored: nothing ran, except
    # after a card to install a capability, to save a skill or to import memories, whose answer stands without its row).
    # No reader counts or shows an open or a stopped row (`permission_store.settled`).
    # `created_at` is the opening while it is open, then the moment it ended; `wait_ms` before that it opened.
    decided_by = Column(String(20), nullable=False)
    decision = Column(String(10), nullable=False)       # allow | deny | expired; open | stopped
    scope = Column(String(20), nullable=True)
    rule_id = Column(Integer, nullable=True)
    grant_id = Column(Integer, nullable=True)
    reviewer = Column(JSON, nullable=True)
    wait_ms = Column(Integer, nullable=True)


def _plain(column: str, longest: int) -> CheckConstraint:
    """SQLite keeps any text in a VARCHAR(20). This holds a column to an id, a version or a code: no spaces, no more."""
    return CheckConstraint(f"{column} IS NULL OR (length({column}) <= {longest} AND {column} NOT GLOB "
                           "'*[^A-Za-z0-9._:-]*')", name=f"ck_app_events_{column}")


class AppEvent(Base):
    """What happened to the app itself (spec 2026-12-23-butler, 3.1): records only, written by `app_events`, whose
    lists say which kinds and words there are. No column can hold a sentence (tests/server/test_app_events.py reads
    the schema): never add one that can."""

    __tablename__ = "app_events"
    __table_args__ = (_plain("kind", 20), _plain("conversation_id", 100), _plain("ref", 100), _plain("word", 20),
                      _plain("version", 32), _plain("version_before", 32), {"sqlite_autoincrement": True})

    id = Column(Integer, primary_key=True, autoincrement=True)
    at = Column(DateTime, nullable=False, index=True)
    kind = Column(String(20), nullable=False)
    conversation_id = Column(String(100), nullable=True, index=True)
    # The job's, the command's or the notification's id; of a server start, the id macOS gives each start of the Mac.
    ref = Column(String(100), nullable=True, index=True)
    word = Column(String(20), nullable=True)
    version = Column(String(32), nullable=True)
    version_before = Column(String(32), nullable=True)      # of a server start: the version that ran before
    until = Column(DateTime, nullable=True)                 # of a sleep: when the Mac woke
    mac_started = Column(Boolean, nullable=True)            # of a server start: the Mac was started since the last one


class ModelCatalogCache(Base):
    """P2: cached dynamic model list per provider config (Settings-only surface).

    ``models`` is a JSON array string of ModelInfo dicts; ``fingerprint`` binds the
    cache to the exact (provider, base_url, api_key) it was fetched with so editing
    the config invalidates it. Never read from the chat path (round iron rule).
    """

    __tablename__ = "model_catalog_cache"

    id = Column(Integer, primary_key=True)
    provider_config_id = Column(
        Integer, ForeignKey("provider_configs.id", ondelete="CASCADE"),
        nullable=False, unique=True)
    fingerprint = Column(String(40), nullable=False)
    fetched_at = Column(DateTime, nullable=False)
    models = Column(Text, nullable=False)


class Run(Base):
    """One route→dispatch turn, recorded for replay + evaluation."""

    __tablename__ = "runs"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(String(50), nullable=False, index=True)
    # The run's label: "Arslan", or what started it (host_run's "Browser preview"). An upgraded install's table
    # still has the historic `spawn_id`, `overall_score` and `overall_badge` columns (NULL on every run written
    # since C7c-5a/0103); no code reads or writes them since v0.1.67. Their `run_evaluations` table goes in 0109.
    spawn_name = Column(String(100), nullable=True)
    user_message = Column(Text, nullable=False, default="")
    started_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    ended_at = Column(DateTime, nullable=True)
    total_ms = Column(Integer, nullable=True)
    task_tokens = Column(Integer, nullable=False, default=0)   # router+dispatch+tools (NOT judge)
    execution_budget = Column(JSON, nullable=True)
    # Unused since #1378: nothing learns from runs (the judges went in v0.1.63; what Arslan learns comes from the turn,
    # by its own settings), so every run says so. The column goes with a later migration.
    no_learning = Column(Boolean, nullable=False, default=True, server_default="0")
    status = Column(String(20), nullable=False, default="recording")
    # "recording" | "recorded" | "replayed" | "cancelled" | "interrupted"; "scored"/"score_failed" are historic
    # (nothing writes them since C7c-5a).
    created_at = Column(DateTime, default=datetime.utcnow)

    # --- detailed replay (P2), all nullable for backward compat ---
    model = Column(String(80), nullable=True)         # model the spawn actually used
    provider = Column(String(40), nullable=True)      # openai|anthropic|gemini|zhipu…
    # The provider's input figure as reported (usually NULL: spawn streams). Anthropic's input_tokens leaves out cache
    # reads and writes, so this is not the whole input. The usage pages price it only for a run with no `usd` (one
    # from before migration 0107, `item_usd`).
    tokens_in = Column(Integer, nullable=True)
    # beta.4 (item 11, migration 0107): the whole input, cache reads and writes included (usage_sink's `input_total`,
    # as the composer's ring counts it). What the run's replay and export show as its input; NULL before 0107.
    input_total = Column(Integer, nullable=True)
    # #1299 (migration 0107): the run's dollars, each response priced by cache tier and summed per (model, provider),
    # as the chat footer sums them (`usage_sink.priced`). NULL when unknown (an estimate, an unpriced model) or from
    # before 0107; the usage pages then price tokens_in and tokens_out as before.
    usd = Column(Float, nullable=True)
    # #1299 review: true once the run was written with `usd` (a NULL `usd` is then unknown, never the token formula);
    # NULL for a run from before 0107 or one finalized without usage (`item_usd`).
    priced = Column(Boolean, nullable=True)
    tokens_out = Column(Integer, nullable=True)       # real provider output tokens
    tokens_estimated = Column(Boolean, nullable=False, default=False)  # true → task_tokens is an estimate
    # T11: this run's input carried image blocks ⇒ it can never be replayed
    # faithfully (an image lives for one turn only, decision ③A), so
    # replay_gate.build_corpus excludes it. NULL = predates the column, which
    # for those rows is chronologically equivalent to False.
    has_images = Column(Boolean, nullable=True)
    # v0.1.64 INB2 (migration 0072): whether the run's turns read outside content. NULL = no record (a run
    # from before 0072, one that crashed before its turn ended, one still running), which counts as yes.
    read_outside = Column(Boolean, nullable=True)
    error_kind = Column(String(60), nullable=True)    # structured error class/category
    error_text = Column(Text, nullable=True)          # error message (truncated by the recorder)
    system_prompt = Column(Text, nullable=True)       # SENSITIVE: assembled system prompt (retention-governed)
    injected_kb = Column(Text, nullable=True)         # SENSITIVE: injected knowledge (retention-governed)
    injected_kb_sources = Column(JSON, nullable=True)  # SENSITIVE: source labels for detail-page chips (retention-governed)

    # --- S2 evolution-real (0028) ---
    # kind distinguishes a real turn from a hermetic evolution replay arm; epoch is what
    # quarantines the old corpus (existing rows are pre-baseline epoch=0 via DEFAULT; the
    # recorder writes epoch=1 for new live runs). Replay runs never enter the win-rate.
    kind = Column(String(10), nullable=False, default="live", server_default="live")  # "live" | "replay"
    epoch = Column(Integer, nullable=False, default=0, server_default="0")  # 0 = pre-baseline; live runs = 1
    continuation = Column(Boolean, nullable=False, default=False, server_default="0")  # auto-continue (E1) round
    final_output = Column(Text, nullable=True)  # replay arm's persisted output (E3) — judge-comparable, traceable


class RunStep(Base):
    """One ordered step inside a Run (for the 'what it did' waterfall + gantt)."""

    __tablename__ = "run_steps"

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    kind = Column(String(30), nullable=False)  # route|dispatch|tool_call|escalation|note (jargon lives ONLY here)
    ref = Column(JSON, default=dict)           # render keys: spawn_name, tool, ok, kind, need
    detail = Column(JSON, default=dict)        # progressive-disclosure: args_summary, summary, output_preview
    started_at = Column(DateTime, nullable=True)
    ended_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)


class TrashedItem(Base):
    """One item the delete tool moved to the Mac's Trash (`services/move_to_trash.py`), written right before its
    move, so a crash at any moment leaves none there that nobody knows of. A table of its own because the run's saved copy goes after 7 days, and its steps
    are cut and written only at its end. A detail of the run, with the user's own paths in it: erasing the run's details
    (`run_redact`) and deleting its conversation delete the rows."""

    __tablename__ = "trashed_items"

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False, index=True)
    path = Column(Text, nullable=False)          # where it was
    trash_path = Column(Text, nullable=False)    # where it goes: whether it is there is looked up, never stored
    inode = Column(String(20), nullable=False)   # which item it is, to know it there again; text: 64 bits, unsigned
    is_folder = Column(Boolean, nullable=False, default=False)
    # Set by the move (`move_to_trash._take`), once it is done. True: right after the rename the item at `trash_path` was
    # the one that was judged. False: it is being moved now; or Arslan ended before it could say; or a rename happened,
    # but something else was there by then (another process swapped it), and nothing was moved back. Which of them, the
    # look-up by `inode` in both places tells (`_in_trash`). A move that didn't happen deletes its row.
    confirmed = Column(Boolean, nullable=False)
    copy = Column(String(10), nullable=False)    # what undo's saved copy held of it then: whole | older | part | none
    size = Column(BigInteger, nullable=True)     # its bytes when it moved; None: they weren't counted to the end
    moved_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Collection(Base):
    """A shared, named knowledge collection (layer A). Spawn wells stay on
    knowledge_chunks.spawn_id; shared material lives under collection_id."""

    __tablename__ = "collections"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Material(Base):
    """One thing he fed (0115, #1378): every feeding makes a row, also under a name that is there already. Its text is the
    chunks that carry its id. An id is never given out twice, so no link can come to mean another material."""

    __tablename__ = "materials"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    collection_id = Column(Integer, ForeignKey("collections.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200), nullable=False)              # its chunks' `source`
    created_at = Column(DateTime, default=datetime.utcnow)


class ProjectMaterial(Base):
    """A material he put into a project: the permission for that project's conversations to use it
    (knowledge.usable_materials)."""

    __tablename__ = "project_materials"

    project_id = Column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="CASCADE"), primary_key=True, index=True)


class KnowledgeChunk(Base):
    """One chunk of ingested knowledge. Exactly one of spawn_id (private well)
    / collection_id (shared collection) is set — enforced by CHECK."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        CheckConstraint("(spawn_id IS NULL) != (collection_id IS NULL)",
                        name="ck_chunk_exactly_one_scope"),
    )

    id = Column(Integer, primary_key=True)
    # The former expert-private well. No foreign key in the model since C7c-5b; the column stays because 0018
    # reads it on every install and the CHECK above names it. 0103 (C7c-5c) moved the old rows to a collection;
    # nothing writes it any more.
    spawn_id = Column(Integer, nullable=True, index=True)
    collection_id = Column(Integer, ForeignKey("collections.id", ondelete="CASCADE"), nullable=True, index=True)
    # 0115: the material it is part of; NULL only for a chunk from before collections, which no project can hold.
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="CASCADE"), nullable=True, index=True)
    source = Column(String(200), nullable=False)
    chunk_index = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    # 0103 (C7c-5c): the former expert's name on a chunk moved out of its private well; NULL otherwise.
    origin_label = Column(String(100), nullable=True)


class ConversationEvent(Base):
    """A growth/learning event during a conversation (distill, memory, skill, evolution,
    invite) for the in-rail recap timeline. Runs live in `runs` and are merged at read time,
    NOT duplicated here. One kind is no event: a user message's attached files (`recap_service.ATTACHED`)."""

    __tablename__ = "conversation_events"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(String(50), nullable=False, index=True)
    kind = Column(String(20), nullable=False)
    ref = Column(JSON, nullable=True)
    summary = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class ConversationSeen(Base):
    """INB4 (v0.1.64): the newest message of a conversation the user has seen in the window; a clean reply or a job done
    that is newer reads "done, not seen". A table of its own, because not every conversation has a conversation_contexts
    row. The Scheduled page's "last opened" is to use it too, keyed `scheduled-<id>` (INB5)."""

    __tablename__ = "conversation_seen"

    conversation_id = Column(String(100), primary_key=True)
    seen_message_id = Column(Integer, nullable=False, default=0)
    seen_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ConversationTitle(Base):
    """v0.1.69 (migration 0119): what a conversation is called, by the user or by Arslan. No row: the lists show the
    beginning of its first message. Written and read by `server/services/conversation_titles.py` alone."""

    __tablename__ = "conversation_titles"

    conversation_id = Column(String(100), primary_key=True)
    title = Column(String(200), nullable=False)
    by = Column(String(10), nullable=False)              # "arslan" | "user"
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class MemoryProposal(Base):
    """记忆软标记提案:规则拿不准的疑似取代/矛盾对——并存 + 人工裁决(P1 spec)。
    整理层后续把它接进可视 inbox;本表只承载 pending→accepted|dismissed 最小状态机。"""

    __tablename__ = "memory_proposals"

    id = Column(Integer, primary_key=True)
    kind = Column(String(30), nullable=False, default="supersede_suspect")
    table_name = Column(String(20), nullable=False)     # "user_facts"|"learnings"|"notes"|"spawns" (P2 Tier2 kinds)
    new_id = Column(Integer, nullable=True)   # NULL for Tier2 kinds with no replacing row (0033)
    old_id = Column(Integer, nullable=True)  # v2 proposals may introduce a new entry.
    target_entry_id = Column(String(36), nullable=True, index=True)
    target_version = Column(Integer, nullable=True)
    candidate = Column(JSON, nullable=True)
    reason = Column(Text, nullable=False, default="")
    status = Column(String(20), nullable=False, default="pending", index=True)
    provenance = Column(JSON, nullable=True)
    # Which conversation produced this proposal. A real column (not a JSON-path into
    # provenance) so the curation sweep's dedup key can include it and be indexed:
    # two conversations touching the same spawn must yield two proposals.
    conversation_id = Column(String(50), nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    resolved_at = Column(DateTime, nullable=True)


class Note(Base):
    """A hand-written markdown note — the human-authored Second-Brain type. Linked
    to other entries via [[wiki links]] parsed at read time (no link table)."""

    __tablename__ = "notes"

    id = Column(Integer, primary_key=True)
    title = Column(String(200), nullable=False)
    content = Column(Text, nullable=False, default="")
    tags = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class BrainUsage(Base):
    """Unified cross-cutting usage for the Second Brain: one row per used entity
    (material/learning/profile), incremented when retrieval injects it."""

    __tablename__ = "brain_usage"
    __table_args__ = (UniqueConstraint("kind", "ref_key", name="ux_brain_usage_kind_ref"),)

    id = Column(Integer, primary_key=True)
    kind = Column(String(20), nullable=False)          # material|learning|profile
    ref_key = Column(String(300), nullable=False)
    usage_count = Column(Integer, nullable=False, default=0)
    last_used_at = Column(DateTime, nullable=True)
    last_used_ref = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Lesson(Base):
    """0.1.52 S5: a practice Arslan learned (lessons.py). Never a permission: commands
    still go through terminal_policy and the sandbox. Counters feed the P4b curator."""

    __tablename__ = "lessons"
    __table_args__ = (
        CheckConstraint("polarity IN ('do', 'avoid')", name="ck_lesson_polarity"),
        CheckConstraint("source IN ('user_correction', 'detour', 'machine_quirk')", name="ck_lesson_source"),
        CheckConstraint("status IN ('active', 'proposed', 'stale', 'archived')", name="ck_lesson_status"),
        Index("ix_lessons_status", "status"),
    )

    id = Column(Integer, primary_key=True)
    owner_id = Column(String(100), nullable=False, default="local")
    situation = Column(String(300), nullable=False)
    advice = Column(String(400), nullable=False)
    polarity = Column(String(10), nullable=False)
    source = Column(String(20), nullable=False)
    evidence = Column(JSON, nullable=True)
    status = Column(String(10), nullable=False)
    pinned = Column(Boolean, nullable=False, default=False)
    recalled = Column(Integer, nullable=False, default=0)
    followed = Column(Integer, nullable=False, default=0)
    succeeded = Column(Integer, nullable=False, default=0)
    failed = Column(Integer, nullable=False, default=0)
    last_used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Judgment(Base):
    """0.1.52 S2: one small decision the judge model was asked about (judgment.py).
    `state` is the minimal, named-fields question input (never page text);
    `outcome` is filled in later with what really happened.
    0105 (v0.1.66): rows from before JUDGE1 holding a lesson's words were deleted once, on every upgrade path."""

    __tablename__ = "judgments"
    __table_args__ = (Index("ix_judgments_point_created", "point", "created_at"),
                      Index("ix_judgments_ref", "ref"))

    id = Column(Integer, primary_key=True)
    point = Column(String(40), nullable=False)
    mode = Column(String(10), nullable=False)            # shadow | active
    state = Column(JSON, nullable=False)
    state_hash = Column(String(64), nullable=False)
    verdict = Column(Boolean, nullable=True)            # None: no answer (timeout/error/cap)
    probability = Column(Float, nullable=True)
    latency_ms = Column(Integer, nullable=True)
    model = Column(String(80), nullable=True)
    error = Column(String(40), nullable=True)
    ref = Column(String(80), nullable=True)              # e.g. the card's call_id
    conversation_id = Column(String(50), nullable=True)
    run_id = Column(Integer, nullable=True)              # v0.1.64 (0085): the run it belongs to; older rows null
    outcome = Column(String(20), nullable=True)          # approved | declined | timeout | followed | ...
    outcome_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class UsageLedger(Base):
    """S3-M3 cost visibility: one row per (scope, model, provider) bucket of LLM
    usage for call sites that never produce a Run row — router decision, judge
    scoring, memory compaction, titler, direct spawn chat — plus Arslan's answer
    path. Live dispatch Runs keep their usage on the Run row (RunRecorder.finalize);
    the summary endpoints aggregate runs + this ledger. Written best-effort by
    server/services/usage_ledger.py — a ledger failure never breaks the wrapped call.
    """

    __tablename__ = "usage_ledger"

    id = Column(Integer, primary_key=True)
    ts = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    scope = Column(String(20), nullable=False)  # answer|router|judge|memory|titler|direct_chat
    conversation_id = Column(String(50), nullable=True, index=True)  # direct chat: "spawn-{id}"
    # The run the call was made for, where that is certain (a judgment, a turn's facts, lessons, compaction, its title):
    # its cost is not in the run's own. NULL: a call of no known run, and most rows from before v0.1.68.
    run_id = Column(Integer, nullable=True)
    model = Column(String(80), nullable=True)          # None on the pure-estimate no-detail path
    provider = Column(String(40), nullable=True)
    tokens_in = Column(Integer, nullable=True)         # real provider tokens, or None (estimated)
    tokens_out = Column(Integer, nullable=True)
    tokens_total = Column(Integer, nullable=False, default=0)  # real sum or honest estimate
    tokens_estimated = Column(Boolean, nullable=False, default=False)
    # #1299 (migration 0107): the row's dollars by cache tier (its bucket's, as `Run.usd`); tokens_in above is the
    # provider's figure, which for Anthropic leaves out the cache. NULL: unknown, or a row from before 0107.
    usd = Column(Float, nullable=True)
    priced = Column(Boolean, nullable=True)       # #1299 review: true for rows written with `usd` (as `Run.priced`)


class ScheduledTask(Base):
    """S3-M4: a user-defined task, recurring (「每天早上调研X」) or run once, fired by the scheduler
    service and dispatched headless to a spawn, with output landing in a conversation.

    Scheduler state is data-driven: `next_due_at` is persisted so a restart resumes
    cleanly, and it is ALWAYS computed forward from now — missed fires are NOT
    replayed (no catch-up). 3 consecutive failures auto-pause the task
    (enabled=False + paused_reason) and notify the target conversation."""

    __tablename__ = "scheduled_tasks"

    id = Column(Integer, primary_key=True)
    name = Column(String(80), nullable=False)
    prompt = Column(Text, nullable=False)
    # No foreign key in the model since C7c-5b; the API refuses a non-null one (scheduled.spawn_not_found).
    spawn_id = Column(Integer, nullable=True)
    conversation_id = Column(String(50), nullable=True)  # None -> dedicated "scheduled-{id}"
    # P2: WHO runs this. spawn_id NULL is ambiguous on its own — it means both
    # "no spawn was ever chosen" and "the spawn was deleted" (ondelete SET NULL),
    # and those need opposite outcomes: run it as Arslan, versus fail cleanly so
    # the 3-fail auto-pause retires a task whose worker is gone. The intent has
    # to be recorded, not inferred.
    target = Column(String(10), nullable=False, default="spawn", server_default="spawn")
    schedule_kind = Column(String(10), nullable=False)   # "interval" | "cron" | "once"
    interval_s = Column(Integer, nullable=True)          # interval kind; >= MIN_INTERVAL_S
    cron = Column(String(40), nullable=True)             # cron kind; 5-field expression
    # Migration 0118: once kind; when it runs (utc-naive). NULL for the others.
    run_at = Column(DateTime, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    # Once kind: when its own run began, written with that run's row and nowhere else, so set means its time is used up.
    last_fired_at = Column(DateTime, nullable=True)
    next_due_at = Column(DateTime, nullable=True, index=True)
    consecutive_failures = Column(Integer, nullable=False, default=0)
    paused_reason = Column(Text, nullable=True)          # set on auto-pause (3 fails)
    created_at = Column(DateTime, default=datetime.utcnow)
    # INB5 (migration 0084): when you last opened this task on the Scheduled page. Its runs' "could not ask" entries newer
    # than this wait on you (progress.waiting_on_user). The task's own column, so no conversation id can collide with it.
    seen_at = Column(DateTime, nullable=True)
    # ASK1-b (migration 0097): whether the turn that wrote or last changed the prompt had read outside content. Sticky:
    # set, never cleared. A fire starts from it (scheduler._fire): offline. Rows from before 0097 are true.
    outside_seen = Column(Boolean, nullable=False, default=False, server_default="0")


class ScheduledTaskRun(Base):
    """One firing of a ScheduledTask (shaped after EvolutionAttempt): in-flight rows
    have outcome NULL (they gate single-flight); finalized rows carry
    'ok' | 'error' | 'skipped_overlap' plus the produced Run id when dispatched."""

    __tablename__ = "scheduled_task_runs"

    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("scheduled_tasks.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    started_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)
    outcome = Column(String(20), nullable=True)  # "ok" | "error" | "skipped_overlap"
    run_id = Column(Integer, nullable=True)      # runs.id produced by the dispatch
    reason = Column(Text, nullable=True)


class SshNode(Base):
    """P3c: a machine the user has explicitly enrolled.

    Enrolment removes ONE thing and one thing only: having to re-verify a host
    key you already verified. It does NOT remove the execution gate — every
    `ssh_run` on an enrolled node still asks, per the user's C4 ruling. An
    enrolled node that could execute unattended is the arXiv botnet shape
    (persistence + no human), and that is the switch this product declines to
    build.

    `host_keys` is the pinned known_hosts text, and pinning is the point: on the
    next run the live key must still match, so a swapped machine is refused by
    ssh itself rather than trusted on first use a second time.

    Nothing here is a credential. The host key is public, and the identity Arslan
    signs with is a single global keypair (see ssh_keys) — so deleting a node
    must NOT delete that keypair, or revoking one machine would silently break
    every other one.
    """

    __tablename__ = "ssh_nodes"

    id = Column(Integer, primary_key=True)
    name = Column(String(60), nullable=False, unique=True)
    host = Column(String(45), nullable=False)            # IPv4 literal (see ssh_exec)
    username = Column(String(32), nullable=False)
    host_keys = Column(Text, nullable=False)             # known_hosts lines, pinned
    fingerprints = Column(Text, nullable=False, default="")   # for display/comparison
    created_at = Column(DateTime, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True)


class SshAudit(Base):
    """P3c: one row per command Arslan ran on another machine.

    This exists because the trace does NOT already cover it. `ssh_run` is an
    Arslan-level tool, and the answer path produces no Run row (the orchestrator
    says so in two places), so its tool trace lives in the in-memory turn journal
    and is discarded when the turn ends. "It is in the trace" would have been a
    comfortable thing to say and it would have been false.

    `node_id` is nullable and NOT a foreign key on purpose: revoking a node must
    not erase the history of what was done to it. The host and username are
    copied in for the same reason.
    """

    __tablename__ = "ssh_audit"

    id = Column(Integer, primary_key=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    node_id = Column(Integer, nullable=True)
    node_name = Column(String(60), nullable=True)
    host = Column(String(45), nullable=False)
    username = Column(String(32), nullable=False)
    command = Column(Text, nullable=False)               # the full remote command line
    exit_code = Column(Integer, nullable=True)           # None = never ran / timed out
    ok = Column(Boolean, nullable=False, default=False)
    error = Column(Text, nullable=True)
    conversation_id = Column(String(50), nullable=True)


# Keep Base and legacy classes import-compatible while registering the new tables.
from server.db.companion_models import (  # noqa: E402,F401
    ContextReceiptRecord, ConversationContext, MemoryDeletion, MemoryEntry, MemoryMigrationReport,
    MemoryRead, MemoryRevision, MemorySource, MemoryStoreState, MemorySuppression, Project,
    ProjectCheckpoint, ProjectEvent, ProjectLevel,
)
from server.db.task_models import (  # noqa: E402,F401
    CompanionTask, TaskAction, TaskAttempt, TaskCheckpoint, TaskEvent, TaskRevision,
)
from server.db.permission_models import ActionGrantRecord, CompanionConnection  # noqa: E402,F401


# ── 0.1.47 proactivity ─────────────────────────────────────────────────────────
# Arslan notices (deterministic detectors), proposes with evidence, and the user
# decides. Nothing here acts: an accepted item becomes a background job whose own
# confirmations still apply. All four tables are bounded (see proactive_service.prune).


class ProactiveItem(Base):
    """One thing Arslan noticed, with the evidence for it. Text is stored as keys +
    params so the UI renders it in the user's language; only `goal` (what a
    background job will be asked to do) is stored as text, in the language the user
    had when it was raised."""

    __tablename__ = "proactive_items"

    id = Column(Integer, primary_key=True)
    kind = Column(String(24), nullable=False)        # job_followup|scheduled_problem|web_change|folder_change (a stored
                                                     # "brief" from before INB7-e is read past: proactive_service._known_kind)
    fingerprint = Column(String(200), nullable=False, unique=True)   # dedupe: same evidence, same item
    source_key = Column(String(120), nullable=False, index=True)     # job:<id> | sched:<id> | watch:<id>
    title_key = Column(String(60), nullable=False)
    params = Column(JSON, nullable=False, default=dict)
    evidence = Column(JSON, nullable=False, default=list)            # [{key, params, quote?}] — never empty
    goal = Column(Text, nullable=False, default="")
    criteria = Column(JSON, nullable=False, default=list)
    priority = Column(String(8), nullable=False, default="normal")   # high|normal|low
    status = Column(String(12), nullable=False, default="new")       # new|seen|accepted|snoozed|dismissed|expired
    diagnosis = Column(JSON, nullable=True)                          # {cause, next_step, model, usd}
    conversation_id = Column(String(50), nullable=True)
    job_id = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    seen_at = Column(DateTime, nullable=True)
    acted_at = Column(DateTime, nullable=True)
    snooze_until = Column(DateTime, nullable=True)
    notified_at = Column(DateTime, nullable=True)  # Unused since INB8. DELETE-BY: the next migration that touches this table.


class ProactiveWatch(Base):
    """Something the user asked Arslan to keep an eye on: a public web page or a
    folder inside the workspace. Checked by code; the model is never involved."""

    __tablename__ = "proactive_watches"

    id = Column(Integer, primary_key=True)
    kind = Column(String(8), nullable=False)                         # web|folder
    target = Column(String(2000), nullable=False)
    label = Column(String(120), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    interval_s = Column(Integer, nullable=False, default=21600)
    notify = Column(Boolean, nullable=False, default=True)  # Unused since INB8. DELETE-BY: the next migration that touches this table.
    last_checked_at = Column(DateTime, nullable=True)
    last_changed_at = Column(DateTime, nullable=True)
    last_item_at = Column(DateTime, nullable=True)                   # cooldown: one item per day per watch
    last_hash = Column(String(64), nullable=True)
    snapshot = Column(JSON, nullable=True)                           # web: {"text"}; folder: {"names"}
    last_error = Column(String(200), nullable=True)
    consecutive_errors = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ProactiveMute(Base):
    """'Not useful': a source (job:/sched:/watch:) or a whole kind (kind:<kind>)."""

    __tablename__ = "proactive_mutes"

    key = Column(String(120), primary_key=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ProactiveSpend(Base):
    """What proactive diagnosis cost today (local date). Micro-dollars, so sums of
    small calls stay exact."""

    __tablename__ = "proactive_spend"

    day = Column(String(10), primary_key=True)
    micro_usd = Column(Integer, nullable=False, default=0)
    calls = Column(Integer, nullable=False, default=0)

