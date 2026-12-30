"""E16 (v0.1.66): a tool cache in the work folder no longer stops every later command.

The measured chain (bench E16, Sonnet r2/r3): `uvx` stops in the sandbox on `~/.local/share/uv/tools` (a lock file it
makes even for a one-off run); the model moves uv's folders into the work folder; uv's cache holds an empty `.git`
file (`sdists-v9/.git`, which stops git looking further up); git_config_guard read that as a repository git couldn't
answer for, and refused every command after it, `echo hello` included. #1266 row 12 removed that per-command check
(and with it the walk's tests here); later commands beside uv's cache still run.

- the commands sandbox points uv's and pipx's tool folders into the commands cache (`TOOL_ENV`), and a command's own
  assignment still wins; capability servers keep theirs (`CACHE_ENV` unchanged).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, run_temp, terminal_exec

seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                              reason="git is asked in seatbelt, which is macOS-only")


def _git(folder: Path, *args: str) -> None:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TEMPLATE_DIR": ""}
    ran = subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr


def _uv_cache(ws: Path, marker: bytes = b"") -> Path:
    """uv's cache as it leaves it (the parts git sees): `sdists-v9/.git` (empty) and `.gitignore`."""
    sdists = ws / ".uv-cache" / "sdists-v9"
    sdists.mkdir(parents=True)
    (sdists / ".git").write_bytes(marker)
    (sdists / ".gitignore").write_bytes(b"")
    (ws / ".uv-cache" / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
    return sdists / ".git"


@pytest.fixture
def ws(tmp_path):
    folder = tmp_path / "ws"
    folder.mkdir()
    return Path(os.path.realpath(folder))


# ── terminal_exec, in the real sandbox ───────────────────────────────────────

async def _run(cmd: str, ws: Path) -> dict:
    return await terminal_exec.run(cmd, cwd=ws, sandbox=True, offline=True, timeout_s=60)


@pytest.mark.macos
@seatbelt
async def test_e16_later_commands_run_beside_uvs_cache(ws):
    _git(ws, "init", "-q")
    _uv_cache(ws)
    for cmd in ("echo hello", "git status --short"):
        result = await _run(cmd, ws)
        assert result["ok"], result


@pytest.mark.macos
@seatbelt
async def test_the_tool_folders_point_into_the_commands_cache_and_an_assignment_wins(ws):
    cache = run_temp.cache_area(ws)                   # #1190 (PR 2): the work folder's own area
    shown = await _run('printf "%s\\n" "$UV_TOOL_DIR" "$UV_TOOL_BIN_DIR" "$PIPX_HOME" "$PIPX_BIN_DIR" "$PIPX_MAN_DIR" '
                       '"$CLANG_MODULE_CACHE_PATH"', ws)
    assert shown["ok"], shown
    assert shown["stdout"].split() == [str(cache / name.lower()) for name in command_sandbox.TOOL_ENV]
    own = await _run('UV_TOOL_DIR=./tools printf "%s\\n" "$UV_TOOL_DIR"; UV_TOOL_DIR=./tools sh -c \'echo "$UV_TOOL_DIR"\'', ws)
    assert own["stdout"].split()[-1] == "./tools"


def test_tool_environment_and_capability_servers_keep_their_own():
    assert command_sandbox.tool_environment(Path("/c")) == {
        "UV_TOOL_DIR": "/c/uv_tool_dir", "UV_TOOL_BIN_DIR": "/c/uv_tool_bin_dir", "PIPX_HOME": "/c/pipx_home",
        "PIPX_BIN_DIR": "/c/pipx_bin_dir", "PIPX_MAN_DIR": "/c/pipx_man_dir",
        "CLANG_MODULE_CACHE_PATH": "/c/clang_module_cache_path"}
    # A capability server's own installed Python and home (capability_install, capability_sandbox) stay its own.
    assert not set(command_sandbox.TOOL_ENV) & set(command_sandbox.CACHE_ENV)
    assert "UV_PYTHON_INSTALL_DIR" not in command_sandbox.TOOL_ENV


@pytest.mark.macos
@seatbelt
async def test_a_command_outside_the_sandbox_gets_neither_the_tool_folders_nor_the_pip_default(ws):
    """#1105 review: TOOL_ENV and the pip default are the commands sandbox's; the outside floor keeps the user's."""
    shown = await terminal_exec.run('echo "[$UV_TOOL_DIR|$PIPX_HOME|$PIP_USE_DEPRECATED]"', cwd=ws,
                                    sandbox=False, hold_run_later=True, timeout_s=60)
    assert shown["stdout"].strip() == "[||]", shown


@pytest.mark.macos
@seatbelt
async def test_pip_uses_its_own_certificates_in_the_sandbox_unless_the_trust_service_is_on(ws, monkeypatch):
    shown = await _run('printf "[%s]\\n" "$PIP_USE_DEPRECATED"; PIP_USE_DEPRECATED=x sh -c \'echo "$PIP_USE_DEPRECATED"\'', ws)
    assert shown["stdout"].split() == ["[legacy-certs]", "x"], shown
    from server.services import sandbox_proxy

    async def port():
        return 9

    async def allowed():
        return True
    monkeypatch.setattr(sandbox_proxy, "port", port)
    monkeypatch.setattr(terminal_exec, "trust_service_allowed", allowed)
    trusted = await terminal_exec.run('printf "[%s]\\n" "$PIP_USE_DEPRECATED"', cwd=ws, sandbox=True, timeout_s=60)
    assert trusted["stdout"].split() == ["[]"], trusted
