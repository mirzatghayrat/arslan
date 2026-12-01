"""Where the bench proxy gets its key (start_proxy.sh) and what it says when the key is rejected (meter.py).
Only dummy values are used; no real key is read or printed."""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path


from scripts.kernel_bench import meter

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/kernel_bench/start_proxy.sh"
DUMMY = "dummy-not-a-key-0000"


def _check(tmp_path: Path, security_prints: str | None, env_key: str | None, *args: str) -> subprocess.CompletedProcess:
    """Run `start_proxy.sh --check-key` with stand-in `security` and `zsh` on PATH and a HOME of its own."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    body = f'echo "{security_prints}"' if security_prints is not None else "exit 44"
    (bin_dir / "security").write_text(f'#!/bin/sh\n[ "$1" = find-generic-password ] || exit 2\necho "$@" >> {tmp_path}/argv\n{body}\n')
    (bin_dir / "security").chmod(0o755)
    # A stand-in `zsh` too: CI's Linux runner has none. It reads $HOME/.zshrc as an interactive zsh would, prints a
    # profile line first (the marker must skip it), then the marked value of the variable named in $KEYVAR.
    (bin_dir / "zsh").write_text(
        '#!/bin/sh\n[ "$1" = -i ] && [ "$2" = -c ] || exit 2\n[ -f "$HOME/.zshrc" ] && . "$HOME/.zshrc"\n'
        'echo "Restored session: stand-in"\neval "v=\\${$KEYVAR:-}"\nprintf "\\n__ARSLAN_KEY__%s\\n" "$v"\n')
    (bin_dir / "zsh").chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "USER": "benchuser",
           "BENCH_ROOT": str(tmp_path / "root")}
    if env_key is not None:
        (tmp_path / ".zshrc").write_text(f"export ARSLAN_SPIKE_ANTHROPIC_KEY={env_key}\nexport ARSLAN_SPIKE_DEEPSEEK_KEY={env_key}\n")
    return subprocess.run(["bash", str(SCRIPT), "--check-key", *args], capture_output=True, text=True, env=env, timeout=30)


def test_the_key_comes_from_the_keychain_first(tmp_path):
    res = _check(tmp_path, DUMMY, None, "anthropic")
    assert res.returncode == 0 and "Keychain service arslan-bench-anthropic" in res.stdout
    assert DUMMY not in res.stdout + res.stderr
    assert "-a benchuser -s arslan-bench-anthropic -w" in (tmp_path / "argv").read_text()
    res = _check(tmp_path, DUMMY, None)
    assert "Keychain service arslan-bench-deepseek" in res.stdout and DUMMY not in res.stdout + res.stderr


def test_the_env_var_is_the_fallback_and_a_missing_key_says_where_to_put_it(tmp_path):
    res = _check(tmp_path, None, DUMMY, "anthropic")
    assert res.returncode == 0 and "$ARSLAN_SPIKE_ANTHROPIC_KEY" in res.stdout and DUMMY not in res.stdout
    (tmp_path / ".zshrc").unlink()
    res = _check(tmp_path, None, None, "anthropic")
    assert res.returncode == 1 and "arslan-bench-anthropic" in res.stdout and "ARSLAN_SPIKE_ANTHROPIC_KEY" in res.stdout


def test_a_key_with_whitespace_is_refused(tmp_path):
    res = _check(tmp_path, "two words", None, "anthropic")
    assert res.returncode == 1 and "spaces or line breaks" in res.stdout and "two words" not in res.stdout


def test_a_401_says_the_key_was_rejected_once_and_never_prints_it(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(meter, "KEY", DUMMY)
    monkeypatch.setattr(meter, "LOG", str(tmp_path / "usage.jsonl"))
    monkeypatch.setitem(meter._KEY_WARNED, "done", False)
    acc = {"hit": 0, "miss": 0, "out": 0}
    asyncio.run(meter.record("c1", "/v1/messages", "claude-sonnet-5", acc, 200, 0.0))
    assert capsys.readouterr().err == ""
    for _ in range(2):
        asyncio.run(meter.record("c1", "/v1/messages", "claude-sonnet-5", acc, 401, 0.0))
    err = capsys.readouterr().err
    assert err.count("rejected the bench key") == 1 and "expired or revoked" in err and DUMMY not in err


def test_the_script_never_echoes_the_key_variable():
    text = SCRIPT.read_text()
    assert 'echo "$KEY"' not in text and "echo $KEY" not in text and "set -x" not in text
