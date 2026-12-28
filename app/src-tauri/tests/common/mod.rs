//! An engine with its own folders for the tests, with the real engine or a fake one. Each test
//! program uses only some of this.
#![allow(dead_code)]

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Once;
use std::thread::sleep;
use std::time::{Duration, Instant};

use ftccad_app::engine::{Engine, EngineFiles};
use ftccad_app::sandbox::Limits;
use tempfile::TempDir;

/// An engine with its own folder for jobs and log. Dropped from top to bottom, so that the
/// worker is gone before its lock-down profile and its folder.
pub struct Bench {
    pub engine: Engine,
    _profiles: Profiles,
    pub folder: TempDir,
}

impl Bench {
    /// The real engine, with the usual limits.
    pub fn new() -> Bench {
        Bench::with(|_| python(), Limits::default(), Limits::CONVERT)
    }

    /// `python` gets the folder of the test and returns the program to start. `limits` are for
    /// designs, `long_limits` for converts and whole-robot exports.
    pub fn with(
        python: impl FnOnce(&Path) -> PathBuf,
        limits: Limits,
        long_limits: Limits,
    ) -> Bench {
        // SAFETY: each test that starts an engine comes here first. Nothing else in this test
        // program changes the environment or reads it without std.
        static SWITCH: Once = Once::new();
        SWITCH.call_once(|| unsafe { std::env::set_var("FTCCAD_DEV_UNSAFE", "1") });
        let folder = TempDir::new().unwrap();
        let python = python(folder.path());
        let files = EngineFiles {
            engine_dir: python.parent().unwrap().into(),
            python,
            jobs_dir: folder.path().join("jobs"),
            log_file: folder.path().join("logs").join("engine.log"),
        };
        Bench {
            _profiles: Profiles(files.jobs_dir.clone()),
            engine: Engine::new(files, limits, long_limits),
            folder,
        }
    }

    pub fn log(&self) -> String {
        fs::read_to_string(self.path("logs/engine.log")).unwrap_or_default()
    }

    pub fn path(&self, name: &str) -> PathBuf {
        self.folder.path().join(name)
    }

    /// A new empty folder in the test's folder.
    pub fn new_folder(&self, name: &str) -> PathBuf {
        let folder = self.path(name);
        fs::create_dir_all(&folder).unwrap();
        folder
    }

    /// The process ids of the fake workers so far, once there are at least `count`.
    pub fn starts(&self, count: usize) -> Vec<String> {
        let read = || fs::read_to_string(self.path("starts")).unwrap_or_default();
        wait_until("workers to start", || read().lines().count() >= count);
        read().lines().map(str::to_string).collect()
    }
}

/// The lock-down profiles of the projects that have a job folder here. Only Windows has them.
struct Profiles(#[cfg_attr(not(windows), allow(dead_code))] PathBuf);

#[cfg(windows)]
impl Drop for Profiles {
    fn drop(&mut self) {
        use windows::Win32::Security::Isolation::DeleteAppContainerProfile;
        for project in fs::read_dir(&self.0).into_iter().flatten().flatten() {
            let name = format!("FtcCad.{}", project.file_name().display());
            // SAFETY: plain call with a valid string.
            let _ = unsafe { DeleteAppContainerProfile(&windows::core::HSTRING::from(name)) };
        }
    }
}

/// The Python of the real engine.
pub fn python() -> PathBuf {
    let python = Path::new(env!("CARGO_MANIFEST_DIR")).join(if cfg!(windows) {
        r"resources\engine\python.exe"
    } else {
        "../../engine/.venv/bin/python"
    });
    assert!(
        python.exists(),
        "There is no engine. Run app/scripts/bundle-engine.ps1 (Windows) or make engine/.venv."
    );
    python
}

/// A shell script in place of the engine's Python. Each start of it adds its process id to the
/// file `starts`. The script runs in the job folder; `$ROOT` is the folder of the test.
#[cfg(unix)]
pub fn fake(script: &str, limits: Limits, long_limits: Limits) -> Bench {
    use std::os::unix::fs::PermissionsExt;
    let make = |root: &Path| {
        let program = root.join("fake-python");
        let script = format!(
            "#!/bin/sh\nROOT='{}'\necho $$ >> \"$ROOT/starts\"\n{script}\n",
            root.display()
        );
        fs::write(&program, script).unwrap();
        fs::set_permissions(&program, fs::Permissions::from_mode(0o700)).unwrap();
        program
    };
    Bench::with(make, limits, long_limits)
}

/// A fake with the usual limits.
#[cfg(unix)]
pub fn bench(script: &str) -> Bench {
    fake(script, Limits::default(), Limits::CONVERT)
}

/// A fake worker in Python, for requests that are easier to answer there. `code` runs once the
/// fake is ready and has read the request into `request`. It has `ROOT` (the folder of the
/// test), `say(value)` to print one line of JSON, `stage(name)`, and the helpers below.
#[cfg(unix)]
pub fn python_fake(code: &str, limits: Limits, long_limits: Limits) -> Bench {
    use serde_json::json;
    let python = python();
    let plate_glb = Path::new(env!("CARGO_MANIFEST_DIR")).join("../src/view/fixtures/plate.glb");
    let code = code.to_string();
    let bench = fake(
        &format!("exec {} -I -B \"$ROOT/fake.py\"", json!(python)),
        limits,
        long_limits,
    );
    let prelude = format!(
        r#"import json, os, shutil, sys, time
ROOT = {root}
PLATE_GLB = {plate_glb}

def say(value):
    print(json.dumps(value), flush=True)

def stage(name):
    say({{"stage": name}})

def write(path, data):
    with open(path, "wb") as file:
        file.write(data)

def converted(out_dir, parts=None, beside=("claw.step",)):
    """Leaves what a good convert leaves, and replies with its report."""
    shutil.copyfile(PLATE_GLB, os.path.join(out_dir, "model.glb"))
    write(os.path.join(out_dir, "assembly.xbf"), b"the fast copy")
    parts = parts or [{{"name": "Base plate", "size": [100, 60, 5], "count": 1}}]
    say({{"ok": True, "report": {{"kind": "step", "units": "mm", "units_from": "file",
                                  "total_size": [120, 60, 22.5], "solids": 3, "parts": parts,
                                  "mesh": {{"triangles": 12, "left_out": "open"}}, "beside": beside}}}})

def designed(out_dir):
    """Leaves what a good design run leaves, and replies with its report."""
    shutil.copyfile(PLATE_GLB, os.path.join(out_dir, "model.glb"))
    say({{"ok": True, "report": {{"sizes": {{"width": 60}}, "total_size": [60, 40, 6],
        "parts": [{{"name": "plate", "size": [60, 40, 6], "volume": 1.5, "valid": True}}],
        "holes": [], "poses": ["start"], "connections": 0}}}})

say({{"ready": True}})
request = json.loads(sys.stdin.readline())
"#,
        root = json!(bench.folder.path()),
        plate_glb = json!(plate_glb),
    );
    fs::write(bench.path("fake.py"), prelude + &code + "\n").unwrap();
    bench
}

/// Waits for at most 20 s.
pub fn wait_until(what: &str, is_true: impl Fn() -> bool) {
    let begin = Instant::now();
    while !is_true() {
        assert!(
            begin.elapsed() < Duration::from_secs(20),
            "waited too long for {what}"
        );
        sleep(Duration::from_millis(10));
    }
}

#[cfg(unix)]
pub fn is_running(pid: &str) -> bool {
    let output = std::process::Command::new("kill")
        .args(["-0", pid])
        .output()
        .unwrap();
    output.status.success()
}

/// The names in a folder, sorted.
pub fn names_in(folder: &Path) -> Vec<String> {
    let mut names: Vec<_> = fs::read_dir(folder)
        .unwrap()
        .map(|entry| entry.unwrap().file_name().into_string().unwrap())
        .collect();
    names.sort();
    names
}
