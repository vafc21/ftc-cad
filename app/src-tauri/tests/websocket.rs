//! The WebSocket plugin as the app uses it, see `src/lib/serverClient.ts`: its commands, what it
//! sends and what it passes on. Windows doesn't let a test program open Tauri's windows.
#![cfg(not(windows))]

use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::mpsc::{Receiver, channel};
use std::thread;
use std::time::Duration;

use serde_json::{Value, json};
use tauri::ipc::{CallbackFn, InvokeBody};
use tauri::test::{INVOKE_KEY, MockRuntime, get_ipc_response, mock_builder};
use tauri::webview::InvokeRequest;
use tauri::{WebviewWindow, WebviewWindowBuilder};
use tungstenite::handshake::server::{Request, Response};
use tungstenite::{Bytes, Message};

const CHANNEL: u32 = 7;

/// A window with the plugin and the app's own permissions, and the messages on its channel.
fn window() -> (WebviewWindow<MockRuntime>, Receiver<Value>) {
    let (got, messages) = channel();
    let app = mock_builder()
        .plugin(tauri_plugin_websocket::init())
        .channel_interceptor(move |_, callback, _, body| {
            if callback.0 == CHANNEL
                && let tauri::ipc::InvokeResponseBody::Json(text) = body
            {
                got.send(serde_json::from_str(text).unwrap()).unwrap();
            }
            true
        })
        .build(tauri::generate_context!(test = true))
        .unwrap();
    let window = WebviewWindowBuilder::new(&app, "main", Default::default())
        .build()
        .unwrap();
    std::mem::forget(app); // lives as long as the test
    (window, messages)
}

fn invoke(
    window: &WebviewWindow<MockRuntime>,
    command: &str,
    args: Value,
) -> Result<Value, String> {
    let request = InvokeRequest {
        cmd: format!("plugin:websocket|{command}"),
        callback: CallbackFn(0),
        error: CallbackFn(1),
        url: "tauri://localhost".parse().unwrap(),
        body: InvokeBody::Json(args),
        headers: Default::default(),
        invoke_key: INVOKE_KEY.into(),
    };
    get_ipc_response(window, request)
        .map(|body| body.deserialize().unwrap())
        .map_err(|error| error.as_str().unwrap_or_default().to_string())
}

fn connect(window: &WebviewWindow<MockRuntime>, port: u16) -> Result<Value, String> {
    let url = format!("ws://127.0.0.1:{port}/ws");
    let config = json!({"headers": [["Authorization", "Bearer the-key"]]});
    invoke(
        window,
        "connect",
        json!({"url": url, "onMessage": format!("__CHANNEL__:{CHANNEL}"), "config": config}),
    )
}

fn next(messages: &Receiver<Value>) -> Value {
    messages.recv_timeout(Duration::from_secs(5)).unwrap()
}

#[test]
fn it_sends_the_key_passes_pings_on_and_answers_them() {
    let server = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = server.local_addr().unwrap().port();
    let (heard, from_app) = channel();
    thread::spawn(move || {
        let (stream, _) = server.accept().unwrap();
        let mut socket =
            tungstenite::accept_hdr(stream, |request: &Request, response: Response| {
                let key = request.headers()["authorization"]
                    .to_str()
                    .unwrap()
                    .to_string();
                heard.send(format!("key {key}")).unwrap();
                Ok(response)
            })
            .unwrap();
        socket
            .send(Message::text(r#"{"type":"job.text"}"#))
            .unwrap();
        socket
            .send(Message::Ping(Bytes::from_static(b"ping")))
            .unwrap();
        loop {
            match socket.read() {
                Ok(Message::Pong(data)) => heard.send(format!("pong {data:?}")).unwrap(),
                Ok(Message::Text(text)) => heard.send(format!("text {text}")).unwrap(),
                Ok(Message::Close(frame)) => {
                    heard
                        .send(format!("close {:?}", frame.map(|f| u16::from(f.code))))
                        .unwrap();
                    break;
                }
                Ok(_) => {}
                Err(_) => break,
            }
        }
    });

    let (window, messages) = window();
    let id = connect(&window, port).unwrap();
    assert_eq!(from_app.recv().unwrap(), "key Bearer the-key");
    assert_eq!(
        next(&messages),
        json!({"type": "Text", "data": r#"{"type":"job.text"}"#})
    );
    assert_eq!(
        next(&messages),
        json!({"type": "Ping", "data": [112, 105, 110, 103]})
    );
    // The plugin answers the ping by itself.
    assert_eq!(from_app.recv().unwrap(), r#"pong b"ping""#);

    let text = json!({"type": "Text", "data": "{\"type\":\"job.stop\"}"});
    invoke(&window, "send", json!({"id": id, "message": text})).unwrap();
    assert_eq!(from_app.recv().unwrap(), r#"text {"type":"job.stop"}"#);
    let close = json!({"type": "Close", "data": {"code": 1000, "reason": ""}});
    invoke(&window, "send", json!({"id": id, "message": close})).unwrap();
    assert_eq!(from_app.recv().unwrap(), "close Some(1000)");
}

#[test]
fn a_wrong_key_reads_as_401() {
    let server = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = server.local_addr().unwrap().port();
    thread::spawn(move || {
        let (mut stream, _) = server.accept().unwrap();
        stream.read_exact(&mut [0; 16]).unwrap();
        let body = r#"{"error": "This laptop's key is not valid."}"#;
        let answer = format!(
            "HTTP/1.1 401 Unauthorized\r\ncontent-length: {}\r\n\r\n{body}",
            body.len()
        );
        stream.write_all(answer.as_bytes()).unwrap();
    });
    let (window, _) = window();
    let error = connect(&window, port).unwrap_err();
    assert!(error.starts_with("HTTP error: 401"), "{error}"); // what serverClient.ts looks for
    assert!(!error.contains("the-key"), "{error}");
}

#[test]
fn a_dead_connection_ends_with_a_text() {
    let server = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = server.local_addr().unwrap().port();
    thread::spawn(move || {
        let (stream, _) = server.accept().unwrap();
        let socket = tungstenite::accept(stream).unwrap();
        drop(socket); // without a close
    });
    let (window, messages) = window();
    connect(&window, port).unwrap();
    assert!(next(&messages).is_string()); // serverClient.ts takes any text for a lost connection
}
