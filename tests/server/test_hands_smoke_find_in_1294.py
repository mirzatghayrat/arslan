"""#1294: the Hands smoke's `find_in` opened a folded line only when its role was list, outline or table. On the
agent-desktop pin 9f7273a2 Finder's rows sit under a folded line of another role (or one level deeper), so the check
"Finder: the file is seen in its window" failed while the model, which follows any "… inside" hint, found the file.
Now `find_in` follows every hint, a few levels deep, and prints the role it opened. Outlines here are synthetic.
"""
import asyncio
import importlib
import os
import shutil
import sys

import pytest


@pytest.fixture(scope="module")
def smoke():
    # The script points the data folder at a fresh temp folder when imported; the test process keeps its own.
    saved = dict(os.environ)
    path = list(sys.path)
    try:
        module = importlib.import_module("scripts.hands_smoke")
    finally:
        os.environ.clear()
        os.environ.update(saved)
        sys.path[:] = path
    yield module
    shutil.rmtree(module._DATA, ignore_errors=True)


class _Look:
    """desktop_look over a fixed outline: each ref opens to the lines in `parts`."""

    def __init__(self, parts: dict[str, str]):
        self.parts, self.opened = parts, []

    async def execute(self, args: dict) -> dict:
        self.opened.append(args.get("ref"))
        return {"text": self.parts.get(args.get("ref"), "")}


HINT = "… 3 inside: look with ref to open"


def _find(smoke, top: str, parts: dict[str, str]):
    look = _Look(parts)
    return asyncio.run(smoke.find_in(look, "Finder", "w", {"text": top}, "draft.txt")), look


def test_a_folded_line_of_any_role_is_opened(smoke, capsys):
    top = f"window “w” [@sa:e1]\n  group [@sa:e2] {HINT}\n"
    found, look = _find(smoke, top, {"@sa:e2": "row [@sa:e3]\n  cell “draft.txt” [@sa:e4]\n"})
    assert found == "@sa:e4" and look.opened == ["@sa:e2"]
    assert "group" in capsys.readouterr().out                 # the log names the role it opened


def test_rows_one_level_deeper_are_found(smoke):
    top = f"window “w” [@sa:e1]\n  splitter group [@sa:e2] {HINT}\n"
    parts = {"@sa:e2": f"scroll area [@sa:e5] {HINT}\n", "@sa:e5": "cell “draft.txt” [@sa:e6]\n"}
    found, look = _find(smoke, top, parts)
    assert found == "@sa:e6" and look.opened == ["@sa:e2", "@sa:e5"]


def test_a_list_still_opens_and_a_hit_in_the_first_look_needs_no_more(smoke):
    found, look = _find(smoke, f"list [@sa:e2] {HINT}\n", {"@sa:e2": "cell “draft.txt” [@sa:e3]\n"})
    assert found == "@sa:e3"
    found, look = _find(smoke, f"cell “draft.txt” [@sa:e9]\ngroup [@sa:e2] {HINT}\n", {})
    assert found == "@sa:e9" and look.opened == []


def test_the_walk_is_bounded_and_never_opens_a_ref_twice(smoke):
    # A cycle (a ref whose part lists itself) and a long chain both end with None, in a bounded number of looks.
    parts = {f"@sa:e{i}": f"group [@sa:e{i + 1}] {HINT}\ngroup [@sa:e{i}] {HINT}\n" for i in range(2, 60)}
    found, look = _find(smoke, f"group [@sa:e2] {HINT}\n", parts)
    assert found is None and len(look.opened) == len(set(look.opened)) <= smoke.FIND_IN_LOOKS
