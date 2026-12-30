"""v0.1.69: a yes to the git settings card is to one name, git's or another program's, and covers the commands where that
program is the only one that counts (`git_config_lift.program`). Every other command runs as it would without it."""
from __future__ import annotations

import os
import sys
import tempfile

import pytest

from server.db import session as db_session
from server.orchestrator import command_gate
from server.services import (background_tasks, command_sandbox, git_config_lift, permission_store, permissions, run_temp,
                             terminal_exec, tool_outputs)
from tests.server.test_background_tasks_1266 import CONV, _run, wired  # noqa: F401 — a fixture
from tests.server.test_hr1b_git_config import _Asker, _dispatch, _rows, gate  # noqa: F401 — a fixture
from tests.server.test_s2a3_wire import STAND_IN, unread  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, carrying, quick, results, turn  # noqa: F401 — a fixture

needs_seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                                    reason="seatbelt is macOS-only")
HINT = command_sandbox.GIT_CONFIG_HINT.strip()
FLAG = {"git_config": True, "why": f"{STAND_IN} makes a repository"}


async def _permitted(conversation: str = CONV, target: str = "*") -> None:
    """The row a yes on the card writes, in the versions before this one too."""
    async with db_session.AsyncSessionLocal() as db:
        await permission_store.add_grant(db, conversation, "", "git_config", target)
        await db.commit()


async def _no_card(*_args, **_kw):
    raise AssertionError("no card is due")


# ── the name of a command ───────────────────────────────────────────────────────────────────────────────────────────

ONE_NAME = {
    "git": ["git status", "GIT status", "env git status", "command git status", "cd a && git init", "echo $(git log)",
            "for x in a b; do git add $x; done", "git fetch && git status", "sleep 5; git fetch",
            "git status > /dev/null 2>&1", "git log | grep x | sort -rn | uniq -c | head -5", "git config user.name \"$N\"",
            "git -c user.name=x commit -m y", "git -C a rebase main", "git submodule update --init", "git grep -n x",
            "git push -u origin x", "git clone --depth 1 a b", "git rebase -i HEAD~3", "git fetch origin '+refs/heads/*:refs/remotes/origin/*'",
            "mkdir -p x && cd x && git init", "touch README.md && git init", "mkdir x; git init x", "git init -b main", "git remote add origin u", "git remote set-url origin u", "git branch -u origin/main",
            "git checkout -b x origin/x", "git switch -c x", "git push --force-with-lease", "git push -o ci.skip", "git pull --rebase",
            "git pull -X theirs", "git merge -X theirs b", "git merge --no-ff --stat -m x b", "git merge --strategy-option=ours b", "git merge -m 'a::b' b", "git grep std::string",
            "git clone https://h/x", "git clone ssh://h/x", "git clone http://h/x", "git clone file:///x/y a", "git fetch git://h/x", "git fetch ftp://h/x", "git fetch ftps://h/x", "git fetch git+ssh://h/x", "git fetch ssh+git://h/x",
            "git remote set-url origin \"https://$T@h/x\"", "git remote remove $r", "git remote rename a \"$b\"", "git --git-dir=t --git-dir=.git status", "cd \"$D\" && git status", "git clone git@h:x/y", "git remote add origin https://h/x", "git clone -j8 a b", "git grep -3 x",
            "git --git-dir=a/.git --work-tree=a status", "git --git-dir .git/ log", "git --git-dir=a/.GIT log", "git --work-tree=dist add -A", "git -C pkg status", "git fetch --all --prune", "git submodule add u lib/b", "git submodule update --init --recursive",
            "git worktree add ../x -b x", "git add . && git commit -m 'a: b' && git push -u origin main", "git add $(git ls-files -m)", "git commit -F - <<'E'\n./x.sh\nE"],
    "swift": ["cd pkg && swift build", "swift build | tail -20", "swift build 2>&1 | grep error", "swift test",
              "swift build && swift test", "command -v swift && nohup swift build", "time swift build"],
    "npm": ["npm run build", "NPM ci && npm test"], "python3 -m pytest": ["python3 -m pytest -q a"],
    "npx vite": ["npx vite", "npx -y vite build"], "npx git": ["npx git status"], "bunx vite": ["bunx vite"],
    "pnpm dlx vite": ["pnpm dlx vite"], "npm exec vite": ["npm exec -- vite"], "uvx ruff": ["uvx ruff check"],
    # it may write, or start another program: only the short list doesn't count
    "tee": ["echo x | tee .git/config"], "sort": ["sort -o .git/config x", "sort $X", "sort -ro a b"],
    "uniq": ["uniq a .git/config"], "sed": ["sed -i s/a/b/ .git/config"], "cp": ["cp a .git/config"],
    "rg": ["rg --pre ./x a"], "find": ["find . -name x"],
    "": ["ls -la", "cat a | wc -l", "cd a && pwd", "test -f a", "command -v git", "echo git"],
}
NO_NAME = [
    # two programs
    "git status && ./x.sh", "git init && npm run dev", "git status; swift build", "npm ci && npx vite",
    # it writes a file itself
    "echo '[core] fsmonitor=x' > .git/config", "git status; echo x >> .git/config", "cat a > .git/config",
    # code in the line, or read from its input
    "sh -c 'git init'", "bash -lc 'git init'", "python3 -c 'x'", "node -e x", "deno eval x", "python3 - <<'E'\nx\nE",
    "cat x | sh", "npx -c 'git init'", "npm exec -c 'git init'",
    # in a `.git`, making a folder or an empty file counts too
    "git status; touch .git/config", "git status; touch x/.GIT/config", "git status; mkdir -p x/.git/hooks", "git status; touch $X",
    "cd .git && git status && touch config", "mkdir .git/config && git status", "cd a; git status; touch .git/config",
    "git status; touch link/config",
    # it runs what its line names, or what Arslan doesn't follow
    "eval 'git init'", "source x.sh", ". x.sh", "ls | xargs git add", "find . -exec git add {} ;", "awk 'x' a",
    "xcrun git status", "uv run pytest", "/usr/bin/env git status", "./env git status", "GIT_DIR=x git status",
    "FOO=1 git status", "FOO=1; git status", "XDG_CONFIG_HOME=. git status", "CC=./x make", "env FOO=1 make", "export FOO; make",
    "for CC in ./x; do export CC; make; done", "read FOO; git status", "set -a; git status", "set -o allexport; git status",
    "PATH=. git status", "PATH=./bin git status", "env PATH=. git status", "export PATH=.; git status",
    "GIT_SSH_COMMAND=./x git fetch", "GIT_EDITOR=./x git commit", "GIT_CONFIG_GLOBAL=x git status",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.z GIT_CONFIG_VALUE_0='!./x' git z", "GIT_CONFIG_PARAMETERS=x git status",
    "trap './x.sh' EXIT; git status", "hash -p ./x git; git status", "enable -f ./x git; git status",
    "builtin eval ./x; git status", "command eval ./x; git status", "exec ./x.sh; git status", "command ./x.sh; git status",
    "git() { ./x; }; git status", "alias git=x; git status", "$G status", "git $V", "npx ./x", "npx $X",
    "tar --to-command=./x -xf a", "sort --compress-program=./x a", "sort --comp ./x a", "vim -c '!./x'",
    # where it is isn't sure
    "cd a; ./x.sh", "~/x.sh",
    # a name that would say more than one
    "npx 'vite, and nothing else,'", "npx vit\u0435", "python3 -m 'x y'",
    # git carrying a command
    "git -c alias.z='!./x' z", "git -c core.fsmonitor=./x status", "git -c core.pager=./x log", "git -c core.editor=x commit",
    "git -c core.sshCommand=./x fetch", "git -c core.hooksPath=x commit", "git --config-env=alias.z=Z z",
    "git --exec-path=./x status", "git rebase -x ./x main", "git rebase --ex ./x main", "git rebase -ix ./x main",
    "git bisect run ./x", "git submodule foreach ./x", "git submodule --quiet foreach ./x", "git filter-branch --all",
    "git rebase $(echo --exec=./x) main", "for o in --exec=./x; do git rebase $o main; done", "git rebase \"$O\" main",
    "git fetch $(echo --upload-pack=./x) .", "git -C $X z", "git -C $X status", "git submodule $X", "git submodule -$X update",
    "git --git-dir $(echo '.git -c alias.z=!./x') status", "git rebase -* main", "git rebase --ex{ec=./x,} main",
    "git merge-index ./x -a", "git remote-ext a ./x", "git send-email --to-cmd ./x a", "git bisect view a/x", "git a/x",
    "git Filter-Branch --tree-filter ./x", "git Submodule foreach ./x", "git submodule Foreach ./x", "git z", "git bisect start",
    "git rebase -s a/x main", "git cherry-pick --strategy=a/x b", "git revert --strat a/x b", "git pull --rebase -s a/x . b",
    "git merge -s x b", "git merge -qs x b", "git merge --strategy x b", "git merge --strategy=x b", "git merge \"$O\" b",
    "git clone --template=t a b", "git clone --templ t a b", "git init --template=t a", "git init --separate-git-dir=t a", "git init --sep t a",
    "git clone -4c core.hooksPath=h a b", "git clone -4u ./x a b", "git pull -4s x . b", "git grep -3O./x a", "git grep '-(O./x' -e a ')'",
    "git ls-remote x://y", "git clone x://y a", "git fetch x://y", "git pull x://y b", "git push x://y b", "git push --repo=x://y --all",
    "git ls-remote 1https://y", "git remote add -f n x::y", "git remote add -f n x://y", "git remote show x::y", "git remote add o \"$U\"",
    "git --git-dir=t status", "git --git-dir t status", "git --work-tree=.git stash pop", "git --work-tree .GIT stash pop", "git -C .git --work-tree=. stash pop",
    "cd .git && git --work-tree=. stash pop", "cd a/.git && git status", "git --work-tree=link stash pop", "git -C a -C ../link --work-tree=. stash pop",
    "git -C a --work-tree=../link stash pop", "git --git-dir=.git --git-dir=t status", "git --git-dir=t --namespace --git-dir=.git status",
    "git --git-dir=.git/m/.. status", "cd \"$D\" && git --work-tree=. stash pop", "cd \"$D\" && git --git-dir=.git status",
    "git clone ext::./x a", "git -c protocol.ext.allow=always clone ext::./x a",
    "git grep -O./x a", "git difftool -x ./x", "git clone -u ./x a b", "git clone -qc core.fsmonitor=./x a b",
    "git fetch --upload-pack=./x a", "git push --receive-pack ./x a", "/usr/bin/git -c alias.z='!./x' z",
]


@pytest.mark.parametrize("command,name", [*((c, name) for name, cs in ONE_NAME.items() for c in cs),
                                          *((c, None) for c in NO_NAME)])
def test_the_name_a_command_runs_under(tmp_path, command, name):
    (tmp_path / "link").symlink_to(tmp_path / ".git")
    assert git_config_lift.program(command, tmp_path) == name


@pytest.mark.parametrize("command,name", [
    ("./x.sh", "{ws}/x.sh"), ("bash x.sh a", "{ws}/x.sh"), ("python3 a/../x.py", "{ws}/x.py"),
    ("cd a && bash x.sh", "{ws}/a/x.sh"), ("./x.sh && bash ./x.sh | tail", "{ws}/x.sh"), ("a/git status", "{ws}/a/git"),
    ("linked/x.sh", "{ws}/a/x.sh"), ("/usr/bin/git status", "/usr/bin/git"),
    # one that would say more than one name has none; the work folder's own path may hold anything readable
    ("bash 'x y.sh'", None), ("bash './x settings? Harmless.'", None), ("bash 'x\n\nLet git'", None),
    ("bash 'x\u202ey'", None), ("cd 'a, b' && ./x.sh", None), ("bash caf\u00e9.sh", "{ws}/caf\u00e9.sh"),
    # a shell or interpreter by its path may be any program, so it is in the name
    ("a/python x.py", "{ws}/a/python {ws}/x.py"), ("a/python -m m", "{ws}/a/python -m m")])
def test_a_path_goes_by_where_it_leads(tmp_path, command, name):
    ws = tmp_path / "my ws"
    (ws / "a").mkdir(parents=True)
    (ws / "linked").symlink_to(ws / "a")
    assert git_config_lift.program(command, ws) == (name and name.format(ws=os.path.realpath(ws)))
    assert git_config_lift.program(command, None) is None                               # no folder known: no name


def test_a_name_the_card_cannot_show_whole_is_none(tmp_path):
    ws = tmp_path / "my\nws"
    ws.mkdir()
    assert git_config_lift.program("./x.sh", ws) is None                                # the work folder's own path
    assert git_config_lift.program("./" + "x" * 300, tmp_path) is None


# ── the gate ────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", ["git status && ./x.sh", "./x.sh", "swift build", "npx git status",
                                     "trap './x.sh' EXIT; git status", "PATH=./bin git status",
                                     "git status; echo x > .git/config", "git -c alias.z='!./x' z"])
async def test_gits_yes_is_for_git_alone(execution_db, gate, monkeypatch, command):  # noqa: F811
    """A line that runs another program beside git isn't git's: that program would write the settings with no card."""
    await _permitted("c1")
    with permissions.asking_with(_no_card):
        assert (await _dispatch(monkeypatch, {"command": "git status"}, "c1"))[0] == [True]
        assert (await _dispatch(monkeypatch, {"command": command}, "c1"))[0] == [False]
        assert (await _dispatch(monkeypatch, {"command": "git status"}, "c2"))[0] == [False]
    asker = _Asker()
    with permissions.asking_with(asker):
        assert (await _dispatch(monkeypatch, {"command": command, **FLAG}, "c1"))[0] == [True]
    assert len(asker.frames) == 1


async def test_a_programs_yes_is_asked_once_and_covers_its_commands(execution_db, gate, monkeypatch):  # noqa: F811
    asker = _Asker()
    with permissions.asking_with(asker):
        async def ran(command, **flag):
            return (await _dispatch(monkeypatch, {"command": command, **flag}, "c1"))[0]
        assert await ran("swift build") == [False] and asker.frames == []                   # as before: no lift, no card
        assert await ran("swift build", **FLAG) == [True] and len(asker.frames) == 1
        frame = asker.frames[0]
        assert frame["title"] == "Let swift update this repository's settings?" and frame["options"] == ["conversation"]
        for command in ("cd pkg && swift build", "swift build | tail -20", "swift build 2>&1 | grep error", "SWIFT test"):
            assert await ran(command) == [True], command
        assert await ran("git status") == [False] and await ran("swift build && npm ci") == [False]
        assert await ran("git status", **FLAG) == [True] and len(asker.frames) == 2         # git's own card
    rows = [(r.target, r.decided_by) for r in await _rows() if r.kind == "git_config"]
    assert rows == [("swift", "user"), *[("swift", "grant")] * 4, ("*", "user")]            # counted by name


@pytest.mark.parametrize("command", ["ls -la", "cat a | wc -l"])
async def test_the_flag_on_a_line_where_nothing_counts_asks_nothing(execution_db, gate, monkeypatch, command):  # noqa: F811
    monkeypatch.setattr(permissions, "decide", _no_card)
    assert (await _dispatch(monkeypatch, {"command": command, **FLAG}, "c1"))[0] == [False]


async def test_a_command_with_no_name_is_shown_and_asked_each_time(execution_db, gate, monkeypatch):  # noqa: F811
    await _permitted("c1")
    await _permitted("c1", "swift")
    asker = _Asker(scope="once")
    command = "git init && swift build"
    with permissions.asking_with(asker):
        for _ in range(2):
            assert (await _dispatch(monkeypatch, {"command": command, **FLAG}, "c1"))[0] == [True]
    assert [frame["options"] for frame in asker.frames] == [["once"]] * 2
    detail = asker.frames[0]["detail"]
    assert detail.startswith(command) and "This time only, this command and what it starts may" in detail
    async with db_session.AsyncSessionLocal() as db:
        assert sorted(g.target for g in await permission_store.list_conversation_grants(db, "git_config")) == ["*", "swift"]


async def test_the_settings_page_names_whose_yes_it_is(execution_db):  # noqa: F811
    from server.api import permissions as page
    await _permitted("c1")
    await _permitted("c1", "npx vite")
    async with db_session.AsyncSessionLocal() as db:
        rows = await permission_store.list_conversation_grants(db)
        names = await page._names(db, rows)
    assert sorted((page._what(row), names[row.id]["name"]) for row in rows) == [("git_config", "git"), ("git_config", "npx vite")]


async def test_the_cards_say_whose_yes_it_is_and_what_it_opens():
    git, swift = (command_gate._git_config_request(name) for name in ("git", "swift"))
    assert git.title == "Let git update this repository's settings?" and git.target == "*"
    assert git.detail.startswith("For the rest of this conversation, git commands in the sandbox may change the git settings")
    assert "swift and what it starts may, in the sandbox, change the git settings" in swift.detail
    said = " This yes covers swift for this conversation, and Arslan doesn't check what it runs."
    after = "That includes settings that name a program git runs later"
    assert git.detail.split(after)[1] + said == swift.detail.split(after)[1] and said not in git.detail
    assert command_gate._git_config_request(None, "x").detail.endswith("isn't held. Arslan doesn't check what it runs.")


@pytest.mark.parametrize("mode", ["ask", "full_access"])
async def test_no_mode_and_no_other_click_answers_for_him(execution_db, gate, monkeypatch, mode):  # noqa: F811
    async def answer(value):
        return value
    monkeypatch.setattr(permissions, "_read_mode", lambda *_a: answer((mode, "")))
    monkeypatch.setattr(command_gate, "_asks_for_everything", lambda: answer(mode == "ask"))
    asker = _Asker(scope="once")
    with permissions.asking_with(asker):
        assert (await _dispatch(monkeypatch, {"command": "swift build", **FLAG}, "c1"))[0] == [True]
    kinds = [frame["perm_kind"] for frame in asker.frames]
    assert kinds == ["command", "git_config"][mode != "ask":]      # "Ask" asks for the command, then for this


async def test_with_nobody_to_ask_a_programs_yes_counts_for_nothing(execution_db, gate):  # noqa: F811
    await _permitted("c1", "swift")
    assert await command_gate._git_config({}, "c1", "swift build") is False
    refused = await command_gate._git_config(FLAG, "c1", "swift build")
    assert refused["ok"] is False and "nobody to ask" in refused["error"] and "swift" in refused["error"]


# ── what runs beside what ───────────────────────────────────────────────────────────────────────────────────────────

async def test_two_commands_without_git_run_side_by_side(quick):  # noqa: F811
    await _permitted()
    with permissions.asking_with(_no_card):
        out = await turn(Model([("run_command", {"command": "sleep 30", "run_in_background": True}),
                                ("run_command", {"command": "touch beside.txt"})]))
    first, second = results(out)
    assert background_tasks.get(first["background_task"]).alone is None and "runs alone" not in first["note"]
    assert second["ok"] is True and (quick["ws"] / "beside.txt").exists()


@pytest.mark.parametrize("args,starts", [
    ({"command": "touch beside.txt"}, True), ({"command": "git status"}, False), ({"command": "swift build"}, False),
    ({"command": "git status && ./x.sh"}, True), ({"command": "touch beside.txt", "git_config": True}, False)],
    ids=["no yes", "git", "a program with a yes", "two programs", "asked for"])
async def test_beside_a_command_arslan_cannot_read(quick, monkeypatch, args, starts):  # noqa: F811
    await _permitted()
    await _permitted(target="swift")
    from tests.server.test_beside_unread import _unread
    task = await _unread()
    monkeypatch.setattr(command_sandbox, "available", lambda: True)     # the gate's question alone
    d = command_gate._Draft(command=args["command"], verdict=None, confined=True)
    with permissions.asking_with(_no_card):
        refused = await command_gate._has_to_run_alone(d, args, CONV)
    assert (refused is None) is starts
    if refused:
        assert task.id in refused["error"] and background_tasks.ALONE["git_config"] in refused["error"]


async def test_the_hand_back_of_a_command_under_it_says_the_way_out(quick):  # noqa: F811
    with carrying("git_config"):
        out = await _run({"command": "sleep 30"})
    assert background_tasks.get(out["background_task"]).alone == "git_config"
    assert "It runs alone" in out["note"] and "doesn't change git's settings as a command of its own" in out["note"]


# ── what a refusal says ─────────────────────────────────────────────────────────────────────────────────────────────

def _explained(tmp_path, command, stderr, exit_code=1, **kw):
    result = {"ok": not exit_code, "exit_code": exit_code, "stdout": "", "stderr": stderr, "cwd": str(tmp_path),
              "sandbox": "workspace"}
    terminal_exec.explain(result, cwd=tmp_path, closed=[], mode="workspace", timed_out=False, command=command, **kw)
    return result


@pytest.mark.parametrize("command", ["git init x", "sh new.sh", "/usr/bin/git init x", "swift build"])
@pytest.mark.parametrize("stderr,exit_code", [
    ("error: could not write config file .git/config: Operation not permitted\n", 0),
    ("error: could not lock config file x/.git/config: Operation not permitted\n", 128),
    ("{ws}/x/.git/hooks/: Operation not permitted\n", 1),       # what a refused `git init` names, and a clone in a build
    ("error: 'p': Failed to clone repository u:\n    {ws}/.build/checkouts/p/.git/hooks/: Operation not permitted\n", 1)])
@pytest.mark.parametrize("folder", ["ws", "my own ws"])
def test_the_refusal_offers_the_flag(tmp_path, command, stderr, exit_code, folder):
    tmp_path /= folder
    (tmp_path / "x/.git").mkdir(parents=True)               # a refused `init` leaves this, with no HEAD
    stderr = stderr.format(ws=tmp_path)
    result = _explained(tmp_path, command, stderr, exit_code)
    assert result["note"].count(HINT) == 1 and HINT in background_tasks.git_told(result)    # and its end note
    assert "git_config" not in str(_explained(tmp_path, command, stderr, exit_code, read_only=True).get("note"))
    assert HINT not in str(_explained(tmp_path, command, stderr, exit_code, git_config=True).get("note"))


@pytest.mark.parametrize("command,line", [
    ("cat README.md", "x/.git/config"),                                                 # nothing in it could write them
    ("sh new.sh", ".vscode/tasks.json"), ("sh new.sh", ".git/hooks/pre-commit"),        # the permission wouldn't open it
    ("swift build", "/usr/local/x"), ("swift build", ".build/x"),
    ("git fetch", "/Users/other/repo/.git/config"), ("sh new.sh", "../up/.git/config"), ("git fetch", "out/.git/config"),
    ("git init /x", "/Users/other/x/.git/hooks/"), ("git init out/x", "out/x/.git/hooks/")])       # not in the work folder
def test_what_it_would_not_help_is_not_offered(tmp_path, command, line):
    (tmp_path / "out").symlink_to(tmp_path.parent)
    assert HINT not in str(_explained(tmp_path, command, f"sh: {line}: Operation not permitted").get("note"))


@pytest.mark.parametrize("command", ["npm install", "swift build", "git clone u"])
@pytest.mark.parametrize("name", [".git/config", ".git/hooks/"])
def test_a_repository_in_the_temp_folder_or_the_cache_is_not_offered(tmp_path, command, name):
    """Where a package manager clones: the permission doesn't open it, so a card for it would do nothing."""
    ws = tmp_path / "ws"
    ws.mkdir()
    inside = f"{ws}/x/{name}: Operation not permitted\n"
    assert HINT in _explained(ws, command, inside)["note"]
    for folder in (tempfile.gettempdir(), "/private/tmp", run_temp.cache_area(ws)):
        outside = f"{folder}/x/{name}: Operation not permitted\n"
        assert HINT not in str(_explained(ws, command, outside).get("note"))
        assert HINT not in str(_explained(ws, command, inside + outside).get("note"))           # every one, not any


@pytest.mark.parametrize("command", ["git init x", "swift build", "sh new.sh"])
@pytest.mark.parametrize("folder", ["ws", "my own ws"])
@pytest.mark.parametrize("line", ["{ws}/x/.git/hooks/", "{ws}/.git/hooks", "{ws}/x/.GIT/hooks", ".git/hooks", "x/.git/hooks",
                                  "ws/.git/hooks", "{ws}/x/.git/hooks/pre-commit", "{ws}/new/.git/hooks/pre-commit"])
def test_the_hooks_of_a_repository_that_was_there_are_not_offered(tmp_path, command, folder, line):
    """HEAD is what tells it from one git was making; a hook's own file is never what git fails at there."""
    ws = tmp_path / folder
    for git in (ws / ".git", ws / "x/.git", ws / "ws/.git", ws / "x/.GIT"):      # the last is the second one again on a Mac's disk
        git.mkdir(parents=True, exist_ok=True)
        if not (git / "HEAD").is_symlink():
            (git / "HEAD").symlink_to("nowhere")            # an old kind of HEAD, whatever it leads to
    said = _explained(ws, command, f"chmod: {line.format(ws=ws)}: Operation not permitted\n").get("note")
    assert HINT not in str(said)


def test_a_short_path_that_may_be_either_is_not_offered(tmp_path):
    """`ws/.git/hooks` in "my own ws": the end of its own path, or a repository in it that was there."""
    ws = tmp_path / "my own ws"
    (ws / "ws/.git").mkdir(parents=True)
    line = "chmod: ws/.git/hooks: Operation not permitted\n"
    assert HINT in _explained(ws, "sh new.sh", line)["note"]
    (ws / "ws/.git/HEAD").write_text("")
    assert HINT not in str(_explained(ws, "sh new.sh", line).get("note"))


@pytest.mark.parametrize("command", ["swift build", "npm ci", "sh new.sh", "git fetch"])
@pytest.mark.parametrize("stderr", ["error: no such module 'X'\n", "fatal: bad config line 1 in file .git/config\n",
                                    "error: could not lock config file .git/config: File exists\n",
                                    "x: Operation not permitted\nreading .git/config\n"])
def test_a_build_that_failed_for_another_reason_gets_no_offer(tmp_path, command, stderr):
    """Only a line that says the kernel refused the settings file does it."""
    assert "git_config" not in str(_explained(tmp_path, command, stderr).get("note"))


def test_a_command_that_does_not_name_git_leaves_no_card_for_the_next_commit(tmp_path):
    """No file of the work tree was refused, as far as is known: its note says "if git needed"."""
    mark = tool_outputs.conversation.set("c-no-git")
    refused = "error: x/.git/config: Operation not permitted"
    try:
        out = _explained(tmp_path, "sh new.sh", refused, 0)
        assert out["note"] == HINT and "c-no-git" not in command_sandbox.GIT_REFUSED_IN
        _explained(tmp_path, "/usr/bin/git push -u origin x", refused, 0)
        assert "c-no-git" in command_sandbox.GIT_REFUSED_IN                             # git's own refusal, as before
    finally:
        command_sandbox.GIT_REFUSED_IN.discard("c-no-git")
        tool_outputs.conversation.reset(mark)


def test_the_end_note_of_a_background_command_keeps_only_it():
    note = command_sandbox.git_note(git_config=True)
    assert background_tasks.git_told({"note": f"zz-a-file {HINT} zz-another"}) == HINT      # of a step that failed
    assert background_tasks.git_told({"note": f"{note} more"}) == note


# ── the real sandbox ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@needs_seatbelt
async def test_a_script_that_calls_git_is_refused_then_asked_for_once(quick, unread):  # noqa: F811
    await _permitted()
    (quick["ws"] / "new.sh").write_text("git init -q $1\n")
    asker = _Asker()
    with permissions.asking_with(asker):
        refused, made, again, both = results(await turn(Model(
            [("run_command", {"command": "sh new.sh a"})], [("run_command", {"command": "sh new.sh a", **FLAG})],
            [("run_command", {"command": "sh new.sh b"})], [("run_command", {"command": "git status -s; sh new.sh c"})])))
    assert not refused["ok"] and HINT in refused["note"], refused
    assert made["ok"] and again["ok"] and (quick["ws"] / "b/.git/config").exists(), (made, again)
    assert not both["ok"] and not (quick["ws"] / "c/.git/config").exists(), both            # two programs
    assert [frame["title"] for frame in asker.frames] == [
        f"Let {os.path.realpath(quick['ws'] / 'new.sh')} update this repository's settings?"]


@pytest.mark.macos
@needs_seatbelt
async def test_the_settings_are_held_from_a_script_beside_git(quick, unread):  # noqa: F811
    """And the template folder a line gives git doesn't bring a hook in."""
    await _permitted()
    ws = quick["ws"]
    (ws / "x.sh").write_text("#!/bin/sh\necho '[zz]' >> made/.git/config\n")
    (ws / "x.sh").chmod(0o755)
    (ws / "t/hooks").mkdir(parents=True)
    (ws / "t/hooks/pre-commit").write_text("#!/bin/sh\n")
    with permissions.asking_with(_no_card):
        made, written, by_git, hooked, touched = results(await turn(Model(
            [("run_command", {"command": "git init -q made"})], [("run_command", {"command": "git status && ./x.sh"})],
            [("run_command", {"command": "git -C made config zz.name 1"})],
            [("run_command", {"command": "GIT_TEMPLATE_DIR=t git init -q hooked"})],
            [("run_command", {"command": "git --version; mkdir -p c/.git/hooks; touch c/.git/config"})])))
    assert made["ok"] and not written["ok"] and by_git["ok"], (made, written, by_git)
    assert (ws / "made/.git/config").read_text().count("[zz]") == 1                         # git's own
    assert not (ws / "hooked/.git/hooks/pre-commit").exists(), hooked
    assert not (ws / "c/.git/config").exists() and not (ws / "c/.git/hooks").exists(), touched      # as without the yes


def test_the_note_names_the_case_of_a_tool_that_clones_what_it_needs(tmp_path):
    """v0.1.71: SwiftPM's own lines (Swift 6.4, `swift build` of a package with a dependency) as it stops at the checkout."""
    ws = tmp_path / "ws"
    (ws / ".git").mkdir(parents=True)
    (ws / ".git/HEAD").write_text("ref: refs/heads/main\n")          # the project's own repository isn't the one
    checkout = f"{ws}/.build/checkouts/swift-syntax"
    stderr = (f"error: 'swift-syntax': Failed to clone repository https://github.com/swiftlang/swift-syntax.git:\n"
              f"    Cloning into '{checkout}'...\n    {checkout}/.git/hooks/: Operation not permitted\n")
    result = _explained(ws, "swift build --disable-sandbox --build-system native", stderr)
    assert HINT in result["note"] and "a tool to clone what it needs into this folder (Swift's packages)" in HINT
    assert HINT not in _explained(ws, "swift build", stderr.replace("/.build/checkouts/swift-syntax/.git", "/.git"))["note"]
