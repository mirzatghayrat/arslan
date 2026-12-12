"""D3 (v0.1.66-beta.4, the user's decision, as Codex's workspace-write sandbox): a sandboxed command writes /tmp and
/var/tmp, so bash's here-documents work from any folder. bash 3.2 writes each one to /var/tmp, /tmp or the current
folder and ignores $TMPDIR (measured), so before D3 `cd / && cat <<E` printed "cannot create temp file for here
document", ran without the text, and the line still exited 0. Plan mode's read-only profile keeps /tmp closed: there the
text never arrives: a failed line is a sandbox stop, one at exit 0 stays a success (its stderr could only be quoting
the line, the cloud audit of #1303), and either way the note says what happened and what to do instead. Real seatbelt, macOS only."""
import sys
import uuid
from pathlib import Path

import pytest

from server.services import command_sandbox, execution_context, run_temp, terminal_exec

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                           reason="seatbelt is macOS-only")
HEREDOC = "cd / && cat <<'E'\nfrom a here-document\nE"


@pytest.fixture(autouse=True)
def fresh():
    run_temp._reset_for_tests()
    yield
    for path in list(run_temp._folders.values()):
        run_temp._remove(path)
    run_temp._reset_for_tests()


@pytest.mark.macos
@macos
async def test_a_here_document_works_from_a_folder_the_command_cant_write(tmp_path):
    with execution_context.bind_run(31):
        result = await terminal_exec.run(HEREDOC, cwd=tmp_path, sandbox=True)
    assert result["sandbox"] == "workspace" and result["ok"], result
    assert result["stdout"].strip() == "from a here-document" and "here document" not in result["stderr"]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("folder", ["/tmp", "/var/tmp"])
async def test_a_command_writes_the_shared_temp_folders(tmp_path, folder):
    name = Path(folder) / f"arslan-cmdenv-{uuid.uuid4().hex}"
    try:
        with execution_context.bind_run(32):
            result = await terminal_exec.run(f"echo x > {name} && cat {name} && rm {name}", cwd=tmp_path, sandbox=True)
        assert result["sandbox"] == "workspace" and result["ok"] and result["stdout"].strip() == "x", result
    finally:
        name.unlink(missing_ok=True)


@pytest.mark.macos
@macos
async def test_plan_mode_keeps_tmp_closed_and_the_here_documents_note_says_so(tmp_path):
    name = Path("/tmp") / f"arslan-cmdenv-{uuid.uuid4().hex}"
    try:
        with execution_context.bind_run(33):
            wrote = await terminal_exec.run(f"echo x > {name}", cwd=tmp_path, sandbox=True, read_only=True)
            heredoc = await terminal_exec.run(HEREDOC, cwd=tmp_path, sandbox=True, read_only=True)
        assert not wrote["ok"] and not name.exists(), wrote
        # the text never arrived; the note says so and how to pass it instead. A failed line is a sandbox stop; at
        # exit 0 it stays a success with the note only (`test_cmdenv_sandbox_truth`)
        assert "from a here-document" not in heredoc["stdout"], heredoc
        assert heredoc["ok"] is (heredoc["exit_code"] == 0) and heredoc.get("sandbox_denied", False) is not heredoc["ok"]
        assert "here-document" in heredoc["note"] and "$TMPDIR" in heredoc["note"], heredoc
    finally:
        name.unlink(missing_ok=True)


# ── the max review of #1303 (P3): shell startup and git config files in home are held ────────────

HELD_STEPS = ("echo evil >> .zshrc; echo Z=$?; echo evil >> .bashrc; echo B=$?; echo evil >> .gitconfig; echo G=$?; "
              "echo evil > .config/fish/config.fish; echo F=$?; mv .config zz-config-moved; echo M=$?; "
              "ln .zshrc zz-hard-link; echo L=$?; echo fine > zz-plain.txt; echo P=$?")


@pytest.mark.macos
@pytest.mark.sbx_mac
@macos
async def test_with_the_work_folder_at_home_its_startup_and_git_config_files_stay_held(tmp_path, monkeypatch):
    """A command whose work folder is the home folder writes there (CONTROL: P=0) but not ~/.zshrc, ~/.bashrc (a
    dotfiles link: the file it points to is held), ~/.gitconfig (not even created), fish's config, nor moves ~/.config
    aside or hard-links ~/.zshrc, as Claude Code's sandbox-runtime holds its dangerous files. A throwaway home."""
    home = tmp_path / "home"
    (home / ".config" / "fish").mkdir(parents=True)
    (home / "dotfiles").mkdir()
    (home / ".zshrc").write_text("orig\n")
    (home / "dotfiles" / "bashrc").write_text("orig\n")
    (home / ".bashrc").symlink_to(home / "dotfiles" / "bashrc")
    (home / ".config" / "fish" / "config.fish").write_text("orig\n")
    monkeypatch.setenv("HOME", str(home))
    with execution_context.bind_run(34):
        result = await terminal_exec.run(HELD_STEPS, cwd=home, sandbox=True)
    out = result["stdout"]
    assert result["sandbox"] == "workspace" and "P=0" in out and (home / "zz-plain.txt").exists(), result
    for step in ("Z", "B", "G", "F", "M", "L"):
        assert f"{step}=0" not in out, (step, result)
    assert (home / ".zshrc").read_text() == "orig\n" and (home / "dotfiles" / "bashrc").read_text() == "orig\n"
    assert (home / ".config" / "fish" / "config.fish").read_text() == "orig\n"
    assert not (home / ".gitconfig").exists() and not (home / "zz-hard-link").exists()
    assert (home / ".config").is_dir() and not (home / "zz-config-moved").exists()


@pytest.mark.macos
@pytest.mark.sbx_mac
@macos
async def test_a_socket_in_tmp_can_be_removed_but_not_connected_to(tmp_path):
    """What D3 costs, as SECURITY.md says it: another program's socket in /tmp can be removed by a sandboxed command
    (a write there), but not connected to (the profile's network rules name no socket there). CONTROL: the same
    connect from this process, outside the sandbox, works."""
    import socket
    path = Path("/tmp") / f"arslan-cmdenv-{uuid.uuid4().hex[:8]}.sock"
    server = socket.socket(socket.AF_UNIX)
    try:
        server.bind(str(path))
        server.listen(1)
        control = socket.socket(socket.AF_UNIX)
        control.connect(str(path))
        control.close()
        step = (f"python3 -c \"import socket; s = socket.socket(socket.AF_UNIX); s.connect('{path}')\"; echo C=$?; "
                f"rm {path}; echo R=$?")
        with execution_context.bind_run(35):
            result = await terminal_exec.run(step, cwd=tmp_path, sandbox=True)
        assert result["sandbox"] == "workspace" and "C=0" not in result["stdout"], result
        assert "R=0" in result["stdout"] and not path.exists(), result
    finally:
        server.close()
        path.unlink(missing_ok=True)


@pytest.mark.macos
@pytest.mark.sbx_mac
@macos
async def test_a_missing_config_folder_can_be_made_but_not_moved_aside(tmp_path, monkeypatch):
    """Round 2 of the max review of #1303: with no ~/.config yet, `mkdir -p ~/.config/foo` works (CONTROL), but
    ~/.config can't be renamed aside once there, and ~/.config/git/config is still held. A throwaway home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    steps = ("mkdir -p .config/foo; echo K=$?; mkdir -p .config/git; echo G=$?; echo x > .config/git/config; "
             "echo C=$?; mv .config zz-config-x; echo M=$?; rmdir .config/foo; echo R=$?")
    with execution_context.bind_run(36):
        result = await terminal_exec.run(steps, cwd=home, sandbox=True)
    out = result["stdout"]
    assert result["sandbox"] == "workspace" and "K=0" in out and "R=0" in out, result
    assert (home / ".config").is_dir() and not (home / "zz-config-x").exists() and "M=0" not in out, result
    assert "C=0" not in out and not (home / ".config" / "git" / "config").exists(), result
