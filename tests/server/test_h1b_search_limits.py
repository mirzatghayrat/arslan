"""H1-b (docs/plans/2026-11-11-harness-plan.md §5 H1 step 3): two limits Arslan set on itself, each behind its own switch.

(a) web_search's description told the model "at most 1–2 broad searches ... answer as soon as you can";
(b) after a page read, the status block said "use at most six relevant comparison rows".

Both settings (`lift_search_cap`, `lift_six_row_cap`) default ON = the limit is gone. OFF = the old words, byte for
byte. DELETE-BY: v0.1.65, with the switches, once the bench shows no regression.
"""

from dataclasses import fields

import pytest

from server.orchestrator import arslan, tool_gates, tool_loop
from server.registry import tool, tool_defs
from server.registry.tool import Offer
from server.services import settings_service
from tests.server import test_trajectory_golden as golden
from tests.server.test_agent_status_requests import NativeRecorder, _research_turn, _status_of

# The words as they were before H1-b, copied here on purpose: the OFF switch must reproduce them exactly.
OLD_WEB_SEARCH = (
    "Search the web for fresh/factual info; returns titles, urls and short snippets, not "
    "full data: use it to locate the best source, not to collect facts one query at a time. "
    "Do at most 1–2 broad searches, then web_extract the most authoritative page; don't run "
    "several similar searches or chase each data point with its own search, and answer as "
    "soon as you can. If it returns code search_blocked, nothing was searched: tell the user "
    "the search was blocked (not that the web has nothing) and that a fallback search "
    "service can be set in Settings, and never answer from memory as if you had searched."
)
OLD_SIX_ROWS = (
    "Unless comprehensive coverage is requested, use at most six relevant comparison "
    "rows and short source quotations, with a concise conclusion and explicit unknowns. "
)


def _offer(**values) -> Offer:
    return Offer(**{**{f.name: False for f in fields(Offer)}, "skills": "", **values})


def _web_search(offer: Offer) -> str:
    return next(
        t["description"] for t in tool.listed(tool_defs.TOOLS, offer) if t["key"] == "web_search"
    )


# -- (a) web_search's description ------------------------------------------------------------------------------------


def test_search_cap_off_gives_the_old_description_byte_for_byte():
    assert _web_search(_offer(search_cap_lifted=False)) == OLD_WEB_SEARCH


def test_search_cap_lifted_leaves_the_cap_out_of_what_the_model_gets():
    words = _web_search(_offer(search_cap_lifted=True))
    for gone in ("at most 1–2", "broad searches", "answer as soon as you can", "similar searches"):
        assert gone not in words
    # the rest is untouched: what a search is for, and what a blocked search means
    assert (
        words.startswith("Search the web for fresh/factual info;")
        and "not to collect facts one query at a time. " in words
    )
    assert "search_blocked" in words and "never answer from memory" in words


async def test_the_description_a_turn_is_offered_follows_the_switch_and_defaults_to_lifted(
    execution_db,
):
    shown = {t["key"]: t["description"] for t in await arslan._arslan_tools()}
    assert "at most 1–2" not in shown["web_search"]
    async with execution_db() as db:
        await settings_service._set_raw(db, "lift_search_cap", "false")
        await db.commit()
    shown = {t["key"]: t["description"] for t in await arslan._arslan_tools()}
    assert shown["web_search"] == OLD_WEB_SEARCH


# -- (b) the six-row note ----------------------------------------------------------------------------------------------


async def _statuses(monkeypatch):
    adapter = NativeRecorder(_research_turn())
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    golden._pin_workspace(monkeypatch)

    async def own():
        return True

    monkeypatch.setattr(tool_gates, "_writing_in_own_folder", own)
    from server.registry import executors

    for key, executor in {
        "web_search": golden._Search,
        "web_extract": golden._Extract,
        "write_file": golden._Write,
    }.items():
        monkeypatch.setitem(executors.EXECUTORS, key, executor())

    async def resolve():
        return [*(await golden._resolve()), {"key": "update_plan", "description": "plan"}]

    await tool_loop.run_native(
        system="SYS",
        user_content="research then save",
        history=[],
        emit=lambda e: None,
        on_chunk=lambda c: None,
        resolve_tools=resolve,
    )
    return [_status_of(c["messages"][-1]) for c in adapter.calls[1:]]


async def test_six_row_cap_lifted_by_default_drops_the_clause_and_keeps_the_rest_of_the_note(
    execution_db, monkeypatch
):
    second, _third = await _statuses(monkeypatch)
    assert "Research scope: deliver the smallest useful report" in second
    assert "at most six" not in second and "comparison rows" not in second
    assert (
        "differences. Use short source quotations, with a concise conclusion and explicit unknowns. Do not add"
        in second
    )
    assert "Do not add an exhaustive 'not mentioned' list" in second


async def test_six_row_cap_off_keeps_the_old_clause_byte_for_byte(execution_db, monkeypatch):
    async with execution_db() as db:
        await settings_service._set_raw(db, "lift_six_row_cap", "false")
        await db.commit()
    second, _third = await _statuses(monkeypatch)
    assert OLD_SIX_ROWS in second


# -- the switches themselves ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key,reader",
    [
        ("lift_search_cap", settings_service.lift_search_cap),
        ("lift_six_row_cap", settings_service.lift_six_row_cap),
    ],
)
async def test_each_switch_defaults_on_and_only_an_explicit_false_turns_it_off(
    key, reader, monkeypatch
):
    stored: dict = {}

    async def raw(_db, name):
        return stored.get(name)

    monkeypatch.setattr(settings_service, "_get_raw", raw)
    assert key in settings_service._PLAIN_KEYS
    assert await reader(object()) is True  # nothing stored: the limit is gone
    for value, expected in (("false", False), ("False", False), ("true", True), ("", True)):
        stored[key] = value
        assert await reader(object()) is expected, value


async def test_the_two_switches_are_independent(client):
    r = await client.put("/api/v1/settings", json={"lift_search_cap": "false"})
    assert r.status_code == 200, r.text
    got = (await client.get("/api/v1/settings")).json()
    assert got["lift_search_cap"] == "false" and got["lift_six_row_cap"] != "false"
