"""One confirmation ladder for the tool loop's three callbacks (S4a): a command, a write in the
workspace, a schedule. The chat window (`server/ws/arslan.py`) and a background job
(`approvals.JobConfirmations`) are thin shells over it; what differs between them is only where a card
is shown and what the ledger row carries:

- the card surface: a job binds its `BroadcastAsker` (`asker`); the window leaves the one its turn
  bound (`permissions.asking_with(_window_asker)`, `permissions.current_asker()`);
- the context: a job's decisions carry its job id (§A8).

Every rule card, the workspace write and the schedule are decided by `permissions.decide`.
"""
from __future__ import annotations

import contextlib
import dataclasses
import uuid

from server.ws import protocol


def remote_target(host: str) -> str:
    """S4a (⓪Plan Q7): one machine's ledger rows share one target, whichever path wrote them."""
    return f"remote:{host}"


#: SMART-8 (#688 review 5): why terminal_policy could not read a command, by the reason it gives, so the card can say
#: it plainly; a reason not listed here reads as the generic "can't fully read". A test pins all four.
UNREADABLE = {"it runs code it downloads, decodes or builds": "fetched-code",
              "its script reaches out, starts programs or drives apps": "script-reach",
              "its quoting does not close, so what runs cannot be read": "quoting",
              "too complex to read before running": "complex",
              "it runs a command hidden in one of its options": "option-command"}     # S2a-3 interim


class Confirmations:
    def __init__(self, conversation_id: str | None, *, job_id: str | None = None, surface: str = "chat",
                 asker=None):
        self.conversation_id = conversation_id
        self.job_id = job_id
        self.surface = surface
        self.asker = asker

    def _context(self):
        from server.services import permissions
        return permissions.Context(conversation_id=self.conversation_id, job_id=self.job_id, surface=self.surface)

    def _surface(self):
        """Bind this ladder's card surface for one decision; the window's is bound by its turn."""
        from server.services import permissions
        return permissions.asking_with(self.asker) if self.asker is not None else contextlib.nullcontext()

    async def workspace_write(self, action: str, path: str) -> bool:
        from server.db import session as db_session
        from server.services import approvals, permissions, settings_service
        async with db_session.AsyncSessionLocal() as db:
            root = await settings_service.workspace_dir_for_run(db)     # SUB5c: a sub-session's card names its folder
        if root is None:
            permissions.LAST_DECISION.set(None)    # no card: the refusal is not an earlier answer
            approvals.LAST_OUTCOME.set(None)
            return False                           # nothing to grant access to
        # Decided with that session closed: decide opens its own, and a card may wait 30 minutes.
        # #1266, audit P2 on #1270 (b): a write over a file undo can't put back (`tool_gates.NO_UNDO`) is asked this
        # time only, which neither the mode, a grant nor a rule answers (`hard_rules.never_auto`), and says so.
        no_undo = permissions.NO_UNDO_WRITE.get()
        title = (f"Let Arslan replace {path} in {root.name}? Undo can't put it back." if no_undo
                 else f"Let Arslan write in {root.name}?")
        with self._surface():
            decision = await permissions.decide(permissions.Request(
                kind="workspace_write", target=str(root), title=title, once_only=no_undo,
                detail=path, frame=protocol.propose_workspace_write(uuid.uuid4().hex, str(root), action, path, no_undo=no_undo)),
                self._context())
        return decision.allowed

    async def schedule(self, name: str, when: str, prompt: str = "") -> bool:
        """S1 (U14 d): the card shows the task's prompt. When it runs is said from the parsed value, not the model's text."""
        from server.registry import schedule_tools
        from server.services import permissions
        said, schedule = schedule_tools.for_card(when)
        with self._surface():
            decision = await permissions.decide(permissions.Request(
                kind="schedule", target="*", title=f"Schedule “{name}”?", detail=said,
                frame=protocol.propose_schedule(uuid.uuid4().hex, name, said, prompt, schedule)),
                self._context())
        return decision.allowed

    async def command(self, command: str, argv: list, *, remote_host: str | None = None,
                      fingerprints: list | None = None, sandbox: str | None = None, why: str = "",
                      network: bool = False, host: str | None = None, delete: str = "", outside: bool = False,
                      run_later=(), once: bool = False, let_out: bool = False, opens=(),
                      push_opens: tuple[str, str] | None = None, write_also=(), also_sites=()) -> bool:
        """Called, a card is shown: which commands need none (layer ③ in the sandbox) is the tool loop's to
        decide, once (S2a-2). `sandbox` (0.1.51 P3): "outside" — the model asks to run this command
        outside the sandbox. `network` (S2a-2): the card also asks for the network, this time. `remote_host` is the
        machine as the card names it; `host`, its address (S4a: the ledger's `remote:<host>`). `delete`: for a delete
        the gate couldn't place inside the working folder, that it is permanent ("permanent", or "sandboxed").
        `run_later` (HR-3 part 1): what it writes that runs later, where the kernel's hold doesn't stand (the gate's
        click-lift rule): the outside card names it, and the command's own card is this time only
        (`approvals._command_request`). `once` (S1-R1): the gate routed a rule to the card that leaves the sandbox, so
        it offers this time only, no wider than that rule's own card: never "In this conversation" (S4a's grant).
        `opens`: the protected places a click opens for this command in the sandbox, named on the card.
        `push_opens` (v0.1.69): the site a push that isn't alone in its line goes to, which this card asks for too
        (`net_policy.asked_with_a_push`), and the address its remote is set to now, "" for more than one.
        `write_also`: the folders (`write_also.Folder`) the yes opens for this command in the sandbox, each on a line of
        the card, and `also_sites`, the sites it opens for the conversation (`net_policy.asked_with_a_card`)."""
        from server.services import approvals, permissions, terminal_policy
        from server.ws.arslan import effective_risk
        from server.services import card_purpose
        # S2a-3 step 5: it runs outside the sandbox, so read it that way; so does a command already let out (#1097 review)
        outside = outside or sandbox == "outside" or let_out
        risk = effective_risk(remote_host, command, argv, outside=outside)
        shell = terminal_policy.as_shell(command, argv)
        # S2a-3 step 4b: read from the folder the gate read (another machine's folder is not known here)
        from server.orchestrator.command_gate import run_folder
        cwd = None if remote_host else await run_folder()
        verdict = terminal_policy.assess(shell, cwd=cwd, outside=outside)
        # SMART-8 (#688 review 1, 3, 5): every rule it matched goes on every command card, with why it could not be
        # read when that is one of them; the card's risk row names each and takes the worst.
        # SMART-8 (#689): every card's title is its plain purpose in the user's language (the iPhone's heading).
        lang = await card_purpose.language()
        rules = terminal_policy.ask_rules(shell, cwd=cwd, outside=outside)
        if outside and terminal_policy.launchctl_acts(shell):
            # #1085 review LOW 2: `outside-reach` is named only when no other rule matched, so a card that leaves the
            # sandbox with a launchctl verb in it says so (and Full access still asks), whatever else matched.
            rules = rules | {"outside-reach"}
        if outside and terminal_policy.reading(shell).refused:
            # S1-R1 follow-up B: `unreadable` is dropped once a named rule matched (`ask_rules`), so a routed card
            # (`pbpaste; <a line Arslan can't read>`) would list only the router; the click runs all of it outside.
            rules = rules | {terminal_policy.UNREADABLE}
        rules = sorted(rules)
        unreadable = UNREADABLE.get(verdict.reason, "") if verdict.rule == terminal_policy.UNREADABLE else ""
        pushed = (_later_push(*push_opens, lang) if push_opens else
                  await _pushed_ci(shell, cwd) if lists_push(rules, remote_host) else [])     # HR-2b
        outcome = consequence_line(shell, rules, remote_host=remote_host, run_later=run_later, opens=opens, lang=lang)
        net = " It will use the network, this time." if network else ""      # the model's own text keeps the command
        from server.services import delete_to_trash
        deletes = delete_to_trash.card_note(delete)       # SMART-8: how allow deletes, in the model's English text
        if deletes:
            net = f" {deletes}{net}"
        if sandbox == "outside":
            # S4a, v0.1.66-beta.4 (D2): this time only, as in Claude Code (`outside` is in `permissions._ONCE_ONLY`):
            # the next command that has to leave the sandbox asks again. No "In this conversation", no "Always"; the
            # island never answers it at all.
            frame = {**protocol.propose_run_command(
                uuid.uuid4().hex, command, argv,
                reason=verdict.reason if verdict.level == "ask" else "",
                sandbox=sandbox, why=why, network=network, rules=rules, unreadable=unreadable),
                **_delete_keys(delete, shell)}
            _with_ci(frame, pushed)
            with_consequence(frame, outcome)
            card_purpose.said_on_phone(frame, why)   # v0.1.66: the reason is its own row there, not in the heading
            request = permissions.Request(
                kind="outside", target="*", title=card_purpose.phrase(
                    shell, lang=lang, outside=True, network=network, delete_mode=delete,
                    reading=card_purpose.frame_reading(frame, shell),     # the frame's reading, not a second one
                    run_later=run_later),
                model_title=f"Run `{shell[:80]}` outside the sandbox?{net}", detail=shell,
                why=why, frame=frame, mark_only=False,       # by the command, as in `approvals._command_request`
                **({"conversation_ok": False, "once_only": True} if once else {}))
        elif remote_host:
            # A remote command takes none of the shortcuts: the local risk grade describes a binary on THIS
            # machine, and `git` over there is not the same program (P3b 裁决③). `remote` is answered this
            # time only (`permissions._ONCE_ONLY`): nothing is remembered.
            frame = protocol.propose_run_command(
                uuid.uuid4().hex, command, argv, reason=verdict.reason or f"risk: {risk}",
                remote_host=remote_host, fingerprints=list(fingerprints or []), why=why, rules=rules,
                unreadable=unreadable)
            request = permissions.Request(
                kind="remote", target=remote_target(host or remote_host),
                title=card_purpose.phrase(shell, lang=lang, host=remote_host,
                                          reading=card_purpose.frame_reading(frame, shell)),
                model_title=f"Run `{shell[:80]}` on {remote_host}?",
                detail=shell, mark_only=False,
                frame=frame)
        else:
            request = None
        if request is not None:
            if sandbox == "outside":
                # #1266, audit P2 on #1270 (a): a command let out of the sandbox changes the folder too; the save is
                # read before its card (Full access answers it unseen), so the windows hear that undo is off first.
                try:
                    await permissions.mode_for(self.conversation_id, check_save=True)
                except Exception:  # noqa: BLE001 — a notice never stops the card
                    pass
            folder = permissions.CARD_WORK_FOLDER.set(cwd)     # #1266 row 4, review 8 (R2): Full access judges deletes
            try:
                with self._surface():
                    return (await permissions.decide(request, self._context())).allowed
            finally:
                permissions.CARD_WORK_FOLDER.reset(folder)
        from server.orchestrator.command_gate import _asks_for_everything
        ask_all = await _asks_for_everything()       # S5a: the mode of the conversation the gate is deciding for
        frame = protocol.propose_run_command(
            uuid.uuid4().hex, command, argv, reason=verdict.reason or f"risk: {risk}",
            rule=verdict.rule or None, network=network, why=why,    # SMART-8: the card's purpose, as Arslan's words
            rules=rules, unreadable=unreadable, outside=outside)    # LOOP1 d2b: read as the gate read it
        frame.update(_delete_keys(delete, shell))
        _with_ci(frame, pushed)
        with_consequence(frame, outcome)
        if write_also:
            frame["write_also"] = card_purpose.write_also(write_also, also_sites, lang)
            frame["reason"] = "; ".join([*frame["write_also"], *([frame["reason"]] if frame.get("reason") else [])])
        # S2a-3 step 5 (#798 review 1): a card the gate says runs outside (`outside`) is marked so in either policy,
        # its rules card too; otherwise as before, "ask for every command" asks where it would run.
        # v0.1.66 (the user's decision of 2026-12-02): `let_out`, the gate says this command already runs outside the
        # sandbox (the setting off, seatbelt unable to start), so its card is marked too: the window
        # leads with the code's reading of it, as on the card that leaves the sandbox.
        unsandboxed = outside or let_out or (ask_all and not rules
                                             and await approvals.runs_unsandboxed(self.conversation_id))
        request = approvals._command_request(shell, rules, frame, ask_all=ask_all or bool(write_also), network=network,
                                             unsandboxed=unsandboxed, lang=lang, why=why,
                                             delete_mode=delete, run_later=run_later)
        if deletes:     # the model's English text; the title and the card word `delete_mode` themselves
            request = dataclasses.replace(request, model_title=f"{request.title_for_model} {deletes}")
        if opens:
            request = dataclasses.replace(request, never_joined=True)       # one click opens them for one command
        if write_also:      # one yes, for these folders and this command; Full access judges it as one leaving the sandbox
            request = dataclasses.replace(request, never_joined=True, once_only=True, conversation_ok=False,
                                          also_grants=tuple(("network", f"network:{site}") for site in also_sites))
        if push_opens:
            request = dataclasses.replace(request, also_grants=(*request.also_grants, ("network", f"network:{push_opens[0]}")))
        if not unsandboxed and not remote_host:
            from server.orchestrator.command_gate import _work_folder_holds_home
            if await _work_folder_holds_home():
                request = dataclasses.replace(request, home_writable=True)      # #1266 row 4, review 3 (B1)
        # S2a-3 step 4b: the card keeps this folder while it waits (`approvals.open_card`), so the island reads it from
        # the same folder, server-side (no frame key)
        token = approvals.CARD_FOLDER.set(cwd)
        folder = permissions.CARD_WORK_FOLDER.set(cwd)
        try:
            with self._surface():
                decision = await permissions.decide(request, self._context())
        finally:
            permissions.CARD_WORK_FOLDER.reset(folder)
            approvals.CARD_FOLDER.reset(token)
        return decision.allowed


#: The rules whose card leads with a consequence line (`card_purpose.consequence`, `with_consequence`).
CONSEQUENCE_RULES = frozenset({"publish", "secret-write"})


def consequence_line(shell: str, rules, *, remote_host=None, run_later=(), opens=(), lang: str = "en") -> str:
    """The line `with_consequence` puts on a command card: a publish, deploy or secret-write card's consequence, else
    what keeps starting at every login for a LaunchAgent's indirect writer (`brew services start`), and the protected
    places a click `opens`; "" for none, and always for another machine. `approvals._window_lines` asks the same question for the phone (#1333)."""
    if remote_host:
        return ""
    from server.services import card_purpose
    outcome = card_purpose.consequence(shell, lang) if CONSEQUENCE_RULES & set(rules) else ""
    outcome = outcome or (card_purpose.launch_agent(run_later, lang) if run_later else "")
    return "; ".join(filter(None, (outcome, card_purpose.opens(opens, lang) if opens else "")))


def lists_push(rules, remote_host=None) -> bool:
    """Whether a command card gets `_with_ci`'s lines (HR-2b, HR-3: always at least where it pushes): a push from this
    Mac. `approvals._window_lines` reads the same answer for the phone (#1333)."""
    return "git-push" in rules and not remote_host


#: HR-2b: what the push card says when the outgoing files couldn't be read (the card still shows: fails closed).
PUSH_UNLISTED = "Arslan couldn't list the files this push sends"
#: HR-3: what it says when where the push goes couldn't be read (the card still shows).
PUSH_UNKNOWN = "Push destination unknown"


async def _pushed_ci(shell: str, cwd) -> list[str]:
    """HR-2b: the push card's lines for the CI files its outgoing commits change (`git_read.outgoing_ci`, off
    the event loop): one per file, PUSH_UNLISTED when they couldn't be read (no folder, a git failure or timeout, an
    error), [] when there are none. A CI job runs on the CI service after a push, so the push is where it is named.
    HR-3: led by where it pushes (`git_read.push_destination`), a line per url, else PUSH_UNKNOWN."""
    import asyncio
    from pathlib import Path
    from server.services import git_read

    async def read(reader):
        try:
            return None if cwd is None else await asyncio.to_thread(reader, Path(cwd), shell)
        except Exception:  # noqa: BLE001 — fails closed: the card says it couldn't read it
            return None
    urls, found = await read(git_read.push_destination), await read(git_read.outgoing_ci)
    return ([f"Push destination: {url}" for url in urls] if urls else [PUSH_UNKNOWN]) + (
        [PUSH_UNLISTED] if found is None else [f"CI file: {name}" for name in found])


def _later_push(key: str, url: str, lang: str) -> list[str]:
    """v0.1.69: the lines of a push's card that asks for the push's site too, in place of `_pushed_ci`'s: why nothing is
    listed yet, what the remote is set to now, and what the yes opens for the conversation, in the site's own card's words
    (`net_policy.signin_words`)."""
    from server.services import card_purpose, net_policy
    host, _ = net_policy.split_folder(key)
    return [card_purpose._say(lang, "card", "pushLater", {}),
            *([card_purpose._say(lang, "card", "pushNow", {"url": url})] if url else []),
            card_purpose._say(lang, "card", "pushOpens", {"host": host}), net_policy.signin_words(key)]


def _with_ci(frame: dict, lines: list[str]) -> None:
    """HR-2b, no new frame key: the lines lead the Mac card's touches row (`summary.touches`) and end the card's `reason`
    (the first 10 there). Neither reaches the phone: the Bridge sends only the card's heading and command line, and
    reads `reason` for its risk word alone (#1333). So a push card is window-only (`approvals._window_lines`): the
    phone shows it view-only. HR-3: through `card_purpose.shown`, as the reading's own touches."""
    if lines:
        from server.services import card_purpose
        lines = card_purpose.shown(lines)
        frame["summary"] = {**frame["summary"], "touches": [*lines, *frame["summary"].get("touches", [])]}
        shown = lines[:10] + ([f"and {len(lines) - 10} more"] if len(lines) > 10 else [])
        frame["reason"] = "; ".join([*([frame["reason"]] if frame.get("reason") else []), *shown])


def with_consequence(frame: dict, line: str) -> None:
    """The deploy rule's condition (⓪Plan, 2026-11-14): a publish, deploy or secret-write card states what happens
    (`card_purpose.consequence`); so does a run-later card for a LaunchAgent (`card_purpose.launch_agent`). No new
    frame key: it leads the Mac card's touches row and the card's `reason`. The phone never gets either (#1333), so a
    card with such a line is window-only (`approvals._window_lines`): the phone shows it view-only."""
    if line:
        frame["summary"] = {**frame["summary"], "touches": [line, *frame["summary"].get("touches", [])]}
        frame["reason"] = "; ".join([line, *([frame["reason"]] if frame.get("reason") else [])])


def _delete_keys(mode: str, shell: str) -> dict:
    """SMART-8: the delete card's mode and targets for the Mac card (⑤CAP's shared component), on the Mac's WS
    frame only. The Bridge's FrameMapper reads named keys (title, perm_kind, expires_at…), so neither reaches the
    phone, whose heading is the card's plain purpose (`title`, ⑤CAP). `delete_targets` are as written, through
    `card_purpose.shown` (HR-3: the Mac card shows them as its touches row); [] when the delete can't be read, and
    the card then reads rm's plain arguments itself."""
    if not mode:
        return {}
    from server.services import card_purpose, delete_to_trash
    found = delete_to_trash.plan(shell)
    return {"delete_mode": mode, "delete_targets": card_purpose.shown(list(found.targets)) if found else []}
