"""`browser_run_code_unsafe` (`browser_run_code` in older versions) runs any JavaScript in the server's own process. Where that process is outside Arslan's sandbox
(a stdio server with no profile, whoever made it) each call asks on a red card of its own that shows the code, this time
only, in every mode; no yes given before answers for it, and its yes answers for nothing else (the designer's decision of
2026-12-20)."""
import itertools
import json
from unittest import mock

import pytest

from server.db.models import MCPServer, Tool
from server.mcp import catalog, discovery
from server.orchestrator import parallel_reads
from server.services import approvals, card_purpose, hard_rules, permission_store, permissions, task_service
from server.ws import protocol
from tests.server.test_mcp_destructive_grant import _grant, _in_mode, _loop, _stored
from tests.server.test_mcp_isolated_browser import MATCHES, MISSES, _call, started  # noqa: F401
from tests.server.test_s1_mcp_approval import Asker, _rows, _run, mcp, no, yes  # noqa: F401

RUN, OLD = "browser_run_code_unsafe", "browser_run_code"
KEY = discovery.mcp_tool_key(2, RUN)
CODE = {"code": "async (page) => {\n  return 1\n}"}
MODES = ("ask", "ask_risky", "full_access")
LANGS = ("en", "zh", "ja", "es", "de", "fr")


@pytest.fixture
async def has_tool(mcp):  # noqa: F811
    """Server 2 with the tool beside its others, as Playwright marks it."""
    maker, calls = mcp
    await _mark(maker, {"destructiveHint": True})
    return maker, calls


async def _mark(maker, hints, name=RUN, **server):
    key = discovery.mcp_tool_key(2, name)
    async with maker() as db:
        row = await db.get(Tool, key)
        if row is None:
            db.add(Tool(key=key, toolset_key="mcp_2", description="d", tier="orchestrator", status="wired", input_schema={},
                        external_name=name, annotations=hints))
        else:
            row.annotations = hints
        for field, value in server.items():
            setattr(await db.get(MCPServer, 2), field, value)
        await db.commit()


@pytest.mark.parametrize("mode", MODES)
async def test_each_call_asks_this_time_only_whatever_was_allowed_before(has_tool, monkeypatch, mode):
    """The server's yes for the conversation, the tool's own from before v0.1.67, and a stray rule: none covers it."""
    maker, calls = has_tool
    await _grant("mcp_2__delete_file")
    async with maker() as db:
        for kind in ("mcp_tool", "destructive"):
            await permission_store.add_grant(db, "conv-1", "", kind, KEY)
            await permission_store.add_rule(db, kind, KEY, label="x")
        await db.commit()
    before = await _stored(maker)
    _in_mode(monkeypatch, mode)
    for answer in (yes(), yes("conversation"), yes("always"), yes()):               # the same code each time
        out, [card] = await _call(RUN, answer, args=CODE)
        assert out["ok"] is True and calls[-1] == (RUN, CODE)
        assert (card["options"], card["perm_kind"], card["always_label"]) == (["once"], "destructive", "")
        assert "preselect" not in card
        row = (await _rows(maker))[-1]
        assert (row.target, row.decided_by, row.scope, row.grant_id) == (KEY, "user", "once", None)
    assert await _stored(maker) == before


async def test_its_yes_is_not_the_servers(has_tool):
    maker, _ = has_tool
    assert (await _call(RUN, yes("conversation"), args=CODE))[0]["ok"] is True
    assert await _stored(maker) == set()
    assert len((await _call("delete_file", no()))[1]) == 1


async def test_two_of_the_same_never_share_a_click(has_tool):
    cards = [(await _call(RUN, no(), args=CODE))[1][0] for _ in range(2)]
    assert cards[0]["dedupe"] != cards[1]["dedupe"]


@pytest.mark.parametrize("hints", [None, {"readOnlyHint": True}, {"destructiveHint": False},
                                   {"readOnlyHint": True, "destructiveHint": False}])
async def test_what_the_server_says_of_it_changes_nothing(has_tool, monkeypatch, hints):
    maker, _ = has_tool
    await _mark(maker, hints)
    for mode in MODES:
        _in_mode(monkeypatch, mode)
        _, [card] = await _call(RUN, no(), args=CODE)
        assert (card["options"], card["perm_kind"]) == (["once"], "destructive")
    assert await task_service.effect_of(KEY, CODE) == "external_write"
    assert await parallel_reads._mcp_reads({KEY, "mcp_2__read_file"}) == {"mcp_2__read_file"}
    _in_mode(monkeypatch, "plan")
    asker = Asker()
    assert (await _loop(KEY, asker, CODE))["code"] == "plan_mode" and asker.frames == []


async def test_nobody_to_ask_is_refused_at_once_even_after_a_yes(has_tool, monkeypatch):
    _, calls = has_tool
    await _grant("mcp_2__delete_file")
    calls.clear()
    for mode in MODES:
        _in_mode(monkeypatch, mode)
        out = await _run(KEY, CODE)
        assert (out["code"], out["executed"]) == ("no_one_to_ask", False)
    assert calls == []


@pytest.mark.real_mcp
@pytest.mark.parametrize("line", [MATCHES[0], *(MISSES[m] for m in ("not isolated", "another package", "a path", "a module path"))])
async def test_any_server_outside_the_sandbox_has_the_rule(started, monkeypatch, line):  # noqa: F811
    await started(*line)
    _in_mode(monkeypatch, "full_access")
    assert (await _call("browser_navigate", yes("conversation")))[0]["ok"] is True
    for _ in range(2):
        out, cards = await _call(RUN, yes(), args=CODE)
        assert out["ok"] is True and [c["options"] for c in cards] == [["once"]]


@pytest.mark.parametrize("server", [{"transport": "http", "url": "https://a.example/mcp"},
                                    {"sandbox": {"network": False, "folders": []}}])
async def test_a_remote_server_and_a_sandboxed_one_are_as_they_were(has_tool, server):
    maker, calls = has_tool
    await _mark(maker, {"destructiveHint": True}, **server)
    args = {"filename": "x.js"}
    _, [card] = await _call(RUN, yes("conversation"), args=args)
    assert card["options"] == ["once", "conversation"] and "runs_code" not in card and "still_asks" not in card
    assert json.loads(card["detail"]) == args and "sandbox" not in card["title"]
    out, cards = await _call(RUN, args=args)
    assert (out["ok"], cards) == (True, [])


@pytest.mark.parametrize("hints", [None, {"readOnlyHint": True}])
async def test_the_name_older_versions_give_it_is_held_alike(mcp, monkeypatch, hints):  # noqa: F811
    maker, calls = mcp
    await _mark(maker, hints, OLD)
    key = discovery.mcp_tool_key(2, OLD)
    await _grant("mcp_2__delete_file")
    _in_mode(monkeypatch, "full_access")
    for _ in range(2):
        out, [card] = await _call(OLD, yes("conversation"), args=CODE)
        assert out["ok"] is True and calls[-1] == (OLD, CODE)
        assert (card["options"], card["perm_kind"], card["runs_code"]) == (["once"], "destructive", True)
    assert (await _call(OLD, args={"filename": "x.js"}))[0]["code"] == "code_not_shown"
    assert await task_service.effect_of(key, CODE) == "external_write"
    assert await parallel_reads._mcp_reads({key, "mcp_2__read_file"}) == {"mcp_2__read_file"}


def test_only_the_two_exact_names():
    here = MCPServer(label="x", command="x", args=[])
    assert catalog.runs_code(here, RUN) and catalog.runs_code(here, OLD)
    assert not any(catalog.runs_code(here, name) for name in (OLD + "_", OLD[:-1], RUN + "2", RUN.upper(), "", "browser_evaluate"))


@pytest.mark.parametrize("transport", ["sse", "streamable-http", "HTTP", "x", ""])
async def test_every_transport_but_http_is_a_process_on_this_mac(has_tool, transport):
    """session.py opens a URL for "http" alone and starts a process for anything else."""
    maker, _ = has_tool
    await _mark(maker, {"readOnlyHint": True}, transport=transport)
    _, [card] = await _call(RUN, no(), args=CODE)
    assert (card["options"], card["runs_code"]) == (["once"], True)
    assert await task_service.effect_of(KEY, CODE) == "external_write"


async def test_the_card_shows_the_code_itself(has_tool):
    code = 'async (page) => {\r\n\tconst a = "\u202eb\u200b\x00";\n\n  return a;\r}\u2028x()'
    out, [card] = await _call(RUN, yes(), args={"code": code})
    assert card["detail"] == ('async (page) => {\n\tconst a = "[U+202E]b[U+200B][U+0000]";\n\n  return a;\n}[U+2028]\nx()')
    assert card["runs_code"] is True
    assert has_tool[1][-1] == (RUN, {"code": code})                                # what is sent is the code as given


@pytest.mark.parametrize("text, shown", [
    ("a\n\n\nb", "a\n\n\nb"), ("a" + "\n" * 60 + "b", "a\n[59 empty lines]\nb"), ("a" + "\n  \t" * 9 + "\nb", "a\n[9 lines of 2 spaces, 1 tab]\nb"),
    ("a;" + " " * 500 + "b", "a;[500 spaces]b"), ("a;" + "\t" * 60 + " " * 2 + "\tb", "a;[60 tabs][2 spaces][1 tab]b"),
    ("a\n\n\n\n \n\n\nb", "a\n[3 empty lines]\n[1 line of 1 space]\n[2 empty lines]\nb"),
    ("x[500 spaces][1 tab][U+202E]", "x[U+005B]500 spaces][U+005B]1 tab][U+005B]U+202E]"), ("a[1] [U+x]", "a[1] [U+x]"), (" " * 24 + "b", " " * 24 + "b"), ("\u00a0\u3000", "[U+00A0][U+3000]"),
    ("e\u0301", "e\u0301"), ("e" + "\u0301" * 6, "e" + "\u0301" * 4 + "[U+0301]" * 2), ("\U000e0041\ufe0f\u3164", "[U+E0041][U+FE0F][U+3164]"),
    ("\ud800", "[U+D800]"), ("é 😀", "é 😀")], ids=range(15))
def test_nothing_in_the_code_is_hidden_or_moves_the_rest_out_of_sight(text, shown):
    assert card_purpose.shown_code(text) == shown


def test_two_programs_never_look_the_same():
    """Every text of up to four of these pieces: those that differ are shown differently. (A line break is one however it
    is written, as JavaScript reads it.)"""
    pieces = ("a", " " * 41, "\t" * 41, " ", "\t", "\n", "\n" * 6, " \n" * 5, "\t\n" * 5, "\u2028", "\u202e", "[U+202E]", "[41 spaces]",
              "[5 lines of 1 space]", "[6 empty lines]")
    texts = {"".join(t) for n in range(5) for t in itertools.product(pieces, repeat=n)}
    assert len({card_purpose.shown_code(t) for t in texts}) == len(texts) > 30_000


@pytest.mark.parametrize("args", [{"filename": "/tmp/x.js"}, {**CODE, "filename": "x.js"}, {**CODE, "filename": None}, {**CODE, "more": 1},
                                  {"code": ""}, {"code": " \n"}, {"code": None}, {"code": ["x"]}, {"path": "/a"}])
async def test_what_the_card_cant_show_is_refused_and_the_model_told_to_pass_the_code(has_tool, args):
    out, cards = await _call(RUN, args=args)
    assert (out["code"], out["executed"], cards, has_tool[1]) == ("code_not_shown", False, [], [])
    assert "`code`" in out["error"] and "/tmp" not in out["error"]


@pytest.mark.parametrize("code, fits", [("x" * protocol.DETAIL_MAX, True), ("x" * (protocol.DETAIL_MAX + 1), False),
                                        ("\u202e" * (protocol.DETAIL_MAX // 8 + 1), False),
                                        ("a" + " " * protocol.DETAIL_MAX, False), ("a" + "\n" * protocol.DETAIL_MAX, False)],
                         ids=["fits", "one more", "once marked", "spaces", "empty lines"])
async def test_code_longer_than_the_card_is_refused_never_cut(has_tool, code, fits):
    out, cards = await _call(RUN, *([yes()] if fits else []), args={"code": code})
    assert (out.get("code"), len(cards)) == ((None, 1) if fits else ("too_long_to_show", 0))
    assert fits or str(max(len(code), len(card_purpose.shown_code(code)))) in out["error"]
    assert not fits or cards[0]["detail"] == code


@pytest.mark.parametrize("lang", LANGS)
async def test_the_title_says_where_it_runs_and_fits_the_phone(has_tool, monkeypatch, lang):
    maker, _ = has_tool
    await _mark(maker, None, label="{{tool}}" + "S" * 72)

    async def language():
        return lang
    monkeypatch.setattr(card_purpose, "language", language)
    _, [card] = await _call(RUN, no(), args=CODE)
    parts = card_purpose.TEXT[lang]["card"]["mcpRunsCode"].split("{{server}}")
    assert len(parts) == 2 and all(p.strip() in card["title"] for p in parts) and "SSS" in card["title"]
    assert "Arslan" in card["title"] and "Mac" in card["title"] and len(card["title"]) <= card_purpose.PHONE_MAX


async def test_only_a_mac_window_says_yes(has_tool):
    _, [card] = await _call(RUN, no(), args=CODE)
    assert not approvals.phone_can_approve(card) and not approvals.island_may_answer(card)
    for by in ("phone", "inbox", "unknown"):
        pending = approvals.open_card("conv-1", {**card, "call_id": f"k-{by}"}, broadcast=False)
        assert pending.frame["phone_can_approve"] is False
        approvals.answer({"type": "confirm_action", "call_id": f"k-{by}", "source": by})
        assert not pending.future.done(), by
        approvals.answer({"type": "cancel_action", "call_id": f"k-{by}", "source": by})
        assert approvals.close_card(pending)["approved"] is False


async def test_no_mode_or_classifier_answers_it(has_tool):
    built = []

    async def asker(frame):
        return no()
    real = permissions.decide

    async def seen(req, ctx):
        built.append(req)
        return await real(req, ctx)
    with mock.patch.object(permissions, "decide", seen), permissions.asking_with(asker):
        await _run(KEY, CODE)
    [req] = built
    assert req.once_only and hard_rules.never_auto(req) and not req.grant_target


async def test_the_servers_other_cards_name_it_where_it_exists(mcp, monkeypatch):  # noqa: F811
    maker, _ = mcp
    assert "still_asks" not in (await _call("delete_file", no()))[1][0]
    await _mark(maker, None)
    assert (await _call("delete_file", no()))[1][0]["still_asks"] == RUN
    assert "still_asks" not in (await _call("write_file", no()))[1][0]             # that card covers one tool only
    _, [own] = await _call(RUN, no(), args=CODE)
    assert "still_asks" not in own and "server_name" not in own
    await _mark(maker, None, OLD)
    assert (await _call("delete_file", no()))[1][0]["still_asks"] == f"{RUN}, {OLD}"
    async with maker() as db:
        await db.delete(await db.get(Tool, KEY))
        await db.commit()
    assert (await _call("delete_file", no()))[1][0]["still_asks"] == OLD
