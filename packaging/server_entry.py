#!/usr/bin/env python3
"""PyInstaller entry point for the packaged Arslan backend (S4.3-a).

Adapted from the sidecar pattern in andrewyng/openworker (MIT,
Copyright (c) 2024 Andrew Ng); the port handshake and the environment
guarantees below are ours.

Run as a sidecar by the Tauri shell, never by a user directly. Its whole job:

  1. Refuse to inherit a developer's environment (see _sanitize_env).
  2. Bind uvicorn to 127.0.0.1 on an OS-assigned free port.
  3. Announce that port on stdout in a machine-readable line, so the shell
     knows where to point the webview, then serve until killed.

WHY AN OS-ASSIGNED PORT, NOT A FIXED ONE: a fixed port turns "another copy of
Arslan is already running" (or any unrelated process on that port) into a
startup crash, and on a desktop app the second launch is the common case, not
the rare one. Binding port 0 always succeeds; the cost is that the port must
be communicated, hence the handshake line below.
"""
from __future__ import annotations

import os
import pathlib
import socket
import sys

# The one line the Tauri side parses. Keep the prefix stable — changing it
# breaks every already-installed shell that is looking for it.
PORT_LINE_PREFIX = "ARSLAN_PORT="


def _sanitize_env() -> None:
    """Strip developer-only overrides that must never reach a packaged app.

    A packaged app inherits the environment of whoever launched it. On a
    developer's own Mac — the machine where this build is tested most — the
    shell almost certainly exports ARSLAN_DATA_DIR=data (README.md:54 and
    CONTRIBUTING.md:43 both tell people to), and a relative path resolves
    against the app's CWD. That would silently point a released build at a
    throwaway directory instead of the user's real brain, and it would look
    fine to the one person least able to notice: the developer, whose data is
    in the repo anyway.

    Removing the variable makes server.config._default_data_dir() take over,
    which resolves to ~/Library/Application Support/Arslan. That is the ONLY
    correct location for a packaged build.

    ARSLAN_SECRET_KEY is deliberately NOT stripped: an explicitly-set secret
    is a legitimate power-user choice, and secret_bootstrap already warns on
    a mismatch against ~/.arslan/secret_key. Stripping it would break anyone
    managing their own key and could make already-stored provider keys
    undecryptable.
    """
    # ARSLAN_ENV too (C11): the removed prod mode makes the server refuse to start when it is set,
    # and it means nothing to the desktop app, so a value inherited from a shell must not stop it.
    # ARSLAN_SPAWNS_DIR for the same reason as the data dir (0.1.63, after #364).
    for var in ("ARSLAN_DATA_DIR", "ARSLAN_DB_PATH", "ARSLAN_ENV", "ARSLAN_SPAWNS_DIR"):
        os.environ.pop(var, None)

    if getattr(sys, "frozen", False):
        # The documented integration hook (server/token_bootstrap.py:12): with
        # this set, _needs_token() is True, so boot mints a token, persists it
        # to <data_dir>/api_token (0o600), and auth is ENFORCED. Without it a
        # packaged app ran as "dev + localhost = unauthenticated", which the
        # spec forbids: 127.0.0.1 is reachable by every process on the machine,
        # and this server holds the user's whole brain plus their BYOK keys.
        # Assigned, not setdefault (C11): an inherited ARSLAN_PACKAGED=0 must not turn auth off.
        os.environ["ARSLAN_PACKAGED"] = "1"

        # An inherited env token would win over the persisted file
        # (token_bootstrap step 1) and NOTHING would be written to disk — but
        # the Tauri shell can only learn the token by reading that file, so
        # the webview would sit unauthenticated against an authenticated API:
        # a broken UI with no error pointing here. Auth stays ON either way;
        # this only forces the one token source the shell can actually see.
        os.environ.pop("ARSLAN_API_TOKEN", None)

        # The desktop app's server allows no other origin and trusts localhost only; server.config
        # ignores these two when packaged, and they are dropped here too so nothing it starts sees them.
        for var in ("ARSLAN_ALLOWED_ORIGINS", "ARSLAN_ALLOWED_HOSTS"):
            os.environ.pop(var, None)
        # Developer and test overrides an inherited environment could use to move the desktop app
        # (⓪Plan, after #364): another Python, run outside the sandbox and trusted for its read roots;
        # another home folder for the file tools; other run budgets. The code that reads each one
        # ignores it when packaged too.
        for var in ("ARSLAN_SANDBOX_PYTHON", "ARSLAN_DEFAULT_WORKSPACE", "ARSLAN_MCP_SUPERVISOR",
                    "ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS", "ARSLAN_ENDPOINT_STANDS_FOR",
                    *[key for key in os.environ if key.startswith("ARSLAN_RUN_MAX_")]):
            os.environ.pop(var, None)

    _point_static_dir_into_the_bundle()


def _point_static_dir_into_the_bundle() -> None:
    """Tell the server where the SPA lives inside the frozen app.

    server/config.py defaults static_dir to ``Path(config.py).parent/"static"``,
    which is a real directory only in a source checkout that has run a build.
    Inside a PyInstaller bundle that path does not exist, and server/main.py:482
    guards the whole SPA mount behind ``if static_dir.is_dir()`` — so the
    fallback route is never registered and every non-API URL 404s.

    The failure mode is the nasty kind: the sidecar starts, /api/v1/health
    returns 200, and the window is simply blank. Nothing in the logs says why.

    arslan-server.spec stages web/dist at ``_internal/arslan_web``; point at it
    explicitly rather than relying on __file__ arithmetic, which does not
    survive freezing.

    Always the bundle's own (0.1.63, after #364): an inherited ARSLAN_STATIC_DIR
    used to win, and what is served from here is the desktop app's own origin,
    the page the shell hands the access token to.
    """
    if not getattr(sys, "frozen", False):
        return
    os.environ.pop("ARSLAN_STATIC_DIR", None)
    bundled = pathlib.Path(getattr(sys, "_MEIPASS", "")) / "arslan_web"
    if bundled.is_dir():
        os.environ["ARSLAN_STATIC_DIR"] = str(bundled)
    else:
        # Loud, because the alternative is a blank window with no explanation.
        print(
            f"WARNING: bundled web assets not found at {bundled} — the UI will "
            "not load. The build staged no web/dist; see packaging/build_dmg.sh.",
            file=sys.stderr,
            flush=True,
        )


def _die_when_the_shell_does(on_shutdown=None) -> None:
    """Exit as soon as our parent's end of stdin closes.

    The Tauri shell also kills us on its exit events, but that only covers
    orderly shutdowns. A crash, a force-quit, or `kill -9` on the shell skips
    those handlers entirely and leaves this process running — holding the
    SQLite lock on the user's brain. The next launch then fails in a way that
    reads like database corruption rather than a stray process.

    Watching stdin needs no cooperation from the parent at all: when the
    process at the other end of the pipe dies, for any reason, the write end
    closes and read() returns EOF. That is the only signal available in every
    case.

    os._exit, not sys.exit: this runs on a daemon thread while uvicorn owns the
    main one, and a SystemExit here would be swallowed by the thread rather
    than stopping the server.

    FROZEN ONLY, and that guard is load-bearing rather than tidiness: pytest
    replaces sys.stdin with an object whose readline() returns "" immediately.
    Under test that reads as "the parent died" and os._exit(0) takes the whole
    pytest process down mid-run — which is exactly what happened before this
    guard existed. The watch loop itself is tested directly via _watch_stdin.

    Also a no-op when stdin is a terminal (someone running the binary by hand)
    or already closed.
    """
    import io
    import threading

    if not getattr(sys, "frozen", False):
        return
    try:
        if sys.stdin is None or sys.stdin.closed or sys.stdin.isatty():
            return
        if isinstance(sys.stdin, io.TextIOWrapper):
            sys.stdin.reconfigure(errors="replace")      # bytes that are no text are a line unknown here, not the shell's end
    except (ValueError, OSError):
        return

    threading.Thread(
        target=_watch_stdin, args=(sys.stdin,), kwargs={"on_shutdown": on_shutdown},
        daemon=True, name="parent-watchdog"
    ).start()


#: What the shell sends when the owner said yes to a speech server of his own, and at every start while that holds, with the
#: name of it behind; with nothing behind it, when he took it back. Only the shell holds this pipe: no page, tool or client can write to it.
SPEECH_SERVER = "ARSLAN_SPEECH_SERVER "


def _use_speech_server(name: str) -> None:
    from server.services.voice import own_server
    own_server.use(name)


def _watch_stdin(stream, on_eof=None, on_shutdown=None, on_speech_server=None) -> None:
    """Block until `stream` hits EOF, then exit the process.

    A trusted parent may send ARSLAN_SHUTDOWN before EOF to request normal
    lifespan cleanup. Its callback owns a bounded failure watchdog; ordinary
    EOF/broken-pipe handling remains immediate parent-death cleanup.
    Split out of the thread body so it can be tested with a fake stream and an
    injected on_eof — otherwise the only way to exercise it would be to let it
    call os._exit and take the test runner with it.
    """
    try:
        while line := stream.readline():
            if line == "ARSLAN_SHUTDOWN\n" and on_shutdown is not None:
                on_shutdown()
                return  # The callback arms its own bounded-exit watchdog.
            if line.startswith(SPEECH_SERVER):
                try:
                    (on_speech_server or _use_speech_server)(line[len(SPEECH_SERVER):].removesuffix("\n"))
                except Exception as exc:  # noqa: BLE001 — a call has another voice; this thread is the lifeline
                    print(f"the speech server was not set: {type(exc).__name__}", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 — a broken pipe means the same thing
        pass
    print("shell closed our stdin — exiting", file=sys.stderr, flush=True)
    (on_eof or (lambda: os._exit(0)))()


#: The loopback port the sidecar prefers. FIXED, and that is the whole point.
#:
#: 🔴 This used to be ephemeral, and the docstring below used to reassure the
#: reader that a collision "surfaces immediately as a failed launch rather than
#: as data loss". The ephemeral port WAS the data loss, through a channel that
#: sentence did not consider: the window loads `http://127.0.0.1:<port>`, and
#: WebKit partitions localStorage by ORIGIN — of which the port is part. A new
#: port on every launch meant a new, empty store every launch, and the conversation
#: list lived there and nowhere else. Measured in the user's packaged database:
#: 10 conversations, 74 messages, five distinct thread ids in a single day.
#:
#: Chosen in the IANA dynamic range and away from common dev servers (5173
#: Vite, 3000 Node, 8000/8080 the usual suspects) so a developer's own stack
#: does not routinely push us onto the fallback.
DEFAULT_PORT = 47317


def _free_port() -> int:
    """Ask the OS for an ephemeral free port on the loopback interface.

    Only the FALLBACK now — see `choose_port`. Bound and closed here, then
    re-bound by uvicorn a moment later; that gap is a real (if tiny) race,
    accepted because passing a pre-bound socket through uvicorn costs more than
    it buys for a single-user desktop app.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def choose_port() -> int:
    """DEFAULT_PORT when it is free, otherwise an ephemeral one.

    Falling back rather than refusing to start is deliberate: with the
    server-side conversation listing in place, an occasional different origin
    costs a reset of origin-scoped UI state, while refusing to launch costs the
    user their whole app. The listing is what makes the fallback survivable —
    conversations come back from the server either way.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        # 🔴 SO_REUSEADDR because UVICORN SETS IT. A probe that binds more
        # strictly than the server it is probing for reports a usable port as
        # taken — and the port left in TIME_WAIT by the instance that just
        # exited is exactly that case.
        #
        # Shipped without this in v0.1.15 and caught the same day on the user's
        # machine: DEFAULT_PORT free, app on v0.1.15, sidecar still came up
        # ephemeral. A too-LOOSE probe gives a false green, which is the
        # familiar failure; a too-STRICT one gives a false NEGATIVE, and this
        # one fired precisely on RESTART — the one scenario the fixed port
        # exists to protect.
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", DEFAULT_PORT))
        except OSError:
            return _free_port()
        return DEFAULT_PORT


def _lazy_resource_probes():
    """(label, probe, why) for every resource the app resolves LATE.

    Each probe exercises the resource rather than importing its module, because
    the failures this census exists for all look like a healthy import: a name
    that resolves to nothing, a data file that is not beside the code that
    names it, a native library the wrapper loads on first use.
    """
    def certifi_ca():
        import certifi

        path = pathlib.Path(certifi.where())
        return path.is_file() and path.stat().st_size > 0, str(path)

    def sqlite_dialect():
        from sqlalchemy.dialects import registry

        cls = registry.load("sqlite.aiosqlite")
        return cls is not None, getattr(cls, "__name__", "?")

    def pdfium_native():
        # pypdfium2 loads libpdfium through a ctypes module on first use; a
        # staged package with an unstaged .dylib imports fine and raises when a
        # scanned PDF arrives — i.e. only for the user, only sometimes.
        import pypdfium2

        doc = pypdfium2.PdfDocument.new()
        doc.new_page(200, 200)
        n = len(doc)
        doc.close()
        return n == 1, f"rendered a {n}-page document"

    def http_client_tls():
        # httpx picks its SSL context up from certifi at CLIENT CONSTRUCTION,
        # not at import — the [Errno 2] incident was exactly this gap.
        import httpx

        with httpx.Client(timeout=1.0) as client:
            return client is not None, "constructed with a TLS context"

    def webpage_extraction_data():
        import justext
        import trafilatura

        languages = justext.get_stoplists()
        if not languages or not all(justext.get_stoplist(language) for language in languages):
            return False, "missing or empty jusText stoplists"
        # Short pages exercise the fallback that import-only checks miss.
        text = trafilatura.extract(
            '<html><body><h1>Example Domain</h1><p>This domain is for use in '
            'illustrative examples in documents. You may use this domain in '
            'literature without prior coordination or asking for permission.</p></body></html>'
        )
        return bool(text and "illustrative examples" in text), f"{len(languages)} stoplists; local HTML extraction"

    def public_suffix_list():
        # NET-a reads the list from tld's data file, which the spec collects by name: without it every module imports,
        # and then each connection the sandbox proxy judges fails, as does reading outside content that names a host.
        from server.services import net_policy

        ok = (net_policy.is_public_suffix("github.io") and net_policy.is_public_suffix("foo.ck")
              and net_policy.listable("www.ck") and net_policy.listable("example.co.uk"))
        return ok, "github.io, and the *.ck wildcard and its exception, read from the list"

    def document_child():
        # read_file reads a PDF or an Office file in this same program, started again in a sandbox that opens only the
        # program's own files: a file it needs outside them fails there and nowhere else.
        if sys.platform != "darwin":
            return True, "macOS only"
        import asyncio
        import io
        import zipfile

        from server.services import document_reader

        word = io.BytesIO()
        with zipfile.ZipFile(word, "w") as archive:
            archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                             'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Packaged words</w:t></w:r></w:p>'
                             '</w:body></w:document>')
        from pypdf import PdfWriter
        writer, pdf = PdfWriter(), io.BytesIO()
        writer.add_blank_page(200, 200)
        writer.write(pdf)

        async def both():
            return [await document_reader.read(kind, data.getvalue(), ui_language="en", ocr_languages=None)
                    for kind, data in (("docx", word), ("pdf", pdf))]

        text, blank = asyncio.run(both())
        return "Packaged words" in text.text and blank.pages == 1, "a Word document and a PDF read in the child"

    return [
        ("document reader", document_child, "read_file can't read a PDF or an Office file"),
        ("webpage extraction data", webpage_extraction_data,
         "jusText stoplists are missing, so URL attachments fail after download"),
        ("certifi CA bundle", certifi_ca,
         "the CA file is missing, so every outbound HTTPS call would fail with "
         "[Errno 2] long after a healthy boot"),
        ("sqlite+aiosqlite dialect", sqlite_dialect,
         "SQLAlchemy resolves this by STRING; without it the database is "
         "unreachable although every module imported"),
        ("pypdfium2 native library", pdfium_native,
         "the rasteriser cannot render, so scanned PDFs silently yield nothing"),
        ("httpx TLS client", http_client_tls,
         "no provider call could be made"),
        ("public suffix list", public_suffix_list,
         "NET-a can't tell a public suffix from a site: every connection the sandbox proxy judges would fail"),
    ]


def selftest() -> int:
    """Import every feature module and report what a frozen build is missing.

    THE BUG THIS CATCHES: PyInstaller ships only what its static analysis
    finds, minus whatever `excludes` removes, and a module that is missing
    from the bundle fails at *its first import* — which for a rarely-used
    feature can be days after release. Serving /health proves almost nothing:
    the app boots fine with half its features unloadable.

    Not hypothetical. An earlier revision of arslan-server.spec excluded PIL
    on the (true for our code, false for the dependency graph) basis that it
    was OCR-only. python-pptx imports it internally, so the whole deck feature
    was ModuleNotFoundError in a bundle whose /health returned 200. The deck
    renderer is gone (0.1.63 C3a); the probe imports python-pptx itself, which
    reading .pptx attachments still needs and which still imports PIL.

    Every import here must be a module the app genuinely needs, so that this
    list cannot rot into a formality that passes while the app is broken.
    """
    required = [
        "server.main",
        "server.config",
        "server.db.session",
        "server.db.migrations.runner",
        "server.services.ingest",       # attachment ingestion
        "pptx",                         # the PIL casualty: python-pptx imports PIL
        "server.services.extract",
        "arslan.llm.adapter",
        "mcp",
        "aiosqlite",
        "sqlalchemy.dialects.sqlite.aiosqlite",  # resolved by name, not import
        # uvicorn resolves this BY NAME at serve time and treats its absence as a
        # log line, not an error: every /ws/ upgrade then degrades to plain HTTP,
        # the SPA catch-all answers 200, and the entire chat transport is dead
        # behind a /health that says 200. Builds 0.1.0-0.1.6 all shipped this way.
        "websockets",
        "server.services.ocr_vision",    # tier-2 OCR, macOS Vision bindings
        "server.services.ocr_fallback",
    ]
    failed: list[tuple[str, str]] = []
    for name in required:
        try:
            __import__(name)
        except Exception as exc:  # noqa: BLE001 — report them all, not the first
            failed.append((name, f"{type(exc).__name__}: {exc}"))

    # Importing `websockets` is still not proof that uvicorn will USE it —
    # uvicorn picks an implementation through its own config resolution, so ask
    # uvicorn, not the import system.
    if not failed:
        try:
            from uvicorn.config import Config

            cfg = Config("server.main:app", ws="auto")
            cfg.load()  # ws_protocol_class only exists after load() resolves it
            if cfg.ws_protocol_class is None:
                failed.append((
                    "uvicorn websocket protocol",
                    "ws='auto' resolved to NO implementation — every /ws/ upgrade "
                    "would be served as plain HTTP and the chat transport is dead",
                ))
        except Exception as exc:  # noqa: BLE001 — report, never crash the selftest
            failed.append(("uvicorn websocket protocol", f"{type(exc).__name__}: {exc}"))

    # Same shape again, for the tier-2 OCR engine: importing the bindings does
    # not prove the app can RECOGNISE anything. Ask the module the question the
    # user's file will ask it. The failure this catches is not a crash — it is
    # is_available() answering False in the bundle while answering True in dev,
    # i.e. a capability that exists on the developer's machine and not in the
    # product. That is precisely how the previous OCR path shipped.
    if not failed and sys.platform == "darwin":
        try:
            from server.services import ocr_vision

            if not ocr_vision.is_available():
                failed.append((
                    "macOS Vision (tier-2 OCR)",
                    "the bindings did not load in the frozen build — images and "
                    "scanned PDFs would silently yield no text",
                ))
            elif not ocr_vision.supported_languages():
                failed.append((
                    "macOS Vision languages",
                    "the framework reported an empty language list, so the "
                    "language gate would refuse every image",
                ))
        except Exception as exc:  # noqa: BLE001 — report, never crash the selftest
            failed.append(("macOS Vision (tier-2 OCR)", f"{type(exc).__name__}: {exc}"))

    # ── the lazy-resource census ──────────────────────────────────────────
    # Generalising the websockets outage rather than patching its instance.
    # That dependency was resolved BY NAME at use time, so nothing imported it,
    # PyInstaller could not see it, and its absence was a log line rather than
    # an error. Every entry below is the same shape: something the app reaches
    # for late, whose absence degrades quietly instead of failing loudly.
    #
    # An import is not enough for any of them — each is asked to DO the thing.
    # certifi in particular: the module imports fine while the .pem it points
    # at is absent, and the symptom is every outbound request dying with
    # [Errno 2] long after boot. That happened, on a real user's machine.
    if not failed:
        for label, probe, why in _lazy_resource_probes():
            try:
                ok, detail = probe()
            except Exception as exc:  # noqa: BLE001 — a failed probe is a failure
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            if not ok:
                failed.append((label, f"{why} ({detail})"))

    # Importable modules are not enough: every module here can load while the
    # window still comes up blank, because the SPA is DATA, not code. Assert
    # the assets the UI is actually served from.
    asset_errors: list[str] = []
    if getattr(sys, "frozen", False):
        root = pathlib.Path(getattr(sys, "_MEIPASS", ""))
        web = root / "arslan_web"
        if not (web / "index.html").is_file():
            asset_errors.append(f"{web}/index.html is missing — the UI cannot load")
        elif not (web / "assets").is_dir():
            asset_errors.append(
                f"{web}/assets is missing — index.html would load with no JS or CSS"
            )

        # Package DATA loaded at runtime via Path(__file__).parent. Missing
        # seeds is why a bundle once created zero of its six factory spawns
        # while answering /api/v1/health 200: every skill read as
        # "catalog-only (no method body yet)" because the SKILL.md files were
        # not in the bundle. collect_submodules does not collect these.
        for rel, why in (
            ("arslan/skills/bundled", "the bundled skills are missing"),
        ):
            d = root / rel
            if not d.is_dir() or not any(d.rglob("*")):
                asset_errors.append(f"{rel} is missing or empty — {why}")

    if failed or asset_errors:
        print("SELFTEST FAILED:", file=sys.stderr)
        for name, err in failed:
            print(f"  module {name}: {err}", file=sys.stderr)
        for err in asset_errors:
            print(f"  assets: {err}", file=sys.stderr)
        return 1
    print(
        f"SELFTEST OK ({len(required)} modules importable"
        + (", web assets present" if getattr(sys, "frozen", False) else "")
        + ")",
        flush=True,
    )
    return 0


def compute_selftest() -> int:
    """Exercise the frozen service's actual sandbox/export path with disposable data.

    Separate from --selftest: the pre-staging bundle has no compute runtime yet.
    No server is started and no existing application data is read or changed.
    """
    import asyncio
    import hashlib
    import json
    import tempfile

    if not getattr(sys, "frozen", False):
        print("compute selftest requires the packaged service", file=sys.stderr)
        return 1
    keys = ("HOME", "ARSLAN_DATA_DIR", "ARSLAN_DB_PATH", "ARSLAN_SECRET_KEY",
            "ARSLAN_SECRET_KEY_FILE", "ARSLAN_API_TOKEN", "ARSLAN_PACKAGED",
            "ARSLAN_SANDBOX_PYTHON", "ARSLAN_ALLOW_UNSANDBOXED_PY")
    previous = {key: os.environ.get(key) for key in keys}
    try:
        with tempfile.TemporaryDirectory(prefix="arslan-frozen-compute-") as temp:
            base = pathlib.Path(temp)
            home = base / "home"
            home.mkdir()
            canary = base / "outside-canary.txt"
            canary.write_text("unchanged")
            os.environ.update(HOME=str(home), ARSLAN_DATA_DIR=str(base / "data"),
                              ARSLAN_DB_PATH=str(base / "synthetic.db"),
                              ARSLAN_SECRET_KEY="packaged-selftest-only", ARSLAN_SECRET_KEY_FILE="",
                              ARSLAN_API_TOKEN="", ARSLAN_PACKAGED="1")
            os.environ.pop("ARSLAN_SANDBOX_PYTHON", None)
            os.environ.pop("ARSLAN_ALLOW_UNSANDBOXED_PY", None)
            from server.services import artifact_store, code_sandbox, execution_context

            code = f'''import errno, pathlib, socket
import numpy, pandas, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plot
frame = pandas.DataFrame({{"x": [1, 2, 3]}})
assert frame.x.sum() == 6
frame.to_csv("result.csv", index=False)
plot.plot(frame.x)
plot.savefig("chart.png")
for mode in ("r", "w"):
    try:
        with open({str(canary)!r}, mode):
            pass
    except OSError as error:
        assert error.errno in (errno.EPERM, errno.EACCES)
    else:
        raise AssertionError("outside file access was not denied")
try:
    with socket.socket() as sock:
        sock.settimeout(1)
        sock.connect(("127.0.0.1", 9))
except OSError as error:
    assert error.errno in (errno.EPERM, errno.EACCES)
else:
    raise AssertionError("network access was not denied")
print("COMPUTE_CANARY_OK")
'''
            with execution_context.bind_run(1):
                result = asyncio.run(code_sandbox.run_python(code, timeout_s=30))
            assert result.get("ok") and result.get("sandboxed") and result.get("network_isolated"), result.get("error")
            assert "COMPUTE_CANARY_OK" in result.get("stdout", ""), "canary did not complete"
            assert canary.read_text() == "unchanged", "outside canary was modified"
            artifacts = {item["title"]: item for item in result.get("artifacts", [])}
            assert {"result.csv", "chart.png"} <= artifacts.keys(), "exported artifacts missing"
            for item in artifacts.values():
                data = (artifact_store.root() / item["filename"]).read_bytes()
                assert hashlib.sha256(data).hexdigest() == item["sha256"], "artifact hash mismatch"
                if item["title"] == "result.csv":
                    assert data.replace(b"\r\n", b"\n") == b"x\n1\n2\n3\n", "CSV contents differ"
                elif item["title"] == "chart.png":
                    assert data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) > 100, "invalid PNG"
            print(json.dumps({"compute_selftest": "passed", "sandboxed": True,
                              "network_isolated": True, "durable_artifacts": len(artifacts)}))
            return 0
    except Exception as exc:  # noqa: BLE001 — a failed gate must never launch the app
        print(f"compute selftest failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def main() -> int:
    # #1214: first, before anything changes the environment or starts a process, in every mode: the secrets this
    # process was started with come off the block other processes read (the lifespan's call is then a no-op).
    from server import env_scrub
    env_scrub.scrub()
    arguments = sys.argv[1:]
    if arguments[:1] == ["--restore-offline"]:
        from server.services.recovery_cli import main as restore_offline
        return restore_offline(arguments[1:])
    if arguments == ["--read-document"]:           # started by this server itself, sandboxed (`document_reader`)
        from server.document_reader_entry import run as read_document
        return read_document()
    if arguments == ["--activation-trial"]:
        from server.activation_trial_entry import run as trial
        return trial(_sanitize_env)
    if arguments == ["--activation-control"]:
        from server.activation_control_entry import run as control
        return control(_sanitize_env)
    if arguments == ["--compute-selftest"]:
        return compute_selftest()
    if arguments == ["--selftest"]:
        return selftest()
    if arguments:
        print("ARSLAN_ERROR=invalid_arguments", flush=True)
        return 2

    _sanitize_env()
    # #1190: before the schema check opens SQLite (and an upgrade backup writes its snapshot): the server's temp in an
    # area every profile closes. A failure is a failed start, as the data profile's lock is.
    try:
        from server.services import server_temp
        server_temp.install()
    except OSError:
        print("ARSLAN_ERROR=data_profile_unavailable", flush=True)
        return 1

    from server.profile_paths import resolve_database
    from server.services.data_profile_lock import hold
    from contextlib import ExitStack

    # Keep ownership for the entire server run, not merely SQLite startup.
    # A second packaged backend or an offline restore must not use this profile.
    with ExitStack() as stack:
        try:
            stack.enter_context(hold(resolve_database()))
        except (ValueError, OSError) as exc:
            known = {"data_profile_in_use", "data_profile_recovery_required"}
            code = str(exc) if isinstance(exc, ValueError) and str(exc) in known else "data_profile_unavailable"
            print(f"ARSLAN_ERROR={code}", flush=True)
            return 1
        try:
            _check_profile_schema(resolve_database())
        except Exception as exc:
            # Closed protocol, no database paths, schema contents or traceback.
            code = (str(exc) if isinstance(exc, RuntimeError)
                    and str(exc) in {"database_schema_unsupported", "database_upgrade_backup_failed"}
                    else "data_profile_unavailable")
            print(f"ARSLAN_ERROR={code}", flush=True)
            return 1
        return _serve()


def _check_profile_schema(database: pathlib.Path) -> None:
    """Under profile ownership, before port announcement; fresh DBs stay absent."""
    if not database.exists():
        return
    import sqlite3
    from sqlalchemy import create_engine
    from server.db.migrations.runner import assert_supported_schema, prepare_upgrade_backup

    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(
        f"{database.absolute().as_uri()}?mode=ro", uri=True))
    try:
        with engine.connect() as connection:
            assert_supported_schema(connection)
            prepare_upgrade_backup(connection)
    finally:
        engine.dispose()


def _serve() -> int:
    port = int(os.environ.get("ARSLAN_PORT") or choose_port())

    # Announce BEFORE uvicorn.run(), which blocks. flush because stdout is a
    # pipe here (block-buffered), so without it the shell would wait for the
    # buffer to fill and the app would appear to hang on a blank window.
    print(f"{PORT_LINE_PREFIX}{port}", flush=True)

    import uvicorn
    import threading
    # Here, before the lifeline's thread: that one must not import beside the server's own start.
    from server.services.voice import own_server  # noqa: F401

    # 127.0.0.1, never 0.0.0.0: the API is unauthenticated to anything that
    # already has the token, and binding the wildcard would put a desktop
    # app's whole brain on the local network. server/main.py:85 warns about
    # exactly this combination.
    server = uvicorn.Server(uvicorn.Config(
        "server.main:app",
        host="127.0.0.1",
        port=port,
        log_level="info",
        # No reloader, no extra workers: one process, killed by the shell.
        workers=1,
    ))
    requested = threading.Event()
    early = threading.Event()
    watchdog = None

    def shutdown():
        nonlocal watchdog
        if not server.started:
            early.set()
        requested.set()
        server.should_exit = True
        watchdog = threading.Timer(10, lambda: os._exit(1))
        watchdog.daemon = True
        watchdog.start()

    _die_when_the_shell_does(on_shutdown=shutdown)
    try:
        server.run()
        if requested.is_set():
            from server.main import app
            complete = (not early.is_set() and server.started
                        and not server.lifespan.shutdown_failed
                        and getattr(app.state, "shutdown_complete", False))
            if complete:
                print("ARSLAN_STOPPED=1", flush=True)
            return 0 if complete else 1
        return 0
    finally:
        if watchdog is not None:
            watchdog.cancel()


if __name__ == "__main__":
    sys.exit(main())
