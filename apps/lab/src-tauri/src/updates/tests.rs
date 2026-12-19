use super::*;
use crate::release::{parse_key, PACKAGE};
use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value};
use tauri::test::{mock_builder, mock_context, noop_assets};

// Signed by the pinned Tauri CLI with a discarded, disposable key. The
// executable entry contains only inert text. Never launch or install it.
fn vector() -> Value {
    serde_json::from_str(include_str!("../../tests/signed-release.json")).unwrap()
}

fn release() -> Release {
    let f = vector();
    Release::read(
        &parse_key(f["public"].as_str().unwrap()).unwrap(),
        f["manifest"].as_str().unwrap().as_bytes(),
        f["signature"].as_str().unwrap().as_bytes(),
    )
    .unwrap()
}

#[test]
fn verifies_tauri_cli_signatures_for_both_macs_and_stages_only_verified_bytes() {
    let f = vector();
    let public = f["public"].as_str().unwrap();
    let bytes = STANDARD.decode(f["archive"].as_str().unwrap()).unwrap();
    let release = release();
    let key = parse_key(public).unwrap();
    release.verify_package(&key, &bytes).unwrap();
    let tmp = tempfile::tempdir().unwrap();
    let staged = release.stage(&bytes, &tmp).unwrap();
    assert_eq!(
        std::fs::read(staged.join("Contents/MacOS/violett-lab")).unwrap(),
        b"INERT TEXT ONLY"
    );
    assert!(check_bundle(&staged, "9.0.0").is_err());
    assert!(crate::release::require_universal(&staged).is_err());
    let mut context = mock_context(noop_assets());
    context.config_mut().plugins.0.insert(
        "updater".into(),
        json!({"endpoints":[FEED],"pubkey":public,"requireSignedVersion":true}),
    );
    let app = mock_builder()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .build(context)
        .unwrap();
    for target in ["darwin-aarch64", "darwin-x86_64"] {
        let updater = app.updater_builder().target(target).build().unwrap();
        let mut data = serde_json::to_value(&release).unwrap();
        let update = updater.restore_update(data.clone()).unwrap().unwrap();
        assert_eq!(update.download_url.as_str(), release.platforms.arm.url);
        update.verify(&bytes).unwrap();
        assert!(update.verify(b"changed").is_err());
        data["version"] = json!("2.0.0");
        assert!(updater
            .restore_update(data)
            .unwrap()
            .unwrap()
            .verify(&bytes)
            .is_err());
    }
}

#[test]
fn refuses_tampering_wrong_signatures_and_untrusted_key_material() {
    let f = vector();
    let public = f["public"].as_str().unwrap();
    let key = parse_key(public).unwrap();
    let data = f["manifest"].as_str().unwrap();
    let signature = f["signature"].as_str().unwrap();
    let mut envelope = STANDARD.decode(signature).unwrap();
    envelope[0] = b'x';
    assert!(Release::read(&key, data.as_bytes(), STANDARD.encode(envelope).as_bytes()).is_err());
    let bytes = STANDARD.decode(f["archive"].as_str().unwrap()).unwrap();
    let mut r = release();
    assert!(Release::read(
        &key,
        data.replace("Fixture", "Other").as_bytes(),
        signature.as_bytes()
    )
    .is_err());
    assert!(Release::read(&key, data.as_bytes(), r.platforms.arm.signature.as_bytes()).is_err());
    assert!(Release::read(&key, data.as_bytes(), b"not a signature").is_err());
    assert!(parse_key("").is_err());
    assert!(parse_key("malformed").is_err());
    assert!(Release::read(&key, &vec![0; MAX_JSON as usize + 1], signature.as_bytes()).is_err());
    let mut altered = bytes.clone();
    altered[0] ^= 1;
    assert!(r.verify_package(&key, &altered).is_err());
    r.sha256 = hex::encode(Sha256::digest(&altered));
    assert!(r.verify_package(&key, &altered).is_err());
    let mut renamed = release();
    renamed.version = "2.3.4".into();
    assert!(renamed.verify_package(&key, &bytes).is_err());
}

#[test]
fn rejects_unsafe_remote_fields_even_after_authentication() {
    let valid = serde_json::to_value(release()).unwrap();
    let mut extra = valid.clone();
    extra["url"] = json!("https://invalid.example");
    assert!(serde_json::from_value::<Release>(extra).is_err());
    for (key, bad) in [
        ("size", json!(0)),
        ("size", json!(134217729)),
        ("sha256", json!("abc")),
        ("commit", json!("main")),
        ("agent_protocol", json!(0)),
        ("notes", json!("bad\u{202e}")),
        ("notes", json!("x".repeat(8193))),
        ("pub_date", json!("yesterday")),
        ("version", json!("1.2.4")),
    ] {
        let mut v = valid.clone();
        v[key] = bad;
        let r: Release = serde_json::from_value(v).unwrap();
        assert!(r.validate("1.2.3").is_err(), "{key}");
    }
    for url in [
        "https://evil.example",
        "https://github.com/markl2006/VIOLETT-/releases/download/lab-v0.2.0/VIOLETT-Lab.app.tar.gz",
    ] {
        let mut v = valid.clone();
        for arch in ["darwin-aarch64", "darwin-x86_64"] {
            v["platforms"][arch]["url"] = json!(url);
        }
        let r: Release = serde_json::from_value(v).unwrap();
        assert!(r.validate("1.2.3").is_err());
    }
    for v in ["1.0.0-beta", "2.0.0+1", "01.2.3", "v2.3.4", "main"] {
        assert!(stable(v).is_err());
    }
}

#[test]
fn offer_must_be_new_unchanged_unexpired_and_used_only_once() {
    let mut slot = None;
    let mut same = release();
    same.version = VERSION.into();
    assert!(offer(&mut slot, same, b"").unwrap().is_none());
    let mut old = release();
    old.version = "0.0.1".into();
    assert!(matches!(offer(&mut slot, old, b""), Err(OLDER)));
    assert!(slot.is_none());
    let first = offer(&mut slot, release(), b"preview").unwrap().unwrap();
    assert!(Ticket::consume(&mut slot, "untrusted").is_err());
    assert!(Ticket::consume(&mut slot, &first.token).is_err());
    let next = offer(&mut slot, release(), b"preview").unwrap().unwrap();
    assert_ne!(first.token, next.token);
    let mut ticket = Ticket::consume(&mut slot, &next.token).unwrap();
    assert!(ticket.matches(b"preview"));
    assert!(!ticket.matches(b"replacement"));
    assert!(Ticket::consume(&mut slot, &next.token).is_err());
    ticket.issued -= TTL;
    assert!(!ticket.matches(b"preview"));
    assert!(Ticket::consume(&mut Some(ticket), &next.token).is_err());
}

#[test]
fn restart_safety_budget_applies_only_to_actual_windows_reservations() {
    assert_eq!(check_lease(None), Ok(()));
    assert_eq!(check_lease(Some(Instant::now())), Ok(()));
    assert_eq!(
        check_lease(Some(Instant::now() - Duration::from_secs(20))),
        Err(LEASE_STALE)
    );
}

#[test]
fn limits_network_surface_and_protects_non_bundle_paths() {
    for url in [
        "http://github.com/markl2006/VIOLETT-/releases/download/v1",
        "https://github.com/another/repo/releases/download/test",
        "https://github.com:8888/markl2006/VIOLETT-/releases/download/test",
        "https://github.com@objects.githubusercontent.com/a",
        "https://release-assets.githubusercontent.com.example.org/a",
        "https://127.0.0.1/a",
    ] {
        assert!(!allowed_redirect(&Url::parse(url).unwrap()));
    }
    assert!(allowed_redirect(
        &Url::parse(&release().platforms.arm.url).unwrap()
    ));
    assert!(allowed_redirect(
        &Url::parse("https://release-assets.githubusercontent.com/example?sig=test").unwrap()
    ));
    assert!(limited(&b"five!"[..], 4).is_err());
    assert!(limited(&b""[..], 4).is_err());
    assert_eq!(limited(&b"data"[..], 4).unwrap(), b"data");
    let home = Path::new("/Users/test");
    for path in [
        "/tmp/target/debug/violett-lab",
        "/Volumes/Disk/Lab.app/Contents/MacOS/violett-lab",
        "/Applications/source/Contents/MacOS/violett-lab",
        "/Applications/Old Lab.app/Contents/MacOS/violett-lab",
    ] {
        assert!(app_path(Path::new(path), home).is_err());
    }
    assert!(app_path(
        Path::new("/Users/test/Applications/VIOLETT Lab.app/Contents/MacOS/violett-lab"),
        home
    )
    .is_ok());
    assert_eq!(PACKAGE, "VIOLETT-Lab.app.tar.gz");
}

#[test]
fn only_native_update_commands_available_and_identity_unchanged() {
    let config: Value = serde_json::from_str(include_str!("../../tauri.conf.json")).unwrap();
    assert_eq!(config["identifier"], "com.violett.lab");
    assert_eq!(config["version"], VERSION);
    let plugin = &config["plugins"]["updater"];
    assert_eq!(plugin["requireSignedVersion"], true);
    assert_eq!(plugin["allowDowngrades"], false);
    assert_eq!(plugin["endpoints"], json!([FEED]));
    assert_ne!(plugin["pubkey"], vector()["public"]);
    assert_eq!(
        active_key().is_ok(),
        if PRIVATE {
            !private::PIN.trim().is_empty()
        } else {
            !plugin["pubkey"].as_str().unwrap().is_empty()
        }
    );
    let grants = &config["app"]["security"]["capabilities"][0]["permissions"];
    assert!(grants
        .as_array()
        .unwrap()
        .contains(&json!("allow-lab-updates")));
    assert!(!grants.to_string().contains("updater:"));
    assert!(!config["app"]["security"]["csp"]
        .to_string()
        .contains("github"));
}

#[test]
fn never_replace_during_writes_or_pending_agent_work() {
    let slot = PENDING.lock().unwrap();
    assert!(agent_update(|| panic!("concurrent approval")).is_err());
    drop(slot);
    agent_update(|| {
        assert!(PENDING.try_lock().is_err());
        assert!(AGENT.try_lock().is_err());
        Ok(())
    })
    .unwrap();
    pending_run(true);
    assert!(replacement_guard().is_err());
    pending_run(false);
    let guard = replacement_guard().unwrap();
    assert!(replacing());
    assert!(foreground(|| Ok(())).is_err());
    drop(guard);
    assert!(!replacing());
    foreground(|| {
        assert!(WORK.try_write().is_err());
        Ok(())
    })
    .unwrap();
}

#[test]
fn one_consent_and_confirmed_windows_health_gate_mac_activation() {
    use std::cell::RefCell;
    let calls = RefCell::new(Vec::new());
    let result = sequence(
        false,
        || panic!("cancelled windows"),
        || panic!("cancelled mac"),
    );
    assert_eq!(result, Ok(Outcome::Cancelled));
    for failure in [
        "offline",
        "mismatch",
        "rollback",
        "interrupted",
        "auth",
        "busy",
    ] {
        assert_eq!(
            sequence(true, || Err(failure), || panic!("Windows failed")),
            Err(failure)
        );
    }
    assert_eq!(
        sequence(
            true,
            || {
                calls.borrow_mut().push("verified Windows");
                Ok(())
            },
            || {
                calls.borrow_mut().push("activate Mac");
                Ok(Outcome::Restart)
            }
        ),
        Ok(Outcome::Restart)
    );
    assert_eq!(*calls.borrow(), vec!["verified Windows", "activate Mac"]);
}
