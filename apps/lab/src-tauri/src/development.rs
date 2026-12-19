//! Update only the dedicated development pair. The webview cannot select a
//! checkout, path, executable, peer, ref or command line.
use crate::{agent::Link, archive::Archive, github, protocol::hex_id};
use rfd::{MessageButtons, MessageDialog, MessageDialogResult};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::{BufRead, BufReader, Read, Write},
    os::unix::{
        fs::{MetadataExt, OpenOptionsExt},
        process::CommandExt,
    },
    path::{Path, PathBuf},
    process::{self, Command, Stdio},
    sync::Mutex,
    thread,
    time::Duration,
};
use tauri::{ipc::Channel, AppHandle, Manager};

const COMMIT: &str = env!("LAB_COMMIT");
const HELPER: &str = "lab_mac_helper.py";
const PENDING: &str = "pending-check";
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
}

impl Outcome {
    fn success(target: &str) -> Self {
        Self {
            status: "success",
            message: format!("Mac Lab and the paired Windows Agent verified at {target}."),
        }
    }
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
    let file = fs::File::open(root.join("state.json")).map_err(|_| STORAGE)?;
    serde_json::from_reader(file.take(2048)).map_err(|_| STORAGE.into())
}

fn write_marker(root: &Path, name: &str, value: &str) -> Result<()> {
    let tmp = root.join(format!(".{name}-{}", process::id()));
    let write = || -> std::io::Result<()> {
        let mut file = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(&tmp)?;
        file.write_all(value.as_bytes())?;
        file.sync_all()?;
        fs::rename(&tmp, root.join(name))
    };
    write().map_err(|_| STORAGE.into())
}

fn helper(root: &Path) -> Command {
    let mut cmd = Command::new(root.join(HELPER));
    cmd.current_dir(root)
        .stdin(Stdio::null())
        .env_clear()
        .env("HOME", root.parent().unwrap())
        .env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin");
    cmd
}

fn stage(root: &Path, target: &str) -> Result<()> {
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
    let mut child = helper(root)
        .args(["switch", target, &process::id().to_string()])
        .process_group(0)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| SETUP)?;
    let mut line = String::new();
    let read = BufReader::new(child.stdout.take().unwrap().take(512)).read_line(&mut line);
    if read.is_ok() && line.trim() == "READY" {
        // The helper waits for this PID to disappear before touching the active bundle.
        return Ok(());
    }
    let _ = child.kill();
    let _ = child.wait();
    Err("The Mac helper declined the restart. Windows is updated. Quit extra copies of Lab and retry.".into())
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

fn update(app: &AppHandle, progress: Channel<String>) -> Result<Outcome> {
    let root = root().ok_or(SETUP)?;
    let db = Archive::open(&app.path().app_data_dir().map_err(|_| STORAGE)?)?;
    let target = github::approved_head()?;
    let tell = |step: &str| {
        let _ = progress.send(format!("{step} · {target}"));
    };
    tell("Checking the paired Windows development Agent");
    let pc = Link::paired()?;
    let prior = pc.idle_checkout(&db)?;
    if !confirm(&target, &prior.commit) {
        return Ok(Outcome {
            status: "cancelled",
            message: "Cancelled before making changes.".into(),
        });
    }
    if target != COMMIT {
        tell("Building Mac Lab from locked dependencies");
        stage(&root, &target)?;
    }
    // The Mac build can take minutes. Check both the approved head and the
    // paired journal again just before asking the manager to change anything.
    if github::approved_head()? != target {
        return Err("GitHub main moved. Review the new target and retry.".into());
    }
    let current = pc.idle_checkout(&db)?;
    if current.commit != prior.commit || current.digest != prior.digest {
        return Err("The Windows checkout or model changed. Review it before retrying.".into());
    }
    tell(if current.commit == target {
        "Checking the current Windows development checkout"
    } else {
        "Staging and restarting the Windows development Agent"
    });
    pc.update_checkout(&target)?;
    tell("Verifying the paired Windows Agent");
    pc.verify_checkout(&target, &prior.digest)?;
    if target == COMMIT {
        let _ = fs::remove_file(root.join(PENDING));
        return Ok(Outcome::success(&target));
    }
    // Only these public provenance fields survive the app restart.
    write_marker(&root, PENDING, &format!("{target} {}", prior.digest))?;
    tell("Windows verified. Restarting Mac Lab");
    if let Err(error) = handoff(&root, &target) {
        let _ = fs::remove_file(root.join(PENDING));
        return Err(error);
    }
    app.exit(0);
    Ok(Outcome {
        status: "restarting",
        message: "Waiting for the new Mac app.".into(),
    })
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

fn resume(
    root: &Path,
    commit: &str,
    verify: impl FnOnce(&str, &str) -> crate::Result<()>,
) -> Result<Option<Outcome>> {
    let mut state = read_state(root)?;
    if state.phase == "restarting" && state.target == commit {
        write_marker(root, "healthy", &format!("{commit} {}\n", process::id()))?;
    }
    let marker = root.join(PENDING);
    let pending = match fs::read_to_string(&marker) {
        Ok(pending) => pending,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(STORAGE.into()),
    };
    let (target, digest) = pending
        .split_once(' ')
        .filter(|(sha, d)| hex_id(sha, 40) && hex_id(d, 64))
        .ok_or(STORAGE)?;
    for _ in 0..50 {
        if state.phase != "restarting" {
            break;
        }
        thread::sleep(Duration::from_millis(200));
        state = read_state(root)?;
    }
    if target != commit || state.target != target || state.phase != "ready" {
        if state.phase == "failed" {
            let _ = fs::remove_file(marker);
        }
        return Err(state.error.unwrap_or_else(|| "Mac activation was interrupted. Verify the Windows revision and run the Mac recovery steps.".into()));
    }
    verify(target, digest)?;
    fs::remove_file(marker).map_err(|_| STORAGE)?;
    Ok(Some(Outcome::success(target)))
}

// Called after the UI mounts and the local archive can be opened. Ordinary
// manual builds neither run a helper nor access its private state.
#[tauri::command]
pub async fn development_startup(app: AppHandle) -> Result<Startup> {
    tauri::async_runtime::spawn_blocking(move || {
        let dir = root();
        let outcome = if let Some(root) = &dir {
            Archive::open(&app.path().app_data_dir().map_err(|_| STORAGE)?)?;
            resume(root, COMMIT, |target, digest| {
                Link::paired()?.verify_checkout(target, digest)
            })?
        } else {
            None
        };
        Ok(Startup {
            commit: COMMIT,
            managed: dir.is_some(),
            outcome,
        })
    })
    .await
    .map_err(|_| "Could not verify the development installation.".to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state(dir: &Path, phase: &str, target: &str) {
        let data = serde_json::json!({"phase":phase, "target":target, "error":null});
        write_marker(dir, "state.json", &data.to_string()).unwrap();
    }

    #[test]
    fn initial_install_acknowledges_only_the_matching_process_and_revision() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let sha = "a".repeat(40);
        state(root, "restarting", &sha);
        resume(root, &"b".repeat(40), |_, _| unreachable!()).unwrap();
        assert!(!root.join("healthy").exists());
        assert!(resume(root, &sha, |_, _| unreachable!()).unwrap().is_none());
        assert_eq!(
            fs::read_to_string(root.join("healthy")).unwrap(),
            format!("{sha} {}\n", process::id())
        );
    }

    #[test]
    fn both_hosts_must_attest_before_reporting_success() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let sha = "a".repeat(40);
        let digest = "d".repeat(64);
        state(root, "ready", &sha);
        write_marker(root, PENDING, &format!("{sha} {digest}")).unwrap();
        assert!(resume(root, &"c".repeat(40), |_, _| unreachable!()).is_err());
        assert!(resume(root, &sha, |_, _| Err("offline")).is_err());
        assert!(root.join(PENDING).exists());
        let result = resume(root, &sha, |target, model| {
            assert_eq!(target, sha);
            assert_eq!(model, digest);
            Ok(())
        })
        .unwrap()
        .unwrap();
        assert_eq!(result.status, "success");
        assert!(!root.join(PENDING).exists());
    }

    #[test]
    fn rollback_cannot_report_success_or_replay_a_pending_update() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let target = "a".repeat(40);
        state(root, "failed", &target);
        write_marker(root, PENDING, &format!("{target} {}", "b".repeat(64))).unwrap();
        assert!(resume(root, &"c".repeat(40), |_, _| unreachable!()).is_err());
        assert!(!root.join(PENDING).exists());
    }
}
