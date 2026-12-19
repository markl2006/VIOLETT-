//! Offline private release verification. Optional local build into a NEW output
//! directory only. Never installs, launches or replaces an application.
#![allow(dead_code)] // shared desktop policy also has Developer ID and network paths
#[path = "../src/local_build.rs"]
mod local_build;
#[path = "../src/private.rs"]
mod private;
#[path = "../src/release.rs"]
mod release;

use release::{Result, MAX_JSON, MAX_SIG};
use std::{fs, io::Read, path::Path};
use tauri::test::{mock_builder, mock_context, noop_assets};
use tauri_plugin_updater::UpdaterExt;

fn main() -> Result<()> {
    if !cfg!(feature = "private-updates") {
        return Err("Enable the private-updates feature.");
    }
    let args: Vec<_> = std::env::args().collect();
    let [_, directory, commit, flags @ ..] = &args[..] else {
        return Err("Expected asset directory, approved SHA and optional --build-local");
    };
    let build = match flags {
        [] => false,
        [flag] if flag == "--build-local" => true,
        _ => return Err("Unexpected build options"),
    };
    let root = Path::new(directory);
    let read = |name: &str, limit: u64| -> Result<Vec<u8>> {
        let path = root.join(name);
        if !path
            .symlink_metadata()
            .is_ok_and(|m| m.is_file() && m.len() <= limit)
        {
            return Err("Invalid release asset");
        }
        let mut data = Vec::new();
        fs::File::open(path)
            .and_then(|f| f.take(limit + 1).read_to_end(&mut data))
            .map_err(|_| "Cannot read release asset")?;
        Ok(data)
    };
    let key = private::key()?;
    let manifest = private::read(
        &key,
        &read(private::MANIFEST, MAX_JSON)?,
        &read("lab-private.json.sig", MAX_SIG)?,
    )?;
    if manifest.version != env!("CARGO_PKG_VERSION")
        || &manifest.commit != commit
        || manifest.notes
            != include_str!("../../RELEASE_NOTES.md")
                .replace("\r\n", "\n")
                .trim()
        || std::str::from_utf8(&read("VIOLETT-Lab-source.tar.gz.sig", MAX_SIG)?)
            .map(str::trim)
            .ok()
            != Some(manifest.platforms.arm.signature.as_str())
    {
        return Err("Private metadata differs from the reviewed release");
    }
    let data = read(private::PACKAGE, manifest.size)?;
    manifest.verify_named(&key, &data, private::PACKAGE)?;
    // A windowless runtime hosts the real Tauri updater. No substituted key,
    // custom comparator or network operation. Verify both Darwin target entries.
    let mut context = mock_context(noop_assets());
    context.config_mut().plugins.0.insert(
        "updater".into(),
        serde_json::json!({
            "pubkey":private::PIN.trim(),"requireSignedVersion":true,"allowDowngrades":false,
            "endpoints":[private::INDEX]
        }),
    );
    let app = mock_builder()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .build(context)
        .map_err(|_| "Cannot initialize Tauri verifier")?;
    for arch in ["darwin-aarch64", "darwin-x86_64"] {
        let updater = app
            .updater_builder()
            .target(arch)
            .build()
            .map_err(|_| "Cannot initialize updater")?;
        let update = updater
            .restore_update(serde_json::json!(manifest))
            .map_err(|_| "Invalid Tauri update")?
            .ok_or("Missing Tauri update")?;
        update
            .verify(&data)
            .map_err(|_| "Tauri signature check failed")?;
    }
    let workspace = tempfile::tempdir().map_err(|_| "Cannot create source staging area")?;
    let source = private::unpack(&data, &workspace)?;
    private::policy(&source, &manifest.version)?;
    println!(
        "Verified private Mac release {} at {commit}",
        manifest.version
    );
    if build {
        let output = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join(format!("private-{}", manifest.version));
        fs::create_dir(&output).map_err(|_| "Cannot create build output. Use a clean checkout.")?;
        let app = local_build::build(
            &source,
            &manifest.version,
            &std::env::home_dir().ok_or("Missing home")?,
            &output,
        )?;
        println!("Verified local application at {}", app.display());
    }
    Ok(())
}
