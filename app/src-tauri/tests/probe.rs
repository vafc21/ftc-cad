//! TEMPORARY: prints what a locked-down design can still see. Removed once the answers are known.
#![cfg(windows)]
use std::net::{TcpListener, UdpSocket};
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
    let tcp = TcpListener::bind("127.0.0.1:0").unwrap();
    let udp = UdpSocket::bind("127.0.0.1:0").unwrap();
    udp.set_read_timeout(Some(Duration::from_secs(1))).unwrap();
    let _ = Command::new("powershell").args(["-c", "Set-Clipboard -Value clipboard-secret; setx FTC_SECRET user-env-secret"]).status();
    let engine_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join(r"resources\engine");
    let source = include_str!("probe.py")
        .replace("@TCP@", &tcp.local_addr().unwrap().port().to_string())
        .replace("@UDP@", &udp.local_addr().unwrap().port().to_string())
        .replace("@HOME@", &std::env::var("USERPROFILE").unwrap().replace('\\', "/"))
        .replace("@REPO@", &env!("CARGO_MANIFEST_DIR").replace('\\', "/"));
    tcp.set_nonblocking(true).unwrap();
    let mut buffer = [0; 100];
    println!("=== LOCKED");
    let cmd = WorkerCommand { python: engine_dir.join("python.exe"), engine_dir, project_id: "probe".into(), job_dir: job_dir.clone() };
    let mut worker = spawn(&cmd, Limits { memory_bytes: 2 << 30, wall_time: Duration::from_secs(180) }).unwrap();
    let log = worker.log();
    let ready = worker.wait_ready();
    println!("ready {ready:?}");
    if ready.is_ok() {
        println!("{:?}", worker.request(&json!({"op":"run","source":source,"sizes":null,"out_dir":job_dir}).to_string()));
    }
    println!("{}", log.text());
    while let Ok((_, from)) = tcp.accept() { println!("LOCKED tcp from {from}"); }
    while let Ok((n, _)) = udp.recv_from(&mut buffer) { println!("LOCKED udp got {:?}", String::from_utf8_lossy(&buffer[..n])); }
    println!("job dir: {:?}", std::fs::read_dir(&job_dir).unwrap().map(|e| e.unwrap().file_name()).collect::<Vec<_>>());
}
