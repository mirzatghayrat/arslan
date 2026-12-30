# A project holds files, not types (for the builder)

Decided on 2026-12-24 after the max review of #1378. It changes that cut before it merges and is for v0.1.69.

## 1. The rule

Putting a material into a project is the permission for that project's conversations to use it, with whatever
model they run on. The permission therefore has to be given for the thing he put in, and for nothing else. One
function still answers who may see what (`knowledge.linked_collections` today), and it answers with materials.

## 2. What is there (read at `4561fdfdf`)

- The Materials page files what it is fed by type: the window finds or makes one collection per type by its name
  (`web/src/lib/feed.ts`), and makes no other.
- A project holds collection ids (`projects.collection_ids`), and retrieval takes every chunk of those
  collections. So a file added to a type later, for anything, goes to a project that was linked to that type.
- A material has no row of its own. It is the chunks of one collection that share a `source`, a name of at most
  200 characters. A second file of the same name in the same type is appended to the first and is one material.
- Deleting a collection does not take its id out of the projects that hold it, and SQLite gives a deleted
  highest id out again.

## 3. Considered

- **Say it in two places and keep types.** Not taken: it describes the gap and leaves it open.
- **A collection of its own for every project, files copied into it.** No link table, but a file is then in two
  places. Deleting it on the Materials page leaves the project's copy, which still goes to the model. Not taken.
- **A link from the project to the name of a material.** Smallest, but a name is not a file: the next file of
  that name in that type would join the project unasked. Not taken.
- **A material is a row, and a project links to rows.** Taken.

## 4. The design

1. **A material is a row** (`materials`: id, collection, name, when added). Every feeding makes a new one, also
   under a name that is there already. Its chunks carry its id. Ids are never given out twice (`AUTOINCREMENT`).
2. **A project links to materials** (`project_materials`: project, material). `projects.collection_ids` goes,
   and with it the choice of collections on a project. The API refuses a project body that carries it.
3. **One rule, as before.** The function of section 1 returns the material ids of the turn's project, under the
   conditions it has today, and is read again at every retrieval and every replay. Retrieval, the search of
   materials being built and the replay check all take their scope from it and from nowhere else. No request
   names a collection or a material to search in.
4. **Adding.** In the project, "Add materials" either picks materials that are there or feeds a new one straight
   into this project. A new one is still filed by its type, so the Materials page shows it, and its row and its
   link are written in one commit: after a crash it is in the project or it is nowhere. A material fed on the
   Materials page is in no project until he puts it in one.
5. **Deleting.** Deleting a material deletes its chunks, their search rows and its links in one commit, and the
   same when a collection is deleted. Taking a material out of a project deletes the link only. Both count from
   the next request.
6. **What was linked before** (migration 0115, which has not shipped): every existing material gets a row, one
   per collection and name as they are listed today. A project that held a type holds, from then on, the
   materials that type had at that moment and none added later. The notice that 0115 shows once says so and says
   how many there are. Chunks from before collections, which belong to none, get no row and can be linked to
   nothing.
7. **A backup from an older version** that still carries collection ids on a project is restored by the rule of
   point 6, against the materials of the backup, never against what was added since.
8. **The Materials page** stays sorted by type and lists by name, as today. Two files of one name are one line
   there and two in a project's picker, each with the day it was added. Deleting the line deletes both.

As built (2026-12-24): taking a material out of a project, or deleting it, stops work that is running in that
project, since a turn may hold its passages: the turn stops before its next request and says why. The answer to
the take-out names the conversations, the window says so with a link, nothing is asked first, and Undo puts the
material back but does not start the work again. He goes on by sending his message again.

## 5. Tests

- A material fed after the link, into the same type and under the same name as one the project holds, is not
  returned to that project: through retrieval, through the search of materials, and in a sub-session, a side
  chat, a quick question and a scheduled run of the project.
- After 0115 on a store with a linked type, the project returns what it returned before, and a material fed
  afterwards is not among it.
- A deleted material is returned to no project, and a material made after it never takes its id or its links.
- A material taken out of the project is gone from the next request, and a replay of an earlier turn fails its
  check.
- A crash between a new material's row and its link leaves it in no project.
- One test names every place that reads a chunk for a model and fails when one of them does not take its scope
  from the one function.

## 6. Not in this cut

- The Materials page saying which projects hold a file, and listing two files of one name apart.
- A project that is marked done, paused or dropped still gives its materials to its conversations; archiving it
  stops that. The marks say where the work stands, not who may read. The page of the project says the first half.
  It does not mention archiving, since the window has no button for it yet; `SECURITY.md` says the whole of it,
  and the sentence comes to the page with the button.
- A summary that folds a reply which repeats a passage of a material loses the mark that the passage came from
  outside. That is so for web pages too and is a finding of its own.

## 7. Review

A max review, since it decides what goes to a cloud model. The picker is built from a playable mock first.
