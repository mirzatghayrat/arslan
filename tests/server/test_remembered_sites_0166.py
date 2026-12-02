"""v0.1.66 (the restriction review's loosening 1, remembered sites): NET-a's site card offers "Always" for one listable
host, from a Mac window only; a remembered site is `allow` in every conversation (and with nobody to ask, as
Settings › Sites is), is listed in Settings › Remembered answers with when and in which conversation it was given, and
taken back there it is judged as before. Design: docs/plans/0166/remembered-approvals.md."""
from __future__ import annotations

import sqlite3

import pytest

from server.db.migrations.versions import _0106_rule_conversation as m0106
from server.services import approvals, net_policy, permission_store, permissions

HOST = "evil.example"


@pytest.fixture(autouse=True)
def _fresh():
    net_policy._reset_for_tests()
    approvals._reset_for_tests()
    yield
    net_policy._reset_for_tests()
    approvals._reset_for_tests()


class _Asker:
    def __init__(self, scope: str, by: str = "mac"):
        self.scope, self.by, self.frames = scope, by, []

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": True, "scope": self.scope, "by": self.by, "call_id": frame["call_id"]}


async def _answer(conversation: str, scope: str, by: str = "mac") -> dict:
    asker = _Asker(scope, by)
    with permissions.asking_with(asker):
        await permissions.decide(net_policy.request(HOST, "curl https://evil.example/x"),
                                 permissions.Context(conversation))
    return asker.frames[0]


async def _rules() -> list:
    from server.db import session as db_session
    async with db_session.AsyncSessionLocal() as db:
        return await permission_store.list_rules(db, "network")


# ── the card ────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("host, label", [
    ("evil.example", "Always allow evil.example, in every conversation, until you take it back in Settings"),
    ("xn--bcher-kva.example",
     "Always allow bücher.example (xn--bcher-kva.example), in every conversation, until you take it back in Settings"),
    ("co.uk", ""), ("com", ""), ("192.0.2.7", "")], ids=["a site", "a non-ASCII site", "a public suffix",
                                                         "a bare TLD", "an address"])
def test_always_is_offered_only_for_a_listable_host_and_says_its_whole_reach(host, label):
    request = net_policy.request(host, "curl x")
    assert net_policy.always_label(host) == label
    assert permissions.options_for(request) == (["conversation", "always"] if label else ["conversation"])


def test_the_whole_network_card_never_offers_always():
    request = permissions.Request(kind="network", target="network:*", title="t", detail="d", conversation_only=True)
    assert permissions.options_for(request) == ["conversation"]


# ── what an answer stores, and where ────────────────────────────────────────────────────────────────────────────────

async def test_always_from_a_mac_window_is_a_rule_with_its_conversation(execution_db):
    frame = await _answer("c-given", "always")
    assert frame["options"] == ["conversation", "always"]
    [rule] = await _rules()
    assert (rule.target, rule.conversation_id) == (f"network:{HOST}", "c-given")


@pytest.mark.parametrize("by", ["island", "phone", "inbox"])
async def test_only_a_mac_window_gives_always(execution_db, by):
    """The island and the phone give a card's first choice; the Inbox (a window over every conversation) doesn't give
    a kind that covers every conversation either: each stores this conversation's grant, never a rule."""
    await _answer("c-elsewhere", "always", by=by)
    assert await _rules() == []


def test_the_inboxs_always_allow_refuses_a_remembered_site():
    extra = {permissions.ALWAYS_KEY: [["network", f"network:{HOST}", "Always allow evil.example"]]}
    assert permissions.always_from(extra) == []


# ── what a remembered site does ─────────────────────────────────────────────────────────────────────────────────────

async def test_a_remembered_site_is_allowed_in_every_conversation_and_with_nobody_to_ask(execution_db):
    net_policy.note_outside("c-other", f"see https://{HOST}/x")
    assert await net_policy.judge(HOST, "c-other") == "outside_only"
    await _answer("c-given", "always")
    assert await net_policy.judge(HOST, "c-other") == "allow"
    assert await net_policy.judge(f"cdn.{HOST}", "c-other") == "allow"           # its subdomains, as the Sites list
    assert permissions.current_asker() is None                                    # nobody to ask here, and it counts


async def test_taken_back_it_is_judged_as_before(execution_db):
    from server.db import session as db_session
    net_policy.note_outside("c-other", f"see https://{HOST}/x")
    await _answer("c-given", "always")
    [rule] = await _rules()
    async with db_session.AsyncSessionLocal() as db:
        await permission_store.delete_rule(db, rule.id)
        await db.commit()
    assert await net_policy.judge(HOST, "c-other") == "outside_only"


async def test_a_rule_that_isnt_a_listable_host_counts_for_nothing(execution_db):
    from server.db import session as db_session
    async with db_session.AsyncSessionLocal() as db:
        await permission_store.add_rule(db, "network", "network:co.uk")
        await db.commit()
    assert await net_policy.remembered_sites() == []


# ── the migration ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_0106_adds_the_conversation_column_once(tmp_path):
    path = tmp_path / "db.sqlite"
    with sqlite3.connect(path) as raw:
        raw.execute("CREATE TABLE permission_rules (id INTEGER PRIMARY KEY, kind TEXT, target TEXT)")
    import sqlalchemy as sa
    engine = sa.create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        m0106.upgrade_sync(connection)
        m0106.upgrade_sync(connection)                     # idempotent
        cols = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(permission_rules)")}
    assert "conversation_id" in cols


def test_0106_leaves_a_database_without_the_table_alone(tmp_path):
    import sqlalchemy as sa
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'empty.sqlite'}")
    with engine.begin() as connection:
        m0106.upgrade_sync(connection)
