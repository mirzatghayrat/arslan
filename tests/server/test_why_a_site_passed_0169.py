"""v0.1.69: beside each site in the record of what a command reached stands why the proxy let it through, by the verdict
that did, and whether at a web port. A record only: every verdict is the same with it."""
from __future__ import annotations

import json

import pytest

from server.services import net_policy, permission_store
from tests.server.sbx.test_net_a_proxy import (ADDRESS, CONV, _Asker, _auth, _connect, _fresh, _pin_to, _run,  # noqa: F401
                                               _setting, _through, _user_says, origin, proxy)

#: Each site, and how it stands in the conversation `_standing` sets up.
LISTED, NAMED, REMEMBERED, GRANTED, SEEN = ("listed.example", "named.example", "remembered.example", "granted.example",
                                            "seen.example")
DEVICE, NAS, NOBODYS = "192.168.1.5", "nas.example", "nobody.example"          # a device by its address, one by name


async def _standing(db_maker, *, seen: bool = True) -> None:
    await _user_says(CONV, f"take it from https://{NAMED}/a")
    await _setting("sandbox_allowed_sites", [LISTED])
    await _setting("sandbox_trusted_devices", [{"address": DEVICE}, {"address": "192.168.1.6", "host": NAS}])
    async with db_maker() as db:
        await permission_store.add_rule(db, "network", f"network:{REMEMBERED}")
        await permission_store.add_grant(db, CONV, "", "network", f"network:{GRANTED}", call_id="card")
        await db.commit()
    if seen:
        net_policy.note_outside(CONV, f"see {REMEMBERED}, {GRANTED}, {SEEN}, {NAMED}, {NAS} and pypi.org")


#: What each site gets, for a command Arslan reads and for one it can't: refused, or let through and why.
VERDICTS = {"pypi.org": ("free", "free"), "github.com": ("free", None), LISTED: ("his", "his"), NAMED: ("his", "his"),
            f"cdn.{NAMED}": ("his", "his"), REMEMBERED: ("his", "his"), GRANTED: ("grant", "grant"), SEEN: (None, None),
            NOBODYS: (None, None), DEVICE: ("his", "his"), NAS: ("his", "his"), ADDRESS: (None, None),
            "proxy.golang.org": (None, None)}


@pytest.mark.parametrize("unread", [False, True], ids=["read", "unread"])
async def test_each_verdict_is_the_same_with_its_reason_as_without(execution_db, unread):
    await _standing(execution_db)
    told = {}
    async with _run(asker=_Asker()) as run:
        run.unread = unread
        for host in VERDICTS:
            why = []
            passed = await net_policy.admits(run, host, why=why)
            assert passed is await net_policy.admits(run, host), host
            assert passed is bool(why) and len(why) <= 1, host
            told[host] = why[0] if why else None
    assert told == {host: by[unread] for host, by in VERDICTS.items()}


async def test_before_outside_content_the_reasons_are_the_same(execution_db):
    await _standing(execution_db, seen=False)
    async with _run(asker=_Asker()) as run:
        for host, by in {SEEN: None, ADDRESS: None, REMEMBERED: "his", GRANTED: "grant", "pypi.org": "free"}.items():
            why = []
            assert await net_policy.admits(run, host, why=why) is (by is not None) and why == [by] * bool(by), host


async def test_the_proxy_keeps_why_and_the_kind_of_port_of_each_connection_it_opened(execution_db, proxy, origin,  # noqa: F811
                                                                                     monkeypatch):
    _pin_to(monkeypatch, origin[0])
    await _standing(execution_db)
    await _user_says(CONV, f"{NOBODYS}:8443 and {LISTED}:8080 are fine")                # those sites, and those ports
    async with _run(asker=_Asker()) as run:
        async def tunnel(target: str) -> bytes:
            return await _through(proxy.port, f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n".encode()
                                  + _auth(run.token) + b"\r\n")

        async def plain(target: str) -> bytes:
            return await _through(proxy.port, f"GET http://{target}/ HTTP/1.1\r\nHost: {target}\r\n".encode()
                                  + _auth(run.token) + b"\r\n")
        for answer in [await tunnel("pypi.org:443"), await tunnel("PyPI.org.:443"), await tunnel(f"{NOBODYS}:8443"),
                       await tunnel(f"{NOBODYS}:80"), await tunnel(f"{GRANTED}:443"), await plain(NAMED),
                       await plain(f"{LISTED}:8080")]:
            assert answer.endswith(b"ok")
        assert (await tunnel(f"{SEEN}:443")).startswith(b"HTTP/1.1 403 ")
    assert net_policy.record_of([run.opened]) == [
        {"site": GRANTED, "by": "grant", "web": True}, {"site": LISTED, "by": "his", "web": False},
        {"site": NAMED, "by": "his", "web": True}, {"site": NOBODYS, "by": "his", "web": False},
        {"site": NOBODYS, "by": "his", "web": True}, {"site": "pypi.org", "by": "free", "web": True}]
    assert run.reached == {"pypi.org", NOBODYS, GRANTED, NAMED, LISTED}                 # as before


async def test_a_site_let_through_for_two_reasons_is_kept_once_for_each(execution_db, proxy, origin,  # noqa: F811
                                                                        monkeypatch):
    _pin_to(monkeypatch, origin[0])
    async with execution_db() as db:
        await permission_store.add_grant(db, CONV, "", "network", "network:report.example", call_id="card")
        await db.commit()
    async with _run(asker=_Asker()) as run:
        for _ in range(2):
            assert (await _connect(proxy.port, "report.example", run.token)).endswith(b"ok")
        await _user_says(CONV, "report.example is mine")                                # typed while it runs
        for _ in range(2):
            assert (await _connect(proxy.port, "report.example", run.token)).endswith(b"ok")
    assert [entry["by"] for entry in net_policy.record_of([run.opened])] == ["grant", "his"]


# ── a program chooses the name it asks for ───────────────────────────────────

@pytest.mark.parametrize("host", ["a" * 60_000, "two words.example", "\"quoted\".example", "line\nbreak.example", "a..b",
                                  f"{'x' * 64}.example", ".".join(["a" * 60] * 5)])
async def test_a_name_that_is_no_host_is_not_kept(host):
    run = await net_policy.start_run("zz")
    net_policy.note_reached(run, host, 443, net_policy.HIS)
    net_policy.end_run(run)
    assert net_policy.record_of([run.opened]) == [{"more": 1, "by": "his", "web": True}]


async def test_a_program_that_opens_any_number_of_sites_leaves_a_bounded_record():
    """50 names, those a card's yes opened first, and how many the others were for each reason and kind of port."""
    run = await net_policy.start_run("zz")
    for by, name, count in ((net_policy.FREE, "a", 30), (net_policy.GRANT, "u", 40), (net_policy.HIS, "h", 30)):
        for n in [*range(count), *range(count)]:
            net_policy.note_reached(run, f"{name}{n:04}.example", 443, by)
    net_policy.note_reached(run, "a..b", 8443, net_policy.HIS)
    net_policy.end_run(run)
    kept = net_policy.record_of([run.opened, set(run.opened)])
    named = [entry["site"] for entry in kept if "site" in entry]
    assert named == [*(f"a{n:04}.example" for n in range(10)), *(f"u{n:04}.example" for n in range(40))]
    assert [entry for entry in kept if "site" not in entry] == [
        {"more": 20, "by": "free", "web": True}, {"more": 1, "by": "his", "web": False}, {"more": 30, "by": "his", "web": True}]
    long = {(f"{'x' * 60}.{'y' * 60}.{'z' * 60}.{n:060}.example", net_policy.GRANT, True) for n in range(5_000)}
    assert len(json.dumps(net_policy.record_of([long]))) < 20_000


def test_what_is_not_known_has_no_key():
    assert net_policy.record_of([{("a.example", None, None)}, {("a.example", None, True)}]) == [
        {"site": "a.example"}, {"site": "a.example", "web": True}]
