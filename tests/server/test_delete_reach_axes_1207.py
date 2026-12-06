"""#1207 (round 3's fix push): the audit's axes, generated. A: where a `cd` leaves the folder (17 shapes x 10 joins x 2
targets), against `/bin/bash` with a logging `rm` (nothing is deleted): `reach` never refuses where bash deletes nothing
outside. B: nesting never raises and stays within the budget. C: find's -H/-L/-P spellings x starts, against BSD
find's rule (the last of the three wins). D: glob walks: bounded, and no folder outside the work folder is listed."""
from __future__ import annotations

import itertools
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from server.services import command_sandbox, delete_to_trash as dt

SHAPES = ["cd {X}", "{{ cd {X}; }}", "( cd {X} )", "while false; do cd {X}; done", "while true; do cd {X}; break; done",
          "for d in a; do cd {X}; done", "if false; then cd {X}; fi", "if true; then cd {X}; fi",
          "if false; then :; else cd {X}; fi", "until cd {X}; do :; done", "true || cd {X}", "false && cd {X}",
          "true && cd {X}", "! cd {X}", "cd {X} || exit", "while read l; do cd {X}; done <<< a",
          "ls | while read d; do cd {X}; done"]
JOINS = ["; ", "\n", " && ", " || ", " | cat; ", " & ", " | cat\n", "; true; ", " && true; ", " &\n"]


@pytest.fixture
def tree(tmp_path, monkeypatch):
    home = Path(os.path.realpath(tmp_path)) / "h"
    ws = home / "proj"
    for d in (ws / "build", home / "Documents" / "build", home / "outdir" / "build"):
        d.mkdir(parents=True)
    (ws / "link").symlink_to(home / "outdir")
    (ws / "a.tmp").write_text("t")
    (ws / "file").write_text("f")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".arslan"])
    return home, ws


def _bash_deletes_outside(command: str, home: Path, ws: Path, fake: Path) -> bool | None:
    log = fake / "log"
    log.write_text("")
    done = subprocess.run(["/bin/bash", "--noprofile", "--norc", "-c", command], cwd=ws, capture_output=True,
                          text=True, timeout=10, env={"PATH": f"{fake}:/usr/bin:/bin", "HOME": str(home), "ZLOG": str(log)})
    if "syntax error" in done.stderr:
        return None
    real = os.path.realpath(ws)
    for line in log.read_text().splitlines():
        _, pwd, *args = line.split("\t")
        for arg in (a for a in args if not a.startswith("-")):
            joined = os.path.join(pwd, arg)
            path = os.path.join(os.path.realpath(os.path.dirname(joined)), os.path.basename(joined))
            if path == real or not path.startswith(real + "/"):
                return True
    return False


@pytest.mark.skipif(not shutil.which("bash"), reason="bash is the reference")
def test_a_where_a_cd_leaves_the_folder_matches_bash(tree, tmp_path):
    home, ws = tree
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "rm").write_text('#!/bin/sh\n{ printf "ZDEL\\t%s" "$(/bin/pwd -P)"; for a in "$@"; do printf "\\t%s" "$a"; '
                             'done; printf "\\n"; } >> "$ZLOG"\n')
    (fake / "rm").chmod(0o755)
    false = []
    for shape, join, target in itertools.product(SHAPES, JOINS, ["~/Documents", "link"]):
        command = shape.format(X=target) + join + "rm -rf build"
        outside = _bash_deletes_outside(command, home, ws, fake)
        found = dt.reach(command, ws)
        if outside is False and (found.outside or found.protected):
            false.append(command)
    assert false == []


@pytest.mark.parametrize("opening,closing", [('echo "$(echo ', ')"'), ("echo $(echo ", ")"), ("{ ", "; }"),
                                             ("( ", " )"), ("if true; then ", "; fi"), ("echo ${x:-", "}"),
                                             ("while false; do ", "; done")])
def test_b_nesting_never_raises_and_stays_in_budget(tree, opening, closing):
    _home, ws = tree
    for depth in (10, 600, 4000):
        start = time.monotonic()
        dt.reach(opening * depth + "rm -rf build" + closing * depth, ws)
        assert time.monotonic() - start < dt._BUDGET_S + 1.0, depth


def test_b_deep_substitutions_are_unsure_past_the_depth_bound(tree):
    _home, ws = tree
    nested = "echo $(" * (dt._MAX_DEPTH + 2) + "rm -rf ~/x" + ")" * (dt._MAX_DEPTH + 2)
    assert dt.reach(nested, ws) == dt.Reach((), (), True)


FLAGS = ["".join(x) for k in (1, 2, 3) for x in itertools.product(["-H ", "-L ", "-P "], repeat=k)] + \
        ["-HL ", "-LH ", "-HP ", "-PH ", "-LP ", "-PL ", "-HLP ", "-PHL "]


@pytest.mark.parametrize("flags", FLAGS)
@pytest.mark.parametrize("start", ["link", "link/", "build", "file", "*.tmp"])
def test_c_find_s_last_link_flag_wins(tree, flags, start):
    """BSD find: the last of -H, -L, -P wins. A start that is a link is the link with -P, reached through with -H or
    -L (-L is read as unsure: it walks through links everywhere); `link/` always reaches through."""
    _home, ws = tree
    mode = flags.replace("-", "").replace(" ", "")[-1]
    outside = start == "link/" or start == "link" and mode in "HL"
    found = dt.reach(f"find {flags}{start} -delete", ws)
    if not outside:
        assert not found.outside, found
    else:
        assert found.outside or found.unsure, found


def test_d_glob_walks_are_bounded_and_never_list_outside(tree, monkeypatch):
    home, ws = tree
    for a, b, c in itertools.product(range(6), range(6), range(6)):
        (ws / "t" / f"a{a}" / f"b{b}" / f"c{c}").mkdir(parents=True)
    listed = []
    real_listdir = os.listdir

    def counting(path="."):
        listed.append(os.path.realpath(path))
        return real_listdir(path)
    monkeypatch.setattr(dt.os, "listdir", counting)
    monkeypatch.setattr(dt, "_MAX_LISTED", 50)
    found = dt.reach("rm -rf " + " ".join(f"t/*/*/*/x{i}" for i in range(40)), ws)
    assert found == dt.Reach((), (), True)                       # past the listing budget: unsure (main's card)
    for command in (f"rm -rf {home}/outdir/*/x", f"find {home}/outdir/* -name x -delete", "rm -rf link/*/x",
                    "find ~/* -delete"):
        assert dt.reach(command, ws).outside, command            # outside, from the pattern alone
    real = os.path.realpath(ws)
    assert [p for p in listed if not (p == real or p.startswith(real + "/"))] == []


def test_t5_case_in_a_subshell_stops_the_reader(tree):
    _home, ws = tree
    assert not dt.reach("( cd ~/Documents ; case x in x) ;; esac ; rm -rf build )", ws).outside


def test_t16_after_a_stop_nothing_more_is_read(tree):
    _home, ws = tree
    assert dt.reach("env -C / rm x; rm -rf ~/x", ws) == dt.Reach((), (), True)


def test_nothing_in_reach_raises_out_of_it(tree, monkeypatch):
    """P-b's backstop: whatever goes wrong inside the reader, the line is unsure (main's card), never an error."""
    _home, ws = tree

    def broken(command):
        raise RuntimeError("stand-in")
    monkeypatch.setattr(dt, "_lex", broken)
    assert dt.reach("rm -rf ~/x", ws) == dt.Reach((), (), True)


def test_the_lexer_bounds_its_own_nesting(tree):
    """P-b: past `_MAX_NEST` levels the lexer stops at the last whole command before it (what came before keeps its
    verdict), never an error."""
    _home, ws = tree
    deep = 'echo "' + "$(echo " * (dt._MAX_NEST + 5) + "x" + ")" * (dt._MAX_NEST + 5) + '"'
    assert dt._lex(deep) == ([], True)
    found = dt.reach(f"rm -rf /tmp/zz-abs; {deep}", ws)
    assert found.outside == (str(Path("/tmp/zz-abs").resolve()),) and found.unsure


def test_after_a_chain_of_cds_ends_the_folder_is_unknown(tree):
    """A `cd` after `&&` moves the folder for the rest of its chain; once the chain ends (`;`), whether it ran isn't
    known (a `cd` can fail on a folder it may not enter), so what follows is unsure: main's card, never a refusal."""
    home, ws = tree
    (ws / "sub").mkdir()
    assert dt.reach("cd sub && cd ~/Documents && rm -rf build", ws).outside      # within the chain: it moved
    assert dt.reach("cd sub && cd ~/Documents; rm -rf build", ws) == dt.Reach((), (), True)


def test_t10_the_target_bound_is_fast_and_keeps_what_came_before(tree, monkeypatch):
    """T10: past `_MAX_TARGETS` the rest of the line adds nothing and the line is unsure; a refusal read before the
    bound stays. A tiny bound keeps this fast."""
    _home, ws = tree
    monkeypatch.setattr(dt, "_MAX_TARGETS", 3)
    start = time.monotonic()
    assert dt.reach("rm a b c d ~/x", ws) == dt.Reach((), (), True)
    found = dt.reach("rm /tmp/zz-abs a b c ~/x", ws)
    assert found.outside == (str(Path("/tmp/zz-abs").resolve()),) and found.unsure
    assert time.monotonic() - start < 1.0


GLOB_PARTS = ["*", "l*", "s*", "src", "a", "x0", "*.log"]


@pytest.mark.skipif(not shutil.which("bash"), reason="bash is the reference")
def test_e_a_walk_through_a_link_to_outside_is_never_a_refusal_bash_wouldn_t_make(tmp_path, monkeypatch):
    """Round 4 (the audit's corrected property): a delete is refused when bash would hand the deleter something
    outside, as far as that can be known without reading outside. Globs of one to three parts (with and without a
    trailing `/`) over a work folder holding a link to an outside folder, against `/bin/bash` with a logging `rm` and
    `rmdir`: 0 refusals where bash deletes nothing outside; where bash does, refused or unsure (main's card), and a
    match ending in `/` that is the link is refused, as the literal `link/` is. Nothing outside is listed."""
    root = Path(os.path.realpath(tmp_path))
    home, ws, out = root / "h", root / "h" / "proj", root / "outside" / "inner"
    for d in (ws / "pkg", ws / "src" / "a" / "b", ws / "sub", out / "deep"):
        d.mkdir(parents=True)
    for f in (ws / "pkg" / "a.log", ws / "src" / "a.o", ws / "src" / "a" / "b" / "x0", out / "a.log", out / "x0"):
        f.write_text("x")
    (ws / "link").symlink_to(out)
    (ws / "sub" / "l2").symlink_to(out)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [home / ".arslan"])
    fake = root / "bin"
    fake.mkdir()
    for prog in ("rm", "rmdir"):
        (fake / prog).write_text('#!/bin/sh\n{ printf "ZDEL\\t%s" "$(/bin/pwd -P)"; for a in "$@"; do printf "\\t%s" '
                                 '"$a"; done; printf "\\n"; } >> "$ZLOG"\n')
        (fake / prog).chmod(0o755)
    listed = []
    real_listdir = os.listdir

    def counting(path="."):
        listed.append(os.path.realpath(path))
        return real_listdir(path)
    monkeypatch.setattr(dt.os, "listdir", counting)
    false, silent = [], []
    patterns = ["/".join(p) for n in (1, 2, 3) for p in itertools.product(GLOB_PARTS, repeat=n)
                if any(c in "".join(p) for c in "*?")]
    for pattern, slash, prog in itertools.product(patterns, ("", "/"), ("rm -rf", "rmdir")):
        command = f"{prog} {pattern}{slash}"
        outside = _bash_deletes_outside(command, home, ws, fake)
        found = dt.reach(command, ws)
        if outside is False and (found.outside or found.protected):
            false.append(command)
        if outside and not (found.outside or found.unsure):
            silent.append(command)
    assert false == [] and silent == []
    for command in ("rm -rf */", "rm -rf l*/", "rm -rf ?ink/", "rm -rf sub/*/", "rmdir */", "find */ -delete"):
        assert dt.reach(command, ws).outside, command             # a match ending in `/` that is the link: outside
    real = os.path.realpath(ws)
    assert [p for p in listed if not (p == real or p.startswith(real + "/"))] == []
