//! A speech server of the owner's own: found on its socket, asked about, and told to the backend.
//!
//! It listens on one socket in a folder of its own in Arslan's data folder, which no command in the sandbox and no file tool
//! may write, nor a command under the floor outside it by itself. It is asked for its name; what it answers is not believed for more than that.
//!
//! His last answer is one line in one file beside it, "yes" or "no" and the name he answered for. The backend never reads it: it
//! gets the name he said yes to over the pipe that is its lifeline, at every start and when it changes. The one way from no
//! yes to a yes is the question macOS asks here, with the name fetched for it. No name goes into a log line.

use std::io::{self, Read, Write};
use std::os::unix::fs::{DirBuilderExt, FileTypeExt, MetadataExt};
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::Manager;
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};

/// Must match `SPEECH_SERVER` in packaging/server_entry.py. With nothing behind it, there is none.
const LINE: &str = "ARSLAN_SPEECH_SERVER ";
const FILE: &str = "speech-server";
/// What a socket's path has room for on macOS, and what the answer with its name may have; both as in the backend.
const PATH: usize = 103;
const ANSWER: usize = 4096;
const WAIT: Duration = Duration::from_secs(1);

/// One question at a time.
static ASKING: Mutex<()> = Mutex::new(());

/// What Settings shows. `name`: the one there, else the one he answered for. `said`: his answer for that name.
#[derive(serde::Serialize, Debug, PartialEq, Default)]
pub struct Status {
    name: Option<String>,
    up: bool,
    said: Option<bool>,
    too_long: bool,
}

/// At most 40 letters, digits and plain signs: nothing that hides, turns the direction or breaks a line.
fn is_name(text: &str) -> bool {
    let plain = |c: char| {
        " -_.'()+&".contains(c)
            || c.is_alphanumeric()
                && !matches!(c, '\u{115f}' | '\u{1160}' | '\u{3164}' | '\u{ffa0}')
    };
    (1..=40).contains(&text.chars().count()) && text.trim() == text && text.chars().all(plain)
}

/// Its socket, when what is there is one: of this user, in a folder only this user may enter, and neither is a link.
fn socket(folder: &Path) -> Option<PathBuf> {
    let place = folder.join("speech");
    let _ = std::fs::DirBuilder::new().mode(0o700).create(&place);
    let holds = std::fs::symlink_metadata(&place).ok()?;
    let there = std::fs::symlink_metadata(place.join("s")).ok()?;
    let me = unsafe { libc::geteuid() };
    let right = holds.is_dir()
        && holds.mode() & 0o7777 == 0o700
        && there.file_type().is_socket()
        && (holds.uid(), there.uid()) == (me, me);
    (right && !too_long(folder)).then(|| place.join("s"))
}

fn too_long(folder: &Path) -> bool {
    folder.join("speech/s").as_os_str().len() > PATH
}

/// What the program there says it is called, at this moment. All in all it gets `wait`.
fn live(folder: &Path, wait: Duration) -> Option<String> {
    let end = Instant::now() + wait;
    let mut to = UnixStream::connect(socket(folder)?).ok()?;
    to.set_write_timeout(Some(wait)).ok()?;
    to.set_read_timeout(Some(wait)).ok()?;
    to.write_all(b"GET /v1/audio/voices HTTP/1.0\r\nHost: localhost\r\n\r\n")
        .ok()?;
    let (mut all, mut piece) = (Vec::new(), [0; 1024]);
    loop {
        let left = end.checked_duration_since(Instant::now())?;
        // Refused once the program has closed its end; what it sent is still read then, without waiting.
        let _ = to.set_read_timeout(Some(left.max(Duration::from_millis(1))));
        let n = to.read(&mut piece).ok()?;
        all.extend_from_slice(&piece[..n]);
        if let Some(body) = body(&all) {
            if body.len() > ANSWER {
                return None;
            }
            if let Ok(said) = serde_json::from_slice::<serde_json::Value>(body) {
                let name = said.get("name")?.as_str()?;
                return is_name(name).then(|| name.to_string());
            }
        }
        if n == 0 || all.len() > 2 * ANSWER {
            return None;
        }
    }
}

/// What came behind the head of an answer that says 200. A redirect is an answer like any other that doesn't.
fn body(all: &[u8]) -> Option<&[u8]> {
    let right = [&b"HTTP/1.1 200 "[..], b"HTTP/1.0 200 "]
        .iter()
        .any(|head| all.starts_with(head));
    let end = all.windows(4).position(|w| w == b"\r\n\r\n")?;
    right.then(|| &all[end + 4..])
}

/// His answer, and the name it is for. A file that holds anything else counts as none.
fn stored(folder: &Path) -> Option<(bool, String)> {
    let path = folder.join(FILE);
    if !std::fs::symlink_metadata(&path).ok()?.is_file() {
        return None;
    }
    let mut text = String::new();
    let file = std::fs::File::open(path).ok()?;
    file.take(200).read_to_string(&mut text).ok()?;
    let (said, name) = text.split_once(' ')?;
    let yes = ["no", "yes"].iter().position(|word| *word == said)? == 1;
    is_name(name).then(|| (yes, name.to_string()))
}

fn status(folder: &Path) -> Status {
    let (live, stored) = (live(folder, WAIT), stored(folder));
    let up = live.is_some();
    let name = live.or_else(|| stored.as_ref().map(|(_, name)| name.clone()));
    let said = stored.and_then(|(yes, of)| (Some(of) == name).then_some(yes));
    Status {
        name,
        up,
        said,
        too_long: too_long(folder),
    }
}

/// Keeps his answer and tells the backend. They agree at the end: with a yes that can't be kept or told there is none in either.
fn settle(
    folder: &Path,
    yes: bool,
    name: &str,
    mut tell: impl FnMut(&str) -> io::Result<()>,
) -> io::Result<()> {
    let kept = keep(folder, yes, name);
    if yes && kept.is_ok() && tell(name).is_ok() {
        return Ok(());
    }
    let told = tell("");
    if !yes && kept.is_ok() {
        return told;
    }
    let _ = std::fs::remove_file(folder.join(FILE));
    Err(io::Error::other("his answer was not kept"))
}

/// He took it back: the backend is told so whatever the file holds, and also without one.
fn off(folder: &Path, mut tell: impl FnMut(&str) -> io::Result<()>) -> io::Result<()> {
    if let Some((_, name)) = stored(folder) {
        return settle(folder, false, &name, tell);
    }
    let _ = std::fs::remove_file(folder.join(FILE));
    tell("")
}

/// Whole or not at all: written beside it, then put in its place.
fn keep(folder: &Path, yes: bool, name: &str) -> io::Result<()> {
    let new = folder.join(format!("{FILE}.new"));
    std::fs::write(&new, format!("{} {name}", if yes { "yes" } else { "no" }))?;
    std::fs::rename(new, folder.join(FILE))
}

pub fn tell(pipe: &mut impl Write, name: &str) -> io::Result<()> {
    pipe.write_all(format!("{LINE}{name}\n").as_bytes())?;
    pipe.flush()
}

/// What the backend is told when it starts: the name he said yes to; nothing at all if there is none. Makes the folder too.
pub fn at_start(folder: &Path, pipe: &mut impl Write) -> io::Result<()> {
    let _ = socket(folder);
    match stored(folder) {
        Some((true, name)) => tell(pipe, &name),
        _ => Ok(()),
    }
}

/// Asks him about the program that is there now, by the name it gives now, and settles what he says. `again`: also if he said
/// no to it before. Without a program there, or with a yes to it already, there is nothing to ask.
fn ask(
    folder: &Path,
    again: bool,
    ask: impl FnOnce(&str) -> bool,
    tell: impl FnMut(&str) -> io::Result<()>,
) -> io::Result<()> {
    let Some(name) = live(folder, WAIT) else {
        return Ok(());
    };
    match stored(folder) {
        Some((yes, of)) if of == name && (yes || !again) => Ok(()),
        _ => settle(folder, ask(&name), &name, tell),
    }
}

/// `act`: "call", as a call begins in the Mac's window: he is asked if he never answered for the program there. "use": he
/// pressed "use it" in Settings, so he is asked even after a no. "off": he took it back, which needs no question. Anything
/// else only looks. The page gives no name, and none of this can say yes for him. Off the main thread, which shows the
/// question.
#[tauri::command(async)]
pub fn voice_speech_server(app: tauri::AppHandle, act: String) -> Result<Status, String> {
    let folder = crate::data_folder().ok_or("no data folder")?;
    let told = |name: &str| {
        let sidecar = app.state::<crate::Sidecar>();
        let mut child = sidecar.0.lock().unwrap();
        let pipe = child.as_mut().and_then(|c| c.process.stdin.as_mut());
        tell(
            pipe.ok_or_else(|| io::Error::from(io::ErrorKind::NotConnected))?,
            name,
        )
    };
    let done = match act.as_str() {
        "call" | "use" => {
            let window = app
                .get_webview_window(crate::MAIN_LABEL)
                .filter(|main| main.is_visible().unwrap_or(false));
            match (ASKING.try_lock(), window) {
                (Ok(_one), Some(main)) => {
                    ask(&folder, act == "use", |name| question(&main, name), told)
                }
                _ => Ok(()),
            }
        }
        "off" => off(&folder, told),
        _ => Ok(()),
    };
    done.map_err(|_| "not_set")?;
    Ok(status(&folder))
}

fn question(window: &tauri::WebviewWindow, name: &str) -> bool {
    let locale = crate::native_locale::selected();
    let text = |key| crate::native_locale::text(locale, key).replace("{name}", name);
    window
        .dialog()
        .message(text("speech_server_body"))
        .title(text("speech_server_title"))
        .parent(window)
        .buttons(MessageDialogButtons::OkCancelCustom(
            text("speech_server_use"),
            text("speech_server_cancel"),
        ))
        .blocking_show()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::net::UnixListener;

    /// Arslan's data folder, with a program listening in it once `answers` was called.
    struct Folder(PathBuf);
    impl Folder {
        fn new(name: &str) -> Self {
            let path = std::env::temp_dir().join(format!("as-{}-{name}", std::process::id()));
            std::fs::create_dir_all(&path).unwrap();
            assert_eq!(socket(&path), None);
            Self(path)
        }
        fn answers(&self, answer: impl Into<Vec<u8>>) {
            let place = self.0.join("speech/s");
            let _ = std::fs::remove_file(&place);
            let (listener, answer) = (UnixListener::bind(place).unwrap(), answer.into());
            std::thread::spawn(move || {
                for client in listener.incoming() {
                    let mut client = client.unwrap();
                    let _ = client.read(&mut [0; 1024]);
                    let _ = client.write_all(&answer);
                    if answer.is_empty() {
                        std::thread::sleep(Duration::from_secs(60));
                    }
                }
            });
        }
        fn is_called(&self, name: &str) {
            self.answers(named(name));
        }
        fn holds(&self, text: &str) {
            std::fs::write(self.0.join(FILE), text).unwrap();
        }
        fn file(&self) -> Option<String> {
            std::fs::read_to_string(self.0.join(FILE)).ok()
        }
    }
    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn named(name: &str) -> String {
        let body = serde_json::json!({ "name": name }).to_string();
        format!("HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n{body}")
    }

    fn found(folder: &Folder) -> Option<String> {
        live(&folder.0, Duration::from_millis(500))
    }

    fn never(_: &str) -> bool {
        panic!("asked")
    }

    /// What the backend is told, in order.
    #[derive(Default)]
    struct Told(RefCell<Vec<String>>);
    impl Told {
        fn tell(&self) -> impl FnMut(&str) -> io::Result<()> + '_ {
            |name| {
                self.0.borrow_mut().push(name.into());
                Ok(())
            }
        }
        fn all(&self) -> Vec<String> {
            self.0.take()
        }
    }

    #[test]
    fn a_name_is_short_and_plain() {
        let longest = "x".repeat(40);
        for name in ["Made Up", "小声", "É-1 (b.2)_c's+&", &longest] {
            assert!(is_name(name), "{name}");
        }
        let too_long = "x".repeat(41);
        for name in [
            "",
            " ",
            " a",
            "a ",
            "a\nb",
            "a\tb",
            "a\u{202e}b",
            "a\u{200b}b",
            "a\u{2028}b",
            "\u{3164}",
            "<b>",
            "a\"b",
            "a“b",
            "a/b",
            "a:b",
            "{name}",
            &too_long,
        ] {
            assert!(!is_name(name), "{name:?}");
        }
    }

    #[test]
    fn it_is_known_by_the_name_it_gives_and_only_by_a_proper_answer() {
        let folder = Folder::new("name");
        assert_eq!(found(&folder), None);
        folder.is_called("Made Up");
        assert_eq!(found(&folder).as_deref(), Some("Made Up"));
        let body = "{\"name\": \"Made Up\"}";
        // It is gone before all of its answer was read.
        folder.answers(format!(
            "HTTP/1.1 200 OK\r\n\r\n{}{body}",
            " ".repeat(ANSWER - body.len())
        ));
        for _ in 0..20 {
            assert_eq!(found(&folder).as_deref(), Some("Made Up"));
        }
        for answer in [
            format!("HTTP/1.1 302 Found\r\nlocation: http://localhost/x\r\n\r\n{body}"),
            format!("HTTP/1.1 404 Not Found\r\n\r\n{body}"),
            format!("HTTP/1.1 2000 OK\r\n\r\n{body}"),
            format!("HTTP/1.1 200 OK\r\n{body}"),
            body.to_string(),
            "HTTP/1.1 200 OK\r\n\r\n{\"name\": \"Made".into(),
            "HTTP/1.1 200 OK\r\n\r\n{\"name\": [\"Made Up\"]}".into(),
            "HTTP/1.1 200 OK\r\n\r\n[\"Made Up\"]".into(),
            named("a\nb"),
            named(&"x".repeat(41)),
            format!("HTTP/1.1 200 OK\r\n\r\n{}{body}", " ".repeat(ANSWER)),
            format!(
                "HTTP/1.1 200 OK\r\nx: {}\r\n\r\n{body}",
                "x".repeat(3 * ANSWER)
            ),
            String::new(),
        ] {
            folder.answers(answer.clone());
            let asked = Instant::now();
            assert_eq!(found(&folder), None, "{answer:.60}");
            assert!(asked.elapsed() < Duration::from_secs(30), "{answer:.60}");
        }
    }

    #[test]
    fn one_that_never_comes_to_an_end_is_given_up() {
        let folder = Folder::new("slow");
        let listener = UnixListener::bind(folder.0.join("speech/s")).unwrap();
        std::thread::spawn(move || {
            let mut client = listener.accept().unwrap().0;
            let mut next: &[u8] = b"HTTP/1.1 200 OK\r\n\r\n";
            while client.write_all(next).is_ok() {
                std::thread::sleep(Duration::from_millis(20));
                next = b" ";
            }
        });
        let asked = Instant::now();
        assert_eq!(found(&folder), None);
        assert!(asked.elapsed() < Duration::from_secs(30));
    }

    #[test]
    fn only_a_socket_of_his_in_a_closed_folder_of_his_is_looked_at() {
        let folder = Folder::new("place");
        let place = folder.0.join("speech");
        let mode = |to| std::fs::set_permissions(&place, PermissionsExt::from_mode(to)).unwrap();
        assert_eq!(std::fs::metadata(&place).unwrap().mode() & 0o7777, 0o700);
        folder.is_called("Made Up");
        for open in [0o755, 0o770, 0o701] {
            mode(open);
            assert_eq!(found(&folder), None);
        }
        mode(0o700);
        assert!(found(&folder).is_some());
        std::fs::rename(place.join("s"), place.join("other")).unwrap();
        std::os::unix::fs::symlink(place.join("other"), place.join("s")).unwrap();
        assert_eq!(found(&folder), None, "a link");
        std::fs::rename(place.join("other"), place.join("s")).unwrap();
        assert!(found(&folder).is_some());
        std::fs::rename(&place, folder.0.join("moved")).unwrap();
        std::os::unix::fs::symlink(folder.0.join("moved"), &place).unwrap();
        assert_eq!(found(&folder), None, "a link to the folder");
        let long = Path::new("/").join("x".repeat(PATH - 10));
        assert!(!too_long(&long) && too_long(&long.join("y")));
    }

    #[test]
    fn a_socket_left_behind_asks_nothing_and_turns_nothing_on() {
        let folder = Folder::new("left");
        drop(UnixListener::bind(folder.0.join("speech/s")).unwrap());
        assert!(folder.0.join("speech/s").exists());
        let told = Told::default();
        ask(&folder.0, true, never, told.tell()).unwrap();
        assert_eq!((folder.file(), told.all().len()), (None, 0));
        assert_eq!(status(&folder.0), Status::default());
    }

    #[test]
    fn a_call_asks_once_for_each_name_and_either_answer_stays() {
        for (yes, kept) in [(true, "yes"), (false, "no")] {
            let (folder, told) = (Folder::new(kept), Told::default());
            folder.is_called("Made Up");
            let asked = RefCell::new(Vec::new());
            let answer = |name: &str| {
                asked.borrow_mut().push(name.to_string());
                yes
            };
            ask(&folder.0, false, answer, told.tell()).unwrap();
            assert_eq!(folder.file(), Some(format!("{kept} Made Up")));
            assert_eq!(told.all(), [if yes { "Made Up" } else { "" }]);
            ask(&folder.0, false, never, told.tell()).unwrap();
            assert_eq!(status(&folder.0).said, Some(yes));
            folder.is_called("Another");
            assert_eq!(
                status(&folder.0).said,
                None,
                "what he said was to the first"
            );
            ask(&folder.0, false, answer, told.tell()).unwrap();
            assert_eq!(folder.file(), Some(format!("{kept} Another")));
            assert_eq!(*asked.borrow(), ["Made Up", "Another"]);
        }
    }

    #[test]
    fn after_a_no_only_he_brings_the_question_back_and_it_can_be_no_again() {
        let (folder, told) = (Folder::new("again"), Told::default());
        folder.holds("no Made Up");
        ask(&folder.0, true, never, told.tell()).unwrap();
        assert_eq!(
            folder.file().as_deref(),
            Some("no Made Up"),
            "it is not running"
        );
        folder.is_called("Made Up");
        ask(&folder.0, false, never, told.tell()).unwrap();
        ask(&folder.0, true, |_| false, told.tell()).unwrap();
        assert_eq!(folder.file().as_deref(), Some("no Made Up"));
        assert_eq!(told.all(), [""]);
        ask(&folder.0, true, |_| true, told.tell()).unwrap();
        ask(&folder.0, true, never, told.tell()).unwrap();
        assert_eq!(told.all(), ["Made Up"]);
    }

    #[test]
    fn settings_sees_who_is_there_and_what_he_said() {
        let folder = Folder::new("status");
        let sees = |name: Option<&str>, up, said| {
            let name = name.map(String::from);
            let right = Status {
                name,
                up,
                said,
                too_long: false,
            };
            assert_eq!(status(&folder.0), right);
        };
        sees(None, false, None);
        folder.holds("yes Made Up");
        sees(Some("Made Up"), false, Some(true));
        folder.is_called("Made Up");
        sees(Some("Made Up"), true, Some(true));
        settle(&folder.0, false, "Made Up", Told::default().tell()).unwrap();
        sees(Some("Made Up"), true, Some(false));
    }

    #[test]
    fn a_file_with_anything_but_one_answer_counts_as_none() {
        let folder = Folder::new("file");
        assert_eq!(stored(&folder.0), None);
        folder.holds("yes Made Up");
        assert_eq!(stored(&folder.0), Some((true, "Made Up".into())));
        for text in [
            "",
            "yes",
            "yes ",
            "Made Up",
            "YES Made Up",
            "yes  Made Up",
            "yes Made Up\n",
            "yes a\nARSLAN_SHUTDOWN",
            "maybe Made Up",
            "\u{feff}yes Made Up",
            "127.0.0.1:8123",
            &format!("yes {}", "x".repeat(41)),
        ] {
            folder.holds(text);
            assert_eq!(stored(&folder.0), None, "{text:?}");
        }
        std::fs::write(folder.0.join(FILE), b"yes \xff").unwrap();
        assert_eq!(stored(&folder.0), None);
        std::fs::remove_file(folder.0.join(FILE)).unwrap();
        std::fs::write(folder.0.join("other"), "yes Made Up").unwrap();
        std::os::unix::fs::symlink(folder.0.join("other"), folder.0.join(FILE)).unwrap();
        assert_eq!(stored(&folder.0), None);
    }

    #[test]
    fn off_is_told_whatever_the_file_holds() {
        let (folder, told) = (Folder::new("off"), Told::default());
        for (text, left) in [
            (None, None),
            (Some("yes Made Up"), Some("no Made Up")),
            (Some("no Made Up"), Some("no Made Up")),
            (Some("yes a\nb"), None),
        ] {
            if let Some(text) = text {
                folder.holds(text);
            }
            off(&folder.0, told.tell()).unwrap();
            assert_eq!(folder.file().as_deref(), left);
            assert_eq!(told.all(), [""]);
        }
    }

    #[test]
    fn a_start_tells_a_yes_and_nothing_else() {
        let folder = Folder::new("start");
        let mut pipe = Vec::new();
        at_start(&folder.0, &mut pipe).unwrap();
        for no in ["no Made Up", "yes a\nARSLAN_SHUTDOWN"] {
            folder.holds(no);
            at_start(&folder.0, &mut pipe).unwrap();
        }
        assert!(pipe.is_empty());
        folder.holds("yes Made Up");
        at_start(&folder.0, &mut pipe).unwrap();
        assert_eq!(pipe, b"ARSLAN_SPEECH_SERVER Made Up\n");
    }

    #[test]
    fn a_yes_that_cannot_be_kept_or_told_is_none_in_both() {
        let (folder, told) = (Folder::new("fault"), Told::default());
        let broken = |_: &str| Err(io::Error::from(io::ErrorKind::BrokenPipe));
        folder.holds("yes Before");
        assert!(settle(&folder.0, true, "Made Up", broken).is_err());
        assert_eq!(folder.file(), None);
        std::fs::create_dir(folder.0.join(format!("{FILE}.new"))).unwrap(); // so that nothing can be written there
        for yes in [true, false] {
            folder.holds("yes Before");
            assert!(settle(&folder.0, yes, "Made Up", told.tell()).is_err());
            assert_eq!((folder.file(), told.all()), (None, vec![String::new()]));
        }
    }

    #[test]
    fn a_no_the_backend_did_not_hear_is_still_kept() {
        let folder = Folder::new("unheard");
        folder.holds("yes Made Up");
        let broken = |_: &str| Err(io::Error::from(io::ErrorKind::BrokenPipe));
        assert!(settle(&folder.0, false, "Made Up", broken).is_err());
        assert_eq!(folder.file().as_deref(), Some("no Made Up"));
    }

    #[test]
    fn what_both_sides_have_to_agree_on_is_the_same_in_both() {
        let entry = include_str!("../../../packaging/server_entry.py");
        assert!(entry.contains(&format!("SPEECH_SERVER = \"{LINE}\"")));
        let backend = include_str!("../../../server/services/voice/own_server.py");
        for same in [
            format!("_PATH = {PATH}\n"),
            format!("_ANSWER = {ANSWER}\n"),
            "/v1/audio/voices\"".into(),
            "/ \"speech\"\n".into(),
        ] {
            assert!(backend.contains(&same), "{same}");
        }
    }
}
