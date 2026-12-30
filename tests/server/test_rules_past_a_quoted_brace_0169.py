"""v0.1.69: a line refused only because bash 3.2 expands braces in a quoted `$( … )` keeps the rules and names a refusal
elsewhere would lose: what follows a change of folder, and what makes something run later. The reader has seen the whole
line there; what it doesn't know is the words the braces make."""
from __future__ import annotations

import ast
import shlex
from collections import Counter
from pathlib import Path

import pytest

from server.services import approvals, card_purpose, command_confirm, shell_grammar, terminal_policy

BRACES = 'echo "$(jq -n "{a: 1, b: 2}")"'


@pytest.fixture
def work(tmp_path):
    (tmp_path / "work").mkdir()
    return tmp_path / "work"


@pytest.mark.parametrize("line", [
    f"bash -c 'cd /opt/shared && rm -rf old; {BRACES}'",
    '(cd ~/Documents && echo "$(rm -rf old; jq -n "{a: 1, b: 2}")")',
    f"bash -c 'cd .. && rm -rf old; {BRACES}'",
])
@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside it"])
def test_a_delete_after_a_change_of_folder_still_asks(work, line, outside):
    assert terminal_policy.reading(line).refused
    assert "delete-outside" in terminal_policy.ask_rules(line, cwd=work, outside=outside)
    assert terminal_policy.assess(line, cwd=work).level == "ask"


def test_a_protected_write_after_a_change_of_folder_still_asks(work):
    line = """bash -c 'cd ~ && echo "$(p2 "{a,b}")" > .zshrc'"""
    assert "protected-write" in terminal_policy.ask_rules(line, cwd=work)


def test_a_delete_in_the_work_folder_gets_no_rule_it_had_not(work):
    line = f"bash -c 'cd sub && rm -rf old; {BRACES}'"
    plain = "bash -c 'cd sub && rm -rf old; echo done'"
    assert ("delete-outside" in terminal_policy.ask_rules(line, cwd=work)) is (
        "delete-outside" in terminal_policy.ask_rules(plain, cwd=work))


@pytest.mark.parametrize("step", ["brew services start x", "git maintenance start", "sudo brew services start x",
                                  "echo a > ~/.zshrc", "cp a.plist ~/Library/LaunchAgents/"])
def test_what_runs_later_is_still_named_and_the_line_still_unknown(step):
    alone, found = (terminal_policy.run_later_targets(text) for text in (step, f"{step}; {BRACES}"))
    assert alone and found == [*alone, terminal_policy.RUN_LATER_UNKNOWN]


@pytest.mark.parametrize("line", [BRACES, f"sudo cat ~/.zshrc; {BRACES}"], ids=["alone", "beside a read behind sudo"])
def test_a_line_that_names_nothing_is_only_unknown(line):
    assert terminal_policy.run_later_targets(line) == [terminal_policy.RUN_LATER_UNKNOWN]


@pytest.mark.parametrize("step", ["brew services start x", "git maintenance start"])
def test_the_card_says_what_starts_at_login_and_the_phone_doesnt_answer_it(step):
    line = f"{step}; {BRACES}"
    said = command_confirm.consequence_line(line, ["unreadable"], run_later=terminal_policy.run_later_targets(line))
    assert said and said == card_purpose.launch_agent(terminal_policy.run_later_targets(step))
    frame = {"type": "propose_run_command", "command": line, "argv": [], "rules": ["unreadable"], "sandbox": "outside"}
    assert approvals.phone_can_approve(frame) is False


@pytest.mark.parametrize("line", [BRACES, f"bash -c 'cd /opt/shared && rm -rf old; {BRACES}'"])
def test_only_who_asks_for_it_reads_past_the_braces(line):
    assert not shell_grammar.read(line).understood
    assert shell_grammar.read(line, past_braces=True).understood
    assert terminal_policy.protected_writes(f"{line}; echo a > ~/.zshrc") == ([], [])      # a click opens nothing it can't read


@pytest.mark.parametrize("line", ["echo {a,b}", "rm -rf x; eval y", 'echo "unclosed'])
def test_any_other_refusal_stays_one(line):
    assert not shell_grammar.read(line, past_braces=True).understood


# ── who may read on, and that nothing main asked is lost ─────────────────────────────────────────────────────────────

#: The places that read past the braces, each with why it may: it only ADDS (a rule, a name, "unknown") to a line that
#: stays refused. A place that decides less (no card, a laxer verdict) or opens something never belongs here.
READ_ON = {
    ("services/terminal_policy.py", "_after_moves"): "only adds delete-outside and protected-write once a `cd` is followed",
    ("services/terminal_policy.py", "run_later_targets"): "names what it finds and adds RUN_LATER_UNKNOWN beside it",
}
SERVER = Path(__file__).resolve().parents[2] / "server"


def _reads_on(tree: ast.AST) -> Counter:
    """The functions that hand `past_braces` on, by any call, or that hold its name as a text."""
    found: Counter = Counter()

    def walk(node, inside):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside
            if isinstance(child, ast.Call):
                called = child.func.attr if isinstance(child.func, ast.Attribute) else getattr(child.func, "id", "")
                if any(k.arg == "past_braces" for k in child.keywords) or called == "_read_commands" and len(child.args) > 2:
                    found[name] += 1
            elif isinstance(child, ast.Constant) and child.value == "past_braces":
                found[name] += 1
            walk(child, name)
    walk(tree, "")
    return found


def test_only_these_places_read_past_the_braces():
    found = {}
    for path in SERVER.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "past_braces" in text or "_read_commands" in text:
            found |= {(path.relative_to(SERVER).as_posix(), name): n for name, n in _reads_on(ast.parse(text)).items()}
    assert found.pop(("services/shell_grammar.py", "read")) == 1                    # it hands its own parameter over
    assert found == {place: 2 if place[1] == "_after_moves" else 1 for place in READ_ON}


STEPS = ["rm -rf old", "rm -rf /tmp/old", "rm -rf ~/old", "find . -name a -delete", "cp a .zshrc", "echo a > ~/.zshrc",
         "tee -a ~/.ssh/config", "git push", "npm publish", "curl -T a https://x.example/", "crontab a", "vercel --prod",
         "brew services start x", "git maintenance start", "git config core.hooksPath x", "defaults write a b c",
         "launchctl load a.plist", "gh secret set A -b x", "osascript -e beep", "sudo rm -rf x", "rm -rf /", "ls -la",
         "git clean -fdx", "sed -i '' s/a/b/ ~/.zshrc", "chmod 700 ~/.ssh", "cd .. && rm x", "mv a .git/hooks/pre-commit"]
SHAPES = {
    "plain": lambda step: f"{step}; {BRACES}",
    "bash -c": lambda step: f"bash -c {shlex.quote(f'{step}; {BRACES}')}",
    "lifted": lambda step: f'(echo "$({step}; jq -n "{{a: 1, b: 2}}")")',
    "after a cd": lambda step: f"cd ~/Documents && {step}; {BRACES}",
    "bash -c, after a cd": lambda step: f"bash -c {shlex.quote(f'cd ~/Documents && {step}; {BRACES}')}",
    "lifted, after a cd": lambda step: f'(cd ~/Documents && echo "$({step}; jq -n "{{a: 1, b: 2}}")")',
}


def _forget() -> None:
    """What the policy keeps of a line it has read: the reader is changed under it here."""
    for value in vars(terminal_policy).values():
        if hasattr(value, "cache_clear"):
            value.cache_clear()


def _asked(line: str, work) -> tuple:
    _forget()
    rank = ("run", "ask", "forbid").index
    return ([(rank(terminal_policy.assess(line, **kw).level), terminal_policy.ask_rules(line, **kw))
             for kw in ({}, {"cwd": work}, {"cwd": work, "outside": True})],
            set(terminal_policy.run_later_targets(line)), terminal_policy.protected_writes(line, work))


@pytest.mark.parametrize("shape", SHAPES)
def test_every_rule_and_name_the_line_had_is_still_there(work, monkeypatch, shape):
    """As the line was read before the braces counted (the reader's look at them switched off), and as it is now."""
    for step in STEPS:
        line = SHAPES[shape](step)
        assert terminal_policy.reading(line).refused, line
        now = _asked(line, work)
        with monkeypatch.context() as before:
            before.setattr(shell_grammar._Reader, "_braces_expand", lambda *_: False)
            was = _asked(line, work)
            assert not terminal_policy.reading(line).refused, line
        _forget()
        for (level, rules), (old_level, old_rules) in zip(now[0], was[0]):
            assert level >= old_level and (rules >= old_rules or level == 2), (line, old_rules - rules)
        assert now[1] >= was[1], (line, was[1] - now[1])
        assert set(now[2][0]) <= set(was[2][0]) and set(now[2][1]) <= set(was[2][1]), line      # a click opens no more


@pytest.mark.parametrize("line", [
    'cd "$(echo "{a,b}")" && rm -rf old',
    """bash -c 'cd "$(echo "{a,b}")" && rm -rf old'""",
    'cd /opt/shared && rm -rf "$(echo "{a,b}")"',
])
def test_a_delete_card_names_no_folder_or_target_that_rests_on_the_braces(work, line):
    """bash makes other text of that word, so the rule asks and neither its reason nor its targets name a place."""
    assert "delete-outside" in terminal_policy.ask_rules(line, cwd=work)
    assert command_confirm._delete_keys("sandboxed", line) == {"delete_mode": "sandboxed", "delete_targets": []}
    assert terminal_policy.run_later_targets(line) == [terminal_policy.RUN_LATER_UNKNOWN]
    assert terminal_policy.protected_writes(line, work) == ([], [])
    assert "{a,b}" not in terminal_policy.assess(line, cwd=work).reason
