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


UNIT = "uv run --with a "      # each level: `a …` may be the command (`--with` taking no value), or the next runner


def test_more_commands_through_runners_than_are_read_asks_as_unreadable():
    under = UNIT * (tp.MAX_RUNNER_STARTS - 1) + "ls"
    assert len(tp._runner_commands(under)) == tp.MAX_RUNNER_STARTS
    assert tp.assess(under).level == "run"                                       # at the limit: as before
    verdict = tp.assess(UNIT * tp.MAX_RUNNER_STARTS + "ls")
    assert (verdict.level, verdict.rule) == ("ask", tp.UNREADABLE), verdict
    verdict = tp.assess(UNIT * tp.MAX_RUNNER_STARTS + "rm -rf ~")
    assert verdict.level != "run", verdict
