import asyncio
from string import Formatter
from types import SimpleNamespace

import pytest

from arslan.models import LLMResponse
from server.db.models import Setting
from server.orchestrator import tool_loop
from server.services import runtime_messages as copy, task_service


def test_runtime_notice_catalog_has_complete_locales_and_placeholders():
    assert set(copy.MESSAGES) == {"en", "zh", "ja", "es", "de", "fr"}
    expected = set(copy.MESSAGES["en"])
    for locale, messages in copy.MESSAGES.items():
        assert set(messages) == expected
        for key, text in messages.items():
            assert text.strip()
            fields = {field for _, field, _, _ in Formatter().parse(text) if field}
            allowed = {"job_interrupted": {"goal"}, "job_not_begun": {"goal"},   # 0.1.42
                       "job_out_of_budget": {"goal", "what", "used", "limit", "steps"},   # 0.1.43
                       "sub_sessions_interrupted": {"count"}, "sub_sessions_stopped_reports": {"count"},   # SUB5a
                       "proactive_goal_followup": {"goal"}, "proactive_goal_scheduled": {"name", "prompt"},   # 0.1.47
                       "proactive_goal_web": {"url"}, "proactive_goal_folder": {"path", "count"},
                       "model_retried": {"attempts", "seconds"},   # 0.1.49
                       "budget_closing_saved": {"reason", "files", "sources"},   # 0.1.50
                       "budget_closing_unsaved": {"reason", "sources"},
                       "budget_closing_changed": {"files"},
                       "budget_closing_changed_only": {"reason", "files", "sources"},
                       "turn_long": {"minutes"},   # K4b
                       "scheduled_once_failed": {"name"},
                       "budget_wrap_up": {"reason"},
                       "basic_mode": {"options", "provider"},   # v0.1.66: a 403 on newer request options
                       "model_access_named": {"model", "provider"},
                       "model_missing_named": {"model", "provider"}, "provider_said": {"text"},
                       "records_done": {"count", "tools"}, "records_saved": {"files"},   # the job's closing
                       "records_done_one": {"tools"},
                       "records_more": {"count"}, "records_left_request": {"request"},
                       "links_not_verified": {"links"},   # K8a
                       "voice_job_done": {"goal"}, "voice_job_ended": {"goal"},   # said in a call
                       "card_credential_write": {"name"},   # #1131
                       "image_refused_named": {"model", "provider"},   # SMART-3
                       "image_refused_slot": {"model", "provider"},
                       "picture_refused_after_steps": {"count"},
                       "goal_blocked": {"round", "met", "unmet", "step"}, "goal_step": {"check"},   # L7-2
                       "goal_blocked_sandbox": {"round", "met", "unmet", "step"},
                       "goal_review": {"met", "rest"}, "goal_budget": {"met", "unmet"},
                       "goal_set": {"objective", "checks", "budget"}, "goal_flagged": {"checks"},   # L7-3
                       "goal_runs_once": {"checks"}, "goal_unjudged": {"met", "rest"},   # L7-5d
                       "goal_started": {"objective"}, "goal_resumed": {"objective"}, "goal_complete": {"objective"},
                       "goal_bad_check": {"line"},   # L7-4: goal_resumed, goal_complete
                       "goal_protected": {"files"},   # L7-5
                       "goal_edited": {"objective", "checks"},   # L7-6
                       "goal_status": {"objective", "status", "round", "checks"},
               "goal_left": {"objective", "status", "round", "back"},   # L7-5h
                       "cut_off_step": {"step"}, "cut_off_files": {"files"}}
            assert fields == allowed.get(key, set())
            if locale != "en":
                assert text != copy.MESSAGES["en"][key]




@pytest.mark.parametrize("locale", list(copy.MESSAGES))
async def test_real_native_empty_answer_uses_saved_ui_language(execution_db, locale):
    async with execution_db() as db:
        db.add(Setting(key="language", value=locale))
        await db.commit()
    class EmptyAdapter:
        async def chat(self, *args, **kwargs):
            return LLMResponse(content="", tool_calls=[], usage={})
    async def no_tools(): return []
    chunks = []
    result = await tool_loop.run_native(system="Synthetic test", user_content="hello 你好",
        history=[], emit=lambda event: None, on_chunk=chunks.append, resolve_tools=no_tools,
        adapter_override=EmptyAdapter(), log_events=False)
    # empty twice: said plainly in the user's language (not "say it another way": the fault is the model's)
    assert result["final"].split("\n")[0] == copy.render("cut_off_empty", locale)
    assert "".join(chunks) == result["final"]




async def test_locale_is_task_bound_and_does_not_read_secret_settings(monkeypatch):
    def forbidden(): raise AssertionError("Task-local notice must not read the database")
    monkeypatch.setattr(copy.db_session, "AsyncSessionLocal", forbidden)
    async def child(locale):
        token = task_service._current.set(SimpleNamespace(spec=SimpleNamespace(locale=locale), closed=False))
        try:
            await asyncio.sleep(0)
            return await copy.selected_locale()
        finally:
            task_service._current.reset(token)
    assert await asyncio.gather(*(child(locale) for locale in copy.MESSAGES)) == list(copy.MESSAGES)


@pytest.mark.parametrize("stored,expected", [(None, "en"), ("fr-CA", "fr"), ("ja_JP", "ja"),
    ("Chinese (Simplified)", "zh"), ("Japanese", "ja"), ("German", "de"), ("unknown", "en")])
async def test_default_and_regional_language_normalization(execution_db, stored, expected):
    if stored is not None:
        async with execution_db() as db:
            db.add(Setting(key="language", value=stored))
            await db.commit()
    assert await copy.selected_locale() == expected


@pytest.mark.parametrize("stored,expected", [("Chinese (Simplified)", "zh"), ("Japanese", "ja"), ("German", "de")])
async def test_real_task_uses_same_legacy_language_normalization(execution_db, stored, expected):
    from server.services import personal_context as pc
    async with execution_db() as db:
        db.add(Setting(key="language", value=stored))
        await db.commit()
    seen = []
    async def body(conversation, message, emit):
        seen.append(await copy.selected_locale())
        return "Synthetic result"
    with pc.bind(pc.TaskMemoryContext(task_id="locale-task", run_id="initial", conversation_id="locale-task")):
        await task_service.run_turn(body, "locale-task", "Synthetic task", lambda event: None)
    assert seen == [expected]


async def test_failed_settings_read_has_safe_default_but_cancellation_propagates(monkeypatch):
    from sqlalchemy.exc import OperationalError
    def failed(): raise OperationalError("private statement", {}, RuntimeError("private storage failure"))
    monkeypatch.setattr(copy.db_session, "AsyncSessionLocal", failed)
    assert await copy.selected_locale() == "en"
    def cancelled(): raise asyncio.CancelledError
    monkeypatch.setattr(copy.db_session, "AsyncSessionLocal", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await copy.selected_locale()
