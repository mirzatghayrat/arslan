"""Audio input entitlement: Arslan.app, arslan-voice, and arslan-listen must all
carry `com.apple.security.device.audio-input = true` without inheriting the
sidecar's `com.apple.security.cs.disable-library-validation`."""
from __future__ import annotations

import importlib
import json
import plistlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TAURI = ROOT / "desktop" / "src-tauri"


@pytest.fixture
def probe():
    packaging = str(ROOT / "packaging")
    sys.path.insert(0, packaging)
    try:
        yield importlib.import_module("fresh_install_check")
    finally:
        sys.path.remove(packaging)


def test_audio_entitlements_plist_contains_only_audio_input():
    plist_path = TAURI / "entitlements-audio.plist"
    assert plist_path.is_file()
    data = plistlib.loads(plist_path.read_bytes())
    assert data == {"com.apple.security.device.audio-input": True}


def test_tauri_conf_uses_audio_entitlements_not_sidecar_entitlements():
    conf = json.loads((TAURI / "tauri.conf.json").read_text())
    assert conf["bundle"]["macOS"]["entitlements"] == "entitlements-audio.plist"
    sidecar = plistlib.loads((TAURI / "entitlements.plist").read_bytes())
    assert sidecar == {"com.apple.security.cs.disable-library-validation": True}


def test_parse_codesign_entitlements_handles_xml_and_dict_text(probe):
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>com.apple.security.device.audio-input</key><true/>
</dict></plist>"""
    assert probe._parse_codesign_entitlements(xml) == {
        "com.apple.security.device.audio-input": True
    }

    text = b"""[Dict]
\t[Key] com.apple.security.device.audio-input
\t[Value]
\t\t[Bool] true
"""
    assert probe._parse_codesign_entitlements(text) == {
        "com.apple.security.device.audio-input": True
    }
    assert probe._parse_codesign_entitlements(b"") == {}


def test_check_audio_entitlements_passes_valid_and_fails_missing_or_leaked(
    probe, tmp_path, monkeypatch
):
    app = tmp_path / "Arslan.app"
    listen = app / "Contents" / "Resources" / "listen"
    listen.mkdir(parents=True)
    voice = listen / "arslan-voice"
    ptt = listen / "arslan-listen"
    voice.write_bytes(b"")
    ptt.write_bytes(b"")

    ent_map = {
        app: {"com.apple.security.device.audio-input": True},
        voice: {"com.apple.security.device.audio-input": True},
        ptt: {"com.apple.security.device.audio-input": True},
    }
    monkeypatch.setattr(probe, "_codesign_entitlements", lambda p: ent_map[p])

    good = probe.Checks()
    probe.check_audio_entitlements(app, good)
    assert good.failures == []
    assert len(good.passes) == 9

    ent_map[voice] = {}
    missing = probe.Checks()
    probe.check_audio_entitlements(app, missing)
    assert any("arslan-voice" in f and "audio-input" in f for f in missing.failures)

    ent_map[voice] = {"com.apple.security.device.audio-input": False}
    false_val = probe.Checks()
    probe.check_audio_entitlements(app, false_val)
    assert any("arslan-voice" in f and "audio-input" in f for f in false_val.failures)

    ent_map[voice] = {"com.apple.security.device.audio-input": True}
    ent_map[app] = {
        "com.apple.security.device.audio-input": True,
        "com.apple.security.cs.disable-library-validation": True,
    }
    leaked = probe.Checks()
    probe.check_audio_entitlements(app, leaked)
    assert any("Arslan.app" in f and "disable-library-validation" in f for f in leaked.failures)
