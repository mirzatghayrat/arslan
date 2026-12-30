"""#1141: read_file decodes a text file saved in a legacy East Asian encoding instead of showing U+FFFD.

Before, every file that wasn't UTF-16 with a BOM was decoded as UTF-8 with replacements, so a GBK, Big5, Shift-JIS or
EUC-KR file (CSV exports, notes, subtitles from Windows tools in those locales) reached the model as replacement
characters. Now a file that isn't valid UTF-8 goes through a charset detector limited to those encodings and
Windows-1252, and the result names the encoding used. When the guess isn't clear, read_file keeps the UTF-8 reading
and says the file may use another encoding. UTF-8, UTF-16 and binary files read exactly as before. Every text here is
synthetic.
"""
import re

import pytest

from server.orchestrator import context_window
from server.registry import file_tools
from tests.server.conftest import computing
from tests.server.test_file_tools import ws  # noqa: F401  (the fixture)

REPLACEMENT = "\ufffd"

MINUTES_ZH = "会议纪要：明天下午三点在三楼会议室讨论项目进度，请大家准时参加。我们需要确认预算和时间表。\n"
MINUTES_TW = "會議紀要：明天下午三點在三樓會議室討論專案進度，請大家準時參加。\n"
MINUTES_JA = "会議の議事録：明日の午後三時に三階の会議室でプロジェクトの進捗を話し合います。\n"
MINUTES_KO = "회의록: 내일 오후 세 시에 삼층 회의실에서 프로젝트 진행 상황을 논의합니다.\n"
CSV_ZH = "id,name,city,amount\n1,张三,北京,120.50\n2,李四,上海,88.00\n3,王五,广州,42.10\n"
CSV_JA = "id,名前,都市\n1,山田太郎,東京\n2,鈴木花子,大阪\n"
SRT_ZH = "1\n00:00:01,000 --> 00:00:03,000\n你好，世界\n\n2\n00:00:04,000 --> 00:00:06,000\n我们走吧\n"
LATIN = "Name;Stadt\nMüller;Köln\nGarçon;Besançon\nCafé crème, déjà vu, São Paulo\n"


async def read(path: str, **kw) -> dict:
    return await file_tools.ReadFileExecutor().execute({"path": path, **kw})


@pytest.mark.parametrize("text, codec, named", [
    (MINUTES_ZH, "gbk", "GB18030"), (MINUTES_ZH, "gb18030", "GB18030"), (MINUTES_TW, "big5", "Big5"),
    (MINUTES_JA, "shift_jis", "Shift-JIS"), (MINUTES_KO, "euc_kr", "EUC-KR"),
    (CSV_ZH, "gbk", "GB18030"), (CSV_JA, "shift_jis", "Shift-JIS"), (SRT_ZH, "gbk", "GB18030"),
], ids=["gbk", "gb18030", "big5", "shift-jis", "euc-kr", "gbk-csv", "shift-jis-csv", "gbk-subtitles"])
async def test_a_legacy_east_asian_file_reads_as_its_text(ws, text, codec, named):  # noqa: F811
    (ws / "doc.txt").write_bytes(text.encode(codec))
    result = await read("doc.txt")
    assert result["ok"] and result["content"] == text, result
    assert result["encoding"].startswith(named)
    assert "kind" not in result


async def test_a_latin1_file_is_not_read_as_an_east_asian_encoding(ws):  # noqa: F811
    (ws / "orte.csv").write_bytes(LATIN.encode("latin-1"))
    result = await read("orte.csv")
    assert result["ok"] and result["content"] == LATIN
    assert result["encoding"].startswith("Windows-1252")


@pytest.mark.parametrize("data", [b"plain ascii line\nsecond line\n", MINUTES_ZH.encode("utf-8")],
                         ids=["ascii", "utf-8"])
async def test_utf8_and_ascii_read_as_before_with_no_encoding_named(ws, data):  # noqa: F811
    (ws / "a.txt").write_bytes(data)
    result = await read("a.txt")
    assert result == {"ok": True, "path": result["path"], "content": data.decode("utf-8"), "truncated": False}


async def test_a_utf8_file_with_one_bad_byte_stays_utf8(ws):  # noqa: F811
    # A cut log or a pasted fragment: one invalid byte must not send the whole file through a legacy codec.
    (ws / "log.txt").write_bytes(MINUTES_ZH.encode("utf-8") + b"\xff" + MINUTES_ZH.encode("utf-8"))
    # It is shown as a fixed marker (never U+FFFD, which edit_file couldn't write back), the same on every read.
    result = await read("log.txt")
    assert result["ok"] and result["content"] == MINUTES_ZH + "⟨0xFF⟩" + MINUTES_ZH
    assert "encoding" not in result and "UTF-8" in result["note"] and "⟨0x" in result["note"]


async def test_an_unclear_guess_keeps_utf8_and_says_so(ws):  # noqa: F811
    # Eight bytes that are as good GBK as they are EUC-KR: no guess is shown as the file's text.
    (ws / "short.txt").write_bytes("회의록: 내일".encode("euc_kr"))
    result = await read("short.txt")
    assert result["ok"] and "⟨0x" in result["content"] and REPLACEMENT not in result["content"]
    assert "encoding" not in result and "another encoding" in result["note"]


async def test_a_page_of_a_legacy_file_is_decoded_too(ws):  # noqa: F811
    (ws / "csv.txt").write_bytes(CSV_ZH.encode("gbk"))
    result = await read("csv.txt", offset=2, limit=1)
    assert result["ok"] and result["content"] == "2,李四,上海,88.00\n" and result["encoding"].startswith("GB18030")


async def test_a_large_legacy_file_is_detected_from_its_head_and_decoded_whole(ws):  # noqa: F811
    body = (MINUTES_ZH * 2000)                                  # about 180 KB as GBK, past the detection head
    (ws / "big.txt").write_bytes(body.encode("gbk"))
    result = await read("big.txt")
    assert result["ok"] and result["encoding"].startswith("GB18030")
    assert REPLACEMENT not in result["content"] and len(result["content"]) > 1000 and body.startswith(result["content"])


async def test_a_binary_file_still_answers_with_a_note(ws):  # noqa: F811
    (ws / "blob.bin").write_bytes(bytes(range(256)) * 8)
    result = await read("blob.bin")
    assert result["ok"] and result["kind"] == "binary" and "content" not in result and "encoding" not in result


# ── #1317 high review ──────────────────────────────────────────────────────────────────────────────────────────────
# P2: the detection head is cut on a line break, never in the middle of a character.

@pytest.mark.parametrize("text, codec, named", [(MINUTES_ZH, "gbk", "GB18030"), (MINUTES_TW, "big5", "Big5"),
                                                (MINUTES_JA, "shift_jis", "Shift-JIS"), (MINUTES_KO, "euc_kr", "EUC-KR")],
                         ids=["gbk", "big5", "shift-jis", "euc-kr"])
@pytest.mark.parametrize("pad", [b"", b"x"], ids=["even", "odd"])
async def test_a_file_past_the_head_is_detected_whatever_the_alignment(ws, text, codec, named, pad):  # noqa: F811
    body = pad + (text * 1200).encode(codec)                     # past the 64 KB head, the cut falls anywhere
    (ws / "long.txt").write_bytes(body)
    result = await read("long.txt")
    assert result["ok"] and result.get("encoding", "").startswith(named), result.get("note")


# P1: edit_file and write_file keep a legacy file's encoding, byte for byte outside the edit.

CONF_ZH = "[服务]\n名称 = 测试服务\nport = 8080\n# 注释：不要改这一行\n"
CONF_JA = "[設定]\n名前 = テスト\nport = 8080\n# コメント：この行は変えない\n"


async def edit(path: str, old: str, new: str) -> dict:
    return await file_tools.EditFileExecutor().execute({"path": path, "old_string": old, "new_string": new})


@pytest.mark.parametrize("text, codec", [(CONF_ZH, "gbk"), (CONF_JA, "shift_jis")], ids=["gbk", "shift-jis"])
async def test_an_edit_of_a_legacy_file_keeps_its_encoding(ws, text, codec):  # noqa: F811
    (ws / "conf.ini").write_bytes(text.encode(codec))
    result = await edit("conf.ini", "port = 8080", "port = 9090")
    assert result["ok"], result
    assert (ws / "conf.ini").read_bytes() == text.replace("port = 8080", "port = 9090").encode(codec)


@pytest.mark.parametrize("text, codec", [(CONF_ZH, "gbk"), (CONF_JA, "shift_jis")], ids=["gbk", "shift-jis"])
async def test_an_edit_that_adds_legacy_text_is_written_in_that_encoding(ws, text, codec):  # noqa: F811
    (ws / "conf.ini").write_bytes(text.encode(codec))
    new = "名前" if codec == "shift_jis" else "名称"
    result = await edit("conf.ini", "port = 8080", f"port = 9090 # {new}")
    assert result["ok"], result
    assert (ws / "conf.ini").read_bytes() == text.replace("port = 8080", f"port = 9090 # {new}").encode(codec)


async def test_an_edit_the_encoding_cant_hold_is_refused_and_changes_nothing(ws):  # noqa: F811
    data = CONF_ZH.encode("gbk")
    (ws / "conf.ini").write_bytes(data)
    result = await edit("conf.ini", "port = 8080", "port = 9090 # 한국어 😀")
    assert not result["ok"] and "GB" in result["error"]
    assert (ws / "conf.ini").read_bytes() == data


@pytest.mark.parametrize("data", [
    MINUTES_ZH.encode("utf-8") + "Caf\u00e9".encode("latin-1") + b"\nport = 8080\n",   # UTF-8 with a stray Latin-1 byte
    "\u041f\u0440\u043e\u0442\u043e\u043a\u043e\u043b: \u0437\u0430\u0432\u0442\u0440\u0430.\nport = 8080\n".encode("cp1251"),
    b"head \x81\xfe\x9f\xff tail\nport = 8080\n\xc3\x28 end\n",                     # a few random high bytes
], ids=["utf8-stray-latin1", "cp1251", "random-high-bytes"])
async def test_an_edit_keeps_every_byte_it_cant_read(ws, data):  # noqa: F811
    # #1317 review round 2: such a file is edited, not refused, and every byte outside the edit comes back as it was.
    (ws / "f.txt").write_bytes(data)
    result = await edit("f.txt", "port = 8080", "port = 9090")
    assert result["ok"], result
    assert (ws / "f.txt").read_bytes() == data.replace(b"port = 8080", b"port = 9090")


async def test_an_old_string_holding_a_marker_matches_and_the_byte_stays(ws):  # noqa: F811
    data = "\u540d\u524d = Caf".encode("utf-8") + b"\xe9 latte\nport = 8080\n"   # one Latin-1 byte in UTF-8 text
    (ws / "f.txt").write_bytes(data)
    shown = (await read("f.txt"))["content"]
    assert "Caf\u27e80xE9\u27e9 latte" in shown and shown == (await read("f.txt"))["content"]      # stable
    result = await edit("f.txt", "Caf\u27e80xE9\u27e9 latte", "Caf\u27e80xE9\u27e9 au lait")
    assert result["ok"], result
    assert (ws / "f.txt").read_bytes() == data.replace(b" latte", b" au lait")
    cut = await edit("f.txt", "Caf\u27e80xE", "x")             # half a marker is no match for a byte
    assert not cut["ok"] and (ws / "f.txt").read_bytes() == data.replace(b" latte", b" au lait")


@pytest.mark.parametrize("bom, codec", [(b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"", "utf-16-le"),
                                        (b"", "utf-16-be")], ids=["le-bom", "be-bom", "le-no-bom", "be-no-bom"])
async def test_a_utf16_file_is_edited_in_its_own_byte_order(ws, bom, codec):  # noqa: F811
    text = "name = sample\nport = 8080\nend\n"
    (ws / "f.txt").write_bytes(bom + text.encode(codec))
    assert (await read("f.txt"))["content"] == text
    result = await edit("f.txt", "port = 8080", "port = 9090")
    assert result["ok"], result
    assert (ws / "f.txt").read_bytes() == bom + text.replace("8080", "9090").encode(codec)


async def test_an_edit_of_a_utf8_file_is_unchanged(ws):  # noqa: F811
    (ws / "conf.ini").write_bytes(CONF_ZH.encode("utf-8"))
    result = await edit("conf.ini", "port = 8080", "port = 9090 # 😀")
    assert result["ok"] and "encoding" not in result
    assert (ws / "conf.ini").read_bytes() == CONF_ZH.replace("port = 8080", "port = 9090 # 😀").encode("utf-8")


async def test_write_file_over_a_legacy_file_keeps_its_encoding_or_refuses(ws):  # noqa: F811
    (ws / "conf.ini").write_bytes(CONF_ZH.encode("gbk"))
    new = CONF_ZH.replace("8080", "9090")
    result = await file_tools.WriteFileExecutor().execute({"path": "conf.ini", "content": new})
    assert result["ok"] and result["encoding"].startswith("GB18030"), result
    assert (ws / "conf.ini").read_bytes() == new.encode("gbk")
    refused = await file_tools.WriteFileExecutor().execute({"path": "conf.ini", "content": "😀"})
    assert not refused["ok"] and (ws / "conf.ini").read_bytes() == new.encode("gbk")
    fresh = await file_tools.WriteFileExecutor().execute({"path": "new.ini", "content": CONF_ZH})
    assert fresh["ok"] and (ws / "new.ini").read_bytes() == CONF_ZH.encode("utf-8")      # a new file is UTF-8


# P3a and round 3: the work done for unread bytes is bounded by what is shown, never a Python call per byte of the
# file. A generous bound for CI: before, a 30 MB file of such bytes took 4.5 to 7.8 s to read on a fast Mac.

def test_a_large_file_of_unread_bytes_decodes_in_bounded_time():
    raw = bytes(range(0x80, 0x100)) * 120_000 + b"\nport = 8080\n"           # about 30 MB, no codec reads it
    with computing() as took:
        text, about = file_tools._decode_text(raw, raw[:8192])
    assert took.seconds < 3.0
    assert "encoding" not in about and "another encoding" in about["note"]


async def test_markers_are_made_only_for_what_a_result_returns(ws, monkeypatch):  # noqa: F811
    # The marker expansion runs over at most one result's worth of text, never the whole file, in read and in edit.
    raw = bytes(range(0x80, 0x100)) * 120_000 + b"\nport = 8080\n"            # about 15 MB, no codec reads it
    (ws / "big.bin.txt").write_bytes(raw)
    sizes, real = [], file_tools._shown
    monkeypatch.setattr(file_tools, "_shown", lambda text: sizes.append(len(text)) or real(text))
    shown = await read("big.bin.txt")
    result = await edit("big.bin.txt", "port = 8080", "port = 9090")
    assert shown["ok"] and shown["truncated"] and result["ok"], result
    assert (ws / "big.bin.txt").read_bytes() == raw.replace(b"8080", b"9090")
    assert sizes and max(sizes) <= context_window.current().result_chars


# P3-7: a cut of a long line never splits a marker.

async def test_the_read_limit_never_cuts_a_marker(ws):  # noqa: F811
    (ws / "high.txt").write_bytes(bytes(range(0x80, 0x100)) * 400)            # every byte shown as a marker
    for offset in (None, 0):
        result = await read("high.txt", **({} if offset is None else {"offset": offset}))
        content = result["content"]
        assert result["truncated"] and 0 < len(content) <= context_window.current().result_chars
        assert re.fullmatch("(\u27e80x[0-9A-F]{2}\u27e9)+", content), content[-12:]


# Round 3, P2: a UTF-16 file with a mark whose bytes don't all decode (an odd length, a lone surrogate) reads as text.

@pytest.mark.parametrize("bom, codec, extra, shown", [
    (b"\xff\xfe", "utf-16-le", b"\n", "\u27e80x0A\u27e9"),                    # PowerShell output with a "\n" appended
    (b"\xfe\xff", "utf-16-be", b"\n", "\u27e80x0A\u27e9"),
    (b"\xff\xfe", "utf-16-le", b"\x00\xd8", "\u27e80x00\u27e9\u27e80xD8\u27e9"),     # a lone high surrogate
], ids=["le-odd", "be-odd", "le-lone-surrogate"])
async def test_a_marked_utf16_file_with_bytes_that_dont_decode_reads_and_edits(ws, bom, codec, extra, shown):  # noqa: F811
    raw = bom + "hello world\n".encode(codec) + extra + "end\n".encode(codec) if extra != b"\n" \
        else bom + "hello world\nend\n".encode(codec) + extra
    (ws / "out.txt").write_bytes(raw)
    content = (await read("out.txt"))["content"]
    assert content.startswith("hello world\n") and shown in content, content
    result = await edit("out.txt", "world", "earth")
    assert result["ok"], result
    assert (ws / "out.txt").read_bytes() == raw.replace("world".encode(codec), "earth".encode(codec))


# P3-8: CP932's NEC/IBM duplicates fall back to Shift-JIS, byte for byte; a marker written into a clean file is text.

async def test_cp932_with_an_ibm_extension_byte_pair_edits_byte_exact(ws):  # noqa: F811
    raw = MINUTES_JA.encode("cp932") + b"port = 8080\n\xfa\x4f\n" + MINUTES_JA.encode("cp932")
    (ws / "ja.txt").write_bytes(raw)
    result = await edit("ja.txt", "port = 8080", "port = 9090")
    assert result["ok"] and result["encoding"].startswith("Shift-JIS"), result
    assert (ws / "ja.txt").read_bytes() == raw.replace(b"8080", b"9090")


async def test_a_marker_written_into_a_clean_file_stays_text(ws):  # noqa: F811
    (ws / "clean.txt").write_bytes(b"port = 8080\n")
    result = await edit("clean.txt", "8080", "8080 \u27e80xFF\u27e9")
    assert result["ok"]
    assert (ws / "clean.txt").read_bytes() == "port = 8080 \u27e80xFF\u27e9\n".encode("utf-8")


# Cloud audit on #1317: write_file learns the old file's encoding from a bounded head, never the whole file.

async def test_write_file_reads_only_a_bounded_head_of_the_old_file(ws, monkeypatch):  # noqa: F811
    (ws / "big.ini").write_bytes((CONF_ZH * 40_000).encode("gbk"))          # about 2.6 MB of GBK
    read_sizes, real = [], file_tools._read_inside
    monkeypatch.setattr(file_tools, "_read_inside",
                        lambda *a, **k: (lambda data: read_sizes.append(len(data)) or data)(real(*a, **k)))
    result = await file_tools.WriteFileExecutor().execute({"path": "big.ini", "content": CONF_ZH})
    assert result["ok"] and result["encoding"].startswith("GB18030"), result
    assert (ws / "big.ini").read_bytes() == CONF_ZH.encode("gbk")
    assert read_sizes and max(read_sizes) <= file_tools._DETECT_BYTES


@pytest.mark.parametrize("bom, codec", [(b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"", "utf-16-le")],
                         ids=["le-bom", "be-bom", "le-no-bom"])
async def test_write_file_over_a_long_utf16_file_keeps_its_byte_order(ws, bom, codec):  # noqa: F811
    (ws / "long.txt").write_bytes(bom + ("line of text\n" * 8000).encode(codec))      # past the 64 KB head
    result = await file_tools.WriteFileExecutor().execute({"path": "long.txt", "content": "new\n"})
    assert result["ok"], result
    assert (ws / "long.txt").read_bytes() == bom + "new\n".encode(codec)
