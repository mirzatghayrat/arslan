"""How well a project's materials are found: the labelled questions of this folder against its texts, through the server's
own search on a database of its own. No model is called.

    HOME=<scratch> TMPDIR=<scratch> ARSLAN_DB_PATH=<scratch>/x.db python -m evals.material_search.measure [--list]

`questions.json`: `words` share a word with the passage that answers them, `reworded` and `other-language` share none (each
with the queries an assistant would try next: written by a model that had seen the questions only, before any result),
`long` is a whole message with the question somewhere in it;
`everyday`, `unrelated` and `long-unrelated` have no answer here, nor has `unseen-talk`
(messages written by a model that knew neither the texts nor the rules, added after the rules were made). An answer is a string the right passage holds.
A change to the everyday words or a threshold (server/services/material_index.py) is judged and reported on questions not
used to choose it, and adds new unseen ones; none moves from there into the tuned set."""
from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import tempfile
from collections import defaultdict

HERE = pathlib.Path(__file__).parent
QUESTIONS = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
NO_ANSWER = ("everyday", "unrelated", "long-unrelated", "unseen-talk")


async def open_store(folder: str):
    """A database of its own with every text of the folder in one collection, stored as Materials stores them."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    import server.db.session as session
    from server.db.migrations.versions import _0117_material_words
    from server.db.models import Base, Collection
    from server.services import ingest
    engine = create_async_engine(f"sqlite+aiosqlite:///{folder}/materials.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(_0117_material_words.upgrade_sync)
    session.AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session.AsyncSessionLocal() as db:
        db.add(collection := Collection(name="set"))
        await db.commit()
    stored = 0
    for path in sorted((HERE / "texts").glob("*.txt")):
        stored += await ingest.ingest_text(None, path.name, path.read_text(encoding="utf-8"), collection_id=collection.id)
    return engine, collection.id, stored


async def search(query: str, collection_id: int, *, asked_for: bool = False) -> list[str]:
    """What `knowledge.retrieve_scoped` takes for a turn's own message, or for the words the model asks `recall` with."""
    from server.services import material_index
    found = await material_index.find(query, "kc.collection_id IN :cids", {"cids": [collection_id]}, limit=5,
                                      near_best=material_index.NEAR_BEST, share=0.0 if asked_for else material_index.SHARE)
    return [row[2] for row in found]


def holds(row: dict, passages: list[str]) -> bool:
    return any(answer in passage for answer in row.get("answer", ()) for passage in passages)


async def measure(rows=QUESTIONS) -> dict:
    """{(kind, lang): {n, found, first, passages, some}} plus, for the questions asked again, `again`: found by the first,
    second and third rewording."""
    out: dict = defaultdict(lambda: {"n": 0, "found": 0, "first": 0, "passages": 0, "some": 0, "again": [0, 0, 0], "rows": []})
    with tempfile.TemporaryDirectory() as folder:
        engine, collection_id, stored = await open_store(folder)
        try:
            for row in rows:
                got = await search(row["q"], collection_id)
                cell = out[row["kind"], row["lang"]]
                cell["n"] += 1
                cell["found"] += holds(row, got)
                cell["first"] += holds(row, got[:1])
                cell["passages"] += len(got)
                cell["some"] += bool(got)
                hit = holds(row, got)
                missed = [] if hit else [row["q"]]
                for at, query in enumerate(row.get("again", ())):
                    if not hit:
                        hit = holds(row, await search(query, collection_id, asked_for=True))
                        if not hit:
                            missed.append(query)
                    cell["again"][at] += hit
                cell["rows"].append((row["id"], len(got), hit, missed))
        finally:
            await engine.dispose()
    return {"stored": stored, **out}


def report(result: dict, *, listing: bool = False) -> str:
    lines = [f"{result.pop('stored')} passages"]
    for (kind, lang), cell in result.items():
        n = cell["n"]
        per = f"{cell['passages'] / n:.1f} passages each"
        if kind in NO_ANSWER:
            lines.append(f"{kind:15}{lang}  {cell['some']:2} of {n:2} bring a passage, {per}")
            bad = [f"{i} ({many})" for i, many, _hit, _missed in cell["rows"] if many]
        else:
            again = f"; asked again {cell['again']}" if any(cell["again"]) or kind in ("reworded", "other-language") else ""
            lines.append(f"{kind:15}{lang}  {cell['found']:2} of {n:2} found, {cell['first']:2} as the first, {per}{again}")
            bad = [f"{i}: {' | '.join(missed)}" for i, _many, hit, missed in cell["rows"] if not hit]
        lines += [f"      {row}" for row in bad if listing]
    return "\n".join(lines)


if __name__ == "__main__":
    print(report(asyncio.run(measure()), listing="--list" in sys.argv))
