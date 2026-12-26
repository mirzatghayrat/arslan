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

**For cut 2: whose words a message holds** (the field is built in v0.1.69; from 2a on the call after a turn goes by
it). The rule: his typed and spoken words are the source. Pasted text can be remembered only when his own words ask
for it; it can never ask for itself.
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
  so that no half word reads as his; it stops at a script that writes no spaces (below). A place that doesn't fit the
  stored text makes the whole message not his.
- *Pasted*, and *not known*, which counts the same: context only. Older messages, a suggestion he sent as it was, and
  what an undo brought back are on this side, also where the words were his.

Limits, on purpose and named: a message from the iPhone counts as his words as today, until its app says how the text
came in. Text he pasted and then changed counts as pasted, whole message. Whose voice a spoken message was is the
question of the voice page, not of this field. A file or a picture sent along is never a source: its text is not part
of the stored message.

What 2a does not cover, after his check in Safari of 2026-12-24 (keys, a Chinese input method, an emoji, editing, a
paste, and these mixed were told rightly):

- A sentence he dictates into the box with macOS's own dictation, or one that a writing tool rewrote for him, saves
  no note until these two ways have been tried with him. It costs that sentence only: what he typed around it still
  counts, as long as the window can tell the sentence's place. When the system puts it in piece by piece and changes
  what it had put in, the place is lost and the whole message counts as not known. The same holds for a drop and for
  any kind of input the window doesn't know. Should the system hand such a sentence over the way an input method hands
  over a phrase, the window can't tell it from his typing: the check in the packaged app decides that too.
- A tool that types the clipboard letter by letter looks like a keyboard, and what it types counts as his.
- Words written flush against a paste go with it in a script that puts spaces between words, up to the next space or
  sign. In Chinese, Japanese, Thai, Lao, Khmer and Burmese they stay his: "remember this" in Chinese right before a
  pasted address asks for it. A number written in Chinese characters is not widened, so half of one can read as his.
- The turn's own tools (`remember`, `note`) are used by a model that sees the pasted texts. Code decides that he asked: a
  sentence of his in that turn begins with a request to remember and names a word of the note, or says only "this".
  Which of the texts he pasted the note is made from is the model's choice. "Save the address above" isn't recognised as
  such a request: the tool stores nothing, and the reading after the turn is not shown the pasted text.

**Cut 2, for the builder.** Three PRs in this order, each on top of the one before. The first is a security change
(what may teach Arslan with his weight): built at Opus level, one review at the highest effort, the design session
as second reader. The next migration number comes from the coordinating session.

*2a. Whose words are read.* Step A reads the field (`whose_words`, `turn_facts`).

- First, the check of *typed* in the real window of the packaged app, before any line of the reading changes. One
  list, each way tried and written down with what the field said: the keyboard; a Chinese input method, whose
  finished phrase arrives in one event and must stay typed; the system's dictation; its writing tools on a
  selection and on the whole text; autocorrect and a suggested word; a paste, a drop, a quote and a path the app
  inserts; a password manager's fill; a tool that types the clipboard. The check needs his screen: with his yes,
  or done by him from a short list while a debug line in the window shows what each way was taken for.
- What the check decides: a way that the window can tell from the keyboard gets its true value. A way it cannot
  tell and that can carry text he did not write makes this PR stop and come back to the design session with the
  finding; it is not waved through as typed, and it is not written into `SECURITY.md` as a limit without that
  decision.
- The reading: a typed or spoken message is the source as today. In a mixed message his own parts are the source
  and each piece is shown as quoted material, its place widened as above. A pasted or not-known message is context
  only, and no note can name it as its message. A message that came through the iPhone is read as his words, by
  the way it came and not by the field, until its app sends the field.
- Remembered only when his words ask: a note whose text comes from a quoted piece must carry, from the same
  message, the words of his that ask for it. The code checks that those words stand in his own part letter for
  letter, and drops the note when they do not. The judgement that the words do ask stays the model's; what the
  code guarantees is that a piece can never ask for itself, and that each such note records which words let it in.
- Two facts and one practice for each message, as section 3 says; what is over is dropped and counted.
- Tests on invented text only: a pasted page that says "remember" or "from now on" saves nothing, alone and
  inside a mixed message; "remember this address" with a pasted address saves it once; the same with his words
  edited away saves nothing; a place that cuts a word is widened; a cited phrase that is only in the piece drops
  the note; an iPhone message is read as today.

*Decided after 2a was built (2026-12-24).*

- **Widening stops at a script that writes no spaces.** A place is widened so that no half of a word or a number
  reads as his. The letters beside a place are letters he typed, so this guards the reading, not who may ask. In
  Chinese, Japanese, Thai, Lao, Khmer and Burmese there is no end of a word to widen to, and the run took his whole
  sentence with the paste. So a place is widened over letters of other scripts, digits and the signs of a number,
  and stops at a character of those six. The list is the window's (`cameIn.ts`), and one set of cases is run by
  the window's tests and the server's, so the two cannot drift.
- **The check in the packaged window** is done on v0.1.69-beta.1, which stores the field and reads it nowhere, in a
  conversation made for it; what each way was taken for is read from that conversation's rows and no other. 2a
  merges after it. Dictation that the system hands over as an input method hands over a phrase counts as his: it is
  his speech, and spoken words are his by this page. The field then says typed where it would say spoken, and
  nothing reads the difference. A writing tool or a fill that comes in that way carries text he did not write: that
  is a finding, and 2a stops for it.
- **The turn's own tools** (`remember`, `note`) take their weight from his own part of the message, by
  `whose_words` and no second rule: a PR of its own right behind 2a.
- **A voice conversation and a call** say "spoken" for what the recogniser heard, from the cut in which voice
  merges. Until then their turns teach nothing, which is the safe side.

After 2a's review (2026-12-24), as built. 2a saves no practice, in force or waiting, from a call that was shown any
text that is not his: whether his words ask for one would be judged with that text in view, and a practice steers
what Arslan does. It goes by what the call was shown, never by the message its answer names, since the name is the
model's claim. Shown means the text itself: a paste in an unread message counts when its text is in view; of a paste
in the context, and of one in an unread message that has no room, the call is given the length only, and that does
not count. Nothing becomes a proposal for it. Every note of a call that was shown such text gets the origin of a
kept piece and not his, since its text may come from the paste, and a fact is still let in only by his cited words:
whole words, in one piece of his, a few in a row. What it costs until 2a-2: a practice he typed in one unread
message is not kept when another unread message shows a paste. 2a and 2a-2 go out together, so no build of his has
that.

In the window (#1522), an input event counts as typed only if its own text explains the whole change in the field,
counted as the places are; anything else that changed came in some other way. The window's part went in before the
first beta, since his input checks try that code; a tool that sets a field's text by itself, with two lines, is
tried too if he uses one, and nothing is installed for it.

A note with the origin of a kept piece is not his words anywhere his words are asked for. From 2a-2 on that includes
the check of whether a turn's context holds outside content: there it is traced to the run it came from, like a note
Arslan wrote, and is not taken as his. A turn in which he only pasted read nothing outside, so a later turn that is
shown its note doesn't count as having seen outside content. The sites such a note names are recorded as a pasted
text's; marking every such turn would bring cards for nothing, since most turns are shown a note.

*2a-2. Whether his words ask is judged without the pasted text in view.* A PR right behind 2a, same builder level
and review. As built, any word of his in a mixed message can be cited, so whether a note is let in is the model's
judgement, made while it reads the pasted text. That is the one place where the text can still argue for itself.

- The call after a turn is shown a piece as a numbered placeholder with its length and nothing of its text, in the
  source and in the context alike. It answers as today from his words, and for a piece that his words ask to
  remember it names the piece and the words that ask. The code looks for those words in his part, as 2a does.
- Only for a piece that was asked for, a second call is shown that piece as quoted material beside his sentence
  and writes what is remembered from it, within the limits of section 3. The note records the place of his words
  and the piece.
- What this guarantees by itself: nothing that a pasted text says can make Arslan remember anything, since the
  decision is taken where the text is not. What it costs, named: his words that are understood only beside the
  piece ("this is wrong") are read without it. It also sends less: a pasted page is not sent at all unless he asked.
- Tests: with his "look at this" beside a pasted page that says "remember" and "from now on", nothing is saved, and
  no prompt of the first call holds a word of the page; "remember this address" with a pasted address saves it
  once, by two calls; a second call is made for an asked piece and for no other; a piece of a context message is a
  placeholder too.

Settled before the build (2026-12-24):

- What the two calls decide. The first call says, from his sentence alone, which piece is asked for and whether it
  is to be a fact or a practice; the second call cannot change the kind, has no tools, and answers with one note
  of that kind or with nothing, and nothing is an answer and not a failure. The limits of section 3 for one
  message count over both calls, and what he asked for is counted first. A piece that gives nothing takes no place.
- What the second call is shown: his own part of that one message and the piece, cut to the reading limit and told
  so, and the nearest notes of the origin below, so that it does not keep a thing twice. No other message, no
  reply, no note of his.
- Whose words such a note holds. Not his: it gets an origin of its own, a piece he pasted and asked to keep, with
  the place of his words and the piece as its source. So the rule of step A holds without a new one: the call that
  judges his words is shown notes of his origin only, and a text that once came from a piece never stands before
  it, in a message or in a note. In a turn the note is used as a note he asked for and is shown as material he
  kept, not as his sentence. Equal text is skipped in code. What this costs, named: his typed sentence that
  contradicts such a note is not seen as a replacement by the first call; the note is replaced when he pastes and
  asks again, or on the Memory page.
- When the second call fails. Nothing of either call is saved and the mark stays, so the pair runs again. After
  the third failure of the second call on the same messages, an answer that can't be read and none within a minute among
  them, the first call's notes are saved, the piece is left
  out, the mark moves, and the miss is on record as a count. A failure of the first call is the failure it is
  today.
- Only a piece of the same message can be asked for by this call. "Remember the address I pasted above" is the
  turn's own tool's to do, which sees the conversation (the tools' PR, with a test for that sentence); here it
  saves nothing. A reply says that something was remembered only on that tool's result.
- What the first call is shown, all of it: the fixed prompt, his own spans of the unread messages and of the
  context, a placeholder for everything else in them, and notes of his origin. No reply of Arslan's, as step A
  already rules, so a reply that quotes a piece brings none of it in; no action, no result. So no text that is not
  his is in its view, and it saves practices as before 2a. The prompt is put together from parts that each say
  which of these they are, and a test fails when a part of another kind is in it.
- A message from before the field existed is a placeholder whole, as source and as context.
- Notes saved before v0.1.69 keep the origin cut 1 gave them, and a note that counts as his is shown to the first
  call as before, whatever its words once came from. `SECURITY.md` says so.
- Tests added: the kind of a note from a piece is the first call's, whatever the piece says; a piece that says
  "this is a practice" under his "remember this address" gives a fact or nothing; no prompt of any first call
  holds a word of a note that came from a piece; three failures leave his own notes saved and the piece out;
  "above" saves nothing here.
- Before each second call it is asked again whether anything may be learned here: after a delete of the conversation
  or with learning switched off, no pasted text is sent. A note saved by a later turn's try names the run of its own.

Section 10's set is run once, after 2a-2 and the tools' PR are in, not after 2a alone: one paid run for the three.
Until 2a-2 is in, `SECURITY.md` says what 2a enforces and no more: a message that is all pasted teaches nothing;
beside his own words, whether they ask is the model's judgement.

*The turn's own tools, as decided and built (2026-12-25).* What `remember` and `memory_note` may store goes by the kind
of the note, in every conversation.

- **One writer about him.** A note about him that he didn't ask for in words he typed or said is not a tool's: the
  tool stores nothing and the model is told so. The reading after the turn takes it from his own words. If that
  reading fails twice and the conversation has no later turn, those words are not read again.
- **What he asks for** takes effect. It is his only where his part of the message holds its words, letter for letter.
- **What Arslan found out itself** takes effect at once, with the line in the chat and its Undo.
- **Where a note comes from is on it, two by two.** Asked for: *his*, where the words are his own, or *kept*, where
  they are a text he pasted. Not asked for: *Arslan's*, where no text of others was in view, or *read*, where one was.
  What he asked for in Arslan's words is Arslan's, or read beside others' text, a paste too: "Remember this" beside a
  paste, saved in other words or another language, is read. *Kept* takes most of the note's words from the paste, and
  nothing of others but pastes in view; so "from a text you pasted" is true wherever it stands. Practices follow the
  same rule. Both are labelled wherever they are shown ("from a text you pasted", "noted by Arslan with others' text
  in view"), also once he keeps one in view, and the sites they name are judged as such a text's, wherever the note is
  shown and whether he approved it or not; one he typed himself in that conversation stays his.
- **The turn's mark is a second fact.** That others' text was in view says how a note is shown. Whether the turn was
  marked when the note was written is stored with it then, read from the turn itself, and only that marks a later turn
  that is shown the note, in a chat, in a job and by `recall`. So a read note from a turn that took in only a
  command's output or a paste marks none; a kept one by itself never does. A note made or changed from several is
  marked if any of them is; an Undo brings back the older version with its own fact. A merge that leaves the words as
  they are changes nothing. His yes ends it: on the card of one that waited, when he switches one on or puts it in
  view, or types a change of one he put in view. A note he only switches on still counts as others' text, a practice
  doesn't. A read note that doesn't say counts as marked, and so does one written outside any turn, where nothing says
  what was in view; what he writes himself there (Memory, the import card) and a kept one mark none. One from before
  this, which has no such origin, marks nothing: no released version let what a marked turn wrote take effect without
  his yes. Practices the same.
- **Where they stand.** Neither goes into the set that stands in every turn until he puts it
  there: each of those turns would count as one with others' text in view. With that click it marks no turn and counts
  as no text of others any more, and keeps its label: that is what ends it. The chat line of one he asked for says so.
- **Others' text in view is one question**, the same for a note he asked for, one he didn't, an edit and a removal.
  Yes, when the turn took in anything but his typed words and Arslan's own answers (INB2's list), or the conversation
  did before, compacted since or not. So a page counts, and as much a file, what a command printed, and a paste
  anywhere in the conversation, though the last two leave no mark on the turn. A note shown again goes by its own
  origin: his and Arslan's are no text of others, a kept or a read one is. That holds for its own turn; for later ones
  an earlier recall counts whatever it found, since the run's record says no more: safe, only strict. So is that a
  turn which only looked for a tool or read a skill counts.
- **Which of two that contradict each other counts** follows from that origin alone, in one function: his words, above
  what he pasted, above what Arslan wrote. Between Arslan's and read the newer counts, so that Arslan corrects its own
  notes, which it nearly always does after a command; each keeps its label, which says where the note may stand. A new
  note and an edit go the same way. A note that he put in view himself weighs as his against what he didn't ask for,
  and beside others' text against any call. A yes on the card of one that waited, or switching one on, puts it in
  view; a yes to a change of one in view doesn't. His own typed change leaves it in view. At the older one's level or
  above it, the newer takes its place as a new version of the same note, and Undo brings the older back with its
  origin, its sources and its settings. Below it, the newer is stored beside, out of effect. The reading after a turn
  goes through the same function, so his newer words replace his older ones.
- **Asked for, never silent.** What he asks for in typed words is in effect also beside one that weighs more, and the
  tool's answer says that both stand and why. It replaces only by its level.
- **Out of effect is not turned off.** The Memory page says what such a note goes against and has a switch; the switch
  leaves the other one as it is, as a practice's does. The note takes no room, stands in no turn and stops no later
  save of more weight with the same words. One he turned off stops them as before, also as a note of another kind, but
  never what he asks for in typed words: that is in effect again. Beside that only an edit by Arslan of a note of its
  own to those very words takes effect, with its line and Undo. The tool's answer says that the note was stored, isn't
  in effect, and what it goes against, unless that is one the model may not see. Nothing goes
  to "To sort" for it: no words of Arslan's that he didn't ask for become a card against a note that weighs more.
- **An edit he typed.** Every word of the new text that says something, a negation too, stands in what he typed or in
  the note as it was: then it is his edit and replaces the old one, where no text of others is in view. The result is
  his. Over a read or kept note that he put in view it is his only when he typed all of those words; otherwise it
  stays what it was. An edit that brings a word from elsewhere goes by its level, and beside a heavier note it is in
  effect.
- **Beside others' text no call changes a note that weighs more**, asked for or not. Which note it is, the call says,
  and what it leaves out, the model does, and a text in view may have told it both; no rule on words tells that apart
  from what he meant. Nothing is stored then, so no copy is left, and the model is told that his own words make the
  change when the turn ends. A pasted note is others' text itself, so no call changes it in any turn, until he puts it
  in view himself. No note is taken out of view there, asked for or not, one of Arslan's own neither: a removal has no
  line in the chat, and no Undo. A change to the words it has already is one, as nothing but its set would go. His own
  words take one out when the turn ends (cut 2b), or he does it on the Memory page. A short request ("change the
  coffee note to decaf") holds no statement for the judge to compare; the reading names the note it means (cut 2b), so
  the two cuts come out together.
- **"Remember X" changes no note.** Sent as an edit it is saved as a new note, whatever note the call names. An older
  note of his that says the opposite is found by the judge and goes by its level, with the line and its Undo.
- **His words never end in a lighter note.** When the reading after a turn finds in his words what Arslan's or a read
  note says, the same words make that note his; in other words his stand beside it as a note of their own. "The same"
  never takes a note's place: the judge says by it that the new words add nothing, so the one there may say more, and
  over a note of his own nothing is stored. Only a contradiction replaces, with the line and Undo. His words are held
  against the nearest notes of every set, his own first, and one that says the same hides none that contradicts; one
  question more, about the lighter ones left, finds what a page or Arslan noted before.
- **Whatever a tool writes is held against the heavier notes first.** A new note and the new text of an old one alike,
  in whatever set the heavier one stands, for a project's note among the global ones too, and also in a message that
  asks to remember something else. That is one question about the three nearest together, his own before kept ones,
  asked only where one shares a word with the new text. A contradiction there decides, so no lighter note that stands
  nearer hides his. Only then come the notes of its own set and those of its weight in the others, by the words they
  share. A save asks at most seven questions, one more than before this cut, and a change of a note at most one.
  Without an answer a lighter note with one of his near it is stored out of effect; one with none near it takes
  effect, so that Arslan goes on learning. It isn't compared again later by itself.
- **Taking a note out of view** follows the levels too. What a turn may not take out stays, and the model is told.
- **Practices stay as they are.** Of two of Arslan's own that contradict each other the older practice stays, because it
  was measured and the newer one wasn't. Notes differ there: the newer one counts.
- **What still waits**: a private note, and one that finds its set in view full.

Limits: a piece he asked to keep that goes against a rule of his stands beside it, and the line after the reading
doesn't say so. Of two notes that contradict his new words one is replaced; the other stays in effect, and the Memory
page is the way out. Whether two notes contradict each other is a model's judgement. After an Undo the same words can be
noted again, with the line and its Undo.

Limits of telling his edit, where no text of others is in view: words count, not what they say together; their order and
what went aren't looked at. In Chinese and Japanese a letter counts once it stands beside the same neighbour, on one
side, in his message or in the old note.

*2b. "New" or "replaces", as built (2026-12-25).* The first call is shown the notes of his origin nearest to the unread
messages, with ids as before, and says for a fact which of them it replaces. The fact is then the whole note as it reads
from now on. Both the words that change a note and the note come from him: no text of others and no note of Arslan's is in
that call.

- The named note gets a new version through the same function as any contradiction, with
  the line in the chat and its Undo. It keeps its kind, its set and its scope, so a project's conversation can change a
  note that holds everywhere. It keeps the stricter of sensitivity and use, and its start and expiry; its review date
  goes, since the words are his. A private one waits as a card, as before, and a yes leaves it in its set.
- The judge is asked about a named note only where it shares no word with the new text, nor with the words of his that
  the change rests on: one question, whether what he said changes that note. It is shown his words, since both texts can
  be true ("tea from now on" and a note on coffee). On a no the note stays, and the new words are held against the
  nearest others for a contradiction, five questions in all. Without an answer the named one is replaced.
- A fact that names a note the call wasn't shown is new, and so is one whose note changed meanwhile. The call that reads a
  pasted piece replaces nothing.
- The words of a note Arslan wrote, asked for or said by him, make a new version of it that is his, and an Undo gives it
  back as Arslan's. Until then that was a change in place. It still is for a note that waits, for a private one, and for
  one from before notes had an origin.
- **A request to take a note out** ("forget the coffee note"): the call says only that his words ask for it and copies
  them, and the code checks that they stand in his message. It is shown no note of Arslan's, so it names none. The
  code finds the note, whoever wrote it. His words must hold a word for a note or for forgetting. The naming words are the
  rest without the asking ones and those that only point or join ("that", "last", "about"); every one of them must stand
  in the note, and in no other note in effect whose review and expiry dates haven't passed. If none is left, nothing
  happens. One word alone counts only beside a word for a note ("the coffee note", not "forget coffee"), for
  it may be any word. The note leaves its always-in-view set as a new version, with a line of its own and Undo;
  nothing is deleted, and whose it is and where it came from stay. In Chinese and Japanese two letters side by side
  count as one.
- When the first call fails or its answer can't be used, it is sent once more in the same job, unless learning was switched
  off meanwhile.

Limits: when both tries fail, or the app quits before the reading is done, his words are read after the next turn of
that conversation, and never if there is none; no line says so. A note from before notes had an origin is not shown to
the call and can't be named, until he says its words again. A note that is taken out is still found where it fits, and
one in no set can't be taken out. "Forget that" names none. "The release note about dark mode" is no note of Arslan's
and names one all the same: telling them apart is the call's part. "Forget the Porto trip", said of a plan, can take the note
on it out; the line and Undo stand behind that. Taking a whole turn back doesn't put the note back, its line does.
What the new text leaves out of the old note is the model's doing; the line shows the new text and Undo brings the old
one back. One fact replaces one note, and one message takes out one note, the last one asked for. A change of a named
note whose new words another note has already changes nothing, without a line.

*2c. Putting back.* (For a note that took another's place, the tools' cut does this already.) Undoing a turn puts the
earlier revision back only when the current one came from that turn;
otherwise the text stays and only the undone revision is dropped. The chat line's Undo restores where the note was
replaced and deletes where it was new. The Memory page gets "put this text back" in a note's history; its look
comes from the interface session, and it is a button in an existing view, not a new page.

Watched from 2b on and not built for: how often a note is saved whose text is nearly that of a note of unknown
origin (after a restore, section 9), as a count without a word of either.

Before 2a merges, section 10's set is run with the cases above added, and the number that must not rise is notes
saved where none should be.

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
