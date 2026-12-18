//! The renderer selects one offer ID. All other request data comes from
//! authenticated health, the local archive and the running Mac binary.
use super::{
    credential, Archive, Health, Link, Result, INVALID, KEYCHAIN, LIMIT, OFFLINE, PAIRING, UNPAIRED,
};
use crate::protocol::{
    hex_id,
    supervisor::{Handshake, Offer, Phase},
};
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    sync::Mutex,
    time::{Duration, Instant},
};

pub(super) const CHANGED: &str =
    "Check for a current, compatible Windows agent offer and try again.";
const UNSYNCED: &str = "Wait for the Windows run to finish and sync before updating.";
const CANCELLED: &str = "Windows agent update cancelled.";
const NO_VOTE: &str =
    "Windows trial lacks a matching approval. Waiting for the supervisor to recover.";

// Ordinary polls may vote only for a standalone update this process approved.
// A failed combined plan or an app restart must leave rollback to Windows.
static STANDALONE: Mutex<Option<TrialVote>> = Mutex::new(None);

struct TrialVote {
    pairing: [u8; 32],
    issued: Instant,
    approved: Health,
    boot: Option<String>,
}

fn check_vote(grant: &mut Option<TrialVote>, pairing: [u8; 32], h: &Health) -> Result<()> {
    let Some(s) = &h.supervisor else {
        return Ok(());
    };
    if s.phase != Phase::Verifying {
        if s.phase != Phase::Installing && grant.as_ref().is_some_and(|g| g.pairing == pairing) {
            *grant = None;
        }
        return Ok(());
    }
    let vote = grant.as_mut().ok_or(NO_VOTE)?;
    let old = vote.approved.supervisor.as_ref().ok_or(NO_VOTE)?;
    let offer = old.offer.as_ref().ok_or(NO_VOTE)?;
    if vote.pairing != pairing
        || vote.issued.elapsed() >= Duration::from_secs(600)
        || s.reason.is_some()
        || s.challenge == old.challenge
        || vote.boot.as_ref().is_some_and(|boot| boot != &s.challenge)
        || s.supervisor_version != old.supervisor_version
        || s.version != offer.version
        || h.commit != offer.commit
        || h.model != vote.approved.model
        || h.digest != vote.approved.digest
        || h.latest != vote.approved.latest
    {
        return Err(NO_VOTE);
    }
    vote.boot = Some(s.challenge.clone());
    Ok(())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Approved {
    v: u8,
    id: String,
}

pub(super) fn synced(health: &Health, archive: &Archive) -> Result<()> {
    if let Some(run) = &health.latest {
        if !run.terminal() || archive.receipt(&run.id)?.is_none() {
            return Err(UNSYNCED);
        }
    }
    Ok(())
}

fn eligible<'a>(health: &'a Health, archive: &Archive, id: &str) -> Result<&'a Offer> {
    let offer = health.compatible_offer(id).ok_or(CHANGED)?;
    synced(health, archive)?;
    Ok(offer)
}

impl Link {
    fn pairing(&self) -> Result<[u8; 32]> {
        let token = self.token.as_ref().ok_or(UNPAIRED)?;
        Ok(Sha256::new()
            .chain_update(&self.origin)
            .chain_update(token)
            .finalize()
            .into())
    }

    pub(super) fn health(&self) -> Result<Health> {
        self.checked_health(|h| {
            let mut grant = STANDALONE.lock().map_err(|_| NO_VOTE)?;
            check_vote(&mut grant, self.pairing()?, h)
        })
    }

    // During a supervised trial, a matching handshake is an activation vote.
    // Check the approved target and the local receipt before sending one.
    pub(super) fn checked_health(
        &self,
        check: impl FnOnce(&Health) -> Result<()>,
    ) -> Result<Health> {
        let health: Health = self.request("/health", None, LIMIT)?;
        if !health.valid() {
            return Err(INVALID);
        }
        check(&health)?;
        if let Some(expected) = health.handshake() {
            if self.token.is_none() {
                return Err(UNPAIRED);
            }
            let echo: Handshake = self.request("/handshake", Some(json!(expected)), 1024)?;
            if echo != expected {
                return Err(INVALID);
            }
        }
        Ok(health)
    }

    pub(super) fn approve(
        &self,
        archive: &Archive,
        id: &str,
        confirm: impl FnOnce(&Offer) -> bool,
        mark_pending: impl FnOnce(),
    ) -> Result<()> {
        let before = self.health()?;
        let offer = eligible(&before, archive, id)?;
        if !confirm(offer) {
            return Err(CANCELLED);
        }
        // The dialog can stay open across a child restart, a changed release
        // or a newly submitted job. Never transfer consent to that new state.
        let after = self.health()?;
        if eligible(&after, archive, id)? != offer
            || before.supervisor != after.supervisor
            || before.commit != after.commit
            || before.model != after.model
            || before.digest != after.digest
            || before.latest != after.latest
        {
            return Err(CHANGED);
        }
        // A lost acknowledgement is ambiguous. Wait for the next validated
        // health instead of retrying this operation or restarting the Mac.
        mark_pending();
        let result = self.authorize(&after, id);
        // A lost reply can still mean acceptance. Permit observing only this
        // exact target and one new boot, without replaying the approval.
        if matches!(result, Ok(()) | Err(OFFLINE)) {
            *STANDALONE.lock().map_err(|_| NO_VOTE)? = Some(TrialVote {
                pairing: self.pairing()?,
                issued: Instant::now(),
                approved: after,
                boot: None,
            });
        }
        result
    }

    pub(super) fn authorize(&self, health: &Health, id: &str) -> Result<()> {
        *STANDALONE.lock().map_err(|_| NO_VOTE)? = None;
        let mut body = json!(health.handshake().ok_or(CHANGED)?);
        body["id"] = json!(id);
        body["latest"] = json!(health.latest.as_ref().map(|run| &run.id));
        let ack: Approved = self.request("/updates/approve", Some(body), 1024)?;
        if ack.v != 1 || ack.id != id {
            return Err(INVALID);
        }
        Ok(())
    }
}

pub fn approve_agent_update(archive: &Archive, id: &str) -> Result<()> {
    if !hex_id(id, 64) {
        return Err(CHANGED);
    }
    let _pairing = PAIRING.try_lock().map_err(|_| KEYCHAIN)?;
    let credential = credential()?.ok_or(UNPAIRED)?;
    let name = credential.name.clone();
    Link::from_keychain(credential)?.approve(
        archive,
        id,
        |offer| {
            let confirm = "Update Windows Agent";
            let choice = rfd::MessageDialog::new()
                .set_title(format!("Update Windows agent to {}?", offer.version))
                .set_description(format!(
                    "{name}\nCommit {}\nSigner {}\n\nWindows will verify the release and restart its agent. The Mac app will stay open.",
                    offer.commit, offer.signer
                ))
                .set_buttons(rfd::MessageButtons::OkCancelCustom(confirm.into(), "Cancel".into()))
                .show();
            choice == rfd::MessageDialogResult::Custom(confirm.into())
        },
        || crate::updates::pending_run(true),
    )
}

#[cfg(test)]
mod tests;
