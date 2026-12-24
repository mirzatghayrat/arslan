"""CI's `changes` job: a pull request that only changes design pages skips `backend` and `macos`, and nothing else does.

The job's own shell is run here, from ci.yml, on a small repository with GitHub's test merge as HEAD."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
JOBS = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
SKIPS = {"backend", "macos"}
PAGE = "docs/specs/a-page.md"


def test_only_the_two_long_jobs_ask_and_they_run_unless_told_not_to():
    """`!cancelled()` replaces the default `success()`: without it both jobs would be skipped, and pass, whenever
    `changes` failed."""
    for name, job in JOBS.items():
        if name in SKIPS:
            assert job["needs"] == "changes", name
            assert job["if"] == "${{ !cancelled() && needs.changes.outputs.docs_only != 'true' }}", name
        else:
            assert "if" not in job and "needs" not in job, name
    assert JOBS["changes"]["outputs"] == {"docs_only": "${{ steps.look.outputs.docs_only }}"}
    assert JOBS["changes"]["permissions"] == {"contents": "read"}
    assert JOBS["changes"]["steps"][0]["with"]["fetch-depth"] == 2
    assert JOBS["changes"]["steps"][1]["id"] == "look"


@pytest.fixture
def judge(tmp_path):
    """`judge(change)`: what the job answers for a PR whose branch is made by `change(write, git)`."""
    root = tmp_path / "repo"
    root.mkdir()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

    def git(*args):
        subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)

    def write(name, text="text\n"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")

    git("init", "-q", "-b", "main")
    write(PAGE)
    write("docs/plans/0164/read-by-a-test.md")
    write("docs/sessions.md", "see docs/specs/a-page.md\n")
    write("server/app.py", "x = 1\n")
    write("tests/test_x.py", 'CARD = "docs/plans/0164/read-by-a-test.md"\n')
    git("add", "-A")
    git("commit", "-q", "-m", "base")

    def run(change, event="pull_request"):
        git("checkout", "-q", "-b", "change")
        change(write, git)
        git("add", "-A")
        git("commit", "-q", "--allow-empty", "-m", "change")
        git("checkout", "-q", "main")
        write("web/meanwhile.ts", "let y = 2\n")        # main moved on: not this PR's change
        git("add", "-A")
        git("commit", "-q", "-m", "meanwhile")
        git("merge", "-q", "--no-ff", "-m", "test merge", "change")
        out = tmp_path / "output"
        out.write_text("")
        done = subprocess.run([shutil.which("bash"), "-c", JOBS["changes"]["steps"][1]["run"]], cwd=root, text=True,
                              env={**env, "EVENT": event, "GITHUB_OUTPUT": str(out), "RUNNER_TEMP": str(tmp_path)},
                              capture_output=True)
        assert done.returncode == 0, done.stdout + done.stderr
        return out.read_text()
    return run


@pytest.mark.parametrize("change", [
    lambda write, git: write(PAGE, "new text\n"),
    lambda write, git: write("docs/specs/new page.md"),
    lambda write, git: write("docs/plans/0170/deep/new.md"),
    lambda write, git: git("rm", "-q", PAGE),
], ids=["a page changed", "a new page", "a plan in a folder", "a page removed"])
def test_design_pages_alone_skip_the_long_jobs(judge, change):
    assert judge(change) == "docs_only=true\n"


@pytest.mark.parametrize("change", [
    lambda write, git: write("server/app.py", "x = 2\n"),
    lambda write, git: (write(PAGE, "new\n"), write("server/app.py", "x = 2\n")),
    lambda write, git: write("docs/sessions.md", "new\n"),
    lambda write, git: write("docs/specs/tool.py", "x = 1\n"),
    lambda write, git: write("server/docs/specs/a.md"),
    lambda write, git: git("mv", "server/app.py", "docs/specs/app.md"),
    lambda write, git: write("docs/plans/0164/read-by-a-test.md", "new\n"),
    lambda write, git: (write(PAGE, "new\n"), write("tests/test_y.py", 'P = "a-page.md"\n')),
    lambda write, git: None,
], ids=["code", "a page and code", "another doc", "no page in the folder", "a like-named folder", "code moved into it",
        "a page a test reads", "a page a new test reads", "nothing"])
def test_anything_else_runs_everything(judge, change):
    assert judge(change) == "docs_only=false\n"


def test_a_push_runs_everything(judge):
    """release.yml builds a tag only from a commit whose CI ran in full."""
    assert judge(lambda write, git: write(PAGE, "new\n"), event="push") == "docs_only=false\n"
