"""A `sed` after a `cd` whose folder can't be told: every plain word of it used to count as a file it writes, its script
too, so one that only reads opened the card "changes your shell startup, SSH, …". It asks now only when it writes, or
when that can't be told. Nothing else changes: not a folder that can be told, not another program."""
import json
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.services import terminal_policy
from tests.server.test_s2a3_wire import _cards, _gate

FIXTURES = Path(__file__).parent / "fixtures"
CARD = "protected-write"
LOST = ('cd "$D"', "cd $(brew --prefix)", 'D=$(getconf DARWIN_USER_TEMP_DIR); cd "$D" && pwd', "cd -")

READS = {
    "print": "sed -n 3p notes.txt", "range": "sed -n '1,20p' notes.txt", "delete": "sed '/^#/d' notes.txt",
    "joined -ne": "sed -ne 3p notes.txt", "substitute": "sed 's/a/b/' notes.txt", "end of line": "ls | sed -E 's/x$//' | wc -l",
    "flags": "sed 's/a/b/2gpI' notes.txt", "pattern": "sed 's/^[[:space:]]*[0-9]*\\.\\(.*\\)/\\1/' notes.txt",
    "other delimiter": "sed 's|.*/||' notes.txt", "w before brackets": "sed 's/words [0-9]*//' notes.txt", "piped": "cat notes.txt | sed 's/a/b/' | head",
    "a w that isn't one": "sed 's/a/w.zshrc/; /w x/p' notes.txt", "words": "sed 's/[0-9]* words//' notes.txt",
    "-ne and -e": "sed -ne 3p -e 4p notes.txt", "not the first line": "sed '1!d' notes.txt", "quit": "sed 5q notes.txt",
    "one letter each": "sed -n '$!N;P;D' notes.txt", "a class after a class": "sed 's/[^a-z][[:digit:]_]*/x/g' notes.txt",
    "one -e": "sed -n -e 3p notes.txt", "several -e": "sed -n -e 1p -e 's/a/b/p' -e '$p' notes.txt",
    "stdin": "sed p -",
    "last line": "sed '$d' notes.txt", "a pattern in double quotes": 'sed "s/.*x$//" notes.txt',
    "a pattern in part quotes": "sed s/'a*'/b/ notes.txt", "a name with a star": "sed p '*.txt'",
    "a name with a tilde": "sed p 'a~'", "under the limit": f"sed 's/a/{'b' * 900}/' notes.txt",
    "outside file": "sed -n 3p /tmp/notes.txt",
}
WRITES = {
    "-i": "sed -i s/a/b/ f", "-i ''": "sed -i '' s/a/b/ f", "-i.bak": "sed -i.bak s/a/b/ f", "-I": "sed -I '' s/a/b/ f",
    "--in-place": "sed --in-place s/a/b/ f", "--in-place=": "sed --in-place=.b s/a/b/ f", "--in-pl": "sed --in-pl s/a/b/ f",
    "-ni": "sed -ni p f", "-Ei": "sed -Ei s/a/b/ f", "-n -i": "sed -n -i p f", "-s -i": "sed -s -i p f",
    "-i after -e": "sed -e x -i f", "-i after the script": "sed p -i f", "-- -i": "sed -- -i f", "-ie": "sed -ie p f",
    "w": "sed 'w f' g", "w joined": "sed -n 'wf' g", "w at an address": "sed '/a/w f' g", "w after I": "sed '/a/Iw f' g",
    "W": "sed 'W f' g", "s///w": "sed 's/a/b/w f' g", "s///gw": "sed s/a/b/gw' f' g", "w after }": "sed '/a/{p;};w f' g",
    "w straight after }": "sed '/a/{p;}w f' g", "w after a newline": "sed 'p\nw f' g", "w after a comment": "sed '#x\nw f' g",
    "w in a later -e": "sed -e p -e 'w f' g", "w in -ne": "sed -ne 'w f' -e p g", "w in a later -ne": "sed -e p -ne 'w f' g", "w before an -e": "sed 'w f' -e p",
    "w to an absolute file": "sed 'w /tmp/f' g",
}
# These only read, and ask as before: the reader isn't sure of them, or the shell might have changed them.
NOT_SURE_ENOUGH = {
    "address flag": "sed -n '/error/Ip' notes.txt",
    "joined -e": "sed -ep notes.txt", "group": "sed -n '/a/,/b/{/a/!p;}' notes.txt",
    "loop": "sed ':a;N;s/\\n/ /;ta' notes.txt", "escaped delimiter": "sed 's/a\\/b/c/' notes.txt",
    "delimiter in brackets": "sed 's/[^/]*$//' notes.txt", "a blank after the address": "sed -n '$ p' notes.txt",
    "transliterate": "sed 'y/a/b/' notes.txt", "comment": "sed 'p #x' notes.txt", "text": "sed 'a\\x' notes.txt",
    "long -e": "sed --expression=p notes.txt",
    "long options": "sed --quiet --regexp-extended 3p notes.txt",
    "newline made": "sed 's/,/\\\n/g' notes.txt",
    "ended options": "sed -n -- p notes.txt",
    "files by a pattern": "sed -n 1p *.txt", "a file under the home folder": "sed -n 1p ~/notes.txt",
    "a pattern with no quotes": "sed s/a*/b/ notes.txt", "a long script": f"sed 's/a/{'b' * 1000}/' notes.txt",
}
UNSURE = {
    "-f": "sed -f script.sed f", "-f joined": "sed -fscript.sed f", "-nf": "sed -nf script.sed f", "--file": "sed --file=s f",
    "a glob for a script": "sed -n p* f", "a glob in s": "sed s,a*,b, f", "a glob in an address": "sed -n /a*/p f",
    "a glob for an option": "sed -n* p f", "a glob for an -e": "sed -e p* f", "a glob for a file": "sed p *",
    "one unquoted star": "sed 's/a/'*'/b/' f", "a question mark": "sed ?p f", "brackets": "sed [1]p f",
    "a tilde for a script": "sed -n ~ f", "a tilde for a file": "sed p ~", "a tilde after =": "sed p a=~",
    "a comment past one piece": f"sed '#{'x' * 2047}w f' g", "an r name past one piece": f"sed 'r{'x' * 2047}w f' g",
    "long together": f"sed -e '#{'x' * 600}' -e '#{'x' * 600}' f", "long in bytes": f"sed 's/a/{chr(233) * 600}/' f",
    "script expanded": 'sed "s/$a/b/" f', "script substituted": 'sed "$(cat s)" f', "whole script": "sed $s f",
    "a file word that may be an option": 'sed p "$f"', "unknown option": "sed -l 5 'w f' g", "unknown long option": "sed --posix p f",
    "e": "sed '1e touch f' g", "s///e": "sed 's/a/touch f/e' g", "unknown command": "sed 'p;j' f",
    "slash in brackets": "sed 's/[/]/x/w f' g", "field over a line": "sed 's/a\nw f\n/b/' g", "never closed": "sed 's/a' f",
    "a bracket that opens with ^]": "sed 's/[^]/a/;s/x/[b]/;s|/w f|y|' g", "a bracket that opens with ^^": "sed 's/[^^]/a/' f",
    "a bracket, then the next -e": "sed -n -e 's/[/]/#\\' -e 'r/;w f' g", "a label ends at a blank": "sed ':a e touch f' g",
    "a label, then w": "sed ':a w f' g", "a branch ends at a blank": "sed 'b w f' g", "a class with the delimiter": "sed 's:[[:x:]]:w f' g",
    "a bracket with a backslash": "sed 's/[\\]/]/w f' g", "a bracket that opens with one": "sed 's/[]/]/b/w f' g",
    "a backslash at the end": "sed -e 's/a/b\\' -e 'w f' g", "GNU's \\c": "sed 's/a/\\c/w f' g", "a missing -e": "sed p -e",
    "long together, each fine": f"sed -e 's/a/{'b' * 600}/' -e 's/a/{'b' * 600}/' f",
    "a class with the delimiter alone": "sed 's:[[:alpha:]]:b:' f", "a letter after a backslash": "sed 's/a\\db/c/' f",
    "a brace that opens": "sed '{p;}' f", "a brace that closes": "sed 'p;}' f", "a brace after a command": "sed 'p}' f",
    "text over lines": "sed 'a\\\ns/\nw f\n#//' g", "a label runs to its line's end": "sed ':x;scac\\\nw fc' g",
    "b too": "sed 'b x;scac\\\nw fc\n:x' g", "t too": "sed 'tx;scac\\\nw fc\n:x' g",
}


def asks(line: str, cwd="/tmp/work") -> bool:
    return terminal_policy.assess(line, cwd=cwd).rule == CARD


@pytest.fixture
def as_before(monkeypatch):
    def verdict(line, **kwargs):
        with monkeypatch.context() as m:
            m.setattr(terminal_policy, "_sed_only_reads", lambda _args: False)
            return terminal_policy.assess(line, **kwargs)
    return verdict


@pytest.mark.parametrize("move", LOST)
@pytest.mark.parametrize("form", READS)
def test_a_sed_that_only_reads_asks_nothing(form, move, as_before):
    line = f"{move}; {READS[form]}"
    assert as_before(line, cwd="/tmp/work").rule == CARD
    assert terminal_policy.assess(line, cwd="/tmp/work").rule != CARD


@pytest.mark.parametrize("move", LOST)
@pytest.mark.parametrize("form", WRITES | UNSURE | NOT_SURE_ENOUGH)
def test_a_sed_that_writes_or_may_write_still_asks(form, move):
    assert asks(f"{move}; {(WRITES | UNSURE | NOT_SURE_ENOUGH)[form]}")


@pytest.mark.parametrize("before, command, seds", [
    ("mkdir -p 'p;w made'", "sed -n p* f", ("darwin", "linux")),
    ("mkdir -p 's,ab,b,w made'", "sed s,a*,b,* f", ("darwin", "linux")),
    ("mkdir -p 's/a/b/w made'", "sed s/a/b/* f", ("darwin", "linux")),
    ("true", f"sed '#{'x' * 2047}w made' f", ("darwin",))])
def test_what_the_shell_or_the_sed_makes_of_a_script_is_not_taken_for_reading(before, command, seds, tmp_path):
    """The max review's lines, in a real shell: a planted name takes the place of an unquoted pattern, and macOS's sed
    cuts a long line into several."""
    (tmp_path / "f").write_text("ab\n")
    subprocess.run(["/bin/bash", "-c", f"{before}; {command}"], cwd=tmp_path, stdin=subprocess.DEVNULL,
                   capture_output=True, timeout=20)
    assert (tmp_path / "made").exists() == (sys.platform in seds)
    assert asks(f'cd "$D"; {before}; {command}') and asks(f'cd "$D"; {command}')


@pytest.mark.parametrize("script", ["s/a/b/\fw f", "s,a,b,\v w f"])
def test_a_blank_the_reader_skips_hides_no_write(script):
    """The line itself is unreadable for such a character; the sed isn't taken for one that reads either, so it asks."""
    assert not terminal_policy._sed_only_reads((script, "g"))
    command = f"cd \"$D\"; sed '{script}' g"
    assert terminal_policy.assess(command, cwd="/tmp/work").rule == "protected-write"
    assert terminal_policy.ask_rules(command, cwd="/tmp/work") == {"protected-write", terminal_policy.UNREADABLE}


@pytest.mark.parametrize("line", [
    'cd "$D"; sed p f > out', 'cd "$D"; sed p f; touch g', 'cd "$D"; sed p f | tee g', 'cd "$D"; cp f g',
    "cd ~ && sed -n p .zshrc", "sed -n p ~/.zshrc"])
def test_what_else_the_line_does_asks_as_before(line, as_before):
    assert asks(line)
    assert as_before(line, cwd="/tmp/work") == terminal_policy.assess(line, cwd="/tmp/work")


@pytest.mark.parametrize("line", [
    """D=$(getconf DARWIN_USER_TEMP_DIR); cd "$D" && pwd; ls | sed -E 's/x$//' | wc -l""",
    """cd $(brew --prefix); ls | sed -E 's/x$//' | wc -l"""])
@pytest.mark.parametrize("before", [True, False])
async def test_through_the_gate_the_line_runs_with_no_card(line, before, monkeypatch, tmp_path):
    async def folder():
        return tmp_path
    monkeypatch.setattr(command_gate, "run_folder", folder)
    if before:
        monkeypatch.setattr(terminal_policy, "_sed_only_reads", lambda _args: False)
    asked: list = []
    ran, result, _steps = await _gate(monkeypatch, {"command": line}, _cards(asked))
    assert (len(asked), len(ran.ran)) == ((1, 0) if before else (0, 1)), result


@pytest.mark.parametrize("end", ["\n", "w", "["])
@pytest.mark.parametrize("start, again", [
    ("s/", "[^a]"), ("s/", "[a]"), ("s/", "[[:alpha:]]"), ("s/[", "a"), ("s/[", "[:alpha:]"), ("s/[", "^"), ("s/", "\\."),
    ("s/", "a"), ("s/a/", "[^a]"), ("s/a/b/", "g"), ("", "1"), ("", "/a/,/a/p;"), ("/[^a]/,/", "[^a]"), ("", " "),
    ("p", " "), ("", "p ; "), ("", "p;"), ("", "s/[^a]/[^b]/;")])
def test_a_script_that_fails_at_its_end_takes_no_time(start, again, end):
    script = start + again * ((990 - len(start)) // len(again)) + end
    began = time.perf_counter()
    assert not terminal_policy._sed_only_reads((script, "f"))
    assert time.perf_counter() - began < 1


def _corpus() -> list[str]:
    lines = (FIXTURES / "commands52_0166.txt").read_text("utf-8").splitlines()
    lines = [line.partition(" | ")[2] for line in lines if " | " in line]
    lines += [line for line, *_ in json.loads((FIXTURES / "full_access_everyday_1272.json").read_text("utf-8"))]
    assert len(lines) > 200
    return lines + list((READS | WRITES | UNSURE | NOT_SURE_ENOUGH).values())


def test_no_other_verdict_changes(as_before):
    changed = set()
    for line in _corpus():
        for move in ("", "cd ~ && ", "cd src && ", "cd /tmp/work && ", 'cd "$D"; '):
            for cwd in (None, "/tmp/work"):
                for outside in (False, True):
                    now = terminal_policy.assess(move + line, cwd=cwd, outside=outside)
                    if now != as_before(move + line, cwd=cwd, outside=outside):
                        assert (move, cwd) == ('cd "$D"; ', "/tmp/work"), (move, line)
                        changed.add(line)
    assert set(READS.values()) <= changed
    assert not changed & set((WRITES | UNSURE | NOT_SURE_ENOUGH).values())
    assert changed - set(READS.values()) == {"sed -n '1,20p' README.md"}


@pytest.mark.skipif(not shutil.which("sed"), reason="no sed")
@pytest.mark.parametrize("form", READS | WRITES | UNSURE | NOT_SURE_ENOUGH)
def test_the_sed_of_this_machine_writes_nothing_that_was_read_as_reading(form, tmp_path):
    words = shlex.split((READS | WRITES | UNSURE | NOT_SURE_ENOUGH)[form].split("sed ", 1)[1].split(" | ")[0])
    for name in ("f", "g", "notes.txt"):
        (tmp_path / name).write_text("a\nb\n")
    before = {p.name: p.read_text() for p in tmp_path.iterdir()}
    subprocess.run(["sed", *(w for w in words if w != "/tmp/notes.txt" and "/tmp/f" not in w)], cwd=tmp_path,
                   stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    if {p.name: p.read_text() for p in tmp_path.iterdir()} != before:
        assert not terminal_policy._sed_only_reads(tuple(words))
