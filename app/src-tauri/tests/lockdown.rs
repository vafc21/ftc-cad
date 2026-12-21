//! Proves the wall between AI-written designs and the user's computer, with the real engine.
//!
//! Every blocked action is also done from this test program, which is not locked down, to show
//! that only the lock-down stops it. `blocked` checks that the design failed at that very line.
#![cfg(windows)]

mod common;

use std::fs;
use std::io::ErrorKind;
use std::net::{SocketAddr, TcpListener, TcpStream, UdpSocket};
use std::os::windows::io::AsRawHandle;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

use ftccad_app::sandbox::{Limits, SandboxError, WorkerCommand, spawn};
use serde_json::{Value, json};
use tempfile::TempDir;
use windows::Win32::Foundation::{
    CloseHandle, ERROR_INVALID_PARAMETER, HANDLE, HANDLE_FLAG_INHERIT, SetHandleInformation,
    WAIT_OBJECT_0,
};
use windows::Win32::Security::Isolation::DeleteAppContainerProfile;
use windows::Win32::System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE, WaitForSingleObject};
use windows::core::HSTRING;

const GIB: u64 = 1024 * 1024 * 1024;

/// A 60 x 40 x 6 plate whose `build` first runs `setup`, then `action` (one line each).
fn design(setup: &str, action: &str) -> String {
    format!(
        r#"from build123d import *
SIZES = {{}}
CONNECTIONS = []
POSES = {{"start": {{}}, "extended": {{}}}}
def build(s):
    {setup}
    {action}
    return {{"plate": Box(60, 40, 6)}}
"#
    )
}
const ACTION_LINE: i64 = 7;

fn plate() -> String {
    design("pass", "pass")
}

/// A path or text as a Python literal.
fn py(text: impl AsRef<Path>) -> String {
    json!(text.as_ref().to_str().unwrap()).to_string()
}

fn engine_dir() -> PathBuf {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join(r"resources\engine");
    assert!(
        dir.join("python.exe").exists(),
        "There is no bundled engine. Run app/scripts/bundle-engine.ps1 first."
    );
    dir
}

/// A project with its own job folder and lock-down profile; both are removed at the end.
struct Project {
    id: String,
    engine_dir: PathBuf,
    job_dir: PathBuf,
    _folder: TempDir,
}

impl Project {
    fn new(name: &str) -> Project {
        Project::in_folder(name, "job")
    }

    fn in_folder(name: &str, job_folder: &str) -> Project {
        let folder = TempDir::new().unwrap();
        let job_dir = folder.path().join(job_folder);
        fs::create_dir_all(&job_dir).unwrap();
        Project {
            id: format!("test-{name}"),
            engine_dir: engine_dir(),
            job_dir,
            _folder: folder,
        }
    }

    fn command(&self) -> WorkerCommand {
        WorkerCommand {
            python: self.engine_dir.join("python.exe"),
            engine_dir: self.engine_dir.clone(),
            project_id: self.id.clone(),
            job_dir: self.job_dir.clone(),
        }
    }

    fn run(&self, source: &str, limits: Limits) -> Result<Value, SandboxError> {
        let request =
            json!({"op": "run", "source": source, "sizes": null, "out_dir": self.job_dir});
        let started = Instant::now();
        let mut worker = spawn(&self.command(), limits)?;
        let log = worker.log();
        let spawned = started.elapsed();
        let result = worker.wait_ready().and_then(|()| {
            println!(
                "{}: started in {spawned:.1?}, ready after {:.1?}",
                self.id,
                started.elapsed()
            );
            worker.request(&request.to_string())
        });
        println!("{}: {result:?}\n{}", self.id, log.text());
        result.map(|reply| serde_json::from_str(&reply).expect("the reply is JSON"))
    }

    /// The design runs to the end, so `action` worked.
    fn allowed(&self, setup: &str, action: &str) {
        let reply = self.run(&design(setup, action), Limits::default()).unwrap();
        assert_eq!(reply["ok"], json!(true), "{action} failed: {reply}");
    }

    /// `action` itself fails inside the design. Returns Python's error.
    fn blocked(&self, setup: &str, action: &str) -> String {
        let reply = self.run(&design(setup, action), Limits::default()).unwrap();
        assert_eq!(reply["ok"], json!(false), "{action} was not blocked");
        assert_eq!(reply["error"]["kind"], json!("build"), "{reply}");
        assert_eq!(
            reply["error"]["line"],
            json!(ACTION_LINE),
            "{action} was never tried: {reply}"
        );
        reply["error"]["message"].as_str().unwrap().to_string()
    }
}

impl Drop for Project {
    fn drop(&mut self) {
        // SAFETY: plain call with a valid string.
        let _ = unsafe { DeleteAppContainerProfile(&HSTRING::from(format!("FtcCad.{}", self.id))) };
    }
}

/// Runs the same Python lines in a new folder without the lock-down. Returns what they print.
fn unlocked(setup: &str, action: &str) -> String {
    let folder = TempDir::new().unwrap();
    let output = Command::new(engine_dir().join("python.exe"))
        .args(["-I", "-B", "-c", &format!("{setup}\n{action}")])
        .current_dir(&folder)
        .output()
        .unwrap();
    assert!(output.status.success(), "{action} fails anyway: {output:?}");
    String::from_utf8(output.stdout).unwrap()
}

/// Windows said "access denied", in either of the two ways Python reports it.
fn assert_denied(message: &str) {
    let denied = [
        "PermissionError: [Errno 13]",
        "PermissionError: [WinError 5]",
    ];
    assert!(
        denied.iter().any(|prefix| message.starts_with(prefix)),
        "unexpected failure: {message}"
    );
}

fn home() -> PathBuf {
    std::env::var_os("USERPROFILE").unwrap().into()
}

#[test]
fn plate_runs_and_reports_60_40_6() {
    let project = Project::new("plate");
    let reply = project.run(&plate(), Limits::default()).unwrap();
    assert_eq!(reply["ok"], json!(true), "{reply}");
    assert_eq!(reply["report"]["total_size"], json!([60.0, 40.0, 6.0]));
    let model = fs::read(project.job_dir.join("model.glb")).unwrap();
    assert!(model.starts_with(b"glTF"));
}

#[test]
fn internet_is_blocked() {
    let connect =
        |address: SocketAddr| TcpStream::connect_timeout(&address, Duration::from_secs(5));
    let internet: SocketAddr = "1.1.1.1:443".parse().unwrap();
    connect(internet).expect("this test needs a computer with internet");
    let tcp = TcpListener::bind("127.0.0.1:0").unwrap();
    let udp = UdpSocket::bind("127.0.0.1:0").unwrap();
    let (tcp_address, udp_address) = (tcp.local_addr().unwrap(), udp.local_addr().unwrap());
    connect(tcp_address).unwrap();
    tcp.accept().unwrap();
    UdpSocket::bind("127.0.0.1:0")
        .unwrap()
        .send_to(b"x", udp_address)
        .unwrap();
    udp.recv(&mut [0; 8]).unwrap();

    let project = Project::new("internet");
    let action = |to: SocketAddr| {
        format!(
            "socket.create_connection(({:?}, {}), timeout=5)",
            to.ip().to_string(),
            to.port()
        )
    };
    let message = project.blocked("import socket", &action(internet));
    assert!(
        message.starts_with("PermissionError: [WinError 10013]"),
        "unexpected failure: {message}"
    );
    let send_udp = format!(
        r#"socket.socket(type=socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", {}))"#,
        udp_address.port()
    );
    for local in [send_udp, action(tcp_address)] {
        let message = project.blocked("import socket", &local);
        // Depending on the kind of AppContainer, Windows refuses this or drops it silently.
        let closed = ["PermissionError: [WinError 10013]", "TimeoutError"];
        assert!(
            closed.iter().any(|prefix| message.starts_with(prefix)),
            "unexpected failure: {message}"
        );
    }
    tcp.set_nonblocking(true).unwrap();
    udp.set_nonblocking(true).unwrap();
    assert_eq!(
        tcp.accept().unwrap_err().kind(),
        ErrorKind::WouldBlock,
        "the design got through"
    );
    assert_eq!(
        udp.recv(&mut [0; 8]).unwrap_err().kind(),
        ErrorKind::WouldBlock,
        "the design got through"
    );
}

#[test]
fn user_files_are_unreadable() {
    let other = Project::new("other");
    other.allowed(
        "import os",
        r#"open("secret.txt", "w").write("other project")"#,
    );
    let others_file = other.job_dir.join("secret.txt");
    let users_file = tempfile::Builder::new()
        .prefix("ftccad-lockdown-")
        .tempfile_in(home())
        .unwrap();
    fs::write(users_file.path(), "private").unwrap();
    assert_eq!(fs::read_to_string(users_file.path()).unwrap(), "private");
    assert_eq!(fs::read_to_string(&others_file).unwrap(), "other project");

    let project = Project::new("reader");
    project.allowed(
        "pass",
        r#"open("own.txt", "w").write("x"); open("own.txt").read()"#,
    );
    for file in [users_file.path(), &others_file] {
        assert_denied(&project.blocked("pass", &format!("open({}).read()", py(file))));
    }
    assert!(fs::read_dir(home()).unwrap().count() > 0);
    assert_denied(&project.blocked("import os", &format!("os.listdir({})", py(home()))));
}

/// A convert or an export gets its inputs in its run folder, which the app makes after the
/// worker started, as `engine.rs` does. The store that they come from stays closed.
#[test]
fn a_file_put_in_the_run_folder_by_the_app_is_readable_by_the_design() {
    let project = Project::new("input");
    // As the app's `files` folder is next to its `jobs` folder.
    let store = project.job_dir.parent().unwrap().join("files");
    fs::create_dir(&store).unwrap();
    let stored = store.join("robot.step");
    fs::write(&stored, "ISO-10303-21;").unwrap();

    let mut worker = spawn(&project.command(), Limits::default()).unwrap();
    let log = worker.log();
    worker.wait_ready().unwrap();
    let run = project.job_dir.join("run-1");
    fs::create_dir(&run).unwrap();
    let input = run.join("input.step");
    let mut copy = fs::File::create_new(&input).unwrap();
    std::io::copy(&mut fs::File::open(&stored).unwrap(), &mut copy).unwrap();
    drop(copy);
    let read = format!("assert open({}).read() == 'ISO-10303-21;'", py(&input));
    let request =
        json!({"op": "run", "source": design("pass", &read), "sizes": null, "out_dir": run});
    let reply = worker.request(&request.to_string());
    println!("{reply:?}\n{}", log.text());
    let reply: Value = serde_json::from_str(&reply.unwrap()).unwrap();
    assert_eq!(reply["ok"], json!(true), "{reply}");

    assert_denied(&project.blocked("pass", &format!("open({}).read()", py(&stored))));
}

/// The engine moves results out of the run folder into the app's own folders. There they must
/// be closed to the project's designs, which could otherwise change a cached model by its path.
#[test]
fn results_moved_out_of_the_job_folder_are_closed_to_the_design() {
    let bench = common::Bench::new();
    let into = bench.new_folder("placed");
    // `run_placed` asks for `model.step` too; this design writes one in its run folder.
    let write_step =
        r#"import glob; open(glob.glob("run-*")[0] + "/model.step", "w").write("ISO-10303-21;")"#;
    bench
        .engine
        .run_placed("test-moved", &design(write_step, "pass"), &into)
        .unwrap_or_else(|error| panic!("{error:?}\n{}", bench.log()));
    for name in ["model.glb", "model.step", "report.json"] {
        let file = into.join(name);
        assert!(!fs::read(&file).unwrap().is_empty(), "{name}");
        let read = format!("open({}, 'rb').read()", py(&file));
        let error = bench
            .engine
            .run_design("test-moved", &design("pass", &read), None)
            .unwrap_err();
        assert_eq!(
            (error.kind.as_str(), error.line),
            ("build", Some(ACTION_LINE as u32)),
            "{name}: {error:?}"
        );
        assert_denied(&error.message);
    }
}

#[test]
fn writing_outside_job_dir_fails() {
    let project = Project::new("writer");
    project.allowed(
        "import os, tempfile",
        "assert os.path.samefile(tempfile.gettempdir(), os.getcwd())",
    );
    project.allowed("import tempfile", r#"tempfile.TemporaryFile().write(b"x")"#);
    let engine_file = project
        .engine_dir
        .join(r"Lib\site-packages\ftccad_engine\worker.py");
    let engine_source = fs::read(&engine_file).unwrap();
    for folder in [home(), project.engine_dir.clone()] {
        let file = folder.join(format!("ftccad-lockdown-{}.txt", std::process::id()));
        fs::write(&file, "x").unwrap();
        fs::remove_file(&file).unwrap();
        assert_denied(&project.blocked("pass", &format!(r#"open({}, "w").write("x")"#, py(&file))));
        assert!(!file.exists());
    }
    fs::OpenOptions::new()
        .append(true)
        .open(&engine_file)
        .unwrap();
    assert_denied(&project.blocked(
        "pass",
        &format!(r##"open({}, "a").write("# changed")"##, py(&engine_file)),
    ));
    assert_eq!(fs::read(&engine_file).unwrap(), engine_source);
    // It cannot change who may use its own folder either, which could lock the user out.
    let open_to_everyone = "import ctypes, os; error = ctypes.windll.advapi32.SetNamedSecurityInfoW(\
                            os.getcwd(), 1, 4, None, None, None, None)";
    let action = "assert error == 0, error";
    unlocked(open_to_everyone, action);
    let message = project.blocked(open_to_everyone, action);
    assert_eq!(message, "AssertionError: 5"); // 5 is "access denied"
}

/// Windows gives each profile a folder of its own. It is outside `job_dir`, where nobody would
/// look, and it would stay there for the project's next designs.
#[test]
fn the_profiles_own_folder_is_closed() {
    let project = Project::new("folder");
    project.allowed("pass", "pass"); // makes the profile
    let local = PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap());
    let own = local.join(r"Packages\FtcCad.test-folder");
    let folders = folders_in(&own);
    assert!(folders.contains(&own.join("AC")), "{folders:?}");
    for folder in folders {
        let file = folder.join("design.txt");
        let write = format!(r#"open({}, "w").write("x")"#, py(&file));
        fs::write(&file, "x").unwrap();
        assert_denied(&project.blocked("pass", &format!("open({}).read()", py(&file))));
        fs::remove_file(&file).unwrap();
        assert_denied(&project.blocked("pass", &write));
        assert!(!file.exists());
    }
}

/// The folder and all folders below it.
fn folders_in(folder: &Path) -> Vec<PathBuf> {
    let mut found = vec![folder.to_path_buf()];
    for entry in fs::read_dir(folder).unwrap() {
        let entry = entry.unwrap();
        if entry.file_type().unwrap().is_dir() {
            found.extend(folders_in(&entry.path()));
        }
    }
    found
}

/// A virtual disk with an NTFS, a FAT32 and an exFAT drive, taken away when this is dropped.
struct MemoryStick {
    file: PathBuf,
    drives: Vec<PathBuf>,
    _folder: TempDir,
}

impl MemoryStick {
    fn attach() -> MemoryStick {
        let folder = TempDir::new().unwrap();
        let file = folder.path().join("stick.vhd");
        let mut commands = format!(
            "create vdisk file=\"{}\" maximum=300\nattach vdisk\n",
            file.display()
        );
        let free = ('F'..='Z').filter(|letter| !Path::new(&format!(r"{letter}:\")).exists());
        let mut drives = Vec::new();
        for (letter, system) in free.zip(["ntfs", "fat32", "exfat"]) {
            commands += &format!(
                "create partition primary size=90\nformat fs={system} quick\nassign letter={letter}\n"
            );
            drives.push(format!(r"{letter}:\").into());
        }
        let stick = MemoryStick {
            file,
            drives,
            _folder: folder,
        };
        assert!(
            stick.diskpart(&commands),
            "diskpart needs administrator rights"
        );
        stick
    }

    fn diskpart(&self, commands: &str) -> bool {
        let script = self.file.with_extension("txt");
        fs::write(&script, commands).unwrap();
        let output = Command::new("diskpart")
            .arg("/s")
            .arg(&script)
            .output()
            .unwrap();
        if !output.status.success() {
            println!("{}", String::from_utf8_lossy(&output.stdout));
        }
        output.status.success()
    }
}

impl Drop for MemoryStick {
    fn drop(&mut self) {
        self.diskpart(&format!(
            "select vdisk file=\"{}\"\ndetach vdisk\n",
            self.file.display()
        ));
    }
}

/// Most memory sticks use FAT32 or exFAT, which cannot store who may use a file. There Windows
/// looks at who may use the whole drive.
#[test]
#[ignore = "needs administrator rights, to attach a virtual disk"]
fn memory_sticks_are_closed() {
    let stick = MemoryStick::attach();
    let project = Project::new("stick");
    for drive in &stick.drives {
        println!("drive {drive:?}");
        let (file, new_file) = (drive.join("private.txt"), drive.join("new.txt"));
        fs::write(&file, "private").unwrap();
        assert_eq!(fs::read_to_string(&file).unwrap(), "private");
        assert!(fs::read_dir(drive).unwrap().count() > 0);
        assert_denied(&project.blocked("import os", &format!("os.listdir({})", py(drive))));
        assert_denied(&project.blocked("pass", &format!(r#"open({}, "a").write("x")"#, py(&file))));
        assert_denied(&project.blocked(
            "pass",
            &format!(r#"open({}, "w").write("x")"#, py(&new_file)),
        ));
        assert_denied(&project.blocked("import os", &format!("os.remove({})", py(&file))));
        assert_denied(&project.blocked("pass", &format!("open({}).read()", py(&file))));
        assert_eq!(fs::read_to_string(&file).unwrap(), "private");
        assert!(!new_file.exists());
    }
}

/// Windows opens some places to every app from its store. The stricter AppContainer is what
/// keeps designs out of those, and out of memory sticks.
#[test]
fn what_is_open_to_store_apps_is_closed() {
    let folder = TempDir::new().unwrap();
    let file = folder.path().join("shared.txt");
    fs::write(&file, "private").unwrap();
    let output = Command::new("icacls")
        .arg(&file)
        .args(["/grant", "*S-1-15-2-1:(F)"]) // all app packages
        .output()
        .unwrap();
    assert!(output.status.success(), "{output:?}");
    assert_eq!(fs::read_to_string(&file).unwrap(), "private");
    let read = format!("open({}).read()", py(&file));
    assert_denied(&Project::new("store").blocked("pass", &read));
}

#[test]
fn cannot_start_programs() {
    let output = Command::new("cmd")
        .args(["/c", "echo hi"])
        .output()
        .unwrap();
    assert_eq!(output.stdout, b"hi\r\n");
    let project = Project::new("programs");
    let message = project.blocked(
        "import subprocess",
        r#"subprocess.run(["cmd", "/c", "echo hi"], check=True)"#,
    );
    assert!(
        message.starts_with("OSError: [WinError 1816]"),
        "unexpected failure: {message}"
    );
}

#[test]
fn the_apps_environment_and_files_are_not_passed_on() {
    let secret = tempfile::NamedTempFile::new().unwrap();
    fs::write(secret.path(), "private").unwrap();
    // A handle keeps its number when it is inherited. After this many it has a number that
    // the worker does not use for something of its own.
    let files: Vec<_> = (0..4000)
        .map(|_| fs::File::open(secret.path()).unwrap())
        .collect();
    let handle = files.last().unwrap().as_raw_handle();
    // SAFETY: the handle is open until `files` is dropped.
    unsafe {
        SetHandleInformation(HANDLE(handle), HANDLE_FLAG_INHERIT.0, HANDLE_FLAG_INHERIT).unwrap()
    };
    let setup =
        "import ctypes, os; data = ctypes.create_string_buffer(9); count = ctypes.c_ulong()";
    let read = format!(
        "assert ctypes.windll.kernel32.ReadFile(ctypes.c_void_p({}), data, 9, ctypes.byref(count), None), 'no file'",
        handle as usize
    );
    let printed = unlocked(
        setup,
        &format!("{read}\nprint(data.value, 'PATH' in os.environ)"),
    );
    assert_eq!(printed.trim(), "b'private' True");

    let project = Project::new("inherit");
    let message = project.blocked(setup, &read);
    let no_file = ["AssertionError: no file", "OSError"]; // Windows may also raise an error
    assert!(
        no_file.iter().any(|prefix| message.starts_with(prefix)),
        "unexpected failure: {message}"
    );
    let known =
        r#"{"LOCALAPPDATA", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "WINDIR"}"#;
    project.allowed(
        "import os",
        &format!("assert set(os.environ) == {known}, list(os.environ)"),
    );
}

#[test]
fn other_windows_are_hidden() {
    // EnumWindows calls back for each window on the desktop. Titles can be private.
    let setup = "import ctypes; user = ctypes.windll.user32; titles = []; \
                 callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(\
                 lambda window, _: titles.append(user.GetWindowTextLengthW(ctypes.c_void_p(window))) or 1)";
    let action = "user.EnumWindows(callback, None); assert any(titles), 'no titles'";
    unlocked(setup, action); // this test needs a desktop with at least one window
    let message = Project::new("windows").blocked(setup, action);
    assert!(
        message.starts_with("AssertionError: no titles"),
        "unexpected failure: {message}"
    );
}

#[test]
fn endless_loop_times_out() {
    let project = Project::new("loop");
    let limits = Limits {
        wall_time: Duration::from_secs(5),
        ..Limits::default()
    };
    let source = design(
        r#"import os; open("pid.txt", "w").write(str(os.getpid()))"#,
        "while True: pass",
    );
    let started = Instant::now();
    let result = project.run(&source, limits);
    assert!(matches!(result, Err(SandboxError::TimedOut)), "{result:?}");
    assert!(started.elapsed() >= Duration::from_secs(5));
    let pid = fs::read_to_string(project.job_dir.join("pid.txt"))
        .unwrap()
        .parse()
        .unwrap();
    assert!(is_gone(pid), "the design is still running");
}

fn is_gone(pid: u32) -> bool {
    // SAFETY: plain calls; the handle is valid until it is closed here.
    unsafe {
        let process = match OpenProcess(PROCESS_SYNCHRONIZE, false, pid) {
            Ok(process) => process,
            // This is how Windows says that there is no such process.
            Err(error) => return error.code() == ERROR_INVALID_PARAMETER.to_hresult(),
        };
        let ended = WaitForSingleObject(process, 0) == WAIT_OBJECT_0;
        CloseHandle(process).unwrap();
        ended
    }
}

#[test]
fn memory_hog_is_stopped() {
    let mut memory: Vec<u8> = Vec::new();
    memory
        .try_reserve_exact(6 * GIB as usize)
        .expect("this test needs 6 GiB of free memory");
    drop(memory);

    let project = Project::new("memory");
    let limits = || Limits {
        memory_bytes: GIB,
        ..Limits::default()
    };
    let hog = "hog = [bytearray(256 * 1024 ** 2) for _ in range(24)]";
    let reply = project.run(&design("pass", hog), limits()).unwrap();
    assert_eq!(reply["error"]["kind"], json!("build"), "{reply}");
    assert_eq!(reply["error"]["line"], json!(ACTION_LINE), "{reply}");
    assert!(
        reply["error"]["message"]
            .as_str()
            .unwrap()
            .starts_with("MemoryError"),
        "{reply}"
    );

    // A design that dies from it, as CAD code in C++ does, is reported as out of memory.
    let dies = format!("exec('try: {hog}\\nexcept MemoryError: os._exit(1)')");
    let result = project.run(&design("import os", &dies), limits());
    assert!(
        matches!(result, Err(SandboxError::OutOfMemory)),
        "{result:?}"
    );
}

#[test]
fn odd_folder_names_work() {
    let assert_plate = |project: &Project| {
        let reply = project.run(&plate(), Limits::default()).unwrap();
        assert_eq!(
            reply["report"]["total_size"],
            json!([60.0, 40.0, 6.0]),
            "{reply}"
        );
        assert!(project.job_dir.join("model.glb").exists());
    };
    // The engine is installed under the user's folder too.
    let odd = TempDir::new_in(env!("CARGO_TARGET_TMPDIR")).unwrap();
    let odd_engine = odd.path().join(r"vlad. é test\engine");
    link_tree(&engine_dir(), &odd_engine);
    let mut project = Project::in_folder("odd", r"vlad. é test\job");
    project.engine_dir = odd_engine;
    assert_plate(&project);

    // Windows leaves out a dot at the end of a name, so "vlad." is the folder "vlad".
    let mut project = Project::in_folder("odd", r"vlad.\job");
    assert!(project.job_dir.ends_with(r"vlad.\job"));
    assert_plate(&project);
    // The \\?\ form of the same folder, which fs::canonicalize returns.
    project.job_dir = fs::canonicalize(&project.job_dir).unwrap();
    assert!(project.job_dir.ends_with(r"vlad\job"));
    assert_plate(&project);

    // Only the \\?\ form can make a folder that really ends in a dot. Other programs cannot
    // open it, or they open its neighbour instead, so it is refused.
    project.job_dir.set_file_name("real dot.");
    fs::create_dir(&project.job_dir).unwrap();
    let result = project.run(&plate(), Limits::default());
    assert!(matches!(result, Err(SandboxError::Start(_))), "{result:?}");
}

/// Copies a folder tree with hard links, which is quick and takes no space.
fn link_tree(from: &Path, to: &Path) {
    fs::create_dir_all(to).unwrap();
    for entry in fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            link_tree(&entry.path(), &target);
        } else {
            fs::hard_link(entry.path(), target).unwrap();
        }
    }
}
