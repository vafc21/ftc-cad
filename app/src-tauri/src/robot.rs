//! The commands of robot projects: import and convert CAD files, show them and the placed
//! subsystems, and export the robot. Each command is a thin wrapper around a plain function
//! that the tests call without Tauri.
//!
//! SHA-256s and project ids come only from the app's own code, so a bad one is the app's
//! mistake.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use tauri::State;
use tauri::ipc::{Channel, Response};

use crate::background;
use crate::engine::{
    COPY_FILES, Engine, EngineError, ExportItem, FileReport, Report, Stage, is_glb, model_bytes,
};
use crate::files::{
    FileState, FileStore, Imported, SOURCE_FILE, is_file, is_sha256, sha256_of, store_error,
};
use crate::kinds::Unit;
use crate::sandbox::is_project_id;

/// The largest model file of a robot file or a placed subsystem that is shown.
const MAX_MODEL_BYTES: u64 = 512 * 1024 * 1024;

/// One thing on the robot, as the app sends it for an export: degrees about the fixed X, then
/// Y, then Z axes, and millimetres.
#[derive(Debug, PartialEq, Deserialize)]
#[serde(
    tag = "kind",
    rename_all = "lowercase",
    rename_all_fields = "camelCase"
)]
pub enum RobotItem {
    File {
        sha256: String,
        name: String,
        at: [f64; 3],
        turn: [f64; 3],
    },
    Subsystem {
        project_id: String,
        version: u32,
        name: String,
        at: [f64; 3],
        turn: [f64; 3],
    },
}

pub fn file_state(store: &FileStore, sha256: &str) -> Result<FileState, EngineError> {
    checked_sha256(sha256)?;
    Ok(store.state(sha256))
}

pub fn forget_file(store: &FileStore, sha256: &str) -> Result<(), EngineError> {
    checked_sha256(sha256)?;
    store.forget(sha256);
    Ok(())
}

/// Converts a stored CAD file in the project's worker, unless this engine did already.
pub fn convert_file(
    engine: &Engine,
    store: &FileStore,
    project_id: &str,
    sha256: &str,
    cancel_id: &str,
    on_stage: &mut dyn FnMut(Stage),
) -> Result<FileReport, EngineError> {
    checked_project(project_id)?;
    checked_sha256(sha256)?;
    // A report that can't be read is made again.
    let done = (store.converted(sha256)).and_then(|folder| read_json(&folder.join("report.json")));
    if let Some(report) = done {
        return Ok(report);
    }
    let file = store.original(sha256).ok_or_else(EngineError::internal)?;
    let part = store.start_convert(sha256).map_err(store_error)?;
    let report = engine.convert(project_id, &file, part.path(), cancel_id, on_stage)?;
    part.finish(&[]).map_err(store_error)?;
    Ok(report)
}

/// The model of a converted file, as `Model::into_bytes` lays it out with its `FileReport`.
pub fn file_model(store: &FileStore, sha256: &str) -> Result<Vec<u8>, EngineError> {
    checked_sha256(sha256)?;
    let folder = store.converted(sha256).ok_or_else(EngineError::internal)?;
    model_in::<FileReport>(&folder)
}

/// The model of a subsystem version run from `source`, from the cache or run now, as
/// `Model::into_bytes` lays it out.
pub fn placed_model_bytes(
    engine: &Engine,
    store: &FileStore,
    project_id: &str,
    version: u32,
    source: &str,
) -> Result<Vec<u8>, EngineError> {
    checked_project(project_id)?;
    // A folder that can't be read is made again.
    let cached = store.placed(project_id, version, source);
    if let Some(model) = cached.and_then(|folder| model_in::<Report>(&folder).ok()) {
        return Ok(model);
    }
    let part = store
        .start_placed(project_id, version)
        .map_err(store_error)?;
    engine.run_placed(project_id, source, part.path())?;
    let hash = sha256_of(source.as_bytes());
    let folder = part.finish(&[(SOURCE_FILE, &hash)]).map_err(store_error)?;
    model_in::<Report>(&folder)
}

/// Exports the robot to `dest` with the files of the store. Every item that the export needs
/// must be shown first: that made its converted or placed folder.
#[allow(clippy::too_many_arguments)]
pub fn export(
    engine: &Engine,
    store: &FileStore,
    project_id: &str,
    name: &str,
    items: &[RobotItem],
    whole: bool,
    dest: &Path,
    cancel_id: &str,
    on_stage: &mut dyn FnMut(Stage),
) -> Result<(), EngineError> {
    checked_project(project_id)?;
    let not_ready = || {
        EngineError::new(
            "export",
            "Wait until every part of the robot is shown, then export again.",
        )
    };
    let mut sent = Vec::new();
    for item in items {
        let item = match item {
            RobotItem::File {
                sha256,
                name,
                at,
                turn,
            } => {
                checked_sha256(sha256)?;
                if !whole {
                    continue; // only the new parts: the robot's own files are left out
                }
                let copy = (store.converted(sha256))
                    .filter(|copy| COPY_FILES.iter().all(|file| is_file(&copy.join(file))))
                    .ok_or_else(not_ready)?;
                ExportItem::File {
                    name: name.clone(),
                    copy,
                    at: *at,
                    turn: *turn,
                }
            }
            RobotItem::Subsystem {
                project_id,
                version,
                name,
                at,
                turn,
            } => {
                checked_project(project_id)?;
                let step = (store.placed_folder(project_id, *version))
                    .map(|folder| folder.join("model.step"))
                    .filter(|step| is_file(step))
                    .ok_or_else(not_ready)?;
                ExportItem::Subsystem {
                    name: name.clone(),
                    step,
                    at: *at,
                    turn: *turn,
                }
            }
        };
        sent.push(item);
    }
    engine.export_robot(project_id, name, &sent, whole, dest, cancel_id, on_stage)
}

fn checked_sha256(sha256: &str) -> Result<(), EngineError> {
    is_sha256(sha256)
        .then_some(())
        .ok_or_else(EngineError::internal)
}

fn checked_project(project_id: &str) -> Result<(), EngineError> {
    is_project_id(project_id)
        .then_some(())
        .ok_or_else(EngineError::internal)
}

fn read_json<T: DeserializeOwned>(file: &Path) -> Option<T> {
    serde_json::from_slice(&fs::read(file).ok()?).ok()
}

/// The report and model of a folder that the store keeps, as `model_bytes` lays them out.
fn model_in<R: DeserializeOwned + Serialize>(folder: &Path) -> Result<Vec<u8>, EngineError> {
    let report: R = read_json(&folder.join("report.json")).ok_or_else(EngineError::internal)?;
    let glb = folder.join("model.glb");
    let size = fs::metadata(&glb).map_err(store_error)?.len();
    if size > MAX_MODEL_BYTES {
        return Err(EngineError::new(
            "too_big",
            "This model is too big to show.",
        ));
    }
    let glb = fs::read(&glb).map_err(store_error)?;
    if !is_glb(&glb) {
        return Err(EngineError::internal());
    }
    Ok(model_bytes(&report, &glb))
}

#[tauri::command]
pub async fn import_robot_file(
    store: State<'_, Arc<FileStore>>,
    path: PathBuf,
) -> Result<Imported, EngineError> {
    let store = store.inner().clone();
    background(move || store.import(&path)).await
}

/// Makes a new file of a stored one, to be read in `unit` (`None`: as if nobody had picked any).
#[tauri::command]
pub async fn robot_file_in_units(
    store: State<'_, Arc<FileStore>>,
    sha256: String,
    unit: Option<Unit>,
) -> Result<Imported, EngineError> {
    let store = store.inner().clone();
    background(move || store.in_units(&sha256, unit)).await
}

#[tauri::command]
pub async fn robot_file_state(
    store: State<'_, Arc<FileStore>>,
    sha256: String,
) -> Result<FileState, EngineError> {
    file_state(&store, &sha256)
}

/// `cancel_id`: what `cancel_engine` is given to stop this convert; new for each.
#[tauri::command]
pub async fn convert_robot_file(
    engine: State<'_, Arc<Engine>>,
    store: State<'_, Arc<FileStore>>,
    project_id: String,
    sha256: String,
    cancel_id: String,
    on_stage: Channel<Stage>,
) -> Result<FileReport, EngineError> {
    let (engine, store) = (engine.inner().clone(), store.inner().clone());
    background(move || {
        convert_file(
            &engine,
            &store,
            &project_id,
            &sha256,
            &cancel_id,
            &mut |stage| {
                let _ = on_stage.send(stage);
            },
        )
    })
    .await
}

/// Answers with the bytes of `Model::into_bytes`, with a `FileReport`.
#[tauri::command]
pub async fn robot_file_model(
    store: State<'_, Arc<FileStore>>,
    sha256: String,
) -> Result<Response, EngineError> {
    let store = store.inner().clone();
    background(move || file_model(&store, &sha256).map(Response::new)).await
}

/// Answers with the bytes of `Model::into_bytes`.
#[tauri::command]
pub async fn placed_model(
    engine: State<'_, Arc<Engine>>,
    store: State<'_, Arc<FileStore>>,
    project_id: String,
    version: u32,
    source: String,
) -> Result<Response, EngineError> {
    let (engine, store) = (engine.inner().clone(), store.inner().clone());
    background(move || {
        placed_model_bytes(&engine, &store, &project_id, version, &source).map(Response::new)
    })
    .await
}

/// `cancel_id`: what `cancel_engine` is given to stop this export; new for each.
#[allow(clippy::too_many_arguments)]
#[tauri::command]
pub async fn export_robot(
    engine: State<'_, Arc<Engine>>,
    store: State<'_, Arc<FileStore>>,
    project_id: String,
    name: String,
    items: Vec<RobotItem>,
    whole: bool,
    dest_path: PathBuf,
    cancel_id: String,
    on_stage: Channel<Stage>,
) -> Result<(), EngineError> {
    let (engine, store) = (engine.inner().clone(), store.inner().clone());
    background(move || {
        let mut on_stage = |stage| {
            let _ = on_stage.send(stage);
        };
        export(
            &engine,
            &store,
            &project_id,
            &name,
            &items,
            whole,
            &dest_path,
            &cancel_id,
            &mut on_stage,
        )
    })
    .await
}

/// Stops the convert or export that was given `id`, whether it runs, waits, or comes later.
#[tauri::command]
pub fn cancel_engine(engine: State<'_, Arc<Engine>>, id: String) {
    engine.cancel(&id);
}

#[tauri::command]
pub async fn forget_robot_file(
    store: State<'_, Arc<FileStore>>,
    sha256: String,
) -> Result<(), EngineError> {
    let store = store.inner().clone();
    background(move || forget_file(&store, &sha256)).await
}
