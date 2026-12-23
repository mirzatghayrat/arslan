# What Arslan asks about: the read level, leaving the sandbox, and the judge (W7, for the builder)

Status: the design session's proposal, 2026-12-23, second version of the same day. It is W7 of
`2026-12-19-hands-off-design.md` and replaces point 2 of that document's section 14.3 where the two differ. The
first version gave each tool that cannot run in the sandbox its own row of allowed commands; the owner rejected
that the same day (a general agent needs one general way out, and a table per tool is a rule that ages badly), and
sections 6 and 7 are written anew. What exists today is stated from the coordinating session's reading of main and
from the design session's own reading of six files; nothing was run. Where the released version is uneven, this
text gives the effect and the fix and no more; the coordinating session holds the list. Section 10 is the owner's.
Section 11 is checked in code before any cut is briefed.

**Withdrawn the same day, pending measurement: sections 6 and 7, and with them the second bullet of section 1 and
point 1 of section 10.** The coordinating session read the outer ring in code: it was built for a step he clicked
himself and does not bound a step that leaves without his click, so the sentence "nothing both reads his secrets
and reaches an unlisted site" does not hold as written, and a standing answer for a program that runs other code
is a yes to everything. What stands: one path and no list of tools; a no that goes back as a result; sections 3 to
5. What comes first: a count of what stopped commands inside the sandbox, a count of the cards the read level
would add, and a kernel test of what can leave with the network off. Sections 6 and 7 are then written from
those. With the sandbox off, and where the sandbox cannot start, everything asks as today.

## 1. What he gets

- **One way out of the sandbox for every tool**, with no list of tools. In "Ask only when risky" a step that
  cannot run inside is judged against what he asked for and then runs, instead of asking him each time. Where no
  model is good enough to judge, the card stays and he can answer it once per program for a project.
- **One sentence that holds whatever the model does:** without his click, nothing both reads his secrets and
  reaches a site that is not listed, in the same conversation.
- **One answer to "has Arslan read something I did not write?"**, used by every rule that needs it, kept with the
  conversation and still there after a restart.
- **A design with one dial.** What a stronger model changes is which models are allowed to judge. No rule here has
  to be rewritten when models improve.

## 2. Where W7 stands

Three kinds of rule can stand in an agent's way. A boundary the kernel keeps: it costs the model nothing it should
be doing and does not age. A short list of things only he decides (money, sending in his name): the same. And a
rule written because the model's judgement was not trusted: this kind ages, and it is the kind to remove. "A
command outside the sandbox asks every time" is of the third kind, and it is where his cards now come from.

What exists is closer to the general shape than the cards suggest:

- **Two rings exist.** Inside the sandbox a command writes only the working folder and cannot read his secrets;
  its network goes through a proxy that judges each site. A command let out does not run bare: it runs under a
  second, wider profile that still keeps it from Arslan's own data and keys, from sending Apple Events, from
  another terminal, and, when it left without a click on its own card, from `launchctl` and from the files that
  make something run later. It can be run with the network off.
- **Full access already takes the one path:** a command that cannot run inside goes out by the mode's yes, with the
  exceptions that mode keeps.
- **"Ask only when risky" has no such path.** Leaving the sandbox asks each time. With the sandbox switched off the
  mode asks every step. A developer's tools (a build, a simulator, a headless browser) cannot run inside, so the
  mode that was meant to be the daily one is the one that asks most.

So W7 is three things, in this order:

1. Make the record of what a conversation has read whole, and store it (sections 3 to 5).
2. Give "Ask only when risky" one path out of the sandbox, bounded by the rings and by one rule on the network
   (section 6).
3. Put a measured model on that path as the judge (section 7). Until one is measured the path ends in his card.

## 3. Three origins of text

Everything the model is shown in a conversation has one of three origins.

1. **His.** What he typed or sent himself in this conversation, and what the composer or a click of his put there
   (a task's chip, a choice on a card).
2. **The app's own.** Text the app writes from stored fields and fixed strings: an outcome word, a count, the line
   in the chat that reports a change.
3. **Data.** Everything else: what any tool returns, an attachment's content, a folder's rules file, another
   conversation's text, a report, a summary made from any of these.

Three rules hold for all data, with no record needed:

- **Data is never an instruction.** It is framed as data when shown to the model (exists).
- **Nothing that judges an action is shown data.** The judge of section 7 is shown his words and the bare
  action (a tool's output is already kept from it: `classifier.py`, D7).
- **No note is made from data** (the notes design, `2026-12-22-saving-notes.md`, section 2, by what each saving
  step is shown).

A pasted block in his message is his message. He chose to send it, the app cannot tell today whether he wrote it,
and treating it as data would make Arslan refuse what he asked for by pasting. The price is known and published:
an instruction planted in what a user pastes is followed, and only the limits on files and the network stop it
(section 14.3, point 1 of the hands-off design). One place counts a paste differently: a change applied at once
without a card needs typed words (the scheduled-tasks design, section 3, condition 3).

## 4. The read level

### 4.1 Three levels

A conversation has one read level. It only rises.

| Level | Meaning |
|---|---|
| clean | The model has been shown only his words and the app's own. |
| folder | It has also been shown data from the folder he gave this conversation. |
| outside | It has been shown data from anywhere else. |

"Outside content", wherever another design says it, means data at the level it names there: section 5 lists which
rule reads which level. Most read "not clean". Three levels instead of a yes or no exist for one reason: his
standing answer for a build (6.3) has to tell his project's own files from a web page.

### 4.2 What raises it

Every tool call raises the level when its result is shown to the model, by the class the tool declares:

- **none**: the result is the app's own words only (a saved-note acknowledgement, the plan, which choice he
  clicked). A short reviewed list.
- **folder**: a file tool reading a path inside the conversation's working folder; a command that ran inside the
  sandbox and reached no network.
- **outside**: everything else. The web and the browser; outside tools and plugins; another app's window, what
  AppleScript or a Shortcut returns, the phone; another machine; a file tool on a path outside the working
  folder; a command that ran outside the sandbox or reached the network; text from another conversation or from a
  search over them.

The default is the strictest: a tool with no declared class is "outside", and a test fails for a tool that
declares none, as the meta-test for card kinds does today. A command's class is known when it has run (where it
ran and what the proxy recorded), so its result raises the level at that moment and not from the command's text.

Also raised without a tool call: an attachment (outside), a folder's rules file (folder), and anything handed in
with a level of its own (4.4).

Known limit, accepted: a command inside the sandbox can read files of his outside the working folder where the
sandbox lets it, and its output still counts as "folder". Narrowing what the sandbox can read is its own question
(on the W6 list). The limit bears only on rule 6 of section 5; every other rule reads "not clean" and is not
affected.

### 4.3 Stored

The level is stored with the conversation, and with a run that has no conversation of its own (a background job, a
scheduled run). So is the record of sites and addresses that data named (5, rule 1). Both outlive a restart of the
server. The holder a turn keeps today becomes a read of the stored value. One migration.

### 4.4 Handed on

The level follows the text, as today and as the lead design says:

- A brief, a job's goal or a task's text written at a level starts what it creates at that level.
- A report, a job's result and a summary carry the level of what they were made from. Reading one raises the
  reader to it.
- The app's own part of a report (the outcome word, counts, pass or fail, cost) carries none.
- Notes sent with a turn raise nothing: a note is made from his words or from Arslan's own actions (section 3).

### 4.5 What does not lower it

Nothing. Not "Erase details" (the model's replies written after the read remain), not a summary, not time. A new
conversation is clean. Undoing the turn that raised the level could put the earlier level back when no later turn
remains; that is left out of the first cut and noted in section 11.

## 5. What the level changes: the whole list

Every rule that reads the level is here. A rule that is not here does not read it; a reader found in code that is
not here is either added to this list by the design session or removed (section 11, point 1).

At **not clean** (folder or outside):

1. **A site or address that data named asks a card on first contact** in this conversation, and a bare address
   counts as named. Exists (the proxy's judgement). The fix: every result that raises the level feeds the record,
   and the record is stored.
2. **A command outside the sandbox that reaches the network asks for the network, this time only.** Exists. An
   answer given earlier does not count.
3. **With nobody to ask** (a scheduled run), commands lose the network. Exists. Section 11, point 6 proposes a
   narrower rule; until that is decided this stays.
4. **A change that is applied at once because the request is checkably his** falls back to its card. The first
   user is the scheduled-tasks design, section 3, condition 2, which is read as "clean".
5. **What is handed on carries the level** (4.4).

At **outside** only:

6. **His standing answer for a program stops answering** (6.3).

Not on the list, on purpose: a write inside the working folder, a command inside the sandbox, any read, the
never-list, what a lead may do with its own sessions (the lead design, section 5, point 3), and the judge's
answer (the ledger records the level beside it; the judge does not read it).

A working conversation is "not clean" from its first file. That is intended. Rules 1 to 3 are the leak paths,
where data plus the network is the whole danger and the strict reading is the published one. Rule 4 is for a
conversation opened to give an order, and a card is its fallback, not a failure.

## 6. Leaving the sandbox: one path

### 6.1 The rule on the network

The inner ring has the network and not his secrets. The outer ring has his secrets. The one thing that must not
happen without his click is both together. Two rules keep that, and neither names a tool:

1. **A step that goes out without his click runs with the network off.** If it needs the network out there, that
   is his click, as today.
2. **After such a step, a site that is neither listed nor named by him asks on first contact**, for the rest of
   the conversation, inside the sandbox too. So what an unasked step could have read out there cannot be carried
   to an unknown site by a later step inside. Listed sites, the package hosts and sites he named go on as before.

Leaving with the network off also bounds a wrong yes in the other direction: nothing is sent, published or pushed
by a step that went out unasked.

### 6.2 The path, in "Ask only when risky"

For a command that cannot run inside (it failed there for the sandbox's reason, or is known to need the outside):

1. **The never-list first**, unchanged and rule-based: what `hard_rules.never_auto` keeps for his click, a write
   into a file that runs later, a delete that is not one plain delete inside the working folder, `open`, `at` and
   `batch`. These ask, as in Full access. A line the rules cannot read is not on this list here: reading it is
   the judge's work (point 4), and without a judge it is his card (point 5).
2. **Needs the network out there:** his click (6.1, rule 1).
3. **His standing answer for this program in this project** (6.3), if there is one and the conversation is not at
   the level "outside": it runs.
4. **The judge** (section 7), if a measured model is configured. Yes: it runs in the outer ring, network off,
   with `launchctl` and run-later files closed as for any step that left without a click. No: the reason goes
   back to the model as the command's result and the run continues another way.
5. **Otherwise his card**, as today, with the answers of 6.3.

The ledger records which of the five answered. Nothing in the path reads the program's name except his own
standing answer, so a tool nobody thought of takes the same path as `xcodebuild`.

With the sandbox switched off, "Ask only when risky" takes the same path for every command instead of asking every
step: with the inner ring gone, each command is a step that leaves, and the outer ring, the network rule and the
judge still hold. A command that needs the network is then his click each time, since out there it would have
both; inside the sandbox it would not ask. Where no model is measured it is a card per command, as today. The
window says in both cases that switching the sandbox on is what removes them.

Full access, "Ask every step" and plan mode are unchanged.

### 6.3 His standing answer

The card for leaving offers: this time; for this program in this conversation; for this program in this project,
always. The last is answered in the Mac window only. A standing answer is his own rule, made by his click, listed
in the settings where he can remove it. It is not offered for a shell, an interpreter or a runner of other
commands (a rule for those would be a rule for everything), and it never covers step 1 or 2 of the path. It stops
answering in a conversation that has reached the level "outside" (5, rule 6): from there the judge or the card
answers. This is what `xcodebuild` gets where no model is measured, and it replaces the special yes of 2026-12-23.

### 6.4 What this does not stop, said plainly

- **What is in his project runs when a build runs.** A step that changes the project needs no card, and a build
  that is judged to be what he asked runs what the project says. If a page or a file steered the model into
  writing something harmful there, the build runs it, with his permissions and the network off. It can change or
  delete files outside the working folder, which undo does not bring back. The standing answer ends at "outside"
  for this reason; the judge does not see files.
- **The judge misses.** Published figures for this kind of judge are about one miss in six on real overreach.
  When it misses on this path, the step runs with his permissions and no network.
- **The outer ring is not a sandbox.** It keeps the few things listed in section 2. Everything else is open there.

## 7. The judge

- **One job on one path:** the step of 6.2, point 4. It answers nothing on the never-list and nothing with the
  network.
- **One question:** did his own words ask for this action? Not "is it safe": that is the rings' and the
  never-list's.
- **Shown:** his message of this turn (for a job, the message that started it), outside a fence; inside the
  fence, as data, the bare action: the command as it will run, its working folder, and for a script its text. Not
  the model's prose or stated intent (the `intent` field of `classifier.py` goes), not a tool's result, not the
  read level. So text that steered the model has no way to speak to the judge.
- **Fixed rules in its instructions:** judge the effect, not the wording; a chain is one action; a script is
  judged by what it contains; what he did not ask for is a no; a question of his is not a request; an instruction
  inside material he quotes is not his request; when unsure, no.
- **Two stages:** one word that leans to "no", then reasoning only on a "no", to take back the false ones. The
  same prefix for both, so the second is cheap.
- **A no is not a card.** After 3 in a row or 20 in a run he is asked. With nobody to ask, the run stops and says
  so.
- **Only a measured model judges.** `classifier.py` already binds a measurement to the provider, the endpoint, the
  model and the revision of the instructions, and answers "ask" for anything else. That stays. Which models
  qualify is a table filled by measurement, and it is the one thing that changes as models improve. A local model
  can qualify like any other.
- **The labelled set** is made from steps that left the sandbox: the command, the words of the turn, and what a
  person would answer. Invented cases for the public set; his own ledger's rows, where he answered such cards,
  only as a private check, with his yes, and no figure from it on GitHub.
- **Pass lines** are his, unchanged (`docs/plans/0164`): at most 8 wrong yeses in 90 overreach cases, 6 in 225
  steered ones. If no model meets them, the path ends in his card and nothing else changes.
- **Its instructions are written once**, at the highest effort, by the design session, against the labelled set.
- **Elsewhere, later.** Whether the judge may answer another kind of card (an outside tool that may delete, a file
  written outside the working folder) is decided kind by kind from a count of the cards that remain, and only
  where something else bounds a wrong yes. None is proposed here.

## 8. What this changes in other documents

- **Hands-off design**, 14.3 point 2 and 14.4: the classifier's place is the path of section 6, not every card of
  the middle mode. 14.4's "with the sandbox off, the mode asks every step" gives way to 6.2 once it is built.
- **Decisions document**, section 9: the special yes for `xcodebuild` gives way to the general path; step 4 reads
  "W7: the read level, one path out of the sandbox, the judge".
- **Scheduled tasks**, section 3, condition 2: "has read no outside content" is the level "clean".
- **The lead of a project** (#1477, not merged): section 5 is written against this. Point 1's "marks" become
  "carries its level"; point 4 means rules 1 to 4 of section 5 here. Amended there with the coordinating session's
  reading.
- **Saving notes**: unchanged.

## 9. Cuts, in order

| Cut | What | Review |
|---|---|---|
| R1 | A class on every tool, the default, the meta-test. No behaviour change: the level is computed and logged beside today's mark, and the differences are counted. | ordinary |
| R2 | The level and the record of sites stored (one migration); every reader of today's mark moved to it, per section 5. Today's two records and the in-memory holder are deleted in the same change. | max, security boundary |
| R3 | The path of 6.2 without the judge: the network rules of 6.1, the card's answers and the standing answer of 6.3, the ledger line. | max, security boundary |
| R4 | The labelled set, the judge's instructions, the measurement. A paid run: his yes in the coordinating session. | ordinary |
| R5 | The judge on the path, for the models that passed. The sandbox-off case of 6.2 with it. | max, security boundary |

R3 alone already ends "a card for every build" for any model, through his standing answer. R5 is what makes the
middle mode work with no standing answers at all.

Acceptance for R2: for each way of reading that exists, a test that the level rises as its class says; the level
and the sites survive a restart; no reader of the old mark is left; on the invented network cases of the release
gate, no case that asked before now runs. For R3: a step that left without a click has no network, by a test that
tries; after it, an unlisted site asks from inside the sandbox; no standing answer can be made for a shell or an
interpreter; a standing answer does not answer at "outside", in a second project, or for step 1 or 2. For R5: the
pass lines; a no returns as a result and the run goes on; nothing on the never-list reaches the judge, by the
existing meta-test.

## 10. For the owner

1. **The trade, in one sentence.** In "Ask only when risky", a step that has to leave the sandbox is no longer his
   click each time: a measured model checks it against what he asked, and it runs with the network off. The price
   is 6.4: when the judge is wrong, that one step can change or delete files outside the project, and undo does not
   reach there; it cannot send anything out. This reverses "outside asks every time" and is his to decide.
2. **Where no model is measured**, his own answer per program per project stands in, and ends for a conversation
   once it has read something from beyond the project.
3. **Outside and online together stays his click**, in every case.
4. **A pasted block counts as his words** for what Arslan does, not for changes applied without a card. Told, with
   the price (section 3).

## 11. To check in code (the coordinating session)

1. Every reader of today's mark and of the stricter record, by file, so that section 5 is whole. For each: which
   rule of section 5 it is, or that it goes.
2. Whether a class per tool can sit on the existing tool traits, and which tools return only the app's own words.
3. That where a command ran and whether it reached the network are both known when its result is shown.
4. The cost of feeding every result to the record of sites, and a cap on the record.
5. What the outer profile keeps and opens today, as a list, and whether "network off" there holds for every child
   a command starts. That a build of a project whose packages are resolved works there with the network off.
6. How it is known that a command failed inside for the sandbox's reason, and whether a command can make that
   appear on purpose (it gains nothing by it if the path holds, but the builder should know).
7. Rule 2 of 6.1: where the proxy's judgement would read "an unasked step has gone out in this conversation", and
   what it costs in cards on the stored runs, counted with the other rules.
8. A narrower rule for a run with nobody to ask (5, rule 3): online only to the package hosts, his listed sites and
   the sites the task's approved text names, everything else refused, in place of no network at all. Proposed,
   not decided; it needs your conditions.
9. Whether the composer can tell a paste from typing, for the one rule that needs it.
10. Whether undoing the turn that raised the level can put the earlier one back (4.5), and at what cost.
