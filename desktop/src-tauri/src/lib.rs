//! The Arslan desktop shell.
//!
//! Arslan's UI is not bundled into this webview. The Python sidecar serves it
//! (`server/main.py` mounts the built SPA), so this shell's entire job is:
//!
//!   1. start the sidecar,
//!   2. read the port it announces on stdout,
//!   3. point the window at it,
//!   4. make sure the sidecar dies when the app does.
//!
//! Step 4 is not optional bookkeeping: the sidecar owns the SQLite database.
//! An orphan left running after the window closes keeps a lock on it, and the
//! next launch fails in a way that looks like data corruption.

use std::io::{BufRead, BufReader, Read, Write};
use std::process::{Child, Command, Stdio};

mod app_icon;
mod bridge;
mod cat;
pub mod endpoint;
mod island;
mod listen;
mod maintenance;
mod native_locale;
#[cfg(target_os = "macos")]
mod native_menu;
mod proxy;
#[cfg(target_os = "macos")]
#[allow(dead_code)]
mod recovery_coordinator;
#[cfg(target_os = "macos")]
mod recovery_ui;
mod resident;
// Internal preparation only; no IPC endpoint until trusted recovery UI is wired.
mod call;
#[cfg(target_os = "macos")]
#[allow(dead_code)]
mod recovery_control;
#[cfg(target_os = "macos")]
#[allow(dead_code)]
mod recovery_secret;
#[cfg(target_os = "macos")]
#[allow(dead_code)]
mod recovery_shutdown;
#[cfg(target_os = "macos")]
#[allow(dead_code)]
mod recovery_trial;
mod speech_server;
mod voice;
use std::sync::Mutex;

use tauri::{Emitter, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
use tauri_plugin_updater::UpdaterExt;

/// Must match `PORT_LINE_PREFIX` in packaging/server_entry.py. Changing either
/// side alone leaves the window stuck on the splash screen forever.
const PORT_LINE_PREFIX: &str = "ARSLAN_PORT=";

/// How long to wait for that line before giving up. Generous because a first
/// launch runs database migrations before the port is announced; the splash
/// screen explains the wait.
const STARTUP_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(90);

/// Shared window geometry. The splash and the real window are built at the same
/// size and both `.center()`, so the swap between them moves nothing.
const WINDOW_W: f64 = 1280.0;
const WINDOW_H: f64 = 840.0;

/// Minimum time the launch screen stays up, measured from when its window is
/// created — not from process start, because the DMG "install to Applications"
/// prompt runs before it and can hold for minutes.
///
/// A cold start measured 1.43s from launch to health-OK, so this is mostly a
/// floor rather than a wait: it buys roughly 0.6s so the clip reads as a launch
/// screen instead of a flicker. It is one constant on purpose.
const SPLASH_FLOOR: std::time::Duration = std::time::Duration::from_millis(2000);

/// Lockstep with the `#clip` transition duration in desktop/splash/index.html.
/// Rust asks the page to fade, waits this long, then swaps windows; if the two
/// numbers drift apart the swap happens mid-fade and the flash comes back.
const SPLASH_FADE_OUT: std::time::Duration = std::time::Duration::from_millis(400);

/// Backstop for a main window whose page never finishes loading. Showing a
/// half-loaded window beats leaving the user on a launch screen that will never
/// end, and the boot veil means a page still rendering looks like the splash.
const REVEAL_DEADLINE: std::time::Duration = std::time::Duration::from_secs(15);

/// Holds the sidecar so it can be killed on exit. `Mutex<Option<NormalChild>>`
/// rather than a bare Child: `take()` on shutdown means a second exit event
/// cannot try to kill an already-reaped process.
#[derive(Default)]
struct Sidecar(Mutex<Option<NormalChild>>);

struct NativeMaintenance {
    permit: Option<maintenance::Permit>,
    app: tauri::AppHandle,
}

impl NativeMaintenance {
    fn complete(mut self) {
        if let Some(permit) = self.permit.take() {
            permit.complete();
        }
    }
}

impl Drop for NativeMaintenance {
    fn drop(&mut self) {
        drop(self.permit.take());
        refresh_update_menu(&self.app);
    }
}

fn begin_maintenance(
    app: &tauri::AppHandle,
    operation: maintenance::Operation,
) -> Option<NativeMaintenance> {
    let permit = app.state::<maintenance::Gate>().begin(operation)?;
    refresh_update_menu(app);
    Some(NativeMaintenance {
        permit: Some(permit),
        app: app.clone(),
    })
}

struct NormalChild {
    process: Child,
    #[cfg(target_os = "macos")]
    #[allow(dead_code)]
    shutdown: std::sync::Arc<recovery_shutdown::Receipt>,
}

#[derive(Debug)]
struct StartupFailure {
    message: String,
    recovery_pending: bool,
}

impl From<String> for StartupFailure {
    fn from(message: String) -> Self {
        Self {
            message,
            recovery_pending: false,
        }
    }
}

fn startup_failure(line: &str, locale: &str) -> Option<StartupFailure> {
    startup_error(line, locale).map(|message| StartupFailure {
        message,
        recovery_pending: line == "ARSLAN_ERROR=data_profile_recovery_required",
    })
}

#[cfg(target_os = "macos")]
fn start_with_recovery<T>(
    mut start: impl FnMut() -> Result<T, StartupFailure>,
    inspect: impl FnOnce() -> Result<String, String>,
    confirm: impl FnOnce(&str) -> bool,
    rollback: impl FnOnce(&str) -> Result<(), String>,
) -> Result<T, StartupFailure> {
    match start() {
        Err(failure) if failure.recovery_pending => {
            let pending = |message| StartupFailure {
                message,
                recovery_pending: true,
            };
            let operation = inspect().map_err(pending)?;
            if !confirm(&operation) {
                return Err(failure);
            }
            rollback(&operation).map_err(pending)?;
            start() // One retry only; another failure does not repeat consent/actions.
        }
        result => result,
    }
}

fn startup_error(line: &str, locale: &str) -> Option<String> {
    let key = match line {
        "ARSLAN_ERROR=data_profile_in_use" => "profile_in_use",
        "ARSLAN_ERROR=data_profile_unavailable" => "profile_unavailable",
        "ARSLAN_ERROR=data_profile_recovery_required" => "profile_recovery_required",
        "ARSLAN_ERROR=database_schema_unsupported" => "profile_schema_unsupported",
        "ARSLAN_ERROR=database_upgrade_backup_failed" => "profile_upgrade_backup_failed",
        _ => return None,
    };
    Some(native_locale::text(locale, key))
}

/// Start the sidecar and block until it announces its port.
///
/// Blocking is deliberate. Doing this asynchronously would let the window
/// appear before there is anything to show and require a second code path for
/// "port arrived late"; the splash screen already covers the wait.
/// The sidecar's command, before the proxy and pipes are set.
///
/// The sidecar reports THIS bundle's version (/api/v1/health, the system prompt,
/// "what's new"); before 0.1.55 it said a hard-coded 0.1.0. And it never takes an
/// inherited ARSLAN_PORT (0.1.63, after #364): the sidecar would announce a port of
/// someone else's choosing, and this shell accepts any 200 there and hands that page
/// the access token. The sidecar picks a free port itself.
fn sidecar_command(exe: &std::path::Path, version: &str) -> Command {
    let mut cmd = Command::new(exe);
    cmd.env_remove("ARSLAN_PORT");
    cmd.env("ARSLAN_APP_VERSION", version);
    cmd
}

fn start_sidecar(app: &tauri::AppHandle) -> Result<(u16, NormalChild), StartupFailure> {
    let exe = app
        .path()
        .resolve(
            "sidecar/arslan-server",
            tauri::path::BaseDirectory::Resource,
        )
        .map_err(|e| format!("cannot locate the bundled sidecar: {e}"))?;

    if !exe.exists() {
        return Err(format!(
            "sidecar missing at {}. The app bundle was built without it — see \
             packaging/build_dmg.sh, which stages packaging/dist into \
             src-tauri/binaries/sidecar.",
            exe.display()
        )
        .into());
    }

    let mut cmd = sidecar_command(&exe, &app.package_info().version.to_string());
    // Hand the sidecar the proxy this process had to go looking for. httpx
    // reads these variables and nothing else, and a Finder-launched app has
    // none of them, so without this every outbound call from the sidecar —
    // every LLM request included — goes direct on a machine that can only
    // reach the internet through a proxy.
    match proxy::resolve() {
        Some(ref url) => eprintln!("network: proxying through {url} (loopback exempt)"),
        // Said out loud because "no proxy" and "proxy we failed to find" look
        // identical from the outside, and the difference is the whole bug.
        None => eprintln!("network: direct (no proxy in the environment or System Settings)"),
    }
    if let Some(url) = proxy::resolve() {
        cmd.env("HTTPS_PROXY", &url)
            .env("HTTP_PROXY", &url)
            .env("ALL_PROXY", &url)
            // Loopback stays direct: the sidecar is on 127.0.0.1 and so is a
            // local model server. Proxying those would break a working setup.
            .env("NO_PROXY", proxy::NO_PROXY);
    }

    let mut child = cmd
        // stdin is PIPED and the handle is then held for the life of this
        // process. That pipe is the sidecar's death signal: when we die — for
        // ANY reason, including SIGKILL, where our exit handlers never run —
        // the write end closes and the sidecar reads EOF and exits. Without
        // it, a force-quit leaves an orphan holding the SQLite lock, and the
        // next launch looks like database corruption. Measured: killing this
        // process with the handlers in place still left the sidecar running.
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        // stderr is INHERITED, not piped: uvicorn logs there, and a piped
        // stderr nobody drains fills its buffer and deadlocks the sidecar
        // once it has logged ~64KB. Inheriting also means crash output lands
        // in Console.app where it can actually be read.
        .stderr(Stdio::inherit())
        .spawn()
        .map_err(|e| format!("cannot start the sidecar: {e}"))?;

    // Deliberately NOT taken: dropping the ChildStdin would close the pipe
    // immediately and kill the sidecar on startup. It must live exactly as
    // long as this process, which is what storing the Child in state does.
    debug_assert!(
        child.stdin.is_some(),
        "stdin pipe is the sidecar's lifeline"
    );
    // A speech server of the owner's own, if he said yes to one. The line waits in the pipe until the backend reads it. If it
    // cannot be written the backend has none, and a call speaks with another voice.
    if let (Some(folder), Some(pipe)) = (data_folder(), child.stdin.as_mut()) {
        if speech_server::at_start(&folder, pipe).is_err() {
            eprintln!("voice: the backend was not told of the speech server");
        }
    }

    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "sidecar produced no stdout".to_string())?;

    // Read the handshake on a worker thread so a sidecar that never prints
    // anything cannot hang the main thread past the timeout.
    //
    // The thread KEEPS DRAINING after the port arrives, and that is not
    // tidiness. Returning early drops the BufReader, closing our read end;
    // the sidecar's next write to stdout then fails with EPIPE. uvicorn logs
    // there, so every request produced a "--- Logging error --- BrokenPipeError"
    // traceback in the packaged app. Draining to EOF also gives us the
    // sidecar's own output in Console.app, where it can be read after a crash.
    let (tx, rx) = std::sync::mpsc::channel::<Result<u16, StartupFailure>>();
    #[cfg(target_os = "macos")]
    let shutdown = std::sync::Arc::new(recovery_shutdown::Receipt::default());
    #[cfg(target_os = "macos")]
    let shutdown_reader = shutdown.clone();
    std::thread::spawn(move || {
        let mut announced = false;
        for line in BufReader::new(stdout).lines() {
            let Ok(line) = line else {
                #[cfg(target_os = "macos")]
                shutdown_reader.failed();
                break;
            };
            #[cfg(target_os = "macos")]
            shutdown_reader.observe(&line);
            if !announced {
                if let Some(message) = startup_failure(&line, native_locale::selected()) {
                    let _ = tx.send(Err(message));
                    announced = true;
                    continue;
                }
                if let Some(rest) = line.strip_prefix(PORT_LINE_PREFIX) {
                    let parsed = rest.trim().parse::<u16>().map_err(|_| {
                        StartupFailure::from(format!("unparseable port line: {line:?}"))
                    });
                    let _ = tx.send(parsed);
                    announced = true;
                    continue;
                }
            }
            eprintln!("[sidecar] {line}");
        }
        #[cfg(target_os = "macos")]
        shutdown_reader.closed();
        if !announced {
            let _ = tx.send(Err(format!(
                "sidecar exited without printing {PORT_LINE_PREFIX}<port>"
            )
            .into()));
        }
    });

    match rx.recv_timeout(STARTUP_TIMEOUT) {
        Ok(Ok(port)) => Ok((
            port,
            NormalChild {
                process: child,
                #[cfg(target_os = "macos")]
                shutdown,
            },
        )),
        Ok(Err(e)) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(e)
        }
        Err(_) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(format!(
                "sidecar did not announce a port within {}s",
                STARTUP_TIMEOUT.as_secs()
            )
            .into())
        }
    }
}

/// Block until the sidecar answers `/api/v1/health` with a 200.
///
/// Two things depend on this, not one: the webview navigates exactly once, so
/// pointing it at a port that is announced but not yet serving shows a
/// connection error the user has to fix by relaunching; and the api_token
/// file is written during server startup, so reading it before health-OK
/// races a file that may not exist yet. Raw std TCP on purpose — pulling in
/// an HTTP client crate to send one GET would be the heavier wrong.
fn wait_for_health(port: u16) -> Result<(), String> {
    let deadline = std::time::Instant::now() + STARTUP_TIMEOUT;
    let addr = format!("127.0.0.1:{port}");
    while std::time::Instant::now() < deadline {
        if let Ok(mut s) = std::net::TcpStream::connect(&addr) {
            let _ = s.set_read_timeout(Some(std::time::Duration::from_secs(3)));
            let req = format!(
                "GET /api/v1/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
            );
            if s.write_all(req.as_bytes()).is_ok() {
                let mut buf = String::new();
                let _ = s.read_to_string(&mut buf);
                if buf.starts_with("HTTP/1.1 200") || buf.starts_with("HTTP/1.0 200") {
                    return Ok(());
                }
            }
        }
        std::thread::sleep(std::time::Duration::from_millis(300));
    }
    Err(format!("sidecar port {port} never answered /api/v1/health"))
}

/// Read the bearer token the sidecar persisted, for injection into the webview.
///
/// The sidecar runs with ARSLAN_PACKAGED=1, so auth is enforced and the token
/// lives at <data dir>/api_token (0o600). The path is fixed because
/// server_entry strips ARSLAN_DATA_DIR in frozen builds — if that ever
/// changes, this must change with it.
///
/// The token is embedded in a JS string, so it is validated against the exact
/// alphabet `secrets.token_urlsafe` produces rather than escaped: a value that
/// is not [A-Za-z0-9_-] is not our token, and refusing it beats quoting it.
fn read_api_token() -> Option<String> {
    let path = data_folder()?.join("api_token");
    let token = std::fs::read_to_string(path).ok()?.trim().to_string();
    if !token.is_empty()
        && token
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
    {
        Some(token)
    } else {
        None
    }
}

/// Where the packaged backend keeps its data.
fn data_folder() -> Option<std::path::PathBuf> {
    let home = std::env::var_os("HOME")?;
    Some(std::path::Path::new(&home).join("Library/Application Support/Arslan"))
}

/// Update lifecycle, shared with the SPA over the two IPC commands below.
///
/// UX decided by the user (v0.1.5 round): no blocking dialogs and no silent
/// auto-download. A found update only surfaces as a small corner pill in the
/// web UI; nothing downloads until the user clicks Install there, and the app
/// restarts right after a successful install. The check itself runs once at
/// startup plus on the "Check for Updates…" menu item — deliberately NO
/// periodic timer.
#[derive(Default)]
struct UpdateShared {
    status: Mutex<UpdateStatus>,
    /// The checked Update handle, kept so install_update() can consume it.
    pending: Mutex<Option<tauri_plugin_updater::Update>>,
}

#[derive(Clone, serde::Serialize)]
struct UpdateStatus {
    /// "none" | "checking" | "available" | "downloading" | "error"
    state: String,
    version: String,
    error: String,
}

// Not derived: a derived Default would say state:"" and the SPA would render a
// pill for a state that means "nothing happened yet". Caught by the packaged
// IPC probe before v0.1.5 shipped.
impl Default for UpdateStatus {
    fn default() -> Self {
        Self {
            state: "none".into(),
            version: String::new(),
            error: String::new(),
        }
    }
}

impl UpdateShared {
    fn set(&self, app: &tauri::AppHandle, state: &str, version: &str, error: &str) {
        let status = UpdateStatus {
            state: state.into(),
            version: version.into(),
            error: error.into(),
        };
        *self.status.lock().unwrap() = status.clone();
        // Announce every transition. The SPA polls every 60s while a check lasts
        // 1-3s, so the "checking" state exists on screen only because of this
        // push; emitting inside set() keeps the stored state and the announced
        // one from ever disagreeing. Failure is ignored: during the startup
        // check no window exists to hear it, and the poll still covers every
        // durable state.
        let _ = app.emit("update-status", status);
    }
}

/// Ruling ③A (spec ③, 2026-08-08): the shell opens EXACTLY ONE kind of URL for
/// the web side — https. Everything else is refused here, in the shell, because
/// the page content is the least trusted thing in the room: a prompt-injected
/// model or a hostile MCP description must not be able to launch file://,
/// custom schemes, or plain http through us. "Only backend-returned
/// authorization URLs" — the other half of the ruling — is enforced where the
/// URL originates (step 3's flow hands it straight from the SDK to this
/// command); the shell cannot know provenance, so it enforces what it can see.
fn https_only(url: &str) -> Result<(), String> {
    let lower = url.trim().to_ascii_lowercase();
    if lower.starts_with("https://") && !lower.starts_with("https:///") {
        Ok(())
    } else {
        Err(format!("refusing to open non-https url: {url}"))
    }
}

/// Open a URL in the user's default browser. macOS-only by the same argument as
/// the rest of this file: darwin-aarch64 is the one platform this shell ships on.
#[tauri::command]
fn open_external(app: tauri::AppHandle, url: String) -> Result<(), String> {
    let gate = app.state::<maintenance::Gate>();
    let _interactive = gate.interactive().ok_or_else(maintenance_refusal)?;
    https_only(&url)?;
    std::process::Command::new("open")
        .arg(&url)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("could not open the browser: {e}"))
}

fn maintenance_refusal() -> String {
    native_locale::text(native_locale::selected(), "restore_controls_paused")
}

/// Poll target for the SPA's corner pill (web/src/components/UpdatePill.tsx).
#[tauri::command]
fn update_status(app: tauri::AppHandle, shared: tauri::State<'_, UpdateShared>) -> UpdateStatus {
    refresh_update_menu(&app);
    shared.status.lock().unwrap().clone()
}

fn refresh_update_menu(app: &tauri::AppHandle) {
    #[cfg(target_os = "macos")]
    native_menu::refresh(app);
    #[cfg(not(target_os = "macos"))]
    let _ = app;
}

/// The user clicked Install on the pill: download, verify, install, restart.
/// Signature verification against the compiled-in pubkey happens inside
/// download_and_install; a tampered artefact fails here, not after.
#[tauri::command]
async fn install_update(app: tauri::AppHandle) {
    let Some(_maintenance) = begin_maintenance(&app, maintenance::Operation::Update) else {
        return;
    };
    let shared = app.state::<UpdateShared>();
    let Some(update) = shared.pending.lock().unwrap().take() else {
        return; // double-click race or stale pill — nothing staged
    };
    shared.set(&app, "downloading", &update.version, "");
    match update.download_and_install(|_, _| {}, || {}).await {
        Ok(()) => {
            resident::report_now("update_installed", &update.version, "");
            // The user's click WAS the restart consent ("点安装就直接安装重启").
            app.restart();
        }
        Err(e) => {
            // The ONE failure worth surfacing: the user said "install" and it
            // did not happen. The pill shows it; no modal needed.
            eprintln!("update install failed: {e}");
            shared.set(&app, "error", &update.version, &e.to_string());
        }
    }
}

/// Check the release feed once, in the background.
///
/// This call is the entire difference between "auto-update works" and "every
/// installed copy is stranded forever": Tauri v2's updater is fully
/// programmatic — registering the plugin wires the keys and the endpoint but
/// checks NOTHING on its own. v0.1.0/v0.1.1 shipped exactly that way, which
/// is why they never showed a prompt and had to be replaced by hand.
///
/// `interactive` is true for the menu item, where silence would read as a
/// dead button: up-to-date and check-failure each get a small dialog. The
/// startup check keeps every failure path silent BY DESIGN — an offline
/// machine or an unreachable feed is a normal morning, not an error the user
/// can act on. README's Status section discloses that silence.
fn check_for_updates(app: tauri::AppHandle, interactive: bool) {
    let Some(maintenance) = begin_maintenance(&app, maintenance::Operation::Update) else {
        return;
    };
    tauri::async_runtime::spawn(async move {
        let _maintenance = maintenance;
        // Menu-triggered only: the pill shows a "checking" sweep so the click is
        // visibly alive. The startup check stays byte-for-byte silent — its
        // whole failure model (offline is a normal morning) depends on that.
        if interactive {
            app.state::<UpdateShared>().set(&app, "checking", "", "");
        }
        // Built rather than taken off the handle so proxy.rs's answer can be
        // attached: a Finder-launched app has no proxy variables, and "could not
        // reach the update feed" was the first symptom of that on a proxied
        // machine. proxy.rs is the only decision: since tauri-plugin-updater
        // 2.11, reqwest would otherwise read the macOS HTTP/HTTPS proxy itself
        // and ignore PAC, which proxy.rs refuses to guess at.
        let builder = app.updater_builder();
        let builder = match proxy::updater_proxy(proxy::resolve()) {
            proxy::UpdaterProxy::Via(url) => builder.proxy(url),
            proxy::UpdaterProxy::Direct => builder.no_proxy(),
            proxy::UpdaterProxy::Unusable { value, error } => {
                eprintln!("ignoring unusable proxy {value:?}: {error}");
                builder.no_proxy()
            }
        };
        let updater = match builder.build() {
            Ok(u) => u,
            Err(e) => {
                eprintln!("updater unavailable: {e}");
                resident::report("update_looked", String::new(), "failed");
                return;
            }
        };
        match updater.check().await {
            Ok(Some(update)) => {
                resident::report("update_looked", update.version.clone(), "found");
                let shared = app.state::<UpdateShared>();
                shared.set(&app, "available", &update.version, "");
                shared.pending.lock().unwrap().replace(update);
                // No dialog even when interactive: the pill in the corner is
                // the one consistent surface for "there is an update".
            }
            Ok(None) => {
                resident::report("update_looked", String::new(), "none");
                if interactive {
                    // Leave "checking" BEFORE the blocking dialog, or the sweep
                    // keeps spinning behind the modal for as long as it is open.
                    // A stuck progress indicator is worse than none.
                    app.state::<UpdateShared>().set(&app, "none", "", "");
                    app.dialog()
                        .message(native_locale::text(native_locale::selected(), "latest"))
                        .title("Arslan")
                        .kind(MessageDialogKind::Info)
                        .blocking_show();
                }
            }
            Err(e) => {
                eprintln!("update check failed (offline is normal): {e}");
                resident::report("update_looked", String::new(), "failed");
                if interactive {
                    // Back to "none", NOT "error": the pill's error state means
                    // an install failed and offers no way out, while a failed
                    // CHECK already gets its own dialog right here — a red
                    // corner pill on top would say the same thing twice.
                    app.state::<UpdateShared>().set(&app, "none", "", "");
                    app.dialog()
                        .message(format!(
                            "{}\n\n{e}",
                            native_locale::text(native_locale::selected(), "check_failed")
                        ))
                        .title(native_locale::text(
                            native_locale::selected(),
                            "check_title",
                        ))
                        .kind(MessageDialogKind::Warning)
                        .blocking_show();
                }
            }
        }
    });
}

/// True when the app is running from a place that can vanish from under it:
/// a mounted disk image (/Volumes/…) or a Gatekeeper app-translocation
/// mount. Seen in the field (v0.1.2): the sidecar lazy-loads bundle files
/// per request (e.g. certifi's CA bundle for TLS), so once the DMG volume
/// is force-ejected the UI keeps running but every LLM call fails with
/// "[Errno 2] No such file or directory". The auto-updater is also unable
/// to replace files on a read-only volume.
fn is_ephemeral_install_path(exe: &str) -> bool {
    exe.starts_with("/Volumes/") || exe.contains("/AppTranslocation/")
}

/// Walk up from the executable to the enclosing .app bundle root.
fn app_bundle_root(exe: &std::path::Path) -> Option<std::path::PathBuf> {
    exe.ancestors()
        .find(|p| p.extension().is_some_and(|e| e == "app"))
        .map(|p| p.to_path_buf())
}

/// Offer to copy the bundle into /Applications and relaunch from there.
/// Runs BEFORE the sidecar starts so the freshly launched copy never races
/// this process for the database. Declining is fine — the app works from a
/// DMG until the volume is ejected — so this stays a proposal, not a gate.
#[cfg(target_os = "macos")]
fn offer_install_to_applications(app: &tauri::App, exe: &std::path::Path) {
    let Some(bundle) = app_bundle_root(exe) else {
        return;
    };
    let locale = native_locale::selected();
    let yes = app
        .dialog()
        .message(native_locale::text(locale, "install_prompt"))
        .title(native_locale::text(locale, "install_title"))
        .kind(MessageDialogKind::Info)
        .buttons(MessageDialogButtons::OkCancelCustom(
            native_locale::text(locale, "install"),
            native_locale::text(locale, "not_now"),
        ))
        .blocking_show();
    if !yes {
        return;
    }

    let dest = std::path::Path::new("/Applications/Arslan.app");
    // Replacing an existing copy is installer semantics; the path is our own
    // fixed bundle name, never derived from input.
    if dest.exists() {
        let _ = std::fs::remove_dir_all(dest);
    }
    // ditto preserves code signatures and extended attributes; plain fs::copy
    // would produce a bundle Gatekeeper rejects.
    let copied = std::process::Command::new("/usr/bin/ditto")
        .arg(&bundle)
        .arg(dest)
        .status()
        .map(|s| s.success())
        .unwrap_or(false);
    if !copied {
        app.dialog()
            .message(native_locale::text(locale, "install_failed"))
            .title(native_locale::text(locale, "install_failed_title"))
            .kind(MessageDialogKind::Error)
            .blocking_show();
        return;
    }
    let _ = std::process::Command::new("/usr/bin/open")
        .arg(dest)
        .spawn();
    // The sidecar has not started yet, so exiting here cannot orphan it or
    // hold the database lock against the relaunched copy.
    std::process::exit(0);
}

/// Window labels. The boot thread looks windows up by label instead of
/// carrying handles, so a window that is gone is a `None` to skip rather than a
/// handle to something destroyed.
const SPLASH_LABEL: &str = "splash";
const MAIN_LABEL: &str = "main";

/// Everything between "the launch screen is up" and "the real window is up".
///
/// Runs on its own thread. Both of the steps it owns can take a long time on a
/// first launch — the sidecar announces its port only after migrations finish,
/// and health comes after that — and on the setup thread either one would
/// freeze the launch screen rather than play under it.
fn boot(app: tauri::AppHandle, splash_since: std::time::Instant, maintenance: NativeMaintenance) {
    // Debug builds only: run the shell from a checkout against a dev backend
    // that is already running (`ARSLAN_DEV_BACKEND_PORT=8741`), skipping the
    // bundled sidecar a checkout does not have. Compiled out of release builds.
    #[cfg(debug_assertions)]
    if let Some(port) = std::env::var("ARSLAN_DEV_BACKEND_PORT")
        .ok()
        .and_then(|p| p.parse::<u16>().ok())
    {
        let handle = app.clone();
        let _ = app.run_on_main_thread(move || {
            maintenance.complete();
            open_main_window(&handle, port);
            resident::start(handle.clone(), port);
            island::open(&handle, port);
        });
        return;
    }
    #[cfg(target_os = "macos")]
    let started = start_with_recovery(
        || start_sidecar(&app),
        || {
            let refused = || native_locale::text(native_locale::selected(), "recovery_unconfirmed");
            let executable = app
                .path()
                .resolve(
                    "sidecar/arslan-server",
                    tauri::path::BaseDirectory::Resource,
                )
                .map_err(|_| refused())?;
            match recovery_control::run(&executable, &recovery_control::Request::Inspect) {
                Ok(recovery_control::Outcome::PendingOperation(Some(operation))) => Ok(operation),
                _ => Err(refused()),
            }
        },
        |_operation| {
            // Keep trusted recovery consent attached to this startup window.
            // An unparented macOS rfd dialog uses a separate system process.
            // A closed/missing splash is not implicit permission to roll back.
            let Some(window) = app.get_webview_window(SPLASH_LABEL) else {
                return false;
            };
            let locale = native_locale::selected();
            app.dialog()
                .message(native_locale::text(locale, "recovery_rollback_prompt"))
                .parent(&window)
                .title(native_locale::text(locale, "recovery_title"))
                .kind(MessageDialogKind::Warning)
                .buttons(MessageDialogButtons::OkCancelCustom(
                    native_locale::text(locale, "recovery_rollback"),
                    native_locale::text(locale, "recovery_keep_paused"),
                ))
                .blocking_show()
        },
        |operation| {
            let refused = || native_locale::text(native_locale::selected(), "recovery_unconfirmed");
            let executable = app
                .path()
                .resolve(
                    "sidecar/arslan-server",
                    tauri::path::BaseDirectory::Resource,
                )
                .map_err(|_| refused())?;
            match recovery_control::run(
                &executable,
                &recovery_control::Request::RollbackBound {
                    operation_id: operation,
                },
            ) {
                Ok(recovery_control::Outcome::RolledBack(true)) => {
                    refresh_boot_locale(&app);
                    Ok(())
                }
                _ => Err(refused()),
            }
        },
    );
    #[cfg(not(target_os = "macos"))]
    let started = start_sidecar(&app);
    let port = match started {
        Ok((port, child)) => {
            app.state::<Sidecar>().0.lock().unwrap().replace(child);
            port
        }
        Err(e) => {
            // Ordinary failed startup is terminal, not uncertain recovery.
            // Preserve update access so a broken installed version can be fixed.
            if !e.recovery_pending {
                maintenance.complete();
            }
            return report_boot_failure(&app, &e.message);
        }
    };
    refresh_boot_locale(&app);
    if let Err(e) = wait_for_health(port) {
        maintenance.complete();
        return report_boot_failure(&app, &e);
    }

    // The floor, then the fade.
    //
    // Fading rather than cutting is what lets the hand-off happen at any point
    // in the clip. The clip dims to the background colour only during its own
    // last half second, so cutting at the floor — which a 1.4s cold start
    // always reaches first — would swap away from a fully bright frame and put
    // back exactly the flash this whole arrangement exists to remove.
    let shown = splash_since.elapsed();
    if shown < SPLASH_FLOOR {
        std::thread::sleep(SPLASH_FLOOR - shown);
    }
    if let Some(splash) = app.get_webview_window(SPLASH_LABEL) {
        let _ = splash.eval("window.__arslanFadeOut && window.__arslanFadeOut()");
        std::thread::sleep(SPLASH_FADE_OUT);
    }

    // Windows have to be built on the main thread on macOS.
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        maintenance.complete();
        open_main_window(&handle, port);
        resident::start(handle.clone(), port);
        island::open(&handle, port);
    });
}

/// Refresh display-only startup copy after profile rollback or cache repair.
fn refresh_boot_locale(app: &tauri::AppHandle) {
    if let Some(splash) = app.get_webview_window(SPLASH_LABEL) {
        let _ = splash.eval(native_locale::refresh_boot_script(native_locale::selected()));
    }
}

/// Report a failed start on the already-visible launch screen, not a panic
/// before a window exists or a silent disappearance.
fn report_boot_failure(app: &tauri::AppHandle, message: &str) {
    eprintln!("Arslan failed to start: {message}");
    if let Some(splash) = app.get_webview_window(SPLASH_LABEL) {
        let _ = splash.eval(native_locale::boot_error_script(
            native_locale::selected(),
            message,
        ));
    }
}

/// Build the real window hidden, and reveal it once its page has loaded.
///
/// Hidden-then-show is the whole point: the swap has to land on a painted page.
/// The SPA paints a #17150F boot veil before React exists (web/index.html), so
/// by the time the page reports Finished it is already the colour the launch
/// screen ended on and the exchange has nothing to show.
fn open_main_window(app: &tauri::AppHandle, port: u16) {
    // 127.0.0.1, never "localhost": on a machine where localhost resolves to
    // ::1 first, the webview would try IPv6 against a server bound only to
    // IPv4 and show a connection error.
    let url: tauri::Url = match format!("http://127.0.0.1:{port}").parse() {
        Ok(url) => url,
        Err(e) => {
            return report_boot_failure(app, &format!("built an invalid sidecar URL: {e}"));
        }
    };

    let mut win = WebviewWindowBuilder::new(app, MAIN_LABEL, WebviewUrl::External(url))
        .title("Arslan")
        .inner_size(WINDOW_W, WINDOW_H)
        .min_inner_size(900.0, 600.0)
        // Same size and same centring as the splash, so the swap moves nothing.
        .center()
        // Revealed by on_page_load below. A window shown at build time would be
        // white for as long as the SPA takes to load, which is the flash the
        // launch screen was added to remove.
        .visible(false)
        // Give file drags back to the page. wry installs an NSDragging
        // interceptor on macOS too (wkwebview/drag_drop.rs) and, once it
        // reports the drop handled, the OS default is never invoked — and the
        // OS default is what delivers HTML5 dragover/drop to the webview. So in
        // the packaged app a file dragged onto the second brain produced
        // NOTHING: no dashed-border feedback, no error, not even the "this build
        // can't read images" message, because the SPA never saw the event. Dev
        // browsers were unaffected, which is why this shipped. Arslan has no
        // native drop handler of its own — every drop target is HTML — so
        // disabling it costs nothing.
        .disable_drag_drop_handler()
        .on_page_load(|win, payload| match payload.event() {
            // A page that loads again knows of no call and would leave the microphone open.
            // So does one whose own process crashed: the runtime loads it again, unless a handler of ours takes that over.
            tauri::webview::PageLoadEvent::Started => voice::hang_up(win.app_handle(), "page"),
            tauri::webview::PageLoadEvent::Finished => {
                app_icon::restore(win.app_handle());
                reveal(win.app_handle());
            }
        })
        // The window stays on the sidecar's page: see main_navigation_allowed.
        .on_navigation(move |url| main_navigation_allowed(url, port));

    // No opaque white title bar: the webview fills the window and the native
    // traffic lights float over the sidebar's top-left corner (which the SPA
    // keeps free of content). Overlay leaves no native strip to drag by, so the
    // SPA marks its sidebar header as data-tauri-drag-region and
    // capabilities/remote-ui-drag.json grants that local origin exactly the two
    // drag commands.
    #[cfg(target_os = "macos")]
    {
        win = win
            .title_bar_style(tauri::TitleBarStyle::Overlay)
            .hidden_title(true)
            .traffic_light_position(tauri::LogicalPosition::new(13.0, 16.0));
    }

    // One initialization script carrying two unrelated facts, because it has to
    // run before any page script does.
    //
    // The fade flag is unconditional: web/index.html removes its boot veil
    // during parse unless this says a launch screen is handing off to it, so a
    // browser tab and `npm run dev` never see a dark frame, and a missing token
    // must not also cost the fade.
    let mut init = String::from("window.__ARSLAN_SHELL_FADE_IN__ = true;");

    // The other half of the auth contract. The sidecar enforces auth
    // (ARSLAN_PACKAGED=1); the SPA reads window.__ARSLAN_TOKEN__ at startup
    // (web/src/lib/injectedToken.ts). Skipping injection when the file is
    // unreadable is deliberate fail-visible: the UI's API calls 401
    // immediately, instead of the server silently running open to every local
    // process.
    match read_api_token() {
        Some(token) => init.push_str(&token_script(port, &token)),
        None => eprintln!(
            "WARNING: no readable api_token — the UI will be unauthenticated \
             against an auth-enforcing server"
        ),
    }
    win = win.initialization_script(&init);

    if let Err(e) = win.build() {
        return report_boot_failure(app, &format!("could not open the main window: {e}"));
    }
    // FS1 (v0.1.64): a close from full screen hides only once the exit is done.
    // Both callers build this window on the main thread, as AppKit requires.
    resident::watch_main_full_screen(app);

    // Backstop for a page that never reports Finished. Without it a stalled
    // load leaves a hidden main window behind a launch screen that will never
    // end — a hang with no symptom to report. `reveal` is idempotent, so this
    // firing after a normal reveal does nothing.
    let deadline_handle = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(REVEAL_DEADLINE);
        let inner = deadline_handle.clone();
        let _ = deadline_handle.run_on_main_thread(move || reveal(&inner));
    });

    // AFTER the window exists so the pill has somewhere to appear. Startup-only
    // + the menu item — deliberately no periodic timer (user decision, v0.1.5).
    check_for_updates(app.clone(), false);
}

/// The token assignment for the main window's initialization script, guarded by the page's origin
/// (0.1.63, C11 review F9): an initialization script runs in whatever page the webview shows, so a
/// remote page the window was ever sent to would otherwise read the token. `token` is
/// [A-Za-z0-9_-] only (read_api_token), so it needs no escaping inside the JS string.
fn token_script(port: u16, token: &str) -> String {
    format!(
        "if (window.location.origin === \"http://127.0.0.1:{port}\") {{ window.__ARSLAN_TOKEN__ = \"{token}\"; }}"
    )
}

/// Whether the main window, or a frame in it, may go to `url` (0.1.63, C11 review F9). An allowlist:
/// the sidecar's own origin over http; a blob: of that origin (the reader's PDF frame); about:blank
/// and about:srcdoc (the sandboxed HTML previews). wry asks this for every navigation, frames
/// included; downloads never reach it. Anything else is refused and does not load: a remote page
/// (and any other localhost port: the window's capability covers http://127.0.0.1:*), and data:,
/// file: or a custom scheme, which get no token or IPC but could still pose as Arslan in this window
/// (the model writes HTML into the workspace). The page sends links to the system browser itself
/// (web MarkdownLink); this is the backstop.
fn main_navigation_allowed(url: &tauri::Url, port: u16) -> bool {
    let sidecar = |u: &tauri::Url| {
        u.scheme() == "http" && u.host_str() == Some("127.0.0.1") && u.port() == Some(port)
    };
    match url.scheme() {
        "http" => sidecar(url),
        "blob" => tauri::Url::parse(url.path()).is_ok_and(|inner| sidecar(&inner)),
        "about" => matches!(url.path(), "blank" | "srcdoc"),
        _ => false,
    }
}

/// Show the main window and retire the launch screen, in that order and once.
///
/// The order is load-bearing twice over: closing the splash first would leave a
/// moment with no window at all, which shows the desktop through and — worse —
/// is the condition Tauri reports as ExitRequested, i.e. it would quit the app
/// during its own launch.
///
/// Idempotent because two things call it: the page-load callback and the
/// deadline backstop.
fn reveal(app: &tauri::AppHandle) {
    let Some(main) = app.get_webview_window(MAIN_LABEL) else {
        return;
    };
    if main.is_visible().unwrap_or(false) {
        return;
    }
    let _ = main.show();
    let _ = main.set_focus();
    if let Some(splash) = app.get_webview_window(SPLASH_LABEL) {
        let _ = splash.close();
    }
}

#[tauri::command]
fn create_backup(app: tauri::AppHandle) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    {
        recovery_ui::begin_backup(app);
        Ok(())
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = app;
        Err("backup_platform_unavailable".into())
    }
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_dialog::init())
        .manage(Sidecar::default())
        .manage(maintenance::Gate::default())
        .manage(UpdateShared::default())
        .manage(listen::Listener::default())
        .manage(voice::Conversation::default())
        .manage(island::State::default())
        .manage(cat::Cat::default())
        .invoke_handler(tauri::generate_handler![
            app_icon::get_app_icon,
            app_icon::set_app_icon,
            update_status,
            install_update,
            open_external,
            create_backup,
            listen::voice_start,
            listen::voice_stop,
            voice::voice_conversation_start,
            voice::voice_conversation_stop,
            voice::voice_mute,
            voice::voice_unmute,
            voice::voice_stop_speaking,
            voice::voice_open_settings,
            island::island_shape,
            island::island_open_conversation,
            cat::get_desktop_cat,
            cat::set_desktop_cat,
            speech_server::voice_speech_server
        ])
        .on_menu_event(|app, event| {
            refresh_update_menu(app);
            if event.id() == "check-for-updates" {
                check_for_updates(app.clone(), true);
            }
            if event.id() == resident::MENU_OPEN {
                resident::show_main(app);
            }
            if event.id() == resident::MENU_STOP_HANDS {
                resident::stop_hands();
            }
            if event.id() == resident::MENU_QUIT {
                // An explicit quit: the RunEvent handler below stops the backend.
                app.exit(0);
            }
            #[cfg(target_os = "macos")]
            if event.id() == "restore-backup" {
                recovery_ui::begin(app.clone());
            }
        })
        .on_window_event(|window, event| {
            if matches!(event, tauri::WindowEvent::Focused(true)) {
                refresh_update_menu(window.app_handle());
            }
            if let (MAIN_LABEL, tauri::WindowEvent::Focused(focused)) = (window.label(), event) {
                island::main_focus(window.app_handle(), *focused);
            }
            // Resident mode (0.1.41): closing the main window hides it; the
            // backend keeps working and the menu bar keeps it reachable.
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                match resident::close_action(window.label(), resident::in_full_screen(window)) {
                    resident::CloseAction::Hide => {
                        api.prevent_close();
                        voice::hang_up(window.app_handle(), "window");
                        let _ = window.hide();
                    }
                    resident::CloseAction::LeaveFullScreenThenHide => {
                        api.prevent_close();
                        voice::hang_up(window.app_handle(), "window");
                        resident::leave_full_screen_then_hide(window);
                    }
                    resident::CloseAction::Close => {}
                }
            }
        })
        .setup(|app| {
            #[cfg(target_os = "macos")]
            if let Ok(exe) = std::env::current_exe() {
                if is_ephemeral_install_path(&exe.to_string_lossy()) {
                    offer_install_to_applications(app, &exe);
                }
            }

            // The launch screen goes up FIRST, before anything that can block,
            // and two separate facts each make that mandatory.
            //
            // (1) `app.windows` in tauri.conf.json is an empty array, so no
            //     window exists until one is built here. That is why
            //     desktop/splash/index.html shipped from the first packaged
            //     build onward and was never once on screen: nothing rendered
            //     it. Nobody noticed because a launch screen that never appears
            //     and a launch screen that flashes past in 1.4s look the same.
            // (2) Tauri's event loop does not start until this closure returns,
            //     so a window built here that then waited for the sidecar
            //     inline would exist without ever painting a frame.
            //
            // Hence the boot work moves to its own thread below.
            app_icon::restore(app.handle());
            let splash_since = std::time::Instant::now();
            let maintenance = begin_maintenance(app.handle(), maintenance::Operation::Startup)
                .expect("startup owns initial maintenance slot");
            WebviewWindowBuilder::new(app, SPLASH_LABEL, WebviewUrl::App("index.html".into()))
                .title("Arslan")
                .initialization_script(native_locale::boot_script(native_locale::selected()))
                .inner_size(WINDOW_W, WINDOW_H)
                .resizable(false)
                .decorations(false)
                // The page paints its own rounded frame; the window behind it
                // must not paint a square one. Needs macOSPrivateApi in
                // tauri.conf.json or this flag silently does nothing.
                .transparent(true)
                .center()
                .build()?;

            // Built before the main window now, because at this point there is
            // no main window. The menu belongs to the app rather than to a
            // window, so nothing here depended on the old ordering.
            //
            // "Check for Updates…" lives in the app submenu, right under About
            // — the place macOS users actually look. Native predefined roles
            // preserve Edit/copy-paste and their system keyboard shortcuts.
            #[cfg(target_os = "macos")]
            {
                native_menu::install(app.handle())?;
            }
            resident::install_tray(app.handle())?;
            resident::notify::install(app.handle());

            let handle = app.handle().clone();
            std::thread::spawn(move || boot(handle, splash_since, maintenance));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("failed to build the Arslan shell")
        .run(|app, event| {
            // Dock click while the window is hidden (resident mode) brings it back.
            #[cfg(target_os = "macos")]
            if let RunEvent::Reopen { .. } = event {
                resident::show_main(app);
            }
            // Both events matter: Exit covers quit-from-menu, ExitRequested
            // covers the last window closing. Missing either leaves an orphan
            // holding the database lock. Since 0.1.41 the main window hides
            // instead of closing, so "last window closing" only happens when
            // no main window exists (a failed boot); every explicit quit still
            // arrives here and still stops the backend.
            if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
                if let Some(mut child) = app.state::<Sidecar>().0.lock().unwrap().take() {
                    resident::report_now("server_stopping", "", "quit");
                    let _ = child.process.kill();
                    let _ = child.process.wait();
                }
            }
        });
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_sidecar_never_takes_an_inherited_port() {
        let cmd = super::sidecar_command(std::path::Path::new("/usr/bin/true"), "9.9.9");
        let envs: Vec<_> = cmd.get_envs().collect();
        assert!(
            envs.iter().any(|(k, v)| *k == "ARSLAN_PORT" && v.is_none()),
            "ARSLAN_PORT is not removed from the sidecar's environment: {envs:?}"
        );
        assert!(envs
            .iter()
            .any(|(k, v)| *k == "ARSLAN_APP_VERSION" && v.map(|v| v == "9.9.9").unwrap_or(false)));
    }

    use super::*;

    #[test]
    fn the_token_is_given_only_to_the_sidecars_own_page() {
        let script = token_script(54321, "abc_DEF-1");
        let check = script
            .find("if (window.location.origin === \"http://127.0.0.1:54321\")")
            .expect("the origin check");
        let token = script
            .find("window.__ARSLAN_TOKEN__ = \"abc_DEF-1\";")
            .expect("the token");
        assert!(
            token > check,
            "the assignment sits inside the check: {script}"
        );
        assert!(script.trim_end().ends_with('}'), "{script}");
    }

    #[test]
    fn the_main_window_never_leaves_the_sidecars_origin() {
        let ok = |u: &str| main_navigation_allowed(&u.parse().unwrap(), 54321);
        assert!(ok("http://127.0.0.1:54321/"));
        assert!(ok("http://127.0.0.1:54321/settings?tab=general#x"));
        for remote in [
            "https://evil.example/",
            "http://evil.example/",
            "http://127.0.0.1:9999/",
            "http://localhost:54321/",
            "https://127.0.0.1:54321/",
            "http://127.0.0.1.evil.example:54321/",
        ] {
            assert!(!ok(remote), "{remote}");
        }
        // what the app itself loads in the window and its frames
        for own in [
            "blob:http://127.0.0.1:54321/0b0d",
            "about:blank",
            "about:srcdoc",
        ] {
            assert!(ok(own), "{own}");
        }
        // an allowlist (⓪Plan's review): pages that could pose as Arslan in this window are refused
        for other in [
            "data:text/html,<h1>Re-enter your API key</h1>",
            "file:///Users/someone/Arslan/report.html",
            "arslan://anything",
            "tauri://localhost/index.html",
            "blob:https://evil.example/0b0d",
            "blob:http://127.0.0.1:9999/0b0d",
            "about:config",
            "javascript:alert(1)",
        ] {
            assert!(!ok(other), "{other}");
        }
    }

    #[cfg(target_os = "macos")]
    fn pending_failure() -> StartupFailure {
        startup_failure("ARSLAN_ERROR=data_profile_recovery_required", "en").unwrap()
    }

    #[test]
    #[cfg(target_os = "macos")]
    fn recovery_is_never_offered_for_success_or_unrelated_errors() {
        assert_eq!(
            start_with_recovery(
                || Ok(17),
                || panic!("no inspect"),
                |_| panic!("no prompt"),
                |_| panic!("no rollback")
            )
            .unwrap(),
            17
        );
        let failure = start_with_recovery::<()>(
            || Err("ordinary failure".to_string().into()),
            || panic!("no inspect"),
            |_| panic!("no prompt"),
            |_| panic!("no rollback"),
        )
        .unwrap_err();
        assert!(!failure.recovery_pending);
        assert!(
            startup_failure("ARSLAN_ERROR=data_profile_recovery_required extra", "en").is_none()
        );
        assert!(
            !startup_failure("ARSLAN_ERROR=data_profile_in_use", "en")
                .unwrap()
                .recovery_pending
        );
    }

    #[test]
    #[cfg(target_os = "macos")]
    fn cancelling_recovery_never_mutates_or_restarts() {
        let starts = std::cell::Cell::new(0);
        let failure = start_with_recovery::<()>(
            || {
                starts.set(starts.get() + 1);
                Err(pending_failure())
            },
            || Ok("selected".into()),
            |_| false,
            |_| panic!("cancel must not rollback"),
        )
        .unwrap_err();
        assert_eq!(starts.get(), 1);
        assert!(failure.recovery_pending);
    }

    #[test]
    #[cfg(target_os = "macos")]
    fn confirmed_rollback_retries_once_and_unknown_outcome_never_retries() {
        let starts = std::cell::Cell::new(0);
        let actions = std::cell::Cell::new(0);
        let result = start_with_recovery(
            || {
                starts.set(starts.get() + 1);
                if starts.get() == 1 {
                    Err(pending_failure())
                } else {
                    Ok(23)
                }
            },
            || Ok("selected".into()),
            |operation| {
                assert_eq!(operation, "selected");
                true
            },
            |operation| {
                assert_eq!(operation, "selected");
                actions.set(actions.get() + 1);
                Ok(())
            },
        );
        assert_eq!(result.unwrap(), 23);
        assert_eq!(starts.get(), 2);
        assert_eq!(actions.get(), 1);
        starts.set(0);
        let failure = start_with_recovery::<()>(
            || {
                starts.set(starts.get() + 1);
                Err(pending_failure())
            },
            || Ok("selected".into()),
            |_| true,
            |_| Err("unconfirmed".to_string()),
        )
        .unwrap_err();
        assert_eq!(starts.get(), 1);
        assert_eq!(failure.message, "unconfirmed");
        assert!(failure.recovery_pending);
    }

    #[test]
    #[cfg(target_os = "macos")]
    fn repeated_pending_status_does_not_repeat_confirmation_or_rollback() {
        let starts = std::cell::Cell::new(0);
        let actions = std::cell::Cell::new(0);
        assert!(start_with_recovery::<()>(
            || {
                starts.set(starts.get() + 1);
                Err(pending_failure())
            },
            || Ok("selected".into()),
            |_| true,
            |_| {
                actions.set(actions.get() + 1);
                Ok(())
            }
        )
        .is_err());
        assert_eq!(starts.get(), 2);
        assert_eq!(actions.get(), 1);
    }

    #[test]
    #[cfg(target_os = "macos")]
    fn failed_inspection_never_prompts_or_mutates() {
        let result = start_with_recovery::<()>(
            || Err(pending_failure()),
            || Err("cannot inspect".into()),
            |_| panic!("no confirmation"),
            |_| panic!("no rollback"),
        );
        let failure = result.unwrap_err();
        assert_eq!(failure.message, "cannot inspect");
        assert!(failure.recovery_pending);
    }

    #[test]
    #[cfg(target_os = "macos")]
    fn rollback_uses_the_snapshot_from_before_confirmation() {
        let current = std::cell::Cell::new("first");
        let result = start_with_recovery::<()>(
            || Err(pending_failure()),
            || Ok(current.get().into()),
            |operation| {
                assert_eq!(operation, "first");
                current.set("second");
                true
            },
            |operation| {
                assert_eq!(operation, "first");
                assert_ne!(operation, current.get());
                Err("operation changed".into())
            },
        );
        let failure = result.unwrap_err();
        assert_eq!(failure.message, "operation changed");
        assert!(failure.recovery_pending);
    }

    #[test]
    fn profile_startup_errors_use_only_known_codes_and_six_language_copy() {
        for locale in ["en", "zh", "ja", "es", "de", "fr"] {
            let unsupported = startup_failure("ARSLAN_ERROR=database_schema_unsupported", locale)
                .expect("known schema refusal must have localized copy");
            assert_eq!(
                unsupported.message,
                native_locale::text(locale, "profile_schema_unsupported")
            );
            assert!(!unsupported.recovery_pending); // No automatic restore or retry.
            assert_ne!(unsupported.message, "Arslan");
            assert_eq!(
                startup_error("ARSLAN_ERROR=data_profile_in_use", locale),
                Some(native_locale::text(locale, "profile_in_use"))
            );
            assert_eq!(
                startup_error("ARSLAN_ERROR=data_profile_unavailable", locale),
                Some(native_locale::text(locale, "profile_unavailable"))
            );
            assert_ne!(native_locale::text(locale, "profile_in_use"), "Arslan");
            assert_eq!(
                startup_error("ARSLAN_ERROR=data_profile_recovery_required", locale),
                Some(native_locale::text(locale, "profile_recovery_required"))
            );
            assert_ne!(
                native_locale::text(locale, "profile_recovery_required"),
                "Arslan"
            );
            for key in [
                "recovery_title",
                "recovery_rollback_prompt",
                "recovery_rollback",
                "recovery_keep_paused",
                "recovery_unconfirmed",
            ] {
                assert_ne!(native_locale::text(locale, key), "Arslan");
            }
            assert_ne!(
                native_locale::text(locale, "recovery_rollback"),
                native_locale::text(locale, "recovery_keep_paused")
            );
        }
        assert!(startup_error("ARSLAN_ERROR=private diagnostic", "en").is_none());
        assert!(startup_error("ARSLAN_ERROR=database_schema_unsupported<script>", "en").is_none());
        assert!(startup_error("ARSLAN_ERROR=data_profile_in_use<script>", "en").is_none());
    }

    /// 🔴 These were the first tests CI ever ran for this crate: the module
    /// below predates the `cargo test` step and sat here unexecuted — a test
    /// that never runs and a test that passes look identical from the outside.
    #[test]
    fn https_is_allowed() {
        assert!(https_only("https://accounts.example.com/authorize?x=1").is_ok());
    }

    #[test]
    fn everything_else_is_refused() {
        for url in [
            "http://accounts.example.com/authorize", // downgrade, not a typo
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https:///missing-host",
            "",
        ] {
            assert!(https_only(url).is_err(), "should refuse {url:?}");
        }
    }

    #[test]
    fn scheme_check_is_case_insensitive() {
        assert!(https_only("HTTPS://ok.example.com/a").is_ok());
    }

    #[test]
    fn dmg_and_translocation_paths_are_ephemeral() {
        assert!(is_ephemeral_install_path(
            "/Volumes/Arslan/Arslan.app/Contents/MacOS/arslan"
        ));
        assert!(is_ephemeral_install_path(
            "/private/var/folders/ab/T/AppTranslocation/9C1D/d/Arslan.app/Contents/MacOS/arslan"
        ));
    }

    #[test]
    fn real_installs_are_not_ephemeral() {
        assert!(!is_ephemeral_install_path(
            "/Applications/Arslan.app/Contents/MacOS/arslan"
        ));
        // A path merely mentioning Volumes deeper down must not trip it.
        assert!(!is_ephemeral_install_path(
            "/Users/alice/Applications/Volumes-notes/Arslan.app/Contents/MacOS/arslan"
        ));
    }

    #[test]
    fn bundle_root_is_the_dot_app_ancestor() {
        let exe = std::path::Path::new("/Volumes/Arslan/Arslan.app/Contents/MacOS/arslan");
        assert_eq!(
            app_bundle_root(exe).unwrap(),
            std::path::Path::new("/Volumes/Arslan/Arslan.app")
        );
        assert_eq!(app_bundle_root(std::path::Path::new("/usr/bin/true")), None);
    }
}
