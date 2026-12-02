"""v0.1.66 (remembered git push, docs/plans/0166/remembered-approvals.md): the push card offers "Always" from a Mac
window for a plain push of the current branch it can read whole; the rule answers that project's pushes to that
destination, on the kind of branch it was given for (the remote's default branch, or any other).

The card stays this time only: a force push, a delete, --mirror/--all/--tags, a `+` or `:` refspec, an outgoing CI
file, a destination it can't read, a url rewrite that could apply (the repository's, the user's or the system's
config; an include there), anything else on the line. With nobody to ask, no rule answers (S1)."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from server.orchestrator import command_gate
from server.services import (approvals, command_confirm, command_sandbox, git_config_guard, permission_store,
                             permissions, settings_service)
from tests.server.test_hr1c_git_view import _git
from tests.server.test_hr2b_git_cards import CI, OTHER, _cloned, _commit

pytestmark = [pytest.mark.macos, pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                                                    reason="git is asked in seatbelt, which is macOS-only")]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    permissions._reset_for_tests()
    approvals._reset_for_tests()
    monkeypatch.setattr(command_sandbox, "GIT_REFUSED_IN", set())
    yield
    permissions._reset_for_tests()
    approvals._reset_for_tests()


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """An empty home for the user's git config (the system's is read as it is on this Mac)."""
    folder = tmp_path / "home"
    folder.mkdir()
    real = git_config_guard.remembered_push
    monkeypatch.setattr(git_config_guard, "remembered_push", lambda f, c, home=None: real(f, c, home or folder))
    return folder


def _topic(tmp_path: Path, *paths: str) -> Path:
    repo = _cloned(tmp_path)
    _git(repo, "checkout", "-q", "-b", "topic")
    _git(repo, "push", "-q", "-u", "origin", "topic")
    _commit(repo, *(paths or (OTHER,)))
    return repo


def _key(repo: Path, command: str, home: Path) -> str | None:
    return git_config_guard.remembered_push(repo, command, home)


def _origin(repo: Path) -> str:
    return _git(repo, "remote", "get-url", "origin").stdout.strip()


# ── what can be keyed ────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_plain_push_is_keyed_on_its_destination_and_branch_kind(tmp_path, home):
    repo = _topic(tmp_path)
    assert _key(repo, "git push", home) == f"{_origin(repo)}|other"
    assert _key(repo, "git push origin topic", home) == f"{_origin(repo)}|other"
    _git(repo, "checkout", "-q", "main")
    _commit(repo, OTHER)
    assert _key(repo, "git push", home) == f"{_origin(repo)}|default"


def test_a_default_branch_that_cant_be_read_counts_as_the_default(tmp_path, home):
    repo = _topic(tmp_path)
    _git(repo, "symbolic-ref", "-d", "refs/remotes/origin/HEAD")
    assert _key(repo, "git push", home) == f"{_origin(repo)}|default"


@pytest.mark.parametrize("command", [
    "git push --force", "git push -f", "git push -uf origin topic", "git push --force-with-lease",
    "git push --force-with-lease=topic", "git push --force-if-includes", "git push origin +topic",
    "git push origin topic:main", "git push origin :topic", "git push --delete origin topic", "git push --mirror",
    "git push --all", "git push --tags", "git push origin topic && echo done", "git -C . push",
    "GIT_DIR=x git push"])
def test_these_stay_this_time_only(tmp_path, home, command):
    assert _key(_topic(tmp_path), command, home) is None


def test_an_outgoing_ci_file_stays_this_time_only(tmp_path, home):
    assert _key(_topic(tmp_path, CI, OTHER), "git push", home) is None


@pytest.mark.parametrize("where", ["repository", "user", "user-xdg"])
def test_a_url_rewrite_that_could_apply_stays_this_time_only_and_one_that_cant_doesnt(tmp_path, home, where):
    repo = _topic(tmp_path)
    origin = _origin(repo)
    config = {"repository": repo / ".git" / "config", "user": home / ".gitconfig",
              "user-xdg": home / ".config" / "git" / "config"}[where]
    config.parent.mkdir(parents=True, exist_ok=True)
    with config.open("a") as out:
        out.write('[url "https://zz-elsewhere.example/"]\n\tinsteadOf = https://zz-unrelated.example/\n')
    assert _key(repo, "git push", home) == f"{origin}|other"
    with config.open("a") as out:
        out.write(f'[url "https://zz-elsewhere.example/"]\n\tpushInsteadOf = {origin[:5]}\n')
    assert _key(repo, "git push", home) is None


def test_an_include_in_the_users_config_stays_this_time_only(tmp_path, home):
    repo = _topic(tmp_path)
    (home / ".gitconfig").write_text("[include]\n\tpath = zz-other.gitconfig\n")
    assert _key(repo, "git push", home) is None


# ── the card, the rule, and what it answers ──────────────────────────────────────────────────────────────────────────

class _Asker:
    def __init__(self, scope: str = "always", by: str = "mac"):
        self.frames: list[dict] = []
        self.scope, self.by = scope, by

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": True, "scope": self.scope, "note": "", "by": self.by, "call_id": frame["call_id"]}


async def _push(monkeypatch, folder: Path, command: str = "git push", asker=None) -> list[dict]:
    async def run_folder():
        return folder
    monkeypatch.setattr(command_gate, "run_folder", run_folder)
    monkeypatch.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="ask_risky"))
    asker = asker or _Asker()
    with permissions.asking_with(asker):
        assert await command_confirm.Confirmations("c1").command(command, []) is True
    return asker.frames


async def _rules() -> list:
    from server.db import session as db_session
    async with db_session.AsyncSessionLocal() as db:
        return await permission_store.list_rules(db, "command")


async def test_always_is_remembered_and_answers_the_next_push_of_another_branch(execution_db, tmp_path, monkeypatch,
                                                                                 home):
    repo = _topic(tmp_path)
    [frame] = await _push(monkeypatch, repo)
    assert frame["options"] == ["once", "always"]
    [rule] = await _rules()
    assert rule.target == f"cmd:{repo}|git-push|{_origin(repo)}|other"
    assert "⁨" in rule.label and "branches other than its default" in rule.label
    _git(repo, "checkout", "-q", "-b", "topic2")
    _commit(repo, "src/zz_second.py")
    assert await _push(monkeypatch, repo, "git push -u origin topic2") == []           # no card: the rule answers
    assert len(await _push(monkeypatch, repo, "git push -u origin topic2 --force")) == 1    # forced: the card


async def test_a_rule_for_other_branches_doesnt_answer_the_default_branch(execution_db, tmp_path, monkeypatch, home):
    repo = _topic(tmp_path)
    await _push(monkeypatch, repo)
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "src/zz_on_main.py")
    [frame] = await _push(monkeypatch, repo, asker=_Asker("once"))
    assert frame["options"] == ["once", "always"]                   # its own "Always", for the default branch


async def test_it_doesnt_answer_another_project_or_a_ci_push(execution_db, tmp_path, monkeypatch, home):
    repo = _topic(tmp_path / "a")
    await _push(monkeypatch, repo)
    other = _topic(tmp_path / "b")
    assert len(await _push(monkeypatch, other, asker=_Asker("once"))) == 1
    _commit(repo, CI)
    [frame] = await _push(monkeypatch, repo, asker=_Asker("once"))
    assert frame["options"] == ["once"]


@pytest.mark.parametrize("by", ["island", "phone", "inbox"])
async def test_only_a_mac_window_gives_always(execution_db, tmp_path, monkeypatch, home, by):
    await _push(monkeypatch, _topic(tmp_path), asker=_Asker("always", by))
    assert await _rules() == []


async def test_with_nobody_to_ask_a_remembered_push_answers_nothing(execution_db, tmp_path, monkeypatch, home):
    """S1: a scheduled run reads no rule; its card is refused by policy, and nothing is remembered from it."""
    repo = _topic(tmp_path)
    await _push(monkeypatch, repo)
    key = await command_confirm._remembered_push("git push", repo)
    request = approvals._command_request("git push", ["git-push"], None, remembered=key)
    assert request.target == f"cmd:{key}" and permissions.current_asker() is None
    assert (await permissions.decide(request, permissions.Context("c1"))).allowed is False
    assert approvals._command_request("git push", ["git-push"], None).once_only       # no key: this time only


async def test_a_command_rule_answers_only_a_remembered_push(execution_db):
    """A stray `command` rule (`text:…`, `unsandboxed:*`, `rules:…`) answers no card; a `cmd:` one answers its own."""
    from server.db import session as db_session
    targets = ["text:git push", "unsandboxed:*", "rules:git-push", "cmd:/zz|git-push|zz.example:a/b.git|other"]
    async with db_session.AsyncSessionLocal() as db:
        for target in targets:
            await permission_store.add_rule(db, "command", target)
        await db.commit()
        for target in targets:
            request = permissions.Request(kind="command", target=target, title="t", always_label="x")
            decision, _, _ = await permissions._find_standing(db, request, permissions.Context("c1"))
            assert (decision is not None) == target.startswith("cmd:"), target


def test_the_label_is_in_the_users_language_with_each_path_isolated():
    key = "/zz/project|git-push|https://zz.example/a.git|default"
    assert approvals.push_label(key, "en") == ("pushes to ⁨https://zz.example/a.git⁩ from ⁨/zz/project"
                                               "⁩, to its default branch, until you take it back in Settings")
    assert approvals.push_label(key.replace("|default", "|other"), "zh").startswith("从 ⁨/zz/project⁩ 推送到")


@pytest.mark.parametrize("kw", [{"rules": ["git-push", "upload"]}, {"unsandboxed": True}, {"network": True},
                                {"run_later": ("x",)}], ids=["another rule", "outside", "network", "run later"])
def test_the_request_itself_keeps_a_key_only_for_a_lone_push_in_the_sandbox(kw):
    """The card's own check, whatever its caller passes: a key with anything else stays this time only."""
    key = "/zz/project|git-push|https://zz.example/a.git|other"
    rules = kw.pop("rules", ["git-push"])
    assert approvals._command_request("git push", rules, None, remembered=key, **kw).target.startswith("rules:")
    assert approvals._command_request("git push", ["git-push"], None, remembered=key).target == f"cmd:{key}"
