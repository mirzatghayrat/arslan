"""0.1.45 hands: Arslan's browser and Mac automation.

Looking (open a page, read it, go back, list Shortcuts) is free. Acting in the
browser and running a Shortcut or an AppleScript happen in a background job and in a chat
turn (design item 10, D6), and never in a scheduled run, which has nobody to ask; acting in a Mac
app through Hands happens in a chat reply too, under the run's own limits (H3, v0.1.63). Everything asks first. Every card goes through `permissions.decide`
(0.1.61 §A11): an AppleScript is asked every time, with the whole script shown,
and never remembered (a script runs outside the sandbox and what it does past
its app is read from its words only, so no app's yes stands for one: release
gate B1); a website and a Shortcut are asked for this task or this conversation
(no "Always" yet); an app is asked for this task, this conversation or always.
macOS adds its own Automation consent the first time a script controls an app.

Arslan never types into a password field: the user logs in themselves in the
visible browser window, and that profile keeps the session.

0.1.53 adds Mac apps through Arslan Hands (agent-desktop behind a separate
helper app that alone holds Accessibility; spec
docs/specs/2026-10-03-0153-hands-agent-desktop.md). Acting runs in a chat reply
or a background job alike (H3); an action whose real label deletes, sends, pays,
buys, transfers or submits asks every time. Stop (`POST /hands/stop`) refuses
every Hands call of the work it stopped, checked again after each card. Since 0.1.61 one `app` card covers both
looking and acting, for this task first (or this conversation, or always); the
answer is remembered by the permission store (§A5).
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import re
import stat
import time
import uuid
from pathlib import Path

from arslan import execution_budget
from arslan.aio import within
from server.registry import tool_time

logger = logging.getLogger(__name__)

_PASSWORD = re.compile(r"pass(word|code|phrase)|密码|口令|パスワード|contraseña|mot de passe|passwort|\bpin\b", re.I)
_OUTPUT_LIMIT = 8_000
# A look that found no change since the last one. `_FRONT` (tool_defs/hands.py) quotes it as the sign that a
# background action did nothing, and a test keeps the two the same (FRONT1).
NOTHING_CHANGED = "Nothing changed since your last look."


def _conversation_and_job() -> tuple[str | None, str | None]:
    from server.services import background_jobs, personal_context
    ctx = personal_context.current()
    return (ctx.conversation_id if ctx is not None else None), background_jobs._inside_job.get()


# H2 (0.1.62): a result that stopped before anything reached an app says `executed: False`, so a task
# counts it as a known failure, not as something the user must check (docs/plans/0162/H2). The code
# decides it: NOT_EXECUTED codes are only ever said before the action (Hands' own checks in
# desktop/hands/src/server.rs `guarded` run before `run_envelope`; a card, a front that was not
# borrowed, a locked screen; `hands_unavailable` is raised only when the request never reached Hands,
# hands_client._NotSent). MAYBE_EXECUTED codes may come after part or all of it ran: a lost reply,
# a time-out, Stop or a takeover pause killing agent-desktop mid-action, typed text without Return,
# and every agent-desktop error. A code in neither set gets no `executed` (taken as "maybe"); a test
# fails when a code anywhere in Hands or here is in neither. A few paths here also say it whatever
# the code, because no action request had been sent yet in that call (`_failed(nothing_sent=True)`).
NOT_EXECUTED = frozenset({
    # cards (`_no`) and checks in this file
    "declined", "no_answer", "no_one_to_ask", "reviewer_denied", "not_allowed", "act_in_background", "page_changed", "browser_in_use",
    "browser_version_unknown", "page_silent",
    "bad_request", "no_such_file", "path_refused", "runs_code", "not_openable", "app_not_found", "no_apps", "hands_unavailable", "no_passwords", "no_page",
    "too_long", "append_unreadable", "window_not_found",
    "empties_trash",                 # SMART-8: refused before any card
    # Hands' refusals before the action (server.rs, borrow.rs, visit.rs, takeover.rs, argv.rs)
    "app_denied", "app_look_only", "app_click_only", "ref_wrong_app", "ref_unknown", "bad_ref", "password_field", "focus_unknown_secure_input", "focus_unknown_background",
    "borrow_off", "waiting_for_pause", "secure_input", "window_elsewhere", "window_unreachable", "borrow_declined",
    "screen_locked", "takeover_unsafe", "target_unreadable", "app_not_running", "apps_unreadable", "app_ambiguous",
    "op_not_allowed", "changed", "menu_unreadable", "menu_disabled", "menu_ambiguous", "menu_not_found",
    "bad_token", "peer_not_allowed", "no_takeover", "not_paused",
    # a screenshot that was not taken (capture.m via server.rs capture_code)
    "screen_recording_off", "window_not_capturable", "needs_macos_14", "not_supported", "capture_failed",
})
MAYBE_EXECUTED = frozenset({
    "unknown", "TIMEOUT", "submit_unsure", "takeover_paused", "takeover_resumed", "takeover_ended",
    "stopped_by_user", "busy", "helper_failed", "bad_output", "bad_reply", "refused", "batch_stopped",
    "menu_press_failed", "append_needs_set_value", "browser_unavailable",
    "page_silent_after",
    # agent-desktop's error codes (hands_contract.HINTS), and its fallback
    "STALE_REF", "SNAPSHOT_NOT_FOUND", "AMBIGUOUS_TARGET", "ELEMENT_NOT_FOUND", "APP_NOT_FOUND",
    "WINDOW_NOT_FOUND", "PERM_DENIED", "POLICY_DENIED", "ACTION_NOT_SUPPORTED", "ACTION_FAILED",
    "APP_UNRESPONSIVE", "INTERNAL",
})


def _not_run(result: dict) -> dict:
    """A result for a call that stopped before anything was sent to an app (H2)."""
    return {**result, "executed": False}


# S1a (U14 a, #317): a scheduled run has nobody to ask, so permissions.decide refuses every action there, and R7
# takes start_background_work out of it. Its refusals say what to do instead: tell the user.
_SCHEDULED_INSTEAD = ("A scheduled run cannot act on this Mac: nobody is there to approve it. Tell the user what "
                      "you would have done, so they can do it or ask you in a conversation.")


async def _not_in_a_scheduled_run(kind: str, target: str, title: str) -> dict | None:
    """Design item 10 (D6): acting in the browser and running a Shortcut or an AppleScript happen in a job or a chat
    turn, each asking on its own card surface. A scheduled run has none, so it is refused here before any card, with a
    row for the Inbox (S1b). A turn with nobody else to ask is refused by `permissions.decide` itself (by policy)."""
    if _scheduled_run() is not None:
        return await _refused_unattended(kind, target, title)
    return None


async def _refused_unattended(kind: str, target: str, title: str) -> dict:
    """S1b follow-up (cloud audit): a scheduled run's refusal leaves the row decide() leaves for want of someone
    to ask (policy, deny, no "Always"), so the Inbox lists what the run could not do (S1b)."""
    from server.services import permissions
    await permissions.refuse_unattended(permissions.Request(kind=kind, target=target, title=title), _context())
    return _not_run({"ok": False, "external": False, "code": "act_in_background", "error": _SCHEDULED_INSTEAD})


def _unavailable() -> dict:
    return _not_run({"ok": False, "external": False, "code": "hands_unavailable",
                     "error": "Arslan Hands is not available on this Mac."})


def _bad_request(error: str) -> dict:
    return _not_run({"ok": False, "external": False, "code": "bad_request", "error": error})


# The tool loop stops a tool after TOOL_TIMEOUT_S (20 s) unless the tool declares `timeout_s`: these work with slow
# apps. Their own work only (v0.1.69): the loop's clock stands still while a card of the call waits for the user. A
# bound over two minutes needs its entry in `tool_time.HOLDS_LONGER`.
RUN_S = 120                        # _run's default; a Hands call is 60 s, a read is tried twice


# ── asking (0.1.61 §A11): every card here goes through permissions.decide ────────

def _context():
    from server.services import permissions
    conversation_id, job_id = _conversation_and_job()
    return permissions.Context(conversation_id, job_id=job_id)


def _request(kind: str, target: str, title: str, detail: str, frame_kind: str, frame_target: str, *,
             always_label: str = "", extra: dict | None = None, model_title: str = "", why: str = ""):
    """A `permissions.Request` whose card keeps Hands' own frame kinds (desktop_app, desktop_risky,
    desktop_takeover, mac_shortcut, mac_script, browser_site), which the island and the phone
    already know; `perm_kind` on the card is the request's kind."""
    from server.services import permissions
    from server.ws import protocol
    return permissions.Request(
        kind=kind, target=target, title=title[:300], detail=detail, always_label=always_label,
        frame=protocol.propose_action(uuid.uuid4().hex, frame_kind, frame_target[:300], detail),
        extra=extra or {}, model_title=model_title[:300], why=why[:300])


async def _decide(kind: str, target: str, title: str, detail: str, frame_kind: str, frame_target: str, *,
                  always_label: str = "", extra: dict | None = None, model_title: str = ""):
    """One card through `permissions.decide`: the money rung, an "Always" rule, a grant for this task
    or conversation, else the card on the surface bound to this turn or job."""
    from server.services import permissions
    return await permissions.decide(
        _request(kind, target, title, detail, frame_kind, frame_target, always_label=always_label, extra=extra,
                 model_title=model_title),
        _context())


#: ACM review round 1: how much of the apps' names the several-apps heading keeps, so its last sentence ("Deleting,
#: sending and paying still ask every time.") fits the phone's heading (card_purpose.PHONE_MAX) in every language.
_ACCESS_APPS_MAX = 60
#: ACM: the Hands steps an app card's heading names (card-purposes.json `card.step_<op>`); `set_value` reads as typing.
_STEP_HEADINGS = {"click": "click", "set_value": "type", "type": "type", "select": "select", "scroll": "scroll",
                  "press": "press", "menu": "menu"}


def _app_heading(lang: str, name: str, step: str = "", act: tuple[str, str] | None = None,
                 once: bool = False) -> str:
    """ACM (P2, SMART-8): an app card's heading in `lang`: the first step and its element when the card is asked for
    one (`act`: the op and its label), else opening the app or reading its window; each says that a yes lets Arslan
    go on acting there. A once-only open card keeps no grant, so its heading promises no acting (`appOpenOnce`)."""
    from server.services import card_purpose
    op, label = act or ("", "")
    if label and op in _STEP_HEADINGS:
        shown = card_purpose.heading(f"step_{_STEP_HEADINGS[op]}", lang, label=label)
        return card_purpose.heading("appAct", lang, app=name, step=shown)
    if step == "open":
        return card_purpose.heading("appOpenOnce" if once else "appOpen", lang, app=name)
    return card_purpose.heading("appLook", lang, app=name)


def _app_request(app: dict, detail: str, *, step: str = "", frame_kind: str = "desktop_app",
                 frame_target: str = "", act: tuple[str, str] | None = None, lang: str = "en", once: bool = False):
    """Looking at and acting in one app is one `app` request (0.1.61 §A11): kept by bundle id, else by the name
    Hands gave (`_target`: two names that read the same never share a grant or a rule, ⓪Plan's review of #565),
    "for this task" first, "Always" unless the app reaches every other app. ACM: its heading names the step in the
    user's language (`_app_heading`); the model's texts name it in English."""
    from server.services import hands_service, permissions
    from server.ws import protocol
    from server.services.hands_contract import shown_name
    bundle = _target(app)
    name = shown_name(app.get("name"), fallback=bundle)          # the card, "Always" and the ledger show it so
    return permissions.Request(
        kind="app", target=bundle, title=_app_heading(lang, name, step, act, once), detail=detail,
        model_title=_app_heading("en", name, step, act, once),
        # Cleaned too: with neither a bundle id nor a visible name, `always_label` falls back to Hands' raw name.
        always_label=shown_name(hands_service.always_label(bundle, name)),
        frame=protocol.propose_action(uuid.uuid4().hex, frame_kind, (frame_target or name)[:300], detail),
        extra={"app": name, "bundle_id": bundle, **({"step": step[:200]} if step else {})})


async def _decide_app(app: dict, detail: str, *, step: str = "", act: tuple[str, str] | None = None,
                      once: bool = False, frame_target: str = ""):
    """`once`: this card answers this time only (no grant or rule answers it, and its yes leaves none).
    `frame_target`: what the phone shows as the card (its `target`, at most 300 characters; the app's name if empty)."""
    from dataclasses import replace
    from server.services import card_purpose, hands_service, permissions
    await hands_service.migrate_always()          # the old Settings list becomes `app` rules, once
    lang = await card_purpose.language()
    req = _app_request(app, detail, step=step, act=act, lang=lang, frame_target=frame_target, once=once)
    return await permissions.decide(replace(req, once_only=True) if once else req, _context())


def _no(decision, what: str) -> dict:
    """What the model is told when a card did not allow it. Only the user's own no is a refusal: a
    card nobody answered is "no answer", and a run with nobody to ask says so (0.1.61 §A4). The
    reviewer of "Approve for me" (§A6, PR 7) says no in a whole sentence of its own (its reason and
    "find a safer way, or ask the user"), passed on as it is; any other `by` is passed on as
    permissions put it, never called the user's no or "nobody to ask". Every card comes before its
    action, so none of these ran (H2)."""
    if decision.by == "user":
        said = f" They said: {decision.note}" if decision.note else ""
        return _not_run({"ok": False, "external": False, "code": "declined",
                         "error": f"The user did not allow {what}.{said} Do not retry; report it."})
    if decision.by == "expired":
        return _not_run({"ok": False, "external": False, "code": "no_answer", "error": decision.model_text})
    if decision.by == "policy":
        return _not_run({"ok": False, "external": False, "code": "no_one_to_ask", "error": decision.model_text})
    if decision.by == "reviewer":
        return _not_run({"ok": False, "external": False, "code": "reviewer_denied",
                         "error": decision.model_text or (
                             f"The reviewer that approves for the user did not allow {what}: "
                             f"{decision.note or 'no reason given'} Find a safer way to do what the user asked, "
                             "or ask the user; only they can let it run anyway.")})
    return _not_run({"ok": False, "external": False, "code": "not_allowed",
                     "error": decision.model_text or f"{what[:1].upper()}{what[1:]} was not allowed."})


def forget_job(job_id: str) -> None:
    from server.services import agent_browser
    agent_browser.forget(job_id)
    _session_locks.pop(job_id, None)
    if job_id in _takeovers:                     # a job's takeover ends with it (§6.4)
        _takeovers.discard(job_id)
        try:
            asyncio.get_running_loop().create_task(_end_takeover())
        except RuntimeError:
            pass
    from server.services import hands_service, look_diff
    look_diff.forget(job_id)
    _shot_notes_said.difference_update({k for k in _shot_notes_said if k[0] == job_id})
    session = hands_service.forget_job(job_id)
    if session:                     # hide the job's cursor; best effort, never blocks the job's end
        try:
            asyncio.get_running_loop().create_task(_end_session(session))
        except RuntimeError:
            pass


async def _end_session(session: str) -> None:
    from server.services import hands_client
    try:
        await hands_client.call("session_end", {"session": session}, timeout=10, start=False)
    except hands_client.HandsUnavailable:
        pass


async def _language() -> str:
    """The user's language, for a card's heading (`card_purpose.language`)."""
    from server.services import card_purpose
    return await card_purpose.language()


def _site_heading(lang: str, action: str, element: str, origin: str) -> str:
    """ACM (P2, SMART-8): a site card's heading in `lang`: the action, its element (else "an element") and the
    site, and that a yes lets Arslan go on acting there."""
    from server.services import card_purpose
    return card_purpose.heading(f"site_{action}", lang, origin=origin,
                                element=element or card_purpose.heading("anElement", lang))


#: ACM: an AppleScript card's heading by `hands_service.script_kind`'s own kind (before the every-script-asks gate
#: rewrites `app` to `app_risky`), with the apps it names and without.
_SCRIPT_HEADINGS = {"money": ("scriptMoney", "scriptMoneyNoApp"), "app_risky": ("scriptRisky", "scriptRiskyNoApp"),
                    "app": ("scriptApps", "scriptNoApp"), "opaque": ("scriptApps", "scriptNoApp")}


def _script_heading(lang: str, kind: str, apps: list[str]) -> str:
    """ACM (P2, SMART-8): an AppleScript card's heading in `lang`, by `kind` as `hands_service.script_kind` read the
    script: the apps it names as literal strings (an app chosen while it runs is refused before any card), that it
    runs outside the sandbox, and, for `money`, that it may pay or move money, for `app_risky` (delete / send /
    submit words, a step past the app, or an app that reaches every other one), that it may delete, send or run
    commands. A kind it doesn't know is said as `app_risky`."""
    from server.services import card_purpose
    named = ", ".join(apps[:8])
    with_apps, without = _SCRIPT_HEADINGS.get(kind, _SCRIPT_HEADINGS["app_risky"])
    return card_purpose.heading(with_apps if named else without, lang, apps=named)


# ── browser ──────────────────────────────────────────────────────────────────

_IN_USE = {"ok": False, "external": False, "code": "browser_in_use",
           "error": "Not done: another chat or background task used Arslan's browser since your last look, so your page "
                    "may be gone. Look again with browser_look, or open your page again, before acting."}


class _BrowserTool:
    action = ""
    acts = False
    timeout_s = 2 * RUN_S              # the first use sets the browser up (1–2 min)

    async def execute(self, args: dict) -> dict:
        from server.orchestrator import run_trace
        from server.services import agent_browser, opened_pages
        args, origin = dict(args or {}), None
        conversation_id, job_id = _conversation_and_job()
        who = job_id or conversation_id              # whose last look an action is compared with
        if self.acts:
            if job_id is None:
                seen = agent_browser.last_seen(who)
                where = seen and seen.origin or "*"
                if (refused := await _not_in_a_scheduled_run("site", where, f"Act on {where}?")) is not None:
                    return refused
            if self.action == "type" and _PASSWORD.search(str(args.get("element", ""))):
                return _not_run({"ok": False, "external": False, "code": "no_passwords",
                                 "error": "Arslan never types passwords. Ask the user to log in themselves in "
                                          "the Arslan browser window, then continue."})
            if (stop := _stopped(job_id)) is not None:
                return stop
            if not agent_browser.tells_page():
                return _not_run({"ok": False, "external": False, "code": "browser_version_unknown",
                                 "error": "Arslan doesn't recognise this version of its browser tool, so it does nothing "
                                          "on pages, to be safe. It can still read them. Looking again won't help: tell "
                                          "the user this, in their language."})
            if "ref" in agent_browser.FIELDS[self.action] and not (
                    isinstance(args.get("ref"), str) and agent_browser.REF.fullmatch(args["ref"])):
                return _bad_request("Not done: `ref` must be the element's number from the latest page snapshot, like "
                                    "e12, not a selector or its text. Find the element in the snapshot (browser_look "
                                    "shows it again) and call this again with the number after ref=.")
            seen = agent_browser.last_seen(who)
            if seen is None and agent_browser.displaced(who):
                return _not_run(_IN_USE)
            if seen is None or not seen.origin:
                return _not_run({"ok": False, "external": False, "code": "no_page", "error": (
                    "You haven't looked at the page Arslan's browser is on now. Read it with browser_look, or open one "
                    "with browser_open, first."
                    if seen is None else
                    "When you last looked, Arslan couldn't tell which page this was, so it does nothing on it, to be "
                    "safe. Read it again with browser_look, or open it again with browser_open."
                    if seen == agent_browser.UNREAD else
                    "The page you last looked at isn't a website (http or https), so Arslan does nothing on it. Open one "
                    "with browser_open first.")})
            origin = seen.origin
            summary = {"click": "click", "type": "type text", "select": "choose options",
                       "press": "press keys"}[self.action]
            element = str(args.get("key" if self.action == "press" else "element") or "")
            decision = await _decide(
                "site", origin, _site_heading(await _language(), self.action, element, origin),
                f"Arslan wants to {summary} on {origin} ({element})",
                "browser_site", origin, always_label=origin, extra={"site": origin, "action": self.action},
                model_title=_site_heading("en", self.action, element, origin))
            if not decision.allowed:
                return _no(decision, "acting on this website")
            if (stop := _stopped(job_id)) is not None:          # a card can be answered after Stop
                return stop
        try:
            text = await _run_setting_up_once(self.action, args, who=who, on=origin)
        except agent_browser.PageSilent as exc:
            if exc.sent:
                return {"ok": False, "external": False, "code": "page_silent_after",
                        "error": "This step was sent, but then the page didn't answer within 5 seconds, so it couldn't be "
                                 "read. Don't repeat the step: look at the page with browser_look first."}
            return _not_run({"ok": False, "external": False, "code": "page_silent",
                             "error": "The page didn't answer within 5 seconds, so nothing was done, to be safe. It may "
                                      "be busy: wait a moment, then try browser_look."})
        except agent_browser.PageMoved as moved:
            if moved.other:
                return _not_run(_IN_USE)
            return _not_run({"ok": False, "external": False, "code": "page_changed",
                             "error": f"Not done: the page you last saw on {origin} is no longer the one open in Arslan's "
                                      "browser: it changed by itself, or that couldn't be checked. Look again with "
                                      "browser_look, or open your page again, before acting."})
        except agent_browser.BrowserUnavailable as exc:
            return {"ok": False, "external": False, "code": "browser_unavailable",
                    "error": _unavailable_message(str(exc))}
        except ValueError as exc:
            return {"ok": False, "external": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            # The browser's own text (a page's URL, what it answered): framed like page content (S64-0c).
            return {"ok": False, "error": f"browser: {str(exc)[:400]}"}
        # Page content is untrusted external text: framed as such by the tool loop.
        seen = agent_browser.last_seen(who)
        if self.action == "open" and (opened := opened_pages.in_browser(text, seen)):
            run_trace.note_page(*opened)
        return {"ok": True, "external": True, "text": text,
                "summary": f"{self.action} · {seen.address if seen else ''}"}


async def _run_setting_up_once(action: str, args: dict, *, who: str | None = None, on: str | None = None) -> str:
    """0.1.48: the first time Arslan needs its browser, it sets it up itself (a pinned,
    lockfile-exact download, ~1–2 minutes) instead of telling the user to go to Advanced
    and click. Only the "not set up yet" case is handled; a missing Node is reported."""
    from server.services import agent_browser, managed_browser
    try:
        return await agent_browser.run(action, args, who=who, on=on)
    except agent_browser.BrowserUnavailable as exc:
        if "setup_required" not in str(exc):
            raise
    try:
        await managed_browser.setup()
    except Exception as exc:  # noqa: BLE001
        raise agent_browser.BrowserUnavailable(f"setup_failed: {str(exc)[:300]}") from exc
    return await agent_browser.run(action, args, who=who, on=on)


def _unavailable_message(reason: str) -> str:
    if "node_required" in reason:
        return ("Arslan's browser needs Node.js on this Mac, and it is not installed. Tell the user; "
                "meanwhile read pages with web_extract.")
    if "macos_required" in reason:
        return "Arslan's browser only runs on macOS. Read pages with web_extract instead."
    return f"Arslan's browser could not start ({reason}). Read pages with web_extract instead, and tell the user."


class BrowserOpenExecutor(_BrowserTool):
    key = "browser_open"
    action = "open"


class BrowserLookExecutor(_BrowserTool):
    key = "browser_look"
    action = "look"


class BrowserBackExecutor(_BrowserTool):
    key = "browser_back"
    action = "back"


class BrowserClickExecutor(_BrowserTool):
    key = "browser_click"
    action = "click"
    acts = True


class BrowserTypeExecutor(_BrowserTool):
    key = "browser_type"
    action = "type"
    acts = True


class BrowserSelectExecutor(_BrowserTool):
    key = "browser_select"
    action = "select"
    acts = True


class BrowserPressExecutor(_BrowserTool):
    key = "browser_press"
    action = "press"
    acts = True


# ── Mac automation ───────────────────────────────────────────────────────────

async def _run(argv: list[str], *, timeout: float = 120) -> dict:
    process = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.PIPE)
    from server.orchestrator import run_trace
    run_trace.note_ran("allowed")          # a script or a Shortcut runs outside the sandbox, after its card or grant
    try:
        out, err = await within(process.communicate(), timeout)
    except TimeoutError:
        return {"ok": False, "external": False, "error": "timed out"}
    finally:
        # Past its limit, or its turn stopped: the command does not go on running after the turn has ended.
        if process.returncode is None:
            process.kill()
    text = out.decode(errors="replace")[:_OUTPUT_LIMIT]
    if process.returncode != 0:
        # The script's own words, which can quote what it read in another app
        return {"ok": False, "external": True, "error": err.decode(errors="replace")[:1000] or "failed"}
    return {"ok": True, "external": True, "text": text, "summary": text[:120]}


class MacListShortcutsExecutor:
    key = "mac_list_shortcuts"
    timeout_s = 40

    async def execute(self, args: dict) -> dict:
        return await _run(["/usr/bin/shortcuts", "list"], timeout=30)


async def _input_shown(text: str) -> str:
    """A Shortcut's input as its card shows it: its start, and how much of it is left out, in the user's language."""
    if len(text) <= 300:
        return text
    from server.services import card_purpose
    left = len(text) - 300
    left = card_purpose.heading("inputLeftOut" if left > 1 else "inputLeftOutOne", await _language(), count=f"{left}")
    return f"{text[:300]}… ({left})"


class MacRunShortcutExecutor:
    key = "mac_run_shortcut"
    timeout_s = RUN_S + 30

    async def execute(self, args: dict) -> dict:
        name = str((args or {}).get("name") or "").strip()
        if not name or len(name) > 200:
            return _bad_request("name required")
        job_id = _conversation_and_job()[1]
        if job_id is None and (refused := await _not_in_a_scheduled_run(
                "shortcut", name, f"Run the Shortcut “{name}”?")) is not None:
            return refused
        if (stop := _stopped(job_id)) is not None:
            return stop
        text_input = str((args or {}).get("input") or "")[:20_000]
        decision = await _decide(
            "shortcut", name, f"Run the Shortcut “{name}”?",
            f"Run the Shortcut “{name}”" + (f" with input: {await _input_shown(text_input)}" if text_input else ""),
            "mac_shortcut", name, always_label=name, extra={"shortcut": name})
        if not decision.allowed:
            return _no(decision, f"running the Shortcut “{name}”")
        if (stop := _stopped(job_id)) is not None:
            return stop
        argv = ["/usr/bin/shortcuts", "run", name]
        if not text_input:
            return await _run(argv)
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(prefix="arslan-shortcut-") as temp:
            path = Path(temp) / "input.txt"
            path.write_text(text_input)
            return await _run(argv + ["--input-path", str(path)])


class MacAppleScriptExecutor:
    key = "mac_applescript"
    timeout_s = RUN_S + 30

    async def execute(self, args: dict) -> dict:
        script = str((args or {}).get("script") or "")
        if not script.strip() or len(script) > 4000:
            return _bad_request("script required (max 4000 characters)")
        from server.services import hands_service as _hands
        if _hands.empties_trash(script):
            # SMART-8: refused before any card, in a job or not: Arslan never empties the Trash.
            return {"ok": False, "refused": True, "code": "empties_trash",
                    "error": "Arslan never runs this: it empties the Trash, which is the user's to do",
                    "note": "Tell the user what is in the Trash and let them empty it themselves."}
        job_id = _conversation_and_job()[1]
        if job_id is None and (refused := await _not_in_a_scheduled_run(
                "app_risky", "AppleScript", "Run this AppleScript?")) is not None:
            return refused
        if (stop := _stopped(job_id)) is not None:
            return stop
        from server.services import hands_contract, hands_service
        # v0.1.63 H4 (⓪Plan): the never-list is a refusal, and an app chosen while the script runs can't
        # be checked against it, so such a script is refused, not asked.
        if computed := hands_service.computed_app_target(script):
            return _bad_request(
                f"App names must be literal strings, like tell application \"Notes\" or application id "
                f"\"com.apple.Notes\" — not `{computed}`. Arslan checks every app a script talks to against "
                f"the apps it never touches, and an app chosen while the script runs can't be checked. "
                f"Write the app's name in quotes.")
        # The never-list holds for scripts too (0.1.61 §A11), and for a process System Events reaches (H4).
        if denied := hands_service.never_listed_target(script):
            return _failed(hands_contract.Result(ok=False, code="app_denied", refused=True), app=denied[:120])
        kind, named = hands_service.script_kind(script)
        # 0.1.61 release gate: a script runs outside the command sandbox, and script_kind reads what it
        # does past the app it names from its words only (raw «events», AppleScriptObjC and Standard
        # Additions' file writes among them since 0.1.63, #232, but still words). So no grant or rule
        # stands for a script — not an app's "for this task", "in this conversation" or "Always",
        # Hands' included: every script is asked, in full, in Arslan, as in 0.1.60. One that names apps
        # is `app_risky` (once, never remembered).
        # The rewrite is policy, so it stays here and script_kind keeps telling `app` from `app_risky`
        # (C2c, ⓪Plan 2026-10-21): that split is what lifting the gate needs. Removed when the 0.1.61
        # every-script-asks gate lifts, by its own card, together with the island's `scriptAlsoHands`
        # text coming back (C2c deletes it from the web while no `app` script card can exist).
        read_as = kind                      # ACM: the heading says what script_kind read, before the rewrite
        if kind == "app":
            kind = "app_risky"
        decision = await _decide(kind, ", ".join(named) or "AppleScript",
                                 _script_heading(await _language(), read_as, named), script,
                                 "mac_script", "AppleScript", extra={"apps": named[:8]},
                                 model_title=_script_heading("en", read_as, named))
        refused = None if decision.allowed else decision
        if refused is not None:
            return _no(refused, "this AppleScript")
        if (stop := _stopped(job_id)) is not None:
            return stop
        return await _run(["/usr/bin/osascript", "-e", script])


# ── Mac apps through Arslan Hands (0.1.53) ───────────────────────────────────

_VERBS = {"click": "clicking", "set_value": "typing in", "type": "typing in", "select": "choosing in",
          "scroll": "scrolling", "press": "pressing", "menu": "choosing the menu item"}
# P0 D6: the cursor label is on the user's screen, so it speaks the UI language.
_LABEL_VERBS = {
    "en": _VERBS,
    "zh": {"click": "点击", "set_value": "输入", "type": "输入", "select": "选择", "scroll": "滚动", "press": "按键",
           "menu": "菜单"},
    "ja": {"click": "クリック", "set_value": "入力", "type": "入力", "select": "選択", "scroll": "スクロール",
           "press": "キー操作", "menu": "メニュー"},
    "de": {"click": "klickt", "set_value": "schreibt in", "type": "schreibt in", "select": "wählt in",
           "scroll": "scrollt", "press": "drückt", "menu": "Menü"},
    "es": {"click": "haciendo clic", "set_value": "escribiendo en", "type": "escribiendo en",
           "select": "eligiendo en", "scroll": "desplazando", "press": "pulsando", "menu": "menú"},
    "fr": {"click": "clique", "set_value": "écrit dans", "type": "écrit dans", "select": "choisit dans",
           "scroll": "fait défiler", "press": "appuie", "menu": "menu"},
}


async def _label_verb(op: str) -> str:
    from server.services import runtime_messages
    try:
        locale = await runtime_messages.selected_locale()
    except Exception:  # noqa: BLE001 — a label must never stop an action
        locale = "en"
    return _LABEL_VERBS.get(locale, _VERBS).get(op, _VERBS.get(op, op))


_ASKS = {"click": "click", "set_value": "type into", "select": "choose", "scroll": "scroll", "press": "press",
         "menu": "choose the menu item"}
# What each limited tier may still do (Hands enforces the same; checked here first
# so the user is never asked to allow something Hands would refuse anyway).
_TIER_ALLOWS = {"look_only": set(), "click_only": {"click", "scroll"}}


def desktop_available() -> bool:
    from server.services import hands_client, hands_service
    return hands_client.available() and hands_service.settings()["enabled"]


# job id -> the lock its first session is started under
_session_locks: dict[str, asyncio.Lock] = {}


async def _job_session(job_id: str) -> str | None:
    """One agent-desktop session per job: it carries the cursor overlay and keeps
    the job's refs apart from everything else's. A look's snapshot and screenshot run at
    once (P2-1); without the lock each started its own session, the look's refs landed in
    one and the job kept the other, so the first action after a job's first look answered
    ref_unknown (P2-5 smoke, 2026-10-10)."""
    from server.services import hands_service
    existing = hands_service.session_for(job_id)
    if existing or not hands_service.settings()["cursor"]:
        return existing
    async with _session_locks.setdefault(job_id, asyncio.Lock()):
        return await _start_job_session(job_id)


async def _start_job_session(job_id: str) -> str | None:
    from server.services import hands_client, hands_contract, hands_service
    existing = hands_service.session_for(job_id)
    if existing:
        return existing
    try:
        result = hands_contract.parse(await hands_client.call("session_start", {"label": "Arslan"}, timeout=20))
    except hands_client.HandsUnavailable:
        return None
    session = (result.data or {}).get("session") if result.ok and isinstance(result.data, dict) else None
    if isinstance(session, str):
        hands_service.remember_session(job_id, session)
    return session if isinstance(session, str) else None


# Reads that may be repeated once on a TIMEOUT: measured on a busy Mac (simulator,
# many windows), agent-desktop's window inventory and big trees (Notes) time out
# intermittently and succeed on the next try. Actions are never repeated.
_RETRY_READS = {"snapshot", "find", "list_windows", "get", "describe"}


# Requests that need one of the app's windows (Hands' own list, `needs_window`): an app whose windows
# are all on another desktop is gone to for them, under the user's borrow switch (§15 A18).
_NEEDS_WINDOW = frozenset({"snapshot", "find", "get", "describe", "click", "type", "set_value", "select",
                           "press", "scroll", "list_windows", "wait"})

# §15 A18: what Arslan tells the model when Hands went to another desktop for this step (read by
# the look / action that made the request, in the same task).
_visit_note: contextvars.ContextVar[str | None] = contextvars.ContextVar("hands_visit_note", default=None)


def _went_to_window(reply: dict) -> None:
    """Hands went to the desktop where the app's window is: say so to the model, and come back
    when the work that went there (this chat turn or background job) ends."""
    from server.services import desktop_status
    from server.services.hands_contract import shown_name
    app = shown_name((reply.get("visit") or {}).get("app") if isinstance(reply.get("visit"), dict) else None) \
        or "the app"
    _visit_note.set(f"Arslan went to the desktop where {app}'s window is (the screen edge glows; the user's "
                    "keys are held and given back). It comes back when this work ends, or at once if the user "
                    f"touches anything: keep the steps in {app} together.\n")
    desktop_status.when_work_ends(_come_back, key="hands.visit")


def _come_back() -> None:
    try:
        asyncio.get_running_loop().create_task(_visit_end())
    except RuntimeError:               # no loop (a test's plain call): Hands' own idle limit applies
        pass


async def _visit_end() -> None:
    from server.services import hands_client
    try:
        await hands_client.call("visit_end", {}, timeout=5, start=False)
    except hands_client.HandsUnavailable:
        pass


def _take_visit_note() -> str:
    note = _visit_note.get()
    if note:
        _visit_note.set(None)
    return note or ""


async def _hands(op: str, args: dict, *, job_id: str | None = None, timeout: float = 60.0):
    """One Hands request with the user's never-list (and the job's session). The user's "borrow
    the front when needed" switch goes with every request: a step on an app whose windows are on
    another desktop goes there under it (§15 A18)."""
    from server.services import hands_client, hands_contract, hands_service
    args = {**args, "never": hands_service.settings()["never"]}
    if op in _NEEDS_WINDOW:
        args.setdefault("borrow", hands_service.settings()["borrow"])
    if job_id is not None:
        session = await _job_session(job_id)
        if session:
            args["session"] = session
    try:
        reply = await hands_client.call(op, args, timeout=timeout)
    except hands_client.HandsUnavailable as exc:
        return hands_contract.Result(ok=False, code="hands_unavailable", refused=True,
                                     message=f"Arslan Hands is not available ({exc}). Tell the user.")
    result = hands_contract.parse(reply)
    if result.code == "TIMEOUT" and op in _RETRY_READS:
        try:
            result = hands_contract.parse(await hands_client.call(op, args, timeout=timeout))
        except hands_client.HandsUnavailable:
            pass
    if isinstance(result.reply, dict) and result.reply.get("visit_started"):
        _went_to_window(result.reply)
    if result.code == "PERM_DENIED" and hands_service.permission_prompt_once():
        try:                     # D3: macOS shows its own prompt for Arslan Hands, once
            await hands_client.call("request_permission", {}, timeout=10)
        except hands_client.HandsUnavailable:
            pass
    return result


def _failed(result, *, app: str = "", nothing_sent: bool = False) -> dict:
    """A Hands failure for the model. `executed: False` when its code is only said before the action,
    or when the caller knows no action request was sent in this call (`nothing_sent`: the app was being
    resolved or the target described, both reads), whatever the code (H2)."""
    text = result.advice()
    out = {"ok": False, "external": False, "code": result.code, "error": text.replace("<App>", app or "the app")}
    return _not_run(out) if nothing_sent or result.code in NOT_EXECUTED else out


def _trace(op: str, app: dict | str, outcome: str, started: float, **extra) -> None:
    from server.services import execution_context, hands_service
    conversation_id, job_id = _conversation_and_job()
    name = app.get("name") if isinstance(app, dict) else app
    bundle = app.get("bundle_id") if isinstance(app, dict) else None
    # v0.1.64: the run the call was made in (the bound id, never the model's), which holds when runs
    # overlap; None outside a run. In a background job it is the job's own run (`Job.run_id`).
    run_id = execution_context.current_run_id()
    try:
        # The fields set here come after the caller's extras, so no extra stands in for one of them.
        hands_service.trace({**extra, "conversation": conversation_id, "job": job_id,
                             "run_id": run_id if type(run_id) is int else None, "app": name, "bundle_id": bundle,
                             "op": op, "outcome": outcome, "ms": int((time.monotonic() - started) * 1000)})
    except (OSError, TypeError, ValueError) as exc:
        # The call stands without its entry: a full disk, a value JSON can't hold, or text UTF-8 can't
        # (a lone surrogate in a raw app name is a UnicodeEncodeError, a ValueError).
        logger.warning("Hands trace entry for %s not written: %s", op, type(exc).__name__)


async def _resolve_app(name: str, job_id: str | None):
    """The running app a name or bundle id means, as Hands resolves it (§15 A19: one resolver, in
    Hands; it refuses never-list apps and says when a name is ambiguous). Hands is then given that
    app's bundle id (`_target`), so the card, the grant and the action are about the same app."""
    from server.services import hands_contract, hands_service
    result = await _hands("which_app", {"app": name}, job_id=None)
    if not result.ok:
        # A never-list app is said as such, running or not.
        if result.code == "app_not_running" and hands_service.never_touched(name):
            return None, hands_contract.Result(ok=False, code="app_denied", refused=True)
        return None, result
    app = (result.data or {}).get("app")
    if not isinstance(app, dict) or not app.get("name"):
        return None, hands_contract.Result(ok=False, code="app_not_running", refused=True)
    return _shown(app), None


def _shown(app: dict) -> dict:
    """An app as Hands gave it, with `name` cleaned for every card and result the app reaches (⓪Plan's review of
    #554): one line, no control or format characters, else its bundle id. Hands is still told the app by its
    bundle id, else by the name it gave (`hands_name`, see `_target`)."""
    from server.services import hands_contract
    return {**app, "hands_name": app.get("hands_name") or app.get("name"),
            "name": hands_contract.shown_name(app.get("name"), fallback=str(app.get("bundle_id") or ""))}


def _target(app: dict) -> str:
    """How Hands is told which app (§15 A19): its bundle id — another running app may share its
    name (WeChat's helper is also "WeChat") — else the name Hands gave (`hands_name`; `name` is cleaned for
    people). Grants, rules and a scheduled run's one app are kept by it too."""
    return str(app.get("bundle_id") or app.get("hands_name") or app.get("name") or "")


async def _window_id(app: str, title: str, job_id: str | None) -> tuple[str | None, list[str], bool]:
    """The id of the app's window whose title contains `title`, the titles of its windows, and whether
    that id is the app's only window, taken because no title matched (§15 A19: the model often names
    a window after the app — "微信" for WeChat's window "Weixin"). Without Screen Recording (which
    Hands never asks for) the window list has no real titles — agent-desktop fills in the app's name
    (measured: every Finder window "Finder") — so a title that does not match is read from the
    window's own accessibility element: a one-level look at that window."""
    result = await _hands("list_windows", {"app": app}, job_id=job_id)
    if not result.ok or not isinstance(result.data, list):
        return None, [], False
    wanted = title.strip().lower()
    seen: list[tuple[str, str]] = []
    for window in result.data[:30]:
        if not isinstance(window, dict) or not window.get("id"):
            continue
        name = str(window.get("title") or "")
        if wanted not in name.lower():
            shallow = await _hands("snapshot", {"app": app, "window_id": window["id"], "max_depth": 1},
                                   job_id=job_id)
            data = shallow.data if shallow.ok and isinstance(shallow.data, dict) else {}
            name = str((data.get("tree") or {}).get("name") or (data.get("window") or {}).get("title") or "")
        if wanted in name.lower():
            return str(window["id"]), [name], False
        seen.append((str(window["id"]), name))
    if len(seen) == 1:
        return seen[0][0], [seen[0][1]], True
    return None, [name for _, name in seen if name], False


async def _look_one_window(op: str, args: dict, job_id: str | None):
    """A look; when the app has several windows and none was named, agent-desktop
    refuses (AMBIGUOUS_TARGET, seen with Notes) — look at its focused window
    instead (or its first)."""
    result = await _hands(op, args, job_id=job_id)
    if result.code != "AMBIGUOUS_TARGET" or args.get("window_id"):
        return result
    windows = await _hands("list_windows", {"app": args["app"]}, job_id=job_id)
    listed = [w for w in (windows.data if windows.ok and isinstance(windows.data, list) else [])
              if isinstance(w, dict) and w.get("id")]
    if not listed:
        return result
    chosen = next((w for w in listed if w.get("is_focused")), listed[0])
    return await _hands(op, {**args, "window_id": str(chosen["id"])}, job_id=job_id)


def _app_arg(args: dict) -> str | None:
    app = str((args or {}).get("app") or "").strip()
    return app if app and len(app) <= 120 else None


# Why a look came without a screenshot, said once per conversation (or job) and code.
_SHOT_NOTES = {
    "screen_recording_off": "No screenshot: Arslan Hands is not allowed to record the screen. Working from the "
                            "window's text. The user can allow it in Arslan's Settings › Permissions › Use Mac apps.",
    "needs_macos_14": "No screenshot: window screenshots need macOS 14 or later. Working from the window's text.",
}
_shot_notes_said: set[tuple[str, str]] = set()


async def _screenshot(app: dict, window, conversation_id: str | None, job_id: str | None) -> tuple[dict | None, str]:
    """Hands' screenshot of the window just looked at (spec §4.2): the capture, or None and
    a note for the model (once per conversation for a lasting reason; never an error: the
    look stands on its text)."""
    args = {"app": _target(app)}
    if window:
        args["window"] = str(window)
    result = await _hands("capture_window", args, job_id=job_id)
    capture = (result.data or {}).get("capture") if result.ok and isinstance(result.data, dict) else None
    if isinstance(capture, dict) and capture.get("data") and capture.get("mime"):
        note = "" if capture.get("onscreen", True) else (
            "This window is not on the current screen (another Space, minimized or behind a full-screen app): "
            "the screenshot is what it last showed and may be incomplete or out of date.\n")
        return capture, note
    code = result.code or "capture_failed"
    scope = job_id or conversation_id or ""
    if code in _SHOT_NOTES:
        if (scope, code) in _shot_notes_said:
            return None, ""
        if len(_shot_notes_said) > 1_000:          # bounded; a reason said again is harmless
            _shot_notes_said.clear()
        _shot_notes_said.add((scope, code))
        return None, _SHOT_NOTES[code] + "\n"
    return None, f"No screenshot this time ({code}); working from the window's text.\n"


class DesktopAppsExecutor:
    key = "desktop_apps"
    timeout_s = RUN_S + 30

    async def execute(self, args: dict) -> dict:
        from server.services import hands_contract
        if not desktop_available():
            return _unavailable()
        result = await _hands("list_apps", {})
        if not result.ok:
            return _failed(result)
        notes = {"look_only": " (look only: act on web pages with Arslan's browser)",
                 "click_only": " (click and scroll only)"}
        # §15 A19: a helper may carry its app's name (WeChat's WeChatAppEx is also "WeChat").
        helper = " (a background helper with no Dock icon: usually not the app meant)"
        lines = [f"- {hands_contract.shown_name(a.get('name'), fallback=str(a.get('bundle_id') or ''))} — "
                 f"{a.get('bundle_id')}{notes.get(a.get('tier'), '')}"
                 f"{helper if a.get('regular') is False else ''}"
                 for a in (result.data or {}).get("apps") or []
                 if a.get("bundle_id")]    # helper processes (agent-desktop itself, measured) have none
        text = "Running apps Arslan may use:\n" + "\n".join(lines) if lines else "No apps Arslan may use are running."
        return {"ok": True, "external": False, "text": text, "summary": f"{len(lines)} apps"}


class DesktopLookExecutor:
    key = "desktop_look"
    timeout_s = 2 * RUN_S                 # window lookup + the look, tried twice

    async def execute(self, args: dict) -> dict:
        from server.services import hands_contract, hands_service, look_diff
        args = dict(args or {})
        name = _app_arg(args)
        if name is None:
            return _bad_request("app required (a name from desktop_apps)")
        if not desktop_available():
            return _unavailable()
        started = time.monotonic()
        conversation_id, job_id = _conversation_and_job()
        if (stop := _stopped(job_id)) is not None:    # a look borrows the front and goes to other desktops
            return stop
        app, failure = await _resolve_app(name, job_id)
        if app is None:
            return _failed(failure, app=name)
        bundle = _target(app)                       # what "changed since your last look" is kept by
        # One card for looking and acting (0.1.61 §A11), remembered by the permission store.
        decision = await _decide_app(
            app, f"Arslan wants to use {app['name']} for this: read what is in its window (text, buttons, "
                 f"fields), and click, type and choose there. Deleting, sending and paying still ask every time.", step="look")
        if not decision.allowed:
            _trace("look", app, "declined" if decision.by == "user" else decision.by, started)
            return _no(decision, f"using {app['name']}")
        call = {"app": _target(app)}
        not_seen = ""
        window_note = ""
        if isinstance(args.get("window"), str) and args["window"].strip():
            asked = args["window"][:80]
            window, titles, only = await _window_id(_target(app), args["window"], job_id)
            if window is None:
                listed = ", ".join(f"“{hands_contract.one_line(t)[:60]}”" for t in titles[:8])
                return _not_run({"ok": False, "external": bool(listed), "code": "window_not_found",
                                 "error": f"{app['name']} has no window titled like “{asked}” on this screen. "
                                          + (f"Its windows here: {listed}. Look with one of these titles, or "
                                             "without `window` to see its front window." if listed else
                                             "Look without `window` to see its front window.")})
            if only:
                shown = f", “{hands_contract.one_line(titles[0])[:60]}”" if titles and titles[0] else ""
                window_note = (f"No window of {app['name']} is titled like “{asked}”; this is its only "
                               f"window{shown}.\n")
            call["window_id"] = window
        if isinstance(args.get("wait_for_text"), str) and args["wait_for_text"].strip():
            waited = await _hands("wait", {**call, "text": args["wait_for_text"][:200], "timeout_ms": 10_000},
                                  job_id=job_id)
            if not waited.ok and waited.code != "TIMEOUT":
                return _failed(waited, app=app["name"])
            if not waited.ok:      # P0 D4: say so; the look below is of a window without it
                not_seen = (f"“{args['wait_for_text'][:200]}” did not appear within 10 seconds; "
                            "this is the window as it is now.\n")
        if args.get("text") or args.get("role"):
            find = {k: str(args[k])[:200] for k in ("text", "role") if args.get(k)}
            result = await _look_one_window("find", {**call, **find}, job_id)
            if not result.ok:
                _trace("look", app, result.code or "error", started)
                return _failed(result, app=app["name"])
            text = f"{app['name']} — elements matching {find}:\n" + hands_contract.render_matches(result.data)
        else:
            snap = dict(call)
            if args.get("ref"):
                snap["root"] = str(args["ref"])[:200]
            screenshots = hands_service.settings()["screenshots"] and not hands_service.no_screenshots(
                str(app.get("name") or ""), str(app.get("bundle_id") or ""))
            shot = None
            if screenshots:
                snap["include_bounds"] = True
                # Asked together (§15 A8: a look under 400 ms): the named window, or the app's
                # front one, which is checked against the window the tree came from below.
                shot = asyncio.create_task(_screenshot(app, call.get("window_id"), conversation_id, job_id))
            result = await _look_one_window("snapshot", snap, job_id)
            if not result.ok:
                if shot is not None:
                    await shot
                _trace("look", app, result.code or "error", started)
                return _failed(result, app=app["name"])
            data = result.data if isinstance(result.data, dict) else {}
            window = (data.get("window") or {}).get("title") or ""
            capture, shot_note = (await shot) if shot is not None else (None, "")
            read = str((data.get("window") or {}).get("id") or "")
            if capture and read and str(capture.get("window_id")) != read.removeprefix("w-"):
                capture, shot_note = await _screenshot(app, read, conversation_id, job_id)
            changed = None if args.get("ref") else look_diff.since_last(
                job_id or conversation_id or "", bundle, window, data.get("tree") or {})
            text = (f"{app['name']} — window “{hands_contract.one_line(window)}”. Refs [@…] work for actions in this piece of work; "
                    "an entry with “… inside” opens with desktop_look {app, ref}.\n")
            if capture:
                text += (f"A screenshot of this window ({capture['width']}×{capture['height']} px) is attached; "
                         "(x, y) after an element is its centre in that screenshot, in its pixels.\n")
            text += shot_note
            if changed:
                text += f"Changed since your last look: {changed}\n"
            elif changed == "":
                text += NOTHING_CHANGED + "\n"
            text += hands_contract.render_tree(data.get("tree") or {},
                                               place=hands_contract.placer(capture) if capture else None)
            if capture:
                from server.services import desktop_status
                desktop_status.note_thumb(capture["data"])        # the island's thumbnail (§6.6)
                text = _take_visit_note() + window_note + (not_seen or "") + text
                _trace("look", app, "ok", started, screenshot=f"{capture['width']}x{capture['height']}",
                       screenshot_bytes=len(capture.get("data") or "") * 3 // 4)
                return {"ok": True, "external": True, "text": text, "summary": f"look · {app['name']}"[:200],
                        "images": [{"mime_type": capture["mime"], "data": capture["data"]}],
                        "image_label": f"{app['name']} · {hands_contract.one_line(window or capture.get('title') or 'window')}"[:120]}
        text = _take_visit_note() + window_note + (not_seen or "") + text
        _trace("look", app, "ok", started)
        # Window contents are other people's text: framed as untrusted by the tool loop.
        return {"ok": True, "external": True, "text": text, "summary": f"look · {app['name']}"[:200]}


def _front(args: dict) -> dict:
    """What Hands needs to borrow the front (§6.3): the user's switch, always; `front` only when the
    model asked for it (after a background try did nothing)."""
    from server.services import hands_service
    extra = {"borrow": hands_service.settings()["borrow"]}
    if args.get("front") is True:
        extra["front"] = True
    return extra


def _borrow_note(gave: dict) -> str:
    """What a borrow did, for the model (the user saw the glow)."""
    note = f" Arslan borrowed the front for {gave.get('borrowed_ms', 0)} ms"
    if gave.get("waited_ms"):
        note += f", after waiting {gave['waited_ms']} ms for the user to pause typing"
    keys = gave.get("keys_replayed") or 0
    if keys:
        note += f"; {keys} key events the user typed meanwhile were held and given back"
    note += "."
    if gave.get("yielded_to_user"):
        note += " The user moved the mouse while it ran: look before doing more."
    if gave.get("front_restored") is False:
        note += " The front could not be given back to the user's app: tell the user."
    return note


# Hands v2 §6.4: jobs holding a takeover (ended when the job ends).
_takeovers: set[str] = set()
TAKEOVER_WAIT_S = 30 * 60          # how long a paused takeover waits for the user


async def _end_takeover() -> None:
    from server.services import hands_client
    try:
        await hands_client.call("takeover_end", {}, timeout=5, start=False)
    except hands_client.HandsUnavailable:
        pass


async def _wait_for_the_user(job_id: str | None) -> dict:
    """A takeover paused because the user touched the keyboard or mouse (§6.4): the job waits —
    the island offers continue / I'll do it / stop — up to 30 minutes."""
    from server.services import hands_client, hands_service
    with execution_budget.paused():         # his time, as a card's wait is: not the call's, nor the run's
        deadline = time.monotonic() + TAKEOVER_WAIT_S
        while time.monotonic() < deadline:
            if job_id is not None and hands_service.stopped(job_id):
                break
            try:
                reply = await hands_client.call("takeover_status", {}, timeout=5, start=False)
            except hands_client.HandsUnavailable:
                break
            state = reply.get("takeover") or {}
            if state.get("active") and not state.get("paused"):
                return {"ok": False, "external": False, "code": "takeover_resumed",
                        "error": "The user paused the takeover and has now let you continue. The screen may have "
                                 "changed: look again (desktop_look) before the next action."}
            if not state.get("active"):
                break
            await asyncio.sleep(0.5)
    _takeovers.discard(job_id or "")
    await _end_takeover()
    return {"ok": False, "external": False, "code": "takeover_ended",
            "error": "The user took the screen back and the takeover ended. Nothing more was sent. Carry on in "
                     "the background if you can, or tell the user what is left."}


AWAY_AFTER_S = 180              # §6.5: no input for this long (the island's measure) = away


async def _user_away() -> bool:
    """§6.5: the user turned on "while I'm away" and has not touched the keyboard or mouse for
    three minutes (Hands' key tap measures it; unknown counts as here)."""
    from server.services import hands_client, hands_service
    if not hands_service.settings()["away"]:
        return False
    try:
        status = await hands_client.call("status", {}, timeout=5, start=False)
    except hands_client.HandsUnavailable:
        return False
    idle = status.get("user_idle_ms")
    return isinstance(idle, (int, float)) and idle >= AWAY_AFTER_S * 1000


class DesktopTakeoverExecutor:
    """Take the screen over for long foreground work (§6.4): background work only, a card every
    time (answered in Arslan, never from the island), the edge glows, and the user's first touch pauses it."""
    key = "desktop_takeover"
    timeout_s = RUN_S

    async def execute(self, args: dict) -> dict:
        from server.services import hands_client, hands_contract
        args = dict(args or {})
        why = " ".join(str(args.get("why") or "").split())[:300]
        try:
            minutes = int(args.get("minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        if not why or not 1 <= minutes <= 30:
            return _bad_request("why (what you will do, in words) and minutes (1 to 30) are required")
        conversation_id, job_id = _conversation_and_job()
        if job_id is None:
            if _scheduled_run() is not None:
                return await _refused_unattended("takeover", "*", "Take over the screen?")
            return _not_run({"ok": False, "external": False, "code": "act_in_background",
                             "error": "Taking the screen over runs in background work only. Call start_background_work."})
        if not desktop_available():
            return _unavailable()
        if (stop := _stopped(job_id)) is not None:
            return stop
        from server.services import permissions
        started = time.monotonic()
        away = await _user_away()
        request = _request(
            "takeover", "screen", f"Take over the screen for about {minutes} minutes?",
            f"Arslan wants to take over the screen for about {minutes} minutes. Please keep off the "
            "keyboard and mouse meanwhile — touching either pauses it at once, and Esc stops it. Deleting, "
            "sending and the like still ask you each time.",
            # v0.1.66 (#1089 review): the why is the card's own labelled row ("Arslan says", the phone's `said`),
            # never part of its target or detail, which every surface shows unlabelled
            "desktop_takeover", f"{minutes} min", extra={"minutes": minutes, **({"away_mode": True} if away else {})},
            why=why)
        if away:
            # "While I'm away" (§6.5) lets it start without a card; it is still a ledger row, decided by
            # the mode (0.1.61 §A8). `away_mode` tells it apart: the row's `mode` is the permission mode.
            await permissions.record_standing(request, _context(), by="mode")
        else:
            decision = await permissions.decide(request, _context())
            if not decision.allowed:
                _trace("takeover", "screen", "declined" if decision.by == "user" else decision.by, started)
                return _no(decision, "taking the screen over")
        try:
            reply = await hands_client.call("takeover_begin", {"minutes": minutes}, timeout=10)
        except hands_client.HandsUnavailable as exc:      # never reached Hands (hands_client._NotSent)
            return _not_run({"ok": False, "external": False, "code": "hands_unavailable",
                             "error": f"Arslan Hands is not available ({exc})."})
        result = hands_contract.parse(reply)
        if not result.ok:
            return _failed(result)
        _takeovers.add(job_id)
        _trace("takeover", "screen", "ok", started, minutes=minutes, away=away)
        return {"ok": True, "external": False, "outcome": "done",
                "text": f"The screen is yours for up to {minutes} minutes (the edge glows). Actions may now use the "
                        "front without waiting. If the user touches the keyboard or mouse it pauses and the next "
                        "action tells you what they chose. It ends when this work ends."
                        + (" The user is away and allowed this without asking; risky actions still wait for them."
                           if away else ""),
                "summary": f"takeover · {minutes} min"}


def _scheduled_run() -> int | None:
    """The desktop_status work id of the scheduled run this call is in, or None."""
    from server.services import desktop_status
    activity = desktop_status._current.get()
    return activity["id"] if activity is not None and activity.get("kind") == "scheduled" else None


def _in_a_conversation() -> bool:
    from server.services import personal_context
    ctx = personal_context.current()
    return ctx is not None and bool(ctx.conversation_id)


def _stopped(job_id: str | None) -> dict | None:
    """H3: Stop stops a chat turn's Hands calls as it stops a job's. Checked before the first request,
    and again after every card and before every step that sends (②Main's review of #290: a card can be
    answered after Stop; Stop does not close it)."""
    from server.services import hands_contract, hands_service
    if not hands_service.stopped(job_id):
        return None
    return _not_run({"ok": False, "external": False, "code": "stopped_by_user",
                     "error": hands_contract.REFUSALS["stopped_by_user"]})


# Roles named by what they hold, not by what clicking them does (§15 A19: in the L3 pilot a note's
# row, "a note for the delete task", asked as a delete). Every other role — buttons, menu items,
# links, groups (a web page's clickable element is often a group) — and an unknown one still do.
_CONTENT_ROLES = frozenset({"row", "cell", "treeitem", "textfield"})


class _DesktopAct:
    op = ""
    timeout_s = 2 * RUN_S                 # describe, act, Return

    def _risky(self, args: dict, target: dict, app: dict) -> str | None:
        """Why this action asks every time, or None."""
        from server.services import hands_contract, hands_service
        label = target.get("name") if isinstance(target, dict) else None
        role = str(target.get("role") or "").lower() if isinstance(target, dict) else ""
        if self.op in ("click", "select") and role not in _CONTENT_ROLES and hands_service.risky_label(label):
            # Whole, as before #565: `money_label(why)` judges it, and "Pay" past a cut was app_risky (⓪Plan's
            # review of #565). The card's title and frame are cut at 300 (`_request`), the ledger's detail at 500.
            return f"“{hands_contract.shown_name(label, None)}”"
        return None

    async def execute(self, args: dict) -> dict:
        from server.services import hands_contract, hands_service
        args = dict(args or {})
        name = _app_arg(args)
        if name is None:
            return _bad_request("app required (a name from desktop_apps)")
        conversation_id, job_id = _conversation_and_job()
        if job_id is None and not _in_a_conversation():
            return _not_run({"ok": False, "external": False, "code": "no_one_to_ask",
                             "error": "Acting in a Mac app needs a conversation to ask the user in."})
        if not desktop_available():
            return _unavailable()
        stop = _stopped(job_id)                     # before any request
        if stop is not None:
            return stop
        started = time.monotonic()
        target: dict = {}
        if self.op in ("press", "menu"):
            app, failure = await _resolve_app(name, job_id)
            if app is None:
                return _failed(failure, app=name, nothing_sent=True)
            if app.get("tier") in _TIER_ALLOWS:
                return _failed(hands_contract.Result(ok=False, code=f"app_{app['tier']}", refused=True))
        else:
            ref = str(args.get("ref") or "")
            described = await _hands("describe", {"app": name, "ref": ref}, job_id=job_id)
            if not described.ok:
                _trace(self.op, name, described.code or "error", started)
                return _failed(described, app=name, nothing_sent=True)
            app = _shown(described.data.get("app") or {"name": name})
            target = described.data.get("target") or {}
            tier = described.data.get("tier")
            if tier in _TIER_ALLOWS and self.op not in _TIER_ALLOWS[tier]:
                return _failed(hands_contract.Result(ok=False, code=f"app_{tier}", refused=True))
            if target.get("password") and self.op in ("type", "set_value"):
                return _failed(hands_contract.Result(ok=False, code="password_field", refused=True))
        bundle = _target(app)               # the risky card's target
        label = hands_contract.shown_name(target.get("name") or args.get("element") or "", 120)
        if self.op == "menu":
            label = " › ".join(_menu_path(args))
        verb = _VERBS.get(self.op, self.op)
        first = f"{verb} “{label or args.get('keys', '')}”"
        decision = await _decide_app(
            app, f"Arslan wants to use {app.get('name')} for this: read what is in its window, and click, type "
                 f"and choose there. First: {first}. Deleting, sending and paying still ask every time.", step=first,
            act=(self.op, str(label or args.get("keys") or "")))
        if not decision.allowed:
            _trace(self.op, app, "declined" if decision.by == "user" else decision.by, started)
            return _no(decision, f"acting in {app.get('name')}")
        why = self._risky(args, target, app)
        if why:
            # Money moves ask in every mode; deleting, sending, submitting ask every time (0.1.61 §A11).
            name = hands_contract.shown_name(app.get("name"), fallback=bundle)
            ask = _ASKS.get(self.op, self.op)
            decision = await _decide(
                "money" if hands_service.money_label(why) else "app_risky", bundle,
                f"{ask[:1].upper()}{ask[1:]} {why} in {name}?",
                f"Arslan wants to {ask} {why} in {name}. This may delete, send, pay or submit something.",
                "desktop_risky", f"{name} · {why}",
                extra={"app": name, "bundle_id": bundle, "op": self.op, "label": str(label)[:200],
                       "role": str(target.get("role") or "")[:40]})
            if not decision.allowed:
                _trace(self.op, app, "declined" if decision.by == "user" else decision.by, started, target=label)
                return _no(decision, why)
        if (stop := _stopped(job_id)) is not None:   # Stop while a card waited
            _trace(self.op, app, "stopped_by_user", started, target=label)
            return stop
        session = hands_service.session_for(job_id)
        if session:
            shown = await _label_verb(self.op)
            await _hands("session_label", {"session": session, "label": f"Arslan · {shown} {label}"[:80]})
        try:
            result = await self.run(args, app)
        except asyncio.CancelledError:
            # The run was cancelled with the request out, which may have reached the app: on the record too.
            _trace(self.op, app, "cancelled", started, target=label, **self.trace_extra(args))
            raise
        _trace(self.op, app, "ok" if result.ok else (result.code or "error"), started, target=label,
               mode_used=(result.reply or {}).get("mode_used") if isinstance(result.reply, dict) else None,
               **self.trace_extra(args))
        if not result.ok and result.code == "takeover_paused":
            return await _wait_for_the_user(job_id)
        if not result.ok:
            return _failed(result, app=str(app.get("name")))
        # P0 D7: "sent" is not "done" — only a change agent-desktop read back is.
        outcome = hands_contract.outcome(result)
        if outcome == "done":
            text = (f"Done: {verb} “{label}” in {app.get('name')} (the change was read back). "
                    "Look again (desktop_look) to see the result before the next step.")
        elif outcome == "no_effect":
            text = (f"Nothing changed: {verb} “{label}” in {app.get('name')} was delivered but the app did not "
                    "react. Look again: the element may be disabled or need the app in front. Do not repeat it "
                    "blindly.")
        else:
            text = (f"Sent, not confirmed: {verb} “{label}” in {app.get('name')}. Arslan could not read the "
                    "change back, so look (desktop_look) before the next step, and do not simply repeat it.")
        gave = (result.reply or {}).get("borrow") if (result.reply or {}).get("mode_used") == "borrow" else None
        if isinstance(gave, dict):
            text += _borrow_note(gave)
        routed = (result.reply or {}).get("menu_item") if (result.reply or {}).get("route") == "menu_item" else None
        if self.op == "press" and routed:
            text += (f" (The app had nothing focused, so it went to the menu item with that shortcut: "
                     f"“{' › '.join(map(str, routed))}”.)")
        if hands_contract.kept_the_front(result):
            text += (f" {app.get('name')} came to the front when this ran and could not be put back; "
                     "tell the user if it gets in their way.")
        note = _take_visit_note()
        if note:
            text += " " + note.strip()
        out = {"ok": True, "external": False, "outcome": outcome, "text": text,
               "summary": f"{self.op} · {app.get('name')} · {label}"[:200]}
        return out

    def trace_extra(self, args: dict) -> dict:
        return {}

    async def run(self, args: dict, app: dict):
        _, job_id = _conversation_and_job()
        return await _hands(self.op, {"app": _target(app), "ref": str(args.get("ref") or ""), **_front(args)},
                            job_id=job_id)


class DesktopClickExecutor(_DesktopAct):
    key = "desktop_click"
    op = "click"


class DesktopTypeExecutor(_DesktopAct):
    """Sets a field's text (no focus taken: headless typing needs a focused field,
    measured), appends with mode=append, presses Return with submit=true."""
    key = "desktop_type"
    op = "set_value"

    def _risky(self, args, target, app):
        from server.services import hands_service
        text = str(args.get("text") or "")
        bundle, name = str(app.get("bundle_id") or ""), str(app.get("name") or "")
        if hands_service.risky_text(text, bundle_id=bundle, app=name) or (
                args.get("submit") and hands_service.risky_keys("return", bundle_id=bundle, app=name)):
            return "Return (it sends a message here)"
        return None

    def trace_extra(self, args):
        return {"typed_chars": len(str(args.get("text") or ""))}   # never the text itself

    async def run(self, args, app):
        _, job_id = _conversation_and_job()
        ref, text = str(args.get("ref") or ""), str(args.get("text") or "")
        if len(text) > 20_000:
            from server.services import hands_contract
            return hands_contract.Result(ok=False, code="too_long", refused=True, message="text too long")
        from server.services import hands_contract
        append = args.get("mode") == "append"
        if append:
            # P0 D2: without the old text, "append" would set the field to the new text alone.
            current = await _hands("get", {"app": _target(app), "ref": ref, "property": "value"}, job_id=job_id)
            if not (current.ok and isinstance(current.data, dict) and isinstance(current.data.get("value"), str)):
                return hands_contract.Result(ok=False, code="append_unreadable", refused=True)
            text = current.data["value"] + text
        result = await _hands("set_value", {"app": _target(app), "ref": ref, "value": text}, job_id=job_id)
        if not result.ok and result.code in ("ACTION_NOT_SUPPORTED", "POLICY_DENIED"):
            if append:
                # `type` inserts at the caret: old + new typed there would duplicate the old text.
                return hands_contract.Result(ok=False, code="append_needs_set_value", refused=True)
            result = await _hands("type", {"app": _target(app), "ref": ref, "text": text}, job_id=job_id)
        if result.ok and args.get("submit") and _stopped(job_id) is not None:
            return hands_contract.Result(ok=False, code="stopped_by_user", refused=True,
                                         message="Stopped by the user after the text was set; Return was not pressed.")
        if result.ok and args.get("submit"):
            # P0 D3: Return goes to whatever has the app's focus. Press it only when that
            # is this field, read live just before.
            states = await _hands("get", {"app": _target(app), "ref": ref, "property": "states"}, job_id=job_id)
            value = states.data.get("value") if states.ok and isinstance(states.data, dict) else None
            if not (isinstance(value, list) and "focused" in value):
                return hands_contract.Result(ok=False, code="submit_unsure", refused=True)
            result = await _hands("press", {"app": _target(app), "keys": "return"}, job_id=job_id)
        return result


class DesktopSelectExecutor(_DesktopAct):
    key = "desktop_select"
    op = "select"

    def _risky(self, args, target, app):
        from server.services import hands_service
        value = str(args.get("value") or "")
        return f"“{value}”" if hands_service.risky_label(value) else None

    async def run(self, args, app):
        _, job_id = _conversation_and_job()
        return await _hands("select", {"app": _target(app), "ref": str(args.get("ref") or ""),
                                       "value": str(args.get("value") or "")[:200], **_front(args)},
                            job_id=job_id)


class DesktopScrollExecutor(_DesktopAct):
    key = "desktop_scroll"
    op = "scroll"

    def _risky(self, args, target, app):
        return None

    async def run(self, args, app):
        _, job_id = _conversation_and_job()
        direction = str(args.get("direction") or "down")
        amount = args.get("amount") if isinstance(args.get("amount"), int) else 3
        return await _hands("scroll", {"app": _target(app), "ref": str(args.get("ref") or ""),
                                       "direction": direction, "amount": amount}, job_id=job_id)


def _menu_path(args: dict) -> list[str]:
    path = args.get("path")
    return [str(t)[:120] for t in path[:4]] if isinstance(path, list) else []


class DesktopMenuExecutor(_DesktopAct):
    """Hands v2 §5.5: a menu item chosen in the background by its path (Hands presses it through
    accessibility; nothing comes to the front). Risky labels (delete, send, submit…, `hands_service.risky_label`)
    ask every time."""
    key = "desktop_menu"
    op = "menu"

    def _risky(self, args, target, app):
        from server.services import hands_service
        path = _menu_path(args)
        if path and hands_service.risky_label(path[-1]):
            return f"the menu item “{' › '.join(path)}”"
        return None

    async def run(self, args, app):
        _, job_id = _conversation_and_job()
        return await _hands("menu", {"app": _target(app), "path": _menu_path(args)}, job_id=job_id)


class DesktopPressExecutor(_DesktopAct):
    key = "desktop_press"
    op = "press"

    def _risky(self, args, target, app):
        from server.services import hands_service
        keys = str(args.get("keys") or "")
        if hands_service.risky_keys(keys, bundle_id=str(app.get("bundle_id") or ""), app=str(app.get("name") or "")):
            return f"the keys {keys}"
        return None

    async def run(self, args, app):
        _, job_id = _conversation_and_job()
        return await _hands("press", {"app": _target(app), "keys": str(args.get("keys") or "").strip().lower(),
                                      **_front(args)}, job_id=job_id)


# Hands v2 §5.6: several steps on one app in one call, then one look.
_BATCH_STEPS = {"click": DesktopClickExecutor, "type": DesktopTypeExecutor, "select": DesktopSelectExecutor,
                "scroll": DesktopScrollExecutor, "press": DesktopPressExecutor, "menu": DesktopMenuExecutor}
BATCH_MAX = 8
# A step that went through (done) or was delivered without proof (sent_unconfirmed) lets the next
# one run: a step that changed the window's structure makes Hands refuse the next (`changed`),
# which stops the batch. Anything else stops it at once.
_BATCH_GOES_ON = {"done", "sent_unconfirmed"}
_BATCH_ANSWER_S = 5             # kept of the batch's bound for its answer, whatever its look does


class DesktopBatchExecutor:
    """Run up to eight steps on one app, in order, each with every check a single call has (cards,
    risky labels, password fields, the structural-change check), stop at the first step that did
    not go through, and end with one look (screenshot and changes included)."""
    key = "desktop_batch"
    #: v0.1.69: no step starts once two minutes of its own work are used, and one started just before gets its time.
    timeout_s = tool_time.MOST_S + 2 * RUN_S

    async def execute(self, args: dict) -> dict:
        args = dict(args or {})
        name = _app_arg(args)
        steps = args.get("steps")
        if name is None:
            return _bad_request("app required (a name from desktop_apps)")
        if not isinstance(steps, list) or not 1 <= len(steps) <= BATCH_MAX:
            return _bad_request(f"steps: 1 to {BATCH_MAX} steps, each {{action, …that action's args}}")
        lines: list[str] = []
        stopped = None
        done = 0
        nothing_ran = False                 # H2: the batch stopped before its first step reached the app
        for number, step in enumerate(steps, 1):
            action = str(step.get("action") or "") if isinstance(step, dict) else ""
            if execution_budget.work_left(self.timeout_s) <= self.timeout_s - tool_time.MOST_S:
                rest = ", ".join(f"{n} {str(s.get('action') or '')[:40] if isinstance(s, dict) else ''}".strip()
                                 for n, s in enumerate(steps[number - 1:], number))
                stopped = f"two minutes of work were used, so these steps were not started: {rest}"
                break
            executor = _BATCH_STEPS.get(action)
            if executor is None:
                stopped = f"step {number}: unknown action “{action[:40]}” ({', '.join(_BATCH_STEPS)})"
                nothing_ran = done == 0
                break
            call = {k: v for k, v in step.items() if k != "action"}
            call["app"] = name                      # one app per batch, whatever a step says
            result = await executor().execute(call)
            said = result.get("text") or result.get("error") or ""
            lines.append(f"{number}. {action}: {said}")
            if not result.get("ok") or result.get("outcome") not in _BATCH_GOES_ON:
                stopped = f"stopped at step {number} ({result.get('code') or result.get('outcome') or 'not done'})"
                nothing_ran = done == 0 and result.get("executed") is False
                break
            done += 1
        try:        # after Stop it sends nothing either (H3). In what is left of the call, so the steps are always told
            look = await execution_budget.own_work(lambda: DesktopLookExecutor().execute({"app": name}),
                                                   execution_budget.work_left(self.timeout_s) - _BATCH_ANSWER_S)
        except TimeoutError:
            look = {"error": "not read: no time was left for it. Look again (desktop_look) before the next step."}
        head = (f"Batch in {name}: {done} of {len(steps)} steps went through"
                + (f"; {stopped}" if stopped else "") + ".\n")
        out = {"ok": stopped is None, "external": True,
               "text": head + "\n".join(lines) + "\n\nThe window now:\n" + (look.get("text") or look.get("error") or ""),
               "summary": f"batch · {name} · {done}/{len(steps)}"[:200]}
        if stopped is not None:
            out["code"] = "batch_stopped"
            if nothing_ran:                 # every step before it went through is "done"; there were none
                out["executed"] = False
        if look.get("images"):
            out["images"], out["image_label"] = look["images"], look.get("image_label")
        return out


def _path_refused(raw: str) -> dict:
    """#1138: the one answer for a path `desktop_open` may not open, whether or not anything is there."""
    from server.services import hands_contract
    shown = hands_contract.shown_name(raw, 200, fallback="that path")
    return _not_run({"ok": False, "external": False, "code": "path_refused",
                     "error": f"desktop_open doesn't open {shown}: it is a credential file, Arslan's own data, another "
                              "app's private data or in a Trash, which Arslan never reads (or a relative path; give it "
                              "as ~/… or absolute). Ask the user to open it."})


#: #1138: the file types `desktop_open` opens on the app's own card, an ALLOW-list of plain documents and media that
#: macOS opens for viewing and that run no code (redesign after max round 2; round 1 listed what runs instead, and
#: missed `.term`, `.jar`, `.code-workspace`, the `*loc` pointers). The owner's decision of 2026-12-13: any other type
#: (`.html`, `.doc`, `.json`, `.py`…), a plain folder, and an app outside the system's Applications folders get a
#: once-only card that says so, rather than a refusal (`_EXECUTES`: what runs on open stays refused). 🔴 The risk named:
#: a sandboxed command can write any file in its working folder, and `desktop_open` hands it to an app outside the
#: sandbox. Each type with the content types (UTIs) an app's Info.plist may claim it by (`_claims`): its own and the
#: plain parents it conforms to. Never the catch-alls (`public.data`, `public.item`, `public.content`) or a wildcard
#: extension: an app that claims everything claims nothing here. iWork files only in their single-file form (a package
#: is refused); Keynote's `.key` is refused by the read rules as a credential-shaped name.
_TEXT, _IMAGE, _AUDIO, _MOVIE = ("public.plain-text", "public.text"), ("public.image",), \
    ("public.audio", "public.audiovisual-content"), ("public.movie", "public.audiovisual-content")
_SOURCE = ("public.source-code", *_TEXT)
_TYPES: dict[str, tuple[str, ...]] = {
    ".txt": ("public.utf8-plain-text", *_TEXT), ".text": _TEXT, ".log": ("com.apple.log", "public.log", *_TEXT),
    ".md": ("net.daringfireball.markdown", *_TEXT), ".markdown": ("net.daringfireball.markdown", *_TEXT),
    ".rtf": ("public.rtf", "public.text"),
    ".csv": ("public.comma-separated-values-text", "public.delimited-values-text", *_TEXT),
    ".tsv": ("public.tab-separated-values-text", "public.delimited-values-text", *_TEXT),
    ".pdf": ("com.adobe.pdf",),
    ".png": ("public.png", *_IMAGE), ".jpg": ("public.jpeg", *_IMAGE), ".jpeg": ("public.jpeg", *_IMAGE),
    ".gif": ("com.compuserve.gif", *_IMAGE), ".heic": ("public.heic", "public.heif-standard", *_IMAGE),
    ".heif": ("public.heif", "public.heif-standard", *_IMAGE), ".tif": ("public.tiff", *_IMAGE),
    ".tiff": ("public.tiff", *_IMAGE), ".bmp": ("com.microsoft.bmp", *_IMAGE), ".webp": ("org.webmproject.webp", *_IMAGE),
    ".mp3": ("public.mp3", *_AUDIO), ".m4a": ("com.apple.m4a-audio", "public.mpeg-4-audio", *_AUDIO),
    ".aac": ("public.aac-audio", *_AUDIO), ".wav": ("com.microsoft.waveform-audio", *_AUDIO),
    ".aif": ("public.aiff-audio", *_AUDIO), ".aiff": ("public.aiff-audio", *_AUDIO), ".flac": ("org.xiph.flac", *_AUDIO),
    ".mp4": ("public.mpeg-4", *_MOVIE), ".m4v": ("com.apple.m4v-video", *_MOVIE),
    ".mov": ("com.apple.quicktime-movie", *_MOVIE),
    ".docx": ("org.openxmlformats.wordprocessingml.document",),
    ".xlsx": ("org.openxmlformats.spreadsheetml.sheet",),
    ".pptx": ("org.openxmlformats.presentationml.presentation",),
    ".pages": ("com.apple.iwork.pages.sffpages", "com.apple.iwork.pages.pages"),
    ".numbers": ("com.apple.iwork.numbers.sffnumbers", "com.apple.iwork.numbers.numbers")}
_OPENABLE = frozenset(_TYPES)
#: Types off the list, with the UTIs an app may claim them by (any other off-list type: by its extension only).
_OFF_LIST_TYPES: dict[str, tuple[str, ...]] = {
    ".html": ("public.html",), ".htm": ("public.html",), ".xhtml": ("public.xhtml", "public.html"),
    ".svg": ("public.svg-image", *_IMAGE), ".xml": ("public.xml", *_TEXT), ".json": ("public.json", *_TEXT),
    ".yaml": ("public.yaml", *_TEXT), ".yml": ("public.yaml", *_TEXT),
    ".py": ("public.python-script", "public.script", *_SOURCE),
    ".js": ("com.netscape.javascript-source", "public.script", *_SOURCE),
    ".sh": ("public.shell-script", "public.script", *_SOURCE),
    ".c": ("public.c-source", *_SOURCE), ".h": ("public.c-header", *_SOURCE),
    ".swift": ("public.swift-source", *_SOURCE),
    ".doc": ("com.microsoft.word.doc",), ".xls": ("com.microsoft.excel.xls",),
    ".ppt": ("com.microsoft.powerpoint.ppt",),
    # A web address (the owner, 12-13): a card like a web page's; the browser that opens it is checked like any app.
    ".webloc": ("com.apple.web-internet-location",), ".url": ("com.microsoft.internet-shortcut",)}

#: #1138 (owner 12-13): what LaunchServices RUNS, or follows to something it may run, when it opens it, whatever app is
#: named: scripts and launchers (Terminal's, Java's), bundles, workflows, installers and profiles, location and link
#: files. Refused with or without a card: that is running a command, which run_command asks for on its own card.
#: Aliases (by their bookmark data) and files with an execute bit are refused too (`_look`).
_EXECUTES = frozenset({
    ".command", ".terminal", ".term", ".tool", ".jar", ".class", ".jnlp", ".war",
    ".app", ".workflow", ".action", ".prefpane", ".saver", ".appex", ".plugin", ".bundle", ".xpc", ".kext",
    ".qlgenerator", ".mdimporter", ".pkg", ".mpkg", ".mobileconfig", ".shortcut", ".scpt", ".scptd", ".applescript",
    ".fileloc", ".inetloc", ".vncloc", ".mailloc", ".afploc", ".ftploc", ".newsloc", ".atloc", ".nslloc"})
#: A Finder alias's bookmark data starts with this.
_ALIAS_MAGIC = b"book\x00\x00\x00\x00mark"


def _claims(info: dict | None, suffix: str) -> bool:
    """#1320 redesign review P1: the app's own Info.plist claims files of this type (`CFBundleDocumentTypes`: by UTI
    in `LSItemContentTypes`, or by extension in `CFBundleTypeExtensions`). Absent, malformed or claiming only a
    wildcard: False. An app's open-file handler is what runs: XQuartz's runs `<login shell> -c <path>`, so a document
    must go only to an app that says it reads that kind of document."""
    wanted_utis = {u.casefold() for u in (_TYPES.get(suffix) or _OFF_LIST_TYPES.get(suffix) or ())}
    wanted_ext = suffix.lstrip(".").casefold()
    types = (info or {}).get("CFBundleDocumentTypes")
    if not isinstance(types, list) or not wanted_ext:
        return False
    for entry in types:
        if not isinstance(entry, dict):
            continue
        utis, exts = entry.get("LSItemContentTypes"), entry.get("CFBundleTypeExtensions")
        if isinstance(utis, list) and any(isinstance(u, str) and u.casefold() in wanted_utis for u in utis):
            return True
        if isinstance(exts, list) and any(isinstance(e, str) and e.casefold() == wanted_ext for e in exts):
            return True
    return False


#: #1320 redesign review: apps that run what they open or reopen, beyond Hands' click-only tier (terminals, script and
#: code editors). desktop_open never opens them, with a file or without, on any card: that is what run_command's card
#: is for. By bundle id where it is known, and by name. XQuartz's open-file handler runs the path as a shell command.
#: The Codex app's bundle id, spelled in two parts: CAP8.1's guard (`test_cap8_1_import_connections`) holds that no
#: module but the import route names Codex's config folder, and it reads the id's last dot-part as that name.
_OPENAI_CODEX = "com.openai." "codex"
_ALSO_RUNS_COMMANDS_IDS = frozenset({
    "org.xquartz.x11", "org.macosforge.xquartz.x11", "com.apple.automator", "com.apple.shortcuts",
    "com.apple.scripteditor2", "co.zeit.hyper", "com.openai.chat", _OPENAI_CODEX, "org.python.pythonlauncher",
    "com.todesktop.230313mzl4w4u92"})                           # the last: Cursor's own id
#: Whole families, by bundle-id prefix (#1320 delta review: an exact id misses a channel or a fork's build).
_ALSO_RUNS_COMMANDS_PREFIXES = (
    "com.anthropic.", _OPENAI_CODEX, "dev.zed.", "com.vscodium", "com.exafunction.windsurf", "com.jetbrains.",
    "com.google.android.studio", "com.google.antigravity", "dev.kiro.", "com.trae.", "com.posit.positron",
    "com.microsoft.vscode", "dev.warp.", "com.mitchellh.ghostty", "com.googlecode.iterm2")
_ALSO_RUNS_COMMANDS_NAMES = frozenset({
    "xquartz", "x11", "automator", "shortcuts", "script editor", "antigravity", "claude", "claude duet", "aibo", "hyper",
    "windsurf", "vscodium", "kiro", "trae", "positron", "chatgpt", "codex", "android studio", "cursor",
    "python launcher"})
#: A file's DEFAULT app that RUNS the files it opens (the owner, 12-13: Terminal, iTerm, XQuartz, installers, Automator,
#: Java):
#: terminals, X11, installers and launchers, script runners. The file is then a program, whatever app is named: refused.
#: An editor (Xcode, VS Code, Cursor) or a CoreServices viewer (Archive Utility, CalendarFileHandler) as the default
#: app runs nothing it opens: the once-only card, naming it (the max review of 7da64cdf0). System Settings installs
#: what it opens (a profile, a pane).
_RUNS_FILES_IDS = frozenset({
    "com.apple.terminal", "com.googlecode.iterm2", "org.xquartz.x11", "org.macosforge.xquartz.x11",
    "com.apple.installer", "com.apple.automator", "com.apple.automator.runner", "com.apple.javalauncher",
    "com.apple.scripteditor2", "com.apple.scriptmenu", "org.python.pythonlauncher", "com.apple.shortcuts",
    "com.apple.systempreferences", "com.apple.settings", "co.zeit.hyper", "net.kovidgoyal.kitty",
    "org.alacritty", "com.github.wez.wezterm",
    # Installers that are some type's default app (measured in CoreServices): `.workflow`, `.mobileconfig`, `.ipa`.
    "com.apple.automatorinstaller", "com.apple.mcx.profilehelper", "com.apple.ipainstaller"})
#: Python Launcher by its own id above: IDLE (`org.python.IDLE`) is an editor.
_RUNS_FILES_PREFIXES = ("com.googlecode.iterm2", "dev.warp.", "com.mitchellh.ghostty", "com.apple.automator.")
_RUNS_FILES_NAMES = frozenset({
    "terminal", "iterm", "iterm2", "xquartz", "x11", "installer", "automator", "automator application stub",
    "script editor", "python launcher", "jar launcher", "javalauncher", "java", "hyper", "warp", "ghostty", "kitty",
    "alacritty", "wezterm", "automator installer", "profilehelper", "profile installer", "ios app installer"})


def _runs_commands(bundle_id: str, *names: str) -> bool:
    from server.services import hands_service
    bid = bundle_id.casefold()
    if bid in _ALSO_RUNS_COMMANDS_IDS or (bid and bid.startswith(_ALSO_RUNS_COMMANDS_PREFIXES)):
        return True
    return any(n and (n.casefold() in _ALSO_RUNS_COMMANDS_NAMES or hands_service.runs_commands(bundle_id, n))
               for n in names)


def _app_names(bundle: Path, info: dict | None) -> list[str]:
    from server.services import hands_service
    names = [bundle.stem]
    for key in ("CFBundleDisplayName", "CFBundleName"):
        if isinstance(v := (info or {}).get(key), str) and v.strip():
            names.append(v.strip())
    if shown := hands_service.display_name(bundle):
        names.append(shown)
    return names


def _default_app(handler: Path) -> tuple[str, str]:
    """#1138 (owner 12-13; the max review of 7da64cdf0): what the file's default app (`hands_service.default_handler`)
    means for opening it in another app, with that app's name as Finder shows it: "runs" (it runs the files it opens,
    `_RUNS_FILES_*`), "outside" (not an installed app nor one of macOS's own: a `.app` in a working folder or a
    download), "card" (an editor, a CoreServices viewer: the once-only card names it) or "ok". Blocking: run it off
    the event loop."""
    from server.services import hands_service
    info = hands_service.app_info(handler)
    bid = str((info or {}).get("CFBundleIdentifier") or "").casefold()
    names = _app_names(handler, info)
    if (bid in _RUNS_FILES_IDS or (bid and bid.startswith(_RUNS_FILES_PREFIXES))
            or any(n.casefold() in _RUNS_FILES_NAMES for n in names)):
        return "runs", names[-1]
    if not hands_service.installed_location(handler) and not hands_service.system_app(handler):
        return "outside", names[-1]
    if hands_service.system_app(handler) and not hands_service.installed_location(handler):
        return "card", names[-1]                        # CoreServices: Archive Utility, CalendarFileHandler
    return ("card" if _runs_commands(bid, *names) else "ok"), names[-1]


def _tail(text: str, limit: int) -> str:
    """A path cut from its start, so its end (the app's own folder name) always shows."""
    return text if len(text) <= limit else "…" + text[-(limit - 1):]


def _default_app_refused(path: Path, verdict: str, name: str, handler: Path) -> dict:
    """The default app runs the files it opens, or isn't installed: said as it is (`open -a` would open it in the app
    named; it is refused because what the file is for, here, is to be run)."""
    from server.services import hands_contract
    shown = hands_contract.shown_name(path.name, 120, fallback="a file with no visible name")
    from server.registry.file_tools import _home_rel
    app = (f"{hands_contract.shown_name(name, 60, fallback='an app with no visible name')} "
           f"({_tail(hands_contract.shown_name(_home_rel(handler), None, fallback='?'), 80)})")
    if verdict == "runs":
        why = (f"this Mac's default app for it is {app}, which runs the files it opens, so it is treated as a "
               "program. To run it, use run_command, which asks on its own card; to read it, use read_file.")
    else:
        why = (f"this Mac's default app for it is {app}, an app that isn't installed (not in an Applications "
               "folder nor one of macOS's own), so it is treated as that app's file. Read it with read_file.")
    return _not_run({"ok": False, "external": False, "code": "runs_code",
                     "error": f"desktop_open doesn't open {shown}: {why}"})


def _not_openable(path: Path, why: str = "") -> dict:
    from server.services import hands_contract
    shown = hands_contract.shown_name(path.name, 120, fallback="a file with no visible name")
    return _not_run({"ok": False, "external": False, "code": "not_openable",
                     "error": f"desktop_open doesn't open {shown}{why}. It opens a file in an app, or shows a plain "
                              "folder in Finder; never a package, a FIFO or a device. Read a file with read_file."})


def _runs_code(path: Path, why: str = "") -> dict:
    from server.services import hands_contract
    shown = hands_contract.shown_name(path.name, 120, fallback="a file with no visible name")
    return _not_run({"ok": False, "external": False, "code": "runs_code",
                     "error": f"desktop_open doesn't open {shown}{why}: it is a program, a bundle or a pointer to "
                              "something else (an alias, a location file), which opening it runs or follows. To run "
                              "it, use run_command, which asks on its own card."})


def _look(path: Path) -> str:
    """#1138: what is at `path`, through a descriptor opened with no link on the path and non-blocking (round 2 P2: a
    FIFO read on the event loop hung the server), as `workspace_paths.open_checked` opens: "file" (regular, no execute
    bit, not an alias), "absent", "executes" (an execute bit, an alias, a bundle), "folder" (a plain one), "package"
    (a folder with an extension, which macOS may treat as one item), "key" (a service account's key, whatever its name),
    "other" (a FIFO, a device, a link, unreadable).
    Blocking I/O: run it off the event loop."""
    from server.services import workspace_paths
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | workspace_paths._NOFOLLOW_OPEN)
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "other"
    try:
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode):
            try:
                inside = set(os.listdir(fd))
            except OSError:
                return "other"
            if "Contents" in inside or path.suffix.lower() in _EXECUTES:
                return "executes"                       # an app or another bundle (`Contents/Info.plist`, `MacOS`)
            return "package" if path.suffix else "folder"
        if not stat.S_ISREG(info.st_mode):
            return "other"
        if info.st_mode & 0o111:
            return "executes"                           # opened, it runs in Terminal
        if os.pread(fd, len(_ALIAS_MAGIC), 0) == _ALIAS_MAGIC:
            return "executes"                           # a Finder alias: opened, LaunchServices follows it
        return "key" if workspace_paths.holds_key_json(fd) else "file"
    except OSError:
        return "other"
    finally:
        os.close(fd)


def _verdict(path: Path, seen: str) -> dict | None:
    if seen == "absent":
        return _not_run({"ok": False, "external": False, "code": "no_such_file",
                         "error": f"There is nothing at {path}. Check the path (list_dir shows a folder)."})
    if seen == "executes":
        return _runs_code(path)
    if seen == "key":
        return _path_refused(str(path))
    if seen == "package":
        return _not_openable(path, " (a package: macOS treats such a folder as one item)")
    if seen == "other":
        return _not_openable(path, " (it can't be opened as a file: a link, a FIFO or a device, or not readable)")
    return None


#: Files that hold a web address (the max review of 7da64cdf0, (a)): the card shows the address and `open` gets it.
_WEB_ADDRESS_FILES = frozenset({".webloc", ".url"})
_WEB_FILE_MAX = 64 * 1024
#: The longest address opened: the card shows it whole (a tail cut off the card was still opened: the delta review).
_WEB_ADDRESS_MAX = 2000


def _web_address(path: Path) -> str | None:
    """The address a `.webloc` (a property list's `URL`) or a `.url` (its `URL=` line) holds, read through a
    descriptor opened as `_look` opens (no link, non-blocking), at most 64 KiB; None when there is none or it can't
    be read. Blocking: run it off the event loop."""
    import plistlib
    from server.services import workspace_paths
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | workspace_paths._NOFOLLOW_OPEN)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.pread(fd, _WEB_FILE_MAX + 1, 0)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > _WEB_FILE_MAX:
        return None
    if path.suffix.lower() == ".webloc":
        try:
            held = plistlib.loads(data)
        except Exception:  # noqa: BLE001 — fails closed: a malformed plist (any parser error) is "no address", refused
            return None
        url = held.get("URL") if isinstance(held, dict) else None
        return url if isinstance(url, str) else None
    for line in data.decode("utf-8", "replace").splitlines():
        if line[:4].casefold() == "url=":
            return line[4:].strip()
    return None


def _web_address_refusal(path: Path, url: str | None) -> dict | None:
    """Only an http or https address, in plain printable ASCII (a non-ASCII host only as its punycode), with a host
    and no user part, no backslash, at most `_WEB_ADDRESS_MAX` characters, all shown on the card. `file://` would let a
    browser show a file past the read rules; any other scheme can start an app (one Spotlight registered from a
    working folder among them); a hidden or look-alike character, a user part or a backslash
    (`https://evil.example\\@www.apple.com/`) could make the address read as another host than the one opened."""
    from urllib.parse import urlsplit
    if not url:
        return _not_openable(path, " (it holds no web address)")
    try:
        parts = urlsplit(url)
    except ValueError:
        parts = None
    plain = url.isascii() and all(33 <= ord(c) < 127 for c in url)
    if (not plain or parts is None or parts.scheme.casefold() not in ("http", "https") or not parts.hostname
            or "@" in parts.netloc or "\\" in url):
        return _not_openable(path, " (it holds an address that isn't a plain http or https one: desktop_open opens "
                                   "only web pages, never a file:// address or an address that starts an app)")
    if len(url) > _WEB_ADDRESS_MAX:
        return _not_openable(path, f" (its web address is longer than {_WEB_ADDRESS_MAX} characters, more than the "
                                   "card shows)")
    return None


#: Names on an open card are never cut (the cloud audit of cc1d1311: three files cut alike gave one card, and each yes
#: opened another path). The phone and the island show a desktop_open card for viewing only (#1343).


async def _readable(raw: str):
    """(resolved path, outside, refusal). Inside read_file's roots, read_file's own rules
    (`workspace_paths.resolve_for_read`): (path, False, None) or a refusal. Outside them, as Claude Code asks for a read
    outside its folders: (path, True, None), for a card of its own, unless it is closed to reads everywhere: a
    credential-shaped name, Arslan's own data, the user's secrets, another app's listed data, a Trash or verify's area
    (`command_sandbox.closed_to_reads`), judged by identity. Looks at nothing on disk but to resolve links, as read_file
    does. Stricter than read_file in one way: another app's listed private data is refused rather than asked on
    read_file's once-only card, since an app's grant here is kept per app (#1138)."""
    from server.registry import file_tools
    from server.services import command_sandbox, workspace_paths
    roots, base = await file_tools._read_ctx()
    try:
        # Off the event loop, as `outside` below: resolving a path may wait on the disk it names (an external disk can
        # stall for minutes)
        path = await asyncio.to_thread(workspace_paths.resolve_for_read, raw, roots, base=base)
    except (workspace_paths.AppData, workspace_paths.ArslanData, workspace_paths.SecretFile):
        return None, False, _path_refused(raw)
    except workspace_paths.PathEscape:
        pass
    else:
        # The cloud audit of cc1d1311: a file the file tools give the model only as its masked view (#1322: a
        # project's `.env`/`.env.*`, the user's credential files) would show whole in an app. Refused, by read_file's
        # own test (`file_tools._hidden`), so the two can't drift.
        if await asyncio.to_thread(file_tools._hidden, path, raw, base):
            return None, False, _path_refused(raw)
        return path, False, None
    text = raw.strip()
    if not (text.startswith("~") or text.startswith("/")):
        return None, False, _path_refused(raw)
    from server.services.sandbox_profile import is_trash, unreachable_trash

    def outside() -> tuple[Path, bool]:
        path = Path(text).expanduser().resolve()
        closed = [*command_sandbox.closed_to_reads(), *command_sandbox.unread_secrets()]
        try:
            refused = workspace_paths.goes_by(path, workspace_paths.is_secret_name) or \
                workspace_paths.goes_by(path, workspace_paths.is_masked_name) or \
                workspace_paths.is_masked_name(Path(text).name) or is_trash(path) or \
                any(workspace_paths._within(path, c) for c in closed if not unreachable_trash(c))
        except workspace_paths.PathEscape:
            refused = True                  # can't be told apart from a closed folder: refused, with the one answer
        return path, refused

    path, refused = await asyncio.to_thread(outside)
    if refused:
        return None, False, _path_refused(raw)
    return path, True, None


class DesktopOpenExecutor:
    """Hands v2 §5.2, §15 A18: open an app — or a file in an app — in the background (`open -g`:
    behind the user's windows, never activated). The never-list is refused before anything starts;
    opening asks once, and that answer is also the app's acting grant. A running app with no window
    is asked for one, still in the background (macOS' reopen). If the window lands on another
    desktop, the next look or action goes there (with the user's borrow switch).

    #1138 (owner 12-13): a plain document in an app of the system's Applications folders that claims its type asks
    the app's card, as above. A file of another type, a plain folder (shown in Finder), a file outside the readable
    folders and an app outside the system's Applications folders ask a once-only card that says which, which no
    grant, mode or Full access answers (`hard_rules.never_auto`) and whose yes keeps no grant. What runs when it is
    opened, and an app that runs commands, are refused on any card: run_command asks for those."""
    key = "desktop_open"
    timeout_s = RUN_S

    async def execute(self, args: dict) -> dict:
        from server.services import hands_contract, hands_service
        args = dict(args or {})
        name = _app_arg(args)
        if name is None:
            return _bad_request("app required (the app's name, as in /Applications)")
        path = folder = None
        outside = False
        seen = None
        unclaimed = no_handler = False
        web = None                                      # the address a .webloc/.url holds: shown, and what opens
        default_app = ""                                # an editor or a system viewer as the file's default app
        finder = name.strip().removesuffix(".app").strip().casefold() == "finder"
        if args.get("path"):
            raw = str(args["path"])
            # #1138: read_file's rules first, before anything looks at the disk (an app shows what it opens, so
            # opening is reading). A closed path (credentials, Arslan's data, another app's data, a Trash) gets one
            # answer whether it is there or not. One outside the readable folders asks a card of its own (`outside`).
            path, outside, refused = await _readable(raw)
            if refused is not None:
                return refused
            if path.suffix.lower() == ".app":
                # The owner (12-13): an installed app is opened as itself, on its card; a `.app` anywhere else
                # (downloaded, in a working folder) is a program to run, which run_command asks for.
                found = (await asyncio.to_thread(hands_service.installed_app, path.stem)
                         or await asyncio.to_thread(hands_service.other_app, path.stem))
                if found is None or os.path.realpath(found) != os.path.realpath(path) or not await asyncio.to_thread(
                        hands_service.installed_location, path):
                    return _runs_code(path, " (an app that isn't installed in an Applications folder)")
                name, path, outside, finder = path.stem, None, False, False
        if path is not None:
            if path.suffix.lower() in _EXECUTES:                # by name: an outside path too, before its card
                return _runs_code(path)
            if not outside:                                     # outside, the disk is looked at only after the card
                seen = await asyncio.to_thread(_look, path)
                if (refused := _verdict(path, seen)) is not None:
                    return refused
                if (seen == "folder") != finder:
                    return _not_openable(path, " (a folder is shown in Finder: give app Finder)" if seen == "folder"
                                         else " in Finder (give the app that opens it)")
            elif finder and path.suffix:
                return _not_openable(path, " in Finder (give the app that opens it)")
            if path.suffix.lower() in _WEB_ADDRESS_FILES:
                if outside:
                    # Outside, nothing is read before the card, so the card couldn't show the address it opens.
                    return _not_openable(path, " (a web address file outside the folders Arslan reads: the card "
                                               "couldn't show its address)")
                web = await asyncio.to_thread(_web_address, path)
                if (refused := _web_address_refusal(path, web)) is not None:
                    return refused
            from server.registry.file_tools import _home_rel
            folder = hands_contract.shown_name(_home_rel(path.parent), None,
                                               fallback="a folder with no visible name")
        elif finder:
            return _not_run({"ok": False, "external": False, "code": "app_not_found",
                             "error": "desktop_open opens Finder only to show a folder: give its path."})
        conversation_id, job_id = _conversation_and_job()
        if job_id is None and not _in_a_conversation():
            return _not_run({"ok": False, "external": False, "code": "no_one_to_ask",
                             "error": "Opening a Mac app needs a conversation to ask the user in."})
        if not desktop_available():
            return _unavailable()
        stop = _stopped(job_id)
        if stop is not None:
            return stop
        if hands_service.never_touched(name):
            return _failed(hands_contract.Result(ok=False, code="app_denied", refused=True), app=name)
        showing_folder = finder and path is not None
        # #1138: the app is a NAME, never a path. From the system's Applications folders (`_OPEN_APP_DIRS`; a link
        # there only into a cryptex), as before; else (owner 12-13) from ~/Applications or a folder one down in either
        # (`other_app`: Setapp, Adobe), on a once-only card that says where it is. Never CoreServices (Finder hands a
        # file to its default app; JavaLauncher runs `java -jar`): Finder only shows a plain folder, with `open -R`.
        # `open` always gets `-a <bundle>`, so neither a default handler nor a file's OpenWith attribute picks the app.
        bundle = info = None
        standard = True
        own_name = "Finder"
        if not showing_folder:
            bundle = await asyncio.to_thread(hands_service.installed_app, name)
            if bundle is None:
                bundle = await asyncio.to_thread(hands_service.other_app, name)
                standard = False
            if bundle is None:
                return _not_run({"ok": False, "external": False, "code": "app_not_found",
                                 "error": f"No app named {hands_contract.shown_name(name)} is in /Applications, "
                                          "/System/Applications or ~/Applications. desktop_open takes an app's name, "
                                          "never a path."})
            info = await asyncio.to_thread(hands_service.app_info, bundle)
            bundle_id = str((info or {}).get("CFBundleIdentifier") or "")
            names = await asyncio.to_thread(_app_names, bundle, info)
            own_name = names[-1]                  # as Finder shows it (localized), else its plist's, else the file's
            if _runs_commands(bundle_id, *names):
                # A terminal, a script or code editor, XQuartz: it runs what it is handed, or what it reopens.
                return _not_run({"ok": False, "external": False, "code": "runs_code",
                                 "error": f"desktop_open doesn't open {hands_contract.shown_name(own_name)}: it runs "
                                          "commands. Use run_command, which asks on its own card."})
            # The #1320 delta review: an app that doesn't list the type (Photos lists only `*`, Mail `public.item`)
            # is asked on the once-only card, never refused for it alone.
            unclaimed = path is not None and not _claims(info, path.suffix.lower())
            if path is not None and not outside:
                handler = await asyncio.to_thread(hands_service.default_handler, path)
                verdict, handler_name = (await asyncio.to_thread(_default_app, handler) if handler is not None
                                         else ("ok", ""))
                if verdict in ("runs", "outside"):
                    return _default_app_refused(path, verdict, handler_name, handler)
                if verdict == "card":
                    default_app = hands_contract.shown_name(handler_name, None, fallback="an unnamed app")
                no_handler = handler is None
        else:
            bundle_id = "com.apple.finder"
        running, _ = await _resolve_app(name, job_id) if not showing_folder else (None, None)
        if running is not None and str(running.get("bundle_id") or "") != bundle_id:
            # #1320 delta review: a running app is the one `open -a` gets only if it is that bundle's own id; a planted
            # copy named like a granted app never inherits its grant.
            running = None
        identity = running or {"name": own_name, "bundle_id": bundle_id or f"path:{bundle}"}
        reopen = False
        if running is not None and path is None:
            # Its windows, without going anywhere for them (borrow off for this question).
            windows = await _hands("list_windows", {"app": _target(running), "borrow": False}, job_id=job_id)
            if windows.code == "window_elsewhere":
                return {"ok": True, "external": False, "outcome": "no_effect",
                        "text": f"{running['name']} is running with its windows on another desktop. Look at it or "
                                "act in it as usual: Arslan goes to that desktop (the screen edge glows) and comes "
                                "back when the work ends."}
            if windows.ok and (windows.data or []):
                return {"ok": True, "external": False, "outcome": "no_effect",
                        "text": f"{running['name']} is already running with a window. Look at it with desktop_look."}
            reopen = True                       # running with no window: ask it for one
        started = time.monotonic()
        # P3-3: a name of only control or bidi characters is said as such, never as nothing.
        file_shown = ""
        if path is not None:                # whole: the card names the path that opens
            file_shown = hands_contract.shown_name(path.name, None, fallback="a file with no visible name")
        # The card says what happens: the app named is the app that opens it (`-a <bundle>`).
        app_shown = hands_contract.shown_name(own_name, None, fallback="an app")
        shown = f"{file_shown} in {app_shown}" if path is not None else app_shown
        off_list = path is not None and not showing_folder and path.suffix.lower() not in _OPENABLE
        once = outside or off_list or showing_folder or not standard or unclaimed or no_handler or bool(default_app)
        if showing_folder:
            what = f"show the folder {file_shown} (in {folder}) in Finder"
        elif web is not None:
            what = f"open {web} (the web address in {file_shown}) in {app_shown}"
        elif path is not None:
            what = f"open {file_shown} (in {folder}) in {app_shown}"
        else:
            what = f"open {app_shown}"
        app_at = ""
        if not standard:
            # Where it is, as a path: a name its bundle gives itself never stands alone (the max review of 7da64cdf0).
            from server.registry.file_tools import _home_rel
            app_at = hands_contract.shown_name(_home_rel(bundle), None, fallback="an app folder with no visible name")
        warnings = ([f"the app is at {app_at}" if app_at else None,
                     "file outside the folders Arslan reads" if outside else None,
                     "this type can run code" if off_list and web is None else None,
                     "the app doesn't list this type" if unclaimed else None,
                     "macOS names no default app for it" if no_handler else None,
                     f"its default app here is {default_app}" if default_app else None])
        warned = "; ".join(w for w in warnings if w)
        # The detail is the whole card on the Mac, every name whole. The phone and the island show a desktop_open card
        # for viewing only, answered on the Mac (#1343); its frame target is the text cut at 300 characters.
        if once:
            words = f"{what[:1].upper()}{what[1:]}?{f' Note: {warned}.' if warned else ''} This once; no grant is kept."
        else:
            words = (f"Arslan wants to {what} in the background (behind your windows) for this, and then look, "
                     f"click, type and choose in it. Deleting, sending and paying still ask every time.")
        decision = await _decide_app(
            {"name": str(identity.get("name") or name), "bundle_id": str(identity.get("bundle_id") or name)},
            words, step="open", once=once, frame_target=words if once else "")
        if not decision.allowed:
            _trace("open", name, "declined" if decision.by == "user" else decision.by, started)
            return _no(decision, f"opening {name}")
        if (stop := _stopped(job_id)) is not None:   # Stop while the card waited
            return stop
        if path is not None:
            # #1138: judged again after the card, which can wait minutes: a file or a folder on its way swapped for a
            # link meanwhile resolves elsewhere and is refused. What `open` gets is the checked path. Not closed: a
            # swap after this, while `open`, LaunchServices and the app resolve it (SECURITY.md).
            again, again_outside, refused = await _readable(raw)
            if refused is None and (again != path or again_outside != outside):
                refused = _path_refused(raw)
            if refused is not None:
                _trace("open", name, "path_changed", started)
                return refused
            seen = await asyncio.to_thread(_look, path)     # outside: told only now, after the user's yes
            refused = _verdict(path, seen)
            if refused is None and (seen == "folder") != showing_folder:
                refused = _not_openable(path, " (it changed while the card waited)")
            if refused is None and not showing_folder:
                # Asked again: an "Open with" attribute set while the card waited counts (outside: asked only now).
                handler = await asyncio.to_thread(hands_service.default_handler, path)
                if handler is not None:
                    verdict, handler_name = await asyncio.to_thread(_default_app, handler)
                    if verdict in ("runs", "outside"):
                        refused = _default_app_refused(path, verdict, handler_name, handler)
                    elif verdict == "card" and not once:
                        # The app's own card (whose yes is kept) said nothing of another default app.
                        refused = _not_openable(path, " (its default app changed while the card waited)")
            if refused is None and web is not None and await asyncio.to_thread(_web_address, path) != web:
                refused = _not_openable(path, " (its web address changed while the card waited)")
            if refused is not None:
                _trace("open", name, "not_openable", started)
                return refused
        if showing_folder:
            argv = ["/usr/bin/open", "-g", "-R", str(path)]        # reveal it: Finder opens nothing in it
        else:
            # A web address file: the address the card showed, checked as http(s), never the file (`open` takes
            # neither as an option: a path is absolute, an address starts with its scheme).
            argv = ["/usr/bin/open", "-g", "-a", str(bundle)] + (
                [web] if web is not None else [str(path)] if path is not None else [])
        # In `/`: `open` takes an argument that names a file relative to its working folder as that file (an
        # address included), and the server's working folder may be one a command writes.
        process = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, cwd="/")
        if await process.wait() != 0:
            _trace("open", name, "not_found", started)
            return _not_run({"ok": False, "external": False, "code": "app_not_found",
                             "error": f"macOS could not open {shown}. Check the app's name (desktop_apps lists "
                                      "running apps) and the path."})
        if showing_folder:
            _trace("open", name, "ok", started)
            return {"ok": True, "external": False, "outcome": "done",
                    "text": f"Showed {path.name} in Finder in the background. Look at it with desktop_look.",
                    "summary": "open · Finder"}
        app = running
        for _ in range(40 if running is None else 0):     # up to ten seconds for a new app to start
            app, failure = await _resolve_app(name, job_id)
            if app is not None or (failure is not None and failure.code == "app_denied"):
                break
            await asyncio.sleep(0.25)
        if app is None:
            _trace("open", name, "not_listed", started)
            return {"ok": True, "external": False, "outcome": "sent_unconfirmed",
                    "text": f"Asked macOS to open {shown}; it is not running yet. Look again in a moment."}
        _trace("open", app, "ok", started)
        done = (f"Opened {path.name} in {app['name']}" if path is not None
                else f"Asked {app['name']} for a window" if reopen else f"Opened {app['name']}")
        return {"ok": True, "external": False, "outcome": "done",
                "text": f"{done} in the background. Look at it with desktop_look before acting; if its window "
                        "is on another desktop, Arslan goes there by itself (the screen edge glows) and comes back.",
                "summary": f"open · {app['name']}"[:200]}


_TIER_WORDS = {"full": "look and act", "look_only": "look only (a browser)",
               "click_only": "look, click and scroll only (runs commands)"}


class DesktopAccessExecutor:
    """Hands v2 §7.2: one card for several apps (instead of one card per app as each is first used).
    Allow = looking at each in this conversation, and acting in each in this piece of work (a chat
    reply, or the background job); apps on the never-list are left out and said."""
    key = "desktop_access"
    timeout_s = 2 * RUN_S

    async def execute(self, args: dict) -> dict:
        from server.services import hands_contract, hands_service, permissions
        args = dict(args or {})
        names = [str(n).strip()[:120] for n in args.get("apps") or [] if str(n).strip()][:8] \
            if isinstance(args.get("apps"), list) else []
        why = " ".join(str(args.get("why") or "").split())[:300]
        if not names or not why:
            return _bad_request("apps (1 to 8 app names) and why (what you will do, in words) are required")
        if not desktop_available():
            return _unavailable()
        conversation_id, job_id = _conversation_and_job()
        if conversation_id is None:
            return _not_run({"ok": False, "external": False, "code": "no_one_to_ask",
                             "error": "Asking for apps needs a conversation to ask the user in."})
        found, skipped = [], []
        for name in names:
            app, failure = await _resolve_app(name, job_id)
            if app is None:
                skipped.append(f"{hands_contract.shown_name(name)} ({failure.code if failure else 'not running'})")
            elif not app["name"]:
                # No bundle id and not one visible character: the card naming several apps had only Hands' raw
                # name to name it by (⓪Plan's review of #565). Left out and said; its own card still asks.
                skipped.append("an app with no visible name (no_visible_name)")
            elif all(_target(a) != _target(app) for a in found):     # two apps with no bundle id are two apps
                found.append(app)
        if not found:
            return _not_run({"ok": False, "external": False, "code": "no_apps",
                             "error": "None of these can be used: " + "; ".join(skipped)})
        # One card for the apps not allowed yet (decide_many: one kind; those a rule or grant already
        # allows are left off it); one answer covers every app shown (0.1.61 §A11).
        await hands_service.migrate_always()
        shown = [hands_contract.shown_name(a["name"]) for a in found]      # never a line of its own
        lang = await _language()
        requests = [_app_request(a, f"· {n} — {_TIER_WORDS.get(str(a.get('tier') or 'full'), 'look and act')}",
                                 step="access", lang=lang) for a, n in zip(found, shown)]
        # The title is Arslan's words; the model's why rides on its own and the card shows it as the model's
        # (⓪Plan's review of #548: it was in the title, which the web showed as the heading the user approves).
        # ACM: in the user's language; the model's texts name it in English.
        from server.services import card_purpose
        apps = ", ".join(shown)[:_ACCESS_APPS_MAX]
        decisions = await permissions.decide_many(
            requests, _context(), why=why[:150], title=card_purpose.heading("appsAccess", lang, apps=apps),
            model_title=card_purpose.heading("appsAccess", "en", apps=apps))
        refused = next((d for d in decisions if not d.allowed), None)
        if refused is not None:
            return _no(refused, "these apps")
        text = "Allowed: " + ", ".join(shown) + "."
        if skipped:
            text += " Not included: " + "; ".join(skipped) + "."
        return {"ok": True, "external": False, "outcome": "done", "text": text,
                "summary": f"access · {len(found)} apps"}
