"""Arslan's `mktemp` for commands in the sandbox (server/resources/sandbox_bin): which calls it gives a template in $TMPDIR and
which go to macOS's own unchanged, that it is executable here and in the packaged app, and what the note says to a script
that calls /usr/bin/mktemp by its path. Under real seatbelt: tests/server/sbx/test_mktemp_kernel.py."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from server.services import command_sandbox, terminal_exec, write_also

ROOT = Path(__file__).resolve().parents[2]
OURS = command_sandbox.SANDBOX_BIN / "mktemp"
X = "X" * 10


def _passes_on(tmp_path, *args, temp: str | None = "/t") -> list[str]:
    """What /usr/bin/mktemp is started with: a stand-in for it prints its arguments."""
    stub, script = tmp_path / "stub", tmp_path / "mktemp"
    stub.write_text('#!/bin/sh\nfor a in "$@"; do printf "%s\\0" "$a"; done\n')
    script.write_text(OURS.read_text().replace("/usr/bin/mktemp", str(stub)))
    stub.chmod(0o755), script.chmod(0o755)
    env = {"PATH": "/usr/bin:/bin", **({} if temp is None else {"TMPDIR": temp})}
    ran = subprocess.run([script, *args], capture_output=True, text=True, env=env, check=True)
    assert ran.stderr == ""
    return ran.stdout.split("\0")[:-1]


@pytest.mark.parametrize("args, given", [
    ([], [f"/t/tmp.{X}"]),
    (["-d"], ["-d", f"/t/tmp.{X}"]),
    (["-q", "-d", "-u"], ["-qdu", f"/t/tmp.{X}"]),
    (["-dq"], ["-dq", f"/t/tmp.{X}"]),
    (["-t", "foo"], [f"/t/foo.{X}"]),
    (["-tfoo"], [f"/t/foo.{X}"]),
    (["-d", "-t", "foo"], ["-d", f"/t/foo.{X}"]),
    (["-dt", "foo"], ["-d", f"/t/foo.{X}"]),
    (["-dtfoo"], ["-d", f"/t/foo.{X}"]),
    (["-t", "foo.XXXX"], [f"/t/foo.XXXX.{X}"]),
    (["-t", "a b"], [f"/t/a b.{X}"]),
    (["-t", "a/b"], [f"/t/a/b.{X}"]),                   # macOS's own takes the slash too, and says there is no such folder
    (["-t", "a", "-t", "b"], [f"/t/b.{X}"]),
    (["-t", "-d"], [f"/t/-d.{X}"]),
    (["-t", "$(id)`id`"], [f"/t/$(id)`id`.{X}"]),
    (["--directory", "--quiet", "--dry-run"], ["-dqu", f"/t/tmp.{X}"]),
    (["--"], [f"/t/tmp.{X}"]),
])
def test_without_a_template_and_with_a_prefix_it_gives_one_in_the_runs_temp_folder(tmp_path, args, given):
    *flags, template = given
    assert _passes_on(tmp_path, *args) == [*flags, "--", template]
    assert _passes_on(tmp_path, *args, temp="/t/") == [*flags, "--", template]


@pytest.mark.parametrize("args", [
    ["x.XXXX"], ["/a/x.XXXX"], ["-d", "/a/x.XXXX"], ["-u", "a.XX", "b.XX"], ["--", "-x.XXXX"], ["-"], [""],
    ["-t", "foo", "x.XXXX"], ["-p", "/a"], ["-d", "-p", "/a"], ["-p/a"], ["-p", "/a", "-t", "foo"], ["-dp", "/a"],
    ["--tmpdir"], ["--tmpdir=/a"], ["--tmpdir=/a", "-d"], ["-t"], ["-dt"], ["-x"], ["--help"], ["--suffix=.txt"], ["--dir"],
])
def test_every_other_call_goes_through_unchanged(tmp_path, args):
    assert _passes_on(tmp_path, *args) == args


@pytest.mark.parametrize("temp", [None, "", "rel", "./rel"])
def test_so_does_every_call_with_no_temp_folder_of_its_own(tmp_path, temp):
    for args in ([], ["-d"], ["-t", "foo"], ["-dq", "-t", "a b"]):
        assert _passes_on(tmp_path, *args, temp=temp) == args


def test_it_is_executable_and_the_packaged_app_has_it_so():
    assert os.access(OURS, os.X_OK) and [p.name for p in OURS.parent.iterdir()] == ["mktemp"]
    entry = subprocess.run(["git", "ls-files", "-s", str(OURS)], cwd=ROOT, capture_output=True, text=True).stdout
    assert entry.startswith("100755 ") or not entry
    spec, stage = ((ROOT / "packaging" / name).read_text() for name in ("arslan-server.spec", "stage_sidecar.sh"))
    assert '(os.path.join(ROOT, "server", "resources", "sandbox_bin", "mktemp"), "server/resources/sandbox_bin")' in spec
    # PyInstaller's docs don't promise a data file's mode: set again, and a missing file ends the build (set -e)
    assert 'chmod +x "$DEST/arslan-server" "$DEST/_internal/server/resources/sandbox_bin/mktemp"\n' in stage
    assert "\nset -euo pipefail\n" in stage


async def test_only_a_command_in_the_sandbox_finds_it(tmp_path, monkeypatch):
    monkeypatch.setattr(command_sandbox, "wrapper", lambda cwd, **kw: ["/usr/bin/env"])
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    found = {inside: (await terminal_exec.run("echo $PATH", cwd=tmp_path, sandbox=inside, offline=True,
                                              timeout_s=20))["stdout"].strip().split(":") for inside in (True, False)}
    assert found[True][0] == str(OURS.parent) and str(OURS.parent) not in found[True][1:] + found[False]
    monkeypatch.setattr(command_sandbox, "wrapper", lambda cwd, **kw: [])
    monkeypatch.setattr(command_sandbox, "available", lambda: False)                        # none can start here
    bare = await terminal_exec.run("echo $PATH", cwd=tmp_path, sandbox=True, timeout_s=20)
    assert bare["sandbox"] == "unavailable" and str(OURS.parent) not in bare["stdout"]


def _note(output: str) -> str:
    result = terminal_exec.explain({"ok": False, "exit_code": 1, "stdout": "", "stderr": output, "cwd": "/w",
                                    "sandbox": "workspace", "error": "exit code 1"},
                                   cwd=Path("/w"), closed=[], mode="workspace", timed_out=False, command="sh install.sh")
    return result["note"]


def test_a_script_that_names_macos_own_is_told_the_closed_folder_and_a_template_first(monkeypatch):
    temp = "/var/folders/ab/c_d/T"
    monkeypatch.setattr(command_sandbox, "per_user_temp", lambda: Path(temp))
    for made in ("mkdtemp", "mkstemp"):
        note = _note(f"mktemp: {made} failed on {temp}/tmp.aB3: Operation not permitted\n")
        assert f"{temp}, macOS's temp folder for this user, is closed" in note and '"$TMPDIR/name.XXXXXX"' in note
        assert "write_also: [" not in note
        assert note.index("$TMPDIR/name") < note.index("outside_sandbox")
    for other in (f"mktemp: mkdtemp failed on {temp}/x/tmp.aB3: No such file or directory\nx: Operation not permitted\n",
                  "mktemp: mkdtemp failed on /Users/x/tmp.aB3: Operation not permitted\n",
                  f"cp: {temp}/x: Operation not permitted\n",
                  f"error: couldn't create cache file '{temp}/xcrun_db-Ab' (errno=Operation not permitted)\n"):
        assert "macOS's temp folder" not in _note(other), other


def test_that_folder_never_opens_and_a_folder_in_it_may(tmp_path, monkeypatch):
    temp = (tmp_path / "T").resolve()
    (temp / "tool").mkdir(parents=True)
    monkeypatch.setattr(command_sandbox, "per_user_temp", lambda: temp)
    assert write_also.refusal(temp, tmp_path / "w") and write_also.refusal(temp.parent, tmp_path / "w")
    assert write_also.offer(f"x: {temp}/a: Operation not permitted", tmp_path / "w") is None
    assert write_also.offer(f"x: {temp}/tool/a: Operation not permitted", tmp_path / "w") is not None
    assert write_also.refusal(OURS.parent, tmp_path / "w") and write_also.refusal(OURS.parent.parent, tmp_path / "w")
