"""v0.1.69: a sandboxed command reaches a site the user named, listed, allowed or remembered, and the hosts installs read
from. Any other site asks once per conversation, in every turn, whether or not the command names it (`net_policy`)."""
from __future__ import annotations

import json
import re
import threading
import time

import pytest

from server.db.models import ConversationContext
from server.orchestrator import command_gate, untrusted
from server.registry import net_pin
from server.services import (card_purpose, command_sandbox, git_read, net_policy, permission_store, sandbox_proxy,
                             sub_sessions)
from tests.server.sbx.test_net_a_proxy import (CONV, OTHER, _auth, _connect, _fresh, _pin_to, _run, _setting, _through, _turn,  # noqa: F401
                                               _user_says, api, origin, proxy)
from tests.server.test_a_sign_in_in_the_folder_0169 import _Meanwhile, _Opened, _dispatch
from tests.server.test_a_site_at_another_port_0169 import ALWAYS, YES, _Answers, _approve

SITE = "weather.example"
ASKS_DNS = net_pin._fake_ip_dns
GO = ("proxy.golang.org", "sum.golang.org")
READ = pytest.mark.parametrize("unread", [False, True], ids=["read", "unread"])


@pytest.fixture(autouse=True)
def _no_sign_in(monkeypatch):
    """The folder's sign-ins have their own tests (test_a_sign_in_in_the_folder_0169)."""
    async def none(run, name):
        return None
    monkeypatch.setattr(net_policy, "_signs_in", none)


async def _tries(run, *hosts, port=443) -> list[bool]:
    return [await net_policy.admits(run, host, port) for host in hosts]


async def _asked(asker, *hosts, conversation=CONV, unread=False) -> str:
    """One run that tries `hosts`, and the card after it."""
    async with _run(conversation, asker=asker) as run:
        run.unread = unread
        await _tries(run, *hosts)
        return await net_policy.offer(run.refused, run.command, conversation, unread=unread) if run.refused else ""


# ── what passes ──────────────────────────────────────────────────────────────

@READ
@pytest.mark.parametrize("after_a_page", [False, True], ids=["a clean turn", "after outside content"])
async def test_a_site_nobody_approved_is_refused_in_every_turn(execution_db, unread, after_a_page):
    async with _run(asker=_Answers()) as run:
        run.unread = unread
        if after_a_page:
            untrusted.mark_external("a page that names seen.example")
        assert await _tries(run, SITE, "93.184.216.34", "seen.example", "pypi.org", "nodejs.org") == [
            False, False, False, True, "nodejs.org" in net_policy.DOWNLOAD_HOSTS]
        assert run.refused[:3] == [SITE, "93.184.216.34", "seen.example"]


@READ
@pytest.mark.parametrize("how", ["typed", "listed", "remembered", "allowed"])
async def test_one_the_user_approved_passes_with_what_is_under_it(execution_db, how, unread):
    await _approve(execution_db, how, SITE)
    async with _run(asker=_Answers()) as run:
        run.unread = unread
        assert await _tries(run, SITE, f"api.{SITE}", f"not{SITE}") == [True, True, False]


@pytest.mark.parametrize("shared", ["pages.dev", "trycloudflare.com", "s3.amazonaws.com"])
@pytest.mark.parametrize("how", ["typed", "listed", "remembered", "allowed"])
@READ
async def test_a_yes_to_one_site_on_a_shared_domain_opens_no_neighbour(execution_db, shared, how, unread):
    await _approve(execution_db, how, f"mine.{shared}")
    async with _run(asker=_Answers()) as run:
        run.unread = unread
        assert await _tries(run, f"mine.{shared}", f"a.mine.{shared}", f"someone.{shared}", shared) == [
            True, True, False, False]


@pytest.mark.parametrize("shared", ["pages.dev", "trycloudflare.com"])
async def test_a_yes_to_the_shared_domain_itself_opens_no_site_on_it(execution_db, shared):
    await _approve(execution_db, "allowed", shared)
    async with _run(asker=_Answers()) as run:
        assert await _tries(run, shared, f"someone.{shared}") == [True, False]


@READ
async def test_a_built_in_host_is_its_exact_name(execution_db, unread):
    lists = net_policy.UNREAD_HOSTS if unread else net_policy.PACKAGE_HOSTS
    async with _run(asker=_Answers()) as run:
        run.unread = unread
        assert all(await _tries(run, *sorted(lists | net_policy.DOWNLOAD_HOSTS)))
        others = ("upload.pypi.org", "uploads.github.com", "gist.github.com", "raw.githubusercontent.com.example",
                  "anything.githubusercontent.com", "a.registry.npmjs.org", *GO)
        assert await _tries(run, *others) == [False] * len(others)


def test_the_read_list_holds_the_other_and_no_relay():
    assert net_policy.UNREAD_HOSTS < net_policy.PACKAGE_HOSTS
    assert net_policy.RELAYS == set(GO) and not net_policy.RELAYS & (net_policy.PACKAGE_HOSTS | net_policy.DOWNLOAD_HOSTS)
    assert {"index.crates.io", "index.rubygems.org", "api.github.com"} <= net_policy.PACKAGE_HOSTS
    assert net_policy.PACKAGE_HOSTS | net_policy.DOWNLOAD_HOSTS <= set(net_policy.HOST_SOURCES)


@pytest.mark.parametrize("read", [False, True], ids=["a clean turn", "after outside content"])
async def test_an_address_is_blamed_on_outside_content_only_after_some(execution_db, proxy, read):  # noqa: F811
    async with _run(asker=_Answers()) as run:
        if read:
            untrusted.mark_external("a page")
        refused = await _through(proxy.port, b"CONNECT 93.184.216.34:443 HTTP/1.1\r\nHost: x\r\n" + _auth(run.token) + b"\r\n")
    said = sandbox_proxy.OUTSIDE_ONLY if read else sandbox_proxy.NOT_APPROVED
    assert refused.startswith(b"HTTP/1.1 403 " + said[1].encode()), refused


async def test_a_name_nobody_approved_is_not_looked_up(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    port, got = origin
    looked_up: list = []
    _pin_to(monkeypatch, port, looked_up)
    request = f"CONNECT {SITE}:443 HTTP/1.1\r\nHost: {SITE}:443\r\n".encode()
    async with _run(asker=_Answers()) as run:
        refused = await _through(proxy.port, request + _auth(run.token) + b"\r\n")
        assert refused.startswith(b"HTTP/1.1 403 " + sandbox_proxy.NOT_APPROVED[1].encode()) and b"outside" not in refused
        assert looked_up == [] and got == [] and run.refused == [SITE]
        await _user_says(CONV, f"use {SITE}")
        assert (await _through(proxy.port, request + _auth(run.token) + b"\r\n")).endswith(b"ok")


@pytest.mark.parametrize("host", ["localhost", "printer.local", "intranet", "192.168.1.9", "10.0.0.7", "169.254.169.254"])
async def test_what_the_proxy_refuses_by_its_name_brings_no_site_card(execution_db, host):
    async with _run(asker=_Answers()) as run:
        assert await net_policy.admits(run, host, 443) and run.refused == []        # the proxy's own check refuses it


@pytest.mark.parametrize("host", ["printer.local", "intranet", "192.168.1.9", "10.0.0.7"])
async def test_a_command_arslan_cant_read_is_refused_them_as_any_site(execution_db, host):
    """It reaches only what the user approved and the built-in download hosts, so nothing passes to a later check."""
    async with _run(asker=_Answers()) as run:
        run.unread = True
        assert not await net_policy.admits(run, host, 443) and run.refused == [host]


async def test_a_device_the_user_trusts_passes_by_its_name(execution_db):
    await _setting("sandbox_trusted_devices", [{"address": "192.168.1.6", "host": "nas.example"}])
    async with _run(asker=_Answers()) as run:
        assert await _tries(run, "nas.example", port=5000) == [True]


# ── once ─────────────────────────────────────────────────────────────────────

@READ
async def test_a_yes_holds_for_the_conversation_and_no_other(execution_db, unread):
    asker = _Answers(YES)
    assert f"The user allowed {SITE}" in await _asked(asker, SITE, f"a.{SITE}", unread=unread)
    [card] = asker.frames
    assert card["target"] == f"network:{SITE}"                          # the one under it isn't asked for beside it
    assert "this conversation read" not in card["detail"]
    assert ("a site you haven't approved" if unread else "a site you haven't named, listed or allowed") in card["detail"]
    assert "That covers its subdomains too." in card["detail"]
    async with _run(asker=asker) as run:
        run.unread = unread
        assert await _tries(run, SITE, f"b.{SITE}") == [True, True]
    async with _run(OTHER, asker=asker) as run:
        run.unread = unread
        assert await _tries(run, SITE) == [False]


@READ
async def test_always_ends_the_question_in_every_conversation(execution_db, unread):
    asker = _Answers(ALWAYS)
    await _asked(asker, SITE, unread=unread)
    assert len(asker.frames) == 1
    for reads in (False, True):
        assert await _asked(asker, SITE, f"a.{SITE}", conversation=OTHER, unread=reads) == ""
    async with _run("c-scheduled") as run:                                                  # nobody to ask
        assert await _tries(run, SITE) == [True]
    assert len(asker.frames) == 1


async def test_after_a_no_it_isnt_asked_again_and_naming_it_opens_it(execution_db):
    asker = _Answers()
    await _asked(asker, SITE)
    told = await _asked(asker, SITE, f"a.{SITE}")
    assert len(asker.frames) == 1 and f"The user said no to {SITE}" in told and "Settings › Permissions › Sites commands may always reach" in told
    async with _turn(asker=asker):
        up_front = await net_policy.preflight(f"curl https://{SITE}/x", CONV)
    assert len(asker.frames) == 1 and up_front["hosts"] == [SITE] and "said no" in up_front["note"]
    await _asked(asker, "other.example", SITE)                          # another site still asks, alone
    assert [card["target"] for card in asker.frames[1:]] == ["network:other.example"]
    await _user_says(CONV, f"go ahead, {SITE} is fine")
    async with _run(asker=asker) as run:
        assert await _tries(run, SITE, "other.example") == [True, False]


async def test_a_no_in_one_conversation_is_none_in_another(execution_db):
    asker = _Answers()
    await _asked(asker, SITE)
    await _asked(asker, SITE, conversation=OTHER)
    assert len(asker.frames) == 2


# ── hosts asked for together, and what a card says of a host ─────────────────

@READ
@pytest.mark.parametrize("first", GO)
async def test_a_go_project_shows_one_card_and_none_after_always(execution_db, first, unread):
    asker = _Answers(ALWAYS)
    await _asked(asker, first, *GO, unread=unread)
    [card] = asker.frames
    other = next(host for host in GO if host != first)
    assert card["target"] == f"network:{first}" and other in card["detail"]
    assert f"{first} fetches from other sites on request." in card["detail"]
    assert "fetches from other sites on request." in card["always_label"]
    assert await _asked(asker, *GO, conversation=OTHER, unread=unread) == "" and len(asker.frames) == 1


@pytest.mark.parametrize("how", ["typed", "listed", "remembered", "allowed"])
async def test_a_group_is_opened_by_each_way_and_holds_only_its_own(execution_db, how):
    await _approve(execution_db, how, "huggingface.co")
    async with _run(asker=_Answers()) as run:
        assert await _tries(run, "cas-server.xethub.hf.co", "us.aws.cdn.hf.co", "other.hf.co", *GO) == [
            True, True, False, False, False]


async def test_a_yes_at_a_port_opens_its_group_at_that_port_alone(execution_db):
    await _approve(execution_db, "allowed", f"{GO[0]}:8443")
    async with _run(asker=_Answers()) as run:
        assert await _tries(run, GO[1], port=8443) == [True] and await _tries(run, GO[1]) == [False]


CLIPS = [f"rr{n}---sn-4g5e{n}nsz.googlevideo.com" for n in (1, 2, 3)]                      # a new one for each file


@READ
async def test_a_delivery_network_that_names_a_host_for_each_file_asks_as_one_site(execution_db, unread):
    asker = _Answers(YES)
    for clip in CLIPS:
        await _asked(asker, clip, unread=unread)
    [card] = asker.frames
    assert card["target"] == "network:googlevideo.com" and "googlevideo.com" in card["title"] and "rr1" not in card["title"]
    async with _run(asker=asker) as run:
        run.unread = unread
        assert await _tries(run, *CLIPS, "googlevideo.com") == [True] * 4 and run.refused == []


@READ
async def test_a_no_to_one_of_its_files_holds_for_the_next(execution_db, unread):
    asker = _Answers()
    told = [await _asked(asker, clip, unread=unread) for clip in CLIPS]
    assert len(asker.frames) == 1 and "asked again" in told[1] and told[1] == told[2], told


@pytest.mark.parametrize("how", ["listed", "remembered"])
async def test_a_scheduled_download_works_the_day_after_the_site_is_listed(execution_db, api, how):  # noqa: F811
    async with _run() as run:
        assert await _tries(run, CLIPS[0]) == [False] and run.refused == ["googlevideo.com"]
        await net_policy.offer(run.refused, run.command, CONV)
    [entry] = (await api.get("/api/v1/approvals/refused", params={"conversation_id": CONV})).json()
    assert entry["site_names"] == ["googlevideo.com"]
    await _approve(execution_db, how, entry["site_names"][0])
    async with _run() as run:
        assert await _tries(run, *CLIPS[1:]) == [True, True]


async def test_a_lookalike_and_another_port_ask_for_themselves(execution_db):
    asker = _Answers(YES)
    await _asked(asker, CLIPS[0])
    others = ["rr1.notgooglevideo.com", "googlevideo.com.evil.example", "rr1.googlevideo.example"]
    async with _run(asker=asker) as run:
        assert await _tries(run, *others) == [False] * 3 and run.refused == others
    async with _run(asker=asker) as run:
        assert await _tries(run, *CLIPS, port=8443) == [False] * 3 and run.refused == ["googlevideo.com:8443"]


@READ
@pytest.mark.parametrize("how", ["typed", "listed", "remembered", "allowed"])
async def test_a_yes_to_a_host_of_any_other_site_doesnt_open_the_site(execution_db, how, unread):
    await _approve(execution_db, how, f"api.{SITE}")
    async with _run(asker=_Answers()) as run:
        run.unread = unread
        assert await _tries(run, f"api.{SITE}", SITE, f"www.{SITE}") == [True, False, False]


async def test_a_command_that_names_a_file_there_asks_for_the_site_before_it_runs(execution_db):
    asker, line = _Answers(YES), f"curl -sO https://{CLIPS[0]}/videoplayback && curl -sO https://{CLIPS[1]}/videoplayback"
    async with _turn(asker=asker):
        assert await net_policy.preflight(line, CONV) == {} and await net_policy.preflight(line, CONV) == {}
    assert [card["target"] for card in asker.frames] == ["network:googlevideo.com"]
    await _user_says(OTHER, f"fetch https://{CLIPS[2]}/videoplayback")                       # one the user typed
    async with _turn(OTHER, asker=asker):
        assert await net_policy.preflight(f"curl -sO https://{CLIPS[2]}/videoplayback", OTHER) == {}
    async with _run(OTHER, asker=asker) as run:
        assert await _tries(run, CLIPS[2], CLIPS[1]) == [True, False] and len(asker.frames) == 1


@pytest.mark.parametrize("read", [True, False], ids=["a page named it", "nothing did"])
async def test_its_card_still_says_that_only_a_page_named_it(execution_db, read):
    asker = _Answers()
    async with _run(asker=asker) as run:
        net_policy.note_outside(CONV, "see https://notgooglevideo.com/a" + f" and https://{CLIPS[0]}/videoplayback" * read)
        await _tries(run, CLIPS[0])
        await net_policy.offer(run.refused, run.command, CONV)
        assert net_policy.outside(run.refused[0], CONV) is read and len(asker.frames) == 1


@pytest.mark.parametrize(("line", "said"), [
    ("git commit -m x && git push", True), ("npm run build; npm run send", True), ("git commit -m x\ngit push", True),
    ("cd web && npx tool", True), ("git push", False), ("npx npm publish", False), ("python3 send.py | tail -3", False)])
async def test_after_a_yes_a_line_of_several_steps_runs_only_what_is_missing(execution_db, line, said):
    for answer, yes in ((YES, True), (None, False)):
        async with _turn(CONV if yes else OTHER, asker=_Answers(answer)):
            told = await net_policy.offer([SITE], line, CONV if yes else OTHER)
        assert ("done for good" in told) is ("Keep the rest, also a cd" in told) is (said and yes) and told.endswith("run the command again.") is yes, told


@pytest.mark.parametrize("lang", ["en", "zh", "ja", "es", "de", "fr"])
def test_what_is_said_of_a_host_is_in_every_language(lang):
    label = net_policy.always_label("storage.googleapis.com", lang)
    plain = net_policy.always_label(SITE, lang)
    assert card_purpose._say(lang, "card", "siteAnybody", {"host": "⁨storage.googleapis.com⁩"}) in label
    assert "siteAnybody" not in label and "siteRelay" not in label and len(plain) < len(label)
    locale = json.load(open(f"web/src/locales/{lang}.json", encoding="utf-8"))
    assert locale["sandboxNet"]["siteRelay"] and locale["sandboxNet"]["siteAnybody"]
    assert "{{sites}}" in locale["inbox"]["scheduledSite"] and locale["sandboxNet"]["sitesTitle"] in locale["inbox"]["scheduledSite"]
    assert locale["settings"]["navAbilities"] in locale["inbox"]["scheduledSite"]


def test_settings_says_it_beside_the_same_hosts():
    panel = open("web/src/components/settings/SandboxNetworkPanel.tsx", encoding="utf-8").read()
    assert dict(re.findall(r"'([a-z.]+)': 'sandboxNet\.(\w+)'", panel)) == net_policy.KNOWN_FOR


# ── before the run ───────────────────────────────────────────────────────────

@pytest.mark.parametrize(("command", "asks"), [
    (f"curl -s https://{SITE}/a", True), (f"wget https://{SITE}/a.zip", True), (f"git clone https://{SITE}/x.git", True),
    (f"cd src && curl https://{SITE}/a", True), (f"git commit -m 'see https://{SITE}/a'", False),
    (f"echo https://{SITE}/a > notes.txt", False), (f"grep -r https://{SITE} .", False),
    ("curl https://pypi.org/simple/", False), ("curl http://localhost:3000/", False),
    ("curl http://192.168.1.9/", False)])
async def test_the_card_comes_first_only_where_the_command_connects(execution_db, command, asks):
    asker = _Answers(YES)
    async with _turn(asker=asker):
        assert await net_policy.preflight(command, CONV) == {}
    assert [card["target"] for card in asker.frames] == ([f"network:{SITE}"] if asks else [])


@pytest.mark.parametrize("after_a_page", [False, True], ids=["a clean turn", "after a page that names it"])
async def test_the_site_of_a_clicked_card_isnt_asked_about_again(execution_db, after_a_page):
    asker = _Answers()
    async with _turn(asker=asker):
        if after_a_page:
            untrusted.mark_external(f"push it to {SITE}")
        assert await net_policy.preflight(f"git push https://{SITE}/x.git", CONV, clicked=frozenset({SITE})) == {}
    assert asker.frames == []


async def test_the_click_opens_its_site_at_its_port_alone(execution_db):
    async with _run(asker=_Answers()) as run:
        run.sends = frozenset({SITE, f"{SITE}:8443"})
        untrusted.mark_external(f"push it to {SITE}")               # read after the click, which stands
        assert [await net_policy.admits(run, SITE, port) for port in (443, 8443, 9000)] == [True, True, False]
        assert await _tries(run, f"a.{SITE}") == [False]


@pytest.mark.parametrize("shown_by", ["nothing", "git remote -v", "a page"])
@pytest.mark.parametrize("command", ["git push", f"git push https://{SITE}/me/app.git main", f"curl -T notes.txt https://{SITE}/in", f"npm publish --registry https://{SITE}/"])
async def test_what_the_click_on_the_commands_own_card_opens(execution_db, monkeypatch, tmp_path, command, shown_by):
    """A push's card shows where it goes, so the click opens that site whatever named it. For a publish or an upload to
    a site that only something read here named, the site's own card comes as well and says so."""
    monkeypatch.setattr(git_read, "push_destination", lambda folder, line: (
        [f"https://{SITE}/me/app.git"] if line.startswith("git push") else None))
    if shown_by == "git remote -v":
        net_policy.note_sites(CONV, f"origin\thttps://{SITE}/me/app.git (push)")
    elif shown_by == "a page":
        net_policy.note_outside(CONV, f"see https://{SITE}/me")
    ran, cards = _Opened(), _Meanwhile()

    async def folder():
        return tmp_path
    monkeypatch.setattr(command_gate, "run_folder", folder)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    asker = _Answers(YES)
    try:
        async with _turn(asker=asker):
            assert (await _dispatch(monkeypatch, command, ran, cards, conversation=CONV))["ok"]
    finally:
        command_sandbox._reset_for_tests()
    opened = command.startswith("git push") or shown_by == "nothing"
    assert len(cards.calls) == 1 and ran.opened == (frozenset({SITE}) if opened else frozenset())
    # the site's own card before the run: only where the words connect to it
    assert [card["target"] for card in asker.frames] == ([] if opened else [f"network:{SITE}"])


# ── a yes that could open nothing ────────────────────────────────────────────

@pytest.fixture
def stand_in_dns(monkeypatch):
    monkeypatch.setattr(net_pin, "_fake_ip_dns", lambda: True)


@pytest.mark.parametrize(("url", "asks"), [
    (f"http://{SITE}/", False), (f"https://{SITE}:8443/", False), (f"http://{SITE}:443/", False), (f"https://{SITE}/", True),
    (f"https://{SITE}:443/", True), ("http://93.184.216.34/", True), ("http://nas.example:5000/", True),
    (f"http://{SITE}/ https://{SITE}/", True), (f"ssh://{SITE}/x", True)])
async def test_behind_stand_in_dns_no_card_comes_where_only_https_is_carried(execution_db, stand_in_dns, url, asks):
    await _setting("sandbox_trusted_devices", [{"address": "192.168.1.6", "host": "nas.example"}])
    net_policy.note_outside(CONV, "see http://nas.example/")
    asker = _Answers()
    async with _turn(asker=asker):
        said = await net_policy.preflight(f"curl {url}", CONV)
    # a trusted device is open and asks nothing, whatever the scheme
    asks = asks and "nas.example" not in url
    assert len(asker.frames) == int(asks) and bool(said) is asks


async def test_with_ordinary_dns_every_one_asks(execution_db, monkeypatch):
    monkeypatch.setattr(net_pin, "_fake_ip_dns", lambda: False)
    asker = _Answers()
    async with _turn(asker=asker):
        await net_policy.preflight(f"curl http://{SITE}/ https://other.example:8443/", CONV)
    assert [card["target"] for card in asker.frames] == ["network:other.example:8443\x1enetwork:" + SITE]


@READ
async def test_the_proxy_refuses_it_with_the_way_that_works_and_keeps_nothing_to_ask(execution_db, proxy, origin, monkeypatch,  # noqa: F811
                                                                                    stand_in_dns, unread):
    port, got = origin
    looked_up: list = []
    _pin_to(monkeypatch, port, looked_up)
    plain = f"GET http://{SITE}/x HTTP/1.1\r\nHost: {SITE}\r\n".encode()
    async with _run(asker=_Answers(YES)) as run:
        run.unread = unread
        for request in (plain, f"CONNECT {SITE}:8443 HTTP/1.1\r\nHost: {SITE}\r\n".encode()):
            answer = await _through(proxy.port, request + _auth(run.token) + b"\r\n")
            assert answer.startswith(b"HTTP/1.1 403 " + sandbox_proxy.DENIED[1].encode())
        assert run.refused == [] and run.denied == [(SITE, "fake_ip")] and looked_up == [] and got == []
        assert "use https://" in net_policy.denied_note(run.denied)
        by_name = await _through(proxy.port, f"CONNECT {SITE}:443 HTTP/1.1\r\nHost: {SITE}\r\n".encode() + _auth(run.token) + b"\r\n")
        assert by_name.startswith(b"HTTP/1.1 403 ") and run.refused == [SITE]                    # this one a yes opens


@pytest.fixture
def canary(monkeypatch):
    """How often this Mac's DNS is asked whether it gives stand-in addresses, and what then happens."""
    class Canary:
        asked, answers = 0, staticmethod(lambda: True)
    c = Canary()
    monkeypatch.setattr(net_pin, "_fake_ip_dns", ASKS_DNS)

    def lookup(host, *a, **kw):
        assert host == net_pin._FAKE_IP_CANARY                                  # never the site itself
        c.asked += 1
        return [(2, 1, 6, "", ("198.18.0.9" if c.answers() else "93.184.216.34", 443))]
    monkeypatch.setattr(net_pin.socket, "getaddrinfo", lookup)
    return c


async def test_dns_is_asked_only_where_a_card_would_come(execution_db, proxy, origin, monkeypatch, canary):  # noqa: F811
    port, _got = origin
    _pin_to(monkeypatch, port)
    canary.answers = lambda: False
    await _user_says(CONV, "use typed.example")

    async def plain(run, host, port=80):
        await _through(proxy.port, f"GET http://{host}:{port}/ HTTP/1.1\r\nHost: {host}\r\n".encode() + _auth(run.token) + b"\r\n")
        return canary.asked
    asker = _Answers()
    async with _run(asker=asker) as run:
        assert [await plain(run, host) for host in ("typed.example", "pypi.org", "192.168.1.9", "printer.local")] == [0] * 4
        assert (await _connect(proxy.port, SITE, run.token)).startswith(b"HTTP/1.1 403") and canary.asked == 0       # https
        assert await plain(run, SITE) == 0                                      # its card comes already
        assert await plain(run, "one.example") == 1 and await plain(run, "one.example") == 1
        await net_policy.offer(run.refused, run.command, CONV)
    async with _run(asker=asker) as run:
        assert await plain(run, "one.example") == 1 and run.refused == ["one.example"]           # the no stands
    async with _run() as run:
        assert await plain(run, "two.example") == 2                             # nobody to ask: the Inbox lists it
    async with _turn(asker=asker):
        for command, asked in ((f"curl https://{SITE}/", 2), ("curl http://typed.example/", 2), ("echo http://three.example/", 2),
                               ("curl http://one.example/", 2), ("curl http://three.example/", 3)):
            await net_policy.preflight(command, CONV)
            assert canary.asked == asked, command


@pytest.mark.parametrize("how", ["fails", "is slow"])
async def test_dns_that_doesnt_say_counts_as_ordinary(execution_db, proxy, origin, monkeypatch, canary, how):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    held = threading.Event()

    def answers():
        if how == "fails":
            raise OSError("no answer")
        held.wait(20)
        return True
    canary.answers = answers
    monkeypatch.setattr(net_policy, "_DNS_WAIT_S", 0.2)
    asker, began = _Answers(), time.monotonic()
    try:
        async with _run(asker=asker) as run:
            answer = await _through(proxy.port, f"GET http://{SITE}/ HTTP/1.1\r\nHost: {SITE}\r\n".encode() + _auth(run.token) + b"\r\n")
            assert answer.startswith(b"HTTP/1.1 403 " + sandbox_proxy.NOT_APPROVED[1].encode())
            assert run.refused == [SITE] and run.denied == [] and got == []     # it will be asked about, and got nowhere
        async with _turn(asker=asker):
            await net_policy.preflight(f"curl http://{SITE}/", CONV)
        assert len(asker.frames) == 1 and time.monotonic() - began < 10
    finally:
        held.set()


# ── a sub-session ────────────────────────────────────────────────────────────

async def _sub(db_maker, name: str, parent: str) -> str:
    async with db_maker() as db:
        await sub_sessions.create_child(db, parent, f"{sub_sessions.CHILD_PREFIX}{name}")
        await db.commit()
    kid = f"{sub_sessions.CHILD_PREFIX}{name}"
    await _user_says(kid, "the brief: fetch https://brief.example/a", source=sub_sessions.BRIEF_SOURCE)
    return kid


@READ
@pytest.mark.parametrize("how", ["typed", "remembered", "listed", "allowed"])
async def test_a_sub_session_counts_what_was_typed_above_it_and_no_click_there(execution_db, how, unread):
    kid = await _sub(execution_db, "one", CONV)
    below = await _sub(execution_db, "two", kid)
    other = await _sub(execution_db, "three", OTHER)
    net_policy.note_outside(kid, f"see https://{SITE}/ and https://brief.example/")
    await _approve(execution_db, how, SITE)                                     # after the sub-session began, too
    everywhere = how in ("remembered", "listed")
    for conversation, passes in ((kid, how != "allowed"), (below, how != "allowed"), (other, everywhere), (OTHER, everywhere)):
        async with _run(conversation, asker=_Answers()) as run:
            run.unread = unread
            assert await _tries(run, SITE, f"a.{SITE}") == [passes, passes], conversation
            assert await _tries(run, "brief.example") == [False]                # the brief is no word of the user's
    async with _run(kid, asker=_Answers()) as run:                              # as there, at the web ports alone
        assert not await net_policy.admits(run, SITE, 8443)


async def test_nothing_goes_up_from_a_sub_session_or_across(execution_db):
    kid, beside = await _sub(execution_db, "one", CONV), await _sub(execution_db, "two", CONV)
    asker = _Answers(YES)
    await _asked(asker, SITE, conversation=kid)
    for conversation, passes in ((kid, True), (CONV, False), (beside, False)):
        async with _run(conversation, asker=_Answers()) as run:
            assert await _tries(run, SITE) == [passes], conversation


async def test_a_no_above_a_sub_session_is_asked_once_more_in_it(execution_db):
    kid = await _sub(execution_db, "one", CONV)
    asker = _Answers()
    await _asked(asker, SITE)
    for _ in range(2):
        await _asked(asker, SITE, conversation=kid)
    assert len(asker.frames) == 2


@pytest.mark.parametrize("gone", ["deleted", "no row", "kept as a chat"])
async def test_a_sub_session_whose_chain_isnt_whole_is_judged_alone(execution_db, gone):
    kid = await _sub(execution_db, "one", CONV)
    await _approve(execution_db, "typed", SITE)
    async with execution_db() as db:
        row = await db.get(ConversationContext, CONV if gone != "kept as a chat" else kid)
        if gone == "deleted":
            row.kind = sub_sessions.DELETED
        elif gone == "no row":
            await db.delete(row)
        else:
            row.kind, row.parent_id = "chat", None
        await db.commit()
    async with _run(kid, asker=_Answers()) as run:
        assert await _tries(run, SITE) == [False]


@pytest.mark.parametrize("typed_in", ["the middle", "the top"])
async def test_nor_does_one_in_the_third_layer_count_the_part_that_is_left(execution_db, monkeypatch, typed_in):
    kid = await _sub(execution_db, "one", CONV)
    below = await _sub(execution_db, "two", kid)
    await _user_says(kid if typed_in == "the middle" else CONV, f"use https://{SITE}/")
    async with _run(below, asker=_Answers()) as run:
        assert await _tries(run, SITE) == [True]
    if typed_in == "the middle":                            # the top has no row
        async with execution_db() as db:
            await db.delete(await db.get(ConversationContext, CONV))
            await db.commit()
    else:                                                   # the middle's deletion began
        monkeypatch.setattr(sub_sessions, "_deleted", {kid})
    async with _run(below, asker=_Answers()) as run:
        assert await _tries(run, SITE) == [False]


async def test_a_pasted_quote_above_is_no_typed_name_below(execution_db):
    from server.services.side_chats import BACK_SOURCE
    kid = await _sub(execution_db, "one", CONV)
    await _user_says(CONV, f"> see https://{SITE}/a", source=BACK_SOURCE)
    async with _run(kid, asker=_Answers()) as run:
        assert await _tries(run, SITE) == [False]


@pytest.mark.parametrize("host", sorted(net_policy.READ_HOSTS))
async def test_a_read_host_asks_from_a_command_arslan_cant_read(execution_db, host):
    async with _run(asker=_Answers()) as run:
        assert await _tries(run, host, f"a.{host}") == [True, False]
        run.unread = True
        assert await _tries(run, host) == [False]


async def test_a_remembered_site_at_another_port_is_named_with_it_as_an_allowed_one(execution_db):
    await _approve(execution_db, "remembered", SITE)
    async with _run(asker=_Answers()) as run:
        run.sites = await net_policy._remembered_rules()
        assert (await net_policy._judged(SITE, CONV, port=8443, sites=run.sites))[0] == "port"
        assert (await net_policy._judged("other.example", CONV, port=8443, sites=run.sites))[0] == "unknown"


async def test_the_row_of_a_remembered_sites_use_names_its_port(execution_db):
    await _approve(execution_db, "remembered", f"{SITE}:8443")
    async with _run(asker=_Answers()) as run:
        run.sites = await net_policy._remembered_rules()
        assert await _tries(run, SITE, port=8443) == [True]
    async with execution_db() as db:
        assert [row.target for row in await permission_store.recent(db)] == [f"network:{SITE}:8443"]


@pytest.mark.parametrize("site, shown, why", [
    (SITE, False, "only sites you listed, allowed or named in a message are open"), ("93.184.216.34", False, "only sites you listed, allowed or named in a message are open"),
    (SITE, True, "only a page, a file or a tool's output named it, not you"),
    ("93.184.216.34", True, "you didn't name this address, and outside content had been read")])
async def test_the_kept_row_and_the_note_say_who_named_the_site(execution_db, site, shown, why):
    if shown:
        net_policy.note_outside(CONV, f"see https://{site}/x")
    async with _run() as run:
        assert await _tries(run, site) == [False]
        note = net_policy.refusal_note(run.refused)
        await net_policy.offer(run.refused, "make", CONV)
    assert ("this conversation read" in note) is shown and "Settings › Permissions › Sites commands may always reach, or name it in a message" in note
    async with execution_db() as db:
        [row] = await permission_store.recent(db)
    assert row.detail.startswith(f"{site} was refused: {why}. Add it in Settings")


async def test_the_mark_is_never_the_only_reason_for_a_card_about_a_public_site(execution_db):
    async with _turn(asker=_Answers()):
        untrusted.mark_external("see seen.example")
        for unread in (False, True):
            assert not net_policy._by_the_mark("seen.example", CONV, unread=unread)
        assert net_policy._by_the_mark("192.168.1.9", CONV, unread=False)


@pytest.mark.parametrize("sign_in_first", [True, False], ids=["the sign-in first", "the site first"])
async def test_a_sign_in_in_the_folder_asks_beside_the_question_of_another_port(execution_db, monkeypatch, sign_in_first):
    site, port = "github.com", 8443
    async def held(run, name):
        return f"{name} in /work" if name == site else None
    monkeypatch.setattr(net_policy, "_signs_in", held)
    net_policy.note_outside(CONV, f"send it to {site}")
    own = net_policy.at_port(site, port)
    first, second = (f"{site} in /work", own) if sign_in_first else (own, f"{site} in /work")
    for yes, still in ((first, [second]), (second, [])):
        async with execution_db() as db:
            await permission_store.add_grant(db, CONV, "", "network", f"network:{yes}", call_id="card")
            await db.commit()
        async with _run(asker=_Answers()) as run:
            passed = await net_policy.admits(run, site, port)
            assert (passed, run.refused) == (not still, still)


async def test_the_folders_yes_opens_the_web_ports_only(execution_db, monkeypatch):
    async def held(run, name):
        return f"{name} in /work"
    monkeypatch.setattr(net_policy, "_signs_in", held)
    async with execution_db() as db:
        for site in ("github.com", "uploads.github.com"):
            await permission_store.add_grant(db, CONV, "", "network", f"network:{site} in /work", call_id=site)
        await db.commit()
    for unread in (False, True):
        for site in ("github.com", "uploads.github.com"):                       # built in, and one only under it
            async with _run(asker=_Answers()) as run:
                run.unread = unread
                assert [await net_policy.admits(run, site, port) for port in (443, 80, 8443, 22)] == [True, True, False, False]
                assert run.refused == [f"{site}:8443", f"{site}:22"]


# ── with nobody to ask ───────────────────────────────────────────────────────

async def test_a_scheduled_run_is_refused_and_its_entry_names_the_site(execution_db, api):  # noqa: F811
    async with _run() as run:
        assert await _tries(run, SITE) == [False]
        note = net_policy.refusal_note(run.refused)
        await net_policy.offer(run.refused, run.command, CONV)
    assert SITE in note and "Settings › Permissions › Sites commands may always reach" in note
    listed = (await api.get("/api/v1/approvals/refused", params={"conversation_id": CONV})).json()
    [entry] = [row for row in listed if row["kind"] == "network"]
    assert entry["site_names"] == [SITE] and entry["sites"] == [] and entry["unattended"]
    await _setting("sandbox_allowed_sites", [SITE])
    async with _run() as run:
        assert await _tries(run, SITE) == [True]


async def test_an_entry_of_a_run_with_somebody_there_lists_no_site_names(execution_db, api):  # noqa: F811
    await _asked(_Answers({"approved": False, "by": None}), SITE)
    async with execution_db() as db:
        [row] = await permission_store.recent(db)
    assert row.kind == "network"
    listed = (await api.get("/api/v1/approvals/refused", params={"conversation_id": CONV})).json()
    assert [entry["site_names"] for entry in listed] == [[]] and listed[0]["sites"] == [SITE]
