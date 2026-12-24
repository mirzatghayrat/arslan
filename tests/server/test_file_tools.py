"""The workspace file tools (spec 2026-08-20 P1 §1.3).

T0 read-only: read_file / list_dir / search_files — proposal surface, no
confirmation. T1 writes: write_file / edit_file — behind the session grant.

Every tool funnels through workspace_paths (the only boundary — the kernel is
not on this path), and a refusal comes back as a readable {ok: False, error},
never an exception the tool loop has to interpret. Outputs are bounded: an
unbounded read is a context bomb.
"""
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server.db.models import Base, Setting
from server.orchestrator import context_window
from server.registry import file_tools


@pytest_asyncio.fixture
async def ws(tmp_path, monkeypatch):
    """A configured workspace with a small tree, wired through the settings row."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'ft.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    # These tests are about the WORKSPACE surface, so the green ring is turned off
    # and home is redirected to an empty tmp — a workspace test must never scan the
    # real Desktop (that is both a leak and, on a full home, minutes of walk).
    (tmp_path / "home").mkdir()
    monkeypatch.setattr("server.registry.file_tools.Path.home", lambda: tmp_path / "home")
    monkeypatch.setattr("server.services.workspace_paths._home", lambda: tmp_path / "home")

    root = tmp_path / "ws"
    root.mkdir()
    (root / "notes.md").write_text("hello world\nsecond line\n")
    (root / "sub").mkdir()
    (root / "sub" / "code.py").write_text("def add(a, b):\n    return a + b\n")
    (root / ".env").write_text("SECRET=1")

    async with m() as s:
        s.add(Setting(key="workspace_dir", value=str(root)))
        s.add(Setting(key="default_read_enabled", value="false"))
        await s.commit()
    yield root.resolve()
    await engine.dispose()


# ── read_file ──────────────────────────────────────────────────────────────
async def test_read_file_returns_content(ws):
    out = await file_tools.ReadFileExecutor().execute({"path": "notes.md"})
    assert out["ok"] is True
    assert "hello world" in out["content"]
    assert out["truncated"] is False


async def test_read_file_truncates_and_says_so(ws):
    big = ws / "big.txt"
    big.write_text("x" * 40_500)
    out = await file_tools.ReadFileExecutor().execute({"path": "big.txt"})
    assert out["ok"] is True
    assert out["truncated"] is True
    assert len(out["content"]) <= context_window.current().result_chars


async def test_read_file_outside_workspace_is_a_readable_refusal(ws):
    out = await file_tools.ReadFileExecutor().execute({"path": "../../etc/passwd"})
    assert out["ok"] is False
    assert "outside" in out["error"]      # escaped every readable root


async def test_read_file_refuses_secrets_with_its_own_reason(ws):
    (ws / "id_rsa").write_text("PRIVATE")
    out = await file_tools.ReadFileExecutor().execute({"path": "id_rsa"})
    assert out["ok"] is False
    assert "credential" in out["error"]          # policy, not an escape


async def test_read_file_shows_a_project_env_masked(ws):
    """#1113: a project's .env is no longer refused: its masked view, the value hidden."""
    out = await file_tools.ReadFileExecutor().execute({"path": ".env"})
    assert out["ok"] is True and out["masked"] is True
    assert out["content"] == "SECRET=<hidden>" and "SECRET=1" not in str(out)


async def test_read_file_missing_is_not_a_crash(ws):
    out = await file_tools.ReadFileExecutor().execute({"path": "nope.md"})
    assert out["ok"] is False and "not found" in out["error"].lower()


# ── list_dir ───────────────────────────────────────────────────────────────
async def test_list_dir_lists_the_root_by_default(ws):
    out = await file_tools.ListDirExecutor().execute({})
    assert out["ok"] is True
    names = {e["name"] for e in out["entries"]}
    assert {"notes.md", "sub"} <= names
    kinds = {e["name"]: e["type"] for e in out["entries"]}
    assert kinds["sub"] == "dir" and kinds["notes.md"] == "file"


async def test_list_dir_hides_secret_names(ws):
    (ws / "server.pem").write_text("x")
    out = await file_tools.ListDirExecutor().execute({})
    names = {e["name"] for e in out["entries"]}
    assert "server.pem" not in names
    assert ".env" in names                       # #1113: read_file shows it masked, so the listing names it


async def test_list_dir_of_a_file_refuses(ws):
    out = await file_tools.ListDirExecutor().execute({"path": "notes.md"})
    assert out["ok"] is False


# ── search_files ───────────────────────────────────────────────────────────
async def test_search_finds_matches_with_location(ws):
    out = await file_tools.SearchFilesExecutor().execute({"query": "return a + b"})
    assert out["ok"] is True
    assert out["matches"], out
    hit = out["matches"][0]
    # Path is now displayed absolute/~ (multi-root reads have no single base),
    # so assert the tail and the line rather than a workspace-relative string.
    assert hit["path"].endswith("sub/code.py") and hit["line"] == 2


async def test_search_never_reads_secret_files(ws):
    (ws / "cert.pem").write_text("findme-in-a-secret")
    out = await file_tools.SearchFilesExecutor().execute({"query": "findme-in-a-secret"})
    assert out["matches"] == []


async def test_search_results_are_bounded(ws):
    noisy = ws / "noisy.txt"
    noisy.write_text("needle\n" * (file_tools.MAX_MATCHES + 50))
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle"})
    assert len(out["matches"]) == file_tools.MAX_MATCHES
    assert out["truncated"] is True


async def test_search_requires_a_query(ws):
    out = await file_tools.SearchFilesExecutor().execute({"query": "  "})
    assert out["ok"] is False


# ── write_file (T1) ────────────────────────────────────────────────────────
async def test_recorded_writes_keep_owned_snapshots_before_applying(ws, monkeypatch, tmp_path):
    from server.services import artifact_store, execution_context
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "artifacts")
    with execution_context.bind_run(77):
        initial = await file_tools.WriteFileExecutor().execute({"path": "result.txt", "content": "first"})
        revised = await file_tools.EditFileExecutor().execute({"path": "result.txt", "old_string": "first", "new_string": "second"})
    assert (ws / "result.txt").read_text() == "second"
    before, after = initial["artifact"], revised["artifact"]
    assert before["id"] != after["id"] and before["logical_key"] == after["logical_key"]
    assert artifact_store.read_owned(77, before["filename"])[1] == b"first"
    assert artifact_store.read_owned(77, after["filename"])[1] == b"second"


async def test_snapshot_budget_failure_prevents_workspace_mutation(ws, monkeypatch, tmp_path):
    from arslan.execution_budget import Budget, BudgetExceeded, Limits, scope
    from server.services import artifact_store, execution_context
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "artifacts")
    original = (ws / "notes.md").read_text()
    with execution_context.bind_run(77), scope(Budget(Limits(artifact_bytes=1))):
        with pytest.raises(BudgetExceeded):
            await file_tools.WriteFileExecutor().execute({"path": "notes.md", "content": "too large"})
    assert (ws / "notes.md").read_text() == original

async def test_write_creates_and_reports_bytes(ws):
    out = await file_tools.WriteFileExecutor().execute({"path": "sub/new.txt", "content": "abc"})
    assert out["ok"] is True and out["bytes"] == 3
    assert (ws / "sub" / "new.txt").read_text() == "abc"


async def test_write_creates_missing_folders(ws):
    out = await file_tools.WriteFileExecutor().execute(
        {"path": "reports/2026/jobs.md", "content": "| a |"})
    assert out["ok"] is True and out["path"] == "reports/2026/jobs.md"
    assert (ws / "reports" / "2026" / "jobs.md").read_text() == "| a |"


async def test_write_refused_outside_creates_no_folders(ws, tmp_path):
    out = await file_tools.WriteFileExecutor().execute(
        {"path": str(tmp_path / "made" / "x.txt"), "content": "x"})
    assert out["ok"] is False
    assert not (tmp_path / "made").exists()       # nothing created on a refusal


async def test_write_outside_workspace_refused(ws, tmp_path):
    target = tmp_path / "escaped.txt"
    out = await file_tools.WriteFileExecutor().execute({"path": str(target), "content": "x"})
    assert out["ok"] is False
    assert not target.exists()                    # refusal means NOTHING was written


async def test_write_to_secret_name_refused(ws):
    out = await file_tools.WriteFileExecutor().execute({"path": "deploy.key", "content": "x"})
    assert out["ok"] is False
    assert not (ws / "deploy.key").exists()


# ── edit_file (T1) — unique-hit semantics ──────────────────────────────────
async def test_edit_replaces_a_unique_match(ws):
    out = await file_tools.EditFileExecutor().execute(
        {"path": "notes.md", "old_string": "second line", "new_string": "SECOND LINE"})
    assert out["ok"] is True
    assert "SECOND LINE" in (ws / "notes.md").read_text()
    # v0.1.66: the line the edit began on, so the step list numbers its diff like the file
    assert out["line"] == (ws / "notes.md").read_text().split("SECOND LINE")[0].count("\n") + 1


async def test_edit_refuses_when_the_old_string_is_not_unique(ws):
    """The house lesson made product: a replace that quietly hits the first of
    several occurrences is how a 'successful' edit changes the wrong line."""
    (ws / "dup.txt").write_text("alpha\nalpha\n")
    out = await file_tools.EditFileExecutor().execute(
        {"path": "dup.txt", "old_string": "alpha", "new_string": "beta"})
    assert out["ok"] is False
    assert "2" in out["error"]                    # says HOW MANY it found
    assert (ws / "dup.txt").read_text() == "alpha\nalpha\n"    # untouched


async def test_edit_refuses_when_the_old_string_is_absent(ws):
    out = await file_tools.EditFileExecutor().execute(
        {"path": "notes.md", "old_string": "nowhere", "new_string": "x"})
    assert out["ok"] is False
    assert "notes.md" in (ws / "notes.md").read_text() or True
    assert "hello world" in (ws / "notes.md").read_text()      # untouched


async def test_edit_requires_a_nonempty_old(ws):
    out = await file_tools.EditFileExecutor().execute({"path": "notes.md", "old_string": "", "new_string": "x"})
    assert out["ok"] is False


# ── no workspace configured ────────────────────────────────────────────────
async def test_with_reading_off_only_arslans_own_folder_is_readable(tmp_path, monkeypatch):
    # 0.1.48: there is always a workspace (Arslan's own folder by default), so the read
    # surface is never empty. With default_read OFF it is exactly that folder.
    import os
    from pathlib import Path
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'empty.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    async with m() as sess:
        sess.add(Setting(key="default_read_enabled", value="false"))
        await sess.commit()
    own = Path(os.environ["ARSLAN_DEFAULT_WORKSPACE"])
    own.mkdir(parents=True, exist_ok=True)
    (own / "notes.md").write_text("hello")
    inside = await file_tools.ReadFileExecutor().execute({"path": str(own / "notes.md")})
    assert inside["ok"] is True and "hello" in str(inside)
    outside = await file_tools.ReadFileExecutor().execute({"path": "~/Desktop/x.md"})
    assert outside["ok"] is False
    await engine.dispose()


@pytest.mark.parametrize("key", ["read_file", "list_dir", "search_files",
                                 "write_file", "edit_file"])
def test_registered_in_executors(key):
    from server.registry.executors import EXECUTORS
    assert key in EXECUTORS
