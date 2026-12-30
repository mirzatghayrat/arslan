"""#1330: a project's own `.npmrc`, `.pypirc` and `.yarnrc.yml` read as its `.env` does, as the masked view, in any
folder. Their registry and scope lines stay readable, since a project is worked on with them: only the sign-ins are
hidden. The user's own at home keep every value hidden (#1113)."""
import json

import pytest

from server.orchestrator import tool_loop
from server.registry import file_tools
from server.services import masked_view, workspace_paths
from tests.server.test_masked_read_1113 import home  # noqa: F401 — a scratch HOME that is the working folder

TOKEN, IDENT, PW = "FAKE-registry-1330-aaaa", "someone:FAKE-1330-bbbb", "FAKEpw1330"
FILES = {
    ".npmrc": (f"""registry=https://registry.example/npm/
@acme:registry=https://npm.acme.example/
//npm.acme.example/:_authToken={TOKEN}
//npm.acme.example/:always-auth=true
//registry.example/:_password="{PW}"
_auth = {TOKEN}
//ci.example/:_authToken=${{NPM_TOKEN}}
https-proxy=http://someone:{PW}@proxy.example:8080/
proxy=someone:{PW}@proxy.example
node-linker=hoisted
save-exact=true
# old: {TOKEN}
""", """registry=https://registry.example/npm/
@acme:registry=https://npm.acme.example/
//npm.acme.example/:_authToken=<hidden>
//npm.acme.example/:always-auth=true
//registry.example/:_password=<hidden>
_auth = <hidden>
//ci.example/:_authToken=${NPM_TOKEN}
https-proxy=<hidden>
proxy=<hidden>
node-linker=hoisted
save-exact=true
<hidden line>
"""),
    ".pypirc": (f"""[distutils]
index-servers = acme
[acme]
repository = https://pypi.acme.example/simple/
username = __token__
password = {TOKEN}
[other]
repository: https://someone:{PW}@pypi.example/
password =
    {PW}
[third]
password = {PW}
    more = {PW}
""", """[distutils]
index-servers = acme
[acme]
repository = https://pypi.acme.example/simple/
username = __token__
password = <hidden>
[other]
repository: <hidden>
password =
    <hidden line>
[third]
password = <hidden>
    <hidden line>
"""),
    ".yarnrc.yml": (f"""nodeLinker: node-modules
yarnPath: .yarn/releases/yarn-4.5.0.cjs
npmRegistryServer: "https://registry.example/npm/"
npmAuthToken: {TOKEN}
npmScopes:
  acme:
    npmRegistryServer: 'https://npm.acme.example'
    npmAuthIdent: "{IDENT}"
    npmAlwaysAuth: true
npmRegistries:
  "//npm.acme.example":
    npmAuthToken: "${{NPM_TOKEN:-{PW}}}"
httpProxy: "http://someone:{PW}@proxy.example"
plugins:
  - path: .yarn/plugins/one.cjs
    spec: "@yarnpkg/plugin-one"
""", """nodeLinker: node-modules
yarnPath: .yarn/releases/yarn-4.5.0.cjs
npmRegistryServer: "https://registry.example/npm/"
npmAuthToken: <hidden>
npmScopes:
  acme:
    npmRegistryServer: 'https://npm.acme.example'
    npmAuthIdent: <hidden>
    npmAlwaysAuth: true
npmRegistries:
  "//npm.acme.example":
    npmAuthToken: <hidden>
httpProxy: <hidden>
plugins:
  - path: .yarn/plugins/one.cjs
    spec: "@yarnpkg/plugin-one"
"""),
}
#: (file, a line read_file shows in full, what it becomes).
EDITS = [(".npmrc", "node-linker=hoisted", "node-linker=isolated\n//b.example/:_authToken=${B_TOKEN}"),
         (".pypirc", "https://pypi.acme.example/simple/", "https://pypi.acme.example/legacy/"),
         (".yarnrc.yml", "nodeLinker: node-modules", "nodeLinker: pnp")]


@pytest.fixture(params=["app", "app/packages/one"])
def folder(home, request):  # noqa: F811
    """A project's folder, or one deeper in it, that holds the three files."""
    (at := home / request.param).mkdir(parents=True)
    for name, (text, _) in FILES.items():
        (at / name).write_text(text)
    return at


def _clean(out):
    assert not any(value in str(out) for value in (TOKEN, IDENT, PW, "bbbb")), out


@pytest.mark.parametrize("name", FILES)
async def test_a_projects_registry_file_is_read_with_only_its_sign_ins_hidden(folder, name):
    out = await file_tools.ReadFileExecutor().execute({"path": str(folder / name)})
    assert out["ok"] is True and out["masked"] is True and out["content"] == FILES[name][1]
    assert f"{name} is a project's package registry file" in out["note"]
    _clean(out)


@pytest.mark.parametrize("name", FILES)
async def test_a_search_goes_by_what_is_shown(folder, name, monkeypatch):
    for rg in (file_tools._rg_binary(), None):
        monkeypatch.setattr(file_tools, "_rg_binary", lambda rg=rg: rg)
        for query, found in ((TOKEN, False), (PW, False), ("acme.example", True)):
            out = await file_tools.SearchFilesExecutor().execute({"query": query, "path": str(folder), "glob": name})
            assert out["ok"] and bool(out["matches"]) is found
            _clean({**out, "query": ""})


@pytest.mark.parametrize("name, old, new", EDITS)
async def test_an_ordinary_line_is_edited_and_a_hidden_one_is_not(folder, name, old, new):
    edit = file_tools.EditFileExecutor()
    file_tools.approve_run_later((folder / name).resolve())
    out = await edit.execute({"path": str(folder / name), "old_string": old, "new_string": new})
    assert out["ok"] is True, out
    assert (folder / name).read_text() == FILES[name][0].replace(old, new)
    hidden = next(line for line in FILES[name][1].splitlines() if "<hidden>" in line)
    for gone in (hidden, hidden.split("<")[0] + TOKEN):
        file_tools.approve_run_later((folder / name).resolve())
        out = await edit.execute({"path": str(folder / name), "old_string": gone, "new_string": "x"})
        assert out["ok"] is False and out["code"] == "masked", out
        _clean(out)
    file_tools.approve_run_later((folder / name).resolve())
    out = await file_tools.WriteFileExecutor().execute({"path": str(folder / name), "content": "x"})
    assert out["ok"] is False and out["code"] == "masked"
    assert (folder / name).read_text() == FILES[name][0].replace(old, new)


async def test_one_that_holds_no_sign_in_is_written_whole(folder):
    (folder / ".yarnrc.yml").write_text("nodeLinker: node-modules\n")
    file_tools.approve_run_later((folder / ".yarnrc.yml").resolve())
    out = await file_tools.WriteFileExecutor().execute({"path": str(folder / ".yarnrc.yml"), "content": "nodeLinker: pnp\n"})
    assert out["ok"] is True and (folder / ".yarnrc.yml").read_text() == "nodeLinker: pnp\n"


async def test_the_link_check_and_a_link_read_it_the_same_way(folder):
    rel = folder.relative_to(folder.parents[len(folder.parts) - 1 - folder.parts.index("app")])
    assert await tool_loop._read_saved(str(rel / ".npmrc")) == FILES[".npmrc"][1]
    (folder / "plain.txt").symlink_to(folder / ".npmrc")
    out = await file_tools.ReadFileExecutor().execute({"path": str(folder / "plain.txt")})
    assert out["content"] == FILES[".npmrc"][1]
    (folder / ".npmrc").rename(folder / "kept")
    (folder / ".npmrc").symlink_to(folder / "kept")          # by the name asked for, too
    out = await file_tools.ReadFileExecutor().execute({"path": str(folder / ".npmrc")})
    assert out["content"] == FILES[".npmrc"][1] and ".npmrc is a project's package registry file" in out["note"]
    assert "its tokens, passwords and other sign-ins hidden" in out["note"] and "every value" not in out["note"]
    file_tools.approve_run_later((folder / "kept").resolve())
    out = await file_tools.EditFileExecutor().execute(
        {"path": str(folder / ".npmrc"), "old_string": "linker=hoisted", "new_string": "linker=pnp"})
    assert out["ok"] is True and "linker=pnp" in (folder / "kept").read_text()
    found = await file_tools.SearchFilesExecutor().execute({"query": "linker=pnp", "path": str(folder), "glob": ".npmrc"})
    assert found["matches"] and TOKEN not in str(found)


@pytest.mark.parametrize("name", [".npmrc", ".pypirc"])
@pytest.mark.parametrize("linked", [False, True])
async def test_the_users_own_at_home_hides_every_value_still(home, name, linked):  # noqa: F811
    (home / "dotfiles").mkdir()
    (home / name).unlink(missing_ok=True)
    if linked:
        (home / name).symlink_to(home / "dotfiles" / name[1:])
    (home / name).write_text(FILES[name][0])
    out = await file_tools.ReadFileExecutor().execute({"path": str(home / name)})
    assert out["masked"] is True and "https://" not in out["content"] and "one of the user's credential files" in out["note"]
    assert not workspace_paths.own_registry_file(home / name)


async def test_yarns_own_at_home_is_on_no_list_and_reads_as_a_projects(home):  # noqa: F811
    (home / ".yarnrc.yml").write_text(FILES[".yarnrc.yml"][0])
    out = await file_tools.ReadFileExecutor().execute({"path": str(home / ".yarnrc.yml")})
    assert out["content"] == FILES[".yarnrc.yml"][1]          # before, it was read whole


@pytest.mark.parametrize("line", [
    "registry=https://a.example/?key=FAKE", "registry=https://npm.example/Ab1Cd2Ef/me/", "x=ghp" + "_" + "a1" * 12,
    "registry=//someone@a.example", 'registry="https://a.example', "acme: {npmAuthToken: FAKE}", "key=FAKE", "cafile=-----BEGIN",
    "otp=123456", "a=b=FAKE", "registry=https://a.example # FAKE", "cookie: FAKE", "npmPublishRegistry: ${A:-FAKE}",
    "apikey=FAKE", "//a.example/:accessKey=FAKE", "pwd=FAKE", "acme: x, npmAuthToken: FAKE", "node-options=--token=FAKE",
    *(f"httpProxy=http://someone:FAKE{end}@a.example/" for end in ",'\"[*!/"), "httpProxy: \"http://someone:FAKE,/@a.example\"",
    '"npm\\u0041uth": FAKE', "password:FAKE=", "FAKE", "registry=https://FAKE,@a.example/", "  - https://a.example/?key=FAKE", "  - password FAKE", "  token FAKE"])
def test_a_value_that_could_hold_a_sign_in_is_hidden(line):
    view = masked_view.mask(f"a=true\n{line}\nb=true\n", registry=True)
    assert view.lines[1].hidden and "FAKE" not in view.text and "someone" not in view.text


#: Files as people have them, with no sign-in: (name, text, a line in it, what it becomes).
ORDINARY = [
    (".npmrc", "public-hoist-pattern[]=*@heroui/*\n", "*@heroui/*", "*@acme/*"),
    (".npmrc", "shamefully-hoist=false\npublic-hoist-pattern[]=*eslint*\npublic-hoist-pattern[]=!*types*\n", "hoist=false", "hoist=true"),
    (".npmrc", "# keep the versions exact, see https://docs.example/npm/config\n# (Node 22.1.0 and up)\nsave-exact=true\n", "exact=true", "exact=false"),
    (".npmrc", "; hoist as npm does # for React\nnode-linker=hoisted # until all of them can do without\n", "=hoisted", "=isolated"),
    (".npmrc", "# \u4f7f\u7528\u56fd\u5185\u955c\u50cf\nregistry=https://registry.example/\n", "registry.example", "npm.example"),
    (".npmrc", "# \u56fd\u5185\u955c\u50cf\uff0c\u5b89\u88c5\u66f4\u5feb\uff01\uff08\u9ed8\u8ba4\uff09\u8981\u6362\u5417\uff1f\nregistry=https://registry.example/\n", "registry.example", "npm.example"),
    (".yarnrc.yml", "catalog:\n  next-auth: 5.0.0-beta.25\n  \"@acme/auth-token\": ~1.2.3\n", "beta.25", "beta.26"),
    (".npmrc", "node-options=--max-old-space-size=8192\n@acme:registry=https://x.example/npm/@acme/\n", "8192", "4096"),
    (".yarnrc.yml", "nodeLinker: node-modules\n\nsupportedArchitectures:\n  os:\n    - current\n    - linux\n  cpu:\n  - x64\n  - arm64\n  - ia32\n  - s390x\n", "- linux", "- darwin"),
    (".yarnrc.yml", "catalog:\n  next-auth: ^5.0.0\n  passport: 0.7.0\n  zod: \">=3 <5 || ^6\"\n", "^5.0.0", "^5.1.0"),
    (".yarnrc.yml", "packageExtensions:\n  \"react-dom@*\":\n    dependencies:\n      lodash: ^4.0.0\n", "lodash", "ramda"),
    (".pypirc", "[distutils]\nindex-servers =\n    pypi\n    acme\n\n[acme]\nrepository = https://x.example/\n", "    acme\n", "    acme\n    test\n"),
    (".pypirc", "[acme]\nrepository = https://x.example:8443/\n", "[acme]", "[test]")]


@pytest.mark.parametrize("name, text, old, new", ORDINARY)
async def test_a_file_without_a_sign_in_is_read_edited_and_written_whole(home, name, text, old, new):  # noqa: F811
    (home / "app").mkdir()
    (at := home / "app" / name).write_text(text)
    out = await file_tools.ReadFileExecutor().execute({"path": str(at)})
    assert out["ok"] is True and out["content"] == text
    file_tools.approve_run_later(at)
    out = await file_tools.EditFileExecutor().execute({"path": str(at), "old_string": old, "new_string": new})
    assert out["ok"] is True and at.read_text() == text.replace(old, new), out
    file_tools.approve_run_later(at)
    out = await file_tools.WriteFileExecutor().execute({"path": str(at), "content": text})
    assert out["ok"] is True and at.read_text() == text, out


@pytest.mark.parametrize("comment", [
    "# old: FAKE", "# FAKE", "#FAKE", "# npm login as FAKE", "# the pin is FAKE", "# password\n# sunny FAKE day", "# sunny FAKE day\n# for the token",
    "# https://someone:FAKE@a.example", "# https://a.example/?q=FAKE", "; //a.example/:_authToken=FAKE", "# use FAKE1330aaaa now",
    "# kQzWvTnRbYpLmXcHsJgF and FAKE", "# QwErTyUi and FAKE", "# room 482139 for FAKE", "# \u5bc6\u7801 FAKE", "# \u5bc6\u7801\uff0cFAKE",
    "# Kennwort FAKE", "# Zugangsdaten FAKE", "# contrase\u00f1a FAKE", "# la clave es FAKE", "# jeton FAKE", "# \u30d1\u30b9\u30ef\u30fc\u30c9 FAKE",
    "# \u79d8\u94a5 FAKE", "# \u79d8\u53f7 FAKE", "# \u6388\u6743\u7801 FAKE", "# \u767b\u5f55\u7528 FAKE"])
async def test_a_comment_that_could_hold_a_sign_in_is_hidden_whole_and_the_refusal_says_so(home, comment):  # noqa: F811
    (home / "app").mkdir()
    text = f"save-exact=true\n{comment}\nfund=false\n"
    (at := home / "app" / ".npmrc").write_text(text)
    out = await file_tools.ReadFileExecutor().execute({"path": str(at)})
    assert out["content"] == "save-exact=true\n" + "<hidden line>\n" * (comment.count("\n") + 1) + "fund=false\n"
    file_tools.approve_run_later(at)
    out = await file_tools.WriteFileExecutor().execute({"path": str(at), "content": "x"})
    assert out["ok"] is False and "a comment that Arslan can't tell from a sign-in" in out["error"], out
    file_tools.approve_run_later(at)
    out = await file_tools.EditFileExecutor().execute({"path": str(at), "old_string": "fund=false", "new_string": "fund=true"})
    assert out["ok"] is True and at.read_text() == text.replace("fund=false", "fund=true"), out


@pytest.mark.parametrize("name, text", [
    (".pypirc", "[acme]\nusername = someone\npassword = 24.12.1980\n"), (".pypirc", "[acme]\nusername = someone\n  password: 24.12.1980\n"),
    (".npmrc", "_authToken=24.12.1980\n"), (".npmrc", "//a.example/:_password=24.12.1980\n"),
    (".yarnrc.yml", "npmAuthToken: 24.12.1980\n"), (".yarnrc.yml", "npmScopes:\n  acme:\n    npmAuthToken: 24.12.1980\n"),
    (".yarnrc.yml", "npmRegistries:\n  a:\n    token: 24.12.1980\n    secret: \"24.12.1980\"\n"), (".yarnrc.yml", "x:\n  _auth: 24.12.1980\n"),
    (".yarnrc.yml", "my-password: 24.12.1980\n"), (".pypirc", "[acme]\nusername = someone\n  my-password = 24.12.1980\n")])
async def test_a_date_as_a_password_is_hidden(home, name, text):  # noqa: F811
    (home / "app").mkdir()
    (at := home / "app" / name).write_text(text)
    out = await file_tools.ReadFileExecutor().execute({"path": str(at)})
    assert out["ok"] is True and "1980" not in str(out), out


@pytest.mark.parametrize("old, new", [
    ("@acme:registry=", "#@acme:registry="), ("@acme:registry=", "# save-exact=true\n@acme:registry="),
    ("@acme:registry=", "# the token stands in the keychain\n@acme:registry="), ("fund=false\n", "# fund=false\n")])
async def test_a_comment_written_beside_a_shown_one_is_accepted(home, old, new):  # noqa: F811
    text = "# Our own packages\n@acme:registry=https://npm.acme.example/\nfund=false\n# From here on ours\nsave-exact=true\n"
    (home / "app").mkdir()
    (at := home / "app" / ".npmrc").write_text(text)
    file_tools.approve_run_later(at)
    out = await file_tools.EditFileExecutor().execute({"path": str(at), "old_string": old, "new_string": new})
    assert out["ok"] is True and at.read_text() == text.replace(old, new), out


def test_a_shown_line_that_is_no_comment_still_has_to_read_the_same():
    text = "# Our own packages\nnodeLinker: pnp\ncatalog:\n  zod: x\n"
    view = masked_view.mask(text, registry=True)
    assert not view.any_hidden
    assert isinstance(masked_view.edit(view, text, "nodeLinker: pnp\ncatalog:", "nodeLinker: pnp\nnpmAuthToken:"), str)


#: A value under its key: (text, an edit that parts the two).
PARTS = [("[pypi]\nusername = bob\npassword =\n    FAKE\n", "password =\n", ""),
         ("[pypi]\nusername = bob\npassword =\n    FAKE\n", "password =\n", "password =\ncomment =\n"),
         ("[pypi]\npassword =\n# from the site\n    FAKE=x\n", "password =\n", "comment =\n"),
         ("nodeLinker: pnp\nnpmAuthToken:\n  FAKE\n", "npmAuthToken:\n", "npmAuthToken: x\nnpmRegistryServer:\n"),
         ("nodeLinker: pnp\nnpmAuthToken:\n  FAKE\n", "npmAuthToken:\n", "npmPublishToken:\n"),
         ("nodeLinker: pnp\nnpmTokens:\n- FAKE\n- FAKE\n", "npmTokens:\n", "npmPublishTokens:\n")]


@pytest.mark.parametrize("text, old, new", PARTS)
def test_a_hidden_line_keeps_the_key_above_it(text, old, new):
    view = masked_view.mask(text, registry=True)
    assert "FAKE" not in view.text and old in view.text
    assert isinstance(masked_view.edit(view, text, old, new), str)
    assert isinstance(masked_view.edit(view, text, old, old.replace("\n", " \n")), tuple)        # the key stays


def test_a_hidden_comment_belongs_to_no_key():
    text = "npmRegistries:\n  a:\n    # old: FAKE\n    npmAlwaysAuth: true\nnpmAuthToken: ${TOKEN}\n# old: FAKE\n"
    view = masked_view.mask(text, registry=True)
    assert "FAKE" not in view.text and view.only_comments_hidden
    assert isinstance(masked_view.edit(view, text, "  a:", "  b:"), tuple)
    assert isinstance(masked_view.edit(view, text, "${TOKEN}", "${OTHER}"), tuple)


def test_a_hidden_line_of_the_users_own_file_keeps_its_key_too():
    text = "[pypi]\npassword =\n    FAKE\n"
    assert isinstance(masked_view.edit(masked_view.mask(text), text, "password =\n", ""), str)


@pytest.mark.parametrize("link, target", [(".npmrc", ".env"), (".yarnrc.yml", ".env.local"), (".env", ".npmrc")])
async def test_a_file_that_is_a_env_by_either_name_hides_every_value(home, link, target):  # noqa: F811
    (home / "app").mkdir()
    (home / "app" / target).write_text("ADMIN_PIN=4821\nDB_HOST=db.example\n")
    (home / "app" / link).symlink_to(home / "app" / target)
    out = await file_tools.ReadFileExecutor().execute({"path": str(home / "app" / link)})
    assert out["content"] == "ADMIN_PIN=<hidden>\nDB_HOST=<hidden>\n" and "every value hidden" in out["note"]
    assert (await tool_loop._read_saved(f"app/{link}")).startswith("ADMIN_PIN=<hidden>")


@pytest.mark.parametrize("name, says", [(".npmrc", "sandboxed ones included"), (".yarnrc.yml", "sandboxed ones included"), (".pypirc", ".pypirc too")])
async def test_the_note_says_which_commands_read_it(folder, name, says):
    out = await file_tools.ReadFileExecutor().execute({"path": str(folder / name)})
    assert says in out["note"]


def test_one_line_of_two_megabytes_is_read_in_time():
    import time
    for line in ("# " + "a " * 10**6, "# " + "Aa" * 10**6, "# https://" + "a/" * 10**6, "a=" + "--a" * 700_000, "a=" + "://" * 700_000,
                 "a=" + "token" * 400_000, "a=" + "token_" * 330_000, "a=" + "token " * 330_000,
                 "a=://" + ":" * 2 * 10**6, "a=://" + ":1" * 10**6, "a=" + "@" * 2 * 10**6, "\"a@" + "." * 90 + "=" * 2 * 10**6, "# a\n" * 500_000, "  - a\n" * 330_000):
        began = time.process_time()
        masked_view.mask(line, registry=True)
        assert time.process_time() - began < 12, line[:12]


@pytest.mark.parametrize("line", ["password:FAKE=", "password:FAKE=x", "password:x=FAKE", "  password:FAKE=true"])
async def test_a_value_right_after_a_colon_is_hidden_in_the_users_own_file_too(home, line):  # noqa: F811
    (at := home / ".pypirc").write_text(f"[pypi]\nusername = x\n{line}\n")
    out = await file_tools.ReadFileExecutor().execute({"path": str(at)})
    assert out["ok"] is True and "FAKE" not in out["content"] and out["content"].endswith("<hidden line>\n"), out
    view = masked_view.mask('password:FAKE="one\ntwo: true\nthree"\nfour: true\n')
    assert view.text == "<hidden line>\n" * 3 + "four: true\n"        # a quote it opens runs on as before


def test_the_other_masked_files_are_as_they_were():
    text = "registry=https://a.example/\nTOKEN=${TOKEN}\n"
    assert masked_view.mask(text).text == "registry=<hidden>\nTOKEN=<hidden>\n"
    assert json.dumps(sorted(workspace_paths._REGISTRY_FILES)) == '[".npmrc", ".pypirc", ".yarnrc.yml"]'
