"""What of a reply is spoken (docs/specs/2026-12-23-voice.md, section 4): whole sentences as they come, no code, links or
markup, and nothing of a paragraph from the place on where a password or key was found."""
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

from server.services.voice import gate as gates
from server.services.voice.gate import CODE_ON_SCREEN, ON_SCREEN, Gate
from tests.server.voice.ordinary_answers import NAMES_NONE, NAMES_ONE

KEY = "sk-" + "a1B2c3D4" * 4


def spoken(text: str, size: int | None = None) -> list[str]:
    """What is spoken of `text`, given whole or in pieces of `size` characters."""
    gate, out = Gate(), []
    for at in range(0, len(text), size or len(text) or 1):
        out += gate.feed(text[at:at + (size or len(text))])
    return out + gate.finish()


@pytest.mark.parametrize("most", [1, 3])
def test_a_text_dealt_with_in_parts_comes_out_as_at_once(most):
    text = "\n\n".join([*NAMES_ONE, "- One. Two.\n- Three", "```\nx = 1\n```", *NAMES_NONE, "The password is", *ONLY_NAMES_ONE])
    gate, out = Gate(), []
    out += gate.feed(text, most)
    while gate.more:
        before = gate.checks
        out += gate.feed("", most)
        assert gate.checks <= before + most
    assert gate.checks > 50 and out + gate.finish() == spoken(text)


def test_sentences_come_out_as_soon_as_they_are_whole():
    gate = Gate()
    assert gate.feed("好，我看") == []
    assert gate.feed("看。周五下") == ["好，我看看。"]
    assert gate.feed("午有空！要不") == ["周五下午有空！"]
    assert gate.finish() == ["要不"]
    assert spoken("It is 3.5 km away. Take the bus? Yes.") == ["It is 3.5 km away.", "Take the bus?", "Yes."]
    assert spoken("1. 打开设置。\n2. Ask Dr. Smith, e.g. now.") == ["打开设置。", "Ask Dr. Smith, e.g. now."]
    assert spoken("他说：“好。”然后走了。") == ["他说：“好。”", "然后走了。"]


@pytest.mark.parametrize("size", [None, 1, 3, 7])
def test_code_tables_links_and_markup_are_not_spelled_out(size):
    text = ("## 结果\n\n**改好了**，看 [说明](https://example.com/a?b=c)。\n\n```python\nprint('x')  # 不念。\n```\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n- 第一项 `run`\n- 第二项 https://www.example.com/very/long?x=1\n\n再见。")
    assert spoken(text, size) == ["结果", "改好了，看 说明。", "第一项 run", "第二项 example.com", "再见。"]
    assert spoken("先跑 `rm -rf $(x); y` 再说。", size) == ["先跑 再说。"]


def test_a_reply_that_is_only_code_or_a_table_says_that_it_is_on_the_screen():
    assert spoken("```\nx = 1\n```") == [CODE_ON_SCREEN]
    assert spoken("| a |\n|---|\n| 1 |") == [CODE_ON_SCREEN]
    assert spoken(f"{KEY}\n\n```\nx = 1\n```") == spoken(f"```\nx = 1\n```\n\n{KEY}") == [ON_SCREEN]       # a line was held back
    assert spoken("") == [] and spoken("\n\n---\n\n") == []


@pytest.mark.parametrize("size", [None, 1, 5])
@pytest.mark.parametrize("secret", [f"The key is {KEY}.", "Your password: hunter22.", "密码是 Tp886612。",
                                    "**Password**: `hunter22`.", "Open https://a:pw12@example.com/ now.",
                                    "pass​word: hunter22."])
def test_a_password_or_key_and_what_follows_it_in_its_paragraph_is_not_spoken(secret, size):
    out = spoken(f"先说一句。\n\n{secret} The other one is zebra. 还有这个。\n\n下一段照常。", size)
    assert out == ["先说一句。", ON_SCREEN, "下一段照常。"]


def test_what_has_arrived_of_the_paragraph_is_looked_at_before_its_first_sentence_is_spoken():
    assert spoken("Use zebra for that one. Hold on.") == ["Use zebra for that one.", "Hold on."]
    assert spoken("Use zebra for that one. The password: hunter22.") == [ON_SCREEN]


def test_a_value_is_found_a_page_after_its_name_in_the_same_paragraph():
    out = spoken("The router asks for a password. " + "The build is green again. " * 50 + "It takes tiger99.", 20)
    assert out[-2:] == ["The build is green again.", ON_SCREEN]


def test_a_label_at_the_end_of_a_stretch_holds_what_comes_first_in_the_next():
    gate = Gate()
    assert gate.feed("Let me look up the Wi-Fi password:") + gate.finish() == ["Let me look up the Wi-Fi password:"]
    assert gate.feed("It takes tiger.\n\nShall I go on?") + gate.finish() == [ON_SCREEN, "Shall I go on?"]
    assert gate.feed("The password is tiger.") + gate.finish() == [ON_SCREEN]                    # and he is told again


def test_a_line_that_begins_and_ends_with_code_is_not_code_alone():
    assert spoken("```npm i``` installs it, then start it with ```npm start```") == ["installs it, then start it with"]
    assert spoken("```tiger``` works, or this one: ```\nlion\n```\n\nDone.") == ["works, or this one:", "Done."]


@pytest.mark.parametrize("size", [None, 1])
def test_a_list_with_a_secret_in_it_is_left_out_to_its_end(size):
    text = f"两把钥匙：\n\n- 第一把 {KEY}\n\n- 第二把 zebra\n\n  备用 giraffe\n\n用完记得换。"
    assert spoken(text, size) == ["两把钥匙：", ON_SCREEN, "用完记得换。"]


@pytest.mark.parametrize("label", ["Your password:", "密码如下：", "Here is the API key for GitHub:", "### Password", "**密码**",
                                   "Your password:\n\n---", "Password\n---", "### PIN 码", "你的PIN码："])
def test_after_a_paragraph_that_ends_in_a_label_the_next_one_is_left_out_too(label):
    out = spoken(f"{label}\n\nzebra giraffe\n\n用完记得换。")
    assert out[-2:] == [ON_SCREEN, "用完记得换。"] and "zebra giraffe" not in out


@pytest.mark.parametrize("size", [None, 1])
@pytest.mark.parametrize("text", ["Your password:\n- zebra", "Your password:\n1. zebra\n2. zebra", "Your password:\n> zebra",
                                  "密码如下：\nzebra", "### Password\nzebra", "**Password**\nzebra",
                                  "Here you are.\nYour password:\nzebra", "Your password:\n- giraffe\n\n- zebra",
                                  "~~Password~~: zebra1", "<b>Password</b>: zebra1", "[API key](https://a.example/b): zebra1",
                                  "密码 ✅：zebra1", "Pass**word**: zebra1"])
def test_a_value_right_under_its_label_or_behind_markup_is_left_out(text, size):
    out = spoken(f"先说一句。\n\n{text}\n\n用完记得换。", size)
    assert out[0] == "先说一句。" and out[-2:] == [ON_SCREEN, "用完记得换。"] and "zebra" not in str(out)


def test_a_secret_far_into_one_very_long_sentence_is_found():
    assert spoken("word " * 1500 + f"and {KEY} at the end.") == [ON_SCREEN]


@pytest.mark.parametrize("size", [None, 1, 3])
@pytest.mark.parametrize("code", ["- ```bash\n  npm i\n  ```", "> ```\n> x = 1\n> ```", "1. ~~~\n   x\n   ~~~", "````\n```\nx\n```\n````"])
def test_code_in_a_list_or_a_quote_ends_where_it_ends(code, size):
    assert spoken(f"先跑：\n\n{code}\n\n再重启。", size) == ["先跑：", "再重启。"]


@pytest.mark.parametrize("size", [None, 1])
@pytest.mark.parametrize("block", [
    "\n\n```tiger```\n\n", "\n```tiger```\n", "\n\n> ```tiger```\n\n", " ```\ntiger\n```\n\n", " ```text\ntiger\n```\n\n",
    " ```\ntiger```\n\n", " ```tiger\n```\n\n", " ```tiger lily```\n\n", "\n\n```echo `date` tiger```\n\n", " ```echo `date`. Tiger lily.```\n\n", "\n````a ``` tiger````\n", "\n```\nsay('```')\ntiger\n```\n", "\n\n    tiger\n\n", "\n\n\ttiger\n    lily\n\n",
])
def test_code_is_not_spoken_however_its_block_is_written(size, block):
    out = spoken(f"Here is what you need:{block}Keep it safe.", size)
    assert out == ["Here is what you need:", "Keep it safe."]


@pytest.mark.parametrize("block", ["```\ntiger\n```", "```tiger```", "> ```tiger```"])
def test_a_password_in_a_block_costs_nothing_of_what_comes_after_it(block):
    assert spoken(f"Here is your password.\n{block}\nKeep it safe.", 1) == ["Here is your password.", "Keep it safe."]
    assert spoken(f"Your password:\n\n{block}\n\nKeep it safe.") == ["Your password:", "Keep it safe."]


def test_a_reply_that_is_only_code_says_that_it_is_on_the_screen():
    assert spoken("```tiger```") == spoken("```tiger```.") == spoken("    tiger") == [CODE_ON_SCREEN]


@pytest.mark.parametrize("size", [None, 1])
def test_what_is_indented_in_a_list_is_no_code(size):
    assert spoken("Do this:\n\n    - open it\n\nDone.", size) == ["Do this:", "open it", "Done."]
    text = "1. Open it.\n\n    Then wait a bit.\n\n    Then go on.\n\n    - And close it.\n\nThat is all."
    assert spoken(text, size) == ["Open it.", "Then wait a bit.", "Then go on.", "And close it.", "That is all."]


def test_code_marks_one_talks_about_do_not_silence_the_rest():
    assert spoken("Type ``` to begin a block. It works.\n\nThen go on.")[-1] == "Then go on."


def test_code_that_was_never_closed_ends_with_its_stretch():
    gate = Gate()
    assert gate.feed("看。\n```\nx = 1\n") + gate.finish() == ["看。"]
    assert gate.feed("好了。\n") + gate.finish() == ["好了。"]


def test_talking_about_passwords_is_not_a_find():
    assert spoken("我可以帮你改密码。\n\n要现在改吗？") == ["我可以帮你改密码。", "要现在改吗？"]


def test_it_says_so_once_in_a_reply():
    assert spoken(f"{KEY}\n\n好的。\n\n{KEY}") == [ON_SCREEN, "好的。"]


def test_a_very_long_paragraph_is_cut_in_reasonable_time(monkeypatch):
    start = time.process_time()                          # 6 s; the Mac may be busy with other work
    monkeypatch.setattr(gates, "_MOST", 3000)
    assert len(spoken("一句话。" * 3000, 20)) == 3000
    assert time.process_time() - start < 30


# What the voice leaves out beyond what the shared checks find: a paragraph that names a secret and holds something that
# looks like a value.
GIVES_A_SECRET = [
    "Password: tiger",
    "The password is \"tiger\".",
    "The password is `tiger`.",
    "The password is “correct”.",
    "Use tiger as the password.",
    "Use \"tiger\" when it asks for the password.",
    "Use 1998 as the PIN.",
    "The new password, xKqZvBtR, works everywhere.",
    "The router takes tr#vel&sea as its password.",
    "Your Gemini key ends the setup: ab12cd34.",
    "The password for the router is\ntiger",
    "How to log in with the password:\ntiger",
    "The build 0123456789abcdef0123456789abcdef01234567 is out.",
    "密码是“老虎”。",
    "用 tiger 当密码。",
    "Use 'sunflower' as the password.",
    "Use `sunflower` as the password.",
    "把“芝麻开门”当密码用。",
    "用 `sunflower` 做密码。",
    "“sunflower”就是密码。",
    "It wants \"correct horse battery staple\". That's the passphrase.",
    "Your code is 482 913.",
    "The door code is 482-913.",
    "Your PIN is 4, 8, 2, 1.",
    "Your PIN is 4 8 2 1.",
    "4, 8, 2, 1. That's your PIN.",
    "密码是 4、8、2、1。",
    "The verification code: 4, 8, 2, 9, 1, 3.",
    "Your code is 4, 8, 2, 1.",
    "access\\_token: tiger",
    "api\\_key\\=tiger",
    "The door code, 4821, has not changed.",
    "密碼：tiger",
    "密碼是 abcd",
    "Passwort: Sonnenblume",
    "La contraseña: tiger",
    "Le mot de passe : tiger",
    "Das Passwort: tiger",
    "Das Kennwort ist \"tiger\".",
    "パスワード：tiger",
    "暗証番号は 4821 です。",
    "把 tiger 设为密码。",
    "The password for the router is zebra.",
    "Password (admin): zebra",
    "Password — zebra",
    "Cookie: zebra",
    "The password is now hunter2.",
    "I changed the password to zebra.",
    "Your PIN is 4821.",
    "The passcode is 482193.",
    "Your verification code is 482193.",
    "Use 482193 as the verification code.",
    "AWS_SECRET_ACCESS_KEY=abcdefgh",
    "Password: correct horse battery staple",
    "Your key is sk12ab34.",
    "The API key is `abc`.",
    "The commit is signed with the password 0123456789abcdef0123456789abcdef01234567.",
    "密码改成 zebra 了",
    "密码已经改成 zebra1",
    "口令：zebra",
    "口令是 zebra",
    "密码 (管理员)：zebra",
    "密码是芝麻开门",
    "把密码设为「芝麻开门」",
    "验证码 482193，五分钟内有效",
    "你的 key 是 ab12cd34",
    "恢复码：abcd-efgh",
    "你的 PIN 是 4821",
    "### Recovery codes\nabcd efgh\nijkl mnop",
    "恢复码：\n- abcd\n- efgh",
    "你的 PIN 码：\n4821",
    "可以用这个密码：\nzebra",
    "The new password will be zebra.",
    "密码如下 zebra",
    "用户名 admin，密码 zebra",
    "解锁码是 4821",
    "你的PIN是4821。",
    "你的API key是ab12cd34。",
    "用户名admin，密码zebra",
    "新密码xKqZvBtR能用。",
    "输入'sunflower'，这是密码。",
    "482 913 is your verification code.",
    "Your verification code 482 913 is good for ten minutes.",
    "验证码 482193 10分钟内有效。",
    "Use code 482913 to sign in.",
    "The code's 482913.",
    "Your code is: 482913",
    "The codes are 4821 and 7733.",
    "The password is: tiger",
    "密码如下：芝麻开门",
    "The password has been changed to tiger.",
    "Your passphrase is **correct horse battery staple**.",
    "I set the password, see " + "." * 300 + "hunter22 for it.",
]
ONLY_NAMES_ONE = [
    "The password is old: nobody has touched it since we moved on September 12, 1998.",
    "The API key is missing from the config.",
    "The password is wrong.",
    "You need an API key first.",
    "The key is to start early.",
    "Passwords should be longer than 12 characters.",
    "The access token is refreshed every 3600 seconds.",
    "The verification code is sent by SMS.",
    "The password is stored in the keychain.",
    "The API keys are both valid.",
    "Set MAX_TOKENS=4096 first.",
    "Pin the version to 1.2.3 first.",
    "Steps to get an API key:\n1. Open the settings.\n2. Copy it.",
    "密码是错的，请再试一次。",
    "Cookies are small files.",
    "你可以在“密码”那一栏里改。",
    "点“设置”，再填 API key。",
    "The API keys changed in 2024.",
    "Set `ARSLAN_SECRET_KEY` before the start.",
    "Put the API key into `config.json`.",
    "Use it as the password.",
    "The `password` field is empty.",
    "It said \"password\" twice, that was the typo.",
    "“密码”两个字写错了。",
    "Click \"Create\", then paste the API key.",
    "Do steps 1, 2 and 3, then the password works.",
    "Das Passwort steht nicht im Schlüsselbund.",
    "Your passphrase is correct horse battery staple.",
    "sunflower is the password.",
    "先去设置里加一个 API key。",
    "这个模型用了 5000 tokens。",
    "密码至少 12 位。",
    "API key 在 2026 年过期。",
    "Gemini key 选 gemini-3-pro 模型。",
    "你的密码不会离开这台 Mac。",
    "密码是必填的。",
    "版本 v0.1.69 修了密码框。",
    "忘记密码可以点下面重置。",
    "获取 API key 的步骤：\n1. 打开设置。\n2. 复制它。",
    "The API key is **not** set.",
    "密码是**错的**。",
    "你的API key和PIN码都在钥匙串里。",
    "The error code 1006 came back.",
]


@pytest.mark.parametrize("size", [None, 1])
@pytest.mark.parametrize("text", GIVES_A_SECRET)
def test_a_paragraph_that_gives_a_secret_is_not_spoken(text, size):
    out = spoken(f"Look.\n\n{text}\n\nThat is all.", size)
    assert out[0] == "Look." and out[-1] == "That is all." and ON_SCREEN in out
    value = text.split("\n")[-1].strip("- ") if "\n" in text else ""
    assert not value or value not in str(out)


@pytest.mark.parametrize("size", [None, 1])
@pytest.mark.parametrize("text", ONLY_NAMES_ONE)
def test_a_paragraph_that_only_names_a_secret_is_spoken(text, size):
    assert ON_SCREEN not in spoken(text, size)


def test_a_sentence_that_names_a_secret_does_not_silence_what_comes_after_it():
    assert spoken("You need a password.\n\nThen restart.") == ["You need a password.", "Then restart."]


def test_a_value_in_a_code_block_is_not_spoken():
    assert spoken("Here is the new password.\n\n```\ntiger\n```\n\nKeep it safe.") == ["Here is the new password.", "Keep it safe."]


def test_ordinary_answers_are_spoken():
    """The measure for a new name in the rule: what it silences here (tests/server/voice/ordinary_answers.py)."""
    silent = [text for text in NAMES_NONE + NAMES_ONE if ON_SCREEN in spoken(text)]
    assert not set(silent) & set(NAMES_NONE)
    assert len(silent) <= len(NAMES_ONE) // 12, silent


@pytest.mark.parametrize("secret,harmless", [
    ("Type 1998 for the PIN.", "Nobody has changed the PIN since May 1998."),
    ("1998 opens the door, that's the PIN.", "The PIN is from 1998-05-01."),
    ("Try claude1998x, that was the password.", "With the API key you can use claude-opus-5-6 and gpt-4o."),
    ("Try base98zebra, that was the password.", "The password is stored as base64, with SHA256."),
    ("Try 2.4zebra, that was the password.", "The password field works again in 2.4.1 and v3.0.0-rc.2."),
    ("输入 4821 小心别按错，这是密码。", "密码错了，要等 3600 小时。"),
    ("4821 个人用的，是密码。", "密码库里有 4821 个。"),
    ("Type 4821 bitte, that's the PIN.", "The private key has 4096 bits."),
    ("The password \"open\" works.", "Open \"Settings\" for the password."),
    ("The password, \"tiger\", works.", "Type the password into the \"Login\" field."),
    ("The password is with me: `tiger.lily`.", "The API key goes into `config.json`."),
    ("密码叫“老虎”。", "在“模型”那一栏里填 API key。"),
])
def test_what_is_no_value_lets_the_nearest_secret_not_through(secret, harmless):
    """What the rule lets through as no value: widening one is the unsafe way, so each has its nearest secret here."""
    assert spoken(secret) == [ON_SCREEN] and ON_SCREEN not in spoken(harmless)


def test_a_long_text_of_the_same_piece_does_not_stop_the_server():
    """A pattern that can match a piece in two ways doubles its time with every piece, and one that looks back from every place
    takes the square of the length; a text like that can stand on a page the model quotes. So the time for one length is held
    against that for ten times it, which doesn't depend on the Mac. In a process of its own, which can be ended: a match of the
    first kind would not come back."""
    asked = """
import time
from server.services.voice.gate import Gate
names = "gpt claude gemini llama qwen deepseek grok glm kimi mistral python node sha md aes rsa utf oauth ipv base http macos ios v1".split()

def texts(n):
    found = [f"The password page for {name}" + piece * n + "-123456789012 is open." for name in names for piece in ("-ab", "-a1b", "_12", ".1")]
    found += ["The password" + piece * n + end for piece in (" ", "- ", "= ", "'", " for a", " (a)", "已") for end in ("x", ": tiger", "-123456789012 is open.")]
    found += ["The password\\n" + piece * n for piece in ("1) ", "- ", "a:\\n")] + ["Use " + piece * n for piece in ("a", "a as ", "用a")]
    found += [start + piece * n + " end" for start in ("", "Here is ", "```") for piece in ("`", "```", "``` ", "`a` ", "```a", "```a``` ", "`` ", "[", "(", "<a", "*")]
    found += ["a " + "`" * n + " b ` c"]                             # a run of marks, and one more later on the line
    found += ["The password for a" + "'" * n + " b c", "密码不改。用" + "'" * n + "，好。"]
    return found + [text + ". And more." for text in found]

def took(text):
    start = time.process_time()
    Gate().feed(text + "\\n")
    return time.process_time() - start

for few, some, many in zip(texts(40), texts(1000), texts(10000)):
    took(few)
    short, long = took(some), took(many)
    assert long < 30 * short + 0.05, (some[:60], short, long)
"""
    ran = subprocess.run([sys.executable, "-c", asked], cwd=Path(__file__).resolve().parents[3], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr[-500:]


#: Texts that never meet the ceiling, since little or nothing of them is checked: (how it begins, what is repeated).
UNCHECKED = [
    ("Use ", "word and "), ("Use ", "a"), ("Use ", "`"), ("Use ", "```a"), ("Use ", "["), ("Use ", "- "), ("Use ", "已"),
    ("", "- "), ("", "# "), ("", "> "), ("", "1. "), ("", " "), ("", "~"), ("", "``` a "), ("", "````a```"), ("```", "ab "), ("```\n", "ab "),
    ("| ", "a | "), ("```\n", "x = 1\n"), ("", "| a | b |\n"), ("", "\n"), ("", " \n"), ("", "```\na\n```\n"),
    ("", "The words go on here and say nothing much at all, " * 77 + "end. "),
    ("The password is hunter2hunter2\n", "ab\n"), ("password:\n", "- ab\n"), ("password:\n", "- abc!\n"),
    ("The password is hunter2hunter2 ", "abc. "), ("The password is hunter2hunter2 ", "a!"), ("The password is hunter2hunter2 ", "`a` abc. "),
    ("密码是 hunter2hunter2 ", "好的。"), ("The password is hunter2hunter2 ", "abc! [a](b) "), ("The password is hunter2hunter2 ", "abc! ``` "),
]
#: And texts that meet it: the shortest pieces, and what a check takes longest for.
CHECKED = [
    ("", "a\n"), ("", "abc. "), ("", "ab! "), ("", "! "), ("", "☀!\n"), ("", "好。"), ("", "the PIN is missing\n"), ("", "The password is missing. "),
    ("", "A_B_C\n"), ("", "\"ab\" x\n"), ("", "password is not set\n"), ("", "a 1, 2, 3 b\n"),
]


def in_its_own_process(asked: str, kinds: list, ceiling: int = gates._MOST) -> None:
    """Such a time is held against another one of the same text, which doesn't depend on the Mac. In a process of its own,
    which can be ended. A busy machine can stretch one of the two times, so a text is over its bound only when it is so three
    times in a row."""
    begin = f"""
import time
from server.services.voice import gate
from server.services.voice.gate import Gate
gate._MOST = {ceiling}

def text(start, piece, size):
    return (start + piece * (size // len(piece) + 1))[:size]

def measured(start, piece):
"""
    end = f"""
for start, piece in {kinds!r}:
    for left in (2, 1, 0):
        try:
            measured(start, piece)
            break
        except AssertionError:
            if not left:
                raise
"""
    ran = subprocess.run([sys.executable, "-c", begin + asked + end], cwd=Path(__file__).resolve().parents[3], capture_output=True, text=True, timeout=100)
    assert ran.returncode == 0, ran.stderr[-500:]


def test_a_check_costs_no_more_than_its_text_is_long():
    """Four times the text, not sixteen times the time. Of each, thousands of places in it are looked at one by one."""
    in_its_own_process("""
    from server.services.voice.secret import holds_secret
    took = []
    for size in (1500, 6000):
        all, runs = text(start, piece, size), []
        for _ in range(5):
            begun = time.process_time()
            assert not holds_secret(all), (start, piece)
            runs.append(time.process_time() - begun)
        took.append(min(runs))
    assert took[1] < 8 * took[0] + 0.002, (start, piece, took)
""", [("密码页面。", "点击“确定”。"), ("The password is old. ", "It was in 1998. "), ("密码页面。", "嗯……。")])


def test_what_a_piece_costs_does_not_grow_with_what_came_before_it():
    """As a reply comes: the same 2,000 characters after a short and after a long beginning."""
    in_its_own_process("""
    took = []
    for before in (10000, 200000):
        voice, all = Gate(), text(start, piece, before + 2000)
        voice.feed(all[:before])
        begun = time.process_time()
        for at in range(before, before + 2000, 8):
            voice.feed(all[at:at + 8])
        took.append(time.process_time() - begun)
    assert took[1] < 4 * took[0] + 0.05, (start, piece, took)
""", UNCHECKED + CHECKED, 100)


def test_a_long_text_that_is_hardly_checked_costs_no_more_than_reading_it():
    in_its_own_process("""
    took = []
    for size in (60000, 600000):
        voice, begun = Gate(), time.process_time()
        voice.feed(text(start, piece, size))
        took.append(time.process_time() - begun)
        assert not voice.over, (start, piece, "meets the ceiling")
    assert took[1] < 15 * took[0] + 0.1, (start, piece, took)
""", UNCHECKED)


def test_a_long_text_of_short_pieces_is_only_read_from_its_ceiling_on():
    in_its_own_process("""
    took = []
    for size in (60000, 600000):
        voice, begun = Gate(), time.process_time()
        voice.feed(text(start, piece, size))
        took.append(time.process_time() - begun)
        assert voice.over, (start, piece, "does not meet the ceiling")
    assert took[1] < 15 * took[0] + 0.1, (start, piece, took)
""", CHECKED, 100)


@pytest.mark.parametrize("size", [None, 8])
def test_from_its_ceiling_on_a_stretch_stays_on_the_screen_and_he_is_told_once(size):
    text = "The build is ready. " * 1000 + f"\n\n{KEY}\n\nIt is done.\n"
    assert spoken(text, size) == ["The build is ready."] * gates._MOST + [ON_SCREEN]
    assert spoken(f"{KEY}\n\n{text}", size) == [ON_SCREEN] + ["The build is ready."] * (gates._MOST - 1)    # he was told before
    gate = Gate()
    gate.feed(text)
    assert gate.finish() == [] and gate.feed("Then go on.\n") == ["Then go on."]                            # the next stretch


@pytest.mark.parametrize("size", [None, 8])
def test_a_line_of_one_sentence_is_one_piece(size):
    assert spoken("- 好了。\n" * 400, size) == ["好了。"] * gates._MOST + [ON_SCREEN]
    assert spoken("The build is ready. " * gates._MOST, size) == ["The build is ready."] * gates._MOST       # nothing is left


@pytest.mark.parametrize("size", [None, 8])
def test_code_tables_and_what_is_held_do_not_bring_the_ceiling_nearer(size):
    much = "```\nx = 1. y!\n```\n" * 400 + "| a. | b! |\n" * 400 + f"\n\n{KEY} " + "One more. " * 400
    assert spoken(f"Look.\n{much}\n\nIt is done.", size) == ["Look.", ON_SCREEN, "It is done."]


@pytest.mark.parametrize("size", [None, 8])
@pytest.mark.parametrize("end,then", [("Here is the password:", "zebra giraffe"), ("Your passwords:\n- giraffe\n", "- zebra"), ("### Password\n\n", "zebra"),
                                      ("Here is the password for the account that we set up together yesterday evening, so that you can sign in from the other computer as well:", "zebra giraffe"),
                                      ("Here are the passwords:\n\n| a | b |\n|---|---|\n| home | lion |\n", "zebra giraffe")])
def test_a_label_at_the_end_of_what_was_not_read_holds_what_stands_under_it(size, end, then):
    gate, text = Gate(), "The build is ready. " * 1000 + "\n\n" + end
    for at in range(0, len(text), size or len(text)):
        gate.feed(text[at:at + (size or len(text))])
    gate.finish()
    assert gate.feed(f"{then}\n\nKeep it safe.\n") == [ON_SCREEN, "Keep it safe."]


@pytest.mark.parametrize("size", [None, 8])
@pytest.mark.parametrize("end", ["", "\n\nThat is all of it.", "\n\n```\npassword:\n```\n"])
def test_the_stretch_after_a_ceiling_starts_from_nothing(size, end):
    gate, text = Gate(), "The build is ready. " * 1000 + end
    for at in range(0, len(text), size or len(text)):
        gate.feed(text[at:at + (size or len(text))])
    gate.finish()
    assert gate.feed("- One\n- Two\n") == ["One", "Two"]


@pytest.mark.parametrize("size", [None, 8])
def test_a_label_on_both_sides_of_the_ceiling_counts_too(size):
    gate, text = Gate(), "The build is ready. " * (gates._MOST - 1) + "The password? It is the one word that stands right here:"
    for at in range(0, len(text), size or len(text)):
        gate.feed(text[at:at + (size or len(text))])
    gate.finish()
    assert gate.feed("zebra\n\nKeep it safe.\n") == [ON_SCREEN, "Keep it safe."]


@pytest.mark.parametrize("ceiling", [1, 3, 7])
def test_the_ceiling_only_cuts_off_and_adds_the_one_line(ceiling, monkeypatch):
    parts = ["I moved it. ", "Yes! ", "好的。", "The password is ", "password: ", "hunter2hunter2 ", "PIN\n", "\n", "\n\n", "- ", "1. ", "# ", "    ",
             "| a |\n", "```", "```\n", "`", "[a](b) ", "word " * 20, "ab. " * 5, "x = 1\n", "The key is on the table. "]
    cut = 0
    for n in range(300):
        pick = random.Random(n)
        text, size = "".join(pick.choice(parts) for _ in range(pick.randint(20, 150))), pick.choice([None, 1, 7, 50])
        monkeypatch.setattr(gates, "_MOST", 10**9)
        whole = spoken(text, size)
        monkeypatch.setattr(gates, "_MOST", ceiling)
        some = spoken(text, size)
        if some != whole:
            cut += 1
            kept = some if ON_SCREEN in some[:-1] else some[:-1]
            assert kept == whole[:len(kept)] and ON_SCREEN in some, (n, text, size)
    assert cut > 30


@pytest.mark.parametrize("line", ["```\n" + "x " * 6000 + "``` y\ntiger\n```\n", "```" + "tiger " * 2000 + "```\n", "| " + "tiger | " * 2000 + "\n",
                                  f"{KEY} " + "on and " * 2000 + "on. Zebra.\nTiger.\n", " " * 9000 + "tiger\n"])
def test_a_line_of_more_than_is_looked_at_is_decided_when_it_has_all_come(line):
    out = spoken(f"Look.\n\n{line}\nIt is done.", 50)
    assert out == spoken(f"Look.\n\n{line}\nIt is done.")
    assert [said for said in out if isinstance(said, str)] == ["Look.", "It is done."]


LONG = "tiger " * 2000                                    # more than the gate looks at with a piece


def test_a_line_that_was_waited_for_does_not_keep_the_next_sentence_waiting():
    gate = Gate()
    assert gate.feed("word " * 1700) == [ON_SCREEN] and gate.feed("\n\nOne is here. Two") == ["One is here."]
    assert gate.finish() == ["Two"] and gate.feed("-") == [] and gate.feed(" One is here. Two") == ["One is here."]


@pytest.mark.parametrize("size", [None, 50])
@pytest.mark.parametrize("text,out", [
    # A line that opens code: nothing after it before the code is really closed, and never if it is not.
    (f"```{LONG}\nLion.\nZebra.\n\nOwl is here.\n```\n\nIt is done.", ["It is done."]),
    (f"````{LONG}\nLion.\n```\nOwl is here.\n````\nIt is done.", ["It is done."]),
    (f"```{LONG}\nLion.\n\nOwl is here.\n\nIt is done.", []),
    # A line in code closes it as a short one does: by marks at its start, not by marks at its end.
    (f"```\nx\n{LONG}```\nOwl is here.\n```\nIt is done.", ["It is done."]),
    (f"```\nx\n``` {LONG}\nIt is done.", ["It is done."]),
    # Prose without an end: what follows in its paragraph stays on the screen with it.
    (f"{LONG}on. Zebra is here. Lion too.\nOwl is here.\n\nIt is done.", [ON_SCREEN, "It is done."]),
    (f"Zebra is here. {LONG}on. Owl is here.\n\nIt is done.", ["Zebra is here.", ON_SCREEN, "It is done."]),
])
def test_what_stands_behind_a_line_of_more_than_is_looked_at(text, out, size):
    assert spoken(f"Look.\n\n{text}", size) == ["Look.", *out]


@pytest.mark.parametrize("size", [None, 50])
@pytest.mark.parametrize("end", ["The other password:\n\nzebra", "The other password:" + " " * 5000 + "\n\nzebra", "I changed the password\n\nzebra",
                                 "The PIN is with it. " + "One more thing. " * 2500 + "It is 4821.",
                                 "\n" + "tiger " * 6000 + "and the other password:\n\nzebra",       # one piece, longer than is kept
                                 "\n" + "tiger " * 6000 + "and the other password:" + " " * 5000 + "\n\nzebra"])
def test_a_paragraph_that_is_held_and_taken_at_once_still_holds_what_it_names(end, size):
    assert spoken(f"{KEY}. {'One more thing. ' * 2500}{end}\n\nIt is done.", size) == [ON_SCREEN, "It is done."]


@pytest.mark.parametrize("size", [None, 50])
def test_a_long_held_paragraph_that_ends_in_a_ruler_is_still_one_with_words(size):
    much = " word" * 8000 + "-" * 2100
    assert spoken(f"- {KEY}{much}\n\n- zebra\n\nIt is done.", size) == [ON_SCREEN, "It is done."]            # its list goes on
    assert spoken(f"Your password:\n\nzebra{much}\n\nIt is done.", size) == ["Your password:", ON_SCREEN, "It is done."]


def test_the_cut_of_a_held_paragraph_keeps_the_label_at_its_end():
    label = "The other password, for the account that we set up together yesterday evening so that you can sign in from the other computer as well:"
    much = "One more thing. "
    much *= (16 * gates._LOOK - len(KEY)) // len(much) - 1      # it is the label that brings the paragraph above what is kept
    assert spoken(f"{KEY}. {much}{label}\n\nzebra\n\nIt is done.") == [ON_SCREEN, "It is done."]


def test_a_name_far_behind_its_value_counts_when_it_has_come():
    assert spoken("It is hunter22. " + "One more thing. " * 200 + "That is the password.") == [ON_SCREEN]


@pytest.mark.parametrize("size", [8, 10**9])
def test_a_stretch_without_an_end_stays_on_the_screen_and_what_follows_is_spoken(size):
    for end in ("\n\n", ". One more.\n\n"):
        gate, text = Gate(), "It goes on" + " and on" * 1400 + end
        assert [said for at in range(0, len(text), size) for said in gate.feed(text[at:at + size])] == [ON_SCREEN]
        assert gate.feed("It is done.\n") == ["It is done."]
    assert Gate().feed("The build is ready. " * 290 + "\n") == ["The build is ready."] * 290       # long, and sentences


@pytest.mark.parametrize("text, first", [
    ("It is set for 03:30. The report is open.", "It is set for 03:30."),
    ("It went up by 12%. The rest did not.", "It went up by 12%."),
    ("Take No. 5 of them. The rest can wait.", "Take No. 5 of them."),
    ("It is version 2. 5 of them are left.", "It is version 2. 5 of them are left."),
])
def test_a_sentence_can_end_in_a_figure(text, first):
    gate = Gate()
    assert (gate.feed(text) + gate.finish())[0] == first
