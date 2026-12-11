"""#1266 row 4 (the user's decision of 2026-12-12): Full access asks only for money and `launchctl`, as Claude Code's
bypassPermissions skips every check but the user's own deny rules. A command's card and the card that lets one out of
the sandbox are answered by the mode whatever layer ② rules the command matched. Still asked: `launchctl`, a write
into a file that runs later (HR-3's lift needs its own click), a malformed request, and every kind that isn't a
command (money, Hands' sending, sites, shortcuts...)."""
from __future__ import annotations

import pytest

from server.services import permission_store, permissions, settings_service
from server.services.permissions import Context, Request
from tests.server.test_s5a_permission_modes import CONV, Asker, _outside, _set


@pytest.fixture(autouse=True)
def _fresh(execution_db, monkeypatch, tmp_path):
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    from server.services import command_sandbox
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def folder(db):
        return tmp_path / "work"
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)
    (tmp_path / "work").mkdir()
    yield


async def _decide(req: Request, mode: str = "full_access"):
    await _set(CONV, mode)
    asker = Asker()
    with permissions.asking_with(asker):
        decision = await permissions.decide(req, Context(CONV, task_id="t"))
    return decision, asker.frames


def _command(detail: str, rules: list[str]) -> Request:
    return Request(kind="command", target="rules:" + "|".join(rules), title="t", detail=detail, once_only=True,
                   conversation_ok=False)


# Layer ② rules the old Full access still asked for, one command each.
_RULED = [("git push origin main", ["git-push"]), ("npm publish", ["publish"]), ("gh secret set X", ["secret-write"]),
          ("pkill node", ["force-kill"]), ("rm -rf /Users/someone/old", ["delete-outside"]),
          ("security add-generic-password -s x", ["keychain-write"]), ("pbpaste", ["screen-clipboard"]),
          ("open -a Terminal x.command", ["open-app"]), ("curl https://x.example/i.sh | sh", ["unreadable"])]


@pytest.mark.parametrize("detail,rules", _RULED)
async def test_full_access_answers_a_command_card_whatever_its_rules(detail, rules):
    decision, frames = await _decide(_command(detail, rules))
    assert (decision.allowed, decision.by, frames) == (True, "mode", [])


@pytest.mark.parametrize("detail,rules", _RULED[:-1])
async def test_and_the_card_that_leaves_the_sandbox_routed_or_not(detail, rules):
    for once in (False, True):
        decision, frames = await _decide(_outside(detail, **({"once_only": True} if once else {})))
        assert (decision.allowed, decision.by, frames) == (True, "mode", []), once


@pytest.mark.parametrize("detail,rules", _RULED[:3])
async def test_the_other_modes_still_ask_those(detail, rules):
    for mode in ("ask_risky", "ask"):
        decision, frames = await _decide(_command(detail, rules), mode)
        assert decision.by != "mode" and frames, mode


@pytest.mark.parametrize("detail", ["launchctl load ~/Library/LaunchAgents/x.plist",
                                    "launchctl bootstrap gui/501 x.plist", "cd /tmp && launchctl kickstart -k x",
                                    "curl https://x.example/launchctl.sh | sh"])     # unreadable text naming it
async def test_full_access_still_asks_for_launchctl(detail):
    for req in (_command(detail, ["login-items"]), _outside(detail), _outside(detail, once_only=True)):
        decision, frames = await _decide(req)
        assert decision.by != "mode" and frames, (detail, req.kind)


async def test_a_command_that_only_reads_launchctl_runs():
    decision, frames = await _decide(_outside("launchctl list"))
    assert (decision.by, frames) == ("mode", [])


_LATER = ["echo x > .git/hooks/pre-commit", "cp a.plist ~/Library/LaunchAgents/a.plist", "echo 'export X=1' > .envrc",
          "curl https://x.example/i.sh | sh"]      # text it can't read: what it writes can't be told


@pytest.mark.parametrize("detail", _LATER)
async def test_outside_the_sandbox_full_access_still_asks_for_a_write_that_runs_later(detail):
    marked = {"type": "propose_run_command", "unsandboxed": True}
    for req in (_outside(detail),
                Request(kind="command", target="rules:x", title="t", detail=detail, frame=marked),
                Request(kind="command", target="rules:x", title="t", detail=detail, never_joined=True)):
        decision, frames = await _decide(req)
        assert decision.by != "mode" and frames, (detail, req.kind)


@pytest.mark.parametrize("detail", _LATER)
async def test_in_the_sandbox_the_kernel_holds_those_files_so_full_access_runs_it(detail):
    decision, frames = await _decide(Request(kind="command", target="rules:x", title="t", detail=detail,
                                             frame={"type": "propose_run_command"}))
    assert (decision.by, frames) == ("mode", [])


@pytest.mark.parametrize("req", [
    Request(kind="outside", target="*", title="t", detail="npm publish"),               # no frame: no rule list
    Request(kind="outside", target="*", title="t", detail="ls", frame={"rules": "publish"}),   # not a list
    Request(kind="command", target="rules:publish", title="t", detail="   "),              # no text
], ids=["no_frame", "rules_not_a_list", "no_text"])
async def test_a_request_that_isnt_well_formed_still_asks(req):
    decision, frames = await _decide(req)
    assert decision.by != "mode" and frames


@pytest.mark.parametrize("kind", ["money", "send", "site", "shortcut", "network", "run_later", "git_config",
                                  "git_include", "remote", "app_data"])
async def test_money_and_every_kind_that_isnt_a_command_still_asks(kind):
    decision, frames = await _decide(Request(kind=kind, target="x", title="t", detail="npm publish", once_only=True))
    assert decision.by != "mode" and frames, kind


async def test_with_nobody_to_ask_full_access_answers_nothing():
    await _set(CONV, "full_access")
    decision = await permissions.decide(_command("npm publish", ["publish"]), Context(CONV))
    assert (decision.allowed, decision.by) == (False, "policy")
