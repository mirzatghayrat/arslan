//! Resident mode (0.1.41): closing the main window hides it and Arslan keeps
//! working from the menu bar. Explicit quits — ⌘Q, the app menu, the menu-bar
//! "Quit Arslan", logout, an update restart — still stop the backend exactly
//! as before (see the RunEvent handler in lib.rs).
//!
//! The shell learns what is going on from one narrow, authenticated loopback
//! endpoint (`GET /api/v1/desktop/status`) and uses it for three things only:
//! the menu-bar status line, a sleep assertion while work is in flight, and
//! native notifications while the window is not in front. Nothing here
//! approves, starts or cancels work; a confirmation card still waits for the
//! user in the window, with its existing timeout.

use serde::Deserialize;
use std::io::{Read, Write};
use std::sync::atomic::{AtomicU16, AtomicU64, Ordering};
use std::time::Duration;
use tauri::Manager;

use crate::native_locale;

pub const TRAY_ID: &str = "arslan";
pub const MENU_OPEN: &str = "tray-open";
pub const MENU_QUIT: &str = "tray-quit";
pub const MENU_STATUS: &str = "tray-status";
/// 0.1.53: stop every Arslan Hands action (the island has the same button).
pub const MENU_STOP_HANDS: &str = "tray-stop-hands";
/// Emitted to the main webview when a notification is clicked.
pub const OPEN_CONVERSATION_EVENT: &str = "open-conversation";
/// SUB5a: emitted with a task id when the notification of a task paused because
/// its conversation was deleted is clicked: the Scheduled page shows the task.
pub const OPEN_SCHEDULED_TASK_EVENT: &str = "open-scheduled-task";
/// The reason of a scheduled_paused whose task's conversation was deleted.
const CONVERSATION_DELETED: &str = "conversation_deleted";
const POLL_EVERY: Duration = Duration::from_secs(2);
/// Consecutive failed polls after which a held sleep assertion is dropped:
/// a backend that cannot be reached cannot be doing work worth staying up for.
const RELEASE_AFTER_FAILURES: u32 = 3;

// ── pure decisions (unit-tested) ─────────────────────────────────────────────

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CloseAction {
    /// Hide the window; the backend keeps running.
    Hide,
    /// FS1 (v0.1.64): the main window is in macOS full screen, which is a
    /// Space of its own. Hidden there, it leaves that Space empty and the
    /// screen black until Arslan quits (user report, 2026-10-28). Leave full
    /// screen first, and hide once AppKit says the exit has finished.
    LeaveFullScreenThenHide,
    /// Let the window close as it always did.
    Close,
}

/// Only the main window hides. The launch screen and recovery windows close
/// normally, so a failed boot still quits when its window is closed.
pub fn close_action(label: &str, full_screen: bool) -> CloseAction {
    match (label == crate::MAIN_LABEL, full_screen) {
        (false, _) => CloseAction::Close,
        (true, true) => CloseAction::LeaveFullScreenThenHide,
        (true, false) => CloseAction::Hide,
    }
}

/// FS1: what to do with a close that left full screen and waits to hide.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PendingHide {
    Hide,
    /// No close is waiting, or this signal belongs to an earlier close.
    Ignore,
    /// Still in full screen at the deadline: stop waiting and leave the window
    /// shown. Hiding it now would bring the black screen back; the user can
    /// close it again.
    GiveUp,
}

/// AppKit finished taking the main window out of full screen. `pending` is the
/// id of the close that waits (0: none). The user leaving full screen with the
/// green button posts the same notification, with nothing waiting.
pub fn after_full_screen_exit(pending: u64) -> PendingHide {
    if pending == 0 {
        PendingHide::Ignore
    } else {
        PendingHide::Hide
    }
}

/// The deadline armed by close `armed` has passed. A later close re-arms its
/// own deadline, and opening the window again clears `pending`.
pub fn at_deadline(pending: u64, armed: u64, still_full_screen: bool) -> PendingHide {
    if pending == 0 || pending != armed {
        PendingHide::Ignore
    } else if still_full_screen {
        PendingHide::GiveUp
    } else {
        PendingHide::Hide // out of full screen, but the notification never came
    }
}

#[derive(Debug, Default, Clone, PartialEq, Eq, Deserialize)]
pub struct Event {
    pub id: u64,
    pub kind: String,
    #[serde(default)]
    pub conversation_id: Option<String>,
    #[serde(default)]
    pub outcome: Option<String>,
    #[serde(default)]
    pub task_name: Option<String>,
    #[serde(default)]
    pub task_id: Option<u64>,
    /// A code, only on a scheduled_paused that is not the failures in a row.
    #[serde(default)]
    pub reason: Option<String>,
    /// INB9-a: how many items (👀) a background job's acceptance sheet left for
    /// the user to look at. A count only; the backend sends it only when > 0.
    #[serde(default)]
    pub glance: Option<u32>,
    /// A one-time task that ran at its time: that time on this Mac's clock, as the
    /// backend words it ("15:30", or "2026-12-31 15:30" on another day). Missing (an
    /// older backend, a repeating task, a run started by hand): the usual words.
    #[serde(default)]
    pub due: Option<String>,
    /// It ran late, by the backend's own rule. Only read with `due`.
    #[serde(default)]
    pub late: bool,
}

impl Event {
    /// SUB5a: a task paused because its conversation was deleted.
    fn paused_on_a_deleted_conversation(&self) -> bool {
        self.kind == "scheduled_paused" && self.reason.as_deref() == Some(CONVERSATION_DELETED)
    }
}

#[derive(Debug, Default, Clone, PartialEq, Eq, Deserialize)]
pub struct Status {
    #[serde(default)]
    pub cursor: u64,
    #[serde(default)]
    pub working: u32,
    #[serde(default)]
    pub awaiting: u32,
    #[serde(default)]
    pub events: Vec<Event>,
    /// Missing means OFF: never hold the Mac awake on a malformed answer.
    #[serde(default)]
    pub keep_awake: bool,
    #[serde(default)]
    pub notifications: bool,
    /// Inside the user's quiet hours. Missing means not quiet.
    #[serde(default)]
    pub quiet_hours: bool,
    /// Settings › iPhone switch: run the Arslan Bridge. Missing means OFF.
    #[serde(default)]
    pub phone_bridge: bool,
}

/// Hold a sleep assertion only while work is actually in flight and the user
/// has not turned it off. Waiting for a confirmation is not work.
pub fn want_sleep_assertion(status: &Status) -> bool {
    status.keep_awake && status.working > 0
}

/// Notify only when the user cannot already see the window.
pub fn should_notify(enabled: bool, window_visible: bool, window_focused: bool) -> bool {
    enabled && !(window_visible && window_focused)
}

/// During quiet hours an approval card doesn't pop. It shows on the badge and on Progress, and if nobody
/// answers in 30 minutes it stops waiting, and Progress lists it. Everything else still notifies, "done"
/// included. A pairing request has no conversation and isn't a card: the user just asked for it, with the
/// phone in their hand.
pub fn hushed(status: &Status, event: &Event) -> bool {
    status.quiet_hours && event.kind == "approval_needed" && event.conversation_id.is_some()
}

/// The events not seen yet. The first poll adopts the backend's history
/// without notifying. A backend whose cursor went BACKWARDS was restarted:
/// its ids start over, so everything it holds happened after the restart and
/// is new — filtering by the old cursor would silently drop all of it.
pub fn fresh_events(previous: Option<u64>, status: &Status) -> Vec<&Event> {
    match previous {
        None => Vec::new(),
        Some(seen) if status.cursor < seen => status.events.iter().collect(),
        Some(seen) => status.events.iter().filter(|e| e.id > seen).collect(),
    }
}

/// Why an event of this poll isn't posted, or None: it is.
pub fn held_back(
    status: &Status,
    visible: bool,
    focused: bool,
    event: &Event,
) -> Option<&'static str> {
    if !status.notifications {
        Some("off")
    } else if !should_notify(true, visible, focused) {
        Some("in_front")
    } else if hushed(status, event) {
        Some("quiet_hours")
    } else {
        None
    }
}

pub fn status_line(locale: &str, status: &Status, holding_sleep: bool) -> String {
    let mut line = if status.awaiting > 0 {
        native_locale::text(locale, "tray_awaiting").replace("{n}", &status.awaiting.to_string())
    } else if status.working > 0 {
        native_locale::text(locale, "tray_working").replace("{n}", &status.working.to_string())
    } else {
        native_locale::text(locale, "tray_idle")
    };
    if holding_sleep {
        line.push_str(" · ");
        line.push_str(&native_locale::text(locale, "tray_keeping_awake"));
    }
    line
}

/// Title and body for one event, or None when it should not notify. Text is
/// only ever a fixed phrase plus a scheduled task's user-chosen name: a
/// notification can be read on a locked screen, so no message content.
pub fn notification(locale: &str, event: &Event) -> Option<(String, String)> {
    let name = event.task_name.as_deref().unwrap_or("");
    // A one-time task is often a reminder: "done" would say that the errand is.
    if let ("scheduled_finished", Some("ok"), Some(due)) = (
        event.kind.as_str(),
        event.outcome.as_deref(),
        event.due.as_deref(),
    ) {
        let key = if event.late {
            "notify_scheduled_once_late_title"
        } else {
            "notify_scheduled_once_title"
        };
        let title = native_locale::text(locale, key).replace("{due}", due);
        return Some((title, name.to_string()));
    }
    let key = match (event.kind.as_str(), event.outcome.as_deref()) {
        // INB9-a: done, with items on its acceptance sheet left to look at.
        ("turn_finished", Some("ok")) if event.glance.is_some_and(|n| n > 0) => {
            "notify_done_glance"
        }
        ("turn_finished", Some("ok")) => "notify_done",
        ("turn_finished", Some("error" | "needs_review")) => "notify_attention",
        ("approval_needed", _) => "notify_approval",
        ("scheduled_finished", Some("ok")) => "notify_scheduled_done",
        ("scheduled_finished", Some("error")) => "notify_scheduled_failed",
        // SUB5a: the Scheduled page's words for this pause, not "failed several times in a row".
        ("scheduled_paused", _) if event.paused_on_a_deleted_conversation() => {
            "notify_scheduled_paused_deleted"
        }
        ("scheduled_paused", _) => "notify_scheduled_paused",
        _ => return None,
    };
    let count = event.glance.unwrap_or(0).to_string();
    Some((
        native_locale::text(locale, &format!("{key}_title")),
        native_locale::text(locale, &format!("{key}_body"))
            .replace("{name}", name)
            .replace("{n}", &count),
    ))
}

/// Parse a raw HTTP/1.1 response from the status endpoint.
pub fn parse_response(raw: &str) -> Option<Status> {
    if !(raw.starts_with("HTTP/1.1 200") || raw.starts_with("HTTP/1.0 200")) {
        return None;
    }
    let (_, body) = raw.split_once("\r\n\r\n")?;
    serde_json::from_str(body).ok()
}

/// A notification's identifier carries the conversation to open on click; for a
/// task paused because its conversation was deleted, the task instead (SUB5a):
/// the click shows it on the Scheduled page and never opens that conversation.
pub fn notification_id(event: &Event) -> String {
    if let (true, Some(task)) = (event.paused_on_a_deleted_conversation(), event.task_id) {
        return format!("arslan-task|{}|{}", event.id, task);
    }
    format!(
        "arslan|{}|{}",
        event.id,
        event.conversation_id.as_deref().unwrap_or("")
    )
}

/// The scheduled task a clicked notification shows, if its identifier names one.
pub fn task_from_id(identifier: &str) -> Option<u64> {
    let mut parts = identifier.splitn(3, '|');
    if parts.next()? != "arslan-task" {
        return None;
    }
    parts.next()?.parse::<u64>().ok()?;
    parts.next()?.parse::<u64>().ok().filter(|task| *task > 0)
}

/// The event a notification was made of, from its identifier.
pub fn event_from_id(identifier: &str) -> Option<u64> {
    identifier.split('|').nth(1)?.parse().ok()
}

pub fn conversation_from_id(identifier: &str) -> Option<String> {
    let mut parts = identifier.splitn(3, '|');
    if parts.next()? != "arslan" {
        return None;
    }
    parts.next()?.parse::<u64>().ok()?;
    Some(parts.next()?.to_string()).filter(|cid| !cid.is_empty())
}

// ── runtime ──────────────────────────────────────────────────────────────────

/// The backend's port, once it is up (for the menu's Stop).
static BACKEND_PORT: AtomicU16 = AtomicU16::new(0);

/// The butler's records (docs/specs/2026-12-23-butler.md, 3.1): one thing only the shell knows, for the backend to write
/// down. A kind, an id (a notification's, or a version) and a word, all from the backend's closed lists; never text.
pub fn event_request(port: u16, token: Option<&str>, kind: &str, id: &str, word: &str) -> String {
    let auth = token
        .map(|t| format!("Authorization: Bearer {t}\r\n"))
        .unwrap_or_default();
    let body = serde_json::json!({ "kind": kind, "id": id, "word": word }).to_string();
    format!(
        "POST /api/v1/desktop/event HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{auth}Content-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
}

/// Tell the backend now, and wait for it at most this long twice (to connect, to answer): what comes next may end it.
/// Whatever fails, nothing is told.
pub fn report_now(kind: &str, id: &str, word: &str) {
    const AT_MOST: Duration = Duration::from_millis(300);
    let port = BACKEND_PORT.load(Ordering::SeqCst);
    if port == 0 {
        return;
    }
    let addr = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    if let Ok(mut stream) = std::net::TcpStream::connect_timeout(&addr, AT_MOST) {
        let _ = stream.set_read_timeout(Some(AT_MOST));
        let token = crate::read_api_token();
        let request = event_request(port, token.as_deref(), kind, id, word);
        let _ = stream.write_all(request.as_bytes());
        let _ = stream.read(&mut [0u8; 64]);
    }
}

/// Tell the backend, off this thread. A click can start the app: then once the backend is up, within a minute.
pub fn report(kind: &'static str, id: String, word: &'static str) {
    std::thread::spawn(move || {
        for _ in 0..60 {
            if BACKEND_PORT.load(Ordering::SeqCst) != 0 {
                return report_now(kind, &id, word);
            }
            std::thread::sleep(Duration::from_secs(1));
        }
    });
}

pub fn backend_port() -> u16 {
    BACKEND_PORT.load(Ordering::SeqCst)
}

/// The request the menu's "Stop Arslan's hands" sends: the same authenticated
/// endpoint as the island's Stop button.
pub fn stop_hands_request(port: u16, token: Option<&str>) -> String {
    let auth = token
        .map(|t| format!("Authorization: Bearer {t}\r\n"))
        .unwrap_or_default();
    format!(
        "POST /api/v1/hands/stop HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{auth}Content-Length: 0\r\nConnection: close\r\n\r\n"
    )
}

/// "Stop Arslan's hands": every Hands action stops now. Off the main thread.
pub fn stop_hands() {
    let port = BACKEND_PORT.load(Ordering::SeqCst);
    if port == 0 {
        return;
    }
    std::thread::spawn(move || {
        let token = crate::read_api_token();
        let addr = std::net::SocketAddr::from(([127, 0, 0, 1], port));
        if let Ok(mut stream) = std::net::TcpStream::connect_timeout(&addr, Duration::from_secs(1))
        {
            let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
            let _ = stream.write_all(stop_hands_request(port, token.as_deref()).as_bytes());
            let mut reply = String::new();
            let _ = stream.read_to_string(&mut reply);
        }
    });
}

fn fetch_status(port: u16, token: Option<&str>, after: u64) -> Option<Status> {
    let addr = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = std::net::TcpStream::connect_timeout(&addr, Duration::from_secs(1)).ok()?;
    stream.set_read_timeout(Some(Duration::from_secs(3))).ok()?;
    let auth = token
        .map(|t| format!("Authorization: Bearer {t}\r\n"))
        .unwrap_or_default();
    let request = format!(
        "GET /api/v1/desktop/status?after={after} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{auth}Connection: close\r\n\r\n"
    );
    stream.write_all(request.as_bytes()).ok()?;
    let mut raw = String::new();
    stream.read_to_string(&mut raw).ok()?;
    parse_response(&raw)
}

/// Show and focus the main window (Dock click, menu-bar "Open", notification click).
/// FS1: a close from full screen hides the window only after it has left full
/// screen, so it comes back as an ordinary window on the current desktop.
pub fn show_main(app: &tauri::AppHandle) {
    // The user wants the window: a close still waiting to hide it is void.
    PENDING_HIDE.store(0, Ordering::SeqCst);
    if let Some(window) = app.get_webview_window(crate::MAIN_LABEL) {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

// ── FS1: closing from full screen ────────────────────────────────────────────

/// How long a close waits for macOS to finish leaving full screen; the exit
/// animation takes about a second.
const FULL_SCREEN_EXIT_DEADLINE: Duration = Duration::from_secs(3);
/// The id of the close waiting to hide the main window; 0 when none is.
static PENDING_HIDE: AtomicU64 = AtomicU64::new(0);
static NEXT_CLOSE: AtomicU64 = AtomicU64::new(1);

/// Whether the window is in macOS full screen (always false elsewhere).
pub fn in_full_screen(window: &tauri::Window) -> bool {
    full_screen::is_on(window)
}

/// Main thread, from CloseRequested. Leave full screen now; hide when AppKit
/// reports the exit finished (`full_screen::watch`), or at the deadline.
pub fn leave_full_screen_then_hide(window: &tauri::Window) {
    let id = NEXT_CLOSE.fetch_add(1, Ordering::SeqCst);
    PENDING_HIDE.store(id, Ordering::SeqCst);
    let _ = window.set_fullscreen(false);
    let window = window.clone();
    std::thread::spawn(move || {
        std::thread::sleep(FULL_SCREEN_EXIT_DEADLINE);
        let app = window.app_handle().clone();
        let _ = app.run_on_main_thread(move || {
            let pending = PENDING_HIDE.load(Ordering::SeqCst);
            finish_pending_hide(&window, at_deadline(pending, id, in_full_screen(&window)));
        });
    });
}

/// Main thread, once the main window exists: follow its full-screen exits.
pub fn watch_main_full_screen(app: &tauri::AppHandle) {
    if let Some(main) = app.get_webview_window(crate::MAIN_LABEL) {
        full_screen::watch(&main.as_ref().window());
    }
}

fn full_screen_exited(window: &tauri::Window) {
    finish_pending_hide(
        window,
        after_full_screen_exit(PENDING_HIDE.load(Ordering::SeqCst)),
    );
}

fn finish_pending_hide(window: &tauri::Window, step: PendingHide) {
    match step {
        PendingHide::Ignore => {}
        PendingHide::GiveUp => PENDING_HIDE.store(0, Ordering::SeqCst),
        PendingHide::Hide => {
            PENDING_HIDE.store(0, Ordering::SeqCst);
            // It could still be seen while it left full screen, and he may have called from it.
            crate::voice::hang_up(window.app_handle(), "window");
            let _ = window.hide();
        }
    }
}

#[cfg(target_os = "macos")]
mod full_screen {
    use block2::RcBlock;
    use objc2::runtime::AnyObject;
    use objc2_app_kit::{NSWindow, NSWindowDidExitFullScreenNotification, NSWindowStyleMask};
    use objc2_foundation::{NSNotification, NSNotificationCenter};
    use std::ptr::NonNull;

    fn ns_window(window: &tauri::Window) -> Option<&NSWindow> {
        let ptr = window.ns_window().ok()? as *const NSWindow;
        // Owned by the tauri window, which outlives every main-thread call here.
        unsafe { ptr.as_ref() }
    }

    /// AppKit's own flag, not tao's: tao clears its flag the moment an exit is
    /// requested, so `is_fullscreen()` already says false during the exit
    /// animation, while the window is still on its full-screen Space.
    pub fn is_on(window: &tauri::Window) -> bool {
        ns_window(window).is_some_and(|ns| ns.styleMask().contains(NSWindowStyleMask::FullScreen))
    }

    /// Call back when AppKit has finished taking the window out of full screen
    /// (NSWindowDidExitFullScreenNotification: the end of the animation, not the
    /// request, and not a resize during it).
    pub fn watch(window: &tauri::Window) {
        let Some(ns) = ns_window(window) else {
            return;
        };
        let object: &AnyObject = ns.as_ref();
        let owner = window.clone();
        let block =
            RcBlock::new(move |_: NonNull<NSNotification>| super::full_screen_exited(&owner));
        let center = NSNotificationCenter::defaultCenter();
        // SAFETY: a notification name and the window it is about; with no
        // queue the block runs on the posting thread, which for window
        // notifications is the main thread.
        let observer = unsafe {
            center.addObserverForName_object_queue_usingBlock(
                Some(NSWindowDidExitFullScreenNotification),
                Some(object),
                None,
                &block,
            )
        };
        // The main window lives as long as the app, and so does this observer.
        std::mem::forget(observer);
    }
}

#[cfg(not(target_os = "macos"))]
mod full_screen {
    pub fn is_on(window: &tauri::Window) -> bool {
        window.is_fullscreen().unwrap_or(false)
    }
    pub fn watch(_window: &tauri::Window) {}
}

pub struct TrayStatus(pub tauri::menu::MenuItem<tauri::Wry>);

pub const TRAY_ICON: &[u8] = include_bytes!("../icons/tray-template@2x.png");

pub fn tray_icon(tray: &tauri::tray::TrayIcon, png: &[u8]) {
    if let Ok(icon) = tauri::image::Image::from_bytes(png) {
        let _ = tray.set_icon_with_as_template(Some(icon), true);
    }
}

/// Build the menu-bar item. Called once on the main thread during setup.
pub fn install_tray(app: &tauri::AppHandle) -> tauri::Result<()> {
    use tauri::menu::{MenuBuilder, MenuItem, PredefinedMenuItem};
    let locale = native_locale::selected();
    let status = MenuItem::with_id(
        app,
        MENU_STATUS,
        native_locale::text(locale, "tray_idle"),
        false,
        None::<&str>,
    )?;
    let open = MenuItem::with_id(
        app,
        MENU_OPEN,
        native_locale::text(locale, "tray_open"),
        true,
        None::<&str>,
    )?;
    let stop_hands = MenuItem::with_id(
        app,
        MENU_STOP_HANDS,
        native_locale::text(locale, "tray_stop_hands"),
        true,
        None::<&str>,
    )?;
    let quit = MenuItem::with_id(
        app,
        MENU_QUIT,
        native_locale::text(locale, "tray_quit"),
        true,
        None::<&str>,
    )?;
    let menu = MenuBuilder::new(app)
        .item(&status)
        .item(&PredefinedMenuItem::separator(app)?)
        .item(&open)
        .item(&stop_hands)
        .item(&quit)
        .build()?;
    tauri::tray::TrayIconBuilder::with_id(TRAY_ID)
        .icon(tauri::image::Image::from_bytes(TRAY_ICON)?)
        .icon_as_template(true)
        .tooltip("Arslan")
        .menu(&menu)
        .show_menu_on_left_click(true)
        .build(app)?;
    app.manage(TrayStatus(status));
    Ok(())
}

/// Poll the backend for as long as the app lives. Started once the backend is up.
pub fn start(app: tauri::AppHandle, port: u16) {
    BACKEND_PORT.store(port, Ordering::SeqCst);
    std::thread::spawn(move || {
        let token = crate::read_api_token();
        let mut cursor: Option<u64> = None;
        let mut failures = 0u32;
        let mut sleep = power::Assertion::default();
        let mut bridge = crate::bridge::Supervisor::for_this_app();
        loop {
            match fetch_status(port, token.as_deref(), cursor.unwrap_or(0)) {
                Some(status) => {
                    failures = 0;
                    let locale = native_locale::selected();
                    let window = app.get_webview_window(crate::MAIN_LABEL);
                    let visible = window
                        .as_ref()
                        .and_then(|w| w.is_visible().ok())
                        .unwrap_or(false);
                    let focused = window
                        .as_ref()
                        .and_then(|w| w.is_focused().ok())
                        .unwrap_or(false);
                    for event in fresh_events(cursor, &status) {
                        let Some((title, body)) = notification(locale, event) else {
                            continue;
                        };
                        match held_back(&status, visible, focused, event) {
                            Some(why) => report("note_held", event.id.to_string(), why),
                            None => {
                                if notify::post(&notification_id(event), &title, &body) {
                                    report("note_shown", event.id.to_string(), "");
                                }
                            }
                        }
                    }
                    // Adopt the backend's cursor: history before we started, or
                    // before a backend restart, is never replayed.
                    cursor = Some(status.cursor);
                    sleep.hold(want_sleep_assertion(&status));
                    // Mobile bridge §6.1: one Bridge while the switch is on (an
                    // unreachable backend leaves it as it is).
                    bridge.tick(status.phone_bridge, port, token.as_deref());
                    if let Some(item) = app.try_state::<TrayStatus>() {
                        let _ = item.0.set_text(status_line(locale, &status, sleep.held()));
                    }
                }
                None => {
                    failures += 1;
                    if failures >= RELEASE_AFTER_FAILURES {
                        sleep.hold(false);
                    }
                }
            }
            crate::cat::tick(&app);
            std::thread::sleep(POLL_EVERY);
        }
    });
}

// ── macOS: sleep assertion ───────────────────────────────────────────────────

pub mod power {
    /// One IOKit "prevent idle system sleep" assertion, held or not. Never
    /// prevents display sleep and never fights lid-close or battery sleep.
    #[derive(Default)]
    pub struct Assertion {
        #[allow(dead_code)]
        id: Option<u32>,
    }

    impl Assertion {
        pub fn held(&self) -> bool {
            self.id.is_some()
        }

        #[cfg(target_os = "macos")]
        pub fn hold(&mut self, want: bool) {
            match (want, self.id) {
                (true, None) => self.id = macos::create(),
                (false, Some(id)) => {
                    macos::release(id);
                    self.id = None;
                }
                _ => {}
            }
        }

        #[cfg(not(target_os = "macos"))]
        pub fn hold(&mut self, _want: bool) {}
    }

    impl Drop for Assertion {
        fn drop(&mut self) {
            self.hold(false);
        }
    }

    #[cfg(target_os = "macos")]
    mod macos {
        use std::ffi::{c_char, c_void, CString};

        type CFStringRef = *const c_void;
        const UTF8: u32 = 0x0800_0100;
        const LEVEL_ON: u32 = 255;

        #[link(name = "CoreFoundation", kind = "framework")]
        extern "C" {
            fn CFStringCreateWithCString(
                alloc: *const c_void,
                s: *const c_char,
                encoding: u32,
            ) -> CFStringRef;
            fn CFRelease(cf: *const c_void);
        }

        #[link(name = "IOKit", kind = "framework")]
        extern "C" {
            fn IOPMAssertionCreateWithName(
                kind: CFStringRef,
                level: u32,
                name: CFStringRef,
                id: *mut u32,
            ) -> i32;
            fn IOPMAssertionRelease(id: u32) -> i32;
        }

        fn cf(text: &str) -> CFStringRef {
            let c = CString::new(text).expect("static text has no NUL");
            // SAFETY: a valid NUL-terminated UTF-8 string; the caller releases it.
            unsafe { CFStringCreateWithCString(std::ptr::null(), c.as_ptr(), UTF8) }
        }

        pub fn create() -> Option<u32> {
            let kind = cf("PreventUserIdleSystemSleep");
            let name = cf("Arslan is finishing a task");
            let mut id = 0u32;
            // SAFETY: both CFStrings are valid for the call and released after it.
            let status = unsafe { IOPMAssertionCreateWithName(kind, LEVEL_ON, name, &mut id) };
            unsafe {
                CFRelease(kind);
                CFRelease(name);
            }
            (status == 0).then_some(id)
        }

        pub fn release(id: u32) {
            // SAFETY: id came from a successful IOPMAssertionCreateWithName.
            unsafe {
                IOPMAssertionRelease(id);
            }
        }
    }
}

// ── macOS: native notifications ──────────────────────────────────────────────

#[cfg(not(target_os = "macos"))]
pub mod notify {
    pub fn install(_app: &tauri::AppHandle) {}
    pub fn post(_id: &str, _title: &str, _body: &str) -> bool {
        false
    }
}

#[cfg(target_os = "macos")]
pub mod notify {
    //! UNUserNotificationCenter through the objc2 runtime (already a
    //! dependency) and dynamic class lookup — no notification plugin. Only
    //! available to a bundled app: an unbundled dev binary has no bundle
    //! identifier and the center would raise, so notifications stay off there.

    use block2::{DynBlock, RcBlock};
    use objc2::rc::Retained;
    use objc2::runtime::{AnyClass, AnyObject, Bool, NSObject, NSObjectProtocol};
    use objc2::{define_class, msg_send, AnyThread};
    use std::ffi::{c_char, CStr, CString};
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::OnceLock;
    use tauri::Emitter;

    #[link(name = "UserNotifications", kind = "framework")]
    extern "C" {}

    static APP: OnceLock<tauri::AppHandle> = OnceLock::new();
    static READY: AtomicBool = AtomicBool::new(false);

    const ALERT_AND_SOUND: usize = (1 << 2) | (1 << 1);
    const PRESENT_BANNER_AND_LIST: usize = (1 << 4) | (1 << 3);

    define_class!(
        // SAFETY: NSObject has no subclassing requirements and this type has no Drop.
        #[unsafe(super(NSObject))]
        #[name = "ArslanNotificationDelegate"]
        struct Delegate;

        impl Delegate {
            #[unsafe(method(userNotificationCenter:didReceiveNotificationResponse:withCompletionHandler:))]
            fn did_receive(&self, _center: &AnyObject, response: &AnyObject, handler: &DynBlock<dyn Fn()>) {
                if let (Some(app), Some(identifier)) = (APP.get(), response_identifier(response)) {
                    super::show_main(app);
                    if let Some(event) = super::event_from_id(&identifier) {
                        super::report("note_clicked", event.to_string(), "");
                    }
                    if let Some(cid) = super::conversation_from_id(&identifier) {
                        let _ = app.emit_to(crate::MAIN_LABEL, super::OPEN_CONVERSATION_EVENT, cid);
                    } else if let Some(task) = super::task_from_id(&identifier) {
                        let _ = app.emit_to(crate::MAIN_LABEL, super::OPEN_SCHEDULED_TASK_EVENT, task);
                    }
                }
                handler.call(());
            }

            // The app can be frontmost with its only window hidden; without this
            // macOS would swallow the banner exactly when it is needed.
            #[unsafe(method(userNotificationCenter:willPresentNotification:withCompletionHandler:))]
            fn will_present(&self, _center: &AnyObject, _notification: &AnyObject, handler: &DynBlock<dyn Fn(usize)>) {
                handler.call((PRESENT_BANNER_AND_LIST,));
            }
        }

        unsafe impl NSObjectProtocol for Delegate {}
    );

    fn string(value: &AnyObject) -> Option<String> {
        // SAFETY: `value` is an NSString; UTF8String is valid while it lives.
        let ptr: *const c_char = unsafe { msg_send![value, UTF8String] };
        (!ptr.is_null()).then(|| {
            unsafe { CStr::from_ptr(ptr) }
                .to_string_lossy()
                .into_owned()
        })
    }

    fn ns_string(text: &str) -> Option<Retained<AnyObject>> {
        let c = CString::new(text.replace('\0', "")).ok()?;
        let class = AnyClass::get(c"NSString")?;
        // SAFETY: stringWithUTF8String: copies a valid NUL-terminated string.
        unsafe { msg_send![class, stringWithUTF8String: c.as_ptr()] }
    }

    fn response_identifier(response: &AnyObject) -> Option<String> {
        // SAFETY: a UNNotificationResponse → notification → request → identifier chain.
        unsafe {
            let notification: Option<Retained<AnyObject>> = msg_send![response, notification];
            let request: Option<Retained<AnyObject>> = msg_send![&*notification?, request];
            let identifier: Option<Retained<AnyObject>> = msg_send![&*request?, identifier];
            identifier.as_deref().and_then(string)
        }
    }

    fn center() -> Option<Retained<AnyObject>> {
        let class = AnyClass::get(c"UNUserNotificationCenter")?;
        // SAFETY: class method returning the shared center (bundled apps only).
        unsafe { msg_send![class, currentNotificationCenter] }
    }

    fn bundled() -> bool {
        let Some(class) = AnyClass::get(c"NSBundle") else {
            return false;
        };
        // SAFETY: NSBundle.mainBundle.bundleIdentifier, nil when unbundled.
        unsafe {
            let bundle: Option<Retained<AnyObject>> = msg_send![class, mainBundle];
            let Some(bundle) = bundle else { return false };
            let identifier: Option<Retained<AnyObject>> = msg_send![&*bundle, bundleIdentifier];
            identifier.is_some()
        }
    }

    /// Main thread, once, during setup: install the click delegate and ask for
    /// permission. A refusal only means no banners; the menu bar still shows state.
    pub fn install(app: &tauri::AppHandle) {
        if !bundled() || APP.set(app.clone()).is_err() {
            return;
        }
        let Some(center) = center() else { return };
        let delegate: Retained<Delegate> = unsafe { msg_send![Delegate::alloc(), init] };
        // SAFETY: the center keeps a weak reference; the delegate is leaked on
        // purpose so it lives as long as the process.
        unsafe {
            let _: () = msg_send![&*center, setDelegate: &*delegate];
        }
        std::mem::forget(delegate);
        let done = RcBlock::new(|_granted: Bool, _error: *mut AnyObject| {});
        // SAFETY: documented selector; the block is copied by the callee.
        unsafe {
            let _: () = msg_send![&*center, requestAuthorizationWithOptions: ALERT_AND_SOUND, completionHandler: &*done];
        }
        READY.store(true, Ordering::SeqCst);
    }

    /// Whether it was handed to macOS, which may still not show it (its own settings, a Focus).
    pub fn post(id: &str, title: &str, body: &str) -> bool {
        if !READY.load(Ordering::SeqCst) {
            return false;
        }
        objc2::rc::autoreleasepool(|_| {
            let (Some(center), Some(content_class), Some(request_class)) = (
                center(),
                AnyClass::get(c"UNMutableNotificationContent"),
                AnyClass::get(c"UNNotificationRequest"),
            ) else {
                return false;
            };
            let (Some(id), Some(title), Some(body)) =
                (ns_string(id), ns_string(title), ns_string(body))
            else {
                return false;
            };
            // SAFETY: documented UserNotifications selectors with valid objects;
            // a nil trigger delivers immediately, a nil completion handler is allowed.
            unsafe {
                let content: Option<Retained<AnyObject>> = msg_send![content_class, new];
                let Some(content) = content else { return false };
                let _: () = msg_send![&*content, setTitle: &*title];
                let _: () = msg_send![&*content, setBody: &*body];
                let request: Option<Retained<AnyObject>> = msg_send![
                    request_class,
                    requestWithIdentifier: &*id,
                    content: &*content,
                    trigger: None::<&AnyObject>
                ];
                let Some(request) = request else { return false };
                let _: () = msg_send![&*center, addNotificationRequest: &*request,
                    withCompletionHandler: None::<&DynBlock<dyn Fn(*mut AnyObject)>>];
            }
            true
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn event(id: u64, kind: &str, outcome: Option<&str>) -> Event {
        Event {
            id,
            kind: kind.into(),
            conversation_id: Some("c1".into()),
            outcome: outcome.map(Into::into),
            task_name: Some("Morning brief".into()),
            ..Event::default()
        }
    }

    /// SUB5a: what the backend sends when a task's conversation was deleted.
    fn paused_deleted(id: u64) -> Event {
        Event {
            conversation_id: None,
            task_id: Some(7),
            reason: Some("conversation_deleted".into()),
            ..event(id, "scheduled_paused", None)
        }
    }

    #[test]
    fn a_task_paused_on_a_deleted_conversation_says_so_and_opens_the_task() {
        let (_, failed) = notification("en", &event(1, "scheduled_paused", None)).unwrap();
        let (title, body) = notification("en", &paused_deleted(2)).unwrap();
        assert_eq!(
            title,
            native_locale::text("en", "notify_scheduled_paused_title")
        );
        assert_eq!(
            body,
            native_locale::text("en", "notify_scheduled_paused_deleted_body")
                .replace("{name}", "Morning brief")
        );
        assert!(body.contains("Morning brief") && body.contains("deleted") && body != failed);
        assert!(!body.contains("several times"));
        // A click shows the task, never a conversation.
        let id = notification_id(&paused_deleted(2));
        assert_eq!(
            (task_from_id(&id), conversation_from_id(&id)),
            (Some(7), None)
        );
        // Any other event keeps its conversation, and names no task.
        let other = notification_id(&event(3, "scheduled_paused", None));
        assert_eq!(
            (
                task_from_id(&other),
                conversation_from_id(&other).as_deref()
            ),
            (None, Some("c1"))
        );
        assert_eq!(task_from_id("arslan-task|x|7"), None);
        assert_eq!(task_from_id("arslan-task|2|"), None);
        assert_eq!(task_from_id("arslan-task|2|0"), None);
        assert_eq!(task_from_id("arslan|2|7"), None);
    }

    #[test]
    fn the_status_endpoints_reason_and_task_are_read() {
        let raw = "HTTP/1.1 200 OK\r\n\r\n{\"cursor\":2,\"events\":[{\"id\":2,\"kind\":\"scheduled_paused\",\"conversation_id\":null,\"outcome\":null,\"task_id\":7,\"at\":1,\"reason\":\"conversation_deleted\",\"task_name\":\"Morning brief\"}]}";
        let status = parse_response(raw).unwrap();
        assert_eq!(status.events, vec![paused_deleted(2)]);
    }

    #[test]
    fn only_the_main_window_hides() {
        assert_eq!(close_action(crate::MAIN_LABEL, false), CloseAction::Hide);
        assert_eq!(close_action(crate::SPLASH_LABEL, false), CloseAction::Close);
        assert_eq!(close_action("recovery", false), CloseAction::Close);
    }

    #[test]
    fn a_full_screen_main_window_leaves_full_screen_before_it_hides() {
        // FS1: hiding it in place left a black full-screen Space.
        assert_eq!(
            close_action(crate::MAIN_LABEL, true),
            CloseAction::LeaveFullScreenThenHide
        );
        assert_eq!(close_action(crate::SPLASH_LABEL, true), CloseAction::Close);
        assert_eq!(close_action("recovery", true), CloseAction::Close);
    }

    #[test]
    fn the_exit_notification_hides_only_a_waiting_close() {
        assert_eq!(after_full_screen_exit(7), PendingHide::Hide);
        // The green button posts the same notification with nothing waiting.
        assert_eq!(after_full_screen_exit(0), PendingHide::Ignore);
    }

    #[test]
    fn the_deadline_never_hides_a_window_still_in_full_screen() {
        assert_eq!(at_deadline(7, 7, true), PendingHide::GiveUp);
        assert_eq!(at_deadline(7, 7, false), PendingHide::Hide);
        // Already hidden by the notification, or reopened by the user.
        assert_eq!(at_deadline(0, 7, false), PendingHide::Ignore);
        // An earlier close's deadline does not decide a later close.
        assert_eq!(at_deadline(8, 7, false), PendingHide::Ignore);
        assert_eq!(at_deadline(8, 7, true), PendingHide::Ignore);
    }

    #[test]
    fn sleep_is_held_only_for_work_and_only_when_allowed() {
        let mut s = Status {
            keep_awake: true,
            working: 1,
            ..Status::default()
        };
        assert!(want_sleep_assertion(&s));
        s.working = 0;
        s.awaiting = 2; // waiting on the user is not work
        assert!(!want_sleep_assertion(&s));
        s.working = 1;
        s.keep_awake = false;
        assert!(!want_sleep_assertion(&s));
        let missing: Status = serde_json::from_str(r#"{"working": 3}"#).unwrap();
        assert!(
            !want_sleep_assertion(&missing),
            "a malformed answer must not keep the Mac awake"
        );
    }

    #[test]
    fn notifies_only_when_the_window_is_not_in_front() {
        assert!(should_notify(true, false, false)); // hidden
        assert!(should_notify(true, true, false)); // visible, another app in front
        assert!(!should_notify(true, true, true)); // the user is looking at it
        assert!(!should_notify(false, false, false)); // turned off
    }

    #[test]
    fn history_is_skipped_and_a_restarted_backend_is_not_lost() {
        let status = Status {
            cursor: 7,
            events: vec![
                event(6, "turn_finished", Some("ok")),
                event(7, "approval_needed", None),
            ],
            ..Status::default()
        };
        assert!(fresh_events(None, &status).is_empty()); // first poll adopts the cursor
        assert_eq!(
            fresh_events(Some(6), &status)
                .iter()
                .map(|e| e.id)
                .collect::<Vec<_>>(),
            vec![7]
        );
        // A restarted backend counts from 1 again: its events are all new.
        let restarted = Status {
            cursor: 2,
            events: vec![
                event(1, "turn_finished", Some("ok")),
                event(2, "approval_needed", None),
            ],
            ..Status::default()
        };
        assert_eq!(fresh_events(Some(40), &restarted).len(), 2);
    }

    #[test]
    fn notification_text_never_carries_message_content() {
        let done = notification("en", &event(1, "turn_finished", Some("ok"))).unwrap();
        assert!(!done.0.is_empty() && !done.0.contains("{"));
        assert!(notification("en", &event(1, "turn_finished", Some("cancelled"))).is_none());
        let (_, body) = notification("en", &event(1, "scheduled_finished", Some("ok"))).unwrap();
        assert!(
            body.contains("Morning brief"),
            "a scheduled task is named by its own label"
        );
        let (_, approval) = notification("zh", &event(1, "approval_needed", None)).unwrap();
        assert!(!approval.contains("Morning brief"));
        assert!(notification("en", &event(1, "unknown_kind", None)).is_none());
    }

    #[test]
    fn a_one_time_task_that_ran_is_titled_with_its_time_and_never_said_to_be_done() {
        let ran = |late| Event {
            due: Some("15:30".into()),
            late,
            ..event(1, "scheduled_finished", Some("ok"))
        };
        for locale in ["en", "zh", "ja", "es", "de", "fr"] {
            let (on_time, body) = notification(locale, &ran(false)).unwrap();
            let (late, late_body) = notification(locale, &ran(true)).unwrap();
            assert_eq!([body.as_str(), late_body.as_str()], ["Morning brief"; 2]);
            assert!(on_time.contains("15:30") && late.contains("15:30") && on_time != late);
            assert!(!on_time.contains('{') && !late.contains('{'));
        }
        assert_eq!(
            notification("en", &ran(false)).unwrap().0,
            "Scheduled for 15:30"
        );
        assert_eq!(notification("en", &ran(true)).unwrap().0, "Was due 15:30");
    }

    #[test]
    fn a_day_before_the_time_reads_well_in_every_title() {
        for (locale, on_time, was_due) in [
            (
                "en",
                "Scheduled for 2026-12-31 15:30",
                "Was due 2026-12-31 15:30",
            ),
            (
                "zh",
                "\u{5b9a}\u{4e8e} 2026-12-31 15:30",
                "\u{539f}\u{5b9a} 2026-12-31 15:30",
            ),
            (
                "ja",
                "2026-12-31 15:30 \u{306e}\u{4e88}\u{5b9a}",
                "2026-12-31 15:30 \u{306e}\u{4e88}\u{5b9a}\u{3067}\u{3057}\u{305f}",
            ),
            (
                "es",
                "Programada: 2026-12-31 15:30",
                "Estaba prevista: 2026-12-31 15:30",
            ),
            (
                "de",
                "Geplant: 2026-12-31 15:30",
                "F\u{e4}llig war: 2026-12-31 15:30",
            ),
            (
                "fr",
                "Pr\u{e9}vue : 2026-12-31 15:30",
                "\u{c9}tait pr\u{e9}vue : 2026-12-31 15:30",
            ),
        ] {
            let title = |late| {
                let ran = Event {
                    due: Some("2026-12-31 15:30".into()),
                    late,
                    ..event(1, "scheduled_finished", Some("ok"))
                };
                notification(locale, &ran).unwrap().0
            };
            assert_eq!(
                [title(false).as_str(), title(true).as_str()],
                [on_time, was_due]
            );
        }
    }

    #[test]
    fn a_failed_one_and_one_without_its_time_keep_the_usual_words() {
        let usual = notification("en", &event(1, "scheduled_finished", Some("ok")));
        let no_time = Event {
            late: true,
            ..event(1, "scheduled_finished", Some("ok"))
        };
        assert_eq!(notification("en", &no_time), usual);
        let failed = event(1, "scheduled_finished", Some("error"));
        let timed = Event {
            due: Some("15:30".into()),
            ..failed.clone()
        };
        assert_eq!(notification("en", &timed), notification("en", &failed));
    }

    #[test]
    fn the_time_and_late_are_read_from_the_backends_answer() {
        let raw = "HTTP/1.1 200 OK\r\n\r\n{\"cursor\":2,\"events\":[{\"id\":1,\"kind\":\"scheduled_finished\",\"outcome\":\"ok\"},{\"id\":2,\"kind\":\"scheduled_finished\",\"outcome\":\"ok\",\"due\":\"15:30\",\"late\":true}]}";
        let read: Vec<_> = parse_response(raw)
            .unwrap()
            .events
            .into_iter()
            .map(|e| (e.due, e.late))
            .collect();
        assert_eq!(read, [(None, false), (Some("15:30".into()), true)]);
    }

    /// INB9-a: a background job done with items left for the user to look at.
    fn done_with_glance(glance: Option<u32>) -> Event {
        Event {
            glance,
            ..event(1, "turn_finished", Some("ok"))
        }
    }

    #[test]
    fn a_done_job_with_items_to_look_at_says_so_with_only_the_count() {
        for locale in ["en", "zh", "ja", "es", "de", "fr"] {
            let (title, body) = notification(locale, &done_with_glance(Some(2))).unwrap();
            assert_eq!(
                title,
                native_locale::text(locale, "notify_done_glance_title")
            );
            assert_ne!(title, native_locale::text(locale, "notify_done_title"));
            assert!(
                body.contains('2') && !body.contains('{'),
                "{locale}: {body}"
            );
            assert!(!body.contains("Morning brief"));
        }
    }

    #[test]
    fn a_done_job_with_nothing_to_look_at_stays_plain_done() {
        let plain = notification("en", &event(1, "turn_finished", Some("ok"))).unwrap();
        assert_eq!(plain.0, native_locale::text("en", "notify_done_title"));
        assert_eq!(notification("en", &done_with_glance(None)).unwrap(), plain);
        assert_eq!(
            notification("en", &done_with_glance(Some(0))).unwrap(),
            plain
        );
    }

    #[test]
    fn a_needs_review_event_with_a_glance_still_asks_for_attention() {
        let e = Event {
            glance: Some(3),
            ..event(1, "turn_finished", Some("needs_review"))
        };
        let (title, body) = notification("en", &e).unwrap();
        assert_eq!(title, native_locale::text("en", "notify_attention_title"));
        assert_eq!(body, native_locale::text("en", "notify_attention_body"));
    }

    #[test]
    fn the_status_endpoints_glance_is_read() {
        let raw = "HTTP/1.1 200 OK\r\n\r\n{\"cursor\":1,\"events\":[{\"id\":1,\"kind\":\"turn_finished\",\"conversation_id\":\"c1\",\"outcome\":\"ok\",\"at\":1,\"glance\":1}]}";
        let status = parse_response(raw).unwrap();
        assert_eq!(status.events[0].glance, Some(1));
        let (title, _) = notification("en", &status.events[0]).unwrap();
        assert_eq!(title, native_locale::text("en", "notify_done_glance_title"));
    }

    #[test]
    fn the_menu_stop_posts_to_the_hands_endpoint_with_the_token() {
        let request = stop_hands_request(8741, Some("tok"));
        assert!(request.starts_with("POST /api/v1/hands/stop HTTP/1.1\r\n"));
        assert!(request.contains("Authorization: Bearer tok\r\n"));
        assert!(request.contains("Content-Length: 0\r\n") && request.ends_with("\r\n\r\n"));
        assert!(!stop_hands_request(8741, None).contains("Authorization"));
    }

    #[test]
    fn an_event_is_told_with_the_token_and_as_json() {
        let request = event_request(8741, Some("tok"), "note_held", "17", "quiet_hours");
        let (head, body) = request.split_once("\r\n\r\n").unwrap();
        assert!(head.starts_with("POST /api/v1/desktop/event HTTP/1.1\r\n"));
        assert!(head.contains("Authorization: Bearer tok\r\n"));
        assert!(head.contains(&format!("Content-Length: {}\r\n", body.len())));
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(body).unwrap(),
            serde_json::json!({"kind": "note_held", "id": "17", "word": "quiet_hours"})
        );
        assert!(!event_request(8741, None, "note_shown", "17", "").contains("Authorization"));
    }

    #[test]
    fn a_click_names_the_event_it_was_made_of() {
        assert_eq!(
            event_from_id("arslan|1798097523098|conv-1"),
            Some(1798097523098)
        );
        assert_eq!(event_from_id("arslan-task|5|9"), Some(5));
        assert_eq!(event_from_id("arslan|x|conv-1"), None);
        assert_eq!(event_from_id("something else"), None);
    }

    #[test]
    fn every_notification_and_tray_key_exists_in_all_six_locales() {
        let catalog: serde_json::Value =
            serde_json::from_str(include_str!("../native_messages.json")).unwrap();
        let keys = [
            "tray_idle",
            "tray_working",
            "tray_awaiting",
            "tray_keeping_awake",
            "tray_open",
            "tray_stop_hands",
            "tray_quit",
            "notify_done_title",
            "notify_done_body",
            "notify_done_glance_title",
            "notify_done_glance_body",
            "notify_attention_title",
            "notify_attention_body",
            "notify_approval_title",
            "notify_approval_body",
            "notify_scheduled_done_title",
            "notify_scheduled_done_body",
            "notify_scheduled_once_title",
            "notify_scheduled_once_late_title",
            "notify_scheduled_failed_title",
            "notify_scheduled_failed_body",
            "notify_scheduled_paused_title",
            "notify_scheduled_paused_body",
            "notify_scheduled_paused_deleted_title",
            "notify_scheduled_paused_deleted_body",
        ];
        for locale in ["en", "zh", "ja", "es", "de", "fr"] {
            for key in keys {
                let value = catalog[locale][key].as_str();
                assert!(
                    value.is_some_and(|v| !v.trim().is_empty()),
                    "{locale}.{key} missing"
                );
            }
        }
    }

    #[test]
    fn status_line_counts_and_marks_a_held_assertion() {
        let s = Status {
            working: 2,
            ..Status::default()
        };
        let line = status_line("en", &s, true);
        assert!(line.contains('2') && line.contains(" · "));
        let waiting = status_line(
            "en",
            &Status {
                working: 1,
                awaiting: 1,
                ..Status::default()
            },
            false,
        );
        assert_eq!(
            waiting,
            native_locale::text("en", "tray_awaiting").replace("{n}", "1")
        );
    }

    #[test]
    fn parses_only_successful_responses() {
        let ok = "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n{\"cursor\":3,\"working\":1,\"awaiting\":0,\"events\":[],\"keep_awake\":true,\"notifications\":true}";
        assert_eq!(parse_response(ok).unwrap().cursor, 3);
        assert!(parse_response("HTTP/1.1 401 Unauthorized\r\n\r\n{}").is_none());
        assert!(parse_response("HTTP/1.1 200 OK\r\n\r\nnot json").is_none());
    }

    #[test]
    fn a_notification_id_round_trips_its_conversation() {
        let e = event(12, "turn_finished", Some("ok"));
        assert_eq!(
            conversation_from_id(&notification_id(&e)).as_deref(),
            Some("c1")
        );
        let with_bars = Event {
            conversation_id: Some("a|b".into()),
            ..e.clone()
        };
        assert_eq!(
            conversation_from_id(&notification_id(&with_bars)).as_deref(),
            Some("a|b")
        );
        assert_eq!(conversation_from_id("other|12|c1"), None);
        assert_eq!(conversation_from_id("arslan|x|c1"), None);
        assert_eq!(conversation_from_id("arslan|12|"), None);
    }

    #[test]
    fn quiet_hours_hush_approval_cards_and_nothing_else() {
        let quiet = Status {
            quiet_hours: true,
            ..Status::default()
        };
        assert!(hushed(&quiet, &event(1, "approval_needed", None)));
        assert!(!hushed(
            &Status::default(),
            &event(1, "approval_needed", None)
        ));
        for (kind, outcome) in [
            ("turn_finished", Some("ok")),
            ("turn_finished", Some("needs_review")),
            ("turn_finished", Some("error")),
            ("scheduled_finished", Some("ok")),
            ("scheduled_finished", Some("error")),
            ("scheduled_paused", None),
        ] {
            assert!(!hushed(&quiet, &event(1, kind, outcome)), "{kind}");
        }
        let pairing = Event {
            conversation_id: None,
            ..event(1, "approval_needed", None)
        };
        assert!(!hushed(&quiet, &pairing));
    }

    #[test]
    fn a_poll_in_quiet_hours_posts_everything_but_the_approval_card() {
        let status = Status {
            cursor: 3,
            quiet_hours: true,
            events: vec![
                event(1, "approval_needed", None),
                event(2, "turn_finished", Some("ok")),
                event(3, "scheduled_finished", Some("error")),
            ],
            ..Status::default()
        };
        let held = |status: &Status, visible, focused| -> Vec<Option<&str>> {
            fresh_events(Some(0), status)
                .into_iter()
                .map(|e| held_back(status, visible, focused, e))
                .collect()
        };
        assert_eq!(held(&status, true, false), [Some("off"); 3]);
        let on = Status {
            notifications: true,
            ..status
        };
        assert_eq!(held(&on, true, false), [Some("quiet_hours"), None, None]);
        assert_eq!(held(&on, true, true), [Some("in_front"); 3]);
    }

    #[test]
    fn an_answer_without_quiet_hours_reads_as_not_quiet() {
        let status: Status = serde_json::from_str("{}").unwrap();
        assert!(!status.quiet_hours);
    }
}
