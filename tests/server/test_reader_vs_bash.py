"""The reader against the real /bin/bash (macOS only: Linux has another bash): bash runs, and writes, nothing the reader
doesn't list. `reader_vs_bash` says how; the long run is by hand before a release (its docstring)."""
import dataclasses
import itertools
import json
import sys

import pytest

from server.services import shell_copy, shell_grammar, terminal_policy as tp
from tests.server import command_places, reader_vs_bash as rv

macos = pytest.mark.skipif(sys.platform != "darwin", reason="commands run in macOS's own bash 3.2")


@pytest.mark.macos
@macos
@pytest.mark.parametrize("mode, count, lang", [("random", 9000, "none"), ("random", 9000, "en_US.UTF-8"), ("short", 9000, "none"),
                                               ("letters", 5000, "en_US.UTF-8"), ("words", 2500, "none"),
                                               ("shapes", 4000, "none")])
def test_bash_runs_only_what_the_reader_lists(mode, count, lang, tmp_path, capsys, record_property):
    texts = itertools.chain(rv.SEEDS, itertools.islice(getattr(rv.Texts(1), mode)(), count))
    counts, found, _, price = rv.compare(shell_grammar.read, texts, tmp_path, lang=lang, globs=mode == "words")
    record_property("counts", json.dumps(counts))
    record_property("refused_but_fine_for_bash", json.dumps({why: len(some) for why, some in price.items()}))
    with capsys.disabled():
        print(f"\n{mode} {lang}: {dict(counts)}")
        for why, some in sorted(price.items(), key=lambda p: -len(p[1]))[:4]:
            print(f"    refused, fine for bash: {len(some)} {why}")
    assert not found, found[:5]
    assert counts["compared"] > count // 8 and counts["commands run"] > counts["compared"] > 100 * counts["lost"]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("kind", ["places", "arms", "around a #"])
def test_a_command_bash_runs_is_found_by_its_name(kind, tmp_path, monkeypatch):
    """Also where Arslan can't read the line, which the reader's own comparison leaves out."""
    if kind == "around a #":
        lines = [*itertools.islice(command_places.around_a_hash(1), 4000)]
    else:
        lines = [head + line for head in command_places.UNREAD for line in (command_places.PLACES if kind == "places" else command_places.ARMS)]
    ran = dict(rv.that_run([line.replace("PUSH", "git push") for line in lines], ("git", "push"), tmp_path))
    assert len(ran) > len(lines) * (.3 if kind == "around a #" else .9)
    assert [line for line in ran if "git-push" not in tp.ask_rules(line)] == []
    # Where bash complains of nothing that never closes, it is found by the reading itself: the look at every word would hide a misread quote.
    every_start = shell_copy.every_start
    monkeypatch.setattr(shell_copy, "every_start", lambda command, forms: () if forms else every_start(command, forms))
    assert [line for line, never_closes in ran.items() if not never_closes and "git-push" not in tp.ask_rules(line)] == []


def drop_last(r):
    return dataclasses.replace(r, commands=r.commands[:-1], fixed=r.fixed[:-1], folders=r.folders[:-1])


def one_word_less(r):
    return dataclasses.replace(r, commands=tuple(c[:-1] if len(c) > 1 else c for c in r.commands))


KEPT_BACK = {"fewer commands": drop_last, "other words": one_word_less,
             "other folder": lambda r: dataclasses.replace(r, folders=tuple(("",) for _ in r.folders)),
             "fewer files": lambda r: dataclasses.replace(r, writes=())}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("kind", KEPT_BACK)
def test_a_reading_that_keeps_something_back_is_found(kind, tmp_path):
    """The comparison's own check: a reader that keeps something back fails, each kind by its own name."""
    def read(text):
        reading = shell_grammar.read(text)
        return KEPT_BACK[kind](reading) if reading.understood else reading
    texts = itertools.islice(rv.Texts(1).random(), 3000)
    _, found, _, _ = rv.compare(read, texts, tmp_path, lang="none")
    assert kind in {k for k, *_ in found}
