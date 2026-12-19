//! Manual stable channel. The renderer receives plain notes and a short-lived,
//! single-use handle. It never supplies endpoints, packages, keys or paths.
mod handoff;
mod recovery;
use crate::release::{check_bundle, pinned_key, stable, Release, Result, FEED, MAX_JSON, MAX_SIG};
use crate::{agent, archive::Archive, local_build, private};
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
const PRIVATE: bool = cfg!(feature = "private-updates");
const TTL: Duration = Duration::from_secs(600);
const NETWORK: &str = "Could not reach Lab releases. Check your connection and try again.";
const UNAVAILABLE: &str =
    "No published Mac feed is available. Try again after a signed Lab release.";
const BUSY: &str = "Another update operation is in progress.";
const RETRY: &str = "The selected release expired or changed. Check for updates again.";
const OLDER: &str = "The signed Mac release is older than this installation. Check the release channel before updating.";
const LEASE_STALE: &str =
    "The Windows restart reservation is too old. Wait two minutes and check for updates again.";
const APPLE: &str = "Apple signature or team verification failed. Use the official signed Lab app.";
const LOCATION: &str = "Open the installed VIOLETT Lab.app from Applications before updating.";
const INSTALL: &str =
    "Could not replace the application. Check disk space and permissions, then reopen Lab.";
const ACTIVE: &str = "Wait for saves, sync and Windows agent updates to finish, then check again.";

static PENDING: Mutex<Option<Ticket>> = Mutex::new(None);
static WORK: RwLock<()> = RwLock::new(());
static AGENT: Mutex<()> = Mutex::new(());
static NEEDS_SYNC: AtomicBool = AtomicBool::new(false);
static PROGRESS: Mutex<Option<&'static str>> = Mutex::new(None);

fn progress(note: &'static str) {
    if let Ok(mut value) = PROGRESS.lock() {
        *value = Some(note);
    }
}

struct ClearProgress;
impl Drop for ClearProgress {
    fn drop(&mut self) {
        if let Ok(mut value) = PROGRESS.lock() {
            *value = None;
        }
    }
}

#[tauri::command]
pub fn update_progress() -> Option<&'static str> {
    PROGRESS.lock().ok().and_then(|v| *v)
}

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
    channel: &'static str,
    recovery: Option<String>,
}

fn active_key() -> Result<minisign_verify::PublicKey> {
    if PRIVATE {
        private::key()
    } else {
        pinned_key()
    }
}

#[tauri::command]
pub fn update_status(app: AppHandle) -> Local {
    Local {
        version: VERSION,
        configured: active_key().is_ok(),
        channel: if PRIVATE { "private" } else { "developer_id" },
        recovery: app
            .path()
            .app_data_dir()
            .ok()
            .and_then(|root| recovery::message(&root)),
    }
}

#[tauri::command]
pub fn dismiss_recovery(app: AppHandle) -> Result<()> {
    foreground(|| recovery::dismiss(&app.path().app_data_dir().map_err(|_| INSTALL)?))
}

pub fn launched(root: &Path) {
    let handoff = std::env::args_os().skip(1).find_map(|arg| {
        arg.to_str()?
            .strip_prefix("--violett-handoff=")
            .map(str::to_owned)
    });
    let _ = recovery::launched(root, VERSION, handoff.as_deref());
}

pub fn transaction(root: &Path) -> Result<std::fs::File> {
    recovery::transaction(root)
}
pub fn connected(root: &Path, status: &agent::Status) {
    let _ = recovery::connected(root, |d, v, c| agent::recovery_matches(status, d, v, c));
}

pub fn pairing_changed(root: &Path) -> Result<()> {
    recovery::pairing_changed(root).map_err(|_| {
        "The pairing changed, but Lab could not update its recovery notice. Verify both versions."
    })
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
    if PRIVATE {
        let selected = private::select(&fetch(client, private::INDEX, 4 << 20, 15)?)?;
        let bytes = fetch(client, &selected.url, MAX_JSON, 15)?;
        let signature = fetch(client, &format!("{}.sig", selected.url), MAX_SIG, 15)?;
        let release = private::read(key, &bytes, &signature)?;
        if selected.version != release.version || selected.commit != release.commit {
            return Err(RETRY);
        }
        return Ok((release, bytes));
    }
    let bytes = fetch(client, FEED, MAX_JSON, 15)?;
    let signature = fetch(client, &format!("{FEED}.sig"), MAX_SIG, 15)?;
    Ok((Release::read(key, &bytes, &signature)?, bytes))
}

fn newer_than_installed(version: &str) -> Result<bool> {
    match stable(version)?.cmp(&stable(VERSION)?) {
        std::cmp::Ordering::Less => Err(OLDER),
        std::cmp::Ordering::Equal => Ok(false),
        std::cmp::Ordering::Greater => Ok(true),
    }
}

fn offer(slot: &mut Option<Ticket>, release: Release, data: &[u8]) -> Result<Option<Offer>> {
    if !newer_than_installed(&release.version)? {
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
        let key = active_key()?;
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

struct Mac {
    current: PathBuf,
    team: Option<String>,
    update: tauri_plugin_updater::Update,
    package: Vec<u8>,
}

fn check_lease(reserved: Option<Instant>) -> Result<()> {
    // Leave room in the 120 s reservation for the 90 s launch check.
    if reserved.is_some_and(|start| start.elapsed() >= Duration::from_secs(20)) {
        return Err(LEASE_STALE);
    }
    Ok(())
}

impl Mac {
    fn verify(
        app: &AppHandle,
        client: &Client,
        key: &minisign_verify::PublicKey,
        release: &Release,
    ) -> Result<Self> {
        let exe = tauri::process::current_binary(&app.env()).map_err(|_| LOCATION)?;
        let home = std::env::home_dir().ok_or(LOCATION)?;
        let current = app_path(&exe, &home)?;
        let team = if PRIVATE {
            local_build::check_current(&current, &home)?;
            None
        } else {
            Some(installed(&current)?)
        };
        let mut builder = app.updater_builder().executable_path(&exe);
        if PRIVATE {
            builder = builder.pubkey(private::PIN.trim());
        }
        let updater = builder.build().map_err(|_| LOCATION)?;
        let update = updater
            .restore_update(serde_json::to_value(release).map_err(|_| RETRY)?)
            .map_err(|_| RETRY)?
            .ok_or(RETRY)?;
        if update.download_url.as_str() != release.platforms.arm.url
            || update.version != release.version
        {
            return Err(RETRY);
        }
        let package = fetch(client, update.download_url.as_str(), release.size, 180)?;
        if PRIVATE {
            release.verify_named(key, &package, private::PACKAGE)?;
        } else {
            release.verify_package(key, &package)?;
        }
        // Mandatory in BOTH channels. restore_update also requires the signed version.
        update
            .verify(&package)
            .map_err(|_| "Tauri rejected the Mac package signature.")?;
        let tmp = tempfile::tempdir().map_err(|_| INSTALL)?;
        if let Some(team) = &team {
            let staged = release.stage(&package, &tmp)?;
            crate::release::require_universal(&staged)?;
            verify_identity(&staged, team)?;
        } else {
            let source = private::unpack(&package, &tmp)?;
            private::policy(&source, &release.version)?;
        }
        Ok(Self {
            current,
            team,
            update,
            package,
        })
    }

    fn stage(&self) -> Result<Option<tempfile::TempDir>> {
        if !PRIVATE {
            return Ok(None);
        }
        progress(
            "Building the verified private Mac release locally. This can take several minutes.",
        );
        let home = std::env::home_dir().ok_or(LOCATION)?;
        let work = tempfile::tempdir().map_err(|_| INSTALL)?;
        let source = private::unpack(&self.package, &work)?;
        let stage = tempfile::Builder::new()
            .prefix(".violett-recovery-")
            .tempdir_in(self.current.parent().ok_or(LOCATION)?)
            .map_err(|_| INSTALL)?;
        local_build::build(&source, &self.update.version, &home, stage.path())?;
        Ok(Some(stage))
    }

    fn activate(
        &self,
        stage: Option<tempfile::TempDir>,
        root: &Path,
        nonce: Option<&str>,
        reserved: Option<Instant>,
    ) -> Result<Outcome> {
        progress("Restarting the verified Mac app and checking its archive…");
        match (PRIVATE, stage, &self.team) {
            (true, Some(output), None) => {
                let home = std::env::home_dir().ok_or(LOCATION)?;
                local_build::check_current(&self.current, &home)?;
                let next = output.path().join(local_build::NAME);
                local_build::verify(&next, &self.update.version)?;
                check_lease(reserved)?;
                // Never automatically remove the previous working copy, including on a crash.
                let _backup = output.keep();
                handoff::activate(
                    &self.current,
                    &next,
                    root,
                    &self.update.version,
                    nonce.ok_or(INSTALL)?,
                )?;
                Ok(Outcome::Exit)
            }
            (false, None, Some(team)) => {
                if installed(&self.current)? != *team {
                    return Err(APPLE);
                }
                check_lease(reserved)?;
                self.update.install(&self.package).map_err(|_| INSTALL)?;
                Ok(Outcome::Restart)
            }
            _ => Err(INSTALL),
        }
    }
}

#[derive(PartialEq, Eq, Debug)]
enum Outcome {
    Cancelled,
    Updated,
    Restart,
    Exit,
}

fn approve(plan: Option<&agent::UpdatePlan>, mac: Option<&Release>) -> bool {
    let label = if plan.is_some() {
        "Update Everything"
    } else {
        "Update & Restart"
    };
    let device = plan
        .map(|p| p.description())
        .unwrap_or_else(|| "The Windows agent will stay unchanged.".into());
    let computer = if let Some(next) = mac {
        let method = if PRIVATE {
            "Compile the signed sources offline, sign the local build and open it through macOS."
        } else {
            "Verify the Developer ID and signed application before replacing Lab."
        };
        format!("Mac Lab {VERSION} → {}\nCommit {}\n{method}\nLab will restart and reconnect. Save edits first.",next.version,next.commit)
    } else {
        format!("Keep Mac Lab {VERSION}. No Mac restart is needed.")
    };
    let details=format!("{computer}\n\n{device}\n\nWindows must be healthy before Mac installation. A completed Windows update stays installed if the Mac step fails.");
    let choice = rfd::MessageDialog::new()
        .set_title(format!("{label}?"))
        .set_description(details)
        .set_buttons(rfd::MessageButtons::OkCancelCustom(
            label.into(),
            "Cancel".into(),
        ))
        .show();
    choice == rfd::MessageDialogResult::Custom(label.into())
}

// Order is intentional. A Windows trial can commit only after authenticated
// recovery. Failed or ambiguous steps cannot fall through to Mac replacement.
fn sequence(
    approved: bool,
    windows: impl FnOnce() -> Result<()>,
    mac: impl FnOnce() -> Result<Outcome>,
) -> Result<Outcome> {
    if !approved {
        return Ok(Outcome::Cancelled);
    }
    windows()?;
    mac()
}

fn run(
    app: &AppHandle,
    token: Option<String>,
    id: Option<String>,
    combined: bool,
) -> Result<Outcome> {
    let mut slot = PENDING.try_lock().map_err(|_| BUSY)?;
    let _guard = replacement_guard()?;
    let _progress = ClearProgress;
    progress("Checking signed releases and paired workstation…");
    let ticket = token
        .as_deref()
        .map(|t| Ticket::consume(&mut slot, t))
        .transpose()?;
    let key = active_key()?;
    let client = client()?;
    let (release, data) = latest(&client, &key)?;
    let newer = newer_than_installed(&release.version)?;
    if newer != ticket.is_some()
        || ticket.as_ref().is_some_and(|t| !t.matches(&data))
        || (!newer && (!combined || id.is_none()))
    {
        return Err(RETRY);
    }
    let root = app.path().app_data_dir().map_err(|_| INSTALL)?;
    let archive = Archive::open(&root)?;
    let _transaction = transaction(&root)?;
    let (protocol, landscape) = (release.agent_protocol, release.landscape);
    let windows = if combined {
        Some(agent::UpdatePlan::prepare(
            &archive,
            id.as_deref(),
            protocol,
            landscape,
        )?)
    } else {
        agent::ready_for_mac(&archive, protocol, landscape)?;
        None
    };
    progress("Review the exact releases in the Mac confirmation dialog.");
    let approved = approve(windows.as_ref(), newer.then_some(&release));
    if !approved {
        return Ok(Outcome::Cancelled);
    }
    if ticket.as_ref().is_some_and(|t| !t.matches(&data)) {
        return Err(RETRY);
    }
    // Authenticate both inputs before changing either device. This only
    // inspects the Mac package. Compilation and activation happen after Windows.
    progress("Verifying the Mac package and signatures…");
    let mac = if newer {
        Some(Mac::verify(app, &client, &key, &release)?)
    } else {
        None
    };
    let mut receipt =
        recovery::Receipt::new(&release.version, windows.as_ref().map(|w| w.expected()));
    receipt.begin(&root)?;
    sequence(
        approved,
        || {
            if let Some(plan) = &windows {
                progress("Updating Windows first and waiting for authenticated recovery…");
                plan.apply(&archive)?;
                plan.verify(&archive)?;
            } else {
                agent::ready_for_mac(&archive, protocol, landscape)?;
            }
            Ok(())
        },
        || {
            if windows.is_some() {
                receipt.verified(&root, mac.is_some())?;
            }
            let Some(mac) = mac else {
                return Ok(Outcome::Updated);
            };
            let stage = mac.stage()?;
            progress("Rechecking the release and reserving Windows for the Mac restart…");
            let (current, bytes) = latest(&client, &key)?;
            if !newer_than_installed(&current.version)? || bytes != data {
                return Err(RETRY);
            }
            let reserved = if let Some(plan) = &windows {
                Some(plan.reserve_restart(&archive, &release.version)?)
            } else {
                agent::reserve_mac_restart(&archive, protocol, landscape, &release.version)?
            };
            let nonce = receipt.handoff(&root, PRIVATE)?;
            mac.activate(stage, &root, nonce.as_deref(), reserved)
                .inspect_err(|_| receipt.stopped(&root))
        },
    )
}

async fn dispatch(
    app: AppHandle,
    token: Option<String>,
    id: Option<String>,
    combined: bool,
) -> Result<&'static str> {
    tauri::async_runtime::spawn_blocking(move || match run(&app, token, id, combined)? {
        Outcome::Cancelled => Ok("cancelled"),
        Outcome::Updated => Ok("updated"),
        Outcome::Restart => app.restart(),
        Outcome::Exit => {
            app.exit(0);
            Ok("restarted")
        }
    })
    .await
    .map_err(|_| INSTALL)?
}

#[tauri::command]
pub async fn update_everything(
    app: AppHandle,
    token: Option<String>,
    id: Option<String>,
) -> Result<&'static str> {
    dispatch(app, token, id, true).await
}

#[tauri::command]
pub async fn install_update(app: AppHandle, token: String) -> Result<&'static str> {
    dispatch(app, Some(token), None, false).await
}

#[cfg(test)]
mod tests;
