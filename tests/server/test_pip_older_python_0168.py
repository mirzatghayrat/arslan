"""v0.1.68: a pip older than 24.2 works in the commands sandbox, and a newer one still uses its own certificates.

The sandbox sets `PIP_USE_DEPRECATED=legacy-certs` (E16). A pip older than 24.2 refuses that value from the environment
and from any config file, and ends every command with exit 3, `pip --version` included: the Mac's own python3 (pip
21.2.4), and a venv of Python 3.10 or 3.11 (pip 23 and 24.0). `server/resources/sandbox_python/pip`, first on the
sandbox's PYTHONPATH, takes the value back when the pip that runs doesn't know it.

The real old pip here is the one this Python carries for its venvs (`ensurepip`), so no test needs the network.
"""
from __future__ import annotations

import ensurepip
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from server.services import command_sandbox, terminal_exec

seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                              reason="runs the real sandbox, which is macOS-only")
ROOT = Path(__file__).resolve().parents[2]
OPTIONS = "_internal/cli/cmdoptions.py"
#: What a pip gets when it runs: the variable, and which pip it is.
SHOW = "import os, pip; print(os.environ.get('PIP_USE_DEPRECATED'), pip.__version__, pip.__file__)"


def _env(*folders, value: str | None = "legacy-certs") -> dict:
    env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(map(str, folders))}
    return env if value is None else {**env, "PIP_USE_DEPRECATED": value}


def _python(*args: str, env: dict, cwd: Path) -> subprocess.CompletedProcess:
    # -S: without this environment's own packages, so only the pips a test names can be found
    return subprocess.run([sys.executable, "-S", *args], env=env, cwd=cwd, capture_output=True, text=True, timeout=60)


def _fake_pip(folder: Path, version: str, *choices: str) -> Path:
    """A pip as far as the shim looks: its version, its option file, and an entry point that shows what it was given."""
    package = folder / "pip"
    (package / "_internal" / "cli").mkdir(parents=True)
    (package / "__init__.py").write_text(f'__version__ = "{version}"\n')
    (package / "_internal" / "__init__.py").write_text("")
    (package / "_internal" / "cli" / "__init__.py").write_text("")
    (package / OPTIONS).write_text(f"choices = {list(choices)!r}\n")
    (package / "_internal" / "cli" / "main.py").write_text(f"def main():\n    {SHOW.replace('; ', chr(10) + '    ')}\n")
    (package / "__main__.py").write_text("from pip._internal.cli.main import main\nmain()\n")
    return folder


@pytest.fixture
def old(tmp_path):
    return _fake_pip(tmp_path / "old", "21.2.4", "legacy-resolver")


@pytest.fixture
def new(tmp_path):
    return _fake_pip(tmp_path / "new", "26.3.1", "legacy-resolver", "legacy-certs")


@pytest.fixture
def bundled(tmp_path):
    """The real pip this Python installs in its venvs, unpacked."""
    folder = Path(ensurepip.__file__).parent / "_bundled"
    [wheel] = folder.glob("pip-*.whl")
    zipfile.ZipFile(wheel).extractall(tmp_path / "bundled")
    return tmp_path / "bundled"


# The two ways a pip starts: `python -m pip`, and the `pip` script of a venv, which imports pip's main.
WAYS = [("-m", "pip"), ("-c", "from pip._internal.cli.main import main; main()")]


@pytest.mark.parametrize("way", WAYS, ids=["python -m pip", "the pip script"])
def test_an_old_pip_never_sees_the_value_and_a_new_one_does(old, new, tmp_path, way):
    shim = terminal_exec.SANDBOX_PYTHON
    ran = _python(*way, env=_env(shim, old), cwd=tmp_path)
    assert ran.stdout.split() == ["None", "21.2.4", str(old / "pip" / "__init__.py")], ran.stderr
    ran = _python(*way, env=_env(shim, new), cwd=tmp_path)
    assert ran.stdout.split() == ["legacy-certs", "26.3.1", str(new / "pip" / "__init__.py")], ran.stderr


def test_a_pip_without_that_option_file_never_sees_the_value(old, tmp_path):
    (old / "pip" / OPTIONS).unlink()        # before pip 18.1 it was elsewhere
    ran = _python("-m", "pip", env=_env(terminal_exec.SANDBOX_PYTHON, old), cwd=tmp_path)
    assert ran.stdout.split()[:2] == ["None", "21.2.4"], ran.stderr


def test_a_commands_own_value_is_left_alone(old, tmp_path):
    ran = _python("-m", "pip", env=_env(terminal_exec.SANDBOX_PYTHON, old, value="legacy-resolver"), cwd=tmp_path)
    assert ran.stdout.split()[0] == "legacy-resolver", ran.stderr


def test_a_python_without_pip_still_says_so(tmp_path):
    ran = _python("-m", "pip", "--version", env=_env(terminal_exec.SANDBOX_PYTHON), cwd=tmp_path)
    assert ran.returncode == 1 and "No module named" in ran.stderr and "pip" in ran.stderr, ran.stderr
    ran = _python("-c", "import pip", env=_env(terminal_exec.SANDBOX_PYTHON), cwd=tmp_path)
    assert "ModuleNotFoundError: No module named 'pip'" in ran.stderr, ran.stderr


def test_nothing_but_pip_is_in_the_folder_and_a_python_that_never_uses_pip_is_as_it_was(old, tmp_path):
    shim = terminal_exec.SANDBOX_PYTHON
    assert [p.name for p in shim.iterdir() if p.name != "__pycache__"] == ["pip"]
    ran = _python("-c", "import os, sys; print('pip' in sys.modules, os.environ['PIP_USE_DEPRECATED'])",
                  env=_env(shim, old), cwd=tmp_path)
    assert ran.stdout.split() == ["False", "legacy-certs"], ran.stderr


def test_the_real_pip_this_python_carries_runs_with_the_shim(bundled, tmp_path):
    """The control first: a real pip that doesn't know the value ends with exit 3 without the shim."""
    knows = "legacy-certs" in (bundled / "pip" / OPTIONS).read_text()
    plain = _python("-m", "pip", "--version", env=_env(bundled), cwd=tmp_path)
    assert plain.returncode == (0 if knows else 3), plain.stdout + plain.stderr
    ran = _python("-m", "pip", "--version", env=_env(terminal_exec.SANDBOX_PYTHON, bundled), cwd=tmp_path)
    assert ran.returncode == 0 and str(bundled) in ran.stdout, ran.stdout + ran.stderr


def test_the_packaged_app_carries_the_shim():
    """PyInstaller collects no .py file as data by itself, and a folder that isn't there is silently skipped."""
    assert (terminal_exec.SANDBOX_PYTHON / "pip" / "__init__.py").is_file()
    spec = (ROOT / "packaging" / "arslan-server.spec").read_text(encoding="utf-8")
    assert '"server", "resources", "sandbox_python", "pip", "__init__.py"), "server/resources/sandbox_python/pip"' in spec


# ── terminal_exec, in the real sandbox ───────────────────────────────────────

@pytest.fixture
def ws(tmp_path):
    folder = tmp_path / "ws"
    folder.mkdir()
    return Path(os.path.realpath(folder))


@pytest.mark.macos
@seatbelt
async def test_the_macs_own_python_and_a_venv_made_from_it_run_pip_in_the_sandbox(ws):
    result = await terminal_exec.run(
        "/usr/bin/python3 -m pip --version && /usr/bin/python3 -m venv v && v/bin/pip --version && "
        "v/bin/python -m pip list --format=freeze", cwd=ws, sandbox=True, offline=True, timeout_s=120)
    assert result["ok"] and result["sandbox"] == "workspace", result
    assert result["stdout"].count("(python 3.") == 2 and "\npip==" in result["stdout"], result


@pytest.mark.macos
@seatbelt
async def test_pythonpath_is_the_sandboxs_only_and_a_commands_own_wins(ws, monkeypatch):
    show = 'printf "[%s]\\n" "$PYTHONPATH"; PYTHONPATH=own sh -c \'echo "$PYTHONPATH"\''
    shown = await terminal_exec.run(show, cwd=ws, sandbox=True, offline=True, timeout_s=60)
    assert shown["stdout"].split("\n")[:2] == [f"[{terminal_exec.SANDBOX_PYTHON}]", "own"], shown
    outside = await terminal_exec.run(show, cwd=ws, sandbox=False, hold_run_later=True, timeout_s=60)
    assert outside["stdout"].split()[0] == "[]", outside
    from server.services import sandbox_proxy

    async def port():
        return 9

    async def allowed():
        return True
    monkeypatch.setattr(sandbox_proxy, "port", port)
    monkeypatch.setattr(terminal_exec, "trust_service_allowed", allowed)
    trusted = await terminal_exec.run(show, cwd=ws, sandbox=True, timeout_s=60)
    assert trusted["stdout"].split()[0] == "[]", trusted
