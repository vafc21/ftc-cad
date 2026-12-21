//! Runs AI-written designs in a separate process that cannot reach the user's
//! files, the network or other programs. The worker speaks the one-shot line
//! protocol of `engine/src/ftccad_engine/worker.py`.
//!
//! Everything the worker sends is untrusted: a design can forge its reply. Treat
//! the reply as text to show or parse, and never open a path taken from it.
//!
//! Known gaps: a design can read the user's saved environment variables, can read the screen and
//! draw windows on it, and can leave data in its profile's registry key and in Windows' folders
//! for error reports.

use std::collections::VecDeque;
use std::fmt;
use std::io::{self, BufRead, BufReader, PipeReader, PipeWriter, Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, SyncSender, TryRecvError, sync_channel};
use std::sync::{Arc, Mutex, PoisonError};
use std::thread;
use std::time::{Duration, Instant};

use serde::Deserialize;

#[cfg(not(windows))]
mod dev;
#[cfg(not(windows))]
use self::dev as platform;
#[cfg(windows)]
mod windows;
#[cfg(windows)]
use self::windows as platform;

const READY_LIMIT: Duration = Duration::from_secs(60);
/// How long a worker that is ending, or was killed, gets to disappear.
const EXIT_LIMIT: Duration = Duration::from_secs(5);
const MAX_LINE_BYTES: u64 = 16 * 1024 * 1024;
const MAX_LOG_BYTES: usize = 64 * 1024;
/// How often a long request looks whether it was cancelled.
const CANCEL_CHECK: Duration = Duration::from_millis(100);
const GIB: u64 = 1024 * 1024 * 1024;

pub struct WorkerCommand {
    /// `resources/engine/python.exe` of the bundled engine.
    pub python: PathBuf,
    /// `resources/engine`. Designs can read it and cannot change it.
    pub engine_dir: PathBuf,
    /// 1 to 40 letters, digits and dashes. Each project has its own lock-down profile, and
    /// Windows ignores case in its name, so ids must differ in more than that.
    pub project_id: String,
    /// The only folder that is opened to the design for writing; it is also its temp and home
    /// folder. It must exist. Files put in it before the project's first worker stay hidden
    /// from designs.
    pub job_dir: PathBuf,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Limits {
    pub memory_bytes: u64,
    /// For the request only, however many stage lines come; starting up has its own limit.
    pub wall_time: Duration,
}

impl Limits {
    /// For opening a robot's STEP file, and for exporting the whole robot.
    pub const CONVERT: Limits = Limits {
        memory_bytes: 6 * GIB,
        wall_time: Duration::from_secs(900),
    };
}

/// For designs.
impl Default for Limits {
    fn default() -> Self {
        Limits {
            memory_bytes: 4 * GIB,
            wall_time: Duration::from_secs(120),
        }
    }
}

/// `Display` is for the user; the fields are details for the log.
#[derive(Debug)]
pub enum SandboxError {
    /// This computer cannot lock designs down, so they must not run.
    Unavailable(String),
    Start(String),
    TimedOut,
    OutOfMemory,
    /// The worker ended, or broke the protocol, without a usable reply.
    Crashed(Option<i32>),
    /// The app was asked to stop the request, and stopped the worker.
    Cancelled,
}

impl fmt::Display for SandboxError {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str(match self {
            SandboxError::Unavailable(_) => "Designs can't run safely on this computer.",
            SandboxError::Start(_) => "The CAD engine couldn't start.",
            SandboxError::TimedOut => "That took too long and was stopped.",
            SandboxError::OutOfMemory => "The design needed too much memory and was stopped.",
            SandboxError::Crashed(_) => "The CAD engine stopped unexpectedly.",
            SandboxError::Cancelled => "Stopped.",
        })
    }
}

impl std::error::Error for SandboxError {}

/// The worker's ends of its three pipes.
struct WorkerPipes {
    stdin: PipeReader,
    stdout: PipeWriter,
    stderr: PipeWriter,
}

/// Starts a locked-down worker. Call `wait_ready`, then `request` once.
pub fn spawn(cmd: &WorkerCommand, limits: Limits) -> Result<LockedWorker, SandboxError> {
    if !is_project_id(&cmd.project_id) {
        return Err(SandboxError::Start(format!(
            "bad project id {:?}",
            cmd.project_id
        )));
    }
    let pipe = || io::pipe().map_err(|error| SandboxError::Start(format!("pipe: {error}")));
    let (worker_stdin, stdin) = pipe()?;
    let (stdout, worker_stdout) = pipe()?;
    let (stderr, worker_stderr) = pipe()?;
    let pipes = WorkerPipes {
        stdin: worker_stdin,
        stdout: worker_stdout,
        stderr: worker_stderr,
    };
    let process = platform::start(cmd, &limits, pipes)?;

    // Bounded, because a design can print forever. Two, because `is_waiting` must see the end of a
    // worker whose ready line was never read.
    let (line_sender, lines) = sync_channel(2);
    thread::spawn(move || read_lines(stdout, line_sender));
    let log = WorkerLog::default();
    let (log_sender, log_end) = sync_channel(0);
    let log_writer = log.clone();
    thread::spawn(move || {
        log_writer.fill_from(stderr);
        drop(log_sender); // tells `stop` that the log is complete
    });
    Ok(LockedWorker {
        process,
        stdin: Some(stdin),
        lines,
        log,
        log_end,
        wall_time: limits.wall_time,
        ready: false,
    })
}

/// The id becomes part of a profile name and of folder names.
pub(crate) fn is_project_id(id: &str) -> bool {
    (1..=40).contains(&id.len()) && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}

/// A worker process. Dropping it ends the process and waits until it is gone.
pub struct LockedWorker {
    process: platform::Process,
    stdin: Option<PipeWriter>,
    lines: Receiver<Option<String>>,
    log: WorkerLog,
    log_end: Receiver<()>,
    wall_time: Duration,
    ready: bool,
}

impl LockedWorker {
    /// Waits until the engine has loaded, for at most 60 s.
    pub fn wait_ready(&mut self) -> Result<(), SandboxError> {
        if self.ready {
            return Ok(());
        }
        let line = self.next_line(READY_LIMIT)?;
        if line.split_whitespace().collect::<String>() != r#"{"ready":true}"# {
            self.stop();
            return Err(SandboxError::Crashed(None));
        }
        self.ready = true;
        Ok(())
    }

    /// Whether the worker has loaded and is still there. One that waits for long can be gone,
    /// after the computer slept for example. Waits until it has loaded.
    pub fn is_waiting(&mut self) -> bool {
        self.wait_ready().is_ok() && matches!(self.lines.try_recv(), Err(TryRecvError::Empty))
    }

    /// Sends one JSON request and returns the reply line, which is untrusted. When this returns,
    /// the log is complete and the process is gone, so the design cannot change files that the
    /// app then reads.
    pub fn request(mut self, json: &str) -> Result<String, SandboxError> {
        self.send(json)?;
        let reply = self.next_line(self.wall_time)?;
        self.stop();
        Ok(reply)
    }

    /// Like `request`, for a request that says how far it got before it replies: each line
    /// `{"stage": "<text>"}` goes to `on_stage`, and the first other line is the reply. The time
    /// limit is for the whole request. Once `cancel` is set, the worker is stopped within 100 ms.
    pub fn request_with_stages(
        mut self,
        json: &str,
        cancel: &AtomicBool,
        on_stage: &mut dyn FnMut(&str),
    ) -> Result<String, SandboxError> {
        self.send(json)?;
        let deadline = Instant::now() + self.wall_time;
        loop {
            if cancel.load(Ordering::SeqCst) {
                self.stop();
                return Err(SandboxError::Cancelled);
            }
            // Here, because a worker that prints stages without a pause always has a line ready.
            let now = Instant::now();
            if now >= deadline {
                self.stop();
                return Err(SandboxError::TimedOut);
            }
            let line = match self.receive((deadline - now).min(CANCEL_CHECK)) {
                Err(SandboxError::TimedOut) => continue,
                result => result.inspect_err(|_| self.stop())?,
            };
            match serde_json::from_str::<StageLine>(&line) {
                Ok(StageLine { stage }) => on_stage(&stage),
                Err(_) => {
                    self.stop();
                    return Ok(line);
                }
            }
        }
    }

    /// What the worker printed (the last 64 KiB), for the app's log. Never show it to the user.
    pub fn log(&self) -> WorkerLog {
        self.log.clone()
    }

    fn send(&mut self, json: &str) -> Result<(), SandboxError> {
        self.wait_ready()?;
        // Line breaks in JSON are only ever spacing, and the worker reads one line.
        let line = json.replace(['\r', '\n'], " ") + "\n";
        // On its own thread because writing blocks while the worker is not reading. If it
        // fails, the worker is gone and the missing reply says so.
        let stdin = self.stdin.take();
        thread::spawn(move || stdin.map(|mut pipe| pipe.write_all(line.as_bytes())));
        Ok(())
    }

    /// The next line. Without one, the worker is stopped.
    fn next_line(&mut self, limit: Duration) -> Result<String, SandboxError> {
        self.receive(limit).inspect_err(|_| self.stop())
    }

    /// The next line, or why there is none. The worker is left as it is.
    fn receive(&mut self, limit: Duration) -> Result<String, SandboxError> {
        match self.lines.recv_timeout(limit) {
            Ok(Some(line)) => Ok(line),
            Err(RecvTimeoutError::Timeout) => Err(SandboxError::TimedOut),
            Ok(None) | Err(RecvTimeoutError::Disconnected) => {
                let code = self.process.wait(EXIT_LIMIT);
                Err(if self.process.hit_memory_limit() {
                    SandboxError::OutOfMemory
                } else {
                    SandboxError::Crashed(code)
                })
            }
        }
    }

    /// Ends the process and completes the log.
    fn stop(&mut self) {
        self.process.kill();
        let _ = self.log_end.recv_timeout(EXIT_LIMIT);
    }
}

/// A line that tells how far a long request got. Only exactly this shape is one.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct StageLine {
    stage: String,
}

/// Sends each line of the worker, then `None` once no usable line can follow: the pipe ended,
/// or a line was too long or not UTF-8.
fn read_lines(pipe: PipeReader, lines: SyncSender<Option<String>>) {
    let mut pipe = BufReader::new(pipe);
    loop {
        let mut bytes = Vec::new();
        let read = pipe
            .by_ref()
            .take(MAX_LINE_BYTES + 1)
            .read_until(b'\n', &mut bytes);
        let complete = read.is_ok() && bytes.pop() == Some(b'\n');
        let line = if complete {
            String::from_utf8(bytes).ok()
        } else {
            None
        };
        let usable = line.is_some();
        if lines.send(line).is_err() || !usable {
            return;
        }
    }
}

/// The end of what a worker printed. It stays readable after `request` used the worker up.
#[derive(Clone, Default)]
pub struct WorkerLog(Arc<Mutex<VecDeque<u8>>>);

impl WorkerLog {
    pub fn text(&self) -> String {
        let mut bytes = self.0.lock().unwrap_or_else(PoisonError::into_inner);
        String::from_utf8_lossy(bytes.make_contiguous()).into_owned()
    }

    /// Reads until the pipe ends, because a worker whose output is not read gets stuck.
    fn fill_from(&self, mut pipe: PipeReader) {
        let mut chunk = [0; 8192];
        while let Ok(count @ 1..) = pipe.read(&mut chunk) {
            let mut bytes = self.0.lock().unwrap_or_else(PoisonError::into_inner);
            bytes.extend(&chunk[..count]);
            let excess = bytes.len().saturating_sub(MAX_LOG_BYTES);
            bytes.drain(..excess);
        }
    }
}
