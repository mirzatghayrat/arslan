"""#1141: read_file decodes a text file saved in a legacy East Asian encoding instead of showing U+FFFD.

Before, every file that wasn't UTF-16 with a BOM was decoded as UTF-8 with replacements, so a GBK, Big5, Shift-JIS or
EUC-KR file (CSV exports, notes, subtitles from Windows tools in those locales) reached the model as replacement
characters. Now a file that isn't valid UTF-8 goes through a charset detector limited to those encodings and
Windows-1252, and the result names the encoding used. When the guess isn't clear, read_file keeps the UTF-8 reading
and says the file may use another encoding. UTF-8, UTF-16 and binary files read exactly as before. Every text here is
synthetic.
"""
import pytest

from server.registry import file_tools
from tests.server.test_file_tools import ws  # noqa: F401  (the fixture)

REPLACEMENT = "�"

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
    result = await read("log.txt")
    assert result["ok"] and result["content"] == MINUTES_ZH + REPLACEMENT + MINUTES_ZH
    assert "encoding" not in result and "UTF-8" in result["note"]


async def test_an_unclear_guess_keeps_utf8_and_says_so(ws):  # noqa: F811
    # Eight bytes that are as good GBK as they are EUC-KR: no guess is shown as the file's text.
    (ws / "short.txt").write_bytes("회의록: 내일".encode("euc_kr"))
    result = await read("short.txt")
    assert result["ok"] and REPLACEMENT in result["content"] and "encoding" not in result
    assert "another encoding" in result["note"]


async def test_a_page_of_a_legacy_file_is_decoded_too(ws):  # noqa: F811
    (ws / "csv.txt").write_bytes(CSV_ZH.encode("gbk"))
    result = await read("csv.txt", offset=2, limit=1)
    assert result["ok"] and result["content"] == "2,李四,上海,88.00\n" and result["encoding"].startswith("GB18030")


async def test_a_large_legacy_file_is_detected_from_its_head_and_decoded_whole(ws):  # noqa: F811
    body = (MINUTES_ZH * 2000)                                  # about 180 KB as GBK, past the detection head
    (ws / "big.txt").write_bytes(body.encode("gbk"))
    result = await read("big.txt")
    assert result["ok"] and result["encoding"].startswith("GB18030")
    assert REPLACEMENT not in result["content"] and result["content"] == body[:file_tools.MAX_READ_CHARS]


async def test_a_binary_file_still_answers_with_a_note(ws):  # noqa: F811
    (ws / "blob.bin").write_bytes(bytes(range(256)) * 8)
    result = await read("blob.bin")
    assert result["ok"] and result["kind"] == "binary" and "content" not in result and "encoding" not in result
