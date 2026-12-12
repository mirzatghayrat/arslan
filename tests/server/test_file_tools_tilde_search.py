"""beta.4 items 1 and 2: `~` in write paths, and search_files that says where it looked.

1. write_file / edit_file took `~/x` as a folder named `~` inside the working folder (`Path("~/x")` is relative), while
   read_file expands it and every read result prints `~/` paths. A leading `~` or `~/` is now the home folder, and
   the usual containment check accepts or refuses the result.
2. search_files walked Desktop, Documents and Downloads before the working folder under one global file cap, so a
   large ~/Documents used the cap up and a string that exists in the working folder came back as no match, with only
   `truncated: true`. Now (as Claude Code's Grep) it takes `path` and `glob`, searches only the working folder when
   no path is given, is bounded by a time/size budget, and says `complete: false` with a note when it stopped early.
"""
import stat
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server.db.models import Base, Setting
from server.registry import file_tools
from server.services import workspace_paths


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    """A scratch home holding the working folder (home/ws) and, with default read on, Documents and Desktop."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'t.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    home = (tmp_path / "home")
    home.mkdir()
    home = home.resolve()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(workspace_paths, "_home", lambda: home)
    ws = home / "ws"
    ws.mkdir()
    (ws / "notes.md").write_text("hello world\n")
    (home / "Documents").mkdir()
    (home / "Desktop").mkdir()
    async with m() as s:
        s.add(Setting(key="workspace_dir", value=str(ws)))
        s.add(Setting(key="default_read_enabled", value="true"))
        await s.commit()
    yield home
    await engine.dispose()


# ── 1. `~` in write_file / edit_file ──────────────────────────────────────────

async def test_write_file_expands_a_leading_tilde_instead_of_making_a_tilde_folder(env):
    out = await file_tools.WriteFileExecutor().execute({"path": "~/ws/plans/today.md", "content": "plan"})
    assert out["ok"] is True, out
    assert (env / "ws/plans/today.md").read_text() == "plan"
    assert not (env / "ws/~").exists()


async def test_write_file_tilde_outside_the_working_folder_is_refused_and_makes_nothing(env):
    out = await file_tools.WriteFileExecutor().execute({"path": "~/Desktop/x.md", "content": "x"})
    assert out["ok"] is False and "outside" in out["error"], out
    assert not (env / "Desktop/x.md").exists() and not (env / "ws/~").exists()


async def test_edit_file_expands_a_leading_tilde(env):
    out = await file_tools.EditFileExecutor().execute(
        {"path": "~/ws/notes.md", "old_string": "hello", "new_string": "goodbye"})
    assert out["ok"] is True, out
    assert (env / "ws/notes.md").read_text() == "goodbye world\n"


def test_a_sub_session_folder_takes_tilde_as_home_not_as_a_folder_in_it(env):
    kid = env / "ws/sub/kid"
    kid.mkdir(parents=True)
    path = workspace_paths.resolve_in_workspace("~/ws/sub/kid/a.md", kid, for_write=True, make_parents=True)
    assert path == kid / "a.md"
    with pytest.raises(workspace_paths.PathEscape):
        workspace_paths.resolve_in_workspace("~/ws/a.md", kid, for_write=True, make_parents=True)


def test_tilde_with_doubled_slashes_is_still_home_as_expanduser_reads_it(env):
    ws = env / "ws"
    assert workspace_paths.resolve_in_workspace("~//ws/a.md", ws, for_write=True, make_parents=True) == ws / "a.md"
    assert Path("~//ws/a.md").expanduser() == ws / "a.md"


def test_only_a_leading_tilde_is_home(env):
    """`a~/b` and `~other/b` are ordinary relative names (`~user` expansion is not taken: no one types it here)."""
    ws = env / "ws"
    assert workspace_paths.resolve_in_workspace("a~/b.md", ws, for_write=True, make_parents=True) == ws / "a~/b.md"
    assert workspace_paths.resolve_in_workspace("~other/b.md", ws, for_write=True,
                                                make_parents=True) == ws / "~other/b.md"


# ── 2. search_files ──────────────────────────────────────────────────────────

def _fill_documents(home, n=30):
    docs = home / "Documents/archive"
    docs.mkdir(parents=True)
    for i in range(n):
        (docs / f"f{i:03}.txt").write_text("nothing here\n" * 50)


async def test_search_finds_the_working_folder_however_big_documents_is(env, monkeypatch):
    _fill_documents(env)
    (env / "ws/deep").mkdir()
    (env / "ws/deep/code.py").write_text("x = 1\nNEEDLE_42 = 2\n")
    monkeypatch.setattr(file_tools, "MAX_SEARCH_BYTES", 2_000, raising=False)  # Documents can't be read whole
    out = await file_tools.SearchFilesExecutor().execute({"query": "NEEDLE_42"})
    assert out["ok"] is True, out
    assert [(m["path"], m["line"]) for m in out["matches"]] == [("~/ws/deep/code.py", 2)], out
    assert out["searched"] == ["~/ws"] and out["complete"] is True, out


async def test_a_stopped_search_says_so_and_names_where(env, monkeypatch):
    _fill_documents(env)
    monkeypatch.setattr(file_tools, "MAX_SEARCH_BYTES", 2_000, raising=False)
    out = await file_tools.SearchFilesExecutor().execute({"query": "absent-string", "path": "~/Documents"})
    assert out["ok"] is True and out["matches"] == []
    assert out["complete"] is False and out["truncated"] is True
    assert "~/Documents" in out["note"] and "not evidence of absence" in out["note"] and "path" in out["note"]


async def test_a_finished_search_with_no_match_names_the_one_folder_it_searched(env):
    out = await file_tools.SearchFilesExecutor().execute({"query": "absent-string"})
    assert out["ok"] is True and out["matches"] == [] and out["complete"] is True and out["truncated"] is False
    assert out["searched"] == ["~/ws"]
    assert out["note"] == "searched only ~/ws; pass path to search elsewhere.", out
    found = await file_tools.SearchFilesExecutor().execute({"query": "hello"})
    assert found["complete"] is True and "note" not in found, found


async def test_path_narrows_the_search(env):
    (env / "Documents/proj").mkdir()
    (env / "Documents/proj/a.txt").write_text("needle in proj\n")
    (env / "Documents/other.txt").write_text("needle outside proj\n")
    (env / "ws/b.txt").write_text("needle in ws\n")
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": "~/Documents/proj"})
    assert [m["path"] for m in out["matches"]] == ["~/Documents/proj/a.txt"], out
    assert out["searched"] == ["~/Documents/proj"]
    rel = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": "b.txt"})   # the working folder's
    assert [m["path"] for m in rel["matches"]] == ["~/ws/b.txt"], rel


async def test_path_outside_the_readable_folders_is_refused(env, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere/x.txt").write_text("needle\n")
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": str(tmp_path / "elsewhere")})
    assert out["ok"] is False and "needle" not in str(out.get("matches")), out


async def test_glob_filters_by_name(env):
    (env / "ws/a.py").write_text("needle\n")
    (env / "ws/b.md").write_text("needle\n")
    (env / "ws/c.ts").write_text("needle\n")
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": "~/ws", "glob": "*.py"})
    assert [m["path"] for m in out["matches"]] == ["~/ws/a.py"], out
    both = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": "~/ws", "glob": "*.{py,ts}"})
    assert [m["path"] for m in both["matches"]] == ["~/ws/a.py", "~/ws/c.ts"], both


async def test_default_search_is_the_working_folder_only(env):
    """As Claude Code's Grep: no path, the working folder; Desktop is searched only when asked for by path."""
    (env / "Desktop/d.txt").write_text("needle on the desktop\n")
    (env / "ws/w.txt").write_text("needle in ws\n")
    (env / "ws/v.txt").write_text("needle again\n")
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle"})
    assert [m["path"] for m in out["matches"]] == ["~/ws/v.txt", "~/ws/w.txt"], out
    assert out["searched"] == ["~/ws"]
    again = await file_tools.SearchFilesExecutor().execute({"query": "needle"})
    assert again == out                                            # deterministic
    desk = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": "~/Desktop"})
    assert [m["path"] for m in desk["matches"]] == ["~/Desktop/d.txt"], desk


async def test_a_working_folder_inside_documents_is_searched_alone(env, monkeypatch):
    inner = env / "Documents/proj"
    inner.mkdir()
    (inner / "x.txt").write_text("needle\n")

    from server.services import settings_service

    async def folder(db):
        return inner
    monkeypatch.setattr(settings_service, "workspace_dir", folder)
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)
    (env / "Documents/y.txt").write_text("needle\n")
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle"})
    assert [m["path"] for m in out["matches"]] == ["~/Documents/proj/x.txt"], out
    assert out["searched"] == ["~/Documents/proj"]


# ── ripgrep, when installed: a candidate lister only; every file is still judged and read by Arslan ──────────────

def _fake_rg(tmp_path, lines, status=0):
    """A stand-in ripgrep: records its arguments (one per line), prints `lines` NUL-separated, exits `status`."""
    script = tmp_path / "rg"
    body = "\n".join(f"printf '%s\\0' '{line}'" for line in lines)
    script.write_text(f'#!/bin/sh\nfor a in "$@"; do echo "$a"; done > "{tmp_path}/rg-args"\n{body}\nexit {status}\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


async def test_rg_candidates_are_judged_like_the_walk(env, tmp_path, monkeypatch):
    (tmp_path / "outside.txt").write_text("needle outside the readable folders\n")
    (env / "ws/ok.txt").write_text("needle ok\n")
    (env / "ws/id.pem").write_text("needle secret\n")
    (env / "ws/.hidden").mkdir()
    (env / "ws/.hidden/h.txt").write_text("needle hidden\n")
    (env / "ws/node_modules").mkdir()
    (env / "ws/node_modules/n.txt").write_text("needle vendored\n")
    (env / "ws/link.txt").symlink_to(tmp_path / "outside.txt")
    fake = _fake_rg(tmp_path, [env / "ws/ok.txt", env / "ws/id.pem", env / "ws/.hidden/h.txt",
                               env / "ws/node_modules/n.txt", env / "ws/link.txt", tmp_path / "outside.txt"])
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: fake, raising=False)
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": "~/ws"})
    assert [m["path"] for m in out["matches"]] == ["~/ws/ok.txt"], out
    assert out["complete"] is True


async def test_a_failing_rg_falls_back_to_the_walk(env, tmp_path, monkeypatch):
    """#1297 review: ripgrep exiting 2 (an error) gave no match and complete: true. Now the walk finishes the folder."""
    (env / "ws/a.txt").write_text("needle a\n")
    (env / "ws/b.txt").write_text("needle b\n")
    fake = _fake_rg(tmp_path, [env / "ws/a.txt"], status=2)
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: fake)
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle"})
    assert [m["path"] for m in out["matches"]] == ["~/ws/a.txt", "~/ws/b.txt"], out
    assert out["complete"] is True


async def test_rg_is_told_the_walks_skips_in_single_arguments(env, tmp_path, monkeypatch):
    from server.services import command_sandbox
    (env / "ws/Other App").mkdir()
    (env / "ws/own").mkdir()
    monkeypatch.setattr(command_sandbox, "app_data_folders", lambda: [("Other", env / "ws/Other App")])
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [env / "ws/own"])
    fake = _fake_rg(tmp_path, [])
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: fake)
    await file_tools.SearchFilesExecutor().execute({"query": "-e x", "glob": "*.md"})
    args = (tmp_path / "rg-args").read_text().splitlines()
    assert "--regexp=-e x" in args and "--glob=*.md" in args and "--null" in args
    assert "--follow" not in args and "-L" not in args          # never through a link out of the readable folders
    assert {"--glob=!.*/", "--glob=!node_modules", "--glob=!/Other App/", "--glob=!/own/"} <= set(args), args
    assert args[-2:] == ["--", str(env / "ws")]


@pytest.mark.skipif(not __import__("shutil").which("rg"), reason="ripgrep is not installed here")
async def test_real_rg_finds_what_the_walk_finds(env, monkeypatch):
    import shutil
    (env / "ws/sub").mkdir()
    (env / "ws/sub/a.py").write_text("one\nneedle two\n")
    (env / "ws/.hidden").mkdir()
    (env / "ws/.hidden/b.py").write_text("needle hidden\n")
    (env / "ws/.dotfile").write_text("needle dotfile\n")
    (env / "ws/b.txt").write_text("needle b\n")
    (env / "ws/z").mkdir()
    (env / "ws/z/c.txt").write_text("needle c\n")
    walk = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": "~/ws"})
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: shutil.which("rg"))
    rg = await file_tools.SearchFilesExecutor().execute({"query": "needle", "path": "~/ws"})
    assert rg["matches"] == walk["matches"], (rg, walk)                   # the same, in the same order


async def test_the_walk_goes_in_ripgreps_path_order(env):
    """Files and folders of a folder together, sorted by name, depth first (`rg --sort=path`)."""
    for rel in ("a.txt", "b/c.txt", "c.txt", "b/a/d.txt"):
        (env / "ws" / rel).parent.mkdir(parents=True, exist_ok=True)
        (env / "ws" / rel).write_text("needle\n")
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle"})
    assert [m["path"] for m in out["matches"]] == ["~/ws/a.txt", "~/ws/b/a/d.txt", "~/ws/b/c.txt", "~/ws/c.txt"]


async def test_a_double_star_glob_matches_no_folder_too(env):
    for rel in ("a/x.txt", "a/b/y.txt", "c/z.txt", "a/x.md"):
        (env / "ws" / rel).parent.mkdir(parents=True, exist_ok=True)
        (env / "ws" / rel).write_text("needle\n")
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle", "glob": "a/**/*.txt"})
    assert [m["path"] for m in out["matches"]] == ["~/ws/a/b/y.txt", "~/ws/a/x.txt"], out


async def test_no_time_left_is_an_incomplete_search(env, monkeypatch):
    monkeypatch.setattr(file_tools, "SEARCH_SECONDS", 0)
    out = await file_tools.SearchFilesExecutor().execute({"query": "hello"})
    assert out["complete"] is False and "not evidence of absence" in out["note"], out


async def test_the_size_budget_counts_bytes_not_characters(env, monkeypatch):
    for name in ("a.txt", "b.txt"):
        (env / "ws" / name).write_text("\u00e9" * 150)              # 150 characters, 300 bytes
    (env / "ws/c.txt").write_text("needle\n")
    monkeypatch.setattr(file_tools, "MAX_SEARCH_BYTES", 500)
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle"})
    assert out["matches"] == [] and out["complete"] is False, out
