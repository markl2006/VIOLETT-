//! Separate private-use channel. Tauri verifies the signed source archive.
//! Only locally built Mach-O code is eligible for installation.
use crate::release::{authenticate, parse_key, stable, Release, Result, MAX_JSON, MAX_SIG};
use flate2::bufread::GzDecoder;
use minisign_verify::PublicKey;
use serde::Deserialize;
use std::{
    collections::HashSet,
    fs::{self, OpenOptions},
    io::{self, Read},
    path::{Path, PathBuf},
};
use tempfile::TempDir;

pub const INDEX: &str = "https://api.github.com/repos/markl2006/VIOLETT-/releases?per_page=100";
pub const MANIFEST: &str = "lab-private.json";
pub const PACKAGE: &str = "VIOLETT-Lab-source.tar.gz";
pub const PIN: &str = include_str!("../private-updater.pub");
const PREFIX: &str = "lab-private-v";
const NATIVE: &str = "apps/lab/src-tauri/";
const INVALID: &str = "Invalid or unapproved private Mac release.";
const SOURCE: &str = "Unexpected private source archive. Keep the current installation.";
const CHANGE: &str = "This release changes the build environment or trust policy. A reviewed local setup is required.";
const LIMIT: u64 = 64 << 20;
const REQUIRED: &[&str] = &[
    "apps/lab/dist/index.html",
    "apps/lab/src-tauri/Cargo.toml",
    "apps/lab/src-tauri/Cargo.lock",
    "apps/lab/src-tauri/build.rs",
    "apps/lab/src-tauri/tauri.conf.json",
    "apps/lab/src-tauri/private-updater.pub",
    "apps/lab/src-tauri/src/main.rs",
    "apps/lab/src-tauri/icons/icon.icns",
    "apps/lab/src-tauri/icons/icon.png",
    "benchmarks/standardized/manifests.json",
];

pub fn key() -> Result<PublicKey> {
    let config: serde_json::Value =
        serde_json::from_str(include_str!("../tauri.conf.json")).map_err(|_| INVALID)?;
    let plugin = &config["plugins"]["updater"];
    if plugin["requireSignedVersion"] != true
        || plugin["allowDowngrades"] != false
        || plugin["pubkey"] == PIN.trim()
        || config["identifier"] != "com.violett.lab"
        || config["version"] != env!("CARGO_PKG_VERSION")
    {
        return Err("Configure a dedicated private Mac updater key before building Lab.");
    }
    parse_key(PIN.trim())
}

#[derive(Deserialize)]
struct Entry {
    tag_name: String,
    draft: bool,
    prerelease: bool,
    immutable: Option<bool>,
    target_commitish: String,
    published_at: Option<String>,
    assets: Vec<Asset>,
}

#[derive(Deserialize)]
struct Asset {
    name: String,
    state: String,
    browser_download_url: String,
}

pub struct Selected {
    pub url: String,
    pub version: String,
    pub commit: String,
}

// Release metadata is advisory. Construct every URL from the fixed repository
// and authenticate both assets even when GitHub says the release is immutable.
pub fn select(index: &[u8]) -> Result<Selected> {
    let entries: Vec<Entry> = serde_json::from_slice(index).map_err(|_| INVALID)?;
    let mut selected = None;
    let mut seen = HashSet::new();
    for entry in entries {
        let Some(number) = entry.tag_name.strip_prefix(PREFIX) else {
            continue;
        };
        if entry.draft || entry.prerelease {
            continue;
        }
        let v = stable(number)?;
        if !seen.insert(v.clone()) {
            return Err(INVALID);
        }
        if selected.as_ref().is_none_or(|(previous, _)| &v > previous) {
            selected = Some((v, entry));
        }
    }
    let (version, entry) = selected.ok_or("No published private Mac release was found.")?;
    let base = format!(
        "https://github.com/markl2006/VIOLETT-/releases/download/{}",
        entry.tag_name
    );
    if entry.immutable != Some(true)
        || entry.published_at.is_none()
        || entry.assets.len() != 4
        || [
            MANIFEST,
            PACKAGE,
            "lab-private.json.sig",
            "VIOLETT-Lab-source.tar.gz.sig",
        ]
        .iter()
        .any(|file| {
            !entry.assets.iter().any(|a| {
                &a.name == file
                    && a.state == "uploaded"
                    && a.browser_download_url == format!("{base}/{file}")
            })
        })
    {
        return Err(INVALID);
    }
    Ok(Selected {
        url: format!("{base}/{MANIFEST}"),
        version: version.to_string(),
        commit: entry.target_commitish,
    })
}

pub fn read(key: &PublicKey, data: &[u8], signature: &[u8]) -> Result<Release> {
    if data.len() as u64 > MAX_JSON || signature.len() as u64 > MAX_SIG {
        return Err(INVALID);
    }
    let version = authenticate(
        key,
        data,
        std::str::from_utf8(signature).map_err(|_| INVALID)?.trim(),
        MANIFEST,
    )?;
    let release: Release = serde_json::from_slice(data).map_err(|_| INVALID)?;
    release.validate_channel(&version, PREFIX, PACKAGE, 32 << 20)?;
    if release.agent_protocol != 1 || release.landscape != 1 {
        return Err(INVALID);
    }
    Ok(release)
}

fn allowed(path: &str) -> bool {
    if path.len() > 240
        || path.split('/').any(|part| {
            part.is_empty()
                || part.starts_with('.')
                || part.contains("..")
                || !part
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
        })
    {
        return false;
    }
    if REQUIRED.contains(&path) {
        return true;
    }
    if let Some(asset) = path.strip_prefix("apps/lab/dist/assets/") {
        return !asset.contains('/') && (asset.ends_with(".css") || asset.ends_with(".js"));
    }
    if let Some(native) = path.strip_prefix(NATIVE) {
        return native.starts_with("src/") && native.ends_with(".rs")
            || native
                .strip_prefix("permissions/")
                .is_some_and(|p| !p.contains('/') && p.ends_with(".toml"));
    }
    false
}

pub fn unpack(bytes: &[u8], directory: &TempDir) -> Result<PathBuf> {
    let mut tar = tar::Archive::new(GzDecoder::new(bytes).take(LIMIT + (2 << 20)));
    let mut remaining = LIMIT;
    let mut files = HashSet::new();
    for entry in tar.entries().map_err(|_| SOURCE)?.raw(true) {
        let mut file = entry.map_err(|_| SOURCE)?;
        let name = String::from_utf8(file.path_bytes().into_owned()).map_err(|_| SOURCE)?;
        if !file.header().entry_type().is_file()
            || file.header().mode().ok() != Some(0o644)
            || file.size() > 16 << 20
            || !allowed(&name)
            || files.len() >= 512
            || !files.insert(name.to_ascii_lowercase())
        {
            return Err(SOURCE);
        }
        remaining = remaining.checked_sub(file.size()).ok_or(SOURCE)?;
        let path = directory.path().join(name);
        fs::create_dir_all(path.parent().ok_or(SOURCE)?).map_err(|_| SOURCE)?;
        let mut output = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(path)
            .map_err(|_| SOURCE)?;
        if io::copy(&mut file, &mut output).map_err(|_| SOURCE)? != file.size() {
            return Err(SOURCE);
        }
    }
    // Complete gzip CRC verification and reject data hidden beyond the end marker.
    let mut tail = tar.into_inner();
    let mut block = [0; 8192];
    loop {
        let n = tail.read(&mut block).map_err(|_| SOURCE)?;
        if n == 0 {
            break;
        }
        if block[..n].iter().any(|b| *b != 0) {
            return Err(SOURCE);
        }
    }
    if tail.limit() == 0
        || !tail.get_ref().get_ref().is_empty()
        || REQUIRED.iter().any(|p| !directory.path().join(p).is_file())
        || !files
            .iter()
            .any(|f| f.starts_with("apps/lab/dist/assets/") && f.ends_with(".js"))
    {
        return Err(SOURCE);
    }
    Ok(directory.path().join(NATIVE))
}

// No dependency changes, new build scripts, Cargo configuration or IPC
// permissions enter this path. Such changes require another local bootstrap.
pub fn policy(root: &Path, version: &str) -> Result<()> {
    stable(version)?;
    let installed = env!("CARGO_PKG_VERSION");
    let text = |path: &str| fs::read_to_string(root.join(path)).map_err(|_| CHANGE);
    let old = format!("name = \"violett-lab\"\nversion = \"{installed}\"");
    let new = format!("name = \"violett-lab\"\nversion = \"{version}\"");
    for (name, local) in [
        ("Cargo.toml", include_str!("../Cargo.toml")),
        ("Cargo.lock", include_str!("../Cargo.lock")),
    ] {
        if !local.contains(&old) || text(name)? != local.replacen(&old, &new, 1) {
            return Err(CHANGE);
        }
    }
    let mut config: serde_json::Value =
        serde_json::from_str(include_str!("../tauri.conf.json")).map_err(|_| CHANGE)?;
    config["version"] = version.into();
    let incoming: serde_json::Value =
        serde_json::from_str(&text("tauri.conf.json")?).map_err(|_| CHANGE)?;
    let permissions = [
        ("agent", include_str!("../permissions/agent.toml")),
        ("history", include_str!("../permissions/history.toml")),
        ("github", include_str!("../permissions/github.toml")),
        ("references", include_str!("../permissions/references.toml")),
        ("updates", include_str!("../permissions/updates.toml")),
    ];
    if config != incoming
        || text("build.rs")? != include_str!("../build.rs")
        || text("private-updater.pub")?.trim() != PIN.trim()
        || fs::read_dir(root.join("permissions"))
            .map_err(|_| CHANGE)?
            .count()
            != permissions.len()
    {
        return Err(CHANGE);
    }
    for (permission, local) in permissions {
        if text(&format!("permissions/{permission}.toml"))? != local {
            return Err(CHANGE);
        }
    }
    Ok(())
}

#[cfg(test)]
#[path = "private/tests.rs"]
mod tests;
