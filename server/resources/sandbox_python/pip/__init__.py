"""v0.1.68: stands in front of the real pip in the commands sandbox and hands over to it at once.

The sandbox sets PIP_USE_DEPRECATED=legacy-certs, so that pip 24.2 and newer check certificates with their own bundle
instead of macOS's trust service, which is closed there (`terminal_exec._run`). An older pip refuses the value and ends
every command with exit 3, wherever the value comes from: its option parser checks the environment and each config file
against the same list, and neither parser nor list has another way in. So the choice can't be left to pip's own
settings; it is made here, where the pip that runs is known: this folder is first on PYTHONPATH, so `python -m pip` and
a venv's `pip` script both import this file first.

It takes itself off sys.path, imports the real pip in its place, and drops the variable when that pip's options don't
name the value. Any other value is a command's own and stays. Where PYTHONPATH isn't read (`python -I`, `python -E`) or
a command sets its own, nothing here runs and pip gets the variable as it is.

Run with Python 3.9 to 3.15. Delete it, with SANDBOX_PYTHON, once no Python in use comes with a pip older
than 24.2 (the Mac's own python3 has 21.2.4; Python 3.10 and 3.11 put 23 and 24.0 in their venvs).
"""
import importlib
import os
import pkgutil
import sys


def _hand_over():
    here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    sys.path[:] = [entry for entry in sys.path if not entry or os.path.realpath(entry) != here]
    del sys.modules["pip"]
    importlib.import_module("pip")          # the import system returns what is in sys.modules: the real one
    if os.environ.get("PIP_USE_DEPRECATED") != "legacy-certs":
        return
    try:
        options = pkgutil.get_data("pip", "_internal/cli/cmdoptions.py") or b""
    except OSError:                         # older than pip 18.1, which kept its options elsewhere
        options = b""
    if b"legacy-certs" not in options:
        del os.environ["PIP_USE_DEPRECATED"]


if __name__ == "pip":
    _hand_over()
