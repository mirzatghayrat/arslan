"""The protected places at home (`command_sandbox.HOME_PROTECTED`) under the real commands profile: each is refused, with a
project and with home as the work folder; a place that opens is written with its own lift and with no other; one that
never opens stays closed whatever is lifted."""
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, execution_context, run_later, run_temp, terminal_exec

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
    steps = ("echo 1 > {p} && echo 2 >> {p} && echo 3 | tee -a {p}", "echo new > a && cp a {p}", "echo moved > b && mv b {p}",
             "chmod 600 {p}")
    for step in steps:
        result = await _run(step.format(p=place), home / "project", [place])
        assert result["ok"], (step, result)
    assert place.read_text() == "moved\n"
    for step in (f"echo x > '{place}.new'", f"ln '{home / '.zshrc'}' hard"):         # beside it; a second name for one
        assert not (await _run(step, home / "project", [place, home / ".zshrc"]))["ok"], step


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
    note = (await _run(f"python3 -c \"open('{home}/.curlrc', 'a')\"", home))["note"]
    assert "~/.curlrc is held" in note and "their click opens it" in note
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
