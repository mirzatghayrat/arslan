"""Memory input contracts and trusted caller policy; model text is never authority."""
import hashlib
import re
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
    cloud_memory_allowed: bool = False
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


def own_words(write: MemoryWrite, actor: MemoryActor) -> bool:
    """Whether these are the user's words: written in the app, or, word for word, what the user's message asked to
    remember. Whose words they are, not whether they take effect: that is `decide_write`'s."""
    return actor.origin == "user" or (
        actor.origin == "host" and actor.explicit_save_digest is not None
        and actor.explicit_save_digest == hashlib.sha256(normalized_memory(write.content).encode()).hexdigest())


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
    user_confirmation = own_words(write, actor) and (actor.origin == "user" or (
        actor.explicit_save_ref is not None and (write.scope.kind != "global" or actor.allow_global_save)))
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
        use_policy = "cloud_allowed" if actor.cloud_memory_allowed else "local_only"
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
