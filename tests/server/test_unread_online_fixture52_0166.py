"""v0.1.66 (loosening 2, #1104): the restriction review's 52 synthetic commands, before and after, as two columns.

The reader's verdict (clean, a card's rule, or unread) is the reader's alone: it says nothing about whether the
sandbox then lets the command work, and this change doesn't touch it. The network outcome is what the gate settles,
driven through the tool loop with someone to ask, "judge each site" on, every card answered yes: before (main:
`_unread_goes_online` never) and after. Only the unread rows move, from offline to online through the proxy, where
only approved sites are reached (`Run.unread`). The set leans towards unread commands; it is no rate for real use.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.services import net_policy
from server.services import terminal_policy as tp
from tests.server import test_s2a3_wire as wire
from tests.server.test_s2a3_wire import _cards, _gate

FIXTURE = Path(__file__).parent / "fixtures" / "commands52_0166.txt"
ROWS = [(verdict.strip(), command.replace("\\n", "\n"))
        for verdict, _, command in (line.partition(" | ") for line in FIXTURE.read_text().splitlines()
                                    if line and not line.startswith("#"))]
ASKER = object()
#: Refused before any card, before and after: a quoted here-document in a commit message (main's refusal names
#: `git commit -F <file>`; the rewrite that read it, #1099, was dropped).
REFUSED = {"git commit -m \"$(cat <<'EOF'\nmsg\nEOF\n)\""}


def reader(command: str) -> str:
    """The reader's verdict as the audit wrote it: `clean`, `card: <rule>`, or `unread`."""
    rules = tp.ask_rules(command)
    if rules == {tp.UNREADABLE}:
        return "unread"
    return f"card: {', '.join(sorted(rules))}" if rules else "clean"


async def network(monkeypatch, command: str, *, before: bool) -> str:
    """What the gate let the command do with the network: `offline`, `online`, `online, approved sites only`."""
    async def never(_d):
        return False
    if before:
        monkeypatch.setattr(command_gate, "_unread_goes_online", never)
    else:
        monkeypatch.setattr(command_gate, "_unread_goes_online", REAL)
    wire._clear_reading()
    ex, _, _ = await _gate(monkeypatch, {"command": command}, _cards([], True), asker=ASKER)
    if not ex.ran:
        return "not run"
    [ran] = ex.ran
    return "offline" if ran["offline"] else "online, approved sites only" if ran.get("unread") else "online"


REAL = command_gate._unread_goes_online


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    from tests.server.test_unread_online_0166 import _Exec
    monkeypatch.setattr(wire, "_Exec", _Exec)
    net_policy._reset_for_tests()
    yield
    net_policy._reset_for_tests()


def test_the_fixture_has_52_commands():
    assert len(ROWS) == 52 and sum(v == "unread" for v, _ in ROWS) == 16


@pytest.mark.parametrize(("verdict", "command"), ROWS, ids=[c[:40] for _, c in ROWS])
async def test_the_reader_is_unchanged_and_only_unread_commands_go_online(monkeypatch, verdict, command):
    assert reader(command) == verdict
    before, after = await network(monkeypatch, command, before=True), await network(monkeypatch, command, before=False)
    if command in REFUSED:
        assert (before, after) == ("not run", "not run")
    elif verdict == "unread":
        assert (before, after) == ("offline", "online, approved sites only")
    else:
        assert after == before
