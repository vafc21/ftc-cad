//! TEMPORARY: can the engine run in the stricter AppContainer, and what does that close?
#![cfg(windows)]
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

use ftccad_app::sandbox::{Limits, WorkerCommand, spawn};

fn run(program: &str, args: &[&str]) -> String {
    match Command::new(program).args(args).output() {
        Ok(out) => format!("{}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr)),
        Err(error) => error.to_string(),
    }
}

fn set(name: &str, value: &str) {
    // SAFETY: this test program runs one test, on one thread at a time.
    unsafe { std::env::set_var(name, value) }
}

struct Bench { engine: PathBuf, job: PathBuf }

impl Bench {
    /// Runs Python code (or the worker, if empty) and returns "ready" or how it ended, with its output.
    fn start(&self, program: &Path, caps: &str, code: &str) -> (bool, String) {
        set("FTC_PROBE_CAPS", caps);
        set("FTC_PROBE_CODE", code);
        let cmd = WorkerCommand { python: program.into(), engine_dir: self.engine.clone(), project_id: "probe".into(), job_dir: self.job.clone() };
        let started = Instant::now();
        let mut worker = match spawn(&cmd, Limits { wall_time: Duration::from_secs(100), ..Limits::default() }) {
            Ok(worker) => worker,
            Err(error) => return (false, format!("spawn: {error:?}")),
        };
        let log = worker.log();
        let end = worker.wait_ready();
        let text = log.text();
        (end.is_ok(), format!("{end:?} after {:.1?} {}", started.elapsed(), text))
    }
}

fn last(text: &str, length: usize) -> String {
    let text = text.trim().replace("\r\n", " | ").replace('\n', " | ");
    let skip = text.chars().count().saturating_sub(length);
    text.chars().skip(skip).collect()
}

#[test]
#[ignore = "temporary"]
fn probe() {
    let folder = tempfile::TempDir::new().unwrap();
    let job = folder.path().join("job");
    fs::create_dir(&job).unwrap();
    let engine = Path::new(env!("CARGO_MANIFEST_DIR")).join(r"resources\engine");
    let python = engine.join("python.exe");
    let (vhd, script) = (folder.path().join("p.vhd"), folder.path().join("d.txt"));
    let mut commands = format!("create vdisk file=\"{}\" maximum=300\nattach vdisk\n", vhd.display());
    for (letter, system) in [("U", "ntfs"), ("V", "fat32"), ("W", "exfat")] {
        commands += &format!("create partition primary size=90\nformat fs={system} quick\nassign letter={letter}\n");
    }
    fs::write(&script, commands).unwrap();
    println!("diskpart {}", last(&run("diskpart", &["/s", script.to_str().unwrap()]), 80));
    let refill = || for letter in ["U", "V", "W"] {
        for name in ["private.txt", "delete.txt"] { fs::write(format!("{letter}:\\{name}"), "private").unwrap(); }
        let _ = fs::remove_file(format!("{letter}:\\new.txt"));
    };
    refill();
    println!("{}", run("reg", &["add", r"HKCU\Environment", "/v", "FTC_PROBE_SECRET", "/d", "private", "/f"]));
    let local = serde_json::json!(std::env::var("LOCALAPPDATA").unwrap()).to_string();
    let inside = include_str!("inside.py").replace("@LOCAL@", &local);
    let open = folder.path().join("inside.py");
    fs::write(&open, &inside).unwrap();
    let outside = folder.path().join("outside.py");
    fs::write(&outside, include_str!("outside.py")).unwrap();
    println!("=== WHO MAY OPEN WHAT\n{}", run(python.to_str().unwrap(), &["-I", "-B", outside.to_str().unwrap()]));
    set("FTCCAD_OPEN", "1");
    println!("=== UNLOCKED\n{}", run(python.to_str().unwrap(), &["-I", "-B", open.to_str().unwrap()]));
    refill();

    let bench = Bench { engine: engine.clone(), job: job.clone() };
    // The job folder gets its entry at the first start, so put the script in after that.
    println!("=== AC {}", last(&bench.start(&python, "", "print(1)").1, 200));
    fs::write(job.join("inside.py"), &inside).unwrap();
    println!("=== AC, REACH {}", bench.start(&python, "", "exec(open('inside.py').read())").1);
    refill();

    set("FTC_PROBE_LPAC", "1");
    println!("{}", run("auditpol", &["/resourceSACL", "/set", "/type:File", "/user:Everyone", "/failure", "/access:FA"]));
    println!("{}", run("auditpol", &["/resourceSACL", "/set", "/type:Key", "/user:Everyone", "/failure", "/access:KA"]));
    for category in ["File System", "Registry", "Kernel Object", "Other Object Access Events"] {
        println!("{}", run("auditpol", &["/set", &format!("/subcategory:{category}"), "/failure:enable"]).trim());
    }
    for tool in ["hostname.exe", "whoami.exe", "where.exe"] {
        let program = Path::new(r"C:\Windows\System32").join(tool);
        println!("LPAC, no rights, {tool}: {}", last(&bench.start(&program, "", "").1, 200));
    }
    let four = "registryRead,lpacCom,lpacCryptoServices,lpacInstrumentation";
    let stages = ["import sys", "import _socket, select", "import ctypes, _ssl, _hashlib, random, winreg", "import numpy, scipy.optimize", ""];
    let mut working = Vec::new();
    for caps in ["", "registryRead", "lpacCom", "lpacCryptoServices", "lpacInstrumentation", "registryRead,lpacCom", "registryRead,lpacCryptoServices", "registryRead,lpacInstrumentation", four] {
        println!("--- LPAC with [{caps}]");
        for code in stages {
            let (ready, text) = bench.start(&python, caps, code);
            println!("  {:<50} {}", if code.is_empty() { "THE WORKER" } else { code }, last(&text, 420));
            if ready { working.push(caps); }
            if !ready && !text.contains("Crashed(Some(0))") { break; }
        }
    }
    println!("=== DENIED (audit)");
    let events = run("wevtutil", &["qe", "Security", "/q:*[System[(EventID=4656)]]", "/f:text", "/rd:true", "/c:3000"]);
    let mut seen = std::collections::BTreeMap::new();
    for event in events.split("Event[").filter(|event| event.contains("python.exe") || event.contains("hostname.exe")) {
        let field = |name: &str| event.lines().find(|line| line.trim().starts_with(name)).map(|line| line.trim()[name.len()..].trim().to_string()).unwrap_or_default();
        *seen.entry(format!("{} {}", field("Object Type:"), field("Object Name:"))).or_insert(0) += 1;
    }
    println!("{} events, {} different", events.matches("Event[").count(), seen.len());
    for (object, count) in seen.iter().take(120) { println!("  {count} x {object}"); }

    for caps in &working {
        refill();
        println!("=== LPAC [{caps}], REACH {}", bench.start(&python, caps, "exec(open('inside.py').read())").1);
    }
    for caps in working.iter().take(1) {
        for _ in 0..3 { println!("warm [{caps}] {}", last(&bench.start(&python, caps, "").1, 60)); }
        let purge = r#"Add-Type -Namespace N -Name T -MemberDefinition '[DllImport("ntdll.dll")] public static extern int RtlAdjustPrivilege(int p, bool e, bool t, out bool o); [DllImport("ntdll.dll")] public static extern int NtSetSystemInformation(int c, ref int i, int l);'; $o=$false; [void][N.T]::RtlAdjustPrivilege(13,$true,$false,[ref]$o); foreach ($n in 2,3,4) { $i=$n; [N.T]::NtSetSystemInformation(80,[ref]$i,4) }"#;
        println!("purge {}", run("powershell", &["-NoProfile", "-c", purge]).replace("\r\n", " "));
        println!("cold [{caps}] {}", last(&bench.start(&python, caps, "").1, 60));
    }
    println!("{}", run("reg", &["delete", r"HKCU\Environment", "/v", "FTC_PROBE_SECRET", "/f"]));
    fs::write(&script, format!("select vdisk file=\"{}\"\ndetach vdisk\n", vhd.display())).unwrap();
    run("diskpart", &["/s", script.to_str().unwrap()]);
}
