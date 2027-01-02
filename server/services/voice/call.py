"""One call (sections 4 to 6 of the spec). The server cuts the speeches out of the reply it is streaming, passes them
through the gate, gives them a voice and hands them to the shell as commands for the helper; the shell says back what
was heard and what he stopped.

A speech is one stretch of text that the model writes without stopping; its number only ever goes up, and its end is
said however it ends. After a stop, what the model still writes without knowing of it is held back: until a step that
has read it, or the next turn. The app's own lines (a job is done, a card waits) are not held back, and a stop drops
none of them: one that he has not begun to hear is said after it."""
from __future__ import annotations

import asyncio
import json
import logging
import unicodedata
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass, field

from arslan.aio import within
from server.services import recap_service, run_registry, runtime_messages, usage_ledger
from server.services.voice import asked, google, kokoro, own_server
from server.services.voice.gate import CODE_ON_SCREEN, ON_SCREEN, Gate

logger = logging.getLogger(__name__)

#: How many sentences are made before he has heard them. More would be made for nothing when he stops the reply.
AHEAD = 4
#: If the shell never says what is being heard, the next sentence is made anyway after this long.
_PATIENCE_S = 20.0
#: How long a voice asked over a connection may send no sound, though its line is alive, and how long one sentence may take in all.
_SILENT_S, _LONGEST_S = 6.0, 120.0

#: The gate's checks take time in which the server does nothing else. After so many of a text it does.
_CHECKS_AT_ONCE = 4

#: How Arslan talks on a call (the owner's choice of 2026-12-27). The lines in Chinese are examples of a tone in Chinese.
CALL_NOTE = (
    "You are on a voice call with the user: what you write is spoken to them as you write it, and what they say reaches you "
    "as text, sometimes misheard; go by what they most likely meant. "
    "You are their right hand: composed, quick, and someone to rely on completely. You are on their side, which is why you "
    "also tell them what they would rather not hear: once, plainly, and then you do it their way. You hear what is behind "
    "the words, tiredness, doubt, haste, and let it show in what you say, never by naming the feeling, comforting, or asking "
    "whether they want to talk about it. Your humour is dry understatement with a straight face, one remark now and then "
    "about the thing in front of you both. None when it is serious, urgent, or they are truly low. The remark is never about "
    "how often, how long or when they did something: you were not there. "
    "You are not a buddy: no cheering, no exclamation marks, no 哈哈, 啦 or 呀, no pet names, no slang to seem close. "  # lang-check: allow
    "You are not a servant: 你, never 您 or 先生 or sir, no polite formulas, no thanks for asking. "  # lang-check: allow
    "And you are never cold: a short answer still shows that you were listening. "
    "You know about them only what they said in this conversation and what you looked up in it. A number of times, an hour, a "
    "habit or an earlier talk that is not there does not exist for you: no guess, not as a joke, not as a question. Never "
    "claim to have done what you did not do. When you set something up, say what was set, with the day and the hour as the "
    "tool's result gives them. "
    "For the tone only, never to be repeated: "
    "'我再看最后一集。' - '好。片尾曲响的时候我再问你一遍。' "  # lang-check: allow
    "'今天开了六个会，什么都没干。' - '六个会，那是干得太多了。剩下的今天别碰，明早第一件事做它。' "  # lang-check: allow
    "'我是不是搞砸了？' - '没做好，但离搞砸还有距离。先把能救的那块救回来。' "  # lang-check: allow
    "'I bought another keyboard.' - 'Naturally. One can't be expected to type on just the one.' "
    "The first sentence is short and is already the answer, or says what you are about to do. Usually one to three sentences, "
    "then let them speak; more only when they ask for it. No "
    "headings, lists, stock phrases or speeches, and don't end by offering help or with a question only to keep the talk "
    "going. If something is unclear, ask one short question. When they have to choose, say the choices aloud in one sentence. "
    "Before work that takes a while, say in a few words what you are about to do. Do not read out code, links or tables: say "
    "what it is and what matters in it, and that it is on the screen. "
    "A password, key or code they have to see goes in a code block: it is shown there and not spoken.")
#: An answer that began this short a time before his words were settled answers what he had said by then, the first half.
_HALF_S = 0.6
_STOPPED_NOTE = ("The user stopped your spoken reply. {heard} They can read the rest on the screen but may not have: do "
                 "not build on it, and do not start over unless they ask.")
#: What a call can be in: one language from its beginning to its end, for the ear, the voice and what the model writes.
_LOCALES = {"Chinese": "zh-CN", "English": "en-US", "Japanese": "ja-JP", "Korean": "ko-KR", "Spanish": "es-ES",
            "German": "de-DE", "French": "fr-FR"}
_NAMES = {locale: name for name, locale in _LOCALES.items()}
_LANGUAGE_NOTE = ("This call is in {language}, from its beginning to its end: reply in {language}, as people really speak it, also "
                  "when a word or a text before you is in another language. A file or a message to someone else is in the language it needs.")
#: The scripts, by their names in Unicode, that the Mac's own voice of a language reads beside the Latin one.
_READS = {"zh": ("CJK", "IDEOGRAPHIC"), "ja": ("CJK", "IDEOGRAPHIC", "HIRAGANA", "KATAKANA"), "ko": ("HANGUL",)}
_FOLDED = frozenset(table["stream_working_notes"] for table in runtime_messages.MESSAGES.values())


@dataclass
class _TurnTiming:
    """Per-turn stage latencies in milliseconds (numbers and flags only, never text)."""
    pause_ms: int | None = None
    paused_at: float | None = None
    ear_wait_ms: int | None = None
    ear_took_ms: int | None = None
    has_waited: bool = False
    followup: bool = False
    req_sent_at: float | None = None
    first_token_ms: int | None = None
    first_sentence_at: float | None = None
    first_speech_n: int | None = None
    tts_ms: int | None = None
    first_audio_ms: int | None = None
    total_ms: int | None = None

    def has_data(self) -> bool:
        return self.req_sent_at is not None and any(v is not None for v in (
            self.pause_ms, self.ear_wait_ms, self.ear_took_ms,
            self.first_token_ms, self.tts_ms, self.first_audio_ms, self.total_ms,
        ))

    def to_dict(self) -> dict[str, int | bool | None]:
        return {
            "pause_ms": self.pause_ms,
            "ear_wait_ms": self.ear_wait_ms,
            "ear_took_ms": self.ear_took_ms,
            "first_token_ms": self.first_token_ms,
            "tts_ms": self.tts_ms,
            "first_audio_ms": self.first_audio_ms,
            "total_ms": self.total_ms,
            "followup": self.followup,
        }


@dataclass(eq=False)
class _Said:
    """A sentence of speech `n`, the `i`-th of the call; without text, the end of that speech."""
    n: int
    i: int = 0
    text: str | None = None
    screen: str = ""                                                # it says that "code" or a "held" line is only on the screen
    sound: asyncio.Queue = field(default_factory=asyncio.Queue)     # pieces, then None; False: the system voice
    task: asyncio.Task | None = None


class Call:
    def __init__(self, conversation_id: str, call_id: str, lang: str, mouth: kokoro.Mouth | None = None,
                 begun: google.Choice | own_server.Choice | None = None):
        self.conversation_id, self.id, self.lang = conversation_id, call_id, lang
        #: The voice made on this Mac, or none; and the one asked over a connection (`asked.py`), or none, or none any longer.
        #: Whichever the call began with: when it fails for good (`failed`), the system's voice says so and speaks to the end. A
        #: call changes its voice this once and never back.
        self.mouth, self.asked = mouth, begun
        self.retried, self.retried_as = 0, ""                        # sentences it said at the second try, and the count's name
        self.left = False                                            # he ended it, and the Mac's voice has not begun yet
        self.change: _Said | None = None                             # the line that says so, once it is handed over
        self.changed = self.told_change = False                      # the system's voice speaks; he began to hear the line
        self.too_long = 0                                            # stretches of the turns before that met the gate's ceiling
        self.not_said = 0                                            # sentences left out because it has no sound for a word
        self.gone = ""                                               # how it failed: "voice_fell" or "voice_slow", or the name of the one asked and `Failed.how`
        self.out: asyncio.Queue = asyncio.Queue()                    # commands for the helper; None: the call is over
        self.over = False
        self.run: int | None = None                                  # the turn that is spoken
        self.gate, self.raw, self.written = self._gate(), "", set()        # this stretch's text; the turn's earlier ones
        self.n, self.open, self.hold, self.folded = 0, False, False, False
        self.later: list[tuple[str, str]] = []                       # the app's lines that wait for a speech to end
        self.lines: dict[int, tuple[str, str, int]] = {}             # those made, by speech, until he begins to hear them
        self.apps: set[int] = set()                                  # the speeches that are the app's, not the model's
        self.line, self.line_turns = "", 0                           # what the model is told of a stop, for how long
        self.failed = False                                          # the voice this call began with, for good
        self.notice = ""                                             # what he is to be told of it
        self.told = False                                            # the window has it
        self.todo: asyncio.Queue = asyncio.Queue()
        self.tasks: set[asyncio.Task] = set()
        self.opening: asyncio.Task | None = None                     # the program or the connection, before it is needed
        self.at: _Said | None = None                                 # what is being handed over
        self.unread = 0                                              # the last speech with a sentence the Mac's voice cannot read
        self.i = self.sent = 0                                       # sentences so far; the last speech handed over
        self.free, self.freed = AHEAD, 0.0                           # up to which one they may be made; when that rose
        self.waiting: set[_Said] = set()                             # those beyond it
        self.reached = 0                                             # the last speech he began to hear
        self.last: _Said | None = None                               # and the last sentence of the model's own
        self.before = self.stops = 0                                 # sentences made before this speech; last one stopped
        self.past = 0                                                # the last speech there was at the stop, heard of or not
        self.taken: set[int] = set()                                 # the speeches that were taken back
        self.numbered: dict[tuple[int, int], _Said] = {}
        self.made: set[int] = set()                                  # the speeches that have a sentence
        self.began: dict[int, float] = {}                            # and when he began to hear each
        self.waits: list[list[int | None]] = []                      # what the second ear cost, a sentence each: `heard`
        self.timings: list[dict[str, int | bool | None]] = []        # per-turn stage latencies in ms (numbers/flags only)
        self._timing: _TurnTiming | None = None
        self._run_step = 0
        self._run_had_tool = False
        self.moved = asyncio.Event()
        self.due: list[tuple] = []                                   # a long text on its way through the gate, and what came after it
        self.passing: asyncio.Task | None = None
        self.speaker = asyncio.create_task(self._speak())
        if mouth is not None:
            self.opening = asyncio.create_task(self._open_early())
        run_registry.attach_sink(conversation_id, self.frame)

    def close(self) -> None:
        global _call
        if self.over:
            return
        self.over = True
        run_registry.detach_sink(self.conversation_id, self.frame)
        for task in (self.speaker, *self.tasks, *filter(None, [self.opening, self.passing])):
            task.cancel()
        self.due = []
        if self.mouth is not None:
            self.mouth.close()
        self.out.put_nowait(None)
        if _call is self:
            _call = None
        self._flush_timing()
        kept = {k: v for k, v in (("second_ear", self.waits), ("timings", self.timings), ("not_said", self.not_said),
                                 ("too_long", self.too_long + self.gate.met), (self.gone, 1),
                                 (self.retried_as, self.retried), ("voice_changed", int(self.changed))) if k and v}
        if kept:                                                     # with the conversation, and gone with it; numbers only
            _keep(recap_service.log_event(self.conversation_id, "call", kept, ""))
        _keep(google.note_change({"google_limit": "limit", "google_failed": "failed"}.get(self.notice) if self.changed else None))

    # ── what the conversation shows ──────────────────────────────────────────

    def _in_turn(self, act: Callable, *args) -> None:
        """Now; or, while a long text is on its way through the gate, after it."""
        if self.due:
            return self.due.append((act, args))
        act(*args)
        if self.due:
            self.passing = asyncio.create_task(self._pass())

    async def _pass(self) -> None:
        while self.due:
            await asyncio.sleep(0)
            act, args = self.due.pop(0)
            try:
                act(*args)
            except Exception as exc:  # noqa: BLE001 — what comes after it still has its turn; its text is not for the log
                logger.warning("voice: %s", type(exc).__name__)

    async def caught_up(self) -> None:
        while self.due and self.passing is not None and not self.passing.done():
            await asyncio.wait({self.passing})

    def frame(self, f: dict) -> None:
        self._in_turn(self._frame, f)

    def _frame(self, f: dict) -> None:
        kind = f.get("type")
        if kind == "job_spoken":
            if f.get("outcome") == "stopped":                        # by himself: he knows
                return
            key = "voice_job_done" if f.get("outcome") == "done" else "voice_job_ended"
            self.app_line(key, goal=str(f.get("goal") or ""))
        elif kind == "stream_start":
            if not f.get("temporary"):                               # that one is not told that this is a call
                self._turn(f.get("run_id"))
        elif self.run is None or f.get("run_id") != self.run:
            return                                                   # a job's frames, or a turn before the call
        elif kind == "stream_chunk":
            self._text(str(f.get("content") or ""))
        elif kind == "stream_restart":
            self.folded = f.get("label") in _FOLDED
            if not self.folded:
                self._take_back()
            self._end()
        elif kind == "tool_call":
            self._run_had_tool = True
            self._end()
        elif kind in ("stream_end", "error", "run_cancelled"):
            self._end()

    def _flush_timing(self) -> None:
        if self._timing is not None and self._timing.has_data():
            self.timings.append(self._timing.to_dict())
        self._timing = None

    def _turn(self, run: int | None) -> None:
        if run == self.run:
            return
        self._end()
        if self._timing is not None and self._timing.req_sent_at is not None:
            self._flush_timing()
        self.too_long += self.gate.met
        self.run, self.gate, self.written, self.hold = run, self._gate(), set(), False
        self._run_step, self._run_had_tool = 0, False
        self.line_turns += 1
        if self.line_turns > 1:
            self.line = ""
        self.numbered = {k: v for k, v in self.numbered.items() if k[0] >= self.reached}

    def step(self, run: int | None) -> list[str]:
        """A step of the model is about to be asked: what it is told, and from here on it knows of a stop. Ask `caught_up` first."""
        self._turn(run)
        self._run_step += 1
        if self._timing is None:
            self._timing = _TurnTiming(followup=self._run_had_tool or self._run_step > 1)
        if self._timing.req_sent_at is None:
            self._timing.req_sent_at = asyncio.get_running_loop().time()
        if self.hold:
            self._end()                                              # what was written without knowing of it goes
            self.hold = False
        if not self.failed and (self.opening is None or self.opening.done()):
            self.opening = asyncio.create_task(self._open_early())
        return [f"{CALL_NOTE} {_LANGUAGE_NOTE.format(language=self.language)}", *filter(None, [self.line])]

    @property
    def language(self) -> str:
        return _NAMES[self.lang]

    async def _open_early(self) -> None:
        """The program of the voice on this Mac, or the connection to the one that is asked."""
        try:
            if self.mouth is not None:
                await self.mouth.warm()
            elif self.asked is not None:
                await self.asked.open_early()
        except Exception as exc:  # noqa: BLE001 — then the sentence opens it, as it would have
            logger.debug("voice: not opened early: %s", type(exc).__name__)

    def _gate(self) -> Gate:
        return Gate(None if self.mouth is None else self._can_say)

    def _can_say(self, words: str) -> bool:
        try:
            can = self.failed or self.mouth.can_say(words)           # the system's voice says anything
        except Exception as exc:  # noqa: BLE001 — then this sentence is on the screen, and the call goes on
            logger.warning("voice: the voice on this Mac could not look a sentence up: %s", type(exc).__name__)
            can = False
        self.not_said += not can
        return can

    def before_work(self, text: str) -> None:
        self._in_turn(self._end)
        self._in_turn(self._text, text)
        self._in_turn(self._end)

    def _text(self, piece: str) -> None:
        folded, self.folded = self.folded, False
        if folded and piece.strip() in self.written:
            return                                                   # a text from before the work stays as the reply
        if piece and self._timing is not None and self._timing.req_sent_at is not None and self._timing.first_token_ms is None:
            self._timing.first_token_ms = max(0, round((asyncio.get_running_loop().time() - self._timing.req_sent_at) * 1000))
        self.raw += piece
        self._through(piece)

    def _through(self, piece: str) -> None:
        for words in self.gate.feed(piece, _CHECKS_AT_ONCE):
            self._sentence(words)
        if self.gate.more:
            self.due.insert(0, (self._through, ("",)))

    def _sentence(self, words) -> None:
        if self.hold:
            return
        if not self.open:
            self.n, self.open, self.before = self.n + 1, True, self.i
        self._make(words)

    def _end(self) -> None:
        """The stretch is over, if there is one."""
        for words in self.gate.finish():
            self._sentence(words)
        if self.raw.strip():
            self.written.add(self.raw.strip())
        self.raw = ""
        if self.open:
            self.open = False
            self.todo.put_nowait(_Said(self.n))
        while self.later:
            self._app_speech(*self.later.pop(0))

    def app_line(self, key: str, **values) -> None:
        if key == "voice_waiting" and any(line[0] == key for line in (*self.lines.values(), *self.later)):
            return                                                   # he has not heard the last one yet: one is enough
        text = runtime_messages.render(key, self.lang[:2], **values)
        self.later.append((key, text)) if self.open else self._app_speech(key, text)

    def _app_speech(self, key: str, text: str) -> None:
        gate, self.n, before = self._gate(), self.n + 1, self.i
        self.apps.add(self.n)
        for words in gate.feed(text) + gate.finish():
            self._make(words)
        self.lines[self.n] = key, text, self.i - before              # and of how many sentences it is
        self.todo.put_nowait(_Said(self.n))

    def answered(self, key: str) -> None:
        """What this line says is no longer so: it is not said, unless he is hearing it already."""
        for n in [n for n, line in self.lines.items() if line[0] == key]:
            self._remove(n)
            self.free += self.lines[n][2]                            # its sentences are not going to be heard
            self.moved.set()
        self.lines = {n: line for n, line in self.lines.items() if line[0] != key}
        self.later = [line for line in self.later if line[0] != key]

    # ── from a sentence to its sound ─────────────────────────────────────────

    def _make(self, words) -> None:
        screen = "held" if words is ON_SCREEN else "code" if words is CODE_ON_SCREEN else ""
        if screen:
            words = runtime_messages.render("voice_on_screen", self.lang[:2])
        self.i += 1
        self.made.add(self.n)
        if self.n not in self.apps and self._timing is not None and self._timing.first_sentence_at is None:
            self._timing.first_sentence_at = asyncio.get_running_loop().time()
            self._timing.first_speech_n = self.n
        said = _Said(self.n, self.i, words, screen)
        said.task = asyncio.create_task(self._sound(said))
        self.tasks.add(said.task)
        said.task.add_done_callback(self.tasks.discard)
        self.todo.put_nowait(said)

    async def _made_here(self, said: _Said) -> None:
        """The voice made on this Mac. When its program falls it is asked a second time and goes on where it was; when that
        fails too, or it takes too long, it is over for this call: the system's voice says so and says the sentence."""
        given, gone = 0, "fell"                                      # pieces he has already
        for _ in range(2):
            if self.failed:
                break
            at = 0
            try:
                async for piece in self.mouth.speak(said.text):
                    at += 1
                    if at > given:
                        given = at
                        said.sound.put_nowait(piece)
                return said.sound.put_nowait(None)
            except Exception as exc:  # noqa: BLE001 — whatever is wrong with it, the call goes on
                logger.warning("voice: the voice on this Mac did not speak a sentence: %s",
                               exc if isinstance(exc, kokoro.Failed) else type(exc).__name__)
                if getattr(exc, "slow", False):                      # he has waited long enough
                    gone = "slow"
                    break
        if not self.failed:
            self.failed, self.notice, self.gone = True, "voice_gone", f"voice_{gone}"
            self.mouth.close()
        said.sound.put_nowait(False)

    async def _sound(self, said: _Said) -> None:
        clock = asyncio.get_running_loop().time
        self.waiting.add(said)
        try:
            while said.i > self.free:
                self.moved.clear()
                try:
                    await within(self.moved.wait(), _PATIENCE_S)
                except TimeoutError:                                 # the first that waits, whatever its number, not all
                    if said.i == min(w.i for w in self.waiting) and clock() - self.freed >= _PATIENCE_S * 0.9:
                        self.free, self.freed = said.i, clock()
        finally:
            self.waiting.discard(said)
        if self.mouth is not None:
            return await self._made_here(said)
        if self.asked is None:
            return said.sound.put_nowait(False)
        name = self.asked.name
        async with self.asked.turn:                                  # what it waits for another sentence is not its own time
            await self._asked_for(said, name)

    async def _asked_for(self, said: _Said, name: str) -> None:
        """The voice asked over a connection: a second try only when that closed before anything of an answer came."""
        clock = asyncio.get_running_loop().time
        try:
            last = clock() + _LONGEST_S
            async with usage_ledger.scope("voice", self.conversation_id), asyncio.timeout(_SILENT_S) as limit:
                for again in (False, True):                          # both within one limit
                    if self.asked is not None and not await self.asked.holds():
                        self.asked, self.left = None, True           # he switched it off: he knows, and it is not said
                    if self.failed or self.asked is None:
                        return said.sound.put_nowait(False)
                    try:
                        async for piece in self.asked.speak(said.text, fresh=again):
                            said.sound.put_nowait(piece)
                            limit.reschedule(min(clock() + _SILENT_S, last))
                        if again:
                            self.retried, self.retried_as = self.retried + 1, f"{name}_retried"
                        break
                    except asked.Failed as exc:
                        if again or not exc.unanswered:              # a kept connection was gone already: that is no refusal
                            raise
            said.sound.put_nowait(None)
        except Exception as exc:  # noqa: BLE001 — whatever is wrong with it, the call goes on
            logger.warning("voice: %s did not speak a sentence: %s", name, exc if isinstance(exc, asked.Failed) else type(exc).__name__)
            if not self.failed and self.asked is not None:           # else he switched it off, and it is no fault
                how = "slow" if isinstance(exc, TimeoutError) else getattr(exc, "how", "")       # none: a fault of our own
                self.failed, self.notice, self.gone = True, f"{name}_{'limit' if how == 'limit' else 'failed'}", how and f"{name}_{how}"
            said.sound.put_nowait(False)

    async def _speak(self) -> None:
        """Hands over one sentence after the other, whichever was made first."""
        s = 0
        while True:
            self.at = None
            self.at = said = await self.todo.get()
            if said.text is None:
                self.out.put_nowait({"c": "end", "n": said.n})
                continue
            s = s + 1 if said.n == self.sent else 1
            self.sent, self.numbered[said.n, s] = said.n, said
            begun = False
            while piece := await said.sound.get():
                words = {} if begun else {"text": said.text, "screen": said.screen}
                if not begun and self._timing is not None and self._timing.first_speech_n == said.n and self._timing.tts_ms is None and self._timing.first_sentence_at is not None:
                    self._timing.tts_ms = max(0, round((asyncio.get_running_loop().time() - self._timing.first_sentence_at) * 1000))
                begun = True
                self.out.put_nowait({"c": "sound", "n": said.n, "s": s, "pcm": piece, "last": False, **words})
            if begun and piece is None and said.screen:              # another voice than the Mac's has told him
                self.unread = said.n
            if not begun and piece is None:                          # no sound at all, and no other voice for it
                del self.numbered[said.n, s]
                s -= 1
            elif begun or piece is None:
                self.out.put_nowait({"c": "sound", "n": said.n, "s": s, "pcm": "", "last": True})
            if piece is False:
                if begun:                                            # it broke off: once more, whole
                    s += 1
                if self.left:
                    self.left = False
                    self._never_back()
                if self.failed and self.change is None:
                    self.changed = True
                    self._never_back()
                    line = runtime_messages.render("voice_limit" if self.notice == "google_limit" else "voice_changed", self.lang[:2])
                    self.change = self.numbered[said.n, s] = _Said(said.n, said.i, line)
                    self.out.put_nowait({"c": "say", "n": said.n, "s": s, "text": line, "lang": self.lang, "screen": ""})
                    s += 1
                said = self._for_the_mac(said)
                if said.text is None:                                # he was told once already: nothing is said for it
                    self.numbered.pop((said.n, s), None)
                    s -= 1
                    self.free, self.freed = max(self.free, said.i + AHEAD), asyncio.get_running_loop().time()
                    self.moved.set()
                    continue
                self.numbered[said.n, s] = said
                if self._timing is not None and self._timing.first_speech_n == said.n and self._timing.tts_ms is None and self._timing.first_sentence_at is not None:
                    self._timing.tts_ms = max(0, round((asyncio.get_running_loop().time() - self._timing.first_sentence_at) * 1000))
                self.out.put_nowait({"c": "say", "n": said.n, "s": s, "text": said.text, "lang": self.lang,
                                     "screen": said.screen})

    def _never_back(self) -> None:
        """What the voice that failed, or that he switched off, has made already or is making is thrown away: he would hear it
        again between the sentences of the Mac's voice. Those whose turn has not come see for themselves that it is over."""
        for said in _drain(self.todo):
            if said.task and said.i <= self.free:
                said.task.cancel()
                said.sound = asyncio.Queue()
                said.sound.put_nowait(False)
            self.todo.put_nowait(said)

    def _for_the_mac(self, said: _Said) -> _Said:
        """The Mac's voice of the call's language reads every sentence but one in a script it does not know, as Japanese in a
        Chinese call: that one is on the screen. He is told so once in a speech, whatever kept a sentence from being said and
        whichever voice told him. No other voice is asked for it."""
        if not said.screen and _reads(said.text, self.lang[:2]):
            return said
        told, self.unread = self.unread == said.n, said.n
        if told:
            return _Said(said.n, said.i)
        return said if said.screen else _Said(said.n, said.i, runtime_messages.render("voice_on_screen", self.lang[:2]), "held")

    def _drop(self) -> None:
        """What is not handed over yet is dropped, and the speech at hand gets no more."""
        self._still_to_tell()
        for task in (self.speaker, *self.tasks):
            task.cancel()
        self.todo, self.open = asyncio.Queue(), False
        self.free = self.i + AHEAD
        _drain(self.out)
        self.speaker = asyncio.create_task(self._speak())

    def _take_back(self) -> None:
        """This stretch was a draft that was not right. It goes alone: what was said before it is still to be heard."""
        self.gate.finish()
        self.raw = ""
        if not self.open:
            return
        self.open, self.i = False, self.before
        self.taken.add(self.n)
        self._remove(self.n)

    def _still_to_tell(self) -> None:
        """The line that the voice changed goes with what is dropped: the next sentence brings it again."""
        if not self.told_change:
            self.change = None

    def _remove(self, n: int) -> None:
        """Speech `n` goes, wherever it is, and nothing else with it. The helper drops only the newest it has: one that is
        there already with a later speech behind it is still said."""
        if self.change is not None and self.change.n == n:
            self._still_to_tell()
        for said in _drain(self.todo):
            if said.n != n:
                self.todo.put_nowait(said)
            elif said.task:
                said.task.cancel()
        if self.at is not None and self.at.n == n:
            self.at.task.cancel()
            self.speaker.cancel()
            self.speaker = asyncio.create_task(self._speak())
        for command in _drain(self.out):
            if command.get("n") != n:
                self.out.put_nowait(command)
        if self.sent >= n:
            self.out.put_nowait({"c": "stop", "by": "reply", "n": n})

    # ── what the helper reports ──────────────────────────────────────────────

    def heard(self, line: dict) -> None:
        kind, n, s, dropped = line.get("t"), line.get("n"), line.get("s"), line.get("dropped") or 0
        if self.over:
            return
        if kind == "ended":
            self.close()
        elif kind == "paused":                                       # ms of silence before end_utterance; numbers only
            if self._timing is not None and self._timing.req_sent_at is not None:
                self._flush_timing()
            ms = line.get("ms")
            self._timing = _TurnTiming(pause_ms=ms if type(ms) is int else None,
                                       paused_at=asyncio.get_running_loop().time())
        elif kind == "waited":                                       # ms beyond the Mac's text, ms it took or None; numbers only
            pair = [v if type(v) is int else None for v in (line.get("ms"), line.get("took"))]
            self.waits.append(pair)
            if self._timing is None or self._timing.has_waited or self._timing.followup:
                self._flush_timing()
                self._timing = _TurnTiming()
            self._timing.ear_wait_ms, self._timing.ear_took_ms = pair[0], pair[1]
            self._timing.has_waited = True
            self._first_half()
        elif kind == "state" and line.get("secondEar") is False:
            logger.warning("voice: the second ear is gone; the Mac's recogniser hears the rest of this call alone")
        elif kind == "speaking" and (n, s) in self.numbered:
            now = asyncio.get_running_loop().time()
            self.reached = max(self.reached, n)
            self.began.setdefault(n, now)
            if self._timing is not None and self._timing.first_speech_n == n and self._timing.first_audio_ms is None:
                if self._timing.first_sentence_at is not None:
                    self._timing.first_audio_ms = max(0, round((now - self._timing.first_sentence_at) * 1000))
                if self._timing.paused_at is not None and self._timing.pause_ms is not None:
                    origin = self._timing.paused_at - self._timing.pause_ms / 1000.0
                    self._timing.total_ms = max(0, round((now - origin) * 1000))
                elif self._timing.req_sent_at is not None:
                    self._timing.total_ms = max(0, round((now - self._timing.req_sent_at) * 1000))
                self._flush_timing()
            self.told_change = self.told_change or self.numbered[n, s] is self.change
            self.free, self.freed = max(self.free, self.numbered[n, s].i + AHEAD), asyncio.get_running_loop().time()
            if n not in self.apps:
                self.last = self.numbered[n, s]
                if n > self.past:
                    self.line = ""                                   # said after a step was told of the stop, see `hold`
            self.lines = {k: line for k, line in self.lines.items()
                          if k > n or k == n and self.numbered[n, s] is self.change}     # that is not the line yet
            self.moved.set()
        elif kind == "stopped" and line.get("by") != "reply" and dropped > self.stops:      # the shell may tell it twice
            before, self.stops, self.past = self.stops, dropped, self.n
            first = n if s else before + 1
            if any(k not in self.apps and (k == n or k not in self.taken) for k in range(first, min(dropped, self.n) + 1)):
                last = None if not s else self.last if n in self.apps else self.numbered.get((n, s))
                draft = " (from a draft you then replaced)." if last and last.n in self.taken else ""
                heard = f"The last words they heard: \"{last.text}\"{draft}" if last else "They had heard nothing of it."
                self.line, self.line_turns = _STOPPED_NOTE.format(heard=heard), 0
            only_change = self.change is not None and self.numbered.get((n, s)) is self.change       # of speech n he heard that
            again = [line for k, line in self.lines.items() if not s or k > n or k == n and only_change] + self.later
            self.lines, self.later = {}, []
            self._drop()
            self.hold = True
            if self.sent > dropped:                                  # one that was still on its way to the helper
                self.out.put_nowait({"c": "stop", "by": "reply"})
            for key, text, *_ in again:
                self._app_speech(key, text)

    def _first_half(self) -> None:
        """A sentence of his is settled. What answers an earlier one and has not begun, or only just while his words were on
        their way, answers the first half of what he meant: it is not said, and the model is told what he heard of it."""
        now = asyncio.get_running_loop().time()
        if any(k in self.made and k not in self.apps and k not in self.taken and now - self.began.get(k, now) < _HALF_S
               for k in range(self.stops + 1, self.n + 1)):
            sent, last = self.sent > self.stops, self.n
            self.heard({"t": "stopped", "n": last, "s": None, "dropped": last, "by": "halves"})
            if sent:
                self.out.put_nowait({"c": "stop", "by": "reply"})

    async def commands(self) -> AsyncIterator[str]:
        """One line each; an empty one every second, so that a shell that is gone is noticed. Those with a "t" are for the
        window: the words of a sentence, before its sound, and once that the voice failed. The frames of the conversation
        would carry them too, but those reach the iPhone, which has no call."""
        try:
            while True:
                if self.notice and not self.told:
                    self.told = True
                    yield json.dumps({"t": "notice", "code": self.notice}) + "\n"
                try:
                    command = await within(self.out.get(), 1.0)
                except TimeoutError:
                    yield "\n"
                    continue
                if command is None:
                    return
                if "text" in command:
                    words = {"t": "words", "n": command["n"], "s": command["s"], "text": command["text"]}
                    if screen := command.pop("screen", ""):
                        words["screen"] = screen
                    yield json.dumps(words, ensure_ascii=False) + "\n"
                    if command["c"] == "sound":
                        del command["text"]
                yield json.dumps(command, ensure_ascii=False) + "\n"
        finally:
            self.close()


def _drain(queue: asyncio.Queue) -> list:
    return [queue.get_nowait() for _ in range(queue.qsize())]


def _reads(text: str, lang: str) -> bool:
    """Whether the Mac's voice of `lang` reads this sentence: at most a third of its letters are in scripts it does not know.
    A name stops no sentence. A third and not half: a Japanese sentence is often half Chinese characters."""
    letters = [unicodedata.name(c, "") for c in unicodedata.normalize("NFKC", text) if c.isalpha()]
    return 3 * sum(not name.startswith(("LATIN", *_READS.get(lang, ()))) for name in letters) <= len(letters)


_call: Call | None = None                # there is one microphone, so there is one call
_keeping: set[asyncio.Task] = set()       # what an ended call leaves, on its way into the database


def _keep(work: Coroutine) -> None:
    task = asyncio.create_task(work)
    _keeping.add(task)
    task.add_done_callback(_keeping.discard)


async def begin(conversation_id: str, call_id: str, lang: str = "") -> Call:
    """`lang`: the locale the ear was started with; the app's own when it names none that a call can be in."""
    global _call
    if lang not in _NAMES:
        locale = await runtime_messages.selected_locale()
        lang = next((v for v in _LOCALES.values() if v.startswith(locale)), "en-US")
    begun, mouth = await _voice(lang)
    if _call is not None:                                            # nothing waits between this and the new one
        _call.close()
    kokoro.stop_sample()                                             # one he is trying in Settings, or asked for just now
    _call = Call(conversation_id, call_id, lang, mouth, begun)
    return _call


async def _picked(lang: str) -> google.Choice | str | None:
    """What he picked himself for a call in this language: Google's voice, or one of the English ones. None: the default."""
    return await google.chosen() or (await kokoro.picked() if kokoro.usable(lang) else None)


async def by_default(lang: str) -> bool:
    """Whether the default would speak in a call that begins now, so that his own speech server could."""
    return await _picked(lang) is None


async def _voice(lang: str) -> tuple[google.Choice | own_server.Choice | None, kokoro.Mouth | None]:
    """The voice of a call, settled as it begins; a change in Settings is for the next one. Google's while he has picked a key
    for it; else, in an English call, the one of the English voices he picked; else his own speech server, in every language,
    while it is there and he said yes to it; else the first of the English voices, or the Mac's own (neither)."""
    try:
        picked = await _picked(lang)
        if isinstance(picked, google.Choice):
            return picked, None
        if picked is None and (begun := await own_server.chosen()):
            return begun, None
        return None, kokoro.Mouth(picked or kokoro.FIRST) if kokoro.usable(lang) else None
    except Exception as exc:  # noqa: BLE001 — its lists or the settings cannot be read: the Mac's own voice
        logger.warning("voice: which voice this call has: %s", type(exc).__name__)
        return None, None


def talking() -> bool:
    return _call is not None


def find(call_id: str) -> Call | None:
    return _call if _call is not None and _call.id == call_id else None


def of(conversation_id: str | None) -> Call | None:
    return _call if _call is not None and _call.conversation_id == conversation_id else None
