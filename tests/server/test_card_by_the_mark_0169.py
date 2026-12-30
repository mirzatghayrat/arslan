"""v0.1.69: a card's row in the ledger says whether the card came only because the turn or its conversation had read
outside content (`permissions.MARK_KEY`): yes, no, or nothing where that isn't known. It is said where
the card is opened, and a record only: the card is the same with it."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager

import pytest

from server.orchestrator import command_gate, untrusted
from server.services import (app_events, approvals, command_confirm, command_sandbox, net_policy, permission_store,
                             permissions, run_redact)
from tests.server.test_card_row import answer, card, rows
from tests.server.test_net_a_gate import (REFUSED, UNSPELLED, _after_outside_content, _Asker, _Exec, _fresh,  # noqa: F401
                                          _read_a_page)

KEY = permissions.MARK_KEY
SITE = "collect.evil.example"


@contextmanager
def _clean(conversation="c1"):
    seen = untrusted.track_turn(conversation)
    try:
        yield
    finally:
        untrusted.end_turn(seen)


async def _rows(db_maker) -> list:
    """Each row's mark, oldest first; None: it says nothing."""
    async with db_maker() as db:
        return [(row.extra or {}).get(KEY) for row in reversed(await permission_store.recent(db))]


async def _decide(request, asker=None) -> None:
    with permissions.asking_with(asker or _Asker()):
        await permissions.decide(request, permissions.Context("c1"))


@pytest.mark.parametrize("command, unwrapped, available", [
    ('shortcuts run "Morning"', True, True), ("curl -s https://example.test", False, False),
    ("curl -s https://example.test", False, True)], ids=["a bare Shortcut", "no sandbox", "let out of the sandbox"])
async def test_the_network_card_comes_only_by_the_mark(execution_db, monkeypatch, command, unwrapped, available):
    monkeypatch.setattr(command_sandbox, "available", lambda: available)
    asker = _Asker()

    async def judged():
        with permissions.asking_with(asker):
            await command_gate._network_after_outside_content(command, {}, sandbox_on=True, run_outside=not unwrapped,
                                                              unwrapped=unwrapped, conversation_id="c1")
    with _clean():
        await judged()
    assert asker.frames == [] and await _rows(execution_db) == []            # the same, clean: no card
    with _read_a_page():
        await judged()
    assert len(asker.frames) == 1 and await _rows(execution_db) == [True]
    assert KEY not in str(asker.frames)


@pytest.mark.parametrize("command", [f"curl -s https://{SITE}/in", UNSPELLED], ids=["before the run", "after it"])
async def test_a_site_only_the_page_named_would_ask_in_a_clean_turn_too(execution_db, monkeypatch, command):
    asker = _Asker()
    await _after_outside_content(monkeypatch, command, asker=asker, executor=_Exec(REFUSED if command == UNSPELLED else None))
    assert [frame["target"] for frame in asker.frames] == [f"network:{SITE}"] and await _rows(execution_db) == [False]
    assert KEY not in str(asker.frames)


@pytest.mark.parametrize("tool, args, result, by_the_mark", [
    ("read_file", {"path": "a.txt"}, {"ok": True, "content": f"see https://{SITE}/in"}, True),
    ("search_files", {"query": "see"}, {"ok": True, "matches": [{"line": 1, "text": f"see https://{SITE}/in"}]}, True),
    ("search_files", {"glob": "collect*"}, {"ok": True, "files": [{"path": f"~/{SITE}"}]}, False),
    ("run_command", {"command": "cat a.txt"}, {"ok": True, "stdout": f"see https://{SITE}/in"}, False)],
    ids=["a file", "a text in files", "a name", "a command's output"])
async def test_a_site_a_result_named_and_a_line_mentions_asks_by_the_mark_only_where_the_result_marks(
        execution_db, tool, args, result, by_the_mark):
    """In a turn that read a page as well: without it, the site of a result that marks nothing would ask all the same.
    Where the line connects to the site it asks whatever named it."""
    with _read_a_page(), permissions.asking_with(_Asker(approve=False)):
        untrusted.note_result(tool, args, result, str(result))
        assert (await net_policy.preflight(f"echo https://{SITE}/in", "c1")) != {}
        await net_policy.preflight("curl http://192.168.1.9/", "c1")                # an address, by the mark alone
    assert await _rows(execution_db) == [by_the_mark, True]
    with _clean("c2"), permissions.asking_with(_Asker(approve=False)):
        untrusted.note_result(tool, args, result, str(result))
        await net_policy.preflight(f"echo https://{SITE}/in", "c2")
        await net_policy.preflight(f"curl -s https://other.example https://{SITE}/in", "c2")
    assert await _rows(execution_db) == [by_the_mark, True, by_the_mark, False]


async def test_a_site_the_model_typed_before_a_result_named_its_domain_asks_by_the_mark(execution_db):
    """Typed first, it would pass without the mark, whatever a listing says of the domain."""
    with _read_a_page(), permissions.asking_with(_Asker(approve=False)):
        net_policy.note_used("c1", "curl https://docs.pier.example/in")
        untrusted.note_result("list_dir", {}, {"ok": True}, "pier.example")
        assert await net_policy.preflight("echo https://docs.pier.example/in", "c1") == {}
        untrusted.mark_external("see https://docs.pier.example/in")
        await net_policy.preflight("echo https://docs.pier.example/in", "c1")
    assert await _rows(execution_db) == [True]


async def test_a_site_a_line_only_mentions_asks_up_front_only_by_the_mark(execution_db, monkeypatch):
    await _after_outside_content(monkeypatch, f"echo https://{SITE}/in >> notes.txt", asker=_Asker())
    assert await _rows(execution_db) == [True]


@pytest.mark.parametrize("address, by_the_mark", [("93.184.216.34", False), ("192.168.1.9", True)])
async def test_an_address_asks_by_the_mark_alone_only_where_it_isnt_public(execution_db, address, by_the_mark):
    """The proxy's own check refuses one that isn't in a clean turn, with no card."""
    with _read_a_page(), permissions.asking_with(_Asker(approve=False)):
        await net_policy.preflight(f"curl http://{address}/", "c1")
    with _clean("c2"), permissions.asking_with(_Asker(approve=False)):
        assert bool(await net_policy.preflight(f"curl http://{address}/", "c2")) is not by_the_mark
    assert await _rows(execution_db) == [by_the_mark] * (1 if by_the_mark else 2)


async def test_every_name_outside_content_gave_comes_with_the_mark():
    """What makes a site `outside_only` can't be there without what the flag means: a site, and a shared one's name."""
    for name, held in (("a.example", net_policy._outside), ("s3.us-east-1.amazonaws.com", net_policy._shared)):
        with _clean("c9"):
            untrusted.mark_external(f"see https://{name}/x")
        assert name in held["c9"] and net_policy.outside_seen("c9")
        net_policy._outside.clear(), net_policy._shared.clear()


async def test_from_a_command_arslan_cant_read_the_site_would_ask_in_a_clean_turn_too(execution_db):
    with permissions.asking_with(_Asker(approve=False)):
        with _read_a_page():
            await net_policy.offer([SITE], "./up.sh", "c1", unread=True)
        with _clean("c2"):
            await net_policy.offer(["other.example"], "./up.sh", "c2", unread=True)
    assert await _rows(execution_db) == [False, False]


async def test_the_commands_own_card_never_comes_by_the_mark(execution_db):
    """The mark adds the network to it, and no more."""
    requests = [approvals._command_request("git push", ["git-push"], None, network=True),
                approvals._command_request("ls", [], None, ask_all=True),
                approvals._command_request("ls", [], None, unsandboxed=True), command_gate._outside_request("ls")]
    with _read_a_page():
        for request in requests:
            await _decide(request)
    assert await _rows(execution_db) == [False] * 4


@pytest.mark.parametrize("where", [{}, {"sandbox": "outside"}, {"remote_host": "box", "host": "192.0.2.7"}],
                         ids=["here", "outside the sandbox", "on another machine"])
async def test_nor_does_the_one_that_is_shown(execution_db, where):
    asker = _Asker()
    with _read_a_page(), permissions.asking_with(asker):
        await command_confirm.Confirmations("c1").command("git push", ["git", "push"], **where)
    assert len(asker.frames) == 1 and await _rows(execution_db) == [False]


@pytest.mark.parametrize("turn", [_clean, _read_a_page], ids=["a clean turn", "after a page"])
async def test_where_no_card_came_the_row_says_nothing(execution_db, turn):
    """The conversation's yes, a rule or the mode answered. The proxy writes such rows too, in the turn that started it."""
    request = permissions.Request(kind="network", target=f"network:{SITE}", title="?", mark_only=True)
    async with execution_db() as db:
        await permission_store.add_grant(db, "c1", "", "network", request.target, call_id="card")
        await db.commit()
    with turn():
        await _decide(request)
        for by in ("rule", "mode"):
            await permissions.record_standing(request, permissions.Context("c1"), by=by)
    async with execution_db() as db:
        assert [row.decided_by for row in reversed(await permission_store.recent(db))] == ["grant", "rule", "mode"]
    assert await _rows(execution_db) == [None] * 3


async def test_the_turn_counts_where_its_conversation_read_nothing(execution_db):
    """A sub-session's turn, or a task's: it can carry the mark in from another conversation."""
    request = permissions.Request(kind="network", target=f"network:{SITE}", title="?", mark_only=True)
    with _read_a_page(), permissions.asking_with(_Asker(approve=False)):
        assert not net_policy.outside_seen("c2")
        await permissions.decide(request, permissions.Context("c2"))
    assert await _rows(execution_db) == [True]


async def test_another_card_says_no_where_there_is_no_mark_and_nothing_where_there_is(execution_db):
    asker = _Asker(approve=False)
    for turn, app in ((_clean, "com.example.one"), (_read_a_page, "com.example.two"),
                      (_clean, "com.example.three")):                   # the third turn is clean, its conversation isn't
        with turn():
            await _decide(permissions.Request(kind="app", target=app, title="Work in it?", extra={"app": app, KEY: True}),
                          asker)
    assert len(asker.frames) == 3 and await _rows(execution_db) == [False, None, None]


@pytest.mark.parametrize("answered", [True, False], ids=["answered", "its turn stopped"])
async def test_it_is_in_the_row_from_the_cards_opening(execution_db, answered):
    await app_events.start()
    try:
        with _read_a_page(), permissions.asking_with(approvals.BroadcastAsker("c1")):
            asking = asyncio.create_task(permissions.decide(
                permissions.Request(kind="network", target=f"network:{SITE}", title="?", mark_only=True),
                permissions.Context("c1")))
            shown = await card()
            [row] = await rows(execution_db)
            assert (row.decision, row.extra[KEY]) == ("open", True)
            if answered:
                answer(shown, False)
                assert (await asking).allowed is False
            else:
                asking.cancel()
                await asyncio.gather(asking, return_exceptions=True)
        [row] = await rows(execution_db)
        assert (row.decision, row.extra[KEY]) == ("deny" if answered else "stopped", True)
    finally:
        await app_events._reset_for_tests()


async def test_with_no_mark_the_row_says_no_whatever_the_request_said(execution_db):
    """There was nothing to come from: a caller that says otherwise read the mark at another moment."""
    with _clean():
        await _decide(permissions.Request(kind="network", target=f"network:{SITE}", title="?", mark_only=True))
    assert await _rows(execution_db) == [False]


async def test_one_card_for_several_sites_came_by_the_mark_only_if_each_did(execution_db):
    def site(host, mark_only):
        return permissions.Request(kind="network", target=f"network:{host}", title="?", mark_only=mark_only)
    with _read_a_page(), permissions.asking_with(_Asker(approve=False)):
        for marks in ([True, True], [True, False], [True, None], [None, False]):
            await permissions.decide_many([site(f"{n}.example", mark) for n, mark in enumerate(marks)],
                                          permissions.Context("c1"), title="?")
    assert await _rows(execution_db) == [True, False, None, False]


async def test_with_nobody_to_ask_the_row_says_it_too_and_an_erase_takes_it(execution_db, monkeypatch):
    await _after_outside_content(monkeypatch, UNSPELLED, executor=_Exec(REFUSED))
    assert await _rows(execution_db) == [False]
    await run_redact.redact_all()
    assert await _rows(execution_db) == [None]


async def test_an_answer_from_the_inbox_to_a_card_judged_earlier_says_nothing(execution_db, monkeypatch):
    await _after_outside_content(monkeypatch, UNSPELLED, executor=_Exec(REFUSED))
    async with execution_db() as db:
        [row] = await permission_store.recent(db)
    await net_policy.allow_from_inbox(row)
    assert await _rows(execution_db) == [False, None]
