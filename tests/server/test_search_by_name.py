"""search_files by name (docs/specs/2026-12-24-find-by-name-and-read-documents.md, PR A): `glob` alone looks at names in
every folder Arslan may read, opens no file, shows no more than list_dir does, and says in one line where it didn't look."""
import asyncio
import json
import os
import stat
import sys
import threading
import time
import unicodedata
from types import SimpleNamespace

import pytest

from server.orchestrator import tool_loop, turn_tools, untrusted
from server.registry import file_tools
from server.registry.tool_defs import SCHEMAS
from server.services import command_sandbox, run_process, workspace_paths
from tests.server.test_file_tools_tilde_search import env  # noqa: F401 (the scratch home: ws, Documents, Desktop)

ALWAYS = ("hidden, build and dependency folders, Library, private data, inside apps. "
          "Names that key files have (.key, .pem, id_rsa) may be left out.")


def _clock(monkeypatch, monotonic):
    """The tool's own clock; the event loop keeps the real one."""
    monkeypatch.setattr(file_tools, "time", SimpleNamespace(monotonic=monotonic, strftime=time.strftime,
                                                            localtime=time.localtime))


def _put(path, text="x", at=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if at is not None:
        os.utime(path, (at, at))
    return path


async def _find(glob, **args):
    return await file_tools.SearchFilesExecutor().execute({"glob": glob, **args})


def _paths(out):
    assert out["ok"] is True, out
    return [e["path"] for e in out["entries"]]


# ── the forms a name is typed in ─────────────────────────────────────────────

@pytest.mark.parametrize("stored, typed", [
    ("Q3 Zubrimo deck v2.pptx", "zubrimo"),
    ("Q3 Zubrimo deck v2.pptx", "ZUBRIMO DECK"),
    ("Q3 Zubrimo deck v2.pptx", "q3 zubrimo deck v2.pptx"),
    ("Q3 Zubrimo deck v2.pptx", "Q3 Zubrimo deck v2"),
    ("Q3 Zubrimo deck v2.pptx", "Q3 Zubrimo*.PPTX"),
    ("Q3 Zubrimo deck v2.pptx", "*zubrimo deck*"),
    ("Q3 Zubrimo deck v2.pptx", "*.pdf *.pptx"),
    ("Q3 Zubrimo deck v2.pptx", "*.{key,pptx}"),
    (unicodedata.normalize("NFD", "R\u00e9sum\u00e9 Zo\u00eb.pdf"), unicodedata.normalize("NFC", "r\u00e9sum\u00e9 zo\u00eb")),
    (unicodedata.normalize("NFC", "R\u00e9sum\u00e9 Zo\u00eb.pdf"), unicodedata.normalize("NFD", "R\u00c9SUM\u00c9")),
    (unicodedata.normalize("NFD", "R\u00e9sum\u00e9 Zo\u00eb.pdf"), unicodedata.normalize("NFC", "r\u00e9sum\u00e9*.pdf")),
    ("\uff31\uff13\u3000\uff24\uff45\uff43\uff4b.txt", "q3 deck"),              # stored full-width
    ("Q3 Deck.txt", "\uff31\uff13\u3000\uff24\uff45\uff43\uff4b"),              # typed full-width
    ("\u7b2c\u4e09\u5b63\u5ea6\u9884\u7b97\uff08\u7ec8\u7a3f\uff09.xlsx", "\u9884\u7b97(\u7ec8\u7a3f)"),
    ("\u7b2c\u4e09\u5b63\u5ea6\u9884\u7b97.xlsx", "\u5b63\u5ea6\u9884\u7b97"),
    ("Trip \u2764\ufe0f \U0001f3d6\ufe0f plan.md", "\u2764 \U0001f3d6 plan"),
    ("Anna\u2019s list.txt", "anna's list"),
    ("Screenshot 2026-12-24 at 3.05\u202fPM.png", "at 3.05 pm"),
    ("Invoice [2026] (1).pdf", "invoice [2026]"),
    ("what?.txt", "what?"),
    ("Q3:Q4 plan.txt", "q3/q4 plan"),                                            # the Finder shows this `:` as `/`
    ("Q3\uff0fQ4 plan.txt", "q3*plan.txt"),
    ("STRASSE.txt", "stra\u00dfe"),
])
async def test_a_name_is_found_however_it_is_typed(env, stored, typed):  # noqa: F811
    _put(env / "Documents/work" / stored)
    _put(env / "Documents/work/unrelated.bin")
    out = await _find(typed)
    assert [unicodedata.normalize("NFC", p) for p in _paths(out)] == [
        unicodedata.normalize("NFC", f"~/Documents/work/{stored}")], out


async def test_a_pattern_with_a_space_is_one_name(env):  # noqa: F811
    _put(env / "ws/Q3 Zubrimo deck.pptx")
    _put(env / "ws/Zubrimo budget.xlsx")
    assert _paths(await _find("Q3 Zubrimo*")) == ["~/ws/Q3 Zubrimo deck.pptx"]


async def test_words_with_a_slash_are_a_part_of_the_path(env):  # noqa: F811
    _put(env / "Documents/Clients/Acme/Q3 deck.pptx")
    _put(env / "Documents/Other/Q3 deck.pptx")
    assert _paths(await _find("acme/q3")) == ["~/Documents/Clients/Acme/Q3 deck.pptx"]
    assert _paths(await _find("Clients/**/*.pptx", path="~/Documents")) == ["~/Documents/Clients/Acme/Q3 deck.pptx"]
    # the readable folder's own name may be a part of it
    assert _paths(await _find("Documents/Clients/Acme")) == ["~/Documents/Clients/Acme"]
    assert _paths(await _find("Documents/*/Acme/*.pptx")) == ["~/Documents/Clients/Acme/Q3 deck.pptx"]
    for whole in ("~/Documents/Clients/*.pptx", "/Users/me/Documents/deck"):
        refused = await _find(whole)
        assert refused["ok"] is False and "pass the folder as path" in refused["error"]
    assert _paths(await _find("deck")) and not _paths(await _find("other q3"))


async def test_a_part_of_the_name_filters_a_text_search_too(env, monkeypatch, tmp_path):  # noqa: F811
    _put(env / "ws/Report-July.md", "needle")
    _put(env / "ws/other.md", "needle")
    out = await file_tools.SearchFilesExecutor().execute({"query": "needle", "glob": "report"})
    assert [m["path"] for m in out["matches"]] == ["~/ws/Report-July.md"], out
    # ripgrep knows no such filter: it isn't given one, and its list is filtered here
    from tests.server.test_file_tools_tilde_search import _fake_rg
    rg = _fake_rg(tmp_path, ["./Report-July.md", "./other.md"])
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: rg)
    again = await file_tools.SearchFilesExecutor().execute({"query": "needle", "glob": "report"})
    assert [m["path"] for m in again["matches"]] == ["~/ws/Report-July.md"], again
    assert "--glob=report" not in (tmp_path / "rg-args").read_text().splitlines()


# ── what comes back ──────────────────────────────────────────────────────────

async def test_files_and_folders_the_newest_first_with_kind_size_and_time(env):  # noqa: F811
    _put(env / "Documents/plan old.md", "12345", at=1_700_000_000)
    _put(env / "Desktop/plan new.md", "1", at=1_790_000_000)
    (env / "Documents/plans").mkdir()
    os.utime(env / "Documents/plans", (1_750_000_000, 1_750_000_000))
    out = await _find("plan")
    assert _paths(out) == ["~/Desktop/plan new.md", "~/Documents/plans", "~/Documents/plan old.md"]
    assert [(e["type"], e["size"]) for e in out["entries"]] == [("file", 1), ("dir", None), ("file", 5)]
    assert out["entries"][2]["modified"] == time.strftime("%Y-%m-%d %H:%M", time.localtime(1_700_000_000))
    assert out["complete"] is True and out["truncated"] is False
    assert out["note"] == f"Not looked in: {ALWAYS}"
    assert "query" not in out and "matches" not in out


async def test_a_time_no_calendar_holds_does_not_break_the_list(env, monkeypatch):  # noqa: F811
    _put(env / "ws/odd.txt")

    def no_time(*_):
        raise OverflowError("timestamp out of range")
    monkeypatch.setattr(file_tools.time, "localtime", no_time)
    out = await _find("odd")
    assert _paths(out) == ["~/ws/odd.txt"] and out["entries"][0]["modified"] is None


async def test_at_most_a_hundred_and_the_note_says_how_many_there_are(env, monkeypatch):  # noqa: F811
    from server.orchestrator import context_window
    for i in range(130):
        _put(env / f"ws/item{i:03}.txt", at=1_700_000_000 + i)
    monkeypatch.setattr(context_window, "current", lambda: context_window.Limits(result_chars=100_000))
    out = await _find("item")
    assert len(out["entries"]) == 100 and _paths(out)[0] == "~/ws/item129.txt"
    assert out["truncated"] is True and out["complete"] is True
    assert out["note"].startswith("The 100 newest of 130: a longer part of the name, or path, narrows it. "), out["note"]


async def test_the_list_fits_what_this_turns_model_is_shown(env):  # noqa: F811
    from server.orchestrator import context_window
    for i in range(100):
        _put(env / f"ws/{'long name ' * 12}{i:03}.txt", at=1_700_000_000 + i)
    out = await _find("long name")
    assert len(json.dumps(out, ensure_ascii=False)) <= context_window.current().result_chars
    shown = len(out["entries"])
    assert 10 < shown < 100 and out["truncated"] is True
    assert out["note"].startswith(f"The {shown} newest of 100: ")


async def test_an_app_or_a_photo_library_is_one_entry_and_not_walked(env, monkeypatch):  # noqa: F811
    _put(env / "Documents/Acme.app/Contents/acme-inside.txt")
    _put(env / "Desktop/Acme Trip.photoslibrary/originals/acme-inside.jpg")
    _put(env / "Desktop/Acme.v2/acme-notes.txt")                                  # a dot in a folder's name is no package
    opened = _watch_scandir(monkeypatch)
    out = await _find("acme")
    assert {(e["path"], e["type"]) for e in out["entries"]} == {
        ("~/Documents/Acme.app", "package"), ("~/Desktop/Acme Trip.photoslibrary", "package"),
        ("~/Desktop/Acme.v2", "dir"), ("~/Desktop/Acme.v2/acme-notes.txt", "file")}, out
    assert not [p for p in opened if ".app" in p or ".photoslibrary" in p], opened
    inside = await _find("acme", path="~/Documents/Acme.app")                     # asked for by path: looked into
    assert _paths(inside) == ["~/Documents/Acme.app/Contents/acme-inside.txt"]


def _watch_scandir(monkeypatch, before=None):
    """The folders whose names were read, as their descriptors name them."""
    opened, real = [], os.scandir

    def scandir(target="."):
        if isinstance(target, int):                        # by path: the read rules' own look at a parent or a credential
            opened.append(str(workspace_paths.fd_path(target)))
            if before:
                before()
        return real(target)
    monkeypatch.setattr(file_tools.os, "scandir", scandir)
    return opened


# ── where it looks ───────────────────────────────────────────────────────────

async def test_without_a_path_the_working_folder_first_then_every_readable_folder_once(env):  # noqa: F811
    for place in ("ws", "Documents", "Desktop"):
        _put(env / place / "find me.txt")
    _put(env / "find me.txt")                                                     # the home folder is no readable folder
    out = await _find("find me")
    assert out["searched"][0] == "~/ws" and sorted(out["searched"]) == ["~/Desktop", "~/Documents", "~/ws"], out
    assert sorted(_paths(out)) == ["~/Desktop/find me.txt", "~/Documents/find me.txt", "~/ws/find me.txt"]
    one = await _find("find me", path="~/Desktop")
    assert one["searched"] == ["~/Desktop"] and _paths(one) == ["~/Desktop/find me.txt"]


async def _working_folder(monkeypatch, folder):
    from server.services import settings_service

    async def answer(db):
        return folder
    monkeypatch.setattr(settings_service, "workspace_dir", answer)
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", answer)


@pytest.mark.parametrize("ws, searched", [("Documents/proj", ["~/Documents/proj", "~/Desktop", "~/Documents"]),
                                          (".", ["~"])])
async def test_a_folder_inside_another_is_looked_through_once(env, monkeypatch, ws, searched):  # noqa: F811
    _put(env / "Documents/proj/a deck.txt")
    _put(env / "Desktop/b deck.txt")
    await _working_folder(monkeypatch, (env / ws).resolve())
    opened = _watch_scandir(monkeypatch)
    out = await _find("deck")
    assert out["searched"] == searched, out
    assert sorted(_paths(out)) == ["~/Desktop/b deck.txt", "~/Documents/proj/a deck.txt"]
    assert len(opened) == len(set(opened)), opened


async def test_outside_the_readable_folders_nothing_is_looked_in(env, tmp_path, monkeypatch):  # noqa: F811
    _put(tmp_path / "elsewhere/secret plan.txt")
    opened = _watch_scandir(monkeypatch)
    out = await _find("plan", path=str(tmp_path / "elsewhere"))
    assert out["ok"] is False and "outside the readable folders" in out["error"] and not opened, out
    gone = await _find("plan", path="~/Documents/nope")
    assert gone["ok"] is False and "not found" in gone["error"]
    _put(env / "ws/one.txt")
    file = await _find("one", path="~/ws/one.txt")
    assert file["ok"] is False and "is a file" in file["error"], file


async def test_with_default_read_off_only_the_working_folder(env, monkeypatch):  # noqa: F811
    from server.services import settings_service

    async def off(db):
        return False
    monkeypatch.setattr(settings_service, "default_read_enabled", off)
    _put(env / "Documents/a deck.txt")
    _put(env / "ws/b deck.txt")
    out = await _find("deck")
    assert out["searched"] == ["~/ws"] and _paths(out) == ["~/ws/b deck.txt"]
    await _working_folder(monkeypatch, None)
    none = await _find("deck")
    assert none["ok"] is False and "nothing is readable" in none["error"]


# ── what is closed ───────────────────────────────────────────────────────────

async def test_closed_and_masked_places_are_not_named_and_not_opened(env, monkeypatch):  # noqa: F811
    await _working_folder(monkeypatch, env)                                       # the widest it can be: the home folder
    _put(env / "Documents/ChatApp/marker chat.txt")
    _put(env / "Documents/ArslanData/marker own.txt")
    _put(env / "Documents/creds/marker token.txt")
    _put(env / "marker-credentials")
    _put(env / ".ssh/marker_key")
    _put(env / ".marker-hidden/x.txt")
    _put(env / "Library/marker lib.txt")
    _put(env / "ws/node_modules/marker dep.js")
    _put(env / "ws/marker.pem")
    _put(env / "ws/marker visible.txt")
    # the names themselves match too
    for name in ("ChatApp", "ArslanData", "creds"):
        (env / "Documents" / name).rename(env / "Documents" / f"marker {name}")
    monkeypatch.setattr(command_sandbox, "app_data_folders", lambda: [("Chat", env / "Documents/marker ChatApp")])
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [env / "Documents/marker ArslanData"])
    monkeypatch.setattr(command_sandbox, "user_secrets",
                        lambda: [env / ".ssh", env / "Documents/marker creds", env / "marker-credentials"])
    opened = _watch_scandir(monkeypatch)
    out = await _find("marker")
    assert _paths(out) == ["~/ws/marker visible.txt"], out
    assert out["note"] == f"Not looked in: {ALWAYS}"                              # the same words whatever is there
    said = json.dumps({**out, "note": ""})
    for word in ("ChatApp", "ArslanData", "creds", "credentials", "ssh", "pem"):
        assert word not in said, (word, said)
    assert out["complete"] is True                                                # nothing hints that they are there
    mine = [p for p in opened if p.startswith(str(env))]
    for word in ("ChatApp", "ArslanData", "marker creds", ".marker-hidden", "Library", "node_modules"):
        assert not [p for p in mine if word in p], (word, mine)
    for place in ("marker ChatApp", "marker ArslanData"):
        refused = await _find("marker", path=f"~/Documents/{place}")
        assert refused["ok"] is False and "entries" not in refused, refused


async def test_of_names_that_mark_a_credential_it_shows_what_list_dir_shows(env):  # noqa: F811
    for name in (".env", ".env.local", "server.key", "id_rsa", "id_ed25519", "cert.p12", "plain.txt", ".gitignore"):
        _put(env / "ws" / name)
    listed = await file_tools.ListDirExecutor().execute({"path": "~/ws"})
    out = await _find("*", path="~/ws")
    assert sorted(_paths(out)) == sorted(f"~/ws/{e['name']}" for e in listed["entries"])
    assert "~/ws/.env" in _paths(out) and "~/ws/id_rsa" not in _paths(out)


async def test_a_folder_whose_name_isnt_shown_isnt_looked_in(env):  # noqa: F811
    """The paths of what lies in it would give its name."""
    for name in ("certs.pem", "id_rsa_backup", "old.p12", "id_rsa_deck.key"):
        _put(env / "ws" / name / "acme notes.txt")
    _put(env / "ws/certs/acme.txt")
    os.chmod(env / "ws/certs.pem", 0)
    try:
        out = await _find("acme")
        assert _paths(out) == ["~/ws/certs/acme.txt"] and out["note"] == f"Not looked in: {ALWAYS}", out
        assert out["complete"] is True
    finally:
        os.chmod(env / "ws/certs.pem", 0o755)


async def test_a_second_name_of_a_listed_secret_isnt_named(env, monkeypatch):  # noqa: F811
    token = _put(env / "creds/token")
    os.link(token, env / "ws/deck twin")
    _put(env / "ws/deck.txt")
    monkeypatch.setattr(command_sandbox, "user_secrets", lambda: [env / "creds"])
    assert _paths(await _find("deck")) == ["~/ws/deck.txt"]


# ── a Keynote file and a private key share an ending (rule 8) ─────────────────

BIG = 256 * 1024


def _decks(folder):
    """Every kind of `*.key`: what a listing shows, and what it doesn't."""
    _put(folder / "Pitch deck.key/Index.zip")
    for name, size in (("Large deck.KEY", BIG), ("Small deck.key", BIG - 1), ("id_rsa_deck.key", 4 * BIG),
                       ("deck.pem", 4 * BIG), ("id_rsa deck.pages", 4 * BIG)):
        with open(folder / name, "wb") as f:
            f.truncate(size)
    (folder / "id_ed25519_deck.key").mkdir()
    (folder / "Link deck.key").symlink_to("Large deck.KEY")
    return {"Pitch deck.key": "package", "Large deck.KEY": "file"}


async def test_a_keynote_file_is_listed_by_both_tools_as_the_same_kind(env, monkeypatch):  # noqa: F811
    shown = _decks(env / "ws")
    opened, real = [], os.open
    monkeypatch.setattr(file_tools.os, "open", lambda path, *a, **k: opened.append(str(path)) or real(path, *a, **k))
    listed = (await file_tools.ListDirExecutor().execute({"path": "~/ws"}))["entries"]
    found = (await _find("deck", path="~/ws"))["entries"]
    assert {e["name"]: e["type"] for e in listed if "deck" in e["name"].lower()} == shown
    assert {e["path"].removeprefix("~/ws/"): e["type"] for e in found} == shown
    assert not [p for p in opened if "deck" in p.lower()]                                   # told by the folder alone
    assert _paths(await _find("index.zip")) == []                                           # nor looked in


async def test_every_package_is_the_same_kind_in_both_tools(env):  # noqa: F811
    for name in ("My.app", "Notes.pages", "plain", "Photos.photoslibrary"):
        (env / "ws" / name).mkdir()
    _put(env / "ws/File.pages")
    listed = (await file_tools.ListDirExecutor().execute({"path": "~/ws"}))["entries"]
    kinds = {e["name"]: e["type"] for e in listed}
    assert kinds == {"My.app": "package", "Notes.pages": "package", "plain": "dir", "Photos.photoslibrary": "package",
                     "File.pages": "file", "notes.md": "file"}
    assert {e["path"].removeprefix("~/ws/"): e["type"] for e in (await _find("*", path="~/ws"))["entries"]} == kinds


KEYNOTE = "Arslan can't read a Keynote file"


async def test_every_key_file_stays_closed_and_only_a_listed_deck_is_called_one(env, monkeypatch, tmp_path):  # noqa: F811
    shown = _decks(env / "ws")
    reads = file_tools.ReadFileExecutor().execute
    for name in [p.name for p in (env / "ws").iterdir() if "deck" in p.name.lower()] + ["No such deck.key"]:
        for refused in (await reads({"path": f"~/ws/{name}"}), await file_tools.ListDirExecutor().execute(
                {"path": f"~/ws/{name}"}), await _find("x", path=f"~/ws/{name}")):
            assert refused["ok"] is False and (KEYNOTE in refused["error"]) is (name in shown), (name, refused)
        wrote = await file_tools.WriteFileExecutor().execute({"path": name, "content": "x"})
        assert wrote["ok"] is False and KEYNOTE not in wrote["error"]
    # in a closed place it is the refusal of any key's name, there or not
    for place in ("own", "chat", "creds"):
        _decks(env / "Documents" / place)
    _decks(tmp_path / "outside")
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [env / "Documents/own"])
    monkeypatch.setattr(command_sandbox, "app_data_folders", lambda: [("Chat", env / "Documents/chat")])
    monkeypatch.setattr(command_sandbox, "user_secrets", lambda: [env / "Documents/creds"])
    for place in ("own", "chat", "creds"):
        there, not_there = [(await reads({"path": f"~/Documents/{place}/{name}"}))["error"].replace(name, "NAME")
                            for name in ("Large deck.KEY", "No such deck.key")]
        assert there == not_there and KEYNOTE not in there, place
    outside = await reads({"path": str(tmp_path / "outside/Large deck.KEY")})
    assert outside["ok"] is False and KEYNOTE not in outside["error"]


async def test_a_working_folder_inside_arslans_own_data_is_not_looked_in(env, monkeypatch):  # noqa: F811
    _put(env / "own/inner/deck.txt")
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [env / "own"])
    await _working_folder(monkeypatch, env / "own/inner")
    out = await _find("deck")
    assert _paths(out) == [] and out["searched"] == ["~/Desktop", "~/Documents"], out
    assert out["note"] == f"Not looked in: {ALWAYS}"


async def test_a_build_folder_is_named_and_not_walked(env):  # noqa: F811
    _put(env / "ws/app/dist/dist-notes.txt")
    assert _paths(await _find("dist")) == ["~/ws/app/dist"]


async def test_a_link_is_named_and_not_followed(env, tmp_path, monkeypatch):  # noqa: F811
    _put(tmp_path / "outside/link target.txt", "12345678")
    _put(env / "Documents/inner/deep.txt")
    _put(env / "own/own.txt")
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [env / "own"])
    (env / "ws/link out").symlink_to(tmp_path / "outside")
    (env / "ws/link file").symlink_to(tmp_path / "outside/link target.txt")
    (env / "ws/link in").symlink_to(env / "Documents/inner")
    (env / "ws/link near").symlink_to(env / "Documents/inner/deep.txt")
    (env / "ws/link loop").symlink_to(env / "ws")
    (env / "ws/link own").symlink_to(env / "own")
    (env / "ws/link gone").symlink_to(env / "nothing here")
    out = await _find("*", path="~/ws")
    links = {e["path"]: (e["type"], e["size"]) for e in out["entries"] if "link" in e["path"]}
    assert links == {f"~/ws/link {n}": ("link", None) for n in ("out", "file", "in", "near", "loop", "gone")}, out
    assert "outside" not in json.dumps(out) and "deep.txt" not in json.dumps(out)
    everywhere = await _find("target")
    assert _paths(everywhere) == []


async def test_a_folder_swapped_for_a_link_on_the_way_is_not_followed(env, tmp_path, monkeypatch):  # noqa: F811
    _put(tmp_path / "outside/marker stolen.txt")
    _put(env / "ws/sub/marker mine.txt")
    real, done = os.open, []

    def swap(path, *a, **k):
        if str(path).endswith("/ws/sub") and not done:
            done.append(1)
            (env / "ws/sub").rename(env / "ws/moved")
            (env / "ws/sub").symlink_to(tmp_path / "outside")
        return real(path, *a, **k)
    monkeypatch.setattr(file_tools.os, "open", swap)
    out = await _find("marker", path="~/ws")
    assert done and "stolen" not in json.dumps(out), out


async def test_a_folder_moved_out_and_linked_to_is_not_followed(env, tmp_path, monkeypatch):  # noqa: F811
    """The same folder by its identity, but reached through a link and no longer in a readable folder."""
    _put(env / "ws/sub/marker.txt")
    real, done = os.open, []

    def swap(path, *a, **k):
        if str(path).endswith("/ws/sub") and not done:
            done.append(1)
            (env / "ws/sub").rename(tmp_path / "moved out")
            (env / "ws/sub").symlink_to(tmp_path / "moved out")
        return real(path, *a, **k)
    monkeypatch.setattr(file_tools.os, "open", swap)
    out = await _find("marker", path="~/ws")
    assert done and _paths(out) == [], out


async def test_a_folder_swapped_for_another_folder_is_not_read(env, monkeypatch):  # noqa: F811
    _put(env / "own/marker own.txt")
    monkeypatch.setattr(command_sandbox, "arslan_protected", lambda: [env / "own"])
    (env / "ws/sub").mkdir()
    real, done = os.open, []

    def swap(path, *a, **k):
        if str(path).endswith("/ws/sub") and not done:
            done.append(1)
            (env / "ws/sub").rmdir()
            (env / "own").rename(env / "ws/sub")
        return real(path, *a, **k)
    monkeypatch.setattr(file_tools.os, "open", swap)
    out = await _find("marker", path="~/ws")
    assert done and _paths(out) == [], out


# ── what it couldn't reach, said truly ───────────────────────────────────────

@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every folder")
async def test_a_folder_that_cant_be_opened_is_said(env):  # noqa: F811
    _put(env / "Documents/shut/a deck.txt")
    _put(env / "Desktop/b deck.txt")
    os.chmod(env / "Documents/shut", 0)
    try:
        out = await _find("deck")
        assert _paths(out) == ["~/Desktop/b deck.txt"] and out["complete"] is False
        assert out["note"] == f"Not looked in: 1 folder that couldn't be opened; {ALWAYS}"
        os.chmod(env / "Documents", 0)
        whole = await _find("deck")
        assert whole["complete"] is False and "~/Documents" not in whole["searched"]
        assert whole["note"] == f"Not looked in: ~/Documents (couldn't be opened); {ALWAYS}"
    finally:
        os.chmod(env / "Documents", 0o755)
        os.chmod(env / "Documents/shut", 0o755)


@pytest.mark.skipif(sys.platform != "darwin", reason="a macOS file flag")
@pytest.mark.macos
async def test_a_folder_kept_only_in_the_cloud_is_named_and_not_opened(env, monkeypatch):  # noqa: F811
    """macOS fills in a cloud folder when it is opened. The system's own flag can't be set by a program, so a flag that
    can stands in for it."""
    _put(env / "Documents/Cloud deck/inside deck.txt")
    monkeypatch.setattr(file_tools, "_ONLY_IN_CLOUD", stat.UF_NODUMP)
    os.chflags(env / "Documents/Cloud deck", stat.UF_NODUMP)
    opened, real = [], os.open
    monkeypatch.setattr(file_tools.os, "open", lambda path, *a, **k: opened.append(str(path)) or real(path, *a, **k))
    out = await _find("deck")
    assert _paths(out) == ["~/Documents/Cloud deck"] and out["complete"] is False
    assert out["note"] == f"Not looked in: 1 folder kept only in the cloud; {ALWAYS}"
    assert not [p for p in opened if "Cloud deck" in p]
    os.chflags(env / "Documents", stat.UF_NODUMP)                                 # a readable folder itself
    assert _paths(await _find("deck")) == []


def test_the_cloud_flag_is_the_systems():
    assert file_tools._ONLY_IN_CLOUD == 0x40000000                                # <sys/stat.h> SF_DATALESS


async def test_out_of_time_it_names_what_it_did_not_reach(env, monkeypatch):  # noqa: F811
    _put(env / "ws/a deck.txt")
    _put(env / "ws/deep/b deck.txt")
    clock = [1000.0]
    _clock(monkeypatch, lambda: clock[0])

    def tick():
        clock[0] += file_tools.SEARCH_SECONDS * 0.6
    _watch_scandir(monkeypatch, before=tick)
    out = await _find("deck")
    assert out["searched"] == ["~/ws"] and out["complete"] is False, out
    assert "~/ws/a deck.txt" in _paths(out)                                       # the nearest folders first
    assert out["note"].startswith("Not looked in: part of ~/ws, ~/Desktop, ~/Documents (out of time: pass path "
                                  "to look there); hidden"), out["note"]


async def test_the_nearest_folders_are_looked_in_first(env, monkeypatch):  # noqa: F811
    for near in ("a", "b", "c"):
        (env / "ws" / near / "deep/deeper").mkdir(parents=True)
    opened = _watch_scandir(monkeypatch)
    await _find("x", path="~/ws")
    depths = [p.count("/") for p in opened]
    assert len(depths) == 10 and depths == sorted(depths), opened


async def test_a_folder_already_looked_through_is_not_called_unreached(env, monkeypatch):  # noqa: F811
    await _working_folder(monkeypatch, env)
    _put(env / "Documents/a.txt")
    clock, count = [1000.0], []
    _clock(monkeypatch, lambda: clock[0])
    folders = len([p for p in env.rglob("*") if p.is_dir()]) + 1

    def tick():
        count.append(1)
        if len(count) == folders:
            clock[0] += file_tools.SEARCH_SECONDS + 1
    _watch_scandir(monkeypatch, before=tick)
    out = await _find("nothing-has-this")
    assert "Documents" not in out["note"] and "Desktop" not in out["note"], out


async def test_no_file_is_opened(env, monkeypatch):  # noqa: F811
    shut = _put(env / "ws/shut deck.txt", "secret")
    os.chmod(shut, 0)
    os.mkfifo(env / "ws/pipe deck")
    opened, real = [], os.open

    def watch(path, flags, *a, **k):
        opened.append((str(path), flags))
        return real(path, flags, *a, **k)
    monkeypatch.setattr(file_tools.os, "open", watch)
    monkeypatch.setattr(workspace_paths, "open_checked", lambda *a, **k: pytest.fail("a file was opened"))
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: pytest.fail("ripgrep was started"))
    out = await _find("deck")
    assert sorted(_paths(out)) == ["~/ws/pipe deck", "~/ws/shut deck.txt"], out
    assert all(flags & os.O_DIRECTORY for path, flags in opened if str(env) in path), opened


# ── stopping, and the event loop ─────────────────────────────────────────────

async def test_a_stopped_call_ends_its_walk_and_the_loop_stays_free(env, monkeypatch):  # noqa: F811
    for i in range(200):
        (env / f"ws/d{i:03}").mkdir()
    ticks = threading.Event()

    def slow():
        ticks.set()
        time.sleep(0.02)
    opened = _watch_scandir(monkeypatch, before=slow)
    call = asyncio.create_task(_find("x"))
    beats = 0
    while not (ticks.is_set() and len(opened) >= 5):
        await asyncio.sleep(0.005)
        beats += 1
    assert beats >= 5                                                             # the loop ran while names were read
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    at = len(opened)
    await asyncio.sleep(0.2)
    assert len(opened) <= at + 1 < 200, (at, len(opened))


@pytest.mark.parametrize("slow, note", [
    ("Documents/slow", "Not looked in: part of ~/Documents (out of time: pass path to look there); ~/Documents/slow "
                       "(didn't answer); "),
    ("Desktop", "Not looked in: ~/Documents (out of time: pass path to look there); ~/Desktop (didn't answer); ")])
async def test_a_folder_that_doesnt_answer_is_named_and_what_was_found_is_given(env, monkeypatch, slow, note):  # noqa: F811
    """A network disk that is gone holds the open for as long as macOS likes."""
    _put(env / "ws/a deck.txt")
    _put(env / "Documents/b deck.txt")
    (env / "Documents/slow").mkdir()
    real, gate, over = os.open, threading.Event(), threading.Event()

    def hangs(path, *a, **k):
        if str(path) == str(env / slow):
            gate.wait(30)
            over.set()
        return real(path, *a, **k)
    monkeypatch.setattr(file_tools.os, "open", hangs)
    monkeypatch.setattr(file_tools, "SEARCH_SECONDS", 2.0)         # a busy machine finds the first in that time
    monkeypatch.setattr(file_tools, "ANSWER_SECONDS", 0.2)
    try:
        begun = time.perf_counter()
        out = await _find("deck")
        assert time.perf_counter() - begun < 8               # the shipped SEARCH_SECONDS: 10 s
        assert "~/ws/a deck.txt" in _paths(out) and out["complete"] is False
        assert out["note"] == note + ALWAYS and (slow != "Desktop" or out["searched"] == ["~/ws"]), out
    finally:
        gate.set()
    assert over.wait(30)


async def test_searches_still_at_work_dont_keep_another_from_beginning(env, monkeypatch):  # noqa: F811
    _put(env / "ws/a deck.txt")
    real, gate, begun = os.open, threading.Event(), []

    def slow(path, *a, **k):
        if str(path) == str(env / "Documents"):
            begun.append(1)
            gate.wait(60)
        return real(path, *a, **k)
    monkeypatch.setattr(file_tools.os, "open", slow)
    three = [asyncio.ensure_future(_find("deck", path="~/Documents")) for _ in range(3)]
    try:
        while len(begun) < 3:
            await asyncio.sleep(0.01)
        assert _paths(await _find("deck", path="~/ws")) == ["~/ws/a deck.txt"]
    finally:
        gate.set()
    assert all(out["complete"] for out in await asyncio.gather(*three))


def test_the_search_ends_before_the_calls_own_limit():
    assert file_tools.SEARCH_SECONDS + file_tools.ANSWER_SECONDS < file_tools.SearchFilesExecutor.timeout_s


async def test_a_slow_path_doesnt_hold_the_loop(env, monkeypatch):  # noqa: F811
    from pathlib import Path
    held, real, main = [], Path.exists, threading.get_ident()

    def exists(self, **k):
        if self.name == "Documents":
            held.append(threading.get_ident() == main)
        return real(self, **k)
    monkeypatch.setattr(Path, "exists", exists)
    for args in ({"glob": "x"}, {"query": "x"}):
        await file_tools.SearchFilesExecutor().execute({**args, "path": "~/Documents"})
    assert held and not any(held)


async def test_an_error_inside_the_search_is_never_a_complete_answer(env, monkeypatch):  # noqa: F811
    """Raised in the search's own thread, after a name was found."""
    _put(env / "ws/a deck.txt")
    threads = []

    def breaks(*args):
        threads.append(threading.current_thread().name)
        raise ZeroDivisionError
    monkeypatch.setattr(file_tools, "_walked", breaks)
    (env / "ws/z").mkdir()
    with pytest.raises(ZeroDivisionError):
        await _find("deck")
    assert threads == ["search-names"] and file_tools._searching == []


async def test_no_new_search_while_three_wait_for_a_folder_that_doesnt_answer(env, monkeypatch):  # noqa: F811
    _put(env / "ws/a deck.txt")
    real, gate, begun = os.open, threading.Event(), []

    def hangs(path, *a, **k):
        if str(path) == str(env / "Documents"):
            begun.append(1)
            gate.wait(30)
        return real(path, *a, **k)
    monkeypatch.setattr(file_tools.os, "open", hangs)
    monkeypatch.setattr(file_tools, "SEARCH_SECONDS", 0.2)
    monkeypatch.setattr(file_tools, "ANSWER_SECONDS", 0.1)
    try:
        for _ in range(3):
            assert "~/ws/a deck.txt" in _paths(await _find("deck"))               # each still gives what it found
        refused = await _find("deck")
        assert refused["ok"] is False and "entries" not in refused and len(begun) == 3, refused
        assert "3 earlier searches still wait for ~/Documents, which doesn't answer" in refused["error"]
    finally:
        gate.set()
    for _ in range(100):
        if not file_tools._searching:
            break
        time.sleep(0.05)
    assert (await _find("deck"))["complete"] is True                              # it answers again


async def test_one_huge_folder_is_held_to_the_time_too(env, monkeypatch):  # noqa: F811
    for i in range(300):
        _put(env / f"ws/f{i}.txt")
    clock = [1000.0]

    def later():
        clock[0] += file_tools.SEARCH_SECONDS / 100
        return clock[0]
    _clock(monkeypatch, later)
    out = await _find("f", path="~/ws")
    assert 0 < len(out["entries"]) < 150 and out["complete"] is False
    assert "part of ~/ws (out of time" in out["note"]


# ── name or text, never mixed up ─────────────────────────────────────────────

async def test_a_call_needs_a_name_or_a_text(env):  # noqa: F811
    for args in ({}, {"query": "  "}, {"query": "", "glob": " "}, {"path": "~/ws"}, {"glob": "/"}, {"glob": "\ufe0f"}):
        out = await file_tools.SearchFilesExecutor().execute(args)
        assert out["ok"] is False and "entries" not in out, (args, out)
    missing = await file_tools.SearchFilesExecutor().execute({"path": "~/ws"})
    assert missing["error"] == "give glob (a part of a file's name) or query (a text inside files)"
    assert tool_loop._schema_problem({"glob": "x"}, SCHEMAS["search_files"]) is None
    for query in (["x"], {"a": 1}, 7):
        assert await file_tools.SearchFilesExecutor().execute({"query": query, "glob": "notes"}) == {
            "ok": False, "error": "query must be a string (a text inside files)"}
    empty = await file_tools.SearchFilesExecutor().execute({"query": "", "glob": "notes"})
    assert _paths(empty) == ["~/ws/notes.md"]


async def test_a_text_that_is_nowhere_but_is_in_names_says_how_to_ask_for_them(env, monkeypatch):  # noqa: F811
    _put(env / "ws/Q3 Zubrimo deck.pptx", "zip")
    _put(env / "ws/sub/zubrimo.txt", "zip")
    _put(env / "ws/zubrimo.pem", "zip")
    _put(env / "ws/creds/zubrimo token", "zip")
    monkeypatch.setattr(command_sandbox, "user_secrets", lambda: [env / "ws/creds"])
    (env / "ws/zubrimo link").symlink_to(env / "nowhere")
    search = file_tools.SearchFilesExecutor().execute
    out = await search({"query": "Zubrimo"})
    assert out["matches"] == [] and out["complete"] is True
    assert out["note"] == ("searched only ~/ws; pass path to search elsewhere. 2 file names there hold it: to see them, "
                           "pass it as glob without query."), out["note"]
    assert "file name" not in (await search({"query": "nowhere at all"}))["note"]
    assert "file name" not in (await search({"query": "zubrimo", "glob": "*.pptx"}))["note"]
    monkeypatch.setattr(file_tools, "MAX_SEARCH_BYTES", 1)
    assert "hold it" not in (await search({"query": "Zubrimo"}))["note"]          # it stopped early
    monkeypatch.undo()


async def test_the_names_it_tells_of_are_those_the_search_by_name_shows(env):  # noqa: F811
    for hidden in ("Foo.app/Contents/zubrimo.txt", "certs.pem/zubrimo.txt", "zubrimo.key", "id_rsa zubrimo"):
        _put(env / "ws" / hidden, "zip")
    search = file_tools.SearchFilesExecutor().execute
    assert "hold" not in (await search({"query": "zubrimo"}))["note"]
    _put(env / "ws/a/zubrimo.txt", "zip")
    assert "1 file name there holds it" in (await search({"query": "zubrimo"}))["note"]
    assert _paths(await _find("zubrimo", path="~/ws")) == ["~/ws/a/zubrimo.txt"]


async def test_ripgreps_list_makes_no_second_walk_for_names(env, tmp_path, monkeypatch):  # noqa: F811
    from tests.server.test_file_tools_tilde_search import _fake_rg
    _put(env / "ws/zubrimo.txt", "zip")
    rg = _fake_rg(tmp_path, ["./zubrimo.txt"])              # listed, and changed before it is read here
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: rg)
    out = await file_tools.SearchFilesExecutor().execute({"query": "zubrimo"})
    assert out["matches"] == [] and out["note"] == (
        "searched only ~/ws; pass path to search elsewhere. It looked at texts, not at names: to find a file by its name, "
        "pass it as glob without query.")                   # the same words whatever is there
    with_glob = await file_tools.SearchFilesExecutor().execute({"query": "zubrimo", "glob": "*.txt"})
    assert with_glob["note"] == "searched only ~/ws; pass path to search elsewhere."


# ── the record of what was read (rule 6) ─────────────────────────────────────

async def test_by_name_counts_as_list_dir_does_and_by_text_as_it_did(env):  # noqa: F811
    _put(env / "ws/a deck.txt", "deck")
    names = {"glob": "deck"}, await _find("deck")
    listed = {"path": "~/ws"}, await file_tools.ListDirExecutor().execute({"path": "~/ws"})
    text = {"query": "deck", "glob": "deck"}
    text = text, await file_tools.SearchFilesExecutor().execute(text)

    def marks(tool, call):
        args, result = call
        line = turn_tools.block([{"tool": tool, "args": args, "result": result}])
        return (untrusted.counts_as_external(tool, args, result), untrusted.from_the_web(tool, args, result),
                untrusted.known_local_call(tool, result), "external content" in line, "a deck.txt" in line)
    assert marks("search_files", names) == marks("list_dir", listed)
    assert marks("search_files", names)[0] is False
    assert marks("search_files", text)[0] is True and marks("search_files", text)[3] is True
    assert untrusted.counts_as_external("search_files", {"query": " ", "glob": "deck"}, names[1]) is False
    # what isn't known counts as outside: no arguments, or a result that shows lines of files
    assert untrusted.counts_as_external("search_files", None, None) is True
    assert untrusted.counts_as_external("search_files", {"glob": "x"}, {"matches": [{"text": "x"}]}) is True


async def test_the_step_shows_the_name_and_the_count(env):  # noqa: F811
    _put(env / "ws/a deck.txt")
    view = run_process.plain("search_files", {"glob": "deck"}, await _find("deck"), ok=True)
    assert (view["view"], view["query"], view["count"]) == ("find", "deck", 1)
