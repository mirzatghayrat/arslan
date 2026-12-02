"""0105 (v0.1.66): the judgment ledger's pre-JUDGE1 rows holding a lesson's words go once, on every upgrade path.

v0.1.64 and v0.1.65 cleaned them at every boot (`judgment.drop_unredacted`, gone in v0.1.66). An install that skips
from v0.1.63 straight to v0.1.66 never ran that boot clean (review of #1070); 0105 runs on it. The cases are the boot
clean's (tests/server/test_judge1_clean.py before v0.1.66), on the migration. Fixture text is synthetic.
"""
from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

from server.db.migrations import runner
from server.db.migrations.versions import _0105_judgment_ledger_clean as m0105
from server.db.models import Base, Judgment, Lesson
from server.services import judgment, storage_boot

DIGEST = "sha256:0123456789abcdef"


def _row(point: str, state: dict, **kw) -> Judgment:
    return Judgment(point=point, mode="active", state=state, state_hash="h", **kw)


def _lesson(created_at: datetime) -> Lesson:
    return Lesson(situation="renaming files in the synthetic project", advice="use the blue folder first",
                  polarity="do", source="user_correction", evidence={}, status="active",
                  created_at=created_at, updated_at=created_at)


@pytest.fixture
def db(tmp_path):
    """A database at 0104: every migration but 0105 recorded, as an install upgrading to v0.1.66 has it."""
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'ledger.db'}")
    with engine.begin() as conn:
        Base.metadata.create_all(conn)
        runner._ensure_table(conn)
        for vid, _ in runner.MIGRATIONS:
            if vid != "0105":
                conn.execute(sa.text("INSERT INTO schema_version(version, applied_at) VALUES (:v, 'then')"), {"v": vid})
    yield engine
    engine.dispose()


def _add(engine, *rows):
    with Session(engine) as session:
        session.add_all(rows)
        session.commit()
        return [getattr(row, "id", None) for row in rows]


def _migrate(engine) -> None:
    with engine.begin() as conn:
        m0105.upgrade_sync(conn)


def _left(engine):
    with Session(engine) as session:
        return [(r.point, r.state, r.ref) for r in session.query(Judgment).order_by(Judgment.id)]


def test_rows_with_plain_memory_text_go_and_the_rest_stay(db):
    _add(db,
         _row("memory.worth", {"kind": "user_correction", "candidate": "use the blue folder", "evidence": "{}"}),
         _row("memory.merge", {"candidate": DIGEST, "existing": "always reply briefly"}),    # one plain field
         _row("memory.conflict", {"candidate": "a", "existing": "b"}),
         _row("memory.merge", {"candidate": "sha256: check downloads with shasum", "existing": "sha256: verify"}),
         _row("memory.worth", {"kind": DIGEST, "candidate": DIGEST, "evidence": DIGEST}),   # as judge writes it
         _row("memory.applied", {"lesson": "not a redact point, no lesson named", "steps": "[]"}))
    _migrate(db)
    left = _left(db)
    assert [point for point, _, _ in left] == ["memory.worth", "memory.applied"]
    assert left[0][1]["candidate"] == DIGEST
    _migrate(db)                                                       # a second run changes nothing
    assert _left(db) == left


def test_every_frozen_redact_point_is_cleaned(db):
    assert {p.name for p in judgment.REGISTRY.values() if p.redact} >= set(m0105._REDACT_POINTS)
    _add(db, *[_row(point, {"candidate": "plain"}) for point in m0105._REDACT_POINTS])
    _migrate(db)
    assert _left(db) == []


def test_rows_of_deleted_lessons_go_and_a_live_lessons_stay(db):
    """memory.applied keeps the lesson's words; before JUDGE1, deleting the lesson left them."""
    now = datetime.utcnow()
    (live,) = _add(db, _lesson(now - timedelta(days=3)))
    _add(db, _row("memory.applied", {"lesson": "a live lesson", "steps": "[]"}, ref=f"lesson:{live}", created_at=now),
         _row("memory.applied", {"lesson": "a deleted lesson's words", "steps": "[]"}, ref="lesson:999",
              created_at=now),
         _row("job.done", {"answer": "x"}, ref="job:12"))
    _migrate(db)
    assert [ref for _, _, ref in _left(db)] == [f"lesson:{live}", "job:12"]


def test_a_reused_lesson_id_does_not_keep_the_old_lessons_rows(db):
    now = datetime.utcnow()
    (first,) = _add(db, _lesson(now - timedelta(days=5)))
    _add(db, _row("memory.applied", {"lesson": "the old lesson's words", "steps": "[]"}, ref=f"lesson:{first}",
                  created_at=now - timedelta(days=4)))
    with Session(db) as session:
        session.delete(session.get(Lesson, first))
        session.commit()
    (again,) = _add(db, _lesson(now - timedelta(days=1)))
    assert again == first                                                # the newest id is given out again
    _add(db, _row("memory.applied", {"lesson": "the new lesson's words", "steps": "[]"}, ref=f"lesson:{again}",
                  created_at=now))
    _migrate(db)
    assert [state["lesson"] for _, state, _ in _left(db)] == ["the new lesson's words"]


def test_more_rows_than_one_batch(db):
    _add(db, *[_row("memory.merge", {"candidate": f"plain {i}", "existing": "x"}) for i in range(1201)],
         _row("memory.merge", {"candidate": DIGEST, "existing": DIGEST}))
    _migrate(db)
    assert len(_left(db)) == 1


@pytest.mark.parametrize("state", [{"kind": 3, "candidate": ["a"]}, None, "not json"])
def test_a_row_that_cant_be_read_as_digests_only_goes(state):
    assert m0105._plain(state) is (state is not None)


async def test_rows_judge_writes_today_are_kept(execution_db, monkeypatch):
    """What v0.1.64 and v0.1.65 wrote (digests) is still in the ledger when 0105 runs; none of it goes."""
    class _Adapter:
        model = "fast-fixture"

        async def chat(self, *, system, user):
            from types import SimpleNamespace
            return SimpleNamespace(content='{"answer": true, "p": 0.93}')

    async def make():
        return _Adapter()
    monkeypatch.setattr(judgment, "_adapter", make)
    shapes = [{"kind": "user_correction", "candidate": "use the blue folder", "evidence": "{}", "existing": "x"},
              {"kind": 3, "candidate": ["a", "b"], "evidence": {"nested": True}, "existing": None},
              {"kind": "detour", "candidate": "sha256: looks like a digest", "evidence": "x" * 5000, "existing": ""}]
    for point in m0105._REDACT_POINTS:
        for state in shapes:
            await judgment.judge(point, state, ref="job:1")
    async with execution_db() as session:
        states = (await session.execute(sa.select(Judgment.state))).scalars().all()
    assert len(states) == len(m0105._REDACT_POINTS) * len(shapes)
    assert not any(m0105._plain(state) for state in states)


async def test_an_install_skipping_from_v0163_is_cleaned_on_upgrade(db, tmp_path):
    """The review's case: a v0.1.63-shaped row (lesson text, no digest; a deleted lesson's row) is gone after the
    upgrade boot, and 0105 is recorded so it never runs again."""
    _add(db, _row("memory.worth", {"kind": "user_correction", "candidate": "use the blue folder", "evidence": "{}"}),
         _row("memory.applied", {"lesson": "a deleted lesson's words", "steps": "[]"}, ref="lesson:41"))
    db.dispose()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ledger.db'}")
    try:
        await storage_boot.initialize(engine)
    finally:
        await engine.dispose()
    assert _left(db) == []
    with db.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM schema_version WHERE version = '0105'")).scalar() == 1
