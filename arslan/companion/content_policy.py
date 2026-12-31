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
_TARGET_EN = re.compile(r"[\d!@#$%^&*]")
_STOP_EN = re.compile(r"[^\x21-\x7e]")
_LABEL_IS_EN = re.compile(_LABELS[0] + r"[\"']?\s*(?:is|是|为)\s*", re.IGNORECASE)
_VALUE_EN = re.compile(r"[!-~]{4,}")
_TARGET_ZH = re.compile(r"[\d_]|[^\w\s.,?!;:'\"()。，、？！；：（）“”‘’「」『』《》〈〉【】…—]")
_STOP_ZH = re.compile(r"[\s，。]|(?<=[\u3400-\u9fff])[?!,.;:()]")
_LABEL_IS_ZH = re.compile(_LABELS[1] + r"\s*(?:是|为)\s*", re.IGNORECASE)
_VALUE_ZH = re.compile(r"[^\s，。]{4,}")
_COLON_LABELLED = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    _LABELS[0] + r"[\"']?\s*(?:is\s*(?=[=:]\S))?[=:]\s*[^\s]{4,}",
    _LABELS[1] + r"\s*(?:(?:是|为)\s*(?=[=:：][^\s，。]))?[=:：]\s*[^\s，。]{4,}",
))
_IS_ZH_BANG = re.compile(_LABELS[1] + r"\s*(?:是|为)\s*(?=[!-~]{4,}+(?![^\s，。]))(?=[\x22-\x7e]*+!)[!-~]{4,}+", re.IGNORECASE)
_LABELLED_VALUE = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    _LABELS[0] + r"[\"']?\s*(?:is|=|:|是|为)\s*[\"'`]?([^\s\"'`]{4,})",
    _LABELS[1] + r"\s*(?:是|为|=|:|：)\s*[\"'`]?([^\s，。\"'`]{4,})",
))

#: The word after an English name and "is", judged as in a tool call too, so that this screen holds no less there.
_SAID = re.compile(_LABELS[0] + r"[\"']?\s*is\s*[\"'`]?([^\s\"'`]{4,})", re.IGNORECASE)


def _back_to_label(text: str, pos: int, floor: int) -> int:
    """Walk back from a candidate value start past optional whitespace, is/是/为, whitespace, and the longest label."""
    p = pos
    while p > floor and text[p - 1].isspace():
        p -= 1
    p = max(floor, p - 2)
    while p > floor and text[p - 1].isspace():
        p -= 1
    return max(floor, p - 20)


def _iter_is_matches(text: str, label_re: re.Pattern[str], target_re: re.Pattern[str], stop_re: re.Pattern[str],
                     value_re: re.Pattern[str], lookback: int, *, hard_nonspace_stop: bool, start: int = 0):
    """Yield (start, end) spans matching `label_re` followed by `value_re` with `target_re` within `lookback` chars
    and no `stop_re` before it. Caches the next target and stop positions so 1 MB adversarial text stays linear."""
    pos = start
    t_pos = -1
    s_pos = -1
    n = len(text)
    while pos < n:
        found = label_re.search(text, pos)
        if found is None:
            return
        v = found.end()
        if t_pos < v:
            tm = target_re.search(text, v)
            if tm is None:
                return
            t_pos = tm.start()
        if t_pos - v > lookback:
            pos = max(found.start() + 1, _back_to_label(text, t_pos - lookback, v))
            continue
        if s_pos < v:
            sm = stop_re.search(text, v)
            s_pos = sm.start() if sm is not None else n
        if s_pos < t_pos:
            if hard_nonspace_stop and not text[s_pos].isspace():
                pos = s_pos + 1
            else:
                pos = max(found.start() + 1, _back_to_label(text, s_pos + 1, v))
            continue
        vm = value_re.match(text, v)
        if vm is not None:
            yield found.start(), vm.end()
            pos = vm.end()
        else:
            pos = found.start() + 1


def _has_labelled(text: str) -> bool:
    if (":" in text or "=" in text or "：" in text) and any(p.search(text) for p in _COLON_LABELLED):
        return True
    if "!" in text and _IS_ZH_BANG.search(text):
        return True
    return (next(_iter_is_matches(text, _LABEL_IS_EN, _TARGET_EN, _STOP_EN, _VALUE_EN, 200, hard_nonspace_stop=False), None) is not None
            or next(_iter_is_matches(text, _LABEL_IS_ZH, _TARGET_ZH, _STOP_ZH, _VALUE_ZH, 80, hard_nonspace_stop=True), None) is not None)


def _sub_en_labelled(text: str, repl: str) -> str:
    colon_m = _COLON_LABELLED[0].search(text, 0) if (":" in text or "=" in text) else None
    is_iter = _iter_is_matches(text, _LABEL_IS_EN, _TARGET_EN, _STOP_EN, _VALUE_EN, 200, hard_nonspace_stop=False)
    is_span = next(is_iter, None)
    if colon_m is None and is_span is None:
        return text
    out: list[str] = []
    pos = 0
    while colon_m is not None or is_span is not None:
        if colon_m is not None and colon_m.start() < pos:
            colon_m = _COLON_LABELLED[0].search(text, pos)
        if is_span is not None and is_span[0] < pos:
            is_iter = _iter_is_matches(text, _LABEL_IS_EN, _TARGET_EN, _STOP_EN, _VALUE_EN, 200,
                                       hard_nonspace_stop=False, start=pos)
            is_span = next(is_iter, None)
        if colon_m is None and is_span is None:
            break
        if is_span is None or (colon_m is not None and colon_m.start() <= is_span[0]):
            s, e = colon_m.span()
            colon_m = _COLON_LABELLED[0].search(text, e)
        else:
            s, e = is_span
            is_span = next(is_iter, None)
        out.append(text[pos:s])
        out.append(repl)
        pos = e
    out.append(text[pos:])
    return "".join(out)


def _sub_zh_labelled(text: str, repl: str) -> str:
    colon_m = _COLON_LABELLED[1].search(text, 0) if (":" in text or "=" in text or "：" in text) else None
    is_iter = _iter_is_matches(text, _LABEL_IS_ZH, _TARGET_ZH, _STOP_ZH, _VALUE_ZH, 80, hard_nonspace_stop=True)
    is_span = next(is_iter, None)
    bang_m = _IS_ZH_BANG.search(text, 0) if "!" in text else None
    if colon_m is None and is_span is None and bang_m is None:
        return text
    out: list[str] = []
    pos = 0
    while colon_m is not None or is_span is not None or bang_m is not None:
        if colon_m is not None and colon_m.start() < pos:
            colon_m = _COLON_LABELLED[1].search(text, pos)
        if is_span is not None and is_span[0] < pos:
            is_iter = _iter_is_matches(text, _LABEL_IS_ZH, _TARGET_ZH, _STOP_ZH, _VALUE_ZH, 80,
                                       hard_nonspace_stop=True, start=pos)
            is_span = next(is_iter, None)
        if bang_m is not None and bang_m.start() < pos:
            bang_m = _IS_ZH_BANG.search(text, pos)
        candidates = []
        if colon_m is not None:
            candidates.append((colon_m.start(), 0, colon_m.end()))
        if is_span is not None:
            candidates.append((is_span[0], 1, is_span[1]))
        if bang_m is not None:
            candidates.append((bang_m.start(), 2, bang_m.end()))
        if not candidates:
            break
        s, kind, e = min(candidates)
        if kind == 0:
            colon_m = _COLON_LABELLED[1].search(text, e)
        elif kind == 1:
            is_span = next(is_iter, None)
        else:
            bang_m = _IS_ZH_BANG.search(text, e)
        out.append(text[pos:s])
        out.append(repl)
        pos = e
    out.append(text[pos:])
    return "".join(out)


def _sub_labelled(text: str, repl: str) -> str:
    """Apply English label rules first, then Chinese label rules on the result (matching the original pattern order)."""
    return _sub_zh_labelled(_sub_en_labelled(text, repl), repl)


def contains_credential(content: str) -> bool:
    """A safety screen, not a guarantee that every possible secret is detectable. Memory, notes and task records use
    it: there a label with anything after it ("password: …") is held back."""
    normalized = unicodedata.normalize("NFKC", content)
    return (any(pattern.search(normalized) for pattern in _SECRET_SHAPES)
            or _has_labelled(normalized)
            or any(_secret_value(said.group(1).rstrip("?")) for said in _SAID.finditer(normalized)))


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
                      r"(?=[^\n\"']{0,120}+[\"'])[\w.:|\[\]()? ]{0,60}?(?:=|\|\||\?\?|\bor|\bdefault\(|\([^()\n]{0,60},))"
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
    if '"' in normalized or "'" in normalized:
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
    for attempt in range(2):
        before = text
        text = _PRIVATE_KEY_BLOCK.sub(REMOVED, text)
        for pattern in _SECRET_SHAPES:
            text = pattern.sub(REMOVED, text)
        text = _sub_labelled(text, REMOVED)
        text = _SAID.sub(lambda said: REMOVED if _secret_value(said.group(1).rstrip("?")) else said.group(0), text)
        if attempt == 1:
            break
        nfkc = unicodedata.normalize("NFKC", text)
        if (nfkc == text and text == before) or not contains_credential(text):
            break
        text = nfkc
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
