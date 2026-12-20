"""A picture a connected server's tool returns is shown in the chat (server/mcp/pictures.keep): the bytes the model
gets, stored with the run under Arslan's own name and marked with the tool they came from, never as a file the run
made. And the picture is in what is sent: a whole turn runs here against a fake model endpoint on this Mac, over real
HTTP, for each provider's request shape. No real server, no browser, no paid call."""
import asyncio
import base64
import hashlib
import io
import json
import os
import sqlite3
import threading
import time
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PIL import Image

from arslan.execution_budget import Budget, Limits, scope
from arslan.llm import param_heal
from arslan.llm.adapter import LLMAdapter
from server.db.models import ArslanMessage, MCPServer, Run, Tool, Toolset
from server.mcp import pictures
from server.orchestrator import model_step, recovery_hints, tool_loop
from server.services import artifact_store, execution_context, host_run, ocr_fallback, phone_reads, run_process
from server.ws import arslan as ws_arslan
from tests.server.test_mcp_executor import _a_yes_to_every_card  # noqa: F401
from tests.server.test_mcp_pictures import answer, encoded, pic, png_claiming, text

KEY = "mcp_2__shot"
SOURCE = {"server": "Playwright", "tool": "shot"}
ROOT = artifact_store.root               # the real place, before the fixture below moves it


@pytest.fixture(autouse=True)
def artifacts(tmp_path, monkeypatch):
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "artifacts")
    return tmp_path / "artifacts"


async def seed(maker, label="Playwright", name="shot"):
    async with maker() as db:
        db.add(MCPServer(id=2, label=label, command="x", args=[], env=None, status="connected", state="ready"))
        db.add(Toolset(key="mcp_2", name="p", description="d", tier="orchestrator", status="registered"))
        await db.flush()
        db.add(Tool(key=KEY, toolset_key="mcp_2", description="Take a picture", tier="safe", status="wired",
                    input_schema={}, external_name=name))
        await db.commit()


def returns(monkeypatch, *blocks, error=False):
    from server.mcp import session

    async def fake(server, name, args):
        return answer(*blocks, error=error)
    monkeypatch.setattr(session.manager, "call_tool", fake)


async def kept(*blocks, monkeypatch, run=7, name="shot", error=False, budget=None):
    """One call through the executor and the loop's last stage's keep, in run `run`."""
    from server.mcp import executor
    returns(monkeypatch, *blocks, error=error)
    result = await executor.MCPProxyExecutor(server_id=2, external_name=name).execute({})
    with execution_context.bind_run(run):
        if budget is None:
            return await pictures.keep(result)
        with scope(budget):
            return await pictures.keep(result)


def recorded(result):
    events, convo, trace = [], [], []
    out = tool_loop._record_tool_result(KEY, {}, result, events.append, trace, "", convo)
    return out, events[0], convo[-1], trace


# ── what is kept, and as what ─────────────────────────────────────────────────────────────────────

async def test_the_same_bytes_are_kept_under_arslans_name_with_their_source(execution_db, monkeypatch, artifacts):
    await seed(execution_db)
    sent = pic()
    result = await kept(text("the page"), sent, pic(encoded(color=(1, 2, 3))), monkeypatch=monkeypatch)
    out, event, message, trace = recorded(result)
    assert [p["from_tool"] for p in event["pictures"]] == [SOURCE, SOURCE]
    for shown, image in zip(event["pictures"], message["_images"], strict=True):
        data = (artifacts / shown["filename"]).read_bytes()
        assert data == base64.b64decode(image["data"]) and shown["sha256"] == hashlib.sha256(data).hexdigest()
        assert shown["title"] == "tool-picture.png" and shown["media_type"] == "image/png"
    assert event["artifacts"] == [] and event["artifact"] is None            # never among what the run made
    for elsewhere in (out, trace, message["content"]):                       # nor told to the model or the trace
        assert "tool-picture" not in json.dumps(elsewhere) and "picture_from" not in json.dumps(elsewhere)


async def test_nothing_the_server_names_decides_where_or_as_what(execution_db, monkeypatch, artifacts):
    name = "../../x\u202e.svg"
    await seed(execution_db, label="<b>evil</b>\u202e\n/../", name=name)
    block = pic(encoded("JPEG"), mime="image/svg+xml")
    block.name, block.uri = "../../.ssh/authorized_keys", "file:///etc/passwd"
    result = await kept(text("saved as /tmp/../evil.html"), block, monkeypatch=monkeypatch, name=name)
    [shown] = result["picture_files"]
    assert shown["title"] == "tool-picture.png" and shown["filename"].startswith("run_7_")
    assert (artifacts / shown["filename"]).read_bytes().startswith(b"\x89PNG")       # Arslan's own encoding
    assert shown["from_tool"] == {"server": "<b>evil</b> /../", "tool": "../../x.svg"}      # cleaned words, shown as text
    assert sorted(p.name for p in artifacts.iterdir()) == sorted([shown["filename"], shown["filename"] + ".manifest.json"])


SVG = base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>").decode()


@pytest.mark.parametrize("data", [SVG, png_claiming(30000, 30000), "not base64!", base64.b64encode(b"<html>").decode()])
async def test_a_picture_the_check_refuses_is_not_kept(execution_db, monkeypatch, artifacts, data):
    await seed(execution_db)
    result = await kept(pic(data), monkeypatch=monkeypatch)
    assert "pictures" not in recorded(result)[1] and not artifacts.exists()


async def test_no_picture_or_no_run_or_another_tools_picture_keeps_nothing(execution_db, monkeypatch, artifacts):
    await seed(execution_db)
    assert "pictures" not in recorded(await kept(text("just words"), monkeypatch=monkeypatch))[1]
    look = {"ok": True, "images": [{"mime_type": "image/png", "data": encoded()}], "image_label": "Notes"}
    with execution_context.bind_run(7):
        assert await pictures.keep(look) is look             # a desktop look or read_file's: never stored
    returns(monkeypatch, pic())
    from server.mcp import executor
    outside_a_run = await pictures.keep(await executor.MCPProxyExecutor(server_id=2, external_name="shot").execute({}))
    assert "picture_from" not in json.dumps(recorded(outside_a_run)[0]) and not artifacts.exists()


async def test_an_errors_picture_is_kept_too(execution_db, monkeypatch):
    await seed(execution_db)
    result = await kept(text("boom"), pic(), monkeypatch=monkeypatch, error=True)
    assert result["ok"] is False and len(result["picture_files"]) == 1


# ── the run's limits ──────────────────────────────────────────────────────────────────────────────

async def test_past_the_file_count_the_model_still_gets_it_and_the_chat_says_so(execution_db, monkeypatch):
    await seed(execution_db)
    for n in range(artifact_store.MAX_FILES - 1):
        artifact_store.store_bytes(7, f"{n}.txt", b"x")
    result = await kept(text("the page"), pic(), pic(), monkeypatch=monkeypatch)
    assert len(result["picture_files"]) == 1                   # it counts with the files, and the last place is used
    out, event, message, _ = recorded(result)
    assert len(message["_images"]) == 2
    said = "1 picture not kept in the chat: this answer already has 32 files, the most one run can hold."
    assert event["summary"] == f"{said} the page" and said in message["content"]
    assert run_process.plain(KEY, {}, out, ok=True)["head"]["lines"][:2] == [said, "the page"]
    assert said in json.dumps(run_process.plain(KEY, {}, {}, ok=True, summary=event["summary"]))    # stored cut


SHOWN = "Shown to the user in this chat and kept with the answer; no need to save it or take it again."


async def test_the_model_is_told_a_kept_picture_is_shown_and_only_a_kept_one(execution_db, monkeypatch):
    await seed(execution_db)
    one = await kept(text("the page"), pic(), monkeypatch=monkeypatch)
    assert one["pictures"].endswith(f"px. {SHOWN}") and len(one["picture_files"]) == 1
    for n in range(artifact_store.MAX_FILES - 2):                  # the picture above is one file: room for one more
        artifact_store.store_bytes(7, f"{n}.txt", b"x")
    some = await kept(text("the page"), pic(), pic(), monkeypatch=monkeypatch)       # room for one of the two
    assert len(some["picture_files"]) == 1 and SHOWN not in some["pictures"]
    assert "Only 1 of these 2 pictures were shown to the user in this chat" in some["pictures"]
    assert some["pictures"].endswith("the other 1 were not.")
    none = await kept(text("the page"), pic(), monkeypatch=monkeypatch)              # no room at all
    assert none["picture_files"] == [] and "shown" not in none["pictures"].lower() and "kept with" not in none["pictures"]


async def test_tools_pictures_take_half_the_files_and_attach_file_still_has_room(execution_db, tmp_path, monkeypatch):
    from server.registry import file_tools
    from server.services import file_reader
    await seed(execution_db)
    half = artifact_store.MAX_FILES // 2
    assert half == 16
    for n in range(half):
        result = await kept(pic(), monkeypatch=monkeypatch)
        assert len(result["picture_files"]) == 1 and "picture_not_kept" not in result, n
    result = await kept(text("the page"), pic(), monkeypatch=monkeypatch)
    out, event, message, _ = recorded(result)
    said = "1 picture not kept in the chat: this answer already has 16 pictures from tools, the most one run keeps."
    assert event["summary"] == f"{said} the page" and said in message["content"] and "pictures" not in event
    assert len(message["_images"]) == 1                                                # the model still gets it
    assert len(artifact_store.list_artifacts(7)) == half

    async def readable():
        return [tmp_path.resolve()]
    monkeypatch.setattr(file_reader, "roots", readable)
    (tmp_path / "report.md").write_text("# hi")
    with execution_context.bind_run(7):
        for n in range(artifact_store.MAX_FILES - half):
            assert (await file_tools.AttachFileExecutor().execute({"path": str(tmp_path / "report.md")}))["ok"], n
        assert not (await file_tools.AttachFileExecutor().execute({"path": str(tmp_path / "report.md")}))["ok"]


async def test_calls_at_the_same_time_stay_under_the_limit(execution_db, monkeypatch):
    """Read-only calls run in parallel, each storing in a thread of its own."""
    half, stored = artifact_store.MAX_FILES // 2, artifact_store.store_bytes

    def slow(*a, **kw):
        time.sleep(0.02)                                # between the count and the write
        return stored(*a, **kw)
    monkeypatch.setattr(artifact_store, "store_bytes", slow)
    result = {"ok": True, "picture_from": SOURCE, "images": [{"mime_type": "image/png", "data": encoded()}]}
    with execution_context.bind_run(7):
        results = await asyncio.gather(*(pictures.keep(dict(result)) for _ in range(half + 8)))
    assert len(artifact_store.list_artifacts(7)) == half == sum(len(r["picture_files"]) for r in results)
    assert sum("picture_not_kept" in r for r in results) == 8


async def test_a_picture_sent_as_jpeg_is_stored_under_a_jpegs_name(execution_db, monkeypatch, artifacts):
    await seed(execution_db)
    noise = io.BytesIO()
    Image.frombytes("RGB", (800, 600), os.urandom(800 * 600 * 3)).save(noise, format="PNG")
    result = await kept(pic(base64.b64encode(noise.getvalue()).decode()), monkeypatch=monkeypatch)
    [shown] = result["picture_files"]
    assert (shown["title"], shown["media_type"]) == ("tool-picture.jpg", "image/jpeg")
    assert (artifacts / shown["filename"]).read_bytes().startswith(b"\xff\xd8")


async def test_past_the_size_budget_it_is_not_kept_and_the_turn_goes_on(execution_db, monkeypatch):
    await seed(execution_db)
    size = len(base64.b64decode(encoded()))
    budget = Budget(Limits(artifact_bytes=size * 3 // 2))
    result = await kept(pic(), pic(), monkeypatch=monkeypatch, budget=budget)
    assert len(result["picture_files"]) == 1 and len(result["images"]) == 2
    assert "file budget" in result["picture_not_kept"]
    assert 0 < budget.artifact_bytes <= budget.limits.artifact_bytes and budget.stop_reason is None


async def test_a_disk_that_refuses_never_fails_the_call(execution_db, monkeypatch):
    await seed(execution_db)

    def full(*a, **kw):
        raise OSError("disk full")
    monkeypatch.setattr(artifact_store, "store_bytes", full)
    result = await kept(text("the page"), pic(), monkeypatch=monkeypatch)
    assert result["ok"] and result["images"] and "could not be saved" in result["picture_not_kept"]


# ── apart from what the run made ──────────────────────────────────────────────────────────────────

async def test_it_is_in_the_history_apart_from_the_files_and_not_offered_to_the_phone(client, monkeypatch):
    async with client.db_maker() as db:
        db.add(Run(id=7, conversation_id="trip", user_message="look"))
        await db.flush()
        db.add(ArslanMessage(id=1, conversation_id="trip", role="arslan", content="Done", run_id=7,
                             timestamp=datetime(2026, 12, 20)))
        await db.commit()
    made = artifact_store.store_bytes(7, "report.md", b"# hi")
    shown = [artifact_store.store_bytes(7, "tool-picture.png", b"png%d" % n, from_tool=SOURCE) for n in range(25)]
    [row] = await ws_arslan._history("trip")
    assert row["files"] == [made]                                   # 25 pictures never push a file out
    assert row["pictures"] == shown[-20:]
    for n in (1, 12, 19, 20, 21, 25):                               # every count under, at and over the cap
        artifact_store.delete_tool_pictures([7])
        shown = [artifact_store.store_bytes(7, "tool-picture.png", b"png%d" % i, from_tool=SOURCE) for i in range(n)]
        assert artifact_store.artifacts_by_run([7], tool_pictures=True)[7] == [made, *shown[-20:]], n
    listed = (await client.get("/api/v1/conversations/trip/files")).json()["files"]
    assert [f["title"] for f in listed] == ["report.md"]
    assert [f["name"] for f in phone_reads.run_files(7)] == ["report.md"] and phone_reads.artifact_counts() == {7: 1}
    async with client.db_maker() as db:
        assert (await phone_reads.activity(db))["files"] == 1       # "files made today" on the phone
    assert (await client.get(f"/api/v1/phone/files/{made['filename']}")).status_code == 200
    assert (await client.get(f"/api/v1/phone/files/{shown[0]['filename']}")).status_code == 404
    got = await client.get(shown[0]["url"])
    assert got.status_code == 200 and got.content == b"png0" and "attachment" in got.headers["content-disposition"]
    assert got.headers["cache-control"] == "no-store"               # a deleted picture is in no cache of WebKit's


async def test_the_phones_count_reads_the_mark_not_the_bytes_and_survives_a_delete(client, artifacts, monkeypatch):
    artifact_store.store_bytes(7, 'about "from_tool".md', b"# hi")
    gone = shot(7)
    (artifacts / "run_7_x.png.manifest.json").write_text("[" * 5000)
    glob = type(artifacts).glob

    def listed(self, pattern):
        found = list(glob(self, pattern))
        (artifacts / f"{gone['filename']}.manifest.json").unlink(missing_ok=True)
        return found
    monkeypatch.setattr(type(artifacts), "glob", listed)
    async with client.db_maker() as db:
        assert (await phone_reads.activity(db))["files"] == 1


async def test_a_jobs_result_shows_its_own_pictures_live_and_after_a_reload(execution_db, monkeypatch):
    from server.services import background_jobs, run_registry, turn_undo
    from server.api import phone, runs
    async with execution_db() as db:
        db.add(Run(id=7, conversation_id="trip", user_message="look", status="recorded", total_ms=5))
        await db.commit()
    shown, made = shot(7), artifact_store.store_bytes(7, "report.md", b"# hi")
    frames = []
    run_registry.attach_sink("trip", frames.append)
    try:
        job = background_jobs.Job(job_id="j", conversation_id="trip", goal="g", acceptance=[], outside_seen=False,
                                  run_id=7, outcome="done")
        await background_jobs._report(job, "Done")
    finally:
        run_registry.detach_sink("trip", frames.append)
    [live] = [f for f in frames if f["type"] == "message"]
    [row] = await ws_arslan._history("trip")
    for said in (live, row):
        assert said["run_id"] == 7 and said["pictures"] == [shown] and said["files"] == [made], said
    assert live["process"] == row["process"]
    async with execution_db() as db:
        assert await runs.run_origins(db, [await db.get(Run, 7)]) == {7: "job"}
        with pytest.raises(turn_undo.Refused, match="job"):                          # never taken for the chat's turn
            await turn_undo._find(db, 7)
        said = phone._phone_message(await db.get(ArslanMessage, row["message_id"]))
    assert said["run_id"] == 7 and [f["name"] for f in said["attachments"]] == ["report.md"]


async def test_a_jobs_result_is_posted_live_also_when_what_it_made_cant_be_read(execution_db, monkeypatch):
    from server.services import background_jobs, run_registry
    async with execution_db() as db:
        db.add(Run(id=7, conversation_id="trip", user_message="look"))
        await db.commit()

    def broken(*a, **kw):
        raise OSError("gone")
    monkeypatch.setattr(artifact_store, "artifacts_by_run", broken)
    frames = []
    run_registry.attach_sink("trip", frames.append)
    try:
        await background_jobs._report(background_jobs.Job(
            job_id="j", conversation_id="trip", goal="g", acceptance=[], outside_seen=False, run_id=7,
            outcome="done"), "Done")
    finally:
        run_registry.detach_sink("trip", frames.append)
    assert [f["content"] for f in frames if f["type"] == "message"] == ["Done"]


async def test_read_file_and_attach_file_refuse_the_stored_copy(execution_db, tmp_path, monkeypatch):
    from server import config
    from server.registry import file_tools
    monkeypatch.setattr(artifact_store, "root", ROOT)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "arslan-data"))
    assert artifact_store.root() == config.data_dir() / "artifacts"
    shown = artifact_store.store_bytes(7, "tool-picture.png", base64.b64decode(encoded()), from_tool=SOURCE)
    path = str(artifact_store.root() / shown["filename"])
    with execution_context.bind_run(7):
        read = await file_tools.ReadFileExecutor().execute({"path": path})
        attached = await file_tools.AttachFileExecutor().execute({"path": path})
    for refused in (read, attached):
        assert refused["ok"] is False and "not found" not in refused["error"], refused


# ── gone with the conversation ────────────────────────────────────────────────────────────────────

@pytest.fixture
def marks():
    from server.services import sub_sessions
    yield sub_sessions._deleted
    sub_sessions._reset_for_tests()


def shot(run):
    return artifact_store.store_bytes(run, "tool-picture.png", b"png", from_tool=SOURCE)


def on_disk(folder):
    return sorted(p.name for p in folder.iterdir())


def both(*items):
    return sorted(n for i in items for n in (i["filename"], i["filename"] + ".manifest.json"))


async def family(client):
    """trip (runs 7 and 8, a job's), its sub-session kid (9) with a grandkid (11), and another chat (70)."""
    from server.services import sub_sessions
    async with client.db_maker() as db:
        await sub_sessions.create_child(db, "trip", "kid")
        await sub_sessions.create_child(db, "kid", "grandkid")
        for run, conversation in ((7, "trip"), (8, "trip"), (9, "kid"), (11, "grandkid"), (70, "other")):
            db.add(Run(id=run, conversation_id=conversation, user_message="look"))
        await db.commit()


async def test_deleting_the_conversation_deletes_its_tools_pictures_only(client, artifacts, marks):
    await family(client)
    report = artifact_store.store_bytes(7, "tool-picture.png", b"the run's own file of that name")
    for run in (7, 7, 8, 9, 11):
        shot(run)
    other = shot(70)
    gone = await client.delete("/api/v1/conversations/trip", params={"sub_sessions": "delete"})
    assert gone.status_code == 200
    assert on_disk(artifacts) == both(report, other)
    async with client.db_maker() as db:
        assert all([await db.get(Run, n) for n in (7, 8, 9, 11, 70)])                  # every run stays


async def test_kept_sub_sessions_keep_theirs(client, artifacts, marks):
    await family(client)
    shot(7)
    kid, grandkid = shot(9), shot(11)
    gone = await client.delete("/api/v1/conversations/trip", params={"sub_sessions": "keep"})
    assert gone.status_code == 200 and gone.json()["kept"] == ["kid"]
    assert on_disk(artifacts) == both(kid, grandkid)


async def test_one_that_cant_be_deleted_stops_nothing_and_goes_at_the_next_start(client, artifacts, marks, monkeypatch,
                                                                              caplog):
    await family(client)
    shown, report = [shot(7) for _ in range(3)], artifact_store.store_bytes(8, "report.md", b"# hi")
    stuck, unlink = shown[1], os.unlink

    def refuse(path, *a, **kw):
        if path == stuck["filename"]:
            raise PermissionError("held")
        return unlink(path, *a, **kw)
    with monkeypatch.context() as m:
        m.setattr(os, "unlink", refuse)
        assert (await client.delete("/api/v1/conversations/trip", params={"sub_sessions": "keep"})).status_code == 200
    assert on_disk(artifacts) == both(stuck, report)
    assert "run 7 could not be deleted: PermissionError" in caplog.text
    other, kid = shot(70), shot(9)                                 # kid lives on, with a context row of its own
    assert await pictures.sweep() == 1
    assert on_disk(artifacts) == both(report, other, kid)


async def test_a_folder_that_cant_be_read_never_fails_the_delete(client, artifacts, marks, tmp_path, caplog):
    await family(client)
    shot(7)
    artifacts.rename(tmp_path / "elsewhere")
    artifacts.symlink_to(tmp_path / "elsewhere")                                       # no link is followed
    assert (await client.delete("/api/v1/conversations/trip", params={"sub_sessions": "delete"})).status_code == 200
    assert len(on_disk(tmp_path / "elsewhere")) == 2 and "were not deleted" in caplog.text


def test_links_and_manifests_that_name_another_file_reach_nothing(artifacts, tmp_path):
    outside = tmp_path / "mine.png"
    outside.write_bytes(b"mine")
    linked, other, honest = shot(7), shot(70), shot(7)
    (artifacts / linked["filename"]).unlink()
    (artifacts / linked["filename"]).symlink_to(outside)                               # the link goes, not its target
    for n, named in enumerate((other["filename"], "../mine.png", str(outside))):
        (artifacts / f"run_7_{n}_x.png.manifest.json").write_text(json.dumps(
            {"run_id": 7, "filename": named, "from_tool": SOURCE}))
    far = tmp_path / "far.json"
    far.write_text(json.dumps({"run_id": 7, "filename": "run_7_far.png", "from_tool": SOURCE}))
    (artifacts / "run_7_far.png").write_bytes(b"x")
    (artifacts / "run_7_far.png.manifest.json").symlink_to(far)
    assert artifact_store.delete_tool_pictures([7]) == 2
    left = on_disk(artifacts)
    assert outside.read_bytes() == b"mine" and far.exists() and "run_7_far.png" in left
    assert set(both(other)) <= set(left) and not set(both(linked, honest)) & set(left)


def test_a_manifest_that_isnt_the_pictures_own_deletes_nothing(artifacts):
    """Its run and its file must be the ones its name says, also within one run."""
    report = artifact_store.store_bytes(7, "report.md", b"# hi")
    for n, says in enumerate(({"run_id": 70, "filename": "run_7_0.png"}, {"run_id": 7, "filename": report["filename"]})):
        (artifacts / f"run_7_{n}.png").write_bytes(b"x")
        (artifacts / f"run_7_{n}.png.manifest.json").write_text(json.dumps({**says, "from_tool": SOURCE}))
    before = on_disk(artifacts)
    assert artifact_store.delete_tool_pictures([7]) == 0 and on_disk(artifacts) == before


def test_a_manifest_too_deep_to_read_stops_no_delete(artifacts):
    shot(7)
    for n in range(3):                                          # whichever the folder lists first
        (artifacts / f"run_7_{n}.png.manifest.json").write_text("[" * 16_000)
    assert artifact_store.delete_tool_pictures([7]) == 1 and len(on_disk(artifacts)) == 3


async def test_the_start_sweeps_them(execution_db, tmp_path, monkeypatch, artifacts, marks):
    """Through the real start (server.main.lifespan), up to the MCP servers."""
    from fastapi import FastAPI

    from server import auth, config, main, token_bootstrap
    from server.registry import seeder
    from server.services import crypto_boot, native_locale, sub_sessions
    async with execution_db() as db:
        db.add(Run(id=7, conversation_id="gone", user_message="look"))
        await sub_sessions.tombstone(db, ["gone"])
        await db.commit()
    shot(7)
    left = []

    class _BootWentOn(Exception):
        pass

    async def boot_mcp():
        raise _BootWentOn

    async def nothing(*args, **kwargs):
        return None
    sweep = pictures.sweep

    async def swept():
        removed = await sweep()
        left.append(on_disk(artifacts))
        return removed
    monkeypatch.setattr(pictures, "sweep", swept)
    monkeypatch.setattr(main, "engine", execution_db.kw["bind"])
    monkeypatch.setattr(config, "settings", SimpleNamespace(db_path=tmp_path / "unused.db", spawns_dir=tmp_path / "spawns"))
    monkeypatch.setattr(token_bootstrap, "bootstrap_api_token", lambda _: None)
    monkeypatch.setattr(auth, "active_token", lambda: "synthetic-only")
    monkeypatch.setattr(main, "_validate_settings", lambda *a, **k: None)
    monkeypatch.setattr(main, "_log_data_location", lambda _: None)
    monkeypatch.setattr(crypto_boot, "resolve_and_adopt_salt", lambda _: None)
    monkeypatch.setattr(crypto_boot, "migrate_legacy_ciphertext", lambda _: None)
    monkeypatch.setattr(native_locale, "sync", nothing)
    monkeypatch.setattr(seeder, "seed_registry", nothing)
    monkeypatch.setattr(main, "_boot_mcp", boot_mcp)
    with pytest.raises(_BootWentOn):
        async with main.lifespan(FastAPI()):
            pytest.fail("must stop at the MCP boot")
    assert left == [[]]


# ── backups ───────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def profile(tmp_path, artifacts):
    """A data folder: a file the run made, titled like the mark, and three pictures; one manifest can't be read."""
    sqlite3.connect(tmp_path / "arslan.db").close()
    own = artifact_store.store_bytes(7, 'about "from_tool".md', b"# hi")
    for _ in range(3):
        shot(7)
    (artifacts / "run_7_odd.png").write_bytes(b"x")
    (artifacts / "run_7_odd.png.manifest.json").write_text("[" * 5000)
    return SimpleNamespace(data=tmp_path, own=[*both(own), "run_7_odd.png", "run_7_odd.png.manifest.json"],
                           all=on_disk(artifacts))


def restored(archive, where):
    """What a backup's artifacts folder is after a restore."""
    from server.services import backup
    backup.restore(archive, where)
    return on_disk(where / "artifacts")


def test_the_upgrade_backup_never_takes_them_nor_room_for_them(profile, monkeypatch):
    """So no number of pictures fails it, and with it the app's start."""
    from server.services import backup, upgrade_backup
    monkeypatch.setattr(backup, "MAX_FILES", 5)                                        # the database and the run's own
    big = shot(7)
    with open(profile.data / "artifacts" / big["filename"], "wb") as handle:
        handle.truncate(400 * 2**20)                                                   # sparse: no real disk used
    monkeypatch.setattr(upgrade_backup.shutil, "disk_usage", lambda p: SimpleNamespace(free=200 * 2**20))
    archive = upgrade_backup.create(profile.data / "arslan.db", "0090", "0091")
    assert "artifacts: tools' pictures" in json.loads(zipfile.ZipFile(archive).read("manifest.json"))["excluded"]
    assert restored(archive, profile.data / "back") == sorted(profile.own)
    upgrade_backup.check_space(profile.data / "arslan.db")             # nor a regular one, where it leaves them out
    monkeypatch.setattr(backup, "MAX_FILES", 10_000)
    upgrade_backup.check_space(profile.data / "arslan.db", include_uploads=False)
    with pytest.raises(OSError):                                       # where it takes them, it needs the room
        upgrade_backup.check_space(profile.data / "arslan.db")


@pytest.mark.parametrize("over", [None, "files", "bytes", "uploads", "spawns"])
def test_a_regular_backup_leaves_them_out_only_when_they_would_pass_a_limit(profile, monkeypatch, over):
    """Counted last, so they never push out, or fail, anything else."""
    from server.services import backup
    data, files = profile.data, 1 + len(profile.all)
    if over in ("uploads", "spawns"):
        (data / over).mkdir()
        (data / over / "a.png").write_bytes(b"mine")
    size = backup.create(data, data / "all.zip")["bytes"]
    monkeypatch.setattr(backup, "MAX_TOTAL" if over == "bytes" else "MAX_FILES",
                        size - 1 if over == "bytes" else files - (over == "files"))
    result = backup.create(data, data / "b.zip")
    kept_files = restored(data / "b.zip", data / "back")
    if over is None:
        assert kept_files == profile.all and "skipped" not in result
        return
    assert kept_files == sorted(profile.own)
    [left] = result["skipped"]
    assert left == {"folder": "artifacts: tools' pictures", "reason": "over the backup's size or file-count limit",
                    "files": 6, "bytes": left["bytes"]}
    assert any(e.startswith("artifacts: tools' pictures (") for e in
               json.loads(zipfile.ZipFile(data / "b.zip").read("manifest.json"))["excluded"])
    if over in ("uploads", "spawns"):
        assert (data / "back" / over / "a.png").read_bytes() == b"mine"


def test_a_backup_just_at_the_size_limit_restores(profile, monkeypatch):
    from server.services import backup
    data = profile.data
    monkeypatch.setattr(backup, "MAX_TOTAL", backup.create(data, data / "all.zip")["bytes"])
    assert "skipped" not in backup.create(data, data / "b.zip")
    assert restored(data / "b.zip", data / "back") == profile.all


async def test_a_turn_still_running_while_its_conversation_is_deleted_leaves_none(execution_db, monkeypatch, artifacts,
                                                                               marks):
    """The delete stops the turn while a picture is being written: the turn ends at its await, the writing thread goes
    on after the delete has looked for pictures."""
    await seed(execution_db)
    async with execution_db() as db:
        db.add(Run(id=7, conversation_id="trip", user_message="look"))
        await db.commit()
    writing, go, done = threading.Event(), threading.Event(), threading.Event()
    store, deliver = artifact_store.store_bytes, pictures._store

    def slow(*a, **kw):
        writing.set()
        assert go.wait(10)
        return store(*a, **kw)

    def seen(*a):
        try:
            return deliver(*a)
        finally:
            done.set()
    monkeypatch.setattr(artifact_store, "store_bytes", slow)
    monkeypatch.setattr(pictures, "_store", seen)
    task = asyncio.create_task(kept(pic(), monkeypatch=monkeypatch))
    assert await asyncio.to_thread(writing.wait, 10)
    marks.add("trip")                                           # what `before_delete` does first
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with execution_db() as db:
        await pictures.forget(db, ["trip"])
    go.set()
    assert await asyncio.to_thread(done.wait, 10)
    assert on_disk(artifacts) == []
    # and one that outlived the stop: the model's result says so, nothing is left
    result = await kept(pic(), monkeypatch=monkeypatch)
    assert result["images"] and result["picture_files"] == [] and "was deleted" in result["picture_not_kept"]
    assert on_disk(artifacts) == []


# ── a path the server won't write to ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("error, hinted", [
    ("[MCP Playwright · stdio] Error: File access denied: /w/a.png is outside allowed roots. Allowed roots: /d", True),
    ("Access denied - path outside allowed directories: /w/a.png not in /d", True),
    ("Error: element not found", False), ("Timeout 30000ms exceeded", False), ("outside the visible area", False),
])
def test_only_a_path_outside_the_servers_folders_gets_the_hint(error, hinted):
    _, _, message, _ = recorded({"ok": False, "error": error})
    assert (f"[Host hint: {recovery_hints.MCP_OUTSIDE_ROOTS_HINT}]" in message["content"]) is hinted
    assert recovery_hints.hint_for("write_file", {"ok": False, "error": error}) != recovery_hints.MCP_OUTSIDE_ROOTS_HINT
    assert recovery_hints.hint_for(KEY, {"ok": True, "summary": error}) is None


# ── what is sent, over HTTP ───────────────────────────────────────────────────────────────────────

class Endpoint:
    """A model endpoint on 127.0.0.1 that asks for the tool once, then answers. Keeps every body as it came."""

    def __init__(self, refuse_images=False):
        self.bodies, self.paths, self.refuse = [], [], refuse_images
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["content-length"]))
                outer.bodies.append(raw)
                outer.paths.append(self.path)
                status, kind, out = outer.reply(self.path, raw)
                self.send_response(status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reply(self, path, raw):
        body = json.loads(raw)
        if self.refuse and b"data:image/" in raw:
            return 400, "application/json", b'{"error":{"message":"this model does not support image input"}}'
        first = len(self.bodies) == 1
        if "generateContent" in path or "streamGenerateContent" in path:
            part = {"functionCall": {"name": KEY, "args": {}}} if first else {"text": "Done."}
            out = {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}]}
            if "stream" in path:
                return 200, "text/event-stream", b"data: " + json.dumps(out).encode() + b"\n\n"
        elif path.endswith("/messages"):
            assert not body.get("stream")
            block = {"type": "tool_use", "id": "t1", "name": KEY, "input": {}} if first else {"type": "text", "text": "Done."}
            out = {"id": "m", "type": "message", "role": "assistant", "content": [block],
                   "stop_reason": "tool_use" if first else "end_turn", "usage": {"input_tokens": 9, "output_tokens": 2}}
        else:
            call = [{"index": 0, "id": "t1", "type": "function", "function": {"name": KEY, "arguments": "{}"}}]
            said = {"role": "assistant", "content": None, "tool_calls": call} if first else {"role": "assistant", "content": "Done."}
            done = "tool_calls" if first else "stop"
            if body.get("stream"):
                chunks = [{"choices": [{"index": 0, "delta": said, "finish_reason": None}]},
                          {"choices": [{"index": 0, "delta": {}, "finish_reason": done}]}]
                return 200, "text/event-stream", b"".join(
                    b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"
            out = {"choices": [{"index": 0, "message": said, "finish_reason": done}], "usage": {}}
        return 200, "application/json", json.dumps(out).encode()


@pytest.fixture
def endpoint(monkeypatch):
    for name in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                 "ARSLAN_TOOL_PROTOCOL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    opened = []

    def make(**kw):
        opened.append(Endpoint(**kw))
        return opened[-1]
    param_heal.forget()
    model_step._REFUSES_IMAGES.clear()
    yield make
    for one in opened:
        one.server.shutdown()
        one.server.server_close()
    param_heal.forget()
    model_step._REFUSES_IMAGES.clear()


async def turn(endpoint, provider, events):
    adapter = LLMAdapter(provider, "test-model", api_key="k", base_url=endpoint.url)

    async def tools():
        return [{"key": KEY, "description": "Take a picture"}]

    async def body(sink):
        done = await tool_loop.run_native(system="S", user_content="Show me the page", history=[], emit=sink,
                                          on_chunk=lambda c: None, resolve_tools=tools, conversation_id="trip",
                                          adapter_override=adapter)
        return done["final"]
    return await host_run.execute("trip", "Show me the page", events.append, body)


def claude_pictures(body):
    return [c["source"]["data"] for m in body["messages"] if isinstance(m["content"], list) for b in m["content"]
            for c in [b, *(b["content"] if isinstance(b.get("content"), list) else [])] if c.get("type") == "image"]


def openai_pictures(body):
    return [b["image_url"]["url"].removeprefix("data:image/png;base64,") for m in body["messages"]
            if isinstance(m["content"], list) for b in m["content"] if b["type"] == "image_url"]


def gemini_pictures(body):
    return [p[k]["data"] for c in body["contents"] for p in c["parts"] for k in ("inline_data", "inlineData") if k in p]


@pytest.mark.parametrize("provider, path, pictures_in", [
    ("anthropic", "/messages", claude_pictures), ("openai", "/chat/completions", openai_pictures),
    ("gemini", "enerateContent", gemini_pictures)])
async def test_the_picture_is_in_the_request_sent(execution_db, monkeypatch, endpoint, artifacts, provider, path, pictures_in):
    await seed(execution_db)
    returns(monkeypatch, text("the page"), pic())
    fake, events = endpoint(), []
    assert await turn(fake, provider, events) == "Done."
    assert len(fake.bodies) == 2 and all(path in p for p in fake.paths)
    assert pictures_in(json.loads(fake.bodies[0])) == []
    [data] = pictures_in(json.loads(fake.bodies[1]))
    assert Image.open(io.BytesIO(base64.b64decode(data))).size == (40, 30)
    [step] = [e for e in events if e["type"] == "tool_result"]
    [shown] = step["pictures"]
    assert (artifacts / shown["filename"]).read_bytes() == base64.b64decode(data)       # the chat's is the one sent
    assert ws_arslan._to_frame(step)["pictures"] == [shown]
    assert shown["filename"].encode() not in fake.bodies[1]                             # its place is never told
    assert SHOWN.encode() in fake.bodies[1]                       # the model is told the chat shows it


async def test_a_model_that_cant_see_gets_no_picture_and_is_told_so(execution_db, monkeypatch, endpoint):
    await seed(execution_db)
    returns(monkeypatch, text("the page"), pic())
    monkeypatch.setattr(ocr_fallback, "read_locally", lambda data, **kw: ("Save Delete", "ok"))
    fake, events = endpoint(refuse_images=True), []
    assert await turn(fake, "openai", events) == "Done."
    last = fake.bodies[-1].decode()
    assert len(fake.bodies) == 3 and "data:image/" in fake.bodies[1].decode()           # refused, then sent as words
    assert "data:image/" not in last and "image_url" not in last
    assert "the tool returned 1 picture and the current model doesn't read them" in last and "Save Delete" in last
    assert len(next(e for e in events if e["type"] == "tool_result")["pictures"]) == 1  # the user still sees it
