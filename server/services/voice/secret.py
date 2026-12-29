"""Whether a paragraph of the reply may be spoken. Wider than `arslan/companion/content_policy.py`, and for the voice only:
to leave a paragraph out costs little here, because its text is on the screen. What the shared checks find stays out. On
top of that, a paragraph that names a secret and holds a value is left out; one that only names it is spoken ("The API key
is missing from the config"). A value looks like one (it has a digit, or is no word) or is set off as one: after a colon
or an equals sign, in quotes, in code marks. In doubt it is left out: what was said into the room or sent cannot be taken
back. The limits stand in section 4 of docs/specs/2026-12-23-voice.md."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator

from arslan.companion import content_policy

_NAME = (
    r"(?:pass(?:word|wd|code|[ -]?phrase)s?|\bpwd\b|(?-i:\bPINs?\b)|\bpin[ -](?:code|number)s?"
    r"|\b(?:api|access|secret|private|recovery|licen[cs]e|activation|encryption|signing)[ _-]?keys?\b"
    r"|\b(?:access|refresh|auth|api|bearer|bot|login|session)[ _-]?tokens?\b|\bclient[ _-]secrets?\b|\bseed phrases?\b"
    r"|\b(?:gemini|google|openai|anthropic|claude|github|gitlab|aws|azure|slack|telegram|notion|service)(?:的|\s)\s*(?:keys?|tokens?)\b"  # lang-check: allow (the user's words to match)
    r"|\b(?:recovery|backup|verification|security|confirmation|login|one[ -]time|2fa|sms)[ -]codes?\b|\botps?\b"
    r"|\bsession[ _-]?cookies?\b|密码|口令|密钥|秘钥|私钥|令牌|助记词|(?:验证|校验|动态|恢复|备用|备份|激活|安全|解锁)(?:码|代码)"  # lang-check: allow (the user's words to match)
    r"|\b(?:door|alarm|gate|entry|access)[ -]codes?\b|密碼|驗證碼|contraseñas?|mots? de passe|passw(?:ort|örter)|kennw(?:ort|örter)"  # lang-check: allow (the user's words to match)
    r"|パスワード|暗証番号)"  # lang-check: allow (the user's words to match)
).replace(r"\b", r"(?a:\b)")               # else "你的PIN是" names none: a Chinese letter is a letter too  # lang-check: allow
#: What may stand between the name and the word that gives the value: "(admin)", "for the router", "已经".
_BETWEEN = (r"(?:[\"'”’」』]{0,3}\s*\([^()\n]{1,40}\)|\s+(?:for|of|on|to|at|in|from)\s+(?:[\w.'-]+\s+){0,3}?[\w.'-]+"
            r"|\s+ha(?:s|ve)\s+(?:now\s+)?been|\s*(?:现在|目前|已经|已|就|都|先|暂时|被|我|帮你|给你|也){1,3})?[\"'”’」』]{0,3}\s*")  # lang-check: allow (the user's words to match)
_GIVES = (r"(?:\b(?:(?:is|was)\s*:|(?:is|are|was|were|will be))(?=\s)|=|(?:(?:用的?是|是|为|如下)\s*)?:|[—–]+|\s-\s|\b(?:set|changed?|reset|updated?)\s+(?:it\s+)?to\b(?:\s*:)?"
          r"|(?:改|设|设置|换|重置|更新)(?:成|为|到)了?|用的?是|是|为"  # lang-check: allow (the user's words to match)
          r"|(?<=[码令钥])(?:如下)?(?:\s+|(?![(:=]))(?=[!-~]{4,}\s*(?:$|[\n，。、；,;.])))")  # lang-check: allow (the user's words to match)
#: The plain talk about a secret, here and in `_SAYS_ZH` and `_ABOUT`. These lists only make the gate speak a paragraph it
#: would hold: a word that is missing costs a silence, never a secret. So in doubt leave a word out. After "is" and "是":
_SAYS = (
    r"(?:(?:a|an|the|this|that|these|those|your|my|his|her|its|our|their|it|you|he|she|we|they|not|no|never|still|also|now|"
    r"already|only|just|too|very|so|there|here|in|on|at|by|for|from|to|of|with|without|as|like|what|where|which|who|how|"
    r"when|why|if|because|wrong|right|correct|incorrect|invalid|valid|missing|empty|blank|fine|ok|okay|good|bad|safe|"
    r"unsafe|weak|strong|old|new|same|different|gone|lost|set|unset|kept|sent|shown|hidden|known|unknown|secret|private|"
    r"public|optional|necessary|important|free|available|unavailable|ready|enough|both|all|one|two|three|four|five|six|eight|ten|twelve|short|long|longer|"
    r"shorter|better|easy|hard|case|per|out|off|up|ready|less|more|most|none|always|often|usually|sometimes|probably)"
    r"|[a-z]+(?:ed|ing|ly|able|ible))(?![\w@#$%^&*!-])"
)
_SAYS_ZH = (r"(?:错|对的|正确|空|必|什么|不|一样|相同|同|有|没|无|用|你|我|他|她|它|在|由|从|旧|新|过期|已|可|需|要|明文|加密|自动|系统|"
            r"以|给|保|存|放|单独|随机|临时|否|这|那|哪|怎|谁|一|两|几|多|安全|最|很|比|按|只|为了|因|个)")  # lang-check: allow (the user's words to match)
#: Also where that word is stressed ("is **not** set"). Around more words than one, marks may set off a value.
_STRESSED = re.compile(r"(?<![A-Za-z0-9_*])(\*{1,3}|_{1,3})([^\W\d_]+)\1(?![A-Za-z0-9_*])")
_PROSE = re.compile(rf"(?<!\w)(?:is|are|was|were)\s+(?={_SAYS})|(?:是|为)(?={_SAYS_ZH})", re.IGNORECASE)
_GIVEN = re.compile(rf"{_NAME}{_BETWEEN}{_GIVES}[^\S\n]*[\"'“‘「『(\[]*(?!\w+\?)[^\s\"'，。、；！？,;)\]]{{3,}}", re.IGNORECASE)
_CHANGED = re.compile(rf"\b(?:set|chang\w+|reset\w*|updat\w+)\s+(?:\w+\s+){{0,3}}?{_NAME}{_BETWEEN}to\s+[\"'“‘(\[]*(?!{_SAYS})"
                      r"[^\s\"',;]{3,}", re.IGNORECASE)
#: "Use … as the password", "用 … 当密码".  # lang-check: allow
_AS = re.compile(rf"(?<![^\s\"'“”，。])(?!{_SAYS})[^\s\"'“”，。]{{3,}}[\"'”]*\s+as\s+(?:(?:the|your|a|an|my|its|new)\s+){{0,2}}{_NAME}"
                 rf"|(?:用|拿|把|将)\s*[“「]*[!-~]{{3,}}[”」]*\s*(?:当作?|作为|做|设为|设成|改成|填到|填进)[^\s，。]{{0,4}}?{_NAME}", re.IGNORECASE)  # lang-check: allow (the user's words to match)
#: What is quoted or in code marks is a value, wherever it stands in the paragraph.
_SET_OFF = re.compile(r"\"([^\"\n]{2,60})\"|“([^”\n]{2,60})”|「([^」\n]{2,60})」|『([^』\n]{2,60})』|`([^`\n]{2,60})`|(?<!\w)'([^'\n]{2,60})'(?!\w)", re.ASCII)
#: But not the name of a file, a path, a variable or an option, or of a place on the screen or a command. Widening these
#: three is the unsafe way: each needs a test that the nearest secret is still held.
_NO_SECRET = re.compile(r"\S*/\S*|[\w.-]*\.(?:env|json|toml|ya?ml|md|py|ts|tsx|js|txt|csv|pdf|sh|html)|[A-Z0-9]*_[A-Z0-9_]*|--?[a-z][\w-]*")
_PLACE_BEFORE = re.compile(r"(?:\b(?:click|press|tap|open|choose|select|go to|under|run)(?:\s+(?:on|the))?|点击?|点开|打开|进入|选择?|在|运行一?[次下]?|执行)\s*$",
                           re.IGNORECASE)
_PLACE_AFTER = re.compile(r"\s*(?:(?:input |text )?(?:field|button|page|tab|menu|section|setting|option|box|screen|folder|file|command|variable)s?\b"
                          r"|[这那]?[一个]?(?:栏|格|项|页|按钮|菜单|选项|字段|文件|命令|窗口|标签))", re.IGNORECASE)
#: `AWS_SECRET_ACCESS_KEY=…`
_VARIABLE = re.compile(r"(?<![A-Za-z0-9_])[A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|PASS|PWD|PIN)[\"']?\s*[=:]\s*\S{3,}")
#: "The key is …", "your code is …": names of many things, so only with a value that has digits right behind.
_LOOSE = re.compile(r"(?a:\b)(?:keys?|tokens?|secrets?|pin|codes?)(?:['’]s\b|\s*(?:is|(?:are|was)\b|[是为])(?:\s*:)?|\s*[=:])\s*[\"'(\[]*"
                    r"(?:(?=[^\s，。、,.;]{4})(?:[A-Za-z_-]*\d){2}|\d[\d -]{2,}\d|\d(?:[, 、]+\d){3,})|(?a:\b)code\s*\(?\d{6}(?!\d)", re.IGNORECASE)
_NAMED = re.compile(_NAME, re.IGNORECASE)
#: Letters with a sign in the middle, or that change their case again and again.
_NO_WORD = re.compile(r"(?<![\w./@-])(?=[^\s]{6})[A-Za-z]+[#$%&*+=!^][A-Za-z#$%&*+=!^]*[A-Za-z]\b|\b[A-Za-z]*(?:[a-z][A-Z]+){3}[A-Za-z]*\b", re.ASCII)
#: Anywhere in a paragraph that names a secret: letters with digits, or four digits and more. `_values` looks for the digit.
_VALUE = re.compile(r"(?<![\w./@-])(?:(?=[\w#$%&*+=!@.-]{4})(?:(?=[\w#$%&*+=!@.-]*[A-Za-z])[\w#$%&*+=!@.-]+|\d[\d -]{2,}\d)"
                    r"|\d(?: ?\d){3,})(?![\w/@])",
                    re.ASCII)
#: Four single digits and more, as one reads them out: "4, 8, 2, 1".
_ONE_BY_ONE = re.compile(r"(?<![\w.])\d(?:[, 、]+\d){3,}(?!\w)", re.ASCII)
#: Of the values, the ones that are none. Widening this, `_YEAR` or `_COUNTED` is the unsafe way: it lets a value through
#: where no "is" or colon stands before it, so it needs a test that the nearest secret is still held. A version, a date, a
#: time, a sum, a count, a model's name. What repeats must match in one way only, or the time doubles with every piece.
_NO_VALUE = re.compile(
    r"v?\d+(?:\.\d+)+(?:-?(?:alpha|beta|rc)[.\d]*)?|1password|(?:19|20)\d\d(?:[-/.]\d{1,2}){1,2}|\d+(?:st|nd|rd|th|px|k|m|kb|mb|gb|ms|s|x|h)"
    r"|(?:gpt|claude|gemini|llama|qwen|deepseek|grok|glm|kimi|mistral|python|node|sha|md|aes|rsa|utf|oauth|ipv|base|http|"
    r"macos|ios)[-_]?(?:\d{1,3}(?:\.\d+)?[a-z]?)?(?:[-_](?:\d{1,3}[a-z]?|[a-z]\d{1,2}[a-z]?|[a-z]{1,8}|20\d{6}|\d+\.\d+))*", re.IGNORECASE)
_COUNTED = re.compile(r"\s*(?:characters?|digits?|days?|hours?|minutes?|seconds?|times?|tokens?|users?|bits?|bytes?|requests?)\b"
                      r"|\s*(?:年|个(?!人)|位|天|次|字|元|秒|分钟|小时|条|种|块|%)", re.IGNORECASE)
_YEAR = re.compile(r"\b(?:in|since|by|until|before|after|from|of|early|late|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?: \d{1,2},?)?) (?:19|20)\d\d$", re.IGNORECASE)
#: "Codes" and the like as a heading, or a line that ends in a colon: what stands under it is the value.
_LABEL_LINE = re.compile(rf"(?:^|\n)[^\n]*{_NAME}(?:\s*码)?(?:[^\n]*:|{_BETWEEN}\W*(?:(?:is|are|是|为|如下)\W*)?)$", re.IGNORECASE)
#: But not under "Steps to get an API key:".
_ABOUT = re.compile(r"\b(?:steps?|how|ways?|guides?|reasons?|rules?|tips|options|means|difference)\b"
                    r"|步骤|方法|怎么|如何|流程|办法|原因|区别|规则|几点|几种", re.IGNORECASE)
#: Under those too, one word alone on its line is the value.
_ALONE = re.compile(rf"{_NAME}[^\n]*:\s*\n(?:[^\w\n]|\d{{1,3}}[.)]\s)*[!-~]{{3,}}[^\S\n]*\n", re.IGNORECASE)


def _form(text: str) -> str:
    return re.sub(r"\\(?=[!-/:-@\[-`{-~])", "", unicodedata.normalize("NFKC", content_policy.visible_only(text)))


def _values(text: str) -> Iterator[re.Match]:
    """What has the form of one and a digit before the next blank. The next digit or blank is looked for once for all that
    stands before it: from each place anew, the time would grow with the square of the text."""
    stop = None
    for m in _VALUE.finditer(text):
        if not stop or stop.start() < m.start():
            stop = re.compile(r"[\s\d]", re.ASCII).search(text, m.start())
        if not stop:
            return
        if stop.group().isdigit():
            yield m


def _near(pattern: re.Pattern, text: str, end: int) -> bool:
    """Whether this stands right before `end`. Not looked for from the start of the text: the time, as above."""
    return bool(pattern.search(text, max(0, end - 40), end))


def _looks_like_one(text: str) -> bool:
    """Whether a paragraph that names a secret holds something, anywhere, that has the look of a value."""
    return bool(_NO_WORD.search(text) or _ONE_BY_ONE.search(text)) or any(
        not (_NO_VALUE.fullmatch(m.group().strip(".!-")) or (" " not in m.group() and _COUNTED.match(text, m.end())) or _near(_YEAR, text, m.end()))
        for m in _values(text))


def _set_off(text: str) -> bool:
    return any(not (_NAMED.search(m[m.lastindex]) or _NO_SECRET.fullmatch(m[m.lastindex])
                    or _near(_PLACE_BEFORE, text, m.start()) or _PLACE_AFTER.match(text, m.end())) for m in _SET_OFF.finditer(text))


def _holds(text: str) -> bool:
    plain = _STRESSED.sub(r"\2", text)
    if content_policy.masked(plain) != plain or _VARIABLE.search(text) or _LOOSE.search(text):
        return True
    said = _PROSE.sub(" ", "\n".join(line.rstrip(": ") if _ABOUT.search(line) else line for line in plain.split("\n")))
    if content_policy.contains_credential(said):
        return True
    return bool(_NAMED.search(text)) and bool(_GIVEN.search(said) or _CHANGED.search(text) or _AS.search(text)
                                              or _ALONE.search(text) or _set_off(text) or _looks_like_one(text))


def holds_secret(text: str) -> bool:
    text = _form(text)
    return any(map(_holds, dict.fromkeys((text, re.sub(r"[*_`]+", "", text)))))


def ends_in_label(paragraph: str) -> bool:
    """Whether what stands under this is likely the value it names. A whole sentence is no label."""
    lines = re.sub(r"[*_`#]+", "", _form(paragraph.rstrip()[-2000:])).split("\n")
    line = next((line.rstrip() for line in reversed(lines) if re.search(r"\w", line)), "")
    return (bool(content_policy.ends_in_label(line) or _LABEL_LINE.search(line))
            and not re.search(r"[.!?;。…]$", line) and not _ABOUT.search(line))
