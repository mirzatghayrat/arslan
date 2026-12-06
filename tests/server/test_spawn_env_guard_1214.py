"""#1214: no product code starts a process with the secrets `env_scrub` took off the environment.

`env_scrub.scrub()` takes them off the C environment block and leaves Python's `os.environ` whole (so this process
keeps reading them). A child then gets them back three ways, each measured on #1217 by the Mac max review:
- an environment built from `os.environ` (a copy, `dict(...)`, `{**os.environ}`, a comprehension over its items),
  passed as `env=`: what git and gh got before #1214 (`git_changes`);
- `close_fds=False` with no `env=`: CPython on macOS then starts the child with `posix_spawn`, which passes
  `os.environ` rather than the C block (`subprocess._USE_POSIX_SPAWN`; a scrubbed process's child got the secret);
- `os.posix_spawn` / `os.posix_spawnp` called directly.
So, read from the code (the AST of server/, arslan/ and the frozen entry), none of these appear, except
`env_scrub.inherited` (less what was taken off) and the MCP allowlist (`spawn_env.child_environment`, by name).
Third-party libraries aren't read here.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
#: (file, function): where a copy of os.environ is the point, and what keeps the secrets out of it.
ALLOWED = {
    ("server/env_scrub.py", "inherited"),               # less what scrub took off
    ("server/mcp/spawn_env.py", "child_environment"),   # only _AMBIENT_KEYS, by name
}


def _product_files() -> list[Path]:
    files = [*sorted((ROOT / "server").rglob("*.py")), *sorted((ROOT / "arslan").rglob("*.py")),
             ROOT / "packaging" / "server_entry.py"]
    return [f for f in files if "__pycache__" not in f.parts]


def _is_os_environ(node) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "environ" and isinstance(node.value, ast.Name) \
        and node.value.id == "os"


def _copies_environ(node) -> bool:
    """`os.environ` itself, `os.environ.copy()`, `dict(os.environ…)`, `{**os.environ}`, `{… for … in os.environ…}`."""
    if _is_os_environ(node):
        return True
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in ("copy", "items") and _is_os_environ(func.value):
            return True
        if isinstance(func, ast.Name) and func.id == "dict" and any(
                _copies_environ(a) for a in [*node.args, *(k.value for k in node.keywords if k.arg is None)]):
            return True
    if isinstance(node, ast.Dict):
        return any(key is None and _copies_environ(value) for key, value in zip(node.keys, node.values))
    if isinstance(node, ast.DictComp):
        return any(_copies_environ(g.iter) for g in node.generators)
    return False


def findings(source: str, rel: str) -> list[str]:
    """What in `source` (the file at `rel`) can start a child with the secrets back, as the module says."""
    tree = ast.parse(source)
    found = []
    stack: list[str] = []

    def visit(node):
        named = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        if named:
            stack.append(node.name)
        where = f"{rel}:{getattr(node, 'lineno', '?')}"
        inside = (rel, stack[-1] if stack else "") in ALLOWED
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "close_fds" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                    found.append(f"{where} close_fds=False")
                if kw.arg == "env" and _copies_environ(kw.value):
                    found.append(f"{where} env= a copy of os.environ")
        if isinstance(node, ast.Attribute) and node.attr in ("posix_spawn", "posix_spawnp"):
            found.append(f"{where} {node.attr}")
        if isinstance(node, ast.ImportFrom) and node.module == "os" and any(
                a.name in ("posix_spawn", "posix_spawnp", "environ") for a in node.names):
            found.append(f"{where} from os import {', '.join(a.name for a in node.names)}")
        if isinstance(node, (ast.Dict, ast.DictComp)) and _copies_environ(node) and not inside:
            found.append(f"{where} a copy of os.environ")
        if isinstance(node, ast.Call) and _copies_environ(node) and not inside and not (
                isinstance(node.func, ast.Attribute) and node.func.attr == "items"):
            found.append(f"{where} a copy of os.environ")
        for child in ast.iter_child_nodes(node):
            visit(child)
        if named:
            stack.pop()

    visit(tree)
    return sorted(set(found))


def test_no_product_code_starts_a_child_with_the_scrubbed_secrets_back():
    found = []
    for path in _product_files():
        found += findings(path.read_text(), path.relative_to(ROOT).as_posix())
    assert not found, found


def test_the_allowed_places_still_exist():
    """An allowance for a function that was renamed would let its replacement through unread."""
    for rel, function in ALLOWED:
        tree = ast.parse((ROOT / rel).read_text())
        assert any(isinstance(n, ast.FunctionDef) and n.name == function for n in ast.walk(tree)), (rel, function)


@pytest.mark.parametrize("line", [
    "subprocess.run(['x'], close_fds=False)",
    "os.posix_spawn('/bin/x', ['x'], {})",
    "os.posix_spawnp('x', ['x'], {})",
    "from os import posix_spawn",
    "from os import environ",
    "subprocess.run(['x'], env=os.environ)",
    "subprocess.run(['x'], env=os.environ.copy())",
    "subprocess.run(['x'], env=dict(os.environ))",
    "subprocess.run(['x'], env=dict(os.environ, A='1'))",
    "subprocess.run(['x'], env={**os.environ, 'A': '1'})",
    "env = {k: v for k, v in os.environ.items() if k != 'GIT_DIR'}",   # git_changes before #1214
    "env = os.environ.copy()",
    "env = dict(**os.environ)",
], ids=lambda line: line[:40])
def test_each_way_back_is_caught(line):
    """The mutation check: each form, alone in a function anywhere in product code, is a finding."""
    assert findings(f"import os, subprocess\ndef f():\n    {line}\n", "server/services/any.py"), line


@pytest.mark.parametrize("line", [
    "subprocess.run(['x'])",
    "subprocess.run(['x'], env={'PATH': '/usr/bin'})",
    "subprocess.run(['x'], env=env_scrub.inherited(drop=('A',)))",
    "value = os.environ.get('A')",
    "names = [*os.environ]",
    "env = {key: os.environ[key] for key in KEYS if os.environ.get(key)}",
], ids=lambda line: line[:40])
def test_what_keeps_the_secrets_out_is_not_a_finding(line):
    assert not findings(f"import os, subprocess\ndef f():\n    {line}\n", "server/services/any.py"), line


def test_the_allowance_is_for_its_own_function_only():
    source = "import os\ndef inherited():\n    return {k: v for k, v in os.environ.items()}\n"
    assert not findings(source, "server/env_scrub.py")
    assert findings(source.replace("inherited", "other"), "server/env_scrub.py")
    assert findings(source, "server/services/elsewhere.py")
