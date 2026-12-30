"""v0.1.69: a capability is added whole or not at all.

The user's yes starts an installation that may run on after its call. A stop, a quit or a crash at any point of it
leaves what was there before, or the finished capability, and until it is finished nothing offers it."""
from __future__ import annotations

import asyncio
import os
import sys
import time

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from server.db.models import CapabilitySource, MCPServer, SkillPack
from server.mcp import discovery
from server.mcp.supervisor import StartResult, supervisor
from server.services import (agent_skills, capability_flow, capability_install, capability_scan, mcp_service, osv_check,
                             plugin_package, skill_import)
from tests.server import test_cap7b_plugin_package as cap7b
from tests.server.test_cap7b_plugin_package import installs, repo  # noqa: F401 — fixtures
from tests.server.test_capability_flow import CAND

SKILL = {"id": "library:acme/skills:csv/SKILL.md", "kind": "skill", "name": "csv-tidy", "repo": "acme/skills",
         "path": "csv/SKILL.md", "source": "library", "license": {"spdx": "MIT", "verdict": "usable"}}
PREPARED = {"key": "csv-tidy", "commit": "a" * 40, "full_name": "acme/skills", "license": "MIT",
            "license_source": "repo", "files": {"csv/SKILL.md": "f" * 64}, "scripts": {"tidy.py": "print(1)\n"},
            "references": {}, "skipped": [], "sizes": {}, "hooks": [], "hook_rows": [],
            "info": {"name": "csv-tidy", "description": "Tidy CSV", "body": "## Steps\nTidy it."}}


class Crash(BaseException):
    """The server is gone, as far as anything stored can tell: no handler of the installation sees it."""


def stand_ins(tmp_path, monkeypatch) -> dict:
    """A real installation of one server, but for what needs a network or a program: the license, the lock, the
    package step and the first start. `at[name]` is called as each of the last two is reached."""
    monkeypatch.setattr(capability_install, "capabilities_root", lambda: tmp_path / "data" / "capabilities")
    at = {}

    async def reached(name):
        if name in at:
            await at[name]()

    async def license_(_repo, version=None):
        return "MIT", "LICENSE"

    async def lock(root, identifier, version):
        (root / "requirements.lock").write_text(f"{identifier}=={version}\n")
        return {"file": "requirements.lock", "sha256": "0" * 64, "packages": [{"name": identifier, "version": version}]}

    async def step(root, identifier, lock):
        (root / "half").write_text("x")
        await reached("package")
        return {"command": str(root / "bin"), "args": [], "lock_sha256": "f" * 64}

    async def restart(server_id):
        await reached("trial")
        return StartResult("ready", tools=[{"name": "read"}], tool_count=1)
    async def not_checked(cand, prepared):
        return {"state": "not_checked", "why": "osv_did_not_answer"}
    monkeypatch.setattr(osv_check, "check", not_checked)
    monkeypatch.setattr(capability_install, "source_license", license_)
    monkeypatch.setattr(capability_install, "lock_pypi", lock)
    monkeypatch.setattr(capability_install, "install_pypi", step)
    monkeypatch.setattr(capability_scan, "scan_install", lambda root: {"level": "clean", "findings": []})
    monkeypatch.setattr(supervisor, "restart", restart)
    return at


@pytest.fixture
def world(execution_db, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    return stand_ins(tmp_path, monkeypatch)


async def _all(maker, model):
    async with maker() as db:
        return (await db.execute(select(model))).scalars().all()


def _folders() -> list:
    root = capability_install.capabilities_root()
    return [p for p in root.iterdir() if p.name != ".prepared"] if root.is_dir() else []


def _staged() -> list:
    root = capability_install.capabilities_root() / ".prepared"
    return list(root.iterdir()) if root.is_dir() else []


async def _server() -> dict:
    return await capability_flow.install_mcp(CAND, folders=[], keys={})


async def _skill() -> dict:
    return await capability_flow.install_skill(SKILL, prepared=PREPARED, scan={"level": "clean", "findings": []})


async def _before_or_finished(maker) -> bool:
    """Whether what is stored is a finished capability; it fails when it is neither that nor what was there before."""
    servers, packs = await _all(maker, MCPServer), await _all(maker, SkillPack)
    sources = await _all(maker, CapabilitySource)
    assert not [s for s in sources if s.state == "proposed"]
    if any(s.state == "installed" for s in sources):
        assert all(server.host_allowed for server in servers) and all(pack.enabled for pack in packs)
        assert all((s.test or {}).get("ok") for s in sources)
        assert all(pack.source_id in {s.id for s in sources} for pack in packs)
        assert {s.mcp_server_id for s in sources if s.kind == "mcp"} == {server.id for server in servers}
        if any(s.kind == "plugin" for s in sources):        # every part of it, not what is left of them
            assert (len(servers), len(packs)) == (2, 2)
        return True
    assert servers == [] and packs == [] and _folders() == []
    assert not os.path.lexists(agent_skills.folder("csv-tidy"))
    return False


async def _next_start() -> None:
    await plugin_package.finish_interrupted()
    await agent_skills.sync()


# ── recorded from the start, offered at the end ─────────────────────────────────────────────────────────────────────

async def test_it_is_on_record_before_anything_is_written(execution_db, world):
    seen = []

    async def look():
        [row] = await _all(execution_db, CapabilitySource)
        seen.append((row.state, row.mcp_server_id, [p.name for p in _folders()] == [row.id]))
    world["package"] = look
    assert (await _server())["state"] == "on"
    assert seen == [("proposed", None, True)]


async def test_while_it_is_tried_it_is_off_and_no_switch_turns_it_on(execution_db, world):
    seen = []

    async def look():
        [server] = await _all(execution_db, MCPServer)
        with pytest.raises(ValueError):
            await mcp_service.set_host_allowed(server.id, True)
        [server], [row] = await _all(execution_db, MCPServer), await _all(execution_db, CapabilitySource)
        seen.append((server.host_allowed, row.state))
    world["trial"] = look
    out = await _server()
    assert seen == [(False, "proposed")] and out["state"] == "on"
    [server], [row] = await _all(execution_db, MCPServer), await _all(execution_db, CapabilitySource)
    assert server.host_allowed is True and (row.state, row.test["ok"]) == ("installed", True)


async def test_the_trials_own_listing_is_pinned_while_it_is_unfinished(execution_db, world):
    """The pin (CAP5a) is written by the first listing, which comes while the row is still unfinished."""
    seen = []

    async def look():
        [server] = await _all(execution_db, MCPServer)
        async with execution_db() as db:
            seen.append((await discovery._source_of(db, server.id)) is not None)
    world["trial"] = look
    await _server()
    assert seen == [True]


@pytest.mark.parametrize("what", ["capability", "server"])
async def test_one_removed_while_it_is_tried_stays_removed(execution_db, world, what):
    async def take():
        [row] = await _all(execution_db, CapabilitySource)
        await (capability_install.remove(row.id) if what == "capability" else mcp_service.delete_server(row.mcp_server_id))
    world["trial"] = take
    out = await _server()
    assert out["state"] == "failed" and out["code"] == "removed"
    assert await _before_or_finished(execution_db) is False


# ── a stop ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["package", "trial"])
async def test_a_stop_leaves_what_was_there_before(execution_db, world, where):
    reached = asyncio.Event()

    async def hang():
        reached.set()
        await asyncio.sleep(60)
    world[where] = hang
    going = asyncio.ensure_future(_server())
    await asyncio.wait_for(reached.wait(), 30)
    going.cancel()
    with pytest.raises(asyncio.CancelledError):
        await going
    assert await _before_or_finished(execution_db) is False and _staged() == []
    [row] = await _all(execution_db, CapabilitySource)
    assert (row.state, row.error, row.mcp_server_id) == ("failed", "interrupted", None)


async def test_an_error_nobody_foresaw_leaves_what_was_there_before_too(execution_db, world):
    async def breaks():
        raise RuntimeError("the database went away")
    world["package"] = breaks
    with pytest.raises(RuntimeError):
        await _server()
    assert await _before_or_finished(execution_db) is False


@pytest.mark.skipif(sys.platform == "win32", reason="process groups")
async def test_a_stopped_step_ends_with_everything_it_started(tmp_path):
    from server.services import terminal_exec
    pids = []
    token = terminal_exec.ON_SPAWN.set(lambda pid, *_how: pids.append(pid))
    try:
        going = asyncio.ensure_future(capability_install._run(
            ["/bin/sh", "-c", "sleep 60 & echo $! > child; wait"], cwd=tmp_path, env={"PATH": "/usr/bin:/bin"}))
        end = time.monotonic() + 30
        while not (tmp_path / "child").is_file() or not (tmp_path / "child").read_text().strip():
            assert time.monotonic() < end
            await asyncio.sleep(0.02)
        child = int((tmp_path / "child").read_text())
        going.cancel()
        began = time.monotonic()
        with pytest.raises(asyncio.CancelledError):
            await going
        assert time.monotonic() - began < 30            # not when the child ends by itself
    finally:
        terminal_exec.ON_SPAWN.reset(token)
    [group] = pids                                  # told to whoever keeps it for a crash
    for _ in range(100):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.02)
    else:
        pytest.fail("what the step started still runs")
    with pytest.raises((ProcessLookupError, PermissionError)):
        os.killpg(group, 0)


@pytest.mark.skipif(sys.platform == "win32", reason="process groups")
async def test_a_step_whose_own_process_ended_leaves_no_child_at_its_limit(tmp_path, monkeypatch):
    """The child holds the output open, so the step is still waited for, though its own process is gone."""
    monkeypatch.setattr(capability_install, "STEP_TIMEOUT_S", 3)
    with pytest.raises(capability_install.InstallFailure):
        await capability_install._run(["/bin/sh", "-c", "sleep 60 & echo $! > child"], cwd=tmp_path,
                                      env={"PATH": "/usr/bin:/bin"})
    child = int((tmp_path / "child").read_text())
    for _ in range(100):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.02)
    pytest.fail("what the step started still runs")


async def test_a_plugins_parts_are_off_until_the_whole_of_it_is_in(execution_db, tmp_path, monkeypatch, request):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    request.getfixturevalue("installs"), request.getfixturevalue("repo")
    real, seen = skill_import.install_prepared, []

    async def look(*a, **k):
        out = await real(*a, **k)
        seen.append(([p.enabled for p in await _all(execution_db, SkillPack)],
                     {s.host_allowed for s in await _all(execution_db, MCPServer)}))
        return out
    monkeypatch.setattr(skill_import, "install_prepared", look)
    await cap7b._propose()
    assert seen and all(not any(packs) and servers == {False} for packs, servers in seen)
    assert await _before_or_finished(execution_db) is True


# ── after every commit there is ─────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def at_commit(monkeypatch):
    """`at_commit(n, before=…, after=…)`: calls one of them around the n-th commit from now."""
    real, left = AsyncSession.commit, {}

    async def commit(self):
        mine = {}
        if left:
            left["n"] -= 1
            if left["n"] == 0:
                mine = dict(left)
                left.clear()
        if mine.get("before"):
            mine["before"]()
        await real(self)
        if mine.get("after"):
            mine["after"]()
    monkeypatch.setattr(AsyncSession, "commit", commit)

    def arm(n, **calls):
        left.clear()
        left.update(n=n, **calls)
    yield arm
    left.clear()


DIED = []


def _dies():
    DIED.append(True)
    raise Crash


@pytest.mark.parametrize("how", ["a crash after", "a stop after", "a stop during",
                                 *(f"a stop, and a crash after the undoing's commit {k}" for k in (1, 2, 3))])
@pytest.mark.parametrize("kind", ["server", "skill", "plugin"])
async def test_around_any_commit_a_crash_or_a_stop_leaves_one_of_the_two(execution_db, tmp_path, monkeypatch, request,
                                                                        at_commit, kind, how):
    if kind == "plugin":
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        request.getfixturevalue("installs"), request.getfixturevalue("repo")
        add = cap7b._propose
    else:
        request.getfixturevalue("world")
        add = _server if kind == "server" else _skill
    cut = 0
    for n in range(1, 40):
        DIED.clear()
        going = asyncio.ensure_future(add())

        def stops_and_dies(going=going):
            going.cancel()
            at_commit(int(how[-1]), after=_dies)
        at_commit(n, **({"after": _dies} if how == "a crash after" else
                        {"after": going.cancel} if how == "a stop after" else
                        {"before": going.cancel} if how == "a stop during" else {"after": stops_and_dies}))
        try:
            await going
        except (Crash, asyncio.CancelledError):
            cut += 1
            at_commit(1000)
            if DIED:                                # the caller of a handed-back one sees only its own stop
                await _next_start()
            finished = await _before_or_finished(execution_db)
            assert not (finished and not DIED), f"stopped at commit {n}, and it is on"
            if finished:
                break
            async with execution_db() as db:        # what a failed one leaves in the dossier isn't in the next one's way
                for row in (await db.execute(select(CapabilitySource))).scalars():
                    await db.delete(row)
                await db.commit()
            continue
        assert await _before_or_finished(execution_db) is True
        break
    else:
        pytest.fail("it never came to an end")
    assert cut >= {"server": 3, "skill": 1, "plugin": 5}[kind]


# ── a skill's folder ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["writing", "written"])
async def test_a_crash_while_a_skills_files_go_in_leaves_no_skill(execution_db, world, monkeypatch, where):
    """Neither a folder that reads as another tool's skill, nor one in the way of the next try."""
    with monkeypatch.context() as patch:
        if where == "writing":
            real = agent_skills.write_new

            def stops(base, files):
                real(base, dict(list(files.items())[:1]))
                raise Crash
            patch.setattr(agent_skills, "write_new", stops)
        else:
            async def stops(*_a, **_k):
                raise Crash
            patch.setattr(skill_import, "_install_row", stops)
        patch.setattr(capability_install, "to_trash", lambda *_a, **_k: None)      # a dead server tidies nothing up
        patch.setattr(agent_skills, "forget", lambda _key: None)
        with pytest.raises(Crash):
            await _skill()
    await _next_start()
    assert await _before_or_finished(execution_db) is False
    assert list(agent_skills.root().iterdir()) == []
    assert (await _skill())["state"] == "on" and await _before_or_finished(execution_db) is True


async def test_a_folder_edited_since_the_crash_is_not_thrown_away(execution_db, world, monkeypatch):
    async def stops(*_a, **_k):
        raise Crash
    with monkeypatch.context() as patch:
        patch.setattr(skill_import, "_install_row", stops)
        patch.setattr(capability_install, "to_trash", lambda *_a, **_k: None)
        patch.setattr(agent_skills, "forget", lambda _key: None)
        with pytest.raises(Crash):
            await _skill()
    file = agent_skills.folder("csv-tidy") / "SKILL.md"
    file.write_text(file.read_text() + "\nMy own line.\n")
    await _next_start()
    assert "My own line." in file.read_text()
    [pack] = await _all(execution_db, SkillPack)
    assert pack.enabled is False                            # read as any folder Arslan didn't make


async def test_another_tools_folder_under_the_same_name_stays_as_it_is(execution_db, world):
    theirs = agent_skills.folder("csv-tidy")
    theirs.mkdir(parents=True)
    (theirs / "SKILL.md").write_text("theirs")
    assert (await _skill())["state"] == "failed"
    assert (theirs / "SKILL.md").read_text() == "theirs" and await _all(execution_db, CapabilitySource) == []


async def test_a_skill_whose_row_an_older_backup_took_is_not_thrown_away(execution_db, world):
    """Only what a crash cut short goes to the Trash; a whole folder with no row is read as it always was."""
    assert (await _skill())["state"] == "on"
    async with execution_db() as db:
        await db.delete(await db.get(SkillPack, "csv-tidy"))
        await db.commit()
    await agent_skills.sync()
    [pack] = await _all(execution_db, SkillPack)
    assert pack.enabled is False and agent_skills.folder("csv-tidy").is_dir()
