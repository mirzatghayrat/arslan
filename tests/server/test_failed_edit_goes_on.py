"""A failed edit_file returns what the next call needs, so the model doesn't send the same one again (0.1.69)."""
import json

import pytest

from server.registry import file_tools
from tests.server.test_file_tools import ws  # noqa: F401
from tests.server.test_write_what_was_read import chat, edit, read, write

TEN = "".join(f"    step {i}: go\n" for i in range(1, 11))


@pytest.fixture
def ten(ws):  # noqa: F811
    (ws / "ten.txt").write_text(TEN)
    return ws / "ten.txt"


async def test_text_that_isnt_there_comes_back_with_the_lines_that_are(ten):
    refused = await edit("ten.txt", "step 5: go\n    step 6: stop\n", "x")
    assert refused["ok"] is False and "does not appear" in refused["error"]
    assert "lines 2-9 of 10" in refused["error"]
    assert refused["there_now"] == "".join(TEN.splitlines(keepends=True)[1:9])
    assert ten.read_text() == TEN
    assert (await edit("ten.txt", refused["there_now"], "x\n"))["ok"]           # copied as it came, it matches


async def test_the_longest_line_that_is_there_finds_the_place(ws):  # noqa: F811
    (ws / "a.py").write_text("}\n" * 20 + "def total(rows, tax):\n    return 1\n")
    refused = await edit("a.py", "}\ndef total(rows, tax):\n    return 2\n", "x")
    assert "def total(rows, tax):\n    return 1\n" in refused["there_now"]


async def test_other_indentation_is_found_and_the_whole_old_text_is_covered(ten):
    old = "".join(f"      Step {i}: go\n" for i in range(1, 9)) + "      step 9: go\n"         # only its last line is there
    refused = await edit("ten.txt", old, "x")
    assert refused["there_now"] == TEN                                                 # from its first line on


async def test_line_endings_are_shown_as_they_are(ws):  # noqa: F811
    (ws / "dos.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    refused = await edit("dos.txt", "one\ntwo\n", "x")
    assert refused["there_now"] == "one\r\ntwo\r\nthree\r\n"


async def test_nothing_like_it_there_asks_for_a_read(ten):
    refused = await edit("ten.txt", "nowhere\n\n", "x")
    assert "read_file" in refused["error"] and "there_now" not in refused


async def test_the_lines_are_bounded_and_no_byte_marker_is_cut(ws):  # noqa: F811
    (ws / "wide.txt").write_bytes(b"key = 1 " + b"\xff" * 50_000 + b"\n")
    refused = await edit("wide.txt", "key = 1\nother", "x")
    assert len(refused["there_now"]) <= file_tools.THERE_NOW_CHARS
    assert refused["there_now"].endswith("⟨0xFF⟩")


async def test_several_matches_say_on_which_lines(ten):
    refused = await edit("ten.txt", ": go", "x")
    assert "appears 10 times" in refused["error"] and "lines 1, 2, 3, 4, 5, 6, 7, 8 and 2 more" in refused["error"]
    (ten.parent / "b.txt").write_text("a\nb\na\n")
    assert "on lines 1, 3;" in (await edit("b.txt", "a", "x"))["error"]


async def test_a_masked_file_shows_no_lines(ws):  # noqa: F811
    refused = await edit(".env", "SECRET=2\nSECRET", "x")
    assert refused["ok"] is False and "there_now" not in refused and "SECRET=1" not in json.dumps(refused)


async def test_a_refused_write_says_what_to_do_and_the_next_steps_work(ws):  # noqa: F811
    with chat():
        refused = await write("notes.md", "x")
        assert "Read it to its end with read_file first" in refused["error"]
        await read("notes.md")
        assert (await write("notes.md", "x"))["ok"]


async def test_lines_shown_after_a_failed_edit_dont_make_the_file_read(ten):
    with chat():
        assert "there_now" in await edit("ten.txt", "step 5: go\nstep 6: stop\n", "x")
        assert (await write("ten.txt", "x"))["code"] == "unread_file"


def test_the_lines_named_are_the_lines_read_file_counts():
    import random
    for seed in range(400):
        r = random.Random(seed)
        text = "".join(r.choices(["\n", "\r", "\r\n", "\u2028", "\x85", "\x0b", "\x1c", "a", "b", "\u4f60"], k=r.randrange(1, 60)))
        old = r.choice(["a", "\n", "\na", "b", "\r", "\n\n"])
        hits = text.count(old)
        if hits < 2:
            continue
        want, at = [], -len(old)
        for _ in range(min(hits, 8)):
            at = text.index(old, at + len(old))
            want.append(str(len((text[:at] + "x").splitlines())))
        more = f" and {hits - 8} more" if hits > 8 else ""
        assert file_tools._which_lines(text, old, hits) == f"on lines {', '.join(want)}{more}", (seed, text, old)


async def test_naming_the_lines_leaves_the_event_loop_free(ws, monkeypatch):  # noqa: F811
    import threading
    (ws / "d.txt").write_text("dup\ndup\n")
    ran, real = [], file_tools._which_lines
    monkeypatch.setattr(file_tools, "_which_lines", lambda *a: ran.append(threading.get_ident()) or real(*a))
    assert "on lines 1, 2" in (await edit("d.txt", "dup", "x"))["error"]
    assert ran and ran[0] != threading.get_ident()
