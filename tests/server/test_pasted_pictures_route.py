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
from tests.server.conftest import computing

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


async def test_a_picture_saved_without_a_name_is_served_and_only_that(client, uploads):
    """v0.1.69: `save` leaves the user's file name out. The text read off one, and a file that only looks alike, are not."""
    base, _ = uploads
    for name in (new := "20261224-101500-0a1b2c3d.png", *(others := (f"{new}.ocr.txt", "20261224-101500-0a1b2c3d", "20261224-101500-0a1b2c3d.",
                                                                    "20261224-101500-0a1b2c3d.x.png", "20261224-101500-0a1b2c3dx.png"))):
        (base / "conv1" / name).write_bytes(PNG)
    assert (await client.get(url(f"conv1/{new}"))).content == PNG
    for name in others:
        assert (await client.get(url(f"conv1/{name}"))).status_code == 404, name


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


# --- Review fixes (max security review of #1433) ---------------------------------------------------------------------

def _swap_after_realpath(monkeypatch, swap):
    """Run `swap` once, right after `served`'s name check (os.path.realpath) and before its open: a process that
    replaces a folder or a file between the check and the open."""
    real_realpath = os.path.realpath
    done = []

    def swapping(p, *a, **k):
        out = real_realpath(p, *a, **k)
        if not done and str(p).endswith(FILE):       # served's check of the picture's own path, not root()'s
            done.append(True)
            swap()
        return out
    monkeypatch.setattr(os.path, "realpath", swapping)


def test_a_conversation_folder_swapped_for_a_link_after_the_check_is_refused(uploads, monkeypatch):
    """The folder is opened refusing a link (O_NOFOLLOW / O_NOFOLLOW_ANY): swapped for a link to another
    conversation's folder (which the descriptor's judgement alone would let through, it is in `uploads/` too), it
    serves nothing."""
    base, _ = uploads
    (base / "conv2").mkdir()
    (base / "conv2" / FILE).write_bytes(b"\x89PNG another conversation")

    def swap():
        os.rename(base / "conv1", base / "conv1.real")
        os.symlink(base / "conv2", base / "conv1", target_is_directory=True)
    _swap_after_realpath(monkeypatch, swap)
    assert pasted_images.served(f"conv1/{FILE}") is None


def test_a_folder_followed_where_links_on_the_way_are_not_refused_is_judged_where_it_is(uploads, monkeypatch):
    """Where the open can follow a link on the way (no O_NOFOLLOW_ANY), the open folder is judged where its descriptor
    really is: a folder outside `uploads/` swapped in serves nothing."""
    base, outside = uploads
    monkeypatch.setattr(pasted_images, "_NOFOLLOW_OPEN", 0)

    def swap():
        os.rename(base / "conv1", base / "conv1.real")
        os.symlink(outside, base / "conv1", target_is_directory=True)
    _swap_after_realpath(monkeypatch, swap)
    assert pasted_images.served(f"conv1/{FILE}") is None


def test_a_file_swapped_for_a_link_after_the_check_is_refused(uploads, monkeypatch):
    base, outside = uploads

    def swap():
        os.unlink(base / "conv1" / FILE)
        os.symlink(outside / FILE, base / "conv1" / FILE)
    _swap_after_realpath(monkeypatch, swap)
    assert pasted_images.served(f"conv1/{FILE}") is None


def test_a_hard_link_to_another_file_is_refused(uploads):
    """`save` writes each picture new (O_EXCL): a file with a second name is not one it wrote."""
    base, outside = uploads
    secret = outside / "key"
    secret.write_bytes(b"SYNTHETIC-SECRET")
    os.link(secret, base / "conv1" / "20261201-101500-0a1b2c3d-hl.png")
    assert pasted_images.served("conv1/20261201-101500-0a1b2c3d-hl.png") is None
    assert pasted_images.served(f"conv1/{FILE}") == (PNG, "image/png")


def test_a_file_over_the_size_cap_is_refused(uploads):
    base, _ = uploads
    name = "20261201-101500-0a1b2c3d-big.png"
    with open(base / "conv1" / name, "wb") as f:
        f.truncate(pasted_images.MAX_INPUT_BYTES + 1)
    assert pasted_images.served(f"conv1/{name}") is None


class _Handle:
    """A read handle standing in for the real one: records whether the descriptor still waits on nothing (O_NONBLOCK)
    when read, and can come back short or empty-handed."""

    def __init__(self, real, result, seen):
        self.real, self.result, self.seen = real, result, seen

    def fileno(self):
        return self.real.fileno()

    def read(self, n=-1):
        import fcntl
        self.seen.append(bool(fcntl.fcntl(self.real.fileno(), fcntl.F_GETFL) & os.O_NONBLOCK))
        data = self.real.read(n)
        return data if self.result == "real" else None if self.result is None else data[: len(data) // 2]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.real.close()


def _reads(monkeypatch, result):
    seen: list[bool] = []
    real_fdopen = os.fdopen
    monkeypatch.setattr(os, "fdopen", lambda fd, *a, **k: _Handle(real_fdopen(fd, *a, **k), result, seen))
    return seen


def test_the_file_is_read_with_its_descriptor_blocking(uploads, monkeypatch):
    """#1143: O_NONBLOCK only keeps a FIFO from waiting at the open; it is cleared before the read, so a regular file
    is read whole (a network or cloud volume too)."""
    seen = _reads(monkeypatch, "real")
    assert pasted_images.served(f"conv1/{FILE}") == (PNG, "image/png")
    assert seen == [False]


@pytest.mark.parametrize("result", [None, "short"])
async def test_a_read_that_comes_back_empty_handed_or_short_is_a_404(client, uploads, monkeypatch, result):
    _reads(monkeypatch, result)
    assert (await client.get(url(f"conv1/{FILE}"))).status_code == 404


def test_shown_gives_an_id_only_to_a_served_picture_type(uploads):
    base, _ = uploads
    odd = "20261201-101500-0a1b2c3e-odd.img"
    (base / "conv1" / odd).write_bytes(b"not served")
    text = "\n".join([_line("shot.png", "conv1", FILE), _line("odd.img", "conv1", odd)])
    assert pasted_images.shown(text, [base / "conv1"]) == [{"name": "shot.png", "id": f"conv1/{FILE}"},
                                                           {"name": "odd.img", "id": None}]


def test_shown_never_sends_the_stored_path_as_a_name(uploads):
    """A picture line that doesn't parse (here: not a picture's type) is shown by its name only, up to where the stored
    line names where it was saved."""
    base, _ = uploads
    stored = "\n".join([_line("shot.png", "conv1", FILE),
                        pasted_images.reference("odd.pdf", {"name": "odd.pdf", "id": "conv1/x.pdf",
                                                            "path": "/Users/someone/data/uploads/conv1/x.pdf",
                                                            "mime_type": "application/pdf", "bytes": 10})])
    got = pasted_images.shown(stored, [base / "conv1"])
    assert got[1] == {"name": "odd.pdf", "id": None}
    assert all("saved at" not in e["name"] and "/Users/someone" not in e["name"] for e in got)


def test_shown_never_parses_a_line_longer_than_any_stored_one(uploads):
    """A real stored line is under ~4.4 KB; one longer than `MAX_LINE` is never matched (so a crafted line can't make
    the line pattern's backtracking add up), and gets no id even when it would parse."""
    base, _ = uploads
    long_name = "n" * pasted_images.MAX_LINE
    assert pasted_images.shown(_line(long_name, "conv1", FILE), [base / "conv1"]) == []
    assert pasted_images.shown(_line("shot.png", "conv1", FILE), [base / "conv1"])[0]["id"] == f"conv1/{FILE}"
    crafted = pasted_images.PICTURE_LINE + ", saved at / (image/a, " * 20_000
    with computing() as took:
        assert pasted_images.shown("\n".join([crafted] * 5), [base / "conv1"]) == []
    assert took.seconds < 1.0


async def test_rows_the_user_did_not_type_get_no_pictures(client, uploads):
    """A sub-session's brief (the commander's words) and a side chat's reply brought back are user-role rows the model
    wrote: their picture lines name nothing to show, by the row's source (framed or not)."""
    from server.orchestrator import untrusted
    from server.services import side_chats, sub_sessions
    from server.ws.arslan import _history
    text = "please look\n" + _line("x.png", "conv1", FILE)
    async with client.db_maker() as db:
        db.add_all([
            ArslanMessage(conversation_id="conv1", role="user", content=untrusted.sub_session_brief(text),
                          display_content=text, source=sub_sessions.BRIEF_SOURCE),
            ArslanMessage(conversation_id="conv1", role="user", content=untrusted.brought_back(text),
                          display_content=text, source=side_chats.BACK_SOURCE),
            ArslanMessage(conversation_id="conv1", role="user", content=text, source=sub_sessions.BRIEF_SOURCE),
            ArslanMessage(conversation_id="conv1", role="user", content=text, source=side_chats.BACK_SOURCE),
            ArslanMessage(conversation_id="conv1", role="user", content=text),
            ArslanMessage(conversation_id="conv1", role="user", content=text, source="phone"),
        ])
        await db.commit()
    rows = await _history("conv1")
    assert ["pasted" in r for r in rows] == [False, False, False, False, True, True]
    assert rows[4]["pasted"] == [{"name": "x.png", "id": f"conv1/{FILE}"}]
