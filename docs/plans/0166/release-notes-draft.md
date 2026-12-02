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
- When your Anthropic account refuses some newer request options, Claude no longer fails every request: Arslan sends
  them again without those options and keeps using its basic mode for that model and key. It says once which ones were
  refused, and that old tool results then aren't cleared on Anthropic's side, so the standard limits apply. When the
  account can't use the model at all, the error says which model (#1120).
