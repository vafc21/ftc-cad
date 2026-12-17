//! TEMPORARY: do UDP packets or DNS questions of a locked-down design leave the computer?
#![cfg(windows)]
use std::path::Path;
use std::process::Command;
use std::time::Duration;

use ftccad_app::sandbox::{Limits, WorkerCommand, spawn};
use serde_json::json;

#[test]
fn probe() {
    let folder = tempfile::TempDir::new().unwrap();
    let job_dir = folder.path().join("job");
    std::fs::create_dir(&job_dir).unwrap();
    let engine_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join(r"resources\engine");
    let python = engine_dir.join("python.exe");
    let run = |program: &str, args: &[&str]| {
        let out = Command::new(program).args(args).output().unwrap();
        let text = String::from_utf8_lossy(&out.stdout).into_owned();
        println!("{program} {args:?}: {:?} {}", out.status.code(), text.chars().take(300).collect::<String>());
    };
    let capture = folder.path().join("capture.etl");
    let events = folder.path().join("events.xml");
    run("netsh", &["wfp", "set", "options", "netevents=on"]);
    run("pktmon", &["start", "--capture", "--pkt-size", "0", "--file-name", capture.to_str().unwrap()]);
    std::thread::sleep(Duration::from_secs(5));
    let script = folder.path().join("open.py");
    std::fs::write(&script, include_str!("probe.py").replace("@TAG@", "open")).unwrap();
    let out = Command::new(&python).args(["-I".as_ref(), script.as_os_str()]).output().unwrap();
    println!("=== UNLOCKED\n{}", String::from_utf8_lossy(&out.stderr));
    let cmd = WorkerCommand { python, engine_dir, project_id: "probe".into(), job_dir: job_dir.clone() };
    let mut worker = spawn(&cmd, Limits::default()).unwrap();
    let log = worker.log();
    worker.wait_ready().unwrap();
    let source = include_str!("probe.py").replace("@TAG@", "lock");
    let reply = worker.request(&json!({"op":"run","source":source,"sizes":null,"out_dir":job_dir}).to_string());
    println!("=== LOCKED {}\n{}", reply.is_ok(), log.text());
    std::thread::sleep(Duration::from_secs(2));
    run("pktmon", &["stop"]);
    run("netsh", &["wfp", "show", "netevents", &format!("file={}", events.display()), "timewindow=120"]);
    let packets = std::fs::read(&capture).unwrap_or_default();
    for marker in ["openudpleak", "opendnsleak", "lockudpleak", "lockdnsleak"] {
        println!("captured {marker}: {}", packets.windows(marker.len()).filter(|w| *w == marker.as_bytes()).count());
    }
    let events = std::fs::read_to_string(&events).unwrap_or_default();
    println!("events {} bytes", events.len());
    for item in events.split("<item>").filter(|item| item.contains("1.1.1.1")).take(4) {
        println!("EVENT {}", item.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(2500).collect::<String>());
    }
}
