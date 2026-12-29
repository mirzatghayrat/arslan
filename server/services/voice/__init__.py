"""Arslan's side of a call (docs/specs/2026-12-23-voice.md): what is spoken, with which voice, and what he heard. The
functions here are what the rest of the server calls; outside a call they do nothing, and a fault in them never costs
the card or the turn that calls them."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field

from arslan.aio import within

logger = logging.getLogger(__name__)


def _of(conversation_id: str | None):
    from server.services.voice import call
    return call.of(conversation_id)


def _with_call(conversation_id: str | None, act: Callable):
    try:
        current = _of(conversation_id)
        return act(current) if current else None
    except Exception as exc:  # noqa: BLE001 — the call goes on without it; its text is not for the log
        logger.warning("voice: %s", type(exc).__name__)
        return None


def on(conversation_id: str | None) -> bool:
    return _of(conversation_id) is not None


def turn_lines(conversation_id: str | None, run_id: int | None = None) -> list[str]:
    """For the conversation's own turn, as a request of it is put together: that this is a call, and what he stopped."""
    from server.services import execution_context
    return _with_call(conversation_id, lambda call: call.step(
        run_id if run_id is not None else execution_context.current_run_id())) or []


def language(conversation_id: str | None) -> str | None:
    """The one language of the call this conversation is in, by its English name; None: there is no call."""
    return _with_call(conversation_id, lambda call: call.language)


async def caught_up(conversation_id: str | None) -> None:
    """Before a step is asked: a long text that came at once may still be on its way through the gate."""
    if waits := _with_call(conversation_id, lambda call: call.caught_up()):
        await waits


def before_work(conversation_id: str | None, text: str) -> None:
    """What the model said in front of its tool calls, when it did not go out as part of the reply."""
    if text:
        _with_call(conversation_id, lambda call: call.before_work(text))


#: How long a click waits for the run of a sentence that is just becoming part of one.
_KNOWN_S = 2.0
#: While another writer holds the database, the mark that a sentence is not his is written again this often, this far apart.
_TRIES, _AGAIN_S = 12, 1.0


@dataclass(eq=False)
class Sentence:
    """A sentence of his on a call, by the number the window gave it: that and nothing else says which one it is, since he
    can say the same words twice. The window may send it again ("Switch this chat and retry"), also while the first copy
    works: it is still this one, stored twice and part of two runs."""
    number: int
    conversation_id: str = ""
    messages: list[int] = field(default_factory=list)                # what it is stored as
    runs: dict[int, asyncio.Task | None] = field(default_factory=dict)          # those it is part of, and the stop of each
    began: set[int] = field(default_factory=set)                     # and it began these; the others it joined
    begins: bool = False                                             # it no longer waits: it becomes part of a run
    unsaid: bool = False                                             # he took it back
    known: asyncio.Event = field(default_factory=asyncio.Event)      # a run of it


#: Every sentence of the calls since the server started, also one he took back before it came (the window's connection was
#: down). Not the call's: it may be stored, or come, when he has hung up.
_said: dict[int, Sentence] = {}
_at_work: set[asyncio.Task] = set()


def waits(conversation_id: str, frame: dict) -> bool:
    """He said this (a `user_message` as the window sent it), and nothing has read it yet: `frame["_his"]` leads to it from
    here on. False: he took it back before it came, so nothing ever reads it."""
    number = frame.get("sentence")
    if type(number) is not int:                                      # dictated, not said on a call
        return True
    its = _said.setdefault(number, Sentence(number))
    its.conversation_id, frame["_his"] = conversation_id, its
    return not its.unsaid


def begins(frame: dict) -> bool:
    """This message is about to become part of a run. False: he took it back while it waited, so it never does."""
    its = frame.get("_his")
    if its is not None:
        its.begins = not its.unsaid
    return its is None or its.begins


def _keep(work: Coroutine) -> asyncio.Task:
    """Goes on by itself, whatever becomes of the turn or the click it is for."""
    def done(task: asyncio.Task) -> None:
        _at_work.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.warning("voice: a sentence: %s", type(task.exception()).__name__)
    from server.services import task_service
    task = asyncio.get_running_loop().create_task(work, context=task_service.detached_context())
    _at_work.add(task)
    task.add_done_callback(done)
    return task


async def stored(its: Sentence, storing: Coroutine, run_id: int | None = None) -> int:
    """Stores a sentence he said, as part of this run or (None) of one still to come. A stop does not cut that short: it
    comes when the message is known here, so that he can take it back afterwards too."""
    from server.orchestrator import memory

    async def whole() -> int:
        message = await storing
        its.messages.append(message)
        if its.unsaid:                                               # also when the stop of its run is through already
            memory.no_longer_his(its.conversation_id, [message])
            _keep(unsaid(its))
        if run_id is not None:
            _part_of(its, run_id)
        return message
    task = asyncio.ensure_future(whole())
    _at_work.add(task)
    task.add_done_callback(_at_work.discard)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.wait({task})
        if not task.cancelled() and task.exception() is not None:
            logger.warning("voice: a sentence was not stored: %s", type(task.exception()).__name__)
        raise


def began(its: Sentence, run_id: int) -> None:
    """The run that this sentence is the message of."""
    its.began.add(run_id)
    _part_of(its, run_id)


def _part_of(its: Sentence, run_id: int) -> None:
    its.runs.setdefault(run_id, None)
    its.known.set()
    if its.unsaid:
        _stop(its, run_id)


def beginning(run_id: int | None) -> Sentence | None:
    """The sentence of a call that began this run."""
    return next((s for s in reversed(_said.values()) if run_id in s.began), None)


def said_in(message_id: int | None, run_id: int | None = None) -> int | None:
    """This message if it was said on a call, or else the message of a sentence that is part of this run."""
    said = [s for s in _said.values() if s.messages and not s.unsaid]
    if any(message_id in s.messages for s in said):
        return message_id
    return next((s.messages[-1] for s in said if run_id in s.runs), None)


async def misheard(number: int) -> Sentence:
    """He takes this sentence back. It then has the runs it became part of, or none when it only waited or has not even
    come, and then it never becomes part of one. When that is just happening and takes longer than the click waits, it is
    taken back as soon as it has; so is a copy of it that is only becoming part of one while another already is."""
    from server.orchestrator import memory
    its = _said.setdefault(number, Sentence(number))
    its.unsaid = True
    memory.no_longer_his(its.conversation_id, its.messages)
    if its.begins:
        with contextlib.suppress(TimeoutError):
            await within(its.known.wait(), _KNOWN_S)
    return its


async def unsaid(its: Sentence) -> None:
    """Its messages are marked. Once the work has stopped the window has no button for another try, so this waits for a busy
    database itself; until it is through, `memory.not_taken_back` goes by the click."""
    from sqlalchemy.exc import OperationalError

    from server.orchestrator import memory
    for message in its.messages:
        for left in reversed(range(_TRIES)):
            try:
                await memory.unsaid(its.conversation_id, message)
                break
            except OperationalError:
                if not left:
                    raise
                await asyncio.sleep(_AGAIN_S)


def _stop(its: Sentence, run_id: int) -> asyncio.Task:
    """The one stop of this run of it, for every click, so that none cuts another's cleanup short; a new one when the last did
    not go through. True when something of the run still worked."""
    stop = its.runs[run_id]
    if stop is None or stop.done() and (stop.cancelled() or stop.exception() is not None):
        async def back() -> bool:
            from server.db import session as db_session
            async with db_session.AsyncSessionLocal() as db:
                return await take_back(db, run_id, its)
        stop = its.runs[run_id] = _keep(back())
    return stop


async def taken_back(its: Sentence) -> bool:
    """Every run it is part of is stopped, whatever becomes of the click. True when something of one still worked."""
    return any(await asyncio.shield(asyncio.gather(*[_stop(its, run_id) for run_id in its.runs])))


async def stop_first(run_id: int | None) -> None:
    """Before this run sends a request, or takes in one more message: when he took back a sentence of it, the stop comes here."""
    if stops := {stop for s in _said.values() if (stop := s.runs.get(run_id)) is not None}:
        await asyncio.wait(stops)


async def take_back(db, run_id: int, its: Sentence | None = None) -> bool:
    """Stops this run if it still works, and what it started that still does; nothing else of its conversation. False when
    none of it works. The look at the run and its stop are one step, with no await between. `its`: the sentence that became
    part of it is no longer his (`memory.unsaid`), and first, since what waits for the stop reads the history."""
    from server.services import browser_reader, run_registry, sub_sessions, task_service
    marked = None
    if its is not None:
        marked = asyncio.ensure_future(unsaid(its))
        await asyncio.wait({marked}, timeout=0.5)
    try:
        live = run_registry.cancel(run_id)
        task_id = task_service.task_for_run(run_id)
        its_work = await sub_sessions.stop_started_by(db, run_id)
    finally:
        if marked is not None:
            await marked
    if task_id is not None and (live or its_work):
        await browser_reader.cancel_task(task_id)
    return live or its_work


def card_waits(conversation_id: str | None, waits: bool = True) -> None:
    """A card waits for him, or none does any more."""
    _with_call(conversation_id, lambda call: call.app_line("voice_waiting") if waits else call.answered("voice_waiting"))
