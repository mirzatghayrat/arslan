"""E16 (v0.1.66): a tool cache in the work folder no longer stops every later command.

The measured chain (bench E16, Sonnet r2/r3): `uvx` stops in the sandbox on `~/.local/share/uv/tools` (a lock file it
makes even for a one-off run); the model moves uv's folders into the work folder; uv's cache holds an empty `.git`
file (`sdists-v9/.git`, which stops git looking further up); git_config_guard read that as a repository git couldn't
answer for, and refused every command after it, `echo hello` included.

- the walk skips an empty regular `.git` file (git refuses it, so nothing runs through it); a `.git` file with any
  content, or a link, is still a repository to check, and one a command writes into is found after it;
- the commands sandbox points uv's and pipx's tool folders into the commands cache (`TOOL_ENV`), and a command's own
  assignment still wins; capability servers keep theirs (`CACHE_ENV` unchanged).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, git_config_guard, run_temp, terminal_exec

STAND_IN = "zz-stand-in-word"
seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                              reason="git is asked in seatbelt, which is macOS-only")


def _git(folder: Path, *args: str) -> None:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TEMPLATE_DIR": ""}
    ran = subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr


def _uv_cache(ws: Path, marker: bytes = b"") -> Path:
    """uv's cache as it leaves it (the parts the walk sees): `sdists-v9/.git` (empty) and `.gitignore`."""
    sdists = ws / ".uv-cache" / "sdists-v9"
    sdists.mkdir(parents=True)
    (sdists / ".git").write_bytes(marker)
    (sdists / ".gitignore").write_bytes(b"")
    (ws / ".uv-cache" / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
    return sdists / ".git"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(git_config_guard, "QUARANTINE", tmp_path / "quarantine")
    monkeypatch.setattr(git_config_guard, "UNRESOLVED", {})
    folder = tmp_path / "ws"
    folder.mkdir()
    return Path(os.path.realpath(folder))


# ── the walk ─────────────────────────────────────────────────────────────────

def test_an_empty_git_file_is_not_a_repository(ws):
    _uv_cache(ws)
    assert git_config_guard._walk(ws)[1] == []


@pytest.mark.parametrize("content", [b"\n", b"x", b"gitdir: elsewhere\n"])
def test_a_git_file_with_any_content_is_still_a_repository(ws, content):
    marker = _uv_cache(ws, content)
    assert git_config_guard._walk(ws)[1] == [marker]


def test_a_link_to_an_empty_file_is_still_a_repository(ws, tmp_path):
    (tmp_path / "empty").write_bytes(b"")
    (ws / "r").mkdir()
    (ws / "r" / ".git").symlink_to(tmp_path / "empty")
    assert git_config_guard._walk(ws)[1] == [ws / "r" / ".git"]


def test_an_empty_entry_that_is_not_a_regular_file_is_still_a_repository(ws):
    """A FIFO named `.git` is size 0 too: it is checked as before, not skipped."""
    (ws / "r").mkdir()
    os.mkfifo(ws / "r" / ".git")
    assert git_config_guard._walk(ws)[1] == [ws / "r" / ".git"]


def test_an_empty_git_file_with_a_second_name_is_still_a_repository(ws, tmp_path):
    """#1105 review: a hard link elsewhere could be written through after the check; one name only is skipped."""
    marker = _uv_cache(ws)
    os.link(marker, tmp_path / "zz-other-name")
    assert git_config_guard._walk(ws)[1] == [marker]


def test_an_entry_it_cant_stat_is_still_a_repository(ws, monkeypatch):
    class Entry:
        def stat(self, follow_symlinks=True):
            raise PermissionError(1, "Operation not permitted")
    assert git_config_guard._stopper(Entry()) is False


def test_git_refuses_an_empty_git_file_there_and_below(ws):
    """The premise, measured with git itself: an empty `.git` file is "invalid gitfile format", not a repository."""
    marker = _uv_cache(ws)
    (marker.parent / "below").mkdir()
    for where in (marker.parent, marker.parent / "below"):
        ran = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=where, capture_output=True, text=True,
                             env={"PATH": "/usr/bin:/bin", "HOME": str(ws), "GIT_CONFIG_NOSYSTEM": "1"}, timeout=60)
        assert ran.returncode == 128 and "invalid gitfile format" in ran.stderr


@pytest.mark.macos
@seatbelt
def test_snapshot_beside_a_repository_is_complete(ws):
    _git(ws, "init", "-q")
    _uv_cache(ws)
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    assert list(saved.repos) == [ws / ".git"] and git_config_guard.incomplete(saved) == {}


@pytest.mark.macos
@seatbelt
def test_an_empty_git_file_a_command_points_outside_is_renamed_aside(ws, tmp_path):
    """Written into during the command, it is a new `.git` after it, checked as one."""
    marker = _uv_cache(ws)
    saved = git_config_guard.snapshot(ws, grant=False, view=True)
    outside = tmp_path / f"{STAND_IN}.git"
    outside.mkdir()
    _git(outside, "init", "-q", "--bare")
    marker.write_text(f"gitdir: {outside}\n")
    outcome = git_config_guard.restore(saved)
    assert outcome.aside == [os.path.join(".uv-cache", "sdists-v9", ".git")] and not marker.exists()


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
        assert result["ok"] and result.get("code") != "git_unchecked", result


@pytest.mark.macos
@seatbelt
async def test_a_git_file_git_cannot_read_is_still_unchecked_and_fenced(ws):
    """The control: only the empty file is skipped; one with content git refuses is still unchecked, so the command
    runs fenced from it (v0.1.66 P1): it can't rewrite it."""
    marker = _uv_cache(ws, b"x")
    result = await _run('echo hello; printf "gitdir: y" > .uv-cache/sdists-v9/.git', ws)
    assert result["stdout"].strip() == "hello" and marker.read_bytes() == b"x"
    assert "couldn't write there" in result["git_config_note"] and "sdists-v9" in result["git_config_note"]


@pytest.mark.macos
@seatbelt
async def test_the_tool_folders_point_into_the_commands_cache_and_an_assignment_wins(ws):
    cache = run_temp.cache("commands")
    shown = await _run('printf "%s\\n" "$UV_TOOL_DIR" "$UV_TOOL_BIN_DIR" "$PIPX_HOME" "$PIPX_BIN_DIR" "$PIPX_MAN_DIR"', ws)
    assert shown["ok"], shown
    assert shown["stdout"].split() == [str(cache / name.lower()) for name in command_sandbox.TOOL_ENV]
    own = await _run('UV_TOOL_DIR=./tools printf "%s\\n" "$UV_TOOL_DIR"; UV_TOOL_DIR=./tools sh -c \'echo "$UV_TOOL_DIR"\'', ws)
    assert own["stdout"].split()[-1] == "./tools"


def test_tool_environment_and_capability_servers_keep_their_own():
    assert command_sandbox.tool_environment(Path("/c")) == {
        "UV_TOOL_DIR": "/c/uv_tool_dir", "UV_TOOL_BIN_DIR": "/c/uv_tool_bin_dir", "PIPX_HOME": "/c/pipx_home",
        "PIPX_BIN_DIR": "/c/pipx_bin_dir", "PIPX_MAN_DIR": "/c/pipx_man_dir"}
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
