//! One private, durable record per approved attempt. No credentials or commands.
//! Only the latest attempt can be reconciled, never automatically replayed.
use super::*;
use crate::protocol::{valid_candidate, Health};
use std::os::unix::fs::OpenOptionsExt;

pub(super) fn lock(root: &Path) -> Result<fs::File> {
    let file = fs::OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(root.join(".coordinator.lock"))
        .map_err(|_| STORAGE)?;
    let meta = file.metadata().map_err(|_| STORAGE)?;
    if !meta.is_file() || meta.nlink() != 1 || meta.mode() & 0o077 != 0 || meta.uid() != owner() {
        return Err(STORAGE.into());
    }
    file.try_lock()
        .map_err(|_| "Another development update or maintenance operation is in progress.")?;
    Ok(file)
}

fn identifier() -> Result<String> {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).map_err(|_| STORAGE)?;
    Ok(hex::encode(bytes))
}

pub(super) fn read(root: &Path, name: &str) -> Result<Option<String>> {
    read_bounded(root, name, 4096)
}

pub(super) fn read_bounded(root: &Path, name: &str, limit: u64) -> Result<Option<String>> {
    let file = match fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(root.join(name))
    {
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        other => other.map_err(|_| STORAGE)?,
    };
    let meta = file.metadata().map_err(|_| STORAGE)?;
    if !meta.is_file()
        || meta.uid() != owner()
        || meta.nlink() != 1
        || meta.len() > limit
        || meta.mode() & 0o022 != 0
    {
        return Err(STORAGE.into());
    }
    let mut value = String::new();
    file.take(limit + 1)
        .read_to_string(&mut value)
        .map_err(|_| STORAGE)?;
    if value.len() as u64 > limit {
        return Err(STORAGE.into());
    }
    Ok(Some(value))
}

pub(super) fn write(root: &Path, name: &str, value: &str) -> Result<()> {
    let tmp = root.join(format!(".write-{}", identifier()?));
    let mut file = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(&tmp)
        .map_err(|_| STORAGE)?;
    let mut persist = || -> std::io::Result<()> {
        file.write_all(value.as_bytes())?;
        file.sync_all()?;
        fs::rename(&tmp, root.join(name))?;
        fs::File::open(root)?.sync_all()
    };
    let result = persist();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result.map_err(|_| STORAGE.into())
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "lowercase")]
pub(super) enum Phase {
    Preparing,
    Windows,
    Mac,
    Verified,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Attempt {
    pub id: String,
    pub previous_mac: String,
    pub previous_windows: String,
    pub target: String,
    pub model: String,
    pub digest: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    candidate_model: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    candidate_digest: Option<String>,
    pub phase: Phase,
}

impl Attempt {
    pub fn begin(root: &Path, mac: &str, target: &str, prior: &Health) -> Result<Self> {
        let record = Self {
            id: identifier()?,
            previous_mac: mac.into(),
            previous_windows: prior.commit.clone(),
            target: target.into(),
            model: prior.model.clone(),
            digest: prior.digest.clone(),
            candidate_model: prior.candidate_model.clone(),
            candidate_digest: prior.candidate_digest.clone(),
            phase: Phase::Preparing,
        };
        record.save(root)?;
        write(root, "latest-attempt", &record.id)?;
        Ok(record)
    }

    fn valid(&self) -> bool {
        hex_id(&self.id, 32)
            && hex_id(&self.target, 40)
            && hex_id(&self.previous_mac, 40)
            && hex_id(&self.previous_windows, 40)
            && hex_id(&self.digest, 64)
            && crate::protocol::approved(&self.model)
            && valid_candidate(
                &self.model,
                self.candidate_model.as_deref(),
                self.candidate_digest.as_deref(),
            )
    }

    pub fn matches_models(&self, health: &Health) -> bool {
        self.model == health.model
            && self.digest == health.digest
            && self.candidate_model == health.candidate_model
            && self.candidate_digest == health.candidate_digest
    }

    fn save(&self, root: &Path) -> Result<()> {
        if !self.valid() {
            return Err(STORAGE.into());
        }
        write(
            root,
            &format!("deployment-{}.json", self.id),
            &serde_json::to_string(self).map_err(|_| STORAGE)?,
        )
    }

    pub fn advance(&mut self, root: &Path, phase: Phase) -> Result<()> {
        let mut next = self.clone();
        next.phase = phase;
        next.save(root)?;
        *self = next;
        Ok(())
    }

    pub fn latest(root: &Path) -> Result<Option<Self>> {
        let Some(id) = read(root, "latest-attempt")? else {
            return Ok(None);
        };
        if !hex_id(&id, 32) {
            return Err(STORAGE.into());
        }
        let text = read(root, &format!("deployment-{id}.json"))?.ok_or(STORAGE)?;
        let attempt: Self = serde_json::from_str(&text).map_err(|_| STORAGE)?;
        if attempt.id != id || !attempt.valid() {
            return Err(STORAGE.into());
        }
        Ok(Some(attempt))
    }
}
