"""Server configuration sourced from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from server import secret_bootstrap
from server.profile_paths import default_data_dir, resolve_data_dir


def _default_data_dir() -> Path:
    """Per-platform application-data directory used when ``ARSLAN_DATA_DIR`` is unset.

    The old default was the CWD-relative ``Path("data")``, so the SQLite "brain"
    resolved against whatever directory uvicorn was launched from. A stranger who
    packaged the app and launched it elsewhere silently got a fresh empty DB and
    thought their data was lost. Anchoring the default to a stable OS location keeps
    ONE brain regardless of the launch directory:

      • macOS   -> ``~/Library/Application Support/Arslan``
      • Windows -> ``%APPDATA%/Arslan`` (fallback ``~/AppData/Roaming/Arslan``)
      • Linux/* -> ``${XDG_DATA_HOME:-~/.local/share}/Arslan``

    Pure/side-effect-free: it only *computes* the path (no mkdir); the directory is
    created at boot in ``server.main`` like before.
    """
    return default_data_dir()


def _resolve_data_dir() -> Path:
    """Resolve the root data dir from the environment — the SINGLE resolver.

    UNSET ``ARSLAN_DATA_DIR`` -> the stable per-platform app-data dir. SET (incl. the
    dev flow's ``"data"``) -> honored verbatim, only expanded (``~``/``$VAR``) and
    resolved to an absolute path. Both ``load_settings`` (the boot-time singleton) and
    the live :func:`data_dir` accessor call this, so there is never a divergent
    CWD-relative ``"data"`` default that could split the brain from the subsystems'
    files (skill_scripts / artifacts / sandbox_env / shell workspace).
    """
    return resolve_data_dir()


def _app_version() -> str:
    """The version this backend reports (D2, 0.1.55).

    The packaged app passes its own bundle version (``ARSLAN_APP_VERSION``, set by
    the desktop shell from tauri.conf.json at build time), so the sidecar can never
    disagree with the app around it. A source checkout has no bundle: it reports the
    last released version from tauri.conf.json with ``-dev``, which is the honest
    answer for "work after that release". Before 0.1.55 this was a hard-coded
    "0.1.0", and Arslan told users it was an old version.
    """
    explicit = os.environ.get("ARSLAN_APP_VERSION", "").strip()
    if explicit:
        return explicit
    conf = Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "tauri.conf.json"
    try:
        import json
        return str(json.loads(conf.read_text())["version"]) + "-dev"
    except (OSError, ValueError, KeyError):
        return "unknown"


def data_dir() -> Path:
    """Live-resolved root data dir for subsystems (skill_scripts, artifacts, …).

    Reads the environment at call time via the SAME resolver as the boot-time
    ``settings.data_dir`` (see :func:`_resolve_data_dir`). Subsystems call this instead
    of re-reading ``os.environ.get("ARSLAN_DATA_DIR", "data")`` so every one of them
    shares ONE root. In a real deployment (env fixed at boot) it is identical to
    ``settings.data_dir``; the live read keeps reload-free test env mutation valid.
    """
    return _resolve_data_dir()


@dataclass(frozen=True)
class Settings:
    """Immutable server settings read once from the environment."""

    api_token: str
    secret_key: str
    db_path: str
    spawns_dir: Path
    # Root data directory (ARSLAN_DATA_DIR). Holds the SQLite db, spawns, and the
    # bootstrapped access-token file (see server.token_bootstrap). Kept explicit so
    # the token bootstrap doesn't have to re-derive it from db_path.
    data_dir: Path = Path("data")
    static_dir: str = ""
    app_version: str = "unknown"
    attach_extract_char_limit: int = 40000   # D9 (v0.1.63): was 12,000
    # The desktop app's server (ARSLAN_PACKAGED, set by packaging/server_entry.py): auth is enforced, a
    # missing secret refuses boot, no cross-origin, no Origin-less WebSocket, no test routes. 0.1.63 C11:
    # this replaced ARSLAN_ENV=prod, which only the deleted Docker image used; the desktop app is the
    # one supported way to run Arslan outside a dev checkout.
    packaged: bool = False
    # Advisory default bind host. The *true* bind is decided by the launcher's
    # `uvicorn --host`; this value only feeds launch scripts/docs and the
    # startup bind advisory — the app cannot force it.
    bind_host: str = "127.0.0.1"
    # Host/Origin trust policy (S1 OSS safety). `allowed_hosts` feeds Starlette's
    # TrustedHostMiddleware (rejects foreign `Host:` headers → DNS-rebinding);
    # `allowed_origins` feeds CORSMiddleware + the WS Origin check. Defaults are
    # localhost-only (+ test-harness hosts / the vite :5173 dev origin; no origin when packaged);
    # in dev, ARSLAN_ALLOWED_HOSTS / ARSLAN_ALLOWED_ORIGINS replace them, and the desktop app ignores
    # both. See load_settings + server.security.
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")
    allowed_origins: tuple[str, ...] = ()

    @property
    def db_url(self) -> str:
        """Async SQLAlchemy URL for the SQLite database."""
        return f"sqlite+aiosqlite:///{self.db_path}"


def _no_wildcard(variable: str, values: tuple[str, ...]) -> tuple[str, ...]:
    """An entry carrying `*` would hand the Host check or CORS to every host or origin; the server
    refuses to start instead of binding wide open (C11b, #338 review F5). Any `*` counts, not only a
    bare one: server.security strips `:port`, so `*:8000` and `*:*` would become `*`, and `*.` matches
    every name that ends in a dot (C11b review 4). Only a dev run reads these variables; a dev bind
    names each host in full."""
    for value in values:
        if "*" in value:
            raise ValueError(f"{variable} must name each host or origin in full; '*' is not accepted (got {value!r})")
    return values


def norm_origin(origin: str) -> str:
    """An origin as it is compared everywhere (here and in server.security): trimmed, no trailing `/`, lower case."""
    return origin.strip().rstrip("/").lower()


def _no_null_origin(values: tuple[str, ...]) -> tuple[str, ...]:
    """`null` is the Origin a sandboxed iframe, a `data:` page or a file sends, so any site can produce it;
    allowing it would open CORS and the WebSocket to every one of them (follow-up to the C11b re-check). Compared
    as server.security compares origins, so `null/` is refused too (#402 review 3)."""
    for value in values:
        if norm_origin(value) == "null":
            raise ValueError(f"ARSLAN_ALLOWED_ORIGINS must name each origin in full; 'null' is not accepted (got {value!r})")
    return values


def load_settings() -> Settings:
    """Build a Settings instance from current environment variables."""
    # Root data dir. UNSET -> stable per-platform app-data dir (so a stranger keeps
    # ONE brain regardless of the launch directory). SET (incl. the dev flow's
    # "data") -> honored verbatim; only expanded (~/$VAR) and resolved to an
    # absolute path for stable file I/O + a meaningful boot log — never relocated.
    # Shares one resolver with the live ``data_dir()`` accessor the subsystems use.
    data_dir = _resolve_data_dir()
    db_path = os.environ.get("ARSLAN_DB_PATH", str(data_dir / "arslan.db"))
    packaged = os.environ.get("ARSLAN_PACKAGED", "").strip().lower() in {"1", "true", "yes", "on"}
    # The desktop app keeps spawns in its data dir whatever its environment says (0.1.63, after #364).
    spawns_dir = (data_dir / "spawns" if packaged
                  else Path(os.environ.get("ARSLAN_SPAWNS_DIR", str(data_dir / "spawns"))))
    # Packaged, the frozen entry has set this to the bundle's own web folder and nothing else.
    static_dir = os.environ.get("ARSLAN_STATIC_DIR", str(Path(__file__).parent / "static"))

    # Trusted Host headers (Starlette matches on hostname only; ':port' forms are
    # normalised away in server.security). The desktop app's server trusts localhost only and
    # ignores ARSLAN_ALLOWED_HOSTS: it inherits whatever environment launched it, and a value
    # left in a shell must not widen it (cloud audit on C11). In dev, ARSLAN_ALLOWED_HOSTS
    # (comma-separated) replaces the default: localhost, plus the test harness hosts (the
    # Starlette TestClient uses 'testserver'; the httpx ASGI suites use 'test' / 't'). None of
    # these are publicly registrable, so they add no DNS-rebinding surface; a foreign Host is rejected.
    hosts_raw = os.environ.get("ARSLAN_ALLOWED_HOSTS", "").strip()
    if packaged:
        allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")   # no test-harness host either (C11 review F1)
    elif hosts_raw:
        allowed_hosts = _no_wildcard("ARSLAN_ALLOWED_HOSTS",
                                     tuple(h.strip() for h in hosts_raw.split(",") if h.strip()))
    else:
        allowed_hosts = ("localhost", "127.0.0.1", "testserver", "test", "t")

    # Cross-origin allowlist for CORS + the WS Origin check. The desktop app's server allows
    # none and ignores ARSLAN_ALLOWED_ORIGINS (only genuine same-origin gets through: its own
    # page). In dev, ARSLAN_ALLOWED_ORIGINS (comma-separated) replaces the default, the vite dev server.
    origins_raw = os.environ.get("ARSLAN_ALLOWED_ORIGINS", "").strip()
    if packaged:
        allowed_origins: tuple[str, ...] = ()     # the app's own page is same-origin; nothing else may call it
    elif origins_raw:
        allowed_origins = _no_null_origin(_no_wildcard("ARSLAN_ALLOWED_ORIGINS",
                                                       tuple(o.strip() for o in origins_raw.split(",") if o.strip())))
    else:
        allowed_origins = ("http://localhost:5173", "http://127.0.0.1:5173")

    # Effective secret: explicit ARSLAN_SECRET_KEY > persisted file > first-boot
    # auto-generation. See server.secret_bootstrap.
    # #1214: server code started by a server that took these off its environment refuses rather than run with no key
    # or with another one (`env_scrub.refuse_if_scrubbed`).
    from server import env_scrub
    env_scrub.refuse_if_scrubbed("ARSLAN_SECRET_KEY")
    env_scrub.refuse_if_scrubbed("ARSLAN_API_TOKEN")
    secret_key = secret_bootstrap.bootstrap_secret_key(
        explicit=os.environ.get("ARSLAN_SECRET_KEY", ""),
        data_dir=data_dir,
    )

    return Settings(
        api_token=os.environ.get("ARSLAN_API_TOKEN", ""),
        secret_key=secret_key,
        db_path=db_path,
        spawns_dir=spawns_dir,
        data_dir=data_dir,
        static_dir=static_dir,
        app_version=_app_version(),
        attach_extract_char_limit=int(os.environ.get("ARSLAN_ATTACH_CHAR_LIMIT", "40000")),
        packaged=packaged,
        bind_host=os.environ.get("ARSLAN_BIND_HOST", "127.0.0.1"),
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )


# Module-level singleton used by the app and dependencies.
settings = load_settings()
