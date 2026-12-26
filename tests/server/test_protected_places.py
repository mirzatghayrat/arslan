"""The protected places at home, in the gate: one list for the card and the sandbox; the user's own click opens what the
card names, for that command; what can't work in the sandbox is refused at once, with what works instead."""
from __future__ import annotations

import re
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.orchestrator import command_gate
from server.services import card_purpose, command_confirm, command_sandbox, permissions, run_later, terminal_exec, terminal_policy
from tests.server.test_s1r1_go_and_routers import _turn, gate  # noqa: F401

RC_FILES = [".curlrc", ".config/curlrc", ".config/.curlrc", ".wgetrc", ".wget2rc", ".config/wget/wget2rc"]


@pytest.fixture
def home(gate, tmp_path):  # noqa: F811
    home = (tmp_path / "home").resolve()
    (home / "project").mkdir(parents=True)
    gate.setenv("HOME", str(home))

    async def folder(*_):
        return home / "project"
    gate.setattr(command_gate, "run_folder", folder)
    return home


async def _check(command, by="user", **args):
    """What the gate settled, and each card's keywords; `by` answers the card with yes."""
    cards = []

    async def card(*_, **kw):
        cards.append(kw)
        permissions.LAST_DECISION.set(SimpleNamespace(allowed=True, by=by))
        return True
    turn = replace(_turn([]), confirm_command=card)
    return await command_gate.check("run_command", {"command": command, **args}, turn), cards


# ── the list ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_every_name_opens_or_never_opens_by_the_rule_at_the_list(home):
    never = {name for name in command_sandbox.HOME_PROTECTED if command_sandbox.opens_on_click(f"{home}/{name}/x") is False}
    assert never == {".ssh", "Library/LaunchAgents", "Library/LaunchDaemons", "Library/StartupItems", "Library/Keychains",
                     "Library/Application Support/com.apple.backgroundtaskmanagementagent", "Library/Safari", "Library/Cookies",
                     *(f"Library/Application Support/{app}" for app in
                       ("Google/Chrome", "Firefox", "BraveSoftware", "Microsoft Edge", "Arc"))}
    for name, opens in ((".ssh/config", True), (".SSH/Known_Hosts", True), (".ssh/authorized_keys", False), (".ssh/config/x", False),
                        ("plain", None), (".zshrc2", None), ("project/.zshrc", None)):
        assert command_sandbox.opens_on_click(f"{home}/{name}") is opens, name
    assert command_sandbox.opens_on_click("/etc/hosts") is command_sandbox.opens_on_click("/Library/LaunchDaemons/x") is False


@pytest.mark.parametrize("name", dict.fromkeys(command_sandbox.HOME_PROTECTED))
def test_a_command_writing_any_name_of_the_list_asks(name):
    path = "~/" + (name + "/x" if name in run_later.HOME_TOOL_FOLDERS else name).replace(" ", "\\ ")
    for command in (f"echo x > {path}", f"cp a {path}"):
        assert "protected-write" in terminal_policy.ask_rules(command), command


def test_the_list_holds_every_name_the_card_looks_for_in_a_script():
    """So a name added for the card alone, which the sandbox wouldn't hold, is seen here."""
    looked_for = [".ssh", *(f".{n}" for n in re.search(r"zshrc\|[\w|]+", terminal_policy._PROTECTED_NAME)[0].split("|")),
                  ".config/fish", ".config/gh", ".config/gcloud", ".aws", ".gnupg", ".kube", ".azure", ".gsutil", ".config/rclone",
                  ".docker/config.json", ".netrc", ".npmrc", ".pypirc", ".git-credentials", ".gitconfig", ".rclone.conf", ".s3cfg",
                  ".boto", "Library/LaunchAgents", "Library/LaunchDaemons", "Library/StartupItems", "Library/Keychains", ".claude.json",
                  *run_later.HOME_TOOL_FOLDERS]
    assert all(terminal_policy._PROTECTED_NAME_C.search(name + "/") for name in looked_for)
    assert set(looked_for) <= set(command_sandbox.HOME_PROTECTED)


@pytest.mark.parametrize("name", [*RC_FILES, ".inputrc"])
async def test_the_settings_files_of_curl_and_wget_ask_and_open(home, name):
    plan, cards = await _check(f"echo 'proxy = x' >> ~/{name}")
    assert [card["opens"] for card in cards] == [(f"{home}/{name}",)] and plan.opens == (f"{home}/{name}",)


# ── the click ───────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command, names", [
    ("echo x > ~/.zshrc", [".zshrc"]), ("tee ~/.zshrc ~/.bashrc < a", [".zshrc", ".bashrc"]),
    ("cp a ~/.codex/AGENTS.md", [".codex/AGENTS.md"]), ("cp a b ~/.gemini/", [".gemini/a", ".gemini/b"]), ("mv ~/.wgetrc a", [".wgetrc"]),
    ("dd if=a of=~/.netrc", [".netrc"]), ("chmod 600 ~/.aws/credentials", [".aws/credentials"]), ("install a ~/.profile", [".profile"]),
    ("cd ~ && echo x > ~/.codex/../.zshrc", [".zshrc"]), ("touch \"$X\" ~/.zshrc a", [".zshrc"]),
    ("cd ~/.codex && cp a AGENTS.md; echo x > ~/.zshrc", [".zshrc", ".codex/AGENTS.md"]),
    ("[ -e a ] && cd ~; echo x > .zshrc; echo x > ~/.bashrc", [".bashrc"]), ("env A=1 tee ~/.zshrc < a", [".zshrc"]),
    ("echo x > ~/.zshrc; git status", [".zshrc"]), ("cd ~/.claude && touch new.md", [".claude/new.md"])])
async def test_the_card_names_what_its_click_opens_and_nothing_else(home, command, names):
    (home / ".gemini").mkdir()
    plan, cards = await _check(command)
    assert len(cards) == 1 and list(cards[0].get("opens", ())) == list(plan.opens) == [f"{home}/{name}" for name in names]


#: Lines whose yes could open nothing: Arslan can't read them, or can't tell which place they write.
NO_YES = ["cat a >> $HOME/.zshrc; tee -a ~/.bashrc < a", "cp ~/.zshrc a", "cp -R . ~/.gemini/", "touch ~/.config/gh/$X",
          "tee ~/.zshrc < a; perl x.pl", "python3 -c \"open('/x/.zshrc', 'w')\"", "perl -e 'print 1' ~/.zshrc"]


@pytest.mark.parametrize("command", NO_YES)
async def test_a_line_whose_yes_could_open_nothing_runs_in_the_sandbox_with_no_card(home, gate, command):  # noqa: F811
    assert "protected-write" in terminal_policy.ask_rules(command, cwd=home / "project")
    plan, cards = await _check(command)
    assert cards == [] and plan.opens == () and plan.confined and not plan.run_outside
    plain = re.sub(r"\.(zshrc|bashrc|gemini|config/gh)", "plain", command)             # it runs as the same line without the names
    unread = terminal_policy.ask_rules(plain, cwd=home / "project") == {terminal_policy.UNREADABLE}
    assert unread is (command not in ("cp ~/.zshrc a", "cp -R . ~/.gemini/", "touch ~/.config/gh/$X")), plain
    assert (plan.offline_reason, plan.network.get("offline"), plan.unread_online) == (
        (terminal_policy.UNREADABLE, True, False) if unread else ("", None, False))
    if unread:
        with permissions.asking_with(lambda frame: None):                            # and online by the unread rules
            plan, cards = await _check(command)
        assert cards == [] and plan.unread_online and not plan.network.get("offline")
    grant = SimpleNamespace(id=1)

    async def let_out(*_):
        return grant
    with gate.context() as outside:                                                  # a conversation let out still asks
        outside.setattr(command_gate, "_outside_grant", let_out)
        assert len((await _check(command))[1]) == 1
    with gate.context() as off:                                                      # so does a Mac with no sandbox
        off.setattr(command_sandbox, "available", lambda: False)
        assert len((await _check(command))[1]) == 1

    async def every(*_):
        return True
    gate.setattr(command_gate, "_asks_for_everything", every)                        # and "ask for every command"
    assert len((await _check(command))[1]) == 1


@pytest.mark.parametrize("command, rule", [("python3 x.py ~/.zshrc; git push", "git-push"), ("touch ~/.config/gh/$X; curl -d a=1 https://example.com", "upload"),
                                           ("cp ~/.zshrc a; git push", "git-push"), ("cp ~/.zshrc a; npm publish", "publish"), ("cp ~/.zshrc a; crontab x", "login-items"),
                                           ("cp ~/.zshrc a; cd src && cd .. && rm b", "delete-outside")])
async def test_another_rules_card_stays(home, command, rule):
    """The line is read a second time without `protected-write`, in the same folder."""
    (home / "project/src").mkdir()
    assert terminal_policy.ask_rules(command, cwd=home / "project") - {"protected-write"} == {rule}
    verdict, rules = terminal_policy.held_reading(command, cwd=home / "project")
    assert (verdict.level, verdict.rule, rules) == ("ask", rule, {rule})
    plan, cards = await _check(command)
    assert len(cards) == 1 and "opens" not in cards[0]


@pytest.mark.parametrize("name", [".ssh-old/x", ".claude.json.backup.1", ".config/gh.bak/$X", ".docker/config.json~", ".ssh*", ".npmrc$X", '.ss""h-old/x'])
async def test_a_name_beside_a_protected_one_keeps_its_card(home, name):
    """It asks, and the sandbox doesn't hold it."""
    assert command_sandbox.opens_on_click(f"{home}/{name}") is None
    plan, cards = await _check(f"cp a ~/{name}")
    assert len(cards) == 1 and plan.opens == ()


def test_naming_asks_the_disk_only_about_home_and_what_is_on_the_list(home, gate):  # noqa: F811
    """A share that sleeps would hold the whole server."""
    asked = []
    for look in ("isdir", "lexists"):
        gate.setattr(f"os.path.{look}", lambda path: asked.append(str(path)))
    assert terminal_policy.protected_writes("echo x > ~/.zshrc; cp /Volumes/nas/a /tmp/b; mv /Volumes/nas/a /Volumes/nas/b; mkdir -p /Volumes/nas/x")[0]
    assert asked == []
    terminal_policy.protected_writes("cp a ~/.zshrc")
    assert asked


def test_many_folders_on_one_line_take_no_time(home):
    began = time.perf_counter()
    terminal_policy.protected_writes("; ".join(f"mkdir {'a/' * 40}{n}" for n in range(85)), home / "project")
    assert time.perf_counter() - began < 1.5


@pytest.mark.parametrize("work, command, refused", [
    (".codex/worktrees/ab", "cd ~/.codex/worktrees/ab && mv a README.md", False), (".codex/worktrees/ab", "sed -i '' s/a/b/ ~/.codex/worktrees/ab/a", False),
    (".codex/worktrees/ab", "ln -s a ~/.codex/worktrees/ab/l", False), (".codex", "mv a ~/.codex/AGENTS.md", False),
    (".codex", "mv a ~/.codex/auth.json", True), (".codex/worktrees/ab", "mv a ~/.codex/AGENTS.md", True),
    (".codex/worktrees/ab", "mv a ~/.codex/worktrees/abc/a", True), ("", "mv a ~/.codex/AGENTS.md", True)])
async def test_a_work_folder_in_an_ai_tools_folder_is_written_by_any_name(home, gate, work, command, refused):  # noqa: F811
    for name in (".codex/AGENTS.md", ".codex/auth.json", ".codex/worktrees/abc/a", ".codex/worktrees/ab/a"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("")

    async def folder(*_):
        return home / work
    gate.setattr(command_gate, "run_folder", folder)
    result, cards = await _check(command)
    assert cards == [] and isinstance(result, dict) is refused, result


@pytest.mark.parametrize("command, opens", [
    ("cd ~/.ssh && chmod 600 config", [".ssh/config"]), ("cd ~/.ssh && chmod 600 known_hosts", [".ssh/known_hosts"]),
    ("cd ~/.ssh && chmod 600 id_ed25519", None), ("cd ~/.ssh && chmod u+x config", [".ssh/config"]),
    ("cd ~/.aws && chmod 600 credentials", [".aws/credentials"]), ("cd ~/.aws && chmod u+x credentials", [".aws/credentials"]),
    ("cd ~/.aws && chmod go-rwx credentials", [".aws/credentials"]), ("cd ~/.aws && chown me:staff credentials", [".aws/credentials"]),
    ("cd ~/.aws && chflags hidden credentials", [".aws/credentials"]),
    ("cd ~/.aws && xattr -w user.a 1 credentials", [".aws/credentials"]), ("chmod 600 ~/.config/gh/600", [".config/gh/600"]),
    ("cd ~/.config/gh && chmod 644 ./600", [".config/gh/600"]), ("chmod 600 ~/.npmrc", [".npmrc"]),
    ("chmod 600 $HOME/.npmrc", [".npmrc"]), ("chmod 600 {home}/.npmrc", [".npmrc"])])
async def test_a_mode_or_an_owner_is_no_file(home, command, opens):
    """A path from home counts whether something is there or not; None: refused at once."""
    for name in (".ssh/config", ".ssh/known_hosts", ".ssh/id_ed25519", ".aws/credentials", ".config/gh/600"):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("")
    result, cards = await _check(command.replace("{home}", str(home)))
    if opens is None:
        assert cards == [] and f"{home}/.ssh/id_ed25519 stays closed" in result["error"]
    else:
        assert [list(card["opens"]) for card in cards] == [[f"{home}/{name}" for name in opens]] and list(result.opens) == [*cards[0]["opens"]]


async def test_an_edits_script_and_options_are_no_files(home):
    (home / ".codex").mkdir()
    (home / ".codex/AGENTS.md").write_text("")
    result, cards = await _check("cd ~/.codex && sed -i '' s/a/b/ AGENTS.md")
    assert cards == [] and result["error"].startswith(f"{home}/.codex/AGENTS.md can't be edited in place")
    (home / "project/notes.txt").write_text("")
    for files in ("~/.codex/AGENTS.md notes.txt", "notes.txt ~/.codex/AGENTS.md"):
        result, cards = await _check(f"sed -i '' s/a/b/ {files}")
        assert cards == [] and result["error"].startswith(f"{home}/.codex/AGENTS.md can't be edited in place"), files
    for command in ("sed -i '' /etc/d notes.txt", f"cd ~/.codex && sed -i '' s/a/b/ {home}/project/notes.txt"):
        plan, cards = await _check(command)
        assert cards == [] and plan.opens == () and plan.confined, command


async def test_reading_attributes_is_no_write(home):
    plan, cards = await _check("xattr -l ~/Library/LaunchAgents/x.plist")
    assert cards == [] and plan.opens == ()
    for command in ("xattr -d com.apple.quarantine ~/.zshrc", "xattr -cr ~/.zshrc"):
        assert terminal_policy.protected_writes(command)[0] == [f"{home}/.zshrc"], command


def test_a_target_with_a_slash_is_a_folder(home):
    assert terminal_policy.protected_writes("cp a ~/.config/gh/") == ([f"{home}/.config/gh/a"], [])


def test_the_note_names_what_was_opened_by_either_name_of_home_and_when_nothing_else_is_told(home, gate):  # noqa: F811
    (home.parent / "link").symlink_to(home)
    gate.setenv("HOME", str(home.parent / "link"))
    for line in (f"cp: {home.parent}/link/.zshrc: Operation not permitted", "~/.zshrc: Operation not permitted", "x: Operation not permitted"):
        said = command_sandbox._what_was_refused(line, None, (f"{home}/.zshrc",))
        assert f"The user opened {home}/.zshrc" in said and "is held" not in said, line


def test_a_home_that_is_a_link_is_named_by_its_real_path(home, gate):  # noqa: F811
    (home.parent / "link").symlink_to(home)
    gate.setenv("HOME", str(home.parent / "link"))
    for name in ("~", home.parent / "link", home):
        assert terminal_policy.protected_writes(f"echo x > {name}/.zshrc") == ([f"{home}/.zshrc"], [])


@pytest.mark.parametrize("outside, opened", [(False, [".zshrc"]), (True, [])])
async def test_the_command_runs_with_what_its_card_opened(home, gate, outside, opened):  # noqa: F811
    from server.orchestrator import tool_loop
    seen = []

    async def execute(args):
        seen.append(terminal_exec.OPENS.get())
        return {"ok": True}

    async def yes(*_, **kw):
        permissions.LAST_DECISION.set(SimpleNamespace(allowed=True, by="user"))
        return True

    async def tools():
        return [{"key": "run_command", "description": "run"}]
    gate.setitem(tool_loop.EXECUTORS, "run_command", SimpleNamespace(key="run_command", execute=execute))
    args = {"command": "echo x > ~/.zshrc", **({"outside_sandbox": True, "why": "it reads the keychain"} if outside else {})}
    result = await tool_loop._run_tool("run_command", args, "{}", replace(_turn([]), confirm_command=yes, resolve_tools=tools))
    assert seen == [tuple(f"{home}/{name}" for name in opened)] and terminal_exec.OPENS.get() == (), result


async def test_only_the_users_own_click_opens(home):
    plan, cards = await _check("echo x > ~/.zshrc", by="mode")
    assert cards[0]["opens"] and plan.opens == () and not plan.run_outside


async def test_outside_the_sandbox_nothing_changes(home, gate):  # noqa: F811
    plan, cards = await _check("cp k ~/.ssh/authorized_keys", outside_sandbox=True, why="to sign in")
    assert plan.run_outside and plan.opens == () and "opens" not in cards[0]
    plan, cards = await _check("defaults write com.example a 1; echo x > ~/.ssh/authorized_keys")
    assert plan.run_outside and [card["sandbox"] for card in cards] == ["outside"]             # another rule sends it there
    gate.setattr(command_sandbox, "available", lambda: False)
    for command in ("sed -i '' s/a/b/ ~/.zshrc", "echo x > ~/.ssh/authorized_keys", "echo x > ~/.zshrc"):
        plan, cards = await _check(command)
        assert plan.opens == () and len(cards) == 1 and "opens" not in cards[0], command


@pytest.mark.parametrize("name", [".zshrc", ".npmrc", ".claude/settings.json", ".codex/config.toml", "Library/Application Support/Claude/a.json"])
async def test_the_card_shows_each_whole_path_and_the_phone_leaves_it_to_the_mac(home, gate, name):  # noqa: F811
    from server.services import approvals
    asked = []

    async def decide(request, _):
        asked.append(request)
        return SimpleNamespace(allowed=True, by="user")
    gate.setattr(permissions, "decide", decide)
    place, command = f"{home}/{name}", "echo x > ~/" + name.replace(" ", "\\ ")
    assert terminal_policy.protected_writes(command) == ([place], [])
    await command_confirm.Confirmations("conv").command(command, [], opens=(place,))
    assert asked[0].frame["summary"]["touches"][0] == f"The click opens for this command only, for writing: {place}"
    assert asked[0].once_only and asked[0].never_joined and not asked[0].conversation_ok
    assert not approvals.phone_can_approve(asked[0].frame)
    line = command_confirm.consequence_line("x", {"protected-write"}, opens=("/Users/a/.zshrc", "/Users/a/.curlrc"))
    assert line == "The click opens for this command only, for writing: /Users/a/.zshrc, /Users/a/.curlrc"
    assert all("{{places}}" in card_purpose.TEXT[lang]["fact"]["opensOnce"] for lang in ("en", "zh", "ja", "es", "de", "fr"))
    assert approvals._window_lines({"rules": ["protected-write"]}, "echo x > ~/.zshrc")


@pytest.mark.parametrize("command, phone", [("touch ~/.config/gh/$X; echo x > .zshrc", False), ("cd ~ && echo x > .zshrc", False),
                                            ("cat .zshrc", True)])
async def test_the_phone_reads_the_card_in_the_folder_it_runs_in(home, command, phone):
    from server.services import approvals
    rules = sorted(terminal_policy.ask_rules(command, cwd=home)) or ["unreadable"]
    token = approvals.CARD_FOLDER.set(home)
    try:
        pending = approvals.open_card("conv-places", {"type": "propose_run_command", "call_id": "k-places", "command": command,
                                                      "argv": [], "pretty": command, "rules": rules}, broadcast=False)
    finally:
        approvals.CARD_FOLDER.reset(token)
    try:
        assert pending.frame["phone_can_approve"] is phone
    finally:
        approvals.close_card(pending)


# ── refused at once ─────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", ["cp k ~/.ssh/authorized_keys", "echo x > ~/.ssh/id_ed25519", "cp a ~/Library/LaunchAgents/a.plist",
                                     "echo x > ~/Library/Cookies/x", "echo x > ~/.zshrc; echo x > ~/.ssh/authorized_keys", "sed -i '' s/a/b/ ~/.ssh/authorized_keys"])
async def test_a_place_that_never_opens_is_refused_with_no_card(home, command):
    (home / ".ssh").mkdir()
    (home / ".ssh/authorized_keys").write_text("")
    result, cards = await _check(command)
    assert cards == [] and result["ok"] is result["executed"] is False
    assert "stays closed" in result["error"] and "outside_sandbox: true" in result["note"]


@pytest.mark.parametrize("command", ["echo x > /etc/hosts", "git config --system user.name me"])
async def test_a_place_of_the_system_is_left_to_the_user(home, command):
    result, cards = await _check(command)
    assert cards == [] and "Only an administrator" in result["note"] and "outside_sandbox" not in result["note"]


@pytest.mark.parametrize("command", ["sed -i '' s/a/b/ ~/.zshrc", "sed -i.bak -e s/a/b/ ~/.zshrc", "sed -Ei '' s/a/b/ ~/.zshrc",
                                     "perl -pi -e s/a/b/ ~/.zshrc", "perl -i.bak -pe s/a/b/ ~/.zshrc", "perl -0pi -e s/a/b/ ~/.zshrc", "perl -Mutf8 -lpi -e s/a/b/ ~/.zshrc", "perl -e s/a/b/ -pi ~/.zshrc",
                                     "sed --in-place=.bak s/a/b/ ~/.zshrc", "sed s/a/b/ -I '' ~/.zshrc", "ruby -i -pe x ~/.zshrc"])
async def test_an_edit_in_place_is_refused_with_what_works(home, gate, command):  # noqa: F811
    (home / ".zshrc").write_text("")
    result, cards = await _check(command)
    assert cards == [] and f"{home}/.zshrc can't be edited in place" in result["error"]
    assert result["note"].startswith("Write the whole file") and "edit_file" not in result["note"]      # not in the work folder

    async def folder(*_):
        return home
    gate.setattr(command_gate, "run_folder", folder)
    result, cards = await _check(command)
    assert cards == [] and result["note"].startswith("Change it with edit_file")


@pytest.mark.parametrize("command, name", [("mv ~/.netrc a", ".netrc"), ("echo x > ~/.zshrc; mv a ~/.netrc", ".netrc"), ("install a ~/.netrc", ".netrc"),
                                           ("ln -sf a ~/.netrc", ".netrc"), ("ln -s a ~/.pypirc", ".pypirc"), ("mv ~/.config/gh aside", ".config/gh"),
                                           ("mv ~/.AWS aside", ".AWS"), ("ln -s a ~/.zshrc", ".zshrc"), ("ln a ~/.claude/CLAUDE.md", ".claude/CLAUDE.md"),
                                           ("rsync a ~/.zshrc", ".zshrc"), ("mv ~/.zshrc a", ".zshrc"), ("install a ~/.zshrc", ".zshrc")])
async def test_a_place_is_never_moved_replaced_or_linked(home, command, name):
    for there in (".netrc", ".zshrc"):
        (home / there).write_text("")
    (home / ".config/gh").mkdir(parents=True)
    for there in (".aws", ".AWS"):                              # one folder on a Mac's disk
        (home / there).mkdir(exist_ok=True)
    result, cards = await _check(command)
    assert cards == [] and f"{home}/{name} can't be edited in place, moved or replaced" in result["error"]
    assert "outside_sandbox: true" in result["note"] and result["note"].startswith("For this" if name in (".config/gh", ".AWS") else "Write the whole")


@pytest.mark.parametrize("command, names", [("mv a ~/.netrc", [".netrc"]), ("cp a ~/.pypirc", [".pypirc"]), ("mv a ~/.zshenv", [".zshenv"]),
                                            ("echo x > ~/.pypirc; mv a b", [".pypirc"]), ("install a ~/.zshenv", [".zshenv"]),
                                            ("mkdir -p ~/.aws && cp credentials ~/.aws/", [".aws", ".aws/credentials"]),
                                            ("mkdir -p ~/.codex/prompts && echo x > ~/.codex/prompts/a.md", [".codex/prompts/a.md", ".codex", ".codex/prompts"]),
                                            ("mkdir -p ~/.claude/commands && cp c.md ~/.claude/commands", [".claude", ".claude/commands", ".claude/commands/c.md"]),
                                            ("mkdir -p ~/.config/gh && cp a ~/.config/gh/a", [".config/gh/a"])])
async def test_what_the_opening_covers_keeps_its_card(home, command, names):
    """A place that isn't there yet, a copy into one, and a folder the line makes."""
    for name in (".pypirc", ".zshrc"):
        (home / name).write_text("")
    (home / ".config/gh").mkdir(parents=True)
    plan, cards = await _check(command)
    assert len(cards) == 1 and list(plan.opens) == [f"{home}/{name}" for name in names]


@pytest.mark.parametrize("work", ["project", ""])
async def test_git_replaces_its_own_settings_file_too(home, gate, work):  # noqa: F811
    async def folder(*_):
        return home / work
    gate.setattr(command_gate, "run_folder", folder)
    result, cards = await _check("git config --global user.name me")
    assert cards == [] and f"{home}/.gitconfig can't be edited in place" in result["error"]
    assert "outside_sandbox: true and a short why" in result["note"] and "file" not in result["note"]
    plan, cards = await _check("git config --global user.name me", outside_sandbox=True, why="to set your name in git")
    assert [card["sandbox"] for card in cards] == ["outside"] and plan.run_outside           # one card, and it runs there


@pytest.mark.parametrize("command", ["sed -i '' s/a/b/ ~/.zshrc", "echo x > ~/.ssh/authorized_keys", "echo x > ~/.zshrc"])
async def test_a_sub_sessions_command_gets_no_card_and_opens_nothing(home, gate, command):  # noqa: F811
    """It writes in its own folder only and can't leave the sandbox: a yes could open nothing."""
    from server.services import settings_service
    gate.setattr(settings_service, "run_sub_folder", lambda: (home / "project", None))
    plan, cards = await _check(command)
    assert plan.opens == () and cards == [] and plan.confined and not plan.run_outside


@pytest.mark.parametrize("command", ["sed -n '/-i/p' ~/.zshrc > a", "perl -e 'print 1' ~/.zshrc", "perl -ne 'print if /-i/' ~/.zshrc",
                                     "sed -e i ~/.zshrc", "sed -ne /i/p ~/.zshrc", "perl -Mutf8=i -ne 1 ~/.zshrc", "perl -ne 1 -- -i ~/.zshrc", "perl x.pl -i ~/.zshrc"])
async def test_an_editor_that_only_reads_runs_with_no_card(home, command):
    (home / ".zshrc").write_text("")
    plan, cards = await _check(command)
    assert isinstance(plan, command_gate.CommandPlan) and cards == [] and plan.opens == ()


def test_home_of_the_tests_isnt_the_users(home):
    assert Path.home() == home
