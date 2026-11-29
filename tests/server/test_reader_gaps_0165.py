"""v0.1.65: two reader gaps closed on main, stricter only (the user, 2026-11-29).

1. `sort`'s compress program is a command it runs, so the option asks as `unreadable`, as #964's other option
   commands do (inside the sandbox and out, never answered automatically).
2. A never-list command handed to a launcher is refused under its own rule, as when typed plainly, whatever case the
   launcher is spelt in, with its words quoted, or with tmux's global options before the command that starts it.

Stand-in payloads only (`true`, `pass`); nothing runs.
"""
import pytest

from server.services import hard_rules, terminal_policy as tp
from server.services.permissions import Request


@pytest.mark.parametrize("command", [
    "sort --compress-program 'python3 -c pass' big.txt",
    "sort --compress-program=gzip big.txt",
    "sort --compress-prog=gzip big.txt",
    "gsort --compress-program gzip big.txt",
    "sort -S 1M --compress-program true big.txt",
    "ls && sort --compress-program true big.txt",
])
@pytest.mark.parametrize("outside", [False, True])
def test_sorts_compress_program_asks_as_unreadable(command, outside):
    verdict = tp.assess(command, outside=outside)
    assert (verdict.level, verdict.rule, verdict.reason) == ("ask", tp.UNREADABLE, tp.HIDDEN_OPTION), verdict
    assert hard_rules.never_auto(_card(command))


def _card(command: str) -> Request:
    """The request a command card carries, its target built as the gate builds it: what `hard_rules.never_auto` reads
    (#1027 review: a set passed in its place is always true)."""
    rules = tp.ask_rules(command, outside=True)
    target = "rules:" + "|".join(sorted(rules)) if rules else "text:" + command
    return Request(kind="command", target=target, title="t", detail=command, once_only=False)


@pytest.mark.parametrize("command", ["sort big.txt", "sort -u -k2 big.txt", "sort --check big.txt",
                                     "sort -c big.txt", "echo --compress-program"])
def test_ordinary_sort_still_runs(command):
    assert tp.assess(command).level == "run"
    assert not hard_rules.never_auto(_card(command))   # so the line above can fail


LAUNCHERS = ["WATCH", "Watch -n 1", "'watch'", "'npx' 'concurrently'", "NPX concurrently", "tmux -L zz new",
             "tmux -S /tmp/zz.sock new-session", "tmux respawn-window", "tmux -L zz respawn-window -k",
             "'tmux' 'new-window'"]
NEVER = [("sudo true", "sudo"), ("rm -rf /", "wipe-root"), ("rm -rf ~", "wipe-home")]


@pytest.mark.parametrize("launcher", LAUNCHERS)
@pytest.mark.parametrize("payload, rule", NEVER)
def test_a_never_list_command_under_a_launcher_is_refused_under_its_own_rule(launcher, payload, rule):
    assert tp.assess(payload).rule == rule
    verdict = tp.assess(f"{launcher} '{payload}'")
    assert (verdict.level, verdict.rule) == ("forbid", rule), verdict


@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_a_harmless_command_under_a_launcher_is_not_refused(launcher):
    assert tp.assess(f"{launcher} 'ls -la'").level != "forbid"
