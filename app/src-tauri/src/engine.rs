//! Runs designs with the CAD engine and passes on only what was checked.
//!
//! A worker that has run a design is untrusted, and so are its reply and the files it leaves.
//! The app opens only paths that it chose itself, refuses links, and takes only the known
//! fields out of the reply.

use std::fmt;
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};

use indexmap::IndexMap;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use time::OffsetDateTime;
use time::macros::format_description;

use crate::sandbox::{
    Limits, LockedWorker, SandboxError, WorkerCommand, WorkerLog, is_project_id, spawn,
};

/// The largest model or STEP file that is taken from a design.
const MAX_RESULT_BYTES: u64 = 200 * 1024 * 1024;
/// An error has a short text. A design can forge a longer one.
const MAX_KIND_CHARS: usize = 40;
const MAX_MESSAGE_CHARS: usize = 1000;
/// Limits of a report, which also goes to the server and to the AI. Each of its lists can have
/// this many entries: a plate with 1,600 holes or a design with 1,500 screws is fine.
const MAX_LIST: usize = 5000;
const MAX_NAME_CHARS: usize = 100;
/// Details can quote the reply, which a design can make up to 16 MiB long.
const MAX_DETAILS_CHARS: usize = 2000;
/// The log file is put aside at this size, and only one older file is kept.
const MAX_LOG_FILE_BYTES: u64 = 1024 * 1024;

/// The named sizes of a design, in its own order.
pub type Sizes = IndexMap<String, f64>;

/// What `engine/src/ftccad_engine/measure.py` says about a design. Other fields are dropped.
#[derive(Debug, Serialize, Deserialize)]
pub struct Report {
    pub sizes: Sizes,
    pub total_size: [f64; 3],
    pub parts: Vec<Part>,
    pub holes: Vec<Hole>,
    pub poses: Vec<String>,
    pub connections: u32,
}

impl Report {
    /// Refuses a report over the limits, in words that tell the user and the AI what to change.
    fn check_limits(&self) -> Result<(), EngineError> {
        for (things, count) in [
            ("sizes", self.sizes.len()),
            ("parts", self.parts.len()),
            ("holes", self.holes.len()),
            ("poses", self.poses.len()),
        ] {
            if count > MAX_LIST {
                let message = format!(
                    "This design has {count} {things}. The app can take at most {MAX_LIST}."
                );
                return Err(EngineError::new("too_big", &message));
            }
        }
        let mut names = (self.sizes.keys())
            .chain(self.parts.iter().map(|part| &part.name))
            .chain(self.holes.iter().map(|hole| &hole.part))
            .chain(&self.poses);
        if names.any(|name| name.chars().count() > MAX_NAME_CHARS) {
            let message = format!(
                "A name in this design has more than {MAX_NAME_CHARS} characters. Use shorter names."
            );
            return Err(EngineError::new("format", &message));
        }
        Ok(())
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub struct Part {
    pub name: String,
    pub size: [f64; 3],
    pub volume: f64,
    pub valid: bool,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct Hole {
    pub part: String,
    pub diameter: f64,
    pub center: [f64; 3],
    pub axis: [f64; 3],
    pub depth: f64,
}

pub struct Model {
    pub report: Report,
    pub glb: Vec<u8>,
}

impl fmt::Debug for Model {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        let glb = format_args!("{} bytes", self.glb.len());
        f.debug_struct("Model")
            .field("report", &self.report)
            .field("glb", &glb)
            .finish()
    }
}

impl Model {
    /// One block of bytes for the web side, because JSON would make the model file several
    /// times as large: the length of the report in 4 bytes (little endian), the report as JSON,
    /// and the model file. `app/src/lib/engine.ts` takes it apart.
    pub fn into_bytes(self) -> Vec<u8> {
        let report = serde_json::to_vec(&self.report).expect("a report is always valid JSON");
        let length = u32::try_from(report.len()).expect("a reply has at most 16 MiB");
        [&length.to_le_bytes(), &report[..], &self.glb].concat()
    }
}

/// A problem in words for the user.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EngineError {
    pub kind: String,
    pub message: String,
    pub line: Option<u32>,
}

impl EngineError {
    fn new(kind: &str, message: &str) -> EngineError {
        EngineError {
            kind: kind.into(),
            message: message.into(),
            line: None,
        }
    }

    /// For mistakes in the app itself.
    pub fn internal() -> EngineError {
        EngineError::new("internal", "Something went wrong in the app. Try again.")
    }
}

impl From<SandboxError> for EngineError {
    fn from(error: SandboxError) -> EngineError {
        let (kind, message) = match error {
            SandboxError::TimedOut => ("timeout", "This design took too long and was stopped."),
            SandboxError::OutOfMemory => (
                "memory",
                "This design needed too much memory and was stopped.",
            ),
            SandboxError::Crashed(_) => {
                ("crashed", "The CAD engine stopped unexpectedly. Try again.")
            }
            SandboxError::Unavailable(_) | SandboxError::Start(_) => (
                "start",
                "The CAD engine couldn't start. Restart the app, or install it again.",
            ),
        };
        EngineError::new(kind, message)
    }
}

/// An error for the user, and details that only the log gets.
struct Failure {
    shown: EngineError,
    details: String,
}

impl Failure {
    /// There is nothing to add to the words for the user.
    fn plain(shown: EngineError) -> Failure {
        Failure {
            details: format!("{shown:?}"),
            shown,
        }
    }

    /// The worker answered, but not as the engine does.
    fn broken(details: impl Into<String>) -> Failure {
        Failure {
            shown: SandboxError::Crashed(None).into(),
            details: details.into(),
        }
    }

    fn export(message: &str, details: impl ToString) -> Failure {
        Failure {
            shown: EngineError::new("export", message),
            details: details.to_string(),
        }
    }
}

impl From<SandboxError> for Failure {
    fn from(error: SandboxError) -> Failure {
        Failure {
            details: format!("{error:?}"),
            shown: error.into(),
        }
    }
}

/// The engine's reply. Serde ignores every field that is not listed, such as file paths.
#[derive(Deserialize)]
struct Reply {
    ok: bool,
    report: Option<Report>,
    error: Option<EngineError>,
}

pub struct EngineFiles {
    /// See `WorkerCommand`.
    pub python: PathBuf,
    pub engine_dir: PathBuf,
    /// Holds one job folder per project.
    pub jobs_dir: PathBuf,
    pub log_file: PathBuf,
}

/// Runs one request at a time. Between requests it keeps a worker waiting for the open project,
/// because loading the engine takes seconds.
pub struct Engine {
    files: EngineFiles,
    limits: Limits,
    waiting: Mutex<Option<WaitingWorker>>,
}

struct WaitingWorker {
    project_id: String,
    worker: LockedWorker,
}

impl Engine {
    pub fn new(files: EngineFiles, limits: Limits) -> Engine {
        Engine {
            files,
            limits,
            waiting: Mutex::new(None),
        }
    }

    /// `sizes` replaces named sizes of the design.
    pub fn run_design(
        &self,
        project_id: &str,
        source: &str,
        sizes: Option<&Sizes>,
    ) -> Result<Model, EngineError> {
        let request = |out_dir: &Path| json!({"op": "run", "source": source, "sizes": sizes, "out_dir": out_dir});
        self.handle(project_id, request, |reply, out_dir| {
            let report = reply
                .report
                .ok_or_else(|| Failure::broken("the reply has no report"))?;
            report.check_limits().map_err(Failure::plain)?;
            let glb = read_result(&out_dir.join("model.glb"))?;
            if !is_glb(&glb) {
                return Err(Failure::broken("model.glb is not a GLB file"));
            }
            Ok(Model { report, glb })
        })
    }

    /// Writes the design to `dest`, a full path that ends in .step or .stp.
    pub fn export_step(
        &self,
        project_id: &str,
        source: &str,
        dest: &Path,
    ) -> Result<(), EngineError> {
        if !is_step_path(dest) {
            let message = "Choose a file name that ends in .step or .stp.";
            return Err(EngineError::new("export", message));
        }
        const NAME: &str = "model.step";
        let request = |out_dir: &Path| json!({"op": "export_step", "source": source, "sizes": null, "path": out_dir.join(NAME)});
        self.handle(project_id, request, |_, out_dir| {
            let step = read_result(&out_dir.join(NAME))?;
            if !step.starts_with(b"ISO-10303-21;") {
                return Err(Failure::broken("model.step is not a STEP file"));
            }
            save(&step, dest)
        })
    }

    /// Sends one request to a worker and lets `read` check and use its reply and its files.
    fn handle<T>(
        &self,
        project_id: &str,
        request: impl FnOnce(&Path) -> Value,
        read: impl FnOnce(Reply, &Path) -> Result<T, Failure>,
    ) -> Result<T, EngineError> {
        if !is_project_id(project_id) {
            return Err(EngineError::new("project", "This project can't be opened."));
        }
        let command = WorkerCommand {
            python: self.files.python.clone(),
            engine_dir: self.files.engine_dir.clone(),
            project_id: project_id.into(),
            job_dir: self.files.jobs_dir.join(project_id),
        };
        // Everything below happens while this lock is held, so requests go one at a time.
        let mut waiting = self.waiting.lock().unwrap_or_else(PoisonError::into_inner);
        let worker = waiting
            .take()
            .filter(|waiting| waiting.project_id == project_id)
            .map(|waiting| waiting.worker);
        let mut log = WorkerLog::default();
        let result = self
            .ask(&command, worker, &mut log, request)
            .and_then(|(reply, out_dir)| read(reply, &out_dir));
        // The results are read. The next worker must not load among the files that the design left:
        // the engine reads some settings from its folder. If this fails, the next request tries
        // again and reports it.
        *waiting = prepare_job_dir(&command.job_dir)
            .ok()
            .and_then(|_| spawn(&command, self.limits).ok())
            .map(|worker| WaitingWorker {
                project_id: project_id.into(),
                worker,
            });
        result.map_err(|failure| {
            self.write_log(project_id, &failure, &log.text());
            failure.shown
        })
    }

    /// Returns the engine's reply, if it is not an error, and the folder with its files. The
    /// worker is gone by then, so nothing changes the files any more.
    fn ask(
        &self,
        command: &WorkerCommand,
        worker: Option<LockedWorker>,
        log: &mut WorkerLog,
        request: impl FnOnce(&Path) -> Value,
    ) -> Result<(Reply, PathBuf), Failure> {
        let not_prepared =
            |error: io::Error| Failure::from(SandboxError::Start(format!("job folder: {error}")));
        let is_new = prepare_job_dir(&command.job_dir).map_err(not_prepared)?;
        // A waiting worker is of no use if its folder was gone, or if it ended in the meantime,
        // as can happen while the computer sleeps. It is replaced without a word.
        let usable = worker
            .filter(|_| !is_new)
            .and_then(|mut worker| worker.is_waiting().then_some(worker));
        let mut worker = match usable {
            Some(worker) => worker,
            None => spawn(command, self.limits)?,
        };
        *log = worker.log();
        // No design has run yet, so it is not the design's fault if this fails.
        worker
            .wait_ready()
            .map_err(|error| SandboxError::Start(format!("not ready: {error:?}")))?;
        // Only now, because what is older than a project's first worker stays closed to it.
        let out_dir = new_folder(&command.job_dir).map_err(not_prepared)?;
        let reply = worker.request(&request(&out_dir).to_string())?;
        let reply: Reply = serde_json::from_str(&reply)
            .map_err(|error| Failure::broken(format!("unusable reply: {error}")))?;
        if reply.ok {
            return Ok((reply, out_dir));
        }
        let mut error = reply
            .error
            .ok_or_else(|| Failure::broken("the reply has no error"))?;
        shorten(&mut error.kind, MAX_KIND_CHARS);
        shorten(&mut error.message, MAX_MESSAGE_CHARS);
        Err(Failure::plain(error))
    }

    /// Adds an entry to the log file, as well as it can: a full disk must not hide the failure.
    fn write_log(&self, project_id: &str, failure: &Failure, output: &str) {
        let file = &self.files.log_file;
        let append = || -> io::Result<()> {
            fs::create_dir_all(file.parent().unwrap_or(Path::new("")))?;
            if fs::metadata(file).is_ok_and(|data| data.len() > MAX_LOG_FILE_BYTES) {
                fs::rename(file, file.with_extension("old.log"))?;
            }
            let time = OffsetDateTime::now_utc()
                .format(format_description!(
                    "[year]-[month]-[day] [hour]:[minute]:[second]"
                ))
                .map_err(io::Error::other)?;
            let mut details = failure.details.clone();
            shorten(&mut details, MAX_DETAILS_CHARS);
            let mut entry = format!("{time} UTC, project {project_id}: {details}\n");
            // Indented and without control characters, so that a design can't fake an entry.
            for line in output.lines() {
                let line = line.replace(|c: char| c.is_control() && c != '\t', "\u{fffd}");
                entry += &format!("    {line}\n");
            }
            File::options()
                .append(true)
                .create(true)
                .open(file)?
                .write_all(entry.as_bytes())
        };
        if let Err(error) = append() {
            eprintln!("{}: {error}", file.display());
        }
    }
}

fn shorten(text: &mut String, most: usize) {
    if text.chars().count() > most {
        *text = text.chars().take(most - 1).chain(['…']).collect();
    }
}

/// Makes sure that the job folder is a real folder and empties it. Returns whether it is new.
fn prepare_job_dir(job_dir: &Path) -> io::Result<bool> {
    match fs::symlink_metadata(job_dir) {
        Ok(data) if data.is_dir() => {
            for entry in fs::read_dir(job_dir)? {
                // What can't be removed, because a virus scanner has it open for example, does
                // no harm: every run gets a new folder.
                let _ = remove(&entry?.path());
            }
            return Ok(false);
        }
        Ok(_) => remove(job_dir)?, // a link or a file
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        Err(error) => return Err(error),
    }
    fs::create_dir_all(job_dir)?;
    Ok(true)
}

/// Removes a file, a folder with all it has, or a link but not the place it leads to.
fn remove(path: &Path) -> io::Result<()> {
    let kind = fs::symlink_metadata(path)?.file_type();
    if kind.is_dir() {
        fs::remove_dir_all(path)
    } else if kind.is_symlink() {
        // Windows removes a link to a folder like a folder.
        fs::remove_file(path).or_else(|_| fs::remove_dir(path))
    } else {
        fs::remove_file(path)
    }
}

/// A folder that did not exist before, so that old files are never taken for results.
fn new_folder(job_dir: &Path) -> io::Result<PathBuf> {
    let mut number = 1;
    loop {
        let folder = job_dir.join(format!("run-{number}"));
        match fs::create_dir(&folder) {
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => number += 1,
            result => return result.map(|()| folder),
        }
    }
}

/// Reads a file that a design made. A design can put a link in place of the file, or of a
/// folder above it, to have the app read something that the design can't.
fn read_result(file: &Path) -> Result<Vec<u8>, Failure> {
    let broken =
        |path: &Path, reason: &str| Err(Failure::broken(format!("{}: {reason}", path.display())));
    for folder in file.ancestors().skip(1).take(2) {
        if !fs::symlink_metadata(folder).is_ok_and(|data| data.is_dir()) {
            return broken(folder, "not a real folder");
        }
    }
    let data = match fs::symlink_metadata(file) {
        Ok(data) if data.is_file() => data,
        Ok(_) => return broken(file, "not a real file"),
        Err(error) => return broken(file, &error.to_string()),
    };
    if data.len() > MAX_RESULT_BYTES {
        return Err(Failure {
            shown: EngineError::new("too_big", "This model is too big to show."),
            details: format!("{}: {} bytes", file.display(), data.len()),
        });
    }
    fs::read(file).or_else(|error| broken(file, &error.to_string()))
}

/// Whether the file begins with "glTF", version 2 and its own length.
fn is_glb(bytes: &[u8]) -> bool {
    let number = |at: usize| bytes.get(at..at + 4).map(|b| b.try_into().unwrap());
    bytes.starts_with(b"glTF")
        && number(4).map(u32::from_le_bytes) == Some(2)
        && number(8).map(u32::from_le_bytes) == u32::try_from(bytes.len()).ok()
}

fn is_step_path(path: &Path) -> bool {
    let is_step = |ending: &std::ffi::OsStr| {
        ending.eq_ignore_ascii_case("step") || ending.eq_ignore_ascii_case("stp")
    };
    path.is_absolute() && path.extension().is_some_and(is_step)
}

/// Writes under another name in the same folder first, so that a failure never leaves half a
/// file and never harms an older one.
fn save(bytes: &[u8], dest: &Path) -> Result<(), Failure> {
    let folder = dest.parent().unwrap_or(dest);
    let mut file = tempfile::Builder::new()
        .prefix(".ftccad-")
        .tempfile_in(folder)
        .map_err(|error| {
            let message = match error.kind() {
                io::ErrorKind::NotFound => "That folder doesn't exist any more. Pick another one.",
                _ => "The app can't save in that folder. Pick another one.",
            };
            Failure::export(message, error)
        })?;
    file.write_all(bytes)
        .and_then(|()| file.as_file().sync_all())
        .map_err(|error| {
            let message = match error.kind() {
                io::ErrorKind::StorageFull => "There isn't enough space to save the file.",
                _ => "The file could not be saved.",
            };
            Failure::export(message, error)
        })?;
    let message =
        "That file couldn't be replaced. Close it in other programs, or pick another name.";
    file.persist(dest)
        .map(drop)
        .map_err(|error| Failure::export(message, error))
}

#[cfg(test)]
mod tests {
    use tempfile::TempDir;

    use super::*;

    #[cfg(unix)]
    fn link_folder(to: &Path, link: &Path) {
        std::os::unix::fs::symlink(to, link).unwrap();
    }

    /// A junction, the kind of link that needs no special rights on Windows.
    #[cfg(windows)]
    fn link_folder(to: &Path, link: &Path) {
        let output = std::process::Command::new("cmd")
            .args(["/c", "mklink", "/J"])
            .args([link, to])
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
    }

    #[test]
    fn links_to_folders_are_never_followed() {
        let folder = TempDir::new().unwrap();
        // Not with slashes: the command that makes junctions takes them for switches.
        let path = |name: &str| folder.path().join(name.split('/').collect::<PathBuf>());
        fs::create_dir_all(path("precious/run-1")).unwrap();
        fs::write(path("precious/run-1/model.glb"), "keep").unwrap();
        assert!(read_result(&path("precious/run-1/model.glb")).is_ok());

        // In place of the run's folder, and of the job folder.
        fs::create_dir(path("job")).unwrap();
        link_folder(&path("precious/run-1"), &path("job/run-1"));
        link_folder(&path("precious"), &path("linked-job"));
        for file in ["job/run-1/model.glb", "linked-job/run-1/model.glb"] {
            assert_eq!(fs::read(path(file)).unwrap(), b"keep");
            assert!(read_result(&path(file)).is_err(), "{file}");
        }

        assert!(!prepare_job_dir(&path("job")).unwrap());
        assert!(prepare_job_dir(&path("linked-job")).unwrap());
        for emptied in ["job", "linked-job"] {
            assert!(!fs::symlink_metadata(path(emptied)).unwrap().is_symlink());
            assert_eq!(fs::read_dir(path(emptied)).unwrap().count(), 0);
        }
        assert_eq!(fs::read(path("precious/run-1/model.glb")).unwrap(), b"keep");
    }
}
