"""Shared pytest fixtures for the Arslan test suite."""
import os

# Keep the dev secret auto-generation (server.secret_bootstrap) DISABLED suite-wide:
# set-but-empty ARSLAN_SECRET_KEY_FILE means "never read/write any secret file".
# Without this, any test that reloads server.config with ARSLAN_SECRET_KEY unset would
# mint a real key file in the developer's ~/.arslan. Must execute before any server.*
# import (the frozen settings singleton builds at first import); this root conftest
# loads before every test module and sub-conftest. Tests that exercise the feature
# opt back in by pointing ARSLAN_SECRET_KEY_FILE at a tmp path.
os.environ["ARSLAN_SECRET_KEY_FILE"] = ""

# 0.1.61 PR 4: no app lifespan in the suite starts the MCP supervisor (it would start every MCP
# server in the test's database). Supervisor tests drive their own Supervisor instances.
os.environ["ARSLAN_MCP_SUPERVISOR"] = "0"



def _temp_outside_the_shared_scratch() -> None:
    """v0.1.66-beta.4 (D3): a sandboxed command may write /tmp and /var/tmp, so a test whose base (pytest's tmp_path,
    the suite's data folder) sits there finds its "outside the working folder" writable: the sandbox's own tests would
    measure the layout, not the rule. macOS sets TMPDIR to the per-user temp folder (/var/folders/…/T) at login; where
    it is unset (a launchd job, `env -i`) or points into /tmp, the suite's temp moves there, before anything below
    takes a folder from it. Elsewhere (Linux: no seatbelt, and the gate's tests don't depend on it) nothing changes."""
    import subprocess
    import sys
    import tempfile as _tempfile
    if sys.platform != "darwin":
        return
    here = os.path.realpath(_tempfile.gettempdir())
    if not any(here == p or here.startswith(p + "/") for p in ("/private/tmp", "/private/var/tmp")):
        return
    try:
        per_user = subprocess.run(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True,
                                  timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return
    if per_user and os.path.isdir(per_user):
        os.environ["TMPDIR"] = per_user
        _tempfile.tempdir = None


_temp_outside_the_shared_scratch()

# HOME is this session's own throwaway dir (tests/real_data_dir_guard.py), so no test reaches
# the user's ~/Arslan through Path.home(). First, before any other import: the guard reads the
# real home when it is imported, and nothing may resolve Path.home() before the pin.
from tests import real_data_dir_guard  # noqa: E402 — after the temp folder's move, on purpose

_SUITE_HOME = real_data_dir_guard.pin_suite_home()
real_data_dir_guard.forbid_real_secret_folder()   # no open under the real ~/.arslan (incident 2026-10-24)
# #1214: the server's lifespan takes secret-looking variables off the C environment block; in the test process that
# would take them from every child a test starts. Marked done here; the scrub's own tests run it in a child.
from server import env_scrub as _env_scrub  # noqa: E402
_env_scrub._done = []
# Whether macOS's sandbox starts here is tested by a running server; without one the answer stays open, which counts as
# yes. The suite wants it before the modules that skip by it are read: where it can't start, their tests are left out.
from server.services import command_sandbox as _command_sandbox  # noqa: E402
_command_sandbox._available = _command_sandbox._testable() and _command_sandbox._starts()

import functools  # noqa: E402 — after the HOME pin, on purpose
import re  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from arslan.models import (  # noqa: E402
    DomainInfo,
    PersonaSpec,
    RuntimeSpec,
    SpawnRequirements,
    ToolSpec,
)

# No test may write into the user's real data dir (tests/real_data_dir_guard.py).
# Pinned here for the same reason as the secret file above: before any server.*
# import builds the settings singleton. The snapshot is taken now too, so writes
# made while test modules are collected are caught as well.
_SUITE_DATA_DIR = real_data_dir_guard.pin_suite_data_dir()
_REAL_DATA_DIR_AT_START = real_data_dir_guard.snapshot()
_REAL_WORKSPACE_AT_START = real_data_dir_guard.workspace_snapshot()


@pytest.fixture
def sample_domain() -> DomainInfo:
    return DomainInfo(category="content-creator", subcategory="xiaohongshu")


@pytest.fixture
def sample_persona() -> PersonaSpec:
    return PersonaSpec(
        role="资深美妆博主",
        tone="数据实测型",
        constraints=["不推荐未经验证的产品"],
    )


@pytest.fixture
def sample_tool() -> ToolSpec:
    return ToolSpec(
        name="web_search",
        description="Search the web for information",
        tags=["search", "web"],
        input_schema={"query": {"type": "string"}},
        output_schema={"results": {"type": "array"}},
    )


@pytest.fixture
def sample_requirements(sample_domain, sample_persona) -> SpawnRequirements:
    return SpawnRequirements(
        spawn_name="美妆助手",
        domain=sample_domain,
        capabilities=["content-generation", "info-gathering"],
        persona=sample_persona,
        runtime=RuntimeSpec(platform="web", trigger="user"),
        research_results={"trends": ["skincare", "makeup"]},
    )


@pytest.fixture(autouse=True)
def _default_workspace_in_tmp(tmp_path_factory):
    """0.1.48: Arslan's default folder is ~/Arslan; no test may create or write it.

    Its own MonkeyPatch, not the shared `monkeypatch` fixture: requesting that here
    (a root-level autouse fixture) would set it up before tests/server/conftest's
    `_restore_config_after_test` and so tear it down after it — and that teardown
    relies on running after monkeypatch has restored the test's patches."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ARSLAN_DEFAULT_WORKSPACE", str(tmp_path_factory.mktemp("arslan-home") / "Arslan"))
        yield


@pytest.fixture(autouse=True)
def _agent_skills_folder_per_test(tmp_path_factory):
    """v0.1.64 CAP6a: skills install into ~/.agents/skills, and HOME is the run's one throwaway dir, shared by every
    xdist worker, so a skill one test installs would be another tool's skill in the next (or another worker's). A
    test that did not give itself a HOME gets a skills folder of its own; one that did (`Path.home` patched, or
    HOME set) keeps the folder under it. The hashes kept for it go with it (the data folder is the worker's own).
    Its own MonkeyPatch, for the reason given in `_default_workspace_in_tmp`."""
    from server.services import agent_skills
    own = tmp_path_factory.mktemp("agents-home")
    real = agent_skills.root

    def root():
        return own / ".agents" / "skills" if Path.home() == _SUITE_HOME else real()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(agent_skills, "root", root)
        yield
    (_SUITE_DATA_DIR / "agent_skills.json").unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _no_judge_model_calls():
    """0.1.52: shadow judgments fire at every confirmation card. In tests the judge
    model is never reached (no network, no spend); a test of the judgment layer
    patches `_adapter` itself. Its own MonkeyPatch, for the reason given above."""
    from server.services import judgment

    async def disabled():
        raise RuntimeError("judge model disabled in tests")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(judgment, "_adapter", disabled)
        yield


@pytest.fixture(autouse=True)
def _no_real_mcp_spawn_or_download(request):
    """0.1.61 PR 4: a unit test never spawns an MCP server or downloads a runtime for real.

    The guard sits on the spawn itself (`mcp.client.stdio._create_platform_compatible_process`,
    which every stdio MCP client path reaches: the session manager, agent_browser,
    managed_browser) and on `capability_runtime._download`, so tests that fake `stdio_client` or
    `_download` keep working. A real-process test is marked `@pytest.mark.real_mcp`: the marker
    lifts this guard and nothing else — those tests run on CI and on the Mac like any other.

    Here at the root so no test directory is left out, and with its own MonkeyPatch, for the
    reason given above: a test's own `monkeypatch.undo()` (seven tests in tests/server call it)
    would otherwise put the real functions back."""
    if request.node.get_closest_marker("real_mcp") is not None:
        yield
        return
    import mcp.client.stdio as stdio_mod

    from server.services import capability_runtime

    async def refuse_spawn(*args, **kwargs):
        raise RuntimeError("real MCP spawn in a unit test: fake the session, or mark the test real_mcp")

    async def refuse_download(*args, **kwargs):
        raise RuntimeError("real runtime download in a unit test: fake capability_runtime._download")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(stdio_mod, "_create_platform_compatible_process", refuse_spawn)
        mp.setattr(capability_runtime, "_download", refuse_download)
        yield


@pytest.fixture(autouse=True)
def _data_dir_pin_survives():
    """Repair, then fail, a test that changed the pinned data-dir env and kept it.

    Server tests are repaired earlier, before config is healed, by
    tests/server/conftest.py's `_restore_config_after_test`; this covers the rest."""
    yield
    changed = real_data_dir_guard.restore_pin()
    if changed:
        pytest.fail(f"this test changed {changed} in os.environ and did not restore it "
                    "(repaired now); later tests would resolve the real data dir",
                    pytrace=False)


@pytest.fixture(autouse=True)
def _real_secret_folder_never_opened():
    """Fail the test during which the guard refused an open under the real ~/.arslan (incident 2026-10-24).

    The refusal is a PermissionError, an OSError, and the code under test may catch it (the secret bootstrap does),
    so a refusal the test never saw still fails it. One left from before the test (collection, an earlier
    fixture) is named as such. A test that refuses on purpose takes its own with
    `real_data_dir_guard.take_secret_refusals()`."""
    earlier = real_data_dir_guard.take_secret_refusals()
    yield
    refused = real_data_dir_guard.take_secret_refusals()
    if earlier or refused:
        lines = [f"  - before this test: {path}" for path in earlier] + [f"  - {path}" for path in refused]
        pytest.fail("the guard (tests/real_data_dir_guard.py) refused an open of the real secret folder; tests "
                    "use their own HOME and ARSLAN_SECRET_KEY_FILE=\"\":\n" + "\n".join(lines), pytrace=False)


@pytest.fixture(autouse=True)
def _no_deleted_conversation_carried_over():
    """SUB5a: a conversation deleted in this process is refused its context from then on (`sub_sessions.deleted`).
    Each test starts with none, so one that reuses an id another test deleted (in the same worker) still runs."""
    from server.services import sub_sessions
    sub_sessions._deleted.clear()
    yield
    sub_sessions._deleted.clear()


@pytest.fixture(autouse=True)
def _no_model_port_carried_over():
    """#1266 review: a model endpoint an earlier test's adapter recorded (`arslan.llm.locality`) would add a bind
    deny to every online profile built after it in the same worker. Each test starts with none."""
    from arslan.llm import locality
    locality._LOCAL_PORTS.clear()
    yield
    locality._LOCAL_PORTS.clear()


@pytest.fixture(autouse=True)
def _session_global_restored():
    """Repair, then fail, a test that replaced `db_session.AsyncSessionLocal` and kept it.

    Every later test then gets that test's engine. An in-memory one (StaticPool) shares a
    single connection, and fire-and-forget writes cancelled at teardown closed it twice and
    hung pytest for 120 s (2026-10-04, six fixtures). Use monkeypatch.setattr and dispose
    the engine."""
    from server.db import session as db_session
    before = db_session.AsyncSessionLocal
    yield
    if db_session.AsyncSessionLocal is not before:
        db_session.AsyncSessionLocal = before
        pytest.fail("this test replaced db_session.AsyncSessionLocal and did not restore it "
                    "(repaired now); use monkeypatch.setattr and dispose the engine", pytrace=False)


@pytest.fixture(autouse=True)
def _no_real_network_off_loopback(request):
    """No test reaches the network, whatever code path it takes: a mutant or a regression included.

    Hermeticity used to hold only for a CORRECT implementation. A test replaced the resolver and
    the transport with fakes, and code that went around a fake reached this Mac's real system proxy
    (127.0.0.1:7899, which forwards to the internet) and its real, fake-IP DNS: a review mutation
    run sent about 250 real GETs that way. For every test:
      * `socket.getaddrinfo` refuses any NAME but `localhost`. An address literal needs no network
        to "resolve" and is answered, so the code under test judges it itself (net_pin's
        private-address check must be what refuses 169.254.169.254, not a failed lookup).
        "Address literal" means what net_pin treats as one (`_is_ip_literal`) and a resolver can
        read: an address in whatever spelling the OS takes, `127.1`, `2130706433`, `0x7f000001`,
        `0177.0.0.1` or `10.1` as well as the dotted quad and IPv6. The OS is asked to read it with
        AI_NUMERICHOST, which never goes to DNS, so no spelling can turn into a query. Text that
        only starts like an address is refused like any name: `127.0.0.1.nip.io` is a name, and
        `1.2.3.4.5` is a string net_pin also calls a literal but no resolver reads, so there is no
        address to answer with. `None` and `""` (the empty host) are answered as `None` is
        (loopback): that is no I/O, and net_pin's `_is_non_public` has to be what refuses it.
      * `socket.socket.connect` and `connect_ex` refuse an address that is not loopback: the path
        under asyncio, `socket.create_connection`, urllib, http.client and httpcore. Unix sockets
        and loopback stay open: tests serve from this process and from subprocesses. The address is
        judged as written, so a loopback in an odd spelling (`127.1`) is refused here, which is
        conservative: lookups give the canonical form.
      * a request by a real httpx transport (`AsyncHTTPTransport`, `HTTPTransport`) to a host that
        is not loopback, or through a proxy, a loopback one included, is refused.
      * the proxy environment is scrubbed: HTTP_PROXY, HTTPS_PROXY and ALL_PROXY, upper and lower
        case, are removed and NO_PROXY=* is set. With no proxy variable at all (pytest launched
        from an IDE) urllib on macOS falls back to the SYSTEM proxy, and a real client would send
        even its loopback requests to 127.0.0.1:7899.
    Every refusal is recorded (fixture `network_refusals`) with the thread, and the asyncio task if
    there is one, that asked: a straggler thread of an earlier test that blames a later test is
    found by its name. A test that provoked a refusal it did not expect fails at teardown: code that
    swallows the refusal, as `github_eval.fetch_file` did, is a silent leak. A test that refuses on
    purpose carries `network_refusals_expected`; an opt-in live runner is marked `real_network` (by
    path, in `pytest_collection_modifyitems` below), which lifts all of this and nothing else.

    NOT covered: UDP `sendto`; `gethostbyname`, `getnameinfo` and `gethostbyaddr`; a raw loopback
    socket to a port that is not the test's (the system proxy's, for one); and CHILD PROCESSES (git,
    curl, npm, any subprocess), which inherit the scrubbed environment and none of the patches. A
    net under the fakes, not a sandbox.

    Its own `MonkeyPatch.context()`, never the shared `monkeypatch` fixture, for the reasons given
    at `_default_workspace_in_tmp`; and so that a test's own `monkeypatch.undo()` cannot lift it. A
    test's own resolver patch wins while it is active. tests/test_network_guard.py holds it to all
    of this.
    """
    if request.node.get_closest_marker("real_network") is not None:
        yield []
        return

    import asyncio
    import errno
    import ipaddress
    import socket
    import threading

    import httpcore
    import httpx

    refusals: list[str] = []

    def text(host) -> str:
        return host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)

    def where() -> str:
        """Who asked, for the refusal line: the thread, and the asyncio task if one runs on it."""
        try:
            task = asyncio.current_task()
        except RuntimeError:                       # no event loop is running in this thread
            task = None
        who = f"thread {threading.current_thread().name}"
        return f" [{who}, task {task.get_name()}]" if task is not None else f" [{who}]"

    def loopback(host) -> bool:
        host = text(host)
        if host.lower() == "localhost":
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    real_lookup = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def lookup(host, port, family=0, type=0, proto=0, flags=0):
        if host is None or text(host) == "":
            # Nothing to look up. "" is answered as None is (loopback), whatever this OS makes of
            # it: no I/O on any platform, and net_pin's `_is_non_public` must refuse the answer.
            return real_lookup(None, port, family, type, proto, flags)
        if loopback(host):
            return real_lookup(host, port, family, type, proto, flags)
        try:
            # An address in any spelling the OS reads (127.1, 0x7f000001, 2130706433, 10.1) is
            # answered, and AI_NUMERICHOST is what keeps this from ever being a DNS query: the OS
            # reads the text as an address or fails, and a name fails.
            return real_lookup(host, port, family, type, proto, flags | socket.AI_NUMERICHOST)
        except (socket.gaierror, UnicodeError):
            pass
        refusals.append(f"lookup of {text(host)!r}{where()}")
        raise socket.gaierror(socket.EAI_NONAME, f"test guard: a real lookup of {host!r}")

    def leaves_the_machine(sock, address):
        """The host of a connect that is not loopback (None: unix and the like, or loopback)."""
        if sock.family not in (socket.AF_INET, socket.AF_INET6):
            return None
        host = address[0] if isinstance(address, tuple) else address
        return None if loopback(host) else host

    def connect(self, address):
        host = leaves_the_machine(self, address)
        if host is not None:
            refusals.append(f"connect to {text(host)!r}{where()}")
            raise OSError(errno.ENETUNREACH, f"test guard: a real connect to {text(host)!r}")
        return real_connect(self, address)

    def connect_ex(self, address):
        host = leaves_the_machine(self, address)
        if host is not None:
            refusals.append(f"connect_ex to {text(host)!r}{where()}")
            return errno.ENETUNREACH
        return real_connect_ex(self, address)

    proxy_pools = tuple(getattr(httpcore, name) for name in
                        ("AsyncHTTPProxy", "HTTPProxy", "AsyncSOCKSProxy", "SOCKSProxy")
                        if hasattr(httpcore, name))

    def check(transport, http_request) -> None:
        host = http_request.url.host
        if not loopback(host):
            refusals.append(f"HTTP transport to {host!r}{where()}")
            raise httpx.ConnectError(f"test guard: a real HTTP transport was asked to reach "
                                     f"{host}", request=http_request)
        if isinstance(getattr(transport, "_pool", None), proxy_pools):
            refusals.append(f"HTTP transport through a proxy{where()}")
            raise httpx.ConnectError("test guard: a real HTTP transport was asked to go through "
                                     "a proxy", request=http_request)

    real_async = httpx.AsyncHTTPTransport.handle_async_request
    real_sync = httpx.HTTPTransport.handle_request

    async def guarded_async(self, http_request):
        check(self, http_request)
        return await real_async(self, http_request)

    def guarded_sync(self, http_request):
        check(self, http_request)
        return real_sync(self, http_request)

    with pytest.MonkeyPatch.context() as mp:
        for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            mp.delenv(var, raising=False)
        mp.setenv("NO_PROXY", "*")
        mp.setenv("no_proxy", "*")
        mp.setattr(socket, "getaddrinfo", lookup)
        mp.setattr(socket.socket, "connect", connect)
        mp.setattr(socket.socket, "connect_ex", connect_ex)
        mp.setattr(httpx.AsyncHTTPTransport, "handle_async_request", guarded_async)
        mp.setattr(httpx.HTTPTransport, "handle_request", guarded_sync)
        yield refusals
    if refusals and request.node.get_closest_marker("network_refusals_expected") is None:
        pytest.fail(
            "this test tried to reach the network, and the guard (tests/conftest.py, "
            "_no_real_network_off_loopback) refused it, but the test did not expect that:\n  - "
            + "\n  - ".join(refusals)
            + "\nFake what the code reached (a refusal the code swallows is a silent leak), or mark "
            "the test `real_network` (an opt-in live runner) or `network_refusals_expected` "
            "(refusing is the point).", pytrace=False)


@pytest.fixture
def network_refusals(_no_real_network_off_loopback):
    """What the network guard refused during this test, in order (always empty under `real_network`)."""
    return _no_real_network_off_loopback


#: The opt-in live runners: each calls a model API or public pages once its own environment opt-in
#: is set, and skips itself otherwise. They are marked `real_network` HERE, by path, and not in the
#: files: they are historical acceptance evidence, several of them frozen by digest (the
#: `freeze_contract` list in evals/companion/stable_retest.py, stable-0140-acceptance.json), and an
#: edit to one would muddle the audit trail. `real_network` lifts the network guard
#: (`_no_real_network_off_loopback`) and nothing else. tests/test_network_guard.py holds this list
#: to the eight runners it names, and checks with `-m real_network` that pytest sees the marker.
_REAL_NETWORK_RUNNERS = (
    "tests/server/test_stable_document_live.py",
    "tests/server/test_stable_memory_live.py",
    "tests/server/test_stable_research_live.py",
    "tests/server/test_stable_four_live.py",
    "tests/server/test_stable_release_live.py",
    "tests/server/test_stable_retest_live.py",
    "tests/server/test_stable_two_live.py",
    "tests/server/test_stage2_live.py",
)


_SBX_MAC_NAMED = re.compile(r"\b(sbx_mac|macos)\b")
_SBX_MAC_LEFT_OUT = pytest.StashKey[int]()


def pytest_addoption(parser):
    parser.addoption("--sbx-mac", action="store_true", default=False,
                     help="also run the SBX-M corpus (tests marked sbx_mac); -m sbx_mac or -m macos select it too")


def _sbx_mac_opted_in(config) -> bool:
    """The sbx_mac corpus runs real-seatbelt probes against the user's own session (launchd, preferences, the
    keychain's reachability), so a local run leaves it out unless it asks (the user, 2026-10-31): `-m` naming
    `sbx_mac` or `macos` (CI's macOS step and the SBX-M runbook; the expression then decides), or `--sbx-mac`."""
    return bool(config.getoption("sbx_mac") or _SBX_MAC_NAMED.search(config.getoption("markexpr") or ""))


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    """Mark the live runners `real_network`. First, so the marker is there before `-m` selects. Then leave out
    the sbx_mac corpus unless the run asked for it (`_sbx_mac_opted_in`)."""
    root = Path(__file__).resolve().parents[1]
    runners = {(root / relative).resolve() for relative in _REAL_NETWORK_RUNNERS}
    for item in items:
        if item.path.resolve() in runners:
            item.add_marker(pytest.mark.real_network)
    if not _sbx_mac_opted_in(config):
        left_out = [item for item in items if item.get_closest_marker("sbx_mac")]
        if left_out:
            config.hook.pytest_deselected(items=left_out)
            items[:] = [item for item in items if not item.get_closest_marker("sbx_mac")]
        config.stash[_SBX_MAC_LEFT_OUT] = len(left_out)


@pytest.fixture(scope="session", autouse=True)
def _runs_roots_in_pytest_temp(tmp_path_factory):
    """Each process's runs' roots (`run_temp.root()`, and the commands cache beside each) under pytest's basetemp.

    The product puts one `arslan-runs-<hash>` and one `arslan-cache-<hash>` per data folder in the per-user temp
    folder and never removes them, as a start must find what an earlier one left. Every pytest process pins a
    fresh data folder and many tests take one of their own, so each run left new ones there (about 6,600 of each
    by 2026-11-14). Here they keep their names but sit under pytest's basetemp (by default inside the per-user temp
    folder too, and outside every protected root), which pytest prunes to the last three runs. A test that points
    `tempfile` somewhere else (TMPDIR, `tempfile.tempdir`) gets the product's own answer there. The product's
    rule stays reachable as `run_temp.root.__wrapped__` (tests/server/sbx/test_runs_root_in_pytest_temp.py)."""
    from server.services import run_temp
    from server.services.sandbox_profile import real

    users = real(tempfile.gettempdir())
    base = tmp_path_factory.mktemp("runs-roots").resolve()
    product = run_temp.root

    @functools.wraps(product)
    def root() -> Path:
        path = product()
        return base / path.name if path.parent == users else path

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(run_temp, "root", root)
        yield base


@pytest.fixture(autouse=True)
def _server_temp_put_back():
    """#1190: a test that runs the app's lifespan moves this process's temp into a server area (`server_temp.install`:
    `tempfile.tempdir`, TMPDIR). Put back after it, so a later test in the same process sees the temp folder it
    started with, and `run_temp` reads it live again."""
    before = tempfile.tempdir, os.environ.get("TMPDIR")
    yield
    from server.services import run_temp, server_temp
    if server_temp.area() is None:
        return
    server_temp._reset_for_tests()
    run_temp._anchor = None
    tempfile.tempdir = before[0]
    if before[1] is None:
        os.environ.pop("TMPDIR", None)
    else:
        os.environ["TMPDIR"] = before[1]


@pytest.fixture(scope="session", autouse=True)
def _real_data_dir_untouched():
    """Fail the run if the user's real data dir gained an entry while it ran.

    Reports and never deletes: what is there is the user's, and a false positive (the
    running app creating a new top-level folder mid-run) must not cost them data."""
    yield
    shutil.rmtree(_SUITE_DATA_DIR, ignore_errors=True)
    leaked = real_data_dir_guard.created(_REAL_DATA_DIR_AT_START, real_data_dir_guard.snapshot())
    if leaked:
        root = real_data_dir_guard.REAL_DATA_DIR
        pytest.fail(
            f"this test run created {len(leaked)} entr{'y' if len(leaked) == 1 else 'ies'} "
            f"in the real Arslan data dir {root}:\n"
            + "\n".join(f"  {root / rel}" for rel in leaked)
            + "\nA test resolved the platform data dir instead of a temp one. Run with "
            "HOME pointed at a temp dir to reproduce safely. Nothing was removed.",
            pytrace=False,
        )


def pytest_unconfigure(config):
    # A hook, not a session fixture: the xdist controller, which made the session home, runs
    # no tests and so no fixtures.
    real_data_dir_guard.remove_suite_home()


def pytest_terminal_summary(terminalreporter):
    """Report, never fail, what appeared in the user's real ~/Arslan during the run.

    HOME was this session's own dir throughout, so no test reached that folder through it;
    what appears there is the running app's (an agent task, its databases' -wal/-shm) or
    another process's. Failing on it (#380) failed every local run while the app was open."""
    left_out = terminalreporter.config.stash.get(_SBX_MAC_LEFT_OUT, 0)     # this process's collection (not xdist's)
    if left_out:
        terminalreporter.write_line(f"{left_out} sbx_mac cases left out (the SBX-M corpus): "
                                    "opt in with -m sbx_mac or --sbx-mac")
    changed = real_data_dir_guard.created(_REAL_WORKSPACE_AT_START,
                                          real_data_dir_guard.workspace_snapshot())
    if not changed:
        return
    root = real_data_dir_guard.REAL_WORKSPACE_DIR
    terminalreporter.write_sep("-", "the user's Arslan folder changed during this run (not a test)")
    terminalreporter.write_line(
        f"{len(changed)} new entr{'y' if len(changed) == 1 else 'ies'} in {root}. Tests ran with "
        f"HOME at {_SUITE_HOME}, so this is the running app or another process. Reported only:")
    for rel in changed[:20]:
        terminalreporter.write_line(f"  {root / rel}")
    if len(changed) > 20:
        terminalreporter.write_line(f"  … and {len(changed) - 20} more")


@pytest.fixture(autouse=True)
def _param_heal_forgotten():
    """0.1.61: providers remember, per process, the parameters an endpoint refused.
    A test must start without another test's lessons — and a lesson must not hide
    a regression (a provider sending `temperature` again would be healed silently)."""
    from arslan.llm import model_windows, output_fallback, param_heal
    from server.orchestrator import context_window
    param_heal.forget()
    output_fallback.forget()      # v0.1.64: a refused output cap is remembered the same way
    model_windows._learned.clear()     # and a smaller window, which the settings table keeps too
    context_window._TURN.set(context_window.Limits())      # a test that calls the loop outside a task leaves its turn's limits
    context_window.half_refused.clear()
    yield
    param_heal.forget()
    output_fallback.forget()
    model_windows._learned.clear()
