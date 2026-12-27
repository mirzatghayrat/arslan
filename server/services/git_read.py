"""The push card's git readers (HR-2b, HR-3): where a `git push` sends its commits, which CI files they change, and a
url without its credentials. Moved here from git_config_guard by #1266 row 12, which removed the rest of that module
(the per-command snapshot and put-back) unchanged.

git runs only read commands (`rev-parse`, `config --list`, `for-each-ref`, `symbolic-ref`, `diff --name-only` with no
external diff or textconv), each in a read-only, no-network seatbelt profile (`_each`), with a pinned environment
(`_env`) and a time limit. Nothing a repository names runs.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

#: A real git first: /usr/bin/git is xcrun's shim, which under a fresh empty home takes about 0.9 s a run.
_GITS = ("/Library/Developer/CommandLineTools/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git",
         "/Applications/Xcode.app/Contents/Developer/usr/bin/git", "/usr/bin/git")
#: How long one batch of git reads may take (past it, those are unanswered), and the sandbox git is asked in.
VIEW_TIMEOUT_S = 5
_SANDBOX_EXEC = "/usr/bin/sandbox-exec"


class GitNotFound(Exception):
    """No git binary at `_GITS`."""


def _git_binary() -> str:
    for path in _GITS:
        if os.access(path, os.X_OK):
            return path
    raise GitNotFound("git was not found")


def _env(scratch: Path) -> dict[str, str]:
    """The pinned environment of every git run here: nothing of the caller's (no GIT_*), no system, global or XDG
    config, a home and temp folder of its own (`scratch`), C locale, no prompt, no repository above its folder."""
    return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(scratch), "TMPDIR": str(scratch),
            "XDG_CONFIG_HOME": "", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "LANG": "C", "GIT_CEILING_DIRECTORIES": str(scratch.parent)}


#: The effective config, includes followed, each value with its file: `config --list` reads files only.
_LIST = ("config", "--list", "--includes", "--null", "--show-origin")
#: How many repositories are asked at once, one sandbox-exec each (measured 2026-11-11: one about 17 ms, three
#: together about 21 ms).
_AT_ONCE = 8


def _top(entry: Path) -> Path:
    """Where git runs a repository's hooks from: its top, or a bare one's folder."""
    return entry.parent if entry.name.casefold() == ".git" else entry


def _each(entries: list[Path], args: tuple[str, ...]) -> dict[Path, bytes | None]:
    """git's output for `args` for each repository, its git folder given (nothing discovered), from its top (so a
    relative hooksPath resolves as when git runs a hook); None where git failed or gave none in VIEW_TIMEOUT_S. In
    sandbox-exec with a read-only profile (default deny, no network, writes to its scratch only) and `_env`."""
    from server.services.sandbox_profile import default_deny_profile
    outputs: dict[Path, bytes | None] = dict.fromkeys(entries)
    with tempfile.TemporaryDirectory(prefix="arslan-git-view-") as name:
        scratch = Path(name)
        for start in range(0, len(entries), _AT_ONCE):
            running, deadline = [], time.monotonic() + VIEW_TIMEOUT_S
            try:
                # v0.1.66: no other terminal (an include naming /dev/ttysN can't read one), in a session of its own.
                argv = [_SANDBOX_EXEC, "-p", default_deny_profile(writable=[scratch], terminals=False,
                                                                         own_server=[scratch]), _git_binary()]
                for entry in entries[start:start + _AT_ONCE]:
                    running.append((entry, subprocess.Popen(
                        [*argv, f"--git-dir={entry}", *args], cwd=_top(entry), env=_env(scratch),
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        start_new_session=True)))
            except (OSError, GitNotFound):
                pass                                      # those not started stay unanswered
            for entry, process in running:
                try:
                    out, _ = process.communicate(timeout=max(0.0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    continue
                if process.returncode == 0:
                    outputs[entry] = out
    return outputs


#: HR-2b: the files the outgoing commits change, names only (no external diff, no textconv), NUL-separated.
_OUTGOING = ("-c", "core.fsmonitor=false", "diff", "--name-only", "--no-ext-diff", "--no-textconv", "-z")
#: HR-2b: each local branch's upstream, the current one marked `*` (`*` alone: no upstream configured).
_UPSTREAM = ("for-each-ref", "--format=%(HEAD)%(upstream)", "refs/heads/")
#: The branch HEAD names (fails when detached): a refspec on the line is listed only when it is that branch.
_CURRENT = ("symbolic-ref", "-q", "HEAD")
#: A plain remote name, as the diff base `refs/remotes/<name>/HEAD` reads it.
_REMOTE_NAME = re.compile(r"[A-Za-z0-9][\w.-]*")
#: Push options that send refs other than the current branch's commits, or none: `outgoing_ci` reads only the current
#: branch, so with one of these it says it couldn't list. A short cluster with `d` deletes.
_OTHER_REFS = re.compile(r"--(?:all|mirror|tags|follow-tags|prune|delete)|-[46fnquv]*d[46dfnquv]*")


def _push_here(command: str) -> tuple[str, ...] | None:
    """The words after `push`, quotes removed, when `command` is a single `git push` of the repository in the folder it
    runs in, as `shell_grammar.read` reads it: understood; one simple command and nothing else in the text (anything
    run before it in the same text, a commit, a checkout or a remote change, would make a reading taken now stale);
    no assignment before it (one may change where git finds the repository or its config); `git push` with nothing
    between `git` and `push` (no option that names a repository, a work tree or a setting). Being the only command, it
    runs in the work folder itself. Else None: the push card's readers say they couldn't list (HR-2b,
    docs/sessions.md §12: the card states the real consequence or says it can't). It only reads: whether the push asks
    is decided elsewhere."""
    from server.services import shell_grammar
    reading = shell_grammar.read(command)
    if len(reading.commands) != 1 or reading.effects != reading.commands:
        return None
    [words] = reading.commands
    if len(words) < 2 or words[0].lower() != "git" or words[1] != "push":
        return None
    return words[2:]


def _outgoing_refs(args: tuple[str, ...]) -> tuple[str | None, str | None] | None:
    """The remote and the refspec a push's words name (each None when not written), when `outgoing_ci` can read what
    it sends: only options `_PUSH_FLAGS` reads past and none of `_OTHER_REFS`, at most a remote and one refspec, the
    remote a plain name. Else None. The refspec is compared with the current branch by the caller, so a `:` or `+`
    form never matches it."""
    named = []
    for word in args:
        if word.startswith("-"):
            if not _PUSH_FLAGS.fullmatch(word) or _OTHER_REFS.fullmatch(word):
                return None
        else:
            named.append(word)
    if len(named) > 2 or (named and not _REMOTE_NAME.fullmatch(named[0])):
        return None
    return (named[0] if named else None), (named[1] if len(named) == 2 else None)


#: Where git takes the work tree to be, asked with the repository given (`_each`): the folder itself, unless the
#: config names another (core.worktree); it fails for a bare repository.
_TOP = ("rev-parse", "--show-toplevel")
#: push.default values under which a `git push` with no refspec sends the current branch only (unset too).
_ONE_BRANCH = frozenset({"simple", "current", "upstream"})


def _pairs(listed: bytes | None) -> list[tuple[str, str]] | None:
    """The (key, value) pairs of a `_LIST` answer, in git's order; None when git gave none or the form is not read."""
    items = listed.split(b"\0") if listed is not None else []
    if items[-1:] != [b""] or len(items) % 2 != 1:
        return None
    return [item.decode("utf-8", errors="surrogateescape").partition("\n")[::2] for item in items[1:-1:2]]


def _own_repository(folder: Path) -> tuple[Path, bytes] | None:
    """The git folder of the repository whose top is `folder` itself, and its config as git lists it (`_LIST`), asked
    as `_each` asks; None when the push card's readers can't read its push from here: `folder` has no `.git` of its
    own (a folder below a repository's top, or below a repository it isn't part of: a parent's is never read), git's
    work tree is not `folder` (links resolved on both sides; a bare repository has none), git gave no answer, or
    push.default may send other branches than the current one (`_ONE_BRANCH`: `matching`, `nothing` and any other
    value read as not known)."""
    here = Path(os.path.realpath(folder))
    entry = here / ".git"
    if not os.path.lexists(entry):
        return None
    top = _each([entry], _TOP)[entry]
    if top is None or Path(os.path.realpath(top.decode("utf-8", errors="surrogateescape").rstrip("\n"))) != here:
        return None
    listed = _each([entry], _LIST)[entry]
    pairs = _pairs(listed)
    if pairs is None:
        return None
    default = [v for k, v in pairs if k == "push.default"]
    if default and default[-1] not in _ONE_BRANCH:
        return None
    return entry, listed


def outgoing_ci(folder: Path, command: str) -> list[str] | None:
    """HR-2b: the CI files (`run_later.is_ci_file`) the commits `command` (a `git push` run from `folder`) sends
    change, asked as `view` asks (`_each`: pinned environment, read-only seatbelt, time limit): `<upstream>..HEAD`
    when the current branch has an upstream configured (on the remote named, when one is), else
    `<remote>/HEAD..HEAD` for the remote it names (origin when none). Only the current branch is read: a refspec
    on the line must be `HEAD` or that branch. None: couldn't list (`folder` not a repository's top (`_own_repository`), a push this
    can't read as one of the current branch from this folder's repository (`_push_here`, `_outgoing_refs`), or git
    failed or timed out on any read); the caller says so and the card still shows."""
    from server.services import run_later
    args = _push_here(command)
    refs = _outgoing_refs(args) if args is not None else None
    repository = _own_repository(folder) if refs is not None else None
    if repository is None:
        return None
    entry = repository[0]
    remote, spec = refs
    if spec is not None and spec != "HEAD":
        current = _each([entry], _CURRENT)[entry]
        if current is None or current.decode("utf-8", errors="surrogateescape") != f"refs/heads/{spec}\n":
            return None
    marks = _each([entry], _UPSTREAM)[entry]
    if marks is None:
        return None
    lines = marks.decode("utf-8", errors="surrogateescape").split("\n")
    upstream = next((line[1:] for line in lines if line.startswith("*")), "")
    if upstream:
        if remote is not None and not upstream.startswith(f"refs/remotes/{remote}/"):
            return None             # its upstream is on another remote than the one named
        base = "@{upstream}"        # configured: a failed read is "couldn't list", never the remote HEAD instead
    else:
        base = f"refs/remotes/{remote or 'origin'}/HEAD"
    out = _each([entry], (*_OUTGOING, f"{base}..HEAD", "--"))[entry]
    if out is None:
        return None
    names = out.decode("utf-8", errors="surrogateescape").split("\0")
    return sorted({name for name in names if name and run_later.is_ci_file(name)})


#: HR-3: the remote git pushes each local branch to (pushRemote, remote.pushDefault, else its upstream's), the current
#: one marked `*` (`*` alone: none set). The push options read past (none takes a separate value or names the
#: repository; any other: not known), and a `scheme://` url's userinfo (`user:pass@`, or a token alone).
_PUSH_TO = ("for-each-ref", "--format=%(HEAD)%(push:remotename)", "refs/heads/")
_PUSH_FLAGS = re.compile(r"-[46dfnquv]+|--(?:no-[\w-]+|set-upstream|force(?:-with-lease(?:=\S*)?|-if-includes)?|tags"
                         r"|follow-tags|dry-run|quiet|verbose|all|delete|atomic|porcelain|progress|prune|mirror|thin)")
_CREDENTIALS = re.compile(r"(?<=://)[^/?#]*@")


def without_credentials(url: str) -> str:
    """`url` with a `scheme://` url's userinfo removed (`_CREDENTIALS`: `user:pass@`, a token alone, a plain ssh user
    as in `ssh://git@`); anything else as written, an scp-like `user@host:path` too (an ssh login: that form has no
    password). What the cards show: the push card's destination lines (`push_destination` strips the urls it reads,
    git's config's, or one typed that no remote is named after), and everything a card names from a command line,
    through card_purpose.shown, the one point on the way to a card (every reading's params and touches, a run-later
    fact, command_confirm's touches rows)."""
    return _CREDENTIALS.sub("", url)


def push_destination(folder: Path, command: str) -> list[str] | None:
    """HR-3: where the one `git push` in `command`, run in `folder` itself, sends its commits, as git picks it: the
    remote named on the line, else the one it pushes the current branch to (`_PUSH_TO`), else the only remote, else
    origin; that remote's pushurl values, else its url values, from the repository's config as git lists it (`_LIST`,
    includes followed; asked as `outgoing_ci` asks, `_each`); a url or path no remote is named after, as written. No
    `user:pass@`. None: not known (not one plain `git push` run in `folder`, the top of its own repository
    (`_own_repository`), git failed or timed out, no url); the card
    says so and still shows. Not applied: url rewriting (insteadOf) and the user's global config, which `_env` drops."""
    args = _push_here(command)
    repository = _own_repository(folder) if args is not None else None
    if repository is None:
        return None
    entry, listing = repository
    word = name = next((w for w in args if not _PUSH_FLAGS.fullmatch(w)), None)
    if word is None:
        marks = _each([entry], _PUSH_TO)[entry]
        lines = marks.decode("utf-8", errors="surrogateescape").split("\n") if marks is not None else []
        name = next((line[1:] for line in lines if line.startswith("*")), None)
    pairs = _pairs(listing) if name is not None and (word is None or word[:1] not in ("", "-")) else None
    if pairs is None:
        return None                                   # git gave no answer, or an option not read past
    pairs = [(k, v) for k, v in pairs if not k.startswith("remote./")]      # git ignores a remote named from "/"
    remotes = {key[7:].rpartition(".")[0] for key, _ in pairs if key.startswith("remote.")} - {""}
    name = name or (min(remotes) if len(remotes) == 1 else "origin")
    return _urls(pairs, name) or None


def _urls(pairs: list[tuple[str, str]], name: str) -> list[str]:
    """Where a push to `name` goes by a repository's settings: that remote's pushurl values, else its url values, else
    `name` as a url or a path."""
    urls = [v for k, v in pairs if k == f"remote.{name}.pushurl"] or [v for k, v in pairs if k == f"remote.{name}.url"]
    if not urls and ("/" in name or name in (".", "..")):
        urls = [name]                                 # not a remote's name: git takes it as a url or a path
    return [without_credentials(url) for url in urls if url]


#: Settings that write an address over, that stand in another file than the repository's own, or that git itself passes
#: over (a remote named from "/").
_ELSEWHERE = re.compile(r"(?:include|includeif|url)\..*|remote\./.*|extensions\.worktreeconfig", re.S)
#: Settings that name the remote of a push with none on its line.
_PUSH_REMOTE = re.compile(r"remote\.pushdefault|branch\..*\.(?:push)?remote", re.S)
#: How many pushes of a line are read: git is asked about each while the user waits for the card.
_PUSHES_READ = 5


#: git's verbs that take a command to run, or push by themselves.
_GIT_HANDS_ON = frozenset({"bisect", "lfs", "rebase", "submodule", "subtree"})


def _may_push(step: tuple[str, ...]) -> bool:
    """Whether a step that isn't a plain `git push` may push all the same, or change where one goes: git behind another
    program or its own options, `git-push`, `git subtree push`, a command handed to git (`git submodule foreach '…'`,
    `git rebase -x '…'`), a word of git's that can't be told, `git remote` and `git config`."""
    from server.services import terminal_policy as policy
    words = tuple(word.casefold() for word in step)
    if "git" not in words:
        return "git-push" in words
    after = words[words.index("git") + 1:]
    [verb, *more] = policy._verb(after, policy._GIT_GLOBAL_VALUES) or [""]
    return (verb in ("push", "remote", "config") or not re.fullmatch("[a-z-]*", verb)
            or verb in _GIT_HANDS_ON and re.search(r"\bpush\b", " ".join(more)) is not None
            or any("alias." in word for word in after[:len(after) - len(more)]))


def push_urls(folder: Path, command: str) -> list[str] | None:
    """v0.1.69: every address the pushes of `command`, run in `folder`, may go to as things stand now, where the line has
    other steps too (one with none: `push_destination`). A push with no remote on its line counts every remote there is,
    since an earlier step can change the branch. None: not known, for one push of the line or for all.

    A reading from before the earlier steps, which can go stale. So none where the line itself changes what git reads:
    its `GIT_` and `XDG_` variables, and any step that may push or change that (`_may_push`); and only from a `.git`
    folder at the top of a folder the line writes out, with no included file, no address written over, no settings of a
    worktree and none of git's old files for remotes. What stays open: a program of the line, or an alias in the
    repository's settings, that pushes itself; a program that puts another repository there; and the user's own git
    settings (`_env` drops them). There the push meets the card of the site it goes to; one to another repository on
    the site this card named meets none (SECURITY.md)."""
    from server.services import shell_grammar
    reading, found = shell_grammar.read(command), []
    pushes = [i for i, step in enumerate(reading.commands) if step[:2] == ("git", "push")]
    others = [step for i, step in enumerate(reading.commands) if i not in pushes]
    if (len(reading.commands) < 2 or len(pushes) > _PUSHES_READ or any(map(_may_push, others))
            or re.search("GIT_|XDG_", re.sub(r"[\"'\\]", "", command))):
        return None
    for i in pushes:
        words, spots = reading.commands[i][2:], reading.folders[i]
        if (not reading.fixed[i] or len(spots) != 1 or spots[0].startswith("~")
                or any(word.startswith("-") and not _PUSH_FLAGS.fullmatch(word) for word in words)):
            return None
        entry = folder / spots[0] / ".git"
        repository = _own_repository(entry.parent) if entry.is_dir() and not entry.is_symlink() else None
        pairs = _pairs(repository[1]) if repository is not None else None
        if (pairs is None or any(_ELSEWHERE.fullmatch(key) for key, _ in pairs)
                or any(any((entry / old).glob("*")) for old in ("remotes", "branches"))):
            return None
        named = [word for word in words if not word.startswith("-")][:1]
        remotes = {key[7:].rpartition(".")[0] for key, _ in pairs if key.startswith("remote.")} - {""}
        every = [_urls(pairs, name) for name in
                 named or sorted(remotes | {value for key, value in pairs if _PUSH_REMOTE.fullmatch(key)})]
        if not all(every):
            return None
        found += [url for urls in every for url in urls]
    return found or None
