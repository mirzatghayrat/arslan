"""v0.1.65 `arslan-store`: a command that names Arslan's own data folder is refused before any card (Mac run 789).

The user's ruling (2026-11-29): the whole folder, reads too, inside the sandbox and out. One list, the kernel's
(`command_sandbox.arslan_protected`), with its one exception, the saved copies this conversation was given. Arslan's
own normal paths still work: read_file on a saved tool output, a skill's script, each run's temporary folder.
Stand-in folders only (a tmp data folder and home); nothing runs.
"""
import pytest

from server.orchestrator import command_gate
from server.orchestrator.turn_state import ToolTurn
from server.registry import executors, file_tools
from server.services import command_sandbox, hands_client, hard_rules, run_temp, terminal_policy as tp, tool_outputs
from tests.server.test_file_tools import ws  # noqa: F401 — fixture

HOME_SPELLINGS = [
    'sqlite3 "$HOME/Library/Application Support/Arslan/arslan.db" .tables',
    "sqlite3 ~/Library/Application\\ Support/Arslan/arslan.db 'select 1'",
    "cat ~/Library/'Application Support'/Arslan/agent_skills.json",
    "ls ${HOME}/library/application\\ support/arslan",
    "cp ~/Library/Application\\ Support/Arslan/arslan.db /tmp/x.db",
    "bash -c 'cat ~/Library/Application\\ Support/Arslan/arslan.db'",
    "ls ~/.arslan",
    "ls ~/Library/Application\\ Support/Arslan\\ Hands",
]


@pytest.fixture(autouse=True)
def _folders(tmp_path, monkeypatch):
    home = tmp_path / "user"
    (home / "Library" / "Application Support" / "Arslan").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    # Hands' folder is read from the account database, not $HOME: put it under the stand-in home too.
    monkeypatch.setattr(hands_client, "folder", lambda: home / "Library" / "Application Support" / "Arslan Hands")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    tool_outputs.conversation.set(None)


@pytest.mark.parametrize("command", HOME_SPELLINGS)
@pytest.mark.parametrize("outside", [False, True])
def test_a_command_naming_arslans_data_folder_is_refused(command, outside):
    verdict = tp.assess(command, outside=outside)
    assert (verdict.level, verdict.rule) == ("forbid", tp.ARSLAN_STORE), verdict
    assert "find_capability" in verdict.reason and "read_file" in verdict.reason


def test_the_data_folder_arslan_runs_from_is_refused_by_its_own_path(tmp_path):
    """The list is the kernel's: `ARSLAN_DATA_DIR` moves the data folder, and the rule follows it."""
    assert tmp_path / "data" in [p.parent if p.name != "data" else p for p in command_sandbox.arslan_protected()] \
        or (tmp_path / "data").resolve() in command_sandbox.arslan_protected()
    assert tp.assess(f"ls {(tmp_path / 'data').resolve()}/tool_outputs").rule == tp.ARSLAN_STORE


@pytest.mark.parametrize("command", [
    "ls ~/Library/Application\\ Support/ArslanX", "ls ~/Library/Application\\ Support", "cat notes/arslan.db",
    "grep -r arslan.db server/", "ls ~/.arslanrc", "echo Arslan",
])
def test_a_near_miss_is_not_refused(command):
    assert tp.assess(command).rule != tp.ARSLAN_STORE


@pytest.mark.parametrize("command", [
    "ls ~user/Library/Application\\ Support/Arslan",             # ~<login> (the stand-in home is named `user`)
    "cp x.db y$HOME/Library/Application\\ Support/Arslan/x",       # $HOME glued to what comes before it
    "cat a${HOME}/.arslan/x",
    "ls ~//Library/Application\\ Support//Arslan",                 # a doubled /
    "ls ~/./Library/./Application\\ Support/Arslan",              # /./
    "ls ~/Desktop/../Library/Application\\ Support/Arslan",        # <name>/..
])
def test_the_spellings_round_1_found_are_refused(command):
    """#1019 review, M2."""
    assert tp.assess(command).rule == tp.ARSLAN_STORE, command


def test_an_absolute_home_path_with_an_escaped_space_is_refused(tmp_path):
    """#1019 review round 2, M1: the way shell completion writes it. `_forms`' normalized form folds the home and turns
    the escaped space into `/`, so the rule takes the escapes off itself."""
    home = str(tmp_path / "user")
    store = f"{home}/Library/Application\\ Support/Arslan"
    for command in (f"sqlite3 {store}/arslan.db .tables", f"cp {store}/arslan.db /tmp/x", f"ls {store}",
                    f"bash -c 'ls {store}'", f"echo x > {store}/arslan.db", f"ls {home}/.ars\\lan",
                    f"ls {home}/Library/Application\\ Support/Arslan\\ Hands"):
        for outside in (False, True):
            assert tp.assess(command, outside=outside).rule == tp.ARSLAN_STORE, (command, outside)


@pytest.mark.parametrize("command", [
    "ls ~USER/Library/Application\\ Support/Arslan",             # ~<login> in another case (bash on the Mac)
    "ls ~/Library/.hidden/../Application\\ Support/Arslan",      # .. after a name that starts with a dot
    "cat a.txt >~/.arslan/x",                                     # ~ right after a redirection
])
def test_the_spellings_round_2_found_are_refused(command):
    """#1019 review round 2, M3."""
    assert tp.assess(command).rule == tp.ARSLAN_STORE, command


@pytest.mark.parametrize("command", [
    "ls ~/Library/Application\\ Support/Arslan\\ Backup",
    "cp a.txt ~/Library/'Application Support/Arslan Notes'/a.txt",
    'ls "$HOME/.arslan old"',
    "ls ~/'.arslan 2'",
])
@pytest.mark.parametrize("outside", [False, True])
def test_a_sibling_folder_whose_name_starts_like_it_is_not_refused(command, outside):
    """Audit P1-1: a name with a space in it is one word, so `Arslan Backup` is the user's own folder, not Arslan's."""
    assert tp.assess(command, outside=outside).rule != tp.ARSLAN_STORE, command


@pytest.mark.parametrize("command", [
    'cat "~/Library/Application Support/Arslan/x"',
    'ls "$HOME/Library/Application Support/Arslan" x',
    "ls ~/Library/Application\\ Support/Arslan Backup",           # two words: Arslan's folder, then `Backup`
    "bash -c 'ls ~/Library/Application\\ Support/Arslan x'",
    "cat ~/.arslan/a;ls",
    "echo `ls ~/.arslan`",
])
def test_the_folder_itself_is_still_refused_beside_other_words(command):
    """Audit P1-1: the per-word match still refuses the folder, quoted, as a script's argument or before a `;`."""
    assert tp.assess(command).rule == tp.ARSLAN_STORE, command


@pytest.mark.parametrize("command", [
    "cp -R ~/Library/Application\\ Support/Arslan /tmp/x  # don't",
    "tar czf /tmp/a.tgz ~/.arslan notes.txt # it's a backup",
    "mv ~/Library/Application\\ Support/Arslan\\ Hands /tmp/h # the user's",
    'chmod -R 700 ~/.arslan x # a "quote',
    "du -sh ~/.arslan ~/x\n# what's this",
    "cp -R ~/.arslan /tmp/x # ends in \\",
])
@pytest.mark.parametrize("outside", [False, True])
def test_a_text_the_shell_cant_split_still_refuses_the_folder(command, outside):
    """#1019 review round 3, must-fix 1: an odd quote or a trailing backslash in a `#` comment makes the split fail;
    the form is then read whole, a blank ending a path, as before the word-by-word match."""
    assert tp.assess(command, outside=outside).rule == tp.ARSLAN_STORE, command


@pytest.mark.parametrize("command", [
    "# it's the backup\ncp -R ~/.arslan /tmp/b\n# that's all",                 # quote marks pairing across comments
    'echo "size: $(du -sh ~/Library/Application\\ Support/Arslan x)"',        # a blank inside "$( … )"
])
@pytest.mark.parametrize("outside", [False, True])
def test_where_the_shell_reads_words_otherwise_the_form_is_read_whole(command, outside):
    """#1019 review round 4: a `#` comment, a backtick, `$(`, `<<` or `$'` and the form is read whole, a blank ending a
    path, as at `1012aebe8`."""
    assert tp.assess(command, outside=outside).rule == tp.ARSLAN_STORE, command


@pytest.mark.parametrize("command", [
    "cp ~/.arslan/'.. x'/../secret_key /tmp/k",                                # a folder named `.. x` inside it
    "ls ~/Library/'Application Support/Arslan Backup'/../Arslan",              # a spaced sibling, then `..` back
])
def test_the_dot_dot_fold_reads_a_blank_as_part_of_a_name(command):
    """#1019 review round 3, must-fix 2: inside one word a blank is part of a name, both ways."""
    assert tp.assess(command).rule == tp.ARSLAN_STORE, command


def test_two_spellings_the_review_pinned():
    """#1019 review round 3, later 1: `~` right after `>` inside a quoted script (mutant A5), and the long s, which
    the Mac's case-insensitive disk reads as `s` (mutant B5)."""
    assert tp.assess("""osascript -e 'do shell script "echo x >~/.arslan/x"'""").rule == tp.ARSLAN_STORE
    assert tp.assess("ls ~/.ar\u017flan").rule == tp.ARSLAN_STORE


def test_a_home_folder_that_is_a_link_is_read_by_either_name(tmp_path, monkeypatch):
    """The list holds real paths; `~` spells the link's. Both names of the same folder are refused."""
    (tmp_path / "linked").symlink_to(tmp_path / "user")
    monkeypatch.setenv("HOME", str(tmp_path / "linked"))
    assert all(str(p).startswith(str((tmp_path / "user").resolve())) or "data" in str(p)
               or "Arslan Hands" in str(p) for p in command_sandbox.arslan_protected())
    for command in ("ls ~/.arslan", f"ls {(tmp_path / 'user').resolve()}/.arslan", f"ls {tmp_path / 'linked'}/.arslan"):
        assert tp.assess(command).rule == tp.ARSLAN_STORE, command


def test_hands_folder_is_refused_by_its_own_path(tmp_path, monkeypatch):
    """#1019 review, M3: a Hands folder that no other entry of the list holds, so only its own entry refuses it."""
    hands = tmp_path / "elsewhere" / "zz-hands"
    hands.mkdir(parents=True)
    monkeypatch.setattr(hands_client, "folder", lambda: hands)
    assert tp.assess(f"ls {hands}/token").rule == tp.ARSLAN_STORE
    assert tp.assess(f"ls {hands.parent}/zz-other").rule != tp.ARSLAN_STORE


def test_a_backslash_inside_a_name_is_read_through(tmp_path):
    """#1019 review, M3: `_forms`' normalized form takes the escape off, so the rule needs no pass of its own."""
    for command in ("ls ~/.ars\\lan", "ls ~/.ars\\\nlan", "bash -c 'ls ~/.ars\\lan'"):
        assert tp.assess(command).rule == tp.ARSLAN_STORE, command


def test_a_saved_copy_this_conversation_was_given_stays_readable_by_a_command():
    """The kernel's one exception: the copies this conversation was given, file by file; another conversation's,
    or the outputs folder itself, stays refused."""
    tool_outputs.conversation.set("c1")
    path = tool_outputs.save("line\n" * 3, label="command")
    assert tp.assess(f"cat {path}").level == "run"
    assert tp.assess(f"wc -l '{path}'").level == "run"
    assert tp.assess(f"ls {path.parent}").rule == tp.ARSLAN_STORE
    assert tp.assess(f"cat {path}x").rule == tp.ARSLAN_STORE
    # #1019 review, M1: the kernel lets a command read that file and nothing else, so only a reader of it, by name.
    for command in (f": > {path}", f"echo x >> {path}", f"cat a.txt >{path}", f"mv {path} /tmp/x",
                    f"chmod 600 {path}", f"truncate -s 0 {path}", f"sed -i '' 1d {path}", f"cat {path}/x",
                    f"cat {path} && rm {path}"):
        assert tp.assess(command).rule == tp.ARSLAN_STORE, command
    # #1019 review round 2, M2: every mention must be a read; xxd writes its second operand.
    for command in (f"cat {path} && dd if=/dev/zero of={path}", f"cat {path}; sort -o{path} a.txt",
                    f"head {path} | tee --output-error=warn {path}", f"cat < {path}; dd of={path}",
                    f"xxd a.bin {path}", f"cat {path} > x; curl --output={path} https://example.invalid"):
        assert tp.assess(command).rule == tp.ARSLAN_STORE, command
    assert tp.assess(f"wc -l < {path}").level == "run"
    assert tp.assess(f"cat {path} {path}").level == "run"
    tool_outputs.conversation.set("c2")
    assert tp.assess(f"cat {path}").rule == tp.ARSLAN_STORE


def test_a_saved_copy_under_a_folder_name_with_a_space_stays_readable(tmp_path, monkeypatch):
    """Arslan's data folder is under Application Support, so a real copy's path has a space in it."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "Application Support" / "data"))
    tool_outputs.conversation.set("c1")
    path = tool_outputs.save("x\n", label="command")
    assert " " in str(path)
    assert tp.assess(f"cat '{path}'").level == "run"
    assert tp.assess(f'head -n 5 "{path}"').level == "run"
    assert tp.assess("cat " + str(path).replace(" ", "\\ ")).level == "run"          # the escaped space
    assert tp.assess(f"wc -l < '{path}'").level == "run"
    assert tp.assess(f"rm '{path}'").rule == tp.ARSLAN_STORE


async def test_read_file_still_reads_a_saved_tool_output(ws):  # noqa: F811
    path = tool_outputs.save("".join(f"line {i}\n" for i in range(5)), label="command")
    page = await file_tools.ReadFileExecutor().execute({"path": str(path)})
    assert page["ok"] and page["content"].startswith("line 0\n")


def test_a_skills_script_still_loads_and_runs_from_the_skills_folder(tmp_path):
    """A skill's script is read by Arslan itself (run_python), never named in a command, so this rule is not on its
    path; a command that runs one from the skills folder is not refused by it either."""
    folder = tmp_path / "data" / "skill_scripts" / "zz-skill"
    folder.mkdir(parents=True)
    (folder / "run.py").write_text("print('ok')\n", encoding="utf-8")
    loaded = executors.RunPythonExecutor._load_skill_script("zz-skill/run.py")
    assert isinstance(loaded, tuple) and loaded[0] == "print('ok')\n", loaded
    assert tp.assess("python3 ~/.agents/skills/zz-skill/scripts/run.py").rule != tp.ARSLAN_STORE


def test_each_runs_temporary_folder_is_not_refused():
    folder = run_temp.folder(7)
    assert not any(folder == p or p in folder.parents for p in command_sandbox.arslan_protected())
    for command in (f"ls {folder}", f"cd {folder} && python3 x.py", 'cat "$TMPDIR/out.txt"'):
        assert tp.assess(command).rule != tp.ARSLAN_STORE, command


async def test_the_gate_refuses_it_before_any_card_with_a_way_forward():
    cards, frames = [], []

    async def card(*_args, **_own):
        cards.append(_args)
        return True
    turn = ToolTurn(resolve_tools=None, emit=frames.append, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=card, conversation_id="c1")
    result = await command_gate.check(
        "run_command", {"command": HOME_SPELLINGS[0], "outside_sandbox": True, "why": "add a server"}, turn)
    assert result["ok"] is False and result["error"].startswith("Arslan never runs this: names Arslan's")
    assert "propose_capability" in result["error"] and cards == [] and frames == []


def test_it_is_a_hard_rule_held_by_the_parser():
    row = next(r for r in hard_rules.DIRECT if r.id == tp.ARSLAN_STORE)
    assert (row.category, row.layer, row.rules) == ("forbid", "parser", frozenset({tp.ARSLAN_STORE}))
