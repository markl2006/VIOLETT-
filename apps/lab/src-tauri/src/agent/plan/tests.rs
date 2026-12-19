use super::*;
use serde_json::{json, Value};
use std::cell::Cell;

fn message() -> Value {
    json!({
        "v":1,"platform":"Windows","python":"3.11","commit":"c".repeat(40),
        "model":"qwen3.5:9b","digest":"e".repeat(64),"contexts":[8192],
        "suites":["compatibility","diagnostic","qualification","ifeval","mmlu_pro"],
        "landscape":{"v":1,"ready":false},"latest":null,
        "supervisor":{
            "version":"1.0.0","supervisor_version":"1.0.0","protocol":1,
            "challenge":"1".repeat(32),"phase":"available","reason":null,
            "offer":{"id":"a".repeat(64),"version":"1.1.0","commit":"d".repeat(40),
                "notes":"Paired release","min_mac":"0.4.0","protocol":1,"signer":"b".repeat(64)}
        }
    })
}

fn health(data: &Value) -> Health {
    let h: Health = serde_json::from_value(data.clone()).unwrap();
    assert!(h.valid());
    h
}

fn peer() -> Peer {
    Peer::from(&Credential {
        id: "node-1".into(),
        name: "lab.pc.ts.net".into(),
        token: "7".repeat(64),
    })
}

fn database() -> (tempfile::TempDir, Archive) {
    let dir = tempfile::tempdir_in(std::env::temp_dir().canonicalize().unwrap()).unwrap();
    let db = Archive::open(dir.path()).unwrap();
    (dir, db)
}

#[test]
fn mac_first_requires_a_specific_unsatisfied_minimum_and_never_approves_windows() {
    let (_dir, db) = database();
    let mut data = message();
    data["supervisor"]["phase"] = json!("incompatible");
    data["supervisor"]["reason"] = json!("mac_update_required");
    assert!(ready(&health(&data), &db, 1, 1).is_err());
    data["supervisor"]["offer"]["min_mac"] = json!("999.0.0");
    assert!(ready(&health(&data), &db, 1, 1).is_ok());
    assert!(UpdatePlan::capture(peer(), health(&data), Some(&"a".repeat(64)), 1, 1).is_err());
    data["supervisor"]["reason"] = json!("runtime_update_required");
    assert!(ready(&health(&data), &db, 1, 1).is_err());
    assert_eq!(note_preview("  Short  \n  summary  "), "Short summary");
    assert_eq!(
        note_preview(&"é".repeat(256)),
        format!("{}…", "é".repeat(200))
    );
}

fn stage(phase: &str) -> Value {
    let mut data = message();
    data["supervisor"]["offer"] = Value::Null;
    data["supervisor"]["phase"] = json!(phase);
    if matches!(phase, "verifying" | "idle") {
        data["supervisor"]["challenge"] = json!("2".repeat(32));
        data["supervisor"]["version"] = json!("1.1.0");
        data["commit"] = json!("d".repeat(40));
    }
    data
}

#[test]
fn compatibility_requires_negotiated_suites_and_exact_offered_release() {
    let (_dir, db) = database();
    let data = message();
    let capture = |v: &Value, id: Option<&str>| UpdatePlan::capture(peer(), health(v), id, 1, 1);
    let id = "a".repeat(64);
    assert!(ready(&health(&data), &db, 1, 1).is_ok());
    assert!(ready(&health(&data), &db, 2, 1).is_err());
    assert!(ready(&health(&data), &db, 1, 2).is_err());
    assert!(capture(&data, None).is_err());
    assert!(capture(&data, Some(&"f".repeat(64))).is_err());
    let plan = capture(&data, Some(&id)).unwrap();
    for label in [
        "lab.pc.ts.net",
        "1.0.0",
        "1.1.0",
        "Paired release",
        "Landscape v1",
        &"b".repeat(64),
        &"d".repeat(40),
    ] {
        assert!(plan.description().contains(label));
    }
    assert!(!plan.description().contains(&"1".repeat(32)));
    let mut future = data.clone();
    future["supervisor"]["offer"]["min_mac"] = json!("999.0.0");
    assert!(capture(&future, Some(&id)).is_err());
    let mut old = stage("idle");
    assert!(capture(&old, None).is_ok());
    assert!(capture(&old, Some(&id)).is_err());
    old["supervisor"]["version"] = json!("1.0.0");
    assert!(capture(&old, None).is_err());
    old.as_object_mut().unwrap().remove("supervisor");
    assert!(ready(&health(&old), &db, 1, 1).is_ok());
    assert!(capture(&old, None).is_err());
    old.as_object_mut().unwrap().remove("landscape");
    old["suites"] = json!(["compatibility", "diagnostic", "qualification"]);
    assert!(ready(&health(&old), &db, 1, 1).is_err());
}

#[test]
fn only_the_expected_restarted_child_can_transition_through_verification() {
    let (_dir, db) = database();
    let plan =
        UpdatePlan::capture(peer(), health(&message()), Some(&"a".repeat(64)), 1, 1).unwrap();
    let mut boot = None;
    let mut observe = |v: &Value| plan.trial(&db, &health(v), &mut boot);
    assert!(observe(&stage("installing")).is_ok());
    assert!(observe(&stage("idle")).is_err());
    assert_eq!(observe(&stage("rolled_back")), Err(ROLLBACK));
    assert!(observe(&stage("error")).is_err());
    for (path, wrong) in [
        ("/supervisor/challenge", json!("1".repeat(32))),
        ("/supervisor/version", json!("1.1.1")),
        ("/supervisor/supervisor_version", json!("2.0.0")),
        ("/commit", json!("f".repeat(40))),
        ("/model", json!("qwen3.5:9b-q4_K_M")),
        ("/digest", json!("f".repeat(64))),
    ] {
        let mut bad = stage("verifying");
        *bad.pointer_mut(path).unwrap() = wrong;
        assert!(observe(&bad).is_err(), "{path}");
    }
    assert!(observe(&stage("verifying")).is_ok());
    let mut different = stage("idle");
    different["supervisor"]["challenge"] = json!("3".repeat(32));
    assert!(observe(&different).is_err());
    assert!(observe(&stage("installing")).is_err());
    let final_health = stage("idle");
    assert!(observe(&final_health).is_ok());
    let (device, version, commit) = plan.expected();
    let mut status = Status {
        device: device.clone(),
        health: health(&final_health),
        synced: false,
    };
    assert!(recovery_matches(&status, &device, &version, &commit));
    assert!(!recovery_matches(
        &status,
        "another.pc.ts.net",
        &version,
        &commit
    ));
    assert!(!recovery_matches(&status, &device, "1.2.0", &commit));
    assert!(!recovery_matches(
        &status,
        &device,
        &version,
        &"f".repeat(40)
    ));
    status.health = health(&stage("verifying"));
    assert!(!recovery_matches(&status, &device, &version, &commit));
    assert_eq!(
        poll_until(Instant::now(), || panic!("expired")),
        Err(TIMEOUT)
    );
    assert_eq!(
        poll_until(Instant::now() + WAIT, || Err(ROLLBACK)),
        Err(ROLLBACK)
    );
}

#[test]
#[ignore = "requires the Python test environment at the repository root"]
fn private_agent_contract_combined_restart() {
    let (_server, link) = crate::agent::tests::fixture(&["--trial"]);
    let (_dir, db) = database();
    let read = || link.checked_health(|h| ready(h, &db, 1, 1)).unwrap();
    let plan = UpdatePlan::capture(peer(), read(), Some(&"a".repeat(64)), 1, 1).unwrap();
    assert!(plan.final_health(&db, &link).is_err());
    let connect = || {
        Ok(Link {
            client: link.client.clone(),
            origin: link.origin.clone(),
            token: link.token.clone(),
        })
    };
    // Even an unchanged offer ID cannot transfer consent to revised notes.
    let mut stale = UpdatePlan::capture(peer(), read(), Some(&"a".repeat(64)), 1, 1).unwrap();
    stale.source.offer.as_mut().unwrap().notes = "Different approved notes".into();
    assert_eq!(
        stale.apply_via(&db, connect, |_| panic!("approval sent")),
        Err(DRIFT)
    );
    // The fixture drops the approval reply and requires four seconds of
    // authenticated handshakes on a new challenge before reporting idle.
    let pending = Cell::new(false);
    let started = Instant::now();
    let mut calls = 0;
    let reconnect = || {
        calls += 1;
        if calls == 2 {
            return Err(OFFLINE);
        }
        connect()
    };
    plan.apply_via(&db, reconnect, |v| {
        assert_ne!(pending.replace(v), v);
    })
    .unwrap();
    assert!(started.elapsed() >= Duration::from_secs(4) && !pending.get());
    assert!(plan
        .apply_via(&db, || panic!("replayed"), |_| panic!("replayed"))
        .is_err());
    let now = plan.final_health(&db, &link).unwrap();
    assert_eq!(now.commit, "d".repeat(40));
    let idle = UpdatePlan::capture(peer(), read(), None, 1, 1).unwrap();
    idle.apply_via(&db, connect, |v| assert!(!v)).unwrap();
    assert_eq!(plan.expected(), idle.expected());
    assert!(reserve(&link, &now, MAC).is_err());
    reserve(&link, &now, "99.0.0").unwrap();
    assert!(reserve(&link, &now, "99.0.0").is_err());
    let mut newer = json!(now.handshake().unwrap());
    newer["mac"] = json!("99.0.0");
    let ack: Value = link.request("/handshake", Some(newer), 1024).unwrap();
    assert_eq!(ack["mac"], "99.0.0");
    // A handshake from the requested target relinquishes the lease.
    reserve(&link, &read(), "99.0.1").unwrap();
}
