//! TEMPORARY: can a refusal entry close saved secrets, and how fast is a start?
#![cfg(windows)]
use std::path::Path;
use std::process::Command;
use std::time::Instant;

use ftccad_app::sandbox::{Limits, WorkerCommand, spawn};

fn run(program: &str, args: &[&str]) -> String {
    match Command::new(program).args(args).output() {
        Ok(out) => format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        ),
        Err(error) => error.to_string(),
    }
}

#[test]
#[ignore = "temporary"]
fn probe() {
    let folder = tempfile::TempDir::new().unwrap();
    let engine = Path::new(env!("CARGO_MANIFEST_DIR")).join(r"resources\engine");
    let python = engine.join("python.exe");
    let start = |caps: &str, code: &str| {
        // SAFETY: this test program runs one test, on one thread at a time.
        unsafe {
            std::env::set_var("FTC_PROBE_CAPS", caps);
            std::env::set_var("FTC_PROBE_CODE", code);
        }
        let cmd = WorkerCommand {
            python: python.clone(),
            engine_dir: engine.clone(),
            project_id: "probe".into(),
            job_dir: folder.path().into(),
        };
        let started = Instant::now();
        let mut worker = spawn(&cmd, Limits::default()).unwrap();
        let log = worker.log();
        let end = worker.wait_ready();
        let text = log.text().trim().replace("\r\n", " | ");
        let skip = text.len().saturating_sub(160);
        format!("{end:?} after {:.1?} {}", started.elapsed(), &text[skip..])
    };
    println!("first {}", start("", ""));
    let read = r"import winreg, sys; print('READ', winreg.QueryValueEx(winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Software\\FtcCadProbe'), 'secret'), file=sys.stderr)";
    let deny = Path::new(env!("CARGO_MANIFEST_DIR")).join(r"tests\deny.py");
    for (kind, caps) in [
        ("default", ""),
        ("open", ""),
        ("profile", ""),
        ("capability", ""),
        ("capability", "ftccadDesign"),
    ] {
        println!(
            "key {kind}: {}",
            run(
                python.to_str().unwrap(),
                &["-I", "-B", deny.to_str().unwrap(), kind]
            )
            .trim()
            .replace("\r\n", " | ")
        );
        println!("   worker with extra right [{caps}]: {}", start(caps, read));
    }
    println!(
        "{}",
        run("reg", &["delete", r"HKCU\Software\FtcCadProbe", "/f"])
    );
    for _ in 0..4 {
        println!("warm {}", start("", ""));
    }
    let purge = r#"Add-Type -Namespace N -Name T -MemberDefinition '[DllImport("ntdll.dll")] public static extern int RtlAdjustPrivilege(int p, bool e, bool t, out bool o); [DllImport("ntdll.dll")] public static extern int NtSetSystemInformation(int c, ref int i, int l);'; $o=$false; [void][N.T]::RtlAdjustPrivilege(13,$true,$false,[ref]$o); foreach ($n in 2,3,4) { $i=$n; [N.T]::NtSetSystemInformation(80,[ref]$i,4) }"#;
    for _ in 0..2 {
        println!(
            "purge {}",
            run("powershell", &["-NoProfile", "-c", purge]).replace("\r\n", " ")
        );
        println!("cold {}", start("", ""));
    }
}
