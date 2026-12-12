"""D3 (v0.1.66-beta.4, the user's decision, as Codex's workspace-write sandbox): a sandboxed command writes /tmp and
/var/tmp, so bash's here-documents work from any folder. bash 3.2 writes each one to /var/tmp, /tmp or the current
folder and ignores $TMPDIR (measured), so before D3 `cd / && cat <<E` printed "cannot create temp file for here
document", ran without the text, and the line still exited 0. Plan mode's read-only profile keeps /tmp closed: there the
failure is reported as one (`ok` False, with a note), not as a success. Real seatbelt, macOS only."""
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
async def test_plan_mode_keeps_tmp_closed_and_reports_the_here_document_as_failed(tmp_path):
    name = Path("/tmp") / f"arslan-cmdenv-{uuid.uuid4().hex}"
    try:
        with execution_context.bind_run(33):
            wrote = await terminal_exec.run(f"echo x > {name}", cwd=tmp_path, sandbox=True, read_only=True)
            heredoc = await terminal_exec.run(HEREDOC, cwd=tmp_path, sandbox=True, read_only=True)
        assert not wrote["ok"] and not name.exists(), wrote
        # a failed step whatever the exit code (`test_cmdenv_sandbox_truth`: at exit 0 too), with a note on why and what
        # to do instead
        assert heredoc["ok"] is False and heredoc["sandbox_denied"] is True, heredoc
        assert "here-document" in heredoc["note"] and "$TMPDIR" in heredoc["note"], heredoc["note"]
    finally:
        name.unlink(missing_ok=True)
