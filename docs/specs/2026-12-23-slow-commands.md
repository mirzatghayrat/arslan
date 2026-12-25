# A slow command does not hold the model (for the builder)

Status: the design session's proposal, 2026-12-23, read against main by the coordinating session the same day. The
owner decided where it goes: the first cut of v0.1.69 after the safety change that leads it. Section 5 is what he
was promised. One change, with a review at the highest effort, because it touches what outlives a call and what
undo knows.

## 1. What went wrong

In a real run the model's first reply held several commands, one of them slow: a survey of a large folder. Arslan
ran them one after another and gave the model nothing back until the slow one's limit was reached; the next slow
one ran until the run's time was nearly gone. The model spoke twice in the whole run, could not change its method
when the first survey proved slow, and had to fill its answer from older reports, which it said.

The model's reply was a sound one. What failed it was the harness, in one thing: how long a command may hold the
model.

## 2. What exists

- A command in the foreground already runs as a task, and at its limit it is moved to the background and keeps
  running. The model is told when it ends, and can read or stop it with the process tool.
- `timeout_s` is therefore, in a chat turn, the time the model waits and not a limit on the command: a moved
  command runs until it ends, is stopped, or Arslan quits.
- Some kinds of command are held until their limit on purpose and never moved: those that carry a permission
  for the length of the call, and a command Arslan cannot read. Each has its own reason in code.
- The process tool has no way to wait: the model can only ask again.
- Undo records what a command changed between its real start and end, but only while its run is still open.

## 3. The rules

1. **A fixed short wait.** A command in the foreground that has not ended after the wait hands control back to
   the model with what it has printed and its handle, and keeps running. The wait is one number for every
   command, measured before it is fixed (start at 30 seconds).
2. **`timeout_s` becomes a limit, where the model gave one.** New: a command that was handed back is stopped, with
   its output kept, at the `timeout_s` the model gave, and so is one started with `run_in_background`. A command
   started without one has no limit, as a moved command has none today, but for the three kinds of rule 3.
3. **Every kind is handed back.** For the kinds that are held today, the permission's life is tied to the command
   and ends with it, and nothing else starts in that conversation while such a command runs. Each reason in code
   is read before its kind is changed. Where one cannot be made safe, that kind gets a hard cap at which it is
   stopped with its output, and section 5 names it. A command Arslan cannot read is to be solved and not capped:
   a long script is what people run.
   As built: there are three such kinds (a command that may change the repository's settings, one that opens an app's
   own folder, and one Arslan cannot read), and each is stopped an hour after its start or at an earlier `timeout_s`;
   the hand-back says so, with the reason. For the first two the hour is the design: what a click opened does not
   outlive the reason for the click. For a command Arslan cannot read it is only the bound it had before, kept because
   it loses nothing, and it is not settled: the first real command of his that dies at that hour, or a run of the
   release gate that shows one, reopens it.
   The first two run alone: nothing else starts beside them, and neither starts while one of the three runs, which is
   said before any card. A command of several kinds goes by the strictest of them. Beside a command Arslan cannot read, other commands (a second one it cannot read too) and the
   file tools start, and nothing else does (`BESIDE_UNREAD` in `server/services/background_tasks.py`, a list of what is
   allowed, so a tool added later is refused until someone has looked at it). The reason for that kind is narrow: it
   reaches every port on this Mac but the ones Arslan had open when it started, so nothing that may make Arslan open
   another starts beside it. A command and a file tool open none. The port of the proxy that commands go online through
   is there before such a command starts, or the command has no network, loopback included. A second command gets a
   token of its own and not a port, and the proxy does not move to another port while one with network runs. What a
   command itself listens on adds nothing: it could always be started first, and the command Arslan cannot read after
   it, or both could be one command.
   The ports Arslan's own process opens, each on 127.0.0.1 only. The rule is kept for each conversation and a port is
   there for the whole Mac, so another conversation may open one meanwhile, as before:
   - the app's own server (`packaging/server_entry.py:667`), there before any command, so closed to each of them. Its
     API and its WebSockets ask for the access token (`server/auth.py:51`);
   - the commands' proxy (`server/services/sandbox_proxy.py:463`). It asks for the token of a running command and serves
     only that command's own processes (`net_policy.owns`);
   - a browser's tunnel, one for each browser (`server/services/browser_proxy.py:414`). It serves only the processes of
     the browser it was opened for (`_from_its_browser`);
   - the callback of a sign-in the user started in Settings or Capabilities (`server/mcp/oauth_loopback.py:97`), open
     for one answer and three minutes at most. The code it takes is of use only with that sign-in's own PKCE secret.
4. **Waiting is one step.** The process tool gets a wait on a handle, itself capped (100 seconds), so that a build the
   model wants to see finish costs one step per cap and never a loop of asking. An end that only a wait saw is told by
   that turn's answer; if the turn ends without one, the end is posted in the conversation once, and wakes no turn.
5. **A slow command is announced.** When a command the model started is still running after a longer mark (two
   minutes), the app tells the model once, in its own words: which command, and that it is still running. A turn is
   also told, once, of a command that ended while it was doing other steps, and to read what it printed before it says
   how it went.
6. **An unfinished command cannot be hidden.** If a reply is written while a command of that turn is still running, or
   after one was stopped by a limit, by the app or by the run's end, the app puts its own line under the reply, from
   stored facts, naming the command. A command that ended by itself, or that the model or the user (on the Background
   page) stopped, gets no line: the message of its end names it, or the model's own wait was told (rule 4). A command
   is on record from its launch, not from its hand-back. When Arslan quits, its commands are stopped with it. After a
   crash, what is still found at the next start is stopped then, and what is no longer found is said to be just that:
   nobody saw it stop, and it may have finished or left something running. Either way the app says so once, in that
   command's conversation, with its handle and how long it had run, and the model reads the same at its next turn
   there; it is never left to find out from a missing handle.
7. **Undo keeps up.** As built: what a turn changed is recorded at the turn's end, and its folders are released then.
   While a command of the turn still runs, its run stays open: an undo meanwhile is refused with the commands named,
   and the sheet offers to stop them first. When the last command ends, the record is amended once, for the paths that
   changed while such a command ran and never for what another run says it wrote; an existing file that is known only
   at that end to be the command's is then put back by default too, and a new file a command made is listed and left,
   as always. After a crash the record of the turn's end stands. A command that is stopped for an undo is told in
   every conversation but the one that is taken back, where it would be a new message about something that is no
   longer there. One rule for a handed-back command and for one started with `run_in_background`.

Not built: running the commands of one reply at the same time. With rule 1, three slow commands cost the model
three waits.

## 4. Tests

- A command that can be moved and runs for minutes hands back at the wait; three of them in one reply cost three
  waits.
- One test for each kind of rule 3: handed back at the wait, or stopped at its named cap; the permission it
  carried is gone when it ends, and nothing ran beside it but what its kind lets start.
- Every tool is allowed beside a command Arslan cannot read or knowingly refused, and one in neither list fails the
  test. Starting a command of any kind, or a file tool, opens no port in Arslan's process.
- A command with `timeout_s` given is stopped at it after a hand-back, with its output; one without is not.
- A wait on a handle returns when the command ends or at its cap, as one step.
- The announcement of rule 5 arrives once. The line of rule 6 is there for a command still running and for one
  stopped by a limit, and absent for one the model stopped.
- A file changed by a command after the reply was written is taken back by undo; undoing a turn whose command is
  still running offers to stop it first.
- What is known of a command in its own call is known of it after a hand-back: where it ran and whether offline,
  that its output holds outside content, that it reached a site. One test compares every place that says it.

## 5. What the owner was promised

Exactly this, and each holds whatever the model does, tested on every change:

- No command holds the model past the wait, and no wait on a handle past its cap.
- A slow command is announced to the model.
- A reply cannot look complete while a command of its turn is unfinished.

**Nothing holds the model longer than two minutes of its own work but the tools on the short list, each with its
bound, and the test that keeps the list from growing.** A command holds it thirty seconds. A tool that waits for his
click is outside this: that time is his, and the loop's clock stands still for it. The list is `HOLDS_LONGER`
(`server/registry/tool_time.py`), with the reason for each entry and what removes it.

It covers what the loop answers itself too, with no tool behind it. Those only read or change what Arslan holds, but
for one, a proposal to add a capability, which is under the same clock and handed back (section 6).

A known fault beside it, on the list for later: a command on another machine is cut at the loop's short default
before its own limit is reached.

**The user's Stop** (added 2026-12-25). It ends what that turn started in the background, handed back or asked for with
`run_in_background`, with no message and no woken turn. A command that listens on a port at that moment stays, because
the user may be using it; where that can't be told, it is ended. One that runs alone (rule 3), `verify` and an
installation always end. What a sub-session of that turn started counts as the turn's, also when the sub-session is
over. What stays wakes no turn when it ends, and a line where the turn stopped says what it is and where to stop it. A
turn's time limit, a quit and a deleted conversation do what they did. Three limits: a Stop in the moment after the
answer, while the turn's record is written, doesn't reach the commands; `/goal pause` isn't such a Stop: it does
what a time limit does; and when a sub-session has sub-sessions of its own, what the turn that sums those up started
isn't ended by the Stop above it.

**Not seen.** After a stop the app says what a command left running. A process that left the command's group is not
seen, and so not named, when its environment cannot be read, which macOS refuses for its own programs, or no longer
carries the command's mark.

The release gate is a measurement on his own Mac and not part of the promise, since the model, its provider and
his machine are in the number: the request of section 1 three times in the beta; each time an answer within ten
minutes, and every figure in it from a command that finished that day. If one of the three fails, the beta is
not released as final. In the same three runs it is counted how often a command died at a limit the model gave it
or at the hour of rule 3, and how often a tool other than a command held the model. What nobody can promise is a
model's single choice; the three rules are there so that a poor one costs a minute and is seen.

## 6. Adding a capability is handed back (for the builder)

A proposal to add a capability waits for his click, and from his yes on it installs, scans, starts and tries a
program. That now runs as a command does: after the same wait the call returns the handle, `process` lists it, reads
it, waits for it and stops it, and its end is told once. What is asked, checked, pinned and recorded is unchanged.

- **What comes before the card** (fetching, locking, the license, the known vulnerabilities) has 100 s, so that time
  is left in the call after it. Past that nothing is asked and nothing is added. A runtime that was being downloaded
  goes on downloading, so the next proposal finds it.
- **Whole or not at all.** The capability is on record as unfinished before anything of it is written, and one last
  commit makes it finished and switches it on. Until then it is off, no switch turns it on, and the model isn't
  offered it. A plugin's parts all wait for the plugin's last commit. A stop, a quit, an error or a deleted
  conversation takes everything away again; after a crash the next start does, before any server starts. Two more ends
  leave something in Capabilities, both as before. A server that went in and didn't pass its trial is there as failed,
  and off. A plugin that went in while the tools of one of its connections changed is there, but stopped, with all its
  parts off, until he looks at it.
- **One of each at a time.** A second proposal for what is being added now, in whatever version, is refused, before
  its card and again after it. Different ones go in side by side.
- **What is said.** The window says "Adding" where it says "Still running" of a command, and its end is the line a
  capability has when it is added in its call. The model is told that it isn't available yet, and the turn's tools
  are read again when it is. An installation is on record from its start, so after a crash it is said whether it was
  added, also of one cut off in its first 30 seconds; a skill cut off that early is told by its handle, without its
  name. The stopped plugin's line tells him which capability it is, that it is off, and that it is in Capabilities to
  look at; the model is told that it was added but is off, and why.
