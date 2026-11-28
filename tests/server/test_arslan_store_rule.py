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
from server.services import command_sandbox, hard_rules, run_temp, terminal_policy as tp, tool_outputs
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


def test_a_saved_copy_this_conversation_was_given_stays_readable_by_a_command():
    """The kernel's one exception: the copies this conversation was given, file by file; another conversation's,
    or the outputs folder itself, stays refused."""
    tool_outputs.conversation.set("c1")
    path = tool_outputs.save("line\n" * 3, label="command")
    assert tp.assess(f"cat {path}").level == "run"
    assert tp.assess(f"wc -l '{path}'").level == "run"
    assert tp.assess(f"ls {path.parent}").rule == tp.ARSLAN_STORE
    assert tp.assess(f"cat {path}x").rule == tp.ARSLAN_STORE
    tool_outputs.conversation.set("c2")
    assert tp.assess(f"cat {path}").rule == tp.ARSLAN_STORE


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
    assert result["ok"] is False and result["error"].startswith("Arslan never runs this: reads or changes Arslan's")
    assert "propose_capability" in result["error"] and cards == [] and frames == []


def test_it_is_a_hard_rule_held_by_the_parser():
    row = next(r for r in hard_rules.DIRECT if r.id == tp.ARSLAN_STORE)
    assert (row.category, row.layer, row.rules) == ("forbid", "parser", frozenset({tp.ARSLAN_STORE}))
