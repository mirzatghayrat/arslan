"""The microphone does not outlive the window it was opened from (docs/specs/2026-12-23-voice.md, section 6).

Closing the main window only hides it, and a page that loads again forgets that it was in a call. Both must end the call
and let go of a held speech button, in the shell, whatever the page does. The two hooks need a running app, so what is
held here is that they are wired; `voice.rs` has the test of what `hang_up` does.
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "desktop" / "src-tauri" / "src"


def test_every_close_that_hides_the_window_hangs_up_first():
    lib = (SRC / "lib.rs").read_text()
    handler = lib[lib.index("WindowEvent::CloseRequested"):lib.index(".setup(|app|")]
    arms = re.findall(r"CloseAction::(\w+) => \{(.*?)\n {20}\}", handler, re.S)
    hiding = {name: body for name, body in arms if "prevent_close" in body}
    assert set(hiding) == {"Hide", "LeaveFullScreenThenHide"}
    for name, body in hiding.items():
        assert 'voice::hang_up(window.app_handle(), "window")' in body, name


def test_a_main_page_that_starts_to_load_hangs_up():
    lib = (SRC / "lib.rs").read_text()
    window = lib[lib.index("WebviewWindowBuilder::new(app, MAIN_LABEL"):]
    load = window[window.index(".on_page_load("):window.index(".on_navigation(")]
    assert re.search(r"PageLoadEvent::Started => .*?voice::hang_up\(win.app_handle\(\), \"page\"\)", load, re.S)


def test_hanging_up_lets_go_of_a_held_speech_button_too():
    voice = (SRC / "voice.rs").read_text()
    body = voice[voice.index("pub fn hang_up("):]
    assert "crate::listen::let_go(app)" in body[:body.index("\n}")]


def test_a_page_that_crashed_is_still_loaded_again_by_the_runtime():
    """That is what hangs up then. Tauri loads it again only as long as the shell takes no notice of the crash itself."""
    shell = Path(__file__).resolve().parents[2] / "desktop" / "src-tauri" / "src"
    assert "PageLoadEvent::Started => voice::hang_up" in (shell / "lib.rs").read_text(encoding="utf-8")
    assert not [f.name for f in shell.rglob("*.rs") if "on_web_content_process_terminate" in f.read_text(encoding="utf-8")]
