"""0109 (v0.1.67, the owner's decision 2026-12-14): `run_evaluations` goes; `runs` and its rows stay."""
from sqlalchemy import create_engine, inspect


def _tables(conn) -> set[str]:
    return set(inspect(conn).get_table_names())


def test_0109_drops_the_scores_keeps_the_runs_and_a_second_run_is_a_noop(tmp_path):
    from server.db.migrations.versions._0007_runs import upgrade_sync as create
    from server.db.migrations.versions._0109_drop_run_evaluations import upgrade_sync as drop
    engine = create_engine(f"sqlite:///{tmp_path / 'd109.db'}")
    with engine.begin() as conn:
        create(conn)
        conn.exec_driver_sql("INSERT INTO runs (id, conversation_id, user_message, started_at, task_tokens, status)"
                             " VALUES (1, 'c1', 'hi', '2026-11-01 00:00:00', 0, 'done')")
        conn.exec_driver_sql("INSERT INTO run_evaluations (id, run_id, dimension, status, score, comment)"
                             " VALUES (1, 1, 'overall', 'pass', 0.9, 'ok')")
        assert "ix_run_evaluations_run_id" in {i["name"] for i in inspect(conn).get_indexes("run_evaluations")}
    with engine.begin() as conn:
        drop(conn)
        assert "run_evaluations" not in _tables(conn)
        assert not conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE name = 'ix_run_evaluations_run_id'").all()
        assert conn.exec_driver_sql("SELECT id, conversation_id FROM runs").all() == [(1, "c1")]
        assert "run_steps" in _tables(conn)
        drop(conn)                                               # idempotent
    engine.dispose()


def test_a_new_install_ends_without_the_scores(tmp_path):
    from server.db.migrations import runner
    from server.db.models import Base
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    with engine.begin() as conn:
        Base.metadata.create_all(conn)
        applied = runner.apply_pending(conn)
        assert "0007" in applied and "0109" in applied
        assert "run_evaluations" not in _tables(conn) and "runs" in _tables(conn)
        assert runner.apply_pending(conn) == []                  # nothing left on the next start
    engine.dispose()
