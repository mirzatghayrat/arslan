"""Provenance on v1 learnings rows (brain-P1 Task 3). The save_facts guard (a `provenance` argument
nothing read) went with the v1 facts layer in v0.1.66: memory v2 records each entry's source from the
bound task context, tested in test_turn_facts_save.py.

C2a removed the tests of the v1 rows' provenance, valid_from, confidence and
edited_by_user_at (after-answer and upflow writes included): every launch runs memory v2,
whose entries record their source from the bound task context. The learnings test below
tests v1 code that C2a-2 deletes.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server.db.models import Base


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'prov.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    return m


# ---------------------------------------------------------------------------
# learnings: valid_from set on write (source_kind/source_ref already carry
# provenance for this table — no separate provenance column, per the P1 spec)
# ---------------------------------------------------------------------------

