//! The development manager shares the existing private, authenticated v1 transport.
use super::*;
use std::time::Instant;

#[derive(Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Phase {
    Idle,
    Staging,
    Restarting,
    Ready,
    Failed,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Development {
    v: u8,
    commit: String,
    target: Option<String>,
    phase: Phase,
    error: Option<String>,
}

impl Development {
    fn valid(&self) -> bool {
        self.v == 1
            && hex_id(&self.commit, 40)
            && self.target.as_ref().is_none_or(|s| hex_id(s, 40))
            && self.error.as_ref().is_none_or(|s| {
                !s.is_empty()
                    && s.len() <= 160
                    && s.bytes().all(|b| b.is_ascii_graphic() || b == b' ')
            })
            && match self.phase {
                Phase::Idle => self.target.is_none() && self.error.is_none(),
                Phase::Staging | Phase::Restarting => self.target.is_some() && self.error.is_none(),
                Phase::Ready => self.target.as_ref() == Some(&self.commit) && self.error.is_none(),
                Phase::Failed => self.error.is_some(),
            }
    }

    fn done(&self, target: &str) -> std::result::Result<bool, String> {
        if self.target.as_deref() != Some(target) {
            return Err("Windows reported a different target. Check the manager on the PC.".into());
        }
        match self.phase {
            Phase::Failed => Err(format!(
                "Windows could not activate {target}. {}. Check the development manager.",
                self.error
                    .as_deref()
                    .unwrap_or("Unknown error")
                    .replace('_', " ")
            )),
            Phase::Ready if self.commit == target => Ok(true),
            Phase::Staging | Phase::Restarting => Ok(false),
            _ => Err("Windows did not verify the requested commit.".into()),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AcceptedCommit {
    v: u8,
    commit: String,
}

impl Link {
    fn development(&self) -> Result<Development> {
        let state: Development = self.request("/development", None, 2048)?;
        if !state.valid() {
            return Err(INVALID);
        }
        Ok(state)
    }

    pub fn idle_checkout(&self, archive: &Archive) -> Result<Health> {
        let health = self.health()?;
        if let Some(run) = &health.latest {
            if !run.terminal() || archive.receipt(&run.id)?.is_none() {
                return Err(
                    "Let the current Windows run finish and sync to History before updating.",
                );
            }
        }
        let current = self.development()?;
        if current.commit != health.commit
            || matches!(current.phase, Phase::Staging | Phase::Restarting)
        {
            return Err("Windows is changing checkouts. Wait for the manager to finish.");
        }
        Ok(health)
    }

    pub fn verify_checkout(&self, target: &str, digest: &str) -> Result<()> {
        let current = self.development()?;
        let health = self.health()?;
        if current.commit != target
            || health.commit != target
            || health.digest != digest
            || !matches!(current.phase, Phase::Ready | Phase::Idle)
        {
            return Err(
                "Windows health did not confirm the requested revision and original model.",
            );
        }
        Ok(())
    }

    pub fn update_checkout(&self, target: &str) -> std::result::Result<(), String> {
        let response: Result<AcceptedCommit> =
            self.request("/development/update", Some(json!({"commit":target})), 1024);
        // A restart can interrupt the acknowledgment. Read status, never replay the POST.
        match response {
            Ok(a) if a.v == 1 && a.commit == target => (),
            Ok(_) => return Err(INVALID.into()),
            Err(OFFLINE) => (),
            Err(e) => return Err(e.into()),
        }
        let deadline = Instant::now() + Duration::from_secs(12 * 60);
        loop {
            match self.development() {
                Ok(state) => {
                    if state.done(target)? {
                        return Ok(());
                    }
                }
                Err(OFFLINE) => (),
                Err(e) => return Err(e.into()),
            }
            if Instant::now() >= deadline {
                return Err("Windows did not confirm the update within 12 minutes. Check the PC and Tailscale before retrying. The Mac app is unchanged.".into());
            }
            std::thread::sleep(Duration::from_secs(2));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_matching_ready_state_completes_an_update() {
        let target = "a".repeat(40);
        let mut s = Development {
            v: 1,
            commit: "b".repeat(40),
            target: Some(target.clone()),
            phase: Phase::Staging,
            error: None,
        };
        assert!(s.valid() && !s.done(&target).unwrap());
        assert!(s.done(&s.commit).is_err());
        s.phase = Phase::Ready;
        assert!(!s.valid() && s.done(&target).is_err());
        s.commit = target.clone();
        assert!(s.valid() && s.done(&target).unwrap());
        s.phase = Phase::Failed;
        s.error = Some("main_changed".into());
        assert!(s.valid() && s.done(&target).unwrap_err().contains("main changed"));
        s.target = Some("origin/main".into());
        assert!(!s.valid());
    }
}
