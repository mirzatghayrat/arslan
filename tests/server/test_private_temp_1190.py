"""#1190 (PR 1): the server's own temp and every run's temp are closed to other sandboxed processes.

Before: every sandboxed command listed and read another conversation's run temp (alive, or kept for a process it left),
and the server's whole temp folder: the SSH key during an SSH command, a backup's database snapshot, key generation,
attachments being converted, run_python's files, the git guard's restore and view folders.

Real seatbelt, a scratch home, data folder and temp folder (`tempfile.tempdir`): nothing is made in the real ones but
for the socket row, which makes an area in the real per-user temp folder (the length that matters) and removes it.
Each refused step has a CONTROL that shows the same step works where it is allowed, so a pass can't come from the step
never running."""
from __future__ import annotations

import ast
import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from server.services import (code_sandbox, command_sandbox, execution_context, run_temp, sandbox_profile,
                             server_temp, terminal_exec)

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
REPO = Path(__file__).resolve().parents[2]
SERVER = REPO / "server"


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A scratch home, data folder and per-user temp folder; the server's temp installed in it, undone after."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    home, data, temp = (tmp_path / "h").resolve(), tmp_path / "data", (tmp_path / "T").resolve()
    for folder in (home, data, temp, home / "A", home / "B"):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    run_temp._reset_for_tests()
    server_temp._reset_for_tests()
    area = server_temp.install()
    yield {"home": home, "temp": temp, "area": area, "a": home / "A", "b": home / "B"}
    server_temp._reset_for_tests()
    run_temp._reset_for_tests()


async def _command(box, folder: str, run: int, line: str) -> dict:
    """An ordinary sandboxed command of run `run` (a conversation), in working folder `folder` ("a" or "b")."""
    with execution_context.bind_run(run):
        return await terminal_exec.run(line, cwd=box[folder], sandbox=True, offline=True, timeout_s=30)


def _refused(result: dict, canary: str) -> bool:
    return canary not in result["stdout"] and "not permitted" in (result["stderr"] + result["stdout"])


# ── runs: another conversation's run temp ─────────────────────────────────────


@pytest.mark.macos
@MAC
async def test_another_run_s_temp_is_closed_alive_and_left_over_and_its_own_stays_open(box):
    wrote = await _command(box, "a", 9001, 'echo RUN-A-CANARY > "$TMPDIR/secret.txt" && echo "$TMPDIR"')
    assert wrote["ok"], wrote
    a_temp = Path(wrote["stdout"].strip())
    assert a_temp.parent == run_temp.root().resolve()
    # CONTROL: A's later command reads it back (a path a result gave the model, read with a command)
    again = await _command(box, "a", 9001, f"cat '{a_temp}/secret.txt'")
    assert "RUN-A-CANARY" in again["stdout"], again
    # CONTROL: B reads and writes its own temp
    own = await _command(box, "b", 9002, 'echo B-OWN > "$TMPDIR/x" && cat "$TMPDIR/x"')
    assert "B-OWN" in own["stdout"], own
    # B: the root's listing, A's listing, A's file, a write into A: all refused
    for line in (f"ls '{run_temp.root()}'", f"ls '{a_temp}'", f"cat '{a_temp}/secret.txt'",
                 f"echo EVIL > '{a_temp}/planted'"):
        got = await _command(box, "b", 9002, line)
        assert _refused(got, "RUN-A-CANARY") and a_temp.name not in got["stdout"], (line, got)
    assert not (a_temp / "planted").exists()
    # A ends with a process left: its folder stays (`finish`), the process still reads and writes its own temp
    left = await _command(box, "a", 9001, '(sleep 2; cat "$TMPDIR/secret.txt" > "$TMPDIR/left.txt") '
                                          '</dev/null >/dev/null 2>&1 &')
    assert left["ok"], left
    run_temp.finish(9001)
    assert a_temp.is_dir()
    late = await _command(box, "b", 9003, f"cat '{a_temp}/secret.txt'")
    assert _refused(late, "RUN-A-CANARY"), late
    deadline = time.monotonic() + 10
    # the shell's `>` makes the file before the leftover's `cat` writes into it: wait until it holds something
    while time.monotonic() < deadline:
        try:
            if (a_temp / "left.txt").read_text().strip():
                break
        except FileNotFoundError:
            pass
        await asyncio.sleep(0.1)
    assert (a_temp / "left.txt").read_text().strip() == "RUN-A-CANARY"
    run_temp.finish(9002)
    run_temp.finish(9003)


@pytest.mark.macos
@MAC
async def test_a_command_let_out_of_the_sandbox_keeps_its_own_temp_and_not_another_run_s(box):
    """The outside floor (`minimal_profile`) closes the roots too, but for the command's own run folder."""
    wrote = await _command(box, "a", 9101, 'echo RUN-A-CANARY > "$TMPDIR/secret.txt" && echo "$TMPDIR"')
    a_temp = Path(wrote["stdout"].strip())
    with execution_context.bind_run(9102):
        own = await terminal_exec.run('echo OUT-OWN > "$TMPDIR/o" && cat "$TMPDIR/o"', cwd=box["b"], sandbox=False,
                                      timeout_s=30)
        other = await terminal_exec.run(f"cat '{a_temp}/secret.txt'", cwd=box["b"], sandbox=False, timeout_s=30)
    assert own["sandbox"] == "outside" and "OUT-OWN" in own["stdout"], own
    assert _refused(other, "RUN-A-CANARY"), other
    run_temp.finish(9101)
    run_temp.finish(9102)


# ── the server's own temp ─────────────────────────────────────────────────────


def _server_file(prefix: str, name: str, text: str) -> Path:
    """A folder made the way the server's code makes it (`tempfile`, no `dir=`): 0700 folder, 0600 file."""
    folder = Path(tempfile.mkdtemp(prefix=prefix))
    path = folder / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(text)
    return path


@pytest.mark.macos
@MAC
async def test_the_server_s_temp_moved_into_its_area_and_closed_names_included(box):
    assert tempfile.gettempdir() == str(box["area"]) and os.environ["TMPDIR"] == str(box["area"])
    assert box["area"].parent == run_temp.server_root().resolve()
    files = {prefix: _server_file(prefix, name, f"{prefix}CANARY")
             for prefix, name in (("arslan-ssh-", "id_ed25519"), ("arslan-backup-", "arslan.db"),
                                  ("arslan-keygen-", "id_ed25519"), ("arslan-media-", "a.png"),
                                  ("arslan-sbx-", "main.py"), ("arslan-git-config-", "work"),
                                  ("arslan-git-view-", "x"))}
    assert all(p.parent.parent == box["area"] for p in files.values())
    # CONTROL: the same reader reads a file of the same kind in the per-user temp folder
    (box["temp"] / "plain.txt").write_text("PLAIN-CANARY")
    control = await _command(box, "b", 9201, f"cat '{box['temp']}/plain.txt'")
    assert "PLAIN-CANARY" in control["stdout"], control
    listing = await _command(box, "b", 9201, f"ls '{box['temp']}' '{run_temp.server_root()}' '{box['area']}'")
    assert run_temp.server_root().name in listing["stdout"]           # the root's name, in its parent's listing
    assert not any(p.parent.name in listing["stdout"] for p in files.values()), listing
    assert box["area"].name not in listing["stdout"], listing
    for prefix, path in files.items():
        got = await _command(box, "b", 9201, f"cat '{path}'")
        assert _refused(got, f"{prefix}CANARY"), (prefix, got)
        wrote = await _command(box, "b", 9201, f"echo EVIL > '{path.parent}/planted'")
        assert not (path.parent / "planted").exists(), wrote
    run_temp.finish(9201)


def test_the_server_s_own_helpers_put_their_temp_in_the_area(box):
    """ssh, ssh-keygen, git, textutil and SQLite take the server's TMPDIR: their temp files land in the closed area."""
    child = subprocess.run([sys.executable, "-I", "-c", "import tempfile; print(tempfile.gettempdir())"],
                           capture_output=True, text=True, check=True)
    assert Path(child.stdout.strip()).resolve() == box["area"]
    # SQLite's own temp files (a backup's, a big sort's): a child started after the move, as the server's SQLite is
    # (`install` runs before anything opens it; SQLite reads TMPDIR once, at its first temp file)
    code = ("import os, sqlite3, subprocess\n"
            "db = sqlite3.connect(':memory:'); db.execute('pragma temp_store=FILE'); db.execute('pragma cache_size=10')\n"
            "db.execute('create temp table t(x)')\n"
            "db.executemany('insert into t values (?)', ((os.urandom(200),) for _ in range(20000)))\n"
            "out = subprocess.run(['/usr/sbin/lsof', '-n', '-P', '-p', str(os.getpid())], capture_output=True, text=True).stdout\n"
            "print('\\n'.join(l.split()[-1] for l in out.splitlines() if 'etilqs_' in l))")
    sqlite = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
    files = [Path(line).resolve() for line in sqlite.stdout.split()]
    assert files and all(f.parent == box["area"] for f in files), sqlite.stdout
    print("PROBE sqlite temp files:", files)


def _writes_its_temp(argv: list[str], env: dict, cwd: Path | None = None) -> Path:
    """Start `argv` (a shell line that writes a file in its TMPDIR and prints the folder); return the folder, after
    checking the file is there."""
    out = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    folder = Path(out.stdout.strip().splitlines()[-1]).resolve()
    assert (folder / "child-wrote").read_text().strip() == "TEMP-OK", out
    return folder


_LINE = 'echo TEMP-OK > "$TMPDIR/child-wrote" && echo "$TMPDIR"'


@pytest.mark.macos
@MAC
def test_a_child_that_isn_t_a_helper_gets_a_writable_temp_outside_the_area(box, tmp_path):
    """The audit's row: started after the move, an MCP server (not sandboxed), a capability server (a sandboxed MCP
    server) and the hook get a temp of their own they can write, never the area (on main all of them got the per-user
    temp folder). run_python's is its own scratch in the area, reopened for it (`own_server`)."""
    from server.mcp.spawn_env import child_environment
    from server.services import capability_sandbox
    area = box["area"]
    # an MCP server outside the sandbox: the per-user temp folder, as on main
    env = child_environment({}, {"PATH": "/usr/bin:/bin"})
    assert env["TMPDIR"] == str(box["temp"])
    folder = _writes_its_temp(["/bin/sh", "-c", _LINE], env)
    assert folder == box["temp"] and area not in folder.parents
    (folder / "child-wrote").unlink()
    # a capability server (an MCP server in the sandbox), from the same inherited environment
    command, args, wrapped, cwd = capability_sandbox.wrap("/bin/sh", ["-c", _LINE], env,
                                                         {"root": str(box["home"] / "cap"), "folders": [],
                                                          "network": False})
    try:
        folder = _writes_its_temp([command, *args], wrapped, Path(cwd))
    finally:
        command_sandbox.remove_profile(command_sandbox.profile_path([command, *args]))
    assert folder == (box["home"] / "cap" / "tmp").resolve() and area not in folder.parents
    # CONTROL: the same capability server given the area as its temp can't write there
    shut = {**wrapped, "TMPDIR": str(area)}
    command, args, _, cwd = capability_sandbox.wrap("/bin/sh", ["-c", _LINE], env,
                                                    {"root": str(box["home"] / "cap"), "folders": [], "network": False})
    try:
        out = subprocess.run([command, *args], env=shut, cwd=cwd, capture_output=True, text=True, timeout=60)
    finally:
        command_sandbox.remove_profile(command_sandbox.profile_path([command, *args]))
    assert out.returncode != 0 and not (area / "child-wrote").exists(), out


def test_the_shell_that_reads_the_path_gets_the_per_user_temp_not_the_area(box):
    """The audit's mutant: the login shell Arslan runs to read the user's PATH runs their rc files, which aren't a
    helper of the server's: it gets the per-user temp folder, as on main."""
    from server.mcp import spawn_env
    env = spawn_env._resolving_environment()
    assert os.environ["TMPDIR"] == str(box["area"]) and env["TMPDIR"] == str(box["temp"])


def test_hands_and_the_reader_s_browser_never_take_the_server_s_temp():
    """Hands starts through LaunchServices (`open`), which hands an app none of the caller's environment; the reader's
    browser and the managed browser set their own TMPDIR (a folder of their own in the server's temp area, which every
    profile closes: not /tmp, which sandboxed commands may write since D3, v0.1.66-beta.4; and their launch folder)."""
    hands = (SERVER / "services" / "hands_client.py").read_text()
    launch = hands[hands.index("async def _launch()"):hands.index("deadline = time.monotonic()")]
    assert '"/usr/bin/open", "-g", "-j", str(app)' in launch and "env=" not in launch
    reader = (SERVER / "services" / "browser_reader.py").read_text()
    assert '"TMPDIR": self.temp.name' in reader and 'prefix="arslan-reader-", dir=server_temp.area()' in reader
    assert 'dir="/tmp"' not in reader
    browser = (SERVER / "services" / "managed_browser.py").read_text()
    assert '"TMPDIR": str(launch)' in browser


def test_the_server_temp_moves_before_anything_opens_sqlite_or_starts_a_child():
    """In the lifespan the install is the first thing after the settings check: before storage (SQLite), the MCP
    supervisor, skills and the scheduler. The packaged entry installs it before the schema check opens SQLite, and the
    maintenance process before a backup."""
    text = (SERVER / "main.py").read_text()
    body = text[text.index("async def lifespan(app: FastAPI):"):]
    first = body.index("server_temp.install()")
    for later in ("await initialize(engine)", "run_temp.sweep()", "_boot_skills()", "seed_registry()"):
        assert first < body.index(later), later
    entry = (REPO / "packaging" / "server_entry.py").read_text()
    main = entry[entry.index("def main() -> int:"):]
    assert main.index("server_temp.install()") < main.index("_check_profile_schema(") < main.index("_serve()")
    control = (SERVER / "activation_control_entry.py").read_text()
    assert control.index("server_temp.install()") < control.index("backup.create(")


@pytest.mark.macos
@MAC
def test_run_python_and_the_artifact_check_still_work_in_their_scratch(box, monkeypatch):
    monkeypatch.setattr(code_sandbox, "_env_cache", (sys.executable, "test-env"))
    out = asyncio.run(code_sandbox.run_python("import os, tempfile\nopen('f.txt','w').write('OK-1190')\n"
                                              "print(open('f.txt').read(), os.getcwd())", timeout_s=30))
    assert out.get("ok"), out
    assert "OK-1190" in out["stdout"] and str(box["area"]) in out["stdout"]       # its scratch is in the area
    from server.services import artifact_validation
    checked = asyncio.run(artifact_validation.inspect_bytes(b'{"a": 1}', ".json"))
    assert checked.get("status") not in ("not_run", None), checked


@pytest.mark.macos
@MAC
def test_ssh_s_profile_reads_only_its_own_folders_in_the_area(box):
    """`ssh_run` reads its key and known_hosts (its own folders, `own`); another server folder stays closed."""
    from server.services import ssh_exec
    key = _server_file("arslan-ssh-", "id_ed25519", "KEY-CANARY")
    home = Path(tempfile.mkdtemp(prefix="arslan-sshrun-"))
    (home / "known_hosts").write_text("HOSTS-CANARY")
    other = _server_file("arslan-backup-", "arslan.db", "DB-CANARY")

    def cat(profile: str, path: Path) -> str:
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, "/bin/cat", str(path)], capture_output=True,
                           text=True, cwd=home, env={"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home)})
        return r.stdout + r.stderr

    profile = ssh_exec.ssh_profile([home, key.parent])
    assert "KEY-CANARY" in cat(profile, key) and "HOSTS-CANARY" in cat(profile, home / "known_hosts")   # CONTROL
    assert "DB-CANARY" not in cat(profile, other)
    assert "KEY-CANARY" not in cat(ssh_exec.ssh_profile(), key)


def test_key_generation_and_a_backup_still_work_with_their_temp_in_the_area(box, tmp_path):
    from server.services import backup, ssh_keys
    if not Path(ssh_keys._SSH_KEYGEN).exists():
        pytest.skip("no ssh-keygen")
    private, public = asyncio.run(ssh_keys._generate())
    assert "PRIVATE KEY" in private and public.startswith("ssh-ed25519")
    assert not [p for p in box["area"].iterdir() if p.name.startswith("arslan-keygen-")]       # wiped after
    import sqlite3
    data = tmp_path / "bk"
    data.mkdir()
    with sqlite3.connect(data / "arslan.db") as db:
        db.execute("create table t (x)")
        db.execute("insert into t values ('ROW-1190')")
    made = backup.create(data, tmp_path / "out.zip")
    assert made["files"] >= 1 and (tmp_path / "out.zip").exists()


@pytest.mark.macos
@MAC
def test_the_push_cards_git_readers_still_read_a_repository(box, tmp_path):
    """#1266 row 12 moved them from git_config_guard to git_read, with their scratch folder (`arslan-git-view-`)."""
    from server.services import git_read
    repo = tmp_path / "repo"
    subprocess.run(["/usr/bin/git", "init", "-q", str(repo)], check=True)
    answers = git_read._each([repo.resolve() / ".git"], git_read._LIST)
    assert answers[repo.resolve() / ".git"] is not None, answers


@pytest.mark.macos
@MAC
def test_a_socket_binds_in_an_area_under_the_real_per_user_temp_folder(tmp_path, monkeypatch):
    """The real length: `<per-user temp>/arslan-s-<12>/<8>/` and a 15-character name fit in 104 bytes (103)."""
    asked = subprocess.run(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, check=True)
    real_temp = sandbox_profile.real(asked.stdout.strip())
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data-socket"))
    monkeypatch.setattr(tempfile, "tempdir", str(real_temp))
    monkeypatch.setenv("TMPDIR", str(real_temp))
    monkeypatch.setattr(run_temp, "root", run_temp.root.__wrapped__)       # the product's own rule, not pytest's
    run_temp._reset_for_tests()
    server_temp._reset_for_tests()
    area = server_temp.install()
    try:
        assert area.parent.parent == real_temp
        path = str(area / ("s" * 15))
        assert len(path.encode()) <= 104, len(path.encode())
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.bind(path)
        print("PROBE socket path bytes:", len(path.encode()))
    finally:
        server_temp._reset_for_tests()
        run_temp._reset_for_tests()
        import shutil
        shutil.rmtree(area.parent)


# ── verify, and fail closed ──────────────────────────────────────────────────


def test_an_own_area_that_isn_t_strictly_inside_its_root_reopens_nothing(box):
    roots = sandbox_profile.private_roots()
    run_root = roots["own_run"]
    inside = run_root / "run-1-abc"
    assert sandbox_profile._own_areas(run_root, [inside]) == [inside]                    # CONTROL
    for bad in (run_root, run_root.parent, box["temp"], roots["own_server"] / "x", Path("/")):
        assert sandbox_profile._own_areas(run_root, [bad]) == [], bad
        text = sandbox_profile.default_deny_profile(own_run=bad)
        assert f"(require-not (subpath {sandbox_profile.sbpl_string(str(sandbox_profile.real(bad)))}))" not in text


@pytest.mark.macos
@MAC
def test_a_profile_given_the_root_as_its_own_area_still_can_t_list_it(box):
    folder = run_temp.folder(9301)
    (folder / "s").write_text("ROOT-CANARY")

    def run(profile: str, line: str) -> str:
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, "/bin/sh", "-c", line], capture_output=True,
                           text=True, env={"PATH": "/usr/bin:/bin"})
        return r.stdout                                 # what it read; the errors name the paths it was given

    own = sandbox_profile.default_deny_profile(own_run=folder)
    assert "ROOT-CANARY" in run(own, f"cat '{folder}/s'")                                 # CONTROL
    for bad in (run_temp.root(), box["temp"]):
        profile = sandbox_profile.default_deny_profile(own_run=bad)
        assert run(profile, f"ls '{run_temp.root()}'") == "" and run(profile, f"cat '{folder}/s'") == "", bad
    run_temp.finish(9301)


def test_verify_s_root_is_still_closed_and_a_verify_area_still_its_own():
    """#1192's area: `own_verify` reopens only the verify run's own area; the roots of #1190 stay closed for it."""
    roots = sandbox_profile.private_roots()
    area = roots["own_verify"] / "run-x"
    text = sandbox_profile.default_deny_profile(verify_own=area)
    assert f"(require-not (subpath {sandbox_profile.sbpl_string(str(area))}))" in text
    for name in ("own_run", "own_server"):
        assert f"(deny file-read-data file-write* file-map-executable (literal " \
               f"{sandbox_profile.sbpl_string(str(roots[name]))}))" in text


# ── every profile writer ─────────────────────────────────────────────────────


def test_every_function_that_writes_a_profile_closes_every_private_root():
    """Walked, not listed: every function under server/ that builds a seatbelt `Profile` or closes the Trash also calls
    `close_private`: the base (`default_deny_profile`, under commands, plan mode, verify, MCP and capability servers,
    the availability check and the git guard's view), the commands preset, the outside floor, run_python's and the
    artifact check's, the capability servers' and ssh's."""
    writers, missing = [], []
    for path in sorted(SERVER.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            called = {getattr(c.func, "id", None) or getattr(c.func, "attr", None)
                      for c in ast.walk(node) if isinstance(c, ast.Call)}
            if node.name in ("close_trash", "close_private") or not called & {"Profile", "close_trash"}:
                continue
            writers.append(f"{path.relative_to(SERVER)}:{node.name}")
            if "close_private" not in called:
                missing.append(writers[-1])
    print("PROBE profile writers:", writers)
    for expected in ("services/sandbox_profile.py:default_deny_profile", "services/command_sandbox.py:commands_profile",
                     "services/command_sandbox.py:minimal_profile", "services/code_sandbox.py:computation_profile",
                     "services/capability_sandbox.py:profile", "services/ssh_exec.py:ssh_profile"):
        assert expected in writers, expected                                             # CONTROL: the walk finds them
    assert not missing, missing


def test_every_built_profile_names_all_three_roots():
    """The profiles as built (not only the calls): each closes the runs', verify's and the server's roots."""
    roots = sandbox_profile.private_roots()
    texts = {"base": sandbox_profile.default_deny_profile(),
             "commands": command_sandbox.commands_profile(Path.home()),
             "outside": command_sandbox.minimal_profile(),
             "compute": code_sandbox.computation_profile(sys.executable, Path(tempfile.gettempdir())),
             "ssh": __import__("server.services.ssh_exec", fromlist=["x"]).ssh_profile()}
    for name, text in texts.items():
        for root in roots.values():
            assert f"(literal {sandbox_profile.sbpl_string(str(root))})" in text, (name, root)


# ── the sweep ────────────────────────────────────────────────────────────────


def _old_area(root: Path, name: str, age_s: float) -> Path:
    path = root / name
    path.mkdir(mode=0o700)
    (path / "f").write_text("OLD")
    when = time.time() - age_s
    os.utime(path, (when, when))
    return path


_HOLD = ("import fcntl,os,sys,time\n"
         "fd=os.open(sys.argv[1], os.O_RDONLY|os.O_DIRECTORY)\n"
         "fcntl.flock(fd, fcntl.LOCK_EX)\nprint('held', flush=True)\ntime.sleep(60)")


def _holder(folder: Path) -> subprocess.Popen:
    """Another live process holding `folder`'s lock, as a running server holds its area."""
    holder = subprocess.Popen([sys.executable, "-c", _HOLD, str(folder)], stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "held"
    return holder


def test_the_sweep_removes_dead_areas_and_leaves_live_and_recent_ones_never_following_a_link(box, tmp_path):
    root = run_temp.server_root().resolve()
    dead = _old_area(root, "dead0001", 3600)
    recent = _old_area(root, "recent01", 10)
    live = _old_area(root, "live0001", 3600)
    holder = _holder(live)
    try:
        target = tmp_path / "target"
        target.mkdir()
        (target / "keep").write_text("KEEP")
        (root / "link0001").symlink_to(target)
        (root / "file0001").write_text("x")
        os.symlink(target / "keep", dead / "out")                                   # a link inside a dead area
        os.chflags(dead / "f", 0x2)                                                 # uchg: cleared, then removed
        os.utime(dead, (time.time() - 3600, time.time() - 3600))                    # old again after the link
        removed = server_temp.sweep(root)
        assert sorted(removed) == ["dead0001", "file0001", "link0001"], removed
        assert not dead.exists()
        assert live.is_dir() and recent.is_dir() and box["area"].is_dir()          # live, recent, and our own
        assert (target / "keep").read_text() == "KEEP"                             # not followed
    finally:
        holder.kill()
        holder.wait()
    assert "live0001" in server_temp.sweep(root, now=time.time() + 7200)           # once its holder is gone


def test_the_sweep_never_goes_through_a_link_at_the_root_s_name(box, tmp_path):
    """The audit's P3: the root is opened once without following a link and everything is removed relative to it, so a
    folder swapped for a link at the root's name (an outside-floor command renaming the per-user temp folder, say) sends
    the sweep nowhere: an old folder behind the link is left as it is."""
    elsewhere = tmp_path / "elsewhere"
    old = _old_area(elsewhere if elsewhere.mkdir() is None else elsewhere, "old00001", 3600)
    link = tmp_path / "linked-root"
    link.symlink_to(elsewhere)
    assert server_temp.sweep(link) == [] and (old / "f").read_text() == "OLD"
    assert "old00001" in server_temp.sweep(elsewhere)                           # CONTROL: the folder itself is swept


def test_a_second_install_never_takes_a_live_area_whatever_happened_beside_it(box):
    """The audit's row: liveness is the area folder's own lock, not a name beside it. Another process's live area, old
    and with a stray lock file of the old scheme beside it removed, is kept by a second start's install."""
    root = run_temp.server_root().resolve()
    live = _old_area(root, "other001", 3600)
    (root / "other001.lock").write_text("")
    holder = _holder(live)
    try:
        (root / "other001.lock").unlink()
        server_temp._reset_for_tests()
        run_temp._reset_for_tests()
        second = server_temp.install()
        assert live.is_dir() and (live / "f").read_text() == "OLD" and second != live
    finally:
        holder.kill()
        holder.wait()


@pytest.mark.macos
@MAC
async def test_an_area_removed_under_a_live_server_is_made_again_and_its_helpers_work(box, tmp_path, monkeypatch):
    """The audit's row: the area removed (dirhelper after 3 days unused, or anything else): `tempfile` refuses until
    the keeper's next tick (closed, never somewhere else), which makes it again at the same path, locked and private;
    then ssh's profile, run_python and a backup work."""
    import shutil
    area = box["area"]
    shutil.rmtree(area)
    with pytest.raises(FileNotFoundError):
        tempfile.mkdtemp(prefix="arslan-ssh-")
    assert server_temp.keep() is True
    assert area.is_dir() and (os.lstat(area).st_mode & 0o777) == 0o700
    assert server_temp.keep() is False                                         # kept, not made again
    holder = subprocess.run([sys.executable, "-c", _HOLD.replace("fcntl.LOCK_EX)", "fcntl.LOCK_EX|fcntl.LOCK_NB)"),
                             str(area)], capture_output=True, text=True, timeout=10)
    assert holder.returncode != 0 and "BlockingIOError" in holder.stderr        # locked by this process again
    from server.services import backup, ssh_exec
    key = _server_file("arslan-ssh-", "id_ed25519", "KEY-CANARY")
    home = Path(tempfile.mkdtemp(prefix="arslan-sshrun-"))
    read = subprocess.run(["/usr/bin/sandbox-exec", "-p", ssh_exec.ssh_profile([home, key.parent]), "/bin/cat",
                           str(key)], capture_output=True, text=True)
    assert "KEY-CANARY" in read.stdout
    monkeypatch.setattr(code_sandbox, "_env_cache", (sys.executable, "test-env"))
    out = await code_sandbox.run_python("print('OK-AGAIN')", timeout_s=30)
    assert out.get("ok") and "OK-AGAIN" in out["stdout"], out
    import sqlite3
    data = tmp_path / "bk"
    data.mkdir()
    with sqlite3.connect(data / "arslan.db") as db:
        db.execute("create table t (x)")
    assert backup.create(data, tmp_path / "out.zip")["files"] >= 1


# ── copies into a process's own temp (flags and ACLs are its own) ────────────

_COPIES = ("import os, shutil\n"
           "t = os.environ['TMPDIR']\n"
           "open('src.txt','w').write('C'); os.makedirs('srcdir/sub', exist_ok=True); open('srcdir/sub/f','w').write('C')\n"
           "shutil.copy2('src.txt', os.path.join(t, 'a.txt'))\n"
           "shutil.copytree('srcdir', os.path.join(t, 'tree'))\n"
           "print('COPIED', open(os.path.join(t, 'tree/sub/f')).read())\n")


@pytest.mark.macos
@MAC
async def test_copy2_copytree_and_cp_p_work_in_a_command_s_own_temp(box):
    """The audit's row (a): `shutil.copy2` and `copytree` call chflags, which a deny of file-write-flags refused (EPERM).
    In a sandboxed command's $TMPDIR they work, and so do `cp -p` and `cp -a`."""
    (box["a"] / "copies.py").write_text(_COPIES)
    got = await _command(box, "a", 9401, f"{sys.executable} copies.py && echo x > s2 && cp -p s2 \"$TMPDIR/p\" && "
                                         "cp -a s2 \"$TMPDIR/q\" && echo CP-OK")
    assert "COPIED C" in got["stdout"] and "CP-OK" in got["stdout"], got
    run_temp.finish(9401)


@pytest.mark.macos
@MAC
async def test_npm_install_with_its_cache_and_temp_in_the_command_s_temp(box):
    import shutil
    npm = shutil.which("npm")
    if npm is None:
        pytest.skip("no npm")
    pkg = box["a"] / "pkg"
    pkg.mkdir()
    (pkg / "package.json").write_text('{"name": "local-pkg-1190", "version": "1.0.0"}')
    (pkg / "index.js").write_text("module.exports = 1;\n")
    (box["a"] / "app").mkdir()
    line = (f'export PATH="{Path(npm).parent}:$PATH" npm_config_cache="$TMPDIR/npm" && cd app && '
            '"$(command -v npm)" init -y >/dev/null && npm install --offline --no-audit --no-fund ../pkg && '
            'cp -p package.json "$TMPDIR/pj" && echo NPM-OK')
    got = await _command(box, "a", 9402, line)
    assert "NPM-OK" in got["stdout"], got
    run_temp.finish(9402)


@pytest.mark.macos
@MAC
def test_run_python_copies_with_copy2_in_its_scratch(box, monkeypatch):
    """The audit's row (c)."""
    monkeypatch.setattr(code_sandbox, "_env_cache", (sys.executable, "test-env"))
    out = asyncio.run(code_sandbox.run_python(_COPIES.replace("os.environ['TMPDIR']", "os.getcwd()"), timeout_s=30))
    assert out.get("ok") and "COPIED C" in out["stdout"], out


@pytest.mark.macos
@MAC
async def test_flags_and_acls_a_run_sets_deep_and_through_a_link_never_block_its_cleanup(box):
    """The audit's row (d), for a run's temp: uchg and a deny-delete ACL on files and folders, deep, and a link it made
    to a file outside (uchg on the link itself). The run's end removes all of it, never following the link out."""
    outside = box["b"] / "outside.txt"
    outside.write_text("OUTSIDE-KEEP")
    line = ('cd "$TMPDIR" && mkdir -p a/b/c && echo x > a/b/c/f && echo y > a/g && '
            f"ln -s '{outside}' a/b/out && /usr/bin/chflags uchg a/b/c/f a/b/c && /usr/bin/chflags -h uchg a/b/out && "
            "/bin/chmod +a 'everyone deny delete,delete_child' a/b && /bin/chmod +a 'everyone deny delete' a/g && "
            'echo SET "$TMPDIR"')
    got = await _command(box, "a", 9403, line)
    assert "SET" in got["stdout"], got                                       # CONTROL: the command set them all
    folder = Path(got["stdout"].split("SET", 1)[1].strip())
    assert (folder / "a" / "b" / "c" / "f").exists()
    run_temp.finish(9403)
    assert not folder.exists(), "the run's temp outlived it"
    assert outside.read_text() == "OUTSIDE-KEEP" and not os.stat(outside).st_flags


def test_the_server_temp_root_must_be_a_folder_of_ours(box, tmp_path, monkeypatch):
    """A link (or a file) at the root's name fails the start; nothing is followed or made there."""
    server_temp._reset_for_tests()
    monkeypatch.setattr(tempfile, "tempdir", str(box["temp"]))
    root = run_temp.server_root()
    import shutil
    shutil.rmtree(root)
    target = tmp_path / "elsewhere"
    target.mkdir()
    root.symlink_to(target)
    with pytest.raises(OSError):
        server_temp.install()
    assert list(target.iterdir()) == [] and tempfile.tempdir == str(box["temp"])


def test_an_inherited_temp_inside_an_area_anchors_the_roots_above_it(box, monkeypatch):
    """A child of the server inherits TMPDIR=<area>: its roots are still the per-user temp folder's, never nested.
    Only a server root's exact name counts (the audit's P3): a folder merely starting with `arslan-s-` doesn't."""
    run_temp._reset_for_tests()
    assert tempfile.gettempdir() == str(box["area"]) and run_temp.user_temp() == box["temp"]
    look_alike = box["temp"] / "arslan-s-mine" / "x"
    look_alike.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(look_alike))
    assert run_temp.user_temp() == look_alike


# ── the cleanup and files with more than one name ────────────────────────────


def _acl(path: Path) -> str:
    return subprocess.run(["/bin/ls", "-led", str(path)], capture_output=True, text=True).stdout.split("\n", 1)[-1]


@pytest.mark.macos
@MAC
async def test_a_run_can_t_hard_link_or_flag_a_file_it_may_not_write(box):
    """The audit's measurement, repeated under the real commands profile: a command in working folder A can't make a
    hard link to, or set a flag on, a file in B (readable, not writable): dropping the flags deny gives no new reach.
    CONTROL: the same steps on a file in its own working folder work."""
    other = box["b"] / "theirs.txt"
    other.write_text("THEIRS")
    (box["a"] / "mine.txt").write_text("MINE")
    got = await _command(box, "a", 9501, f"ln '{other}' \"$TMPDIR/hl\"; echo LN=$?; /usr/bin/chflags uchg '{other}'; "
                                         'echo FL=$?; ln mine.txt "$TMPDIR/hl2"; echo LN2=$?')
    assert "LN=1" in got["stdout"] and "FL=1" in got["stdout"] and "LN2=0" in got["stdout"], got
    assert not os.stat(other).st_flags and os.stat(other).st_nlink == 1
    run_temp.finish(9501)


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("flag_it", [False, True])
async def test_the_cleanup_never_changes_a_file_whose_other_name_is_outside(box, flag_it):
    """The audit's P2: a run hard-links a file of its work folder (mode 0400, an ACL of the user's) into its temp.
    The cleanup unlinks the name in the temp and leaves the work folder's file exactly as it was: mode, flags, ACL,
    bytes. When the run itself flagged it (it may write its work folder), the name in the temp is refused, left and
    logged, and the cleanup still doesn't touch the file."""
    work = box["a"] / "kept.txt"
    work.write_text("WORK-BYTES")
    subprocess.run(["/bin/chmod", "+a", "everyone deny write", str(work)], check=True)
    os.chmod(work, 0o400)
    before = (os.stat(work).st_mode, _acl(work), work.read_bytes())
    line = 'ln kept.txt "$TMPDIR/hl" && echo "$TMPDIR"' + (' && /usr/bin/chflags uchg kept.txt' if flag_it else "")
    got = await _command(box, "a", 9502 + flag_it, line)
    folder = Path(got["stdout"].strip().splitlines()[0])
    assert (folder / "hl").exists(), got                                        # CONTROL: the second name was made
    flags = os.stat(work).st_flags
    run_temp.finish(9502 + flag_it)
    assert (os.stat(work).st_mode, _acl(work), work.read_bytes()) == before
    assert os.stat(work).st_flags == flags                                      # what the run set, untouched
    assert folder.exists() == flag_it                                           # left (and logged) only when refused
    os.chflags(work, 0)
    if flag_it:
        os.unlink(folder / "hl")
        run_temp._remove(folder)


def _two_names_and_one_outside(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A tree with a file of two names in it (one at depth), and a file of the outside with two names in it too."""
    top = tmp_path / "area"
    deep = top / "a" / "b" / "c"
    deep.mkdir(parents=True)
    (deep / "one").write_text("TWO-NAMES")
    os.link(deep / "one", top / "a" / "two")
    outside = tmp_path / "outside.txt"
    outside.write_text("OUT")
    os.chmod(outside, 0o400)
    os.link(outside, deep / "out-link")
    os.link(outside, top / "a" / "out-link-2")          # two names inside, one outside: still never changed
    return top, deep, outside


def test_two_names_inside_are_removed_and_one_outside_isn_t_changed(tmp_path):
    """`_remove_tree` on its own (host side, every platform): the layout without flags or ACLs."""
    from server.services.project_verify import _remove_tree
    top, _deep, outside = _two_names_and_one_outside(tmp_path)
    before = (os.stat(outside).st_mode, outside.read_bytes())
    assert _remove_tree(top) == 0 and not top.exists()
    assert (os.stat(outside).st_mode, outside.read_bytes()) == before and os.stat(outside).st_nlink == 1


@pytest.mark.macos
@MAC
def test_two_names_inside_flagged_and_with_acls_are_removed_and_one_outside_isn_t_changed(tmp_path):
    """The same on macOS with uchg and deny-delete ACLs: the file with both names inside is cleared and removed; the
    outside file keeps its flags, mode, ACL and bytes, and is only unlinked."""
    from server.services.project_verify import _remove_tree
    top, deep, outside = _two_names_and_one_outside(tmp_path)
    subprocess.run(["/bin/chmod", "+a", "everyone deny delete", str(top / "a" / "two")], check=True)
    os.chflags(deep / "one", 0x2)                                                # uchg, on both names
    subprocess.run(["/bin/chmod", "+a", "everyone deny write", str(outside)], check=True)
    before = (os.stat(outside).st_mode, os.stat(outside).st_flags, _acl(outside), outside.read_bytes())
    assert _remove_tree(top) == 0 and not top.exists()
    assert (os.stat(outside).st_mode, os.stat(outside).st_flags, _acl(outside), outside.read_bytes()) == before
    assert os.stat(outside).st_nlink == 1


@pytest.mark.macos
@MAC
def test_run_python_s_scratch_holding_a_flagged_file_is_removed_and_the_tool_answers(box, monkeypatch):
    """The audit's P3: the code run_python ran flags a file in its scratch (and links it twice); the tool still answers,
    and the scratch is gone."""
    monkeypatch.setattr(code_sandbox, "_env_cache", (sys.executable, "test-env"))
    code = ("import os\nopen('f','w').write('x'); os.link('f','g'); os.chflags('f', 0x2)\n"
            "print('FLAGGED', os.getcwd())")
    out = asyncio.run(code_sandbox.run_python(code, timeout_s=30))
    assert out.get("ok") and "FLAGGED" in out["stdout"], out
    scratch = Path(out["stdout"].split("FLAGGED", 1)[1].strip())
    assert not scratch.exists()


# ── the lint ─────────────────────────────────────────────────────────────────

#: Every server `tempfile` call with no `dir=`: each runs only in a process that called `server_temp.install()` (the
#: server, the packaged entry, the maintenance process), so it lands in the server's closed area. A new one fails here:
#: give it `dir=`, or add it after checking where it runs. (file, the call's `prefix=`)
KNOWN_NO_DIR = {
    ("registry/hands_tools.py", "arslan-shortcut-"), ("services/ssh_exec.py", "arslan-sshprobe-"),
    ("services/ssh_exec.py", "arslan-sshrun-"), ("services/video_input.py", "arslan-frames-"),
    ("services/backup.py", "arslan-backup-"), ("services/ssh_keys.py", "arslan-keygen-"),
    ("services/ssh_keys.py", "arslan-ssh-"), ("services/input_formats.py", "arslan-media-"),
    ("services/git_read.py", "arslan-git-view-"),             # #1266: the push card's readers
    ("services/managed_browser.py", "arslan-browser-setup-"), ("services/command_sandbox.py", "arslan-sandbox-probe-"),
    ("services/code_sandbox.py", "arslan-sbx-"), ("services/artifact_validation.py", "arslan-validate-"),
}
#: `gettempdir()` outside run_temp's anchor: where the server's own temp (the area) is meant.
KNOWN_GETTEMPDIR = {"services/upgrade_backup.py", "services/git_changes.py"}
_MAKERS = {"mkdtemp", "mkstemp", "TemporaryDirectory", "NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile"}


def _tempfile_calls(tree: ast.AST):
    """Each call of a `tempfile` function in `tree` and the function's name: `tempfile.x(...)`, a module imported under
    another name (`import tempfile as t`), and a name imported from it (`from tempfile import mkdtemp [as m]`)."""
    modules, names = {"tempfile"}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name == "tempfile"}
        elif isinstance(node, ast.ImportFrom) and node.module == "tempfile":
            names.update({a.asname or a.name: a.name for a in node.names})
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute) and getattr(node.func.value, "id", None) in modules:
            yield node, node.func.attr
        elif isinstance(node.func, ast.Name) and node.func.id in names:
            yield node, names[node.func.id]


def test_the_lint_sees_every_way_of_calling_tempfile():
    """The audit's mutant: `from tempfile import mkdtemp` escaped the lint."""
    tree = ast.parse("import tempfile as t\nfrom tempfile import mkdtemp as m, gettempdir\n"
                     "t.mkstemp()\nm(prefix='x')\ngettempdir()\nimport os\nos.mkdir('y')\n")
    assert sorted(name for _, name in _tempfile_calls(tree)) == ["gettempdir", "mkdtemp", "mkstemp"]


def test_no_server_tempfile_call_without_dir_outside_the_known_list():
    found, gettempdir = set(), set()
    for path in sorted(SERVER.rglob("*.py")):
        name = str(path.relative_to(SERVER))
        for node, called in _tempfile_calls(ast.parse(path.read_text(encoding="utf-8"))):
            if called == "gettempdir":
                gettempdir.add(name)
            if called in _MAKERS and not any(k.arg == "dir" for k in node.keywords):
                prefix = next((k.value.value for k in node.keywords if k.arg == "prefix"
                               and isinstance(k.value, ast.Constant)), None)
                found.add((name, prefix))
    assert ("services/server_temp.py", None) not in found                       # its own mkdtemp has dir=
    assert found == KNOWN_NO_DIR, sorted(found ^ KNOWN_NO_DIR)
    assert gettempdir == {"services/run_temp.py", *KNOWN_GETTEMPDIR}, gettempdir
