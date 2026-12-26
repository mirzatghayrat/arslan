"""`security find-generic-password` and `find-internet-password` print the password with `-w` or `-g`. That never runs, in
whatever order the options come and also when they are written together (`-ws NAME` is `-w -s NAME`), as getopt reads
them. Text only: nothing here is run."""
import itertools

import pytest

from server.services import terminal_policy as tp

FINDS = ("find-generic-password", "find-internet-password")
#: The letters that take a value, per command (security's own usage text).
VALUES = {FINDS[0]: "acCDGjls", FINDS[1]: "acCdDjlpPrst"}
PRINTS = ("-w", "-g")


def _refused(command: str) -> bool:
    verdict = tp.assess(command)
    return (verdict.level, verdict.rule) == ("forbid", "keychain-secrets")


@pytest.mark.parametrize("find", FINDS)
@pytest.mark.parametrize("prints", PRINTS)
def test_in_every_order_apart_and_together(find, prints):
    for one, two in itertools.permutations(VALUES[find], 2):
        apart = (prints, f"-{one} NAME", f"-{two} other")
        together = (f"{prints}{one} NAME -{two} other", f"-{two} other {prints}{one} NAME", f"{prints}{one}NAME",
                    f"-{two}other {prints}{one}", f"-h{prints[1]}{one} NAME", f"{prints}wg{one} NAME")
        for options in (*map(" ".join, itertools.permutations(apart)), *together):
            assert _refused(f"security {find} {options}"), options


@pytest.mark.parametrize("options", ["-gw", "-wg", "-hw", "-hg", "-ww", "-wh"])
def test_flags_alone_together(options):
    assert all(_refused(f"security {find} -s NAME {options}") for find in FINDS)


@pytest.mark.parametrize("line", [
    "security {find} '-ws' NAME", 'security {find} "-ws" NAME', "security -v {find} -ws NAME", "command security {find} -ws NAME",
    "P=$(security {find} -ws NAME)", "echo a; security {find} -ws NAME | pbcopy", "sh -c 'security {find} -ws NAME'",
    "security {find} -s \\\n NAME -wa me", "./build.sh && security {find} -ws NAME", "security {find} -wsNAME>/dev/null",
    "security {find} -a 'me; you' -ws NAME", "security {find} -s 'a;b' '-g'",
    "./build.sh && security {find} '-ws' NAME", './build.sh && security {find} "-w" -s NAME',
    "/usr/bin/security {find} -ws NAME", "./build.sh && /usr/bin/security {find} -s NAME -w"])
def test_wherever_it_stands_in_a_line(line):
    assert all(_refused(line.format(find=find)) for find in FINDS)


@pytest.mark.parametrize("options", [
    "-s NAME", "-s work", "-swork", "-sw", "-sg -a me", "-a w", "-l gw", "-h", "-s NAME | grep -gw x", "-s NAME && ls -gh",
    "-s NAME; grep -wg x f", "-s work-wa", "-a me -s NAME login.keychain", "-s NAME # -ws", "-Gnote", "-s NAME -Gw",
    "-l -gw-note", "-s NAME -GS", "-d work -s NAME", "-s '-w b'"])
def test_an_item_asked_for_without_its_password_is_not_refused(options):
    assert not any(_refused(f"security {find} {options}") for find in FINDS), options


@pytest.mark.parametrize("line", ["security help find-generic-password", "echo find-generic-password -ws NAME",
                                  "man security", "security find-certificate -a -p", "security list-keychains"])
def test_what_only_names_it_is_not_refused(line):
    assert not _refused(line)
