"""B1 provenance (v0.1.66): each memory source names the tool that wrote it, beside the conversation, message, run and
task the repository already records, and when (`observed_at`). The tool comes from the executor, never from arguments."""
import pytest
from sqlalchemy import select

from server.db.models import MemorySource
from server.orchestrator.tool_caller import ToolCaller, reset_caller, set_caller
from server.registry.memory_executors import MemoryNoteExecutor, RememberExecutor
from server.services import personal_context as pc
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository


@pytest.fixture
async def active_memory(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)


async def _run(executor, args):
    token = set_caller(ToolCaller(actor="host", spawn_id=None, conversation_id="conv-p"))
    try:
        with pc.bind(pc.TaskMemoryContext(task_id="task-p", run_id="run-p", conversation_id="conv-p",
                                          model_is_local=True)):
            return await executor.execute(args)
    finally:
        reset_caller(token)


async def _sources():
    async with repository() as repo:
        return (await repo.db.execute(select(MemorySource))).scalars().all()


@pytest.mark.parametrize(("executor", "args", "tool"), [
    (RememberExecutor(), {"kind": "fact", "action": "append", "content": "Use concise answers"}, "remember"),
    (MemoryNoteExecutor(), {"action": "add", "set": "notes", "text": "Uses zsh"}, "memory_note"),
])
async def test_a_tool_write_names_its_tool(active_memory, executor, args, tool):
    result = await _run(executor, {**args, "tool": "user_form"})       # an argument cannot claim another tool
    assert result["ok"], result
    [source] = await _sources()
    assert source.source_ref == {"task_id": "task-p", "conversation_id": "conv-p", "tool": tool}
    assert source.observed_at is not None
    async with repository() as repo:
        shown = await repo.present(await repo.get(source.entry_id))
    assert shown["sources"][0]["reference"]["tool"] == tool and shown["sources"][0]["observed_at"]
