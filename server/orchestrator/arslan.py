"""The orchestration loop for one user turn (transport-agnostic; emits event dicts)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import select

from server.orchestrator import llm_errors
from server.services import folder_rules, ocr_fallback, pasted_images, phone_ids, steering, voice
from server.db import session as db_session
from server.orchestrator import (
    command_gate,
    env_snapshot,
    memory,
    promise_guard,
    run_trace,
    tool_loop,
    turn_context,
    turn_context_facts,
    turn_tools,
    untrusted,
)
# LOOP1 e: the prompt lives in answer_rules.py, one piece per rule. The old names stay here because tests read
# them as arslan._X; only _ANSWER_STABLE_PREFIX is used in this module.
from server.orchestrator.answer_rules import (  # noqa: F401
    ANSWER_STABLE_PREFIX as _ANSWER_STABLE_PREFIX,
    ANTI_FABRICATION as _ANTI_FABRICATION,
    ARSLAN_SYSTEM as _ARSLAN_SYSTEM,
    CAPABILITY_SELF as _CAPABILITY_SELF,
    CLARIFY_CHOICE_NUDGE as _CLARIFY_CHOICE_NUDGE,
    NO_BACKGROUND_EXEC as _NO_BACKGROUND_EXEC,
    NO_REPASTE as _NO_REPASTE,
    OUTPUT_RULES as _OUTPUT_RULES,
    VERSION_LINE as _VERSION_LINE,
    WEB_TOOL_GUIDANCE as _WEB_TOOL_GUIDANCE,
)
from server.orchestrator.tool_caller import ToolCaller
from server.ws import protocol
from arslan.llm import usage_sink
from arslan.execution_budget import governed
from arslan.llm import request_policy, trajectory
from arslan.llm.cached_system import build_cached_system
from server.services.task_context import scoped_turn
from server.services.task_repository import TaskError
from server.services import runtime_messages

logger = logging.getLogger(__name__)

EventSink = Callable[[dict], None]


# 0.1.59: which language a turn answers in, said explicitly every turn. "Reply in the user's
# language" alone lost to everything else in the context: an English request came back in
# Chinese (2026-10-09, DeepSeek, a promo recording), and the background job's goal, checks and
# the lesson after it followed. The user's latest message decides; a message with no words
# (a path, a number) follows the interface language. Paths, URLs and code are ignored, so
# "copy 发票.pdf to ~/Docs" is still English.
_LANGUAGE_NAMES = {"en": "English", "zh": "Chinese", "ja": "Japanese", "es": "Spanish",
                   "de": "German", "fr": "French", "tr": "Turkish", "ko": "Korean"}
_STOPWORDS = {
    "English": {"the", "and", "to", "of", "in", "is", "it", "for", "this", "that", "me", "my", "what",
                "which", "please", "from", "into", "with", "can", "you", "then", "how", "are", "do", "tell"},
    "Spanish": {"el", "los", "las", "que", "por", "para", "con", "una", "es", "mi", "qué", "cómo", "y", "del"},
    "German": {"der", "die", "das", "und", "ist", "nicht", "mit", "ich", "ein", "eine", "zu", "für",
               "bitte", "mein", "wie", "was"},
    "French": {"le", "les", "des", "et", "est", "une", "pour", "avec", "je", "mon", "ma", "dans", "sur", "du"},
    "Turkish": {"ve", "bir", "bu", "için", "ile", "ne", "çok", "ben", "sen", "nasıl", "mı", "mi"},
}
_NOT_WORDS = re.compile(r"`[^`]*`|https?://\S+|(?<!\w)[~/][^\s]*|\S+\.[A-Za-z0-9]{1,5}\b")


def reply_language(text: str | None, ui_locale: str | None = None) -> str:
    plain = _NOT_WORDS.sub(" ", text or "")
    kana = len(re.findall(r"[\u3040-\u30ff]", plain))
    hangul = len(re.findall(r"[\uac00-\ud7af]", plain))
    han = len(re.findall(r"[\u4e00-\u9fff]", plain))
    words = re.findall(r"[A-Za-zÀ-ÿĞğİıŞş]{2,}", plain)
    if kana:
        return "Japanese"
    if hangul and hangul >= len(words):
        return "Korean"
    if han and han >= len(words):
        return "Chinese"
    if words:
        lower = [w.lower() for w in words]
        scores = sorted(((sum(w in stop for w in lower), name) for name, stop in _STOPWORDS.items()), reverse=True)
        if scores[0][0] >= 2 and scores[0][0] > scores[1][0]:
            return scores[0][1]
        return "the language the user's latest message is written in (it is not Chinese)"
    return _LANGUAGE_NAMES.get((ui_locale or "").split("-")[0].lower(),
                               "the language of the user's latest message")


def language_line(text: str | None, ui_locale: str | None = None, call: str | None = None) -> str:
    """`call`: the language of the call the turn is spoken in, which holds whatever this message is written in."""
    lang = call or reply_language(text, ui_locale)
    # L11-1 (the user's memory-plan item 15, D5): a file and a message to someone else have their own rule.
    return (f"\n\nReply language for this turn: {lang}. Write everything meant for the user in it — "
            "the reply, a background job's goal and its checks, titles and notes — whatever language the "
            "instructions, examples, memory, tool results or earlier messages are in. "
            "A file you write follows the folder rules' language when they name one; otherwise it follows the "
            "user's message, as the reply does. A message to someone else follows that person's language when you "
            "know it (their earlier messages, or the user's words); otherwise ask.")


async def _ui_locale() -> str | None:
    try:
        return await runtime_messages.selected_locale()
    except Exception:  # noqa: BLE001 — the locale is guidance, never a reason to fail a turn
        return None


async def _turn_language_line(text: str | None, conversation_id: str | None = None) -> str:
    return language_line(text, await _ui_locale(), voice.language(conversation_id))


def _now_line() -> str:
    """The date and time in the turn's reference block, so "what time is it" and "in three minutes" need no search:
    the UTC hour, then this Mac's own time to the minute, as the turn started.

    The minute costs no prompt cache. `_turn_context` calls this once per turn, never per model call, and the block
    sits at the start of the turn's own request (K3): what comes before it (tools, system, earlier turns) is the same
    bytes whatever the time, and what comes after it is new in every turn anyway. A later turn sends an earlier one's
    request as it was stored (turn_replay.py), its time included, or as text without the block; neither is built again.

    The UTC hour alone was given at first (a bare date is wrong for a user near midnight), then this Mac's time from the
    same floored hour: asked at 23:28, the model said it was 23:00. Another place's time is worked out from the user's
    own time and its offset, which has the minutes and is right for half-hour zones too."""
    now = datetime.utcnow()
    here = now.replace(tzinfo=timezone.utc).astimezone()
    offset = here.strftime("%z")
    return (
        f"\n\nCurrent date & time (server clock, UTC): {now:%Y-%m-%d %H}:00 ({now:%A}), the hour only. "
        "This Mac's clock when this turn started, to the minute, the user's own time: "
        f"{here:%Y-%m-%d %H:%M} ({here:%A}), UTC{offset[:3]}:{offset[3:5]}. "
        "Use the user's own time for 'today' / 'now' / the current date and in what you say to them; for a place in "
        "another timezone convert from the user's own time and its UTC offset. Do NOT search the web for the current "
        "date/time."
    )


# Prompt-cache reorder (spec 2026-07-13, D1/D2/D3): the answer system is assembled as a
# byte-stable STABLE PREFIX (the static guards, same order as before, minus the timestamp)
# + a VOLATILE SUFFIX (everything per-turn/per-conversation). Kept as a named pure helper so
# the stable-prefix byte-stability invariant is directly testable.
# LOOP1 e: the prefix is built from one piece per rule in answer_rules.py (the version line too).


def _build_answer_system(*, route: str = ""):
    """Arslan's answer system: the static guards, plus a route's fixed text (background work's).

    0.1.63 K3: nothing per turn is in it any more, so it is the same bytes from turn to turn and Claude
    reads its cache entry (breakpoint ①, tools included) instead of rewriting it. What changes per turn
    rides at the start of the turn's request (`_turn_context`). CachedSystem keeps its two parts until
    v0.1.64 (K3 card §5: merge them into one then); the provider marks the system's last block.
    """
    return build_cached_system(_ANSWER_STABLE_PREFIX, route)


def _turn_context(*, addendum: str = "", facts: str, summary: str, kb_block: str, mcp_line: str = "",
                  environment: str = "", language: str = "", rules: str = "") -> str:
    """This turn's reference block (server/orchestrator/turn_context.py: built once per turn, never
    saved), in the order the system prompt carried it before K3: a resumed
    task's notes → facts → summary → knowledge → the MCP status line → (K5) the environment snapshot →
    (K10-1) the folder's rules → the reply language → the time (`_now_line`)."""
    body = (f"\n\n{addendum}" if addendum else "") + (f"\n\n{facts}" if facts else "")
    if summary:
        body += f"\n\nConversation summary so far:\n{summary}"
    body += kb_block + mcp_line + environment + (f"\n\n{rules}" if rules else "") + language + _now_line()
    return turn_context.wrap(body)


_with_turn_context = turn_context.prepend   # the turn's request: its block first, then what the user sent


async def _mcp_status_line() -> str:
    """0.1.61 §B1: one clause per switched-on MCP server that is not ready, so the model knows why
    its tools are missing. Volatile (never in the cached prefix). Only Arslan's own wording reaches
    the system prompt: a reason outside the supervisor's vocabulary is left out (ruling 6), and the
    state is said in the words a call to it is answered with (`executor.state_words`), never a raw
    state word. A `ready` with no live session (`ready_now`) is still starting."""
    from server.db.models import MCPServer
    from server.mcp.executor import status_clauses
    try:
        async with db_session.AsyncSessionLocal() as db:
            rows = (await db.execute(select(MCPServer).where(MCPServer.host_allowed.is_(True))
                                     .order_by(MCPServer.id))).scalars().all()
    except Exception:  # noqa: BLE001 — a status line is context, never a reason to fail a turn
        logger.warning("mcp status line unavailable", exc_info=True)
        return ""
    clauses = status_clauses(rows)
    if not clauses:
        return ""
    return ("\n\nMCP servers not available right now: " + "; ".join(clauses) + ". Their tools are "
            "not in your list this turn. Don't edit config files or start them from the terminal; "
            "tell the user what is wrong and what they can do.")
















# ── vision (S4.2-e) ─────────────────────────────────────────────────────────
# Two pure functions so the two halves of an image turn can be tested without
# a provider: what the MODEL sees, and what gets PERSISTED. D4 (v0.1.66 beta.4, reversing decision ③A): a picture is
# saved with its conversation and named in the stored message, and later turns send the newest ones again
# (`_history_pictures`, server/services/pasted_images.py).

def build_user_blocks(
    user_message: str,
    attached_context: str | None,
    images: list[dict] | None,
) -> str | list[dict]:
    """The user content handed to the LLM.

    Returns a plain STRING when there are no images — every text-only turn in
    the app must keep the exact payload it had, and a one-element block list
    would reshape all of them for nothing."""
    text = user_message
    if attached_context:
        text = f"[Attached material]\n{attached_context}\n\n[User message]\n{user_message}"
    if not images:
        return text
    blocks: list[dict] = [{"type": "text", "text": text}]
    for img in images:
        if isinstance(img.get("source_locator"), str):
            blocks.append({"type": "text", "text": "Image source locator (attachment data): " + img["source_locator"][:500]})
        blocks.append({
            "type": "image",
            "mime_type": img.get("mime_type") or "image/png",
            "data": img.get("data") or "",
            # D4: where it was saved, so the text read off it is kept there (model_step); never sent
            **({"_saved_path": img["saved_path"]} if img.get("saved_path") else {}),
        })
    return blocks


#: How `persisted_user_text` starts each picture's line, after the message: this, the file's name, then "]" or, for a
#: saved picture, where it was saved (`pasted_images.reference`).
PICTURE_LINE = pasted_images.PICTURE_LINE
#: How the Bridge starts the line it puts after a message for each file from the iPhone (ConversationLinks.attach):
#: this, the file's name, " → " and where it was saved.
PHONE_FILE_LINE = "Attached from iPhone: "
#: What a later turn is given for such a line (`later_texts`): this, then where the files are, when that is known.
PHONE_FILES_NOTE = "[Files from the user's iPhone came with this message."
#: The whole of a phone file's line, also one whose name has a line break (`later_texts`).
_FILE_LINE = re.compile(rf"^{re.escape(PHONE_FILE_LINE)}(?:.*?(?:\n(?!%s).*?)*? → )?.*" % "|".join(
    map(re.escape, (PHONE_FILE_LINE, PICTURE_LINE, pasted_images.PICTURE_NOTE))), re.M)


def persisted_user_text(user_message: str, images: list[dict] | None, saved: list[dict | None] | None = None) -> str:
    """What goes into arslan_messages.

    NOT the image: `content` is a Text column, and base64 in it would bloat the
    database and every backup. Each picture is one line naming the file; with `saved` (the model's copy, `content`)
    the line also says where the picture was saved, which later turns read to send it again and read_file opens.
    Without it, the window's copy (`display_content`): the name only."""
    if not images:
        return user_message
    saved = list(saved or ())
    names = "\n".join(pasted_images.reference(i.get("name") or "image", saved[n] if n < len(saved) else None)
                      for n, i in enumerate(images))
    return f"{user_message}\n{names}" if user_message else names


def typed_text(stored: str) -> str:
    """NET-a (Codex round 1, F3): what the user typed of a stored user message, without the file names
    `persisted_user_text` and the Bridge put after it (`split_files`, as in the message's own turn). A file's name is
    not the user's words."""
    return split_files(str(stored or ""))[0]


def split_files(text: str) -> tuple[str, str]:
    """What the user said in a message, and the rest: from the first line that starts as a phone file's or a picture's
    does, that line and everything after it, so nothing of a name counts as his words, whatever it holds (a newline too).
    What he typed or pasted below such a line goes with it. The host's note in a phone file's line's place too."""
    at = min((i for mark in (PHONE_FILE_LINE, PICTURE_LINE, PHONE_FILES_NOTE)
              if (i := f"\n{text}".find(f"\n{mark}")) >= 0), default=-1)
    return (text, "") if at < 0 else (text[:at].removesuffix("\n").removesuffix("\n"), text[at:])


async def later_texts(stored: list[str], folders: list | None = None) -> list[str]:
    """The user's stored messages as a model gets them after their own turn (the history, a summary, a side chat's start, a
    title): each phone file's line is one fixed sentence instead, said once a message, so a file's name never stands
    there as his words. One with no " → " is a name with a line break, from an older Bridge: it goes on up to the next
    line that has it, if no other file's or picture's stands before. Only for what a model is given: never stored, shown
    or compared.
    `folders`: where the conversation's pictures are; each picture's line is a sentence too (`pasted_images.without_names`).
    None, the history: its pictures are found by their lines, which `_history_pictures` then replaces."""
    if folders is not None:
        stored = [pasted_images.without_names(text, folders) for text in stored]
    if not any(f"\n{PHONE_FILE_LINE}" in f"\n{text}" for text in stored):
        return stored
    from server.services import settings_service
    async with db_session.AsyncSessionLocal() as db:
        work_folder = await settings_service.workspace_dir(db)
    given = []
    for text in stored:
        lines: list[str] = []
        for line in _FILE_LINE.sub(lambda found: _files_note(found[0], work_folder), text).split("\n"):
            if not line.startswith(PHONE_FILES_NOTE) or line not in lines:
                lines.append(line)
        given.append("\n".join(lines))
    return given


def _files_note(line: str, work_folder) -> str:
    """The sentence for a phone file's line. It names the folder only when the line's path is one name in this work folder's
    Inbox/iPhone/<date>/ (`api/phone.save_inbox_file`), and from the folder and the date as read, not from the line."""
    inbox = f"{work_folder}/Inbox/iPhone"
    name, _, saved = line.partition(f" → {inbox}/")
    day, _, file = saved.partition("/")
    try:
        parsed = date.fromisoformat(day).isoformat()
    except ValueError:
        parsed = None
    if work_folder is None or parsed != day or not file or "/" in name + file:
        return f"{PHONE_FILES_NOTE}]"
    return f"{PHONE_FILES_NOTE} They are in the folder {inbox}/{parsed}. List it when you need them.]"


@governed
@scoped_turn
async def handle_user_message(
    conversation_id: str,
    user_message: str,
    emit: EventSink,
    *,
    attached_context: str | None = None,
    images: list[dict] | None = None,
    confirm_command=None, confirm_workspace_write=None, confirm_schedule=None,
    source: str | None = None,
    from_side_chat: str | None = None,
    said_at: datetime | None = None,
    came_in: tuple[str | None, str | None] = (None, None),
    whole: str | None = None,
    attached: list[dict] | None = None,
    his: voice.Sentence | None = None,
) -> None:
    """Process one user turn end-to-end, emitting event dicts for the transport layer.
    `source` is "phone" for a message the Arslan Bridge forwarded from a paired iPhone. `whole`: the message as it
    came, when it has a line about a file: what is stored and shown. `user_message` is then only what stands before that
    line; the line and everything after it are in `attached_context` (`split_files`).
    `from_side_chat`: the window's "Bring back to main" (SIDE-2) quoted that side chat's reply. When it carries outside
    content (`side_chats.brought_back`), the message is stored as `side_chats.BACK_SOURCE`, so the hosts it names are
    never the user's (`net_policy._named`), and framed (`untrusted.brought_back`), so every later turn reading it
    starts marked, as for a sub-session's brief; its own answer starts marked, recording them as outside content's,
    and no fact or lesson is noticed from it (as from an attachment, which never reaches `turn_facts`).
    One that carries none and names a site that chat only knows from a tool's result is stored so too, and marks nothing
    (`side_chats.brings_a_site`). Any other message that is only the quote, so that says nothing of how it came in, is
    stored as pasted.
    `said_at`: when the user sent it (`memory.add_message`). `came_in`: how (`ws/protocol.came_in`); not known when it
    is stored as `side_chats.BACK_SOURCE`, whose text isn't the user's. `attached`: the message's files
    (`ws/protocol.attached`), kept beside it for the window; the turn isn't told them. `his`: the sentence of a call that it is."""
    from server.services import conversation_titles, side_chats, whose_words
    back = bool(from_side_chat) and await side_chats.brought_back(conversation_id, from_side_chat)
    brought = "\n".join(user_message[start:end] for start, end in whose_words.widened(
        user_message, whose_words.pastes(user_message, *came_in))) or user_message        # not what he typed under it
    quoted = back or bool(from_side_chat) and await side_chats.brings_a_site(conversation_id, from_side_chat, brought)
    came_in = (None, None) if quoted else ("pasted", None) if from_side_chat and came_in[0] is None else came_in
    if images and came_in[0] in ("pasted", "mixed") and came_in[1] is None:
        # the pictures' lines, added below, aren't part of what he pasted
        came_in = (came_in[0], json.dumps([[0, len(whole or user_message)]]))
    # 1. persist the user turn. D4: its pictures are saved with the conversation first, and the model's copy names
    #    where (`persisted_user_text`); the window's copy names the files only. Never base64 in the Text column.
    saved = await asyncio.to_thread(pasted_images.save, conversation_id, images) if images else []
    stored_text = persisted_user_text(whole or user_message, images)
    context_text = persisted_user_text(whole or user_message, images, saved)
    framed = untrusted.brought_back(context_text) if back else None
    try:
        storing = memory.add_message(conversation_id, "user", framed or context_text,
                                     **({"display_content": stored_text}
                                        if framed or context_text != stored_text else {}),
                                     source=side_chats.BACK_SOURCE if quoted else source,
                                     said_at=said_at, came_in=came_in, attached=attached)
        source_message_id = await (voice.stored(his, storing) if his is not None else storing)
    except BaseException:
        # Never stored (the conversation was deleted meanwhile): nothing names them. A cancel can also arrive after the
        # row was committed; then the message names them and they stay.
        if saved and not await _stored_naming(conversation_id, saved):
            pasted_images.discard(saved)
        raise
    if images:      # where each one was saved, so the text read off a refused one is kept beside it
        images = [{**img, "saved_path": got["path"]} if got else img for img, got in zip(images, saved)]
    if source == "phone":
        # A Mac window open on this conversation did not type it — show it there live,
        # labelled "from iPhone". Raw emit, never journaled: it is in the history now.
        emit(protocol.message(source_message_id, stored_text, "user") | {"source": "phone"})
    from server.services.task_context import source_message
    # the places are those of the message as it came; `user_message` is its beginning where it has a line about a file
    own = whose_words.part(whole or user_message, *came_in, source)[:len(user_message)]
    source_message(source_message_id, "" if back else own)
    reply = {"id": None, "run": None}    # K2b: the reply this turn ended with, as its stream_end said

    def watch(event: dict) -> None:
        if event.get("type") == "stream_end" and isinstance(event.get("message_id"), int):
            reply["id"] = event["message_id"]
        if reply["run"] is None and type(event.get("run_id")) is int:
            reply["run"] = event["run_id"]   # v0.1.64: the turn's run, which host_run puts on each of its events
            if his is not None:
                voice.began(his, event["run_id"])
        emit(event)
    # a goal's note is only part of the text, so the places don't go along ("mixed" is then all not his)
    if not images and await _goal_command(conversation_id, user_message, watch, source=source, came_in=came_in[0]):
        conversation_titles.name_later(conversation_id)
        return
    from server.services import personal_context, task_context
    active_context = personal_context.current()
    if active_context is not None and task_context.precise_text_request(user_message):
        from dataclasses import replace
        with personal_context.bind(replace(active_context, no_memory=True)), \
                untrusted.carried(back, text=user_message, by=untrusted.FOLLOWED):
            await _handle_answer(conversation_id, user_message, watch, attached_context=attached_context,
                                 images=images, confirm_command=confirm_command,
                                 confirm_workspace_write=confirm_workspace_write, confirm_schedule=confirm_schedule,
                                 source=source, steerable=True, asked=whole)
        conversation_titles.name_later(conversation_id)
        return

    # 0.1.48: one Arslan, one loop. Every message goes straight to the agent and its
    # tools; nothing decides beforehand what kind of message it is. The pre-turn router
    # this replaces was the expert-era dispatcher: an extra model call per message that
    # could answer in the agent's place. "Add today's to-dos to Reminders" came back as
    # a canned "no preset for that connector" and never reached a tool.
    with untrusted.carried(back, text=user_message, by=untrusted.FOLLOWED):
        await _handle_answer(conversation_id, user_message, watch, attached_context=attached_context,
                             images=images, confirm_command=confirm_command,
                             confirm_workspace_write=confirm_workspace_write, confirm_schedule=confirm_schedule,
                             source=source, steerable=True, asked=whole)
    conversation_titles.name_later(conversation_id)
    # Durable facts, noticed after the answer (the router used to do this before it), and
    # compaction: both after the turn, outside its lock (K2b). The budget is the turn's, noted on
    # the turn's run as before.
    budget = await memory.turn_budget(conversation_id, has_images=bool(images))
    _after_turn_later(conversation_id, user_message, emit, active_context, budget=budget, reply_id=reply["id"],
                      run_id=reply["run"], notice=not back)


async def _goal_command(conversation_id: str, user_message: str, emit: EventSink, *, source: str | None,
                        came_in: str | None) -> bool:
    """L7-3: `/goal`, parsed here and nowhere else (never in `_handle_answer`, so a scheduled prompt or a resumed
    instruction stays plain text), before any model call, and only with the `goal_mode` setting on (the one place
    it is read). The reply is one host line, as the turn's run. False: not a `/goal` command, the turn goes on."""
    from server.services import goal_command, host_run, settings_service
    rest = goal_command.parse(user_message)
    if rest is None:
        return False
    from server.db import session as db_session
    async with db_session.AsyncSessionLocal() as db:
        if not await settings_service.goal_mode(db):
            return False

    async def body(run_emit):
        # L7-5h: the window shows "drafting the checks" with a Cancel (the run's own stop) while the draft is asked.
        line = await goal_command.handle(conversation_id, rest, source=source, came_in=came_in,
                                         drafting=lambda: run_emit({"type": "goal_drafting"}))
        run_emit({"type": "stream_chunk", "content": line})
        run_emit({"type": "stream_end", "message_id": await memory.add_message(conversation_id, "arslan", line)})
        await goal_command.publish(conversation_id, run_emit)    # L7-6: the goal's card, when no job of it runs
        return line
    await host_run.execute(conversation_id, user_message, emit, body)
    return True


# K2b (U5 ①②): the post-turn jobs still running, and each conversation's latest one.
_AFTER_TURN: set[asyncio.Task] = set()
_after_turn_tail: dict[str, asyncio.Task] = {}
AFTER_TURN_SECONDS = 300


def _after_turn_later(conversation_id: str, user_message: str, emit: EventSink, turn_context,
                      *, budget: int, reply_id: int | None, run_id: int | None = None, notice: bool = True) -> None:
    """Look for facts and compact after the turn has returned, so its lock is free and the next
    message starts at once (K2b; U5 ①, M3 #11).

    Its own task, detached from the finished turn (`task_service.detached_context`: no turn
    checkpoint, its own budget; the model calls keep their ledger scopes `memory_facts` and
    `memory`), referenced until done. One conversation's jobs run in turn, so a job sees what the
    one before it saved. A job still pending when the process exits is lost: the next turn's job reads
    its message (`turn_facts`; a practice already handed to `lessons.capture` goes with the process), and the next
    compaction covers its history (K2 card). Deleting the
    conversation does not stop a pending job's facts either: memories outlive a conversation by
    design; its summary is not written back (memory.maybe_compact). What it judges belongs to the turn's run
    (`run_id`, v0.1.64: judgments.run_id); the turn's run is over by then, so the id is bound for the job."""
    from server.services import judgment, task_service
    loop = asyncio.get_running_loop()
    previous = _after_turn_tail.get(conversation_id)
    if previous is not None and previous.get_loop() is not loop:
        previous = None                 # left by a loop that has ended (tests run one loop each)
    with judgment.of_run(run_id):        # the job's context is copied from here
        job = loop.create_task(
            _after_turn(conversation_id, user_message, emit, turn_context, budget=budget, reply_id=reply_id,
                        after=previous, notice=notice, run_id=run_id),
            context=task_service.detached_context())
    _AFTER_TURN.add(job)
    _after_turn_tail[conversation_id] = job

    def done(finished: asyncio.Task) -> None:
        _AFTER_TURN.discard(finished)
        if _after_turn_tail.get(conversation_id) is finished:
            del _after_turn_tail[conversation_id]
    job.add_done_callback(done)


async def _after_turn(conversation_id: str, user_message: str, emit: EventSink, turn_context,
                      *, budget: int, reply_id: int | None, after: asyncio.Task | None, notice: bool = True,
                      run_id: int | None = None) -> None:
    """`notice`: facts and lessons are looked for in this turn's message (SIDE-2: never in a bring-back carrying
    outside content). What a call misheard is in no reading (`memory.unsaid`), and nothing is saved when he takes
    something back while it is read. Compaction runs either way."""
    if after is not None:
        await asyncio.wait([after])
    try:
        async with asyncio.timeout(AFTER_TURN_SECONDS):
            try:
                context = await _job_context(conversation_id, user_message, turn_context)
            except Exception as exc:  # noqa: BLE001 — no context, no facts; compaction needs none
                logger.info("post-turn facts skipped: %s", type(exc).__name__)
                context, look = None, False
            else:
                # Not in a temporary conversation or one where memory or learning is switched off.
                look = notice and (context is None or not (context.temporary or context.no_memory
                                                           or context.no_learning))
            from server.services import personal_context, turn_facts
            unsaid = memory.times_unsaid(conversation_id)

            async def recheck():                # right before anything is saved: the model call takes seconds
                again = await _job_context(conversation_id, user_message, turn_context)
                return None if (again is None or again.temporary or again.no_memory or again.no_learning
                                or memory.times_unsaid(conversation_id) != unsaid) else again
            if look:
                with personal_context.bind(context) if context is not None else contextlib.nullcontext():
                    await turn_facts.capture(conversation_id, user_message, _quiet(emit, reply_id),
                                             recheck=recheck if turn_context is not None else None)
            elif context is not None and (context.no_memory or context.no_learning):
                with personal_context.bind(context):
                    await turn_facts.pass_over(conversation_id)
            await memory.maybe_compact(conversation_id, budget=budget)
    except Exception as exc:  # noqa: BLE001 — a post-turn job never surfaces anywhere
        logger.warning("post-turn job failed for %s: %s", conversation_id, type(exc).__name__)


async def _job_context(conversation_id: str, user_message: str, turn):
    """The job's memory context. It keeps the turn's identity: task, run and message, which a saved
    fact cites as its source (deleting a memory entry suppresses later ones from the same source:
    memory_repository._not_suppressed). It takes the stricter of the turn's switches and the
    conversation's, read again now: one turned off while the answer ran is respected. None when the
    turn had none (memory not active)."""
    if turn is None:
        return None
    from dataclasses import replace

    from server.services import task_context
    now = await task_context.load(conversation_id, user_message=user_message)
    return replace(
        turn, lease=None,
        no_memory=turn.no_memory or now.no_memory, no_learning=turn.no_learning or now.no_learning,
        temporary=turn.temporary or now.temporary,
        model_is_local=turn.model_is_local and now.model_is_local,
        cloud_memory_default=turn.cloud_memory_default and now.cloud_memory_default,
        allow_sensitive=turn.allow_sensitive and now.allow_sensitive,
        auto_activate_noticed=turn.auto_activate_noticed and now.auto_activate_noticed,
    )


def _quiet(emit: EventSink, reply_id: int | None) -> EventSink:
    """The job's frames arrive after stream_end; the window may be gone by then. Nothing is retried.
    A remembered fact names the reply its turn ended with: the window puts the line under it."""
    def send(event: dict) -> None:
        if reply_id is not None and event.get("type") in {"fact_saved", "memory_proposed"}:
            event = {**event, "reply_message_id": reply_id}
        try:
            emit(event)
        except Exception:  # noqa: BLE001 — the window may be gone after stream_end; nothing is retried
            pass
    return send








def _frame_usd(buckets: list[dict]) -> float | None:
    """Review I2: USD for a turn = SUM of each (model, provider) bucket priced at
    ITS OWN rate — never the primary bucket's rate applied to summed tokens (a
    mixed-model turn would silently bill sonnet tokens at haiku prices). None
    (unknown, not free) when there are no buckets, any bucket is estimated
    (estimates are never priced — the existing gate, kept), or any bucket's
    model/provider has no known price (a partial sum would understate cost).
    K4a: a bucket's dollars are the sum of its responses' prices by cache tier
    (prices.usd_for_usage, reported with each response); input and output alone
    understated Anthropic's cache and overstated DeepSeek's hits. #1299: one rule with a run's and a ledger
    row's stored price (`usage_sink.priced`)."""
    return usage_sink.priced(buckets)


def _frame_models(buckets: list[dict]) -> list[dict]:
    """Every (model, provider) that ran this turn, busiest first.

    A bucket with no model name is DROPPED rather than rendered: usage_sink allows
    model=None, and printing "None" as a model would be a confident-looking lie on the
    one line meant to be trustworthy.
    """
    named = [b for b in buckets if b.get("model")]
    named.sort(key=lambda b: (b.get("tokens_in") or 0) + (b.get("tokens_out") or 0),
               reverse=True)
    return [{"model": b["model"], "provider": b.get("provider")} for b in named]


def _usage_frame(detail: dict) -> dict:
    """S3-M3 Task 5: per-turn usage payload for a terminal stream_end frame.

    MUST be built while the turn's ``usage_sink.collecting()`` scope is still open —
    both the passed ``detail()`` snapshot and ``usage_sink.total()`` read the active
    contextvars. ``estimated`` mirrors finalize's ``tokens_estimated`` rule
    (``tokens_in is None`` — detail() already blinds totals when any bucket is
    estimated). ``usd`` is per-bucket-summed (review I2, _frame_usd) and None
    whenever it can't be known honestly (unknown model / estimated tokens); the key
    is ALWAYS present so the frontend can tell "unknown cost" (null) apart from
    "free" ($0)."""
    return {
        "tokens_in": detail["tokens_in"],
        "tokens_out": detail["tokens_out"],
        "tokens_total": usage_sink.total(),
        "calls": usage_sink.calls(),
        # 0.1.58 §6: the last call's input — the composer's context ring. K3: the whole input, cache
        # reads and writes included (Anthropic's input_tokens leaves them out).
        "last_input": usage_sink.last_input(),
        # K4b: the last request's parts, estimated (system, tools, context, history, turn): the ring's
        # breakdown. None when no request was measured (a plain streamed answer).
        "context_parts": usage_sink.context_parts(),
        # K3: what this reply read from the provider's cache, of its whole input (the footer's hit rate);
        # cache_read is None when the provider reported nothing about its cache.
        "cache_read": detail.get("cache_read"),
        "input_total": detail.get("input_total"),
        "estimated": detail["tokens_in"] is None,
        "usd": _frame_usd(detail["buckets"]),
        # 🔴 Who answered. detail() has computed this every turn and _usage_frame threw
        # it away — Run rows carry model/provider, but the chat answer path writes no
        # Run row, so the surface a person actually watches has never said. Spec ② can
        # now route a task to a different model on purpose, and "no silently swapping
        # models and spending the user's money" is unenforceable if nothing reports it.
        #
        # ALL of them, biggest first — not usage_sink.primary(). primary() is the right
        # default for one label, and using it here would hide precisely the multi-model
        # turn this exists to reveal.
        "models": _frame_models(detail["buckets"]),
    }


async def _read_images_locally(images: list[dict]) -> str | None:
    """Tier 2 for a chat turn: hand the pictures to the system recogniser.

    Returns a block of text to append to the user's message, or None when
    nothing was read — None is the honest answer and the caller shows the
    "switch models" advice instead of inventing a recovery.

    The transcription is LABELLED. A retrieval hit renders as "[source] text"
    and this is the same problem in the turn itself: the model must not read
    characters lifted off a picture as if the user had typed them."""
    import base64

    from server.services import ocr_fallback, ocr_vision

    language = chosen = None
    parts = []
    for img in images:
        # D4: a saved picture is read once; what was read (or that nothing was) is kept beside it for later turns.
        text = pasted_images.cached_ocr(img.get("saved_path"))
        if text is None:
            if language is None:
                language = await ocr_fallback.current_ui_language()
                chosen = await ocr_fallback.current_ocr_languages()
            try:
                raw = base64.b64decode(img.get("data") or "")
            except Exception as exc:  # noqa: BLE001 — a bad attachment is not fatal
                logger.warning("could not decode an attached image for OCR: %s", exc)
                continue
            text, status = ocr_fallback.read_locally(
                raw, ui_language=language, chosen_languages=chosen)
            if status not in (ocr_vision.OK, ocr_vision.NO_TEXT):
                continue                    # not known to hold no text: read again next time
            text = text if status == ocr_vision.OK else ""
            pasted_images.keep_ocr(img.get("saved_path"), text)
        if text.strip():
            parts.append(f"{ocr_fallback.ocr_source(img.get('name') or 'image')}\n{text}")
    return "\n\n".join(parts) if parts else None


async def _stored_naming(conversation_id: str, saved: list) -> bool:
    """D4: whether a stored message of the conversation names one of these saved pictures (by its id). True when it
    can't be told: keeping a picture nothing names is harmless, deleting one a message names is not."""
    ids = [got["id"] for got in saved if got]
    if not ids:
        return False
    from server.db.models import ArslanMessage
    try:
        async with db_session.AsyncSessionLocal() as db:
            return await db.scalar(select(ArslanMessage.id).where(
                ArslanMessage.conversation_id == conversation_id,
                ArslanMessage.content.contains(f"id {ids[0]})]")).limit(1)) is not None
    except Exception:  # noqa: BLE001 — can't tell (database busy or gone): keep the pictures, deleting is the worse error
        return True


async def _picture_model(conversation_id: str) -> str:
    """D4: which model a turn sending pictures goes to (`tool_loop._adapter_for_turn`, as `has_images` picks it), to
    remember a refusal by: its protocol, provider, endpoint and model. "" when it can't be told (never fails a turn)."""
    try:
        adapter = await tool_loop._adapter_for_turn(has_images=True, conversation_id=conversation_id)
    except Exception:  # noqa: BLE001 — unknown: every unknown model shares one memory
        return ""
    return pasted_images.model_key(adapter)


def _history_pictures(history: list[dict], budget: int, folders: list, *,
                      as_text: bool = False) -> tuple[list[dict], list[tuple], str | None]:
    """D4: the history with the newest `budget` pictures saved from earlier turns (`pasted_images.references`, in this
    conversation's `folders`) back in their user messages as image blocks, after the message's text. Every picture's
    line, sent again or not, is a sentence with where the picture is now (`pasted_images.without_names`). `as_text` (this model refused pictures here): the text read off each before, when there is some,
    instead of the picture. A message brought in from outside (a sub-session's brief, a side chat's reply) is left as
    it is.

    Returns the history, what went in as pictures ((index, [ref...]) per message, newest first), and, when a picture
    of an earlier turn went in either way, the text read off them so far ("" when none): a picture is outside content
    (S64-0b), on every turn that carries it."""
    out, sent, left, earlier = list(history), [], max(0, budget), None
    for index in range(len(out) - 1, -1, -1):
        message = out[index]
        content = message.get("content")
        if message.get("role") != "user" or not isinstance(content, str) \
                or content.startswith(untrusted.USER_FRAMES):
            continue
        refs = pasted_images.references(content, folders)
        content = pasted_images.without_names(content, folders)
        message = out[index] = {**message, "content": content}
        refs = refs[-left:] if left > 0 else []
        if not refs:
            continue
        left -= len(refs)
        read = [(ref, pasted_images.cached_ocr(ref["path"])) for ref in refs]
        texts = [f"{ocr_fallback.ocr_source('image')}\n{text}" for _, text in read if text and text.strip()]
        earlier = "\n\n".join(filter(None, (earlier, *texts)))
        if as_text:
            if texts:
                out[index] = {**message, "content": content + "\n\n" + "\n\n".join(texts),
                              trajectory.PICTURES_READ: len(texts)}
            continue
        blocks = [(ref, pasted_images.block(ref)) for ref in refs]
        blocks = [(ref, b) for ref, b in blocks if b is not None]
        if blocks:
            out[index] = {**message, "content": [{"type": "text", "text": content}, *(b for _, b in blocks)]}
            sent.append((index, [ref for ref, _ in blocks]))
    return out, sent, earlier


async def _history_read_locally(history: list[dict], sent: list[tuple]) -> tuple[list[dict], str]:
    """The history `_history_pictures` sent pictures in, for a model that refused them: each message back to its text,
    with the text read off its pictures (read once: `_read_images_locally`). Returns it and all that was read."""
    out, read = list(history), []
    for index, refs in sent:
        images = [{"saved_path": ref["path"],
                   "data": "" if pasted_images.cached_ocr(ref["path"]) is not None
                   else (pasted_images.block(ref) or {}).get("data", "")} for ref in refs]
        text = await _read_images_locally(images)
        content = out[index]["content"]
        content = content[0]["text"] if isinstance(content, list) else content
        out[index] = {**out[index], "content": f"{content}\n\n{text}" if text else content}
        if text:
            read.append(text)
    return out, "\n\n".join(read)


async def _handle_answer(
    # extra_system: notes for this turn only (a resumed task's). Since K3 they ride in the turn's
    # reference block at the start of its request, not in the system prompt.
    conversation_id: str, user_message: str, emit: EventSink, *, extra_system: str = "",
    attached_context: str | None = None, images: list[dict] | None = None,
    confirm_command=None, confirm_workspace_write=None, confirm_schedule=None,
    source: str | None = None, steerable: bool = False, asked: str | None = None,
) -> str | None:
    """`steerable` (K9b): this turn holds the conversation's turn lock with its steering box open (a socket's
    chat turn or a resumed task), so it reads what the user sends meanwhile; a scheduled run never does.
    `asked`: what the run's record, which the user sees, says was asked, when that isn't `user_message`: that is Arslan's
    own text, or only the words of a message with a line about a file (`handle_user_message`, `whole`)."""
    from server.services import host_run

    async def body(run_emit):
        return await _handle_answer_body(
            conversation_id, user_message, run_emit, extra_system=extra_system,
            attached_context=attached_context, images=images,
            confirm_command=confirm_command, confirm_workspace_write=confirm_workspace_write,
            confirm_schedule=confirm_schedule, source=source, steerable=steerable)

    return await host_run.execute(conversation_id, user_message if asked is None else asked, emit, body,
                                  has_images=bool(images))


# 0.1.63 D1: a turn from the paired iPhone. A host fact in the status block, never the system prompt
# (it stays byte-stable for the prompt cache, K3): a path on the Mac means nothing on the phone.
PHONE_NOTE = ("The user is on their iPhone: a path on this Mac is no use to them. A file they ask for "
              "(a screenshot, chart, export or document) reaches them only through attach_file, under your "
              "answer.")
#: ASK1-b (v0.1.64): a scheduled task's own fire runs commands that need no OK, in the sandbox; the model is told up
#: front what is refused rather than finding out from a refusal.
SCHEDULED_NOTE = ("This is a scheduled run and nobody is there to approve anything. run_command runs inside the "
                  "sandbox, in Arslan's own folder, and only commands that need no OK: one that would ask (leaving "
                  "the sandbox, a risky command, a rule that asks) is refused, never waited on. Save what you make "
                  "with write_file, in Arslan's own folder; a step that needs the user's OK is refused and listed "
                  "under the task on their Scheduled page.")
#: Every other run with nobody to ask (the heartbeat, a sub-session's turn with nobody to ask) runs no command.
UNATTENDED_NOTE = ("Nobody is there to approve anything in this run: it runs no commands (run_command is not "
                   "available here). Save what you make with write_file, in Arslan's own folder; a step that needs "
                   "the user's OK is refused and listed for the user.")


BACKGROUND_SYSTEM = (
    "\n\nYou are now doing a piece of work in the BACKGROUND. The user started it and is free to talk "
    "about other things; they are not watching this run. Work through it with your tools until the "
    "completion criteria are met. Do not ask chatty questions: if something essential is missing and "
    "cannot be found, stop and say exactly what is missing. Go deeper, not bigger: work from the raw "
    "material, run what can be run, and don't widen the scope yourself. End with a result for the user, "
    "written as a "
    "report (outcome first, one action per sentence, one name per thing, say who did it), in three parts: "
    "what you checked yourself, with the evidence (a file path, a command's result); what the user "
    "should look at, at most one or two things that need a person's judgment; and what you did not "
    "check (not run, failed, or only stated). Add a short fourth part, 'Suggestions, not done', only when "
    "there is something real to suggest beyond what was asked. Say where any output is.")


_LIVE_TURN_ONLY = frozenset({"ask_user_choice", "start_background_work", "background_status", "stop_background_work"})


async def _background_tools() -> list[dict]:
    """The host toolset minus anything that only makes sense inside a live turn."""
    return [tool for tool in await _arslan_tools() if tool["key"] not in _LIVE_TURN_ONLY]


async def _background_callable() -> list[dict]:
    """What a job may run (K7): the same, over every reachable tool."""
    return [tool for tool in await _callable_tools() if tool["key"] not in _LIVE_TURN_ONLY]


#: Q1 (v0.1.64): a quick question is shown, and may call, these read-only tools and nothing else: an allowlist over
#: every tool, with no find_tools or use_tool. Read from the conversation's stored kind (migration 0071), never from a
#: frame, so a Bridge error can't widen it. v0.1.65 (decision A4): my_status too, so "how is my Mac doing?" is answered.
QUICK_TOOLS = frozenset({"web_search", "web_extract", "recall", "conversation_search", "my_status"})


def quick_note(language: str) -> str:
    """Short and sourced is said here, in the turn's own notes; the system prompt stays byte-stable (K3). The phone's
    button is named in the reply's language only (v0.1.65: an English reply carried 「新对话」): the iPhone's own labels."""
    button = "「新对话」" if language == "Chinese" else '"New conversation"'
    return ("This is a quick question from the user's iPhone: answer in a few sentences and name your sources "
            "(links) when you used the web. Here you can only search the web, read a page, look in the user's "
            "memory and earlier conversations, and check your own status (my_status). When they ask for something "
            "that needs the computer (a screenshot, a file, running something, acting on the Mac), say plainly that "
            f"a quick ask can't do that, and that they can start a new conversation from the phone's sidebar ({button}) "
            "or ask on the Mac.")


async def _quick_tools() -> list[dict]:
    return [tool for tool in await _every_tool() if tool["key"] in QUICK_TOOLS]


#: SIDE-1 (v0.1.64): a side chat's turns are told what it is; the system prompt stays byte-stable (K3).
SIDE_NOTE = ("This is a side chat beside one of the user's conversations: you see that conversation up to where the "
             "user branched, then this side chat, and nothing said here reaches it unless the user brings it back. "
             "Here you can only read files, list folders, search files, search the web and read a page: no commands, "
             "no file changes, nothing saved to memory, no background work or schedules. For any of those, the user asks in the "
             "main conversation.")


async def _side_tools() -> list[dict]:
    """SIDE-1: what a side chat is shown, and all it may run: `side_chats.TOOLS`, each only while its traits say it
    reads, with no find_tools or use_tool."""
    from server.registry.tool_defs import TRAITS
    from server.services import side_chats
    return [tool for tool in await _every_tool()
            if tool["key"] in side_chats.TOOLS and TRAITS[tool["key"]].effect == "read"]


async def _stored_kind(conversation_id: str) -> tuple[str | None, bool | None]:
    """What the conversation is, as stored (0071): `quick`, `chat`, `side`, or None (worked out on each read); and, for
    a side chat, whether it started as having read outside content (0101; NULL counts as yes)."""
    from sqlalchemy import select

    from server.db.companion_models import ConversationContext
    async with db_session.AsyncSessionLocal() as db:
        row = (await db.execute(select(ConversationContext.kind, ConversationContext.outside_at_start).where(
            ConversationContext.id == conversation_id))).first()
    return (row.kind, row.outside_at_start) if row else (None, None)


async def _with_project_card(facts: str) -> tuple[str, str]:
    """0.1.56 §8: in a project's conversation the model sees the project — name, finish
    line, current level and its open checkpoints — beside the memory block. Also returns the card itself
    (empty when none went in): INB2 counts it as project material (#475 H2)."""
    from server.services import personal_context, project_plan
    ctx = personal_context.current()
    if ctx is None or not ctx.project_id:
        return facts, ""
    try:
        async with db_session.AsyncSessionLocal() as db:
            card = await project_plan.card_text(db, ctx.project_id)
    except Exception:  # noqa: BLE001 — the card is context, never a reason to fail a turn
        logger.warning("project card unavailable", exc_info=True)
        return facts, ""
    return (f"{facts}\n\n{card}".strip(), card) if card else (facts, "")


async def _notes_from_off_the_list(personal) -> bool:
    """#475 H1: a note in the turn's memory block that came from a run off the list (memory_tools_v2). A
    lookup that fails counts as yes: the turn goes on, and only an "about you" entry it writes waits."""
    from server.services import memory_tools_v2
    try:
        return await memory_tools_v2.from_off_the_list(personal.receipt.used)
    except Exception:  # noqa: BLE001 — never a reason to fail a turn
        logger.warning("tracing the notes in view failed", exc_info=True)
        return True


async def _sub_session_tools() -> list[dict]:
    """SUB3: what a sub-session is shown, and all it may run: `sub_sessions.TOOLS`, with no find_tools or use_tool."""
    from server.services import sub_sessions
    return [tool for tool in await _every_tool() if tool["key"] in sub_sessions.TOOLS]


async def background_body(conversation_id: str, goal: str, emit: EventSink, confirmations, *,
                          sub_session: bool = False, goal_spec=None, steer_key: str | None = None) -> str:
    """One background job's execution: the answer machinery without the chat stream. SUB3: a sub-session's job is
    offered its own few tools. L7-3: a goal job's turn carries its goal (the rounds, `turn_answer.finish`) and is
    steerable under its own key, the job id; any other job's turn is as before."""
    if goal_spec is not None and not steer_key:
        raise ValueError("goal_job_needs_steer_key")    # never the conversation's box
    ctx = await memory.assemble_working_context(conversation_id, budget=await memory.turn_budget(conversation_id))
    from server.services import net_policy, personal_context
    traced, noted, others = False, "", False
    if personal_context.current() is not None:
        personal = await personal_context.assemble(goal)
        facts, noted, others = personal.text, personal.outside, personal.others
        net_policy.note_sites(conversation_id, personal.named)
        await personal_context.record(personal)
        traced = await _notes_from_off_the_list(personal)
    else:
        facts = await memory.facts_text(include_sensitive=True)
    facts, card = await _with_project_card(facts)
    kb_block = ""
    try:
        from server.services import knowledge as _knowledge
        _kb = await _knowledge.retrieve_scoped(goal, spawn_id=None, used_ref=conversation_id)
        kb_block = _knowledge.knowledge_block(_kb)
    except Exception as exc:  # noqa: BLE001 — retrieval is never fatal
        logger.warning("background kb retrieve failed (non-fatal): %s", exc)
    asked = next((m.get("content") for m in reversed(ctx["history"]) if m.get("role") == "user"
                  and m.get("content") != memory.UNSAID), None)
    history = _history_pictures(ctx["history"], 0, await pasted_images.conversation_folders(conversation_id))[0]
    system = _build_answer_system(route=BACKGROUND_SYSTEM)
    rules, rule_files = await folder_rules.for_turn(conversation_id)
    context = _turn_context(facts=facts, summary=ctx["summary"], kb_block=kb_block,
                            language=await _turn_language_line(typed_text(asked) if isinstance(asked, str) else goal),
                            mcp_line=await _mcp_status_line(),
                            environment=await env_snapshot.for_turn(conversation_id), rules=rules)
    run_trace.record_prompt(system_prompt=f"{system}\n\n{context}", injected_kb=kb_block or None)
    pieces: list[str] = []
    # K3: nobody is waiting on a background job, so its cache entries keep the default five minutes,
    # even when a chat turn started it. INB2 (#475 F2, H1, H2): its run's record counts the knowledge, the
    # project card and a note from off the list put in.
    # K10-1 (D3): a folder's rules are outside content, so a job that read them starts as having read some.
    # NET-a (Codex round 1 F5): so is a marked rolling summary, whose sites the job's turn records too.
    summary = untrusted.outside_summary(ctx["summary"])
    # #1378: so are the project's materials (a page, a PDF), as when `recall` returns them.
    # `noted` in the text is no copy of `net_policy.note_sites` above: that leaves out a site a call had typed before,
    # and one that a note which marks the turn names counts whoever typed it.
    with request_policy.prompt_cache(long=False), untrusted.off_list_in(
            bool(kb_block) or bool(card) or others, notes=traced), \
            untrusted.carried(rule_files > 0 or bool(summary or noted or kb_block),
                              text="\n".join(filter(None, (rules, summary, noted, kb_block)))):
        result = await tool_loop.run_native(
            system=system, user_content=_with_turn_context(context, goal), history=history, emit=emit,
            on_chunk=pieces.append, resolve_tools=_sub_session_tools if sub_session else _background_tools,
            resolve_callable=_sub_session_tools if sub_session else _background_callable, allow_escalation=False,
            confirm_command=confirmations.command, confirm_workspace_write=confirmations.workspace_write,
            confirm_schedule=confirmations.schedule, conversation_id=conversation_id,
            caller=ToolCaller(actor="host", spawn_id=None, conversation_id=conversation_id),
            **({"goal": goal_spec, "steer_key": steer_key, "steerable": True} if goal_spec is not None else {}),
        )
    final = result.get("final") if isinstance(result, dict) else None
    return final if isinstance(final, str) and final.strip() else "".join(pieces)


async def _handle_answer_body(
    conversation_id: str, user_message: str, emit: EventSink, *, extra_system: str = "",
    attached_context: str | None = None, images: list[dict] | None = None,
    confirm_command=None, confirm_workspace_write=None, confirm_schedule=None,
    source: str | None = None, steerable: bool = False,
) -> str | None:
    """One answer turn, in its phases (LOOP1 c3c): the turn's context, the dispatch through the tool loop, a choice
    card, or the reply stored with what follows it."""
    turn = await _answer_context(conversation_id, user_message, extra_system=extra_system,
                                 attached_context=attached_context, images=images)
    result = await _answer_dispatch(
        conversation_id, user_message, emit, turn, attached_context=attached_context, images=images,
        confirm_command=confirm_command, confirm_workspace_write=confirm_workspace_write,
        confirm_schedule=confirm_schedule, source=source, steerable=steerable)
    if result is _NO_REPLY:
        return None
    from server.services import host_run
    host_run.note_stop(result.get("stop_reason"))   # a turn stopped short ends as needs_review (host_run._turn_stop)
    compact = await _answer_clarify(conversation_id, emit, result)
    if compact is not None:
        return compact
    return await _answer_reply(conversation_id, emit, result)


@dataclass(frozen=True, slots=True)
class _AnswerContext:
    """What the turn's request carries, worked out before it goes out, and what of it is outside content."""
    ctx: dict
    system: str
    context: str
    llm_user: object
    kb_block: str
    card: str
    traced: bool
    rule_files: int
    rules: str = ""         # NET-a: the folder's rules as the turn reads them, whose sites a turn records as outside
    # D4: the pictures of earlier turns sent again (`_history_pictures`)
    resent: tuple = ()
    picture_model: str = ""     # D4: the model this turn's pictures go to, a refusal remembered by (`_picture_model`)
    earlier_text: str | None = None     # D4: a picture of an earlier turn went in (outside content), and its text
    receipt: dict | None = None     # T1b: turn_replay.turn_receipt
    noted: str = ""         # v0.1.69: the notes in view that mark the turn (`personal_context._others`)
    others: bool = False    # and whether one in view counts as a text of others


#: The dispatch sent an error frame instead of a reply: the turn ends with nothing stored.
_NO_REPLY = object()


async def _answer_context(conversation_id: str, user_message: str, *, extra_system: str,
                          attached_context: str | None, images: list[dict] | None) -> _AnswerContext:
    """The turn's history, memory, project card, knowledge, folder rules and system text, and its request."""
    # K2: history by the turn model's context window (context_window), not a fixed 3000.
    ctx = await memory.assemble_working_context(
        conversation_id, budget=await memory.turn_budget(conversation_id, has_images=bool(images)))
    from server.services import net_policy, personal_context
    traced = False
    personal = None
    if personal_context.current() is not None:
        personal = await personal_context.assemble(user_message)
        facts = personal.text
        net_policy.note_sites(conversation_id, personal.named)
        await personal_context.record(personal)
        traced = await _notes_from_off_the_list(personal)
    else:
        facts = await memory.facts_text(include_sensitive=True)
    facts, card = await _with_project_card(facts)
    # K3: the knowledge found for this request, like everything else per turn, goes in the turn's
    # reference block, never the system prompt.
    kb_block = ""
    chunks = None
    try:
        from server.services import knowledge as _knowledge
        _knowledge.RETURNED.set(None)
        _kb = await _knowledge.retrieve_scoped(user_message, spawn_id=None, used_ref=conversation_id)
        chunks = _knowledge.RETURNED.get()
        kb_block = _knowledge.knowledge_block(_kb)
    except Exception as exc:  # noqa: BLE001 — retrieval is never fatal
        logger.warning("arslan kb retrieve failed (non-fatal): %s", exc)
    system = _build_answer_system()
    rules, rule_files = await folder_rules.for_turn(conversation_id)
    context = _turn_context(addendum=extra_system.strip(), facts=facts, summary=ctx["summary"], kb_block=kb_block,
                            language=await _turn_language_line(user_message, conversation_id), mcp_line=await _mcp_status_line(),
                            environment=await env_snapshot.for_turn(conversation_id), rules=rules)
    run_trace.record_prompt(system_prompt=f"{system}\n\n{context}", injected_kb=kb_block or None)

    # A plain string when there are no images; a neutral block list otherwise (providers translate it).
    llm_user = _with_turn_context(context, build_user_blocks(user_message, attached_context, images))
    # D4: the newest pictures pasted before, this turn's own counted first, go again (the history's last message is
    # this turn's, sent as `llm_user`).
    stored, current = ctx["history"][:-1], ctx["history"][-1:]
    budget = pasted_images.KEPT - len(images or ())
    # Asked only when a picture may go (a turn with none, after none, builds no extra adapter).
    pictured = budget > 0 and any(PICTURE_LINE in str(m.get("content") or "") for m in stored)
    picture_model = await _picture_model(conversation_id) if images or pictured else ""
    folders = await pasted_images.conversation_folders(conversation_id) if images or pictured else []
    history, resent, earlier = _history_pictures(stored, budget, folders,
                                                 as_text=pasted_images.refused(conversation_id, picture_model))
    ctx = {**ctx, "history": [*history, *current]}
    # T1b: what this context carried from the stores, for the native replay of this turn and the earlier ones
    from server.orchestrator import turn_replay
    # Knowledge in the block that can't be named by chunk (a retrieval that didn't say): no receipt, so no replay.
    receipt = None if kb_block and chunks is None else await turn_replay.turn_receipt(
        personal=personal, card=card, rules=rules, chunks=chunks if kb_block else (),
        summary_ref=ctx.get("summary_ref"))
    return _AnswerContext(ctx=ctx, system=system, context=context, llm_user=llm_user, kb_block=kb_block, card=card,
                          traced=traced, noted=personal.outside if personal else "",
                          others=bool(personal and personal.others), rule_files=rule_files, rules=rules, resent=tuple(resent),
                          picture_model=picture_model, earlier_text=earlier, receipt=receipt)


async def _answer_dispatch(conversation_id: str, user_message: str, emit: EventSink, turn: _AnswerContext, *,
                           attached_context: str | None, images: list[dict] | None, confirm_command,
                           confirm_workspace_write, confirm_schedule, source: str | None, steerable: bool):
    """The turn through the tool loop, on the tools its kind allows. A picture the model refused is read here and the
    turn sent again without it. Returns the loop's result, or `_NO_REPLY` once an error frame went out."""
    ctx, system, context, llm_user = turn.ctx, turn.system, turn.context, turn.llm_user
    kb_block, card, traced, rule_files = turn.kb_block, turn.card, turn.traced, turn.rule_files
    emit({"type": "stream_start", "source": "arslan"})

    async def _dispatch(user_content, ocr_text=None, history=None):
        # Arslan's answer path uses the native tool-calling loop (structured tool_calls,
        # no text-protocol narration-as-answer bug). Experts use the same native loop.
        # K3: a person is chatting, so Claude keeps the system and history cache entries an hour.
        # S64-0b: what the user attached (a file's text, a picture, what OCR reads off it) is outside content.
        # K10-1 (D3): so is a folder's rules file.
        # INB2 (#475 F2, H1, H2): so is the project knowledge found for it, for the "about you" allowlist, and
        # so are the project card and a note in view that came from a run off the list.
        # NET-a (Codex round 1 F5): a marked rolling summary is outside content too; the turn records the sites it
        # names, and those of the text OCR read off a refused picture (`ocr_text`, the retry below).
        # SIDE-1 (card, rule 3): every turn of a side chat that started marked starts marked.
        # v0.1.69: so is one with a note in view that Arslan wrote in a marked turn with others' text in view.
        # D4: so is a turn carrying a picture of an earlier turn, sent again or as the text read off it.
        # #1378: so are the project's materials (a page, a PDF), as when `recall` returns them.
        # Of these, a summary and a side chat's start are words written after reading, not such content itself; so is a note,
        # but the next turn may not have it in view, and this one's reply can say what it says.
        summary = untrusted.outside_summary(ctx["summary"])
        given = bool(attached_context or images or kb_block or turn.noted) or rule_files > 0 or turn.earlier_text is not None
        # `turn.noted` in the text: as in `background_body`, for a site a call had typed before.
        with request_policy.prompt_cache(long=True), untrusted.carried(
                given or bool(summary) or (side and outside_at_start is not False),
                text="\n".join(filter(None, (attached_context, turn.rules, summary, kb_block, turn.noted, ocr_text,
                                             turn.earlier_text))),
                by=untrusted.TOOK_IN if given else untrusted.FOLLOWED), \
                untrusted.off_list_in(bool(kb_block) or bool(card) or turn.others, notes=traced):
            return await _run_answer(user_content, history)

    try:
        # Q1b (#486 review, G1): one the phone made with no kind stored is read as quick (phone_ids.kind_of).
        # SIDE-1: a side chat, by its row or a `side-` id with none, gets its five read-only tools whatever it is sent.
        stored, outside_at_start = await _stored_kind(conversation_id)
        kind = phone_ids.kind_of(conversation_id, stored)
        quick, side, narrow = kind == "quick", kind == "side", kind == "quick"
    except Exception:  # noqa: BLE001 — an unreadable kind gets the quick tools, never every tool (Q1 card, rule 4)
        quick, side, narrow, outside_at_start = False, False, True, None
    # I1 (v0.1.66): facts the model is owed about this turn. Hands' permissions only on a turn that offers its
    # tools, and never forcing the status block onto a plain chat turn (`quiet_notes`).
    from server.services import execution_context
    failed = await turn_context_facts.failed_turn(conversation_id, execution_context.current_run_id())
    hands = await turn_context_facts.mac_permissions() if not (side or narrow) else None

    async def _run_answer(user_content, history=None):
        return await tool_loop.run_native(
            system=system,
            user_content=user_content,
            history=ctx["history"][:-1] if history is None else history,
            turn_receipt=turn.receipt,
            emit=emit,
            on_chunk=lambda c: emit({"type": "stream_chunk", "content": c}),
            resolve_tools=_side_tools if side else _quick_tools if narrow else _arslan_tools,
            resolve_callable=_side_tools if side else _quick_tools if narrow else _callable_tools,
            allow_escalation=False,
            confirm_command=confirm_command, confirm_workspace_write=confirm_workspace_write,
                             confirm_schedule=confirm_schedule,
            conversation_id=conversation_id,
            caller=ToolCaller(actor="host", spawn_id=None, conversation_id=conversation_id),
            # Whether THIS turn carries an image is known only here — build_user_blocks
            # has already folded the images into the content by the time run_native sees
            # it. The vision slot applies on image turns and nowhere else, so the fact
            # has to be passed rather than inferred.
            # D4: pictures of earlier turns sent again count (`resent`), unless this request goes without them.
            has_images=bool(images) or (bool(turn.resent) and history is None),
            # A narrowed turn that isn't quick (its kind was unreadable) gets no phone note: attach_file isn't a quick tool.
            turn_notes=[*([SIDE_NOTE] if side else [quick_note(reply_language(user_message, await _ui_locale()))]
                          if quick else
                          [PHONE_NOTE, turn_context_facts.PHONE_STEPS]
                          if source == "phone" and not narrow else []),
                        *([SCHEDULED_NOTE] if command_gate.fire_runs_commands(conversation_id) else
                          [UNATTENDED_NOTE] if command_gate._nobody_to_ask(confirm_command) else []),
                        *filter(None, [failed])] or None,
            quiet_notes=[hands] if hands else None,
            # K9b: only a turn that holds the turn lock with the box open (handle_user_message, a resumed
            # task) reads what the user sends meanwhile; never a scheduled run, a job, a worker or a
            # delegated loop on the same conversation (review of #393).
            steerable=steerable,
        )

    pictures = bool(images) or bool(turn.resent)
    refusals = pasted_images.refusals
    try:
        result = await _dispatch(llm_user)
        if result.get("stop_reason") == tool_loop.PICTURE_REFUSED:
            pasted_images.note_refused(conversation_id, turn.picture_model, True)     # as below, with no restart
        elif images and pasted_images.refusals == refusals:
            # this turn's own pictures went through with no refusal on the way (model_step notes one): this model
            # takes pictures, so the earlier ones go to it again
            pasted_images.note_refused(conversation_id, turn.picture_model, False)
    except TaskError:
        raise
    except Exception as exc:  # noqa: BLE001
        # THE MODEL WOULD NOT LOOK AT THE PICTURE. Two things used to go wrong
        # here and both were invisible from this file: the raw provider JSON
        # reached the user because explain() was never called on this path (it
        # was wired only into spawn dispatch), and the OCR fallback shipped in
        # v0.1.11 had no caller in this package at all — a chat image was the
        # one route it could not serve.
        recovered = None
        refused = pictures and ocr_fallback.model_refused_the_image(str(exc))
        if refused:
            # D4: no picture of an earlier turn is sent to this model again, the text read off it instead
            # (`pasted_images.refused`, by conversation and model), so a model that can't see doesn't fail every later
            # turn's first request; another model in this conversation still gets the pictures.
            pasted_images.note_refused(conversation_id, turn.picture_model, True)
        if refused and images:
            recovered = await _read_images_locally(images)
        if refused and turn.resent:
            # Pictures of earlier turns were sent again: this turn goes again with their text.
            history, earlier = await _history_read_locally(turn.ctx["history"][:-1], list(turn.resent))
        else:
            history, earlier = None, ""
        if recovered or (refused and turn.resent and not images):
            # No step had started, or `run_native` would have ended the turn itself (`tool_loop._picture_refused`).
            # Retry WITHOUT the picture. Sending it again to a model that just
            # rejected it fails identically; what changed is that the words are
            # now in the text, so the turn can finish.
            result = None
            user_content = llm_user if not images else _with_turn_context(context, build_user_blocks(
                f"{user_message}\n\n{recovered}", attached_context, None))
            try:
                result = await _dispatch(user_content, ocr_text="\n\n".join(filter(None, (recovered, earlier))) or None,
                                         history=history)
            except TaskError:
                raise
            except Exception as retry_exc:  # noqa: BLE001 — report the retry honestly
                emit(await llm_errors.error_frame(retry_exc) | {"answers": steering.answers()})
                return _NO_REPLY
        else:
            # Order is the point: vision_errors is the NARROWEST reading (it only
            # fires on image-specific refusals), llm_errors covers the
            # billing/auth/rate family, and the raw text is what survives when
            # neither recognises the fault — never an invented diagnosis.
            emit(await llm_errors.error_frame(exc, had_images=pictures) | {"answers": steering.answers()})
            return _NO_REPLY
    return result


async def _store_end(conversation_id: str, result: dict, text: str, *, shown: str | None = None,
                     asks: bool = False) -> int:
    """The message a chat turn ends with: stored here only, from what the loop returned, so no ending forgets that the
    turn read outside content; one that only followed such a turn doesn't say so (`untrusted.FOLLOWED`). K2: the block
    with it and the turn's tools rides after the text in `content` (the model's history); display_content keeps what the
    user saw (`shown`, or `text`). None for an empty reply: readers fall back to `content` when display_content is empty,
    and would show it. A turn that ends on a question (`asks`) keeps that line alone, and its run only
    if it said something first (`shown`)."""
    from server.services import execution_context
    marked, columns = result.get("external_seen") is True, {}
    if shown or not asks:       # from the first: a stop right after this commit leaves the row tied, so its text isn't shown twice
        columns["run_id"] = execution_context.current_run_id()
    read = marked and result.get("read_outside") is not False
    if asks:
        block = turn_tools.MARK_ALONE if read else ""
    else:
        block = turn_tools.block(result.get("tool_trace"), outside=read) if text else ""
        if block:   # T1: what the calls returned, which the next turns' history replays while it fits (turn_tools.results)
            columns["tool_results"] = turn_tools.results(result.get("tool_trace"), outside=marked, read=read)
        if text and result.get("native_turn"):      # T1b: the same turn as the model saw it (turn_replay)
            columns["native_turn"] = result["native_turn"]
    if block:
        text, shown = f"{text}\n\n{block}", shown or text
    return await memory.add_message(conversation_id, "arslan", text, **({"display_content": shown} if shown else {}),
                                    **columns)


async def _answer_clarify(conversation_id: str, emit: EventSink, result: dict) -> str | None:
    """The choice card the turn ended with, stored and shown; None when it ended without one."""
    # PA-3: the model asked for a structured user choice — ask_user_choice is a
    # TERMINAL tool, so the loop ended the turn with validated/clamped {question,
    # options}. Persist a compact text twin (question + bulleted labels) so
    # history/recap keep the context, close the stream WITHOUT a ghost bubble
    # (message_id=None — the card is the visible element), and emit the card frame.
    # No promise guard (nothing was promised) and no further LLM call.
    clarify = result.get("clarify")
    if clarify:
        compact = clarify["question"] + "\n" + "\n".join(
            f"- {o['label']}" for o in clarify["options"])
        shown = result.get("final")     # K8a: text that went out before the choice card: kept, in its bubble
        msg_id = await _store_end(conversation_id, result, f"{shown}\n\n{compact}" if shown else compact, shown=shown,
                                  asks=True)
        emit({"type": "stream_end", "message_id": msg_id if shown else None,
              "usage": _usage_frame(usage_sink.detail())})
        emit(protocol.clarify_options(clarify["question"], clarify["options"]))
        return compact
    return None


async def _phone_links(reply: str) -> dict[int, str]:
    """The links to the turn's pages, for the phone alone: the Bridge puts them under the reply it streamed. None beside
    a list in the reply's own text, as in the phone's history. They are never worth the reply: without them it goes on."""
    from arslan.companion.source_links import has_footer
    from server.services import execution_context, opened_pages
    try:
        if not reply or has_footer(reply) or not (pages := opened_pages.live()):
            return {}
        async with db_session.AsyncSessionLocal() as db:
            return await opened_pages.links(db, {execution_context.current_run_id(): pages})
    except Exception as exc:  # noqa: BLE001
        logger.warning("the links under a reply could not be written (the reply goes without): %s", type(exc).__name__)
        return {}


async def _answer_reply(conversation_id: str, emit: EventSink, result: dict) -> str:
    """The reply, with the promise check's correction when it applies, stored with the turn's tool summary, and the
    stream closed with the turn's usage and the links the phone shows under the reply."""
    full = result.get("final") or ""
    # HX-1 A2 空头支票拦截: PROMISE_RE on a turn that called no tool (a turn that really searched may
    # honestly narrate in-progress work, HX acceptance #1). 0.1.63 K5: the spawn tier is gone (nothing set
    # its spawn name; C7 deletes spawns).
    # A matched promise gets a bounded honest correction appended to the SAME message
    # (streamed live + persisted, so history stays honest) plus the audit event.
    # Fail-open: guard errors never break the answer turn.
    try:
        # 0.1.42: while a background job of this conversation is really running,
        # "it's being worked on in the background" is true, and the generic
        # correction ("nothing is running in the background") would be the lie.
        from server.services import background_jobs
        job_running = any(job.phase != "finished" for job in background_jobs.jobs_for(conversation_id))
        # W2: not on the short prompt, as the other guards on wording (turn_answer.finish)
        check_generic = not result.get("tool_trace") and not job_running and not result.get("short_prompt")
        if full and check_generic:
            outcome = await promise_guard.correct(full, conversation_id=conversation_id)
            if outcome is not None:
                correction = outcome["correction"]
                emit({"type": "stream_chunk", "content": "\n\n" + correction})
                full = f"{full}\n\n{correction}"
                from server.services import recap_service
                await recap_service.log_event(
                    conversation_id, "promise_intercept",
                    {"tier": "answer", "pattern": outcome["pattern"],
                     "corrected": outcome["corrected"]},
                    f"空头支票拦截:命中「{outcome['pattern']}」→ "
                    f"{'重合成更正' if outcome['corrected'] else '模板更正'}")
    except Exception as exc:  # noqa: BLE001 — interception is never fatal
        logger.warning("promise interception failed (fail-open, answer kept): %s", exc)
    links = await _phone_links(full)
    # T1b: the turn's native messages replay only the reply the model wrote; a reply the host added to here (the
    # promise correction) goes as text, so the next turns see what the user saw.
    if full != (result.get("final") or ""):
        result["native_turn"] = None
    msg_id = await _store_end(conversation_id, result, full)
    # S3-M3 Task 5 seam choice: the answer turn's usage rides the stream_end the body
    # ALREADY emits (one frame shape for dispatch + answer, no extra answer_usage frame).
    # _handle_answer_body runs inside the host Run's usage_sink.collecting()
    # wrapper, so the collecting contextvars are still open here and detail()/total()
    # read exactly what the Run will persist on exit (no duplicate ledger entry).
    emit({"type": "stream_end", "message_id": msg_id, "usage": _usage_frame(usage_sink.detail()),
          **{"links_text": text for text in links.values() if text}})
    return full










































async def _skill_index(limit: int = 80) -> str:
    """One line per registered skill: key — name: what it is for.

    0.1.55: only skills with a body are counted, and in SQL BEFORE the limit. The
    limit used to apply first, so bodyless rows (registered but never usable) took
    the slots: on a fresh install 44 skills had a body and the model saw 31."""
    from sqlalchemy import func

    from server.db.models import SkillPack
    try:
        async with db_session.AsyncSessionLocal() as db:
            rows = (await db.execute(select(SkillPack).where(
                SkillPack.status == "registered", SkillPack.body.is_not(None), SkillPack.enabled.is_not(False),
                func.trim(SkillPack.body) != "").order_by(SkillPack.key).limit(limit))).scalars().all()
    except Exception:  # noqa: BLE001 — a missing index must never break a turn
        return ""
    # Every skill is listed with its name and description (the user's D2(1), 2026-10-30, as Claude Code and
    # Codex do). Only one skill_trust does not read as its own would be listed by its key alone ([a-z0-9-], at
    # most 60, #472 R2); skill_trust is the one place that decides, and states the limit.
    from server.registry import skill_trust
    return "\n".join(f"- {r.key}" if not skill_trust.reads_as_own(r)
                     else f"- {r.key} — {r.name}: {' '.join((r.description or '').split())[:100]}" for r in rows)


# K7 (v0.1.63): the tools every request carries. Everything else `_callable_tools` reaches is found
# with find_tools and called with use_tool, and from the next turn of that conversation it is appended
# to this table (server/orchestrator/on_demand.py). Chosen by 30 days of one user's calls (⓪Plan, Q2):
# run_command 320, web 156, desktop_* 90, memory 47, jobs 29, list_my_capabilities 25, MCP 18,
# ask_user_choice ~12, read_skill 9, browser_open/look 8; update_plan stays for K5's working method.
# To keep a request under 12k characters (the master plan's K7 row; ⓪Plan chose A): the browser is found on demand
# too (a job's status and stop were, until beta.4; see below). find_tools names them. attach_file is resident again (v0.1.64
# fix): on demand it took find_tools then use_tool, and a model stopped after the first hop with the file unsent.
# With Hands on, the whole desktop family is resident: a Hands task is one long turn (Q1).
# C3b's demotions (browser back/click/type/select/press, propose_capability) are here.
# L6 (#1266): `process` goes with run_command, resident for the same reason as attach_file: a background command's
# output and stop must not take two hops.
# beta.4 (toolcall): the agent's own state (my_status, whats_new) and a background job's status and stop are resident
# too, as Claude Code keeps its core tools loaded and searches only for MCP and deferred ones. find_tools found a tool in
# 15 of its 45 real calls; run 914 spent a find_tools hop to reach a tool it knew by name. find_tools stays for MCP and
# rare tools (schedules, charts, the browser, Mac automation, SSH, sub-sessions).
# move_to_trash (spec 8.9): resident, or a delete would go by `rm`, which is always at hand.
RESIDENT = frozenset({
    "web_search", "web_extract", "read_file", "list_dir", "search_files", "write_file", "edit_file",
    "run_command", "update_plan", "ask_user_choice", "start_background_work", "background_status",
    "stop_background_work", "recall", "remember", "read_skill", "list_my_capabilities", "my_status", "whats_new",
    "attach_file", "process", "move_to_trash"})


def _resident(key: str) -> bool:
    return key in RESIDENT or key.startswith("desktop_")


async def _arslan_tools() -> list[dict]:
    """The tools a request is shown: the resident ones, find_tools and use_tool, then the tools this
    conversation used on demand, in first-use order (marked `appended`: they follow the sorted table)."""
    from server.orchestrator import on_demand
    from server.services import personal_context
    every = await _every_tool()
    shown = [tool for tool in every if _resident(tool["key"])] + [on_demand.FIND_TOOLS, on_demand.USE_TOOL]
    keys = {tool["key"] for tool in shown}
    by_key = {tool["key"]: tool for tool in every}
    context = personal_context.current()
    return shown + [{**by_key[key], "appended": True}
                    for key in on_demand.used(context.conversation_id if context else None)
                    if key in by_key and key not in keys]


async def _callable_tools() -> list[dict]:
    """Every tool this turn may run, shown or not, under the same gates (job, Hands, SSH, MCP)."""
    return await _every_tool()


async def _every_tool() -> list[dict]:
    """Arslan's host-level safe toolset: web + chart + second-brain recall/remember
    (no spawn wiring)."""
    from server.registry import tool, tool_defs
    tools = tool.listed(tool_defs.TOOLS, await tool.read_offer(_skill_index))
    return tools + await _host_mcp_tools()


async def _host_mcp_tools() -> list[dict]:
    """Host MCP tools: SERVER-level consent (user ruling 2026-08-18), and only of servers that are
    ready in THIS process (0.1.61 §B1) — the state is read, never awaited. Ready here means the
    row says `ready` AND the session manager holds a live session for it (`ready_now`), so the
    last run's `ready`, or one whose session died while its restart waits, offers nothing.
    connect is the human act — every discovered tool of a host_allowed server
    rides along; per-tool wire/host_enabled stay the SPAWN dimension's
    vocabulary and no longer gate the host."""
    from server.db.models import MCPServer, Tool
    from server.mcp.supervisor import ready_now
    async with db_session.AsyncSessionLocal() as db:
        allowed = (await db.execute(
            select(MCPServer.id, MCPServer.state).where(MCPServer.host_allowed.is_(True))
        )).all()
        keys = [f"mcp_{sid}" for sid, state in allowed if ready_now(sid, state)]
        if not keys:
            return []
        rows = (await db.execute(
            select(Tool).where(Tool.toolset_key.in_(keys))
            # G1 §3. ORDER BY is load-bearing, not tidiness: these rows become
            # the `tools` array, Anthropic renders tools BEFORE the system prefix
            # that carries the cache breakpoint, so any reordering invalidates
            # the entire cached prefix. An unordered SELECT is not random, it is
            # unspecified — which is worse, because it will look stable in
            # testing and drift on a real database.
            .order_by(Tool.key)
        )).scalars().all()
    # Carry input_schema through so `_native_tool_schemas` (in run_native) hands the model the
    # real JSON Schema captured at MCP discovery — instead of a permissive {} it must guess against.
    return [{"key": t.key, "description": t.description, "input_schema": t.input_schema or {}}
            for t in rows]
