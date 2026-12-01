"""GET /brain/search: Materials' content search over the user's own materials and notes (v0.1.66).

Before v0.1.66 these tests substituted `knowledge.retrieve_scoped` outright, and the real route found nothing: it
binds no task context, and retrieve_scoped returns [] without one (and never searched notes). These run the real
route on a test database.

The honesty constraints stay: `ranking` names what ran, no relevance score, a capped list says so, and browsing is
not the agent using a material.

🔴 SESSION NOTE: brain read endpoints open the PRODUCTION AsyncSessionLocal, so it is pointed at the test database
here; a test that forgets this writes to the developer's real database.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select, text

from server.api import brain as brain_api
from server.db.models import Collection, KnowledgeChunk, Note


@pytest.fixture
async def seeded(client, monkeypatch):
    from server.db import session as db_session
    monkeypatch.setattr(db_session, "AsyncSessionLocal", client.db_maker)
    async with client.db_maker() as s:
        s.add(Collection(id=3, name="Docs"))
        await s.flush()
        s.add(Note(title="Salt and keys", content="crypto_salt and SECRET_KEY go together"))
        s.add(Note(title="Shopping", content="milk, bread"))
        s.add(KnowledgeChunk(collection_id=3, source="handbook.pdf", chunk_index=0,
                             text="The crypto_salt is rotated with the SECRET_KEY " + "x" * 600))
        s.add(KnowledgeChunk(collection_id=3, source="handbook.pdf", chunk_index=1, text="crypto_salt again"))
        s.add(KnowledgeChunk(collection_id=3, source="recipes.md", chunk_index=0, text="bread and milk"))
        await s.flush()
        # The index is written by ingest (ingest.py), not by a trigger: as it does.
        await s.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(text)"))
        for chunk in (await s.scalars(select(KnowledgeChunk))).all():
            await s.execute(text("INSERT INTO knowledge_chunks_fts (rowid, text) VALUES (:r, :t)"),
                            {"r": chunk.id, "t": chunk.text})
        await s.commit()
    return client


async def test_it_finds_materials_and_notes_by_their_content_with_the_refs_materials_lists(seeded):
    body = await brain_api.brain_search(q="crypto_salt", limit=20)
    found = {(row["kind"], row["ref"]) for row in body["results"]}
    assert ("material", "material:coll:3:handbook.pdf") in found          # one row per material, not per chunk
    assert len([row for row in body["results"] if row["ref"] == "material:coll:3:handbook.pdf"]) == 1
    assert any(kind == "note" and ref.startswith("note:") for kind, ref in found)
    assert not any(row["title"] in ("recipes.md", "Shopping") for row in body["results"])


async def test_it_reports_the_pipeline_that_actually_ran_and_no_score(seeded):
    body = await brain_api.brain_search(q="crypto_salt", limit=20)
    assert body["ranking"] == "lexical"                                     # no local embedding model here
    for row in body["results"]:
        assert not any(key in row for key in ("score", "relevance", "similarity", "rank")), row
        assert len(row["snippet"]) <= 400                                   # a long body is capped


async def test_a_capped_result_set_says_so(seeded):
    body = await brain_api.brain_search(q="crypto_salt", limit=1)
    assert body["truncated"] is True and len(body["results"]) == 1
    body = await brain_api.brain_search(q="crypto_salt", limit=20)
    assert body["truncated"] is False


async def test_a_note_search_takes_the_words_literally(seeded):
    """% and _ are not wildcards: "_" alone matches only a note that has one."""
    body = await brain_api.brain_search(q="%", limit=20)
    assert [row for row in body["results"] if row["kind"] == "note"] == []


async def _chunks(client, source, count, text_of):
    async with client.db_maker() as s:
        rows = [KnowledgeChunk(collection_id=3, source=source, chunk_index=i, text=text_of(i)) for i in range(count)]
        s.add_all(rows)
        await s.flush()
        for row in rows:
            await s.execute(text("INSERT INTO knowledge_chunks_fts (rowid, text) VALUES (:r, :t)"),
                            {"r": row.id, "t": row.text})
        await s.commit()


async def test_many_chunks_of_one_material_do_not_crowd_another_out(seeded):
    """The review's probe: 25 matching chunks of one material and 1 of another, grouped after the pool."""
    await _chunks(seeded, "big.pdf", 25, lambda i: f"zebra zebra stripes {i}")
    # One mention in a long chunk: FTS ranks it below all 25 of big.pdf's, so a 20-chunk pool left it out.
    await _chunks(seeded, "other.md", 1, lambda i: "a long walk past the park and the river " * 20 + "zebra")
    body = await brain_api.brain_search(q="zebra", limit=20)
    assert {row["title"] for row in body["results"]} == {"big.pdf", "other.md"}
    assert body["truncated"] is False


async def test_a_full_chunk_pool_says_the_list_may_be_incomplete(seeded, monkeypatch):
    monkeypatch.setattr(brain_api, "SEARCH_CHUNKS", 5)
    await _chunks(seeded, "big.pdf", 25, lambda i: f"zebra notes part {i}")
    body = await brain_api.brain_search(q="zebra", limit=20)
    assert len(body["results"]) == 1 and body["truncated"] is True


async def test_a_query_longer_than_500_characters_is_refused(seeded):
    assert (await seeded.get("/api/v1/brain/search", params={"q": "x" * 501})).status_code == 422
    assert (await seeded.get("/api/v1/brain/search", params={"q": "x" * 500})).status_code == 200


async def test_without_a_task_context_no_cloud_embedding_provider_is_asked(seeded, monkeypatch):
    """The query never leaves the machine: with no local embedding model installed, the vector route stops before it
    would resolve the configured (possibly cloud) provider."""
    from server.services import embedding_service, local_embedding
    asked = []

    async def cloud():
        asked.append(True)
        return object()
    monkeypatch.setattr(embedding_service, "active_provider", cloud)
    monkeypatch.setattr(local_embedding, "provider_if_ready", lambda: None)
    body = await brain_api.brain_search(q="crypto_salt", limit=20)
    assert asked == [] and body["ranking"] == "lexical"
