pub mod engine;
pub mod files;
pub mod kinds;
pub mod parts;
pub mod robot;
pub mod sandbox;
pub mod settings;
pub mod transfer;
pub mod updates;

use std::path::{Path, PathBuf};
use std::sync::Arc;

use tauri::async_runtime::spawn_blocking;
use tauri::ipc::Response;
use tauri::{App, Manager, State};

use engine::{Engine, EngineError, EngineFiles, Sizes};
use files::FileStore;
use sandbox::Limits;
use settings::{KeyStore, Settings};

/// Answers with the bytes of `Model::into_bytes`.
#[tauri::command]
async fn run_design(
    engine: State<'_, Arc<Engine>>,
    project_id: String,
    source: String,
    sizes: Option<Sizes>,
) -> Result<Response, EngineError> {
    in_background(engine, move |engine| {
        let model = engine.run_design(&project_id, &source, sizes.as_ref())?;
        Ok(Response::new(model.into_bytes()))
    })
    .await
}

#[tauri::command]
async fn export_step(
    engine: State<'_, Arc<Engine>>,
    project_id: String,
    source: String,
    dest_path: PathBuf,
) -> Result<(), EngineError> {
    in_background(engine, move |engine| {
        engine.export_step(&project_id, &source, &dest_path)
    })
    .await
}

/// Engine work takes seconds, so it gets a thread that may wait. A panic there becomes an error,
/// because the screen would wait for an answer forever.
async fn in_background<T: Send + 'static>(
    engine: State<'_, Arc<Engine>>,
    work: impl FnOnce(&Engine) -> Result<T, EngineError> + Send + 'static,
) -> Result<T, EngineError> {
    let engine = engine.inner().clone();
    background(move || work(&engine)).await
}

/// `in_background` for work that takes what it needs itself.
pub(crate) async fn background<T: Send + 'static>(
    work: impl FnOnce() -> Result<T, EngineError> + Send + 'static,
) -> Result<T, EngineError> {
    spawn_blocking(work)
        .await
        .unwrap_or_else(|_| Err(EngineError::internal()))
}

/// The engine comes with the app on Windows. Elsewhere, where the app is only worked on, it is
/// the one in `engine/.venv`.
fn engine_files(app: &App) -> tauri::Result<EngineFiles> {
    let (engine_dir, python) = if cfg!(windows) {
        (app.path().resource_dir()?.join("engine"), "python.exe")
    } else {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        (repo.join("engine/.venv"), "bin/python")
    };
    Ok(EngineFiles {
        python: engine_dir.join(python),
        engine_dir,
        jobs_dir: app.path().app_local_data_dir()?.join("jobs"),
        log_file: app.path().app_log_dir()?.join("engine.log"),
    })
}

pub fn run() {
    tauri::Builder::default()
        // First, as its documentation asks. Two apps would empty each other's job folders.
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_http::init())
        .plugin(tauri_plugin_websocket::init())
        .setup(|app| {
            let engine = Engine::new(engine_files(app)?, Limits::default(), Limits::CONVERT);
            app.manage(Arc::new(engine));
            let store = FileStore::new(&app.path().app_local_data_dir()?);
            app.manage(Arc::new(store));
            let file = app.path().app_config_dir()?.join("settings.json");
            let mut settings = Settings::new(file, KeyStore::new("FTC CAD"));
            // Where the app is worked on, the key is kept in memory only, and it may join even so.
            settings.forgetful_join_ok = cfg!(debug_assertions);
            app.manage(settings);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            run_design,
            export_step,
            parts::open_part_page,
            robot::import_robot_file,
            robot::robot_file_in_units,
            robot::robot_file_state,
            robot::convert_robot_file,
            robot::robot_file_model,
            robot::placed_model,
            robot::export_robot,
            robot::cancel_engine,
            robot::forget_robot_file,
            settings::load_settings,
            settings::check_server,
            settings::is_way_safe,
            settings::save_name,
            settings::begin_join,
            settings::finish_join,
            settings::cancel_join,
            settings::forget_key,
            settings::save_choices,
            transfer::server_has_file,
            transfer::upload_file,
            transfer::download_file,
            updates::check_for_updates,
            updates::open_release_page,
        ])
        // `cargo test` and `cargo check` need no finished web build: with a `devUrl` in
        // tauri.conf.json, Tauri puts `dist/` into the program only when `tauri build` turns on
        // its `custom-protocol` feature.
        .run(tauri::generate_context!())
        .expect("the app could not start");
}
