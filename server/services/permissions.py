"""One place that decides whether Arslan may cross a boundary (0.1.61 §3, §A11).

`decide(request, context)` answers, in order:
  1. money — always a card, in every mode, never remembered;
  2. an "Always" rule for exactly this kind and target;
  3. a grant for this task or this conversation (a background job reads the grants of the
     conversation that started it). 2 and 3 are read only where a card surface is bound: a
     scheduled run reads neither (S1, U14 a);
  4. a card on the surface bound to this turn (`asking_with`): the chat window, a job's
     broadcast — or none, for a scheduled run, which has nobody to ask: the answer is no, at
     once (silence is not consent; Hermes resolves unattended runs from policy the same way).
Every decision is one ledger row (`approval_events`). A row that cannot be written never takes
back a refusal or a standing yes (it is logged); the writes after a card's answer, the rule or
grant and its row in one transaction, are part of remembering the answer and fail closed.

What a request IS, and whether it is forbidden outright, is the caller's business —
terminal_policy for commands, Hands for apps. This module remembers and asks. The conversation's
permission mode (S5a, `mode_for`) slots in between 1 and 2: it answers only what `_widened` says,
never money or anything `hard_rules.never_auto` keeps for the user, and only where someone can be
asked. A request's kind is one of `KINDS`: any other is a caller bug, and it raises before anything
is asked, stored or recorded.
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime

from server.db import session as db_session
from server.db.models import ApprovalEvent, PermissionRule
from server.services import app_events, approvals, net_policy, permission_store, run_redact

logger = logging.getLogger(__name__)

#: Every kind a request may have: spec §A11's `Kind`, plus `workspace_write` (the write card the
#: chat window and jobs ask through `decide`). The protections key on these exact strings — the
#: money rung, the once-only kinds, the kinds that never offer "Always" — so a kind outside this
#: set is a caller bug, never an ordinary kind: `decide`, `decide_many` and
#: `record_standing` raise ValueError for it before any card, grant, rule or ledger row ("payment"
#: for "money" would otherwise be offered "In this conversation" and "Always"). A later PR that
#: adds a kind adds it HERE and, in the same change, decides its scope sets below.
KINDS = frozenset({"command", "folder", "outside", "send", "destructive", "system", "screen",
                   "opaque", "app", "app_risky", "money", "takeover", "shortcut", "site",
                   "mcp_tool", "other_agent", "capability", "schedule", "remote",
                   "workspace_write", "network", "git_config",
                   "run_later",    # HR-2a: a file tool's write into a file that runs later (once only)
                   "git_refused",   # HR-2b: git add/commit after git's refusal left the tree half updated
                   "app_data",      # SBX-5b: another app's listed private data, one read or command (once only)
                   "trash"})        # spec 8.9: the delete tool's list, for one call (once only)
#: What an answer may store (`remember_as`, `grant_as`) is one of `KINDS` or one of these: kinds
#: of a stored rule or grant that are never a request's own. None today. (§A5 also names the rule
#: kinds `command_prefix` and `mcp_server`: the PR that first stores one adds it here.)
#: S6: `legacy_rule` (a command's "Always", one per rule it matched, §A9) was here. No command card
#: has offered "Always" since S2a-2, migration 0092 deleted the rows, and the user chose (2026-11-11)
#: that they are not kept: so no card may store one again (`_check` raises), and the Inbox's "Always
#: allow" refuses a recorded set that names one (`always_from`).
_STORED_ONLY: frozenset[str] = frozenset()

#: Kinds a card answers for this one time only: never a grant, never a rule.
#: v0.1.66-beta.4 (the user's decision D2, 2026-12-12): "outside" too, as in Claude Code, where each command that leaves
#: the sandbox is asked for on its own (or, in its auto mode, allowed on its own). Its card offered "In this
#: conversation" (S4a), after which every later command of the conversation, a background task's too, left the sandbox
#: with no card. A grant stored before is ignored where it is read (`_find_standing` finds nothing for these kinds;
#: `approvals.runs_unsandboxed`; `grant_is_live`, so the Remembered answers page no longer lists it); none is deleted.
_ONCE_ONLY = frozenset({"money", "app_risky", "capability", "other_agent", "system", "opaque",
                        "remote", "takeover",
                        "run_later", "git_refused", "app_data",
                        "outside", "trash"})
#: Kinds whose first choice is "for this task": work in an app, or on a site, is many steps — and
#: the island and the phone answer only the first choice (§A4).
_TASK_FIRST = frozenset({"app", "shortcut", "site"})
#: Kinds that never offer "Always". A site's and a Shortcut's were here until a Settings page listed
#: such rules; S6's "Remembered answers" page (v0.1.64) does, and the user chose (2026-11-11) that no
#: "Always" comes back for a site, a Shortcut or an MCP tool even so. A later change that offers one
#: takes the kind out of this set, and out of nowhere else: the card, the Inbox's "Always allow"
#: (`always_from`) and the rule lookup (`_standing`) all follow it.
# S2a-1: "network" (a command reaching the network after the turn read outside content) is asked this
# time or for this conversation, never "Always": outside content can steer what it sends.
# S4a: "outside" (a command out of the sandbox) is never "Always": no rule, however it was stored, lets every command
# out for good. Since v0.1.66-beta.4 (D2) it is this time only (`_ONCE_ONLY`).
# v0.1.66 (the restriction review's loosening 1, remembered sites): "network" left this set. NET-a's site card offers
# "Always" for one listable host (`net_policy.request`), from a Mac window only (`_WINDOW_ALWAYS_ONLY`); the whole-network
# card (`network:*`) still never does, since no request for it carries an `always_label`.
_NEVER_ALWAYS = (_ONCE_ONLY
                 | frozenset({"destructive", "screen", "workspace_write", "schedule", "site", "shortcut",
                              "mcp_tool", "outside", "git_config"}))  # S1: no "Always" for an MCP tool in this release
# S4a (⓪Plan review, fix 1): kinds whose "In this conversation" only a Mac window may give. The Inbox lists every
# conversation's cards, a background job's too: a click there must not let every later command of a conversation
# the user is not looking at out of the sandbox, past a restart. Elsewhere such a yes is this time.
# D3 (hands-off design): an MCP tool that may destroy something too.
_WINDOW_SCOPE_ONLY = frozenset({"outside", "destructive"})
# v0.1.66 (remembered sites): kinds whose "Always" only a Mac window may give. It covers every conversation, so it is
# given only where the whole card is in front of the user: the island and the phone give their first choice, and the
# Inbox's "Always allow" refuses it (`always_from`).
_WINDOW_ALWAYS_ONLY = frozenset({"network"})
# S4a (⓪Plan review, fix 3 and follow-up C): kinds that `decide` and `decide_many` always ask with a card, even where a
# stored grant would answer: the caller reads the grant itself (`standing`) and writes its row when its step runs (the
# tool loop's outside grant). Keyed on the kind, so no caller can forget it. The card's own choices are unchanged.
# v0.1.66-beta.4 (D2): empty. "outside" was its one kind; it is once only now (`_ONCE_ONLY`), which no stored answer
# answers either, so `hard_rules` places it there.
_ALWAYS_ASKS: frozenset[str] = frozenset()
# S4a (⓪Plan review, fix 5): kinds whose cards never join an identical ask (§A4's dedupe): each ask is its own
# card, as before S4a. One click must not run the same remote command for two jobs.
_NEVER_JOINED = frozenset({"outside", "remote",
                           "run_later",    # HR-2a: one click is one write (the card shows that write's content)
                           "app_data",     # SBX-5b: one click is one call or one command
                           "trash"})       # one yes is one call's list
# HR-1b: kinds a card offers for this conversation only (and no). The island never answers it (not one of its kinds).
_CONVERSATION_ONLY = frozenset({"git_config"})
# The scope sets name kinds of KINDS only: a kind mistyped there would protect nothing.
_SCOPE_SETS = (_ONCE_ONLY | _TASK_FIRST | _NEVER_ALWAYS | _WINDOW_SCOPE_ONLY | _ALWAYS_ASKS | _NEVER_JOINED
               | _CONVERSATION_ONLY)
if not _SCOPE_SETS <= KINDS:
    raise AssertionError(f"scope sets name unknown kinds: {sorted(_SCOPE_SETS - KINDS)}")

# S6 (#836 review): which stored "in this conversation" grants a current request can still match. A grant answers
# only through `_find_standing` (decide, standing) or `approvals.runs_unsandboxed`, both keyed on a request's
# (kind, target); so a grant whose (kind, target) no request builds today answers nothing, and the "Remembered
# answers" page never lists it as one that does (`grant_is_live`). An allowlist, by kind, of the targets read:
_LIVE_GRANT_TARGETS = {
    "command": lambda t: t == "unsandboxed:*" or t.startswith("text:"),   # approvals._command_request; `rules:…` is once only since S2a-2
    # NET-a's card, one site (`network:<host>`, net_policy.request); every `network:*` card is once only since v0.1.67
    "network": lambda t: t.startswith("network:") and t not in ("network:", "network:*"),
    "git_config": bool,                                    # "*" is git's, else a program's name (`git_config_lift.program`)
    "schedule": lambda t: t == "*",
    "workspace_write": bool,                                               # the working folder's path (or "*")
    "mcp_tool": lambda t: t.startswith("mcp_"),                            # discovery.mcp_tool_key
    "destructive": lambda t: t.startswith("mcp_server:"),                  # discovery.mcp_server_key; only the MCP card asks as this kind
    "app": bool, "site": bool, "shortcut": bool,                           # a bundle id, an origin, a name
}
#: Kinds no current request is granted for, besides `_ONCE_ONLY`: nothing builds a `folder`, `send` or `screen`
#: request. A grant of one of these, of a kind outside KINDS, or of a target not above (a 0.1.61–0.1.62 rule card's `command` /
#: `rules:<rules>`) is dead.
_NEVER_GRANTED = frozenset({"folder", "send", "screen"})
# Every kind is classified, so a kind added later must say whether its grants are read before the page can hide them.
if set(_LIVE_GRANT_TARGETS) | _ONCE_ONLY | _NEVER_GRANTED != KINDS or set(_LIVE_GRANT_TARGETS) & (_ONCE_ONLY | _NEVER_GRANTED):
    raise AssertionError("every kind is exactly one of: live grant targets, once only, never granted")


def grant_is_live(kind: str, target: str) -> bool:
    """Whether a stored conversation grant can answer a request today (see `_LIVE_GRANT_TARGETS`). Migration 0092
    deleted the dead ones (the user's choice), with a frozen copy of this rule; one written since is never listed as
    standing. Changing this rule fails a test until 0092's copy is checked against it."""
    live = _LIVE_GRANT_TARGETS.get(kind)
    return bool(live and live(target or ""))


_EXTRA_MAX = 1024
#: A ledger row's target is kept whole up to this: a bound, not a trim (a many-app card's target
#: is every bundle id joined, and cutting it would cut an app in two).
_TARGET_MAX = 20_000

#: The reserved key of the ledger `extra` of what could not be asked — a refusal for want of a
#: surface ("policy"), or a card that never opened while the person was away ("away"): what
#: "Always" on its card would have stored, as [[kind, target, label], …] — written only when the
#: card would have offered "Always" (§A4). The Inbox's "Always allow" stores exactly this set,
#: never a kind or target a client names (`always_from`), and lists it first (`always`).
ALWAYS_KEY = "always"
#: v0.1.69: reserved too. Whether this card came only because the turn or its conversation had read outside content
#: (`Request.mark_only`): true, false, or no key where it isn't known or no card came. For counting; nothing decides by it.
MARK_KEY = "mark_only"

_EXPIRED = ("Nobody answered the card for {title} in {minutes} minutes. This is NOT a refusal. Don't "
            "retry it in this turn. Finish what you can and tell the user what is waiting.")
# S1 (U14 a): what a run with nobody to ask (a scheduled run) is told when it reaches a step that needs an
# OK. No earlier answer counts there, so it is not told that an "Always" would help (⓪Plan, Q2).
_UNATTENDED = ("{title} needs the user's OK, and this run has nobody to ask: a scheduled run never takes "
               "such a step, and no earlier answer counts here. It was not done. Tell the user; they can do "
               "it in a chat.")


@dataclass(frozen=True)
class Request:
    kind: str
    target: str                 # the scope a grant or rule is stored under
    title: str                  # the card's question, one line
    detail: str = ""            # what exactly: command, element label, arguments
    why: str = ""               # the model's one-line reason, if any
    always_label: str = ""      # the literal scope "Always" stores; "" hides "Always"
    conversation_ok: bool = True
    extra: dict = field(default_factory=dict)
    frame: dict | None = None   # the caller's card frame (its type and fields); None → propose_action
    #: What "Always" stores: (kind, target) or (kind, target, label); () → ((kind, target),).
    #: An entry without a label stores `always_label`.
    remember_as: tuple[tuple[str, str] | tuple[str, str, str], ...] = ()
    grant_as: tuple[tuple[str, str], ...] = ()      # what a task/conversation grant stores
    #: D3: the target a conversation's yes is stored and looked up under, when wider than `target` (which the ledger and
    #: the card keep): an MCP server's for one of its destructive tools (`discovery.mcp_server_key`). "" → `target`.
    grant_target: str = ""
    #: v0.1.69: (kind, target) of each other question this card puts to the user too, a site's on a push's card: his yes in
    #: the Mac window stores it for the conversation, whatever its own scope; a mode, which shows no card, stores nothing.
    #: Such a card is never joined by another ask.
    also_grants: tuple[tuple[str, str], ...] = ()
    #: 0.1.62 F4a: this card answers for this one time only, whatever its kind: only "once" is
    #: offered, and no stored rule or grant answers it (S1, S2a and S5 use this name).
    once_only: bool = False
    #: D3 (hands-off design): only the user's own answer allows this, a yes given earlier on its own card included, never
    #: a mode (Full access) or a classifier (`hard_rules.never_auto`). Its card's choices are its kind's.
    user_only: bool = False
    #: Proposed by the design session on 2026-12-20 and confirmed by the owner that day, under the owner's "ask once per server" of 2026-12-19:
    #: under "Ask only when risky" this card starts on "In this conversation" (the frame's `preselect`). Only the window's starting choice: what is offered, and what an answer gives, is unchanged.
    conversation_first: bool = False
    #: NET-a: this card offers only "In this conversation" (and no), as `_CONVERSATION_ONLY`'s kinds do, for a kind whose
    #: other cards offer something else (`network`: net_policy's card for one site; a `network:*` card is this time only).
    conversation_only: bool = False
    #: HR-3 part 1: this card never joins an identical waiting ask (as `_NEVER_JOINED`'s kinds), so one click runs one
    #: command. Set by `approvals._command_request` only for a lifted run-later command card (a command that writes a
    #: file that runs later, outside the sandbox). HR-2a's `run_later` kind (#851) covers the file tools' card.
    never_joined: bool = False
    #: #1266 row 4 (review 3, B1): a command card that runs in the sandbox while the working folder is home or holds
    #: it, where the sandbox may write the rest of home (S2a-3 ruling 7): files that run later the kernel doesn't hold
    #: there (a startup file in another `$ZDOTDIR`, a file one sources, a folder on `PATH`); since beta.4 it holds the
    #: shell startup files and the global git config.
    #: Full access reads such a card as it reads one outside the sandbox (`_full_access_runs`). Server-side only.
    home_writable: bool = False
    #: TITLE1: how the texts the model reads name this step, when not as the card does. An MCP card shows
    #: the server's label as installed; the model reads it as a label (`label_of`). "" → `title`.
    model_title: str = ""
    #: What the ledger keeps in place of `detail` when no card was shown (nobody to ask, or the person is away): for a
    #: write to a credential file, its path and size, since nobody needs the text then. "" → `detail`.
    unseen_detail: str = ""
    #: v0.1.69: whether what opens this card, judged again without the turn's and the conversation's mark of having read
    #: outside content, would not have opened it. Said by the code that judged; None: it didn't say. A record
    #: (`MARK_KEY`): neither the card nor its answer depends on it.
    mark_only: bool | None = None

    @property
    def title_for_model(self) -> str:
        return self.model_title or self.title


@dataclass(frozen=True)
class Context:
    conversation_id: str | None
    job_id: str | None = None
    run_id: str | None = None
    task_id: str | None = None  # the turn or job "for this task" covers; filled when empty
    surface: str = "chat"
    user_request: str = ""      # the user's latest words (trusted), for the reviewer (PR 7)
    unmarked: bool = False      # neither the turn nor its conversation had read outside content; filled (`_filled`)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    #: floor | mode | rule | grant | reviewer | user | expired | policy (§A11). "expired" is also
    #: a card that never opened because the person is away (an earlier card of the job or turn
    #: went unanswered): for the caller it is the same — nobody answered, NOT a refusal — and only
    #: its ledger row says "away" (`_record_in`).
    by: str
    scope: str | None = None    # once | task | conversation | always
    note: str = ""              # the user's "tell Arslan instead"
    model_text: str = ""        # what the tool result tells the model when not allowed


Asker = Callable[[dict], Awaitable[dict]]
_ASKER: ContextVar[Asker | None] = ContextVar("permissions_asker", default=None)
#: #1100 MF2: the command gate's reading of one conversation's chosen mode, for the length of its check
#: (`command_gate._check`): `_chosen` answers it for that conversation, so the cards, `decide` and
#: `_asks_for_everything` decide by the mode `GateReadings` records, however it moves while a card waits.
GATE_MODE: ContextVar[tuple[str | None, str] | None] = ContextVar("permissions_gate_mode", default=None)
#: The tasks (chat turns, jobs) this process gave a "for this task" grant: what `forget_task` has
#: to delete when one ends. Any other task's end never touches the database — whose write lock a
#: stopped job's own interrupted transaction could hold for seconds (CI 38293278888). A task whose
#: delete failed stays here, for the next forget of that id to retry. What this registry cannot see
#: is closed elsewhere (PR 2c): boot drops every task grant the last run left
#: (`forget_every_task_grant`), and a chat task resumed under its own id drops its grants before it
#: starts (`drop_task_grants`, from `task_service.prepare_resume`).
_GRANTED_TASKS: set[str] = set()
#: The last decision in this context: tool results read it to tell "expired" from "no".
LAST_DECISION: ContextVar[Decision | None] = ContextVar("permissions_last_decision", default=None)


@contextlib.contextmanager
def asking_with(asker: Asker | None) -> Iterator[None]:
    """Bind the card surface for everything awaited inside (a turn, a job)."""
    token = _ASKER.set(asker)
    try:
        yield
    finally:
        _ASKER.reset(token)


def current_asker() -> Asker | None:
    """The card surface bound to this turn or job (`asking_with`), for a caller that wraps it —
    the chat window's shadow judge goes with the cards that are really shown."""
    return _ASKER.get()


def options_for(req: Request, mode: str = "") -> list[str]:
    if req.once_only or (mode == "plan" and req.kind == "destructive"):    # in plan mode its longer yes wouldn't hold
        return ["once"]
    if req.conversation_only or req.kind in _CONVERSATION_ONLY:
        # v0.1.66: a conversation-only card may also offer "Always" (NET-a's site card), after its first choice
        return ["conversation", *(["always"] if req.always_label and req.kind not in _NEVER_ALWAYS else [])]
    opts = ["task" if req.kind in _TASK_FIRST else "once"]
    if req.conversation_ok and req.kind not in _ONCE_ONLY:
        opts.append("conversation")
    if req.always_label and req.kind not in _NEVER_ALWAYS:
        opts.append("always")
    if mode == "full_access" and req.kind == "destructive" and "conversation" in opts:
        opts.sort(key=lambda o: o != "conversation")     # D3: there this card asks once per server, so that comes first
    return opts


async def decide(req: Request, ctx: Context) -> Decision:
    _forget_last()
    _check(req)
    ctx = _filled(ctx)
    state = await mode_for(ctx.conversation_id, check_save=req.kind == "workspace_write")
    mode = state.mode
    # S5a: the mode answers before any standing answer, only where someone can be asked (a run with nobody to ask is
    # unchanged: `_ask` refuses it by policy), and never money: `hard_rules.never_auto` holds it, with every other kind
    # only the user answers (one list, not a second check here). It never touches `_ask` (S5b's).
    if _ASKER.get() is not None and _widened(req, mode):
        decision = Decision(True, "mode")
        if req.kind in ("command", "outside") and (unread := _unreadable(req.detail)):
            req = replace(req, extra={**req.extra, "unread": unread})     # #1353: the ledger says what kind of line it was
        await _record(req, ctx, mode, decision)
        return _done(decision)
    # S1 (U14 a): with nobody to ask (a scheduled run), nothing standing answers: an "Always" rule or a
    # grant let a scheduled run act with nobody there. `_ask` then refuses by policy.
    standing = (await _standing(req, ctx, mode)
                if _ASKER.get() is not None and req.kind not in _ALWAYS_ASKS else None)
    if standing is not None:
        return _done(standing)
    return _done(await _ask(req, ctx, mode))


async def decide_many(reqs: list[Request], ctx: Context, *, title: str, why: str = "",
                      model_title: str = "") -> list[Decision]:
    """One card for several requests of one kind (Hands' DesktopAccess). Those already allowed
    are left off the card; one answer covers every one shown; decisions in input order.

    The card is a `propose_action` built from the requests' joined details, so that it names every one
    of them, and it offers the choices of their one kind. When their own cards share a kind (an app's),
    it is that kind of card, naming each request as its own card did, so a window says it in its own
    words; otherwise it is the generic card. `why` is the model's reason, which the card shows as the
    model's words (`title` is Arslan's and never carries it; `model_title`, as a Request's, is how the model's texts
    name the card when not as `title` does: ACM, a heading in the user's language). A list of mixed kinds is a caller bug, since a money step on an app's card would be
    offered "this conversation": it raises ValueError, whatever the store holds — as does any
    request of a kind outside `KINDS`, before any of them is looked up."""
    _forget_last()
    for req in reqs:
        _check(req)
    if len({r.kind for r in reqs}) > 1:
        raise ValueError("decide_many needs one kind")
    ctx = _filled(ctx)
    mode = await _mode(ctx)     # S5a: recorded only; a mode answers through `decide` alone
    # S1 (U14 a): as in `decide`, nothing standing answers when nobody can be asked.
    unattended = _ASKER.get() is None
    out: list[Decision | None] = [None if unattended or r.kind in _ALWAYS_ASKS else await _standing(r, ctx, mode)
                                  for r in reqs]
    shown = [r for r, d in zip(reqs, out) if d is None]
    decided = None
    if shown:
        detail = "\n".join(r.detail or r.target for r in shown)
        cards = {(r.frame or {}).get("kind") for r in shown}
        frame = None
        if len(cards) == 1 and None not in cards:
            from server.ws import protocol
            frame = protocol.propose_action(uuid.uuid4().hex, cards.pop(),
                                            ", ".join(r.frame.get("target") or r.target for r in shown), detail)
        # The why goes only with a card that shows it as the model's line: the generic card has no words for
        # its kind, and the web would make the why its heading (⓪Plan's review of #554).
        combined = Request(
            kind=shown[0].kind, target="\x1e".join(r.target for r in shown), title=title, model_title=model_title,
            why=why if frame is not None else "",
            detail=detail, frame=frame, unseen_detail="\n".join(r.unseen_detail or r.detail or r.target for r in shown),
            always_label=(", ".join(r.always_label for r in shown)
                          if all(r.always_label for r in shown) else ""),
            conversation_ok=all(r.conversation_ok for r in shown),
            conversation_only=all(r.conversation_only for r in shown),
            extra={"items": [r.extra for r in shown]},
            mark_only=False if any(r.mark_only is False for r in shown) else all(r.mark_only for r in shown) or None,
            # The card says every label; each rule keeps its own.
            remember_as=tuple((r.kind, r.target, r.always_label) for r in shown),
            grant_as=tuple((r.kind, r.target) for r in shown))
        decided = await _ask(combined, ctx, mode)
        out = [d if d is not None else decided for d in out]
    decisions: list[Decision] = out          # type: ignore[assignment]
    # What a tool result reads afterwards (LAST_DECISION, LAST_OUTCOME) is the card's answer when
    # a card was shown, not whichever request happens to come last.
    last = decided if decided is not None else (decisions[-1] if decisions else None)
    if last is not None:
        _done(last)
    return decisions


@dataclass(frozen=True)
class Standing:
    """A standing answer `standing` found: the decision, and the rule or grant it stands on."""
    decision: Decision
    rule_id: int | None = None
    grant_id: int | None = None


async def standing(req: Request, ctx: Context) -> Standing | None:
    """S4a: the stored rule or grant that answers `req` — what `decide` would find before any card —
    or None, and then no card is shown: the caller decides what not having one means (the tool loop
    runs a command in the sandbox). Nothing is written: the caller writes the ledger row with
    `note_standing` once the step it answers goes ahead (⓪Plan, S4a Q2: the ledger never says "allowed
    by a grant" for a step that did not run). As in `decide`, nothing stands where nobody can be asked
    (S1, U14 a). It does not set `LAST_DECISION`: a card shown after it is a decision of its own."""
    _check(req)
    if _ASKER.get() is None:
        return None
    async with db_session.AsyncSessionLocal() as db:
        decision, rule, grant = await _find_standing(db, req, _filled(ctx))
    if decision is None:
        return None
    return Standing(decision, rule_id=rule.id if rule is not None else None,
                    grant_id=grant.id if grant is not None else None)


async def note_standing(req: Request, ctx: Context, found: Standing) -> None:
    """The ledger row of a standing answer `standing` found, written when its step goes ahead. A
    write that fails is logged; the step goes ahead (as `_note_standing_use`)."""
    _check(req)
    mode = await _mode(ctx)
    try:
        async with db_session.AsyncSessionLocal() as db:
            rule = await db.get(PermissionRule, found.rule_id) if found.rule_id is not None else None
            await _note_standing_use(db, req, _filled(ctx), mode, found.decision, rule=rule,
                                     grant_id=found.grant_id)
    except Exception:  # noqa: BLE001 — the row is a record of a yes already given, never the yes itself
        logger.warning("approval ledger write failed", exc_info=True)


#: Who may have decided a standing yes that `record_standing` writes, and the scope it records:
#: an "Always" rule, or the mode (§A8's `decided_by`), which stores nothing and has no scope.
_STANDING_BY = {"rule": "always", "mode": None}
_WITHOUT_A_CARD = (*_STANDING_BY, "grant")


async def record_standing(req: Request, ctx: Context, *, by: str = "rule") -> None:
    """A caller that found a standing answer itself still writes the ledger row, so the count of
    decisions stays whole: `by="rule"` for an "Always" rule it read (terminal_policy's legacy
    rules), `by="mode"` for a step the mode lets start without a card (③Hands' "while I'm away"
    takeover). Any other `by`, like a kind outside `KINDS`, raises ValueError and writes nothing."""
    if not isinstance(by, str) or by not in _STANDING_BY:
        raise ValueError(f"a standing answer is decided by a rule or the mode, not {by!r}")
    _check(req)
    await _record(req, _filled(ctx), await _mode(ctx), Decision(True, by, _STANDING_BY[by]))


async def ask_card(ask: Asker, card: dict, req: Request, ctx: Context) -> dict:
    """A card that does not ask through `decide` (to install a capability, to import memories, to save a skill), with
    its ledger row (`record_card_outcome`), there from the card's opening. Returns the card's whole answer."""
    _check(req)
    with _card_row(req, _filled(ctx)) as row:
        approvals.LAST_OUTCOME.set(None)          # S7 review F2: only this card's own outcome may read as expired
        answer = await ask(card)
        await record_card_outcome(req, ctx, approved=bool(answer.get("approved")),
                                  expired=approvals.LAST_OUTCOME.get() == "expired", row=row)
    return answer


async def record_card_outcome(req: Request, ctx: Context, *, approved: bool, expired: bool = False,
                              row: "_CardRow | None" = None) -> None:
    """S7: the ledger row of a card that does not ask through `decide` — the install-a-capability card,
    which carries back the key the user typed and the folders they picked (0.1.57 §3.1), what `decide`
    does not pass on. Decided by the user (allow, this time; or deny) or expired (nobody answered, never
    a refusal; a yes is never one, whatever `expired` says). The row holds the request, never what the
    answer carried: no key goes in. A kind outside
    `KINDS` raises ValueError and writes nothing; a row that cannot be written is logged."""
    _check(req)
    decision = (Decision(True, "user", "once") if approved
                else Decision(False, "expired") if expired else Decision(False, "user"))
    await _record(req, _filled(ctx), await _mode(ctx), decision, row=row)


async def forget_task(task_id: str | None) -> int:
    """A task's grants end with it (0.1.61 §A5): a job that is done, failed, stopped or cancelled
    leaves no "for this task" grant behind. Its conversation's grants stay. Returns how many went.

    Only a task this process gave such a grant has any (`_GRANTED_TASKS`): for every other one this
    returns at once, without the database. A delete that does not go through — a held write lock
    gives "database is locked", or the wait itself is cancelled — leaves the task registered, for the
    next forget of that id to retry: a chat task is resumed under the same id."""
    if not task_id or task_id not in _GRANTED_TASKS:
        return 0
    # Discarded first: a grant this task is given while the delete runs registers it again.
    _GRANTED_TASKS.discard(task_id)
    try:
        async with db_session.AsyncSessionLocal() as db:
            gone = await permission_store.delete_task_grants(db, task_id)
            await db.commit()
    except BaseException:
        _GRANTED_TASKS.add(task_id)             # still stored: it is still owed
        raise
    return gone


async def forget_every_task_grant() -> int:
    """Boot (0.1.61 §A5, PR 2c): no turn or job survives a restart, so neither does any "for this
    task" grant — those the last run never got to forget (it stopped, or a delete failed) would
    otherwise wait for the 24-hour prune. Conversation grants stay. Returns how many went; a
    failure raises, and the caller (`server.main.lifespan`) logs it and boots on."""
    async with db_session.AsyncSessionLocal() as db:
        gone = await permission_store.delete_every_task_grant(db)
        await db.commit()
    _GRANTED_TASKS.clear()                     # after the commit: a grant still stored is still owed
    return gone


async def drop_task_grants(db, task_id: str) -> int:
    """A chat task resumed under its own id (`task_service.prepare_resume`) starts with none of the
    "for this task" grants it was given before, whatever `_GRANTED_TASKS` says (0.1.61 §A5, PR 2c):
    a grant whose end-of-task delete failed, or that a restart left behind, would answer for the
    resumed run without a card. In the caller's transaction (the resume's own), so a resume that
    does not start drops nothing."""
    return await permission_store.delete_task_grants(db, task_id)


def _check(req: Request) -> None:
    """A kind outside `KINDS` is a caller bug (see there): raised before the store is read, so a
    rule or grant that somehow exists for it decides nothing. What an answer would store is
    checked too, before the card: an unknown kind there would only surface after the user said
    yes."""
    if req.kind not in KINDS:
        raise ValueError(f"unknown permission kind: {req.kind!r}")
    for entry in (*req.remember_as, *req.grant_as, *req.also_grants):
        kind = entry[0] if entry else None
        if kind not in KINDS and kind not in _STORED_ONLY:
            raise ValueError(f"unknown permission kind to store: {kind!r}")


# ── the ladder ────────────────────────────────────────────────────────────────

async def _standing(req: Request, ctx: Context, mode: str) -> Decision | None:
    if mode == "plan" and req.kind == "destructive":
        # Plan mode lets a tool through as a read by its name too (`plan_refusal`: a server's `query`), so there no yes
        # given before answers for one that may delete or change things: each call asks (#1396 review).
        return None
    async with db_session.AsyncSessionLocal() as db:
        decision, rule, grant = await _find_standing(db, req, ctx)
        if decision is not None:
            await _note_standing_use(db, req, ctx, mode, decision, rule=rule,
                                     grant_id=grant.id if grant is not None else None)
    return decision


async def _find_standing(db, req: Request, ctx: Context):
    """(decision, rule, grant) of the rule or grant that answers `req`, or (None, None, None)."""
    if req.kind in _ONCE_ONLY or req.once_only:
        return None, None, None
    # Only a kind whose card offers "Always" has rules: a stray row for any other is not one. A `network` rule is a
    # remembered site, one listable host (#1103 review P3): a stray `network:*` row never answers S2a-1's whole-network
    # card, nor one for an address or a public suffix.
    rule = (await permission_store.find_rule(db, req.kind, req.target)
            if req.kind not in _NEVER_ALWAYS and (req.kind != "network" or _a_site(req.target)) else None)
    if rule is not None:
        return Decision(True, "rule", "always"), rule, None
    grant = await permission_store.find_grant(db, ctx.conversation_id, ctx.task_id, req.kind,
                                              req.grant_target or req.target)
    if grant is not None:
        return Decision(True, "grant", "task" if grant.task_id else "conversation"), None, grant
    return None, None, None


def _a_site(target: str) -> bool:
    """A `network:<host>` target a remembered site can be: a listable host, with its port where that isn't a web port,
    as `net_policy.at_port` writes it."""
    site = target.removeprefix("network:") if target.startswith("network:") else ""
    name, port = net_policy.split_port(site)
    return name is not None and net_policy.at_port(name, port) == site and net_policy.listable(name)


async def _note_standing_use(db, req: Request, ctx: Context, mode: str, decision: Decision, *,
                             rule=None, grant_id: int | None = None) -> None:
    """The rule or grant has decided. Counting its use and writing the ledger row come after, and
    a failure there (a locked database, a full disk) must not turn a standing yes into an
    exception: the write is rolled back, logged, and the yes stands. (The lookup above is not
    guarded: a store that cannot be read grants nothing.)"""
    try:
        if rule is not None:
            await permission_store.touch_rule(db, rule)
        await _record_in(db, req, ctx, mode, decision,
                         rule_id=rule.id if rule is not None else None, grant_id=grant_id)
        await db.commit()
    except Exception:  # noqa: BLE001 — see above
        logger.warning("approval ledger write failed", exc_info=True)
        with contextlib.suppress(Exception):
            await db.rollback()


async def refuse_unattended(req: Request, ctx: Context) -> str:
    """S1 (U14 c): a step the tool loop refuses because nobody can be asked (it has no card callback in a
    scheduled run) never reaches decide(). It writes the row decide() writes there: policy, deny, no
    "Always" set (Q2), so the Inbox lists it. Returns what the model is told, as decide() would."""
    _check(req)
    decision = Decision(False, "policy", model_text=_UNATTENDED.format(title=req.title_for_model))
    await _record(req, _filled(ctx), await _mode(ctx), decision)
    return decision.model_text


async def _ask(req: Request, ctx: Context, mode: str) -> Decision:
    asker = _ASKER.get()
    opts = options_for(req, mode)
    if asker is None:
        # S1 (U14 a, ⓪Plan Q2): refused by policy, and no "Always" set is recorded: the Inbox never offers
        # an "Always" that would read as fixing the scheduled run, which reads no rule.
        decision = Decision(False, "policy", model_text=_UNATTENDED.format(title=req.title_for_model))
        await _record(req, ctx, mode, decision)
        return decision
    base = dict(req.frame) if req.frame else _generic_frame(req)
    call_id = base.get("call_id") or uuid.uuid4().hex
    frame = {**base, "call_id": call_id, "title": req.title, "options": opts,
             "always_label": req.always_label if "always" in opts else "",
             "perm_kind": req.kind, "dedupe": (call_id if req.kind in _NEVER_JOINED or req.never_joined or req.also_grants
                                                    else _dedupe(req)),
             "expires_at": time.time() + approvals.TIMEOUT_S}
    if req.conversation_first and mode == "ask_risky" and "conversation" in opts:
        frame["preselect"] = "conversation"
    if req.why and "why" not in frame:
        frame["why"] = req.why[:300]
    # v0.1.66 (the user's decision of 2026-12-02): on the phone, a card's why is always its own row ("Arslan says",
    # `approval.request`'s `said`), never part of the heading; every title leaves it out.
    from server.services import card_purpose
    if "said" not in (frame.get("phone") or {}):
        card_purpose.said_on_phone(frame, str(frame.get("why") or ""))
    with _card_row(req, ctx, mode) as row:
        return await _asked(req, ctx, mode, asker, frame, opts, row)


async def _asked(req: Request, ctx: Context, mode: str, asker: Asker, frame: dict, opts: list[str],
                 row: _CardRow) -> Decision:
    """`_ask`, from the card's opening to its answer stored."""
    started = time.monotonic()
    answer = await asker(frame)
    wait_ms = int((time.monotonic() - started) * 1000)
    if not (answer.get("by") is None and answer.get("away")):
        # v0.1.66 step list: the step this card was for waited this long for the user (the ledger's own number)
        from server.orchestrator import run_trace
        run_trace.note_card_wait(wait_ms)
    # Provenance is the card the user answered: an identical ask that joined a card on screen
    # records that card, not its own never-shown call_id.
    card_id = answer.get("call_id") or frame["call_id"]
    note = str(answer.get("note") or "").strip()[:500]
    net_policy.note_used(ctx.conversation_id, note)      # his words come back in the call's result
    # The card never opened: an earlier card of this job or turn went unanswered, so the person is
    # away and the surface answered at once (`"by": None, "away": True` — BroadcastAsker, the chat
    # window's latch). To the caller and the model it is expired, NOT a refusal. Its ledger row is
    # an expiry decided by "away", with what "Always" on the card would have stored, so the Inbox
    # lists it as it lists a refusal for want of a surface (§A4: "listed in the Inbox the same way").
    away = answer.get("by") is None and bool(answer.get("away"))
    if answer.get("by") is None:
        decision = Decision(False, "expired", model_text=_EXPIRED.format(
            title=req.title_for_model, minutes=max(1, int(approvals.TIMEOUT_S // 60))))
    elif answer.get("approved"):
        least = approvals.narrowest(opts)
        scope = answer.get("scope") if answer.get("scope") in opts else least
        if answer.get("by") in approvals.FIRST_CHOICE_ONLY:
            scope = least                      # the phone and the island answer once only (§A4)
        elif req.kind in _WINDOW_SCOPE_ONLY and answer.get("by") != "mac":
            scope = least                      # only a Mac window gives this kind more than this time
        elif scope == "always" and req.kind in _WINDOW_ALWAYS_ONLY and answer.get("by") != "mac":
            scope = least                      # v0.1.66: only a Mac window gives this kind "Always"
        decision = Decision(True, "user", scope)
    else:
        decision = Decision(False, "user", note=note, model_text=_declined_text(req.title_for_model, note))
    row_id = await row.id()                     # before the transaction: the opening's write may need its lock
    async with db_session.AsyncSessionLocal() as db:
        rule_id = grant_id = None
        if decision.allowed and decision.scope == "always":
            for kind, target, label in _always_set(req):
                rule = await permission_store.add_rule(db, kind, target, label=label,
                                                       created_from=card_id, conversation_id=ctx.conversation_id)
                rule_id = rule_id or rule.id
        elif decision.allowed and decision.scope in ("task", "conversation"):
            task = (ctx.task_id or "") if decision.scope == "task" else ""
            if not ctx.conversation_id or (decision.scope == "task" and not task):
                # Nothing to remember it for. The decision says so: a grant with an empty task
                # id would cover the whole conversation, and one with no conversation, nobody.
                decision = replace(decision, scope="once")
            else:
                if task:
                    _GRANTED_TASKS.add(task)   # before the write: the task's end must not miss it
                for kind, target in req.grant_as or ((req.kind, req.grant_target or req.target),):
                    grant = await permission_store.add_grant(db, ctx.conversation_id, task, kind,
                                                             target, call_id=card_id)
                    grant_id = grant_id or grant.id
        if decision.allowed and ctx.conversation_id and answer.get("by") == "mac":
            for kind, target in req.also_grants:
                grant = await permission_store.add_grant(db, ctx.conversation_id, "", kind, target, call_id=card_id)
                grant_id = grant_id or grant.id
        await _record_in(db, req, ctx, mode, decision, wait_ms=None if away else wait_ms,
                         rule_id=rule_id, grant_id=grant_id, away=away, row_id=row_id,
                         always=_always_set(req) if away and "always" in opts else None)
        await db.commit()
    return decision


def _always_set(req: Request) -> list[list[str]]:
    """What "Always" stores for this request: [kind, target, label] each. An entry of
    `remember_as` without a label stores `always_label`."""
    return [[kind, target, label[0] if label else req.always_label]
            for kind, target, *label in req.remember_as or ((req.kind, req.target),)]


def always_from(extra) -> list[tuple[str, str, str]]:
    """The "Always" set a row of what could not be asked recorded (`ALWAYS_KEY`), or [] when there
    is none or it is not well formed — then nothing may be allowed from that row. A kind never
    remembered is never in it (fail closed: the whole set is refused). S6: nor is a kind that is not a
    request's own: a ledger row from before S2a-2 (kept 90 days) recorded a command's `legacy_rule`
    set, and storing it would bring back the rules migration 0092 deleted."""
    entries = extra.get(ALWAYS_KEY) if isinstance(extra, dict) else None
    if not isinstance(entries, list) or not entries:
        return []
    out: dict[tuple[str, str], str] = {}
    for entry in entries:
        if (not isinstance(entry, list) or len(entry) != 3
                or not all(isinstance(x, str) for x in entry)
                or not entry[0] or not entry[1] or entry[0] not in KINDS or entry[0] in _NEVER_ALWAYS
                or entry[0] in _WINDOW_ALWAYS_ONLY):           # v0.1.66: a Mac window's card only, never the Inbox
            return []
        out.setdefault((entry[0], entry[1]), entry[2])
    return [(kind, target, label) for (kind, target), label in out.items()]


def _dedupe(req: Request) -> str:
    """Identical asks share one card (§A4): the same kind and target, what the card shows — its
    title, its detail and the caller's own frame (without its call_id) — AND everything an answer
    on it can grant: what "Always" stores (`always_label`, `remember_as`), what a grant stores
    (`grant_as`, `grant_target`) and whether "In this conversation" is offered (`conversation_ok`). Two commands
    under one rule, two schedules, two writes in one folder, writing vs editing one file, or one
    app vs that app plus another under "Always" are not identical: one answer must never approve
    or store what its card did not show. JSON with sorted keys, so no separator inside a field can
    make two different asks read the same. (The model's `why` is not in it.) A once-only ask
    (0.1.62 F4a) adds one last item, as does a conversation-only one (NET-a), so every other ask's key is what it was."""
    shown = {k: v for k, v in (req.frame or {}).items() if k != "call_id"}
    return json.dumps([req.kind, req.target, req.title, req.detail, shown, req.always_label,
                       req.conversation_ok, [list(e) for e in req.remember_as],
                       [list(e) for e in req.grant_as]] + (["once_only"] if req.once_only else [])
                      + (["conversation_only"] if req.conversation_only else [])
                      + ([["also_grants", *map(list, req.also_grants)]] if req.also_grants else [])
                      + ([req.grant_target] if req.grant_target else []),
                      sort_keys=True, default=str)


def _generic_frame(req: Request) -> dict:
    from server.ws import protocol
    return protocol.propose_action(uuid.uuid4().hex, req.kind, req.target, req.detail)


def _declined_text(title: str, note: str) -> str:
    if note:
        return f"The user said no to: {title}. They said: {note}"
    return f"The user said no to: {title}. Don't ask for it again in this turn."


def _forget_last() -> None:
    """A new decision starts: what a tool result reads afterwards must be about it. If it raises,
    that is nothing, not the answer to an earlier request."""
    LAST_DECISION.set(None)
    approvals.LAST_OUTCOME.set(None)


def _done(decision: Decision) -> Decision:
    LAST_DECISION.set(decision)
    if not decision.allowed and decision.by == "user" and decision.note:
        from server.services import background_jobs     # L7-5f: the job's goal judge reads what the user said
        background_jobs.note_user_said(decision.note)
    approvals.LAST_OUTCOME.set("approved" if decision.allowed
                               else "expired" if decision.by == "expired" else "declined")
    return decision


def _filled(ctx: Context) -> Context:
    from server.orchestrator import untrusted
    from server.services import net_policy, personal_context
    ctx = replace(ctx, unmarked=not (untrusted.external_seen() or net_policy.outside_seen(ctx.conversation_id)))
    current = personal_context.current()
    if current is None:
        return replace(ctx, task_id=ctx.task_id or ctx.job_id)
    return replace(ctx, task_id=ctx.task_id or ctx.job_id or getattr(current, "task_id", None),
                   run_id=ctx.run_id or getattr(current, "run_id", None),
                   user_request=ctx.user_request or getattr(current, "query", "") or "")


# ── S5a: permission modes, per conversation ───────────────────────────────────

#: Narrowest first: a sub-session takes the earlier of its parent's and its own, a side chat its parent's (`_chosen`).
MODES = ("plan", "ask", "ask_risky", "full_access")


@dataclass(frozen=True)
class Mode:
    mode: str               # what applies now
    chosen: str             # the conversation's mode (or the default) before a fallback
    #: Why "ask_risky" runs as "ask" (the user's decision, 2026-11-14): sandbox_off | home_folder. #1266 row 3 (the
    #: user's decision of 2026-12-12): no undo is no longer a fallback; it is `undo_off`.
    fallback: str = ""
    #: #1266 row 3: undo can't save this run's working folder (over the file or size cap, another volume, low disk, or
    #: the save failed), so its changes can't be undone. Nothing asks more for it: one notice says so (the mode strip).
    undo_off: bool = False


#: Conversations whose last save-checking read (`mode_for(check_save=True)` in a run: a write's `decide`, the command
#: gate) found no checkpoint could be saved (#893 review 3, from S5a-2's ca36de82). A read that doesn't save one (the
#: mode API, the phone's details, the status, the ledger) shows it (`undo_off`, #1266 row 3) until a later
#: save-checking read saves one. In memory only: after a restart the next write learns it again.
_NO_CHECKPOINT: set[str] = set()


def narrower(a: str, b: str) -> str:
    return MODES[min(MODES.index(a), MODES.index(b))]


async def mode_for(conversation_id: str | None, *, check_save: bool = False) -> Mode:
    """The mode a step of this conversation runs in. `check_save`: also read whether this run's working folder could
    be saved for undo (`checkpoints.save_blocked`, which saves it first, as the run's first change would)."""
    from server.services import execution_context
    chosen = await _chosen(conversation_id)
    if chosen not in ("ask_risky", "full_access"):
        return Mode(chosen, chosen)
    # #1266 row 3: whether undo holds is read in both modes that run steps unasked, and changes nothing they ask. Not
    # while a fallback holds (the window says "Asking every step for now"), so no folder is saved for a card.
    reason = await _fallback(check_save) if chosen == "ask_risky" else ""
    if conversation_id and check_save and not reason and execution_context.current_run_id() is not None:
        undo_off = await _undo_off()
        if undo_off != (conversation_id in _NO_CHECKPOINT):
            (_NO_CHECKPOINT.add if undo_off else _NO_CHECKPOINT.discard)(conversation_id)
            _tell_windows(conversation_id, undo_off)
    else:
        undo_off = conversation_id in _NO_CHECKPOINT
    return Mode("ask" if reason else chosen, chosen, reason, undo_off=undo_off)


#: #1266, audit P2 on #1270 (b): the file tools' write card being asked is for a write over a file undo can't put back
#: (`tool_gates.NO_UNDO`): `command_confirm` asks it this time only (`once_only`), which neither the mode, a grant nor a
#: rule answers (`hard_rules.never_auto`, `_find_standing`); set by the gate around that card only.
NO_UNDO_WRITE: ContextVar[bool] = ContextVar("permissions_no_undo_write", default=False)


def _tell_windows(conversation_id: str, undo_off: bool) -> None:
    """#1266, audit P2 on #1270 (a): a save-checking read runs before the change it is for (a write's card, the command
    gate), so the windows open on the conversation hear that undo is off (or back) then, and show the notice before
    that change, in the first turn too; they used to learn it only when the turn ended. A frame to every window on the
    conversation (`run_registry`); none open, nothing is sent (the next read of the mode shows it)."""
    from server.services import run_registry
    try:
        run_registry.make_emit(conversation_id)({"type": "permission_mode_changed", "undo_off": undo_off})
    except Exception:  # noqa: BLE001 — a notice never stops the change; the window reads the mode at the turn's end
        logger.warning("permission mode: telling the windows failed", exc_info=True)


def ask_windows_again() -> None:
    """Every open window reads its mode again: whether commands have a sandbox here is known now, or changed. The frame is
    the one above, with what each conversation's undo is."""
    from server.services import run_registry
    for conversation_id in run_registry.watched():
        _tell_windows(conversation_id, conversation_id in _NO_CHECKPOINT)


async def _chosen(conversation_id: str | None) -> str:
    """The mode before a fallback, read along this conversation's chain (`sub_sessions._chain`: it, then its parents).
    Inside the command gate's check, for its conversation, the gate's reading (`GATE_MODE`).
    SIDE-1 (#910 review): a side chat is on it as a sub-session is and has none of its own (`side_chat_inherits`; one
    an older row stores is never read), so it runs in its parent's, narrowed by any sub-session between. It is known
    by its id too (`phone_ids.kind_of`); one whose parent is out of reach (no row, a chain that can't be read whole, a
    row that is no side chat's any more) or deleted fails closed: "ask", narrowed by what the chain did read."""
    pinned = GATE_MODE.get()
    if pinned is not None and pinned[0] == conversation_id:
        return pinned[1]
    return (await _read_mode(conversation_id))[0]


async def ask_reason(conversation_id: str) -> str:
    """Why this conversation asks every step though nobody chose it, or "": `default_unread` (the stored default isn't a
    known mode) or `chain_unread` (a stored mode on its chain isn't one, or the chain can't be read). For the window
    only: no decision reads it. (`Mode.fallback` is the other temporary "ask", under "Ask only when risky".)"""
    from server.services import settings_service
    mode, why = await _read_mode(conversation_id)
    if mode != "ask" or why != "default":
        return why if mode == "ask" else ""
    try:
        async with db_session.AsyncSessionLocal() as db:
            return "default_unread" if await settings_service.default_mode_unread(db) else ""
    except Exception:  # noqa: BLE001 — a default that can't be read is that reason
        return "default_unread"


async def _read_mode(conversation_id: str | None) -> tuple[str, str]:
    """`_chosen`'s walk: the mode, and where it came from: "" (a mode stored on the chain), "default", or "chain_unread"
    (a stored value that isn't a mode, or a chain that can't be read)."""
    from server.db.companion_models import ConversationContext
    from server.services import phone_ids, settings_service, sub_sessions

    def side(row) -> bool:
        return phone_ids.kind_of(row.id, row.kind) == sub_sessions.SIDE

    def own(row) -> str | None:
        # Null is unset (the default, or the parent's); any other value not a mode is "ask" (#893 review 6).
        mode = None if side(row) else row.permission_mode
        return None if mode is None else mode if mode in MODES else "ask"

    def source(row) -> str:
        return "" if row.permission_mode in MODES else "chain_unread"
    chain: list[ConversationContext] = []     # the rows read, nearest first; `_chain` fills it as it reads
    try:
        async with db_session.AsyncSessionLocal() as db:
            default = await settings_service.default_permission_mode(db)
            row = await db.get(ConversationContext, conversation_id) if conversation_id else None
            if row is None:         # a new conversation; a side chat's id that nothing made has no parent to read
                side_id = conversation_id and phone_ids.kind_of(conversation_id, None) == sub_sessions.SIDE
                return ("ask", "chain_unread") if side_id else (default, "default")
            chain, whole = await sub_sessions._chain(db, row, into=chain)
    except Exception:  # noqa: BLE001 — fails closed: an unreadable mode is "ask every step"
        # ...narrowed by each mode read before the error, so it never widens one (a parent's plan stays plan).
        return functools.reduce(narrower, filter(None, (own(r) for r in chain)), "ask"), "chain_unread"
    # SUB2 (#921): a sub-session whose chain can't be read whole or has a deleted conversation on it fails closed
    # too: "ask" stands in for its top, and each mode it did read still narrows.
    out_of_reach = (chain[0].kind == sub_sessions.SUB or any(side(r) for r in chain)) and (
        not whole or side(chain[-1]) or any(sub_sessions.is_deleted(r.id, r) for r in chain))
    # The top conversation's own mode, else the default; each one below it only narrows.
    if out_of_reach:
        mode, why, below = "ask", "chain_unread", chain
    elif (top := own(chain[-1])) is not None:
        mode, why, below = top, source(chain[-1]), chain[:-1]
    else:
        mode, why, below = default, "default", chain[:-1]
    for r in reversed(below):
        if (narrowing := own(r)) is not None and narrower(narrowing, mode) != mode:
            mode, why = narrowing, source(r)
    return mode, why


async def _undo_off() -> bool:
    """#1266 row 3: whether this run's change in its working folder would have no undo (`checkpoints.save_blocked`,
    which saves it first, as the run's first change would). A check that fails counts as no undo: the notice shows,
    and nothing asks more for it."""
    from server.orchestrator import command_gate
    from server.services import checkpoints, execution_context
    try:
        return await checkpoints.save_blocked(execution_context.current_run_id(), await command_gate.run_folder())
    except Exception:  # noqa: BLE001 — unknown is shown as no undo; it never widens or narrows a mode
        logger.warning("permission mode: the undo check failed", exc_info=True)
        return True


async def _fallback(check_save: bool = False) -> str:
    """Why "Ask only when risky" can't hold here, or "" (the user's decision, 2026-11-14, one test each). A check that
    fails is its fallback (#893 review 2): the sandbox setting is read here, not through `command_gate._sandbox_enabled`,
    which reads an unreadable setting as on. #1266 row 3 (the user's decision of 2026-12-12): undo that can't save the
    folder is no longer one (`_undo_off`, a notice); `check_save` is kept for callers and reads nothing now."""
    from server.orchestrator import command_gate
    from server.services import command_sandbox, settings_service

    async def sandbox_on() -> bool:
        async with db_session.AsyncSessionLocal() as db:
            on = await settings_service.terminal_sandbox_enabled(db)
        return on and command_sandbox.available()

    for check, holds, reason in ((sandbox_on, False, "sandbox_off"),
                                 (command_gate._work_folder_holds_home, True, "home_folder")):
        try:
            if bool(await check()) is holds:
                return reason
        except Exception:  # noqa: BLE001 — fails closed: a check that can't be read is its fallback
            logger.warning("permission mode: the %s check failed", reason, exc_info=True)
            return reason
    return ""


#: What full access answers with no card: the user's list (2026-11-14, #893 review 5): a schedule, an MCP tool (one
#: that may delete or change things was on the list, but its card always asked; since the user's decision of 2026-12-19 it asks once per
#: server in each conversation, and isn't here), an app, a command (leaving the sandbox too: `outside`; since #1266 row 4 whatever its
#: layer ② rules, but `launchctl` and files that run later: `_full_access_runs`), and "Ask only when risky"'s edit in
#: the work folder. Written out; `hard_rules.never_auto` still holds each one but a command's rules.
_FULL_ACCESS_KINDS = frozenset({"schedule", "mcp_tool", "app", "command", "outside", "workspace_write"})


#: #1266 row 4 review: layer ② rules Full access still asks for, each for a named risk the mode's yes can't hold:
#:   - `open-app` (and `open`, `at`, `batch` outside the sandbox: `_hands_off`, read on the words, not here, since
#:     `outside-reach` is named only when no other rule matched): LaunchServices, atrun or launchd run what the command hands them outside every
#:     Arslan profile (SECURITY.md: `open` of a `.command` file starts Terminal, launchctl included), so neither the
#:     launchctl hold nor the run-later hold reaches it;
#:   - `login-items`: crontab and login items write what runs later, outside any profile (crontab's own card stays in
#:     the sandbox too: the S1 table, the kernel's hold isn't measured);
#:   - `apple-events`, `shortcuts` (`terminal_policy.BARE_RULES`): only their own click runs them bare, outside the
#:     sandbox (U11); the mode's yes would leave them in the sandbox, where the kernel blocks them;
#:   - `protected-write`: a file tool writing a credential or settings file asks in every mode (#1131), and a command
#:     writing the same file gets the same answer.
_FULL_ACCESS_ASKS = frozenset({"open-app", "login-items", "apple-events", "shortcuts", "protected-write"})
#: #1266 row 4, review 2: the programs that hand what they're given to a runner outside every Arslan profile
#: (LaunchServices for `open`, atrun for `at` and `batch`), read on every command of the line (`_hands_off`).
_HANDS_OFF = frozenset({"open", "at", "batch"})


def _launchctl(detail: str) -> bool:
    """#1266 row 4: a command Full access still asks for, as `launchctl`: any text naming it, whatever its verb (the
    sandbox profile and the outside floor refuse every launchctl start without a click on its own card:
    `CommandPlan.holds_launchctl`), or a command the reader reads as running it."""
    from server.services import terminal_policy
    return bool(re.search(r"launchctl", detail, re.I)) or terminal_policy.runs_launchctl(detail)


def _hands_off(detail: str) -> bool:
    """#1266 row 4, review 2 (redesign): a command of the line that hands code to a runner outside every profile
    (`_HANDS_OFF`), in a form that isn't one of its read-only ones (`terminal_policy._reaches_outside`: `at -l`).
    Read on the words of every command, never from the card's rules: `ask_rules` names `outside-reach` only when no
    other rule matched, so `pbpaste; open ./x` showed `screen-clipboard` alone and the mode's yes ran `open` outside."""
    from server.services import terminal_policy as tp
    try:
        words = tp._command_words(detail)
        return tp._reaches_outside(tuple(w for w in words if w and w[0].rsplit("/", 1)[-1].lower() in _HANDS_OFF))
    except Exception:  # noqa: BLE001 — fails closed: a reading that breaks asks
        return True


#: #1266 row 4, design A (the user's decision, typed 2026-12-12, after two max rounds failed a reader that told a
#: critical delete from another; the narrowing details are the coordinator's): the words that make a line one that deletes or removes files, read case-blind with
#: quotes and backslashes taken out (`R""M`, `\\rm` are `rm` to bash on this disk): the deleters, `xargs` and
#: `parallel` (targets read from input), `find`'s `-delete`/`-exec`/`-ok` actions, `git clean` and `git restore`, any
#: word starting `erase`, `delete` or `remove` (`git worktree remove`, `diskutil apfs deleteVolume`, `tmutil delete`),
#: and the removing long options (`_REMOVING_OPTIONS`).
_REMOVES = re.compile(r"(?<![\w.-])(?:g?rm|g?rmdir|g?unlink|trash|srm|g?shred|xargs|parallel|clean|restore)(?![\w.-])"
                      r"|(?<![\w.-])(?:erase|delete|remove)"
                      r"|(?<![\w-])-(?:delete|exec|execdir|ok|okdir)(?![\w-])", re.IGNORECASE)
#: Long options that delete or overwrite files (git's `--hard` and `--discard-changes`, rsync's and tar's removes and
#: deletes), matched as git, rsync and tar take them: any option starting with one of these, or any prefix of one of
#: these with at least two letters (`--ha`, `--rem`, `--de`: each program takes a prefix that names one option).
_REMOVING_OPTIONS = ("hard", "remove-source-files", "remove-sent-files", "remove-files", "delete", "discard-changes",
                     "unlink-first")
#: GNU tar's `--recursive-unlink`, read from its first letter past `--recursive` (which every short prefix would be).
_RECURSIVE_UNLINK = "recursive-u"
_LONG_OPTION = re.compile(r"(?<![\w-])--([a-z][\w-]*)", re.IGNORECASE)
#: `git checkout` and `git switch` with what makes them overwrite changes in files: `--`, `-f` (alone or among other
#: short options), any prefix of `--force` (two letters on); `--discard-changes` is in `_REMOVING_OPTIONS`. A word ends
#: wherever bash ends one: at a blank, at a character of its operators, at the backquote that closes a substitution (#1328).
_CHECKOUT = re.compile(r"(?<![\w.-])(?:checkout|switch)(?![\w.-])", re.IGNORECASE)
_OVERWRITES = re.compile(r"(?<!\S)(?:--|-[a-z]*f[a-z]*|--fo(?:r(?:c(?:e)?)?)?)(?![^\s;|&<>()`])", re.IGNORECASE)
#: The policy's own rules for a delete.
_DELETE_RULES = frozenset({"delete-outside"})
#: #1266 row 4, review 8 (R2): the working folder of the command a card is deciding, set by `command_confirm` around
#: both the command card and the card that leaves the sandbox (`approvals.CARD_FOLDER`, which also keys the card's
#: de-duplication, was set around the first only, so the second judged deletes with no folder).
CARD_WORK_FOLDER: ContextVar = ContextVar("card_work_folder", default=None)


#: Review 3 of design A (#1272, the coordinator's decision of 2026-12-12, after the delta review of c2a882728): a
#: removing option or git subcommand this shell spells from `$`, a backquote, a glob or a brace (`--$O`, `--h?rd`,
#: `-[f]`, `git ${S}an`, `git checkout HEAD $D .`) is read as one. Only these programs' option names, git's
#: subcommand slot, and the words after a git subcommand that can overwrite or remove, so a line main answers with
#: such characters elsewhere (`ls *.py`, `kill -9 $(lsof -ti:3000)`) is answered here too.
_SPELLS = re.compile(r"[$`*?\[\]{}]")
_SPELLED_PROGRAMS = frozenset({"git", "tar", "gtar", "bsdtar", "rsync", "find"})
#: A dash where an option could begin, behind what the shell spells: `$E--unlink-first`, `{-,}f`, and with one dash only a
#: letter or a word that removes or runs (`$D-delete`), not a name that ends in a word (`$B-fix`).
_GLUED_OPTION = re.compile(r"\{(?:[^{}]*,)?-|(?:\$\w*|\{[^{}]*\}|\([^()]*\)|`[^`]*`|[*?\[\]])+-(?:-|(?:"
                            + "|".join(("[a-z]", "del", r"delete-\w+", "(?:exec|ok)(?:dir)?", "recursive-unlink", *_REMOVING_OPTIONS))
                            + r")(?:=|$))", re.IGNORECASE)
_GIT_OVERWRITERS = frozenset({"checkout", "switch", "reset", "restore", "stash", "clean", "worktree", "rm"})
_GIT_OPTIONS_WITH_A_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})


def _spelled_removing(detail: str) -> bool:
    """Whether a git, tar, rsync or find command on the line has a spelled option name (#1329: glued behind what spells
    it too, `$E--unlink-first`), a spelled git subcommand, or a spelled word after a git subcommand that can overwrite or
    remove (see `_SPELLS`). In a line the policy can't read, the words after such a program's name."""
    from server.services import terminal_policy as tp
    try:
        commands = tp._command_words(detail)
    except Exception:  # noqa: BLE001 — a line the reader refuses is the unreadable rules' to judge
        return False
    for words in [*commands, *(tp.words_from(detail, _SPELLED_PROGRAMS) if _unreadable(detail) else ())]:
        if not words or words[0].rsplit("/", 1)[-1].lower() not in _SPELLED_PROGRAMS:
            continue
        program, args, sub = words[0].rsplit("/", 1)[-1].lower(), list(words[1:]), None
        if program == "git":
            i = 0
            while i < len(args) and args[i].startswith("-"):
                i += 2 if args[i] in _GIT_OPTIONS_WITH_A_VALUE else 1
            if any(a.startswith("-") and _SPELLS.search(a.split("=", 1)[0]) for a in args[:i]):
                return True
            if i < len(args):
                sub = args[i]
                if _SPELLS.search(sub):
                    return True
                args = args[i + 1:]
        for word in args:
            if word.startswith("-") and _SPELLS.search(word.split("=", 1)[0]) or _GLUED_OPTION.match(word):
                return True
            if sub is not None and sub.lower() in _GIT_OVERWRITERS and _SPELLS.search(word):
                return True
    return False


def _removes_files(detail: str, rules) -> bool:
    """Whether the line may delete or remove files (design A): a word of `_REMOVES`, a removing long option, a
    checkout or switch that overwrites changes, or a delete rule. Read with quotes taken out (`R""M` is `rm` to bash);
    in a line the policy can't read, a program's name that `$` or a backquote spells counts too (`$X f`; #1353: not one
    that is only an argument, a value or text), and so does a removing option or git subcommand spelled from `$`, a
    backquote, a glob or a brace (`_spelled_removing`)."""
    from server.services import terminal_policy as tp
    plain = re.sub(r"\$(?=['\"])|[\"'\\]", "", detail)
    options = (o.lower() for o in _LONG_OPTION.findall(plain))
    return bool(_REMOVES.search(plain) or rules & _DELETE_RULES or (_unreadable(detail) and tp.spells_a_program(detail))
                or _spelled_removing(detail)
                or (_CHECKOUT.search(plain) and _OVERWRITES.search(plain))
                or any(o.startswith((*_REMOVING_OPTIONS, _RECURSIVE_UNLINK)) or (len(o) >= 2 and any(n.startswith(o) for n in _REMOVING_OPTIONS))
                       for o in options))


def _placed_inside(detail: str, cwd) -> bool:
    """#1266 row 4, design A: whether the line is one plain delete (`delete_to_trash.plan`: one `rm`, `rmdir`,
    `unlink` or `trash`, flags from a fixed list, literal targets, nothing else on the line) whose every target is
    in the working folder, by identity: the folder holding it, resolved as the kernel will reach it, is the working
    folder or inside it, compared by device and inode (another spelling, letter case or volume path of the same folder
    is the same folder). The target is a name in that folder, never the folder itself, `.` or `..`, and never ends in
    `/` (`plan` refuses those), so a link there is removed, not followed. A working folder that is home or holds it
    places nothing (S1: home asks). Anything else, or anything that can't be read, is not placed."""
    import os
    from pathlib import Path
    from server.services import delete_to_trash
    if cwd is None:
        return False
    try:
        plan = delete_to_trash.plan(detail)
        if plan is None:
            return False
        work = os.stat(os.path.realpath(str(cwd)))
        work_id = (work.st_dev, work.st_ino)

        def holds(folder: str, wanted: tuple) -> bool:
            here = os.path.realpath(folder)
            while True:
                st = os.stat(here)
                if (st.st_dev, st.st_ino) == wanted:
                    return True
                parent = os.path.dirname(here)
                if parent == here:
                    return False
                here = parent
        if holds(os.path.expanduser("~"), work_id):
            return False                                   # the working folder is home or above it
        for target in plan.targets:
            where = delete_to_trash._absolute(target, Path(os.path.realpath(str(cwd))))
            if not holds(str(where.parent), work_id):
                return False
        return True
    except (OSError, ValueError):
        return False


def _unreadable(detail: str) -> str:
    """The policy's own "can't read it" verdict, read directly (`ask_rules` drops `unreadable` once a named rule
    matches), and why (`command_confirm.UNREADABLE`'s keys, else "not-understood"), or "": text the parser refuses, code
    hidden in an argument, a command hidden in an option (`vim -c`), or a line the reader doesn't understand. What such a
    line writes or starts can't be told."""
    from server.services import terminal_policy as tp
    from server.services.command_confirm import UNREADABLE
    try:
        why = (tp._unparseable(detail) or tp._hidden_code(tp._detection_texts(detail))
               or tp._option_command(tp._command_words(detail)) or tp._not_understood(detail))
        return UNREADABLE.get(why, "not-understood") if why else ""
    except Exception:  # noqa: BLE001 — fails closed: a reading that breaks is a line it can't read
        return "not-understood"


def _full_access_runs(req: Request) -> bool:
    """#1266 row 4 (the user's decision of 2026-12-12; Claude Code's bypassPermissions skips every check but the user's
    deny rules): under Full access a command's card, and the card that lets one out of the sandbox, are answered by
    the mode whatever this-time-only rules the command matched (sending, publishing, git push, force-quitting, the
    keychain...), except:
      - a line that deletes or removes files, unless it is one plain delete placed inside the working folder by
        identity (design A: `_removes_files`, `_placed_inside`);
      - `launchctl` (`_launchctl`): the user's own click starts it, as since 2026-12-01;
      - a rule in `_FULL_ACCESS_ASKS`, each for the risk named there, matched on its own beside the line's other
        rules;
      - outside the sandbox, `open`, `at` or `batch` anywhere in the line (`_hands_off`, read on every command's words,
        whatever else the line matched): LaunchServices and atrun run what they're handed outside every profile;
      - outside the sandbox, a write into a file that runs later, or that it can't name: code that runs later, outside any
        sandbox, unseen (git hooks, a LaunchAgent, `.envrc`). In the sandbox the kernel holds those files;
      - outside the sandbox, what the text of a line it can't read still shows (`terminal_policy.unread_shows`), code it downloads and
        runs at once above all. That a line can't be read is by itself no reason to ask there (#1353, the owner's decision
        of 2026-12-30, as Claude Code's bypassPermissions does): what a program or a script deletes, or sets to run later,
        isn't seen. The outside floor still refuses launchctl to it (`CommandPlan.holds_launchctl`);
      - these three in the sandbox too where the working folder is home or holds it (`Request.home_writable`: there the
        sandbox may write all of home, so S2a-3's ruling 7 asks): never more than the same line asks outside. A line the
        gate runs with no card there (a plain run-later write, alone or beside force-quitting) is a named known limit
        (SECURITY.md);
      - a request that isn't well formed (no text; an outside card with no rule list): it fails closed.
    What never reaches a card (layer ①, Arslan's own data, critical paths) stays refused before this. Money, sending
    through Hands, sites, shortcuts, the network after outside content and the other once-only kinds are other kinds,
    not a command's rules, and keep asking (`_FULL_ACCESS_KINDS`)."""
    from server.services import hard_rules, terminal_policy
    detail = getattr(req, "detail", None)
    if not isinstance(detail, str) or not detail.strip():
        return False
    frame = req.frame if isinstance(req.frame, dict) else {}
    if req.kind == "outside":
        # #893 review 1: the server-built card carries its rules (`command_confirm`); no list is no card of Arslan's
        carried = frame.get("rules", []) if isinstance(req.frame, dict) else None
        if not isinstance(carried, list):
            return False
        outside = True
    elif not isinstance(req.target, str):
        return False
    else:
        # a command card runs outside when the gate says so: it marks the frame (`unsandboxed`) and, for a write that
        # runs later, makes the card one click per command (`never_joined`, `approvals._command_request`)
        carried = frame.get("rules", []) if isinstance(frame.get("rules", []), list) else []
        outside = req.never_joined or bool(frame.get("unsandboxed")) or req.home_writable
    try:
        rules = set(terminal_policy.ask_rules(detail, outside=outside)) | {str(r) for r in carried}
    except Exception:  # noqa: BLE001 — fails closed: rules that can't be read ask
        return False
    try:
        # max review of 55d69e92d: every reader here is inside the `try`, so one that raises asks the card instead of
        # giving the model a tool error
        if _launchctl(detail) or rules & _FULL_ACCESS_ASKS or (outside and _hands_off(detail)):
            return False
        # audit P3: as on main, a forbidden line (or one the policy can't place) is never the mode's to answer
        if terminal_policy.assess(detail, outside=True).level not in ("run", "ask"):
            return False
        # design A (audit P1; the user's decision, typed 2026-12-12): a line that deletes or removes files is the
        # mode's to answer only when it is one plain delete whose every target is inside the working folder, by
        # identity (`_placed_inside`); any other keeps its card, in the sandbox too, as on main
        named = rules | (set(req.target[len("rules:"):].split("|")) if isinstance(req.target, str)
                         and req.target.startswith("rules:") else set())     # the card's own rule list, too
        if _removes_files(detail, named) and not _placed_inside(detail, CARD_WORK_FOLDER.get()):
            return False
        later = hard_rules._writes_run_later(replace(req, kind="command")) and not terminal_policy.later_unread(
            detail, terminal_policy.run_later_targets(detail))
        return not (outside and (later or _unreadable(detail) and terminal_policy.unread_shows(detail)))
    except Exception:  # noqa: BLE001 — fails closed: a reading that breaks asks
        return False


def _widened(req: Request, mode: str) -> bool:
    """What the mode answers with no card. Never money or anything else `hard_rules.never_auto` keeps for the user's
    own click, whatever the mode, except a command's this-time-only rules under Full access (#1266 row 4,
    `_full_access_runs`). "ask_risky": an edit in the work folder. "full_access": `_FULL_ACCESS_KINDS`; a command and
    leaving the sandbox by `_full_access_runs`."""
    from server.services import hard_rules
    if mode == "full_access":
        if req.kind not in _FULL_ACCESS_KINDS:
            return False
        if req.kind in ("command", "outside"):
            return _full_access_runs(req)
        return not hard_rules.never_auto(req)
    if mode == "ask_risky":       # the write card's target is the work folder; anything else isn't one
        return (req.kind == "workspace_write" and req.target.startswith("/")
                and not hard_rules.never_auto(req))
    return False


#: What a tool call is told in plan mode (S5a): only reads run until the user presses "Start".
PLAN_REFUSAL = ("Plan mode: this conversation only reads and plans for now, so {tool} was not run. Finish the plan "
                "and tell the user what you would change; they press Start to carry it out.")


async def in_plan_mode(conversation_id: str | None) -> bool:
    """Whether this conversation is in plan mode now (`_chosen`, read along its chain; unreadable never widens one)."""
    return (await _chosen(conversation_id)) == "plan"


async def plan_refusal(tool_key: str, args: dict, conversation_id: str | None) -> dict | None:
    """S5a: in plan mode any tool that isn't a read is refused, with a message; None otherwise. B5 (v0.1.66): not
    `run_command`, which the command gate decides in plan mode (`command_gate._plan_mode`: read-only, offline, in the
    sandbox, or refused there). `run_python` is still refused here."""
    if not await in_plan_mode(conversation_id):
        return None
    from server.services import task_service
    if tool_key == "run_command":
        return None
    if tool_key != "run_python" and await task_service.effect_of(tool_key, args) == "read":
        return None
    return {"ok": False, "external": False, "executed": False, "code": "plan_mode",
            "error": PLAN_REFUSAL.format(tool=tool_key)}


async def _mode(ctx: Context) -> str:
    """The mode a ledger row records (`mode_for`)."""
    return (await mode_for(ctx.conversation_id)).mode


class _CardRow:
    """The ledger row of one card, from its opening (the butler's records, spec 2026-12-23, 3.1). The opening is put in
    line (`app_events.submit`), so a card never waits for it. The answer, or the expiry, fills that row in
    (`_record_in`); when there is none (nothing records, or that write failed) it writes the row, as it always did."""

    def __init__(self, req: Request, ctx: Context, mode: str | None):
        self._of = (req, ctx, mode)
        self._written: asyncio.Future | None = None
        self._id: int | None = None
        self._began = self._over = False
        self._opened_at = 0.0

    def opened(self) -> None:
        if self._written is None:
            self._opened_at = time.monotonic()
            self._written = app_events.submit(self._open)

    async def _open(self, db) -> None:
        if self._over:                          # answered before its turn came: the answer writes the row
            return
        self._began = True
        req, ctx, mode = self._of
        written = await _record_in(db, req, ctx, mode or await _mode(ctx), Decision(False, "open"))
        await db.commit()
        self._id = written.id
        if _erased(ctx.run_id):         # erased before this was there to be seen, perhaps after the run's end too
            await permission_store.erase_texts(db, ApprovalEvent.id == written.id)
            await db.commit()

    async def id(self) -> int | None:
        """At the card's end: its row, once an opening write that has begun is done."""
        self._over = True
        if self._began and self._written is not None:
            await asyncio.shield(self._written)
        return self._id

    def stopped(self, by: str) -> None:
        """The card's turn ended before it was answered, or its answer couldn't be stored. A server that is stopping
        puts nothing in line any more: its open cards are closed at the next start, by the stop."""
        waited = int((time.monotonic() - self._opened_at) * 1000)

        async def close(db) -> None:
            if self._id is not None and await permission_store.end_card(
                    db, self._id, created_at=datetime.utcnow(), decided_by=by, decision="stopped", wait_ms=waited):
                await db.commit()
        if self._written is not None:
            app_events.submit(close)


@contextlib.contextmanager
def _card_row(req: Request, ctx: Context, mode: str | None = None) -> Iterator[_CardRow]:
    """Bound around one ask. `mode` None: read when the row is written."""
    row = _CardRow(req, ctx, mode)
    token = approvals.ON_OPEN.set(row.opened)
    try:
        yield row
    except BaseException as exc:
        row.stopped("turn_stopped" if isinstance(exc, asyncio.CancelledError) else "failed")
        raise
    finally:
        approvals.ON_OPEN.reset(token)


async def _record(req: Request, ctx: Context, mode: str, decision: Decision, *, row: _CardRow | None = None,
                  **ids) -> None:
    """One ledger row, on its own, for a decision that does not wait on it: a refusal for lack of
    a surface (with the "Always" set it could have offered), or `record_standing`."""
    try:
        row_id = await row.id() if row is not None else None
        async with db_session.AsyncSessionLocal() as db:
            await _record_in(db, req, ctx, mode, decision, row_id=row_id, **ids)
            await db.commit()
    except Exception:  # noqa: BLE001 — such a decision stands even if its row cannot be written
        # (the one write that fails closed is the one after a card's answer, in `_ask`)
        logger.warning("approval ledger write failed", exc_info=True)
        if row is not None:
            row.stopped("failed")


async def _record_in(db, req: Request, ctx: Context, mode: str, decision: Decision, *,
                     wait_ms: int | None = None, rule_id: int | None = None,
                     grant_id: int | None = None, always: list | None = None,
                     away: bool = False, row_id: int | None = None) -> ApprovalEvent | None:
    """One ledger row (§A8): `decided_by` is the decision's `by`, and `decision` is allow, deny or
    expired (an expiry is never a deny). One addition to §A8's `decided_by` (0.1.61, F3): "away"
    — `away`, a card that never opened because the person is away. Its decision is "expired" and
    `wait_ms` is None (no card was open); with a refusal for want of a surface ("policy", deny) it
    is what the Inbox lists (`permission_store.NOT_ASKED`).

    `row_id`: the card's row, from its opening. Its end goes there, and its texts stay as they are, also when they were erased
    meanwhile. The one written while the card is open is this function's too (`by` "open")."""
    how = {"decided_by": "away" if away else decision.by, "scope": decision.scope, "rule_id": rule_id,
           "decision": ("allow" if decision.allowed else decision.by if decision.by in ("expired", "open") else "deny"),
           "grant_id": grant_id, "wait_ms": wait_ms}
    if row_id is not None and await permission_store.end_card(
            db, row_id, created_at=datetime.utcnow(), **how, **(permission_store.NO_TEXTS if _erased(ctx.run_id) else {})):
        return None
    # The reserved key is the server's alone: a caller's `extra` never supplies an "Always" set,
    # and the set is kept whole, outside the 1 KB cut of the rest.
    extra = {k: v for k, v in (_extra(req.extra) or {}).items() if k not in (ALWAYS_KEY, MARK_KEY)}
    if always:
        extra[ALWAYS_KEY] = always
    # With no mark there is, no card can come from one. Where a rule, a grant or the mode answered there was no card, and
    # the proxy writes some of those rows, in whatever turn started it.
    if decision.by not in _WITHOUT_A_CARD and (req.mark_only is not None or ctx.unmarked):
        extra[MARK_KEY] = bool(req.mark_only) and not ctx.unmarked
    detail = (req.unseen_detail or req.detail) if away or decision.by == "policy" else req.detail
    texts = {"target": req.target[:_TARGET_MAX], "detail": detail[:500], "extra": extra or None}
    if _erased(ctx.run_id):
        texts = permission_store.NO_TEXTS                   # the user erased this run's details
    return await permission_store.record(
        db, conversation_id=ctx.conversation_id, job_id=ctx.job_id, kind=req.kind, mode=mode, **texts, **how,
        run_id=str(ctx.run_id) if ctx.run_id is not None else None)


def _erased(run_id) -> bool:
    """Whether the user erased this run (`run:<id>`), also when it has ended since: a card's row can be written later."""
    name = str(run_id or "")
    return name.startswith("run:") and run_redact.was_erased(int(name.removeprefix("run:")))


def _reset_for_tests() -> None:
    _GRANTED_TASKS.clear()
    _NO_CHECKPOINT.clear()


def _extra(extra: dict) -> dict | None:
    """What the ledger stores: plain JSON, cut to 1 KB. The value that comes back is the parsed
    text, not `extra` itself: the column's own serializer has no `default=str`, so a Path in
    `extra` would fail the insert, after the user has answered."""
    if not extra:
        return None
    try:
        text = json.dumps(extra, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return {"unserialisable": True}
    return json.loads(text) if len(text) <= _EXTRA_MAX else {"truncated": text[:_EXTRA_MAX]}
