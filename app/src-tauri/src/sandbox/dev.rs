//! Mac and Linux only, for working on the app: runs designs WITHOUT any lock-down.
//! Never compiled into a Windows build.

use std::env;
use std::process::{Child, Command};
use std::thread::sleep;
use std::time::{Duration, Instant};

use super::{EXIT_LIMIT, Limits, SandboxError, WorkerCommand, WorkerPipes};

const SWITCH: &str = "FTCCAD_DEV_UNSAFE";

pub struct Process(Child);

pub fn start(
    cmd: &WorkerCommand,
    _limits: &Limits,
    pipes: WorkerPipes,
) -> Result<Process, SandboxError> {
    if env::var_os(SWITCH).is_none_or(|value| value != "1") {
        return Err(SandboxError::Unavailable(format!(
            "designs are only locked down on Windows; {SWITCH}=1 runs them unlocked"
        )));
    }
    Command::new(&cmd.python)
        .args(["-I", "-B", "-m", "ftccad_engine.worker"])
        .current_dir(&cmd.job_dir)
        .env_clear()
        .env("HOME", &cmd.job_dir)
        .env("TMPDIR", &cmd.job_dir)
        .stdin(pipes.stdin)
        .stdout(pipes.stdout)
        .stderr(pipes.stderr)
        .spawn()
        .map(Process)
        .map_err(|error| SandboxError::Start(format!("{}: {error}", cmd.python.display())))
}

impl Process {
    /// The exit code, or `None` if the process still runs after `limit` or was killed.
    pub fn wait(&mut self, limit: Duration) -> Option<i32> {
        let start = Instant::now();
        loop {
            match self.0.try_wait() {
                Ok(None) if start.elapsed() < limit => sleep(Duration::from_millis(10)),
                Ok(Some(status)) => return status.code(),
                _ => return None,
            }
        }
    }

    pub fn hit_memory_limit(&mut self) -> bool {
        false // there is no memory limit here
    }

    pub fn kill(&mut self) {
        let _ = self.0.kill();
        self.wait(EXIT_LIMIT);
    }
}

impl Drop for Process {
    fn drop(&mut self) {
        self.kill();
    }
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::os::unix::fs::PermissionsExt;
    use std::path::Path;
    use std::sync::{Mutex, MutexGuard, PoisonError};

    use serde_json::{Value, json};
    use tempfile::TempDir;

    use super::*;
    use crate::sandbox::{LockedWorker, MAX_LOG_BYTES, spawn};

    const PLATE: &str = r#"from build123d import *
SIZES = {"width": 60.0}
CONNECTIONS = []
POSES = {"start": {}, "extended": {}}
def build(s):
    return {"plate": Box(s["width"], 40, 6)}
"#;
    const READY: &str = "echo '{\"ready\": true}'\n";

    /// Holds the process-wide switch at one value for a whole test.
    struct Switch(#[allow(dead_code)] MutexGuard<'static, ()>);

    fn set_switch(value: Option<&str>) -> Switch {
        static LOCK: Mutex<()> = Mutex::new(());
        let guard = LOCK.lock().unwrap_or_else(PoisonError::into_inner);
        // SAFETY: every test that starts a worker holds LOCK, and nothing else in this
        // test program changes the environment or reads it without std.
        unsafe {
            match value {
                Some(value) => env::set_var(SWITCH, value),
                None => env::remove_var(SWITCH),
            }
        }
        Switch(guard)
    }

    fn command(python: &Path, job: &TempDir) -> WorkerCommand {
        WorkerCommand {
            python: python.into(),
            engine_dir: job.path().into(),
            project_id: "dev-test".into(),
            job_dir: job.path().into(),
        }
    }

    /// Starts a shell script in place of Python, to control exactly what the worker sends.
    fn fake_worker(job: &TempDir, script: &str, wall_time: Duration) -> LockedWorker {
        let program = job.path().join("fake-python");
        fs::write(&program, format!("#!/bin/sh\n{script}")).unwrap();
        fs::set_permissions(&program, fs::Permissions::from_mode(0o700)).unwrap();
        spawn(
            &command(&program, job),
            Limits {
                wall_time,
                ..Limits::default()
            },
        )
        .unwrap()
    }

    const LONG: Duration = Duration::from_secs(60);

    fn is_running(pid: &str) -> bool {
        Command::new("kill")
            .args(["-0", pid.trim()])
            .output()
            .unwrap()
            .status
            .success()
    }

    #[test]
    fn unlocked_designs_need_the_switch() {
        let job = TempDir::new().unwrap();
        for value in [None, Some(""), Some("0"), Some("true")] {
            let _switch = set_switch(value);
            let result = spawn(&command(Path::new("/bin/sh"), &job), Limits::default());
            assert!(
                matches!(result, Err(SandboxError::Unavailable(_))),
                "switch {value:?}"
            );
        }
    }

    #[test]
    fn plate_runs_with_the_switch() {
        let python = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../engine/.venv/bin/python");
        assert!(
            python.exists(),
            "make engine/.venv with the engine installed first"
        );
        let _switch = set_switch(Some("1"));
        let job = TempDir::new().unwrap();
        let mut worker = spawn(&command(&python, &job), Limits::default()).unwrap();
        let log = worker.log();
        worker
            .wait_ready()
            .unwrap_or_else(|error| panic!("{error:?}\n{}", log.text()));
        let request = json!({"op": "run", "source": PLATE, "sizes": null, "out_dir": job.path()});
        let reply: Value =
            serde_json::from_str(&worker.request(&request.to_string()).unwrap()).unwrap();
        assert_eq!(
            reply["report"]["total_size"],
            json!([60.0, 40.0, 6.0]),
            "{reply}"
        );
        assert!(job.path().join("model.glb").exists());
    }

    #[test]
    fn bad_project_ids_do_not_start() {
        let _switch = set_switch(Some("1"));
        let job = TempDir::new().unwrap();
        for id in ["", "..", "a/b", r"a\b", "a b", "a.b", "é", &"a".repeat(41)] {
            let cmd = WorkerCommand {
                project_id: id.into(),
                ..command(Path::new("/bin/sh"), &job)
            };
            assert!(
                matches!(spawn(&cmd, Limits::default()), Err(SandboxError::Start(_))),
                "{id:?}"
            );
        }
    }

    #[test]
    fn request_is_sent_as_one_line_without_the_apps_environment() {
        let _switch = set_switch(Some("1"));
        let job = TempDir::new().unwrap();
        let script = format!(r#"{READY}read -r line; echo "$line|$FTCCAD_DEV_UNSAFE|$HOME""#);
        let worker = fake_worker(&job, &script, LONG);
        let reply = worker.request("{\n\"op\":\r\n\"run\"}").unwrap();
        assert_eq!(
            reply,
            format!("{{ \"op\":  \"run\"}}||{}", job.path().display())
        );
    }

    #[test]
    fn a_lot_of_output_does_not_block_and_the_log_keeps_the_end() {
        let _switch = set_switch(Some("1"));
        let job = TempDir::new().unwrap();
        let script = format!(
            "{READY}read -r line; head -c 3000000 /dev/zero | tr '\\0' 'x' >&2; echo THE END >&2; exit 3"
        );
        let worker = fake_worker(&job, &script, LONG);
        let log = worker.log();
        assert!(matches!(
            worker.request("{}"),
            Err(SandboxError::Crashed(Some(3)))
        ));
        assert_eq!(log.text().len(), MAX_LOG_BYTES);
        assert!(log.text().ends_with("xTHE END\n"));
    }

    #[test]
    fn the_log_is_complete_after_a_normal_reply() {
        let _switch = set_switch(Some("1"));
        let job = TempDir::new().unwrap();
        let script = format!("{READY}read -r line; echo THE END >&2; echo '{{}}'");
        let worker = fake_worker(&job, &script, LONG);
        let log = worker.log();
        // Holding the log keeps its reader busy until after the reply has arrived.
        let (held, is_held) = std::sync::mpsc::channel();
        let holder = std::thread::spawn({
            let log = worker.log();
            move || {
                let _guard = log.0.lock().unwrap();
                held.send(()).unwrap();
                sleep(Duration::from_millis(500));
                Instant::now()
            }
        });
        is_held.recv().unwrap();
        assert_eq!(worker.request("{}").unwrap(), "{}");
        let returned = Instant::now();
        assert!(
            returned > holder.join().unwrap(),
            "request did not wait for the log"
        );
        assert_eq!(log.text(), "THE END\n");
    }

    #[test]
    fn unusable_output_is_a_crash() {
        let _switch = set_switch(Some("1"));
        for (name, script) in [
            ("not ready", "echo hello; sleep 60".to_string()),
            ("no reply", format!("{READY}read -r line")),
            ("half a line", format!("{READY}read -r line; printf '{{}}'")),
            (
                "not UTF-8",
                format!("{READY}read -r line; printf '\\377\\n'; sleep 60"),
            ),
            (
                "too long",
                format!("{READY}read -r line; head -c 17000000 /dev/zero | tr '\\0' 'x'; echo"),
            ),
        ] {
            let job = TempDir::new().unwrap();
            let result = fake_worker(&job, &script, LONG).request("{}");
            assert!(
                matches!(result, Err(SandboxError::Crashed(_))),
                "{name}: {result:?}"
            );
        }
    }

    #[test]
    fn a_stuck_worker_is_stopped() {
        let _switch = set_switch(Some("1"));
        let job = TempDir::new().unwrap();
        // It never reads the request, which is larger than a pipe can hold.
        let script = format!("echo $$ > pid\n{READY}while :; do :; done");
        let worker = fake_worker(&job, &script, Duration::from_secs(1));
        let request = "x".repeat(1_000_000);
        assert!(matches!(
            worker.request(&request),
            Err(SandboxError::TimedOut)
        ));
        assert!(!is_running(
            &fs::read_to_string(job.path().join("pid")).unwrap()
        ));
    }

    #[test]
    fn dropping_a_worker_ends_it() {
        let _switch = set_switch(Some("1"));
        let job = TempDir::new().unwrap();
        let mut worker = fake_worker(
            &job,
            &format!("echo $$ > pid\n{READY}while :; do :; done"),
            LONG,
        );
        worker.wait_ready().unwrap();
        let pid = fs::read_to_string(job.path().join("pid")).unwrap();
        assert!(is_running(&pid));
        drop(worker);
        assert!(!is_running(&pid));
    }
}
