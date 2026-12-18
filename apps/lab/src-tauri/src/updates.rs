//! Manual stable channel. The renderer receives plain notes and a short-lived,
//! single-use handle. It never supplies endpoints, packages, keys or paths.
use crate::release::{check_bundle, pinned_key, stable, Release, Result, FEED, MAX_JSON, MAX_SIG};
use reqwest::{blocking::Client, redirect::Policy, Url};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{
    io::Read,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex, RwLock, RwLockWriteGuard, TryLockError,
    },
    time::{Duration, Instant},
};
use tauri::{AppHandle, Manager};
use tauri_plugin_updater::UpdaterExt;

const VERSION: &str = env!("CARGO_PKG_VERSION");
const TTL: Duration = Duration::from_secs(600);
const NETWORK: &str = "Could not reach Lab releases. Check your connection and try again.";
const UNAVAILABLE: &str =
    "No published Mac feed is available. Try again after a signed Lab release.";
const BUSY: &str = "Another update operation is in progress.";
const RETRY: &str = "The selected release expired or changed. Check for updates again.";
const APPLE: &str = "Apple signature or team verification failed. Use the official signed Lab app.";
const LOCATION: &str = "Open the installed VIOLETT Lab.app from Applications before updating.";
const INSTALL: &str =
    "Could not replace the application. Check disk space and permissions, then reopen Lab.";
const ACTIVE: &str = "Wait for saves, sync and Windows agent updates to finish, then check again.";

static PENDING: Mutex<Option<Ticket>> = Mutex::new(None);
static WORK: RwLock<()> = RwLock::new(());
static AGENT: Mutex<()> = Mutex::new(());
static NEEDS_SYNC: AtomicBool = AtomicBool::new(false);

// Serialize health transitions with launches and approvals. An earlier poll
// must never clear a newer restart block, even if the PC then disconnects.
pub fn agent_control<T>(operation: impl FnOnce() -> Result<T>) -> Result<T> {
    let _guard = AGENT.lock().map_err(|_| BUSY)?;
    operation()
}

pub fn agent_update(operation: impl FnOnce() -> Result<()>) -> Result<()> {
    // Hold the same lock as Mac installation through confirmation and POST.
    let _slot = PENDING.try_lock().map_err(|_| BUSY)?;
    agent_control(operation)
}

// A failed health check must not clear a known pending run or agent update.
pub fn pending_run(pending: bool) {
    NEEDS_SYNC.store(pending, Ordering::Release);
}

fn replacement_guard() -> Result<RwLockWriteGuard<'static, ()>> {
    let guard = WORK.try_write().map_err(|_| ACTIVE)?;
    if NEEDS_SYNC.load(Ordering::Acquire) {
        return Err(ACTIVE);
    }
    Ok(guard)
}

pub fn replacing() -> bool {
    matches!(WORK.try_read(), Err(TryLockError::WouldBlock))
}

// Keep application replacement and restart mutually exclusive with SQLite,
// pairing operations, and the remote job controls, including in-flight IPC.
pub fn foreground<T>(operation: impl FnOnce() -> Result<T>) -> Result<T> {
    let _guard = WORK.try_read().map_err(|_| BUSY)?;
    operation()
}

#[derive(Serialize)]
pub struct Local {
    version: &'static str,
    configured: bool,
}

#[tauri::command]
pub fn update_status() -> Local {
    Local {
        version: VERSION,
        configured: pinned_key().is_ok(),
    }
}

#[derive(Serialize)]
pub struct Offer {
    token: String,
    version: String,
    notes: String,
    published: String,
    agent_protocol: u8,
    landscape: u8,
}

struct Ticket {
    token: String,
    issued: Instant,
    fingerprint: [u8; 32],
}

impl Ticket {
    fn consume(slot: &mut Option<Self>, token: &str) -> Result<Self> {
        slot.take()
            .filter(|t| t.token == token && t.issued.elapsed() < TTL)
            .ok_or(RETRY)
    }
    fn matches(&self, data: &[u8]) -> bool {
        self.issued.elapsed() < TTL && self.fingerprint == <[u8; 32]>::from(Sha256::digest(data))
    }
}

fn allowed_redirect(url: &Url) -> bool {
    url.scheme() == "https"
        && url.port().is_none()
        && url.username().is_empty()
        && url.password().is_none()
        && url.fragment().is_none()
        && match url.host_str() {
            Some("github.com") => url
                .path()
                .starts_with("/markl2006/VIOLETT-/releases/download/"),
            Some("release-assets.githubusercontent.com" | "objects.githubusercontent.com") => true,
            _ => false,
        }
}

fn client() -> Result<Client> {
    Client::builder()
        .https_only(true)
        .no_proxy()
        .referer(false)
        .user_agent("VIOLETT-Lab-updater")
        .connect_timeout(Duration::from_secs(6))
        .retry(reqwest::retry::never())
        .redirect(Policy::custom(|attempt| {
            if attempt.previous().len() <= 3 && allowed_redirect(attempt.url()) {
                attempt.follow()
            } else {
                attempt.stop()
            }
        }))
        .build()
        .map_err(|_| NETWORK)
}

fn limited(reader: impl Read, limit: u64) -> Result<Vec<u8>> {
    let mut data = Vec::new();
    reader
        .take(limit + 1)
        .read_to_end(&mut data)
        .map_err(|_| NETWORK)?;
    if data.is_empty() || data.len() as u64 > limit {
        return Err("Empty or oversized Lab release asset.");
    }
    Ok(data)
}

fn fetch(client: &Client, url: &str, limit: u64, seconds: u64) -> Result<Vec<u8>> {
    let response = client
        .get(url)
        .timeout(Duration::from_secs(seconds))
        .header("Accept-Encoding", "identity")
        .header("Cache-Control", "no-cache")
        .send()
        .map_err(|_| NETWORK)?;
    match response.status().as_u16() {
        200 if response.content_length().is_none_or(|n| n <= limit)
            && !response.headers().contains_key("content-encoding") =>
        {
            limited(response, limit)
        }
        404 => Err(UNAVAILABLE),
        403 | 429 => Err("GitHub denied or rate-limited this check. Try again later."),
        200 | 300..=399 => Err("Unexpected Lab release size, encoding or redirect."),
        _ => Err(NETWORK),
    }
}

fn latest(client: &Client, key: &minisign_verify::PublicKey) -> Result<(Release, Vec<u8>)> {
    let bytes = fetch(client, FEED, MAX_JSON, 15)?;
    let signature = fetch(client, &format!("{FEED}.sig"), MAX_SIG, 15)?;
    Ok((Release::read(key, &bytes, &signature)?, bytes))
}

fn offer(slot: &mut Option<Ticket>, release: Release, data: &[u8]) -> Result<Option<Offer>> {
    if stable(&release.version)? <= stable(VERSION)? {
        return Ok(None);
    }
    let mut random = [0; 32];
    getrandom::fill(&mut random).map_err(|_| RETRY)?;
    let token = hex::encode(random);
    *slot = Some(Ticket {
        token: token.clone(),
        issued: Instant::now(),
        fingerprint: Sha256::digest(data).into(),
    });
    Ok(Some(Offer {
        token,
        version: release.version,
        notes: release.notes,
        published: release.pub_date,
        agent_protocol: release.agent_protocol,
        landscape: release.landscape,
    }))
}

#[tauri::command]
pub async fn check_update() -> Result<Option<Offer>> {
    tauri::async_runtime::spawn_blocking(|| {
        let mut slot = PENDING.try_lock().map_err(|_| BUSY)?;
        *slot = None;
        let key = pinned_key()?;
        let (release, data) = latest(&client()?, &key)?;
        offer(&mut slot, release, &data)
    })
    .await
    .map_err(|_| NETWORK)?
}

fn app_path(exe: &Path, home: &Path) -> Result<PathBuf> {
    let root = exe.ancestors().nth(3).ok_or(LOCATION)?;
    if !exe.ends_with("Contents/MacOS/violett-lab")
        || !root.ends_with("VIOLETT Lab.app")
        || !matches!(root.parent(), Some(dir) if dir == Path::new("/Applications") || dir == home.join("Applications"))
    {
        return Err(LOCATION);
    }
    Ok(root.to_owned())
}

fn codesign() -> Command {
    let mut cmd = Command::new("/usr/bin/codesign");
    cmd.env_clear().stdin(Stdio::null()).stdout(Stdio::null());
    cmd
}

fn verify_identity(app: &Path, team: &str) -> Result<()> {
    if team.len() != 10
        || !team
            .bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
    {
        return Err(APPLE);
    }
    let requirement = format!(
        r#"-R=identifier "com.violett.lab" and anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = "{team}""#
    );
    let status = codesign()
        .args(["--verify", "--strict", "--all-architectures"])
        .arg(requirement)
        .arg(app)
        .stderr(Stdio::null())
        .status()
        .map_err(|_| APPLE)?;
    status.success().then_some(()).ok_or(APPLE)
}

fn installed(app: &Path) -> Result<String> {
    check_bundle(app, VERSION)?;
    let output = codesign().arg("-dv").arg(app).output().map_err(|_| APPLE)?;
    let details = std::str::from_utf8(&output.stderr).map_err(|_| APPLE)?;
    let team = details
        .lines()
        .find_map(|line| line.strip_prefix("TeamIdentifier="))
        .ok_or(APPLE)?;
    verify_identity(app, team)?;
    Ok(team.to_string())
}

fn install(app: AppHandle, token: String) -> Result<()> {
    let mut slot = PENDING.try_lock().map_err(|_| BUSY)?;
    if NEEDS_SYNC.load(Ordering::Acquire) {
        return Err(ACTIVE);
    }
    let ticket = Ticket::consume(&mut slot, &token)?;
    let key = pinned_key()?;
    let client = client()?;
    let (release, data) = latest(&client, &key)?;
    if !ticket.matches(&data) || stable(&release.version)? <= stable(VERSION)? {
        return Err(RETRY);
    }
    let exe = tauri::process::current_binary(&app.env()).map_err(|_| LOCATION)?;
    let current = app_path(&exe, &std::env::home_dir().ok_or(LOCATION)?)?;
    let team = installed(&current)?;
    let updater = app
        .updater_builder()
        .executable_path(&exe)
        .build()
        .map_err(|_| LOCATION)?;
    // restore_update resolves the actual Darwin target and requires a signed version.
    let update = updater
        .restore_update(serde_json::to_value(&release).map_err(|_| RETRY)?)
        .map_err(|_| RETRY)?
        .ok_or(RETRY)?;
    if update.download_url.as_str() != release.platforms.arm.url
        || update.version != release.version
    {
        return Err(RETRY);
    }
    let confirm = "Update & Restart";
    let choice = rfd::MessageDialog::new()
        .set_title(format!("Install VIOLETT Lab {}?", release.version))
        .set_description(format!(
            "Replace Lab {VERSION} and restart now? Save any edits first. This release expects \
             Windows protocol v{} and Landscape v{}. The Windows agent will stay unchanged.",
            release.agent_protocol, release.landscape
        ))
        .set_buttons(rfd::MessageButtons::OkCancelCustom(
            confirm.into(),
            "Cancel".into(),
        ))
        .show();
    if choice != rfd::MessageDialogResult::Custom(confirm.into()) {
        return Ok(());
    }
    if !ticket.matches(&data) {
        return Err(RETRY);
    }
    let bytes = fetch(&client, update.download_url.as_str(), release.size, 180)?;
    release.verify_package(&key, &bytes)?;
    update
        .verify(&bytes)
        .map_err(|_| "Tauri rejected the Mac package signature.")?;
    {
        let tmp = tempfile::tempdir().map_err(|_| INSTALL)?;
        let staged = release.stage(&bytes, &tmp)?;
        crate::release::require_universal(&staged)?;
        verify_identity(&staged, &team)?;
    }
    let _guard = replacement_guard()?;
    if installed(&current)? != team {
        return Err(APPLE);
    }
    update.install(&bytes).map_err(|_| INSTALL)?;
    app.restart()
}

#[tauri::command]
pub async fn install_update(app: AppHandle, token: String) -> Result<()> {
    tauri::async_runtime::spawn_blocking(move || install(app, token))
        .await
        .map_err(|_| INSTALL)?
}

#[cfg(test)]
mod tests;
