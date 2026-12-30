# Finding a file by its name, and reading a PDF or an Office file (for the builder)

Status: the design session's page, 2026-12-24, written from the code at `ca5c749b7` (the cut "write only what was
read", which this builds on). Two PRs for v0.1.69, in this order. No new tool, no index, no store of his files.

## 1. What he gets

He asks where a file is, by a few words of its name, and Arslan answers from the folders it may read, as they are
at that moment. He asks what a deck, a report or a sheet says, and Arslan reads it. Neither needs a command, so
neither meets the sandbox or a card.

Today neither can finish without a command. `search_files` needs a text to look for inside text files, and its
`glob` only filters that search; `list_dir` shows one level. `read_file` answers "This is a PDF" or "a binary
file" for a PDF and for a Word, PowerPoint or Excel file, while the same kinds attached in the chat are read
(`extract.py`, `input_formats.py`, `ingest.py`). So a document Arslan finds by itself is not read by the tool
that found it.

## 2. Considered

- *A tool of its own for names.* Clearer to read, but one more name to choose from in every request, and the
  two searches share their walk, their closed folders and their budget. Not taken.
- *The system's own index.* It answers for the whole Mac, beyond the folders Arslan may read, and it is absent
  or stale on some Macs. Not taken.
- *An index of Arslan's own, or copies of his documents.* He decided that sources stay plain folders, read where
  they are. Not taken.
- *A page range as a new argument of `read_file`.* The cut this builds on already pages every long read by lines
  and says which part was shown. A document is paged the same way, and the part names its pages. Not taken.

## 3. PR A: `search_files` by name

1. `query` is no longer required: a call carries `query`, `glob` or both. With `glob` alone it looks at names
   and opens no file.
2. A `glob` without a wildcard means "the name holds this": `zubrimo` finds `Q3 Zubrimo deck v2.pptx`. Names are
   compared without regard to case and to the two forms a name's letters can be stored in. With a wildcard it is
   the pattern it is today.
3. Where it looks. With `path`: there. Without: the working folder first, then every other folder Arslan may
   read, each once. This differs from the search for a text, which stays with the working folder, because "where
   is it" is a question about the Mac and a walk over names costs little. The result names every folder it
   looked in, in order, and `complete: false` names the ones it did not reach.
4. What comes back: files and folders, each with its path, kind, size and the time it was last changed, the
   newest first, one hundred at most; beyond that, the note says there are more and how to narrow. A folder that
   macOS shows as one file (an app, a library of photos) is one entry and is not walked into.
5. The same rules as the walk has today: the folders it passes over, other apps' data, Arslan's own data, a
   folder he closed, and links, which are named and not followed. What `list_dir` shows of a file whose name
   marks it as a credential, this shows, and no more. The same budget of time; none of bytes, since nothing is
   read.
6. For the record of what was read, a call by name alone counts as `list_dir` does, not as a search for a text
   does. One test holds the two together, so that a change to one is a change to both.
7. When a search for a text finds nothing and it was complete, the note adds how many names under the same place
   hold the query, if any, and how to ask for them. One line, no second walk when ripgrep listed the candidates:
   then it is left out.

8. A presentation is not a key. `*.key` is the name of a private key and of a Keynote file, and a name on that
   list is left out of every listing, so his decks are not found. One function, used by `list_dir` and by this
   search alike, says that a `*.key` is a presentation and is listed, by what the folder says about it and with
   nothing opened:
   - it is a folder (a package), or
   - it is an ordinary file of 256 KB or more, which no private key is.

   It holds only when `*.key` is the one pattern of the list that the name matches, on the name as the list
   compares it: `id_rsa_deck.key` stays out. Anything else under that name stays out too: a link, and an ordinary
   file under 256 KB. So a small deck is still not found; the note of every search says, in fixed words, that
   names that key files have may be left out, so the answer is "none shown" and not "there is none". The same function
   gives both tools the kind, "package" for the folder.

   What stays closed: reading and writing a `*.key` file, and undo's checkpoint copies none, so nothing such a
   file holds comes out if the guess is wrong; its name does. A folder was never closed below its name, since
   only the last name of a path is judged, and is not now: closing everything under a listed name would close a
   Python environment in a folder called `.env`. The refusal to read a listed file says that Arslan cannot read
   a Keynote file, not that it is a secret; that text is chosen only after every check of a closed place, and
   only for a file that is listed, so it never tells whether a file exists where Arslan may not look.
   SECURITY.md says it in one line. Not in this cut: Arslan's own window, the Changes view and attaching a file
   still hide such a deck.

Tests, on an invented tree: a `*.key` folder and a large file are listed and found by both tools with the same
kind, and a small file, a link under that name and `id_rsa_deck.key` at any size are not; `read_file` refuses
every file of them, with the Keynote text only for a listed one inside a readable folder; a name found by a part
of it, in another case, and in the other stored form; the newest first; the cap and its note; a closed folder,
another app's data and Arslan's own data never listed; a link named and not followed; the budget's end names
what was not reached; nothing is opened (a file that cannot be read is still listed); the two calls of rule 6
set the record alike; the schema refuses a call with neither `query` nor `glob`.

## 4. PR B: `read_file` reads a PDF and an Office file

1. Kinds: a PDF, and the Word, PowerPoint and Excel files the attachment readers read today. `read_file` gives
   their text through those same readers, from the file it already has open after its checks: nothing opens the
   path a second time. No new parser.
2. The text carries the readers' own marks of place (a page, a slide, a sheet and its cells). It is paged like
   any long read, by `offset` and `limit` in lines, sized to what this turn's model is shown. `pages_read` names
   the lines and, for a PDF, the pages they cover: "lines 1-310 of 2,480 (pages 1-12 of 80); offset 310 goes on".
3. What a reader left out is said in the same place and never only inside the text: a scan read to the page
   where the recogniser stops, pages that have no text of their own, a sheet cut at the reader's limit. A
   document with no text at all says so, with its page count, and returns no invented line.
4. Reading a document again for its next part must not read the whole of it again each time. The text of the
   documents a conversation read last is kept in memory, keyed by the file's version (`last_read`), a few
   documents at most, and dropped when the conversation's reader is dropped or at a restart. Nothing is written
   to disk.
5. A document that does not finish in a bound of its own, well under the two minutes every tool has, ends the
   call with that said and with its size, and none of its work goes on afterwards, but for one thing: the
   recognition of the one page being looked at still finishes in the server, since a thread can't be ended. The
   bound counts from when the document's turn comes; the wait for its turn has a bound and words of its own. A
   scan whose pages don't fit in the time gives the ones it has, names the others as not read for want of time,
   and says at which line the next call goes on with them. How that is kept (a child
   process, or checks inside the reader) is the builder's choice, and it is shown on a file made to be slow.
   The limits on size that the readers have today apply, and passing one is said with the file's size.
6. The text is outside content, as `read_file`'s is. A document under a credential's name, or in a place that is
   masked, is not read by a reader: it keeps the answer it has today.
7. `write_file` and `edit_file` do not write over a file that is not text now. A document that was read counts
   as read, so without this rule a write would replace a deck by plain text. The refusal names the kind and
   what works instead: a new file, or a command that writes that format. This holds for every file that is not
   text, read or not, and it is checked on the file as it is at that moment.
8. The words that say otherwise are changed in the same PR: `read_file`'s description, and the note on a cut
   attachment (`extract._cut_note`), which today tells the model that the original cannot be read.
9. Kinds that stay unread say what they are by name (an older Office file, a Keynote, Pages or Numbers file, an
   archive) in place of "a binary file", and say that a command can convert them.

Tests, on invented documents: each kind read, with its marks of place; a long PDF paged to its end, each part
naming its pages, and no part read twice from the file; a scan longer than the recogniser's limit says where it
stopped; a file changed between two parts is read anew and says so; a document made to be slow ends within the
bound and leaves nothing running; a document with a credential's name is not parsed; a write over a document is
refused and the file is unchanged; the same document attached and read by `read_file` gives the same text.

## 5. Not in these cuts

- What a slide or a page looks like. Text only; a picture of a page stays with the attachment path and the
  built-in browser.
- A scan beyond the recogniser's page limit. The result says where it stopped.
- Keynote, Pages and Numbers files, and the older Office formats.
- Remembering where things are from one conversation to the next. That belongs to the memory design.
- Changing a document. A command does that, as today.

## 6. Review, and what is watched

PR A: an ordinary review. PR B: a review at the highest effort, since parsers run on files the model chooses and
the result is outside content.

Measured in each PR on the builder's Mac, on invented trees and documents: the time of a walk over names in a
folder of a hundred thousand entries; the time of the first part and of a later part of a long document.

Watched in the first beta that carries them, as counts only: commands whose first word is a tool for finding
files or for reading these kinds, before and after; and `read_file` calls that met a kind it still does not
read, by kind.

Acceptance for the pair, on an invented folder with a stand-in model: "where is the deck about X, and what does
its fifth slide say" ends with the right path and the slide's text, with no command and no card.
