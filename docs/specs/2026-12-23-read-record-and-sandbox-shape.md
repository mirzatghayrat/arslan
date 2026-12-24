# What Arslan asks about: what a conversation has read, and the shape of the sandbox (W7, for the builder)

Status: the design session's proposal, 2026-12-23, third version of the same day. It is W7 of
`2026-12-19-hands-off-design.md` and replaces point 2 of that document's section 14.3. Two earlier versions are in
this branch's history and are withdrawn: a table of allowed commands per tool (the owner rejected it: a general
agent needs a general answer, and a table per tool ages badly), and one path out of the sandbox with a model as
judge (the coordinating session read the profile that a command runs under outside and found that it was built
for a step he clicked himself and does not bound one he did not). This version is written from two counts over
the owner's stored runs and one test at the kernel, all made by the coordinating session. Their figures are his
data and are not in this text; what they showed is stated in words. Where the released version is uneven, the text
gives the effect and the fix and no more. Section 9 is the owner's.

## 1. What he gets

- **Fewer cards for leaving the sandbox, for any model**, because the things that sent commands out are opened
  inside for every program. No list of tools, no model that has to be trusted, no new way out.
- **No card that cannot help.** Where letting a command out would not make it work, no card is shown; the model
  is told what works instead.
- **One answer to "has Arslan read something I did not write?"**, used by every rule that needs it, kept with the
  conversation and still there after a restart. Counted over his runs, it adds next to no cards.
- **Nothing here has to be rewritten when models improve.** It is all boundary. A model as judge is put off until
  a count after these changes asks for one (section 7).

## 2. What the counts showed

Three kinds of rule can stand in an agent's way. A boundary the kernel keeps: it does not age. A short list of
things only he decides (money, sending in his name): the same. And a rule written because the model's judgement
was not trusted: that kind ages. The first two versions of this document tried to replace a rule of the third
kind ("a command outside the sandbox asks every time") with something cleverer. The counts say the cards come
from somewhere else: the boundary has the wrong shape in a few places.

- **Most cards for leaving the sandbox have a handful of causes**, and none of them is a secret or a personal
  file: asking what is running on the Mac; a headless browser; the network from a command or a script; and
  compiling Swift, which was opened inside in v0.1.67.
- **Published figures say people answer yes to nearly every approval card.** A card that is always answered yes
  protects nothing and costs minutes.
- **For one cause the yes bought nothing:** the command failed outside as well, because the outer profile refuses
  the same thing.
- **The stricter record of what was read adds next to no cards** on his runs, under any of the rules that read it.
- **The rule "network off" for a command outside** gets a safety change of its own ahead of the rest (6.4).
- **The special `xcodebuild` yes of 2026-12-23 answered a probe, not use.** It is not built (section 9).

So W7 is two things: the record (sections 3 to 5), and the shape of the sandbox (section 6).

## 3. Three origins of text

Everything the model is shown in a conversation has one of three origins.

1. **His.** What he typed or sent himself in this conversation, and what the composer or a click of his put there
   (a task's chip, a choice on a card).
2. **The app's own.** Text the app writes from stored fields and fixed strings: an outcome word, a count, the line
   in the chat that reports a change.
3. **Data.** Everything else: what any tool returns, an attachment's content, a folder's rules file, another
   conversation's text, a report, a summary made from any of these.

Two rules hold for all data, with no record needed:

- **Data is never an instruction.** It is framed as data when shown to the model (exists).
- **No note is made from data** (the notes design, `2026-12-22-saving-notes.md`, section 2, by what each saving
  step is shown).

A pasted block in his message is his message. He chose to send it, the app cannot tell today whether he wrote it,
and treating it as data would make Arslan refuse what he asked for by pasting. The price is known and published:
an instruction planted in what a user pastes is followed, and only the limits on files and the network stop it
(section 14.3, point 1 of the hands-off design). One place counts a paste differently: a change applied at once
without a card needs typed words (the scheduled-tasks design, section 3, condition 3).

## 4. The record of what was read

### 4.1 Clean or not

A conversation is **clean** while the model has been shown only his words and the app's own. Once it has been
shown data it is **not clean**, and stays so. "Has read outside content", wherever another design says it, means
not clean. A file of his own working folder counts: anyone can have written what is in it, and telling his files
from a stranger's by where they lie cannot be made whole (a command can read more than its folder).

### 4.2 What sets it

Every tool call sets it when its result is shown to the model, unless the tool declares that its result is the
app's own words only (a saved-note acknowledgement, the plan, which choice he clicked). That is a short reviewed
list. A tool that declares nothing sets the record, and a test fails for a tool that declares nothing, as the
meta-test for card kinds does today. Also set without a tool call: an attachment, a folder's rules file, and
anything handed in that carries the record (4.4).

### 4.3 Stored

The record is stored with the conversation, and with a run that has no conversation of its own (a background job,
a scheduled run). So is the list of sites and addresses that data named (5, rule 1). Both outlive a restart of the
server. The holder a turn keeps today becomes a read of the stored value. One migration.

### 4.4 Handed on

The record follows the text, as today and as the lead design says:

- A brief, a job's goal or a task's text written in a conversation that is not clean starts what it creates as
  not clean.
- A report, a job's result and a summary carry the record of what they were made from. Reading one sets it.
- The app's own part of a report (the outcome word, counts, pass or fail, cost) carries none.
- Notes sent with a turn set nothing: a note is made from his words or from Arslan's own actions (section 3).

### 4.5 What does not clear it

Nothing. Not "Erase details" (the model's replies written after the read remain), not a summary, not time. A new
conversation is clean.

## 5. What the record changes: the whole list

Every rule that reads the record is here. A reader found in code that is not here is either added to this list by
the design session or removed (section 10, point 1, is the list). In a conversation that is not clean:

1. **A site or address that data named asks a card on first contact** in this conversation, and a bare address
   counts as named. Exists (the proxy's judgement). The fix: every result that sets the record feeds the list of
   sites, and the list is stored.
2. **A command outside the sandbox that reaches the network asks for the network, this time only.** Exists. An
   answer given earlier does not count. A command outside that names no network runs with the network off (6.4).
3. **With nobody to ask** (a scheduled run), commands lose the network. Exists.
4. **A change that is applied at once because the request is checkably his** falls back to its card. The first
   user is the scheduled-tasks design, section 3, condition 2.
5. **What is handed on carries the record** (4.4).

Not on the list, on purpose: a write inside the working folder, a command inside the sandbox, any read, the list
of 6.2 in the hands-off design, and what a lead may do with its own sessions (the lead design, section 5, point 3).

Readers that exist today and go, each with the change that replaces it:

- **Memory.** Whether a lesson, a note of Arslan's own or an "about you" entry takes effect at once or waits for
  his OK reads the mark today. With a record that stays, all of these would wait for good in any conversation that
  has opened a file. The notes design removes these readers (its cuts 1 to 3), so the stored record is built
  after them and never before.
- **The line on the skill card.** Goes with learning without a click (8.3 of the decisions document).
- **How a stored turn's tool results are framed.** Always as data, whatever the record says.
- **The unused classifier.** Section 7.

A side chat that starts from a conversation that is not clean starts not clean: that is rule 5. Two hand-overs
start as clean by a fixed value today; that is right only while the text handed over is his own, and the brief
checks both.

A working conversation is not clean from its first file. That is intended, and the count over his runs is why it
can be: rules 1 to 3 are the leak paths, where data plus the network is the whole danger, and they hardly ever
fire more often for it. Rule 4 is for a conversation opened to give an order, and a card is its fallback.

## 6. The shape of the sandbox

### 6.1 The rule

A card for leaving the sandbox means one of two things: the step needs something the wall is there to keep, or
the wall is in the way of something harmless. The second is a defect of the wall and is fixed in the wall.

Something is opened inside only when all of this holds:

- **For every program, never by a program's name.** The opening is a thing (a kind of read, a place, a port), not
  a tool.
- **It gives no reach to what the wall keeps:** his secrets, his personal files, another program's files or
  state, a way to hand work to something that runs outside the wall, or the files that make something run later.
- **Measured before and after** with a scratch HOME, data folder and TMPDIR, as in the other probes: what the
  opening lets a hostile command do that it could not do before, and that the tools it is for now work. The
  measurement is in the cut's brief.
- **One at a time,** each its own change with a review at the highest effort, since each moves the boundary.

Where the thing cannot be opened under these conditions, Arslan gives the answer itself (6.2) or the card stays
(6.6). What was measured and refused before stays refused: openings in the per-user temporary folder for a build.

### 6.2 The first openings, from the count

1. **What is running on this Mac.** Not by letting a process lister out: it can show other programs' arguments
   and environment, which hold keys. Arslan answers itself, as a tool, and reads no process's arguments, its own
   commands' included (changed on 2026-12-24 after the review of the cut: no cleaner of command lines catches
   every form of a secret). For every process: the name, the process number, CPU and memory, and which local ports it
   listens on, as far as the server can read them without new rights. For a process a command of this
   conversation started: that it was started here, and the command as the model wrote it, which the conversation
   already holds; for what came from such a process later, only that it descends from it. A process chooses its
   own name, so the answer is data and sets the record. A command inside that asks what is running, by whatever
   program, is told to use it: the note names what was wanted, not a list of programs. Some system reports come
   back shorter inside without an error, which is worse than a refusal because the model cannot know; that is
   looked at in the same cut.
2. **A picture of a page.** A headless browser inside the sandbox if it can be made to
   run under 6.1, which is measured first. If it cannot, the built-in browser takes this job for a local page and a
   file of the working folder, and the model is told so; that is the browser question already on the W6 list,
   decided here by the measurement.

Not opened: a local port for a command that runs with the network off. A command inside that runs online already
reaches local ports (his decision on #1104), and that is enough.

A real build of an Xcode project inside the sandbox is measured in the same round, on a scratch project, because
it is the tool he will use next. So is a local model server: where such a server is started outside, what checks
it tends to follow it out. The probe asks what stops it inside, with the GPU as one candidate and a cache or a
lock written outside the working folder as another. What each is refused is listed and judged under 6.1 like any
other cause. What cannot run inside keeps its card until the recount of 6.6.

Measured (P3, 2026-12-23, scratch projects and a scratch home), and nothing was opened:

- A headless browser does not run inside: it needs services that show the state of other programs, and what a
  smaller build of it needs cannot be written as an opening for every program. A picture of a page stays with
  the built-in browser.
- An Xcode build of a small command-line target ran in both outside rooms. Inside it ran only with its derived
  data put in the working folder; typed the usual way it fails there, and a second small project failed inside
  for a reason that was not looked into. So an Xcode build keeps its card. A Swift package builds inside with
  the two options of #1461; without them it fails, since the build tool's own sandbox cannot nest.
- A local model server runs inside on the processor with no opening. The graphics device is refused, and stays
  refused: hardware is not opened under 6.1.

Not measured: signing with a real identity from the keychain, a simulator that is running, a project of real
size. Those keep their card.

### 6.3 No card that cannot help

Before the card for leaving is shown, one check: would the outer profile refuse the same thing? If so there is no
card. The command's result says what was refused and what works instead. A yes that buys nothing is the most
expensive card there is. The test is known before any card: a program file that carries the setuid bit is refused by
both profiles, and the same file without the bit runs. For other refusals it cannot be told in general, and their
card stays.

Considered and dropped: sending a request to leave back to the model with "try it inside first" when nothing had
failed inside. A model is mostly right when it asks at once, and a forced step would cost more than it saves.

### 6.4 Network off

Rule 2 of section 5 rests on the rule "network off" for a command outside the sandbox. As built in N1:

**What was wrong.** "Network off" closed the command's own connections and nothing else. macOS or another program
could still use the network on its behalf.

**Three rooms.** A command runs in one of them, and its result says which:

1. *Inside the sandbox:* the working folder, the network through the filter or not at all, and local ports as
   SECURITY.md says.
2. *Outside, network off:* an allow list. Files as in room 3, its own processes and terminals, and the few macOS
   services of the rule below. It cannot open an app or a file in one, run `launchctl`, mount a disk or a share,
   drive hardware, or look up any other service of macOS or of another app.
3. *Outside, network on:* what his account can do, as before, and the card says so.

What stays closed in rooms 2 and 3 alike: Apple Events, Arslan's own data with its skills and plugins, the Trash,
and other runs' temporary folders. Without a click on this command's own card also `launchctl` and his other
terminals, and under a stored yes the files that make something run later.

One plain AppleScript or one `shortcuts run` that he approves with a click is a fourth case and has no profile.

**The rule for a service in room 2:** it neither fetches nor starts anything, and that is measured, not read off
its name. Today these are the services a command inside may look up with the network off, and two for room 2
alone: the look-up of an account and the look-up of running processes. Without the first, signed commits and the
user look-up of common runtimes fail, and the way out for the model would be to ask for the network, which is the
wider door. The account look-up returns no address for a host name; a test holds that on both outside floors.
That no question leaves the Mac for one follows from which doors are closed; a Mac bound to a directory server is
the exception, and SECURITY.md lists it under "Not held". The sandbox's own profiles do not get either.

The look-up of running processes shows more than a plain program can read in that room: the command lines of other
users' processes too, and a command line can hold a key. It stays, and SECURITY.md says so in those words, for two
reasons. It is not new: room 3 has it, with the network, and so had this room before. And without it the tools
that find or stop a process by its name fail in every command that runs outside after outside content, and the
model's way out is again the wider door. What is read there has no network to leave by: it goes into a file or
into the command's output, which the model reads, as any file that command may read does. It leaves this room in
a cut of its own (S1, section 8) once Arslan answers what is running itself (6.2, point 1). From then on a
process of his that Arslan did not start is found by its name or its port, not by its arguments, and the tools
that find a process by name get the note that the lister gets.

**A tool that only works through a service that is closed in a room does not start there.** It used to print
nothing, or something false, with no error, and the model passed that on as the answer. The kernel refuses it,
so this holds in a script too, and the command says that it is not permitted. A tool that is right for some of
its uses cannot be refused by its path without taking right answers away; such tools still start and SECURITY.md
lists what each gets wrong. The list stays, and it is closed: no tool is added to it. It is what guarantees that
the tools known to answer falsely do not answer at all. For every other tool, and with no list, the model is told
what a command was refused during its run (cut F1, section 8).

Measured on 2026-12-24 on one Mac: the run's profile carries its own tag in what the kernel reports, and a reader
started before the command has the refusal in hand when the command ends, for each of the five kinds (a file
read, a file write, an outgoing connection, a service look-up, the start of a program). Two commands at once are
told apart by the tag, and the command is not made to wait. The read is not complete: now and then a report
takes another path or is written nowhere, and very many different refusals at once are not all read. So it is a
hint to the model and never a guarantee, and nothing may rest on its silence:

- A result says what was refused. It never says that nothing was.
- No rule, card or count of Arslan's reads it. What holds a command is the profile, as before.
- Where the reader is not there (an account that may not read the system log, a system that answers differently)
  the command runs and ends as today, without the hint.

Not measured, and checked in the first beta that carries it: the read from inside the signed app, and from an
account without administrator rights.

**One card where work is handed over.** `open`, `launchctl` and the simulator's tool do their work through
another program that has the network. After outside content their card for leaving asks for the network in the
same card, and a yes holds for that one run. A stored yes for leaving, or the mode's, is never a yes to the
network; and since `launchctl` is held without a click on its own card, no card for the network comes for it
then. The list of these tools only saves a click and is no wall: a command that is not on it runs with the
network off, fails closed, says so, and asks then. So nothing is added to it for safety.

**Not held:** SECURITY.md lists each case, under "Not held", with what it means for him. This page does not
repeat the list, so that there is one place to keep right.

What works and what stops working in room 2 is kept in one place, SECURITY.md, with the measurement behind it.

### 6.5 A card for leaving can be answered

A card that can't be read is answered by feel, and protects nothing. A card for leaving the sandbox says first, in
plain words written by the app and not by the model, what happens on a yes, and then whether it can be taken back;
the model's reason follows under its own heading, as today. Where it cannot be taken back, the card rests on "no"
and no shortcut answers yes. Where the app cannot read the step, it says exactly that ("this script could not be
read whole"), which is a true sentence for a card. A kind of card for which the app can write no such sentence
should not be asked: it is taken through 6.1, or the step goes back to the model with the reason, so that it
writes the step in a form that can be read. That never ends what he asked for. The look is the interface
session's; this is the rule it keeps.

Cards for a command inside the sandbox lead with the model's reason, by his calibration of 2026-11-07. This
section does not change that; whether the same rule should hold there is a later question for him.

### 6.6 What remains

After 6.2 to 6.4 the card for leaving stays as it is, in the modes that ask it, and so does everything about the
sandbox being switched off (the middle mode asks every step and says why) or unable to start (everything asks).
Then the cards are counted again, by cause, over real use and the first measured run of the 34 tasks. Whatever
single cause leads is taken through 6.1. Only if what remains is many causes with no pattern does the question of
a general way out come back, with these facts on the table:

- a step he did not click would need a ring of its own, designed then;
- a judge can say whether a step is what he asked for, never that it is harmless (`make` says nothing about what
  runs), so only the ring bounds a wrong yes;
- a standing answer for a program that runs other code is a yes to everything.

## 7. The judge: put off

Not built in this round. With the first openings in, too few cards for leaving remain, in too many small kinds,
for a model's judgement to pay for its cost and its misses. `classifier.py` and its measurement script stay as
they are, unused, until the recount of 6.6. Then either a kind of card is found that a judge could take with a
ring to bound it, and it is designed from that count, or the unused code goes on the W6 removal list for his yes.
What was settled for that day, so it is not worked out twice: it answers one question (did his own words ask for
this action), it is shown his words and the bare action and never data or the model's prose, a no goes back to
the model as a result instead of a card, only a measured model answers, and the pass lines are his.

## 8. Cuts

Order: N1, P1 and P2, the measurements of P3, cuts 1 to 3 of the notes design, R1, C1.

| Cut | What | Review |
|---|---|---|
| N1 | Network off outside the sandbox holds the network itself, not only the command's connections (6.4). | max, security boundary |
| R1 | After cuts 1 to 3 of the notes design. The declaration on every tool, the default, the meta-test; the record and the list of sites stored (one migration); every reader of today's mark moved to it or removed, per section 5; the field for how a message came in (section 10, point 5); today's two records and the in-memory holder deleted in the same change. | max, security boundary |
| P1 | What is running, as Arslan's own answer; the note to a command that tries a lister inside (6.2, point 1). | max: it reads other processes |
| P2 | No card where leaving cannot help (6.3). | ordinary |
| S1 | The look-up of running processes leaves the room "outside, network off" (6.4). After P1. SECURITY.md and the test of the allow list change with it. | max, security boundary |
| F1 | What a command was refused (6.4), for the builder below. After N1 is out, and after the first beta of v0.1.69. | max: it changes the text of every profile |
| P3 | The measurement of a headless browser, of an Xcode build and of a local model server, inside; then the opening or the built-in browser, by its result (6.2, point 2). | max if anything is opened |
| C1 | The recount (6.6), as a script over the ledger and the task runs, by cause and by number of conversations, since a few conversations can hold most of the cards. Aggregates only, his data, not on GitHub. | ordinary |

Acceptance for R1: for each way of reading that exists, a test that the record is set; the record and the sites
survive a restart; no reader of the old mark is left; on the invented network cases of the release gate, no case
that asked before now runs. For P1: no argument or environment of any process is ever in the answer, by a test
that plants one in a process the conversation started and in one it did not. For every opening: its measurement,
before and after, in the PR.

### 8.1 F1, for the builder: what a command was refused

One PR. The profile's rules do not change; what the kernel reports for a refusal gets a tag.

1. *The tag.* Every profile a command runs under carries, on its refusing rules, a report message that is new
   for each run and says nothing about the run. One function adds it, where the profile's text is built, and a
   test fails for a profile built without it. The profile's rules are the same text as before, apart from the
   message: a test compares them.
2. *The reader.* Started before the command and stopped when it ends, it reads the system log for that tag, on
   both paths the kernel uses (its own line and the report service's). It lives only while a command runs. A
   command that ended well is not held for it; one that failed is held a quarter of a second at most.
3. *What the model reads.* At most ten refusals in the command's result, each as its kind and its target (a path,
   a service's name, a port, a program), repeats merged with their count as the system gives it; beyond ten, the
   words "and more", with no number. Each is outside content: a path or a name is chosen by whoever wrote the
   command. Nothing is added when nothing was read.
4. *Whether it works here* is tried once at a start: one operation that Arslan knows is refused, under a profile
   of its own with a tag, in a folder of its own. If its line does not arrive, the reader is off until the next
   start and one line in the server's log says so.
5. *What it replaces.* The notes that guess at a refusal from a command's output (`_NOT_STARTED` and its kin) stay
   in this cut, and are compared with the read in the PR: for each, whether the read names the same thing. The
   ones it covers go in the cut after.

Not allowed: reading the stored log after the command (slow for each command, and it reaches back a limited
time); a reader that stays attached while no command runs; any setting of the system's logging;
saying or implying that nothing was refused; a tag that holds the conversation, the run or the command.

Tests, on invented commands under the real profiles: each of the five kinds is named in the result; two commands
at once get their own; a command with three hundred different refusals ends with ten and "and more"; a reader that
cannot start, or dies, changes nothing in the command's result or its time; the tag is new for each run. Measured
in the PR on the builder's Mac: the time and the processor cost added to a short command, and the same from the
packaged app.

Watched in the first beta, as counts only: commands with a refusal named, and of those, how many the model then
ran again another way instead of asking to leave the sandbox.

## 9. For the owner

1. **The special yes for `xcodebuild` is not built.** He rejected rules made for one tool, and it answered a
   probe, not use. A real Xcode build is measured inside the sandbox instead (6.2), and what stops it is fixed
   in the wall where that is safe.
2. **"A command outside the sandbox asks every time" stands.** Nothing here reverses a decision of his. The cards
   go down because fewer commands have to leave.
3. **A pasted block counts as his words** for what Arslan does, not for changes applied without a card. Told, with
   the price (section 3).

## 10. Checked in code (the coordinating session, 2026-12-23)

1. **Readers of today's mark**, by file: the proxy's judgement (`net_policy.py`) for rule 1; the command gate for
   rules 2 and 3; for handing on, the schedule and task tools, the scheduler, background jobs and tasks,
   sub-sessions, the task service, the goal command, the phone's reads and the proactive service; the framing of
   a stored turn's results; memory (lessons, the memory tools, `companion/memory.py`); the skill card. Section 5
   names each as a rule or as going.
2. **The declaration sits on the tool traits that exist**: a tool that leaves the trait out already fails at
   import, and the trait turns into "returns only the app's own words". Candidates: `remember`, `memory_note`,
   `update_plan`, `ask_user_choice`; `memory_note` needs a check per result, since it can answer with stored
   entries. Outside tools have no traits and always set the record.
3. **What is running**: the server already lists processes without a lister (number, parent, short name). CPU,
   memory and ports for his own processes are to be measured the same way.
4. **Which conversation a process belongs to** is known today, also after it detaches.
5. **How a message came in**: the composer sees a paste and sends no mark. Cut R1 builds one field for it, with
   all four values at once: typed, pasted, spoken, and unknown, which counts as pasted. It is stored with the
   message and carried through the queue and through the insertion into a running turn. The voice design
   (`2026-12-23-voice.md`, when merged) uses the same field and adds none.
