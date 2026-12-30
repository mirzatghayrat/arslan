"""Builders for WebSocket JSON messages (single source of truth for the wire format)."""
from __future__ import annotations

import json
import re
from typing import Any


#: The most places a message may have (the window's `MOST_PLACES`, web/src/lib/cameIn.ts).
MOST_PLACES = 200
#: Of a message's attached files: the most, the longest name, and how one can have been read when it wasn't read whole.
MOST_ATTACHED, LONGEST_NAME = 20, 255
ATTACHED_STATUS = ("truncated", "empty", "image_unavailable")
_LINK = re.compile(r"(https?://)(?:[^/?#]*@)?([^?#]*)", re.IGNORECASE)


def came_in(frame: dict[str, Any]) -> tuple[str | None, str | None]:
    """How the user's message came in, as the client that sent this `user_message` says: `ArslanMessage.came_in` and
    `pasted_at`. Only the exact known values are taken, and places only with "mixed", which needs them: sorted, none
    over another, inside the text as it is stored (`_whole`: ws/arslan `_files_apart`). With places that don't fit, some
    of it isn't the user's and it isn't clear which: "mixed" without them. Anything else, or nothing, is not known."""
    said, places = frame.get("came_in"), frame.get("pasted_at")
    if said != "mixed":
        return (said if said in ("typed", "pasted", "spoken") and places is None else None), None
    if not isinstance(places, list) or not 0 < len(places) <= MOST_PLACES:
        return "mixed", None
    last = 0
    for place in places:
        if not isinstance(place, list) or [type(n) for n in place] != [int, int] or not last <= place[0] < place[1]:
            return "mixed", None
        last = place[1]
    fits = last <= len(str(frame.get("_whole") or frame.get("content") or ""))
    return "mixed", json.dumps(places) if fits else None


def attached(frame: dict[str, Any]) -> list[dict[str, str]]:
    """The files the user attached to this `user_message`, in order, as the history row gives them back: each one's name,
    or the link it was read from, on one line and never the path of a file, and `status` when it wasn't read whole. What
    isn't a named file is left out, and a status that isn't known. A link goes without what can hold a key (its query, its
    fragment, a sign-in before its host): the row stays when a run's details are erased."""
    from server.services.phone_stats import clean_text
    files = frame.get("attached")
    out = []
    for file in files if isinstance(files, list) else ():
        name = file.get("name") if isinstance(file, dict) else None
        if not isinstance(name, str):
            continue
        link = _LINK.match(name)
        name = link[1] + link[2] if link else re.split(r"[/\\]", name)[-1]
        if name := clean_text(name)[:LONGEST_NAME]:
            status = file.get("status")
            out.append({"name": name, **({"status": status} if status in ATTACHED_STATUS else {})})
    return out[:MOST_ATTACHED]


def stream_start(message_id: int, run_id: int | None = None) -> dict[str, Any]:
    # run_id (S3-M1): only on recorded runs — the cancel target for POST /runs/{id}/cancel.
    # Key omitted when unset so unrecorded streams stay byte-identical.
    frame: dict[str, Any] = {"type": "stream_start", "message_id": message_id}
    if run_id is not None:
        frame["run_id"] = run_id
    return frame


def stream_chunk(content: str) -> dict[str, Any]:
    return {"type": "stream_chunk", "content": content}


def stream_end(message_id: int) -> dict[str, Any]:
    return {"type": "stream_end", "message_id": message_id}


def message(message_id: int, content: str, role: str = "assistant") -> dict[str, Any]:
    return {"type": "message", "message_id": message_id, "content": content, "role": role}


def error(code: str, msg: str, recoverable: bool = False) -> dict[str, Any]:
    return {"type": "error", "code": code, "message": msg, "recoverable": recoverable}


def ping(ts: int) -> dict[str, Any]:
    return {"type": "ping", "ts": ts}


def run_in_progress(run_id: int, age_ms: int) -> dict[str, Any]:
    """S3-M2 reattach: announces an in-flight run to a (re)connecting socket.
    The frames that follow are that run's journal REPLAY, after which the live
    stream continues on the same socket — the client flips straight back into
    streaming state with run_id as its cancel handle. `age_ms`: how long ago the
    run began, so the window's timer goes on instead of starting again."""
    return {"type": "run_in_progress", "run_id": run_id, "age_ms": age_ms}


def stream_start_src(source: str, spawn_id: int | None = None,
                     run_id: int | None = None, answers: str | None = None) -> dict[str, Any]:
    # run_id (S3-M1): only on recorded runs — the cancel target for POST /runs/{id}/cancel.
    # Key omitted when unset so unrecorded streams stay byte-identical.
    frame: dict[str, Any] = {"type": "stream_start", "source": source, "spawn_id": spawn_id}
    if run_id is not None:
        frame["run_id"] = run_id
    if answers is not None:             # the message the turn is about, by its window's id (`steering.answers`)
        frame["answers"] = answers
    return frame


def fact_saved(content: str, sensitive: bool, entry_id: str | None = None,
               version: int | None = None, reply_message_id: int | None = None, replaced: bool = False,
               out_of_view: bool = False, taken_out: bool = False) -> dict[str, Any]:
    """D1 (0.1.55): carries the entry id and version, so the chat's quiet line can
    Undo exactly that entry (DELETE at the version it was created with). K2b: and the reply
    its turn ended with, so the window puts the line under it even once the next message is
    in (facts are looked for after the turn). The window's frame only: the phone never gets it. `replaced`: it took an
    older note's place, so the Undo puts that one back instead. `out_of_view`: they asked for it, and no turn sees it by itself.
    `taken_out`: they asked to have it out of the set that every turn sees."""
    frame: dict[str, Any] = {"type": "fact_saved", "content": content, "sensitive": sensitive}
    if replaced:
        frame["replaced"] = True
    if out_of_view:
        frame["out_of_view"] = True
    if taken_out:
        frame["taken_out"] = True
    if entry_id:
        frame["entry_id"] = entry_id
    if version is not None:
        frame["version"] = version
    if reply_message_id is not None:
        frame["reply_message_id"] = reply_message_id
    return frame


def tool_call(tool: str, args_summary: str, call: int | None = None, why: str | None = None) -> dict[str, Any]:
    frame: dict[str, Any] = {"type": "tool_call", "tool": tool, "args_summary": args_summary}
    if isinstance(call, int):
        frame["call"] = call          # v0.1.66 reply area: Arslan's serial for this call (run_trace), the row's key
    if isinstance(why, str) and why:
        frame["why"] = why            # v0.1.66 reply area: a command's reason, the running block's top line
    return frame


def tool_result(tool: str, ok: bool, summary: str, artifact: dict | None = None,
                artifacts: list[dict] | None = None, *, call: int | None = None,
                sandbox_denied: bool = False, exit_code: int | None = None,
                pictures: list[dict] | None = None, refused: str | None = None) -> dict[str, Any]:
    frame: dict[str, Any] = {"type": "tool_result", "tool": tool, "ok": ok, "summary": summary}
    if refused:
        frame["refused"] = refused        # it never ran (a card's no or no answer, a gate): the refusal's code
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        frame["exit_code"] = exit_code    # v0.1.66 reply area: the command ran (a card's No leaves none)
    if isinstance(call, int):
        frame["call"] = call
    if sandbox_denied:
        frame["sandbox_denied"] = True    # v0.1.66 reply area: the sandbox stopped this command (terminal_exec)
    if artifact is not None:
        frame["artifact"] = artifact
    if artifacts:
        frame["artifacts"] = artifacts
    if pictures:
        frame["pictures"] = pictures      # what a connected server's tool returned: shown, never a deliverable
    return frame


def propose_run_command(call_id: str, command: str, argv: list[str], reason: str = "",
                        remote_host: str | None = None,
                        fingerprints: list[str] | None = None,
                        rule: str | None = None,
                        sandbox: str | None = None, why: str = "",
                        network: bool = False, rules: list[str] | None = None,
                        unreadable: str = "", outside: bool = False) -> dict[str, Any]:
    """Arslan proposes running ONE command. Emitting this frame runs NOTHING — the
    frontend renders a confirm card showing the full command; only the user's
    `confirm_run_command {call_id}` lets it execute (or `cancel_run_command`).

    `reason` says why it asks (0.1.48: the terminal rule, e.g. "sends email"); `rule`
    is what "don't ask again" would remember, so the card can name it.
    `remote_host` non-empty means the command runs on ANOTHER machine (P3b), and the
    card must say so. `fingerprints` are that machine's host keys.
    `sandbox` (0.1.51 P3) is "outside": the model asks to leave the workspace sandbox. `why` is the model's reason for the step, on any card (SMART-8).
    `network` (S2a-2): this turn read outside content and the command would use the network, so the
    card asks for that too, this time (one card, not two); the reason says so, and the island never
    answers it (an extra key the web and the phone ignore).
    `rules` (SMART-8, #688 review 1): every terminal rule the command matched, on every command card (the outside
    and remote ones too), so the card's risk row names each; `unreadable`, why it could not be read
    (`command_confirm.UNREADABLE`). Extra keys: the phone reads `rule` and `reason` as before.
    `summary` (LOOP1 d1): what the command is for and what it touches, read from `pretty`
    (`card_purpose.summarize`), which the Mac card shows; the Bridge's FrameMapper does not read it. A caller that
    titles the card from the same text passes it on as `card_purpose.phrase(reading=…)`, so the line is read once.
    `outside` (LOOP1 d2b): the gate runs it outside the sandbox, so the summary reads it that way (as `sandbox`
    "outside" does); no key of its own."""
    from server.services import card_purpose
    if network:
        reason = f"{reason}; uses the network" if reason else "uses the network"
    pretty = " ".join([command, *argv])
    frame = {"type": "propose_run_command", "call_id": call_id, "command": command,
             "argv": argv, "pretty": pretty, "reason": reason,
             "summary": card_purpose.summarize(pretty, outside=outside or sandbox == "outside")}
    if network:
        frame["network"] = True
    if sandbox == "outside":
        frame["sandbox"] = sandbox
    # SMART-8 (the card mock the user OK'd): Arslan's reason for the step, on every command card (the card leads with it,
    # marked as Arslan's words; on the card to leave the sandbox the code's reading leads and it follows, v0.1.66),
    # cleaned as a name is (UNI1): no bidi or zero-width character, one line. HR-3 review round 1: a url's userinfo comes
    # off before the cut, as off the title's (`card_purpose.shown_name`).
    said = card_purpose.shown_name(why, 300) if why else ""
    if said:
        frame["why"] = said
    if rule:
        frame["rule"] = rule
    if rules:
        frame["rules"] = list(rules)
    if unreadable:
        frame["unreadable"] = unreadable
    if remote_host:
        # HR-3 review round 1: the machine's label as cards show it (an enrolled machine's free-form name, then its ssh
        # login), without a url's userinfo and as given otherwise (`card_purpose.shown_label`: word by word, since the
        # label's last `@` is the ssh login's; its free-form name is scrubbed where it is built, tool_gates); the address the command
        # runs on is not this (command_confirm's `host`).
        frame["remote_host"] = card_purpose.shown_label(remote_host)
        frame["fingerprints"] = list(fingerprints or [])
    return frame


#: The most of a card's `detail` a propose_action frame carries. S1: an MCP call whose arguments are
#: longer is refused rather than carded, since a cut card would hide what the yes covers.
DETAIL_MAX = 4000


def propose_action(call_id: str, kind: str, target: str, detail: str) -> dict[str, Any]:
    """0.1.45: a background job asks before it acts — kind is browser_site (first
    click/typing on a website), mac_shortcut (run a Shortcut) or mac_script (run an
    AppleScript, shown in full). Answered by confirm_action / cancel_action."""
    return {"type": "propose_action", "call_id": call_id, "kind": kind, "target": target[:300],
            "detail": detail[:DETAIL_MAX]}


def card_resolved(call_id: str, outcome: str, by: str | None = None) -> dict[str, Any]:
    """A card shown in more than one place was decided — every window and the
    phone close their copy. outcome: approved / declined / expired (timed out,
    or the turn that asked ended); by: "phone" or "mac" when someone answered."""
    frame: dict[str, Any] = {"type": "card_resolved", "call_id": call_id, "outcome": outcome}
    if by:
        frame["by"] = by
    return frame


def propose_schedule(call_id: str, name: str, when: str, prompt: str = "", schedule: dict | None = None) -> dict[str, Any]:
    """Arslan asks to create a scheduled task — once per session (裁决①).
    Emitting this schedules NOTHING; only `confirm_schedule {call_id}` does.
    The card shows the CADENCE, because that is what the cost depends on, and (S1, U14 d) the text the
    task runs each time. The phone's Bridge reads `name` and `when` only (FrameMapper, pinned by ①iOS's
    test in #319); the tool loop refuses a prompt longer than DETAIL_MAX rather than cut it here.
    `when` is the harness's English words (`schedule_tools.describe`); `schedule`, the values the window words itself."""
    frame = {"type": "propose_schedule", "call_id": call_id, "name": name, "when": when}
    if prompt:
        frame["prompt"] = prompt[:DETAIL_MAX]
    if schedule:
        frame["schedule"] = schedule
    return frame


def propose_capability(call_id: str, card: dict) -> dict[str, Any]:
    """0.1.57 §3.1: Arslan wants to add a capability to retry a step. Emitting this installs
    NOTHING; only `confirm_capability {call_id, keys?, folders?}` from THIS window does (the
    Inbox, the phone and the island cannot approve it: the card may carry a key). `card` is
    built by the server from the search result, never from the model's words.
    v0.1.64 CAP2a: the same frame with `kind: "authored"` asks to save a skill the model wrote
    (`skill_forge.propose`); there the body is the model's text, shown whole, and a yes saves it."""
    return {"type": "propose_capability", "call_id": call_id, **card}


def capability_result(call_id: str, source_id: str | None, state: str, **detail: Any) -> dict[str, Any]:
    """How the install the user approved ended: on (tested), needs_sign_in (off until then), failed (where), blocked (scan)."""
    return {"type": "capability_result", "call_id": call_id, "source_id": source_id, "state": state, **detail}


def propose_workspace_write(call_id: str, workspace: str, action: str, path: str, *,
                            no_undo: bool = False) -> dict[str, Any]:
    """Arslan asks for write access to the workspace — ONCE per session, not per
    file. Emitting this frame writes NOTHING; only the user's
    `confirm_workspace_write {call_id}` grants it (or `cancel_workspace_write`).
    The card names the directory, because that — not this one filename — is what
    is being agreed to. `no_undo` (#1266, the audit's P2 on #1285): the card asks to replace this one file where undo
    can't put it back, so the window and the island say so in the user's language (the phone reads the title)."""
    return {"type": "propose_workspace_write", "call_id": call_id,
            "workspace": workspace, "action": action, "path": path, **({"no_undo": True} if no_undo else {})}


def propose_enroll_node(*, call_id: str, name: str, host: str, user: str,
                        fingerprints: list[str]) -> dict[str, Any]:
    """Arslan proposes enrolling a machine (P3c). Emitting this enrolls NOTHING.

    The card is where the person acts, and the write goes over REST from their click. Enrolment is
    the highest-consequence thing in this feature, so it must never be reachable
    as a side effect of Arslan having looked at a machine.

    The fingerprint is on the card because that is the one thing only the user
    can check — against the machine itself, not against anything we can show
    them a second time."""
    return {"type": "propose_enroll_node", "call_id": call_id, "name": name,
            "host": host, "user": user, "fingerprints": list(fingerprints)}


def sandbox_card(card_id: str, kind: str, *, host: str | None = None,
                 addresses: list[str] | None = None) -> dict[str, Any]:
    """SBX settings (the mock the user OK'd with A): the sandbox stopped a command, and the chat says why. Emitting this
    changes NOTHING. `kind` "certificates": its certificate check failed with "Allow system certificate checks in the
    sandbox" off, and the card's button opens Settings at that switch. "lan_device": the proxy refused a device on the
    LAN; the card shows `host` (when it was asked for by name) and `addresses` exactly as "Trust this device" pins them,
    and the click is answered over REST by `card_id` (trusted_devices.answer). The Mac window's frame only: the
    Bridge's FrameMapper drops a type it doesn't know, and the socket answers no frame for it."""
    frame: dict[str, Any] = {"type": "sandbox_card", "card_id": card_id, "kind": kind}
    if kind == "lan_device":
        frame["addresses"] = list(addresses or [])
        if host:
            frame["host"] = host
    return frame


def clarify_options(question: str, options: list[dict[str, Any]]) -> dict[str, Any]:
    """Arslan needs the user to pick a direction (PA-3): a structured choice card.

    `options` is 2-4 items of {label, hint} (already validated/clamped by the tool
    loop). The frontend renders one-click buttons; a click sends the chosen label back
    as a normal `user_message` — emitting this frame runs NOTHING by itself."""
    return {
        "type": "clarify_options",
        "question": question,
        "options": [{"label": str(o.get("label", "")), "hint": str(o.get("hint") or "")}
                    for o in options],
    }
