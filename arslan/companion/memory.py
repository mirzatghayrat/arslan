"""Memory input contracts and trusted caller policy; model text is never authority."""
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator

from arslan.companion.content_policy import contains_credential, contains_credential_data, normalized_memory, visible_only
from arslan.companion.contracts import Contract, Identifier
from arslan.companion.design import StyleReference


class MemoryError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class MemoryScope(Contract):
    # "expert" left with C7c-5c (v0.1.64): 0103 moved those entries to global and its trigger refuses the scope.
    kind: Literal["global", "project", "domain", "task"]
    id: Identifier | None = None

    @model_validator(mode="after")
    def consistent(self):
        if (self.kind == "global") != (self.id is None):
            raise ValueError("only global memory scope has no scope ID")
        return self


class MemoryWrite(Contract):
    content: Annotated[str, Field(min_length=1, max_length=8000)]
    kind: Literal["preference", "project_fact", "style_rule", "experience"] = "preference"
    scope: MemoryScope
    sensitivity: Literal["normal", "sensitive", "unknown"] = "normal"
    use_policy: Literal["local_only", "cloud_allowed"] = "local_only"
    sensitive_acknowledged: bool = False
    topic: Annotated[str, Field(max_length=100)] | None = None
    style_reference: StyleReference | None = None
    # 0.1.52 S4: membership of the always-in-view sets. "about_you" is a global
    # preference, "notes" is Arslan's global note about this Mac and setup
    # (kind experience). Everything else is picked by relevance per turn.
    core: Literal["about_you", "notes"] | None = None
    valid_from: AwareDatetime | None = None
    review_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def usable_content(self):
        if not self.content.strip():
            raise ValueError("memory content must not be blank")
        if self.style_reference and (self.kind != "style_rule" or self.scope.kind != "project"):
            raise ValueError("style_reference_project_required")
        if self.core and (self.scope.kind != "global"
                          or self.kind != ("preference" if self.core == "about_you" else "experience")):
            raise ValueError("core_memory_kind_mismatch")
        if self.expires_at and self.valid_from and self.expires_at <= self.valid_from:
            raise ValueError("memory expiry must follow effective time")
        return self


@dataclass(frozen=True)
class MemoryActor:
    """Constructed only by authenticated API/TaskService, never from tool arguments."""
    origin: Literal["user", "host", "worker", "extractor"]
    owner_id: str = "local"
    task_id: str | None = None
    project_id: str | None = None
    domain_id: str | None = None
    expert_id: str | None = None
    explicit_save_ref: str | None = None
    explicit_save_digest: str | None = None
    allow_global_save: bool = False
    cloud_memory_default: bool = False
    # What the user asks to remember in their own words is for the cloud model they're using, when the setting allows.
    # Saved on a setup with only local models, it stays on this Mac even if they switch to a cloud one later (M07-07).
    saves_reach_cloud: bool = False
    # 0.1.52 (D1): a normal fact noticed after a turn takes effect at once,
    # visible and undoable. Set only by the trusted task context, for origin
    # "extractor"; the extractor reads only the user's own messages.
    auto_activate_noticed: bool = False
    # 0.1.52 S4 (D2): Arslan's own note about this Mac/setup (kind "experience")
    # takes effect at once when the turn read nothing from outside. Set only by
    # the memory_note executor from the turn's own tracking, never from arguments.
    auto_activate_own_notes: bool = False
    no_learning: bool = False
    temporary: bool = False
    source_message_id: int | None = None
    # The stored message the turn answers, for `own_words` alone: a resumed turn has one though it has no source message.
    asked_message_id: int | None = None
    source_run_id: int | None = None
    conversation_id: str | None = None
    # B1 provenance (v0.1.66): the tool that wrote it ("remember", "memory_note"), recorded on the source. Set only by
    # those executors from their own name, never from arguments.
    tool: str | None = None
    # v0.1.64 INB2: an "about you" memory Arslan writes takes effect directly when the user is present
    # (server/services/presence.py, the allowlist) and the whole conversation took in only what the user's
    # allowlist names (`runs.read_outside`; #475 F2: nothing attached, no project knowledge, only known-local
    # tools). Set only by the remember / memory_note executors from the turn's own state, never from arguments.
    user_present: bool = False
    conversation_clean: bool = False


@dataclass(frozen=True)
class WriteDecision:
    status: str
    sensitivity: str
    use_policy: str
    confirmation_kind: str | None
    # Why a proposal waits (INB2), for Memory's "To sort" list: sensitive / not_present / external_seen, or
    # confirmation_required for every other proposal (as before).
    reason: str | None = None


# Sensitive inference is never saved silently, even if the model labels it normal. INB2 adds family
# (add-only; bare "child" is left out on purpose: "child process").
_SENSITIVE = re.compile(r"\b(?:birthday|diagnosis|medical|passport|salary|bank account|home address"
                        r"|family|children|kids?|son|daughter|parents?|father|mother|spouse|husband|wife)\b"
                        r"|(?:生日|诊断|病史|身份证|护照|工资|银行账户|家庭住址|精确位置"
                        r"|家人|家属|孩子|儿子|女儿|父母|父亲|母亲|爸爸|妈妈|配偶|丈夫|妻子|老公|老婆)", re.IGNORECASE)  # lang-check: allow (Chinese input to match)


def sensitive_words(text: str) -> bool:
    # Folded as a save's match folds it, and raw too: folding can join a keyword to what follows ("salary" plus U+2122).
    # Each also without what shows nothing, which can sit inside a keyword: only ever stricter.
    return any(_SENSITIVE.search(form) for read in (text, visible_only(text)) for form in (read, normalized_memory(read)))


# What may stand before a request to remember ("can you" and its like alone make a question a request), the request, and
# the word that leads into what it is about ("that", "this"), in the app's six languages, as `_folded` writes them. In
# Japanese the request may also come last. Arslan's name and small words ("OK", "from now on") may stand before it too.
# "You remember ..." in Chinese tells or asks, and is no request. Nothing beyond these is guessed.
_CAN = ("(?:can|could|will|would) you", "(?:me )?(?:puedes|podr[ií]as)", "(?:peux|pourrais)-tu", "tu peux",
        "(?:kannst|könntest) du", "你?(?:能不能|可以|能)")  # lang-check: allow (input to match)
_BEFORE = ("please", "also", "and", "por favor", "tambi[eé]n", "adem[aá]s", "y", "s'il te pla[iî]t", "aussi", "et",
           "bitte", "auch", "ausserdem", "und",
           "arslan", "ok(?:ay)?", "hey", "hi", "oh", "alright", "so", "well", "yes", "yeah", "sure", "right", "now", "just", "always",
           "btw", "by the way", "from now on", "going forward", "one more thing:?", "i(?: want|'d like) you to",
           "you (?:should|must|need to|have to)",
           "请", "麻烦", "也", "还有", "另外", "顺便", "帮我", "また", "あと", "それと",  # lang-check: allow (input to match)
           "好的?", "嗯", "哦", "对了", "那就?", "(?:以|今)后[都也就]?", "给我", "请你", "你可?[要得]", "你(?!记得)", "要",  # lang-check: allow (input to match)
           "那?行", "一定", "千万", "先", "再", "还要", "同时", "然后", "下次", "从(?:现在起|现在开始|今以后|今往后)", "帮忙",  # lang-check: allow (input to match)
           "我?需要你", "我(?:想?要|希望|想让)你", "这[个点]")  # lang-check: allow (input to match)
_ASKS = ("remember", "keep in mind", "(?:don't|do not) forget", "(?:save|add) (?:this )?to (?:your )?memory",
         "memori[sz]e", "make a note(?: of this)?",
         "recuerda", "recordar", "acu[eé]rdate", "ten en cuenta", "no olvides", "guarda (?:esto )?en (?:la )?memoria",
         "souviens-toi", "rappelle-toi", "te souvenir", "garde en t[eê]te", "n'oublie pas",
         "enregistre (?:ceci |[cç]a )?en m[eé]moire",
         "merke? dir(?: bitte)?", "dir merken", "behalte? im kopf", "vergiss nicht", "speichere? (?:das )?im ged[aä]chtnis",
         "记[住下得着好牢](?:一下|(?:了|哦|啊|吧)(?=[\\s:,、。!]))?", "[记存]一下", "(?:别|不要)忘(?:了|记)", "(?:把这个?)?(?:(?:存|保存|记|加)到|[写存加]进)记忆里?",  # lang-check: allow (input to match)
         "(?:覚えて|記憶して)(?:おいて)?(?:ください|くれる)?", "忘れないで", "(?:これを)?メモリに保存して")  # lang-check: allow (input to match)
_LINKS = ("that", "this", "de que", "que", "esto", "de ceci", "ceci", "dass", "das", "这个", "这一?点", "これを")  # lang-check: allow (input to match)
_OPENS = (rf"(?:^|(?<=[.!?]\s)|(?<=[。!?]))(?:[^\S\n]|[¿¡])*"
          rf"(?:(?:(?P<can>{'|'.join(_CAN)})|{'|'.join(_BEFORE)})[^\S\n]*(?:[,、][^\S\n]*)?){{0,6}}")
_ASKED = re.compile(rf"{_OPENS}(?P<asks>{'|'.join(_ASKS)})[\s:,、。]*(?P<link>(?:{'|'.join(_LINKS)})[\s:,、。]*)?", re.MULTILINE)
_ASKED_LAST = re.compile("(?:ことを|を)(?:覚えて|記憶して)(?:おいて)?(?:ください|(?P<can>くれる))?")  # lang-check: allow (input to match)
_OPENED = re.compile(rf"{_OPENS}\Z", re.MULTILINE)
_QUOTED = re.compile(r"[^\S\n]*>")
_FENCED = re.compile(r"^[^\S\n]*(?P<fence>`{3,}|~{3,})[^`\n]*(?:\Z|\n(?:.*?^[^\S\n]*(?P=fence)[`~]*[^\S\n]*$|.*))",
                     re.MULTILINE | re.DOTALL)
_ENDS = re.compile(r"(?P<asks>吗|か)?(?:\s*(?:(?:[!?。;]|\.(?!\w))+|$)|[^\S\n]*\n)")  # lang-check: allow (input to match)


def _folded(text: str) -> str:
    return unicodedata.normalize("NFKC", visible_only(text)).casefold().replace("\u2019", "'")


def own_words(content: str, message: str) -> bool:
    """Whether these are the user's words: in the message they typed, outside quoted lines and fenced code, a sentence
    begins with a request to remember, and this stands right after it word for word, up to the end of a sentence (in
    Japanese also right before it). A question is no request ("Remember that ...?") unless it says "can you". Case, white
    space and closing punctuation don't count. Text pasted without quote marks or a fence can't be told from typed text
    and counts as the user's. It decides a note's review date and whose words it holds (`MemoryRevision.origin`), so
    also what the call after a turn is shown: what a request lets take effect is `decide_write`'s."""
    said, words = _folded(message), "".join(_folded(content).split()).rstrip(".!?。;")

    def past(at: int, step: int) -> int | None:
        """Where the words end that begin at `at`, read forwards or backwards; None when others stand there."""
        for letter in words[::step]:
            while 0 <= at < len(said) and said[at].isspace():
                at += step
            if not 0 <= at < len(said) or said[at] != letter:
                return None
            at += step
        return at

    def asked(begins: int, ends: int | None, can) -> bool:
        """A request that ends its sentence there, on a line that isn't quoted."""
        end = None if ends is None else _ENDS.match(said, ends)
        return end is not None and bool(can or not (end["asks"] or "?" in end[0])) and not _QUOTED.match(
            said, said.rfind("\n", 0, begins) + 1)

    def asked_last(request, at: int | None) -> bool:
        return at is not None and _OPENED.search(said, max(0, at - 80), at + 1) is not None and asked(
            at + 1, request.end(), request["can"])
    typed = _FENCED.sub(lambda block: "\0" * len(block[0]), said)                     # no request begins in a block
    return bool(words) and (any(
        asked(request.start("asks"), past(at, 1), request["can"]) for request in _ASKED.finditer(typed)
        for at in (request.end(), request.start("link")) if at >= 0) or any(
        asked_last(request, past(at - 1, -1)) for request in _ASKED_LAST.finditer(typed)
        for at in (request.start(), request.start() + request[0].index("を"))))  # lang-check: allow (input to match)


def same_but_punctuation(one: str, other: str) -> bool:
    """Whether two texts differ in punctuation, case or white space at most."""
    return _bare(one) == _bare(other)


def _bare(text: str) -> str:
    return "".join(letter for letter in _folded(text) if not letter.isspace() and unicodedata.category(letter)[0] != "P")


def decide_write(write: MemoryWrite, actor: MemoryActor) -> WriteDecision:
    if actor.origin not in {"user", "host", "worker", "extractor"}:
        raise MemoryError("invalid_memory_actor")
    if actor.no_learning or actor.temporary:
        raise MemoryError("learning_disabled")
    if contains_credential(write.content) or (
            write.style_reference and contains_credential_data(write.style_reference.model_dump(mode="json"))):
        raise MemoryError("credentials_not_memory")
    if write.scope.kind == "task":
        raise MemoryError("task_state_is_not_long_term_memory")
    if actor.origin != "user":
        allowed = {
            "project": actor.project_id, "domain": actor.domain_id,
        }
        if write.scope.kind != "global" and write.scope.id != allowed.get(write.scope.kind):
            raise MemoryError("memory_scope_denied")
    sensitive = write.sensitivity
    if sensitive == "unknown" and actor.origin == "user" and write.sensitive_acknowledged:
        sensitive = "sensitive"
    if sensitive_words(write.content + (write.style_reference.model_dump_json() if write.style_reference else "")):
        sensitive = "sensitive"
    import hashlib
    content_digest = hashlib.sha256(normalized_memory(write.content).encode()).hexdigest()
    user_confirmation = actor.origin == "user" or (
        actor.origin == "host" and actor.explicit_save_ref is not None
        and actor.explicit_save_digest == content_digest
        and (write.scope.kind != "global" or actor.allow_global_save)
    )
    if sensitive != "normal" and not (actor.origin == "user" and write.sensitive_acknowledged):
        user_confirmation = False
    # Existing host explicit-save digests bind text only, not this new evidence.
    # Require a user review rather than letting an inferred reference ride along.
    if write.style_reference and (actor.origin != "user" or write.style_reference.interpretation != "confirmed"):
        user_confirmation = False
    auto_noticed = (not user_confirmation and actor.origin == "extractor" and actor.auto_activate_noticed
                    and sensitive == "normal" and not write.style_reference)
    own_note = (not user_confirmation and not auto_noticed and actor.origin == "host"
                and actor.auto_activate_own_notes and write.kind == "experience"
                and write.scope.kind == "global" and sensitive == "normal" and not write.style_reference)
    # INB2: "about you" Arslan writes, present and clean. An edit of an existing entry (supersede, replace)
    # never comes here with these flags set: the executors set them only for a new entry.
    about_you = (not user_confirmation and not auto_noticed and not own_note and actor.origin == "host"
                 and actor.user_present and actor.conversation_clean and write.kind == "preference"
                 and sensitive == "normal" and not write.style_reference)
    if actor.origin == "user" and user_confirmation:
        use_policy, kind = write.use_policy, "user_form"
    elif user_confirmation:
        # The user's own words, always normal here (a sensitive save waits, on this Mac, for the user's answer).
        use_policy, kind = "cloud_allowed" if actor.saves_reach_cloud else "local_only", "explicit_user_request"
    elif auto_noticed or own_note or about_you:
        use_policy = "cloud_allowed" if actor.cloud_memory_default else "local_only"
        kind = "auto_noticed" if auto_noticed else "arslan_note" if own_note else "arslan_about_you"
    else:
        use_policy, kind = "local_only", None
    active = user_confirmation or auto_noticed or own_note or about_you
    # Absence and outside content are named before sensitivity: the chat line's one question (two buttons)
    # is only for a sensitive entry from the user's own present, clean turn, so a page never gets a one-click
    # keep under the reply (INB2).
    reason = None if active else (
        "not_present" if actor.origin == "host" and write.kind == "preference" and not actor.user_present
        else "external_seen" if actor.origin == "host" and write.kind == "preference" and not actor.conversation_clean
        else "sensitive" if sensitive != "normal"
        else "confirmation_required")
    return WriteDecision(
        status="active" if active else "proposed",
        sensitivity=sensitive,
        use_policy=use_policy,
        confirmation_kind=kind,
        reason=reason,
    )


def naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    from datetime import UTC
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
