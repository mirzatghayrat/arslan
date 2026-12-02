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
- **When the card shows "Always":** exactly when it shows today, which is when the request looks like injection: a host
  that only outside content named (`outside_only`). So the label says in plain words what it grants: "Always allow
  <host>, in every conversation, until you take it back in Settings". The host is shown in full so it can't be
  mistaken, and a non-ASCII name also shows its punycode form (`xn--…`), the name the proxy actually matches.
- **Which surfaces can give "Always" (beta.1):**
  - **a Mac window:** yes;
  - **the island and the phone:** no, as today. They give only a card's first choice (`approvals.FIRST_CHOICE_ONLY`),
    which stays "In this conversation";
  - **the Inbox:** no. Its entry keeps "In this conversation" (`allow_from_inbox`). A remembered answer that covers
    every conversation is given only where the whole card is in front of the user.
- **Code:** `network` leaves `_NEVER_ALWAYS` (its comment says "Always" waits for a page that lists it, and that page
  exists). `request()` gets an `always_label` and keeps "In this conversation" as its first choice.

### 2. Then commands (revised after the audit, 2026-12-02; built after this note is approved again)

- **An allow-list, not a deny-list.** A rule is rememberable only when its effect is bounded by the project **and** a
  destination. For beta.1 that's two rules:
  - `git-push`: to the destination the card reads (`git_config_guard.push_destination`: the remote URL's host and
    path, as the card already shows them);
  - `publish`: to its registry (the registry host the command publishes to, the default one when it names none).

  Every other rule is never remembered: `protected-write` (`git config --global`: `core.sshCommand`,
  `credential.helper`, `core.hooksPath`), `secret-write` (`gh secret set`), `shortcuts`, `login-items`/crontab,
  `delete-outside`, `send-mail`, `send-message`, `upload`, and any rule added later until it's listed here with a reason.
- **A remembered send covers only the destination it was given for.** The target is
  `cmd:<project root>|<rule>|<destination>`. `git push origin main` and `git push` to the same remote URL are covered.
  These show the card:
  - `git push https://elsewhere/x.git`, a different destination;
  - a force push (`--force`, `-f`, `--force-with-lease`, a `+` refspec);
  - a delete (`--delete`, `:branch`);
  - `--mirror` or `--all`;
  - a push whose destination the card can't read.

  `npm publish --registry https://other` shows the card too.
- **Which cards:** only when the reader reads the whole line, and every rule the line matched is on the allow-list and
  remembered for this project and destination. One part that isn't, and the card shows as today. Never for an unread
  line, and never for a once-only card (outside, remote, run_later, app_data, unsandboxed).
- **"This project"** is the work folder's repository root, else the work folder. With the default work folder, which
  isn't a repository, "this project" is the whole work folder, so a rule made there is close to global. The page says
  so ("in your default folder: every project in it").
- **Surfaces:** as for sites (a Mac window only).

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
