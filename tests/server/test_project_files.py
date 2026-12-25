# ruff: noqa: F811
"""A project holds files, not types (0115, #1378; docs/specs/2026-12-24-project-files.md): what he put in is what its
conversations may use, and nothing that was fed later, under whatever name."""
import asyncio
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy import text as sql

from arslan.aio import within
from server import auth
from server.api import collections, companion, projects
from server.db.models import (
    ArslanMessage, Collection, CompanionTask, ConversationContext, KnowledgeChunk, Material, Project, ProjectMaterial,
    Run, ScheduledTask, ScheduledTaskRun,
)
from server.orchestrator import arslan, turn_replay
from server.orchestrator.tool_caller import ToolCaller
from server.services import (
    background_jobs, ingest, knowledge, materials, memory_tools_v2, personal_context, phone_ids, scheduler,
    settings_service, sub_sessions, task_context,
)
from server.services.task_repository import TaskError
from server.ws import arslan as ws_arslan
from tests.server.test_keep_tool_context import _claude, _end, _use
from tests.server.test_project_materials_cloud import ASK, SECRET, _ask, _carries, _fresh, _job, world  # noqa: F401

LATER = "The heron contract was cancelled in Faro"              # fed after the link, same type, same name
API = "/api/v1"


@pytest.fixture
async def api(world, monkeypatch):
    monkeypatch.setattr(auth, "active_token", lambda: "synthetic")
    app = FastAPI()
    for module in (projects, companion, collections):
        app.include_router(module.router, prefix=API)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 headers={"Authorization": "Bearer synthetic"}) as client:
        yield client


async def _feed(words=LATER, name="heron.pdf", collection="contracts", project_id=None) -> int:
    """One more feeding, as the window does it; the new material's id."""
    from server.db import session
    async with session.AsyncSessionLocal() as db:
        where = await db.scalar(select(Collection.id).where(Collection.name == collection))
    assert await ingest.ingest_text(None, name, words, collection_id=where, project_id=project_id) == 1
    async with session.AsyncSessionLocal() as db:
        return await db.scalar(select(Material.id).order_by(Material.id.desc()).limit(1))


async def _finds(conversation_id, query=ASK) -> list[str]:
    with personal_context.bind(await task_context.load(conversation_id, user_message=query)):
        return sorted(words for _, words in await knowledge.retrieve_scoped(query, spawn_id=None, k=20))


async def _version(db, project_id="heron") -> int:
    async with db() as session:
        return (await session.get(Project, project_id)).version


# ── what he put in, and nothing else ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["chat", "sub", "side", "quick", "job", "scheduled", "recall"])
async def test_a_material_fed_later_under_the_same_name_does_not_join(world, monkeypatch, where):
    """Same type, same name as the one the project holds: his permission was for that file."""
    await _feed()
    name = "inside"
    async with world() as db:
        if where == "sub":
            name = (await sub_sessions.create_child(db, parent_id="inside")).id
        elif where in ("side", "quick"):
            row = (ConversationContext(id=f"{phone_ids.SIDE_PREFIX}a", kind=sub_sessions.SIDE, parent_id="inside")
                   if where == "side" else ConversationContext(id="phone-quick", kind="quick", project_id="heron"))
            db.add(row)
            name = row.id
        await db.commit()
    assert await _finds(name) == [SECRET]
    if where == "recall":
        assert await _recall("inside") == [SECRET]
        return
    if where == "job":
        sent = await _job(monkeypatch, name)
    elif where == "scheduled":
        sent = await _scheduled(world, monkeypatch, name)
    else:
        sent = await _ask(monkeypatch, name)
    assert _carries(sent) and LATER not in str(sent)


async def _look(conversation_id) -> list[str]:
    got = await memory_tools_v2.recall({"query": "heron contract", "kind": "material"},
                                       ToolCaller(actor="host", spawn_id=None, conversation_id=conversation_id))
    return sorted(hit["content"] for hit in got["hits"])


async def _recall(conversation_id) -> list[str]:
    with personal_context.bind(await task_context.load(conversation_id, user_message=ASK)):
        return await _look(conversation_id)


async def _scheduled(db, monkeypatch, conversation_id) -> list[dict]:
    async with db() as session:
        task = ScheduledTask(name="t", prompt=ASK, schedule_kind="interval", interval_s=900, enabled=True,
                             conversation_id=conversation_id, next_due_at=datetime.utcnow())
        session.add(task)
        await session.commit()
    sent: list[dict] = []
    _claude(monkeypatch, sent, [_end("In May.")])
    await scheduler._fire(task)
    return sent


async def test_two_files_of_one_name_are_two_materials(world, api):
    [held] = (await api.get(f"{API}/projects/heron/materials")).json()
    first, second = held["id"], await _feed()
    rows = [row for row in (await api.get(f"{API}/materials")).json() if row["name"] == "heron.pdf"]
    assert [row["id"] for row in rows] == [second, first]                 # newest first, each with its day
    assert all(set(row) == {"id", "name", "type", "added_at"} and row["type"] == "contracts" and row["added_at"] for row in rows)
    assert (await api.put(f"{API}/projects/heron/materials/{second}")).status_code == 204
    assert await _finds("inside") == sorted([SECRET, LATER])
    assert (await api.delete(f"{API}/projects/heron/materials/{first}")).json() == {"stopped": []}
    assert await _finds("inside") == [LATER]


# ── putting in, taking out ─────────────────────────────────────────────────────────────────────────────────────────

async def test_both_calls_are_idempotent_and_only_a_real_removal_stops_a_running_turn(world, api):
    [held] = (await api.get(f"{API}/projects/heron/materials")).json()
    path = f"{API}/projects/heron/materials/{held['id']}"
    for _ in range(2):
        assert (await api.put(path)).status_code == 204
    assert (await api.get(f"{API}/projects/heron/materials")).json() == [held]
    assert await _version(world) == 1                                     # adding stops nothing
    for _ in range(2):
        gone = await api.delete(path)
        assert (gone.status_code, gone.json()) == (200, {"stopped": []})  # nothing runs
    assert (await api.get(f"{API}/projects/heron/materials")).json() == []
    assert await _version(world) == 2                                     # the second one took nothing out
    assert [row["id"] for row in (await api.get(f"{API}/materials")).json()].count(held["id"]) == 1      # not deleted
    assert (await api.put(path)).status_code == 204                       # Undo
    assert await _finds("inside") == [SECRET] and await _version(world) == 2


async def _takes_out_while(world, api, monkeypatch, run, replies=1):
    """`run` with a turn that carries the material and looks a page up; meanwhile the material is taken out, twice."""
    from server.registry import executors
    [held] = (await api.get(f"{API}/projects/heron/materials")).json()
    path, answers, sent = f"{API}/projects/heron/materials/{held['id']}", [], []

    class _TakesOut:
        async def execute(self, args):
            answers.extend([(await api.delete(path)).json(), (await api.delete(path)).json()])
            return {"ok": True, "url": args["url"], "text": "x"}

    async def tools(*args, **kwargs):
        return [{"key": "web_extract", "description": "read a page"}]
    _claude(monkeypatch, sent, [_use("toolu_01", "https://ferry.test/a"), *(_end("In May.") for _ in range(replies))])
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", _TakesOut())
    monkeypatch.setattr(arslan, "_background_tools", tools)
    monkeypatch.setattr(arslan, "_background_callable", tools)
    await run()
    assert _carries(sent[:1]) and answers[1] == {"stopped": []}           # the second call finds nothing to take out
    return answers[0]["stopped"], sent


async def _chat(conversation_id):
    with pytest.raises(TaskError, match="task_project_changed"):
        await arslan.handle_user_message(conversation_id, ASK, lambda event: None)


@pytest.mark.parametrize("child", ["itself", "sub", "sub of a sub", "side"])
async def test_taking_one_out_names_what_was_running_by_the_conversation_he_can_open(world, api, monkeypatch, child):
    async with world() as db:
        name = "inside"
        if child == "side":
            name = f"{phone_ids.SIDE_PREFIX}a"
            db.add(ConversationContext(id=name, kind=sub_sessions.SIDE, parent_id="inside"))
        elif child != "itself":
            name = (await sub_sessions.create_child(db, parent_id="inside")).id
            if child == "sub of a sub":
                name = (await sub_sessions.create_child(db, parent_id=name)).id
        db.add(ArslanMessage(conversation_id="inside", role="user", content="Plan the\nferry trip"))
        await db.commit()
    stopped, sent = await _takes_out_while(world, api, monkeypatch, lambda: _chat(name))
    assert stopped == [{"conversation_id": "inside", "title": "Plan the ferry trip"}] and len(sent) == 1
    async with world() as db:                                             # what the conversation shows when opened again
        [run] = (await db.scalars(select(Run))).all()
        assert run.error_text == "task_project_changed"


async def test_a_parent_and_its_child_at_work_are_one_line_and_another_projects_turn_is_none(world, api):
    async with world() as db:
        name = (await sub_sessions.create_child(db, parent_id="inside")).id
        db.add(Project(id="reed", name="Reed"))
        await db.flush()
        db.add(ConversationContext(id="elsewhere", project_id="reed"))
        for at, (cid, project_id, phase) in enumerate([
                ("inside", "heron", "running"), (name, "heron", "running"), ("checks", "heron", "verifying"),
                ("elsewhere", "reed", "running"), ("ended", "heron", "succeeded"), ("waits", "heron", "waiting_user")]):
            db.add(CompanionTask(id=f"t{at}", conversation_id=cid, project_id=project_id, project_version=1, phase=phase,
                                 budget={}, spec_revision=1, attempt_id="a"))
        await db.commit()
    [held] = (await api.get(f"{API}/projects/heron/materials")).json()
    await api.put(f"{API}/projects/reed/materials/{held['id']}")
    gone = await api.delete(f"{API}/projects/heron/materials/{held['id']}")
    assert gone.json() == {"stopped": [{"conversation_id": cid, "title": ""} for cid in ("inside", "checks")]}
    assert await _version(world) == 2 and await _version(world, "reed") == 1       # its turn goes on
    again = await api.delete(f"{API}/projects/heron/materials/{held['id']}")
    assert again.json() == {"stopped": []} and await _version(world) == 2


@pytest.mark.parametrize("where", ["a job", "a sub-session", "a scheduled run"])
async def test_work_without_a_window_that_is_stopped_says_so_by_the_same_code(world, api, monkeypatch, where):
    if where == "a scheduled run":
        async with world() as db:
            task = ScheduledTask(name="t", prompt=ASK, schedule_kind="interval", interval_s=900, enabled=True,
                                 conversation_id="inside", next_due_at=datetime.utcnow())
            db.add(task)
            await db.commit()

        async def fire():
            await asyncio.gather(scheduler._supervise(scheduler._fire(task)), return_exceptions=True)
        stopped, sent = await _takes_out_while(world, api, monkeypatch, fire)
        async with world() as db:
            [row] = (await db.scalars(select(ScheduledTaskRun))).all()
        assert (row.outcome, row.reason) == ("error", "task_project_changed")
    else:
        jobs = []

        async def run():
            if where == "a job":
                jobs.append(await background_jobs.start("inside", ASK, [], outside_seen=False))
            else:
                child = await sub_sessions.start("inside", ASK, outside_seen=False)
                jobs.extend(background_jobs.jobs_for(child))

            async def ended():
                while jobs[0].phase != "finished" or background_jobs.active():
                    await asyncio.sleep(0.01)
            await within(ended(), 20)
        monkeypatch.setattr(sub_sessions, "_summarise_later", lambda parent_id: None)
        stopped, sent = await _takes_out_while(world, api, monkeypatch, run)
        assert (jobs[0].outcome, jobs[0].detail) == ("blocked", "task_project_changed")
    assert [row["conversation_id"] for row in stopped] == ["inside"] and len(sent) == 1


async def test_out_of_one_project_is_not_out_of_another(world, api):
    async with world() as db:
        db.add(Project(id="reed", name="Reed", owner_id="local"))
        await db.commit()
    [held] = (await api.get(f"{API}/projects/heron/materials")).json()
    assert (await api.get(f"{API}/projects/reed/materials")).json() == []       # another project's list isn't this one's
    await api.put(f"{API}/projects/reed/materials/{held['id']}")
    await api.delete(f"{API}/projects/heron/materials/{held['id']}")
    assert (await api.get(f"{API}/projects/heron/materials")).json() == []
    assert (await api.get(f"{API}/projects/reed/materials")).json() == [held] and await _version(world, "reed") == 1


async def test_what_is_not_there_is_refused(world, api):
    assert (await api.put(f"{API}/projects/heron/materials/999")).status_code == 404
    [held] = (await api.get(f"{API}/projects/heron/materials")).json()
    async with world() as db:
        db.add(Project(id="his", name="His", owner_id="somebody"))
        await db.commit()
    for project_id in ("nowhere", "his"):
        path = f"{API}/projects/{project_id}/materials"
        for answer in (await api.get(path), await api.put(f"{path}/{held['id']}"), await api.delete(f"{path}/{held['id']}")):
            assert answer.status_code in (404, 409, 422)
        fed = await api.post(f"{API}/collections/1/ingest", json={"text": LATER, "project_id": project_id})
        assert fed.status_code == 404
    async with world() as db:
        assert len((await db.scalars(select(Material.id))).all()) == 2    # nothing was stored for them


async def test_a_material_put_in_while_a_turn_runs_counts_from_its_next_look_up(world, api):
    new = await _feed(name="new.pdf")
    with personal_context.bind(await task_context.load("inside", user_message=ASK)):
        assert await _look("inside") == [SECRET]
        assert (await api.put(f"{API}/projects/heron/materials/{new}")).status_code == 204
        assert await _look("inside") == sorted([SECRET, LATER])


async def test_a_replay_fails_its_check_once_its_material_is_out(world):
    scope = await task_context.load("inside", user_message=ASK)
    async with world() as db:
        chunk = await db.scalar(select(KnowledgeChunk).where(KnowledgeChunk.source == "heron.pdf"))
        line = [chunk.id, turn_replay._hash(chunk.id, chunk.source, chunk.text)]
        assert await turn_replay._chunks_current(db, scope, [line])
    await _feed(project_id="heron")                                       # another of that name is no stand-in
    await materials_out(world, chunk.material_id)
    async with world() as db:
        assert not await turn_replay._chunks_current(db, scope, [line])


async def materials_out(db, material_id):
    async with db() as session:
        await materials.take_out(session, "heron", material_id)
        await session.commit()


# ── feeding one into the project ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["text", "file", "page"])
async def test_a_new_one_fed_into_the_project_is_in_it(world, api, monkeypatch, how):
    path = f"{API}/collections/1/ingest"
    if how == "text":
        answer = await api.post(path, json={"source": "note", "text": LATER, "project_id": "heron"})
    elif how == "file":
        answer = await api.post(path, files={"file": ("note.txt", LATER.encode())}, data={"project_id": "heron"})
    else:
        from server.registry.executors import EXECUTORS

        class _Page:
            async def execute(self, args):
                return {"ok": True, "text": LATER}
        monkeypatch.setitem(EXECUTORS, "web_extract", _Page())
        answer = await api.post(path, json={"url": "https://ferry.test/a", "project_id": "heron"})
    assert answer.status_code == 200 and answer.json()["chunks_added"] == 1
    assert await _finds("inside") == sorted([SECRET, LATER])
    async with world() as db:
        assert len((await db.scalars(select(ProjectMaterial.material_id))).all()) == 2
    assert await _version(world) == 1


async def test_one_fed_on_the_materials_page_is_in_no_project(world, api):
    await api.post(f"{API}/collections/1/ingest", json={"source": "note", "text": LATER})
    assert len((await api.get(f"{API}/projects/heron/materials")).json()) == 1
    assert await _finds("inside") == [SECRET]


@pytest.mark.parametrize("name, data, status", [
    ("empty.txt", b"  ", 200), ("odd.xyz", b"x", 400), ("broken.pdf", b"not a pdf", 400),
])
async def test_a_file_that_cannot_be_read_leaves_nothing(world, api, name, data, status):
    async def count():
        async with world() as db:
            return [(await db.scalar(sql(f"SELECT count(*) FROM {table}")))
                    for table in ("materials", "project_materials", "knowledge_chunks", "knowledge_words")]
    before = await count()
    answer = await api.post(f"{API}/collections/1/ingest", files={"file": (name, data)}, data={"project_id": "heron"})
    assert answer.status_code == status, answer.text
    if status == 200:
        assert answer.json()["chunks_added"] == 0                         # the window says there was no text in it
    else:
        assert answer.json()["detail"]                                    # and here why it couldn't be read
    assert await count() == before


@pytest.mark.parametrize("stops_at", ["the link", "a chunk", "the commit"])
async def test_a_stop_while_one_is_fed_leaves_it_nowhere(world, monkeypatch, stops_at):
    from sqlalchemy.ext.asyncio import AsyncSession
    real_add, real_commit = AsyncSession.add, AsyncSession.commit
    kind = {"the link": ProjectMaterial, "a chunk": KnowledgeChunk}.get(stops_at)

    def add(self, row, *args, **kwargs):
        if kind and isinstance(row, kind):
            raise KeyboardInterrupt
        return real_add(self, row, *args, **kwargs)

    async def commit(self):
        if stops_at == "the commit":
            raise KeyboardInterrupt
        await real_commit(self)
    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(AsyncSession, "add", add)
        patch.setattr(AsyncSession, "commit", commit)
        await ingest.ingest_text(None, "new.pdf", LATER, collection_id=1, project_id="heron")
    async with world() as db:
        assert (await db.scalars(select(Material.name))).all() == ["heron.pdf", "loose.pdf"]
        assert len((await db.scalars(select(ProjectMaterial.material_id))).all()) == 1
        assert await db.scalar(sql("SELECT count(*) FROM knowledge_chunks")) == 2


@pytest.mark.parametrize("gone", ["project", "collection"])
@pytest.mark.parametrize("how", ["text", "file", "url"])
async def test_what_it_is_fed_into_is_deleted_meanwhile_a_404_and_nothing_stored(world, api, monkeypatch, tmp_path, how, gone):
    from server.registry import executors
    async with world() as db:
        db.add_all([Project(id="reed", name="Reed"), Collection(id=9, name="empty")])
        await db.commit()
    real = ingest.chunk_text

    def deleted_meanwhile(text):                                          # after the look-up, before anything is stored
        with closing(sqlite3.connect(tmp_path / "execution.db")) as other:
            other.execute("DELETE FROM projects WHERE id = 'reed'" if gone == "project" else "DELETE FROM collections WHERE id = 9")
            other.commit()
        return real(text)
    monkeypatch.setattr(ingest, "chunk_text", deleted_meanwhile)

    class _Page:
        async def execute(self, args):
            return {"ok": True, "url": args["url"], "text": LATER}
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", _Page())
    sent = ({"files": {"file": ("a.txt", LATER.encode())}, "data": {"project_id": "reed"}} if how == "file" else
            {"json": {how: LATER if how == "text" else "https://ferry.test/a", "project_id": "reed"}})
    answer = await api.post(f"{API}/collections/9/ingest", **sent)
    assert answer.status_code == 404 and "INSERT" not in answer.text
    async with world() as db:
        assert (await db.scalars(select(Material.name))).all() == ["heron.pdf", "loose.pdf"]
        assert await db.scalar(sql("SELECT count(*) FROM knowledge_chunks")) == 2


async def test_a_turn_on_its_last_request_is_stopped_too_and_its_reply_is_not_kept(world, monkeypatch, tmp_path):
    class _TakenOutMeanwhile(list):
        def pop(self, _):
            with closing(sqlite3.connect(tmp_path / "execution.db")) as other:
                other.execute("DELETE FROM project_materials")
                other.execute("UPDATE projects SET version = version + 1")
                other.commit()
            return _end("In May, says the file.")
    sent: list[dict] = []
    _claude(monkeypatch, sent, _TakenOutMeanwhile())
    with pytest.raises(TaskError, match="task_project_changed"):
        await arslan.handle_user_message("inside", ASK, lambda event: None)
    assert _carries(sent) and len(sent) == 1
    async with world() as db:
        assert "says the file" not in str((await db.scalars(select(ArslanMessage.content))).all())


@pytest.mark.parametrize("last", [False, True], ids=["before its next request", "on its last request"])
async def test_what_the_stopped_turn_has_in_the_background_ends_with_it_and_wakes_no_turn(world, monkeypatch, tmp_path, last):
    """As after the user's own Stop (`background_tasks.stop_run`): a command handed back or started there, a check and an
    installation. Else its end would start a turn that sends the command's text and its last lines to the model. One that
    listens on a port stays, and wakes no turn when it ends."""
    from server.registry import executors
    from server.services import background_tasks, execution_context
    woken = []

    async def wake(task, note):
        woken.append(task.id)
    monkeypatch.setattr(background_tasks, "_wake", wake)
    background_tasks._reset_for_tests()
    started = {}

    async def listening(tasks):
        return [task for task in tasks if task.command == "serve"]
    monkeypatch.setattr(background_tasks, "_listening", listening)

    def taken_out():
        with closing(sqlite3.connect(tmp_path / "execution.db")) as other:
            other.execute("DELETE FROM project_materials")
            other.execute("UPDATE projects SET version = version + 1")
            other.commit()

    class _Replies(list):
        def pop(self, index):
            if last and len(self) == 1:                                   # it answers while the material is taken out
                taken_out()
            return super().pop(index)

    class _Slow:
        async def execute(self, args):
            for tool, moved in (("run_command", True), ("verify", True), ("propose_capability", True), ("run_command", False),
                                ("serve", False)):
                task = background_tasks.begin("serve" if tool == "serve" else "sleep 30", conversation_id="inside", cwd=tmp_path,
                                              unattended=False, run_id=execution_context.current_run_id(), background=not moved)
                task.tool = "run_command" if tool == "serve" else tool
                background_tasks.launch(task, lambda: asyncio.sleep(30, {}))
                background_tasks.to_background(task, moved=moved)
                started[tool, moved] = task
            if not last:
                taken_out()
            return {"ok": True, "url": args["url"], "text": "x"}
    sent: list[dict] = []
    _claude(monkeypatch, sent, _Replies([_use("toolu_01", "https://ferry.test/a"), _end("In May.")]))
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", _Slow())
    try:
        with pytest.raises(TaskError, match="task_project_changed"):
            await arslan.handle_user_message("inside", ASK, lambda event: None)
        serving = started.pop(("serve", False))
        assert {(task.state, task.stopped_by) for task in started.values()} == {("stopped", "run_end")} and len(started) == 4
        assert serving.state == "running" and len(sent) == 1 + last
        await background_tasks.stop(serving, by="user")
        while going := [one for one in background_tasks._enders if not one.done()]:
            await asyncio.gather(*going)
        assert woken == []
    finally:
        await background_tasks.stop_all()
        background_tasks._reset_for_tests()


async def test_each_project_uses_its_own_materials_and_no_others(world):
    """Two projects that both hold something: the one's file is nothing to the other's conversations."""
    async with world() as db:
        db.add(Project(id="reed", name="Reed"))
        await db.commit()
    theirs = await _feed("The heron contract of the reeds", "reeds.pdf", project_id="reed")
    async with world() as db:
        db.add(ConversationContext(id="reeds", project_id="reed"))
        await db.commit()
        assert await knowledge.usable_materials(db, await task_context.load("reeds", user_message=ASK)) == [theirs]
    assert await _finds("inside") == [SECRET] and await _finds("reeds") == ["The heron contract of the reeds"]


# ── deleting ───────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["the line", "the collection"])
async def test_a_deleted_one_is_gone_everywhere_and_its_id_stays_unused(world, api, how):
    """The line deletes both files of that name; a running turn that may carry their passages stops."""
    second = await _feed(project_id="heron")
    other = await _feed("Another heron contract", name="other.pdf", project_id="heron")
    path = f"{API}/collections/1" + ("/knowledge?source=heron.pdf" if how == "the line" else "")
    assert (await api.delete(path)).status_code == 200
    left = [other] if how == "the line" else []
    assert [row["id"] for row in (await api.get(f"{API}/projects/heron/materials")).json()] == left
    async with world() as db:
        assert not set((await db.scalars(select(Material.id))).all()) & {1, second}
        assert (await db.scalar(sql("SELECT count(*) FROM knowledge_chunks WHERE collection_id = 1"))) == len(left)
        assert (await db.scalar(sql("SELECT count(*) FROM knowledge_words"))) == len(left) + 1
        assert (await db.execute(sql("PRAGMA foreign_key_check"))).all() == []
    assert await _version(world) == 2
    if how == "the collection":                                           # the highest id is free now; it isn't given again
        async with world() as db:
            db.add(Collection(id=1, name="contracts"))
            await db.commit()
    assert await _feed() > other
    assert await _finds("inside") == (["Another heron contract"] if left else [])


async def test_a_delete_that_breaks_off_deletes_nothing(world, api, monkeypatch):
    async def broken(db, *where):
        raise RuntimeError("stopped")
    with monkeypatch.context() as patch, pytest.raises(RuntimeError):
        patch.setattr(materials, "_unlink", broken)
        await api.delete(f"{API}/collections/1/knowledge?source=heron.pdf")
    assert await _finds("inside") == [SECRET]


# ── one rule, and nothing beside it ────────────────────────────────────────────────────────────────────────────────

ROOT = Path(__file__).resolve().parents[2]
CHUNKS = re.compile(r"\bknowledge_chunks(?:_fts)?\b|\bknowledge_words\b|\bKnowledgeChunk\b")
#: Every file of the server that names the chunks. For a model: only the first, and the index as `knowledge` asks it; both
#: go by `usable_materials`.
FOR_A_MODEL = {"server/orchestrator/turn_replay.py", "server/services/material_index.py"}
NOT_FOR_A_MODEL = {
    "server/db/models.py": "the table",
    "server/services/ingest.py": "stores them",
    "server/services/materials.py": "deletes them",
    "server/api/collections.py": "counts and names for the Materials page",
    "server/api/brain.py": "his own Materials page and its search",
    "server/services/memory_stats.py": "counts and the newest name for the Memory page",
    "server/api/notes.py": "names only: 'suggest links' on a note offers the model every material's name to link to",
}


def test_every_place_that_reads_a_chunk_is_named_here():
    found = {str(path.relative_to(ROOT)) for path in (ROOT / "server").rglob("*.py")
             if "migrations" not in path.parts and CHUNKS.search(path.read_text(encoding="utf-8"))}
    assert found == FOR_A_MODEL | set(NOT_FOR_A_MODEL)
    for path in ("server/orchestrator/turn_replay.py", "server/services/knowledge.py"):
        assert "usable_materials(db," in (ROOT / path).read_text(encoding="utf-8")
    text = (ROOT / "server/api/notes.py").read_text(encoding="utf-8")
    assert len(CHUNKS.findall(text)) == text.count("SELECT DISTINCT source FROM knowledge_chunks") == 1
    asks = {str(path.relative_to(ROOT)) for path in (ROOT / "server").rglob("*.py")
            if "material_index.find(" in path.read_text(encoding="utf-8")}
    assert asks == {"server/services/knowledge.py", "server/api/brain.py"}
    links = {str(path.relative_to(ROOT)) for path in (ROOT / "server").rglob("*.py")
             if "migrations" not in path.parts and re.search(r"\bproject_materials\b|\bProjectMaterial\b", path.read_text(encoding="utf-8"))}
    assert links == {"server/db/models.py", "server/services/materials.py", "server/services/ingest.py",
                     "server/services/knowledge.py", "server/api/projects.py"}


@pytest.mark.parametrize("door", ["chat", "job", "recall", "replay"])
async def test_every_door_to_a_model_goes_by_the_one_rule(world, monkeypatch, door):
    """The rule answers with the other material: each door shows that one and not the project's own."""
    async with world() as db:
        rows = {row.source: row for row in (await db.scalars(select(KnowledgeChunk))).all()}
    mine, other = rows["heron.pdf"], rows["loose.pdf"]

    async def rule(db, ctx):
        return [other.material_id]
    monkeypatch.setattr(knowledge, "usable_materials", rule)
    if door == "replay":
        scope = await task_context.load("inside", user_message=ASK)
        async with world() as db:
            assert [await turn_replay._chunks_current(db, scope, [[row.id, turn_replay._hash(row.id, row.source, row.text)]])
                    for row in (mine, other)] == [False, True]
        return
    if door == "recall":
        assert await _recall("inside") == [other.text]
        return
    sent = await (_ask if door == "chat" else _job)(monkeypatch, "inside")
    assert not _carries(sent) and other.text in str(sent)


async def test_what_cannot_be_named_by_chunk_makes_no_receipt(world, monkeypatch):
    """A turn whose passages can't be checked later isn't kept for native replay: nothing could take them back."""
    await _ask(monkeypatch, "inside")
    real = knowledge.retrieve_scoped

    async def unnamed(*args, **kwargs):
        found = await real(*args, **kwargs)
        knowledge.RETURNED.set(None)
        return found
    monkeypatch.setattr(knowledge, "retrieve_scoped", unnamed)
    assert _carries(await _ask(monkeypatch, "inside", ASK))
    async with world() as db:
        kept = (await db.scalars(select(ArslanMessage.native_turn).where(
            ArslanMessage.conversation_id == "inside", ArslanMessage.role == "arslan").order_by(ArslanMessage.id))).all()
    assert [bool(turn) for turn in kept] == [True, False]


# ── moving a conversation while what goes with it runs ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("child", ["sub", "sub of a sub", "side"])
@pytest.mark.parametrize("runs", ["a turn", "a job", "a task"])
async def test_a_parent_stays_while_one_under_it_runs(world, api, monkeypatch, child, runs):
    """The child reads its project from the parent: moved now, its running turn would go on with the old materials."""
    async with world() as db:
        db.add(Project(id="ferry", name="Ferry"))
        if child == "side":
            name = f"{phone_ids.SIDE_PREFIX}a"
            db.add(ConversationContext(id=name, kind=sub_sessions.SIDE, parent_id="inside"))
        else:
            name = (await sub_sessions.create_child(db, parent_id="inside")).id
            if child == "sub of a sub":
                name = (await sub_sessions.create_child(db, parent_id=name)).id
        await db.commit()
    path = f"{API}/conversations/inside/context"
    lock = ws_arslan._turn_lock(name)
    if runs == "a turn":
        await lock.acquire()
    elif runs == "a job":
        job = SimpleNamespace(phase="running")
        monkeypatch.setattr(background_jobs, "jobs_for", lambda cid: [job] if cid == name else [])
    else:
        await _task(world, name)

    async def move(to, version=1, **more):
        return await api.put(path, json={"expected_version": version, "project_id": to, **more})
    for to in (None, "ferry"):
        answer = await move(to)
        assert answer.status_code == 409 and answer.json()["detail"]["code"] == "conversation_running"
    assert (await move("heron", no_learning=True)).status_code == 200     # not a move: as before
    if runs == "a turn":
        lock.release()
    else:
        assert not lock.locked()                                          # a refusal keeps no lock
        if runs == "a job":
            job.phase = "finished"
        else:
            await _task(world, name, phase="succeeded")
    moved = await move("ferry", version=2)
    assert moved.status_code == 200, moved.text
    assert not lock.locked() and not ws_arslan._turn_lock("inside").locked()
    async with world() as db:
        assert (await task_context.load(name, user_message="x")).project_id == "ferry"


async def _task(db, conversation_id, phase="running"):
    async with db() as session:
        await session.merge(CompanionTask(id="t1", conversation_id=conversation_id, phase=phase, budget={}, spec_revision=1,
                                          attempt_id="a1"))
        await session.commit()


async def test_a_child_turn_cannot_start_while_the_parent_moves(world, api, monkeypatch):
    """Between the check and the commit the child's lock is held, so its turn waits and reads the new project."""
    async with world() as db:
        name = (await sub_sessions.create_child(db, parent_id="inside")).id
        await db.commit()
    seen = []
    default = settings_service.memory_in_conversations

    async def watching(db):                      # the last thing the route does before its commit
        seen.append(ws_arslan._turn_lock(name).locked())
        return await default(db)
    monkeypatch.setattr(settings_service, "memory_in_conversations", watching)
    answer = await api.put(f"{API}/conversations/inside/context", json={"expected_version": 1, "project_id": None})
    assert answer.status_code == 200 and seen == [True]
    assert not ws_arslan._turn_lock(name).locked()
    assert not await _finds(name)
