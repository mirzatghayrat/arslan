"""What a line says is read to its end: a redirection bash reads twice, a loop that changes folder, a command
after an open quote. Text only: nothing here is run."""
import pytest

from server.services import card_purpose, shell_grammar, terminal_policy as tp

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


@pytest.mark.parametrize("line", ["a <&-''", 'a >&-""', "a >&'-'", "a >&'$(b)'", "a >&'`b`'", "a >&'~/b'", "a >&'*'", "a >&' 1'",
                                  "a >&'1 b'", "a >&'b\\\\c'", "a >&'b?'", "a >&'b\"c'"])
def test_a_redirection_bash_reads_otherwise_is_not_understood(line):
    assert not shell_grammar.read(line).understood


@pytest.mark.parametrize("line", ["a 2>&1", "a <&-", "a >&-", "a > 'log'", "a >&log", "a &> 'my log'", "a 2>&'1'", "a >&'log'", 'a >& "my log.txt"'])
def test_an_ordinary_redirection_is_understood_as_before(line):
    assert shell_grammar.read(line).understood


@pytest.mark.parametrize("loop", ["for x in 1 2; do rm -rf b; cd ..; done", "while a; do echo x > b; cd ..; done",
                                  "until cd ..; do rm -rf b; done", "for x in 1 2; do for y in 1; do cd ..; done; rm b; done"])
def test_a_loop_that_changes_folder_may_run_anywhere(loop):
    """From its second round on, what stands before the change runs in the new folder too."""
    r = shell_grammar.read(loop)
    assert r.understood and not any(r.folders) and not any(where for _, where in r.writes)


@pytest.mark.parametrize("loop", ["for x in 1 2; do rm -rf b; (cd ..; ls); done", "for x in 1 2; do echo x > b; done",
                                  "for x in 1; do rm b; cd .. | a; done", "for x in 1; do rm b; cd .. & done"])
def test_a_loop_that_stays_is_read_as_before(loop):
    r = shell_grammar.read("cd a; " + loop)
    assert r.understood and r.folders[1] == ("", "a") and all(where == ("", "a") for _, where in r.writes)


@pytest.mark.parametrize("line", ["vercel\necho hi", "cd web && vercel \nls", "URL=$(vercel)\necho $URL", "vc\nls",
                                  "if true; then vercel\nfi"])
def test_a_deploy_alone_on_its_line_asks_after_a_step_the_reader_stops_at(line):
    assert "publish" in tp.ask_rules("./build.sh && " + line)


@pytest.mark.parametrize("line", ["npm i -g \\\n vercel\nls", "npm i next \\\nvercel \\\nnext\nls", "npm i vercel\nls",
                                  "cat > a <<'EOF'\nvercel\nnext\nEOF", "printf 'a\nvercel\nb'", "which vercel\nls"])
def test_a_line_that_only_names_the_deploy_program_asks_nothing_more(line):
    assert not tp.ask_rules(line)
    assert tp.ask_rules("./build.sh && " + line) == {tp.UNREADABLE}
