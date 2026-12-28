"""v0.1.69: git with options of its own before the verb (`git -C sub clone https://…`) brings the question about its site
before the run, as `git clone https://…` does (`net_policy._connects_to`). Only the moment of the question moves: the
verdict, the rules and what the line may reach are the same."""
from __future__ import annotations

import pytest

from server.services import net_policy, terminal_policy
from tests.server.sbx.test_net_a_proxy import CONV, _turn
from tests.server.test_a_sign_in_in_the_folder_0169 import _Answers, home, work  # noqa: F401
from tests.server.test_full_path_programs_ask_first_0169 import ASKS, CARD, SITE, URL, _fresh, _says  # noqa: F401

VERBS = [f"clone {URL}.git", f"fetch {URL}.git main", f"pull {URL}.git main", f"push {URL}.git main", f"ls-remote {URL}.git"]


# ── which lines ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("options", [
    "-C sub", "-C sub -C deeper", "-C ../other", "-C /tmp/x", '-C "a folder"', '-C "$DIR"', "-c core.quotepath=off",
    "-c http.version=HTTP/1.1", "--git-dir=sub/.git", "--git-dir sub/.git", "--work-tree=sub", "--work-tree sub",
    "--namespace=n", "--config-env=user.name=NAME", "--config-env user.name=NAME", "--exec-path=/usr/lib/git", "-p",
    "--paginate", "-P", "--no-pager", "--bare", "--no-optional-locks", "--literal-pathspecs", "-C clone", "-C --unknown",
    "--no-pager -C sub -c user.name=me --git-dir=.git",
])
@pytest.mark.parametrize("verb", VERBS, ids=lambda verb: verb.split()[0])
def test_gits_own_options_are_passed_over(options, verb):
    assert net_policy._connects_to(f"git {verb}") == net_policy._connects_to(f"git {options} {verb}") == ASKS
    assert net_policy._connects_to(f"cd x && /usr/bin/git {options} {verb} | tail -3") == ASKS


@pytest.mark.parametrize("line", [
    f"git --unknown clone {URL}", f"git -Csub clone {URL}", f"git -C sub --unknown clone {URL}", f"git -pC sub clone {URL}",
    f"git -- clone {URL}",                                                  # where its verb stands isn't sure
    f"git -C {URL}", f"git -C clone {URL}", f"git -C clone status {URL}", f"git -c clone={URL}", "git -C", "git -c", "git",
    f"git -C sub commit -m 'see {URL}'", f"git -C sub remote add origin {URL}", f"git --no-pager log --grep {URL}",
    f"git -C sub config remote.origin.url {URL}", f"git -C sub grep clone {URL}",
    f"git -c user.name={URL} fetch origin", f"git -C sub -c http.{URL}.x=y pull",     # only an option names it
])
def test_no_question_before_any_other_line_of_gits(line):
    assert net_policy._connects_to(line) == set()


@pytest.mark.parametrize("line", [f"GIT clone {URL}", f"Git -C sub fetch {URL} main", f"CURL -O {URL}", f"Wget {URL}"])
def test_a_programs_name_counts_in_any_case(line):
    """The Mac's disk finds the program by any of them. git's verb and options are git's own, so their case stays."""
    assert net_policy._connects_to(line) == ASKS
    assert net_policy._connects_to(line.replace(" clone ", " CLONE ").replace(" fetch ", " Fetch ")) == (
        ASKS if "git" not in line.lower() else set())


def test_only_the_verbs_own_words_name_a_site():
    assert net_policy._connects_to(f"git -c user.name=https://other.example/me -C sub clone {URL}") == ASKS


@pytest.mark.parametrize("line, level, rules", [
    (f"git -C sub push {URL}.git main", "ask", {"git-push"}), (f"git -C sub clone {URL}.git", "run", set())])
def test_the_verdict_and_the_rules_are_unchanged(line, level, rules):
    assert (terminal_policy.assess(line).level, terminal_policy.ask_rules(line)) == (level, rules)


# ── at the gate ──────────────────────────────────────────────────────────────

LINE = f"git -C sub clone {URL}.git"


async def test_a_yes_before_the_run_opens_it_and_isnt_asked_for_again(execution_db, monkeypatch):
    log, result, *_ = await _says(monkeypatch, LINE, times=2)
    assert log == [CARD, "run: got there", "run: got there"] and result["ok"]


async def test_a_no_before_the_run_is_the_only_question(execution_db, monkeypatch):
    log, *_ = await _says(monkeypatch, LINE, yes=False, times=2)
    assert log == [CARD, "run: refused", "run: refused"]


async def test_a_line_with_an_unknown_option_is_asked_about_after_its_run(execution_db, monkeypatch):
    log, *_ = await _says(monkeypatch, LINE.replace("-C sub", "--unknown"), times=2)
    assert log == ["run: refused", CARD, "run: got there"]


async def test_the_card_is_the_one_of_the_bare_line(execution_db, work):  # noqa: F811
    cards = []
    for line in (LINE, LINE.replace("-C sub ", "")):
        asker = _Answers()
        async with _turn(f"{CONV}-{len(cards)}", asker=asker):
            await net_policy.preflight(line, f"{CONV}-{len(cards)}", folder=work)
        [card] = asker.frames
        cards.append((card["target"], card["title"], card["detail"].replace("-C sub ", "")))
    assert cards[0] == cards[1]


@pytest.mark.parametrize("line", ["git -C sub clone https://github.com/a/b.git", "git clone https://github.com/a/b.git"])
async def test_a_built_in_site_a_read_line_reaches_is_not_asked_about(execution_db, work, line):  # noqa: F811
    asker = _Answers()
    async with _turn(CONV, asker=asker):
        assert await net_policy.preflight(line, CONV, folder=work) == {}
    assert asker.frames == []
