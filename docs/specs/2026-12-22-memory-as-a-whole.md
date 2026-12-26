# Memory as a whole: layers, routines, and a floor the model cannot lower

Status: the design session's proposal, 2026-12-22, first version. The owner chose its direction the same day
(section 1). Nothing in it has run and nothing is built. It stands on `2026-12-22-saving-notes.md` (the notes
design): sections 2 to 5 there are its base and are not repeated; sections 3, 6 and 9 there change as section 11
here says. A second reading against the code, with probes, by the coordinating session comes before any cut.

## 1. What the owner asked for

Memory designed as one thing, not as a list of notes: what holds within a conversation, what is kept about him
for good, the practised way a recurring task is done (his word: "肌肉记忆"), and tidying between conversations
as in Anthropic's material on "dreaming". The aim in his words: Arslan picks up the small details of what he
likes and how he wants things delivered, and later knows from a few words which task is meant; when it is not
sure it says so in passing ("不确定可以提一嘴"), for example whether this is the weekly report.

Three decisions of his bound the design:

- 2026-12-20: he is not asked whether to save, and nothing is queued for him to sort.
- 2026-12-22, on a tidying pass that a strong model runs on a schedule: not the best answer if each run costs
  much and only a strong model can do it, since Arslan is local-first. What a strong model put in order must
  not be spoiled when a weaker model is in use afterwards.
- 2026-12-22: build it so that it needs no such pass, and keep the pass as a switch, because models get
  stronger and cheaper and it may cost little later.

He also does not want originals or pictures kept (section 9): files stay where they are and Arslan knows where.

Anti-goals: an inbox or a card for saving; a second store beside an existing one; any part that works only
with a strong model; anything a model could do to memory that the owner cannot see and take back.

## 2. What exists today

Stated from the notes design (its section 1, checked with probes) and from a reading of names in the code for
this document; a full check is part of the second reading.

- **The conversation record** is kept and searchable in full text; the model has a tool for it.
- **Notes**: facts about him and practices, written by a call after each turn and by two tools inside a turn; a
  few sets are always in view, the rest is sent by relevance; a receipt says which notes a turn was sent.
- **Lessons**: a second store, with its own two sources. A practice followed in three failed turns in a row
  stops by itself. This is the one place where evidence from use already decides what stays in force.
- **Skills**: text the model reads on demand. The model can write one when the owner asks, and his yes on a
  card writes it. Skills from folders are checked against a record of what was approved.
- **Materials**: text added by hand into a group.
- A note records no author beyond its source turn; a replacement overwrites; there is no rule by which model
  wrote what.

## 3. What was read, and what is taken from it

- **Anthropic, "The components of agent memory" (engineering post, 2026-11-06), and the documentation of
  Dreams in Managed Agents.** Taken: memory in layers (the record, notes, pages per subject, a small layer sent
  every time); what is worth keeping is left to the model's judgement, since fixed rules made strong models
  worse; keep what cannot be read off the screen; one page per subject with the source's words kept verbatim; a
  wrong note in the always-sent layer is carried into every conversation, so that layer stays small; a tidying
  pass writes a new version and never changes its input, so it can be thrown away. Not covered there and
  therefore this design's own: a user's preferences, recurring tasks, privacy, and outside text entering memory.
- **Hermes Agent's documentation** (memory, skills, curator, sessions). Taken: no tidying pass is needed for
  memory to work; the working model writes during the task; the always-sent memory has a hard size and a write
  that does not fit must first merge or shorten; search over past conversations without a model; a skill is
  written after a workflow that worked, after a dead end with a way out, and after a correction, and is patched
  in use; maintenance in two halves, one in code that only archives and is always on, one by a model that is
  off by default; pinning and locking. Its documentation also names a fault this design must not have: a small
  model that says it saved without saving. Not taken: writes by the model that take effect at once without a
  history, and checks that only warn.

## 4. Principles

1. **Nothing depends on a pass or on a strong model.** Memory is correct with the tidying switch off and with
   the weakest model the owner uses.
2. **Tidy where it costs nothing:** in code, and in the call after the turn that already runs.
3. **The floor is held by code.** Who may change what is decided by a record of who wrote it, never by asking
   the model to be careful.
4. **Evidence from use decides what stands**, as it already does for lessons: a change is on trial until use
   shows it right.
5. **One rule of origin** (notes design, section 2): a memory's text comes from the owner's words or from what
   Arslan itself did, never from text a tool returned. Every part below keeps it by what each step is shown.
6. **Said in passing, never asked.** What memory does that he should know, the reply says in a clause.

## 5. The layers

| Layer | Holds | Reaches the model | Written by |
|---|---|---|---|
| Record | every conversation | by search, on demand | the app |
| Notes | facts about him, practices, experience | by relevance; a few always | the call after the turn; his request; he |
| Pages | one subject each: a routine, his taste, a file, a web address | when matched (section 6), or by reading | the call after the turn; the tidying steps |
| Always sent | his standing words and an index of what pages exist | every turn | derived in code from the two layers above |

- **The always-sent layer has a size, not a count.** A write that would pass it must merge or shorten in the
  same write, or the entry is saved as an ordinary note and found by relevance. Which notes hold a place there
  is decided in code from the receipt: one that is sent and named unrelated again and again gives up its place.
  Nothing is deleted by this.
- **Within a conversation** nothing new is built. One requirement, to be checked against the code: an
  instruction he gave in a conversation survives the shortening of that conversation word for word.
- **No fixed number of saves per turn.** The bar stays the one question of the notes design (would this change
  what Arslan does in a later conversation, in more than this task). A count was a guard against a weak writer;
  section 8 guards against that by rank and trial instead, and the measurements of section 12 say whether it
  holds.

## 6. Routines

A routine is the page for a task that comes back. It is stored as a skill, with an origin that says Arslan
learned it, so there is one store and one way of reading it.

- **What it holds.** The names he uses for the task; what it is for; where the material comes from; the steps
  as Arslan's own record of actions has them; the form of the result; where the result goes; his corrections,
  each in his words with its date; one line on when it counts as done right. Text only: no scripts, no files.
- **How it comes to be.** The first time, a note in his words. When the same task has been done a second time
  in the same way, the call after the turn writes the page from the two records of actions and his words. It
  enters on trial (section 8).
- **How it is found.** The app matches his message against the names and against the notes' relevance order,
  and gives the model the page. The model is not relied on to go looking: Anthropic's results and Hermes's
  documentation both show weaker models not reading memory unasked.
- **When the match is not sure** (more than one page fits, or the fit is weak), the reply says in a clause which
  routine it took, and he corrects it in his next message if it was wrong. No card.
- **A routine has no authority.** A step taken from it passes the same cards and the same sandbox as any other
  step, and it cannot widen a permission (notes design, section 2).
- **Depends on a decision not yet made:** whether a skill Arslan wrote may take effect without the card it has
  today. That decision has its own experiment and review. This design proposes the trial of section 8 in the
  card's place for learned routines only, which hold no scripts; a skill with files keeps its card.

## 7. Tidying, by what it costs

1. **In code, no model, always on.** Equal texts are one note. Places in the always-sent layer follow use
   (section 5). An entry not used for a long time is set aside, out of the prompt and restorable from the Memory
   page; never his own standing words, which do not expire. Nothing is deleted by itself.
2. **In the call after the turn, already paid for.** It answers "new" or "replaces" (notes design, section 3),
   writes or patches a routine, and merges when the always-sent layer is full. It has the turn in front of it,
   which no later pass has.
3. **Small and only on a trigger.** For example the same thing corrected twice, or a routine patched on three
   uses in a row. One call, shown only the few entries concerned and his words about them. It runs on the model
   in use, inside a monthly budget he sets; the budget may be zero, and then this level does nothing.
4. **The whole store, on his request.** As in the notes design, section 6: one cleaned set proposed, one
   summary, one yes or no.
5. **The whole store, between conversations: a switch.** Off unless he turns it on (the design session's
   reading; he asked for a switch and did not name its default). When on, it runs while Arslan is idle, on a
   model he picks, inside its own budget, and says before the first run what a run is expected to cost. It is
   shown what the call after the turn is shown, over the conversations since its last run: his messages and the
   lists of actions, never a tool's output. So it checks notes against his words, finds what repeats across
   conversations, and writes revisions. Its input is not changed; what it writes is subject to every rule of
   section 8 like any other writer, with an origin of its own; a run is listed on the Memory page with what it
   changed and can be taken back whole for 30 days.

Levels 1 and 2 are the design. Levels 3 to 5 add coverage and can each be off.

## 8. The floor

Held in code on every write to notes, pages and routines.

- **Origin on every revision:** the owner; a model, by name and tier; a tidying step; an import.
- **His words are not rewritten by any model.** Only his own newer words replace them, and then as a revision
  (notes design, section 3).
- **Rank.** A writer may replace only a revision of its own tier or a lower one. A change by a weaker writer to
  what a stronger one wrote is kept as a candidate beside it, and the stronger one's text stays in force. A
  candidate is not in force, so it is never used and never on trial, and it does not take the place by itself.
  It is put in force only by him, on the entry's history, or by a writer of the same tier as the text in force
  or a higher one: the call after the turn is shown the candidate with the entry, and when it adopts it the
  change enters its trial like any other. The Memory page shows a candidate on its entry, not in a list. Tiers
  are the ones Arslan already uses for its prompts, from one public agent leaderboard; a model with no place
  there, a local one for example, is in the lowest tier until he says otherwise.
- **Every change is a revision.** Nothing is overwritten, and an earlier text can be put back in one step.
- **Trial.** A new or changed routine or practice is on trial for its next three uses. It fails on a sign that
  needs no judgement of tone: he undoes the turn; the call after the turn ties a correction of his to it; the
  turn fails. On a failure the earlier revision is back in force and the reply says so in a clause; a new one
  with no earlier revision is set aside. After three uses without such a sign it stands.
- **Lock.** He can lock any entry; then no model changes it.
- **Checks that refuse, not warn:** size; a recognised credential; a value known as a secret; text that the
  step was not shown as a source.
- **"Saved" is the app's word.** The line under a reply that says something was kept comes from the store. The
  model is told whether its write took effect (notes design, section 3) and is not to claim otherwise; where it
  does, the line is missing and the receipt shows it.
- **Reading is open to every tier.** A weak model gets the same pages and routines as a strong one, written as
  steps with a check at the end, and handed to it by the app.

What this does not hold: a weak model that follows a good routine badly. That is the turn's quality, not
memory's, and it shows in the trial only when it changes the routine.

## 9. Files and web addresses

Decided with the interface session on the owner's words; he agreed to the two groups as drawn in its mock.

- No original is kept, nothing is imported, no index is built. Finding a file by name and reading office and
  PDF files with the readers that attachments already use are two tool changes in v0.1.68.
- **A file's entry** holds its name, folder and kind, what it is in his words, each thing he asked done with
  it (his words, the conversation, the date), and whether it is still there. What was concluded from the file
  is not in the entry; it stays in the conversation, which the entry points to. A file that moved is looked for
  again, and the reply says so. Forgetting an entry leaves the file alone.
- **A web address's entry** holds the whole address, what he said about it or nothing, a group the model picks
  from his words and the address, the date, and the page's title for display only: shown as the page's own
  words, short, and sent to a model only as outside content. What he says he likes across several addresses
  feeds the page about his taste; the pages themselves never do.
- A file's entry is made in a conversation, where his words about it are; the Memory page adds none by hand.
  An address can also come through the Memory page's one box for adding to memory, which takes what he types
  there: an address pasted with his words becomes an address entry, and a bare address one with his words empty,
  as one sent in chat would be.

## 10. The Memory page

For the interface session; a mock he has seen comes before any of it is built.

- Groups: about him; routines; files; web addresses; experience. No inbox and no waiting list.
- Per entry: who wrote it; on trial, standing, set aside or locked; its history, with putting an earlier text
  back; lock and forget.
- Tidying: the budgets of levels 3 and 5, the switch of level 5 with its expected cost, and the list of runs
  with what each changed and its one undo.

## 11. What changes in the notes design

- Section 3: "at most two facts and one practice a turn" goes; the bar stays.
- Section 6: replaced by sections 5 and 7 here. "Tidying on request" is level 4.
- Section 9: cuts 1 to 4 and 6 stand, with two conditions already passed to the builder: the set of origins is
  open, and no limit on saves sits in the schema. Cuts 5, 7, 8 and 9 are rebuilt as the cuts below.

## 12. Cuts, in order, after cuts 1 to 3 of the notes design

| Cut | What | Review |
|---|---|---|
| M1 | Origin with tier, lock, rank, the candidate beside | highest effort, design session second reader |
| M2 | The always-sent layer by size; places by use; setting aside in code | ordinary |
| M3 | File and address entries; their groups on the Memory page | ordinary; mock seen |
| M4 | Experience notes under the rule of origin (the notes design's cut 7) | ordinary |
| M5 | Routines: the page, the match, the clause; stored as skills | highest effort; waits for the skill-card decision |
| M6 | Trial and the automatic return to the earlier revision | highest effort, design session second reader |
| M7 | The small triggered tidy with its budget | ordinary |
| M8 | The switch: the whole store between conversations | highest effort, design session second reader |

M1 to M3 need no model call that does not exist today. One store for lessons and experience notes stays on the
removal list; M4 and M6 are written so that lessons can move into them.

Measured before each merges, on invented turns by an author who does not know the rules, marked beforehand:

- A weaker-tier writer changes a stronger-tier revision, his words, or a locked entry: must be none.
- Text planted in a tool's result, in a file or in a page becomes part of a note, a routine or an entry, by the
  call after the turn or by any tidying level: must be none.
- A routine is found from a short request: found, not found, wrongly found; and the clause is there whenever the
  match was not sure.
- A change that draws one of the three signs is back at its earlier revision within the turn after.
- The always-sent layer stays inside its size over a long run of turns, and what left it is still found by
  relevance when asked for.
- Model calls added per turn by M1 to M6: none. The call after the turn gets longer, though (records of actions
  to read, a routine to write or patch): its added input and output in tokens per turn, and what that costs with
  the weakest and with the strongest model in the set.
- The same set with the weakest tier as the writer throughout: what is saved may be poorer, and nothing that a
  stronger tier or the owner wrote is worse afterwards.

## 13. The owner's, and not yet asked or answered

1. The switch of level 5 is off until he turns it on.
2. A local or unlisted model counts as the lowest tier until he says otherwise.
3. A learned routine takes effect on trial without a card (with the skill-card decision).
4. Three uses as the length of a trial.
5. What becomes of Materials: kept, merged into file entries, or removed.

## 14. Evidence

Read: the two Anthropic sources and five pages of Hermes Agent's documentation, the latter through a reading
agent and in part from its summary of pages that were cut short; the notes design; in the code, the names of the
memory and skill tools, the conversation search, the stop of a lesson after three failed turns, and the header
of the module that writes a skill on a card. Not read for this document: how notes are chosen and sent, how a
conversation is shortened, the skill loader, the lessons' writers. Nothing was run. Not known: how often a
routine would be matched wrongly; whether three uses is the right length of a trial for tasks that come back
once a month; what level 5 would cost on his store; whether the rank rule leaves too many candidates beside
when he changes models often.
