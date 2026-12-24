# Scheduled tasks: changing one, the "/" input, and the bin (for the builder)

Status: the design session's proposal, 2026-12-23, with the owner's decisions of that day marked as his. It is new
function for after v0.1.68. The read fields for the page (`upcoming`, `recent`, `refused`) and the one-time task,
once planned for v0.1.68, come with v0.1.69 (the cut of 2026-12-23). The coordinating session's conditions are
folded in and marked. What exists today is stated from its reading of main and was not run by the design session; a
brief with probes comes before each cut. Section 3 is built after the outside-content marks of W7 are closed, and a
card is asked until then.

## 1. What he gets

- He changes a scheduled task by saying so in the chat. A task he picked himself is changed at once, with one line
  that shows old and new and an Undo. Anything else asks a card that shows old and new.
- Typing "/" in the box opens a short list of commands. Each one has a function behind it.
- Every task that is not running is in the bin, with the reason and the date it will be deleted. Putting it back
  is one click.

## 2. Changing a task from the chat: the card

A change to a task is asked on a card that shows the old and the new side by side, always, except under section 3.

1. Where nobody is there to ask (a scheduled run, a background job), a change to a task is refused.
2. "For the rest of this conversation" does not answer such a card once the conversation has read outside content.
3. The model proposes no change that he did not ask for.
4. An edit never clears a task's outside mark.
5. Pausing asks no card anywhere. Resuming through the chat, and putting back from the bin through the chat, ask
   no card unless the task changed since he last saw it or the conversation has read outside content: a resumed
   task starts work by itself later. His own click on the page asks nothing in either case.
6. A one-time task is made like any other.

(All six are the coordinating session's.)

## 3. A task he picked himself: applied at once, with Undo (owner, 2026-12-23)

He chose "applied at once, can be undone" over a card, for the case where the app can check that the request is
his. All of these hold, or the card of section 2 is asked:

1. His message carries that task's chip, set by the composer when he picks the task.
2. The conversation has read no outside content up to the moment the change is applied. The mark is read then,
   not when the turn began. In the terms of `2026-12-23-read-record-and-sandbox-shape.md` the conversation is
   "clean": a file of his own folder counts too.
3. His message holds no pasted block and no attachment. Whether the composer can tell a paste from typing is
   checked before the build; if it cannot, this section is not built.
4. The change is to what the task does or when it runs. Where its result goes, its folder and its permissions
   always ask a card.
5. One chip allows one change to one task in one turn.
6. The chip hands over the task's fields, never its history or its results.
7. It never switches a paused task on, never touches the heartbeat, and keeps the floor of fifteen minutes between
   runs and the limit of ten tasks.
8. For two minutes after such a change the task does not start. A run that is already going keeps the old text.
9. The line in the chat is written by the app from the stored revision, not by the model. Undo is on the line and
   in the task's history.

(1, 4 and 5 are the design session's; the rest are the coordinating session's conditions.)

Why a chip and not the model's reading of his words: in a conversation with no outside content the model still
has earlier turns, notes, files and the task's own text in front of it. The chip is the one thing only he can
have put there.

## 4. The "/" input (owner asked for it; commands in English)

1. A command exists only where a function exists behind it. The list: his skills by name; `/schedule`;
   `/remember`; `/watch`; and `/plan` only if it maps to a mode Arslan already has.
2. `/remember` saves only what he typed after it. It never saves a pasted block, refuses credentials, and follows
   the switch for sensitive things.
3. `/watch` uses the watches that exist. Where a watch's findings are shown is open (section 8).
4. A picked item travels as a reference, a kind and an id, not as text. Only the composer makes one. The same
   characters in pasted content, in a tool's result, in a scheduled run or from the phone are text and start
   nothing. The Bridge's frames do not change.
5. The server checks the id. Picking a skill is no approval of anything the skill then asks.
6. A skill picked this way is a sure match for the routines of the memory design (#1471, in review): no guess
   and no clause in the reply.

## 5. The bin (owner, 2026-12-23)

His two decisions: a task that stopped by itself goes into the bin, and a task he pauses himself goes there too.
So the list holds running tasks only.

1. In the bin: paused by him, stopped by itself, deleted, and a one-time task that has run.
2. Pausing is moving to the bin, with the date. The pause control and the answer in the chat both say the date it
   will be deleted: "Paused. It's in the bin and is deleted on <date> unless you put it back."
3. Each row says why it is there.
4. Putting back resumes at the next regular time. Nothing is caught up. A task that stopped by itself starts again
   with its count of failures at zero.
5. A task that has no future time, or whose conversation was deleted, comes back asking for what is missing. For a
   one-time task that has run, its chip is put into the box with "When?".
6. The bin is cleared after thirty days. The task and its list of runs go; its conversations and results stay,
   and the bin says so.
7. "Delete now" is the only immediate delete.
8. Tasks that were already paused or stopped at the update count their thirty days from the update.
9. The heartbeat is never in the bin.

## 6. A task that stops by itself

No new channel. Today he is told by a notification on the Mac, a message in the task's conversation, an entry in
the timeline, a suggestion, and "needs you" on the progress page. The red dot on the rail means only that something
waits for him, so it is not used for this. The message in the conversation is written in Chinese in the code today
and goes into the translation files with this work.

## 7. Cuts, in order

| Cut | What | Review |
|---|---|---|
| S1 | The bin: states, dates, put back, clearing after thirty days (5), and the words of 6 | ordinary |
| S2 | The change card with old and new, and the six rules of 2 | max, second read |
| S3 | The "/" list and references from the composer (4.1, 4.4, 4.5), with `/schedule` and skills | max, second read |
| S4 | `/remember` (4.2) | max, second read |
| S5 | The at-once change with Undo (3), after W7's marks and the paste check | max, second read |
| S6 | `/watch` and `/plan`, once section 8's two points are settled | ordinary |

Each cut is one PR with its completion evidence. S1 touches no boundary and can go first. Its clearing deletes
tasks for good without a click, so its brief names two tests: a clock set forward does not clear early (the date
is counted from the stored day and checked again at a start), and a task put back a moment before the clearing
survives.

## 8. Open, and what the code says

Read from main by the coordinating session; nothing was run.

1. **Paste.** The composer has a paste handler already, so the window can tell a paste from typing. It sends plain
   text with no mark today. The server would have to take the window's word, and the mark has to survive a draft,
   an edit of the pasted text, and text dropped in with the mouse. Possible, not there; it is part of S4 and S5.
2. **Where a watch's findings are shown.** Not read. The watches are a table of their own, checked by code without
   a model.
3. **`/plan`.** A permission mode of that name exists and is set per conversation by the window, so the command
   maps to it.
4. **Revisions.** There are none: a task's row is overwritten and holds one name, one prompt and one schedule. The
   line with old and new, Undo and a history need a table of their own with a migration, in S2. The two-minute hold
   of 3.8 needs a field too: moving the next run's time is not enough, since "run now" goes past it.
5. A task's outside mark is set and never cleared in the code today, so rule 4 of section 2 describes what is.
