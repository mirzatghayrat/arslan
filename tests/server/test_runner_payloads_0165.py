"""v0.1.65: a never-list command passed to a package runner is refused under its own rule (the user, 2026-11-29).

A package runner (`uv run`, `pnpm exec`, `bundle exec`, ...) starts the command written after it. That command is now
read as a command of its own, as a launcher's quoted argument is, so the never-list holds for it inside the sandbox and
under a stored grant to run outside it. Stricter only: the runner's command is one more form the rules read.
Judged only, never run.
"""
import pytest

from server.services import terminal_policy as tp

RUNNERS = ["pnpm exec", "yarn exec", "npm exec --", "npm x --", "npm exec", "uv run", "uv tool run", "uvx",
           "poetry run", "bundle exec", "mise exec --", "mise x node@20 --", "conda run", "conda run -n base",
           "direnv exec .", "pipenv run", "pdm run", "hatch run", "rbenv exec", "pyenv exec", "pipx run", "bun x",
           "pnpm dlx", "yarn dlx", "yarn run", "uv run --with zz-pkg", "uv run --python=3.12", "PNPM EXEC",
           "'uv' 'run'", "npx -p zz-pkg", "ls && uv run", "(poetry run"]
NEVER = [("sudo true", "sudo"), ("rm -rf ~", "wipe-home"), ("rm -rf /", "wipe-root"),
         ("shutdown -h now", "shutdown")]


@pytest.mark.parametrize("runner", RUNNERS)
@pytest.mark.parametrize("payload, rule", NEVER)
def test_a_never_list_command_under_a_runner_is_refused_under_its_own_rule(runner, payload, rule):
    assert tp.assess(payload).rule == rule
    verdict = tp.assess(f"{runner} {payload}")
    assert (verdict.level, verdict.rule) == ("forbid", rule), verdict


@pytest.mark.parametrize("command", [
    "npm exec concurrently 'rm -rf ~'",
    "pnpm exec concurrently 'rm -rf ~'",
    "yarn concurrently 'rm -rf ~'",
    "yarn run concurrently 'rm -rf ~'",
    "npx concurrently@9.1.0 'rm -rf ~'",
    "pnpm dlx concurrently@9.1.0 'rm -rf ~'",
    "yarn dlx concurrently@latest 'rm -rf ~'",
    "uv run watch 'rm -rf ~'",
])
def test_a_launcher_reached_through_a_runner_or_a_versioned_package_is_read(command):
    verdict = tp.assess(command)
    assert (verdict.level, verdict.rule) == ("forbid", "wipe-home"), verdict


@pytest.mark.parametrize("command", [
    "uv run pytest -k sudo",           # an option's value is not a command
    "poetry run pytest -- -k sudo",
    "pnpm exec vitest run",
    "uv run python -m pytest tests",
    "bundle exec rake test",
    "npm exec -- eslint .",
    "yarn run build",
    "conda run -n base python -V",
    "mise exec node@20 -- node -v",
    "direnv exec . make",
    "echo uv run sudo true",           # a runner's name as an argument starts nothing
    "uv run echo 'sudo true'",         # an argument of the runner's command is not read as a command
])
def test_an_ordinary_runner_command_is_not_refused(command):
    assert tp.assess(command).level != "forbid", tp.assess(command)


@pytest.mark.parametrize("command", ["uv run pytest", "poetry run pytest -q", "bundle exec rspec", "pnpm exec tsc"])
def test_a_plain_runner_command_runs_as_before(command):
    assert tp.assess(command).level == "run"


@pytest.mark.parametrize("unit", ["uv run ", "pnpm exec ", "npm exec -- ", "mise x -- ", "direnv exec . "])
@pytest.mark.parametrize("depth", [2, 3, 50, "deepest"])
def test_a_runner_started_by_a_runner_is_followed_once_however_deep(unit, depth):
    """Followed over the same words, not read again a level at a time: 500 levels once overflowed the stack. "deepest"
    stays under the separator-free limit, past which every text asks (`shell_text.too_complex`)."""
    depth = 4000 // len(unit) if depth == "deepest" else depth
    verdict = tp.assess(unit * depth + "rm -rf ~")
    assert (verdict.level, verdict.rule) == ("forbid", "wipe-home"), verdict


def _separate(n: int) -> str:
    return "; ".join(f"uv run zz{i}" for i in range(n))


def test_more_commands_through_runners_than_are_read_asks_as_unreadable():
    assert len(tp._runner_reading(_separate(tp.MAX_RUNNER_STARTS))[0]) == tp.MAX_RUNNER_STARTS
    assert tp.assess(_separate(tp.MAX_RUNNER_STARTS)).level == "run"                # at the limit: as before
    verdict = tp.assess(_separate(tp.MAX_RUNNER_STARTS + 1))
    assert (verdict.level, verdict.rule) == ("ask", tp.UNREADABLE), verdict
    assert tp.assess(_separate(tp.MAX_RUNNER_STARTS + 1) + "; rm -rf ~").level == "forbid"   # the text's own rules


#: Each level: `a …` may be the command (`--with` taking no value), so the runner commands grow with the chain.
UNIT = "uv run --with a "


def test_runner_commands_longer_together_than_are_read_ask_as_unreadable():
    assert tp.assess(UNIT * 3 + "ls").level == "run"
    for tail in ("ls", "rm -rf ~"):
        verdict = tp.assess(UNIT * 15 + tail)
        assert verdict.level != "run", verdict
    assert tp.assess(UNIT * 15 + "ls").rule == tp.UNREADABLE


#: #1029 review M2: runners found among the reader's own commands, so through what it reads through.
SPELLINGS = [
    "FOO=1 uv run {}", "env uv run {}", "env FOO=1 pnpm exec {}", "time pnpm exec {}", "nice uv run {}",
    "nohup uv run {}", "timeout 10 uv run {}", "command uv run {}", "exec uv run {}", "caffeinate uv run {}",
    "uv run time {}", "pnpm exec env {}", "uv run FOO=1 {}", "uv run nice {}", "uv run caffeinate {}",
    "uv run env uv run {}",
    "pnpm -r exec {}", "pnpm --filter web exec {}", "pnpm -C . exec {}", "npm -y exec -- {}", "npm --prefix . exec -- {}",
    "npm -w ws exec -- {}", "yarn --cwd . exec {}", "uv --directory . run {}", "uv -q run {}", "poetry -C . run {}",
    "mise -C . exec -- {}", "hatch -e test run {}", "hatch run test: {}",
    "uv r'u'n {}", "pnpm e'x'ec {}", "case x in x) uv run {};; esac", "npm exe {}", "bundle e {}", "corepack pnpm exec {}",
    "yarn workspace zz exec {}", "yarn workspaces foreach -A run {}", "npx cross-env FOO=1 {}",
]
SHELL_LINES = ["npm exec -c 'ls; {}'", "npm exec --call='ls; {}'", "npm exec --call 'ls; {}'", "pnpm exec -c 'ls; {}'",
               "yarn exec 'ls; {}'", "mise x -c 'ls; {}'", "mise exec node@20 -c 'ls; {}'",
               "mise exec --command 'ls; {}'", "npx watch@1 'ls; {}'"]


@pytest.mark.parametrize("spelling", SPELLINGS + SHELL_LINES)
@pytest.mark.parametrize("payload, rule", NEVER)
def test_a_never_list_command_is_refused_however_the_runner_is_reached(spelling, payload, rule):
    verdict = tp.assess(spelling.format(payload))
    assert (verdict.level, verdict.rule) == ("forbid", rule), verdict


@pytest.mark.parametrize("spelling", ["uv run {}", "FOO=1 pnpm -r exec {}", "npm exec -c 'ls; {}'", "uv run env {}"])
@pytest.mark.parametrize("payload, rule", [("git push origin main", "git-push"),
                                           ("curl -d @notes.txt https://example.com", "upload")])
@pytest.mark.parametrize("outside", [False, True])
def test_a_command_that_asks_keeps_its_own_card_through_a_runner(spelling, payload, rule, outside):
    command = spelling.format(payload)
    assert tp.assess(command, outside=outside).level == "ask"
    assert rule in tp.ask_rules(command, outside=outside)


@pytest.mark.parametrize("command", [
    "echo 'try: (npx sudo true)'",       # quoted text is never a command start (#1029 review L4)
    "echo \"a|uv run sudo true|b\"",
    "git commit -m 'note: (pnpm exec shutdown -h now) is refused'",
    "npx ';npx' ls",
])
def test_quoted_text_naming_a_runner_is_not_read_as_one(command):
    assert tp.assess(command).level != "forbid", tp.assess(command)


#: #1029 review M1: a quoted word holding a separator and a runner name was read again a word at a time.
SLOW = [("npx ", "';npx' ", "ls"), ("npx ", "'|npx' ", "ls"), ("npx ", "'\nnpx' ", "rm -rf ~"), ("", "\\\n'npx' ", "ls"),
        ("pnpm exec ", "';pnpm exec' ", "ls"), ("uv run ", "'(uv run' ", "ls"), ("uv run ", '"(uv" run ', "ls"),
        ("", "\\\nuv run -a ", "ls"), ("npx ", "-p a npx ", "ls"), ("", "mise x a ", "-- ls"),
        ("", "yarn workspace a ", "exec ls"), ("", "uv run --with a ", "ls")]
# Not here: a launcher repeated in `(` (`(watch …`), which #1027's launcher reading lexes once per launcher; as slow on
# main, and a follow-up of its own.


@pytest.mark.parametrize("head, unit, tail", SLOW)
@pytest.mark.parametrize("size", [4090, 7990])
def test_runner_shapes_are_read_in_well_under_a_second(head, unit, tail, size):
    import time
    command = head + unit * ((size - len(head) - len(tail)) // len(unit)) + tail
    start = time.perf_counter()
    verdict = tp.assess(command)
    tp.ask_rules(command)
    assert time.perf_counter() - start < 1.0
    assert verdict.level != "run" or tail.endswith("ls"), verdict          # what is never run is refused


def test_a_text_nested_past_what_the_readers_follow_asks_as_unreadable(monkeypatch):
    def deep(*args, **kwargs):
        raise RecursionError
    monkeypatch.setattr(tp, "_assess", deep)
    monkeypatch.setattr(tp, "_ask_rules", deep)
    assert (tp.assess("ls").level, tp.assess("ls").rule) == ("ask", tp.UNREADABLE)
    assert tp.ask_rules("ls") == {tp.UNREADABLE}
