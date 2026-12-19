"""Trusted per-turn binding for personal context and explicit save authority."""
import hashlib
import re
from dataclasses import replace
from functools import wraps
from uuid import uuid4

from arslan.companion.content_policy import normalized_memory
from server.db import session as db_session
from server.db.models import ConversationContext
from server.orchestrator import untrusted
from server.services import personal_context as pc
from server.services import phone_ids, sub_sessions


def explicit_save_digest(user_message: str) -> str | None:
    """A narrow deterministic command, never a model's interpretation of intent.

    Only an exact content match receives direct-save authority; paraphrases still
    produce proposals. Unrecognized phrasing is safe to confirm through the UI.
    The match is on the message without what clean_body removes for a save, as the save is.
    """
    match = re.fullmatch(
        r"(?:please\s+)?remember(?:\s+that)?[\s:：,，]+(.+)"
        r"|(?:请)?(?:记住|记下)[\s:：,，]*(.+)"
        r"|(?:覚えて|記憶して)[\s:：,，]*(.+)"
        r"|(?:recuerda|souviens-toi|merke dir)[\s:：,，]+(.+)",
        untrusted.clean_body(user_message, shown_only=True).strip(), re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return None
    content = next(value.strip() for value in match.groups() if value is not None)
    return hashlib.sha256(normalized_memory(content).encode()).hexdigest() if content else None


def precise_text_request(message: str) -> bool:
    return len(message) <= 1200 and bool(re.search(
        r"只(?:需)?(?:输出|回答|回复)|仅(?:输出|回答|回复)|(?:output|reply|respond|return)\s+only"
        r"|only\s+(?:output|reply|respond|return)|回答は.+だけ|のみ(?:出力|回答)"
        r"|(?:responde|devuelve)\s+solo|(?:réponds|retourne)\s+uniquement|(?:antworte|gib)\s+nur",
        message, re.IGNORECASE,
    ))


async def load(conversation_id: str, *, user_message="", retrieval_query: str | None = None) -> pc.TaskMemoryContext:
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(ConversationContext, conversation_id)
        if sub_sessions.is_deleted(conversation_id, row):
            # SUB5a: a deleted conversation runs nothing, also after a restart (its row is a tombstone).
            from arslan.companion.memory import MemoryError
            raise MemoryError("conversation_deleted")
        side = phone_ids.kind_of(conversation_id, row.kind if row else None) == sub_sessions.SIDE
        if side and (row is None or row.kind != sub_sessions.SIDE):
            # SIDE-1: a side chat's id that nothing made has no parent to read: nothing runs in it.
            from arslan.companion.memory import MemoryError
            raise MemoryError("side_chat_parent_missing")
        # SUB2: a sub-session's settings are read through its parents, each turn (SIDE-1: a side chat's too). Any other
        # conversation reads its row.
        settings = await sub_sessions.effective_settings(db, row) if row else None
        from server.services import settings_service
        from server.services.llm_factory import memory_models_are_local
        model_is_local = await memory_models_are_local(db)
        # 0.1.52 (D1): "Remember me and use it in conversations", default on.
        remember = await settings_service.memory_in_conversations(db)
        sensitive = await settings_service.sensitive_memory_allowed(db)
        if not model_is_local and not (settings and settings.temporary):
            from sqlalchemy import text
            # SIDE-1: a side chat's history is its parent's up to the branch, so the parent's receipts count too.
            local_history = await db.scalar(text("""
                SELECT 1 FROM context_receipts WHERE conversation_id IN (:cid, :parent) AND owner_id=:owner
                AND (json_extract(receipt,'$.local_only_used')=1
                  OR (json_type(receipt,'$.local_only_used') IS NULL
                      AND json_extract(receipt,'$.cloud_use')='not_sent'
                      AND json_array_length(receipt,'$.used')>0)) LIMIT 1
            """), {"cid": conversation_id, "parent": row.parent_id if side and row.parent_id else conversation_id,
                   "owner": row.owner_id if row else "local"})
            if local_history:
                from arslan.companion.memory import MemoryError
                raise MemoryError("conversation_local_history")
    try:    # SUB5c: the one place a turn learns its sub-session folder, for a job and a typed turn alike
        sub_folder = await sub_sessions.folder_names(conversation_id) if row and row.kind == sub_sessions.SUB else ()
    except sub_sessions.SubSessionError:
        sub_folder = None                   # its chain can't be read: no folder, never the whole workspace
    identity = str(uuid4())
    digest = explicit_save_digest(user_message)
    return pc.TaskMemoryContext(
        task_id=identity, run_id=f"turn-{identity}", conversation_id=conversation_id,
        query=user_message if retrieval_query is None else retrieval_query,
        owner_id=row.owner_id if row else "local", project_id=settings.project_id if settings else None,
        model_is_local=model_is_local,
        no_memory=settings.no_memory if settings else False,
        # Q1b (#486 review, G1): a quick question learns nothing, and one the phone made with no kind stored is
        # read as one (phone_ids.kind_of).
        no_learning=(bool(settings and settings.no_learning)
                     or phone_ids.kind_of(conversation_id, row.kind if row else None) == "quick"),
        temporary=settings.temporary if settings else False,
        cloud_memory_allowed=settings.cloud_memory_allowed if settings else False,
        # On: a cloud model may use NORMAL entries in every conversation; the
        # per-conversation switches (no memory, temporary) keep their meaning.
        cloud_memory_default=remember and not (settings and settings.temporary),
        auto_activate_noticed=remember,
        # v0.1.67: the one switch in Settings, read each turn. A phone's quick question never gets them, as before.
        allow_sensitive=(sensitive and not (settings and settings.temporary)
                         and not (settings.quick if settings
                                  else phone_ids.kind_of(conversation_id, None) == "quick")),
        explicit_save_digest=digest, explicit_save_ref=f"turn:{identity}" if digest else None,
        allow_global_save=bool(digest) and not (settings and settings.project_id),
        sub_session=bool(row and row.kind == sub_sessions.SUB), sub_folder=sub_folder,
    )


async def is_temporary(conversation_id: str) -> bool:
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(ConversationContext, conversation_id)
        return bool(row and (await sub_sessions.effective_settings(db, row)).temporary)


def source_message(message_id: int):
    ctx = pc.current()
    if ctx:
        pc._current.set(replace(ctx, source_message_id=message_id,
                               explicit_save_ref=f"message:{message_id}" if ctx.explicit_save_digest else None))


def scoped_turn(function):
    @wraps(function)
    async def wrapped(conversation_id, user_message, *args, **kwargs):
        if pc.current() is not None:
            if pc.current().temporary:
                from server.services.temporary_turn import execute
                return await execute(conversation_id, user_message, *args, **kwargs)
            from server.services.task_service import run_turn
            return await run_turn(function, conversation_id, user_message, *args, **kwargs)
        ctx = await load(conversation_id, user_message=user_message)
        with pc.bind(ctx):
            if ctx.temporary:
                from server.services.temporary_turn import execute
                return await execute(conversation_id, user_message, *args, **kwargs)
            from server.services.task_service import run_turn
            return await run_turn(function, conversation_id, user_message, *args, **kwargs)
    return wrapped


async def execute_entry(conversation_id, instruction, emit, body, *, driver=None,
                        task_id=None, headless=False):
    """Bind non-chat entry points without deriving new consent from saved text."""
    from server.services import task_service
    if task_service.current() is not None:
        return await body(emit)
    ctx = pc.current() or await load(conversation_id, user_message="" if headless else instruction,
                                   retrieval_query=instruction)
    if ctx.temporary:
        from arslan.companion.memory import MemoryError
        raise MemoryError("temporary_tools_unavailable")
    if task_id:
        ctx = replace(ctx, task_id=task_id)
    if headless:
        ctx = replace(ctx, explicit_save_digest=None, explicit_save_ref=None, allow_global_save=False)
    async def function(_conversation, _instruction, sink):
        return await body(sink)
    with pc.bind(ctx):
        if task_id:
            from server.db.models import CompanionTask
            async with db_session.AsyncSessionLocal() as db:
                existing = await db.get(CompanionTask, task_id)
            if existing is not None:
                return await task_service.resume_entry(task_id, existing.version, conversation_id,
                    instruction, emit, body, ctx=ctx, driver=driver)
        return await task_service.run_turn(function, conversation_id, instruction, emit, _driver=driver)
