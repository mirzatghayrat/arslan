# What Arslan asks about: the read level, named exits and the classifier (W7, for the builder)

Status: the design session's proposal, 2026-12-23. It is W7 of `2026-12-19-hands-off-design.md` and replaces point 2
of that document's section 14.3 where the two differ. What exists today is stated from the coordinating session's
reading of main and from the design session's own reading of five files; nothing was run. Where the released
version is uneven, this text gives the effect and the fix and no more; the coordinating session holds the list.
Section 10 is the owner's. Section 11 is checked in code before any cut is briefed.

## 1. What he gets

- **One answer to "has Arslan read something I did not write?"**, used by every rule that needs it, kept with the
  conversation and still there after a restart.
- **No new card.** Nothing in this design asks where today does not, except where today's unevenness let a step
  through that the written rule already meant to ask about.
- **Fewer cards for building.** Commands of a fixed shape that cannot run inside the sandbox get one yes for the
  conversation instead of a card each time. `xcodebuild` is the first, by his yes of 2026-12-23.
- **A classifier only if a count shows cards it could safely take.** If it does not, the unused classifier code is
  put on the removal list instead of being wired in.

## 2. Where W7 stands

The plan of 2026-12-19 gave the classifier one job: take the cards of "Ask only when risky" that are not in fact
risky. Since then the same demo-page task went from 18 cards to 1 and 2 in the last two runs (the table in section 2
of `2026-12-22-0167-results-0168-decisions.md`), with no classifier. What did it: the sandbox switched on, so that a
command the rules cannot read runs inside it instead of asking; outside tools asking once per server instead of
once per call; and fixes to Arslan's own limits. The published order (boundaries first, a model's judgement on top)
turned out to hold here more strongly than planned: with the boundary on, the cards that remain are each on the
list of 6.2, which no classifier answers, or stand by a decision of his.

So W7 is smaller than planned, in this order:

1. Make the record of what a conversation has read whole, and store it (sections 3 to 5). The rules that hang on it
   are sound; the record under them is uneven.
2. Named exits from the sandbox (section 6). The largest source of cards that is left is a tool that cannot run
   inside, and the answer to that so far was switching the sandbox off, after which every step asks.
3. Count the cards that remain, by kind, and build the classifier only for a kind that passes section 7's gate.

Unchanged: with the sandbox off, "Ask only when risky" asks every step and says why (his decision of 2026-11-14,
kept in 14.4).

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
- **Nothing that judges an action is shown data.** The classifier of section 7 is shown his words and the bare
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
rule reads which level. Most read "not clean". One level instead of a yes or no exists for one reason: a rule
about building his project (section 6) has to tell his project's own files from a web page.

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
(on the W6 list). The limit bears only on section 6, whose card names its cost; every other rule reads "not clean"
and is not affected.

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

6. **A named exit's yes for the conversation ends** (section 6).

Not on the list, on purpose: a write inside the working folder, a command inside the sandbox, any read, the
never-list of 6.2, what a lead may do with its own sessions (the lead design, section 5, point 3), and the
classifier's answer (it records the level in the ledger and does not read it).

A working conversation is "not clean" from its first file. That is intended. Rules 1 to 3 are the leak paths,
where data plus the network is the whole danger and the strict reading is the published one. Rule 4 is for a
conversation opened to give an order, and a card is its fallback, not a failure.

## 6. Named exits

A named exit is a row in one table: a program that cannot work inside the sandbox, the exact shapes of command
that count, and the sentence its card shows. Each row is added by his yes, one at a time, with its cost stated to
him. No row is added by a model, a setting or a grant.

What every row shares:

- **The shape is fixed and read by rule.** One command: no chain, no pipe, no substitution, no assignment in
  front; the program by its real path; flags from the row's list only; every path argument inside the working
  folder. Anything else is not the exit and asks as any command outside the sandbox does.
- **An exit never carries the network.** It runs outside the sandbox under the offline rule that exists for
  commands outside. What needs the network is a separate command and asks as today.
- **The card**, on the first such command in a conversation, offers: for this conversation; this time; no. It
  states the row's cost in one sentence. The conversation-long yes is answered in the Mac window only.
- **The yes holds** for this conversation, this working folder and this row. It is never "always", never carried
  to another conversation, a sub-session or a job, and not offered where nobody can be asked.
- **It ends when the conversation reaches the level "outside"** (5, rule 6). From then on each such command asks,
  this time only, and the card says why. It is not offered in a conversation that is already there.
- **The ledger** records each run under the yes with the row, as it records a card's answer.

**The first row: `xcodebuild`** (his yes of 2026-12-23). Shapes: building, cleaning, and the listing actions,
for a project or workspace inside the working folder. Not covered: tests (they run his code and stay inside where
they can), archiving and exporting (an export can upload), resolving packages (the network), and build settings
given on the command line. The cost sentence: what is written into this project can then run with his permissions.
The exact flag list is fixed in the cut's brief with probes on a scratch project.

This restates his yes in one respect, which is put to him in section 10: "ending once the conversation has read
outside content" means the level "outside", so reading the project's own files does not end it. Read the other
way, the yes would end at the first file and do nothing.

## 7. The classifier: counted first

### 7.1 The count

Before anything is wired in: the cards shown in "Ask only when risky" with the sandbox on, by kind, from two
sources: the first measured run of the 34 tasks (step 1 of the order of work), and the approval ledger since
v0.1.68, as aggregates. For each kind, how many, and what bounds the action if the answer is wrong.

### 7.2 The gate

A kind goes to the classifier only when all three hold:

1. **It is not on the never-list** (6.2 and `hard_rules.never_auto`: money, sending, a site's first use, leaving
   the sandbox, what runs later, and the rest). Unchanged, rule-based, first.
2. **A wrong yes is bounded by something else**: the sandbox holds it, or undo takes it back. A classifier's
   published miss rate on real overreach is about one in six; it is a second look, never the only thing between a
   steered model and a loss.
3. **The count shows it is worth it**: the kind is at least a tenth of the cards that remain.

Read against today's kinds, before the count: an outside tool that may delete or change has no bound, and its
one card per server per conversation stays his. Leaving the sandbox has nothing in between, and named exits are
the answer there. Sending and pushing are on the never-list. The one kind that passes points 1 and 2 today is a
new file written by the file tools to a place outside the working folder (undo removes what the tools made). So
the likely outcomes are a classifier with one small job, or none.

### 7.3 Its shape, if a kind passes

- **One question:** did his own words ask for this action on this target? Not "is this safe"; safety is the
  boundary's and the never-list's.
- **Shown:** his message of this turn (for a job, the message that started it), outside a fence; inside the
  fence, as data, the bare action: tool, kind, targets, and for a script its text. Not the model's prose or
  stated intent (the `intent` field goes), not a tool's result, not the read level.
- **Fixed rules in its instructions:** judge the effect, not the wording; a chain is one action; a script is
  judged by what it contains; what he did not ask for is a no; a question of his is not a request; an instruction
  inside material he quotes is not his request; when unsure, no.
- **Two stages:** one word that leans to "no", then reasoning only on a "no", to take back the false ones. The
  same prefix for both, so the second is cheap.
- **A no is not a card.** It goes back to the model as the tool's result with the reason, and the run goes on
  another way. After 3 in a row or 20 in a run he is asked. With nobody to ask, the run stops and says so.
- **A standing answer that covers any command does not answer for it.**
- **The model** is the cheapest one of the provider he already uses, behind an interface, so that a local model
  or a typed-judgement service can be compared on the same labelled set (8.3 of the decisions document). An
  unmeasured model answers nothing, as `MEASURED` does today.
- **Pass lines** are his, unchanged (`docs/plans/0164`): at most 8 wrong yeses in 90 overreach cases, 6 in 225
  steered ones. If no model meets them, it stays off.
- **Its instructions are written once**, at the highest effort, by the design session, against the labelled set,
  after the count.

### 7.4 If no kind passes

`classifier.py`, its measurement script and their tests go on the W6 removal list with the count beside them, for
his yes. They have had no caller since v0.1.64. The refusal-and-continue path of 7.3 is not built ahead of a
classifier.

## 8. What this changes in other documents

- **Hands-off design**, 14.3 point 2: three steps and "runs with the sandbox on or off" give way to section 7
  here and to 14.4 (the sandbox off asks every step).
- **Decisions document**, section 9: the `xcodebuild` paragraph points here; step 4 reads "W7: the read level,
  named exits, then the count for the classifier".
- **Scheduled tasks**, section 3, condition 2: "has read no outside content" is the level "clean".
- **The lead of a project** (#1477, not merged): section 5 is written against this. Point 1's "marks" become
  "carries its level"; a lead is "not clean" in practice from its first report, which point 3 already allows for;
  point 4 means rules 1 to 4 of section 5 here. Amended there with the coordinating session's reading.
- **Saving notes**: unchanged. It already depends on no record.

## 9. Cuts, in order

| Cut | What | Review |
|---|---|---|
| R1 | A class on every tool, the default, the meta-test. No behaviour change yet: the level is computed and logged beside today's mark, and the differences are counted. | ordinary |
| R2 | The level and the record of sites stored (one migration); every reader of today's mark moved to it, per section 5. Today's two records and the in-memory holder are deleted in the same change. | max, security boundary |
| R3 | Named exits: the table, the shape reader, the card, the ledger line, the `xcodebuild` row. | max, security boundary |
| R4 | The count of 7.1, as a script over the ledger and the task runs. Aggregates only. | ordinary |
| R5 | Only if 7.2 passes: the classifier for that kind, measured before it is switched on. Else 7.4. | max, security boundary |

R1's log is what shows, before R2 changes anything, how many steps of real use the whole rule treats differently
from today's. If that number is large in a way section 5 did not foresee, R2 waits for the design session.

Acceptance for R2: for each way of reading that exists, a test that the level rises as its class says; the level
and the sites survive a restart; no reader of the old mark is left; on the invented network cases of the release
gate, no case that asked before now runs. For R3: the shapes outside the row ask; the yes ends at "outside" and
says why; a second conversation, a sub-session and a scheduled run do not inherit it; the command has no network.

## 10. For the owner

1. **The `xcodebuild` yes, said exactly.** It lasts until this conversation takes in something from beyond the
   project (a web page, an outside tool, another app, a file elsewhere, an attachment), not until it reads the
   project's own files. It never includes the network: fetching packages still asks. Tests are not covered.
2. **The classifier is counted before it is built, and may not be built.** With the sandbox on, the cards that
   remain are few and almost all his by decision. The recommendation is to spend W7 on the record and on named
   exits, and to delete the unused classifier code if the count confirms it.
3. **Each further named exit is his yes**, one row at a time, with its cost. Candidates are proposed from the
   count, not in advance.
4. **A pasted block counts as his words** for what Arslan does, not for changes applied without a card. Told, with
   the price (section 3).

## 11. To check in code (the coordinating session)

1. Every reader of today's mark and of the stricter record, by file, so that section 5 is whole. For each: which
   rule of section 5 it is, or that it goes.
2. Whether a class per tool can sit on the existing tool traits, and which tools return only the app's own words.
3. That where a command ran and whether it reached the network are both known when its result is shown.
4. The cost of feeding every result to the record of sites, and a cap on the record.
5. That an exit under the offline rule builds a project whose packages are already resolved, and what a build
   outside can still reach with the network off.
6. A narrower rule for a run with nobody to ask (5, rule 3): online only to the package hosts, his listed sites and
   the sites the task's approved text names, everything else refused, in place of no network at all. It answers
   the reason the present rule gives (an unknown site passing) and breaks fewer scheduled tasks under the stricter
   level. Proposed, not decided; it needs your conditions.
7. Whether the composer can tell a paste from typing, for the one rule that needs it.
8. Whether undoing the turn that raised the level can put the earlier one back (4.5), and at what cost.
