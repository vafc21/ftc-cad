//! The laptop's store of robot STEP files, their converted folders and the placed-subsystem
//! cache, and the robot commands' plain functions. Tests with a fake engine run on Unix only, as
//! in `engine.rs`.

mod common;

use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};

use common::*;
use ftccad_app::engine::{EngineError, Stage};
use ftccad_app::files::{
    FileState, FileStore, MAX_IMPORT_BYTES, copy_hashing, engine_stamp, is_sha256,
};
use ftccad_app::kinds::Unit;
use ftccad_app::robot::{
    RobotItem, convert_file, export, file_model, file_state, forget_file, placed_model_bytes,
};
use ftccad_app::sandbox::Limits;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tempfile::TempDir;

const NOT_CAD: &str = "This isn't a CAD file the app can read.";
const TOO_BIG: &str = "This file is over 500 MB, the largest the app takes.";
const NO_SPACE: &str = "There isn't enough space on this laptop for this file.";
const CANT_READ: &str =
    "The app can't read that file. Check that it isn't open in another program.";
const NOT_READY: &str = "Wait until every part of the robot is shown, then export again.";
const DAMAGED: &str = "The file was damaged on the way. Try again.";
const INTERNAL: &str = "Something went wrong in the app. Try again.";

const PLATE_GLB: &[u8] = include_bytes!("../../src/view/fixtures/plate.glb");
const FILE_REPORT: &str = r#"{"kind": "step", "units": "mm", "units_from": "file", "total_size": [120.0, 60.0, 22.5], "solids": 3,
    "parts": [{"name": "Base plate", "size": [100.0, 60.0, 5.0], "count": 1}], "parts_cut": 0, "mesh": null, "beside": []}"#;

/// The three-part robot of `engine/tests/assemblies.py`.
fn fixture() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/three-parts.step")
}

fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// A store in its own folder, which is the app's local data folder.
struct Store {
    store: FileStore,
    data: TempDir,
}

impl Store {
    fn new() -> Store {
        let data = TempDir::new().unwrap();
        Store {
            store: FileStore::new(data.path()),
            data,
        }
    }

    fn root(&self) -> PathBuf {
        self.data.path().join("files")
    }

    /// What the store's folder holds; nothing if it was never made.
    fn names(&self) -> Vec<String> {
        if self.root().exists() {
            names_in(&self.root())
        } else {
            Vec::new()
        }
    }
}

/// The parts of `Model::into_bytes`: the report, and the model file.
fn split(bytes: &[u8]) -> (Value, &[u8]) {
    let length = u32::from_le_bytes(bytes[..4].try_into().unwrap()) as usize;
    let report = serde_json::from_slice(&bytes[4..4 + length]).unwrap();
    (report, &bytes[4 + length..])
}

/// Makes a converted folder by hand, as a convert leaves it.
fn convert_by_hand(store: &FileStore, sha256: &str) -> PathBuf {
    let part = store.start_convert(sha256).unwrap();
    fs::write(part.path().join("model.glb"), PLATE_GLB).unwrap();
    fs::write(part.path().join("assembly.xbf"), "fast copy").unwrap();
    fs::write(part.path().join("report.json"), FILE_REPORT).unwrap();
    part.finish(&[]).unwrap()
}

/// Makes a placed-subsystem folder by hand, as `placed_model_bytes` leaves it.
fn place_by_hand(store: &FileStore, project_id: &str, version: u32) -> PathBuf {
    let part = store.start_placed(project_id, version).unwrap();
    fs::write(part.path().join("model.step"), "ISO-10303-21;sub").unwrap();
    part.finish(&[("source.sha256", &sha256_hex(b"source"))])
        .unwrap()
}

/// An engine that can't start a worker: a test that uses it shows that none was needed.
fn no_engine() -> Bench {
    Bench::with(|_| "/no/python".into(), Limits::default(), Limits::CONVERT)
}

fn message(result: Result<impl std::fmt::Debug, EngineError>) -> String {
    result.unwrap_err().message
}

#[test]
fn import_hashes_while_copying_and_names_the_file() {
    let store = Store::new();
    let bytes = fs::read(fixture()).unwrap();
    let sha256 = sha256_hex(&bytes);
    let imported = store.store.import(&fixture()).unwrap();
    assert_eq!(imported.sha256, sha256);
    assert_eq!(imported.name, "three-parts");
    assert_eq!(imported.bytes, bytes.len() as u64);
    assert!(imported.was_new);
    assert_eq!(
        serde_json::to_value(&imported).unwrap(),
        json!({"sha256": sha256, "name": "three-parts", "bytes": bytes.len(), "wasNew": true})
    );

    let again = store.store.import(&fixture()).unwrap();
    assert_eq!(again.sha256, sha256);
    assert!(!again.was_new);
    assert_eq!(store.names(), [format!("{sha256}.step")]);
    let step = store.root().join(format!("{sha256}.step"));
    assert_eq!(fs::read(&step).unwrap(), bytes);
    assert_eq!(store.store.original(&sha256), Some(step));
    assert_eq!(store.store.state(&sha256), FileState::Stored);
    assert_eq!(store.store.converted(&sha256), None);
}

#[test]
fn a_file_that_is_no_cad_file_is_refused_and_nothing_is_kept() {
    let store = Store::new();
    let folder = TempDir::new().unwrap();
    let picture = folder.path().join("picture.step");
    fs::write(&picture, b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\0\x01").unwrap();
    let short = folder.path().join("short.step");
    fs::write(&short, b"ISO-10303").unwrap();
    for file in [picture, short] {
        let error = store.store.import(&file).unwrap_err();
        assert_eq!(
            (error.kind.as_str(), error.message.as_str()),
            ("not_cad", NOT_CAD),
            "{file:?}"
        );
    }
    assert_eq!(store.names(), Vec::<String>::new());
}

#[test]
fn a_file_over_500_mb_is_refused_before_copying() {
    let store = Store::new();
    let folder = TempDir::new().unwrap();
    let big = folder.path().join("big.step");
    // Sparse: nothing is written to the disk.
    File::create(&big)
        .unwrap()
        .set_len(MAX_IMPORT_BYTES + 1)
        .unwrap();
    let error = store.store.import(&big).unwrap_err();
    assert_eq!(
        (error.kind.as_str(), error.message.as_str()),
        ("too_big", TOO_BIG)
    );
    assert_eq!(store.names(), Vec::<String>::new());

    // Exactly 500 MB is not too big: it is refused for what it has in it.
    File::options()
        .write(true)
        .open(&big)
        .unwrap()
        .set_len(MAX_IMPORT_BYTES)
        .unwrap();
    assert_eq!(message(store.store.import(&big)), NOT_CAD);
    assert_eq!(store.names(), Vec::<String>::new());
}

#[test]
fn copy_hashing_stops_at_the_limit() {
    let mut copy = Vec::new();
    let (sha256, bytes) = copy_hashing(&mut io::repeat(b'a').take(100), &mut copy, 100).unwrap();
    assert_eq!((sha256, bytes), (sha256_hex(&[b'a'; 100]), 100));
    assert_eq!(copy, [b'a'; 100]);

    // A reader that never ends.
    let mut copy = Vec::new();
    let error = copy_hashing(&mut io::repeat(b'a'), &mut copy, 1_000_000).unwrap_err();
    assert_eq!(
        (error.kind.as_str(), error.message.as_str()),
        ("too_big", TOO_BIG)
    );
    assert!(copy.len() <= 1_000_000, "{} bytes written", copy.len());
}

struct Failing(io::ErrorKind);

impl Read for Failing {
    fn read(&mut self, _: &mut [u8]) -> io::Result<usize> {
        Err(self.0.into())
    }
}

impl Write for Failing {
    fn write(&mut self, _: &[u8]) -> io::Result<usize> {
        Err(self.0.into())
    }

    fn flush(&mut self) -> io::Result<()> {
        Err(self.0.into())
    }
}

#[test]
fn copy_hashing_on_a_full_disk_says_so() {
    let full = Failing(io::ErrorKind::StorageFull);
    let error = copy_hashing(&mut &b"ISO-10303-21;"[..], &mut { full }, 100).unwrap_err();
    assert_eq!(
        (error.kind.as_str(), error.message.as_str()),
        ("space", NO_SPACE)
    );

    // A file that can't be read says that instead.
    let locked = Failing(io::ErrorKind::PermissionDenied);
    let error = copy_hashing(&mut { locked }, &mut Vec::new(), 100).unwrap_err();
    assert_eq!(
        (error.kind.as_str(), error.message.as_str()),
        ("read", CANT_READ)
    );
}

#[test]
fn only_real_files_at_absolute_paths_are_taken() {
    let store = Store::new();
    let folder = TempDir::new().unwrap();
    // Relative, even where it leads to the right file: the tests run in app/src-tauri.
    let relative = Path::new("tests/fixtures/three-parts.step");
    assert!(relative.exists());
    let error = store.store.import(relative).unwrap_err();
    assert_eq!(
        (error.kind.as_str(), error.message.as_str()),
        ("internal", INTERNAL)
    );

    let not_a_file = folder.path().join("folder.step");
    fs::create_dir(&not_a_file).unwrap();
    assert_eq!(
        message(store.store.import(&not_a_file)),
        "This is a folder. Drop the CAD file that is in it."
    );
    let empty = folder.path().join("empty.stl");
    fs::write(&empty, "").unwrap();
    assert_eq!(message(store.store.import(&empty)), "This file is empty.");
    #[cfg(unix)]
    {
        let link = folder.path().join("link.step");
        std::os::unix::fs::symlink(fixture(), &link).unwrap();
        assert_eq!(message(store.store.import(&link)), NOT_CAD);
    }
    let missing = folder.path().join("missing.step");
    assert_eq!(message(store.store.import(&missing)), CANT_READ);
    assert_eq!(store.names(), Vec::<String>::new());
}

#[test]
fn a_file_is_taken_for_its_content_whatever_its_ending() {
    let store = Store::new();
    let folder = TempDir::new().unwrap();
    for (name, bytes) in [
        ("Robot.STP", &b"ISO-10303-21;\nHEADER;"[..]),
        ("renamed.txt", b"ISO-10303-21;\nDATA;"),
        ("plate.stl", b"solid plate\nfacet normal 0 0 1\n"),
        ("arm.obj", b"# arm\nv 0 0 0\n"),
        ("vendor.zip", b"PK\x03\x04 what is in it shows later"),
        ("part.glb", b"glTF\x02\0\0\0"),
        // One that was sent on by a laptop where its units were picked.
        (
            "picked",
            b"FTCCAD-UNITS in\nsolid plate\nfacet normal 0 0 1\n",
        ),
    ] {
        let path = folder.path().join(name);
        fs::write(&path, bytes).unwrap();
        let imported = store.store.import(&path).unwrap();
        assert_eq!(imported.name, name.split('.').next().unwrap());
        assert_eq!(imported.sha256, sha256_hex(bytes), "{name}");
        // One name for every kind: a store of the first versions needs no change.
        let stored = store.root().join(format!("{}.step", imported.sha256));
        assert_eq!(fs::read(stored).unwrap(), bytes, "{name}");
    }
}

#[test]
fn picked_units_make_a_new_file_and_going_back_gives_the_old_one() {
    let store = Store::new();
    let folder = TempDir::new().unwrap();
    let path = folder.path().join("plate.stl");
    // More than the start that is looked at, so the rest must follow it.
    let bytes = [&b"solid plate\nfacet normal 0 0 1\n"[..], &[b' '; 200_000]].concat();
    fs::write(&path, &bytes).unwrap();
    let old = store.store.import(&path).unwrap().sha256;

    let read = |sha256: &str| fs::read(store.store.original(sha256).unwrap()).unwrap();
    let inches = store.store.in_units(&old, Some(Unit::In)).unwrap();
    assert!(inches.was_new);
    let marked = [&b"FTCCAD-UNITS in\n"[..], &bytes].concat();
    assert!(read(&inches.sha256) == marked);
    assert_eq!(inches.sha256, sha256_hex(&marked));
    assert_eq!(inches.bytes, marked.len() as u64);
    assert!(read(&old) == bytes, "the old file stays as it was");

    // Never two marks, and no mark is the file as the user gave it.
    let metres = store.store.in_units(&inches.sha256, Some(Unit::M)).unwrap();
    assert!(read(&metres.sha256) == [&b"FTCCAD-UNITS m\n"[..], &bytes].concat());
    let back = store.store.in_units(&metres.sha256, None).unwrap();
    assert_eq!((back.sha256.as_str(), back.was_new), (old.as_str(), false));

    assert_eq!(
        message(store.store.in_units(&"0".repeat(64), None)),
        INTERNAL
    );
}

#[test]
fn a_ready_file_is_not_converted_again() {
    let bench = no_engine();
    let store = FileStore::new(&bench.path("data"));
    let sha256 = store.import(&fixture()).unwrap().sha256;
    let folder = convert_by_hand(&store, &sha256);
    assert_eq!(folder, bench.path("data/files").join(&sha256));
    assert_eq!(
        fs::read_to_string(folder.join("engine.txt")).unwrap(),
        engine_stamp()
    );
    assert!(is_sha256(engine_stamp()));
    assert_eq!(store.state(&sha256), FileState::Ready);
    assert_eq!(store.converted(&sha256), Some(folder));
    assert_eq!(file_state(&store, &sha256).unwrap(), FileState::Ready);

    let mut stages = Vec::new();
    let report = convert_file(
        &bench.engine,
        &store,
        "robot",
        &sha256,
        "convert",
        &mut |stage| stages.push(stage),
    )
    .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    let expected: Value = serde_json::from_str(FILE_REPORT).unwrap();
    assert_eq!(serde_json::to_value(&report).unwrap(), expected);
    assert_eq!(stages, []);
    assert!(!bench.path("jobs").exists(), "a worker was prepared");

    // Its model is the model file and the report, as `Model::into_bytes` lays them out.
    let bytes = file_model(&store, &sha256).unwrap();
    let (report, glb) = split(&bytes);
    assert_eq!(report, expected);
    assert_eq!(glb, PLATE_GLB);
}

#[test]
fn a_folder_from_another_engine_counts_as_not_converted() {
    let store = Store::new();
    let sha256 = store.store.import(&fixture()).unwrap().sha256;
    let folder = convert_by_hand(&store.store, &sha256);
    fs::write(folder.join("engine.txt"), "old").unwrap();
    assert_eq!(store.store.state(&sha256), FileState::Stored);
    assert_eq!(store.store.converted(&sha256), None);
    assert_eq!(message(file_model(&store.store, &sha256)), INTERNAL);

    // A new convert takes its place.
    let folder = convert_by_hand(&store.store, &sha256);
    assert_eq!(
        fs::read_to_string(folder.join("engine.txt")).unwrap(),
        engine_stamp()
    );
    assert_eq!(store.store.state(&sha256), FileState::Ready);
    assert_eq!(store.names(), [sha256.clone(), format!("{sha256}.step")]);
}

#[test]
fn forget_removes_the_step_and_its_folders() {
    let store = Store::new();
    let sha256 = store.store.import(&fixture()).unwrap().sha256;
    convert_by_hand(&store.store, &sha256);
    let unfinished = store.store.start_convert(&sha256).unwrap();
    store.store.forget(&sha256);
    assert_eq!(store.store.state(&sha256), FileState::Missing);
    assert_eq!(store.names(), Vec::<String>::new());
    drop(unfinished);
    forget_file(&store.store, &sha256).unwrap();
}

#[test]
fn an_unfinished_folder_is_removed_when_dropped_and_leftovers_when_the_app_starts() {
    let store = Store::new();
    let sha256 = store.store.import(&fixture()).unwrap().sha256;
    drop(store.store.start_convert(&sha256).unwrap());
    assert_eq!(store.names(), [format!("{sha256}.step")]);
    drop(store.store.start_placed("intake", 3).unwrap());
    assert_eq!(
        names_in(&store.data.path().join("cache/placed/intake")),
        Vec::<String>::new()
    );

    // An app that stopped halfway leaves them; the next start removes them.
    std::mem::forget(store.store.start_convert(&sha256).unwrap());
    std::mem::forget(store.store.start_placed("intake", 3).unwrap());
    fs::write(store.root().join(".import-abc.part"), "half").unwrap();
    let placed = place_by_hand(&store.store, "intake", 4);
    assert_eq!(store.names().len(), 3);
    let store = Store {
        store: FileStore::new(store.data.path()),
        data: store.data,
    };
    assert_eq!(store.names(), [format!("{sha256}.step")]);
    assert_eq!(
        names_in(&store.data.path().join("cache/placed/intake")),
        ["4"]
    );
    assert_eq!(store.store.placed_folder("intake", 4), Some(placed));
}

#[test]
fn receive_checks_the_hash_and_keeps_nothing_on_a_mismatch() {
    let store = Store::new();
    let bytes = fs::read(fixture()).unwrap();
    let sha256 = sha256_hex(&bytes);
    let other = sha256_hex(b"another file");
    let error = store
        .store
        .receive(&other, &mut &bytes[..], MAX_IMPORT_BYTES)
        .unwrap_err();
    assert_eq!(error.message, DAMAGED);
    assert_eq!(store.names(), Vec::<String>::new());
    assert_eq!(
        message(store.store.receive(&sha256, &mut &bytes[..], 100)),
        TOO_BIG
    );
    assert_eq!(store.names(), Vec::<String>::new());

    store
        .store
        .receive(&sha256, &mut &bytes[..], MAX_IMPORT_BYTES)
        .unwrap();
    assert_eq!(store.store.state(&sha256), FileState::Stored);
    assert_eq!(
        fs::read(store.store.original(&sha256).unwrap()).unwrap(),
        bytes
    );
    // Once is enough: a second copy is not read.
    let mut never = Failing(io::ErrorKind::Other);
    store
        .store
        .receive(&sha256, &mut never, MAX_IMPORT_BYTES)
        .unwrap();
    assert_eq!(store.names(), [format!("{sha256}.step")]);
}

#[test]
fn bad_sha256_strings_are_refused() {
    let bench = no_engine();
    let data = bench.new_folder("data");
    let store = FileStore::new(&data);
    fs::write(data.join("victim.step"), "keep").unwrap();
    fs::create_dir(data.join("victim")).unwrap();
    let good = sha256_hex(b"good");
    let bad = [
        good.to_uppercase(),
        good[..63].into(),
        format!("{}g", &good[..63]),
        "../victim".into(),
        format!("../files/{good}"),
        String::new(),
    ];
    let internal = |result: Result<(), EngineError>, what: &str| {
        let error = result.unwrap_err();
        assert_eq!(
            (error.kind.as_str(), error.message.as_str()),
            ("internal", INTERNAL),
            "{what}"
        );
    };
    for sha256 in &bad {
        assert!(!is_sha256(sha256), "{sha256}");
        let what = format!("{sha256:?}");
        let ignore = |_| {};
        internal(
            convert_file(
                &bench.engine,
                &store,
                "robot",
                sha256,
                "convert",
                &mut |_| {},
            )
            .map(ignore),
            &what,
        );
        internal(file_model(&store, sha256).map(drop), &what);
        internal(file_state(&store, sha256).map(drop), &what);
        internal(forget_file(&store, sha256), &what);
        let items = [RobotItem::File {
            sha256: sha256.clone(),
            name: "Robot".into(),
            at: [0.0; 3],
            turn: [0.0; 3],
        }];
        let dest = bench.path("robot.step");
        internal(
            export(
                &bench.engine,
                &store,
                "robot",
                "Robot",
                &items,
                true,
                &dest,
                "export",
                &mut |_| {},
            ),
            &what,
        );
        internal(
            store.receive(sha256, &mut &b"ISO-10303-21;"[..], 100),
            &what,
        );
        assert_eq!(store.state(sha256), FileState::Missing);
        assert_eq!(store.original(sha256), None);
        assert_eq!(store.converted(sha256), None);
        assert!(store.start_convert(sha256).is_err());
        store.forget(sha256);
    }
    // And bad project ids.
    for id in ["", "..", "../x", "a/b", "a.b", &"a".repeat(41)] {
        let what = format!("project {id:?}");
        internal(
            convert_file(&bench.engine, &store, id, &good, "convert", &mut |_| {}).map(drop),
            &what,
        );
        internal(
            placed_model_bytes(&bench.engine, &store, id, 1, "source").map(drop),
            &what,
        );
        let dest = bench.path("robot.step");
        let items = [RobotItem::Subsystem {
            project_id: id.into(),
            version: 1,
            name: "Intake".into(),
            at: [0.0; 3],
            turn: [0.0; 3],
        }];
        internal(
            export(
                &bench.engine,
                &store,
                "robot",
                "Robot",
                &items,
                true,
                &dest,
                "export",
                &mut |_| {},
            ),
            &what,
        );
        internal(
            export(
                &bench.engine,
                &store,
                id,
                "Robot",
                &[],
                true,
                &dest,
                "export",
                &mut |_| {},
            ),
            &what,
        );
        assert_eq!(store.placed(id, 1, "source"), None);
        assert_eq!(store.placed_folder(id, 1), None);
        assert!(store.start_placed(id, 1).is_err());
    }
    assert_eq!(fs::read(data.join("victim.step")).unwrap(), b"keep");
    assert!(data.join("victim").is_dir());
    for folder in ["files", "cache/placed"] {
        let folder = data.join(folder);
        assert!(
            !folder.exists() || names_in(&folder).is_empty(),
            "{folder:?}"
        );
    }
    assert!(!bench.path("jobs").exists(), "a worker was prepared");
}

#[test]
fn robot_items_read_the_apps_json() {
    let sha256 = sha256_hex(b"robot");
    // Exactly as `ExportItem` in app/src/lib/robotFiles.ts sends them.
    let sent = json!([
        {"kind": "file", "sha256": sha256, "name": "Robot", "at": [0, 0, 0], "turn": [0, 0, 0]},
        {"kind": "subsystem", "projectId": "intake", "version": 7, "name": "Intake",
         "at": [100, 0, -2.5], "turn": [0, 0, 90]},
    ]);
    let items: Vec<RobotItem> = serde_json::from_value(sent).unwrap();
    assert_eq!(
        items,
        [
            RobotItem::File {
                sha256,
                name: "Robot".into(),
                at: [0.0; 3],
                turn: [0.0; 3],
            },
            RobotItem::Subsystem {
                project_id: "intake".into(),
                version: 7,
                name: "Intake".into(),
                at: [100.0, 0.0, -2.5],
                turn: [0.0, 0.0, 90.0],
            },
        ]
    );
}

#[test]
fn an_export_waits_until_every_part_it_needs_is_there() {
    let bench = no_engine();
    let store = FileStore::new(&bench.path("data"));
    let sha256 = store.import(&fixture()).unwrap().sha256;
    let items = [
        RobotItem::File {
            sha256: sha256.clone(),
            name: "Robot".into(),
            at: [0.0; 3],
            turn: [0.0; 3],
        },
        RobotItem::Subsystem {
            project_id: "intake".into(),
            version: 7,
            name: "Intake".into(),
            at: [100.0, 0.0, 0.0],
            turn: [0.0, 0.0, 90.0],
        },
    ];
    let dest = bench.path("robot.step");
    let export = |whole: bool| {
        let mut stages = Vec::new();
        let result = export(
            &bench.engine,
            &store,
            "robot",
            "Robot",
            &items,
            whole,
            &dest,
            "export",
            &mut |stage| stages.push(stage),
        );
        assert_eq!(stages, []);
        result
    };
    // Not converted, not placed.
    assert_eq!(message(export(true)), NOT_READY);
    assert_eq!(message(export(false)), NOT_READY);
    // Converted, but the fast copy is gone.
    let converted = convert_by_hand(&store, &sha256);
    fs::remove_file(converted.join("assembly.xbf")).unwrap();
    assert_eq!(message(export(true)), NOT_READY);
    // Placed, but its STEP file is gone; or made by another engine.
    let placed = place_by_hand(&store, "intake", 7);
    fs::remove_file(placed.join("model.step")).unwrap();
    assert_eq!(message(export(false)), NOT_READY);
    let placed = place_by_hand(&store, "intake", 7);
    fs::write(placed.join("engine.txt"), "old").unwrap();
    assert_eq!(message(export(false)), NOT_READY);
    assert!(!bench.path("jobs").exists(), "a worker was prepared");
    assert!(!dest.exists());
}

#[test]
fn the_three_part_robot_converts_with_the_real_engine() {
    let bench = Bench::new();
    let store = FileStore::new(&bench.path("data"));
    let sha256 = store.import(&fixture()).unwrap().sha256;
    let mut stages = Vec::new();
    let report = convert_file(
        &bench.engine,
        &store,
        "robot",
        &sha256,
        "convert",
        &mut |stage| stages.push(stage),
    )
    .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    assert_eq!(stages, [Stage::Read, Stage::Save, Stage::Model]);
    assert_eq!((report.units.as_str(), report.solids), ("mm", 3));
    let parts: Vec<_> = (report.parts.iter())
        .map(|part| (part.name.as_str(), part.count))
        .collect();
    assert_eq!(parts, [("Base plate", 1), ("Wheel", 2)]);
    assert_eq!(store.state(&sha256), FileState::Ready);
    let model = file_model(&store, &sha256).unwrap();
    assert!(split(&model).1.starts_with(b"glTF"));
}

/// A cube in the corner of the axes, as binary STL.
fn cube(side: f32) -> Vec<u8> {
    let corner = |i: usize| [i >> 2 & 1, i >> 1 & 1, i & 1].map(|n| n as f32 * side);
    let mut stl = [&[b'x'; 80][..], &12u32.to_le_bytes()].concat();
    for [a, b, c, d] in [
        [0, 1, 3, 2],
        [4, 6, 7, 5],
        [0, 4, 5, 1],
        [2, 3, 7, 6],
        [0, 2, 6, 4],
        [1, 5, 7, 3],
    ] {
        for triangle in [[a, b, c], [a, c, d]] {
            stl.extend([0; 12]); // no normal
            stl.extend(
                triangle
                    .map(corner)
                    .as_flattened()
                    .iter()
                    .flat_map(|n| n.to_le_bytes()),
            );
            stl.extend([0; 2]);
        }
    }
    stl
}

/// A small one has only small bytes in its numbers, and OpenCASCADE once took it for a text
/// without any triangle.
#[test]
fn a_small_cube_is_in_its_3d_model_with_the_real_engine() {
    let bench = Bench::new();
    let store = FileStore::new(&bench.path("data"));
    let path = bench.path("cube.stl");
    fs::write(&path, cube(10.0)).unwrap();
    let sha256 = store.import(&path).unwrap().sha256;
    let report = convert_file(
        &bench.engine,
        &store,
        "robot",
        &sha256,
        "convert",
        &mut |_| {},
    )
    .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    assert_eq!((report.total_size, report.solids), ([10.0; 3], 1));
    let model = file_model(&store, &sha256).unwrap();
    let shown = String::from_utf8_lossy(split(&model).1);
    assert!(
        shown.contains(r#""meshes":[{"#),
        "the 3D model is empty: {shown}"
    );
}

/// Robots whose project isn't made yet have one id (state/cadStart.ts).
#[test]
fn converts_at_once_with_one_id_dont_disturb_each_other_with_the_real_engine() {
    let bench = Bench::new();
    let store = FileStore::new(&bench.path("data"));
    std::thread::scope(|scope| {
        for side in [11.0, 12.0, 13.0, 14.0] {
            let (bench, store) = (&bench, &store);
            scope.spawn(move || {
                let path = bench.path(&format!("cube {side}.stl"));
                fs::write(&path, cube(side)).unwrap();
                let sha256 = store.import(&path).unwrap().sha256;
                let cancel_id = format!("cancel {side}");
                convert_file(
                    &bench.engine,
                    store,
                    "start",
                    &sha256,
                    &cancel_id,
                    &mut |_| {},
                )
                .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
                let model = file_model(store, &sha256).unwrap();
                assert_eq!(split(&model).0["total_size"], json!([side, side, side]));
            });
        }
    });
    let folders = fs::read_dir(bench.path("jobs")).unwrap().count();
    assert_eq!(folders, 1);
}

/// An STL in millimetres, then read as inches, then in the exported robot: the way of a file
/// that says no units, through the real engine.
#[test]
fn a_mesh_converts_and_changes_its_units_with_the_real_engine() {
    let bench = Bench::new();
    let store = FileStore::new(&bench.path("data"));
    let corners = [[0, 0, 0], [1, 0, 0], [0, 2, 0], [0, 0, 3]];
    let text: String = [[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]]
        .map(|face| {
            let corners = face.map(|at| {
                let [x, y, z] = corners[at];
                format!("vertex {x} {y} {z}\n")
            });
            format!(
                "facet normal 0 0 0\nouter loop\n{}endloop\nendfacet\n",
                corners.concat()
            )
        })
        .concat();
    let path = bench.path("tetra.stl");
    fs::write(&path, format!("solid tetra\n{text}endsolid tetra\n")).unwrap();
    let sha256 = store.import(&path).unwrap().sha256;
    let convert = |sha256: &str| {
        convert_file(
            &bench.engine,
            &store,
            "robot",
            sha256,
            "convert",
            &mut |_| {},
        )
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()))
    };
    let report = convert(&sha256);
    assert_eq!(
        (report.kind.as_str(), report.units_from.as_str()),
        ("stl", "assumed")
    );
    assert_eq!(report.total_size, [1.0, 2.0, 3.0]);
    let mesh = report.mesh.unwrap();
    assert_eq!((mesh.triangles, mesh.left_out), (4, None));

    let inches = store.in_units(&sha256, Some(Unit::In)).unwrap().sha256;
    let report = convert(&inches);
    assert_eq!(
        (report.units.as_str(), report.units_from.as_str()),
        ("in", "picked")
    );
    assert_eq!(report.total_size, [25.4, 50.8, 76.2]);

    let dest = bench.path("robot.step");
    let item = RobotItem::File {
        sha256: inches,
        name: "Tetra".into(),
        at: [0.0; 3],
        turn: [0.0; 3],
    };
    export(
        &bench.engine,
        &store,
        "robot",
        "Robot",
        &[item],
        true,
        &dest,
        "export",
        &mut |_| {},
    )
    .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    let step = fs::read_to_string(dest).unwrap();
    assert!(step.contains("MANIFOLD_SOLID_BREP"), "no body was written");
}

#[cfg(unix)]
mod fakes {
    use std::sync::Arc;
    use std::sync::mpsc::channel;
    use std::thread;

    use super::*;

    fn python_bench(code: &str) -> Bench {
        python_fake(code, Limits::default(), Limits::CONVERT)
    }

    #[test]
    fn a_new_file_converts_into_its_folder() {
        let bench = python_bench(
            "stage('read'); stage('save'); stage('model'); converted(request['out_dir'])",
        );
        let store = FileStore::new(&bench.path("data"));
        let sha256 = store.import(&fixture()).unwrap().sha256;
        let mut stages = Vec::new();
        let report = convert_file(
            &bench.engine,
            &store,
            "robot",
            &sha256,
            "convert",
            &mut |stage| stages.push(stage),
        )
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        assert_eq!(stages, [Stage::Read, Stage::Save, Stage::Model]);
        assert_eq!(report.solids, 3);
        let folder = store.converted(&sha256).unwrap();
        assert_eq!(
            names_in(&folder),
            ["assembly.xbf", "engine.txt", "model.glb", "report.json"]
        );
        assert_eq!(
            names_in(&bench.path("data/files")),
            [sha256.clone(), format!("{sha256}.step")]
        );
        let model = file_model(&store, &sha256).unwrap();
        assert_eq!(split(&model).1, PLATE_GLB);
    }

    #[test]
    fn a_cancelled_convert_leaves_no_folder_and_forgets_a_new_step() {
        let bench = Arc::new(python_bench(
            "stage('read')\ntime.sleep(60)\nconverted(request['out_dir'])",
        ));
        let store = Arc::new(FileStore::new(&bench.path("data")));
        let imported = store.import(&fixture()).unwrap();
        assert!(imported.was_new);
        let sha256 = imported.sha256;
        let (stage_seen, stage) = channel();
        let convert = thread::spawn({
            let (bench, store, sha256) = (bench.clone(), store.clone(), sha256.clone());
            move || {
                convert_file(
                    &bench.engine,
                    &store,
                    "robot",
                    &sha256,
                    "convert",
                    &mut |stage| stage_seen.send(stage).unwrap(),
                )
            }
        });
        assert_eq!(stage.recv().unwrap(), Stage::Read);
        assert_eq!(
            names_in(&bench.path("data/files")),
            [format!("{sha256}.part-1"), format!("{sha256}.step")]
        );
        bench.engine.cancel("convert");
        let error = convert.join().unwrap().unwrap_err();
        assert_eq!(
            (error.kind.as_str(), error.message.as_str()),
            ("cancelled", "Stopped.")
        );
        assert_eq!(
            names_in(&bench.path("data/files")),
            [format!("{sha256}.step")]
        );
        assert_eq!(store.state(&sha256), FileState::Stored);
        // The app forgets a file that this import brought.
        forget_file(&store, &sha256).unwrap();
        assert_eq!(names_in(&bench.path("data/files")), Vec::<String>::new());
        assert_eq!(store.state(&sha256), FileState::Missing);
    }

    #[test]
    fn the_placed_cache_is_used_for_the_same_source_and_engine() {
        let bench = python_bench(
            "with open(os.path.join(ROOT, 'handled'), 'a') as handled:\n    \
                 handled.write(request['source'] + '\\n')\n\
             assert request['with_step'] is True, request\n\
             write(os.path.join(request['out_dir'], 'model.step'), b'ISO-10303-21;\\nplaced')\n\
             designed(request['out_dir'])",
        );
        let store = FileStore::new(&bench.path("data"));
        let handled = || fs::read_to_string(bench.path("handled")).unwrap_or_default();
        let place = |source: &str| {
            placed_model_bytes(&bench.engine, &store, "intake", 7, source)
                .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()))
        };

        let first = place("first");
        let (report, glb) = split(&first);
        assert_eq!(report["total_size"], json!([60.0, 40.0, 6.0]));
        assert_eq!(glb, PLATE_GLB);
        assert_eq!(handled(), "first\n");
        let folder = store.placed("intake", 7, "first").unwrap();
        assert_eq!(folder, bench.path("data/cache/placed/intake/7"));
        assert_eq!(
            names_in(&folder),
            [
                "engine.txt",
                "model.glb",
                "model.step",
                "report.json",
                "source.sha256"
            ]
        );
        assert_eq!(store.placed_folder("intake", 7), Some(folder.clone()));

        // The same source again: from the cache.
        assert_eq!(place("first"), first);
        assert_eq!(handled(), "first\n");

        // Another source runs again, and takes the place of the first.
        place("second");
        assert_eq!(handled(), "first\nsecond\n");
        assert_eq!(store.placed("intake", 7, "first"), None);
        assert!(store.placed("intake", 7, "second").is_some());

        // Another engine runs again.
        fs::write(folder.join("engine.txt"), "old").unwrap();
        assert_eq!(store.placed("intake", 7, "second"), None);
        assert_eq!(store.placed_folder("intake", 7), None);
        place("second");
        assert_eq!(handled(), "first\nsecond\nsecond\n");
        assert_eq!(names_in(&bench.path("data/cache/placed/intake")), ["7"]);
    }

    #[test]
    fn an_export_takes_its_inputs_from_the_store() {
        let bench = python_bench(
            "out_dir = os.path.dirname(request['path'])\n\
             write(os.path.join(ROOT, 'request.json'), json.dumps(request).encode())\n\
             for item in request['items']:\n    \
                 if item['kind'] == 'file':\n        \
                     copy = os.path.join(item['copy'], 'assembly.xbf')\n        \
                     assert open(copy, 'rb').read() == b'fast copy', item\n    \
                 else:\n        \
                     assert open(item['step'], 'rb').read() == b'ISO-10303-21;sub', item\n\
             stage('open'); stage('place'); stage('write')\n\
             write(request['path'], b'ISO-10303-21;\\nthe robot')\n\
             say({'ok': True})",
        );
        let store = FileStore::new(&bench.path("data"));
        let sha256 = store.import(&fixture()).unwrap().sha256;
        convert_by_hand(&store, &sha256);
        place_by_hand(&store, "intake", 7);
        let items = [
            RobotItem::File {
                sha256,
                name: "Robot".into(),
                at: [0.0; 3],
                turn: [0.0; 3],
            },
            RobotItem::Subsystem {
                project_id: "intake".into(),
                version: 7,
                name: "Intake".into(),
                at: [100.0, 0.0, 0.0],
                turn: [0.0, 0.0, 90.0],
            },
        ];
        let dest = bench.new_folder("saved").join("robot.step");
        let mut stages = Vec::new();
        export(
            &bench.engine,
            &store,
            "robot",
            "My robot",
            &items,
            true,
            &dest,
            "export",
            &mut |stage| stages.push(stage),
        )
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
        assert_eq!(stages, [Stage::Open, Stage::Place, Stage::Write]);
        assert_eq!(fs::read(&dest).unwrap(), b"ISO-10303-21;\nthe robot");
        let request: Value =
            serde_json::from_slice(&fs::read(bench.path("request.json")).unwrap()).unwrap();
        let sent: Vec<_> = (request["items"].as_array().unwrap().iter())
            .map(|item| {
                (
                    item["kind"].clone(),
                    item["name"].clone(),
                    item["at"].clone(),
                )
            })
            .collect();
        assert_eq!(
            sent,
            [
                (json!("file"), json!("Robot"), json!([0.0, 0.0, 0.0])),
                (
                    json!("subsystem"),
                    json!("Intake"),
                    json!([100.0, 0.0, 0.0])
                ),
            ]
        );

        // Only the new parts need no converted file.
        fs::remove_file(
            store
                .converted(&items_sha256(&items))
                .unwrap()
                .join("assembly.xbf"),
        )
        .unwrap();
        export(
            &bench.engine,
            &store,
            "robot",
            "My robot",
            &items,
            false,
            &dest,
            "export",
            &mut |_| {},
        )
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    }

    fn items_sha256(items: &[RobotItem]) -> String {
        match &items[0] {
            RobotItem::File { sha256, .. } => sha256.clone(),
            RobotItem::Subsystem { .. } => unreachable!(),
        }
    }
}
