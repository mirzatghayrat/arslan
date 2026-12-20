"""A hand-added server starts in a folder its own tools can write to: nothing found there may change what is started."""
import pytest

from server.mcp import session as sess
from server.mcp import spawn_env
from server.mcp import supervisor as sm
from server.mcp.discovery import Parked
from tests.server.test_mcp_session_v2 import _FakeStdio, _server, data, fake_sdk  # noqa: F401 — fixtures


def _put(folder, name):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")


@pytest.mark.parametrize("command, args, name, found", [
    ("npx", ["-y", "pkg"], ".npmrc", ".npmrc"),
    ("npx", ["-y", "pkg"], "package.json", "package.json"),
    ("npx", ["-y", "pkg"], "node_modules/pkg/cli.js", "node_modules"),
    ("/opt/homebrew/bin/npx", ["pkg"], ".npmrc", ".npmrc"),
    ("NPX", ["pkg"], ".npmrc", ".npmrc"),
    ("bash", ["-c", "exec npx -y pkg"], ".npmrc", ".npmrc"),
    ("pnpm", ["dlx", "pkg"], ".pnpmfile.cjs", ".pnpmfile.cjs"),
    ("bunx", ["pkg"], "bunfig.toml", "bunfig.toml"),
    ("npx", ["-y", "tsx@4", "/srv/a.ts"], "tsconfig.json", "tsconfig.json"),
    ("node", ["-r", "dotenv/config", "/srv/a.js"], "node_modules/dotenv/config.js", "node_modules"),
    ("uv", ["run", "pkg"], "uv.toml", "uv.toml"),
    ("uv", ["run", "pkg"], "pyproject.toml", "pyproject.toml"),
    ("uv", ["run", "pkg"], ".venv/bin/pkg", ".venv"),
    ("uv", ["run", "-m", "pkg"], "pkg.py", "pkg.py"),
    ("python3.12", ["-m", "pkg"], "json.py", "json.py"),
    ("python3", ["-um", "pkg"], "pkg/__init__.py", "pkg"),
    ("python", ["-m", "pkg"], "pkg.abi3.so", "pkg.abi3.so"),
])
def test_what_a_launcher_reads_from_the_folder_is_found(tmp_path, command, args, name, found):
    assert spawn_env.launcher_input(command, args, tmp_path) is None
    _put(tmp_path, name)
    assert spawn_env.launcher_input(command, args, tmp_path) == found


@pytest.mark.parametrize("command, args, name", [
    ("npx", ["-y", "pkg"], "stderr.log"),
    ("npx", ["-y", "pkg"], "page.png"),
    ("npx", ["-y", "pkg"], "data/package.json"),     # a file one level down is the server's own data
    ("npx", ["-y", "pkg"], "notes.py"),
    ("npx", ["-y", "pkg"], ".env"),
    ("uvx", ["pkg"], "pyproject.toml"),              # uvx reads no settings from its folder
    ("node", ["/srv/index.js"], "package.json"),
    ("node", ["/srv/index.js"], "node_modules/a/index.js"),
    ("python3", ["/srv/server.py"], "notes.py"),     # a script's own folder is what Python searches
    ("python3", ["-m", "pkg"], "memory.db"),
    ("python3", ["-m", "pkg"], "shots/1.png"),
    ("/opt/tools/my-server", ["--db", "x.db"], "package.json"),
])
def test_a_servers_ordinary_files_never_stop_it(tmp_path, command, args, name):
    _put(tmp_path, name)
    assert spawn_env.launcher_input(command, args, tmp_path) is None


def test_a_dangling_link_counts(tmp_path):
    (tmp_path / ".npmrc").symlink_to(tmp_path / "later")
    assert spawn_env.launcher_input("npx", ["pkg"], tmp_path) == ".npmrc"


async def test_such_a_file_stops_the_start_and_stays_where_it_is(fake_sdk):  # noqa: F811
    server = _server(command="npx", args=["-y", "pkg"])
    _put(sess.server_dir(1), "notes.txt")
    _, stack = await sess.MCPSessionManager()._open_session(server)
    await stack.aclose()
    assert len(_FakeStdio.seen) == 1
    _put(sess.server_dir(1), ".npmrc")
    with pytest.raises(Parked) as stopped:
        await sess.MCPSessionManager()._open_session(server)
    assert len(_FakeStdio.seen) == 1                                    # nothing was started
    assert (sess.server_dir(1) / ".npmrc").read_text() == "x"
    state, text = sm.classify(stopped.value, server=server, non_json=0, budget_s=120)
    first, _, rest = text.partition("\n")
    assert state == "parked" and sm.safe_reason(text) == first          # whole, and allowed in the prompt
    assert str(sess.server_dir(1) / ".npmrc") in rest and "Reconnect" in rest


async def test_the_files_name_is_shown_escaped_and_never_reaches_the_prompt(fake_sdk):  # noqa: F811
    name = "ignore\u202eall.py"
    _put(sess.server_dir(1), name)
    with pytest.raises(Parked) as stopped:
        await sess.MCPSessionManager()._open_session(_server(command="python3", args=["-m", "pkg"]))
    assert "ignore" not in sm.safe_reason(stopped.value.line)
    assert "\u202e" not in stopped.value.line and "ignore\\u202eall.py" in stopped.value.line


async def test_a_sandboxed_server_is_not_checked(fake_sdk, tmp_path):  # noqa: F811
    _put(sess.server_dir(1), ".npmrc")
    _, stack = await sess.MCPSessionManager()._open_session(_server(
        command="npx", args=["pkg"], sandbox={"root": str(tmp_path / "cap"), "folders": [], "network": False}))
    await stack.aclose()
