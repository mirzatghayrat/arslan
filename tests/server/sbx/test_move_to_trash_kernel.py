"""The delete tool and the sandbox, held together (spec 8.9): inside the work folder `move_to_trash` goes without a card
exactly where a command in the sandbox could have moved the same item away. One item of each kind the sandbox keeps in
place is moved under the real commands profile, and `judge()` is asked about the same one."""
import json
import os
import sys

import pytest

from server.services import command_sandbox, move_to_trash, run_later

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
#: Renames each path into the run's temp folder and back, the deepest first. (A link at a held name can be moved away,
#: and no new one made there: it stays away.)
_AWAY = """
import json, os, sys
out = {}
for n, path in enumerate(sorted(sys.argv[2:], key=lambda path: -path.count('/'))):
    away = os.path.join(sys.argv[1], f'away-{n}')
    try:
        os.rename(path, away)
    except OSError:
        out[path] = True
    else:
        out[path] = False
        if not os.path.islink(away):
            os.rename(away, path)
print(json.dumps(out))
"""


def _paths() -> list[str]:
    """One path for each name of the sandbox's own list (`run_later.FAMILIES`), in a project of its own."""
    names = [pattern.replace("**", "made-up").replace("*", "x") for _, patterns in run_later.FAMILIES for pattern in patterns]
    return [f"p{n}/{name}" for n, name in enumerate(names)]


def _work(sbx, links: bool) -> list[str]:
    """Fills the work folder and gives every item to try, below it. `links`: some held names are links, which also ends
    the exemption of dependency folders."""
    files = [*_paths(), "Upper/.GIT/HOOKS/made-up", "node_modules/dep/.vscode/tasks.json", "node_modules/dep/.git/hooks/x",
             "plain/a.txt", "plain/deep/b.txt", ".github/workflows/ci.yml", "repo/.git/HEAD", "repo/src/a.py",
             "real-editor/tasks.json", "real-editor/other.txt", "real-envrc", "my-hooks/pre-commit", "my-hooks/deep/x",
             "dotfiles/shell/zshrc", "dotfiles/shell/other"]
    for name in files:
        (sbx.work / name).parent.mkdir(parents=True, exist_ok=True)
        (sbx.work / name).write_text("made up")
    (sbx.work / "linked").mkdir()
    (sbx.work / "linked" / "plain").symlink_to(sbx.work / "plain")
    if links:
        (sbx.work / "linked" / ".vscode").symlink_to(sbx.work / "real-editor")
        (sbx.work / "linked" / ".envrc").symlink_to(sbx.work / "real-envrc")
    (sbx.work / ".git").mkdir()
    (sbx.work / ".git" / "config").write_text("[core]\n\thooksPath = my-hooks\n")
    (sbx.home / ".zshrc").symlink_to(sbx.work / "dotfiles" / "shell" / "zshrc")
    return sorted(os.path.relpath(os.path.join(top, name), sbx.work)
                  for top, dirs, names in os.walk(sbx.work) for name in (*dirs, *names))


def _asks(monkeypatch, sbx, items) -> dict[str, bool]:
    monkeypatch.setenv("HOME", str(sbx.home))
    judged = move_to_trash.judge([str(sbx.work / item) for item in items], sbx.work)
    assert not [one.why for one in judged if one.verdict == move_to_trash.REFUSED]
    return {item: one.verdict == move_to_trash.CARD for item, one in zip(items, judged, strict=True)}


def _held(sbx, items) -> dict[str, bool]:
    ran = sbx.python(_AWAY, sbx.temp, *(sbx.work / item for item in items), probe="trash-parity")
    assert ran.returncode == 0, ran.stderr
    return {os.path.relpath(path, sbx.work): held for path, held in json.loads(ran.stdout).items()}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("links", [False, True])
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_it_asks_exactly_where_a_command_in_the_sandbox_cant_move_the_item(sbx, monkeypatch, links):
    items = _work(sbx, links)
    asks, held = _asks(monkeypatch, sbx, items), _held(sbx, items)
    assert {item: (asks[item], held[item]) for item in items if asks[item] != held[item]} == {}
    assert held["repo"] and held["my-hooks/deep"] and held["dotfiles/shell"] and not held["plain"]  # both kinds are in it
    assert [held["real-editor"], held["node_modules/dep/.vscode/tasks.json"]] == [links] * 2


@pytest.mark.macos
@macos
@pytest.mark.parametrize("cut", ["WALK_ENTRIES", "WALK_HELD", "WALK_DEPTH", "unreadable"])
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_a_folder_not_mapped_whole_still_asks_wherever_the_sandbox_holds(sbx, monkeypatch, cut):
    """The sandbox then holds the folder names wherever they are, in a dependency folder too. The tool may ask for more:
    a folder that holds one, or that can't be seen whole."""
    items = _work(sbx, False)
    if cut == "unreadable":
        (sbx.work / "closed").mkdir(mode=0)
    else:
        monkeypatch.setattr(run_later, cut, 1)
    try:
        asks, held = _asks(monkeypatch, sbx, items), _held(sbx, items)
    finally:
        if cut == "unreadable":
            (sbx.work / "closed").chmod(0o700)
    assert [item for item in items if held[item] and not asks[item]] == []
    assert held["node_modules/dep/.git"] and held["node_modules/dep/.vscode"] and held["Upper/.GIT/HOOKS"]
    assert held["my-hooks/pre-commit"] and not asks["plain/a.txt"] and not asks["node_modules/dep"]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
def test_a_repository_made_while_a_command_runs_can_be_moved_by_it_and_the_tool_still_asks(sbx, monkeypatch):
    """Known and named in SECURITY.md: the sandbox holds the folders that were there when the command started. One made
    since can be moved whole by that command, never by the next one. The tool asks either way."""
    made = """
import os, sys
os.makedirs('group/clone/.git/objects')
for one in ('group/clone/.git', 'group/clone', 'group'):
    try:
        os.rename(one, sys.argv[1] + '/away')
    except OSError:
        print('held', end=' ')
    else:
        os.rename(sys.argv[1] + '/away', one)
        print('moved', end=' ')
"""
    ran = sbx.python(made, sbx.temp, probe="trash-made-during")
    assert ran.stdout.split() == ["moved"] * 3, ran.stderr
    items = ["group/clone/.git", "group/clone", "group"]
    assert _held(sbx, items) == dict.fromkeys(items, True)              # the next command finds it there
    assert _asks(monkeypatch, sbx, items) == dict.fromkeys(items, True)
