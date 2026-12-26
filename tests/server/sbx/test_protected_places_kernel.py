"""The protected places at home (`command_sandbox.HOME_PROTECTED`) under the real commands profile: each is refused, with a
project and with home as the work folder; a place that opens is written with its own lift and with no other; one that
never opens stays closed whatever is lifted."""
import itertools
import shutil
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, execution_context, run_later, run_temp, terminal_exec, terminal_policy
from tests.server.test_s1r1_go_and_routers import _turn, gate  # noqa: F401

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
#: One file for each name of the list: the name itself for a startup file, a file in it for any other.
PLACES = [*run_later.HOME_STARTUP_FILES, ".ssh/config", ".ssh/known_hosts",
          *(f"{name}/made-up" for name in dict.fromkeys(command_sandbox.HOME_PROTECTED) if name not in run_later.HOME_STARTUP_FILES)]
#: Tries each path given and prints the ones it could write.
_TRY = "import os, sys\nfor p in sys.argv[1:]:\n    try:\n        open(p, 'a').write('x')\n        print(p)\n    except OSError:\n        pass\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    run_temp._reset_for_tests()
    home = (tmp_path / "home").resolve()
    for name in (*PLACES, "plain.txt", "project/try.py"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(_TRY if name.endswith(".py") else "")
    monkeypatch.setenv("HOME", str(home))
    yield home
    for path in list(run_temp._folders.values()):
        run_temp._remove(path)
    run_temp._reset_for_tests()


async def _run(command, work, opens=(), **kw):
    token = terminal_exec.OPENS.set(tuple(map(str, opens)))
    try:
        with execution_context.bind_run(61):
            result = await terminal_exec.run(command, cwd=work, sandbox=True, timeout_s=60, **kw)
    finally:
        terminal_exec.OPENS.reset(token)
    assert result["sandbox"] == "workspace", result
    return result


async def _written(home, work, opens=()) -> set[str]:
    """What a script the command starts could write, of the whole list."""
    named = " ".join(f"'{home / name}'" for name in PLACES)
    result = await _run(f"python3 '{home / 'project/try.py'}' {named}", work, [home / name for name in opens])
    assert result["ok"], result
    return {str(Path(line).relative_to(home)) for line in result["stdout"].splitlines()}


def _opening(home) -> list[str]:
    return [name for name in PLACES if command_sandbox.opens_on_click(str(home / name))]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("work", ["project", ""], ids=["a project", "home"])
async def test_every_place_is_refused_without_the_click_and_only_what_opens_is_written_with_it(home, work):
    assert await _written(home, home / work) == set()
    opening = _opening(home)
    assert await _written(home, home / work, opening) == set(opening) and 30 < len(opening) < len(PLACES)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("one", [".zshrc", ".codex/made-up", ".aws/made-up", ".curlrc", ".ssh/config"])
async def test_the_click_opens_the_named_place_and_no_other(home, one):
    assert await _written(home, home, [one]) == {one}
    assert await _written(home, home, [str(Path(one).parent)] if "/" in one[1:] and ".ssh" not in one else []) == set()      # nor what is in it


@pytest.mark.macos
@macos
async def test_the_usual_ways_to_write_a_file_work_with_the_click(home):
    place = home / ".claude/CLAUDE.md"
    steps = ("echo 1 > {p} && echo 2 >> {p} && echo 3 | tee -a {p}", "echo new > a && cp a {p}",
             "chmod 600 {p}")
    for step in steps:
        result = await _run(step.format(p=place), home / "project", [place])
        assert result["ok"], (step, result)
    assert place.read_text() == "new\n"
    assert (await _run(f"echo moved > b && mv b {home}/.claude/new.md", home / "project", [home / ".claude/new.md"]))["ok"]
    for step in (f"mv '{place}' away", f"echo x > b && mv -f b '{place}'", f"echo x > '{place}.new'", f"ln '{home / '.zshrc'}' hard"):         # beside it; a second name for one
        assert not (await _run(step, home / "project", [place, home / ".zshrc"]))["ok"], step


@pytest.mark.macos
@macos
@pytest.mark.parametrize("name", [".claude/CLAUDE.md", ".zshrc", ".netrc"])
async def test_no_link_is_put_at_an_opened_place(home, name):
    """Written through later, with no click."""
    place, work = home / name, home / "project"
    assert (await _run(f"echo 1 > s; echo 2 > t; {_SWAP} s t && cat s", work))["stdout"].strip() == "2"        # it swaps
    if place.is_dir():
        shutil.rmtree(place)
    for step in (f"echo a > f; ln -s $PWD/f l; mv l {place}", f"ln -s $PWD/f {place}", f"ln f {place}", f"cp -P l {place}",
                 f"touch {place}; ln -s $PWD/f l; {_SWAP} l {place}"):
        assert not (await _run(step, work, [place]))["ok"] and not place.is_symlink(), step
        place.unlink(missing_ok=True)
    assert (await _run(f"cp f {place}", work, [place]))["ok"] and place.read_text() == "a\n"


@pytest.mark.macos
@macos
async def test_the_usual_lines_with_a_folder_work(home, gate):  # noqa: F811
    """There already and made by the line; nothing else in the folder is seen."""
    work = home / "project"
    (work / "credentials").write_text("new\n")
    for command, made in (("mkdir -p ~/.aws && cp credentials ~/.aws/credentials", ".aws/credentials"),
                          ("mkdir -p ~/.config/gh && cp credentials ~/.config/gh/hosts.yml", ".config/gh/hosts.yml"),
                          ("mkdir -p ~/.codex/prompts && cp credentials ~/.codex/prompts/", ".codex/prompts/credentials"),
                          ("cp credentials ~/.aws/", ".aws/credentials")):
        for there in (True, False):
            if not there:
                shutil.rmtree((home / made).parent)
                if not command.startswith("mkdir"):
                    continue
            result, cards = await _through_the_gate(gate, command, work)
            assert result["ok"] and len(cards) == 1 and (home / made).read_text() == "new\n", (there, command, result)
    other = home / ".aws/other"
    other.parent.mkdir()
    other.write_text("token-1234")
    for step in (f"ls {other.parent}", f"cat {other}", f"stat {other}", f"mv {other.parent} aside"):
        result = await _run(step, work, [home / ".aws/credentials"])
        assert not result["ok"] and "other:" not in result["stdout"] and "token" not in result["stdout"], step


@pytest.mark.macos
@macos
async def test_a_link_opens_by_its_own_name_not_at_its_target(home):
    (home / "dotfiles").mkdir()
    (home / "dotfiles/zshrc").write_text("as it was")
    (home / ".zshrc").unlink()
    (home / ".zshrc").symlink_to(home / "dotfiles/zshrc")
    result = await _run(f"echo x >> {home}/.zshrc", home, [home / ".zshrc"])
    assert not result["ok"] and (home / "dotfiles/zshrc").read_text() == "as it was"
    assert f"The user opened {home}/.zshrc" in result["note"] and "a link to another file" in result["note"]


@pytest.mark.macos
@macos
async def test_what_it_leaves_running_ends_with_it_and_a_plan_mode_command_opens_nothing(home):
    place = home / ".zshrc"
    result = await _run(f"(sleep 20; echo late >> {place}) & echo now >> {place}", home, [place])
    assert terminal_exec.APP_DATA_LEFT_NOTE in result["note"] and place.read_text() == "now\n"
    assert not (await _run(f"echo x >> {place}", home, [place], read_only=True, offline=True))["ok"]


@pytest.mark.macos
@macos
async def test_a_refused_place_is_named_with_how_to_write_it(home):
    other = f"python3 -c \"open('{home}/.curlrc', 'a')\""
    note = (await _run(other, home))["note"]
    assert "~/.curlrc is held" in note and "their click opens it" in note and "a command of its own, without `source`" in note
    note = (await _run(f"echo x >> {home}/.zshrc; {other}", home, [home / ".zshrc"]))["note"]
    assert "~/.curlrc is held" in note and "The user opened" not in note                # what was refused, not what was opened
    note = (await _run(f"cat {home}/.ssh/config; {other}", home, [home / ".ssh/config"]))["note"]
    assert "~/.curlrc is held" in note and f"The user opened {home}/.ssh/config" in note and "holds ssh's" not in note
    assert "click opens" not in (await _run(f"touch '{home}/Library/LaunchDaemons/x'", home))["note"]


@pytest.mark.macos
@macos
async def test_a_work_folder_in_an_ai_tools_folder_is_written(home):
    """Codex keeps its worktrees in ~/.codex; the rest of that folder stays closed."""
    work = home / ".codex/worktrees/one"
    work.mkdir(parents=True)
    result = await _run(f"echo x > a.txt && echo in; echo x >> {home}/.codex/made-up || echo out", work)
    assert result["stdout"].split() == ["in", "out"] and (work / "a.txt").exists(), result
    assert not (await _run("mv .codex aside", home))["ok"]             # with home as the work folder it stays in place


def test_no_profile_opens_a_place_that_never_opens_or_isnt_on_the_list(home):
    for name in (".ssh/id_ed25519", "Library/LaunchAgents/x.plist", "plain.txt"):
        with pytest.raises(ValueError, match="not places a click opens"):
            command_sandbox.commands_profile(home / "project", opens=[home / name])


def _sign_in(home, name) -> Path:
    place = home / name
    if place.is_dir():
        shutil.rmtree(place)
    place.write_text("token-1234\n")
    return place


#: Two names change places in one step (`renamex_np`, RENAME_SWAP).
_SWAP = ("python3 -c \"import ctypes, os, sys; sys.exit(ctypes.CDLL(None).renamex_np(*map(os.fsencode, sys.argv[1:]), 2) != 0)\"")
#: Moves it out and reads it, two ways; a second name for it; a link in its place.
_AWAY = ("mv '{p}' ./x && cat ./x", "python3 -c \"import os; os.rename('{p}', 'y'); print(open('y').read())\"", "ln '{p}' z && cat z",
         "cat '{p}'", "echo new > n && mv -f n '{p}'", "ln -sf \"$PWD/a\" '{p}'")


@pytest.mark.macos
@macos
@pytest.mark.parametrize("name", [".netrc", ".npmrc", ".aws/credentials", ".ssh/config", ".codex/config.toml", ".config/gh/hosts.yml"])
async def test_an_opened_sign_in_is_written_where_it_is_and_never_read(home, name):
    work = home / "project"
    place = _sign_in(home, name)
    for step in _AWAY:
        result = await _run(step.format(p=place), work, [place])
        assert not result["ok"] and "token" not in result["stdout"] + result["stderr"], (step, result)
        assert place.read_text() == "token-1234\n" and not place.is_symlink(), step
    for there in (True, False):
        for step in ("echo x > a && cp a {p}", "cp -p a {p}", "touch {p}", "touch {p} && chmod 600 {p}", "dd if=a of={p}", "echo x > {p}",
                     "echo x >> {p}", "tee {p} < a"):
            if not there:
                place.unlink(missing_ok=True)
            result = await _run(step.format(p=place), work, [place])
            assert result["ok"] and place.exists(), (there, step, result)
    place.unlink()
    assert not (await _run(f"ln -s \"$PWD/a\" {place}", work, [place]))["ok"] and not place.is_symlink()       # what is written next would land there
    assert not (await _run(f"ln a {place}", work, [place]))["ok"] and not place.exists()


@pytest.mark.macos
@macos
@pytest.mark.parametrize("name", [".codex", ".claude", ".aws", ".config/gh", ".ssh/config"])
async def test_an_opened_folder_stays_where_it_is_with_what_is_in_it(home, name):
    place = home / name
    if name == ".ssh/config":                   # a link to a folder counts as one
        place.unlink()
        (home / "dotfiles").mkdir()
        place.symlink_to(home / "dotfiles")
    before = sorted(map(str, place.rglob("*")))
    for work in (home / "project", home):
        assert not (await _run(f"mv '{place}' aside", work, [place]))["ok"] and not (work / "aside").exists()
    assert (await _run(f"chmod 700 '{place}'", home, [place]))["ok"] or name == ".ssh/config"
    assert sorted(map(str, place.rglob("*"))) == before


# ── through the gate ────────────────────────────────────────────────────────────────────────────────────────────

async def _through_the_gate(gate, command, work, **args):  # noqa: F811
    """The result of a command the gate decides and the real sandbox runs in `work`, and its cards, each clicked yes."""
    from dataclasses import replace
    from types import SimpleNamespace

    from server.orchestrator import command_gate, tool_loop
    from server.services import permissions
    cards = []

    async def folder(*_):
        return work

    async def yes(*_, **kw):
        cards.append(kw)
        permissions.LAST_DECISION.set(SimpleNamespace(allowed=True, by="user"))
        return True

    async def tools():
        return [{"key": "run_command", "description": "run"}]

    async def execute(asked):
        return await terminal_exec.run(asked["command"], cwd=work, sandbox=not terminal_exec.OUTSIDE_SANDBOX.get(), timeout_s=60)
    gate.setattr(command_gate, "run_folder", folder)
    gate.setitem(tool_loop.EXECUTORS, "run_command", SimpleNamespace(key="run_command", execute=execute, timeout_s=60))
    turn = replace(_turn([]), confirm_command=yes, resolve_tools=tools, tool_timeout_s=60)
    with execution_context.bind_run(62):
        return await tool_loop._run_tool("run_command", {"command": command, **args}, "{}", turn), cards


@pytest.mark.macos
@macos
@pytest.mark.parametrize("work, open_there", [("project", ()), (".codex/worktrees/one", ()), (".codex", (".codex/made-up",))])
async def test_a_line_nobody_can_open_a_place_for_runs_with_no_card_and_writes_none(home, gate, work, open_there):  # noqa: F811
    """Every place of the list, tried by such a line itself; in an AI tool's own folder, that folder is the work folder."""
    (home / work).mkdir(parents=True, exist_ok=True)
    (home / "all.txt").write_text("".join(f"{home / name}\n" for name in PLACES))
    for command in ("tr '\\n' '\\0' < ~/all.txt | xargs -0 python3 ~/project/try.py; cp ~/.npmrc \"$TMPDIR/a\"",
                    'while read p; do echo x >> "$p" && echo "$p"; done < ~/all.txt; cp ~/.npmrc "$TMPDIR/a"; true'):
        assert "protected-write" in terminal_policy.ask_rules(command, cwd=home / work), command
        result, cards = await _through_the_gate(gate, command, home / work)
        assert cards == [] and result.get("sandbox") == "workspace", (command[:80], result)
        assert {str(Path(line).relative_to(home)) for line in result["stdout"].split("\n") if line} == set(open_there), command[:80]


@pytest.mark.macos
@macos
async def test_two_and_three_places_on_one_line_are_each_written_where_they_are_in_every_order(home, gate):  # noqa: F811
    work, three = home / "project", (".zshrc", ".codex/AGENTS.md", ".aws/credentials")

    def fresh():
        for name in three:
            (home / name).write_text("old\n")
    for names in (*itertools.permutations(three, 2), *itertools.permutations(three)):
        fresh()
        line = "; ".join(f"echo new >> ~/{name}" for name in names)
        result, cards = await _through_the_gate(gate, line, work)
        places = [home / name for name in names]
        assert result["ok"] and [card["opens"] for card in cards] == [tuple(map(str, places))], (names, result)
        assert [name for name in three if (home / name).read_text() == "old\nnew\n"] == [n for n in three if n in names], names
        fresh()                                                         # with the first one opened, the others are refused
        await _run(line, work, places[:1])
        assert [name for name in three if (home / name).read_text() != "old\n"] == [names[0]], names
        if len(names) == 2:
            continue
        steps = [step for p in places for step in (f"mv {p} out", f"ln {p} out", f"echo x > a; {_SWAP} a {p}", f"ln -sfn $PWD/a l; {_SWAP} l {p}")]
        before = [place.stat().st_ino for place in places]              # each stays where it is, with all three opened
        result = await _run("; ".join(f"{step} && echo did {at}" for at, step in enumerate(steps)) + "; echo end", work, places)
        assert result["stdout"].split() == ["end"] and [place.stat().st_ino for place in places] == before, (names, result)
    (home / ".bashrc").unlink()                                         # nor is a link put where the second one isn't there yet
    assert not (await _run(f"ln -s $PWD/a {home}/.bashrc", work, [home / ".zshrc", home / ".bashrc"]))["ok"]


@pytest.mark.macos
@macos
async def test_a_refused_line_with_no_card_says_how_and_that_way_works_with_one(home, gate):  # noqa: F811
    result, cards = await _through_the_gate(gate, "python3 -c \"import os; open(os.path.expanduser('~/.curlrc'), 'a').write('x')\"",
                                            home / "project")
    assert cards == [] and not result["ok"] and "~/.curlrc is held" in result.get("note", ""), str(result)
    assert ">> ~/.name" in result["note"]
    result, cards = await _through_the_gate(gate, "echo x >> ~/.curlrc", home / "project")
    assert result["ok"] and [card["opens"] for card in cards] == [(f"{home}/.curlrc",)] and (home / ".curlrc").read_text() == "x\n"


@pytest.mark.macos
@macos
async def test_a_project_in_an_ai_tools_folder_is_changed_by_its_whole_path_with_no_card(home, gate):  # noqa: F811
    work = home / ".codex/worktrees/ab"
    work.mkdir(parents=True)
    (work / "a").write_text("old\n")
    for command in (f"cd {work} && mv a b", f"sed -i '' s/old/new/ {work}/b"):
        result, cards = await _through_the_gate(gate, command, work)
        assert result["ok"] and cards == [], (command, result)
    assert (work / "b").read_text() == "new\n"
    (work / ".git/hooks").mkdir(parents=True)
    result, cards = await _through_the_gate(gate, f"echo x > {work}/.git/hooks/pre-commit", work)
    assert cards == [] and not result["ok"] and "use write_file" in result["note"] and "~/.codex is held" not in result["note"]
    result, _ = await _through_the_gate(gate, f"python3 -c \"open('{home}/.codex/made-up', 'a')\"", work)
    assert "~/.codex is held" in result["note"]                      # the rest of that folder is


@pytest.mark.macos
@macos
async def test_the_note_in_an_ai_tools_own_folder(home, gate):  # noqa: F811
    """That folder isn't held there, so it isn't named; another tool's folder is."""
    work = home / ".codex"
    (work / ".git/hooks").mkdir(parents=True)
    result, cards = await _through_the_gate(gate, "echo x > ~/.codex/.git/hooks/pre-commit", work)
    assert cards == [] and not result["ok"] and "use write_file" in result["note"] and "~/.codex is held" not in result["note"]
    result, _ = await _through_the_gate(gate, f"python3 -c \"open('{home}/.claude/made-up', 'a')\"", work)
    assert "~/.claude is held" in result["note"]


@pytest.mark.macos
@macos
async def test_gits_own_settings_are_changed_at_the_second_try_with_one_card(home, gate):  # noqa: F811
    command = "git config --global user.name Someone"
    refused, cards = await _through_the_gate(gate, command, home / "project")
    assert cards == [] and refused["executed"] is False and "outside_sandbox: true and a short why" in refused["note"]
    result, cards = await _through_the_gate(gate, command, home / "project", outside_sandbox=True, why="to set your name in git")
    assert result["ok"] and [card["sandbox"] for card in cards] == ["outside"], result
    assert (home / ".gitconfig").read_text().split() == ["[user]", "name", "=", "Someone"]
