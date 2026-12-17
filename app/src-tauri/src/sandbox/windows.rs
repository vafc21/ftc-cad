//! The Windows lock-down. The worker runs in
//! - an AppContainer of the stricter kind ("less privileged"): it is left out of "all app
//!   packages", so Windows lets it use only what is open to all *restricted* app packages, to
//!   this project's own profile, or to one of its `CAPABILITIES`. None of them is the network;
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
    ERROR_ALREADY_EXISTS, ERROR_NOT_SUPPORTED, HANDLE, HANDLE_FLAG_INHERIT, HANDLE_FLAGS, HLOCAL,
    INVALID_HANDLE_VALUE, LocalFree, SetHandleInformation, WAIT_OBJECT_0,
};
use windows::Win32::Security::Authorization::{
    ACCESS_MODE, ConvertSidToStringSidW, EXPLICIT_ACCESS_W, GRANT_ACCESS, GetNamedSecurityInfoW,
    SE_FILE_OBJECT, SET_ACCESS, SetEntriesInAclW, TRUSTEE_IS_SID, TRUSTEE_W,
};
use windows::Win32::Security::Isolation::{
    CreateAppContainerProfile, DeriveAppContainerSidFromAppContainerName, GetAppContainerFolderPath,
};
use windows::Win32::Security::{
    ACCESS_ALLOWED_ACE, ACE_FLAGS, ACL, CopySid, DACL_SECURITY_INFORMATION, DeleteAce,
    DeriveCapabilitySidsFromName, EqualSid, FreeSid, GENERIC_MAPPING, GetAce, INHERIT_ONLY,
    InitializeSecurityDescriptor, MapGenericMask, NO_INHERITANCE, PSECURITY_DESCRIPTOR, PSID,
    SECURITY_CAPABILITIES, SECURITY_DESCRIPTOR, SECURITY_MAX_SID_SIZE, SID_AND_ATTRIBUTES,
    SUB_CONTAINERS_AND_OBJECTS_INHERIT, SetFileSecurityW, SetSecurityDescriptorDacl,
};
use windows::Win32::Storage::FileSystem::{
    FILE_ALL_ACCESS, FILE_GENERIC_EXECUTE, FILE_GENERIC_READ, FILE_GENERIC_WRITE, WRITE_DAC,
    WRITE_OWNER,
};
use windows::Win32::System::Com::CoTaskMemFree;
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
    ACCESS_ALLOWED_ACE_TYPE, JOB_OBJECT_MSG_JOB_MEMORY_LIMIT, SE_GROUP_ENABLED,
    SECURITY_DESCRIPTOR_REVISION,
};
use windows::Win32::System::Threading::{
    CREATE_UNICODE_ENVIRONMENT, CreateProcessW, DETACHED_PROCESS, DeleteProcThreadAttributeList,
    EXTENDED_STARTUPINFO_PRESENT, GetExitCodeProcess, InitializeProcThreadAttributeList,
    LPPROC_THREAD_ATTRIBUTE_LIST, PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY,
    PROC_THREAD_ATTRIBUTE_HANDLE_LIST, PROC_THREAD_ATTRIBUTE_JOB_LIST,
    PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, PROCESS_INFORMATION, STARTF_USESTDHANDLES,
    STARTUPINFOEXW, UpdateProcThreadAttribute, WaitForSingleObject,
};
use windows::core::{Error, HSTRING, Owned, PCWSTR, PWSTR, Result};

use super::{EXIT_LIMIT, Limits, SandboxError, WorkerCommand, WorkerPipes};

const READ_AND_RUN: u32 = FILE_GENERIC_READ.0 | FILE_GENERIC_EXECUTE.0;
/// Starts the worker as `-m` would, after two repairs:
/// - Windows gives an AppContainer process its own TEMP and TMP, in a folder that does not
///   exist. This points them back to the job folder.
/// - Python asks WMI for the Windows version. The lock-down refuses that, but only after about
///   two seconds. Without `_wmi`, Python uses its other way at once.
const RUN_WORKER: &str = "import os, runpy, sys; \
    os.environ.update(TEMP=os.getcwd(), TMP=os.getcwd()); sys.modules['_wmi'] = None; \
    runpy.run_module('ftccad_engine.worker', run_name='__main__')";
/// The rights that the engine cannot do without. Never add one that opens the network, drives
/// or the user's files.
/// - `registryRead`: reads the parts of the registry that Windows opens to app packages.
///   Without it, Python ends at its start with 0xC0000022 (access denied), and Windows does not
///   start the socket library that the engine's Python modules load. It also opens the user's
///   saved environment variables (`HKCU\Environment`); there is no smaller right.
const CAPABILITIES: [&str; 1] = ["registryRead"];
/// Leaves the worker out of "ALL APPLICATION PACKAGES". Not in the `windows` crate.
const PROCESS_CREATION_ALL_APPLICATION_PACKAGES_OPT_OUT: u32 = 1;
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
    refuse_link(&job_dir)?;
    let profile = Sid::of_project(&cmd.project_id)
        .map_err(|error| SandboxError::Unavailable(format!("AppContainer profile: {error}")))?;
    close_profile_folder(&profile).map_err(failed("permissions of the profile folder"))?;
    share_engine(&engine_dir).map_err(failed("permissions of the engine folder"))?;
    open_job_dir(&job_dir, &profile).map_err(failed("permissions of the job folder"))?;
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

/// Opening a link to the design would open the place it leads to.
fn refuse_link(folder: &Path) -> std::result::Result<(), SandboxError> {
    let reason = match fs::symlink_metadata(folder) {
        Ok(data) if !data.is_symlink() => return Ok(()),
        Ok(_) => "is a link".to_string(),
        Err(error) => error.to_string(),
    };
    Err(SandboxError::Start(format!(
        "{}: {reason}",
        folder.display()
    )))
}

/// The identity of an app package, or of all of them.
struct Sid([u32; SECURITY_MAX_SID_SIZE as usize / size_of::<u32>()]);

impl Sid {
    /// The AppContainer profile of one project. Windows makes it on first use.
    fn of_project(project_id: &str) -> Result<Sid> {
        let name = HSTRING::from(format!("FtcCad.{project_id}"));
        let mut copy = Sid(Default::default());
        // SAFETY: the strings are valid. Both functions return a SID that is freed once, with
        // FreeSid, after copying it into a buffer of the largest size that a SID can have.
        unsafe {
            let sid = match CreateAppContainerProfile(&name, &name, &name, None) {
                Err(error) if error.code() == ERROR_ALREADY_EXISTS.to_hresult() => {
                    DeriveAppContainerSidFromAppContainerName(&name)
                }
                result => result,
            }?;
            let copied = CopySid(SECURITY_MAX_SID_SIZE, PSID(copy.0.as_mut_ptr().cast()), sid);
            FreeSid(sid);
            copied?;
        }
        Ok(copy)
    }

    /// "ALL APPLICATION PACKAGES", which the worker opts out of, and "ALL RESTRICTED
    /// APPLICATION PACKAGES", which it is left with.
    fn app_packages() -> [Sid; 2] {
        // In memory: revision 1, two parts, authority 15, and then the parts (2 and 1 or 2).
        [1, 2].map(|group| {
            let mut sid = Sid(Default::default());
            sid.0[..4].copy_from_slice(&[0x0000_0201, 0x0F00_0000, 2, group]);
            sid
        })
    }

    /// A named right that an app package can be given.
    fn capability(name: &str) -> Result<Sid> {
        let (mut groups, mut sids) = (ptr::null_mut(), ptr::null_mut());
        let (mut group_count, mut count) = (0, 0);
        let mut copy = Sid(Default::default());
        // SAFETY: Windows allocates two lists of SIDs. Each SID and each list is freed once,
        // and the first capability is copied before that.
        unsafe {
            DeriveCapabilitySidsFromName(
                &HSTRING::from(name),
                &mut groups,
                &mut group_count,
                &mut sids,
                &mut count,
            )?;
            let copied = CopySid(
                SECURITY_MAX_SID_SIZE,
                PSID(copy.0.as_mut_ptr().cast()),
                *sids,
            );
            for (list, count) in [(groups, group_count), (sids, count)] {
                for index in 0..count as usize {
                    LocalFree(Some(HLOCAL((*list.add(index)).0)));
                }
                LocalFree(Some(HLOCAL(list.cast())));
            }
            copied?;
        }
        Ok(copy)
    }

    /// For Windows functions that only read it. Valid for as long as `self`.
    fn pointer(&self) -> PSID {
        PSID(self.0.as_ptr().cast_mut().cast())
    }
}

/// Windows gives every profile a folder of its own that it can write to. Designs must not have
/// one outside `job_dir`, so this takes the profile's access away before any design has run.
/// The folder itself stays, because it belongs to the registered profile.
fn close_profile_folder(profile: &Sid) -> Result<()> {
    let mut text = PWSTR::null();
    // SAFETY: both strings come from Windows, end in zero, and are freed once, in the way that
    // Windows asks for, after their last use.
    let folder = unsafe {
        ConvertSidToStringSidW(profile.pointer(), &mut text)?;
        let _text = Owned::new(HLOCAL(text.0.cast()));
        let path = GetAppContainerFolderPath(PCWSTR(text.0))?;
        let folder = PathBuf::from(OsString::from_wide(path.as_wide()));
        CoTaskMemFree(Some(path.0.cast_const().cast()));
        folder
    };
    // `folder` is `Packages\<name>\AC`, or is missing if someone deleted it. Designs cannot
    // make it again.
    match folder.parent() {
        Some(package) if package.exists() => remove_access(package, profile),
        _ => Ok(()),
    }
}

/// Removes what `sid` may do with this folder and with everything in it.
fn remove_access(path: &Path, sid: &Sid) -> Result<()> {
    let data = fs::symlink_metadata(path)?;
    if data.is_symlink() {
        return Ok(()); // never change the place that a link leads to
    }
    let name = HSTRING::from(path);
    let list = AccessList::of(&name)?;
    if list.remove(sid)? {
        list.set_on(&name)?;
    }
    if data.is_dir() {
        for entry in fs::read_dir(path)? {
            remove_access(&entry?.path(), sid)?;
        }
    }
    Ok(())
}

/// Lets app packages read and run the engine, also the restricted ones. Every file is changed, which takes a moment,
/// but only the first time.
///
/// The folder itself comes last. So its entries mean that the work was finished, and the next
/// start repairs one that was cut off. They are two separate entries, for the folder and for
/// new files in it, because a single one for both could also come from somewhere else and say
/// nothing about the files that are there.
fn share_engine(folder: &Path) -> Result<()> {
    let name = HSTRING::from(folder);
    let groups = Sid::app_packages();
    let list = AccessList::of(&name)?;
    let mut finished = true;
    for group in &groups {
        let entries = list.entries(group, READ_AND_RUN)?;
        finished &= entries.contains(&NO_INHERITANCE) && entries.iter().any(reaches_contents);
    }
    if finished {
        return Ok(());
    }
    share_contents(folder, &groups)?;
    let new_files = SUB_CONTAINERS_AND_OBJECTS_INHERIT | INHERIT_ONLY;
    let mut list = list;
    for group in &groups {
        list = list
            .with(group, READ_AND_RUN, SET_ACCESS, new_files)?
            .with(group, READ_AND_RUN, GRANT_ACCESS, NO_INHERITANCE)?;
    }
    list.set_on(&name)
}

/// Looks at every file. Windows can pass a folder's entry on to the contents by itself, but that
/// left them closed when the folder already had an entry, so it would not repair anything.
fn share_contents(folder: &Path, groups: &[Sid]) -> Result<()> {
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        let mut flags = NO_INHERITANCE;
        if entry.file_type()?.is_dir() {
            share_contents(&entry.path(), groups)?;
            flags = SUB_CONTAINERS_AND_OBJECTS_INHERIT;
        }
        let name = HSTRING::from(entry.path().as_path());
        let mut list = AccessList::of(&name)?;
        let mut changed = false;
        for group in groups {
            if !list.entries(group, READ_AND_RUN)?.iter().any(is_for_itself) {
                list = list.with(group, READ_AND_RUN, GRANT_ACCESS, flags)?;
                changed = true;
            }
        }
        if changed {
            list.set_on(&name)?;
        }
    }
    Ok(())
}

/// Gives this project's profile its job folder. Only the folder itself is changed and new files
/// inherit it: walking through the files could follow a link that an earlier design left there.
fn open_job_dir(folder: &Path, profile: &Sid) -> Result<()> {
    let folder = HSTRING::from(folder);
    let list = AccessList::of(&folder)?;
    let entries = list.entries(profile, FULL)?;
    if entries.iter().any(is_for_itself) && entries.iter().any(reaches_contents) {
        return Ok(());
    }
    let here_and_contents = SUB_CONTAINERS_AND_OBJECTS_INHERIT;
    list.with(profile, FULL, GRANT_ACCESS, here_and_contents)?
        .set_on(&folder)
}

/// Whether an entry with these flags counts for the file or folder that has it.
fn is_for_itself(flags: &ACE_FLAGS) -> bool {
    !flags.contains(INHERIT_ONLY)
}

/// Whether new files and folders inside inherit an entry with these flags.
fn reaches_contents(flags: &ACE_FLAGS) -> bool {
    flags.contains(SUB_CONTAINERS_AND_OBJECTS_INHERIT)
}

/// Says who may do what with a file or folder.
struct AccessList {
    /// Points into `_memory`.
    acl: *mut ACL,
    _memory: Owned<HLOCAL>,
}

impl AccessList {
    fn of(path: &HSTRING) -> Result<AccessList> {
        let mut acl: *mut ACL = ptr::null_mut();
        let mut descriptor = PSECURITY_DESCRIPTOR::default();
        let (kind, what) = (SE_FILE_OBJECT, DACL_SECURITY_INFORMATION);
        let result = Some(&raw mut acl);
        // SAFETY: Windows fills in both pointers. `acl` points into `descriptor`, which the
        // returned value owns.
        let memory = unsafe {
            GetNamedSecurityInfoW(path, kind, what, None, None, result, None, &mut descriptor)
                .ok()?;
            Owned::new(HLOCAL(descriptor.0))
        };
        if acl.is_null() {
            let reason = "this folder has no access list";
            return Err(Error::new(ERROR_NOT_SUPPORTED.to_hresult(), reason));
        }
        Ok(AccessList {
            acl,
            _memory: memory,
        })
    }

    /// A copy of the list with one more entry. `SET_ACCESS` replaces what `sid` had.
    fn with(
        &self,
        sid: &Sid,
        access: u32,
        mode: ACCESS_MODE,
        flags: ACE_FLAGS,
    ) -> Result<AccessList> {
        let entry = EXPLICIT_ACCESS_W {
            grfAccessPermissions: access,
            grfAccessMode: mode,
            grfInheritance: flags,
            Trustee: TRUSTEE_W {
                TrusteeForm: TRUSTEE_IS_SID,
                ptstrName: PWSTR(sid.pointer().0.cast()),
                ..Default::default()
            },
        };
        let mut acl: *mut ACL = ptr::null_mut();
        // SAFETY: Windows copies `self.acl` and `sid` into a new list, which is owned here.
        unsafe {
            SetEntriesInAclW(Some(&[entry]), Some(self.acl), &mut acl).ok()?;
            Ok(AccessList {
                acl,
                _memory: Owned::new(HLOCAL(acl.cast())),
            })
        }
    }

    /// Puts the list on this file or folder alone. What is already in a folder is not changed.
    fn set_on(&self, path: &HSTRING) -> Result<()> {
        let mut descriptor = SECURITY_DESCRIPTOR::default();
        let pointer = PSECURITY_DESCRIPTOR((&raw mut descriptor).cast());
        // SAFETY: `descriptor` only points to `self.acl`, and both outlive the calls.
        unsafe {
            InitializeSecurityDescriptor(pointer, SECURITY_DESCRIPTOR_REVISION)?;
            SetSecurityDescriptorDacl(pointer, true, Some(self.acl), false)?;
            SetFileSecurityW(path, DACL_SECURITY_INFORMATION, pointer).ok()
        }
    }

    /// The inheritance flags of each entry that gives `sid` at least this access.
    fn entries(&self, sid: &Sid, access: u32) -> Result<Vec<ACE_FLAGS>> {
        let generic = GENERIC_MAPPING {
            GenericRead: FILE_GENERIC_READ.0,
            GenericWrite: FILE_GENERIC_WRITE.0,
            GenericExecute: FILE_GENERIC_EXECUTE.0,
            GenericAll: FILE_ALL_ACCESS.0,
        };
        let mut found = Vec::new();
        for index in 0..self.len() {
            let Some((mut mask, flags)) = self.entry_of(index, sid)? else {
                continue;
            };
            // SAFETY: both are valid locals.
            unsafe { MapGenericMask(&mut mask, &generic) };
            if mask & access == access {
                found.push(ACE_FLAGS(
                    flags.0 & (SUB_CONTAINERS_AND_OBJECTS_INHERIT | INHERIT_ONLY).0,
                ));
            }
        }
        Ok(found)
    }

    /// Takes out every entry that gives `sid` something. Returns whether there were any.
    fn remove(&self, sid: &Sid) -> Result<bool> {
        let before = self.len();
        for index in (0..before).rev() {
            if self.entry_of(index, sid)?.is_some() {
                // SAFETY: the list is valid and owned by `self`, and `index` is below its length.
                unsafe { DeleteAce(self.acl, index)? };
            }
        }
        Ok(self.len() < before)
    }

    fn len(&self) -> u32 {
        // SAFETY: `acl` is valid for as long as `self`.
        unsafe { (*self.acl).AceCount.into() }
    }

    /// The access and flags of one entry, if it gives something to `sid`.
    fn entry_of(&self, index: u32, sid: &Sid) -> Result<Option<(u32, ACE_FLAGS)>> {
        let mut entry: *mut c_void = ptr::null_mut();
        // SAFETY: GetAce checks the index. Every entry of the checked type has the layout of
        // ACCESS_ALLOWED_ACE, with its SID starting at `SidStart`.
        unsafe {
            GetAce(self.acl, index, &mut entry)?;
            let entry: *const ACCESS_ALLOWED_ACE = entry.cast();
            let header = (*entry).Header;
            let entry_sid = PSID((&raw const (*entry).SidStart).cast_mut().cast());
            let matches = u32::from(header.AceType) == ACCESS_ALLOWED_ACE_TYPE
                && EqualSid(entry_sid, sid.pointer()).is_ok();
            Ok(matches.then(|| ((*entry).Mask, ACE_FLAGS(header.AceFlags.into()))))
        }
    }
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
    profile: &Sid,
    job: &OwnedHandle,
    pipes: &WorkerPipes,
) -> Result<OwnedHandle> {
    let switch = |name: &str| std::env::var(name).unwrap_or_default(); // TEMPORARY, for tests/probe.rs
    let extra = switch("FTC_PROBE_CAPS"); // TEMPORARY
    let names = CAPABILITIES
        .into_iter()
        .chain(extra.split(',').filter(|name| !name.is_empty())); // TEMPORARY
    let rights = names.map(Sid::capability).collect::<Result<Vec<_>>>()?;
    let mut entries: Vec<_> = rights
        .iter()
        .map(|right| SID_AND_ATTRIBUTES {
            Sid: right.pointer(),
            Attributes: SE_GROUP_ENABLED as u32,
        })
        .collect();
    let capabilities = SECURITY_CAPABILITIES {
        AppContainerSid: profile.pointer(),
        Capabilities: entries.as_mut_ptr(),
        CapabilityCount: entries.len() as u32,
        ..Default::default()
    };
    let jobs = [handle(job)];
    let inherited = [
        handle(&pipes.stdin),
        handle(&pipes.stdout),
        handle(&pipes.stderr),
    ];
    let mut attributes = Attributes::new(4)?;
    attributes.set(
        PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY,
        &PROCESS_CREATION_ALL_APPLICATION_PACKAGES_OPT_OUT,
    )?;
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
    let code = switch("FTC_PROBE_CODE"); // TEMPORARY
    command_line.push(if code.is_empty() { RUN_WORKER } else { &code });
    command_line.push("\"");
    let mut command_line: Vec<u16> = command_line.encode_wide().chain([0]).collect();
    let environment = environment(job_dir)?;
    // DETACHED_PROCESS: no console, so no window.
    let flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | DETACHED_PROCESS;
    let mut started = PROCESS_INFORMATION::default();
    // Other threads of the app may start programs of their own, which would also get any handle
    // that can be inherited at that moment. So these can be only while the worker is created.
    set_inheritable(&inherited, true)?;
    // SAFETY: every pointer refers to a local that outlives the call; the command line is
    // writable and both it and the environment end in zero.
    let created = unsafe {
        CreateProcessW(
            &HSTRING::from(python),
            Some(PWSTR(command_line.as_mut_ptr())),
            None,
            None,
            true,
            flags,
            Some(environment.as_ptr().cast()),
            &HSTRING::from(job_dir),
            ptr::from_ref(&startup).cast(), // the whole structure, as the flag above promises
            &mut started,
        )
    };
    let _ = set_inheritable(&inherited, false); // they are closed right after this anyway
    created?;
    // SAFETY: both handles are new and owned here alone.
    unsafe {
        drop(OwnedHandle::from_raw_handle(started.hThread.0));
        Ok(OwnedHandle::from_raw_handle(started.hProcess.0))
    }
}

fn set_inheritable(handles: &[HANDLE], on: bool) -> Result<()> {
    let flags = if on {
        HANDLE_FLAG_INHERIT
    } else {
        HANDLE_FLAGS(0)
    };
    for &handle in handles {
        // SAFETY: this changes a flag of a handle; Windows refuses a handle that is not open.
        unsafe { SetHandleInformation(handle, HANDLE_FLAG_INHERIT.0, flags)? };
    }
    Ok(())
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
    use windows::Win32::Security::Isolation::DeleteAppContainerProfile;

    use super::*;

    fn entries(folder: &Path, sid: &Sid, access: u32) -> Vec<ACE_FLAGS> {
        let list = AccessList::of(&HSTRING::from(folder)).unwrap();
        list.entries(sid, access).unwrap()
    }

    fn length(folder: &Path) -> u32 {
        AccessList::of(&HSTRING::from(folder)).unwrap().len()
    }

    #[test]
    fn repeated_starts_do_not_grow_the_access_lists() {
        let folder = tempfile::TempDir::new().unwrap();
        let profile = Sid::of_project("test-access-lists").unwrap();
        let start = || {
            open_job_dir(folder.path(), &profile).unwrap();
            share_engine(folder.path()).unwrap();
            length(folder.path())
        };
        let after_first = start();
        assert_eq!(entries(folder.path(), &profile, FULL).len(), 1);
        for group in &Sid::app_packages() {
            assert_eq!(entries(folder.path(), group, READ_AND_RUN).len(), 2);
        }
        assert_eq!((start(), start()), (after_first, after_first));
        // SAFETY: plain call with a valid string.
        unsafe { DeleteAppContainerProfile(&HSTRING::from("FtcCad.test-access-lists")).unwrap() };
    }

    #[test]
    fn a_half_set_engine_folder_is_repaired() {
        let groups = Sid::app_packages();
        let is_open = |path: &Path| {
            groups.iter().all(|group| {
                let entries = entries(path, group, READ_AND_RUN);
                entries.iter().any(is_for_itself)
            })
        };
        // One folder has entries that its contents should have too, but do not.
        for half_set in ["", "Lib"] {
            let folder = tempfile::TempDir::new().unwrap();
            let (inside, file) = (folder.path().join("Lib"), folder.path().join(r"Lib\os.py"));
            fs::create_dir(&inside).unwrap();
            fs::write(&file, "").unwrap();
            let name = HSTRING::from(folder.path().join(half_set).as_path());
            let both = SUB_CONTAINERS_AND_OBJECTS_INHERIT;
            for group in &groups {
                let list = AccessList::of(&name).unwrap();
                let list = list.with(group, READ_AND_RUN, GRANT_ACCESS, both);
                list.unwrap().set_on(&name).unwrap();
            }
            assert!(is_open(&folder.path().join(half_set)) && !is_open(&file));

            share_engine(folder.path()).unwrap();
            for path in [folder.path(), &inside, &file] {
                assert!(
                    is_open(path),
                    "half-set {half_set:?}: {path:?} stays closed"
                );
            }
        }
    }

    #[test]
    fn a_link_or_missing_folder_is_refused_as_job_folder() {
        let folder = tempfile::TempDir::new().unwrap();
        let (target, link) = (folder.path().join("target"), folder.path().join("link"));
        assert!(refuse_link(&target).is_err());
        fs::create_dir(&target).unwrap();
        let made = std::process::Command::new("cmd")
            .args(["/c", "mklink", "/J"])
            .args([&link, &target])
            .output()
            .unwrap();
        assert!(made.status.success(), "{made:?}");
        refuse_link(&target).unwrap();
        let cmd = WorkerCommand {
            python: target.clone(),
            engine_dir: target.clone(),
            project_id: "test-link".into(),
            job_dir: link,
        };
        let result = crate::sandbox::spawn(&cmd, Limits::default()).map(|_| ());
        assert!(
            matches!(&result, Err(SandboxError::Start(reason)) if reason.contains("is a link")),
            "{result:?}"
        );
    }

    #[test]
    fn program_files_needs_no_change() {
        // So an engine installed there works without administrator rights.
        let folder = PathBuf::from(std::env::var_os("ProgramFiles").unwrap());
        let before = length(&folder);
        share_engine(&folder).unwrap();
        assert_eq!(length(&folder), before);
    }
}
