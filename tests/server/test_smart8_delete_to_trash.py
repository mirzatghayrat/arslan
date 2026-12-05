"""Deletes outside the working folder (v0.1.66, the user's rule 2; SMART-8 removed): Arslan no longer moves them to
the Trash. A delete whose target resolves outside the working folder, or is Arslan's own data or keys, isn't run, in the
sandbox or out, and the step names the path for the user. One whose targets are inside, or can't be told from the
words, keeps the card it had ("permanent" outside the sandbox, the sandbox's in it) and runs. Arslan never deletes from
the Trash or empties it.
"""
import re
import time
from pathlib import Path

import pytest

from server.orchestrator import tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import command_sandbox, delete_to_trash as dt, task_service, terminal_policy as tp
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
    ex, asked = await _run(monkeypatch, {"command": "rm -r /tmp/smart8-old"}, sandbox_on=True)
    assert asked == [] and ex.ran == []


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
    assert dt.reach("find ~ -name zz -delete", home).protected == ()
    assert dt.reach("find ~/.arslan -name zz -delete", home).protected == (str((home / ".arslan").resolve()),)
    assert dt.reach("rm -rf ~", home).protected == (str(home.resolve()),)                  # rm takes the folder itself


def test_with_no_working_folder_every_resolved_target_reads_as_outside(home):
    """`reach` with no folder has nothing for a target to be inside (the gate then refuses only Arslan's own data)."""
    assert dt.reach("rm -r /tmp/zz-x", None).outside == (str(Path("/tmp").resolve() / "zz-x"),)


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
