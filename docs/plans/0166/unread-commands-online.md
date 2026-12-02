# Design note: commands Arslan can't read go online, judged by destination

Status: proposal for the audit and the coordinator (v0.1.66-beta.1, loosening 2 of the restriction review, approved by
the user 2026-12-02). It replaces S1-R3 and unblocks R4. It builds on remembered approvals (the other note). No code
merges before the everyday-job baseline is on main.

## Today

A command whose only rule is `unreadable` runs in the sandbox **offline** with no card (`_runs_offline_unread`,
OFFLINE_UNREAD_NOTE). So `npm install` behind a variable, a Python one-liner that fetches, or most build scripts fail
for want of the network, and the model is told to ask again with `network: true`, which shows a card.

## Proposal

- **Online, through the proxy, with no card.** The same branch runs the command in the sandbox online, through the
  proxy. The proxy judges each connection by its host (NET-a, `admits`).
- **The safety property.** For an unread command, a host that is only `unknown` doesn't pass silently, as it does for a
  read one. The run is marked `unread` (a new field on `net_policy.Run`), and `admits` lets such a run reach only
  `allow` hosts: package registries, Settings › Sites, sites the user named in this conversation, remembered sites
  (note 1), and this conversation's grants. `unknown` and `outside_only` are refused and kept on the run (`refused`).
- **First contact asks.** After the run, NET-a's card (`offer`) asks about the hosts it refused, with "This
  conversation" and "Always" (note 1), and the model reads the answer and runs again. So a send in a spelling the reader
  can't read reaches only sites the user approved, and an ordinary unread build reaches its registries on the first try.
- **Stays offline, as today:**
  - plan mode (B5's read-only profile);
  - wrap-up's commands;
  - a scheduled run with nobody to ask (no card can follow, and S1 holds);
  - a sub-session;
  - and while the "judge each site" switch is off, since there would be no per-host judgment.
- **Unchanged:** the working folder must not be home (ruling 7), "Ask every step" still asks, and `network: true` still
  shows today's card.
- **SECURITY.md:** U1 (unread commands run offline) is rewritten to the property above. The note to the model says what
  was refused and that the user is being asked.

## Before and after

The audit's 52 synthetic commands (31 clean, 5 card rule, 16 unread on main) become a fixture. For each, the PR records
before and after: card or no card, offline or online, and the hosts reached through a stub proxy. The 16 unread go from
"offline" to "online, `allow` hosts only". The other 36 are unchanged.

## Tests (planned)

- An unread command reaches a package registry and a Sites host, and is refused an `unknown` host (where a read
  command reaches it). The card follows with "Always".
- After "Always", the same unread command reaches that host.
- Offline still: plan mode, wrap-up, a fire, a sub-session, the switch off.
- The 52-command fixture.
- The audit's ordinary positive cases on top, and a max review.

## Risks named

- Something the reader can't read can still reach any `allow` host, a package registry included (an upload to a
  registry is the same as for a read `npm publish` without its rule). Kept, as for read commands.
- A first contact costs one card and one rerun; remembered sites make it once per site.
