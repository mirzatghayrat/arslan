"""A call on the server's side (docs/specs/2026-12-23-voice.md, sections 3 to 6): which text becomes which speech, what
is held back after a stop, what the model is told of it, and what goes to Google. Google is a stand-in here."""
import asyncio
import base64
import inspect
import json

import httpx
import pytest
from sqlalchemy import select

from arslan.llm import http_pool
from server.crypto import encrypt
from server.db.models import ConversationEvent, ProviderConfig, Setting, UsageLedger
from server.services import run_registry, runtime_messages, voice
from server.services.voice import call as calls
from server.services.voice import gate, google

CHAT = "c-voice"
PCM = base64.b64encode(b"\x01\x00" * 2400).decode()
KEY = "sk-" + "a1B2c3D4" * 4


async def kept_back(until):
    """Where a test holds an answer back on purpose: `under_way` does not count what stands here."""
    kept_back.now += 1
    try:
        return await until
    finally:
        kept_back.now -= 1


kept_back.now = 0


def under_way(call) -> int:
    """What the call works at and the test does not hold back itself: the sentences being made, the connection opened early, what is
    made and not handed over yet, the text on its way through the gate. Not a sentence that waits until he has heard more."""
    if call.over:
        return 0
    own = len(call.tasks) + (call.opening is not None and not call.opening.done())
    waiting = sum(said.i > call.free for said in call.waiting)
    at_hand = 0 if call.speaker.done() else call.todo.qsize() if call.at is None else call.at.sound.qsize()
    return own - waiting - kept_back.now + at_hand + len(call.due)


class Phone:
    """The shell's end of a call."""
    LOOKS = 6000                                                     # without anything new, half a minute at least

    def __init__(self, call):
        self.call, self.emit, self.run = call, run_registry.make_emit(CHAT), 1

    def step(self, run: int = 1) -> list[str]:
        return voice.turn_lines(CHAT, run)

    def turn(self, run: int = 1) -> None:
        self.run = run
        self.emit({"type": "stream_start", "run_id": run})
        self.step(run)

    def text(self, piece: str, then: str = " ") -> None:
        """A piece of the reply; a sentence counts as over once something follows its mark."""
        self.emit({"type": "stream_chunk", "content": piece + then, "run_id": self.run})

    def frame(self, kind: str, **more) -> None:
        self.emit({"type": kind, "run_id": self.run, **more})

    async def settled(self) -> None:
        """Until the call has had nothing under way for a third of a second; what came down stays where it is."""
        looks = quiet = 0
        while quiet < 60 and looks < self.LOOKS:
            looks += 1
            await asyncio.sleep(0.005)
            quiet = 0 if under_way(self.call) else quiet + 1
        assert quiet >= 60, f"the call still has {under_way(self.call)} under way"

    async def got(self, many: int = 0) -> list:
        """What has come down since the last time: (n, s, text) for `say`, (n, s, "♪") for sound, ("end", n), "stop", or ("stop", n)
        when only speech n goes. It has all when nothing came for a third of a second in which the call had nothing under way,
        however slow the machine; when that does not come about, the test is red. `many`: so many must come before that."""
        out, looks, quiet = [], 0, 0
        while quiet < 60 and looks < self.LOOKS or len(out) < many and looks < self.LOOKS:
            looks += 1
            await asyncio.sleep(0.005)
            quiet = 0 if under_way(self.call) else quiet + 1
            while not self.call.out.empty():
                looks = quiet = 0
                c = self.call.out.get_nowait()
                if c["c"] == "say":
                    out.append((c["n"], c["s"], c["text"]))
                elif c["c"] == "sound":
                    if c["last"]:
                        out.append((c["n"], c["s"], "♪"))
                else:
                    out.append((c["c"], c["n"]) if "n" in c else c["c"])
        assert quiet >= 60, f"the call still has {under_way(self.call)} under way; so far: {out}"
        return out

    def stopped(self, n: int, s: int, dropped: int, by: str = "voice") -> None:
        self.call.heard({"t": "stopped", "n": n, "s": s, "dropped": dropped, "by": by})


@pytest.fixture(autouse=True)
def own_secret(monkeypatch):
    monkeypatch.setenv("ARSLAN_ALLOW_INSECURE_SECRETS", "1")


async def hung_up(call) -> None:
    """A task that is stopped while it reads the settings still gives the database back: not after the loop is gone."""
    tasks = [*call.tasks, *filter(None, [call.opening])]
    call.close()
    if tasks := [*tasks, *calls._keeping]:
        await asyncio.wait(tasks)


@pytest.fixture
async def phone(wdb):
    call = await calls.begin(CHAT, "call-1", "zh-CN")
    yield Phone(call)
    await hung_up(call)


@pytest.fixture
def at_google(monkeypatch):
    """The stand-in: `asked` holds every request for a sentence and `opened` every other one; `answer` makes the reply."""
    class Stand:
        asked: list[httpx.Request] = []
        opened: list[httpx.Request] = []

        async def door(self):
            return httpx.Response(404)

        def answer(self, request):
            lines = [{"event_type": "step.delta", "delta": {"type": "audio", "data": PCM}}] * 2
            return httpx.Response(200, text="".join(f"data: {json.dumps(x)}\n\n" for x in lines) + "data: [DONE]\n\n")

    stand = Stand()
    stand.asked, stand.opened = [], []
    monkeypatch.setattr(google, "_used", None)

    async def handle(request):
        if request.method != "POST":
            stand.opened.append(request)
            return await stand.door()
        stand.asked.append(request)
        return await reply if inspect.isawaitable(reply := stand.answer(request)) else reply

    monkeypatch.setattr(google, "_transport", httpx.MockTransport(handle))
    return stand


async def choose(wdb, *, provider="gemini", base_url="", config=1, voice_name=""):
    async with wdb() as db:
        db.add(ProviderConfig(id=1, label="Mine", provider=provider, model="m", base_url=base_url, api_key=encrypt("test-key")))
        db.add(Setting(key="voice_google_config_id", value=str(config)))
        db.add(Setting(key="voice_google_voice", value=voice_name))
        await db.commit()
    if calls._call is not None:                                      # as if he had picked it before the call began
        calls._call.asked = await google.chosen()


async def test_a_slow_machine_is_not_taken_for_silence_here(phone, wdb, at_google, monkeypatch):
    await choose(wdb)
    holds = google.holds

    async def slowly(begun):
        await asyncio.sleep(1)                                       # three times what counts as silence
        return await holds(begun)
    monkeypatch.setattr(google, "holds", slowly)
    phone.turn()
    phone.text("一。")
    assert await phone.got() == [(1, 1, "♪")]


async def test_a_sound_that_never_comes_is_red_and_says_why(phone, wdb, at_google, monkeypatch):
    await choose(wdb)

    async def never(_request):
        await asyncio.Event().wait()
    at_google.answer = never
    monkeypatch.setattr(phone, "LOOKS", 100)
    phone.turn()
    phone.text("一。")
    with pytest.raises(AssertionError, match=r"still has \d under way; so far: \[\]"):
        await phone.got()


# ── which text becomes which speech ──────────────────────────────────────────

async def test_sentences_are_spoken_while_the_reply_is_written(phone):
    phone.turn()
    phone.text("好。我看一下，", "")
    assert await phone.got() == [(1, 1, "好。")]
    phone.text("马上。")
    phone.frame("stream_end", message_id=5)
    assert await phone.got() == [(1, 2, "我看一下，马上。"), ("end", 1)]


async def test_what_comes_after_a_piece_of_work_is_a_new_speech(phone):
    phone.turn()
    phone.text("我查一下。")
    phone.frame("tool_call", tool="web_search")
    phone.frame("tool_result", tool="web_search")
    phone.step()
    phone.text("查到了。")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "我查一下。"), ("end", 1), (2, 1, "查到了。"), ("end", 2)]


@pytest.mark.parametrize("ending", ["tool_call", "stream_end", "error", "run_cancelled"])
async def test_the_end_is_said_on_every_way_a_stretch_ends(phone, ending):
    phone.turn()
    phone.text("一句。还有半句")
    phone.frame(ending)
    assert await phone.got() == [(1, 1, "一句。"), (1, 2, "还有半句"), ("end", 1)]
    phone.frame("stream_end")
    assert await phone.got() == []


async def test_only_this_conversations_own_turn_is_spoken(phone):
    phone.turn(1)
    for frame in ({"type": "stream_chunk", "content": "别的。", "run_id": 9}, {"type": "tool_call", "run_id": 9},
                  {"type": "note", "text": "旁白。", "run_id": 1}):
        phone.emit(frame)
    run_registry.make_emit("other")({"type": "stream_chunk", "content": "别处。", "run_id": 1})
    phone.text("我的。")
    assert await phone.got() == [(1, 1, "我的。")]


async def test_a_call_that_begins_during_a_turn_speaks_from_the_next_step_on(phone):
    phone.text("前半。")
    phone.step(1)
    phone.text("后半。")
    assert await phone.got() == [(1, 1, "后半。")]


async def test_nothing_is_spoken_or_added_for_the_model_outside_a_call(phone):
    phone.call.close()
    assert phone.call.out.get_nowait() is None                  # the connection to the shell ends
    phone.turn()
    phone.text("没人听。")
    assert await phone.got() == [] and voice.turn_lines(CHAT, 1) == [] == voice.turn_lines("other", 1)


async def test_a_new_call_replaces_the_one_before(phone):
    second = await calls.begin("c-2", "call-2")
    assert voice.turn_lines(CHAT, 1) == [] and voice.turn_lines("c-2", 1)
    assert phone.call.over and phone.call.out.get_nowait() is None and phone.call.speaker.cancelling()
    assert calls.find("call-1") is None and calls.find("call-2") is second
    second.close()
    assert calls.find("call-2") is None


async def test_a_secret_is_replaced_by_the_line_that_it_is_on_the_screen(phone):
    phone.turn()
    phone.text(f"给你。\n\n{KEY}\n\n收好。")
    phone.frame("stream_end")
    said = [x[2] for x in await phone.got() if len(x) == 3]
    assert said == ["给你。", runtime_messages.render("voice_on_screen", "zh"), "收好。"]


async def test_a_call_has_one_language_and_the_macs_voice_reads_an_english_sentence_in_it(phone):
    phone.turn()
    phone.text("这是中文。This is the English one of them. ")
    said = [await asyncio.wait_for(phone.call.out.get(), 10) for _ in range(2)]
    assert [(c["text"], c["lang"]) for c in said] == [("这是中文。", "zh-CN"), ("This is the English one of them.", "zh-CN")]


@pytest.mark.parametrize("lang,ours,other", [("zh-CN", "好的。", "これは日本語です。"), ("en-US", "That is all.", "这句是中文。"),
                                             ("de-DE", "Das ist alles.", "这句是中文。"), ("ja-JP", "これは日本語です。", "이것은 한국어 문장입니다.")])
async def test_a_sentence_in_a_script_the_macs_voice_does_not_read_is_on_the_screen(wdb, lang, ours, other):
    call = await calls.begin(CHAT, "call-1", lang)
    phone, on_screen = Phone(call), runtime_messages.render("voice_on_screen", lang[:2])
    for run in (1, 2):                                          # he is told once in a speech
        phone.turn(run)
        phone.text(f"{other} {other} {ours}")
        phone.frame("stream_end")
        assert await phone.got() == [(run, 1, on_screen), (run, 2, ours), ("end", run)]
    await hung_up(call)


@pytest.mark.parametrize("lang,text", [
    ("en-US", "I sent it to 王小明."), ("en-US", "The folder called 工作计划 is now in your Documents."), ("de-DE", "Der Ordner 工作计划 ist fertig."),
    ("zh-CN", "作者是约翰・史密斯，去年写的。"), ("zh-CN", "附近有一家叫すき家的店，评分不错。"), ("fr-FR", "L’œuvre coûte 1 200 euros."), ("en-US", "12:30?"),
    ("en-US", "ＲＥＡＤＭＥ is new."), ("ja-JP", "人々、色々。")])
async def test_a_name_in_another_script_stops_no_sentence(wdb, lang, text):
    call = await calls.begin(CHAT, "call-1", lang)
    phone = Phone(call)
    phone.turn()
    phone.text(text)
    assert await phone.got() == [(1, 1, text)]
    await hung_up(call)


@pytest.mark.parametrize("lang,text", [("en-US", "Она сказала привет и ушла."), ("zh-CN", "Она сказала привет и ушла."), ("en-US", "مرحبا بك في البيت."),
                                       ("zh-CN", "中間報告書が完成しました。"), ("ko-KR", "全部完了。"), ("en-US", "工作计划 v23.")])
async def test_a_sentence_mostly_in_another_script_is_on_the_screen_whatever_the_script(wdb, lang, text):
    call = await calls.begin(CHAT, "call-1", lang)
    phone = Phone(call)
    phone.turn()
    phone.text(text)
    assert await phone.got() == [(1, 1, runtime_messages.render("voice_on_screen", lang[:2]))]
    await hung_up(call)


@pytest.mark.parametrize("lang", ["en-US", "zh-CN", "ja-JP", "es-ES", "de-DE", "fr-FR"])
@pytest.mark.parametrize("outcome", ["done", "failed"])
async def test_that_a_job_is_over_is_said_also_when_its_goal_is_only_on_the_screen(wdb, lang, outcome):
    call = await calls.begin(CHAT, "call-1", lang)
    phone = Phone(call)
    phone.emit({"type": "job_spoken", "job_id": "j", "outcome": outcome, "goal": "Убрать папку загрузок"})
    first, second, end = await phone.got()
    line = runtime_messages.render("voice_job_done" if outcome == "done" else "voice_job_ended", lang[:2], goal="|")
    assert first[2] == line.split("|")[0].strip() and second[2] == runtime_messages.render("voice_on_screen", lang[:2])
    assert end == ("end", 1)
    await hung_up(call)


async def test_a_secret_after_a_sentence_he_was_told_of_is_not_told_again(wdb):
    call = await calls.begin(CHAT, "call-1", "zh-CN")
    phone = Phone(call)
    phone.turn()
    phone.text(f"これは日本語の文です。中间这句。\n\n{KEY}\n\n最后一句。")
    phone.frame("stream_end")
    said = [x[2] for x in await phone.got() if len(x) == 3]
    assert said == [label("voice_on_screen"), "中间这句。", "最后一句。"]
    await hung_up(call)


async def test_after_a_secret_he_is_not_told_a_second_time_in_the_same_speech(wdb):
    call = await calls.begin(CHAT, "call-1", "en-US")
    phone = Phone(call)
    phone.turn()
    phone.text(f"Here you are.\n\n{KEY}\n\n这句是中文。 That is all.")
    phone.frame("stream_end")
    said = [x[2] for x in await phone.got() if len(x) == 3]
    assert said == ["Here you are.", runtime_messages.render("voice_on_screen", "en"), "That is all."]
    await hung_up(call)


async def test_sentences_that_are_not_spoken_do_not_hold_up_those_behind_them(phone):
    phone.turn()
    phone.text("これは日本語です。" * (calls.AHEAD * 3) + "好的。")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, label("voice_on_screen")), (1, 2, "好的。"), ("end", 1)]


async def test_a_japanese_voice_reads_a_sentence_of_chinese_characters(wdb):
    call = await calls.begin(CHAT, "call-1", "ja-JP")
    phone = Phone(call)
    phone.turn()
    phone.text("全部完了。")
    assert await phone.got() == [(1, 1, "全部完了。")]
    await hung_up(call)


@pytest.mark.parametrize("asked,app,got", [("en-US", "zh", "English"), ("zh-CN", "en", "Chinese"), ("", "zh", "Chinese"),
                                           ("xx-XX", "fr", "French"), ("", "en", "English")])
async def test_the_call_is_in_the_language_of_the_ear_and_the_model_is_told_so(wdb, asked, app, got):
    from server.orchestrator import arslan
    async with wdb() as db:
        db.add(Setting(key="language", value=app))
        await db.commit()
    call = await calls.begin(CHAT, "call-1", asked)
    note, = voice.turn_lines(CHAT, 1)
    assert note.startswith(calls.CALL_NOTE) and f"This call is in {got}, " in note and f"reply in {got}," in note
    for message in ("这句是中文。", "This is an English sentence for you.", "ok"):
        assert f"Reply language for this turn: {got}. " in await arslan._turn_language_line(message, CHAT)
    assert "turn: Chinese. " in await arslan._turn_language_line("这句是中文。", "another-chat")
    await hung_up(call)
    assert "turn: Chinese. " in await arslan._turn_language_line("这句是中文。", CHAT)


# ── text taken back ──────────────────────────────────────────────────────────

def label(key: str) -> str:
    return runtime_messages.render(key, "zh")


async def test_a_corrected_draft_is_dropped_also_where_it_already_arrived(phone):
    phone.turn()
    phone.text("错的。")
    assert await phone.got() == [(1, 1, "错的。")]
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.text("对的。")
    phone.stopped(1, 1, 1, by="reply")
    phone.text("还有。")
    assert await phone.got() == [("stop", 1), (2, 1, "对的。"), (2, 2, "还有。")]
    assert len(phone.step()) == 1                               # he stopped nothing


async def test_the_beginning_of_a_corrected_draft_that_was_no_sentence_yet_is_not_spoken(phone):
    phone.turn()
    phone.text("错的。还没写完", "")
    assert await phone.got() == [(1, 1, "错的。")]
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.text("也是错", "")
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.text("对的。")
    assert await phone.got() == [("stop", 1), (2, 1, "对的。")]


async def test_a_corrected_draft_takes_nothing_with_it_that_was_said_before_the_work(phone, wdb, at_google):
    """What he has not heard yet of the stretch before stays, also what is not even made, and the next text does not wait."""
    await choose(wdb)
    before, draft = [f"先说{i}。" for i in range(1, 7)], [f"错{i}。" for i in range(1, 7)]
    phone.turn()
    phone.text("".join(before))
    phone.frame("tool_call")
    phone.step()
    phone.text("".join(draft))
    assert await phone.got(4) == [(1, s, "♪") for s in range(1, 5)]
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.text("对的。")
    for s in range(1, 7):
        phone.call.heard({"t": "speaking", "n": 1, "s": s})
    assert await phone.got(4) == [(1, 5, "♪"), (1, 6, "♪"), ("end", 1), (3, 1, "♪")]
    asked = [json.loads(r.content)["input"][0]["content"][0]["text"] for r in at_google.asked]
    assert sorted(asked) == sorted([*before, "对的。"])           # nothing of the draft went there


async def test_a_draft_taken_back_while_it_is_being_handed_over(phone, wdb, at_google):
    await choose(wdb)
    held = asyncio.Event()
    quick = at_google.answer

    async def answer(request):
        if "错".encode() in request.content:
            await kept_back(held.wait())
        return quick(request)
    at_google.answer = answer
    phone.turn()
    phone.text("先说。")
    phone.frame("tool_call")
    phone.text("错一。错二。错三。错四。错五。")
    assert await phone.got() == [(1, 1, "♪"), ("end", 1)]
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.text("对的。")
    assert await phone.got() == [("stop", 2), (3, 1, "♪")]


async def test_what_arslan_said_before_its_work_is_not_taken_back_when_the_window_folds_it(phone):
    phone.turn()
    phone.text("我查一下。")
    phone.frame("tool_call")
    phone.step()
    phone.frame("stream_restart", label=label("stream_working_notes"), keep="")
    phone.text("查到了。")
    assert await phone.got() == [(1, 1, "我查一下。"), ("end", 1), (2, 1, "查到了。")]


async def test_a_folded_text_that_stays_as_the_reply_is_not_said_twice(phone):
    phone.turn()
    phone.text("我查一下。")
    phone.frame("tool_call")
    phone.frame("stream_restart", label=label("stream_working_notes"), keep="")
    phone.text("我查一下。")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "我查一下。"), ("end", 1)]


# ── after a stop ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("by", ["voice", "click"])
async def test_after_a_stop_nothing_is_spoken_until_a_step_has_read_it(phone, by):
    phone.turn()
    phone.text("一。二。")
    assert len(await phone.got()) == 2
    phone.stopped(1, 1, 1, by)
    phone.text("三。")
    phone.frame("tool_call")
    phone.text("四。还没写完的半句", "")
    assert await phone.got() == []
    lines = phone.step()
    phone.text("五。")
    assert await phone.got() == [(2, 1, "五。")]
    assert len(lines) == 2 and "一。" in lines[1] and "二。" not in lines[1]


@pytest.mark.parametrize("whole", [False, True])
async def test_a_stop_while_a_very_long_text_is_looked_at_takes_all_of_it(phone, whole):
    """The text comes at once and is on its way through the gate; the stop comes meanwhile."""
    phone.turn()
    phone.text("One. ")
    assert await phone.got() == [(1, 1, "One.")]
    phone.text("The password is missing. " * 8000)
    if whole:
        phone.frame("stream_end")
    phone.stopped(1, 1, 1)
    assert [said for said in await phone.got() if said != "stop"] == []
    await voice.caught_up(CHAT)
    phone.turn(2)
    phone.text("Then restart.")
    assert [said[-1] for said in await phone.got()] == ["Then restart."]


async def test_after_a_stop_the_next_turn_is_spoken_and_reads_what_he_heard(phone):
    phone.turn(1)
    phone.text("一。二。")
    phone.frame("stream_end")
    assert len(await phone.got()) == 3
    phone.stopped(1, 2, 1)
    phone.turn(2)
    phone.text("好的。")
    assert await phone.got() == [(2, 1, "好的。")]
    assert "二。" in phone.step(2)[1]
    phone.turn(3)
    assert len(phone.step(3)) == 1                              # told in the turn after the stop, not for ever


async def test_a_stop_is_not_told_again_once_he_heard_what_was_said_after_it(phone):
    phone.turn(1)
    phone.text("一。")
    await phone.got()
    phone.stopped(1, 1, 1)
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})         # told late: this is not a later speech
    assert len(phone.step()) == 2 and len(phone.step()) == 2
    phone.text("二。")
    phone.frame("stream_end")
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 2, "s": 1})
    phone.turn(2)
    assert len(phone.step(2)) == 1


async def test_a_speech_that_was_on_its_way_does_not_make_the_stop_forgotten(phone):
    phone.turn()
    phone.text("第一句。")
    phone.frame("tool_call")
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})
    phone.step()
    phone.text("第二句。")
    await phone.got()                                       # handed over, but the helper has not read it when he stops
    phone.stopped(1, 1, 1)
    phone.call.heard({"t": "speaking", "n": 2, "s": 1})
    phone.stopped(2, 1, 2, by="reply")
    assert "第一句。" in phone.step()[1]
    phone.text("第三句。")
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 3, "s": 1})
    assert len(phone.step()) == 1


async def test_a_line_of_the_app_does_not_make_the_stop_forgotten(phone):
    phone.turn(1)
    phone.text("一。")
    await phone.got()
    phone.stopped(1, 1, 1)
    phone.emit({"type": "job_spoken", "job_id": "j", "outcome": "done", "goal": "整理发票"})
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 2, "s": 1})         # the model has not been told of the stop yet
    assert "一。" in phone.step()[1]
    phone.emit({"type": "job_spoken", "job_id": "k", "outcome": "done", "goal": "整理发票"})
    phone.call.heard({"t": "speaking", "n": 3, "s": 1})
    assert "一。" in phone.step()[1]


async def test_a_stop_in_an_old_speech_that_still_sounds_names_what_he_heard(phone):
    phone.turn(1)
    for said in ("一。", "二。", "三。", "四。", "五。"):
        phone.text(said)
        phone.frame("tool_call")
        phone.step()
    phone.frame("stream_end")
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})
    phone.turn(2)
    phone.stopped(1, 1, 5)
    assert '"一。"' in phone.step(2)[1]
    phone.text("六。")
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 6, "s": 1})
    phone.turn(3)
    assert {n for n, _ in phone.call.numbered} == {6}           # what lies before it is not kept for ever


async def test_words_he_heard_of_a_draft_that_was_replaced_are_named_as_such(phone):
    phone.turn()
    phone.text("错的。")
    await phone.got()
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.text("对的。")
    await phone.got()
    phone.stopped(1, 1, 2)                                      # he had not begun to hear the new text
    line = phone.step()[1]
    assert '"错的。" (from a draft you then replaced).' in line and "对的。" not in line
    phone.text("再说。")
    await phone.got()
    phone.stopped(3, 1, 3)
    assert '"再说。"' in phone.step()[1] and "draft" not in phone.step()[1]


async def test_words_in_arslans_silence_hold_nothing_back(phone):
    phone.turn()
    phone.text("一。")
    phone.frame("tool_call")
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})
    phone.call.heard({"t": "quiet"})
    phone.call.heard({"t": "final", "text": "顺便问一句"})
    assert len(phone.step()) == 1
    phone.text("二。")
    assert await phone.got() == [(1, 1, "一。"), ("end", 1), (2, 1, "二。")]


async def test_a_speech_heard_to_its_end_and_a_later_one_that_was_dropped(phone):
    phone.turn()
    for said in ("六的开头。六的结尾。", "七。"):
        phone.text(said)
        phone.frame("tool_call")
        phone.step()
    await phone.got()
    phone.stopped(1, 2, 2)
    line = phone.step()[1]
    assert "六的结尾。" in line and "七。" not in line


async def test_a_stop_before_anything_was_heard_says_so(phone):
    phone.turn()
    phone.text("一。")
    await phone.got()
    phone.stopped(1, 0, 1, "click")
    line = phone.step()[1]
    assert "nothing" in line and "一。" not in line


async def test_a_speech_that_was_on_its_way_when_he_stopped_is_dropped_too(phone):
    phone.turn()
    phone.text("一。")
    phone.frame("tool_call")
    phone.step()
    phone.text("二。")
    await phone.got()
    phone.stopped(1, 1, 1)                                      # the helper had not got speech 2 yet
    assert await phone.got() == ["stop"]
    phone.stopped(2, 1, 2, by="reply")
    assert "一。" in phone.step()[1]


async def test_the_same_stop_told_twice_holds_nothing_back_a_second_time(phone):
    phone.turn()
    phone.text("一。")
    await phone.got()
    phone.stopped(1, 1, 1)
    phone.step()
    phone.stopped(1, 1, 1)                                      # the shell tries again when no answer came
    phone.text("二。")
    assert await phone.got() == [(2, 1, "二。")]


async def test_a_line_that_comes_after_the_call_changes_nothing(phone):
    phone.turn()
    phone.text("一。")
    await phone.got()
    speaker = phone.call.speaker
    phone.call.close()
    phone.stopped(1, 1, 1)
    assert phone.call.out.get_nowait() is None and phone.call.speaker is speaker


# ── what is not the reply ────────────────────────────────────────────────────

WAITING = runtime_messages.render("voice_waiting", "zh")


@pytest.mark.parametrize("s,dropped,late", [(1, 2, []), (0, 2, []), (1, 1, ["stop"])])
async def test_a_stop_drops_the_models_words_and_not_that_a_card_waits(phone, s, dropped, late):
    from server.services import desktop_status
    phone.turn()
    phone.text("我来发。先看一眼。")
    phone.frame("tool_call")
    with desktop_status.awaiting_approval(CHAT):
        assert (await phone.got())[-2:] == [(2, 1, WAITING), ("end", 2)]
        phone.stopped(1, s, dropped)
        assert await phone.got() == [*late, (3, 1, WAITING), ("end", 3)]
        phone.stopped(3, 0, 3)                                  # and once more, before it began
        assert await phone.got() == [(4, 1, WAITING), ("end", 4)]
        phone.stopped(4, 1, 4)                                  # this one had begun
        phone.text("还没读到。")
        assert await phone.got() == []


async def test_a_line_that_he_heard_is_not_said_again_when_a_later_speech_is_stopped(phone):
    from server.services import desktop_status
    phone.turn()
    with desktop_status.awaiting_approval(CHAT):
        assert (await phone.got())[1:] == [("end", 1)]
        phone.call.heard({"t": "speaking", "n": 1, "s": 1})
        phone.text("一。")
        await phone.got()
        phone.stopped(2, 0, 2, "click")
        assert await phone.got() == []


async def test_a_card_that_is_answered_is_not_said_again_after_a_stop(phone):
    from server.services import desktop_status
    phone.turn()
    phone.text("我来发。")
    phone.frame("tool_call")
    with desktop_status.awaiting_approval(CHAT):
        with desktop_status.awaiting_approval(CHAT):
            await phone.got()
        phone.stopped(1, 1, 2)
        assert [x[2] for x in await phone.got() if len(x) == 3] == [WAITING]      # one of them still waits
    assert await phone.got() == [("stop", 3)]
    phone.stopped(3, 0, 3)
    assert await phone.got() == []


ORDINARY = [f"Point {i} is done." for i in range(40)]


def made(call, monkeypatch) -> list:
    """Every sentence with the number of its speech, also those that wait until he has heard the ones before."""
    out, make = [], call._make
    monkeypatch.setattr(call, "_make", lambda words: out.append((call.n, words)) or make(words))
    return out


async def test_a_reply_that_comes_whole_does_not_hold_up_the_server(phone, monkeypatch):
    """The gate has all of it at once and asks what it must; between a few checks everything else goes on."""
    turns, checks, sentences = 0, [], made(phone.call, monkeypatch)
    look = gate.holds_secret
    monkeypatch.setattr(gate, "holds_secret", lambda text: checks.append(turns) or look(text))

    async def others():
        nonlocal turns
        while True:
            turns += 1
            await asyncio.sleep(0)
    clock = asyncio.create_task(others())
    phone.turn()
    phone.text(" ".join(ORDINARY))
    phone.frame("stream_end")
    phone.emit({"type": "stream_start", "run_id": 2})            # what comes meanwhile keeps its place behind it
    await voice.caught_up(CHAT)                                  # as the turn does before it asks for its step
    clock.cancel()
    phone.turn(2)
    phone.text("Next.")
    phone.frame("stream_end")
    assert max(checks.count(t) for t in set(checks)) <= 2 * calls._CHECKS_AT_ONCE
    assert sentences == [(1, words) for words in ORDINARY] + [(2, "Next.")]


async def test_a_reply_that_comes_whole_is_spoken_as_with_one_look(phone, monkeypatch):
    text = "\n\n".join([" ".join(ORDINARY), "- One is open.\n- Two is not.", "```\nx = 1\n```", "It is hunter22. That is the password.",
                        "The password is", "hunter22 as before.", *ORDINARY])
    at_once = gate.Gate()
    sentences = made(phone.call, monkeypatch)
    phone.turn()
    phone.text(text, "")
    phone.frame("stream_end")
    await voice.caught_up(CHAT)
    assert [words for _, words in sentences] == at_once.feed(text) + at_once.finish()


async def test_what_is_said_before_the_work_waits_for_a_text_that_came_whole(phone, monkeypatch):
    sentences = made(phone.call, monkeypatch)
    phone.turn()
    phone.text(" ".join(ORDINARY))
    voice.before_work(CHAT, "Let me look at that.")
    await voice.caught_up(CHAT)
    assert sentences == [(1, words) for words in ORDINARY] + [(2, "Let me look at that.")]


async def test_what_comes_whole_is_checked_as_a_whole(phone):
    phone.call.lang = "en-US"
    phone.turn()
    phone.text("It is hunter22. " + " ".join(ORDINARY) + " That is the password.")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, runtime_messages.render("voice_on_screen", "en")), ("end", 1)]


async def test_a_stop_in_a_reply_that_came_whole_drops_the_rest_of_it_too(phone):
    phone.turn()
    phone.text(" ".join(ORDINARY))
    phone.stopped(1, 1, 1)
    phone.frame("tool_call")
    await voice.caught_up(CHAT)
    assert "They had heard" in phone.step()[1]
    phone.text("Now this.")
    assert [x for x in await phone.got() if len(x) == 3] == [(2, 1, "Now this.")]


async def test_a_reply_that_came_whole_is_taken_back_whole(phone):
    phone.turn()
    phone.text(" ".join(ORDINARY))
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.text("Better this way.")
    *before, stop, after = await phone.got()                         # its first sentences may have been on their way already
    assert (stop, after) == (("stop", 1), (2, 1, "Better this way.")) and len(before) <= calls.AHEAD
    assert before == [(1, s, words) for s, words in enumerate(ORDINARY[:len(before)], 1)]


async def test_a_fault_in_a_reply_that_came_whole_does_not_silence_the_next(phone, monkeypatch, caplog):
    sentences = made(phone.call, monkeypatch)
    phone.turn()
    with monkeypatch.context() as m:
        phone.text(" ".join(ORDINARY))
        m.setattr(phone.call, "_sentence", lambda words: 1 / 0)
        await voice.caught_up(CHAT)
    assert "ZeroDivisionError" in caplog.text and "Point" not in caplog.text
    phone.turn(2)
    phone.text("Next.")
    phone.frame("stream_end")
    assert sentences[-1] == (2, "Next.")


async def test_an_ended_call_goes_on_with_nothing(phone):
    phone.turn()
    phone.text(" ".join(ORDINARY))
    waits = asyncio.create_task(voice.caught_up(CHAT))              # a turn that is about to ask for its step
    await asyncio.sleep(0)
    assert phone.call.due and not waits.done()
    phone.call.close()
    i = phone.call.i
    await asyncio.wait_for(waits, 1)
    await asyncio.sleep(0.01)
    assert phone.call.n == 1 and phone.call.i == i < len(ORDINARY)


async def test_a_fault_in_the_voice_costs_neither_a_card_nor_a_turn(phone, monkeypatch, caplog):
    from server.services import desktop_status

    def broken(*_args, **_own):
        raise RuntimeError(KEY)
    for name in ("app_line", "answered", "step", "before_work"):
        monkeypatch.setattr(phone.call, name, broken)
    with desktop_status.awaiting_approval(CHAT):
        assert desktop_status.snapshot()["awaiting"] == 1       # the card is there to be answered
    assert desktop_status.snapshot()["awaiting"] == 0
    assert voice.turn_lines(CHAT, 1) == [] and voice.before_work(CHAT, "x") is None
    assert caplog.text.count("RuntimeError") == 4 and KEY not in caplog.text


async def test_a_card_that_is_answered_while_arslan_speaks_is_not_said(phone):
    from server.services import desktop_status
    phone.turn()
    phone.text("一。")
    with desktop_status.awaiting_approval(CHAT):
        pass
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "一。"), ("end", 1)]


async def test_a_card_that_is_answered_before_its_line_was_heard_takes_the_line_back(phone, wdb, at_google):
    from server.services import desktop_status
    phone.turn()
    phone.text("一。")
    phone.frame("tool_call")
    with desktop_status.awaiting_approval(CHAT):
        assert (await phone.got(4))[2:] == [(2, 1, WAITING), ("end", 2)]
    assert await phone.got(1) == [("stop", 2)]                  # it was with the helper already
    with desktop_status.awaiting_approval(CHAT):
        await phone.got(2)
        phone.call.heard({"t": "speaking", "n": 3, "s": 1})
    assert await phone.got() == []                              # what he is hearing is said to its end
    await choose(wdb)
    phone.step()
    phone.text("".join(f"第{i}句。" for i in range(1, 8)))
    phone.frame("tool_call")
    with desktop_status.awaiting_approval(CHAT):
        await phone.got(calls.AHEAD)
    for s in range(1, 8):
        phone.call.heard({"t": "speaking", "n": 4, "s": s})
    phone.step()
    phone.text("好了。")
    assert await phone.got(5) == [(4, 5, "♪"), (4, 6, "♪"), (4, 7, "♪"), ("end", 4), (6, 1, "♪")]
    assert WAITING not in str([json.loads(r.content)["input"] for r in at_google.asked])


async def test_a_cards_line_goes_by_its_own_number_after_a_draft_was_taken_back(phone):
    from server.services import desktop_status
    phone.turn()
    phone.text("错的。")
    await phone.got()
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.frame("tool_call")
    with desktop_status.awaiting_approval(CHAT):
        assert await phone.got() == [("stop", 1), (2, 1, WAITING), ("end", 2)]
    assert await phone.got() == [("stop", 2)]
    phone.step()
    phone.text("对的。")
    assert await phone.got() == [(3, 1, "对的。")]


async def test_a_value_in_a_code_block_never_reaches_google(phone, wdb, at_google):
    await choose(wdb)
    phone.turn()
    phone.text("Here is the new password.\n\n```\ntiger\n```\n\nKeep it safe.")
    phone.frame("stream_end")
    await phone.got()
    asked = [r.content.decode() for r in at_google.asked]
    assert len(asked) == 2 and "tiger" not in str(asked)


async def test_one_line_is_enough_for_two_cards(phone):
    from server.services import desktop_status
    phone.turn()
    phone.text("一。")
    phone.frame("tool_call")
    with desktop_status.awaiting_approval(CHAT), desktop_status.awaiting_approval(CHAT):
        assert (await phone.got())[2:] == [(2, 1, WAITING), ("end", 2)]
    assert await phone.got() == [("stop", 2)]


async def test_a_stop_during_a_line_of_the_app_quotes_the_reply_or_nothing(phone):
    phone.turn()
    phone.text("一。二。")
    phone.frame("tool_call")
    job = {"type": "job_spoken", "job_id": "j", "outcome": "done", "goal": "整理发票"}
    phone.emit(job)
    await phone.got()
    for n, s in ((1, 1), (1, 2), (2, 1)):
        phone.call.heard({"t": "speaking", "n": n, "s": s})
    phone.stopped(2, 1, 2)
    assert len(phone.step()) == 1                               # the reply was heard to its end
    phone.emit(job)
    phone.text("三。")
    phone.frame("tool_call")
    await phone.got()
    phone.stopped(3, 1, 4)                                      # and here a later part of it was dropped
    line = phone.step()[1]
    assert '"二。"' in line and "整理发票" not in line and "三。" not in line


async def test_a_stop_during_a_line_of_the_app_quotes_no_words_that_were_dropped_unheard(phone):
    phone.turn()
    phone.text("一。")
    phone.emit({"type": "job_spoken", "job_id": "j", "outcome": "done", "goal": "整理发票"})
    phone.stopped(1, 0, 1, "click")
    phone.step()
    phone.text("二。")
    phone.frame("tool_call")
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 2, "s": 1})
    phone.stopped(2, 1, 3)
    line = phone.step()[1]
    assert "nothing" in line and "一。" not in line


async def test_a_jobs_line_that_waited_for_the_reply_is_said_after_a_stop(phone):
    phone.turn()
    phone.text("一。")
    phone.emit({"type": "job_spoken", "job_id": "j", "outcome": "done", "goal": "整理发票"})
    assert await phone.got() == [(1, 1, "一。")]
    phone.stopped(1, 1, 1)
    phone.text("二。")
    assert await phone.got() == [(2, 1, "后台的活做完了。"), (2, 2, "整理发票。"), ("end", 2)]


async def test_a_temporary_turn_is_not_the_calls_turn(phone, monkeypatch):
    from server.orchestrator import tool_loop
    from server.services import temporary_turn

    async def answers(*, emit, on_chunk, conversation_id, **_own):
        emit({"type": "stream_chunk", "content": "临时的。 ", "run_id": min(run_registry.active_for(conversation_id))})
        on_chunk("也是。 ")
        return {"final": "临时的。"}
    monkeypatch.setattr(tool_loop, "run_native", answers)
    phone.turn()
    await temporary_turn.execute(CHAT, "hi", phone.emit)
    temporary_turn.clear(CHAT)
    assert await phone.got() == [] and phone.call.run == 1

async def test_a_finished_job_is_said_between_two_speeches(phone):
    phone.turn()
    phone.text("一。")
    phone.emit({"type": "job_spoken", "job_id": "j", "outcome": "done", "goal": "整理发票"})
    phone.text("二。")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "一。"), (1, 2, "二。"), ("end", 1),
                                 (2, 1, "后台的活做完了。"), (2, 2, "整理发票。"), ("end", 2)]


async def test_a_jobs_goal_with_a_secret_is_not_said(phone):
    phone.emit({"type": "job_spoken", "job_id": "j", "outcome": "done", "goal": f"use {KEY}"})
    assert KEY not in str(await phone.got())


async def test_a_card_that_waits_is_said(phone):
    from server.services import desktop_status
    phone.turn()
    phone.text("我来发。")
    phone.frame("tool_call")
    with desktop_status.awaiting_approval("other"):
        pass
    with desktop_status.awaiting_approval(CHAT):
        assert (await phone.got())[2:] == [(2, 1, runtime_messages.render("voice_waiting", "zh")), ("end", 2)]


# ── what goes to Google ──────────────────────────────────────────────────────

async def test_with_the_switch_off_no_request_leaves(phone, wdb, at_google):
    async with wdb() as db:
        db.add(ProviderConfig(id=1, label="Mine", provider="gemini", model="m", base_url="", api_key=encrypt("test-key")))
        await db.commit()
    phone.turn()
    phone.text("一。二。")
    assert await phone.got() == [(1, 1, "一。"), (1, 2, "二。")] and at_google.asked == []


async def test_every_request_says_store_false_and_carries_one_sentence_only(phone, wdb, at_google):
    await choose(wdb, voice_name="Kore")
    phone.turn()
    phone.text(f"一。二！\n\n{KEY} 三。\n\n四。")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "♪"), (1, 2, "♪"), (1, 3, "♪"), (1, 4, "♪"), ("end", 1)]
    bodies = [json.loads(r.content) for r in at_google.asked]
    assert all(b["store"] is False for b in bodies) and len(bodies) == 4
    assert {b["input"][0]["content"][0]["text"] for b in bodies} == {"一。", "二！", label("voice_on_screen"), "四。"}
    assert all(b["generation_config"]["speech_config"] == [{"voice": "Kore"}] for b in bodies)
    for r in at_google.asked:
        assert r.url.scheme == "https" and r.url.host == "generativelanguage.googleapis.com"
        assert r.headers["x-goog-api-key"] == "test-key" and "test-key" not in str(r.url)


async def stored(wdb, **settings) -> None:
    async with wdb() as db:
        for key, value in settings.items():
            await db.merge(Setting(key=key, value=value))
        await db.commit()


async def spoken(phone, run: int, words: str) -> list:
    phone.turn(run)
    phone.text(words)
    phone.frame("stream_end")
    got = await phone.got()
    phone.call.heard({"t": "speaking", "n": run, "s": 1})
    return got


async def test_a_voice_picked_during_a_call_is_for_the_next_one(phone, wdb, at_google):
    async with wdb() as db:
        db.add(ProviderConfig(id=1, label="Mine", provider="gemini", model="m", base_url="", api_key=encrypt("test-key")))
        db.add(ProviderConfig(id=2, label="Other", provider="gemini", model="m", base_url="", api_key=encrypt("other-key")))
        await db.commit()
    await stored(wdb, voice_google_config_id="1", voice_google_voice="Puck")
    assert await spoken(phone, 1, "一。") == [(1, 1, "一。"), ("end", 1)]
    phone.step(1)
    await phone.settled()
    assert at_google.asked == at_google.opened == []                 # this call began with the Mac's voice
    second = Phone(await calls.begin(CHAT, "call-2", "zh-CN"))
    assert await spoken(second, 1, "二。") == [(1, 1, "♪"), ("end", 1)]
    await stored(wdb, voice_google_config_id="2", voice_google_voice="Leda")
    assert await spoken(second, 2, "三。") == [(2, 1, "♪"), ("end", 2)]
    third = Phone(await calls.begin(CHAT, "call-3", "zh-CN"))
    assert await spoken(third, 1, "四。") == [(1, 1, "♪"), ("end", 1)]
    asked = [(r.headers["x-goog-api-key"], json.loads(r.content)["generation_config"]["speech_config"][0]["voice"]) for r in at_google.asked]
    assert asked == [("test-key", "Puck"), ("test-key", "Puck"), ("other-key", "Leda")]
    await hung_up(third.call)


@pytest.mark.parametrize("how", ["switched off", "key deleted", "key changed", "sent elsewhere", "sent elsewhere behind another"])
async def test_what_ends_googles_voice_holds_at_once_and_for_the_rest_of_the_call(phone, wdb, at_google, monkeypatch, how):
    await choose(wdb)
    assert await spoken(phone, 1, "一。") == [(1, 1, "♪"), ("end", 1)]
    async with wdb() as db:
        row = await db.get(ProviderConfig, 1)
        if how == "switched off":
            await db.merge(Setting(key="voice_google_config_id", value=""))
        elif how == "key deleted":
            await db.delete(row)
        elif how == "key changed":
            row.api_key = encrypt("a-new-key")
        else:
            if how == "sent elsewhere behind another":               # which he picked meanwhile, for the next call
                db.add(ProviderConfig(id=2, label="Other", provider="gemini", model="m", base_url="", api_key=encrypt("other")))
                await db.merge(Setting(key="voice_google_config_id", value="2"))
            row.base_url = "https://proxy.example/v1beta"
        await db.commit()
    opened = len(at_google.opened)
    monkeypatch.setattr(google, "_used", None)
    phone.step(1)
    await phone.settled()
    assert await spoken(phone, 2, "二。") == [(2, 1, "二。"), ("end", 2)] and not phone.call.notice          # he did it himself
    if how == "switched off":
        await stored(wdb, voice_google_config_id="1")                # and on again: for the next call
        assert await spoken(phone, 3, "三。") == [(3, 1, "三。"), ("end", 3)]
    assert len(at_google.asked) == 1 and len(at_google.opened) == opened


async def test_a_sentence_that_fails_after_he_switched_google_off_is_no_fault_and_brings_no_voice_back(phone, wdb, at_google):
    """The third and the fourth are made already then."""
    await choose(wdb)
    whole, off = at_google.answer, asyncio.Event()

    async def answer(request):
        if "二。" in json.loads(request.content)["input"][0]["content"][0]["text"]:
            await kept_back(off.wait())
            return httpx.Response(500)
        return whole(request)
    at_google.answer = answer
    phone.turn()
    phone.text("一。二。三。四。五。")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "♪")]
    await stored(wdb, voice_google_config_id="")
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})              # the fifth sees that it is off
    assert await phone.got() == []
    off.set()
    assert await phone.got() == [(1, 2, "二。"), (1, 3, "三。"), (1, 4, "四。"), (1, 5, "五。"), ("end", 1)]
    assert not phone.call.notice and not phone.call.failed and len(at_google.asked) == 4


# ── the connection to Google, opened while the model works ──────────────────
# What must never happen: something leaves without Google's voice in a call, or the voice waits for it.

async def test_a_step_opens_it_with_no_key_and_no_text(phone, wdb, at_google):
    await choose(wdb)
    phone.turn()
    await phone.settled()
    (request,) = at_google.opened
    assert (request.method, str(request.url)) == ("HEAD", "https://generativelanguage.googleapis.com/")
    assert await request.aread() == b"" and "test-key" not in str(request.headers) and "x-goog-api-key" not in request.headers
    assert at_google.asked == []


@pytest.mark.parametrize("why", ["the Mac's own voice", "a proxy's key", "no call", "another conversation"])
async def test_nothing_leaves_otherwise(phone, wdb, at_google, why):
    if why == "a proxy's key":
        await choose(wdb, base_url="https://proxy.example/v1beta")
    elif why != "the Mac's own voice":
        await choose(wdb)
    if why == "no call":
        phone.call.close()
    voice.turn_lines("c-other" if why == "another conversation" else CHAT, 1)
    await phone.settled()
    assert at_google.opened == at_google.asked == []


async def test_one_attempt_at_a_time_and_none_while_the_connection_is_fresh(phone, wdb, at_google, monkeypatch):
    await choose(wdb)
    door = asyncio.Event()

    async def slow():
        await kept_back(door.wait())
        return httpx.Response(404)

    at_google.door = slow
    phone.turn()
    for _ in range(3):
        await phone.settled()
        phone.step()
    assert len(at_google.opened) == 1
    door.set()
    await phone.settled()
    phone.step()
    await phone.settled()
    assert len(at_google.opened) == 1
    monkeypatch.setattr(google, "_used", google._used - google.FRESH_S - 1)
    phone.step()
    await phone.settled()
    assert len(at_google.opened) == 2


async def test_a_sentence_keeps_it_fresh_and_a_request_that_broke_off_does_not(phone, wdb, at_google, monkeypatch):
    await choose(wdb)
    phone.turn()
    await phone.settled()
    monkeypatch.setattr(google, "_used", google._used - google.FRESH_S - 1)
    phone.text("Hello there.")
    await phone.settled()
    phone.step()
    await phone.settled()
    assert len(at_google.opened) == 1

    async def never(request):
        await kept_back(asyncio.Event().wait())

    at_google.answer = never
    phone.text("And one more.")
    await phone.settled()
    phone.stopped(1, 1, 1)                                         # closes the request, and its connection with it
    phone.step()
    await phone.settled()
    assert len(at_google.opened) == 2


async def test_the_log_says_when_the_better_hearing_is_gone(phone, caplog):
    """He gets poorer text from there on, and nothing else shows it."""
    phone.call.heard({"t": "state", "secondEar": True})
    assert "second ear" not in caplog.text
    phone.call.heard({"t": "state", "secondEar": False})
    assert caplog.text.count("the second ear is gone") == 1


@pytest.mark.parametrize("door", ["refused", "hangs", "broken"])
async def test_when_it_fails_he_hears_and_reads_nothing_of_it_and_no_sentence_waits(phone, wdb, at_google, caplog, door):
    async def bad():
        if door == "refused":
            raise httpx.ConnectError("no")
        if door == "broken":
            raise RuntimeError("whatever")
        await kept_back(asyncio.Event().wait())

    at_google.door = bad
    await choose(wdb)
    phone.turn()
    phone.text("Hello there.")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "♪"), ("end", 1)]
    assert not phone.call.failed and not phone.call.notice and "voice" not in caplog.text


@pytest.mark.parametrize("breaks", ["before", "behind"])
async def test_after_google_failed_the_rest_of_the_call_is_the_macs_voice_also_what_google_had_made(phone, wdb, at_google, breaks):
    """The sentences behind it are being made meanwhile, and Google is not down for each of them."""
    await choose(wdb)
    made, whole = asyncio.Event(), at_google.answer
    asked = []

    async def answer(request):
        asked.append(json.loads(request.content)["input"][0]["content"][0]["text"])
        if "二" not in asked[-1]:
            if "四" in asked[-1]:
                made.set()
            return whole(request)
        await made.wait()
        while len(phone.call.tasks) > 1:                             # the third and the fourth are there already
            await asyncio.sleep(0.005)
        if breaks == "before":
            return httpx.Response(500)
        return httpx.Response(200, text=whole(request).text.replace("data: [DONE]", 'data: {"event_type": "error"}'))
    at_google.answer = answer
    phone.turn()
    phone.text("第一。第二。第三。第四。")
    phone.frame("stream_end")
    begun = [(1, 2, "♪")] if breaks == "behind" else []
    at = 2 + len(begun)
    assert await phone.got(at + 4) == [(1, 1, "♪"), *begun, (1, at, label("voice_changed")), (1, at + 1, "第二。"),
                                       (1, at + 2, "第三。"), (1, at + 3, "第四。"), ("end", 1)]
    at_google.answer = whole                                         # it would answer again
    for run, words in ((2, "第五。"), (3, "第六。")):
        phone.call.heard({"t": "speaking", "n": run - 1, "s": 1})
        phone.turn(run)
        phone.text(words)
        phone.frame("stream_end")
        assert await phone.got() == [(run, 1, words), ("end", run)]
    assert len(asked) == 4
    call = await calls.begin(CHAT, "call-2")                         # the next call begins with it
    second = Phone(call)
    second.turn(4)
    second.text("第七。")
    assert await second.got() == [(1, 1, "♪")] and len(asked) == 4 and len(at_google.asked) == 5
    await hung_up(call)


async def test_after_google_failed_no_more_is_handed_over_ahead_of_him_than_before(phone, wdb, at_google):
    await choose(wdb)
    at_google.answer = lambda _request: httpx.Response(500)
    phone.turn()
    phone.text("".join(f"第{i}句。" for i in range(1, 10)))
    assert len(await phone.got()) == calls.AHEAD + 1                 # with the line that the voice changed


async def test_what_is_written_just_as_google_fails_waits_for_its_turn_too(phone, wdb, at_google, monkeypatch):
    await choose(wdb)
    at_google.answer = lambda _request: httpx.Response(500)
    call = phone.call
    real = call._never_back

    def at_that_moment():
        for i in range(2, 10):
            call._sentence(f"第{i}句。")                             # its task has not begun, so it does not wait yet
        real()
    monkeypatch.setattr(call, "_never_back", at_that_moment)
    phone.turn()
    phone.text("第1句。")
    assert len(await phone.got()) == calls.AHEAD + 1


async def test_once_google_failed_no_step_of_the_call_opens_a_connection(phone, wdb, at_google, monkeypatch):
    await choose(wdb)
    at_google.answer = lambda request: httpx.Response(500)
    phone.turn()
    await phone.settled()
    phone.text("Hello there.")
    await phone.settled()
    assert phone.call.failed and len(at_google.opened) == 1
    monkeypatch.setattr(google, "_used", None)
    phone.step()
    await phone.settled()
    assert len(at_google.opened) == 1
    phone.turn(8)                                                  # nor the next reply
    phone.step(8)
    await phone.settled()
    assert len(at_google.opened) == 1


async def test_the_end_of_the_call_ends_an_attempt(phone, wdb, at_google):
    ended = asyncio.Event()

    async def hangs():
        try:
            await kept_back(asyncio.Event().wait())
        finally:
            ended.set()

    at_google.door = hangs
    await choose(wdb)
    phone.turn()
    await phone.settled()
    phone.call.close()
    await asyncio.wait_for(ended.wait(), 1)


async def test_the_sentence_goes_over_the_connection_that_was_opened(phone, wdb, monkeypatch):
    """A real socket: with the shared client, one connection carries both."""
    connections, seen = [], []

    async def serve(reader, writer):
        connections.append(writer)
        while head := (await reader.readuntil(b"\r\n\r\n")).decode():
            seen.append(head)
            size = next((int(line.split(":")[1]) for line in head.splitlines() if line.lower().startswith("content-length")), 0)
            await reader.readexactly(size)
            if head.startswith("HEAD"):
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\n\r\n")
            else:
                line = b'data: {"event_type": "step.delta", "delta": {"type": "audio", "data": "AAAA"}}\n\n'
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(line), line))
            await writer.drain()

    async def quiet(reader, writer):
        try:
            await serve(reader, writer)
        except asyncio.IncompleteReadError:
            writer.close()

    server = await asyncio.start_server(quiet, "127.0.0.1", 0)
    monkeypatch.setattr(google, "_URL", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1beta/interactions")
    monkeypatch.setattr(google, "_used", None)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    await choose(wdb)
    phone.turn()
    await phone.settled()
    phone.text("Hello there.")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "♪"), ("end", 1)]
    assert [head.split()[0] for head in seen] == ["HEAD", "POST"] and len(connections) == 1
    assert "test-key" not in seen[0] and "test-key" in seen[1]
    await http_pool.aclose_all()
    server.close()


@pytest.mark.parametrize("chosen", [{"provider": "openai"}, {"base_url": "https://proxy.example/v1beta"}, {"config": 7},
                                    {"config": "x"}])
async def test_only_a_gemini_key_for_googles_own_host_is_used(phone, wdb, at_google, chosen):
    await choose(wdb, **chosen)
    phone.turn()
    phone.text("一。")
    assert await phone.got() == [(1, 1, "一。")] and at_google.asked == []


async def test_switching_it_off_in_mid_call_holds_from_the_next_sentence_on(phone, wdb, at_google):
    await choose(wdb)
    phone.turn()
    phone.text("一。")
    assert await phone.got() == [(1, 1, "♪")]
    async with wdb() as db:
        await db.merge(Setting(key="voice_google_config_id", value=""))
        await db.commit()
    phone.text("二。")
    assert await phone.got() == [(1, 2, "二。")] and len(at_google.asked) == 1


@pytest.mark.parametrize("reply", [
    httpx.Response(429, json={"error": {"message": "quota"}}), httpx.Response(200, text="data: [DONE]\n\n"),
    httpx.Response(302, headers={"location": "https://elsewhere.example/"}),
    httpx.Response(200, text='data: {"event_type": "error", "error": {"message": "x"}}\n\n'), httpx.ReadTimeout("late")])
async def test_when_google_fails_the_system_voice_speaks_and_the_window_says_so_once(phone, wdb, at_google, reply):
    await choose(wdb)
    limit = getattr(reply, "status_code", 0) == 429                                     # then it says why
    seen = []
    run_registry.attach_sink(CHAT, seen.append)

    def answer(_request):
        if isinstance(reply, Exception):
            raise reply
        return reply
    at_google.answer = answer
    phone.turn()
    phone.text("一。")
    assert await phone.got() == [(1, 1, label("voice_limit" if limit else "voice_changed")), (1, 2, "一。")]
    phone.text("二。三。")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 3, "二。"), (1, 4, "三。"), ("end", 1)]
    phone.turn(2)
    phone.text("四。")
    assert await phone.got() == [(2, 1, "四。")] and len(at_google.asked) == 1                 # nothing waits for it again
    lines = phone.call.commands()
    down = [json.loads(line) async for line in _until_quiet(lines)]
    assert [x for x in down if x.get("t") == "notice"] == [{"t": "notice", "code": "google_limit" if limit else "google_failed"}]
    assert not any("voice" in f["type"] for f in seen)          # the iPhone reads these frames and has no call
    run_registry.detach_sink(CHAT, seen.append)


async def test_a_sentence_that_breaks_off_is_said_again_by_the_system_voice(phone, wdb, at_google):
    await choose(wdb)
    half = {"event_type": "step.delta", "delta": {"type": "audio", "data": PCM}}
    at_google.answer = lambda _r: httpx.Response(200, text=f'data: {json.dumps(half)}\n\ndata: {{"event_type": "error"}}\n\n')
    phone.turn()
    phone.text("一。")
    assert await phone.got() == [(1, 1, "♪"), (1, 2, label("voice_changed")), (1, 3, "一。")]


async def test_a_stop_ends_the_requests_and_no_later_sentence_is_asked_for(phone, wdb, at_google):
    await choose(wdb)
    phone.turn()
    phone.text("".join(f"第{i}句。" for i in range(1, 10)))
    await phone.got(calls.AHEAD)
    assert len(at_google.asked) == calls.AHEAD                  # not the whole reply before he has heard any of it
    phone.call.heard({"t": "speaking", "n": 1, "s": 2})
    await phone.got(2)
    assert len(at_google.asked) == calls.AHEAD + 2
    phone.stopped(1, 2, 1)
    phone.text("第十句。")
    assert await phone.got() == [] and len(at_google.asked) == calls.AHEAD + 2


@pytest.mark.parametrize("cards", [1, 4, 5, 6, 12])
async def test_lines_that_were_taken_back_hold_up_no_later_sentence(phone, cards):
    from server.services import desktop_status
    phone.turn()
    phone.text("第一句。")
    phone.frame("tool_call")
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})
    for _ in range(cards):
        with desktop_status.awaiting_approval(CHAT):
            await phone.got()
    phone.step()
    phone.text("第二句。第三句。第四句。第五句。第六句。")
    said = [text for *_, text in filter(lambda c: len(c) == 3, await phone.got())]
    assert said == ["第二句。", "第三句。", "第四句。", "第五句。"]                     # four ahead, as ever


async def test_a_line_taken_back_lets_the_next_sentence_be_made_at_once(phone):
    from server.services import desktop_status
    phone.turn()
    phone.text("第一句。")
    phone.frame("tool_call")
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})
    with desktop_status.awaiting_approval(CHAT):
        phone.step()
        phone.text("第二句。第三句。第四句。第五句。")
        assert (await phone.got())[-1] == (3, 3, "第四句。")
    assert (3, 4, "第五句。") in await phone.got()


@pytest.mark.parametrize("gap", [1, 7])
async def test_no_gap_in_the_numbers_silences_the_call(phone, monkeypatch, gap):
    monkeypatch.setattr(calls, "_PATIENCE_S", 0.3)
    phone.turn()
    phone.call.i = calls.AHEAD + gap
    phone.text("第一句。第二句。")
    came = [(await asyncio.wait_for(phone.call.out.get(), 5), asyncio.get_running_loop().time()) for _ in range(2)]
    assert [command["text"] for command, _ in came] == ["第一句。", "第二句。"]
    assert came[1][1] - came[0][1] > 0.2                       # one more each time, not all that wait


async def test_without_word_of_what_is_heard_one_more_sentence_is_made_each_time(phone, wdb, at_google, monkeypatch):
    await choose(wdb)
    loop, later = asyncio.get_running_loop(), 0
    real = loop.time
    monkeypatch.setattr(loop, "time", lambda: real() + later)        # the test moves the clock; no real time is waited
    monkeypatch.setattr(calls, "_PATIENCE_S", 1000)
    phone.turn()
    phone.text("".join(f"第{i}句。" for i in range(1, 30)))
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})
    await phone.got()
    assert len(at_google.asked) in (calls.AHEAD, calls.AHEAD + 1)
    first = len(at_google.asked)
    for more in (1, 2, 3):
        later += 1000
        await phone.got(1)
        assert len(at_google.asked) == first + more


SOUND = f'data: {json.dumps({"event_type": "step.delta", "delta": {"type": "audio", "data": PCM}})}'


@pytest.mark.parametrize("first,then,longest", [(": ping", ": ping", 30), (SOUND, ": ping", 30), (SOUND, SOUND, 0.4)])
async def test_a_sentence_google_never_ends_is_given_up(phone, wdb, at_google, monkeypatch, first, then, longest):
    await choose(wdb)

    class Endless(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield f"{first}\n\n".encode()
            while True:
                yield f"{then}\n\n".encode()
                await asyncio.sleep(0.01)
    at_google.answer = lambda _r: httpx.Response(200, stream=Endless())
    monkeypatch.setattr(calls, "_SILENT_S", 0.2)
    monkeypatch.setattr(calls, "_LONGEST_S", longest)
    phone.turn()
    phone.text("一。")
    assert [x[2] for x in await phone.got() if len(x) == 3][-1] == "一。" and phone.call.failed


async def test_the_end_of_the_call_ends_its_open_requests(phone, wdb, at_google):
    await choose(wdb)
    ended = []

    async def answer(_request):
        try:
            await kept_back(asyncio.sleep(30))
        finally:
            ended.append(1)
    at_google.answer = answer
    phone.turn()
    phone.text("一。二。")
    await phone.got()
    await hung_up(phone.call)
    assert len(at_google.asked) == 2 == len(ended)


async def test_a_draft_that_had_not_gone_down_yet_does_not(phone):
    phone.turn()
    phone.text("错的。")
    await phone.settled()
    assert phone.call.out.qsize() == 1                          # made, and the shell has not fetched it
    phone.frame("stream_restart", label=label("stream_correction"), keep="")
    phone.text("对的。")
    assert await phone.got() == [("stop", 1), (2, 1, "对的。")]


async def test_what_google_spoke_goes_into_the_usage(phone, wdb, at_google):
    from sqlalchemy import select
    await choose(wdb)
    phone.turn()
    phone.text("一。")
    await phone.got()
    async with wdb() as db:
        rows = (await db.scalars(select(UsageLedger))).all()
    assert [(r.scope, r.conversation_id, r.provider, r.model, r.tokens_out) for r in rows] == \
        [("voice", CHAT, "gemini", google.MODEL, 5)]            # 0.2 seconds of sound


# ── the shell's two addresses ────────────────────────────────────────────────

async def test_the_addresses_refuse_who_has_no_token(monkeypatch):
    from tests.server.test_auth import _make_client
    for token, sent, want in (("secret123", {}, 401), ("secret123", {"Authorization": "Bearer other"}, 401)):
        async with _make_client(monkeypatch, token) as asks:
            answers = [await asks.post("/api/v1/voice/heard?call=nobody", json={"t": "quiet"}, headers=sent),
                       await asks.get("/api/v1/voice/options", headers=sent),
                       await asks.post("/api/v1/voice/line", json={"conversation": "c", "line": "goodbye"}, headers=sent),
                       await asyncio.wait_for(asks.get("/api/v1/voice/call?conversation=c&call=x", headers=sent), 5)]
        assert [a.status_code for a in answers] == [want] * 4
    assert calls.find("x") is None


async def test_the_addresses_need_a_call(client):
    assert (await client.post("/api/v1/voice/heard?call=nobody", json={"t": "quiet"})).status_code == 404
    assert (await client.get("/api/v1/voice/call?conversation=&call=x")).status_code == 422


async def test_the_lines_go_down_as_json_and_the_calls_end_with_the_connection(wdb):
    from server.api import voice as api
    reply = await api.call(conversation=CHAT, call="call-9", lang="zh-CN")
    lines = reply.body_iterator
    phone = Phone(calls.find("call-9"))
    phone.turn()
    phone.text("一。")
    hello = label("voice_hello")
    got = [line async for line in _until_quiet(lines)]
    assert all(line.endswith("\n") for line in got)
    assert [json.loads(line) for line in got] == [
        {"t": "words", "n": 1, "s": 1, "text": hello}, {"c": "say", "n": 1, "s": 1, "text": hello, "lang": "zh-CN"},
        {"c": "end", "n": 1},
        {"t": "words", "n": 2, "s": 1, "text": "一。"}, {"c": "say", "n": 2, "s": 1, "text": "一。", "lang": "zh-CN"}]
    await api.heard(call="call-9", line={"t": "ended"})
    assert calls.find("call-9") is None
    with pytest.raises(StopAsyncIteration):
        while True:
            await anext(lines)


async def _until_quiet(lines):
    """What comes down until nothing more does, without the signs of life: one a second, and the first after the call has nothing
    under way is the end."""
    signs = 0
    async for line in lines:
        if line.strip():
            yield line
        elif (call := calls._call) is None or not under_way(call) and call.out.empty():
            return
        else:
            signs += 1
            assert signs < 30, f"the call still has {under_way(call)} under way"


async def test_the_window_gets_the_words_of_a_sentence_once_and_before_its_sound(wdb, at_google):
    """The shell gives what has a "t" to the window and the rest to the helper; so the start of a line counts."""
    from server.api import voice as api
    await choose(wdb)
    lines = (await api.call(conversation=CHAT, call="call-9", lang="en-US")).body_iterator
    got = [line async for line in _until_quiet(lines)]
    assert [line[:6] for line in got] == ['{"t": ', *['{"c": '] * (len(got) - 1)]
    assert json.loads(got[0])["text"] == runtime_messages.render("voice_hello", "en")
    assert len(got) > 3 and not any("text" in json.loads(line) for line in got[1:])
    calls.find("call-9").close()


async def test_the_window_is_told_which_sentence_says_that_something_is_only_on_the_screen(wdb):
    from server.api import voice as api
    lines = (await api.call(conversation=CHAT, call="call-9", lang="zh-CN")).body_iterator
    phone = Phone(calls.find("call-9"))
    phone.turn()
    phone.text(f"给你。\n\n{KEY}\n\n收好。")
    phone.frame("stream_end")
    got = [json.loads(line) async for line in _until_quiet(lines)]
    words = [line for line in got if line.get("t") == "words"][1:]
    assert [(w["text"], w.get("screen")) for w in words] == [
        ("给你。", None), (runtime_messages.render("voice_on_screen", "zh"), "held"), ("收好。", None)]
    assert not any("screen" in line for line in got if "c" in line)      # the helper's lines have no such word
    phone.call.close()


async def test_the_window_is_told_when_only_code_is_left_out(wdb):
    from server.api import voice as api
    lines = (await api.call(conversation=CHAT, call="call-9", lang="zh-CN")).body_iterator
    phone = Phone(calls.find("call-9"))
    phone.turn()
    phone.text("```\nx = 1\n```")
    phone.frame("stream_end")
    got = [json.loads(line) async for line in _until_quiet(lines)]
    assert [line["screen"] for line in got if line.get("t") == "words" and "screen" in line] == ["code"]
    phone.call.close()


@pytest.mark.parametrize("line", ["still_there", "hanging_up", "cant_hear", "goodbye"])
async def test_the_window_can_have_a_fixed_line_said_and_no_other(client, phone, line):
    assert (await client.post("/api/v1/voice/line", json={"conversation": CHAT, "line": line})).status_code == 200
    said = [x[2] for x in await phone.got() if len(x) == 3]
    assert "".join(said) == label(f"voice_{line}")
    assert (await client.post("/api/v1/voice/line", json={"conversation": CHAT, "line": "waiting"})).status_code == 422
    assert (await client.post("/api/v1/voice/line", json={"conversation": "other", "line": "goodbye"})).status_code == 404


async def test_the_call_ends_when_the_connection_drops(wdb):
    from server.api import voice as api
    reply = await api.call(conversation=CHAT, call="call-9", lang="zh-CN")
    async for _ in _until_quiet(reply.body_iterator):
        pass
    current, waiting = calls.find("call-9"), asyncio.create_task(anext(reply.body_iterator))
    await asyncio.sleep(0.05)
    waiting.cancel()                                            # how the server ends an answer nobody takes any more
    await asyncio.gather(waiting, return_exceptions=True)
    assert current.over and calls.find("call-9") is None


async def test_settings_get_the_choice_that_holds(client, wdb):
    from server.api import voice as api
    await choose(wdb, config=1)
    async with wdb() as db:
        assert (await api.options(db))["chosen"] == 1
        (await db.get(ProviderConfig, 1)).base_url = "https://proxy.example/v1beta"
        assert (await api.options(db))["chosen"] is None


async def _kept(wdb) -> list:
    if calls._keeping:
        await asyncio.wait(set(calls._keeping))
    async with wdb() as db:
        return [(e.conversation_id, e.kind, e.ref, e.summary) for e in (await db.execute(select(ConversationEvent))).scalars()]


async def test_what_the_second_ear_cost_is_kept_with_the_conversation_as_numbers_only(phone, wdb):
    for line in ({"ms": 120, "took": 310}, {"ms": 2550}, {"ms": "what he said", "took": "words", "text": "words"}):
        phone.call.heard({"t": "waited", **line})
    assert await _kept(wdb) == []
    phone.call.heard({"t": "ended"})
    phone.call.close()
    assert await _kept(wdb) == [(CHAT, "call", {"second_ear": [[120, 310], [2550, None], [None, None]]}, "")]


async def test_a_call_without_a_second_ear_keeps_nothing(phone, wdb):
    phone.call.heard({"t": "ended"})
    assert await _kept(wdb) == []


@pytest.mark.parametrize("begun_ago, dropped", [(None, True), (0.2, True), (5.0, False)])
async def test_an_answer_to_the_first_half_of_what_he_said_is_not_spoken(phone, begun_ago, dropped):
    phone.turn()
    phone.text("That is the answer to the first half.")
    await phone.got()
    if begun_ago is not None:
        phone.call.heard({"t": "speaking", "n": 1, "s": 1})
        phone.call.began[1] -= begun_ago
    phone.call.heard({"t": "waited", "ms": 300, "took": 200})
    assert (await phone.got() == ["stop"]) is dropped
    assert ("stopped your spoken reply" in "".join(phone.call.step(1))) is dropped


async def test_a_settled_sentence_of_his_stops_nothing_when_nothing_was_to_be_said(phone):
    phone.turn()
    phone.call.heard({"t": "waited", "ms": 300, "took": 200})
    phone.text("This is the answer to all of it.")
    phone.frame("stream_end")
    assert [text for *_, text in await phone.got()][:1] == ["This is the answer to all of it."]
