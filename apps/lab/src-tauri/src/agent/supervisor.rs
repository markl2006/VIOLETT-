//! The renderer selects one offer ID. All other request data comes from
//! authenticated health, the local archive and the running Mac binary.
use super::{
    credential, Archive, Health, Link, Result, INVALID, KEYCHAIN, LIMIT, PAIRING, UNPAIRED,
};
use crate::protocol::{
    hex_id,
    supervisor::{Handshake, Offer},
};
use serde::Deserialize;
use serde_json::json;

const CHANGED: &str = "Check for a current, compatible Windows agent offer and try again.";
const UNSYNCED: &str = "Wait for the Windows run to finish and sync before updating.";
const CANCELLED: &str = "Windows agent update cancelled.";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Approved {
    v: u8,
    id: String,
}

fn eligible<'a>(health: &'a Health, archive: &Archive, id: &str) -> Result<&'a Offer> {
    let offer = health.compatible_offer(id).ok_or(CHANGED)?;
    if let Some(run) = &health.latest {
        if !run.terminal() || archive.receipt(&run.id)?.is_none() {
            return Err(UNSYNCED);
        }
    }
    Ok(offer)
}

impl Link {
    pub(super) fn health(&self) -> Result<Health> {
        let health: Health = self.request("/health", None, LIMIT)?;
        if !health.valid() {
            return Err(INVALID);
        }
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
        let proof = after.handshake().ok_or(CHANGED)?;
        if eligible(&after, archive, id)? != offer
            || before.handshake().as_ref() != Some(&proof)
            || before.latest != after.latest
        {
            return Err(CHANGED);
        }
        let mut body = json!(proof);
        body["id"] = json!(id);
        body["latest"] = json!(after.latest.as_ref().map(|run| &run.id));
        // A lost acknowledgement is ambiguous. Wait for the next validated
        // health instead of retrying this operation or restarting the Mac.
        mark_pending();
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
