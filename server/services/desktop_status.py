"""What the desktop shell needs while its window is hidden (0.1.41).

The shell keeps the backend running after the window closes, shows a menu-bar
status, holds a sleep assertion while work is in flight and posts native
notifications. It learns all of that from this module, through one narrow,
authenticated loopback endpoint (`GET /api/v1/desktop/status`).

In-process state only: counts of work in flight and of confirmation cards that
are waiting, plus a short ring of notification events. Nothing here is
persisted but that a notification was raised, by its id (`app_events`); after a
restart the only thing to notify about is a job the restart cut short
(`background_jobs.report_interrupted`). Events carry IDs
and an outcome, never message text, file content or source quotes — a
notification can be read on a locked screen.
"""
from __future__ import annotations

import contextvars
import logging
import itertools
import threading
import re
import time
from collections import deque
from contextlib import contextmanager
from pathlib import PurePosixPath
from typing import Callable, Iterator
from urllib.parse import urlsplit

from server.services import app_events

# lesson_learned (0.1.52 S5): quiet — the island counts it ("+1 practice"); no notification.
KINDS = frozenset({"turn_finished", "approval_needed", "scheduled_finished", "scheduled_paused",
                   "lesson_learned"})
OUTCOMES = frozenset({"ok", "error", "needs_review", "cancelled"})
# Why a scheduled_paused happened, when it is not the failures in a row: a code, never text (SUB5a: the task's
# conversation was deleted; the Mac words it as the Scheduled page does and opens the task there).
REASONS = frozenset({"conversation_deleted"})
#: The events the shell makes a notification of, as its own list has them (`notification`, desktop/src-tauri/src/resident.rs;
#: a test keeps the two in step): these, and every approval_needed and scheduled_paused.
NOTIFIED = frozenset({("turn_finished", "ok"), ("turn_finished", "error"), ("turn_finished", "needs_review"),
                      ("scheduled_finished", "ok"), ("scheduled_finished", "error")})
MAX_EVENTS = 100

logger = logging.getLogger(__name__)
_lock = threading.Lock()
_events: deque[dict] = deque(maxlen=MAX_EVENTS)
# From the time, so an id is never given twice: a notification clicked after a restart is still the one that was raised.
_event_ids = itertools.count(int(time.time() * 1000))
_tokens = itertools.count(1)
_working: dict[int, str | None] = {}
_awaiting: dict[int, str | None] = {}

# Island (0.1.51 I1): what each run in flight is doing, and a title/summary per
# event. Kept APART from `_events`, which the status endpoint serves for
# notifications that can be read on a locked screen: those stay contentless.
# The island feed (an authenticated endpoint the on-screen island reads) is the
# only reader of these. Steps are minimal on purpose: a tool and a short target
# (a host, a file name, the start of a query or command), never full arguments.
_activity: dict[int, dict] = {}
# activity id -> {key: callback} to run when that work ends (`when_work_ends`).
_on_end: dict[int, dict[str, Callable[[], None]]] = {}
_details: dict[int, dict] = {}
_current: contextvars.ContextVar[dict | None] = contextvars.ContextVar("desktop_activity", default=None)
KINDS_OF_WORK = frozenset({"turn", "job", "scheduled"})
TARGET_CHARS = 40
TITLE_CHARS = 120
SUMMARY_CHARS = 160
PLAN_ITEM_CHARS = 60


_FENCE = re.compile(r"^\s*(`{3,}|~{3,}).*$", re.MULTILINE)
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_LINE_MARK = re.compile(r"^\s*(?:#{1,6}\s+|>\s?|[-*+]\s+|\d{1,3}[.)]\s+)", re.MULTILINE)
_EMPHASIS = re.compile(r"(\*{1,3}|__)(?=\S)(.+?)(?<=\S)\1")


def _plain(text: str) -> str:
    """0.1.59: the island shows plain text — a job's answer is Markdown, and it showed
    `**Copied 9 invoice PDFs**` with its asterisks and backticks. Single underscores stay
    (file names), so does everything that is not markup."""
    text = _FENCE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _LINE_MARK.sub("", text)
    text = _EMPHASIS.sub(r"\2", text)
    return text.replace("`", "")


def _clip(text, limit: int) -> str | None:
    if not isinstance(text, str):
        return None
    one_line = " ".join(_plain(text).split()).encode("utf-8", "replace").decode()     # no half of a character pair
    return (one_line[: limit - 1] + "…" if len(one_line) > limit else one_line) or None


def push(kind: str, *, conversation_id: str | None = None, outcome: str | None = None,
         task_id: int | None = None, title: str | None = None, summary: str | None = None,
         work: str | None = None, reason: str | None = None, glance: int | None = None,
         due: str | None = None, late: bool = False) -> dict:
    """`title`/`summary`/`work` reach the island feed only, never the status
    endpoint. `work` says which kind of run finished (KINDS_OF_WORK) where the
    event kind alone cannot: a chat turn and a background job both end in
    turn_finished, and the island treats them differently. `reason` (REASONS) is
    in the event only when given, and so is `glance` (INB9-a: how many 👀 a job's
    acceptance sheet left for the user, a count only). `due` and `late`: a
    one-time task's own due run, its time on this Mac's clock ("15:30", or
    "2026-12-31 15:30" on another day) and whether it ran late; the shell words
    its notification with them."""
    if kind not in KINDS:
        raise ValueError(f"unknown desktop event kind: {kind}")
    if outcome is not None and outcome not in OUTCOMES:
        raise ValueError(f"unknown desktop event outcome: {outcome}")
    if work is not None and work not in KINDS_OF_WORK:
        raise ValueError(f"unknown kind of work: {work}")
    if reason is not None and reason not in REASONS:
        raise ValueError(f"unknown desktop event reason: {reason}")
    with _lock:
        event = {"id": next(_event_ids), "kind": kind, "conversation_id": conversation_id,
                 "outcome": outcome, "task_id": task_id, "at": int(time.time())}
        if reason is not None:
            event["reason"] = reason
        if glance:
            event["glance"] = int(glance)
        if due:
            event |= {"due": due, "late": late}
        _events.append(event)
        if title or summary or work:
            _details[event["id"]] = {"title": _clip(title, TITLE_CHARS), "summary": _clip(summary, SUMMARY_CHARS),
                                     "work": work}
        oldest = _events[0]["id"]
        for stale in [i for i in _details if i < oldest]:
            del _details[stale]
    if kind in ("approval_needed", "scheduled_paused") or (kind, outcome) in NOTIFIED:
        app_events.note("note_raised", word=kind, ref=str(event["id"]), conversation_id=conversation_id)
    return event


_early: list[tuple[str, dict]] = []
_polled = False


def push_from_the_start(kind: str, **more) -> None:
    """`push` for what a start finds. The shell takes everything it reads in its first poll for history (`fresh_events`,
    resident.rs), so until that poll was answered it waits here."""
    with _lock:
        if not _polled:
            _early.append((kind, more))
            return
    push(kind, **more)


def polled() -> None:
    """The shell's poll was read."""
    global _polled
    with _lock:
        _polled, early = True, [*_early]
        _early.clear()
    for kind, more in early:
        push(kind, **more)


def forget_jobs(conversation_id: str | None) -> None:
    """A run here was erased: its jobs' titles, which can be a tool's text, and the notes that name them leave the island's list."""
    with _lock:
        for event in _events:
            told = _details.get(event["id"])
            if told and told["work"] == "job" and event["conversation_id"] == conversation_id:
                told["title"] = told["summary"] = None


@contextmanager
def working(conversation_id: str | None = None, *, title: str | None = None,
            kind: str = "turn", job_id: str | None = None) -> Iterator[None]:
    """Mark work in flight for as long as the block runs, however it exits.
    The activity (title, latest step, plan) is reachable from inside the block
    through a context variable, so the tool loop can report steps without
    being handed anything."""
    if kind not in KINDS_OF_WORK:
        raise ValueError(f"unknown kind of work: {kind}")
    with _lock:
        token = next(_tokens)
        _working[token] = conversation_id
        activity = {"id": token, "conversation_id": conversation_id, "kind": kind,
                    "title": _clip(title, TITLE_CHARS), "started_at": int(time.time()),
                    "step": None, "plan": None, "thumb": None,
                    # 0.1.55: lets the island's Stop end this job (POST /background-jobs/{id}/stop).
                    "job_id": job_id}
        _activity[token] = activity
    reset = _current.set(activity)
    try:
        yield
    finally:
        _current.reset(reset)
        with _lock:
            _working.pop(token, None)
            _activity.pop(token, None)
            callbacks = list(_on_end.pop(token, {}).values())
        for callback in callbacks:            # outside the lock; one's error never stops the rest
            try:
                callback()
            except Exception:  # noqa: BLE001 — the work's own exit must not depend on a callback
                logger.warning("desktop_status: a when_work_ends callback failed", exc_info=True)


def when_work_ends(callback: Callable[[], None], *, key: str | None = None) -> bool:
    """Run `callback` when the work in flight (this chat turn or background job) ends, however it
    ends: normally, with an error, or cancelled. One callback per `key` (a later one replaces it).
    Hands v2 §15 A18: a visit to another desktop comes back when the work that went there ends.
    False outside any work (nothing to attach to)."""
    activity = _current.get()
    if activity is None:
        return False
    with _lock:
        if activity["id"] not in _activity:
            return False
        _on_end.setdefault(activity["id"], {})[key or f"callback-{id(callback)}"] = callback
    return True


def step_target(tool: str, args: dict) -> str | None:
    """The one short thing a person needs to recognise a step: a host, a file
    name, or the start of a query or command. Never the full arguments."""
    if not isinstance(args, dict):
        return None
    if tool in ("web_extract", "browser_open"):
        try:
            host = urlsplit(str(args.get("url") or "")).hostname or ""
        except ValueError:                  # not an address: the tool says so, and this line never quotes it
            return None
        return host[4:] if host.startswith("www.") else (host or None)
    if tool in ("read_file", "write_file", "edit_file", "list_dir"):
        path = args.get("path")
        return PurePosixPath(path).name or None if isinstance(path, str) else None
    if tool == "move_to_trash" and isinstance(args.get("paths"), list):
        return _clip(" · ".join(PurePosixPath(str(path)).name for path in args["paths"]), TARGET_CHARS) or None
    if tool == "web_search":
        return _clip(args.get("query") or args.get("q"), TARGET_CHARS)
    if tool == "run_command":
        return _clip(args.get("command"), TARGET_CHARS)
    if tool == "desktop_access":             # Hands v2 P2-4: the apps asked for in one card
        apps = args.get("apps") if isinstance(args.get("apps"), list) else []
        return _clip(" · ".join(str(x) for x in apps if x), TARGET_CHARS) or None
    if tool.startswith("desktop_"):           # 0.1.53 Hands: the app and the element, never typed text
        thing = args.get("element") or args.get("keys") or ""
        return _clip(" · ".join(str(x) for x in (args.get("app"), thing) if x), TARGET_CHARS)
    return None


def note_step(tool: str, args: dict) -> None:
    """The run in flight just started a tool call. No-op outside `working`."""
    activity = _current.get()
    if activity is None or not isinstance(tool, str):
        return
    with _lock:
        activity["step"] = {"tool": tool, "target": step_target(tool, args), "at": int(time.time())}


THUMB_EDGE = 240         # px: the island's thumbnail of the window being worked on (§6.6)


def _thumbnail(data_b64: str) -> str | None:
    """A small JPEG (base64) of a Hands screenshot, for the island. Never written anywhere."""
    import base64
    import io
    try:
        from PIL import Image
        with Image.open(io.BytesIO(base64.b64decode(data_b64))) as image:
            image = image.convert("RGB")
            image.thumbnail((THUMB_EDGE, THUMB_EDGE))
            out = io.BytesIO()
            image.save(out, format="JPEG", quality=70)
        return base64.b64encode(out.getvalue()).decode()
    except Exception:  # noqa: BLE001 — a thumbnail must never stop a look
        return None


def note_thumb(data_b64: str) -> None:
    """Hands v2 §6.6: the window the run in flight just looked at, small, for the island.
    No-op outside `working`."""
    activity = _current.get()
    if activity is None or not isinstance(data_b64, str):
        return
    thumb = _thumbnail(data_b64)
    with _lock:
        activity["thumb"] = thumb


def note_plan(items: list[dict]) -> None:
    """The run in flight changed its plan (update_plan). No-op outside `working`.
    The island shows the checklist itself, so items keep their status."""
    activity = _current.get()
    if activity is None:
        return
    kept = [{"text": _clip(i.get("text"), PLAN_ITEM_CHARS), "status": i.get("status")} for i in items]
    with _lock:
        activity["plan"] = {"items": kept,
                            "done": sum(1 for i in kept if i["status"] == "done"), "total": len(kept)}


@contextmanager
def awaiting_approval(conversation_id: str | None) -> Iterator[None]:
    """A confirmation card was SENT and is waiting for the user. Entered only
    after the card goes out, so an auto-approved action never notifies."""
    with _lock:
        token = next(_tokens)
        _awaiting[token] = conversation_id
    push("approval_needed", conversation_id=conversation_id)
    from server.services import voice
    try:
        voice.card_waits(conversation_id)
        yield
    finally:
        with _lock:
            _awaiting.pop(token, None)
            waits = conversation_id in _awaiting.values()
        if not waits:
            voice.card_waits(conversation_id, False)


def snapshot(after: int = 0) -> dict:
    """Counts plus the events newer than `after`. `cursor` is the newest event
    id, so a client that starts with after=0 can skip history by adopting it."""
    with _lock:
        events = [dict(e) for e in _events if e["id"] > after]
        cursor = _events[-1]["id"] if _events else 0
        return {"cursor": cursor, "working": len(_working), "awaiting": len(_awaiting),
                "events": events}


def awaiting_count(*, excluding: str | None = None) -> int:
    """Cards waiting now, leaving out the ones in conversation `excluding` (the phone's count leaves out the retired
    pocket, Q1 #4: a card there is answered on the Mac only). A card with no conversation still counts."""
    with _lock:
        return sum(1 for conversation in _awaiting.values() if excluding is None or conversation != excluding)


def island_feed(after: int = 0) -> dict:
    """What the on-screen island shows: work in flight with its latest step and
    plan, cards waiting, and recent events with their title and summary."""
    with _lock:
        active = sorted(({**a, "step": dict(a["step"]) if a["step"] else None,
                          "plan": dict(a["plan"]) if a["plan"] else None} for a in _activity.values()),
                        key=lambda a: a["started_at"])
        events = [{**e, **_details.get(e["id"], {"title": None, "summary": None, "work": None})}
                  for e in _events if e["id"] > after]
        cursor = _events[-1]["id"] if _events else 0
        return {"cursor": cursor, "awaiting": len(_awaiting),
                "awaiting_conversations": sorted({c for c in _awaiting.values() if c}),
                "active": active, "events": events}


def conversations_in_view(feed: dict) -> set[str]:
    """Every conversation an island feed or a status snapshot names, and every one with work in flight."""
    with _lock:
        working = set(_working.values())
    return {cid for cid in (*working, *feed.get("awaiting_conversations", ()),
                            *(a.get("conversation_id") for a in feed.get("active", ())),
                            *(e.get("conversation_id") for e in feed.get("events", ()))) if cid}


def under_commanders(feed: dict, tops: dict[str, str], names: dict[str, str] | None = None) -> dict:
    """SUB5b: an island feed or a status snapshot with each sub-session's work counted as its commander's (`tops`: a
    sub-session -> the top of its chain, the conversation the Mac lists it under). Its events and cards name the
    commander; its work in flight is one entry for the commander, named by it (`names`), and none when the commander
    has work of its own; `working` counts it so too. SUB5: that entry's Stop stops every sub-session under the
    commander, at any depth, also while the commander is idle: its `job_id` names them all (`sub_sessions.STOP_ALL`),
    which POST /background-jobs/{id}/stop reads. A sub-session's own job ends are no event at all
    (background_jobs._report): the commander's summary reports once. SIDE-1: a side chat's turn is listed as its
    parent's too, but stays an entry of its own, with no Stop for the parent's sub-sessions: they aren't what it runs.
    Only there: one whose parent can't be named (deleted, #910 review: its tombstone names none) shows nowhere, since
    the window lists no side chat (`commanders` names every side chat in view, such a one as itself)."""
    if not tops:
        return feed
    from server.services.phone_ids import SIDE_PREFIX
    from server.services.sub_sessions import STOP_ALL

    def nowhere(cid) -> bool:
        return str(cid).startswith(SIDE_PREFIX) and tops.get(cid, cid) == cid
    out = {**feed, "events": [{**e, "conversation_id": tops.get(e.get("conversation_id"), e.get("conversation_id"))}
                              for e in feed.get("events", ()) if not nowhere(e.get("conversation_id"))]}
    if "awaiting_conversations" in feed:
        out["awaiting_conversations"] = sorted({tops.get(cid, cid) for cid in feed["awaiting_conversations"]})
    if "active" in feed:
        own = {a.get("conversation_id") for a in feed["active"] if a.get("conversation_id") not in tops}
        active, folded = [], set()
        for activity in feed["active"]:
            top = tops.get(activity.get("conversation_id"))
            if top is None:
                active.append(activity)
            elif str(activity.get("conversation_id")).startswith(SIDE_PREFIX):
                if not nowhere(activity.get("conversation_id")):
                    active.append({**activity, "conversation_id": top})
            elif top not in own and top not in folded:
                folded.add(top)
                active.append({**activity, "conversation_id": top, "title": _clip((names or {}).get(top), TITLE_CHARS),
                               "job_id": f"{STOP_ALL}{top}"})
        out["active"] = active
    if "working" in feed:
        with _lock:
            working = list(_working.values())
        own_work = [cid for cid in working if cid not in tops]
        out["working"] = len(own_work) + len({tops[cid] for cid in working if cid in tops} - set(own_work))
    return out


def _reset_for_tests() -> None:
    global _event_ids
    with _lock:
        _events.clear()
        _working.clear()
        _awaiting.clear()
        _activity.clear()
        _details.clear()
        _event_ids = itertools.count(1)
