"""Rule 3 of docs/specs/2026-12-23-slow-commands.md, for the kind "unread" (v0.1.69): while a command Arslan can't
fully read runs, other commands and the file tools start in its conversation; nothing else does, since such a command
reaches every port on this Mac but the ones Arslan listened on as it started. So starting a command, or a file tool,
never makes Arslan open another."""
from __future__ import annotations

import ast
import asyncio
import contextlib
import itertools
import re
import socket
import sys
from pathlib import Path

import pytest

from server.db import session as db_session
from server.db.models import Run
from server.registry import tool_defs
from server.registry.executors import EXECUTORS
from server.services import (background_tasks, command_sandbox, execution_context, net_policy, permissions,
                             sandbox_proxy, terminal_exec)
from tests.server.test_background_tasks_1266 import CONV, _ended, _group_gone, _run, wired  # noqa: F401 — a fixture
from tests.server.test_slow_commands import (Model, _yes, app_folder, carrying, quick, results,  # noqa: F401 — fixtures
                                             turn)
from tests.server.test_s2a3_wire import STAND_IN, unread  # noqa: F401 — a fixture
from tests.server.test_two_minutes import ANSWERED_BY_THE_LOOP

SLOW = "echo started; sleep 30"


async def _unread(command: str = SLOW, **args) -> background_tasks.Task:
    with carrying("unread"):
        out = await _run({"command": command, **args})
    return background_tasks.get(out["background_task"], CONV)


# ── which tools: one list of what is allowed, and every other tool knowingly refused ────────────────────────────────

ALLOWED = {"run_command", "search_files", "write_file", "edit_file", "move_to_trash", "attach_file"}
#: Every other tool, by why it stays refused. A new tool is in neither list, so it is refused and the test below fails
#: until someone has looked at whether it can make Arslan open a port.
REFUSED = {
    # Arslan opens a port for its browser: `browser_proxy.PublicTunnel`
    "browser_open", "browser_look", "browser_back", "browser_click", "browser_type", "browser_select", "browser_press",
    "web_extract",
    # They start programs of their own, or act in ones that listen where they like
    "verify", "propose_capability", "mcp_*", "run_python", "mac_list_shortcuts", "mac_run_shortcut", "mac_applescript",
    "desktop_apps", "desktop_access", "desktop_look", "desktop_click", "desktop_type", "desktop_select",
    "desktop_scroll", "desktop_open", "desktop_batch", "desktop_menu", "desktop_press", "desktop_takeover",
    # Work of its own, which may do any of the above
    "start_sub_session", "start_background_work", "schedule_task",
    # Other machines
    "ssh_probe", "ssh_run", "enroll_node", "scan_local_network",
    # No port seen, and refused all the same: none is needed beside a long command
    "web_search", "render_chart", "recall", "remember", "conversation_search", "memory_note", "task_progress",
    "stop_background_work", "read_skill", "propose_plan_change", "find_capability", "create_skill", "import_memories",
    "whats_new", "progress_report", "list_my_capabilities", "list_nodes", "list_my_tasks", "cancel_task",
    # Not a tool of its own: what it names is asked for
    "use_tool", "escalate",
}


def _registered() -> set[str]:
    return {*EXECUTORS, *(tool.name for tool in tool_defs.TOOLS), *tool_defs.UNLISTED, *ANSWERED_BY_THE_LOOP, "mcp_*"}


async def test_every_tool_is_allowed_beside_it_or_knowingly_refused(quick):  # noqa: F811
    assert background_tasks.BESIDE_UNREAD == ALLOWED
    goes_on = background_tasks.STARTS_NOTHING | ALLOWED
    assert not goes_on & REFUSED
    assert _registered() - goes_on == REFUSED, "look at whether the new tool can make Arslan open a port"
    task = await _unread("sleep 30")
    for tool in _registered():
        refused = background_tasks.beside(tool, CONV)
        assert (refused is None) is (tool in goes_on), tool
        if refused is not None:
            assert refused["code"] == "command_running" and task.id in refused["error"]
    for later in ("mcp_3_navigate", "a tool added later"):
        assert background_tasks.beside(later, CONV)["code"] == "command_running"


async def test_commands_and_the_file_tools_work_beside_it_and_the_rest_waits(quick):  # noqa: F811
    task = await _unread()
    (quick["ws"] / "note.txt").write_text("find me")
    model = Model([("run_command", {"command": "echo beside > beside.txt"}),
                   ("write_file", {"path": "made.txt", "content": "one"}),
                   ("edit_file", {"path": "note.txt", "old_string": "find me", "new_string": "found"}),
                   ("search_files", {"query": "found"}), ("web_search", {"query": "x"})])
    ran = await turn(model, tools=("run_command", "write_file", "edit_file", "search_files", "web_search"),
                     confirm_workspace_write=_yes)
    for tool in ("run_command", "write_file", "edit_file", "search_files"):
        assert results(ran, tool)[0]["ok"] is True, results(ran, tool)
    assert (quick["ws"] / "beside.txt").read_text() == "beside\n" and (quick["ws"] / "made.txt").read_text() == "one"
    assert "note.txt" in str(results(ran, "search_files")[0])
    [waits] = results(ran, "web_search")
    assert waits["code"] == "command_running" and waits["executed"] is False
    assert background_tasks.get(task.id).state == "running"


# ── two of them ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_two_of_them_run_beside_each_other_and_each_ends_by_itself(quick, monkeypatch):  # noqa: F811
    runs, real = [], net_policy.start_run

    async def start_run(*args, **kw):
        runs.append(await real(*args, **kw))
        return runs[-1]

    async def port():
        return 9
    monkeypatch.setattr(net_policy, "start_run", start_run)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    monkeypatch.setattr(background_tasks, "ALONE_LIFE_S", 8)
    one, two = await _unread("echo one; sleep 60 & sleep 60"), await _unread("echo two; sleep 60 & sleep 60")
    assert one.id != two.id and one.group != two.group and one.log.path != two.log.path
    assert runs[0].token != runs[1].token and [run.unread for run in runs] == [True, True]
    assert two.started > one.started and (one.hour, two.hour) == (True, True)
    assert two.row()["stops_at"] - one.row()["stops_at"] == pytest.approx(two.started - one.started)
    assert await background_tasks.stop(one, by="model") is True
    assert _group_gone(one.group) and not _group_gone(two.group)
    assert net_policy.run_for(runs[0].token) is None and net_policy.run_for(runs[1].token) is runs[1]
    # The first one's end frees nothing: the second still runs
    refused = background_tasks.beside("web_search", CONV)
    assert two.id in refused["error"] and one.id not in refused["error"]
    await _ended(two.id, within=20)
    assert two.state == "time_limit" and _group_gone(two.group) and two.log.path.read_text().split() == ["two"]
    assert background_tasks.beside("web_search", CONV) is None


async def test_the_refusal_names_every_one_that_runs(quick):  # noqa: F811
    one, two = await _unread("sleep 30"), await _unread("sleep 31")
    said = background_tasks.beside("browser_open", CONV)["error"]
    assert f"{one.id} (`sleep 30`) and {two.id} (`sleep 31`) are still running" in said
    assert background_tasks.beside("browser_open", "another") is None


# ── the two kinds that keep the full rule, in both directions ───────────────────────────────────────────────────────

FULL = ["git_config", "app_data"]


@pytest.mark.parametrize("kind", FULL)
async def test_neither_of_the_other_kinds_starts_beside_an_unread_command(quick, app_folder, kind):  # noqa: F811
    task = await _unread()
    with carrying(kind, app_folder):
        out = await _run({"command": "touch beside.txt"})
    assert out["code"] == "command_running" and out["executed"] is False
    assert task.id in out["error"] and f"has to run alone, because {background_tasks.ALONE[kind]}" in out["error"]
    assert not (quick["ws"] / "beside.txt").exists()
    await background_tasks.stop(task, by="model")
    with carrying(kind, app_folder):
        assert (await _run({"command": "touch beside.txt"}))["ok"] is True


@pytest.mark.parametrize("second", ["unread", "git_config", "app_data", None])
@pytest.mark.parametrize("kind", FULL)
async def test_nothing_starts_beside_one_of_the_other_kinds(quick, app_folder, kind, second):  # noqa: F811
    with carrying(kind, app_folder):
        await _run({"command": SLOW})
    for tool in _registered() - background_tasks.STARTS_NOTHING:
        said = background_tasks.beside(tool, CONV)["error"]
        assert f"nothing else starts in this conversation, because {background_tasks.ALONE[kind]}" in said, tool
    if second is None:
        out = await _run({"command": "touch beside.txt"})
    else:
        with carrying(second, app_folder):
            out = await _run({"command": "touch beside.txt"})
    assert out["code"] == "command_running" and not (quick["ws"] / "beside.txt").exists()


@pytest.fixture
def running(monkeypatch):
    """`running(kinds)`: a command of these kinds at once runs here, in the background."""
    async def run(kinds, folder):
        with contextlib.ExitStack() as marks:
            for kind in kinds:
                marks.enter_context(carrying(kind, folder))
            out = await _run({"command": SLOW})
        return background_tasks.get(out["background_task"], CONV)
    return run


@pytest.mark.parametrize("kinds", [pair for pair in itertools.product(background_tasks.ALONE, repeat=2)],
                         ids="+".join)
async def test_a_command_of_two_kinds_goes_by_the_strictest(quick, app_folder, running, kinds):  # noqa: F811
    """One rule over every pair, a kind added to `ALONE` too: what starts beside it is what both let start."""
    assert set(background_tasks.BESIDE) <= set(background_tasks.ALONE)
    task = await running(kinds, app_folder)
    both = frozenset.intersection(*(frozenset(background_tasks.BESIDE.get(kind, ())) for kind in kinds))
    starts = {tool for tool in _registered() if background_tasks.beside(tool, CONV) is None}
    assert starts == background_tasks.STARTS_NOTHING | both
    assert task.alone in kinds and task.unread is ("unread" in kinds)
    second = await _run({"command": "touch beside.txt"})
    assert (second.get("code") != "command_running") is ("run_command" in both)
    assert (quick["ws"] / "beside.txt").exists() is ("run_command" in both)


async def test_a_kind_added_later_goes_by_the_table(quick, app_folder, running, monkeypatch):  # noqa: F811
    monkeypatch.setitem(background_tasks.ALONE, "later", "a reason")        # and `_alone_for` marks no command with it
    task = await running(("unread",), app_folder)
    assert task.alone == "unread"
    monkeypatch.setitem(background_tasks.BESIDE, "later", frozenset({"search_files"}))
    task.alone = "later"
    starts = {tool for tool in _registered() if background_tasks.beside(tool, CONV) is None}
    assert starts == background_tasks.STARTS_NOTHING | {"search_files"}


async def test_one_of_two_kinds_waits_for_what_runs_too(quick, app_folder, running):  # noqa: F811
    task = await _unread()
    with carrying("unread"), carrying("app_data", app_folder):
        out = await _run({"command": "touch beside.txt"})
    assert out["code"] == "command_running" and task.id in out["error"]
    assert background_tasks.ALONE["app_data"] in out["error"] and not (quick["ws"] / "beside.txt").exists()


@pytest.mark.parametrize("kinds", [("unread",), ("unread", "app_data"), ("unread", "git_config"), ("app_data",)],
                         ids="+".join)
async def test_the_sites_it_was_refused_are_asked_for_as_an_unread_commands(
        quick, app_folder, running, monkeypatch, kinds):  # noqa: F811
    asked = []

    async def offer(_hosts, _command, _conversation, **kw):
        asked.append(kw["unread"])
        return ""
    monkeypatch.setattr(net_policy, "offer", offer)
    task = await running(kinds, app_folder)
    await background_tasks.stop(task, by="user")
    task.outcome["net_refused"] = ["zz.example"]
    await turn(Model([("process", {"action": "read", "id": task.id})]))
    assert asked == ["unread" in kinds]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
async def test_an_unread_command_with_an_apps_folder_open_runs_alone_through_its_real_gate(
        quick, unread, monkeypatch, tmp_path):  # noqa: F811
    home = tmp_path.resolve() / "home"
    (home / "Library/Messages").mkdir(parents=True)
    (home / "Library/Messages/chat.txt").write_text("private")
    monkeypatch.setenv("HOME", str(home))

    async def ask(frame):
        return {"approved": True, "by": "mac", "scope": "once", "note": "", "call_id": frame.get("call_id")}
    both = {"command": f"{STAND_IN}; cat ~/Library/Messages/chat.txt; sleep 30", "why": "to test",
            "app_data_once": "~/Library/Messages"}
    model = Model([("run_command", both)], [("run_command", {"command": "touch beside.txt"}),
                                            ("run_command", {"command": f"{STAND_IN}; touch beside.txt"})])
    with permissions.asking_with(ask):
        out = await turn(model)
    first, *others = results(out)
    assert first["handed_back"] is True and first["stdout"].strip().endswith("private"), first
    task = background_tasks.get(first["background_task"], CONV)
    assert (task.alone, task.unread) == ("app_data", True)
    assert [(one["code"], one["executed"]) for one in others] == [("command_running", False)] * 2
    assert not (quick["ws"] / "beside.txt").exists() and task.state == "running"


@pytest.mark.parametrize("asks", ["git_config", "a stored git_config grant", "app_data"])
async def test_one_that_has_to_run_alone_is_refused_before_its_card(quick, monkeypatch, asks):  # noqa: F811
    async def no_card(*_args, **_kw):
        raise AssertionError("no card for a command that can't start")

    async def granted(request, *_args):
        return object() if asks.startswith("a stored") and request.kind == "git_config" else None
    task = await _unread()
    monkeypatch.setattr(permissions, "decide", no_card)
    monkeypatch.setattr(permissions, "standing", granted)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    args = {"git_config": {"git_config": True}, "app_data": {"app_data_once": "~/Library/Mail"}}.get(asks, {})
    uploads = "curl -T note.txt https://example.invalid/"          # it asks by itself, whatever it is allowed
    out = await turn(Model([("run_command", {"command": uploads, "why": "to test", **args})]),
                     confirm_command=no_card)
    [refused] = results(out)
    kind = "app_data" if asks == "app_data" else "git_config"
    assert refused["code"] == "command_running" and task.id in refused["error"]
    assert background_tasks.ALONE[kind] in refused["error"] and refused["executed"] is False


# ── what is said ────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_hand_back_says_what_goes_on_beside_it(quick):  # noqa: F811
    with carrying("unread"):
        out = await _run({"command": SLOW})
    said = out["note"].split("when it ends. ")[1]
    assert said.startswith("While it runs, reading, the process tool, other commands and the file tools still work in "
                           "this conversation; a command that has to run alone, and every other tool, doesn't start "
                           "until it ends, because Arslan can't fully read it. It is stopped 60 min after its start")
    assert "It runs alone" not in out["note"]


# ── no command and no file tool makes Arslan open a port ────────────────────────────────────────────────────────────

@pytest.fixture
def opened(monkeypatch):
    """Every port this process starts to listen on, closed again since or not."""
    seen, real = [], socket.socket.listen

    def listen(self, *args):
        real(self, *args)
        if self.family in (socket.AF_INET, socket.AF_INET6):
            seen.append(self.getsockname()[1])
    monkeypatch.setattr(socket.socket, "listen", listen)
    return seen


HOW = {"in its call": {}, "handed back": {}, "in the background": {"run_in_background": True}}


@pytest.mark.parametrize("network", [True, False])
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("kind", ["readable", "unread"])
async def test_no_command_makes_arslan_open_a_port(quick, opened, kind, how, network):  # noqa: F811
    """The proxy's port is there before an unread command starts, so it is among what its profile was made with; from
    then on no command opens another, whatever its kind and wherever it ends up."""
    offline = terminal_exec.OFFLINE.set(not network)
    try:
        if not network:                         # nor is the proxy started for a command without network
            await _run({"command": "echo hi"})
            assert opened == []
    finally:
        terminal_exec.OFFLINE.reset(offline)
    await _unread("sleep 30")
    before = list(opened)
    assert before == [sandbox_proxy._proxy.port]
    ports = sandbox_proxy.listening_ports() if sys.platform == "darwin" else None
    offline = terminal_exec.OFFLINE.set(not network)
    try:
        args = {"command": "echo hi" if how == "in its call" else "echo hi; sleep 30", **HOW[how]}
        if kind == "unread":
            with carrying("unread"):
                out = await _run(args)
        else:
            out = await _run(args)
    finally:
        terminal_exec.OFFLINE.reset(offline)
    runs = network or command_sandbox.available()           # without a sandbox nothing keeps it offline: not started
    assert ("background_task" in out) is (runs and how != "in its call"), out
    ran = await turn(Model([("write_file", {"path": "made.txt", "content": "one"}), ("search_files", {"query": "one"}),
                            ("run_command", {"command": "echo out", "outside_sandbox": True, "why": "to test"})]),
                     tools=("write_file", "search_files", "run_command"), confirm_workspace_write=_yes)
    assert all(step["result"]["ok"] for step in ran["tool_trace"]), ran["tool_trace"]
    assert opened == before
    if ports is not None:           # as the profiles read them; an earlier test's proxy may close meanwhile
        assert set(before) <= set(sandbox_proxy.listening_ports()) <= set(ports)


async def test_the_proxy_stays_where_it_is_while_an_unread_command_runs(monkeypatch, opened):
    """The one way a command could open a port later: a system proxy set meanwhile to the proxy's own number makes it
    move. Not while an unread command runs: the next command is offline instead."""
    sandbox_proxy._reset_for_tests()
    taken = []
    monkeypatch.setattr(sandbox_proxy, "system_proxies", lambda: [f"http://127.0.0.1:{port}" for port in taken])
    try:
        first = await sandbox_proxy.port()
        with net_policy.ports_closed():
            taken.append(first)
            assert await sandbox_proxy.port() is None and opened == [first] and sandbox_proxy.held()
        moved = await sandbox_proxy.port()
        assert moved not in (None, first) and opened[-1] == moved
    finally:
        await sandbox_proxy.shutdown()
        sandbox_proxy._reset_for_tests()


@pytest.mark.parametrize("ends", ["runs", "fails", "is cancelled", "is one Arslan reads"])
async def test_it_stays_from_the_moment_its_ports_are_read_until_the_command_is_over(
        quick, monkeypatch, tmp_path, ends):  # noqa: F811
    """Its profile is built after the proxy's port is known and before it has a token: it counts already then, and no
    longer once it is over, however that came."""
    seen, building, go = [], asyncio.Event(), asyncio.Event()

    async def in_thread(*_args, **_kw):
        seen.append(net_policy.unread_runs())
        building.set()
        await go.wait()
        if ends == "fails":
            raise RuntimeError("no profile")
        return []
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    with contextlib.nullcontext() if ends == "is one Arslan reads" else carrying("unread"):
        start = asyncio.ensure_future(terminal_exec.run("echo hi", cwd=tmp_path, sandbox=True))
    await building.wait()
    assert seen == [ends != "is one Arslan reads"] and net_policy._runs == {}
    start.cancel() if ends == "is cancelled" else go.set()
    [out] = await asyncio.gather(start, return_exceptions=True)
    assert isinstance(out, {"fails": RuntimeError, "is cancelled": asyncio.CancelledError}.get(ends, dict))
    assert not net_policy.unread_runs()


async def test_one_the_proxy_would_have_to_move_for_is_told_so(quick, monkeypatch):  # noqa: F811
    """Its proxy started long ago: what keeps it from the network is the command that runs."""
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(command_sandbox, "wrapper", lambda *_a, **_kw: ["/usr/bin/env"])
    sandbox_proxy._reset_for_tests()
    taken = []
    monkeypatch.setattr(sandbox_proxy, "system_proxies", lambda: [f"http://127.0.0.1:{port}" for port in taken])
    await _unread()
    taken.append(sandbox_proxy._proxy.port)
    model = Model([("run_command", {"command": "echo out"})], [("run_command", {"command": "echo out; sleep 30"})])
    for out in results(await turn(model)):
        assert out["offline"] is True and out["network_note"] == sandbox_proxy.HELD_NOTE, out


@pytest.fixture
def scratch_trash(monkeypatch, tmp_path):
    """A scratch home with its Trash; a move to any other fails before it happens."""
    from server.services import artifact_store, delete_to_trash
    home, real = tmp_path.resolve() / "home", delete_to_trash.trash_folder
    (home / ".Trash").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "store")

    def trash_folder(path):
        trash = real(path)
        assert trash == home / ".Trash", trash
        return trash
    monkeypatch.setattr(delete_to_trash, "trash_folder", trash_folder)
    return home / ".Trash"


async def test_no_file_tool_makes_arslan_open_a_port(quick, scratch_trash, opened):  # noqa: F811
    async with db_session.AsyncSessionLocal() as db:
        db.add(run := Run(conversation_id=CONV, user_message="x", status="recording"))
        await db.commit()
    await _unread("sleep 30")
    before = list(opened)
    ports = sandbox_proxy.listening_ports() if sys.platform == "darwin" else None
    calls = [("write_file", {"path": "made.txt", "content": "one"}),
             ("edit_file", {"path": "made.txt", "old_string": "one", "new_string": "two"}),
             ("search_files", {"query": "two"}), ("attach_file", {"path": "made.txt"}),
             ("move_to_trash", {"paths": ["made.txt"], "why": "to test"})]
    assert {name for name, _args in calls} == ALLOWED - {"run_command"}

    async def ask(_frame):              # where there is no sandbox, a move to the Trash asks here
        return {"approved": True, "by": "mac"}
    with execution_context.bind_run(run.id), permissions.asking_with(ask):
        ran = await turn(Model(*([call] for call in calls)), tools=[name for name, _args in calls],
                         confirm_workspace_write=_yes)
    assert [(step["tool"], step["result"]["ok"]) for step in ran["tool_trace"]] == [(name, True) for name, _a in calls], ran
    assert (scratch_trash / "made.txt").read_text() == "two" and not (quick["ws"] / "made.txt").exists()
    assert opened == before == [sandbox_proxy._proxy.port]
    if ports is not None:
        assert set(sandbox_proxy.listening_ports()) <= set(ports)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
@pytest.mark.parametrize("why", ["started offline", "no proxy"])
async def test_one_without_network_reaches_no_port_opened_beside_it(quick, monkeypatch, opened, why):  # noqa: F811
    """No proxy was there as it started, so a command online beside it makes Arslan open one. That is in nobody's
    reach here: its profile has no network, loopback included."""
    profiles, build, port = [], command_sandbox.commands_profile, sandbox_proxy.port

    def commands_profile(*args, **kw):
        profiles.append(build(*args, **kw))
        return profiles[-1]

    async def none():
        return None
    monkeypatch.setattr(command_sandbox, "commands_profile", commands_profile)
    offline = terminal_exec.OFFLINE.set(why == "started offline")
    if why == "no proxy":
        monkeypatch.setattr(sandbox_proxy, "port", none)
    try:
        task = await _unread("while ! [ -s ports ]; do sleep 0.2; done; for p in $(cat ports); do for a in 127.0.0.1 ::1; "
                             "do /usr/bin/nc -z -w 2 $a $p && echo open || echo shut; done; done")
    finally:
        terminal_exec.OFFLINE.reset(offline)
        monkeypatch.setattr(sandbox_proxy, "port", port)
    assert task.alone == "unread" and opened == [] and not net_policy.unread_runs()
    [text] = profiles
    assert text.count("(deny network*)") == 1 and "(allow network" not in text and "localhost" not in text
    service = await asyncio.create_subprocess_exec(             # another program's port, open to a command with network
        sys.executable, "-c", "import socket, time\ns = socket.create_server(('127.0.0.1', 0), backlog=9)\n"
        "print(s.getsockname()[1], flush=True)\ntime.sleep(60)", stdout=asyncio.subprocess.PIPE)
    try:
        there = int(await service.stdout.readline())
        beside = await _run({"command": f"/usr/bin/nc -z -w 2 127.0.0.1 {there} && echo open"})
        assert beside["stdout"].strip() == "open", beside
        assert opened == [sandbox_proxy._proxy.port]
        (quick["ws"] / "ports").write_text(f"{there} {opened[0]}")
        await _ended(task.id)
    finally:
        service.kill()
        await service.wait()
    assert task.log.path.read_text().split() == ["shut"] * 4


#: Where the server's own code opens a port. The trial server is a process of its own.
LISTENERS = {"server/mcp/oauth_loopback.py", "server/services/browser_proxy.py", "server/services/sandbox_proxy.py",
             "server/activation_trial_entry.py"}
_OPENS = re.compile(r"^(start_server|create_server|start_unix_server|create_unix_server|create_datagram_endpoint|listen|"
                    r"serve_forever|HTTPServer|ThreadingHTTPServer|TCPServer|ThreadingTCPServer)$")


def test_the_places_that_open_a_port_are_the_ones_looked_at():
    """A new one is looked at with BESIDE_UNREAD: does a command or a file tool open it?"""
    root, found = Path(__file__).parents[2], set()
    for path in [*(root / "server").rglob("*.py"), *(root / "arslan").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            of = getattr(getattr(node.func, "value", None), "id", "")
            if _OPENS.match(name) and of != "event":            # SQLAlchemy's `event.listen`
                found.add(str(path.relative_to(root)))
    assert found == LISTENERS
