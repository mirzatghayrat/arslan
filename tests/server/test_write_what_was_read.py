"""write_file and edit_file don't write over a file that changed since this conversation last read it (0.1.69).

Every refusal here has its ordinary twin: what must go through with no extra read."""
import os
from contextlib import contextmanager

import pytest

from server.orchestrator import tool_gates
from server.registry import file_tools
from server.services import checkpoints, last_read
from server.services import personal_context as pc
from tests.server.test_file_tools import ws  # noqa: F401


@pytest.fixture(autouse=True)
def _nothing_read_yet():
    last_read.forget()
    yield
    last_read.forget()


@contextmanager
def chat(name="one", job=None):
    from server.services import background_jobs
    token = background_jobs._inside_job.set(job)
    try:
        with pc.bind(pc.TaskMemoryContext(task_id=f"t-{name}", run_id="r", conversation_id=name)):
            yield
    finally:
        background_jobs._inside_job.reset(token)


async def read(path, **args):
    return await file_tools.ReadFileExecutor().execute({"path": path, **args})


async def write(path, content):
    return await file_tools.WriteFileExecutor().execute({"path": path, "content": content})


async def edit(path, old, new):
    return await file_tools.EditFileExecutor().execute({"path": path, "old_string": old, "new_string": new})


def left_alone(result, path, text, code="changed_file"):
    """Refused, asks for a new read, and the file and its folder are as they were."""
    assert result["ok"] is False and result.get("code") == code, result
    assert result["executed"] is False and "read_file" in result["error"]
    assert path.read_text() == text
    assert not [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")]


# ── the fault ──────────────────────────────────────────────────────────────

async def test_two_conversations_and_one_file(ws):  # noqa: F811
    with chat("one"):
        assert (await read("notes.md"))["ok"]
    with chat("two"):
        await read("notes.md")
        assert (await write("notes.md", "two's words\n"))["ok"]
    with chat("one"):
        left_alone(await write("notes.md", "one's words\n"), ws / "notes.md", "two's words\n")
        assert "two's words" in (await read("notes.md"))["content"]
        assert (await write("notes.md", "both\n"))["ok"]


async def test_his_own_edit_in_between(ws):  # noqa: F811
    his = "hello world\nsecond line, by hand\n"
    with chat():
        await read("notes.md")
        (ws / "notes.md").write_text(his)
        left_alone(await write("notes.md", "all new\n"), ws / "notes.md", his)
        await read("notes.md")
        assert (await write("notes.md", "all new\n"))["ok"]


# ── an edit of a changed file: made where its text still stands, once ──────

async def test_an_edit_keeps_his_change_elsewhere_byte_for_byte(ws):  # noqa: F811
    (ws / "mix.txt").write_bytes(b"one\r\ntwo\nthree\n")
    his = b"\xffone, mine\r\n\ttwo \nthree\r\nand four"
    with chat():
        await read("mix.txt")
        (ws / "mix.txt").write_bytes(his)
        done = await edit("mix.txt", "three", "3")
        assert done["ok"] and "had changed since this conversation last read it" in done["note"]
        now = his.replace(b"three", b"3")
        assert (ws / "mix.txt").read_bytes() == now
        # what else changed was never shown: a whole write is refused, and a second edit goes the same way, until a read
        assert (await write("mix.txt", "x"))["code"] == "changed_file" and (ws / "mix.txt").read_bytes() == now
        again = await edit("mix.txt", "3", "three")
        assert again["ok"] and again["note"] == done["note"] and (ws / "mix.txt").read_bytes() == his
        assert (await write("mix.txt", "x"))["code"] == "changed_file" and (ws / "mix.txt").read_bytes() == his
        await read("mix.txt")
        assert "note" not in await edit("mix.txt", "three", "3")
        assert (await write("mix.txt", "x"))["ok"]


async def test_an_edit_of_the_very_place_he_changed_writes_nothing(ws):  # noqa: F811
    his = "hello, dear world\nsecond line\n"
    with chat():
        await read("notes.md")
        (ws / "notes.md").write_text(his)
        refused = await edit("notes.md", "hello world\nsecond line", "bye")
        assert not refused["ok"] and refused["there_now"] == his and "had changed" in refused["note"]
        assert (ws / "notes.md").read_text() == his


async def test_an_edit_whose_text_he_copied_writes_nothing(ws):  # noqa: F811
    his = "hello world\nhello world\n"
    with chat():
        await read("notes.md")
        (ws / "notes.md").write_text(his)
        refused = await edit("notes.md", "hello world", "bye")
        assert "appears 2 times" in refused["error"] and "had changed" in refused["note"]
        assert (ws / "notes.md").read_text() == his


# ── what is refused, and its ordinary twin ─────────────────────────────────

async def test_a_file_never_read_here_isnt_replaced_and_a_new_one_is_written(ws):  # noqa: F811
    text = (ws / "notes.md").read_text()
    with chat():
        left_alone(await write("notes.md", "x"), ws / "notes.md", text, "unread_file")
        assert (await write("new/folder/a.md", "x"))["ok"]
        (ws / "empty.txt").touch()
        assert (await write("empty.txt", "x"))["ok"]              # nothing in it to lose


async def test_a_file_he_emptied_since_isnt_filled_again_unread(ws):  # noqa: F811
    with chat():
        await read("notes.md")
        (ws / "notes.md").write_text("")
        left_alone(await write("notes.md", "x"), ws / "notes.md", "")


async def test_what_the_tools_wrote_counts_as_read(ws):  # noqa: F811
    with chat():
        for step in (write("a.md", "one\n"), edit("a.md", "one", "two"), write("a.md", "three\n"),
                     write("a.md", "four\n"), edit("a.md", "four", "five")):
            result = await step
            assert result["ok"], result
        (ws / "a.md").write_text("five, by hand\n")
        left_alone(await write("a.md", "six\n"), ws / "a.md", "five, by hand\n")


async def test_the_same_text_is_the_same_version_however_it_was_saved(ws):  # noqa: F811
    with chat():
        await read("notes.md")
        text = (ws / "notes.md").read_bytes()
        (ws / "swap").write_bytes(text)
        os.replace(ws / "swap", ws / "notes.md")                  # an editor's atomic save: a new inode
        os.utime(ws / "notes.md", (1, 1))
        assert (await edit("notes.md", "hello", "bye"))["ok"]


async def test_an_atomic_save_with_other_text_is_seen(ws):  # noqa: F811
    with chat():
        await read("notes.md")
        st = os.stat(ws / "notes.md")
        (ws / "swap").write_text("HELLO world\nsecond line\n")    # as long as before, at the same time
        os.utime(ws / "swap", ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(ws / "swap", ws / "notes.md")
        left_alone(await write("notes.md", "x"), ws / "notes.md", "HELLO world\nsecond line\n")


async def test_a_change_far_into_a_file_is_seen(ws):  # noqa: F811
    (ws / "long.txt").write_text("line\n" * 400_000 + "end\n")
    with chat():
        await read("long.txt", limit=2)
        with open(ws / "long.txt", "r+b") as f:
            f.seek(-4, 2)
            f.write(b"END\n")
        assert (await write("long.txt", "x"))["code"] == "changed_file"


async def test_a_read_that_failed_doesnt_count(ws):  # noqa: F811
    text = (ws / "notes.md").read_text()
    with chat():
        assert not (await read("notes.md", offset=-1))["ok"]
        left_alone(await write("notes.md", "x"), ws / "notes.md", text, "unread_file")


async def test_an_edit_of_text_a_command_showed_goes_through_but_the_file_still_isnt_read(ws):  # noqa: F811
    with chat():
        assert (await edit("notes.md", "second line", "2nd line"))["ok"]
        assert (await edit("notes.md", "2nd line", "line 2"))["ok"]
        assert "note" not in await edit("notes.md", "hello", "Hello")
        left_alone(await write("notes.md", "x"), ws / "notes.md", "Hello world\nline 2\n", "unread_file")


async def test_a_binary_isnt_replaced_by_text_even_once_looked_at(ws):  # noqa: F811
    """v0.1.69: read_file reads documents now, so having read one no longer means its text is all there is to lose."""
    (ws / "blob.dat").write_bytes(bytes(range(256)) * 80)
    with chat():
        for _ in range(2):
            assert (await write("blob.dat", "x"))["code"] == "not_text"
            assert (await read("blob.dat"))["ok"]
    assert (ws / "blob.dat").read_bytes() == bytes(range(256)) * 80


async def test_a_file_deleted_since_is_a_new_file(ws):  # noqa: F811
    with chat():
        await read("notes.md")
        (ws / "notes.md").unlink()
        assert "not found" in (await edit("notes.md", "hello", "bye"))["error"]
        assert (await write("notes.md", "x"))["ok"]


async def test_line_endings_and_encodings_are_part_of_the_version(ws):  # noqa: F811
    old = "编号,姓名,城市\r\n1,张三,北京\r\n".encode("gbk") * 40
    (ws / "gbk.csv").write_bytes(old)
    with chat():
        await read("gbk.csv")
        assert (await edit("gbk.csv", "编号,姓名,城市\r\n1,张三,北京\r\n" * 40, "编号\r\n"))["ok"]
        assert (ws / "gbk.csv").read_bytes() == "编号\r\n".encode("gbk")
        assert (await write("gbk.csv", "x\r\n"))["ok"]
        (ws / "gbk.csv").write_bytes(b"x\n")                      # only the line ending
        refused = await write("gbk.csv", "y\r\n")
    assert refused["code"] == "changed_file" and (ws / "gbk.csv").read_bytes() == b"x\n"


async def test_one_file_under_two_names(ws):  # noqa: F811
    os.symlink("notes.md", ws / "link.md")
    os.link(ws / "notes.md", ws / "twin.md")
    with chat():
        await read("link.md")
        assert (await write("notes.md", "x\n"))["ok"]              # the link leads there
        assert (await write("twin.md", "y\n"))["code"] == "unread_file"      # another entry: the old text's only copy now
        if (ws / "NOTES.md").exists():                             # a disk that folds case, as the Mac's
            assert (await write("NOTES.md", "z\n"))["ok"]


async def test_a_very_large_file_is_known_by_its_identity(ws, monkeypatch):  # noqa: F811
    monkeypatch.setattr(last_read, "HASHED_MAX", 10)
    with chat():
        await read("notes.md")
        assert (await edit("notes.md", "hello", "bye"))["ok"]
        assert (await edit("notes.md", "bye", "hello"))["ok"]
        (ws / "notes.md").write_text("by hand, and long enough\n")
        left_alone(await write("notes.md", "x"), ws / "notes.md", "by hand, and long enough\n")
        await read("notes.md")
        assert (await write("notes.md", "x"))["ok"]


# ── another writer between the check and the write ─────────────────────────

@pytest.fixture
def meanwhile(monkeypatch):
    """Runs `act` once, while the folder is saved for undo: after the first check, before the write."""
    def arrange(act):
        acts = [act]

        async def ensure(*_a, **_k):
            if acts:
                acts.pop()()
        monkeypatch.setattr(checkpoints, "ensure", ensure)
    return arrange


@pytest.mark.parametrize("first", ["notes.md", "sub/code.py"])          # read before the edit, or never
async def test_a_save_between_the_check_and_the_write_is_kept(ws, meanwhile, first):  # noqa: F811
    his = "hello world\nmine\n"
    with chat():
        await read(first)
        meanwhile(lambda: (ws / "notes.md").write_text(his))
        left_alone(await edit("notes.md", "hello", "bye"), ws / "notes.md", his)
        await read("notes.md")
        meanwhile(lambda: (ws / "notes.md").write_text(his + "more\n"))
        left_alone(await write("notes.md", "x"), ws / "notes.md", his + "more\n")


async def test_a_file_made_or_deleted_between_the_check_and_the_write(ws, meanwhile):  # noqa: F811
    with chat():
        meanwhile(lambda: (ws / "new.md").write_text("his"))
        left_alone(await write("new.md", "x"), ws / "new.md", "his", "unread_file")
        await read("notes.md")
        meanwhile((ws / "notes.md").unlink)
        refused = await edit("notes.md", "hello", "bye")
        assert refused["code"] == "changed_file" and not (ws / "notes.md").exists()


@pytest.mark.parametrize("swap", [lambda path: os.symlink("sub/code.py", path), os.mkfifo], ids=["link", "pipe"])
async def test_something_that_isnt_a_file_there_meanwhile_is_left(ws, meanwhile, swap):  # noqa: F811
    def act():
        (ws / "notes.md").unlink()
        swap(ws / "notes.md")
    (ws / "sub" / "code.py").write_bytes((ws / "notes.md").read_bytes())
    with chat():
        await read("notes.md")
        meanwhile(act)
        refused = await write("notes.md", "x")
    assert refused["code"] == "unread_file" and not refused["executed"]
    assert not (ws / "notes.md").is_file() or (ws / "notes.md").is_symlink()


# ── who reads ──────────────────────────────────────────────────────────────

async def test_a_job_reads_for_itself(ws):  # noqa: F811
    with chat():
        await read("notes.md")
        with chat(job="j1"):
            await read("notes.md")
        assert (await write("notes.md", "the chat's\n"))["ok"]
        with chat(job="j1"):
            left_alone(await write("notes.md", "the job's\n"), ws / "notes.md", "the chat's\n")


async def test_after_a_restart_an_edit_goes_on_and_a_whole_write_reads_once(ws):  # noqa: F811
    with chat():
        await read("notes.md")
        last_read.forget()
        assert (await edit("notes.md", "hello", "bye"))["ok"]
        assert (await write("notes.md", "x\n"))["code"] == "unread_file"
        await read("notes.md")
        assert (await write("notes.md", "x\n"))["ok"]


def test_the_records_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(last_read, "KEEP_FILES", 3)
    monkeypatch.setattr(last_read, "KEEP_READERS", 2)
    with chat():
        for name in "abcad":
            last_read.note(tmp_path / name, name)
        assert [last_read.last(tmp_path / name).version for name in "abcd"] == ["a", "", "c", "d"]    # the oldest goes first
    for name in ("two", "three"):
        with chat(name):
            last_read.note(tmp_path / "a", "v")
    with chat():
        assert last_read.last(tmp_path / "d") == last_read.NEVER


async def test_outside_a_conversation_nothing_is_compared(ws):  # noqa: F811
    assert (await write("notes.md", "x"))["ok"]


# ── before the card, and in the loop ───────────────────────────────────────

@pytest.fixture
def asked(monkeypatch):
    """The gate with a folder of the user's own, where each write asks: the cards it showed."""
    from types import SimpleNamespace
    cards = []

    async def confirm(tool, path):
        cards.append(path)
        return True

    async def no(*_a, **_k):
        return False
    monkeypatch.setattr(tool_gates, "_writing_in_own_folder", no)
    monkeypatch.setattr(tool_gates, "_undo_covers_writes", no)

    async def gate(tool, **args):
        return await tool_gates.workspace_write(tool, args, SimpleNamespace(
            confirm_workspace_write=confirm, conversation_id="one"))
    return SimpleNamespace(cards=cards, gate=gate)


async def test_no_card_asks_for_a_write_that_is_refused_anyway(ws, asked):  # noqa: F811
    with chat():
        assert (await asked.gate("write_file", path="notes.md", content="x"))["code"] == "unread_file"
        await read("notes.md")
        assert await asked.gate("write_file", path="notes.md", content="x") is None
        (ws / "notes.md").write_text("by hand\n")
        assert (await asked.gate("write_file", path="notes.md", content="x"))["code"] == "changed_file"
        assert asked.cards == ["notes.md"]
        assert await asked.gate("edit_file", path="notes.md", old_string="b", new_string="c") is None
        assert await asked.gate("write_file", path="new.md", content="x") is None
        assert await asked.gate("edit_file", path="sub/code.py", old_string="b", new_string="c") is None


async def test_a_file_that_runs_later_is_read_before_its_card_too(ws, asked, monkeypatch):  # noqa: F811
    async def card(path, *_a, **_k):
        asked.cards.append(path.name)
    monkeypatch.setattr(tool_gates, "_run_later_card", card)
    (ws / ".vscode").mkdir()
    (ws / ".vscode" / "tasks.json").write_text("{}\n")
    with chat():
        assert (await asked.gate("write_file", path=".vscode/tasks.json", content="[]"))["code"] == "unread_file"
        assert asked.cards == []
        await read(".vscode/tasks.json")
        await asked.gate("write_file", path=".vscode/tasks.json", content="[]")
        assert asked.cards == ["tasks.json"]


async def test_a_masked_file_keeps_its_own_refusal(ws, asked):  # noqa: F811
    with chat():
        assert (await asked.gate("write_file", path=".env", content="x") or {}).get("code") != "unread_file"
        refused = await write(".env", "x")
    assert refused["ok"] is False and refused["code"] == "masked" and (ws / ".env").read_text() == "SECRET=1"


# ── the file changed between two parts of a read ─────────────────────────────

CHANGED = "changed since this conversation last read it"


async def _to_the_end(path, part):
    """The parts after `part`, by offset, as `pages_read` says; their text and what each said."""
    text, said, at = "", [], part["content"].count("\n")
    while part["truncated"]:
        part = await read(path, offset=at)
        text, at = text + part["content"], at + part["content"].count("\n")
        said.append(part.get("note", ""))
    return text, said


async def test_a_change_behind_the_part_being_read_is_told_and_his_line_stays(ws):  # noqa: F811
    old = "".join(f"line {i} {'x' * 40}\n" for i in range(600))
    his = old.replace("line 5 ", "line 5 HIS WORDS ", 1).encode()
    with chat():
        (ws / "long.txt").write_text(old)
        first = await read("long.txt")
        (ws / "long.txt").write_bytes(his)
        rest, said = await _to_the_end("long.txt", first)
        assert len(said) >= 2 and said[0].count(CHANGED) == 1 and "\n" not in said[0] and not any(said[1:]), said
        whole = first["content"] + rest
        assert "HIS WORDS" not in whole
        refused = await write("long.txt", whole.replace("line 500 ", "line 500 mine "))
        left_alone(refused, ws / "long.txt", his.decode(), "unread_file")
        assert "none of its 600 lines from the start" in refused["error"] and "without offset" in refused["error"]
        assert (ws / "long.txt").read_bytes() == his
        # read from the start, it is known again, and its further parts say nothing
        first = await read("long.txt")
        rest, said = await _to_the_end("long.txt", first)
        assert "HIS WORDS" in first["content"] and not any(said)
        assert (await write("long.txt", first["content"] + rest))["ok"] and (ws / "long.txt").read_bytes() == his


@pytest.mark.parametrize("part", [{"offset": 50, "limit": 10}, {"limit": 3}, {"offset": 90}, {"offset": 0, "limit": 99},
                                  {"offset": 100}])
async def test_after_a_refusal_a_small_part_doesnt_open_the_way(ws, part):  # noqa: F811
    old = "".join(f"line {i}\n" for i in range(100))
    his = old.replace("line 5\n", "HIS WORDS\n")
    (ws / "s.txt").write_text(old)
    with chat():
        whole = (await read("s.txt"))["content"]
        (ws / "s.txt").write_text(his)
        left_alone(await write("s.txt", "x"), ws / "s.txt", his)
        assert (await read("s.txt", **part))["note"].count(CHANGED) == 1
        left_alone(await write("s.txt", whole.replace("line 55\n", "mine\n")), ws / "s.txt", his, "unread_file")
        assert (ws / "s.txt").read_bytes() == his.encode()


@pytest.mark.parametrize("args", [{}, {"offset": 0}, {"offset": 0, "limit": 100}, {"limit": 5000}])
async def test_a_read_that_shows_it_all_from_the_start_opens_the_way(ws, args):  # noqa: F811
    (ws / "s.txt").write_text("a\n" * 100)
    with chat():
        await read("s.txt")
        (ws / "s.txt").write_text("b\n" * 100)
        assert "note" not in await read("s.txt", **args)
        assert (await write("s.txt", "c\n"))["ok"]


async def test_lines_removed_at_the_top_between_two_parts_are_told(ws):  # noqa: F811
    lines = [f"line {i} {'x' * 40}\n" for i in range(600)]
    (ws / "l.txt").write_text("".join(lines))
    with chat():
        first = await read("l.txt")
        (ws / "l.txt").write_text("".join(lines[10:]))
        second = await read("l.txt", offset=first["content"].count("\n"))
        assert second["note"].count(CHANGED) == 1
        left_alone(await write("l.txt", "x"), ws / "l.txt", "".join(lines[10:]), "unread_file")


async def test_a_first_read_of_a_part_says_nothing_and_a_later_change_is_told(ws):  # noqa: F811
    (ws / "s.txt").write_text("a\n" * 100)
    with chat():
        assert "note" not in await read("s.txt", offset=10, limit=5)
        assert "note" not in await read("s.txt", offset=20, limit=5)
        (ws / "s.txt").write_text("b\n" * 100)
        assert CHANGED in (await read("s.txt", offset=30, limit=5))["note"]
    with chat("two"):
        assert "note" not in await read("s.txt", offset=30, limit=5)
    assert "note" not in await read("s.txt", offset=30, limit=5)          # outside a conversation


async def test_a_changed_masked_file_keeps_its_own_note_and_says_so(ws):  # noqa: F811
    (ws / ".env").write_text("".join(f"KEY{i}=v{i}\n" for i in range(50)))
    with chat():
        plain = (await read(".env"))["note"]
        (ws / ".env").write_text("".join(f"KEY{i}=w{i}\n" for i in range(50)))
        note = (await read(".env", offset=10, limit=5))["note"]
        assert note.startswith(plain) and note.count(CHANGED) == 1
        assert (await read(".env"))["note"] == plain


async def test_a_part_with_the_note_still_fits_one_result(ws):  # noqa: F811
    from tests.server.test_pages_read import as_sent
    (ws / "l.txt").write_text("a line\n" * 5000)
    with chat():
        await read("l.txt")
        (ws / "l.txt").write_text("b line\n" * 5000)
        part = await read("l.txt", offset=10)
        assert CHANGED in part["note"] and "saved to" not in as_sent(part)


# ── a long file counts as read once its end was shown ────────────────────────

LINES = [f"line {i} {'x' * 40}\n" for i in range(600)]


async def test_a_plain_read_cut_by_its_size_doesnt_open_the_way(ws):  # noqa: F811
    """He changes line 500; the write is refused; the model reads again, is shown the first lines, and writes his away."""
    old, his = "".join(LINES), "".join(LINES).replace("line 500 ", "line 500 HIS ")
    (ws / "l.txt").write_text(old)
    with chat():
        first = await read("l.txt")
        whole = first["content"] + (await _to_the_end("l.txt", first))[0]
        assert whole == old
        (ws / "l.txt").write_text(his)
        left_alone(await write("l.txt", whole), ws / "l.txt", his)
        again = await read("l.txt")
        shown = again["content"].count("\n")
        assert 100 < shown < 500 and again["note"].count(CHANGED) == 1
        refused = await write("l.txt", whole)
        left_alone(refused, ws / "l.txt", his, "unread_file")
        assert f"only in part, to line {shown} of its 600" in refused["error"]
        assert f"read it to its end with read_file (offset {shown} goes on)" in refused["error"]
        assert "edit_file" in refused["error"]
        rest, _ = await _to_the_end("l.txt", again)
        assert "HIS" in rest and (await write("l.txt", again["content"] + rest))["ok"]


async def test_the_same_without_a_change_of_his(ws):  # noqa: F811
    (ws / "l.txt").write_text("".join(LINES))
    with chat():
        first = await read("l.txt")
        left_alone(await write("l.txt", first["content"]), ws / "l.txt", "".join(LINES), "unread_file")
        assert (await edit("l.txt", "line 3 ", "line three "))["ok"]                        # the short way, at any time


@pytest.mark.parametrize("parts, opens", [
    ([(0, 40), (40, 60)], True), ([(0, 50), (30, 70)], True), ([(0, 100)], True), ([(0, 60), (0, 10), (60, 40)], True),
    ([(40, 60), (0, 40)], False), ([(0, 40), (41, 59)], False), ([(99, 1)], False), ([(0, 99)], False),
    ([(40, 60), (0, 40), (40, 60)], True)])
async def test_parts_count_as_they_join_from_the_start(ws, parts, opens):  # noqa: F811
    (ws / "s.txt").write_text("".join(LINES[:100]))
    with chat():
        for offset, limit in parts:
            assert (await read("s.txt", offset=offset, limit=limit))["ok"]
        result = await write("s.txt", "x\n")
        assert result.get("ok") is opens and result.get("code") == (None if opens else "unread_file")


async def test_a_part_of_a_new_version_doesnt_move_the_old_line(ws):  # noqa: F811
    old = "".join(LINES[:100])
    his = old.replace("line 5 ", "line 5 HIS ")
    (ws / "s.txt").write_text(old)
    with chat():
        await read("s.txt", limit=60)
        (ws / "s.txt").write_text(his)
        assert CHANGED in (await read("s.txt", offset=60))["note"]
        left_alone(await write("s.txt", old), ws / "s.txt", his, "unread_file")
        assert "note" not in await read("s.txt", limit=60)
        left_alone(await write("s.txt", old), ws / "s.txt", his, "unread_file")
        await read("s.txt", offset=60)
        assert (await write("s.txt", his))["ok"]


@pytest.mark.parametrize("part", [{"limit": 2}, {"offset": 400, "limit": 2}])
async def test_what_a_tool_wrote_stays_read_whatever_part_is_read_next(ws, part):  # noqa: F811
    with chat():
        assert (await write("new.txt", "".join(LINES)))["ok"]
        assert "pages_read" in await read("new.txt", **part)
        assert (await write("new.txt", "short\n"))["ok"]


async def test_a_line_too_long_to_show_names_another_way(ws):  # noqa: F811
    text = "a\n" + "w " * 30_000 + "HIS\nb\n"
    (ws / "one.txt").write_text(text)
    with chat():
        for args in ({}, {"offset": 1}, {"offset": 2}):
            await read("one.txt", **args)
        refused = await write("one.txt", "x")
        said = refused["error"]
        assert refused["code"] == "unread_file" and (ws / "one.txt").read_text() == text
        assert "to line 1 of its 3" in said and "the next line is longer than read_file shows" in said
        assert "read it to its end" not in said                                   # it can't be
        assert (await edit("one.txt", "b\n", "c\n"))["ok"]


@pytest.mark.parametrize("old, new, shown", [
    ("line 3 ", "one\ntwo\nline 3 ", 62), ("line 3 ", "LINE 3 ", 60), ("".join(LINES[10:20]), "", 50),
    ("line 80 ", "a\nb\nline 80 ", 60), ("".join(LINES[55:65]), "", 55)],
    ids=["longer", "same", "shorter", "past it", "across it"])
async def test_an_edit_of_a_file_read_in_part_keeps_the_place(ws, old, new, shown):  # noqa: F811
    """What the edit left counts as read whole only if it was before: the lines never shown still aren't."""
    (ws / "s.txt").write_text("".join(LINES[:100]))
    with chat():
        await read("s.txt", limit=60)
        assert (await edit("s.txt", old, new))["ok"]
        now = (ws / "s.txt").read_text()
        refused = await write("s.txt", "x")
        left_alone(refused, ws / "s.txt", now, "unread_file")
        assert f"to line {shown} of its {now.count(chr(10))}," in refused["error"]
        assert "note" not in await read("s.txt", offset=shown)
        assert (await write("s.txt", now))["ok"]


async def test_the_file_swapped_for_a_link_to_another(ws):  # noqa: F811
    old = "".join(LINES[:100])
    his = old.replace("line 5 ", "line 5 HIS ")
    (ws / "s.txt").write_text(old)
    (ws / "t.txt").write_text(his)
    with chat():
        whole = (await read("s.txt"))["content"]
        (ws / "s.txt").unlink()
        (ws / "s.txt").symlink_to("t.txt")
        assert (await write("s.txt", whole))["code"] == "unread_file"
        await read("s.txt", offset=50, limit=5)
        assert (await write("s.txt", whole))["code"] == "unread_file" and (ws / "t.txt").read_text() == his


# ── a save between the version and the text ──────────────────────────────────

@pytest.fixture
def his_save(monkeypatch):
    """His save lands right after the first of the two, whichever it is: the version taken, or bytes of the text read."""
    pending = []

    def save():
        while pending:
            path, text = pending.pop()
            path.write_text(text)

    class Handle:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def __enter__(self):
            self.inner.__enter__()
            return self

        def __exit__(self, *exc):
            return self.inner.__exit__(*exc)

        def read(self, *a):
            got = self.inner.read(*a)
            save()
            return got

    fdopen, version = os.fdopen, last_read.version

    def versioned(fd):
        got = version(fd)
        save()
        return got
    monkeypatch.setattr(os, "fdopen", lambda *a, **k: Handle(fdopen(*a, **k)))
    monkeypatch.setattr(last_read, "version", versioned)
    return pending


async def test_a_save_while_read_file_reads_is_never_taken_for_read(ws, his_save):  # noqa: F811
    with chat():
        his_save.append((ws / "notes.md", "his words\n"))
        assert (await read("notes.md"))["ok"] and not his_save
        left_alone(await write("notes.md", "mine\n"), ws / "notes.md", "his words\n")


async def test_a_save_while_edit_file_reads_is_kept(ws, his_save):  # noqa: F811
    his = "hello world\nhis words\n"
    with chat():
        await read("notes.md")
        his_save.append((ws / "notes.md", his))
        left_alone(await edit("notes.md", "hello", "goodbye"), ws / "notes.md", his)
        assert not his_save
