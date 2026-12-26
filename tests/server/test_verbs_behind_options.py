"""A push or a publish asks however its line is spelled: with options between the program and its verb, and behind a package
runner that starts the program. An option Arslan doesn't know may take the next word or not, and the stricter reading
holds. Text only: nothing here is run."""
import re

import pytest

from server.services import card_purpose, shell_grammar, terminal_policy as tp
from tests.server.conftest import computing

#: (rule, lines). Options first, then runners.
ASKS = {
    "git-push": [
        "git -C web push", "git -c user.name=a push origin main", "git --no-pager -C web push", "git --git-dir=a/.git push",
        "npx git push", "uv run git push", "poetry run git -C web push", "bundle exec git push origin main"],
    "publish": [
        # npm and pnpm: options before the verb, one of their own and one that isn't known
        "npm --tag next publish", "npm --prefix web publish", "npm -w a publish", "npm --workspace=a publish",
        "npm --workspaces publish", "npm -ws publish", "npm --loglevel silent publish", "npm --other publish",
        "npm --other value publish", "npm --json false publish", "npm --tag --registry https://r.example publish",
        "npm $OPTIONS publish", "npm -- publish", "pnpm -r publish", "pnpm --filter a publish", "pnpm -F a publish",
        "pnpm -C web publish", "yarn --cwd web publish", "yarn --cwd web npm publish", "yarn workspace a npm publish",
        "yarn workspace a publish", "yarn workspaces foreach npm publish", "yarn workspaces foreach -A npm publish",
        "yarn workspaces foreach --from a --recursive npm --tolerate-republish publish",
        # gh: between its two words too, and an option another command of gh gives a value
        "gh --repo a/b pr create --fill", "gh pr --repo a/b create --fill", "gh pr -R a/b merge 3", "gh pr -f create",
        "gh release -R a/b create v1", "gh --other a issue close 3", "gh --other a api -X POST repos/a/b/issues",
        "gh api --other a repos/a/b/issues -f title=x",
        # PyPI
        "twine upload dist/*", "twine --no-color upload dist/*", "python -m twine upload dist/*",
        "python3 -m twine upload dist/*", "python3.12 -m twine --no-color upload dist/*", "python3 -u -m twine upload dist/*",
        "python3 -W ignore -mtwine upload dist/*", "python3 -um twine upload dist/*", "python3 -m uv publish",
        "python3 -m poetry publish", "uv --directory p publish", "uv --other p publish",
        # the other programs of the same rule
        "cargo -p a publish", "cargo --locked publish", "cargo +stable publish", "cargo --config a=b publish",
        "docker --context p push a", "docker --log-level info image --other push a", "kubectl -n p apply -f x",
        "kubectl --context p apply -f x", "kubectl -o yaml rollout restart d", "terraform -chdir=i --other apply",
        # behind a runner
        "npx npm publish", "npx -y npm publish", "npx npm --tag next publish", "npx -p npm npm publish",
        "npx --package=npm -- npm publish", "npx -c 'npm publish'", "npx --call='npm publish'", "npm exec -- npm publish",
        "npm exec npm publish", "npm --prefix web exec -- npm publish", "npm x -- npm publish", "bunx npm publish",
        "pnpx npm publish", "corepack npm publish", "corepack yarn@4 --cwd web npm publish", "bun x npm publish", "pnpm exec npm publish", "pnpm dlx npm publish", "pnpm -r exec npm publish",
        "pnpm --filter a exec npm --tag next publish", "yarn exec npm publish", "yarn exec 'npm publish'",
        "yarn dlx npm publish", "uvx twine upload dist/*", "uvx twine@6.1.0 upload dist/*", "uvx --from twine twine upload dist/*",
        "uv tool run twine upload dist/*", "uv run twine upload dist/*", "uv run --with twine twine upload dist/*",
        "uv run --with twine python -m twine upload dist/*", "uv run -m twine upload dist/*", "uv --directory p run twine upload dist/*",
        "uv run .venv/bin/twine upload dist/*", "uv run env A=b twine upload dist/*", "uv run bash -c 'twine upload dist/*'",
        "pipx run twine upload dist/*", "pipx run twine==6.1.0 upload dist/*", "poetry run twine upload dist/*",
        "pipenv run twine upload dist/*", "pdm run twine upload dist/*", "hatch run twine upload dist/*",
        "conda run -n a twine upload dist/*", "uvx uv publish", "npx npx npm publish", "uv run gh pr create --fill",
        # a runner before a deploy program asks as the program does
        "npx vercel --prod", "npx vercel@latest --prod", "npx vercel deploy", "pnpm dlx vercel --prod", "bunx vercel --prod",
        "npx netlify deploy --prod", "npx netlify-cli deploy --prod", "npx netlify-cli@17 deploy", "npx firebase deploy",
        "npx firebase-tools deploy", "npx wrangler deploy", "npx wrangler@4 deploy", "pnpm wrangler deploy", "yarn wrangler deploy",
        "yarn run wrangler deploy", "pnpm exec wrangler deploy", "pnpm --filter a exec wrangler -c w.toml deploy",
        "npx eas submit", "npx eas-cli submit -p ios", "bundle exec fastlane deliver"],
    "secret-write": ["pnpm exec gh secret --repo a/b set K", "npx wrangler@4 secret put K", "pnpm wrangler secret --env a put K"],
    "upload": ["uv run gh release upload v1 a.zip", "uv run aws --profile p s3 cp a s3://b/a"],
}
ROWS = [(rule, line) for rule, lines in ASKS.items() for line in lines]

#: Everyday lines with the same programs, options and runners. None publishes, and none asks.
QUIET = [
    "git -C web status", "git --no-pager log -3", "git -c color.ui=always diff", "git --git-dir=a/.git log", "git -C web fetch",
    "npm --prefix web test", "npm --prefix web run build", "npm -w a run lint", "npm --workspaces --if-present run test",
    "npm --silent run lint", "npm -s run build -- --mode production", "npm --workspace publish run build", "npm ci --no-audit",
    "npm --loglevel warn install", "npm --json ls", "npm view publish", "npm --other value ls", "npm help publish",
    "pnpm -r build", "pnpm --filter a test", "pnpm -C web lint", "pnpm -w install", "pnpm --filter a exec tsc --noEmit",
    "pnpm exec eslint .", "pnpm vitest run", "yarn --cwd web build", "yarn workspace a test", "yarn workspace a run lint",
    "yarn workspaces foreach -A run build", "yarn npm info a", "yarn tsc", "yarn run eslint .", "yarn dlx prettier --check .",
    "gh --repo a/b pr view 3", "gh pr --repo a/b view 3", "gh pr -R a/b list --search create", "gh -R a/b issue list",
    "gh release --repo a/b list", "gh release --repo a/b view v1", "gh run view 1 --log-failed", "gh api repos/a/b/pulls",
    "gh pr diff 3 -R a/b", "gh pr checks 3 --repo a/b", "gh pr --repo a/b status",
    "twine check dist/*", "twine --no-color check dist/*", "python3 -m twine check dist/*", "python3 -m pip install -e .",
    "python3 -m pytest -q", "python3 -m http.server", "python3 -m build", "python3 -m venv .venv", "python3 -m json.tool a.json",
    "uv --directory p sync", "uv --directory p run pytest -q", "uv --quiet lock --check", "uv run --with twine pytest -k upload",
    "cargo --locked build", "cargo +stable test", "cargo -p a check", "cargo --color always clippy",
    "docker --context p ps", "docker compose logs web", "docker --log-level info images", "kubectl -n p get pods",
    "kubectl --context p describe deployment a", "kubectl -n p logs d/apply", "terraform -chdir=i plan", "terraform -chdir=i show",
    "npx tsc", "npx tsc --noEmit", "npx -y prettier --check .", "npx eslint .", "npx vitest run", "npx playwright test",
    "npm exec -- tsc --noEmit", "npm exec tsc", "npm x -- eslint .", "bunx tsc", "pnpm dlx prettier --check .",
    "uvx ruff check .", "uvx ruff@0.6 format --check .", "uvx --from ruff ruff check .", "uv tool run mypy .", "uv run pytest -q",
    "uv run python -m pytest -q", "uv run ruff check .", "uv run -m pytest tests/test_publish.py", "pipx run black --check .",
    "poetry run pytest", "poetry run mypy .", "pipenv run flake8", "pdm run pytest", "hatch run test", "conda run -n a pytest",
    "bundle exec rspec", "bundle exec rubocop", "npx npm view a", "npx npm --json ls", "uv run git -C web status",
    "uv run gh pr --repo a/b view 3", "npx wrangler types", "npx wrangler@4 whoami", "npx vercel --version",
    "npx firebase-tools --version", "pnpm wrangler dev", "npx netlify-cli status", "bundle exec fastlane lanes",
    "npm run publish-docs-preview", "npm test -- publish", "npx jest publish", "uv run pytest -k 'publish and not upload'",
    "yarn workspaces foreach -A run publish", "yarn workspaces foreach -Apt run publish", "yarn workspaces foreach -A test -t publish",
    "yarn exec npm publish --dry-run", "yarn dotenv npm publish --dry-run", "yarn workspace a exec npm publish --dry-run",
    "uvx --from npm publish", "uv run --directory npm publish", "gh -R pr create list", "kubectl -n apply get pods",
]


#: An option Arslan doesn't know before a verb that only looks something up, and `push` or `publish` as a name further on:
#: a package, an image, a file. None asks. The other everyday verbs: `test_an_everyday_verb_is_read_as_the_verb`.
OTHER_VERBS = {
    "npm": ["npm --new view publish", "npm --new=1 view publish", "npm -Z view publish", "npm --new value ls publish",
            "npm view --new publish", "npm --new -w a outdated publish", "npm --new pkg get publish", "npm --new help publish"],
    "pnpm": ["pnpm --new list publish", "pnpm --new why publish", "pnpm -r --new why publish", "pnpm --new --filter a list publish"],
    "yarn": ["yarn --new why publish", "yarn --new list publish", "yarn --cwd web --new info publish", "yarn --new=1 why publish"],
    "cargo": ["cargo --new tree -p publish", "cargo --new search publish", "cargo +stable --new search publish",
              "cargo -Z new tree publish"],
    "twine": ["twine --new check upload", "twine --new check dist/upload", "twine -Z check upload", "twine --no-color --new check upload"],
    "docker": ["docker --new ps", "docker --new images push", "docker --new logs push", "docker --context p --new logs push",
               "docker image --new ls push", "docker image --new inspect push"],
    "terraform": ["terraform --new validate", "terraform --new show destroy", "terraform --new output apply",
                  "terraform -chdir=i --new show apply"],
    "git": ["git --new status", "git --new log -3", "git --new -C web diff"],
}


@pytest.mark.parametrize("line", ["gh --new list pr create", "gh pr --new view create", "gh --new status release create v1",
                                  "kubectl --new get apply -f a", "kubectl --new logs delete pod a"])
def test_gh_and_kubectl_give_an_unknown_option_the_next_word(line):
    assert tp.assess(line).rule == "publish"


#: One option of each program's own before its verb, and as the value of one an everyday verb of that program.
KNOWN = ["npm --tag test publish", "npm --prefix test publish", "npm -C test publish", "pnpm -F build publish",
         "pnpm --dir build publish", "docker -c build push a", "npm -w run publish", "pnpm --filter build publish",
         "pnpm -C test publish", "yarn --cwd build publish", "yarn --cwd test npm publish", "yarn npm --tag test publish",
         "cargo --config build publish", "cargo --color run publish", "twine --no-color upload a", "docker --context build push a",
         "docker -H run image push a", "terraform -chdir=plan apply", "kubectl -n get apply -f a", "kubectl --context logs delete pod a",
         "gh -R list pr create", "npx --package test npm publish", "uv run --with run twine upload a", "uvx --from build twine upload a"]


@pytest.mark.parametrize("line", KNOWN)
def test_an_options_value_is_no_verb(line):
    assert tp.assess(line).rule == "publish"


@pytest.mark.parametrize("line", [
    "yarn --json build npm publish", "yarn --new add npm publish", "yarn -Y run npm publish", "yarn npm --new add publish"])
def test_what_yarn_hands_npm_publish_to_asks(line):
    assert tp.assess(line).rule == "publish"


@pytest.mark.parametrize("line", [line for lines in OTHER_VERBS.values() for line in lines])
def test_an_unknown_option_before_an_everyday_verb_asks_nothing(line):
    assert tp.assess(line).level == "run" and not tp.ask_rules(line)


@pytest.mark.parametrize("group", tp._OTHER_VERBS)
def test_an_everyday_verb_is_read_as_the_verb(group):
    program, *lead = group.split()
    for verb in tp._PUBLISH_FIRST[program]:
        if [*verb[:len(lead)]] == lead:
            for word in tp._OTHER_VERBS[group]:
                for option in ("--new", "-Y"):
                    assert not list(tp._placed(program, (*lead, option, word, *verb[len(lead):]), {verb})), (word, verb)


def test_an_option_with_its_value_attached_takes_no_word():
    assert not list(tp._placed("npm", ("--new=1", "a", "publish"), {("publish",)}))


def test_no_publish_verb_is_among_the_everyday_ones():
    for group, words in tp._OTHER_VERBS.items():
        program, *lead = group.split()
        assert not words & {verb[len(lead)] for verb in tp._PUBLISH_FIRST[program] if [*verb[:len(lead)]] == lead}, group
    for program, (values, flags) in tp._LEADING_OPTIONS.items():
        assert not values & flags, program


@pytest.mark.parametrize("rule, line", ROWS, ids=[line for _, line in ROWS])
def test_it_asks_with_its_rule(rule, line):
    verdict = tp.assess(line)
    assert (verdict.level, verdict.rule) == ("ask", rule)


@pytest.mark.parametrize("line", QUIET)
def test_an_everyday_line_still_runs(line):
    assert tp.assess(line).level == "run" and not tp.ask_rules(line)


def test_there_are_as_many_quiet_rows():
    assert len(QUIET) == len(set(QUIET)) and len(ROWS) == len(set(ROWS))
    assert len(QUIET) >= 100


# ── every verb, at every place an option can stand ───────────────────────────────────────────────────────────────

FORMS = [("--other",), ("--other", "value"), ("--other=value",), ("-Y",), ("-Y", "a b"), ("-Yvalue",), ("--other", "--more", "v")]
VERBS = [(program, verb) for program, verbs in sorted(tp._PUBLISH_FIRST.items()) for verb in sorted(verbs)]


@pytest.mark.parametrize("program, verb", VERBS, ids=[" ".join((p, *v)) for p, v in VERBS])
def test_an_unknown_option_hides_no_verb(program, verb):
    for form in FORMS:
        for gap in range(len(verb) + 1):
            words = (program, *verb[:gap], *form, *verb[gap:], "a")
            assert "publish" in tp._named_rules(words), words


@pytest.mark.parametrize("program", sorted(tp._RUNNERS))
def test_every_runner_is_read_past_its_options(program):
    for head in (head for head in tp._RUNNERS[program] if head[-1] is None):      # yarn's one for npm: see above
        lead = tuple("a" if word is None else word for word in head[:-1])
        for form in ((), ("--",), *FORMS):
            for gap in range(len(lead) + 1) if form != ("--",) else (len(lead),):
                words = (program, *lead[:gap], *form, *lead[gap:])
                assert "publish" in tp._named_rules((*words, "npm", "--tag", "next", "publish")), words
                assert "git-push" in tp._named_rules((*words, "git", "-C", "web", "push")), words
                assert not tp._named_rules((*words, "npm", "test")), words


@pytest.mark.parametrize("line, asks", [
    ("npm --tag next publish --dry-run", False), ("npx npm publish --dry-run", False), ("npm --dry-run publish", False),
    ("cargo --locked publish -n", False), ("uvx uv publish --dry-run", False),
    ("npm --tag next publish --dry-run=false", True), ("npm publish --tag --dry-run", True), ("npx npm publish --no-dry-run", True),
])
def test_a_dry_run_is_read_the_same_way(line, asks):
    assert (tp.assess(line).rule == "publish") is asks and (tp.assess(line).level == "run") is not asks


# ── the parts by themselves ──────────────────────────────────────────────────────────────────────────────────────

def test_after_two_dashes_every_word_is_an_operand():
    assert not list(tp._placed("npm", ("--", "--tag", "next", "publish"), {("publish",)}))
    assert list(tp._placed("npm", ("--tag", "next", "--", "publish"), {("publish",)}))


def test_what_a_runner_starts():
    assert tp._started(("npx", "tsc@5", "-p", "web")) == (("tsc", "-p", "web"),)
    assert tp._started(("npx", "@a/tsc", "-p", "web")) == ()                     # a scoped package is another program
    assert tp._started(("python3", "-c", "print(1)", "-m", "pytest")) == ()      # all after `-c CODE` is the code's own
    assert tp._started(("python3", "-Wd", "-X", "dev", "-m", "pytest", "-q")) == (("pytest", "-q"),)


def test_past_the_cap_a_publish_stands_for_the_rest():
    assert tp._started(("npx", *("--a", "npx") * 200))[-1] == ("npm", "publish")


def test_past_four_times_the_longest_line_a_publish_stands_for_the_rest():
    started = tp._started((*("npx",) * 60, "a" * 7000))
    assert started[-1] == ("npm", "publish") and len(started) < 10
    assert ("npm", "publish") not in tp._started(("npx", "npx", "a" * 7000))


def test_behind_a_runner_only_the_kinds_that_rest_on_the_card_are_read(monkeypatch):
    monkeypatch.setattr(tp, "_own_rules", lambda words: set() if words[0] == "npx" else {"publish", "shortcuts", "remote-shell"})
    assert tp._named_rules(("npx", "heroku")) == {"publish", "remote-shell"}
    assert tp._named_rules(("npx", "npm")) == {"publish"}


# ── a shell on a deployed machine ────────────────────────────────────────────────────────────────────────────────

SHELLS = ["fly ssh console", "fly -a x ssh console", "flyctl ssh console -C ls", "heroku run bash", "heroku -a x run bash",
          "heroku run:detached x", "heroku run:inside web bash"]


@pytest.mark.parametrize("runner", ["npx ", "npx --yes ", "npx --other value ", "bunx ", "pnpm dlx ", "pnpm exec ", "yarn dlx ",
                                    "npm exec -- ", "uv run -- ", "bundle exec "])
@pytest.mark.parametrize("line", SHELLS)
def test_a_shell_on_a_deployed_machine_asks_behind_a_runner(runner, line):
    program, rest = line.split(" ", 1)
    for text in (runner + line, f"{runner}{program}@8 {rest}"):
        assert tp.assess(text).rule == "remote-shell" == tp.assess(line).rule, text
        assert tp.ask_rules(text) == {"remote-shell"}, text
        for around in (f"cd web && {text}", f"bash -c '{text}'"):
            assert "remote-shell" in tp.ask_rules(around), around
        assert "remote-shell" in tp.ask_rules(f"echo ${{x:-1}}; {text}"), text


@pytest.mark.parametrize("line", [
    "npx heroku@8 logs", "npx heroku@8 logs --tail -a x", "npx heroku@8 ps", "npx heroku@8 help run", "npx heroku@8 --help",
    "npx heroku@8 releases", "npx heroku@8 config -a x", "npx fly status", "npx fly -a x status", "npx fly logs",
    "npx flyctl version", "npx fly help ssh", "npx fly ssh --help", "bunx heroku@8 apps", "pnpm dlx heroku@8 logs",
    "npx run bash", "uv run console", "bundle exec rails console"])
def test_its_everyday_neighbours_ask_nothing(line):
    assert tp.assess(line).level == "run" and not tp.ask_rules(line)
    assert tp.ask_rules(f"echo ${{x:-1}}; {line}") == {"unreadable"}


# ── a line Arslan stops in ───────────────────────────────────────────────────────────────────────────────────────

STOPS = "echo ${x:-1}"


@pytest.mark.parametrize("line", ["npm --tag next publish", "gh pr --repo a/b create", "python3 -m twine upload dist/*",
                                  "npx wrangler@4 deploy", "uv run twine upload dist/a", "npm --message 'a; b' publish"])
def test_it_asks_too_where_arslan_stops_reading(line):
    for text in (f"{STOPS}; {line}", f"{line}; {STOPS}", f"{STOPS} && {line} && ls", f"for a in b; do {line}; done; {STOPS}",
                 f"/usr/bin/env -i true; {line}", "echo \"it's; " + line.replace("'a; b'", "a")):
        assert not shell_grammar.read(text).understood
        assert "publish" in tp.ask_rules(text), text


@pytest.mark.parametrize("line, rule", [
    ("npx git push", "git-push"), ("git -C web push", "git-push"), ("uv run git -C web push", "git-push"),
    ("npx wrangler@4 secret put A", "secret-write"), ("gh secret --repo a/b set K", "secret-write"),
    ("npx heroku@8 config:set K=v", "secret-write"), ("gh release --repo a/b upload v1 a.zip", "upload"),
    ("npx gh release --repo a/b upload v1 a.zip", "upload")])
def test_every_kind_asks_there(line, rule):
    assert rule in tp.ask_rules(line), line
    assert rule in tp.ask_rules(f"{STOPS}; {line}")


def test_a_program_named_by_its_path_is_read_past_its_options():
    assert tp.assess("/usr/local/bin/npm --tag next publish").rule == "publish"


@pytest.mark.parametrize("line", ["npm --prefix web test", "npx tsc", "uvx ruff check .", "gh --repo a/b pr view 3", "git -C web status",
                                  "echo 'npm --tag next publish'", "git commit -m 'then npm --tag next publish'",
                                  "cat > N.md <<'EOF'\nnpx npm publish\nEOF"])
def test_an_everyday_line_there_asks_nothing_new(line):
    assert tp.ask_rules(f"{STOPS}\n{line}\n") == {"unreadable"}


# ── the card says the same as for the plain line ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line, plain", [
    ("npm --tag next publish", "npm publish"), ("npx npm publish", "npm publish"), ("uvx twine upload dist/*", "twine upload dist/*"),
    ("python3 -m twine upload dist/*", "twine upload dist/*"), ("npx wrangler@4 deploy", "wrangler deploy"),
    ("npx netlify-cli deploy", "netlify deploy"), ("npx firebase-tools deploy", "firebase deploy"),
    ("yarn exec npm publish", "npm publish"), ("yarn -s dotenv npm publish ./a-1.2.3.tgz", "npm publish ./a-1.2.3.tgz"),
    ("pnpm exec npm publish", "npm publish"), ("pnpm exec gh secret --repo a/b set K", "gh secret --repo a/b set K"),
])
def test_the_card_says_what_the_plain_line_says(line, plain):
    assert card_purpose.consequence(line) == card_purpose.consequence(plain) is not None


@pytest.mark.parametrize("line", [
    "npx --registry https://r.example npm publish", "npx --registry=https://r.example -- npm publish",
    "npm exec --registry https://r.example -- npm publish", "npx --yes --registry https://r.example pnpm publish",
    "uv run npx --registry https://r.example npm publish", "npx -- npm publish --registry https://r.example",
    "npx --registry https://r.example yarn publish", "npx --registry https://r.example yarn exec npm publish"])
def test_the_card_names_the_registry_its_runner_was_given(line):
    assert card_purpose.consequence(line) == card_purpose.consequence("npm publish --registry https://r.example")
    assert "r.example" in card_purpose.consequence(line)


def test_a_runners_registry_is_not_another_registrys():
    assert card_purpose.consequence("npx --registry https://r.example yarn npm publish") == card_purpose.consequence("yarn npm publish")
    assert card_purpose.consequence("npx --registry https://r.example cargo publish") == card_purpose.consequence("cargo publish")
    two = card_purpose.consequence("npx --registry https://r.example npm publish --registry https://s.example")
    assert two == card_purpose.consequence("npm publish --registry https://r.example --registry https://s.example")
    assert "example" not in two


# ── time ─────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line", [
    "npm " + "--a b " * 1200 + "publish", "npx " + "--a npx " * 900 + "npm publish", "uv run " + "--a b " * 1200 + "pytest",
    "docker run " + "--a b " * 1200 + "x", "npx " * 1500 + "npm publish", "echo ${x:-1}; " + "npx --a b tsc; " * 500,
    # a path's slashes, read again at each of them; each runner's words, read again at the next one
    "yarn " * 64 + "--a '" + "\\" * 7674 + "'", "pnpm " * 64 + "--a " + "/" * 7676,
    "npx " * 64 + "--" + "/" * 7600, "npx " * 30 + "bash -c '" + "npx " * 30 + "--" + "/" * 7000 + "'",
    "python3 -m " * 700 + "twine upload x", "uv run " + "nice uv run " * 600 + "npm publish", "gh pr " + "$A " * 2000 + "create",
], ids=lambda line: re.sub(r"\s.*", "", line[:20]))
def test_a_crafted_line_is_read_fast(line):
    with computing() as took:
        tp.ask_rules(line)
    assert took.seconds < 3.0
