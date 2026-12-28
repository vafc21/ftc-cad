//! The laptop's store of a robot's CAD files, once per SHA-256, with what the engine made of them.
//!
//! `<app local data>/files/` holds `<sha256>.step`, whatever kind of CAD file it is (the first
//! versions of the app took only STEP; its bytes say what it is, see `kinds.rs`), and, once
//! converted, `<sha256>/` with the model, the fast copy and the report. `<app local data>/cache/placed/<project>/<version>/`
//! holds a placed subsystem's model, STEP file and report. Every such folder has `engine.txt`
//! with `engine_stamp()`: one made by another engine counts as missing and is made again.
//! Folders are made under a `.part-N` name and renamed when complete, so a half one never
//! counts.

use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::thread;
use std::time::Duration;

use serde::Serialize;
use sha2::{Digest, Sha256};
use tempfile::NamedTempFile;

use crate::engine::{EngineError, remove};
use crate::kinds::{START_BYTES, Unit, kind_of, mark_length};
use crate::sandbox::is_project_id;
use crate::settings::hex;

/// The largest CAD file that the app takes: 500 MB.
pub const MAX_IMPORT_BYTES: u64 = 500_000_000;
/// The SHA-256 of a placed subsystem's source, in its cache folder.
pub const SOURCE_FILE: &str = "source.sha256";
const STAMP_FILE: &str = "engine.txt";
/// In the names of files and folders that are not complete yet.
const PART: &str = ".part";
/// How long a folder is tried again while it can't be renamed or removed: on Windows that fails
/// while any file in it is open, as a virus scanner does with new files for a moment. The pause
/// doubles from the first to the longest.
const DENIED_FOR: Duration = Duration::from_secs(10);
const FIRST_PAUSE: Duration = Duration::from_millis(25);
const LONGEST_PAUSE: Duration = Duration::from_millis(400);

// `ENGINE_FILES`: each Python file of the engine and its lock file, by name. See build.rs.
include!(concat!(env!("OUT_DIR"), "/engine_files.rs"));

/// The SHA-256 of the engine's files, as 64 small hex characters: another engine may make
/// other files.
pub fn engine_stamp() -> &'static str {
    static STAMP: OnceLock<String> = OnceLock::new();
    STAMP.get_or_init(|| {
        let mut hash = Sha256::new();
        for (name, bytes) in ENGINE_FILES {
            // With the lengths, so that no other set of files gives the same bytes.
            for part in [name.as_bytes(), bytes] {
                hash.update((part.len() as u64).to_le_bytes());
                hash.update(part);
            }
        }
        hex(&hash.finalize())
    })
}

/// 64 small hex characters.
pub fn is_sha256(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// The SHA-256 of `bytes`, as 64 small hex characters.
pub fn sha256_of(bytes: &[u8]) -> String {
    hex(&Sha256::digest(bytes))
}

/// Copies at most `limit` bytes and returns their SHA-256 and their count. Refuses more without
/// writing them.
pub fn copy_hashing(
    from: &mut impl Read,
    to: &mut impl Write,
    limit: u64,
) -> Result<(String, u64), EngineError> {
    let mut hash = Sha256::new();
    let mut buffer = vec![0; 1024 * 1024];
    let mut copied: u64 = 0;
    loop {
        let count = match from.read(&mut buffer) {
            Ok(0) => break,
            Ok(count) => count,
            Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
            Err(error) => {
                eprintln!("copying a file: {error}");
                return Err(cant_read());
            }
        };
        copied += count as u64;
        if copied > limit {
            return Err(too_big());
        }
        hash.update(&buffer[..count]);
        to.write_all(&buffer[..count]).map_err(store_error)?;
    }
    to.flush().map_err(store_error)?;
    Ok((hex(&hash.finalize()), copied))
}

/// A CAD file in the store.
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Imported {
    pub sha256: String,
    /// The file's name without its ending, for the user.
    pub name: String,
    pub bytes: u64,
    /// Whether the store didn't have it before.
    pub was_new: bool,
}

#[derive(Debug, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum FileState {
    /// Converted by this engine.
    Ready,
    /// Only the CAD file itself.
    Stored,
    Missing,
}

pub struct FileStore {
    root: PathBuf,
    cache: PathBuf,
}

impl FileStore {
    /// Removes what an app that stopped halfway left. Only one app runs at a time.
    pub fn new(app_local_data: &Path) -> FileStore {
        let store = FileStore {
            root: app_local_data.join("files"),
            cache: app_local_data.join("cache").join("placed"),
        };
        remove_parts(&store.root);
        let projects = fs::read_dir(&store.cache).into_iter().flatten().flatten();
        for project in projects {
            remove_parts(&project.path());
        }
        store
    }

    /// Copies the CAD file at `from`, an absolute path the user chose or dropped, into the store.
    /// What is in a zip only shows when it is converted.
    pub fn import(&self, from: &Path) -> Result<Imported, EngineError> {
        if !from.is_absolute() {
            return Err(EngineError::internal());
        }
        let data = fs::symlink_metadata(from).map_err(|_| cant_read())?;
        if data.is_dir() {
            return Err(EngineError::new(
                "not_cad",
                "This is a folder. Drop the CAD file that is in it.",
            ));
        }
        if !data.is_file() {
            return Err(not_cad());
        }
        if data.len() > MAX_IMPORT_BYTES {
            return Err(too_big());
        }
        let mut file = File::open(from).map_err(|_| cant_read())?;
        let start = start_of(&mut file)?;
        let mark = mark_length(&start);
        if data.len() == 0 {
            return Err(EngineError::new("not_cad", "This file is empty."));
        }
        if kind_of(&start[mark..], data.len() - mark as u64).is_none() {
            return Err(not_cad());
        }
        let mut part = self.new_part_file()?;
        let (sha256, bytes) = copy_hashing(
            &mut (&start[..]).chain(file),
            part.as_file_mut(),
            MAX_IMPORT_BYTES,
        )?;
        let was_new = self.keep(part, &sha256)?;
        Ok(Imported {
            sha256,
            name: from
                .file_stem()
                .unwrap_or_default()
                .to_string_lossy()
                .into(),
            bytes,
            was_new,
        })
    }

    /// The same file with other units, as a new file in the store: a file without units (STL, OBJ)
    /// can't say them itself, and the server and the other laptops know a file only by its
    /// bytes. `None`: with the units that it is read in when nobody picks any.
    pub fn in_units(&self, sha256: &str, unit: Option<Unit>) -> Result<Imported, EngineError> {
        let old = self.original(sha256).ok_or_else(EngineError::internal)?;
        let mut file = File::open(old).map_err(|_| cant_read())?;
        let start = start_of(&mut file)?;
        let mark = unit.map_or(&[][..], Unit::mark);
        let mut part = self.new_part_file()?;
        let (sha256, bytes) = copy_hashing(
            &mut mark.chain(&start[mark_length(&start)..]).chain(file),
            part.as_file_mut(),
            MAX_IMPORT_BYTES,
        )?;
        let was_new = self.keep(part, &sha256)?;
        Ok(Imported {
            sha256,
            name: String::new(),
            bytes,
            was_new,
        })
    }

    /// Takes a file from the server, which must have this SHA-256.
    pub fn receive(
        &self,
        sha256: &str,
        from: &mut impl Read,
        limit: u64,
    ) -> Result<(), EngineError> {
        if !is_sha256(sha256) {
            return Err(EngineError::internal());
        }
        if self.original(sha256).is_some() {
            return Ok(());
        }
        let mut part = self.new_part_file()?;
        let (got, _) = copy_hashing(from, part.as_file_mut(), limit)?;
        if got != sha256 {
            return Err(EngineError::new(
                "server",
                "The file was damaged on the way. Try again.",
            ));
        }
        self.keep(part, sha256).map(drop)
    }

    pub fn state(&self, sha256: &str) -> FileState {
        if self.converted(sha256).is_some() {
            FileState::Ready
        } else if self.original(sha256).is_some() {
            FileState::Stored
        } else {
            FileState::Missing
        }
    }

    /// The CAD file as the user gave it.
    pub fn original(&self, sha256: &str) -> Option<PathBuf> {
        let file = self.root.join(format!("{sha256}.step"));
        (is_sha256(sha256) && is_file(&file)).then_some(file)
    }

    /// The folder of a file that this engine converted.
    pub fn converted(&self, sha256: &str) -> Option<PathBuf> {
        let folder = self.root.join(sha256);
        (is_sha256(sha256) && is_stamped(&folder)).then_some(folder)
    }

    /// A new folder for a convert, which becomes `converted`'s when finished.
    pub fn start_convert(&self, sha256: &str) -> io::Result<PartFolder> {
        if !is_sha256(sha256) {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "not a SHA-256"));
        }
        PartFolder::new(&self.root, sha256)
    }

    /// Removes the CAD file and what was made of it.
    pub fn forget(&self, sha256: &str) {
        if !is_sha256(sha256) {
            return;
        }
        let _ = remove(&self.root.join(format!("{sha256}.step")));
        let _ = remove(&self.root.join(sha256));
        let parts = format!("{sha256}{PART}-");
        for entry in fs::read_dir(&self.root).into_iter().flatten().flatten() {
            if entry.file_name().to_string_lossy().starts_with(&parts) {
                let _ = remove(&entry.path());
            }
        }
    }

    /// The cache folder of a subsystem version that this engine ran from `source`.
    pub fn placed(&self, project_id: &str, version: u32, source: &str) -> Option<PathBuf> {
        let folder = self.placed_folder(project_id, version)?;
        let hash = fs::read_to_string(folder.join(SOURCE_FILE)).ok()?;
        (hash == sha256_of(source.as_bytes())).then_some(folder)
    }

    /// The cache folder of a subsystem version that this engine ran, from whatever source.
    pub fn placed_folder(&self, project_id: &str, version: u32) -> Option<PathBuf> {
        let folder = self.cache.join(project_id).join(version.to_string());
        (is_project_id(project_id) && is_stamped(&folder)).then_some(folder)
    }

    /// A new folder for a subsystem run, which becomes `placed_folder`'s when finished.
    pub fn start_placed(&self, project_id: &str, version: u32) -> io::Result<PartFolder> {
        if !is_project_id(project_id) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "not a project id",
            ));
        }
        PartFolder::new(&self.cache.join(project_id), &version.to_string())
    }

    fn new_part_file(&self) -> Result<NamedTempFile, EngineError> {
        fs::create_dir_all(&self.root).map_err(store_error)?;
        tempfile::Builder::new()
            .prefix(".import-")
            .suffix(PART)
            .tempfile_in(&self.root)
            .map_err(store_error)
    }

    /// Makes `part` the CAD file with this SHA-256, unless the store has it already. Returns
    /// whether it was new.
    fn keep(&self, part: NamedTempFile, sha256: &str) -> Result<bool, EngineError> {
        // A name that says what is in the file must never hold half of it.
        part.as_file().sync_all().map_err(store_error)?;
        match part.persist_noclobber(self.root.join(format!("{sha256}.step"))) {
            Ok(_) => Ok(true),
            Err(error) if error.error.kind() == io::ErrorKind::AlreadyExists => Ok(false),
            Err(error) => Err(store_error(error.error)),
        }
    }
}

/// A folder that is being filled. Dropped before `finish`, it is removed.
pub struct PartFolder {
    path: PathBuf,
    target: PathBuf,
    finished: bool,
}

impl PartFolder {
    /// `<folder>/<name>.part-N`, for `<folder>/<name>`.
    fn new(folder: &Path, name: &str) -> io::Result<PartFolder> {
        fs::create_dir_all(folder)?;
        for number in 1.. {
            let path = folder.join(format!("{name}{PART}-{number}"));
            match fs::create_dir(&path) {
                Ok(()) => {
                    return Ok(PartFolder {
                        path,
                        target: folder.join(name),
                        finished: false,
                    });
                }
                Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(error) => return Err(error),
            }
        }
        unreachable!()
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Writes `engine.txt` and the `extra` files (name, text), and puts the folder in place of
    /// an older one.
    pub fn finish(self, extra: &[(&str, &str)]) -> io::Result<PathBuf> {
        self.finish_with(extra, &mut |from, to| fs::rename(from, to))
    }

    fn finish_with(
        mut self,
        extra: &[(&str, &str)],
        rename: &mut dyn FnMut(&Path, &Path) -> io::Result<()>,
    ) -> io::Result<PathBuf> {
        for (name, text) in extra {
            fs::write(self.path.join(name), text)?;
        }
        fs::write(self.path.join(STAMP_FILE), engine_stamp())?;
        retry_while_denied(
            || {
                match remove(&self.target) {
                    Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
                    _ => {}
                }
                rename(&self.path, &self.target)
            },
            &mut thread::sleep,
        )?;
        self.finished = true;
        Ok(self.target.clone())
    }
}

impl Drop for PartFolder {
    fn drop(&mut self) {
        if !self.finished {
            let _ = fs::remove_dir_all(&self.path);
        }
    }
}

/// Runs `step` again after a `pause` while it fails with access denied, for up to `DENIED_FOR`.
fn retry_while_denied<T>(
    mut step: impl FnMut() -> io::Result<T>,
    pause: &mut dyn FnMut(Duration),
) -> io::Result<T> {
    let (mut next, mut waited) = (FIRST_PAUSE, Duration::ZERO);
    loop {
        match step() {
            Err(error)
                if error.kind() == io::ErrorKind::PermissionDenied && waited < DENIED_FOR =>
            {
                let this = next.min(DENIED_FOR - waited);
                pause(this);
                waited += this;
                next = (next * 2).min(LONGEST_PAUSE);
            }
            result => return result,
        }
    }
}

/// The words for an error of the store's own files.
pub(crate) fn store_error(error: io::Error) -> EngineError {
    if error.kind() == io::ErrorKind::StorageFull {
        return EngineError::no_space();
    }
    eprintln!("the file store: {error}");
    EngineError::internal()
}

/// A real file, not a link.
pub(crate) fn is_file(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|data| data.is_file())
}

/// A real folder that this engine finished.
fn is_stamped(folder: &Path) -> bool {
    fs::symlink_metadata(folder).is_ok_and(|data| data.is_dir())
        && fs::read(folder.join(STAMP_FILE)).is_ok_and(|stamp| stamp == engine_stamp().as_bytes())
}

/// Removes the files and folders in `folder` that were never finished.
fn remove_parts(folder: &Path) {
    for entry in fs::read_dir(folder).into_iter().flatten().flatten() {
        if entry.file_name().to_string_lossy().contains(PART) {
            let _ = remove(&entry.path());
        }
    }
}

fn too_big() -> EngineError {
    EngineError::new(
        "too_big",
        "This file is over 500 MB, the largest the app takes.",
    )
}

/// The window knows more to say by the file's ending (`app/src/lib/cadFiles.ts`).
fn not_cad() -> EngineError {
    EngineError::new("not_cad", "This isn't a CAD file the app can read.")
}

/// At most the first `START_BYTES`, with the rest left in `file`.
fn start_of(file: &mut File) -> Result<Vec<u8>, EngineError> {
    let mut start = Vec::new();
    file.take(START_BYTES as u64)
        .read_to_end(&mut start)
        .map_err(|_| cant_read())?;
    Ok(start)
}

/// The CAD file can't be read: one the user chose, or the store's own.
pub(crate) fn cant_read() -> EngineError {
    EngineError::new(
        "read",
        "The app can't read that file. Check that it isn't open in another program.",
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A step that is denied `denials` times, then does what it does. Also returns the pauses.
    fn run(denials: usize, then: io::Result<u8>) -> (io::Result<u8>, Vec<Duration>, usize) {
        let (mut tries, mut pauses) = (0, Vec::new());
        let result = retry_while_denied(
            || {
                tries += 1;
                if tries <= denials {
                    return Err(io::ErrorKind::PermissionDenied.into());
                }
                match &then {
                    Ok(value) => Ok(*value),
                    Err(error) => Err(error.kind().into()),
                }
            },
            &mut |pause| pauses.push(pause),
        );
        (result, pauses, tries)
    }

    #[test]
    fn a_step_that_is_denied_for_a_moment_is_tried_again() {
        let (result, pauses, tries) = run(3, Ok(7));
        assert_eq!(result.unwrap(), 7);
        assert_eq!(tries, 4);
        assert_eq!(pauses.len(), 3);
        assert!(pauses.windows(2).all(|two| two[0] <= two[1]), "{pauses:?}");
    }

    #[test]
    fn a_step_that_stays_denied_fails_after_ten_seconds() {
        let (result, pauses, tries) = run(usize::MAX, Ok(7));
        assert_eq!(result.unwrap_err().kind(), io::ErrorKind::PermissionDenied);
        let waited: Duration = pauses.iter().sum();
        assert_eq!(waited, Duration::from_secs(10));
        assert!(
            pauses.iter().all(|pause| *pause <= LONGEST_PAUSE),
            "{pauses:?}"
        );
        assert_eq!(tries, pauses.len() + 1);
    }

    #[test]
    fn other_failures_are_not_tried_again() {
        let (result, pauses, tries) = run(0, Err(io::ErrorKind::NotFound.into()));
        assert_eq!(result.unwrap_err().kind(), io::ErrorKind::NotFound);
        assert_eq!((pauses.len(), tries), (0, 1));
    }

    /// As on Windows while a virus scanner holds a new file in the folder.
    #[test]
    fn finish_tries_the_rename_again() {
        let root = tempfile::tempdir().unwrap();
        let part = PartFolder::new(root.path(), "done").unwrap();
        fs::write(part.path().join("model.glb"), "model").unwrap();
        let mut denials = 2;
        let folder = part
            .finish_with(&[], &mut |from, to| {
                if denials > 0 {
                    denials -= 1;
                    return Err(io::ErrorKind::PermissionDenied.into());
                }
                fs::rename(from, to)
            })
            .unwrap();
        assert_eq!(folder, root.path().join("done"));
        assert_eq!(fs::read(folder.join("model.glb")).unwrap(), b"model");
        assert_eq!(denials, 0);
    }
}
