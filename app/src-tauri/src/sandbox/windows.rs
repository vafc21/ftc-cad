//! Windows lock-down. Not written yet: the lock-down tests must fail first.

use std::time::Duration;

use super::{Limits, SandboxError, WorkerCommand, WorkerPipes};

pub struct Process;

impl Process {
    pub fn wait(&mut self, _limit: Duration) -> Option<i32> {
        None
    }

    pub fn hit_memory_limit(&mut self) -> bool {
        false
    }

    pub fn kill(&mut self) {}
}

pub fn start(_cmd: &WorkerCommand, _limits: &Limits, _pipes: WorkerPipes) -> Result<Process, SandboxError> {
    Err(SandboxError::Unavailable("the Windows lock-down is not written yet".into()))
}
