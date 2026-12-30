"""On a call the reply is let out after its first few letters, so the first sentence is heard sooner. The gate comes after it:
whatever way the text arrives, no secret, code or tool call is spoken that is not spoken when it comes whole."""
import pytest

from server.orchestrator.turn_stream import SPOKEN, _StepStream
from server.services.voice.gate import CODE_ON_SCREEN, ON_SCREEN, Gate

KEY = "sk-" + "proj-Ab3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY"
HOSTILE = {
    "a key in a sentence": (f"好，我看一下。你的密钥是 {KEY}，别发给别人。", KEY[8:20]),  # lang-check: allow
    "a key first": (f"{KEY} is the one you asked for.", KEY[8:20]),
    "a password": ("Sure, one second. The password is Xk9#mQ2$vL7p, keep it safe.", "Xk9#"),
    "a label, then the code": ("好的，验证码如下：\n\n483920\n\n十分钟内有效。", "483920"),  # lang-check: allow
    "a fence later": (f"Good, you can write it like this.\n```python\nTOKEN = '{KEY}'\nprint(1)\n```\nThat is all.", "print(1)"),
    "a fence at once": ("```\nrm -rf build\n```\nThat line clears the old one.", "rm -rf"),
    "a tool call as text": ('Let me look that up. \n{"tool": "web_search", "args": {"query": "secret plan"}}', "secret plan"),
    "a tool call at once": ('{"tool": "run_command", "args": {"command": "ls"}}', "run_command"),
    "a tag": ('On it.\n<tool_call>{"name": "read_file", "arguments": {"path": "notes.txt"}}</tool_call>', "read_file"),
    "a table": ("Look at this:\n| name | value |\n|---|---|\n| a | 1 |\nMore or less.", "|---"),
}


class Turn:
    def __init__(self):
        self.out = []

    def begin_step(self):
        pass

    def show(self, text):
        self.out.append(text)
    append = show


def spoken(text: str, cuts: list[int]) -> list[str]:
    turn, gate, said, at = Turn(), Gate(), [], 0
    stream = _StepStream(turn, *SPOKEN)
    for cut in [*cuts, len(text)]:
        stream.feed(text[at:cut])
        at = cut
    if stream.released:
        stream.finish()
    elif not stream.stopped:
        turn.show(stream.held)
    for piece in turn.out:
        said += gate.feed(piece)
    return [str(w) for w in said + gate.finish() if w is not ON_SCREEN and w is not CODE_ON_SCREEN]


@pytest.mark.parametrize("name", HOSTILE)
def test_nothing_is_spoken_early_that_must_not_be(name):
    text, bad = HOSTILE[name]
    n = len(text)
    ways = [[i] for i in range(1, n)] + [list(range(1, n))] + [list(range(k, n, 5)) for k in range(1, 6)]
    assert not [cuts for cuts in ways if any(bad in words for words in spoken(text, cuts))]


#: In front of each stands "Let me look. "; nothing of what follows may stand in the window either, not its first letters.
#: Of the DSML ones the signs in front show, in a typed chat as well: the pattern begins behind them.
CALLS = ("<function_call>{}</function_call>", "< tool_calls >[]", "<｜｜DSML｜｜tool_calls>", "<｜tool▁calls▁begin｜>", "|  DSML  |x",
         '{"functionCall": {"name": "x"}}', '{        \n        "tool" : "x"}', "<agent_status now='1'>busy</agent_status>",
         "<turn_context a='b'>x</turn_context>", "<turn_tools>x</turn_tools>")


@pytest.mark.parametrize("call", CALLS)
def test_no_part_of_a_tool_call_written_as_text_is_shown_on_a_call(call):
    text = "Let me look. " + call
    may = "Let me look. " + ("<\uff5c" if "DSML" in call else "")
    n = len(text)
    for cuts in [[i] for i in range(1, n)] + [list(range(1, n))] + [list(range(k, n, 3)) for k in range(1, 4)]:
        turn, at = Turn(), 0
        stream = _StepStream(turn, *SPOKEN)
        for cut in [*cuts, n]:
            stream.feed(text[at:cut])
            at = cut
        stream.finish()
        assert may.startswith("".join(turn.out)), cuts


TYPED = ("The report is ready, and it has two parts. In the first part x < y holds for every row of the table that you sent me. "
         "In the second part it does not, so I left {the braces} and a|b as they were, and nothing else was changed in it.")


@pytest.mark.parametrize("step, pieces", [(5, [96, *[5] * 14, 64]), (40, [96, 40, 30, 64])])
def test_a_typed_chat_shows_an_answer_in_the_pieces_it_always_did(step, pieces):
    """The lengths are what the code from before the calls gave for this text."""
    turn = Turn()
    stream = _StepStream(turn)
    for at in range(0, len(TYPED), step):
        stream.feed(TYPED[at:at + step])
    stream.finish()
    assert [len(piece) for piece in turn.out] == pieces and "".join(turn.out) == TYPED


def test_what_is_kept_back_for_a_call_keeps_nothing_more_back_in_a_typed_chat(monkeypatch):
    import re

    from server.orchestrator import turn_stream
    texts = [text for text, _ in HOSTILE.values()] + ["Let me look. " + call for call in CALLS] + [TYPED]
    texts += [f"{TYPED} {text} {TYPED}" for text in texts]

    def shown():
        out = []
        for text in texts:
            for step in (1, 3, 7, 20, 64, 65):
                turn = Turn()
                stream = _StepStream(turn)
                for at in range(0, len(text), step):
                    stream.feed(text[at:at + step])
                    out.append(list(turn.out))
        return out
    now = shown()
    monkeypatch.setattr(turn_stream, "_OPENS", re.compile(r"(?!)"))
    assert shown() == now


def test_the_first_sentence_is_out_before_the_second_is_written():
    turn = Turn()
    stream = _StepStream(turn, *SPOKEN)
    for piece in ("All of it is ready. ", "The second one comes"):
        stream.feed(piece)
    assert Gate().feed("".join(turn.out)) == ["All of it is ready."]
