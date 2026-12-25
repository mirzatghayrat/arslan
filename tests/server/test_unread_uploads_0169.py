"""v0.1.69: a command Arslan can't read reaches, with no approval, only sites that serve downloads, by exact name: these
here (`UNREAD_HOSTS`), and those open to every command (`DOWNLOAD_HOSTS`: test_download_hosts_0169), not the built-in
sites that take uploads. What the user named, listed, remembered or allowed passes, and a command Arslan reads reaches
every built-in site, by exact name too."""
from __future__ import annotations

import shutil

import pytest

from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import command_sandbox, net_policy, permission_store, sandbox_proxy, terminal_exec
from server.services import terminal_policy as tp
from tests.server.sbx.test_net_a_proxy import CONV, _fresh, _online, _setting, _turn, _user_says, origin  # noqa: F401

DOWNLOADS = ["pypi.org", "files.pythonhosted.org", "static.crates.io", "index.crates.io", "codeload.github.com",
             "objects.githubusercontent.com", "release-assets.githubusercontent.com"]
UPLOADS = ["github.com", "api.github.com", "uploads.github.com", "gist.github.com", "registry.npmjs.org",
           "registry.yarnpkg.com", "crates.io", "rubygems.org", "upload.pypi.org", "test.pypi.org",
           "proxy.golang.org", "sum.golang.org"]
#: The ones a command Arslan reads asks for as well.
ASKED = ["uploads.github.com", "gist.github.com", "upload.pypi.org", "test.pypi.org", "proxy.golang.org", "sum.golang.org"]
HELP = "On a line of its own that Arslan can read"


FOLDER = None


@pytest.fixture(autouse=True)
def _empty_folder(tmp_path, monkeypatch):
    """Each run's work folder, which holds nothing: one that isn't known counts as holding a sign-in (v0.1.69)."""
    (folder := tmp_path / "empty").mkdir()
    monkeypatch.setitem(globals(), "FOLDER", folder)


async def _run(*, unread: bool = True, asks: bool = True) -> net_policy.Run:
    run = await net_policy.start_run("zz", unread=unread, folder=FOLDER)
    run.conversation_id, run.asks = CONV, asks
    return run


def test_the_two_lists_hold_what_they_say():
    """An allow list of its own: a site added to what a command Arslan reads may reach (`PACKAGE_HOSTS`, `READ_HOSTS`)
    isn't open to such a command by that. One added to `DOWNLOAD_HOSTS` is."""
    assert net_policy.UNREAD_HOSTS == set(DOWNLOADS)
    assert net_policy.PACKAGE_HOSTS == {*DOWNLOADS, *UPLOADS} - set(ASKED) | {"index.rubygems.org"}
    assert not net_policy.READ_HOSTS & (net_policy.UNREAD_HOSTS | net_policy.DOWNLOAD_HOSTS)
    assert not net_policy.PACKAGE_HOSTS & net_policy.DOWNLOAD_HOSTS


@pytest.mark.parametrize("spelled", [str, str.upper, lambda host: f"{host}."], ids=["as is", "capitals", "a dot after"])
@pytest.mark.parametrize("seen", [False, True], ids=["", "seen in outside content"])
async def test_what_it_reaches_by_the_built_in_lists(execution_db, spelled, seen):
    if seen:
        net_policy.note_outside(CONV, " ".join([*DOWNLOADS, *UPLOADS]))
    run = await _run()
    assert [host for host in [*DOWNLOADS, *UPLOADS] if await net_policy.admits(run, spelled(host))] == DOWNLOADS
    assert run.refused == UPLOADS[:net_policy._REFUSED_KEPT]
    read = await _run(unread=False)
    assert [host for host in [*DOWNLOADS, *UPLOADS] if not await net_policy.admits(read, spelled(host))] == ASKED


@pytest.mark.parametrize("host", DOWNLOADS)
async def test_a_name_under_a_download_site_is_not_that_site(execution_db, host):
    assert not await net_policy.admits(await _run(), f"cdn.{host}")
    assert not await net_policy.admits(await _run(unread=False), f"cdn.{host}")


@pytest.mark.parametrize("how", ["named", "listed", "remembered", "allowed"])
async def test_a_site_the_user_approved_passes(execution_db, how):
    if how == "named":
        await _user_says(CONV, "Clone https://github.com/zz/zz and build it")
    elif how == "listed":
        await _setting("sandbox_allowed_sites", ["github.com"])
    else:
        async with execution_db() as db:
            await (permission_store.add_rule(db, "network", "network:github.com") if how == "remembered" else
                   permission_store.add_grant(db, CONV, "", "network", "network:github.com"))
            await db.commit()
    run = await _run()
    assert await net_policy.admits(run, "github.com") and run.refused == []
    assert await net_policy.admits(run, "api.github.com")                               # and what is under it
    assert not await net_policy.admits(run, "registry.npmjs.org")
    assert len(run.remembered) == (how == "remembered")                                 # its use is counted


@pytest.mark.parametrize("host", ["proxy.golang.org", "sum.golang.org"])
async def test_the_go_relays_need_this_conversations_yes_as_before(execution_db, host):
    """v0.1.69: this conversation's yes, or the user's own word for it, as any site."""
    assert not await net_policy.admits(await _run(), host)
    async with execution_db() as db:
        await permission_store.add_grant(db, CONV, "", "network", f"network:{host}")
        await db.commit()
    assert await net_policy.admits(await _run(), host)
    await _setting("sandbox_allowed_sites", [host])
    run = await _run()
    run.conversation_id = "another"
    assert await net_policy.admits(run, host)


NO = {"approved": False, "by": "mac"}
YES = {"approved": True, "scope": "conversation", "by": "mac"}


async def _told(hosts, answer: dict | None, *, conversation: str = CONV, unread: bool = True) -> str:
    """All a result says of the sites a run was refused; `answer`: the card's (None: nobody to ask)."""
    async def ask(frame):
        return {**answer, "call_id": frame["call_id"]}
    async with _turn(conversation, asker=ask if answer else None):
        return f"{net_policy.refusal_note(hosts, unread=unread)} {await net_policy.offer(hosts, 'zz', conversation, unread=unread)}"


@pytest.mark.parametrize("answer,helps", [(YES, True), (None, True), (NO, False), ({"approved": False, "by": None}, False),
                                          ({"approved": False, "by": None, "away": True}, False)],
                         ids=["yes", "nobody to ask", "no", "not answered", "away: no card opens"])
async def test_the_way_without_the_question_is_not_told_after_a_no(execution_db, answer, helps):
    told = await _told(["registry.npmjs.org"], answer)
    assert told.count(HELP) == helps and "registry.npmjs.org was refused" in told
    assert HELP not in await _told(["registry.yarnpkg.com"], answer, unread=False)


async def test_with_nobody_to_ask_an_earlier_no_of_the_conversation_still_counts(execution_db):
    await _told(["registry.npmjs.org", "crates.io"], NO)            # one card for both, one row
    assert HELP not in await _told(["registry.npmjs.org"], None)
    told = await _told(["crates.io", "github.com"], None)
    assert "a command reaches github.com without this question" in told
    assert HELP in await _told(["registry.npmjs.org"], None, conversation="another")


@pytest.mark.parametrize("answer", [YES, None], ids=["yes", "nobody to ask"])
async def test_it_names_only_what_an_install_or_a_clone_reads_from(execution_db, answer):
    fetched = {"github.com", "api.github.com", "registry.npmjs.org", "registry.yarnpkg.com", "crates.io", "rubygems.org"}
    for host in [*UPLOADS, "zz.example"]:
        told = await _told([host], answer)
        assert (f"a command reaches {host} without this question" in told) is (host in fetched), host
        assert (HELP in told) is (host in fetched), host


COMMANDS = {"git": ("git clone https://github.com/zz/zz.git got", "github.com"),
            "npm": ("npm install --fetch-retries=0 --no-audit --no-fund --cache ./cache zz-stand-in", "registry.npmjs.org")}


@pytest.mark.parametrize("tool,yes", [("git", True), ("npm", True), ("git", False)])
async def test_a_clone_or_an_install_in_such_a_line_asks_once_and_passes_after_the_yes(
        execution_db, monkeypatch, tmp_path, origin, tool, yes):  # noqa: F811
    """The real tool behind a script started by its path, the real gate and proxy; a stand-in answers for the site."""
    if shutil.which(tool) is None:
        pytest.skip(f"no {tool} on this machine")
    command, host = COMMANDS[tool]
    (tmp_path / "package.json").write_text("{}")
    (tmp_path / "build.sh").write_text("#!/bin/sh\necho built\n")
    (tmp_path / "build.sh").chmod(0o755)
    command = f"./build.sh && {command}"
    assert tp.ask_rules(command, cwd=str(tmp_path)) == {tp.UNREADABLE}
    port, got = origin
    frames = []

    class Run:
        key = "run_command"

        async def execute(self, args):
            return await terminal_exec.run(args["command"], cwd=tmp_path, sandbox=True)

    async def answer(value):
        return value

    async def ask(frame):
        frames.append(frame)
        return {**(YES if yes else NO), "call_id": frame["call_id"]}

    async def no_card(*_args, **_kw):
        raise AssertionError("no card before the run")
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(sandbox_proxy, "listening_ports", lambda: [8000])
    monkeypatch.setattr(command_gate, "_sandbox_enabled", lambda: answer(True))
    monkeypatch.setattr(command_gate, "_asks_for_everything", lambda: answer(False))
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", Run())

    async def once() -> dict:
        return await tool_loop._run_tool("run_command", {"command": command}, "{}", ToolTurn(
            resolve_tools=lambda: answer([{"key": "run_command", "description": "run"}]), emit=lambda e: None,
            tool_timeout_s=60, tool_trace=[], convo=[], confirm_command=no_card, conversation_id=CONV))
    async with _online(monkeypatch, port), _turn(asker=ask):
        first = await once()
        assert [frame["target"] for frame in frames] == [f"network:{host}"] and got == [], first
        assert "built" in first["stdout"] and (HELP in str(first)) is yes
        if not yes:
            return
        assert f"The user allowed {host}" in first["network_note"]
        second = await once()
    assert len(frames) == 1 and got and got[0].startswith(b"\x16\x03") and host.encode() in got[0], second
