//! Optional, closed v1 extension. The child challenge stays inside native code.
use super::{hex_id, Health};
use crate::release::stable;
use serde::{Deserialize, Deserializer, Serialize};

const MAC: &str = env!("CARGO_PKG_VERSION");

#[derive(Serialize, Deserialize, PartialEq, Eq, Clone, Copy)]
#[serde(rename_all = "snake_case")]
pub enum Phase {
    Idle,
    Available,
    Installing,
    Verifying,
    RolledBack,
    Error,
    Disabled,
    Incompatible,
}

#[derive(Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Offer {
    pub id: String,
    pub version: String,
    pub commit: String,
    pub notes: String,
    pub min_mac: String,
    protocol: u8,
    pub signer: String,
}

#[derive(Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Supervisor {
    pub version: String,
    pub supervisor_version: String,
    protocol: u8,
    #[serde(skip_serializing)]
    pub challenge: String,
    pub phase: Phase,
    // Both keys are required on the wire even when their value is null.
    #[serde(deserialize_with = "Option::deserialize")]
    pub reason: Option<String>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub offer: Option<Offer>,
}

// Legacy health omits the extension. An explicit null is malformed.
pub(super) fn present<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Supervisor>, D::Error> {
    Supervisor::deserialize(d).map(Some)
}

fn reason_valid(value: &str) -> bool {
    value.len() <= 64
        && value.as_bytes().first().is_some_and(u8::is_ascii_lowercase)
        && value.split('_').all(|part| {
            !part.is_empty()
                && part
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        })
}

impl Supervisor {
    pub(super) fn valid(&self) -> bool {
        let Ok(current) = stable(&self.version) else {
            return false;
        };
        if self.protocol != 1
            || stable(&self.supervisor_version).is_err()
            || !hex_id(&self.challenge, 32)
            || !self.reason.as_deref().is_none_or(reason_valid)
        {
            return false;
        }
        let Some(offer) = &self.offer else {
            return !matches!(self.phase, Phase::Available | Phase::Incompatible);
        };
        offer.protocol == 1
            && matches!(self.phase, Phase::Available | Phase::Incompatible)
            && stable(&offer.version).is_ok_and(|v| v > current)
            && stable(&offer.min_mac).is_ok()
            && hex_id(&offer.id, 64)
            && hex_id(&offer.commit, 40)
            && hex_id(&offer.signer, 64)
            && !offer.notes.trim().is_empty()
            && offer.notes.len() <= 2048
            && !offer.notes.chars().any(|c| {
                (c.is_control() && !matches!(c, '\n' | '\t'))
                    || matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
            })
    }
}

// The acknowledgement echoes the complete request plus its own wire version.
#[derive(Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Handshake {
    #[serde(skip_serializing)]
    v: u8,
    challenge: String,
    version: String,
    commit: String,
    protocol: u8,
    mac: String,
}

impl Health {
    pub fn handshake(&self) -> Option<Handshake> {
        let s = self.supervisor.as_ref()?;
        Some(Handshake {
            v: 1,
            challenge: s.challenge.clone(),
            version: s.version.clone(),
            commit: self.commit.clone(),
            protocol: s.protocol,
            mac: MAC.into(),
        })
    }

    pub fn updating(&self) -> bool {
        self.supervisor
            .as_ref()
            .is_some_and(|s| matches!(s.phase, Phase::Installing | Phase::Verifying))
    }

    pub fn compatible_offer(&self, id: &str) -> Option<&Offer> {
        let s = self.supervisor.as_ref()?;
        let offer = s.offer.as_ref()?;
        (s.phase == Phase::Available
            && offer.id == id
            && stable(MAC).ok()? >= stable(&offer.min_mac).ok()?)
        .then_some(offer)
    }
}
