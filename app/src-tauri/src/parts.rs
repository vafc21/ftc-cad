//! Opening a part's page on its vendor's site, for the parts library.
//!
//! The address comes from the server's list, so it is checked here: only https, and only
//! goBILDA's and REV's own sites, so that the window can't open any other page or program.

use tauri::Url;

/// As the server's vendors.py and the window's lib/parts.ts have them.
const HOSTS: [&str; 4] = [
    "www.gobilda.com",
    "gobilda.com",
    "www.revrobotics.com",
    "revrobotics.com",
];

/// The address as the browser gets it: written anew from its checked parts. `None` for any other
/// page than a vendor's own.
pub fn vendor_page(url: &str) -> Option<String> {
    let url = Url::parse(url).ok()?;
    let is_own = url.scheme() == "https"
        && url.host_str().is_some_and(|host| HOSTS.contains(&host))
        && url.port().is_none()
        && url.username().is_empty()
        && url.password().is_none();
    is_own.then(|| url.into())
}

/// In the browser. Async, so that it never runs on the main thread.
#[tauri::command]
pub async fn open_part_page(url: String) -> Result<(), String> {
    let page = vendor_page(&url).ok_or("not a vendor's page")?;
    tauri_plugin_opener::open_url(page, None::<&str>).map_err(|error| error.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_vendors_own_pages_open() {
        for url in [
            "https://www.gobilda.com/1120-series-u-channel-11-hole-288mm-length/",
            "https://gobilda.com/x/",
            "https://www.revrobotics.com/rev-41-1300/",
            "https://revrobotics.com/rev-41-1300/?a=1",
        ] {
            assert_eq!(vendor_page(url).as_deref(), Some(url));
        }
        // The host is compared as a browser reads it.
        assert_eq!(
            vendor_page("HTTPS://WWW.GOBILDA.COM:443/x").as_deref(),
            Some("https://www.gobilda.com/x")
        );
    }

    #[test]
    fn nothing_else_opens() {
        for url in [
            "",
            "www.gobilda.com/x",
            "http://www.gobilda.com/x",
            "file:///C:/Windows/System32/calc.exe",
            "javascript:alert(1)",
            "ms-settings:",
            "https://evil.example/www.gobilda.com",
            "https://www.gobilda.com.evil.example/x",
            "https://evilgobilda.com/x",
            "https://shop.gobilda.com/x",
            "https://www.gobilda.com./x",
            "https://www.gobilda.com@evil.example/x",
            "https://user@www.gobilda.com/x",
            "https://user:pass@www.gobilda.com/x",
            "https://www.gobilda.com:8443/x",
            "https:\\\\evil.example\\@www.gobilda.com/x",
        ] {
            assert_eq!(vendor_page(url), None, "{url:?}");
        }
    }

    #[test]
    fn what_a_shell_could_read_is_written_as_an_address() {
        let page = vendor_page("https://www.gobilda.com/a\" & calc.exe \"").unwrap();
        assert!(!page.contains([' ', '"']), "{page}");
    }
}
