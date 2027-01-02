//! A call's line to the server (docs/specs/2026-12-23-voice.md, "How the sound travels").
//!
//! Down: one long answer of the server, a JSON object a line, copied to the helper as it is: what to say, the sound of
//! it, and where a speech ends; and for the window, the words of each sentence. Up: the few lines of the helper that say what he heard and what he stopped. Neither
//! the sound nor a command passes through the page.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::{mpsc, Mutex, Weak};
use std::time::Duration;

/// The server sends an empty line every second; this long without one, and it is gone.
const SILENCE: Duration = Duration::from_secs(10);
/// No line is longer: a piece of sound is far below it. A server that sends more without an end is taken for gone.
const LONGEST_LINE: u64 = 16 * 1024 * 1024;

pub struct Line {
    port: u16,
    token: Option<String>,
    conversation: String,
    call: String,
    locale: String,
}

impl Line {
    /// `locale` is the one the helper hears in: the server speaks and asks for replies in the same language.
    pub fn new(
        port: u16,
        token: Option<String>,
        conversation: &str,
        call: u128,
        locale: &str,
    ) -> Self {
        Line {
            port,
            token,
            conversation: escaped(conversation),
            call: call.to_string(),
            locale: escaped(locale),
        }
    }

    fn head(&self, method: &str, path: &str) -> String {
        let auth = self
            .token
            .as_ref()
            .map(|t| format!("Authorization: Bearer {t}\r\n"))
            .unwrap_or_default();
        format!(
            "{method} /api/v1/voice/{path} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\n{auth}Connection: close\r\n",
            self.port
        )
    }

    fn down_request(&self) -> String {
        let path = format!(
            "call?conversation={}&call={}&lang={}",
            self.conversation, self.call, self.locale
        );
        format!("{}\r\n", self.head("GET", &path))
    }

    fn up_request(&self, line: &str) -> String {
        format!(
            "{}Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{line}",
            self.head("POST", &format!("heard?call={}", self.call)),
            line.len()
        )
    }

    fn ask(&self, request: &str, patience: Duration) -> std::io::Result<TcpStream> {
        let addr = SocketAddr::from(([127, 0, 0, 1], self.port));
        let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(2))?;
        stream.set_read_timeout(Some(patience))?;
        stream.write_all(request.as_bytes())?;
        Ok(stream)
    }

    /// Carries the server's commands to the helper, and what is for the window to `show`, for as long as both are there.
    /// False if it was the server that went.
    pub fn listen<W: Write>(&self, helper: Weak<Mutex<W>>, show: impl FnMut(String)) -> bool {
        match self.ask(&self.down_request(), SILENCE) {
            Ok(stream) => carry(stream, helper, show),
            Err(_) => helper.upgrade().is_none(),
        }
    }

    /// Tells the server the helper's lines, one after the other, until the helper is gone. Without the line of a stop
    /// the server would go on speaking, so that one is tried three times.
    pub fn report(&self, lines: mpsc::Receiver<String>) {
        for line in lines {
            let tries = if kind(&line).as_deref() == Some("stopped") {
                3
            } else {
                1
            };
            for _ in 0..tries {
                if self.tell(&line) {
                    break;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        }
    }

    /// Whether there was an answer, whichever it was.
    fn tell(&self, line: &str) -> bool {
        self.ask(&self.up_request(line), Duration::from_secs(5))
            .and_then(|mut answer| answer.read(&mut [0u8; 512]))
            .is_ok_and(|n| n > 0)
    }
}

/// Whether the server has to hear this line of the helper. What he said goes in as his message, through the page.
pub fn goes_up(line: &str) -> bool {
    match kind(line).as_deref() {
        Some("speaking" | "quiet" | "stopped" | "waited" | "paused" | "ended") => true,
        Some("state") => line.contains("\"secondEar\""), // the server keeps the log
        _ => false,
    }
}

fn kind(line: &str) -> Option<String> {
    let line = serde_json::from_str::<serde_json::Value>(line).ok()?;
    line["t"].as_str().map(str::to_string)
}

/// `helper` is weak, and held only while a line is written: the helper ends when the last strong reference to its input
/// goes (see `voice::pump`). A line that is not a JSON object is the answer's head, a chunk's length or a sign of life; one
/// that begins with a "t" is for the window, as the helper's own are.
fn carry<R: Read, W: Write>(
    answer: R,
    helper: Weak<Mutex<W>>,
    mut show: impl FnMut(String),
) -> bool {
    let mut lines = bounded(BufReader::new(answer), LONGEST_LINE);
    let accepted = lines.next().is_some_and(|l| l.contains(" 200 "));
    for line in lines.take_while(|_| accepted) {
        let Some(input) = helper.upgrade() else {
            return true;
        };
        if line.starts_with(r#"{"t":"#) {
            show(line);
        } else if line.starts_with('{') {
            let mut input = input.lock().unwrap();
            if writeln!(input, "{line}")
                .and_then(|_| input.flush())
                .is_err()
            {
                return true;
            }
        }
    }
    helper.upgrade().is_none()
}

/// The lines of `answer`, up to its end or to one that is longer than `longest`.
fn bounded<R: BufRead>(mut answer: R, longest: u64) -> impl Iterator<Item = String> {
    std::iter::from_fn(move || {
        let mut line = String::new();
        let read = answer.by_ref().take(longest).read_line(&mut line).ok()?;
        if read == 0 || (read as u64 == longest && !line.ends_with('\n')) {
            return None;
        }
        Some(line.trim_end_matches(['\r', '\n']).to_string())
    })
}

fn escaped(text: &str) -> String {
    text.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                (b as char).to_string()
            }
            _ => format!("%{b:02X}"),
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::sync::Arc;

    fn line(port: u16) -> Line {
        Line::new(port, Some("tok".into()), "c 1&x=2", 7, "zh-CN")
    }

    fn carried(answer: &str) -> (bool, String) {
        let helper = Arc::new(Mutex::new(Vec::new()));
        let alive = carry(answer.as_bytes(), Arc::downgrade(&helper), |line| {
            panic!("for the window: {line}")
        });
        let got = String::from_utf8(helper.lock().unwrap().clone()).unwrap();
        (alive, got)
    }

    #[test]
    fn only_commands_reach_the_helper_with_and_without_chunks() {
        let (say, end) = (
            r#"{"c":"say","n":1,"s":1,"text":"好 200 "}"#, // lang-check: allow (a reply in Chinese)
            r#"{"c":"end","n":1}"#,
        );
        let head = "HTTP/1.1 200 OK\r\ncontent-type: application/x-ndjson\r\n";
        let plain = format!("{head}\r\n{say}\n\n{end}\n");
        let chunked = format!(
            "{head}transfer-encoding: chunked\r\n\r\n2d\r\n{say}\n\r\n1\r\n\n\r\n12\r\n{end}\n\r\n0\r\n\r\n"
        );
        for answer in [plain, chunked] {
            assert_eq!(carried(&answer), (false, format!("{say}\n{end}\n")));
        }
    }

    #[test]
    fn a_refusal_carries_nothing() {
        let answer = "HTTP/1.1 401 Unauthorized\r\n\r\n{\"detail\":\"no 200 here\"}\n";
        assert_eq!(carried(answer), (false, String::new()));
    }

    #[test]
    fn it_ends_without_a_fault_when_the_helper_is_gone() {
        let helper = Arc::new(Mutex::new(Vec::<u8>::new()));
        let weak = Arc::downgrade(&helper);
        drop(helper);
        assert!(carry("HTTP/1.1 200 OK\r\n\r\n".as_bytes(), weak, drop));
    }

    #[test]
    fn the_words_of_a_sentence_go_to_the_window_and_not_to_the_helper() {
        let (words, say) = (
            r#"{"t": "words", "n": 1, "s": 1, "text": "Good"}"#,
            r#"{"c": "say", "n": 1, "s": 1, "text": "Good"}"#,
        );
        let helper = Arc::new(Mutex::new(Vec::new()));
        let mut shown = Vec::new();
        let answer = format!("HTTP/1.1 200 OK\r\n\r\n{words}\n{say}\n");
        carry(answer.as_bytes(), Arc::downgrade(&helper), |line| {
            shown.push(line)
        });
        assert_eq!(shown, [words]);
        assert_eq!(
            String::from_utf8(helper.lock().unwrap().clone()).unwrap(),
            format!("{say}\n")
        );
    }

    #[test]
    fn a_line_that_never_ends_is_the_end() {
        let all = |text: &'static str| bounded(text.as_bytes(), 8).collect::<Vec<_>>();
        assert_eq!(all("a\r\n\n1234567\nlast"), ["a", "", "1234567", "last"]);
        assert_eq!(all("a\n123456789\nb\n"), ["a"]);
        let endless = format!(
            "HTTP/1.1 200 OK\r\n\r\n{{{}",
            "x".repeat(LONGEST_LINE as usize)
        );
        assert_eq!(carried(&endless), (false, String::new()));
    }

    #[test]
    fn what_he_said_and_how_loud_he_is_does_not_go_up() {
        for up in [
            r#"{"t":"speaking","n":1,"s":2}"#,
            r#"{"t":"quiet"}"#,
            r#"{"t":"stopped","n":1,"s":2,"dropped":1,"by":"voice"}"#,
            r#"{"t":"waited","ms":120,"took":310}"#,
            r#"{"t":"paused","ms":912}"#,
            r#"{"t":"state","secondEar":false}"#,
            r#"{"t":"ended"}"#,
        ] {
            assert!(goes_up(up), "{up}");
        }
        for not in [
            r#"{"t":"final","text":"waited"}"#,
            r#"{"t":"partial","text":"x"}"#,
            r#"{"t":"level","out":0.1}"#,
            r#"{"t":"state","muted":true}"#,
            "garbage",
        ] {
            assert!(!goes_up(not), "{not}");
        }
    }

    #[test]
    fn both_ways_over_a_real_connection() {
        let server = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = server.local_addr().unwrap().port();
        let asked = std::thread::spawn(move || {
            let mut seen = Vec::new();
            for answer in [
                "HTTP/1.1 200 OK\r\n\r\n{\"c\":\"end\",\"n\":1}\n",
                "HTTP/1.1 200 OK\r\n\r\n",
            ] {
                let (mut s, _) = server.accept().unwrap();
                let mut request = [0u8; 2048];
                let n = s.read(&mut request).unwrap();
                seen.push(String::from_utf8_lossy(&request[..n]).to_string());
                s.write_all(answer.as_bytes()).unwrap();
            }
            seen
        });
        let helper = Arc::new(Mutex::new(Vec::new()));
        assert!(!line(port).listen(Arc::downgrade(&helper), drop));
        assert_eq!(&*helper.lock().unwrap(), b"{\"c\":\"end\",\"n\":1}\n");
        let (tx, rx) = mpsc::channel();
        tx.send(r#"{"t":"quiet"}"#.to_string()).unwrap();
        drop(tx);
        line(port).report(rx);
        let seen = asked.join().unwrap();
        assert!(seen[0].starts_with(
            "GET /api/v1/voice/call?conversation=c%201%26x%3D2&call=7&lang=zh-CN HTTP/1.1\r\n"
        ));
        assert!(seen[1].starts_with("POST /api/v1/voice/heard?call=7 HTTP/1.1\r\n"));
        assert!(seen[1].ends_with("Content-Length: 13\r\n\r\n{\"t\":\"quiet\"}"));
        assert!(seen
            .iter()
            .all(|r| r.contains("Authorization: Bearer tok\r\n")));
    }

    /// A server that goes away `lost` times before it answers; how often it was told each line.
    fn told(lines: &[&str], lost: usize) -> Vec<String> {
        let server = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = server.local_addr().unwrap().port();
        let (seen, all) = mpsc::channel();
        std::thread::spawn(move || {
            for (i, s) in server.incoming().enumerate() {
                let mut s = s.unwrap();
                let mut request = [0u8; 2048];
                let n = s.read(&mut request).unwrap();
                let request = String::from_utf8_lossy(&request[..n]).to_string();
                let _ = seen.send(request.rsplit("\r\n").next().unwrap().to_string());
                if i >= lost {
                    s.write_all(b"HTTP/1.1 200 OK\r\n\r\n").unwrap();
                }
            }
        });
        let (tx, rx) = mpsc::channel();
        for l in lines {
            tx.send(l.to_string()).unwrap();
        }
        drop(tx);
        line(port).report(rx);
        all.try_iter().collect()
    }

    #[test]
    fn a_stop_that_did_not_get_through_is_told_again() {
        let stopped = r#"{"t":"stopped","n":1,"s":2,"dropped":1,"by":"voice"}"#;
        let quiet = r#"{"t":"quiet"}"#;
        assert_eq!(told(&[stopped, quiet], 0), [stopped, quiet]);
        assert_eq!(
            told(&[stopped, quiet], 2),
            [stopped, stopped, stopped, quiet]
        );
        assert_eq!(told(&[stopped], 9), [stopped, stopped, stopped]);
        assert_eq!(told(&[quiet, stopped], 1), [quiet, stopped]);
    }
}
