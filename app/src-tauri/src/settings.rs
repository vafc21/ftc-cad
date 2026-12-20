//! The server's address, this laptop's key for it, and what the user chose last.
//!
//! The key is sent over plain http, which is only safe inside Tailscale, where everything is
//! encrypted. So no other addresses are taken, and no names, since any computer in the same Wi-Fi
//! can answer to one. While Tailscale is off, its addresses lead to the Wi-Fi's router, so the way is
//! checked before each connection. The key must not appear in a log or in an error.
//!
//! To join, the laptop makes its own key. The web side gets only the key's SHA-256 for the join;
//! the key itself waits in the key store as the pending "joining key" until the server has said yes.

use std::collections::{HashMap, HashSet};
use std::fs;
use std::io::{self, Write};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, UdpSocket};
use std::path::PathBuf;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tauri::ipc::CapabilityBuilder;
use tauri::{AppHandle, Manager, Runtime, State, Url};

const PORT: u16 = 8787;
const MAX_KEY_CHARS: usize = 200;
const MAX_NAME_CHARS: usize = 40;
/// The names of the two entries in the key store.
const SERVER_KEY: &str = "server key";
const JOINING_KEY: &str = "joining key";

const BAD_ADDRESS: &str = "Enter the server's Tailscale IP: the number starting with 100. that the Tailscale app shows. Names such as jetson can't be used.";
const NO_KEY: &str = "Enter this laptop's key.";
const BAD_KEY: &str = "That is not a key. Copy the one that add-laptop showed on the server.";
const DAMAGED_KEY: &str = "The saved key can't be used. Enter the key again in the settings.";
const REFUSED_KEY: &str =
    "Windows did not give the app its saved key. Enter the key again in the settings.";
const NOT_SAVED: &str = "The settings could not be saved. Check that the disk is not full.";
const NO_NAME: &str = "Type your name first.";
const LONG_NAME: &str = "Use at most 40 characters for a name.";
const CANT_JOIN: &str = "This computer can't store the key safely, so it can't join. Ask Vlad.";
/// The join's new key is no longer there, so the server's yes can't be used.
const NO_JOIN: &str = "This computer lost its new key. Ask for a new code.";
#[cfg(windows)]
const NOT_FORGOTTEN: &str = "Windows could not remove the key. Try again.";

/// What the user chose last. The web side checks whether it still makes sense.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct Choices {
    last_project: Option<String>,
    model: Option<String>,
    effort: Option<String>,
    /// The user has turned the 3D view, so it no longer says how.
    knows_view: bool,
}

/// The settings file.
#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct Saved {
    server: Option<String>,
    /// The user's name, which the join sends with the code.
    name: Option<String>,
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
    /// Why a saved key can't be used.
    key_problem: Option<&'static str>,
    name: Option<String>,
    #[serde(flatten)]
    choices: Choices,
}

/// What the web side gets to join: never the key, never the code.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Joining {
    url: String,
    /// The key's SHA-256, as 64 small hex characters, which is all the server keeps.
    key_hash: String,
}

/// A join that the server has not said yes to yet, kept so that the same code typed again, even
/// after a restart, sends the same key. Without `Debug`, because it holds the key.
#[derive(Serialize, Deserialize)]
struct Pending {
    url: String,
    /// Of the code as `code_hash` writes it. The code itself is never kept.
    code_hash: String,
    key: String,
}

pub struct Settings {
    file: PathBuf,
    keys: KeyStore,
    saved: Mutex<Saved>,
    /// The addresses that the web side may send requests to.
    allowed: Mutex<HashSet<String>>,
    /// Whether this laptop may join with a key store that forgets the key when the app closes.
    /// Only where the app is worked on: elsewhere every restart would need a new code.
    pub forgetful_join_ok: bool,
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
        saved.name = saved.name.and_then(|name| check_name(&name).ok());
        Settings {
            file,
            keys,
            saved: Mutex::new(saved),
            allowed: Mutex::default(),
            forgetful_join_ok: false,
        }
    }

    fn load(&self) -> Loaded {
        let Saved {
            server,
            name,
            choices,
        } = lock(&self.saved).clone();
        let (key, key_problem) = match self.keys.read() {
            Ok(key) => (key, None),
            Err(problem) => (None, Some(problem)),
        };
        Loaded {
            url: server,
            key,
            keeps_key: self.keys.survives_a_restart(),
            key_problem,
            name,
            choices,
        }
    }

    fn save_name(&self, typed: &str) -> Result<Loaded, String> {
        let name = check_name(typed)?;
        let mut saved = lock(&self.saved);
        let after = Saved {
            name: Some(name),
            ..saved.clone()
        };
        self.write(&after).map_err(|_| NOT_SAVED)?;
        *saved = after;
        drop(saved);
        Ok(self.load())
    }

    /// Makes a key for this address and code, or takes the one made for them before, and keeps it
    /// as the pending one. Saves nothing else.
    fn begin_join(&self, address: &str, code: &str) -> Result<Joining, String> {
        let url = check_address(address).ok_or(BAD_ADDRESS)?;
        if !self.keys.survives_a_restart() && !self.forgetful_join_ok {
            return Err(CANT_JOIN.into());
        }
        let code_hash = code_hash(code);
        let earlier = self
            .pending()
            .filter(|p| p.url == url && p.code_hash == code_hash);
        let key = match earlier {
            Some(pending) => pending.key,
            None => {
                let pending = Pending {
                    url: url.clone(),
                    code_hash,
                    key: new_key()?,
                };
                let text = serde_json::to_string(&pending).map_err(|_| CANT_JOIN)?;
                self.keys.set(JOINING_KEY, &text)?;
                pending.key
            }
        };
        Ok(Joining {
            url,
            key_hash: hex(&Sha256::digest(key.as_bytes())),
        })
    }

    /// The server has said yes to the join that `key_hash` is from: its pending key becomes this
    /// laptop's key for that address. A yes for another join, such as an older one answered late,
    /// changes nothing. Nothing changes either if a part can't be saved: the file is written first,
    /// and put back if the key can't be stored. The pending key stays then, so that this can be
    /// tried again.
    fn finish_join(&self, address: &str, key_hash: &str) -> Result<Loaded, String> {
        let url = check_address(address).ok_or(BAD_ADDRESS)?;
        let pending = self
            .pending_for(key_hash)
            .filter(|p| p.url == url)
            .ok_or(NO_JOIN)?;
        let mut saved = lock(&self.saved);
        let before = saved.clone();
        let after = Saved {
            server: Some(url),
            ..before.clone()
        };
        self.write(&after).map_err(|_| NOT_SAVED)?;
        if let Err(problem) = self.keys.set(SERVER_KEY, &pending.key) {
            let _ = self.write(&before);
            return Err(problem.into());
        }
        *saved = after;
        drop(saved);
        // The key is kept as this laptop's now, so a pending one left behind would do no harm.
        let _ = self.keys.delete(JOINING_KEY);
        Ok(self.load())
    }

    /// The server has refused the join that `key_hash` is from: its key will never be used. A
    /// refusal for another join drops nothing.
    fn cancel_join(&self, key_hash: &str) -> Result<(), String> {
        self.pending_for(key_hash).ok_or(NO_JOIN)?;
        self.keys.delete(JOINING_KEY).map_err(String::from)
    }

    /// Forgets this laptop's key. The name and the address stay.
    fn forget_key(&self) -> Result<Loaded, String> {
        self.keys.delete(SERVER_KEY)?;
        Ok(self.load())
    }

    /// The pending join. One that can't be read is as good as none.
    fn pending(&self) -> Option<Pending> {
        let text = self.keys.get(JOINING_KEY).ok()??;
        serde_json::from_str::<Pending>(&text)
            .ok()
            .filter(|pending| is_new_key(&pending.key))
    }

    /// The pending join, if `key_hash` is from its key.
    fn pending_for(&self, key_hash: &str) -> Option<Pending> {
        self.pending()
            .filter(|pending| hex(&Sha256::digest(pending.key.as_bytes())) == key_hash)
    }

    /// Without a key, the one that was saved before stays. The errors are for the user. Nothing
    /// changes if a part can't be saved: the file is written first, and put back if the key can't be
    /// stored.
    fn save_server(&self, address: &str, key: Option<&str>) -> Result<(), String> {
        let url = check_address(address).ok_or(BAD_ADDRESS)?;
        let key = key.map(str::trim).filter(|key| !key.is_empty());
        match key {
            Some(key) if !is_key(key) => return Err(BAD_KEY.into()),
            None if !matches!(self.keys.read(), Ok(Some(_))) => return Err(NO_KEY.into()),
            _ => {}
        }
        let mut saved = lock(&self.saved);
        let before = saved.clone();
        let after = Saved {
            server: Some(url),
            ..before.clone()
        };
        self.write(&after).map_err(|_| NOT_SAVED)?;
        if let Some(key) = key
            && let Err(problem) = self.keys.save(key)
        {
            let _ = self.write(&before);
            return Err(problem.into());
        }
        *saved = after;
        Ok(())
    }

    fn save_choices(&self, choices: Choices) -> io::Result<()> {
        let mut saved = lock(&self.saved);
        let after = Saved {
            choices,
            ..saved.clone()
        };
        self.write(&after)?;
        *saved = after;
        Ok(())
    }

    /// Writes another file first, so that a failure never leaves half a file.
    fn write(&self, saved: &Saved) -> io::Result<()> {
        let folder = self.file.parent().ok_or(io::ErrorKind::InvalidInput)?;
        fs::create_dir_all(folder)?;
        let mut file = tempfile::NamedTempFile::new_in(folder)?;
        file.write_all(&serde_json::to_vec_pretty(saved)?)?;
        file.persist(&self.file)?;
        Ok(())
    }

    /// The address in full, and lets the window send requests there: the key is tried with the
    /// server before it is saved. Only addresses that could be saved.
    pub fn check_server<R: Runtime>(
        &self,
        app: &AppHandle<R>,
        address: &str,
    ) -> Result<String, &'static str> {
        let url = check_address(address).ok_or(BAD_ADDRESS)?;
        self.allow(app, &url).map_err(|_| BAD_ADDRESS)?;
        Ok(url)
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

/// The address in full, such as `http://100.101.102.103:8787`, if it is one that Tailscale gives out
/// or this computer.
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
    let host = match url.host_str()? {
        "localhost" => "127.0.0.1",
        host => host,
    };
    let address = ip_address(host)?;
    // `Url` leaves out the usual port of http.
    let port = match url.port() {
        None if rest.ends_with(":80") => 80,
        port => port.unwrap_or(PORT),
    };
    let is_ours = is_tailscale(address) || is_this_computer(address);
    (is_ours && port != 0).then(|| format!("http://{host}:{port}"))
}

/// `host` as in an address, with brackets around an IPv6 one.
fn ip_address(host: &str) -> Option<IpAddr> {
    let inside = host.strip_prefix('[').and_then(|h| h.strip_suffix(']'));
    inside.unwrap_or(host).parse().ok()
}

fn is_tailscale(address: IpAddr) -> bool {
    match address {
        IpAddr::V4(v4) => v4.octets()[0] == 100 && (64..128).contains(&v4.octets()[1]),
        IpAddr::V6(v6) => v6.segments()[..3] == [0xfd7a, 0x115c, 0xa1e0],
    }
}

fn is_this_computer(address: IpAddr) -> bool {
    address == Ipv4Addr::LOCALHOST || address == Ipv6Addr::LOCALHOST
}

/// Whether what is sent to this address stays inside Tailscale, or on this computer. `local` says
/// from which of its own addresses the system would send something there. `owner` finds the network
/// adapter that holds such an address: other networks and VPNs give out addresses in Tailscale's
/// range too, so that alone proves nothing. Without it, the address is enough.
fn goes_through_tailscale(
    url: &str,
    local: impl FnOnce(SocketAddr) -> io::Result<IpAddr>,
    owner: Option<&dyn Fn(IpAddr) -> io::Result<Adapter>>,
) -> bool {
    if check_address(url).as_deref() != Some(url) {
        return false;
    }
    let Ok(url) = Url::parse(url) else {
        return false;
    };
    let (Some(address), Some(port)) = (
        url.host_str().and_then(ip_address),
        url.port_or_known_default(),
    ) else {
        return false;
    };
    let Ok(from) = local(SocketAddr::new(address, port)) else {
        return false;
    };
    if is_this_computer(address) {
        return from.is_loopback();
    }
    is_tailscale(from) && owner.is_none_or(|owner| owner(from).is_ok_and(|a| is_tailscales(&a)))
}

/// A network adapter, as far as the check needs it.
pub struct Adapter {
    /// Set by its maker. Unlike the name that Windows shows, users don't change it.
    pub description: String,
    pub addresses: Vec<IpAddr>,
    pub is_up: bool,
}

/// Tailscale's own adapter holds an address of its IPv6 range. With IPv6 off, its description tells.
fn is_tailscales(adapter: &Adapter) -> bool {
    let has_ours = adapter
        .addresses
        .iter()
        .any(|address| address.is_ipv6() && is_tailscale(*address));
    adapter.is_up && (has_ours || adapter.description.starts_with("Tailscale"))
}

/// The adapter that holds this address, asked fresh each time: Tailscale makes its adapter anew when
/// it is updated.
#[cfg(windows)]
fn adapter_of(address: IpAddr) -> io::Result<Adapter> {
    use windows::Win32::Foundation::{ERROR_BUFFER_OVERFLOW, ERROR_SUCCESS};
    use windows::Win32::NetworkManagement::IpHelper::{
        GAA_FLAG_SKIP_ANYCAST, GAA_FLAG_SKIP_DNS_SERVER, GAA_FLAG_SKIP_MULTICAST,
        GetAdaptersAddresses, IP_ADAPTER_ADDRESSES_LH,
    };
    use windows::Win32::NetworkManagement::Ndis::IfOperStatusUp;
    use windows::Win32::Networking::WinSock::AF_UNSPEC;

    let flags = GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER;
    let mut size: u32 = 16 * 1024;
    // In u64, so that the structures in it are aligned.
    let mut buffer: Vec<u64>;
    loop {
        buffer = vec![0; (size as usize).div_ceil(8)];
        let first = buffer.as_mut_ptr().cast::<IP_ADAPTER_ADDRESSES_LH>();
        // SAFETY: the buffer has `size` bytes, and Windows writes no more than that.
        let result = unsafe {
            GetAdaptersAddresses(AF_UNSPEC.0.into(), flags, None, Some(first), &mut size)
        };
        match result {
            code if code == ERROR_SUCCESS.0 => break,
            code if code == ERROR_BUFFER_OVERFLOW.0 => continue, // `size` is the size it needs now
            code => return Err(io::Error::from_raw_os_error(code as i32)),
        }
    }
    let mut next = buffer.as_ptr().cast::<IP_ADAPTER_ADDRESSES_LH>();
    while !next.is_null() {
        // SAFETY: a list that Windows wrote into the buffer, which lives until the end.
        let adapter = unsafe { &*next };
        let mut addresses = Vec::new();
        let mut unicast = adapter.FirstUnicastAddress;
        while !unicast.is_null() {
            // SAFETY: as above.
            let entry = unsafe { &*unicast };
            addresses.extend(socket_address(entry.Address.lpSockaddr));
            unicast = entry.Next;
        }
        if addresses.contains(&address) {
            // SAFETY: Windows ends the text with a zero.
            let description = unsafe { adapter.Description.to_string() }.unwrap_or_default();
            let is_up = adapter.OperStatus == IfOperStatusUp;
            return Ok(Adapter {
                description,
                addresses,
                is_up,
            });
        }
        next = adapter.Next;
    }
    Err(io::ErrorKind::NotFound.into())
}

#[cfg(windows)]
fn socket_address(address: *const windows::Win32::Networking::WinSock::SOCKADDR) -> Option<IpAddr> {
    use windows::Win32::Networking::WinSock::{AF_INET, AF_INET6, SOCKADDR_IN, SOCKADDR_IN6};
    if address.is_null() {
        return None;
    }
    // SAFETY: Windows gave a valid address; its family says which kind it is.
    unsafe {
        match (*address).sa_family {
            AF_INET => {
                let v4 = &*address.cast::<SOCKADDR_IN>();
                Some(Ipv4Addr::from(u32::from_be(v4.sin_addr.S_un.S_addr)).into())
            }
            AF_INET6 => {
                let v6 = &*address.cast::<SOCKADDR_IN6>();
                Some(Ipv6Addr::from(v6.sin6_addr.u.Byte).into())
            }
            _ => None,
        }
    }
}

/// "Connecting" such a socket only picks the way. Nothing is sent.
fn local_address(target: SocketAddr) -> io::Result<IpAddr> {
    let any: IpAddr = match target {
        SocketAddr::V4(_) => Ipv4Addr::UNSPECIFIED.into(),
        SocketAddr::V6(_) => Ipv6Addr::UNSPECIFIED.into(),
    };
    let socket = UdpSocket::bind((any, 0))?;
    socket.connect(target)?;
    Ok(socket.local_addr()?.ip())
}

/// It goes into a header, and the server makes keys of these characters only.
fn is_key(key: &str) -> bool {
    key.len() <= MAX_KEY_CHARS
        && key
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

/// A key that this laptop made: 64 small hex characters.
fn is_new_key(key: &str) -> bool {
    key.len() == 64 && key.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// 32 random bytes from the system, as 64 small hex characters.
fn new_key() -> Result<String, &'static str> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|_| CANT_JOIN)?;
    Ok(hex(&bytes))
}

fn hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    bytes
        .iter()
        .flat_map(|b| [DIGITS[usize::from(b >> 4)], DIGITS[usize::from(b & 15)]])
        .map(char::from)
        .collect()
}

/// The code as the server reads it (`people.normalize_code`): in capitals, without dashes, spaces,
/// tabs and line breaks, O as 0, I and L as 1. So the same code typed another way gets the same key.
fn code_hash(code: &str) -> String {
    let code: String = code
        .chars()
        .filter(|c| !matches!(c, '-' | ' ' | '\t' | '\r' | '\n'))
        .flat_map(char::to_uppercase) // as Python's `upper`, so a dotless ı is I too
        .map(|c| match c {
            'O' => '0',
            'I' | 'L' => '1',
            c => c,
        })
        .collect();
    hex(&Sha256::digest(code.as_bytes()))
}

fn check_name(typed: &str) -> Result<String, &'static str> {
    let name = typed.trim();
    match name.chars().count() {
        0 => Err(NO_NAME),
        n if n > MAX_NAME_CHARS => Err(LONG_NAME),
        _ => Ok(name.into()),
    }
}

/// The Windows Credential Manager, with two entries: `SERVER_KEY`, this laptop's key, and
/// `JOINING_KEY`, a join's key while the server has not said yes. Where the app is only worked on,
/// the keys are not kept, and the computer's own key store is left alone. Tests keep them in memory
/// too, except the one that tests the Credential Manager itself.
pub struct KeyStore {
    /// The Credential Manager's name for the keys. `None`: in memory only.
    #[cfg(windows)]
    service: Option<&'static str>,
    /// Shared, so that a test can start the app again on the same store.
    memory: Arc<Mutex<HashMap<&'static str, String>>>,
    #[cfg(test)]
    lasting: bool,
    #[cfg(test)]
    fails: Arc<std::sync::atomic::AtomicBool>,
}

/// Why an entry can't be read.
#[derive(Debug)]
#[cfg_attr(not(windows), allow(dead_code))] // only the Credential Manager refuses
enum Unreadable {
    /// It is not text.
    Damaged,
    /// Windows did not give it.
    Refused,
}

impl KeyStore {
    #[cfg_attr(not(windows), allow(unused_variables))]
    pub fn new(service: &'static str) -> KeyStore {
        KeyStore {
            #[cfg(windows)]
            service: Some(service),
            ..KeyStore::in_memory()
        }
    }

    pub fn in_memory() -> KeyStore {
        KeyStore {
            #[cfg(windows)]
            service: None,
            memory: Arc::default(),
            #[cfg(test)]
            lasting: false,
            #[cfg(test)]
            fails: Arc::default(),
        }
    }

    fn survives_a_restart(&self) -> bool {
        #[cfg(test)]
        if self.lasting {
            return true;
        }
        #[cfg(windows)]
        return self.service.is_some();
        #[cfg(not(windows))]
        false
    }

    /// This laptop's key in the Credential Manager, for its test.
    #[cfg(all(windows, test))]
    fn entry(&self) -> Option<keyring::Result<keyring::Entry>> {
        self.entry_named(SERVER_KEY)
    }

    #[cfg(windows)]
    fn entry_named(&self, name: &str) -> Option<keyring::Result<keyring::Entry>> {
        self.service
            .map(|service| keyring::Entry::new(service, name))
    }

    /// The errors of `keyring` are not passed on, because one kind holds what was read.
    fn get(&self, name: &'static str) -> Result<Option<String>, Unreadable> {
        #[cfg(windows)]
        if let Some(entry) = self.entry_named(name) {
            return match entry.and_then(|entry| entry.get_password()) {
                Ok(text) => Ok(Some(text)),
                Err(keyring::Error::NoEntry) => Ok(None),
                Err(keyring::Error::BadEncoding(_)) => Err(Unreadable::Damaged),
                Err(_) => Err(Unreadable::Refused),
            };
        }
        Ok(lock(&self.memory).get(name).cloned())
    }

    fn set(&self, name: &'static str, text: &str) -> Result<(), &'static str> {
        #[cfg(test)]
        if self.fails.load(std::sync::atomic::Ordering::Relaxed) {
            return Err("The key could not be saved.");
        }
        #[cfg(windows)]
        if let Some(entry) = self.entry_named(name) {
            return entry
                .and_then(|entry| entry.set_password(text))
                .map_err(|_| "Windows could not save the key. Try again.");
        }
        lock(&self.memory).insert(name, text.into());
        Ok(())
    }

    /// An entry that is not there is fine.
    fn delete(&self, name: &'static str) -> Result<(), &'static str> {
        #[cfg(windows)]
        if let Some(entry) = self.entry_named(name) {
            return match entry.and_then(|entry| entry.delete_credential()) {
                Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
                Err(_) => Err(NOT_FORGOTTEN),
            };
        }
        lock(&self.memory).remove(name);
        Ok(())
    }

    /// This laptop's key.
    fn read(&self) -> Result<Option<String>, &'static str> {
        match self.get(SERVER_KEY) {
            Ok(Some(key)) if is_key(&key) => Ok(Some(key)),
            Ok(Some(_)) | Err(Unreadable::Damaged) => Err(DAMAGED_KEY),
            Ok(None) => Ok(None),
            Err(Unreadable::Refused) => Err(REFUSED_KEY),
        }
    }

    fn save(&self, key: &str) -> Result<(), &'static str> {
        self.set(SERVER_KEY, key)
    }

    #[cfg(test)]
    fn fail_from_now_on(&self) {
        self.fails.store(true, std::sync::atomic::Ordering::Relaxed);
    }

    /// Survives a restart, as the Credential Manager does.
    #[cfg(test)]
    fn lasting(self) -> KeyStore {
        KeyStore {
            lasting: true,
            ..self
        }
    }

    /// The same store, for the app started again.
    #[cfg(test)]
    fn again(&self) -> KeyStore {
        KeyStore {
            #[cfg(windows)]
            service: self.service,
            memory: self.memory.clone(),
            lasting: self.lasting,
            fails: self.fails.clone(),
        }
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

/// The address in full, so that the web side can tell whether it is another server. Saves nothing.
#[tauri::command]
pub fn check_server<R: Runtime>(
    app: AppHandle<R>,
    settings: State<Settings>,
    address: String,
) -> Result<String, &'static str> {
    settings.check_server(&app, &address)
}

/// The web side asks this before each connection and each request, and sends nothing if it is false.
#[tauri::command]
pub fn is_way_safe(url: String) -> bool {
    // Where the app is only worked on, the address is enough.
    #[cfg(windows)]
    let owner: Option<&dyn Fn(IpAddr) -> io::Result<Adapter>> = Some(&adapter_of);
    #[cfg(not(windows))]
    let owner = None;
    goes_through_tailscale(&url, local_address, owner)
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
pub fn save_name(settings: State<Settings>, name: String) -> Result<Loaded, String> {
    settings.save_name(&name)
}

/// Lets the window send the join to this address, and gives it only the new key's SHA-256.
#[tauri::command]
pub fn begin_join<R: Runtime>(
    app: AppHandle<R>,
    settings: State<Settings>,
    address: String,
    code: String,
) -> Result<Joining, String> {
    let url = settings.check_server(&app, &address)?;
    settings.begin_join(&url, &code)
}

/// After the server's yes to the join that `key_hash` is from.
#[tauri::command]
pub fn finish_join<R: Runtime>(
    app: AppHandle<R>,
    settings: State<Settings>,
    address: String,
    key_hash: String,
) -> Result<Loaded, String> {
    settings.finish_join(&address, &key_hash)?;
    load_settings(app, settings)
}

/// After the server's definite no to the join that `key_hash` is from.
#[tauri::command]
pub fn cancel_join(settings: State<Settings>, key_hash: String) -> Result<(), String> {
    settings.cancel_join(&key_hash)
}

#[tauri::command]
pub fn forget_key(settings: State<Settings>) -> Result<Loaded, String> {
    settings.forget_key()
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
        Settings::new(file, KeyStore::in_memory())
    }

    #[test]
    fn addresses_inside_tailscale_and_this_computer_are_taken() {
        for (typed, url) in [
            ("100.101.102.103", URL),
            ("  http://100.101.102.103:8787/ ", URL),
            ("HTTP://100.101.102.103:80", "http://100.101.102.103:80"),
            ("100.64.0.0", "http://100.64.0.0:8787"),
            ("100.127.255.255:9000", "http://100.127.255.255:9000"),
            ("fd7a:115c:a1e0::1", "http://[fd7a:115c:a1e0::1]:8787"),
            ("[fd7a:115c:a1e0::80]", "http://[fd7a:115c:a1e0::80]:8787"),
            (
                "[fd7a:115c:a1e0:ab12::1]:9000",
                "http://[fd7a:115c:a1e0:ab12::1]:9000",
            ),
            ("127.0.0.1", "http://127.0.0.1:8787"),
            ("::1", "http://[::1]:8787"),
            ("localhost:9000", "http://127.0.0.1:9000"),
        ] {
            assert_eq!(check_address(typed).as_deref(), Some(url), "{typed}");
        }
    }

    /// Names too: without Tailscale, any computer in the same Wi-Fi can answer to one.
    #[test]
    fn every_other_address_is_refused() {
        for typed in [
            "",
            "  ",
            "jetson",
            "jetson:8787",
            "http://jetson",
            "jetson.tail1234.ts.net",
            "localhost.",
            "localhost.example.com",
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
            "jetson.local",
            "https://100.101.102.103",
            "ftp://100.101.102.103",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "100.101.102.103@example.com",
            "http://name:word@100.101.102.103",
            "100.101.102.103/path",
            "100.101.102.103?x",
            "100.101.102.103#x",
            "100.101.102.103:99999",
            "100.101.102.103:0",
            "*",
            "(.*)",
            ":name",
            "100.101. 102.103",
            "3232235781", // 192.168.1.5 as one number
            "0xC0A80105",
        ] {
            assert_eq!(check_address(typed), None, "{typed}");
        }
    }

    /// The local address from which the system would send, for each way it could take.
    #[test]
    fn nothing_is_sent_past_tailscale() {
        let way = |url: &str, from: &str| {
            let from: IpAddr = from.parse().unwrap();
            goes_through_tailscale(url, |_| Ok(from), None)
        };
        assert!(way(URL, "100.64.7.8"));
        assert!(way("http://[fd7a:115c:a1e0::1]:8787", "fd7a:115c:a1e0::9"));
        // Tailscale is off, so it would go to the Wi-Fi's router.
        assert!(!way(URL, "192.168.1.20"));
        assert!(!way(URL, "10.0.0.5"));
        assert!(!way("http://[fd7a:115c:a1e0::1]:8787", "2001:db8::5"));
        assert!(!way(URL, "127.0.0.1"));
        // This computer.
        assert!(way("http://127.0.0.1:8787", "127.0.0.1"));
        assert!(way("http://[::1]:8787", "::1"));
        assert!(!way("http://127.0.0.1:8787", "192.168.1.20"));

        let unreachable = |_| Err(io::ErrorKind::NetworkUnreachable.into());
        assert!(!goes_through_tailscale(URL, unreachable, None));
        // Never asked about an address that the app does not use.
        for other in [
            "http://example.com:8787",
            "http://8.8.8.8:8787",
            "jetson",
            "",
        ] {
            assert!(!goes_through_tailscale(other, |_| panic!("{other}"), None));
        }
    }

    fn adapter(description: &str, addresses: &[&str]) -> io::Result<Adapter> {
        Ok(Adapter {
            description: description.into(),
            addresses: addresses.iter().map(|a| a.parse().unwrap()).collect(),
            is_up: true,
        })
    }

    /// School and phone networks, and other VPNs, give out addresses in Tailscale's range too.
    #[test]
    fn the_address_must_belong_to_tailscales_adapter() {
        let way = |from: &str, owner: io::Result<Adapter>| {
            let from: IpAddr = from.parse().unwrap();
            let owner = std::cell::RefCell::new(Some(owner));
            let lookup = |ip: IpAddr| {
                assert_eq!(ip, from); // the address that the system picked
                owner.borrow_mut().take().unwrap()
            };
            goes_through_tailscale(URL, |_| Ok(from), Some(&lookup))
        };
        let tailscale = ["100.71.3.4", "fd7a:115c:a1e0::4"];
        assert!(way("100.71.3.4", adapter("Tailscale Tunnel", &tailscale)));
        assert!(way(
            "100.71.3.4",
            adapter("Wintun Userspace Tunnel", &tailscale)
        ));
        assert!(way(
            "100.71.3.4",
            adapter("Tailscale Tunnel", &["100.71.3.4"])
        )); // IPv6 off
        assert!(!way(
            "100.71.3.4",
            adapter("Intel(R) Wi-Fi 6 AX201", &["100.71.3.4"])
        ));
        assert!(!way(
            "100.96.0.7",
            adapter("Cloudflare WARP Interface Tunnel", &["100.96.0.7"])
        ));
        assert!(!way(
            "100.71.3.4",
            adapter("WireGuard Tunnel", &["100.71.3.4", "fd00::4"])
        ));
        assert!(!way("100.71.3.4", Err(io::ErrorKind::NotFound.into())));
        let down = Adapter {
            is_up: false,
            ..adapter("Tailscale Tunnel", &tailscale).unwrap()
        };
        assert!(!way("100.71.3.4", Ok(down)));
        // This computer needs no adapter.
        let nobody = |_: IpAddr| -> io::Result<Adapter> { panic!("asked") };
        let to_here = |_| Ok(IpAddr::V4(Ipv4Addr::LOCALHOST));
        assert!(goes_through_tailscale(
            "http://127.0.0.1:8787",
            to_here,
            Some(&nobody)
        ));
    }

    #[test]
    fn the_system_tells_the_way_to_this_computer() {
        for url in ["http://127.0.0.1:8787", "http://[::1]:8787"] {
            assert!(goes_through_tailscale(url, local_address, None), "{url}");
        }
    }

    #[cfg(windows)]
    #[test]
    fn windows_tells_the_adapter_of_an_address() {
        let loopback = adapter_of(IpAddr::V4(Ipv4Addr::LOCALHOST)).unwrap();
        assert!(loopback.is_up, "{}", loopback.description);
        assert!(
            loopback
                .addresses
                .contains(&IpAddr::V4(Ipv4Addr::LOCALHOST))
        );
        assert!(!is_tailscales(&loopback), "{}", loopback.description);
        let nowhere = IpAddr::V4(Ipv4Addr::new(100, 64, 254, 253));
        assert!(adapter_of(nowhere).is_err());
    }

    #[test]
    fn keys_are_checked_and_never_repeated_in_the_answer() {
        let folder = TempDir::new().unwrap();
        let settings = settings(&folder);
        for bad in ["two words", "Schlüssel", "key\r\nHost: x", &"k".repeat(201)] {
            let error = settings.save_server("127.0.0.1", Some(bad)).unwrap_err();
            assert!(!error.contains(bad), "{error}");
        }
        for missing in [None, Some(""), Some("  ")] {
            let error = settings.save_server("127.0.0.1", missing).unwrap_err();
            assert!(error.contains("key"), "{error}");
        }
        assert_eq!(settings.load().url, None);
    }

    #[test]
    fn a_refused_address_changes_nothing() {
        let folder = TempDir::new().unwrap();
        let settings = settings(&folder);
        let error = settings.save_server("example.com", Some(KEY)).unwrap_err();
        assert!(error.contains("Tailscale IP"), "{error}");
        assert!(error.contains("jetson"), "{error}"); // names are the usual mistake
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
        // The second one was allowed by an earlier version.
        for url in ["http://example.com:8787", "http://jetson:8787"] {
            let text = format!(r#"{{"server": "{url}", "model": "opus"}}"#);
            fs::write(folder.path().join("config").join("settings.json"), text).unwrap();
            let loaded = settings(&folder).load();
            assert_eq!(loaded.url, None);
            assert_eq!(loaded.choices.model.as_deref(), Some("opus"));
        }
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
            knows_view: true,
        }
    }

    #[test]
    fn a_settings_file_that_cant_be_written_leaves_the_key_as_it_was() {
        let folder = TempDir::new().unwrap();
        let settings = settings(&folder);
        settings.save_server("127.0.0.1", Some(KEY)).unwrap();
        // The file can't be replaced, because a folder is in its place.
        let file = folder.path().join("config").join("settings.json");
        fs::remove_file(&file).unwrap();
        fs::create_dir(&file).unwrap();
        let error = settings
            .save_server("100.101.102.103", Some("other-key"))
            .unwrap_err();
        assert!(error.contains("saved"), "{error}");
        let loaded = settings.load();
        assert_eq!(loaded.url.as_deref(), Some("http://127.0.0.1:8787"));
        assert_eq!(loaded.key.as_deref(), Some(KEY));
        // Choices too are only taken over once they are written.
        assert!(settings.save_choices(choices()).is_err());
        assert_eq!(settings.load().choices, Choices::default());
    }

    #[test]
    fn a_key_that_cant_be_stored_leaves_the_address_as_it_was() {
        let folder = TempDir::new().unwrap();
        let first = settings(&folder);
        first.save_server("127.0.0.1", Some(KEY)).unwrap();
        first.keys.fail_from_now_on();
        let error = first
            .save_server("100.101.102.103", Some("other-key"))
            .unwrap_err();
        assert!(error.contains("key"), "{error}");
        assert_eq!(first.load().url.as_deref(), Some("http://127.0.0.1:8787"));
        assert_eq!(first.load().key.as_deref(), Some(KEY));
        let after_restart = settings(&folder).load();
        assert_eq!(after_restart.url.as_deref(), Some("http://127.0.0.1:8787"));
    }

    /// The keychain of the computer where the app is only worked on stays untouched.
    #[cfg(not(windows))]
    #[test]
    fn the_key_stays_in_memory() {
        assert!(!KeyStore::new("FTC CAD test: memory").survives_a_restart());
        let folder = TempDir::new().unwrap();
        let first = settings(&folder);
        assert!(!first.load().keeps_key);
        first.save_server("100.101.102.103", Some(KEY)).unwrap();
        assert_eq!(first.load().url.as_deref(), Some(URL));
        assert_eq!(first.load().key.as_deref(), Some(KEY));
        let file = folder.path().join("config").join("settings.json");
        assert!(!fs::read_to_string(file).unwrap().contains(KEY));
        // Without a new key the old one stays.
        first.save_server("127.0.0.1", None).unwrap();
        assert_eq!(first.load().key.as_deref(), Some(KEY));
        first.save_choices(choices()).unwrap();
        assert_eq!(first.load().url.as_deref(), Some("http://127.0.0.1:8787"));

        let after_restart = settings(&folder).load();
        assert_eq!(after_restart.url.as_deref(), Some("http://127.0.0.1:8787"));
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
                let _ = KeyStore::new(NAME)
                    .entry()
                    .unwrap()
                    .unwrap()
                    .delete_credential();
            }
        }
        let _cleanup = Cleanup;
        let folder = TempDir::new().unwrap();
        let file = folder.path().join("settings.json");
        let start = || Settings::new(file.clone(), KeyStore::new(NAME));

        assert_eq!(start().load().key, None);
        assert!(start().load().keeps_key);
        start().save_server("127.0.0.1", Some(KEY)).unwrap();
        assert_eq!(start().load().key.as_deref(), Some(KEY));
        assert!(!fs::read_to_string(&file).unwrap().contains(KEY));
        start()
            .save_server("127.0.0.1", Some("another-key"))
            .unwrap();
        assert_eq!(start().load().key.as_deref(), Some("another-key"));

        // Written by something else: not text, or not a key. Neither is used.
        let entry = KeyStore::new(NAME).entry().unwrap().unwrap();
        entry.set_secret(&[1, 2, 3]).unwrap();
        assert_eq!(start().load().key, None);
        assert_eq!(start().load().key_problem, Some(DAMAGED_KEY));
        entry.set_password("two words").unwrap();
        assert_eq!(start().load().key, None);
        assert_eq!(start().load().key_problem, Some(DAMAGED_KEY));
        assert!(start().save_server("127.0.0.1", None).is_err());

        KeyStore::new(NAME)
            .entry()
            .unwrap()
            .unwrap()
            .delete_credential()
            .unwrap();
        assert_eq!(start().load().key, None);
    }

    /// The sentence of a refusal. Without `unwrap_err`, which would need `Debug` for what holds keys.
    fn refused<T>(result: Result<T, String>) -> String {
        match result {
            Ok(_) => panic!("not refused"),
            Err(sentence) => sentence,
        }
    }

    const CODE: &str = "7K3M-Q9TX-2HBD";

    /// A computer whose key store keeps the key, and the same file and store after a restart.
    struct Lasting {
        folder: TempDir,
        keys: KeyStore,
    }

    impl Lasting {
        fn new() -> Lasting {
            Lasting {
                folder: TempDir::new().unwrap(),
                keys: KeyStore::in_memory().lasting(),
            }
        }

        fn start(&self) -> Settings {
            let file = self.folder.path().join("config").join("settings.json");
            Settings::new(file, self.keys.again())
        }

        fn pending(&self) -> Option<String> {
            self.keys.get(JOINING_KEY).unwrap()
        }

        fn file(&self) -> String {
            fs::read_to_string(self.folder.path().join("config").join("settings.json"))
                .unwrap_or_default()
        }
    }

    fn sha256_hex(text: &str) -> String {
        hex(&Sha256::digest(text.as_bytes()))
    }

    fn pending_key(text: &str) -> String {
        let value: serde_json::Value = serde_json::from_str(text).unwrap();
        value["key"].as_str().unwrap().to_string()
    }

    #[test]
    fn a_join_makes_a_key_and_gives_out_only_its_sha256() {
        let computer = Lasting::new();
        let joining = computer
            .start()
            .begin_join("100.101.102.103", CODE)
            .unwrap();
        assert_eq!(joining.url, URL);
        let key = pending_key(&computer.pending().unwrap());
        assert_eq!(key.len(), 64);
        assert!(
            key.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        );
        assert_eq!(joining.key_hash, sha256_hex(&key));
        let sent = serde_json::to_string(&joining).unwrap();
        assert!(!sent.contains(&key), "{sent}");
        assert!(!sent.contains(CODE), "{sent}");
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&sent).unwrap(),
            serde_json::json!({"url": URL, "keyHash": joining.key_hash})
        );
        // Nothing is kept as this laptop's key yet.
        assert_eq!(computer.start().load().key, None);
        assert_eq!(computer.start().load().url, None);
        assert!(!computer.file().contains(&key));
    }

    #[test]
    fn the_same_code_again_gets_the_same_key_after_a_restart() {
        let computer = Lasting::new();
        let first = computer.start().begin_join(URL, CODE).unwrap();
        let before = computer.pending().unwrap();
        // Typed another way: small letters, spaces, no dashes.
        let again = computer
            .start()
            .begin_join("100.101.102.103", " 7k3m q9tx 2hbd ")
            .unwrap();
        assert_eq!(again.key_hash, first.key_hash);
        assert_eq!(
            pending_key(&computer.pending().unwrap()),
            pending_key(&before)
        );
        let without_dashes = computer.start().begin_join(URL, "7K3MQ9TX2HBD").unwrap();
        assert_eq!(without_dashes.key_hash, first.key_hash);
    }

    #[test]
    fn another_code_or_address_gets_a_new_key() {
        let computer = Lasting::new();
        let settings = computer.start();
        let first = settings.begin_join(URL, CODE).unwrap();
        let other_code = settings.begin_join(URL, "7K3M-Q9TX-2HBE").unwrap();
        assert_ne!(other_code.key_hash, first.key_hash);
        let other_address = settings
            .begin_join("100.101.102.104", "7K3M-Q9TX-2HBE")
            .unwrap();
        assert_ne!(other_address.key_hash, other_code.key_hash);
        assert_eq!(other_address.url, "http://100.101.102.104:8787");
        // Only the last one is pending: the first code now gets a new key too.
        let first_again = settings.begin_join(URL, CODE).unwrap();
        assert_ne!(first_again.key_hash, first.key_hash);
    }

    #[test]
    fn the_typed_code_is_never_stored() {
        let computer = Lasting::new();
        let typed = "7k3m-q9tx 2hbd";
        computer.start().begin_join(URL, typed).unwrap();
        let pending = computer.pending().unwrap();
        for spelling in [
            typed,
            CODE,
            "7K3MQ9TX2HBD",
            "7k3mq9tx2hbd",
            "7K3M",
            "Q9TX",
            "2HBD",
        ] {
            assert!(
                !pending.to_lowercase().contains(&spelling.to_lowercase()),
                "{spelling}"
            );
        }
        assert!(!computer.file().to_lowercase().contains("7k3m"));
    }

    #[test]
    fn finishing_a_join_keeps_the_key_and_the_address_and_drops_the_pending_one() {
        let computer = Lasting::new();
        let settings = computer.start();
        let joining = settings.begin_join("100.101.102.103", CODE).unwrap();
        let key = pending_key(&computer.pending().unwrap());
        let loaded = settings
            .finish_join("100.101.102.103", &joining.key_hash)
            .unwrap();
        assert_eq!(loaded.url.as_deref(), Some(URL));
        assert_eq!(loaded.key.as_deref(), Some(key.as_str()));
        assert_eq!(sha256_hex(&key), joining.key_hash);
        assert_eq!(computer.pending(), None);
        assert!(!computer.file().contains(&key));
        let after_restart = computer.start().load();
        assert_eq!(after_restart.url.as_deref(), Some(URL));
        assert_eq!(after_restart.key.as_deref(), Some(key.as_str()));
        // Nothing is pending any more, so nothing more can be finished.
        let error = refused(computer.start().finish_join(URL, &joining.key_hash));
        assert_eq!(error, NO_JOIN);
        assert_eq!(computer.start().load().key.as_deref(), Some(key.as_str()));
        // A pending key for another address is not taken for this one.
        let settings = computer.start();
        let elsewhere = settings.begin_join("100.101.102.104", CODE).unwrap();
        assert!(settings.finish_join(URL, &elsewhere.key_hash).is_err());
        assert_eq!(settings.load().key.as_deref(), Some(key.as_str()));
        assert_eq!(settings.load().url.as_deref(), Some(URL));
    }

    #[test]
    fn a_refused_join_drops_the_pending_key() {
        let computer = Lasting::new();
        let settings = computer.start();
        let joining = settings.begin_join(URL, CODE).unwrap();
        settings.cancel_join(&joining.key_hash).unwrap();
        assert_eq!(computer.pending(), None);
        assert!(settings.finish_join(URL, &joining.key_hash).is_err());
        assert_eq!(settings.load().key, None);
    }

    #[test]
    fn a_computer_that_forgets_the_key_cannot_join() {
        let folder = TempDir::new().unwrap();
        let mut forgetful = settings(&folder);
        assert!(!forgetful.load().keeps_key);
        assert_eq!(refused(forgetful.begin_join(URL, CODE)), CANT_JOIN);
        assert_eq!(forgetful.keys.get(JOINING_KEY).unwrap(), None);
        // Where the app is only worked on, the key may stay in memory.
        forgetful.forgetful_join_ok = true;
        let joining = forgetful.begin_join(URL, CODE).unwrap();
        assert_eq!(
            forgetful
                .finish_join(URL, &joining.key_hash)
                .unwrap()
                .url
                .as_deref(),
            Some(URL)
        );
    }

    #[test]
    fn a_join_to_an_address_outside_tailscale_is_refused() {
        let computer = Lasting::new();
        for address in ["example.com", "jetson", "192.168.1.5", "8.8.8.8", ""] {
            let error = refused(computer.start().begin_join(address, CODE));
            assert_eq!(error, BAD_ADDRESS, "{address}");
            assert_eq!(computer.pending(), None, "{address}");
            assert_eq!(
                refused(computer.start().finish_join(address, &"0".repeat(64))),
                BAD_ADDRESS
            );
        }
        assert_eq!(computer.start().load().url, None);
    }

    #[test]
    fn the_name_is_saved_and_an_empty_one_is_refused() {
        let folder = TempDir::new().unwrap();
        let first = settings(&folder);
        assert_eq!(first.load().name, None);
        assert_eq!(
            first.save_name("  Zoë Sam  ").unwrap().name.as_deref(),
            Some("Zoë Sam")
        );
        for empty in ["", "   ", "\t\n"] {
            assert_eq!(refused(first.save_name(empty)), NO_NAME, "{empty:?}");
        }
        let long = "é".repeat(41);
        assert_eq!(
            refused(first.save_name(&long)),
            "Use at most 40 characters for a name."
        );
        assert_eq!(first.load().name.as_deref(), Some("Zoë Sam"));
        let forty = format!(" {} ", "é".repeat(40));
        first.save_name(&forty).unwrap();
        first.save_choices(choices()).unwrap();
        let after_restart = settings(&folder).load();
        assert_eq!(after_restart.name.as_deref(), Some("é".repeat(40).as_str()));
        assert_eq!(after_restart.choices, choices());
    }

    #[test]
    fn forgetting_the_key_keeps_the_name_and_the_address() {
        let computer = Lasting::new();
        let settings = computer.start();
        settings.save_name("Sam").unwrap();
        let joining = settings.begin_join(URL, CODE).unwrap();
        settings.finish_join(URL, &joining.key_hash).unwrap();
        let loaded = settings.forget_key().unwrap();
        assert_eq!(loaded.key, None);
        assert_eq!(loaded.url.as_deref(), Some(URL));
        assert_eq!(loaded.name.as_deref(), Some("Sam"));
        let after_restart = computer.start().load();
        assert_eq!(after_restart.key, None);
        assert_eq!(after_restart.url.as_deref(), Some(URL));
        assert_eq!(after_restart.name.as_deref(), Some("Sam"));
        // Without a key there is nothing to forget.
        assert_eq!(computer.start().forget_key().unwrap().key, None);
    }

    #[test]
    fn a_key_that_cant_be_stored_at_the_end_of_a_join_leaves_the_address_as_it_was() {
        let computer = Lasting::new();
        let settings = computer.start();
        settings.save_server("127.0.0.1", Some(KEY)).unwrap();
        let joining = settings.begin_join(URL, CODE).unwrap();
        let pending = computer.pending().unwrap();
        settings.keys.fail_from_now_on();
        let error = refused(settings.finish_join(URL, &joining.key_hash));
        assert!(error.contains("key"), "{error}");
        assert!(!error.contains(&pending_key(&pending)), "{error}");
        assert_eq!(
            settings.load().url.as_deref(),
            Some("http://127.0.0.1:8787")
        );
        assert_eq!(settings.load().key.as_deref(), Some(KEY));
        let after_restart = computer.start().load();
        assert_eq!(after_restart.url.as_deref(), Some("http://127.0.0.1:8787"));
        // The pending key stays, so that the join can be finished later.
        assert_eq!(computer.pending(), Some(pending));
    }

    /// As the server reads a code: O is 0, I and L are 1. Otherwise a code typed again after a lost
    /// answer could make a new key, and the one the server took would be gone.
    #[test]
    fn a_code_typed_as_the_server_reads_it_gets_the_same_key() {
        let computer = Lasting::new();
        let first = computer.start().begin_join(URL, "7K3M-Q9TX-2HB0").unwrap();
        for typed in [
            "7K3M-Q9TX-2HBO",
            "7k3m q9tx 2hb0",
            "7k3m-q9tx-2hbo",
            "\t7K3MQ9TX2HB0\r\n",
        ] {
            let again = computer.start().begin_join(URL, typed).unwrap();
            assert_eq!(again.key_hash, first.key_hash, "{typed:?}");
        }
        let ones = computer.start().begin_join(URL, "7K3M-Q9TX-21B1").unwrap();
        assert_ne!(ones.key_hash, first.key_hash);
        for typed in [
            "7K3M-Q9TX-2IBL",
            "7k3m-q9tx-2ibl",
            "7K3M Q9TX 2LBI",
            "7K3M-Q9TX-2ıBL",
        ] {
            let again = computer.start().begin_join(URL, typed).unwrap();
            assert_eq!(again.key_hash, ones.key_hash, "{typed:?}");
        }
    }

    /// A late answer for an older join never stores the newer join's key.
    #[test]
    fn a_yes_for_another_join_finishes_nothing() {
        let computer = Lasting::new();
        let settings = computer.start();
        let older = settings.begin_join(URL, CODE).unwrap();
        let newer = settings.begin_join(URL, "7K3M-Q9TX-2HBE").unwrap();
        let pending = computer.pending().unwrap();
        assert_eq!(refused(settings.finish_join(URL, &older.key_hash)), NO_JOIN);
        assert_eq!(refused(settings.finish_join(URL, "")), NO_JOIN);
        assert_eq!(settings.load().key, None);
        assert_eq!(settings.load().url, None);
        assert_eq!(computer.pending(), Some(pending));
        let loaded = settings.finish_join(URL, &newer.key_hash).unwrap();
        assert_eq!(loaded.url.as_deref(), Some(URL));
    }

    /// A late refusal for an older join never drops the newer join's key.
    #[test]
    fn a_no_for_another_join_drops_nothing() {
        let computer = Lasting::new();
        let settings = computer.start();
        let older = settings.begin_join(URL, CODE).unwrap();
        let newer = settings.begin_join(URL, "7K3M-Q9TX-2HBE").unwrap();
        let pending = computer.pending().unwrap();
        assert_eq!(refused(settings.cancel_join(&older.key_hash)), NO_JOIN);
        assert_eq!(computer.pending(), Some(pending));
        settings.cancel_join(&newer.key_hash).unwrap();
        assert_eq!(computer.pending(), None);
        // Nothing pending: nothing to drop.
        assert_eq!(refused(settings.cancel_join(&newer.key_hash)), NO_JOIN);
    }
}
