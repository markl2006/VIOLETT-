use super::*;
use crate::{archive::Metadata, protocol::Suite};
use std::io::{BufRead, BufReader};
use std::process::Child;

fn workdir() -> tempfile::TempDir {
    tempfile::tempdir_in(std::env::temp_dir().canonicalize().unwrap()).unwrap()
}

fn settings(suite: Suite) -> Settings {
    Settings {
        suite,
        model: "qwen3.5:9b-q4_K_M".into(),
        context: 8192,
        configuration: "baseline".into(),
        seed: 313,
        repeats: 1,
    }
}

#[test]
fn discovers_only_private_windows_peers() {
    let peer = json!({"ID":"n123","DNSName":"pc.my-tailnet.ts.net.","Online":true,
        "OS":"windows","TailscaleIPs":["fd00::1","100.80.1.1"]});
    let mut status = json!({"BackendState":"Running","Peer":{"k":peer}});
    let items = devices(&status).unwrap();
    assert_eq!(items[0].name, "pc.my-tailnet.ts.net");
    assert!(serde_json::to_value(&items).unwrap()[0]
        .get("addr")
        .is_none());
    for (key, bad) in [
        ("OS", json!("linux")),
        ("DNSName", json!("x@public.org/t.ts.net")),
        ("DNSName", json!("pc.local")),
        ("TailscaleIPs", json!(["127.0.0.1", "100.128.0.1"])),
    ] {
        status["Peer"]["k"] = peer.clone();
        status["Peer"]["k"][key] = bad;
        assert!(devices(&status).unwrap().is_empty());
    }
}

#[test]
fn rejects_private_malformed_and_misordered_events() {
    let dir = workdir();
    let db = Archive::open(dir.path()).unwrap();
    let mut run = Run {
        id: "a".repeat(32),
        status: "running".into(),
        settings: settings(Suite::Qualification),
        utc: "2026-01-02T01:02:03Z".into(),
        commit: "b".repeat(40),
        last_seq: 10,
        error: None,
    };
    let event = json!({"seq":1,"kind":"run_started","utc":run.utc,
        "data":{"suite":"qualification","commit":run.commit,"digest":"d".repeat(64)}});
    let append = |run: &Run, after, v: Value| {
        db.record_page(run, after, &[serde_json::from_value(v).unwrap()])
    };
    append(&run, 0, event.clone()).unwrap();
    append(&run, 0, event.clone()).unwrap();
    let mut changed = event.clone();
    changed["data"]["digest"] = json!("e".repeat(64));
    assert!(append(&run, 0, changed).is_err());
    for (key, val) in [
        ("seq", json!(4)),
        ("utc", json!("yesterday")),
        ("kind", json!("free_text")),
        ("data", json!({"nested":{"reasoning":"private"}})),
        ("data", json!({"text":"<think>hidden"})),
        ("data", json!({"x":9007199254740992_u64})),
        ("data", json!("wrong")),
    ] {
        let mut bad = event.clone();
        bad[key] = val;
        assert!(append(&run, 0, bad).is_err());
    }
    run.settings.configuration = "heldout".into();
    let restricted = json!({"seq":2,"kind":"response","utc":run.utc,"data":{
        "task":"decision","arm":"full","repeat":1,"response":"restricted"}});
    assert!(append(&run, 1, restricted).is_err());
}

#[test]
fn annotations_survive_duplicate_import_and_never_create_provenance() {
    let dir = workdir();
    let db = Archive::open(dir.path()).unwrap();
    let file = dir.path().join("report.json");
    std::fs::write(&file, include_bytes!("../../../fixtures/baseline-v11.json")).unwrap();
    let source = db.import(&file).unwrap();
    let mut fields = json!({"name":"Reliability","label":"manual","engine":"V1.1","category":"tools",
        "summary":"","hypothesis":"No extra calls","notes":"1"});
    db.save_metadata(&source.id, serde_json::from_value(fields.clone()).unwrap())
        .unwrap();
    fields["name"] = json!("a".repeat(161));
    assert!(db
        .save_metadata(
            &source.id,
            serde_json::from_value::<Metadata>(fields.clone()).unwrap()
        )
        .is_err());
    fields["commit"] = json!("c".repeat(40));
    assert!(serde_json::from_value::<Metadata>(fields).is_err());
    db.import(&file).unwrap();
    let list = serde_json::to_value(db.list().unwrap()).unwrap();
    assert_eq!(list[0]["metadata"]["name"], "Reliability");
    assert_eq!(list[0]["repeats"], 1);
    assert_eq!(list[0]["commit"], Value::Null);
    assert_eq!(
        serde_json::to_value(db.load(&source.id).unwrap()).unwrap(),
        serde_json::to_value(source).unwrap()
    );
}

fn verify_qualification_history(db: Archive, root: &Path, id: &str, loaded: &Value) {
    use crate::protocol::Remote;
    let remote = &loaded["remote"];
    let mut envelope: Remote = serde_json::from_value(remote.clone()).unwrap();
    let final_event = &mut envelope.events.last_mut().unwrap().data;
    assert_eq!(final_event["execution_status"], "completed");
    assert_eq!(
        final_event["outcomes"],
        json!({
            "scheduled":49, "captured":49, "runtime_successes":45,
            "runtime_failures":4, "evaluation_misses":4
        })
    );
    final_event["outcomes"]["runtime_successes"] = json!(49);
    assert!(envelope.validate().is_err());

    let metadata = json!({"name":"Baseline 49","label":"manual","engine":"V1.1",
        "category":"qualification","hypothesis":"","notes":"Review failures.\nKeep all 49.","summary":""});
    db.save_metadata(id, serde_json::from_value(metadata.clone()).unwrap())
        .unwrap();
    drop(db);
    let reopened = Archive::open(root).unwrap();
    let list = serde_json::to_value(reopened.list().unwrap()).unwrap();
    let entry = list
        .as_array()
        .unwrap()
        .iter()
        .find(|e| e["id"] == id)
        .unwrap();
    assert_eq!(entry["status"], "completed");
    assert_eq!(entry["metadata"], metadata);
    assert_eq!(entry["model"], remote["report"]["checks"]["model"]["tag"]);
    assert_eq!(
        entry["digest"],
        remote["report"]["checks"]["model"]["digest"]
    );
    assert_eq!(entry["commit"], remote["run"]["commit"]);
    assert_eq!(
        serde_json::to_value(reopened.load(id).unwrap()).unwrap(),
        *loaded
    );

    // Replay the original Phase B spelling into a separate empty archive.
    envelope.run.status = "failed".into();
    envelope.run.error = Some("benchmark_failed".into());
    envelope.events.last_mut().unwrap().data =
        json!({"status":"failed","error":"benchmark_failed"});
    envelope.validate().unwrap();
    assert!(envelope.legacy_completion());
    let original = serde_json::to_value(&envelope).unwrap();
    let old_dir = workdir();
    let mut old = Archive::open(old_dir.path()).unwrap();
    for chunk in envelope.events.chunks(128) {
        old.record_page(&envelope.run, chunk[0].seq - 1, chunk)
            .unwrap();
    }
    let local = old
        .finish(envelope.run.clone(), envelope.report.clone())
        .unwrap()
        .unwrap();
    drop(old);
    let old = Archive::open(old_dir.path()).unwrap();
    assert_eq!(
        serde_json::to_value(old.list().unwrap()).unwrap()[0]["status"],
        "completed"
    );
    assert_eq!(
        serde_json::to_value(old.load(&local).unwrap()).unwrap()["remote"],
        original
    );

    envelope.run.error = Some("worker_failed".into());
    assert!(!envelope.legacy_completion());
    envelope.run.error = Some("benchmark_failed".into());
    envelope.report["interruption"][0]["cancelled"] = json!(false);
    assert!(!envelope.legacy_completion());
    envelope.report["interruption"][0]["cancelled"] = json!(true);
    let event = envelope
        .events
        .iter_mut()
        .find(|e| e.kind == "task_completed" && e.data["scored"] == true)
        .unwrap();
    event.data["elapsed_ns"] = json!(1);
    assert!(!envelope.legacy_completion());
}

struct Fixture(Child);
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

// This test-only HTTP client and Python fixture cannot be selected in the app.
// No Tailscale reconfiguration, Keychain write, persistent report or live model.
#[test]
#[ignore = "requires the Python test environment at the repository root"]
fn private_agent_contract() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .canonicalize()
        .unwrap();
    let mut server = Fixture(
        Command::new(root.join(".venv/bin/python"))
            .current_dir(&root)
            .env("PYTHONPATH", "services/lab-agent:src:tests:.")
            .args(["-u", "apps/lab/src-tauri/tests/contract.py"])
            .stdout(Stdio::piped())
            .spawn()
            .unwrap(),
    );
    let mut line = String::new();
    BufReader::new(server.0.stdout.take().unwrap())
        .read_line(&mut line)
        .unwrap();
    let (port, code) = line.trim().split_once(' ').unwrap();
    let mut headers = reqwest::header::HeaderMap::new();
    headers.insert("Tailscale-User-Login", "fixture".parse().unwrap());
    let mut link = Link {
        client: Client::builder()
            .no_proxy()
            .default_headers(headers)
            .timeout(Duration::from_secs(5))
            .build()
            .unwrap(),
        origin: format!("http://127.0.0.1:{port}/v1"),
        token: None,
    };
    assert!(link.health().is_err());
    link.token = Some(link.exchange(code).unwrap());
    assert!(link.exchange(code).is_err());
    let health = link.health().unwrap();
    assert!(health.latest.is_none());
    assert!(health.supports(Suite::Phase1Adapter));
    let dir = workdir();
    let mut count = 0;
    for (suite, conf) in [
        (Suite::Diagnostic, "baseline"),
        (Suite::Phase1Adapter, "baseline"),
        (Suite::Qualification, "baseline"),
        (Suite::Qualification, "heldout"),
        (Suite::Compatibility, "baseline"),
    ] {
        let mut config = settings(suite);
        config.configuration = conf.into();
        let mut db = Archive::open(dir.path()).unwrap();
        let start = link.start(config.clone(), &db).unwrap();
        assert_eq!(link.submit(&start.id, &config).unwrap().id, start.id);
        let mut after = 0;
        let mut restarted = false;
        let mut saved = None;
        for _ in 0..500 {
            let page = link.sync(&mut db, &start.id, after).unwrap();
            if let Some(id) = page.archived {
                assert_eq!(page.run.status, "succeeded");
                saved = Some(id);
                break;
            }
            if !restarted {
                // Lose the webview cursor and local connection. Replay the first page.
                drop(db);
                db = Archive::open(dir.path()).unwrap();
                restarted = true;
            } else {
                after += page.events.len() as u32;
            }
            std::thread::sleep(Duration::from_millis(15));
        }
        drop(db);
        let db = Archive::open(dir.path()).unwrap();
        let id = saved.unwrap();
        let loaded = serde_json::to_value(db.load(&id).unwrap()).unwrap();
        assert_eq!(loaded["remote"]["run"]["id"], start.id);
        assert_eq!(loaded["report"].is_object(), suite == Suite::Qualification);
        count += 1;
        assert_eq!(db.list().unwrap().len(), count);
        if suite == Suite::Qualification && conf == "baseline" {
            verify_qualification_history(db, dir.path(), &id, &loaded);
        } else if suite == Suite::Phase1Adapter {
            let report = &loaded["remote"]["report"];
            assert_eq!(report["suite"], "phase_1_adapter");
            assert_eq!(
                report["config"],
                json!({
                    "baseline_model": config.model,
                    "candidate_model": config.model,
                    "fixtures_dir": "benchmarks/phase_1_adapter/fixtures"
                })
            );
            assert_eq!(report["traces"].as_array().unwrap().len(), 10);
            assert_eq!(report["result"]["delta"], 0.0);
            assert_eq!(report["result"]["passed"], false);

            let mut remote: crate::protocol::Remote =
                serde_json::from_value(loaded["remote"].clone()).unwrap();
            remote.validate().unwrap();
            remote.report["traces"][0]["candidate_latency_ms"] = json!(-1);
            assert!(remote.validate().is_err());
        }
    }
    let mut db = Archive::open(dir.path()).unwrap();
    let start = link.start(settings(Suite::Compatibility), &db).unwrap();
    assert!(link.start(settings(Suite::Compatibility), &db).is_err());
    link.cancel(&start.id).unwrap();
    for _ in 0..100 {
        let page = link.sync(&mut db, &start.id, 0).unwrap();
        if let Some(id) = page.archived {
            assert_eq!(page.run.status, "cancelled");
            db.remove(&id).unwrap();
            assert!(link.sync(&mut db, &start.id, 0).unwrap().removed);
            assert_eq!(db.list().unwrap().len(), count);
            return;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    panic!("cancel did not settle");
}
