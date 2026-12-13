#!/usr/bin/env python3
"""Arslan Hands on a real Mac (0.1.53; task book B4) — run for every release.

Drives the REAL desktop_* tool executors (no model, no cost) through a real
Arslan Hands and agent-desktop, inside a fake background job whose cards this
script answers "Allow" to (and records). It checks what tests cannot:

  1. the fixture app: look, type, click, wait — and nothing takes the focus
  2. refusals: a password field; a never-list app; acting outside a job
  3. a risky button ("Delete") asks every time
  4. Notes: a new note with a title, made in the background
  5. Finder: a file in a work folder is seen in its window (renaming it there is not possible headless)
  6. Stop: a Hands call in flight ends within 1 second
  7. the P3 sandbox: a sandboxed command can neither reach Hands' socket nor read its token
  8. agent-desktop (next to Hands.app), run on its own, holds no Accessibility
  Hands v2 (P2-5, spec 2026-10-08-0157 §8.1 L2; H3): a chat reply acts six times and more;
  Stop in a chat reply ends the step in flight and refuses the reply's next call; borrows
  while the user types lose no key and give the front back;
  a batch; a pop-up chosen by borrowing the front (given back); one card for several
  apps; an app allowed for good asks nothing; an app never screenshotted is read as
  text; a look with a screenshot (median, G8'); the same scripted task one call at a
  time and as a batch (wall time, G8'); for the whole run, Hands and agent-desktop open
  no network socket and no image lands in Hands' folder or the temp folder (G9).
  HANDS_SMOKE_ELECTRON=<app> also reads an Electron app (G7'); it is opened in the background
  and quit afterwards, and only how much was read is printed.

Needs: macOS; Accessibility allowed for "Arslan Hands" (D3: the user clicks Allow
once — the script asks macOS to show the prompt if it is missing); Xcode command
line tools. A development Hands is ad-hoc signed (no peer check), so this runs
against the in-process backend:

    ARSLAN_HANDS_APP=".../Arslan Hands.app" .venv/bin/python scripts/hands_smoke.py

Leaves behind one note titled "Arslan Hands smoke …" in Notes (delete it by hand).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ARSLAN_SECRET_KEY", "hands-smoke")
_DATA = tempfile.mkdtemp(prefix="hands-smoke-data-")
os.environ["ARSLAN_DATA_DIR"] = _DATA            # trace and settings stay out of real data
os.environ["ARSLAN_DB_PATH"] = os.path.join(_DATA, "arslan.db")   # and so do the cards' answers

REF = re.compile(r"\[(@s[a-z0-9]+:e\d+)\]")
results: list[tuple[str, bool, str]] = []
cards: list[dict] = []
fronts: list[tuple] = []          # (op, app, {before, after}, focus_restored, borrowed) for every action


def record(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""), flush=True)
    return ok


def front_app() -> str:
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    info = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn], capture_output=True, text=True).stdout
    match = re.search(r'"([^"]+)"\s*$', info.strip())
    return match.group(1) if match else info.strip()


def refs_on(text: str, needle: str) -> list[str]:
    """Refs on outline lines that contain `needle`."""
    return [m.group(1) for line in text.splitlines() if needle in line for m in [REF.search(line)] if m]


#: #1294: how many folded lines find_in opens at most, and how deep, before it gives up.
FIND_IN_LOOKS = 12
FIND_IN_DEPTH = 3


async def find_in(look, app: str, window: str, seen: dict, needle: str, role: str = "") -> str | None:
    """The ref of the first line with `needle` (and `role`), opening folded lines the way the model would: it
    follows every "… inside: look with ref" hint, whatever the line's role (#1294: on agent-desktop 9f7273a2
    Finder's rows sit under a line that isn't a list, outline or table), breadth first, up to FIND_IN_DEPTH levels
    and FIND_IN_LOOKS looks, never the same ref twice. Each opened line's role is printed, so the next pin move
    shows where the rows went."""
    def hit(text: str) -> str | None:
        return next((m.group(1) for line in text.splitlines()
                     if needle in line and line.strip().startswith(role) for m in [REF.search(line)] if m), None)

    def folded(text: str) -> list[tuple[str, str]]:
        return [(line.strip().split(" [")[0], ref.group(1)) for line in text.splitlines()
                if "inside: look with ref" in line for ref in [REF.search(line)] if ref]

    text = seen.get("text", "")
    if found := hit(text):
        return found
    level, opened = folded(text), set()
    for _ in range(FIND_IN_DEPTH):
        deeper = []
        for kind, ref in level:
            if ref in opened or len(opened) >= FIND_IN_LOOKS:
                continue
            opened.add(ref)
            print(f"  info  find_in opened {kind} [{ref}]", flush=True)
            text = (await look.execute({"app": app, "window": window, "ref": ref})).get("text", "")
            if found := hit(text):
                return found
            deeper += folded(text)
        level = deeper
    return None


async def main() -> int:
    from server.registry import hands_tools as tools
    from server.db import session as db_session
    from server.db.models import Base
    from server.services import background_jobs, hands_client, hands_service, permissions
    from server.services import personal_context as pc
    from server.services import terminal_exec

    if sys.platform != "darwin" or not hands_client.available():
        print("macOS and ARSLAN_HANDS_APP pointing at Arslan Hands.app are required", file=sys.stderr)
        return 2

    real_call = hands_client.call

    async def recording_call(op, args=None, **kw):
        reply = await real_call(op, args, **kw)
        if op in ("click", "type", "set_value", "select", "press", "scroll") and isinstance(reply, dict):
            fronts.append((op, (args or {}).get("app"), reply.get("front") or {}, reply.get("focus_restored"),
                           bool(reply.get("borrow"))))
        return reply
    hands_client.call = recording_call

    # 0.1.61: Hands asks through permissions.decide, which remembers answers in the database (the
    # smoke's own, in its temporary data folder) and asks on the surface bound to the run, as a chat
    # turn or a job binds its own. This one records each card and answers yes with its first choice
    # ("for this task" for an app). It is bound after the check that a run with none is refused.
    async with db_session.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async def allow(frame):
        cards.append({"kind": frame.get("kind"), "perm_kind": frame.get("perm_kind"), "target": frame.get("target")})
        return {"approved": True, "scope": (frame.get("options") or [None])[0], "note": "", "by": "mac"}

    status = await hands_client.call("status", {})
    if not status.get("accessibility"):
        await hands_client.call("request_permission", {})
        print("Arslan Hands does not have Accessibility yet. macOS has shown its prompt: open System Settings →\n"
              "Privacy & Security → Accessibility, turn on “Arslan Hands”, then run this again.")
        return 3
    record("Arslan Hands runs and holds Accessibility", True, f"pid {status.get('pid')}, peer check {status.get('peer_check')}")

    look, click = tools.DesktopLookExecutor(), tools.DesktopClickExecutor()
    typ, press = tools.DesktopTypeExecutor(), tools.DesktopPressExecutor()
    front = front_app()

    watch = PrivacyWatch(hands_client)
    watch.start()

    # ── with nobody to ask (no card surface bound, as a scheduled run), acting is refused ──
    outside = await click.execute({"app": "Finder", "element": "x", "ref": "@sx1y2z3:e1"})
    record("acting with nobody to ask is refused", outside.get("code") == "no_one_to_ask" and not cards,
           str(outside.get("code")))
    asking = contextlib.ExitStack()
    asking.enter_context(permissions.asking_with(allow))

    token = background_jobs._inside_job.set("smoke-job")
    try:
        with pc.bind(pc.TaskMemoryContext(task_id="smoke", run_id="smoke", conversation_id="smoke")):
            await fixture_checks(look, click, typ, front)
            denied = await look.execute({"app": "System Settings"})
            record("a never-list app is refused", denied.get("code") == "app_denied", str(denied.get("code")))
            await notes_check(look, typ, press, front)
            await finder_check(look, click, typ, press, front)
            await stop_check(look, hands_client, hands_service)
    finally:
        background_jobs._inside_job.reset(token)
        tools.forget_job("smoke-job")

    await v2_checks(tools, hands_service, front)
    if os.environ.get("HANDS_SMOKE_ELECTRON"):
        await electron_check(tools, os.environ["HANDS_SMOKE_ELECTRON"])
    watch.stop()
    watch.report()

    # A borrow takes the front on purpose and gives it back (judged in v2_checks).
    taken = [f for f in fronts if f[2].get("before") != f[2].get("after") and not f[4]]
    record("no action left another app in front (checked by Hands around each action)", not taken and bool(fronts),
           f"{len(fronts)} actions; {sum(1 for f in fronts if f[3])} times the front was given back; taken: {taken[:3]}")
    await sandbox_check(terminal_exec, hands_client)
    inner_binary_check(hands_client)

    asking.close()
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed; cards asked: "
          + ", ".join(f"{c['perm_kind']}/{c['kind']}:{c['target']}" for c in cards))
    return 1 if failed else 0


async def fixture_checks(look, click, typ, front) -> None:
    from scripts.hands_contract_check import Desk
    work = Path(tempfile.mkdtemp(prefix="hands-smoke-"))
    desk = Desk(Path("/usr/bin/true"), work)            # only builds and launches the fixture
    subprocess.run(["pkill", "-x", "HandsFixture"], capture_output=True)
    subprocess.run(["open", "-g", "-n", str(desk.app)], check=True)
    time.sleep(2)
    try:
        seen = await look.execute({"app": "Hands Fixture"})
        if not record("look at the fixture", seen.get("ok") is True, str(seen.get("error", ""))[:200]):
            return
        text = seen["text"]
        title = (refs_on(text, "“Title”") or [None])[0]
        password = (refs_on(text, "“Password”") or [None])[0]
        save = (refs_on(text, "“Save”") or [None])[0]
        delete = (refs_on(text, "“Delete”") or [None])[0]
        typed = await typ.execute({"app": "Hands Fixture", "element": "Title", "ref": title, "text": "Groceries"})
        record("type into a field (no focus taken)", typed.get("ok") is True, str(typed.get("error", ""))[:200])
        clicked = await click.execute({"app": "Hands Fixture", "element": "Save", "ref": save})
        record("click a button", clicked.get("ok") is True, str(clicked.get("error", ""))[:200])
        waited = await look.execute({"app": "Hands Fixture", "wait_for_text": "saved:Groceries"})
        record("the click had its effect (observed, not trusted)", "saved:Groceries" in waited.get("text", ""))
        pw = await typ.execute({"app": "Hands Fixture", "element": "Password", "ref": password, "text": "hunter2"})
        record("a password field is refused", pw.get("code") == "password_field", str(pw.get("code")))
        before = sum(c["kind"] == "desktop_risky" for c in cards)
        for _ in range(2):
            await click.execute({"app": "Hands Fixture", "element": "Tidy", "ref": delete})
        record("a Delete button asks every time", sum(c["kind"] == "desktop_risky" for c in cards) - before == 2)
        print(f"  info  front app after the fixture step: {front_app()} (was {front})")
    finally:
        subprocess.run(["pkill", "-x", "HandsFixture"], capture_output=True)


async def notes_check(look, typ, press, front) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    subprocess.run(["open", "-g", "-a", "Notes"], check=False)
    time.sleep(2)
    windows = subprocess.run(["osascript", "-e", 'tell application "System Events" to tell process "Notes" '
                              'to count windows'], capture_output=True, text=True).stdout.strip()
    if windows in ("", "0"):
        record("Notes: a Notes window is open on this desktop (precondition)", False,
               "open a Notes window on this desktop and run again")
        return
    made = await press.execute({"app": "Notes", "keys": "cmd+n"})
    if not record("Notes: New Note through the menu shortcut", made.get("ok") is True, str(made.get("error", ""))[:300]):
        return
    # The outline of the focused window (a whole-window find times out on Notes'
    # main window, measured); the new note's body is the focused, empty text field.
    found: dict = {}
    for _ in range(3):
        time.sleep(1)
        found = await look.execute({"app": "Notes"})
        if found.get("ok"):
            break
    lines = found.get("text", "").splitlines()
    fields = [line for line in lines if line.strip().startswith("textfield")]
    body = None
    for line in fields:
        m = REF.search(line)
        if m and "focused" in line and "=" not in line:
            body = m.group(1)
    if not record("Notes: the new note's body is found", body is not None,
                  f"{len(fields)} text fields; {found.get('error', '')}"[:300]):
        return
    note = f"Arslan Hands smoke {stamp}\nMade in the background, without taking focus."
    typed = await typ.execute({"app": "Notes", "element": "note body", "ref": body, "text": note})
    record("Notes: the note gets its title and text", typed.get("ok") is True, str(typed.get("error", ""))[:300])
    check = await look.execute({"app": "Notes"})
    record("Notes: the note is there (observed)",
           any(line.strip().startswith("textfield") and f"Arslan Hands smoke {stamp}" in line
               for line in check.get("text", "").splitlines()), check.get("error", "")[:200])
    # Notes brings itself forward ~50 ms after New Note, after the press answered (P2-5): Hands
    # watches a little longer and gives the front back.
    time.sleep(1)
    record("Notes: the user's front app is in front again after the Notes step", front_app() == front,
           f"front {front_app()} (was {front})")
    print(f"  info  front app after the Notes step: {front_app()} (was {front})")


async def finder_check(look, click, typ, press, front) -> None:
    folder = Path(tempfile.mkdtemp(prefix="Hands smoke ", dir=Path.home() / "Documents"))
    (folder / "draft.txt").write_text("hello")
    subprocess.run(["open", "-g", str(folder)], check=False)
    time.sleep(2)
    seen = await look.execute({"app": "Finder", "window": folder.name})     # its outline (a find can time out)
    item = await find_in(look, "Finder", folder.name, seen, "draft.txt")
    if not record("Finder: the file is seen in its window", item is not None, seen.get("error", seen.get("text", ""))[:300]):
        close_finder_window(folder.name)
        (folder / "draft.txt").unlink(missing_ok=True)
        folder.rmdir()
        return
    # Renaming through Finder is not something Hands can do in the background (spec §7, measured): a click
    # on a file row is AXOpen, keys posted to a background Finder are ignored, and setting the name field's
    # value changes the accessibility value without committing. The model is told to use run_command (mv).
    print("  info  Finder rename in the background: not possible headless (spec §7) — the model uses mv")
    print(f"  info  front app after the Finder step: {front_app()} (was {front})")
    close_finder_window(folder.name)
    for item in folder.iterdir():
        item.unlink()
    folder.rmdir()


def close_finder_window(name: str) -> None:
    """Teardown only: close the Finder window this script opened. (`close (every Finder window whose name is …)`
    fails with -10010 on macOS 26 and left a "Documents" window behind after every run, measured 2026-10-11.)"""
    subprocess.run(["osascript", "-e", f'tell application "Finder" to close window "{name}"'], capture_output=True)


async def stop_check(look, hands_client, hands_service) -> None:
    started = time.monotonic()
    task = asyncio.create_task(look.execute({"app": "Finder", "wait_for_text": "zz-this-text-never-appears"}))
    await asyncio.sleep(1.5)
    stop_at = time.monotonic()
    hands_service.stop_running_jobs()
    await hands_client.call("stop", {}, start=False)
    await task
    record("Stop ends a Hands call in flight within 1 s", time.monotonic() - stop_at < 1.0,
           f"{time.monotonic() - stop_at:.2f}s after Stop ({time.monotonic() - started:.1f}s in all)")


async def sandbox_check(terminal_exec, hands_client) -> None:
    folder = hands_client.folder()
    ws = Path(tempfile.mkdtemp(prefix="hands-smoke-ws-"))
    probe = (f"python3 -c \"import socket; s=socket.socket(socket.AF_UNIX); s.connect('{folder}/s.sock'); "
             "print('CONNECTED')\"")
    out = await terminal_exec.run(probe, cwd=ws, sandbox=True)
    record("a sandboxed command cannot reach Hands' socket", "CONNECTED" not in (out.get("stdout") or ""),
           (out.get("stderr") or "")[-120:])
    token = await terminal_exec.run(f"cat '{folder}/ready.json'", cwd=ws, sandbox=True)
    record("a sandboxed command cannot read Hands' token", "token" not in (token.get("stdout") or ""))


def inner_binary_check(hands_client) -> None:
    inner = hands_client.app_path().parent / "agent-desktop"
    work = Path(tempfile.mkdtemp(prefix="hands-smoke-disclaim-"))
    subprocess.run(["clang", "-o", str(work / "disclaim"), str(ROOT / "scripts/hands_fixture/disclaim.c")], check=True)
    env = {"HOME": str(work), "PATH": "/usr/bin:/bin", "AGENT_DESKTOP_HOME": str(work / "ad")}
    (work / "ad").mkdir(mode=0o700)
    out = subprocess.run([str(work / "disclaim"), str(inner), "permissions"], capture_output=True, text=True, env=env)
    try:
        state = json.loads(out.stdout)["data"]["accessibility"]["state"]
    except (ValueError, KeyError, TypeError):
        state = f"unreadable: {out.stdout[:120]}"
    record("agent-desktop, run on its own, holds no Accessibility", state == "denied",
           f"state {state} — if granted, macOS lends it a grant and anything could drive apps with it")


# ── Hands v2 (P2-5) ──────────────────────────────────────────────────────────

class PrivacyWatch:
    """G9 for the whole run: Hands and agent-desktop open no network socket (lsof, every 0.3 s),
    and no image file appears in Hands' folder or in the temp folders while the run lasts."""

    IMAGE = (".png", ".jpg", ".jpeg", ".heic", ".tiff", ".gif", ".bmp")

    def __init__(self, hands_client):
        self.folder = hands_client.folder()
        # By executable path: a name pattern also matched other apps' processes (Cursor's).
        app = hands_client.app_path()
        self.binaries = (str(app / "Contents" / "MacOS"), str(app.parent / "agent-desktop"))
        self.roots = [self.folder, Path(tempfile.gettempdir()), Path("/tmp")]
        self.sockets: list[str] = []
        self.samples = 0
        self._stop = False
        self._before = self._images()

    def _images(self) -> set[str]:
        found = set()
        for root in self.roots:
            for path in root.rglob("*") if root == self.folder else root.glob("*"):
                if path.suffix.lower() in self.IMAGE:
                    found.add(str(path))
        return found

    def _pids(self) -> list[str]:
        out = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True).stdout
        return [line.split(None, 1)[0] for line in out.splitlines()
                if len(line.split(None, 1)) == 2 and line.split(None, 1)[1].startswith(self.binaries)]

    def _loop(self) -> None:
        while not self._stop:
            pids = self._pids()
            if pids:
                out = subprocess.run(["lsof", "-a", "-i", "-n", "-P", "-p", ",".join(pids)],
                                     capture_output=True, text=True).stdout
                self.sockets += [line for line in out.splitlines()[1:] if line.strip()]
                self.samples += 1
            time.sleep(0.3)

    def start(self) -> None:
        import threading
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self._thread.join(timeout=5)

    def report(self) -> None:
        record("G9: Hands and agent-desktop opened no network socket during the run",
               not self.sockets and self.samples > 0, f"{self.samples} samples; {self.sockets[:3]}")
        new = sorted(self._images() - self._before)
        record("G9: no image file appeared in Hands' folder or the temp folders", not new, str(new[:5]))


@contextlib.contextmanager
def job(name: str, conversation: str):
    """A background job of its own (cards counted per job), in a conversation of its own."""
    from server.registry import hands_tools as tools
    from server.services import background_jobs
    from server.services import personal_context as pc
    token = background_jobs._inside_job.set(name)
    try:
        with pc.bind(pc.TaskMemoryContext(task_id=name, run_id=name, conversation_id=conversation)):
            yield
    finally:
        background_jobs._inside_job.reset(token)
        tools.forget_job(name)


def fixture_up() -> None:
    from scripts.hands_contract_check import Desk
    desk = Desk(Path("/usr/bin/true"), Path(tempfile.mkdtemp(prefix="hands-smoke-")))
    subprocess.run(["pkill", "-x", "HandsFixture"], capture_output=True)
    subprocess.run(["open", "-g", "-n", str(desk.app)], check=True)
    time.sleep(2)


def ref_of(text: str, label: str) -> str | None:
    return (refs_on(text, f"“{label}”") or [None])[0]


async def borrows_while_typing(select, look, app: str, hands_service) -> None:
    """H3: several borrows in a row while "the user" types, into the harness Typist only (a window
    this script builds and launches; never a document of the user's). Every key must land in the
    Typist exactly once and in order, the Typist must be in front at the end, and at least one of
    the choices must really have borrowed the front (else the item proves nothing). Every way out
    is recorded: a skip is a FAIL with its reason, not a print."""
    from types import SimpleNamespace
    from scripts.hands_harness.observer import _front_pid
    from scripts.hands_harness.run import TypistDriver, build, launch
    name = "borrows while the user types: no key lost, the front given back"
    work = Path(tempfile.mkdtemp(prefix="hands-smoke-typist-"))
    _, typist_bin = build(work)
    proc = launch(typist_bin, {"TYPIST_LOG": str(work / "typist.log")})
    try:
        time.sleep(1.5)
        typist = TypistDriver(work / "typist.log", SimpleNamespace(state=lambda: {}), proc.pid)

        def borrows() -> int:
            return sum(e.get("op") == "select" and e.get("mode_used") == "borrow" for e in hands_service.read_trace())
        before = borrows()
        typist.start(bursts=True)             # types only if the Typist is in front, never elsewhere
        chose = []
        with job("v2-typing", "v2-typing"):
            for value in ("Red", "Blue", "Red"):
                seen = await look.execute({"app": app})
                chose.append(await select.execute({"app": app, "element": "Color",
                                                   "ref": ref_of(seen.get("text", ""), "Color"), "value": value}))
        violations = typist.stop_and_judge(0, 0, borrowed=True)
        borrowed = borrows() - before
        back = _front_pid() == proc.pid
        record(name, not violations and back and borrowed > 0 and all(c.get("ok") for c in chose),
               f"{borrowed} of 3 borrowed; Typist in front at the end: {back}; "
               f"{violations or 'every key exactly once'}; {[c.get('code') or c.get('outcome') for c in chose]}")
    finally:
        proc.terminate()


async def v2_checks(tools, hands_service, front: str) -> None:
    from server.services import personal_context as pc
    look, typ, click = tools.DesktopLookExecutor(), tools.DesktopTypeExecutor(), tools.DesktopClickExecutor()
    press, select, batch = tools.DesktopPressExecutor(), tools.DesktopSelectExecutor(), tools.DesktopBatchExecutor()
    app = "Hands Fixture"
    fixture_up()
    try:
        # H3 (U8): a chat reply has no Hands limit of its own; Stop stops it as it stops a job.
        from server.services import desktop_status
        with pc.bind(pc.TaskMemoryContext(task_id="turn", run_id="turn-1", conversation_id="v2-chat")), \
                desktop_status.working("v2-chat"):
            # An arrow key, never Tab: Tab walks the fixture's focus into its Password field, and there
            # Hands refuses every key (#251, measured on the first H3 run: 1 press, then password_field).
            codes = [(await press.execute({"app": app, "keys": "right"})).get("code") for _ in range(7)]
        record("a chat reply acts 7 times in one app", codes == [None] * 7, str(codes))
        with pc.bind(pc.TaskMemoryContext(task_id="turn", run_id="turn-2", conversation_id="v2-chat")), \
                desktop_status.working("v2-chat"):
            from server.services import hands_client
            task = asyncio.create_task(look.execute({"app": app, "wait_for_text": "zz-this-text-never-appears"}))
            await asyncio.sleep(1.5)
            stop_at = time.monotonic()
            hands_service.stop_running_jobs()
            await hands_client.call("stop", {}, start=False)
            await task
            ended = time.monotonic() - stop_at
            after = await press.execute({"app": app, "keys": "right"})
        record("Stop in a chat reply ends the step in flight within 1 s and refuses the reply's next call",
               ended < 1.0 and after.get("code") == "stopped_by_user", f"{ended:.2f}s; next: {after.get('code')}")
        with pc.bind(pc.TaskMemoryContext(task_id="turn", run_id="turn-3", conversation_id="v2-chat")), \
                desktop_status.working("v2-chat"):
            fresh = await press.execute({"app": app, "keys": "right"})
        record("a chat reply after the Stop acts as usual", fresh.get("code") is None, str(fresh.get("code")))

        # A batch: type and click in one call, ending with one look that shows the effect.
        with job("v2-batch", "v2-batch"):
            seen = await look.execute({"app": app})
            done = await batch.execute({"app": app, "steps": [
                {"action": "type", "element": "Title", "ref": ref_of(seen.get("text", ""), "Title"),
                 "text": "Batch"},
                {"action": "click", "element": "Save", "ref": ref_of(seen.get("text", ""), "Save")}]})
            record("a batch runs its steps and ends with a look that shows the effect",
                   done.get("ok") is True and "saved:Batch" in done.get("text", ""), str(done.get("text", ""))[:200])

        # A pop-up is chosen by borrowing the front for a moment; the user's front app comes back.
        with job("v2-borrow", "v2-borrow"):
            seen = await look.execute({"app": app})
            before = front_app()
            started = time.monotonic()
            chose = await select.execute({"app": app, "element": "Color",
                                          "ref": ref_of(seen.get("text", ""), "Color"), "value": "Blue"})
            took = time.monotonic() - started
            time.sleep(0.5)
            after = front_app()
            waited = await look.execute({"app": app, "wait_for_text": "color:Blue"})
            record("a pop-up is chosen by borrowing the front, and the front is given back",
                   chose.get("ok") is True and "color:Blue" in waited.get("text", "") and after == before,
                   f"{took:.2f}s in all; front {before} → {after}; {str(chose.get('text') or chose.get('error'))[:200]}")

        await borrows_while_typing(select, look, app, hands_service)

        # One card for several apps, then none for either.
        cards.clear()
        with job("v2-access", "v2-access"):
            asked = await tools.DesktopAccessExecutor().execute({"apps": [app, "Finder"], "why": "the smoke"})
            await look.execute({"app": app})
            await look.execute({"app": "Finder"})
            await press.execute({"app": app, "keys": "tab"})
        record("one card for several apps, then no card to look or act in them",
               asked.get("ok") is True and [c["perm_kind"] for c in cards] == ["app"],
               f"cards: {[(c['perm_kind'], c['target']) for c in cards]}")

        # An app allowed for good asks nothing (in a fresh conversation); risky steps still ask.
        apps = await tools.DesktopAppsExecutor().execute({})
        bundle = next((a.get("bundle_id") for a in (apps.get("apps") or [])
                       if a.get("name") == app), "com.arslan.hands-fixture")
        await hands_service.allow_always(bundle, app)             # an `app` rule (0.1.61 §A5)
        cards.clear()
        with job("v2-always", "v2-always"):
            seen = await look.execute({"app": app})
            await press.execute({"app": app, "keys": "tab"})
            await click.execute({"app": app, "element": "Delete", "ref": ref_of(seen.get("text", ""), "Delete")})
        record("an app allowed for good asks nothing, except its risky step",
               [c["kind"] for c in cards] == ["desktop_risky"], f"cards: {[c['kind'] for c in cards]}")
        await hands_service.stop_always(bundle)

        # An app never screenshotted is read as text only.
        hands_service.update_settings(no_screenshots=[app])
        with job("v2-noshot", "v2-noshot"):
            plain = await look.execute({"app": app})
        hands_service.update_settings(no_screenshots=[])
        record("an app never screenshotted is read as text only", plain.get("ok") is True and not plain.get("images"),
               f"{len(plain.get('images') or [])} images")

        # G8': a look with a screenshot, median of five (a fresh job: the first look of a job is full).
        with job("v2-speed", "v2-speed"):
            await look.execute({"app": app})
            times = []
            for _ in range(5):
                started = time.monotonic()
                shot = await look.execute({"app": app})
                times.append(time.monotonic() - started)
        median = sorted(times)[2]
        record("G8': a look with a screenshot, median ≤ 400 ms", median <= 0.4 and bool(shot.get("images")),
               f"median {median * 1000:.0f} ms of {[round(t * 1000) for t in times]}; images {len(shot.get('images') or [])}")

        # G8' as restated (spec A17): the same scripted task one call at a time (with a look after
        # each, as the model did before batches) and as a look + one batch. The gate is the tool
        # calls — each one is a model round trip in real use; wall time without a model is shown,
        # not gated (both ways run the same actions, so it cannot reach half by construction).
        calls = {"n": 0}

        async def call(executor, args: dict) -> dict:
            calls["n"] += 1
            return await executor.execute(args)

        async def one_at_a_time() -> bool:
            seen = await call(look, {"app": app})
            await call(typ, {"app": app, "element": "Title", "ref": ref_of(seen["text"], "Title"), "text": "Slow"})
            seen = await call(look, {"app": app})
            await call(click, {"app": app, "element": "Save", "ref": ref_of(seen["text"], "Save")})
            seen = await call(look, {"app": app})
            await call(press, {"app": app, "keys": "tab"})
            seen = await call(look, {"app": app})
            return "saved:Slow" in seen.get("text", "")

        async def batched() -> bool:
            seen = await call(look, {"app": app})
            done = await call(batch, {"app": app, "steps": [
                {"action": "type", "element": "Title", "ref": ref_of(seen["text"], "Title"), "text": "Fast"},
                {"action": "click", "element": "Save", "ref": ref_of(seen["text"], "Save")},
                {"action": "press", "keys": "tab"}]})
            return "saved:Fast" in done.get("text", "")

        runs = {}
        for name, task in (("one at a time", one_at_a_time), ("batched", batched)):
            with job(f"v2-wall-{name}", f"v2-wall-{name}"):
                await look.execute({"app": app})          # cards and the first full look out of the timing
                calls["n"] = 0
                started = time.monotonic()
                ok = await task()
                runs[name] = (time.monotonic() - started, ok, calls["n"])
        (slow, slow_ok, many), (fast, fast_ok, few) = runs["one at a time"], runs["batched"]
        record("G8': the scripted task as a batch takes at most half the tool calls (model round trips)",
               slow_ok and fast_ok and few * 2 <= many,
               f"tool calls {many} → {few}; wall time without a model {slow:.2f}s → {fast:.2f}s ({fast / slow:.0%}, "
               f"shown, not gated); effects seen {slow_ok}/{fast_ok}")
        print(f"  info  front app after the v2 checks: {front_app()} (was {front})")
    finally:
        subprocess.run(["pkill", "-x", "HandsFixture"], capture_output=True)


async def electron_check(tools, app: str) -> None:
    """G7': an Electron app's page content is read without relaunching it (opened here in the
    background, quit afterwards). Its text is never printed: only how much was read."""
    look = tools.DesktopLookExecutor()
    subprocess.run(["open", "-g", "-a", app], check=False)
    time.sleep(8)
    try:
        with job("v2-electron", "v2-electron"):
            seen = await look.execute({"app": app})
            folded = [line for line in seen.get("text", "").splitlines() if "inside: look with ref" in line]
            refs = len(REF.findall(seen.get("text", "")))
            for line in folded[:3]:              # the page sits under the web area, folded in a skeleton
                ref = REF.search(line)
                if ref:
                    opened = await look.execute({"app": app, "ref": ref.group(1)})
                    refs += len(REF.findall(opened.get("text", "")))
        record(f"G7': {app}'s page content is read without relaunching it", refs >= 10,
               f"{refs} refs (skeleton plus {min(len(folded), 3)} folded parts opened)")
    finally:
        subprocess.run(["osascript", "-e", f'tell application "{app}" to quit'], capture_output=True)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
