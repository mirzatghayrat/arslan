"""The window's reader, attach_file and the task check go by which closed places are there now: one read at the start of each
call, handed down, and nothing kept for the next."""
import os
import shutil

import pytest

from server.registry import file_tools
from server.services import artifact_store, execution_context, file_reader, task_validation
from tests.server.test_project_folder_pin_1193 import _save, mac  # noqa: F401


@pytest.fixture
def looks(monkeypatch) -> list:
    """How often the closed places were read."""
    seen, real = [], file_reader._closed_ids
    monkeypatch.setattr(file_reader, "_closed_ids", lambda: seen.append(1) or real())
    return seen


@pytest.mark.parametrize("rel", ["Documents/tax.txt", "Library/Messages/chat.txt", "private_keys/AuthKey.txt",
                                 "Library/Application Support/Slack/a.txt"])
@pytest.mark.parametrize("how", ["made", "made again", "another put in its place"])
async def test_a_closed_place_is_closed_from_the_moment_it_is_there(mac, rel, how, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "store")
    target = mac / rel
    place = target.parent
    (mac / "Work" / "a.txt").write_text("open")
    if how != "made":
        place.mkdir(parents=True, exist_ok=True)
    elif place.exists():
        shutil.rmtree(place)
    await _save(mac)
    roots = await file_reader.roots()
    assert file_reader.read_bytes(str(mac / "Work" / "a.txt"), roots)[1] == b"open"       # the reader was used just before
    if how == "made again":
        shutil.rmtree(place)
    if how == "another put in its place":
        place.rename(place.with_name("the-old-one"))
    place.mkdir(parents=True)
    target.write_text("CLOSED")
    for call in (file_reader.read_bytes, file_reader.listing):
        with pytest.raises(file_reader.NotReadable) as refused:
            call(str(target if call is file_reader.read_bytes else place), roots)
        assert refused.value.code == "outside"
    assert [one["readable"] for one in file_reader.stat([str(target)], roots)] == [False]
    assert task_validation._read_named(str(target), [], {"roots": roots}) is None
    with execution_context.bind_run(1205):
        assert (await file_tools.AttachFileExecutor().execute({"path": str(target)}))["ok"] is False


async def test_one_call_reads_the_closed_places_once(mac, looks, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "store")
    many = mac / "Work" / "many"
    many.mkdir()
    (mac / "Documents" / "tax.txt").write_text("CLOSED")
    (mac / "Work" / "a.txt").write_text("open")
    for n in range(5):
        os.symlink(mac / "Work" / "a.txt", many / f"open-{n}")
        os.symlink(mac / "Documents" / "tax.txt", many / f"closed-{n}")
    await _save(mac)
    roots = await file_reader.roots()
    file = str(mac / "Work" / "a.txt")

    def count(call) -> int:
        looks.clear()
        call()
        return len(looks)
    listed = []
    assert count(lambda: listed.extend(file_reader.listing(str(many), roots)["entries"])) == 1
    assert {one["name"][:4]: one["bytes"] for one in listed} == {"open": 4, "clos": None}
    assert count(lambda: file_reader.read_bytes(file, roots)) == 1
    assert count(lambda: file_reader.stat([file] * 9, roots)) == 1
    job = {"roots": [mac / "x", mac / "y", *roots, mac / "Work"], "workspace": None}
    assert count(lambda: task_validation._read_named("a.txt", [], job) == "open") == 1
    rule = type("Rule", (), {"target": "a.txt", "minimum": 1})
    assert count(lambda: task_validation._file_saved_on_disk(rule, [], job)) == 1
    looks.clear()
    with execution_context.bind_run(1205):
        assert (await file_tools.AttachFileExecutor().execute({"path": file}))["ok"]
    assert len(looks) == 1


async def test_attach_judges_the_file_it_opened(mac, monkeypatch, tmp_path):  # noqa: F811
    """Where an open follows a link above the file (Linux): what the link leads to is judged again."""
    monkeypatch.setattr(artifact_store, "root", lambda: tmp_path / "store")
    monkeypatch.setattr(file_tools, "_NOFOLLOW", os.O_NOFOLLOW)
    folder, judge = mac / "Work" / "real", file_reader.resolve
    folder.mkdir()
    (folder / "tax.txt").write_text("open")
    (mac / "Documents" / "tax.txt").write_text("CLOSED")
    await _save(mac)

    def judged_then_swapped(*args):
        found = judge(*args)
        folder.rename(folder.with_name("keep"))
        folder.symlink_to(mac / "Documents")
        return found
    monkeypatch.setattr(file_reader, "resolve", judged_then_swapped)
    with execution_context.bind_run(1205):
        assert (await file_tools.AttachFileExecutor().execute({"path": str(folder / "tax.txt")}))["ok"] is False
