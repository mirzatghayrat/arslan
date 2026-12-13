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
            if sandbox == "outside":
                # #1266, audit P2 on #1270 (a): a command let out of the sandbox changes the folder too; the save is
                # read before its card (Full access answers it unseen), so the windows hear that undo is off first.
                try:
                    await permissions.mode_for(self.conversation_id, check_save=True)
                except Exception:  # noqa: BLE001 — a notice never stops the card
                    pass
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
        # sandbox (the setting off, seatbelt unable to start), so its card is marked too: the window
        # leads with the code's reading of it, as on the card that leaves the sandbox.
        unsandboxed = outside or let_out or (ask_all and not rules
                                             and await approvals.runs_unsandboxed(self.conversation_id))
        # #1266 row 6; someone to ask: this card's own surface (a job's), else the turn's
        remember = await _remembered(self.conversation_id, shell, rules, cwd, network=network, run_later=run_later,
                                     delete=delete, unsandboxed=unsandboxed, lang=lang,
                                     attended=(self.asker or permissions.current_asker()) is not None)
        request = approvals._command_request(shell, rules, frame, ask_all=ask_all, network=network,
                                             unsandboxed=unsandboxed, lang=lang, why=why,
                                             delete_mode=delete, run_later=run_later, remember=remember)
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
        return decision.allowed


#: #1266 row 6: rules whose card never offers "Always": a delete outside the work folder is permanent and its targets
#: are read anew each time; `outside-reach` is how a card names launchctl, `at` and `batch` (which only the user's own
#: click starts); a command Arslan can't read can't be shown whole (what it downloads or decodes changes under the same
#: text). Review 1 (MED-2), launchctl's own risk class: `login-items` (crontab, login items) and `open-app` (LaunchServices
#: runs a `.command` file or an app outside every profile) start code later or elsewhere that no floor holds, and the
#: same text runs whatever the file it names holds by then.
#: Review 5 (the coordinator's decision of 2026-12-12): `git-push` too. A remembered push was answered from what git's
#: readers showed of the outgoing commits, and a sandboxed command can make those readers see other commits than the
#: push sends (a `.git/info/grafts` line, which `--no-replace-objects` doesn't turn off, or a rewritten loose object
#: file, which git doesn't re-hash), so a new CI workflow could leave with no card. A push keeps its once-only card,
#: as on main, until the commands profile makes `.git/objects`, `info/grafts`, `shallow` and the commit-graph
#: read-only (the follow-up linked from #1266).
NEVER_REMEMBERED = frozenset({"delete-outside", "outside-reach", "unreadable", "login-items", "open-app", "git-push",
                              # the audit of e55fe98e8 (P2, the coordinator's decision of 2026-12-12): every rule Full
                              # access still asks for (`permissions._FULL_ACCESS_ASKS`). Their text pins the command,
                              # not what it hands on: what a protected file gets is what the source file holds by then,
                              # and an AppleScript or a Shortcut does what it says by then
                              "apple-events", "shortcuts", "protected-write"})
#: The audit's P3-1: what pushes a branch as `git push` does, under another program's verb (`gh pr create` pushes the
#: branch first), never remembered for git push's reason (review 5): (program, subcommand words) read on every command.
_PUSHES = frozenset({("gh", ("pr", "create")), ("gh", ("pr", "new")), ("gh", ("repo", "sync")),
                     ("gh", ("repo", "create")), ("gh", ("repo", "new")),   # `--push` pushes the folder's branch
                     ("glab", ("mr", "create")), ("glab", ("mr", "new"))})


def _pushes(shell: str) -> bool:
    """Whether a command of the line pushes a branch under another verb (`_PUSHES`: its two words in order, anything
    between them; and any `gt`, Graphite's `submit`, `ss`, `sync`…, `NEVER_REMEMBERED_PROGRAMS`). Errs toward a card
    (`gh pr list --search create` counts). The program is read at any word of a command, and in a word's own words,
    as `_names_never` reads gt and git: a runner hands it on (`uv run gh pr create`, `op run -- glab mr create`,
    `hyperfine "gh pr create"`; the delta review of d23819374). Fails closed."""
    from server.services import terminal_policy
    try:
        for words in terminal_policy._command_words(shell):
            tokens = [t.lower() for w in words for t in w.split()]
            for i, token in enumerate(tokens):
                program, rest = token.rsplit("/", 1)[-1], tokens[i + 1:]
                # the second word anywhere after the first: gh and glab take options between them (`gh pr -R o/r create`)
                if any(p == program and a in rest and b in rest[rest.index(a) + 1:] for p, (a, b) in _PUSHES):
                    return True
        return False
    except Exception:  # noqa: BLE001
        return True

#: #1266 row 6, review 2 (redesign): programs that hand what they're given to something that runs it later or
#: elsewhere (LaunchServices, atrun, cron, launchd, Apple Events, Shortcuts), read on every command of the line, never
#: from the card's rules (`ask_rules` names `outside-reach` only when no other rule matched: `npm publish; open x`).
NEVER_REMEMBERED_PROGRAMS = frozenset({"open", "at", "batch", "crontab", "launchctl", "osascript", "shortcuts",
                                       "automator",
                                       "jj", "hub", "sl",   # review 6 (A1): front-ends that push a git repository
                                       "gt", "graphite"})   # the audit of e55fe98e8 (P3-1): Graphite's CLI, both names

#: #1266 row 6, review 7 (R2, the coordinator's decision of 2026-12-12: an allowlist by shape, as #1268's plain lines).
#: Name lists missed spellings two rounds running (`GIT`, which macOS runs as git; `g\\it`, `"g"it`; `XDG_CONFIG_HOME`
#: set by `for` or `read`; a never-list program inside `git rebase -x`). So a line is rememberable only in a shape
#: where the text says what runs (`_plain_shape`), and the classes "Always" never covers are matched anywhere in its
#: words (`_names_never`), whatever runs them.
#:
#: A line's characters outside quotes (`_PLAIN_WORD`) and inside them (`_PLAIN_QUOTED`): no `$`, backslash or backtick
#: (nothing expands, so quotes removed are the words bash runs), no globs, braces, parentheses or `#`, no control or
#: format character. Operators: `&&`, `||`, `|`, `;`. Redirections: only `2>/dev/null`, `>/dev/null`, `2>&1`.
_PLAIN_WORD = re.compile(r"[A-Za-z0-9_./:=,@%+~-]")
_PLAIN_QUOTED = re.compile(r"[A-Za-z0-9_./:=,@%+~\- ]")


def _plain_char(c: str, quoted: bool) -> bool:
    """One character of a plain line: `_PLAIN_WORD` (or `_PLAIN_QUOTED` inside quotes), or a letter or digit of
    another script (`笔记.txt`), never a format, control, space or combining character of one."""
    import unicodedata
    if ord(c) > 0x7F:
        return unicodedata.category(c)[0] in "LN"
    return bool((_PLAIN_QUOTED if quoted else _PLAIN_WORD).fullmatch(c))
_PLAIN_DISCARDS = frozenset({"2>/dev/null", ">/dev/null", "2>&1"})
#: A command's program: a plain lowercase name, never a path (a file the sandbox can rewrite) or an assignment.
_PLAIN_PROGRAM = re.compile(r"[a-z0-9][a-z0-9._+-]*")
#: Programs that change what the rest of the line, or a later command, reads (the environment, the folder, the shell's
#: own state) or run other text as a command: never a remembered line's program.
_NOT_PLAIN_PROGRAMS = frozenset({
    "export", "unset", "read", "readarray", "mapfile", "declare", "typeset", "local", "readonly", "set", "shopt",
    "alias", "unalias", "hash", "enable", "function", "for", "while", "until", "if", "case", "select", "eval", "exec",
    "command", "builtin", "source", ".", "env", "cd", "pushd", "popd", "trap", "ulimit", "umask", "getopts", "let",
    "sudo", "doas", "su", "xargs", "parallel", "nohup", "time", "nice", "timeout", "watch", "caffeinate", "script",
    "sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh"})
#: Git, and the programs `NEVER_REMEMBERED_PROGRAMS` names, as words anywhere in the line, raw or with its quotes
#: removed, any letter case: what runs them (a wrapper, `find -exec`, `uv run`, `git rebase -x`) doesn't matter.
#: Git (the coordinator's addition 1): its config, aliases and hooks can be steered by a file a sandboxed command may
#: write (`XDG_CONFIG_HOME`, a repository's or submodule's config, `core.fsmonitor`), which no reading of the line rules
#: out, so no line that names git gets "Always" (`.git` and `github.com` aren't git: a word of its own only).
_NEVER_WORDS = re.compile(r"(?i)(?<![A-Za-z0-9_.-])(?:git(?:-[a-z0-9-]+)?|%s)(?![A-Za-z0-9_-])"
                          % "|".join(sorted(NEVER_REMEMBERED_PROGRAMS)))


def _plain_words(shell: str) -> list[list[tuple[str, bool]]] | None:
    """`shell` as commands of (word with its quotes removed, quoted?) in `_plain_shape`'s grammar, or None."""
    commands: list[list[tuple[str, bool]]] = [[]]
    word, quoted, quote, i = None, False, "", 0
    while i < len(shell):
        c = shell[i]
        if quote:
            if c == quote:
                quote = ""
            elif not _plain_char(c, True) and not (quote == '"' and c == "'") and not (quote == "'" and c == '"'):
                return None
            else:
                word += c
            i += 1
            continue
        if c in "'\"":
            quote, quoted, word = c, True, word if word is not None else ""
        elif c == " ":
            if word is not None:
                commands[-1].append((word, quoted))
            word, quoted = None, False
        elif c in "&|;":
            two = shell[i:i + 2]
            if word is not None:
                commands[-1].append((word, quoted))
            word, quoted = None, False
            if two in ("&&", "||"):
                i += 1
            elif c == "&":
                return None                               # a command left running in the background
            if not commands[-1]:
                return None
            commands.append([])
        elif c == ">":
            rest = (word or "") + shell[i:].split(" ", 1)[0]
            if quoted or rest not in _PLAIN_DISCARDS:
                return None
            i += len(rest) - len(word or "")
            word, quoted = None, False
            continue
        elif _plain_char(c, False):
            word = (word or "") + c
        else:
            return None
        i += 1
    if quote:
        return None
    if word is not None:
        commands[-1].append((word, quoted))
    return commands if all(commands) else None


def _plain_shape(shell: str) -> bool:
    """R2: whether the line is in the shape a remembered line must have. Each command's program is a plain name
    (`_PLAIN_PROGRAM`, unquoted, not in `_NOT_PLAIN_PROGRAMS`), and the reader finds the same commands with the same
    programs, exactly (letter case included): what the text names is what runs, through no shell state of its own."""
    from server.services import terminal_policy
    commands = _plain_words(shell)
    if not commands:
        return False
    for words in commands:
        program, quoted = words[0]
        if quoted or not _PLAIN_PROGRAM.fullmatch(program) or program in _NOT_PLAIN_PROGRAMS:
            return False
    try:
        read = [words for words in terminal_policy._command_words(shell) if words]
    except Exception:  # noqa: BLE001 — fails closed
        return False
    return [w[0] for w in read] == [words[0][0] for words in commands]


def _unquoted(shell: str) -> str:
    """The line with its quotes removed (exact in `_plain_shape`'s grammar, where nothing expands)."""
    return shell.replace("'", "").replace('"', "")


def _names_never(shell: str) -> bool:
    """R2: git, or a `NEVER_REMEMBERED_PROGRAMS` name, as a word anywhere in the line, raw or unquoted."""
    return bool(_NEVER_WORDS.search(shell) or _NEVER_WORDS.search(_unquoted(shell)))


#: #1266 row 6, review 6 (A2, the coordinator's decision of 2026-12-12): money is one of "Always"'s nevers, and a
#: command can move it (`curl -d … https://api.stripe.com/v1/payouts`, `stripe payouts create`), which Arslan reads as
#: an upload or nothing. Best effort: a line naming a payment provider's API host or CLI from this fixed list is
#: never remembered; an unlisted provider, or a url the line doesn't spell (a variable, a file), isn't caught.
_PAYMENT_HOSTS = re.compile(
    r"(?i)(?<![a-z0-9-])(?:[a-z0-9-]+\.)*(?:stripe\.com|paypal\.com|braintreegateway\.com|squareup\.com|"
    r"squareupsandbox\.com|adyen\.com|adyenpayments\.com|transferwise\.com|wise\.com|coinbase\.com|plaid\.com|"
    r"checkout\.com|razorpay\.com|mollie\.com|klarna\.com|paddle\.com|lemonsqueezy\.com|gocardless\.com|"
    r"revolut\.com|mercury\.com|dwolla\.com|authorize\.net|worldpay\.com|payoneer\.com|venmo\.com|"
    r"cash\.app|alipay\.com|wechatpay\.com|binance\.com|kraken\.com)(?![a-z0-9-])")
#: (not `square` or `wise`, common words: their API hosts are listed above)
PAYMENT_PROGRAMS = ("stripe", "paypal", "braintree", "coinbase", "plaid", "razorpay")
#: A CLI's name as a word of its own, a path's last name too (`/usr/local/bin/stripe`): the reader drops a program
#: written as a path, so the text is read (`echo stripe` counts too: best effort errs toward a card).
_PAYMENT_PROGRAM = re.compile(r"""(?i)(?:^|[\s;&|(`'"/])(?:%s)(?=[\s;&|)`'"]|$)""" % "|".join(PAYMENT_PROGRAMS))


def _names_payment(shell: str) -> bool:
    """Review 6 (A2): whether the line names a payment provider's API host (`_PAYMENT_HOSTS`) or CLI. Review 7: read
    raw, with its quotes removed (`api.str''ipe.com`), and percent-decoded twice (`api%2Estripe.com`), which is how
    curl reaches the host."""
    from urllib.parse import unquote
    text = _unquoted(shell)
    for spelling in (shell, text, unquote(text), unquote(unquote(text))):
        if _PAYMENT_HOSTS.search(spelling) or _PAYMENT_PROGRAM.search(spelling):
            return True
    return False


def _hands_off(shell: str) -> bool:
    from server.services import terminal_policy
    try:
        return any(words and words[0].rsplit("/", 1)[-1].lower() in NEVER_REMEMBERED_PROGRAMS
                   for words in terminal_policy._command_words(shell))
    except Exception:  # noqa: BLE001 — fails closed: a reading that breaks offers nothing
        return True


async def _remembered(conversation_id: str | None, shell: str, rules, cwd, *, network: bool, run_later, delete: str,
                      unsandboxed: bool, lang: str, attended: bool) -> tuple[str, str]:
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
      - for a line not in the plain shape (`_plain_shape`, review 7, R2: no `$`, backslash, backtick, glob or
        assignment, each program a plain lowercase name the reader reads the same, no builtin, wrapper or shell);
      - for a line naming git at all, or `jj`, `hub`, `sl`, `gt` (`_names_never`, review 7: git's config can be steered
        by a file a sandboxed command may write; a `git push` was never remembered, review 5), nor a push under another
        program's verb (`_pushes`: `gh pr create`, `gh repo create`/`sync`, `glab mr create`; the audit's P3-1);
      - for a delete the gate couldn't place inside the work folder (`delete`), or a rule in `NEVER_REMEMBERED`;
        nor for a write into a file that runs later, whose card stays one click per write (HR-3): the request
        drops the key there (`approvals._command_request`);
      - for a line with `open`, `at`, `batch`, crontab, launchctl, osascript, Shortcuts or Automator in any command of it
        (`_hands_off`, sandbox or not), for anything naming launchctl, or an approved plain osascript or Shortcut that
        runs bare (its card is this
        once: a Shortcut can't be inspected);
      - nor for money: the `money` card is once only (`permissions._ONCE_ONLY`), and a line naming a payment API host
        or CLI (`_names_payment`, review 6: best effort, an unlisted provider or an indirect url isn't caught).
    Remote commands and the card that leaves the sandbox are other kinds and don't reach here."""
    import os
    from server.orchestrator import untrusted
    from server.services import approvals, net_policy, task_service, terminal_policy
    if (cwd is None or delete or not attended
            or net_policy._in_sub_session() or set(rules) & NEVER_REMEMBERED
            or re.search("launchctl", shell, re.I) or task_service.unwrapped_once(shell) or _hands_off(shell)
            or not _plain_shape(shell) or _names_never(shell) or _names_payment(shell) or _pushes(shell)):
        return "", ""
    # what outside content may have steered offers no "Always"; a rule the user made elsewhere for this exact command
    # in this project still answers it, as Claude Code's does (the key pins the text, rules and folder)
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
        key, label = approvals.command_rule(os.path.realpath(cwd), rules, shell, unsandboxed, lang)
        return key, label if offer else ""
    except Exception:  # noqa: BLE001 — unreadable: this time only, as before
        return "", ""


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
