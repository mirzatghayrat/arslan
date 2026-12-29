"""Explicit, versioned migration runner — the single ordered source of truth.

Formalizes the previously hand-wired boot chain. Each migration exposes an
idempotent ``upgrade_sync(conn)``; we record applied ids in ``schema_version`` so
an install applies only the ids it has not recorded: a set, not a tail, so a number
that merges after higher ones still runs (0073). VERBATIM order from the old main.py
chain (do not reorder).

Canonical chain (from the old ``main.py`` boot block, verbatim, in order):
``0006 … 0039`` — 34 entries. It starts at ``0006``, not ``0001``:
``0001``–``0005`` predate ``Base.metadata.create_all`` (the alembic era) and are
now create_all-subsumed, so they are NOT in the boot chain and NOT registered
here (they still define ``upgrade_sync`` — the completeness test allow-lists them
as SUBSUMED). The two data-writing migrations (``0006``, ``0018``) are
idempotency-guarded, so the whole chain is a safe net no-op re-run on an existing
install.

🔴 MAINTAINER: adding a migration (e.g. 0032) requires updating TWO places in
lockstep — the version file under versions/ and ``MIGRATIONS`` here. A version
file with no line here is a deliberate CI red, not a bug to be worked around.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import sqlalchemy as sa

from .versions._0006_provider_configs import upgrade_sync as _m0006
from .versions._0007_runs import upgrade_sync as _m0007
from .versions._0008_evolution_proposals import upgrade_sync as _m0008
from .versions._0009_knowledge import upgrade_sync as _m0009
from .versions._0010_mcp_servers import upgrade_sync as _m0010
from .versions._0011_mcp_http_host import upgrade_sync as _m0011
from .versions._0012_discovery_candidates import upgrade_sync as _m0012
from .versions._0013_distilled_sessions import upgrade_sync as _m0013
from .versions._0014_chat_archived import upgrade_sync as _m0014
from .versions._0015_persona_seeds import upgrade_sync as _m0015
from .versions._0016_spawn_is_default import upgrade_sync as _m0016
from .versions._0017_skill_candidates import upgrade_sync as _m0017
from .versions._0018_second_brain import upgrade_sync as _m0018
from .versions._0019_fact_category import upgrade_sync as _m0019
from .versions._0020_fact_label import upgrade_sync as _m0020
from .versions._0021_run_detail import upgrade_sync as _m0021
from .versions._0022_run_created_idx import upgrade_sync as _m0022
from .versions._0023_run_kb_sources import upgrade_sync as _m0023
from .versions._0024_conversation_events import upgrade_sync as _m0024
from .versions._0025_second_brain_rebuild import upgrade_sync as _m0025
from .versions._0026_notes import upgrade_sync as _m0026
from .versions._0027_mcp_health import upgrade_sync as _m0027
from .versions._0028_evolution_real import upgrade_sync as _m0028
from .versions._0029_usage_ledger import upgrade_sync as _m0029
from .versions._0030_scheduled_tasks import upgrade_sync as _m0030
from .versions._0031_model_catalog import upgrade_sync as _m0031
from .versions._0032_brain_temporal import upgrade_sync as _m0032
from .versions._0033_memory_proposal_nullable import upgrade_sync as _m0033
from .versions._0034_curation_layer import upgrade_sync as _m0034
from .versions._0035_brain_usage_events import upgrade_sync as _m0035
from .versions._0036_evolution_attempt_source import upgrade_sync as _m0036
from .versions._0037_fact_category_stable_keys import upgrade_sync as _m0037
from .versions._0038_run_has_images import upgrade_sync as _m0038
from .versions._0039_crypto_salt_into_db import upgrade_sync as _m0039
from .versions._0040_mcp_host_allowed import upgrade_sync as _m0040
from .versions._0041_scheduled_task_target import upgrade_sync as _m0041
from .versions._0042_ssh_nodes_and_audit import upgrade_sync as _m0042
from .versions._0043_provider_test_verdict import upgrade_sync as _m0043
from .versions._0044_provider_verdict_repair import upgrade_sync as _m0044
from .versions._0045_run_execution_budget import upgrade_sync as _m0045
from .versions._0046_recipes import upgrade_sync as _m0046
from .versions._0047_companion_memory import upgrade_sync as _m0047
from .versions._0048_memory_proposals_v2 import upgrade_sync as _m0048
from .versions._0049_conversation_context import upgrade_sync as _m0049
from .versions._0050_run_privacy import upgrade_sync as _m0050
from .versions._0051_companion_tasks import upgrade_sync as _m0051
from .versions._0052_task_workers import upgrade_sync as _m0052
from .versions._0053_action_grants import upgrade_sync as _m0053
from .versions._0054_background_jobs_index import upgrade_sync as _m0054
from .versions._0055_message_job_outcome import upgrade_sync as _m0055
from .versions._0056_scheduled_tasks_run_as_arslan import upgrade_sync as _m0056
from .versions._0057_proactive import upgrade_sync as _m0057
from .versions._0058_judgments import upgrade_sync as _m0058
from .versions._0059_messages_fts import upgrade_sync as _m0059
from .versions._0060_lessons import upgrade_sync as _m0060
from .versions._0061_message_source import upgrade_sync as _m0061
from .versions._0062_skill_enabled import upgrade_sync as _m0062
from .versions._0063_project_levels import upgrade_sync as _m0063
from .versions._0064_capability_sources import upgrade_sync as _m0064
from .versions._0065_conversation_models import upgrade_sync as _m0065
from .versions._0066_provider_labels_english import upgrade_sync as _m0066
from .versions._0067_permissions import upgrade_sync as _m0067
from .versions._0068_mcp_state import upgrade_sync as _m0068
from .versions._0069_message_ids_never_reused import upgrade_sync as _m0069
from .versions._0070_ask_every_command import upgrade_sync as _m0070
from .versions._0071_conversation_kind import upgrade_sync as _m0071
from .versions._0072_runs_read_outside import upgrade_sync as _m0072
from .versions._0073_drop_router_decisions import upgrade_sync as _m0073
from .versions._0074_drop_discovery_candidates import upgrade_sync as _m0074
from .versions._0075_drop_capability_finds import upgrade_sync as _m0075
from .versions._0076_drop_project_habits import upgrade_sync as _m0076
from .versions._0077_drop_skill_candidates import upgrade_sync as _m0077
from .versions._0078_quick_learns_after import upgrade_sync as _m0078
from .versions._0079_conversation_pinned import upgrade_sync as _m0079
from .versions._0080_mark_discover_skills_outside import upgrade_sync as _m0080
from .versions._0081_connection_secrets import upgrade_sync as _m0081
from .versions._0082_clean_stored_names import upgrade_sync as _m0082
from .versions._0083_conversation_seen import upgrade_sync as _m0083
from .versions._0084_scheduled_task_seen import upgrade_sync as _m0084
from .versions._0085_judgment_run import upgrade_sync as _m0085
from .versions._0086_route1_remove_routing import upgrade_sync as _m0086
from .versions._0089_capability_sources_plugin_kind import upgrade_sync as _m0089
from .versions._0090_mcp_sign_in_cleanup import upgrade_sync as _m0090
from .versions._0091_sub_session_state import upgrade_sync as _m0091
from .versions._0092_remove_legacy_command_rules import upgrade_sync as _m0092
from .versions._0095_ask_risky_default_notice import upgrade_sync as _m0095
from .versions._0096_drop_professional_methods import upgrade_sync as _m0096
from .versions._0097_scheduled_outside_seen import upgrade_sync as _m0097
from .versions._0098_permission_modes import upgrade_sync as _m0098
from .versions._0100_drop_task_workers import upgrade_sync as _m0100
from .versions._0101_side_chats import upgrade_sync as _m0101
from .versions._0103_retire_experts import upgrade_sync as _m0103
from .versions._0104_drop_v1_memory import upgrade_sync as _m0104
from .versions._0105_judgment_ledger_clean import upgrade_sync as _m0105
from .versions._0106_rule_conversation import upgrade_sync as _m0106
from .versions._0107_run_input_and_price import upgrade_sync as _m0107
from .versions._0108_message_tool_results import upgrade_sync as _m0108
from .versions._0109_drop_run_evaluations import upgrade_sync as _m0109
from .versions._0110_message_background_end import upgrade_sync as _m0110
from .versions._0111_trashed_items import upgrade_sync as _m0111
from .versions._0112_bring_back_own_words import upgrade_sync as _m0112
from .versions._0113_note_origin_and_reads import upgrade_sync as _m0113
from .versions._0114_message_came_in import upgrade_sync as _m0114
from .versions._0115_project_materials_permission import upgrade_sync as _m0115
from .versions._0116_app_events import upgrade_sync as _m0116
from .versions._0117_material_words import upgrade_sync as _m0117
from .versions._0118_task_once import upgrade_sync as _m0118
from .versions._0119_conversation_titles import upgrade_sync as _m0119

# VERBATIM order from the old main.py boot chain — do NOT reorder/add/drop.
MIGRATIONS: list[tuple[str, Callable]] = [
    ("0006", _m0006),
    ("0007", _m0007),
    ("0008", _m0008),
    ("0009", _m0009),
    ("0010", _m0010),
    ("0011", _m0011),
    ("0012", _m0012),
    ("0013", _m0013),
    ("0014", _m0014),
    ("0015", _m0015),
    ("0016", _m0016),
    ("0017", _m0017),
    ("0018", _m0018),
    ("0019", _m0019),
    ("0020", _m0020),
    ("0021", _m0021),
    ("0022", _m0022),
    ("0023", _m0023),
    ("0024", _m0024),
    ("0025", _m0025),
    ("0026", _m0026),
    ("0027", _m0027),
    ("0028", _m0028),
    ("0029", _m0029),
    ("0030", _m0030),
    ("0031", _m0031),
    ("0032", _m0032),
    ("0033", _m0033),
    ("0034", _m0034),
    ("0035", _m0035),
    ("0036", _m0036),
    ("0037", _m0037),
    ("0038", _m0038),
    ("0039", _m0039),
    ("0040", _m0040),
    ("0041", _m0041),
    ("0042", _m0042),
    ("0043", _m0043),
    ("0044", _m0044),
    ("0045", _m0045),
    ("0046", _m0046),
    ("0047", _m0047),
    ("0048", _m0048),
    ("0049", _m0049),
    ("0050", _m0050),
    ("0051", _m0051),
    ("0052", _m0052),
    ("0053", _m0053),
    ("0054", _m0054),
    ("0055", _m0055),
    ("0056", _m0056),
    ("0057", _m0057),
    ("0058", _m0058),
    ("0059", _m0059),
    ("0060", _m0060),
    ("0061", _m0061),
    ("0062", _m0062),
    ("0063", _m0063),
    ("0064", _m0064),
    ("0065", _m0065),
    ("0066", _m0066),
    ("0067", _m0067),
    ("0068", _m0068),
    ("0069", _m0069),
    ("0070", _m0070),
    ("0071", _m0071),
    ("0072", _m0072),
    ("0073", _m0073),
    ("0074", _m0074),
    ("0075", _m0075),
    ("0076", _m0076),
    ("0077", _m0077),
    ("0078", _m0078),
    ("0079", _m0079),
    ("0080", _m0080),
    ("0081", _m0081),
    ("0082", _m0082),
    ("0083", _m0083),
    ("0084", _m0084),
    ("0085", _m0085),
    ("0086", _m0086),
    ("0089", _m0089),
    ("0090", _m0090),
    ("0091", _m0091),
    ("0092", _m0092),
    ("0095", _m0095),
    ("0096", _m0096),
    ("0097", _m0097),
    ("0098", _m0098),
    ("0100", _m0100),
    ("0101", _m0101),
    # 0102 is another lane's: the runner applies ids not recorded, as a set (0073), so either merge order works.
    ("0103", _m0103),
    ("0104", _m0104),
    ("0105", _m0105),
    ("0106", _m0106),
    ("0107", _m0107),
    ("0108", _m0108),
    ("0109", _m0109),
    ("0110", _m0110),
    ("0111", _m0111),
    ("0112", _m0112),
    ("0113", _m0113),
    ("0114", _m0114),
    ("0115", _m0115),
    ("0116", _m0116),
    ("0117", _m0117),
    ("0118", _m0118),
    ("0119", _m0119),
]


def _ensure_table(conn) -> None:
    conn.execute(sa.text(
        "CREATE TABLE IF NOT EXISTS schema_version "
        "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"))


def current_versions(conn) -> set[str]:
    _ensure_table(conn)
    return set(conn.execute(sa.text("SELECT version FROM schema_version")).scalars().all())


def head() -> str:
    return MIGRATIONS[-1][0]


def assert_supported_schema(conn) -> None:
    """Read-only fence before schema creation, migration or crypto boot.

    An absent ledger is a supported legacy/fresh profile. An unknown migration
    belongs to a newer or different application, not permission to mutate it.
    Do not echo untrusted ledger values (or profile paths) into the error.
    """
    try:
        inspector = sa.inspect(conn)
        if "schema_version" not in inspector.get_table_names():
            if "schema_version" in inspector.get_view_names():
                raise RuntimeError("database_schema_unsupported")
            return
        known = {version for version, _ in MIGRATIONS}
        rows = conn.execute(sa.text("SELECT version FROM schema_version LIMIT :limit"),
                            {"limit": len(known) + 1}).scalars().all()
        if len(rows) > len(known) or any(not isinstance(version, str) or version not in known for version in rows):
            raise RuntimeError("database_schema_unsupported")
    except sa.exc.SQLAlchemyError:
        raise RuntimeError("database_schema_unsupported") from None


def apply_pending(conn) -> list[str]:
    """Idempotent: apply every registered migration whose id isn't recorded, in
    order, recording each. Runs under the caller's transaction (matches boot's
    single ``begin()``)."""
    assert_supported_schema(conn)
    prepare_upgrade_backup(conn)
    applied = current_versions(conn)
    done: list[str] = []
    for vid, fn in MIGRATIONS:
        if vid in applied:
            continue
        fn(conn)
        conn.execute(sa.text("INSERT INTO schema_version(version, applied_at) VALUES (:v, :t)"),
                     {"v": vid, "t": datetime.utcnow().isoformat()})
        done.append(vid)
    return done


#: ``conn.info`` key: whether the database existed before this boot (True) or create_all is making it now (False).
#: Set with the marker below, so on the first call of a boot, which comes before create_all; a migration that
#: must tell an upgraded install from a new one reads it (0070).
EXISTED_BEFORE_THIS_BOOT = "database_existed_before_this_boot"


def prepare_upgrade_backup(conn) -> None:
    """Called before create_all AND defensively by apply_pending. Read-only first.

    Connection-scoped marker covers a single boot connection (fresh databases
    must not become apparent upgrades after create_all). No provider/config read; of the
    settings only the version that ran last, for the backup's name.
    """
    assert_supported_schema(conn)
    tables = sa.inspect(conn).get_table_names()
    applied = (set(conn.execute(sa.text("SELECT version FROM schema_version")).scalars())
               if "schema_version" in tables else set())
    marker = (frozenset(applied), head())
    if conn.info.get("upgrade_backup_prepared") == marker:
        return
    conn.info[EXISTED_BEFORE_THIS_BOOT] = bool(tables)
    pending = any(vid not in applied for vid, _ in MIGRATIONS)
    if tables and pending and conn.dialect.name == "sqlite":
        from pathlib import Path
        from server.services import upgrade_backup
        rows = conn.execute(sa.text("PRAGMA database_list")).all()
        filename = next((row[2] for row in rows if row[1] == "main"), "")
        if filename and Path(filename).is_file():
            upgrade_backup.create(Path(filename), max(applied, default="legacy"), head(), upgrade_backup.ran_last(conn))
    conn.info["upgrade_backup_prepared"] = marker


def main(argv: list[str] | None = None) -> int:
    """CLI: bring the configured SQLite DB up to head via a standalone SYNC engine.

    Mirrors boot's DB-prep exactly — ``Base.metadata.create_all`` then
    ``apply_pending`` in ONE transaction — because the migrations ALTER tables that
    ``create_all`` builds (a bare ``apply_pending`` on an empty file fails), so the
    two must run together for this to work on a fresh DB. Uses a sync
    ``create_engine`` so it runs with no event loop. ``--db PATH`` overrides the
    location; otherwise the app's configured ``db_path`` is used.
    """
    import argparse
    from pathlib import Path

    from sqlalchemy import create_engine

    from server.db.models import Base

    parser = argparse.ArgumentParser(
        prog="python -m server.db.migrations.runner",
        description="Apply pending Arslan DB migrations (bring the DB up to head).",
    )
    parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="SQLite DB file path (default: the app's configured db_path).",
    )
    args = parser.parse_args(argv)

    if args.db_path is None:
        from server.config import load_settings

        db_path = load_settings().db_path
    else:
        db_path = args.db_path

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        with engine.begin() as conn:
            assert_supported_schema(conn)
            prepare_upgrade_backup(conn)
            Base.metadata.create_all(conn)
            pending = [vid for vid, _ in MIGRATIONS if vid not in current_versions(conn)]
            print(f"db:      {db_path}")
            print(f"head:    {head()}")
            print(f"pending: {' '.join(pending) if pending else '(none)'}")
            applied = apply_pending(conn)
        print(f"applied: {' '.join(applied) if applied else '(none)'}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
