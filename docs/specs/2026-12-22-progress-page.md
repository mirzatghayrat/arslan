# The progress page (W9, first piece)

Date: 2026-12-22. Written by the design session. The owner saw six mocks and agreed to the last one on 2026-12-22
and said it can be built. It fills in 8.5 and 8.12 of `docs/specs/2026-12-22-0167-results-0168-decisions.md`.
The mock is a static page with made-up data and stays outside the repository; the builder implements in the existing
components and does not paste its code.

Statements about what is stored today come from the coordinating session's survey of 2026-12-22 and are marked
"reported". The design session ran nothing.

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
  The block is absent when nothing waits. A waiting run appears here and not in the list below.
- **The range, 7 or 30 days.** One column per day, one small square per task, stacked. A done task is neutral grey,
  a stopped one hatched, a failed one red, a waiting one the accent colour, a running one an outline. A day without
  tasks shows a short baseline. In the 30-day range only Mondays and today are labelled. Beside it: the number of
  tasks, how many stopped and failed, the summed cost, and how many runs have no known price. No success percentage.
- **The tasks, by day.** Today and yesterday row by row: the status square, the title, for a stopped or failed run
  its reason in a few words, the duration, the cost or "price unknown". A running task shows the time so far and no
  cost. A scheduled run carries a small tag. Older tasks are folded: in the 7-day range as one line with their count,
  in the 30-day range one line per week (Monday to Sunday) with its count, its stopped and failed counts and its cost.
  Opening a folded line shows its rows in place.
- A run started by another run (a sub-session) is not a row. It is counted and costed inside the run that started
  it, once, so that the totals equal what the list shows.

A click on a square or a row opens that task's detail.

### 2.2 One task

- **Head.** The title; one sentence with the outcome, the start, the duration and the cost; for a stopped or failed
  run the reason.
- **Where the time went.** One thin bar for the whole run: working time, time waiting for an answer (hatched),
  failed steps (red marks). Under it one line with the two totals. If the positions of the marks cannot be had from
  the record, the bar is left out and the line stays.
- **What it made.** The run's artifacts, each with a button that opens it as the conversation does today. Absent
  when there are none.
- **What it changed on your computer.** Four counts: files created, files changed, items moved to the Trash,
  commands run outside the sandbox. Each count opens its list. One button opens the existing undo sheet for this
  turn; the page adds no undo logic of its own. One line says until when the copies are kept and what does not come
  back. Where the copies have expired the button is absent and the line says since when.
- **Moments worth knowing.** A short vertical timeline, in order, of only these: the start; each card it showed,
  with the answer chosen; each failed step, consecutive failures of one kind as one entry, with what happened next;
  each sub-session it started, with its step count and outcome; each memory write, with the note's first line; each
  move to the Trash; the end. Everything else is not a moment.
- **All steps and usage**, folded: the step list as today, the model, the input and output tokens. Input tokens are
  shown whole.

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

To confirm before building, by reading the code: that an artifact can be tied to its run; that a step's time is
enough to place a mark on the bar and a moment on the timeline; that the list can be had for 30 days without a
migration.

## 4. Look

One panel, hairlines, neutral greys in light and in dark. Colour only for exceptions: the accent for waiting, red for
failed, hatching for stopped. No tinted icon badges, no cards inside cards, no shadows. The system typeface with
tabular figures. Use the semantic colour variables that `web/src/index.css` already defines; add no second palette.
All texts in the six languages of the web locales.

## 5. Cuts and who builds what

By the owner's decision of 2026-12-22 a separate session works on the interface and owns the front end; the
coordinating session keeps the server, the reviews and the releases.

1. Server: one read path that returns the list for a range and one run's detail from the records of section 3. No
   new stored data. Coordinating session.
2. Web: the list. Interface session.
3. Web: one task. Interface session.

Each is its own change. The pieces of the old page that this one replaces (the run replay, the vitals endpoint, the
chart fallback for the old backend, the repeated lists, the triple "needs you") go on the W6 removal list for the
owner and are not deleted here.

## 6. Evidence for this document

- Verified: the owner saw the final mock, in both ranges and both colour schemes, and agreed to it.
- Covered: structure, content, the rule for each part, the look.
- Not covered: the design session did not read the code behind section 3; the three points to confirm are open. The
  running state and the empty state were described, not drawn.
- Remaining risk: "what it made" may list more files than the owner thinks of as the result; if so the rule becomes
  "the artifacts the final answer names".
