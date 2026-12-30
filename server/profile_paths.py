"""Pure profile path and app version resolution, safe before configuration/secret bootstrap."""
import os
from pathlib import Path
import sys


def default_data_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "Arslan"


def spelled_data_dir() -> Path:
    """The data folder as it was set, a link in it not resolved."""
    raw = os.environ.get("ARSLAN_DATA_DIR")
    directory = Path(raw) if raw else default_data_dir()
    return Path(os.path.expandvars(os.path.expanduser(str(directory))))


def resolve_data_dir() -> Path:
    return spelled_data_dir().resolve()


def resolve_database() -> Path:
    return Path(os.environ.get("ARSLAN_DB_PATH", str(resolve_data_dir() / "arslan.db")))


def app_version(root: Path = Path(__file__).resolve().parent.parent) -> str:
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
    conf = root / "desktop" / "src-tauri" / "tauri.conf.json"
    try:
        import json
        return str(json.loads(conf.read_text())["version"]) + "-dev"
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"
