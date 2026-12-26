# The git settings permission is a yes to one program

Status: built. Merged as #1575 (3399a2cde) for v0.1.69 beta.2, with a maximum review. Sections 2 to 5 say what was
built, read by the design session at main 48efd9bf1 on 2026-12-26. Section 1 is the state before the cut. Tried by the
design session: about 190 command lines through `git_config_lift.program` in a copy of main (section 5). The list
of what git's line may bring was completed in #1602, read by the design session at 9ba267c4f on 2026-12-27.

History: proposed on 2026-12-25 as "the permission covers git commands only", where a line counted as git's when git
was any one of its programs, and the flag ran without a card under a stored yes. Changed on 2026-12-26 before it was
built: a yes is to one program by name.

## 1. What was wrong before

The card "Let git update this repository's settings?" had one yes, for the rest of the conversation
(`command_gate._git_config_request`, kind `git_config`, stored under `*`). After it `_git_config` answered yes for
every sandboxed command of that conversation, whatever it ran. Two things followed.

1. One yes opened more than it had to. A command that had nothing to do with git ran with the repository's
   settings writable.
2. Every command of that conversation was of the kind that runs alone (`background_tasks._alone_for` reads the mark
   first). So a dev server handed back to the background blocked every later step and was stopped after an hour, and
   beside a command Arslan can't read nothing started at all. An ordinary road led there: he asks for a new project,
   git makes a repository, he says yes once.

It was the slowness rule 3 of `2026-12-23-slow-commands.md` was written against, coming back through a permission.

## 2. The rule

A yes on the card is to one name: git's, or another program's. It covers the lines where that program is the only
one that counts. `git_config_lift.program(command, cwd)` gives a line its name, and the answer is one of three.

**Nothing counts** (the empty name). The line can't write the settings: no lift and no card, with the flag or
without it. What doesn't count:

- the shell's own builtins, and a wrapper Arslan reads through to what it starts (`env`, `command`, `exec`, `nohup`,
  `time`);
- a short written-out list of programs that only read and start nothing (`cat`, `head`, `tail`, `grep`, `wc`, `ls`,
  `cut`, `tr`, `sort` without an output option, `uniq` without a file, `sleep`);
- `mkdir` and `touch` where the line is fixed and no path of it leads into a `.git` folder.

A program that isn't on these lists counts, at the price of one more card.

**One name.** The line runs under that name's yes:

- `git`, when the line doesn't give git a command or a program to run (below);
- another program by its name as written: `make`, `npm`, `swift`;
- a program written with a path, and the script an interpreter runs, by where the path leads (`./a.sh` and
  `bash a.sh` are one name);
- a package by its runner and the package (`npx cowsay`), a module by its interpreter and the module
  (`python -m pytest`).

**No name.** The line is asked for each time: its card shows the line, the yes is for that run, nothing is stored.

- two programs that count (`git init && npm run dev`, `git status && ./x.sh`);
- a redirection into a file other than `/dev/null`;
- inline code, and code a shell or an interpreter reads from its input;
- a variable set on the line (it may name a program one of them starts);
- a runner that runs the program its line names (`uv run`, `poetry run`, `xargs`, `find -exec`);
- an interpreter with an option before its script;
- git given a command or a program by the line (as built in #1575 and completed in #1602): a setting passed with
  `-c`; an option that takes a command; a merge strategy; a template, or a separate git folder, for a repository
  the line makes; an address with a helper in it or with a scheme git doesn't read itself, on the verbs that take an
  address; settings taken from a folder the line names, or a work tree inside a `.git`; `submodule foreach`; and a
  git verb that isn't on the written-out list (an alias, `bisect`, a program of its own). `git remote` only
  writing or reading an address keeps git's name whatever the address is, and so does a commit or merge text with
  `::` in it;
- a name the card can't show whole and plain (a space, a quote, a letter that only looks like another one);
- a text Arslan's reading doesn't follow.

How a line then runs:

- a yes for its name is stored in this conversation: the lift, no card, and the flag isn't needed;
- none is stored and the call passes `git_config: true` with a why: the card for that name, or for the line;
- none is stored and no flag: it runs as without the permission.

The yes is to a name. It does not hold what that program runs: a yes for `npm`, `make` or a script covers whatever
the project's files say when it runs, and nothing checks that a script is still the same file. The card of another
program says so, and SECURITY.md does.

No mode answers this card and no other click does: under "Full access" it is still asked. With nobody to ask, a
stored yes for another program doesn't count and the flag is refused with the reason.

The lift is the whole command's, as before: one shell can't run a part of its line under another profile. Nothing
else about the lift changes: which names it opens, what it denies in exchange, the walk before the command, that
nothing is put back, that such a command runs alone.

Both ways of being wrong are safe. A line given no name asks once more. A line given `""` that could write the
settings after all is refused by the kernel, as without the permission.

## 3. What the model and he are told

- The refusal note. The offer of `git_config: true` goes to a command with something in it the card could be for,
  when what was refused is what the permission opens: the settings' names in the work folder, or the hooks folder
  of a repository git was making there (under the permission git makes none, `terminal_exec.GIT_CONFIG_ENV`). The
  hint says the yes is for git or for the one other program the command runs, and which lines are asked for each
  time. Not offered: a repository in the temp folder or a cache, the hooks of a repository that was there before, a
  build that failed for another reason. The hint is one of the fixed texts `background_tasks.git_told` knows.
- The ledger. A row carries the name: `*` for git, as every row did before the cut, else the program's. The first is
  the user's, each later command under it is a row by the grant. So cards and uses can be counted by program.
- Settings, "Remembered answers": each such yes is listed with whose it is (git, or the program's name) and can be
  taken back there.
- The hand-back. For a command under the permission that is handed back to the background, the note also says the
  way out: next time run the part that takes long and doesn't change git's settings as a command of its own.
- The cards. Git's: "Let git update this repository's settings?", "git commands in the sandbox may…". Another
  program's: "Let <name> update this repository's settings?", "<name> and what it starts may, in the sandbox,…",
  and that the yes covers it for this conversation and Arslan doesn't check what it runs. A line with no name:
  the line first, "This time only".

A permission stored before the cut is git's, and means the narrower thing from the cut on. No row is rewritten.

## 4. Where it is decided

`git_config_lift.program` is the one place that names a line. It reads the text with the command reader's own rules
(`shell_grammar.programs`, the same reader with programs kept as programs of their own); there is no pattern over
the text beside it. Three places ask it: `command_gate._git_config` (the lift and the card), the gate's check of
what may start beside a command Arslan can't read, and the offer in `terminal_exec`'s refusal note.

## 5. Tests and tries

`tests/server/test_git_grant_only_for_git_0169.py` holds the rule, `tests/server/test_hr1b_git_config.py` the lift.
What the first one states, by its own headings: the name a command runs under, and that a path goes by where it
leads; git's yes is for git alone; a program's yes is asked once and covers its commands; the flag on a line where
nothing counts asks nothing; a command with no name is shown and asked each time; no mode and no other click
answers; with nobody to ask a program's yes counts for nothing; two commands without git run side by side; the
hand-back says the way out; what the refusal offers and what it doesn't; a script that calls git is refused, then
asked for once; the settings are held from a script beside git.

Tried by the design session on 2026-12-26, in a copy of main's `server/` with a scratch home, about 190 lines
through `program`. Each of the four points the design asked for held: a second program beside git gives no name;
builtins and reading programs don't count (`cd pkg && swift build 2>&1 | tail -20` is `swift`); a stored yes needs
no flag (read in `_git_config` and its test, not run); names go by program, script path or package. A second try on
2026-12-27, and the coordinating session's reading of every listed verb against git's own help after it, completed the
list of what git's line may bring (#1602). Section 2 lists the forms, and the test file holds a row for each.
Lesson for the next try of this kind: a form is judged only by a run in which git has work to do and everything
the form needs is there; "git refused it" on a line that had nothing to do is no result.

Two things worth knowing, neither a fault:

- An interpreter with an option before its script (`python -u a.py`, `bash -x a.sh`) has no name, so it is asked for
  each time. Safe; one more card where it happens.
- A redirection into any file takes the name away, a log file in the work folder too (`git clone … > log.txt`).
  Safe, since the shell writes that file under the lift. A candidate for section 6 if the count shows the card.

What a yes to git covers by design, and the card says: a setting written under it that names a program, which a
later git command under the same yes then runs.

Two limits the review of #1602 named. Neither is the rule's to close, since the rule reads the line and neither
stands on it; both run in the sandbox, as every line under the permission does.

- A push to a folder runs the hooks of the repository in that folder. The push has its own card.
- git run in a folder that was prepared as a repository (`git -C`, or a `cd` before it) runs what that repository's
  settings name. Nothing on the line shows it, so no reading of the line can tell.

## 6. Not in this cut

- Whether a command under the lift has to run alone at all. It stays as it is: nothing starts beside it. It may
  itself start beside an ordinary command that already runs in the background (a `git push -u` beside a dev
  server); only beside one Arslan can't read it is refused. That is right as it is. Two reasons for running alone.
  Such a command may write the repository's settings, and another command beside it would run git under them
  half-way: a hooks path set by the first while the second commits (`background_tasks`, the module's own text). And
  the walk before the command (`git_config_lift.lift_allowed`) and the run are two steps: a command beside it could
  give a settings file a second name in between.
- A way to give the permission beyond one conversation.
- A redirection into a file that surely isn't in a `.git` folder keeping the line's name, judged as `mkdir` and
  `touch` are. Only if the count a week into beta.2 shows cards for such lines.
- No template folder for every command in the sandbox, not only under the permission. A repository made there would
  then never name its hooks folder in a refusal, with or without a yes, and the note's case for it could go. To be
  checked first: what a package manager's own clones need (a dependency folder is outside the lift).

## 7. Completion evidence the PR states

What was run, what it covers, what it does not (a real `git clone` and a real project generator inside the packaged
app, unless run), and what risk is left: a tool that calls git without naming it costs one more call each time.
