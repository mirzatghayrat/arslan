import httpx
import pytest
from fastapi import FastAPI

from arslan.companion.contracts import TaskSpec
from server import auth
from server.api.tasks import router
from server.services.task_repository import repository


@pytest.fixture
async def api(execution_db, monkeypatch):
    monkeypatch.setattr(auth, "active_token", lambda: "synthetic-task-token")
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                headers={"Authorization": "Bearer synthetic-task-token"}) as client:
        yield client


async def seed():
    spec = TaskSpec.model_validate({
        "id": "api-task", "scope": {"kind": "task", "owner_id": "local", "task_id": "api-task"},
        "instruction": "Prepare a result", "locale": "en",
        "acceptance": [{"id": "review", "description": "Review result", "evaluator": "human"}],
    })
    async with repository() as repo:
        row = await repo.create(spec, "api-conversation")
        return await repo.start("api-task", row["version"])


async def test_task_reads_require_auth(api):
    initial = await seed()
    async with repository() as repo:
        await repo.prepare_action("api-task", initial["state"]["run_id"], tool_key="synthetic_write",
                                  arguments={"private_business_text": "not returned"}, effect="external_write")
    detail = (await api.get("/api/v1/tasks/api-task")).json()
    assert detail["actions"] and "not returned" not in str(detail) and "intent_hash" not in str(detail)
    assert (await api.get("/api/v1/tasks", headers={"Authorization": "Bearer wrong"})).status_code == 401
    assert len((await api.get("/api/v1/tasks?conversation_id=api-conversation")).json()) == 1
    assert (await api.get("/api/v1/tasks?conversation_id=other")).json() == []
    assert (await api.get("/api/v1/tasks/unknown")).status_code == 404
    assert (await api.get("/api/v1/tasks/api-task/events?after=999")).status_code == 422


async def test_global_ongoing_list_excludes_terminal_tasks(api):
    initial = await seed()
    rows = (await api.get("/api/v1/tasks?active_only=true")).json()
    assert [row["spec"]["id"] for row in rows] == ["api-task"]
    async with repository() as repo:
        await repo.cancel("api-task", expected_version=initial["version"])
    assert (await api.get("/api/v1/tasks?active_only=true")).json() == []
    assert len((await api.get("/api/v1/tasks")).json()) == 1


async def test_list_can_be_limited_to_background_jobs_and_reports_the_driver(api):
    """0.1.42: the sidebar lists only background jobs, not every chat turn."""
    async def make(task_id, driver):
        spec = TaskSpec.model_validate({
            "id": task_id, "scope": {"kind": "task", "owner_id": "local", "task_id": task_id},
            "instruction": "Do it", "locale": "en",
            "acceptance": [{"id": "review", "description": "Review", "evaluator": "human"}]})
        async with repository() as repo:
            await repo.create(spec, "c", privacy={"driver": driver} if driver else {})

    await make("chat-turn", {"kind": "host"})
    await make("job", {"kind": "background"})
    await make("legacy", None)                       # rows written before drivers were recorded
    everything = (await api.get("/api/v1/tasks")).json()
    assert {row["spec"]["id"]: row["driver"] for row in everything} == {
        "chat-turn": "host", "job": "background", "legacy": "host"}
    jobs = (await api.get("/api/v1/tasks?driver=background")).json()
    assert [row["spec"]["id"] for row in jobs] == ["job"]
    assert (await api.get("/api/v1/tasks?driver=anything")).status_code == 422
