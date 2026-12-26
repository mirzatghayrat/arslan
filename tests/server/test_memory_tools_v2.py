import dataclasses
import hashlib

import pytest

from arslan.companion.content_policy import normalized_memory
from arslan.companion.memory import MemoryScope, MemoryWrite
from tests.server.memory_seed import active_contents, add_manual_fact
from server.orchestrator import memory, untrusted
from server.orchestrator.tool_caller import ToolCaller, set_caller, reset_caller
from server.registry.memory_executors import RecallExecutor, RememberExecutor
from server.services import personal_context as pc
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_tools_v2 import NOT_STORED
from tests.server.memory_outcome import became, version_of  # noqa: F401


@pytest.fixture
async def active_memory(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)


async def execute(args, *, actor="host", spawn_id=None, context=None, recall=False, said=None):
    context = context or pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True)
    if said:
        context = dataclasses.replace(context, conversation_id="conversation-a", asked_message_id=await memory.add_message(
            "conversation-a", "user", said, came_in=("typed", None)))
    token = set_caller(ToolCaller(actor=actor, spawn_id=spawn_id, conversation_id="conversation-a"))
    turn = untrusted.track_turn()                       # outside a turn everything counts as others' text
    try:
        with pc.bind(context):
            return await (RecallExecutor() if recall else RememberExecutor()).execute(args)
    finally:
        untrusted.end_turn(turn)
        reset_caller(token)


CHANGE = "Please change the note on short replies to long replies"


async def test_what_the_host_infers_about_them_is_not_stored(active_memory):
    result = await execute({"kind": "fact", "action": "append", "content": "Use concise answers",
                            "origin": "user", "confirmed": True})
    assert result == NOT_STORED
    assert (await execute({"kind": "fact"}, recall=True))["hits"] == []


async def test_explicit_save_is_bound_to_exact_user_content(active_memory):
    content = "Use examples"
    ctx = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True,
        explicit_save_ref="message:1", allow_global_save=True,
        explicit_save_digest=hashlib.sha256(normalized_memory(content).encode()).hexdigest())
    said = f"Remember: {content}"
    assert await execute({"kind": "fact", "action": "append", "content": "Prefers lengthy answers"}, context=ctx,
                         said=said) == NOT_STORED
    result = await execute({"kind": "fact", "action": "append", "content": content}, context=ctx, said=said)
    assert (await became(result)) == "active"


async def test_worker_cannot_reuse_host_confirmation(active_memory):
    # C7c-4: a worker (expert) write is refused outright, with the host's confirmation in view too, and is never
    # redirected to the project or global scope: nothing is written.
    from server.services.memory_repository import repository
    content = "Use examples"
    ctx = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", project_id="project-a", explicit_save_ref="message:1",
        allow_global_save=True, explicit_save_digest=hashlib.sha256(normalized_memory(content).encode()).hexdigest())
    for action in ("append", "supersede"):
        result = await execute({"kind": "preference", "action": action, "content": content, "target_id": 1,
                                "expected_version": 1}, actor="spawn", spawn_id=3, context=ctx)
        assert result == {"ok": False, "code": "memory_scope_denied"}, action
    async with repository() as repo:
        assert await repo.list_entries() == []


async def test_every_kind_and_action_remember_offers_is_one_its_executor_takes(active_memory):
    """beta.4 (toolcall): run 914 step 45 sent what the table offered (kind "note", supersede) and was refused as
    unsupported. Each pair the table offers now reaches the write rules (a supersede then asks for its target)."""
    from server.registry import tool_defs
    props = tool_defs.SCHEMAS["remember"]["properties"]
    for kind in props["kind"]["enum"]:
        for action in props["action"]["enum"]:
            result = await execute({"kind": kind, "action": action, "content": f"Use {kind} {action} replies"})
            assert result.get("code") not in {"unsupported_memory_action", "user_confirmation_required"}, (kind, action)


@pytest.mark.parametrize("action", ["delete", "mark_stale"])
async def test_destructive_memory_tools_require_user_review(active_memory, action):
    result = await execute({"kind": "fact", "action": action, "target_id": 1})
    assert not result["ok"] and result["code"] == "user_confirmation_required"


async def test_tool_read_cannot_bypass_cloud_gate(active_memory):
    await add_manual_fact("Private local preference")
    ctx = pc.TaskMemoryContext(task_id="task-a", run_id="run-a")
    assert (await execute({"kind": "fact"}, context=ctx, recall=True))["hits"] == []


async def test_supersede_replaces_the_version_it_names(active_memory):
    fact = await add_manual_fact("Use short replies")
    args = {"kind": "fact", "action": "supersede", "target_id": fact.id, "content": "Use long replies"}
    assert (await execute(args))["code"] == "memory_version_required"
    result = await execute({**args, "expected_version": 1}, said=CHANGE)
    assert (await version_of(result)) == 2
    assert (await active_contents())[0] == "Use long replies"


# The memory block shows an entry as `[<id> vN]`, and remember's description says "target_id: [<id> vN]": a model may
# pass the whole bracket. It resolves as the bare id would, its version standing for expected_version.

@pytest.mark.parametrize("form", ["[{id} v1]", "{id} v1", "  [{id} v1]  "])
async def test_a_bracketed_target_resolves_as_the_bare_id(active_memory, form):
    fact = await add_manual_fact("Use short replies")
    args = {"kind": "fact", "action": "supersede", "content": "Use long replies"}
    bracketed = await execute({**args, "target_id": form.format(id=fact.id)}, said=CHANGE)
    assert bracketed["id"] == fact.id and (await version_of(bracketed)) == 2
    assert (await active_contents())[0] == "Use long replies"


async def test_a_bare_id_with_spaces_around_it_resolves(active_memory):
    fact = await add_manual_fact("Use short replies")
    result = await execute({"kind": "fact", "action": "supersede", "content": "Use long replies",
                            "target_id": f" {fact.id}\n", "expected_version": 1}, said=CHANGE)
    assert (result["id"], await version_of(result)) == (fact.id, 2)


async def test_a_bracket_with_the_matching_version_also_given_resolves(active_memory):
    fact = await add_manual_fact("Use short replies")
    result = await execute({"kind": "fact", "action": "supersede", "content": "Use long replies",
                            "target_id": f"[{fact.id} v1]", "expected_version": 1}, said=CHANGE)
    assert (result["id"], await version_of(result)) == (fact.id, 2)


@pytest.mark.parametrize("target, expected", [("[{id} v2]", None), ("[{id} v1]", 2), ("[{id} v2]", 1),
                                              ("[{id} v1]", True), ("[{id} v1]", "1"), ("[{id} v1]", 1.5),
                                              ("[{id} v999999999]", None)])
async def test_a_bracket_whose_version_does_not_match_is_refused(active_memory, target, expected):
    """A stale bracket is refused as a stale expected_version is; a bracket and an expected_version that disagree are
    refused, never resolved by picking one. Nothing changes."""
    fact = await add_manual_fact("Use short replies")
    args = {"kind": "fact", "action": "supersede", "content": "Use long replies", "target_id": target.format(id=fact.id)}
    if expected is not None:
        args["expected_version"] = expected
    assert await execute(args, said=CHANGE) == {"ok": False, "code": "memory_version_conflict"}
    assert await active_contents() == [fact.content]


# Exactly `[<id> vN]` or `<id> vN`: ASCII digits from 1 with at most nine of them, one ASCII space, paired brackets or
# none. Anything else is read as a bare id, so it names no entry; a version too long to read is never an error.
MALFORMED = ["[missing v1]", "[]", "[{id}]", "[ v1]", "[{id} v]", "[{id} 1]", "[{id} v1] extra", "[{id} v1",
             "{id} v1]", "[[{id} v1]]", "[{id} v1 v1]", "[ {id} v1 ]", "[{id}  v1]", "[{id}\u00a0v1]", "{id}\nv1",
             "[{id} V1]", "[{id} v-1]", "[{id} v0]", "[{id} v01]", "[{id} v\u0661]", "[{id} v\uff11]", "[{id} v1\u0661]", "[{id} v1\uff11]",
             "[{id} v1234567890]", pytest.param("[{id} v" + "1" * 4301 + "]", id="4301-digit-version")]


@pytest.mark.parametrize("target", MALFORMED)
async def test_a_bracket_naming_no_entry_answers_as_an_unknown_id(active_memory, target):
    fact = await add_manual_fact("Use short replies")
    result = await execute({"kind": "fact", "action": "supersede", "content": "Use long replies",
                            "target_id": target.format(id=fact.id), "expected_version": 1})
    assert result == {"ok": False, "code": "memory_not_found"}
    assert await active_contents() == [fact.content]


@pytest.mark.parametrize("target, expected", [("{id}", 1), ("[{id} v1]", None), ("[{id} v1]", 2), ("[{id} v2]", None),
                                              ("[{id} v2]", 2)])
async def test_a_bracket_on_an_entry_the_model_may_not_see_answers_as_an_unknown_id(active_memory, target, expected):
    """Before any version check, as a bare id does (review of #1064): no existence or version oracle. The context may
    show cloud memory, so the entry's own `local_only` is what hides it (the per-entry check, not memory being off)."""
    fact = await add_manual_fact("Private local preference")           # local only
    args = {"kind": "fact", "action": "supersede", "content": "Use long replies", "target_id": target.format(id=fact.id)}
    if expected is not None:
        args["expected_version"] = expected
    cloud = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", cloud_memory_default=True)
    assert pc.may_show_memory(cloud)
    assert await execute(args, context=cloud) == {"ok": False, "code": "memory_not_found"}
    assert await active_contents() == [fact.content]


async def test_that_context_sees_a_cloud_allowed_entry_by_the_same_bracket(active_memory):
    """The control for the test above: there, only the entry's `local_only` hides it."""
    from arslan.companion.memory import MemoryActor
    from server.services.memory_repository import repository
    async with repository() as repo:
        made = await repo.create(MemoryWrite(content="Use short replies", scope=MemoryScope(kind="global"),
                                             use_policy="cloud_allowed"), MemoryActor(origin="user"))
    cloud = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", cloud_memory_default=True)
    result = await execute({"kind": "fact", "action": "supersede", "content": "Use long replies",
                            "target_id": f"[{made['id']} v1]"}, context=cloud, said=CHANGE)
    assert (result["id"], await version_of(result)) == (made["id"], 2)
