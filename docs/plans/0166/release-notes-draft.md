# v0.1.66 release notes (draft)

Every lane appends its user-facing lines here, in plain English, one per change, with its PR. The release step turns
this into `docs/releases/v0.1.66.md`.

- On the iPhone, Arslan's own reason for a step now shows as its own line, "Arslan says", under what Arslan read from
  the command. Phones on the current App Store build show no reason on these cards until the v0.1.66 iOS update, which
  ships with this release (#1089).
- The menu-bar island shows Arslan's reason on a command card as its own line, "Arslan says", under the command (#1098).
- The two one-time notes from v0.1.64 are gone (ASK1, #1069).
- A call refused before it ran now shows as a failed step (#1073).
- The card that asks to run a command outside the sandbox leads with what Arslan read from the command, and shows the
  whole command (#1080).
- Copies of the same memory now show as one row in Memory, and deleting it deletes every copy. Before, a copy Arslan
  had kept apart could stay after you deleted the one you saw (#1116).
- After you edit a memory, an older copy with the old wording may appear as its own row; delete it if it's wrong
  (#1116).
- In the sandbox, a delete after a `cd` to the working folder written as its full path (`cd <work folder> && rm -rf x`)
  no longer asks "deletes outside the working folder"; it reads like `cd sub` does. Not when the working folder is your
  home folder or holds it (#1109).
- Outside the sandbox, a delete reads as possibly outside the working folder whenever the same line could have changed
  where it lands: a link made earlier in the line, a `..` in a `cd`, a folder that isn't there, or any other command
  that isn't read-only. The cost: `npm run build && rm -rf dist` asks every time in a conversation holding the outside
  grant. That card says the delete is permanent: only a command that is one plain `rm` goes to the Trash when you
  allow it (#1109).
- When Anthropic refuses requests carrying newer options (HTTP 403) but answers without them, Claude no longer fails
  every request. Arslan sends them again without those options. If that happens in two separate turns, it keeps using
  its basic mode for that model and key, and says so once: old tool results then aren't cleared on Anthropic's side,
  so the standard limits apply. The cause can be the account or the network route. When a 403 persists, the error
  names the model, the usual causes (the account's or workspace's policy, the network's region, or an identity
  verification) and the provider's own message; a 404 says the account has no such model (#1120).
