"""The per-tool gates (LOOP1 c2), and what a gate tells the model when a card can't be shown or says no.

A tool's `Tool.gate` names its gate, and `_run_tool` calls it after the common gates and plan mode, and before the
executor. A gate answers with the refusal to record (enrolling, with its card's answer), or None to go on; run_command's
is `command_gate.check`, which answers with its plan instead."""
from __future__ import annotations

import asyncio
import os
import re
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from server.orchestrator.turn_state import ToolTurn

if TYPE_CHECKING:
    from server.services.workspace_paths import RunLater


def _declined(refused: str, subject: str) -> str:
    """What a "no" from a card tells the model (0.1.61): the decision's own text when there is
    one (the user's note, or "nobody answered — NOT a refusal"), never "declined" for a card
    that simply ran out (seen 2026-10-04 on a phone task)."""
    from server.services import approvals, permissions
    decision = permissions.LAST_DECISION.get()
    if decision is not None and not decision.allowed and decision.model_text:
        return decision.model_text
    if approvals.LAST_OUTCOME.get() == "expired":
        return (f"Nobody answered the card for {subject} in 30 minutes. This is NOT a refusal. "
                "Don't retry it in this turn. Finish what you can and tell the user what is waiting.")
    return refused


def _not_run(refused: str, subject: str) -> dict:
    """The result of a call its card kept from running: `_declined`'s words, and that it never ran (its step's row says
    so), with the code for a card nobody answered."""
    from server.services import approvals
    return {"ok": False, "executed": False, "error": _declined(refused, subject), **approvals.unanswered()}


async def _unattended(error: str, req, conversation_id: str | None) -> str:
    """S1 (U14 c): a step refused for want of a card callback. With nobody to ask (a scheduled run) the
    refusal is listed in the Inbox and the model is told what decide() tells it; a turn with someone to
    ask (none today lacks the callback) keeps `error` and writes no row."""
    from server.services import background_jobs, permissions
    if permissions.current_asker() is not None:
        return error
    return await permissions.refuse_unattended(
        req, permissions.Context(conversation_id, job_id=background_jobs._inside_job.get()))


async def _writing_in_own_folder() -> bool:
    """Unknown means ask: if the setting cannot be read, treat the folder as the user's."""
    from server.db import session as db_session
    from server.services import settings_service
    try:
        async with db_session.AsyncSessionLocal() as db:
            return await settings_service.workspace_is_default(db)
    except Exception:  # noqa: BLE001 — fails closed: unknown means the folder is the user's, so writing asks
        return False


#: `_undo_covers_writes`'s answers: undo covers the write (no card); the card asks as before; or the card asks because
#: the write would replace a file undo can't put back (#1266, audit P2 on #1270 (b)): then the mode can't answer it.
COVERED, ASK, NO_UNDO = "covered", "ask", "no_undo"


async def _undo_covers_writes(conversation_id: str | None, tool_key: str, args: dict, attended: bool) -> str:
    """#1266 row 5 (the user's decision of 2026-12-12; in auto mode Claude Code doesn't ask): in "Ask only when risky"
    and Full access the file tools' write in the working folder asks no card, as undo covers it (`checkpoints`). The
    mode as it runs is read (`Mode.mode`), so a fallback that holds ("Asking every step for now": the sandbox off, home
    as the working folder) keeps the card; under Full access the ladder (`decide`) answers it anyway. Only with someone to
    ask (`attended`): with nobody to ask the write in the user's folder stays refused and listed (SECURITY.md, S1 U14
    b), since the run's own folder and the one the file tools write in differ there. Not in "Ask every step" or plan
    mode. Read with the save checked, as the write's own card did. A write let through writes its ledger row, decided by
    the mode, as `decide` did for it before. Unknown counts as ASK.

    Where undo can't save the folder (over the file or size cap, another volume, low disk, or the save failed: #1266,
    audit P2 on #1270 (b)), a write over something that exists isn't covered: NO_UNDO, a card the mode doesn't answer
    (`permissions.NO_UNDO_WRITE`), in both modes, until per-file undo covers it (#1284, as Claude Code's checkpoints
    keep each file its edit tools change). A new file is covered (undo would only remove it). Whether it exists is read
    on the path the tool itself writes (`file_tools._pinned`: a leading `~` as the home folder, whitespace and `missing/..` as it reads them)."""
    from server.services import background_jobs, checkpoints, execution_context, permissions
    if not attended or permissions.current_asker() is None:
        return ASK
    try:
        state = await permissions.mode_for(conversation_id, check_save=True)
        if state.mode not in ("ask_risky", "full_access"):
            return ASK
        root = await _workspace_root_or_none()
        if root is None:
            return ASK
        try:
            blocked = await checkpoints.save_blocked(execution_context.current_run_id(), root)
        except Exception:  # noqa: BLE001 — a save that can't be checked counts as not saved (the notice says so too)
            blocked = True
        if blocked:
            try:
                over = await _writes_over_something(tool_key, args)
            except Exception:  # noqa: BLE001 — round 2, P3-1: with no save, a path it can't check counts as one
                over = True    # that exists, so the card no mode answers is asked, never the mode's yes
            if over:
                return NO_UNDO
        elif await _over_a_file_undo_skips(tool_key, args):
            return NO_UNDO      # #1113 max review P3: a checkpoint never copies it, so undo can't put it back
    except Exception:  # noqa: BLE001 — fails closed: the write asks its card
        return ASK
    await permissions.record_standing(
        permissions.Request(kind="workspace_write", target=str(root), detail=str(args.get("path") or ""),
                            title=f"Let Arslan write in {root.name}?"),
        permissions.Context(conversation_id, job_id=background_jobs._inside_job.get()), by="mode")
    return COVERED


async def _writes_over_something(tool_key: str, args: dict) -> bool:
    """Whether the path the file tool will write (resolved as the tool resolves it: `file_tools._pinned`) holds
    something now: a file, a link (a broken one too). A path it can't resolve or read counts as yes (the card asks; the
    tool refuses on its own if it must)."""
    from server.registry import file_tools
    from server.services import root_pin
    _root, _walk, pin, path, err = await file_tools._pinned(args, for_write=True,
                                                            make_parents=tool_key == "write_file")
    try:
        if err is not None or path is None:
            return True
        os.lstat(path)
        return True
    except FileNotFoundError:
        return False
    except (OSError, ValueError, RuntimeError):
        return True
    finally:
        root_pin.release([pin] if pin is not None else [])


async def _over_a_file_undo_skips(tool_key: str, args: dict) -> bool:
    """#1113 (max review of #1322, P3): whether the write lands over an existing file a checkpoint never copies, so undo
    can't put it back: one that may hold a secret by its name (`workspace_paths.NEVER_COPIED_FOR_UNDO`), the name it
    lands on or the name it was asked by. A path the tool refuses to resolve is the tool's to refuse (no);
    one whose existence it can't read counts as yes."""
    from server.registry import file_tools
    from server.services import root_pin
    from server.services.workspace_paths import goes_by, is_never_copied_name
    asked = str(args.get("path") or "")
    _root, _walk, pin, path, err = await file_tools._pinned(args, for_write=True,
                                                            make_parents=tool_key == "write_file")
    try:
        if err is not None or path is None:
            return False
        if not (goes_by(path, is_never_copied_name) or is_never_copied_name(Path(asked).name)):
            return False
        os.lstat(path)
        return True
    except FileNotFoundError:
        return False
    except (OSError, ValueError, RuntimeError):
        return True
    finally:
        root_pin.release([pin] if pin is not None else [])


async def _note_undo(conversation_id: str | None) -> None:
    """#1266, audit P2 on #1270 (a): a write in Arslan's own folder asks no card, but the save-checking read still runs
    before it, so the windows hear that undo is off before the change (`permissions._tell_windows`)."""
    from server.services import permissions
    try:
        await permissions.mode_for(conversation_id, check_save=True)
    except Exception:  # noqa: BLE001 — a notice never stops the write
        pass


async def _workspace_root_or_none():
    """The workspace folder for a refusal's ledger row; unreadable means unnamed ("*")."""
    from server.registry import file_tools
    try:
        return await file_tools._workspace_root()
    except Exception:  # noqa: BLE001 — the row names the folder when it can; the refusal stands either way
        return None


async def file_arguments(tool_key, args, turn: ToolTurn) -> dict | None:
    """read_file and write_file: their arguments, before any card or file I/O."""
    # Missing model arguments are not a user's refusal. Validate their shape
    # before requesting permission or performing any file I/O; path scope and
    # symlinks remain the executor's independently enforced responsibility.
    if (
        not isinstance(args.get("path"), str) or not args["path"].strip()
        or (tool_key == "write_file" and not isinstance(args.get("content"), str))
    ):
        result = {"ok": False, "code": "invalid_file_arguments",
                  "error": "A non-empty string path is required; write_file also requires string content. "
                           "No permission decision was requested and no file was accessed."}
        return result
    return None


async def _held_for_later(args) -> RunLater | None:
    """HR-2a: the hold when this write is into a file that runs later (its `path` is what the card names; #1131: a
    CredentialFile for a credential or settings file), else None (an ordinary write, or one the executor refuses on its
    own). `workspace_paths.held_for_later`, the test `hard_rules` uses too; its
    RunLaterUnknown (an unreadable git config) propagates, for the gate to refuse before any card.
    SBX-10 parity: in a sub-session the commander's workspace is walked too (`file_tools._write_roots`, the executor's
    own); one that isn't known, can't be pinned or doesn't hold the sub-session's folder is RunLaterUnknown."""
    from server.registry import file_tools
    from server.services import workspace_paths
    try:
        root, walk = await file_tools._write_roots()
    except workspace_paths.RunLaterUnknown:
        raise
    except Exception:  # noqa: BLE001 — as `_workspace_root_or_none`: no folder known, the executor refuses on its own
        return None
    if root is None:
        return None
    return workspace_paths.held_write(args.get("path"), root, walk_root=walk)


#: ACM: how much of the text a run-later card quotes from one argument of edit_file (the text it replaces).
_REPLACED_MAX = 300
#: ACM review round 1: how much of the path, and of each plist line but the program's, a run-later card shows; the
#: program's line (`_RUNS`) gets the rest of the card's room before the text written.
_PATH_MAX = 1000
_LINE_MAX = 400
_RUNS = "Runs: "
#: What each line of the text written starts with on the card, so no line of it reads as one of the card's own.
_WRITTEN = "│ "


def _capped(line: str, limit: int) -> str:
    """One line of a run-later card, cleaned as a name is (a line break in it can't make a line of its own) and cut
    at `limit`, saying how much was cut."""
    from server.orchestrator import untrusted
    shown = untrusted.clean_name(line, len(line))
    return shown if len(shown) <= limit else f"{shown[:limit]} … ({len(shown) - limit} more characters)"


def _launch_lines(text: str) -> list[str]:
    """ACM: a LaunchAgent's or LaunchDaemon's plist (XML or binary), read as launchd reads it: what it is called
    (Label), what it runs (Program / ProgramArguments) and when (at load, kept alive, every N seconds, on a calendar,
    when a path changes). [] for anything else, or a plist that doesn't parse."""
    import plistlib
    try:
        plist = plistlib.loads(text.encode("utf-8"))
    except Exception:  # noqa: BLE001 — not a plist: the card shows the text itself
        return []
    if not isinstance(plist, dict):
        return []
    lines = []
    if plist.get("Label"):
        lines.append(f"Label: {plist['Label']}")
    args = plist.get("ProgramArguments")
    runs = " ".join(map(str, args)) if isinstance(args, list) else ""
    if plist.get("Program") or runs:
        lines.append(f"{_RUNS}{' '.join(filter(None, (str(plist.get('Program') or ''), runs)))}")
    env = plist.get("EnvironmentVariables")
    if isinstance(env, dict) and env:        # review round 1: DYLD_INSERT_LIBRARIES and the like change what runs
        lines.append("Environment: " + ", ".join(f"{key}={value}" for key, value in env.items()))
    when =[label for key, label in (("RunAtLoad", "when loaded (at every login)"), ("KeepAlive", "kept running"))
            if plist.get(key)]
    when += [f"{label}: {plist[key]}" for key, label in (("StartInterval", "every N seconds"),
                                                          ("StartCalendarInterval", "on a calendar"),
                                                          ("WatchPaths", "when these change"),
                                                          ("QueueDirectories", "when files arrive in"))
             if plist.get(key)]
    if when:
        lines.append("When: " + "; ".join(when))
    return lines


def _run_later_detail(path: Path, tool_key: str, args: dict) -> str:
    """ACM (P2): what a run-later card shows: the path, then what this one write puts in the file (write_file's
    content, or edit_file's new text and the text it replaces), so the yes is never given blind. A plist's Label,
    program, environment and schedule lead (`_launch_lines`). The path and those lines are cleaned as a name is, so
    neither makes a line of its own (review round 1); the text as shown text is (control, bidi and zero-width
    characters go, blank runs are cut). The whole fits a card's detail (`protocol.DETAIL_MAX`): what is cut says how
    much it did not show, and the program's line is cut only past the room the rest leaves it."""
    from server.orchestrator import untrusted
    from server.ws import protocol
    if tool_key == "edit_file":
        new = str(args.get("new_string") or "")
        old = untrusted.clean_name(args.get("old_string"), _REPLACED_MAX)
        head = [_capped(str(path), _PATH_MAX), f"Replaces “{old}” with:"]
    else:
        new = str(args.get("content") or "")
        head = [_capped(str(path), _PATH_MAX), "Writes:"]
    found = _launch_lines(new)
    others = [_capped(line, _LINE_MAX) for line in found if not line.startswith(_RUNS)]
    # 200: the room kept for the text written and its note, past the path, the other lines and their line breaks.
    room_for_runs = protocol.DETAIL_MAX - 200 - sum(len(line) + 1 for line in (*head, *others))
    head[1:1] = [_capped(line, room_for_runs) if line.startswith(_RUNS) else _capped(line, _LINE_MAX)
                 for line in found]
    text = re.sub(r"\n{3,}", "\n\n", untrusted.cap_blank_runs(untrusted.clean_body(new, shown_only=True), 8))
    # Review round 2: every line of the text written starts with `_WRITTEN`, so none of it (a plist <string> holding
    # "\nRuns: /usr/bin/true", or any file that isn't a plist) can pass for one of the card's own lines.
    text = "\n".join(_WRITTEN + line for line in text.split("\n"))
    lead = "\n".join(head) + "\n"
    room = max(protocol.DETAIL_MAX - len(lead) - 80, 0)  # 80: the note that says how much is not shown
    if len(text) <= room:
        return lead + text
    return lead + text[:room] + f"\n… and {len(text) - room} more characters, not shown"


async def _run_later_card(path: Path, conversation_id: str | None, tool_key: str = "write_file",
                          args: dict | None = None, title: str | None = None) -> dict | None:
    """HR-2a: a once-only `run_later` card for this one write, in every folder (Arslan's own too) and whatever grant
    exists: no grant or rule answers the kind. A yes gives this call's executor the path (`approve_run_later`), which
    it checks again as it writes. With nobody to ask, `decide` refuses and lists it in the Inbox. ACM: the card
    shows what is written (`_run_later_detail`); a credential file's row in the ledger doesn't when no card was shown."""
    from server.registry import file_tools
    from server.services import background_jobs, permissions, tool_review
    unseen, args = "", args or {}
    if await asyncio.to_thread(file_tools._never_kept, path, args.get("path"), await _workspace_root_or_none()):
        size = tool_review.capture(tool_key, args, {"no_copy": True})
        unseen = f"{path}\n" + (f"Size: {size['bytes']} bytes" if tool_key == "write_file" else
                                f"Lines added: {size['added']}, removed: {size['removed']}")
    decision = await permissions.decide(permissions.Request(
        kind="run_later", target=str(path), detail=_run_later_detail(path, tool_key, args), once_only=True,
        unseen_detail=unseen,
        title=title or f"Write {path.name}? Another program runs it or loads it as settings later."),
        permissions.Context(conversation_id, job_id=background_jobs._inside_job.get()))
    if not decision.allowed:
        return _not_run(f"the user declined writing {path.name}", f"writing {path.name}")
    file_tools.approve_run_later(path)
    return None


def _home_rel(path: Path) -> str:
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


async def app_data(tool_key, args, turn: ToolTurn) -> dict | None:
    """SBX-5b: read_file, list_dir, write_file and edit_file on another app's listed private data (the commands
    sandbox's list, `command_sandbox.app_data_folders`): a once-only `app_data` card for this one call, whatever grant
    exists (no grant or rule answers the kind; never automatic, never the island). Only the user's own click lets it
    through: it gives this call's executor the path (`approve_app_data`), which the executor checks again. With nobody
    to ask, `decide` refuses and lists it in the Inbox. None: no card (an ordinary path), or allowed."""
    from server.registry import file_tools
    from server.services import background_jobs, permissions
    from server.ws import protocol
    file_tools.approve_app_data(None)
    held = await file_tools.app_data_at(tool_key, args)
    if held is None:
        return None
    if tool_key in ("write_file", "edit_file"):
        # #877 review: the card grants a read once, never a write, the same as a command's `open_once`. A write or
        # edit to another app's listed private data is refused with no card.
        return {"ok": False, "code": "app_data",
                "error": f"{held.app}'s private data can be read once with the user's OK, but never changed by "
                         "Arslan's file tools. Leave it as it is, or ask the user to change it themselves."}
    verb = "read"
    shown = _home_rel(held.path)
    decision = await permissions.decide(permissions.Request(
        kind="app_data", target=str(held.path), detail=shown, once_only=True, conversation_ok=False,
        title=f"Let Arslan {verb} {held.app}'s private data, just this once?",
        why=str(args.get("why") or "").strip()[:300],
        frame=protocol.propose_action(uuid.uuid4().hex, "app_data_file", held.app, shown)),
        permissions.Context(turn.conversation_id, job_id=background_jobs._inside_job.get()))
    if not (decision.allowed and decision.by == "user"):
        return {"code": "app_data", **_not_run(f"the user did not let Arslan {verb} {held.app}'s private data",
                                               f"{verb}ing {held.app}'s private data")}
    file_tools.approve_app_data(held.path)
    return None


async def file_arguments_then_app_data(tool_key, args, turn: ToolTurn) -> dict | None:
    """read_file's two gates: its arguments, then the app-data card (SBX-5b)."""
    refused = await file_arguments(tool_key, args, turn)
    return refused if refused is not None else await app_data(tool_key, args, turn)


async def trash(tool_key, args, turn: ToolTurn) -> dict | None:
    """move_to_trash: one card for the whole call when an item lies outside the work folder or is what other programs run
    later (`move_to_trash.judge`), or where every step asks. It lists every item that would move, the inside ones too, and
    only its yes moves them (`move_to_trash.approve`); a no moves nothing. No card where all of it is inside: it stays in the Trash, and undo brings back what was saved. With
    nobody to ask, what is inside still goes. The mode is read with the save checked, so the windows hear that undo is off
    first."""
    from server.orchestrator import command_gate
    from server.services import background_jobs, card_purpose, move_to_trash, permissions
    move_to_trash.approve(None)
    mode = await permissions.mode_for(turn.conversation_id, check_save=True)
    paths, work = args.get("paths"), await command_gate.run_folder()
    if work is None or not isinstance(paths, list) or not 0 < len(paths) <= move_to_trash.MAX_ITEMS:
        return None                                                              # the executor says what is wrong
    judged = await move_to_trash.in_time(move_to_trash.judge, paths, work, True)
    if judged is None:
        return dict(move_to_trash.NO_ANSWER)
    asked = (move_to_trash.CARD, move_to_trash.INSIDE) if mode.mode == "ask" else (move_to_trash.CARD,)
    if not any(item.verdict in asked and item.within is None for item in judged):
        return None
    listed = await move_to_trash.in_time(move_to_trash.look_at, judged, work)
    if listed is None:
        return dict(move_to_trash.NO_ANSWER)
    if not listed.seen:
        return None
    req = move_to_trash.request(listed, str(args.get("why") or "").strip(), await card_purpose.language())
    if permissions.current_asker() is not None:
        size = sum(len(item["path"]) for item in req.frame["items"])
        if size > move_to_trash.CARD_MAX:
            return {"ok": False, "code": "too_long_to_show",
                    "error": f"Nothing was moved: the paths are {size} characters, more than one card can show the user "
                             f"({move_to_trash.CARD_MAX}). Ask with fewer items in each call, or name the folder they are in."}
    decision = await permissions.decide(req, permissions.Context(turn.conversation_id,
                                                                 job_id=background_jobs._inside_job.get()))
    if decision.allowed and decision.by == "user":
        move_to_trash.approve(listed)
        return None
    if decision.by == "policy" and mode.mode != "ask":
        return None                                                              # the executor moves what is inside
    return {"ok": False, "code": "not_moved",
            "error": f"Nothing was moved. {_declined('The user said no.', 'this delete')} {move_to_trash.NOT_BY_OTHER_MEANS}"}


async def workspace_write(tool_key, args, turn: ToolTurn) -> dict | None:
    """write_file and edit_file: SBX-5b's app-data card for another app's private data first (it doesn't stand in for
    the folder's card: both are asked); then the run-later card for a file that runs later (HR-2a), which stands in
    for the folder's card on this call; otherwise the write card, unless the workspace is Arslan's own folder."""
    from server.registry import file_tools
    from server.services import workspace_paths
    refused = await app_data(tool_key, args, turn)
    if refused is not None:
        return refused
    file_tools.approve_run_later(None)
    confirm_workspace_write, conversation_id = turn.confirm_workspace_write, turn.conversation_id
    try:
        held = await _held_for_later(args)
    except workspace_paths.RunLaterUnknown as exc:
        # HR-2a review 4: refused here, before the folder's card, which would ask for a write that is refused anyway.
        return {"ok": False, "error": str(exc)}
    except workspace_paths.ArslanData as exc:
        # #1131: Arslan's own data, in every mode (Full access too), before any card, as commands are forbidden it.
        return {"ok": False, "code": "arslan_data", "error": str(exc)}
    except (OSError, RuntimeError, ValueError) as exc:
        # HR-2a review (⓪Plan 4): a path the check can't read (a folder at mode 000, a link loop, a NUL byte in the
        # path: ValueError) is a tool error, as the executor reported it on main, never an exception out of the tool
        # call; closed: no card, no write.
        return {"ok": False, "error": f"cannot check {args.get('path')}: {exc}"}
    # A file this conversation hasn't read as it is now: said before a card asks for a write that is refused anyway.
    if tool_key == "write_file" and (unread := await file_tools.not_as_read(
            args, held.path if held is not None else None)) is not None:
        return unread
    if held is not None:
        # #1285 review round 2: the run-later card stands in for the folder's card, so the windows hear that undo is
        # off before it too (the run's first change may be this write)
        await _note_undo(conversation_id)
        title = None
        if isinstance(held, workspace_paths.CredentialFile):
            # #1131: a credential or settings file, as `protected-write` asks for a command: the same once-only card
            from server.services import runtime_messages
            from server.orchestrator import untrusted
            # #1131 max review: the model chose the name; cleaned as the detail's path is (no control or bidi
            # characters, no line of its own), and capped
            title = runtime_messages.render("card_credential_write", await runtime_messages.selected_locale(),
                                            name=untrusted.clean_name(held.path.name, _LINE_MAX))
        return await _run_later_card(held.path, conversation_id, tool_key, args, title=title)
    # T1 workspace writes (P1b): ONE grant per session, not per file. The unit
    # differs from run_command deliberately — a user approving "Arslan may write
    # in my workspace" is answering a question about a capability, not about a
    # filename, and asking again per file would train them to click through.
    # The remembering lives on the WS connection; here we only ask.
    # 0.1.48: Arslan's own folder (~/Arslan, the default) is its desk: writing there
    # does not ask. A folder the user chose still asks once per session, because that
    # folder holds the user's own files, in "Ask every step" (and with home as the folder): #1266 row 5, undo covers
    # it in the default mode and Full access.
    own_folder = await _writing_in_own_folder()
    if own_folder:
        await _note_undo(conversation_id)
    covered = COVERED if own_folder else await _undo_covers_writes(
        conversation_id, tool_key, args, attended=confirm_workspace_write is not None)
    if covered != COVERED:
        if confirm_workspace_write is None:
            from server.services import permissions
            error = "writing to the workspace needs your permission, which is not available on this channel"
            if permissions.current_asker() is None:
                root = await _workspace_root_or_none()
                error = await _unattended(error, permissions.Request(
                    kind="workspace_write", target=str(root) if root else "*", detail=str(args.get("path") or ""),
                    title=f"Let Arslan write in {root.name if root else 'the workspace'}?"), conversation_id)
            result = {"ok": False, "error": error}
            return result
        from server.services import permissions
        no_undo = permissions.NO_UNDO_WRITE.set(covered == NO_UNDO)
        try:
            granted = await confirm_workspace_write(tool_key, str(args.get("path") or ""))
        finally:
            permissions.NO_UNDO_WRITE.reset(no_undo)
        if not granted:
            return _not_run("user declined workspace write access", "writing to the workspace")
    return None


async def file_arguments_then_write(tool_key, args, turn: ToolTurn) -> dict | None:
    """write_file's two gates, in today's order."""
    refused = await file_arguments(tool_key, args, turn)
    return refused if refused is not None else await workspace_write(tool_key, args, turn)


async def schedule(tool_key, args, turn: ToolTurn) -> dict | None:
    """schedule_task: its card, once per session."""
    confirm_schedule, conversation_id = turn.confirm_schedule, turn.conversation_id
    # Creating a scheduled task spends future money on the user's key, so it
    # asks once per session — same shape as a workspace write (「裁决①」 2026-08-20).
    # Listing and cancelling are deliberately NOT gated: refusing to let someone
    # see or undo what was created is the worse failure.
    if confirm_schedule is None:
        from server.services import permissions
        name = str(args.get("name") or "")
        result = {"ok": False, "error": await _unattended(
            "scheduling needs your permission, which is not available on this channel",
            permissions.Request(kind="schedule", target="*", title=f"Schedule “{name}”?",
                                detail=str(args.get("when") or "")), conversation_id)}
        return result
    from server.registry import schedule_tools
    from server.ws import protocol as _protocol
    try:
        schedule_tools.settle(str(args.get("when") or ""))       # no card for a time that can't be
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    prompt = str(args.get("prompt") or "").strip()
    if len(prompt) > _protocol.DETAIL_MAX:
        # S1 (U14 d): the card shows the task's text in full or not at all (as an MCP call's arguments).
        result = {"ok": False, "code": "too_long_to_show",
                  "error": f"Not scheduled: the task's text is {len(prompt)} characters, more than a card "
                           f"can show the user ({_protocol.DETAIL_MAX}). Shorten it."}
        return result
    granted = await confirm_schedule(str(args.get("name") or ""),
                                     str(args.get("when") or ""), prompt=prompt)
    if not granted:
        return _not_run("user declined to schedule this task", "scheduling this task")
    return None


async def remote_command(tool_key, args, turn: ToolTurn) -> dict | None:
    """ssh_run: its card, every call."""
    confirm_command, conversation_id = turn.confirm_command, turn.conversation_id
    # Reaching another machine (P3b). Every call asks, with no session memory and
    # no ask_risky exemption — see ssh_tools for why remote is graded HIGH even
    # when the same command is LOW locally.
    #
    # The no-callback refusal comes FIRST, deliberately: an unattended turn has no
    # socket and therefore no confirm callback, so it must not so much as probe the
    # network before being told no. That ordering is what makes "a scheduled task
    # cannot SSH" structural rather than a rule someone has to remember.
    if confirm_command is None:
        from server.services import card_purpose, command_confirm, permissions
        host, remote = str(args.get("host") or "*")[:200], str(args.get("command") or "")
        result = {"ok": False, "error": await _unattended(
            "running a command on another machine requires your confirmation, which is not available "
            "in this context",
            permissions.Request(kind="remote", target=command_confirm.remote_target(host),
                                title=card_purpose.phrase(remote, lang=await card_purpose.language(), host=host),
                                model_title=f"Run `{remote[:80]}` on {host}?", detail=remote), conversation_id)}
        return result
    from server.registry.ssh_tools import prepare_confirmation
    from server.services import ssh_exec
    prep = await prepare_confirmation(args)
    if not prep.get("ok"):
        result = {"ok": False, "error": prep.get("error") or "cannot reach that machine"}
        return result
    # An enrolled machine is named on the card. "studio" is what the user
    # calls it; the address alone makes them re-derive which machine that is
    # every single time, and a decision people have to re-derive is one they
    # start making by reflex.
    from server.services import card_purpose
    label = card_purpose.machine_label(prep.get("node_name"), prep["user"], prep["host"])
    approved = await confirm_command(
        prep["command"], prep["argv"],
        remote_host=label,
        fingerprints=prep["fingerprints"], host=prep["host"])
    if not approved:
        # Un-stage: a declined command must not leave an approved host key
        # sitting where the next call would silently consume it.
        ssh_exec.take(prep["host"])
        return _not_run("user declined this remote command", "this remote command")
    return None


async def enrol(tool_key, args, turn: ToolTurn) -> dict:
    """enroll_node: never the executor; a card, or a refusal."""
    confirm_command, conversation_id, emit = turn.confirm_command, turn.conversation_id, turn.emit
    # Enrolling a machine (P3c). This tool never writes: it reaches the machine,
    # reads its host key, and paints a card whose button does the enrolment over
    # REST. So the safety here is not a callback but the absence of any write on
    # this path at all.
    #
    # It is still refused with no confirm callback, which is a proxy for "no
    # socket". An unattended turn painting a proposal card nobody asked for is
    # not dangerous, but this is the highest-consequence surface in the feature
    # and a card that appears while the user is asleep is a card they meet out of
    # context.
    if confirm_command is None:
        from server.services import command_confirm, permissions
        host = str(args.get("host") or "*")[:200]
        result = {"ok": False, "error": await _unattended(
            "enrolling a machine has to be proposed to you directly, and there is nobody on this "
            "channel to propose it to",
            permissions.Request(kind="remote", target=command_confirm.remote_target(host), title=f"Enrol {host}?"),
            conversation_id)}
        return result
    from server.registry.ssh_tools import prepare_enrollment
    from server.ws import protocol as _protocol
    prep = await prepare_enrollment(args)
    if not prep.get("ok"):
        result = {"ok": False, "error": prep.get("error") or "cannot enrol that machine"}
        return result
    emit(_protocol.propose_enroll_node(
        call_id=uuid.uuid4().hex, name=prep["name"], host=prep["host"],
        user=prep["user"], fingerprints=prep["fingerprints"]))
    result = {"ok": True, "proposed": True,
              "summary": f"asked the user to enrol {prep['host']} as '{prep['name']}'",
              "note": "Nothing is enrolled yet. The user has to confirm it on the "
                      "card, after checking the fingerprint against the machine."}
    return result
