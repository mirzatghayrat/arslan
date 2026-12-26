# The lead of a project (for the builder)

Status: the design session's proposal, 2026-12-23, first version. The direction is the owner's (2026-12-23): a
project has one lead that drives it, starts sessions for its parts and configures them, the model included; he
talks mainly to the lead, can go into any session when he wants to, and what he says there reaches the lead. He
asked for a design, not for a build. Section 2 is the coordinating session's reading of main at 0368755fc; nothing
was run, and a second check with probes comes before the first cut. Everything here is built after v0.1.68 and
after the outside-content marks of W7 are closed, except section 9's first rule, which goes first by itself.

This document replaces one answer the design session gave earlier the same day ("no coordinating conversation in
the first version") and holds the rule for several sessions in one folder, which was owed separately.

## 1. What he gets

- A project has one lead: a conversation of the project that lives as long as the project does.
- The lead splits the work, starts a session for a part, gives it a brief, picks its model, reads what it reports,
  brings its work into the project and decides what comes next. It can give a session it already has a second and a
  third piece of work.
- He talks to the lead. He can open any session and talk to it directly; the lead is told what he said there.
- He sees every session's state, what it reported, what it cost, and every question that waits for him, each named
  with its session.

It is built on the sub-sessions Arslan has, not on a new layer: the lead is a parent conversation that lives long,
and its sessions are its sub-sessions.

## 2. What exists on main

- A sub-session is a real conversation with a parent. The model starts one with a brief of at most 4,000
  characters; every start makes a new one. Nothing lets a parent write again to one it has, though a second job in
  the same conversation would get its history.
- Its folder is its own, inside the workspace under `sub/`; a grandchild's lies inside its parent's. It reads the
  whole workspace, writes only in its own folder, and its commands always run in the sandbox. Its work comes back as
  files in that folder plus a report; the parent merges by hand. There is no worktree or branch for a git
  repository.
- Limits are constants: 4 children for a conversation, 2 for a sub-session, 6 with a running job in one tree, 3
  layers. No measurement stands behind them. An ended child frees its place among the 6, not among the 4, which
  count every child until he deletes it. Nothing limits what a tree spends together.
- A report is an outcome word (done, partial, blocked, stopped, out of budget), the result text cut at 4,000
  characters and the names of at most 50 files written by the file tools. No checks. The parent receives it as
  outside content. The report is held in memory; after a restart the parent is told, and the report is gone.
- What he types in a sub-session works and tells the parent nothing: only a job's end makes a report.
- A child runs on the app's default model, not its parent's. The window can set a model for a sub-session; it
  applies from the next turn.
- A child's card is shown in the parent's conversation, marked as the child's, and decided on the child. "This
  conversation" covers the child only. A waiting card has one answer; a second finds it answered.
- A child is only as open as its parent, read at each step.
- Stopping a parent stops everything under it. Deleting it takes its children along.
- No provider's remaining quota is read. Prices and what was spent are known.
- The records hold tokens and cost per run, every step with its tool, start and duration, and how long each
  answered card waited. A run that is going has no stored steps until it ends.

## 3. The lead and its sessions

1. One lead per project. It is made by his first message on the project page and marked on the conversation. Other
   conversations of the project stay ordinary; they are shown apart from the lead's tree, and the lead knows of them
   what he tells it.
2. **Writing again.** The lead can write to a session of its own that exists. The app checks that the session is
   the caller's own child; the message is stored as a brief, never as the owner's words; a session that is working
   reads it at its next step and is not interrupted.
3. **A brief says four things:** what to achieve, what done looks like, what it may touch, and what to send back.
   The app does not check its prose; the tool's fields ask for the four, and an empty one is refused. Vague briefs
   are where sessions repeat each other's work.
4. **Reports are stored.** A report survives a restart and stays readable from the lead's conversation and from
   the page for as long as the session exists.
5. **Open and closed.** A session is open until the lead or he closes it. Only open sessions count against the
   limits, which stay at their present values until the bench gives a reason to move them. The page shows the count,
   so a full crew is seen and not met as a refusal. A closed session can be read and cannot be written to.
6. **Reported is not checked.** A report is what the session says it did. The page says "reported" until a check
   stands in the record: the acceptance check that a brief's "what done looks like" names, run by the app, with its
   result. Only then it says "checked", with what was checked.
7. **Depth.** A session may start sessions of its own within the present limits. The lead sees them under their
   parent and writes only to its own children.

## 4. What he says in a session

1. When he sends a message in a session of the lead's tree, the server writes one entry into the lead's
   conversation, from the stored message itself: who (him), to which session, when, and his words, whole when short
   and cut with a way to open them when long. The session's retelling is never the source.
2. The entry is his words to that session. To the lead it is a fact about the project: the lead does not work
   against it and plans with it. It is not a request to the lead, and it answers no card and approves nothing,
   wherever a yes is asked.
3. It does not wake the lead. The lead reads it at its next step or with the session's next report.
4. What the session answered is not in the entry; its result reaches the lead as its report.
5. A pasted block or an attachment in his message is named in the entry and not copied into it.

## 5. Outside content

A report is outside content today, and that stays. A lead that lives long would otherwise end up marked nearly
always, so the mark has to be exact and what a marked lead may do has to be written down.

1. **The mark follows the text, both ways.** A session that read outside content marks its report. A brief written
   on a marked turn marks the session it goes to, from its first step. A report of a session that read none, whose
   brief was not marked, does not mark the lead.
2. **The app's part of a report is not outside content:** the outcome word, which is one of five, the number of
   files, a check's pass or fail, and the cost. The page and the lead's list of sessions are built from these. The
   report's text is outside content, and so are the file names: the session chose them. The page shows names as
   names; the lead receives them as outside content.
3. **On a marked turn the lead may, without a card:** read reports and files, write to its own sessions, start a
   session, close or stop one, set a model within section 6, and bring work in under section 9. Writing to a
   session or starting one does not keep text inside the tree: the session has the web, and a brief can leave
   through its searches and the addresses it opens. It is allowed because of rule 1, not because it is contained:
   the session is marked from its first step, and whatever W7 rules for a marked turn's requests to the web holds
   for it from then on. A marked lead gains nothing by passing text to a session that it could not do itself.
4. **Everything that asks a card on a marked turn in an ordinary conversation asks it here.** The lead gets no
   exemption, and "for the rest of this conversation" does not answer once outside content was read, as elsewhere.
5. **No note is saved from a report's text.** The rule of the notes design holds: a note's text comes from his
   words or Arslan's own actions, never from text a tool returned.

This section needs W7's definition of the mark and is written against it once it exists.

## 6. What the lead may set

1. **Yes:** a session's name, brief, model and thinking level; stopping and closing it. A change of model or
   thinking level is applied at once, shown as one line with the lead's reason and "Change back".
2. **No:** the permission mode, in either direction, and his answers. Only he decides how much he is asked. The
   lead never answers a card, never changes what a card asks, and cannot make a session more open than itself.
3. **Which models.** Only models he allowed for the project. Default: every model switched on in the app; a lead
   that runs on a local model has only local ones until he adds a cloud model for that project himself.
4. **Never from local to cloud by the lead.** Moving a session that has a history from a local model to a cloud
   one sends that history to the provider. Only he does that, on a line that says what goes where.
5. **Material kept for this Mac.** Where a conversation may not move to a cloud model because of what it used, the
   same holds for every conversation that its text reached: a session that got it in a brief, a lead that got it in
   a report. The refusal is decided over the tree, not over one conversation.
6. **A session with no model named** runs on the lead's model, not on the app's default.
7. **Quota.** Arslan reads no provider's remaining quota. The lead chooses by price and by what was spent, and the
   page says that quota is not known.

## 7. Cost

A lead with sessions costs several times what one conversation costs for the same work; Anthropic's account of its
own multi-agent research system puts a multi-agent run at about fifteen times the tokens of a chat. It pays where
the work splits into parts that do not need each other.

1. The lead's card shows the tree's cost from the first session on, and while runs are going: the sum of what is
   known, with "not known until it ends" for a running run.
2. No limit by default. He may set a spending limit for a project. When it is reached the lead starts nothing new
   and says so; nothing that runs is cut.
3. The lead's instructions tell it to do a small piece itself and to start a session only for a part that stands
   alone.

## 8. Cards, stop and delete

1. One card, by its id, shown where he is: in the session's conversation, in the lead's, and in the list of what
   waits for him. Each showing carries the session's name. Answering it anywhere answers it once.
2. "For the rest of this conversation" names the session it means, on the card.
3. Waiting sessions come first on the page.
4. **Stop** has two forms. "Stop this turn" stops the lead's turn and leaves its sessions working; their reports
   are stored and read at the lead's next turn. "Stop everything" names the sessions it will stop before he
   confirms.
5. **Delete.** Deleting the lead asks with the names of its sessions. Their files stay where they are.

## 9. Several sessions in one folder

Three things go wrong when more than one session writes in one folder: a later write replaces an earlier one that
nobody saw, a git command in one session moves the ground under the others, and an undo in one conversation
reaches another's later changes.

1. **Write only what was read.** A write or an edit by Arslan's file tools is refused when the file is no longer
   as that session last read it; the answer says so and asks for a new read. The comparison is by content. A file
   the tool itself wrote counts as read at that version; an existing file that was never read is the same case as a
   changed one. This goes first, by itself, and also covers him editing a file while one session works.
2. **One writer per folder in a lead's tree.** A session writes in its own folder. Only the lead writes in the
   project's folder.
3. **Bringing in is a step.** The lead brings a session's work into the project's folder as a step of its own,
   with the list of files and what changed in each. It goes through the file tools, so rule 1 refuses a file that
   changed in the meantime and undo covers the step.
4. **A git repository.** A session that has to change the project's code gets a worktree on a branch of its own,
   in its folder, made by the app and not by a command the model writes. It commits there. Bringing in is a merge of
   that branch by the lead, shown as a step with its result; a merge that conflicts stops and is said. No session
   other than the lead runs a git command in the project's own checkout. The app pushes no branch. When a session is
   closed its worktree is removed only if nothing in it is unmerged; otherwise it stays and the page names it.
5. **Undo stays inside its folder.** A session's folder is a root of its own for undo, left out of its parent's
   record, so an undo in the lead's conversation does not reach into a session and the reverse.
6. **Ordinary conversations sharing a folder** are covered by rule 1 and by the undo sheet, which names the other
   conversation's turns before the click. The page says "Also changed in <conversation>" when their runs did not
   overlap and "Changed while both were working" when they did, and that it knows the last seven days only.

## 10. The pages

The look is the interface session's. What must be true on them:

- States, reasons and words are those of the progress read; no second vocabulary.
- Nothing is drawn that is not recorded: no percentage, no guessed link between sessions. The current step and the
  plan's count show only while a run is going.
- "Running" means a run is being recorded. A queued job is "waiting to start".
- A project row's cost is the conversation's over the range shown and says so.
- He marks a conversation finished himself and can take it back; nothing derives it.
- The overview's tool calls by kind per day and its working against waiting are new readings of existing records.
  Waits can overlap and are joined, not added.

## 11. What it does not do

- Sessions do not write to each other; everything passes through the lead.
- No dependencies between sessions are stored or drawn.
- The lead is not started without a message of his, and does not answer for him anywhere.
- No control starts several sessions in one folder outside a lead's tree.

## 12. Cuts, in order

| Cut | What | Review |
|---|---|---|
| L0 | Write only what was read (9.1) | ordinary |
| L1 | Stored reports (3.4) | ordinary |
| L2 | Writing again to an own session, the brief's four fields, open and closed (3.2, 3.3, 3.5) | ordinary |
| L3 | His words in a session reach the lead (4) | max, second read |
| L4 | The lead's mark, the read for a project's sessions, his "finished" mark (3.1, 10) | ordinary |
| L5 | One card in three places, the two stops, the delete question (8) | max, second read |
| L6 | Session folders as undo roots, bringing in, worktrees (9.2 to 9.5) | max, second read |
| L7 | The lead sets model and thinking level; allowed models; the refusals of 6.4 and 6.5 | max, second read |
| L8 | The mark both ways and the marked lead's list (5) | max, second read |
| L9 | The overview's readings; the check behind "checked" (3.6, 10) | ordinary |

L0 goes right after the safety fixes of v0.1.68. L1 to L4 make a lead that can be used with sessions in their own
folders. L8 waits for W7. Each cut is one PR with its completion evidence.

## 13. The owner's points

1. The lead cannot change a session's permission mode or answer its cards. He asked that the lead can change all
   settings; these two are left out because they decide how much he himself is asked.
2. Which models the lead may use by default: every model switched on, with a local lead held to local models until
   he adds a cloud one for the project.
3. A spending limit for a project: none unless he sets one.
4. The limits on sessions stay where they are until measured.

## 14. Not checked

Section 2 was read from the code and not run. Not read at all: what an undo record's root is for a sub-session's
folder today (9.5 may already hold or may need work), how a queued brief would meet a session that waits on a card,
and whether the acceptance check of a background job can serve as the check of 3.6 unchanged.
