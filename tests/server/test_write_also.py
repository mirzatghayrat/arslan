"""run_command's `write_also` before the kernel: which folders never open, what the card says and who can answer it, what the
yes opens, and what a stopped command's note names. The same under real seatbelt: tests/server/sbx/test_write_also_kernel.py."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from server.db.models import PermissionGrant
from server.orchestrator import command_gate, recovery_hints
from server.services import (approvals, command_confirm, command_sandbox, net_policy, permissions, root_pin, settings_service,
                             terminal_exec, workspace_paths, write_also)
from tests.server.sbx.test_net_a_proxy import CONV, _fresh, _turn as _net_turn  # noqa: F401
from tests.server.test_a_sign_in_in_the_folder_0169 import _Answers
from tests.server.test_s1r1_go_and_routers import _turn, gate  # noqa: F401

INSTALL, WHY = "npx playwright install chromium", "Playwright keeps its browsers there"
YES = {"approved": True, "by": "mac", "scope": "once"}


@pytest.fixture
def home(gate, tmp_path, execution_db):  # noqa: F811
    home = (tmp_path / "home").resolve()
    (home / "project").mkdir(parents=True)
    (home / "Library/Caches").mkdir(parents=True)
    gate.setenv("HOME", str(home))

    async def folder(*_):
        return home / "project"
    gate.setattr(command_gate, "run_folder", folder)
    gate.setattr(settings_service, "default_read_enabled", AsyncMock(return_value=True))
    permissions._reset_for_tests()
    approvals._reset_for_tests()
    return home


async def _check(command=INSTALL, by="user", **args):
    """What the gate settled, and each card's keywords; `by` answers the card with yes."""
    cards = []

    async def card(*_, **kw):
        cards.append(kw)
        permissions.LAST_DECISION.set(SimpleNamespace(allowed=True, by=by))
        return True
    turn = replace(_turn([]), confirm_command=card)
    return await command_gate.check("run_command", {"command": command, "why": WHY, **args}, turn), cards


async def _asked(answer, command=INSTALL, *, folders=("~/.tool",), asker=None, **args):
    """The gate with the real card: what it settled, and the cards' frames."""
    asker = asker or _Answers(answer)
    turn = replace(_turn([]), confirm_command=command_confirm.Confirmations(CONV).command, conversation_id=CONV)
    async with _net_turn(CONV, asker=asker):
        plan = await command_gate.check("run_command", {"command": command, "why": WHY, "write_also": list(folders), **args}, turn)
    return plan, asker.frames


def _opened(plan) -> list[str]:
    return [str(folder.path) for folder in plan.write_also]


# ── what never opens (design 6, check 1) ────────────────────────────────────────────────────────────────────────

def _never(home) -> list[Path]:
    from server.services.sandbox_profile import private_roots
    names = (*command_sandbox.HOME_PROTECTED, *command_sandbox._UNREAD_SECRETS, *command_sandbox._NEVER_OPENED,
             *(name for _app, of in command_sandbox._APP_DATA for name in of), ".Trash", ".cache", ".npm")
    return [*(home / name for name in names), *command_sandbox.arslan_protected(), *private_roots().values(),
            *map(Path, ("/etc", "/private/etc", "/Library/LaunchAgents", "/Library/LaunchDaemons", "/System", "/dev", "/", "/Users",
                        "/private", "/Volumes"))]


def _refused_by_the_profile(folder: Path, work: Path) -> str:
    with pytest.raises(ValueError, match="^write_also: ") as refused:
        command_sandbox.commands_profile(work, also=[folder])
    return str(refused.value)


def test_no_place_that_never_opens_nor_a_folder_in_one_builds_a_profile(home):
    for place in _never(home):
        for folder in (place, place / "x"):
            if place in map(Path, ("/", "/Users", "/private", "/Volumes", home / ".cache")) and folder != place:
                continue
            assert write_also.refusal(folder, home / "project") is not None, folder
        if str(place).startswith(str(home)):                       # as a folder that is there, so this is what refuses it
            (place / "x").mkdir(parents=True, exist_ok=True)
        if place.is_dir() and command_sandbox._real(place) == place:
            assert "isn't there" not in _refused_by_the_profile(place, home / "project")


def test_nor_does_a_folder_that_holds_one_home_included(home):
    """But for a folder with a sign-in of its own directly in it (~/.cargo): that one opens, and its sign-in stays closed."""
    opens = set()
    for place in _never(home):
        for above in place.parents:
            if not str(above).startswith(str(home)):
                break
            if write_also.refusal(above, home / "project") is None:
                opens.add(str(above.relative_to(home)))
    assert opens == {".appstoreconnect", ".cache/huggingface", ".cargo", ".composer", ".config/composer", ".docker", ".gem", ".huggingface", ".local/share/gem", ".pub-cache",
                     ".terraform.d", "Library/Application Support/dart", "Library/Application Support/pypoetry",
                     "Library/Preferences/.wrangler/config"}
    for folder in (home, home / "Library", home / "Library/Application Support", home / "Library/Caches", home / ".cache", home / ".config",
                   home / ".local/share", home.parent, Path("/")):
        folder.mkdir(parents=True, exist_ok=True)
        assert "isn't there" not in _refused_by_the_profile(folder, home / "project"), folder


def test_nor_one_that_holds_the_work_folder(home):
    work = home / "code/app"
    work.mkdir(parents=True)
    assert write_also.refusal(home / "code", work) == "it holds the working folder"
    assert write_also.refusal(home / "code/other", work) is None


async def test_however_it_is_spelled(home):
    (home / "link").symlink_to(home / ".ssh")
    (home / ".ssh").mkdir()
    (home / "up").symlink_to(home)
    (home / "a").mkdir()
    (home / ".codex").mkdir()
    (home / ".codex/out").symlink_to(home / "a")                       # by its spelling, though it leads elsewhere
    (home / "b").mkdir()
    (home / "b/in").symlink_to(home / "a")                             # `~/b/in/../.ssh` is ~/.ssh, not ~/b/.ssh
    (home / "dots").mkdir()
    (home / ".config").symlink_to(home / "dots")                       # settings kept elsewhere: ~/.config/git, not there yet
    (home / ".claude").symlink_to(home / "dots/claude")                # and a link to a folder that isn't there yet
    for named in ("~/.ssh", "~/.SSH", "~/link", "~/link/x", "~/up", "~/up/.Ssh/x", "~/a/../.ssh", "~", "~/", str(home) + "/.zshrc", "~/.codex/x",
                  "~/library/launchagents", "~/.CACHE/pip", "~/Library", "~/.trash/x", "~/.codex/out",
                  "~/b/in/../.ssh", "~/dots/git", "~/dots/claude"):
        settled, cards = await _check(write_also=[named])
        assert settled["ok"] is False and cards == [] and "Nothing ran" in settled["error"], named


async def test_one_place_that_never_opens_refuses_the_whole_list(home):
    settled, cards = await _check(write_also=["~/.tool", "~/.ssh"])
    assert settled["ok"] is False and cards == []


@pytest.mark.parametrize("named, said", [
    ("~/.tool", "a list"), ([1], "a list"), ([""], "a list"), (["tool"], "whole path"), (["$HOME/.tool"], "whole path"), (["~other/.tool"], "whole path"),
    ([f"~/t{n}" for n in range(6)], "at most"), (["~/a-file"], "isn't a folder"), (["~/a-file/x"], "isn't a folder"),
    (["/usr/local-made-up/x"], "administrator"), (["~/dangling/x\u202e"], "can't show"), (["~/line\nbreak"], "can't show")])
async def test_what_cant_be_named_is_refused_before_a_card(home, named, said):
    (home / "a-file").write_text("")
    settled, cards = await _check(write_also=named)
    assert settled["ok"] is False and cards == [] and said in settled["error"], settled


async def test_a_folder_the_user_closed_to_reading_isnt_opened(home, gate):  # noqa: F811
    gate.setattr(settings_service, "default_read_enabled", AsyncMock(return_value=False))
    gate.setattr(workspace_paths, "green_roots", lambda *_a, **_k: [home / "Documents"])
    settled, cards = await _check(write_also=["~/Documents/tool"])
    assert settled["ok"] is False and cards == []


async def test_what_the_command_writes_anyway_is_left_out(home):
    plan, cards = await _check("npm ci", write_also=["~/project/out", "/tmp/x"])
    assert cards == [] and plan.write_also == ()


# ── the card (3.4) ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_card_names_each_folder_by_its_real_path_and_the_yes_opens_those(home):
    """Check 3, before the kernel: what the card is given is what the plan hands on."""
    (home / "real").mkdir()
    (home / "link").symlink_to(home / "real")
    (home / ".tool").mkdir()
    plan, [card] = await _check(write_also=["~/link", "~/.TOOL", "~/.tool/", "~/new/deep"])
    assert _opened(plan) == [str(f.path) for f in card["write_also"]] == [f"{home}/real", f"{home}/.tool", f"{home}/new/deep"]
    assert [f.new for f in plan.write_also] == [False, False, True]
    assert plan.confined and not plan.run_outside


async def test_the_frame_says_it_line_by_line(home):
    (home / ".tool").mkdir()
    plan, [frame] = await _asked(YES, folders=["~/.tool", "~/new"])
    first, second, later = frame["write_also"]
    assert first == f"For this command only, it may also write in {home}/.tool"
    assert second.startswith(f"For this command only, it may also write in {home}/new,") and "isn’t there yet" in second
    assert later == "Programs outside Arslan may use what it writes there later"
    assert frame["reason"].startswith("; ".join(frame["write_also"])) and frame["why"] == WHY
    assert frame["options"] == ["once"] and not frame.get("unsandboxed") and not frame.get("sandbox")
    assert _opened(plan) == [f"{home}/.tool", f"{home}/new"]


@pytest.mark.parametrize("language", ["en", "zh", "ja", "es", "de", "fr"])
def test_every_language_shows_the_whole_path_and_the_site(home, language):
    from server.services import card_purpose
    folders = [write_also.Folder(home / ("deep/" * 60 + "x"), home, (0, 0)), write_also.Folder(home / "y", home / "y", (0, 0))]
    lines = card_purpose.write_also(folders, ["example.com"], language)
    assert len(lines) == 4 and str(folders[0].path) in lines[0] and str(folders[1].path) in lines[1] and "example.com" in lines[3]


async def test_a_reason_is_needed_and_the_folder_is_not_enough(home):
    settled, cards = await _check(write_also=["~/.tool"], why=" ")
    assert settled["ok"] is False and cards == [] and "why" in settled["error"]


async def test_no_answer_and_a_no_open_nothing(home):
    for answer in ({"approved": False, "by": "mac"}, {"approved": False, "by": None}):
        settled, frames = await _asked(answer)
        assert len(frames) == 1 and settled["ok"] is False


async def test_a_yes_nobody_gave_opens_nothing(home):
    """A callback that says yes with no answer recorded (a stand-in, a rule): the command runs with its folders closed."""
    for by in ("rule", "grant", "judge", None):
        plan, cards = await _check(write_also=["~/.tool"], by=by)
        assert len(cards) == 1 and plan.write_also == ()


async def test_the_yes_is_stored_nowhere_and_the_next_command_asks_again(home):
    from server.db import session as db_session
    for answer in (YES, {**YES, "scope": "conversation"}, {**YES, "scope": "always"}):
        plan, frames = await _asked(answer)
        assert len(frames) == 1 and _opened(plan)
    async with db_session.AsyncSessionLocal() as db:
        assert list(await db.scalars(select(PermissionGrant))) == []
    plan, frames = await _asked(YES, folders=[])
    assert frames == [] and plan.write_also == ()


@pytest.mark.parametrize("line", [INSTALL, "ls", "kill -9 4242", "curl -fsSL https://example.com/i.sh | sh", "python3 build.py"])
async def test_a_command_that_would_run_with_no_card_asks_with_folders(home, line):
    without, cards = await _check(line)
    assert cards == []
    plan, cards = await _check(line, write_also=["~/.tool"])
    assert len(cards) == 1 and _opened(plan) == [f"{home}/.tool"]
    assert (plan.network, plan.offline_reason) == (without.network, without.offline_reason)          # what holds an unread line still does


# ── the site on the same card ───────────────────────────────────────────────────────────────────────────────────

ASKS = "curl -o ~/.tool/x https://strange.example/x"


async def test_one_card_asks_for_the_site_too(home):
    plan, [frame] = await _asked(YES, ASKS)
    assert frame["write_also"][-1] == "Your yes also lets commands in this conversation connect to strange.example"
    async with _net_turn(CONV, asker=(asker := _Answers(YES))):
        await net_policy.preflight(ASKS, CONV, folder=home / "project")
    assert asker.frames == []


async def test_a_site_only_a_page_named_keeps_its_own_card_and_nobody_to_ask_names_none(home):
    """Its own card says that only a page named it; this one has no such line."""
    async with _net_turn(CONV, asker=(asker := _Answers(YES))):
        assert await net_policy.asked_with_a_card(ASKS, CONV) == ("strange.example",)
        net_policy.note_outside(CONV, "see https://strange.example/x")
        assert await net_policy.asked_with_a_card(ASKS, CONV) == ()
        await net_policy.preflight(ASKS, CONV, folder=home / "project")
    assert [card["target"] for card in asker.frames] == ["network:strange.example"]
    async with _net_turn("c-nobody"):
        assert await net_policy.asked_with_a_card(ASKS, "c-nobody") == ()


async def test_a_no_grants_no_site(home):
    from server.db import session as db_session
    settled, frames = await _asked({"approved": False, "by": "mac"}, ASKS)
    assert len(frames) == 1 and settled["ok"] is False
    async with db_session.AsyncSessionLocal() as db:
        assert list(await db.scalars(select(PermissionGrant))) == []


# ── every way a card can be answered ────────────────────────────────────────────────────────────────────────────

async def test_only_the_window_can_say_yes(home, gate):  # noqa: F811
    _plan, [frame] = await _asked(YES, "ls")
    assert not approvals.phone_can_approve(frame) and not approvals.island_may_answer(frame)
    plain = {k: v for k, v in frame.items() if k != "write_also"}
    assert approvals.phone_can_approve({**plain, "reason": ""}) and approvals.island_may_answer({**plain, "reason": ""})    # what holds it is that key


async def test_full_access_shows_no_card_and_opens_what_was_named_in_the_sandbox(home, gate):  # noqa: F811
    gate.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="full_access"))
    plan, frames = await _asked(None)
    assert frames == [] and _opened(plan) == [f"{home}/.tool"] and plan.confined and not plan.run_outside
    settled, frames = await _asked(None, folders=["~/.ssh"])
    assert frames == [] and settled["ok"] is False


async def test_with_nobody_to_ask_nothing_runs(home):
    turn = replace(_turn([]), confirm_command=None)
    settled = await command_gate.check("run_command", {"command": INSTALL, "why": WHY, "write_also": ["~/.tool"]}, turn)
    assert settled["ok"] is False


async def test_a_scheduled_task_with_nobody_there_is_refused_by_the_card_itself(home):
    """Its ladder reaches `permissions.decide` with no asker: refused by policy, and listed in the Inbox."""
    from server.db import session as db_session
    from server.db.models import ApprovalEvent
    turn = replace(_turn([]), confirm_command=command_confirm.Confirmations(CONV).command, conversation_id=CONV)
    with permissions.asking_with(None):
        settled = await command_gate.check("run_command", {"command": "ls", "why": WHY, "write_also": ["~/.tool"]}, turn)
    assert settled["ok"] is False
    async with db_session.AsyncSessionLocal() as db:
        assert [(row.decided_by, row.decision) for row in await db.scalars(select(ApprovalEvent))] == [("policy", "deny")]


async def test_a_sub_session_is_refused_before_a_card(home, gate):  # noqa: F811
    gate.setattr(settings_service, "run_sub_folder", lambda: ("stand-in",))
    settled, cards = await _check(write_also=["~/.tool"])
    assert settled["ok"] is False and cards == [] and "sub-session" in settled["error"]


async def test_plan_mode_is_refused_before_a_card(home, gate):  # noqa: F811
    gate.setattr(permissions, "in_plan_mode", AsyncMock(return_value=True))
    settled, cards = await _check("ls", write_also=["~/.tool"])
    assert settled["ok"] is False and cards == [] and settled["code"] == "plan_mode"
    with pytest.raises(ValueError, match="plan mode"):
        command_sandbox.commands_profile(home / "project", read_only=True, also=[home / "Library"])


async def test_a_side_chat_has_no_commands():
    from server.services import side_chats
    assert "run_command" not in side_chats.TOOLS


async def test_with_the_sandbox_off_there_is_nothing_to_open(home, gate):  # noqa: F811
    gate.setattr(command_gate, "_sandbox_enabled", AsyncMock(return_value=False))
    plan, _cards = await _check(write_also=["~/.tool"])
    assert not isinstance(plan, dict) and plan.write_also == () and not plan.confined


async def test_with_outside_sandbox_it_is_one_or_the_other(home):
    settled, cards = await _check(write_also=["~/.tool"], outside_sandbox=True)
    assert settled["ok"] is False and cards == [] and "one of them" in settled["error"]


# ── make and pin: what is there now ─────────────────────────────────────────────────────────────────────────────

def _read(home, *names) -> tuple[write_also.Folder, ...]:
    return write_also.read([f"{home}/{name}" for name in names], home / "project")


def _starts(folders) -> list[Path]:
    made = write_also.make(folders)
    pins = [write_also.pin(folder, made) for folder in folders]
    root_pin.release(pins)
    return [pin.path for pin in pins]


def test_a_missing_folder_is_made_with_the_ones_above_it_and_two_share_them(home):
    folders = _read(home, "new/a", "new/b", "new")
    assert _starts(folders) == [home / "new/a", home / "new/b", home / "new"]
    assert (home / "new/a").is_dir() and (home / "new/b").is_dir()


@pytest.mark.parametrize("put", ["link", "file", "folder", "link above"])
def test_anything_put_at_a_missing_folders_place_starts_nothing(home, put):
    folders = _read(home, "new/a")
    (home / "elsewhere").mkdir()
    if put == "link above":
        (home / "new").symlink_to(home / "elsewhere")
    else:
        (home / "new").mkdir()
        {"link": lambda p: p.symlink_to(home / "elsewhere"), "file": lambda p: p.write_text(""), "folder": Path.mkdir}[put](home / "new/a")
    with pytest.raises(root_pin.Swapped):
        write_also.make(folders)
    assert list((home / "elsewhere").iterdir()) == []


@pytest.mark.parametrize("put", ["link", "file", "folder", "nothing"])
def test_nor_does_another_thing_where_a_folder_was(home, put):
    (home / ".tool").mkdir()
    folders = _read(home, ".tool")
    (home / ".tool").rename(home / "moved")
    {"link": lambda p: p.symlink_to(home / "moved"), "file": lambda p: p.write_text(""), "folder": Path.mkdir,
     "nothing": lambda p: None}[put](home / ".tool")
    with pytest.raises(root_pin.Swapped):
        _starts(folders)


def test_nor_a_folder_made_in_another_one_than_the_card_saw(home):
    (home / "above").mkdir()
    folders = _read(home, "above/new")
    (home / "above").rename(home / "moved")
    (home / "above").mkdir()
    with pytest.raises(root_pin.Swapped):
        write_also.make(folders)
    assert not (home / "above/new").exists()


def test_nor_a_folder_swapped_after_it_was_made(home):
    folders = _read(home, "new")
    made = write_also.make(folders)
    (home / "new").rename(home / "old")
    (home / "new").mkdir()
    with pytest.raises(root_pin.Swapped):
        write_also.pin(folders[0], made)


# ── the stop note (3.5; checks 6 and 7) ─────────────────────────────────────────────────────────────────────────

def _offer(home, output, **kw):
    found = write_also.offer(output, home / "project", **kw)
    return None if found is None else str(found.relative_to(home))


@pytest.mark.parametrize("line, folder", [
    ("Error: EPERM: operation not permitted, mkdir '{h}/Library/Caches/ms-playwright/__dirlock'", "Library/Caches/ms-playwright"),
    ("mkdir: {h}/.tool: Operation not permitted", ".tool"),
    ("touch: {h}/.tool/bin/x: Operation not permitted", ".tool/bin"),
    ("cp: {h}/.tool/a b/c.txt: Operation not permitted", ".tool/a b"),
    ("error: could not create directory: '{h}/.rustup': Operation not permitted (os error 1)", ".rustup"),
    ("error: unable to create ~/.rustup: Operation not permitted (os error 1)", ".rustup"),           # rustup's own line
    ("error: unable to create {h}/.rustup: Operation not permitted (os error 1)", ".rustup"),
    ("error: unable to create '$HOME/.rustup': Operation not permitted (os error 1)", ".rustup"),
    ("mkdir: ~/.tool: Operation not permitted", ".tool"), ("touch: $HOME/.tool/bin/x: Operation not permitted", ".tool/bin"),
    ("Error: EPERM: operation not permitted, mkdir '${{HOME}}/.tool/a'", ".tool"), ("zsh: operation not permitted: ~/.tool/x", ".tool"),
    ("dash: 1: cannot create ~/.toolrc: Operation not permitted", None),           # a file at the home's top
    ("error: unable to create ~/.zshrc: Operation not permitted (os error 1)", None),
    ("error: unable to create $HOME/.ssh: Operation not permitted (os error 1)", None),
    ("error: unable to create ~/Library/LaunchAgents: Operation not permitted (os error 1)", None),
    ("mkdir: $HOME/project/x: Operation not permitted", None), ("mkdir: $HOMEBREW/x: Operation not permitted", None),
    ("error: unable to create ~other/.tool: Operation not permitted", None), ("mkdir: $HOME.old/.tool: Operation not permitted", None),
    ("cp: {h}/.cargo/credentials.toml: Operation not permitted", None),            # opening ~/.cargo wouldn't help it
    ("bash: {h}/.zshrc: Operation not permitted", None), ("cat: {h}/.ssh/id: Operation not permitted", None),
    ("touch: {h}/new.txt: Operation not permitted", None), ("touch: {h}/Library/x: Operation not permitted", None),
    ("touch: /usr/local/bin/x: Operation not permitted", None), ("touch: {h}/project/x: Operation not permitted", None),
    ("fetch of https://example.com/a: Operation not permitted", None), ("wrote {h}/.tool/x", None)])
def test_the_folder_a_note_offers(home, line, folder):
    assert _offer(home, line.format(h=home)) == folder


def test_an_opened_folder_isnt_offered_again(home):
    (home / ".tool").mkdir()
    line = f"touch: {home}/.tool/x: Operation not permitted"
    assert _offer(home, line) == ".tool" and _offer(home, line, opened=[home / ".tool"]) is None
    assert _offer(home, line, closed=[home / ".tool"]) is None


def _explained(home, line, command=INSTALL):
    result = {"ok": False, "exit_code": 1, "stdout": "", "stderr": line, "sandbox": "workspace"}
    terminal_exec.explain(result, cwd=home / "project", closed=[], mode="workspace", timed_out=False, command=command)
    return result


def test_the_note_names_write_also_first_and_leaving_the_sandbox_only_without_it(home):
    can = _explained(home, f"mkdir: {home}/.tool: Operation not permitted")
    assert f'write_also: ["{home}/.tool"]' in can["note"] and "outside_sandbox" not in can["note"]
    assert recovery_hints.hint_for("run_command", can) is None
    cant = _explained(home, "touch: /usr/local/bin/x: Operation not permitted")
    assert "write_also:" not in cant["note"] and "outside_sandbox: true" in cant["note"]


@pytest.mark.parametrize("line", [
    "/bin/sh: line 3: {h}/.zshrc: Operation not permitted", "error: could not write rcfile file: '{h}/.zshenv': Operation not permitted (os error 1)",
    "Error: EPERM: operation not permitted, open '{h}/.bash_profile'", "tee: ~/.profile: Operation not permitted",
    "PermissionError: [Errno 1] Operation not permitted: 'a.tmp' -> '{h}/.zprofile'", "zsh: operation not permitted: {h}/.bashrc",
    "touch: {h}/.config/fish/conf.d/a.fish: Operation not permitted", "tee: $HOME/.zshrc: Operation not permitted",
    "error: unable to create ~/.zshrc: Operation not permitted (os error 1)", "zsh: operation not permitted: ${{HOME}}/.bashrc"])
def test_a_held_startup_file_has_its_own_way_and_an_installer_a_switch(home, line):
    """Leaving the sandbox isn't named for it: the whole installer would run again outside for one line in a file."""
    note = _explained(home, line.format(h=home))["note"]
    assert command_sandbox.PLACE_NOTE + command_sandbox.SWITCH_NOTE in note and "outside_sandbox" not in note, note
    assert note.count("is held from sandboxed commands") == 1


@pytest.mark.parametrize("line", [
    "touch: /usr/local/bin/x: Operation not permitted\nThen add this line to {h}/.zshrc",
    "Error: EPERM: operation not permitted, mkdir '/opt/x' (see {h}/.zshrc)", "Read {h}/.zshrc first\nmkdir: /opt/x: Operation not permitted",
    "mkdir: /opt/x: Operation not permitted, then edit {h}/.zshrc", "touch: {h}/.zshrc.tmp: Operation not permitted",
    "mkdir: /opt/x: Operation not permitted, then edit $HOME/.zshrc", "cat: $HOME/.ssh/id: Operation not permitted",
    "cat: {h}/.ssh/id: Operation not permitted", "touch: {h}/Library/LaunchAgents/a: Operation not permitted"])
def test_an_output_that_only_mentions_one_doesnt_get_that_note(home, line):
    note = _explained(home, line.format(h=home))["note"]
    assert command_sandbox.SWITCH_NOTE not in note and "outside_sandbox: true" in note, note


def test_a_sign_in_or_a_held_file_named_from_home_is_said_as_by_its_whole_path(home):
    for name in (".ssh/id", ".gitconfig", ".zshrc", ".rustup"):
        whole, *others = (_explained(home, f"error: unable to create {at}/{name}: Operation not permitted")["note"]
                          for at in (home, "~", "$HOME", "${HOME}"))
        assert others == [whole] * 3, name


def test_both_when_a_folder_was_refused_too(home):
    note = _explained(home, f"bash: {home}/.zshrc: Operation not permitted\nmkdir: {home}/.tool: Operation not permitted")["note"]
    assert note.index(command_sandbox.SWITCH_NOTE) < note.index(f'write_also: ["{home}/.tool"]') and "outside_sandbox" not in note


async def test_a_folder_of_the_users_documents_that_an_output_names_opens_only_by_a_card_that_shows_it_whole(home):
    """`offer` takes its folder from what a command printed: that puts words in the note, for the model."""
    (home / "Documents/Taxes").mkdir(parents=True)
    line = f"touch: {home}/Documents/Taxes/x: Operation not permitted"
    assert f'write_also: ["{home}/Documents/Taxes"]' in _explained(home, line)["note"] and terminal_exec.WRITE_ALSO.get() == ()
    settled, [card] = await _asked({"approved": False, "by": "mac"}, folders=(f"{home}/Documents/Taxes",))
    assert f"For this command only, it may also write in {home}/Documents/Taxes" in card["reason"], card
    assert _offer(home, line, closed=[home / "Documents"]) is None                 # with the setting off it isn't named


def test_a_shared_cache_folder_never_opens_whole_and_one_tools_own_in_it_does(home):
    assert set(write_also._REDIRECTED) == set(command_sandbox.CACHE_ENV)          # each has its cache in Arslan's own
    named = sum(write_also._REDIRECTED.values(), ())
    assert all(any(f"{name}/".startswith(f"{cache}/") for cache in command_sandbox._SHARED_CACHES) for name in named)
    for name in (*named, *command_sandbox._SHARED_CACHES, ".npm/_cacache", ".cache/uv/x", "Library/Caches/PIP", ".cache/huggingface/token"):
        assert write_also.refusal(home / name, home / "project") is not None, name
    for name in (".cache/huggingface", ".cache/pre-commit", ".cache/pip-tools", "Library/Caches/ms-playwright"):
        assert write_also.refusal(home / name, home / "project") is None, name


def test_a_printed_path_opens_nothing(home):
    """Check 7: the output only gives the note words; what opens is on a card."""
    _explained(home, f"touch: {home}/.tool/x: Operation not permitted")
    assert terminal_exec.WRITE_ALSO.get() == () and not (home / ".tool").exists()

