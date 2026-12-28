//! The app's side of the CAD engine. The first tests use the real engine, on every system. Those
//! in `fakes` replace Python with a shell script, to control exactly what a worker sends and
//! leaves behind.

mod common;

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::thread::sleep;
use std::time::{Duration, SystemTime};

use common::*;
use ftccad_app::engine::{EngineError, ExportItem, Stage, Work};
use ftccad_app::sandbox::{Limits, SandboxError};
use serde_json::{Value, json};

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
    let bench = Bench::with(|_| python(), limits, Limits::CONVERT);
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
fn memory_and_timeout_words_for_convert_and_export() {
    let close = "Close other programs and try again.";
    for (error, work, kind, message) in [
        (
            SandboxError::TimedOut,
            Work::Convert,
            "timeout",
            "Opening this file took longer than 15 minutes and was stopped.".to_string(),
        ),
        (
            SandboxError::OutOfMemory,
            Work::Convert,
            "memory",
            format!("Opening this file needs more memory than this laptop could give. {close}"),
        ),
        (
            SandboxError::TimedOut,
            Work::WholeExport,
            "timeout",
            "The export took longer than 15 minutes and was stopped.".to_string(),
        ),
        (
            SandboxError::OutOfMemory,
            Work::WholeExport,
            "memory",
            format!("The export needs more memory than this laptop could give. {close}"),
        ),
        (
            SandboxError::TimedOut,
            Work::Export,
            "timeout",
            "The export took too long and was stopped.".to_string(),
        ),
        (
            SandboxError::OutOfMemory,
            Work::Export,
            "memory",
            format!("The export needs more memory than this laptop could give. {close}"),
        ),
        (
            SandboxError::Cancelled,
            Work::Convert,
            "cancelled",
            "Stopped.".to_string(),
        ),
    ] {
        assert_eq!(
            serde_json::to_value(EngineError::stopped(error, work)).unwrap(),
            json!({"kind": kind, "message": message, "line": null})
        );
    }
    assert_eq!(
        EngineError::stopped(SandboxError::TimedOut, Work::Design),
        EngineError::from(SandboxError::TimedOut)
    );
}

/// A STEP file of the plate, made by the real engine.
fn plate_step(bench: &Bench) -> PathBuf {
    let step = bench.path("plate.step");
    bench
        .engine
        .export_step("plate", &plate(""), &step)
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    step
}

#[test]
fn a_real_step_file_converts() {
    let bench = Bench::new();
    let step = plate_step(&bench);
    let into = bench.new_folder("converted");
    let mut stages = Vec::new();
    let report = bench
        .engine
        .convert("robot", &step, &into, "convert", &mut |stage| {
            stages.push(stage)
        })
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    assert_eq!(stages, [Stage::Read, Stage::Save, Stage::Model]);
    assert_eq!((report.units.as_str(), report.solids), ("mm", 1));
    assert_eq!(report.total_size, [60.0, 40.0, 6.0]);
    assert_eq!(
        names_in(&into),
        ["assembly.xbf", "model.glb", "report.json"]
    );
}

#[test]
fn the_whole_robot_exports_with_a_placed_subsystem() {
    let bench = Bench::new();
    let step = plate_step(&bench);
    let converted = bench.new_folder("converted");
    let placed = bench.new_folder("placed");
    let fail = |error: EngineError| -> ! { panic!("{error:?}\n{}", bench.log()) };
    bench
        .engine
        .convert("robot", &step, &converted, "convert", &mut |_| {})
        .unwrap_or_else(|error| fail(error));
    let report = bench
        .engine
        .run_placed("intake", &plate(""), &placed)
        .unwrap_or_else(|error| fail(error));
    assert_eq!(report.total_size, [60.0, 40.0, 6.0]);
    assert_eq!(
        names_in(&placed),
        ["model.glb", "model.step", "report.json"]
    );
    let items = [
        ExportItem::File {
            name: "Robot".into(),
            copy: converted,
            at: [0.0; 3],
            turn: [0.0; 3],
        },
        ExportItem::Subsystem {
            name: "Intake".into(),
            step: placed.join("model.step"),
            at: [100.0, 0.0, 0.0],
            turn: [0.0, 0.0, 90.0],
        },
    ];
    let dest = bench.path("robot.step");
    let mut stages = Vec::new();
    bench
        .engine
        .export_robot(
            "robot",
            "Robot",
            &items,
            true,
            &dest,
            "export",
            &mut |stage| stages.push(stage),
        )
        .unwrap_or_else(|error| fail(error));
    assert_eq!(stages, [Stage::Open, Stage::Place, Stage::Write]);
    assert!(fs::read(&dest).unwrap().starts_with(b"ISO-10303-21;"));
}

/// A robot file item, and a subsystem item, with files that need not exist.
fn two_items(folder: &Path) -> [ExportItem; 2] {
    [
        ExportItem::File {
            name: "Robot".into(),
            copy: folder.join("converted"),
            at: [0.0; 3],
            turn: [0.0; 3],
        },
        ExportItem::Subsystem {
            name: "Intake".into(),
            step: folder.join("intake.step"),
            at: [100.0, 0.0, 0.0],
            turn: [0.0, 0.0, 90.0],
        },
    ]
}

#[test]
fn an_export_with_nothing_in_it_or_a_bad_name_starts_no_worker() {
    let bench = Bench::with(|_| "/no/python".into(), Limits::default(), Limits::CONVERT);
    let folder = bench.folder.path();
    let items = two_items(folder);
    let export = |items: &[ExportItem], whole: bool, dest: &Path| {
        let mut stages = Vec::new();
        let result = (bench.engine).export_robot(
            "robot",
            "Robot",
            items,
            whole,
            dest,
            "export",
            &mut |stage| stages.push(stage),
        );
        assert_eq!(stages, []);
        result.unwrap_err()
    };
    let nothing = EngineError {
        kind: "export".into(),
        message: "There is nothing to export.".into(),
        line: None,
    };
    let dest = folder.join("robot.step");
    assert_eq!(export(&[], true, &dest), nothing);
    assert_eq!(export(&items[..1], false, &dest), nothing);
    for dest in [folder.join("robot.txt"), "robot.step".into()] {
        let error = export(&items, true, &dest);
        assert_eq!(
            error.message,
            "Choose a file name that ends in .step or .stp."
        );
    }
    assert!(!folder.join("jobs").exists(), "a worker was prepared");
}

#[test]
fn bad_project_ids_and_file_names_are_refused() {
    let bench = Bench::with(|_| "/no/python".into(), Limits::default(), Limits::CONVERT);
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

    impl Bench {
        fn run(&self) -> Result<ftccad_app::engine::Model, EngineError> {
            self.engine.run_design("fake", "source", None)
        }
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

    /// A fake in Python with the usual limits.
    fn python_bench(code: &str) -> Bench {
        python_fake(code, Limits::default(), Limits::CONVERT)
    }

    /// Answers a design run as the engine does; `convert` is the rest of a convert.
    fn convert_or_design(convert: &str) -> String {
        format!(
            "if request['op'] == 'run':\n    designed(request['out_dir'])\nelse:\n{}",
            convert
                .lines()
                .map(|line| format!("    {line}\n"))
                .collect::<String>()
        )
    }

    impl Bench {
        /// A STEP file of the test, the input of a convert.
        fn step(&self) -> PathBuf {
            let step = self.path("robot.step");
            fs::write(&step, "ISO-10303-21;\nthe robot\n").unwrap();
            step
        }

        /// In the project of `run`, so that it finds that project's waiting worker.
        fn convert(
            &self,
            into: &Path,
            stages: &mut Vec<Stage>,
        ) -> Result<ftccad_app::engine::FileReport, EngineError> {
            self.convert_as("convert", into, stages)
        }

        /// `convert`, stopped by `cancel(id)`.
        fn convert_as(
            &self,
            id: &str,
            into: &Path,
            stages: &mut Vec<Stage>,
        ) -> Result<ftccad_app::engine::FileReport, EngineError> {
            let step = self.step();
            (self.engine).convert("fake", &step, into, id, &mut |stage| stages.push(stage))
        }
    }

    const PLATE_GLB: &[u8] = include_bytes!("../../src/view/fixtures/plate.glb");

    #[test]
    fn convert_passes_known_stages_on_in_order() {
        let bench = python_bench(
            "stage('read'); stage('bogus'); stage('model'); converted(request['out_dir'])",
        );
        let into = bench.new_folder("into");
        let mut stages = Vec::new();
        let report = bench
            .convert(&into, &mut stages)
            .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        assert_eq!(stages, [Stage::Read, Stage::Model]);
        assert_eq!(
            names_in(&into),
            ["assembly.xbf", "model.glb", "report.json"]
        );
        assert_eq!(fs::read(into.join("model.glb")).unwrap(), PLATE_GLB);
        assert_eq!(
            fs::read(into.join("assembly.xbf")).unwrap(),
            b"the fast copy"
        );
        let written: Value =
            serde_json::from_slice(&fs::read(into.join("report.json")).unwrap()).unwrap();
        assert_eq!(written, serde_json::to_value(&report).unwrap());
        assert_eq!(
            written,
            json!({"kind": "step", "units": "mm", "units_from": "file", "total_size": [120.0, 60.0, 22.5], "solids": 3,
                   "parts": [{"name": "Base plate", "size": [100.0, 60.0, 5.0], "count": 1}],
                   "parts_cut": 0, "mesh": {"triangles": 12, "left_out": "open"}, "beside": ["claw.step"]})
        );
    }

    #[test]
    fn the_file_to_convert_is_in_the_run_folder() {
        let bench = python_bench(
            "step, out_dir = request['file'], request['out_dir']\n\
             source = os.path.join(ROOT, 'robot.step')\n\
             inside = os.path.commonpath([step, out_dir]) == out_dir and step != out_dir\n\
             same = os.path.getsize(step) == os.path.getsize(source) and \
             open(step, 'rb').read() == open(source, 'rb').read()\n\
             if inside and same: converted(out_dir)\n\
             else: say({'ok': False, 'error': {'kind': 'test', 'message': step}})",
        );
        let into = bench.new_folder("into");
        bench.convert(&into, &mut Vec::new()).unwrap();
        assert_eq!(
            names_in(&into),
            ["assembly.xbf", "model.glb", "report.json"]
        );
    }

    #[test]
    fn convert_gets_its_own_limits_and_designs_keep_theirs() {
        let seconds = |count| Limits {
            wall_time: Duration::from_secs(count),
            ..Limits::default()
        };
        // Each worker notes which request it got, and takes 2 s for it.
        let bench = python_fake(
            &("with open(os.path.join(ROOT, 'handled'), 'a') as handled:\n    \
               handled.write(f\"{os.getpid()} {request['op']}\\n\")\n\
               time.sleep(2)\n"
                .to_string()
                + &convert_or_design("converted(request['out_dir'])")),
            seconds(1),
            seconds(4),
        );
        let handled = || {
            let handled = fs::read_to_string(bench.path("handled")).unwrap();
            handled.lines().map(str::to_string).collect::<Vec<_>>()
        };
        assert_eq!(bench.run().unwrap_err().kind, "timeout");
        let design_worker = bench.starts(2)[1].clone(); // waits until it is there
        bench
            .convert(&bench.new_folder("into"), &mut Vec::new())
            .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        // A new worker with the long limits, not the waiting one with the design limits.
        let starts = bench.starts(4);
        assert_eq!(
            handled(),
            [
                format!("{} run", starts[0]),
                format!("{} convert", starts[2])
            ]
        );
        assert!(!is_running(&design_worker), "the unused worker still runs");
        // The worker that waits after the convert has the design limits again.
        assert_eq!(bench.run().unwrap_err().kind, "timeout");
        assert_eq!(handled()[2], format!("{} run", starts[3]));
    }

    #[test]
    fn stage_lines_do_not_stretch_the_time_limit() {
        let long = Limits {
            wall_time: Duration::from_secs(1),
            ..Limits::CONVERT
        };
        // Also when the worker prints many at once and the app is slower to take each one, so
        // that a line is always ready.
        let many = "sys.stdout.write('{\"stage\": \"read\"}\\n' * 10000); sys.stdout.flush()";
        for (pause, slow) in [("time.sleep(0.2)", false), (many, true)] {
            let bench = python_fake(
                &format!("while True:\n    {pause}\n    stage('read')"),
                Limits::default(),
                long,
            );
            let step = bench.step();
            let into = bench.new_folder("into");
            let begin = Instant::now();
            let mut stages = 0;
            let error = (bench.engine)
                .convert("robot", &step, &into, "convert", &mut |_| {
                    stages += 1;
                    if slow {
                        sleep(Duration::from_millis(1));
                    }
                })
                .unwrap_err();
            assert!(
                begin.elapsed() < Duration::from_secs(3),
                "{pause}: {:?}",
                begin.elapsed()
            );
            assert!(stages >= 3, "{pause}: {stages} stages");
            assert_eq!(
                (error.kind.as_str(), error.message.as_str()),
                (
                    "timeout",
                    "Opening this file took longer than 15 minutes and was stopped."
                ),
                "{pause}"
            );
        }
    }

    #[test]
    fn a_cancelled_convert_stops_the_worker_and_leaves_no_files() {
        let bench = Arc::new(python_bench(&convert_or_design(
            "write(os.path.join(request['out_dir'], 'model.glb'), open(PLATE_GLB, 'rb').read())\n\
             stage('read')\n\
             time.sleep(60)\n\
             converted(request['out_dir'])",
        )));
        let into = bench.new_folder("into");
        let (stage_seen, stage) = std::sync::mpsc::channel();
        let convert = thread::spawn({
            let (bench, into) = (bench.clone(), into.clone());
            move || {
                let step = bench.step();
                (bench.engine).convert("robot", &step, &into, "convert", &mut |stage| {
                    stage_seen.send(stage).unwrap()
                })
            }
        });
        assert_eq!(stage.recv().unwrap(), Stage::Read);
        let pid = bench.starts(1)[0].clone();
        assert!(is_running(&pid));
        let cancelled = Instant::now();
        bench.engine.cancel("convert");
        let error = convert.join().unwrap().unwrap_err();
        assert_eq!(
            (error.kind.as_str(), error.message.as_str()),
            ("cancelled", "Stopped.")
        );
        wait_until("the worker to end", || !is_running(&pid));
        assert!(cancelled.elapsed() < Duration::from_secs(5));
        assert_eq!(names_in(&into), Vec::<String>::new());
        bench
            .run()
            .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    }

    #[test]
    fn a_cancel_before_the_convert_starts_is_honoured() {
        let bench = Arc::new(python_bench(&convert_or_design(
            "converted(request['out_dir'])",
        )));
        // The design waits until the test lets it go.
        fs::write(
            bench.path("fake.py"),
            fs::read_to_string(bench.path("fake.py")).unwrap().replace(
                "if request['op'] == 'run':\n",
                "if request['op'] == 'run':\n    write(os.path.join(ROOT, 'busy'), b'')\n    \
                 while not os.path.exists(os.path.join(ROOT, 'go')): time.sleep(0.01)\n",
            ),
        )
        .unwrap();
        let design = thread::spawn({
            let bench = bench.clone();
            move || bench.run().map(drop)
        });
        wait_until("the design to run", || bench.path("busy").exists());
        let into = bench.new_folder("into");
        let convert = thread::spawn({
            let (bench, into) = (bench.clone(), into.clone());
            move || bench.convert_as("waits", &into, &mut Vec::new()).map(drop)
        });
        sleep(Duration::from_millis(500)); // the convert waits for the design now
        bench.engine.cancel("waits");
        fs::write(bench.path("go"), "").unwrap();
        design.join().unwrap().unwrap();
        let error = convert.join().unwrap().unwrap_err();
        assert_eq!(
            (error.kind.as_str(), error.message.as_str()),
            ("cancelled", "Stopped.")
        );
        bench.starts(2); // the design's, and the next waiting one
        sleep(Duration::from_millis(200));
        assert_eq!(bench.starts(2).len(), 2, "a worker started for the convert");
        assert_eq!(names_in(&into), Vec::<String>::new());
        // A later convert is not cancelled by it.
        bench.convert_as("later", &into, &mut Vec::new()).unwrap();
    }

    #[test]
    fn a_new_request_does_not_undo_a_cancel_of_the_running_one() {
        // The first convert waits to be cancelled; the next one finishes at once.
        let bench = Arc::new(python_bench(&convert_or_design(
            "started = os.path.join(ROOT, 'started')\n\
             if not os.path.exists(started):\n    \
                 write(started, b'')\n    \
                 stage('read')\n    \
                 time.sleep(60)\n\
             converted(request['out_dir'])",
        )));
        let step = bench.step();
        let convert = |into: &'static str, mut on_stage: Box<dyn FnMut(Stage) + Send>| {
            let (bench, step, folder) = (bench.clone(), step.clone(), bench.new_folder(into));
            thread::spawn(move || {
                (bench.engine).convert("robot", &step, &folder, into, &mut on_stage)
            })
        };
        let (stage_seen, stage) = std::sync::mpsc::channel();
        let first = convert(
            "first",
            Box::new(move |stage| stage_seen.send(stage).unwrap()),
        );
        assert_eq!(stage.recv().unwrap(), Stage::Read);
        let cancelled = Instant::now();
        bench.engine.cancel("first");
        // Sent right after the cancel, before the first convert looks for it.
        let second = convert("second", Box::new(|_| {}));
        let error = first.join().unwrap().unwrap_err();
        assert_eq!(
            (error.kind.as_str(), error.message.as_str()),
            ("cancelled", "Stopped.")
        );
        assert!(cancelled.elapsed() < Duration::from_secs(5));
        second
            .join()
            .unwrap()
            .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        assert_eq!(names_in(&bench.path("first")), Vec::<String>::new());
        assert_eq!(
            names_in(&bench.path("second")),
            ["assembly.xbf", "model.glb", "report.json"]
        );
    }

    /// The first convert stages "read" and waits to be cancelled; the others finish at once.
    fn first_waits() -> Arc<Bench> {
        Arc::new(python_bench(&convert_or_design(
            "started = os.path.join(ROOT, 'started')\n\
             if not os.path.exists(started):\n    \
                 write(started, b'')\n    \
                 stage('read')\n    \
                 time.sleep(60)\n\
             converted(request['out_dir'])",
        )))
    }

    #[test]
    fn a_cancel_stops_only_the_request_with_its_id() {
        let bench = first_waits();
        let (stage_seen, stage) = std::sync::mpsc::channel();
        let running = thread::spawn({
            let bench = bench.clone();
            move || {
                let into = bench.new_folder("running");
                let step = bench.step();
                (bench.engine).convert("robot", &step, &into, "running", &mut |stage| {
                    stage_seen.send(stage).unwrap()
                })
            }
        });
        assert_eq!(stage.recv().unwrap(), Stage::Read);
        let pid = bench.starts(1)[0].clone();
        let waiting = thread::spawn({
            let bench = bench.clone();
            move || {
                let into = bench.new_folder("waiting");
                (bench.engine).convert("robot", &bench.step(), &into, "waiting", &mut |_| {})
            }
        });
        sleep(Duration::from_millis(500)); // it waits for the running one now
        // Cancelling the waiting one leaves the running one running.
        bench.engine.cancel("waiting");
        sleep(Duration::from_millis(500));
        assert!(is_running(&pid), "the running convert was stopped");
        assert!(!running.is_finished());
        // Cancelling the running one leaves the waiting one cancelled, and nothing else.
        bench.engine.cancel("running");
        let error = running.join().unwrap().unwrap_err();
        assert_eq!(error.kind, "cancelled");
        let error = waiting.join().unwrap().unwrap_err();
        assert_eq!(error.kind, "cancelled");
        assert_eq!(names_in(&bench.path("waiting")), Vec::<String>::new());
    }

    #[test]
    fn cancelling_a_running_request_lets_the_waiting_one_finish() {
        let bench = first_waits();
        let (stage_seen, stage) = std::sync::mpsc::channel();
        let running = thread::spawn({
            let bench = bench.clone();
            move || {
                let into = bench.new_folder("running");
                (bench.engine).convert("robot", &bench.step(), &into, "running", &mut |stage| {
                    stage_seen.send(stage).unwrap()
                })
            }
        });
        assert_eq!(stage.recv().unwrap(), Stage::Read);
        let waiting = thread::spawn({
            let bench = bench.clone();
            move || {
                let into = bench.new_folder("waiting");
                (bench.engine).convert("robot", &bench.step(), &into, "waiting", &mut |_| {})
            }
        });
        sleep(Duration::from_millis(500)); // it waits for the running one now, as an import
        // waits for an export
        bench.engine.cancel("running");
        assert_eq!(running.join().unwrap().unwrap_err().kind, "cancelled");
        waiting
            .join()
            .unwrap()
            .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        assert_eq!(
            names_in(&bench.path("waiting")),
            ["assembly.xbf", "model.glb", "report.json"]
        );
    }

    #[test]
    fn a_cancel_that_comes_before_its_request_is_honoured() {
        let bench = python_bench(&convert_or_design("converted(request['out_dir'])"));
        let into = bench.new_folder("into");
        bench.engine.cancel("early");
        let error = bench
            .convert_as("early", &into, &mut Vec::new())
            .unwrap_err();
        assert_eq!(error.kind, "cancelled");
        sleep(Duration::from_millis(200));
        assert!(!bench.path("starts").exists(), "a worker started for it");
        assert_eq!(names_in(&into), Vec::<String>::new());
        // Another id is not cancelled by it.
        bench
            .convert_as("other", &into, &mut Vec::new())
            .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    }

    #[test]
    fn a_full_disk_in_the_engine_gets_the_apps_words() {
        let bench = python_bench(
            "say({'ok': False, 'error': {'kind': 'space', 'message': 'No space left on device', 'line': None}})",
        );
        let error = bench
            .convert(&bench.new_folder("into"), &mut Vec::new())
            .unwrap_err();
        assert_eq!(
            (error.kind.as_str(), error.message.as_str()),
            (
                "space",
                "There isn't enough space on this laptop for this file."
            )
        );
    }

    #[test]
    fn a_link_in_place_of_a_convert_output_is_refused() {
        for (name, trick) in [
            (
                "model",
                "os.symlink(os.path.join(elsewhere, 'model.glb'), os.path.join(out_dir, 'model.glb'))\n\
                 write(os.path.join(out_dir, 'assembly.xbf'), b'copy')",
            ),
            (
                "copy",
                "shutil.copyfile(PLATE_GLB, os.path.join(out_dir, 'model.glb'))\n\
                 os.symlink(os.path.join(elsewhere, 'assembly.xbf'), os.path.join(out_dir, 'assembly.xbf'))",
            ),
            (
                "folder",
                "shutil.rmtree(out_dir)\nos.symlink(elsewhere, out_dir)",
            ),
            (
                "pipe",
                "shutil.copyfile(PLATE_GLB, os.path.join(out_dir, 'model.glb'))\n\
                 os.mkfifo(os.path.join(out_dir, 'assembly.xbf'))",
            ),
        ] {
            let bench = python_bench(&format!(
                "out_dir = request['out_dir']\n\
                 elsewhere = os.path.join(ROOT, 'elsewhere')\n\
                 os.mkdir(elsewhere)\n\
                 shutil.copyfile(PLATE_GLB, os.path.join(elsewhere, 'model.glb'))\n\
                 write(os.path.join(elsewhere, 'assembly.xbf'), b'precious')\n\
                 {trick}\n\
                 say({{'ok': True, 'report': {{'units': 'mm', 'total_size': [1, 1, 1], \
                 'solids': 1, 'parts': []}}}})"
            ));
            let into = bench.new_folder("into");
            let error = bench.convert(&into, &mut Vec::new()).unwrap_err();
            assert_eq!(error.kind, "crashed", "{name}");
            assert_eq!(
                names_in(&bench.path("elsewhere")),
                ["assembly.xbf", "model.glb"]
            );
            assert_eq!(names_in(&into), Vec::<String>::new(), "{name}");
        }
    }

    #[test]
    fn a_convert_model_that_is_not_glb_is_refused() {
        for model in [
            "b'hello, I am not a model file'",
            "open(PLATE_GLB, 'rb').read() + b'more'",
            "b''",
        ] {
            let bench = python_bench(&format!(
                "bad = os.path.join(ROOT, 'bad.glb')\n\
                 write(bad, {model})\n\
                 PLATE_GLB = bad\n\
                 converted(request['out_dir'])"
            ));
            let into = bench.new_folder("into");
            let error = bench.convert(&into, &mut Vec::new()).unwrap_err();
            assert_eq!(error.message, BROKEN, "{model}");
            assert!(bench.log().contains("not a GLB file"), "{}", bench.log());
            assert_eq!(names_in(&into), Vec::<String>::new());
        }
    }

    /// Results are copied into new files, so a design that kept a hard link to one can't reach
    /// the app's copy. On Windows a new file also gets the rights of `into`, see lockdown.rs.
    #[test]
    fn results_are_new_files_in_their_folder() {
        use std::os::unix::fs::MetadataExt;
        // The reply waits until the links are made.
        let bench = python_bench(
            "replies, reply = [], say\n\
             say = replies.append\n\
             converted(request['out_dir'])\n\
             for name in ('model.glb', 'assembly.xbf'):\n    \
                 os.link(os.path.join(request['out_dir'], name), os.path.join(ROOT, 'kept-' + name))\n\
             reply(replies[0])",
        );
        let into = bench.new_folder("into");
        bench
            .convert(&into, &mut Vec::new())
            .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        for name in ["model.glb", "assembly.xbf"] {
            let kept = fs::metadata(bench.path(&format!("kept-{name}"))).unwrap();
            let result = fs::metadata(into.join(name)).unwrap();
            assert_ne!(kept.ino(), result.ino(), "{name}");
            assert_eq!(result.nlink(), 1, "{name}");
        }
    }

    #[test]
    fn convert_reports_over_the_limits_are_cut() {
        let bench = python_bench(
            "parts = [{'name': 'é' * 150, 'size': [1, 2, 3], 'count': 2}]\n\
             parts += [{'name': f'part {i}', 'size': [1, 2, 3], 'count': 1} for i in range(5000)]\n\
             converted(request['out_dir'], parts, ['é' * 150] * 5001)",
        );
        let into = bench.new_folder("into");
        let report = bench.convert(&into, &mut Vec::new()).unwrap();
        assert_eq!((report.parts.len(), report.parts_cut), (5000, 1));
        let name = &report.parts[0].name;
        assert_eq!(name.chars().count(), 100);
        assert!(name.ends_with("é…"), "{name}");
        assert_eq!(report.parts[4999].name, "part 4998");
        assert_eq!(report.beside.len(), 5000);
        assert_eq!(report.beside[0].chars().count(), 100);
        let written: Value =
            serde_json::from_slice(&fs::read(into.join("report.json")).unwrap()).unwrap();
        assert_eq!(written, serde_json::to_value(&report).unwrap());
    }

    #[test]
    fn run_placed_keeps_the_model_the_step_and_the_report() {
        let bench = python_bench(
            "assert request['with_step'] is True, request\n\
             write(os.path.join(request['out_dir'], 'model.step'), b'ISO-10303-21;\\nplaced')\n\
             designed(request['out_dir'])",
        );
        let into = bench.new_folder("into");
        let report = bench
            .engine
            .run_placed("intake", "source", &into)
            .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        assert_eq!(report.total_size, [60.0, 40.0, 6.0]);
        assert_eq!(names_in(&into), ["model.glb", "model.step", "report.json"]);
        assert_eq!(
            fs::read(into.join("model.step")).unwrap(),
            b"ISO-10303-21;\nplaced"
        );
        let written: Value =
            serde_json::from_slice(&fs::read(into.join("report.json")).unwrap()).unwrap();
        assert_eq!(written, serde_json::to_value(&report).unwrap());

        let bench = python_bench(
            "write(os.path.join(request['out_dir'], 'model.step'), b'MZ, a program')\n\
             designed(request['out_dir'])",
        );
        let error = bench
            .engine
            .run_placed("intake", "source", &into)
            .unwrap_err();
        assert_eq!(error.message, BROKEN);
    }

    /// Checks that each item's files were copied into the run folder, keeps the request, and
    /// writes `step` as the exported file.
    fn exporter(step: &str) -> Bench {
        python_bench(&format!(
            "out_dir = os.path.dirname(request['path'])\n\
             write(os.path.join(ROOT, 'request.json'), json.dumps(request).encode())\n\
             def inside(path): return os.path.commonpath([path, out_dir]) == out_dir\n\
             stage('open'); stage('place')\n\
             for item in request['items']:\n    \
                 if item['kind'] == 'file':\n        \
                     copy = os.path.join(item['copy'], 'assembly.xbf')\n        \
                     assert inside(copy) and open(copy, 'rb').read() == b'fast copy', item\n    \
                 else:\n        \
                     assert inside(item['step']) and open(item['step'], 'rb').read() == b'ISO-10303-21;sub', item\n\
             stage('write')\n\
             write(request['path'], {step})\n\
             say({{'ok': True}})"
        ))
    }

    #[test]
    fn export_robot_copies_its_inputs_and_saves_the_step() {
        let bench = exporter("b'ISO-10303-21;\\nthe robot'");
        let items = two_items(bench.folder.path());
        fs::create_dir(bench.path("converted")).unwrap();
        fs::write(bench.path("converted/assembly.xbf"), "fast copy").unwrap();
        fs::write(bench.path("intake.step"), "ISO-10303-21;sub").unwrap();
        let dest = bench.new_folder("saved").join("robot.step");
        let export = |whole: bool| {
            let mut stages = Vec::new();
            let result = (bench.engine).export_robot(
                "robot",
                "My robot",
                &items,
                whole,
                &dest,
                "export",
                &mut |stage| stages.push(stage),
            );
            result.unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
            assert_eq!(stages, [Stage::Open, Stage::Place, Stage::Write]);
            let request: Value =
                serde_json::from_slice(&fs::read(bench.path("request.json")).unwrap()).unwrap();
            (request["name"].clone(), request["items"].clone())
        };

        let (name, items_sent) = export(true);
        assert_eq!(name, "My robot");
        let sent: Vec<_> = (items_sent.as_array().unwrap().iter())
            .map(|item| {
                (
                    item["kind"].clone(),
                    item["name"].clone(),
                    item["at"].clone(),
                    item["turn"].clone(),
                )
            })
            .collect();
        assert_eq!(
            sent,
            [
                (
                    json!("file"),
                    json!("Robot"),
                    json!([0.0, 0.0, 0.0]),
                    json!([0.0, 0.0, 0.0])
                ),
                (
                    json!("subsystem"),
                    json!("Intake"),
                    json!([100.0, 0.0, 0.0]),
                    json!([0.0, 0.0, 90.0])
                ),
            ]
        );
        assert_eq!(fs::read(&dest).unwrap(), b"ISO-10303-21;\nthe robot");
        assert_eq!(names_in(&bench.path("saved")), ["robot.step"]);

        // Only the new parts: the subsystems.
        let (_, items_sent) = export(false);
        let kinds: Vec<_> = (items_sent.as_array().unwrap().iter())
            .map(|item| item["kind"].clone())
            .collect();
        assert_eq!(kinds, [json!("subsystem")]);

        // What is not a STEP file is refused, and the older file stays.
        let bench = exporter("b'MZ, a program'");
        let items = two_items(bench.folder.path());
        fs::create_dir(bench.path("converted")).unwrap();
        fs::write(bench.path("converted/assembly.xbf"), "fast copy").unwrap();
        fs::write(bench.path("intake.step"), "ISO-10303-21;sub").unwrap();
        let dest = bench.path("robot.step");
        fs::write(&dest, "an older file").unwrap();
        let error = (bench.engine)
            .export_robot(
                "robot",
                "My robot",
                &items,
                true,
                &dest,
                "export",
                &mut |_| {},
            )
            .unwrap_err();
        assert_eq!(error.message, BROKEN);
        assert_eq!(fs::read(&dest).unwrap(), b"an older file");
    }

    #[test]
    fn a_whole_export_gets_the_long_limits_and_its_own_words() {
        let seconds = |count| Limits {
            wall_time: Duration::from_secs(count),
            ..Limits::default()
        };
        let bench = python_fake(
            "time.sleep(2)\nwrite(request['path'], b'ISO-10303-21;')\nsay({'ok': True})",
            seconds(1),
            seconds(4),
        );
        let items = two_items(bench.folder.path());
        fs::create_dir(bench.path("converted")).unwrap();
        fs::write(bench.path("converted/assembly.xbf"), "fast copy").unwrap();
        fs::write(bench.path("intake.step"), "ISO-10303-21;sub").unwrap();
        let dest = bench.path("robot.step");
        let export = |whole| {
            (bench.engine).export_robot(
                "robot",
                "My robot",
                &items,
                whole,
                &dest,
                "export",
                &mut |_| {},
            )
        };
        export(true).unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        assert_eq!(
            export(false).unwrap_err().message,
            "The export took too long and was stopped."
        );

        let bench = python_fake("time.sleep(60)", Limits::default(), seconds(1));
        let items = two_items(bench.folder.path());
        fs::create_dir(bench.path("converted")).unwrap();
        fs::write(bench.path("converted/assembly.xbf"), "fast copy").unwrap();
        fs::write(bench.path("intake.step"), "ISO-10303-21;sub").unwrap();
        let error = (bench.engine)
            .export_robot(
                "robot",
                "My robot",
                &items,
                true,
                &dest,
                "export",
                &mut |_| {},
            )
            .unwrap_err();
        assert_eq!(
            error.message,
            "The export took longer than 15 minutes and was stopped."
        );
    }
}
