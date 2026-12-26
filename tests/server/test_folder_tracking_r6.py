"""Additive folder observations preserve main's reader and all named policy rules."""
from collections import Counter
from itertools import product
import json
import shlex

import pytest

from server.services import shell_grammar as sg, terminal_policy as tp
from tests.server.folder_revision_data import MAIN, load_revision
from tests.server import test_folder_tracking_matrix as matrix
from tests.server import test_folder_tracking_r3_matrix as revisions
from tests.server import test_folder_tracking_r4 as r4
from tests.server import test_quoted_args_file_run as quoted
from tests.server import test_quoted_command_word as words
from tests.server import quoted_args_file_run_evidence as evidence
from tests.server import quoted_args_option_profiles as profiles
from tests.server.test_s2a3_folder_tracking import A, B, DEL, FIND

# Whole-corpus comparisons: over pytest-timeout's 120 s default on CI runners and under load.
pytestmark = pytest.mark.timeout(600)

# Includes implicit targets, expansions, stack operations, wrappers, loops,
# options, patterns and quote/escape/case spellings accepted by main's reader.
CD_FORMS = (
    'cd', 'cd -', 'cd "$D"', 'cd $D', 'cd "$(pwd)"', 'popd', 'pushd $D',
    'command cd x', 'for x in 1 2; do cd x; done', 'cd -P x', 'cd -- x',
    'cd -L x', 'pushd', 'pushd +1', 'pushd -1', 'cd ~someone', 'cd "~/x"',
    'cd x*', "cd ''", 'cd x y', 'time cd x', 'exec cd x',
    'while false; do cd x; done', 'until true; do cd x; done',
    "'cd' x", '"cd" x', r'c\d x', 'CD x', 'cd x', 'cd ~',
)
SEPARATORS = ('; ', ' && ', '\n')
ENDS = (
    ('rm "-rf" "/"', 'forbid', 'wipe-root'),
    ("rm '-rf' '/'", 'forbid', 'wipe-root'),
    ('security "dump-keychain"', 'forbid', 'keychain-secrets'),
    ('git "push" origin topic', 'ask', 'git-push'),
    ("git 'push' origin topic", 'ask', 'git-push'),
)


@pytest.fixture
def prefix_never_tracks(monkeypatch):
    original = sg._Reader._change_folder

    def checked(self, *args):
        assert self.out.track_folders, "Prefix parsing must never call _change_folder"
        return original(self, *args)

    monkeypatch.setattr(sg._Reader, "_change_folder", checked)


@pytest.mark.parametrize("form, separator, endpoint", tuple(product(CD_FORMS, SEPARATORS, ENDS)))
def test_named_rule_after_unfollowable_move(form, separator, endpoint, prefix_never_tracks):
    end, level, rule = endpoint
    text = form + separator + end
    result = tp.assess(text)
    assert (result.level, result.rule) == (level, rule)
    assert not sg.read_prefix(text).refused
    assert sg.read(text).understood
    if level == 'ask':
        assert tp.ask_rules(text) == {rule}


def named_family():
    seeds = {program + rest for rule, _, program, rest in words.RULES}
    seeds.update(quoted.spelled(command, spelling, 'plain')
                 for command, _, _ in quoted.NAMED for spelling in quoted.FAMILIES)
    seeds.update(quoted.spelled(command, spelling, 'plain')
                 for _, command, _, _ in quoted.OPTION_OPERATIONS for spelling in quoted.FAMILIES)
    # Quote operands of each simple named-rule family too, including families
    # absent from NAMED. Compound seeds retain their original syntax.
    seeds.update(' '.join((program, *(shlex.quote(arg) if not arg.isalnum() else '"' + arg + '"'
                                     for arg in shlex.split(rest))))
                 for _, _, program, rest in words.RULES if '&&' not in rest and '<' not in rest)
    seeds = sorted(seeds)
    for (f, form), (s, separator), (j, seed) in product(enumerate(CD_FORMS), enumerate(SEPARATORS), enumerate(seeds)):
        # Default sample (FOLDER_TRACKING_EVIDENCE_FULL=1 keeps all): a Latin square, so every seed
        # meets every separator once and the move form rotates, reaching every form under each separator.
        if revisions.FULL or f == (j + s) % len(CD_FORMS):
            yield form + separator + seed


# A rule added after MAIN on purpose: the deploy CLIs' deploy and write verbs ask as `publish`, and a shell on a
# deployed machine as `remote-shell`; on these CLIs and vercel, a verb the reader cannot place (an unknown option before
# it) asks as `publish` too. The option profiles' controls and unknown-option rows name these programs, so exactly those
# rows may move from run to that one rule, and only as many as counted here; every other row, and the reader on every
# row, stays main's.
DEPLOY_PROGRAMS = profiles.DEPLOY_PROGRAMS
# The rows that move, the same with or without FOLDER_TRACKING_EVIDENCE_FULL: 64 controls (8 per deploy CLI); 100
# unknown-option rows (4 spellings x 3 positions on each of the 8 deploy CLIs, and the 4 before vercel's verb).
LATER_DEPLOY_ROWS = {"controls": 64, "unknown": 100}
# The same for the registries' and cloud tools beside them (`profiles.PUBLISH_PROGRAMS`), whose publish verb is read past an
# option before it: the unknown one's 4 spellings before each verb and within docker's `image push`, and docker's own
# options at that place. From run to `publish` alone.
LATER_PUBLISH_ROWS = {"controls": 2, "unknown": 36}
# The deploy rule (2026-11-14), also on purpose: the deploy CLIs' secret verbs ask as `secret-write` (heroku's
# `config:set` rows above among them), and the measured deploy, publish and secret-write gaps of other programs
# (`uv publish`, `gcloud app deploy`…) ask as `publish` or `secret-write`. Counted apart, on the default sample.
GAP_PROGRAMS = frozenset(tp._PUBLISH_MORE) | frozenset(tp._SECRET_WRITE)
# Sweep: 28 `uv publish` rows. Named, policy and positive: every row is the quoted-word table's `secret-write` seed
# (`gh secret set ZZ`) asking as `secret-write` where main ran it.
LATER_GAP_ROWS = {"sweep": 28, "named": 6, "policy": 48, "positive": 28}
# Also on purpose: a heredoc body that sets a secret asks as `secret-write` where main ran it, as a body with
# `npm publish` or `git push` already asks on main (`evidence.HEREDOC_SECRET_ROWS`). Counted apart, on the default
# sample.
LATER_HEREDOC_ROWS = {"negative": 1}
LATER_OPTION_ROWS = {"sweep": 24, "controls": 6, "unknown": 3}     # S2a-3 interim (#964): rows that add `unreadable` for a command in an option


def later_heredoc_secret(text, before, after):
    # From run, or from asking as `unreadable` (a launcher the reader can't place, as `xargs printf … 'prefix<newline>
    # gh secret set ZZ'`): main's `publish` rule reads such a line the same way (the full corpus, v0.1.65).
    return ((before.level, before.rule or '') in {('run', ''), ('ask', tp.UNREADABLE)}
            and (after.level, after.rule) == ('ask', 'secret-write')
            and tp.ask_rules(text) == {'secret-write'} and evidence.heredoc_secret_write(text))
# Round 1 of the #897 review, also on purpose: a registry publish with its tool's documented dry-run option
# (`tp._DRY_RUN`: `cargo publish --dry-run`) publishes nothing, so `publish` leaves its rules and every other rule
# stays. Counted apart, on the default sample: every one is cargo's, spelled quoted, escaped or after another command.
LATER_DRY_RUN_ROWS = {"named": 18, "positive": 25, "composition": 16, "standalone": 16}


def later_deploy_rule(text, before, after, programs=DEPLOY_PROGRAMS):
    return ((before.level, after.level) == ('run', 'ask') and after.rule in {'publish', 'remote-shell', 'secret-write'}
            and tp.ask_rules(text) == {after.rule}
            and any(words and words[0].lower() in programs for words in sg.read(text).commands))


def later_dry_run(text, main_rules):
    # Every other rule stays; with none left, a line the reader doesn't understand asks as `unreadable`.
    rest, rules = main_rules - {'publish'}, tp.ask_rules(text)
    return ('publish' in main_rules and (rules == rest or not rest and rules == {tp.UNREADABLE})
            and (any(words and tp._dry_run(words[0].lower(), words[1:]) for words in tp._command_words(text))
                 or evidence.body_dry_run(text)))


def later_option_command(text, before, after, main_rules):
    # S2a-3 interim (#964): a tool given a command in an option's value adds `unreadable`; nothing else changes.
    if not tp._option_command(tp._command_words(text)):
        return False
    same = (after.level, after.rule, after.reason) == (before.level, before.rule, before.reason)
    new = (before.level, after.level, after.rule, after.reason) == ('run', 'ask', tp.UNREADABLE, tp.HIDDEN_OPTION)
    return (same or new) and tp.ask_rules(text) == main_rules | {tp.UNREADABLE}


@pytest.mark.parametrize("corpus", ('named', 'policy', *evidence.GENERATORS))
def test_no_cwd_equals_main(corpus, monkeypatch, prefix_never_tracks, tmp_path):
    baseline = load_revision(MAIN, monkeypatch)
    if corpus == 'named':
        texts = named_family()
    elif corpus == 'policy':
        texts = matrix._parameters(matrix.policy_cases) | matrix._parameters(words) | matrix._parameters(quoted)
    else:
        # By default the quoted-argument suite's own stratified rows; every row with FULL.
        rows = list(evidence.GENERATORS[corpus]())
        texts = (text for _, text in (rows if revisions.FULL else evidence.stratified(rows)))
    counts = Counter()
    later = publishes = gaps = dry = heredocs = options = 0
    for text in texts:
        before, after = baseline.assess(text), tp.assess(text)
        main_rules = baseline.ask_rules(text)
        if later_deploy_rule(text, before, after):
            later += 1
            before, main_rules = after, {after.rule}    # the cwd check below then holds the new rule
        elif after.rule == "publish" and later_deploy_rule(text, before, after, profiles.PUBLISH_PROGRAMS):
            publishes += 1
            before, main_rules = after, {after.rule}
        elif later_deploy_rule(text, before, after, GAP_PROGRAMS):
            gaps += 1
            before, main_rules = after, {after.rule}
        elif later_heredoc_secret(text, before, after):
            heredocs += 1
            before, main_rules = after, {after.rule}
        elif later_dry_run(text, main_rules):
            dry += 1
            before, main_rules = after, tp.ask_rules(text)
        elif later_option_command(text, before, after, main_rules):
            options += 1
            before, main_rules = after, tp.ask_rules(text)
        elif tp.runs_launchctl(text) and after == tp.assess(text, outside=True):
            # v0.1.66 (the launchd gap): launchctl reads inside as it does outside (test_launchctl_exec_deny_0166).
            before, main_rules = after, tp.ask_rules(text, outside=True)
        assert (after.level, after.rule, after.reason) == (before.level, before.rule, before.reason), text
        assert tp.ask_rules(text) == main_rules, text
        main_read, reading = baseline.shell_grammar.read(text), sg.read(text)
        assert (reading.understood, reading.why, reading.capped, reading.commands) == (
            main_read.understood, main_read.why, main_read.capped, main_read.commands), text
        anchored = tp.assess(text, cwd=tmp_path)
        assert anchored.level == before.level or (before.level, anchored.level) == ('run', 'ask'), text
        if anchored.level == before.level:
            assert anchored.rule == before.rule, text
        counts[before.level + '->' + anchored.level] += 1
    assert later == LATER_DEPLOY_ROWS.get(corpus, 0), (corpus, later)
    assert publishes == LATER_PUBLISH_ROWS.get(corpus, 0), (corpus, publishes)
    assert revisions.FULL or gaps == LATER_GAP_ROWS.get(corpus, 0), (corpus, gaps)
    assert revisions.FULL or dry == LATER_DRY_RUN_ROWS.get(corpus, 0), (corpus, dry)
    assert revisions.FULL or heredocs == LATER_HEREDOC_ROWS.get(corpus, 0), (corpus, heredocs)
    assert revisions.FULL or options == LATER_OPTION_ROWS.get(corpus, 0), (corpus, options)
    print('R6_IDENTITY ' + json.dumps({'corpus': corpus, 'cases': sum(counts.values()), 'differences': 0,
                                     'later_deploy_rule': later, 'later_dry_run': dry, 'with_cwd': counts},
                                    sort_keys=True))


def test_folder_corpus_identity_and_transitions(tmp_path, monkeypatch, prefix_never_tracks):
    from tests.server.test_s2a3_folder_tracking import stand_in_rules
    # Use the same stand-in policy rules as all earlier folder matrices.
    stand_in_rules.__wrapped__(monkeypatch)
    baseline = load_revision(MAIN, monkeypatch)
    corpora = {'original': revisions.repository_corpus(), 'structural': revisions.structural_corpus(),
               'no-effect': matrix._chains()[1], 'common': {text for _, text in r4.common_cases()}}
    assert {k: len(v) for k, v in corpora.items()} == {
        'original': 1340, 'structural': 11816, 'no-effect': 297, 'common': 576}
    plain = tmp_path / 'matrices'
    plain.mkdir()
    matrix.make_plain_tree(set.union(*corpora.values()), plain)
    # Fixed sample by default; FOLDER_TRACKING_EVIDENCE_FULL=1 runs every text.
    cohorts = [(name, revisions.sampled(texts), plain) for name, texts in corpora.items()]
    for topology in ('plain', 'outside-link', 'inside-link', 'deep-link', 'missing'):
        work, outside = tmp_path / topology, tmp_path / (topology + '-outside')
        work.mkdir()
        (outside / B).mkdir(parents=True)
        prefix = A
        if topology == 'plain':
            (work / A / B).mkdir(parents=True)
        elif topology == 'outside-link':
            (work / A).symlink_to(outside, target_is_directory=True)
        elif topology == 'inside-link':
            (work / 'zz-real' / B).mkdir(parents=True)
            (work / A).symlink_to(work / 'zz-real', target_is_directory=True)
        elif topology == 'deep-link':
            (work / A).mkdir()
            (work / A / 'zz-link').symlink_to(outside, target_is_directory=True)
            prefix += '/zz-link'
        texts = {f'{move} {prefix}/{B} && {parent} {up} && {end}'
                 for move, parent, up, end in product(('cd', 'pushd'), ('cd', 'pushd'),
                 ('..', '../.', '../'), (DEL + ' zz-file', FIND + ' zz-file -delete'))}
        assert len(texts) == 24
        cohorts.append((topology, texts, work))
    for name, texts, cwd in cohorts:
        transitions, causes = Counter(), Counter()
        for text in texts:
            before, unknown, after = baseline.assess(text), tp.assess(text), tp.assess(text, cwd=cwd)
            assert (unknown.level, unknown.rule, unknown.reason) == (before.level, before.rule, before.reason), text
            assert tp.ask_rules(text) == baseline.ask_rules(text), text
            assert before.level == after.level or (before.level, after.level) == ('run', 'ask'), text
            if before.level == after.level:
                assert before.rule == after.rule, text
            else:
                assert after.rule in ('delete-outside', 'protected-write'), text
                causes[after.rule] += 1
            transitions[before.level + '->' + after.level] += 1
        print('R6_FOLDERS ' + json.dumps({'corpus': name, 'cases': len(texts), 'differences': 0,
                                       'with_cwd': transitions, 'causes': causes}, sort_keys=True))


@pytest.mark.parametrize('form', CD_FORMS[:24])
def test_unknown_folder_stays_unknown(form):
    reading = sg.read(form + '; cd zz-known; echo ok > zz-file')
    assert reading.understood
    assert reading.commands[-1] == ('echo', 'ok')
    assert reading.folders[-1] == ()
    assert reading.writes[-1] == ('zz-file', ())
