"""What a line says is read to its end: a redirection bash reads twice, a loop that changes folder, a program written with
its path, a command after an open quote, after a # that starts no comment, or in the arm of a `case`. Text only: nothing here is run."""
import json
import time
from pathlib import Path

import pytest

from server.services import card_purpose, shell_copy, shell_grammar, terminal_policy as tp
from tests.server.conftest import computing

EVERY_START = shell_copy.every_start


@pytest.fixture(autouse=True)
def only_the_reading_itself(monkeypatch):
    """The look at each word of a line that never closes finds a command in a misread line too, and would hide the misreading: here it is off."""
    monkeypatch.setattr(shell_copy, "every_start", lambda command, forms: () if forms else EVERY_START(command, forms))


#: What opens and never closes, again and again.
NEVER_CLOSED = ["a${|#|#(#\n", ")\"f()#\n${"]

LIST = "\n".join(f"- `--flag{i}` sets `value{i}`" for i in range(12))

#: A text for a program that may run it: a `$(` or a backquote opens in it and doesn't close, and an odd quote follows.
OPEN_IN_A_TEXT = {
    "a backquote": f"perl <<'E'\n`\nit isn't\n{LIST}\nE\n",
    "a substitution, then another text": f"bash <<'E'\n$(\n$'\nE\nsort <<'E'\n{LIST}\nE\n",
}
COMMANDS = [("echo \"$(git push)\"", "git-push"), ("X=$(npm publish)", "publish"), ("echo `ssh h uptime`", "remote-shell"),
            ("X=$(rm -rf ~/x)", "delete-outside")]


@pytest.mark.parametrize("text", OPEN_IN_A_TEXT.values(), ids=OPEN_IN_A_TEXT)
@pytest.mark.parametrize("command, rule", COMMANDS, ids=[rule for _, rule in COMMANDS])
def test_a_command_in_a_substitution_is_read_after_a_text_with_an_open_quote(text, command, rule):
    assert rule in tp.ask_rules(text + command)


@pytest.mark.parametrize("run", ["bash {f}", "bash -x {f}", "sh ./{f}", "/bin/zsh {f}", ". ./{f}", "source {f}", "cd a && bash {f}",
                                 "time bash {f}", "env bash {f}", "env A=b sh {f}", "nohup bash ./{f}", "timeout 5 /bin/zsh {f}"])
@pytest.mark.parametrize("name", ["deploy.py", "deploy.js", "deploy.mjs", "deploy.ts"])
def test_a_long_script_a_shell_runs_is_read_as_shell_whatever_its_name(name, run):
    """A name in .py, .js or .ts says another language only while no shell runs the file."""
    write = f"cat > {name} <<'EOF'\ncat <<'E'\n{LIST}\nE\ngit push\nEOF\n"
    assert "git-push" in tp.ask_rules(write + run.format(f=name))
    for other in ("python3 {f}", "time python3 {f}", "uv run {f}", "ruff check . {f}", "npm publish --dry-run {f}", "./tools/shfmt {f}"):
        assert tp.ask_rules(write + other.format(f=name)) == {tp.UNREADABLE}, other


@pytest.mark.parametrize("comment", ["# don't forget the tag\n", "\n  # it's the last one\n# and that's all\n"])
def test_a_comment_before_the_line_is_not_its_title(comment):
    """The title is the first command's."""
    line = "./build.sh && git push origin main"
    assert card_purpose.phrase(comment + line, lang="en") == card_purpose.phrase(line, lang="en")


#: Blanks to Python and none to bash: a # after one is a letter of its word.
NO_BLANK_TO_BASH = [c for c in map(chr, range(0x3001)) if c.isspace() and c not in " \t\n"]
#: Lines read by the whole reader, and by the named rules alone.
READ_OR_NOT = ["", "./build.sh && ", "cat > f.md <<'E'\nit isn't\nE\n./build.sh; "]


@pytest.mark.parametrize("before", READ_OR_NOT, ids=["read", "after a step", "after a text"])
@pytest.mark.parametrize("command, rule", [("git push", "git-push"), ("(npm publish)", "publish"), ("rm -rf ~/x", "delete-outside")])
def test_a_comment_starts_only_after_what_bash_takes_for_a_blank(command, rule, before):
    line = before + "echo a%s#1; " + command
    assert [letter for letter in NO_BLANK_TO_BASH if rule not in tp.ask_rules(line % letter)] == []
    assert rule not in tp.ask_rules(line % " ")


def test_a_title_starts_only_after_such_a_comment():
    line = "%s# 1; git push\n./build.sh"
    assert all("Publish" in card_purpose.phrase(line % letter, lang="en") for letter in NO_BLANK_TO_BASH)
    assert "Publish" not in card_purpose.phrase(line % " ", lang="en")


@pytest.mark.parametrize("before", READ_OR_NOT, ids=["read", "after a step", "after a text"])
@pytest.mark.parametrize("word", ["a\\ #1", "a\\;#1", "a\\\n#1", "$(b)#1", "`b`#1", "`b`#it's\n'", "<(b)#1", "${x:- #1}", "$((1 + 2 #1\n))", "$(b `c #1`)", "'b'\\\n#1"])
def test_a_letter_of_a_word_starts_no_comment(word, before):
    assert "git-push" in tp.ask_rules(f"{before}echo {word}; git push")
    assert tp.assess(f"{before}echo {word}; security dump-keychain").level == "forbid"


@pytest.mark.parametrize("before", READ_OR_NOT, ids=["read", "after a step", "after a text"])
@pytest.mark.parametrize("expression", ["^(#|$)", "^$|#", "(a)#", "^[[:space:]]*(#.*)?$", "(a |#b)", '^"a b"(#|$)', "^(TODO|FIXME #1)", "(a;#b)", "(a\n#b)", "(\\) #b)",
                                        '("a ]] b" #c)', "$'\\''(#|$)", "${y:-)}(#|$)", "(a ]] #b)", "x]](#|$)", "($(b) #)", '"a\\"b"(#|$)', "(a} #b)", "a && $y =~ (a #b)"])
def test_a_letter_of_a_regular_expression_starts_no_comment(expression, before):
    line = f"{before}if [[ $x =~ {expression} ]]; then ls; fi%s git push"
    assert "git-push" in tp.ask_rules(line % ";")
    assert "git-push" not in tp.ask_rules(line % " #")


@pytest.mark.parametrize("before", READ_OR_NOT, ids=["read", "after a step", "after a text"])
@pytest.mark.parametrize("line", ["DIR=~/a; f()# it's\n{ git push; }; f", "echo 'a =~ b'; f()# it's\n{ git push; }; f",
                                  "[[ $x =~ ^a ]]; case b in a)# it's\nls;; b) git push;; esac",
                                  "[[ $x =~ ^a ]] && cat <(# it's\nls); git push", "[[ $x =~ ^a || (# it's\n$y = b ) ]]; git push",
                                  "echo \"x [[ a =~ b\"; (# it's\nls; git push); a 'b'", "echo x [[ a =~ b; (# it's\nls; git push); a 'b'",
                                  "[[ a =~ b && (# it's\n-n a) ]]; ls; git push; a 'b'", "[[ a =~ $(b # it's\n) ]]; ls; git push; a 'b'",
                                  "[[ a =~ \\( ]] # it's\nls; git push; a 'b'", "[[ a =~ ${y:-(} ]] # it's\nls; git push; a 'b'",
                                  "echo x [[ a =~ b; (a)# it's\nls; git push; a 'b'", "grep \"x [[ a =~ b\" f | (# it's\nls; git push); a 'b'",
                                  "grep 'x [[ a =~ b' f | (# it's\nls; git push); a 'b'", "[[ a =~ b # it's\n]]; ls; git push; a 'b'",
                                  "echo [[a =~ b | (# it's\nls; git push); a 'b'", "echo x [[ a =~ b\n(# it's\nls; git push); a 'b'",
                                  "[[ a =~ b ]]; echo a =~ b | (# it's\nls; git push); a 'b'", "echo x[[ a =~ b | (# it's\nls; git push); a 'b'"])
def test_a_comment_outside_a_regular_expression_is_one(line, before):
    assert "git-push" in tp.ask_rules(before + line)


@pytest.mark.parametrize("before", ["echo a\t", "echo a\n", "echo a;", "echo a &", "echo a |", "(", " ", "echo a \\\n", "echo a;\\\n", "echo $(a) ", "echo ${x} ", "(a) ", "(a)"], ids=ascii)
@pytest.mark.parametrize("head", READ_OR_NOT[:2], ids=["read", "after a step"])
def test_a_command_named_in_a_comment_asks_nothing(before, head):
    for comment in ("# it's x; git push\nls", "#'x'; git push\nls"):
        assert "git-push" not in tp.ask_rules(head + before + comment + ")" * (before == "(")), comment


@pytest.mark.parametrize("before", READ_OR_NOT, ids=["read", "after a step", "after a text"])
@pytest.mark.parametrize("line", ["[[ a =~ ([[ #$(a)) ]]; git push", "[[ a =~ b ]] && [[ $y =~ ^(#|$) ]]; git push", "[[ $x == 'a' && $y =~ ^(#|$) ]]; git push", "[[ ( $y = b || $x =~ ^(#|$) ) ]]; git push",
                                  "[[ $x =~ ^(feature/a-long-name|bugfix/a-long-name|release/a-long-name|#) ]]; git push",
                                  "A=(a)#b && git push", "a >(b)#b; git push", "((1+(2 #b))); git push", "((1 #b)); git push", "a x\\\n\\\n# 1; git push", "a \\\n# \"x\n(git push); a \"b\"", "a; \\\n# \"x\na; git push; a \"b\"",
                                  "a ${z:-(} # \"x\na; git push; a \"b\"", "bash -c ${cat:-\"a\nb; git push\"}"])
def test_a_command_after_what_stands_around_a_comment_is_found(line, before):
    """Each of these goes wrong when one bracket, one joined line or one start of a command is read otherwise."""
    assert "git-push" in tp.ask_rules(before + line)


@pytest.mark.parametrize("line", ["echo $((1+$(a 1 # it's\n))); bash -c 'a; git push'", "echo ${z:-(}; bash -c 'a; git push' # it's",
                                  "./build.sh; bash -c \"# it's\nls; git push; a 'b'\""])
def test_a_shells_text_is_read_whole_after_such_a_bracket(line):
    """Nothing in it is left unread: only then does a command that never runs count there too."""
    assert tp.ask_rules(line) == {"git-push"}
    assert tp.assess(line.replace("git push", "sudo ls")).level == "forbid"


ARMS = ["case $x in 1) %s;; esac", "case $x in\n  1|2) %s ;;\n  *) ls ;;\nesac", "r() { case $1 in (a) %s;; esac; }; r a"]


@pytest.mark.parametrize("arm", ARMS, ids=["one line", "lines", "a function"])
@pytest.mark.parametrize("before", ["./build.sh; ", "cat > f.md <<'E'\nit isn't\nE\n./build.sh; "], ids=["after a step", "after a text"])
def test_a_command_beside_its_case_pattern_is_found(arm, before):
    for command, rule in [*COMMANDS, ("npm publish", "publish"), ("rm -rf ~/x", "delete-outside"), ("bash -c 'ls; git push'", "git-push")]:
        assert rule in tp.ask_rules(before + arm % command), command


@pytest.mark.parametrize("arm", ARMS, ids=["one line", "lines", "a function"])
@pytest.mark.parametrize("command", ["sudo ls", "security dump-keychain", "bash -c 'ls; sudo ls'"])
def test_a_command_beside_its_case_pattern_is_refused(arm, command):
    assert tp.assess("./build.sh; " + arm % command).level == "forbid"


@pytest.mark.parametrize("before", READ_OR_NOT, ids=["read", "after a step", "after a text"])
@pytest.mark.parametrize("line", ["cat <(a ${z# # it's}\n) & git push", "echo a${z# $(a #$(a)} & git push", "A=(a $(${z:-\t# it's\n)\n) & git push # it's",
                                  "echo a$(b &>f\\;\\\t# \"x\n); git push\na 'b'", "echo a`b $((1+(2 # it's)))\n`; bash -c 'a; git push'\na 'b'",
                                  "cat <(b ${z:-${z# \\\n# \"x}}\n) | bash -c 'a; git push'; a \"b\""])
def test_a_command_in_a_line_that_never_closes_is_found(line, before, monkeypatch):
    """bash complains there and runs the rest."""
    monkeypatch.setattr(shell_copy, "every_start", EVERY_START)
    assert "git-push" in tp.ask_rules(before + line)


def test_a_line_that_closes_is_read_without_that():
    """So nothing changes for it: the everyday lines, alone and after a step Arslan can't read, and a text with an apostrophe."""
    fixtures = Path(__file__).parent / "fixtures"
    lines = [line.partition(" | ")[2].strip().replace("\\n", "\n") for line in (fixtures / "commands52_0166.txt").read_text(encoding="utf-8").splitlines()
             if not line.startswith("#")] + [row[0] for row in json.loads((fixtures / "full_access_everyday_1272.json").read_text(encoding="utf-8"))]
    lines += ["mytool <<'E'\nit isn't $(\nE\nls", "cat <<E\nit isn't\nE\nls", "echo \"${x:-it's}\"", "echo it\\'s # it's",
              "echo ${x:- #1}; ls", "echo `a # it's`; ls", "echo `a # \\`it's\nb`; ls", "./b # `it's`\nls", "echo ${z:-(}; ls", "((1 #b)); ls"]
    assert len(lines) > 400
    assert [line for line in lines for whole in (line, "./build.sh && " + line) if shell_copy._shorter(whole)[1]] == []


@pytest.mark.parametrize("unit", NEVER_CLOSED)
def test_a_long_text_of_brackets_that_never_close_is_read_fast(unit):
    with computing(time.process_time) as took:
        assert tp.UNREADABLE in tp.ask_rules(("./x `a`; " + unit * tp.MAX_COMMAND_CHARS)[:tp.MAX_COMMAND_CHARS])
    assert took.seconds < 2


@pytest.mark.parametrize("line", ["cat > f.md <<'E'\nit isn't (always) git push\n1) git push\nE\n./build.sh", "./build.sh; echo 'a) git push'; case $x in 1) ls;; esac",
                                  "./build.sh; grep -n '(a) git push' f", "./build.sh; cat <(a) git push"])
def test_a_text_that_names_a_command_after_a_bracket_asks_nothing(line):
    assert "git-push" not in tp.ask_rules(line)


@pytest.mark.parametrize("line", ["a <&-''", 'a >&-""', "a >&'-'", "a >&'$(b)'", "a >&'`b`'", "a >&'~/b'", "a >&'*'", "a >&' 1'",
                                  "a >&'1 b'", "a >&'b\\\\c'", "a >&'b?'", "a >&'b\"c'", "a >&'\u0661'"])
def test_a_redirection_bash_reads_otherwise_is_not_understood(line):
    assert not shell_grammar.read(line).understood


@pytest.mark.parametrize("line", ["a 2>&1", "a <&-", "a >&-", "a > 'log'", "a >&log", "a &> 'my log'", "a 2>&'1'", "a >&'log'", 'a >& "my log.txt"'])
def test_an_ordinary_redirection_is_understood_as_before(line):
    read = shell_grammar.read(line)
    assert read.understood and (line not in ("a 2>&1", "a <&-", "a >&-", "a 2>&'1'") or not read.writes)


@pytest.mark.parametrize("name", ["\u0661", "\uff11", "\u00b2", "\u0661\u0661", "1\u0661"], ids=ascii)
def test_a_digit_of_another_script_names_a_file(name):
    """Only 0 to 9 number an open file."""
    assert [target for target, _ in shell_grammar.read(f"a >&{name}").writes] == [name]
    assert not shell_grammar.read("a >&1 2>&'1' <&0").writes


@pytest.mark.parametrize("loop", ["for x in 1 2; do rm -rf b; cd ..; done", "while a; do echo x > b; cd ..; done",
                                  "until cd ..; do rm -rf b; done", "for x in 1 2; do for y in 1; do cd ..; done; rm b; done",
                                  "for x in 1 2; do rm -rf b; (cd \"$y\"); cd ..; done"])
def test_a_loop_that_changes_folder_may_run_anywhere(loop):
    """From its second round on, what stands before the change runs in the new folder too."""
    r = shell_grammar.read(loop)
    assert r.understood and not any(r.folders) and not any(where for _, where in r.writes)


@pytest.mark.parametrize("loop", ["for x in 1 2; do rm -rf b; (cd ..; ls); done", "for x in 1 2; do echo x > b; done",
                                  "for x in 1; do rm b; cd .. | a; done", "for x in 1; do rm b; cd .. & done"])
def test_a_loop_that_stays_is_read_as_before(loop):
    r = shell_grammar.read("cd a; " + loop)
    assert r.understood and r.folders[1] == ("", "a") and all(where == ("", "a") for _, where in r.writes)


@pytest.mark.parametrize("program, rest, rule", [
    ("/usr/bin/sudo", "ls", "sudo"), ("/usr/sbin/diskutil", "eraseDisk JHFS+ x disk9", "raw-disk"),
    ("/bin/dd", "if=a of=/dev/disk9", "raw-disk"), ("/sbin/newfs_hfs", "/dev/disk9", "raw-disk"),
    ("/sbin/shutdown", "-h now", "shutdown"), ("/sbin/reboot", "", "shutdown"), ("/bin/kill", "-9 -1", "kill-all"),
    ("/usr/bin/security", "dump-keychain", "keychain-secrets")])
@pytest.mark.parametrize("before", ["", "./build.sh && ", "echo a; "])
def test_a_program_that_never_runs_is_refused_by_its_full_path(program, rest, rule, before):
    for name in (program, program.rsplit("/", 1)[-1]):
        verdict = tp.assess(f"{before}{name} {rest}")
        assert (verdict.level, verdict.rule) == ("forbid", rule), name


@pytest.mark.parametrize("line", ["./shutdown -h now", "./tools/sudo ls", "/usr/bin/sudoers x", "ls /usr/bin/sudo",
                                  "/opt/tools/bin/reboot x", "/usr/sbin/diskutil list", "/bin/kill -9 123"])
def test_another_program_or_a_harmless_use_is_not_refused(line):
    assert tp.assess(line).level != "forbid"


@pytest.mark.parametrize("line", ["vercel\necho hi", "cd web && vercel \nls", "URL=$(vercel)\necho $URL", "vc\nls",
                                  "if true; then vercel\nfi"])
def test_a_deploy_alone_on_its_line_asks_after_a_step_the_reader_stops_at(line):
    assert "publish" in tp.ask_rules("./build.sh && " + line)


@pytest.mark.parametrize("line", ["npm i -g \\\n vercel\nls", "npm i next \\\nvercel \\\nnext\nls", "npm i vercel\nls",
                                  "cat > a <<'EOF'\nvercel\nnext\nEOF", "printf 'a\nvercel\nb'", "which vercel\nls"])
def test_a_line_that_only_names_the_deploy_program_asks_nothing_more(line):
    assert not tp.ask_rules(line)
    assert tp.ask_rules("./build.sh && " + line) == {tp.UNREADABLE}
