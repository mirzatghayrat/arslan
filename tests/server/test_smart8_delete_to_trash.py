"""Deletes outside the working folder (v0.1.66, the user's rule 2; SMART-8 removed): Arslan no longer moves them to
the Trash. A delete whose target resolves outside the working folder, or is Arslan's own data or keys, isn't run, in the
sandbox or out, and the step names the path for the user. One whose targets are inside, or can't be told from the
words, keeps the card it had ("permanent" outside the sandbox, the sandbox's in it) and runs. Arslan never deletes from
the Trash or empties it.
"""
import re
import sys
from pathlib import Path

import pytest

from server.orchestrator import tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import command_sandbox, delete_to_trash as dt, task_service, terminal_policy as tp
from server.orchestrator import command_gate
from tests.server.conftest import computing


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture(autouse=True)
def _the_words_decide(monkeypatch):
    """The reader gives a line half a second and is unsure past it. A runner that stops for that long turned a row red, so
    here only the line's words decide. The budget has its own tests, by a clock of their own (test_delete_reach_axes_1207)."""
    monkeypatch.setattr(dt, "_BUDGET_S", 60.0)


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
    with computing() as took:
        tp.assess(command)
    assert took.seconds < 5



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
        self.ran.append(True)
        if self.denied_first and len(self.ran) == 1:
            return {"ok": False, "exit_code": 1, "stdout": "", "stderr": "", "sandbox_denied": True}
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": ""}


@pytest.fixture(autouse=True)
def _work_folder(monkeypatch, tmp_path):
    """The gate reads a working folder, as a run with a workspace does (with none known, the executor refuses it)."""
    work = tmp_path / "zz-work"
    work.mkdir()

    async def folder():
        return work
    monkeypatch.setattr(command_gate, "run_folder", folder)
    return work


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



async def test_with_no_sandbox_a_delete_outside_is_refused_before_any_card(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm -r /tmp/smart8-old"}, sandbox_on=False)
    assert asked == [] and ex.ran == []


async def test_through_the_outside_card_too(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm -r /tmp/smart8-old", "outside_sandbox": True, "why": "w"},
                           sandbox_on=True)
    assert asked == [] and ex.ran == []


async def test_in_the_sandbox_a_delete_outside_is_refused_in_one_step(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm -r /opt/smart8-old"}, sandbox_on=True)
    assert asked == [] and ex.ran == []


_DARWIN_ONLY = pytest.mark.skipif(sys.platform != "darwin", reason="/private/tmp is macOS's real /tmp")


@pytest.mark.parametrize("target", ["/tmp/smart8-old", "/var/tmp/smart8-old",
                                    pytest.param("/private/tmp/smart8-old", marks=_DARWIN_ONLY)])
async def test_in_the_sandbox_a_delete_in_tmp_runs_as_a_write_there_would(monkeypatch, target):
    """v0.1.66-beta.4 (D3): the sandbox lets a command write /tmp and /var/tmp, so a delete there is no longer refused
    as outside the working folder when the command runs in the sandbox. Outside it (the setting off, or asking to
    leave), the refusal stands as before."""
    ex, asked = await _run(monkeypatch, {"command": f"rm -r {target}"}, sandbox_on=True)
    assert ex.ran == [True]                 # through its card, as a delete in the working folder is
    ex, asked = await _run(monkeypatch, {"command": f"rm -r {target}"}, sandbox_on=False)
    assert asked == [] and ex.ran == []
    ex, asked = await _run(monkeypatch, {"command": f"rm -r {target}"}, sandbox_on=True, available=False)
    assert asked == [] and ex.ran == []
    ex, asked = await _run(monkeypatch, {"command": f"rm -r {target}", "outside_sandbox": True, "why": "w"},
                           sandbox_on=True)
    assert asked == [] and ex.ran == []


@pytest.mark.parametrize("command", ["defaults write com.example.zz key 1 && rm -rf /tmp/zz-gone/",
                                     "launchctl load ~/Library/LaunchAgents/zz.plist; rm -r /var/tmp/zz-gone"])
async def test_a_command_its_rules_send_out_of_the_sandbox_doesnt_count_tmp_as_inside(monkeypatch, command):
    """The max review of #1303 (P2): an S1-R1 router rule (`defaults write`, a launchctl verb that acts) sends the
    command to the outside card, so it runs outside after the click and /tmp is outside for it, as on main: refused in
    one step, before any card, even with the click that would let it out."""
    ex, asked = await _run(monkeypatch, {"command": command}, sandbox_on=True, click=True)
    assert asked == [] and ex.ran == [], (asked, ex.ran)


@pytest.mark.parametrize("command", ["ls | xargs rm", 'rm -rf "$D"', 'for f in *.tmp; do rm "$f"; done'])
async def test_a_delete_that_cant_be_told_keeps_main_s_permanent_card_and_runs(monkeypatch, command):
    # HR-3 part 1: outside the sandbox an unread command may write a file that runs later, so only the user's click
    # on its card runs it.
    ex, asked = await _run(monkeypatch, {"command": command}, sandbox_on=False, click=True)
    assert asked == [{"delete": "permanent", "let_out": True}] and ex.ran == [True]


async def test_a_delete_inside_the_working_folder_is_unchanged(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm -r build"}, sandbox_on=False)
    assert all("delete" not in kw for kw in asked) and ex.ran == [True]


async def test_the_refusal_names_the_path_and_never_runs(home, tmp_path, monkeypatch):
    from tests.server.test_workspace_tool_gate import _wire
    ws = tmp_path / "ws"
    ws.mkdir()
    await _wire(tmp_path, monkeypatch, workspace=str(ws))
    old = _folder(tmp_path / "outside" / "old")
    found = dt.reach(f"rm -r {old}", ws)
    refused = dt.refusal(found)
    assert found.outside == (str(old.resolve()),) and str(old.resolve()) in refused["error"]
    assert not refused["ok"] and "Nothing was deleted or moved" in refused["error"] and "another form" in refused["note"]
    assert (old / "notes.txt").exists()


# ── where a delete reaches (`reach`), measured against main's reading in the removal table ─────────────────────────

@pytest.fixture
def ws(home, tmp_path):
    ws = home / "proj"
    (ws / "sub" / "old").mkdir(parents=True)
    (ws / "x").write_text("x")
    (home / "outdir").mkdir()
    (ws / "link").symlink_to(home / "outdir")
    (home / "Documents").mkdir(exist_ok=True)
    return ws


@pytest.mark.parametrize("command,expect", [
    ("rm -rf dist/*", "inside"), ("make clean && rm -rf out", "inside"), ("rm -rf out && mkdir out", "inside"),
    ('for f in *.tmp; do rm "$f"; done', "unsure"), ('rm -rf "$TMPDIR/x"', "unsure"), ('rm -rf "$PWD/x"', "unsure"),
    ("rm $(git ls-files -o)", "unsure"), ("ls | xargs rm", "unsure"), ("rm -rf '~/Library'", "unsure"),
    ("rm -f /tmp/x.log", "outside"), ("rm {ws}/x", "inside"), ("rm -rf link/sub", "outside"), ("rm link", "inside"),
    ("rm -rf link/", "outside"), ("cd ~/Documents && rm -rf old", "outside"), ("pushd ~ && rm x", "outside"),
    ("(cd /tmp && rm -rf x)", "outside"), ("cd .. && rm -rf x", "outside"), ("cd sub && rm -rf old", "inside"),
    ("(cd /tmp) && rm -rf x", "inside"), ("rm ./x ~/b*", "outside"), ("rm -r build", "inside"),
    ("rm -rf {ws}", "outside"),                                                 # the working folder itself
])
def test_each_shape_reads_as_the_table_says(ws, command, expect):
    found = dt.reach(command.format(ws=ws), ws)
    got = "outside" if found.outside else "unsure" if found.unsure else "inside"
    assert got == expect and not found.protected, (command, found)


def test_the_runs_temp_and_cache_count_as_inside(ws, home):
    """Deletes in the run's own temp folder or the commands cache keep main's rules (a go for one plain name, else the
    card), so reach doesn't refuse them as outside."""
    temp, cache = home / "zz-run-temp", home / "zz-cache"
    for command in (f"rm -rf {temp}/x", f"rm -rf {cache}/npm", f"rm -rf {cache}"):
        assert dt.reach(command, ws, also=(temp, cache)) == dt.Reach((), (), False), command
    assert dt.reach(f"rm -rf {temp}/x ~/y", ws, also=(temp, cache)).outside == (str(home / "y"),)


def test_find_is_judged_by_what_it_deletes_inside_its_start_folder(home, monkeypatch):
    """`find <folder> ... -delete` deletes what it matches inside the folder: a start folder that holds Arslan's data
    isn't a delete of it, one that is or is inside it is."""
    (home / ".arslan").mkdir()
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".arslan"])
    nothing = dt.Reach((), (), False)
    for command in ("find ~ -name zz -delete", "find . -name '*.pyc' -delete", "find . -type d -empty -delete",
                    f"find {home} -name '*.o' -delete", "npm run build && find . -name '*.map' -delete"):
        assert dt.reach(command, home) == nothing, command          # the work folder is where it deletes inside
    assert dt.reach("find ~/.arslan -name zz -delete", home) == dt.Reach((), (str((home / ".arslan").resolve()),), False)
    assert dt.reach("rm -rf ~", home).protected == (str(home.resolve()),)                  # rm takes the folder itself


def test_with_no_working_folder_every_resolved_target_reads_as_outside(home):
    """`reach` with no folder has nothing for a target to be inside (the gate then refuses only Arslan's own data)."""
    assert dt.reach("rm -r /tmp/zz-x", None).outside == (str(Path("/tmp").resolve() / "zz-x"),)


#: #1207 round 2: what the audit and the review ran through the gate, read as the shell and the kernel would.
_ROUND2 = [
    # F2: a redirect's file is no target
    ("rm -f x 2> /dev/null", "inside"), ("rm -f x > /dev/null 2>&1", "inside"), ("rm -f x 2>/dev/null", "inside"),
    ("rm 2>&1 ~/x", "outside"), ("rm>/dev/null ~/x", "outside"), ("rm -f x <<E\n/tmp/a\nE", "inside"),
    # F3: a newline ends a command where the shell ends one, and only there
    ("rm -rf build\nls /usr/lib", "inside"), ("rm -rf dist\nmkdir dist\ncp /etc/hosts dist/", "inside"),
    ("cd sub\nrm -rf /tmp/zz-x", "outside"),
    ('git commit -m "tidy\nrm -rf /tmp/zz-x is gone"', "inside"), ("echo 'a\nrm -rf /tmp/zz-x'", "inside"),
    ("cat > clean.sh <<'E'\n#!/bin/sh\nrm -rf /tmp/build\nE", "inside"),
    ("cat <<E > notes.md\nrun rm -rf /tmp/build first\nE", "inside"), ("cat <<-E\n\trm -rf /tmp/a\n\tE\nrm x", "inside"),
    ("rm -rf build \\\ndist", "inside"), ("rm -rf build &&\nmkdir build", "inside"), ("rm -rf \\\n/tmp/zz-old", "outside"),
    # F4: resolved as the kernel reaches it
    ("rm -rf link/../victim", "outside"), ("rm -rf link/*", "outside"), ("rm -rf sub/../x", "inside"),
    # `#` starts a comment only at the start of a word
    ("rm -rf build#1 /tmp/zz-y", "outside"), ("rm -rf build # /tmp/zz-y", "inside"),
    # words before the command that don't change where it deletes are read through
    ("FOO=1 rm ~/x", "outside"), ("env rm ~/x", "outside"), ("nice -n 5 rm ~/x", "outside"),
    ("timeout 5 rm ~/x", "outside"), ("sudo rm ~/x", "outside"), ("if rm ~/x; then :; fi", "outside"),
    ("{ rm ~/x; }", "outside"), ("command -v rm", "inside"),
    # changes of folder
    ("cd -- .. && rm x", "outside"), ("cd -P link/.. && rm x", "outside"), ("cd link/.. && rm x", "inside"),
    # find's own options and deleters
    ("find -x /tmp -delete", "outside"), ("find -f /tmp -delete", "outside"), ("find /tmp -exec rm {} +", "outside"),
    ("find . \\( -name a \\) -delete", "inside"), ("find /tmp -name x -print", "inside"),
    # what can't be told keeps main's card
    ("env -C / rm x", "unsure"), ("sudo -u x rm ~/y", "unsure"), ("cd - && rm x", "unsure"),
    ("pushd /tmp && popd && rm x", "unsure"), ("CDPATH=~ cd Documents && rm x", "unsure"), ("find -L . -delete", "unsure"),
    ("rm -rf */../x", "inside"), ("rm -rf '~/x'", "unsure"), ('rm "x', "unsure"),   # */../x: expanded on disk, as bash
]


@pytest.mark.parametrize("command,expect", _ROUND2)
def test_round_2_rows_read_as_the_shell_and_the_kernel_would(ws, home, command, expect):
    (home / "outdir" / "victim").mkdir()
    (home / "Documents").mkdir(exist_ok=True)
    found = dt.reach(command, ws)
    got = "outside" if found.outside else "unsure" if found.unsure else "inside"
    assert got == expect and not found.protected, (command, found)


def test_with_no_folder_a_redirect_s_fd_number_is_no_target():
    """`2>`: the fd number is the redirect's, not an operand (with no folder, a relative operand can't be told)."""
    assert dt.reach("rm -f /tmp/zz-x 2>/dev/null", None) == dt.Reach((str(Path("/tmp").resolve() / "zz-x"),), (), False)


@pytest.mark.parametrize("sandbox_on", [False, True])
async def test_a_find_only_delete_of_arslan_s_data_is_refused_at_the_gate(home, tmp_path, monkeypatch, sandbox_on):
    """A `find … -delete` with no `rm` in the line, inside the work folder by its words (no `delete-outside`), that
    deletes in Arslan's own data, is still read by the gate (`DELETES` holds `-delete`) and refused."""
    (home / ".arslan").mkdir()
    (home / ".arslan" / "secret_key").write_text("k")
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".arslan"])

    async def folder():
        return home
    monkeypatch.setattr(command_gate, "run_folder", folder)
    ex, asked = await _run(monkeypatch, {"command": "find .arslan -name secret_key -delete"}, sandbox_on=sandbox_on,
                           click=True)
    assert ex.ran == [] and asked == [] and (home / ".arslan" / "secret_key").exists()


def test_through_a_link_is_said(ws, home):
    assert dt.reach("rm -rf link/sub", ws).outside == (f"{(home / 'outdir').resolve()}/sub (through a link)",)
    assert dt.reach("rm -rf link/../victim", ws).outside == (f"{home.resolve()}/victim (through a link)",)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="a disk that ignores case (the Mac's)")
def test_another_letter_case_is_judged_by_identity(ws, home, monkeypatch):
    """On a Mac's disk `.ARSLAN` is `.arslan`, and the work folder in capitals is the work folder: by identity, a glob
    or `find` into Arslan's data is refused as its own data, and a target inside the work folder spelled in capitals
    is inside (the folder itself in capitals is still the folder itself)."""
    (home / ".arslan").mkdir()
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".arslan"])
    if not (home / ".ARSLAN").exists():
        pytest.skip("a case-sensitive disk")
    for command in ("rm -rf ~/.ARSLAN/*", "find ~/.ARSLAN -delete", "rm -rf .ARSLAN"):
        assert dt.reach(command, home).protected, command
    assert dt.reach(f"rm -rf {str(ws).upper()}/x", ws) == dt.Reach((), (), False)
    assert dt.reach(f"rm -rf {ws.parent}/{ws.name.upper()}", ws).outside


def test_a_link_reached_through_is_named_as_one(ws, home):
    assert dt.reach("rm -rf link/", ws).outside == (f"{(home / 'outdir').resolve()} (a link)",)


def test_more_than_ten_paths_say_how_many_more(ws):
    found = dt.reach("rm " + " ".join(f"~/o{i}" for i in range(12)), ws)
    assert len(found.outside) == 12 and "and 2 more" in dt.refusal(found)["error"]





@pytest.mark.parametrize("mode,words", [
    ("permanent", "deletes permanently; it can't go to the Trash"), ("sandboxed", "deleted permanently"),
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
    await confirm.command("rm -r /tmp/smart8 b", [], delete="permanent", **kw)
    await confirm.command("rm -r /tmp/smart8", [], **kw)                  # not a delete card: no keys
    assert [(r.frame.get("delete_mode"), r.frame.get("delete_targets")) for r in seen] == [
        ("permanent", []), ("permanent", ["/tmp/smart8", "b"]), (None, None)]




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
    monkeypatch.setattr(hands_tools, "_not_in_a_scheduled_run", no_card)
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




@pytest.mark.parametrize("word", ["~/.arslan", "~/.arslan/secret_key", "{home}/Library/Application Support",
                                  "{home}/Library", "~/.ARSLAN", ".arslan", "{home}/.arslan"])
def test_arslan_s_own_data_and_keys_are_never_run_against(home, protected, word):
    """Whatever the working folder (here home), in absolute, `~` and relative forms: refused, and said."""
    target = word.format(home=home)
    found = dt.reach("rm -rf " + (f"'{target}'" if " " in target else target), home)
    assert found.protected and "Arslan's own data or keys" in dt.refusal(found)["error"], (word, found)


def test_the_real_protected_list_covers_the_secret_key(home):
    assert dt.touches_protected(home / ".arslan") and dt.touches_protected(home)


@pytest.mark.parametrize("word", ["/.vol/16777220/12345", "/.vol/16777220/12345/secret.key"])
def test_a_file_by_device_and_inode_is_treated_as_arslan_s_own(word, tmp_path):
    """What it is can't be read from its name, so it's treated as Arslan's own."""
    assert dt.reach(f"rm {word}", tmp_path).protected


@pytest.mark.parametrize("mode,lead,reading", [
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
    for mode in ("permanent", "sandboxed"):
        assert card_purpose.phrase("rm ~/x", lang=lang, delete_mode=mode) != card_purpose.phrase("rm ~/x", lang=lang)



@pytest.mark.parametrize("spelling", ["rm -rf .arslan", "rm -rf ~/.arslan", "rm -rf {home}/.arslan"])
@pytest.mark.parametrize("seatbelt", ["can start", "can't start"])
async def test_a_delete_of_arslan_s_own_data_is_refused_through_the_gate_in_every_spelling(home, tmp_path, monkeypatch,
                                                                                         spelling, seatbelt):
    """#1204's rows: with home as the working folder, `rm -rf .arslan` reads no `delete-outside` (it is inside), and on
    main it ran: the outside floor held it and `rm -f` hid the refusal, and with no seatbelt nothing held it. Now the
    gate refuses it in relative, `~` and absolute spellings, whether seatbelt can start or not, and says why."""
    from tests.server.test_workspace_tool_gate import _wire
    from server.services import command_sandbox
    (home / ".arslan").mkdir()
    (home / ".arslan" / "secret_key").write_text("k")
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".arslan"])
    await _wire(tmp_path, monkeypatch, workspace=str(home))

    async def folder():
        return home
    monkeypatch.setattr(command_gate, "run_folder", folder)        # home is the working folder here
    ex, asked = await _run(monkeypatch, {"command": spelling.format(home=home)}, sandbox_on=False,
                           available=seatbelt == "can start")
    assert asked == [] and ex.ran == [] and (home / ".arslan" / "secret_key").exists()


async def test_with_no_working_folder_only_arslan_s_own_data_is_refused_at_the_gate(home, monkeypatch):
    """No working folder known (the executor refuses that run anyway): an outside path isn't refused as "outside the
    working folder", which would name none; Arslan's own data still is, before any card."""
    async def none():
        return None
    monkeypatch.setattr(command_gate, "run_folder", none)
    (home / ".arslan").mkdir()
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".arslan"])
    ex, asked = await _run(monkeypatch, {"command": "rm -rf ~/.arslan"}, sandbox_on=False)
    assert asked == [] and ex.ran == [] and (home / ".arslan").exists()
    ex, asked = await _run(monkeypatch, {"command": "rm -r /tmp/smart8-old"}, sandbox_on=False, click=True)
    assert len(asked) == 1 and ex.ran == [True]


#: #1207 round 2 through the gate, with the sandbox off and on: what main ran still runs, what reaches outside doesn't.
_GATE_ROWS = [("cd link && cd .. && rm -rf build", "runs"), ("pushd -n /tmp && rm -rf build", "runs"),
              ('echo "$(echo "a; rm -rf /tmp/zz-abs")"', "runs"), ("cd /tmp | true; rm -rf build", "runs"),
              ("echo $(rm -rf /tmp/zz-sub)", "refused"),
              ("find . -name '*.pyc' -delete", "runs"), ("rm -f x 2> /dev/null", "runs"),
              ("rm -f x > /dev/null 2>&1", "runs"), ("rm -rf build\nls /usr/lib", "runs"),
              ('git commit -m "tidy\nrm -rf /tmp/zz-x is gone"', "runs"),
              ("cat > clean.sh <<'E'\n#!/bin/sh\nrm -rf /tmp/build\nE", "runs"), ("rm -rf build \\\ndist", "runs"),
              ("rm -rf link/../victim", "refused"), ("cd sub\nrm -rf /tmp/zz-x", "refused"),
              ("rm -rf \\\n/tmp/zz-old", "refused"), ("find /tmp/zz-find -delete", "refused")]


@pytest.mark.parametrize("sandbox_on", [False, True])
@pytest.mark.parametrize("command,expect", _GATE_ROWS)
async def test_round_2_rows_through_the_gate(monkeypatch, _work_folder, tmp_path, command, expect, sandbox_on):
    (_work_folder / "sub").mkdir()
    (tmp_path / "outdir" / "victim").mkdir(parents=True)
    (_work_folder / "link").symlink_to(tmp_path / "outdir")
    ex, asked = await _run(monkeypatch, {"command": command}, sandbox_on=sandbox_on, click=True)
    if sandbox_on and expect == "refused" and "/tmp/zz-" in command:
        expect = "runs"         # v0.1.66-beta.4 (D3): in the sandbox /tmp is writable, so a delete there is not outside
    # The same where pytest's base is itself in /tmp or /var/tmp (Linux CI, a Mac with TMPDIR there): the link leads
    # into a folder the sandboxed command may write, so its delete runs there, as `rm -rf /tmp/zz-x` does.
    shared = [Path(r.path) for r in command_sandbox.shared_tmp()]
    if sandbox_on and command == "rm -rf link/../victim" and any(tmp_path.resolve().is_relative_to(p) for p in shared):
        expect = "runs"
    if expect == "runs":
        assert ex.ran == [True], (command, asked)
    else:
        assert ex.ran == [] and asked == [], (command, asked)
        assert (tmp_path / "outdir" / "victim").exists()


async def test_a_nul_byte_is_refused_not_a_crash(monkeypatch):
    ex, asked = await _run(monkeypatch, {"command": "rm x\x00; rm ~/y"}, sandbox_on=False)
    assert ex.ran == [] and asked == []



# ── #1207 round 3 ────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def tree(ws, home):
    (ws / "real").mkdir()
    (ws / "build").mkdir(exist_ok=True)
    (home / "outdir" / "victim").mkdir(parents=True, exist_ok=True)
    (home / "Documents" / "old").mkdir(parents=True, exist_ok=True)
    (home / "alias-sub").symlink_to(ws / "sub")
    (ws / "a.tmp").write_text("t")
    (ws / "Documents").mkdir()                     # so a bare `cd Documents` reads differently under CDPATH
    return ws


def _verdict(found) -> str:
    return "protected" if found.protected else "outside" if found.outside else "unsure" if found.unsure else "inside"


_ROUND3 = [
    # the two blockers: a `cd` is kept as the shell keeps it (logical), and `pushd -n` doesn't move
    ("cd link && cd .. && rm -rf build", "inside"), ("cd real && cd ../link && cd .. && rm -rf build", "inside"),
    ("pushd -n ~/Documents && rm -rf old", "inside"), ("cd ~/alias-sub && cd .. && rm -rf x", "outside"),
    ("cd -P link && cd .. && rm -rf build", "outside"), ("cd link/../missing && rm -rf build", "unsure"),
    # the audit's false refusals: a substitution stays in its word, quoted or not; a `cd` that doesn't move the shell
    ('echo "$(echo "a; rm -rf /tmp/zz-abs")"', "inside"), ("cd /tmp | true; rm -rf build", "inside"),
    ("cd /tmp & rm -rf build", "inside"), ("cd /tmp/zz-missing || true; rm -rf build", "unsure"),
    # substitutions are read, as subshells where they stand
    ("echo $(rm -rf ~/x)", "outside"), ('echo "$(rm -rf ~/x)"', "outside"), ("echo `rm -rf ~/x`", "outside"),
    ("cat <(rm -rf ~/x)", "outside"), ("echo hi > >(rm -rf ~/x)", "outside"),
    ("x=$(cd ~/Documents && rm -rf old)", "outside"), ("x=$(cd ~/Documents); rm -rf build", "inside"),
    ("cat <<E\n$(rm -rf ~/x)\nE", "outside"), ("cat <<'E'\n$(rm -rf ~/x)\nE", "inside"),
    ("cat <<-E\n\tE\nrm -rf /tmp/zz-abs", "outside"),                    # R6: a tab before the delimiter ends it
    ("echo $'it\\'s' ; rm -rf ~/x", "outside"),
    # braces and a glob in a folder on the way, as bash expands them
    ("rm -rf {build,/tmp/zz-abs}", "outside"), ("rm -rf {~/a,build}", "outside"), ("rm -rf {.,..}/x", "outside"),
    ("rm -rf {a,b}", "inside"), ("rm -rf {1..3}", "unsure"), ("rm -rf */victim", "outside"),
    # find's own forms
    ("find . -maxdepth 0 -exec rm -rf /tmp/zz-abs \;", "outside"), ("find {ws} -delete", "outside"),
    ("find . -delete", "inside"), ("find {ws} -name x -delete", "inside"), ("find . -execdir rm {} +", "unsure"),
    # the audit's two: a glob start is its matches, each an entry; a start that is a link is the link (no -H/-L)
    ("find *.tmp -delete", "inside"), ("find link -delete", "inside"), ("find -H link -delete", "outside"),
    ("find link/ -delete", "outside"), ("find *.tmp -name x -delete", "inside"), ("find lin? -delete", "inside"),
    # launchers read through, and those that aren't
    ("command -p rm -rf ~/x", "outside"), ("exec -a x rm -rf ~/x", "outside"), ("nice -n5 rm -rf ~/x", "outside"),
    ("caffeinate rm -rf ~/x", "outside"), ("caffeinate -t 5 rm -rf ~/x", "outside"), ("arch -arm64 rm -rf ~/x", "outside"),
    ("sh -c 'rm -rf ~/x'", "inside"), ("eval 'rm -rf ~/x'", "inside"),
    # what the reader can't follow adds nothing
    ("true |& rm -rf ~/x", "unsure"), ("rm -rf ~/x &>> log", "unsure"),     # bash 3.2 can't parse either: nothing runs
    ("((y=1<<2))\nrm -rf ~/x", "unsure"), ("let n=1<<3\nrm -rf ~/x", "unsure"), ("case x in x) rm -rf ~/x ;; esac", "unsure"),
    ("function f { rm -rf ~/x; }; f", "unsure"), ("f() { rm -rf ~/x; }; f", "unsure"), ("HOME=~/Documents; rm -rf ~/old", "unsure"),
    ("export CDPATH=~; cd Documents && rm -rf old", "unsure"), ("CDPATH=~; cd Documents && rm -rf old", "unsure"),
    ("cd Documents && rm -rf old", "inside"), ("export HOME=~/Documents; rm -rf ~/x", "unsure"),
    ("cd /tmp || true; rm -rf build", "unsure"),  # it may not have moved (a folder it can't enter): not read as either
    ("HOME=~/Documents rm -rf ~/x", "outside"),
]


@pytest.mark.parametrize("command,expect", _ROUND3)
def test_round_3_rows_read_as_bash_would(tree, home, command, expect):
    found = dt.reach(command.replace("{ws}", str(tree)), tree)
    assert _verdict(found) == expect and not found.protected, (command, found)


@pytest.mark.parametrize("command,refused", [
    ("rm -rf /tmp/zz-abs; echo $'it\\'s'; rm -rf build", "/tmp/zz-abs"),
    ("rm -rf /tmp/zz-abs; case x in x) rm -rf ../y ;; esac", "/tmp/zz-abs"),
    ('rm -rf /tmp/zz-abs; echo "open', "/tmp/zz-abs"),
    ("rm -rf /tmp/zz-abs; ((n=1<<2)); rm -rf ../y", "/tmp/zz-abs"),
    ("rm -rf /tmp/zz-abs; f() { rm -rf ../y; }", "/tmp/zz-abs"),
])
def test_what_the_reader_cant_follow_adds_nothing_and_what_came_before_keeps_its_refusal(tree, command, refused):
    """The audit's property: a form the reader isn't sure of adds nothing to `outside`, even after a surer part of the
    same line did; and that sure part keeps its refusal."""
    found = dt.reach(command, tree)
    assert found.outside == (str(Path(refused).resolve()),), found
    assert found.unsure or "$'" in command, found                  # `$'…'` is read, with its escapes


def test_past_the_bound_on_targets_nothing_more_is_added(tree, monkeypatch):
    """Past `_MAX_TARGETS` the rest of the line adds nothing and it is unsure; what was read before the bound stays.
    The time budget is lifted here so the count, not the machine's speed, ends the line: reading 4,106 targets takes
    about the whole 0.5 s budget, and on a slower runner the budget ended it first (flaky in #1229's CI)."""
    monkeypatch.setattr(dt, "_BUDGET_S", 60.0)
    many = " ".join(f"f{i}" for i in range(dt._MAX_TARGETS + 10))
    assert dt.reach(f"rm {many}", tree) == dt.Reach((), (), True)
    assert dt.reach(f"rm /tmp/zz-abs {many} /tmp/zz-two", tree).outside == (str(Path("/tmp/zz-abs").resolve()),)


@pytest.mark.parametrize("pattern", [".arsl*", ".[a-z]*", ".ARSL*"])
def test_a_glob_that_names_arslan_s_data_is_refused_as_it(home, monkeypatch, pattern):
    """With home as the work folder, a glob whose last name matches Arslan's data (compared without case, as the Mac's
    disk finds it) is a delete of it. CONTROL: one that matches nothing of it isn't."""
    (home / ".arslan").mkdir()
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".arslan"])
    assert dt.reach(f"rm -rf {pattern}", home).protected
    assert not dt.reach("rm -rf .cache*", home).protected


def test_a_glob_in_application_support_that_holds_arslan_s_data_is_refused(home, monkeypatch):
    data = home / "Library" / "Application Support" / "Arslan"
    data.mkdir(parents=True)
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [data])
    assert dt.reach("rm -rf ~/Library/Application\\ Support/*", home).protected


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="a disk that ignores case (the Mac's)")
def test_the_runs_temp_and_cache_are_judged_by_identity_too(ws, home):
    """R16: the run's temp folder spelled in another letter case is still the run's temp (main's rules), not outside."""
    temp = home / "zz-run-temp"
    temp.mkdir()
    spelt = home / "ZZ-RUN-TEMP"
    if not spelt.exists():
        pytest.skip("a case-sensitive disk")
    assert dt.reach(f"rm -rf {spelt}/x", ws, also=(temp,)) == dt.Reach((), (), False)
    assert dt.reach(f"rm -rf {spelt}/x", ws).outside
