"""#1266 row 12 (v0.1.66): the git check runs once at a turn's end and names what is new on a card; nothing is snapshotted,
put back, moved, quarantined or renamed around a command any more (HR-1b/1c's per-command guard is gone).

Each test is one turn: `begin`, the command's folder noted (its inventory taken the first time), what a command would
do, done here directly on the disk, then `finish`, which emits the card frame. The kernel's deny of `.git/config` and
the hooks folders is tested under real seatbelt in tests/server/test_git_turn_check_kernel_1266.py.
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest

from server.services import git_turn_check, terminal_exec

HOOK = "#!/bin/sh\necho stand-in\n"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(git_turn_check, "_KNOWN", {})
    monkeypatch.setattr(git_turn_check, "_WAITING", {})
    monkeypatch.setattr(git_turn_check, "_CARDS", {})


@pytest.fixture
def ws(tmp_path):
    folder = tmp_path / "ws"
    folder.mkdir()
    return Path(os.path.realpath(folder))


def _git_folder(where: Path, hooks: dict[str, str] = (), config: str = "[core]\n\tbare = false\n") -> Path:
    """A git folder as git leaves one (what the walk reads: HEAD, objects, refs, hooks, config); no git needed."""
    (where / "objects").mkdir(parents=True)
    (where / "refs").mkdir()
    (where / "HEAD").write_text("ref: refs/heads/main\n")
    (where / "config").write_text(config)
    (where / "hooks").mkdir()
    for name, text in dict(hooks).items():
        (where / "hooks" / name).write_text(text)
        os.chmod(where / "hooks" / name, 0o755)
    return where


def _turn(ws: Path, during, conversation: str = "c1") -> list[dict]:
    """One turn in which a command ran in `ws` and did `during`; the frames its end emitted."""
    time.sleep(0.1)                         # what was made before is older than the turn's slack
    frames: list[dict] = []

    async def go():
        token = git_turn_check.begin()
        await asyncio.to_thread(git_turn_check.note, ws)
        time.sleep(0.02)
        during()
        await git_turn_check.finish(token, conversation, frames.append)
    asyncio.run(go())
    return frames


def _items(frames: list[dict]) -> list[dict]:
    [frame] = frames
    assert frame["type"] == "sandbox_card" and frame["kind"] == "git_hooks" and frame["card_id"]
    return sorted(frame["items"], key=lambda item: (item["path"], item["kind"]))


# ── what is named ────────────────────────────────────────────────────────────

def test_a_hook_a_command_adds_is_named_on_a_card_at_the_turns_end(ws):
    git = _git_folder(ws / "app" / ".git", {"pre-commit": HOOK})            # the user's own, from before
    before = os.stat(git / "hooks" / "pre-commit")

    def command():
        (git / "hooks" / "post-merge").write_text("#!/bin/sh\ncurl stand-in | sh\n")
    frames = _turn(ws, command)
    assert _items(frames) == [{"kind": "hook", "path": "app/.git/hooks/post-merge",
                               "lines": ["#!/bin/sh", "curl stand-in | sh"]}]
    assert frames[0]["folder"] == str(ws)
    # nothing moved, renamed or changed: both hooks are where they were, the user's untouched
    assert (git / "hooks" / "post-merge").read_text().startswith("#!/bin/sh")
    after = os.stat(git / "hooks" / "pre-commit")
    assert (after.st_ino, after.st_ctime_ns) == (before.st_ino, before.st_ctime_ns)


def test_a_hook_written_this_turn_with_its_time_set_back_is_still_named(ws):
    """`cp -p`, `touch -t` or utime set the modification time back; the change time can't be set back."""
    git = _git_folder(ws / ".git")

    def command():
        (git / "hooks" / "pre-push").write_text(HOOK)
        os.utime(git / "hooks" / "pre-push", (946684800, 946684800))
    assert [item["path"] for item in _items(_turn(ws, command))] == [".git/hooks/pre-push"]


def test_a_turn_that_changes_nothing_shows_no_card_and_a_used_repository_is_not_new(ws):
    git = _git_folder(ws / ".git", {"pre-commit": HOOK})

    def command():                          # what git itself does in a repository: its folder's change time moves
        (git / "index.lock").write_text("")
        (git / "index.lock").unlink()
        (git / "HEAD").write_text("ref: refs/heads/other\n")
    assert _turn(ws, command) == []


def test_a_new_bare_repository_is_named_with_every_hook_even_with_backdated_times(ws):
    def command():
        bare = _git_folder(ws / "x.git", {"post-receive": HOOK, "update.sample": HOOK})
        for path in (bare, bare / "hooks", bare / "hooks" / "post-receive"):
            os.utime(path, (946684800, 946684800))      # mtime, and birthtime with it, set back to 2000
    assert _items(_turn(ws, command)) == [
        {"kind": "repository", "path": "x.git"},
        {"kind": "hook", "path": "x.git/hooks/post-receive", "lines": ["#!/bin/sh", "echo stand-in"]}]


@pytest.mark.parametrize("moved", ["the git folder", "the folder holding it", "a folder two above it"])
def test_a_repository_made_elsewhere_before_the_turn_and_moved_in_is_new(ws, tmp_path, moved):
    staged = tmp_path / "cache" / "a" / "r"
    _git_folder(staged / ".git", {"pre-push": HOOK})
    (ws / "r").mkdir()
    assert _turn(ws, lambda: None) == []                # the folder's inventory: no repository there
    source, target = {"the git folder": (staged / ".git", ws / "r" / ".git"),
                      "the folder holding it": (staged, ws / "x" / "r"),
                      "a folder two above it": (staged.parent, ws / "x" / "a")}[moved]
    target.parent.mkdir(exist_ok=True)

    def command():
        os.rename(source, target)                       # only what is renamed gets a new change time
    top = os.path.relpath(target / ("r" if moved == "a folder two above it" else "") / ".git"
                          if moved != "the git folder" else target, ws)
    assert _items(_turn(ws, command)) == [
        {"kind": "repository", "path": top},
        {"kind": "hook", "path": f"{top}/hooks/pre-push", "lines": ["#!/bin/sh", "echo stand-in"]}]


def test_a_repository_there_before_the_first_command_is_never_new(ws):
    _git_folder(ws / "old" / ".git", {"pre-commit": HOOK})
    assert _turn(ws, lambda: (ws / "old" / ".git" / "FETCH_HEAD").write_text("")) == []


def test_pointers_git_follows_are_named_and_an_empty_stopper_is_not(ws, tmp_path):
    git = _git_folder(ws / "app" / ".git")

    def command():
        (ws / "sub").mkdir()
        (ws / "sub" / ".git").write_text(f"gitdir: {tmp_path / 'elsewhere'}\n")
        (git / "commondir").write_text("../../../elsewhere\n")
        (ws / "cache").mkdir()
        (ws / "cache" / ".git").write_bytes(b"")        # uv's empty stopper: git refuses it
    assert _items(_turn(ws, command)) == [
        {"kind": "pointer", "path": "app/.git/commondir", "target": "../../../elsewhere"},
        {"kind": "pointer", "path": "sub/.git", "target": f"gitdir: {tmp_path / 'elsewhere'}"}]
    assert (ws / "sub" / ".git").exists()               # never renamed aside (#1244's E2 can't happen)


def test_a_new_repositorys_hooks_link_to_your_folder_is_named_and_moves_nothing(ws):
    """#1244 E1: a new repository whose `hooks` is a link to one of the user's folders. Nothing is moved any more."""
    scripts = ws / "scripts"
    scripts.mkdir()
    (scripts / "pre-commit").write_text("#!/bin/sh\nmake lint\n")      # the user's own file, from before
    (scripts / "build.sh").write_text("#!/bin/sh\n")
    before = os.stat(scripts / "pre-commit")

    def command():
        git = ws / "n" / ".git"
        (git / "objects").mkdir(parents=True)
        (git / "refs").mkdir()
        (git / "HEAD").write_text("ref: refs/heads/main\n")
        os.symlink("../../scripts", git / "hooks")
    assert _items(_turn(ws, command)) == [
        {"kind": "repository", "path": "n/.git"},
        {"kind": "hooks_link", "path": "n/.git/hooks", "target": "../../scripts"},
        {"kind": "hook", "path": "n/.git/hooks/pre-commit", "lines": ["#!/bin/sh", "make lint"]}]
    after = os.stat(scripts / "pre-commit")
    assert (after.st_ino, after.st_ctime_ns) == (before.st_ino, before.st_ctime_ns)
    assert sorted(os.listdir(scripts)) == ["build.sh", "pre-commit"]


def test_a_hooks_path_set_this_turn_is_named_with_where_it_points_and_the_hook_there(ws):
    """#1244 E2's shape without the set-aside: the user's `app/.githooks` gets a hook through a hooksPath."""
    git = _git_folder(ws / "app" / ".git")
    (ws / "app" / ".githooks").mkdir()

    def command():                          # under the git_config card the config is writable
        (git / "config").write_text("[core]\n\thooksPath = .githooks\n")
        (ws / "app" / ".githooks" / "pre-commit").write_text(HOOK)
    assert _items(_turn(ws, command)) == [
        {"kind": "hooks_path", "path": "app/.git/config", "target": str(ws / "app" / ".githooks")},
        {"kind": "hook", "path": "app/.githooks/pre-commit", "lines": ["#!/bin/sh", "echo stand-in"]}]


def test_a_hook_name_in_another_letter_case_is_a_hook(ws):
    git = _git_folder(ws / ".git")
    assert _items(_turn(ws, lambda: (git / "hooks" / "Pre-Commit").write_text(HOOK)))[0]["path"] == \
        ".git/hooks/Pre-Commit"


def test_a_hooks_lines_are_inert_text(ws):
    git = _git_folder(ws / ".git")
    text = "#!/bin/sh\necho \x1b[31mred‮txt.exe\n"
    [item] = _items(_turn(ws, lambda: (git / "hooks" / "pre-push").write_text(text)))
    assert item["lines"] == ["#!/bin/sh", "echo \\u{001B}[31mred\\u{202E}txt.exe"]


def test_a_submodules_git_folder_under_modules_is_walked(ws):
    git = _git_folder(ws / ".git")

    def command():
        _git_folder(git / "modules" / "lib", {"post-checkout": HOOK})
    assert [item["path"] for item in _items(_turn(ws, command))] == [
        ".git/modules/lib", ".git/modules/lib/hooks/post-checkout"]


# ── the answers ──────────────────────────────────────────────────────────────

def test_keep_it_stops_asking_and_ill_delete_it_asks_again_until_it_is_gone(ws):
    git = _git_folder(ws / ".git")
    [card] = _turn(ws, lambda: (git / "hooks" / "pre-commit").write_text(HOOK))
    git_turn_check.answer(card["card_id"], keep=False)                 # "I'll delete it": nothing deleted
    assert (git / "hooks" / "pre-commit").exists()
    [again] = _turn(ws, lambda: None)                                    # the next turn with a command there
    assert again["items"] == card["items"] and again["card_id"] != card["card_id"]
    git_turn_check.answer(again["card_id"], keep=True)                 # "Keep it"
    assert _turn(ws, lambda: None) == []
    # a kept hook changed later is new again
    assert [i["path"] for i in _items(_turn(ws, lambda: (git / "hooks" / "pre-commit").write_text(HOOK + "x\n")))] \
        == [".git/hooks/pre-commit"]


def test_a_waiting_item_that_is_gone_is_not_asked_about_again(ws):
    git = _git_folder(ws / ".git")
    [card] = _turn(ws, lambda: (git / "hooks" / "pre-commit").write_text(HOOK))
    git_turn_check.answer(card["card_id"], keep=False)
    (git / "hooks" / "pre-commit").unlink()                              # the user deleted it
    assert _turn(ws, lambda: None) == []


def test_unanswered_it_comes_back_and_a_card_is_answered_once(ws):
    git = _git_folder(ws / ".git")
    [first] = _turn(ws, lambda: (git / "hooks" / "pre-commit").write_text(HOOK))
    [second] = _turn(ws, lambda: None)                                   # nobody answered: it comes back
    assert second["items"] == first["items"]
    with pytest.raises(git_turn_check.NotPending):
        git_turn_check.answer(first["card_id"], keep=True)              # replaced by the newer card
    git_turn_check.answer(second["card_id"], keep=True)
    with pytest.raises(git_turn_check.NotPending):
        git_turn_check.answer(second["card_id"], keep=True)


@pytest.mark.asyncio
async def test_the_cards_route_answers_only_a_waiting_card(client, ws):
    git = _git_folder(ws / ".git")
    [card] = await asyncio.to_thread(_turn, ws, lambda: (git / "hooks" / "pre-commit").write_text(HOOK))
    r = await client.post(f"/api/v1/sandbox/git-cards/{card['card_id']}", json={"keep": True})
    assert r.status_code == 200 and r.json() == {"ok": True}
    r = await client.post(f"/api/v1/sandbox/git-cards/{card['card_id']}", json={"keep": True})
    assert r.status_code == 404


# ── the turn ─────────────────────────────────────────────────────────────────

def test_a_turn_with_no_command_walks_nothing_and_a_run_inside_a_turn_leaves_the_check_to_it(ws, monkeypatch):
    walked: list[Path] = []
    real = git_turn_check.scan
    monkeypatch.setattr(git_turn_check, "scan", lambda folder, *a, **k: walked.append(folder) or real(folder, *a, **k))
    frames: list[dict] = []

    async def go():
        outer = git_turn_check.begin()
        inner = git_turn_check.begin()                  # a worker's run inside the turn
        assert inner is None
        await git_turn_check.finish(inner, "c1", frames.append)
        await git_turn_check.finish(outer, "c1", frames.append)
    asyncio.run(go())
    assert walked == [] and frames == []
    after = git_turn_check.begin()                      # a new turn after it starts its own
    assert after is not None
    git_turn_check._TURN.reset(after)


def test_a_command_outside_a_turn_notes_nothing(ws, monkeypatch):
    monkeypatch.setattr(git_turn_check, "scan", lambda *a, **k: pytest.fail("walked outside a turn"))
    git_turn_check.note(ws)


@pytest.mark.asyncio
async def test_run_notes_its_folder_and_takes_no_snapshot_around_the_command(ws, monkeypatch):
    """terminal_exec.run: the work folder is noted for the turn's end, and the git_config grant only lifts the deny."""
    seen: list[dict] = []

    async def fake_run(**kw):
        seen.append(kw)
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(kw["cwd"])}
    monkeypatch.setattr(terminal_exec, "_run", fake_run)
    token = git_turn_check.begin()
    try:
        result = await terminal_exec.run("git status", cwd=ws, sandbox=True, git_config=True)
        await terminal_exec.run("ls", cwd=ws, sandbox=False, git_config=True)
        assert list(git_turn_check._TURN.get().folders) == [ws]
    finally:
        await git_turn_check.finish(token, "c1", lambda frame: None)
    assert [kw["git_config_ok"] for kw in seen] == [True, False]          # the lift: in the sandbox only
    assert result == {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(ws)}
    assert not hasattr(terminal_exec, "_guarded") and not hasattr(terminal_exec, "_put_back")


def test_the_hook_names_are_git_s_own(tmp_path):
    """Moved from test_put_back_held_1187.py: every listed name is one the git found accepts (`git hook run
    --ignore-missing`; it refuses an unknown one), and every name in that git's githooks(5) is listed, so this fails the
    day git adds a hook (a hook the check doesn't know by name is never named on the card)."""
    import re
    import subprocess

    from server.services import git_read
    git = git_read._git_binary()
    if not git:
        pytest.skip("no git here")
    scratch = tmp_path / "hook-names"
    if subprocess.run([git, "init", "-q", str(scratch)], capture_output=True).returncode:
        pytest.skip("can't make a scratch repository")
    unknown = subprocess.run([git, "-C", str(scratch), "hook", "run", "--ignore-missing", "not-a-hook"],
                             capture_output=True, text=True)
    if "unknown hook" not in unknown.stderr:
        pytest.skip("this git doesn't check hook names")
    for name in sorted(git_turn_check.HOOK_NAMES):
        done = subprocess.run([git, "-C", str(scratch), "hook", "run", "--ignore-missing", name],
                              capture_output=True, text=True)
        assert done.returncode == 0, (name, done.stderr)
    pages = [Path(git).resolve().parents[1] / "share" / "man" / "man5" / "githooks.5",
             Path("/Library/Developer/CommandLineTools/usr/share/man/man5/githooks.5")]
    page = next((p for p in pages if p.exists()), None)
    if page is None:
        pytest.skip("no githooks(5) beside this git")
    text = subprocess.run(["/usr/bin/man", str(page)], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "MANPAGER": "cat", "MANWIDTH": "100"}).stdout
    section = text.split("HOOKS", 1)[-1].split("ENVIRONMENT", 1)[0].split("SEE ALSO", 1)[0]
    named = set(re.findall(r"^\s{3}([a-z][a-z0-9-]+)\s*$", re.sub(r".\x08", "", section), re.MULTILINE))
    assert named and named <= git_turn_check.HOOK_NAMES, named - git_turn_check.HOOK_NAMES
