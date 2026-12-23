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
   its output kept, at the `timeout_s` the model gave. A command started without one has no limit, as a moved
   command has none today. `run_in_background` keeps its own rule.
3. **Every kind is handed back.** For the kinds that are held today, the permission's life is tied to the command
   and ends with it, and nothing else starts in that conversation while such a command runs. Each reason in code
   is read before its kind is changed. Where one cannot be made safe, that kind gets a hard cap at which it is
   stopped with its output, and section 5 names it. A command Arslan cannot read is to be solved and not capped:
   a long script is what people run.
4. **Waiting is one step.** The process tool gets a wait on a handle, itself capped, so that a build the model
   wants to see finish costs one step per cap and never a loop of asking.
5. **A slow command is announced.** When a command the model started is still running after a longer mark (start
   at two minutes), the app tells the model once, in its own words: which command, and that it is still running.
6. **An unfinished command cannot be hidden.** If a reply is written while a command of that turn is still
   running, or after one was stopped by a limit, by the app or by the run's end, the app puts its own line under
   the reply, from stored facts, naming the command. A command the model stopped itself and replaced gets no line.
7. **Undo keeps up.** The run's record stays open until its commands have ended. For a command that never ends (a
   server), undoing the turn meanwhile offers to stop the command first, then undoes with the record closed at
   that moment. One rule for a handed-back command and for one started with `run_in_background`, unless the brief
   finds a reason against it in how a run's record is finished.

Not built: running the commands of one reply at the same time. With rule 1, three slow commands cost the model
three waits.

## 4. Tests

- A command that can be moved and runs for minutes hands back at the wait; three of them in one reply cost three
  waits.
- One test for each kind of rule 3: handed back at the wait, or stopped at its named cap; the permission it
  carried is gone when it ends, and nothing else ran beside it.
- A command with `timeout_s` given is stopped at it after a hand-back, with its output; one without is not.
- A wait on a handle returns when the command ends or at its cap, as one step.
- The announcement of rule 5 arrives once. The line of rule 6 is there for a command still running and for one
  stopped by a limit, and absent for one the model stopped and replaced.
- A file changed by a command after the reply was written is taken back by undo; undoing a turn whose command is
  still running offers to stop it first.

## 5. What the owner was promised

Exactly this, and each holds whatever the model does, tested on every change:

- No command holds the model past the wait, or past the cap named for its kind.
- A slow command is announced to the model.
- A reply cannot look complete while a command of its turn is unfinished.

The release gate is a measurement on his own Mac and not part of the promise, since the model, its provider and
his machine are in the number: the request of section 1 three times in the beta; each time an answer within ten
minutes, and every figure in it from a command that finished that day. If one of the three fails, the beta is not released as
final. What nobody can promise is a model's single choice; the three rules are there so that a poor one costs a
minute and is seen.
