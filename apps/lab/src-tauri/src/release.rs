//! One verification policy for the release job and the native updater.
//! Authenticate raw bytes before interpreting URLs, versions or release notes.
use base64::{engine::general_purpose::STANDARD, Engine};
use flate2::read::GzDecoder;
use minisign_verify::{PublicKey, Signature};
use semver::Version;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    collections::HashSet,
    io::Read,
    path::{Component, Path, PathBuf},
};
use time::{format_description::well_known::Rfc3339, OffsetDateTime};

pub type Result<T> = std::result::Result<T, &'static str>;
pub const FEED: &str =
    "https://github.com/markl2006/VIOLETT-/releases/latest/download/lab-macos.json";
pub const MANIFEST: &str = "lab-macos.json";
pub const PACKAGE: &str = "VIOLETT-Lab.app.tar.gz";
pub const MAX_JSON: u64 = 32 * 1024;
pub const MAX_SIG: u64 = 4096;
const MAX_PACKAGE: u64 = 128 * 1024 * 1024;
const MAX_EXPANDED: u64 = 512 * 1024 * 1024;
const APP: &str = "VIOLETT Lab.app";
const INVALID: &str = "Invalid Lab release metadata. Check for updates again later.";
const SIGNATURE: &str = "Release signature verification failed. Nothing was installed.";
const ARCHIVE: &str = "The verified download is not a valid VIOLETT Lab Mac bundle.";
const UNCONFIGURED: &str =
    "This build has no trusted release key. Install the first signed Mac release manually.";

#[derive(Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Platform {
    pub url: String,
    pub signature: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Platforms {
    #[serde(rename = "darwin-aarch64")]
    pub arm: Platform,
    #[serde(rename = "darwin-x86_64")]
    intel: Platform,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Release {
    pub version: String,
    pub notes: String,
    pub pub_date: String,
    pub commit: String,
    pub agent_protocol: u8,
    pub landscape: u8,
    pub sha256: String,
    pub size: u64,
    pub platforms: Platforms,
}

pub fn pinned_key() -> Result<PublicKey> {
    let config: serde_json::Value =
        serde_json::from_str(include_str!("../tauri.conf.json")).map_err(|_| UNCONFIGURED)?;
    let plugin = &config["plugins"]["updater"];
    if plugin["endpoints"] != serde_json::json!([FEED])
        || plugin["requireSignedVersion"] != true
        || plugin["allowDowngrades"] != false
        || config["identifier"] != "com.violett.lab"
        || config["version"] != env!("CARGO_PKG_VERSION")
    {
        return Err(UNCONFIGURED);
    }
    parse_key(plugin["pubkey"].as_str().ok_or(UNCONFIGURED)?)
}

fn decode(text: &str) -> Result<String> {
    let bytes = STANDARD.decode(text).map_err(|_| SIGNATURE)?;
    String::from_utf8(bytes).map_err(|_| SIGNATURE)
}

pub fn parse_key(key: &str) -> Result<PublicKey> {
    let decoded = decode(key).map_err(|_| UNCONFIGURED)?;
    PublicKey::decode(&decoded).map_err(|_| UNCONFIGURED)
}

pub(crate) fn authenticate(
    key: &PublicKey,
    data: &[u8],
    signature: &str,
    filename: &str,
) -> Result<String> {
    if signature.len() as u64 > MAX_SIG {
        return Err(SIGNATURE);
    }
    let decoded = decode(signature)?;
    // Minisign deliberately leaves the first comment unauthenticated.
    // Accept only the fixed envelope produced by the pinned Tauri CLI.
    if decoded.lines().count() != 4
        || decoded.lines().next() != Some("untrusted comment: signature from tauri secret key")
    {
        return Err(SIGNATURE);
    }
    let sig = Signature::decode(&decoded).map_err(|_| SIGNATURE)?;
    key.verify(data, &sig, false).map_err(|_| SIGNATURE)?;
    let field = |prefix: &str| {
        let mut values = sig
            .trusted_comment()
            .split('\t')
            .filter_map(|f| f.strip_prefix(prefix));
        let first = values.next().ok_or(SIGNATURE)?;
        if values.next().is_some() {
            return Err(SIGNATURE);
        }
        Ok(first.to_owned())
    };
    if field("file:")? != filename {
        return Err(SIGNATURE);
    }
    field("version:")
}

fn is_hex(text: &str, len: usize) -> bool {
    text.len() == len
        && text
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

pub fn stable(s: &str) -> Result<Version> {
    let v = Version::parse(s).map_err(|_| INVALID)?;
    if !v.pre.is_empty() || !v.build.is_empty() || v.to_string() != s {
        return Err(INVALID);
    }
    Ok(v)
}

impl Release {
    pub fn read(key: &PublicKey, data: &[u8], signature: &[u8]) -> Result<Self> {
        if data.len() as u64 > MAX_JSON || signature.len() as u64 > MAX_SIG {
            return Err(INVALID);
        }
        let sig = std::str::from_utf8(signature)
            .map_err(|_| SIGNATURE)?
            .trim();
        let signed = authenticate(key, data, sig, MANIFEST)?;
        let release: Self = serde_json::from_slice(data).map_err(|_| INVALID)?;
        release.validate(&signed)?;
        Ok(release)
    }

    pub fn validate(&self, signed: &str) -> Result<()> {
        self.validate_channel(signed, "lab-v", PACKAGE, MAX_PACKAGE)
    }

    pub(crate) fn validate_channel(
        &self,
        signed: &str,
        prefix: &str,
        package: &str,
        max_size: u64,
    ) -> Result<()> {
        let version = stable(&self.version)?;
        let url = format!(
            "https://github.com/markl2006/VIOLETT-/releases/download/{prefix}{version}/{package}"
        );
        if self.version != signed
            || self.platforms.arm != self.platforms.intel
            || self.platforms.arm.url != url
            || !is_hex(&self.sha256, 64)
            || !is_hex(&self.commit, 40)
            || !(1..=max_size).contains(&self.size)
            || self.agent_protocol == 0
            || self.landscape == 0
            || self.notes.trim().is_empty()
            || self.notes.len() > 8192
            || self.notes.chars().any(|c| {
                (c.is_control() && !matches!(c, '\n' | '\t'))
                    || matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
            })
            || self.pub_date.len() != 20
            || !self.pub_date.ends_with('Z')
            || OffsetDateTime::parse(&self.pub_date, &Rfc3339).is_err()
        {
            return Err(INVALID);
        }
        Signature::decode(&decode(&self.platforms.arm.signature)?).map_err(|_| SIGNATURE)?;
        Ok(())
    }

    pub fn verify_package(&self, key: &PublicKey, data: &[u8]) -> Result<()> {
        self.verify_named(key, data, PACKAGE)
    }

    pub(crate) fn verify_named(&self, key: &PublicKey, data: &[u8], package: &str) -> Result<()> {
        if data.len() as u64 != self.size
            || hex::encode(Sha256::digest(data)) != self.sha256
            || authenticate(key, data, &self.platforms.arm.signature, package)? != self.version
        {
            return Err(SIGNATURE);
        }
        Ok(())
    }

    // Inspect the same bytes that Tauri will install. No links, devices, other
    // roots or traversal. The caller owns a fresh private temporary directory.
    pub fn stage(&self, bytes: &[u8], directory: &tempfile::TempDir) -> Result<PathBuf> {
        let decoder = GzDecoder::new(bytes).take(MAX_EXPANDED + 1);
        let mut archive = tar::Archive::new(decoder);
        let mut seen = HashSet::new();
        let mut remaining = MAX_EXPANDED;
        for item in archive.entries().map_err(|_| ARCHIVE)? {
            let mut entry = item.map_err(|_| ARCHIVE)?;
            let kind = entry.header().entry_type();
            let path = entry.path().map_err(|_| ARCHIVE)?.into_owned();
            let mode = entry.header().mode().map_err(|_| ARCHIVE)?;
            remaining = remaining.checked_sub(entry.size()).ok_or(ARCHIVE)?;
            if !(kind.is_dir() || kind.is_file())
                || mode & 0o7000 != 0
                || !path.components().all(|c| matches!(c, Component::Normal(_)))
                || !(path.starts_with("VIOLETT Lab.app/Contents")
                    || (path == Path::new(APP) && kind.is_dir()))
                || seen.len() >= 4096
                || !seen.insert(path)
                || !entry.unpack_in(directory.path()).map_err(|_| ARCHIVE)?
            {
                return Err(ARCHIVE);
            }
        }
        if archive.into_inner().limit() == 0 {
            return Err(ARCHIVE);
        }
        let app = directory.path().join(APP);
        check_bundle(&app, &self.version)?;
        Ok(app)
    }
}

/// Both platform entries must be usable. Read the lipo header without
/// requiring Xcode on the destination. codesign separately validates slices.
pub fn require_universal(app: &Path) -> Result<()> {
    let mut file =
        std::fs::File::open(app.join("Contents/MacOS/violett-lab")).map_err(|_| ARCHIVE)?;
    let mut header = [0u8; 48]; // fat_header followed by two fat_arch records
    file.read_exact(&mut header).map_err(|_| ARCHIVE)?;
    let mut cpus = [&header[8..12], &header[28..32]];
    cpus.sort_unstable();
    if header[..8] != [0xca, 0xfe, 0xba, 0xbe, 0, 0, 0, 2] || cpus != [[1, 0, 0, 7], [1, 0, 0, 12]]
    {
        return Err("The update must support Intel and Apple silicon.");
    }
    Ok(())
}

pub fn check_bundle(app: &Path, version: &str) -> Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let contents = app.join("Contents");
    let info = contents.join("Info.plist");
    if info.metadata().map_err(|_| ARCHIVE)?.len() > 128 * 1024 {
        return Err(ARCHIVE);
    }
    let plist = plist::Value::from_file(info).map_err(|_| ARCHIVE)?;
    let dict = plist.as_dictionary().ok_or(ARCHIVE)?;
    for (field, expected) in [
        ("CFBundleIdentifier", "com.violett.lab"),
        ("CFBundleShortVersionString", version),
        ("CFBundleExecutable", "violett-lab"),
        ("CFBundlePackageType", "APPL"),
    ] {
        if dict.get(field).and_then(plist::Value::as_string) != Some(expected) {
            return Err(ARCHIVE);
        }
    }
    let binary = contents
        .join("MacOS/violett-lab")
        .symlink_metadata()
        .map_err(|_| ARCHIVE)?;
    if !binary.is_file() || binary.permissions().mode() & 0o100 == 0 {
        return Err(ARCHIVE);
    }
    Ok(())
}
