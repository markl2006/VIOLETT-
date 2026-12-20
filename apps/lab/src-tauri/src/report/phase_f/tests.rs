use super::*;
use crate::archive::Archive;
use std::{path::Path, process::Command};

#[test]
fn scored_frames_are_closed() {
    let mut e:Event=serde_json::from_value(json!({
        "seq":2,"kind":"task_started","utc":"2026-01-01T00:00:00Z",
        "data":{"task":"memory-1-01","family":"memory","arm":"F","repeat":1,"total":47,"restricted":true,"scored":true}
    })).unwrap();
    assert!(event_allowed(&e));
    e.data["extra"] = json!("unrequested");
    assert!(!event_allowed(&e));
    e.data.as_object_mut().unwrap().remove("extra");
    e.data["task"] = json!("free-text");
    assert!(!event_allowed(&e));
}

#[test]
#[ignore = "requires the injected Python test environment at the repository root"]
fn reopen_phase_f_and_reject_tampering() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .canonicalize()
        .unwrap();
    for config in [
        "quick:all:0:all:practical:standard:trace",
        "ablation:all:2:memory:equal_budget:compact:summary",
        "capability:planning:1:strong:practical:compact:trace",
    ] {
        let output = Command::new(root.join(".venv/bin/python"))
            .current_dir(&root)
            .env("PYTHONPATH", "src:tests:.")
            .args(["-B", "apps/lab/src-tauri/tests/phase_f.py", config])
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        let mut remote: Remote = serde_json::from_slice(&output.stdout).unwrap();
        for (i, e) in remote.events.iter().enumerate() {
            assert!(
                e.valid(&remote.run, i as u32 + 1),
                "event {} at {}",
                e.kind,
                i
            );
        }
        let trials = remote.report["rows"].as_array().unwrap();
        let (_, trace) = method(&remote).expect("method and catalog");
        assert!(environment(&remote));
        let mut scored = remote.events.iter().filter(|e| e.data["scored"] == true);
        for item in trials {
            assert!(
                row(
                    item,
                    scored.next().unwrap(),
                    scored.next().unwrap(),
                    trials.len(),
                    &remote.report,
                    trace
                )
                .is_some(),
                "{} {}",
                item["task"],
                item["arm"]
            );
        }
        assert!(estimates::summary(&remote.report["summary"], trials));
        remote.validate().unwrap();
        for (key, bad) in [
            ("/manifest/dataset", json!("unknown")),
            ("/manifest/claims", json!(true)),
            ("/summary/aa_ok", json!(true)),
            ("/summary/by_arm/F/outcomes", json!(123456)),
            ("/rows/0/parameters", json!({})),
            ("/rows/0/elapsed_ns", json!(0)),
            ("/rows/0/modules", json!(["untrusted"])),
            ("/rows/0/missing", json!(true)),
            ("/rows/0/calls/0/input_tokens", json!(9000)),
            ("/rows/0/metrics/tool_calls", json!(88)),
        ] {
            let place = remote.report.pointer_mut(key).unwrap();
            let previous = std::mem::replace(place, bad);
            assert!(remote.validate().is_err(), "accepted {key}");
            *remote.report.pointer_mut(key).unwrap() = previous;
        }
        let tmp = tempfile::tempdir_in(std::env::temp_dir().canonicalize().unwrap()).unwrap();
        let mut archive = Archive::open(tmp.path()).unwrap();
        for (i, page) in remote.events.chunks(128).enumerate() {
            archive
                .record_page(&remote.run, (i * 128) as u32, page)
                .unwrap();
        }
        let id = archive
            .finish(remote.run.clone(), remote.report.clone())
            .unwrap()
            .unwrap();
        drop(archive);
        let archive = Archive::open(tmp.path()).unwrap();
        assert_eq!(
            json!(archive.list().unwrap())[0]["attempts"],
            remote.report["rows"].as_array().unwrap().len()
        );
        assert_eq!(json!(archive.load(&id).unwrap())["remote"], json!(remote));
    }
}
