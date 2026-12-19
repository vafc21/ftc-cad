//! The permissions of the window, with the real plugin and the real files. Windows doesn't let a
//! test program open Tauri's windows.
#![cfg(not(windows))]

use ftccad_app::settings::{KeyStore, Settings};
use tauri::http::{HeaderName, HeaderValue};
use tauri::ipc::{CallbackFn, InvokeBody};
use tauri::test::{INVOKE_KEY, MockRuntime, get_ipc_response, mock_builder};
use tauri::webview::InvokeRequest;
use tauri::{WebviewWindow, WebviewWindowBuilder};

/// Whether the window may send a request there. This command only prepares it, so nothing is sent.
fn is_open(window: &WebviewWindow<MockRuntime>, url: &str) -> bool {
    let config = serde_json::json!({"method": "GET", "url": url, "headers": []}).to_string();
    let config: HeaderValue = config.parse().unwrap();
    let request = InvokeRequest {
        cmd: "plugin:http|fetch".into(),
        callback: CallbackFn(0),
        error: CallbackFn(1),
        url: "tauri://localhost".parse().unwrap(),
        body: InvokeBody::Raw(vec![]),
        headers: [(HeaderName::from_static("client-config"), config)]
            .into_iter()
            .collect(),
        invoke_key: INVOKE_KEY.into(),
    };
    match get_ipc_response(window, request) {
        Ok(_) => true,
        Err(error) => {
            assert!(error.to_string().contains("not allowed"), "{error}");
            false
        }
    }
}

#[test]
fn the_window_can_send_requests_to_the_server_and_nowhere_else() {
    let app = mock_builder()
        .plugin(tauri_plugin_http::init())
        .build(tauri::generate_context!(test = true))
        .unwrap();
    let window = WebviewWindowBuilder::new(&app, "main", Default::default())
        .build()
        .unwrap();
    let settings = Settings::new("settings.json".into(), KeyStore::new("FTC CAD test"));
    let others = [
        "http://example.com:8787/",
        // The update check is sent by Rust, never by the window (src/updates.rs).
        "https://api.github.com/repos/vafc21/ftc-cad/releases/latest",
        "http://100.101.102.104:8787/",
        "http://100.101.102.103:8788/",
        "https://100.101.102.103:8787/",
        "http://127.0.0.1:8787/",
        "http://[fd7a:115c:a1e0::2]:8787/",
        "http://[fd7a:115c:a1e0::1]:8788/",
    ];
    // Checking an address opens it too, so that the key can be tried before it is saved.
    let checked = settings
        .check_server(app.handle(), " 100.101.102.105 ")
        .unwrap();
    assert_eq!(checked, "http://100.101.102.105:8787");
    assert!(is_open(&window, "http://100.101.102.105:8787/models"));
    assert!(settings.check_server(app.handle(), "jetson").is_err());
    assert!(!is_open(&window, "http://jetson:8787/models"));
    for url in [
        "http://100.101.102.103:8787",
        "http://[fd7a:115c:a1e0::1]:8787",
        "http://127.0.0.1:80",
    ] {
        assert!(!is_open(&window, url), "{url}");
        settings.allow(app.handle(), url).unwrap();
        for path in ["/models", "/projects/a%2Fb?version=1"] {
            assert!(is_open(&window, &format!("{url}{path}")), "{url}{path}");
        }
        for other in others {
            assert!(!is_open(&window, other), "{other} after {url}");
        }
    }
}
