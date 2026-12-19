//! Managed updates share the existing private, authenticated v1 transport.
use super::*;
use std::time::Instant;

const UPGRADE: &str =
    "The Windows manager or Agent is incompatible. Run Windows maintenance before updating.";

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
struct Development {
    v: u8,
    protocol: u8,
    manager: u8,
    agent: u8,
    attempt: Option<String>,
    commit: String,
    target: Option<String>,
    phase: Phase,
    error: Option<String>,
}

impl Development {
    fn validate(&self) -> Result<()> {
        if (self.protocol, self.manager, self.agent) != (1, 1, 1) {
            return Err(UPGRADE);
        }
        let identified = self.attempt.as_ref().is_some_and(|s| hex_id(s, 32))
            && self.target.as_ref().is_some_and(|s| hex_id(s, 40));
        if self.v != 1
            || !hex_id(&self.commit, 40)
            || (self.phase == Phase::Failed) != self.error.is_some()
            || self.error.as_ref().is_some_and(|s| !crate::report::code(s))
            || !match self.phase {
                Phase::Idle => self.target.is_none() && self.attempt.is_none(),
                Phase::Staging | Phase::Restarting | Phase::Failed => identified,
                Phase::Ready => identified && self.target.as_ref() == Some(&self.commit),
            }
        {
            return Err(INVALID);
        }
        Ok(())
    }

    fn done(&self, target: &str, attempt: &str) -> std::result::Result<bool, String> {
        self.validate()?;
        match self.phase {
            Phase::Idle => Err("Windows has no active deployment record. Review both revisions.".into()),
            _ if self.target.as_deref() != Some(target) || self.attempt.as_deref() != Some(attempt) => {
                Err("Windows did not confirm this deployment ID and target. Check the manager on the PC.".into())
            }
            Phase::Failed => Err(format!(
                "Windows could not activate {target}. {}. Check the development manager.",
                self.error
                    .as_deref()
                    .unwrap_or("Unknown error")
                    .replace('_', " ")
            )),
            Phase::Ready => Ok(true),
            Phase::Staging | Phase::Restarting => Ok(false),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AcceptedCommit {
    v: u8,
    commit: String,
    attempt: String,
}

impl Link {
    fn development(&self) -> Result<Development> {
        let state: Development = self.request("/development", None, 2048).map_err(|e| {
            if e == INVALID {
                UPGRADE
            } else {
                e
            }
        })?;
        state.validate()?;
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

    pub fn confirm_attempt(&self, target: &str, attempt: &str) -> std::result::Result<(), String> {
        if !self.development()?.done(target, attempt)? {
            return Err(
                "Windows is still changing checkouts. Wait for the manager to finish.".into(),
            );
        }
        Ok(())
    }

    pub fn update_checkout(&self, target: &str, attempt: &str) -> std::result::Result<(), String> {
        if !hex_id(target, 40) || !hex_id(attempt, 32) {
            return Err(INVALID.into());
        }
        let response: Result<AcceptedCommit> = self.request(
            "/development/update",
            Some(json!({"commit":target,"attempt":attempt})),
            1024,
        );
        // A restart can interrupt the acknowledgment. Read status, never replay the POST.
        match response {
            Ok(a) if a.v == 1 && a.commit == target && a.attempt == attempt => (),
            Ok(_) => return Err(INVALID.into()),
            Err(OFFLINE) => (),
            Err(e) => return Err(e.into()),
        }
        let deadline = Instant::now() + Duration::from_secs(12 * 60);
        loop {
            match self.development() {
                Ok(state) => {
                    if state.done(target, attempt)? {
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
    fn only_compatible_matching_ready_state_completes_the_same_attempt() {
        let target = "a".repeat(40);
        let id = "c".repeat(32);
        let mut s = Development {
            v: 1,
            protocol: 1,
            agent: 1,
            manager: 1,
            attempt: Some(id.clone()),
            commit: "b".repeat(40),
            target: Some(target.clone()),
            phase: Phase::Staging,
            error: None,
        };
        assert!(!s.done(&target, &id).unwrap());
        assert!(s.done(&s.commit, &id).is_err());
        s.phase = Phase::Ready;
        assert!(s.done(&target, &id).is_err());
        s.commit = target.clone();
        assert!(s.done(&target, &id).unwrap());
        assert!(s.done(&target, &"d".repeat(32)).is_err());
        for (protocol, manager, agent) in [(0, 1, 1), (1, 2, 1), (1, 1, 2)] {
            (s.protocol, s.manager, s.agent) = (protocol, manager, agent);
            assert_eq!(s.done(&target, &id).unwrap_err(), UPGRADE);
        }
        (s.protocol, s.manager, s.agent) = (1, 1, 1);
        s.phase = Phase::Failed;
        s.error = Some("main_changed".into());
        assert!(s.done(&target, &id).unwrap_err().contains("main changed"));
        s.target = Some("origin/main".into());
        assert!(s.validate().is_err());
    }
}
