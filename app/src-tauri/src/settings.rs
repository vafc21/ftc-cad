//! The server's address, this laptop's key for it, and what the user chose last.
//!
//! The key is sent over plain http, which is only safe inside Tailscale, where everything is
//! encrypted. So no other addresses are taken, and no names, since any computer in the same Wi-Fi
//! can answer to one. While Tailscale is off, its addresses lead to the Wi-Fi's router, so the way is
//! checked before each connection. The key must not appear in a log or in an error.

use std::collections::HashSet;
use std::fs;
use std::io::{self, Write};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, UdpSocket};
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, PoisonError};

use serde::{Deserialize, Serialize};
use tauri::ipc::CapabilityBuilder;
use tauri::{AppHandle, Manager, Runtime, State, Url};

const PORT: u16 = 8787;
const MAX_KEY_CHARS: usize = 200;

const BAD_ADDRESS: &str = "Enter the server's Tailscale IP: the number starting with 100. that the Tailscale app shows. Names such as jetson can't be used.";
const NO_KEY: &str = "Enter this laptop's key.";
const BAD_KEY: &str = "That is not a key. Copy the one that add-laptop showed on the server.";
#[cfg(windows)]
const DAMAGED_KEY: &str = "The saved key can't be used. Enter the key again in the settings.";
#[cfg(windows)]
const REFUSED_KEY: &str =
    "Windows did not give the app its saved key. Enter the key again in the settings.";
const NOT_SAVED: &str = "The settings could not be saved. Check that the disk is not full.";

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
        let (key, key_problem) = match self.keys.read() {
            Ok(key) => (key, None),
            Err(problem) => (None, Some(problem)),
        };
        Loaded {
            url: server,
            key,
            keeps_key: self.keys.survives_a_restart(),
            key_problem,
            choices,
        }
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

/// The Windows Credential Manager. Where the app is only worked on, the key is not kept, and the
/// computer's own key store is left alone. Tests keep it in memory too, except the one that tests the
/// Credential Manager itself.
pub struct KeyStore {
    /// The Credential Manager's name for the key. `None`: in memory only.
    #[cfg(windows)]
    service: Option<&'static str>,
    memory: Mutex<Option<String>>,
    #[cfg(test)]
    fails: std::sync::atomic::AtomicBool,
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
            memory: Mutex::default(),
            #[cfg(test)]
            fails: Default::default(),
        }
    }

    fn survives_a_restart(&self) -> bool {
        #[cfg(windows)]
        return self.service.is_some();
        #[cfg(not(windows))]
        false
    }

    #[cfg(windows)]
    fn entry(&self) -> Option<keyring::Result<keyring::Entry>> {
        self.service
            .map(|service| keyring::Entry::new(service, "server key"))
    }

    /// The errors of `keyring` are not passed on, because one kind holds what was read.
    fn read(&self) -> Result<Option<String>, &'static str> {
        #[cfg(windows)]
        if let Some(entry) = self.entry() {
            return match entry.and_then(|entry| entry.get_password()) {
                Ok(key) if is_key(&key) => Ok(Some(key)),
                Ok(_) | Err(keyring::Error::BadEncoding(_)) => Err(DAMAGED_KEY),
                Err(keyring::Error::NoEntry) => Ok(None),
                Err(_) => Err(REFUSED_KEY),
            };
        }
        Ok(lock(&self.memory).clone())
    }

    fn save(&self, key: &str) -> Result<(), &'static str> {
        #[cfg(test)]
        if self.fails.load(std::sync::atomic::Ordering::Relaxed) {
            return Err("The key could not be saved.");
        }
        #[cfg(windows)]
        if let Some(entry) = self.entry() {
            return entry
                .and_then(|entry| entry.set_password(key))
                .map_err(|_| "Windows could not save the key. Try again.");
        }
        *lock(&self.memory) = Some(key.into());
        Ok(())
    }

    #[cfg(test)]
    fn fail_from_now_on(&self) {
        self.fails.store(true, std::sync::atomic::Ordering::Relaxed);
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
}
