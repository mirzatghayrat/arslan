"""Spec 8.9, the card of the delete tool: one card for the whole list, asked once; what it shows is exactly what moves.
Through the tool loop, the real gate, `permissions.decide` and the real executor, in a scratch home with its own Trash."""
import asyncio
import json
import os
import threading
import time
import types
from pathlib import Path

import pytest
from sqlalchemy import text

from server.db import session as db_session
from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import (
    approvals,
    checkpoints,
    command_sandbox,
    execution_context,
    move_to_trash,
    permission_store,
    permissions,
    run_redact,
    settings_service,
)
from server.services.move_to_trash import Judged, Listed, Seen
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture
from tests.server.test_move_to_trash import _ended, _rows, _run, _undo, home, top  # noqa: F401

CONV = "c1"
FRAMES = Path(__file__).resolve().parents[2] / "web/src/__tests__/fixtures/trash-ask-frames.json"
FIVE = ("Caches", "Logs", "Developer/Xcode/DerivedData", "Developer/Xcode/iOS DeviceSupport",
        "Developer/CoreSimulator/Caches")


@pytest.fixture(autouse=True)
def cards(monkeypatch):
    async def none(_check_save):
        return ""
    monkeypatch.setattr(permissions, "_fallback", none)          # CI's Linux has no sandbox, which asks before every step
    permission_store._reset_for_tests()
    approvals._reset_for_tests()
    yield
    approvals._reset_for_tests()


class Window:
    """A Mac window that answers each card at once, after `first` (what happens on the disk while the card is open)."""

    def __init__(self, approved=True, first=None, by="mac", **answer):
        self.frames, self.first = [], first
        self.answer = {"approved": approved, "by": by, "scope": "once", "note": "", **answer}

    async def __call__(self, frame):
        self.frames.append(frame)
        if self.first:
            self.first()
        return {**self.answer, "call_id": frame["call_id"]}

    @property
    def shown(self) -> list[str]:
        (frame,) = self.frames
        return [item["path"] for item in frame["items"]]


async def _ask(asker, *paths, run_id=None, conversation=CONV, why="They are old.",
               emit=lambda _event: None) -> dict:
    async def tools():
        return [{"key": "move_to_trash", "description": "x"}]
    turn = ToolTurn(resolve_tools=tools, emit=emit, tool_timeout_s=60, tool_trace=[], convo=[],
                    conversation_id=conversation)
    with execution_context.bind_run(run_id or await _run(conversation_id=conversation)), permissions.asking_with(asker):
        return await tool_loop._run_tool("move_to_trash", {"paths": [str(p) for p in paths], "why": why}, "", turn)


def _mode(monkeypatch, mode):
    async def fixed(_conversation_id, check_save=False):
        return permissions.Mode(mode, mode)
    monkeypatch.setattr(permissions, "mode_for", fixed)


def put(path: Path, content="x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def grow(path: Path) -> None:
    path.write_text(path.read_text() + "more, written while the card was open")


def results(out) -> list[str]:
    return [item["result"] for item in out["items"]]


def trash(home) -> list[str]:                                                    # noqa: F811
    return sorted(p.name for p in (home / ".Trash").iterdir())


# ── one card, the whole list ─────────────────────────────────────────────────────────────────────────────────────────

async def test_one_card_shows_every_item_that_would_move_and_a_yes_moves_exactly_those(top, home):  # noqa: F811
    old, folder = put(home / "Downloads" / "old.zip", "z" * 3000), home / "Documents" / "drafts"
    put(folder / "a.txt", "a" * 500)
    put(folder / "sub" / "b.txt", "b" * 700)
    asked = Window()
    out = await _ask(asked, "notes.md", old, folder, folder / "a.txt", "gone.txt", home / "Documents")
    (frame,) = asked.frames
    assert asked.shown == [str(top.resolve() / "notes.md"), "~/Downloads/old.zip", "~/Documents/drafts"]
    assert [item["size"] for item in frame["items"]] == ["1 KB", "3 KB", "1 KB"]
    assert frame["title"] == "Move 3 items (4 KB) to the Trash?" and frame["why"] == "They are old."
    assert (frame["type"], frame["kind"], frame["perm_kind"], frame["options"]) == (
        "propose_action", "trash", "trash", ["once"])
    assert results(out) == ["moved", "moved", "moved", "went with ~/Documents/drafts", "not moved", "not moved"]
    assert trash(home) == ["drafts", "notes.md", "old.zip"]
    assert "standard folders" in out["items"][5]["why"] and "isn't there" in out["items"][4]["why"]


async def test_a_no_moves_nothing_not_even_what_lies_inside(top, home):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    out = await _ask(Window(False, note="keep it"), "notes.md", old)
    assert old.exists() and (top / "notes.md").exists() and trash(home) == [] and await _rows() == []
    assert out["ok"] is False and "Nothing was moved" in out["error"] and "keep it" in out["error"]
    assert "rm, mv or a script" in out["error"]


@pytest.mark.parametrize("mode, inside, outside", [("ask", 1, 1), ("ask_risky", 0, 1), ("full_access", 0, 1)])
async def test_which_deletes_ask_in_which_mode(top, home, monkeypatch, mode, inside, outside):  # noqa: F811
    _mode(monkeypatch, mode)
    for path, asks in ((top / "notes.md", inside), (put(home / "Downloads" / "old.zip"), outside)):
        window = Window()
        assert (await _ask(window, path))["ok"] and not path.exists()
        assert len(window.frames) == asks


async def test_plan_mode_refuses_it_with_no_card(top, home, monkeypatch):  # noqa: F811
    async def planning(_conversation_id):
        return True
    monkeypatch.setattr(permissions, "in_plan_mode", planning)
    window = Window()
    out = await _ask(window, "notes.md")
    assert out["code"] == "plan_mode" and window.frames == [] and (top / "notes.md").exists()


async def test_a_path_that_holds_a_secret_is_refused_before_the_card_and_shown_nowhere(top, home):  # noqa: F811
    """The one check before any call's line; a secret file's name is no secret."""
    key = "sk-ant-" + "api03-" + "A1b2C3d4E5f6G7h8J9k0" * 3
    old, asked, lines = put(home / "Downloads" / f"{key}.txt"), Window(), []
    out = await _ask(asked, "notes.md", old, emit=lines.append)
    assert out["code"] == "credentials_not_tool_data" and key not in str((out, lines, asked.frames))
    assert old.exists() and (top / "notes.md").exists() and not asked.frames and await _rows() == []
    env = put(top / ".env")
    assert (await _ask(Window(), env, emit=lines.append))["ok"]
    (line,) = [one for one in lines if one["type"] == "tool_call"]
    assert str(env) in line["args_summary"] and line["target"] == ".env"


async def test_half_a_character_pair_in_a_path_leaves_that_item_and_the_call_goes_on(top, home):  # noqa: F811
    old, window, lines = put(home / "Downloads" / "old.zip"), Window(), []
    out = await _ask(window, "a\ud800b", old, emit=lines.append)
    assert results(out) == ["not moved", "moved"] and "isn't a path" in out["items"][0]["why"]
    assert window.shown == ["~/Downloads/old.zip"]
    json.dumps([out, window.frames, lines], ensure_ascii=False).encode()          # as a window and the database get it


async def test_with_nothing_that_may_move_there_is_no_card(top, home):  # noqa: F811
    window = Window()
    out = await _ask(window, home / "Documents", "gone.txt")
    assert window.frames == [] and results(out) == ["not moved", "not moved"]


async def test_what_lies_outside_has_a_row_and_no_saved_copy(top, home):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    run_id = await _run()
    out = await _ask(Window(), old, run_id=run_id)
    assert out["items"][0]["undo"] == "can't bring it back; it is in the Trash"
    ((row),) = await _rows(run_id)
    assert (row.path, row.trash_path, row.copy, row.confirmed) == (str(old), str(home / ".Trash" / "old.zip"), "none", True)
    assert [(root["path"], root.get("trashed")) for root in checkpoints.manifest(run_id)["roots"]] \
        == [(str(top.resolve()), None)]                                           # not its folder, and undo ticks nothing for it


async def test_undo_still_brings_back_what_a_card_moved_from_the_work_folder(top, home):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    run_id = await _run()
    assert (await _ask(Window(), "notes.md", old, run_id=run_id))["ok"]
    await _ended(run_id)
    await _undo(run_id)
    assert (top / "notes.md").exists() and not old.exists()


# ── what other programs run later, in the work folder ─────────────────────────────────────────────────────────────────

RUNS = {"en": "May hold settings that other programs run.", "zh": "里面可能有别的程序会执行的设置。"}


@pytest.mark.parametrize("mode", ["ask", "ask_risky", "full_access"])
async def test_what_other_programs_run_later_asks_in_every_mode_and_every_time(top, home, monkeypatch, mode):  # noqa: F811
    """This tool's own card: for this call only, and its first words say why it asks though the item is in the folder."""
    _mode(monkeypatch, mode)
    for n in range(2):
        put(top / "repo" / ".git" / "hooks" / "pre-commit")
        window = Window()
        out = await _ask(window, "repo", "repo/.git/hooks", put(top / f"{n}.txt"))
        (frame,) = window.frames
        assert frame["title"] == f"{RUNS['en']} Move 2 items (1 KB) to the Trash?" and frame["options"] == ["once"]
        assert window.shown == [str(top.resolve() / "repo"), str(top.resolve() / f"{n}.txt")]
        assert results(out) == ["moved", f"went with {top.resolve() / 'repo'}", "moved"]
    assert trash(home) == ["0.txt", "1.txt", "repo", "repo 2"]


async def test_only_such_an_item_brings_that_sentence_and_a_no_leaves_everything(top, home):  # noqa: F811
    old, window = put(home / "Downloads" / "old.zip"), Window(False)
    put(top / ".vscode" / "tasks.json")
    await _ask(window, old, "notes.md")
    assert not window.frames[0]["title"].startswith(RUNS["en"])
    asked = Window(False)
    await _ask(asked, ".vscode", "notes.md")
    assert asked.frames[0]["title"].startswith(RUNS["en"]) and trash(home) == []


async def test_in_a_folder_too_large_to_map_such_a_folder_still_shows_a_card(top, home, monkeypatch):  # noqa: F811
    from server.services import run_later
    for n in range(20):
        put(top / f"{n}.txt")
    put(top / ".claude" / "agents" / "a.md")
    monkeypatch.setattr(run_later, "WALK_ENTRIES", 10)
    window = Window(False)
    await _ask(window, ".claude")
    assert window.shown == [str(top.resolve() / ".claude")] and (top / ".claude").is_dir()
    assert window.frames[0]["title"].startswith(RUNS["en"])


async def test_a_file_that_goes_with_its_folder_brings_no_card_of_its_own(top, home):  # noqa: F811
    """As for a command: it can move the folder, and not that file."""
    put(top / "app" / ".npmrc")
    window = Window()
    assert results(await _ask(window, "app", "app/.npmrc")) == ["moved", f"went with {top.resolve() / 'app'}"]
    assert window.frames == []
    put(top / "app" / ".npmrc")
    await _ask(window, "app/.npmrc")
    assert len(window.frames) == 1


async def test_a_schedule_leaves_it_and_moves_the_rest(top, home, monkeypatch):  # noqa: F811
    put(home / "Arslan" / "repo" / ".git" / "HEAD")
    out = await _in_a_schedule(home, monkeypatch, "repo", "repo/.git/HEAD")
    assert results(out) == ["moved", "not moved", "moved"] and (home / "Arslan" / "repo" / ".git").is_dir()
    assert "other programs run" in out["items"][1]["why"]


async def test_a_repository_that_moved_on_a_yes_comes_back_only_on_the_users_tick(top, home):  # noqa: F811
    put(top / ".git" / "refs" / "heads" / "build" / "x", "a branch in a folder named build")
    put(top / ".git" / "HEAD", "ref: refs/heads/main")
    run_id = await _run()
    assert "undo" not in (await _ask(Window(), ".git", run_id=run_id))["items"][0]
    await _ended(run_id)
    async with db_session.AsyncSessionLocal() as db:
        from server.api import runs as runs_api
        box = await runs_api.run_checkpoint(run_id, False, db)
    assert box["listed"]["certain"] == [] and [row["path"] for row in box["listed"]["changed"]] == [".git"]
    await checkpoints.restore_files(run_id, add=[(str(top), ".git")])
    assert (top / ".git" / "refs" / "heads" / "build" / "x").exists()


async def test_a_folder_that_came_to_hold_it_while_the_card_was_open_is_left(top, home, monkeypatch):  # noqa: F811
    """Also where its content couldn't be compared: the card had not said so."""
    monkeypatch.setattr(move_to_trash, "LOOK_S", -1)
    monkeypatch.setattr(move_to_trash, "changed", lambda was, seen, now, seen_now, real=move_to_trash.changed: real(
        was, seen, now, seen))
    folder = put(top / "app" / "in" / "a.txt").parent
    out = await _ask(Window(first=lambda: put(folder / ".git" / "HEAD")), "app", put(home / "Downloads" / "old.zip"))
    assert results(out) == ["not moved", "moved"] and "isn't as the card showed it" in out["items"][0]["why"]


async def test_the_card_is_about_the_folder_it_was_judged_for_whatever_is_chosen_since(top, home, monkeypatch):  # noqa: F811
    other = home / "Documents" / "other"
    put(other / "notes.md", "another one")
    old, run_id = put(home / "Downloads" / "old.zip"), await _run()

    def switch():
        async def chosen():
            return other
        monkeypatch.setattr(command_gate, "run_folder", chosen)
    out = await _ask(Window(first=switch), "notes.md", old, run_id=run_id)
    assert results(out) == ["moved", "moved"] and "undo" not in out["items"][0]
    assert [root["path"] for root in checkpoints.manifest(run_id)["roots"]] == [str(top.resolve())]
    await _ended(run_id)
    await _undo(run_id)
    assert (top / "notes.md").exists() and (other / "notes.md").read_text() == "another one"


# ── a disk that doesn't answer, another disk, and how much ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("stuck", ["judge", "look_at"])
async def test_a_disk_that_doesnt_answer_opens_no_card_and_says_so(top, home, monkeypatch, stuck):  # noqa: F811
    monkeypatch.setattr(move_to_trash, "JUDGE_S", 0.05)
    monkeypatch.setattr(move_to_trash, stuck, lambda *args, real=getattr(move_to_trash, stuck): (
        time.sleep(0.3), real(*args))[1])
    window, started = Window(), time.monotonic()
    out = await _ask(window, put(home / "Downloads" / "old.zip"))
    assert out["code"] == "no_answer" and "didn't answer" in out["error"] and window.frames == [] and trash(home) == []
    assert time.monotonic() - started < 5


async def test_one_that_stops_answering_after_the_yes_is_left_and_never_moves_later(top, home, monkeypatch):  # noqa: F811
    real, take, answers, began, judged = move_to_trash._again, move_to_trash._take, threading.Event(), [], threading.Event()

    def stuck(item, shown, work, started, count):
        began.append(started)
        if item.path.name != "b.zip":
            return real(item, shown, work, started, count)
        answers.wait(60)
        try:
            return real(item, shown, work, started, count)
        finally:
            judged.set()

    async def out_of_time(*args):
        moved = await take(*args)                          # the time runs out in the second, however long the first took
        spent = time.monotonic() - began[0]
        monkeypatch.setattr(move_to_trash, "STOP_AFTER_S", spent + 1.0)
        monkeypatch.setattr(move_to_trash, "ANSWER_AFTER_S", spent + 1.1)
        return moved
    monkeypatch.setattr(move_to_trash, "_again", stuck)
    monkeypatch.setattr(move_to_trash, "_take", out_of_time)
    out = await _ask(Window(), *(put(home / "Downloads" / name) for name in ("a.zip", "b.zip", "c.zip")))
    assert results(out) == ["moved", "not moved", "not tried"] and "didn't answer in time" in out["items"][1]["why"]
    answers.set()
    assert await asyncio.to_thread(judged.wait, 30)
    await asyncio.sleep(0.2)
    assert trash(home) == ["a.zip"]


def test_a_walk_that_meets_another_disk_isnt_the_whole_size(home, monkeypatch):  # noqa: F811
    folder, real = put(home / "Downloads" / "big" / "sub" / "a.bin", "a" * 5000).parent.parent, os.lstat
    put(folder / "b.bin", "b" * 100)
    assert move_to_trash.look(folder, time.monotonic() + 5).whole

    def elsewhere(path, **kw):
        found = real(path, **kw)
        if path != folder:
            return found
        return types.SimpleNamespace(**{name: getattr(found, name) for name in ("st_mode", "st_size", "st_mtime_ns")},
                                     st_dev=found.st_dev + 1)
    monkeypatch.setattr(os, "lstat", elsewhere)
    seen = move_to_trash.look(folder, time.monotonic() + 5)
    assert (seen.size, seen.whole) == (100, False)


async def test_each_record_and_the_note_say_how_much_with_a_card_and_without(top, home, monkeypatch):  # noqa: F811
    old = put(home / "Downloads" / "old.zip", "z" * 3_000_000)
    put(top / "folder" / "a.bin", "a" * 2_000_000)
    first, second, third = await _run(), await _run(), await _run()
    out = await _ask(Window(), old, run_id=first)
    assert "how much that was (3.0 MB)" in out["note"] and [row.size for row in await _rows(first)] == [3_000_000]
    out = await _ask(Window(), "folder", "notes.md", run_id=second)
    assert "(2.0 MB)" in out["note"] and out["items"][0]["size"] == "2.0 MB"
    assert [row.size for row in await _rows(second)] == [2_000_000, os.stat(home / ".Trash" / "notes.md").st_size]
    monkeypatch.setattr(move_to_trash, "LOOK_S", -1)
    out = await _ask(Window(), put(top / "folder" / "a.bin").parent, run_id=third)
    assert "(at least 0 KB)" in out["note"] and [row.size for row in await _rows(third)] == [None]


# ── what is shown ────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_name_that_hides_or_turns_text_is_shown_for_what_it_is(top, home):  # noqa: F811
    names = ("a\u202egpj.txt", "two\nlines", "zero\u200bwidth", "Screenshot at 3.04\u202fPM.png")
    window = Window(False)
    await _ask(window, *(put(home / "Downloads" / name) for name in names))
    assert window.shown == ["~/Downloads/a[U+202E]gpj.txt", "~/Downloads/two[U+000A]lines",
                            "~/Downloads/zero[U+200B]width",
                            "~/Downloads/Screenshot at 3.04\u202fPM.png"]          # the Mac's own space before PM


async def test_a_list_too_long_to_show_is_refused_whole_and_never_cut(top, home, monkeypatch):  # noqa: F811
    paths = [put(home / "Downloads" / f"{n} {'x' * 200}") for n in range(12)]
    fits = sum(len(move_to_trash._shown(p)) for p in paths)
    monkeypatch.setattr(move_to_trash, "CARD_MAX", fits - 1)
    window = Window()
    out = await _ask(window, *paths)
    assert window.frames == [] and trash(home) == [] and out["ok"] is False
    assert "Nothing was moved" in out["error"] and "fewer items" in out["error"]
    monkeypatch.setattr(move_to_trash, "CARD_MAX", fits)
    assert (await _ask(window, *paths))["moved"] == 12


def test_the_limit_is_forty_thousand_and_the_other_cards_keep_theirs():
    from server.ws import protocol
    assert (move_to_trash.CARD_MAX, move_to_trash.MAX_ITEMS, protocol.DETAIL_MAX) == (40_000, 200, 4000)


async def test_a_walk_that_isnt_finished_says_at_least(top, home, monkeypatch):  # noqa: F811
    put(home / "Downloads" / "big" / "a.bin", "a" * 5000)
    monkeypatch.setattr(move_to_trash, "LOOK_S", -1)
    window = Window(False)
    await _ask(window, home / "Downloads" / "big")
    (frame,) = window.frames
    assert frame["items"][0]["size"].startswith("at least ") and "(at least " in frame["title"]


async def test_one_slow_folder_leaves_the_others_their_time_and_what_is_gone_by_then_isnt_shown(top, home, monkeypatch):  # noqa: F811
    paths, given, real = [put(home / "Downloads" / name) for name in ("1", "2", "3")], [], move_to_trash.look

    def look(path, until):
        given.append(until - time.monotonic())
        if path == paths[1]:
            raise FileNotFoundError(path)
        return real(path, until)
    monkeypatch.setattr(move_to_trash, "LOOK_S", 300)
    monkeypatch.setattr(move_to_trash, "look", look)
    window = Window(False)
    await _ask(window, *paths)
    assert [round(seconds, -1) for seconds in given] == [100, 150, 300]           # of what is left, each its share
    assert [item["path"][-2:] for item in window.frames[0]["items"]] == ["/1", "/3"] and "2 items" in window.frames[0]["title"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
async def test_a_folder_that_cant_be_read_whole_says_so(top, home):  # noqa: F811
    shut = home / "Downloads" / "big" / "shut"
    put(shut / "a.bin", "a" * 5000)
    put(home / "Downloads" / "big" / "b.bin", "b" * 2000)
    shut.chmod(0)
    window = Window(False)
    try:
        await _ask(window, home / "Downloads" / "big")
    finally:
        shut.chmod(0o700)
    (item,) = window.frames[0]["items"]
    assert item["size"] == "at least 2 KB" and item["unread"] is True


async def test_a_links_target_isnt_counted(top, home):  # noqa: F811
    put(home / "Documents" / "large.bin", "a" * 50_000)
    folder = home / "Downloads" / "links"
    folder.mkdir(parents=True)
    (folder / "to").symlink_to(home / "Documents")
    window = Window(False)
    await _ask(window, folder)
    assert window.frames[0]["items"][0]["size"] == "1 KB"


@pytest.mark.parametrize("size, lang, said", [
    (0, "en", "0 KB"), (1, "en", "1 KB"), (999_499, "en", "999 KB"), (1_000_000, "en", "1.0 MB"),
    (3_400_000_000, "zh", "3.4 GB"), (3_400_000_000, "de", "3,4 GB"), (3_400_000_000, "fr", "3,4 Go"),
    (2_500_000_000_000, "en", "2.5 TB")])
def test_a_size_reads_as_the_finders(size, lang, said):
    assert move_to_trash.size_text(size, lang) == said


@pytest.mark.parametrize("lang, title", [
    ("en", "Move 12 items (3.4 GB) to the Trash?"), ("zh", "把 12 项（3.4 GB）移到废纸篓？")])
def test_the_title_is_the_agreed_one(lang, title):
    from server.services import card_purpose
    assert card_purpose.heading("trash", lang, count=12, size="3.4 GB") == title


# ── after the yes: as shown, or left ─────────────────────────────────────────────────────────────────────────────────

def _same_size_new_date(path):
    path.write_text("y" * len(path.read_text()))
    os.utime(path, (1, 1))


def _dates_kept(path, change):
    was = os.stat(path)
    change()
    os.utime(path, ns=(was.st_atime_ns, was.st_mtime_ns))


CHANGES = {
    "a file that grew and kept its date": (False, lambda p: _dates_kept(p, lambda: grow(p))),
    "a folder whose file grew and kept its date": (True, lambda p: _dates_kept(
        p / "sub" / "in.txt", lambda: grow(p / "sub" / "in.txt"))),
    "a folder with one more empty old file, its own date kept": (True, lambda p: _dates_kept(
        p, lambda: os.utime(put(p / "empty", ""), (1, 1)))),
    "a file that grew": (False, grow),
    "a file with other content of the same length": (False, _same_size_new_date),
    "another file in its place": (False, lambda p: (put(p.with_name("new"), p.read_text()), os.replace(p.with_name("new"), p))),
    "a file that is gone": (False, lambda p: p.unlink()),
    "a folder with one more file": (True, lambda p: put(p / "new.txt", "")),
    "a folder whose file grew": (True, lambda p: grow(p / "sub" / "in.txt")),
    "a folder whose file was written over": (True, lambda p: _same_size_new_date(p / "sub" / "in.txt")),
    "another folder in its place": (True, lambda p: (p.rename(p.with_name("away")), put(p / "sub" / "in.txt"))),
}


@pytest.mark.parametrize("what", CHANGES)
@pytest.mark.parametrize("place", ["outside", "inside"])
async def test_what_changed_while_the_card_was_open_is_left_and_named_and_the_rest_goes(top, home, place, what):  # noqa: F811
    is_folder, change = CHANGES[what]
    item = (home / "Downloads" if place == "outside" else top) / "item"
    put(item / "sub" / "in.txt" if is_folder else item, "x" * 40)
    put(home / "Downloads" / "other.zip")
    out = await _ask(Window(first=lambda: change(item)), item, home / "Downloads" / "other.zip")
    assert results(out) == ["not moved", "moved"] and out["ok"] is False
    assert trash(home) == ["other.zip"]
    why = out["items"][0]["why"]
    assert ("isn't there" if what == "a file that is gone" else "as the card showed it") in why, why


def _seen_in_the_finder(folder):
    """What the Finder leaves in a folder that was opened: its file, and with it a new date of the folder."""
    put(folder / ".DS_Store", "Bud1" * 1500)


@pytest.mark.parametrize("before", ["there before", "new"])
@pytest.mark.parametrize("place", ["outside", "inside"])
async def test_looking_into_a_folder_in_the_finder_first_changes_nothing(top, home, place, before):  # noqa: F811
    folder = (home / "Downloads" if place == "outside" else top) / "exports"
    put(folder / "sub" / "deep" / "in.txt"), (folder / "empty").mkdir()
    looked_at = [folder, folder / "sub", folder / "sub" / "deep", folder / "empty"]
    if before == "there before":
        for one in looked_at:
            put(one / ".DS_Store", "Bud1")

    def look():
        for one in looked_at:
            if before == "there before":                                    # written anew, as another file
                (one / ".DS_Store").unlink()
            _seen_in_the_finder(one)
    out = await _ask(Window(first=look), folder, put(home / "Downloads" / "other.zip"))
    assert results(out) == ["moved", "moved"]
    assert (home / ".Trash" / "exports" / "sub" / "deep" / ".DS_Store").exists()              # it goes with its folder


BESIDE_IT = {
    "a new file too": lambda p: put(p / "sub" / "new.txt", ""),
    "a file renamed": lambda p: (p / "sub" / "in.txt").rename(p / "sub" / "on.txt"),
    "a file moved to another folder in it": lambda p: (p / "sub" / "in.txt").rename(p / "in.txt"),
    "another file with the same size and date": lambda p: (
        os.utime(put(p / "sub" / "n", "y" * 40), (1, 1)), os.replace(p / "sub" / "n", p / "sub" / "in.txt")),
    "a link of that name": lambda p: ((p / "sub" / ".DS_Store").unlink(), (p / "sub" / ".DS_Store").symlink_to("in.txt")),
    "a folder of that name": lambda p: ((p / "sub" / ".DS_Store").unlink(), (p / "sub" / ".DS_Store").mkdir()),
    "another hidden file": lambda p: put(p / "sub" / ".notes", ""),
    "a longer name": lambda p: put(p / "sub" / "x.DS_Store", ""),
}


@pytest.mark.parametrize("what", BESIDE_IT)
async def test_only_that_file_is_left_out(top, home, what):  # noqa: F811
    folder = home / "Downloads" / "exports"
    os.utime(put(folder / "sub" / "in.txt", "x" * 40), (1, 1))
    out = await _ask(Window(first=lambda: (_seen_in_the_finder(folder / "sub"), BESIDE_IT[what](folder))), folder)
    assert results(out) == ["not moved"] and "as the card showed it" in out["items"][0]["why"]


async def test_an_item_that_is_itself_such_a_file_stays_strict(top, home):  # noqa: F811
    item = put(home / "Downloads" / ".DS_Store")
    assert results(await _ask(Window(first=lambda: grow(item)), item)) == ["not moved"]


async def test_where_the_walk_was_cut_short_only_that_file_explains_a_new_date(top, home, monkeypatch):  # noqa: F811
    real, seen, more = move_to_trash.look, home / "Downloads" / "seen", home / "Downloads" / "more"

    def cut_short(path, _until):
        """The folder's own list, and no further: the time is out once a folder below it is read."""
        with monkeypatch.context() as patch:
            below = []
            scan = os.scandir
            patch.setattr(move_to_trash.os, "scandir", lambda folder: (below.append(folder), scan(folder))[1])
            patch.setattr(move_to_trash, "time", types.SimpleNamespace(monotonic=lambda: len(below)))
            return real(path, 1)
    for one in (seen, more):
        put(one / "sub" / "a"), put(one / "b")
        assert not cut_short(one, 0).whole
    monkeypatch.setattr(move_to_trash, "look", cut_short)
    out = await _ask(Window(first=lambda: (_seen_in_the_finder(seen), _seen_in_the_finder(more), put(more / "c"))), seen, more)
    assert results(out) == ["moved", "not moved"]


async def test_what_has_come_under_a_refusal_meanwhile_is_left(top, home, monkeypatch):  # noqa: F811
    folder = home / "Downloads" / "app"
    put(folder / "x")
    monkeypatch.setattr(command_sandbox, "app_data_folders", lambda: [("Mail", folder)] if asked.frames else [])
    asked = Window()
    out = await _ask(asked, folder)
    assert results(out) == ["not moved"] and "Mail's own data" in out["items"][0]["why"] and folder.exists()


async def test_where_the_walk_was_cut_short_the_folder_itself_and_its_own_date_decide(top, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(move_to_trash, "LOOK_S", -1)
    deep, shallow = home / "Downloads" / "deep", home / "Downloads" / "shallow"
    put(deep / "sub" / "a"), put(shallow / "a")
    out = await _ask(Window(first=lambda: (grow(deep / "sub" / "a"), put(shallow / "b"))), deep, shallow)
    assert results(out) == ["moved", "not moved"]


def test_how_far_a_cut_short_walk_came_is_no_change():
    item = Judged("~/x", move_to_trash.CARD, "", Path("/x"), (1, 2), True)
    shown, now = Seen(10, newest=5, own=1, content=3, whole=False), Seen(20, newest=9, own=1, content=6)
    assert not move_to_trash.changed(item, shown, item, now)
    assert move_to_trash.changed(item, shown, item, Seen(20, newest=9, own=2, content=6))


@pytest.mark.parametrize("now", [{"whole": False}, {"unread": True}])
def test_a_folder_seen_whole_then_has_to_be_seen_whole_again(now):
    """What wasn't reached or can't be read any more could be new."""
    item = Judged("~/x", move_to_trash.CARD, "", Path("/x"), (1, 2), True)
    assert move_to_trash.changed(item, Seen(10, newest=5, own=1, content=3), item, Seen(10, newest=5, own=1, content=3, **now))


async def test_a_walk_that_was_whole_and_cant_be_finished_again_leaves_the_folder(top, home, monkeypatch):  # noqa: F811
    folder, real = home / "Downloads" / "big", move_to_trash.look
    put(folder / "a")
    out = await _ask(Window(first=lambda: monkeypatch.setattr(move_to_trash, "look", lambda path, until: real(path, 0))), folder)
    assert folder.exists() and "as the card showed it" in out["items"][0]["why"]


# ── the five places whose content comes back ─────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("place", FIVE)
async def test_in_these_five_places_the_same_folder_is_enough(top, home, place):  # noqa: F811
    folder = home / "Library" / place / "com.example.browser"
    put(folder / "data" / "a.bin", "a" * 1000)
    asked = Window(first=lambda: put(folder / "data" / "b.bin", "b" * 9000))
    out = await _ask(asked, folder)
    (item,) = asked.frames[0]["items"]
    assert item["changing"] is True and item["size"] == "1 KB now"
    assert results(out) == ["moved"] and (home / ".Trash" / "com.example.browser" / "data" / "b.bin").exists()
    assert out["items"][0]["size"] == "10 KB" and "more than double" in out["items"][0]["grew"]
    assert "1 KB" in out["items"][0]["grew"]


async def test_less_than_double_isnt_remarked_on(top, home):  # noqa: F811
    folder = home / "Library" / "Caches" / "com.example.browser"
    put(folder / "a.bin", "a" * 4000)
    out = await _ask(Window(first=lambda: put(folder / "b.bin", "b" * 4000)), folder)
    assert out["items"][0]["size"] == "8 KB" and "grew" not in out["items"][0]


@pytest.mark.parametrize("place", FIVE)
async def test_another_folder_in_its_place_is_left_there_too(top, home, place):  # noqa: F811
    folder = home / "Library" / place / "com.example.browser"
    put(folder / "a")
    out = await _ask(Window(first=lambda: (folder.rename(folder.with_name("away")), put(folder / "a"))), folder)
    assert results(out) == ["not moved"] and folder.exists()
    assert "as the card showed it" in out["items"][0]["why"]


async def test_a_link_put_in_its_place_is_left(top, home):  # noqa: F811
    folder = home / "Library" / "Caches" / "com.example.browser"
    put(folder / "a")
    out = await _ask(Window(first=lambda: (folder.rename(folder.with_name("away")),
                                           folder.symlink_to(folder.with_name("away")))), folder)
    assert results(out) == ["not moved"] and folder.is_symlink()
    assert "as the card showed it" in out["items"][0]["why"]


@pytest.mark.parametrize("place", ["Caches", "Logs"])
async def test_a_single_file_there_stays_strict(top, home, place):  # noqa: F811
    log = put(home / "Library" / place / "app.log")
    asked = Window(first=lambda: grow(log))
    assert results(await _ask(asked, log)) == ["not moved"]
    assert "changing" not in asked.frames[0]["items"][0]


@pytest.mark.parametrize("where", [
    "Library/Developer/Xcode/Archives/2026-12-01", "Documents/Caches/com.example.browser", "Documents/Library/Caches/app",
    "Downloads/build", "Downloads/cache", "Downloads/node_modules", "Documents/Logs/app", "Documents/DerivedData/app"])
async def test_an_archive_or_a_folder_of_the_same_name_elsewhere_stays_strict(top, home, where):  # noqa: F811
    folder = home / where
    put(folder / "a")
    asked = Window(first=lambda: put(folder / "b"))
    assert results(await _ask(asked, folder)) == ["not moved"] and folder.exists()
    assert "changing" not in asked.frames[0]["items"][0] and " now" not in asked.frames[0]["items"][0]["size"]


async def test_a_link_that_leads_into_one_of_them_is_a_link_and_the_card_shows_the_resolved_path(top, home):  # noqa: F811
    folder = home / "Library" / "Caches" / "com.example.browser"
    put(folder / "a")
    (home / "Documents").mkdir()
    link, way = home / "Documents" / "short", home / "Documents" / "caches"
    link.symlink_to(folder)
    way.symlink_to(home / "Library" / "Caches")
    asked = Window()
    out = await _ask(asked, link)
    assert "changing" not in asked.frames[0]["items"][0]
    assert results(out) == ["moved"] and (folder / "a").exists()                   # the link itself, not where it leads
    by_the_way = Window(first=lambda: put(folder / "b"))
    assert results(await _ask(by_the_way, way / "com.example.browser")) == ["moved"]
    assert by_the_way.shown == ["~/Library/Caches/com.example.browser"]


async def test_a_caches_folder_that_is_a_link_to_elsewhere_makes_nothing_there_lax(top, home):  # noqa: F811
    folder = home / "Documents" / "letters"
    put(folder / "a")
    (home / "Library").mkdir()
    (home / "Library" / "Caches").symlink_to(home / "Documents")
    asked = Window(first=lambda: put(folder / "b"))
    assert results(await _ask(asked, folder)) == ["not moved"] and "changing" not in asked.frames[0]["items"][0]


async def test_an_application_put_together_in_a_cache_while_the_card_was_open_is_left(top, home):  # noqa: F811
    cache = put(home / "Library" / "Caches" / "com.example.app" / "db").parent
    out = await _ask(Window(first=lambda: put(cache / "Contents" / "Info.plist")), cache)
    assert results(out) == ["not moved"] and "application" in out["items"][0]["why"]


@pytest.mark.parametrize("label, listing", [
    ("Mail's own data", "app_data_folders"), ("credentials", "user_secrets")])
async def test_what_must_never_move_and_has_appeared_inside_refuses_it(top, home, monkeypatch, label, listing):  # noqa: F811
    folder = home / "Library" / "Caches" / "com.example.browser"
    put(folder / "a")
    held = folder / "held"
    monkeypatch.setattr(command_sandbox, listing, lambda: [("Mail", held)] if listing == "app_data_folders" else [held])
    out = await _ask(Window(first=lambda: held.mkdir()), folder)
    assert results(out) == ["not moved"] and label in out["items"][0]["why"] and held.exists()


# ── what a yes covers ────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_yes_covers_its_own_call_once(top, home):  # noqa: F811
    one, two = put(home / "Downloads" / "1.zip"), put(home / "Downloads" / "2.zip")
    window = Window()
    assert (await _ask(window, one))["ok"]
    put(one)
    assert (await _ask(window, one))["ok"] and (await _ask(window, two, conversation="c2"))["ok"]
    assert len(window.frames) == 3                                                # asked each time
    async with db_session.AsyncSessionLocal() as db:
        assert not (await db.execute(text("SELECT count(*) FROM permission_grants"))).scalar()


async def test_a_yes_whose_call_never_ran_moves_nothing_later(top, home):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    move_to_trash.approve(move_to_trash.look_at(move_to_trash.judge([str(old)], top, True), top))
    assert results(await _ask(None, old)) == ["not moved"] and old.exists()       # the next call's gate takes it back


def _asker(monkeypatch, conversation=CONV):
    """A job's real card surface; the frames it sends to every window."""
    sent = []
    monkeypatch.setattr(approvals.run_registry, "make_emit", lambda _c, skip=None: sent.append)
    return approvals.BroadcastAsker(conversation), sent


async def _cards(count=1) -> list[approvals.Pending]:
    for _ in range(400):
        if len(approvals._pending) >= count:
            return list(approvals._pending.values())
        await asyncio.sleep(0.01)
    raise AssertionError("no card opened")


def _yes(pending, **more) -> dict:
    return {"type": "confirm_action", "call_id": pending.call_id, **more}


async def test_two_identical_calls_get_two_cards(top, home, monkeypatch):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    calls = [asyncio.ensure_future(_ask(_asker(monkeypatch)[0], old)) for _ in range(2)]
    first, second = await _cards(2)
    approvals.answer(_yes(first))
    approvals.answer({"type": "cancel_action", "call_id": second.call_id})
    assert sorted(out["ok"] for out in await asyncio.gather(*calls)) == [False, True]


async def test_two_windows_open_at_once_the_first_answer_counts_and_both_close(top, home, monkeypatch):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    asker, sent = _asker(monkeypatch)
    call = asyncio.ensure_future(_ask(asker, old))
    (card,) = await _cards()
    (second,) = approvals.pending_cards(CONV)
    assert second.keys() >= card.frame.keys() and second["items"] == card.frame["items"] != []     # drawn whole there too
    assert approvals.answer({"type": "cancel_action", "call_id": card.call_id})
    assert approvals.answer(_yes(card))                                              # the other window, too late
    out = await call
    assert out["ok"] is False and old.exists()
    assert [f["outcome"] for f in sent if f["type"] == "card_resolved"] == ["declined"]


@pytest.mark.parametrize("source", ["phone", "island", "inbox", "someone"])
async def test_only_the_window_that_shows_the_list_can_say_yes(top, home, monkeypatch, source):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    call = asyncio.ensure_future(_ask(_asker(monkeypatch)[0], old))
    (card,) = await _cards()
    assert card.frame["phone_can_approve"] is False and not approvals.island_may_answer(card.frame)
    approvals.answer(_yes(card, source=source))
    for route in ("island", "inbox"):
        with pytest.raises(approvals.OpenInArslan):
            approvals.answer_by_id(card.call_id, True, source=route)
    await asyncio.sleep(0.05)
    assert not call.done() and old.exists()
    approvals.answer({"type": "cancel_action", "call_id": card.call_id, "source": "phone"})    # a no from anywhere
    assert (await call)["ok"] is False and old.exists()


async def test_a_yes_after_the_thirty_minutes_moves_nothing_and_isnt_a_no(top, home, monkeypatch):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    asker, _ = _asker(monkeypatch)
    monkeypatch.setattr(approvals, "TIMEOUT_S", 0.2)
    call = asyncio.ensure_future(_ask(asker, old))
    (card,) = await _cards()
    out = await call
    assert not approvals.answer(_yes(card)) and old.exists() and trash(home) == []
    assert "Nothing was moved" in out["error"] and "NOT a refusal" in out["error"]
    later = await _ask(asker, old)                                                  # the person is away: no new card
    assert "NOT a refusal" in later["error"] and not approvals._pending and old.exists()
    async with db_session.AsyncSessionLocal() as db:
        listed = [(r.kind, r.decision, r.target) for r in await permission_store.recent(db)]
    assert listed == [("trash", "expired", "Move 1 item (1 KB) to the Trash?")] * 2


async def test_a_restart_while_the_card_is_open_moves_nothing(top, home, monkeypatch):  # noqa: F811
    old = put(home / "Downloads" / "old.zip")
    call = asyncio.ensure_future(_ask(_asker(monkeypatch)[0], old))
    (card,) = await _cards()
    call.cancel()                                                                   # the process ends; its cards go
    with pytest.raises(asyncio.CancelledError):
        await call
    approvals._reset_for_tests()
    assert not approvals.answer(_yes(card)) and approvals.pending_cards(CONV) == []
    assert old.exists() and await _rows() == []


# ── nobody there ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def _in_a_schedule(home, monkeypatch, *paths):  # noqa: F811
    own = home / "Arslan"
    put(own / "report.txt")
    monkeypatch.setattr(settings_service, "default_workspace", lambda: own)
    token = command_gate._FIRE.set("scheduled-1")
    try:
        return await _ask(None, "report.txt", *paths)
    finally:
        command_gate._FIRE.reset(token)


async def test_a_schedule_moves_inside_items_only_and_what_it_left_is_listed(top, home, monkeypatch):  # noqa: F811
    out = await _in_a_schedule(home, monkeypatch, top / "notes.md")
    assert results(out) == ["moved", "not moved"] and (top / "notes.md").exists()
    assert "needs the user's yes on a card" in out["items"][1]["why"]
    async with db_session.AsyncSessionLocal() as db:
        assert [(r.kind, r.decision) for r in await permission_store.recent(db)] == [("trash", "deny")]


async def test_a_schedule_in_ask_every_step_moves_nothing(top, home, monkeypatch):  # noqa: F811
    _mode(monkeypatch, "ask")
    out = await _in_a_schedule(home, monkeypatch)
    assert out["ok"] is False and (home / "Arslan" / "report.txt").exists()


# ── the long text stays on the card ──────────────────────────────────────────────────────────────────────────────────

async def test_only_the_windows_get_the_list(top, home, monkeypatch):  # noqa: F811
    old = put(home / "Downloads" / "only-on-the-card.zip")
    call = asyncio.ensure_future(_ask(_asker(monkeypatch)[0], old))
    (card,) = await _cards()
    assert "only-on-the-card" in json.dumps(card.frame["items"])
    rest = {k: v for k, v in card.frame.items() if k != "items"}
    assert "only-on-the-card" not in json.dumps(rest)                                # the Bridge reads kind, target, phone
    assert (rest["target"], rest["detail"]) == ("Move 1 item (1 KB) to the Trash?", "")
    (waiting,) = approvals.all_pending()                                             # the Inbox, the island, the sidebar
    assert "only-on-the-card" not in json.dumps(waiting) and waiting["frame"]["title"] == card.frame["title"]
    approvals.answer({"type": "cancel_action", "call_id": card.call_id})
    await call


async def _stored() -> str:
    """Every row of every table."""
    async with db_session.AsyncSessionLocal() as db:
        names = (await db.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))).scalars().all()
        rows = [str(tuple(row)) for name in names for row in (await db.execute(text(f'SELECT * FROM "{name}"'))).all()]
    return "\n".join(rows)


@pytest.mark.parametrize("answer", ["yes", "no", "nobody", "a crash"])
async def test_erasing_the_runs_details_leaves_no_path_of_the_card_anywhere(top, home, monkeypatch, answer):  # noqa: F811
    old = put(home / "Downloads" / "only-on-the-card.zip")
    run_id = await _run()
    if answer == "nobody":
        monkeypatch.setattr(approvals, "TIMEOUT_S", 0.1)
    call = asyncio.ensure_future(_ask(_asker(monkeypatch)[0], old, run_id=run_id))
    (card,) = await _cards()
    if answer == "a crash":
        call.cancel()
        await asyncio.wait({call})
    else:
        if answer != "nobody":
            approvals.answer({"type": f"{'confirm' if answer == 'yes' else 'cancel'}_action", "call_id": card.call_id})
        await call
        assert "Move 1 item (1 KB) to the Trash?" in await _stored()                                   # the decision itself is kept
    assert ("only-on-the-card" in await _stored()) is (answer == "yes")             # the row of what moved
    await run_redact.redact_run(run_id)
    assert "only-on-the-card" not in await _stored()


# ── the web's pictures and tests are of the server's own frames ──────────────────────────────────────────────────────

def _made_up(count: int, rel: str = "") -> Listed:
    """Made-up items, no disk: the first is a cache. `rel`: one item in the work folder that other programs run."""
    names = [("Library/Caches/com.example.browser", True, 2_310_000_000), ("Downloads/Installer 4.2.dmg", False, 912_400_000),
             ("Documents/Old exports", True, 178_200_000)]
    names += [(f"Downloads/Scans/2025/scan {n:03}.pdf", False, 1_000_000 + 70_000 * n) for n in range(count - 3)]
    names = [(f"project/{rel}", True, 4_200_000)] if rel else names
    judged, seen = [], {}
    for n, (name, is_folder, size) in enumerate(names):
        path = Path.home() / name
        judged.append(Judged(name, move_to_trash.CARD, "", path, (1, n), is_folder, rel, comes_back=not n and not rel))
        date = (1_780_000_000 + n * 86_400) * 10 ** 9
        seen[path] = Seen(size, date, date)
    return Listed(judged, seen, Path.home() / "project")


async def test_the_webs_fixture_is_what_the_server_sends(top, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    built = {}
    for lang in ("en", "zh"):
        for count, rel in ((3, ""), (60, ""), (1, ".git")):
            window = Window(False)
            with permissions.asking_with(window):
                await permissions.decide(move_to_trash.request(_made_up(count, rel), "They are old and you asked for space."
                                                               if lang == "en" else "都是旧的，你说要腾点空间。", lang),
                                         permissions.Context(CONV))
            (frame,) = window.frames
            built[f"{lang}-{rel[1:] or count}"] = {**frame, "call_id": "k", "dedupe": "k", "expires_at": 1_800_001_800}
    if os.environ.get("WRITE_FRAMES"):
        FRAMES.write_text(json.dumps(built, ensure_ascii=False, indent=1) + "\n")
    assert json.loads(FRAMES.read_text()) == built
