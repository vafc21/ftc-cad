//! The Windows lock-down. The worker runs in
//! - an AppContainer without any capability: Windows lets it use only what is open to all
//!   app packages or to this project's own profile, and no network;
//! - a Job Object: one process, limited memory, no look at other windows or the clipboard, and
//!   it ends together with the app.

use std::ffi::{OsStr, OsString, c_void};
use std::fs;
use std::marker::PhantomData;
use std::mem::size_of;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::path::{Component, Path, PathBuf, Prefix};
use std::ptr;
use std::time::Duration;

use windows::Win32::Foundation::{
    ERROR_ALREADY_EXISTS, ERROR_NOT_SUPPORTED, HANDLE, HANDLE_FLAG_INHERIT, HLOCAL,
    INVALID_HANDLE_VALUE, SetHandleInformation, WAIT_OBJECT_0,
};
use windows::Win32::Security::Authorization::{
    EXPLICIT_ACCESS_W, GRANT_ACCESS, GetNamedSecurityInfoW, SE_FILE_OBJECT, SetEntriesInAclW,
    SetNamedSecurityInfoW, TRUSTEE_IS_SID, TRUSTEE_W,
};
use windows::Win32::Security::Isolation::{
    CreateAppContainerProfile, DeriveAppContainerSidFromAppContainerName,
};
use windows::Win32::Security::{
    ACCESS_ALLOWED_ACE, ACL, CONTAINER_INHERIT_ACE, CreateWellKnownSid, DACL_SECURITY_INFORMATION,
    EqualSid, FreeSid, GENERIC_MAPPING, GetAce, INHERIT_ONLY_ACE, InitializeSecurityDescriptor,
    MapGenericMask, OBJECT_INHERIT_ACE, PSECURITY_DESCRIPTOR, PSID, SECURITY_CAPABILITIES,
    SECURITY_DESCRIPTOR, SECURITY_MAX_SID_SIZE, SUB_CONTAINERS_AND_OBJECTS_INHERIT,
    SetFileSecurityW, SetSecurityDescriptorDacl, WinBuiltinAnyPackageSid,
};
use windows::Win32::Storage::FileSystem::{
    FILE_ALL_ACCESS, FILE_GENERIC_EXECUTE, FILE_GENERIC_READ, FILE_GENERIC_WRITE, WRITE_DAC,
    WRITE_OWNER,
};
use windows::Win32::System::IO::{CreateIoCompletionPort, GetQueuedCompletionStatus};
use windows::Win32::System::JobObjects::{
    CreateJobObjectW, JOB_OBJECT_LIMIT_ACTIVE_PROCESS, JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION,
    JOB_OBJECT_LIMIT_JOB_MEMORY, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOB_OBJECT_UILIMIT_DESKTOP,
    JOB_OBJECT_UILIMIT_DISPLAYSETTINGS, JOB_OBJECT_UILIMIT_EXITWINDOWS,
    JOB_OBJECT_UILIMIT_GLOBALATOMS, JOB_OBJECT_UILIMIT_HANDLES, JOB_OBJECT_UILIMIT_READCLIPBOARD,
    JOB_OBJECT_UILIMIT_SYSTEMPARAMETERS, JOB_OBJECT_UILIMIT_WRITECLIPBOARD,
    JOBOBJECT_ASSOCIATE_COMPLETION_PORT, JOBOBJECT_BASIC_UI_RESTRICTIONS,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOBOBJECTINFOCLASS,
    JobObjectAssociateCompletionPortInformation, JobObjectBasicUIRestrictions,
    JobObjectExtendedLimitInformation, SetInformationJobObject, TerminateJobObject,
};
use windows::Win32::System::SystemInformation::GetSystemWindowsDirectoryW;
use windows::Win32::System::SystemServices::{
    ACCESS_ALLOWED_ACE_TYPE, JOB_OBJECT_MSG_JOB_MEMORY_LIMIT, SECURITY_DESCRIPTOR_REVISION,
};
use windows::Win32::System::Threading::{
    CREATE_UNICODE_ENVIRONMENT, CreateProcessW, DETACHED_PROCESS, DeleteProcThreadAttributeList,
    EXTENDED_STARTUPINFO_PRESENT, GetExitCodeProcess, InitializeProcThreadAttributeList,
    LPPROC_THREAD_ATTRIBUTE_LIST, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
    PROC_THREAD_ATTRIBUTE_JOB_LIST, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
    PROCESS_INFORMATION, STARTF_USESTDHANDLES, STARTUPINFOEXW, UpdateProcThreadAttribute,
    WaitForSingleObject,
};
use windows::core::{Error, HSTRING, Owned, PCWSTR, PWSTR, Result};

use super::{EXIT_LIMIT, Limits, SandboxError, WorkerCommand, WorkerPipes};

const READ_AND_RUN: u32 = FILE_GENERIC_READ.0 | FILE_GENERIC_EXECUTE.0;
/// Windows gives an AppContainer process its own TEMP and TMP, in a folder that does not exist.
/// This points them back to the job folder, and then starts the worker as `-m` would.
const RUN_WORKER: &str = "import os, runpy; os.environ.update(TEMP=os.getcwd(), TMP=os.getcwd()); \
    runpy.run_module('ftccad_engine.worker', run_name='__main__')";
/// Everything except changing who has access. With that, a design could lock the user out.
const FULL: u32 = FILE_ALL_ACCESS.0 & !(WRITE_DAC.0 | WRITE_OWNER.0);

pub fn start(
    cmd: &WorkerCommand,
    limits: &Limits,
    pipes: WorkerPipes,
) -> std::result::Result<Process, SandboxError> {
    let failed =
        |step: &'static str| move |error: Error| SandboxError::Start(format!("{step}: {error}"));
    let python = classic_path(&cmd.python)?;
    let engine_dir = classic_path(&cmd.engine_dir)?;
    let job_dir = classic_path(&cmd.job_dir)?;
    if fs::symlink_metadata(&job_dir).is_ok_and(|data| data.is_symlink()) {
        // Opening it to the design would open the place it leads to.
        return Err(SandboxError::Start("the job folder is a link".into()));
    }
    let profile = Profile::open(&cmd.project_id)
        .map_err(|error| SandboxError::Unavailable(format!("AppContainer profile: {error}")))?;
    share_engine(&engine_dir).map_err(failed("permissions of the engine folder"))?;
    open_job_dir(&job_dir, profile.0).map_err(failed("permissions of the job folder"))?;
    let (job, memory_messages) = limited_job(limits).map_err(failed("job object"))?;
    let process =
        start_process(&python, &job_dir, &profile, &job, &pipes).map_err(failed("process"))?;
    Ok(Process {
        job,
        memory_messages,
        process,
    })
}

/// The path in the form that Python and other programs understand: from a drive letter and
/// without the `\\?\` prefix. Refused if that form does not lead to the same place.
fn classic_path(path: &Path) -> std::result::Result<PathBuf, SandboxError> {
    let refused = |reason: &str| SandboxError::Start(format!("{}: {reason}", path.display()));
    let classic = match path.components().next() {
        Some(Component::Prefix(prefix)) if path.has_root() => match prefix.kind() {
            Prefix::Disk(_) => path.to_path_buf(),
            Prefix::VerbatimDisk(_) => {
                let wide: Vec<u16> = path.as_os_str().encode_wide().skip(r"\\?\".len()).collect();
                OsString::from_wide(&wide).into()
            }
            _ => return Err(refused("not on a drive of this computer")),
        },
        _ => return Err(refused("not a full path")),
    };
    let real = |path: &Path| fs::canonicalize(path).map_err(|error| refused(&error.to_string()));
    if real(path)? != real(&classic)? {
        return Err(refused("folder names cannot end in a dot or a space"));
    }
    Ok(classic)
}

/// The identity of one project's AppContainer.
struct Profile(PSID);

impl Profile {
    fn open(project_id: &str) -> Result<Profile> {
        let name = HSTRING::from(format!("FtcCad.{project_id}"));
        // SAFETY: the strings are valid, and the returned SID is freed once, in `drop`.
        unsafe {
            match CreateAppContainerProfile(&name, &name, &name, None) {
                Err(error) if error.code() == ERROR_ALREADY_EXISTS.to_hresult() => {
                    DeriveAppContainerSidFromAppContainerName(&name)
                }
                result => result,
            }
            .map(Profile)
        }
    }
}

impl Drop for Profile {
    fn drop(&mut self) {
        // SAFETY: both functions in `open` return a SID that the caller frees with FreeSid.
        unsafe { FreeSid(self.0) };
    }
}

/// Lets all app packages read and run the engine. This also changes the files already there,
/// which takes a while, but only the first time.
fn share_engine(folder: &Path) -> Result<()> {
    let folder = HSTRING::from(folder);
    let mut all_packages = all_app_packages()?;
    // SAFETY: `all_packages` holds a valid SID, and `list` lives until the call is done.
    unsafe {
        if let Some(list) = AccessList::with(
            &folder,
            PSID(all_packages.as_mut_ptr().cast()),
            READ_AND_RUN,
        )? {
            let (kind, what) = (SE_FILE_OBJECT, DACL_SECURITY_INFORMATION);
            SetNamedSecurityInfoW(&folder, kind, what, None, None, Some(list.acl()), None).ok()?;
        }
    }
    Ok(())
}

/// The SID of "ALL APPLICATION PACKAGES".
fn all_app_packages() -> Result<[u32; SECURITY_MAX_SID_SIZE as usize / size_of::<u32>()]> {
    let mut sid = [0; SECURITY_MAX_SID_SIZE as usize / size_of::<u32>()];
    let mut size = SECURITY_MAX_SID_SIZE;
    // SAFETY: the buffer has the largest size that a SID can have.
    unsafe {
        CreateWellKnownSid(
            WinBuiltinAnyPackageSid,
            None,
            Some(PSID(sid.as_mut_ptr().cast())),
            &mut size,
        )?
    };
    Ok(sid)
}

/// Gives this project's profile its job folder. Only the folder itself is changed and new files
/// inherit it: walking through the files could follow a link that an earlier design left there.
fn open_job_dir(folder: &Path, profile: PSID) -> Result<()> {
    let folder = HSTRING::from(folder);
    // SAFETY: `descriptor` only points to `list`, and both live until the call is done.
    unsafe {
        if let Some(list) = AccessList::with(&folder, profile, FULL)? {
            let mut descriptor = SECURITY_DESCRIPTOR::default();
            let pointer = PSECURITY_DESCRIPTOR((&raw mut descriptor).cast());
            InitializeSecurityDescriptor(pointer, SECURITY_DESCRIPTOR_REVISION)?;
            SetSecurityDescriptorDacl(pointer, true, Some(list.acl()), false)?;
            SetFileSecurityW(&folder, DACL_SECURITY_INFORMATION, pointer).ok()?;
        }
    }
    Ok(())
}

/// An access list allocated by Windows.
struct AccessList(Owned<HLOCAL>);

impl AccessList {
    fn acl(&self) -> *const ACL {
        self.0.0.cast()
    }

    /// The folder's access list with `access` added for `sid`, also for new files and folders
    /// in it. `None` if it already says so, which keeps repeated starts from adding anything.
    ///
    /// # Safety
    /// `sid` must point to a valid SID.
    unsafe fn with(folder: &HSTRING, sid: PSID, access: u32) -> Result<Option<AccessList>> {
        let mut current: *mut ACL = ptr::null_mut();
        let mut descriptor = PSECURITY_DESCRIPTOR::default();
        // SAFETY: `current` points into `descriptor`, which is freed when this returns. Windows
        // copies `sid` and `current` into the new list, which the returned value frees.
        unsafe {
            GetNamedSecurityInfoW(
                folder,
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION,
                None,
                None,
                Some(&mut current),
                None,
                &mut descriptor,
            )
            .ok()?;
            let _descriptor = Owned::new(HLOCAL(descriptor.0));
            if current.is_null() {
                return Err(Error::new(
                    ERROR_NOT_SUPPORTED.to_hresult(),
                    "this folder has no access list",
                ));
            }
            if allows(current, sid, access)? {
                return Ok(None);
            }
            let entry = EXPLICIT_ACCESS_W {
                grfAccessPermissions: access,
                grfAccessMode: GRANT_ACCESS,
                grfInheritance: SUB_CONTAINERS_AND_OBJECTS_INHERIT,
                Trustee: TRUSTEE_W {
                    TrusteeForm: TRUSTEE_IS_SID,
                    ptstrName: PWSTR(sid.0.cast()),
                    ..Default::default()
                },
            };
            let mut list: *mut ACL = ptr::null_mut();
            SetEntriesInAclW(Some(&[entry]), Some(current), &mut list).ok()?;
            Ok(Some(AccessList(Owned::new(HLOCAL(list.cast())))))
        }
    }
}

/// Whether `list` gives `sid` this access to the folder itself and to new files and folders in
/// it. These can be two entries, as in Program Files.
///
/// # Safety
/// `list` and `sid` must point to a valid access list and SID.
unsafe fn allows(list: *const ACL, sid: PSID, access: u32) -> Result<bool> {
    let generic = GENERIC_MAPPING {
        GenericRead: FILE_GENERIC_READ.0,
        GenericWrite: FILE_GENERIC_WRITE.0,
        GenericExecute: FILE_GENERIC_EXECUTE.0,
        GenericAll: FILE_ALL_ACCESS.0,
    };
    let inherited = OBJECT_INHERIT_ACE.0 | CONTAINER_INHERIT_ACE.0;
    let (mut here, mut inside) = (false, false);
    // SAFETY: the index stays below the list's own count, and every entry of the checked type
    // has the layout of ACCESS_ALLOWED_ACE with its SID starting at `SidStart`.
    unsafe {
        for index in 0..u32::from((*list).AceCount) {
            let mut entry: *mut c_void = ptr::null_mut();
            GetAce(list, index, &mut entry)?;
            let entry: *const ACCESS_ALLOWED_ACE = entry.cast();
            let header = (*entry).Header;
            if u32::from(header.AceType) != ACCESS_ALLOWED_ACE_TYPE {
                continue;
            }
            let entry_sid = PSID((&raw const (*entry).SidStart).cast_mut().cast());
            let mut mask = (*entry).Mask;
            MapGenericMask(&mut mask, &generic);
            if EqualSid(entry_sid, sid).is_err() || mask & access != access {
                continue;
            }
            let flags = u32::from(header.AceFlags);
            here |= flags & INHERIT_ONLY_ACE.0 == 0;
            inside |= flags & inherited == inherited;
        }
    }
    Ok(here && inside)
}

/// A job with our limits, and the port that receives its "out of memory" messages.
fn limited_job(limits: &Limits) -> Result<(OwnedHandle, OwnedHandle)> {
    let mut job_limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
    job_limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        | JOB_OBJECT_LIMIT_JOB_MEMORY
        | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION; // no "has stopped working" window
    job_limits.BasicLimitInformation.ActiveProcessLimit = 1;
    job_limits.JobMemoryLimit = usize::try_from(limits.memory_bytes).unwrap_or(usize::MAX);
    // SAFETY: both handles are new and owned here alone.
    let (job, port) = unsafe {
        (
            OwnedHandle::from_raw_handle(CreateJobObjectW(None, PCWSTR::null())?.0),
            OwnedHandle::from_raw_handle(
                CreateIoCompletionPort(INVALID_HANDLE_VALUE, None, 0, 1)?.0,
            ),
        )
    };
    // Without these, a design could read the titles of the user's open windows.
    let desktop_limits = JOBOBJECT_BASIC_UI_RESTRICTIONS {
        UIRestrictionsClass: JOB_OBJECT_UILIMIT_HANDLES
            | JOB_OBJECT_UILIMIT_READCLIPBOARD
            | JOB_OBJECT_UILIMIT_WRITECLIPBOARD
            | JOB_OBJECT_UILIMIT_SYSTEMPARAMETERS
            | JOB_OBJECT_UILIMIT_DISPLAYSETTINGS
            | JOB_OBJECT_UILIMIT_GLOBALATOMS
            | JOB_OBJECT_UILIMIT_DESKTOP
            | JOB_OBJECT_UILIMIT_EXITWINDOWS,
    };
    let messages = JOBOBJECT_ASSOCIATE_COMPLETION_PORT {
        CompletionKey: ptr::null_mut(),
        CompletionPort: handle(&port),
    };
    set_job(&job, JobObjectExtendedLimitInformation, &job_limits)?;
    set_job(&job, JobObjectBasicUIRestrictions, &desktop_limits)?;
    set_job(&job, JobObjectAssociateCompletionPortInformation, &messages)?;
    Ok((job, port))
}

fn set_job<T>(job: &OwnedHandle, class: JOBOBJECTINFOCLASS, value: &T) -> Result<()> {
    // SAFETY: `value` is valid for its own size. Windows checks that the size fits the class.
    unsafe {
        SetInformationJobObject(
            handle(job),
            class,
            ptr::from_ref(value).cast(),
            size_of::<T>() as u32,
        )
    }
}

fn handle(owner: &impl AsRawHandle) -> HANDLE {
    HANDLE(owner.as_raw_handle())
}

fn start_process(
    python: &Path,
    job_dir: &Path,
    profile: &Profile,
    job: &OwnedHandle,
    pipes: &WorkerPipes,
) -> Result<OwnedHandle> {
    let capabilities = SECURITY_CAPABILITIES {
        AppContainerSid: profile.0,
        ..Default::default()
    };
    let jobs = [handle(job)];
    let inherited = [
        handle(&pipes.stdin),
        handle(&pipes.stdout),
        handle(&pipes.stderr),
    ];
    for pipe in inherited {
        // SAFETY: the pipe is open for as long as `pipes` is borrowed.
        unsafe { SetHandleInformation(pipe, HANDLE_FLAG_INHERIT.0, HANDLE_FLAG_INHERIT)? };
    }
    let mut attributes = Attributes::new(3)?;
    attributes.set(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, &capabilities)?;
    attributes.set(PROC_THREAD_ATTRIBUTE_JOB_LIST, &jobs)?; // in the job before any code runs
    attributes.set(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &inherited)?; // nothing else is inherited

    let mut startup = STARTUPINFOEXW {
        lpAttributeList: attributes.list(),
        ..Default::default()
    };
    startup.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = inherited[0];
    startup.StartupInfo.hStdOutput = inherited[1];
    startup.StartupInfo.hStdError = inherited[2];

    // -I: without the user's Python settings. -B: no bytecode files, the engine is read-only.
    let mut command_line = OsString::from("\"");
    command_line.push(python);
    command_line.push("\" -I -B -c \"");
    command_line.push(RUN_WORKER);
    command_line.push("\"");
    let mut command_line: Vec<u16> = command_line.encode_wide().chain([0]).collect();
    let environment = environment(job_dir)?;
    // DETACHED_PROCESS: no console, so no window.
    let flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | DETACHED_PROCESS;
    let mut started = PROCESS_INFORMATION::default();
    // SAFETY: every pointer refers to a local that outlives the call; the command line is
    // writable and both it and the environment end in zero. The two new handles are owned here.
    unsafe {
        CreateProcessW(
            &HSTRING::from(python),
            Some(PWSTR(command_line.as_mut_ptr())),
            None,
            None,
            true,
            flags,
            Some(environment.as_ptr().cast()),
            &HSTRING::from(job_dir),
            &startup.StartupInfo,
            &mut started,
        )?;
        drop(OwnedHandle::from_raw_handle(started.hThread.0));
        Ok(OwnedHandle::from_raw_handle(started.hProcess.0))
    }
}

/// The worker's whole environment: what Windows and Python need, and nothing of the app's own,
/// which could hold secrets. The job folder also serves as home folder.
fn environment(job_dir: &Path) -> Result<Vec<u16>> {
    let mut buffer = [0u16; 260];
    // SAFETY: the buffer is writable for the length that the slice carries.
    let length = unsafe { GetSystemWindowsDirectoryW(Some(&mut buffer)) } as usize;
    if length < 2 || length > buffer.len() {
        return Err(Error::from_thread());
    }
    let windows = OsString::from_wide(&buffer[..length]);
    let drive = OsString::from_wide(&buffer[..2]);
    let job_dir = job_dir.as_os_str();
    let variables: [(&str, &OsStr); 7] = [
        ("LOCALAPPDATA", job_dir), // CreateProcessW fails for an AppContainer without it
        ("SystemDrive", &drive),
        ("SystemRoot", &windows),
        ("TEMP", job_dir),
        ("TMP", job_dir),
        ("USERPROFILE", job_dir),
        ("windir", &windows),
    ];
    let mut block = Vec::new();
    for (name, value) in variables {
        block.extend(
            name.encode_utf16()
                .chain([u16::from(b'=')])
                .chain(value.encode_wide())
                .chain([0]),
        );
    }
    block.push(0);
    Ok(block)
}

/// Extra settings for `CreateProcessW`. It borrows the values, which Windows reads only when
/// the process is created.
struct Attributes<'a> {
    buffer: Vec<usize>,
    values: PhantomData<&'a ()>,
}

impl<'a> Attributes<'a> {
    fn new(count: u32) -> Result<Attributes<'a>> {
        let mut size = 0;
        // SAFETY: the first call only reports the size, which the buffer of the second call has.
        unsafe {
            let _ = InitializeProcThreadAttributeList(None, count, None, &mut size);
            let mut buffer = vec![0usize; size.div_ceil(size_of::<usize>())];
            let list = LPPROC_THREAD_ATTRIBUTE_LIST(buffer.as_mut_ptr().cast());
            InitializeProcThreadAttributeList(Some(list), count, None, &mut size)?;
            Ok(Attributes {
                buffer,
                values: PhantomData,
            })
        }
    }

    fn list(&mut self) -> LPPROC_THREAD_ATTRIBUTE_LIST {
        LPPROC_THREAD_ATTRIBUTE_LIST(self.buffer.as_mut_ptr().cast())
    }

    fn set<T>(&mut self, attribute: u32, value: &'a T) -> Result<()> {
        // SAFETY: the list was initialized in `new`, and `value` outlives it.
        unsafe {
            let pointer = ptr::from_ref(value).cast();
            UpdateProcThreadAttribute(
                self.list(),
                0,
                attribute as usize,
                Some(pointer),
                size_of::<T>(),
                None,
                None,
            )
        }
    }
}

impl Drop for Attributes<'_> {
    fn drop(&mut self) {
        // SAFETY: the list was initialized in `new` and is not used after this.
        unsafe { DeleteProcThreadAttributeList(self.list()) };
    }
}

/// A running worker. Dropping it ends the process; so does the end of the app, because that
/// closes the only handle to the job.
pub struct Process {
    job: OwnedHandle,
    memory_messages: OwnedHandle,
    process: OwnedHandle,
}

impl Process {
    /// The exit code, or `None` if the process still runs after `limit`.
    pub fn wait(&mut self, limit: Duration) -> Option<i32> {
        let mut code = 0;
        // SAFETY: the process handle is open for as long as `self` lives.
        unsafe {
            if WaitForSingleObject(handle(&self.process), limit.as_millis() as u32) != WAIT_OBJECT_0
            {
                return None;
            }
            GetExitCodeProcess(handle(&self.process), &mut code).ok()?;
        }
        Some(code as i32)
    }

    /// Whether the worker was ever refused memory because of the limit.
    pub fn hit_memory_limit(&mut self) -> bool {
        let (mut message, mut key, mut data) = (0, 0, ptr::null_mut());
        // SAFETY: the port is open for as long as `self` lives. For job messages `data` is a
        // process id and not a pointer; it is not used.
        unsafe {
            while GetQueuedCompletionStatus(
                handle(&self.memory_messages),
                &mut message,
                &mut key,
                &mut data,
                0,
            )
            .is_ok()
            {
                if message == JOB_OBJECT_MSG_JOB_MEMORY_LIMIT {
                    return true;
                }
            }
        }
        false
    }

    /// Ends the process and waits until it is gone.
    pub fn kill(&mut self) {
        // SAFETY: the job handle is open for as long as `self` lives.
        let _ = unsafe { TerminateJobObject(handle(&self.job), 1) };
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
    use super::*;

    #[test]
    fn repeated_starts_do_not_grow_the_access_lists() {
        let folder = tempfile::TempDir::new().unwrap();
        let path = HSTRING::from(folder.path());
        let profile = Profile::open("test-access-lists").unwrap();
        // SAFETY: the profile's SID is valid.
        let missing = || {
            unsafe { AccessList::with(&path, profile.0, FULL) }
                .unwrap()
                .is_some()
        };
        assert!(missing());
        open_job_dir(folder.path(), profile.0).unwrap();
        assert!(!missing());
        share_engine(folder.path()).unwrap();
        assert!(!missing());
    }

    #[test]
    fn a_half_set_engine_folder_is_repaired() {
        let folder = tempfile::TempDir::new().unwrap();
        let inside = folder.path().join("Lib");
        fs::create_dir(&inside).unwrap();
        let mut sid = all_app_packages().unwrap();
        let all_packages = PSID(sid.as_mut_ptr().cast());
        // The folder has its entry, but the change never got to what is inside.
        open_job_dir(folder.path(), all_packages).unwrap();
        let missing = |folder: &Path| {
            let folder = HSTRING::from(folder);
            // SAFETY: the SID is valid.
            unsafe { AccessList::with(&folder, all_packages, READ_AND_RUN) }
                .unwrap()
                .is_some()
        };
        assert!(!missing(folder.path()) && missing(&inside));
        share_engine(folder.path()).unwrap();
        assert!(!missing(&inside), "the engine stays broken");
    }

    #[test]
    fn a_link_is_refused_as_job_folder() {
        let folder = tempfile::TempDir::new().unwrap();
        let (target, link) = (folder.path().join("target"), folder.path().join("link"));
        fs::create_dir(&target).unwrap();
        let made = std::process::Command::new("cmd")
            .args(["/c", "mklink", "/J"])
            .args([&link, &target])
            .output()
            .unwrap();
        assert!(made.status.success(), "{made:?}");
        let cmd = WorkerCommand {
            python: target.clone(),
            engine_dir: target.clone(),
            project_id: "test-link".into(),
            job_dir: link,
        };
        let result = crate::sandbox::spawn(&cmd, Limits::default()).map(|_| ());
        assert!(
            matches!(&result, Err(SandboxError::Start(reason)) if reason.contains("link")),
            "{result:?}"
        );
    }

    #[test]
    fn program_files_needs_no_change() {
        // So an engine installed there works without administrator rights.
        let folder = HSTRING::from(std::env::var_os("ProgramFiles").unwrap().as_os_str());
        let mut all_packages = all_app_packages().unwrap();
        // SAFETY: the SID is valid.
        let list = unsafe {
            AccessList::with(
                &folder,
                PSID(all_packages.as_mut_ptr().cast()),
                READ_AND_RUN,
            )
        };
        assert!(list.unwrap().is_none());
    }
}
