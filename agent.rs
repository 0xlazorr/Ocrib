use std::env;
use std::fs::File;
use std::io::{self, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::Command;
use std::thread;
use std::time::Duration;

const DEFAULT_PORT: u16 = 8080;
const DEFAULT_HOST: &str = "127.0.0.1";
const AUTH_KEY_FILE: &str = "auth.key";
const MAX_URL_LEN: usize = 2048;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum AgentState {
    Disconnected,
    Pairing,
    Authenticating,
    Active,
}

fn is_valid_http_url(url: &str) -> bool {
    if url.len() < 10 || url.len() > MAX_URL_LEN {
        return false;
    }
    if !(url.starts_with("http://") || url.starts_with("https://")) {
        return false;
    }
    !url.bytes().any(|b| b < 0x20 || b == 0x7f)
}

fn sanitize_filename(url: &str) -> String {
    let raw = url
        .rsplit('/')
        .next()
        .unwrap_or("downloaded_file")
        .split(['?', '#'])
        .next()
        .unwrap_or("downloaded_file");

    let sanitized: String = raw
        .chars()
        .take(128)
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '.' || c == '_' || c == '-' {
                c
            } else {
                '_'
            }
        })
        .collect();

    if sanitized.is_empty()
        || sanitized.starts_with('.')
        || sanitized.starts_with('-')
        || sanitized == ".."
    {
        "downloaded_file".to_string()
    } else {
        sanitized
    }
}

fn download_file(url: &str, filename: &str) -> Result<(), Box<dyn std::error::Error>> {
    let status = Command::new("curl")
        .arg("--proto")
        .arg("=http,https")
        .arg("--connect-timeout")
        .arg("30")
        .arg("--max-time")
        .arg("300")
        .arg("--max-redirs")
        .arg("5")
        .arg("-L")
        .arg("-o")
        .arg(filename)
        .arg("--")
        .arg(url)
        .status()?;

    if status.success() {
        Ok(())
    } else {
        Err("Failed to download file via curl".into())
    }
}

fn send_desktop_notification(filename: &str) {
    let message = format!("Download Complete: {}", filename);

    #[cfg(target_os = "macos")]
    {
        let _ = Command::new("osascript")
            .arg("-e")
            .arg("on run argv")
            .arg("-e")
            .arg("display notification (item 1 of argv) with title \"Fetch Relay Agent\"")
            .arg("-e")
            .arg("end run")
            .arg("--")
            .arg(&message)
            .status();
    }

    #[cfg(not(target_os = "macos"))]
    {
        if Command::new("which")
            .arg("notify-send")
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
        {
            let _ = Command::new("notify-send")
                .arg("--")
                .arg("Fetch Relay Agent")
                .arg(&message)
                .status();
        }
    }
}

fn get_device_name() -> String {
    hostname::get()
        .map(|h| h.to_string_lossy().into_owned())
        .unwrap_or_else(|_| "UnknownRustDevice".to_string())
}

fn main() -> io::Result<()> {
    let args: Vec<String> = env::args().collect();
    let server_host = args.get(1).map(|s| s.as_str()).unwrap_or(DEFAULT_HOST);
    let server_port = args
        .get(2)
        .and_then(|s| s.parse::<u16>().ok())
        .unwrap_or(DEFAULT_PORT);

    let mut token = String::new();
    let mut has_token = false;

    if Path::new(AUTH_KEY_FILE).exists() {
        if let Ok(mut file) = File::open(AUTH_KEY_FILE) {
            if file.read_to_string(&mut token).is_ok() {
                token = token.trim().to_string();
                if !token.is_empty() {
                    has_token = true;
                }
            }
        }
    }

    println!("Fetch Relay Rust Agent Starting...");
    println!("Connecting to {}:{}", server_host, server_port);

    let mut state = AgentState::Disconnected;

    loop {
        state = AgentState::Disconnected;

        match TcpStream::connect((server_host, server_port)) {
            Ok(mut stream) => {
                let mut buffer = [0u8; 2048];

                if !has_token {
                    state = AgentState::Pairing;
                    let pin: u32 = 100000 + rand::random::<u32>() % 900000;
                    let hostname = get_device_name();

                    println!("\n========================================");
                    println!(" NEW DEVICE DETECTED (Device: {})", hostname);
                    println!(" Enter this PIN on your web dashboard:");
                    println!(" ---> {} <--- ", pin);
                    println!("========================================\n");

                    let pin_msg = format!("PIN:{}|NAME:{}", pin, hostname);
                    if stream.write_all(pin_msg.as_bytes()).is_err() {
                        thread::sleep(Duration::from_secs(5));
                        continue;
                    }

                    match stream.read(&mut buffer) {
                        Ok(bytes) if bytes > 0 => {
                            let resp = String::from_utf8_lossy(&buffer[..bytes]);
                            if let Some(verified_token) = resp.trim().strip_prefix("VERIFIED:") {
                                let clean_token = verified_token.trim();
                                if !clean_token.is_empty() && clean_token.len() < 128 {
                                    token = clean_token.to_string();
                                    if let Ok(mut file) = File::create(AUTH_KEY_FILE) {
                                        let _ = file.write_all(token.as_bytes());
                                    }
                                    has_token = true;
                                    state = AgentState::Active;
                                    println!("Pairing successful!");
                                } else {
                                    thread::sleep(Duration::from_secs(5));
                                    continue;
                                }
                            } else {
                                thread::sleep(Duration::from_secs(5));
                                continue;
                            }
                        }
                        _ => {
                            thread::sleep(Duration::from_secs(5));
                            continue;
                        }
                    }
                } else {
                    state = AgentState::Authenticating;
                    let auth_msg = format!("TOKEN:{}", token);
                    if stream.write_all(auth_msg.as_bytes()).is_err() {
                        thread::sleep(Duration::from_secs(5));
                        continue;
                    }
                    state = AgentState::Active;
                    println!("Fetch Relay Active (Rust Agent).");
                }

                while state == AgentState::Active {
                    match stream.read(&mut buffer) {
                        Ok(bytes) if bytes > 0 => {
                            let task_url =
                                String::from_utf8_lossy(&buffer[..bytes]).trim().to_string();

                            if !is_valid_http_url(&task_url) {
                                eprintln!("Rejected invalid download URL.");
                                continue;
                            }

                            println!("\nIncoming task: {}", task_url);
                            let filename = sanitize_filename(&task_url);

                            println!("Downloading to: {}", filename);
                            match download_file(&task_url, &filename) {
                                Ok(_) => {
                                    println!("Saved: {}", filename);
                                    send_desktop_notification(&filename);
                                }
                                Err(e) => {
                                    eprintln!("Download failed: {}", e);
                                }
                            }
                        }
                        _ => {
                            println!("Connection lost. Retrying...");
                            state = AgentState::Disconnected;
                            break;
                        }
                    }
                }
            }
            Err(e) => {
                eprintln!("Failed to connect: {}. Retrying in 5 seconds...", e);
                thread::sleep(Duration::from_secs(5));
            }
        }
    }
}
