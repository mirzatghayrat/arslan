"""A line Arslan doesn't understand still asks for what it names. A long text (a README, a commit message), an apostrophe in
a comment, or a step whose program Arslan can't place doesn't hide the rest of the line; and a text that only talks
about a command asks nothing new. Text only: nothing here is run."""
import ast
import json
import re
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.services import permissions, shell_copy, shell_text, terminal_policy as tp
from tests.server.conftest import computing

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
def test_nor_in_the_next_script(code):
    for first in ("python3 -", "node -", "ruby", "bash", "sort"):
        line = f"{first} <<'E'\n{ODD[code]}\nE\nbash <<'E'\n./build.sh && git push\nE"
        assert "git-push" in tp.ask_rules(line), line


SURVEY = r'''import os, sys, collections
# don't follow links: it's only a survey, so nothing here is changed
def fmt(size):
    """Format a size, `fmt(2048)` -> `2.0 KB`, `fmt(0)` -> `0 B`.

    Uses `KB`, `MB`, `GB` and `TB`; see `os.walk` and `os.lstat` for
    `st_size`, `st_blocks` and `st_mtime`.
    """
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"

root = sys.argv[1] if len(sys.argv) > 1 else "."
total, by_type, big = 0, collections.Counter(), []
trash = 0
for folder, dirs, files in os.walk(root):
    # skip what `git` keeps, and what's already in the trash
    dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".Trash")]
    for name in files:
        path = os.path.join(folder, name)
        try:
            size = os.lstat(path).st_size
        except OSError:
            continue
        total += size
        by_type[os.path.splitext(name)[1] or "none"] += size
        big.append((size, path))
        if "trash" in path.lower():
            trash += size
big.sort(reverse=True)
print("total", fmt(total), "in trash", fmt(trash))
for ext, size in by_type.most_common(15):
    print(f"{ext:12} {fmt(size)}")
print("could delete:")
for size, path in big[:20]:
    print(fmt(size), path)
'''
SCRIPTS = {
    'survey': SURVEY,
    'report with words': SURVEY + r'''
steps = ["push the report", "publish the page", "delete old logs", "open the folder", "empty the trash"]
push, publish, delete = 0, 1, 2
for step in steps:
    print("- " + step)
open("report.txt", "w").write("\n".join(steps))
''',
    'markdown in a string': SURVEY + r'''
text = """# Release

Run `npm test`, then

git push origin main
npm publish

and don't forget the notes.
"""
open("NOTES.md", "w").write(text)
''',
    'commands in a list': SURVEY + r'''
todo = [
    "git push origin main",
    "npm publish",
    "rm -rf ~/Library/Caches/old",
    'open "https://example.com"',
]
print("; ".join(todo))
''',
    'counts git log': SURVEY + r'''
import subprocess
log = subprocess.run(["git", "log", "--oneline"], capture_output=True, text=True).stdout
pushes = [line for line in log.splitlines() if "push" in line]
print(len(pushes), "commits talk about a push")
''',
    'suggests commands': SURVEY + r'''
print("To free space you can run:")
print("  rm -rf ~/Library/Caches/pip")
print("  brew cleanup; rm -rf /tmp/old")
print("Then `git push`.")
''',
    'cleanup function': SURVEY + r'''
def delete(path):
    """Delete nothing; `delete` only says what `rm` would do."""
    print("would remove", path)
def open_trash(): return os.path.expanduser("~/.Trash")
def publish(rows): return [r for r in rows if r]
''',
    'csv': "import csv\n# it's a quick look, that's all\n" + "# `c` isn't used, `d` is\n" * 20 + "print(len(list(csv.reader(open('a.csv')))))\n",
    'html': 'html = """<p>Don\'t open the `raw` file.</p>\n<pre>\nkubectl apply -f x.yaml\nssh host.example\n</pre>\n"""\n' + "html += '<li>`a`</li>'\n" * 30,
    'blank lines': 'import os\n' + '\n' * 20 + "# don't\nprint(os.listdir('.'))\n",
    'reads settings': SURVEY + r'''
for name in ("~/.zshrc", "~/.ssh/config", "~/.gitconfig"):
    p = os.path.expanduser(name)
    print(name, os.path.exists(p) and fmt(os.path.getsize(p)))
''',
    'writes a plan': SURVEY + r'''
plan = {"delete": [p for s, p in big if p.endswith(".log")], "keep": []}
import json
json.dump(plan, open("plan.json", "w"))
print("mail -s done; wait for `yes`")
''',
}
NODE = "// don't touch anything\nconst text = `\ngit push\nnpm publish\n`;\n" + "console.log(`${text} push`);\n" * 20


@pytest.mark.parametrize("line", [
    "python3 - <<'EOF'\n{}EOF", "cd a && python3 <<'EOF' > out.txt 2>&1\n{}EOF\ncat out.txt", "uv run python - <<'EOF'\n{}EOF",
    "cat > s.py <<'EOF'\n{}EOF\npython3 s.py", "cat > s.py <<'EOF'\n{}EOF\nruff check s.py && chmod +x s.py && ./s.py",
    "python3 - <<'EOF'\n{}EOF\n./build.sh", "python3 -c \"{}\"", "cat <<'EOF' | python3 -\n{}EOF"])
@pytest.mark.parametrize("script", [*SCRIPTS, "node"])
def test_a_script_s_own_words_ask_nothing_new(line, script):
    text = SCRIPTS.get(script, NODE)
    text = re.sub(r"[\\\"`$]", r"\\\g<0>", text) if '"{}"' in line else text
    line = (line.replace("python3", "node") if script == "node" else line).replace("{}", text)
    assert tp._ask_found(line, None, False)[1] == []            # what the second look adds
    assert "publish" in tp.ask_rules(line + "\n./build.sh && npm publish")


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
    """The sandbox's shortcut for lines it was sure of never takes one, and outside it Full access judges what its text shows."""
    line = LONG[before] + "git push"
    assert tp._unparseable(line) and permissions._unreadable(line)
    assert tp.ask_rules(line) >= {tp.UNREADABLE, "git-push"}
    assert tp.ask_rules(SHORT["a comment"] + "git push") == {tp.UNREADABLE, "git-push"}
    for command in ("pkill node", 'rm -rf "$TMPDIR/x"'):
        line = LONG[before] + command
        assert not command_gate._is_go(line, tp.ask_rules(line), None)


#: One command for each rule that never lets it run.
NEVER = ["sudo ls", "security dump-keychain", "security find-generic-password -s x -w", "cat ~/.arslan/secret_key", "rm -rf ~", "rm -rf /", "rm -rf /System",
         "rm -rf ~/.Trash/a", "dd if=/dev/zero of=/dev/disk2", "kill -9 -1", "shutdown -h now", ":(){ :|:& };:"]


@pytest.mark.parametrize("line", ["# it's\nf() { @; }; f", "cat > f.md <<'E'\nit isn't\nE\nf() { @; }; f", "bash <<'E'\n# it's\nif a; then @; fi\nE",
                                  "cat > r.sh <<'E'\n# it's\nif a; then @; fi\nE\nbash r.sh"], ids=["a comment", "a note", "a shell's text", "a script it runs"])
@pytest.mark.parametrize("command", NEVER)
def test_what_never_runs_is_refused_in_such_a_line_too(line, command):
    """As it is alone: no card, and no run in the sandbox either."""
    refused = tp.assess(command)
    assert refused.level == "forbid" and tp.assess(line.replace("@", command)) == refused


def test_a_word_of_it_in_quotes_counts_there_too():
    """Its words are read in the copy, not only its text."""
    assert tp.assess("echo `date`; kill -9 '-1'").rule == tp.assess("kill -9 '-1'").rule == "kill-all"


def test_every_rule_that_never_runs_is_tried_here():
    assert {tp.assess(command).rule for command in NEVER} == {key for key, *_ in tp._FORBID}


@pytest.mark.parametrize("line", [
    "echo 'then sudo ls'; ./build.sh `x`", "git commit -m \"don't: f() { sudo ls; }\" && ./build.sh `x`", "./build.sh `x` # it's f() { sudo ls; }",
    "cat > f.md <<'E'\nit isn't (always) f() { sudo ls; }\nE\n./build.sh", "python3 - <<'P'\n# don't\nprint('f() { sudo ls; }')\nP\n./build.sh"])
def test_a_line_that_only_talks_about_it_is_not_refused(line):
    """The first two would be, if each word that could start a command counted as one: that reading only asks."""
    assert tp.assess(line).level == "ask"


def test_a_line_arslan_understands_is_not_looked_at_again():
    """The copy keeps a text for a program it doesn't know, since that may run it. Here the reader knows what runs."""
    line = "ls # it's\npsql db <<'E'\ninsert into t values ('sudo ls');\nE"
    assert tp.assess(line).level == "run" and tp._forbid(*tp._copy(line)).rule == "sudo"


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
    ("python3 - <<'E'\n# don't `a`\nf('x')\nE\ny", "python3 - \ny"), ("python3 -c 'a `b`' x", "python3 -c '' x"), ("ruby -e 'a\n`b`'", "ruby -e 'a\n`b`'"), ("cat <<'E' | wc\nx\nE", "cat | wc\n"),
    ("cat > r <<'E'\nx\nE\n./r", "cat > r \n./r\nx"), ("cat > r <<'E'\nx\nE\ngit add r", "cat > r \ngit add r"),
    ("sh -c 'a\nb'", "sh -c 'a\nb'"), ("echo 'a\nb'", "echo ''"),
    ("sh $'a\\'b' $'c\\\\' d", "sh 'ab' 'c\\\\' d"), ("echo \"a\nb\"", 'echo ""'), ("sh -c \"a\nb\"", 'sh -c "a\nb"')])
def test_the_copy_itself(text, copy):
    assert " ".join(shell_copy.without_data(text).split()) == " ".join(copy.split())


def test_the_copy_has_no_long_blank_run_and_loses_nothing_that_never_closes():
    assert shell_copy.without_data("a   b\n" + "# c\n" * 20 + "d") == "a b\nd"
    assert shell_copy.without_data('a "b $(c (d') == 'a "b $X"\n(c (d)\n)'


@pytest.mark.parametrize("unit", ["<<A ", "cat <<A\nA\n", "cat <<A\n", "$(", '"$(', "`", "'a\n' ", "(", "a='", "\\`", "# '\n", "cat > r <<A\nA\nr\n",
                                  "A=a ", "\n<<A", "$'\\'", "git push\n", "``", "x|", "cat <<A\n$(\nA\n"])
def test_the_copy_is_quick(unit):
    line = (unit * 8000)[:tp.MAX_COMMAND_CHARS]
    with computing() as took:
        shell_copy.without_data(line)
    assert took.seconds < 1.5


@pytest.mark.parametrize("unit", ["\\`", "\\` ", "\\`\"'\" ", "\n<<A", "\n<a", "<<A ", "' ' ", "\" \" ", "a "])
def test_no_text_makes_the_whole_reading_slow(unit):
    """Behind a long message, where nothing but the second look reads them: well under a second each."""
    line = (LONG["a message in single quotes"] + unit * 8000)[:tp.MAX_COMMAND_CHARS]
    with computing() as took:
        tp.ask_rules(line)
    assert took.seconds < 2


@pytest.mark.parametrize("command, rule", [("git push", "git-push"), ("npm publish", "publish"), ("rm -rf ~/x", "delete-outside")])
def test_where_the_copy_is_past_a_limit_too_each_command_in_it_is_read(command, rule):
    line = "./tool '" + "`a` " * 20 + f"'\n./build.sh && {command}"      # no program known to take that text as data
    assert shell_text.too_complex(shell_copy.without_data(line))
    assert tp.ask_rules(line) == {rule, tp.UNREADABLE}


@pytest.mark.parametrize("shell", ["bash", "/bin/sh", "source", "."])
def test_a_shell_s_text_is_read_whatever_its_file_is_called(shell):
    line = f"cat > s.py <<'E'\n# don't\n./build.sh && git push\nE\n{shell} s.py"
    assert "git-push" in tp.ask_rules(line)
    assert "git-push" not in tp.ask_rules(line.replace(f"{shell} s.py", "python3 s.py"))


@pytest.mark.parametrize("text", ["foo 'a; git push\nb'", "it's\nfoo 'a; git push'"], ids=["all of it closes", "one line is open"])
def test_only_a_line_with_an_open_quote_loses_its_quotes(text):
    line = f"python3 - <<'P'\n# don't\nP\n./tool <<'E'\n{text}\nE\n./build.sh"
    assert tp.ask_rules(line) == {tp.UNREADABLE}


def test_the_copy_only_ever_adds_a_reason_to_refuse_or_to_ask():
    """Two places look at it, each once more: for what never runs, and for a named rule. Only the one that asks reads
    `every_start` of it, which takes words for commands."""
    root = Path(__file__).parents[2]
    files = [f for top in ("server", "arslan", "scripts") for f in (root / top).rglob("*.py") if "shell_copy" in f.read_text(encoding="utf-8")]
    assert files == [root / "server/services/terminal_policy.py"]
    tree = ast.parse(files[0].read_text(encoding="utf-8"))
    uses = lambda node, name: sum(isinstance(n, ast.Name) and n.id == name for n in ast.walk(node))  # noqa: E731
    copies, refuses, asks = (next(n for n in tree.body if getattr(n, "name", "") == name) for name in ("_copy", "_assessed", "_ask_found"))
    assert uses(tree, "shell_copy") == 2 and uses(copies, "shell_copy") == uses(asks, "shell_copy") == 1
    assert uses(tree, "_copy") == 2 and uses(refuses, "_copy") == uses(asks, "_copy") == 1
    assert not [a for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names if n.module.endswith("shell_copy") or a.asname]
