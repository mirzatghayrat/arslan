"""Conservative endpoint locality, shared by memory policy and HTTP transport."""
from ipaddress import ip_address
from urllib.parse import urlsplit


def loopback_endpoint(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password or not parsed.hostname:
            return False
        if parsed.hostname.lower() == "localhost":
            return True
        return ip_address(parsed.hostname).is_loopback
    except ValueError:
        return False


def local_model(provider: str, base_url: str = "") -> bool:
    # A custom proxy on localhost may forward to a cloud model. Only the explicit
    # Ollama connection type is eligible; remote/LAN Ollama is not "local".
    return provider.casefold() == "ollama" and loopback_endpoint(base_url or "http://localhost:11434/v1")


# #1266 review: the loopback ports Arslan talks to on this Mac: a model (an Ollama or LM Studio), a remote MCP server's
# URL, a self-hosted search (SearXNG). An online
# sandboxed command may listen (Claude Code's `allowLocalBinding`), and macOS lets a listener take a port another
# program holds: with SO_REUSEADDR on a specific address over a wildcard holder, or on `::1` when the holder is on
# `127.0.0.1` only and the client names `localhost` (it tries `::1` first). On these ports it would get every
# conversation's prompts and answer as the model (or a tool's arguments and headers, or every search), so every sandbox
# profile started after the port is known refuses binds on them
# (`sandbox_profile.default_deny_profile`, `bind_closed`). Only ever grows for the life of the server: a port that
# stopped being a model endpoint stays closed to binds until the next start.
_LOCAL_PORTS: set[int] = set()
_DEFAULT_PORTS = {"http": 80, "https": 443}


def loopback_port(url: str) -> int | None:
    """The port of a loopback http(s) endpoint, or None when the URL isn't one."""
    if not loopback_endpoint(url):
        return None
    try:
        parsed = urlsplit(url)
        return parsed.port or _DEFAULT_PORTS[parsed.scheme]
    except ValueError:
        return None


def note_local_endpoint(url: str) -> None:
    """Record an endpoint Arslan connects to: a loopback one's port is closed to sandboxed binds from now on (in the
    profiles built from now on: a process already running keeps its own)."""
    port = loopback_port(url or "")
    if port is not None:
        _LOCAL_PORTS.add(port)


def local_ports() -> tuple[int, ...]:
    return tuple(sorted(_LOCAL_PORTS))
