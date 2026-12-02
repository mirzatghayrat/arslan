# ruff: noqa: F811 — `ws` is the restore tests' fixture, taken by name
"""v0.1.66, the user's rule of 2026-12-02 (design v5.1 in #1094): "Undo this turn" takes back what changed where the
turn's commands worked, and leaves out only what is clearly unrelated (checkpoints.CERTAIN / INCLUDED).

- Certain (`wrote`, `named`, `sent`): a file tool claimed it, a command's output by the reads table changed during that
  command's own run, or attach_file sent a file the run made.
- Included: it changed during a may-write command's own run, in that command's folder, under a folder it named, in
  what it unpacked, while git moved the tree, or it is new. The undo box names each before the click.
- Not tied: anything no command's own window covers (the user's own edit between steps), or a subfolder the turn only
  read. Left unless ticked.
- A change of several paths (a move, the repository) goes back whole or stays whole, checked on both sides first.
- Undo never destroys the version it replaces: it goes to the Trash first.
Synthetic folders and names only; the "other program" is the test itself writing inside or between the turn's steps.
"""
import shutil
import subprocess
import time

import pytest

from server.orchestrator import run_trace
from server.services import checkpoints
from tests.server.test_s3a_checkpoint_restore import _plenty_of_disk, _trash, ws  # noqa: F401 — fixtures

pytestmark = pytest.mark.usefixtures("_plenty_of_disk")


@pytest.fixture(autouse=True)
def _short_slack(monkeypatch):
    monkeypatch.setattr(checkpoints, "WINDOW_SLACK_S", 0.05)


def _pause():
    time.sleep(0.12)                    # well outside the test's slack, so a write lands before or after a window


async def _command(run_id, ws, command, during=lambda: None):
    """A command of the run: its window, with what `during` writes inside it."""
    start = time.time()
    _pause()
    during()
    _pause()
    await checkpoints.note_command(run_id, ws, start, time.time(), command)


async def _finish(run_id, attached=()):
    with run_trace.collecting():
        for path in attached:
            run_trace.record(tool="attach_file", args={"path": path}, result={"ok": True}, ok=True, error=None, ms=None)
        await checkpoints.finish(run_id)


def _by(run_id) -> dict:
    return checkpoints.manifest(run_id)["roots"][0]["by"]


def _units(run_id) -> list[dict]:
    return checkpoints.manifest(run_id)["roots"][0]["units"]


def _git(ws, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "gc.auto=0",
                    "-c", "maintenance.auto=false", *args], cwd=ws, check=True, capture_output=True)


def _repo(ws):
    _git(ws, "init", "-q")
    _git(ws, "add", "notes.md")
    _git(ws, "commit", "-qm", "base")


# ── the user's two conditions and the audit's three ──────────────────────────────────────────────────────────────

async def test_the_users_layout_a_report_written_where_a_program_also_writes(ws, tmp_path):
    """Condition 2: `Reports/` holds files a periodic program rewrites; the turn writes `-o Reports/weekly.md` while the
    program rewrites them. The report is certain; the program's files are included, named in the undo box, put back,
    and the program's versions go to the Trash."""
    (ws / "Reports").mkdir()
    for name in ("history.csv", "daily.log"):
        (ws / "Reports" / name).write_text("v1")

    def report_while_the_program_writes():
        (ws / "Reports" / "weekly.md").write_text("the report")
        for name in ("history.csv", "daily.log"):
            (ws / "Reports" / name).write_text("v2 from the program")
    await checkpoints.ensure(1, [ws])
    await _command(1, ws, "python3 report.py -o Reports/weekly.md", during=report_while_the_program_writes)
    await _finish(1)
    assert _by(1) == {"Reports/weekly.md": "named", "Reports/history.csv": "in_command_folder",
                      "Reports/daily.log": "in_command_folder"}
    box = checkpoints.summary(1, 0)
    assert (box["certain"], box["included_count"], box["other_count"]) == (1, 2, 0)
    assert [(one["path"], one["by"]) for one in box["included"]] == [
        ("Reports/daily.log", "in_command_folder"), ("Reports/history.csv", "in_command_folder")]
    out = (await checkpoints.restore_files(1))["runs"][0]
    assert out["trashed"] == ["Reports/weekly.md"] and sorted(out["restored"]) == ["Reports/daily.log",
                                                                                 "Reports/history.csv"]
    assert all((ws / "Reports" / n).read_text() == "v1" for n in ("history.csv", "daily.log"))
    assert sorted(out["replaced"]) == ["Reports/daily.log", "Reports/history.csv"]
    assert _trash(tmp_path) == ["Arslan undo daily.log", "Arslan undo history.csv", "Arslan undo weekly.md"]
    (ws / "Reports" / "daily.log").write_text("v3 from the program, after the undo")   # its own from here on
    assert (ws / "Reports" / "daily.log").read_text() == "v3 from the program, after the undo"


async def test_an_included_file_changed_again_after_the_turn_is_kept_and_listed(ws):
    (ws / "Reports").mkdir()
    (ws / "Reports" / "daily.log").write_text("v1")

    def run():
        (ws / "Reports" / "weekly.md").write_text("the report")
        (ws / "Reports" / "daily.log").write_text("v2")
    await checkpoints.ensure(2, [ws])
    await _command(2, ws, "python3 report.py -o Reports/weekly.md", during=run)
    await _finish(2)
    (ws / "Reports" / "daily.log").write_text("v3, after the turn ended")
    out = (await checkpoints.restore_files(2))["runs"][0]
    assert out["user_changed"] == ["Reports/daily.log"]
    assert (ws / "Reports" / "daily.log").read_text() == "v3, after the turn ended"


async def test_every_included_rule_is_bound_to_the_commands_own_window(ws):
    """Audit condition 1: the user's own edit in the very folder a command ran in, but outside every command's run,
    stays not tied to the turn; the same edit during the run is included."""
    (ws / "draft.md").write_text("v1")
    await checkpoints.ensure(3, [ws])
    await _command(3, ws, "python3 tool.py", during=lambda: (ws / "during.txt").write_text("made during"))
    _pause()
    (ws / "notes.md").write_text("the user's own edit, between steps")
    _pause()
    await _command(3, ws, "ruff format .")
    _pause()
    (ws / "draft.md").write_text("the user's own edit, after the last step")
    await _finish(3)
    assert _by(3) == {"during.txt": "in_command_folder", "notes.md": "unknown", "draft.md": "unknown"}
    out = (await checkpoints.restore_files(3))["runs"][0]
    assert sorted(out["left"]) == ["draft.md", "notes.md"] and out["trashed"] == ["during.txt"]
    assert (ws / "notes.md").read_text() == "the user's own edit, between steps"


async def test_ruff_format_dot_includes_the_subtree_within_its_window(ws, tmp_path):
    """Audit condition 3, stated plainly: an unknown program given `.` covers the whole subtree within its own run, so a
    periodic program's writes in `sub/` during it are included and go back (their versions to the Trash)."""
    def format_while_the_program_writes():
        (ws / "sub" / "a.txt").write_text("v2 from the program")
        (ws / "sub" / "fresh.log").write_text("new from the program")
    await checkpoints.ensure(4, [ws])
    await _command(4, ws, "ruff format .", during=format_while_the_program_writes)
    await _finish(4)
    assert _by(4) == {"sub/a.txt": "in_named_folder", "sub/fresh.log": "in_named_folder"}
    await checkpoints.restore_files(4)
    assert (ws / "sub" / "a.txt").read_text() == "a" and not (ws / "sub" / "fresh.log").exists()
    assert _trash(tmp_path) == ["Arslan undo a.txt", "Arslan undo fresh.log"]


async def test_a_straggler_next_to_git_stash_never_blocks_the_repository(ws):
    """Audit condition 2: a log another program rewrites in a loop, next to `git stash`. It is untracked, so it is an
    ordinary included path, not part of the repository unit: changed again after the turn, it is skipped and listed,
    and the stashed work still comes back with `.git`."""
    _repo(ws)
    (ws / "notes.md").write_text("uncommitted work")
    (ws / "loop.log").write_text("v1")

    def stash():
        _git(ws, "stash", "-q")
        (ws / "loop.log").write_text("v2")
    await checkpoints.ensure(5, [ws])
    await _command(5, ws, "git stash", during=stash)
    await _finish(5)
    by = _by(5)
    assert by["notes.md"] == "repository" and by["loop.log"] == "in_command_folder"     # says where it changed
    (unit,) = _units(5)
    assert unit["kind"] == "repository" and "notes.md" in unit["paths"] and "loop.log" not in unit["paths"]
    (ws / "loop.log").write_text("v3, the loop goes on after the turn")
    out = (await checkpoints.restore_files(5))["runs"][0]
    assert out["git"] == "restored" and out["kept_whole"] == [] and out["user_changed"] == ["loop.log"]
    assert (ws / "notes.md").read_text() == "uncommitted work"
    assert (ws / "loop.log").read_text() == "v3, the loop goes on after the turn"


async def test_an_index_that_cant_be_read_keeps_the_repository_whole_and_unsorted(ws, monkeypatch):
    """Fail closed: which paths git moved is unknown, so `.git` and every path changed in the git window are one unsorted
    unit, left unless ticked, and taken whole when ticked."""
    _repo(ws)
    (ws / "notes.md").write_text("uncommitted work")
    await checkpoints.ensure(6, [ws])
    monkeypatch.setattr(checkpoints, "_index_paths", lambda git_dir: None)

    def stash():
        _git(ws, "stash", "-q")
        (ws / "scratch.txt").write_text("written during the stash")
    await _command(6, ws, "git stash", during=stash)
    await _finish(6)
    (unit,) = _units(6)
    assert unit["kind"] == "unsorted" and {"notes.md", "scratch.txt"} <= set(unit["paths"])
    assert any(rel.startswith(".git") for rel in unit["paths"])
    assert {_by(6)[rel] for rel in unit["paths"]} == {"unsorted"}
    box = checkpoints.summary(6, 0)
    assert (box["changed"], box["created"]) == (0, 0)
    assert {one["unit_kind"] for one in box["other"]} == {"unsorted"}
    out = (await checkpoints.restore_files(6))["runs"][0]
    assert out["git"] is None and (ws / "notes.md").read_text() == "before" and (ws / "scratch.txt").exists()
    ticked = (await checkpoints.restore_files(6, "turn", [(str(ws), "scratch.txt")]))["runs"][0]
    assert ticked["git"] == "restored" and (ws / "notes.md").read_text() == "uncommitted work"
    assert not (ws / "scratch.txt").exists()


async def test_the_reported_case_the_video_goes_and_a_subfolder_the_turn_only_read_stays(ws, tmp_path):
    """The reported turn: a download named through a variable (`-o "$OUT"`) while another program rewrote three
    existing files in a subfolder the turn never worked in. The video is included (made in the command's folder during
    its run); the three are not tied to the turn and stay as that program left them."""
    for name in ("history.db", "snapshot.json", "sync.log"):
        (ws / "sub" / name).write_text("v1")

    def download_while_something_else_writes():
        (ws / "video.mp4").write_bytes(b"movie")
        for name in ("history.db", "snapshot.json", "sync.log"):
            (ws / "sub" / name).write_text("v2 from another program")
    await checkpoints.ensure(7, [ws])
    await _command(7, ws, 'OUT=video.mp4; curl -L -o "$OUT" https://example.invalid/v',
                   during=download_while_something_else_writes)
    await _finish(7)
    by = _by(7)
    assert checkpoints.group(by["video.mp4"]) == "included"
    assert {by[f"sub/{n}"] for n in ("history.db", "snapshot.json", "sync.log")} == {"unknown"}
    out = (await checkpoints.restore_files(7))["runs"][0]
    assert out["trashed"] == ["video.mp4"] and _trash(tmp_path) == ["Arslan undo video.mp4"]
    assert all((ws / "sub" / n).read_text() == "v2 from another program"
               for n in ("history.db", "snapshot.json", "sync.log"))


async def test_a_plain_download_is_certain(ws):
    await checkpoints.ensure(8, [ws])
    await _command(8, ws, "curl -L -o video.mp4 https://example.invalid/v",
                   during=lambda: (ws / "video.mp4").write_bytes(b"movie"))
    _pause()
    (ws / "sub" / "a.txt").write_text("another program, in a subfolder")
    await _finish(8)
    assert _by(8) == {"video.mp4": "named", "sub/a.txt": "unknown"}


async def test_an_older_clients_counts_are_exactly_what_the_default_undo_puts_back(ws):
    """An older client shows `changed`/`created` and sends no scope: the scope it gets is never wider than its box."""
    (ws / "Reports").mkdir()
    (ws / "Reports" / "history.csv").write_text("v1")

    def run():
        (ws / "Reports" / "weekly.md").write_text("the report")
        (ws / "Reports" / "history.csv").write_text("v2")
        (ws / "sub" / "a.txt").write_text("another program, in a subfolder")
    await checkpoints.ensure(9, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    await _command(9, ws, "python3 report.py -o Reports/weekly.md", during=run)
    await _finish(9)
    box = checkpoints.summary(9, 0)
    out = (await checkpoints.restore_files(9))["runs"][0]
    assert box["changed"] == len(out["restored"]) == 2 and box["created"] == len(out["trashed"]) == 1
    assert out["left"] == ["sub/a.txt"] and box["certain"] == 2 and box["included_count"] == 1


# ── #1094 max review, round 1 ────────────────────────────────────────────────────────────────────────────────────

async def test_a_generator_with_no_folder_argument_goes_back_whole(ws):
    """MUST 1: `ng generate` makes a component in a new folder and edits the module that imports it. The module is in
    the folder the command made a folder in, so both go back."""
    (ws / "src" / "app").mkdir(parents=True)
    (ws / "src" / "app" / "app.module.ts").write_text("import {} from './a';\n")

    def generate():
        (ws / "src" / "app" / "foo").mkdir()
        (ws / "src" / "app" / "foo" / "foo.component.ts").write_text("export class Foo {}\n")
        (ws / "src" / "app" / "app.module.ts").write_text("import {} from './a';\nimport { Foo } from './foo';\n")
    await checkpoints.ensure(40, [ws])
    await _command(40, ws, "npx ng generate component foo", during=generate)
    await _finish(40)
    by = _by(40)
    assert by["src/app/app.module.ts"] == "in_command_folder" and by["src/app/foo/foo.component.ts"] == "made_during"
    await checkpoints.restore_files(40)
    assert (ws / "src" / "app" / "app.module.ts").read_text() == "import {} from './a';\n"
    assert not (ws / "src" / "app" / "foo").exists()


async def test_a_script_that_renames_and_edits_goes_back_whole(ws):
    (ws / "docs").mkdir()
    (ws / "docs" / "draft.md").write_text("draft text, long enough to be a real document")

    def tidy():
        (ws / "docs" / "draft.md").rename(ws / "docs" / "final.md")
        (ws / "docs" / "final.md").write_text("final text, edited after the rename")
    await checkpoints.ensure(41, [ws])
    await _command(41, ws, "python3 tidy.py", during=tidy)
    await _finish(41)
    assert _by(41) == {"docs/draft.md": "in_command_folder", "docs/final.md": "made_during"}
    await checkpoints.restore_files(41)
    assert (ws / "docs" / "draft.md").read_text() == "draft text, long enough to be a real document"
    assert not (ws / "docs" / "final.md").exists()


async def test_a_script_that_runs_git_checkout_takes_the_repository_back(ws):
    """MUST 1: `./update.sh` changes `.git` during its run, so its window is git's: HEAD, the files git moved and the
    new tracked module all go back."""
    _repo(ws)
    first = subprocess.run(["git", "branch", "--show-current"], cwd=ws, capture_output=True, text=True).stdout.strip()
    (ws / "app.py").write_text("import old\n")
    _git(ws, "add", "app.py")
    _git(ws, "commit", "-qm", "app")
    _git(ws, "checkout", "-qb", "next")
    (ws / "app.py").write_text("import new_mod\n")
    (ws / "new_mod.py").write_text("x = 1\n")
    _git(ws, "add", "app.py", "new_mod.py")
    _git(ws, "commit", "-qm", "next")
    _git(ws, "checkout", "-q", first)
    await checkpoints.ensure(42, [ws])
    await _command(42, ws, "./update.sh", during=lambda: _git(ws, "checkout", "-q", "next"))
    await _finish(42)
    by = _by(42)
    assert by["app.py"] == by["new_mod.py"] == "repository"
    out = (await checkpoints.restore_files(42))["runs"][0]
    assert out["git"] == "restored" and (ws / "app.py").read_text() == "import old\n" and not (ws / "new_mod.py").exists()
    head = subprocess.run(["git", "branch", "--show-current"], cwd=ws, capture_output=True, text=True).stdout.strip()
    assert head == first


async def test_a_stopped_rewrite_goes_back_with_what_it_made(ws):
    (ws / "src").mkdir()
    (ws / "src" / "code.py").write_text("print('before')\n")

    def rewrite_then_stop():
        (ws / "src" / "out.bin").write_bytes(b"\0" * 64)
        (ws / "src" / "code.py").write_text("print('half')\n")
    await checkpoints.ensure(43, [ws])
    await _command(43, ws, "python3 rewrite.py", during=rewrite_then_stop)
    await _finish(43)
    assert _by(43)["src/code.py"] == "in_command_folder"
    await checkpoints.restore_files(43)
    assert (ws / "src" / "code.py").read_text() == "print('before')\n" and not (ws / "src" / "out.bin").exists()


async def test_empty_files_never_pair_as_a_move(ws):
    """MUST 2: `rm -rf pkg` while another program empties a log. The empty `__init__.py` and the emptied log share a
    hash but are no move; the package comes back whole even when the log changes again."""
    (ws / "pkg").mkdir()
    (ws / "pkg" / "__init__.py").write_text("")
    (ws / "pkg" / "core.py").write_text("def run():\n    return 'the package works'\n")
    (ws / "app.log").write_text("old lines\n")

    def remove_while_the_log_empties():
        shutil.rmtree(ws / "pkg")
        (ws / "app.log").write_text("")
    await checkpoints.ensure(44, [ws])
    await _command(44, ws, "rm -rf pkg", during=remove_while_the_log_empties)
    await _finish(44)
    assert _units(44) == []
    (ws / "app.log").write_text("the program goes on\n")
    await checkpoints.restore_files(44)
    assert (ws / "pkg" / "__init__.py").exists() and (ws / "pkg" / "core.py").exists()


async def test_an_untracked_file_git_clean_removed_says_where_it_changed(ws):
    _repo(ws)
    (ws / "sub" / "keep.txt").write_text("tracked")
    _git(ws, "add", "sub/keep.txt")
    _git(ws, "commit", "-qm", "keep")
    (ws / "sub" / "scratch.log").write_text("untracked")
    await checkpoints.ensure(45, [ws])
    await _command(45, ws, "git clean -fq", during=lambda: _git(ws, "clean", "-fq"))
    await _finish(45)
    by = _by(45)
    assert by["sub/scratch.log"] == "in_repository_folder" and checkpoints.group(by["sub/scratch.log"]) == "included"
    await checkpoints.restore_files(45)
    assert (ws / "sub" / "scratch.log").read_text() == "untracked"


# ── certain ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_file_the_turn_only_read_listed_or_attached_is_never_overwritten(ws):
    """Read-only steps have no window: an existing file another writer changes between them stays as that writer
    left it."""
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(10, [ws])
    await _command(10, ws, "ls -la")
    await _command(10, ws, "cat history.log")
    _pause()
    (ws / "history.log").write_text("v2 from another program")
    _pause()
    await _command(10, ws, "find . -name '*.log'")
    await _finish(10, attached=[str(ws / "history.log")])       # sent, but it existed: not the turn's
    assert _by(10) == {"history.log": "unknown"}
    out = await checkpoints.restore_files(10)
    assert (ws / "history.log").read_text() == "v2 from another program"
    assert out["runs"][0]["left"] == ["history.log"] and out["runs"][0]["restored"] == []


async def test_a_read_only_listing_has_no_window(ws):
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(11, [ws])
    await _command(11, ws, "ls -la history.log", during=lambda: (ws / "history.log").write_text("v2"))
    await _finish(11)
    assert _by(11) == {"history.log": "unknown"}


async def test_an_output_is_certain_and_what_changed_after_the_command_is_not(ws):
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(12, [ws])
    await _command(12, ws, "sed -n p history.log > out.txt", during=lambda: (ws / "out.txt").write_text("copied"))
    _pause()
    (ws / "history.log").write_text("v2")                        # the other writer, after the command
    await _finish(12)
    assert _by(12) == {"history.log": "unknown", "out.txt": "named"}


async def test_a_rename_names_both_paths_and_is_one_move(ws):
    (ws / "a.txt").write_text("a file long enough to pair as a move")
    await checkpoints.ensure(13, [ws])
    await _command(13, ws, "mv a.txt b.txt", during=lambda: (ws / "a.txt").rename(ws / "b.txt"))
    await _finish(13)
    assert _by(13) == {"a.txt": "named", "b.txt": "named"}
    assert _units(13) == [{"kind": "move", "paths": ["a.txt", "b.txt"]}]


async def test_an_attached_file_the_run_made_is_sent(ws):
    await checkpoints.ensure(14, [ws])
    _pause()
    (ws / "summary.pdf").write_bytes(b"pdf")     # made with no command window (a tool), then sent
    await _finish(14, attached=["summary.pdf"])
    assert _by(14) == {"summary.pdf": "sent"}


async def test_written_by_a_file_tool_is_certain_and_another_runs_write_is_not_this_turns(ws):
    await checkpoints.ensure(15, [ws], written=ws / "notes.md")
    await checkpoints.ensure(16, [ws], written=ws / "sub" / "a.txt")      # another run on the same folder
    (ws / "notes.md").write_text("mine")
    (ws / "sub" / "a.txt").write_text("theirs")
    await _finish(15)
    assert _by(15) == {"notes.md": "wrote", "sub/a.txt": "other_run"}
    await _finish(16)


async def test_a_glob_names_what_it_matched(ws):
    """`mkdir Images && mv *.jpg Images/`: the photos come back and their copies in Images go to the Trash."""
    for name in ("a.jpg", "b.jpg"):
        (ws / name).write_bytes(b"photo " + name.encode())

    def move():
        (ws / "Images").mkdir()
        for name in ("a.jpg", "b.jpg"):
            (ws / name).rename(ws / "Images" / name)
    await checkpoints.ensure(17, [ws])
    await _command(17, ws, "mkdir Images && mv *.jpg Images/", during=move)
    await _finish(17)
    assert _by(17) == {"a.jpg": "named", "b.jpg": "named", "Images/a.jpg": "named", "Images/b.jpg": "named"}
    await checkpoints.restore_files(17)
    assert (ws / "a.jpg").read_bytes() == b"photo a.jpg" and not (ws / "Images").exists()


async def test_a_deletion_is_timed_by_the_command_that_names_it(ws):
    """`rm old.txt` then a later write in the same folder (its ctime moves on); `rm -rf data`; `rm *.log`."""
    (ws / "old.txt").write_text("o")
    (ws / "data").mkdir()
    (ws / "data" / "x.txt").write_text("x")
    (ws / "a.log").write_text("l")
    await checkpoints.ensure(18, [ws])
    await _command(18, ws, "rm old.txt", during=lambda: (ws / "old.txt").unlink())
    await _command(18, ws, "rm -rf data", during=lambda: shutil.rmtree(ws / "data"))
    await _command(18, ws, "rm *.log", during=lambda: (ws / "a.log").unlink())
    _pause()
    (ws / "later.txt").write_text("another program, later, in the same folder")
    await _finish(18)
    by = _by(18)
    assert (by["old.txt"], by["data/x.txt"], by["a.log"], by["later.txt"]) == ("named", "named", "named", "unknown")


async def test_sed_in_place_is_certain(ws):
    await checkpoints.ensure(19, [ws])
    await _command(19, ws, "sed -i '' s/before/after/ notes.md", during=lambda: (ws / "notes.md").write_text("after"))
    await _finish(19)
    assert _by(19) == {"notes.md": "named"}
    await checkpoints.restore_files(19)
    assert (ws / "notes.md").read_text() == "before"


# ── included ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_new_files_during_a_command_are_included_and_before_or_after_it_are_not(ws, tmp_path):
    """Only the process's own time: a file saved before the command started (a card's wait) or after it ended stays not
    tied. One someone else saved during the run is taken: recoverable, since made files go to the Trash."""
    await checkpoints.ensure(20, [ws])
    (ws / "before.pdf").write_bytes(b"saved while the card waited")
    _pause()

    def build():
        (ws / "export").mkdir()
        (ws / "export" / "report.html").write_text("r")
        (ws / "paper.pdf").write_bytes(b"the user's, saved during the run")
    await _command(20, ws, "python3 build.py", during=build)
    _pause()
    (ws / "later.tmp").write_text("someone else's")
    await _finish(20)
    assert _by(20) == {"before.pdf": "unknown", "export/report.html": "made_during", "paper.pdf": "in_command_folder",
                       "later.tmp": "unknown"}
    await checkpoints.restore_files(20)
    assert "Arslan undo paper.pdf" in _trash(tmp_path) and (ws / "later.tmp").exists() and (ws / "before.pdf").exists()


@pytest.mark.parametrize("command, may_write", [
    ("sed -n p history.log", False), ("jq . history.log", False),
    ("cp history.log copy.log", True), ("tar -cf logs.tar history.log", True),
])
async def test_a_file_a_command_only_reads_is_never_certain(ws, command, may_write):
    """Read by a may-write command in its folder during its run: included (the folder rule), never certain. Read by a
    command that only reads: no window, not tied."""
    (ws / "history.log").write_text("v1")

    def run():
        (ws / "history.log").write_text("v2 from another program, during the command")
        for out in ("copy.log", "logs.tar"):
            if out in command:
                (ws / out).write_text("the command's output")
    await checkpoints.ensure(21, [ws])
    await _command(21, ws, command, during=run)
    await _finish(21)
    by = _by(21)
    assert by["history.log"] == ("in_command_folder" if may_write else "unknown")
    assert all(label == "named" for rel, label in by.items() if rel != "history.log")


async def test_a_formatter_over_a_folder_includes_what_changed_there(ws):
    (ws / "src").mkdir()
    for name in ("a.js", "b.js"):
        (ws / "src" / name).write_text("x=1")
    (ws / "sub" / "elsewhere.log").write_text("v1")

    def fmt():
        for name in ("a.js", "b.js"):
            (ws / "src" / name).write_text("x = 1;\n")
        (ws / "sub" / "elsewhere.log").write_text("v2 from another program")
    await checkpoints.ensure(22, [ws])
    await _command(22, ws, "npx prettier --write src/", during=fmt)
    await _finish(22)
    assert _by(22) == {"src/a.js": "in_named_folder", "src/b.js": "in_named_folder", "sub/elsewhere.log": "unknown"}
    await checkpoints.restore_files(22)
    assert (ws / "src" / "a.js").read_text() == "x=1" and (ws / "sub" / "elsewhere.log").read_text() == "v2 from another program"


async def test_an_unknown_programs_file_word_is_named_maybe(ws):
    await checkpoints.ensure(23, [ws])
    (ws / "sub" / "x").mkdir()
    await _command(23, ws, "zip -r sub/x/out.zip Reports", during=lambda: (ws / "sub" / "x" / "out.zip").write_bytes(b"z"))
    await _finish(23)
    assert _by(23) == {"sub/x/out.zip": "named_maybe"}


async def test_an_unzip_is_included(ws):
    import zipfile
    (ws / "lib").mkdir()
    (ws / "lib" / "code.py").write_text("the user's")
    with zipfile.ZipFile(ws / "pkg.zip", "w") as z:
        z.writestr("readme.txt", "r")
        z.writestr("lib/code.py", "c")

    def unzip():
        with zipfile.ZipFile(ws / "pkg.zip") as z:
            z.extractall(ws)
    await checkpoints.ensure(24, [ws])
    await _command(24, ws, "unzip -o pkg.zip", during=unzip)
    await _finish(24)
    assert _by(24) == {"readme.txt": "extracted", "lib/code.py": "extracted"}
    await checkpoints.restore_files(24)
    assert not (ws / "readme.txt").exists() and (ws / "lib" / "code.py").read_text() == "the user's"


async def test_git_reset_hard_goes_back_with_the_work_it_dropped(ws, tmp_path):
    _repo(ws)
    (ws / "notes.md").write_text("uncommitted work")
    (ws / "untracked.log").write_text("v1")
    await checkpoints.ensure(25, [ws])

    def reset():
        _git(ws, "reset", "-q", "--hard")
        (ws / "untracked.log").write_text("v2 from another program")     # git doesn't track it: not in the unit
    await _command(25, ws, "git reset --hard", during=reset)
    await _finish(25)
    by = _by(25)
    assert by["notes.md"] == "repository" and by["untracked.log"] == "in_command_folder"
    assert "untracked.log" not in _units(25)[0]["paths"]
    out = (await checkpoints.restore_files(25))["runs"][0]
    assert (ws / "notes.md").read_text() == "uncommitted work" and out["git"] == "restored"
    assert (ws / "untracked.log").read_text() == "v1" and "Arslan undo untracked.log" in _trash(tmp_path)


async def test_a_repository_changed_since_stays_whole(ws):
    """If the tree can't go back (the user changed a file git moved since), `.git` doesn't go back either."""
    _repo(ws)
    (ws / "notes.md").write_text("uncommitted work")
    await checkpoints.ensure(26, [ws])
    await _command(26, ws, "git stash", during=lambda: _git(ws, "stash", "-q"))
    await _finish(26)
    (ws / "notes.md").write_text("the user's later edit")
    run = (await checkpoints.restore_files(26))["runs"][0]
    assert run["git"] is None and run["kept_whole"][0]["changed_since"] == ["notes.md"]
    assert (ws / "notes.md").read_text() == "the user's later edit"


# ── units ────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_loop_of_moves_goes_back_as_moves(ws):
    """A loop: each move pairs by hash (the new path holds the gone path's saved content)."""
    for name in ("one.txt", "two.txt"):
        (ws / name).write_text(f"content of {name}, long enough to pair as a move")

    def loop():
        (ws / "done").mkdir()
        for name in ("one.txt", "two.txt"):
            (ws / name).rename(ws / "done" / name)
    await checkpoints.ensure(27, [ws])
    await _command(27, ws, 'for f in *.txt; do mv "$f" done/; done', during=loop)
    await _finish(27)
    assert {checkpoints.group(label) for label in _by(27).values()} <= {"certain", "included"}
    assert sorted(u["paths"] for u in _units(27)) == [["done/one.txt", "one.txt"], ["done/two.txt", "two.txt"]]
    await checkpoints.restore_files(27)
    assert (ws / "one.txt").read_text() == "content of one.txt, long enough to pair as a move" and not (ws / "done").exists()


def test_identical_files_pair_one_each_and_tiny_ones_never():
    finished = {"a.jpg": {"saved": "s", "now": None}, "b.jpg": {"saved": "s", "now": None},
                "Images/a.jpg": {"saved": None, "now": {"sha256": "s", "size": 4096}},
                "Images/b.jpg": {"saved": None, "now": {"sha256": "s", "size": 4096}}}
    pairs = checkpoints._moves(finished)
    assert len(pairs) == 2 and len({t for t, _ in pairs}) == 2 and len({g for _, g in pairs}) == 2
    for state in finished.values():
        if state["now"]:
            state["now"]["size"] = checkpoints.MOVE_MIN_BYTES - 1
    assert checkpoints._moves(finished) == []


async def test_a_move_onto_an_existing_file_brings_both_back(ws, tmp_path):
    (ws / "Images").mkdir()
    (ws / "Images" / "a.jpg").write_bytes(b"the user's older photo, as many bytes as a photo")
    (ws / "a.jpg").write_bytes(b"the new photo, also as many bytes as a photo")
    await checkpoints.ensure(28, [ws])
    await _command(28, ws, 'for f in *.jpg; do mv -f "$f" Images/; done',
                   during=lambda: (ws / "a.jpg").replace(ws / "Images" / "a.jpg"))
    await _finish(28)
    assert _units(28) == [{"kind": "move", "paths": ["Images/a.jpg", "a.jpg"]}]
    await checkpoints.restore_files(28)
    assert (ws / "Images" / "a.jpg").read_bytes() == b"the user's older photo, as many bytes as a photo"
    assert (ws / "a.jpg").read_bytes() == b"the new photo, also as many bytes as a photo"


async def test_a_move_not_tied_to_the_turn_is_one_tick_and_goes_back_whole(ws):
    """Another program renamed a file while no command ran: listed once as a unit; ticking either path takes both."""
    (ws / "draft.txt").write_text("a draft long enough to pair as a move")
    await checkpoints.ensure(29, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "draft.txt").rename(ws / "final.txt")
    await _finish(29)
    other = checkpoints.summary(29, 0)["other"]
    assert {(o["path"], o["unit_kind"]) for o in other} == {("draft.txt", "move"), ("final.txt", "move")}
    assert len({o["unit"] for o in other}) == 1
    first = await checkpoints.restore_files(29)
    assert (ws / "final.txt").exists() and not (ws / "draft.txt").exists() and "draft.txt" in first["runs"][0]["left"]
    await checkpoints.restore_files(29, "turn", [(str(ws), "final.txt")])
    assert (ws / "draft.txt").read_text() == "a draft long enough to pair as a move" and not (ws / "final.txt").exists()


async def test_a_saved_copy_not_as_hashed_keeps_the_unit_whole(ws):
    """Both sides are checked before any member is touched: a saved copy that no longer has its hash stops the move."""
    (ws / "a.txt").write_text("a file long enough to pair as a move")
    await checkpoints.ensure(30, [ws])
    await _command(30, ws, "mv a.txt b.txt", during=lambda: (ws / "a.txt").rename(ws / "b.txt"))
    await _finish(30)
    clone = checkpoints._run_dir(30) / checkpoints.manifest(30)["roots"][0]["clone"]
    (clone / "a.txt").write_text("not what was saved")
    run = (await checkpoints.restore_files(30))["runs"][0]
    assert run["kept_whole"] == [{"paths": ["a.txt", "b.txt"], "changed_since": [], "copy_changed": ["a.txt"]}]
    assert (ws / "b.txt").read_text() == "a file long enough to pair as a move" and not (ws / "a.txt").exists()


async def test_a_folder_that_cant_be_labelled_is_one_unsorted_unit(ws, monkeypatch):
    await checkpoints.ensure(31, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "new.txt").write_text("new")

    def boom(*args):
        raise OSError("a stat failed")
    monkeypatch.setattr(checkpoints, "_labels", boom)
    await _finish(31)
    assert _by(31) == {"new.txt": "unsorted", "notes.md": "unsorted"}
    assert _units(31) == [{"kind": "unsorted", "paths": ["new.txt", "notes.md"]}]
    out = (await checkpoints.restore_files(31))["runs"][0]
    assert sorted(out["left"]) == ["new.txt", "notes.md"] and (ws / "notes.md").read_text() == "mine"


def test_units_join_and_an_unsorted_one_goes_only_when_picked():
    """A move inside a repository whose index couldn't be read is one unsorted unit, even with a half the turn wrote:
    it stays whole, left unless picked, then taken whole."""
    units = checkpoints._joined([{"kind": "move", "paths": ["a.txt", "b.txt"]},
                                 {"kind": "unsorted", "paths": [".git/index", "b.txt"]}])
    assert units == [{"kind": "unsorted", "paths": [".git/index", "a.txt", "b.txt"]}]
    entry = {"path": "/w", "finished": {rel: {} for rel in (".git/index", "a.txt", "b.txt", "c.txt")}, "units": units,
             "by": {"a.txt": "wrote", "b.txt": "unsorted", ".git/index": "unsorted", "c.txt": "named"}}
    data = {"roots": [entry]}
    assert checkpoints._selected(data, entry, "turn", []) == {"c.txt"}
    assert checkpoints._selected(data, entry, "turn", [("/w", "b.txt")]) == {".git/index", "a.txt", "b.txt", "c.txt"}


# ── git's index, read with no git process ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("version", [2, 3, 4])
def test_the_index_reader_lists_what_git_tracks(ws, version):
    _repo(ws)
    for rel in ("sub/a.txt", "sub/deep/b.txt", "sub/deep/c.txt", "z.txt", "名前.txt"):
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(rel)
    _git(ws, "add", "sub", "z.txt", "名前.txt")
    if version == 3:
        (ws / "later.txt").write_text("l")
        _git(ws, "add", "-N", "later.txt")              # intent-to-add sets the extended flags: version 3
    _git(ws, "update-index", "--index-version", str(version))
    listed = subprocess.run(["git", "-c", "core.quotePath=false", "ls-files", "-z"], cwd=ws, check=True,
                            capture_output=True).stdout.decode().split("\0")
    assert checkpoints._index_paths(ws / ".git") == {p for p in listed if p}


def test_the_index_reader_reads_a_sha256_repository(ws):
    """MUST 3: 32-byte object ids, told from the trailing checksum."""
    sha = ws / "sha"
    sha.mkdir()
    subprocess.run(["git", "init", "-q", "--object-format=sha256"], cwd=sha, check=True)
    for rel in ("a.txt", "deep/b.txt"):
        (sha / rel).parent.mkdir(parents=True, exist_ok=True)
        (sha / rel).write_text(rel)
    _git(sha, "add", ".")
    assert checkpoints._index_paths(sha / ".git") == {"a.txt", "deep/b.txt"}
    data = bytearray((sha / ".git" / "index").read_bytes())
    data[-1] ^= 0xFF                                         # the checksum no longer holds
    (sha / ".git" / "index").write_bytes(bytes(data))
    assert checkpoints._index_paths(sha / ".git") is None


def test_the_index_reader_fails_closed(ws, tmp_path):
    assert checkpoints._index_paths(tmp_path / "no-repo") is None
    _repo(ws)
    (ws / ".git" / "index").write_bytes(b"DIRC" + b"\0\0\0\x09" + b"\0" * 16)     # an unknown version
    assert checkpoints._index_paths(ws / ".git") is None
    (ws / ".git" / "index").write_bytes(b"DIRC\0\0\0\x02\0\0\0\x05")             # cut short
    assert checkpoints._index_paths(ws / ".git") is None


def test_reading_the_index_runs_nothing_the_repository_names(ws, tmp_path):
    """#1094 max review 2: a repository's `core.fsmonitor` (or hook) is a program the turn can plant. The index is read
    as a file, so nothing runs."""
    import stat as _stat
    _repo(ws)
    ran = tmp_path / "fsmonitor-ran"
    monitor = ws / "monitor.sh"
    monitor.write_text(f"#!/bin/sh\ntouch '{ran}'\nexit 1\n")
    monitor.chmod(monitor.stat().st_mode | _stat.S_IXUSR)
    _git(ws, "config", "core.fsmonitor", str(monitor))
    assert checkpoints._index_paths(ws / ".git") == {"notes.md"}
    assert not ran.exists()


# ── the box, the list, the old ways ──────────────────────────────────────────────────────────────────────────────

async def test_picked_paths_and_everything(ws):
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(32, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "history.log").write_text("v2")
    (ws / "other.txt").write_text("new")
    await _finish(32)
    box = checkpoints.summary(32, 0)
    assert (box["changed"], box["created"], box["certain"], box["included"], box["other_count"]) == (1, 0, 1, [], 2)
    assert {(one["path"], one["by"]) for one in box["other"]} == {("history.log", "unknown"), ("other.txt", "unknown")}
    out = await checkpoints.restore_files(32, "turn", [(str(ws), "history.log"), (str(ws), "not-listed.txt")])
    assert (ws / "notes.md").read_text() == "before" and (ws / "history.log").read_text() == "v1"
    assert (ws / "other.txt").exists() and out["runs"][0]["left"] == ["other.txt"]


async def test_the_list_is_in_group_order(ws):
    (ws / "Reports").mkdir()
    (ws / "Reports" / "daily.log").write_text("v1")

    def run():
        (ws / "Reports" / "weekly.md").write_text("the report")
        (ws / "Reports" / "daily.log").write_text("v2")
    await checkpoints.ensure(33, [ws])
    await _command(33, ws, "python3 report.py -o Reports/weekly.md", during=run)
    _pause()
    (ws / "sub" / "a.txt").write_text("the user's")
    await _finish(33)
    paths = checkpoints.changes(33, 0)["paths"]
    assert [(p["path"], p["group"]) for p in paths] == [
        ("Reports/weekly.md", "certain"), ("Reports/daily.log", "included"), ("sub/a.txt", "unrelated")]


async def test_everything_is_the_old_undo(ws):
    await checkpoints.ensure(34, [ws])
    (ws / "notes.md").write_text("someone's")
    (ws / "new.txt").write_text("someone's")
    await _finish(34)
    assert _by(34) == {"new.txt": "unknown", "notes.md": "unknown"}
    await checkpoints.restore_files(34, "all")
    assert (ws / "notes.md").read_text() == "before" and not (ws / "new.txt").exists()


async def test_a_run_recorded_before_v0166_keeps_its_list_and_its_undo(ws):
    await checkpoints.ensure(35, [ws])
    (ws / "notes.md").write_text("after")
    await _finish(35)
    data = checkpoints.manifest(35)
    for entry in data["roots"]:
        entry.pop("by")                                      # as v0.1.65 wrote it
    checkpoints._save(35, data)
    found = checkpoints.changes(35, 0)
    assert found["legacy"] is True and found["paths"] == [{"folder": str(ws), "path": "notes.md", "kind": "edited"}]
    assert checkpoints.summary(35, 0)["changed"] == 1
    await checkpoints.restore_files(35)
    assert (ws / "notes.md").read_text() == "before"


async def test_undo_never_destroys_the_version_it_replaces(ws, tmp_path):
    await checkpoints.ensure(36, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    (ws / "notes.md").write_text("another writer's, later")
    await _finish(36)
    out = await checkpoints.restore_files(36)
    assert (ws / "notes.md").read_text() == "before" and out["runs"][0]["replaced"] == ["notes.md"]
    assert (tmp_path / "home" / ".Trash" / "Arslan undo notes.md").read_text() == "another writer's, later"


async def test_a_trash_move_that_fails_never_lets_the_replace_go_on(ws, monkeypatch):
    await checkpoints.ensure(37, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(37)

    def no_trash(root, rel):
        raise OSError("the Trash said no")
    monkeypatch.setattr(checkpoints, "_trash_inside", no_trash)
    out = await checkpoints.restore_files(37)
    assert out["runs"][0]["failed"] == ["notes.md"] and (ws / "notes.md").read_text() == "the turn's"


async def test_a_folder_swapped_under_the_undo_stops_it(ws, monkeypatch):
    await checkpoints.ensure(38, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(38)
    monkeypatch.setattr(checkpoints, "_same_folder", lambda path, opened: False)
    out = await checkpoints.restore_files(38)
    assert out["runs"][0]["failed"] == ["notes.md"] and (ws / "notes.md").read_text() == "the turn's"


async def test_a_long_name_still_goes_to_the_trash(ws, tmp_path):
    name = "n" * 240 + ".txt"                                      # 244 bytes: with the prefix, over 255
    await checkpoints.ensure(39, [ws], written=ws / name)
    (ws / name).write_text("made by the turn")
    await _finish(39)
    out = await checkpoints.restore_files(39)
    assert out["runs"][0]["trashed"] == [name] and out["runs"][0]["failed"] == []
    (kept,) = _trash(tmp_path)
    assert len(kept.encode()) <= 255 and kept.startswith("Arslan undo nnn")


# ── the reads table ──────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command, may_write", [
    ("ls -la", False), ("cat a.txt", False), ("find . -name x", False), ("grep -r foo .", False),
    ("git status", False), ("sed -n p history.log", False), ("jq . data.json", False),
    ("sort a.txt", False), ("diff a b", False), ("shasum a.txt", False), ("open report.pdf", False),
    ("tar -tf a.tar", False), ("find . -name x -delete", True), ("find . -exec rm {} ;", True), ("cat a > b", True),
    ("sed -i '' s/a/b/ notes.md", True), ("sort -o out.txt a.txt", True), ("tar -cf a.tar src", True),
    ("cp a.txt b.txt", True), ("curl -o v.mp4 https://example.invalid", True), ("python3 tool.py", True),
    ("echo 'unclosed", True),
    ("awk '{print NR}' a.txt", True),        # the policy doesn't read awk programs (system(), print >): may write
])
def test_what_reads_as_only_reading(command, may_write):
    assert checkpoints._read_command(command)["may_write"] is may_write


@pytest.mark.parametrize("command, outputs", [
    ("sort -o out.txt in.txt", ["out.txt"]), ("tar -cf a.tar src", ["a.tar"]), ("cp src.txt dst.txt", ["dst.txt"]),
    ("rsync -a src/ dst/", ["dst/"]), ("sed -n p history.log > out.txt", ["out.txt"]),
    ("xxd -r dump.hex out.bin", ["out.bin"]),
])
def test_readers_name_only_what_they_write(command, outputs):
    read = checkpoints._read_command(command)
    assert read["outputs"] == outputs and read["maybe"] == []


@pytest.mark.parametrize("command, key, words", [
    ("unzip -o pkg.zip", "extract_dirs", ["."]), ("unzip pkg.zip -d out", "extract_dirs", ["out"]),
    ("tar -xf a.tar -C out", "extract_dirs", ["out"]), ("7z x a.7z -oout", "extract_dirs", ["out"]),
    ("ditto -x -k a.zip out", "extract_dirs", ["out"]), ("ruff format .", "maybe", ["format", "."]),
    ("git stash", "git_tree", True), ("git commit -m x", "git_tree", False),
])
def test_where_commands_work(command, key, words):
    assert checkpoints._read_command(command)[key] == words
