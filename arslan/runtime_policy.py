"""Bounded native-loop policy, independent of model prose and UI language.

These classifications do not grant tool access or certify a successful effect.
Write retry decisions belong to the durable action journal, never this policy.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import StrEnum

import httpx


class FailureKind(StrEnum):
    RETRYABLE = "retryable"
    INPUT_REQUIRED = "input_required"
    DENIED = "denied"
    PERMANENT = "permanent"
    UNCERTAIN = "uncertain"


def exception_kind(exc: Exception) -> FailureKind:
    """Only known transport failures merit automatic model-request retries."""
    if isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.NetworkError)):
        return FailureKind.RETRYABLE
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in {408, 425, 429, 500, 502, 503, 504}:
            return FailureKind.RETRYABLE
        if status in {401, 403}:
            return FailureKind.DENIED
        if status in {400, 413, 415, 422}:
            return FailureKind.INPUT_REQUIRED
    if isinstance(exc, PermissionError):
        return FailureKind.DENIED
    if isinstance(exc, (ValueError, TypeError)):
        return FailureKind.INPUT_REQUIRED
    return FailureKind.PERMANENT


def tool_failure(result: dict) -> FailureKind | None:
    if result.get("ok"):
        return None
    declared = result.get("failure_kind")
    if isinstance(declared, str) and declared in set(FailureKind):
        return FailureKind(declared)
    code = str(result.get("code") or result.get("error_code") or "").casefold()
    if code in {"task_reconciliation_required", "task_action_uncertain"}:
        return FailureKind.UNCERTAIN
    if code in {"credentials_not_tool_data", "permission_denied", "grant_revoked", "tool_unavailable"}:
        return FailureKind.DENIED
    if code in {"invalid_arguments", "invalid_arguments_json", "missing_input", "connection_required"}:
        return FailureKind.INPUT_REQUIRED
    if code in {"timeout", "rate_limit", "temporarily_unavailable"}:
        return FailureKind.RETRYABLE
    # Compatibility descriptions are classified for diagnosis only. A phrase
    # cannot authorize automatic tool retries or widen a permission.
    text = str(result.get("error") or "").casefold()
    if any(word in text for word in ("declined", "permission", "not available", "confirmation")):
        return FailureKind.DENIED
    if any(word in text for word in ("not configured", "missing", "invalid argument")):
        return FailureKind.INPUT_REQUIRED
    if any(word in text for word in ("timed out", "timeout", "rate limit", "temporarily")):
        return FailureKind.RETRYABLE
    return FailureKind.PERMANENT


# What changes between two runs of the same stuck command without being progress: timestamps, clock times, durations
# ("1 failed in 1.42s", "Ran 3 tests in 0.002s") and memory addresses. The lookbehinds keep a file's line:column
# ("app.py:12:34") and a value glued to a word out of it. Timestamps first, so their time part goes with them.
_VOLATILE = (
    re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"),
    # An eslint position ("  12:34  error  ...": indented line start, line:col, severity word) is not a clock time.
    re.compile(r"(?m)(?P<keep>^[ \t]+\d+:\d+(?=[ \t]+(?:error|warning|warn|info)\b))"
               r"|(?<![\w.:/-])\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?\b"),
    re.compile(r"(?<![\w.:/-])\d+(?:\.\d+)?\s?(?:ms|s|secs?|seconds|m|min)\b"),
    re.compile(r"\b0x[0-9a-fA-F]{6,}\b"),
)


def _stable(text: str) -> str:
    for pattern in _VOLATILE:
        text = pattern.sub(lambda m: m.group(0) if m.groupdict().get("keep") else "#", text)
    return text


@dataclass
class ProgressPolicy:
    """Detect a loop that makes no progress (K4a, v0.1.63): the same returned evidence 4 times (a new
    result resets that streak; 12 times for a call that can change something), or the same failing call — tool, arguments, error and output — 3 times.

    Different failures don't add up: five blocked sites in a row are five calls, not one stuck step
    (web_extract's errors don't carry the URL, so the error alone can't tell them apart), and a check rerun
    after an edit that prints something new is not the same failure (a failed command's error is only its exit
    code; durations, clock times, timestamps and addresses in the output are masked). A failure with no output
    is fingerprinted as before. A call that succeeds forgets its own earlier failures (the same tool and arguments):
    refused, read, written is progress, however often. Before K4a any 4 failures in a row stopped the loop. Counters
    contain only hashes and structural classifications; global budgets remain the ultimate bounds.

    Reads and acting calls (the caller says which: `acts`) are counted apart, so neither uses up the other's limit:
    presses that return the same text don't end the turn at the next read. A new result from either starts both again.
    Known limits: a page that changed while its text didn't counts as no progress; a screenshot's file name carries
    the time, so it always counts as new.
    """
    max_stalled: int = 4
    # 12 is a guess. If real data (`stopped_by` on receipts and task events) shows ONE false stop of this class (the
    # page was in fact changing), don't raise it: drop the stop by result text for acting calls, and keep only the
    # request, tool-call and time limits.
    max_stalled_actions: int = 12
    max_same_failure: int = 3
    stalled: int = 0                                 # reads
    stalled_actions: int = 0
    observations: int = 0
    seen: set[str] = field(default_factory=set)
    failures: dict[str, int] = field(default_factory=dict)
    last_failure: FailureKind | None = None
    _failed_call: str | None = field(default=None, repr=False)
    _failed_as: dict[str, set[str]] = field(default_factory=dict, repr=False)      # a call's failures, for its success
    acted: bool = False                              # the last observation: a successful call that can change something
    times: int = 0                                   # how often its result was seen (one from before a resume: once)
    _times: dict[str, int] = field(default_factory=dict, repr=False)

    def observe(self, tool: str, arguments: dict, result: dict, *, acts: bool = False) -> bool:
        """`acts`: the call can change something (its effect, as the action journal records it, is not a read)."""
        self.observations += 1
        self.acted = False
        self.last_failure = tool_failure(result)
        same = hashlib.sha256(json.dumps([tool, arguments], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                         default=str).encode()).hexdigest()
        if self.last_failure is not None:
            failed = [tool, arguments, str(result.get("error") or result.get("code") or "")]
            # A command's error is a bare "exit code 1": its output tells an edited, rerun check apart from a stuck one.
            output = [_stable(str(result.get(key) or "")) for key in ("stdout", "stderr")]
            if any(output):
                failed.append(hashlib.sha256(json.dumps(output, ensure_ascii=False).encode()).hexdigest())
            call = json.dumps(failed, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
            self._failed_call = hashlib.sha256(call.encode()).hexdigest()
            self.failures[self._failed_call] = self.failures.get(self._failed_call, 0) + 1
            self._failed_as.setdefault(same, set()).add(self._failed_call)
            return False
        for failed_call in self._failed_as.pop(same, ()):
            self.failures.pop(failed_call, None)
        self._failed_call = None
        self.acted = acts
        evidence = result
        if tool == "web_extract" and isinstance(result.get("source"), dict):
            # Refetching identical evidence is not progress merely because the
            # receipt has a newer clock value. Keep URL, text, scope and all
            # other fields; do not mutate the actual provenance shown to users.
            evidence = {**result, "source": {
                key: value for key, value in result["source"].items()
                if key != "retrieved_at"
            }}
        encoded = json.dumps([tool, evidence], ensure_ascii=False,
                             sort_keys=True, separators=(",", ":"), default=str)
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        novel = digest not in self.seen
        self.times = self._times[digest] = self._times.get(digest, int(not novel)) + 1
        self.seen.add(digest)
        if novel:
            self.stalled = self.stalled_actions = 0
        elif acts:
            self.stalled_actions += 1
        else:
            self.stalled += 1
        return novel

    @property
    def count(self) -> int:
        """How far the last observation is toward its stop: the same failing call, or the same result."""
        if self._failed_call:
            return self.failures[self._failed_call]
        return self.stalled_actions if self.acted else self.stalled

    @property
    def limit(self) -> int:
        if self._failed_call:
            return self.max_same_failure
        return self.max_stalled_actions if self.acted else self.max_stalled

    @property
    def stopped_by(self) -> str | None:
        """Which of the three limits was reached; a label to count by (the task's reason is the same for all three)."""
        if any(n >= self.max_same_failure for n in self.failures.values()):
            return "no_progress_failures"
        if self.stalled_actions >= self.max_stalled_actions:
            return "no_progress_actions"
        return "no_progress_reads" if self.stalled >= self.max_stalled else None

    @property
    def stopped(self) -> bool:
        return self.stopped_by is not None


def bounded_history(history: list[dict], *, max_chars: int = 64_000,
                    preserve_tail: int = 0, size_of=None, trim_to: int | None = None) -> tuple[list[dict], bool]:
    """Drop only old complete turns, preserving native provider-content pairs.

    This is reference retention, not a semantic summarizer. Durable task progress
    remains separately recoverable. The most recent group is retained even when
    it exceeds this soft bound; truncating an opaque provider block is unsafe.
    A caller may group a bounded batch of newly returned tool messages so each
    reaches the model once. This is not permanent pinning; the next call must
    explicitly request protection again. Native provider pairs remain intact.

    0.1.49: a neutral tool-call group (assistant tool_calls + its tool records,
    arslan/llm/trajectory.py) is one unit too; `size_of` measures a group as it
    will be sent (the caller's rendering), defaulting to its JSON length.

    K4a: with `trim_to`, a history over `max_chars` is trimmed down to `trim_to` in one go, not just under
    `max_chars`. A caller that keeps the trimmed history then grows it again for a while: on a provider
    that caches the prompt's prefix, the cache breaks once per chunk instead of on every step.
    """
    from arslan.llm import trajectory
    if type(preserve_tail) is not int or not 0 <= preserve_tail <= len(history):
        raise ValueError("invalid history tail")
    groups: list[list[dict]] = []
    index = 0
    while index < len(history):
        item = history[index]
        content = item.get("content")
        is_provider = (item.get("role") == "assistant" and isinstance(content, list)
                       and any(isinstance(part, dict) and part.get("type") == "provider_content"
                               for part in content))
        if is_provider and index + 1 < len(history):
            groups.append(history[index:index + 2])
            index += 2
        elif trajectory.is_call_group_start(item):
            group = trajectory.groups(history[index:])[0]
            groups.append(group)
            index += len(group)
        elif item.get("_status") and groups:
            groups[-1] = [*groups[-1], item]        # a step's status goes with its step: alone it would be the newest unit
            index += 1
        else:
            groups.append([item])
            index += 1
    if preserve_tail:
        tail, count = [], 0
        while groups and count < preserve_tail:
            group = groups.pop()
            tail.append(group)
            count += len(group)
        groups.append([item for group in reversed(tail) for item in group])

    def measure(group):
        return size_of(group) if size_of else len(json.dumps(group, ensure_ascii=False, default=str))

    def keep(bound):
        total, kept, shrunk = 0, [], False
        for group in reversed(groups):
            if not kept and not preserve_tail:
                # The newest unit is always kept. An unprotected neutral call group
                # that alone exceeds the bound sheds its oldest results' bodies
                # (explicit notice, pairing intact). A protected tail is delivered whole.
                fitted = trajectory.shrink_group(group, max_chars, measure)
                shrunk = fitted is not group
                group = fitted
            size = measure(group)
            if kept and total + size > bound:
                break
            kept.append(group)
            total += size
        return kept, shrunk

    kept, shrunk = keep(max_chars)
    if trim_to is not None and trim_to < max_chars and len(kept) < len(groups):
        kept, shrunk = keep(trim_to)
    result = [item for group in reversed(kept) for item in group]
    return result, shrunk or len(result) != len(history)
