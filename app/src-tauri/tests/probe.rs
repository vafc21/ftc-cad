//! TEMPORARY: where else can a locked-down design write? Removed once the answers are known.
#![cfg(windows)]
use std::fs;
use std::path::Path;
use std::process::Command;
use std::time::Duration;

use ftccad_app::sandbox::{Limits, WorkerCommand, spawn};
use serde_json::json;

fn shell(script: &str) -> String {
    let out = Command::new("powershell").args(["-NoProfile", "-c", script]).output().unwrap();
    format!("{}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr))
}

#[test]
#[ignore = "temporary"]
fn probe() {
    let folder = tempfile::TempDir::new().unwrap();
    let job_dir = folder.path().join("job");
    fs::create_dir(&job_dir).unwrap();
    let vhd = folder.path().join("probe.vhd");
    let script = folder.path().join("disk.txt");
    fs::write(&script, format!("create vdisk file=\"{}\" maximum=200\nattach vdisk\ncreate partition primary size=90\nformat fs=fat32 quick\nassign letter=X\ncreate partition primary\nformat fs=exfat quick\nassign letter=Y\n", vhd.display())).unwrap();
    let out = Command::new("diskpart").arg("/s").arg(&script).output().unwrap();
    println!("diskpart {:?}\n{}", out.status, String::from_utf8_lossy(&out.stdout));
    let mut devices = serde_json::Map::new();
    for drive in ["X:", "Y:"] {
        fs::write(format!("{drive}\\private.txt"), "private").unwrap();
        let q = format!(r#"Add-Type -Namespace N -Name Q -MemberDefinition '[DllImport("kernel32.dll", CharSet=CharSet.Unicode)] public static extern uint QueryDosDevice(string a, System.Text.StringBuilder b, int c);'; $b = New-Object Text.StringBuilder 400; [void][N.Q]::QueryDosDevice('{drive}', $b, 400); $b.ToString()"#);
        devices.insert(format!("{drive}/"), json!(shell(&q).trim()));
    }
    println!("devices {devices:?}");

    let engine_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join(r"resources\engine");
    let python = engine_dir.join("python.exe");
    let cmd = WorkerCommand { python: python.clone(), engine_dir, project_id: "probe".into(), job_dir: job_dir.clone() };
    let mut worker = spawn(&cmd, Limits { wall_time: Duration::from_secs(400), ..Limits::default() }).unwrap();
    let log = worker.log();
    worker.wait_ready().unwrap();

    let tree = r#"icacls "$env:LOCALAPPDATA\Packages\ftccad.probe" /T; "#;
    let key = r"Registry::HKEY_CURRENT_USER\Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer";
    println!("PROFILE FOLDER\n{}", shell(tree));
    println!("PROFILE KEYS\n{}", shell(&format!(r#"foreach ($k in (Get-ChildItem -Recurse '{key}' | Where-Object {{ $_.Name -match 'ftccad.probe' -or $_.Name -match 'Mappings' }})) {{ $k.Name; (Get-Acl $k.PSPath).Access | ForEach-Object {{ '   ' + $_.IdentityReference + ' ' + $_.RegistryRights + ' inherited ' + $_.IsInherited }} }}"#)));
    // What happens to the folder when the profile is opened again, as every start does.
    println!("CLOSED BY HAND {}", shell(r#"$p = "$env:LOCALAPPDATA\Packages\ftccad.probe"; icacls $p /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F"; icacls "$p\AC" /reset /T"#));
    let again = spawn(&cmd, Limits::default()).unwrap();
    println!("AFTER OPENING IT AGAIN\n{}", shell(tree));
    drop(again);

    let walk = folder.path().join("walk.py");
    fs::write(&walk, r#"
import os, sys, time
out = sys.argv[1]
with open(out + "/dirs.txt", "w", encoding="utf-8", errors="surrogatepass") as dirs, open(out + "/files.txt", "w", encoding="utf-8", errors="surrogatepass") as files:
    for root, limit, with_files in (("C:/Users", 45, True), ("C:/ProgramData", 25, True), ("C:/Windows", 45, False), ("C:/Program Files", 15, False), ("D:/", 10, False)):
        end = time.time() + limit; n = 0
        for d, subs, names in os.walk(root):
            if "WinSxS" in d: subs[:] = []; continue
            dirs.write(d + "\n"); n += 1
            if with_files: files.writelines(os.path.join(d, f) + "\n" for f in names)
            if time.time() > end: print("stopped early"); break
        print(root, n, "folders")
"#).unwrap();
    let out = Command::new(&python).arg(&walk).arg(&job_dir).output().unwrap();
    println!("walk {}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr));

    let source = include_str!("probe.py").replace("@DRIVES@", r#"("X:/", "Y:/")"#).replace("@DEVICES@", &serde_json::to_string(&devices).unwrap());
    println!("{:?}", worker.request(&json!({"op":"run","source":source,"sizes":null,"out_dir":job_dir}).to_string()));
    println!("{}", log.text());
    for drive in ["X:\\", "Y:\\"] {
        println!("{drive} now holds {:?}, private.txt = {:?}", fs::read_dir(drive).unwrap().map(|e| e.unwrap().file_name()).collect::<Vec<_>>(), fs::read_to_string(format!("{drive}private.txt")));
    }
    fs::write(&script, format!("select vdisk file=\"{}\"\ndetach vdisk\n", vhd.display())).unwrap();
    let _ = Command::new("diskpart").arg("/s").arg(&script).output();
}
