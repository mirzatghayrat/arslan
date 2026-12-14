"""PC-3: skill_script execution must FAIL CLOSED honestly rather than silently.

Part ① (Commit A): a non-.py entry, or a .py entry that DECLARES a network/CLI need
(`# requires: network` / `# requires: cli` front-matter marker), is rejected with an
explicit {ok:False, error:...} and the sandbox (code_sandbox.run_python) is NEVER invoked.
A clean .py entry (no marker) proceeds to run.
"""
import sys
from pathlib import Path

import pytest

from server.db.models import SkillPack
from server.registry.executors import RunPythonExecutor
from tests.server import folder_skill

pytestmark = pytest.mark.asyncio

# @pytest.mark.macos on the three seatbelt tests below is a SELECTION marker, added
# alongside their skipif — never instead of it. The skipif is the only reason they
# do not FAIL on Linux; the marker is how a macOS CI job can find them.
#
# These three are the highest-priority members of the 25-test macOS set (measured
# 2026-08-06: skipped on Linux, never run on any CI runner). They are not
# "3 of 25" — Arslan's whole admission model grades capabilities by escapability
# (run_python may degrade, run_command refuses to), and that grading rests on the
# sandbox actually holding. These are the tests that prove it holds, and until a
# macOS job exists they have never been executed anywhere.


@pytest.fixture
async def skill_root(tmp_path, monkeypatch, execution_db):
    """Point ARSLAN_DATA_DIR and HOME at temp dirs and return a factory for a skill's `scripts/` in its folder in
    ~/.agents/skills (its references beside it, `d.parent / "references"`), approved as it stands when it is read.
    The library holds the row of the one skill these tests make, `handoff`, switched on: a folder with no row is
    not an installed skill and never runs (test_skill_file_identity.py), and an off one doesn't either
    (test_skill_off_run_python.py)."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    folder_skill.approve_on_read(monkeypatch)
    async with execution_db() as db:
        db.add(SkillPack(key="handoff", name="Handoff", category="imported", description="d", tier="safe",
                         status="registered", body="## Trigger\nx"))
        await db.commit()

    def _make(key: str):
        return folder_skill.scripts(key)

    return _make


@pytest.fixture
def no_sandbox(monkeypatch):
    """Assert run_python is never called on the fail-closed paths."""
    from server.services import code_sandbox

    calls: list = []

    async def _boom(*a, **k):  # pragma: no cover - must never run on reject paths
        calls.append((a, k))
        return {"ok": True, "stdout": "", "sandboxed": True, "network_isolated": True}

    monkeypatch.setattr(code_sandbox, "run_python", _boom)
    return calls


async def test_non_py_entry_rejected_sandbox_not_invoked(skill_root, no_sandbox):
    d = skill_root("handoff")
    (d / "tool.sh").write_text("echo hi\n")
    out = await RunPythonExecutor().execute({"skill_script": "handoff/tool.sh"})
    assert out["ok"] is False and out["external"] is False
    assert ".sh" in out["error"] and "只支持 .py" in out["error"] and "未执行" in out["error"]
    assert no_sandbox == []  # sandbox never touched


async def test_network_marker_rejected_sandbox_not_invoked(skill_root, no_sandbox):
    d = skill_root("handoff")
    (d / "main.py").write_text("# requires: network\nimport json\nprint('x')\n")
    out = await RunPythonExecutor().execute({"skill_script": "handoff/main.py"})
    assert out["ok"] is False and out["external"] is False
    assert "网络" in out["error"] and "未执行" in out["error"]
    assert no_sandbox == []


async def test_cli_marker_rejected_sandbox_not_invoked(skill_root, no_sandbox):
    d = skill_root("handoff")
    (d / "main.py").write_text("#   requires:  cli\nprint('x')\n")
    out = await RunPythonExecutor().execute({"skill_script": "handoff/main.py"})
    assert out["ok"] is False and out["external"] is False
    assert "CLI" in out["error"] and "未执行" in out["error"]
    assert no_sandbox == []


async def test_clean_py_entry_proceeds_to_run(skill_root, monkeypatch):
    from server.services import code_sandbox

    seen: dict = {}

    async def _stub(code, **kwargs):
        seen["code"] = code
        seen["kwargs"] = kwargs
        return {"ok": True, "stdout": "42", "files": [],
                "sandboxed": True, "network_isolated": True, "env_note": "test"}

    monkeypatch.setattr(code_sandbox, "run_python", _stub)
    d = skill_root("handoff")
    (d / "helper.py").write_text("VALUE = 21\n")
    (d / "main_calc.py").write_text("from helper import VALUE\nprint(VALUE * 2)\n")
    out = await RunPythonExecutor().execute({"skill_script": "handoff/main_calc.py"})
    assert out["ok"] is True
    assert "VALUE * 2" in seen["code"]  # the entry code reached the sandbox
    assert seen["kwargs"]["extra_files"] == {"helper.py": "VALUE = 21\n"}


# ── Part ② (Commit B): references/ mounted read-only into the sandbox ────────────

async def test_references_passed_readonly_original_untouched(skill_root, monkeypatch):
    from server.services import code_sandbox

    seen: dict = {}

    async def _stub(code, **kwargs):
        seen["code"] = code
        seen["kwargs"] = kwargs
        return {"ok": True, "stdout": "", "files": [],
                "sandboxed": True, "network_isolated": True, "env_note": "test"}

    monkeypatch.setattr(code_sandbox, "run_python", _stub)
    d = skill_root("handoff")
    (d / "main.py").write_text("print(open('references/data.txt').read())\n")
    ref_dir = d.parent / "references"
    ref_dir.mkdir()
    original = "gold reference body\n"
    (ref_dir / "data.txt").write_text(original)

    out = await RunPythonExecutor().execute({"skill_script": "handoff/main.py"})
    assert out["ok"] is True
    # reference CONTENT is handed to the sandbox as a read-only file, keyed by basename
    assert seen["kwargs"]["read_only_files"] == {"data.txt": original}
    # the reference is NOT in extra_files (that's the writable-sibling channel)
    assert "data.txt" not in (seen["kwargs"].get("extra_files") or {})
    # only content (a str) crosses the boundary — never a writable path to the stored file
    assert isinstance(seen["kwargs"]["read_only_files"]["data.txt"], str)
    # the STORED original on disk is byte-for-byte unchanged after the run
    assert (ref_dir / "data.txt").read_text() == original


@pytest.mark.macos
@pytest.mark.skipif(
    sys.platform != "darwin",
    reason="runs the skill script in the REAL sandbox (macOS seatbelt); Linux run_python "
    "is fail-closed. Verifies the reference is READABLE but the in-sandbox copy is NOT writable.",
)
async def test_references_readonly_end_to_end(skill_root, monkeypatch):
    from server.services import code_sandbox
    monkeypatch.setattr(code_sandbox, "_env_cache", (sys.executable, "test-env"))
    d = skill_root("handoff")
    original = "gold reference body\n"
    (d.parent / "references").mkdir()
    (d.parent / "references" / "data.txt").write_text(original)
    # Read the reference (must work), then TRY to overwrite it (must be denied by 0o444).
    (d / "main.py").write_text(
        "print('READ=' + open('references/data.txt').read().strip())\n"
        "try:\n"
        "    open('references/data.txt', 'w').write('HACKED')\n"
        "    print('WROTE')\n"
        "except OSError as e:\n"
        "    print('DENIED=' + type(e).__name__)\n"
    )
    out = await RunPythonExecutor().execute({"skill_script": "handoff/main.py"})
    assert out["ok"] is True, out
    assert "READ=gold reference body" in out["stdout"]  # readable
    assert "DENIED=" in out["stdout"] and "WROTE" not in out["stdout"]  # write refused
    # stored original untouched
    assert (d.parent / "references" / "data.txt").read_text() == original


@pytest.mark.macos
@pytest.mark.skipif(
    sys.platform != "darwin",
    reason="REAL seatbelt: proves the POSIX chmod-then-WRITE bypass of the advisory mode bits "
    "is DENIED by the kernel `(deny file-write* ...)` rule. Linux run_python is fail-closed.",
)
async def test_references_chmod_write_bypass_denied(skill_root, monkeypatch):
    from server.services import code_sandbox
    monkeypatch.setattr(code_sandbox, "_env_cache", (sys.executable, "test-env"))
    d = skill_root("handoff")
    original = "gold reference body\n"
    (d.parent / "references").mkdir()
    (d.parent / "references" / "data.txt").write_text(original)
    # Same-uid owner tries to chmod BOTH the dir and the file back to writable, then write —
    # the classic bypass of 0o444/0o555. The seatbelt deny must refuse it at the kernel.
    (d / "main.py").write_text(
        "import os\n"
        "for t, m in (('references', 0o755), ('references/data.txt', 0o644)):\n"
        "    try:\n"
        "        os.chmod(t, m)\n"
        "    except OSError as e:\n"
        "        print('CHMOD_DENIED=' + t)\n"
        "try:\n"
        "    open('references/data.txt', 'w').write('HACKED')\n"
        "    print('WROTE')\n"
        "except OSError as e:\n"
        "    print('WRITE_DENIED=' + type(e).__name__)\n"
        "print('CONTENT=' + open('references/data.txt').read().strip())\n"
    )
    out = await RunPythonExecutor().execute({"skill_script": "handoff/main.py"})
    assert out["ok"] is True, out
    assert "WROTE" not in out["stdout"]  # write bypass refused
    assert "WRITE_DENIED=" in out["stdout"]
    assert "CONTENT=gold reference body" in out["stdout"]  # in-sandbox copy unchanged
    assert (d.parent / "references" / "data.txt").read_text() == original  # stored original unchanged


@pytest.mark.macos
@pytest.mark.skipif(
    sys.platform != "darwin",
    reason="REAL seatbelt: proves the POSIX chmod-then-UNLINK bypass is DENIED. "
    "Linux run_python is fail-closed.",
)
async def test_references_chmod_unlink_bypass_denied(skill_root, monkeypatch):
    from server.services import code_sandbox
    monkeypatch.setattr(code_sandbox, "_env_cache", (sys.executable, "test-env"))
    d = skill_root("handoff")
    original = "gold reference body\n"
    (d.parent / "references").mkdir()
    (d.parent / "references" / "data.txt").write_text(original)
    (d / "main.py").write_text(
        "import os\n"
        "try:\n"
        "    os.chmod('references', 0o755)\n"
        "except OSError:\n"
        "    pass\n"
        "try:\n"
        "    os.remove('references/data.txt')\n"
        "    print('REMOVED')\n"
        "except OSError as e:\n"
        "    print('UNLINK_DENIED=' + type(e).__name__)\n"
        "print('EXISTS=' + str(os.path.exists('references/data.txt')))\n"
    )
    out = await RunPythonExecutor().execute({"skill_script": "handoff/main.py"})
    assert out["ok"] is True, out
    assert "REMOVED" not in out["stdout"]  # unlink bypass refused
    assert "UNLINK_DENIED=" in out["stdout"]
    assert "EXISTS=True" in out["stdout"]  # in-sandbox copy still present
    assert (d.parent / "references" / "data.txt").read_text() == original  # stored original unchanged


async def test_non_utf8_file_returns_honest_error(skill_root, no_sandbox):
    d = skill_root("handoff")
    (d / "main.py").write_bytes(b"# valid start\n\xff\xfe not utf-8\nprint('x')\n")
    out = await RunPythonExecutor().execute({"skill_script": "handoff/main.py"})
    assert out["ok"] is False and out["external"] is False
    assert "UTF-8" in out["error"] and "未执行" in out["error"]
    assert no_sandbox == []  # crashed cleanly, sandbox never invoked
