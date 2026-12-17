//! The app's side of the CAD engine. The first tests use the real engine, on every system. Those
//! in `fakes` replace Python with a shell script, to control exactly what a worker sends and
//! leaves behind.

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Once;
use std::thread::sleep;
use std::time::{Duration, SystemTime};

use ftccad_app::engine::{Engine, EngineError, EngineFiles};
use ftccad_app::sandbox::{Limits, SandboxError};
use serde_json::{Value, json};
use tempfile::TempDir;

/// An engine with its own folder for jobs and log. Dropped from top to bottom, so that the
/// worker is gone before its lock-down profile and its folder.
struct Bench {
    engine: Engine,
    _profiles: Profiles,
    folder: TempDir,
}

impl Bench {
    fn new() -> Bench {
        Bench::with(|_| python(), Limits::default())
    }

    /// `python` gets the folder of the test and returns the program to start.
    fn with(python: impl FnOnce(&Path) -> PathBuf, limits: Limits) -> Bench {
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
            engine: Engine::new(files, limits),
            folder,
        }
    }

    fn log(&self) -> String {
        fs::read_to_string(self.folder.path().join("logs").join("engine.log")).unwrap_or_default()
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

fn python() -> PathBuf {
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

/// The plate of engine/tests/designs.py, with `setup` run before it is built.
fn plate(setup: &str) -> String {
    let plate = include_str!("../../src/lib/plate.py");
    assert!(plate.contains("def build(s):"));
    plate.replace("def build(s):", &format!("{setup}\ndef build(s):"))
}

#[test]
fn the_plate_gives_its_report_and_model() {
    let bench = Bench::new();
    let model = bench
        .engine
        .run_design("plate", &plate(""), None)
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    assert_eq!(model.report.total_size, [60.0, 40.0, 6.0]);
    assert_eq!(model.report.parts[0].name, "plate");
    assert_eq!(model.report.holes.len(), 2);
    assert_eq!(model.report.holes[0].diameter, 5.0);
    let names: Vec<_> = model.report.sizes.keys().collect();
    assert_eq!(names, ["width", "depth", "thickness", "hole", "spacing"]);
    assert!(model.glb.starts_with(b"glTF"));
    assert_eq!(bench.log(), "");

    let (report, glb) = (
        serde_json::to_value(&model.report).unwrap(),
        model.glb.clone(),
    );
    let bytes = model.into_bytes();
    let (length, rest) = bytes.split_at(4);
    let (json, file) = rest.split_at(u32::from_le_bytes(length.try_into().unwrap()) as usize);
    assert_eq!(serde_json::from_slice::<Value>(json).unwrap(), report);
    assert_eq!(file, glb);

    let wider = [("width".to_string(), 80.0)].into_iter().collect();
    let model = bench
        .engine
        .run_design("plate", &plate(""), Some(&wider))
        .unwrap();
    assert_eq!(model.report.total_size, [80.0, 40.0, 6.0]);
}

/// A size that says when the worker's process began, in seconds since 1970.
const STARTED: &str = if cfg!(windows) {
    r#"import ctypes
times = [(ctypes.c_uint32 * 2)() for _ in range(4)]
assert ctypes.windll.kernel32.GetProcessTimes(ctypes.c_void_p(-1), *times)
SIZES = {**SIZES, "started": (times[0][0] + (times[0][1] << 32)) / 1e7 - 11644473600}"#
} else {
    r#"import os, subprocess, time
age = subprocess.check_output(["/bin/ps", "-o", "etime=", "-p", str(os.getpid())], text=True)
minutes, seconds = age.strip().split(":")
SIZES = {**SIZES, "started": time.time() - 60 * int(minutes) - int(seconds)}"#
};

#[test]
fn second_run_uses_the_warm_worker() {
    let bench = Bench::new();
    bench.engine.run_design("warm", &plate(""), None).unwrap();
    sleep(Duration::from_secs(3));
    let now = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .unwrap()
        .as_secs_f64();
    let model = bench
        .engine
        .run_design("warm", &plate(STARTED), None)
        .unwrap();
    let before = now - model.report.sizes["started"];
    assert!(
        (1.5..60.0).contains(&before),
        "the worker of the second run began {before:.1} s before it"
    );
}

#[test]
fn export_to_folder_with_accents_and_spaces() {
    let bench = Bench::new();
    let folder = bench.folder.path().join("vlad. é test");
    fs::create_dir(&folder).unwrap();
    let file = folder.join("my plate é.step");
    fs::write(&file, "an older file").unwrap();
    bench
        .engine
        .export_step("export", &plate(""), &file)
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    let measure = "import sys; from build123d import import_step; \
                   size = import_step(sys.argv[1]).bounding_box().size; \
                   print(*(round(x, 3) for x in size))";
    let output = Command::new(python())
        .args(["-I", "-B", "-c", measure])
        .arg(&file)
        .output()
        .unwrap();
    assert_eq!(
        String::from_utf8_lossy(&output.stdout).trim(),
        "60.0 40.0 6.0",
        "{output:?}"
    );
    assert_eq!(
        fs::read_dir(&folder).unwrap().count(),
        1,
        "something was left behind"
    );
}

#[test]
fn design_errors_keep_their_kind_message_and_line() {
    let bench = Bench::new();
    let source = plate("import sys\nprint('from the design')").replace("width\"]", "wdith\"]");
    let error = bench
        .engine
        .run_design("mistake", &source, None)
        .unwrap_err();
    assert_eq!(error.kind, "build");
    assert_eq!(error.message, "The name 'wdith' was not found.");
    assert_eq!(error.line, Some(8));
    assert!(bench.log().contains("from the design"), "{}", bench.log());
}

#[test]
fn a_design_that_never_ends_is_stopped_and_the_next_one_runs() {
    let limits = Limits {
        wall_time: Duration::from_secs(10),
        ..Limits::default()
    };
    let bench = Bench::with(|_| python(), limits);
    let source = plate("print('before the loop')\nwhile True: pass");
    let error = bench.engine.run_design("loop", &source, None).unwrap_err();
    assert_eq!(error, EngineError::from(SandboxError::TimedOut));
    assert!(bench.log().contains("before the loop"), "{}", bench.log());
    bench.engine.run_design("loop", &plate(""), None).unwrap();
}

#[test]
fn worker_errors_become_engine_errors() {
    let broken = "The CAD engine couldn't start. Restart the app, or install it again.";
    for (error, kind, message) in [
        (
            SandboxError::TimedOut,
            "timeout",
            "This design took too long and was stopped.",
        ),
        (
            SandboxError::OutOfMemory,
            "memory",
            "This design needed too much memory and was stopped.",
        ),
        (
            SandboxError::Crashed(Some(1)),
            "crashed",
            "The CAD engine stopped unexpectedly. Try again.",
        ),
        (SandboxError::Unavailable("secret".into()), "start", broken),
        (SandboxError::Start("secret".into()), "start", broken),
    ] {
        assert_eq!(
            serde_json::to_value(EngineError::from(error)).unwrap(),
            json!({"kind": kind, "message": message, "line": null})
        );
    }
}

#[test]
fn bad_project_ids_and_file_names_are_refused() {
    let bench = Bench::with(|_| "/no/python".into(), Limits::default());
    for id in ["", "..", "a/b", r"a\b", "a b", "a.b", "é", &"a".repeat(41)] {
        let error = bench.engine.run_design(id, "", None).unwrap_err();
        assert_eq!(error.message, "This project can't be opened.", "{id:?}");
    }
    let folder = bench.folder.path();
    for file in [
        "plate.step".into(),
        Path::new("folder").join("plate.step"),
        folder.join("plate"),
        folder.join("plate.py"),
        folder.join("plate.step.exe"),
        folder.join(".step"),
    ] {
        let error = bench.engine.export_step("names", "", &file).unwrap_err();
        assert_eq!(error.kind, "export");
        assert_eq!(
            error.message, "Choose a file name that ends in .step or .stp.",
            "{file:?}"
        );
    }
    assert!(!folder.join("jobs").exists(), "a worker was prepared");
}

#[cfg(unix)]
mod fakes {
    use std::os::unix::fs::{PermissionsExt, symlink};
    use std::sync::Arc;
    use std::thread;
    use std::time::Instant;

    use super::*;

    const READY: &str = "echo '{\"ready\": true}'; read -r line;";
    /// A correct model file of 20 bytes.
    const GLB: &str = r"printf 'glTF\002\000\000\000\024\000\000\000\000\000\000\000JSON'";
    const REPORT: &str = r#"{"sizes": {"width": 60}, "total_size": [60, 40, 6],
        "parts": [{"name": "plate", "size": [60, 40, 6], "volume": 1.5, "valid": true}],
        "holes": [{"part": "plate", "diameter": 5, "center": [0, 0, 0], "axis": [0, 0, 1], "depth": 6}],
        "poses": ["start"], "connections": 0}"#;

    /// Each start of the fake adds its process id to the file `starts`. The script runs in the
    /// job folder; `$ROOT` is the folder of the test.
    fn bench(script: &str) -> Bench {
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
        Bench::with(make, Limits::default())
    }

    impl Bench {
        fn path(&self, name: &str) -> PathBuf {
            self.folder.path().join(name)
        }

        fn run(&self) -> Result<ftccad_app::engine::Model, EngineError> {
            self.engine.run_design("fake", "source", None)
        }

        /// The process ids of the workers so far, once there are at least `count`.
        fn starts(&self, count: usize) -> Vec<String> {
            let read = || fs::read_to_string(self.path("starts")).unwrap_or_default();
            wait_until("workers to start", || read().lines().count() >= count);
            read().lines().map(str::to_string).collect()
        }
    }

    /// Waits for at most 20 s.
    fn wait_until(what: &str, is_true: impl Fn() -> bool) {
        let begin = Instant::now();
        while !is_true() {
            assert!(
                begin.elapsed() < Duration::from_secs(20),
                "waited too long for {what}"
            );
            sleep(Duration::from_millis(10));
        }
    }

    fn is_running(pid: &str) -> bool {
        let output = Command::new("kill").args(["-0", pid]).output().unwrap();
        output.status.success()
    }

    /// One line that answers with this JSON.
    fn reply(json: &str) -> String {
        format!("echo '{}'", json.replace('\n', " "))
    }

    fn good_reply() -> String {
        reply(&format!(r#"{{"ok": true, "report": {REPORT}}}"#))
    }

    const BROKEN: &str = "The CAD engine stopped unexpectedly. Try again.";

    #[test]
    fn only_the_files_own_path_is_opened_and_only_known_fields_are_passed_on() {
        let report = REPORT.replacen('{', r#"{"html": "<b>", "#, 1);
        let report = report.replace(r#""valid": true"#, r#""valid": true, "path": "/etc""#);
        let answer = reply(&format!(
            r#"{{"ok": true, "report": {report}, "glb": "/etc/hosts", "extra": 1}}"#
        ));
        let bench = bench(&format!("{READY} cd run*; {GLB} > model.glb; {answer}"));
        let model = bench.run().unwrap();
        assert_eq!(model.glb.len(), 20);
        let hole = json!({
            "part": "plate", "diameter": 5.0, "center": [0.0, 0.0, 0.0], "axis": [0.0, 0.0, 1.0],
            "depth": 6.0
        });
        assert_eq!(
            serde_json::to_value(&model.report).unwrap(),
            json!({
                "sizes": {"width": 60.0},
                "total_size": [60.0, 40.0, 6.0],
                "parts": [{
                    "name": "plate", "size": [60.0, 40.0, 6.0], "volume": 1.5, "valid": true
                }],
                "holes": [hole],
                "poses": ["start"],
                "connections": 0
            })
        );
    }

    #[test]
    fn without_its_own_model_file_a_path_in_the_reply_does_not_help() {
        let bench = bench(&format!(
            "{GLB} > \"$ROOT/other.glb\"; {READY} echo \"{{\\\"ok\\\": true, \\\"report\\\": {}, \
             \\\"glb\\\": \\\"$ROOT/other.glb\\\"}}\"",
            REPORT.replace('\n', " ").replace('"', "\\\"")
        ));
        let error = bench.run().unwrap_err();
        assert!(bench.path("other.glb").exists());
        assert_eq!(
            (error.kind.as_str(), error.message.as_str()),
            ("crashed", BROKEN)
        );
        assert!(bench.log().contains("model.glb"), "{}", bench.log());
    }

    #[test]
    fn links_in_place_of_results_are_refused() {
        for (name, trick) in [
            (
                "file",
                "cd run*; ln -s \"$ROOT/elsewhere/model.glb\" model.glb",
            ),
            (
                "folder",
                "run=$(ls -d run*); rmdir \"$run\"; ln -s \"$ROOT/elsewhere\" \"$run\"",
            ),
            ("pipe", "cd run*; mkfifo model.glb"),
            ("directory", "cd run*; mkdir model.glb"),
        ] {
            let bench = bench(&format!(
                "mkdir -p \"$ROOT/elsewhere\"; {GLB} > \"$ROOT/elsewhere/model.glb\"; \
                 {READY} {trick}; {}",
                good_reply()
            ));
            let error = bench.run().unwrap_err();
            assert_eq!(error.kind, "crashed", "{name}");
            assert!(bench.path("elsewhere/model.glb").exists(), "{name}");
        }
    }

    #[test]
    fn files_that_are_not_models_are_refused() {
        let big = "dd if=/dev/zero of=model.glb bs=1 count=0 seek=209715201 2>/dev/null";
        for (make, message) in [
            ("printf 'hello, I am not a model file' > model.glb", BROKEN),
            (&*format!("({GLB}; echo more) > model.glb"), BROKEN),
            (": > model.glb", BROKEN),
            (big, "This model is too big to show."),
        ] {
            let bench = bench(&format!("{READY} cd run*; {make}; {}", good_reply()));
            assert_eq!(bench.run().unwrap_err().message, message, "{make}");
        }
    }

    #[test]
    fn replies_with_wrong_types_are_refused() {
        let wrong = |from: &str, to: &str| {
            assert!(REPORT.contains(from), "{from}");
            format!(
                r#"{{"ok": true, "report": {}}}"#,
                REPORT.replacen(from, to, 1)
            )
        };
        for json in [
            "hello".to_string(),
            "[]".to_string(),
            "{}".to_string(),
            r#"{"ok": true}"#.to_string(),
            r#"{"ok": "yes"}"#.to_string(),
            r#"{"ok": false}"#.to_string(),
            r#"{"ok": false, "error": {"kind": 1, "message": "x"}}"#.to_string(),
            wrong("[60, 40, 6]", "[60, 40]"),
            wrong("[60, 40, 6]", r#"["60", 40, 6]"#),
            wrong(r#""width": 60"#, r#""width": null"#),
            wrong(r#""name": "plate""#, r#""name": ["plate"]"#),
            wrong(r#""valid": true"#, r#""valid": 1"#),
            wrong(r#""volume": 1.5"#, r#""volume": 1e999"#),
            wrong(r#""poses": ["start"]"#, r#""poses": [1]"#),
            wrong(r#""connections": 0"#, r#""connections": -1"#),
            wrong(r#""depth": 6"#, r#""width": 6"#),
        ] {
            let bench = bench(&format!(
                "{READY} cd run*; {GLB} > model.glb; {}",
                reply(&json)
            ));
            let error = bench.run().unwrap_err();
            assert_eq!(error.message, BROKEN, "{json}");
        }
    }

    #[test]
    fn very_long_error_texts_are_cut() {
        let long = "head -c 100000 /dev/zero | tr '\\0' 'x'";
        let bench = bench(&format!(
            "{READY} printf '{{\"ok\": false, \"error\": {{\"kind\": \"'; {long}; \
             printf '\", \"message\": \"'; {long}; echo '\"}}}}'"
        ));
        let error = bench.run().unwrap_err();
        assert_eq!((error.kind.chars().count(), error.line), (40, None));
        assert_eq!(error.message.chars().count(), 1000);
        assert!(error.message.ends_with("x…"));
    }

    #[test]
    fn a_worker_that_died_while_waiting_is_replaced() {
        // The second one is the warm one. It ends as soon as it is ready.
        let bench = bench(&format!(
            "if [ $(wc -l < \"$ROOT/starts\") = 2 ]; then echo '{{\"ready\": true}}'; \
             : > \"$ROOT/died\"; exit 1; fi; \
             {READY} cd run*; {GLB} > model.glb; {}",
            good_reply()
        ));
        bench.run().unwrap();
        wait_until("the warm worker to end", || bench.path("died").exists());
        sleep(Duration::from_millis(200));
        bench.run().unwrap();
        assert_eq!(bench.log(), "");
        bench.starts(4);
    }

    #[test]
    fn a_worker_that_dies_while_it_loads_is_replaced_once() {
        let bench = bench(&format!(
            "[ $(wc -l < \"$ROOT/starts\") = 1 ] || {{ echo 'no engine' >&2; exit 1; }}; \
             {READY} cd run*; {GLB} > model.glb; {}",
            good_reply()
        ));
        bench.run().unwrap();
        bench.starts(2);
        let error = bench.run().unwrap_err();
        assert_eq!(
            error,
            EngineError::from(SandboxError::Start(String::new())),
            "an engine that cannot load is not the design's fault"
        );
        assert!(bench.log().contains("no engine"), "{}", bench.log());
        bench.starts(4); // the first, the warm one, its replacement, and the next warm one
        sleep(Duration::from_millis(200));
        assert_eq!(bench.starts(4).len(), 4);
    }

    #[test]
    fn a_request_that_crashed_the_worker_is_not_tried_again() {
        let bench = bench(&format!(
            "{READY} echo x >> \"$ROOT/requests\"; echo details >&2; exit 3"
        ));
        assert_eq!(bench.run().unwrap_err().message, BROKEN);
        let requests = fs::read_to_string(bench.path("requests")).unwrap();
        assert_eq!(requests.lines().count(), 1);
        assert!(bench.log().contains("details"), "{}", bench.log());
    }

    #[test]
    fn runs_go_one_at_a_time() {
        let bench = Arc::new(bench(&format!(
            "{READY} echo begin >> \"$ROOT/order\"; sleep 0.3; cd run*; {GLB} > model.glb; \
             echo end >> \"$ROOT/order\"; {}",
            good_reply()
        )));
        let runs: Vec<_> = (0..3)
            .map(|_| {
                let bench = bench.clone();
                thread::spawn(move || bench.run().map(|_| ()))
            })
            .collect();
        for run in runs {
            run.join().unwrap().unwrap();
        }
        assert_eq!(
            fs::read_to_string(bench.path("order")).unwrap(),
            "begin\nend\n".repeat(3)
        );
    }

    #[test]
    fn another_project_gets_its_own_worker_and_folder() {
        let bench = bench(&format!(
            "{READY} pwd >> \"$ROOT/folders\"; cd run*; {GLB} > model.glb; {}",
            good_reply()
        ));
        bench.run().unwrap();
        let first = bench.starts(2)[1].clone();
        bench.engine.run_design("other", "source", None).unwrap();
        wait_until("the first project's worker to end", || !is_running(&first));
        bench.run().unwrap(); // back to the first project, whose folder is still there
        let folders = fs::read_to_string(bench.path("folders")).unwrap();
        let names: Vec<_> = folders
            .lines()
            .map(|folder| Path::new(folder).file_name().unwrap().to_str().unwrap())
            .collect();
        assert_eq!(names, ["fake", "other", "fake"]);
    }

    #[test]
    fn the_job_folder_is_real_and_empty_before_each_run() {
        let bench = bench(&format!(
            "{READY} ls -A | grep -v '^run' >> \"$ROOT/seen\"; ls -A run* >> \"$ROOT/seen\"; \
             mkdir -p left/over; echo x > left/over/file; ln -s \"$ROOT/precious\" link; \
             cd run*; {GLB} > model.glb; {}",
            good_reply()
        ));
        fs::create_dir(bench.path("precious")).unwrap();
        fs::write(bench.path("precious/file"), "keep").unwrap();
        bench.run().unwrap();
        bench.run().unwrap();
        // A link in place of the folder itself, as if someone had swapped it.
        let job_dir = bench.path("jobs/fake");
        fs::remove_dir_all(&job_dir).unwrap();
        symlink(bench.path("precious"), &job_dir).unwrap();
        bench.run().unwrap();
        assert!(!fs::symlink_metadata(&job_dir).unwrap().is_symlink());
        assert_eq!(fs::read_to_string(bench.path("seen")).unwrap(), "");
        assert_eq!(
            fs::read_to_string(bench.path("precious/file")).unwrap(),
            "keep"
        );
        assert_eq!(fs::read_dir(bench.path("precious")).unwrap().count(), 1);
    }

    #[test]
    fn no_worker_loads_among_the_files_of_the_last_design() {
        // For example, the engine reads an `ezdxf.ini` from its folder while it loads.
        let bench = bench(&format!(
            "ls -A >> \"$ROOT/found\"; echo x >> \"$ROOT/looked\"; {READY} \
             mkdir .config; echo x > ezdxf.ini; cd run*; {GLB} > model.glb; {}",
            good_reply()
        ));
        bench.run().unwrap();
        let looked = || fs::read_to_string(bench.path("looked")).unwrap_or_default();
        wait_until("the next worker to look", || looked().lines().count() == 2);
        assert_eq!(fs::read_to_string(bench.path("found")).unwrap(), "");
    }

    #[test]
    fn reports_and_names_have_a_limit_in_plain_words() {
        let bench = bench(&format!(
            "{READY} cd run*; {GLB} > model.glb; cat \"$ROOT/reply\""
        ));
        let run = |field: &str, value: Value| {
            let mut report: Value = serde_json::from_str(REPORT).unwrap();
            report[field] = value;
            let reply = json!({"ok": true, "report": report});
            fs::write(bench.path("reply"), format!("{reply}\n")).unwrap();
            bench.run().map(|_| ())
        };
        let report: Value = serde_json::from_str(REPORT).unwrap();
        for field in ["sizes", "parts", "holes", "poses"] {
            let many = |count: usize| match field {
                "sizes" => (0..count).map(|i| (format!("s{i}"), json!(1))).collect(),
                _ => vec![report[field][0].clone(); count].into(),
            };
            run(field, many(5000)).unwrap();
            let error = run(field, many(5001)).unwrap_err();
            assert_eq!(error.kind, "too_big");
            assert_eq!(
                error.message,
                format!("This design has 5001 {field}. The app can take at most 5000.")
            );
        }

        let named = |length: usize| {
            let name = "é".repeat(length);
            let (mut part, mut hole) = (report["parts"][0].clone(), report["holes"][0].clone());
            part["name"] = json!(name);
            hole["part"] = json!(name);
            [
                ("sizes", json!({name.clone(): 1})),
                ("parts", json!([part])),
                ("holes", json!([hole])),
                ("poses", json!([name])),
            ]
        };
        for (field, value) in named(100) {
            run(field, value).unwrap();
        }
        for (field, value) in named(101) {
            let error = run(field, value).unwrap_err();
            assert_eq!(error.kind, "format", "{field}");
            assert_eq!(
                error.message,
                "A name in this design has more than 100 characters. Use shorter names."
            );
        }
    }

    #[test]
    fn one_log_entry_stays_short_whatever_the_reply_says() {
        let bench = bench(&format!(
            "{READY} printf '{{\"ok\": \"'; head -c 3000000 /dev/zero | tr '\\0' 'x'; echo '\"}}'"
        ));
        assert_eq!(bench.run().unwrap_err().message, BROKEN);
        let log = bench.log();
        assert!(log.contains("unusable reply"), "{}", &log[..200]);
        assert!(log.len() < 5000, "{} bytes", log.len());
    }

    #[test]
    fn a_failed_export_leaves_nothing_behind() {
        const STEP: &str = "cd run*; echo 'ISO-10303-21;' > model.step; echo '{\"ok\": true}'";
        let bench = bench(&format!("{READY} {STEP}"));
        let export = |file: &str| {
            bench
                .engine
                .export_step("fake", "source", &bench.path(file))
        };

        fs::create_dir(bench.path("closed")).unwrap();
        fs::set_permissions(bench.path("closed"), fs::Permissions::from_mode(0o500)).unwrap();
        assert_eq!(
            export("closed/a.step").unwrap_err().message,
            "The app can't save in that folder. Pick another one."
        );
        assert_eq!(
            export("missing/a.step").unwrap_err().message,
            "That folder doesn't exist any more. Pick another one."
        );
        // Something that cannot be replaced has the name already.
        fs::create_dir_all(bench.path("taken/a.step/b")).unwrap();
        assert_eq!(
            export("taken/a.step").unwrap_err().message,
            "That file couldn't be replaced. Close it in other programs, or pick another name."
        );
        assert_eq!(fs::read_dir(bench.path("taken")).unwrap().count(), 1);

        fs::create_dir(bench.path("open")).unwrap();
        export("open/a.STP").unwrap();
        assert_eq!(
            fs::read_to_string(bench.path("open/a.STP")).unwrap(),
            "ISO-10303-21;\n"
        );
        assert_eq!(fs::read_dir(bench.path("open")).unwrap().count(), 1);
    }

    #[test]
    fn an_export_that_is_not_a_step_file_is_refused() {
        let bench = bench(&format!(
            "{READY} cd run*; echo 'MZ, a program' > model.step; echo '{{\"ok\": true}}'"
        ));
        let file = bench.path("a.step");
        let error = bench
            .engine
            .export_step("fake", "source", &file)
            .unwrap_err();
        assert_eq!(error.message, BROKEN);
        assert!(!file.exists());
    }

    #[test]
    fn the_log_file_stays_small() {
        let bench = bench(&format!(
            "{READY} head -c 70000 /dev/zero | tr '\\0' 'x' >&2; echo THE END >&2; exit 1"
        ));
        for _ in 0..40 {
            bench.run().unwrap_err();
        }
        assert!(bench.log().trim_end().ends_with("THE END"));
        let logs = fs::read_dir(bench.path("logs")).unwrap();
        let size: u64 = logs
            .map(|file| file.unwrap().metadata().unwrap().len())
            .sum();
        assert!((1_000_000..2_500_000).contains(&size), "{size}");
    }

    #[test]
    fn a_design_cannot_write_its_own_entries_in_the_log() {
        let bench = bench(&format!(
            "{READY} printf 'a\\r2026-12-17 a fake entry\\n\\033[2Jb' >&2; exit 1"
        ));
        bench.run().unwrap_err();
        let log = bench.log();
        assert!(
            log.lines().skip(1).all(|line| line.starts_with("    ")),
            "{log:?}"
        );
        assert!(!log.contains(['\r', '\u{1b}']), "{log:?}");
    }
}
