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
    let source_for = |tag: &str| include_str!("probe.py")
        .replace("@TAG@", tag)
        .replace("@TCP@", &tcp.local_addr().unwrap().port().to_string())
        .replace("@UDP@", &udp.local_addr().unwrap().port().to_string())
        .replace("@HOME@", &std::env::var("USERPROFILE").unwrap().replace('\\', "/"))
        .replace("@REPO@", &env!("CARGO_MANIFEST_DIR").replace('\\', "/"));
    tcp.set_nonblocking(true).unwrap();
    let mut buffer = [0; 100];
    let capture = folder.path().join("capture.etl");
    let pktmon = |args: &[&str]| println!("pktmon {:?}", Command::new("pktmon").args(args).output().map(|o| (o.status.code(), String::from_utf8_lossy(&o.stdout).chars().take(200).collect::<String>())));
    pktmon(&["start", "--capture", "--pkt-size", "0", "--file-name", capture.to_str().unwrap()]);
    let script = folder.path().join("open.py");
    std::fs::write(&script, source_for("open")).unwrap();
    let out = Command::new(engine_dir.join("python.exe")).args(["-I".as_ref(), script.as_os_str()]).output().unwrap();
    println!("=== UNLOCKED\n{}", String::from_utf8_lossy(&out.stderr));
    let lpac = std::env::var_os("FTC_PROBE_LPAC").is_some();
    println!("=== LOCKED lpac {lpac}");
    if lpac {
        let grant = Command::new("icacls").arg(&engine_dir).args(["/grant", "*S-1-15-2-2:(OI)(CI)(RX)"]).output().unwrap();
        println!("icacls {:?}", grant.status);
    }
    // Forget cached files, for an honest cold start.
    let purge = r#"Add-Type -Namespace N -Name T -MemberDefinition '[DllImport("ntdll.dll")] public static extern int RtlAdjustPrivilege(int p, bool e, bool t, out bool o); [DllImport("ntdll.dll")] public static extern int NtSetSystemInformation(int c, ref int i, int l);'; $o=$false; [N.T]::RtlAdjustPrivilege(13,$true,$false,[ref]$o); $i=2; [N.T]::NtSetSystemInformation(80,[ref]$i,4); $i=3; [N.T]::NtSetSystemInformation(80,[ref]$i,4); $i=4; [N.T]::NtSetSystemInformation(80,[ref]$i,4)"#;
    println!("purge {:?}", Command::new("powershell").args(["-c", purge]).output().map(|o| String::from_utf8_lossy(&o.stdout).replace("\r\n", " ")));
    let source = source_for("lock");
    let cmd = WorkerCommand { python: engine_dir.join("python.exe"), engine_dir, project_id: "probe".into(), job_dir: job_dir.clone() };
    let started = std::time::Instant::now();
    let mut worker = spawn(&cmd, Limits { memory_bytes: 2 << 30, wall_time: Duration::from_secs(180) }).unwrap();
    let log = worker.log();
    let ready = worker.wait_ready();
    println!("COLD START ready {ready:?} after {:?}", started.elapsed());
    if ready.is_ok() {
        println!("{:?}", worker.request(&json!({"op":"run","source":source,"sizes":null,"out_dir":job_dir}).to_string()));
    }
    pktmon(&["stop"]);
    let packets = std::fs::read(&capture).unwrap_or_default();
    for marker in ["openudpleak", "opendnsleak", "lockudpleak", "lockdnsleak"] {
        println!("captured {marker}: {}", packets.windows(marker.len()).filter(|w| *w == marker.as_bytes()).count());
    }
    println!("{}", log.text());
    while let Ok((_, from)) = tcp.accept() { println!("LOCKED tcp from {from}"); }
    while let Ok((n, _)) = udp.recv_from(&mut buffer) { println!("LOCKED udp got {:?}", String::from_utf8_lossy(&buffer[..n])); }
    println!("job dir: {:?}", std::fs::read_dir(&job_dir).unwrap().map(|e| e.unwrap().file_name()).collect::<Vec<_>>());
}
