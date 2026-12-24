"""Which version of each file a conversation last read, and how far from its start, so write_file never replaces text it
wasn't shown (another conversation's, the user's own edit in between, or the end of a long file read in part) and
edit_file says when the file had changed.

A version is the content's SHA-256, never a time: a file saved again with the same text, or by a program that swaps in
a new file, is the same version. What Arslan's own tool wrote is known by the version it left. Commands (`sed -i`, `>`)
neither look here nor write here.

Kept in memory, by conversation, and a background job by itself: it runs beside the chat it came from, and neither sees
what the other read. After a restart, or past the bounds below, a file reads as never read: one more read, never a
silent write. It outlives a compacted context: the version is still the last one the conversation was shown.

The text of the documents (PDF, Office) a conversation read last is kept beside it, by the file's version, so its next
part isn't parsed again (`keep_document`). Never on disk, and dropped with the reader, or with its conversation.
"""
from __future__ import annotations

import hashlib
import os
import unicodedata
from collections import OrderedDict
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

KEEP_READERS = 128                  # conversations and jobs, as folder_rules keeps
KEEP_FILES = 500                    # files of each
#: Past this a version is the file's identity, size and time instead: hashing it would hold up a read that today only
#: says "a binary file" at once.
HASHED_MAX = 200_000_000
_CHUNK = 1 << 20
KEEP_DOCUMENTS = 3                  # of each reader
#: The characters of kept text, all readers together: past it the ones used longest ago go.
KEEP_CHARS = 20_000_000


@dataclass(frozen=True)
class Seen:
    """A version, and its first `shown` lines of `of`: what this conversation was shown of it without a gap. `long`: the
    next line is longer than read_file shows, so its end is out of reach."""
    version: str
    shown: int = 0
    of: int = 0
    long: bool = False

    @property
    def whole(self) -> bool:
        return bool(self.version) and self.shown >= self.of


NEVER = Seen("")                    # `last`: this conversation hasn't read the file

_read: OrderedDict[tuple[str, str | None], OrderedDict[str, Seen]] = OrderedDict()
_documents: OrderedDict[tuple[tuple[str, str | None], tuple], Any] = OrderedDict()


def _reader() -> tuple[str, str | None] | None:
    from server.services import background_jobs, personal_context
    ctx = personal_context.current()
    return None if ctx is None else (ctx.conversation_id or ctx.task_id, background_jobs._inside_job.get())


def _deleted(reader: tuple[str, str | None]) -> bool:
    """Whether its conversation was deleted (`forget`) while the read went on: nothing is kept of it again."""
    from server.services import sub_sessions
    return sub_sessions.deleted(reader[0])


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


def _after(before: Seen, seen: str, start: int, end: int, of: int, long: bool) -> Seen:
    if before.version != seen:
        before = Seen(seen, 0, of)                  # another version starts over, whatever was shown of the last one
    elif before.whole:
        return before
    if start > before.shown:                        # a gap: what lies between wasn't shown
        return before
    return Seen(seen, end, of, long) if end > before.shown or (long and end == before.shown) else before


def note(path: Path, seen: str, start: int = 0, end: int = 0, of: int = 0, long: bool = False) -> None:
    """This conversation was shown the lines from `start` up to `end` (from 0), of `of`, of this version of `path`
    (resolved); `long`: and only the start of the line after them. Without them: all there is to see of it (a picture, "a
    binary file"), or its own tool wrote it."""
    reader = _reader()
    if reader is None or _deleted(reader):
        return
    files = _read.setdefault(reader, OrderedDict())
    files[_key(path)] = _after(files.get(_key(path), NEVER), seen, start, end, of, long) if of else Seen(seen)
    files.move_to_end(_key(path))
    _read.move_to_end(reader)
    while len(files) > KEEP_FILES:
        files.popitem(last=False)
    while len(_read) > KEEP_READERS:
        gone, _ = _read.popitem(last=False)
        for key in [k for k in _documents if k[0] == gone]:
            del _documents[key]


def keep_document(key: tuple, document) -> None:
    """`document` (`document_reader.Document`), read by this conversation; `key` holds the file's version."""
    reader = _reader()
    if reader is None or _deleted(reader):
        return
    _documents[reader, key] = document
    _documents.move_to_end((reader, key))
    own = [k for k in _documents if k[0] == reader]
    for old in own[:-KEEP_DOCUMENTS]:
        del _documents[old]
    while len(_documents) > 1 and sum(len(d.text) for d in _documents.values()) > KEEP_CHARS:
        _documents.popitem(last=False)


def document(key: tuple):
    """What `keep_document` kept for this conversation under `key`, or None."""
    kept = _documents.get((_reader(), key))
    if kept is not None:
        _documents.move_to_end((_reader(), key))
    return kept


def last(path: Path) -> Seen | None:
    """What this conversation last read of `path`, or NEVER; None outside a conversation, where there is no
    reader to speak of and nothing is compared."""
    reader = _reader()
    return None if reader is None else _read.get(reader, {}).get(_key(path), NEVER)


def forget(conversations: Collection[str] | None = None) -> None:
    """What these conversations and their background jobs read, their documents' text with it; None: everyone."""
    for kept, whose in ((_read, lambda key: key), (_documents, lambda key: key[0])):
        for key in [k for k in kept if conversations is None or whose(k)[0] in conversations]:
            del kept[key]
