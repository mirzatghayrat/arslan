"""v0.1.66 (the restriction review's loosening 2, docs/plans/0166/unread-commands-online.md): a command Arslan can't
read, with no card, runs online through the proxy instead of offline, where a card can follow its run. Its proxy run
(`Run.unread`) reaches only approved sites: an `unknown` host is refused as `outside_only` is, and the card after the
run says why. `network: true` takes the same path. It stays offline with nobody to ask, in a sub-session, with
"judge each site" off, in plan mode and wrap-up."""
from __future__ import annotations

import pytest

from server.orchestrator import command_gate
from server.services import net_policy, permission_store, terminal_exec
from server.services import terminal_policy as tp
from tests.server import test_s2a3_wire as wire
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


@pytest.mark.parametrize("why", ["nobody to ask", "judge each site off", "a sub-session"])
async def test_it_stays_offline_where_no_card_can_follow_or_nothing_judges(unread, monkeypatch, why):  # noqa: F811
    asker = ASKER
    if why == "nobody to ask":
        asker = None
    elif why == "judge each site off":
        async def off():
            return False
        monkeypatch.setattr(net_policy, "judging", off)
    else:
        monkeypatch.setattr(command_gate, "_unread_goes_online", _never)
    ex, result, steps = await _gate(monkeypatch, {"command": STAND_IN}, _cards([], True), asker=asker)
    assert ex.ran == [{"offline": True, "outside": False, "unread": False}]
    assert result["offline_reason"] == tp.UNREADABLE


async def _never(_d):
    return False


async def test_a_sub_session_never_goes_online():
    """With someone to ask and "judge each site" on, only `own` (a sub-session's command) keeps it offline."""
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


@pytest.mark.parametrize("host", ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org", "github.com"])
async def test_an_unread_run_reaches_package_hosts(execution_db, host):
    assert await net_policy.admits(await _run(unread_run=True), host)


async def test_an_unread_run_reaches_a_listed_site_and_is_refused_an_unknown_one(execution_db, monkeypatch):
    async def sites():
        return ["mine.example"]
    monkeypatch.setattr(net_policy, "_sites", sites)
    run = await _run(unread_run=True)
    assert await net_policy.admits(run, "api.mine.example")
    assert not await net_policy.admits(run, "unknown.example") and run.refused == ["unknown.example"]
    read = await _run(unread_run=False)
    assert await net_policy.admits(read, "unknown.example")                      # a read command: as before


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

    async def start_run(command="", *, judged=None, unread=False):  # noqa: F811
        seen.append(unread)
        return await real(command, judged=judged, unread=unread)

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
