"""v0.1.69: the built-in hosts, each with where it comes from; ten more that installs and builds read from, by exact name
(since v0.1.71 thirteen), seven for every command and six for one Arslan reads; and the tools' own usage reports off in the sandbox."""
from __future__ import annotations

import re

import pytest

from server.services import command_sandbox, net_policy, permission_store, sandbox_proxy, terminal_exec
from tests.server.sbx.test_net_a_proxy import CONV, _fresh, _pin_to, _run, origin, proxy  # noqa: F401
from tests.server.test_unread_proxy_0166 import _hello_body, _record, _tunnel, _unread_run

EVERY = ["raw.githubusercontent.com", "download.pytorch.org", "download-r2.pytorch.org", "repo.yarnpkg.com",
         "binaries.prisma.sh", "npm.jsr.io", "sh.rustup.rs"]
READ_ONLY = ["jsr.io", "fonts.googleapis.com", "fonts.gstatic.com", "deno.land", "cdn.playwright.dev", "releases.astral.sh"]
#: Hosts beside them that aren't built in. Which hosts take packages is another question: jsr.io itself does.
BESIDE = ["api.jsr.io", "camo.githubusercontent.com", "googleapis.com", "script.googleapis.com", "storage.googleapis.com",
          "yarnpkg.com", "pytorch.org", "someone.deno.land", "prisma.sh", *(f"cdn.{host}" for host in EVERY + READ_ONLY)]
YES = {"approved": True, "scope": "conversation", "by": "mac"}


def test_every_built_in_host_says_where_it_comes_from():
    hosts = net_policy.PACKAGE_HOSTS | net_policy.UNREAD_HOSTS | net_policy.DOWNLOAD_HOSTS | net_policy.READ_HOSTS
    assert set(net_policy.HOST_SOURCES) == hosts
    for host, source in net_policy.HOST_SOURCES.items():
        assert re.fullmatch(r"R: \w.+|D: https://[\w.-]+/\S*", source), host
        assert net_policy.normalize(host) == host and net_policy.listable(host), host


@pytest.mark.parametrize("unread", [False, True], ids=["read", "unread"])
async def test_they_are_open_by_exact_name(execution_db, unread):
    assert net_policy.DOWNLOAD_HOSTS == set(EVERY) and net_policy.READ_HOSTS == set(READ_ONLY)
    net_policy.note_outside(CONV, " ".join([*EVERY, *READ_ONLY, *BESIDE]))
    async with _run() as run:
        run.unread = unread
        assert [host for host in [*EVERY, *READ_ONLY, *BESIDE] if await net_policy.admits(run, host)] == (
            EVERY if unread else EVERY + READ_ONLY)
        why = []
        assert await net_policy.admits(run, "NPM.jsr.io.", why=why) and why == [net_policy.FREE]


@pytest.mark.parametrize("host", READ_ONLY)
async def test_a_command_arslan_cant_read_asks_for_these(execution_db, host):
    frames = []

    async def ask(frame):
        frames.append(frame)
        return {**YES, "call_id": frame["call_id"]}
    async with _run(asker=ask) as run:
        assert await net_policy.admits(run, host) and run.refused == []                    # one it reads: no question
        run.unread, run.asks = True, True
        assert not await net_policy.admits(run, host) and run.refused == [host]
        told = await net_policy.offer(run.refused, "zz", CONV, unread=True)
        assert await net_policy.admits(run, host)
    [frame] = frames
    assert frame["target"] == f"network:{host}" and host in frame["always_label"]
    assert (f"a command reaches {host} without this question" in told) == (
        host not in ("jsr.io", "deno.land"))                                               # no `deno` line is read
    async with execution_db() as db:
        await permission_store.add_rule(db, "network", f"network:{host}")
        await db.commit()
    async with _run("another") as run:
        run.unread = True
        assert await net_policy.admits(run, host)                                          # "Always"


async def test_none_of_them_brings_a_card_before_the_run(execution_db):
    async def no_card(frame):
        raise AssertionError(frame["target"])
    net_policy.note_outside(CONV, " ".join(EVERY + READ_ONLY))
    async with _run(asker=no_card):
        for host in EVERY + READ_ONLY:
            assert await net_policy.preflight(f"curl -O https://{host}/a", CONV) == {}, host


@pytest.mark.parametrize("host", EVERY)
async def test_the_name_inside_the_connection_is_checked_for_them_too(execution_db, proxy, origin, monkeypatch, host):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    async with _unread_run() as run:
        other = await _tunnel(proxy.port, host, run.token, _record(_hello_body("other.example")))
        assert not other.endswith(b"ok") and all(not chunk for chunk in got), (other, got)
        assert (await _tunnel(proxy.port, host, run.token, _record(_hello_body(host)))).endswith(b"ok")


async def test_a_command_in_the_sandbox_has_the_usage_reports_off_and_keeps_its_own_setting(monkeypatch, tmp_path):
    monkeypatch.setattr(command_sandbox, "wrapper", lambda cwd, **kw: ["/usr/bin/env"])
    assert command_sandbox.TELEMETRY_OFF == {**dict.fromkeys(
        ["NEXT_TELEMETRY_DISABLED", "ASTRO_TELEMETRY_DISABLED", "STORYBOOK_DISABLE_TELEMETRY", "TURBO_TELEMETRY_DISABLED",
         "NUXT_TELEMETRY_DISABLED", "EXPO_NO_TELEMETRY", "HF_HUB_DISABLE_TELEMETRY",
         "HOMEBREW_NO_ANALYTICS", "DOTNET_CLI_TELEMETRY_OPTOUT", "CHECKPOINT_DISABLE", "PRISMA_DISABLE_TELEMETRY",
         "VERCEL_TELEMETRY_DISABLED", "SUPABASE_TELEMETRY_DISABLED"], "1"),
        "WRANGLER_SEND_METRICS": "false", "GH_TELEMETRY": "false", "YARN_ENABLE_TELEMETRY": "0"}
    names = " ".join(command_sandbox.TELEMETRY_OFF)
    command = f"WRANGLER_SEND_METRICS=true printenv WRANGLER_SEND_METRICS; for n in {names}; do echo $n=$(printenv $n); done"
    sandbox_proxy._reset_for_tests()
    try:
        for offline in (True, False):
            inside = await terminal_exec.run(command, cwd=tmp_path, sandbox=True, offline=offline)
            assert inside["stdout"].split() == [
                "true", *(f"{name}={value}" for name, value in command_sandbox.TELEMETRY_OFF.items())], offline
    finally:
        await sandbox_proxy.shutdown()
    monkeypatch.setattr(command_sandbox, "outside_wrapper", lambda **kw: [])
    outside = await terminal_exec.run(command, cwd=tmp_path, sandbox=False)
    assert outside["stdout"].split() == ["true", *(f"{name}=" for name in command_sandbox.TELEMETRY_OFF)]
