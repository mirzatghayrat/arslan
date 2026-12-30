"""What only the running app can do and no unit test reaches: where the shell opens the microphone, shows that it is open,
and closes it with the window. Read from the source, so that a line that goes missing is noticed; that it works is seen
on a Mac.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "desktop" / "src-tauri" / "src"
VOICE = (SHELL / "voice.rs").read_text()


def _body(source: str, name: str) -> str:
    """The function without its comments."""
    found = re.search(rf"^(?:pub )?fn {name}\b.*?^}}", source, re.S | re.M)
    assert found, f"no fn {name}"
    return re.sub(r"//.*", "", found.group())


def test_a_call_behind_a_closed_window_opens_no_microphone():
    start = _body(VOICE, "voice_conversation_start")
    assert start.index("main.is_visible()") < start.index(".ok_or(CLOSED)?") < start.index("Command::new(")
    closed = re.search(r'const CLOSED: &str = "([^"]+)"', VOICE).group(1)
    assert f"const CLOSED = '{closed}';" in (ROOT / "web/src/call/store.ts").read_text()


def test_the_window_that_leaves_full_screen_hangs_up_when_it_goes():
    hide = _body((SHELL / "resident.rs").read_text(), "finish_pending_hide")
    assert 0 < hide.find('voice::hang_up(window.app_handle(), "window")') < hide.index("window.hide()")


def test_the_menu_bar_shows_every_call_that_opened_the_microphone():
    start = _body(VOICE, "voice_conversation_start")
    assert start.index(".spawn()") < start.index("show_in_menu_bar(app.clone(), weak_stdin.clone());") < start.index("Ok(())")


def test_no_line_of_a_call_goes_to_the_windows_without_its_number():
    sent = re.findall(r"\.emit\(EVENT, (.*)\);", VOICE)
    assert len(sent) == 4 and all(line.startswith("of_call(") for line in sent), sent
