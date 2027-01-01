#!/usr/bin/env python3
"""Assert that a built .app behaves like a FIRST install (S4.3-a §6).

    packaging/fresh_install_check.py path/to/Arslan.app

WHY THIS EXISTS: a developer never sees a first install. Their database is
always full, their ~/.arslan always has a key, their shell always exports
ARSLAN_DATA_DIR. Every "it works on my machine" bug in a desktop app lives in
that gap. So this runs the real bundle against a HOME that has never seen
Arslan, and asserts on what a stranger would actually get.

The assertions are deliberately two-sided. "Zero chats" alone is satisfied by
an app that created no database at all, so each emptiness check is paired with
an existence check: the table must BE there and be empty. Same for the data
directory — it must exist in the right place AND not exist inside the bundle.

Exits non-zero with a named reason. Prints every failure, not just the first:
one broken assumption usually breaks several, and finding them one build at a
time is the expensive way.

NOT COVERED HERE, and deliberately named rather than quietly skipped:

  * HTML5 drag-and-drop really reaching the page. wry intercepts NSDragging, so
    this is a genuine packaged-only fact — but observing it needs a real window
    with a real drag. This script launches the native executable but probes
    its backend; it does not drive window interactions.
    tests/test_shell_window_config.py pins the source call that
    disables the interception; that proves a line is in git, not that a drag
    arrives. UNVERIFIED at the artifact level.

  * The window actually moving when dragged. Same reason, plus a second one
    found by measuring: the fallback idea — look for the start-dragging grant
    inside the shipped binary — does not work. Tauri stores capability
    identifiers in some form that is not plaintext (zero hits on the v0.1.11
    binary for six spellings and for a generic `core:<x>:<y>` pattern), so the
    check would fail on a binary that grants it. A control string is what
    exposed that: it was absent too, which means the probe could not tell "not
    granted" from "not stored this way". UNVERIFIED at the artifact level; the
    source pin in tests/test_shell_window_config.py is all there is.

Both need a GUI session driving the packaged app. Worth doing; not doable from
a script that only probes the backend, and pretending otherwise would put two
green lines next to two unchecked claims.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import base64
import hashlib
import http.client
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
# The shell also logs its system proxy URL, often another 127.0.0.1 port.
# Match the actual server's startup line, not the first loopback URL in logs.
PORT_RE = re.compile(
    r"^(?:\[sidecar\] )?INFO:\s+Uvicorn running on http://127\.0\.0\.1:(\d+) "
    r"\(Press CTRL\+C to quit\)\s*$", re.MULTILINE,
)
BOOT_TIMEOUT = 120


def _latest_schema_version() -> str:
    """Read the head migration from the source of truth, not a literal.

    Hardcoding "0036" here would make this check pass forever after the next
    migration is added — the exact failure the assertion is meant to catch.
    """
    sys.path.insert(0, str(REPO))
    from server.db.migrations.runner import head

    return head()




class Checks:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passes: list[str] = []

    def ok(self, cond: bool, label: str, detail: str = "") -> bool:
        if cond:
            self.passes.append(label)
        else:
            self.failures.append(f"{label}{': ' + detail if detail else ''}")
        return cond

    def report(self) -> int:
        for p in self.passes:
            print(f"  PASS  {p}")
        for f in self.failures:
            print(f"  FAIL  {f}", file=sys.stderr)
        print(f"\n{len(self.passes)} passed, {len(self.failures)} failed")
        return 1 if self.failures else 0


def _check_empty_user_storage(conn, c: Checks) -> None:
    objects = dict(conn.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view')"))
    # Memory v1 (user_facts, learnings, their legacy_ tables, memory_legacy_map) is dropped by migration 0104.
    for name in ("user_facts", "learnings", "legacy_user_facts", "legacy_learnings", "memory_legacy_map"):
        c.ok(name not in objects, f"memory v1 {name} is absent")
    for name in ("arslan_messages", "arslan_summaries", "conversation_events", "runs",
                 "memory_entries", "memory_revisions", "memory_sources", "notes", "knowledge_chunks",
                 "materials", "project_materials"):
        if not c.ok(objects.get(name) == "table", f"{name} table exists"):
            continue
        count = conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0]  # noqa: S608
        c.ok(count == 0, f"{name} contains no user data", f"{name} has {count} rows on a fresh install")


def check_bundle_contents(app: pathlib.Path, c: Checks) -> None:
    """What ships inside the .app. Cheap, and independent of running it."""
    dbs = [p for p in app.rglob("*") if p.suffix in (".db", ".sqlite", ".sqlite3")]
    c.ok(
        not dbs,
        "the bundle carries no database",
        f"found {[str(p.relative_to(app)) for p in dbs]} — that would be somebody "
        "else's data, and would shadow the user's own",
    )

    secretish = [
        p
        for p in app.rglob("*")
        if p.name in (".env", "api_token", "secret_key", "crypto_salt")
        or p.suffix in (".p12", ".p8")
    ]
    c.ok(not secretish, "the bundle carries no secrets",
         f"found {[str(p.relative_to(app)) for p in secretish]}")

    sidecar = app / "Contents/Resources/sidecar/arslan-server"
    c.ok(sidecar.is_file() and os.access(sidecar, os.X_OK),
         "the sidecar is present and executable", str(sidecar))

    runtime = sidecar.parent / "python_runtime" / "bin" / "python3"
    if c.ok(runtime.is_file() and os.access(runtime, os.X_OK),
            "the standalone compute runtime ships inside the app", str(runtime)):
        with tempfile.TemporaryDirectory(prefix="arslan-packaged-compute-") as temp:
            try:
                probe = subprocess.run(
                    [str(runtime), "-I", "-c",
                     "import sys,pathlib,numpy,pandas,matplotlib; matplotlib.use('Agg'); "
                     "import matplotlib.pyplot as p; "
                     "assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve(); "
                     "assert pandas.Series([1,2,3]).sum() == 6; "
                     "p.plot([1,2]); p.savefig('chart.png'); "
                     "assert pathlib.Path('chart.png').stat().st_size > 100",
                     str(runtime.parent.parent)],
                    cwd=temp, env={"PATH": "/usr/bin:/bin", "HOME": temp,
                                   "MPLCONFIGDIR": temp},
                    capture_output=True, text=True, timeout=60,
                )
                c.ok(probe.returncode == 0, "packaged compute works without host Python or pip",
                     probe.stderr[-2000:])
            except (OSError, subprocess.TimeoutExpired) as exc:
                c.ok(False, "packaged compute works without host Python or pip", str(exc))
            try:
                probe = subprocess.run(
                    [str(sidecar), "--compute-selftest"], cwd=temp,
                    env={"PATH": "/usr/bin:/bin", "HOME": temp, "ARSLAN_SECRET_KEY_FILE": ""},
                    capture_output=True, text=True, timeout=90,
                )
                c.ok(probe.returncode == 0 and '"compute_selftest": "passed"' in probe.stdout,
                     "frozen service sandbox denies host access and preserves CSV/PNG artifacts",
                     (probe.stdout + probe.stderr)[-2000:])
            except (OSError, subprocess.TimeoutExpired) as exc:
                c.ok(False, "frozen service sandbox denies host access and preserves CSV/PNG artifacts", str(exc))

    check_hands_bundle(app, c)

    # NO ASSERTION ON THE WINDOW-DRAGGING GRANT, and the reason is measured
    # rather than assumed. The obvious artifact-level check is to look for
    # "core:window:allow-start-dragging" in Contents/MacOS/Arslan. Measured on
    # the shipped v0.1.11 binary: zero hits — and zero for every other form
    # (allow-start-dragging, start_dragging, startDragging, remote-ui-drag,
    # window:allow) and for a generic `core:<x>:<y>` pattern. Tauri does not
    # store capability identifiers as plaintext, so such a check would report
    # "not granted" for a binary that grants it perfectly well.
    #
    # A control string was in the first draft and is what caught this: it came
    # back absent too, which meant the probe could not tell "not granted" from
    # "not stored this way". A check that cannot fail for the right reason is
    # worse than no check, so this one is not shipped. See the module docstring.


BRIDGE_ID = "com.arslan.desktop.bridge"
CAT_ID = "com.arslan.desktop.cat"
BRIDGE_CONTAINER = "iCloud.dev.aralem.arslan"   # docs/specs/mobile-bridge-protocol.md §2


def _codesign_info(path: pathlib.Path) -> dict[str, str]:
    """`codesign -dv` fields (Identifier, TeamIdentifier, Authority, flags…); {} if unsigned."""
    out = subprocess.run(["codesign", "-dv", "--verbose=4", str(path)], capture_output=True, text=True)
    info: dict[str, str] = {}
    for line in out.stderr.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            info.setdefault(key.strip(), value.strip())
    for line in out.stderr.splitlines():
        # "CodeDirectory v=20500 size=… flags=0x10000(runtime) …" — not the later
        # "Executable Segment flags=0x1" line.
        if line.startswith("CodeDirectory ") and "flags=" in line:
            info["flags"] = line.split("flags=", 1)[1].split()[0]
    return info if out.returncode == 0 else {}


AUDIO_INPUT_ENTITLEMENT = "com.apple.security.device.audio-input"
DISABLE_LIB_VALIDATION_ENTITLEMENT = "com.apple.security.cs.disable-library-validation"


def _parse_codesign_text_entitlements(text: str) -> dict[str, object]:
    """Parse macOS `codesign -d --entitlements -` indented `[Dict]` output."""
    lines = [(len(ln) - len(ln.lstrip("\t")), ln.strip()) for ln in text.splitlines() if ln.strip()]
    if not lines or lines[0][1] != "[Dict]":
        return {}

    def parse_value(idx: int) -> tuple[object, int]:
        indent, tag = lines[idx]
        if tag.startswith("[Bool] "):
            val = tag[len("[Bool] "):].strip().lower()
            return (True if val == "true" else False if val == "false" else val), idx + 1
        if tag.startswith("[String] "):
            return tag[len("[String] "):], idx + 1
        if tag.startswith("[Int] "):
            raw = tag[len("[Int] "):].strip()
            try:
                return int(raw), idx + 1
            except ValueError:
                return raw, idx + 1
        if tag == "[Array]":
            items: list[object] = []
            idx += 1
            while idx < len(lines) and lines[idx][0] > indent:
                item, idx = parse_value(idx)
                items.append(item)
            return items, idx
        if tag == "[Dict]":
            return parse_dict(idx)
        return tag, idx + 1

    def parse_dict(idx: int) -> tuple[dict[str, object], int]:
        indent = lines[idx][0]
        result: dict[str, object] = {}
        idx += 1
        while idx < len(lines) and lines[idx][0] > indent:
            key_indent, line = lines[idx]
            if not line.startswith("[Key] "):
                idx += 1
                continue
            key = line[len("[Key] "):]
            idx += 1
            if idx < len(lines) and lines[idx][0] == key_indent and lines[idx][1] == "[Value]":
                idx += 1
                if idx < len(lines) and lines[idx][0] > key_indent:
                    val, idx = parse_value(idx)
                    result[key] = val
        return result, idx

    parsed, _ = parse_dict(0)
    return parsed


def _parse_codesign_entitlements(raw: bytes) -> dict[str, object]:
    """Parse entitlements from XML plist or `[Dict]` text output; {} if empty/unreadable."""
    if not raw or not raw.strip():
        return {}
    xml_start = raw.find(b"<?xml")
    if xml_start == -1:
        xml_start = raw.find(b"<plist")
    if xml_start != -1:
        try:
            loaded = plistlib.loads(raw[xml_start:])
            return loaded if isinstance(loaded, dict) else {}
        except Exception:  # noqa: BLE001 — unreadable blob reported as empty
            return {}
    return _parse_codesign_text_entitlements(raw.decode("utf-8", errors="replace"))


def _codesign_entitlements(path: pathlib.Path) -> dict[str, object]:
    """Read embedded entitlements via `codesign -d --entitlements -` (XML or `[Dict]`)."""
    for args in (
        ["codesign", "-d", "--entitlements", "-", "--xml", str(path)],
        ["codesign", "-d", "--entitlements", "-", str(path)],
    ):
        out = subprocess.run(args, capture_output=True)
        if out.returncode == 0 and out.stdout.strip():
            parsed = _parse_codesign_entitlements(out.stdout)
            if parsed:
                return parsed
    return {}


def check_audio_entitlements(app: pathlib.Path, c: Checks) -> None:
    """Hardened Runtime blocks microphone access unless the app and both voice
    helpers carry `com.apple.security.device.audio-input = true`. None of the
    three may inherit the sidecar's `disable-library-validation` exemption."""
    targets = [
        ("Arslan.app", app),
        ("arslan-voice", app / "Contents/Resources/listen/arslan-voice"),
        ("arslan-listen", app / "Contents/Resources/listen/arslan-listen"),
    ]
    for label, target in targets:
        if not c.ok(target.exists(), f"{label} ships inside the app", str(target)):
            continue
        ents = _codesign_entitlements(target)
        c.ok(
            ents.get(AUDIO_INPUT_ENTITLEMENT) is True,
            f"{label} carries {AUDIO_INPUT_ENTITLEMENT} = true",
            f"entitlements were {ents!r}",
        )
        c.ok(
            DISABLE_LIB_VALIDATION_ENTITLEMENT not in ents,
            f"{label} does not carry {DISABLE_LIB_VALIDATION_ENTITLEMENT}",
            f"entitlements were {ents!r}",
        )


def check_notices(app: pathlib.Path, c: Checks) -> None:
    """A5 (0.1.63): the third-party notices and Arslan's own licence ship inside the app, the same files as in
    the repository (tauri.conf.json's bundle resources put them there)."""
    root = pathlib.Path(__file__).resolve().parents[1]
    for name in ("THIRD_PARTY_NOTICES.md", "LICENSE"):
        shipped = app / "Contents/Resources" / name
        c.ok(shipped.is_file() and shipped.read_bytes() == (root / name).read_bytes(),
             f"{name} ships inside the app, as in the repository", str(shipped))


def check_bridge(app: pathlib.Path, c: Checks) -> None:
    """Arslan Bridge, the iPhone companion helper (docs/specs/mobile-bridge-protocol.md §6):
    present at Contents/Helpers, its own bundle id and the app's version, runs inside the
    shipped bundle, and — when the app is signed — signed by the same team with hardened
    runtime, the nested signature intact after Tauri's own signing pass."""
    import plistlib
    bridge = app / "Contents/Helpers/ArslanBridge.app"
    binary = bridge / "Contents/MacOS/ArslanBridge"
    if not c.ok(binary.is_file() and os.access(binary, os.X_OK), "Arslan Bridge ships at Contents/Helpers",
                str(binary)):
        return
    info = plistlib.loads((bridge / "Contents/Info.plist").read_bytes())
    app_info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    c.ok(info.get("CFBundleIdentifier") == BRIDGE_ID, "Arslan Bridge has its own bundle id",
         str(info.get("CFBundleIdentifier")))
    c.ok(info.get("CFBundleShortVersionString") == app_info.get("CFBundleShortVersionString"),
         "Arslan Bridge carries the app's version",
         f"{info.get('CFBundleShortVersionString')} vs {app_info.get('CFBundleShortVersionString')}")
    try:
        probe = subprocess.run([str(binary), "--selftest"], capture_output=True, text=True, timeout=30,
                               env={"PATH": "/usr/bin:/bin"})
        c.ok(probe.returncode == 0 and '"bridge_selftest": "passed"' in probe.stdout,
             "Arslan Bridge runs from the shipped bundle (CryptoKit self-test)", (probe.stdout + probe.stderr)[-500:])
    except (OSError, subprocess.TimeoutExpired) as exc:
        c.ok(False, "Arslan Bridge runs from the shipped bundle (CryptoKit self-test)", str(exc))
    outer = _codesign_info(app)
    if "Developer ID Application" not in outer.get("Authority", ""):
        print("  NOTE  the app is not Developer ID signed; Bridge signature checks skipped")
        return
    nested = _codesign_info(bridge)
    verify = subprocess.run(["codesign", "--verify", "--strict", "--deep", str(bridge)], capture_output=True, text=True)
    c.ok(verify.returncode == 0, "Arslan Bridge's signature verifies (strict)", verify.stderr[-500:])
    c.ok(nested.get("Identifier") == BRIDGE_ID, "Arslan Bridge is signed under its own identifier",
         str(nested.get("Identifier")))
    c.ok(bool(nested.get("TeamIdentifier")) and nested.get("TeamIdentifier") == outer.get("TeamIdentifier"),
         "Arslan Bridge is signed by the app's team", f"{nested.get('TeamIdentifier')} vs {outer.get('TeamIdentifier')}")
    c.ok("runtime" in nested.get("flags", ""), "Arslan Bridge has hardened runtime", str(nested.get("flags")))
    # iCloud + Push need the embedded Developer ID profile and the matching entitlements
    # on the SHIPPED signature. Tauri re-signs nested apps after build_bridge.sh signed
    # this one, so this is checked on what actually shipped, not on what we signed.
    ents = subprocess.run(["codesign", "-d", "--entitlements", ":-", str(bridge)], capture_output=True)
    try:
        shipped = plistlib.loads(ents.stdout) if ents.stdout.strip() else {}
    except Exception:  # noqa: BLE001 — an unreadable blob is reported, not raised
        shipped = {}
    if (bridge / "Contents/embedded.provisionprofile").is_file():
        team = nested.get("TeamIdentifier", "")
        c.ok(shipped.get("com.apple.application-identifier") == f"{team}.{BRIDGE_ID}"
             and BRIDGE_CONTAINER in (shipped.get("com.apple.developer.icloud-container-identifiers") or [])
             and "CloudKit" in (shipped.get("com.apple.developer.icloud-services") or [])
             and shipped.get("com.apple.developer.aps-environment") == "production",
             "Arslan Bridge ships with its iCloud (CloudKit) and Push entitlements", str(shipped)[:400])
    else:
        print("  NOTE  Arslan Bridge has no provisioning profile; iCloud entitlements not expected")


def check_cat(app: pathlib.Path, c: Checks) -> None:
    """The desktop cat (desktop/cat) at Contents/Helpers: its own bundle id, the app's version, its page in the bundle,
    and, when the app is signed, signed by the same team with hardened runtime."""
    cat = app / "Contents/Helpers/ArslanCat.app"
    binary = cat / "Contents/MacOS/Comma"
    if not c.ok(binary.is_file() and os.access(binary, os.X_OK), "the desktop cat ships at Contents/Helpers", str(binary)):
        return
    info = plistlib.loads((cat / "Contents/Info.plist").read_bytes())
    app_info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    c.ok(info.get("CFBundleIdentifier") == CAT_ID, "the desktop cat has its own bundle id", str(info.get("CFBundleIdentifier")))
    c.ok(info.get("CFBundleShortVersionString") == app_info.get("CFBundleShortVersionString"),
         "the desktop cat carries the app's version", str(info.get("CFBundleShortVersionString")))
    probe = subprocess.run([str(binary), "--selftest"], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    c.ok(probe.returncode == 0 and probe.stdout.strip() == "ok", "the desktop cat's page is in the bundle and parses",
         (probe.stdout + probe.stderr)[-500:])
    outer = _codesign_info(app)
    if "Developer ID Application" not in outer.get("Authority", ""):
        print("  NOTE  the app is not Developer ID signed; the desktop cat's signature checks skipped")
        return
    nested = _codesign_info(cat)
    verify = subprocess.run(["codesign", "--verify", "--strict", "--deep", str(cat)], capture_output=True, text=True)
    c.ok(verify.returncode == 0, "the desktop cat's signature verifies (strict)", verify.stderr[-500:])
    c.ok(bool(nested.get("TeamIdentifier")) and nested.get("TeamIdentifier") == outer.get("TeamIdentifier"),
         "the desktop cat is signed by the app's team", f"{nested.get('TeamIdentifier')} vs {outer.get('TeamIdentifier')}")
    c.ok("runtime" in nested.get("flags", ""), "the desktop cat has hardened runtime", str(nested.get("flags")))


def check_hands_bundle(app: pathlib.Path, c: Checks) -> None:
    """0.1.53 Arslan Hands: the helper that alone holds Accessibility. Its own
    bundle id (macOS grants the permission to IT, never to Arslan.app), the same
    Team ID as the app (its peer check trusts only arslan-server signed by its
    own team), and agent-desktop signed under its own identifier with the
    recorded sha256."""
    hands = app / "Contents/Resources/hands/Arslan Hands.app"
    if not c.ok((hands / "Contents/Info.plist").is_file(), "Arslan Hands ships inside the app", str(hands)):
        return
    with (hands / "Contents/Info.plist").open("rb") as f:
        info = plistlib.load(f)
    c.ok(info.get("CFBundleIdentifier") == "com.arslan.desktop.hands", "Arslan Hands has its own bundle id",
         str(info.get("CFBundleIdentifier")))
    c.ok(info.get("LSUIElement") is True, "Arslan Hands has no Dock icon")
    helper, inner = hands / "Contents/MacOS/arslan-hands", hands.parent / "agent-desktop"
    c.ok(not (hands / "Contents/MacOS/agent-desktop").exists(),
         "agent-desktop is NOT inside Arslan Hands.app (there it would borrow the app's grant)")
    c.ok(helper.is_file() and os.access(helper, os.X_OK) and inner.is_file() and os.access(inner, os.X_OK),
         "the helper and agent-desktop are executable")
    verify = subprocess.run(["codesign", "--verify", "--strict", "--deep", str(hands)], capture_output=True, text=True)
    c.ok(verify.returncode == 0, "Arslan Hands' signature verifies", verify.stderr[-500:])
    app_team, hands_team = _codesign_info(app).get("TeamIdentifier"), _codesign_info(hands).get("TeamIdentifier")
    c.ok(hands_team not in (None, "not set") and hands_team == app_team,
         "Arslan Hands is signed by the app's team", f"app {app_team}, hands {hands_team}")
    inner_id = _codesign_info(inner).get("Identifier")
    c.ok(inner_id == "com.arslan.desktop.hands.agent-desktop", "agent-desktop is signed under its own identifier",
         str(inner_id))
    recorded = (hands / "Contents/Resources/agent-desktop.sha256").read_text().split()[0] \
        if (hands / "Contents/Resources/agent-desktop.sha256").is_file() else ""
    actual = hashlib.sha256(inner.read_bytes()).hexdigest() if inner.is_file() else ""
    c.ok(bool(recorded) and recorded == actual, "agent-desktop is the binary the build recorded",
         f"recorded {recorded[:12]}…, shipped {actual[:12]}…")
    c.ok((hands / "Contents/Resources/NOTICE").is_file()
         and (hands / "Contents/Resources/LICENSE-agent-desktop").is_file(),
         "the Apache-2.0 notice and license ship with agent-desktop")


def check_ear(app: pathlib.Path, c: Checks) -> None:
    """The second ear of a call ships whole. Started without a model it ends with 2, and only if its libraries loaded: under the
    hardened runtime they must carry the app's own team."""
    ear = app / "Contents/Resources/listen/ear"
    c.ok((ear / "ear.sb").is_file() and (ear / "licenses/LICENSE").is_file(), "the second ear ships with its sandbox and licences", str(ear))
    try:
        ran = subprocess.run([str(ear / "arslan-ear")], capture_output=True, text=True, timeout=30)
        c.ok(ran.returncode == 2, "the second ear runs from the shipped bundle", f"exit {ran.returncode}: {ran.stderr[-500:]}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        c.ok(False, "the second ear runs from the shipped bundle", str(exc))


def check_version(app: pathlib.Path, port: int, token: str, c: Checks) -> None:
    """D2 (0.1.55): the backend reports the bundle's version and ships its notes.
    Before 0.1.55 /health said a hard-coded 0.1.0 and Arslan named an old version."""
    bundle = plistlib.loads((app / "Contents/Info.plist").read_bytes()).get("CFBundleShortVersionString")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=5) as r:
            reported = json.loads(r.read()).get("version")
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/about",
                                     headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=5) as r:
            about = json.loads(r.read())
    except Exception as exc:  # noqa: BLE001
        c.ok(False, "the backend reports its version", str(exc))
        return
    c.ok(reported == bundle, "the backend reports the app's version", f"{reported} vs bundle {bundle}")
    newest = (about.get("releases") or [{}])[0]
    c.ok(newest.get("version") == bundle and bool(newest.get("notes")),
         "this version's release notes ship in the app", str(newest.get("version")))


def check_hands_runtime(port: int, token: str, c: Checks) -> None:
    """Through the running backend: Hands starts via LaunchServices, answers, and
    in a signed build verifies its peer (this backend). Accessibility is not
    granted on a fresh machine and that is expected (D3: the user allows it)."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/hands/check", method="POST",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status = json.loads(r.read())
    except Exception as exc:  # noqa: BLE001
        c.ok(False, "Arslan Hands starts and answers through the backend", str(exc))
        return
    c.ok(status.get("running") is True, "Arslan Hands starts and answers through the backend", str(status))
    c.ok(status.get("peer_check") == "verified",
         "Arslan Hands accepted the signed backend as its peer", str(status))
    stop = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/hands/stop", method="POST",
                                  headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(stop, timeout=10) as r:
            c.ok(json.loads(r.read()).get("stopped") is True, "Stop answers")
    except Exception as exc:  # noqa: BLE001
        c.ok(False, "Stop answers", str(exc))


def _boot_environment(home: pathlib.Path) -> dict[str, str]:
    """Do not carry real credentials or profile overrides into acceptance.

    HOME alone is insufficient: an inherited SECRET_KEY_FILE can point outside
    it, and an empty override suppresses the first-run key generation being
    tested. Use a minimal environment, not an ever-growing secret denylist.
    This controls subprocess inheritance, not an OS filesystem/network sandbox.
    """
    temp = home / "tmp"
    temp.mkdir(parents=True, exist_ok=True)
    env = {
        "HOME": str(home),
        "TMPDIR": str(temp),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "en_US.UTF-8",
    }
    # Deliberately POISONED: a real developer's shell exports this, and the
    # packaged app must ignore it. Leaving it out would make the check weaker
    # than reality.
    env["ARSLAN_DATA_DIR"] = "data"
    return env


def boot(app: pathlib.Path, home: pathlib.Path) -> tuple[subprocess.Popen, int, pathlib.Path]:
    """Launch the app against a clean HOME and wait for it to serve."""
    env = _boot_environment(home)

    cwd = home / "launched-from"
    cwd.mkdir(parents=True, exist_ok=True)
    log = home / "app.log"
    proc = subprocess.Popen(
        [str(app / "Contents/MacOS/arslan-desktop")],
        stdout=log.open("wb"), stderr=subprocess.STDOUT, env=env, cwd=str(cwd),
    )

    deadline = time.time() + BOOT_TIMEOUT
    port = None
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(
                f"the app exited during boot (code {proc.returncode}):\n"
                + log.read_text(errors="replace")[-2000:]
            )
        m = PORT_RE.search(log.read_text(errors="replace"))
        if m:
            port = int(m.group(1))
            break
        time.sleep(1)
    if port is None:
        proc.kill()
        raise SystemExit(f"no port announced within {BOOT_TIMEOUT}s:\n"
                         + log.read_text(errors="replace")[-2000:])

    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=2) as r:
                if r.status == 200:
                    return proc, port, log
        except (urllib.error.URLError, OSError):
            time.sleep(1)
    proc.kill()
    raise SystemExit(f"port {port} never served /api/v1/health")



def _check_crypto_salt_location(conn, appsup: pathlib.Path, c: Checks) -> None:
    """The PBKDF2 salt must live in the database, and nowhere else.

    Both halves are asserted because either one alone can be satisfied by a broken
    build. A salt row with a leftover FILE still present would mean the old
    filesystem path is alive and the two can drift apart again — which is the entire
    defect. A missing file with no row would mean derivation had nothing to use and
    the app is running on something it invented.

    This is a PACKAGED-build probe on purpose. The unit suites all run against
    databases the tests built themselves; none of them can tell you what the shipped
    binary does on a clean machine, and this project's own history is three separate
    "fine in dev, dead when packaged" defects.
    """
    row = conn.execute(
        "SELECT value FROM settings WHERE key = 'crypto_salt_b64'").fetchone()
    stored = (row[0] if row else "") or ""
    c.ok(bool(stored.strip()),
         "the PBKDF2 salt is stored in the database",
         "settings.crypto_salt_b64 is missing or empty on a clean install")

    salt_file = appsup / "crypto_salt"
    c.ok(not salt_file.exists(),
         "no crypto_salt file was written to the data dir",
         f"{salt_file} exists — the filesystem salt path is back, and it can drift "
         f"away from the ciphertext again")

    # A generated-over-ciphertext marker on a CLEAN install would mean boot thought
    # it found secrets that cannot exist yet — a false data-loss alarm, which is its
    # own kind of lie.
    marker = conn.execute(
        "SELECT value FROM settings WHERE key = 'crypto_salt_lost_at_boot'").fetchone()
    c.ok(marker is None,
         "a clean install is not flagged as having lost its salt",
         f"crypto_salt_lost_at_boot = {marker[0] if marker else ''}")


def check_websocket(port: int, token: str, c: Checks) -> None:
    """The chat transport really holds a WebSocket, and only the desktop window's own page gets one.

    THE BUG THIS CATCHES (0.1.0-0.1.6, found 2026-07-27): `websockets` sat in the `dev` extra, so no
    release build installed it, and PyInstaller could not see it either because uvicorn imports it lazily
    by name. uvicorn then logs "No supported WebSocket library detected" and serves every /ws/ upgrade as
    a plain HTTP request, which the SPA catch-all answers 200. The server passed /health, passed auth,
    passed every check in this file, and chat had never worked in any packaged build. Only a real
    handshake against the real bundle can tell the difference, so do that.

    Since #338 the desktop app's server refuses a WebSocket with no Origin, so every handshake here sends
    the same-origin one the window and the Bridge send (http://127.0.0.1:<port>). Three handshakes, each
    proving one guard: with the token (upgraded: the library is there), without it (refused: auth, not a
    missing Origin), and with the token but no Origin (refused: the Origin rule)."""
    origin = f"http://127.0.0.1:{port}"

    def _ws_status(query: str, with_origin: bool) -> int:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {
            "Connection": "Upgrade",
            "Upgrade": "websocket",
            "Sec-WebSocket-Version": "13",
            "Sec-WebSocket-Key": base64.b64encode(b"0123456789abcdef").decode(),
        }
        if with_origin:
            headers["Origin"] = origin
        try:
            conn.request("GET", f"/ws/arslan/acceptance-probe{query}", headers=headers)
            return conn.getresponse().status
        except Exception as exc:  # noqa: BLE001 — a failed probe is a failed check
            print(f"    (websocket probe raised {type(exc).__name__}: {exc})")
            return -1
        finally:
            conn.close()

    upgraded = _ws_status(f"?token={token}", True)
    # 101 = upgraded. 200 is the specific corpse of this bug: the SPA catch-all answering an upgrade
    # the server could not perform.
    c.ok(upgraded == 101, "the bundle can hold a WebSocket (chat transport)",
         f"authenticated same-origin /ws/ upgrade returned {upgraded}"
         + (" — this is the SPA catch-all: uvicorn has no WebSocket library" if upgraded == 200 else ""))
    # Discrimination: a 101 that ignores auth would also pass the line above while meaning something much
    # worse. Same-origin, so a refusal here is the token's, not the missing Origin's.
    anon = _ws_status("", True)
    c.ok(anon in (401, 403), "the WebSocket refuses an unauthenticated handshake",
         f"anonymous same-origin /ws/ upgrade returned {anon}")
    bare = _ws_status(f"?token={token}", False)
    c.ok(bare == 403, "the WebSocket refuses a handshake with no Origin (#338)",
         f"authenticated /ws/ upgrade with no Origin returned {bare}")


def check_runtime(port: int, home: pathlib.Path, log: pathlib.Path, c: Checks, app: pathlib.Path | None = None) -> None:
    # ---- the UI is actually served ------------------------------------
    for path, label in (("/", "the UI is served at /"),
                        ("/api/v1/health", "the API answers")):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                body = r.read(400)
                c.ok(r.status == 200, label, f"HTTP {r.status}")
                if path == "/":
                    # 200 is not enough: the SPA fallback returns index.html,
                    # and an empty or wrong document would still be a 200.
                    c.ok(b"<html" in body.lower(), "/ returns an HTML document",
                         repr(body[:80]))
        except Exception as e:  # noqa: BLE001
            c.ok(False, label, str(e))

    # ---- data landed in the right place, and only there ----------------
    appsup = home / "Library/Application Support/Arslan"
    c.ok(appsup.is_dir(), "data dir is the per-platform app-data path", str(appsup))
    c.ok(not (home / "launched-from/data").exists(),
         "an inherited ARSLAN_DATA_DIR was ignored",
         "a data/ directory appeared next to the launch CWD")
    c.ok((home / ".arslan/secret_key").is_file(),
         "a secret key was generated on first run")

    db = appsup / "arslan.db"
    if not c.ok(db.is_file(), "the database was created", str(db)):
        return

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        _check_crypto_salt_location(conn, appsup, c)

        # ---- migrations ran to head -----------------------------------
        want = _latest_schema_version()
        if c.ok("schema_version" in tables, "schema_version table exists"):
            applied = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
            c.ok(want in applied, f"migrations ran to head ({want})",
                 f"applied={sorted(applied)[-3:]}")

        # ---- everything a new user should NOT have --------------------
        # Memory v1 is gone (migration 0104); the v2 stores and the other user stores must be empty.
        _check_empty_user_storage(conn, c)

        # ---- no expert tables (v0.1.64 C7c-5b) -------------------------
        # Until 0.1.48 every install seeded six example experts, each with a one-line greeting in
        # chat_messages. Since C7c-5b a new install creates neither table, so either one here means a
        # bundle built from old models, or one shipping someone's experts or chats.
        for table in ("chat_messages", "spawns"):
            c.ok(table not in tables, f"no {table} table on a new install")
    finally:
        conn.close()

    # ---- auth is ENFORCED, and the shell can hold the key --------------
    # A desktop build must not run open: 127.0.0.1 is reachable by every
    # process on the machine, and this server holds the brain and BYOK keys.
    # Three sides, because any one alone can lie:
    #   the token file exists (the shell's ONLY way to learn the token),
    #   a privileged endpoint refuses without it (auth is really on),
    #   and accepts with it (the persisted token is the real credential —
    #   a gate that rejects everything would pass the middle check too).
    token_path = appsup / "api_token"
    token = ""                       # no file: the WebSocket checks below cannot run, and the line above says why
    if c.ok(token_path.is_file(), "an api_token was minted on first run"):
        mode = token_path.stat().st_mode & 0o777
        c.ok(mode == 0o600, "api_token is owner-only", f"mode is {oct(mode)}")
        token = token_path.read_text().strip()

        # The probe is the conversation list: a plain GET behind the router-level require_auth
        # (server/api/conversations.py), and an empty list (200) on a fresh install. It hands back the
        # user's own opening sentences, so it is a real privileged route, not a dedicated auth check.
        def _status(headers: dict) -> int:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/conversations", headers=headers
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code

        anon = _status({})
        c.ok(anon in (401, 403), "a privileged endpoint refuses without the token",
             f"anonymous GET /api/v1/conversations returned {anon}")
        authed = _status({"Authorization": f"Bearer {token}"})
        c.ok(authed == 200, "the persisted token is accepted",
             f"authed GET /api/v1/conversations returned {authed}")
        check_hands_runtime(port, token, c)
        if app is not None:
            check_version(app, port, token, c)

    if token:
        check_websocket(port, token, c)

    # ---- the SPA is really SERVED, not merely present on disk -----------
    # The existing bundle check asserts index.html and assets/ exist. A file
    # that exists and a file that is served are different claims: a route that
    # never matched, a mount pointed at the wrong directory, or an asset path
    # that 404s all leave the files exactly where they are and give the user a
    # blank window. So follow the page to its script and fetch that too.
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=20) as resp:
            html = resp.read().decode("utf-8", "replace")
            html_status = resp.status
    except Exception as exc:  # noqa: BLE001
        html, html_status = "", 0
        print(f"    (index fetch raised {type(exc).__name__}: {exc})")

    c.ok(html_status == 200 and "<script" in html.lower(),
         "the SPA index is served with a script tag",
         f"status={html_status}, {len(html)} bytes")

    srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
    if c.ok(bool(srcs), "the served index references at least one bundle",
            f"scripts found: {srcs}"):
        asset = srcs[0] if srcs[0].startswith("http") else \
            f"http://127.0.0.1:{port}/{srcs[0].lstrip('/')}"
        try:
            with urllib.request.urlopen(asset, timeout=20) as resp:
                body, status = resp.read(), resp.status
                ctype = resp.headers.get("Content-Type", "")
        except Exception as exc:  # noqa: BLE001
            body, status, ctype = b"", 0, f"{type(exc).__name__}: {exc}"
        # Not just 200: the SPA catch-all answers 200 with index.html for a
        # path it does not know, which is how a missing bundle reads as fine.
        # That exact shape is what made the WebSocket outage invisible.
        c.ok(status == 200 and bool(body) and not _looks_like_catch_all(body),
             "the referenced bundle is really served (not the catch-all page)",
             f"{asset} -> status={status}, {len(body)} bytes, type={ctype}")

    # ---- the shipped app reads text off an image, borrowing nothing ----
    # The capability this replaces (pytesseract) needed a `tesseract` binary
    # that arrives with Homebrew and never with us, so on a developer Mac it
    # worked and in every shipped build it silently returned "". A probe that
    # merely posts an image would reproduce that mistake: on the machine that
    # runs it, the host's own Homebrew install could be doing the work.
    #
    # So the probe proves its own precondition FIRST and fails by name if the
    # environment cannot support the claim. It is not skipped when dirty —
    # skipping is how a check quietly stops checking.
    if token:
        _check_ocr(port, token, c)
        _check_ssh_identity(port, token, appsup, c)

    # ---- a clean boot says nothing alarming ---------------------------
    text = log.read_text(errors="replace")
    errors = [
        ln for ln in text.splitlines()
        if ("ERROR" in ln or "Traceback" in ln)
        # uvicorn logs 4xx at ERROR in some configs; those are not boot errors.
        and "404" not in ln
    ]
    c.ok(not errors, "no errors in the boot log", " | ".join(errors[:3]))



def _looks_like_catch_all(body: bytes) -> bool:
    """Is this the SPA's index page rather than the asset we asked for?

    Extracted so it can be tested without building a bundle. Only the first
    bytes matter: a real JS bundle never opens with a doctype, and the
    catch-all always does."""
    head = body[:400].lstrip().lower()
    return head.startswith(b"<!doctype") or b"<html" in head


def _text_png() -> bytes:
    """Generate the probe image here, in the repo. An image checked in as a
    fixture, or fetched, would let the assertion drift away from what it claims
    to test the first time someone replaces the file."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 44)
    except OSError:
        font = ImageFont.load_default()
    img = Image.new("RGB", (760, 200), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 30), OCR_PROBE_EN, fill="black", font=font)
    draw.text((20, 110), OCR_PROBE_ZH, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


OCR_PROBE_EN = "packaged build reads this"
OCR_PROBE_ZH = "打包版读到这一行"


def _check_ssh_identity(port: int, token: str, appsup: pathlib.Path, c: Checks) -> None:
    """Generate Arslan's SSH identity inside the PACKAGED app and check where it landed.

    This exists because the dev tree cannot answer the question. Key generation
    shells out to /usr/bin/ssh-keygen and the private half is encrypted with the
    key material first-run just created — a chain that has three chances to
    behave differently under the bundle (a minimal PATH, a sandboxed subprocess,
    a crypto store that is not initialised yet) and whose failure mode is a
    feature that silently does not work. The packaged-only defect family has
    produced three shipped outages here; each one was found by a person, not by
    this file.

    Two claims, and the second is the one worth having: an identity can be
    created at all, and what lands in the database is NOT the private key in
    the clear.
    """
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/settings/ssh-identity", data=b"",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            body = json.loads(r.read().decode())
    except Exception as exc:  # noqa: BLE001 — a probe that cannot run is a failure
        c.ok(False, "an SSH identity can be created in the packaged app",
             f"{type(exc).__name__}: {exc}")
        return

    public = str(body.get("public_key") or "")
    if not c.ok(public.startswith("ssh-ed25519 "),
                "an SSH identity can be created in the packaged app",
                f"public key was {public[:40]!r}"):
        return

    # The private half: read the row the app just wrote, from disk, rather than
    # trusting that an encrypt() call was made. A PEM header sitting in the
    # table is what "encrypted at rest" failing looks like.
    db = appsup / "arslan.db"
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = '_ssh_identity_private'").fetchone()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        c.ok(False, "the stored SSH private key could be inspected",
             f"{type(exc).__name__}: {exc}")
        return

    if not c.ok(row is not None and bool(str(row[0]).strip()),
                "the SSH private key was stored"):
        return
    stored = str(row[0])
    c.ok("PRIVATE KEY" not in stored and "\n" not in stored,
         "the stored SSH private key is not in the clear",
         f"row begins {stored[:24]!r}")


def _check_ocr(port: int, token: str, c: Checks) -> None:
    if sys.platform != "darwin":
        c.ok(True, "OCR probe skipped (not macOS — see the platform matrix)")
        return

    # (0) THE PRECONDITION. A pass on a machine with Homebrew OCR installed
    # would prove nothing about what we ship, so the claim is refused rather
    # than made.
    borrowed = [name for name in ("tesseract", "ocrmypdf")
                if shutil.which(name) is not None]
    if not c.ok(not borrowed, "the probe environment has no third-party OCR",
                f"found on PATH: {', '.join(borrowed)} — this host cannot prove "
                "the capability ships with the app; run the probe on a clean "
                "machine or in CI"):
        return

    try:
        png = _text_png()
    except Exception as exc:  # noqa: BLE001 — a probe that cannot run is a failure
        c.ok(False, "the OCR probe image could be generated", f"{type(exc).__name__}: {exc}")
        return

    boundary = "----arslanocrprobe"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="probe.png"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode() + png + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/extract", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                 "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode())
    except Exception as exc:  # noqa: BLE001
        c.ok(False, "the shipped app reads text off an image",
             f"/extract raised {type(exc).__name__}: {exc}")
        return

    got = (payload.get("text") or "")
    # Asserting on the WORDS, not on "non-empty": a stub, a leftover filename
    # echo or a truncated read would all satisfy len(text) > 0.
    #
    # ENGLISH ONLY, and that is a statement about the product, not a weakened
    # assertion. A fresh install has no UI language set, so ocr_vision asks for
    # en-US alone — and measurement showed Vision's recall collapses when the
    # language list is widened (asking for all 30 supported languages, or even
    # for the app's six UI locales, LOSES Chinese entirely). So a fresh install
    # genuinely does not read the Chinese line, and asserting that it does
    # would be asserting a behaviour the product does not have. The per-locale
    # behaviour is covered by tests/server/test_ocr_vision.py.
    c.ok(OCR_PROBE_EN in got, "the shipped app reads English off an image",
         f"/extract returned {got!r}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("app", type=pathlib.Path)
    args = ap.parse_args()
    app = args.app.resolve()
    if not (app / "Contents/MacOS/arslan-desktop").is_file():
        raise SystemExit(f"{app} does not look like a built Arslan.app")

    c = Checks()
    print(f"==> checking {app.name}")
    check_bundle_contents(app, c)
    check_notices(app, c)
    check_bridge(app, c)
    check_cat(app, c)
    check_ear(app, c)
    check_audio_entitlements(app, c)

    home = pathlib.Path(tempfile.mkdtemp(prefix="arslan-fresh-"))
    proc = None
    try:
        proc, port, log = boot(app, home)
        print(f"    booted on port {port} with HOME={home}")
        check_runtime(port, home, log, c, app)
    finally:
        if proc is not None:
            proc.kill()
            proc.wait(timeout=20)
        shutil.rmtree(home, ignore_errors=True)

    return c.report()


if __name__ == "__main__":
    raise SystemExit(main())
