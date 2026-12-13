"""#1226 (#1201 row 6): the iPhone inbox file is written through descriptors held on the work folder.

`api/phone.save_inbox_file` saves a file the paired iPhone sent into `<work folder>/Inbox/iPhone/<date>/`, outside the
sandbox. It made the folders by path, checked `resolve()`, then opened the file by its full path: what a sandboxed
command left running could swap the date folder for a link after that check, and the file landed outside the work
folder. The location stays (nothing changes for the user). Rows beside main: a folder swapped for a link right after
its check gets nothing written outside; a link already there is refused; the file still lands where it did.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

from server.api import phone
from server.services import workspace_paths


def _today() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d")


def test_a_folder_swapped_for_a_link_after_its_check_gets_nothing_written_outside(monkeypatch, tmp_path):
    ws, out = (tmp_path / "ws").resolve(), tmp_path / "out"
    ws.mkdir()
    out.mkdir()
    day = ws / "Inbox" / "iPhone" / _today()
    swapped = []

    def swap():
        if not swapped:
            day.rename(day.with_name("moved"))              # what a process left running does, right then
            day.symlink_to(out)
            swapped.append(True)

    real_resolve, real_open = Path.resolve, os.open

    def resolve(self, *a, **k):                             # main's check
        answer = real_resolve(self, *a, **k)
        if self == day:
            swap()
        return answer

    def open_(target, *a, **k):                             # the walk's check: the day's folder opened
        fd = real_open(target, *a, **k)
        mine = sys._getframe(1).f_globals.get("__name__") == workspace_paths.__name__
        if mine and os.fspath(target) == _today():
            swap()
        return fd
    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(workspace_paths.os, "open", open_)
    try:
        phone.save_inbox_file(ws, "photo.jpg", b"from the phone")
    except OSError:
        pass                                                # refusing is as good
    assert swapped, "the check never ran"
    assert os.listdir(out) == []


@pytest.mark.parametrize("where", ["Inbox", "iPhone", "the day"])
def test_a_link_already_on_the_way_is_refused(tmp_path, where):
    ws, out = (tmp_path / "ws").resolve(), tmp_path / "out"
    out.mkdir()
    parts = ["Inbox", "iPhone", _today()]
    stop = {"Inbox": 1, "iPhone": 2, "the day": 3}[where]
    (ws / Path(*parts[:stop - 1])).mkdir(parents=True, exist_ok=True)
    (ws / Path(*parts[:stop])).symlink_to(out)
    with pytest.raises(OSError):
        phone.save_inbox_file(ws, "photo.jpg", b"from the phone")
    assert os.listdir(out) == []


def test_the_file_still_lands_in_todays_folder_and_a_second_keeps_both(tmp_path):
    ws = (tmp_path / "ws").resolve()
    ws.mkdir()
    first = phone.save_inbox_file(ws, "a.txt", b"one")
    second = phone.save_inbox_file(ws, "a.txt", b"two")
    assert first == ws / "Inbox" / "iPhone" / _today() / "a.txt" and second.name == "a (2).txt"
    assert first.read_bytes() == b"one" and second.read_bytes() == b"two"
