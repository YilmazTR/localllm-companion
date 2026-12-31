#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use tauri::{Manager, RunEvent, State};

#[derive(Clone, Serialize)]
struct Connection {
    url: String,
    token: String,
}

#[derive(Deserialize)]
struct Hello {
    port: u16,
}

#[derive(Default)]
struct Sidecar(Mutex<Option<(Child, Connection)>>);

fn command() -> Result<Command, String> {
    if cfg!(debug_assertions) {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..");
        let venv = if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" };
        let python = std::env::var_os("COMPANION_PYTHON").map(PathBuf::from).unwrap_or(root.join(venv));
        let mut c = Command::new(python);
        c.args(["-m", "companion"]).env("PYTHONPATH", root.join("sidecar"));
        return Ok(c);
    }
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let name = if cfg!(windows) { "companion-sidecar.exe" } else { "companion-sidecar" };
    Ok(Command::new(exe.with_file_name(name)))
}

fn start() -> Result<(Child, Connection), String> {
    let mut raw = [0u8; 32];
    getrandom::fill(&mut raw).map_err(|e| e.to_string())?;
    let token: String = raw.iter().map(|b| format!("{b:02x}")).collect();
    let mut cmd = command()?;
    // The token travels in the environment, not in arguments that other users can list.
    cmd.env("COMPANION_TOKEN", &token)
        .env("COMPANION_WATCH_STDIN", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let mut child = cmd.spawn().map_err(|e| format!("The background service could not start: {e}"))?;
    let out = child.stdout.take().ok_or("The background service has no output")?;
    let mut line = String::new();
    BufReader::new(out).read_line(&mut line).map_err(|e| e.to_string())?;
    match serde_json::from_str::<Hello>(&line) {
        Ok(h) => Ok((child, Connection { url: format!("http://127.0.0.1:{}", h.port), token })),
        Err(_) => {
            let _ = child.kill();
            Err("The background service stopped before it was ready.".into())
        }
    }
}

/// Returns the sidecar address, starting it (or restarting it after a crash) when needed.
#[tauri::command(async)]
fn connection(state: State<'_, Sidecar>) -> Result<Connection, String> {
    let mut guard = state.0.lock().map_err(|e| e.to_string())?;
    if let Some((child, conn)) = guard.as_mut() {
        if matches!(child.try_wait(), Ok(None)) {
            return Ok(conn.clone());
        }
    }
    let (child, conn) = start()?;
    *guard = Some((child, conn.clone()));
    Ok(conn)
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .manage(Sidecar::default())
        .invoke_handler(tauri::generate_handler![connection])
        .build(tauri::generate_context!())
        .expect("failed to build the application")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                if let Ok(mut g) = app.state::<Sidecar>().0.lock() {
                    if let Some((mut child, _)) = g.take() {
                        drop(child.stdin.take()); // the sidecar exits when stdin closes
                        std::thread::sleep(std::time::Duration::from_millis(300));
                        let _ = child.kill();
                    }
                }
            }
        });
}
