"""C7c-3a (v0.1.64): the expert-era routes with no caller are gone; what was in use stayed until C7c-4.

The per-spawn knowledge POST joined GONE in C7c: no caller was left."""
import pytest

GONE = {
    ("get", "/api/v1/spawns/{spawn_id}"),
    ("delete", "/api/v1/spawns/{spawn_id}"),
    ("put", "/api/v1/spawns/{spawn_id}/config"),
    ("get", "/api/v1/spawns/{spawn_id}/knowledge"),
    ("delete", "/api/v1/spawns/{spawn_id}/knowledge"),
    ("post", "/api/v1/spawns/{spawn_id}/knowledge"),
    ("put", "/api/v1/spawns/{spawn_id}/collections/{collection_id}"),
    ("delete", "/api/v1/spawns/{spawn_id}/collections/{collection_id}"),
    ("post", "/api/v1/facts/dedup"),
    ("post", "/api/v1/facts/classify"),
    # v0.1.66 memory merge: the rest of /facts, with the v1 facts layer behind it.
    ("get", "/api/v1/facts"),
    ("post", "/api/v1/facts"),
    ("put", "/api/v1/facts/{fact_id}"),
    ("delete", "/api/v1/facts/{fact_id}"),
    # v0.1.66 memory merge, PR2 (one API): the graph's routes and the v1 curation inbox, with the graph view (#1055).
    ("get", "/api/v1/brain/graph"),
    ("get", "/api/v1/brain/usage-events"),
    ("get", "/api/v1/brain/proposals"),
    ("post", "/api/v1/brain/proposals/{pid}/accept"),
    ("post", "/api/v1/brain/proposals/{pid}/dismiss"),
    ("post", "/api/v1/brain/undo-supersede"),
}
# C7c-4 removed GET /spawns and PUT /spawns/{id}/equipment (test_c7c4_routes_gone.py).
STAYS = {
    ("get", "/api/v1/memory/entries"),
    # Materials (#1055): its list, its content search, a material's detail, and notes.
    ("get", "/api/v1/brain/tree"),
    ("get", "/api/v1/brain/search"),
    ("get", "/api/v1/brain/entry/{kind}/{ref}"),
    ("post", "/api/v1/brain/notes/{note_id}/suggest"),
}


@pytest.mark.asyncio
async def test_the_routes_with_no_caller_are_gone_and_the_ones_in_use_stay(client):
    paths = (await client.get("/openapi.json")).json()["paths"]
    served = {(method, path) for path, methods in paths.items() for method in methods}
    assert GONE & served == set()
    assert STAYS - served == set()
