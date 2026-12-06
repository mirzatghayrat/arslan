# Loosening (3) for beta.2: "own" is known from a copy, not inferred from dates

Design note, 2026-12-02 (the audit's two calls folded in the same day). #1102 moved to beta.2 (the coordinator's decision, on the audit's reasoning): every max round
found another way for a date to be old on a file that had just arrived. The beta.1 work (invariants I1-I5, rounds 1-3)
stays on the branch; the note it came from is `own-files-not-outside.md`. Max review applies (network rules).

## The rule
A file read by `read_file` or `search_files` is the user's own, for the network rules only, when it is in the
conversation's **baseline copy** of the work folder and either
1. it still equals that copy, byte for byte; or
2. its only change since is this same conversation's own file tools (`write_file`/`edit_file`), written over a file that
   was own, or that wasn't there.

Anything else is outside content, as on main today:
- a path not in the copy;
- a file different from its copy;
- a file somewhere no copy was taken: another volume, a left-out folder (`node_modules`, `.venv`, `build`, …), a
  protected or secret path, a file the copy couldn't save, or a copy that was skipped (too large, low disk) or has
  expired.

What reading an own file changes is unchanged from the beta.1 design: no sites are recorded from it, and the address
rule isn't started. Lessons, notes, the skill-save flag and the sub-session marks still treat it as outside content.

## The baseline copy
- **What it is.** A copy of the work folder taken by the checkpoint machinery (`_copy_tree`: APFS clones, the same
  left-outs, the same limits). It belongs to the conversation, not to a run's undo. It is kept under Arslan's data folder,
  which sandboxed commands can't write.
- **When it's taken.** Once per conversation, before the first thing the conversation does in the work folder: its
  first write or command (a run's checkpoint already does that, and its copy can serve), **or its first `read_file` or
  `search_files` there, whichever comes first** (the audit, 2026-12-02). The common flow reads first and runs second
  (read the README, then build); without the read trigger every read-first file would be outside, which is the case the
  loosening is for. A read is always judged against a copy taken before it.
- **What breaks the baseline.** If anything that can change the work folder ran in the conversation before a baseline
  exists, the conversation gets none, and nothing is own for it. "Anything" is every tool call except a short allowlist
  of read-only tools (`read_file`, `list_dir`, `search_files`, `recall`, `update_plan`, the web reads, whose saves go to
  Arslan's data folder). That covers a command, a write, an MCP tool, a sub-session or job it started, or a skipped save.
  The same goes for a baseline save that fails or is skipped.
- **How long it's kept.** While the conversation is live (its newest message under KEEP_S, 7 days), and within the
  checkpoint quota. When it goes, nothing in that conversation is own any more. That errs toward outside.
- **Sub-sessions and side chats** each have their own baseline, of their own work folder. A sub-session's read of the
  commander's workspace isn't in its copy, so it is outside.

## What still counts as the user's, stated plainly (the residual)
Whatever was in the work folder when the baseline was taken counts as the user's, whoever put it there: a repository
cloned yesterday, or a file another conversation brought in an hour ago. The copy makes "since the conversation began"
exact, but it can't say who wrote what before that. **Narrowing (the audit, 2026-12-02):** a file whose live copy
carries `com.apple.quarantine` (browsers, Mail, AirDrop and most downloaders set it) is outside even when it equals the
copy. The mark is one more "outside" signal only, never evidence of "own": a file without it is judged by the copy
alone, exactly as if the check didn't exist. It's cheap: one xattr read.

## I1-I5 as consequences
- **I1 (identity, not path text):** equality is by content at the same relative path under the copy's root. A link is
  judged by its target and must still resolve inside the work folder. The wide-folder test (I5) keeps comparing by
  identity.
- **I2 (folders dated, one device):** no longer needed as a rule. A folder moved in after the baseline isn't in the copy.
  A volume mounted inside the work folder isn't in it either, because the copy's walk stays on one device (to be
  confirmed as a test). The date-added code goes.
- **I3 (live facts):** no cached volume facts at all. A work folder on another volume than Arslan's data has no copy
  (`other_volume`), so FAT and exFAT drop out.
- **I4 (the file itself):** replaced by equality with the copy, or this conversation's write record.
- **I5 (wide folders):** kept as is, by identity. The home folder or one holding Downloads, Desktop or Documents gets no
  baseline, nor do ~/Library and a Trash. Usually the copy's own limits refuse these anyway.

## Cost, to measure in beta.2
- **Taking the baseline:** one clone walk of the work folder per conversation, the same cost as a run's first save. That
  is usually under 2 s (SLOW_S is logged), and capped at 20,000 files or 5 GB, past which there is no copy and nothing is
  own.
- **Each read:** size first, then a hash of both sides when the sizes match. Results are cached per conversation by the
  live file's (dev, ino, ctime, mtime, size). The copy is a clone and never changes.

## What carries over from the beta.1 branch
`untrusted`'s two marks, carried runs, the tool loop's branch for `own`/`outside_text` (two file tools only), the two
`net_policy` readers, the per-conversation write record (`note_written`, its read-back check), the mixed-search rule,
the I5 identity checks, and most of the tests (sub-session, two-message, time zone, write record, nested runs). Dropped:
date added, `statfs`, the ctime rule.

## Tests (beta.2)
- Read first, then a command reaches the project's host (the baseline taken at the first read).
- A read before any baseline takes it; a command before any baseline breaks it, so nothing is own.
- A file a command downloads after the baseline is outside.
- A folder moved in after the baseline is outside, and so is a volume mounted inside.
- A file differing from its copy by one byte is outside.
- A left-out folder (`node_modules`), a skipped save (too large, other volume) and an expired copy all mean nothing
  is own.
- An MCP call before the baseline means nothing is own for the conversation.
- A quarantined file is outside even when it is unchanged; a file without the mark that differs from its copy is still
  outside (the mark never makes a file own).
- Sub-session ↔ commander; a write record surviving a restart (the copy persists, the record doesn't: then the file is
  outside).
- The beta.1 tests that still apply.
