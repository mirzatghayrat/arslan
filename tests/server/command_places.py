"""Lines with a command in many places, for the comparison with the Mac's own bash (`test_reader_vs_bash.py`): where bash runs it,
a named rule finds it, also on a line Arslan can't read. PUSH is the command."""
from __future__ import annotations

import random

#: One line for each place.
PLACES = [
    "PUSH", "! PUSH", "{ PUSH; }", "(PUSH)", "a | PUSH", "a && PUSH", "no || PUSH", "a & PUSH", "if PUSH; then a; fi", "if a; then PUSH; fi", "if no; then a; else PUSH; fi",
    "if no; then a; elif PUSH; then a; fi", "while PUSH; do break; done", "until PUSH; do a; done", "for i in 1; do PUSH; done", "for ((i=0;i<1;i++)); do PUSH; done", "for i in 1; { PUSH; }",
    "case x in x) PUSH;; esac", "case x in (x) PUSH;; esac", "case x in y|x) PUSH;; esac", "case x in x)\nPUSH;; esac", "case x in x) a;; esac; PUSH", "case x in *) PUSH\nesac", "f() { PUSH; }; f",
    "f() (PUSH); f", "function f { PUSH; }; f", "f()\n{\n  PUSH\n}\nf", "f() { case $1 in x) PUSH;; esac; }; f x", "time PUSH", "A=1 PUSH", "A=(1 2); PUSH", "A=$(a) PUSH", "A=`a` PUSH",
    "A=\"$(a)\" PUSH", "A=${z:-1} PUSH", "A=$((1+1)) PUSH", "<<E PUSH\nx\nE", "echo $(PUSH)", "echo $(a; PUSH)", "echo `PUSH`", "echo \"$(PUSH)\"", "echo \"`PUSH`\"", "cat <(PUSH)",
    "echo ${z:-$(PUSH)}", "echo \"${z:-$(PUSH)}\"", "echo $((1+$(PUSH;echo 1)))", "[[ -n $(PUSH) ]]", "echo ${z:=`PUSH`}", "bash -c 'PUSH'", "sh -c \"PUSH\"", "bash -c 'a; PUSH'", "\\\nPUSH",
    "a;\\\nPUSH", "a && \\\nPUSH", "a &&\n  PUSH", "a | \\\n  PUSH", "g\\it push", "'git' push", "\"git\" push", "g''it push", "git pu\\\nsh", "git  push", "git\tpush", "$'git' push", "git \\\n push",
    "git \\\n  -C . push", "git -C . push", "git -c a=b push", "git --no-pager push", "git --git-dir=.PUSH", "git >f push", "git ${z} push", "git $z push", "git {push,}", "a # b\nPUSH",
    "a \\# b; PUSH", "a '#' b; PUSH", "a #b\\\nPUSH", "a;PUSH", "a|PUSH", "a&&PUSH", "a&PUSH", "a\r\nPUSH", "a\n\n\nPUSH", "a 'b\nc'; PUSH", "a \"b\nc\"; PUSH", "a; #x\nPUSH", "a <<E\nx\nE\nPUSH",
    "a <<'E'\nit's\nE\nPUSH", "a <<E; PUSH\nx\nE", "a <<E | PUSH\nx\nE", "a <<E && PUSH\nit's\nE", "a <<-E\n\tx\n\tE\nPUSH", "a <<\\E\nx\nE\nPUSH", "a <<E <<F\nx\nE\ny\nF\nPUSH", "a <<E\n$(PUSH)\nE",
    "a <<E\n`PUSH`\nE", "let x=1; PUSH", "((x=1)); PUSH", "[[ a = a ]] && PUSH", "[ a = a ] && PUSH", "{ a; } && PUSH", "(a) && PUSH", "(a); PUSH", "{ a; }; PUSH", "if a; then a; fi; PUSH",
    "for i in 1; do a; done; PUSH", "while no; do a; done; PUSH", "if a; then a; fi && PUSH", "done=1; PUSH", "select i in 1; do PUSH; done <<< 1", "a ${z:-;} ; PUSH", "a $'it\\'s'; PUSH",
    "a \"it's\"; PUSH", "a it\\'s; PUSH", "a ${x//\\'/}; PUSH", "a $((2#11)); PUSH", "a ${#x}; PUSH", "a $#; PUSH", "a x#y; PUSH", "a ${x#a} # b\nPUSH", "a [#]; PUSH", "a {#; PUSH", "a =#; PUSH",
    "a $(a)#b; PUSH", "a `a`#b; PUSH", "a ${x}#b; PUSH", "a \"b\"#c; PUSH",
]

#: The same in the arm of a `case`.
ARMS = [
    "case a in a) PUSH;; esac", "case a in a)PUSH;; esac", "case a in a)\tPUSH;; esac", "case a in a)  PUSH ;; esac", "case a in a ) PUSH;; esac", "case a in (a) PUSH;; esac",
    "case a in (a)PUSH;; esac", "case a in ( a ) PUSH;; esac", "case a in a|b) PUSH;; esac", "case a in b | a) PUSH;; esac", "case a in *) PUSH;; esac", "case a in ?) PUSH;; esac",
    "case a in [a-z]) PUSH;; esac", "case a in [!b]) PUSH;; esac", "case a in [[:alpha:]]) PUSH;; esac", "case a in 'a') PUSH;; esac", "case a in \"a\") PUSH;; esac",
    "case \"$x\" in \"1\") PUSH;; esac", "case 1 in $x) PUSH;; esac", "case 1 in ${x}) PUSH;; esac", "case 1 in \"$x\") PUSH;; esac", "case ab in a*) PUSH;; esac", "case -h in -h|--help) PUSH;; esac",
    "case a.txt in *.txt) PUSH;; esac", "case \"a b\" in \"a b\") PUSH;; esac", "case 'a b' in a\\ b) PUSH;; esac", "case '*' in \\*) PUSH;; esac", "case ')' in ')') PUSH;; esac",
    "case ')' in \\)) PUSH;; esac", "case '(' in '(') PUSH;; esac", "case 'a)' in \"a)\") PUSH;; esac", "case 1.2 in 1.2) PUSH;; esac", "case a-b in a-b) PUSH;; esac", "case a/b in a/b) PUSH;; esac",
    "case a=b in a=b) PUSH;; esac", "case '' in '') PUSH;; esac", "case '' in \"\") PUSH;; esac", "case \"${2:-}\" in '') PUSH;; esac", "case '' in $(a)) PUSH;; esac", "case '' in `a`) PUSH;; esac",
    "case a in a) A=1 PUSH;; esac", "case a in a) ! PUSH;; esac", "case a in a) { PUSH; };; esac", "case a in a) ( PUSH );; esac", "case a in a) (PUSH);; esac",
    "case a in a) if a; then PUSH; fi;; esac", "case a in a) b | PUSH;; esac", "case a in a) $(PUSH);; esac", "case a in a) y=$(PUSH);; esac", "case a in a) for i in 1; do PUSH; done;; esac",
    "case a in a) case b in b) PUSH;; esac;; esac", "case a in a) case b in b) c;; esac; PUSH;; esac", "case a in a) \\\nPUSH;; esac", "case a in a) #c\nPUSH;; esac",
    "case a in a)\n\n  PUSH\n  ;;\nesac", "case b in a) ;; *) PUSH;; esac", "case b in a) c;; b) PUSH;; esac", "case b in\n  a) c ;;\n  b) PUSH ;;\nesac", "case b in\n  a) c;;\n  *) PUSH\nesac",
    "case a in a) PUSH & ;; esac", "case a in a) PUSH && b;; esac", "case a in a) PUSH\nesac", "case a in a) PUSH;;esac", "case a in a) b;;esac; PUSH", "case a in\na) PUSH;;\nesac",
    "case a\nin\na) PUSH;; esac", "case a in a) PUSH;; esac | b", "case a in a) PUSH;; esac > f", "case a in a) PUSH;; esac && b", "if case a in a) PUSH;; esac; then b; fi",
    "for i in a b; do case $i in a) PUSH;; esac; done", "for i in a b\ndo\n  case $i in\n    a) PUSH ;;\n    *) c ;;\n  esac\ndone", "f() { case $1 in a) PUSH;; esac; }; f a",
    "f() case $1 in a) PUSH;; esac; f a", "(case a in a) PUSH;; esac)", "{ case a in a) PUSH;; esac; }", "y=$(case a in (a) PUSH;; esac)", "echo \"$(case a in (a) PUSH;; esac)\"",
    "echo `case a in a) PUSH;; esac`", "bash -c 'case a in a) PUSH;; esac'", "bash -c \"case a in a) PUSH;; esac\"", "while getopts a o -a; do case $o in a) PUSH;; esac; done",
    "while getopts ab: o -a; do\n  case \"$o\" in\n    a) PUSH ;;\n    b) y=$OPTARG ;;\n  esac\ndone", "case a in a) PUSH;; esac; case b in b) c;; esac",
    "case b in b) c;; esac; case a in a) PUSH;; esac", "case a in a) 'git' push;; esac", "case a in a) git \\\n push;; esac", "case a in a) b;; esac; PUSH", "case a in a) b;; esac\nPUSH",
]

#: What stands before each of them: the steps after which Arslan reads a line by its named rules alone.
UNREAD = ["./b.sh; ", "./b.sh\n", "cat > f.md <<'P'\n# don't\nP\n./b.sh\n"]

BEFORE_A_HASH = [
    "a", "b", " ", " ", "\t", "\u00a0", "\u3000", "\r", "\v", "\\ ", "\\\t", "\\;", "\\&", "\\|", "\\(", "\\)", "\\<", "\\>", "\\\\", "\\\n", "\\\n", "'b'", "' '", '"b"', '" "',
    '"\\""', "$x", "${x}", "$(a)", "`a`", "$'b'", "$' '", "; ", ";", "&& ", "| ", "\n", "\n", "(a)", "=", "$", "$$", "$#", "\u00e9", "2>&1", "!", "[", "]", "*", "?", "~", "{", "}", "\\'", '\\"',
    "\\#", "<(a)", ">(a)", "${z:- ", "${z:- }", "${z:-\t", "${x# }", "A=(1 2)", "(1 2)", "$((1))", "$((1", "$[1]", "$[1 ", "((x=1))", "[[ -n a ]]", "[[ ", "<<<a", "<<<' '", ">f", ">f ", "&",
    "&>f", "`a ", "$(a ", "$(", "\\\n ", " \\\n",
]
AFTER_IT = ["", "1", " 1", " it's", ' "x', "'x'", "$(a)", "\\", " b\\", "#", " `", "`a`"]
#: What the # stands in, with what closes it, and what a word there may open in its turn.
AROUND = [("echo a", "")] * 6 + [
    ("((1+", "))"), ("((1 ", "))"), ("(b ", "\n)"), ("(", "\n)"), ("cat <(b ", "\n)"), ("A=(b ", "\n)"), ("[[ a =~ (", ") ]]"), ("[[ a =~ b|", " ]]"), ("[[ a =~ b && a =~ (b ", ") ]]"), ('echo "x [[ a =~ b"; (', "\n)"), ("f()", "\n{ a; }"),
    ("case b in b)", "\na;; esac"), ("b \\\n", ""), ("b x\\\n\\\n", ""), ("b \\ \\\n", "")]
IN_A_WORD = [("", "")] * 4 + [("$((1+", "))"), ("$((1 ", "))"), ("$(b ", "\n)"), ("$(", "\n)"), ("`b ", "\n`"), ("${z:-", "}"), ("${z:-(", "}"), ("${z# ", "}"), ("$((1+(2 ", ")))")]
THEN = ["; ", "\n", " && ", ";", " | ", " & "]
#: The command as it stands and as a shell's text, which is found another way; and what follows it, where a quote read wrongly would end.
COMMANDS = ["PUSH", "PUSH", "a; PUSH", "bash -c 'a; PUSH'"]
AFTER_ALL = ["", "", "\na 'b'", "; a \"b\"", "; a 'b' \"c\"", " # it's"]
HEADS = ["", "./b.sh; ", "y=${z:-1}; ", "python3 - <<'P'\n# don't\nP\n", "cat > f.md <<'E'\nit isn't\nE\n./b.sh; "]


def around_a_hash(seed: int):
    """Lines with a # somewhere: bash decides whether it starts a comment or is a letter, and so whether PUSH runs."""
    r = random.Random(seed)
    while True:
        middle = "".join(r.choice(BEFORE_A_HASH) for _ in range(r.choice((0, 0, 1, 1, 2, 3))))
        (start, end), *words = r.choice(AROUND), *(r.choice(IN_A_WORD) for _ in range(2))
        opened, closed = "".join(o for o, _ in words), "".join(c for _, c in reversed(words))
        line = f"{start}{opened}{middle}#{r.choice(AFTER_IT)}{closed}{end}{r.choice(THEN)}{r.choice(COMMANDS)}{r.choice(AFTER_ALL)}"
        kind = r.random()
        line = line if kind < .7 else f"X=$({line}\n)" if kind < .85 else f"({line}\n)" if kind < .93 else f"if true; then {line}\nfi"
        yield r.choice(HEADS) + line
