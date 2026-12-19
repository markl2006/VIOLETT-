use super::*;
use crate::agent::Status;
use serde_json::Value;

fn message() -> Value {
    json!({
        "v":1,"platform":"Windows","python":"3.11","commit":"c".repeat(40),
        "model":"qwen3.5:9b","digest":"d".repeat(64),"contexts":[8192],
        "suites":["compatibility","diagnostic","qualification"],"latest":null,
        "supervisor":{
            "version":"1.0.0","supervisor_version":"1.0.0","protocol":1,
            "challenge":"1".repeat(32),"phase":"available","reason":null,
            "offer":{"id":"a".repeat(64),"version":"1.1.0","commit":"d".repeat(40),
                "notes":"Test release","min_mac":"0.3.0","protocol":1,"signer":"b".repeat(64)}
        }
    })
}

fn parse(v: &Value) -> Health {
    let result: Health = serde_json::from_value(v.clone()).unwrap();
    assert!(result.valid());
    result
}

#[test]
fn background_polls_never_activate_an_unapproved_or_restarted_trial() {
    let mut data = message();
    data["supervisor"]["offer"] = Value::Null;
    data["supervisor"]["phase"] = json!("verifying");
    data["supervisor"]["version"] = json!("1.1.0");
    data["supervisor"]["challenge"] = json!("2".repeat(32));
    data["commit"] = json!("d".repeat(40));
    let h = parse(&data);
    let pairing = [3; 32];
    assert_eq!(check_vote(&mut None, pairing, &h), Err(NO_VOTE));
    let mut grant = Some(TrialVote {
        pairing,
        issued: Instant::now(),
        approved: parse(&message()),
        boot: None,
    });
    assert_eq!(check_vote(&mut grant, [4; 32], &h), Err(NO_VOTE));
    for (path, wrong) in [
        ("/supervisor/version", json!("1.2.0")),
        ("/supervisor/challenge", json!("1".repeat(32))),
        ("/commit", json!("c".repeat(40))),
        ("/digest", json!("a".repeat(64))),
    ] {
        let mut stale = data.clone();
        *stale.pointer_mut(path).unwrap() = wrong;
        assert_eq!(
            check_vote(&mut grant, pairing, &parse(&stale)),
            Err(NO_VOTE)
        );
    }
    check_vote(&mut grant, pairing, &h).unwrap();
    check_vote(&mut grant, pairing, &h).unwrap();
    data["supervisor"]["challenge"] = json!("3".repeat(32));
    assert_eq!(check_vote(&mut grant, pairing, &parse(&data)), Err(NO_VOTE));
    data["supervisor"]["phase"] = json!("rolled_back");
    check_vote(&mut grant, pairing, &parse(&data)).unwrap();
    assert!(grant.is_none());
}

#[test]
fn handshake_binds_the_running_child_and_never_reaches_the_renderer() {
    let mut data = message();
    let health = parse(&data);
    let proof = health.handshake().unwrap();
    let mut echo = json!(proof);
    assert_eq!(
        echo,
        json!({
            "challenge":"1".repeat(32),"version":"1.0.0","commit":"c".repeat(40),
            "protocol":1,"mac":env!("CARGO_PKG_VERSION")
        })
    );
    let accepted = |v| serde_json::from_value::<Handshake>(v).is_ok_and(|reply| reply == proof);
    assert!(!accepted(echo.clone()));
    echo["v"] = json!(1);
    assert!(accepted(echo.clone()));
    for key in [
        "challenge",
        "version",
        "commit",
        "mac",
        "unexpected",
        "protocol",
        "v",
    ] {
        let mut wrong = echo.clone();
        wrong[key] = if matches!(key, "protocol" | "v") {
            json!(2)
        } else {
            json!("changed")
        };
        assert!(!accepted(wrong));
    }
    let status = Status {
        health,
        device: "lab-pc".into(),
        synced: false,
    };
    assert!(!status.blocks_restart());
    assert!(json!(status)["supervisor"].get("challenge").is_none());
    data.as_object_mut().unwrap().remove("supervisor");
    let legacy = parse(&data);
    assert!(legacy.handshake().is_none() && json!(legacy).get("supervisor").is_none());
}

#[test]
fn reject_invalid_extensions_instead_of_silently_downgrading() {
    let invalid = |v| !serde_json::from_value::<Health>(v).is_ok_and(|h| h.valid());
    for (key, value) in [
        ("version", json!("1.0.0-beta")),
        ("protocol", json!(2)),
        ("supervisor_version", json!("1.0")),
        ("challenge", json!("A".repeat(32))),
        ("reason", json!("error message")),
        ("reason", json!("a".repeat(65))),
        ("phase", json!("unsupported")),
        ("phase", json!("installing")),
        ("offer", Value::Null),
        ("unexpected", json!(true)),
    ] {
        let mut data = message();
        data["supervisor"][key] = value;
        assert!(invalid(data), "{key}");
    }
    for (key, value) in [
        ("id", json!("a".repeat(63))),
        ("signer", json!("Z".repeat(64))),
        ("commit", json!("a".repeat(39))),
        ("version", json!("1.0.0")),
        ("version", json!("0.1.0")),
        ("min_mac", json!("0.3.0+dev")),
        ("notes", json!("é".repeat(1025))),
        ("notes", json!("\u{202e}hidden")),
        ("protocol", json!(2)),
        ("url", json!("unexpected")),
    ] {
        let mut data = message();
        data["supervisor"]["offer"][key] = value;
        assert!(invalid(data), "{key}");
    }
    let mut data = message();
    data["supervisor"].as_object_mut().unwrap().remove("reason");
    assert!(invalid(data.clone()));
    data["supervisor"] = Value::Null;
    assert!(invalid(data));
}

#[test]
fn approval_requires_matching_release_compatible_mac_and_synced_work() {
    let dir = tempfile::tempdir_in(std::env::temp_dir().canonicalize().unwrap()).unwrap();
    let db = Archive::open(dir.path()).unwrap();
    let mut data = message();
    let id = "a".repeat(64);
    assert!(eligible(&parse(&data), &db, &id).is_ok());
    assert!(eligible(&parse(&data), &db, &"b".repeat(64)).is_err());
    for status in ["running", "cancelling", "succeeded", "cancelled", "failed"] {
        data["latest"] = json!({
            "id":"a".repeat(32),"status":status,"commit":"c".repeat(40),
            "utc":"2026-12-18T08:00:00Z","last_seq":3,
            "settings":{"suite":"compatibility","model":"qwen3.5:9b","context":8192,
                "configuration":"baseline","repeats":1,"seed":313}
        });
        assert!(matches!(eligible(&parse(&data), &db, &id), Err(UNSYNCED)));
    }
    data["latest"] = Value::Null;
    data["supervisor"]["offer"]["min_mac"] = json!("999.0.0");
    assert!(eligible(&parse(&data), &db, &id).is_err());
    data["supervisor"]["phase"] = json!("incompatible");
    data["supervisor"]["reason"] = json!("mac_update_required");
    assert!(eligible(&parse(&data), &db, &id).is_err());
    data["supervisor"]["offer"] = Value::Null;
    for phase in [
        "idle",
        "installing",
        "verifying",
        "rolled_back",
        "disabled",
        "error",
    ] {
        data["supervisor"]["phase"] = json!(phase);
        let health = parse(&data);
        assert!(eligible(&health, &db, &id).is_err());
        let status = Status {
            health,
            device: "lab-pc".into(),
            synced: false,
        };
        assert_eq!(
            status.blocks_restart(),
            matches!(phase, "installing" | "verifying")
        );
    }
}
