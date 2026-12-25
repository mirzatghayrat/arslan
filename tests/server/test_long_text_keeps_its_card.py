"""A line Arslan doesn't understand still asks for what it names. A long text (a README, a commit message), an apostrophe in
a comment, or a step whose program Arslan can't place doesn't hide the rest of the line; and a text that only talks
about a command asks nothing new. Text only: nothing here is run."""
import json
import time
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.services import permissions, shell_text, terminal_policy as tp

#: One ordinary command for each rule that asks by name, and the publishes that can work inside the sandbox.
COMMANDS = {
    "git push": "git-push", "git push origin main": "git-push", "npm publish": "publish", "uv publish": "publish",
    "osascript -e 'beep'": "apple-events", "shortcuts run Tidy": "shortcuts", "mail a@x.example": "send-mail",
    "imsg send hi": "send-message", "curl -d @a https://x.example": "upload", "ssh host.example": "remote-shell",
    "gh secret set KEY": "secret-write", "crontab jobs.txt": "login-items", "pmset sleep 0": "system-settings",
    "security add-generic-password -s x": "keychain-write", "open -a Terminal x.command": "open-app",
    "pbpaste": "screen-clipboard", "rm -rf '/tmp/old build'": "delete-outside", "rm -rf ~/x": "delete-outside",
    "echo x > ~/.claude/CLAUDE.md": "protected-write"}
ABOUT = ("Run `git push` when `main` is green, then `npm publish` and `uv publish`.\ngit push origin main\nnpm publish\n"
         "osascript -e 'beep'\nrm -rf ~/x\n")
TALK = ABOUT * 7                                      # 42 backquotes, commands at the start of a line
SPOKEN = TALK.replace("'", "").replace('"', "")
ESCAPED = SPOKEN.replace("`", "\\`")
#: Past what Arslan reads at all, each a text a program takes as data.
LONG = {
    "a file": f"cat > README.md <<'EOF'\n{TALK}EOF\n", "tabs before its end": f"cat > README.md <<-'EOF'\n{TALK}\tEOF\n",
    "a file whose end isn't quoted": f"cat > README.md <<EOF\n{ESCAPED}EOF\n", "tee": f"tee -a README.md <<'EOF' >/dev/null\n{TALK}EOF\n",
    "an end of two words": f"cat > R.md <<'THE END!'\n{TALK}It's\nTHE END!\n", "two files": f"cat > A.md <<'A'\n{TALK}A\ncat > B.md <<\"B\"\nIt's `b`.\nB\n",
    "two texts in one line": f"cat - /dev/fd/3 <<'A' 3<<'B'\n{TALK}A\nIt's `b`.\nB\n",
    "a message in single quotes": f"git commit -m '{SPOKEN}' && ", "in double quotes": f'git commit -m "{ESCAPED}" && ',
    "from a here-document": f"git commit -m \"$(cat <<'EOF'\n{TALK}EOF\n)\" && ",
    "whose end isn't quoted": f'git commit -m "$(cat <<EOF\n{ESCAPED}EOF\n)" && ', "read from it": f"git commit -F - <<'EOF'\n{TALK}EOF\n",
    "a file read, added and committed": f"cat > README.md <<'EOF'\n{TALK}EOF\ngit add README.md && git commit -m \"Add it\" && ",
    "blank lines": "cat > a.txt <<'EOF'\na" + "\n" * 20 + "EOF\n"}
#: Not long: what a release script or a note holds.
SHORT = {
    "a comment": "# don't forget the tag\n./build.sh && ", "one behind a command": "npm ci  # don't skip it\n./build.sh && ",
    "a note": "cat > N.md <<'EOF'\n- Don't crash\nEOF\n./build.sh && ", "node": "# don't\nnode build.js && ",
    "a note whose end isn't quoted": "cat > N.md <<EOF\n- Don't crash\nEOF\n./build.sh && ",
    "a script": "python3 - <<'EOF'\n# don't count links\nprint(1)\nEOF\n./build.sh && ",
    "a script in a file": "cat > a.py <<'EOF'\n# it's a survey\nprint(1)\nEOF\npython3 a.py && ./build.sh && ",
    "a shell script": "bash <<'EOF'\n# don't stop\necho hi\nEOF\n./build.sh && ",
    "a message": "git commit -m $'Don\\'t crash' && ",
    "six values": """VERSION=$(node -p "require('./package.json').version")
LAST=$(git describe --match "v*")
NOTES=$(git log "$LAST..HEAD" --pretty="- %s")
DATE=$(date "+%F")
SIZE=$(du -h "a.zip" | cut -f1)
HASH=$(shasum "a.zip" | cut -d" " -f1)
"""}
CODE = {
    "bash": f"bash <<'EOF'\n{TALK.replace(ABOUT, '# `a` `b` `c`' + chr(10))}{{}}\nEOF",
    "a script then run": f"cat > r.sh <<'EOF'\n{'# `a` `b` `c`' + chr(10)}{'# `a` `b` `c`' + chr(10) * 1}{{}}\nEOF\n./build.sh; bash r.sh",
    "ssh": f"ssh host 'bash -s' <<'EOF'\n{('# `a` `b` `c`' + chr(10)) * 7}{{}}\nEOF"}


@pytest.fixture(autouse=True)
def _far_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("before", [*LONG, *SHORT])
def test_what_comes_after_it_asks_under_its_own_rule(before, command):
    text = {**LONG, **SHORT}[before]
    for between in ("", "./build.sh && ", "cd src\n", "npm test;", "true | "):
        line = text + between + command
        verdict = tp.assess(line)
        assert verdict.level == "ask" and COMMANDS[command] in tp.ask_rules(line), (between, verdict)
        assert verdict.rule != tp.UNREADABLE and verdict.reason == tp.describe(verdict.rule)


@pytest.mark.parametrize("before", [*LONG, *SHORT])
def test_a_text_that_only_talks_about_it_asks_nothing_new(before):
    """The same texts with a harmless end: unread as before, so they run in the sandbox with no card."""
    text = {**LONG, **SHORT}[before]
    for after in ("ls", "git status", "./build.sh", "npm test"):
        assert tp.ask_rules(text + after) == {tp.UNREADABLE}, after
    if before in LONG:
        assert tp.ask_rules(f"npm test && {text}ls") == tp.ask_rules(f"npm test; {text}ls") == {tp.UNREADABLE}


@pytest.mark.parametrize("before", ["a file", "in double quotes", "blank lines"])
def test_what_comes_before_or_around_it_asks_too(before):
    text = LONG[before].removesuffix(" && ")
    for line in (f"git push; {text}", f"if true; then git push; fi\n{text}", f"X=$(git push)\n{text}", f"{text}\n(cd a && git push)",
                 f'{text}\necho "$(git push)"', f"{text}\necho `git push`", f"{text}\nsh -c 'git push'"):
        assert "git-push" in tp.ask_rules(line), line[:60]


def test_what_a_text_substitutes_runs():
    assert "git-push" in tp.ask_rules(f"cat > R.md <<EOF\n{ESCAPED}$(git push)\nEOF")
    assert "git-push" in tp.ask_rules(f'git commit -m "{ESCAPED}`git push`"')
    assert "git-push" not in tp.ask_rules(f"cat > R.md <<'EOF'\n{TALK}$(git push)\nEOF")


def test_an_end_word_the_copy_does_not_know():
    """`E"O"F` ends at a line `EOF`: the reader's own words of the whole text find what follows."""
    assert "git-push" in tp.ask_rules(f"cat > R.md <<E\"O\"F\n{SPOKEN}It's\nEOF\ngit push")


@pytest.mark.parametrize("before", ["a file", "from a here-document", "whose end isn't quoted", "in double quotes"])
def test_what_only_its_words_or_its_folder_show(before, tmp_path):
    """An option before the verb, a line break in a path, a change of folder: read as in a short line."""
    text = LONG[before]
    assert "publish" in tp.ask_rules(text + "firebase --project prod deploy --only hosting")
    assert "delete-outside" in tp.ask_rules(text + "cd .. && rm -rf x", cwd=tmp_path)
    assert "delete-outside" not in tp.ask_rules(text + "cd sub && rm -rf x", cwd=tmp_path)


@pytest.mark.parametrize("how", CODE)
def test_a_text_that_is_run_stays_in_what_is_read(how):
    for command, rule in COMMANDS.items():
        assert rule in tp.ask_rules(CODE[how].format(command)), command


ODD = {"an apostrophe": "# don't stop", "a plural": "# the users' list", "a bracket": "f((", "a backquote": "# a ` here",
        "a quote": "# 5\" disk", "a text of several lines": "x = '''a", "all": "# don't ( [ { ` \" '"}
HOLDS = {
    "a here-document": "{p} - <<'E' > out.txt\n{t}\nE\n", "whose end isn't quoted": "{p} - <<E\n{b}\nE\n",
    "with tabs": "{p} - <<-'E'\n{t}\n\tE\n", "in a substitution": "X=$({p} - <<'E'\n{t}\nE\n)\n",
    "a here-string": "{p} <<<'{s}' && ", "in double quotes": '{p} <<<"{d}" && ',
    "an option": "{p} -c '{s}' && ", "an option in double quotes": '{p} -c "{d}" && ',
    "a file": "cat > a.x <<'E'\n{t}\nE\n{p} a.x && ", "a file run by its name": "tee a.x <<'E'\n{t}\nE\nchmod +x a.x && ./a.x && ",
    "a pipe": "cat <<'E' | {p}\n{t}\nE\n", "a pipe from echo": "echo '{s}' | {p} && ",
}


@pytest.mark.parametrize("code", ODD)
@pytest.mark.parametrize("holds", HOLDS)
def test_a_text_one_program_runs_hides_nothing_beside_it(holds, code):
    t = ODD[code] + "\n1"
    b = t.replace("`", "\\`")
    for p in ("python3", "node", "bash", "ruby"):
        held = HOLDS[holds].format(p=p, t=t, b=b, s=t.replace("'", "'\\''"), d=b.replace('"', '\\"'))
        for line in (f"{held}git push", f"{held}./build.sh && git push", f"./build.sh && git push\n{held}ls"):
            assert "git-push" in tp.ask_rules(line), line


TEXT = "<<'E'\n{t}\nE\n"
BESIDE = [head + " " + TEXT for head in (
    "sort", "awk '{{print $1}}'", "sed 's/a/b/'", "column -t", "patch -p1", "kubectl apply -f -", "docker build -", "psql db", "xargs", '"$TOOL"',
    "./tool", "command cat > a", "env cat > a", "while read -r l; do echo x; done", "for i in 1; do cat; done > a",
    "{{ cat; }} > a", "(cat) > a", "if true; then cat; fi > a", "f", "cat | sort", "cat |& tee a")] + [
    f"cat > f.md {TEXT}{then}\n" for then in (
        "npx prettier --check f.md", "pandoc f.md", "test -s f.md", "[ -s f.md ]", "[[ -f f.md ]]", "sed -i '' 's/a/b/' f.md", "for x in f.md; do ls; done",
        "X=f.md", "cat > b <<'B'\nSee f.md\nB", ". ./f.md", "source f.md")] + [
    f"bash <(cat {TEXT})\n", f"python3 <(cat {TEXT})\n", f"ruby {TEXT}python3 - {TEXT}", f"sort {TEXT}bash {TEXT}",
    f"exec 3{TEXT}", f"cat <<'A' 3{TEXT}".replace("{t}", "it isn't\nA\n{t}")]


@pytest.mark.parametrize("code", ODD)
@pytest.mark.parametrize("beside", BESIDE)
def test_nor_does_a_text_any_other_program_reads(beside, code):
    line = beside.format(t=ODD[code].replace("x = '''a", "x = 'a"))
    for text in ("", "./build.sh && "):
        assert "git-push" in tp.ask_rules(line + text + "git push"), line


@pytest.mark.parametrize("line", ["bash <<'E'\n{}\nE", "sh -s <<E\n{}\nE", "cat <<'E' | bash\n{}\nE", "X=$(bash <<'E'\n{}\nE\n)", "source <(cat <<'E'\n{}\nE\n)",
                                  "cat > f <<'E'\n{}\nE\nbash f", "cat > f <<'E'\n{}\nE\n. ./f", "f() {{\n{}\n}}\nf", "{}"])
@pytest.mark.parametrize("before", ["# don't", "npm ci # don't", '# say "x', "cat > n.md <<'N'\nIt isn't.\nN", "echo $'don\\'t'"])
@pytest.mark.parametrize("long", ["", "# `a` b\n" * 20])
def test_nor_in_a_shell_s_own_text(line, before, long):
    assert "git-push" in tp.ask_rules(line.format(f"{long}{before}\n./build.sh && git push")), line


@pytest.mark.parametrize("code", ODD)
def test_nor_in_the_same_script_or_the_next(code):
    push = "import os\nos.system('git push')"
    for line in (f"python3 - <<'E'\n{ODD[code]}\n{push}\n{ODD[code]}\nE",
                 f"node - <<'E'\n{ODD[code]}\nE\npython3 - <<'E'\n{push}\nE",
                 f"bash <<'E'\n{ODD[code]}\nE\npython3 - <<'E'\n{push}\nE",
                 f"cat > a <<'E'\n{ODD[code]}\nE\ncat > b <<'E'\n{push}\nE\nnode a; python3 b"):
        assert "git-push" in tp.ask_rules(line), line


SURVEY = """import os
# don't follow links: it's only a survey
def fmt(n):
    'Format `n`: `fmt(2048)` is `2.0 KB`; `KB`, `MB` and `GB`, see `os.walk`, `os.lstat`, `st_size`, `st_blocks`.'
    return f"{n / 1024:.1f} KB"
push, publish, delete = 0, 1, 2      # what `rm` or `delete` would do, `open` and `kill` too
for step in ("push the report", "delete old logs", "open the folder", "empty the trash", "git push", "rm -rf ~/x"):
    print("- " + step)      # `a` `b` `c` `d` `e` `f`
"""


@pytest.mark.parametrize("line", ["python3 - <<'EOF'\n{}EOF", "cd a && python3 <<'EOF' > out.txt 2>&1\n{}EOF\ncat out.txt",
                                  "cat > s.py <<'EOF'\n{}EOF\npython3 s.py", "python3 - <<'EOF'\n{}EOF\n./build.sh"])
def test_a_long_script_that_uses_the_same_words_asks_nothing_new(line):
    assert SURVEY.count("`") > 32
    assert tp.ask_rules(line.format(SURVEY)) == {tp.UNREADABLE}
    assert tp.ask_rules(line.format(SURVEY) + "\n./build.sh && npm publish") == {tp.UNREADABLE, "publish"}


def test_a_line_whose_quoting_never_closes_asks_for_what_comes_first():
    assert "git-push" in tp.ask_rules('git push\necho "it')
    assert tp.ask_rules("ls\necho it's") == {tp.UNREADABLE}


def test_one_long_text_with_nothing_beside_it():
    assert tp.ask_rules(f"gh pr create --body '{'word ' * 900}'") == {tp.UNREADABLE, "publish"}
    assert tp.ask_rules(f"git commit -m '{'word ' * 900}'") == {tp.UNREADABLE}
    assert "publish" in tp.ask_rules(f"fly -a app deploy --label '{'word ' * 900}'")
    assert "git-push" in tp.ask_rules(f"git push origin main -o ci.message='{'word ' * 900}'")


def test_every_rule_that_asks_by_name_is_tried_here():
    assert {key for key, _, _ in tp._ASK} - {"force-kill"} <= set(COMMANDS.values())


@pytest.mark.parametrize("before", LONG)
def test_it_still_counts_as_a_line_that_was_not_read(before):
    """The sandbox's shortcut for lines it was sure of never takes one, and outside it Full access still asks."""
    line = LONG[before] + "git push"
    assert tp._unparseable(line) and permissions._unreadable(line)
    assert tp.ask_rules(line) >= {tp.UNREADABLE, "git-push"}
    assert tp.ask_rules(SHORT["a comment"] + "git push") == {tp.UNREADABLE, "git-push"}
    for command in ("pkill node", 'rm -rf "$TMPDIR/x"'):
        line = LONG[before] + command
        assert not command_gate._is_go(line, tp.ask_rules(line), None)


@pytest.mark.parametrize("before", [*LONG, *SHORT])
def test_force_quitting_alone_brings_no_card(before):
    line = {**LONG, **SHORT}[before] + "pkill node"
    assert tp.ask_rules(line) == {tp.UNREADABLE}
    assert tp.ask_rules(line + "; git push") >= {"force-kill", "git-push"}


def test_ordinary_lines_ask_as_before():
    """The 442 recorded lines: what the second look adds to them is nothing."""
    here = Path(__file__).parent / "fixtures"
    lines = {row.partition(" | ")[2].strip().replace("\\n", "\n")
             for row in (here / "commands52_0166.txt").read_text().splitlines() if not row.startswith("#")}
    lines |= {row[0] for row in json.loads((here / "full_access_everyday_1272.json").read_text())}
    assert len(lines) > 400 and not [line for line in lines if tp._ask_found(line, None, False)[1]]


@pytest.mark.parametrize("text,copy", [
    ("cat > R <<'E'\nit's `x`\nE\nls", "cat > R \nls"), ("echo 'a b' \"c d\"", "echo 'a b' \"c d\""),
    ("a \"$(b \"$(c 'd e')\")\" f", "a \"$X\" f\n(c 'd e'\n)\n(b \"$X\"\n)"), ("a # it's\nb", "a \nb"), ("a#b $# ${x#y}", "a#b $# ${x#y}"),
    ("rm '/a b' \"/c d\"", "rm '/a b' \"/c d\""), ("cat <<<EOF\nEOF", "cat <<<EOF\nEOF"), ("cat <<E\nno end", "cat <<E\nno end"),
    ("bash <<'E'\nx # it's\nE\ny", "bash \ny\nx"), ("cat <<'E' | sh\nx\nE", "cat | sh\nx"),
    ("python3 - <<'E'\n# don't `a`\nf('x')\nE\ny", "python3 - \ny\npython3 - <<'E'\n# dont a\nf('x')\nE"),
    ("python3 -c 'a `b`' x", "python3 -c 'a b' x"), ("ruby -e 'a\n`b`'", "ruby -e 'a\n`b`'"), ("cat <<'E' | wc\nx\nE", "cat | wc\n"),
    ("cat > r <<'E'\nx\nE\n./r", "cat > r \n./r\nx"), ("cat > r <<'E'\nx\nE\ngit add r", "cat > r \ngit add r"),
    ("sh -c 'a\nb'", "sh -c 'a\nb'"), ("echo 'a\nb'", "echo ''"),
    ("sh $'a\\'b' $'c\\\\' d", "sh 'ab' 'c\\\\' d"), ("echo \"a\nb\"", 'echo ""'), ("sh -c \"a\nb\"", 'sh -c "a\nb"')])
def test_the_copy_itself(text, copy):
    assert " ".join(shell_text.without_data(text).split()) == " ".join(copy.split())


def test_the_copy_has_no_long_blank_run_and_loses_nothing_that_never_closes():
    assert shell_text.without_data("a   b\n" + "# c\n" * 20 + "d") == "a b\nd"
    assert shell_text.without_data('a "b $(c (d') == 'a "b $X"\n(c (d)\n)'


@pytest.mark.parametrize("unit", ["<<A ", "cat <<A\nA\n", "cat <<A\n", "$(", '"$(', "`", "'a\n' ", "(", "a='", "\\`", "# '\n", "cat > r <<A\nA\nr\n",
                                  "A=a ", "\n<<A", "$'\\'", "git push\n", "``", "x|", "cat <<A\n$(\nA\n"])
def test_the_copy_is_quick(unit):
    line = (unit * 8000)[:tp.MAX_COMMAND_CHARS]
    started = time.perf_counter()
    shell_text.without_data(line)
    assert time.perf_counter() - started < 1.5


@pytest.mark.parametrize("unit", ["\\`", "\\` ", "\\`\"'\" ", "\n<<A", "\n<a", "<<A ", "' ' ", "\" \" ", "a "])
def test_no_text_makes_the_whole_reading_slow(unit):
    """Behind a long message, where nothing but the second look reads them: well under a second each."""
    line = (LONG["a message in single quotes"] + unit * 8000)[:tp.MAX_COMMAND_CHARS]
    started = time.perf_counter()
    tp.ask_rules(line)
    assert time.perf_counter() - started < 2
