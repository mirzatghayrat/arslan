"""Shared fixtures for server tests."""
from __future__ import annotations

import asyncio
import contextlib
import gc
import importlib
import os
import time
import types

# Belt to the root-conftest guard: disable secret auto-generation BEFORE the server.*
# imports below build the frozen settings singleton (see tests/conftest.py for why).
os.environ["ARSLAN_SECRET_KEY_FILE"] = ""
from typing import TYPE_CHECKING, Awaitable, Callable

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from server.db import session as db_session
from server.db.models import Base
from server.db.session import get_session
from server.registry.seeder import seed_registry_with
from server.services.memory_activation import activate_sync
from tests import real_data_dir_guard
from tests.server.portal_teardown import shared_portal

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

#: The limit on something the user waits for: a Stop, an answer, a quit, a switch-off. It guards "late" as well as "never", so
#: it stays below the product's own delays (5 s of `busy_timeout`, 7 s of `CANCEL_RECORD_WAIT_S`): one that got in the way
#: passes under a longer one. A wait for "it has begun" guards "never" alone and can be as long as a busy machine needs.
SOON_S = 4.0


async def begun(what: Callable[[], object], name: str) -> None:
    """Before a Stop: until what it stops has begun. A fixed sleep only guesses that, and on a busy machine the Stop then
    comes before there is anything to stop."""
    until = time.monotonic() + 30
    while not what():
        assert time.monotonic() < until, f"{name} never began"
        await asyncio.sleep(0.01)


def undoable(app, run_id: int) -> None:
    """Before an undo: until the turn's task is recorded as ended. The frame that ends the reply comes before that, and until
    then an undo is refused (`running`). A refusal that stays is the undo's to report."""
    until = time.monotonic() + 30
    while not app.get(f"/api/v1/runs/{run_id}/checkpoint").json().get("conversation") and time.monotonic() < until:
        time.sleep(0.01)


@contextlib.contextmanager
def computing(clock=time.thread_time):
    """`with computing() as took: …`, then `took.seconds`: the processor time of that stretch, without Python's garbage
    collector. A full collection reads every object the process holds, and a CI worker that has run thousands of tests holds
    millions: with ten million kept, one collection in a stretch of 0.1 s took a second on a fast Mac."""
    took, was_on = types.SimpleNamespace(seconds=None), gc.isenabled()
    gc.disable()
    began = clock()
    try:
        yield took
    finally:
        took.seconds = clock() - began
        if was_on:
            gc.enable()


def _paths(settings) -> tuple:
    return settings.data_dir, settings.db_path, settings.spawns_dir


def _heal_config_drift() -> bool:
    """Reload ``server.config`` iff its high-blast-radius fields have drifted
    from the ambient environment. Returns True when a reload happened.

    Exposed as a function (not inlined in the fixture) so a regression test can
    exercise the healing logic directly — cross-test ordering cannot be asserted
    reliably under pytest-randomly.
    """
    import server.config as _cfg

    drifted = (
        (_cfg.settings.secret_key or "") != (os.environ.get("ARSLAN_SECRET_KEY", "") or "")
        # S4.2-d M8: api_token drift was the root cause of the flaky
        # test_brain_open_when_token_unset — test_usage_api's fixture reloads
        # config with ARSLAN_API_TOKEN set and monkeypatch restores only the
        # env, not the module, so the token leaked into every later test.
        or (_cfg.settings.api_token or "") != (os.environ.get("ARSLAN_API_TOKEN", "") or "")
        # 2026-10-03: a stale data_dir/spawns_dir is how a later test's dispatch
        # mkdir'd spawns/S/.evolution inside the platform data dir. Compared against
        # what config itself would build from the env now, so there is one derivation.
        or _paths(_cfg.settings) != _paths(_cfg.load_settings())
    )
    if drifted:
        importlib.reload(_cfg)
    return drifted


# Deterministic so ciphertext is byte-stable within a run and across runs — a random
# per-test salt would make any assertion about a stored token unreproducible.
_TEST_CRYPTO_SALT = bytes(range(16))


def boot_schema(connection) -> None:
    """The schema as every launch leaves it (storage_boot.initialize, without the crypto steps):
    the upgrade-backup check on the empty file, the tables, the migrations, then memory v2
    activation. Activating without the migrations leaves views over tables that do not exist yet,
    and the next real boot fails on them (C2a). Checking for an upgrade backup only after create_all
    (inside apply_pending) sees a "pending upgrade" and zips every fresh test database."""
    from server.db.migrations import runner
    runner.prepare_upgrade_backup(connection)
    Base.metadata.create_all(connection)
    runner.apply_pending(connection)
    activate_sync(connection)


def _legacy_schema(connection) -> None:
    """An install from before migration 0104 whose memory was never activated: the v1 tables (from the test copy in
    tests/server/v1_memory_tables.py, since the models no longer define them) and every migration up to 0103.
    Only for files marked `memory_v1` (registered in pyproject.toml with its removal condition;
    tests/server/test_memory_v1_marker_scope.py pins the list). No launch has left a database like this since
    v0.1.40, and from v0.1.66 none can: 0104 activates it and drops v1."""
    from server.db.migrations import runner
    from tests.server.v1_memory_tables import create_v1
    every = list(runner.MIGRATIONS)
    runner.MIGRATIONS[:] = [m for m in every if m[0] < "0104"]
    try:
        runner.prepare_upgrade_backup(connection)
        Base.metadata.create_all(connection)
        create_v1(connection)
        runner.apply_pending(connection)
    finally:
        runner.MIGRATIONS[:] = every


def _schema_for(request) -> Callable:
    return _legacy_schema if request.node.get_closest_marker("memory_v1") else boot_schema


@pytest.fixture(autouse=True)
def _testclient_models_loopback(monkeypatch):
    """In-process clients model a local dev connection unless a test specifies a peer.

    Starlette defaults to the synthetic hostname 'testclient', not an IP address.
    Production correctly fails closed for unknown peers; set an actual loopback
    address here instead of adding a test-only bypass to the production policy.
    """
    from starlette.testclient import TestClient
    original = TestClient.__init__

    def initialize(self, *args, **kwargs):
        kwargs.setdefault("client", ("127.0.0.1", 50000))
        original(self, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", initialize)


@pytest.fixture
async def execution_db(monkeypatch, tmp_path, request):
    """Isolated database for execution-lifecycle tests; never touch local app data."""
    # Real file + pooled connections: cancelling an active query can invalidate
    # one connection. A :memory: database would disappear with it, unlike production.
    engine = db_session.build_engine(f"sqlite+aiosqlite:///{tmp_path / 'execution.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(_schema_for(request))
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", maker)
    yield maker
    await engine.dispose()


@pytest.fixture
def offline_stable_contract(monkeypatch, tmp_path_factory):
    """Offline stable-runner tests exercise runner behaviour, not the historical freeze.

    `evals/companion/stable-0140-acceptance.json` pins the hashes its paid runs were
    authorized against, and it is never rewritten. A later, documented checker
    revision (87f07e50: CSV logical-record locators, checker_revision 2) changed two
    pinned files, so every offline runner test hit `stable_input_freeze_changed`
    before reaching the behaviour it tests. This points `budget.CONTRACT` at a
    per-test copy whose `frozen_files` digests are taken from the current tree.
    The historical contract, ledgers and evidence are untouched, and refusal after
    a mutation still holds: a test that changes an input AFTER this copy is made
    still gets `stable_input_freeze_changed` (see tests/test_stable_budget.py).
    """
    import hashlib
    import json

    from evals.companion import stable_budget as budget

    value = json.loads(budget.CONTRACT.read_bytes())
    value["frozen_files"] = {
        relative: hashlib.sha256((budget.ROOT / relative).read_bytes()).hexdigest()
        for relative in value["frozen_files"]
    }
    path = tmp_path_factory.mktemp("offline-stable-contract") / "stable-0140-acceptance.json"
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    monkeypatch.setattr(budget, "CONTRACT", path)
    return path


# The aiosqlite teardown guard is installed at import time rather than in a
# fixture: the race it addresses happens BETWEEN tests, when no fixture is
# active. It counts what it catches; see the terminal summary hook below.
from tests.server import aiosqlite_guard, command_ends  # noqa: E402

aiosqlite_guard.install()
command_ends.install()


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Say it out loud if a guard fired. A suppressed error nobody hears
    about is the thing this project calls a lie."""
    from tests.server import portal_teardown

    for title, line in (("aiosqlite", aiosqlite_guard.report()),
                        ("portal teardown", portal_teardown.report())):
        if line:
            terminalreporter.write_sep("-", title)
            terminalreporter.write_line(line)


@pytest.fixture(autouse=True)
def _install_crypto_salt():
    """Install the PBKDF2 salt every test derives keys from.

    ``server.crypto`` no longer reads the filesystem for its salt and refuses to
    invent one (:class:`~server.crypto.CryptoNotInitializedError`) — boot installs it
    from the database via ``server.services.crypto_boot``. Tests almost never boot,
    and the coupling is INDIRECT: measured on the first run of this change, 17 suites
    and 78 outcomes broke, most of them through settings_service /
    provider_config_service / mcp_service rather than through any visible crypto call.

    So it is installed here, once, for everything. Function-scoped and not
    session-scoped on purpose: a test that reloads ``server.crypto`` resets the module
    state to None, and the next test must not inherit that.

    A suite that is specifically ABOUT the un-installed state reloads the module
    itself (see test_crypto_salt_from_db.py), which clears what this installed.
    """
    from server import crypto

    crypto.adopt_salt(_TEST_CRYPTO_SALT, source="test-fixture")
    yield


def _restore_config(monkeypatch, real_data_dir=real_data_dir_guard.REAL_DATA_DIR) -> list[str]:
    """Put the env back, heal config drift, and describe what the test had left
    unsafe: pinned env keys it changed outside monkeypatch, and config paths inside
    ``real_data_dir``. A function so a test can drive it directly."""
    monkeypatch.undo()
    problems = [f"os.environ[{key!r}] changed and not restored"
                for key in real_data_dir_guard.restore_pin()]
    import server.config as _cfg

    problems += [f"server.config path {path}" for path in _paths(_cfg.settings)
                 if real_data_dir_guard.inside(path, real_data_dir)]
    _heal_config_drift()
    return problems


@pytest.fixture(autouse=True)
def _restore_config_after_test(monkeypatch):
    """Guard against cross-test ``server.config`` pollution.

    Several tests reload ``server.config`` with a mutated environment (e.g. an *unset*
    ``ARSLAN_SECRET_KEY`` for the middleware-security suite, or a SET
    ``ARSLAN_API_TOKEN`` for the usage-API suite) and never reload it back.

    The env is restored HERE (``monkeypatch.undo()``) before the drift check, not left
    to monkeypatch's own teardown: which of the two finalizes first depends on which
    fixture happens to instantiate ``monkeypatch`` first, and test_data_dir's own
    restore got exactly that wrong (2026-10-03). Every fixture set up after this one has
    finalized by now, so undoing early takes nothing from them. If the live config has
    drifted from the env on any guarded field, it is reloaded back to the ambient
    baseline — a cheap no-op when there is no drift (most tests).

    A test that removes the suite's pinned data dir from ``os.environ``, or leaves
    config pointing into the user's real data dir, is also FAILED after the repair:
    the next test to write under ``config.data_dir()`` or ``settings.spawns_dir`` would
    write into the user's data (tests/real_data_dir_guard.py).
    """
    yield
    problems = _restore_config(monkeypatch)
    if problems:
        pytest.fail(
            "this test left the real Arslan data dir reachable (repaired now): "
            + "; ".join(problems)
            + ". Restore the env BEFORE reloading config; a test that calls code which "
            "edits os.environ itself must restore it in its own fixture.",
            pytrace=False,
        )


def _patch_session_global(monkeypatch, maker):
    """Point `db_session.AsyncSessionLocal` at `maker`, through the test's monkeypatch.

    Not by hand: many tests patch it again with the same maker. A hand-made undo ran in
    `client`'s teardown, BEFORE monkeypatch's own undo (which `_restore_config_after_test`
    runs last), so monkeypatch then "restored" the client's disposed engine and every later
    test inherited it (the AsyncSessionLocal guard in tests/conftest.py caught 13 files,
    2026-10-06). One monkeypatch unwinds the stacked patches in order.
    """
    from server.db import session as db_session

    monkeypatch.setattr(db_session, "AsyncSessionLocal", maker)


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch, request):
    """Async HTTP client with an isolated temp-file SQLite DB."""
    import os

    # Put back afterwards: it is one of the suite's pinned data-dir keys
    # (tests/real_data_dir_guard.py), and set here outside monkeypatch.
    previous_spawns_dir = os.environ.get("ARSLAN_SPAWNS_DIR")
    os.environ["ARSLAN_SPAWNS_DIR"] = str(tmp_path / "spawns")
    import server.config as _config
    import importlib as _il

    _il.reload(_config)

    from server.main import create_app

    # Built as production builds it (WAL, busy_timeout, foreign keys, the cancel rollback).
    engine = db_session.build_engine(f"sqlite+aiosqlite:///{tmp_path/'app.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(_schema_for(request))
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with maker() as s:
        await seed_registry_with(s)

    async def _override_get_session():
        async with maker() as s:
            yield s

    app = create_app()
    app.dependency_overrides[get_session] = _override_get_session
    # 🔴 The module global TOO, not just the dependency. Overriding only
    # `get_session` isolates endpoints that inject a session and leaves any
    # endpoint that opens `db_session.AsyncSessionLocal()` itself pointed at the
    # REAL database — which on this machine is the user's live packaged app
    # (~/Library/Application Support/Arslan/arslan.db). A new test walked
    # straight into it and came back holding the user's own conversations; the
    # same path would have let a DELETE test purge real rows if an id had
    # happened to collide. Files that need it already patch this themselves; the
    # shared fixture should not be the one that forgets.
    _patch_session_global(monkeypatch, maker)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        ac.db_maker = maker  # type: ignore[attr-defined]  # direct DB access for fixtures
        yield ac
    await engine.dispose()
    if previous_spawns_dir is None:
        os.environ.pop("ARSLAN_SPAWNS_DIR", None)
    else:
        os.environ["ARSLAN_SPAWNS_DIR"] = previous_spawns_dir


# ---------------------------------------------------------------------------
# Shared mock LLM adapter — replaces the per-file `_A` stubs that drifted out
# of sync when the native tool-calling migration moved the answer path from
# chat_stream() to chat(). Implements BOTH methods with the real adapter's full
# signature (history/tools/temperature) so run_native's `a.chat(..., tools=)`
# never AttributeErrors and never falls through to a real (401) LLM call.
# ---------------------------------------------------------------------------
class MockAdapter:
    """Stub LLMAdapter. Configure per test:
      - chat_content: str returned by chat() as LLMResponse.content
      - stream_chunks: list[str] yielded by chat_stream()
      - tool_calls: list[dict] returned by chat() as LLMResponse.tool_calls
      - raise_on_call: Exception raised by BOTH methods (error-path tests)
    Records calls in .chat_calls / .chat_stream_calls for assertions."""

    def __init__(self, *, chat_content="all done", stream_chunks=("ok",),
                 tool_calls=None, raise_on_call=None):
        self.chat_content = chat_content
        self.stream_chunks = list(stream_chunks)
        self.tool_calls = list(tool_calls or [])
        self.raise_on_call = raise_on_call
        self.chat_calls: list[dict] = []
        self.chat_stream_calls: list[dict] = []

    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        self.chat_calls.append({"system": system, "user": user, "history": history,
                                "tools": tools, "temperature": temperature})
        if self.raise_on_call is not None:
            raise self.raise_on_call
        from arslan.models import LLMResponse
        return LLMResponse(content=self.chat_content, tool_calls=self.tool_calls, usage={})

    async def chat_stream(self, system, user, history=None, tools=None, temperature=0.7):
        self.chat_stream_calls.append({"system": system, "user": user, "history": history,
                                       "tools": tools, "temperature": temperature})
        if self.raise_on_call is not None:
            raise self.raise_on_call
        for chunk in self.stream_chunks:
            yield chunk


@pytest.fixture
def fake_capability_prepare(monkeypatch):
    """v0.1.64 CAP4a-2: an MCP install card is prepared first (the license at the source, Arslan's runtime, the
    lock), which reaches the network, and CAP9 asks OSV.dev about that lock. For tests that drive the card for
    another reason: a prepared lock, and OSV not checked (the safe answer), with no network. The real prepare is tested in
    test_cap4a2_lock_before_card.py, the real OSV check in test_cap9_osv_check.py."""
    from server.services import capability_install, osv_check

    async def prepare(c, **kwargs):
        return {"runtime": c.get("runtime"), "license": ("MIT", "LICENSE"), "staging": None,
                "lock": {"file": "requirements.lock", "sha256": "0" * 64,
                         "packages": [{"name": "excel-mcp-server", "version": "1.1.2"}]}}
    monkeypatch.setattr(capability_install, "prepare", prepare)
    monkeypatch.setattr(osv_check, "check", _not_checked)


async def _not_checked(candidate, prepared):
    """CAP9's answer when OSV.dev could not be asked (see fake_capability_prepare): never "nothing known"."""
    return {"state": "not_checked", "why": "osv_did_not_answer"}


@pytest_asyncio.fixture
def mock_adapter():
    """Factory: `mock_adapter(stream_chunks=[...], raise_on_call=...)`."""
    return MockAdapter


# ---------------------------------------------------------------------------
# Single-loop WS/TestClient harness — the root fix for the cross-loop aiosqlite
# flake (`database is locked` / `Event loop is closed` / portal-teardown hang).
# See docs/tech-debt/single-loop-sqlite-flake.md. Every TestClient-backed test
# seeds its DB and serves every websocket_connect on ONE portal loop, over a
# NullPool engine, so no pooled connection is ever reused across event loops.
# ---------------------------------------------------------------------------
@pytest.fixture
def portal():
    """One blocking portal per test: its single event loop drives BOTH the DB
    seed and every TestClient/websocket_connect built via ``build_ws_client``,
    so no pooled aiosqlite connection is reused across loops (the flake root).

    Teardown lives in ``tests.server.portal_teardown.shared_portal`` so it can
    be tested as behaviour. The order there is load-bearing: drain the test's
    stragglers (cancel, then WAIT — bounded), dispose every engine ON the
    portal loop, ``stop(cancel_remaining=True)``, join the thread with a bound.
    "Dispose before stop" alone was believed to have fixed the >120s teardown
    hang (docs/tech-debt/single-loop-sqlite-flake.md) and CI proved it had
    not: the hang was anyio's own unbounded ``thread.join()`` AFTER that
    finally had run. The bound turns it into seconds and a named report.
    """
    with shared_portal() as p:
        yield p


def build_ws_client(
    portal,
    tmp_path,
    monkeypatch,
    seed: Callable[[async_sessionmaker], Awaitable[None]] | None = None,
    *,
    db_name: str = "app.db",
    env: dict[str, str] | None = None,
    memory_v1: bool = False,
) -> "TestClient":
    """Build a TestClient whose app, DB seed, and every websocket_connect run on
    ONE loop (``portal``). NullPool engine + seed-on-portal-loop is the root fix.

    ``seed(maker)`` is an async callback receiving the sessionmaker; each WS test
    file supplies its own (different Spawn configs). It runs via ``portal.call``
    so it executes on the same loop the TestClient will serve on. The schema (as a launch
    leaves it, or memory v1 with ``memory_v1=True``) is built here, before ``seed`` is invoked.

    Env order mirrors the hand-rolled fixtures: set env -> reload config ->
    monkeypatch AsyncSessionLocal -> create_app, so config-dependent app wiring
    reads the intended settings.
    """
    from fastapi.testclient import TestClient
    from sqlalchemy.pool import NullPool

    from server.db import session as db_session

    for _k, _v in (env or {}).items():
        monkeypatch.setenv(_k, _v)
    monkeypatch.setenv("ARSLAN_SPAWNS_DIR", str(tmp_path / "spawns"))
    import server.config as _config

    importlib.reload(_config)

    # WAL as in production: a socket test's teardown cancels a turn mid-SELECT, and under the
    # rollback journal that cursor's read lock made the cancel record's COMMIT wait out the 5 s
    # busy_timeout, past the portal's 3 s grace ("task(s) still alive 3.0s after cancel").
    engine = db_session.build_engine(f"sqlite+aiosqlite:///{tmp_path/db_name}",
                                     poolclass=NullPool)
    portal._test_engines.append(engine)  # disposed at portal-fixture teardown
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(_legacy_schema if memory_v1 else boot_schema)
        if seed is not None:
            await seed(maker)

    portal.call(_seed)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", maker)

    from server.main import create_app

    client = TestClient(create_app())
    client.portal = portal  # websocket_connect + HTTP calls reuse this loop
    client.db_maker = maker  # type: ignore[attr-defined]  # mid-test DB reads via portal.call
    return client


def _assert_testclient_portal_seam() -> None:
    """Fail loudly if a starlette upgrade drops the settable ``.portal`` seam that
    ``build_ws_client`` relies on — otherwise the single-loop fix silently
    regresses to a fresh per-connection loop with no visible test failure."""
    import inspect

    from fastapi.testclient import TestClient as _TC

    factory = getattr(_TC, "_portal_factory", None)
    if factory is None:
        raise AssertionError(
            "starlette TestClient no longer exposes _portal_factory — the single-loop "
            "flake fix relies on a settable .portal seam. See conftest.build_ws_client."
        )
    try:
        src = inspect.getsource(factory)
    except (OSError, TypeError):
        return  # source unavailable (compiled) — cannot introspect; skip.
    assert "self.portal" in src, (
        "starlette TestClient no longer honors a settable .portal — the single-loop "
        "flake fix silently regresses to per-connection loops. See conftest.build_ws_client."
    )


_assert_testclient_portal_seam()


# ── wdb: a file-backed DB behind db_session.AsyncSessionLocal ─────────────────────
# For code that opens its own sessions. Lives here rather than being imported between test
# modules so the tests that take it as a parameter are not flagged as redefinitions.
@pytest.fixture
async def wdb(tmp_path, monkeypatch):
    """A file-backed SQLite DB wired into db_session.AsyncSessionLocal."""
    engine = db_session.build_engine(f"sqlite+aiosqlite:///{tmp_path / 'w.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(boot_schema)
    Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", Session)
    yield Session
    await engine.dispose()


# ── worker_scope: what personal_context.for_worker did ───────────────────────────────
# for_worker (a thin wrapper over the live `personal_context.worker_context`) went with the dispatcher
# in C7b-6 (v0.1.63): no product code entered a worker scope through it any more. The memory-privacy
# tests that use it to enter a worker's scope keep checking the live narrowing through this helper.
def worker_scope(expert_id: str):
    from contextlib import contextmanager

    from server.services import personal_context as pc

    @contextmanager
    def _scope():
        parent = pc.current()
        if parent is None:
            yield None
            return
        with pc.bind(pc.worker_context(parent, expert_id)) as child:
            yield child
    return _scope()


@pytest.fixture(autouse=True)
def _search_files_walks_without_ripgrep(monkeypatch):
    """search_files uses ripgrep when the machine has it (`file_tools._rg_binary`). Pinned to the walk here so a
    search's result doesn't depend on the runner; a test of the ripgrep path sets `_rg_binary` itself."""
    from server.registry import file_tools
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: None)


@pytest.fixture(autouse=True)
def _no_model_is_asked_for_a_name(monkeypatch):
    """A turn's end has the conversation named by its model, apart from the turn, so that call would come at any moment into
    a test that counts or scripts a model's calls. Pinned to nothing here; test_conversation_titles.py puts it back."""
    from server.services import conversation_titles

    async def nothing(_conversation_id):
        return None
    conversation_titles._naming.clear()
    conversation_titles._tried.clear()
    monkeypatch.setattr(conversation_titles, "_name", nothing)


@pytest.fixture(autouse=True)
def _no_run_erased_while_going():
    """Which runs were erased before they ended is kept in memory by their ids, and each test's database hands out the same."""
    from server.services import run_redact
    run_redact._going.clear()
    run_redact._erased.clear()


@pytest.fixture(autouse=True)
def _no_stopped_run_carried_over():
    """So is which runs the user stopped: another test's run 1 would pass for one he stopped."""
    from server.services import sub_sessions
    sub_sessions._stopped_runs.clear()


@pytest.fixture(autouse=True)
def _no_event_line_carried_over():
    """A test that starts the app's lifespan and leaves it halfway never stops the recording (`app_events.stop`), whose
    line belongs to that test's closed event loop. So do the ledger's one-time clearing and the filling of the materials' index."""
    from server.services import app_events, ledger_clearing, material_index
    app_events._line = None
    app_events._tasks.clear()
    ledger_clearing._work = None
    material_index._filling = None


@pytest.fixture(autouse=True)
def _no_used_tool_carried_over():
    """K7 keeps the tools a conversation used on demand in memory by its id, and shows them from its next turn on:
    another test's "c1" would show them too."""
    from server.orchestrator import on_demand
    on_demand._used.clear()


@pytest.fixture(autouse=True)
def _no_run_carried_over():
    """What else is kept in memory by a run's number: a run that another test left going would pass for this one's run 1."""
    from server.services import checkpoints, run_registry, run_temp, task_service
    checkpoints._reset_for_tests()
    for kept in (run_registry._tasks, run_registry._recorders, run_registry._no_replay, run_registry._by_conversation,
                 run_temp._folders, run_temp._unheld, task_service._run_owners):
        kept.clear()
