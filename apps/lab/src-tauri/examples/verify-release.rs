//! Offline release gate. Never installs, executes, or changes an application.
#[path = "../src/release.rs"]
mod release;

use release::{pinned_key, Release, Result, MANIFEST, MAX_JSON, MAX_SIG, PACKAGE};
use std::{fs, io::Read, path::Path};

fn read(root: &Path, name: &str, limit: u64) -> Result<Vec<u8>> {
    let path = root.join(name);
    if !path
        .symlink_metadata()
        .is_ok_and(|m| m.is_file() && m.len() <= limit)
    {
        return Err("Unexpected or missing release asset");
    }
    let mut data = Vec::new();
    fs::File::open(path)
        .and_then(|f| f.take(limit + 1).read_to_end(&mut data))
        .map_err(|_| "Could not read release asset")?;
    Ok(data)
}

fn main() -> Result<()> {
    let args: Vec<_> = std::env::args().collect();
    let [_, directory, commit] = &args[..] else {
        return Err("Expected asset directory and approved commit");
    };
    let root = Path::new(directory);
    let key = pinned_key()?;
    let release = Release::read(
        &key,
        &read(root, MANIFEST, MAX_JSON)?,
        &read(root, "lab-macos.json.sig", MAX_SIG)?,
    )?;
    let signature = read(root, "VIOLETT-Lab.app.tar.gz.sig", MAX_SIG)?;
    if &release.commit != commit
        || release.version != env!("CARGO_PKG_VERSION")
        || release.agent_protocol != 1
        || release.landscape != 1
        || release.notes != include_str!("../../RELEASE_NOTES.md").trim()
        || std::str::from_utf8(&signature).map(str::trim).ok()
            != Some(release.platforms.arm.signature.as_str())
    {
        return Err("Release assets differ from the reviewed source");
    }
    let data = read(root, PACKAGE, release.size)?;
    release.verify_package(&key, &data)?;
    let dir = tempfile::tempdir().map_err(|_| "Cannot stage verified release")?;
    release::require_universal(&release.stage(&data, &dir)?)?;
    println!(
        "Verified both signatures, notes, version, package and commit for Lab {}",
        release.version
    );
    Ok(())
}
