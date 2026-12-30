"""Confirmation cards for background work (0.1.42).

A foreground turn asks for confirmation by owning its WebSocket's receive loop
(`server/ws/arslan.py`). Background work cannot: it outlives the turn and may
run while no window is open. Here a card is broadcast to every attached tab,
recorded as pending, and answered by `call_id` from whichever socket receives
the reply. Unanswered cards expire after 30 minutes (0.1.61): expired is never
declined — the model is told nobody answered. A reconnecting tab gets the
still-pending cards again.

The same registry carries the cards of a turn the iPhone started (mobile bridge):
those are shown on the phone and in every Mac window on the conversation, and the
first answer from either decides (`open_card` / `close_card`). Every shared card
ends with a `card_resolved` broadcast, so the copies nobody answered close.

An answer carries a scope, one of the choices its card offered (the phone and the
island give only the first), and on No the user's note (0.1.61 §A4). Identical
requests in one conversation (the same `dedupe` key) share one card; it closes when
its last waiter is done, and nobody waits on it past the expiry it shows.

A background job asks like a window (0.1.61, `BroadcastAsker`): the same choices, and
the grants and rules of its conversation, through `permissions.decide` — leaving the
sandbox and another machine too (S4a).
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field

from server.services import desktop_status, run_registry
from server.services.command_confirm import Confirmations
from server.ws import protocol
from arslan.aio import within

TIMEOUT_S = 1800                   # 30 minutes (0.1.61 §A4)
#: Where an answer may come from, besides a Mac window ("mac").
SOURCES = ("phone", "inbox", "island")
#: An answer that names a source Arslan doesn't know.
UNKNOWN_SOURCE = "unknown"
#: Sources that answer a card this once only: their yes takes the card's first choice and never
#: remembers (0.1.61 §A4: "a phone never grants always"; the island answers Once or No).
FIRST_CHOICE_ONLY = ("phone", "island")
#: How the last card this task waited on ended: "approved", "declined", or "expired" (nobody
#: answered in time). A tool result must not tell the model the user said no when nobody did.
LAST_OUTCOME: ContextVar[str | None] = ContextVar("approvals_last_outcome", default=None)
#: S2a-1: who answered the last card this task waited on ("mac" for the asking window, or a
#: SOURCES entry), None when nobody did. Only the asking window's own click unlocks a bare run (U11).
LAST_ANSWERED_BY: ContextVar[str | None] = ContextVar("approvals_last_answered_by", default=None)


def unanswered() -> dict:
    """What a declined step's result adds when nobody answered its card: the code MCP and Arslan Hands use for it. The
    step's row then says it didn't run, not that it was refused."""
    return {"code": "no_answer"} if LAST_OUTCOME.get() == "expired" else {}


ANSWERS = {
    "confirm_workspace_write": True, "cancel_workspace_write": False,
    "confirm_schedule": True, "cancel_schedule": False,
    "confirm_run_command": True, "cancel_run_command": False,
    "confirm_action": True, "cancel_action": False,   # 0.1.45 browser / Mac actions
    "confirm_capability": True, "cancel_capability": False,   # 0.1.57 install and retry
}
#: Kinds approved only in the Arslan window that asked (never the Inbox, the phone or the
#: island): the card may carry a key typed on it, and installing code wants the whole card (as does saving
#: a skill's whole text, v0.1.64 CAP2a).
WINDOW_ONLY = {"propose_capability"}
#: The permission kinds whose card is answered only where its whole card is shown, whatever type of frame carries it (0.1.57: installing
#: code wants the whole card). The web names the same kinds (`WINDOW_ONLY_KINDS`, askParts.tsx); tests/server/test_card_kinds.py keeps them equal.
WINDOW_ONLY_KINDS = frozenset({"capability"})


def window_only(frame: dict) -> bool:
    """Whether this card is answered only by the asking window (0.1.61 §A4, PR 2b final review M6): the capability proposal, or any card
    that carries the `capability` permission kind (a `propose_action` frame rides it), or a bare run. The phone shows a capability card view-only
    (CAP11, `phone_can_approve`) and the island refuses it;
    a yes from the phone is swallowed and a yes from the Inbox or the island is "open in Arslan". Saying no is allowed from anywhere.
    #1333: the phone and the island also refuse a yes on a card they don't show whole (`_phone_shows_whole`, in
    `phone_can_approve` and `island_may_answer`), and the Inbox, which shows no card of its own since INB5b, refuses
    every yes (`answer`, `answer_by_id`)."""
    return capability_card(frame) or _runs_bare(frame)


#: #1333 (max review P1): whether the phone may approve a command card that passes the whole-card check. Known gap: the
#: shipped iPhone app doesn't yet show that line wherever its Allow is live (arslan-ios ApprovalSheet: the list card's
#: inline Approve never shows `target`; the sheet cuts it at 4 lines while Approve is live), so the rule is not yet met
#: on the phone for commands. The owner kept it True (2026-12-14: that build is in App Store review, and its behaviour
#: is not changed underneath it); the fix is in the iOS app, after which nothing changes here. False makes every command
#: card view-only on the phone (it can still say no; the island is not affected), for an iOS build that regresses.
PHONE_SHOWS_WHOLE_COMMAND = True
#: The longest `target` line the Bridge sends the phone (FrameMapper.swift: `.prefix(300)`); past it the phone's line is
#: cut. tests/server/test_phone_whole_card.py reads the Swift and keeps the two equal.
PHONE_TARGET_MAX = 300
#: A card's line on the phone, by card type: the frame key the Bridge reads into `target` (FrameMapper.phoneMessages).
#: A command card reads `pretty`, else `command`. The other types' lines (a write's path, a schedule's cadence, an action's
#: target) are listed for `phone_target`, but no line of theirs is what runs (`_phone_shows_whole`).
_PHONE_TARGET_KEYS = {"propose_run_command": ("pretty", "command"), "propose_workspace_write": ("path",),
                      "propose_schedule": ("when",), "propose_action": ("target",)}


def phone_target(frame: dict) -> str:
    """The text the Bridge puts in the phone card's `target`, before its 300-character cut: the type's own frame key (the
    first one that is a string, as Swift's `as? String ??` reads them), with U+001E (several apps' ids) as ", "."""
    for key in _PHONE_TARGET_KEYS.get(str(frame.get("type")), ()):
        value = frame.get(key)
        if isinstance(value, str):
            return value.replace("\x1e", ", ")
    return ""


#: Bidi classes that reorder a line: right-to-left letters, Arabic digits (AN: `cat ١ > ٢` shows as `cat ٢ < ١`), and
#: every embedding, override and isolate (#1333 review 4, delta review 1). European digits (EN) other than ASCII's are
#: refused in `_whole_line` too: with R and AL refused they resolve left-to-right (UAX #9 W7), but nothing real needs them.
_BIDI_MOVES = frozenset({"R", "AL", "AN", "RLE", "RLO", "LRE", "LRO", "PDF", "RLI", "LRI", "FSI", "PDI"})
#: Characters that read as a shell's quote or comment sign but aren't one (#1333 delta review 2): curly and low quotes,
#: primes, the modifier apostrophe, fullwidth and small quote and number signs, the music sharp.
_LOOKALIKE = frozenset({*range(0x2018, 0x2020), *range(0x2032, 0x2038), 0x02BC, 0x02B9, 0x02BA, 0x00B4, 0xFF02, 0xFF07,
                        0xFF03, 0xFE5F, 0x266F, 0x275B, 0x275C, 0x275D, 0x275E, 0x301D, 0x301E, 0x301F})
#: Combining marks one character may carry before the line is refused (a stack can cover the characters around it).
_MARKS_MAX = 2
#: Characters that show as nothing, or change how the one before them shows, outside the categories `_whole_line`
#: refuses: Hangul fillers, the Braille blank, the combining grapheme joiner, Khmer's inherent vowels, Mongolian's
#: free variation selectors and vowel separator, and the variation selectors.
_INVISIBLE = frozenset({0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800, 0x034F, 0x17B4, 0x17B5, *range(0x180B, 0x1810),
                        *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)})


def _whole_line(text: str, limit: int) -> bool:
    """Whether the phone's line shows `text` whole and as written: at most `limit` characters (code points, never fewer
    than the Swift grapheme count, so it never passes a line the Bridge cuts), and no character a line drops, moves or
    hides: a control, format, private-use, surrogate or unassigned one (a newline, a tab, an escape, a bidi or
    zero-width mark), a line or paragraph separator, one that reorders the line (`_BIDI_MOVES`: Hebrew and Arabic
    letters and digits too; a non-ASCII European digit), one that shows as nothing (`_INVISIBLE`), one that reads as a
    quote or comment sign but isn't (`_LOOKALIKE`), or more than `_MARKS_MAX` combining marks on one character."""
    import unicodedata
    marks = 0
    for ch in text:
        category, bidi = unicodedata.category(ch), unicodedata.bidirectional(ch)
        marks = marks + 1 if category in ("Mn", "Me") else 0
        if (category[0] == "C" or category in ("Zl", "Zp") or bidi in _BIDI_MOVES
                or (bidi == "EN" and not "0" <= ch <= "9") or ord(ch) in _INVISIBLE or ord(ch) in _LOOKALIKE
                or marks > _MARKS_MAX):
            return False
    return len(text) <= limit


def _island_line(text: str) -> bool:
    """Whether the island's one command line shows `text` whole: printable ASCII only (0x20-0x7E; any other
    character's width in the island's font is not known here, and one wide glyph can push the tail past the
    ellipsis, #1333 review 2) and at most ISLAND_LINE_MAX columns."""
    return len(text) <= ISLAND_LINE_MAX and all(" " <= ch <= "~" for ch in text)


def _runs_line(frame: dict) -> str | None:
    """A command card's line as it runs (`terminal_policy.as_shell`, the string the tool loop executes), or None for any
    other card."""
    if frame.get("type") != "propose_run_command":
        return None
    from server.services import terminal_policy
    return terminal_policy.as_shell(frame.get("command"), frame.get("argv"))


def _phone_shows_whole(frame: dict) -> bool:
    """#1333, the owner's rule (2026-12-13): what a card shows is exactly what is done, and a surface that doesn't show
    all of it may only view it. The phone gets a card's `action` heading and its `target` line (cut at
    PHONE_TARGET_MAX) and nothing of `reason` or `summary`. So the phone shows a card whole only when:
    its target line fits and has no character the line would drop or hide (`_whole_line`); for a command card, that line
    is the string that runs (`pretty` joins `argv` with spaces, the executor quotes them: `rm a b` would run as
    `rm 'a b'`); and the Mac card carries no line the phone never gets that changes what Allow agrees to (`_window_lines`).

    Only a command card can pass (the owner's decision, 2026-12-13). Every other card's phone line is not what runs: a
    write's path without its content (the frame doesn't carry it), a schedule's cadence without the prompt it runs, an
    action card's target (a folder, an app, a site, a Shortcut, an MCP tool) without the steps or script the grant lets
    run; a capability card is window-only anyway. So those are view-only on the phone, and a type this doesn't know is
    too (fails closed)."""
    runs = _runs_line(frame)
    if runs is None:
        return False
    target = phone_target(frame)
    # Exactly the string that runs: `as_shell` strips the command, and a stripped NBSP or U+3000 would still show.
    return _whole_line(target, PHONE_TARGET_MAX) and target == runs and not _window_lines(frame, runs)


def _window_lines(frame: dict, shell: str) -> bool:
    """Whether a command card carries lines only the Mac card shows (in `summary.touches` and `reason`, which the Bridge
    doesn't send), decided by `command_confirm`'s own deciders so the two can't drift: a publish, deploy or secret-write
    consequence or a LaunchAgent (`command_confirm.consequence_line`, which `with_consequence` puts on the card; the
    run-later targets as the gate reads them, `terminal_policy.run_later_targets`, a superset of what the card names),
    a push's destination and CI files (`command_confirm.lists_push`, `_with_ci`), the folders a yes opens (`write_also`), or a delete (`_delete_keys`'s
    `delete_mode`). A remote card carries none of them.
    Stricter than a phone that shows only the command line (Claude Code's remote approval), each for a named risk:
    where code is pushed and what CI it starts, what gets published or keeps starting at login, are what Allow does
    beyond the command's words; and a delete's entries never reach the phone, while the iPhone app labels a delete
    "recoverable from Trash" even when the Mac card says it is permanent."""
    from server.services import command_confirm, terminal_policy
    rules = list(frame.get("rules") or ())
    remote = frame.get("remote_host") or None
    return bool(frame.get("delete_mode") or frame.get("write_also") or command_confirm.lists_push(rules, remote)
                or command_confirm.consequence_line(shell, rules, remote_host=remote,
                                                    run_later=terminal_policy.run_later_targets(shell),
                                                    opens=terminal_policy.protected_writes(shell, card_folder(frame))[0]))


def capability_card(frame: dict) -> bool:
    """The capability proposal, or any card carrying the `capability` permission kind (window-only, `window_only`)."""
    perm_kind = frame.get("perm_kind")
    return frame.get("type") in WINDOW_ONLY or (isinstance(perm_kind, str) and perm_kind in WINDOW_ONLY_KINDS)


def phone_can_approve(frame: dict) -> bool:
    """CAP11 (v0.1.64): whether a phone yes counts on this card, as the Mac says it in the card's `phone_can_approve`
    (set on every card `open_card` registers; the Bridge sends it to the phone, spec §5.13). Not on a window-only card,
    so false for every capability card in v0.1.64 (step b, the Mac-side opening, is deferred), and for a card the phone
    can't show whole (#1333: a command past 300 characters, on several lines, not the string that runs, or with a
    consequence only the Mac card shows; `_phone_shows_whole`). `status.high_risk_mac_only`
    folds in here once that switch exists; until then it is always false (`server/api/phone.py`), so it adds nothing.
    `answer` refuses a phone yes by the Mac's own copy of the card, never by anything the phone sends.
    #1333 review P1: and only while PHONE_SHOWS_WHOLE_COMMAND says the iPhone app shows the whole command line."""
    return not window_only(frame) and PHONE_SHOWS_WHOLE_COMMAND and _phone_shows_whole(frame)


def skips_phone(frame: dict) -> bool:
    """S2a-1b: in a turn the iPhone started, a card only a Mac window may approve skips the Bridge's socket, so the
    phone shows no Allow it can't use. CAP11: a capability card no longer does; the phone shows it view-only with a
    "don't install" decline (its `phone_can_approve` is false). Only a bare-run command card still skips it; a card the
    phone can't show whole (#1333) reaches it view-only, as a capability card does."""
    return window_only(frame) and not capability_card(frame)


#: S2a-3 step 4b: the run's working folder while `command_confirm` decides its card (`command_gate.run_folder`, the
#: gate's source). `open_card` keeps it on the card (`Pending.folder`) until the card's last waiter is done. Server-side
#: only: the frame has no folder key. The island is answered outside the run, so it reads the folder the run read.
CARD_FOLDER: ContextVar = ContextVar("card_folder", default=None)


#: The butler's records (spec 2026-12-23, 3.1): called once this ask's card is on screen, its own or the one it joined,
#: so its ledger row is there from then on (`permissions._card_row`). It only puts the write in line.
ON_OPEN: ContextVar[Callable[[], None] | None] = ContextVar("card_on_open", default=None)


def card_folder(frame: dict):
    """The folder `frame`'s command runs in, kept by its waiting card; None (the text alone) for any other frame."""
    pending = _pending.get(str(frame.get("call_id") or ""))
    return pending.folder if pending is not None else None


def _runs_bare(frame: dict) -> bool:
    """S2a-1 (U11, ⓪Plan for v0.1.63): a command card whose command, approved, runs with no sandbox at all
    (one plain osascript or `shortcuts run`, `task_service.unwrapped_once`) is approved only in the window,
    where the whole command is shown. Decided from the card's own command, so no frame field changes.
    v0.1.64 candidate: allow it from the phone once the phone's card shows the whole script."""
    if frame.get("type") != "propose_run_command" or frame.get("remote_host"):
        return False
    from server.services import task_service, terminal_policy
    # The shell line the tool loop runs (terminal_policy.as_shell, as tool_loop builds it), never the
    # card's display field: the card and the executor are judged on the same string (③Hands, #265).
    command = terminal_policy.as_shell(frame.get("command"), frame.get("argv"))
    return bool(terminal_policy.ask_rules(command, cwd=card_folder(frame)) & terminal_policy.BARE_RULES) \
        and task_service.unwrapped_once(command)


@dataclass
class Pending:
    call_id: str
    conversation_id: str
    frame: dict
    future: asyncio.Future = field(repr=False)
    opened_at: float = field(default_factory=time.time)
    #: A window's own card: never replayed into another tab, never broadcast. Only the
    #: Inbox / island answer it from outside that socket (by call_id).
    private: bool = False
    #: How many callers wait on this card: identical requests share it (0.1.61 §A4), and it
    #: is unregistered when the last of them is done with it.
    waiters: int = 1
    #: When it expires unanswered (wall clock, what the Inbox shows): set once, when it opens.
    expires_at: float = 0.0
    #: The same moment on the monotonic clock, which every waiter waits until — an identical ask
    #: that joins it later too — so the card never outlives the expiry it shows, and a step of
    #: the system clock never lengthens or ends a wait.
    deadline: float = 0.0
    #: S2a-3 step 4b: the run's working folder for a command card (`CARD_FOLDER` when it opened), for as long as the
    #: card waits. Server-side only; a card from another folder never joins it.
    folder: object = None

    def __post_init__(self) -> None:
        if not self.expires_at:
            self.expires_at = self.opened_at + TIMEOUT_S
        if not self.deadline:
            self.deadline = time.monotonic() + TIMEOUT_S

    def aged_frame(self) -> dict:
        """The card for a window that gets it after it opened, with how long it has waited (as a replayed run's events,
        `run_registry.journal_snapshots`). By the wait's own clock, which a step of the system clock doesn't move."""
        return {**self.frame, "age_ms": int((TIMEOUT_S - remaining(self)) * 1000)}


_pending: dict[str, Pending] = {}


def remaining(pending: Pending) -> float:
    """How long a waiter on this card may still wait: what is left of the card's own time, never
    a fresh `TIMEOUT_S` (PR 2b plan review: one waiting on a card it joined must not keep it open
    past the expiry it showed; when the card expires, every waiter reads it as expired together)."""
    return max(0.0, pending.deadline - time.monotonic())


def joining(conversation_id: str, frame: dict) -> Pending | None:
    """The card still waiting in this conversation that `frame` would join (the same `dedupe`
    key: an identical ask, 0.1.61 §A4), or None when it would open a card of its own."""
    key = frame.get("dedupe")
    if not key:
        return None
    for existing in _pending.values():
        if (existing.conversation_id == conversation_id and existing.frame.get("dedupe") == key
                and existing.folder == CARD_FOLDER.get()                   # #872 review B3: one card per folder
                and not existing.future.done() and remaining(existing) > 0):
            return existing                # (a card whose time is up is not joined: never shown)
    return None


def open_card(conversation_id: str, frame: dict, *, broadcast: bool = True,
              skip: Callable[[dict], None] | None = None) -> Pending:
    """Register one card so a reply from anywhere resolves `pending.future` (see
    `answer`): any socket on the conversation, the Inbox, the island (0.1.55). With
    `broadcast`, it is also sent to every socket on the conversation; a window's own
    turn sends it to its own socket instead. The caller waits and must call
    `close_card` once it is decided or given up on.

    A request identical to one still waiting in this conversation (the same `dedupe` key,
    0.1.61 §A4: parallel calls, a job and its window) opens no second card: the caller
    waits on the one already on screen, and gets that card back (with ITS call_id)."""
    if (opened := ON_OPEN.get()) is not None:
        opened()
    existing = joining(conversation_id, frame)
    if existing is not None:
        existing.waiters += 1                  # the same question, already on screen: one card
        return existing
    pending = Pending(frame["call_id"], conversation_id, frame, asyncio.get_running_loop().create_future(),
                      private=not broadcast, folder=CARD_FOLDER.get())
    _pending[pending.call_id] = pending
    # CAP11: registered first, so a command card's verdict reads the folder it runs in (`card_folder`).
    frame["phone_can_approve"] = phone_can_approve(frame)
    if broadcast:
        # `skip` (S2a-1b, see ws/arslan._ask_everywhere): one socket left out, the Bridge's.
        emit = run_registry.make_emit(conversation_id) if skip is None else run_registry.make_emit(
            conversation_id, skip=skip)
        emit(frame)
    return pending


def close_card(pending: Pending) -> dict:
    """Unregister a card once its last waiter is done and tell every socket how it ended
    (`card_resolved`, once). Returns the decision: approved, remember, scope, note, by."""
    pending.waiters -= 1
    if pending.future.done() and not pending.future.cancelled():
        decision = pending.future.result()
        outcome = "approved" if decision["approved"] else "declined"
    else:
        decision = {"approved": False, "remember": False, "scope": None, "note": "", "by": None}
        outcome = "expired"
        if pending.waiters > 0:
            return decision                    # another waiter still waits on this card
    if _pending.pop(pending.call_id, None) is not None and not pending.private:
        run_registry.make_emit(pending.conversation_id)(
            protocol.card_resolved(pending.call_id, outcome, decision["by"]))
    return decision


def narrowest(options: list[str]) -> str | None:
    """What a yes that chose nothing the card offers stands for: this time where the card offers it, else the card's
    first choice. (Under Full access an MCP server's card lists "conversation" first, `permissions.options_for`.)"""
    return "once" if "once" in options else options[0] if options else None


def answer(data: dict) -> bool:
    """Route one reply frame to a pending shared card. True if it was one.

    Only a reply of the card's own kind resolves it: a `confirm_schedule` can
    never approve a pending command card. The first reply decides; a later one
    (the other side answering too) is swallowed.

    The decision carries a scope, one of the card's `options` (0.1.61 §A4): what the reply
    chose, else the card's narrowest choice (`narrowest`), the only one the phone and the island give. A "No" carries the user's note.
    """
    call_id = data.get("call_id") if isinstance(data, dict) else None
    kind = data.get("type") if isinstance(data, dict) else None
    pending = _pending.get(call_id) if isinstance(call_id, str) else None
    if pending is None or kind not in ANSWERS or not _same_kind(kind, pending.frame["type"]):
        return False
    # The Bridge marks what the phone sends; the Inbox and the island mark theirs
    # (0.1.55); a Mac window says nothing. Any other word is no window's: its yes approves nothing, its no counts.
    source = data.get("source") or "mac"
    by = source if source in (*SOURCES, "mac") else UNKNOWN_SOURCE
    if ANSWERS[kind] and by == UNKNOWN_SOURCE:
        return True
    if ANSWERS[kind] and by == "phone" and not phone_can_approve(pending.frame):
        return True                        # swallowed (CAP11): the Mac's card says a phone yes doesn't count here
    if ANSWERS[kind] and window_only(pending.frame) and by not in ("mac", "phone"):
        return True                         # swallowed: only the asking window approves this one
    if ANSWERS[kind] and by == "inbox":
        return True                         # swallowed (#1333): no Inbox shows a card since INB5b, so none approves one
    if ANSWERS[kind] and by == "island" and not island_may_answer(pending.frame):
        return True                         # swallowed (#1333): the island's rule holds on every route, the socket too
    if not pending.future.done() and remaining(pending) > 0:      # none after the card's time
        options = [o for o in pending.frame.get("options") or [] if isinstance(o, str)]
        scope, remember = data.get("scope"), bool(data.get("remember"))
        if by in FIRST_CHOICE_ONLY:
            # Never more than once from there: no wider scope, and no "remember" either (the
            # window's legacy "don't ask again" reads it).
            scope, remember = narrowest(options), False
        elif scope not in options:
            # 0.1.61 PR 2b: the window and the Inbox send the scope the user chose; the island and the
            # phone send none and are clamped to the first choice above. A yes with none from anywhere
            # else (a tab left open from before the update, a script) gets the card's narrowest choice too: it is
            # asked again next time, never silently widened to the conversation.
            scope = narrowest(options)
        decision = {"approved": ANSWERS[kind], "remember": remember,
                    "scope": scope if ANSWERS[kind] else None,
                    "note": "" if ANSWERS[kind] else str(data.get("note") or "").strip()[:500],
                    "by": by}
        if pending.frame["type"] in WINDOW_ONLY:
            decision["extras"] = _extras(pending.frame, data) if ANSWERS[kind] else {}
        pending.future.set_result(decision)
    return True


def _extras(frame: dict, data: dict) -> dict:
    """What an approval may carry (0.1.57): values for the keys THIS card asked for, and the
    folders it offered — a subset the user kept, never one it added. Anything else is dropped.
    CAP8b: the lines of a memory import the user kept, by the ids it showed. No list keeps none."""
    if frame.get("type") != "propose_capability":
        return {}
    asked = {k.get("name") for k in frame.get("keys") or [] if isinstance(k, dict)}
    keys = {name: value.strip()[:2000] for name, value in (data.get("keys") or {}).items()
            if name in asked and isinstance(value, str) and value.strip()} if isinstance(data.get("keys"), dict) else {}
    offered = list(frame.get("folders") or [])
    kept = [f for f in data.get("folders") or [] if f in offered] if isinstance(data.get("folders"), list) else offered
    lines = {e.get("id") for e in frame.get("entries") or [] if isinstance(e, dict)}
    answer = data.get("kept") if isinstance(data.get("kept"), list) else []
    return {"keys": keys, "folders": kept, **({"kept": [i for i in answer if isinstance(i, str) and i in lines]} if lines else {})}


def _same_kind(reply: str, card: str) -> bool:
    return reply.split("_", 1)[1] == card.split("_", 1)[1]


def pending_cards(conversation_id: str) -> list[dict]:
    """Shared cards to replay into a (re)connecting socket — never a window's private one."""
    return [p.aged_frame() for p in _pending.values() if p.conversation_id == conversation_id and not p.private]


def known_ids() -> set[str]:
    return set(_pending)


def waiters(call_id: str) -> int:
    """How many callers still wait on this card (0 once it is decided or gone)."""
    pending = _pending.get(call_id)
    return pending.waiters if pending is not None and not pending.future.done() else 0


def _island_risky_rules() -> frozenset[str]:
    """S2a-2: every layer ② rule (it sends, deletes, changes the system or reaches another app) and
    `unreadable` — never_auto's command part (hard_rules, HR-0), never copied — plus the network card's kind."""
    from server.services import hard_rules
    return hard_rules.NEVER_AUTO_RULES | {"network"}
#: The permission kinds whose `propose_action` card the island answers (0.1.61 §A4: "Once (For
#: this task) or No for folder, app (look and act, merged), screen, MCP tool, schedule, site and
#: Shortcut cards"). Everything else opens Arslan: money, send, delete, a risky step in an app, a
#: takeover, leaving the sandbox, system changes, other agents' settings, new capabilities,
#: another machine — and any kind this does not know.
#: Since #1333 the island answers no `propose_action` card (it shows its target, not what the grant lets run), so
#: these are the kinds a command card may carry and still be answered there (`_ISLAND_CARD_KINDS`).
ISLAND_KINDS = frozenset({"folder", "app", "screen", "mcp_tool", "schedule", "site", "shortcut"})
#: The permission kinds a card of any type may carry and still be answerable from the island: those
#: of `ISLAND_KINDS`, and the kinds of the cards that are not a `propose_action` — a command (which
#: its own rules below then decide), a write in the workspace, a schedule.
_ISLAND_CARD_KINDS = ISLAND_KINDS | {"command", "workspace_write", "schedule"}


#: #1333: the longest command line (monospace columns) the island's ask card shows whole. The expanded island is 640 px
#: (islandMachine.EXPANDED_W); less the card's padding (36), its mascot (58) and gap (14), and the line's own padding
#: and border (22), about 510 px are left, about 68 columns of 12.5 px monospace. 56 keeps a margin for the font.
ISLAND_LINE_MAX = 56


def island_may_answer(frame: dict) -> bool:
    """0.1.55 decision 3: the island answers every card except a risky one (delete, send,
    pay, buy, transfer, submit) — those are answered in Arslan, with the whole context in
    view. Fail-closed: a kind this does not know is not answerable from the island.

    0.1.61 §A4: a card that permissions.decide shows carries its permission kind (`perm_kind`), and
    it gates every card type: one outside `_ISLAND_CARD_KINDS` is never answerable, whatever its
    type or command text says (PR 3a rides send, delete and system cards on `propose_run_command`
    frames). Past that gate only a command card is answerable, by its own rule (#1333: a write, a schedule and an
    action card are not, since none shows what runs; `_phone_shows_whole`)."""
    kind = frame.get("type")
    if window_only(frame):
        return False                       # answered in the asking window only (capability, a bare run)
    if not _phone_shows_whole(frame):
        # #1333, the owner's rule: only a command card shows what runs, and only one whose line is that string with no
        # line only the Mac card shows (the phone's rule; the island's narrower line is checked below). A write shows
        # its path, a schedule its name and cadence, an action card its target and a script's first line.
        return False
    if "perm_kind" in frame:
        perm_kind = frame["perm_kind"]
        if not (isinstance(perm_kind, str) and perm_kind in _ISLAND_CARD_KINDS):
            return False
    if kind == "propose_run_command":
        if (frame.get("remote_host") or frame.get("sandbox") == "outside" or frame.get("unsandboxed")
                or frame.get("network")):
            return False                   # another machine, outside the sandbox, or the network too (S2a-2)
        from server.services import terminal_policy
        # #1333, the owner's rule: the island shows the command as one line, cut by its width (`askLine`, island.css
        # `.code`: nowrap, ellipsis), so it answers only a line it shows whole and that is the string that runs.
        # #1333 delta review 3: the island displays `pretty`, so that is the string judged, and it must be the one that runs.
        runs, shown = _runs_line(frame), frame.get("pretty")
        if not isinstance(shown, str) or shown != runs or not _island_line(shown):
            return False
        # S2a-3 step 4b: from the run's working folder, as the gate and the card read it (`card_folder`)
        verdict = terminal_policy.assess(runs, cwd=card_folder(frame))
        # S2a-3 step 5: and the card's own rules, read where it runs (`outside-reach` only outside the sandbox)
        return (verdict.level != "forbid" and verdict.rule not in _island_risky_rules()
                and not set(frame.get("rules") or ()) & _island_risky_rules())
    return False


def all_pending() -> list[dict]:
    """Every card waiting for the user, in any conversation, oldest first (0.1.55: the
    Inbox's "现在就要你批准" and the island). `expires_at` is when it expires unanswered (never
    a refusal); `island_ok` says whether the island may answer it (see `island_may_answer`)."""
    rows = sorted(_pending.values(), key=lambda p: p.opened_at)
    # A delete card's list (`items`) stays with the windows: nobody who reads this shows it.
    return [{"call_id": p.call_id, "conversation_id": p.conversation_id,
             "frame": {k: v for k, v in p.frame.items() if k != "items"},
             "opened_at": p.opened_at, "expires_at": p.expires_at,
             "island_ok": island_may_answer(p.frame)}
            for p in rows if not p.future.done()]


class OpenInArslan(Exception):
    """A risky card was answered from the island: it is answered in Arslan only."""


def answer_by_id(call_id: str, approve: bool, *, source: str, remember: bool = False,
                 scope: str | None = None, note: str = "") -> bool:
    """Answer one pending card by id from outside a socket (Inbox, island). Same rule
    as `answer`: the reply is built from the card's own kind, so it can only ever
    confirm or cancel THAT card; its scope and note are `answer`'s too."""
    pending = _pending.get(call_id)
    if pending is None or (not pending.future.done() and remaining(pending) == 0):
        return False                            # gone, or its time is up: "answered or expired"
    if approve and (window_only(pending.frame) or source == "inbox"):
        # #1333: the Inbox shows no card of its own since INB5b (cards go back to their conversation), so a yes from
        # there (the route's default source) approves nothing it showed; a no still counts.
        raise OpenInArslan(call_id)
    if source == "island" and approve and not island_may_answer(pending.frame):
        # Enforced here, not only by hiding the buttons: the island page is a client.
        # Declining is always safe, so only an approval is refused.
        raise OpenInArslan(call_id)
    kind = pending.frame["type"].removeprefix("propose_")
    return answer({"type": f"{'confirm' if approve else 'cancel'}_{kind}", "call_id": call_id,
                   "remember": remember, "scope": scope, "note": note, "source": source})


def decline_pending(call_ids: set[str], note: str, *, source: str,
                    mine: dict[str, int] | None = None) -> int:
    """Answer these waiting cards No, with the user's words as the note — a message typed in
    the window while its card waits (spec §A4). Returns how many were answered.

    `source` is the surface that typed — "mac" for a window, "phone" for a message the phone sent
    during its turn — and every screen is told so (`card_resolved`): a card the phone answered
    must not read "answered on Mac" (PR 2b plan review). Anything else is "mac": unlike in `answer`, that gives
    nothing away, since this only declines.

    With `mine` (call_id → how many of the card's waiters are the caller's), a card someone else
    waits on too — a job that asked the identical question — is left open for them: the caller
    only stops waiting on it."""
    by = source if source in SOURCES else "mac"
    answered = 0
    for call_id in list(call_ids):
        pending = _pending.get(call_id)
        if pending is None or pending.future.done() or remaining(pending) == 0:
            continue
        if mine is not None and pending.waiters > mine.get(call_id, 0):
            continue
        pending.future.set_result({"approved": False, "remember": False, "scope": None,
                                   "note": note.strip()[:500], "by": by})
        answered += 1
    return answered


class BroadcastAsker:
    """A background job's card surface (0.1.61): every window on the conversation, the Inbox,
    the island and the phone see the card. Once one card in the job went unanswered the person
    is away: later cards do not open and wait 30 minutes each; they read as expired at once
    (seen on a device 2026-10-05: a model told "expired" asked again within two seconds).

    Such an answer is marked `"away": True` (with `"by": None`, as an expiry): permissions.decide
    records it as an expiry decided by "away", with what "Always" on the card would have stored,
    and the Inbox lists it with "Always allow" (§A4: "listed in the Inbox the same way"). Every card a
    job shows asks through decide, leaving the sandbox and another machine too (S4a)."""

    def __init__(self, conversation_id: str):
        self.conversation_id = conversation_id
        self.unanswered = False

    async def __call__(self, frame: dict) -> dict:
        _forget_decision()
        if self.unanswered:
            LAST_OUTCOME.set("expired")
            return {"approved": False, "remember": False, "scope": None, "note": "", "by": None,
                    "away": True}
        pending = open_card(self.conversation_id, frame | {"background": True})
        try:
            with _paused_clock(), desktop_status.awaiting_approval(self.conversation_id):
                await within(asyncio.shield(pending.future), timeout=remaining(pending))
        except TimeoutError:
            pass
        finally:
            decision = close_card(pending)
        if decision["by"] is None:
            self.unanswered = True
        LAST_OUTCOME.set("approved" if decision["approved"]
                         else "expired" if decision["by"] is None else "declined")
        LAST_ANSWERED_BY.set(decision["by"])
        # The card the user answered: an identical ask that joined it records that one (§A8).
        # A copy: waiters on one card share the decision dict.
        return {**decision, "call_id": pending.call_id}


class SubSessionAsker(BroadcastAsker):
    """SUB3: a sub-session's card surface is its parent's conversation (every window there, the Inbox, the island and
    the phone), marked as the sub-session's (`sub_session`: the window says "In this sub-session"). What it grants is
    decided on the sub-session's own context (its JobConfirmations), so it lands on the sub-session, and the
    parent's grants never answer for it. Its asks never join a card of the parent's own or another sub-session's: one
    answer must not decide for two conversations."""

    def __init__(self, conversation_id: str, sub_session_id: str):
        super().__init__(conversation_id)
        self.sub_session_id = sub_session_id

    async def __call__(self, frame: dict) -> dict:
        from server.services import sub_sessions
        key = frame.get("dedupe")
        with sub_sessions.waiting_on_user(self.sub_session_id):     # SUB4: its parent's summary needn't wait on it
            return await super().__call__(frame | {"sub_session": True,
                                                   "dedupe": f"sub:{self.sub_session_id}:{key}" if key else key})


class JobConfirmations(Confirmations):
    """The three confirmation callbacks the tool loop expects, for one job: the one ladder
    (`command_confirm.Confirmations`) on its `BroadcastAsker`, its ledger rows carrying the job id (§A8).
    Rule cards, the workspace write and the schedule are decided by `permissions.decide` (0.1.61): the
    window's choices, and the grants and rules of the job's conversation — a job's grants are its
    conversation's, leaving the sandbox among them (S4a). SUB3: `ask_in`, a sub-session's parent, where its cards
    are shown (`SubSessionAsker`)."""

    def __init__(self, conversation_id: str, job_id: str | None = None, ask_in: str | None = None):
        asker = SubSessionAsker(ask_in, conversation_id) if ask_in else BroadcastAsker(conversation_id)
        super().__init__(conversation_id, job_id=job_id, surface="job", asker=asker)


async def runs_unsandboxed(conversation_id: str | None = None) -> bool:
    """Whether a command run now would have no sandbox around it: the setting is off, or seatbelt cannot
    start (R4). Only marks a card for the island. v0.1.66-beta.4 (D2): a conversation's stored grant to run its
    commands outside the sandbox (S4a) no longer counts: none lets a command out any more (`permissions._ONCE_ONLY`).
    `conversation_id` is kept for the callers."""
    from server.orchestrator.command_gate import _sandbox_enabled
    from server.services import command_sandbox
    return not (await _sandbox_enabled() and command_sandbox.available())


def _command_request(shell: str, rules: list[str], frame: dict | None, *, ask_all: bool = False,
                     network: bool = False, unsandboxed: bool = False, lang: str | None = None, why: str = "", delete_mode: str = "",
                     run_later=()):
    """A command card as a permission request, by the command's layer (S2a-2):

    - layer ② or `unreadable` (it matched rules): this time only; nothing is remembered and no stored
      answer stands. The target `rules:<rule>|<rule>…` (sorted) lists every rule it matched.
    - "ask for every command": `text:<command>`, exactly that text, this time or in this conversation.
    - layer ③ outside the sandbox (switched off or unable to start): `unsandboxed:*`, this time or in
      this conversation; no "Always".

    Disjoint targets, so a command whose text reads like a rule set (`git-push`) never stands for the
    commands that match it (`git push origin main`).

    `network`: the card also asks for the network (after outside content), and its title says so. A
    click on it stands for the network this time only; a grant that answers it later does not.
    `unsandboxed`: under "ask for every command", the command would run with no sandbox around it
    (`runs_unsandboxed`), so its card is marked like layer ③'s and the island leaves it. A rules card takes it too
    when it runs outside (S2a-3 step 5's `outside-reach`: the caller says so, `Confirmations.command(outside=True)`).

    `lang` (SMART-8, the card mock the user OK'd with its iPhone board): the title is the step's plain purpose in that
    language (`card_purpose.phrase`: Arslan's `why`, else read from the command), which the phone shows as the
    approval's heading; then where it runs when that is outside the sandbox. The model keeps the old sentence, with the
    command in it (`model_title`), for its refusal and expiry texts. Without `lang` (a caller with no language yet),
    the title is the old English sentence.

    `run_later` (HR-3 part 1, the click-lift rule): what `terminal_policy.run_later_targets` found, given by the gate
    only where the kernel's hold on files that run later doesn't stand (the command runs outside the sandbox, or with
    none). Then the card is this time only, whatever else it would offer: no "In this conversation", no "Always", and
    no stored grant or rule answers it (`once_only`), so only a click on this command's own card lets the write
    happen; and it never joins an identical waiting ask (`never_joined`), so one click runs one command. Its title
    names the file (`card_purpose.phrase`).

    `mark_only` is False: the gate comes to this card by the command and the settings, never by the turn's mark, which
    adds only `network` to it."""
    from server.services import card_purpose, permissions, task_service
    net = " It will use the network, this time." if network else ""
    later = {"once_only": True, "conversation_ok": False, "never_joined": True} if run_later else {}

    def plain(old: str, **where) -> str:
        # #689 review 2: a card that also asks for the network says so in its title.
        # #817 review: the frame's reading of the same text, when it has one, so the command is read once.
        # v0.1.66 (the user's decision of 2026-12-02): the title is the code's reading; Arslan's reason goes in the
        # frame's `phone.said`, its own row on the phone (`marked`, and `permissions._ask` for a frame without one).
        return card_purpose.phrase(shell, lang=lang, network=network, delete_mode=delete_mode,
                                   reading=card_purpose.frame_reading(frame, shell), run_later=run_later,
                                   **where) if lang else old

    def marked(unsandboxed: bool) -> dict | None:
        """The frame as it goes out: `unsandboxed` set when it runs with no sandbox, and the reason as the phone's own
        row."""
        if not frame:
            return frame
        out = {**frame, "unsandboxed": True} if unsandboxed else dict(frame)
        card_purpose.said_on_phone(out, why)
        return out
    if rules:
        # 0.1.62 F4a, S2a-2. S2a-1 (U11): an approved plain osascript or Shortcut runs outside the sandbox,
        # and the card says so; a Shortcut cannot be inspected, so its card says it runs as the user.
        # S2a-3 step 5 (#798 review 1): `unsandboxed` here, the command runs with no sandbox around it (a grant, the
        # setting off, seatbelt unable to start), so its card is marked and titled like layer ③'s outside card.
        where = ""
        bare = task_service.unwrapped_once(shell)
        if bare:
            where = (" It runs as you, outside the sandbox; Arslan cannot see what the Shortcut does."
                     if "shortcuts" in rules else " It runs outside the sandbox, this once.")
        elif unsandboxed:
            where = " It runs outside the sandbox, this once."
        old = f"Run `{shell[:80]}`?{where}{net}"
        return permissions.Request(kind="command", target="rules:" + "|".join(rules),
                                   title=plain(old, shortcut_as_you=bool(bare) and "shortcuts" in rules, outside=bool(bare),
                                               unsandboxed=unsandboxed),
                                   model_title=old if lang else "", detail=shell,
                                   conversation_ok=False, once_only=True, never_joined=bool(run_later),
                                   mark_only=False, frame=marked(unsandboxed))
    if ask_all:
        old = f"Run `{shell[:80]}`?{net}"
        return permissions.Request(kind="command", target="text:" + shell, title=plain(old, unsandboxed=unsandboxed),
                                   model_title=old if lang else "",
                                   detail=shell, mark_only=False,
                                   frame=marked(unsandboxed), **later)
    # Marked on the card (a key the web and the phone ignore), so the island never approves a command
    # that would run with no sandbox around it: `rm notes.txt` there is a real delete.
    return permissions.Request(kind="command", target="unsandboxed:*",
                               title=plain(f"Run `{shell[:80]}` outside the sandbox?{net}", unsandboxed=True),
                               model_title=f"Run `{shell[:80]}` outside the sandbox?{net}" if lang else "", detail=shell,
                               mark_only=False, frame=marked(True), **later)


def _paused_clock():
    """The wall clocks of the running turn or job stand still while a card waits
    (`task_service.paused_clock`)."""
    from server.services import task_service
    return task_service.paused_clock()


def _forget_decision() -> None:
    """A card starts: an earlier decision is not its answer (`tool_gates._declined` reads
    `permissions.LAST_DECISION` first); a decide card sets its own after."""
    from server.services import permissions
    permissions.LAST_DECISION.set(None)


def _reset_for_tests() -> None:
    for pending in _pending.values():
        if not pending.future.done():
            pending.future.cancel()
    _pending.clear()
