"""HR-2b (v0.1.64, the user's decision of 2026-11-10): the push card names outgoing CI files, the turn's change list
marks them, and a card after a git refusal.

1. The `git push` card (layer ②, once only already) names the CI files (`run_later.is_ci_file`) the outgoing commits
   change, read by git_config_guard's pinned launcher (`_each`: pinned environment, read-only seatbelt, time limit):
   `<upstream>..HEAD`, else `<remote>/HEAD..HEAD`. A failure or timeout says Arslan couldn't list them, and the card
   still shows. No new frame key: the list goes in the frame's `reason` (the phone's text) and `summary.touches`
   (the Mac card's "touches" row).
   HR-3: the card's first line there names where the push really goes (`git_config_guard.push_destination`): the
   remote's pushurl, else its url, read in the push's folder as git reads it, with no `user:pass@`; "Push destination
   unknown" when that can't be read, and the card still shows. The title names a url typed after `push` without one;
   so do the clone, fetch and pull cards, the clone's touches row too.
2. `checkpoints.changes` marks each CI path (`ci: true`).
3. After git's own refusal lines named a held file in a conversation (`git_refused`), its next `git add` or `git
   commit` asks a once-only card (kind `git_refused`); the island never answers it, nobody to ask refuses it and
   lists it in the Inbox, and the user's answer clears the mark. The named risk: a commit over a half-updated tree.

Tmp repositories, a local bare repository as the remote, stand-in names; no network.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from server.db import session as db_session
from server.orchestrator import command_gate, untrusted
from server.orchestrator.turn_state import ToolTurn
from server.services import (approvals, card_purpose, checkpoints, command_confirm, command_sandbox, git_config_guard,
                             hard_rules, permission_store, permissions, settings_service, terminal_exec, tool_outputs)
from server.services.sandbox_profile import default_deny_profile
from tests.server.test_hr1c_git_view import _git, _init

seatbelt = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                              reason="git is asked in seatbelt, which is macOS-only")
CI, OTHER = ".github/workflows/zz-stand-in.yml", "src/zz_stand_in.py"
DEST, SECRET = "Push destination: ", "zz-secret"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    permissions._reset_for_tests()
    approvals._reset_for_tests()
    monkeypatch.setattr(command_sandbox, "GIT_REFUSED_IN", set())
    yield
    permissions._reset_for_tests()
    approvals._reset_for_tests()


class _Asker:
    def __init__(self, approved=True):
        self.frames: list[dict] = []
        self.approved = approved

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": self.approved, "scope": "once" if self.approved else None, "note": "", "by": "mac",
                "call_id": frame["call_id"]}


# ── 1. the push card ─────────────────────────────────────────────────────────

def _cloned(tmp_path: Path) -> Path:
    """A clone of a local bare repository (upstream and origin/HEAD set), with one local commit changing a CI file and
    another file."""
    bare = _init(tmp_path / "remote.git", "--bare", "-b", "main")
    seed = _init(tmp_path / "seed", "-b", "main").parent
    (seed / "README").write_text("zz\n")
    _git(seed, "add", "README")
    _git(seed, "commit", "-q", "-m", "seed")
    _git(seed, "push", "-q", str(bare), "HEAD:refs/heads/main")
    _git(tmp_path, "clone", "-q", str(bare), "repo")
    return Path(os.path.realpath(tmp_path / "repo"))


def _commit(repo: Path, *paths: str) -> None:
    for rel in paths:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("zz\n")
    _git(repo, "add", *paths)
    _git(repo, "commit", "-q", "-m", "zz")


async def _push_card(monkeypatch, folder: Path | None, command: str = "git push") -> dict:
    async def run_folder():
        return folder
    monkeypatch.setattr(command_gate, "run_folder", run_folder)
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="ask_risky"))
    asker = _Asker()
    turn = untrusted.track_turn("c1")                       # a clean turn, as the tool loop starts one
    try:
        with permissions.asking_with(asker):
            assert await command_confirm.Confirmations("c1").command(command, []) is True
    finally:
        untrusted.end_turn(turn)
    [frame] = asker.frames
    # #1266 row 6: a push in a work folder whose destination it reads, that changes no CI file and whose files it
    # could list, also offers "Always" in this project (test_1266_always_allow); otherwise this time only
    assert frame["type"] == "propose_run_command" and frame["rules"] == ["git-push"]
    touches = [str(t) for t in frame["summary"]["touches"]]
    known = (folder is not None and any(t.startswith("Push destination: ") for t in touches)
             and not any(t.startswith("CI file: ") or t == command_confirm.PUSH_UNLISTED for t in touches)
             # #1266 review 4: a setting beyond an ordinary clone's (`pushurl`, `remote.pushDefault`) offers none
             and not command_confirm._rewrites_urls(folder))
    assert frame["options"] == (["once", "always"] if known else ["once"])
    return frame


@pytest.mark.macos
@seatbelt
@pytest.mark.parametrize("upstream", [True, False], ids=["upstream", "remote-head"])
async def test_the_push_card_lists_an_outgoing_ci_file_and_not_another(execution_db, tmp_path, monkeypatch, upstream):
    repo = _cloned(tmp_path)
    if not upstream:
        _git(repo, "checkout", "-q", "-b", "topic")       # no upstream: read against origin/HEAD
    _commit(repo, CI, OTHER)
    frame = await _push_card(monkeypatch, repo, "git push" if upstream else "git push -u origin topic")
    assert frame["summary"]["touches"][1] == f"CI file: {CI}"          # after where it pushes (HR-3)
    assert CI in frame["reason"]
    assert not any(OTHER in item for item in frame["summary"]["touches"]) and OTHER not in frame["reason"]


@pytest.mark.macos
@seatbelt
async def test_a_push_with_no_ci_file_adds_no_ci_line(execution_db, tmp_path, monkeypatch):
    repo = _cloned(tmp_path)
    _commit(repo, OTHER)
    frame = await _push_card(monkeypatch, repo)
    origin = _git(repo, "remote", "get-url", "origin").stdout.strip()
    assert frame["reason"] == f"publishes to a remote repository; {DEST}{origin}"      # only where it pushes (HR-3)
    assert not any("CI file" in item or "couldn't" in item for item in frame["summary"]["touches"])


class _Popen:
    """A stand-in for git under sandbox-exec: records each launch, then fails, times out or answers `out`. `answers`
    overrides that per launch, keyed by a substring of an argument; the upstream query (`for-each-ref`) answers
    "upstream configured", the work tree query its folder, and the config listing `out` when it is one (else an empty
    one), unless overridden."""

    def __init__(self, how: str, out: bytes = b"", answers: dict[str, tuple[str, bytes]] | None = None):
        self.how, self.out, self.launched = how, out, []
        self.answers = {"for-each-ref": (how, b"*refs/remotes/origin/main\n"),
                        "--show-origin": (how, out if out.startswith(b"file:") else b""), **(answers or {})}

    def __call__(self, argv, **kw):
        self.launched.append((argv, kw))
        answers = {"--show-toplevel": (self.how, f"{kw['cwd']}\n".encode()), **self.answers}
        how, out = next((v for k, v in answers.items() if any(k in a for a in argv)), (self.how, self.out))

        class _Process:
            returncode = 0 if how == "answers" else 128

            def communicate(self, timeout=None):
                if how == "times out" and timeout is not None:
                    raise subprocess.TimeoutExpired(argv, timeout)
                return out, b""

            def kill(self):
                pass
        return _Process()


@pytest.fixture
def repo_dir(tmp_path, monkeypatch) -> Path:
    """A folder with a `.git` folder (git itself is faked), and a fixed git path."""
    (tmp_path / "w" / ".git").mkdir(parents=True)
    monkeypatch.setattr(git_config_guard, "_git_binary", lambda: "/usr/bin/git")
    return Path(os.path.realpath(tmp_path / "w"))


@pytest.mark.parametrize("how", ["fails", "times out", "raises"])
async def test_a_git_failure_or_timeout_says_couldnt_list_and_the_card_still_shows(execution_db, repo_dir, monkeypatch,
                                                                                    how):
    if how == "raises":
        def broken(*_args):
            raise RuntimeError("zz")
        monkeypatch.setattr(git_config_guard, "outgoing_ci", broken)
    else:
        monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen(how))
    frame = await _push_card(monkeypatch, repo_dir)
    said = "Arslan couldn't list the files this push sends"
    assert frame["summary"]["touches"][:2] == [command_confirm.PUSH_UNKNOWN, said] and said in frame["reason"]


def test_the_listing_runs_git_through_the_pinned_launcher(repo_dir, monkeypatch):
    fake = _Popen("answers", f"{CI}\0{OTHER}\0".encode())
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", fake)
    assert git_config_guard.outgoing_ci(repo_dir, "git push") == [CI]
    asked = [argv[5:] for argv, _ in fake.launched]
    assert asked[:3] == [list(git_config_guard._TOP), list(git_config_guard._LIST), list(git_config_guard._UPSTREAM)]
    [*_, (argv, kw)] = fake.launched
    scratch = Path(kw["env"]["HOME"])
    # v0.1.66 (#1067): git's view reaches no terminal (`terminals=False`) and starts in a session of its own.
    assert argv[:4] == ["/usr/bin/sandbox-exec", "-p", default_deny_profile(writable=[scratch], terminals=False),
                        "/usr/bin/git"]
    assert kw["env"] == git_config_guard._env(scratch) and kw["cwd"] == repo_dir and kw["start_new_session"] is True
    assert f"--git-dir={repo_dir / '.git'}" in argv and "--no-ext-diff" in argv and "@{upstream}..HEAD" in argv
    assert kw["stdin"] == subprocess.DEVNULL


def _diffs(fake: _Popen) -> list[str]:
    return [a for argv, _ in fake.launched for a in argv if a.endswith("..HEAD")]


def test_with_no_upstream_it_reads_the_named_remotes_head(repo_dir, monkeypatch):
    fake = _Popen("answers", f"{CI}\0".encode(), answers={"for-each-ref": ("answers", b" refs/remotes/o/x\n*\n"),
                                                          "symbolic-ref": ("answers", b"refs/heads/topic\n")})
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", fake)
    assert git_config_guard.outgoing_ci(repo_dir, "git push -u zz-remote topic") == [CI]
    assert _diffs(fake) == ["refs/remotes/zz-remote/HEAD..HEAD"]


def test_a_failed_upstream_read_says_couldnt_list_and_never_falls_back_to_the_remote_head(repo_dir, monkeypatch):
    """With an upstream configured, a failed or timed-out `<upstream>..HEAD` read must not be replaced by the remote
    HEAD's answer (which could show a clean list): it is "couldn't list"."""
    for how in ("fails", "times out"):
        fake = _Popen("answers", answers={"@{upstream}": (how, b""), "/HEAD..HEAD": ("answers", f"{CI}\0".encode())})
        monkeypatch.setattr(git_config_guard.subprocess, "Popen", fake)
        assert git_config_guard.outgoing_ci(repo_dir, "git push") is None
        assert _diffs(fake) == ["@{upstream}..HEAD"]


def test_a_failed_upstream_query_says_couldnt_list(repo_dir, monkeypatch):
    fake = _Popen("answers", f"{CI}\0".encode(), answers={"for-each-ref": ("fails", b"")})
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", fake)
    assert git_config_guard.outgoing_ci(repo_dir, "git push") is None
    assert _diffs(fake) == []


# ── HR-3: where the push goes ────────────────────────────────────────────────

@pytest.mark.macos
@seatbelt
@pytest.mark.parametrize("shape", ["url", "pushurl", "named", "push-default", "url-named"])
async def test_the_push_card_names_where_it_really_pushes_without_credentials(execution_db, tmp_path, monkeypatch,
                                                                             shape):
    """The url git pushes to, read in the push's folder: a re-pointed url; a pushurl over the url; a named remote; the
    remote git pushes the branch to (remote.pushDefault over its upstream's); a url on the line that a remote of that
    very name re-points (git pushes there, not to the url written). No `user:pass@` anywhere on the card."""
    repo = _cloned(tmp_path)
    _commit(repo, OTHER)
    to = f"https://zz-user:{SECRET}@example.invalid/zz-{shape}.git"
    command = {"named": "git push zz-other main",
               "url-named": "git push https://example.invalid/zz-written.git main"}.get(shape, "git push")
    if shape == "url":
        _git(repo, "remote", "set-url", "origin", to)
    elif shape == "pushurl":
        _git(repo, "remote", "set-url", "--push", "origin", to)
    elif shape == "url-named":
        _git(repo, "config", "remote.https://example.invalid/zz-written.git.url", to)
    else:
        _git(repo, "remote", "add", "zz-other", to)
        if shape == "push-default":
            _git(repo, "config", "remote.pushDefault", "zz-other")
    frame = await _push_card(monkeypatch, repo, command)
    shown = f"{DEST}https://example.invalid/zz-{shape}.git"
    assert [item for item in frame["summary"]["touches"] if item.startswith(DEST)] == [shown]      # only that url
    assert frame["summary"]["touches"][0] == shown and shown in frame["reason"]
    assert SECRET not in str(frame) and "zz-user" not in str(frame)


#: `config --list --includes --null --show-origin` as git prints it (an included file's pushurl too).
LISTING = (b"file:.git/config\0remote.origin.url\nhttps://zz-user:zz-secret@example.invalid/zz-url.git\0"
           b"file:.git/config\0remote.origin.pushurl\nhttps://zz-secret@example.invalid/zz-a.git\0"
           b"file:.git/zz.inc\0remote.origin.pushurl\ngit@example.invalid:zz/b.git\0"
           b"file:.git/config\0remote.zz-fork.url\nssh://zz-user@example.invalid/zz-fork.git\0")


def test_the_destination_is_read_through_the_pinned_launcher(repo_dir, monkeypatch):
    """Every pushurl over the url; a bare push's remote as git picks it (`%(push:remotename)`); a url written on the
    line that no remote is named after, as written; never a `user:pass@`. git runs as `outgoing_ci` runs it."""
    fake = _Popen("answers", LISTING, answers={"for-each-ref": ("answers", b" origin\n*zz-fork\n")})
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", fake)
    read = git_config_guard.push_destination
    assert read(repo_dir, "git push -u origin main") == [
        "https://example.invalid/zz-a.git", "git@example.invalid:zz/b.git"]
    assert read(repo_dir, "git push --force-with-lease") == ["ssh://example.invalid/zz-fork.git"]
    assert read(repo_dir, f"git push https://zz-user:{SECRET}@example.invalid/zz-c.git") == [
        "https://example.invalid/zz-c.git"]
    asked = [argv[5:] for argv, _ in fake.launched]
    top, listed, ask = list(git_config_guard._TOP), list(git_config_guard._LIST), list(git_config_guard._PUSH_TO)
    assert asked == [top, listed, top, listed, ask, top, listed] and "--format=%(HEAD)%(push:remotename)" in ask
    for argv, kw in fake.launched:
        scratch = Path(kw["env"]["HOME"])
        # v0.1.66 (#1067): no terminal, and a session of its own, as `outgoing_ci`'s.
        assert argv[:5] == ["/usr/bin/sandbox-exec", "-p", default_deny_profile(writable=[scratch], terminals=False),
                            "/usr/bin/git", f"--git-dir={repo_dir / '.git'}"]
        assert kw["env"] == git_config_guard._env(scratch) and kw["cwd"] == repo_dir
        assert kw["start_new_session"] is True
        assert kw["stdin"] == subprocess.DEVNULL


@pytest.mark.parametrize("listing, shown", [
    (LISTING, ["https://example.invalid/zz-a.git", "git@example.invalid:zz/b.git"]),
    (b"file:.git/config\0remote.zz-only.url\nhttps://example.invalid/zz-only.git\0",
     ["https://example.invalid/zz-only.git"]),
], ids=["origin", "only-remote"])
def test_a_bare_push_with_no_push_remote_goes_to_the_only_remote_else_origin(repo_dir, monkeypatch, listing, shown):
    fake = _Popen("answers", listing, answers={"for-each-ref": ("answers", b"*\n")})
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", fake)
    assert git_config_guard.push_destination(repo_dir, "git push") == shown


@pytest.mark.parametrize("written, shown", [
    ("zz/dir.git", ["https://example.invalid/zz-real.git"]),     # a remote of that very name: git pushes to its url
    ("/zz/path.git", ["/zz/path.git"]),                          # git ignores a remote named from "/" (measured)
    ("../zz.git", ["../zz.git"]),                                # no remote of that name: the path as written
])
def test_a_url_or_path_on_the_line_is_read_as_git_reads_it(repo_dir, monkeypatch, written, shown):
    listing = (b"file:.git/config\0remote.zz/dir.git.url\nhttps://example.invalid/zz-real.git\0"
               b"file:.git/config\0remote./zz/path.git.url\nhttps://example.invalid/zz-decoy.git\0")
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen("answers", listing))
    assert git_config_guard.push_destination(repo_dir, f"git push {written} main") == shown


@pytest.mark.parametrize("folder, command, how", [
    (None, "git push", "answers"),                                        # no folder to read
    ("repo", "git push", "fails"), ("repo", "git push origin", "times out"), ("repo", "git push", "raises"),
    ("repo", "git push zz-none main", "answers"),                         # no remote of that name has a url
    ("repo", "git push -o ci.skip origin", "answers"),                    # an option it doesn't read past
    ("repo", "git push --repo=https://example.invalid/zz.git", "answers"), ("repo", "git push '' main", "answers"),
    ("repo", "git -C zz push", "answers"), ("repo", "cd zz && git push", "answers"),     # another folder
    ("repo", "git push origin && git push zz-fork", "answers"),            # not one push
], ids=["no-folder", "fails", "times-out", "raises", "no-url", "option", "repo-option", "empty-name", "git-C", "cd",
        "two-pushes"])
async def test_where_it_pushes_unread_says_destination_unknown_and_the_card_still_shows(execution_db, repo_dir,
                                                                                       monkeypatch, folder, command,
                                                                                       how):
    if how == "raises":
        def broken(*_args):
            raise RuntimeError("zz")
        monkeypatch.setattr(git_config_guard, "push_destination", broken)
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen("fails" if how == "raises" else how, LISTING))
    frame = await _push_card(monkeypatch, repo_dir if folder else None, command)
    unknown = command_confirm.PUSH_UNKNOWN
    assert unknown == "Push destination unknown"
    assert frame["summary"]["touches"][0] == unknown and unknown in frame["reason"]
    assert not any(item.startswith(DEST) for item in frame["summary"]["touches"])


@pytest.mark.parametrize("typed, shown, secret", [
    ("https://zz-user:FAKE@example.invalid/zz.git", "https://example.invalid/zz.git", "zz-user:FAKE"),
    ("https://FAKE-token@example.invalid/zz.git", "https://example.invalid/zz.git", "FAKE-token"),
    ("ssh://zz-user@example.invalid/zz.git", "ssh://example.invalid/zz.git", "zz-user"),
    ("zz-user@example.invalid:zz/repo.git", "zz-user@example.invalid:zz/repo.git", None),
], ids=["user-pass", "token", "ssh-user", "scp-like"])
async def test_a_url_typed_after_push_titles_the_card_without_its_credentials(execution_db, monkeypatch, typed,
                                                                              shown, secret):
    """The title names what was typed after `push`, a `scheme://` url without its userinfo (`user:pass@`, a token,
    a plain ssh user), as the destination line shows it (`git_config_guard.without_credentials`); an scp-like
    `user@host:path` as written there and here (an ssh login: that form has no password). Nothing else on the card
    changes: it is the card of the line typed as shown, in every language; only the command itself differs."""
    line, plain = f"git push {typed} main", f"git push {shown} main"
    card, other = await _push_card(monkeypatch, None, line), await _push_card(monkeypatch, None, plain)
    assert card["title"] == f"Publish your commits to {shown}"
    assert card["summary"]["purpose"] == {"key": "gitPush", "params": {"remote": shown}}
    assert set(card) == set(other)
    per_card = {"call_id", "expires_at"}                              # each card's own id and deadline
    typed_in = {"command", "pretty", "dedupe"}       # the command as typed, and the key identical asks join by
    assert {key for key in card if card[key] != other[key]} - per_card == (typed_in if secret else set())
    for lang in card_purpose.TEXT:
        assert card_purpose.phrase(line, lang=lang) == card_purpose.phrase(plain, lang=lang)
    if secret:
        assert secret not in card["title"] + str(card["summary"]) + card["reason"]


async def _git_card(monkeypatch, command: str) -> dict:
    """The card of a git command no terminal rule asks for (`clone`, `fetch`, `pull`), asked as `_push_card` asks one
    (no folder, "ask for risky commands"): layer ③'s card, whose title says it runs with no sandbox."""
    async def run_folder():
        return None
    monkeypatch.setattr(command_gate, "run_folder", run_folder)
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="ask_risky"))
    asker = _Asker()
    with permissions.asking_with(asker):
        assert await command_confirm.Confirmations("c1").command(command, []) is True
    [frame] = asker.frames
    assert frame["type"] == "propose_run_command" and "rules" not in frame and frame["perm_kind"] == "command"
    return frame


@pytest.mark.parametrize("sub", ["clone", "fetch", "pull"])
@pytest.mark.parametrize("typed, shown, secret", [
    ("https://zz-user:FAKE@example.invalid/zz.git", "https://example.invalid/zz.git", "zz-user:FAKE"),
    ("https://FAKE-token@example.invalid/zz.git", "https://example.invalid/zz.git", "FAKE-token"),
    ("zz-user@example.invalid:zz/repo.git", "zz-user@example.invalid:zz/repo.git", None),
], ids=["user-pass", "token", "scp-like"])
async def test_a_url_typed_after_clone_fetch_or_pull_titles_the_card_without_its_credentials(execution_db, monkeypatch,
                                                                                             sub, typed, shown, secret):
    """As after `push`, by the same stripper (`git_config_guard.without_credentials`): the title names a `scheme://`
    url typed after `clone`, `fetch` or `pull` without its userinfo, and so does the clone's touches row (the Mac
    card's); an scp-like `user@host:path` stays as written. Nothing else on the card changes: it is the card of the
    line typed as shown, in every language; only the command itself differs."""
    line, plain = f"git {sub} {typed}", f"git {sub} {shown}"
    card, other = await _git_card(monkeypatch, line), await _git_card(monkeypatch, plain)
    purpose, words = (({"key": "gitClone", "params": {"repo": shown}}, "Download a copy of") if sub == "clone" else
                      ({"key": "gitFetch", "params": {"remote": shown}}, "Get the latest changes from"))
    assert card["title"] == f"No sandbox · {words} {shown}"
    assert card["summary"]["purpose"] == purpose
    assert card["summary"]["touches"] == ([shown] if sub == "clone" else [])        # the Mac card's touches row
    assert set(card) == set(other)
    per_card = {"call_id", "expires_at"}                              # each card's own id and deadline
    typed_in = {"command", "pretty", "dedupe"}       # the command as typed, and the key identical asks join by
    assert {key for key in card if card[key] != other[key]} - per_card == (typed_in if secret else set())
    for lang in card_purpose.TEXT:
        assert card_purpose.phrase(line, lang=lang) == card_purpose.phrase(plain, lang=lang)
    if secret:
        assert secret not in card["title"] + str(card["summary"]) + card["reason"]


# ── 2. the change list ───────────────────────────────────────────────────────

def test_the_turns_change_list_marks_a_ci_file(monkeypatch):
    finished = {CI: {"saved": "a", "now": "b"}, OTHER: {"saved": None, "now": "c"}}
    monkeypatch.setattr(checkpoints, "manifest", lambda _run: {"created_at": 10.0, "roots": [
        {"path": "/zz", "finished": finished}]})
    paths = checkpoints.changes(1, 0.0)["paths"]
    assert paths == [{"folder": "/zz", "path": CI, "kind": "edited", "ci": True},
                     {"folder": "/zz", "path": OTHER, "kind": "made"}]


# ── 3. the card after a git refusal ──────────────────────────────────────────

def _refused_in(conversation: str, tmp_path: Path, monkeypatch) -> None:
    """A git command in `conversation` whose refusal lines named a held file (faked `git_refused_paths`)."""
    monkeypatch.setattr(command_sandbox, "git_refused_paths",
                        lambda result, **_kw: [str(tmp_path / ".git" / "hooks" / "post-checkout")])
    token = tool_outputs.conversation.set(conversation)
    try:
        terminal_exec.explain({"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"},
                              cwd=tmp_path, closed=[], mode="workspace", timed_out=False, command="git checkout zz")
    finally:
        tool_outputs.conversation.reset(token)


async def test_after_a_git_refusal_the_next_commit_asks_once_and_status_does_not(execution_db, tmp_path,
                                                                               monkeypatch):
    _refused_in("c1", tmp_path, monkeypatch)
    asker = _Asker()
    with permissions.asking_with(asker):
        for command, cid in (("git status", "c1"), ("ls", "c1"), ("git log --oneline", "c1"),
                             ("git commit -m zz", "c2"), ("git add .", "c2")):       # another conversation
            assert await command_gate._git_refused_card(command, cid) is None
        assert asker.frames == []
        assert await command_gate._git_refused_card("git commit -m zz", "c1") is None    # asked, and yes
    [frame] = asker.frames
    assert frame["perm_kind"] == "git_refused" and frame["options"] == ["once"]
    assert "git status" in frame["detail"]
    request = permissions.Request(kind="git_refused", target="git_refused:*", title="t", once_only=True)
    assert hard_rules.never_auto(request) and "git_refused" in hard_rules.NEVER_AUTO_KINDS


@pytest.mark.parametrize("approved", [True, False])
async def test_the_mark_clears_after_the_answer(execution_db, tmp_path, monkeypatch, approved):
    _refused_in("c1", tmp_path, monkeypatch)
    asker = _Asker(approved)
    with permissions.asking_with(asker):
        result = await command_gate._git_refused_card("git add -A", "c1")
        assert (result is None) is approved
        assert await command_gate._git_refused_card("git commit -m zz", "c1") is None
    assert len(asker.frames) == 1


async def test_the_island_cannot_answer_it(execution_db, tmp_path, monkeypatch):
    _refused_in("c1", tmp_path, monkeypatch)
    with permissions.asking_with(approvals.BroadcastAsker("c1")):
        task = asyncio.ensure_future(command_gate._git_refused_card("git commit -am zz", "c1"))
        for _ in range(50):
            await asyncio.sleep(0.01)
            pending = [p for p in approvals.all_pending() if p["frame"].get("perm_kind") == "git_refused"]
            if pending:
                break
        assert pending and pending[0]["island_ok"] is False
        with pytest.raises(approvals.OpenInArslan):
            approvals.answer_by_id(pending[0]["call_id"], True, source="island")
        approvals.answer_by_id(pending[0]["call_id"], True, source="mac")
        assert await task is None


async def test_with_nobody_to_ask_it_is_refused_and_listed(execution_db, tmp_path, monkeypatch):
    _refused_in("c1", tmp_path, monkeypatch)
    refused = await command_gate._git_refused_card("git commit -m zz", "c1")
    assert refused["ok"] is False and "nobody to ask" in refused["error"]
    assert "c1" in command_sandbox.GIT_REFUSED_IN            # nobody answered: still marked
    async with db_session.AsyncSessionLocal() as db:
        listed = await permission_store.refused_groups(db, datetime.utcnow() - timedelta(hours=1))
    assert ("git_refused", 1) in [(row.kind, count) for row, count, _ in listed]


async def test_the_gate_asks_it_before_a_commit_runs(execution_db, tmp_path, monkeypatch):
    async def answer(value):
        return value
    monkeypatch.setattr(command_gate, "_sandbox_enabled", lambda: answer(True))
    monkeypatch.setattr(command_gate, "_asks_for_everything", lambda: answer(False))
    monkeypatch.setattr(command_gate, "_outside_grant", lambda *_a: answer(None))
    monkeypatch.setattr(command_gate, "run_folder", lambda: answer(None))
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(untrusted, "external_seen", lambda: False)
    _refused_in("c1", tmp_path, monkeypatch)
    turn = ToolTurn(resolve_tools=None, emit=lambda _f: None, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=AsyncMock(return_value=True), conversation_id="c1")
    asker = _Asker(approved=False)
    with permissions.asking_with(asker):
        result = await command_gate.check("run_command", {"command": "git commit -m zz"}, turn)
    assert result["ok"] is False and [f["perm_kind"] for f in asker.frames] == ["git_refused"]


# ── a push that may target another repository than the run folder's ─────────

#: Each names, or may name, a repository other than the one in the folder the command runs in: the card must not list
#: that folder's destination or CI files (both readers return None, the card's "couldn't list" lines).
ELSEWHERE = {
    "C-option": "git -C zz push", "git-dir-joined": "git --git-dir=zz/.git push",
    "git-dir-separate": "git --git-dir zz/.git push", "work-tree": "git --work-tree=zz push",
    "config-setting": "git -c core.worktree=zz push",
    "inline-dir": "GIT_DIR=zz/.git git push", "inline-work-tree": "GIT_WORK_TREE=zz git push",
    "env-dir": "env GIT_DIR=zz/.git git push", "env-work-tree": "env GIT_WORK_TREE=zz git push",
    "exported": "export GIT_WORK_TREE=zz; git push", "exported-dir": "export GIT_DIR=zz/.git && git push",
    "set-then-exported": "GIT_WORK_TREE=zz; export GIT_WORK_TREE; git push",
    "cd": "cd zz && git push", "cd-may-fail": "cd zz; git push", "pushd": "pushd zz && git push",
    "subshell": "( cd zz && git push )", "inner-shell": "bash -c 'cd zz && git push'",
    "unreadable": "git push `zz`", "second-push-elsewhere": "git push && git -C zz push",
    # a setting for the push that may change where git finds the repository or its config, however it is written
    "inline-common-dir": "GIT_COMMON_DIR=zz git push", "inline-quoted-name": "G''IT_COMMON_DIR=zz git push",
    "inline-backslashed-name": "G\\IT_COMMON_DIR=zz git push", "env-common-dir": "env GIT_COMMON_DIR=zz git push",
    "env-quoted-name": "env G''IT_COMMON_DIR=zz git push", "env-backslashed-name": "env G\\IT_COMMON_DIR=zz git push",
    "exported-quoted-name": "export 'GIT_COMMON_DIR'=zz && git push",
    "exported-backslashed-name": "export G\\IT_COMMON_DIR=zz; git push",
    "inline-config-home": "XDG_CONFIG_HOME=zz git push", "env-config-home": "env XDG_CONFIG_HOME=zz git push",
    "exported-config-home": "export XDG_CONFIG_HOME=zz; git push", "inline-home": "HOME=zz git push",
    "env-home": "env HOME=zz git push", "exported-home": "export HOME=zz && git push",
    "unset": "unset GIT_DIR; git push", "inline-other": "ZZ_STAND_IN=1 git push",
    # a push after another command in the same text: what it reads now may be stale when the push runs
    "after-commit": "git add .github/workflows/zz.yml && git commit -m zz && git push",
    "after-checkout": "git checkout zz-other && git push", "after-remote-change": "git remote set-url origin zz; git push",
    "after-other-command": "true && git push", "in-a-pipeline": "git push | cat", "through-a-wrapper": "sudo git push",
}
#: The run folder's own repository, named on the line: read closed as well (this reader does not resolve paths).
SAME_FOLDER = {"C-dot": "git -C . push"}


@pytest.mark.parametrize("command", [*ELSEWHERE.values(), *SAME_FOLDER.values()],
                         ids=[*ELSEWHERE, *SAME_FOLDER])
def test_a_push_that_names_another_repository_lists_neither_destination_nor_ci_files(repo_dir, monkeypatch, command):
    monkeypatch.setattr(git_config_guard.subprocess, "Popen",
                        _Popen("answers", LISTING, answers={"for-each-ref": ("answers", b"*origin\n")}))
    destination = git_config_guard.push_destination(repo_dir, command)
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen("answers", f"{CI}\0".encode()))
    assert (destination, git_config_guard.outgoing_ci(repo_dir, command)) == (None, None)


@pytest.mark.parametrize("command", ["git push", "git push -u origin main", "git push origin HEAD"])
def test_a_push_in_the_run_folder_still_lists_both(repo_dir, monkeypatch, command):
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen(
        "answers", f"{CI}\0{OTHER}\0".encode(), answers={"symbolic-ref": ("answers", b"refs/heads/main\n")}))
    assert git_config_guard.outgoing_ci(repo_dir, command) == [CI]
    monkeypatch.setattr(git_config_guard.subprocess, "Popen",
                        _Popen("answers", LISTING, answers={"for-each-ref": ("answers", b"*origin\n")}))
    assert git_config_guard.push_destination(repo_dir, command) == [
        "https://example.invalid/zz-a.git", "git@example.invalid:zz/b.git"]


@pytest.mark.parametrize("command", ["git -C zz push", "cd zz && git push", "GIT_WORK_TREE=zz git push"],
                         ids=["C-option", "cd", "inline-work-tree"])
async def test_the_card_for_a_push_elsewhere_says_it_couldnt_list_them_and_shows_the_command(execution_db, repo_dir,
                                                                                         monkeypatch, command):
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen("answers", f"{CI}\0".encode()))
    frame = await _push_card(monkeypatch, repo_dir, command)
    assert frame["summary"]["touches"][:2] == [command_confirm.PUSH_UNKNOWN, command_confirm.PUSH_UNLISTED]
    assert command_confirm.PUSH_UNLISTED in frame["reason"] and CI not in str(frame)
    assert not any(item.startswith(DEST) for item in frame["summary"]["touches"])
    assert frame["command"] == command


#: A push that sends refs other than the current branch's commits, or to another remote than its upstream's:
#: `outgoing_ci` reads only the current branch against its upstream, so it says it couldn't list.
OTHER_REFS = {
    "other-branch": "git push origin zz-other", "colon-refspec": "git push origin zz-other:main",
    "delete-refspec": "git push origin :zz-other", "forced-refspec": "git push origin +main",
    "two-refspecs": "git push origin main zz-other", "all": "git push --all", "mirror": "git push --mirror origin",
    "tags": "git push --tags", "follow-tags": "git push --follow-tags", "prune": "git push --prune origin",
    "delete": "git push --delete origin main", "delete-short": "git push -d origin main",
    "delete-in-cluster": "git push -fd origin main", "url-remote": "git push https://example.invalid/zz.git main",
    "another-remote": "git push zz-fork",
}


@pytest.mark.parametrize("command", OTHER_REFS.values(), ids=OTHER_REFS)
def test_a_push_of_refs_other_than_the_current_branch_says_it_couldnt_list(repo_dir, monkeypatch, command):
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen(
        "answers", f"{CI}\0".encode(), answers={"symbolic-ref": ("answers", b"refs/heads/main\n")}))
    assert git_config_guard.outgoing_ci(repo_dir, command) is None


def test_a_push_to_a_url_with_no_upstream_says_it_couldnt_list(repo_dir, monkeypatch):
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen(
        "answers", f"{CI}\0".encode(), answers={"for-each-ref": ("answers", b"*\n")}))
    assert git_config_guard.outgoing_ci(repo_dir, "git push https://example.invalid/zz.git") is None
    assert git_config_guard.outgoing_ci(repo_dir, "git push zz-remote") == [CI]


def test_a_detached_head_with_a_refspec_says_it_couldnt_list(repo_dir, monkeypatch):
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", _Popen(
        "answers", f"{CI}\0".encode(), answers={"symbolic-ref": ("fails", b"")}))
    assert git_config_guard.outgoing_ci(repo_dir, "git push origin main") is None
    assert git_config_guard.outgoing_ci(repo_dir, "git push origin HEAD") == [CI]


@pytest.mark.macos
@seatbelt
@pytest.mark.parametrize("value, lists", [
    ("matching", False), ("nothing", False), ("tracking", False), ("zz-unknown", False),
    ("simple", True), ("current", True), ("upstream", True), (None, True),
], ids=["matching", "nothing", "not-listed", "unknown", "simple", "current", "upstream", "unset"])
def test_a_push_default_that_may_send_other_branches_lists_neither(tmp_path, value, lists):
    """push.default as git reads it for the repository: one that may send branches other than the current one, or one
    not in the list (an older name git still reads, or a value git refuses), gives neither list."""
    repo = _cloned(tmp_path)
    _commit(repo, CI)
    if value is not None:
        _git(repo, "config", "push.default", value)
    found = (git_config_guard.outgoing_ci(repo, "git push"), git_config_guard.push_destination(repo, "git push"))
    origin = _git(repo, "remote", "get-url", "origin").stdout.strip()
    assert found == (([CI], [origin]) if lists else (None, None))


@pytest.mark.macos
@seatbelt
@pytest.mark.parametrize("where", ["top", "linked-top", "tracked-subfolder", "untracked-subfolder", "bare",
                                   "other-work-tree", "plain-below-a-repository"])
def test_only_the_top_of_the_run_folders_own_repository_is_read(tmp_path, where):
    """The run folder must be its own repository's top (links resolved): a folder below a top, a bare repository, a
    repository whose work tree is elsewhere, or a folder inside another repository give neither list."""
    repo = _cloned(tmp_path)
    _commit(repo, CI)
    folder = repo
    if where == "linked-top":
        folder = tmp_path / "zz-link"
        folder.symlink_to(repo)
    elif where == "tracked-subfolder":
        folder = repo / ".github"
    elif where == "untracked-subfolder":
        folder = repo / "zz-untracked"
        folder.mkdir()
    elif where == "bare":
        folder = tmp_path / "remote.git"
    elif where == "other-work-tree":
        (tmp_path / "zz-elsewhere").mkdir()
        _git(repo, "config", "core.worktree", str(tmp_path / "zz-elsewhere"))
    elif where == "plain-below-a-repository":
        outer = _init(tmp_path / "zz-outer", "-b", "main").parent
        folder = outer / "zz-plain"
        folder.mkdir()
    found = (git_config_guard.outgoing_ci(folder, "git push"), git_config_guard.push_destination(folder, "git push"))
    origin = _git(repo, "remote", "get-url", "origin").stdout.strip()
    assert found == (([CI], [origin]) if where in ("top", "linked-top") else (None, None))


@pytest.mark.macos
@seatbelt
async def test_the_card_for_a_matching_push_default_says_it_couldnt_list_them(execution_db, tmp_path, monkeypatch):
    repo = _cloned(tmp_path)
    _commit(repo, CI)
    _git(repo, "config", "push.default", "matching")
    frame = await _push_card(monkeypatch, repo)
    assert frame["summary"]["touches"][:2] == [command_confirm.PUSH_UNKNOWN, command_confirm.PUSH_UNLISTED]
    assert CI not in str(frame) and frame["command"] == "git push"


@pytest.mark.parametrize("answer", [b"/zz/elsewhere\n", None], ids=["another-top", "no-top"])
def test_a_work_tree_other_than_the_folder_lists_neither_with_the_fake_launcher(repo_dir, monkeypatch, answer):
    fake = _Popen("answers", LISTING, answers={
        "--show-toplevel": ("answers", answer) if answer else ("fails", b""),
        "for-each-ref": ("answers", b"*origin\n")})
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", fake)
    assert git_config_guard.push_destination(repo_dir, "git push") is None
    assert git_config_guard.outgoing_ci(repo_dir, "git push") is None


def test_a_folder_without_its_own_git_folder_lists_neither_even_when_git_names_it_the_top(repo_dir, monkeypatch):
    folder = repo_dir / "zz-below"
    folder.mkdir()
    fake = _Popen("answers", LISTING, answers={"--show-toplevel": ("answers", f"{folder}\n".encode()),
                                               "for-each-ref": ("answers", b"*origin\n")})
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", fake)
    assert git_config_guard.push_destination(folder, "git push") is None
    assert git_config_guard.outgoing_ci(folder, "git push") is None
    assert fake.launched == []                          # the folder above is never asked
