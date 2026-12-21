//! Update only the dedicated development pair. The webview cannot select a
//! checkout, path, executable, peer, ref or command line.
mod journal;
use crate::{agent::Link, archive::Archive, github, protocol::hex_id};
use journal::{Attempt, Phase};
use rfd::{MessageButtons, MessageDialog, MessageDialogResult};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{BufRead, BufReader, Read, Write},
    os::unix::{fs::MetadataExt, process::CommandExt},
    path::{Path, PathBuf},
    process::{self, Command, Stdio},
    sync::Mutex,
    thread,
    time::Duration,
};
use tauri::{ipc::Channel, AppHandle, Manager};

const COMMIT: &str = env!("LAB_COMMIT");
const HELPER: &str = "lab_mac_helper.py";
const MAINTENANCE: &str =
    "The Mac helper and Lab are incompatible. Run Mac maintenance from reviewed main.";
const RETRY: &str = "Keep both installations. Reconnect the manager, review the revisions, then choose Update Everything again.";
const SETUP: &str = "Open the dedicated app in ~/VIOLETT-Lab-Dev. See the one-time Mac setup in docs/lab/development-macos.md.";
const STORAGE: &str = "Check the Mac development folder, permissions and available space.";
static OPERATION: Mutex<()> = Mutex::new(());

type Result<T> = std::result::Result<T, String>;

pub fn exclusive<T, E: From<&'static str>>(
    work: impl FnOnce() -> std::result::Result<T, E>,
) -> std::result::Result<T, E> {
    let _guard = OPERATION
        .try_lock()
        .map_err(|_| E::from("Another Lab operation is in progress."))?;
    work()
}

#[derive(Serialize)]
pub struct Outcome {
    status: &'static str,
    message: String,
    attempt: Option<Attempt>,
    windows: Option<String>,
}

impl Outcome {
    fn new(status: &'static str, message: String) -> Self {
        Self {
            status,
            message,
            attempt: None,
            windows: None,
        }
    }

    fn stopped(attempt: &Attempt, mac: &str, windows: Option<String>, reason: String) -> Self {
        let status = match &windows {
            None => "unverified",
            Some(pc) if (pc == &attempt.target) != (mac == attempt.target) => "partial",
            _ => "failure",
        };
        Self {
            status,
            message: format!("{reason} {RETRY}"),
            attempt: Some(attempt.clone()),
            windows,
        }
    }
}

fn owner() -> u32 {
    // SAFETY: geteuid takes no arguments and has no failure mode.
    unsafe { libc::geteuid() }
}

#[derive(Deserialize)]
struct State {
    phase: String,
    target: String,
    error: Option<String>,
}

fn root() -> Option<PathBuf> {
    let root = std::env::home_dir()?.join("VIOLETT-Lab-Dev");
    let exe = std::env::current_exe().ok()?;
    let dir = root.symlink_metadata().ok()?;
    let tool = root.join(HELPER).symlink_metadata().ok()?;
    if root.canonicalize().ok()? != root
        || !dir.is_dir()
        || dir.uid() != owner()
        || dir.uid() == 0
        || exe.canonicalize().ok()? != exe
        || tool.nlink() != 1
        || dir.mode() & 0o777 != 0o700
        || !tool.is_file()
        || tool.uid() != dir.uid()
        || tool.mode() & 0o022 != 0
        || exe != root.join("VIOLETT Lab.app/Contents/MacOS/violett-lab")
        || !hex_id(COMMIT, 40)
    {
        return None;
    }
    Some(root)
}

fn read_state(root: &Path) -> Result<State> {
    let raw = journal::read(root, "state.json")?.ok_or(STORAGE)?;
    let state: State = serde_json::from_str(&raw).map_err(|_| STORAGE)?;
    if !hex_id(&state.target, 40) {
        return Err(STORAGE.into());
    }
    Ok(state)
}

fn helper(root: &Path) -> Command {
    let mut cmd = Command::new("/usr/bin/python3");
    cmd.args(["-I", "-B"]).arg(root.join(HELPER));
    cmd.current_dir(root)
        .stdin(Stdio::null())
        .env_clear()
        .env("HOME", root.parent().unwrap())
        .env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin");
    cmd
}

fn compatible(manifest: &[u8]) -> bool {
    let expected = serde_json::json!({"protocol":1,"mac_helper":1,"manager":1,"agent":1,"lab":1});
    serde_json::from_slice::<serde_json::Value>(manifest).is_ok_and(|v| v == expected)
}

fn check_helper(root: &Path) -> Result<()> {
    // A local receipt detects a damaged or interrupted replacement. The approved
    // source, private account and its build tools remain the trust boundary.
    let contents = journal::read_bounded(root, HELPER, 128 * 1024)?.ok_or(MAINTENANCE)?;
    let receipt = journal::read(root, "helper.sha256")?.ok_or(MAINTENANCE)?;
    if hex::encode(Sha256::digest(contents.as_bytes())) != receipt {
        return Err(MAINTENANCE.into());
    }
    let reply = helper(root)
        .arg("version")
        .output()
        .map_err(|_| MAINTENANCE)?;
    if !reply.status.success()
        || !compatible(&reply.stdout)
        || !compatible(include_bytes!("../../../../lab-development.json"))
    {
        return Err(MAINTENANCE.into());
    }
    Ok(())
}

fn stage(root: &Path, target: &str) -> Result<()> {
    check_helper(root)?;
    let output = helper(root)
        .args(["stage", target])
        .output()
        .map_err(|_| SETUP)?;
    if !output.status.success() {
        let reason = read_state(root)
            .ok()
            .filter(|s| s.target == target && s.phase == "failed")
            .and_then(|s| s.error);
        return Err(reason.unwrap_or_else(|| {
            "The Mac build failed. Check the installed helper and local build tools.".into()
        }));
    }
    let state = read_state(root)?;
    if state.phase != "staged" || state.target != target {
        return Err("Mac staging did not confirm the requested commit.".into());
    }
    Ok(())
}

fn handoff(root: &Path, target: &str) -> Result<()> {
    check_helper(root)?;
    let mut child = helper(root)
        .args(["switch", target, &process::id().to_string()])
        .process_group(0)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| SETUP)?;
    let (send, receive) = std::sync::mpsc::channel();
    let pipe = child.stdout.take().unwrap();
    let reader = thread::Builder::new().spawn(move || {
        let mut line = String::new();
        if BufReader::new(pipe.take(512)).read_line(&mut line).is_ok() {
            let _ = send.send(line);
        }
    });
    if reader.is_ok()
        && receive
            .recv_timeout(Duration::from_secs(30))
            .is_ok_and(|line| line.trim() == "READY")
    {
        // The helper waits for this PID to disappear before touching the active bundle.
        return Ok(());
    }
    let _ = child.kill();
    let _ = child.wait();
    Err("The Mac helper declined the restart. Quit extra copies of Lab before retrying.".into())
}

fn confirm(target: &str, windows: &str) -> bool {
    let description = format!("GitHub main • markl2006/VIOLETT-\n{target}\n\nCurrent Mac\n{COMMIT}\nCurrent Windows Agent\n{windows}\n\nApprove this source and its dependencies for both development installations? Changed components will build and restart. Production PRIME stays untouched.");
    MessageDialog::new()
        .set_title("Update Everything")
        .set_description(description)
        .set_buttons(MessageButtons::OkCancelCustom(
            "Update development copies".into(),
            "Cancel".into(),
        ))
        .show()
        == MessageDialogResult::Custom("Update development copies".into())
}

// A matching commit without a matching manager acknowledgment, model and
// authenticated Agent is insufficient (including after an ambiguous POST).
fn verified_pc(pc: &Link, attempt: &Attempt) -> Result<()> {
    pc.confirm_attempt(&attempt.target, &attempt.id)?;
    let health = pc.health()?;
    if health.commit != attempt.target || !attempt.matches_models(&health) {
        return Err("The running Windows revision or model differs from the approval.".into());
    }
    Ok(())
}

fn finish(
    root: &Path,
    mac: &str,
    attempt: &mut Attempt,
    verify: impl FnOnce(&Attempt) -> Result<()>,
) -> Result<Outcome> {
    if attempt.phase == Phase::Preparing {
        return Err("Staging stopped before the Windows update request.".into());
    }
    if mac != attempt.target || !matches!(attempt.phase, Phase::Windows | Phase::Mac) {
        return Err("Mac activation was interrupted or restored to its previous revision.".into());
    }
    verify(attempt)?;
    attempt.advance(root, Phase::Verified)?;
    Ok(Outcome {
        status: "success",
        message: format!(
            "Mac Lab and the paired Windows Agent verified at {}.",
            attempt.target
        ),
        windows: Some(attempt.target.clone()),
        attempt: Some(attempt.clone()),
    })
}

fn deploy(
    root: &Path,
    db: &Archive,
    pc: &Link,
    attempt: &mut Attempt,
    tell: impl Fn(&str),
) -> Result<Outcome> {
    if attempt.target != COMMIT {
        tell("Building Mac Lab from locked dependencies");
        stage(root, &attempt.target)?;
    }
    // Recheck after staging. Nothing on the PC changes until this record is durable.
    check_helper(root)?;
    if github::approved_head()? != attempt.target {
        return Err("GitHub main moved. Review the new target and retry.".into());
    }
    let current = pc.idle_checkout(db)?;
    if current.commit != attempt.previous_windows || !attempt.matches_models(&current) {
        return Err("The Windows checkout or model changed during staging.".into());
    }
    attempt.advance(root, Phase::Windows)?;
    tell(if current.commit == attempt.target {
        "Checking the current Windows development checkout"
    } else {
        "Staging and restarting the Windows development Agent"
    });
    pc.update_checkout(&attempt.target, &attempt.id)?;
    tell("Verifying the paired Windows Agent");
    if attempt.target == COMMIT {
        return finish(root, COMMIT, attempt, |pin| verified_pc(pc, pin));
    }
    verified_pc(pc, attempt)?;
    attempt.advance(root, Phase::Mac)?;
    tell("Windows verified. Restarting Mac Lab");
    handoff(root, &attempt.target)?;
    Ok(Outcome::new(
        "restarting",
        "Waiting for the new Mac app.".into(),
    ))
}

fn update(app: &AppHandle, progress: Channel<String>) -> Result<Outcome> {
    let root = root().ok_or(SETUP)?;
    let _lock = journal::lock(&root)?;
    if journal::read(&root, "maintenance-pending.json")?.is_some() {
        return Err("Mac helper maintenance was interrupted. Quit Lab and follow recover-helper in the Mac guide.".into());
    }
    check_helper(&root)?;
    if read_state(&root)?.phase == "restarting" {
        return Err("A Mac restart is incomplete. Follow Mac recovery before updating.".into());
    }
    Attempt::latest(&root)?; // Preserve an unreadable recovery record for inspection.
    let db = Archive::open(&app.path().app_data_dir().map_err(|_| STORAGE)?)?;
    let target = github::approved_head()?;
    let tell = |step: &str| {
        let _ = progress.send(format!("{step} · {target}"));
    };
    tell("Checking the paired Windows development Agent");
    let pc = Link::paired()?;
    let prior = pc.idle_checkout(&db)?;
    if !confirm(&target, &prior.commit) {
        return Ok(Outcome::new(
            "cancelled",
            "Cancelled before making changes.".into(),
        ));
    }
    let mut attempt = Attempt::begin(&root, COMMIT, &target, &prior)?;
    match deploy(&root, &db, &pc, &mut attempt, tell) {
        Ok(outcome) => {
            if outcome.status == "restarting" {
                app.exit(0);
            }
            Ok(outcome)
        }
        Err(reason) => Ok(Outcome::stopped(
            &attempt,
            COMMIT,
            pc.health().ok().map(|h| h.commit),
            reason,
        )),
    }
}

#[tauri::command]
pub async fn update_everything(app: AppHandle, on_progress: Channel<String>) -> Result<Outcome> {
    tauri::async_runtime::spawn_blocking(move || exclusive(|| update(&app, on_progress)))
        .await
        .map_err(|_| "The development update stopped unexpectedly.".to_string())?
}

#[derive(Serialize)]
pub struct Startup {
    commit: &'static str,
    managed: bool,
    outcome: Option<Outcome>,
}

#[derive(Serialize)]
pub struct Checkout {
    head: String,
    newer: bool,
    main: Option<String>,
    behind_main: Option<bool>,
}

// Informational only. A manual build can outlive the commit it was built from.
// Managed builds use disposable checkouts, so there may be no local evidence.
fn checkout(source: &Path, running: &str) -> Option<Checkout> {
    if !hex_id(running, 40) || !source.join(".git").exists() {
        return None;
    }
    let git = |args: &[&str]| {
        Command::new("/usr/bin/git")
            .current_dir(source)
            .env_clear()
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_ALLOW_PROTOCOL", "")
            .env("GIT_NO_LAZY_FETCH", "1")
            .args([
                "--no-optional-locks",
                "--no-replace-objects",
                "-c",
                "core.fsmonitor=false",
            ])
            .args(args)
            .output()
            .ok()
    };
    let resolve = |name: &str| {
        let output = git(&["rev-parse", "--verify", name])?;
        let sha = String::from_utf8(output.stdout).ok()?.trim().to_owned();
        (output.status.success() && hex_id(&sha, 40)).then_some(sha)
    };
    let behind = |sha: &str| {
        if running == sha {
            return Some(false);
        }
        match git(&["merge-base", "--is-ancestor", running, sha])?
            .status
            .code()
        {
            Some(0) => Some(true),
            Some(1) => Some(false),
            _ => None,
        }
    };
    let head = resolve("HEAD")?;
    let main = resolve("refs/remotes/origin/main");
    Some(Checkout {
        newer: behind(&head) == Some(true),
        behind_main: main.as_deref().and_then(behind),
        head,
        main,
    })
}

// The renderer cannot choose a path, ref or command, or replace LAB_COMMIT.
#[tauri::command]
pub async fn development_checkout() -> Option<Checkout> {
    tauri::async_runtime::spawn_blocking(|| {
        let source = Path::new(env!("CARGO_MANIFEST_DIR")).ancestors().nth(3)?;
        checkout(source, COMMIT)
    })
    .await
    .ok()
    .flatten()
}

fn acknowledge(root: &Path, commit: &str, state: &State) -> Result<bool> {
    if state.phase != "restarting" || state.target != commit {
        return Ok(false);
    }
    journal::write(root, "healthy", &format!("{commit} {}\n", process::id()))?;
    Ok(true)
}

fn reconcile(
    root: &Path,
    mac: &str,
    state: &State,
    mut attempt: Attempt,
    inspect: impl FnOnce(&Attempt) -> (Option<String>, Result<()>),
) -> Outcome {
    let (windows, check) = inspect(&attempt);
    let result = finish(root, mac, &mut attempt, |_| {
        if state.phase != "ready" || state.target != mac {
            return Err(
                "The Mac helper did not confirm activation. Check the Mac recovery guide.".into(),
            );
        }
        if windows.as_deref() != Some(mac) {
            return Err("The Windows revision is different or unavailable.".into());
        }
        check
    });
    result.unwrap_or_else(|reason| {
        let detail = state
            .error
            .as_ref()
            .filter(|_| state.target == attempt.target)
            .cloned()
            .unwrap_or(reason);
        Outcome::stopped(&attempt, mac, windows, detail)
    })
}

// A restart may have replaced only one host. Observe and report the exact
// outcome. Never replay a POST, switch a bundle or initiate a rollback here.
fn resume(root: &Path) -> Result<Option<Outcome>> {
    check_helper(root)?;
    let mut state = read_state(root)?;
    if acknowledge(root, COMMIT, &state)? {
        for _ in 0..50 {
            thread::sleep(Duration::from_millis(200));
            state = read_state(root)?;
            if state.phase != "restarting" {
                break;
            }
        }
    }
    // Offline maintenance starts its new app while holding this lock. Let
    // the controller commit the verified replacement before reconciling.
    for _ in 0..20 {
        if journal::read(root, "maintenance-pending.json")?.is_none() {
            break;
        }
        thread::sleep(Duration::from_millis(100));
    }
    if journal::read(root, "maintenance-pending.json")?.is_some() {
        return Err("Mac helper maintenance is incomplete. Quit Lab and follow recover-helper in the Mac guide.".into());
    }
    let _lock = journal::lock(root)?;
    let Some(attempt) = Attempt::latest(root)? else {
        return Ok(None);
    };
    if attempt.phase == Phase::Verified {
        return Ok(None);
    }
    Ok(Some(reconcile(root, COMMIT, &state, attempt, |pin| {
        let pc = match Link::paired() {
            Err(reason) => return (None, Err(reason.into())),
            Ok(pc) => pc,
        };
        let check = verified_pc(&pc, pin);
        let revision = if check.is_ok() {
            Some(pin.target.clone())
        } else {
            pc.health().ok().map(|h| h.commit)
        };
        (revision, check)
    })))
}

// Called only after the UI mounts and the local archive can be opened.
#[tauri::command]
pub async fn development_startup(app: AppHandle) -> Result<Startup> {
    tauri::async_runtime::spawn_blocking(move || {
        exclusive(|| {
            let dir = root();
            let outcome = if let Some(root) = &dir {
                Archive::open(&app.path().app_data_dir().map_err(|_| STORAGE)?)?;
                resume(root).unwrap_or_else(|e| Some(Outcome::new("failure", e)))
            } else {
                None
            };
            Ok(Startup {
                commit: COMMIT,
                managed: dir.is_some(),
                outcome,
            })
        })
    })
    .await
    .map_err(|_| "Could not verify the development installation.".to_string())?
}

#[cfg(test)]
mod tests;
