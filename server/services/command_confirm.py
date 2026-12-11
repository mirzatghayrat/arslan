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
import re
import dataclasses
import logging
import uuid
from pathlib import Path

from server.ws import protocol

logger = logging.getLogger(__name__)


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
        with self._surface():
            decision = await permissions.decide(permissions.Request(
                kind="workspace_write", target=str(root), title=f"Let Arslan write in {root.name}?",
                detail=path, frame=protocol.propose_workspace_write(uuid.uuid4().hex, str(root), action, path)),
                self._context())
        return decision.allowed

    async def schedule(self, name: str, when: str, prompt: str = "") -> bool:
        """S1 (U14 d): the card shows the task's prompt."""
        from server.services import permissions
        with self._surface():
            decision = await permissions.decide(permissions.Request(
                kind="schedule", target="*", title=f"Schedule “{name}”?", detail=when,
                frame=protocol.propose_schedule(uuid.uuid4().hex, name, when, prompt)),
                self._context())
        return decision.allowed

    async def command(self, command: str, argv: list, *, remote_host: str | None = None,
                      fingerprints: list | None = None, sandbox: str | None = None, why: str = "",
                      network: bool = False, host: str | None = None, delete: str = "", outside: bool = False,
                      run_later=(), once: bool = False, let_out: bool = False) -> bool:
        """Called, a card is shown: which commands need none (layer ③ in the sandbox) is the tool loop's to
        decide, once (S2a-2). `sandbox` (0.1.51 P3): "outside" — the model asks to run this command
        outside the sandbox. `network` (S2a-2): the card also asks for the network, this time. `remote_host` is the
        machine as the card names it; `host`, its address (S4a: the ledger's `remote:<host>`). `delete`: for a delete
        the gate couldn't place inside the working folder, that it is permanent ("permanent", or "sandboxed").
        `run_later` (HR-3 part 1): what it writes that runs later, where the kernel's hold doesn't stand (the gate's
        click-lift rule): the outside card names it, and the command's own card is this time only
        (`approvals._command_request`). `once` (S1-R1): the gate routed a rule to the card that leaves the sandbox, so
        it offers this time only, no wider than that rule's own card: never "In this conversation" (S4a's grant)."""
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
        pushed = await _pushed_ci(shell, cwd) if "git-push" in rules and not remote_host else []     # HR-2b
        outcome = (card_purpose.consequence(shell, lang)
                   if {"publish", "secret-write"} & set(rules) and not remote_host else "")
        # a LaunchAgent's indirect writer (`brew services start`): what keeps starting at every login leads the card
        outcome = outcome or (card_purpose.launch_agent(run_later, lang) if run_later and not remote_host else "")
        net = " It will use the network, this time." if network else ""      # the model's own text keeps the command
        from server.services import delete_to_trash
        deletes = delete_to_trash.card_note(delete)       # SMART-8: how allow deletes, in the model's English text
        if deletes:
            net = f" {deletes}{net}"
        if sandbox == "outside":
            # S4a: this time, or every command of this conversation — a background job's too — for as long as
            # the conversation lasts (a stored grant, `outside` / `*`). No "Always". Only a Mac window gives
            # more than this time (the Inbox, the phone and the island: this time); the island never answers
            # it at all. Always a card: the tool loop reads the stored grant itself, and writes its row when
            # the command runs (`permissions._ALWAYS_ASKS`).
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
                    shell, "", rules, lang=lang, outside=True, network=network, delete_mode=delete,
                    reading=card_purpose.frame_reading(frame, shell),     # the frame's reading, not a second one
                    run_later=run_later),
                model_title=f"Run `{shell[:80]}` outside the sandbox?{net}", detail=shell,
                why=why, frame=frame, **({"conversation_ok": False, "once_only": True} if once else {}))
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
                title=card_purpose.phrase(shell, "", rules, lang=lang, host=remote_host,
                                          reading=card_purpose.frame_reading(frame, shell)),
                model_title=f"Run `{shell[:80]}` on {remote_host}?",
                detail=shell,
                frame=frame)
        else:
            request = None
        if request is not None:
            with self._surface():
                return (await permissions.decide(request, self._context())).allowed
        from server.orchestrator.command_gate import _asks_for_everything
        ask_all = await _asks_for_everything()       # S5a: the mode of the conversation the gate is deciding for
        frame = protocol.propose_run_command(
            uuid.uuid4().hex, command, argv, reason=verdict.reason or f"risk: {risk}",
            rule=verdict.rule or None, network=network, why=why,    # SMART-8: the card's purpose, as Arslan's words
            rules=rules, unreadable=unreadable, outside=outside)    # LOOP1 d2b: read as the gate read it
        frame.update(_delete_keys(delete, shell))
        _with_ci(frame, pushed)
        with_consequence(frame, outcome)
        # S2a-3 step 5 (#798 review 1): a card the gate says runs outside (`outside`) is marked so in either policy,
        # its rules card too; otherwise as before, "ask for every command" asks where it would run.
        # v0.1.66 (the user's decision of 2026-12-02): `let_out`, the gate says this command already runs outside the
        # sandbox (a stored grant, the setting off, seatbelt unable to start), so its card is marked too: the window
        # leads with the code's reading of it, as on the card that leaves the sandbox.
        unsandboxed = outside or let_out or (ask_all and not rules
                                             and await approvals.runs_unsandboxed(self.conversation_id))
        # #1266 row 6; someone to ask: this card's own surface (a job's), else the turn's
        remember = await _remembered(self.conversation_id, shell, rules, cwd, network=network, run_later=run_later,
                                     delete=delete, unsandboxed=unsandboxed, lang=lang,
                                     attended=(self.asker or permissions.current_asker()) is not None,
                                     pushed=pushed)
        request = approvals._command_request(shell, rules, frame, ask_all=ask_all, network=network,
                                             unsandboxed=unsandboxed, lang=lang, why=why,
                                             delete_mode=delete, run_later=run_later, remember=remember)
        base = None
        if remember[0] and "git-push" in rules:
            base, answers = await _push_checked(cwd, remember[0])
            request = dataclasses.replace(request, rule_answers=answers)
        if deletes:     # the model's English text; the title and the card word `delete_mode` themselves
            request = dataclasses.replace(request, model_title=f"{request.title_for_model} {deletes}")
        # S2a-3 step 4b: the card keeps this folder while it waits (`approvals.open_card`), so the island reads it from
        # the same folder, server-side (no frame key)
        token = approvals.CARD_FOLDER.set(cwd)
        try:
            with self._surface():
                decision = await permissions.decide(request, self._context())
        finally:
            approvals.CARD_FOLDER.reset(token)
        if base is not None and decision.allowed and decision.by in ("user", "rule"):
            _record_push_base(*base)        # what this push sends was shown on its card, or checked from the last base
        return decision.allowed


#: #1266 row 6: rules whose card never offers "Always": a delete outside the work folder is permanent and its targets
#: are read anew each time; `outside-reach` is how a card names launchctl, `at` and `batch` (which only the user's own
#: click starts); a command Arslan can't read can't be shown whole (what it downloads or decodes changes under the same
#: text). Review 1 (MED-2), launchctl's own risk class: `login-items` (crontab, login items) and `open-app` (LaunchServices
#: runs a `.command` file or an app outside every profile) start code later or elsewhere that no floor holds, and the
#: same text runs whatever the file it names holds by then.
NEVER_REMEMBERED = frozenset({"delete-outside", "outside-reach", "unreadable", "login-items", "open-app"})

#: #1266 row 6, review 2 (redesign): programs that hand what they're given to something that runs it later or
#: elsewhere (LaunchServices, atrun, cron, launchd, Apple Events, Shortcuts), read on every command of the line, never
#: from the card's rules (`ask_rules` names `outside-reach` only when no other rule matched: `npm publish; open x`).
NEVER_REMEMBERED_PROGRAMS = frozenset({"open", "at", "batch", "crontab", "launchctl", "osascript", "shortcuts",
                                       "automator"})


def _hands_off(shell: str) -> bool:
    from server.services import terminal_policy
    try:
        return any(words and words[0].rsplit("/", 1)[-1].lower() in NEVER_REMEMBERED_PROGRAMS
                   for words in terminal_policy._command_words(shell))
    except Exception:  # noqa: BLE001 — fails closed: a reading that breaks offers nothing
        return True


#: Review 4 (an allowlist): the git settings under which a remembered push sends the current branch alone, to the
#: destination its key holds, and nothing else: per section, the keys that may be set (any other is `_rewrites_urls`).
_REMOTE_KEYS = frozenset({"url", "fetch", "tagopt", "prune", "prunetags", "promisor", "partialclonefilter",
                          "skipdefaultupdate", "skipfetchall"})
#: push.default values that send the current branch only, to a branch of its own name (`upstream` may send it to
#: another, `branch.<name>.merge`; `simple` refuses a name that differs).
_SAME_BRANCH = frozenset({"simple", "current"})


def _push_setting_fine(name: str, value: str) -> bool:
    section, _, rest = name.lower().partition(".")
    subsection, _, key = rest.rpartition(".")
    if section == "push":
        return (not subsection and key == "autosetupremote"
                or not subsection and key == "default" and value.strip().lower() in _SAME_BRANCH)
    if section == "remote":
        return bool(subsection) and key in _REMOTE_KEYS
    if section == "branch":
        return bool(subsection) and key != "pushremote"
    if section == "submodule":
        return bool(subsection)                      # `submodule.recurse` pushes the submodules too
    return False                                     # url.<base>.insteadOf / pushInsteadOf, anything else


def _rewrites_urls(cwd) -> bool:
    """Review 2 (P3-1), review 3, review 4 (an allowlist): whether git may push elsewhere, or other refs, than the
    push card reads, from any config git reads here (the repository's, the user's, the system's, their includes; the
    card's readers read the repository's alone). Only the settings `_push_setting_fine` lists may be set in the
    sections a push reads (`push`, `remote`, `branch`, `submodule`, `url`): a `url.<base>.insteadOf`, a
    `remote.<name>.push`, `pushurl` or `mirror`, `remote.pushDefault`, `branch.<name>.pushRemote`, `push.followTags`
    (tags beside the branch), `push.recurseSubmodules` or `submodule.recurse` (other repositories), a `push.default`
    other than `simple` or `current`, or a git that can't answer, means yes."""
    import subprocess
    from server.services import git_config_guard
    try:
        done = subprocess.run([git_config_guard._git_binary(), "-C", str(cwd), "config", "-z", "--get-regexp",
                               r"^(url|remote|push|branch|submodule)\."],
                              capture_output=True, timeout=5, stdin=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001 — fails closed
        return True
    if done.returncode == 1 and not done.stdout.strip():
        return False
    if done.returncode != 0:
        return True
    for entry in done.stdout.decode("utf-8", errors="replace").split("\0"):
        if entry:
            name, _, value = entry.partition("\n")
            if not _push_setting_fine(name, value):
                return True
    return False


def _push_bases() -> Path:
    from server.config import data_dir
    return data_dir() / "push-bases.json"


def _read(entry: Path, args: tuple[str, ...]) -> bytes | None:
    """git's output for `args` in the repository `entry`, read as the push card's readers read
    (`git_config_guard._each`: read-only seatbelt, pinned environment), with replace refs off (review 4: `git
    replace` makes the readers see other commits than the ones a push sends; pack-objects ignores them)."""
    from server.services import git_config_guard
    return git_config_guard._each([entry], ("--no-replace-objects", *args))[entry]


def _head(cwd) -> tuple[str, str] | None:
    """(the current branch's ref, its commit), read through `_read`; None when it can't be read (no repository top
    here, a detached HEAD, no seatbelt)."""
    from server.services import git_config_guard
    repository = git_config_guard._own_repository(Path(cwd))
    if repository is None:
        return None
    entry = repository[0]
    ref = _read(entry, git_config_guard._CURRENT)
    sha = _read(entry, ("rev-parse", "--verify", "-q", "HEAD^{commit}"))
    if not ref or not sha:
        return None
    return ref.decode("utf-8", errors="replace").strip(), sha.decode("ascii", errors="replace").strip()


#: Review 4: each outgoing commit's own changes (not the net diff, which a commit adding a file and one removing it
#: cancel while both are sent), a merge against its first parent, no rename pairing (a CI file moved out is named).
_EACH_COMMIT = ("-c", "core.fsmonitor=false", "log", "--no-renames", "--no-relative", "--name-only", "--format=",
                "-z", "--no-ext-diff", "--no-textconv", "--diff-merges=first-parent")


def _ci_since(cwd, base: str) -> list[str] | None:
    """The CI files any commit from `base` to HEAD changes (`_EACH_COMMIT`, through `_read`); None when `base` isn't
    HEAD or one of its ancestors, or git can't answer."""
    from server.services import git_config_guard, run_later
    repository = git_config_guard._own_repository(Path(cwd))
    if repository is None or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base):
        return None
    entry = repository[0]
    if _read(entry, ("merge-base", "--is-ancestor", base, "HEAD")) is None:
        return None
    out = _read(entry, (*_EACH_COMMIT, f"{base}..HEAD", "--"))
    if out is None:
        return None
    return sorted({n for n in out.decode("utf-8", errors="surrogateescape").split("\0") if n and run_later.is_ci_file(n)})


async def _push_checked(cwd, key: str) -> tuple[tuple[str, str] | None, bool]:
    """#1266 row 6, review 3 (NEW): ((where to record, the commit) or None, whether a rule may answer this push).
    The push card's own CI lines (HR-2b) are read from the remote-tracking ref, which any command in the sandbox may
    move (`git update-ref`), so a rule can't trust them: it answers only when Arslan recorded a base for this
    project, destination and branch (`_record_push_base`, in Arslan's data folder, which no command may write) that
    is HEAD or an ancestor of it, and the commits since change no CI file. Otherwise the card shows (offering
    "Always" where it may), and the user's yes, or a rule's, records HEAD as the next base."""
    import asyncio
    try:
        head = await asyncio.to_thread(_head, cwd)
        if head is None:
            return None, False
        where = f"{key}\n{head[0]}"
        base = _read_push_bases().get(where)
        found = await asyncio.to_thread(_ci_since, cwd, base) if base else None
        return (where, head[1]), found == []
    except Exception:  # noqa: BLE001 — fails closed: the card shows
        return None, False


def _read_push_bases() -> dict:
    import json
    try:
        got = json.loads(_push_bases().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _record_push_base(where: str, sha: str) -> None:
    import json
    import os
    import tempfile
    try:
        bases = {**_read_push_bases(), where: sha}
        path = _push_bases()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".push-bases-")
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(bases, out)
        os.replace(name, path)
    except Exception:  # noqa: BLE001 — not recorded: the next push shows its card
        logger.warning("push base not recorded", exc_info=True)


async def _remembered(conversation_id: str | None, shell: str, rules, cwd, *, network: bool, run_later, delete: str,
                      unsandboxed: bool, lang: str, attended: bool, pushed: list[str] = ()) -> tuple[str, str]:
    """#1266 row 6 (the user's decision of 2026-12-12, as Claude Code's "Yes, and don't ask again" for a command,
    remembered per project): (key, label) when this command card may offer "Always allow in this project"
    (`approvals.command_rule`); (key, "") when a rule the user made for it may answer it but the card offers none (a
    conversation that read outside content, or a card that also asks for the network after it); else ("", ""). Never:
      - with nobody to ask, or for a sub-session's card (shown in its commander's window, the command written from a
        brief the model wrote: the widest scope with the least context, as a site's "Always", #1103);
      - with no work folder known (no project to key it to);
      - offered in a conversation that has read outside content (this turn's mark, or `net_policy.outside_seen`), or
        on a card that also asks for the network after it (`network`). Review 2 (redesign, an allow shape): outside
        content can steer what a command sends where, and judging each host word missed spellings three times (an
        address, an underscore, a quote spliced in), so a rule is only made where no outside content was read. Its
        record is the same in-memory one NET-a judges sites by (a restart forgets it, as it forgets which sites were
        seen). A rule made elsewhere still answers there: the user approved that exact text in this project;
      - for a line the reader refuses (`terminal_policy.reading(...).refused`), even when a named rule matched;
      - for a `git push` whose destination can't be read, whose url git may rewrite (`_rewrites_urls`), or whose
        outgoing commits change a CI file or can't be listed (HR-2b: the card that names them is the CI files' guard;
        review 2 NEW-1). Both are read once, from the card's own lines (`pushed`, `_pushed_ci`); a push's rule keys its
        destination, so it asks again once the remote's url changes. Review 3: those lines are read from the
        remote-tracking ref, which a sandboxed command may move, so a rule answers a push only from a base Arslan
        recorded (`_push_checked`); a config outside the settings a plain push reads (`_rewrites_urls`, an allowlist
        since review 4: tags, submodules, other refs or another remote) offers nothing;
      - for a delete the gate couldn't place inside the work folder (`delete`), or a rule in `NEVER_REMEMBERED`;
        nor for a write into a file that runs later, whose card stays one click per write (HR-3): the request
        drops the key there (`approvals._command_request`);
      - for a line with `open`, `at`, `batch`, crontab, launchctl, osascript, Shortcuts or Automator in any command of it
        (`_hands_off`, sandbox or not), for anything naming launchctl, or an approved plain osascript or Shortcut that
        runs bare (its card is this
        once: a Shortcut can't be inspected);
      - nor for money, which is never a command card (`permissions._ONCE_ONLY`).
    Remote commands and the card that leaves the sandbox are other kinds and don't reach here."""
    import asyncio
    import os
    from server.orchestrator import untrusted
    from server.services import approvals, net_policy, task_service, terminal_policy
    if (cwd is None or delete or not attended
            or net_policy._in_sub_session() or set(rules) & NEVER_REMEMBERED
            or re.search("launchctl", shell, re.I) or task_service.unwrapped_once(shell) or _hands_off(shell)):
        return "", ""
    # what outside content may have steered offers no "Always"; a rule the user made elsewhere for this exact command
    # in this project still answers it, as Claude Code's does (the key pins the text, rules, folder and destination)
    # review 3 (P3): the in-memory record is gone after a restart; what the history keeps is read too (skill_forge's
    # reader: a `<turn_tools>` line, a job's result, a summary folding outside content in)
    offer = not (network or untrusted.external_seen() or net_policy.outside_seen(conversation_id))
    if offer:
        from server.services import skill_forge
        try:
            offer = not await skill_forge._conversation_read_outside(conversation_id)
        except Exception:  # noqa: BLE001 — review 4 (P3): unreadable history offers no "Always"; the card still shows
            offer = False
    try:
        if terminal_policy.reading(shell).refused:
            return "", ""
        destination: list[str] = []
        if "git-push" in rules:
            destination = [line.removeprefix(_DESTINATION) for line in pushed if line.startswith(_DESTINATION)]
            if (not destination or len(destination) != len(pushed)
                    or await asyncio.to_thread(_rewrites_urls, cwd)):
                return "", ""          # unknown, a CI file, an unlisted push, or a url git may rewrite: card each time
        key, label = approvals.command_rule(os.path.realpath(cwd), rules, shell, unsandboxed, lang,
                                            destination=destination)
        return key, label if offer else ""
    except Exception:  # noqa: BLE001 — unreadable: this time only, as before
        return "", ""


#: HR-2b: what the push card says when the outgoing files couldn't be read (the card still shows: fails closed).
PUSH_UNLISTED = "Arslan couldn't list the files this push sends"
#: HR-3: what it says when where the push goes couldn't be read (the card still shows).
PUSH_UNKNOWN = "Push destination unknown"
_DESTINATION = "Push destination: "


async def _pushed_ci(shell: str, cwd) -> list[str]:
    """HR-2b: the push card's lines for the CI files its outgoing commits change (`git_config_guard.outgoing_ci`, off
    the event loop): one per file, PUSH_UNLISTED when they couldn't be read (no folder, a git failure or timeout, an
    error), [] when there are none. A CI job runs on the CI service after a push, so the push is where it is named.
    HR-3: led by where it pushes (`git_config_guard.push_destination`), a line per url, else PUSH_UNKNOWN."""
    import asyncio
    from pathlib import Path
    from server.services import git_config_guard

    async def read(reader):
        try:
            return None if cwd is None else await asyncio.to_thread(reader, Path(cwd), shell)
        except Exception:  # noqa: BLE001 — fails closed: the card says it couldn't read it
            return None
    urls, found = await read(git_config_guard.push_destination), await read(git_config_guard.outgoing_ci)
    return ([f"{_DESTINATION}{url}" for url in urls] if urls else [PUSH_UNKNOWN]) + (
        [PUSH_UNLISTED] if found is None else [f"CI file: {name}" for name in found])


def _with_ci(frame: dict, lines: list[str]) -> None:
    """HR-2b, no new frame key: the lines lead the Mac card's touches row (`summary.touches`, which the Bridge doesn't
    read) and end the `reason` the phone shows (the first 10 there). HR-3: through `card_purpose.shown`, as the
    reading's own touches."""
    if lines:
        from server.services import card_purpose
        lines = card_purpose.shown(lines)
        frame["summary"] = {**frame["summary"], "touches": [*lines, *frame["summary"].get("touches", [])]}
        shown = lines[:10] + ([f"and {len(lines) - 10} more"] if len(lines) > 10 else [])
        frame["reason"] = "; ".join([*([frame["reason"]] if frame.get("reason") else []), *shown])


def with_consequence(frame: dict, line: str) -> None:
    """The deploy rule's condition (⓪Plan, 2026-11-14): a publish, deploy or secret-write card states what happens
    (`card_purpose.consequence`); so does a run-later card for a LaunchAgent (`card_purpose.launch_agent`). No new
    frame key: it leads the Mac card's touches row and the phone's `reason`."""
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
