"""K9b (0.1.63): a message sent while a turn runs reaches that turn at its next tool boundary (card K9).

One box per conversation, open only while a turn holds the conversation's turn lock (ws/arslan.py `_turn`).
A socket's reader puts a `user_message` here instead of in its own inbox when a turn runs and no card of
that window waits (a waiting card keeps its rule: typing answers it No, with the message as the note, and
the message runs next). The sender is told `queued` at once, as before.

The running turn's tool loop reads what is in the box after each tool, or each group of reads run together
(K9a). A message is only ever taken whole, once, and becomes part of the turn when the next model request
carries it (tool_loop: stored, its sender told); one the turn ends without sending goes back. What is still
here when the turn ends goes back to the inbox of the socket that sent it and runs once, as the next turn: a
turn that was already writing its answer has no boundary left. A socket that closes takes its messages back
first (`withdraw`), and waits for the ones a turn already took to be part of it or back (`settled`), all
ahead of the close. `put` refuses when no turn is open, so a message never waits in a closed box.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from arslan.aio import within
from server.ws import protocol

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class Steer:
    content: str
    source: str | None                                 # "phone" from the Arslan Bridge, else the window
    frame: dict                                        # the user_message as it came, to hand back
    tell: Callable[[dict], Awaitable[None]]            # the sending socket's own sender
    inbox: asyncio.Queue                               # the sending socket's inbox: where it goes back
    sink: Callable[[dict], None] | None = None         # the sending socket's fan-out sink (never echoed to)
    done: asyncio.Event = field(default_factory=asyncio.Event)     # part of the turn, or handed back

    def hand_back(self) -> None:
        if self.frame.get("_his") is not None:
            self.frame["_his"].begins = False
        self.inbox.put_nowait(self.frame)
        self.settle()

    def settle(self) -> None:
        self.done.set()
        if self in _taken:
            _taken.remove(self)


#: How long a closing socket waits for the messages a turn took from it (⓪Plan's re-review of #393). Today one
#: database write sits between taking a message and making it part of the turn; a future await there must not
#: stall a socket's teardown for ever.
SETTLE_WAIT_S = 30.0

_open: dict[str, list[Steer]] = {}
_taken: list[Steer] = []           # taken by a turn, not yet part of it nor handed back


#: The id its window gave the newest message the turn under way has read (`user_message.client_id`), so that an error can
#: say whose turn failed: a window can't tell from the order it sent them in. One list for all of a turn's tasks.
_read: contextvars.ContextVar[list | None] = contextvars.ContextVar("message_the_turn_read", default=None)


@contextlib.contextmanager
def reading(frame: dict):
    """A turn on this message runs. What a task it leaves behind says later is about no message."""
    newest: list = [None]
    token = _read.set(newest)
    try:
        read(frame)
        yield
    finally:
        newest[0] = None
        _read.reset(token)


def read(frame: dict) -> None:
    """The turn has read this message too; one without an id (the iPhone's) leaves the one before it standing."""
    newest, given = _read.get(), frame.get("client_id")
    if newest is not None and isinstance(given, str) and 0 < len(given) <= 64:
        newest[0] = given


def answers() -> str | None:
    """The message the turn under way answers, by its window's id; None when no window gave one (a scheduled task, the
    iPhone, a resumed task)."""
    return (_read.get() or [None])[0]


def open_box(conversation_id: str) -> None:
    _open[conversation_id] = []


def put(conversation_id: str, steer: Steer) -> bool:
    """Into the running turn's box; False when no turn is open (the message waits as before)."""
    box = _open.get(conversation_id)
    if box is None:
        return False
    box.append(steer)
    return True


def waiting(conversation_id: str) -> bool:
    return any(its is None or not its.unsaid for its in (s.frame.get("_his") for s in _open.get(conversation_id) or []))


def take(conversation_id: str) -> list[Steer]:
    """Everything in the box, in the order it came, but for a call's sentence he took back; the box stays open for the
    rest of the turn."""
    from server.services import voice
    box = _open.get(conversation_id)
    if not box:
        return []
    taken, box[:] = [steer for steer in box if voice.begins(steer.frame)], []
    _taken.extend(taken)
    return taken


def withdraw(conversation_id: str, inbox: asyncio.Queue) -> list[Steer]:
    """A socket closed: its messages still waiting leave the box, to go into its inbox ahead of the close
    (handed back at the turn's end they would land after it, and never run)."""
    box = _open.get(conversation_id)
    if not box:
        return []
    mine = [steer for steer in box if steer.inbox is inbox]
    box[:] = [steer for steer in box if steer.inbox is not inbox]
    return mine


async def settled(inbox: asyncio.Queue) -> None:
    """A socket closed: its messages a turn already took become part of that turn (its next request) or come
    back into this inbox (the turn ended first), still ahead of the close (review of #393). For at most
    SETTLE_WAIT_S: past it the socket closes, and one that comes back later lands behind the close and never runs,
    which the WARNING says."""
    mine = [steer for steer in _taken if steer.inbox is inbox]

    async def every_one():
        for steer in mine:
            await steer.done.wait()
    try:
        await within(every_one(), SETTLE_WAIT_S)
    except TimeoutError:
        left = sum(not steer.done.is_set() for steer in mine)
        logger.warning("steering: %d message(s) a turn took from a closing socket did not settle in %.0f s; "
                       "the socket closes without them", left, SETTLE_WAIT_S)


def close_box(conversation_id: str) -> None:
    """The turn ends: what it never took goes back to its sender's inbox, to run once as the next turn."""
    for steer in _open.pop(conversation_id, None) or []:
        steer.hand_back()


def insertable(frame: dict) -> bool:
    """Plain text only: a message with images or an attachment waits for its own turn, as before. So does one bringing
    back a side chat's reply (SIDE-2, `from_side_chat`): only its own turn checks it (`side_chats.brought_back`)."""
    return bool(str(frame.get("content") or "").strip()) and not frame.get("images") \
        and not str(frame.get("attached_context") or "").strip() and not protocol.attached(frame) \
        and not frame.get("from_side_chat")