import asyncio
import json

import httpx
import pytest

from arslan.execution_budget import Budget, BudgetExceeded, Limits, current, scope
from arslan.models import LLMResponse
from arslan.runtime_policy import FailureKind, ProgressPolicy, bounded_history, exception_kind, tool_failure
from server.orchestrator import answer_salvage, tool_loop
from server.services import task_service
from server.services.task_repository import TaskError


def call(index, name="fixture_read"):
    return {"id": str(index), "type": "function",
            "function": {"name": name, "arguments": {"index": index}}}


async def tools():
    return [{"key": "fixture_read", "description": "Read one synthetic fixture"}]


async def test_more_than_eight_rounds_finish_within_one_shared_budget(monkeypatch):
    seen = []
    class Adapter:
        async def chat(self, system, user, **kwargs):
            current().model_request(100)
            index = current().model_requests
            assert kwargs["tools"] is not None
            return LLMResponse(usage={}, content="Verified eleven inputs." if index == 12 else "",
                               tool_calls=[] if index == 12 else [call(index)])
    class Executor:
        async def execute(self, arguments):
            seen.append((current().id, arguments["index"]))
            return {"ok": True, "external": False, "summary": str(arguments["index"])}
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Adapter())
    monkeypatch.setitem(tool_loop.EXECUTORS, "fixture_read", Executor())
    with scope(Budget(Limits(model_requests=16, tool_calls=15))) as budget:
        result = await tool_loop.run_native(system="s", user_content="Read eleven inputs", history=[],
            resolve_tools=tools, emit=lambda event: None, on_chunk=lambda text: None)
        assert budget.model_requests == 12 and budget.tool_calls == 11
        assert all(identity == budget.id for identity, _ in seen)
    assert result["final"] == "Verified eleven inputs."
    assert result["stop_reason"] is None


async def test_repeated_identical_work_stops_without_language_markers(monkeypatch):
    calls = []
    class Adapter:
        async def chat(self, system, user, **kwargs):
            current().model_request(100)
            if kwargs["tools"] is None:
                assert "no progress" in user and "no progress" not in system   # 0.1.50: <agent_status>
                return LLMResponse(usage={}, content="One source verified; remaining coverage is blocked.")
            return LLMResponse(usage={}, content="", tool_calls=[call(1)])
    class Executor:
        async def execute(self, arguments):
            calls.append(arguments)
            return {"ok": True, "external": False, "summary": "same evidence"}
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Adapter())
    monkeypatch.setitem(tool_loop.EXECUTORS, "fixture_read", Executor())
    monkeypatch.setattr(task_service, "_READ_TOOLS", task_service._READ_TOOLS | {"fixture_read"})   # 4, not 12
    result = await tool_loop.run_native(system="s", user_content="Read evidence", history=[],
        resolve_tools=tools, emit=lambda event: None, on_chunk=lambda text: None)
    assert len(calls) == 5
    assert result["stop_reason"] == "task_no_progress"
    assert "blocked" in result["final"]


async def test_multiple_calls_cannot_exceed_shared_tool_budget_and_are_serial(monkeypatch):
    executed, in_flight = [], 0
    class Adapter:
        async def chat(self, *args, **kwargs):
            current().model_request(100)
            return LLMResponse(usage={}, content="", tool_calls=[call(i) for i in range(4)])
    class Executor:
        async def execute(self, arguments):
            nonlocal in_flight
            in_flight += 1
            assert in_flight == 1
            await asyncio.sleep(0)
            executed.append(arguments["index"])
            in_flight -= 1
            return {"ok": True, "external": False, "summary": str(arguments["index"])}
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Adapter())
    monkeypatch.setitem(tool_loop.EXECUTORS, "fixture_read", Executor())
    with scope(Budget(Limits(tool_calls=2))) as budget:
        # 0.1.49 completion first: crossing the hard tool budget inside a batch no
        # longer aborts the turn with an empty reply; the rest of the batch is
        # recorded as not run and the turn delivers what it gathered.
        result = await tool_loop.run_native(system="s", user_content="Read", history=[],
            resolve_tools=tools, emit=lambda event: None, on_chunk=lambda text: None)
        assert budget.tool_calls == 2
    assert executed == [0, 1]
    assert [t["result"].get("code") for t in result["tool_trace"][2:4]] == ["task_budget_exhausted"] * 2
    assert result["final"] and result["stop_reason"] == "task_budget_exhausted"


@pytest.mark.parametrize("error,retries", [(TimeoutError(), 2), (ValueError("bad input"), 1),
    (PermissionError("denied"), 1), (TaskError("task_attempt_stale"), 1)])
async def test_only_transient_model_errors_retry(monkeypatch, error, retries):
    seen = []
    class Adapter:
        async def chat(self, *args, **kwargs):
            seen.append(True)
            raise error
    with pytest.raises(type(error)):
        await answer_salvage._chat_retry(Adapter(), "s", "u")
    assert len(seen) == retries


@pytest.mark.parametrize("error", [BudgetExceeded("model_requests"), TaskError("task_attempt_stale")])
@pytest.mark.parametrize("salvage", ["plain", "findings"])
async def test_answer_salvage_never_swallows_runtime_control(monkeypatch, error, salvage):
    class Adapter:
        async def chat(self, *args, **kwargs):
            raise error
    with pytest.raises(type(error)):
        if salvage == "plain":
            await answer_salvage._salvage_plain(Adapter(), "s", "u", history=[])
        else:
            await answer_salvage._synthesize_from_findings(Adapter(), "s", "u", [
                {"tool": "read", "result": {"ok": True, "text": "synthetic evidence"}}], history=[])


def test_failure_kinds_are_diagnostic_not_permission_grants():
    assert exception_kind(httpx.ConnectError("offline")) == FailureKind.RETRYABLE
    response = httpx.Response(429, request=httpx.Request("GET", "https://fixture.invalid"))
    assert exception_kind(httpx.HTTPStatusError("rate limited", request=response.request, response=response)) == FailureKind.RETRYABLE
    assert tool_failure({"ok": False, "code": "task_reconciliation_required"}) == FailureKind.UNCERTAIN
    assert tool_failure({"ok": False, "failure_kind": {"untrusted": "retryable"}}) == FailureKind.PERMANENT
    assert tool_failure({"ok": True}) is None


def test_progress_hashes_survive_reconstruction_without_storing_inputs():
    first = ProgressPolicy()
    assert first.observe("read", {"path": "fixture"}, {"ok": True, "text": "evidence"})
    second = ProgressPolicy(seen=set(first.seen))
    assert not second.observe("read", {"path": "fixture"}, {"ok": True, "text": "evidence"})
    assert second.stalled == 1
    assert all(len(value) == 64 and "fixture" not in value for value in second.seen)


def test_refetch_clock_alone_is_not_progress_and_receipt_is_preserved():
    policy = ProgressPolicy(max_stalled=2)
    first = {"ok": True, "text": "same", "source": {
        "url": "https://example.com/source", "retrieved_at": "first", "truncated": False}}
    assert policy.observe("web_extract", {}, first)
    for timestamp in ("second", "third"):
        result = {**first, "source": {**first["source"], "retrieved_at": timestamp}}
        assert not policy.observe("web_extract", {}, result)
        assert result["source"]["retrieved_at"] == timestamp
    assert policy.stopped
    assert first["source"]["retrieved_at"] == "first"
    assert policy.observe("web_extract", {}, {**first, "text": "new evidence"})
    assert not policy.stopped


@pytest.mark.parametrize("field,value", [("url", "https://example.com/other"), ("truncated", True)])
def test_refetch_scope_changes_remain_progress(field, value):
    policy = ProgressPolicy()
    result = {"ok": True, "text": "same", "source": {
        "url": "https://example.com/source", "retrieved_at": "first", "truncated": False}}
    assert policy.observe("web_extract", {}, result)
    assert policy.observe("web_extract", {}, {**result, "source": {**result["source"], field: value}})


def test_compaction_preserves_opaque_provider_and_response_pair():
    opaque = {"role": "assistant", "content": [{"type": "provider_content", "provider": "gemini",
              "parts": [{"functionCall": {"name": "read"}, "thoughtSignature": "opaque-fixture"}]}]}
    response = {"role": "user", "content": [{"type": "function_response", "name": "read", "response": {"result": "ok"}}]}
    kept, compacted = bounded_history([{"role": "user", "content": "x" * 1000}, opaque, response], max_chars=10)
    assert compacted and kept == [opaque, response]
    assert kept[0] is opaque and kept[1] is response


# ── K4a: no progress = the same result 4 times, or the same failing call 3 times ──────────────

FAIL = {"ok": False, "error": "fetch failed: http 403"}


def test_the_same_failing_call_three_times_stops():
    policy = ProgressPolicy()
    for _ in range(2):
        policy.observe("web_extract", {"url": "https://a.test"}, FAIL)
        assert not policy.stopped
    policy.observe("web_extract", {"url": "https://a.test"}, FAIL)
    assert policy.stopped and (policy.count, policy.limit) == (3, 3)


def test_different_failures_do_not_add_up():
    """Five blocked sites in a row are five different calls, not one stuck step (web_extract's errors
    don't carry the URL, so the error alone can't tell them apart)."""
    policy = ProgressPolicy()
    for site in "abcde":
        policy.observe("web_extract", {"url": f"https://{site}.test"}, FAIL)
    assert not policy.stopped


def test_the_same_result_four_times_still_stops_and_a_failure_does_not_reset_it():
    policy = ProgressPolicy()
    assert policy.observe("read", {"i": 1}, {"ok": True, "text": "same"})
    for i in range(2):
        assert not policy.observe("read", {"i": i + 2}, {"ok": True, "text": "same"})
    policy.observe("read", {"i": 9}, FAIL)                       # neither adds to the streak nor resets it
    assert policy.stalled == 2 and not policy.stopped
    for i in range(2):
        policy.observe("read", {"i": i + 5}, {"ok": True, "text": "same"})
    assert policy.stopped and (policy.count, policy.limit) == (4, 4)


def test_the_progress_note_counts_against_the_limit_that_applies():
    policy = ProgressPolicy()
    policy.observe("web_extract", {"url": "https://a.test"}, FAIL)
    policy.observe("web_extract", {"url": "https://a.test"}, FAIL)
    assert "2 of 3" in tool_loop._progress_note(policy)
    policy.observe("read", {"i": 1}, {"ok": True, "text": "same"})
    policy.observe("read", {"i": 2}, {"ok": True, "text": "same"})
    policy.observe("read", {"i": 3}, {"ok": True, "text": "same"})
    assert "2 of 4" in tool_loop._progress_note(policy)



# ── K4a: a failing command whose output changed is progress (edit, then rerun the same check) ──

RUN = {"command": "pytest -q tests/test_x.py"}


def _run_failed(stdout="", stderr=""):
    return {"ok": False, "exit_code": 1, "stdout": stdout, "stderr": stderr, "error": "exit code 1"}


def test_the_same_check_failing_with_different_output_each_time_is_not_stuck():
    """Fix a file, rerun the same check, still red but further along: three runs, three outputs."""
    policy = ProgressPolicy()
    for n in range(3):
        policy.observe("run_command", RUN, _run_failed(stdout=f"{3 - n} failed"))
    assert not policy.stopped and policy.count == 1


def test_a_changed_stderr_alone_is_progress_too():
    policy = ProgressPolicy()
    for n in range(3):
        policy.observe("run_command", RUN, _run_failed(stdout="1 failed", stderr=f"line {n}"))
    assert not policy.stopped


def test_the_same_check_failing_with_the_same_output_three_times_stops():
    policy = ProgressPolicy()
    for _ in range(2):
        policy.observe("run_command", RUN, _run_failed(stdout="1 failed", stderr="E assert 1 == 2"))
        assert not policy.stopped
    policy.observe("run_command", RUN, _run_failed(stdout="1 failed", stderr="E assert 1 == 2"))
    assert policy.stopped and (policy.count, policy.limit) == (3, 3)


@pytest.mark.parametrize("result", [_run_failed(), {"ok": False, "error": "exit code 1"},
                                    {**_run_failed(), "stdout": None, "stderr": None}, FAIL])
def test_a_failure_with_no_output_counts_exactly_as_before(result):
    """No output: the fingerprint is the pre-fix (tool, arguments, error) hash, so it stops on the third."""
    import hashlib
    before = hashlib.sha256(json.dumps(["run_command", RUN, str(result.get("error"))], ensure_ascii=False,
                                       sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    policy = ProgressPolicy()
    for _ in range(3):
        policy.observe("run_command", RUN, result)
    assert policy.failures == {before: 3} and policy.stopped


# Output that differs only in a duration, a clock time, a timestamp or an address is the same failure.

def _three_runs(outputs, stream="stdout"):
    policy = ProgressPolicy()
    for text in outputs:
        policy.observe("run_command", RUN, _run_failed(**{stream: text}))
    return policy


@pytest.mark.parametrize("outputs", [
    [f"F\nE assert 3 == 4\n1 failed in {t}" for t in ("1.42s", "0.98s", "2.07s")],
    [f"F\n1 failed, 2 passed in {t} (0:00:0{n})" for n, t in enumerate(("1.42s", "1.5 s", "3s"))],
    [f"FAIL: test_x\nRan 3 tests in {t}\nFAILED (failures=1)" for t in ("0.002s", "0.013s", "0.001s")],
    [f"build failed after {t}" for t in ("812ms", "95 ms", "1.2 sec")],
    [f"[{t}] error: connection refused" for t in ("09:41:07", "09:41:12.5", "9:42")],
    [f"{t} ERROR job failed" for t in ("2026-11-14T09:41:07Z", "2026-11-15 10:02:33.120+00:00",
                                        "2026-11-16T00:00:01")],
    [f"<object at {a}> is not callable" for a in ("0x10a3f2c40", "0x7f9b1c2e00", "0xdeadbeef01")],
])
def test_the_same_failure_differing_only_in_volatile_tokens_stops(outputs):
    assert _three_runs(outputs).stopped


@pytest.mark.parametrize("outputs", [
    [f"F\nE assert {n} == 4\n1 failed in 1.42s" for n in (1, 2, 3)],
    [f"src/app.py:{n}:15: E501 line too long" for n in (10, 11, 12)],
    [f"error at offset 0x{n}" for n in ("1f", "2a", "3c")],
    [f"KeyError: 'cache_{n}s'" for n in (1, 2, 3)],
])
def test_real_values_in_the_output_still_count_as_different(outputs):
    assert not _three_runs(outputs).stopped


def test_a_duration_only_in_stderr_is_masked_too_and_the_repeat_stops():
    """The masks must run over stderr as well as stdout (a stdout-only mask would see three different hashes)."""
    policy = ProgressPolicy()
    for t in ("1.42s", "0.98s", "2.07s"):
        policy.observe("run_command", RUN, _run_failed(stdout="1 failed", stderr=f"E assert 1 == 2\nran in {t}"))
    assert policy.stopped and (policy.count, policy.limit) == (3, 3)


def test_eslint_positions_are_real_values_not_clock_times():
    """eslint prints `  12:34  error  ...`; runs failing at different positions are not the same stuck step."""
    outputs = [f"/src/a.js\n  {n}:{n + 20}  error  'x' is not defined  no-undef\n\n1 problem" for n in (3, 12, 41)]
    assert not _three_runs(outputs).stopped
    assert not _three_runs(outputs, stream="stderr").stopped


@pytest.mark.parametrize("text", ["failed at 12:34:56", "(0:00:02) failed", "failed at 09:15", "  09:15 failed"])
def test_clock_times_are_still_masked(text):
    from arslan.runtime_policy import _stable
    assert "#" in _stable(text) and "09:15" not in _stable(text)

# ── K4a gate (DeepSeek T2): trim the in-turn history in chunks, not one message per step ───────

def _groups(n, size=1000):
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": "x" * size} for i in range(n)]


def test_over_the_bound_the_history_is_trimmed_down_to_the_lower_mark():
    history = _groups(10)                                         # about 10k characters
    kept, trimmed = bounded_history(history, max_chars=8_000, trim_to=4_000)
    assert trimmed and len(json.dumps(kept, ensure_ascii=False)) <= 4_000
    under, untouched = bounded_history(_groups(5), max_chars=8_000, trim_to=4_000)
    assert not untouched and len(under) == 5                      # under the bound: nothing changes
    old, _ = bounded_history(history, max_chars=8_000)            # without trim_to: as before
    assert 4_000 < len(json.dumps(old, ensure_ascii=False)) <= 8_000


def test_a_call_that_then_succeeds_forgets_its_earlier_failures():
    """Refused, read, written, round after round: each round makes progress, so nothing adds up."""
    policy, args = ProgressPolicy(), {"path": "state.json", "content": "{}"}
    refused = {"ok": False, "error": "changed since", "code": "changed_file"}
    for i in range(5):
        policy.observe("write_file", args, refused)
        assert policy.count == 1 and not policy.stopped
        policy.observe("read_file", {"path": "state.json"}, {"ok": True, "content": f"run {i}"})
        policy.observe("write_file", args, {"ok": True, "path": "state.json"}, acts=True)
        assert not policy.stopped


def test_another_calls_success_forgets_nothing():
    policy = ProgressPolicy()
    refused = {"ok": False, "error": "changed since", "code": "changed_file"}
    for i in range(3):
        assert not policy.stopped
        policy.observe("write_file", {"path": "a", "content": "x"}, refused)
        policy.observe("read_file", {"path": "a"}, {"ok": True, "content": f"{i}"})
        policy.observe("write_file", {"path": "a", "content": "other"}, {"ok": True, "n": i}, acts=True)
        policy.observe("edit_file", {"path": "a", "content": "x"}, {"ok": True, "n": i}, acts=True)
    assert policy.stopped_by == "no_progress_failures"


def test_a_success_forgets_its_own_failures_and_no_other_calls():
    """Both calls have failed when one succeeds."""
    policy = ProgressPolicy()
    a, b = ({"path": name, "content": "x"} for name in "ab")
    refused = {"ok": False, "error": "changed since", "code": "changed_file"}
    for args in (a, a, b):
        policy.observe("write_file", args, refused)
    policy.observe("write_file", b, {"ok": True, "path": "b"}, acts=True)
    policy.observe("write_file", b, refused)
    assert policy.count == 1 and not policy.stopped
    policy.observe("write_file", a, refused)
    assert policy.count == 3 and policy.stopped_by == "no_progress_failures"


def test_every_failure_of_the_call_is_forgotten_whatever_it_said():
    policy, args = ProgressPolicy(), {"command": "make"}
    for said in ("one", "two"):
        for _ in range(2):
            policy.observe("run_command", args, {"ok": False, "error": "exit code 1", "stderr": said})
    policy.observe("run_command", args, {"ok": True, "stdout": "built"})
    assert policy.failures == {}
