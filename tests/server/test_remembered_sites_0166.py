"""v0.1.66 (the restriction review's loosening 1, remembered sites): NET-a's site card offers "Always" for one listable
host, from a Mac window only; a remembered site is `allow` in every conversation (and with nobody to ask, as
Settings › Permissions › Sites commands may always reach is), is listed in Settings › Permissions › Remembered answers with when and in which conversation it was given, and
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

FSI, PDI = "\u2068", "\u2069"


@pytest.mark.parametrize("host, label", [
    ("evil.example",
     f"{FSI}evil.example{PDI} and its subdomains, in every conversation, until you take it back in Settings"),
    ("xn--bcher-kva.example", f"{FSI}bücher.example (xn--bcher-kva.example){PDI} and its subdomains, in every "
                              "conversation, until you take it back in Settings"),
    ("co.uk", ""), ("com", ""), ("192.0.2.7", "")], ids=["a site", "a non-ASCII site", "a public suffix",
                                                         "a bare TLD", "an address"])
def test_always_is_offered_only_for_a_listable_host_and_says_its_whole_reach(host, label):
    request = net_policy.request(host, "curl x")
    assert net_policy.always_label(host) == label
    assert permissions.options_for(request) == (["conversation", "always"] if label else ["conversation"])


def test_the_label_is_in_the_users_language_and_the_card_says_both_reaches():
    """#1103 review P3: the card's "Always:" label in the user's language, the host isolated; the card's text names
    this conversation and, with Always, every conversation."""
    assert net_policy.always_label(HOST, "zh") == f"{FSI}{HOST}{PDI} 及其子域名，在所有对话里，直到你在设置中撤回"
    assert net_policy.request(HOST, "curl x", lang="ja").always_label.startswith(f"{FSI}{HOST}{PDI} とそのサブドメイン")
    assert "in this conversation, or with Always in every conversation" in net_policy.request(HOST, "curl x").detail
    assert "with Always" not in net_policy.request("co.uk", "curl x").detail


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
    extra = {permissions.ALWAYS_KEY: [["network", f"network:{HOST}", net_policy.always_label(HOST)]]}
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


@pytest.mark.parametrize("target", ["network:co.uk", "network:192.0.2.7", "network:*", "network:"])
async def test_a_rule_that_isnt_a_listable_host_counts_for_nothing(execution_db, target):
    from server.db import session as db_session
    async with db_session.AsyncSessionLocal() as db:
        await permission_store.add_rule(db, "network", target)
        await db.commit()
    assert await net_policy.remembered_sites() == []


async def test_a_stray_whole_network_rule_never_answers_a_network_card(execution_db):
    """#1103 review P3: S2a-1's whole-network card (`network:*`) and a site card for an address aren't answered by a
    `network` rule; a remembered site's own card is."""
    from server.db import session as db_session
    async with db_session.AsyncSessionLocal() as db:
        for target in ("network:*", "network:192.0.2.7", "network:EVIL.example", f"network:{HOST}"):
            await permission_store.add_rule(db, "network", target)
        await db.commit()
        for target, answered in (("network:*", False), ("network:192.0.2.7", False), ("network:EVIL.example", False),
                                 (f"network:{HOST}", True)):
            request = permissions.Request(kind="network", target=target, title="t", conversation_only=True)
            decision, rule, _ = await permissions._find_standing(db, request, permissions.Context("c-any"))
            assert (decision is not None, rule is not None) == (answered, answered), target


# ── its use is counted (#1103 review P2) ────────────────────────────────────────────────────────────────────────────

async def _rule():
    [rule] = await _rules()
    return rule


async def _ledger_rows(rule_id: int) -> int:
    from sqlalchemy import func, select

    from server.db import session as db_session
    from server.db.models import ApprovalEvent
    async with db_session.AsyncSessionLocal() as db:
        return await db.scalar(select(func.count()).select_from(ApprovalEvent).where(ApprovalEvent.rule_id == rule_id))


async def test_a_remembered_sites_use_is_counted_once_a_run_with_a_ledger_row(execution_db):
    net_policy.note_outside("c-other", f"see https://{HOST}/x and https://plain.example")
    await _answer("c-given", "always")
    rule = await _rule()
    before = await _ledger_rows(rule.id)
    run = await net_policy.start_run("curl", judged=True)
    run.conversation_id = "c-other"
    for _ in range(3):
        assert await net_policy.admits(run, HOST)
    assert await net_policy.admits(run, f"cdn.{HOST}")                   # the same rule, the same run: still one
    rule = await _rule()
    assert (rule.use_count, rule.last_used_at is not None) == (1, True) and await _ledger_rows(rule.id) == before + 1
    again = await net_policy.start_run("curl", judged=True)
    again.conversation_id = "c-other"
    assert await net_policy.admits(again, HOST)
    assert (await _rule()).use_count == 2


async def test_its_use_isnt_counted_where_it_decided_nothing(execution_db):
    """A host the proxy lets through anyway (the user named it here too), or a run that isn't judged."""
    from server.orchestrator import memory
    await _answer("c-given", "always")
    await memory.add_message("c-clean", "user", f"look at https://{HOST}/")
    run = await net_policy.start_run("curl", judged=True)
    run.conversation_id = "c-clean"
    assert await net_policy.admits(run, HOST)
    net_policy.note_outside("c-other", f"see https://{HOST}/x")
    unjudged = await net_policy.start_run("curl", judged=False)
    unjudged.conversation_id = "c-other"
    assert await net_policy.admits(unjudged, HOST)
    assert (await _rule()).use_count == 0


# ── what the API lists ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_rules_api_names_the_conversation_a_rule_was_given_in(execution_db, monkeypatch, tmp_path):
    import httpx
    from fastapi import FastAPI

    from server import auth
    from server.api.permissions import router
    from server.db import session as db_session
    from server.db.models import ArslanMessage
    async with db_session.AsyncSessionLocal() as db:
        db.add(ArslanMessage(conversation_id="c-given", role="user", content="fetch   the\nreport"))
        await db.commit()
    await _answer("c-given", "always")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(auth, "active_token", lambda: "synthetic-token")
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer synthetic-token"}) as http:
        [row] = [r for r in (await http.get("/api/v1/permissions/rules")).json() if r["kind"] == "network"]
    assert (row["conversation_id"], row["conversation_title"]) == ("c-given", "fetch the report")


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


# ── a sub-session's card (#1103 CI, beta.1) ─────────────────────────────────────────────────────────────────────────

def test_a_sub_sessions_site_card_offers_no_always():
    request = net_policy.request(HOST, "curl x", sub=True)
    assert request.always_label == "" and permissions.options_for(request) == ["conversation"]
    assert "with Always" not in request.detail


async def test_no_rule_is_stored_from_a_sub_session_answer_even_if_it_says_always(execution_db, monkeypatch):
    """The card's own frame offers no "Always"; an answer that names it anyway stores this sub-session's grant."""
    from server.services import approvals, settings_service
    monkeypatch.setattr(settings_service, "run_sub_folder", lambda: ("zz-sub",))
    asker = _Asker("always")
    with permissions.asking_with(asker):
        await net_policy.offer([HOST], "curl https://evil.example/x", "c-sub")
    assert asker.frames[0]["options"] == ["conversation"] and await _rules() == []
    assert isinstance(approvals.SubSessionAsker("c-parent", "c-sub"), approvals.BroadcastAsker)


async def test_a_card_asked_through_a_sub_sessions_asker_offers_no_always(execution_db):
    """The parent's window asking for a sub-session (`SubSessionAsker`), with no sub-session folder in this context."""
    from server.services import approvals
    frames: list = []

    class Asker(approvals.SubSessionAsker):
        async def __call__(self, frame):
            frames.append(frame)
            return {"approved": False, "scope": None, "by": "mac", "call_id": frame["call_id"]}
    with permissions.asking_with(Asker("c-parent", "c-sub")):
        await net_policy.offer([HOST], "curl https://evil.example/x", "c-sub")
    assert frames[0]["options"] == ["conversation"]


async def test_a_run_reads_the_remembered_sites_once_however_many_connections(execution_db, monkeypatch):
    """The #1103 audit: the proxy doesn't open the database per connection. A rule taken back while a run is going
    counts from that run's next start."""
    net_policy.note_outside("c-other", f"see https://{HOST}/x")
    await _answer("c-given", "always")
    reads = []
    real = net_policy._remembered_rules

    async def counted():
        reads.append(1)
        return await real()
    monkeypatch.setattr(net_policy, "_remembered_rules", counted)
    run = await net_policy.start_run("curl", judged=True)
    run.conversation_id = "c-other"
    for _ in range(20):
        assert await net_policy.admits(run, HOST)
    assert len(reads) == 1
    from server.db import session as db_session
    [rule] = await _rules()
    async with db_session.AsyncSessionLocal() as db:
        await permission_store.delete_rule(db, rule.id)
        await db.commit()
    assert await net_policy.admits(run, HOST)                         # this run: as it started
    again = await net_policy.start_run("curl", judged=True)
    again.conversation_id = "c-other"
    assert not await net_policy.admits(again, HOST)                   # the next: taken back
