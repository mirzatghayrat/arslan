//! The desktop cat (desktop/cat): Settings › General › Desktop cat, off until the user turns it on.
//!
//! He is a helper app at `Arslan.app/Contents/Helpers/ArslanCat.app`. He gets one JSON line on stdin per change (on or
//! off, the coat, the words of his note) and nothing else: no port, no token. Off walks him off the screen and he quits;
//! when Arslan quits the OS closes his stdin and he quits at once. The choice is this Mac's, so it is kept here, like the
//! app icon, not in the backend's settings. He ends with an error when his page hangs or can no longer draw, and is started
//! again like after a crash.
//!
//! Dev builds (no Helpers folder) have no cat, and the page shows no switch.

use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::Manager;

#[derive(Clone, Copy, Default, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Coat {
    #[default]
    Icon,
    Ink,
    Gold,
}

#[derive(Clone, Copy, Default, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct Choice {
    on: bool,
    coat: Coat,
}

/// `…/Arslan.app/Contents/MacOS/<exe>` → the cat's executable in `Contents/Helpers`.
fn executable_for(app_exe: &Path) -> Option<PathBuf> {
    let contents = app_exe.parent()?.parent()?;
    (contents.file_name()? == "Contents")
        .then(|| contents.join("Helpers/ArslanCat.app/Contents/MacOS/Comma"))
}

fn order(choice: Choice, note: &str) -> String {
    let mut line =
        serde_json::json!({ "on": choice.on, "coat": choice.coat, "note": note }).to_string();
    line.push('\n');
    line
}

/// He walks off and quits within about 6 s of being told; after this he is stuck.
const TIME_TO_LEAVE: Duration = Duration::from_secs(10);

/// After this long he was well: the next failure is a first one again.
const WELL: Duration = Duration::from_secs(600);

/// How many failures in a row this makes, for the pause before the next start.
fn failures_after(before: u32, ran: Duration) -> u32 {
    if ran > WELL {
        1
    } else {
        before + 1
    }
}

#[derive(Default)]
struct Keeper {
    running: Option<(Child, ChildStdin)>,
    /// The last line he was given.
    told: String,
    /// What he was last asked to be: a cat who was asked to leave has not died.
    asked_on: bool,
    failures: u32,
    started: Option<Instant>,
    next_try: Option<Instant>,
    /// He was told to leave and must be gone by then.
    leave_by: Option<Instant>,
}

impl Keeper {
    /// Make it so: start him, tell him what changed, or start him again when he has died.
    fn apply(&mut self, executable: &Path, choice: Choice, note: &str) {
        if let Some((child, _)) = self.running.as_mut() {
            if let Ok(Some(_)) = child.try_wait() {
                self.running = None;
                if self.asked_on {
                    let ran = self.started.map_or(Duration::ZERO, |t| t.elapsed());
                    self.failures = failures_after(self.failures, ran);
                    self.next_try = Some(Instant::now() + crate::bridge::backoff(self.failures));
                }
            }
        }
        if choice.on {
            self.leave_by = None;
        } else {
            self.failures = 0;
            self.next_try = None;
            let by = *self
                .leave_by
                .get_or_insert_with(|| Instant::now() + TIME_TO_LEAVE);
            if Instant::now() >= by {
                if let Some((mut child, _)) = self.running.take() {
                    let _ = child.kill();
                    let _ = child.wait();
                }
            }
        }
        self.asked_on = choice.on;
        let line = order(choice, note);
        if self.running.is_none() {
            if !choice.on || self.next_try.is_some_and(|t| Instant::now() < t) {
                return;
            }
            self.running = spawn(executable);
            self.started = Some(Instant::now());
            self.told.clear();
        }
        if self.told != line {
            if let Some((_, stdin)) = self.running.as_mut() {
                // A cat that has just died is seen by the next call's try_wait.
                let _ = stdin.write_all(line.as_bytes());
                self.told = line;
            }
        }
    }
}

fn spawn(executable: &Path) -> Option<(Child, ChildStdin)> {
    let mut child = Command::new(executable)
        .arg("--embedded")
        .env_remove("ARSLAN_SECRET_KEY")
        .env_remove("ARSLAN_SECRET_KEY_FILE")
        .env_remove("ARSLAN_API_TOKEN")
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let stdin = child.stdin.take()?;
    Some((child, stdin))
}

pub struct Cat {
    executable: Option<PathBuf>,
    keeper: Mutex<Keeper>,
}

impl Default for Cat {
    fn default() -> Self {
        let executable = std::env::current_exe()
            .ok()
            .and_then(|exe| executable_for(&exe))
            .filter(|p| p.is_file());
        Self {
            executable,
            keeper: Mutex::default(),
        }
    }
}

fn saved_at(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_config_dir()
        .map(|p| p.join("desktop-cat.json"))
        .map_err(|e| e.to_string())
}

fn saved(app: &tauri::AppHandle) -> Choice {
    saved_at(app)
        .ok()
        .and_then(|p| std::fs::read(p).ok())
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or_default()
}

/// Called on every status poll (resident.rs): he is there while the switch is on, also after a start or a crash.
pub fn tick(app: &tauri::AppHandle) {
    let cat = app.state::<Cat>();
    let Some(executable) = cat.executable.as_ref() else {
        return;
    };
    let note = crate::native_locale::text(crate::native_locale::selected(), "cat_note");
    // The choice is read under the lock, so a poll cannot undo a change made while it waited.
    let mut keeper = cat.keeper.lock().unwrap();
    keeper.apply(executable, saved(app), &note);
}

/// None: this build has no cat, and the page shows no switch.
#[tauri::command]
pub fn get_desktop_cat(app: tauri::AppHandle) -> Option<Choice> {
    app.state::<Cat>().executable.as_ref()?;
    Some(saved(&app))
}

#[tauri::command]
pub fn set_desktop_cat(app: tauri::AppHandle, choice: Choice) -> Result<(), String> {
    let path = saved_at(&app)?;
    std::fs::create_dir_all(path.parent().ok_or("Missing settings directory")?)
        .map_err(|e| e.to_string())?;
    let bytes = serde_json::to_vec(&choice).map_err(|e| e.to_string())?;
    // Renamed into place: a poll at this instant must not read an empty file, which would mean "off".
    let temp = path.with_extension("tmp");
    std::fs::write(&temp, bytes).map_err(|e| e.to_string())?;
    std::fs::rename(temp, path).map_err(|e| e.to_string())?;
    tick(&app);
    Ok(())
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;

    const ON: Choice = Choice {
        on: true,
        coat: Coat::Icon,
    };

    #[test]
    fn the_cat_lives_in_contents_helpers_and_dev_builds_have_none() {
        assert_eq!(
            executable_for(Path::new("/A/Arslan.app/Contents/MacOS/arslan-desktop")).unwrap(),
            Path::new("/A/Arslan.app/Contents/Helpers/ArslanCat.app/Contents/MacOS/Comma")
        );
        assert!(executable_for(Path::new("/target/debug/arslan-desktop")).is_none());
    }

    #[test]
    fn he_is_off_until_asked_for_and_only_the_three_coats_are_taken() {
        assert!(!Choice::default().on);
        let gold: Choice = serde_json::from_str(r#"{"on":true,"coat":"gold"}"#).unwrap();
        assert_eq!(gold.coat, Coat::Gold);
        assert!(serde_json::from_str::<Choice>(r#"{"on":true,"coat":"pink"}"#).is_err());
    }

    fn wait_until(mut done: impl FnMut() -> bool) -> bool {
        let deadline = Instant::now() + Duration::from_secs(20);
        while Instant::now() < deadline {
            if done() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        false
    }

    /// A stand-in cat: writes down what it is told, and leaves when told to be off or when stdin closes, like the real one.
    fn stand_in(name: &str) -> (PathBuf, PathBuf) {
        let dir = std::env::temp_dir().join(format!("arslan-cat-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let (script, heard) = (dir.join("cat.sh"), dir.join("heard"));
        std::fs::write(&heard, "").unwrap();
        std::fs::write(
            &script,
            format!(
                "#!/bin/sh\necho start >> '{0}'\nwhile read -r l; do printf '%s\\n' \"$l\" >> '{0}'; case \"$l\" in *'\"on\":false'*) exit;; *die*) exit 1;; esac; done\n",
                heard.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&script, std::os::unix::fs::PermissionsExt::from_mode(0o755))
            .unwrap();
        (script, heard)
    }

    #[test]
    fn he_is_told_only_what_changed_and_leaves_when_the_switch_goes_off() {
        let (script, heard) = stand_in("told");
        let lines = || std::fs::read_to_string(&heard).unwrap().lines().count();
        let mut keeper = Keeper::default();
        keeper.apply(&script, Choice::default(), "n");
        assert!(keeper.running.is_none(), "off: nothing runs");
        keeper.apply(&script, ON, "n");
        keeper.apply(&script, ON, "n");
        assert!(wait_until(|| lines() == 2), "one start, one line");
        let gold = Choice {
            coat: Coat::Gold,
            ..ON
        };
        keeper.apply(&script, gold, "n");
        assert!(wait_until(|| lines() == 3));
        keeper.apply(&script, Choice { on: false, ..gold }, "n");
        let left = |k: &mut Keeper| matches!(k.running.as_mut().unwrap().0.try_wait(), Ok(Some(_)));
        assert!(wait_until(|| left(&mut keeper)));
        let all = std::fs::read_to_string(&heard).unwrap();
        assert_eq!(lines(), 4, "{all}");
        assert!(all.lines().nth(2).unwrap().contains(r#""coat":"gold""#));
        keeper.apply(&script, gold, "n");
        assert!(
            keeper.running.is_some(),
            "on again: at once, he had not died"
        );
        assert!(wait_until(|| lines() == 6));
    }

    #[test]
    fn a_failure_after_a_long_good_run_is_a_first_one() {
        assert_eq!(failures_after(6, Duration::from_secs(5)), 7);
        assert_eq!(failures_after(6, Duration::from_secs(601)), 1);
    }

    #[test]
    fn a_cat_that_does_not_leave_is_ended() {
        let (script, _) = stand_in("stuck");
        std::fs::write(&script, "#!/bin/sh\nexec sleep 60\n").unwrap();
        let mut keeper = Keeper::default();
        let off = Choice { on: false, ..ON };
        keeper.apply(&script, ON, "n");
        keeper.apply(&script, off, "n");
        assert!(keeper.running.is_some(), "he gets time to walk off");
        keeper.leave_by = Some(Instant::now());
        keeper.apply(&script, off, "n");
        assert!(keeper.running.is_none(), "still there after that: ended");
        keeper.apply(&script, ON, "n");
        assert!(
            keeper.running.is_some() && keeper.leave_by.is_none(),
            "on again: at once, and with his full time the next time he is told to leave"
        );
        let (mut child, _) = keeper.running.take().unwrap();
        child.kill().unwrap();
        child.wait().unwrap();
    }

    #[test]
    fn a_cat_that_died_is_started_again_after_a_pause() {
        let (script, heard) = stand_in("died");
        let mut keeper = Keeper::default();
        keeper.apply(&script, ON, "die");
        assert!(wait_until(|| {
            keeper.apply(&script, ON, "n");
            keeper.running.is_none()
        }));
        assert!(keeper.next_try.is_some());
        assert!(wait_until(|| {
            keeper.apply(&script, ON, "n");
            std::fs::read_to_string(&heard)
                .unwrap()
                .matches("start")
                .count()
                == 2
        }));
    }
}
