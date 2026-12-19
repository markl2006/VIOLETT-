//! Atomic exchange of two sibling-volume directories. The old app stays in
//! a private backup. Launch Services alone decides whether the new app opens.
use super::{local_build, recovery, Result, INSTALL};
use std::{
    ffi::CString,
    os::unix::ffi::OsStrExt,
    path::Path,
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};

const FAILED: &str = "macOS did not confirm launch. The previous app was restored. Check the build and macOS policy.";
const RECOVER: &str = "Mac recovery could not swap the apps back. Check the retained backup under ~/Applications before reopening.";
const UNCERTAIN: &str = "Mac launch is still unconfirmed. Quit both copies and check the installed version and retained backup before reopening.";

fn swap(a: &Path, b: &Path) -> Result<()> {
    let name = |p: &Path| CString::new(p.as_os_str().as_bytes()).map_err(|_| INSTALL);
    let (a, b) = (name(a)?, name(b)?);
    // SAFETY: both C strings are NUL terminated and live across this syscall.
    let rc = unsafe { libc::renamex_np(a.as_ptr(), b.as_ptr(), libc::RENAME_SWAP) };
    if rc != 0 {
        return Err(INSTALL);
    }
    Ok(())
}

fn exchange(current: &Path, next: &Path, launch: impl FnOnce() -> Result<bool>) -> Result<()> {
    swap(current, next)?;
    if !launch()? {
        swap(current, next).map_err(|_| RECOVER)?;
        return Err(FAILED);
    }
    Ok(())
}

pub(super) fn activate(
    current: &Path,
    next: &Path,
    root: &Path,
    target: &str,
    nonce: &str,
) -> Result<()> {
    exchange(current, next, || {
        let start = Instant::now();
        if local_build::verify(current, target).is_err() {
            return Ok(false);
        }
        // -W waits for the launched process to exit. Only reverse the swap
        // after a definite refusal or early exit, never underneath a live app.
        let Ok(mut opened) = Command::new("/usr/bin/open")
            .args(["-n", "-W"])
            .arg(current)
            .arg("--args")
            .arg(format!("--violett-handoff={nonce}"))
            .env_clear()
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
        else {
            return Ok(false);
        };
        while start.elapsed() < Duration::from_secs(90) {
            if opened.try_wait().map_err(|_| UNCERTAIN)?.is_some() {
                return Ok(false);
            }
            if recovery::acknowledged(root, target, nonce) {
                return Ok(true);
            }
            thread::sleep(Duration::from_millis(250));
        }
        Err(UNCERTAIN)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    #[test]
    fn swap_rolls_back_when_launch_is_refused_and_retains_prior_app_on_success() {
        let dir = tempfile::tempdir().unwrap();
        let (old, new) = (dir.path().join("old"), dir.path().join("new"));
        for (name, data) in [(&old, "installed"), (&new, "candidate")] {
            fs::create_dir(name).unwrap();
            fs::write(name.join("test"), data).unwrap();
        }
        assert_eq!(exchange(&old, &new, || Ok(false)), Err(FAILED));
        assert_eq!(fs::read_to_string(old.join("test")).unwrap(), "installed");
        exchange(&old, &new, || Ok(true)).unwrap();
        assert_eq!(fs::read_to_string(old.join("test")).unwrap(), "candidate");
        assert_eq!(fs::read_to_string(new.join("test")).unwrap(), "installed");
        assert_eq!(exchange(&new, &old, || Err(UNCERTAIN)), Err(UNCERTAIN));
        assert_eq!(fs::read_to_string(new.join("test")).unwrap(), "candidate");
    }
}
