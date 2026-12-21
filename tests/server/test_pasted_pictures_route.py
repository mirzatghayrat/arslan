"""The window shows the pictures the user pasted (D4 saves them, server/services/pasted_images.py): one read-only
route, GET /api/v1/pasted-pictures/{folder}/{file}, serves a saved picture by the id its stored line names, and only
that: a regular file shaped as `save` names it, of a picture type, directly in a conversation's folder under
`uploads/`, reached with no link on the way, behind the window's token. The history row carries the ids
(`pasted`), read off the stored text; the text itself is not changed. Every picture here is synthetic."""
from __future__ import annotations

import os

import pytest

from server import auth
from server.db.models import ArslanMessage
from server.services import pasted_images

PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic"
FILE = "20261201-101500-0a1b2c3d-shot.png"
TOKEN = "synthetic-pictures-token"


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    base = pasted_images.root()
    (base / "conv1").mkdir(parents=True)
    (base / "conv1" / FILE).write_bytes(PNG)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / FILE).write_bytes(b"\x89PNG not yours")
    return base, outside


def url(picture_id: str) -> str:
    return f"/api/v1/pasted-pictures/{picture_id}"


async def test_a_saved_picture_is_served_as_its_picture_type(client, uploads):
    r = await client.get(url(f"conv1/{FILE}"))
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"


async def test_each_served_type_is_a_picture_type(client, uploads):
    base, _ = uploads
    (base / "conv1" / "20261201-101500-0a1b2c3d-shot.jpg").write_bytes(b"jpeg")
    r = await client.get(url("conv1/20261201-101500-0a1b2c3d-shot.jpg"))
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert all(t.startswith("image/") and t != "image/svg+xml" for t in pasted_images.SERVED_TYPES.values())


@pytest.mark.parametrize("name", [
    "20261201-101500-0a1b2c3d-shot.txt", "20261201-101500-0a1b2c3d-shot.svg", "20261201-101500-0a1b2c3d-shot.html",
    "20261201-101500-0a1b2c3d-shot.img", "20261201-101500-0a1b2c3d-shot", f"{FILE}.ocr.txt",
])
async def test_a_file_that_is_not_a_picture_type_is_never_served(client, uploads, name):
    base, _ = uploads
    (base / "conv1" / name).write_bytes(b"<svg onload=alert(1)>")
    assert (await client.get(url(f"conv1/{name}"))).status_code == 404


async def test_a_symlink_inside_the_folder_is_refused(client, uploads):
    base, _ = uploads
    (base / "conv1" / "20261201-101500-0a1b2c3d-link.png").symlink_to(base / "conv1" / FILE)
    assert (await client.get(url("conv1/20261201-101500-0a1b2c3d-link.png"))).status_code == 404


async def test_a_symlink_pointing_outside_is_refused(client, uploads):
    base, outside = uploads
    (base / "conv1" / "20261201-101500-0a1b2c3d-out.png").symlink_to(outside / FILE)
    assert (await client.get(url("conv1/20261201-101500-0a1b2c3d-out.png"))).status_code == 404


async def test_a_symlinked_conversation_folder_is_refused(client, uploads):
    base, outside = uploads
    (base / "linked").symlink_to(outside, target_is_directory=True)
    assert (await client.get(url(f"linked/{FILE}"))).status_code == 404
    (base / "inside").symlink_to(base / "conv1", target_is_directory=True)
    assert (await client.get(url(f"inside/{FILE}"))).status_code == 404


async def test_a_directory_is_refused(client, uploads):
    base, _ = uploads
    (base / "conv1" / "20261201-101500-0a1b2c3d-dir.png").mkdir()
    assert (await client.get(url("conv1/20261201-101500-0a1b2c3d-dir.png"))).status_code == 404


async def test_a_file_that_is_not_regular_is_refused_without_waiting(client, uploads):
    base, _ = uploads
    os.mkfifo(base / "conv1" / "20261201-101500-0a1b2c3d-pipe.png")
    assert (await client.get(url("conv1/20261201-101500-0a1b2c3d-pipe.png"))).status_code == 404


@pytest.mark.parametrize("name", ["shot.png", "20261201-101500-0A1B2C3D-shot.png", "x-20261201-101500-0a1b2c3d-shot.png",
                                  "20261201-101500-0a1b2c3d-a(1).png"])
async def test_a_present_file_not_named_as_save_names_one_is_refused(client, uploads, name):
    base, _ = uploads
    (base / "conv1" / name).write_bytes(PNG)
    assert (await client.get(url(f"conv1/{name}"))).status_code == 404
    (base / "conv.1").mkdir()
    (base / "conv.1" / FILE).write_bytes(PNG)
    assert (await client.get(url(f"conv.1/{FILE}"))).status_code == 404


@pytest.mark.parametrize("picture_id", [
    f"../outside/{FILE}", f"..%2Foutside%2F{FILE}", f"%2e%2e/{FILE}", f"conv1/..%2F..%2F{FILE}",
    f"%2Ftmp%2F{FILE}", f"conv.1/{FILE}", "conv1/shot.png", "conv1/20261201-101500-0a1b2c3d-a(1).png",
    "conv1/20261201-101500-0A1B2C3D-shot.png", f"conv1/{FILE}/x", "conv1/nope-20261201-101500-0a1b2c3d-shot.png",
    "conv1", "",
])
async def test_an_id_not_shaped_as_save_names_one_is_refused(client, uploads, picture_id):
    assert (await client.get(url(picture_id))).status_code == 404, picture_id


async def test_an_encoded_slash_reaches_the_same_picture_only(client, uploads):
    """The path is decoded before it is matched: `conv1%2F<file>` is the id `conv1/<file>` itself, nothing else."""
    r = await client.get(url(f"conv1%2F{FILE}"))
    assert r.status_code == 200 and r.content == PNG


async def test_a_missing_picture_is_a_404(client, uploads):
    assert (await client.get(url("conv1/20261201-101500-0a1b2c3d-gone.png"))).status_code == 404
    assert (await client.get(url(f"conv2/{FILE}"))).status_code == 404


@pytest.mark.parametrize("picture_id", [f"/{FILE}", f"conv1//{FILE}", f"..//{FILE}", "../../etc/hosts"])
def test_the_reader_refuses_an_absolute_or_dotted_id(uploads, picture_id):
    assert pasted_images.served(picture_id) is None
    assert pasted_images.served(f"conv1/{FILE}") == (PNG, "image/png")


def test_the_root_check_holds_even_if_the_shapes_were_looser(uploads, monkeypatch):
    """Defence in depth: were `_SAFE_ID`/`_FILE` ever loosened, a `..` folder still never leaves `uploads/`."""
    import re
    base, outside = uploads
    (base.parent / FILE).write_bytes(b"\x89PNG data folder")
    monkeypatch.setattr(pasted_images, "_SAFE_ID", re.compile(r".+"))
    monkeypatch.setattr(pasted_images, "_FILE", re.compile(r".+"))
    assert pasted_images.served(f"../{FILE}") is None
    assert pasted_images.served(f"conv1/../{FILE}") is None
    assert pasted_images.served(f"conv1/{FILE}") == (PNG, "image/png")


async def test_it_needs_the_window_token_like_its_neighbours(client, uploads, monkeypatch):
    monkeypatch.setattr(auth, "active_token", lambda: TOKEN)
    assert (await client.get(url(f"conv1/{FILE}"))).status_code == 401
    assert (await client.get(url(f"conv1/{FILE}"), headers={"Authorization": "Bearer wrong"})).status_code == 401
    assert (await client.get("/api/v1/files/list", params={"path": "/x"})).status_code == 401   # as its neighbour
    r = await client.get(url(f"conv1/{FILE}"), headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200 and r.content == PNG


async def test_it_only_reads(client, uploads):
    for method in ("post", "put", "delete", "patch"):
        assert (await getattr(client, method)(url(f"conv1/{FILE}"))).status_code == 405
    assert (await client.get("/api/v1/pasted-pictures/conv1")).status_code == 404     # no listing


def _line(name: str, folder: str, file: str) -> str:
    return pasted_images.reference(name, {"name": name, "path": f"/somewhere/uploads/{folder}/{file}",
                                          "id": f"{folder}/{file}", "mime_type": "image/png", "bytes": 2048})


async def test_the_history_row_carries_the_ids_and_keeps_its_text(client, uploads):
    from server.ws.arslan import _history
    base, _ = uploads
    (base / "conv1" / "20261201-101501-0a1b2c3e-other.png").write_bytes(PNG)
    (base / "conv2").mkdir()
    (base / "conv2" / FILE).write_bytes(PNG)
    stored = "look\n" + "\n".join([_line("shot.png", "conv1", FILE), "[图片:unsaved.png]",
                                   _line("gone.png", "conv1", "20261201-101502-0a1b2c3f-gone.png"),
                                   _line("theirs.png", "conv2", FILE)])
    shown = "look\n[图片:shot.png]\n[图片:unsaved.png]\n[图片:gone.png]\n[图片:theirs.png]"
    old = "\n".join([_line("other.png", "conv1", "20261201-101501-0a1b2c3e-other.png")])
    async with client.db_maker() as db:
        db.add_all([ArslanMessage(conversation_id="conv1", role="user", content=stored, display_content=shown),
                    ArslanMessage(conversation_id="conv1", role="user", content=old),
                    ArslanMessage(conversation_id="conv1", role="user", content="no pictures"),
                    ArslanMessage(conversation_id="conv1", role="user", content="[图片:unsaved.png]")])
        await db.commit()
    rows = await _history("conv1")
    assert rows[0]["content"] == shown            # the window's copy is unchanged
    assert rows[0]["pasted"] == [{"name": "shot.png", "id": f"conv1/{FILE}"}, {"name": "unsaved.png", "id": None},
                                 {"name": "gone.png", "id": None},       # no longer saved
                                 {"name": "theirs.png", "id": None}]     # another conversation's
    assert rows[1]["pasted"] == [{"name": "other.png", "id": "conv1/20261201-101501-0a1b2c3e-other.png"}]
    assert "pasted" not in rows[2] and "pasted" not in rows[3]
    assert os.path.basename(rows[1]["pasted"][0]["id"]) in os.listdir(base / "conv1")
