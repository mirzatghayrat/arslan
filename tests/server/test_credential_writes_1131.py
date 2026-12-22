"""#1131 (the coordinator's decision (B), 2026-12-03): a file-tool write to a credential or settings file gets the same
answer a command writing it gets: a card of its own, every time, in every mode, Full access included (Plan refuses).

Commands: `terminal_policy`'s `protected-write` rule is once-only, so a command writing such a file asks on its own
card, never answered by a grant or a mode. The file tools: the working folder's card, once per conversation, and none
under Full access; with the home folder as the working folder, `write_file` wrote ~/.ssh/authorized_keys with no card.
Now the write raises `CredentialFile` (a RunLater) on the resolved path and on the path as written through each link,
matched by the commands' own list on the home-relative path, so the gate asks HR-2a's once-only card, which no grant
answers, and the executor writes only the path that card named.

The list itself: `protected-write` missed most of `command_sandbox.user_secrets()` (`cp a ~/.cargo/credentials.toml`
ran outside the sandbox with no card). It now covers every name there, so both tools answer one list.

Driven through the real gate, permissions and executors in a scratch HOME with fake files.
"""
import sys
import unicodedata
from pathlib import Path

import pytest

from server.db import session as db_session
from server.db.companion_models import ConversationContext
from server.orchestrator import tool_gates
from server.registry import file_tools
from server.services import (command_sandbox, hard_rules, permission_store, permissions, runtime_messages,
                             settings_service, terminal_policy, workspace_paths)
from server.services.permissions import Context, Request

CONV = "conv-1131-cred"
MODES = ("ask", "ask_risky", "full_access")
#: Credential and settings files under home: user_secrets() names, a glob backup, and protected-write's own names.
CREDENTIALS = (".ssh/authorized_keys", ".ssh/config", ".aws/credentials", ".cargo/credentials.toml",
               ".config/gh/hosts.yml", ".vault-token", ".claude.json.backup.1700000000", ".zshrc",
               ".config/op/new/deeper.json", "Library/Application Support/Google/Chrome/Default/Cookies")


class Asker:
    def __init__(self, approve=True, scope=None):
        self.frames: list[dict] = []
        self.approve, self.scope = approve, scope

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": self.approve, "scope": self.scope, "note": "", "by": "mac"}


@pytest.fixture
def home(execution_db, monkeypatch, tmp_path):
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    home = (tmp_path / "home").resolve()
    for rel in (".ssh/authorized_keys", ".ssh/config", ".aws/credentials", ".cargo/credentials.toml"):
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text("original")
    (home / "work/.ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def folder(db):
        return home

    async def chosen(db):
        return False
    for name in ("workspace_dir", "workspace_dir_for_run"):
        monkeypatch.setattr(settings_service, name, folder)
    monkeypatch.setattr(settings_service, "workspace_is_default", chosen)

    async def en():
        return "en"
    monkeypatch.setattr(runtime_messages, "selected_locale", en)
    from server.orchestrator import command_gate
    monkeypatch.setattr(command_gate, "_folder_for_run", folder)
    return home


async def _mode(mode):
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(ConversationContext, CONV) or ConversationContext(id=CONV)
        row.permission_mode = mode
        db.add(row)
        await db.commit()


def _args(tool, path):
    return ({"path": path, "content": "changed"} if tool == "write_file"
            else {"path": path, "old_string": "original", "new_string": "changed\nand more"})


async def _call(tool, path, home, asker):
    """The gate, then (when it lets the call through) the executor, as tool_loop runs them."""
    from server.orchestrator.turn_state import ToolTurn

    async def confirm(action, target):
        return (await permissions.decide(Request(kind="workspace_write", target=str(home), title="write?",
                                                 detail=target), Context(CONV, task_id="t"))).allowed
    with permissions.asking_with(asker):
        refused = await tool_gates.workspace_write(tool, _args(tool, path), ToolTurn(
            resolve_tools=None, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_workspace_write=confirm, conversation_id=CONV))
    if refused is not None:
        return refused
    executor = file_tools.WriteFileExecutor() if tool == "write_file" else file_tools.EditFileExecutor()
    return await executor.execute(_args(tool, path))


def _kinds(asker):
    return [f.get("kind") for f in asker.frames]


TITLE = runtime_messages.render("card_credential_write", "en", name="config")


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("rel", CREDENTIALS)
async def test_a_credential_write_asks_its_own_card_in_every_mode_and_writes_on_yes(home, mode, rel):
    await _mode(mode)
    held = (home / rel).exists()            # the fixture's "original": a line the masked view hides (#1113)
    asker = Asker()
    result = await _call("write_file", str(home / rel), home, asker)
    assert _kinds(asker) == ["run_later"], (mode, rel, asker.frames)            # one card, its own, Full access too
    if held:
        # #1113: after the card, a whole-file write over a hidden value is still refused, the file untouched
        assert result.get("code") == "masked" and (home / rel).read_text() == "original", (mode, rel, result)
    else:
        assert result.get("ok") is True and (home / rel).read_text() == "changed", (mode, rel, result)


@pytest.mark.parametrize("mode", MODES)
async def test_no_means_not_written_and_edit_file_asks_too(home, mode):
    await _mode(mode)
    asker = Asker(approve=False)
    result = await _call("edit_file", str(home / ".ssh/config"), home, asker)
    assert _kinds(asker) == ["run_later"] and result["ok"] is False
    assert (home / ".ssh/config").read_text() == "original"


@pytest.mark.parametrize("mode", ("ask", "ask_risky"))
async def test_an_earlier_grant_for_the_folder_never_covers_it(home, mode):
    await _mode(mode)
    granted = Asker(scope="conversation")
    assert (await _call("write_file", str(home / "work/notes.txt"), home, granted)).get("ok") is True
    assert _kinds(granted) == ["workspace_write"]
    again = Asker(approve=False)
    result = await _call("write_file", str(home / ".aws/credentials"), home, again)
    assert _kinds(again) == ["run_later"] and result["ok"] is False
    assert (home / ".aws/credentials").read_text() == "original"


async def test_the_card_says_what_the_file_is_in_the_users_language(home, monkeypatch):
    await _mode("full_access")

    async def zh():
        return "zh"
    monkeypatch.setattr(runtime_messages, "selected_locale", zh)
    asker = Asker(approve=False)
    await _call("write_file", str(home / ".ssh/config"), home, asker)
    [frame] = asker.frames
    assert runtime_messages.render("card_credential_write", "zh", name="config") in str(frame)


async def test_the_executor_alone_writes_only_the_path_a_card_named(home):
    """Defence in depth, as HR-2a: without this call's yes the executor refuses on its own."""
    result = await file_tools.WriteFileExecutor().execute(_args("write_file", str(home / ".ssh/authorized_keys")))
    assert result["ok"] is False and (home / ".ssh/authorized_keys").read_text() == "original"


def _nfd_home(home):
    return Path(unicodedata.normalize("NFD", str(home)))


@pytest.mark.parametrize("route", [
    "{home}/work/../.ssh/config",                           # a `..` out and back
    "{home}/to-ssh/config",                                 # a link in the working folder to ~/.ssh
    "{home}/.config/op/new/deeper.json",                    # folders the write makes
])
async def test_every_route_to_it_asks(home, route):
    (home / "to-ssh").symlink_to(home / ".ssh", target_is_directory=True)
    path = route.format(home=home, nfd=_nfd_home(home))
    await _mode("full_access")
    asker = Asker(approve=False)
    result = await _call("write_file", path, home, asker)
    assert result["ok"] is False and (home / ".ssh/config").read_text() == "original", (route, result)
    assert not (home / ".config/op").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="macOS volumes fold letter case and Unicode form")
@pytest.mark.parametrize("route", [
    "{home}/.SSH/Config",                                   # another letter case (APFS folds it)
    "{nfd}/.ssh/config",                                    # the home folder's name in NFD
    "/System/Volumes/Data{home}/.ssh/config",               # macOS's data volume spelling
])
async def test_every_macos_spelling_of_it_asks(home, route):
    """The same file by spellings only macOS's volumes fold: the macOS job runs them."""
    await test_every_route_to_it_asks(home, route)


async def test_home_is_found_by_identity_not_by_how_HOME_spells_it(home, monkeypatch, tmp_path):
    """$HOME may name the home folder through a link (or another letter case): the write lands at its real path, and
    the commands' list is still read from home's top."""
    alias = tmp_path / "home-alias"
    alias.symlink_to(home, target_is_directory=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: alias))
    monkeypatch.setenv("HOME", str(alias))
    await _mode("full_access")
    asker = Asker(approve=False)
    # ~/.zshrc: on the commands' list, not a user secret, so only home's identity finds it
    assert (await _call("write_file", str(home / ".zshrc"), home, asker))["ok"] is False
    assert _kinds(asker) == ["run_later"] and not (home / ".zshrc").exists()


@pytest.mark.parametrize("old", ["original", "absent text"])
async def test_edit_file_without_the_card_never_reads_a_credential_file(home, old):
    """The executor alone (no card's yes): refused as a credential file before reading it, the same answer whatever
    old_string is."""
    result = await file_tools.EditFileExecutor().execute(
        {"path": str(home / ".ssh/config"), "old_string": old, "new_string": "changed"})
    assert result["ok"] is False and "appear" not in result["error"], result
    assert (home / ".ssh/config").read_text() == "original"


async def test_a_link_named_like_one_asks_as_written(home):
    """~/.ssh as a link to another folder: the command text `~/.ssh/config` asks, so the file tool asks too."""
    (home / "dotfiles").mkdir()
    (home / ".gnupg").symlink_to(home / "dotfiles", target_is_directory=True)
    await _mode("full_access")
    asker = Asker(approve=False)
    assert (await _call("write_file", str(home / ".gnupg/gpg.conf"), home, asker))["ok"] is False
    assert _kinds(asker) == ["run_later"] and not (home / "dotfiles/gpg.conf").exists()


@pytest.mark.parametrize("rel", ["work/.ssh/config", ".sshx", "notes/.aws-notes.txt"])
async def test_a_file_named_alike_elsewhere_is_an_ordinary_write(home, rel):
    """As for commands: only the names at home's top (a project's own `.ssh` folder isn't one)."""
    await _mode("full_access")
    asker = Asker()
    (home / rel).parent.mkdir(parents=True, exist_ok=True)
    assert (await _call("write_file", str(home / rel), home, asker))["ok"] is True and not asker.frames


async def test_npmrc_keeps_its_run_later_card(home):
    await _mode("full_access")
    asker = Asker(approve=False)
    await _call("write_file", str(home / ".npmrc"), home, asker)
    [frame] = asker.frames
    assert "Another program runs it or loads it as settings later" in str(frame)


@pytest.mark.parametrize("answer, shown", [(None, False), ({"by": None, "away": True}, False), ({"by": None}, True),
                                           ({"by": "mac", "approved": False}, True)])
@pytest.mark.parametrize("rel, listed", [(".npmrc", True), (".aws/credentials", True), (".vscode/tasks.json", False)])
@pytest.mark.parametrize("tool, size", [("write_file", "Size: 7 bytes"), ("edit_file", "Lines added: 2, removed: 1")])
async def test_a_card_nobody_saw_leaves_only_the_path_and_size(home, answer, shown, rel, listed, tool, size):
    """Nobody to ask (a scheduled run), or a card that never opened: the ledger row holds a credential file's path and
    size. A card that was shown leaves what it showed, and another file's row keeps the text the Inbox shows."""
    from sqlalchemy import select

    from server.db.models import ApprovalEvent

    async def asker(frame):
        assert "changed" in frame["detail"]
        return answer
    assert (await _call(tool, str(home / rel), home, answer and asker))["ok"] is False
    async with db_session.AsyncSessionLocal() as db:
        [row] = (await db.execute(select(ApprovalEvent))).scalars()
    assert row.kind == "run_later" and row.detail.startswith(f"{home / rel}\n")
    if listed and not shown:
        assert row.detail == f"{home / rel}\n{size}"
    else:
        assert "changed" in row.detail


# ── the commands' list: every user_secrets() name, and the per-mode table ────────────────────────────────────────

@pytest.mark.parametrize("name", command_sandbox._SECRETS)
@pytest.mark.parametrize("form", ["cp a {p}", "printf x > {p}", "printf x >> {p}/x"])
def test_a_command_writing_any_user_secret_asks_this_time_only(name, form):
    command = form.format(p="~/" + name.replace(" ", "\\ "))
    for outside in (False, True):
        assert "protected-write" in terminal_policy.ask_rules(command, outside=outside), (command, outside)


def test_the_glob_backups_are_on_it_too():
    assert "protected-write" in terminal_policy.ask_rules("cp a ~/.claude.json.backup.1700000000", outside=True)


@pytest.mark.parametrize("mode", MODES)
async def test_the_per_mode_answer_equals_the_commands(home, mode):
    """One row per mode: a command writing the file and a file-tool write of it both show a card the mode doesn't
    answer, and neither is answered by an earlier grant."""
    await _mode(mode)
    command = "printf x > ~/.cargo/credentials.toml"
    rules = sorted(terminal_policy.ask_rules(command, outside=True))
    request = Request(kind="command", target="rules:" + "|".join(rules), title="run?", detail=command)
    assert hard_rules.never_auto(request) is True
    asker = Asker(approve=False)
    with permissions.asking_with(asker):
        decision = await permissions.decide(request, Context(CONV, task_id="t"))
    assert asker.frames and not decision.allowed
    file_asker = Asker(approve=False)
    await _call("write_file", str(home / ".cargo/credentials.toml"), home, file_asker)
    assert _kinds(file_asker) == ["run_later"]
    assert hard_rules.never_auto(Request(kind="workspace_write", target=str(home), title="w",
                                         detail=str(home / ".cargo/credentials.toml"))) is True


async def test_plan_refuses_both(home, monkeypatch):
    from tests.server.test_s5a_permission_modes import _run_tool
    import tests.server.test_s5a_permission_modes as s5a
    monkeypatch.setattr(s5a, "CONV", CONV)
    await _mode("plan")
    for tool_key, args in (("write_file", _args("write_file", str(home / ".ssh/config"))),
                           ("edit_file", _args("edit_file", str(home / ".ssh/config")))):
        result, ran = await _run_tool(monkeypatch, tool_key, args)
        assert ran == [] and result.get("code") == "plan_mode", (tool_key, result)
    assert workspace_paths.CredentialFile is not None


# ── max review round 1 ───────────────────────────────────────────────────────────────────────────────────────────

async def test_a_secret_reached_by_its_real_name_asks(home):
    """~/.kube is a link to ~/dotfiles/kube: the sandbox closes the real folder, so a write by the real name asks."""
    (home / "dotfiles/kube").mkdir(parents=True)
    (home / ".kube").symlink_to(home / "dotfiles/kube", target_is_directory=True)
    await _mode("full_access")
    asker = Asker(approve=False)
    assert (await _call("write_file", str(home / "dotfiles/kube/config"), home, asker))["ok"] is False
    assert _kinds(asker) == ["run_later"] and not (home / "dotfiles/kube/config").exists()


async def test_a_write_through_a_link_to_a_protected_link_asks(home):
    """~/work/x -> ~/.config/fish -> ~/dotfiles/fish: `.config/fish` is on the commands' list (not a user secret),
    and it is read as such at the second link."""
    (home / "dotfiles/fish").mkdir(parents=True)
    (home / ".config").mkdir()
    (home / ".config/fish").symlink_to(home / "dotfiles/fish", target_is_directory=True)
    (home / "work/x").symlink_to(home / ".config/fish", target_is_directory=True)
    await _mode("full_access")
    asker = Asker(approve=False)
    assert (await _call("write_file", str(home / "work/x/config.fish"), home, asker))["ok"] is False
    assert _kinds(asker) == ["run_later"] and not (home / "dotfiles/fish/config.fish").exists()


async def test_the_card_title_shows_the_name_cleaned(home):
    await _mode("full_access")
    name = "conf\u202eig\nRuns: evil"
    asker = Asker(approve=False)
    await _call("write_file", str(home / ".ssh" / name), home, asker)
    [frame] = asker.frames
    title = frame["title"]
    assert "‮" not in title and "\n" not in title and "/bin/sh" not in title, ascii(title)


@pytest.mark.parametrize("script", ["python3 -c \"private_keys = load_keys()\"",
                                    "python3 -c \"print('Library/Safari')\"",
                                    "python3 -c \"print('Library/Cookies', '.config/op')\""])
def test_the_new_names_in_script_text_are_no_card(script):
    """Max review (4): the user_secrets() names are read only as home paths, not searched in a script's text."""
    assert "protected-write" not in terminal_policy.ask_rules(script, outside=True)


def test_a_script_naming_an_older_protected_name_still_asks():
    script = "python3 -c \"open(os.path.expanduser('~/.zshrc'), 'a')\""
    assert "protected-write" in terminal_policy.ask_rules(script, outside=True)


@pytest.mark.parametrize("rel", [".claude/CLAUDE.md", ".claude/skills/notes/SKILL.md", ".codex/AGENTS.md",
                                 ".gemini/GEMINI.md"])
async def test_another_ais_instruction_files_ask_their_own_card_under_full_access(home, rel):
    """The user's decision (2026-12-03): writing another AI tool's instruction files at home keeps its once-only card,
    Full access included, as `protected-write` asks for a command writing them. In a project folder they stay
    ordinary files (run_later's ruling)."""
    await _mode("full_access")
    asker = Asker(approve=False)
    assert (await _call("write_file", str(home / rel), home, asker))["ok"] is False
    assert _kinds(asker) == ["run_later"] and not (home / rel).exists()
    project = Asker()
    assert (await _call("write_file", str(home / "work" / "CLAUDE.md"), home, project))["ok"] is True
    assert not project.frames
