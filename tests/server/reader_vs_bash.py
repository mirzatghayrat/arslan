"""The reader (server/services/shell_grammar.py) against the shell that really runs: /bin/bash 3.2 on macOS, `-p -c`.

Every text the reader understands is also run by real bash, in a scratch folder of its own. PATH holds nothing, and each
program name the texts use is a shell function that only records its words and its folder, so nothing real can run. Then:

  Arslan reads less than bash runs: the run fails (exit 1)
    fewer commands   bash ran a command that no entry of `commands` explains
    other words      it ran with other words than its entry: exactly the same ones when `fixed`, else at least the
                     written-out parts in their order, with anything where the shell expands something
    other folder     it ran in a folder that its entry's `folders` doesn't list (an empty tuple means unknown: fine)
    fewer files      a file appeared that `writes` doesn't list
  Arslan reads more than bash runs, or doesn't understand the text: counted only
    refused          the reader doesn't understand the text; `fine for bash` says how many of a sample bash accepts
    syntax           bash calls it a syntax error, so less runs than the reader lists
    lost             understood but not compared, as bash's records couldn't be told apart; a few in a thousand at most

Run:  scripts/dev/probe.sh tests/server/reader_vs_bash.py SCRATCH MODE SEED SECONDS [--texts N] [--lang LANG] [--reader FILE]
      (scripts/dev/reader_vs_bash_long.sh is the long run by hand; test_reader_vs_bash.py the short one in CI)
  SCRATCH   an existing folder; everything is written under it, and nothing is ever deleted
  MODE      random (anything after anything, and valid text changed in a few places), short (every string of up to three
            special pieces in 24 places, then longer ones by chance), letters (every two-byte character in 20 places,
            then others by chance), words (one command with random words in a folder full of odd file names: what
            `fixed` promises), shapes (loops, groups, pipes and the rest around numbered commands, writes and changes of
            folder: what `folders` promises), seeds (SEEDS alone). Every mode runs SEEDS first.
  --texts   stop after so many texts too: with the same seed always the same ones
  --lang    LANG for bash: en_US.UTF-8 by default, `none` for unset
  --reader  another copy of the reader, for a control: one that reads less must fail
  --start   how many texts of the seed's order to pass over first: MODE short goes on where a run stopped
  --skip    a regular expression: texts it finds are left out (a form read otherwise for now)"""
import argparse
import collections
import importlib.util
import itertools
import os
import posixpath
import random
import re
import shlex
import subprocess
import sys
import tempfile
import time

PROGRAMS = "a b c echo cat mark printf env nice nohup command test bash sh cd pushd popd sed".split()
PLACES = ("w/s/t", "w/t", "h/s")          # in a text's own folder: w is the work folder, h is home
ODD_NAMES = ["p", "p;w MADE", "[", "a", "b", "~", "~+", "x=~", "p q", "-n", "-e", "*", "?", "[a]", "a=b", "x", "1p", "$d", "a\\b", ".h", "\u00e9", "\u4e2dp", "'", '"', "=", "a:b", "!", "#p"]
DRIVER = "".join(f"{n}() {{ rec {n} \"$@\"; }}\n" for n in (*PROGRAMS, "git", "python3") if n not in ("bash", "sh", "cd", "pushd", "popd", "test")) + r"""
rec() { builtin printf '%s\0' "C$(($# + 1))" "$PWD" "${@//$'\n'/<LINE>}" >&9; }
no() { rec no "$@"; return 1; }
test() { rec test "$@"; builtin test "$@"; }
move() {                                   # a move out of the text's own folder fails, as one into a closed folder does
  local from="$PWD" old="$OLDPWD"
  builtin "$@" || return
  case "$PWD/" in "${HOME%/h}"/*) ;; *) builtin cd "$from"; OLDPWD="$old"; return 1 ;; esac
}
cd() { rec cd "$@"; move cd "$@"; }
pushd() { rec pushd "$@"; move pushd "$@"; }
popd() { rec popd "$@"; move popd "$@"; }
bash() { rec bash "$@"; case "$1" in -c|-lc) ( eval "$2" ) ;; esac; }
sh() { rec sh "$@"; case "$1" in -c|-lc) ( eval "$2" ) ;; esac; }
n=0
while IFS= read -r -d '' d && IFS= read -r -d '' t; do
  builtin printf 'T%s\0' "$n" >&9
  HOME="$d/h"
  builtin cd "$d/w" || exit 3
  OLDPWD=$HOME                           # else `cd -` leads into the folder of the text before
  err=$( { ulimit -t 2; set $GLOBS; eval "$t"; } 2>&1 >/dev/null </dev/null )
  case "$err" in *"unexpected EOF"*|*"no closing"*) builtin printf 'O\0' >&9 ;; *"syntax error"*|*"unexpected end of file"*) builtin printf 'S\0' >&9 ;; esac
  n=$((n+1))
done
builtin printf 'Z\0' >&9
"""
LINE = "\x1e"                               # a newline in a word: bash 3.2 writes at each one, and pipes and `&` would mix the pieces
DRIVER = DRIVER.replace("<LINE>", LINE)


class Shell:
    """Real bash over a batch of texts, each in a folder of its own. The folders are used again for the next batch: what
    appeared in one is moved to `files` first, as nothing here is ever deleted."""

    def __init__(self, scratch, lang="en_US.UTF-8", globs=False):
        self.base, self.lang, self.globs = tempfile.mkdtemp(dir=scratch), lang, globs
        self.clean, self.made, self.moved = [], 0, 0
        self.top = self.base + "/1/2/3"          # `move` keeps every text in its own folder; this is a second line
        os.makedirs(self.top)
        os.mkdir(self.base + "/nothing")
        os.mkdir(self.base + "/files")

    def folder(self):
        if self.clean:
            return self.clean.pop()
        self.made += 1
        folder = f"{self.top}/{self.made}"
        for place in PLACES:
            os.makedirs(f"{folder}/{place}")
        for name in ODD_NAMES if self.globs else ():
            open(f"{folder}/w/{name}", "w").close()
        return folder

    def run(self, texts):
        """For each text by its number: the commands bash ran as (folder, words), "S" for a syntax error or "O" where
        something never closes, the files that appeared, and its folder."""
        folders = [self.folder() for _ in texts]
        env = {"PATH": self.base + "/nothing", "HOME": self.base, "x": "1", "GLOBS": "+f" if self.globs else "-f"}
        if self.lang != "none":
            env["LANG"] = self.lang
        with tempfile.TemporaryFile() as out:
            subprocess.run(["/bin/bash", "-p", "-c", f"exec 9>&{out.fileno()}\n" + DRIVER],
                           input="".join(f"{d}\0{t}\0" for d, t in zip(folders, texts)).encode(), cwd=self.top, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, pass_fds=(out.fileno(),), timeout=600)
            out.seek(0)
            data = out.read().decode("utf-8", "surrogateescape").split("\0")[:-1]
        got, i, n, whole = {}, 0, None, False
        while i < len(data):
            w = data[i]
            if w[:1] == "T" and w[1:].isdigit():
                n = int(w[1:])
                got[n] = [[], ""]
            elif w[:1] == "C" and w[1:].isdigit() and n is not None:
                k = int(w[1:])
                got[n][0].append((data[i + 1], tuple(w.replace(LINE, "\n") for w in data[i + 2:i + 1 + k])))
                i += k
            elif w in ("S", "O") and n is not None:
                got[n][1] = w
            elif w == "Z":
                whole = i == len(data) - 1
            else:
                break                          # a record cut in two (over 1,024 bytes): what follows can't be told, `lost`
            i += 1
        if not whole and got:
            got.pop(max(got))
        own = set(ODD_NAMES) if self.globs else set()
        for n, folder in enumerate(folders):
            files = {os.path.join(at, name) for at, _, names in os.walk(folder) for name in names
                     if not (at == folder + "/w" and name in own)}
            for path in files:
                self.moved += 1
                os.rename(path, f"{self.base}/files/{self.moved}")
            self.clean.append(folder)
            if n in got:
                got[n] += [files, folder]
        return got


# An entry keeps an expansion as it was written but drops the quotes, so in `$$(` or `$${x}` it can't be told which `$` was
# quoted: from there on anything goes. After a name bash 3.2 takes a non-ASCII letter into it too (`"$x\u00ea"`), and it
# splits a quoted word that holds `$@` after each backslash and blank (`"a\ b$@"` is two words).
EXPANSION = re.compile(r"\$\(|\$(?=\$)|\$\{[^}]*\}|\$(?:[A-Za-z_][A-Za-z0-9_]*(?:[^\x00-\x7f]+[A-Za-z0-9_]*)*|[0-9#?!@*-]|$)")
SPLITS = re.compile(EXPANSION.pattern + r"|\\[ \t\n]")


def could_be(words, entry, home):
    """Whether bash's words can come from an entry the shell still expands."""
    def plain(s):
        return re.escape(s).replace(re.escape("~"), "(?:~|" + re.escape(home) + ")")
    whole = ""
    for n, w in enumerate(entry):
        out, i, expansion = "", 0, SPLITS if "$@" in w else EXPANSION
        while m := expansion.search(w, i):
            out += plain(w[i:m.start()]) + r"[\s\S]*"
            i = len(w) if m.group() in ("$(", "$") else m.end()         # the end of a $( … ) isn't marked in the entry
        out += plain(w[i:])
        sep = "\0" if n else ""
        whole += f"(?:{sep}{out})?" if out and not out.replace(r"[\s\S]*", "") else sep + out
    return re.fullmatch(whole, "\0".join(words)) is not None


def placed(folder, top):
    """A folder as the reader writes it, as a path in the scratch folder."""
    if folder == "~" or folder.startswith("~/"):
        return posixpath.normpath(f"{top}/h/{folder[2:]}")
    return posixpath.normpath(posixpath.join(f"{top}/w", folder))


def differences(reading, ran, files, top, globs=False):
    """Only where Arslan reads less than bash runs. With `globs` a pattern becomes file names, so only a `fixed` entry says its words."""
    fixed = getattr(reading, "fixed", (False,) * len(reading.commands))         # a reader without `fixed`, as a control
    entries = list(zip(reading.commands, fixed, reading.folders))
    home, out = top + "/h", []
    for folder, words in ran:
        named = [e for e in entries if e[0][:1] == words[:1]]
        same = [e for e in named if (words == e[0] if e[1] else globs or could_be(words, e[0], home))]
        if not named:
            out.append(("fewer commands", words))
        elif not same:
            out.append(("other words", words))
        elif not any(f == () or posixpath.normpath(folder) in {placed(x, top) for x in f} for _, _, f in same):
            out.append(("other folder", (words, posixpath.relpath(folder, top), sorted({f for e in same for f in e[2]}))))
    for path in files:
        listed = False
        for target, folders in reading.writes:
            if target.startswith("~"):           # `~:x` too: bash 3.2 ends the ~ at a : or a =~, and writes beside home
                listed |= path == posixpath.normpath(home + target[1:])
            tail = re.sub(r"^(?:\.\./)+", "", posixpath.normpath(target))                    # as seen from any folder
            listed |= path.endswith("/" + tail) if not folders else path in {posixpath.normpath(posixpath.join(placed(f, top), target)) for f in folders}
        if not listed:
            out.append(("fewer files", (posixpath.relpath(path, top), reading.writes)))
    return out


# ── the texts ────────────────────────────────────────────────────────────────

#: One line for each form whose reading was corrected; every mode starts with them.
SEEDS = ["echo $\u00ea a; mark 1", "echo a$\u00e9b; mark 1", 'echo "$$(mark 1)"', 'echo "$${x:-$(mark 1)}"', 'echo "$$[$(mark 1)]"', "echo $(echo $$'\\'a'); mark 1 #')",
         "cd s; echo ~+", "cd ~; cd ~-; mark 1", "bash -c x=~+/' b'", "cd ~ && echo a > ~+/x", "cd s && echo a > ~-/x", "echo <&-'' a", 'echo 2>&-"" a', "echo a >&'$(mark 1)x'", 'echo a >&"\\$(mark 1)x"', "x=y; echo a >&'$x'",
         "for i in 1 2; do mark 1; cd s; done", "while mark 1; do cd s || break; done", "for i in 1 2; do bash -c 'echo a > f'; cd ~; done",
         'echo "$(mark "{a,b}")"', 'echo "$(mark "{1..3}")"', 'echo "$(mark "{a" c ",b}")"', 'echo "$(mark "{x..$(a b,c)}")"', "echo \"$(mark '\"{a,b}\"')\"", 'export x="$(mark "{a,b}")"']

QUOTES = ["'", "'", '"', '"', "\\", "\\\\", "\\'", '\\"', "$'", '$"', "`", "\\`", "''", '""', "\\\n"]
DOLLARS = ["$", "$$", "$x", "${x}", "$(", "$((", "$[", "${", "$1", "$#", "$!", "$-", "$?", "$*", "$@", "$_", "$0", "\\$", "$\\", "${x", "${#x}", "${x:-", "${x#", "${!x}", "$$$", "$#$", "$!$", "$?$", "$-$", "$x$", "$\u00e9", "$\u00ea"]
CLOSE = [")", "}", "]", "))", ")", "}"]
SEPS = [";", " ; ", "\n", "&", "&&", "||", "|", ";;", "!", "(", ")", "{ ", " }", "\n\n"]
BLANKS = [" ", " ", " ", "\t", "  "]
HASH = ["#", " #", "a#", "\\ #", "\\#", " # ", "\n#", ";#", "(#", "\t#", '"#', "'#", "$#", "&#", "|#", ">#", "=#", "{#", "$(#"]
REDIR = ["<<E", "<<'E'", '<<"E"', "<<\\E", "<<-E", "<< E", "<<- E", "<<<", "<<<a", "<<<'", '<<<"', ">x", " >&2", " 2>&1", "<&-", "<&-''", '>&-""', ">", "<", "<>x", "&>x", ">|x", ">>x", ">~/x", "> s/x", ">&x", "2>x", "<<E'F'", "<<''", "<<$E", "<<E\\",
         "<< 'E '", "<<E;", "3<<E", "<<E<<F", '<<"E\nF"']
ENDS = ["E", "\nE\n", "\nE", "\n\tE\n", "\nE \n", "\n E\n", "\nF\n", "\n\n", "\n'E'\n", "\nE)\n", "E\\\n", "\nE\\\n", "\n\\\nE\n"]
FOLDERS = ["cd s", "cd t", "cd s/t", "cd ~", "cd", "cd ~/s", "cd -", "cd gone", 'cd "$x"', "cd 's'", "cd ./s", "cd s/../t", "pushd s", "popd", "cd ~+", "cd s t", "cd -- s", "no", "no a"]
MOVES = ["cd s", "cd s", "cd t", "cd ..", "cd ..", "cd ~", "cd ~", "cd", "cd s/..", "cd ../w", "cd s/t", "cd ~/s", "cd gone", "cd .", "cd -", "cd s t", 'cd "$x"', "cd $i", "pushd s", "pushd ..", "popd", "cd s 2>/dev/null", "cd -- s"]
WORDS = ["a", "b", "echo", "echo a", "x=", "x=1", "x='", 'x="', "if", "then", "fi", "case", "case a in", "a)", "in", "esac", "for", "for x in a", "do", "done", "while no", "time", "[", "]", "[[", "]]", "bash -c", "sh -c",
         "command", "env", "test", ":", "true", "printf", "cat", "-n", "--", "export x", "set -e", "read x", "[ a ]"]
ODD = ["*", "?", "~", "=", "\u00e9", "\u00ea", "\u4e2d", "%", "^", ",", ":", "-", "+", "@", ".", "~+", "~-", "~1"]
GROUPS = [(QUOTES, 26), (DOLLARS, 14), (CLOSE, 8), (SEPS, 12), (BLANKS, 14), (HASH, 7), (REDIR, 8), (ENDS, 5), (WORDS, 14), (FOLDERS, 6), (ODD, 3)]
SHORT = ["'", '"', "\\", "$", "a", " ", ";", ")", "(", "#", "\n", "{", "}", "`", "<", ">", "&", "|", "-", "~", "+", "=", "[", "!", "$x", "1", "\u00e9", "\u00ea"]
FRAMES = ["echo %s; mark 1", "echo $(echo %s); mark 1", 'echo "$(echo %s)"; mark 1', 'echo "%s"; mark 1', "echo '%s'; mark 1", 'echo $(echo "%s"); mark 1', 'echo "$(echo "%s")"; mark 1', "x=%s mark 1", "echo x=%s mark 1",
          "cat <<E\n%s\nE\nmark 1", "cat <<E%s\nmark 1\nE%s\nmark 2", "echo a #%s\nmark 1", "case a in %s) mark 1;; *) mark 2;; esac", "echo <<<%s; mark 1", "echo >x%s a; mark 1", "echo >%s a; mark 1", "echo $(echo %s '; mark 1 #')",
          "echo \"$(echo %s '; mark 1 #')\"", "echo $(echo %s \"; mark 1 #\")", "echo <&-%s a", "echo 2>&1%s a", "cd %ss; mark 1", "cd s%s && mark 1", "bash -c %s'; mark 1'"]
LETTER_FRAMES = ["echo a%sb", "echo %sb", "echo a%s", 'echo "a%sb"', "echo 'a%sb'", "echo \\%sb", "echo a%s'b c'", "echo a%s#b", "echo a%s~", "echo x=%sb", "x=1%smark 1", "x=1%s mark 1", "echo $(echo a%sb 'c d')", "echo \"$(echo a%sb 'c d')\"",
                 "echo a%s; mark 1", "echo a%s # mark 1", "case a in a%s) mark 1;; *) mark 2;; esac", 'echo "$x%sb"', "cat <<E%s\nmark 1\nE%s\nmark 2", "echo a >x%s"]


class Texts:
    def __init__(self, seed):
        self.r, self.k = random.Random(seed), 0

    def piece(self):
        return self.r.choice(self.r.choices([g for g, _ in GROUPS], [w for _, w in GROUPS])[0])

    def mark(self):
        self.k += 1
        return self.r.choice(["", ";", "; ", "\n", " ", "\n ", "&&", "|"]) + f"mark {self.k}" + self.r.choice(["", ";", " ", "\n", " #", "; ", ")", "'", '"'])

    def anything(self):
        """Anything after anything."""
        self.k = 0
        out = [self.r.choice(["echo ", "echo ", "", "a ", "x=", ": ", "cd s; "])]
        out += [self.mark() if self.r.random() < .18 else self.piece() for _ in range(self.r.randint(3, 13))]
        if not self.k:
            out.insert(self.r.randint(1, len(out)), self.mark())
        return "".join(out)

    def quoted(self):
        r = self.r

        def body(bad):
            parts = (r.choice([self.mark(), self.mark(), "a", " ", ";", "#", "\n", "$", "$$", "{", "(", "}", ")", "'", '"', "`", "\\", "E", "$x", "${x}", "$(", "$(mark 9)", "[", "]", "\u00ea", "<<E", "case a in a)", "{a,b}", ",b}"]) for _ in range(r.randint(1, 5)))
            return "".join(p for p in parts if not any(c in p for c in bad))
        k = r.random()
        if k < .4:
            return "'" + body("'") + "'"
        if k < .8:
            return '"' + body('"`') + '"'
        return r.choice(["\\'", '\\"', "\\\\", "\\$", "\\#", "\\ ", "\\;", "a", "$x", "$$", "${x}", "$?", "a#b", "\\`", "\\(", "\\)", "\\{", "\\<", "\\\u00ea", "$\u00ea", "~", "x=~"])

    def word(self):
        return "".join(self.quoted() for _ in range(self.r.choice([1, 1, 2, 3])))

    def simple(self):
        r = self.r
        s = r.choice(["echo", "a", ":", "x=1 echo", "cat", "printf a", "no"]) + "".join(" " + self.word() for _ in range(r.randint(0, 3)))
        k = r.random()
        if k < .12:
            s += " #" + r.choice(["", " "]) + self.mark().replace("\n", " ") + r.choice(["", "\\", "'", '"', "$(", "`"]) + "\n" + r.choice(["", "echo b"])
        elif k < .28:
            end = r.choice(["E", "E", "'E'", '"E"', "\\E", "E'F'", "-E", " E", "EOF", "'a b'", '"$E"', "E#", "\u00ea"])
            bare = re.sub(r"['\"\\]", "", end.lstrip("- "))
            lines = [r.choice([self.mark().strip("\n"), "a", "$x", "'", '"', "\t" + bare, bare + " ", " " + bare, "\\" + bare, "#", ")", "$$", "$$(mark 8)", "$$`mark 8`", "\\\\", "a\\", "$\u00ea"]) for _ in range(r.randint(0, 3))]
            s += "<<" + end + r.choice(["", "", " | cat", "; echo c", " x"]) + "\n" + "".join(x + "\n" for x in lines) + bare + r.choice(["\n", "\n", "", ";", "\n" + self.mark().strip("\n")])
        elif k < .34:
            s += "<<<" + self.word()
        elif k < .44:
            s += r.choice([" >x", " 2>&1", " >&2", " </dev/null", " &>x", " >'x y'", " >~/x", ">x\\ y", " >s/x", ' >"x"y'])
        return s

    def line(self):
        r, k = self.r, self.r.random()
        if k < .45:
            return self.simple()
        if k < .6:
            return self.simple() + r.choice(["; ", "\n", " && ", " | ", " & ", " || "]) + self.simple()
        if k < .75:
            return r.choice(FOLDERS) + r.choice(["; ", " && ", " || ", "\n", " | ", " & "]) + r.choice(["", r.choice(FOLDERS) + r.choice(["; ", " && ", " || "])]) + self.simple()
        if k < .81:
            return r.choice(["echo $(", 'echo "$(', "x=$("]) + self.simple() + ")" + r.choice(["", '"', " a"])
        if k < .86:
            return "case a in " + r.choice(["a) ", "(a) ", "b|a) ", "'a') "]) + self.simple() + r.choice([";; ", "\n;; ", " "]) + "esac"
        if k < .92:
            return r.choice(["if a; then ", "for x in a; do ", "{ ", "( ", "while no; do "]) + self.simple() + r.choice(["; fi", "; done", "; }", " )", "\nfi", "\ndone"])
        inner = self.simple()
        return r.choice(["bash -c ", "sh -c "]) + (shlex.quote(inner) if r.random() < .7 else '"' + inner.replace('"', '\\"') + '"')

    def changed(self):
        """Mostly valid text, changed in a few places."""
        self.k, r = 0, self.r
        s = self.line()
        if not self.k:
            s += r.choice([" ", "; ", " '", ' "', " #", "\n"]) + self.mark()
        for _ in range(r.choice([0, 0, 1, 1, 2, 3])):
            i, k = r.randint(0, len(s)), r.random()
            j = r.randint(0, len(s))
            s = s[:i] + s[i + 1:] if k < .35 else s[:i] + self.piece() + s[i:] if k < .9 else s[:i] + s[min(i, j):max(i, j)] + s[i:]
        return s

    def seeds(self):
        return iter(())

    def random(self):
        while True:
            yield self.anything() if self.r.random() < .3 else self.changed()

    def short(self):
        """Every short string in every place, in an order the seed picks; then longer ones by chance."""
        every = [(f, "".join(p)) for n in (1, 2, 3) for p in itertools.product(SHORT, repeat=n) for f in FRAMES]
        self.r.shuffle(every)
        yield from (f.replace("%s", s) for f, s in every)
        while True:
            yield self.r.choice(FRAMES).replace("%s", "".join(self.r.choice(SHORT) for _ in range(self.r.randint(4, 7))))

    def letters(self):
        """Every two-byte character (U+0080 to U+07FF) in every place, in an order the seed picks; then others by chance."""
        every = [(f, chr(c)) for c in range(0x80, 0x800) for f in LETTER_FRAMES]
        self.r.shuffle(every)
        yield from (f.replace("%s", c) for f, c in every)
        while True:
            c = self.r.choice([self.r.randint(0x80, 0x7ff), self.r.randint(0x800, 0xd7ff), self.r.randint(0xe000, 0xffff), self.r.randint(0x10000, 0x10ffff)])
            yield self.r.choice(LETTER_FRAMES).replace("%s", chr(c))

    def step(self, ends):
        """One numbered command, a write of its own, a change of folder, or (with `ends`) what ends a loop's round."""
        r, k = self.r, self.r.random()
        self.k += 1
        if k < .4:
            return f"mark {self.k}"
        if k < .55:
            return f"echo a >{r.choice(['', '', '', 's/', '../', '~/', './', 's/../'])}f{self.k}"
        if ends and k < .6:
            return r.choice(["break", "continue", "test $i = 1 && continue", "test $i = 2 && break"])
        return r.choice(MOVES)

    def block(self, depth, loops=0, ends=False):
        out = self.item(depth, loops, ends)
        for _ in range(self.r.choice([0, 1, 1, 2, 2, 3])):
            out += self.r.choice(["; ", "; ", "; ", "\n", " && ", " && ", " || ", " | ", " & "]) + self.item(depth, loops, ends)
        return out

    def item(self, depth, loops=0, ends=False):
        """`loops`: how many stand around it, two at most. Each comes to its end: a list of one to three words, or a
        test that `x=1$x` ends after two rounds, with no `continue` before it."""
        r = self.r
        if depth == 0 or r.random() < .45:
            return self.step(ends)
        k = r.randrange(16) if loops < 2 else r.randrange(9, 16)
        a, b = self.block(depth - 1, loops + 1, True), self.block(depth - 1, loops + (k < 9), ends and k >= 9)
        if k < 5:
            whole = f"for i in {r.choice(['1 2', '1 2', '1 2 3', '1', '$x $x', 's t'])}; do {a}; done"
        elif k < 8:
            first = r.choice(["", "", "cd s; ", "cd ..; ", "cd s && ", f"{b}; "])
            whole = f'while {first}test "$x" != 111; do x=1$x; {a}; done'
        elif k < 9:
            whole = f'until {b}; test "$x" = 111; do x=1$x; {a}; done'
        elif k < 11:
            c, d = self.block(depth - 1, loops, ends), self.block(depth - 1, loops, ends)
            whole = f"if {b}; then {c}" + r.choice(["", f"; else {d}", f"; elif no; then {d}"]) + "; fi"
        elif k < 12:
            whole = f"case $x in 1) {b};; *) {self.block(depth - 1, loops, ends)};; esac"
        elif k < 14:
            whole = r.choice(["( %s )", "{ %s; }", "! { %s; }"]) % b
        else:
            return r.choice(["echo $(%s)", 'echo "$(%s)"', "y=$(%s)"]) % b if k < 15 else r.choice(["bash -c ", "sh -c "]) + shlex.quote(b)
        self.k += 1
        return whole + r.choice(["", "", "", f" >f{self.k}", " </dev/null"])

    def shapes(self):
        """Whole control structures of numbered commands, for `folders`: in every round, branch and subshell."""
        while True:
            self.k = 0
            yield self.block(self.r.choice([1, 1, 2, 2, 3])).replace("&;", "&").replace(" & ;", " &")

    def words(self):
        """One command with random words, for `fixed`: run with globbing on, in a folder full of odd names."""
        r = self.r
        special = ["*", "?", "[", "[a]", "[!a]", "~", "~/", "~root", "=~", ":~", "a=~", "x=~/", "*p", "p*", "?p", "s,a*,b,"]
        quotable = list("apsw*?[]~$ ;{}|&<>()!#`/,=:+") + ["$x", "w MADE", "\n", "\u00e9", "$(", "~/", "$$", "$\u00ea", "{a,b}", "{1..3}", "{p", ",p}"]
        forms = ["%s"] * 6 + ["a && %s", "( %s )", "for i in 1 2; do %s; done", "echo $(%s)", 'echo "$(%s)"', 'echo "$(%s)"', "bash -c %q", "case x in x) %s;; esac"]
        while True:
            words = []
            for _ in range(r.randint(1, 5)):
                parts = []
                for _ in range(r.choice([1, 1, 2, 3])):
                    k = r.random()
                    if k < .33:
                        parts.append(r.choice(list("apsxd19,=:+-@%^.!_]#") + ["\u00e9", "\u4e2d"]))
                    elif k < .5:
                        parts.append(r.choice(special))
                    elif k < .68:
                        parts.append("'" + "".join(r.choice(quotable) for _ in range(r.randint(0, 4))) + "'")
                    elif k < .86:
                        parts.append('"' + "".join(r.choice([q for q in quotable if q != "`"] + ["\\$", "\\\\", '\\"', "\\a", "'"]) for _ in range(r.randint(0, 4))) + '"')
                    else:
                        parts.append(r.choice(["\\*", "\\?", "\\~", "\\$", "\\ ", "\\'", "$x", "${x}", "$", "$,", "$$", "$(a)"]))
                words.append("".join(parts))
            one = "sed " + " ".join(words)
            form = r.choice(forms)
            yield form.replace("%q", shlex.quote(one)).replace("%s", one)


def compare(read, texts, scratch, seconds=float("inf"), *, lang="en_US.UTF-8", globs=False, skip=None, batch=400, most=40):
    """Counts; where Arslan reads less than bash runs, as (kind, text, detail, the reader's commands); texts bash calls a
    syntax error; and the price: the refused texts bash has nothing against, by the reader's reason (a sample)."""
    shell = Shell(scratch, lang, globs)
    count, found, syntax, end = collections.Counter(), [], [], time.time() + seconds
    refused, price, texts, over = [], collections.defaultdict(list), iter(texts), False
    while not over and time.time() < end and len(found) < most:
        understood = []
        while len(understood) < batch and time.time() < end:
            t = next(texts, None)
            if t is None:
                over = True
                break
            count["texts"] += 1
            if "\0" in t or (skip and re.search(skip, t)):
                count["left out"] += 1
                continue
            reading = read(t)
            if reading.understood:
                understood.append((t, reading))
            else:
                count["refused"] += 1
                if len(refused) < 1500 and count["refused"] % 7 == 0:
                    refused.append((t, reading.why))
        got = shell.run([t for t, _ in understood])
        if lost := len(understood) - len(got):
            count["lost"] += lost
        for n, (ran, bad, files, top) in got.items():
            t, reading = understood[n]
            count["compared"] += 1
            count["commands run"] += len(ran)
            count["files written"] += len(files)
            if bad:
                count["syntax error in bash"] += 1
                syntax.append(t)
            found += [(kind, t, detail, reading.commands) for kind, detail in differences(reading, ran, files, top, globs)]
    if refused:
        for n, (_, bad, _, _) in shell.run([t for t, _ in refused]).items():
            count["refused, looked at"] += 1
            if not bad:
                count["of those fine for bash"] += 1
                price[refused[n][1]].append(refused[n][0])
    return count, found, syntax, price


def that_run(texts, words, scratch, batch=400):
    """Those of the texts in which bash runs these words, each with whether bash says that a quote or a bracket in it never closes."""
    shell, texts = Shell(scratch), iter(texts)
    while some := list(itertools.islice(texts, batch)):
        for n, (ran, wrong, *_) in shell.run(some).items():
            if any(command == words for _, command in ran):
                yield some[n], wrong == "O"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scratch")
    ap.add_argument("mode", choices=["random", "short", "letters", "words", "shapes", "seeds"])
    ap.add_argument("seed", type=int)
    ap.add_argument("seconds", type=float)
    ap.add_argument("--texts", type=int)
    ap.add_argument("--lang", default="en_US.UTF-8")
    ap.add_argument("--reader")
    ap.add_argument("--skip")
    ap.add_argument("--start", type=int, default=0)
    a = ap.parse_args()
    if a.reader:
        spec = importlib.util.spec_from_file_location("another_reader", a.reader)
        reader = importlib.util.module_from_spec(spec)
        sys.modules["another_reader"] = reader
        spec.loader.exec_module(reader)
    else:
        from server.services import shell_grammar as reader
    texts = itertools.islice(getattr(Texts(a.seed), a.mode)(), a.start, a.start + a.texts if a.texts else None)
    count, found, syntax, price = compare(reader.read, itertools.chain(SEEDS, texts), a.scratch, a.seconds, lang=a.lang,
                                          globs=a.mode == "words", skip=a.skip)
    kinds = collections.Counter(kind for kind, *_ in found)
    print(a.mode, "seed", a.seed, a.lang, f"from {a.start}" if a.start else "", dict(count), "reads less than bash runs:", dict(kinds) or 0)
    for kind in kinds:
        for _, t, detail, commands in sorted((f for f in found if f[0] == kind), key=lambda f: len(f[1]))[:8]:
            print("  ", kind, repr(t), "| bash", ascii(detail)[:170], "| reader", ascii(commands)[:170])
    for t in sorted(syntax, key=len)[:5]:
        print("   (syntax error in bash)", repr(t)[:150])
    for why, some in sorted(price.items(), key=lambda p: -len(p[1]))[:12]:
        print(f"   (refused, fine for bash) {len(some):4} {why}: {min(some, key=len)!r}"[:190])
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
