//! Runs designs with the CAD engine and passes on only what was checked.
//!
//! A worker that has run a design is untrusted, and so are its reply and the files it leaves.
//! The app opens only paths that it chose itself, refuses links, and takes only the known
//! fields out of the reply.

use std::collections::VecDeque;
use std::fmt;
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, PoisonError};

use indexmap::IndexMap;
use serde::de::{DeserializeOwned, IgnoredAny};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use time::OffsetDateTime;
use time::macros::format_description;

use crate::sandbox::{
    Limits, LockedWorker, SandboxError, WorkerCommand, WorkerLog, is_project_id, spawn,
};

/// The largest model or STEP file that is taken from a design.
const MAX_RESULT_BYTES: u64 = 200 * 1024 * 1024;
/// The largest file that is taken from a convert or a robot export. The fast copy of a
/// 184 MB robot file has 194 MB.
const MAX_LONG_RESULT_BYTES: u64 = 2 * 1024 * 1024 * 1024;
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
    /// The bytes of `model_bytes`.
    pub fn into_bytes(self) -> Vec<u8> {
        model_bytes(&self.report, &self.glb)
    }
}

/// One block of bytes for the web side, because JSON would make the model file several times as
/// large: the length of the report in 4 bytes (little endian), the report as JSON, and the model
/// file. `app/src/lib/engine.ts` takes it apart.
pub fn model_bytes(report: &impl Serialize, glb: &[u8]) -> Vec<u8> {
    let report = serde_json::to_vec(report).expect("a report is always valid JSON");
    let length = u32::try_from(report.len()).expect("a reply has at most 16 MiB");
    [&length.to_le_bytes(), &report[..], glb].concat()
}

/// How far a convert or a robot export got. The engine names it in its stage lines.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Stage {
    Read,
    Save,
    Model,
    Open,
    Place,
    Write,
}

impl Stage {
    /// `None` for a name that the app doesn't know.
    fn named(name: &str) -> Option<Stage> {
        serde_json::from_value(Value::from(name)).ok()
    }
}

/// What `engine/src/ftccad_engine/convert.py` says about a converted CAD file. Other fields
/// are dropped. The app cuts it to its limits rather than refusing a big robot.
#[derive(Debug, Serialize, Deserialize)]
pub struct FileReport {
    /// "step", "iges", "brep", "stl", "obj", "3mf" or "glb": what is in it, also from a zip.
    #[serde(default)]
    pub kind: String,
    pub units: String,
    /// "file", "assumed", "standard" or "picked", see `meshes.py`.
    #[serde(default)]
    pub units_from: String,
    pub total_size: [f64; 3],
    pub solids: u64,
    pub parts: Vec<FilePart>,
    /// How many parts were left out of `parts`.
    #[serde(default)]
    pub parts_cut: u64,
    /// Only for a mesh file.
    #[serde(default)]
    pub mesh: Option<MeshReport>,
    /// The names of the other files in its zip, of which the window names the CAD files.
    #[serde(default)]
    pub beside: Vec<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct MeshReport {
    pub triangles: u64,
    /// Why it can't go into an exported STEP file: "open" or "big". `None`: it can.
    pub left_out: Option<String>,
}

impl FileReport {
    fn cut_to_limits(&mut self) {
        let cut = self.parts.len().saturating_sub(MAX_LIST);
        self.parts.truncate(MAX_LIST);
        self.parts_cut = cut as u64;
        for text in [&mut self.kind, &mut self.units, &mut self.units_from] {
            shorten(text, MAX_NAME_CHARS);
        }
        if let Some(MeshReport {
            left_out: Some(why),
            ..
        }) = &mut self.mesh
        {
            shorten(why, MAX_NAME_CHARS);
        }
        for part in &mut self.parts {
            shorten(&mut part.name, MAX_NAME_CHARS);
        }
        self.beside.truncate(MAX_LIST);
        for name in &mut self.beside {
            shorten(name, MAX_NAME_CHARS);
        }
    }
}

/// One kind of part, with how many times it is in the file.
#[derive(Debug, Serialize, Deserialize)]
pub struct FilePart {
    pub name: String,
    pub size: [f64; 3],
    pub count: u64,
}

/// The files of a convert that the engine needs again to export the robot: its fast copy.
pub const COPY_FILES: &[&str] = &["assembly.xbf"];

/// One thing to put in an exported robot, at its place: millimetres, and degrees about the
/// fixed X, then Y, then Z axes.
pub enum ExportItem {
    /// A CAD file of the robot. `copy` is its converted folder, with the `COPY_FILES`.
    File {
        name: String,
        copy: PathBuf,
        at: [f64; 3],
        turn: [f64; 3],
    },
    /// A placed subsystem. `step` is its STEP file.
    Subsystem {
        name: String,
        step: PathBuf,
        at: [f64; 3],
        turn: [f64; 3],
    },
}

/// What the engine was doing when its worker was stopped. It picks the words for the user.
#[derive(Clone, Copy, Debug)]
pub enum Work {
    Design,
    Convert,
    /// Only the new parts of a robot, within the limits for designs.
    Export,
    /// The whole robot, within the convert limits.
    WholeExport,
}

/// A problem in words for the user.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EngineError {
    pub kind: String,
    pub message: String,
    pub line: Option<u32>,
}

impl EngineError {
    pub(crate) fn new(kind: &str, message: &str) -> EngineError {
        EngineError {
            kind: kind.into(),
            message: message.into(),
            line: None,
        }
    }

    /// The laptop's disk is full.
    pub(crate) fn no_space() -> EngineError {
        EngineError::new(
            "space",
            "There isn't enough space on this laptop for this file.",
        )
    }

    /// For mistakes in the app itself.
    pub fn internal() -> EngineError {
        EngineError::new("internal", "Something went wrong in the app. Try again.")
    }

    /// Why the worker stopped, in the words for what it was doing.
    pub fn stopped(error: SandboxError, work: Work) -> EngineError {
        let (kind, message) = match (error, work) {
            (SandboxError::TimedOut, Work::Design) => {
                ("timeout", "This design took too long and was stopped.")
            }
            (SandboxError::TimedOut, Work::Convert) => (
                "timeout",
                "Opening this file took longer than 15 minutes and was stopped.",
            ),
            (SandboxError::TimedOut, Work::Export) => {
                ("timeout", "The export took too long and was stopped.")
            }
            (SandboxError::TimedOut, Work::WholeExport) => (
                "timeout",
                "The export took longer than 15 minutes and was stopped.",
            ),
            (SandboxError::OutOfMemory, Work::Design) => (
                "memory",
                "This design needed too much memory and was stopped.",
            ),
            (SandboxError::OutOfMemory, Work::Convert) => (
                "memory",
                "Opening this file needs more memory than this laptop could give. Close other programs and try again.",
            ),
            (SandboxError::OutOfMemory, Work::Export | Work::WholeExport) => (
                "memory",
                "The export needs more memory than this laptop could give. Close other programs and try again.",
            ),
            (SandboxError::Cancelled, _) => ("cancelled", "Stopped."),
            (SandboxError::Crashed(_), _) => {
                ("crashed", "The CAD engine stopped unexpectedly. Try again.")
            }
            (SandboxError::Unavailable(_) | SandboxError::Start(_), _) => (
                "start",
                "The CAD engine couldn't start. Restart the app, or install it again.",
            ),
        };
        EngineError::new(kind, message)
    }
}

impl From<SandboxError> for EngineError {
    fn from(error: SandboxError) -> EngineError {
        EngineError::stopped(error, Work::Design)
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

    fn stopped(error: SandboxError, work: Work) -> Failure {
        Failure {
            details: format!("{error:?}"),
            shown: EngineError::stopped(error, work),
        }
    }

    /// The app couldn't copy, move or write a file of its own.
    fn files(error: io::Error, path: &Path) -> Failure {
        let shown = match error.kind() {
            io::ErrorKind::StorageFull => EngineError::no_space(),
            _ => EngineError::internal(),
        };
        Failure {
            shown,
            details: format!("{}: {error}", path.display()),
        }
    }
}

impl From<SandboxError> for Failure {
    fn from(error: SandboxError) -> Failure {
        Failure::stopped(error, Work::Design)
    }
}

/// The engine's reply, with the report of the request's kind. Serde ignores every field that
/// is not listed, such as file paths.
#[derive(Deserialize)]
struct Reply<R> {
    ok: bool,
    report: Option<R>,
    error: Option<EngineError>,
}

impl Reply<Report> {
    fn checked_report(self) -> Result<Report, Failure> {
        let report = self
            .report
            .ok_or_else(|| Failure::broken("the reply has no report"))?;
        report.check_limits().map_err(Failure::plain)?;
        Ok(report)
    }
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
    /// For designs. The waiting worker has these.
    limits: Limits,
    /// For converts and whole-robot exports.
    long_limits: Limits,
    waiting: Mutex<Option<WaitingWorker>>,
    /// The ids of the converts and exports that were cancelled, newest last. A request is
    /// stopped once its id is here, also when its cancel came before the request did; its id
    /// goes when it ends.
    cancelled: Mutex<VecDeque<String>>,
}

/// The most cancelled ids kept: one whose request never comes, or ended before its cancel,
/// stays until newer ones push it out.
const MAX_CANCELLED: usize = 64;
/// The app makes each id new (a UUID); a longer one is not the app's.
const MAX_CANCEL_ID_CHARS: usize = 64;

/// Forgets a request's cancel id when dropped.
struct Forget<'a>(Option<(&'a Engine, &'a str)>);

impl Drop for Forget<'_> {
    fn drop(&mut self) {
        if let Some((engine, id)) = self.0 {
            engine.cancelled().retain(|known| known != id);
        }
    }
}

struct WaitingWorker {
    project_id: String,
    worker: LockedWorker,
}

/// How a request runs, besides what it asks.
struct How<'a> {
    limits: Limits,
    work: Work,
    /// Only for converts and robot exports, which can be cancelled: where their stages go.
    stages: Option<&'a mut dyn FnMut(Stage)>,
    /// What `cancel` is given to stop this request.
    cancel_id: Option<&'a str>,
}

impl Engine {
    pub fn new(files: EngineFiles, limits: Limits, long_limits: Limits) -> Engine {
        Engine {
            files,
            limits,
            long_limits,
            waiting: Mutex::new(None),
            cancelled: Mutex::new(VecDeque::new()),
        }
    }

    fn design(&self) -> How<'static> {
        How {
            limits: self.limits,
            work: Work::Design,
            stages: None,
            cancel_id: None,
        }
    }

    /// `sizes` replaces named sizes of the design.
    pub fn run_design(
        &self,
        project_id: &str,
        source: &str,
        sizes: Option<&Sizes>,
    ) -> Result<Model, EngineError> {
        let request = |out_dir: &Path| {
            Ok(json!({"op": "run", "source": source, "sizes": sizes, "out_dir": out_dir}))
        };
        self.handle(project_id, self.design(), request, |reply, out_dir| {
            let report = reply.checked_report()?;
            let glb = read_result(&out_dir.join("model.glb"))?;
            if !is_glb(&glb) {
                return Err(Failure::broken("model.glb is not a GLB file"));
            }
            Ok(Model { report, glb })
        })
    }

    /// `run` with `with_step`; moves model.glb and model.step into `into`, writes report.json
    /// there.
    pub fn run_placed(
        &self,
        project_id: &str,
        source: &str,
        into: &Path,
    ) -> Result<Report, EngineError> {
        const NAMES: [&str; 2] = ["model.glb", "model.step"];
        let request = |out_dir: &Path| {
            Ok(json!({
                "op": "run", "source": source, "sizes": null, "out_dir": out_dir, "with_step": true
            }))
        };
        self.handle(project_id, self.design(), request, |reply, out_dir| {
            let report = reply.checked_report()?;
            check_glb_file(&out_dir.join(NAMES[0]), MAX_RESULT_BYTES)?;
            check_step_file(&out_dir.join(NAMES[1]), MAX_RESULT_BYTES)?;
            move_results(out_dir, &NAMES, into, &report)?;
            Ok(report)
        })
    }

    /// Copies the CAD file `original` into the run folder, converts, checks and moves model.glb, the copy and
    /// report.json into `into` (an existing empty folder).
    pub fn convert(
        &self,
        project_id: &str,
        original: &Path,
        into: &Path,
        cancel_id: &str,
        on_stage: &mut dyn FnMut(Stage),
    ) -> Result<FileReport, EngineError> {
        let how = How {
            limits: self.long_limits,
            work: Work::Convert,
            stages: Some(on_stage),
            cancel_id: Some(cancel_id),
        };
        let request = |out_dir: &Path| {
            let input = out_dir.join("input.cad");
            copy_in(original, &input)?;
            Ok(json!({"op": "convert", "file": input, "out_dir": out_dir}))
        };
        self.handle(project_id, how, request, |reply, out_dir| {
            let mut report: FileReport = reply
                .report
                .ok_or_else(|| Failure::broken("the reply has no report"))?;
            report.cut_to_limits();
            check_glb_file(&out_dir.join("model.glb"), MAX_LONG_RESULT_BYTES)?;
            for name in COPY_FILES {
                check_result(&out_dir.join(name), MAX_LONG_RESULT_BYTES)?;
            }
            let names: Vec<_> = ["model.glb"].iter().chain(COPY_FILES).copied().collect();
            move_results(out_dir, &names, into, &report)?;
            Ok(report)
        })
    }

    /// Copies each item's files into the run folder, exports, saves to `dest` (.step/.stp).
    /// `whole` picks the long limits; without it, only the subsystems are exported.
    #[allow(clippy::too_many_arguments)]
    pub fn export_robot(
        &self,
        project_id: &str,
        name: &str,
        items: &[ExportItem],
        whole: bool,
        dest: &Path,
        cancel_id: &str,
        on_stage: &mut dyn FnMut(Stage),
    ) -> Result<(), EngineError> {
        if !is_step_path(dest) {
            return Err(not_a_step_name());
        }
        let items: Vec<_> = (items.iter())
            .filter(|item| whole || matches!(item, ExportItem::Subsystem { .. }))
            .collect();
        if items.is_empty() {
            return Err(EngineError::new("export", "There is nothing to export."));
        }
        let how = How {
            limits: if whole { self.long_limits } else { self.limits },
            work: if whole {
                Work::WholeExport
            } else {
                Work::Export
            },
            stages: Some(on_stage),
            cancel_id: Some(cancel_id),
        };
        const NAME: &str = "robot.step";
        let request = |out_dir: &Path| {
            let mut sent = Vec::new();
            for (number, item) in (1..).zip(&items) {
                sent.push(match item {
                    ExportItem::File {
                        name,
                        copy,
                        at,
                        turn,
                    } => {
                        let folder = out_dir.join(format!("file-{number}"));
                        fs::create_dir(&folder).map_err(|error| Failure::files(error, &folder))?;
                        for file in COPY_FILES {
                            copy_in(&copy.join(file), &folder.join(file))?;
                        }
                        json!({"kind": "file", "name": name, "copy": folder, "at": at, "turn": turn})
                    }
                    ExportItem::Subsystem {
                        name,
                        step,
                        at,
                        turn,
                    } => {
                        let copy = out_dir.join(format!("sub-{number}.step"));
                        copy_in(step, &copy)?;
                        json!({"kind": "subsystem", "name": name, "step": copy, "at": at, "turn": turn})
                    }
                });
            }
            let path = out_dir.join(NAME);
            Ok(json!({"op": "export_robot", "name": name, "path": path, "items": sent}))
        };
        self.handle(project_id, how, request, |_: Reply<IgnoredAny>, out_dir| {
            let step = out_dir.join(NAME);
            check_step_file(&step, MAX_LONG_RESULT_BYTES)?;
            let mut file = File::open(&step)
                .map_err(|error| Failure::broken(format!("{}: {error}", step.display())))?;
            save(&mut file, dest)
        })
    }

    /// Stops the convert or export that was given `id`: while it runs or waits for the engine,
    /// or as soon as it comes, if it hasn't yet. Designs have no id and are never stopped.
    pub fn cancel(&self, id: &str) {
        if id.is_empty() || id.len() > MAX_CANCEL_ID_CHARS {
            return;
        }
        let mut cancelled = self.cancelled();
        if !cancelled.iter().any(|known| known == id) {
            cancelled.push_back(id.into());
            if cancelled.len() > MAX_CANCELLED {
                cancelled.pop_front();
            }
        }
    }

    fn cancelled(&self) -> MutexGuard<'_, VecDeque<String>> {
        self.cancelled
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
    }

    /// Writes the design to `dest`, a full path that ends in .step or .stp.
    pub fn export_step(
        &self,
        project_id: &str,
        source: &str,
        dest: &Path,
    ) -> Result<(), EngineError> {
        if !is_step_path(dest) {
            return Err(not_a_step_name());
        }
        const NAME: &str = "model.step";
        let request = |out_dir: &Path| {
            Ok(
                json!({"op": "export_step", "source": source, "sizes": null, "path": out_dir.join(NAME)}),
            )
        };
        self.handle(
            project_id,
            self.design(),
            request,
            |_: Reply<IgnoredAny>, out_dir| {
                let step = read_result(&out_dir.join(NAME))?;
                if !step.starts_with(STEP_START) {
                    return Err(Failure::broken("model.step is not a STEP file"));
                }
                save(&mut step.as_slice(), dest)
            },
        )
    }

    /// Sends one request to a worker and lets `read` check and use its reply and its files.
    /// `request` makes the request for a run folder, and may first copy files into it.
    fn handle<R: DeserializeOwned, T>(
        &self,
        project_id: &str,
        mut how: How<'_>,
        request: impl FnOnce(&Path) -> Result<Value, Failure>,
        read: impl FnOnce(Reply<R>, &Path) -> Result<T, Failure>,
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
        let cancel_id = how.cancel_id;
        let is_cancelled =
            || cancel_id.is_some_and(|id| self.cancelled().iter().any(|known| known == id));
        // Once the request ends, its id is of no more use.
        let _forget = Forget(cancel_id.map(|id| (self, id)));
        // Everything below happens while this lock is held, so requests go one at a time.
        let mut waiting = self.waiting.lock().unwrap_or_else(PoisonError::into_inner);
        if is_cancelled() {
            return Err(SandboxError::Cancelled.into());
        }
        // The waiting worker was started with the limits for designs.
        let worker = waiting
            .take()
            .filter(|waiting| waiting.project_id == project_id && how.limits == self.limits)
            .map(|waiting| waiting.worker);
        let mut log = WorkerLog::default();
        let result = self
            .ask(&command, worker, &mut log, &mut how, &is_cancelled, request)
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
    fn ask<R: DeserializeOwned>(
        &self,
        command: &WorkerCommand,
        worker: Option<LockedWorker>,
        log: &mut WorkerLog,
        how: &mut How<'_>,
        is_cancelled: &dyn Fn() -> bool,
        request: impl FnOnce(&Path) -> Result<Value, Failure>,
    ) -> Result<(Reply<R>, PathBuf), Failure> {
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
            None => spawn(command, how.limits)?,
        };
        *log = worker.log();
        // No design has run yet, so it is not the design's fault if this fails.
        worker
            .wait_ready()
            .map_err(|error| SandboxError::Start(format!("not ready: {error:?}")))?;
        // Only now, because what is older than a project's first worker stays closed to it.
        let out_dir = new_folder(&command.job_dir).map_err(not_prepared)?;
        let request = request(&out_dir)?.to_string();
        let reply = match &mut how.stages {
            None => worker.request(&request),
            Some(on_stage) => worker.request_with_stages(&request, is_cancelled, &mut |name| {
                if let Some(stage) = Stage::named(name) {
                    on_stage(stage);
                }
            }),
        };
        let reply = reply.map_err(|error| Failure::stopped(error, how.work))?;
        let reply: Reply<R> = serde_json::from_str(&reply)
            .map_err(|error| Failure::broken(format!("unusable reply: {error}")))?;
        if reply.ok {
            return Ok((reply, out_dir));
        }
        let mut error = reply
            .error
            .ok_or_else(|| Failure::broken("the reply has no error"))?;
        if error.kind == "space" {
            // In the app's own words, as for its own full disk.
            return Err(Failure {
                details: format!("{error:?}"),
                shown: EngineError::no_space(),
            });
        }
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
pub(crate) fn remove(path: &Path) -> io::Result<()> {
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

/// Checks a file that a design made before the app opens or moves it, and returns its size. A
/// design can put a link in place of the file, or of a folder above it, to have the app read
/// something that the design can't.
fn check_result(file: &Path, most: u64) -> Result<u64, Failure> {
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
    if data.len() > most {
        return Err(Failure {
            shown: EngineError::new("too_big", "This model is too big to show."),
            details: format!("{}: {} bytes", file.display(), data.len()),
        });
    }
    Ok(data.len())
}

/// Reads a file that a design made, after `check_result`.
fn read_result(file: &Path) -> Result<Vec<u8>, Failure> {
    check_result(file, MAX_RESULT_BYTES)?;
    fs::read(file).map_err(|error| Failure::broken(format!("{}: {error}", file.display())))
}

/// The first `count` bytes of a file that a design made, or fewer if it is shorter. Only after
/// `check_result`.
fn start_of(file: &Path, count: u64) -> Result<Vec<u8>, Failure> {
    let mut start = Vec::new();
    File::open(file)
        .and_then(|opened| opened.take(count).read_to_end(&mut start))
        .map_err(|error| Failure::broken(format!("{}: {error}", file.display())))?;
    Ok(start)
}

/// `check_result` for a model file, which may be too big to read just to check it.
fn check_glb_file(file: &Path, most: u64) -> Result<(), Failure> {
    let size = check_result(file, most)?;
    if !is_glb_start(&start_of(file, 12)?, size) {
        return Err(Failure::broken(format!(
            "{}: not a GLB file",
            file.display()
        )));
    }
    Ok(())
}

/// `check_result` for a STEP file, which may be too big to read just to check it.
fn check_step_file(file: &Path, most: u64) -> Result<(), Failure> {
    check_result(file, most)?;
    if start_of(file, STEP_START.len() as u64)? != STEP_START {
        return Err(Failure::broken(format!(
            "{}: not a STEP file",
            file.display()
        )));
    }
    Ok(())
}

/// What every STEP file begins with.
pub(crate) const STEP_START: &[u8] = b"ISO-10303-21;";

/// Whether the file begins with "glTF", version 2 and its own length.
pub(crate) fn is_glb(bytes: &[u8]) -> bool {
    is_glb_start(bytes, bytes.len() as u64)
}

/// `is_glb` for a file of `size` bytes that begins with `start`.
fn is_glb_start(start: &[u8], size: u64) -> bool {
    let number = |at: usize| start.get(at..at + 4).map(|b| b.try_into().unwrap());
    start.starts_with(b"glTF")
        && number(4).map(u32::from_le_bytes) == Some(2)
        && number(8).map(u32::from_le_bytes).map(u64::from) == Some(size)
}

/// Copies a file of the app into a run folder, where the worker may use it.
fn copy_in(from: &Path, to: &Path) -> Result<(), Failure> {
    copy_to_new(from, to).map_err(|error| Failure::files(error, from))
}

/// Copies into a new file, which on Windows gets the rights of its folder. `fs::copy` and
/// `fs::rename` would keep the rights that the file had: a result moved out of the job folder
/// would stay open to the project's designs. Leaves no half file.
fn copy_to_new(from: &Path, to: &Path) -> io::Result<()> {
    let mut from = File::open(from)?;
    let mut file = File::create_new(to)?;
    let copied = io::copy(&mut from, &mut file);
    if copied.is_err() {
        drop(file);
        let _ = fs::remove_file(to);
    }
    copied.map(drop)
}

/// Moves checked results from the run folder into `into`, an empty folder of the app, and
/// writes `report` there as report.json. If that fails, `into` is left empty. Each result is
/// copied into a new file, see `copy_to_new`.
fn move_results(
    out_dir: &Path,
    names: &[&str],
    into: &Path,
    report: &impl Serialize,
) -> Result<(), Failure> {
    let report = serde_json::to_vec(report).expect("a report is always valid JSON");
    let mut moved = Vec::new();
    let mut move_all = || {
        for name in names {
            let (from, to) = (out_dir.join(name), into.join(name));
            copy_to_new(&from, &to).map_err(|error| Failure::files(error, &to))?;
            moved.push(to);
            // If this fails, the next request empties the job folder anyway.
            let _ = fs::remove_file(&from);
        }
        let to = into.join("report.json");
        moved.push(to.clone());
        fs::write(&to, &report).map_err(|error| Failure::files(error, &to))
    };
    let result = move_all();
    if result.is_err() {
        for file in moved {
            let _ = fs::remove_file(file);
        }
    }
    result
}

fn not_a_step_name() -> EngineError {
    EngineError::new("export", "Choose a file name that ends in .step or .stp.")
}

/// An absolute path that ends in .step or .stp, in any case.
pub(crate) fn is_step_path(path: &Path) -> bool {
    let is_step = |ending: &std::ffi::OsStr| {
        ending.eq_ignore_ascii_case("step") || ending.eq_ignore_ascii_case("stp")
    };
    path.is_absolute() && path.extension().is_some_and(is_step)
}

/// Writes under another name in the same folder first, so that a failure never leaves half a
/// file and never harms an older one.
fn save(from: &mut dyn Read, dest: &Path) -> Result<(), Failure> {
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
    io::copy(from, &mut file)
        .and_then(|_| file.as_file().sync_all())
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
