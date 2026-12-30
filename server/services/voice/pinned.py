"""The models of a call (section 6b of the spec): pinned files, downloaded when he presses for them and never otherwise. A
file has its name, which the shell and the call look for, only after its hash was checked. What came before the connection
or the app went away stays beside it and is gone on with."""
from __future__ import annotations

import asyncio
import errno
import hashlib
import logging
import os
import platform
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

#: What stays free on the disk beside them. A first value.
SPARE = 1 << 30
#: So often it goes on by itself after the connection broke with nothing more come in between, and waits so long before.
_WAITS_S = (2.0, 5.0, 15.0)
_transport: httpx.AsyncBaseTransport | None = None                   # the tests' stand-in


def _no_link(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


class _Failed(Exception):
    pass


class _Wrong(_Failed):
    """What came is not the pinned file. It is deleted; none of it is ever opened by what uses the model."""


@dataclass(frozen=True)
class File:
    """When a pin moves, a whole file of the old one on his disk is told from the new one by its size only."""
    name: str
    bytes: int
    sha256: str


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _right(path: Path, sha256: str) -> bool:
    with path.open("rb") as file:
        found = hashlib.file_digest(file, "sha256").hexdigest()
        os.fsync(file.fileno())
    return found == sha256


def _version(said: str) -> tuple[int, ...]:
    return tuple(int(part) for part in said.split(".") if part.isdigit())


async def _only_https(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        raise httpx.UnsupportedProtocol("sent on to an address without https")


@dataclass(eq=False)
class Model:
    """`base`: the address up to a file's name, fixed to a revision. `memory`: a Mac with less is not offered it, nor one with
    an earlier macOS than `lowest` says (it says none: that can't be told, and no Mac is)."""
    what: str                                                        # for the log
    place: str                                                       # its folder in his data
    base: str
    files: tuple[File, ...]
    memory: int
    lowest: Callable[[], str | None] | None = None                   # None: every macOS the app runs on
    task: asyncio.Task | None = None
    done: int = 0                                                    # bytes, while it runs
    why: str | None = None                                           # it stopped: "network", "space", "wrong" or "failed"
    total: int = field(init=False)

    def __post_init__(self) -> None:
        self.total = sum(file.bytes for file in self.files)

    @property
    def folder(self) -> Path:
        from server import config
        return config.data_dir() / self.place

    def part(self, file: File) -> Path:
        """Named after the pin: a part of an earlier one is never gone on with."""
        return self.folder / f"{file.name}.{file.sha256[:8]}.part"

    def _here(self, file: File) -> bool:
        return _size(self.folder / file.name) == file.bytes

    def _have(self) -> int:
        return sum(file.bytes if self._here(file) else _size(self.part(file)) for file in self.files)

    def ready(self) -> bool:
        return not self._running() and all(self._here(file) for file in self.files)

    def _running(self) -> bool:
        return self.task is not None and not self.task.done()

    def fits(self) -> bool:
        if platform.system() != "Darwin" or platform.machine() != "arm64" \
                or os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") < self.memory:
            return False
        lowest = self.lowest and self.lowest()
        return self.lowest is None or bool(lowest) and _version(platform.mac_ver()[0]) >= _version(lowest)

    def status(self) -> dict:
        """`state`: absent, downloading, stopped (`why`; none when the app went away), ready, or unfit: not on this Mac."""
        said = {"done": 0, "total": self.total, "why": None}
        if self._running():
            return said | {"state": "downloading", "done": self.done}
        if self.ready():
            return said | {"state": "ready", "done": self.total}
        if not self.fits():
            return said | {"state": "unfit"}
        have = self._have()
        return said | {"state": "stopped" if have or self.why else "absent", "done": have, "why": self.why}

    def start(self) -> None:
        """His press. One at a time; what is there already is not fetched again."""
        if self.status()["state"] in ("downloading", "ready", "unfit"):
            return
        self.done, self.why = self._have(), None
        self.task = asyncio.get_running_loop().create_task(self._run())

    async def remove(self) -> None:
        """Ends the download if one runs, and leaves nothing of it on the disk. A call that goes on works with what it has open."""
        while self._running():
            self.task.cancel()
            await asyncio.wait({self.task})
        self.why = None
        for file in self.files:
            self.part(file).unlink(missing_ok=True)
            (self.folder / file.name).unlink(missing_ok=True)
        self._clear(set())

    def _clear(self, keep: set[str]) -> None:
        """Every other file in its folder goes: they are what an earlier pin left. Never a folder or a link, nor anything
        where a link leads."""
        if self.folder.is_symlink() or not self.folder.is_dir():
            return
        with os.scandir(self.folder) as there:
            for entry in there:
                if entry.name not in keep and entry.is_file(follow_symlinks=False):
                    os.unlink(entry.path)

    async def _run(self) -> None:
        try:
            self._clear({name for file in self.files for name in (file.name, self.part(file).name)})
            for file in self.files:
                if self._here(file):
                    continue
                await self._whole(file)
                if not await asyncio.to_thread(_right, self.part(file), file.sha256):
                    self.part(file).unlink()
                    raise _Wrong("it is not the file it should be")
                os.replace(self.part(file), self.folder / file.name)
            logger.info("voice: %s is here", self.what)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            self.why = "network"
            logger.warning("voice: %s: %s", self.what, type(exc).__name__)
        except _Wrong as exc:
            self.why = "wrong"
            logger.warning("voice: %s: %s", self.what, exc)
        except (OSError, _Failed) as exc:
            self.why = "space" if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT) else "failed"
            logger.warning("voice: %s: %s", self.what, exc)
        except Exception as exc:  # noqa: BLE001 — he is told that it stopped, whatever it was
            self.why = "failed"
            logger.warning("voice: %s: %s", self.what, type(exc).__name__)

    async def _whole(self, file: File) -> None:
        part = self.part(file)
        part.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if part.is_symlink() or _size(part) > file.bytes:
            part.unlink()
        tries, most = 0, _size(part)                                 # the most that was ever there
        while (have := _size(part)) < file.bytes:
            if shutil.disk_usage(part.parent).free < self.total - self._have() + SPARE:
                raise OSError(errno.ENOSPC, "not enough room")
            try:
                await self._fetch(file, have)
            except httpx.HTTPError:
                if (now := _size(part)) > most:
                    tries, most = 0, now
                if tries == len(_WAITS_S):
                    raise
                await asyncio.sleep(_WAITS_S[tries])
                tries += 1

    async def _fetch(self, file: File, have: int) -> None:
        """The rest of it, from the place reached, or all of it from a server that begins again. What is there is touched only
        when the answer says that it is this file: the sign-in page of a network would else be kept as its beginning."""
        part, before = self.part(file), self._have() - have
        asked = {"accept-encoding": "identity", "user-agent": "Arslan"} | ({"range": f"bytes={have}-"} if have else {})
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0), follow_redirects=True, transport=_transport,
                                     event_hooks={"request": [_only_https]}) as client, \
                client.stream("GET", self.base + file.name, headers=asked) as answer:
            answer.raise_for_status()
            goes_on = answer.status_code == 206
            says, should = (answer.headers.get("content-range"), f"bytes {have}-{file.bytes - 1}/{file.bytes}") if goes_on \
                else (answer.headers.get("content-length"), str(file.bytes))
            if says != should:
                raise httpx.RemoteProtocolError("not this file, or another part than the one asked for")
            size = have if goes_on else 0
            self.done = before + size
            with open(part, "ab" if goes_on else "wb", opener=_no_link) as out:
                async for piece in answer.aiter_raw():
                    size += len(piece)
                    self.done = before + size
                    if size > file.bytes:
                        out.close()
                        part.unlink()
                        raise _Wrong("it is longer than it should be")
                    out.write(piece)
        if _size(part) < file.bytes:
            raise httpx.RemoteProtocolError("it ended early")
