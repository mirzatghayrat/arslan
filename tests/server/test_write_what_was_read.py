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


async def test_a_part_counts_as_read(ws):  # noqa: F811
    (ws / "long.txt").write_text("line\n" * 5000)
    with chat():
        assert (await read("long.txt", offset=10, limit=2))["ok"]
        assert (await write("long.txt", "short\n"))["ok"]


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


async def test_a_picture_or_a_binary_can_be_replaced_once_looked_at(ws):  # noqa: F811
    for name, data in (("blob.dat", bytes(range(256)) * 80), ("a.pdf", b"%PDF-1.7\n\x00\x01")):
        (ws / name).write_bytes(data)
        with chat():
            assert (await write(name, "x"))["code"] == "unread_file"
            assert (await read(name))["ok"]
            assert (await write(name, "x"))["ok"], name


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
        assert [last_read.last(tmp_path / name) for name in "abcd"] == ["a", "", "c", "d"]    # the oldest goes first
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
