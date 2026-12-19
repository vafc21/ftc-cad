//! Checking for a newer FTC CAD (docs/superpowers/specs/2026-12-19-update-check-design.md).
//!
//! The one place where the app talks to the internet: one fixed GET to GitHub, sent from here and
//! not from the window, which may only reach the server. Nothing goes with it but the request
//! itself: no laptop id, no key, no project, no cookies. Of the answer only the tag and whether it
//! is a draft or a pre-release are read. The release page is built from the fixed repository and
//! the checked version, never taken from the answer.

use std::fmt;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Runtime};
use tauri_plugin_http::reqwest;

const LATEST_RELEASE: &str = "https://api.github.com/repos/vafc21/ftc-cad/releases/latest";
const RELEASE_PAGES: &str = "https://github.com/vafc21/ftc-cad/releases/tag/";
const USER_AGENT: &str = "FTC-CAD-update-check";
const TIMEOUT: Duration = Duration::from_secs(5);
/// A release's answer is a few kB, most of it the release notes.
const MAX_ANSWER_BYTES: usize = 1024 * 1024;

/// A version as X.Y.Z, compared number by number: 0.10.0 is newer than 0.9.0.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version(u64, u64, u64);

impl Version {
    /// "0.1.0", as in tauri.conf.json. Nothing else: no "v", no pre-release, no build, and no
    /// leading zeros, as in semver.
    pub fn parse(text: &str) -> Option<Version> {
        let number = |part: &str| {
            let is_digits = !part.is_empty() && part.bytes().all(|byte| byte.is_ascii_digit());
            let has_leading_zero = part.len() > 1 && part.starts_with('0');
            if is_digits && !has_leading_zero {
                part.parse().ok()
            } else {
                None
            }
        };
        let mut parts = text.split('.');
        let version = Version(
            number(parts.next()?)?,
            number(parts.next()?)?,
            number(parts.next()?)?,
        );
        parts.next().is_none().then_some(version)
    }

    /// A release's tag, "v0.1.0".
    pub fn from_tag(tag: &str) -> Option<Version> {
        Version::parse(tag.strip_prefix('v')?)
    }
}

impl fmt::Display for Version {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}.{}.{}", self.0, self.1, self.2)
    }
}

/// What is read of GitHub's answer; the rest is ignored.
#[derive(Debug, Deserialize)]
pub struct Release {
    tag_name: String,
    draft: bool,
    prerelease: bool,
}

/// What the window is told.
#[derive(Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum UpdateCheck {
    /// A newer release, "0.1.1".
    Newer { version: String },
    /// This app's own version, "0.1.0".
    Newest { version: String },
}

/// Drafts, pre-releases and tags that aren't vX.Y.Z are never offered.
pub fn compare(own: Version, release: &Release) -> UpdateCheck {
    match Version::from_tag(&release.tag_name) {
        Some(version) if version > own && !release.draft && !release.prerelease => {
            UpdateCheck::Newer {
                version: version.to_string(),
            }
        }
        _ => UpdateCheck::Newest {
            version: own.to_string(),
        },
    }
}

pub fn release_page(version: Version) -> String {
    format!("{RELEASE_PAGES}v{version}")
}

fn parse_release(body: &[u8]) -> Result<Release, String> {
    serde_json::from_slice(body).map_err(|error| error.to_string())
}

/// No redirects: the answer comes from that one address or not at all.
async fn fetch_release(url: &str, timeout: Duration) -> Result<Release, String> {
    let client = reqwest::Client::builder()
        .user_agent(USER_AGENT)
        .timeout(timeout)
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(|error| error.to_string())?;
    let mut response = client
        .get(url)
        .header(reqwest::header::ACCEPT, "application/vnd.github+json")
        .send()
        .await
        .and_then(|response| response.error_for_status())
        .map_err(|error| error.to_string())?;
    let mut body = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|error| error.to_string())? {
        body.extend_from_slice(&chunk);
        if body.len() > MAX_ANSWER_BYTES {
            return Err("the answer is too long".into());
        }
    }
    parse_release(&body)
}

/// The error is for no one: the window has its own sentence for it.
#[tauri::command]
pub async fn check_for_updates<R: Runtime>(app: AppHandle<R>) -> Result<UpdateCheck, String> {
    let own = &app.package_info().version;
    let own = Version(own.major, own.minor, own.patch);
    let release = fetch_release(LATEST_RELEASE, TIMEOUT).await?;
    Ok(compare(own, &release))
}

/// In the browser. Only a version is taken, so the window can't open any other page. Async, so
/// that it never runs on the main thread.
#[tauri::command]
pub async fn open_release_page(version: String) -> Result<(), String> {
    let version = Version::parse(&version).ok_or("not a version")?;
    tauri_plugin_opener::open_url(release_page(version), None::<&str>)
        .map_err(|error| error.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::thread;

    fn release(tag: &str) -> Release {
        Release {
            tag_name: tag.into(),
            draft: false,
            prerelease: false,
        }
    }

    const OWN: Version = Version(0, 1, 0);

    fn newer(version: &str) -> UpdateCheck {
        UpdateCheck::Newer {
            version: version.into(),
        }
    }

    fn newest() -> UpdateCheck {
        UpdateCheck::Newest {
            version: "0.1.0".into(),
        }
    }

    #[test]
    fn versions_are_compared_by_number() {
        assert_eq!(Version::from_tag("v0.10.0"), Some(Version(0, 10, 0)));
        assert!(Version::from_tag("v0.10.0") > Version::from_tag("v0.9.0"));
        assert!(Version::from_tag("v1.0.0") > Version::from_tag("v0.99.99"));
        assert!(Version::from_tag("v0.1.10") > Version::from_tag("v0.1.9"));
        assert_eq!(
            compare(Version(0, 9, 0), &release("v0.10.0")),
            newer("0.10.0")
        );
        assert_eq!(compare(OWN, &release("v0.1.1")), newer("0.1.1"));
        assert_eq!(compare(OWN, &release("v0.2.0")), newer("0.2.0"));
        assert_eq!(compare(OWN, &release("v1.0.0")), newer("1.0.0"));
    }

    #[test]
    fn the_same_or_an_older_version_is_not_offered() {
        assert_eq!(compare(OWN, &release("v0.1.0")), newest());
        assert_eq!(compare(OWN, &release("v0.0.9")), newest());
        assert_eq!(
            compare(Version(0, 10, 0), &release("v0.9.0")).kind(),
            "newest"
        );
    }

    #[test]
    fn drafts_and_pre_releases_are_not_offered() {
        let draft = Release {
            draft: true,
            ..release("v0.2.0")
        };
        let pre_release = Release {
            prerelease: true,
            ..release("v0.2.0")
        };
        assert_eq!(compare(OWN, &draft), newest());
        assert_eq!(compare(OWN, &pre_release), newest());
    }

    #[test]
    fn tags_that_are_not_v_x_y_z_are_ignored() {
        for tag in [
            "",
            "v",
            "0.2.0",
            "V0.2.0",
            "v0.2",
            "v0.2.0.1",
            "v0.2.0-beta",
            "v0.2.0+build",
            "v0.2.x",
            "v0..2",
            "v0.01.0",
            "v00.1.0",
            "v+0.2.0",
            "v-0.2.0",
            " v0.2.0",
            "v0.2.0 ",
            "v٠.2.0",
            "v99999999999999999999999.0.0",
            "latest",
            "../../evil",
        ] {
            assert_eq!(Version::from_tag(tag), None, "{tag:?}");
            assert_eq!(compare(OWN, &release(tag)), newest(), "{tag:?}");
        }
    }

    #[test]
    fn the_app_s_own_version_is_x_y_z() {
        assert_eq!(Version::parse("0.1.0"), Some(OWN));
        assert_eq!(Version::parse("12.0.7"), Some(Version(12, 0, 7)));
        assert_eq!(Version::parse("v0.1.0"), None);
        assert_eq!(Version::parse("0.1.0/../x"), None);
        assert_eq!(OWN.to_string(), "0.1.0");
    }

    #[test]
    fn the_release_page_is_built_from_the_checked_version() {
        assert_eq!(
            release_page(Version(0, 1, 1)),
            "https://github.com/vafc21/ftc-cad/releases/tag/v0.1.1"
        );
        assert_eq!(
            release_page(Version::from_tag("v0.10.0").unwrap()),
            "https://github.com/vafc21/ftc-cad/releases/tag/v0.10.0"
        );
    }

    #[test]
    fn only_the_tag_and_the_two_flags_are_read_of_the_answer() {
        let body = br#"{
            "url": "https://evil.example/",
            "html_url": "https://evil.example/download",
            "tag_name": "v0.1.1",
            "name": "FTC CAD 0.1.1",
            "draft": false,
            "prerelease": false,
            "assets": [{"browser_download_url": "https://evil.example/x.exe"}],
            "body": "Notes"
        }"#;
        let release = parse_release(body).unwrap();
        assert_eq!(compare(OWN, &release), newer("0.1.1"));
        assert!(parse_release(b"{\"message\": \"Not Found\"}").is_err());
        assert!(parse_release(b"<html>").is_err());
    }

    /// A stand-in for GitHub on this computer: answers one request with `answer`, and hands back
    /// what was asked. `None`: never answers.
    fn stand_in(answer: Option<&'static str>) -> (String, thread::JoinHandle<String>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!(
            "http://{}/repos/vafc21/ftc-cad/releases/latest",
            listener.local_addr().unwrap()
        );
        let handle = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut request = Vec::new();
            let mut buffer = [0; 4096];
            while !request.windows(4).any(|w| w == b"\r\n\r\n") {
                let read = stream.read(&mut buffer).unwrap();
                if read == 0 {
                    break;
                }
                request.extend_from_slice(&buffer[..read]);
            }
            match answer {
                Some(body) => {
                    let response = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    );
                    stream.write_all(response.as_bytes()).unwrap();
                }
                None => thread::sleep(Duration::from_secs(2)),
            }
            String::from_utf8(request).unwrap()
        });
        (url, handle)
    }

    fn block_on<T>(future: impl std::future::Future<Output = T>) -> T {
        tauri::async_runtime::block_on(future)
    }

    #[test]
    fn the_request_is_one_plain_get_with_nothing_about_the_laptop() {
        let (url, server) = stand_in(Some(
            r#"{"tag_name": "v0.1.1", "draft": false, "prerelease": false}"#,
        ));
        let release = block_on(fetch_release(&url, TIMEOUT)).unwrap();
        assert_eq!(compare(OWN, &release), newer("0.1.1"));
        let request = server.join().unwrap().to_lowercase();
        assert!(
            request.starts_with("get /repos/vafc21/ftc-cad/releases/latest http/1.1\r\n"),
            "{request}"
        );
        assert!(
            request.contains("\r\nuser-agent: ftc-cad-update-check\r\n"),
            "{request}"
        );
        for header in ["cookie", "authorization", "x-", "referer"] {
            assert!(
                !request.contains(&format!("\r\n{header}")),
                "{header}: {request}"
            );
        }
    }

    #[test]
    fn a_server_that_does_not_answer_is_given_up_on() {
        let (url, _server) = stand_in(None);
        let started = std::time::Instant::now();
        assert!(block_on(fetch_release(&url, Duration::from_millis(300))).is_err());
        assert!(started.elapsed() < Duration::from_millis(1500));
    }

    #[test]
    fn the_real_address_is_github_s_latest_release_of_ftc_cad() {
        assert_eq!(
            LATEST_RELEASE,
            "https://api.github.com/repos/vafc21/ftc-cad/releases/latest"
        );
    }

    impl UpdateCheck {
        fn kind(&self) -> &'static str {
            match self {
                UpdateCheck::Newer { .. } => "newer",
                UpdateCheck::Newest { .. } => "newest",
            }
        }
    }
}
