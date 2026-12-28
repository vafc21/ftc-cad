//! Sending a robot's STEP files to the server and getting them from it, with progress
//! (`PUT`/`GET`/`HEAD /files/<sha256>`). The window never sees these bytes: Rust sends them
//! itself, from the file store and into it.
//!
//! The key goes only in the `Authorization` header: never into an error or a log. As in
//! `updates.rs`, no proxy and no redirects. A 500 MB file on school Wi-Fi takes minutes, so
//! there is no limit on the whole; a connection that brings nothing for `STALL` is given up.
//!
//! Uploads go with reqwest's async client: the server may refuse one before it reads the body
//! (no key, no right, almost full), and only the async client then hands over the answer with
//! its sentence. The blocking one first finishes sending, which fails. A file too big for the
//! server is refused here, before any of it is sent.

use std::fs::File;
use std::io::{self, Read};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use futures_util::stream::{self, Stream};
use serde::{Deserialize, Serialize};
use tauri::State;
use tauri::ipc::Channel;
use tauri_plugin_http::reqwest::blocking::{self, Client};
use tauri_plugin_http::reqwest::header::CONTENT_LENGTH;
use tauri_plugin_http::reqwest::{self, Body, StatusCode, redirect};
use tokio::io::AsyncReadExt;
use tokio::sync::mpsc;
use tokio::time::timeout;

use crate::background;
use crate::engine::EngineError;
use crate::files::{FileStore, MAX_IMPORT_BYTES, cant_read, is_sha256};
use crate::settings::{Settings, is_way_safe};

pub const UNREACHABLE: &str = "The server can't be reached.";
/// The server's own sentence for a file over `MAX_IMPORT_BYTES`, which the laptop says before it
/// sends any of it: the server's 413 comes with a closed connection, which on Linux can reset it
/// before the answer is read. The file store takes no larger file, so only a laptop that
/// doesn't check gets the 413.
const TOO_BIG: &str = "This file is over 500 MB, the largest the server takes.";
/// For a refusal without a sentence, as the window says it.
const PROBLEM: &str = "The server had a problem. Try again.";
const MAX_SENTENCE_CHARS: usize = 300;
/// A refusal's answer is one short sentence in JSON.
const MAX_REFUSAL_BYTES: u64 = 64 * 1024;
const CONNECT: Duration = Duration::from_secs(20);
/// How long a connection may bring nothing before it is given up.
const STALL: Duration = Duration::from_secs(60);
/// The most that is read at once.
const CHUNK: usize = 64 * 1024;
/// Progress is passed on at the start, after each such number of bytes, and at the end.
const REPORT_EVERY: u64 = 1024 * 1024;

/// Bytes sent or received of a file.
#[derive(Debug, Serialize, Clone, Copy, PartialEq)]
pub struct Progress {
    pub done: u64,
    pub total: u64,
}

/// Whether the server has the file with this SHA-256.
pub fn has_file(url: &str, key: &str, sha256: &str) -> Result<bool, EngineError> {
    has_file_within(url, key, sha256, STALL)
}

/// Sends `file`, whose SHA-256 is `sha256`, to the server.
pub fn upload(
    url: &str,
    key: &str,
    file: &Path,
    sha256: &str,
    on_progress: &mut dyn FnMut(Progress),
) -> Result<(), EngineError> {
    upload_within(url, key, file, sha256, on_progress, STALL)
}

/// Gets the file with this SHA-256 from the server into the store, unless the store has it.
/// Bytes with another SHA-256 are not kept.
pub fn download(
    url: &str,
    key: &str,
    sha256: &str,
    store: &FileStore,
    on_progress: &mut dyn FnMut(Progress),
) -> Result<(), EngineError> {
    download_within(url, key, sha256, store, on_progress, STALL)
}

/// The server and the key, if this laptop has joined and the way to the server is safe.
pub fn way_to_server(settings: &Settings) -> Result<(String, String), EngineError> {
    let (url, key) = settings.server_and_key().ok_or_else(unreachable)?;
    if !is_way_safe(url.clone()) {
        return Err(unreachable());
    }
    Ok((url, key))
}

fn has_file_within(
    url: &str,
    key: &str,
    sha256: &str,
    stall: Duration,
) -> Result<bool, EngineError> {
    checked_sha256(sha256)?;
    let client = client(stall)?;
    let ask = |client: &Client| {
        (client.head(file_url(url, sha256)))
            .bearer_auth(key)
            .send()
            .map_err(no_answer)
    };
    match ask(&client)?.status() {
        StatusCode::OK => Ok(true),
        StatusCode::NOT_FOUND => Ok(false),
        _ => Err(refusal_of_get(&client, url, key, sha256)),
    }
}

/// A HEAD answer has no body, so a refused one is asked again as a GET, whose answer brings the
/// sentence: a key that was removed, a server that is busy. A GET that is not refused has
/// nothing to say about it, and its file is not read.
fn refusal_of_get(client: &Client, url: &str, key: &str, sha256: &str) -> EngineError {
    let answer = (client.get(file_url(url, sha256))).bearer_auth(key).send();
    match answer {
        Ok(response) if response.status() != StatusCode::OK => refusal(response),
        Ok(_) => refusal_in(b""),
        Err(error) => no_answer(error),
    }
}

/// The request runs on Tauri's runtime, while this thread passes progress on and gives up if
/// nothing has moved for `stall`. Giving up drops the request, which closes its connection.
fn upload_within(
    url: &str,
    key: &str,
    file: &Path,
    sha256: &str,
    on_progress: &mut dyn FnMut(Progress),
    stall: Duration,
) -> Result<(), EngineError> {
    checked_sha256(sha256)?;
    let source = File::open(file).map_err(|_| cant_read())?;
    let total = source.metadata().map_err(|_| cant_read())?.len();
    if total > MAX_IMPORT_BYTES {
        return Err(EngineError::new("server", TOO_BIG));
    }
    let url = file_url(url, sha256);
    tauri::async_runtime::block_on(send_file(url, key, source, total, on_progress, stall))
}

async fn send_file(
    url: String,
    key: &str,
    source: File,
    total: u64,
    on_progress: &mut dyn FnMut(Progress),
    stall: Duration,
) -> Result<(), EngineError> {
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(redirect::Policy::none())
        .connect_timeout(CONNECT)
        .build()
        .map_err(no_client)?;
    let (tell, mut told) = mpsc::unbounded_channel();
    let failed = Arc::new(AtomicBool::new(false));
    let body = Body::wrap_stream(chunks_of(source, tell, failed.clone()));
    let sending = (client.put(url))
        .bearer_auth(key)
        .header(CONTENT_LENGTH, total)
        .body(body)
        .send();
    tokio::pin!(sending);
    let mut reports = Reports::new(total, on_progress);
    reports.tell(0);
    let answer = loop {
        tokio::select! {
            answer = &mut sending => break answer,
            read = timeout(stall, told.recv()) => match read {
                Ok(Some(done)) => reports.tell(done),
                // The body is sent, or the server wants no more of it: now the answer.
                Ok(None) => break timeout(stall, &mut sending).await.map_err(|_| stalled())?,
                Err(_) => return Err(stalled()),
            },
        }
    };
    // What was read before the answer came.
    while let Ok(done) = told.try_recv() {
        reports.tell(done);
    }
    match answer {
        Ok(response) if response.status() == StatusCode::OK => Ok(()),
        Ok(response) => Err(refusal_in(&answer_of(response, stall).await)),
        Err(_) if failed.load(Ordering::Relaxed) => Err(cant_read()),
        Err(error) => Err(no_answer(error)),
    }
}

/// The file in chunks, for the body. Tells `tell` the number of bytes read so far after each
/// chunk, and sets `failed` if the file can't be read.
fn chunks_of(
    source: File,
    tell: mpsc::UnboundedSender<u64>,
    failed: Arc<AtomicBool>,
) -> impl Stream<Item = io::Result<Vec<u8>>> + Send + 'static {
    let source = tokio::fs::File::from_std(source);
    stream::try_unfold(
        (source, 0, tell, failed),
        |(mut source, done, tell, failed)| async move {
            let mut chunk = vec![0; CHUNK];
            let count = match source.read(&mut chunk).await {
                Ok(0) => return Ok(None),
                Ok(count) => count,
                Err(error) => {
                    eprintln!("reading a file to send: {error}");
                    failed.store(true, Ordering::Relaxed);
                    return Err(error);
                }
            };
            chunk.truncate(count);
            let done = done + count as u64;
            let _ = tell.send(done);
            Ok(Some((chunk, (source, done, tell, failed))))
        },
    )
}

/// The first `MAX_REFUSAL_BYTES` of an answer's body, or what came of them.
async fn answer_of(mut response: reqwest::Response, stall: Duration) -> Vec<u8> {
    let mut answer = Vec::new();
    while (answer.len() as u64) < MAX_REFUSAL_BYTES {
        match timeout(stall, response.chunk()).await {
            Ok(Ok(Some(chunk))) => answer.extend_from_slice(&chunk),
            _ => break,
        }
    }
    answer
}

fn download_within(
    url: &str,
    key: &str,
    sha256: &str,
    store: &FileStore,
    on_progress: &mut dyn FnMut(Progress),
    stall: Duration,
) -> Result<(), EngineError> {
    checked_sha256(sha256)?;
    if store.original(sha256).is_some() {
        return Ok(());
    }
    let response = (client(stall)?.get(file_url(url, sha256)))
        .bearer_auth(key)
        .send()
        .map_err(no_answer)?;
    if response.status() != StatusCode::OK {
        return Err(refusal(response));
    }
    // The server always says; without it, progress comes per MiB only.
    let total = response.content_length().unwrap_or(0);
    let mut reports = Reports::new(total, on_progress);
    reports.tell(0);
    let mut reader = Counting::new(response, |done| reports.tell(done));
    let received = store.receive(sha256, &mut reader, MAX_IMPORT_BYTES);
    if reader.failed {
        // The connection broke off or stalled: the store's words would blame the file.
        return Err(unreachable());
    }
    received
}

/// The blocking client, for HEAD and GET. No proxy, which would see the key, and no redirects.
/// `stall`: how long the request may wait for the answer, and each read of the answer for
/// bytes. The blocking client puts its timeout on each read, not on the whole body.
fn client(stall: Duration) -> Result<Client, EngineError> {
    Client::builder()
        .no_proxy()
        .redirect(redirect::Policy::none())
        .connect_timeout(CONNECT)
        .timeout(stall)
        .build()
        .map_err(no_client)
}

fn no_client(error: reqwest::Error) -> EngineError {
    eprintln!("making a client for the server: {error}");
    EngineError::internal()
}

fn file_url(url: &str, sha256: &str) -> String {
    format!("{url}/files/{sha256}")
}

fn checked_sha256(sha256: &str) -> Result<(), EngineError> {
    is_sha256(sha256)
        .then_some(())
        .ok_or_else(EngineError::internal)
}

fn unreachable() -> EngineError {
    EngineError::new("server", UNREACHABLE)
}

/// reqwest's errors hold the address, never the headers.
fn no_answer(error: reqwest::Error) -> EngineError {
    eprintln!("talking to the server: {error}");
    unreachable()
}

/// The refusal in a blocking answer.
fn refusal(response: blocking::Response) -> EngineError {
    let mut answer = Vec::new();
    let _ = response.take(MAX_REFUSAL_BYTES).read_to_end(&mut answer);
    refusal_in(&answer)
}

/// The sentence of a refusal, `{"error": sentence}`, shortened.
fn refusal_in(answer: &[u8]) -> EngineError {
    #[derive(Deserialize)]
    struct Refusal {
        error: String,
    }
    let sentence = serde_json::from_slice::<Refusal>(answer)
        .ok()
        .map(|refusal| refusal.error.chars().take(MAX_SENTENCE_CHARS).collect())
        .filter(|sentence: &String| !sentence.trim().is_empty());
    EngineError::new("server", sentence.as_deref().unwrap_or(PROBLEM))
}

/// Nothing moved for the stall's time.
fn stalled() -> EngineError {
    eprintln!("sending a file to the server: nothing moved for a while");
    unreachable()
}

/// Reads through to `inner`, the server's answer, at most `CHUNK` bytes at a time, and tells
/// `tell` the number of bytes read so far after each read. Remembers whether `inner` failed.
struct Counting<R, F> {
    inner: R,
    done: u64,
    tell: F,
    failed: bool,
}

impl<R: Read, F: FnMut(u64)> Counting<R, F> {
    fn new(inner: R, tell: F) -> Self {
        Counting {
            inner,
            done: 0,
            tell,
            failed: false,
        }
    }
}

impl<R: Read, F: FnMut(u64)> Read for Counting<R, F> {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        let size = buffer.len().min(CHUNK);
        match self.inner.read(&mut buffer[..size]) {
            Ok(count) => {
                if count > 0 {
                    self.done += count as u64;
                    (self.tell)(self.done);
                }
                Ok(count)
            }
            Err(error) => {
                if error.kind() != io::ErrorKind::Interrupted {
                    self.failed = true;
                }
                Err(error)
            }
        }
    }
}

/// Passes progress on at the start, after each `REPORT_EVERY` bytes, and at the end: each
/// report crosses into the window.
struct Reports<'a> {
    total: u64,
    last: Option<u64>,
    on_progress: &'a mut dyn FnMut(Progress),
}

impl<'a> Reports<'a> {
    fn new(total: u64, on_progress: &'a mut dyn FnMut(Progress)) -> Self {
        Reports {
            total,
            last: None,
            on_progress,
        }
    }

    fn tell(&mut self, done: u64) {
        let due = match self.last {
            None => true,
            Some(last) => done >= last + REPORT_EVERY || (done == self.total && done != last),
        };
        if due {
            self.last = Some(done);
            (self.on_progress)(Progress {
                done,
                total: self.total,
            });
        }
    }
}

/// Each command checks the SHA-256 before it reads the key.
fn checked_command(sha256: &str, settings: &Settings) -> Result<(String, String), EngineError> {
    checked_sha256(sha256)?;
    way_to_server(settings)
}

#[tauri::command]
pub async fn server_has_file(
    settings: State<'_, Settings>,
    sha256: String,
) -> Result<bool, EngineError> {
    let (url, key) = checked_command(&sha256, &settings)?;
    background(move || has_file(&url, &key, &sha256)).await
}

/// Sends a file of the store to the server.
#[tauri::command]
pub async fn upload_file(
    settings: State<'_, Settings>,
    store: State<'_, Arc<FileStore>>,
    sha256: String,
    on_progress: Channel<Progress>,
) -> Result<(), EngineError> {
    let (url, key) = checked_command(&sha256, &settings)?;
    let file = store.original(&sha256).ok_or_else(EngineError::internal)?;
    background(move || {
        upload(&url, &key, &file, &sha256, &mut |progress| {
            let _ = on_progress.send(progress);
        })
    })
    .await
}

/// Gets a file from the server into the store.
#[tauri::command]
pub async fn download_file(
    settings: State<'_, Settings>,
    store: State<'_, Arc<FileStore>>,
    sha256: String,
    on_progress: Channel<Progress>,
) -> Result<(), EngineError> {
    let (url, key) = checked_command(&sha256, &settings)?;
    let store = store.inner().clone();
    background(move || {
        download(&url, &key, &sha256, &store, &mut |progress| {
            let _ = on_progress.send(progress);
        })
    })
    .await
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::net::TcpListener;
    use std::thread;
    use std::time::Instant;
    use tempfile::TempDir;

    const SHA256: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    const SHORT: Duration = Duration::from_millis(300);

    /// A server that reads the request, sends `answer`, and then neither answers more nor closes
    /// for a while.
    fn stalling(answer: &'static [u8]) -> String {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut buffer = [0; 4096];
            let mut request = Vec::new();
            while !request.windows(4).any(|w| w == b"\r\n\r\n") {
                let read = stream.read(&mut buffer).unwrap();
                request.extend_from_slice(&buffer[..read]);
            }
            stream.write_all(answer).unwrap();
            thread::sleep(Duration::from_secs(3));
        });
        url
    }

    fn assert_given_up(result: Result<impl std::fmt::Debug, EngineError>, started: Instant) {
        assert_eq!(result.unwrap_err().message, UNREACHABLE);
        assert!(started.elapsed() < Duration::from_millis(2000));
    }

    #[test]
    fn an_upload_without_an_answer_is_given_up() {
        let url = stalling(b"");
        let folder = TempDir::new().unwrap();
        let file = folder.path().join("robot.step");
        std::fs::write(&file, b"ISO-10303-21;").unwrap();
        let started = Instant::now();
        let mut progress = Vec::new();
        let result = upload_within(&url, "key", &file, SHA256, &mut |p| progress.push(p), SHORT);
        assert_given_up(result, started);
        assert_eq!(progress.last().unwrap().done, 13);
    }

    #[test]
    fn a_download_that_stops_bringing_bytes_is_given_up() {
        let url = stalling(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\nISO-10303-21;");
        let data = TempDir::new().unwrap();
        let store = FileStore::new(data.path());
        let started = Instant::now();
        let result = download_within(&url, "key", SHA256, &store, &mut |_| {}, SHORT);
        assert_given_up(result, started);
        assert!(store.original(SHA256).is_none());
        let files = std::fs::read_dir(data.path().join("files"));
        assert_eq!(files.into_iter().flatten().count(), 0);
    }

    #[test]
    fn a_question_without_an_answer_is_given_up() {
        let url = stalling(b"");
        let started = Instant::now();
        assert_given_up(has_file_within(&url, "key", SHA256, SHORT), started);
    }

    #[test]
    fn progress_comes_at_the_start_per_mib_and_at_the_end() {
        let mut seen = Vec::new();
        let mut on_progress = |p: Progress| seen.push(p.done);
        let mut reports = Reports::new(3 * REPORT_EVERY + 5, &mut on_progress);
        for done in (0..=3 * REPORT_EVERY + 5).step_by(64 * 1024) {
            reports.tell(done);
        }
        reports.tell(3 * REPORT_EVERY + 5);
        reports.tell(3 * REPORT_EVERY + 5);
        assert_eq!(
            seen,
            [
                0,
                REPORT_EVERY,
                2 * REPORT_EVERY,
                3 * REPORT_EVERY,
                3 * REPORT_EVERY + 5
            ]
        );
    }
}
