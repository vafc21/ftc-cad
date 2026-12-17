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
        println!(
            "{program} {args:?}: {:?} {}",
            out.status.code(),
            text.chars().take(300).collect::<String>()
        );
    };
    let capture = folder.path().join("capture.etl");
    let events = folder.path().join("events.xml");
    run("netsh", &["wfp", "set", "options", "netevents=on"]);
    run(
        "pktmon",
        &[
            "start",
            "--capture",
            "--pkt-size",
            "0",
            "--file-name",
            capture.to_str().unwrap(),
        ],
    );
    std::thread::sleep(Duration::from_secs(5));
    let script = folder.path().join("open.py");
    std::fs::write(&script, include_str!("probe.py").replace("@TAG@", "open")).unwrap();
    let out = Command::new(&python)
        .args(["-I".as_ref(), script.as_os_str()])
        .output()
        .unwrap();
    println!("=== UNLOCKED\n{}", String::from_utf8_lossy(&out.stderr));
    let cmd = WorkerCommand {
        python,
        engine_dir,
        project_id: "probe".into(),
        job_dir: job_dir.clone(),
    };
    let mut worker = spawn(&cmd, Limits::default()).unwrap();
    let log = worker.log();
    worker.wait_ready().unwrap();
    let source = include_str!("probe.py").replace("@TAG@", "lock");
    let reply = worker
        .request(&json!({"op":"run","source":source,"sizes":null,"out_dir":job_dir}).to_string());
    println!("=== LOCKED {}\n{}", reply.is_ok(), log.text());
    std::thread::sleep(Duration::from_secs(2));
    run("pktmon", &["stop"]);
    run(
        "netsh",
        &[
            "wfp",
            "show",
            "netevents",
            &format!("file={}", events.display()),
            "timewindow=120",
        ],
    );
    // The raw capture is compressed and also holds packets that Windows dropped. These two do not mix them.
    let (sent, dropped) = (folder.path().join("sent.pcapng"), folder.path().join("dropped.pcapng"));
    run("pktmon", &["etl2pcap", capture.to_str().unwrap(), "--out", sent.to_str().unwrap()]);
    run("pktmon", &["etl2pcap", capture.to_str().unwrap(), "--out", dropped.to_str().unwrap(), "--drop-only"]);
    for (name, file) in [("sent", &sent), ("dropped", &dropped)] {
        let packets = std::fs::read(file).unwrap_or_default();
        println!("{name}: {} bytes", packets.len());
        for marker in ["openudpleak", "opendnsleak", "lockudpleak", "lockdnsleak"] {
            println!("{name} {marker}: {}", packets.windows(marker.len()).filter(|w| *w == marker.as_bytes()).count());
        }
    }
    let text = folder.path().join("capture.txt");
    run("pktmon", &["etl2txt", capture.to_str().unwrap(), "--out", text.to_str().unwrap()]);
    let text = String::from_utf8_lossy(&std::fs::read(&text).unwrap_or_default()).into_owned();
    for line in text.lines().filter(|line| line.contains("1.1.1.1")).take(60) {
        println!("PKT {}", line.trim().chars().take(330).collect::<String>());
    }
    let events = std::fs::read_to_string(&events).unwrap_or_default();
    let drops: Vec<_> = events.split("</header>").filter(|item| item.contains("_DROP")).collect();
    println!("WFP drop events: {}", drops.len());
    for start in events.match_indices("<terminatingFiltersInfo").chain(events.match_indices("<classifyDrop>")).take(3) {
        println!("DROP {}", events[start.0..].split_whitespace().take(40).collect::<Vec<_>>().join(" "));
    }
    for item in events
        .split("<item>")
        .filter(|item| item.contains("1.1.1.1"))
        .take(4)
    {
        println!(
            "EVENT {}",
            item.split_whitespace()
                .collect::<Vec<_>>()
                .join(" ")
                .chars()
                .take(2500)
                .collect::<String>()
        );
    }
}
