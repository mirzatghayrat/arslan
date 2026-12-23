"""What write_file and edit_file do for undo, without the tools' own checks: for the undo tests."""
import os
from pathlib import Path

from server.services import checkpoints


async def tool_write(run_id: int, root: Path, path: Path, text: str) -> None:
    """The save, then a new file in the old one's place, as `file_tools._write_inside` puts it there."""
    await checkpoints.ensure(run_id, [root], written=path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part, folder = path.with_name("part.tmp"), os.open(path.parent, os.O_RDONLY)
    try:
        with open(part, "xb") as f:
            f.write(text.encode())
            f.flush()
            st = os.fstat(f.fileno())
        before = checkpoints.replacing(run_id, path.name, folder)
        os.replace(part, path)
        checkpoints.left(run_id, st, text.encode(), before)
    finally:
        os.close(folder)


def made_by_a_tool(run_id: int, *paths: Path) -> None:
    """The files a test wrote directly count as made by a file tool of the run, as they are now."""
    for path in paths:
        checkpoints.left(run_id, path.stat(), path.read_bytes(), True)
