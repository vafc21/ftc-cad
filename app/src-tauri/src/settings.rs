//! The server's address, this laptop's key for it, and what the user chose last.
//!
//! The key is sent over plain http, which is only safe inside Tailscale, where everything is
//! encrypted. So no other addresses are taken. The key must not appear in a log or in an error.

use std::collections::HashSet;
use std::fs;
use std::io::{self, Write};
use std::net::{Ipv4Addr, Ipv6Addr};
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, PoisonError};

use serde::{Deserialize, Serialize};
use tauri::ipc::CapabilityBuilder;
use tauri::{AppHandle, Manager, Runtime, State, Url};

const PORT: u16 = 8787;
const MAX_KEY_CHARS: usize = 200;

const BAD_ADDRESS: &str = "The app can only use a server in your Tailscale network. Enter its \
    Tailscale address or name, such as 100.101.102.103 or jetson.";
const NO_KEY: &str = "Enter this laptop's key.";
const BAD_KEY: &str = "That is not a key. Copy the one that add-laptop showed on the server.";
const NOT_SAVED: &str = "The settings could not be saved. Check that the disk is not full.";

/// What the user chose last. The web side checks whether it still makes sense.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct Choices {
    last_project: Option<String>,
    model: Option<String>,
    effort: Option<String>,
}

/// The settings file.
#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct Saved {
    server: Option<String>,
    #[serde(flatten)]
    choices: Choices,
}

/// What the web side gets. Without `Debug`, because it holds the key.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Loaded {
    url: Option<String>,
    key: Option<String>,
    /// Whether the key is still there after a restart of the app.
    keeps_key: bool,
    #[serde(flatten)]
    choices: Choices,
}

pub struct Settings {
    file: PathBuf,
    keys: KeyStore,
    saved: Mutex<Saved>,
    /// The addresses that the web side may send requests to.
    allowed: Mutex<HashSet<String>>,
}

impl Settings {
    /// A file that is missing or broken means defaults.
    pub fn new(file: PathBuf, keys: KeyStore) -> Settings {
        let mut saved: Saved = fs::read(&file)
            .ok()
            .and_then(|text| serde_json::from_slice(&text).ok())
            .unwrap_or_default();
        // Checked again, because the key goes there.
        saved.server = saved.server.and_then(|url| check_address(&url));
        Settings {
            file,
            keys,
            saved: Mutex::new(saved),
            allowed: Mutex::default(),
        }
    }

    fn load(&self) -> Loaded {
        let Saved { server, choices } = lock(&self.saved).clone();
        Loaded {
            url: server,
            key: self.keys.read(),
            keeps_key: KeyStore::SURVIVES_A_RESTART,
            choices,
        }
    }

    /// Without a key, the one that was saved before stays. The errors are for the user.
    fn save_server(&self, address: &str, key: Option<&str>) -> Result<(), String> {
        let url = check_address(address).ok_or(BAD_ADDRESS)?;
        match key.map(str::trim).filter(|key| !key.is_empty()) {
            Some(key) if is_key(key) => self.keys.save(key)?,
            Some(_) => return Err(BAD_KEY.into()),
            None if self.keys.read().is_none() => return Err(NO_KEY.into()),
            None => {}
        }
        self.change(|saved| saved.server = Some(url))
            .map_err(|_| NOT_SAVED.into())
    }

    fn save_choices(&self, choices: Choices) -> io::Result<()> {
        self.change(|saved| saved.choices = choices)
    }

    /// Writes another file first, so that a failure never leaves half a file.
    fn change(&self, change: impl FnOnce(&mut Saved)) -> io::Result<()> {
        let mut saved = lock(&self.saved);
        change(&mut saved);
        let folder = self.file.parent().ok_or(io::ErrorKind::InvalidInput)?;
        fs::create_dir_all(folder)?;
        let mut file = tempfile::NamedTempFile::new_in(folder)?;
        file.write_all(&serde_json::to_vec_pretty(&*saved)?)?;
        file.persist(&self.file)?;
        Ok(())
    }

    /// Lets the window send requests to this address. Others stay closed to it.
    pub fn allow<R: Runtime>(&self, app: &AppHandle<R>, url: &str) -> tauri::Result<()> {
        if lock(&self.allowed).insert(url.into()) {
            // In such a pattern, a colon in an IPv6 address would start a placeholder.
            let pattern = match url.split_once('[') {
                Some((start, rest)) => {
                    let (address, end) = rest.split_once(']').unwrap_or((rest, ""));
                    format!("{start}[{}]{end}/*", address.replace(':', r"\:"))
                }
                None => format!("{url}/*"),
            };
            app.add_capability(
                CapabilityBuilder::new("server")
                    .window("main")
                    .permission_scoped("http:allow-fetch", vec![pattern], vec![]),
            )?;
        }
        Ok(())
    }
}

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

/// The address in full, such as `http://jetson:8787`, if the key is safe on its way there: inside
/// Tailscale, or on this computer. A single word is a name that Tailscale knows.
fn check_address(typed: &str) -> Option<String> {
    let typed = typed.trim();
    let rest = match typed.get(..7) {
        Some(scheme) if scheme.eq_ignore_ascii_case("http://") => &typed[7..],
        _ => typed,
    };
    let rest = rest.strip_suffix('/').unwrap_or(rest);
    let rest = match rest.parse::<Ipv6Addr>() {
        Ok(address) => format!("[{address}]"),
        Err(_) => rest.into(),
    };
    // Only a host and a port are left, so no user name, path or placeholder.
    if !rest
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || "-._:[]".contains(c))
    {
        return None;
    }
    let url = Url::parse(&format!("http://{rest}")).ok()?;
    let host = url.host_str()?;
    let is_safe = if let Some(address) = host.strip_prefix('[') {
        let address: Ipv6Addr = address.strip_suffix(']')?.parse().ok()?;
        address.is_loopback() || address.segments()[..3] == [0xfd7a, 0x115c, 0xa1e0]
    } else if let Ok(address) = host.parse::<Ipv4Addr>() {
        let [a, b, ..] = address.octets();
        address == Ipv4Addr::LOCALHOST || (a == 100 && (64..128).contains(&b))
    } else {
        let name = host.strip_suffix('.').unwrap_or(host);
        let is_word = !name.is_empty() && !name.contains('.');
        is_word || name.strip_suffix(".ts.net").is_some_and(|n| !n.is_empty())
    };
    // `Url` leaves out the usual port of http.
    let port = match url.port() {
        None if rest.ends_with(":80") => 80,
        port => port.unwrap_or(PORT),
    };
    (is_safe && port != 0).then(|| format!("http://{host}:{port}"))
}

/// It goes into a header, and the server makes keys of these characters only.
fn is_key(key: &str) -> bool {
    key.len() <= MAX_KEY_CHARS
        && key
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

/// The Windows Credential Manager.
#[cfg(windows)]
pub struct KeyStore {
    service: &'static str,
}

#[cfg(windows)]
impl KeyStore {
    const SURVIVES_A_RESTART: bool = true;

    pub fn new(service: &'static str) -> KeyStore {
        KeyStore { service }
    }

    fn entry(&self) -> keyring::Result<keyring::Entry> {
        keyring::Entry::new(self.service, "server key")
    }

    /// Errors are not passed on, because one kind holds what was read.
    fn read(&self) -> Option<String> {
        self.entry().and_then(|entry| entry.get_password()).ok()
    }

    fn save(&self, key: &str) -> Result<(), &'static str> {
        self.entry()
            .and_then(|entry| entry.set_password(key))
            .map_err(|_| "Windows could not save the key. Try again.")
    }
}

/// Where the app is only worked on, the key is not kept, and the computer's own key store is left
/// alone.
#[cfg(not(windows))]
pub struct KeyStore {
    key: Mutex<Option<String>>,
}

#[cfg(not(windows))]
impl KeyStore {
    const SURVIVES_A_RESTART: bool = false;

    pub fn new(_service: &'static str) -> KeyStore {
        KeyStore {
            key: Mutex::default(),
        }
    }

    fn read(&self) -> Option<String> {
        lock(&self.key).clone()
    }

    fn save(&self, key: &str) -> Result<(), &'static str> {
        *lock(&self.key) = Some(key.into());
        Ok(())
    }
}

#[tauri::command]
pub fn load_settings<R: Runtime>(
    app: AppHandle<R>,
    settings: State<Settings>,
) -> Result<Loaded, String> {
    let loaded = settings.load();
    if let Some(url) = &loaded.url {
        settings.allow(&app, url).map_err(|_| BAD_ADDRESS)?;
    }
    Ok(loaded)
}

#[tauri::command]
pub fn save_server<R: Runtime>(
    app: AppHandle<R>,
    settings: State<Settings>,
    address: String,
    key: Option<String>,
) -> Result<Loaded, String> {
    settings.save_server(&address, key.as_deref())?;
    load_settings(app, settings)
}

#[tauri::command]
pub fn save_choices(settings: State<Settings>, choices: Choices) -> Result<(), String> {
    settings
        .save_choices(choices)
        .map_err(|_| NOT_SAVED.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    const URL: &str = "http://100.101.102.103:8787";
    const KEY: &str = "Zm9v-YmFy_0123456789";

    fn settings(folder: &TempDir) -> Settings {
        let file = folder.path().join("config").join("settings.json");
        Settings::new(file, KeyStore::new("FTC CAD test: settings"))
    }

    #[test]
    fn addresses_inside_tailscale_and_this_computer_are_taken() {
        for (typed, url) in [
            ("100.101.102.103", URL),
            ("  http://100.101.102.103:8787/ ", URL),
            ("100.64.0.0", "http://100.64.0.0:8787"),
            ("100.127.255.255:9000", "http://100.127.255.255:9000"),
            ("fd7a:115c:a1e0::1", "http://[fd7a:115c:a1e0::1]:8787"),
            ("[fd7a:115c:a1e0::80]", "http://[fd7a:115c:a1e0::80]:8787"),
            (
                "[fd7a:115c:a1e0:ab12::1]:9000",
                "http://[fd7a:115c:a1e0:ab12::1]:9000",
            ),
            ("jetson", "http://jetson:8787"),
            ("Jetson-2:80", "http://jetson-2:80"),
            ("HTTP://jetson", "http://jetson:8787"),
            (
                "jetson.tail1234.ts.net",
                "http://jetson.tail1234.ts.net:8787",
            ),
            (
                "jetson.tail1234.ts.net.",
                "http://jetson.tail1234.ts.net.:8787",
            ),
            ("127.0.0.1", "http://127.0.0.1:8787"),
            ("::1", "http://[::1]:8787"),
            ("localhost:8787", "http://localhost:8787"),
        ] {
            assert_eq!(check_address(typed).as_deref(), Some(url), "{typed}");
        }
    }

    #[test]
    fn every_other_address_is_refused() {
        for typed in [
            "",
            "  ",
            "100.63.255.255",
            "100.128.0.0",
            "192.168.1.5",
            "10.0.0.2:8787",
            "8.8.8.8",
            "0.0.0.0",
            "127.0.0.2",
            "fd7a:115c:a1e1::1",
            "::ffff:100.101.102.103",
            "::",
            "example.com",
            "ts.net",
            ".ts.net",
            "jetson.ts.net.example.com",
            "jetson-ts.net",
            "jetson.local",
            "https://jetson",
            "ftp://jetson",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "jetson@example.com",
            "http://name:word@jetson",
            "http://100.101.102.103@example.com",
            "jetson/path",
            "jetson?x",
            "jetson#x",
            "jetson:99999",
            "jetson:0",
            "*",
            "*.ts.net",
            "je*tson",
            "(.*)",
            ":name",
            "{jetson}",
            "jet son",
            "3232235781", // 192.168.1.5 as one number
            "0xC0A80105",
        ] {
            assert_eq!(check_address(typed), None, "{typed}");
        }
    }

    #[test]
    fn keys_are_checked_and_never_repeated_in_the_answer() {
        let folder = TempDir::new().unwrap();
        let settings = settings(&folder);
        for bad in ["two words", "Schlüssel", "key\r\nHost: x", &"k".repeat(201)] {
            let error = settings.save_server("jetson", Some(bad)).unwrap_err();
            assert!(!error.contains(bad), "{error}");
        }
        for missing in [None, Some(""), Some("  ")] {
            let error = settings.save_server("jetson", missing).unwrap_err();
            assert!(error.contains("key"), "{error}");
        }
        assert_eq!(settings.load().url, None);
    }

    #[test]
    fn a_refused_address_changes_nothing() {
        let folder = TempDir::new().unwrap();
        let settings = settings(&folder);
        let error = settings.save_server("example.com", Some(KEY)).unwrap_err();
        assert!(error.contains("100.101.102.103"), "{error}"); // the example
        assert_eq!(settings.load().url, None);
        assert_eq!(settings.load().key, None);
    }

    #[test]
    fn a_broken_file_means_defaults() {
        for text in ["", "{", "[]", r#"{"server": 5}"#, "\u{0}\u{0}\u{0}"] {
            let folder = TempDir::new().unwrap();
            fs::create_dir(folder.path().join("config")).unwrap();
            fs::write(folder.path().join("config").join("settings.json"), text).unwrap();
            let settings = settings(&folder);
            assert_eq!(settings.load().url, None, "{text}");
            settings.save_choices(choices()).unwrap();
            assert_eq!(settings.load().choices, choices(), "{text}");
        }
    }

    #[test]
    fn an_address_that_was_changed_in_the_file_is_checked_again() {
        let folder = TempDir::new().unwrap();
        fs::create_dir(folder.path().join("config")).unwrap();
        let text = r#"{"server": "http://example.com:8787", "model": "opus"}"#;
        fs::write(folder.path().join("config").join("settings.json"), text).unwrap();
        let loaded = settings(&folder).load();
        assert_eq!(loaded.url, None);
        assert_eq!(loaded.choices.model.as_deref(), Some("opus"));
    }

    #[test]
    fn choices_survive_a_restart() {
        let folder = TempDir::new().unwrap();
        settings(&folder).save_choices(choices()).unwrap();
        assert_eq!(settings(&folder).load().choices, choices());
    }

    fn choices() -> Choices {
        Choices {
            last_project: Some("0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85".into()),
            model: Some("gpt \"é\" 🤖".into()),
            effort: Some("max".into()),
        }
    }

    /// The keychain of the computer where the app is only worked on stays untouched.
    #[cfg(not(windows))]
    #[test]
    fn the_key_stays_in_memory() {
        let folder = TempDir::new().unwrap();
        let first = settings(&folder);
        assert!(!first.load().keeps_key);
        first.save_server("100.101.102.103", Some(KEY)).unwrap();
        assert_eq!(first.load().url.as_deref(), Some(URL));
        assert_eq!(first.load().key.as_deref(), Some(KEY));
        let file = folder.path().join("config").join("settings.json");
        assert!(!fs::read_to_string(file).unwrap().contains(KEY));
        // Without a new key the old one stays.
        first.save_server("jetson", None).unwrap();
        assert_eq!(first.load().key.as_deref(), Some(KEY));
        first.save_choices(choices()).unwrap();
        assert_eq!(first.load().url.as_deref(), Some("http://jetson:8787"));

        let after_restart = settings(&folder).load();
        assert_eq!(after_restart.url.as_deref(), Some("http://jetson:8787"));
        assert_eq!(after_restart.key, None);
    }

    /// With the real Credential Manager, under names of its own.
    #[cfg(windows)]
    #[test]
    fn the_key_is_kept_in_the_credential_manager() {
        const NAME: &str = "FTC CAD test: credential manager";
        struct Cleanup;
        impl Drop for Cleanup {
            fn drop(&mut self) {
                let _ = KeyStore::new(NAME).entry().unwrap().delete_credential();
            }
        }
        let _cleanup = Cleanup;
        let folder = TempDir::new().unwrap();
        let file = folder.path().join("settings.json");
        let start = || Settings::new(file.clone(), KeyStore::new(NAME));

        assert_eq!(start().load().key, None);
        assert!(start().load().keeps_key);
        start().save_server("jetson", Some(KEY)).unwrap();
        assert_eq!(start().load().key.as_deref(), Some(KEY));
        assert!(!fs::read_to_string(&file).unwrap().contains(KEY));
        start().save_server("jetson", Some("another-key")).unwrap();
        assert_eq!(start().load().key.as_deref(), Some("another-key"));

        KeyStore::new(NAME)
            .entry()
            .unwrap()
            .delete_credential()
            .unwrap();
        assert_eq!(start().load().key, None);
    }
}
