"""#1214: no product code starts a process with the secrets `env_scrub` took off the environment.

`env_scrub.scrub()` takes them off the C environment block and leaves Python's `os.environ` whole (so this process
keeps reading them). A child then gets them back three ways, each measured on #1217 by the Mac max review:
- an environment built from `os.environ` (a copy, `dict(...)`, `{**os.environ}`, a comprehension over its items),
  passed as `env=`: what git and gh got before #1214 (`git_changes`);
- `close_fds=False` with no `env=`: CPython on macOS then starts the child with `posix_spawn`, which passes
  `os.environ` rather than the C block (`subprocess._USE_POSIX_SPAWN`; a scrubbed process's child got the secret);
- `os.posix_spawn` / `os.posix_spawnp` called directly.
So, read from the code (the AST of server/, arslan/ and the frozen entry), by property rather than by spelling (the audit
on 485abe073 found 15 of 20 spellings missed by the first version):
- `os.environ` / `os.environb` (under any name `os` is imported as) is used only by key: `[key]` (read, set, del),
  `.get`, `.pop`, `.setdefault`, `.update` (writes in) and `in`; any other use, as a whole value (passed, copied,
  merged, iterated, aliased), is a finding, except in the functions in ALLOWED, each with its reason;
- `close_fds` is never set to anything but a literal True (in a call or a dict of arguments);
- nothing names `posix_spawn*`, and nothing fetches `environ` by `getattr` or imports it from `os`.
Third-party libraries aren't read here.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
#: (file, function) -> why using os.environ as a whole value there hands no secret to a child.
ALLOWED = {
    ("server/env_scrub.py", "inherited"): "the copy for a child, less every secret-named variable",
    ("server/env_scrub.py", "scrub"): "reads names only, to say what may be left",
    ("server/env_scrub.py", "_scrub"): "reads names only, to find what to take off",
    ("server/mcp/spawn_env.py", "child_environment"): "copies only _AMBIENT_KEYS, by name",
    ("server/mcp/proxy_resolve.py", "resolve_proxy"): "asks whether a proxy variable is set; starts nothing",
    ("packaging/server_entry.py", "_sanitize_env"): "reads names only, to drop ARSLAN_RUN_MAX_*",
    ("arslan/llm/providers/anthropic_provider.py", "_first_party_hosts"): "reads one key from it or from `env`",
}
_KEYED = {"get", "pop", "setdefault", "update"}
_SPAWN = "posix_spawn"


def _product_files() -> list[Path]:
    files = [*sorted((ROOT / "server").rglob("*.py")), *sorted((ROOT / "arslan").rglob("*.py")),
             ROOT / "packaging" / "server_entry.py"]
    return [f for f in files if "__pycache__" not in f.parts]


def findings(source: str, rel: str) -> list[str]:
    """What in `source` (the file at `rel`) can start a child with the secrets back, as the module says."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    modules = ("os", "posix", "nt")                  # os, and what it is built on (`posix.environ` is the same dict)
    aliases = set(modules) | {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
                              for a in n.names if a.name in modules}

    def function_of(node) -> str:
        while node in parents:
            node = parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node.name
        return ""

    def by_key(node) -> bool:
        parent = parents.get(node)
        return (isinstance(parent, ast.Subscript) and parent.value is node) or \
            (isinstance(parent, ast.Attribute) and parent.value is node and parent.attr in _KEYED) or \
            (isinstance(parent, ast.Compare) and node in parent.comparators
             and all(isinstance(op, (ast.In, ast.NotIn)) for op in parent.ops))

    def not_true(value) -> bool:
        return not (isinstance(value, ast.Constant) and value.value is True)

    found = []
    for node in ast.walk(tree):
        where = f"{rel}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Attribute) and node.attr in ("environ", "environb") and \
                isinstance(node.value, ast.Name) and node.value.id in aliases and not by_key(node) and \
                (rel, function_of(node)) not in ALLOWED:
            found.append(f"{where} os.{node.attr} as a whole value")
        if isinstance(node, ast.keyword) and node.arg == "close_fds" and not_true(node.value):
            found.append(f"{where} close_fds not True")
        if isinstance(node, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == "close_fds" and not_true(v)
                                              for k, v in zip(node.keys, node.values)):
            found.append(f"{where} close_fds not True")
        if (isinstance(node, ast.Attribute) and node.attr.startswith(_SPAWN)) or \
                (isinstance(node, ast.Name) and node.id.startswith(_SPAWN)) or \
                (isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith(_SPAWN)):
            found.append(f"{where} {_SPAWN}")
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "getattr" and any(
                isinstance(a, ast.Constant) and a.value in ("environ", "environb") for a in node.args):
            found.append(f"{where} getattr environ")
        # The module reached other than by its name: its namespace, or the module looked up.
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and \
                node.slice.value in ("environ", "environb"):
            found.append(f"{where} ['{node.slice.value}']")
        if isinstance(node, ast.Attribute) and node.attr == "__dict__" and isinstance(node.value, ast.Name) and \
                node.value.id in aliases:
            found.append(f"{where} {node.value.id}.__dict__")
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "vars" and any(
                isinstance(a, ast.Name) and a.id in aliases for a in node.args):
            found.append(f"{where} vars({node.args[0].id})")
        if isinstance(node, ast.Constant) and node.value in modules and isinstance(parents.get(node), ast.Subscript) \
                and ast.unparse(parents[node].value) == "sys.modules":
            found.append(f"{where} sys.modules['{node.value}']")
        if isinstance(node, ast.Call) and ast.unparse(node.func) in ("importlib.import_module", "import_module",
                                                                      "__import__") and any(
                isinstance(a, ast.Constant) and a.value in modules for a in node.args):
            found.append(f"{where} {ast.unparse(node.func)}({node.args[0].value!r})")
        if isinstance(node, ast.Attribute) and node.attr in ("environ", "environb") and \
                isinstance(node.value, (ast.Subscript, ast.Call)):
            found.append(f"{where} ….{node.attr}")
        if isinstance(node, ast.ImportFrom) and node.module in modules and any(
                a.name in ("environ", "environb") or a.name.startswith(_SPAWN) for a in node.names):
            found.append(f"{where} from os import {', '.join(a.name for a in node.names)}")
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
    "subprocess.run(['x'], close_fds=flag)",
    "subprocess.run(['x'], **{'close_fds': False})",
    "os.posix_spawn('/bin/x', ['x'], {})",
    "os.posix_spawnp('x', ['x'], {})",
    "spawn = getattr(os, 'posix_spawn')",
    "e = getattr(os, 'environ')",
    "from os import posix_spawn",
    "from os import environ",
    "subprocess.run(['x'], env=os.environ)",
    "subprocess.run(['x'], env=os.environ.copy())",
    "subprocess.run(['x'], env=dict(os.environ))",
    "subprocess.run(['x'], env={**os.environ, 'A': '1'})",
    "subprocess.run(['x'], env=os.environ | {'A': '1'})",
    "env = {k: v for k, v in os.environ.items() if k != 'GIT_DIR'}",   # git_changes before #1214
    "e = os.environ",
    "os.execve('/bin/x', ['x'], os.environ)",
    "os.spawnve(os.P_WAIT, '/bin/x', ['x'], os.environ)",
    "subprocess.run(['x'], env=os.environb)",
    "env.update(os.environ)",
    "env = collections.ChainMap({}, os.environ)",
    "env = copy.copy(os.environ)",
    "names = [*os.environ]",
    "keys = list(os.environ)",
    # Reached other than by the name os (the Mac max review on 4233244c4).
    "env = vars(os)['environ']",
    "env = os.__dict__['environ']",
    "env = sys.modules['os'].environ",
    "env = sys.modules['posix'].environ",
    "env = importlib.import_module('os').environ",
    "env = __import__('os').environ",
    "from posix import environ",
], ids=lambda line: line[:40])
def test_each_way_back_is_caught(line):
    """The mutation check: each form, alone in a function anywhere in product code, is a finding."""
    assert findings(f"import os, subprocess\ndef f():\n    {line}\n", "server/services/any.py"), line


def test_os_under_another_name_is_caught():
    assert findings("import os as o, subprocess\ndef f():\n    subprocess.run(['x'], env=o.environ)\n", "server/x.py")
    assert findings("import posix, subprocess\ndef f():\n    subprocess.run(['x'], env=posix.environ)\n",
                    "server/x.py")
    assert findings("import posix as p\ndef f():\n    return dict(p.environ)\n", "server/x.py")


@pytest.mark.parametrize("line", [
    "subprocess.run(['x'])",
    "subprocess.run(['x'], close_fds=True)",
    "subprocess.run(['x'], env={'PATH': '/usr/bin'})",
    "subprocess.run(['x'], env=env_scrub.inherited(drop=('A',)))",
    "value = os.environ.get('A')",
    "value = os.environ['A']",
    "os.environ['A'] = '1'",
    "os.environ.pop('A', None)",
    "os.environ.update(A='1')",
    "here = 'A' in os.environ",
    "env = {key: os.environ[key] for key in KEYS if os.environ.get(key)}",
], ids=lambda line: line[:40])
def test_what_keeps_the_secrets_out_is_not_a_finding(line):
    assert not findings(f"import os, subprocess\ndef f():\n    {line}\n", "server/services/any.py"), line


def test_the_allowance_is_for_its_own_function_only():
    source = "import os\ndef inherited():\n    return {k: v for k, v in os.environ.items()}\n"
    assert not findings(source, "server/env_scrub.py")
    assert findings(source.replace("inherited", "other"), "server/env_scrub.py")
    assert findings(source, "server/services/elsewhere.py")
