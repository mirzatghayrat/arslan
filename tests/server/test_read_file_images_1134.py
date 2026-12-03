"""#1134: read_file shows an image as an image, and never returns a binary file's bytes as text.

Before, read_file decoded every file as UTF-8 with replacement characters, so a screenshot reached the model as a page
of U+FFFD and the model fell back to OCR through run_command (E12: 14 of 21 tool calls). Now an image, recognised by
its bytes, goes to the model as an image part of the tool result (bounded and downscaled as an attachment is), the
way a Hands screenshot does; a model that refuses images gets the text this Mac reads off it (Hands v2 §4.4). Any
other binary file answers with a short note. The read root and the secret rules still apply first. Every file here
is synthetic.
"""
import base64
import io
import json
import struct

import pytest
from PIL import Image

from arslan.llm import trajectory as tj
from server.registry import file_tools
from tests.server.test_file_tools import ws  # noqa: F401  (the fixture)

REPLACEMENT = "�"


def _png(width=40, height=30, color=(200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _jpeg(width, height) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 120, 200)).save(buf, format="JPEG")
    return buf.getvalue()


async def read(path: str) -> dict:
    return await file_tools.ReadFileExecutor().execute({"path": path})


def _size(png: bytes) -> tuple[int, int]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


def _no_bytes_as_text(result: dict) -> None:
    text = json.dumps({k: v for k, v in result.items() if k != "images"}, ensure_ascii=False)
    assert REPLACEMENT not in text and "IHDR" not in text and "JFIF" not in text


@pytest.mark.parametrize("name, data, kind", [("shot.png", _png(), "png"), ("photo.jpg", _jpeg(64, 48), "jpeg"),
                                              ("named-wrong.txt", _png(), "png")], ids=["png", "jpeg", "by-bytes"])
async def test_an_image_comes_back_as_an_image(ws, name, data, kind):  # noqa: F811
    (ws / name).write_bytes(data)
    result = await read(name)
    assert result["ok"] and result["kind"] == "image" and result["format"] == kind
    [image] = result["images"]
    assert image["mime_type"] == "image/png"
    png = base64.b64decode(image["data"])
    assert _size(png) == (result["width"], result["height"])
    assert result["image_label"] == name and "attached" in result["content"]
    _no_bytes_as_text(result)


async def test_a_large_image_is_downscaled_to_the_attachment_edge(ws):  # noqa: F811
    (ws / "big.jpg").write_bytes(_jpeg(3200, 1800))
    result = await read("big.jpg")
    width, height = _size(base64.b64decode(result["images"][0]["data"]))
    assert max(width, height) == 1568 and (result["width"], result["height"]) == (width, height)
    assert "3200×1800" in result["content"]          # the original size is said


async def test_an_image_over_the_byte_limit_is_not_read_into_memory(ws, monkeypatch):  # noqa: F811
    from server.services import ingest
    monkeypatch.setattr(ingest, "IMAGE_MAX_INPUT_BYTES", 1_000)
    (ws / "huge.png").write_bytes(_png(400, 400, (1, 2, 3)) + b"\0" * 2_000)
    result = await read("huge.png")
    assert result["ok"] and result["kind"] == "image" and "images" not in result
    assert "too large" in result["note"]
    _no_bytes_as_text(result)


async def test_an_image_that_cannot_be_decoded_says_so(ws):  # noqa: F811
    (ws / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0garbage" * 50)
    result = await read("broken.png")
    assert result["ok"] and result["kind"] == "image" and "images" not in result
    assert "could not be decoded" in result["note"]
    _no_bytes_as_text(result)


@pytest.mark.parametrize("name, data, kind", [
    ("archive.zip", b"PK\x03\x04" + b"\0\x01\x02" * 400, "binary"),
    ("blob.bin", bytes(range(256)) * 8, "binary"),
    ("paper.pdf", b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog >>\nendobj\n", "pdf"),
], ids=["zip", "bin", "pdf"])
async def test_a_binary_file_answers_with_a_note_never_its_bytes(ws, name, data, kind):  # noqa: F811
    (ws / name).write_bytes(data)
    result = await read(name)
    assert result["ok"] and result["kind"] == kind and "images" not in result and "content" not in result
    assert "read_file shows text and images" in result["note"]
    _no_bytes_as_text(result)


@pytest.mark.parametrize("name, text", [("notes.png", "a text file named like a picture\n"),
                                        ("中文.md", "第一行\n第二行\n"), ("bm.txt", "BM: not a bitmap\n")])
async def test_a_text_file_still_reads_as_text_whatever_its_name(ws, name, text):  # noqa: F811
    (ws / name).write_text(text, encoding="utf-8")
    result = await read(name)
    assert result["ok"] and result["content"] == text and "images" not in result and "kind" not in result


async def test_the_secret_and_root_rules_still_apply_first(ws, tmp_path):  # noqa: F811
    (ws / ".env").write_bytes(_png())
    refused = await read(".env")
    assert refused["ok"] is False and "images" not in refused
    outside = tmp_path / "outside.png"
    outside.write_bytes(_png())
    refused = await read(str(outside))
    assert refused["ok"] is False and "images" not in refused


async def test_the_image_reaches_the_model_and_nothing_else(ws):  # noqa: F811
    """Through the tool loop's one recording path: an image part of this result, never the payload text, the
    trace or the UI event (as a Hands screenshot)."""
    from server.orchestrator import tool_loop
    (ws / "shot.png").write_bytes(_png())
    result = await read("shot.png")
    events, trace, convo = [], [], []
    seen = tool_loop._record_tool_result("read_file", {"path": "shot.png"}, result, events.append, trace, "call",
                                         convo)
    data = result["images"][0]["data"]
    assert convo[-1]["_images"][0]["data"] == data and convo[-1]["_image_label"] == "shot.png"
    assert data not in convo[-1]["content"] and data not in json.dumps(events) and data not in json.dumps(trace)
    assert "images" not in seen


def _turn(data: str) -> list[dict]:
    return [{"role": "system", "content": "S"}, {"role": "user", "content": "compare"},
            tj.assistant("", tool_calls=[{"id": "c1", "name": "read_file", "arguments": {"path": "a.png"},
                                          "arguments_raw": '{"path": "a.png"}'}]),
            tj.tool_result("c1", "read_file", "The image is attached.", images=[{"mime_type": "image/png",
                                                                                 "data": data}],
                           image_label="a.png")]


@pytest.mark.parametrize("provider", ["anthropic", "openai", "gemini", "legacy"])
async def test_every_rendering_carries_the_image(provider):
    data = base64.b64encode(_png()).decode()
    convo = _turn(data)
    if provider == "legacy":
        rendered = tj.to_legacy(convo[1:])
    elif provider == "anthropic":
        from arslan.llm.providers.anthropic_provider import AnthropicProvider
        rendered = AnthropicProvider(model="claude-sonnet-5-5", api_key="k").build_trajectory_messages("S", convo[1:])
    elif provider == "openai":
        from arslan.llm.providers.openai_provider import OpenAIProvider
        rendered = OpenAIProvider(model="gpt-5.6-sol", api_key="k").build_trajectory_messages("S", convo[1:])
    else:
        from arslan.llm.providers.gemini_provider import GeminiProvider
        rendered = GeminiProvider(model="gemini-3.6-flash", api_key="k").build_trajectory_messages("S", convo[1:])
    dumped = json.dumps(rendered, ensure_ascii=False)
    assert data in dumped and REPLACEMENT not in dumped


async def test_a_utf16_text_file_reads_as_text(ws):  # noqa: F811
    (ws / "export.txt").write_bytes("名单\r\nline two\r\n".encode("utf-16"))
    result = await read("export.txt")
    assert result["ok"] and result["content"] == "名单\nline two\n" and "kind" not in result     # newlines as for UTF-8


async def test_a_model_that_refuses_images_gets_a_plain_note_and_the_text_read_off_it(ws, monkeypatch):  # noqa: F811
    """Hands v2 §4.4, unchanged: the refused image becomes the text this Mac reads off it, under a line saying this
    model can't take images; the call is repeated once, with no image and no bytes as text."""
    from types import SimpleNamespace

    from server.orchestrator import model_call as mc
    from server.orchestrator import model_step, tool_loop
    from server.services import ocr_fallback

    async def none():
        return None

    async def passthrough(request, state, remaining_s=None):
        try:
            return await request()
        except RuntimeError as exc:
            raise mc.ModelCallError("protocol", status=400, excerpt=str(exc), attempts=1, waited_s=0,
                                    recoveries=[]) from exc
    monkeypatch.setattr(ocr_fallback, "read_locally", lambda data, **kw: ("Save  Delete  Title", "ok"))
    monkeypatch.setattr(ocr_fallback, "current_ui_language", none)
    monkeypatch.setattr(ocr_fallback, "current_ocr_languages", none)
    monkeypatch.setattr(mc, "call_with_recovery", passthrough)
    model_step._REFUSES_IMAGES.clear()

    class TextOnly:
        def __init__(self):
            self.sent, self.failures = [], [RuntimeError("400 Bad Request: this model does not support image input")]
            self._provider = SimpleNamespace(model="text-only", base_url="https://example.invalid/v1")

        async def chat(self, system, content, history=None, tools=None, **kw):
            self.sent.append(json.dumps([*(history or []), {"role": "user", "content": content}], ensure_ascii=False))
            if self.failures:
                raise self.failures.pop(0)
            return SimpleNamespace(content="ok", tool_calls=[], finish_reason="stop", continuation=None)

    (ws / "shot.png").write_bytes(_png())
    result = await read("shot.png")
    convo = []
    tool_loop._record_tool_result("read_file", {"path": "shot.png"}, result, lambda e: None, [], "call", convo)
    adapter = TextOnly()
    try:
        resp = await tool_loop._model_call(adapter, "s", convo, {"role": "user", "content": "compare"}, tools=None,
                                           schemas=None, forced=False, state=mc.TurnRecovery())
    finally:
        model_step._REFUSES_IMAGES.clear()
    data = result["images"][0]["data"]
    assert resp.content == "ok" and data in adapter.sent[0] and data not in adapter.sent[1]
    assert "this model cannot take images" in adapter.sent[1] and "Save  Delete  Title" in adapter.sent[1]
    assert REPLACEMENT not in adapter.sent[1]


def _saved(fmt: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 16), (40, 160, 90)).save(buf, format=fmt)
    return buf.getvalue()


@pytest.mark.parametrize("fmt, kind", [("GIF", "gif"), ("TIFF", "tiff"), ("WEBP", "webp")])
async def test_other_image_formats_come_back_as_images(ws, fmt, kind):  # noqa: F811
    (ws / f"pic.{kind}").write_bytes(_saved(fmt))
    result = await read(f"pic.{kind}")
    assert result["format"] == kind and _size(base64.b64decode(result["images"][0]["data"])) == (24, 16)


@pytest.mark.parametrize("brand, kind", [(b"heic", "heic"), (b"mif1", "heic"), (b"avif", "avif")])
async def test_a_heif_family_file_is_known_as_an_image_by_its_bytes(ws, brand, kind):  # noqa: F811
    """No encoder here: what matters is that it's an image, never text; shown where a decoder is installed."""
    (ws / "photo.bin").write_bytes(b"\0\0\0\x18ftyp" + brand + b"\0\0\0\0" + b"\0" * 64)
    result = await read("photo.bin")
    assert result["ok"] and result["kind"] == "image" and result["format"] == kind
    _no_bytes_as_text(result)
