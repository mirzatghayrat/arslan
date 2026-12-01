"""The memory v1 tables as they were before v0.1.66, for tests of the historical migrations only.

Migration 0104 drops `user_facts`, `learnings` and everything behind them, and the app's models no longer define them.
The migrations that ran before it (0032, 0047's copy into v2, activation, 0103) still have to work on a database that
holds v1 rows, so their tests build those tables from this copy. Nothing outside tests imports it.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import declarative_base

V1Base = declarative_base()


class UserFact(V1Base):
    __tablename__ = "user_facts"

    id = Column(Integer, primary_key=True)
    content = Column(Text, nullable=False)
    source = Column(String(20), default="auto")
    sensitive = Column(Boolean, default=False)
    category = Column(String(30), nullable=True)
    label = Column(String(40), nullable=True)
    confidence = Column(Float, default=0.6)
    created_at = Column(DateTime, default=datetime.utcnow)
    valid_from = Column(DateTime, nullable=True)
    superseded_by = Column(Integer, nullable=True, index=True)
    provenance = Column(JSON, nullable=True)


class Learning(V1Base):
    __tablename__ = "learnings"

    id = Column(Integer, primary_key=True)
    content = Column(Text, nullable=False)
    label = Column(String(60), nullable=True)
    source_kind = Column(String(20), nullable=False)
    source_ref = Column(JSON, nullable=False)
    spawn_id = Column(Integer, nullable=True, index=True)
    confidence = Column(Float, default=0.6)
    created_at = Column(DateTime, default=datetime.utcnow)
    valid_from = Column(DateTime, nullable=True)
    superseded_by = Column(Integer, nullable=True, index=True)


def create_v1(connection) -> None:
    """Create the two v1 tables on a sync connection (`await conn.run_sync(create_v1)` from async code)."""
    V1Base.metadata.create_all(connection)
