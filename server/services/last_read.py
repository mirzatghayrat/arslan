"""Which version of each file a conversation last read, so write_file never replaces one it hasn't seen (another
conversation's, or the user's own edit in between) and edit_file says when the file had changed.

A version is the content's SHA-256, never a time: a file saved again with the same text, or by a program that swaps in
a new file, is the same version. What Arslan's own tool wrote is known by the version it left. Commands (`sed -i`, `>`)
neither look here nor write here.

Kept in memory, by conversation, and a background job by itself: it runs beside the chat it came from, and neither sees
what the other read. After a restart, or past the bounds below, a file reads as never read: one more read, never a
silent write. It outlives a compacted context: the version is still the last one the conversation was shown.
"""
from __future__ import annotations

import hashlib
import os
import unicodedata
from collections import OrderedDict
from pathlib import Path

KEEP_READERS = 128                  # conversations and jobs, as folder_rules keeps
KEEP_FILES = 500                    # files of each
#: Past this a version is the file's identity, size and time instead: hashing it would hold up a read that today only
#: says "a binary file" at once.
HASHED_MAX = 200_000_000
_CHUNK = 1 << 20

NEVER = ""                          # `last`: this conversation hasn't read the file

_read: OrderedDict[tuple[str, str | None], OrderedDict[str, str]] = OrderedDict()


def _reader() -> tuple[str, str | None] | None:
    from server.services import background_jobs, personal_context
    ctx = personal_context.current()
    return None if ctx is None else (ctx.conversation_id or ctx.task_id, background_jobs._inside_job.get())


def _key(path: Path) -> str:
    """One file's spellings under one key (APFS folds case and Unicode form). Two files of a case-sensitive disk that
    share it cost a read, never a write over the wrong one: the version is compared as well."""
    return unicodedata.normalize("NFC", str(path)).casefold()


def _identity(st: os.stat_result) -> str:
    return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"


def version(fd: int) -> str:
    """The version of the open file, whatever its read position (which stays)."""
    st = os.fstat(fd)
    if st.st_size > HASHED_MAX:
        return _identity(st)
    digest, at = hashlib.sha256(), 0
    while chunk := os.pread(fd, _CHUNK, at):
        digest.update(chunk)
        at += len(chunk)
    return digest.hexdigest()


def version_of(content: bytes, st: os.stat_result) -> str:
    """The version `content`, just written, reads as; `st`: the file it went into."""
    return _identity(st) if len(content) > HASHED_MAX else hashlib.sha256(content).hexdigest()


def note(path: Path, seen: str) -> None:
    """This conversation read, or its own tool wrote, this version of `path` (resolved)."""
    reader = _reader()
    if reader is None:
        return
    files = _read.setdefault(reader, OrderedDict())
    files[_key(path)] = seen
    files.move_to_end(_key(path))
    _read.move_to_end(reader)
    while len(files) > KEEP_FILES:
        files.popitem(last=False)
    while len(_read) > KEEP_READERS:
        _read.popitem(last=False)


def last(path: Path) -> str | None:
    """The version of `path` this conversation last read, or NEVER; None outside a conversation, where there is no
    reader to speak of and nothing is compared."""
    reader = _reader()
    return None if reader is None else _read.get(reader, {}).get(_key(path), NEVER)


def forget() -> None:
    _read.clear()
