"""v0.1.66 (the restriction review's loosening 2, docs/plans/0166/unread-commands-online.md): a command Arslan can't
read, with no card, runs online through the proxy instead of offline, where a card can follow its run. Its proxy run
(`Run.unread`) reaches only approved sites: an `unknown` host is refused as `outside_only` is, and the card after the
run says why. `network: true` takes the same path. It stays offline with nobody to ask, in a sub-session,
in plan mode and wrap-up."""
from __future__ import annotations

import sys

import pytest

from server.orchestrator import command_gate
from server.services import net_policy, permission_store, terminal_exec
from server.services import terminal_policy as tp
from tests.server import test_s2a3_wire as wire
from tests.server.sbx.test_net_a_proxy import _user_says
from tests.server.test_s2a3_wire import STAND_IN, WHY, _cards, _gate, unread  # noqa: F401  (a fixture)


class _Exec(wire._Exec):
    async def execute(self, args):
        result = await super().execute(args)
        self.ran[-1]["unread"] = terminal_exec.UNREAD.get()
        return result


@pytest.fixture(autouse=True)
def _seen(monkeypatch):
    monkeypatch.setattr(wire, "_Exec", _Exec)
    net_policy._reset_for_tests()
    yield
    net_policy._reset_for_tests()


ASKER = object()           # someone to ask: a card can follow the run


# ── the gate ────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("args", [{"command": STAND_IN}, {"command": STAND_IN, "network": True}],
                         ids=["plain", "network: true"])
async def test_an_unread_command_runs_online_with_no_card(unread, monkeypatch, args):  # noqa: F811
    asked: list = []
    ex, result, steps = await _gate(monkeypatch, args, _cards(asked, True), asker=ASKER)
    assert asked == [] and ex.ran == [{"offline": False, "outside": False, "unread": True}]
    assert "offline_reason" not in result and "offline" not in steps[-1]
    note = result["network_note"]
    assert WHY in note and "only sites the user approved" in note


@pytest.mark.parametrize("why", ["nobody to ask", "a sub-session"])
async def test_it_stays_offline_where_no_card_can_follow(unread, monkeypatch, why):  # noqa: F811
    asker = ASKER
    if why == "nobody to ask":
        asker = None
    else:
        # #1104 review: a real sub-session's command (its own folder), not `_unread_goes_online` patched
        from server.services import settings_service
        monkeypatch.setattr(settings_service, "run_sub_folder", lambda: ("zz-sub",))
    ex, result, steps = await _gate(monkeypatch, {"command": STAND_IN}, _cards([], True), asker=asker)
    assert ex.ran == [{"offline": True, "outside": False, "unread": False}]
    assert result["offline_reason"] == tp.UNREADABLE


async def _never(_d):
    return False


async def test_a_sub_session_never_goes_online():
    """With someone to ask, only `own` (a sub-session's command) keeps it offline."""
    from server.services import permissions

    async def asker(frame):
        return {"approved": False}

    class _D:
        own = True
    with permissions.asking_with(asker):
        assert await command_gate._unread_goes_online(_D()) is False
        _D.own = False
        assert await command_gate._unread_goes_online(_D()) is True


async def test_a_command_it_reads_is_not_marked(monkeypatch):
    wire._clear_reading()
    ex, _, _ = await _gate(monkeypatch, {"command": STAND_IN}, _cards([], True), asker=ASKER)
    assert ex.ran == [{"offline": False, "outside": False, "unread": False}]


# ── the proxy ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def _run(*, unread_run: bool, asks: bool = True) -> net_policy.Run:
    run = await net_policy.start_run("zz", judged=True, unread=unread_run)
    run.conversation_id, run.asks = "c-unread", asks
    return run


@pytest.mark.parametrize("host", ["pypi.org", "files.pythonhosted.org"])       # the rest: test_unread_uploads_0169
async def test_an_unread_run_reaches_download_hosts(execution_db, host):
    assert await net_policy.admits(await _run(unread_run=True), host)


async def test_an_unread_run_reaches_a_listed_site_and_is_refused_an_unknown_one(execution_db, monkeypatch):
    async def sites():
        return ["mine.example"]
    monkeypatch.setattr(net_policy, "_sites", sites)
    run = await _run(unread_run=True)
    assert await net_policy.admits(run, "api.mine.example")
    assert not await net_policy.admits(run, "unknown.example") and run.refused == ["unknown.example"]
    read = await _run(unread_run=False)
    assert not await net_policy.admits(read, "unknown.example")                  # v0.1.69: nor does a read command


async def test_this_conversations_grant_lets_an_unread_run_through(execution_db):
    async with execution_db() as db:
        await permission_store.add_grant(db, "c-unread", "", "network", "network:video.example")
        await db.commit()
    assert await net_policy.admits(await _run(unread_run=True), "video.example")


async def test_with_nobody_to_ask_a_grant_doesnt_count(execution_db):
    async with execution_db() as db:
        await permission_store.add_grant(db, "c-unread", "", "network", "network:video.example")
        await db.commit()
    assert not await net_policy.admits(await _run(unread_run=True, asks=False), "video.example")


def test_the_card_after_an_unread_run_says_why():
    request = net_policy.request("video.example", "zz-stand-in", unread=True)
    assert "can't fully read this command" in request.detail and "only sites you" in request.detail


# ── the video-download job, by its connections ──────────────────────────────────────────────────────────────────────

async def test_the_video_job_reaches_its_package_host_then_asks_for_the_site_once(execution_db):
    """First run: the installer's package host passes; the video site and its media host are refused (the card follows).
    After "In this conversation" for both (or "Always", with remembered sites), the rerun reaches them."""
    first = await _run(unread_run=True)
    assert await net_policy.admits(first, "files.pythonhosted.org")
    assert not await net_policy.admits(first, "video.example")
    assert not await net_policy.admits(first, "media.video-cdn.example")
    assert first.refused == ["video.example", "media.video-cdn.example"]
    async with execution_db() as db:
        for host in first.refused:
            await permission_store.add_grant(db, "c-unread", "", "network", f"network:{host}")
        await db.commit()
    rerun = await _run(unread_run=True)
    assert all([await net_policy.admits(rerun, h) for h in ("video.example", "media.video-cdn.example")])
    assert rerun.refused == []


@pytest.mark.parametrize("unread_flag", [True, False])
async def test_the_command_runner_hands_the_mark_to_its_proxy_run(tmp_path, monkeypatch, unread_flag):
    """terminal_exec starts the proxy run with the tool loop's mark (`UNREAD`). A harmless `true`, with a stand-in
    proxy port and a sandbox prefix that adds nothing, so only the hand-over is read."""
    from server.services import command_sandbox, sandbox_proxy
    seen = []
    real = net_policy.start_run

    async def start_run(*args, **kw):
        seen.append(kw["unread"])
        return await real(*args, **kw)

    async def port():
        return 1

    async def in_thread(build, *args, **kwargs):
        return ["/usr/bin/env"]
    monkeypatch.setattr(net_policy, "start_run", start_run)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    token = terminal_exec.UNREAD.set(unread_flag)
    try:
        await terminal_exec.run("true", cwd=tmp_path, sandbox=True)
    finally:
        terminal_exec.UNREAD.reset(token)
    assert seen == [unread_flag]


# ── #1104 review ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_in_wrap_up_it_stays_offline_and_isnt_told_it_ran_online(unread, monkeypatch):  # noqa: F811
    token = terminal_exec.OFFLINE.set(True)
    try:
        ex, result, _ = await _gate(monkeypatch, {"command": STAND_IN}, _cards([], True), asker=ASKER)
    finally:
        terminal_exec.OFFLINE.reset(token)
    assert ex.ran == [{"offline": True, "outside": False, "unread": False}]
    assert "only sites the user approved" not in result.get("network_note", "")


@pytest.mark.parametrize("flag", [{}, {"network": True}], ids=["plain", "network: true"])
async def test_in_a_scheduled_fire_network_true_runs_offline_as_without_it(unread, monkeypatch, flag):  # noqa: F811
    """A fire has nobody to ask. Before, `network: true` took a card there, which was refused instead of a run."""
    with command_gate.scheduled_fire("c1"):
        ex, result, _ = await _gate(monkeypatch, {"command": STAND_IN, **flag}, None)
    assert ex.ran == [{"offline": True, "outside": False, "unread": False}], result
    assert result["offline_reason"] == tp.UNREADABLE


async def test_an_unread_run_is_refused_an_outside_only_host_too(execution_db):
    net_policy.note_outside("c-unread", "see https://seen.example/x")
    run = await _run(unread_run=True)
    assert not await net_policy.admits(run, "seen.example") and run.refused == ["seen.example"]


@pytest.mark.parametrize("host", ["proxy.golang.org", "sum.golang.org"])
async def test_the_go_relays_are_package_hosts_but_not_for_an_unread_run(execution_db, host):
    """v0.1.69: nor for one Arslan reads."""
    assert not await net_policy.admits(await _run(unread_run=False), host)
    assert not await net_policy.admits(await _run(unread_run=True), host)


def test_an_unread_runs_refusal_says_why_without_blaming_outside_content():
    note = net_policy.refusal_note(["zz.example"], asks=True, unread=True)
    assert "couldn't read this command" in note and "outside content" not in note
    from server.services import sandbox_proxy
    assert "couldn't read" in sandbox_proxy.UNREAD_REFUSED[1] and sandbox_proxy.UNREAD_REFUSED[0] == 403


@pytest.mark.parametrize("unread_online", [True, False])
async def test_the_card_after_the_run_is_told_it_was_unread(unread, monkeypatch, unread_online, execution_db):  # noqa: F811
    """The tool loop hands `unread=` to `offer`, so the card after the run says why (`request(unread=)`). The user named
    the site, so the command that is read asks nothing before it runs (v0.1.69). The run failed: after a success no card
    comes (v0.1.71)."""
    await _user_says("c1", "look at zz.example")
    seen = []

    async def offer(hosts, command, conversation_id, *, unread=False):
        seen.append(unread)
        return ""
    monkeypatch.setattr(net_policy, "offer", offer)

    class Refusing(_Exec):
        async def execute(self, args):
            result = await super().execute(args)
            return {**result, "ok": False, "exit_code": 1, "error": "exit code 1", "net_refused": ["zz.example"]}
    monkeypatch.setattr(wire, "_Exec", Refusing)
    if not unread_online:
        wire._clear_reading()
    await _gate(monkeypatch, {"command": STAND_IN if unread_online else "curl https://zz.example"}, _cards([], True),
                asker=ASKER)
    assert seen == [unread_online]


# ── what an unread connection names (the proxy) ─────────────────────────────────────────────────────────────────────

def _client_hello(name: str) -> bytes:
    import ssl
    context = ssl.create_default_context()
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = context.wrap_bio(incoming, outgoing, server_hostname=name)
    with pytest.raises(ssl.SSLWantReadError):
        tls.do_handshake()
    return outgoing.read()


async def test_the_proxy_reads_a_real_hello_whole():
    """A ClientHello as Python's ssl writes it: one record, its one name; another host's names another."""
    import asyncio
    from server.services import sandbox_proxy
    for name in ("pypi.org", "evil.example"):
        hello = _client_hello(name)
        reader = asyncio.StreamReader()
        reader.feed_data(hello + b"zz-after")
        record, read = await sandbox_proxy._client_hello(reader)
        assert read == name and record == hello[:5 + int.from_bytes(hello[3:5], "big")]


@pytest.mark.parametrize("unread_flag", [True, False])
async def test_the_command_runner_hands_the_mark_to_the_sandbox_profile(tmp_path, monkeypatch, unread_flag):
    """#1104 round 2: `terminal_exec._run` gives `wrapper` the tool loop's mark, so the unread profile is built."""
    from server.services import command_sandbox
    seen = []

    async def in_thread(build, *args, **kwargs):
        seen.append(kwargs.get("unread"))
        return []
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    token = terminal_exec.UNREAD.set(unread_flag)
    try:
        await terminal_exec.run("true", cwd=tmp_path, sandbox=True, offline=True)
    finally:
        terminal_exec.UNREAD.reset(token)
    assert seen == [unread_flag]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("unread_flag", [True, False])
def test_the_wrapper_builds_the_unread_profile(tmp_path, monkeypatch, unread_flag):
    """#1104 round 2: `wrapper(unread=)` reaches `commands_profile(unread=)`."""
    from server.services import command_sandbox
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    seen, real = [], command_sandbox.commands_profile

    def profile(*args, **kwargs):
        seen.append(kwargs.get("unread"))
        return real(*args, **kwargs)
    monkeypatch.setattr(command_sandbox, "commands_profile", profile)
    (tmp_path / "work").mkdir()
    (tmp_path / "temp").mkdir()
    prefix = command_sandbox.wrapper(tmp_path / "work", temp=tmp_path / "temp", offline=True, unread=unread_flag)
    command_sandbox.remove_profile(command_sandbox.profile_path(prefix))
    command_sandbox.release_pins(command_sandbox.profile_path(prefix))
    assert seen == [unread_flag]


# ── loopback for an unread run (the profile, measured on the kernel) ───────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
def test_an_unread_run_reaches_the_proxys_port_and_other_loopback_ports(tmp_path):
    """#1104 review limited an unread run to the proxy's port; the user's decision on #1104 (2026-12-04, "直接全放开",
    open it all the way) gives it loopback as a read command has, so a script can test a local service. The exclusions
    (Arslan's own ports, the Mac's proxies) are measured in test_unread_loopback_0166.py."""
    import socket
    import subprocess
    from server.services import command_sandbox
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    listeners = [socket.socket(), socket.socket()]
    for each in listeners:
        each.bind(("127.0.0.1", 0))
        each.listen(4)
    proxy, other = (each.getsockname()[1] for each in listeners)
    work, temp = tmp_path / "work", tmp_path / "temp"
    work.mkdir()
    temp.mkdir()
    probe = ("import socket\nfor p in (%d, %d):\n    s = socket.socket()\n    s.settimeout(2)\n"
             "    print(p, s.connect_ex(('127.0.0.1', p)))\n" % (proxy, other))
    seen = {}
    for unread_run in (True, False):
        text = command_sandbox.commands_profile(work, temp=temp, proxy_port=proxy, bound_ports=[], system_proxies=[],
                                                unread=unread_run)
        profile = temp / f"{unread_run}.sb"
        profile.write_text(text)
        ran = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), "/usr/bin/python3", "-c", probe],
                             capture_output=True, text=True, cwd=work, timeout=30)
        seen[unread_run] = dict(line.split() for line in ran.stdout.split("\n") if line)
    for each in listeners:
        each.close()
    # Was {proxy: 0, other: 1} (EPERM) for an unread run until the user's 12-04 decision; now as a read command
    assert seen[True] == {str(proxy): "0", str(other): "0"}
    assert seen[False] == {str(proxy): "0", str(other): "0"}          # a read command: as before


@pytest.mark.parametrize("unread_run", [True, False])
async def test_the_proxys_refusal_and_the_runs_note_say_which_rule_refused(execution_db, unread_run):
    """The 403 an unread run gets, and the note the command's result carries (`explain`), name the unread rule; a read
    command's keep the outside-content wording."""
    from pathlib import Path
    from server.services import sandbox_proxy
    net_policy.note_outside("c-unread", "see https://seen.example/x")
    run = await _run(unread_run=unread_run)
    with pytest.raises(sandbox_proxy._Refused) as refused:
        await sandbox_proxy.LocalProxy._judged(run, "seen.example")
    assert refused.value.answer == (sandbox_proxy.UNREAD_REFUSED if unread_run else sandbox_proxy.OUTSIDE_ONLY)
    token = terminal_exec.UNREAD.set(unread_run)
    try:
        result = {"ok": False, "exit_code": 6, "stdout": "", "stderr": "", "sandbox": "workspace"}
        terminal_exec.explain(result, cwd=Path("/"), closed=[], mode="workspace", timed_out=False, command="zz",
                              net_refused=("seen.example",))
    finally:
        terminal_exec.UNREAD.reset(token)
    assert ("couldn't read this command" in str(result)) is unread_run


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
def test_an_unread_run_cant_read_yarn_or_composer_tokens_and_a_read_command_can(tmp_path, monkeypatch):
    """#1110's list (`unread_secrets`), closed in the unread profile only, on the kernel."""
    import os
    import subprocess
    from pathlib import Path
    from server.services import command_sandbox
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    home = Path(os.path.realpath(tmp_path)) / "home"
    names = (".yarnrc.yml", ".composer/auth.json", ".config/composer/auth.json",
             "Library/Application Support/pypoetry/auth.toml", "Library/Application Support/dart/pub-tokens.json")
    for name in names:
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("zz-stand-in-token\n")
    monkeypatch.setenv("HOME", str(home))
    work, temp = tmp_path / "work", tmp_path / "temp"
    work.mkdir()
    temp.mkdir()
    for unread_run in (True, False):
        profile = temp / f"{unread_run}.sb"
        profile.write_text(command_sandbox.commands_profile(work, temp=temp, offline=True, unread=unread_run))
        for name in names:
            ran = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), "/bin/cat", str(home / name)],  # argv
                                 capture_output=True, text=True, timeout=30)
            assert ("zz-stand-in-token" in ran.stdout) is (not unread_run), (unread_run, name)
