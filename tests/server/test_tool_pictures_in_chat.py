"""A picture a connected server's tool returns is shown in the chat (server/mcp/pictures.keep): the bytes the model
gets, stored with the run under Arslan's own name and marked with the tool they came from, never as a file the run
made. And the picture is in what is sent: a whole turn runs here against a fake model endpoint on this Mac, over real
HTTP, for each provider's request shape. No real server, no browser, no paid call."""
import base64
import hashlib
import io
import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
    listed = (await client.get("/api/v1/conversations/trip/files")).json()["files"]
    assert [f["title"] for f in listed] == ["report.md"]
    assert [f["name"] for f in phone_reads.run_files(7)] == ["report.md"] and phone_reads.artifact_counts() == {7: 1}
    async with client.db_maker() as db:
        assert (await phone_reads.activity(db))["files"] == 1       # "files made today" on the phone
    assert (await client.get(f"/api/v1/phone/files/{made['filename']}")).status_code == 200
    assert (await client.get(f"/api/v1/phone/files/{shown[0]['filename']}")).status_code == 404
    got = await client.get(shown[0]["url"])
    assert got.status_code == 200 and got.content == b"png0" and "attachment" in got.headers["content-disposition"]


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
