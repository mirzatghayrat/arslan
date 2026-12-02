"""v0.1.66 (restriction review, item 10): `git commit -m "$(cat <<'EOF' … EOF)"`, the way agents write a multi-line
commit message, was refused outright: a here-document inside `$( )` can be misread by bash 3.2 (macOS's /bin/bash,
which runs commands). The one form bash 3.2 reads back exactly is now read as its text: `cat` of a here-document whose
delimiter is quoted, in double quotes, nothing else in the substitution, and a body with none of `( ) ' " \\` $` and a
backtick (measured: each of those ends or breaks the substitution there). Anything else is as before."""
from __future__ import annotations

import shutil
import subprocess
import sys

import pytest

from server.orchestrator import command_gate
from server.services import shell_grammar, terminal_policy

MESSAGE = "Fix the thing\n\nBody line: a; b && c | d, #12, [x] {y} <z> 50% done!"


def commit(body: str, *, delimiter: str = "'EOF'", tail: str = "") -> str:
    return f'git commit -m "$(cat <<{delimiter}\n{body}\nEOF\n{tail})"'


def _refused(command: str) -> bool:
    return command_gate._never_runs(command_gate._Draft(command=command, verdict=terminal_policy.assess(command))) \
        is not None


@pytest.mark.parametrize("command, text", [
    (commit(MESSAGE), MESSAGE),
    (commit("Fix the thing\n\n"), "Fix the thing"),                  # $( ) cuts trailing newlines
    (commit("Fix", delimiter='"EOF"'), "Fix"),
], ids=["plain", "trailing newline", "double-quoted delimiter"])
def test_a_commit_message_in_a_quoted_here_document_is_read_as_its_text(command, text):
    assert shell_grammar.read(command).commands == (("git", "commit", "-m", text),)
    assert not terminal_policy.heredoc_in_substitution(command) and not _refused(command)
    assert terminal_policy.assess(command).level == "run"


@pytest.mark.parametrize("command", [
    commit("Fix", delimiter="EOF"),                                     # unquoted: the body would expand
    commit("Fix", tail="; rm -rf x"),                                   # another command in the substitution
    'git commit -m "$(cat <<\'EOF\'\nFix\nEOF; rm -rf x)"',              # not the delimiter's own line
    'git commit -m "$(cat <<\'EOF\'\nFix\nEOF\n)" ; x=$(cat <<\'EOF\'\nA\nEOF\n)',   # the second isn't in quotes
    'git commit -m $(cat <<\'EOF\'\nFix\nEOF\n)',                         # not in double quotes: word-split
    'git commit -m "$(cat <<-\'EOF\'\nFix\nEOF\n)"',                       # <<- strips tabs
    'git commit -m "$(cat <<\'EOF\'\nA\nEOF\nrm -rf x\nEOF\n)"',           # a line of the delimiter inside
    'git commit -m "$(sh <<\'EOF\'\nrm -rf x\nEOF\n)"',                    # not cat
], ids=["unquoted delimiter", "another command", "delimiter not on its own line", "a second unquoted one",
        "not in double quotes", "tab-stripping form", "delimiter line in the body", "not cat"])
def test_anything_else_is_as_before(command):
    assert terminal_policy.heredoc_in_substitution(command) or not shell_grammar.read(command).understood
    assert terminal_policy.assess(command).level != "run" or _refused(command)


@pytest.mark.parametrize("char", ["(", ")", "'", '"', "`", "\\", "$"])
def test_a_body_bash_3_2_misreads_keeps_todays_refusal(char):
    command = commit(f"Fix {char} it")
    assert terminal_policy.heredoc_in_substitution(command) and _refused(command)


#: The shell commands run under: macOS's /bin/bash (3.2) on a Mac, else whatever bash the runner has.
BASH = ["/bin/bash", "-p"] if sys.platform == "darwin" else [shutil.which("bash") or "/bin/bash"]


@pytest.mark.parametrize("body", [MESSAGE, "Fix the thing\n\n", "café — ok\twith a tab", "the EOF word"])
def test_bash_gives_exactly_the_text_it_is_read_as(tmp_path, body):
    """The reading is what the shell produces: the command run (printf in place of git) prints the text the reader
    sees. On a Mac this is bash 3.2, the shell commands run under."""
    command = commit(body).replace("git commit -m", "printf %s")
    [(_printf, _fmt, text)] = shell_grammar.read(command).commands
    out = subprocess.run([*BASH, "-c", command], cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert out.returncode == 0 and out.stdout == text, (out.stdout, text, out.stderr)


@pytest.mark.skipif(sys.platform != "darwin", reason="the misreading is bash 3.2's (macOS's /bin/bash)")
@pytest.mark.parametrize("body", ["Don't break it", "Fix it)\nmore", 'say " once', "Use ` alone"])
def test_on_macos_bash_3_2_misreads_what_stays_refused(tmp_path, body):
    """The control: why those bodies stay refused (measured on 3.2.57)."""
    command = commit(body).replace("git commit -m", "printf %s")
    out = subprocess.run(["/bin/bash", "-p", "-c", command], cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert out.returncode != 0 or out.stdout != body
