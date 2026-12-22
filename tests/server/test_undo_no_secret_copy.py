"""A file named like a secret is never copied into a checkpoint, wherever it is: in a saved folder (`_copy_tree`) and, just
before write_file or edit_file changes it, in a folder the checkpoint leaves out (`_save_written`, which didn't check the
name). It is recorded by name, so an undo leaves it as it is and says so. Every file here is made up."""
import os
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from server.registry import file_tools
from server.services import checkpoints, execution_context, file_reader, workspace_paths
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture

OLD, NEW = "MODE=old-made-up\n", "MODE=new-made-up\n"


@pytest.fixture(autouse=True)
def _checkpoints(ws, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    checkpoints._reset_for_tests()
    yield
    checkpoints._reset_for_tests()


def _stored(run_id: int, text: str = "old-made-up") -> list[str]:
    """Every file of the run's checkpoint, the manifest too, that holds `text`."""
    top = checkpoints.root_dir() / str(run_id)
    return sorted(str(p.relative_to(top)) for p in top.rglob("*") if p.is_file() and text.encode() in p.read_bytes())


def _trash(tmp_path) -> list[str]:
    trash = tmp_path / "home" / ".Trash"
    return sorted(p.name for p in trash.iterdir()) if trash.exists() else []


async def _write(run_id: int, path: Path, text: str = NEW) -> None:
    """What write_file and edit_file do: the save, then the write."""
    await checkpoints.ensure(run_id, [next(p for p in path.parents if p.name == "ws")], written=path)
    path.write_text(text)


async def _edit(path: str, old: str, new: str) -> None:
    done = await file_tools.EditFileExecutor().execute({"path": path, "old_string": old, "new_string": new})
    assert done["ok"] is True, done


@pytest.mark.parametrize("name", [".env", ".ENV", ".env.local", ".Env.Production", "server.key", "SERVER.PEM", "id_rsa",
                                  "ID_ED25519.bak"])
@pytest.mark.parametrize("folder", ["node_modules/pkg", "sub"], ids=["left-out folder", "saved folder"])
async def test_a_secret_named_file_is_not_copied_and_undo_leaves_it_and_says_so(ws, tmp_path, folder, name):  # noqa: F811
    path = ws.resolve() / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(OLD)
    await _write(1, path)
    assert _stored(1) == []
    await checkpoints.finish(1)
    assert _stored(1) == [] and _stored(1, "new-made-up") == []
    [out] = (await checkpoints.restore_files(1, every=True))["runs"]
    assert path.read_text() == NEW and _trash(tmp_path) == []
    assert out["not_saved"] == [f"{folder}/{name}"] and out["restored"] == out["trashed"] == out["failed"] == []


async def test_the_file_tools_themselves_leave_no_copy(ws, tmp_path):  # noqa: F811
    folder = ws.resolve() / "dist"
    folder.mkdir()
    (folder / ".env").write_text("DEBUG=true\nKEY=old-made-up\n")
    (folder / "app.js").write_text("old app")
    with execution_context.bind_run(2):
        await _edit("dist/.env", "DEBUG=true", "DEBUG=false")
        await _edit("dist/app.js", "old app", "new app")
    await checkpoints.finish(2)
    assert _stored(2) == [] and _stored(2, "old app") == ["copy-0/dist/app.js"]
    [out] = (await checkpoints.restore_files(2))["runs"]
    assert (folder / ".env").read_text() == "DEBUG=false\nKEY=old-made-up\n" and (folder / "app.js").read_text() == "old app"
    assert out["not_saved"] == ["dist/.env"] and out["restored"] == ["dist/app.js"]


async def test_a_second_write_in_the_run_keeps_the_first_record(ws):  # noqa: F811
    path = ws.resolve() / "build" / ".env"
    path.parent.mkdir()
    path.write_text(OLD)
    for text in (NEW, "MODE=third\n"):
        await _write(3, path, text)
    [root] = checkpoints.manifest(3)["roots"]
    assert root["written"] == ["build/.env"] and "build/.env" in root["secret"]
    assert root["unsaved"]["build/.env"][0] == len(OLD) and _stored(3) == []


@pytest.mark.parametrize("folder", ["node_modules", "sub"], ids=["left-out folder", "saved folder"])
async def test_a_new_secret_named_file_goes_to_the_trash_as_before(ws, tmp_path, folder):  # noqa: F811
    path = ws.resolve() / folder / ".env"
    path.parent.mkdir(exist_ok=True)
    await _write(4, path)
    await checkpoints.finish(4)
    [out] = (await checkpoints.restore_files(4))["runs"]
    assert not path.exists() and out["trashed"] == [f"{folder}/.env"] and out["not_saved"] == []
    assert len(_trash(tmp_path)) == 1 and _stored(4, "new-made-up") == []


@pytest.mark.parametrize("folder", ["node_modules", "sub"], ids=["left-out folder", "saved folder"])
async def test_a_link_is_judged_by_the_file_it_leads_to(ws, folder):  # noqa: F811
    """The tools write the file a link leads to, so that file's own name decides, in both kinds of folder."""
    here = ws.resolve() / folder
    here.mkdir(exist_ok=True)
    (here / ".env").write_text("DEBUG=true\nKEY=old-made-up\n")
    os.symlink(".env", here / "notes.txt")                     # a harmless name for a secret-named file
    (here / "settings.txt").write_text("DEBUG=true\nMODE=plain-made-up\n")
    os.symlink("settings.txt", here / ".env.local")            # a secret name for a harmless-named one
    with execution_context.bind_run(5):
        for link in ("notes.txt", ".env.local"):
            await _edit(f"{folder}/{link}", "DEBUG=true", "DEBUG=false")
    assert _stored(5) == [] and _stored(5, "plain-made-up") == [f"copy-0/{folder}/settings.txt"]
    await checkpoints.finish(5)
    [out] = (await checkpoints.restore_files(5))["runs"]
    assert "DEBUG=false" in (here / ".env").read_text() and "DEBUG=true" in (here / "settings.txt").read_text()
    assert out["not_saved"] == [f"{folder}/.env"] and out["restored"] == [f"{folder}/settings.txt"]
    assert (here / "notes.txt").is_symlink() and (here / ".env.local").is_symlink()


async def test_a_python_environment_under_another_name(ws):  # noqa: F811
    """Left out by its marker, not its name: the same check applies there."""
    env = ws.resolve() / "myenv"
    env.mkdir()
    (env / "pyvenv.cfg").write_text("home = /usr/bin\n")
    (env / ".env").write_text(OLD)
    await _write(6, env / ".env")
    await checkpoints.finish(6)
    [root] = checkpoints.manifest(6)["roots"]
    assert _stored(6) == [] and root["excluded"] == ["myenv"] and root["not_saved"] == ["myenv/.env"]


async def test_a_change_of_the_same_size_is_known_by_its_time(ws):  # noqa: F811
    folder = ws.resolve() / "dist"
    folder.mkdir()
    for name in (".env", ".env.local"):
        (folder / name).write_text(OLD)
        os.utime(folder / name, ns=(10**18, 10**18))
        await checkpoints.ensure(7, [ws.resolve()], written=folder / name)      # .env.local: the write never happened
    (folder / ".env").write_text(OLD.upper())
    await checkpoints.finish(7)
    assert checkpoints.manifest(7)["roots"][0]["not_saved"] == ["dist/.env"]


# ── What undo never copies: what reading hides, and more ──────────────────────────────────────────

MORE = [".envrc", ".netrc", ".npmrc", ".env~", "credentials", "server.key.bak", "server.key.old", "server.key.orig",
        "server.key~", "AuthKey_ABC123.p8"]


def test_everything_hidden_on_read_is_never_copied_and_the_reading_list_is_no_wider():
    assert set(workspace_paths.HIDDEN_ON_READ) < set(workspace_paths.NEVER_COPIED_FOR_UNDO)
    for name in (".env", ".env.local", "server.key", "cert.pem", "a.p12", "a.pfx", "id_rsa", "id_dsa.old", "id_ecdsa",
                 "id_ed25519.pub"):
        assert workspace_paths.is_secret_name(name) and workspace_paths.is_never_copied_name(name), name
    for name in MORE:
        assert workspace_paths.is_never_copied_name(name) and not workspace_paths.is_secret_name(name), name
    for name in ("environment.md", "monkey.txt", "credentials.md", "package.json", ".gitignore", "key.txt",
                 "sort.key.ts", "messages.key.json", "Deck.key.pdf", "cart.p8", ".env-cmdrc"):      # ordinary files
        assert not workspace_paths.is_never_copied_name(name), name


@pytest.mark.parametrize("name", MORE)
@pytest.mark.parametrize("folder", ["node_modules/pkg", "sub"], ids=["left-out folder", "saved folder"])
async def test_a_name_on_the_stores_own_list_is_not_copied_and_undo_says_so(ws, tmp_path, folder, name):  # noqa: F811
    path = ws.resolve() / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(OLD)
    await _write(20, path)
    await checkpoints.finish(20)
    [out] = (await checkpoints.restore_files(20, every=True))["runs"]
    assert _stored(20) == [] and path.read_text() == NEW and _trash(tmp_path) == []
    assert out["not_saved"] == [f"{folder}/{name}"]


@pytest.mark.parametrize("git", [".git", ".git/modules/lib", ".git/modules/lib/modules/in"])
@pytest.mark.parametrize("kind", ["refs", "logs/refs"])
async def test_a_branch_with_such_a_name_does_not_stop_the_repository_from_going_back(ws, git, kind):  # noqa: F811
    top = ws.resolve()
    branch = top / git / kind / "heads" / "credentials"
    branch.parent.mkdir(parents=True)
    branch.write_text("1" * 40)
    (top / ".git" / "HEAD").write_text("the user's")
    (top / ".git" / "credentials").write_text(OLD)                 # git's own sign-in file is no branch
    await checkpoints.ensure(21, [top])
    (top / ".git" / "HEAD").write_text("the turn's")
    await checkpoints.finish(21)
    assert (checkpoints.clone_of(21, top) / branch.relative_to(top)).exists() and _stored(21) == []
    [out] = (await checkpoints.restore_files(21, every=True))["runs"]
    assert out["git"] == "restored" and (top / ".git" / "HEAD").read_text() == "the user's" and branch.exists()


async def test_a_repository_in_a_folder_keeps_its_branches_by_the_same_rule(ws):  # noqa: F811
    top = ws.resolve()
    heads = top / "lib" / ".git" / "refs" / "heads"
    heads.mkdir(parents=True)
    for name in ("credentials", "made.key"):
        (heads / name).write_text("1" * 40)
    await checkpoints.ensure(24, [top])
    for path in list(heads.iterdir()):
        path.unlink()
    await checkpoints.finish(24)
    assert checkpoints.summary(24, 0.0)["unsaved"]["secret"][0]["path"] == "lib/.git/refs/heads/made.key"
    await checkpoints.restore_files(24, every=True)
    assert [path.name for path in heads.iterdir()] == ["credentials"]          # the reading list still applies


async def test_a_repository_the_turn_made_stays_with_its_sign_in_file(ws):  # noqa: F811
    top = ws.resolve()
    await checkpoints.ensure(25, [top], written=top / ".git" / "credentials")
    (top / ".git").mkdir()
    (top / ".git" / "credentials").write_text(NEW)
    await checkpoints.finish(25)
    with pytest.raises(checkpoints.Refused) as refused:
        await checkpoints.restore_files(25, add=[(str(top), ".git")])
    [out] = (await checkpoints.restore_files(25, every=True))["runs"]
    assert refused.value.code == "not_listed" and out["left"] == [".git"] and out["failed"] == []
    assert (top / ".git" / "credentials").read_text() == NEW and _stored(25) == []


@pytest.mark.parametrize("then", ["as it was", "changed by the turn", "changed since", "deleted by the turn"])
async def test_gits_own_sign_in_file_stays_when_the_repository_goes_back(ws, tmp_path, then):  # noqa: F811
    """`.git` goes back whole, but this file isn't in the copy: it is taken out of the one that goes to the Trash."""
    top = ws.resolve()
    kept = [top / ".git" / "credentials", top / ".git" / "modules" / "lib" / "credentials"]
    kept[1].parent.mkdir(parents=True)
    for path in kept:
        path.write_text(OLD)
    (top / ".git" / "HEAD").write_text("the user's")
    await checkpoints.ensure(22, [top])
    (top / ".git" / "HEAD").write_text("the turn's")
    if then == "changed by the turn":
        kept[0].write_text(NEW)
    elif then == "deleted by the turn":
        kept[0].unlink()
    await checkpoints.finish(22)
    if then == "changed since":
        kept[0].write_text(NEW)
    [out] = (await checkpoints.restore_files(22, every=True))["runs"]
    assert out["git"] == "restored" and out["failed"] == [] and (top / ".git" / "HEAD").read_text() == "the user's"
    assert kept[1].read_text() == OLD and _stored(22) == []
    assert kept[0].exists() != (then == "deleted by the turn")
    if kept[0].exists():
        assert kept[0].read_text() == (OLD if then == "as it was" else NEW)
    trashed = tmp_path / "home" / ".Trash" / out["trash"][".git"]
    assert (trashed / "HEAD").read_text() == "the turn's" and not (trashed / "credentials").exists()


async def test_a_sign_in_file_that_cant_be_taken_back_out_is_named_with_its_place(ws, monkeypatch):  # noqa: F811
    top = ws.resolve()
    (top / ".git").mkdir()
    (top / ".git" / "credentials").write_text(OLD)
    (top / ".git" / "HEAD").write_text("the user's")
    await checkpoints.ensure(23, [top])
    (top / ".git" / "HEAD").write_text("the turn's")
    await checkpoints.finish(23)
    real = os.rename

    def rename(src, dst, **more):
        if src == "credentials":
            raise OSError(5, "made up")
        return real(src, dst, **more)
    monkeypatch.setattr(checkpoints.os, "rename", rename)
    [out] = (await checkpoints.restore_files(23, every=True))["runs"]
    assert out["git"] == "restored" and out["failed"] == [".git/credentials"]
    assert Path(out["in_trash"][".git/credentials"]).read_text() == OLD


async def test_a_repository_with_a_file_that_couldnt_be_copied_still_stays(ws, monkeypatch):  # noqa: F811
    """Only a name on the list is left out on purpose; anything else missing from the copy means a half repository."""
    top = ws.resolve()
    (top / ".git").mkdir()
    for name in ("HEAD", "packed-refs"):
        (top / ".git" / name).write_text("the user's")
    real = checkpoints._clone_file

    def clone(src, *rest):
        if src.name == "packed-refs":
            raise OSError(5, "made up")
        return real(src, *rest)
    monkeypatch.setattr(checkpoints, "_clone_file", clone)
    await checkpoints.ensure(24, [top])
    (top / ".git" / "HEAD").write_text("the turn's")
    await checkpoints.finish(24)
    [out] = (await checkpoints.restore_files(24, every=True))["runs"]
    assert out["git"] == "kept" and (top / ".git" / "HEAD").read_text() == "the turn's"


# ── The name as the disk reads it ─────────────────────────────────────────────────────────────────

SPELLINGS = [("id_rsa", "id_r\u017fa"), ("id_dsa.old", "ID_D\u017fA.OLD"), ("server.key", "server.\u212aey"),
             ("id_rsa", "\uff49d_rsa"), ("server.key", "server.\uff4bey"), ("id_rsa", "id_rsa\u0301"),
             ("cl\u00e9.key", "cle\u0301.key"), ("id_rsa", "ID_RSA")]


@pytest.mark.parametrize("name, asked", SPELLINGS, ids=[ascii(asked) for _, asked in SPELLINGS])
@pytest.mark.parametrize("folder", ["dist", "sub"])
async def test_a_key_asked_for_by_another_spelling_is_refused_and_not_copied(ws, folder, name, asked):  # noqa: F811
    """On macOS most of these open the key itself. Where one doesn't, a file of that name is judged by the name."""
    here = ws.resolve() / folder
    here.mkdir(exist_ok=True)
    (here / name).write_text("made-up-start\nold-made-up\n")
    if not (here / asked).exists():
        (here / asked).write_text("made-up-start\nold-made-up\n")
    path = f"{folder}/{asked}"
    with execution_context.bind_run(8):
        said = [await file_tools.ReadFileExecutor().execute({"path": path}),
                await file_tools.EditFileExecutor().execute(
                    {"path": path, "old_string": "made-up-start", "new_string": "changed"}),
                await file_tools.WriteFileExecutor().execute({"path": path, "content": "changed"})]
        await checkpoints.ensure(8, [ws.resolve()], written=here / asked)              # the store by itself
    assert [one["ok"] for one in said] == [False] * 3 and "old-made-up" not in str(said)
    assert _stored(8) == [] and "made-up-start" in (here / name).read_text()
    with pytest.raises(file_reader.NotReadable, match="hidden"):
        file_reader.read_bytes(str(here / asked), [ws.resolve()])


@pytest.mark.parametrize("folder", ["dist", "sub"])
async def test_only_the_disk_knows_the_name(ws, monkeypatch, folder):  # noqa: F811
    """A spelling no folding explains (some disks ignore certain characters): the name the open file has decides."""
    here = ws.resolve() / folder
    here.mkdir(exist_ok=True)
    plain = here / "plain.txt"
    plain.write_text("old-made-up\n")
    fd_path = workspace_paths.fd_path
    monkeypatch.setattr(workspace_paths, "fd_path", lambda fd: here / "id_rsa" if fd_path(fd) == plain else fd_path(fd))
    with execution_context.bind_run(9):
        read = await file_tools.ReadFileExecutor().execute({"path": f"{folder}/plain.txt"})
        edited = await file_tools.EditFileExecutor().execute(
            {"path": f"{folder}/plain.txt", "old_string": "old-made-up", "new_string": "changed"})
        found = await file_tools.SearchFilesExecutor().execute({"query": "old-made-up", "path": folder})
        await checkpoints.ensure(9, [ws.resolve()], written=plain)
    assert read["ok"] is False and edited["ok"] is False and found["matches"] == [] and _stored(9) == []
    with pytest.raises(checkpoints.NoDiff, match="hidden"):
        checkpoints._read_side(ws.resolve(), (folder, "plain.txt"))
    with pytest.raises(file_reader.NotReadable, match="hidden"):
        file_reader.read_bytes(str(plain), [ws.resolve()])


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the disk's own name for a path is read on macOS only")
def test_the_disks_name_for_a_path(ws):  # noqa: F811
    top = ws.resolve()
    (top / "Server.PEM").write_text("x")
    os.symlink("Server.PEM", top / "Link.txt")
    if not (top / "server.pem").exists():
        pytest.skip("a disk that keeps letter case apart")
    assert workspace_paths.name_on_disk(top / "\u017ferver.pem") == "Server.PEM"
    assert workspace_paths.name_on_disk(top / "link.txt") == "Link.txt"             # the link's own, never followed
    assert workspace_paths.name_on_disk(top / "none") is None


def test_a_path_goes_by_the_name_asked_and_by_the_disks(ws, monkeypatch):  # noqa: F811
    assert not workspace_paths.goes_by(ws / "plain.txt", workspace_paths.is_secret_name)
    monkeypatch.setattr(workspace_paths, "name_on_disk", lambda path: "id_rsa")
    assert workspace_paths.goes_by(ws / "plain.txt", workspace_paths.is_secret_name)
    monkeypatch.setattr(workspace_paths, "name_on_disk", lambda path: None)
    assert workspace_paths.goes_by(ws / "id_rsa", workspace_paths.is_secret_name)


def test_an_open_file_whose_name_cant_be_told_is_refused(ws, monkeypatch):  # noqa: F811
    path = ws / "plain.txt"
    path.write_text("x")
    monkeypatch.setattr(workspace_paths, "fd_path", lambda fd: None)
    with open(path) as f:
        assert workspace_paths.goes_by(path, workspace_paths.is_secret_name, f.fileno())


async def test_every_caller_given_a_path_asks_the_disk_for_its_name(ws, monkeypatch):  # noqa: F811
    """The write card, the window, desktop_open and the masked view, each with a file only the disk calls a secret."""
    from server.orchestrator import tool_gates
    from server.registry import hands_tools
    path = ws.resolve() / "plain.txt"
    path.write_text(OLD)
    args = {"path": "plain.txt", "content": "x"}
    outside = ws.resolve().parent / "elsewhere.txt"
    outside.write_text(OLD)
    assert not await tool_gates._over_a_file_undo_skips("write_file", args)
    assert file_reader._hidden(path, ws.resolve()) is False and not workspace_paths.masked(path, secrets=[])
    assert (await hands_tools._readable(str(outside)))[2] is None
    monkeypatch.setattr(workspace_paths, "name_on_disk", lambda path: "credentials")
    assert await tool_gates._over_a_file_undo_skips("write_file", args)
    monkeypatch.setattr(workspace_paths, "name_on_disk", lambda path: "id_rsa")
    assert file_reader._hidden(path, ws.resolve()) and (await hands_tools._readable(str(outside)))[2] is not None
    monkeypatch.setattr(workspace_paths, "name_on_disk", lambda path: ".env")
    assert workspace_paths.masked(path, secrets=[])


async def test_a_link_counts_by_the_name_asked_and_by_where_it_leads(ws):  # noqa: F811
    top = ws.resolve()
    (top / "id_rsa").write_text("old-made-up\n")
    (top / "plain.txt").write_text("plain\n")
    os.symlink("id_rsa", top / "notes.txt")
    os.symlink("plain.txt", top / "id_dsa")
    for link in ("notes.txt", "id_dsa", "id_d\u017fa"):
        read = await file_tools.ReadFileExecutor().execute({"path": link})
        assert read["ok"] is False, (link, read)


# ── Something else in the file's place ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("plain_copy", [False, True], ids=["clone", "plain copy"])
@pytest.mark.parametrize("folder", ["dist", "sub"], ids=["one file", "whole folder"])
@pytest.mark.parametrize("other", ["a folder", "a link", "a pipe"])
async def test_what_is_swapped_in_for_the_file_is_not_copied(ws, monkeypatch, folder, plain_copy, other):  # noqa: F811
    """clonefile(2) copies a folder whole. The swap is made between the check of the file and its copy."""
    if plain_copy:
        monkeypatch.setattr(checkpoints, "sys", types.SimpleNamespace(platform="linux"))
    path = ws.resolve() / folder / "app.js"
    path.parent.mkdir(exist_ok=True)
    path.write_text("plain")
    away = ws.resolve().parent / "away.txt"
    away.write_text(OLD)
    real = checkpoints._clone_file

    def swapped(src, dst, *rest):
        if Path(src) == path and path.is_file() and not path.is_symlink():
            path.unlink()
            if other == "a folder":
                path.mkdir()
                (path / ".env").write_text(OLD)
            elif other == "a link":
                path.symlink_to(away)
            else:
                os.mkfifo(path)                    # opening one to read must not wait for a writer
        return real(src, dst, *rest)
    monkeypatch.setattr(checkpoints, "_clone_file", swapped)
    await checkpoints.ensure(10, [ws.resolve()], written=path)
    assert _stored(10) == [] and checkpoints.manifest(10)["roots"][0]["failed"] == [f"{folder}/app.js"]
    assert not os.path.lexists(checkpoints.clone_of(10, ws.resolve()) / folder / "app.js")


@pytest.mark.parametrize("plain_copy", [False, True], ids=["clone", "plain copy"])
async def test_what_is_swapped_in_after_the_open_changes_nothing(ws, monkeypatch, plain_copy):  # noqa: F811
    """The file that was opened and judged is the one copied; what has its name by then never is."""
    if plain_copy:
        monkeypatch.setattr(checkpoints, "sys", types.SimpleNamespace(platform="linux"))
    path = ws.resolve() / "dist" / "app.js"
    path.parent.mkdir()
    path.write_text("plain")
    real = checkpoints._never_copied

    def judged(rel, src, fd=None):
        said = real(rel, src, fd)
        if fd is not None and src == path:
            (path.parent / ".env").write_text(OLD)
            os.replace(path.parent / ".env", path)
        return said
    monkeypatch.setattr(checkpoints, "_never_copied", judged)
    await checkpoints.ensure(25, [ws.resolve()], written=path)
    assert path.read_text() == OLD and _stored(25) == []
    assert (checkpoints.clone_of(25, ws.resolve()) / "dist" / "app.js").read_text() == "plain"


async def test_a_plain_copy_goes_back_with_its_mode_and_time(ws, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checkpoints, "sys", types.SimpleNamespace(platform="linux"))
    path = ws.resolve() / "run.sh"
    path.write_text("the user's")
    path.chmod(0o750)
    os.utime(path, ns=(10 ** 18, 10 ** 18))
    await _write(26, path)
    path.chmod(0o600)
    await checkpoints.finish(26)
    await checkpoints.restore_files(26)
    st = path.stat()
    assert path.read_text() == "the user's" and st.st_mode & 0o777 == 0o750 and st.st_mtime_ns == 10 ** 18


@pytest.mark.parametrize("name", [".env", "app.js"])
async def test_a_file_that_became_a_left_out_folder_leaves_the_turn_undoable(ws, name):  # noqa: F811
    """`build` is a script when the turn starts; a command puts a folder in its place."""
    top = ws.resolve()
    (top / "build").write_text("#!/bin/sh\n")
    (top / "report.md").write_text("the user's")
    await _write(11, top / "report.md", "the run's")
    (top / "build").unlink()
    (top / "build").mkdir()
    (top / "build" / name).write_text(OLD)
    await _write(11, top / "build" / name)
    await checkpoints.finish(11)
    [out] = (await checkpoints.restore_files(11))["runs"]
    assert (top / "report.md").read_text() == "the user's" and (top / "build" / name).read_text() == NEW
    assert _stored(11) == [] and out["not_saved"] == [f"build/{name}"]


async def test_a_move_nobody_looked_at_first_is_held(ws):  # noqa: F811
    """The save is told of a command before it runs; if that ever fails, the file is left, not taken for a new one."""
    top = ws.resolve()
    (top / "dist").mkdir()
    (top / "dist" / ".env").write_text("MODE=made-up\n")
    await checkpoints.ensure(19, [top])
    started = time.time()
    (top / "dist" / ".env").rename(top / "settings.txt")
    await checkpoints.note_command(19, top, started, time.time(), "mv dist/.env settings.txt")
    await _write(19, top / "report.md")
    await checkpoints.finish(19)
    [out] = (await checkpoints.restore_files(19))["runs"]
    assert out["trashed"] == ["report.md"] and "settings.txt" in _held(out)


async def test_a_move_from_another_disk_is_known_by_its_names(ws):  # noqa: F811
    """Between two disks `mv` copies and deletes, so nothing keeps its identity: a folder counts as moved to a folder, a
    file never as moved to the folder it only passed through (what the turn makes there is still its own)."""
    top = ws.resolve()
    for name in ("dist/pkg", "build", "sub"):
        (top / name).mkdir(parents=True, exist_ok=True)
    (top / "dist/pkg/.env").write_text("MODE=made-up\n")
    (top / "build/.env").write_text("MODE=made-up too\n")
    line = "mv dist/pkg conf && mv build/.env sub/ && mv sub/.env settings.txt"
    await checkpoints.ensure(20, [top], command=line)
    started = time.time()
    shutil.copytree(top / "dist/pkg", top / "conf")
    shutil.rmtree(top / "dist/pkg")
    shutil.copyfile(top / "build/.env", top / "settings.txt")
    (top / "build/.env").unlink()
    await checkpoints.note_command(20, top, started, time.time(), line)
    await _write(20, top / "sub/made.txt")
    await checkpoints.finish(20)
    came = checkpoints.manifest(20)["came_from"]
    assert [one["path"] for one in came[str(top / "conf")]] == [str(top / "dist/pkg")] and str(top / "sub") not in came
    [out] = (await checkpoints.restore_files(20))["runs"]
    assert "conf/" in _held(out) and "sub/made.txt" in out["trashed"], out


async def test_a_folder_that_became_a_file_since_the_turn_is_kept(ws):  # noqa: F811
    top = ws.resolve()
    (top / "sub" / "a.txt").write_text("the user's")
    await _write(18, top / "sub" / "a.txt", "the run's")
    await _write(18, top / "made.txt")
    await checkpoints.finish(18)
    (top / "sub").rename(top / "old")
    (top / "sub").write_text("a file now")
    [out] = (await checkpoints.restore_files(18))["runs"]
    assert out["user_changed"] == ["sub/a.txt"] and out["trashed"] == ["made.txt"]


# ── A file that got its name by a move ────────────────────────────────────────────────────────────

async def _run(run_id: int, folder: Path, command: str) -> None:
    """What run_command does: the save, the command, then the note of when it ran."""
    await checkpoints.ensure(run_id, [folder], command=command)
    started = time.time()
    subprocess.run(["/bin/sh", "-c", command], cwd=folder, check=True)
    await checkpoints.note_command(run_id, folder, started, time.time(), command)


def _held(out: dict) -> list[str]:
    return [one["path"] for one in out["held"]]


async def test_an_edited_secret_then_deleted_is_not_copied(ws, tmp_path):  # noqa: F811
    top = ws.resolve()
    (top / "dist").mkdir()
    (top / "dist" / ".env").write_text(OLD)
    await _write(12, top / "dist" / ".env")
    await _run(12, top, "rm dist/.env && echo made > made.txt")
    await checkpoints.finish(12)
    [out] = (await checkpoints.restore_files(12))["runs"]
    assert _stored(12) == [] and not (top / "dist" / ".env").exists() and out["failed"] == []
    assert out["trashed"] == ["made.txt"]                       # what the turn made still goes


@pytest.mark.parametrize("source, command, target", [
    ("dist/.env", "mv dist/.env .env", ".env"),
    ("dist/.env", "mv dist/.env sub", "sub/.env"),                                   # into a folder that was there
    ("dist/.env", "mv dist/.e* sub/", "sub/.env"),
    ("dist/.env", "mv dist/.env one.tmp && mv one.tmp settings.txt", "settings.txt"),
    ("dist/.env", "mv dist/.env new.txt && sed 's/ / /' new.txt > tmp && mv tmp new.txt", "new.txt"),   # made anew
    ("dist/app.js", "mv dist/app.js app.js", "app.js"),                              # any file with no saved copy
    (".env", "mv .env .env.old", ".env.old"),
    (".env", "mv .env settings.txt", "settings.txt"),
    (".env", "mv .env settings.txt && echo MODE=third > .env", "settings.txt"),
])
@pytest.mark.parametrize("edited", [False, True], ids=["as it was", "edited first"])
async def test_a_moved_file_with_no_saved_copy_is_left_and_named(ws, tmp_path, source, command, target,  # noqa: F811
                                                                 edited):
    edited = edited and source != "dist/app.js"              # that one is copied before its edit: a later test
    top = ws.resolve()
    for folder in ("dist", "sub"):
        (top / folder).mkdir(exist_ok=True)
    (top / source).write_text(OLD)
    if edited:
        await _write(13, top / source)
    await _run(13, top, command)
    await checkpoints.finish(13)
    [out] = (await checkpoints.restore_files(13, every=True))["runs"]
    assert (top / target).read_text() == (NEW if edited else OLD)
    # `.env` was there before (the fixture's), so what is there now is a changed file that wasn't saved, not a new one.
    assert target in (out["not_saved"] if target == ".env" else _held(out))
    assert target not in out["trashed"] and _stored(13) == []


@pytest.mark.parametrize("why", ["skipped", "a glob"])
async def test_more_places_a_move_can_come_from(ws, monkeypatch, why):  # noqa: F811
    """A folder of the turn's that wasn't saved at all, and a glob with more than one match."""
    top = ws.resolve()
    away = top / "dist" if why == "a glob" else top.parent / "big"
    away.mkdir()
    for name in ("a.pdf", "b.pdf"):
        (away / name).write_text("the user's")
    if why == "skipped":
        real = checkpoints._count
        monkeypatch.setattr(checkpoints, "_count", lambda root, p: "too_large" if root == away else real(root, p))
        await checkpoints.ensure(27, [away])
    await _run(27, top, "mv dist/*.pdf ." if why == "a glob" else f"mv {away}/a.pdf {away}/b.pdf .")
    await checkpoints.finish(27)
    [out] = (await checkpoints.restore_files(27, every=True))["runs"][-1:]
    assert _held(out) == ["a.pdf", "b.pdf"] and out["trashed"] == []


async def test_a_moved_file_changed_afterwards_is_still_left(ws, tmp_path):  # noqa: F811
    top = ws.resolve()
    (top / ".env").write_text(OLD)
    await _run(14, top, "mv .env settings.txt")
    (top / "settings.txt").unlink()                            # replaced by a new file, as an editor's save does
    await _write(14, top / "settings.txt")
    await _run(14, top, "mv settings.txt final.txt")
    await checkpoints.finish(14)
    [out] = (await checkpoints.restore_files(14, every=True))["runs"]
    assert (top / "final.txt").read_text() == NEW and _trash(tmp_path) == [] and "final.txt" in _held(out)


async def test_a_moved_folder_with_no_saved_copy_is_left_but_not_what_the_turn_adds(ws, tmp_path):  # noqa: F811
    top = ws.resolve()
    (top / "dist" / "conf").mkdir(parents=True)
    (top / "dist" / "conf" / ".env").write_text(OLD)
    await _run(15, top, "mv dist/conf conf")
    await _write(15, top / "conf" / ".env")
    await _write(15, top / "conf" / "new.txt")
    await checkpoints.finish(15)
    [out] = (await checkpoints.restore_files(15, every=True))["runs"]
    assert (top / "conf" / ".env").read_text() == NEW and out["trashed"] == ["conf/new.txt"]


async def test_a_moved_file_with_a_saved_copy_or_made_by_the_turn_goes_as_before(ws, tmp_path):  # noqa: F811
    top = ws.resolve()
    (top / "dist").mkdir()
    (top / "dist" / "app.js").write_text("old app")
    (top / "draft.txt").write_text("the user's draft")
    await _write(16, top / "dist" / "app.js", "new app")        # copied on its own first
    await _write(16, top / "dist" / "made.txt", "made")         # a new one
    for command in ("mv dist/app.js app.js", "mv dist/made.txt made.txt", "mv draft.txt final.txt", "echo x > one.txt",
                    "mv one.txt two.txt"):
        await _run(16, top, command)
    await checkpoints.finish(16)
    [out] = (await checkpoints.restore_files(16))["runs"]
    assert out["trashed"] == ["app.js", "final.txt", "made.txt", "two.txt"] and out["not_saved"] == []
    assert (top / "dist" / "app.js").read_text() == "old app" and (top / "draft.txt").read_text() == "the user's draft"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="when a file was made is read on macOS only")
async def test_a_file_moved_in_from_another_folder(ws, tmp_path):  # noqa: F811
    """One that was there before the turn is left; one the turn made there (a download to a temp folder) is the turn's."""
    top, away = ws.resolve(), (tmp_path / "away").resolve()
    away.mkdir()
    (away / "old.pdf").write_text("the user's")
    time.sleep(0.02)
    for command in (f"echo made > {away}/new.pdf", f"mv {away}/old.pdf old.pdf", f"mv {away}/new.pdf new.pdf"):
        await _run(17, top, command)
    await checkpoints.finish(17)
    [out] = (await checkpoints.restore_files(17))["runs"]
    assert (top / "old.pdf").exists() and _held(out) == ["old.pdf"] and out["trashed"] == ["new.pdf"]
