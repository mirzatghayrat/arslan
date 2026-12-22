# The progress page (W9, first piece)

Date: 2026-12-22. Written by the design session. The owner saw six mocks and agreed to the last one on 2026-12-22
and said it can be built. It fills in 8.5 and 8.12 of `docs/specs/2026-12-22-0167-results-0168-decisions.md`.
The mock is a static page with made-up data and stays outside the repository; the builder implements in the existing
components and does not paste its code.

Statements about what is stored today come from the coordinating session, which read the code for them on
2026-12-22 (reported). The design session ran nothing. The exact fields the server returns are defined with the read
path, in `web/src/api/progress.types.ts`; this file says what the page shows and why.

## 1. What the page is for

The owner is not a programmer. The page exists so that he can leave Arslan to work and still know what happened. It
answers four questions and nothing else:

1. Is anything waiting for me now?
2. Did the recent tasks finish, and if not, why not?
3. What did this task produce?
4. What did it change on my computer, can I take it back, and what did it cost?

It is not a trace viewer. Per-step timing, tokens and model calls are not on the main view.

## 2. Two levels

A list of tasks, and one task's detail. They are never on screen together.

### 2.1 The list

From top to bottom:

- **Waiting for you.** One row per run that waits on a card: the task's title, what it asks in one line, how long
  it has waited, and one button that goes to the conversation at that card. The page never answers a card itself.
  The block is absent when nothing waits. A waiting run appears here and not in the list below. A card that cannot
  be tied to one run (two background jobs of one conversation at once) is listed under the conversation's title.
- **The range, 7 or 30 days.** One column per day, one small square per task, stacked. A done task is neutral grey,
  a stopped one hatched, a failed one red, a waiting one the accent colour, a running one an outline. One that ended
  with nothing recorded of how (below) is drawn without colour and so that it is not taken for done; its look is the
  interface session's. A day without tasks shows a short baseline. In the 30-day range only Mondays and today are
  labelled. Beside it: the number of tasks, how many stopped and failed and, only when not zero, how many ended with
  nothing recorded of how, the summed cost of the tasks whose cost is known, and how many have no known price. No
  success percentage. Under it, only when not zero, one line for calls that belong to no task shown (their amount,
  their number, how many have no known price) and one for side chats, which are not listed.
- **The tasks, by day.** Today and yesterday row by row: the status square, the title, for a stopped or failed run
  its reason in a few words, the duration, the cost or "price unknown". A running task shows the time so far and no
  cost. A scheduled run carries a small tag. Older tasks are folded: in the 7-day range as one line with their count,
  in the 30-day range one line per week (Monday to Sunday) with its count, its stopped and failed counts and its cost.
  Opening a folded line shows its rows in place.
- A run started by another run (a sub-session) is not a row. It is counted and costed inside the run that started
  it, once, so that the totals equal what the list shows. The same holds for the automatic summary after
  sub-sessions end, where it is certain which task it belongs to; otherwise it is a row of its own with a tag, and no
  parent is guessed. What the owner later types into a sub-session is a task of its own.
- **What counts as what.** Stopped: ended by the owner or by a limit, or Arslan quit or crashed while it ran. A
  crash and a quit cannot be told apart, and the reason line says so; such a run has no end time and no duration.
  Failed: it did not finish and nobody chose that. That includes an error of the model's provider (rate limit,
  payment, key, region); the reason line then says it was the provider.
- **Ended, how not recorded.** A fifth outcome, for older records only: a job's attempt from before v0.1.68 on
  whose task something was done afterwards (resumed, changed, cancelled), or one that was at work when a backup now
  in use was made. It is not going any more, and nothing says how it ended. It is never shown as done, as stopped or
  as failed, and it is not an error.
- **The reason line.** The read path gives a code and, where there is one, a detail; the words are the page's. The
  English source, for the interface session to set and translate. The words for `limit`, for `ended` and for the
  hidden texts below are the ones agreed with the interface session on 2026-12-22; where the page and this table
  come to differ, the page's words are brought here, not the other way round:

  | code | words |
  |---|---|
  | `user` | Stopped by you. |
  | `interrupted` | Arslan quit or crashed while it ran. |
  | `limit` | Stopped: it reached its limit (with the limit's name). |
  | `blocked` | Stopped: it could not go on (with the reason's own words where there are any). |
  | `provider` | Failed: the model's provider (with the kind: rate limit, payment, key, region). |
  | `broke_off` | Failed: the answer broke off partway. |
  | `error` | Failed with an error. |
  | state `ended` | Ended. How it ended was not recorded. |

  A task that its own limit ended is stopped by the limit, never "stopped by you", although the clock ends a run by
  cancelling it. Whether a task reads stopped or failed is taken from the first thing that ended its attempt, never
  from what was done to the task later.
  That holds for every kind of run, a chat turn or a sub-session included. A result that passed its check, or
  that the owner accepted, is done also when its run had reached a limit; one that was answered but not yet looked
  at stays stopped by the limit.
- **Cost of a task** is every call the record ties to it: its run, its sub-sessions, its summary, and its helper
  calls (title, memory, judgements). Unknown is shown as unknown, never as zero. A figure may rise for a moment after
  a task is done, since some helper calls run after the end.

A click on a square or a row opens that task's detail.

### 2.2 One task

- **Head.** The title; one sentence with the outcome, the start, the duration and the cost; for a stopped or failed
  run the reason.
- **Where the time went.** One thin bar for the whole run: working time, time waiting for an answer (hatched),
  failed steps (red marks). Under it one line with the two totals. A running, waiting or crashed run has neither bar
  nor totals.
- **What it made.** The run's artifacts, each with a button that opens it as the conversation does today. Absent
  when there are none.
- **What it changed on your computer.** Four counts: files created, files changed, items moved to the Trash,
  commands run outside the sandbox. Each count opens its list. A fifth, files deleted, is shown only when it is not
  zero; its list says for each file whether undo still holds a copy. It is the one count that can mean something is
  gone and is never merged into "changed". A file that merely changed while the task ran is in "changed" and marked
  so, as in the undo sheet. Under the counts, only when not empty, one line: n files were changed or deleted and no
  copy could be made; undo cannot bring them back. Where something is not known (copies gone, a folder not saved)
  the block says so and shows no number for it.
  One button opens the existing undo sheet for this turn; the page adds no undo logic of its own. One line says until
  when the copies are kept at the latest and what does not come back. Where the copies are gone the button is absent
  and the line says so, with the date when it is known.
  The count of commands outside the sandbox is the number that really ran outside it, for whatever reason: by
  permission, or because the sandbox was off. When it was off for any of them, the block says so beside the count. A
  task from before this was recorded that ran any command, and a crashed one, show "not known", never zero and never
  a second number with another meaning. A task with no command step shows zero, which is true. Where the count is
  explained it also says what it leaves out: what a hand-added MCP server or screen control did, since those do not
  run in the command sandbox at all.
- **Moments worth knowing.** A short vertical timeline, in order, of only these: the start; each card it showed,
  as its kind in the owner's words and the command or target it was about, with the answer chosen and how far the
  answer reaches (an answered card's own sentence is not kept); each failed step, consecutive failures of one kind
  as one entry, with what happened next;
  each sub-session it started, with its step count and outcome; each memory write, with the note's first line; each
  move to the Trash; the end. Everything else is not a moment. A text that is not given is shown as hidden with the
  reason, never as blank, on cards, on failed steps and on commands alike. The four reasons and their English
  source: it may hold a secret ("Not shown: it may contain a key or password."); the task's details were erased
  ("Erased."); the task ended without a record of its steps, in a crash say ("No details of this task were
  saved."); an older step that was cut before its result, where an erase cannot be told from none ("Not kept for
  this older task." on a command, a card or a change; "No error text was recorded." on a failed step). The last
  is not an error and is not drawn in colour.
- **All steps and usage**, folded: the step list as today, the model, the input and output tokens, and the helper
  calls' part of the cost. Input tokens are shown whole; for older runs that have no whole figure they are absent,
  not zero.

## 3. What each part reads (reported as stored today)

| Part | Record |
|---|---|
| Status, start, end, reason for stopping | the run and its stop reason |
| Waiting, and time waited | the run's own card and the card waits |
| Cost, or unknown | whole-run tokens and cost |
| What it made | artifacts |
| Files created and changed | changed files of saved folders (kept 7 days or 10 GB) |
| Commands outside the sandbox, cards and answers | the approval ledger (kept 90 days) |
| Moved to the Trash | the per-item record of the delete tool (8.9), once that exists; zero until then |
| Failed steps, sub-sessions, the step list | steps with outcome and time, written when the run ends |
| Memory writes | memory writes |

Not stored and therefore not shown: sites contacted or refused, cached tokens, cost per step, retries, which run
wrote a skill. A run that crashed has no step record: its detail says so in one line and shows what exists. Nothing
parsed out of truncated text is shown as a number.

Confirmed in the code by the coordinating session on 2026-12-22 (reported): an artifact carries its run; a finished
run's steps have a start and an end, and a wait for a card has its exact place; the list for 30 days needs no
migration. Helper calls were recorded without their run until now; a small change of its own fills that in for new
tasks, and older ones stay in the line for calls that belong to no task.

The test that holds the money together: for the same moment on, the tasks, the line for calls of no task and the
side chats sum to what the usage page shows. The page promises nothing about the provider's bill: a call without a
known price stays unknown, and a crash can lose a run's figure. The usage page counts its "7 days" as the last 168
hours and this page as seven local days, so the two can differ by part of the first day; that is left as it is.

Where a command really ran (in the sandbox, outside it by permission, or with the sandbox off) was known only at
the moment it ran and kept in text that is cut and later erased; a card's ledger row says "allowed", not "ran". A
marker on each command step records it from now on, in the same small change as the helper calls, with no migration.

## 4. Look

One panel, hairlines, neutral greys in light and in dark. Colour only for exceptions: the accent for waiting, red for
failed, hatching for stopped. No tinted icon badges, no cards inside cards, no shadows. The system typeface with
tabular figures. Use the semantic colour variables that `web/src/index.css` already defines; add no second palette.
All texts in the six languages of the web locales.

## 5. Cuts and who builds what

By the owner's decision of 2026-12-22 a separate session works on the interface and owns the front end; the
coordinating session keeps the server, the reviews and the releases.

1. Server: one read path that returns the list for a range and one run's detail from the records of section 3,
   and the web hooks and types that carry it. No new stored data. Coordinating session.
2. Server: helper calls record their run, and each command step records where it ran. Its own small change.
   Coordinating session.
3. Web: the list, as presentation on those hooks. Interface session.
4. Web: one task, the same. Interface session.

The interface session writes appearance: styles, layout, markup, motion, texts. Code that fetches or keeps data stays
with the coordinating session, as `docs/sessions.md` records.

Each is its own change. The pieces of the old page that this one replaces (the run replay, the vitals endpoint, the
chart fallback for the old backend, the repeated lists, the triple "needs you") go on the W6 removal list for the
owner and are not deleted here.

## 5a. Brought in line with the read path (2026-12-22)

The read path as built gives the answers in a shape whose sixth version this document now follows: the outcome
"ended", the fourth reason for a hidden text, a reason on failed steps too, and the reason codes above. The
clearest statement of what the page says of each way a task can end is the table in the read path's own test,
which a second test walks through the real repository. Named there and left: a chat turn that stopped because a
note it used was changed reads stopped on the page and failed on the Running card.

## 6. Evidence for this document

- Verified: the owner saw the final mock, in both ranges and both colour schemes, and agreed to it.
- Covered: structure, content, the rule for each part, the look.
- Not covered: the design session did not read the code behind section 3; it read the coordinating session's
  description of what the read path returns. The running state,
  the crashed state and the empty state were described, not drawn.
- Remaining risk: "what it made" may list more files than the owner thinks of as the result; if so the rule becomes
  "the artifacts the final answer names".
