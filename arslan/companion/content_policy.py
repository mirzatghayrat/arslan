"""Conservative credential screening for ordinary memory, without echoing values."""
import re
import unicodedata

#: A placeholder where a key would stand (`your-api-key-here`, `YOUR_ACCESS_TOKEN`): these words and no others.
_PLACEHOLDER = (r"your[-_](?:(?:access|anthropic|api|auth|bearer|github|openai|refresh|secret|session)[-_]){0,3}"
                r"(?:key|password|secret|token)(?:[-_]here)?")
#: The placeholder is the whole value: only the end of a sentence, a space, a quote or a closing sign follows it.
_ONLY_A_PLACEHOLDER = rf"{_PLACEHOLDER}(?=\.?(?:[\s\"'`,;)\]}}>]|$))"
#: What a secret looks like by itself: a private key block (not one whose body is only `...`), a provider key or token,
#: a bearer token.
_SECRET_SHAPES = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"-----BEGIN (?:[A-Z ]*PRIVATE KEY|OPENSSH PRIVATE KEY)-----(?!\s*(?:\.\.\.|…)\s*-----END )",
    rf"\b(?:sk-(?!(?:proj-)?{_ONLY_A_PLACEHOLDER})(?:proj-)?[A-Za-z0-9_-]{{16,}}|gh[pousr]_[A-Za-z0-9]{{20,}}"
    r"|AIza[A-Za-z0-9_-]{30,})\b",
    rf"\bBearer\s+(?!{_ONLY_A_PLACEHOLDER})[A-Za-z0-9_.~+/-]{{16,}}",
))
#: What each shape is, in the words a refusal uses, and what a value is that only its label gives away.
_SHAPE_KINDS = ("a private key", "a provider's key or token", "a bearer token")
_LABELLED_KIND = "a value after a label such as password, API key or token"
#: A credential's label and what follows it. The value group is what `_secret_value` judges for tool arguments.
_LABELS = (r"(?:password|passwd|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|session[_ -]?cookie)",
           r"(?:密码|密钥|验证码|令牌|Cookie)")
#: After "is" a sentence goes on ("API key是放在哪里的？"), so only what holds a digit or a symbol counts there: after an English
#: name an ASCII word, after a Chinese one any run ("验证码是6位数字"). A sentence's punctuation is no symbol, but for the `!`
#: of a run that is all ASCII ("cookie是letmein!").
_IS_VALUE = (r"(?:is|是|为)\s*(?=[!-~]{0,200}[\d!@#$%^&*])[!-~]{4,}",
             r"(?:是|为)\s*(?:(?=(?:[^\s，。?!,.;:()]|(?<![\u3400-\u9fff])[?!,.;:()]){0,80}(?:[\d_]|[^\w\s.,?!;:'\"()。，、？！；：（）“”‘’「」『』《》〈〉【】…—]))[^\s，。]{4,}"
             r"|(?=[!-~]*!)[!-~]{4,}+(?![^\s，。]))")
_LABELLED = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    _LABELS[0] + rf"[\"']?\s*(?:(?:is\s*(?=[=:]\S))?[=:]\s*[^\s]{{4,}}|{_IS_VALUE[0]})",
    _LABELS[1] + rf"\s*(?:(?:(?:是|为)\s*(?=[=:：][^\s，。]))?[=:：]\s*[^\s，。]{{4,}}|{_IS_VALUE[1]})",
))
_SECRET_PATTERNS = _SECRET_SHAPES + _LABELLED
_LABELLED_VALUE = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    _LABELS[0] + r"[\"']?\s*(?:is|=|:|是|为)\s*[\"'`]?([^\s\"'`]{4,})",
    _LABELS[1] + r"\s*(?:是|为|=|:|：)\s*[\"'`]?([^\s，。\"'`]{4,})",
))

#: The word after an English name and "is", judged as in a tool call too, so that this screen holds no less there.
_SAID = re.compile(_LABELS[0] + r"[\"']?\s*is\s*[\"'`]?([^\s\"'`]{4,})", re.IGNORECASE)


def contains_credential(content: str) -> bool:
    """A safety screen, not a guarantee that every possible secret is detectable. Memory, notes and task records use
    it: there a label with anything after it ("password: …") is held back."""
    normalized = unicodedata.normalize("NFKC", content)
    return any(pattern.search(normalized) for pattern in _SECRET_PATTERNS) or any(
        _secret_value(said.group(1).rstrip("?")) for said in _SAID.finditer(normalized))


#: The whole value is a variable, placeholder, mask or call shape, not a value, and only when the shape itself is
#: clean (the audit of #1301: a shape wrapped round a password is still a password):
#: - a variable `$NAME`, `${NAME}`, `$(NAME)`, `%NAME%`, where NAME is lowercase or snake case with no digit, or an
#:   all-caps environment name (`$DB_PASSWORD`, `$AWS_KEY2`, `%APPDATA%`; `$Summer2024`, `$ecret123` are refused);
#: - a placeholder `<words>` with no digit or symbol (`<your password>`; `<p@ssword>` is refused), or `_PLACEHOLDER`;
#: - a mask (`****`);
#: - a call or index on a name with no digit, with nothing but names inside (`getpass.getpass()`, `Optional[str]`,
#:   `get_secret(name)`; `hunter22()`, `Summer(2024)`, `Secret(@Home!)` are refused). So are `sha256(value)` and
#:   `md5(pw)`: accepted, a hash call right after a password label is rare and reads like a password.
#: The capture stops at a space or a quote, so `<your key here>` arrives as `<your` and `os.environ["KEY"]` as
#: `os.environ[`: an unclosed bracket with only names after it is the same shape.
_VARIABLE_NAME = r"(?:[a-z_]+|[A-Z][A-Z0-9_]*)"
_INSIDE = r"[A-Za-z_.]*"
_NOT_A_VALUE = re.compile(
    rf"\$(?:{_VARIABLE_NAME}|\{{{_VARIABLE_NAME}\}}?|\({_VARIABLE_NAME}\)?)|%{_VARIABLE_NAME}%"
    r"|<(?:[^\W\d]|[- ])*>?|[*xX•●.\-_#]+"
    rf"|[A-Za-z_][A-Za-z_.]*(?:\({_INSIDE}\)|\[{_INSIDE}\]|[(\[]{_INSIDE})|(?i:(?:sk-(?:proj-)?)?{_PLACEHOLDER})")
#: What a tool call may hold after a label because it is code, not a value (#1310). A screen for slips, not a wall: each
#: of these lets a password through that is written just like it.
#: The names that take a number by itself: `String(128)`, `VARCHAR(255)`, `z.string().min(8)`, `hashlib.sha256(`.
_SIZED = (r"(?<![A-Za-z])(?i:n?(?:var)?char|string|text|(?:var)?binary|(?:min|max)(?:_?length)?|length|size"
          r"|token_(?:hex|urlsafe))\(\d{1,4}(?=[,)])|(?<=\.)sha\d{3}(?=\()")
#: A name with a bracket (or `::`) after it, and in it only names, `name=number` and `_SIZED`.
_CODE = re.compile(r"(?!.*(?:[)\]}>][A-Za-z_]|[(\[],|\([A-Za-z_]+$))"
                   r"(?=[A-Za-z_]+(?:\??\.(?:sha\d{3}|[A-Za-z_]+))*(?:[(\[]|<\S*>|::[A-Za-z_]|(?<=String)\?))"
                   rf"(?>{_SIZED}|=\d{{1,5}}(?!\d)|(?:(?<=String)|(?<=\)))\?|\?\.|(?<=[(,])(?:\*\*?|&)(?=[a-z])|[A-Za-z_.,;:=()\[\]<>{{}}])++")
#: A name for the secret itself, in what code puts around a name: `{password}`, `:password,`, `user->password`.
_NAMED = re.compile(r"[%${:@&*(]*(?:[A-Za-z_]+(?:\.|::|->|\?\.))*"
                    r"(?=[A-Za-z_]*?(?i:password|passwd|secret|token|api_?key))[A-Za-z_]++(?:\)s|:-|!(?=[;,)]))?[)},;]*")
#: A value that says it is made up: two such words or more, three digits at most (`test-password-1`).
_MADE_UP = re.compile(r"(?i:(?=.*(?:test|example|dummy|fake|sample|placeholder))(?:(?:test|example|dummy|fake|sample|placeholder"
                      r"|not|real|a|my|password|pass|secret|token|key)[-_]?){2,}\d{0,3})")
#: A string that is a default, on the label's line: `password: str = "…"`, `getenv("DB_PASSWORD", "…")`.
_DEFAULT = re.compile(rf"(?:(?:getenv|environ\.get)\([\"']\w{{0,40}}?(?:{_LABELS[0]})[\"'],|(?:{_LABELS[0]}|{_LABELS[1]})(?![\w.])[\"']?\]?(?: ?[:=]{{1,2}})?"
                      r"(?=[^\n\"']{0,120}[\"'])[\w.:|\[\]()? ]{0,60}?(?:=|\|\||\?\?|\bor|\bdefault\(|\([^()\n]{0,60},))"
                      r"\s?[\"']([^\s\"']{4,})[\"']", re.IGNORECASE)
_WORD_JOINERS = "_-.'"
_SENTENCE = ",;:!?()"
_CLOSERS = {")": "(", "]": "[", "}": "{", ">": "<"}


def _trimmed(value: str) -> str:
    """The value without what closes the sentence around it: trailing `.,;:` and a closing bracket the value never
    opened (`(password: required)`). A final `!` stays: in `letmein!` it is part of the secret."""
    return value.rstrip(".,;:" + "".join(closer for closer, opener in _CLOSERS.items() if opener not in value))


def _secret_value(value: str) -> bool:
    """Whether the text after a credential label looks like the secret itself rather than prose or code that names it.
    The user's rule (2026-12-12): a value holding a digit or a symbol is refused, whatever it starts with or is wrapped
    in (`(Tp886612)`, `$tr0ngP@ss1`, `小明123456`, `letmein!`), unless the whole value is a variable, placeholder,
    mask or call shape (`_NOT_A_VALUE`). A plain word passes (`sunshine`, `Required`, `user_password`,
    `PropTypes.string`, a sentence in the user's language), as with mainstream agents; one long ASCII run (20 or more)
    is refused as a key."""
    value = _trimmed(value)
    if len(value) < 4 or _NOT_A_VALUE.fullmatch(value):
        return False
    if any(c.isdigit() for c in value):
        return True
    # NFKC turns a sentence's full-width `，！？（）` into ASCII: in text in the user's language they are punctuation.
    joiners = _WORD_JOINERS + (_SENTENCE if any(not c.isascii() and c.isalpha() for c in value) else "")
    if any(c.isascii() and not c.isalnum() and c not in joiners for c in value) or any(
            c in "§¶†‡" or not c.isascii() and unicodedata.category(c)[0] == "S" for c in value[1:]):   # `sunshine€`, not `✅ set`
        return True
    # One long ASCII run (20 or more, `synthetic-private-value`) reads as a key; a dotted name or a snake_case
    # identifier of that length is code.
    return value.isascii() and len(value) >= 20 and "." not in value and "_" not in value


def contains_secret(content: str) -> bool:
    """The screen on a tool call's arguments (beta.4): a secret's own shape, or a credential label followed by a value
    that looks like a secret (`_secret_value`). A label followed by prose or code is not refused: run 878 had two
    write_file calls refused for a key label followed by an explanation, and the model then wrote the file in 28
    heredoc appends.
    Claude Code has no screen on what Write writes; this one stays for values that look like real secrets, so they
    never reach the window, the trace or the task record. A plain dictionary word after a label ("password: sunshine")
    passes here, as with mainstream agents (the user accepted it, 2026-12-12, with values holding a digit or a
    symbol refused);
    `contains_credential` (memory) still holds it."""
    return _kind_in(content) is not None


def _kind_in(content: str) -> str | None:
    """What in `content` looks like a secret (`contains_secret`), in words that hold nothing of it."""
    normalized = unicodedata.normalize("NFKC", content)
    for kind, pattern in zip(_SHAPE_KINDS, _SECRET_SHAPES, strict=True):
        if pattern.search(normalized):
            return kind
    found = {(f.group(1), f.string[f.start(1) - 1] in "\"'`") for p in _LABELLED_VALUE for f in p.finditer(normalized)}
    values = {value for value, quoted in found
              if not (_NAMED.fullmatch(value) or not quoted and _CODE.fullmatch(value))}
    values.update(f.group(1) for f in _DEFAULT.finditer(normalized))
    return _LABELLED_KIND if any(_secret_value(value) and not _MADE_UP.fullmatch(value) for value in values) else None


#: A paragraph whose last line announces a value: a label before a colon at its end, or a label as its last word.
_ENDS_IN_LABEL = re.compile(rf"(?:{_LABELS[0]}|{_LABELS[1]})(?:[^\n]*:|\W*(?:is|=|是|为)?\W*)$", re.IGNORECASE)


def ends_in_label(paragraph: str) -> bool:
    """Whether what follows this paragraph is likely the value it names ("Your password:", "密码如下：", a heading
    "Password"). The voice of a call uses it: it leaves out the next paragraph as well."""
    text = re.sub(r"[*_`#]+", "", unicodedata.normalize("NFKC", visible_only(paragraph))).rstrip()
    return bool(text) and text[-1] not in ".。!?" and _ENDS_IN_LABEL.search(text[-500:]) is not None


REMOVED = "[secret removed]"
#: A private key's whole block, not only the header line `_SECRET_PATTERNS` finds (to its end line, or the end).
_PRIVATE_KEY_BLOCK = re.compile(r"-----BEGIN (?:[A-Z ]*PRIVATE KEY|OPENSSH PRIVATE KEY)-----.*?"
                                r"(?:-----END (?:[A-Z ]*PRIVATE KEY|OPENSSH PRIVATE KEY)-----|\Z)", re.IGNORECASE | re.S)


def without_credentials(content: str) -> str:
    """`content` with each span `contains_credential` finds replaced by `REMOVED` (C7c-5c: a former expert's
    prompt kept as a skill). The raw text first; where only the NFKC form still matches (full-width letters), that
    form. The caller checks `contains_credential` on the result: this has the same limits as that screen."""
    text = content
    for _ in range(2):
        text = _PRIVATE_KEY_BLOCK.sub(REMOVED, text)
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub(REMOVED, text)
        text = _SAID.sub(lambda said: REMOVED if _secret_value(said.group(1).rstrip("?")) else said.group(0), text)
        if not contains_credential(text):
            break
        text = unicodedata.normalize("NFKC", text)
    return text


#: What `masked` puts in a value's place. It names nothing: the rules below go by shape and can be wrong about one.
_GONE = "[removed]"
#: A label and its value as a service says them, with a word between them or not ("Incorrect API key provided: …").
_SAID_VALUE = (re.compile(_LABELS[0] + r"[\"']?(?:\s+\w+)?\s*(?:is|=|:|是|为)\s*[\"'`]?([^\s\"'`]{4,})", re.IGNORECASE),
               _LABELLED_VALUE[1])
#: What is a secret by its place, whatever it looks like: `?key=…` in an address, the credentials of a header.
_BY_PLACE = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"[?&][\w.-]*(?:key|token|secret|password|sig|signature)=([^&#\s\"'`<>]+)",
    r"\bAuthorization[\"']?\s*[:=]\s*[\"']?(?:Basic|Bearer|Token)\s+([^\s\"'`,]+)",
))
#: `user:pass@` in an address. A host name and a comma before it are the end of another address, and stay.
_USERINFO = re.compile(r"(://(?:[\w-]+(?:\.[\w-]+)+(?::\d+)?[,;)])?)[^/?#\s]*@")
#: A piece of text that holds one long run of letters and digits, both: how an issued key or token reads, whoever issued
#: it (`gsk_…`, `xai-…`, `hf_…`, a hex key). A class name has no digit, a model's name and a UUID have short runs; one
#: right after "model" is a name whatever its runs.
_WORD = re.compile(r"(\bmodels?[\s\"'`:=/]+(?:[\w.~-]+/){0,8})?([A-Za-z0-9_~+-]{16,})", re.IGNORECASE)
_KEY_RUN = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])[A-Za-z0-9]{16,}")


def masked(sentence: str) -> str:
    """A sentence with the secrets in it replaced and the rest kept: what `contains_secret` finds, what is one by its
    place, and anything shaped like an issued key. For a service's own error text, which can quote the key it
    refused."""
    def value_gone(found: re.Match) -> str:
        value = found.group(1)                                  # the match's end, with what closes the sentence
        return found.group(0).removesuffix(value) + _GONE + value[len(_trimmed(value)):]
    for pattern in _BY_PLACE:
        sentence = pattern.sub(value_gone, sentence)
    for pattern in _SAID_VALUE:
        sentence = pattern.sub(lambda found: value_gone(found) if _secret_value(found.group(1)) else found.group(0), sentence)
    for pattern in _SECRET_SHAPES:
        sentence = pattern.sub(_GONE, sentence)
    sentence = _USERINFO.sub(rf"\1{_GONE}@", sentence)
    return _WORD.sub(lambda found: found.group(0) if found.group(1) or not _KEY_RUN.search(found.group(2)) else _GONE, sentence)


def contains_credential_data(value: object, *, screen=contains_credential) -> bool:
    """Screen structured arguments before execution; never log detected values. Screens raw values,
    never JSON-encoded text (D6: an encoded newline is a literal `\\n`, not whitespace, so a rule's value
    ran on into the next line and refused a note). `screen` judges each text (`contains_secret` for tool
    arguments); a structure under a credential-named key is always held back."""
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = re.sub(r"[\s_-]", "", unicodedata.normalize("NFKC", str(key))).casefold()
            if normalized in {"password", "passwd", "apikey", "accesstoken", "refreshtoken",
                              "sessioncookie", "authorization", "privatekey", "密码", "密钥", "令牌"}:
                if item not in (None, "", False):
                    return True
            # D6: what the check on encoded text caught as a side effect, where the rule ran across
            # `"key":"value"`: a key that is itself a secret, a key that contains a credential word with
            # its value ("db_password: hunter22"), and a structure under such a key (checked with a
            # placeholder: its JSON would bring the escape back). A true/false is not a secret.
            if screen(str(key)):
                return True
            if isinstance(item, (str, int, float)) and not isinstance(item, bool):
                if screen(f"{key}: {item}"):
                    return True
            elif isinstance(item, (dict, list, tuple)) and item and contains_credential(f"{key}: <value>"):
                return True
            if contains_credential_data(item, screen=screen):
                return True
        return False
    if isinstance(value, (list, tuple)):
        return any(contains_credential_data(item, screen=screen) for item in value)
    return isinstance(value, str) and screen(value)


def contains_secret_data(value: object) -> bool:
    """A tool call's arguments, before it runs (the tool loop) and before it goes into a task record: the same values."""
    return contains_credential_data(value, screen=contains_secret)


def secret_kind(value: object) -> str | None:
    """`contains_secret_data`, saying what looked like a secret, for the refusal: its kind, never the value or where it
    stood. None: nothing did."""
    kinds: list[str] = []

    def screen(text: str) -> bool:
        kinds.extend(filter(None, [_kind_in(text)]))
        return bool(kinds)
    if not contains_credential_data(value, screen=screen):
        return None
    return kinds[0] if kinds else "a value in a field named like a password, key or token"


def normalized_memory(content: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", content).casefold().split())


#: What shows nothing, or only blank space: white space, Unicode's default-ignorable code points
#: (DerivedCoreProperties.txt) and the blank braille pattern. A line of only these is blank, and a long run of
#: them is padding (#472 review F5, #526 review 1). UNI1's table, moved here from `server.orchestrator.untrusted`
#: (which imports it) so memory's keyword hold can read past them.
BLANK = (r"[\s\U000000ad\U0000034f\U0000061c\U0000115f\U00001160\U000017b4\U000017b5\U0000180b-\U0000180f"
         r"\U0000200b-\U0000200f\U0000202a-\U0000202e\U00002060-\U0000206f\U00002800\U00003164\U0000fe00-\U0000fe0f"
         r"\U0000feff\U0000ffa0\U0000fff0-\U0000fff8\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]")
_INVISIBLE = re.compile(r"(?!\s)" + BLANK)
#: Of those, the ones that draw a gap: the blank braille pattern and the Hangul fillers. One in place of a space
#: still shows two words (#749 review).
_GAP = re.compile(r"[\U0000115f\U00001160\U00002800\U00003164\U0000ffa0]")


def visible_only(text: str) -> str:
    """`text` without any character that shows nothing (`BLANK` but white space), and a space for one that draws a
    gap."""
    return _INVISIBLE.sub("", _GAP.sub(" ", text))
