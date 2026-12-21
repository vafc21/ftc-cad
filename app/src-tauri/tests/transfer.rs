//! Sending robot STEP files to the server and getting them from it, against a stand-in for the
//! server on this computer that answers by hand.

use std::collections::HashMap;
use std::fs;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::Path;
use std::thread::{self, JoinHandle};

use ftccad_app::engine::EngineError;
use ftccad_app::files::{FileState, FileStore};
use ftccad_app::settings::{KeyStore, Settings};
use ftccad_app::transfer::{Progress, download, has_file, upload, way_to_server};
use sha2::{Digest, Sha256};
use tempfile::TempDir;

const UNREACHABLE: &str = "The server can't be reached.";
const DAMAGED: &str = "The file was damaged on the way. Try again.";
const FULL: &str = "The server is almost full, so it can't take new files. Ask Vlad to make room.";
/// Made up for the tests: a real key is made by the app when it joins.
const KEY: &str = "test-key-7f3a9c1e5b2d4f6a8c0e1b3d5f7a9c2e";

fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// Three and a bit MiB, so that progress comes more than once.
fn file_bytes() -> Vec<u8> {
    (0..3 * 1024 * 1024 + 12_345)
        .map(|i: u32| (i % 251) as u8)
        .collect()
}

/// A request as the stand-in saw it. Header names in small letters.
#[derive(Debug)]
struct Seen {
    method: String,
    path: String,
    headers: HashMap<String, String>,
    body: Vec<u8>,
}

/// What the stand-in does with one connection.
enum Answer {
    /// Reads the whole request, then answers with this status and body.
    With(u16, Vec<u8>),
    /// Reads the head and half the body, then closes the connection.
    CutHalfway,
    /// Reads the request, then answers 200 with the length of `bytes` but only half of them, and
    /// closes the connection.
    SendHalf(Vec<u8>),
}

fn json(text: &str) -> Vec<u8> {
    text.as_bytes().to_vec()
}

/// A server on this computer that takes one connection per answer, one after the other, and
/// hands back what was asked.
fn stand_in(answers: Vec<Answer>) -> (String, JoinHandle<Vec<Seen>>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let handle = thread::spawn(move || {
        let mut seen = Vec::new();
        for answer in answers {
            let (mut stream, _) = listener.accept().unwrap();
            let (mut request, mut rest) = read_head(&mut stream);
            let length: usize =
                (request.headers.get("content-length")).map_or(0, |length| length.parse().unwrap());
            let wanted = match answer {
                Answer::CutHalfway => length / 2,
                _ => length,
            };
            while rest.len() < wanted {
                let mut buffer = vec![0; 64 * 1024];
                let read = stream.read(&mut buffer).unwrap_or(0);
                if read == 0 {
                    break;
                }
                rest.extend_from_slice(&buffer[..read]);
            }
            rest.truncate(wanted);
            request.body = rest;
            let is_head = request.method == "HEAD";
            seen.push(request);
            match answer {
                Answer::With(status, body) => {
                    let head = format!(
                        "HTTP/1.1 {status} Whatever\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                        body.len()
                    );
                    let _ = stream.write_all(head.as_bytes());
                    if !is_head {
                        let _ = stream.write_all(&body);
                    }
                }
                Answer::CutHalfway => {}
                Answer::SendHalf(bytes) => {
                    let head = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                        bytes.len()
                    );
                    let _ = stream.write_all(head.as_bytes());
                    let _ = stream.write_all(&bytes[..bytes.len() / 2]);
                }
            }
            let _ = stream.flush();
        }
        seen
    });
    (url, handle)
}

/// The request line and headers, and whatever of the body came with them.
fn read_head(stream: &mut TcpStream) -> (Seen, Vec<u8>) {
    let mut bytes = Vec::new();
    let mut buffer = [0; 4096];
    let end = loop {
        if let Some(at) = bytes.windows(4).position(|w| w == b"\r\n\r\n") {
            break at;
        }
        let read = stream.read(&mut buffer).unwrap();
        assert!(read > 0, "the request ended before its head");
        bytes.extend_from_slice(&buffer[..read]);
    };
    let head = String::from_utf8(bytes[..end].to_vec()).unwrap();
    let mut lines = head.split("\r\n");
    let mut first = lines.next().unwrap().split(' ');
    let method = first.next().unwrap().to_string();
    let path = first.next().unwrap().to_string();
    let headers = lines
        .map(|line| {
            let (name, value) = line.split_once(':').unwrap();
            (name.trim().to_lowercase(), value.trim().to_string())
        })
        .collect();
    let rest = bytes[end + 4..].to_vec();
    let seen = Seen {
        method,
        path,
        headers,
        body: Vec::new(),
    };
    (seen, rest)
}

/// An address where nothing answers.
fn nobody() -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    format!("http://{}", listener.local_addr().unwrap())
}

/// A file of `file_bytes()` in its own folder.
struct Source {
    bytes: Vec<u8>,
    sha256: String,
    folder: TempDir,
}

impl Source {
    fn new() -> Source {
        let bytes = file_bytes();
        let folder = TempDir::new().unwrap();
        fs::write(folder.path().join("robot.step"), &bytes).unwrap();
        Source {
            sha256: sha256_hex(&bytes),
            bytes,
            folder,
        }
    }

    fn path(&self) -> std::path::PathBuf {
        self.folder.path().join("robot.step")
    }
}

/// The names in the store's folder of files, which it makes only when it keeps one.
fn files_in(data: &Path) -> Vec<String> {
    let mut names: Vec<String> = fs::read_dir(data.join("files"))
        .into_iter()
        .flatten()
        .map(|entry| entry.unwrap().file_name().to_string_lossy().into())
        .collect();
    names.sort();
    names
}

fn message(result: Result<impl std::fmt::Debug, EngineError>) -> String {
    let error = result.expect_err("an error");
    assert_eq!(error.kind, "server", "{}", error.message);
    error.message
}

#[test]
fn upload_sends_the_key_the_length_and_the_bytes() {
    let source = Source::new();
    let answer = format!(
        r#"{{"sha256": "{}", "size": {}}}"#,
        source.sha256,
        source.bytes.len()
    );
    let (url, server) = stand_in(vec![Answer::With(200, json(&answer))]);
    let mut progress = Vec::new();
    upload(&url, KEY, &source.path(), &source.sha256, &mut |p| {
        progress.push(p)
    })
    .unwrap();
    let seen = server.join().unwrap();
    let request = &seen[0];
    assert_eq!(request.method, "PUT");
    assert_eq!(request.path, format!("/files/{}", source.sha256));
    assert_eq!(request.headers["authorization"], format!("Bearer {KEY}"));
    let length = source.bytes.len() as u64;
    assert_eq!(request.headers["content-length"], length.to_string());
    assert!(request.body == source.bytes, "other bytes arrived");
    let last = *progress.last().unwrap();
    assert_eq!((last.done, last.total), (length, length));
    assert!(progress.iter().all(|p| p.total == length));
    assert!(progress.windows(2).all(|w| w[0].done < w[1].done));
    // At most once per MiB, and at the start and the end.
    assert!(progress.len() >= 3, "{progress:?}");
    assert!(progress.len() <= 5, "{progress:?}");
}

#[test]
fn an_upload_cut_off_is_an_error_and_a_second_try_works() {
    let source = Source::new();
    let (url, server) = stand_in(vec![Answer::CutHalfway, Answer::With(200, json("{}"))]);
    let send = || upload(&url, KEY, &source.path(), &source.sha256, &mut |_| {});
    assert_eq!(message(send()), UNREACHABLE);
    send().unwrap();
    let seen = server.join().unwrap();
    assert_eq!(seen.len(), 2);
    assert!(seen[1].body == source.bytes, "other bytes arrived");
}

#[test]
fn a_server_refusal_brings_its_sentence() {
    let source = Source::new();
    let long = "Long. ".repeat(100);
    let (url, _server) = stand_in(vec![
        Answer::With(507, json(&format!(r#"{{"error": "{FULL}"}}"#))),
        Answer::With(400, json(&format!(r#"{{"error": "{long}"}}"#))),
        Answer::With(500, json("Internal Server Error")),
    ]);
    let send = || upload(&url, KEY, &source.path(), &source.sha256, &mut |_| {});
    assert_eq!(message(send()), FULL);
    assert_eq!(message(send()), long.chars().take(300).collect::<String>());
    assert_eq!(message(send()), "The server had a problem. Try again.");
}

#[test]
fn download_checks_the_hash_and_keeps_nothing_when_damaged() {
    let bytes = file_bytes();
    let sha256 = sha256_hex(&bytes);
    let mut wrong = bytes.clone();
    wrong[1000] ^= 1;
    let (url, server) = stand_in(vec![
        Answer::With(200, wrong),
        Answer::With(200, bytes.clone()),
    ]);
    let data = TempDir::new().unwrap();
    let store = FileStore::new(data.path());

    assert_eq!(
        message(download(&url, KEY, &sha256, &store, &mut |_| {})),
        DAMAGED
    );
    assert_eq!(store.state(&sha256), FileState::Missing);
    assert_eq!(files_in(data.path()), Vec::<String>::new());

    let mut progress = Vec::new();
    download(&url, KEY, &sha256, &store, &mut |p| progress.push(p)).unwrap();
    assert_eq!(store.state(&sha256), FileState::Stored);
    assert_eq!(fs::read(store.step(&sha256).unwrap()).unwrap(), bytes);
    assert_eq!(files_in(data.path()), [format!("{sha256}.step")]);
    let length = bytes.len() as u64;
    let last: Progress = *progress.last().unwrap();
    assert_eq!((last.done, last.total), (length, length));
    assert!(progress.len() <= 5, "{progress:?}");

    let seen = server.join().unwrap();
    assert_eq!(seen[1].method, "GET");
    assert_eq!(seen[1].path, format!("/files/{sha256}"));
    assert_eq!(seen[1].headers["authorization"], format!("Bearer {KEY}"));
    // A file the store has is not asked for again.
    download(&nobody(), KEY, &sha256, &store, &mut |_| {}).unwrap();
}

#[test]
fn a_download_cut_off_leaves_nothing() {
    let bytes = file_bytes();
    let sha256 = sha256_hex(&bytes);
    let (url, _server) = stand_in(vec![Answer::SendHalf(bytes)]);
    let data = TempDir::new().unwrap();
    let store = FileStore::new(data.path());
    assert_eq!(
        message(download(&url, KEY, &sha256, &store, &mut |_| {})),
        UNREACHABLE
    );
    assert_eq!(store.state(&sha256), FileState::Missing);
    assert_eq!(files_in(data.path()), Vec::<String>::new());
}

#[test]
fn has_file_reads_200_and_404() {
    let sha256 = sha256_hex(b"a file");
    let (url, server) = stand_in(vec![
        Answer::With(200, Vec::new()),
        Answer::With(404, json(r#"{"error": "Not found."}"#)),
        Answer::With(401, json(r#"{"error": "That key is not valid."}"#)),
    ]);
    assert!(has_file(&url, KEY, &sha256).unwrap());
    assert!(!has_file(&url, KEY, &sha256).unwrap());
    // A HEAD answer has no body, so no sentence comes with a refusal.
    assert_eq!(
        message(has_file(&url, KEY, &sha256)),
        "The server had a problem. Try again."
    );
    let seen = server.join().unwrap();
    assert_eq!(seen[0].method, "HEAD");
    assert_eq!(seen[0].path, format!("/files/{sha256}"));
    assert_eq!(seen[0].headers["authorization"], format!("Bearer {KEY}"));
    assert_eq!(message(has_file(&nobody(), KEY, &sha256)), UNREACHABLE);
}

#[test]
fn the_key_is_never_in_an_error() {
    let source = Source::new();
    let data = TempDir::new().unwrap();
    let store = FileStore::new(data.path());
    let (url, _server) = stand_in(vec![
        Answer::CutHalfway,
        Answer::With(403, json(r#"{"error": "Only a builder can do this."}"#)),
        Answer::SendHalf(source.bytes.clone()),
        Answer::With(200, b"other bytes".to_vec()),
        Answer::With(500, Vec::new()),
    ]);
    let errors = [
        upload(&url, KEY, &source.path(), &source.sha256, &mut |_| {}).unwrap_err(),
        upload(&url, KEY, &source.path(), &source.sha256, &mut |_| {}).unwrap_err(),
        download(&url, KEY, &source.sha256, &store, &mut |_| {}).unwrap_err(),
        download(&url, KEY, &source.sha256, &store, &mut |_| {}).unwrap_err(),
        has_file(&url, KEY, &source.sha256).unwrap_err(),
        has_file(&nobody(), KEY, &source.sha256).unwrap_err(),
        upload(&nobody(), KEY, &source.path(), &source.sha256, &mut |_| {}).unwrap_err(),
        has_file(&url, KEY, "not a sha256").unwrap_err(),
    ];
    for error in errors {
        assert!(!error.message.contains(KEY), "{}", error.message);
        assert!(!format!("{error:?}").contains(KEY), "{error:?}");
    }
}

#[test]
fn no_server_set_up_is_unreachable() {
    let folder = TempDir::new().unwrap();
    let settings = Settings::new(folder.path().join("settings.json"), KeyStore::in_memory());
    assert_eq!(message(way_to_server(&settings)), UNREACHABLE);
}
