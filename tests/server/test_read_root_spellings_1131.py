"""#1131 audit (macOS only): a read root saved in another spelling of its folder still reads.

`workspace_paths.read_checked` judges the file it opened where its descriptor says it is (F_GETPATH), which is the
spelling on disk. A working folder saved as another spelling of the same folder (another letter case or Unicode form
on a case- and normalization-insensitive volume, the /System/Volumes/Data path, /tmp for /private/tmp) must still
count that file as inside it: judged by identity, never by spelling, or read_file and search_files would refuse every
file under it as "outside the readable folders".

The roots are built as the product builds them (`workspace_paths.read_roots`), from the saved spelling.
"""
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path

import pytest

from server.registry import file_tools
from server.services import workspace_paths

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS volumes: case- and normalization-insensitive")

CAFE_NFC = unicodedata.normalize("NFC", "café")
CAFE_NFD = unicodedata.normalize("NFD", "café")


def _same_folder(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_ino == b.stat().st_ino and a.stat().st_dev == b.stat().st_dev
    except OSError:
        return False


@pytest.fixture
def read_as(monkeypatch):
    """Point the file tools' read roots at `saved` (the working folder as the settings hold it)."""
    def use(saved: Path):
        async def ctx():
            return workspace_paths.read_roots(saved, default_read=False), saved
        monkeypatch.setattr(file_tools, "_read_ctx", ctx)
    return use


async def _both(saved: Path):
    read = await file_tools.ReadFileExecutor().execute({"path": str(saved / "notes.txt")})
    found = await file_tools.SearchFilesExecutor().execute({"query": "needle"})
    return read, found


def _expect_read(read, found):
    assert read["ok"] is True and "needle" in read["content"], read
    assert found["ok"] is True and len(found["matches"]) == 1, found


@pytest.mark.macos
async def test_a_root_saved_in_another_letter_case(tmp_path, read_as):
    real = tmp_path / "work"
    real.mkdir()
    (real / "notes.txt").write_text("a needle in the notes")
    saved = tmp_path / "WORK"
    if not _same_folder(saved, real):
        pytest.skip("this volume is case-sensitive")
    read_as(saved)
    _expect_read(*await _both(saved))


@pytest.mark.macos
@pytest.mark.parametrize("on_disk, saved_as", [(CAFE_NFD, CAFE_NFC), (CAFE_NFC, CAFE_NFD)])
async def test_a_root_saved_in_another_unicode_form(tmp_path, read_as, on_disk, saved_as):
    real = tmp_path / on_disk
    real.mkdir()
    (real / "notes.txt").write_text("a needle in the notes")
    saved = tmp_path / saved_as
    if not _same_folder(saved, real):
        pytest.skip("this volume keeps the two forms apart")
    read_as(saved)
    _expect_read(*await _both(saved))


@pytest.mark.macos
async def test_a_root_saved_through_the_data_volume(tmp_path, read_as):
    real = tmp_path / "work"
    real.mkdir()
    (real / "notes.txt").write_text("a needle in the notes")
    saved = Path("/System/Volumes/Data" + str(real.resolve()))
    if not _same_folder(saved, real):
        pytest.skip("no data-volume spelling here")
    read_as(saved)
    _expect_read(*await _both(saved))


@pytest.mark.macos
async def test_a_root_saved_under_tmp_for_private_tmp(read_as):
    real = Path(tempfile.mkdtemp(prefix="arslan-1131-", dir="/private/tmp"))
    try:
        (real / "notes.txt").write_text("a needle in the notes")
        saved = Path("/tmp") / real.name
        if not _same_folder(saved, real):
            pytest.skip("/tmp isn't /private/tmp here")
        read_as(saved)
        _expect_read(*await _both(saved))
    finally:
        shutil.rmtree(real, ignore_errors=True)
