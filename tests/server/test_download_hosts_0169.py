"""v0.1.69: the built-in hosts, each with where it comes from; ten more that installs and builds read from, by exact name
for every command; and the tools' own usage reports off in the sandbox."""
from __future__ import annotations

import re

import pytest

from server.services import command_sandbox, net_policy, terminal_exec
from tests.server.sbx.test_net_a_proxy import CONV, _fresh, _run  # noqa: F401

ADDED = ["raw.githubusercontent.com", "fonts.googleapis.com", "fonts.gstatic.com", "download.pytorch.org",
         "download-r2.pytorch.org", "repo.yarnpkg.com", "binaries.prisma.sh", "jsr.io", "npm.jsr.io", "deno.land"]


def test_every_built_in_host_says_where_it_comes_from():
    hosts = net_policy.PACKAGE_HOSTS | net_policy.UNREAD_HOSTS | net_policy.DOWNLOAD_HOSTS
    assert set(net_policy.HOST_SOURCES) == hosts
    for host, source in net_policy.HOST_SOURCES.items():
        assert re.fullmatch(r"R: \w.+|D: https://[\w.-]+/\S*", source), host
        assert net_policy.normalize(host) == host and net_policy.listable(host), host


@pytest.mark.parametrize("unread", [False, True], ids=["read", "unread"])
async def test_they_are_open_by_exact_name_to_every_command(execution_db, unread):
    assert net_policy.DOWNLOAD_HOSTS == set(ADDED)
    beside = ["api.jsr.io", "camo.githubusercontent.com", "googleapis.com", "script.googleapis.com", "storage.googleapis.com",
              "yarnpkg.com", "pytorch.org", "someone.deno.land", "prisma.sh", *(f"cdn.{host}" for host in ADDED)]
    net_policy.note_outside(CONV, " ".join([*ADDED, *beside]))
    async with _run() as run:
        run.unread = unread
        assert [host for host in [*ADDED, *beside] if await net_policy.admits(run, host)] == ADDED
        why = []
        assert await net_policy.admits(run, "JSR.io.", why=why) and why == [net_policy.FREE]


async def test_a_command_in_the_sandbox_has_the_usage_reports_off_and_keeps_its_own_setting(monkeypatch, tmp_path):
    monkeypatch.setattr(command_sandbox, "wrapper", lambda cwd, **kw: ["/usr/bin/env"])
    assert command_sandbox.TELEMETRY_OFF == {**dict.fromkeys(
        ["NEXT_TELEMETRY_DISABLED", "ASTRO_TELEMETRY_DISABLED", "STORYBOOK_DISABLE_TELEMETRY", "TURBO_TELEMETRY_DISABLED",
         "NUXT_TELEMETRY_DISABLED", "EXPO_NO_TELEMETRY", "HF_HUB_DISABLE_TELEMETRY"], "1"), "WRANGLER_SEND_METRICS": "false"}
    names = " ".join(command_sandbox.TELEMETRY_OFF)
    command = f"WRANGLER_SEND_METRICS=true printenv WRANGLER_SEND_METRICS; for n in {names}; do echo $n=$(printenv $n); done"
    inside = await terminal_exec.run(command, cwd=tmp_path, sandbox=True, offline=True)
    assert inside["stdout"].split() == ["true", *(f"{name}={value}" for name, value in command_sandbox.TELEMETRY_OFF.items())]
    monkeypatch.setattr(command_sandbox, "outside_wrapper", lambda **kw: [])
    outside = await terminal_exec.run(command, cwd=tmp_path, sandbox=False)
    assert outside["stdout"].split() == ["true", *(f"{name}=" for name in command_sandbox.TELEMETRY_OFF)]
