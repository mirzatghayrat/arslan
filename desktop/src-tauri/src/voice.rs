//! The call: a long-lived ear and mouth, and the one decision the shell makes.
//!
//! The helper (`arslan-voice`) reports partials, finals and a level meter.
//! This module feeds those into `endpoint::Endpointer` and, when it says the
//! sentence is over, writes `end_utterance` back to the helper — which then
//! emits the final and re-arms. Every helper line is also forwarded verbatim
//! to the webview on `voice://conv`, errors included.

use std::io::{BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex, Weak};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tauri::{AppHandle, Emitter, Manager};

use crate::call::Line;
use crate::endpoint::Endpointer;

pub const EVENT: &str = "voice://conv";
/// Why a call is refused behind a closed window; the page knows it by these words (`call/store.ts`).
const CLOSED: &str = "the window is closed";

#[derive(Default)]
pub struct Conversation {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<Arc<Mutex<ChildStdin>>>>,
    muted: AtomicBool,
    /// The number the page gave the newest call.
    number: AtomicU64,
}

/// A line as the windows get it: with the number of its call, so that what a helper that ends slowly still says is not
/// taken for the next call's.
fn of_call(number: u64, line: &str) -> String {
    match line.strip_prefix('{') {
        Some(rest) => format!("{{\"call\":{number},{rest}"),
        None => line.to_string(),
    }
}

pub enum HelperLine {
    Ready,
    Partial(String),
    // The text is asserted by parse tests; `drive` never reads it because the
    // raw line (not this parsed form) is what reaches the webview.
    #[allow(dead_code)]
    Final(String),
    Level(f32),
    /// The helper confirming the microphone is now off. Only `muted:true` —
    /// an unmute needs no action, since the endpointer is already empty.
    Muted,
    Other,
}

pub fn parse_helper_line(s: &str) -> HelperLine {
    let v: serde_json::Value = match serde_json::from_str(s) {
        Ok(v) => v,
        Err(_) => return HelperLine::Other,
    };
    match v.get("t").and_then(|t| t.as_str()) {
        Some("ready") => HelperLine::Ready,
        Some("partial") => match v.get("text").and_then(|t| t.as_str()) {
            Some(t) => HelperLine::Partial(t.to_string()),
            None => HelperLine::Other,
        },
        Some("final") => match v.get("text").and_then(|t| t.as_str()) {
            Some(t) => HelperLine::Final(t.to_string()),
            None => HelperLine::Other,
        },
        Some("level") => match v.get("peak").and_then(|p| p.as_f64()) {
            Some(p) => HelperLine::Level(p as f32),
            None => HelperLine::Other,
        },
        // `state` also carries phase lines and the voice-processing notice;
        // only a confirmed mute is a line the endpointer cares about.
        Some("state") if v.get("muted").and_then(|m| m.as_bool()) == Some(true) => {
            HelperLine::Muted
        }
        _ => HelperLine::Other,
    }
}

/// Feed one line into the endpointer. Returns true when `end_utterance`
/// should be written — at most once per armed request: after it fires, the
/// endpointer is put into a state that cannot fire again until `Ready`.
#[cfg(test)]
pub fn drive(ep: &mut Endpointer, line: &HelperLine, now_ms: u64) -> bool {
    drive_pause(ep, line, now_ms).is_some()
}

/// Like `drive`, returning the measured silence duration in ms when `end_utterance` fires.
pub fn drive_pause(ep: &mut Endpointer, line: &HelperLine, now_ms: u64) -> Option<u64> {
    match line {
        HelperLine::Ready => {
            ep.reset();
            None
        }
        HelperLine::Partial(t) => {
            ep.on_partial(t, now_ms);
            fire_if_due(ep, now_ms)
        }
        HelperLine::Level(p) => {
            ep.on_level(*p, now_ms);
            fire_if_due(ep, now_ms)
        }
        // The microphone just went off — throw away whatever was half-heard.
        // A fragment captured in the instant before the mute would otherwise
        // keep `has_text` set through the silent stretch and fire
        // `end_utterance` the moment the mic came back, sending half a
        // sentence into a turn that had already moved on.
        HelperLine::Muted => {
            ep.reset();
            None
        }
        HelperLine::Final(_) | HelperLine::Other => None,
    }
}

fn fire_if_due(ep: &mut Endpointer, now_ms: u64) -> Option<u64> {
    if let Some(pause_ms) = ep.pause_ms(now_ms) {
        // Consume: no second fire until the helper re-arms.
        ep.reset();
        Some(pause_ms)
    } else {
        None
    }
}

fn helper_path(app: &AppHandle) -> Result<std::path::PathBuf, String> {
    app.path()
        .resolve("listen/arslan-voice", tauri::path::BaseDirectory::Resource)
        .map_err(|e| format!("cannot locate the voice helper: {e}"))
}

/// Transcribe 2, if he has downloaded it: the one pinned file, in Arslan's data folder (`crate::read_api_token` says why that is
/// fixed). It has this name only after its hash was checked; the size is looked at again because it costs nothing.
fn hearing_model(home: &std::path::Path) -> Option<std::path::PathBuf> {
    let path = home.join("Library/Application Support/Arslan").join(MODEL);
    let file = std::fs::symlink_metadata(&path).ok()?;
    (file.is_file() && file.len() == MODEL_BYTES).then_some(path)
}

const MODEL: &str = "hearing/cohere-transcribe-2.0-Q8_0.gguf";
const MODEL_BYTES: u64 = 2_352_361_856;

fn write_cmd<W: Write>(stdin: &Mutex<W>, cmd: &str) -> Result<(), String> {
    let mut s = stdin.lock().unwrap();
    writeln!(s, "{{\"c\":\"{cmd}\"}}")
        .and_then(|_| s.flush())
        .map_err(|e| format!("voice helper stdin: {e}"))
}

/// Read helper lines off `stdout`, drive the endpointer, and forward every
/// non-empty line to `emit` — finishing always with `{"t":"ended"}`.
///
/// `stdin` is held as a `Weak`: this function upgrades it only for the
/// duration of a single `end_utterance` write, then drops that temporary
/// strong reference immediately. That is load-bearing, not cosmetic — the
/// binding contract is "stop = drop stdin (EOF), never kill", and the helper
/// only sees EOF once every strong reference to its stdin is gone. If this
/// function held its own `Arc` for the loop's lifetime (as the reader thread
/// used to), `stop_inner` dropping the state's reference would not be
/// enough: the fd would stay open, the helper would never exit, stdout would
/// never EOF, and this loop — and the `ended` event — would never fire.
pub fn pump<R: Read, W: Write + Send + 'static>(
    stdout: R,
    stdin: Weak<Mutex<W>>,
    silence_ms: u64,
    mut emit: impl FnMut(String),
) {
    let t0 = Instant::now();
    let mut ep = Endpointer::new(silence_ms);
    for line in BufReader::new(stdout).lines().map_while(Result::ok) {
        if line.trim().is_empty() {
            continue;
        }
        let now = t0.elapsed().as_millis() as u64;
        if let Some(pause_ms) = drive_pause(&mut ep, &parse_helper_line(&line), now) {
            // Upgrade only for this one write, then let the temporary Arc
            // drop immediately — holding it any longer than this statement
            // would recreate the bug this function exists to fix.
            if let Some(s) = stdin.upgrade() {
                let _ = write_cmd(&s, "end_utterance");
            }
            emit(format!(r#"{{"t":"paused","ms":{pause_ms}}}"#));
        }
        emit(line);
    }
    emit(r#"{"t":"ended"}"#.to_string());
}

/// A call in `conversation`: Arslan's side of it comes from the server, straight to the helper. `call` is the page's
/// number for it. Runs on the main thread, as the closing of the window does: none can come between the look and the start.
#[tauri::command]
pub fn voice_conversation_start(
    app: AppHandle,
    locale: String,
    silence_ms: u64,
    conversation: String,
    call: u64,
) -> Result<(), String> {
    let gate = app.state::<crate::maintenance::Gate>();
    let _interactive = gate.interactive().ok_or_else(crate::maintenance_refusal)?;
    let state = app.state::<Conversation>();
    stop_inner(&app);
    // He closed it between his click and now: the page behind it is alive, and nobody would see the open microphone.
    let main = app
        .get_webview_window(crate::MAIN_LABEL)
        .filter(|main| main.is_visible().unwrap_or(false))
        .ok_or(CLOSED)?;

    let exe = helper_path(&app)?;
    if !exe.exists() {
        return Err(format!(
            "the voice helper is missing from the bundle at {}",
            exe.display()
        ));
    }
    let model = std::env::var_os("HOME").and_then(|home| hearing_model(home.as_ref()));
    let mut child = Command::new(&exe)
        .arg(&locale)
        .args(model)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .map_err(|e| format!("cannot start the voice helper: {e}"))?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "the voice helper has no stdout".to_string())?;
    let stdin = Arc::new(Mutex::new(
        child
            .stdin
            .take()
            .ok_or_else(|| "the voice helper has no stdin".to_string())?,
    ));

    let handle = app.clone();
    // Weak, not a clone: the reader must hold no strong reference to stdin,
    // or dropping the state's Arc in `stop_inner` would not close the fd.
    let weak_stdin: Weak<Mutex<ChildStdin>> = Arc::downgrade(&stdin);
    // In its place before the line to the server is tried: a line that fails at once has to find it there to end it.
    *state.child.lock().unwrap() = Some(child);
    *state.stdin.lock().unwrap() = Some(stdin);
    state.muted.store(false, Ordering::SeqCst);
    state.number.store(call, Ordering::SeqCst);
    show_in_menu_bar(app.clone(), weak_stdin.clone());
    // The island shows the call only while another app is in front, and may have been opened after the window was.
    crate::island::main_focus(&app, main.is_focused().unwrap_or(true));
    let server = server_line(&app, &conversation, call, &locale, weak_stdin.clone());
    std::thread::spawn(move || {
        pump(stdout, weak_stdin, silence_ms, |line| {
            if crate::call::goes_up(&line) {
                let _ = server.send(line.clone());
            }
            let _ = handle.emit(EVENT, of_call(call, &line));
        });
    });
    Ok(())
}

/// The call's line to the server: starts carrying its commands to the helper, and returns where the helper's own lines
/// go. If the server goes in the middle of a call, the page is told and the call ends: he must not talk into nothing.
fn server_line(
    app: &AppHandle,
    conversation: &str,
    number: u64,
    locale: &str,
    helper: Weak<Mutex<ChildStdin>>,
) -> mpsc::Sender<String> {
    let call = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos());
    let port = crate::resident::backend_port();
    let line = Arc::new(Line::new(
        port,
        crate::read_api_token(),
        conversation,
        call,
        locale,
    ));
    let (up, lines) = mpsc::channel();
    let (down, handle) = (line.clone(), app.clone());
    std::thread::spawn(move || {
        let show = |line: String| {
            let _ = handle.emit(EVENT, of_call(number, &line));
        };
        if !down.listen(helper.clone(), show) {
            let gone =
                r#"{"t":"error","code":"no-server","msg":"the call lost its line to the server"}"#;
            let _ = handle.emit(EVENT, of_call(number, gone));
            let state = handle.state::<Conversation>();
            if let_go(&state.stdin, &helper) {
                reap(&state);
            }
        }
    });
    std::thread::spawn(move || line.report(lines));
    up
}

#[tauri::command]
pub fn voice_conversation_stop(app: AppHandle, window: tauri::WebviewWindow) -> Result<(), String> {
    if window.label() == crate::island::LABEL {
        hang_up(&app, "him"); // the app's window did not end it itself, so it is told
    } else {
        stop_inner(&app);
    }
    Ok(())
}

/// For the shell itself, before a repair or an update.
pub fn stop(app: &AppHandle) {
    stop_inner(app);
}

/// The window was closed or its page loads again: the microphone goes with it, in a call or for a held speech button.
/// The page, if it is still there, is told why.
pub fn hang_up(app: &AppHandle, why: &str) {
    crate::listen::let_go(app);
    let state = app.state::<Conversation>();
    if hung_up(&state.stdin, why, |line| {
        let number = state.number.load(Ordering::SeqCst);
        let _ = app.emit(EVENT, of_call(number, &line));
    }) {
        reap(&state);
    }
}

fn hung_up<W>(
    held: &Mutex<Option<Arc<Mutex<W>>>>,
    why: &str,
    mut tell: impl FnMut(String),
) -> bool {
    let helper = held.lock().unwrap().take();
    if helper.is_some() {
        tell(format!(r#"{{"t":"hangup","why":"{why}"}}"#));
    }
    helper.is_some()
}

/// The microphone is open for as long as the helper's input is; the menu bar says so, and for how long.
fn show_in_menu_bar<W: Send + 'static>(app: AppHandle, helper: Weak<Mutex<W>>) {
    let began = Instant::now();
    std::thread::spawn(move || {
        let Some(tray) = app.tray_by_id(crate::resident::TRAY_ID) else {
            return;
        };
        let state = app.state::<Conversation>();
        let mut shown = None;
        while helper.strong_count() > 0 {
            let muted = state.muted.load(Ordering::SeqCst);
            if shown != Some(muted) {
                shown = Some(muted);
                crate::resident::tray_icon(&tray, if muted { MIC_OFF } else { MIC });
            }
            let time = clock(began.elapsed().as_secs());
            let _ = tray.set_title(Some(if muted {
                let muted =
                    crate::native_locale::text(crate::native_locale::selected(), "tray_muted");
                format!("{muted} {time}")
            } else {
                time
            }));
            std::thread::sleep(Duration::from_millis(250));
        }
        if state.stdin.lock().unwrap().is_none() {
            let _ = tray.set_title(None::<&str>);
            crate::resident::tray_icon(&tray, crate::resident::TRAY_ICON);
        }
    });
}

const MIC: &[u8] = include_bytes!("../icons/tray-mic-template@2x.png");
const MIC_OFF: &[u8] = include_bytes!("../icons/tray-mic-off-template@2x.png");

fn clock(secs: u64) -> String {
    format!("{}:{:02}", secs / 60, secs % 60)
}

#[tauri::command]
pub fn voice_mute(app: AppHandle) -> Result<(), String> {
    with_stdin(&app, "mute")?;
    app.state::<Conversation>()
        .muted
        .store(true, Ordering::SeqCst);
    Ok(())
}

#[tauri::command]
pub fn voice_unmute(app: AppHandle) -> Result<(), String> {
    let gate = app.state::<crate::maintenance::Gate>();
    let _interactive = gate.interactive().ok_or_else(crate::maintenance_refusal)?;
    with_stdin(&app, "unmute")?;
    app.state::<Conversation>()
        .muted
        .store(false, Ordering::SeqCst);
    Ok(())
}

/// The click that ends what Arslan is saying. The helper drops the rest by itself and answers with a `stopped` line.
#[tauri::command]
pub fn voice_stop_speaking(app: AppHandle) -> Result<(), String> {
    with_stdin(&app, "stop")
}

/// The page of System Settings that a call that did not start needs. Only these three, by name.
#[tauri::command]
pub fn voice_open_settings(app: AppHandle, pane: String) -> Result<(), String> {
    let gate = app.state::<crate::maintenance::Gate>();
    let _interactive = gate.interactive().ok_or_else(crate::maintenance_refusal)?;
    let url = settings_pane(&pane).ok_or("no such page of System Settings")?;
    Command::new("/usr/bin/open")
        .arg(url)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("System Settings did not open: {e}"))
}

fn settings_pane(name: &str) -> Option<&'static str> {
    Some(match name {
        "microphone" => {
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
        }
        "speech" => {
            "x-apple.systempreferences:com.apple.preference.security?Privacy_SpeechRecognition"
        }
        "dictation" => "x-apple.systempreferences:com.apple.Keyboard-Settings.extension",
        _ => return None,
    })
}

fn with_stdin(app: &AppHandle, cmd: &str) -> Result<(), String> {
    let state = app.state::<Conversation>();
    let guard = state.stdin.lock().unwrap();
    match guard.as_ref() {
        Some(s) => write_cmd(s, cmd),
        None => Err("there is no call".to_string()),
    }
}

/// Dropping stdin is the stop signal (EOF); the helper releases the mic and
/// exits, and the reader thread ends with it.
fn stop_inner(app: &AppHandle) {
    let state = app.state::<Conversation>();
    state.stdin.lock().unwrap().take();
    reap(&state);
}

/// Lets go of `helper`'s input, which ends it, unless another one has taken its place meanwhile.
fn let_go<W>(held: &Mutex<Option<Arc<Mutex<W>>>>, helper: &Weak<Mutex<W>>) -> bool {
    let mut held = held.lock().unwrap();
    let same = held
        .as_ref()
        .is_some_and(|h| Weak::ptr_eq(&Arc::downgrade(h), helper));
    if same {
        held.take();
    }
    same
}

fn reap(state: &Conversation) {
    let child = state.child.lock().unwrap().take();
    if let Some(mut c) = child {
        std::thread::spawn(move || {
            let _ = c.wait();
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::endpoint::Endpointer;

    #[test]
    fn parses_the_lines_that_drive_the_endpointer() {
        assert!(matches!(
            parse_helper_line(r#"{"t":"ready"}"#),
            HelperLine::Ready
        ));
        assert!(
            matches!(parse_helper_line(r#"{"t":"partial","text":"hi"}"#), HelperLine::Partial(t) if t == "hi")
        );
        assert!(
            matches!(parse_helper_line(r#"{"t":"final","text":"hi there"}"#), HelperLine::Final(t) if t == "hi there")
        );
        assert!(
            matches!(parse_helper_line(r#"{"t":"level","peak":0.25}"#), HelperLine::Level(p) if (p - 0.25).abs() < 1e-6)
        );
        assert!(matches!(
            parse_helper_line(r#"{"t":"state","muted":true}"#),
            HelperLine::Muted
        ));
        // Only the muted-true state line matters here; the rest (phase lines,
        // the voice-processing notice, an unmute) carry nothing the endpointer
        // acts on and must stay inert.
        assert!(matches!(
            parse_helper_line(r#"{"t":"state","muted":false}"#),
            HelperLine::Other
        ));
        assert!(matches!(
            parse_helper_line(r#"{"t":"state","phase":"authorizing"}"#),
            HelperLine::Other
        ));
        // What the helper says of Arslan's own speech decides nothing here, and a level without his part (muted) is
        // not a silence of his.
        for line in [
            r#"{"t":"speaking","n":7,"s":2}"#,
            r#"{"t":"quiet"}"#,
            r#"{"t":"stopped","n":7,"s":2,"by":"voice"}"#,
            r#"{"t":"state","hearing":false}"#,
            r#"{"t":"level","out":0.3}"#,
        ] {
            assert!(
                matches!(parse_helper_line(line), HelperLine::Other),
                "{line}"
            );
        }
        assert!(
            matches!(parse_helper_line(r#"{"t":"level","peak":0.25,"out":0.9}"#), HelperLine::Level(p) if (p - 0.25).abs() < 1e-6),
            "how loud Arslan is must not count as his voice"
        );
        assert!(matches!(parse_helper_line("not json"), HelperLine::Other));
        assert!(
            matches!(parse_helper_line(r#"{"t":"partial"}"#), HelperLine::Other),
            "a partial without text is not a partial"
        );
    }

    #[test]
    fn drive_asks_to_end_exactly_once_per_utterance() {
        let mut ep = Endpointer::new(900);
        assert!(!drive(&mut ep, &HelperLine::Ready, 0));
        assert!(!drive(&mut ep, &HelperLine::Level(0.5), 100));
        assert!(!drive(&mut ep, &HelperLine::Partial("open".into()), 300));
        assert!(!drive(&mut ep, &HelperLine::Level(0.5), 400));
        assert!(!drive(&mut ep, &HelperLine::Level(0.01), 1_200));
        assert!(
            drive(&mut ep, &HelperLine::Level(0.01), 1_300),
            "900 ms after the last voice"
        );
        // Until the helper re-arms (Ready), the same silence must not ask again.
        assert!(!drive(&mut ep, &HelperLine::Level(0.01), 1_400));
        assert!(!drive(&mut ep, &HelperLine::Final("open".into()), 1_500));
        // Ready resets: a new utterance starts from nothing.
        assert!(!drive(&mut ep, &HelperLine::Ready, 1_600));
        assert!(!drive(&mut ep, &HelperLine::Level(0.01), 3_000));
    }

    #[test]
    fn a_lost_line_ends_its_own_helper_and_no_later_one() {
        let first = Arc::new(Mutex::new(Vec::<u8>::new()));
        let line = Arc::downgrade(&first);
        let held = Mutex::new(Some(first));
        assert!(let_go(&held, &line));
        assert!(line.upgrade().is_none(), "its input is closed");
        assert!(!let_go(&held, &line));
        *held.lock().unwrap() = Some(Arc::new(Mutex::new(Vec::new())));
        assert!(!let_go(&held, &line), "a new call goes on");
        assert!(held.lock().unwrap().is_some());
    }

    /// A mute must throw away the half-heard fragment that was in flight.
    ///
    /// The mic goes quiet exactly when the reply starts playing. Without this,
    /// the partial captured in the instant before the mute keeps `has_text`
    /// set, the level meter goes silent (it is muted), and the first silence
    /// check after unmuting fires `end_utterance` — sending a fragment the
    /// user never finished saying, attributed to a turn that is already over.
    #[test]
    fn a_mute_resets_the_endpointer_so_a_stale_fragment_cannot_fire() {
        let mut ep = Endpointer::new(900);
        assert!(!drive(&mut ep, &HelperLine::Ready, 0));
        assert!(!drive(&mut ep, &HelperLine::Level(0.5), 100));
        assert!(!drive(&mut ep, &HelperLine::Partial("x".into()), 200));
        assert!(!drive(&mut ep, &HelperLine::Muted, 300));
        assert!(
            !drive(&mut ep, &HelperLine::Level(0.01), 5_300),
            "the fragment captured before the mute must not end an utterance five seconds later"
        );
    }

    #[test]
    fn hanging_up_closes_the_helpers_input_and_says_why_once() {
        let helper = Arc::new(Mutex::new(Vec::<u8>::new()));
        let weak = Arc::downgrade(&helper);
        let held = Mutex::new(Some(helper));
        let mut said = Vec::new();
        assert!(hung_up(&held, "window", |line| said.push(line)));
        assert!(weak.upgrade().is_none(), "the microphone goes with it");
        assert!(!hung_up(&held, "window", |line| said.push(line)));
        assert_eq!(said, [r#"{"t":"hangup","why":"window"}"#]);
    }

    #[test]
    fn every_line_names_its_call() {
        for line in [r#"{"t":"ended"}"#, r#"{"t": "words", "text": "a {b}"}"#] {
            let sent: serde_json::Value = serde_json::from_str(&of_call(7, line)).unwrap();
            let mut said: serde_json::Value = serde_json::from_str(line).unwrap();
            said["call"] = 7.into();
            assert_eq!(sent, said);
        }
        assert_eq!(of_call(7, "a stray word"), "a stray word");
    }

    #[test]
    fn the_menu_bar_shows_how_long_the_microphone_is_open() {
        assert_eq!(clock(0), "0:00");
        assert_eq!(clock(65), "1:05");
        assert_eq!(clock(3_661), "61:01");
    }

    #[test]
    fn the_second_ear_gets_only_the_whole_pinned_file() {
        let home = std::env::temp_dir().join(format!("arslan-hearing-{}", std::process::id()));
        let path = home.join("Library/Application Support/Arslan").join(MODEL);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        assert_eq!(hearing_model(&home), None, "nothing downloaded");
        let file = std::fs::File::create(&path).unwrap();
        file.set_len(MODEL_BYTES - 1).unwrap();
        assert_eq!(hearing_model(&home), None, "cut short");
        file.set_len(MODEL_BYTES).unwrap(); // a hole: it takes no room on the disk
        assert_eq!(hearing_model(&home), Some(path.clone()));
        let elsewhere = home.join("elsewhere");
        std::fs::rename(&path, &elsewhere).unwrap();
        std::os::unix::fs::symlink(&elsewhere, &path).unwrap();
        assert_eq!(hearing_model(&home), None, "a link");
        std::fs::remove_dir_all(&home).unwrap();
    }

    #[test]
    fn the_event_name_is_the_one_the_webview_listens_on() {
        assert_eq!(EVENT, "voice://conv");
    }

    /// `/bin/cat` stands in for the voice helper here: it echoes whatever it
    /// reads on stdin back to stdout, and — critically for this test — exits
    /// on stdin EOF, exactly like the contract `pump` relies on. This proves
    /// the full lifecycle: `pump` forwards lines it reads, and dropping the
    /// *last* strong reference to stdin (not killing anything) is enough to
    /// end the helper, end `pump`'s read loop, and emit `{"t":"ended"}`.
    ///
    /// This is the assertion that fails against the pre-fix `pump` (which
    /// upgraded the `Weak` once and held the `Arc` for the whole loop, just
    /// like the old reader thread's captured `Arc` clone): holding a second
    /// strong reference keeps the fd open, `cat` never sees EOF, and the
    /// thread never finishes within the deadline.
    #[test]
    fn dropping_the_last_stdin_reference_ends_the_pump_and_emits_ended() {
        use std::time::Duration;

        let mut child = Command::new("/bin/cat")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .expect("spawn /bin/cat");
        let stdout = child.stdout.take().expect("cat has stdout");
        let stdin = Arc::new(Mutex::new(child.stdin.take().expect("cat has stdin")));
        let weak = Arc::downgrade(&stdin);

        let lines: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
        let lines_for_emit = lines.clone();
        let handle = std::thread::spawn(move || {
            pump(stdout, weak, 900, move |line| {
                lines_for_emit.lock().unwrap().push(line);
            });
        });

        // Write through the Arc, proving `pump` forwards what it reads back
        // (cat echoes it verbatim).
        {
            let mut s = stdin.lock().unwrap();
            writeln!(s, r#"{{"t":"ready"}}"#).unwrap();
            s.flush().unwrap();
        }
        let deadline = Instant::now() + Duration::from_secs(2);
        loop {
            if lines
                .lock()
                .unwrap()
                .iter()
                .any(|l| l == r#"{"t":"ready"}"#)
            {
                break;
            }
            assert!(
                Instant::now() < deadline,
                "cat never echoed the line back within 2s"
            );
            std::thread::sleep(Duration::from_millis(20));
        }

        // Drop the only strong reference left. This must close the fd, cat
        // must see EOF and exit, cat's stdout must then EOF, and `pump`'s
        // read loop must end.
        drop(stdin);

        let deadline = Instant::now() + Duration::from_secs(3);
        while !handle.is_finished() {
            assert!(
                Instant::now() < deadline,
                "pump thread never ended within 3s after the last stdin reference was dropped"
            );
            std::thread::sleep(Duration::from_millis(20));
        }
        handle.join().expect("pump thread panicked");

        let collected = lines.lock().unwrap();
        assert_eq!(
            collected.last().map(String::as_str),
            Some(r#"{"t":"ended"}"#),
            "pump must emit ended once its read loop ends"
        );

        let _ = child.wait();
    }

    /// When the state's `Arc` is already gone before `end_utterance` would
    /// be written (e.g. a stop raced the reader), `pump` must not panic — it
    /// just skips the write, since there is nothing left to write to.
    #[test]
    fn pump_does_not_panic_when_stdin_is_already_gone() {
        let stdin: Arc<Mutex<Vec<u8>>> = Arc::new(Mutex::new(Vec::new()));
        let weak = Arc::downgrade(&stdin);
        drop(stdin); // the only strong reference is gone before pump ever runs

        // ready arms the endpointer's partial; a loud level marks voice; the
        // next line (silence_ms: 0) is due immediately, so `drive` returns
        // true and `pump` must try — and fail — to upgrade the Weak.
        let script = concat!(
            "{\"t\":\"ready\"}\n",
            "{\"t\":\"partial\",\"text\":\"hi\"}\n",
            "{\"t\":\"level\",\"peak\":0.5}\n",
            "{\"t\":\"level\",\"peak\":0.0}\n",
        );
        let reader = std::io::Cursor::new(script.as_bytes());

        let lines: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
        let lines_for_emit = lines.clone();
        pump(reader, weak, 0, move |line| {
            lines_for_emit.lock().unwrap().push(line);
        });

        assert_eq!(
            lines.lock().unwrap().last().map(String::as_str),
            Some(r#"{"t":"ended"}"#)
        );
    }
}
