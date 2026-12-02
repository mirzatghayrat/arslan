# Design note: remembered git push (beta.2)

Moved from beta.1 by the max review of #1108 (at 7419cc06). Keying by URL holds up: the push URL is read again on every push; `git push <url>`, `-c`, `GIT_*` and `-o` never get a key; and only a Mac window gives the answer. What failed is that the checks read state a sandboxed command can move with no card. This note says what beta.2 must read instead.

## 1. A comparison point the model can't move

`outgoing_ci` and the default-branch rule read the local tracking refs (`refs/remotes/<r>/…`, `refs/remotes/<r>/HEAD`). A command in the sandbox can rewrite both with no card: `git update-ref refs/remotes/origin/topic HEAD` makes the outgoing list empty, and `git remote set-head origin topic` turns a push of main into "other".

Options, in the order I'd take them:
- **Ask the remote**: `git ls-remote <url> <branch> HEAD`, run by Arslan outside the command's reach (pinned environment, no credentials beyond what the push itself uses, a time limit). The outgoing commits are `<remote tip>..HEAD`, and the default branch is the remote's own `HEAD`. Cost: one network round trip before the card. An unreachable remote means no key, and the card shows.
- **Hold the tracking refs**: deny writes to `.git/refs/remotes/**` and `packed-refs` in the commands profile, and read them only when no command could have written them. That's harder: fetch and pull write them legitimately.

Either way, a key is issued only when that read succeeds.

## 2. The branch it updates, as git decides it

Read the target from `%(push:remoteref)` (what `git push` with no refspec updates, under every push.default), not from `%(upstream)`:
- `git push origin main`, `git push origin HEAD` and push.default=current push to the same-named branch, even when main tracks origin/topic;
- a written refspec `<src>:<dst>` names `<dst>`, and is refused a key unless `<src>` is the current branch.

## 3. The default branch name in the key

`cmd:<project>|git-push|<url>|default:<name>` or `|other:<name of the default>`. A rule given while the remote's default was `main` doesn't answer after the default changes; the card shows, with the new name.

## 4. Settings that widen a push: no key

Any of these and the card shows every time:
- `push.default=matching` (any value outside simple, current or upstream);
- `push.followTags`, `remote.<r>.mirror`, `remote.<r>.push`;
- a `.git/remotes/<r>` or `.git/branches/<r>` file (old-style remotes; one with `Push: +refs/heads/*:refs/heads/*` sends every branch, forced);
- `push.pushOption` and `remote.<r>.receivepack`.

## 5. Rewrites, read whole

An empty `insteadOf =` rewrites every URL (the prefix "" matches everything), so it counts as a rewrite that applies. Includes and `includeIf` in the user's or the system's config count as before. The prefix test stays.

## Tests (planned)

Each of the review's findings as a case: `update-ref` on the tracking ref, `remote set-head`, main tracking origin/topic, push.default=matching, followTags, mirror, a `.git/remotes` file, an empty `insteadOf`. Plus the two surviving mutants, and the remote read failing, which gives no key.
