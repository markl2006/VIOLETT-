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
    assert!(link.health().unwrap().latest.is_none());
    let dir = workdir();
    let mut count = 0;
    for (suite, conf) in [
        (Suite::Diagnostic, "baseline"),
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
