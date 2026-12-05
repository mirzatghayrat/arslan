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
- **Package hosts are `allow` for an unread run too** (`PACKAGE_HOSTS`: PyPI and its files host, npm, yarn, crates,
  the Go proxy and sum database, RubyGems, GitHub and its archive and release hosts), so `pip install`, `npm install`,
  `uvx` and `go get` work on the first run.

## Hold the connection, or refuse then offer (the coordinator's question)

- **Holding.** The proxy keeps a connection to an `unknown` host open while the user answers a card, like a firewall
  prompt, with a timeout, then lets it through or refuses it. The first run succeeds with no rerun. But the proxy has
  no card surface of its own: it would need the run's conversation and job asker carried to its connection task, a
  pending-card registry keyed by run and host (so ten connections to one host make one card), a timeout shorter than
  the tools' own (pip's is 15 s, curl's is none, git's is long), and the card closed if the run ends first. Most of that
  is new and touches the proxy's connection path, the most sensitive part of NET-a.
- **Refuse, then offer** is what NET-a does today for `outside_only`. The run fails where it first reaches an unapproved
  host, the card follows with "Always", and the model reruns.
- **For beta.1: refuse, then offer.** The cut is the end of 12-06, and holding is several days of proxy work that needs
  its own review. **The cost, named:** the first time an unread command reaches a site the user hasn't approved, that
  run fails and is run again after the card: one extra run per new site, never twice for the same site once it's
  remembered. Package hosts, Sites, named and remembered sites never cost it. Holding is proposed for beta.2.
- **Stays offline, as today:**
  - plan mode (B5's read-only profile);
  - wrap-up's commands;
  - a scheduled run with nobody to ask (no card can follow, and S1 holds);
  - a sub-session;
  - and while the "judge each site" switch is off, since there would be no per-host judgment.
- **`network: true` takes the same path** (the audit, 2026-12-02): an unread command with it runs online through the
  proxy as above, with no card, instead of today's card. Otherwise the flag would make things worse than leaving it out,
  and models set it out of habit. Tested.
- **Unchanged:** the working folder must not be home (ruling 7), and "Ask every step" still asks.
- **SECURITY.md:** U1 (unread commands run offline) is rewritten to the property above. The note to the model says what
  was refused and that the user is being asked.

## Before and after on the 52-command fixture, and the video-download job

- **The fixture:** the audit's 52 synthetic commands (31 clean, 5 card rule, 16 unread on main) become a test fixture.
  For each command the PR records before and after: card or no card, offline or online, and which hosts a stub proxy
  let through or refused. Expected: the 16 unread go from "offline, no card" to "online, no card, `allow` hosts only".
  The other 36 are unchanged, and a test pins that.
- **The video-download job** (an everyday job from the baseline): a download through `yt-dlp` or a script around it.
  The reader often can't read the line, so it ran offline and failed today. After the change:
  - first run: it reaches its package host to install, if needed; the video site and its media CDN are `unknown`, so
    they're refused and the card asks;
  - after "Always" for the site and its CDN: the rerun downloads, and later runs need no card.
  The PR records the job's before and after, the number of cards and the number of runs.

## Tests (planned)

- An unread command reaches a package registry and a Sites host, and is refused an `unknown` host (where a read
  command reaches it). The card follows with "Always".
- After "Always", the same unread command reaches that host.
- Offline still: plan mode, wrap-up, a fire, a sub-session, the switch off.
- The 52-command fixture.
- The audit's ordinary positive cases on top, and a max review.

## Risks named

- **What the change really allows, and what the new U1 in SECURITY.md says:** an unread command can send to any
  `allow` host with no card, because a read send meets its send rule and card, while an unread one meets none. The
  built-in `allow` list includes hosts that accept writes from whoever holds a token: GitHub's API, the npm registry,
  crates.io and RubyGems. So an unread command holding such a token could publish or push there with no card. That's
  narrower than what a read command can already do to an `unknown` host (reach it with no card), so it's accepted, and
  U1 states it in these words.
- A first contact costs one card and one rerun; remembered sites make it once per site.
