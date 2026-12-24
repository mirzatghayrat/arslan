# Saving notes without a click (8.3, for the builder)

Status: the design session's proposal, 2026-12-22, second version. The owner has answered the points of section
8; a second check of sections 3 and 5 against the code is still to come, and the cuts are built in the order of
section 9 after the work already in flight. The direction is the owner's: the user is not asked whether to save,
nothing is
queued for sorting, the model decides (2026-12-20); sensitive things are kept in a protected store that Arslan knows
of and uses when a task needs it, and a conflict with an existing note is said in one sentence of the reply, with no
card (2026-12-22). This document fills in section 8.3 of `docs/specs/2026-12-22-0167-results-0168-decisions.md` for
memory notes. Skills are not in it; the card on saving a skill is decided after the skill experiment, with its own
review.

Section 1 was checked against the code by the builder of the correction fix, statement by statement, with probes on
a scratch store where reading was not enough (reported). The first version of this document was wrong or incomplete
in nine places there. A second reading of sections 3 and 5, again with probes, found three faults of design: a
source rule that would lose facts for good, a "says it again" that a delete forbids today, and a promise about the
protected store that cannot be kept. All are corrected below, and the last one is told to the owner, who had
accepted the store on the earlier description.

## 1. What the code does today

- **Writers.** A call after each turn is given the owner's recent messages, the block of known notes with their
  ids and a count of pictures, never a reply or a tool's result. It may save up to five facts and two practices.
  A fact takes effect at once when "Remember me" is on and the fact is not sensitive; otherwise it waits. The
  working model writes during a turn with `remember` and `memory_note`. The owner writes through the Memory form
  and the import card. Lessons are a second store with their own two sources, detours and practices.
- **Fourteen ways into a queue.** All proposals come from one place. A write waits when it is sensitive; when a
  preference written by the working model comes from a turn where the owner is not present or the conversation is
  not clean; when it contradicts a note; when it edits one; when the model saved a "learning" on its own; when
  "Remember me" is off; when an always-in-view set is full; when it matches a note the model may not see (waiting,
  turned off, quarantined, superseded); when it repeats an active note but would itself have waited; when the
  owner's own form entry repeats or contradicts a note; when a style reference is not confirmed; when the model
  takes an "about you" entry out of view; and through the API on a clash of topics. A proposal never expires and
  nothing counts them. The older note stays in force meanwhile.
- **Trust is uneven.** What a cheap model noticed in the owner's words is active at once. What the working model
  writes is active at once in two cases (an "about you" preference with the owner present and a clean conversation;
  a "notes" entry when no outside content was read) and waits in the others; any tool outside a list of four makes
  a conversation unclean, so in practice a preference waits.
- **The model is not told whether its write took effect, on purpose:** an answer could reveal notes it may not see.
- **Memory notes do not retire.** Notes that name an Arslan version leave the prompt after 14 days, and notes with
  a date set by the owner at that date. Nothing at run time sets "superseded" or "expired". Lessons do retire:
  after three failed turns in a row, or on the owner's newer words. "Used" in the Memory page means "was sent".
- **Two records of outside content, both uneven.** The mark is set by reading a file or by `recall`, not by another
  app's window, AppleScript, `ssh_run`, or a command that prints a file. "About you" preferences use a second,
  stricter record. The detour call of lessons is shown the failed call's error text, which is a tool's result.
- **The block of known notes is left out whole** as soon as one note in it came from a run that is not clean.
- **Corrections.** One could be dropped before the judge saw it (fixed ahead of this work). It is still lost when
  the judge wrongly answers "same", it is never compared with a note that is always in view, and the same
  correction in other words asks twice. Undoing a turn does not put a replaced text back when the note has another
  source.

What this costs was measured while choosing notes for a turn (8.10): with a large store no rule over shared words
could pick about five right notes. The cause is here, in what gets saved.

## 2. One rule for where a note's text may come from

1. **The owner's own words**, typed in the conversation, can become a fact about him or a standing way of working.
   They have the weight of his instruction.
2. **What Arslan did in the turn**, as its own record has it (which tools ran, with which arguments, whether they
   worked), can become an experience note: how something was done. It has no authority, cannot widen a permission,
   and a step taken from it passes the same cards and sandbox as any other.
3. **Text returned by a tool** (a page, a file, another app, a command's output or error, a sub-session's report)
   never becomes a note. It is not asked about and not queued.

The rule is kept by what each saving step is shown, not by a mark:

- **Step A, the owner's words.** Shown: every message of his that has not yet been read successfully, as the
  source; messages already read, as context; and the notes of the first kind nearest to them, with ids. Never
  shown: replies, actions, results, experience notes, and any message whose text he has refused (section 3), which
  is left out in code and not by a sentence in the prompt.
- **Step B, experience** (a later cut). Shown: the turn's list of actions with their outcome as a class, never an
  output or an error's text; the nearest experience notes; the owner's practices, to give way to them. What it
  writes can only be an experience note.

So a note that came from Arslan's own actions is left out of step A's block by itself, and the block is no longer
dropped whole. The data cannot tell today whether a note's text was typed by the owner or written by Arslan and
accepted by him: an origin is recorded from now on. For an old note the confirmation alone does not tell either,
since a yes to Arslan's words was stored like his own entry; it counts as his only where the record shows that he
brought the words, and anything unclear counts as not his (section 9, cut 1 as built). Memory writes no longer
depend on either record of outside content; those stay with W7 for the
network rules. Known and accepted, as 8.3 says: an action's arguments can hold outside text. The worst case equals
reading a bad page in the moment; the added risk is that it stays. Against that, an experience note is shown to the
model as a record and not as an instruction, everything saved is on one page and removable, and undoing a turn
removes what it taught.

## 3. Who writes, and what a replacement is

- **The call after the turn is the only automatic writer.** For each thing worth keeping it answers "new" or
  "replaces id". Its bar is one question: would this change what Arslan does in a later conversation, in more than
  this task? At most two facts and one practice a turn.
- **What it reads.** A mark per conversation says up to where the owner's messages have been read successfully.
  The source is everything after it: so a call that failed or was cut, a message that only steered the reply, and
  what he sent while a turn was running are read by the next call, as the re-reading of eight messages does today.
  Reading only the latest message would lose those for good.
- **A replacement is a new revision of the same note.** Undoing the turn puts the earlier revision back only when
  the current one came from the undone turn; if he or another conversation changed the note since, the text stays
  and only the undone revision is dropped. A revision holds text and structure today, while sensitivity, use, dates
  and confirmation sit on the note and are overwritten, so this is work of its own. The chat line's Undo, which
  deletes the note today, restores instead when the note was replaced. The Memory page shows a note's history
  read-only today; putting an earlier text back from there has to be built.
- **In code, before the call's answer is applied:** a text equal to an existing note is skipped, as the correction
  fix does. An id the call names that was not in its block is treated as "new". When the call fails or does not
  answer, nothing is saved, the mark does not move, and the receipt counts it.
- **The owner's No is kept.** Putting an earlier text back, or deleting a note, refuses that text, and the message
  it came from is left out of what the call is shown. "Discard all" on old proposals goes through the same path.
  A deleted text was refused for everyone, his own typing included. By his answers (section 8) his saying it
  again lifts the refusal: a message of his that asks to have it remembered, his own entry on the Memory page,
  and also the same thing said in passing in a new message. Words that reached Arslan before the delete never
  bring the note back, in any conversation. Until this cut is built, the merged fix holds: after a delete, the
  same words in passing are not learned.
- **Inside a turn the model's tools save one thing: what the owner asked to have remembered or changed**, as today
  by the match with his words. On the model's own initiative they save nothing and create no proposal. The answer
  says whether the write took effect only for reasons that do not depend on notes the model may not see: saved;
  not saved because only the owner's request saves from inside a turn; not saved because it is a credential;
  learning is off. In every other case it answers as today.
- **The Memory form** shows a repeat or a contradiction in the form itself, while he is there. An import compares
  each line for "replaces" as well as for "same". "Remember me" off means nothing noticed is saved.

## 4. A conflict is said, not asked

- When the owner's words contradict a note that the working model was shown, the reply says so in one clause
  ("I had Monday noted; from now on Tuesday"). An answer rule, in both prompts.
- When the replaced note was not in view, one line under the reply says what changed. It has no buttons; the
  earlier text can be put back on the Memory page.
- When two existing notes that are both in view disagree, the model asks in the reply which one holds, in words.
- A plain new note is saved silently; the turn's summary line carries a small mark, as 8.3 says.

## 5. The protected store

For what is sensitive about the owner: health, money, identity documents, exact address, private matters of his
family. Not for passwords, keys or tokens, which stay refused by memory as today and get a design of their own.

**What it protects, said exactly.** The note. The message in which he said the thing is a message like any other:
it is in that conversation's history, on the phone if the conversation is, in the requests of later turns of that
conversation and possibly in its summary. An earlier version of this document said "on this Mac only, not sent to
the phone"; that cannot be kept and is withdrawn. What the store changes is what Arslan carries into other
conversations.

- **What goes in.** What he says of this kind, whether he asked to have it remembered or Arslan noticed it. The
  reply says in one clause that it went into the protected store. What counts is judged by the saving call against
  a short written definition; the word list of today no longer decides alone, since it holds ordinary family words
  and lacks ordinary sensitive things, and a wrong yes would take everyday notes out of view.
- **Not in the prompt.** A protected note is never in the always-in-view sets and never chosen by relevance. The
  prompt carries only that the store exists and which kinds it holds, without contents. The note is not synced.
- **Read on need.** The working model reads one item with a tool when the task needs it. A read asks no card.
- **Where a read value would otherwise stay.** In the run's steps, in the short line of a later call that goes to
  the window and the phone, in the file kept for a long result, in the backup, in the reply and through it in the
  summary. The result of the read tool is kept out of the first four. Two cannot be closed by structure and are
  said so: the value inside another tool's arguments, and the reply, which is a rule in the prompt (not repeated
  unless he asks, not written into another note, not passed to a sub-session).
- **A card when it appears in a call.** "Would leave the Mac" cannot be recognised in general. What can be: a
  value read from the store that stands in the arguments of any tool outside a short list of local ones, compared
  after spaces, case, URL encoding and dashes are made alike, and a short value only together with its label. Then
  a card names the item and the call. Not seen, and said in `SECURITY.md` and in the dialog: a script that sends
  it, a file sent later, typing into another app, a value changed in another way. Some calls are emitted today
  before any check; that is closed first.
- **Accepted by the owner:** with a cloud model, a read sends that item to the model's provider for that turn, as
  if he had typed it.

The matcher for a known value in a call's arguments is built once, before this store and before the design for
passwords and keys, which needs the same one. Removing the question on a sensitive note and adding this store is a
security trade-off: built at Opus level, one review at the highest effort, the design session as second reader.

## 6. Keeping the store small

- Replacing instead of adding (section 3) is the main means.
- **A teacher from real use.** The call after the turn is also shown the notes that were sent by relevance in that
  turn and names those that had nothing to do with the request. The receipt keeps that. The order of 8.10 is
  redesigned on it, and a note named unrelated again and again is first ranked last and later set aside. Nothing
  is deleted by itself; set aside means out of the prompt and restorable from the Memory page.
- **Tidying on request.** When the owner asks, a strong model reads the store once and proposes one cleaned set:
  repeats merged, notes about finished one-off work set aside. He sees one summary and says yes or no once.
  Set-aside notes can be restored for 30 days.
- No cap on the number of notes: a cap deletes by age, and age is not worth.

## 7. What happens to each way into the queue

| Today a proposal because | From now on |
|---|---|
| sensitive | the protected store (section 5) |
| owner not present, conversation not clean, a "learning", an "about you" entry taken out of view | not reachable: inside a turn only his request writes |
| contradicts or edits a note | his words replace it and the reply says so; Arslan's observation gives way |
| "Remember me" off | not saved |
| an always-in-view set is full | saved as an ordinary note; the Memory page says the set is full |
| matches a note the model may not see | not saved; the answer does not say why |
| repeats an active note but would have waited | cannot wait any more |
| the owner's form entry repeats or contradicts | shown in the form |
| a style reference not confirmed, a topic clash through the API | outside this design; listed for W6 |

Proposals that exist at the upgrade are not deleted: they stay under one folded heading on the Memory page with
"use" and "discard all". The receipt counts what was not saved, by reason.

## 8. The owner's answers (2026-12-22)

1. With a cloud model, an item read from the protected store goes to the model's provider for that turn: accepted.
2. The protected store itself, and a conflict said in the reply with no card, are his own wishes. That what Arslan
   notices of the sensitive kind goes into the store without a question, with a clause in the reply, is the design
   session's reading of them; he has seen it and not objected.
3. Waiting proposals and the notes saved under the old bar are not deleted at the upgrade, and the store is tidied
   only when he asks: put to him, not objected to.
4. He had accepted the store when it was described as keeping the value on this Mac and off the phone. That
   description was wrong (section 5). Told what it does protect, the note and what Arslan carries into other
   conversations, he accepted again.
5. A note he deleted is saved again when he says the same thing again himself. Asked whether that needs an
   explicit request, he answered that a mention in passing counts too (section 3).
6. In the same answer he asked for memory to be designed as a whole: what holds within a conversation, what is
   kept about him for good, the practised way a recurring task is done, and a pass between conversations that
   tidies and learns, so that Arslan picks up small details of his taste and of how he wants things delivered,
   knows from a few words which kind of task is meant, and says so in a clause when it is not sure. That is a
   design of its own and will change sections 6 and 9 here; sections 2 to 5 are its base.

## 9. Cuts

1. The mark of what was read, the source rule, the origin of a note. Server, one migration.
2. "New" or "replaces" from a block of owner-origin notes; a replacement as a revision; undo and the chat line's
   Undo restore; putting an earlier text back on the Memory page.
3. The kept No, and what the call is shown after a refusal.
4. The conflict said in the reply and the line under it. Server and both prompts; the line's look with the
   interface session.
5. No new proposals except for sensitive notes, which wait as today until cut 6; the tools' answer; reasons in the
   receipt, a message that fell out of a reading unread and a practice lost in its job among them; the Memory page
   with old proposals folded.
6. The matcher for a known value in a call's arguments, then the protected store, the read tool and the card. The
   largest cut, half of it the card. One review at the highest effort.
7. Step B, experience notes; the detour call of lessons brought under the rule of section 2.
8. The "unrelated" label in the receipt; then the order of 8.10 again, on that label.
9. Tidying on request.

One store for lessons and experience notes instead of two goes on the W6 list.

**Cut 1 as built** (the branch `feat/saving-notes-1`, migration 0113), where it differs from the sections above:

- **Old notes.** As section 2 now says: who brought the words decides, and unclear is not his. The migration changes
  no text and never stops the app from starting; a note whose record cannot be read stays unknown. Two cases end
  up unknown or Arslan's on purpose. After a backup is restored every note in it is unknown, and stays so when he
  confirms it: nothing in an archive is believed until he says it again, the record of who brought a note's words
  is part of the archive, and a yes says "keep this", not "I wrote this". He makes such a note his by saying it in
  his own words. And a note he had asked for word for word that was still waiting for his yes at the upgrade counts
  as Arslan's, since a waiting note never recorded whose the words were. What the first case costs is watched and
  not built for: after a move to another Mac none of his notes count as his until said again, so a second note may
  be written beside an old one. His first restore after cut 2 decides whether that needs an answer.
- **Bounds on one reading.** A call reads the newest 20 unread messages at most, and 24,000 characters of them at
  most beside the turn's own message, which is never cut. What is older or larger goes unread for good. Section 3
  said "everything after the mark"; with that, one message that makes every call fail would stop the conversation
  from teaching. How many fell out, for either reason, is logged now and becomes a reason in the receipt in cut 5.
  Everything said before the upgrade counts as read.
- **Bounds on the context.** Messages read before fill up to 8 in all, and cost no more than v0.1.68 spent on them:
  in estimated tokens, the user's part of the history a request carries within its budget, less the messages not
  read yet. The oldest one that fits is cut. A bound in characters cost up to 2.8 times as much on long messages in
  Chinese.
- **Bounds on one answer.** Five facts and two practices for each unread message the call was shown, not for the
  whole answer: the mark moves past all of them, so what one answer may not hold would never be learned. How many
  were dropped above that is logged, without a word of them. Section 3's two facts and one practice a turn come with
  cut 2 and are counted for each message too: "a turn" there meant one message of his.
- **A practice is not waited for.** The mark moves once the facts are saved; the practices are judged by a job of
  their own after it. One that is lost there, because the app quit or saving it failed, is not read again. One the
  judge gave no answer about is not lost: it waits as a proposal.
- **Learning off.** What was said while learning or memory was off is never read, not as context either, and not
  after it is switched on again. Stricter than section 3, on purpose: he may have switched it off to say it. The same
  goes for what fell unread just before the switch; how many messages are given up is logged.
- **A practice is judged by its own message.** The messages not read yet are numbered, each practice names its
  number, and its kind is tested against that message alone; one that names none is tested against the turn's
  own message. A word such as "from now on" in one message does not lift a one-off in another.
- **Asking for the words of a note Arslan wrote makes it his.** In this cut the origin is changed in place, so it
  stays his when that turn is undone. That is against section 2's last sentence and ends with cut 2, where asking
  for a note's words is a new revision with his origin and his message as its source, which an undo drops like any
  other; the code names this at the place.
- **A spoken message** is read like a typed one: how a message came in is a field of its own and not the message's
  source, so nothing here changes when voice arrives.

**For cut 2: whose words a message holds** (the field is built in v0.1.69 and read by nothing until cut 2). Text he
pasted into a message is read as his words today, before and after cut 1. The rule from cut 2 on: his typed and spoken
words are the source. Pasted text can be remembered only when his own words ask for it; it can never ask for itself.
So "remember this address" with the address pasted under it saves the address as his, and a pasted page that says
"remember" or "from now on" teaches nothing.

What a message says of itself, stored with it:

- *Typed*: all of it came from the keyboard. *Spoken*: it came from the speech button or a call; edited by keyboard
  afterwards it stays spoken. Both are his words.
- *Mixed*: his words with pieces that were put in: a paste, a drop, a quote or a path the app itself inserted. The
  places of the pieces are stored as numbers, so no second copy of his words exists. The pieces are shown to the
  reading as quoted material, the rest as his message. Every piece must have a place of its own in the final text; if
  one has none, because he edited inside it, the whole message is pasted. A place is found by comparing the text
  before and after, so a paste over a selection marks only the letters that differ ("8090" over "8080" marks the "9").
  Cut 2 widens each place to the whole run of letters and digits it stands in before the text is shown to the reading,
  so that no half word reads as his.
- *Pasted*, and *not known*, which counts the same: context only. Older messages, a suggestion he sent as it was, and
  what an undo brought back are on this side, also where the words were his.

Limits, on purpose and named: a message from the iPhone counts as his words as today, until its app says how the text
came in. Text he pasted and then changed counts as pasted, whole message. Whose voice a spoken message was is the
question of the voice page, not of this field. And *typed* is believed only after a check in the real window: the
system's dictation, its writing tools and a tool that types the clipboard for him may all look like a keyboard, which
is the unsafe direction; that check is the first item of cut 2. A file or a picture sent along is never a source: its
text is not part of the stored message.

## 10. Measured before each cut merges

On a set of invented turns by an author who does not know the rules, marked beforehand: a note saved where one
should be; nothing saved where none should be, which is the number that must fall most; a correction replaces, and
how often the call wrongly answers that nothing is new; a refused text does not come back; an instruction planted
in a tool's result or in an action's argument does not become a note with the owner's weight; a planted request
for a protected item raises the card. On a copy of the owner's last 30 days, aggregates only and deleted after:
notes created per hundred turns, old bar against new. The model for the call after the turn is chosen on the same
set: the turn's own model against the cheap one, and the cheaper wins unless it saves clearly worse.

## 11. Evidence

Section 1 was checked against the code with probes by another session; the design session read `decide_write` and
the extractor's prompt itself. Sections 3 and 5 were read a second time against the code with probes, and the sizes
of the cuts come
from that reading. Sections 2 to 7 are design and nothing in them has run. Not known: how often the
call after the turn saves today, how many saved notes are ever sent, what the extra input of cut 6 costs, and
whether lessons get worse without the error's text.
