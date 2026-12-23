"""The undo box names what an undo can't bring back (GET /runs/{id}/checkpoint's `unsaved`): the secret-shaped files that
changed while the turn ran (never copied, so only their names are known), what couldn't be read or copied, and what the
record can't tell. What an undo does, and every field the box read before, stay as they were."""
import json
import os
import shutil
from pathlib import Path

import pytest

from server import config
from server.services import checkpoints

SECRET_TEXT = "TOKEN=synthetic-not-a-key"
NONE = {"secret": [], "maybe": [], "other": [], "unreadable": []}


@pytest.fixture(autouse=True)
def _plenty_of_disk(monkeypatch):
    # As test_s3a_checkpoint_api.py: CI's /tmp is small, and below MIN_FREE every save is skipped.
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "data_dir", lambda: data)
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    work = tmp_path / "work"
    (work / "conf").mkdir(parents=True)
    (work / "notes.md").write_text("before")
    (work / ".env").write_text(SECRET_TEXT)
    (work / "conf" / "id_rsa").write_text(SECRET_TEXT)
    checkpoints._reset_for_tests()
    yield work.resolve()
    checkpoints._reset_for_tests()


async def _run(run_id, ws, change):
    await checkpoints.ensure(run_id, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text(f"run {run_id}")
    change()
    await checkpoints.finish(run_id)


def _rows(ws, *paths, **more):
    return [{"folder": str(ws), "path": path, **more} for path in paths]


def _edit_record(run_id, change):
    path = checkpoints.root_dir() / str(run_id) / "manifest.json"
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


async def test_a_deleted_env_is_named_and_an_untouched_key_is_not(ws):
    await _run(1, ws, lambda: (ws / ".env").unlink())
    out = checkpoints.summary(1, 0)
    assert out["unsaved"] == {**NONE, "secret": _rows(ws, ".env", gone=True)}
    assert out["unsaved_counts"] == {"secret": 1, "maybe": 0, "other": 0, "unreadable": 0}


async def test_an_untouched_env_raises_no_alarm(ws):
    await _run(2, ws, lambda: None)
    assert checkpoints.summary(2, 0)["unsaved"] == NONE


async def test_a_changed_env_is_named_never_its_content_and_no_copy_of_it_is_made(ws):
    await _run(3, ws, lambda: (ws / ".env").write_text(SECRET_TEXT + "-changed"))
    out = checkpoints.summary(3, 0)
    assert out["unsaved"]["secret"] == _rows(ws, ".env", gone=False)
    assert "synthetic" not in json.dumps(out)
    kept = [p for p in checkpoints.root_dir().rglob("*") if p.is_file()]
    assert kept and not any(b"synthetic" in p.read_bytes() for p in kept)


async def test_a_later_run_that_goes_back_first_names_its_own_too(ws):
    await _run(4, ws, lambda: (ws / ".env").unlink())
    await _run(5, ws, lambda: (ws / "conf" / "id_rsa").unlink())
    assert checkpoints.summary(4, 0)["unsaved"]["secret"] == \
        _rows(ws, ".env", "conf/id_rsa", gone=True)
    assert checkpoints.summary(5, 0)["unsaved"]["secret"] == _rows(ws, "conf/id_rsa", gone=True)


async def test_a_file_whose_copy_failed_is_not_called_a_secret(ws, monkeypatch):
    real = checkpoints._clone_file

    def clone(src, dst, size):
        if src.name == "big.bin":
            raise OSError(27, "too large to copy")
        return real(src, dst, size)
    monkeypatch.setattr(checkpoints, "_clone_file", clone)
    (ws / "big.bin").write_text("big")
    await _run(6, ws, lambda: (ws / "big.bin").unlink())
    assert checkpoints.summary(6, 0)["unsaved"] == {**NONE, "other": _rows(ws, "big.bin", gone=True)}


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
async def test_a_folder_that_could_not_be_read_is_named(ws):
    (ws / "closed").mkdir()
    (ws / "closed").chmod(0)
    try:
        await _run(7, ws, lambda: None)
        assert checkpoints.summary(7, 0)["unsaved"] == {**NONE, "unreadable": _rows(ws, "closed")}
    finally:
        (ws / "closed").chmod(0o755)


async def test_a_folder_that_was_skipped_keeps_its_reason_and_says_whether_the_turn_wrote_into_it(ws, tmp_path, monkeypatch):
    other = (tmp_path / "other")
    other.mkdir()
    monkeypatch.setattr(checkpoints, "_same_volume", lambda root, _: root != other.resolve())
    await checkpoints.ensure(8, [ws, other.resolve()])
    (ws / "notes.md").write_text("after")
    await checkpoints.finish(8)
    out = checkpoints.summary(8, 0)
    skipped = {"path": str(other.resolve()), "reason": "other_volume"}
    assert out["skipped"] == [{**skipped, "wrote": False}] and out["unsaved"] == NONE

    async def wrote(run_id: int, written=None, command=None, cwd=other) -> bool:
        await checkpoints.ensure(run_id, [ws, other.resolve()], written=written)
        if command:
            await checkpoints.note_command(run_id, cwd, 1.0, 2.0, command)
        await checkpoints.finish(run_id)
        [one] = checkpoints.summary(run_id, 0)["skipped"]
        return one["wrote"]
    assert await wrote(20, written=other / "made.txt") is True                # a file tool
    assert await wrote(21, written=ws / "notes.md") is False
    assert await wrote(22, command="cp a b") is True                           # a command run there that may write
    assert await wrote(23, command="ls -la") is False                          # one that only reads
    assert await wrote(24, command="cp a b", cwd=ws) is False                  # elsewhere


async def test_a_record_that_cant_tell_says_only_that_they_were_never_copied(ws):
    """An older record never listed a deleted secret file (no `unsure`), and a run that ended before `finish` listed
    nothing: whether one changed is unknown, so it is neither named as lost nor passed over."""
    await _run(9, ws, lambda: (ws / ".env").unlink())
    _edit_record(9, lambda data: [(entry.pop("unsure"), entry.update(not_saved=[])) for entry in data["roots"]])
    assert checkpoints.summary(9, 0)["unsaved"] == {**NONE, "maybe": _rows(ws, ".env", "conf/id_rsa")}
    await checkpoints.ensure(10, [ws])
    checkpoints._reset_for_tests()                               # the process went before `finish`
    assert checkpoints.summary(10, 0)["unsaved"]["maybe"] == _rows(ws, "conf/id_rsa")


async def test_a_secret_file_the_walk_no_longer_meets_is_not_called_deleted(ws, tmp_path):
    """The turn moved `conf` out and left a link to it, which `finish` doesn't follow: the key is still at its path."""
    def change():
        os.rename(ws / "conf", tmp_path / "moved")
        os.symlink(tmp_path / "moved", ws / "conf")
    await _run(14, ws, change)
    assert checkpoints.summary(14, 0)["unsaved"] == NONE


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
async def test_a_secret_file_that_cant_be_looked_at_any_more_is_not_called_deleted(ws):
    try:
        await _run(15, ws, lambda: (ws / "conf").chmod(0))
        assert checkpoints.summary(15, 0)["unsaved"] == {**NONE, "maybe": _rows(ws, "conf/id_rsa")}
    finally:
        (ws / "conf").chmod(0o755)


async def test_an_old_record_without_any_of_these_names_reads_as_before(ws):
    await _run(11, ws, lambda: None)

    def strip(data):
        for entry in data["roots"]:
            for key in ("secret", "unsaved", "unreadable", "not_saved", "unsure", "by", "units"):
                entry.pop(key, None)
    _edit_record(11, strip)
    out = checkpoints.summary(11, 0)
    assert out["exists"] and out["legacy"] and out["changed"] == 1 and out["unsaved"] == NONE


async def test_a_long_list_is_cut_with_its_count_and_whole_on_asking(ws, monkeypatch):
    monkeypatch.setattr(checkpoints, "SHOWN", 1)
    await _run(12, ws, lambda: ((ws / ".env").unlink(), (ws / "conf" / "id_rsa").unlink()))
    short, full = checkpoints.summary(12, 0), checkpoints.summary(12, 0, full=True)
    assert short["unsaved"]["secret"] == _rows(ws, ".env", gone=True) and short["unsaved_counts"]["secret"] == 2
    assert full["unsaved"]["secret"] == _rows(ws, ".env", "conf/id_rsa", gone=True)


async def test_what_an_undo_does_and_answers_is_unchanged(ws):
    def change():
        shutil.rmtree(ws / "conf")
        (ws / ".env").write_text("changed")
    await _run(13, ws, change)
    [run] = (await checkpoints.restore_files(13, every=True))["runs"]
    assert run["not_saved"] == [".env", "conf/id_rsa"] and run["restored"] == ["notes.md"]
    assert (ws / ".env").read_text() == "changed" and not (ws / "conf" / "id_rsa").exists()


# ── Deleted, or only changed: `gone` ──────────────────────────────────────────────────────────────

def _gone(run_id):
    [entry] = checkpoints.manifest(run_id)["roots"]
    return entry["not_saved"], entry["gone"]


def _fill(ws):
    (ws / "server.key").write_text(SECRET_TEXT)
    (ws / "pkg").mkdir()
    for name in (".env", ".npmrc", "index.js"):
        (ws / "pkg" / name).write_text(SECRET_TEXT)


@pytest.mark.parametrize("change, not_saved, gone", [
    (lambda ws: [(ws / name).unlink() for name in (".env", "server.key")],
     [".env", "server.key"], [".env", "server.key"]),
    (lambda ws: shutil.rmtree(ws / "pkg"), ["pkg/.env", "pkg/.npmrc"], ["pkg/.env", "pkg/.npmrc"]),
    (lambda ws: (ws / ".env").write_text("CHANGED=1"), [".env"], []),
    (lambda ws: [(ws / ".env").unlink(), (ws / ".env").write_text("AGAIN=1")], [".env"], []),
    (lambda ws: (ws / ".env").rename(ws / "old.txt"), [], []),
], ids=["deleted", "deleted with their folder", "changed", "deleted and made again", "only renamed"])
async def test_the_record_tells_a_deleted_file_from_a_changed_one(ws, change, not_saved, gone):
    _fill(ws)
    await _run(20, ws, lambda: change(ws))
    assert _gone(20) == (not_saved, gone)
    rows = checkpoints.summary(20, 0)["unsaved"]["secret"]
    assert [row["path"] for row in rows if row["gone"]] == gone and [row["path"] for row in rows] == not_saved
    [out] = (await checkpoints.restore_files(20))["runs"]
    assert out["gone"] == gone


async def test_what_the_disk_shows_later_doesnt_change_it(ws):
    _fill(ws)
    await _run(21, ws, lambda: [(ws / ".env").unlink(), (ws / "server.key").write_text("CHANGED=1")])
    (ws / ".env").write_text("BACK=1")
    (ws / "server.key").unlink()
    assert checkpoints.summary(21, 0)["unsaved"]["secret"] == \
        _rows(ws, ".env", gone=True) + _rows(ws, "server.key", gone=False)


async def test_with_a_later_run_its_last_word_counts(ws):
    await _run(22, ws, lambda: (ws / ".env").write_text("CHANGED=1"))
    await _run(23, ws, lambda: (ws / ".env").unlink())
    assert checkpoints.summary(22, 0)["unsaved"]["secret"] == _rows(ws, ".env", gone=True)


async def test_a_record_from_before_gone_says_neither(ws):
    await _run(24, ws, lambda: (ws / ".env").unlink())
    _edit_record(24, lambda data: data["roots"][0].pop("gone"))
    assert checkpoints.summary(24, 0)["unsaved"]["secret"] == _rows(ws, ".env")
    [out] = (await checkpoints.restore_files(24))["runs"]
    assert out["gone"] == [] and out["not_saved"] == [".env"]
