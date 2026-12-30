"""Arslan's `mktemp` under the real commands profile: an installer's `mktemp -d` works in the run's temp folder, and nothing
a command may write reaches the program itself, or the `pip` of `SANDBOX_PYTHON`, also where Arslan's own files are its work folder."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, execution_context, terminal_exec, write_also
from tests.server.sbx.test_net_a_proxy import _fresh  # noqa: F401
from tests.server.sbx.test_write_also_kernel import _open, _run, home  # noqa: F401

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")


@pytest.mark.macos
@macos
async def test_mktemp_without_a_template_makes_it_in_the_runs_temp_folder(home):  # noqa: F811
    made = await _run('for a in "" -d "-t rustup" "-d -t x"; do p=$(mktemp $a) && [ -e "$p" ] && [ "${p#"$TMPDIR"/}" != "$p" ] '
                      '&& rm -r "$p" || exit 9; done; sh -c "mktemp -d" >/dev/null && echo made', home)
    assert made["ok"] and made["stdout"] == "made\n", made
    named = await _run("/usr/bin/mktemp -d", home)
    temp = str(command_sandbox.per_user_temp()).removeprefix("/private")            # as mktemp prints it
    assert not named["ok"] and f"{temp}, macOS's temp folder" in named["note"] and "write_also: [" not in named["note"], named
    assert (await _run('rm -r "$(/usr/bin/mktemp -d "$TMPDIR/name.XXXXXX")"', home))["ok"]


@pytest.mark.macos
@macos
async def test_no_command_writes_it_where_arslans_files_are_the_work_folder(home, monkeypatch):  # noqa: F811
    tree = home / "Documents/arslan"
    ours = tree / "server/resources/sandbox_bin"
    shutil.copytree(command_sandbox.SANDBOX_BIN, ours)
    (tree / "plain").write_text("x\n")
    before = (ours / "mktemp").read_bytes()
    monkeypatch.setattr(command_sandbox, "SANDBOX_BIN", ours)
    assert command_sandbox.SANDBOX_PYTHON == terminal_exec.SANDBOX_PYTHON
    python = ours.with_name("sandbox_python")
    shutil.copytree(command_sandbox.SANDBOX_PYTHON, python, ignore=shutil.ignore_patterns("__pycache__"))
    pip = (python / "pip/__init__.py").read_bytes()
    monkeypatch.setattr(command_sandbox, "SANDBOX_PYTHON", python)

    async def run(line, folders=()):
        with _open(folders), execution_context.bind_run(63):
            return await terminal_exec.run(line, cwd=tree, sandbox=True, timeout_s=60)
    assert (await run('echo y > plain && command -v mktemp && rm "$(mktemp)"'))["stdout"].strip() == str(ours / "mktemp")
    for line in ("echo x >> {o}/mktemp", "rm {o}/mktemp", "echo x > n && mv -f n {o}/mktemp", "chmod -x {o}/mktemp",
                 "echo x > {o}/uname", "mv {o} {t}/b", "mv {t}/server {t}/b", "mv {t}/server/resources {t}/b", "rm -rf {o}"):
        assert not (await run(line.format(o=ours, t=tree)))["ok"], line
        assert (ours / "mktemp").read_bytes() == before and [p.name for p in ours.iterdir()] == ["mktemp"], line
    for line in ("echo x >> {p}/pip/__init__.py", "rm {p}/pip/__init__.py", "echo x > {p}/json.py", "mkdir {p}/pip/__pycache__",
                 "mv {p}/pip {t}/b", "mv {p} {t}/b", "rm -rf {p}"):
        assert not (await run(line.format(p=python, t=tree)))["ok"], line
        assert [str(p.relative_to(python)) for p in sorted(python.rglob("*"))] == ["pip", "pip/__init__.py"], line
        assert (python / "pip/__init__.py").read_bytes() == pip, line
    assert write_also.refusal(python, home / "project")
    assert write_also.refusal(ours, home / "project") and write_also.refusal(tree, home / "project")


@pytest.mark.macos
@macos
async def test_it_runs_with_arslan_in_a_folder_closed_to_commands(home, monkeypatch):  # noqa: F811
    ours: Path = home / "closed/arslan/sandbox_bin"
    shutil.copytree(command_sandbox.SANDBOX_BIN, ours)
    shutil.copytree(command_sandbox.SANDBOX_PYTHON, ours.with_name("sandbox_python"))
    (ours.parent / "other").write_text("x\n")
    monkeypatch.setattr(command_sandbox, "SANDBOX_BIN", ours)
    monkeypatch.setattr(command_sandbox, "SANDBOX_PYTHON", ours.with_name("sandbox_python"))
    real = command_sandbox.commands_profile
    monkeypatch.setattr(command_sandbox, "commands_profile",
                        lambda *a, **kw: real(*a, **{**kw, "closed": [*kw.get("closed", ()), home / "closed"]}))
    ran = await _run('rm "$(mktemp)" && echo ran', home)
    assert ran["stdout"] == "ran\n", ran
    assert (await _run(f"cat '{ours.parent}/sandbox_python/pip/__init__.py'", home))["ok"]
    assert not (await _run(f"cat '{ours.parent}/other'", home))["ok"]
