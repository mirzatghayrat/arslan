"""#1138: `desktop_open` holds a file to the file tools' read rules, and tells nothing about paths it may not read.

Before (origin/main db0933c5a): any model-chosen path was opened once the app's card was allowed (a grant kept per
app, so later files asked nothing), `~/.ssh` and Arslan's own keys included; the card named only `{name} in {app}`; and
`path.exists()` answered "There is no file or folder at …" before any check, for any path on the Mac.

Now the path goes through `workspace_paths.resolve_for_read` with read_file's roots first: a path outside them, a
credential-shaped name, Arslan's own data or another app's listed data is refused before anything looks at the disk,
with one answer whether it is there or not. Existence is told only inside the readable folders, as read_file tells it.
The card names the file's folder. The path is judged again after the card, and what is opened is that checked path.
Hands is faked; `open` is recorded, never run.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from server.registry import hands_tools
from server.services import permissions, settings_service
from tests.server import test_hands_0153 as base

isolated, hands, asks, in_job = base.isolated, base.hands, base.asks, base.in_job


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home with a workspace (the only read root: default read off) and things outside it."""
    home = (tmp_path / "home").resolve()
    work = home / "work"
    work.mkdir(parents=True)
    (work / "notes.txt").write_text("notes\n")
    (work / ".env").write_text("A=1\n")
    (home / ".ssh").mkdir()
    (home / ".ssh" / "config").write_text("Host x\n")
    (home / "elsewhere.txt").write_text("outside\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))

    async def folder(db):
        return work

    async def off(db):
        return False
    for name in ("workspace_dir", "workspace_dir_for_run"):
        monkeypatch.setattr(settings_service, name, folder)
    monkeypatch.setattr(settings_service, "default_read_enabled", off)
    return home


@pytest.fixture
def opener(monkeypatch, hands):
    ran = []

    class Done:
        async def wait(self):
            return 0

    async def exec_(*argv, **kw):
        ran.append(list(argv))
        name = argv[3]
        if not any(a["name"] == name for a in hands.apps):
            hands.apps.append({"name": name, "bundle_id": f"com.example.{name.lower()}", "tier": "full"})
        return Done()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_)
    return ran


async def _open(path) -> dict:
    return await hands_tools.DesktopOpenExecutor().execute({"app": "TextEdit", "path": str(path)})


async def test_a_file_in_a_readable_folder_opens_and_the_card_names_its_folder(home, hands, asks, in_job, opener):
    seen, _ = asks
    opened = await _open(home / "work" / "notes.txt")
    assert opened["ok"] and opened["outcome"] == "done", opened
    assert opener == [["/usr/bin/open", "-g", "-a", "TextEdit", str(home / "work" / "notes.txt")]]
    assert len(seen) == 1 and "~/work" in str(seen[0]), seen      # origin/main: only "notes.txt in TextEdit"


@pytest.mark.parametrize("where", ["~/.ssh/config", "{home}/.ssh/config", "~/elsewhere.txt", "~/work/.env",
                                   "~/work/../.ssh/config", "/etc/hosts"])
async def test_a_path_outside_the_read_rules_is_refused_before_any_card_or_open(home, hands, asks, in_job, opener,
                                                                                where):
    seen, _ = asks
    result = await _open(where.format(home=home))
    assert result["ok"] is False and result["code"] == "path_refused", result
    assert opener == [] and seen == [], "nothing opened, no card asked"


async def test_a_link_in_the_workspace_to_a_closed_file_is_refused(home, hands, asks, in_job, opener):
    os.symlink(home / ".ssh" / "config", home / "work" / "innocent.txt")
    result = await _open(home / "work" / "innocent.txt")
    assert result["code"] == "path_refused" and opener == [], result


async def test_outside_the_read_rules_an_absent_path_and_a_present_one_get_the_same_answer(home, hands, asks, in_job,
                                                                                          opener):
    """origin/main: the absent one got "There is no file or folder at …" and the present one a card and an open."""
    present = await _open("~/elsewhere.txt")
    absent = await _open("~/elsewhere-not-there.txt")
    def strip(r):
        return {k: (v.replace("elsewhere-not-there.txt", "X").replace("elsewhere.txt", "X")
                    if isinstance(v, str) else v) for k, v in r.items()}
    assert strip(present) == strip(absent), (present, absent)
    assert "no file" not in str(present).lower()


async def test_inside_the_read_rules_an_absent_file_is_still_told(home, hands, asks, in_job, opener):
    result = await _open(home / "work" / "gone.txt")
    assert result["code"] == "no_such_file" and opener == [], result


async def test_a_file_swapped_for_a_link_while_the_card_waits_is_not_opened(home, hands, in_job, opener):
    target = home / "work" / "notes.txt"

    async def surface(frame):
        target.unlink()
        os.symlink(home / ".ssh" / "config", target)          # what a process left running does, right then
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}
    with permissions.asking_with(surface):
        result = await _open(target)
    assert result["ok"] is False and result["code"] == "path_refused", result
    assert opener == []
