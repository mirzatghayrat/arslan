"""v0.1.66, #1012's redesign (#1041's verdict): a url's userinfo comes off a card's reason, a machine's label and a step's
`args_summary`, wherever white space splits it, with no host grammar deciding where a url ends.

`card_purpose._authority_off` takes a `scheme://` url's authority to the next `/`, `?` or `#`, the next url's scheme or
the end of the text, white space included, and everything up to its last `@` comes off. A url with no path can take
prose up to a later `@` with it: over-hidden, never leaked. #1012's cases are kept as the floor: every stand-in
userinfo it pinned is gone here too. Stand-in values only (`zz-user:FAKE`, example.invalid, 192.0.2.1).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from server.services import card_purpose
from server.ws import protocol
from tests.server.test_hr3_card_credentials import FORMS, LANGS, LINE, _no_userinfo

ROOT = Path(__file__).resolve().parents[2]

#: (a url as prose may write it, the reason "push to <url> now" as the frame shows it). #1012's cases first.
SPLIT = [
    ("https://zz-user:FAKE part@example.invalid/zz", "push to https://…example.invalid/zz now"),
    ("https://FAKE_tok en@example.invalid", "push to https://…example.invalid now"),
    ("https://zz-user:FAKE", "push to https://… now"),
    ("https://zz-user:FA—KE more@example.invalid/zz", "push to https://…example.invalid/zz now"),
    ("https://zz-user:FA、KE more@example.invalid", "push to https://…example.invalid now"),
    ("https://—zz-user:FAKE more@example.invalid", "push to https://…example.invalid now"),
    ("https://zz-user:FA—KE", "push to https://… now"),
    # New here: a colon and white space, a line break, a tab, and a password with an `@` of its own.
    ("https://zz-user: FAKE@example.invalid/zz", "push to https://…example.invalid/zz now"),
    ("https://zz-user\nFAKE@example.invalid", "push to https://…example.invalid now"),
    ("https://zz-user\tFAKE@example.invalid/zz", "push to https://…example.invalid/zz now"),
    ("https://zz-user:FA@KE@example.invalid/zz", "push to https://example.invalid/zz now"),
]


@pytest.mark.parametrize("url, plain", SPLIT, ids=[
    "user-pass", "token", "no-at", "dash", "cjk-comma", "dash-first", "dash-no-at",
    "colon-space", "newline", "tab", "at-in-password"])
def test_a_userinfo_split_by_white_space_comes_off(url, plain):
    """In the frame's `why` and `remote_host`, and in every title, in every language and form."""
    why = f"push to {url} now"
    frame = protocol.propose_run_command("c", "git", ["push"], why=why, remote_host=why, fingerprints=["SHA256:zz"])
    assert _no_userinfo(frame["why"]) and _no_userinfo(frame["remote_host"]), frame
    assert frame["why"] == frame["remote_host"] == plain
    for lang in LANGS:
        for where in FORMS:
            assert _no_userinfo(card_purpose.phrase(LINE, why, lang=lang, **where)), (lang, where)
        assert _no_userinfo(card_purpose.phrase("uptime", lang=lang, host=why)), lang


@pytest.mark.parametrize("why", [
    "打开http://localhost:3000页面，再用https://zz-user:FAKE@example.invalid推送",
    "check http://web_app:8000—https://zz-user:FAKE@example.invalid/zz",
    "see https://—https://zz-user:FAKE@example.invalid now",
    "see https://example.invalid then https://zz-user FAKE@example.invalid/zz",
])
def test_a_url_glued_after_another_still_loses_its_userinfo(why):
    """#1012 review round 4's cases: an authority ends where the next url's scheme starts, so that url is read too."""
    frame = protocol.propose_run_command("c", "git", ["push"], why=why, remote_host=why, fingerprints=["SHA256:zz"])
    assert _no_userinfo(frame["why"]) and _no_userinfo(frame["remote_host"]), frame
    for lang in LANGS:
        assert _no_userinfo(card_purpose.phrase(LINE, why, lang=lang)), lang


@pytest.mark.parametrize("text", [
    "push to https://example.invalid/zz for zz-user@192.0.2.1",
    "open https://example.invalid, then run the tests",
    "see [docs](https://example.invalid) and (https://example.invalid:8443)",
    "open \"https://example.invalid\" or <https://example.invalid> now",
    "部署到 https://example.invalid/zz，然后通知 zz-ops@example.invalid",
    "no url here, mail zz-ops@example.invalid",
    "zz-user@example.invalid:zz.git",
])
def test_with_no_userinfo_to_take_the_text_is_as_given(text):
    """A url with a path keeps every word after it; one with no `@` before the next `/`, `?`, `#` or url keeps its host.
    An scp-like `user@host:path` and an e-mail address on their own are not urls."""
    assert card_purpose.shown_words(text) == text


@pytest.mark.parametrize("text, shown", [
    ("push to https://example.invalid for zz-user@192.0.2.1", "push to https://…192.0.2.1"),
    ("Start the dev server on http://localhost:3000. Then mail zz-ops@example.invalid",
     "Start the dev server on http://…example.invalid"),
    # No `@`, but a letter after the first `:` of the first word: it may be `user:pass`, so the word goes.
    ("check http://web_app:8000—then the logs", "check http://… the logs"),
])
def test_over_hiding_is_the_cost_and_is_pinned(text, shown):
    """A url with no path runs on to a later `@`: the words between go (marked `…`), the host after the `@` stays. And a
    first word that may be `user:pass` goes whole."""
    assert card_purpose.shown_words(text) == shown


@pytest.mark.parametrize("text", [
    "see https://" + "." * 50_000 + "( now",
    "a" * 100_000 + "://",
    "https://" + "1:" * 50_000,
    "://" * 50_000,
    "ab://" * 30_000,
    "https://" + "a b " * 30_000 + "@x",
])
def test_long_texts_read_in_linear_time(text):
    """No regex search for a scheme (quadratic on a run of letters): `://` is found and read back."""
    start = time.perf_counter()
    card_purpose.shown_words(text)
    assert time.perf_counter() - start < 0.5


def test_args_summary_names_no_userinfo_and_keeps_its_json():
    """#1012's follow-up: the `tool_call` event's `args_summary` (the phone's progress line, the Mac's replay, the run
    log) passes every text value through `shown_words`, then the cut to 200, so a cut can't leave part of one."""
    args = {"command": "git push https://zz-user:FAKE@example.invalid/zz.git main",
            "why": "push to https://zz-user FAKE@example.invalid now", "nested": [{"url": "https://FAKE-token@x.invalid"}],
            "count": 3, "flag": True}
    summary = card_purpose.args_summary(args)
    assert "fake" not in summary.lower()
    assert json.loads(summary) == {"command": "git push https://example.invalid/zz.git main",
                                   "why": "push to https://…example.invalid now",
                                   "nested": [{"url": "https://x.invalid"}], "count": 3, "flag": True}
    long = card_purpose.args_summary({"why": "w" * 190 + " https://zz-user:FAKE@example.invalid"})
    assert len(long) == 200 and "fake" not in long.lower() and "zz-user" not in long


def test_every_tool_call_event_builds_args_summary_this_way():
    """Each place a `tool_call` event is emitted takes `card_purpose.args_summary`, none its own `json.dumps`."""
    for name in ("server/orchestrator/tool_loop.py", "server/orchestrator/tool_batch.py"):
        source = (ROOT / name).read_text(encoding="utf-8")
        assert '"args_summary": json.dumps' not in source, name
        assert "card_purpose.args_summary(args)" in source, name
