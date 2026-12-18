use super::*;
use serde_json::json;

fn record() -> serde_json::Value {
    let assets = [MANIFEST, PACKAGE, "lab-private.json.sig", "VIOLETT-Lab-source.tar.gz.sig"].map(|name|json!({
        "name":name,"state":"uploaded",
        "browser_download_url":format!("https://github.com/markl2006/VIOLETT-/releases/download/lab-private-v1.2.3/{name}")
    }));
    json!({"tag_name":"lab-private-v1.2.3","immutable":true,"draft":false,"prerelease":false,
        "target_commitish":"a".repeat(40),"assets":assets,"published_at":"2026-01-01T00:00:00Z"})
}

#[test]
fn private_discovery_only_selects_immutable_exact_channel_assets() {
    let item = record();
    let mut public = item.clone();
    public["tag_name"] = json!("lab-v9.9.9");
    let raw = serde_json::to_vec(&[&public, &item]).unwrap();
    assert_eq!(select(&raw).unwrap().version, "1.2.3");
    for (key, bad) in [
        ("immutable", json!(false)),
        ("prerelease", json!(true)),
        ("draft", json!(true)),
        ("tag_name", json!("lab-private-v1.0.0-alpha")),
        ("tag_name", json!("refs/pull/5/head")),
    ] {
        let mut modified = item.clone();
        modified[key] = bad;
        assert!(select(&serde_json::to_vec(&[modified]).unwrap()).is_err());
    }
    let mut bad = item.clone();
    bad["assets"][0]["browser_download_url"] = json!("https://example.org/asset");
    assert!(select(&serde_json::to_vec(&[bad]).unwrap()).is_err());
    assert!(select(&serde_json::to_vec(&[&item, &item]).unwrap()).is_err());
}

#[test]
fn only_closed_source_layout_is_allowed() {
    for name in REQUIRED {
        assert!(allowed(name));
    }
    assert!(allowed("apps/lab/dist/assets/index-a2.css"));
    assert!(allowed("apps/lab/src-tauri/src/updates/tests.rs"));
    for name in [
        "apps/lab/src-tauri/../../config",
        "apps/lab/src-tauri/.cargo/config.toml",
        "apps/lab/dist/assets/a/../b.js",
        "apps/lab/dist/assets/evil.sh",
        "apps/lab/dist/assets/fake.node",
        "apps/lab/src-tauri/src/../../etc.rs",
        "apps/lab/src-tauri/src/script.py",
        "apps/lab/package.json",
        "apps/lab/src-tauri/target/release/violett-lab",
        "VIOLETT Lab.app/Contents/MacOS/violett-lab",
        "/apps/lab/src-tauri/src/main.rs",
        "apps/lab/src-tauri/src/a\\x.rs",
    ] {
        assert!(!allowed(name), "{name}");
    }
}

#[test]
fn unpack_checks_complete_stream_modes_links_and_case_aliases() {
    use flate2::{write::GzEncoder, Compression};
    use tar::{Builder, EntryType, Header};
    let pack = |extra: Option<(&str, EntryType, u32)>| {
        let mut tar = Builder::new(GzEncoder::new(Vec::new(), Compression::fast()));
        for (path, kind, mode) in REQUIRED
            .iter()
            .copied()
            .chain(["apps/lab/dist/assets/app.js"])
            .map(|name| (name, EntryType::Regular, 0o644))
            .chain(extra)
        {
            let mut header = Header::new_ustar();
            header.set_entry_type(kind);
            header.set_size(1);
            header.set_mode(mode);
            tar.append_data(&mut header, path, &b"a"[..]).unwrap();
        }
        tar.into_inner().unwrap().finish().unwrap()
    };
    let extract = |data: &[u8]| unpack(data, &tempfile::tempdir().unwrap()).is_ok();
    let data = pack(None);
    assert!(extract(&data));
    assert!(!extract(&data[..data.len() - 1]));
    assert!(!extract(&[data.as_slice(), &data].concat()));
    for (path, kind, mode) in [
        ("apps/lab/dist/assets/APP.js", EntryType::Regular, 0o644),
        ("apps/lab/src-tauri/src/extra.rs", EntryType::Regular, 0o755),
        ("apps/lab/src-tauri/src/link.rs", EntryType::Symlink, 0o644),
        ("apps/lab/src-tauri/src/other.rs", EntryType::Link, 0o644),
        (
            "apps/lab/src-tauri/.cargo/config.toml",
            EntryType::Regular,
            0o644,
        ),
    ] {
        assert!(!extract(&pack(Some((path, kind, mode)))));
    }
}

#[test]
fn trust_or_dependency_drift_requires_manual_bootstrap() {
    let local = Path::new(env!("CARGO_MANIFEST_DIR"));
    let version = env!("CARGO_PKG_VERSION");
    let tmp = tempfile::tempdir().unwrap();
    fs::create_dir(tmp.path().join("permissions")).unwrap();
    let mut paths = vec![
        "Cargo.toml",
        "Cargo.lock",
        "tauri.conf.json",
        "private-updater.pub",
        "build.rs",
    ];
    paths.extend([
        "permissions/github.toml",
        "permissions/agent.toml",
        "permissions/history.toml",
        "permissions/updates.toml",
        "permissions/references.toml",
    ]);
    for path in &paths {
        fs::copy(local.join(path), tmp.path().join(path)).unwrap();
    }
    policy(tmp.path(), version).unwrap();
    for path in paths {
        fs::write(tmp.path().join(path), b"changed").unwrap();
        assert!(policy(tmp.path(), version).is_err(), "{path}");
        fs::copy(local.join(path), tmp.path().join(path)).unwrap();
    }
    // The next reviewed app version can change without trusting a new lockfile.
    let future = "99.88.77";
    for path in ["Cargo.toml", "Cargo.lock"] {
        let file = tmp.path().join(path);
        let text = fs::read_to_string(&file).unwrap();
        fs::write(
            file,
            text.replacen(
                &format!("name = \"violett-lab\"\nversion = \"{version}\""),
                &format!("name = \"violett-lab\"\nversion = \"{future}\""),
                1,
            ),
        )
        .unwrap();
    }
    let config = tmp.path().join("tauri.conf.json");
    let mut value: serde_json::Value = serde_json::from_slice(&fs::read(&config).unwrap()).unwrap();
    value["version"] = json!(future);
    fs::write(config, serde_json::to_vec(&value).unwrap()).unwrap();
    policy(tmp.path(), future).unwrap();
    assert!(policy(tmp.path(), version).is_err());
    fs::write(tmp.path().join("permissions/extra.toml"), b"").unwrap();
    assert!(policy(tmp.path(), future).is_err());
}

#[test]
fn developer_id_signatures_cannot_authorize_private_source() {
    let signed: serde_json::Value =
        serde_json::from_str(include_str!("../../tests/signed-release.json")).unwrap();
    let key = parse_key(signed["public"].as_str().unwrap()).unwrap();
    let bytes = signed["manifest"].as_str().unwrap().as_bytes();
    let sig = signed["signature"].as_str().unwrap().as_bytes();
    assert!(Release::read(&key, bytes, sig).is_ok());
    assert!(read(&key, bytes, sig).is_err());
}
