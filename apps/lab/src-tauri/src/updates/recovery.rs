//! An interrupted transaction is an advisory receipt, never permission to retry.
//! No token, credential, path, artifact, challenge or command is persisted here.
use crate::Result;
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::{Read, Write},
    os::unix::fs::OpenOptionsExt,
    path::Path,
    sync::Mutex,
};

const NAME: &str = "update-receipt-v1.json";
const ERROR: &str = "Could not save the update checkpoint. Check local application storage.";
static IO: Mutex<()> = Mutex::new(());

// The private handoff deliberately opens a second process. Keep the lock on
// a stable, non-symlink inode. Closing or crashing releases it automatically.
pub(super) fn transaction(root: &Path) -> Result<fs::File> {
    let file = fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .mode(0o600)
        .open(root.join("update.lock"))
        .map_err(|_| ERROR)?;
    if !file.metadata().is_ok_and(|m| m.is_file()) {
        return Err(ERROR);
    }
    file.try_lock().map_err(|_| super::BUSY)?;
    Ok(file)
}

#[derive(Serialize, Deserialize, Copy, Clone, Debug, PartialEq, Eq)]
enum Step {
    Windows,
    WindowsVerified,
    Mac,
    Handoff,
    Started,
    Complete,
    Stopped,
    PairingChanged,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Receipt {
    target: String,
    expected: Option<(String, String, String)>,
    step: Step,
    handoff: Option<String>,
}

impl Receipt {
    pub(super) fn new(target: &str, expected: Option<(String, String, String)>) -> Self {
        Self {
            target: target.to_owned(),
            step: if expected.is_some() {
                Step::Windows
            } else {
                Step::Mac
            },
            expected,
            handoff: None,
        }
    }
    fn persist(&self, root: &Path) -> Result<()> {
        let mut file = tempfile::NamedTempFile::new_in(root).map_err(|_| ERROR)?;
        let bytes = serde_json::to_vec(self).map_err(|_| ERROR)?;
        file.write_all(&bytes)
            .and_then(|_| file.as_file().sync_all())
            .map_err(|_| ERROR)?;
        file.persist(root.join(NAME)).map_err(|_| ERROR)?;
        Ok(())
    }
    fn save(&self, root: &Path) -> Result<()> {
        let _lock = IO.lock().map_err(|_| ERROR)?;
        self.persist(root)
    }
    pub(super) fn begin(&self, root: &Path) -> Result<()> {
        self.save(root)
    }
    pub(super) fn verified(&mut self, root: &Path, mac: bool) -> Result<()> {
        self.step = if mac {
            Step::WindowsVerified
        } else {
            Step::Complete
        };
        self.save(root)
    }
    pub(super) fn handoff(&mut self, root: &Path, private: bool) -> Result<Option<String>> {
        if private {
            let mut nonce = [0; 32];
            getrandom::fill(&mut nonce).map_err(|_| ERROR)?;
            self.handoff = Some(hex::encode(nonce));
        }
        self.step = Step::Handoff;
        self.save(root)?;
        Ok(self.handoff.clone())
    }
    pub(super) fn stopped(&mut self, root: &Path) {
        self.step = Step::Stopped;
        let _ = self.save(root);
    }
    fn note(&self, current: &str) -> &'static str {
        match self.step {
            Step::Windows => "Windows approval may have been interrupted. Reconnect and check its version. Lab will not repeat approval.",
            Step::WindowsVerified => "Windows was verified. The Mac update did not finish. Check for updates again.",
            Step::Mac => "The Mac update did not finish. Check for updates again.",
            Step::Handoff if current == self.target => "Mac update launched. Check the local archive and connection.",
            Step::Handoff | Step::Stopped => "Mac installation was interrupted or blocked. Check both versions before trying again.",
            Step::Started | Step::Complete if current != self.target => "This copy of Lab differs from the version in the update receipt. Check which app you opened.",
            Step::PairingChanged => "The Windows pairing changed before update confirmation. Check both versions.",
            Step::Started => "Mac update started. Waiting for the expected Windows agent to reconnect and authenticate.",
            Step::Complete if self.expected.is_none() => "Mac update confirmed. Lab opened the local archive.",
            Step::Complete => "Update confirmed. Lab verified the requested versions and connection.",
        }
    }
}

fn load(root: &Path) -> Result<Option<Receipt>> {
    let path = root.join(NAME);
    match path.symlink_metadata() {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Ok(m) if m.is_file() && m.len() <= 2048 => {}
        _ => return Err(ERROR),
    }
    let file = fs::File::open(path).map_err(|_| ERROR)?;
    serde_json::from_reader(file.take(2049))
        .map(Some)
        .map_err(|_| ERROR)
}

pub(super) fn message(root: &Path) -> Option<String> {
    let _lock = IO.lock().ok()?;
    match load(root) {
        Ok(item) => item.map(|r| r.note(super::VERSION).into()),
        Err(_) => {
            Some("Unreadable update receipt. Verify both installations before continuing.".into())
        }
    }
}

pub(super) fn dismiss(root: &Path) -> Result<()> {
    let _transaction = transaction(root)?;
    let _lock = IO.lock().map_err(|_| ERROR)?;
    match fs::remove_file(root.join(NAME)) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        _ => Err(ERROR),
    }
}

// Only a new process running the expected version, with a readable archive,
// acknowledges a Mac handoff. Reconnect is confirmed separately by paired IPC.
pub(super) fn launched(root: &Path, current: &str, handoff: Option<&str>) -> Result<()> {
    let _lock = IO.lock().map_err(|_| ERROR)?;
    if let Some(mut item) = load(root)? {
        if item.step == Step::Handoff
            && item.target == current
            && item.handoff.as_deref() == handoff
        {
            item.step = if item.expected.is_some() {
                Step::Started
            } else {
                Step::Complete
            };
            item.persist(root)?;
        }
    }
    Ok(())
}

// Pairing commands already hold the transaction lock. A new workstation
// with the same DNS name must not complete a pending reconnect.
pub(super) fn pairing_changed(root: &Path) -> Result<()> {
    let _lock = IO.lock().map_err(|_| ERROR)?;
    if let Some(mut item) = load(root)? {
        if item.expected.is_some() && matches!(item.step, Step::Handoff | Step::Started) {
            item.step = Step::PairingChanged;
            item.expected = None;
            item.handoff = None;
            item.persist(root)?;
        }
    }
    Ok(())
}

pub(super) fn connected(root: &Path, matches: impl FnOnce(&str, &str, &str) -> bool) -> Result<()> {
    // The old process can still own the handoff. In that case the new app's
    // next authenticated poll retries confirmation without touching the file.
    if !root.join(NAME).exists() {
        return Ok(());
    }
    let _transaction = transaction(root)?;
    let _lock = IO.lock().map_err(|_| ERROR)?;
    if let Some(mut item) = load(root)? {
        if item.step == Step::Started
            && item.target == super::VERSION
            && item
                .expected
                .as_ref()
                .is_some_and(|(d, v, c)| matches(d, v, c))
        {
            item.step = Step::Complete;
            item.persist(root)?;
        }
    }
    Ok(())
}

pub(super) fn acknowledged(root: &Path, target: &str, handoff: &str) -> bool {
    matches!(load(root), Ok(Some(item)) if item.target == target &&
        item.handoff.as_deref() == Some(handoff) && matches!(item.step,Step::Started|Step::Complete))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn interruption_is_never_replayed_or_acknowledged_by_the_wrong_version() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path();
        let mut r = Receipt::new(
            "2.0.0",
            Some(("machine".into(), "1.1.0".into(), "a".repeat(40))),
        );
        r.begin(path).unwrap();
        launched(path, "2.0.0", None).unwrap();
        assert_eq!(load(path).unwrap().unwrap().step, Step::Windows);
        r.verified(path, true).unwrap();
        assert!(!acknowledged(path, "2.0.0", "stale"));
        let nonce = r.handoff(path, true).unwrap().unwrap();
        launched(path, "1.9.9", Some(&nonce)).unwrap();
        launched(path, "2.0.0", Some("stale")).unwrap();
        launched(path, "2.0.0", None).unwrap();
        assert!(!acknowledged(path, "2.0.0", &nonce));
        launched(path, "2.0.0", Some(&nonce)).unwrap();
        assert!(acknowledged(path, "2.0.0", &nonce));
        assert!(!acknowledged(path, "2.0.0", "stale"));
        assert_eq!(load(path).unwrap().unwrap().step, Step::Started);
        dismiss(path).unwrap();
        assert!(message(path).is_none());
        fs::write(path.join(NAME), b"truncated").unwrap();
        assert!(!acknowledged(path, "2.0.0", &nonce));
        assert!(message(path).unwrap().contains("Unreadable"));
    }

    #[test]
    fn another_instance_cannot_dismiss_or_replace_an_active_handoff() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let guard = transaction(root).unwrap();
        let mut r = Receipt::new(super::super::VERSION, None);
        r.handoff(root, false).unwrap();
        assert!(transaction(root).is_err());
        assert!(dismiss(root).is_err());
        launched(root, super::super::VERSION, None).unwrap();
        assert!(message(root).unwrap().contains("archive"));
        drop(guard);
        dismiss(root).unwrap();
        assert!(message(root).is_none());
    }

    #[test]
    fn reconnect_waits_for_lock_and_never_confirms_a_different_app_version() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let guard = transaction(root).unwrap();
        let mut receipt = Receipt::new(
            super::super::VERSION,
            Some(("pc".into(), "1.1.0".into(), "a".repeat(40))),
        );
        receipt.handoff(root, false).unwrap();
        launched(root, super::super::VERSION, None).unwrap();
        assert!(connected(root, |_, _, _| panic!("unexpected write")).is_err());
        let waiting = load(root).unwrap().unwrap();
        assert_eq!(waiting.step, Step::Started);
        assert!(waiting.note("0.0.1").contains("differs"));
        drop(guard);
        connected(root, |_, _, _| false).unwrap();
        assert_eq!(load(root).unwrap().unwrap().step, Step::Started);
        connected(root, |d, v, c| {
            d == "pc" && v == "1.1.0" && c == "a".repeat(40)
        })
        .unwrap();
        let complete = load(root).unwrap().unwrap();
        assert_eq!(complete.step, Step::Complete);
        assert!(complete.note("0.0.1").contains("differs"));
        assert!(complete.note(super::super::VERSION).contains("confirmed"));
    }

    #[test]
    fn replacement_pairing_cannot_finish_a_previous_reconnect() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let mut r = Receipt::new(
            super::super::VERSION,
            Some(("pc".into(), "1.1.0".into(), "a".repeat(40))),
        );
        for launched_already in [false, true] {
            let guard = transaction(root).unwrap();
            let nonce = r.handoff(root, true).unwrap();
            if launched_already {
                launched(root, super::super::VERSION, nonce.as_deref()).unwrap();
            }
            pairing_changed(root).unwrap();
            drop(guard);
            launched(root, super::super::VERSION, nonce.as_deref()).unwrap();
            connected(root, |_, _, _| panic!("stale pairing")).unwrap();
            let stopped = load(root).unwrap().unwrap();
            assert_eq!(stopped.step, Step::PairingChanged);
            assert!(stopped.expected.is_none() && stopped.handoff.is_none());
        }
    }
}
