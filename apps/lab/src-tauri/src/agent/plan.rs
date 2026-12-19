//! Native Windows-first update. A renderer-supplied ID can only select an
//! independently advertised release. Boot proofs stay out of the webview.
use super::{
    credential,
    supervisor::{synced, CHANGED},
    Archive, Credential, Health, Link, Result, Run, Status, INVALID, OFFLINE, SESSION_CHANGED,
    TAILSCALE, UNPAIRED,
};
use crate::{
    protocol::supervisor::{Phase, Supervisor},
    release::stable,
};
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    sync::{
        atomic::{AtomicBool, Ordering},
        OnceLock,
    },
    time::{Duration, Instant},
};

const MAC: &str = env!("CARGO_PKG_VERSION");
const INCOMPATIBLE: &str =
    "The Windows agent must support this Mac release’s protocol and Landscape version.";
const SUPERVISED: &str = "A combined update requires a paired, supervised Windows agent targeting version 1.1.0 or later.";
const DRIFT: &str =
    "The Windows device, agent, model, release or run changed. Check both updates again.";
const ROLLBACK: &str = "Windows rolled back the agent update. The Mac update stopped.";
const TIMEOUT: &str =
    "Windows did not confirm the new agent in time. Check its status before updating the Mac.";
const WAIT: Duration = Duration::from_secs(600);
const POLL: Duration = Duration::from_secs(2);

fn supports_lease(version: &str) -> bool {
    stable(version).is_ok_and(|v| v >= semver::Version::new(1, 1, 0))
}

fn ready(h: &Health, archive: &Archive, protocol: u8, landscape: u8) -> Result<()> {
    if !h.supports(protocol, landscape) {
        return Err(INCOMPATIBLE);
    }
    if let Some(s) = &h.supervisor {
        // The advertised Windows release can require a newer Mac while
        // the running Windows agent remains compatible with this Mac.
        let mac_first = s.phase == Phase::Incompatible
            && s.reason.as_deref() == Some("mac_update_required")
            && stable(&s.offer.as_ref().ok_or(CHANGED)?.min_mac)? > stable(MAC)?;
        if !mac_first && (!matches!(s.phase, Phase::Idle | Phase::Available) || s.reason.is_some())
        {
            return Err(CHANGED);
        }
    }
    synced(h, archive)
}

fn note_preview(notes: &str) -> String {
    let line = notes.split_whitespace().collect::<Vec<_>>().join(" ");
    let mut chars = line.chars();
    let mut text: String = chars.by_ref().take(200).collect();
    if chars.next().is_some() {
        text.push('…');
    }
    text
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reservation {
    v: u8,
    challenge: String,
    target: String,
}

fn reserve(link: &Link, health: &Health, target: &str) -> Result<Instant> {
    let supervisor = health.supervisor.as_ref().ok_or(SUPERVISED)?;
    if !supports_lease(&supervisor.version) || stable(target)? <= stable(MAC)? {
        return Err(INCOMPATIBLE);
    }
    let mut body = json!(health.handshake().ok_or(SUPERVISED)?);
    body["latest"] = json!(health.latest.as_ref().map(|r| &r.id));
    body["target"] = json!(target);
    // The Windows lease starts inside this POST. Charge the round trip,
    // but not discovery, health checks or Keychain interaction beforehand.
    let requested = Instant::now();
    let echo: Reservation = link.request("/updates/restart", Some(body), 1024)?;
    if echo.v != 1 || echo.challenge != supervisor.challenge || echo.target != target {
        return Err(INVALID);
    }
    Ok(requested)
}

fn standalone(
    archive: &Archive,
    protocol: u8,
    landscape: u8,
    target: Option<&str>,
) -> Result<Option<Instant>> {
    let Some(c) = credential()? else {
        return Ok(None);
    };
    let link = Link::from_keychain(c)?;
    let health = link.checked_health(|h| ready(h, archive, protocol, landscape))?;
    if let Some(target) = target {
        if health
            .supervisor
            .as_ref()
            .is_some_and(|s| supports_lease(&s.version))
        {
            return reserve(&link, &health, target).map(Some);
        }
    }
    Ok(None)
}

pub fn ready_for_mac(archive: &Archive, protocol: u8, landscape: u8) -> Result<()> {
    standalone(archive, protocol, landscape, None).map(|_| ())
}

pub fn reserve_mac_restart(
    archive: &Archive,
    protocol: u8,
    landscape: u8,
    target: &str,
) -> Result<Option<Instant>> {
    standalone(archive, protocol, landscape, Some(target))
}

pub fn recovery_matches(status: &Status, device: &str, version: &str, commit: &str) -> bool {
    status.device == device
        && !status.blocks_restart()
        && status.health.supports(1, 1)
        && status.health.commit == commit
        && status.health.supervisor.as_ref().is_some_and(|s| {
            s.version == version
                && supports_lease(version)
                && s.reason.is_none()
                && matches!(s.phase, Phase::Idle | Phase::Available)
        })
}

#[derive(PartialEq, Eq)]
struct Peer {
    node: String,
    name: String,
    credential_hash: [u8; 32],
}

impl From<&Credential> for Peer {
    fn from(c: &Credential) -> Self {
        Self {
            node: c.id.clone(),
            name: c.name.clone(),
            credential_hash: Sha256::digest(c.token.as_bytes()).into(),
        }
    }
}

pub struct UpdatePlan {
    peer: Peer,
    source: Supervisor,
    commit: String,
    model: String,
    digest: String,
    latest: Option<Run>,
    protocol: u8,
    landscape: u8,
    started: AtomicBool,
    final_boot: OnceLock<String>,
}

impl UpdatePlan {
    pub fn prepare(
        archive: &Archive,
        id: Option<&str>,
        protocol: u8,
        landscape: u8,
    ) -> Result<Self> {
        let c = credential()?.ok_or(UNPAIRED)?;
        let peer = Peer::from(&c);
        let health =
            Link::from_keychain(c)?.checked_health(|h| ready(h, archive, protocol, landscape))?;
        Self::capture(peer, health, id, protocol, landscape)
    }

    fn capture(
        peer: Peer,
        health: Health,
        id: Option<&str>,
        protocol: u8,
        landscape: u8,
    ) -> Result<Self> {
        let source = health.supervisor.as_ref().ok_or(SUPERVISED)?;
        let version = match (source.phase, id) {
            (Phase::Idle, None) => &source.version,
            (Phase::Available, Some(id)) => &health.compatible_offer(id).ok_or(CHANGED)?.version,
            _ => return Err(CHANGED),
        };
        if !supports_lease(version) {
            return Err(SUPERVISED);
        }
        Ok(Self {
            peer,
            source: health.supervisor.ok_or(SUPERVISED)?,
            commit: health.commit,
            model: health.model,
            digest: health.digest,
            latest: health.latest,
            protocol,
            landscape,
            started: AtomicBool::new(false),
            final_boot: OnceLock::new(),
        })
    }

    fn link(&self) -> Result<Link> {
        // Re-resolve the pinned node after each reconnect, even when its IP
        // changes. A different node, name or pairing needs fresh consent.
        let c = credential()?.ok_or(UNPAIRED)?;
        if Peer::from(&c) != self.peer {
            return Err(DRIFT);
        }
        Link::from_keychain(c)
    }

    fn target(&self) -> (&str, &str) {
        match &self.source.offer {
            Some(o) => (&o.version, &o.commit),
            None => (&self.source.version, &self.commit),
        }
    }

    pub fn expected(&self) -> (String, String, String) {
        let (version, commit) = self.target();
        (self.peer.name.clone(), version.into(), commit.into())
    }

    pub fn description(&self) -> String {
        let version = &self.source.version;
        let action = match &self.source.offer {
            Some(o) => format!(
                "Update Windows Agent {version} → {} first and verify its restart.\nCommit {}\nSigner SHA-256 {}\nRequires Lab {} or later\n\nWindows release notes\n{}",
                o.version, o.commit, o.signer, o.min_mac, note_preview(&o.notes)
            ),
            None => format!("Keep Windows Agent {version} and verify its connection.\nCommit {}", self.commit),
        };
        format!(
            "{}\nProtocol v{} · Landscape v{}\n{action}",
            self.peer.name, self.protocol, self.landscape
        )
    }

    fn check<'a>(&self, archive: &Archive, h: &'a Health) -> Result<&'a Supervisor> {
        let s = h.supervisor.as_ref().ok_or(DRIFT)?;
        if s.phase == Phase::RolledBack {
            return Err(ROLLBACK);
        }
        if !h.supports(self.protocol, self.landscape)
            || s.reason.is_some()
            || s.supervisor_version != self.source.supervisor_version
            || h.model != self.model
            || h.digest != self.digest
            || h.latest != self.latest
        {
            return Err(DRIFT);
        }
        synced(h, archive)?;
        Ok(s)
    }

    pub fn apply(&self, archive: &Archive) -> Result<()> {
        self.apply_via(archive, || self.link(), crate::updates::pending_run)
    }

    fn apply_via(
        &self,
        archive: &Archive,
        mut connect: impl FnMut() -> Result<Link>,
        pending: impl Fn(bool),
    ) -> Result<()> {
        if self.started.swap(true, Ordering::AcqRel) {
            return Err(CHANGED);
        }
        let link = connect()?;
        let current = link.checked_health(|h| {
            if self.check(archive, h)? != &self.source || h.commit != self.commit {
                return Err(DRIFT);
            }
            Ok(())
        })?;
        let boot = if let Some(offer) = &self.source.offer {
            pending(true);
            match link.authorize(&current, &offer.id) {
                // A dropped response never causes a second approval. Only
                // fresh, authenticated target health can resolve ambiguity.
                Ok(()) | Err(OFFLINE) => (),
                Err(e) => return Err(e),
            }
            self.reconcile(archive, &mut connect)?
        } else {
            self.source.challenge.clone()
        };
        self.final_boot.set(boot).map_err(|_| DRIFT)?;
        pending(false);
        Ok(())
    }

    fn trial(&self, archive: &Archive, h: &Health, boot: &mut Option<String>) -> Result<()> {
        let s = self.check(archive, h)?;
        match s.phase {
            Phase::Installing
                if boot.is_none()
                    && s.challenge == self.source.challenge
                    && s.version == self.source.version
                    && h.commit == self.commit =>
            {
                Ok(())
            }
            Phase::Verifying | Phase::Idle
                if (s.phase == Phase::Verifying || boot.is_some())
                    && (s.version.as_str(), h.commit.as_str()) == self.target()
                    && s.challenge != self.source.challenge
                    && boot.as_ref().is_none_or(|b| b == &s.challenge) =>
            {
                *boot = Some(s.challenge.clone());
                Ok(())
            }
            _ => Err(DRIFT),
        }
    }

    fn reconcile(
        &self,
        archive: &Archive,
        connect: &mut impl FnMut() -> Result<Link>,
    ) -> Result<String> {
        let mut boot = None;
        poll_until(Instant::now() + WAIT, || {
            let health = connect()?.checked_health(|h| self.trial(archive, h, &mut boot))?;
            let s = health.supervisor.ok_or(DRIFT)?;
            Ok((s.phase == Phase::Idle).then_some(s.challenge))
        })
    }

    fn final_health(&self, archive: &Archive, link: &Link) -> Result<Health> {
        let boot = self.final_boot.get().ok_or(DRIFT)?;
        link.checked_health(|h| {
            let s = self.check(archive, h)?;
            if s.phase != Phase::Idle
                || &s.challenge != boot
                || (s.version.as_str(), h.commit.as_str()) != self.target()
            {
                return Err(DRIFT);
            }
            Ok(())
        })
    }

    pub fn verify(&self, archive: &Archive) -> Result<()> {
        self.final_health(archive, &self.link()?).map(|_| ())
    }

    pub fn reserve_restart(&self, archive: &Archive, target: &str) -> Result<Instant> {
        let link = self.link()?;
        reserve(&link, &self.final_health(archive, &link)?, target)
    }
}

fn poll_until(
    deadline: Instant,
    mut poll: impl FnMut() -> Result<Option<String>>,
) -> Result<String> {
    while Instant::now() < deadline {
        match poll() {
            Ok(Some(boot)) if Instant::now() < deadline => return Ok(boot),
            Ok(Some(_)) => break,
            Ok(None) | Err(OFFLINE | TAILSCALE | SESSION_CHANGED) => (),
            Err(e) => return Err(e),
        }
        std::thread::sleep(POLL.min(deadline.saturating_duration_since(Instant::now())));
    }
    Err(TIMEOUT)
}

#[cfg(test)]
mod tests;
