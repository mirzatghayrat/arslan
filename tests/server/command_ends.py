"""A background command that a test leaves running ends with that test, and nothing tells its end.

A test's event loop cancels what still runs as it closes. A command cancelled there had its end told in a new task
(`background_tasks._ended`), made after the loop had listed what to cancel: nobody waited for it, the loop closed in the
middle of its database step, and the garbage collector threw it into whichever test ran then. From there on every async
test of that worker failed in its set-up (three times on CI, 117 errors the last time, none naming the test it came from).

By then the test has no database, no conversation and nobody to tell, so such a command only stops. An end that comes
before its loop closes is told as ever; one still under way then is cancelled with the rest, and waited for.

The app loses nothing in the same place: it stops its commands before its loop closes (`background_tasks.stop_all`), and
one whose end wasn't told stays on record for the next start (`tell_left`)."""
from __future__ import annotations

import asyncio
import weakref

from server.services import background_tasks

_closing: weakref.WeakSet[asyncio.AbstractEventLoop] = weakref.WeakSet()


def install() -> None:
    """Once, from conftest.py. Not a fixture: a loop closes after the last of them, and also where a test makes its own."""
    close, ending = asyncio.Runner.close, background_tasks._ending

    def closing(self) -> None:
        if self._loop is not None:
            _closing.add(self._loop)
        close(self)

    def told(task: background_tasks.Task) -> None:
        if task.future.get_loop() in _closing:
            task.log.close()
        else:
            ending(task)
    asyncio.Runner.close, background_tasks._ending = closing, told
