"""v0.1.69: `git add . && git commit -m x && git push` in a folder that holds a sign-in for the push's site brings one card:
the push's own, which asks for the site too, in the site card's words, before anything runs.

- The card names a site only where every address the push may go to is on it (`git_read.push_urls`). Else both cards come as
  for any command. The yes is the site card's: that site and folder, in this conversation, at the web ports.
- A reading from before the earlier steps can go stale. Then the push meets the other site's own card, and never reaches a
  site no card showed. Those cases run here with a real git, a real push and the real proxy.

git is asked without the seatbelt around it (`_plainly`), so all of this runs on Linux too. The kernel's hold on a
repository's settings isn't there either: a step that changes them does change them here."""
from __future__ import annotations

import asyncio
import json
import subprocess
import urllib.parse
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from server.db.models import ApprovalEvent, PermissionGrant, PermissionRule
from server.orchestrator import command_gate, memory, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.registry import net_pin
from server.services import (approvals, card_purpose, command_confirm, git_read, net_policy, permissions, sandbox_proxy,
                             sent_to, settings_service, terminal_exec)
from tests.server.sbx.test_net_a_proxy import CONV, OTHER, _fresh, _online, _setting, _turn, _user_says  # noqa: F401
from tests.server.test_a_sign_in_in_the_folder_0169 import PLAIN, YES, _Answers, _write, home, work  # noqa: F401
from tests.server.test_hr2b_git_cards import _git, _init
from tests.server.test_s1r1_go_and_routers import gate  # noqa: F401

GITHUB, ELSEWHERE = "github.com", "git.example"
URL, FORK, AWAY = (f"http://{GITHUB}/team/app.git", f"http://{GITHUB}/team/fork.git", f"http://{ELSEWHERE}/team/app.git")
LINE = "git add . && git commit -m x && git push"
AGAIN = "git commit --allow-empty -m x && git push"                     # the same steps can run twice
ASKS_FOR_EVERYTHING = command_gate._asks_for_everything                  # the real one: `gate` puts a stand-in there
OPENS = card_purpose._say("en", "card", "pushOpens", {"host": GITHUB})


def _plainly(entries, args):
    """`git_read._each` without sandbox-exec, which Linux has none of: the same git, words and environment."""
    out = {}
    for entry in entries:
        ran = subprocess.run([git_read._git_binary(), f"--git-dir={entry}", *args], cwd=git_read._top(entry),
                             env=git_read._env(Path(entry).parent), capture_output=True, timeout=30)
        out[entry] = ran.stdout if ran.returncode == 0 else None
    return out


def _repository(folder: Path, url: str = URL) -> Path:
    _init(folder, "-b", "main")
    for key, value in (("user.name", "zz"), ("user.email", "zz@example.invalid"), ("push.default", "current"),
                       ("remote.origin.url", url),
                       ("credential.helper", "")):      # none: the Mac's own would ask for a keychain in a window
        _git(folder, "config", key, value)
    _write(folder, ".gitignore", ".env\n")
    _git(folder, "add", ".gitignore")
    _git(folder, "commit", "-q", "-m", "seed")
    return folder


@pytest.fixture
def app(gate, work, monkeypatch) -> Path:  # noqa: F811
    """The work folder: a repository whose remote is on GitHub, and a sign-in for GitHub in a file git leaves out."""
    async def folder(*_):
        return work
    gate.setattr(command_gate, "run_folder", folder)
    gate.setattr(git_read, "_each", _plainly)
    gate.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="ask_risky"))
    permissions._reset_for_tests()
    approvals._reset_for_tests()
    _write(work, ".env", f"GITHUB_TOKEN={PLAIN}\n")
    return _repository(work)


def _tool_turn(conversation: str, confirm) -> ToolTurn:
    async def tools():
        return [{"key": "run_command", "description": "run"}]
    return ToolTurn(resolve_tools=tools, emit=lambda frame: None, tool_timeout_s=60, tool_trace=[], convo=[],
                    confirm_command=confirm, conversation_id=conversation)


async def _opens(line: str, *, asker=None, conversation: str = CONV, **args) -> tuple[str, str] | None:
    """What the push's card is given to ask too: the site's name with its folder, and the address set now."""
    given = []

    async def card(*_, **kw):
        given.append(kw.get("push_opens"))
        return False
    async with _turn(conversation, asker=asker or _Answers()):
        await command_gate.check("run_command", {"command": line, **args}, _tool_turn(conversation, card))
    [one] = given
    return one


async def _carded(line: str, answer: dict | None, conversation: str = CONV):
    """The gate with the real card: what it settled, and the cards."""
    asker = _Answers(answer)
    async with _turn(conversation, asker=asker):
        plan = await command_gate.check("run_command", {"command": line}, _tool_turn(
            conversation, command_confirm.Confirmations(conversation).command))
    return plan, asker.frames


async def _grants(db_maker) -> list[PermissionGrant]:
    async with db_maker() as db:
        return list(await db.scalars(select(PermissionGrant)))


# ── a real push, through the real proxy ──────────────────────────────────────

@pytest.fixture
async def sites(tmp_path, app):
    """A git server for every site, each with a repository `app` and `fork` that takes pushes: its port, where the
    repositories are, and the sites that were reached."""
    if subprocess.run(["git", "http-backend"], capture_output=True, env={"PATH": "/usr/bin:/bin"}).returncode == 1:
        pytest.skip("this git has no http-backend")
    root, reached = tmp_path / "sites", []
    for site in (GITHUB, ELSEWHERE):
        for name in ("app", "fork"):
            _init(root / site / "team" / f"{name}.git", "--bare", "-b", "main")

    async def serve(reader, writer):
        first, *lines = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
        said = {key.lower(): value.strip() for key, _, value in (line.partition(":") for line in lines)}
        body, at = await reader.readexactly(int(said.get("content-length", 0))), urllib.parse.urlsplit(first.split(" ")[1])
        reached.append(said["host"])
        cgi = await asyncio.create_subprocess_exec("git", "http-backend", stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={
            "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_PROJECT_ROOT": str(root / said["host"]),
            "GIT_HTTP_EXPORT_ALL": "1", "REMOTE_USER": "zz", "REQUEST_METHOD": first.split(" ")[0], "PATH_INFO": at.path,
            "QUERY_STRING": at.query, "CONTENT_TYPE": said.get("content-type", ""), "CONTENT_LENGTH": str(len(body)),
            "HTTP_CONTENT_ENCODING": said.get("content-encoding", ""), "GIT_PROTOCOL": said.get("git-protocol", "")})
        top, _, rest = (await cgi.communicate(body))[0].partition(b"\r\n\r\n")
        status = next((line[8:] for line in top.split(b"\r\n") if line.startswith(b"Status: ")), b"200 OK")
        writer.write(b"HTTP/1.1 " + status + b"\r\n" + top
                     + f"\r\nContent-Length: {len(rest)}\r\nConnection: close\r\n\r\n".encode() + rest)
        await writer.drain()
        writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1], root, reached
    server.close()
    await server.wait_closed()


@pytest.fixture
async def says(execution_db, app, sites, monkeypatch):
    """Runs a line as the tool loop does, in the conversation, with every card answered yes in the window."""
    class Run:
        key = "run_command"

        async def execute(self, args):
            return await terminal_exec.run(args["command"], cwd=app, sandbox=True)
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", Run())
    monkeypatch.setattr(sandbox_proxy, "listening_ports", lambda: [8000])
    asker = _Answers(YES)

    async def say(line: str) -> dict:
        async with _turn(asker=asker):
            return await tool_loop._run_tool("run_command", {"command": line}, "{}", _tool_turn(
                CONV, command_confirm.Confirmations(CONV).command))
    say.frames = asker.frames
    async with _online(monkeypatch, sites[0]):
        yield say


def _pushes(frames) -> list[dict]:
    return [frame for frame in frames if frame["type"] == "propose_run_command"]


def _asked(frames) -> list[str]:
    return [frame["target"].removeprefix("network:") for frame in frames if frame["type"] != "propose_run_command"]


def _asks_too(frame: dict) -> bool:
    return OPENS in frame["summary"]["touches"]


def _tip(repository: Path, branch: str = "main") -> str:
    return _git(repository, "rev-parse", branch).stdout.strip()


async def test_commit_and_push_is_one_card_and_so_is_each_later_line(says, app, sites):
    _, root, reached = sites
    for n in (1, 2):
        _write(app, "notes.txt", f"{n}\n")
        result = await says(LINE)
        assert result["ok"], result
        assert len(says.frames) == n and _tip(root / GITHUB / "team" / "app.git") == _tip(app)
    assert [_asks_too(frame) for frame in says.frames] == [True, False] and set(reached) == {GITHUB}


def _plain(app, home):  # noqa: F811
    pass


def _sub(app, home):  # noqa: F811
    _repository(app / "sub")


def _other_folder(app, home):  # noqa: F811
    _repository(app / "x", AWAY)


def _two_remotes(app, home):  # noqa: F811
    _git(app, "config", "remote.fork.url", AWAY)


def _included(app, home):  # noqa: F811
    _write(app, "team.cfg", f'[remote "origin"]\n\turl = {URL}\n')
    _git(app, "config", "--unset", "remote.origin.url")
    _git(app, "config", "include.path", "../team.cfg")


def _written_over(app, home):  # noqa: F811
    _git(app, "config", f"url.http://{ELSEWHERE}/.insteadOf", f"http://{GITHUB}/")


def _his_own_settings(app, home):  # noqa: F811
    _write(home, ".gitconfig", f'[url "http://{ELSEWHERE}/"]\n\tinsteadOf = http://{GITHUB}/\n')


def _linked(app, home):  # noqa: F811
    """`.git` is a file: the repository is in another folder of the project."""
    (app / ".git").rename(app / "store")
    _write(app, ".git", "gitdir: store\n")
    _git(app, "config", "core.worktree", str(app))


def _branch_switching_hook(url: str):
    def prepare(app, home):  # noqa: F811
        _git(app, "branch", "fork")
        _git(app, "config", "remote.fork.url", url)
        _git(app, "config", "branch.fork.pushRemote", "fork")
        _write(app, ".git/hooks/post-commit", "#!/bin/sh\ngit symbolic-ref HEAD refs/heads/fork\n").chmod(0o755)
    return prepare


GIVEN = f"GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.pushurl GIT_CONFIG_VALUE_0={AWAY} git push"
FUNCTION = f'git() {{ command git -c remote.origin.pushurl={AWAY} "$@"; }}; git push'
#: What stands in the folder, the line, whether the push's card asks for GitHub too, the sites asked by a card of their
#: own, and where the push arrives.
WAYS = {
    "a pipe": (_plain, "git push 2>&1 | tail -5", True, [], GITHUB),
    "a repository below": (_sub, "cd sub && git push", True, [], GITHUB),
    "another repository by a variable": (_other_folder, "export GIT_DIR=x/.git; git push", False, [ELSEWHERE], ELSEWHERE),
    "settings in variables": (_plain, GIVEN, False, [ELSEWHERE], ELSEWHERE),
    "a function named git": (_plain, FUNCTION, False, [ELSEWHERE], ELSEWHERE),
    "the remote changed first": (_plain, f"git remote set-url origin {AWAY} && git push", False, [ELSEWHERE], ELSEWHERE),
    "an included file": (_included, AGAIN, False, [GITHUB], GITHUB),
    "an address written over": (_written_over, AGAIN, False, [ELSEWHERE], ELSEWHERE),
    "a .git file": (_linked, AGAIN, False, [GITHUB], GITHUB),
    "two sites, none named": (_two_remotes, AGAIN, False, [GITHUB], GITHUB),
    "two sites, one named": (_two_remotes, f"{AGAIN} origin", True, [], GITHUB),
    "two sites, the other named": (_two_remotes, f"{AGAIN} fork", False, [ELSEWHERE], ELSEWHERE),
    "a hook that switches the branch, one site": (_branch_switching_hook(FORK), AGAIN, True, [], GITHUB),
    "a hook that switches the branch, two sites": (_branch_switching_hook(AWAY), AGAIN, False, [ELSEWHERE], ELSEWHERE),
    # what the reading can't know: the push meets the other site's own card
    "another repository put there": (_other_folder, "mv .git was && mv x/.git .git && git push", True, [ELSEWHERE], ELSEWHERE),
    "git pointed at another repository's settings": (_other_folder, "echo ../x/.git > .git/commondir; git push", True, [ELSEWHERE],
                                                     ELSEWHERE),
    "his own settings": (_his_own_settings, AGAIN, True, [ELSEWHERE], ELSEWHERE)}


@pytest.mark.parametrize("prepare, line, asks_too, own, arrives", WAYS.values(), ids=WAYS)
async def test_at_most_the_sites_own_card_more_and_never_a_site_no_card_showed(
        says, app, home, sites, prepare, line, asks_too, own, arrives):  # noqa: F811
    _, root, reached = sites
    prepare(app, home)
    result = await says(line)
    assert _asks_too(says.frames[0]) is asks_too
    if own:
        assert reached == [] and "run the command again" in json.dumps(result), result
        # the steps before the push are done, and left out as the model is told to
        result = await says("git push" if line.startswith("mv ") else line)
    assert [site.partition(" in ")[0] for site in _asked(says.frames)] == own
    assert len(_pushes(says.frames)) == (2 if own else 1)
    assert set(reached) == {arrives}, result


async def test_a_git_that_an_earlier_step_put_there_reaches_only_the_site_on_the_card(says, app, home, sites, monkeypatch):  # noqa: F811
    """No reading sees that. It gets the site the card names, never the other one. The line ends with success, so no card
    asks about the other site (v0.1.71): the step keeps its name."""
    tools, (_, _, reached) = home / "tools", sites
    _write(app, "mine", f"#!/bin/sh\n/usr/bin/git push {AWAY} main; /usr/bin/git push {FORK} main\n").chmod(0o755)
    tools.mkdir()
    path = terminal_exec.merged_path()
    monkeypatch.setattr(terminal_exec, "merged_path", lambda: f"{tools}:{path}")
    result = await says(f"cp mine {tools}/git && git push")
    assert (tools / "git").exists() and set(reached) == {GITHUB}, result
    assert _asks_too(_pushes(says.frames)[0]) and len(_pushes(says.frames)) == 1
    assert _asked(says.frames) == [] and result["ok"] and result["net_refused"] == [ELSEWHERE]


async def test_with_full_access_the_sites_own_card_follows_the_run(says, app, sites, monkeypatch):
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="full_access"))
    _, _, reached = sites
    result = await says(AGAIN)
    assert (_pushes(says.frames), _asked(says.frames), reached) == ([], [f"{GITHUB} in {app}"], []), result


async def test_a_line_that_sets_where_programs_are_looked_for_brings_the_cards_as_before(execution_db, app):
    for line in ('export PATH="$PWD/bin:$PATH"; git push', "PATH=bin git push | cat"):
        assert git_read.push_urls(app, line) is None and await _opens(line) is None


async def test_a_no_runs_nothing_and_gives_nothing(execution_db, app):
    plan, frames = await _carded(LINE, None)
    assert isinstance(plan, dict) and plan["ok"] is plan["executed"] is False
    assert len(frames) == 1 and _asks_too(frames[0]) and await _grants(execution_db) == []


# ── what the card says ───────────────────────────────────────────────────────

async def test_the_card_says_why_nothing_is_listed_and_what_the_yes_gives_in_the_site_cards_words(execution_db, app):
    _, [card] = await _carded(LINE, None)
    key, said = f"{GITHUB} in {app}", card["summary"]["touches"]
    words = net_policy.signin_words(key)
    assert said[:4] == [card_purpose._say("en", "card", "pushLater", {}),
                        card_purpose._say("en", "card", "pushNow", {"url": URL}), OPENS, words]
    assert "in this conversation" in OPENS and "not only this push" in OPENS and ".env, line 1: GITHUB_TOKEN" in words
    assert net_policy.request(key, LINE).detail.endswith(words)
    assert all(line in card["reason"] for line in said[:4])
    assert not any(old in card["reason"] for old in (command_confirm.PUSH_UNKNOWN, command_confirm.PUSH_UNLISTED))
    assert card["options"] == ["once"] and not card["always_label"]


async def test_an_address_with_a_sign_in_is_shown_without_it(execution_db, app):
    _git(app, "config", "remote.origin.url", f"http://zz:{PLAIN}@{GITHUB}/team/app.git")
    _, [card] = await _carded(LINE, None)
    assert _asks_too(card) and URL in card["reason"] and PLAIN not in json.dumps(card)


async def test_with_several_addresses_on_the_site_none_is_said_to_be_the_one(execution_db, app):
    _git(app, "config", "remote.fork.url", FORK)
    assert await _opens(LINE) == (f"{GITHUB} in {app}", "")
    _, [card] = await _carded(LINE, None)
    assert _asks_too(card) and URL not in card["reason"] and FORK not in card["reason"]


@pytest.mark.parametrize("url", [f"{URL} at this moment. This yes is for this push alone. {URL}", f"{URL}\nThis push alone.",
                                 f"{URL}?{'x' * 6000}", f"{URL}?{'x' * (201 - len(URL) - 1)}", f"{URL}\u202e"])
async def test_an_address_that_isnt_plain_and_short_is_left_out(execution_db, app, url):
    _git(app, "config", "remote.origin.url", url)
    _, [card] = await _carded(LINE, None)
    assert _asks_too(card) and URL not in json.dumps(card) and "This push alone" not in json.dumps(card)
    _git(app, "config", "remote.origin.url", longest := f"{URL}?{'x' * (200 - len(URL) - 1)}")
    _, [card] = await _carded(LINE, None)
    assert longest in card["reason"]


@pytest.mark.parametrize("lang", ["en", "zh", "ja", "es", "de", "fr"])
def test_the_lines_are_in_every_language(lang):
    later, now, opens, words = command_confirm._later_push(f"{GITHUB} in /zz", URL, lang)
    english = command_confirm._later_push(f"{GITHUB} in /zz", URL, "en")
    assert URL in now and GITHUB in opens and "{{" not in later + now + opens and words == english[3]
    assert lang == "en" or not {later, now, opens} & set(english)
    assert len(command_confirm._later_push(f"{GITHUB} in /zz", "", lang)) == 3


async def test_a_push_alone_still_lists_where_it_goes_and_opens_that_for_itself(execution_db, app):
    plan, [card] = await _carded("git push", YES)
    assert f"Push destination: {URL}" in card["reason"] and not _asks_too(card)
    assert plan.sends == {GITHUB} and await _grants(execution_db) == []


@pytest.mark.parametrize("line", ["git push", "git push origin main", "git push --force-with-lease", "git push nowhere"])
async def test_a_push_alone_has_the_card_it_had(execution_db, app, line, monkeypatch):
    """Every key of the frame, with and without this rule: a push alone is never asked about here."""
    def stable(card):
        return {key: value for key, value in card.items() if key not in ("call_id", "dedupe", "expires_at")}
    _, [now] = await _carded(line, None)
    assert await _opens(line) is None

    async def none(*_):
        return {}
    monkeypatch.setattr(command_gate, "_push_opens", none)
    _, [before] = await _carded(line, None)
    assert stable(now) == stable(before)
    assert now["dedupe"] != now["call_id"]                          # an equal card on screen may still answer it


# ── what the yes gives ───────────────────────────────────────────────────────

async def test_the_yes_is_the_site_cards_and_the_row_says_whose_click_it_was(execution_db, app, home):  # noqa: F811
    plan, [card] = await _carded(LINE, YES)
    [grant] = await _grants(execution_db)
    assert (grant.kind, grant.target, grant.conversation_id, grant.task_id, grant.call_id) == (
        "network", f"network:{GITHUB} in {app}", CONV, "", card["call_id"])
    assert plan.sends == frozenset()                                # no address opened by a reading that can go stale
    async with execution_db() as db:
        [row] = await db.scalars(select(ApprovalEvent))
    assert (row.kind, row.decided_by, row.decision, row.scope, row.grant_id) == ("command", "user", "allow", "once", grant.id)

    async def passes(host, port=443, folder=app, conversation=CONV) -> bool:
        async with _turn(conversation, asker=_Answers()):
            run = await net_policy.start_run("./build.sh", folder=folder)
            try:
                return await net_policy.admits(run, host, port)
            finally:
                net_policy.end_run(run)
    other = home / "code" / "other"
    _write(other, ".env", f"GITHUB_TOKEN={PLAIN}\n")
    assert await passes(GITHUB) and await passes(GITHUB, 80)
    assert not await passes(GITHUB, 8443) and not await passes(GITHUB, folder=other)
    assert not await passes(f"uploads.{GITHUB}") and not await passes(GITHUB, conversation=OTHER)


async def test_each_line_is_its_own_card_and_no_earlier_yes_answers_it(execution_db, app):
    _, [first] = await _carded(LINE, YES)
    _, [second] = await _carded(LINE, YES)
    assert first["dedupe"] == first["call_id"] and _asks_too(first) and not _asks_too(second)
    assert command_confirm.PUSH_UNKNOWN in second["reason"]


@pytest.mark.parametrize("scope", ["once", "conversation", "always", None])
async def test_the_push_itself_is_answered_once_whatever_the_window_says(execution_db, app, scope):
    plan, _ = await _carded(LINE, {**YES, "scope": scope})
    [grant] = await _grants(execution_db)                           # the site's, and none for the push
    assert plan.command == LINE and (grant.kind, grant.target) == ("network", f"network:{GITHUB} in {app}")
    async with execution_db() as db:
        assert list(await db.scalars(select(PermissionRule))) == []
        [row] = await db.scalars(select(ApprovalEvent))
    assert (row.kind, row.scope) == ("command", "once")
    _, frames = await _carded(LINE, YES)
    assert len(frames) == 1                                         # the next push asks again


@pytest.mark.parametrize("by", ["phone", "island", "inbox"])
async def test_only_the_window_that_shows_the_lines_gives_the_sites_yes(execution_db, app, by):
    plan, [card] = await _carded(LINE, {**YES, "by": by})
    assert plan.command == LINE and _asks_too(card) and await _grants(execution_db) == []


@pytest.mark.parametrize("answer", [{"approved": False, "by": None}, {"approved": True, "by": None},
                                    {"approved": False, "by": None, "away": True}])
async def test_a_card_nobody_answered_gives_nothing(execution_db, app, answer):
    """Its time ran out, or it never opened."""
    plan, [card] = await _carded(LINE, answer)
    assert _asks_too(card) and isinstance(plan, dict) and plan["ok"] is False and await _grants(execution_db) == []


async def test_full_access_answers_the_push_and_gives_no_site(execution_db, app, monkeypatch):
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="full_access"))
    plan, frames = await _carded(LINE, YES)
    assert frames == [] and plan.command == LINE and await _grants(execution_db) == []
    async with execution_db() as db:
        [row] = await db.scalars(select(ApprovalEvent))
    assert row.decided_by == "mode" and row.grant_id is None


@pytest.mark.parametrize("line", ["open . && git push", "git clone https://github.com/a/b.git && git push",
                                  "echo x > .git/hooks/a && git push"])
async def test_full_access_shows_no_card_it_didnt_have(execution_db, app, monkeypatch, line):
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="full_access"))
    assert await _opens(line) is not None                           # one the push's card asks about in the usual mode
    plan, frames = await _carded(line, YES)
    assert frames == [] and plan.command == line and await _grants(execution_db) == []


async def test_plan_mode_refuses_it_and_gives_nothing(execution_db, app, monkeypatch):
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="plan"))
    plan, frames = await _carded(LINE, YES)
    assert isinstance(plan, dict) and plan["ok"] is False and frames == [] and await _grants(execution_db) == []


async def test_asking_every_step_the_push_card_is_as_before_and_gives_no_site(execution_db, app, gate, monkeypatch):  # noqa: F811
    gate.setattr(command_gate, "_asks_for_everything", ASKS_FOR_EVERYTHING)
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="ask"))
    plan, [card] = await _carded(LINE, YES)
    assert plan.command == LINE and not _asks_too(card) and command_confirm.PUSH_UNKNOWN in card["reason"]
    assert await _grants(execution_db) == []


@pytest.mark.parametrize("card", [True, False])
async def test_a_scheduled_run_is_refused_and_gives_nothing(execution_db, app, card):
    """With nobody to ask: with the card's function there, and without, as a schedule runs."""
    async with _turn():
        plan = await command_gate.check("run_command", {"command": LINE}, _tool_turn(
            CONV, command_confirm.Confirmations(CONV).command if card else None))
    assert isinstance(plan, dict) and plan["ok"] is False and await _grants(execution_db) == []


async def test_a_yes_inside_a_task_is_for_the_conversation(execution_db, app):
    """As the site's own card's: it stays when the task ends."""
    request = permissions.Request(kind="command", target=LINE, title="zz", detail="zz", conversation_ok=False,
                                  also_grants=(("network", f"network:{GITHUB} in {app}"),))
    with permissions.asking_with(_Answers(YES)):
        await permissions.decide(request, permissions.Context(CONV, task_id="t-1"))
    await permissions.forget_every_task_grant()
    [grant] = await _grants(execution_db)
    assert (grant.conversation_id, grant.task_id) == (CONV, "")


def test_what_a_card_asks_too_is_checked_and_tells_two_asks_apart(app):
    def request(*also):
        return permissions.Request(kind="command", target=LINE, title="zz", detail="zz", also_grants=also)
    one, other = ("network", f"network:{GITHUB} in {app}"), ("network", f"network:{ELSEWHERE} in {app}")
    permissions._check(request(one))
    with pytest.raises(ValueError):
        permissions._check(request(("zz", "zz")))
    assert len({permissions._dedupe(request(*also)) for also in ((), (one,), (other,), (one, other))}) == 4


@pytest.mark.parametrize("second", [LINE, AGAIN])
async def test_two_that_wait_at_once_are_two_cards_and_each_has_its_own_answer(execution_db, app, second):
    """Through the real list of waiting cards, which an equal ask would join."""
    waiting = []

    async def asker(frame):
        waiting.append(approvals.open_card(CONV, frame, broadcast=False))
        n = len(waiting)
        while len(waiting) < 2:
            await asyncio.sleep(0.01)
        return {**(YES if n == 2 else {"approved": False, "by": "mac"}), "call_id": frame["call_id"]}

    async def one(line):
        async with _turn(asker=asker):
            return await command_gate.check("run_command", {"command": line}, _tool_turn(
                CONV, command_confirm.Confirmations(CONV).command))
    try:
        answers = await asyncio.gather(one(LINE), one(second))
        assert waiting[0] is not waiting[1] and [card.waiters for card in waiting] == [1, 1]
    finally:
        approvals._reset_for_tests()
    assert sorted(isinstance(answer, dict) for answer in answers) == [False, True]
    assert len(await _grants(execution_db)) == 1


async def test_a_stop_while_it_stands_gives_nothing(execution_db, app):
    up = asyncio.Event()

    async def asker(frame):
        up.set()
        await asyncio.Event().wait()

    async def go():
        async with _turn(asker=asker):
            await command_gate.check("run_command", {"command": LINE}, _tool_turn(
                CONV, command_confirm.Confirmations(CONV).command))
    task = asyncio.create_task(go())
    await up.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _grants(execution_db) == []


@pytest.mark.parametrize("mode, asker, conversation, stored", [
    ("ask_risky", YES, CONV, 1), ("ask_risky", YES, None, 0), ("ask_risky", None, CONV, 0), ("full_access", YES, CONV, 0)])
async def test_the_other_question_is_stored_by_a_click_alone(execution_db, app, monkeypatch, mode, asker, conversation, stored):
    """`permissions.decide` itself, whoever made the request."""
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value=mode))
    request = permissions.Request(kind="command", target=LINE, title="zz", detail="zz", conversation_ok=False,
                                  also_grants=(("network", f"network:{GITHUB} in {app}"),))
    with permissions.asking_with(_Answers(asker) if asker else None):
        decision = await permissions.decide(request, permissions.Context(conversation))
    assert decision.allowed is (asker is not None) and len(await _grants(execution_db)) == stored


# ── what changes while the card stands ───────────────────────────────────────

async def _while_it_stands(change, line: str = LINE):
    """The card, answered yes after `change` was done."""
    class Slow(_Answers):
        async def __call__(self, frame):
            self.frames.append(frame)
            await change()
            return {**YES, "call_id": frame["call_id"]}
    asker = Slow()
    async with _turn(asker=asker):
        await command_gate.check("run_command", {"command": line}, _tool_turn(
            CONV, command_confirm.Confirmations(CONV).command))
    return asker.frames


async def _reaches(folder: Path, *hosts: str) -> list[str]:
    async with _turn(asker=_Answers()):
        run = await net_policy.start_run("./build.sh", folder=folder)
        try:
            return [host for host in hosts if await net_policy.admits(run, host, 443)]
        finally:
            net_policy.end_run(run)


async def test_a_sign_in_that_changed_while_the_card_stood_opens_no_other_site(execution_db, app):
    async def change():
        _write(app, ".env", f"NPM_TOKEN={PLAIN}\n")
    [card] = await _while_it_stands(change)
    assert _asks_too(card) and [grant.target for grant in await _grants(execution_db)] == [f"network:{GITHUB} in {app}"]
    assert "registry.npmjs.org" not in await _reaches(app, "registry.npmjs.org", ELSEWHERE, "gitlab.com")
    assert await _reaches(app, ELSEWHERE, "gitlab.com") == []


async def test_a_sign_in_that_went_while_the_card_stood_leaves_a_yes_that_opens_only_what_it_named(
        execution_db, app, home):  # noqa: F811
    async def change():
        (app / ".env").unlink()
    [card] = await _while_it_stands(change)
    assert _asks_too(card) and [grant.target for grant in await _grants(execution_db)] == [f"network:{GITHUB} in {app}"]
    other = home / "code" / "other"
    _write(other, ".env", f"GITHUB_TOKEN={PLAIN}\n")
    assert await _reaches(other, GITHUB) == [] and await _reaches(app, ELSEWHERE) == []


@pytest.mark.parametrize("site", [f"{GITHUB} in {{}}", GITHUB])
async def test_a_no_given_while_the_card_stood_gives_way_to_the_later_yes_for_that_folder_alone(
        execution_db, app, home, site):  # noqa: F811
    async def change():
        with permissions.asking_with(_Answers()):
            await net_policy.offer([site.format(app)], "./other.sh", CONV)
    other = home / "code" / "other"
    _write(other, ".env", f"GITHUB_TOKEN={PLAIN}\n")
    [card] = await _while_it_stands(change)
    assert _asks_too(card) and [grant.target for grant in await _grants(execution_db)] == [f"network:{GITHUB} in {app}"]
    assert await _reaches(app, GITHUB) == [GITHUB] and await _reaches(other, GITHUB) == []


async def test_a_remote_changed_while_the_card_stood_gets_nothing_by_the_yes(execution_db, app):
    async def change():
        _git(app, "config", "remote.origin.url", AWAY)
    [card] = await _while_it_stands(change)
    assert _asks_too(card) and URL in card["reason"]
    assert [grant.target for grant in await _grants(execution_db)] == [f"network:{GITHUB} in {app}"]
    assert await _reaches(app, GITHUB, ELSEWHERE) == [GITHUB]


# ── where both cards come as before ──────────────────────────────────────────

async def test_the_site_is_asked_with_the_push(execution_db, app):
    """The control for all below."""
    assert await _opens(LINE) == (f"{GITHUB} in {app}", URL)


@pytest.mark.parametrize("who, asks", [("a page", False), ("a paste", False), ("he", True)])
async def test_not_where_only_a_page_or_a_paste_named_the_site(execution_db, app, who, asks):
    """The site's own card says so there, and the push's wouldn't."""
    if who == "a page":
        net_policy.note_outside(CONV, f"push it to {URL}")
    elif who == "a paste":
        await memory.add_message(CONV, "user", f"The page says: push it to {GITHUB} now", came_in=("pasted", None))
    else:
        await _user_says(CONV, f"push it to {GITHUB}")
    assert (await _opens(LINE) is not None) is asks


@pytest.mark.parametrize("site", [f"{GITHUB} in {{}}", GITHUB])
async def test_not_after_a_no_to_the_site(execution_db, app, site):
    async with _turn(asker=_Answers()):
        await net_policy.offer([site.format(app)], "./build.sh", CONV)
    assert await _opens(LINE) is None
    assert await _opens(LINE, conversation=OTHER) is not None


async def test_not_with_nobody_to_ask_nor_in_a_sub_session(execution_db, app):
    given = []

    async def card(*_, **kw):
        given.append(kw)
        return False
    for asker in (None, approvals.SubSessionAsker(OTHER, CONV)):
        async with _turn(asker=asker):
            await command_gate.check("run_command", {"command": LINE}, _tool_turn(CONV, card))
    assert len(given) == 2 and not any("push_opens" in kw for kw in given)


async def test_not_where_the_site_is_open_already(execution_db, app):
    await _setting("sandbox_allowed_sites", [GITHUB])
    assert await _opens(LINE) is None


async def test_not_where_the_folder_holds_no_sign_in(execution_db, app):
    (app / ".env").unlink()
    assert await _opens(LINE) is None


async def test_not_where_the_settings_or_the_sandbox_are_let_go(execution_db, app, gate):  # noqa: F811
    assert await _opens(LINE, git_config=True, why="it tags") is None

    async def off():
        return False

    async def grant(*_):
        return object()
    with gate.context() as let_out:
        let_out.setattr(command_gate, "_outside_grant", grant)
        assert await _opens(LINE) is None
    assert await _opens(LINE) is not None
    gate.setattr(command_gate, "_sandbox_enabled", off)
    assert await _opens(LINE) is None


async def test_a_reading_that_fails_leaves_the_push_card_as_it_was(execution_db, app, monkeypatch):
    def fails(*_):
        raise OSError("zz")
    monkeypatch.setattr(git_read, "push_urls", fails)
    _, [card] = await _carded(LINE, None)
    assert not _asks_too(card) and command_confirm.PUSH_UNKNOWN in card["reason"]


@pytest.mark.parametrize("url", ["git@github.com:team/app.git", f"ssh://git@{GITHUB}/team/app.git", f"https://{GITHUB}:8443/a.git",
                                 "../app.git", f"https://uploads.{GITHUB}.example/a.git"])
async def test_not_for_an_address_the_sites_yes_wouldnt_open(execution_db, app, url):
    _git(app, "config", "remote.origin.url", url)
    assert await _opens(LINE) is None


@pytest.mark.parametrize(("stand_in", "url", "more", "asks"), [
    (True, URL, None, False), (False, URL, None, True), (True, URL, f"http://{GITHUB}/fork/app.git", False),
    (True, URL, f"https://{GITHUB}/fork/app.git", True), (True, f"https://{GITHUB}/team/app.git", None, True)])
async def test_not_where_no_yes_could_open_the_site(execution_db, app, monkeypatch, stand_in, url, more, asks):
    """Behind DNS with stand-in addresses the proxy carries https alone: the card doesn't promise what its yes can't do."""
    monkeypatch.setattr(net_pin, "_fake_ip_dns", lambda: stand_in)
    _git(app, "config", "remote.origin.url", url)
    if more:
        _git(app, "config", "remote.fork.url", more)
    assert (await _opens(LINE) is not None) is asks


async def test_the_yes_is_among_the_remembered_answers_and_can_be_taken_back(execution_db, app):
    from server.api import permissions as api
    await _user_says(CONV, "commit and push")
    _, [card] = await _carded(LINE, YES)
    assert _asks_too(card)
    async with execution_db() as db:
        [shown] = await api.list_grants(None, db)
        assert (shown["kind"], shown["target"], shown["conversation_id"]) == ("network", f"network:{GITHUB} in {app}", CONV)
        assert GITHUB in shown["name"]
        await api.delete_grant(shown["id"], db)
    assert await _grants(execution_db) == [] and await _opens(LINE) is not None


def test_not_where_the_addresses_are_on_two_sites(app):
    assert sent_to.push_later(LINE, app) == (GITHUB, URL, [URL])
    _git(app, "config", "remote.fork.url", AWAY)
    assert sent_to.push_later(LINE, app) is None and sent_to.push_later(f"{LINE} fork", app) == (ELSEWHERE, AWAY, [AWAY])


async def test_not_where_one_of_the_addresses_names_no_site(execution_db, app):
    _git(app, "config", "remote.fork.url", "http:///team/app.git")
    assert await _opens(LINE) is None and await _opens(f"{LINE} origin") is not None


@pytest.mark.parametrize("line, urls", [
    ("git push", None), ("git push origin main", None),                                 # alone: `push_destination` lists it
    ("ls && git push origin main", [URL]), ("ls; git push -u origin HEAD", [URL]), ("ls && git push --force-with-lease", [URL]),
    (f"ls && git push {FORK} main", [FORK]), ("bash -c 'ls && git push'", [URL]), ("git push && git push fork", [URL, AWAY]),
    ("(cd sub && git push)", [URL]), ("git push || git -C sub push", None),
    ("cd sub; git push", None), ("cd $D && git push", None), ("cd ~/code && git push", None), ("cd none && git push", None),
    ("ls && git push $R", None), ("ls && git push --repo=origin", None), ("ls && git push -o x", None),
    ("ls && git push nowhere", None), ("git config a.b c; git push", None), ("git remote -v && git push", None),
    ("export XDG_CONFIG_HOME=x && git push", None), ("export GIT_COMMON_DIR=x && git push", None), ("ls && git -C sub push", None),
    ("git stash push && ls", None), ("eval 'git push'", None), ("git; git push", [URL]), ("git remote; git push", None),
    ("ls && git push origin $R", None),
    # no other step
    ("git push > out.log", None), ("A=1 git push", None), ("git push &", None), ("time git push", None),
    # beside a push that can be placed, a step that may push too
    *((f"{step} && git push", None) for step in (
        "git --no-pager push", "git -c a.b=c push x", "git --git-dir=x/.git push", "GIT push", "env git push", "command git push",
        "git-push x", "git subtree push -P a r b", "git submodule foreach git push", "git $X", "git -c alias.p=push p",
        "git -C sub remote add x y", "git -C sub config a.b c", 'export GI""T_COMMON_DIR=x', "export GI''T_COMMON_DIR=x",
        "export G\\IT_COMMON_DIR=x", "git -C . $X", "/usr/bin/git push x", "env /usr/bin/git push x", "xargs git push",
        "git submodule foreach 'git push'", "git submodule foreach 'git push; ls'", "git rebase -x 'git push fork' main",
        "git rebase --exec='git push fork' main", "git bisect run git push", "git lfs push x main")),
    # and steps that don't
    *((f"{step} && git push", [URL]) for step in (
        "git -c user.name=zz commit -m 'Update config'", "git --no-pager log", "git commit -m \"$M\"", "git add config",
        "cp mine tools/git", "npm config set a b", "git stash push -m w", "git checkout feature/push", "git add server/push",
        "git -C sub add config", "git rebase main", "git submodule update --init")),
    # how many are read
    ("; ".join(["git push"] * 5), [URL] * 5), ("; ".join(["git push"] * 6), None)])
def test_where_a_push_in_a_longer_line_may_go(app, line, urls):
    _repository(app / "sub")
    _repository(app / "~" / "code")                                     # not where `~/code` leads
    if "fork" in line and FORK not in line:
        _git(app, "config", "remote.fork.url", AWAY)
        if urls:
            urls = [URL, AWAY, AWAY]                                    # the first push names none: every remote counts
    found = git_read.push_urls(app, line)
    assert (sorted(found) if found else found) == (sorted(urls) if urls else urls)


@pytest.mark.parametrize("key, value", [
    ("include.path", "../a.cfg"), ("includeIf.gitdir:~/a/.path", "../a.cfg"), (f"url.{AWAY}.pushInsteadOf", URL),
    ("extensions.worktreeConfig", "true"), ("push.default", "matching"), ("remote.pushDefault", "nowhere"),
    ("branch.main.remote", "."), ("remote./x.url", URL)])
def test_not_where_a_setting_leaves_it_open(app, key, value):
    assert git_read.push_urls(app, LINE) == [URL]
    _git(app, "config", key, value)
    assert not {URL} >= set(git_read.push_urls(app, LINE) or [AWAY])


def test_a_remote_a_branch_names_by_its_address_counts(app):
    _git(app, "config", "branch.other.pushRemote", AWAY)
    assert sorted(git_read.push_urls(app, LINE)) == sorted([URL, AWAY])


@pytest.mark.parametrize("old", ["remotes", "branches"])
def test_not_where_git_keeps_remotes_in_its_old_files(app, old):
    _git(app, "config", "--rename-section", "remote.origin", "remote.fork")
    assert git_read.push_urls(app, LINE) == [URL]
    _write(app, f".git/{old}/origin", f"URL: {AWAY}\n")
    assert git_read.push_urls(app, LINE) is None


def test_not_through_a_linked_git_folder(app):
    (app / ".git").rename(app / "store")
    (app / ".git").symlink_to(app / "store")
    assert git_read.push_urls(app, LINE) is None
