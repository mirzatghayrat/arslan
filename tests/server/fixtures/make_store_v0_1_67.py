"""How `store_v0_1_67.zip` was made: a backup archive as v0.1.67 itself writes one, with invented notes.

Run with the code of the tag, not of this checkout:

    git archive v0.1.67 | tar -x -C <empty folder>; <that folder>/scripts/dev/probe.sh <this file> <the zip to write>
"""
import asyncio
import sys
from pathlib import Path


async def main(target: Path) -> None:
    from server.db import session as db_session
    from server.services import backup, storage_boot
    engine = db_session.engine
    database = Path(engine.url.database)
    database.parent.mkdir(parents=True, exist_ok=True)
    await storage_boot.initialize(engine)
    await _fill()
    await engine.dispose()
    backup.create(database.parent, target, db_path=database)


async def _fill() -> None:
    from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
    from server.orchestrator import memory
    from server.services.memory_repository import repository
    from server.services.task_context import explicit_save_digest

    for cid, turns in (("c-garden", 10), ("c-music", 1)):
        for turn in range(turns):
            await memory.add_message(cid, "user", f"Question {turn} in {cid}")
            await memory.add_message(cid, "arslan", f"Answer {turn} in {cid}")

    user = MemoryActor(origin="user")
    noticing = MemoryActor(origin="extractor", auto_activate_noticed=True, conversation_id="c-music")
    host = MemoryActor(origin="host", conversation_id="c-music")
    present = MemoryActor(origin="host", conversation_id="c-music", user_present=True, conversation_clean=True)

    def write(text, **more):
        return MemoryWrite(content=text, scope=MemoryScope(kind="global"), **more)

    async def made(text, actor, **more):
        async with repository() as repo:
            return await repo.create(write(text, **more), actor)

    async def yes(proposal_id):
        async with repository() as repo:
            return await repo.resolve_proposal(proposal_id, accept=True, actor=user, sensitive_acknowledged=True)

    async def edit(entry, text, actor=user):
        async with repository() as repo:
            return await repo.revise(entry["id"], entry["version"], write(text), actor)

    await made("Typed in the form", user)
    await made("Noticed in a message", noticing)
    asked = "Asked for word for word"
    message = await memory.add_message("c-music", "user", f"Remember that {asked}")
    await made(asked, MemoryActor(origin="host", conversation_id="c-music", source_message_id=message,
                                  explicit_save_ref=f"message:{message}", allow_global_save=True,
                                  explicit_save_digest=explicit_save_digest(f"Remember that {asked}")))
    await made("Written by Arslan", present)
    await yes((await made("Proposed by Arslan, accepted", host))["proposal_id"])
    await made("Proposed by Arslan, waiting", host)
    await made("Noticed, waiting: the salary", noticing)
    await yes((await made("Noticed, accepted: the salary", noticing))["proposal_id"])
    await edit(await made("Written by Arslan, then rewritten", present), "The owner wrote other words over it")
    await edit(await made("Written by Arslan, saved unchanged", present), "Written by Arslan, saved unchanged")
    replaced = await made("Typed, then replaced", user)
    await yes((await edit(replaced, "Arslan's words over a typed note, accepted", host))["proposal_id"])
    paused = await made("Typed, then turned off", user)
    async with repository() as repo:
        await repo.set_status(paused["id"], paused["version"], "paused", user)
    gone = await made("Typed, then deleted", user)
    async with repository() as repo:
        await repo.delete_entry(gone["id"], gone["version"], user)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
