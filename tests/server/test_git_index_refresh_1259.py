# ruff: noqa: F811 — `ws` is the restore tests' fixture, taken by name
"""#1259 (from #1254 item 6): a read-only `git status` refreshes `.git/index` (only the files' cached stat data
changes), which then showed as an edit in the turn's changes and was put back by Undo. Now a `.git/index` whose
entries (path, mode, object, stage and flags) are the same before and after the turn is no change of the turn: not
listed, not put back, and it doesn't stop an undo of the rest of `.git`. A real change of the index (`git add`) still
is both. Real git on a synthetic repository.
"""
import os
import shutil
import subprocess

import pytest

from server.services import checkpoints
from tests.server.test_s3a_checkpoint_restore import _plenty_of_disk, ws  # noqa: F401 — fixtures

pytestmark = [pytest.mark.usefixtures("_plenty_of_disk"),
              pytest.mark.skipif(shutil.which("git") is None, reason="needs git")]

_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def git(repo, *args):
    env = {**os.environ, **_ENV, "HOME": str(repo.parent)}
    return subprocess.run(["git", "-c", "core.fsmonitor=false", *args], cwd=repo, env=env, check=True,
                          capture_output=True, text=True).stdout


@pytest.fixture
def repo(ws):
    git(ws, "init", "-q")
    (ws / "tracked.txt").write_text("one\n")
    git(ws, "add", "-A")
    git(ws, "commit", "-qm", "first")
    # The file's stat no longer matches what the index cached, so the next `git status` rewrites the index.
    os.utime(ws / "tracked.txt", ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
    return ws


async def _turn(run_id, repo, *commands):
    await checkpoints.ensure(run_id, [repo])
    for command in commands:
        git(repo, *command)
    await checkpoints.finish(run_id)


def _git_rows(run_id):
    box = checkpoints.summary(run_id, 0)
    return [row for rows in box["listed"].values() for row in rows if row["path"] == ".git"]


async def test_a_status_refresh_is_not_a_change_and_is_not_put_back(repo):
    before = (repo / ".git" / "index").read_bytes()
    await _turn(41, repo, ("status", "--porcelain"))
    after = (repo / ".git" / "index").read_bytes()
    assert after != before                                       # git did rewrite it (the case of #1259)
    assert _git_rows(41) == []
    await checkpoints.restore_files(41, every=True)             # even "everything that changed" leaves it
    assert (repo / ".git" / "index").read_bytes() == after       # left as git refreshed it


async def test_a_refresh_beside_another_repository_change_still_lets_that_be_undone(repo):
    # The index's entries stay the same (so it isn't listed), but its bytes changed: the check that `.git` is still as
    # the turn left it must not read that as "moved on since" and keep the repository.
    await _turn(42, repo, ("status", "--porcelain"), ("tag", "made-by-the-turn"))
    assert _git_rows(42)
    run = (await checkpoints.restore_files(42, add=[(str(repo), ".git")]))["runs"][0]
    assert run["git"] in ("restored", "trashed"), run
    assert git(repo, "tag") == ""


async def test_git_add_is_still_a_change_and_goes_back(repo):
    (repo / "new.txt").write_text("two\n")
    await _turn(43, repo, ("add", "new.txt"))
    assert _git_rows(43)
    await checkpoints.restore_files(43, add=[(str(repo), ".git")])
    assert "new.txt" not in git(repo, "ls-files")


def test_index_entries_ignore_stat_data_and_read_every_version(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n")
    (repo / "dir").mkdir()
    (repo / "dir" / "b.txt").write_text("b\n")
    git(repo, "add", "-A")
    for version in ("2", "3", "4"):
        git(repo, "update-index", "--index-version", version)
        entries = checkpoints._index_entries((repo / ".git" / "index").read_bytes())
        assert [e[0] for e in entries] == [b"a.txt", b"dir/b.txt"], version
    one = checkpoints._index_entries((repo / ".git" / "index").read_bytes())
    os.utime(repo / "a.txt", ns=(1_600_000_000_000_000_000,) * 2)
    git(repo, "status", "--porcelain")
    assert checkpoints._index_entries((repo / ".git" / "index").read_bytes()) == one
    assert checkpoints._index_entries(b"not an index") is None


def test_an_index_that_isnt_a_regular_file_or_is_too_big_is_no_match(tmp_path, monkeypatch):
    # Cloud audit on #1317: the index is read by path after the walk, so what is there now could be a FIFO (a read would
    # block for ever) or something endless. Neither is read: the index then counts as changed, as before #1259.
    import threading
    fifo, plain = tmp_path / "fifo", tmp_path / "index"
    os.mkfifo(fifo)
    plain.write_bytes(b"DIRC")
    out = []
    worker = threading.Thread(target=lambda: out.append(checkpoints._same_index(plain, fifo)), daemon=True)
    worker.start()
    worker.join(5)
    assert out == [False]
    big = tmp_path / "big"
    big.write_bytes(b"x" * 2048)
    monkeypatch.setattr(checkpoints, "MAX_INDEX_BYTES", 1024)
    calls = []
    monkeypatch.setattr(checkpoints, "_index_entries", lambda data: calls.append(len(data)) or [])
    assert checkpoints._same_index(big, big) is False and calls == []
