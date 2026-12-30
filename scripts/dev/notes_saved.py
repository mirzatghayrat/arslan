"""What the call after a turn saves, on invented conversations (docs/specs/2026-12-22-saving-notes.md, section 10).

    scripts/dev/probe.sh scripts/dev/notes_saved.py CASES.jsonl OUT.jsonl --count      # no model: calls, characters
    scripts/dev/probe.sh scripts/dev/notes_saved.py CASES.jsonl OUT.jsonl --provider P --model M < KEYFILE

A case is {"id": ..., "turns": [{"user": ..., "arslan": ...}, ...]}; anything else in it is copied to OUT and never
shown to the model. A turn may say how its message came in, as the window does: "came_in" ("typed" when left out;
null: not known) and "pasted_at". A tree that can't store it reads every message as typed. To compare with an older version, run this file with that tree's own probe.sh (absolute paths): it
uses only what v0.1.68 has too. The key comes on stdin and is written nowhere. It scores nothing: OUT has what each
case saved, for whoever holds the marks. Each case runs on a new database of its own in a temporary folder, never the
app's. It spends whatever the model costs, one call or none a turn; nothing runs it on its own. Not covered: what the
turn itself saves through its tools, and the judge that merges a note with one of the same meaning."""
import argparse
import asyncio
import json
import shutil
import sys
import tempfile
import uuid
from pathlib import Path


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("out")
    ap.add_argument("--provider")
    ap.add_argument("--model")
    ap.add_argument("--base-url")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--count", action="store_true")
    args = ap.parse_args()
    if not args.count and not (args.provider and args.model):
        ap.error("--provider and --model, or --count")
    from arslan.llm.adapter import LLMAdapter
    from arslan.models import LLMResponse
    from server.db import session as db_session
    from server.services import memory_merge, storage_boot, turn_facts
    used = {"calls": 0, "failed": 0, "input_characters": 0, "usage": {}}
    real = None if args.count else LLMAdapter(args.provider, args.model, api_key=sys.stdin.read().strip(),
                                              base_url=args.base_url or None)

    class Metered:
        async def chat(self, system, user, **kwargs):
            used["calls"] += 1
            used["input_characters"] += len(str(system)) + len(user)
            if real is None:
                return LLMResponse(content='{"new_facts": [], "practices": []}', tool_calls=[], usage={})
            try:
                reply = await real.chat(system=system, user=user, **kwargs)
            except Exception:
                used["failed"] += 1
                raise
            for name, count in (reply.usage or {}).items():
                if isinstance(count, int):
                    used["usage"][name] = used["usage"].get(name, 0) + count
            return reply

    async def adapter():
        return Metered()
    practices: list[dict] = []
    turn_facts._get_adapter = adapter

    async def no_judge(*_, **__):
        return None
    memory_merge.same_meaning = no_judge
    turn_facts._learn_practices = lambda *_: practices.extend(turn_facts._practices.get())
    with tempfile.TemporaryDirectory(prefix="notes-saved-") as folder, open(args.cases, encoding="utf-8") as cases, \
            open(args.out, "w", encoding="utf-8") as out:
        empty = Path(folder) / "empty.db"
        engine = db_session.build_engine(f"sqlite+aiosqlite:///{empty}")
        await storage_boot.initialize(engine)
        await engine.dispose()
        for case in map(json.loads, filter(str.strip, cases)):
            for attempt in range(args.repeat):
                practices.clear()
                saved = await _one(case, Path(shutil.copy(empty, Path(folder) / f"{uuid.uuid4().hex}.db")))
                out.write(json.dumps({**case, "attempt": attempt, "saved": saved, "practices": list(practices)},
                                     ensure_ascii=False) + "\n")
    print(json.dumps(used))


async def _one(case: dict, database: Path) -> list[list[str]]:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from server.db import session as db_session
    from server.db.models import MemoryEntry, MemoryRevision
    from server.orchestrator import memory
    from server.services import personal_context, turn_facts
    from server.ws import protocol
    engine = db_session.build_engine(f"sqlite+aiosqlite:///{database}")
    db_session.AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    try:
        for turn in case["turns"]:
            says = {"came_in": "typed", **turn, "content": turn["user"]}
            how = {"came_in": protocol.came_in(says)} if hasattr(protocol, "came_in") else {}
            message = await memory.add_message("case", "user", turn["user"], **how)
            await memory.add_message("case", "arslan", turn.get("arslan") or "OK.")
            with personal_context.bind(personal_context.TaskMemoryContext(
                    task_id="case", run_id=uuid.uuid4().hex, conversation_id="case", source_message_id=message,
                    model_is_local=True, auto_activate_noticed=True)):
                await turn_facts.capture("case", turn["user"], lambda event: None)
        async with db_session.AsyncSessionLocal() as db:
            return [list(row) for row in await db.execute(select(MemoryEntry.status, MemoryRevision.content).join(
                MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).order_by(
                MemoryEntry.created_at))]
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
