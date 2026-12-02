# Design note: remembered approvals (sites, then commands)

Status: proposal for the audit and the coordinator (v0.1.66-beta.1, loosening 1 of the restriction review, approved by
the user 2026-12-02). No code merges before the everyday-job baseline is on main.

## What changes

Two cards gain an "Always" choice. Each "Always" is a stored rule that the Settings page *Remembered answers*
(`RememberedAnswers.tsx`) lists and can take back, as it already does for apps and for trusted LAN devices.

### 1. Sites first

- **The card:** NET-a's site card (`net_policy.request`, today `conversation_only`) offers "This conversation" and
  "Always". "Always" stores a rule of kind `network`, target `network:<host>`, with the host as `normalize` writes it.
- **Only a listable host:** "Always" is offered only when `listable(host)` holds, so never for a public suffix, a bare
  TLD or an address. An address keeps today's card (this conversation only); a LAN device keeps its own trusted-device
  card.
- **Where it counts:** `judge` reads the rule as it reads `sandbox_allowed_sites` (a site and its subdomains within its
  own site, `_covers`). So a remembered site is `allow` and never reaches `outside_only`.
- **One list for the user:** Settings › Sandbox › Sites already holds hosts the user added by hand. Remembered sites show
  in *Remembered answers* with "taken back" there. The Sites list shows them too, marked "remembered from a card", so
  there is one place to see every site and nothing is stored twice. (Alternative: write "Always" straight into
  `sandbox_allowed_sites`. Rejected, because a rule keeps who gave it, when, and its use count, which the page shows.)
- **Code:** `network` leaves `_NEVER_ALWAYS` (its comment says "Always" waits for a page that lists it, and that page
  exists); `request()` gets an `always_label` and drops `conversation_only`. The Inbox's "Always allow" follows
  `always_from` as for apps.

### 2. Then commands

- **Which cards:** a layer-2 rule card (`approvals._command_request` with rules) offers "Always" only when **all** of
  these hold:
  - the reader reads the whole line (`reading(cmd)` understood: no `unreadable`, no hidden code);
  - every command in the line that matched a rule has a program and a verb the reader gives (`git push`,
    `npm publish`, `gh pr`);
  - none of its rules is `send-mail` or `send-message` (never offered for those, as the user asked);
  - the card isn't once-only for another reason (outside, remote, run_later, app_data, unsandboxed).
- **What "Always" stores:** one rule per (project, program, verb, rule) the line matched. The kind is `command`; the
  target is `cmd:<project root>|<program> <verb>|<rule>`, and the project root is the work folder's repository root,
  else the work folder. Never the command's text and never its arguments: `git push origin main` and
  `git push --force` are the same rule (`git-push` in this project). The page shows it as "git push · git-push in
  ~/code/arslan".
- **What it answers:** a later card in the same project is answered by the rules only when every (program, verb, rule)
  the new line matches has one. One unremembered part, and the card shows as today. An unread line never matches.
- **Never remembered:** `delete-outside` (an irreversible delete outside the work folder), as for send-mail and
  send-message (agreed with the coordinator, 2026-12-02).

### Both: what the page shows, and what a remembered site never answers

- **Every remembered answer shows when it was made and from which conversation, and can be taken back.**
  `permission_rules` has `created_at` and `created_from` but no conversation, so a rule gains `conversation_id` (a new
  nullable column, one migration, its number claimed in the registry as `docs/sessions.md` says). The page shows
  "remembered <when> in <conversation title>", linking to it while it exists. Rules made before (apps) show no
  conversation.
- **A remembered site answers only the site's own question:** NET-a's per-host judgment at the proxy and its card. It
  never answers a card that always asks: an "always ask" kind (`permissions._ALWAYS_ASKS`, `_ONCE_ONLY`), a command
  card for `send-mail`, `send-message` or `upload`, or the card to leave the sandbox. Those keep their own cards
  whatever host they name, because the rule lookup is by kind (`network`) and target.

## A run with nobody to ask (proposal)

- **Remembered sites count**, as the Sites list already does for a scheduled fire (`judge` reads it with nobody to
  ask). A site the user said "Always" to is no different from one they typed into Settings.
- **Remembered commands don't count.** A fire has no card today (ASK1-b: a rule card is refused and listed), and S1's
  rule ("with nobody to ask, nothing standing answers") stays for commands. The Inbox entry can say "remember this"
  only for the next interactive run.
- Both are stated in SECURITY.md next to S1.

## Tests (planned)

- Sites:
  - "Always" offered for `example.com` but not for `co.uk`, `com` or an address;
  - a remembered site is `allow` in another conversation;
  - taking it back in Settings makes it `outside_only` again;
  - the Inbox's "Always allow" stores the same rule.
- Commands:
  - "Always" offered for `git push origin main`, but not with `mail`, an unread line, or under the outside card;
  - the rule answers `git push --force` in the same project and not in another project;
  - one extra unremembered part shows the card;
  - taking it back.
- Fires: a remembered site lets a fire reach it; a remembered command doesn't answer a fire.
- The audit's ordinary positive cases on top, and a max review.
