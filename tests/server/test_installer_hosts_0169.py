"""Three more built-in hosts, by exact name: Playwright's browsers and uv's releases for a command Arslan reads, and the
rustup script for one it can't too, since its documented line (`curl … | sh`) is one."""
from __future__ import annotations

import pytest

from server.services import folder_signins, net_policy
from tests.server.sbx.test_net_a_proxy import CONV, _fresh, _run, _turn as _net_turn  # noqa: F401
from tests.server.test_a_sign_in_in_the_folder_0169 import _Answers

YES = {"approved": True, "scope": "conversation", "by": "mac"}
HOSTS = ["cdn.playwright.dev", "releases.astral.sh", "sh.rustup.rs"]
#: Beside them and closed: their domains, a name under one, where they lead, their networks' shared names, and Rust's binaries.
BESIDE = ["playwright.dev", "astral.sh", "rustup.rs", "a.cdn.playwright.dev", "x.sh.rustup.rs", "win.rustup.rs", "azurefd.net",
          "x.azurefd.net", "cloudfront.net", "x.cloudfront.net", "workers.dev", "playwright.download.prss.microsoft.com",
          "static.rust-lang.org"]


@pytest.mark.parametrize("unread", [False, True], ids=["read", "unread"])
async def test_each_opens_by_its_exact_name_for_a_command_arslan_reads(execution_db, unread):
    net_policy.note_outside(CONV, " ".join([*HOSTS, *BESIDE]))                 # that a page named them changes nothing
    async with _run() as run:
        run.unread = unread
        assert [host for host in HOSTS + BESIDE if await net_policy.admits(run, host)] == (HOSTS[2:] if unread else HOSTS)


def test_none_takes_a_package_and_each_has_a_source():
    for host in HOSTS:
        assert folder_signins.site_of(host) is None and net_policy.HOST_SOURCES[host].startswith("D: https://")
    assert "static.rust-lang.org" not in net_policy.HOST_SOURCES


def test_each_download_host_has_what_its_network_does_with_another_name_or_says_that_isnt_known():
    assert set(net_policy.REFUSES) == net_policy.DOWNLOAD_HOSTS and not net_policy.DOWNLOAD_HOSTS & net_policy.READ_HOSTS
    assert {host for host, said in net_policy.REFUSES.items() if said is None} == {
        "raw.githubusercontent.com", "download.pytorch.org", "download-r2.pytorch.org", "repo.yarnpkg.com", "binaries.prisma.sh"}
    assert all("https://" in said and "421" in said for said in net_policy.REFUSES.values() if said)


async def test_a_line_that_downloads_from_one_brings_no_card_and_an_unread_one_asks_after_its_run(execution_db):
    async with _net_turn(CONV, asker=(asker := _Answers(YES))):
        for host in HOSTS:
            assert await net_policy.preflight(f"curl -fsSLO https://{host}/a", CONV) == {}
        assert asker.frames == []
        told = await net_policy.offer(["releases.astral.sh"], "curl -fsSL https://releases.astral.sh/a | sh", CONV, unread=True)
    assert [frame["target"] for frame in asker.frames] == ["network:releases.astral.sh"] and "On a line of its own" in told
