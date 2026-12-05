"""SMART-8 delete cards (docs/plans/0164/SMART-feels-smart.md, "Delete cards"): allowing a delete outside the
working folder moves its targets to the Trash, when the delete reads with certainty and runs outside the sandbox.

A delete that can't be read runs as it always has, and its card says it is permanent; one the sandbox holds keeps
the sandbox's limits. Arslan never deletes from the Trash or empties it.
"""
import os
import re
import time
from pathlib import Path

import pytest

from server.orchestrator import tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import command_sandbox, delete_to_trash as dt, task_service, terminal_exec, terminal_policy as tp
from server.orchestrator import command_gate


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def _folder(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "notes.txt").write_text("keep me")
    return path


# ── what reads with certainty ────────────────────────────────────────────────

@pytest.mark.parametrize("command,targets", [
    ("rm -r /tmp/x", ("/tmp/x",)), ("rm -rf ~/old", ("~/old",)), ("rm a '/b c'", ("a", "/b c")),
    ("rm -- -odd", ("-odd",)), ("/bin/rm -Rv x", ("x",)), ("trash ~/x", ("~/x",)), ("/usr/bin/trash a b", ("a", "b")),
    ("rmdir /tmp/empty", ("/tmp/empty",)), ("unlink /tmp/f", ("/tmp/f",)), ("rm -d /tmp/e", ("/tmp/e",)),
])
def test_a_plain_delete_reads_with_certainty(command, targets):
    assert dt.plan(command).targets == targets


@pytest.mark.parametrize("command", [
    "rm -rf ~/x/*", "rm -rf ~/x/[ab]", 'rm -rf "$DIR"', "rm $(cat list)", "rm `cat list`", "ls | xargs rm",
    "rm a; echo done", "rm a && ls", "rm a > log", "find ~/x -delete", "rm -i ~/x", "rm -P ~/x", "rmdir -p a/b",
    "unlink a b", "rm ~bob/x", "rm ~/x/", "rm ..", "rm ~/x/.", "rm", "rm -rf", "sudo rm x", "command rm x",
    "rm 'a\nb'", "rm a\\ b", "srm ~/x", "trash -s ~/x", "rm {a,b}", "rm 'unclosed", "rm --recursive x",
    "rm -rf '~/Library'", 'rm -rf "~/Library"', 'rm -rf ~"/Library"', "rm '~'",     # a ~ the shell would not expand
])
def test_anything_else_does_not(command):
    assert dt.plan(command) is None


# ── the move itself ──────────────────────────────────────────────────────────

def test_allow_moves_the_targets_to_the_trash_and_the_originals_are_gone(home, tmp_path):
    old = _folder(tmp_path / "outside" / "old")
    (tmp_path / "outside" / "a.log").write_text("x")
    out = dt.move(f"rm -r {old} {tmp_path / 'outside' / 'a.log'}", tmp_path)
    assert out["ok"] and not old.exists() and not (tmp_path / "outside" / "a.log").exists()
    assert (home / ".Trash" / "old" / "notes.txt").read_text() == "keep me"
    assert (home / ".Trash" / "a.log").exists()
    assert [Path(m["to"]).name for m in out["trashed"]] == ["old", "a.log"]


def test_a_name_already_in_the_trash_gets_a_number(home, tmp_path):
    (home / ".Trash").mkdir()
    (home / ".Trash" / "a.log").write_text("earlier")
    (tmp_path / "a.log").write_text("now")
    dt.move(f"rm {tmp_path / 'a.log'}", tmp_path)
    assert (home / ".Trash" / "a.log").read_text() == "earlier"
    assert (home / ".Trash" / "a 2.log").read_text() == "now"


def test_a_link_is_moved_itself_never_what_it_points_to(home, tmp_path):
    real = _folder(tmp_path / "real")
    (tmp_path / "link").symlink_to(real)
    out = dt.move(f"rm {tmp_path / 'link'}", tmp_path)
    assert out["ok"] and out["trashed"] == [{"from": str(tmp_path / "link"), "to": str(home / ".Trash" / "link")}]
    assert (home / ".Trash" / "link").is_symlink() and (real / "notes.txt").exists()


@pytest.mark.parametrize("command,why", [
    ("rm {d}", "is a directory"), ("rmdir {d}", "Directory not empty"), ("rm -d {d}", "Directory not empty"),
    ("unlink {d}", "is a directory"), ("rm {missing}", "No such file or directory"),
])
def test_a_target_the_command_would_fail_on_is_left_where_it_is(home, tmp_path, command, why):
    d = _folder(tmp_path / "d")
    out = dt.move(command.format(d=d, missing=tmp_path / "missing"), tmp_path)
    assert not out["ok"] and why in out["stderr"] and (d / "notes.txt").exists()
    assert not (home / ".Trash").exists() or not any((home / ".Trash").iterdir())


def test_rm_f_on_nothing_is_quiet(home, tmp_path):
    out = dt.move(f"rm -f {tmp_path / 'missing'}", tmp_path)
    assert out["ok"] and out["trashed"] == []


def test_another_disk_without_a_trash_is_refused_and_nothing_is_copied(home, tmp_path, monkeypatch):
    target = _folder(tmp_path / "ext" / "x")
    real_lstat = os.lstat

    class Stat:
        def __init__(self, st, dev):
            self.st_dev, self._st = dev, st

        def __getattr__(self, name):
            return getattr(self._st, name)

    def lstat(path, *a, **k):     # everything under ext/ is on another device, and that disk has no .Trashes
        st = real_lstat(path, *a, **k)
        return Stat(st, 999) if str(tmp_path / "ext") in str(path) else st
    monkeypatch.setattr(dt.os, "lstat", lstat)
    out = dt.move(f"rm -r {target}", tmp_path)
    # #1181 review: the stand-in makes the item's own disk differ from its folder's, which is what a disk mounted at
    # its name looks like; that is refused first, as "no Trash" is
    assert not out["ok"] and (target / "notes.txt").exists()
    assert "no Trash" in out["stderr"] or "another disk mounted there" in out["stderr"]


# ── Arslan never empties the Trash ───────────────────────────────────────────

@pytest.mark.parametrize("command", [
    "rm -rf ~/.Trash/*", "rm ~/.Trash/old.txt", "rm -rf ~/.Trash", "rm -r '/Volumes/X/.Trashes/501'",
    "find ~/.Trash -mindepth 1 -delete", "find ~/.Trash -exec rm {} +", "unlink ~/.Trash/x",
    "cd ~/.Trash && rm -rf *", "cd ~/.Trash; find . -delete", "pushd ~/.Trash && rm old.txt",
    'cd "$HOME/.Trash" && rm -rf -- *', "cd /Volumes/X/.Trashes/501 && rmdir old",
    "builtin cd ~/.Trash && rm -rf *", "CDPATH=/x cd ~/.Trash && rm -rf *", "A=1 B=2 builtin cd ~/.Trash; rm x",
    "chdir ~/.Trash && rm -rf *", "builtin chdir ~/.Trash && rm -rf *",
    "/bin/rm -rf ~/.Trash/x", "command rm -rf ~/.Trash/x", "FOO=1 rm -rf ~/.Trash/x", "timeout 5 rm -rf ~/.Trash/x",
    "rm -rf ~/.Trash*", "find ~/.Trash -execdir rm {} +",
])
def test_a_delete_from_the_trash_or_emptying_it_is_forbidden(command):
    assert (tp.assess(command).level, tp.assess(command).rule) == ("forbid", "trash")


@pytest.mark.parametrize("command", ["ls ~/.Trash", "mv old.txt ~/.Trash/", "du -sh ~/.Trash", "rm notes-on-trash.txt",
                                     "cd ~/.Trash && ls -la", "cd ~/Desktop && rm old.txt",
                                     # hard refusals read commands, not quoted text or a read-only find
                                     "git commit -m 'Finder: fix the empty trash button'",
                                     "find ~/.Trash -exec stat {} +", "echo 'tell Finder to empty'",
                                     "osascript -e 'tell application \"Notes\" to count notes'"])
def test_looking_at_or_moving_into_the_trash_is_not(command):
    assert tp.assess(command).rule != "trash"


@pytest.mark.parametrize("command", [
    "osascript -e 'tell application \"Finder\" to empty trash'",
    "osascript <<'EOF'\ntell application \"Finder\"\n  empty\nend tell\nEOF",
    "osascript -e 'tell application \"Finder\" to «event fndrempt»'",
])
def test_finder_through_osascript_is_a_card_because_the_kernel_holds_it(command):
    """Both profiles deny Apple Events and a Finder script never runs bare, so a text rule here adds only cost: it was
    the one that froze the server (below). `mac_applescript` keeps its refusal."""
    assert (tp.assess(command).level, tp.assess(command).rule) == ("ask", "apple-events")
    assert not task_service.unwrapped_once(command)


@pytest.mark.parametrize("command", ["osascript\n" * 200 + "Finder\n" * 850, "osascript Finder\n" * 470])
def test_a_command_cant_freeze_the_server_reading_it(command):
    """`assess` runs on the event loop. A lazy Finder match inside a lazy osascript match took 50 to 68 s on these."""
    start = time.perf_counter()
    tp.assess(command)
    assert time.perf_counter() - start < 5


def test_the_move_refuses_a_target_in_the_trash(home, tmp_path):
    inside = _folder(home / ".Trash" / "kept")
    out = dt.move(f"rm -r {inside}", tmp_path)
    assert not out["ok"] and "never deletes from the Trash" in out["stderr"] and inside.exists()


_DETECTORS = {"terminal_policy.py", "hands_service.py"}


def test_no_server_code_deletes_from_or_empties_the_trash():
    """Source pin: nothing names the Trash next to a delete, except the patterns that detect one (the forbid rule
    here, and the Hands script rule that gives `empty trash` in an AppleScript its card)."""
    root = Path(__file__).resolve().parents[2] / "server"
    deletes = re.compile(r"rmtree|\.unlink\(|os\.remove|os\.rmdir|empty\s+(?:the\s+)?trash", re.I)
    hits = []
    for path in root.rglob("*.py"):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if ".Trash" in line and deletes.search(line):
                hits.append(f"{path.relative_to(root)}:{n}")
            elif re.search(r"empty\s+(?:the\s+)?trash", line, re.I) and path.name not in _DETECTORS:
                hits.append(f"{path.relative_to(root)}:{n}")
    assert hits == []


# ── the tool loop: which card, and what allow does ───────────────────────────

class _Exec:
    key = "run_command"

    def __init__(self, denied_first=False):
        self.ran: list[bool] = []
        self.denied_first = denied_first

    async def execute(self, args):
        self.ran.append(dt.TRASH.get() is not None)
        if self.denied_first and len(self.ran) == 1:
            return {"ok": False, "exit_code": 1, "stdout": "", "stderr": "", "sandbox_denied": True}
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": ""}


async def _run(monkeypatch, args, *, sandbox_on, available=True, exec_=None, click=False):
    ex = exec_ or _Exec()
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", ex)

    async def sandbox():
        return sandbox_on

    async def no():
        return False

    async def no_network(*a, **k):
        return {}
    monkeypatch.setattr(command_gate, "_sandbox_enabled", sandbox)
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)
    monkeypatch.setattr(command_gate, "_network_after_outside_content", no_network)
    monkeypatch.setattr(command_sandbox, "available", lambda: available)
    asked: list[dict] = []

    async def cards(command, argv, **kw):
        asked.append(kw)
        if click:      # the user's own click on this card, as decide records it
            from server.services import permissions
            permissions.LAST_DECISION.set(permissions.Decision(True, "user", "once"))
        return True

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    await tool_loop._run_tool("run_command", args, "{}", ToolTurn(resolve_tools=resolve, emit=lambda e: None,
                              tool_timeout_s=5, tool_trace=[], convo=[], confirm_command=cards,
                              conversation_id="c1"))
    return ex, asked


async def test_with_no_sandbox_an_allowed_delete_goes_to_the_trash(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm -r /tmp/smart8-old"}, sandbox_on=False)
    assert asked == [{"delete": "trash", "let_out": True}] and ex.ran == [True]


async def test_the_outside_card_moves_it_to_the_trash_too(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm -r /tmp/smart8-old", "outside_sandbox": True, "why": "w"},
                           sandbox_on=True)
    assert asked == [{"sandbox": "outside", "why": "w", "delete": "trash"}] and ex.ran == [True]


async def test_in_the_sandbox_it_keeps_the_sandboxs_limits(monkeypatch):
    """The server never moves for a sandboxed command what the sandbox would refuse; the card says it's permanent
    there. When the sandbox stops it, it goes back to the model with no second card; if the model then asks to run it
    outside, it goes to the Trash (the test above)."""
    ex, asked = await _run(monkeypatch, {"command": "rm -r /tmp/smart8-old"}, sandbox_on=True,
                           exec_=_Exec(denied_first=True))
    assert asked == [{"delete": "sandboxed"}] and ex.ran == [False]


@pytest.mark.parametrize("command", ["rm -rf ~/smart8/*", "ls | xargs rm", "find ~/smart8 -delete", 'rm -rf "$D"'])
async def test_a_delete_that_cant_be_read_runs_as_before_and_its_card_says_permanent(monkeypatch, command):
    # HR-3 part 1: outside the sandbox an unread command may write a file that runs later, so only the user's click
    # on its card runs it (a yes with no recorded click runs nothing).
    ex, asked = await _run(monkeypatch, {"command": command}, sandbox_on=False, click=True)
    assert asked == [{"delete": "permanent", "let_out": True}] and ex.ran == [False]


async def test_a_delete_inside_the_working_folder_is_unchanged(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm -r build"}, sandbox_on=False)
    assert all("delete" not in kw for kw in asked) and ex.ran == [False]


async def test_the_executor_moves_and_never_runs_the_command(home, tmp_path, monkeypatch):
    from server.registry.executors import RunCommandExecutor
    from server.services import checkpoints
    from tests.server.test_workspace_tool_gate import _wire
    ws = tmp_path / "ws"
    ws.mkdir()
    await _wire(tmp_path, monkeypatch, workspace=str(ws))

    async def nothing(*a, **k):
        return None

    async def never(*a, **k):
        raise AssertionError("the command ran")
    monkeypatch.setattr(checkpoints, "ensure", nothing)
    monkeypatch.setattr(terminal_exec, "run", never)
    old = _folder(tmp_path / "outside" / "old")
    token = dt.TRASH.set(dt.decide(f"rm -r {old}", ws))         # the card's decision, as the tool loop sets it
    try:
        out = await RunCommandExecutor().execute({"command": f"rm -r {old}"})
    finally:
        dt.TRASH.reset(token)
    assert out["ok"] and not old.exists() and (home / ".Trash" / "old" / "notes.txt").exists()


# ── what the card says ───────────────────────────────────────────────────────

@pytest.mark.parametrize("mode,words", [
    ("trash", "moves them to the Trash"), ("permanent", "deletes permanently; it can't go to the Trash"),
    ("sandboxed", "deleted permanently"), ("protected", "neither moved nor deleted"),
])
async def test_the_card_says_how_allow_deletes(tmp_path, monkeypatch, mode, words):
    from server.services import command_confirm, permissions
    from tests.server.test_workspace_tool_gate import _wire
    await _wire(tmp_path, monkeypatch, workspace=str(tmp_path))
    seen = []

    async def decide(request, context):
        seen.append(request)
        return permissions.Decision(allowed=False, by="user")
    monkeypatch.setattr(permissions, "decide", decide)
    assert await command_confirm.Confirmations("c1").command("rm -rf ~/smart8/old", [], delete=mode) is False
    assert words in seen[0].title_for_model                                  # the model's English text
    assert words not in seen[0].frame["reason"]                              # the phone's risk words stay the rule's
    assert seen[0].frame["delete_mode"] == mode and seen[0].frame["delete_targets"] == ["~/smart8/old"]


@pytest.mark.parametrize("sandbox", [None, "outside"])
async def test_the_mac_frame_carries_the_mode_and_targets_on_every_delete_card(tmp_path, monkeypatch, sandbox):
    from server.services import command_confirm, permissions
    from tests.server.test_workspace_tool_gate import _wire
    await _wire(tmp_path, monkeypatch, workspace=str(tmp_path))
    seen = []

    async def decide(request, context):
        seen.append(request)
        return permissions.Decision(allowed=False, by="user")
    monkeypatch.setattr(permissions, "decide", decide)
    confirm = command_confirm.Confirmations("c1")
    kw = {"sandbox": sandbox} if sandbox else {}
    await confirm.command("rm -rf ~/smart8/*", [], delete="permanent", **kw)
    await confirm.command("rm -r /tmp/smart8 b", [], delete="trash", **kw)
    await confirm.command("rm -r /tmp/smart8", [], **kw)                  # not a delete card: no keys
    assert [(r.frame.get("delete_mode"), r.frame.get("delete_targets")) for r in seen] == [
        ("permanent", []), ("trash", ["/tmp/smart8", "b"]), (None, None)]


@pytest.mark.parametrize("script", [
    'tell application "Finder" to empty trash', 'tell application "Finder"\n  empty the trash\nend tell',
    'tell application "Finder" to empty trash without warning', 'tell application "Finder" to «event fndrempt»',
    'tell application "Finder" to empty', 'tell application "Finder"\n  empty\nend tell',
])
async def test_an_applescript_that_empties_the_trash_is_refused_before_any_card(monkeypatch, script):
    """mac_applescript (and Hands' scripts through it): refused, never carded, in a job or not."""
    from server.registry import hands_tools

    async def no_card(*a, **k):
        raise AssertionError("a card was shown")
    monkeypatch.setattr(hands_tools, "_decide", no_card)
    monkeypatch.setattr(hands_tools, "_not_in_job", no_card)
    out = await hands_tools.MacAppleScriptExecutor().execute({"script": script})
    assert out["ok"] is False and out["code"] == "empties_trash" and out["refused"] is True


@pytest.mark.parametrize("script", ['tell application "Finder" to open trash',
                                    'tell application "Notes" to make new note with properties {name:"empty"}',
                                    'tell application "Finder" to get name of window 1 as string'])
def test_looking_at_the_trash_in_a_script_is_not_refused(script):
    from server.services import hands_service
    assert not hands_service.empties_trash(script)


# ── #686 review: Arslan's own files, a quoted ~, the note, and the Trash folders ─

@pytest.fixture
def protected(home, monkeypatch):
    from server.services import command_sandbox
    own = [home / ".arslan", home / "Library" / "Application Support" / "Arslan"]
    for folder in own:
        _folder(folder)
    (home / ".arslan" / "secret_key").write_text("k")
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: own)
    return own


@pytest.mark.parametrize("target", [
    "~/.arslan",                                  # the folder itself
    "~/.arslan/secret_key",                       # inside it
    "{home}/Library/Application Support",         # a folder that holds it
    "{home}/Library",
    "~/.ARSLAN",                                  # the Mac's disk ignores case
])
def test_arslan_s_own_data_and_keys_are_never_moved(home, tmp_path, protected, target):
    out = dt.move(f"rm -rf '{target.format(home=home)}'" if "{home}" in target else f"rm -rf {target}", tmp_path)
    assert not out["ok"] and "Arslan's own data or keys" in out["stderr"]
    assert (home / ".arslan" / "secret_key").read_text() == "k"
    assert (home / "Library" / "Application Support" / "Arslan" / "notes.txt").exists()
    assert "in the Trash" not in out["note"] and "Not moved" in out["note"]


def test_the_real_protected_list_covers_the_secret_key(home):
    assert dt.touches_protected(home / ".arslan") and dt.touches_protected(home)


def test_other_targets_of_the_same_command_still_move(home, tmp_path, protected):
    old = _folder(tmp_path / "old")
    out = dt.move(f"rm -rf {old} ~/.arslan", tmp_path)
    assert not old.exists() and (home / ".Trash" / "old").exists() and (home / ".arslan" / "secret_key").exists()
    assert "in the Trash" in out["note"] and "Not moved" in out["note"]


async def test_a_quoted_tilde_is_not_moved_and_its_card_says_permanent(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm -rf '~/Library'"}, sandbox_on=False)
    assert asked == [{"delete": "permanent", "let_out": True}] and ex.ran == [False]


def test_a_missing_home_trash_is_made_private(home, tmp_path):
    (tmp_path / "a.log").write_text("x")
    dt.move(f"rm {tmp_path / 'a.log'}", tmp_path)
    assert (os.stat(home / ".Trash").st_mode & 0o777) == 0o700


def test_a_home_trash_that_is_a_link_is_refused(home, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (home / ".Trash").symlink_to(elsewhere)
    (tmp_path / "a.log").write_text("x")
    out = dt.move(f"rm {tmp_path / 'a.log'}", tmp_path)
    assert not out["ok"] and (tmp_path / "a.log").exists() and not any(elsewhere.iterdir())


@pytest.mark.parametrize("linked", [".Trashes", ".Trashes/{uid}"])
def test_another_disks_trash_that_is_a_link_is_refused(home, tmp_path, monkeypatch, linked):
    ext = tmp_path / "ext"
    target = _folder(ext / "x")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = ext / linked.format(uid=os.getuid())
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(elsewhere)
    real_lstat = os.lstat

    class Stat:
        def __init__(self, st, dev):
            self.st_dev, self.st_mode, self.st_ino = dev, st.st_mode, st.st_ino

    def lstat(path, *a, **k):
        st = real_lstat(path, *a, **k)
        return Stat(st, 999) if str(ext) in str(path) else st
    monkeypatch.setattr(dt.os, "lstat", lstat)
    out = dt.move(f"rm -r {target}", tmp_path)
    assert not out["ok"] and (target / "notes.txt").exists() and not any(elsewhere.iterdir())


@pytest.mark.parametrize("command,mode", [
    ("rm -rf ~/.arslan", "protected"), ("rm -rf ~/Library", "protected"), ("rm -rf ~/old ~/.arslan/secret_key", "protected"),
    ("rm -rf ~/old", "trash"),
    ("rm -rf .arslan", "no_folder"),        # #1181 review (P3-6): relative with no run folder: refused before any card
])
def test_the_card_says_when_arslan_s_own_files_are_among_the_targets(protected, command, mode):
    assert dt.decide(command).mode == mode


async def test_a_card_with_a_protected_target_still_moves_the_rest(monkeypatch, protected):
    ex, asked = await _run(monkeypatch, {"command": "rm -rf ~/smart8-old ~/.arslan"}, sandbox_on=False)
    assert asked == [{"delete": "protected", "let_out": True}] and ex.ran == [True]


# ── #686 delta review: the same folder by another name; both surfaces word the mode ─

@pytest.mark.parametrize("word", ["{alias}/.arslan", "{alias}/.arslan/secret_key", "{alias}/Library"])
def test_a_protected_folder_by_another_name_is_refused_by_identity(home, tmp_path, protected, monkeypatch, word):
    """A name only a stat can tell is the same folder (/System/Volumes/Data…). A link stands in for that firmlink
    here, with the resolving step off, since realpath would see through a link."""
    (tmp_path / "alias").symlink_to(home)
    monkeypatch.setattr(dt, "_absolute", lambda given, cwd: Path(given))
    out = dt.move("rm -rf " + word.format(alias=tmp_path / "alias"), tmp_path)
    assert not out["ok"] and "Arslan's own data or keys" in out["stderr"]
    assert (home / ".arslan" / "secret_key").read_text() == "k"


def test_a_name_the_trash_can_t_answer_for_is_not_overwritten(home, tmp_path, monkeypatch):
    """An error asking whether a Trash name is free is not "free": lexists would say so, and rename overwrite. #1158
    review: the move itself never replaces an item (RENAME_EXCL), so it takes the next free name instead."""
    (home / ".Trash").mkdir()
    (home / ".Trash" / "a.log").write_text("earlier")
    (tmp_path / "a.log").write_text("now")
    real = os.lstat

    def lstat(path, *a, **k):
        if str(path).endswith(".Trash/a.log"):
            raise PermissionError(1, "Operation not permitted")
        return real(path, *a, **k)
    monkeypatch.setattr(dt.os, "lstat", lstat)
    out = dt.move(f"rm {tmp_path / 'a.log'}", tmp_path)
    monkeypatch.undo()
    assert (home / ".Trash" / "a.log").read_text() == "earlier"
    assert out["ok"] and (home / ".Trash" / "a 2.log").read_text() == "now" and not (tmp_path / "a.log").exists()


def test_a_failure_partway_says_how_many_moved(home, tmp_path):
    (tmp_path / "a.log").write_text("x")
    out = dt.move(f"rm {tmp_path / 'a.log'} {tmp_path / 'missing'}", tmp_path)
    assert out["error"] == "1 moved to the Trash, 1 not moved" and out["trashed"]


@pytest.mark.parametrize("mode,lead,reading", [
    ("trash", None, "Move 1 file or folder to the Trash"),
    ("protected", "Arslan's own files stay", "Move 1 file or folder to the Trash"),
    ("permanent", "Deletes permanently", "Delete 1 file or folder"),
    ("sandboxed", "Deletes permanently where the sandbox allows", "Delete 1 file or folder"),
    ("", None, "Delete 1 file or folder"),
])
def test_the_phones_heading_words_each_mode(mode, lead, reading):
    from server.services import card_purpose
    title = card_purpose.phrase("rm -rf ~/x", lang="en", delete_mode=mode)
    assert reading in title and (lead is None or title.startswith(lead)), title


@pytest.mark.parametrize("lang", ["en", "zh", "ja", "es", "de", "fr"])
def test_every_language_has_the_delete_wording(lang):
    from server.services import card_purpose
    assert "{" not in card_purpose.phrase("rm -rf ~/x ~/y", lang=lang, delete_mode="protected")
    for mode in ("permanent", "sandboxed"):
        assert card_purpose.phrase("rm ~/x", lang=lang, delete_mode=mode) != card_purpose.phrase("rm ~/x", lang=lang)
    assert card_purpose.phrase("rm ~/x", lang=lang, delete_mode="trash") != card_purpose.phrase("rm ~/x", lang=lang)


async def test_both_titles_carry_the_mode(tmp_path, monkeypatch):
    from server.services import card_purpose, command_confirm, permissions
    from tests.server.test_workspace_tool_gate import _wire
    await _wire(tmp_path, monkeypatch, workspace=str(tmp_path))
    seen = []

    async def decide(request, context):
        seen.append(request)
        return permissions.Decision(allowed=False, by="user")
    monkeypatch.setattr(permissions, "decide", decide)
    confirm = command_confirm.Confirmations("c1")
    await confirm.command("rm -r /tmp/smart8", [], delete="trash")
    await confirm.command("rm -r /tmp/smart8", [], delete="trash", sandbox="outside")
    for request in seen:
        assert card_purpose.phrase("rm", lang="en") and "to the Trash" in request.title, request.title


@pytest.mark.parametrize("word", ["/.vol/16777220/12345", "/.vol/16777220/12345/secret.key", "//.vol/16777220/12345/f",
                                  "/./.vol/16777220/12345/f", "/private/../.vol/16777220/12345/f"])
def test_a_file_by_device_and_inode_stays_where_it_is(word, tmp_path):
    """What it is can't be read from its name, whichever way the path spells it, so it's treated as Arslan's own."""
    assert dt.decide(f"rm {word}").mode == "protected"
    out = dt.move(f"rm {word}", tmp_path)
    assert out["ok"] is False
