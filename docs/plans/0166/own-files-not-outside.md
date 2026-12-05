# Loosening (3): the user's own work-folder files are not outside content for the network rules

> **Moved to beta.2 (2026-12-02).** Beta.2 replaces the date-based rule here with a copy-based one: `own-files-beta2.md`. This note and its invariants stay as the record of the beta.1 rounds.

## Invariants (written first after max round 2; every fix and test is against these)
A file counts as the user's own for the network rules only when all of these hold. If anything can't be read, it isn't
own.
- **I1. Identity, never path text.** Where a file or folder is, whether a folder is the home folder, Downloads, Desktop,
  Documents, `~/Library` or a Trash, and whether one is inside another: all decided by device and inode (as
  `os.path.samefile` does), compared along the chain of real parents. Never by comparing path strings, so a case
  spelling (`~/downloads`), a firmlink spelling (`/System/Volumes/Data/Users/…`) or a link can't change the answer.
- **I2. Every folder dated, the work folder included, on one device.** Every folder from the work folder itself down to
  the file has a date added (`ATTR_CMN_ADDEDTIME`) earlier than the conversation's start. That folder, the file and the
  work folder are on the same device. A folder that is unreadable, or missing the attribute, makes the file not own.
  This covers `mv app app.old && mv ~/Downloads/app app` (the work folder replaced), a folder moved in, and another
  volume or snapshot mounted inside the work folder.
- **I3. Live facts per scope.** The work folder's file system (`statfs`: APFS or HFS+ only) and identity are read when
  the scope is made, for that scope. Nothing is cached across scopes, because device numbers are reused after a detach.
- **I4. The file itself.** It is a regular file reached by its real path (no link), its ctime is older than the start,
  or it is still exactly what this same conversation's own file tools left (identity and times), written over an own
  or absent file.
- **I5. Wide folders have no own files.** Nothing is own when the work folder is the home folder, or is, holds or is
  inside Downloads, Desktop or Documents, or is inside `~/Library` or a Trash. No file inside `~/Library` or a Trash is
  own. All of it is decided by I1.

Measured on this Mac: renaming a folder in place keeps its date added, so a project folder the user renames stays own.
Moving a folder into another one gives it a new date added, while its contents keep theirs.

Design note, 2026-12-02. Approved by the coordinator on 2026-12-02. The audit read it at efb16f0d and its points are folded in below ("The audit's read"). Max review (network rules).

The user approved the loosening on 2026-12-02. Nothing merges before Exec's everyday-job baseline is on main.

## Today (main)
- `read_file` and `search_files` carry the `outside` trait (`tool_defs/files.py:35`). So does `recall`, which `_OUTSIDE_TOOLS` covers. In `tool_loop._record_tool_result`, each of these calls `untrusted.mark_external(raw_payload)`, which does two things:
  1. `holder["seen"] = True`, the turn's one outside mark;
  2. `net_policy.note_outside(conversation_id, text)`. This adds the conversation to `_outside` (`outside_seen(cid)` is then true for the rest of it) and records every listable host the text names as **outside-only** for it.
- **The network rules that follow.** NET-a's `judge` (`net_policy.py:598-624`) refuses a host named in outside content (`outside_only`). The address rule then refuses any address spelling the user didn't name, from that turn on (`turn_seen`, the proxy's `run.seen`, `untrusted.turn_so_far`), or from the conversation's first outside mark on (`outside_seen`). `offer` (`:807`) asks for those hosts. So a project's own `README` or script that names `api.example.com` makes that host outside-only, and the project's own build then fails at the proxy.
- **The same mark also gates:**
  - learned lessons and Arslan's own notes taking effect at once (`tool_loop` `result["external_seen"]` → `_learn_after`, `memory_tools_v2:332`);
  - the `<turn_tools>` outside line that the skill-save flag reads (`skill_forge._conversation_read_outside`);
  - a sub-session's or job's `outside_seen` (`task_tools:44,72`, `schedule_tools:109`);
  - `runs.read_outside`, which is INB2's "about you" allowlist (`read_file` is off the allowlist anyway, via `known_local`);
  - `command_gate`'s S2a-1 path (`:195`, `:253`), which runs only with NET-a's switch off.

## Proposal
1. **The file tools say whether what they read is the user's own.** `ReadFileExecutor` and `SearchFilesExecutor` add `own: true` to their result when every file read meets all three conditions:
   - it is inside the run's **work folder** (`workspace_dir_for_run`, subtree). Not Desktop, Documents or Downloads: Downloads especially is where outside files land.
   - its **ctime predates the start of this conversation's work**, or **the only thing that has changed it since is this conversation's own file tools** (the audit's MUST, below). The start is the root conversation's first message, so a sub-session or side chat counts from its parent's start. ctime can't be set back, so a file a command of this conversation wrote, downloaded, cloned or unzipped (or that anything else changed since) is not the user's own.
   - **This conversation's own writes.** After a `write_file` or `edit_file`, the file's identity and times (device, inode, ctime, mtime, size) are recorded for the root conversation, but only when the file was own or absent just before that write. A later read whose file still matches that record is own: the text came from the model, and the file was the user's own before. Any other change (a command, an app, a sync) moves ctime, so the record no longer matches and the file is outside again. A file the file tools created reads back as own. A downloaded file the model then edits stays outside: it wasn't own before the edit. The record is in memory, so after a restart such a file is newer than the start and reads as outside. That errs toward outside.
   - it is a regular file read directly: no link, nothing under a left-out or secret path. The file tools already refuse those.

   `own` is kept out of what the model reads. A `search_files` whose matches are all in own files is `own`. A mixed one carries `outside_text`, the matches from files that aren't own (the audit's SHOULD). The tool loop records only that text, so the hosts in the own files' snippets aren't recorded. `own` and `outside_text` are read from `read_file` and `search_files` results only: any other tool's result with those keys is treated as outside, as today.
2. **Two marks instead of one.** `untrusted` keeps `holder["seen"]` and adds `holder["network"]`.
   - `mark_external(text)` sets both and notes hosts, as today.
   - A new `mark_own_files()` sets only `seen`. It notes no hosts and doesn't add the conversation to `_outside`.
   - `_record_tool_result` calls `mark_own_files()` when the result is `own`, `mark_external(outside_text)` for a mixed search, and `mark_external(raw_payload)` otherwise.
   - `carried` (jobs, resumed tasks) and every other caller set both, as today.
   - A carried run keeps the network mark apart as well. A turn that read only own files sets the run's `seen` but not its `network` (`end_turn`), so the run's next turn (a background job's) doesn't record the conversation as outside (`track_turn` calls `note_outside` only on the network mark). Found while building; without it the loosening would end after a job's first turn.
3. **The network readers read the network mark.** `external_seen(network=True)` and `turn_so_far(network=True)` are used in `net_policy` only, at `:658` (the proxy's `run.seen`) and `:807` (`offer`). Every other reader keeps `seen`.

## Which effects go, and which stay
| Effect | After reading the user's own files | Why |
|---|---|---|
| Hosts named there become `outside_only` (the host record) | **goes** | the approved loosening |
| The conversation becomes `outside_seen` (the address rule for the rest of it) | **goes** | the same record (`_outside`); it's set only by `note_outside` |
| The turn's address rule (`run.seen`, `offer`) | **goes** | the same rule within the turn; reads the network mark |
| Lessons and own notes taking effect at once | stays | a project file can still carry text someone else wrote (a cloned repo's README); kept as is |
| The skill-save flag (`<turn_tools>` outside line) | stays | same reason |
| A sub-session's or job's `outside_seen`; `runs.read_outside` (INB2) | stays | same reason; INB2's allowlist excludes `read_file` anyway |
| `command_gate`'s S2a-1 path (NET-a switch off) | stays | the Hands lane's file; only with the switch off. A follow-up if the user wants it |
| `recall` | stays outside | it returns stored memory, which can hold text taken from the web: not a file in the work folder |

## What still counts as outside
- A file a command of this conversation brought in: a clone, a download, an unzip of one. It is newer than the conversation's start, so it isn't `own`.
- Any file the user, a command or another program changed after the conversation began. That's conservative: an own file the user edits mid-conversation reads as outside until the next conversation. This conversation's own file-tool writes are the exception (above).
- Everything outside the work folder, and every other outside tool.
- Outside the sandbox (NET-a switched off, or a command run outside it), the older rule keeps the any-outside mark (`command_gate`, the Hands lane): own files still count there.

## The audit's read (efb16f0d), folded in
- **MUST, built:** Arslan's own edit no longer turns the user's file into outside content (the write record, above). Test: `read_file`, `edit_file`, `read_file` again; the project's host is still not refused, and `outside_seen` stays false.
- **SHOULD, built:** a mixed `search_files` records only the text from files that aren't own (`outside_text`).
- **Measured on macOS 27.2.1 (APFS, throwaway files in a scratch folder):**
  - (a) The checkpoint's save at the first write (`checkpoints.ensure`, method `clonefile`) leaves the source files' ctime, a subfolder's and the root's unchanged. So the first command doesn't make every file "changed since".
  - (b) Reading a file, `mdls`, a Quick Look thumbnail (`qlmanage -t`), `chmod` to the same mode and an atime-only `touch -a` leave ctime unchanged. Writing an extended attribute moves it: `com.apple.lastuseddate#PS` (the attribute macOS keeps a document's last opening in) and `com.apple.quarantine` (a download's mark) both did. So a file that gets one of these during the conversation (a document opened in an app, for example) reads as outside until the next one. That errs toward outside, but the user may find it looks random. Not measured: whether a given app writes `lastuseddate` on open. Testing that means opening an app in the user's session, so I left it to the coordinator.
- **Residual, stated plainly** (here and in SECURITY.md): a file anyone, Arslan included, brought into the work folder in an earlier conversation counts as the user's own in the next one. A repository cloned yesterday reads as own today. What's given up is only the proxy's refusal for the hosts such text names. Lessons, notes, the skill-save flag and the sub-session marks still treat it as outside content. The audit will tell the user.
- **Off this PR, for the restriction list:** `cat README.md` through `run_command` never set the mark, so the file tools were stricter than a shell read all along. This change levels them for own files only. The same gap for files that aren't own (a downloaded page read with `cat`) stays on the restriction list.

## Max review round 1 (2ff5c4b), folded in
The reviewer found four ways outside text could count as own, each probed through the real file tools. All four are
fixed, each with a test:
1. **Sub-session and commander.** The write record is now kept per conversation, as the host record is (`net_policy`).
   The start stays per root. A sub-session's write isn't its commander's own, nor the reverse; only the writer's own
   conversation reads its write as own.
2. **A folder moved in during the conversation** (`mv ~/Downloads/repo .`, a Finder drag, an earlier Safari unzip). On
   APFS a moved folder's files keep their ctime, but the folder gets a new date added. Every folder between the work
   folder and the file must now have a date added (`ATTR_CMN_ADDEDTIME`, `getattrlist`) before the start. If it can't
   be read, the file isn't own. Measured on this Mac: the moved folder's date added is the move's time; the folders and
   files inside keep theirs. A file whose write record matches stays own.
3. **FAT or exFAT.** ctime equals mtime there, which `touch -t`, `curl -R`, `unzip`, `tar -xp` and `cp -p` set back.
   Files are own only where `statfs` reports `apfs` or `hfs`, write records included (an identity can be forged where
   ctime can be set).
4. **A wide work folder.** Nothing is own when the work folder is the home folder, or is, holds or is inside Downloads,
   Desktop or Documents, or is in `~/Library` or a Trash. No file in `~/Library` or a Trash is own.

The reviewer's surviving mutants are now caught:
- `func.min` → `max` (a two-message test);
- dropping `root_of` (a sub-session test);
- dropping the before/after identity check (a test that changes the file during the read-back);
- dropping `outer["network"] = True` (nested carried runs).

A start read as naive local time is caught by a test that sets `TZ` west of UTC, so it fails on a UTC machine too.

## Max review round 2 (6916a9b), fixed against the invariants
- **I2, the work folder itself.** Its own date added is checked too. `mv app app.old && mv ~/Downloads/app app` is
  outside.
- **I1, identity, not path text.** Wide and private folders are found by device and inode, up the real parents.
  `~/downloads/project` and `/System/Volumes/Data/Users/…/Downloads/project` have no scope; neither does
  `~/library/app`. A work folder that is the home folder, or holds it, has none.
- **I2, one device.** The file and every folder up to the work folder are on the work folder's device. A volume or
  snapshot mounted inside is outside. The test stubs the device number; it mounts no disk.
- **I3, live facts.** `statfs` runs for every scope, with no cache by device number.
- **Unreadable means not own.** A failed `getattrlist`, or one that doesn't return the date added, makes the file not
  own. The reviewer's two surviving mutants are caught.
- **The trash.** Trash names match in any case.

## Tests
- A work-folder file older than the conversation, naming `api.example.invalid`: after `read_file`, `judge` gives `unknown`, not `outside_only`; `outside_seen` stays false; `external_seen()` (the any mark) is still true; lessons still treat the turn as having read outside.
- `read_file`, `edit_file`, `read_file` again: still own, the host still not refused. A file `write_file` created reads back as own.
- An own file a command changes after an `edit_file`: outside. A downloaded file the model edits: still outside.
- A mixed `search_files`: only the other file's host is recorded; the own file's host isn't.
- A result from another tool that says `own`: outside.
- The same file written by a `curl` of this conversation: `outside_only`.
- An own file touched after the conversation began: outside.
- The same old file in Downloads: outside.
- A `search_files` matching one own and one new file: outside.
- An address spelling in an own file: the address rule isn't triggered.
- `recall`: still outside.
- `own` is absent from the model's feedback.

## Size
As built: about 200 product lines, comments included.
- `own_files` (new): the rule, the conversation start (cached per root conversation) and the record of the file tools' writes.
- `file_tools`: `own` on `read_file`, `own` or `outside_text` on `search_files`, and the write record in `write_file`/`edit_file`.
- `untrusted`: the second mark, carried runs included.
- `tool_loop`: one branch, plus the two keys kept from the model (a hot file, small).
- `net_policy`: two call sites.
- SECURITY.md: the residual, stated plainly. That's the Hands lane's file, so I added one bullet and flagged it to the coordinator.

Plus tests. `command_gate` and the memory lane's files are untouched.
