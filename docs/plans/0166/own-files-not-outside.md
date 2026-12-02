# Loosening (3): the user's own work-folder files are not outside content for the network rules

Design note, 2026-12-02. Approved by the coordinator on 2026-12-02; the audit's read pending. Max review (network rules).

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
   - its **ctime predates the start of this conversation's work.** That's the root conversation's first message, so a sub-session or side chat counts from its parent's start. ctime can't be set back, so a file a command of this conversation wrote, downloaded, cloned or unzipped (or that anything changed since) is not the user's own.
   - it is a regular file read directly: no link, nothing under a left-out or secret path. The file tools already refuse those.

   `own` is kept out of what the model reads, as `ran` is. A `search_files` that matched any file failing the test is not `own`.
2. **Two marks instead of one.** `untrusted` keeps `holder["seen"]` and adds `holder["network"]`.
   - `mark_external(text)` sets both and notes hosts, as today.
   - A new `mark_own_files()` sets only `seen`. It notes no hosts and doesn't add the conversation to `_outside`.
   - `_record_tool_result` calls `mark_own_files()` when the result is `own`, and `mark_external` otherwise.
   - `carried` (jobs, resumed tasks) and every other caller set both, as today.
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
- Any file the user or another program changed after the conversation began. That's conservative: an own file edited mid-conversation reads as outside until the next conversation.
- Everything outside the work folder, and every other outside tool.

## Tests
- A work-folder file older than the conversation, naming `api.example.invalid`: after `read_file`, `judge` gives `unknown`, not `outside_only`; `outside_seen` stays false; `external_seen()` (the any mark) is still true; lessons still treat the turn as having read outside.
- The same file written by a `curl` of this conversation: `outside_only`.
- An own file touched after the conversation began: outside.
- The same old file in Downloads: outside.
- A `search_files` matching one own and one new file: outside.
- An address spelling in an own file: the address rule isn't triggered.
- `recall`: still outside.
- `own` is absent from the model's feedback.

## Size
About 90 product lines:
- `file_tools`: `own` and the conversation start, cached per conversation;
- `untrusted`: the second mark;
- `tool_loop`: one branch (a hot file, small);
- `net_policy`: two call sites.

Plus tests. `command_gate` and the memory lane's files are untouched.
