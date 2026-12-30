"""#1330: Apple's `.p8`, PuTTY's `.ppk`, Java's `.jks` and `.keystore`, and a cloud service account's `.json` key are held
back as `.pem` and `id_rsa` are, on every road a file's text can take to a model or out of the Mac. The JSON key is told
by what it holds, so an ordinary `.json` never is. Every key here is made up while the test runs, in a scratch home."""
import json
import os

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from server.registry import file_tools, hands_tools
from server.services import (artifact_store, checkpoints, execution_context, extract, file_reader, ingest,
                             task_validation, workspace_paths)
from server.services.input_formats import InputError
from tests.server.conftest import computing
from tests.server.test_desktop_open_paths_1138 import _open, asks, hands, home, in_job, opener  # noqa: F401
from tests.server.test_file_tools import ws  # noqa: F811, F401 — the workspace fixture

MARK = "made-up-1330"


def _pem(key, form=serialization.PrivateFormat.PKCS8, lock=None) -> str:
    return key.private_bytes(serialization.Encoding.PEM, form, lock or serialization.NoEncryption()).decode()


def _account(pem: str, **more) -> dict:
    return {"type": "service_account", "project_id": MARK, "private_key_id": "0" * 40, "private_key": pem,
            "client_email": f"robot@{MARK}.example", "token_uri": "https://example.invalid/token", **more}


EC, RSA = _pem(ec.generate_private_key(ec.SECP256R1())), _pem(rsa.generate_private_key(65537, 2048))
OLD_RSA = _pem(rsa.generate_private_key(65537, 2048), serialization.PrivateFormat.TraditionalOpenSSL,
               serialization.BestAvailableEncryption(b"made-up"))
ED = _pem(ed25519.Ed25519PrivateKey.generate())
#: Each a service account's key as some tool writes it.
KEYS = {
    "indented": json.dumps(_account(RSA), indent=2),
    "one line": json.dumps(_account(RSA)),
    "slashes escaped": json.dumps(_account(RSA)).replace("/", "\\/"),
    "elliptic": json.dumps(_account(EC)),
    "ed25519": json.dumps(_account(ED)),
    "locked, with headers": json.dumps(_account(OLD_RSA)),
    "camel case, inside": json.dumps({"boxAppSettings": {"appAuth": {"publicKeyID": "x", "privateKey": OLD_RSA}}}),
    "a list of them": json.dumps([_account(RSA), _account(EC)]),
    "a comma too many": json.dumps(_account(RSA), indent=2).replace("\n}", ",\n}"),
}
PUBLIC = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
_BEGIN, _END = "-----BEGIN PRIVATE " + "KEY-----", "-----END PRIVATE " + "KEY-----"
#: Ordinary files, near a key in some way: read as ever.
ORDINARY = {
    "package.json": json.dumps({"name": MARK, "private": True, "scripts": {"key": "x"}}),
    "sample.json": json.dumps(_account(f"{_BEGIN}\n...\n{_END}\n")),
    "sample2.json": json.dumps(_account(f"{_BEGIN}\nYOUR_PRIVATE_KEY\n{_END}\n")),
    "sample3.json": json.dumps(_account(f"{_BEGIN}\nMIIE...\n{_END}\n")),
    "empty.json": json.dumps(_account("")),
    "schema.json": json.dumps({"mark": MARK, "properties": {"private_key": {"type": "string", "description": _BEGIN}}}),
    "user.json": json.dumps({"mark": MARK, "type": "authorized_user", "client_id": "x"}),
    "jwks.json": json.dumps({"mark": MARK, "keys": [{"kty": "RSA", "n": "A" * 342, "e": "AQAB"}]}),
    "public.json": json.dumps({"mark": MARK, "public_key": PUBLIC}),
    "place.json": json.dumps({"mark": MARK, "private_key": "secrets/production/payments/signing/current/value"}),
    "fixture.py": f"MARK = '{MARK}'\nKEY = {KEYS['one line']}\n",
    "parse.py": f"MARK = '{MARK}'\nraw = '{{\"private_key\": \"{_BEGIN}\"}}'\n",
    "server.crt": f"{MARK}\n-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n",
    "deploy.pub": f"ssh-ed25519 AAAA {MARK}\n",
    "notes.p8.md": f"{MARK}\n",
    "keystore.md": f"{MARK}\n",
}
NAMES = ("AuthKey_ABC123.p8", "apns.P8", "server.ppk", "release.jks", "upload.keystore", "Debug.KeyStore")


def _refused(out: dict) -> None:
    assert out["ok"] is False and "refusing to" in out["error"] and MARK not in str(out), out


def _read(path):
    return file_tools.ReadFileExecutor().execute({"path": str(path)})


# ── by name ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", NAMES)
async def test_such_a_name_is_read_written_searched_and_listed_by_no_tool(ws, name, monkeypatch):  # noqa: F811
    (ws / name).write_text(f"{MARK} one\n")
    _refused(await _read(name))
    _refused(await file_tools.EditFileExecutor().execute({"path": name, "old_string": "one", "new_string": "two"}))
    _refused(await file_tools.WriteFileExecutor().execute({"path": name, "content": "two"}))
    _refused(await file_tools.WriteFileExecutor().execute({"path": f"new-{name}", "content": "two"}))
    for rg in (file_tools._rg_binary(), None):
        monkeypatch.setattr(file_tools, "_rg_binary", lambda rg=rg: rg)
        found = await file_tools.SearchFilesExecutor().execute({"query": MARK})
        assert found["ok"] and found["matches"] == []
    named = await file_tools.SearchFilesExecutor().execute({"glob": "*"})
    listed = await file_tools.ListDirExecutor().execute({"path": "."})
    assert name not in str(named) + str(listed) and "notes.md" in str(named) and "notes.md" in str(listed)
    assert (ws / name).read_text() == f"{MARK} one\n" and not (ws / f"new-{name}").exists()


@pytest.mark.parametrize("name", NAMES)
async def test_such_a_name_is_never_shown_attached_or_copied(ws, name, monkeypatch):  # noqa: F811
    (ws / name).write_text(MARK)
    with pytest.raises(file_reader.NotReadable, match="hidden"):
        file_reader.read_bytes(str(ws / name), [ws])
    assert name not in str(file_reader.listing(str(ws), [ws]))
    assert "hidden or credential" in (await _attach(ws, name, monkeypatch))["error"]
    assert workspace_paths.is_never_copied_name(name)


async def test_a_link_to_such_a_file_is_refused_too(ws):  # noqa: F811
    (ws / "AuthKey_X.p8").write_text(EC)
    (ws / "plain.txt").symlink_to(ws / "AuthKey_X.p8")
    _refused(await _read("plain.txt"))


# ── by what it holds ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["proud-robot-0a1b2c.json", "gcp.txt", "backup"])
@pytest.mark.parametrize("key", KEYS.values(), ids=KEYS)
async def test_a_service_accounts_key_is_refused_whatever_its_name(ws, key, name):  # noqa: F811
    (ws / name).write_text(key)
    _refused(await _read(name))
    _refused(await file_tools.EditFileExecutor().execute({"path": name, "old_string": '"', "new_string": "x"}))
    assert (ws / name).read_text() == key


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-16-le"])
async def test_one_in_another_encoding_is_one(ws, encoding):  # noqa: F811
    (ws / "a.json").write_bytes(b"\r\n".decode().encode(encoding) + KEYS["indented"].encode(encoding))
    _refused(await _read("a.json"))


async def test_a_key_after_a_page_of_blank_space_or_other_fields_is_found(ws):  # noqa: F811
    (ws / "a.json").write_text(" \n" * 5000 + KEYS["indented"])
    (ws / "b.json").write_text(json.dumps({"notes": "x" * 60_000, **_account(RSA)}))
    _refused(await _read("a.json"))
    _refused(await _read("b.json"))


async def test_a_search_finds_nothing_in_one_and_says_so_of_one_it_was_given(ws, monkeypatch):  # noqa: F811
    (ws / "robot.json").write_text(KEYS["indented"])
    (ws / "plain.json").write_text(ORDINARY["package.json"])
    for rg in (file_tools._rg_binary(), None):
        monkeypatch.setattr(file_tools, "_rg_binary", lambda rg=rg: rg)
        found = await file_tools.SearchFilesExecutor().execute({"query": MARK})
        assert [m["path"].rsplit("/", 1)[-1] for m in found["matches"]] == ["plain.json"]
        one = await file_tools.SearchFilesExecutor().execute({"query": MARK, "path": "robot.json"})
        assert one["matches"] == [] and one["complete"] is False and "it is a key file" in one["note"]


async def test_the_windows_reader_the_goals_judge_and_a_diff_dont_show_one(ws):  # noqa: F811
    (ws / "robot.json").write_text(KEYS["indented"])
    with pytest.raises(file_reader.NotReadable, match="hidden"):
        file_reader.read_bytes(str(ws / "robot.json"), [ws])
    assert task_validation._read_named("robot.json", [], {"roots": [ws], "workspace": ws}) is None
    for before, after in ((KEYS["indented"], None), (None, KEYS["indented"]), (KEYS["one line"], "{}")):
        with pytest.raises(checkpoints.NoDiff, match="hidden"):
            checkpoints.line_diff(*(side and side.encode() for side in (before, after)))


async def _attach(ws, name, monkeypatch, run=1330):  # noqa: F811
    monkeypatch.setattr(artifact_store, "root", lambda: ws.parent / "store")

    async def roots():
        return [ws]
    monkeypatch.setattr(file_reader, "roots", roots)
    with execution_context.bind_run(run):
        return await file_tools.AttachFileExecutor().execute({"path": name})


async def test_one_is_never_attached_so_the_phone_never_gets_it(ws, monkeypatch):  # noqa: F811
    (ws / "robot.json").write_text(KEYS["indented"])
    (ws / "plain.json").write_text(ORDINARY["package.json"])
    assert "hidden or credential" in (await _attach(ws, "robot.json", monkeypatch))["error"]
    assert artifact_store.list_artifacts(1330) == []
    assert (await _attach(ws, "plain.json", monkeypatch))["ok"] is True


@pytest.mark.parametrize("name, data", [("robot.json", KEYS["indented"]), ("robot.txt", KEYS["one line"]),
                                        ("id_rsa.txt", MARK), ("AuthKey.p8", EC)],
                         ids=["robot.json", "robot.txt", "id_rsa.txt", "AuthKey.p8"])      # (never the key: each worker makes its own)
async def test_one_he_drops_on_a_chat_or_a_project_isnt_taken(name, data):
    with pytest.raises(InputError, match="inputs.unsupported"):
        await extract.extract_text(filename=name, data=data.encode())
    with pytest.raises(InputError, match="inputs.unsupported"):
        await ingest.ingest_file(None, name, data.encode(), collection_id=1)


@pytest.mark.parametrize("text, is_key", [(KEYS["indented"], True), (ORDINARY["package.json"], False)], ids=["key", "ordinary"])
def test_no_app_is_given_one_to_show(tmp_path, text, is_key):
    (path := tmp_path.resolve() / "robot.json").write_text(text)
    seen = hands_tools._look(path)
    assert seen == ("key" if is_key else "file")
    assert (hands_tools._verdict(path, seen) or {}).get("code") == ("path_refused" if is_key else None)


@pytest.mark.parametrize("tool", ["read_file", "search_files", "edit_file"])
async def test_a_key_written_into_the_file_after_the_look_isnt_given_on(ws, monkeypatch, tool):  # noqa: F811
    (path := ws / "robot.json").write_text(ORDINARY["package.json"])
    look, looks = workspace_paths.holds_key_json, []

    def then_written(fd):
        looks.append(look(fd))
        if len(looks) == 1:
            path.write_text(KEYS["indented"])
        return looks[-1]
    monkeypatch.setattr(workspace_paths, "holds_key_json", then_written)
    monkeypatch.setattr(file_tools, "_rg_binary", lambda: None)
    if tool == "read_file":
        _refused(await _read("robot.json"))
    elif tool == "edit_file":
        _refused(await file_tools.EditFileExecutor().execute({"path": "robot.json", "old_string": "BEGIN", "new_string": "x"}))
    else:
        out = await file_tools.SearchFilesExecutor().execute({"query": "BEGIN", "path": "robot.json"})
        assert not out.get("matches") and "BEGIN" not in str({**out, "query": ""}), out
    assert looks[0] is False and path.read_text() == KEYS["indented"]


@pytest.mark.parametrize("name", [".env", ".env.local", ".npmrc", ".pypirc", ".yarnrc.yml"])
async def test_no_app_is_given_a_masked_file_outside_the_readable_folders(home, hands, asks, in_job, opener, name):  # noqa: F811
    (home["home"] / "Movies" / name).write_text("A=1\n")
    (home["home"] / "Movies" / "plain.txt").symlink_to(home["home"] / "Movies" / name)
    (home["home"] / "Movies" / "real").mkdir()
    (home["home"] / "Movies" / "real" / "notes.txt").write_text("A=1\n")
    (home["home"] / "Movies" / "real" / name).symlink_to(home["home"] / "Movies" / "real" / "notes.txt")
    for asked in (name, "plain.txt", f"real/{name}"):
        out = await _open(f"~/Movies/{asked}")
        assert out["code"] == "path_refused" and asks[0] == [] and opener == [], out


# ── what stays as it was ────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ORDINARY)
async def test_an_ordinary_file_is_read_found_and_attached(ws, name, monkeypatch):  # noqa: F811
    (ws / name).write_text(ORDINARY[name])
    out = await _read(name)
    assert out["ok"] is True and out["content"] == ORDINARY[name]
    found = await file_tools.SearchFilesExecutor().execute({"query": MARK})
    assert {m["path"].rsplit("/", 1)[-1] for m in found["matches"]} == {name}
    assert file_reader.read_bytes(str(ws / name), [ws])[1] == ORDINARY[name].encode()
    assert (await _attach(ws, name, monkeypatch))["ok"] is True


def test_the_look_is_bounded_and_leaves_the_file_where_it_was(tmp_path):
    big = tmp_path / "big.json"
    big.write_bytes(b'{"x": "' + b"a" * workspace_paths.KEY_JSON_BYTES + b'", ' + KEYS["one line"].encode()[1:])
    with open(big, "rb") as f:
        f.seek(5)
        assert workspace_paths.holds_key_json(f.fileno()) is False and os.lseek(f.fileno(), 0, os.SEEK_CUR) == 5
    assert workspace_paths.is_key_json(big.read_bytes()) is False


@pytest.mark.parametrize("piece", ['{"private_key": "' + _BEGIN + "\\n", '{"private_key"' + " " * 500, "{" + " " * 99, '{"private_key": "x", ',
                                   '{"private_key": "' + _BEGIN + "A" * 39 + "."])
def test_the_look_is_quick_on_a_file_made_to_slow_it(piece):
    data = (piece * (workspace_paths.KEY_JSON_BYTES // len(piece) + 1)).encode()
    with computing() as took:
        assert workspace_paths.is_key_json(data) is False
    assert took.seconds < 2
