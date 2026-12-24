use super::*;
use crate::{archive::Metadata, protocol::Suite};
use std::io::{BufRead, BufReader};
use std::process::Child;

fn workdir() -> tempfile::TempDir {
    tempfile::tempdir_in(std::env::temp_dir().canonicalize().unwrap()).unwrap()
}

fn settings(suite: Suite) -> Settings {
    Settings {
        family_approvals: None,
        suite,
        model: "qwen3.5:9b-q4_K_M".into(),
        candidate_model: None,
        candidate_digest: None,
        context: if matches!(suite, Suite::Phase1Adapter | Suite::Phase1AdapterFull) {
            65536
        } else {
            8192
        },
        configuration: "baseline".into(),
        seed: 313,
        repeats: 1,
    }
}

#[test]
fn additional_fixtures_are_exclusive_to_the_adapter() {
    for configuration in [
        "heldout_ext",
        "train",
        "train_v2",
        "train_v3",
        "train_v4",
        "train_v5",
        "train_v6",
    ] {
        let mut s = settings(Suite::Phase1Adapter);
        s.configuration = configuration.into();
        assert!(s.valid());
        s.repeats = 2;
        assert!(!s.valid());
        s.repeats = 1;
        s.suite = Suite::Qualification;
        assert!(!s.valid());
    }
}

#[test]
fn full_adapter_requires_an_explicit_verified_pair() {
    let mut health = json!({
        "v":1, "report_v":1, "platform":"Windows", "python":"3.11", "commit":"c".repeat(40),
        "model":"qwen3.5:9b-q4_K_M", "digest":"d".repeat(64), "contexts":[8192],
        "adapter_context":65536,"suites":["phase_1_adapter","phase_1_adapter_full"],
        "candidate_model":"violett-adapter-7:latest", "candidate_digest":"e".repeat(64)
    });
    let parse = |v: &Value| serde_json::from_value::<Health>(v.clone()).unwrap();
    let mut s = settings(Suite::Phase1AdapterFull);
    assert!(!s.valid());
    s.candidate_model = Some("violett-adapter-7:latest".into());
    s.candidate_digest = Some("e".repeat(64));
    assert!(s.valid() && !parse(&health).allows(&s));
    for state in [
        "unapproved_candidate",
        "model_identity_mismatch",
        "busy",
        "verified",
    ] {
        health["adapter_identity"] = json!(state);
        let status = parse(&health);
        assert!(status.valid());
        assert!(status.allows(&settings(Suite::Phase1Adapter)));
        assert_eq!(status.allows(&s), state == "verified");
    }
    for (key, value) in [
        ("candidate_digest", json!("f".repeat(64))),
        ("candidate_model", json!("violett-adapter-6:latest")),
        ("candidate_model", json!(s.model)),
        ("configuration", json!("heldout_ext")),
        ("repeats", json!(2)),
    ] {
        let mut changed = json!(s);
        changed[key] = value;
        assert!(!parse(&health).allows(&serde_json::from_value(changed).unwrap()));
    }
    health["adapter_identity"] = json!("unknown");
    assert!(!parse(&health).valid());
}

#[test]
fn full_adapter_pins_the_thinking_profile_and_every_family() {
    let mut s = settings(Suite::Phase1AdapterFull);
    s.candidate_model = Some("candidate:latest".into());
    s.candidate_digest = Some("e".repeat(64));
    let mut health: Health = serde_json::from_value(json!({
        "v":1, "report_v":1, "platform":"Windows", "python":"3.11", "commit":"c".repeat(40),
        "model":s.model, "digest":"d".repeat(64), "contexts":[8192],
        "adapter_context":65536, "suites":["phase_1_adapter","phase_1_adapter_full"],
        "candidate_model":s.candidate_model, "candidate_digest":s.candidate_digest,
        "adapter_identity":"verified",
        "family_approvals":(["memory","planning","reasoning","robustness","tools"].map(|family|
            json!({"family":family,"tag":format!("{family}:latest"),"digest":"a".repeat(64)})))
    }))
    .unwrap();
    assert!(health.valid() && !health.allows(&s));
    s.family_approvals = health.family_approvals.clone();
    assert!(health.allows(&s));
    let mut overlap = s.clone();
    overlap.candidate_model = Some("planning".into());
    assert!(!overlap.valid());
    overlap.candidate_digest = Some("a".repeat(64));
    assert!(overlap.valid());
    let mut stale = s.clone();
    stale.family_approvals.as_mut().unwrap()[1].digest = "b".repeat(64);
    assert!(!health.allows(&stale));
    let mut single = settings(Suite::Phase1Adapter);
    assert!(health.allows(&single));
    single.context = 8192;
    assert!(single.valid() && !health.allows(&single));
    let mut archived = s.clone();
    archived.context = 32768;
    assert!(archived.valid() && !health.allows(&archived));
    health.adapter_context = Some(32768);
    assert!(health.valid() && !health.allows(&archived) && !health.allows(&s));
    health.adapter_context = None;
    assert!(!health.valid() && !health.allows(&s));
    for (key, bad) in [
        ("family", "memory"),
        ("tag", "memory:latest"),
        ("tag", &s.model),
        ("tag", "planning:cloud"),
        ("tag", "planning"),
        ("digest", "a"),
    ] {
        let mut changed = json!(s);
        changed["family_approvals"][1][key] = json!(bad);
        assert!(!serde_json::from_value::<Settings>(changed).unwrap().valid());
    }
}

#[test]
fn family_tag_limit_applies_before_canonicalization_only_for_bare_names() {
    let name = "v".repeat(128);
    let mut settings = settings(Suite::Phase1AdapterFull);
    settings.candidate_model = Some(name.clone());
    settings.candidate_digest = Some("a".repeat(64));
    settings.family_approvals = Some(
        ["memory", "planning", "reasoning", "robustness", "tools"]
            .into_iter()
            .map(|family| crate::protocol::FamilyApproval {
                family: family.into(),
                tag: format!("{family}:latest"),
                digest: "a".repeat(64),
            })
            .collect(),
    );
    settings.family_approvals.as_mut().unwrap()[0].tag = format!("{name}:latest");
    assert!(settings.valid());
    let mut mismatched = settings.clone();
    mismatched.candidate_digest = Some("b".repeat(64));
    assert!(!mismatched.valid());
    mismatched.candidate_digest = settings.candidate_digest.clone();
    mismatched.candidate_model = Some(format!("{name}:latest"));
    assert!(!mismatched.valid());
    for tag in [
        format!("{name}v:latest"),
        format!("{name}:other"),
        format!("{}:v:latest", "v".repeat(125)),
        name,
    ] {
        settings.family_approvals.as_mut().unwrap()[0].tag = tag;
        assert!(!settings.valid());
    }
}

#[test]
fn adapter_candidate_must_match_the_negotiated_pair() {
    let mut health = json!({
        "v":1, "report_v":1, "platform":"Windows", "python":"3.11", "commit":"c".repeat(40),
        "model":"qwen3.5:9b-q4_K_M", "digest":"d".repeat(64), "contexts":[8192],
        "adapter_context":65536,"suites":["compatibility","diagnostic","qualification","phase_1_adapter"]
    });
    let parse = |v: &Value| serde_json::from_value::<Health>(v.clone()).unwrap();
    let legacy = parse(&health);
    let mut s = settings(Suite::Phase1Adapter);
    assert!(legacy.valid() && legacy.allows(&s));
    for key in ["candidate_model", "candidate_digest"] {
        assert!(json!(s).get(key).is_none() && json!(legacy).get(key).is_none());
    }
    s.candidate_model = Some("violett-adapter-1".into());
    assert!(!s.valid());
    s.candidate_digest = Some("e".repeat(64));
    assert!(s.valid() && !legacy.allows(&s));
    health["candidate_model"] = json!(s.candidate_model);
    assert!(!parse(&health).valid());
    health["candidate_digest"] = json!(s.candidate_digest);
    let approved = parse(&health);
    assert!(approved.valid() && approved.allows(&s));
    assert!(approved.allows(&settings(Suite::Phase1Adapter)));
    for (key, value) in [
        ("candidate_digest", json!("f".repeat(64))),
        ("candidate_model", json!("other")),
        ("suite", json!("diagnostic")),
    ] {
        let mut other = json!(s);
        other[key] = value;
        assert!(!approved.allows(&serde_json::from_value(other).unwrap()));
    }
    for bad in [
        "",
        "a/adapter",
        "a:local",
        "a:cloud",
        "a-cloud",
        "x:x:x",
        "a:",
        "x:.",
        &s.model,
    ] {
        health["candidate_model"] = json!(bad);
        assert!(!parse(&health).valid(), "{bad}");
    }
    health["candidate_model"] = json!("violett-adapter-1:q4_K_M");
    assert!(parse(&health).valid());
    health["candidate_digest"] = json!("E".repeat(64));
    assert!(!parse(&health).valid());
}

#[test]
fn adapter_worker_error_is_readable_without_a_report() {
    let utc = "2026-01-02T01:02:03Z";
    let commit = "c".repeat(40);
    let mut remote: crate::protocol::Remote = serde_json::from_value(json!({
        "v":1, "report":null,
        "run":{"id":"a".repeat(32), "status":"failed", "settings":settings(Suite::Phase1Adapter),
               "utc":utc, "commit":commit, "last_seq":3, "error":"digest_mismatch"},
        "events":[
            {"seq":1,"utc":utc,"kind":"run_started","data":{
                "suite":"phase_1_adapter","commit":commit,"digest":"d".repeat(64)}},
            {"seq":2,"utc":utc,"kind":"error","data":{
                "error":"digest_mismatch","failure_source":"runtime","exception_type":"ModelError",
                "reason":"execution","message":"The worker could not complete the benchmark."}},
            {"seq":3,"utc":utc,"kind":"run_completed","data":{
                "status":"failed","error":"digest_mismatch","execution_status":"failed"}}
        ]
    }))
    .unwrap();
    remote.validate().unwrap();
    remote.events[1].data["prompt"] = json!("private");
    assert!(remote.validate().is_err());
    remote.events[1]
        .data
        .as_object_mut()
        .unwrap()
        .remove("prompt");

    // A full preflight can fail before the first model_identity or task_started.
    let s = &mut remote.run.settings;
    s.suite = Suite::Phase1AdapterFull;
    s.candidate_model = Some("violett-adapter-7:latest".into());
    s.candidate_digest = Some("e".repeat(64));
    let first = &mut remote.events[0].data;
    first["suite"] = json!(s.suite);
    first["candidate_model"] = json!(s.candidate_model);
    first["candidate_digest"] = json!(s.candidate_digest);
    for code in ["model_identity_mismatch", "residency_not_cleared"] {
        remote.run.error = Some(code.into());
        remote.events[1].data["error"] = json!(code);
        remote.events[2].data["error"] = json!(code);
        remote.validate().unwrap();
    }
}

#[test]
fn landscape_requires_negotiated_support_and_matching_diagnostic() {
    let mut message = json!({
        "v":1, "platform":"Windows", "python":"3.11", "commit":"c".repeat(40),
        "model":"qwen3.5:9b-q4_K_M", "digest":"d".repeat(64), "contexts":[8192],
        "suites":["compatibility","diagnostic","qualification"]
    });
    let parse = |v: &Value| serde_json::from_value::<Health>(v.clone()).unwrap();
    let original = parse(&message);
    assert!(original.valid() && original.allows(&settings(Suite::Qualification)));
    assert!(!original.allows(&settings(Suite::Ifeval)));
    assert!(serde_json::to_value(&original)
        .unwrap()
        .get("landscape")
        .is_none());
    message["suites"] = json!([
        "compatibility",
        "diagnostic",
        "qualification",
        "ifeval",
        "mmlu_pro"
    ]);
    assert!(!parse(&message).valid());
    message["landscape"] = json!({"v":2,"ready":true});
    assert!(!parse(&message).valid());
    message["landscape"] = json!({"v":1,"ready":false});
    let unready = parse(&message);
    assert!(unready.valid() && !unready.allows(&settings(Suite::MmluPro)));
    message["landscape"]["ready"] = json!(true);
    let ready = parse(&message);
    assert!(ready.valid());
    for suite in [Suite::Ifeval, Suite::MmluPro] {
        let mut s = settings(suite);
        for n in 0..=5 {
            s.repeats = n;
            assert_eq!(ready.allows(&s), (1..=3).contains(&n));
        }
        s.repeats = 1;
        let mut wire = json!(s);
        assert_eq!(wire["suite"], s.label());
        for (key, value) in [
            ("model", json!("qwen3.5:9b")),
            ("configuration", json!("heldout")),
            ("seed", json!(0)),
            ("context", json!(16384)),
        ] {
            let mut bad = wire.clone();
            bad[key] = value;
            assert!(!ready.allows(&serde_json::from_value(bad).unwrap()));
        }
        wire["path"] = json!("other.json");
        assert!(serde_json::from_value::<Settings>(wire).is_err());
    }
    assert!(serde_json::from_value::<Suite>(json!("mmlu")).is_err());
}

#[test]
fn landscape_never_accepts_private_text_or_tool_execution_on_replay() {
    let run = Run {
        id: "b".repeat(32),
        status: "running".into(),
        settings: settings(Suite::Ifeval),
        utc: "2026-01-02T01:02:03Z".into(),
        commit: "a".repeat(40),
        last_seq: 2,
        error: None,
    };
    let mut task = json!({"seq":2,"utc":run.utc,"kind":"task_started","data":{
        "arm":"bare","task":"ifeval_1001","repeat":1,"scored":true,"restricted":true
    }});
    let valid = |value: &Value| {
        serde_json::from_value::<Event>(value.clone())
            .unwrap()
            .valid(&run, 2)
    };
    assert!(valid(&task));
    for key in [
        "prompt",
        "response",
        "answer_key",
        "messages",
        "arguments",
        "reasoning",
        "token",
        "raw_text",
    ] {
        let mut bad = task.clone();
        bad["data"][key] = json!("private");
        assert!(!valid(&bad));
    }
    task["kind"] = json!("tool_executed");
    task["data"]["name"] = json!("calculate");
    task["data"]["execution"] = json!(true);
    assert!(!valid(&task));
}

#[test]
fn interrupted_landscape_run_reopens_without_a_report_or_warmup_credit() {
    let dir = workdir();
    let mut db = Archive::open(dir.path()).unwrap();
    let run = Run {
        id: "a".repeat(32),
        status: "interrupted".into(),
        settings: settings(Suite::MmluPro),
        utc: "2026-01-02T01:02:03Z".into(),
        commit: "c".repeat(40),
        last_seq: 4,
        error: Some("agent_restarted".into()),
    };
    let events: Vec<Event> = serde_json::from_value(json!([
        {"seq":1,"utc":run.utc,"kind":"run_started","data":{
            "suite":"mmlu_pro","commit":run.commit,"digest":"d".repeat(64)}},
        {"seq":2,"utc":run.utc,"kind":"task_completed","data":{
            "arm":"full","task":"warmup","repeat":1,"scored":false,"status":"succeeded","tool_calls":0}},
        {"seq":3,"utc":run.utc,"kind":"task_started","data":{
            "arm":"bare","task":"mmlu_pro_2","repeat":1,"scored":true,"restricted":true}},
        {"seq":4,"utc":run.utc,"kind":"run_completed","data":{
            "status":run.status,"error":run.error,"execution_status":"interrupted"}}
    ])).unwrap();
    db.record_page(&run, 0, &events).unwrap();
    let id = db.finish(run, Value::Null).unwrap().unwrap();
    drop(db);
    let db = Archive::open(dir.path()).unwrap();
    let list = serde_json::to_value(db.list().unwrap()).unwrap();
    assert_eq!(list[0]["attempts"], 0);
    assert_eq!(list[0]["complete"], false);
    assert_eq!(list[0]["status"], "interrupted");
    let copy = serde_json::to_value(db.load(&id).unwrap()).unwrap();
    assert!(copy["remote"]["report"].is_null());
    assert_eq!(copy["remote"]["events"], json!(events));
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

fn verify_landscape_history(db: &Archive, loaded: &Value, settings: &Settings) {
    use crate::protocol::Remote;
    let remote = &loaded["remote"];
    let r = &remote["report"];
    let expected = 8 * usize::from(settings.repeats);
    let entry = &serde_json::to_value(db.list().unwrap()).unwrap()[0];
    assert_eq!(entry["id"], loaded["id"]);
    assert_eq!(entry["suite"], settings.label());
    assert_eq!(entry["status"], "completed");
    assert_eq!(entry["attempts"], expected);
    assert_eq!(r["rows"].as_array().unwrap().len(), expected);
    assert_eq!(entry["commit"], r["manifest"]["commit"]);
    assert_eq!(entry["digest"], r["checks"]["model"]["digest"]);
    assert_eq!(r["rows"][0]["error"], "output_limit");
    assert_eq!(r["rows"][0]["calls"][0]["completed"], false);
    let events = remote["events"].as_array().unwrap();
    if settings.repeats == 2 {
        assert!(events.len() > 128);
    } // force at least two event pages
    let terminal = &events.last().unwrap()["data"];
    assert_eq!(terminal["execution_status"], "completed");
    assert_eq!(terminal["outcomes"]["runtime_failures"], 1);
    assert!(terminal["outcomes"]["evaluation_misses"].as_u64().unwrap() > 0);
    for (path, value) in [
        ("/manifest/commit", json!("b".repeat(40))),
        ("/manifest/adapter/dataset_sha256", json!("f".repeat(64))),
        ("/manifest/adapter/scorer_sha256", json!("e".repeat(64))),
        ("/manifest/retrieval", json!(true)),
        ("/manifest/max_calls", json!(3)),
        ("/checks/model/digest", json!("e".repeat(64))),
        ("/rows/0/arm", json!("full")),
        ("/rows/0/scores/strict", json!(true)),
        ("/rows/1/calls/0/output_tokens", json!(99)),
        ("/rows/1/after/provider/context_length", json!(4096)),
        ("/rows/1/elapsed_ns", json!(0)),
    ] {
        let mut bad: Remote = serde_json::from_value(remote.clone()).unwrap();
        *bad.report.pointer_mut(path).unwrap() = value;
        assert!(bad.validate().is_err(), "accepted altered {path}");
    }
    let mut bad: Remote = serde_json::from_value(remote.clone()).unwrap();
    bad.events.last_mut().unwrap().data["outcomes"]["evaluation_misses"] = json!(0);
    assert!(bad.validate().is_err());
}

// Simulate the instant (8K) and first thinking (32K) archive profiles.
fn archived_profile(remote: &mut crate::protocol::Remote, context: u32) {
    let set_profile = |model: &mut Value| {
        model["context"] = json!(context);
        model["thinking"] = json!(context != 8192);
    };
    remote.run.settings.context = context;
    for event in remote
        .events
        .iter_mut()
        .filter(|e| e.kind == "model_identity")
    {
        set_profile(&mut event.data);
    }
    let update_checks = |checks: &mut Value| {
        for key in ["model", "candidate_model"] {
            if let Some(model) = checks.get_mut(key) {
                set_profile(model);
            }
        }
        if let Some(models) = checks
            .get_mut("family_models")
            .and_then(Value::as_array_mut)
        {
            for model in models {
                set_profile(model);
            }
        }
    };
    update_checks(&mut remote.report["checks"]);
    if let Some(suites) = remote.report["suites"].as_object_mut() {
        for child in suites.values_mut() {
            update_checks(&mut child["checks"]);
        }
    }
}

fn verify_adapter_batches(remote: &Value) {
    use crate::protocol::Remote;
    let decode = || serde_json::from_value::<Remote>(remote.clone()).unwrap();
    let mut legacy = remote.clone();
    let report = &mut legacy["report"];
    assert_eq!(report["execution_order"], "batched");
    let n = report["traces"].as_array().unwrap().len();
    let distinct = report["baseline_model"] != report["candidate_model"];
    let mut previous = decode();
    archived_profile(&mut previous, 32768);
    previous.validate().unwrap();
    archived_profile(&mut previous, 8192);
    for key in ["thinking_capable", "thinking_default"] {
        for side in ["model", "candidate_model"] {
            if let Some(model) = previous.report["checks"]
                .get_mut(side)
                .and_then(Value::as_object_mut)
            {
                model.remove(key);
            }
        }
        for event in previous
            .events
            .iter_mut()
            .filter(|e| e.kind == "model_identity")
        {
            event.data.as_object_mut().unwrap().remove(key);
        }
    }
    previous.validate().unwrap();
    report.as_object_mut().unwrap().remove("execution_order");
    for key in ["model", "candidate_model"] {
        if let Some(model) = report["checks"].get_mut(key).and_then(Value::as_object_mut) {
            model.remove("advertised_context");
        }
    }

    // Replay the same task pairs as an older archive. A/A had one preflight
    // for the entire run, A/B one per call. Both alternated arms by fixture.
    let events = remote["events"].as_array().unwrap();
    assert_eq!(events.len(), 2 + 2 * (2 + 2 * n));
    let mut alternating = vec![events[0].clone()];
    for fixture in 0..n {
        for (side, arm) in ["baseline", "candidate"].into_iter().enumerate() {
            let first = 1 + side * (2 + 2 * n);
            if distinct || (fixture == 0 && side == 0) {
                alternating.extend_from_slice(&events[first..first + 2]);
            }
            let start = first + 2 + 2 * fixture;
            assert_eq!(events[start]["data"]["arm"], arm);
            assert_eq!(
                events[start]["data"]["task"],
                report["traces"][fixture]["id"]
            );
            alternating.extend_from_slice(&events[start..start + 2]);
        }
    }
    alternating.push(events.last().unwrap().clone());
    for (i, event) in alternating.iter_mut().enumerate() {
        event["seq"] = json!(i + 1);
    }
    legacy["run"]["last_seq"] = json!(alternating.len());
    legacy["events"] = json!(alternating);
    let mut envelope: Remote = serde_json::from_value(legacy).unwrap();
    archived_profile(&mut envelope, 8192);
    envelope.validate().unwrap();
    envelope.report["execution_order"] = json!("batched");
    assert!(envelope.validate().is_err());

    let mut unsupported = decode();
    unsupported.report["execution_order"] = json!("unknown");
    assert!(unsupported.validate().is_err());
    for first in [1, 1 + 2 + 2 * n] {
        let mut changed = decode();
        changed.events[first].data["parameters_sha256"] = json!("f".repeat(64));
        changed.validate().unwrap();
        for (key, value) in [
            ("template_sha256", json!("1".repeat(64))),
            ("digest", json!("1".repeat(64))),
            ("advertised_context", json!(32768)),
            ("thinking", json!(false)),
            ("thinking", json!("private")),
            ("thinking_capable", json!(false)),
            ("thinking_default", json!(false)),
            ("tag", json!("wrong:latest")),
        ] {
            let mut changed = decode();
            changed.events[first].data[key] = value;
            assert!(changed.validate().is_err(), "accepted changed {key}");
        }
        changed.events[first + 1].data["before"]["residency"] = json!("warm");
        assert!(changed.validate().is_err());
    }
}

fn run_adapter_comparison(link: &Link, db: &mut Archive, pin: &Expected, suite: Suite) -> Value {
    let health = link.health().unwrap();
    let mut s = settings(suite);
    if suite == Suite::Phase1Adapter {
        s.configuration = "heldout".into();
    } else {
        s.family_approvals = health.family_approvals.clone();
    }
    s.candidate_model = Some("violett-adapter-1".into());
    s.candidate_digest = Some("e".repeat(64));
    assert!(health.allows(&s));
    assert!(link.start(s.clone(), db, None).is_err());
    for changed in ["candidate_model", "candidate_digest"] {
        let mut other = json!(s);
        other[changed] = json!("f".repeat(64));
        let other = serde_json::from_value(other).unwrap();
        assert!(link.start(other, db, Some(pin)).is_err());
    }
    archive_comparison_run(link, db, pin, s)
}

fn archive_comparison_run(link: &Link, db: &mut Archive, pin: &Expected, s: Settings) -> Value {
    let start = link.start(s.clone(), db, Some(pin)).unwrap();
    assert_eq!(start.settings, s);
    let mut cursor = 0;
    let mut archived = None;
    for _ in 0..500 {
        let page = link.sync(db, &start.id, cursor).unwrap();
        cursor += page.events.len() as u32;
        if page.archived.is_some() {
            assert_eq!(page.run.status, "succeeded", "{:?}", page.run.error);
            archived = page.archived;
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    let mut loaded = serde_json::to_value(db.load(&archived.unwrap()).unwrap()).unwrap();
    let remote = loaded["remote"].take();
    assert_eq!(remote["run"]["settings"], json!(s));
    remote
}

fn verify_adapter_comparison(link: &Link, db: &mut Archive, pin: &Expected) {
    let remote = run_adapter_comparison(link, db, pin, Suite::Phase1Adapter);
    verify_adapter_batches(&remote);
    let s = settings(Suite::Phase1Adapter);
    let r = &remote["report"];
    assert_eq!(r["result"]["delta"], 1.0);
    assert_eq!(r["result"]["passed"], true);
    assert_eq!(r["baseline_model"], s.model);
    assert_eq!(r["candidate_model"], "violett-adapter-1");
    assert_eq!(r["checks"]["model"]["digest"], pin.digest);
    assert_eq!(
        r["checks"]["candidate_model"]["tag"],
        "violett-adapter-1:latest"
    );
    assert_eq!(r["checks"]["candidate_model"]["digest"], "e".repeat(64));
    let validate = |data| {
        serde_json::from_value::<crate::protocol::Remote>(data)
            .unwrap()
            .validate()
    };
    validate(remote.clone()).unwrap();
    let mut missed = remote.clone();
    let reason = json!("model_error:output_limit");
    assert_eq!(missed["events"][4]["data"]["error"], "incorrect_reasoning");
    missed["events"][4]["data"]["error"] = reason.clone();
    assert!(validate(missed.clone()).is_err());
    missed["report"]["traces"][0]["baseline_error"] = reason.clone();
    validate(missed.clone()).unwrap();
    missed["report"]["traces"][0]["candidate_error"] = reason;
    assert!(validate(missed.clone()).is_err());
    missed["report"]["traces"][0]
        .as_object_mut()
        .unwrap()
        .remove("candidate_error");
    for code in [
        "model_error:",
        "model_error:extra text",
        "error:output_limit",
    ] {
        missed["events"][4]["data"]["error"] = json!(code);
        missed["report"]["traces"][0]["baseline_error"] = json!(code);
        assert!(validate(missed.clone()).is_err());
    }
    for (field, value) in [
        ("/report/candidate_model", json!(s.model)),
        ("/report/config/candidate_model", json!(s.model)),
        ("/report/checks/model/digest", json!("1".repeat(64))),
        ("/report/checks/candidate_model/digest", json!(pin.digest)),
        ("/events/0/data/candidate_digest", json!("1".repeat(64))),
        ("/run/settings/candidate_digest", json!("1".repeat(64))),
    ] {
        let mut bad = remote.clone();
        *bad.pointer_mut(field).unwrap() = value;
        assert!(validate(bad).is_err(), "{field}");
    }
    let mut bad = remote.clone();
    let identity = bad["events"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|e| e["kind"] == "model_identity" && e["data"]["tag"] == "violett-adapter-1:latest")
        .unwrap();
    identity["data"]["tag"] = json!(s.model);
    identity["data"]["digest"] = json!(pin.digest);
    assert!(validate(bad).is_err());
}

fn verify_full_comparison(link: &Link, db: &mut Archive, pin: &Expected) {
    let remote = run_adapter_comparison(link, db, pin, Suite::Phase1AdapterFull);
    let r = &remote["report"];
    assert_eq!(r["suite"], "phase_1_adapter_full");
    assert_eq!(r["primary"]["suite"], "heldout_ext");
    assert_eq!(r["primary"]["n"], 30);
    assert_eq!(r["passed"], r["primary"]["passed"]);
    assert_eq!(r["passed"], false);
    assert_eq!(r["suites"]["train_v5"]["result"]["passed"], true);
    assert_eq!(r["suites"]["train_v6"]["result"]["n_fixtures"], 50);
    assert_eq!(r["suites"]["train_v6"]["result"]["passed"], true);
    assert_eq!(r["suites"].as_object().unwrap().len(), 9);
    assert!(r["checks"].get("gpu_before").is_none());
    assert_eq!(
        r["family_summary"]["reasoning"],
        json!({
            "wins": 27, "losses": 1, "ties": 28,
            "baseline_rate": 1.0/56.0, "candidate_rate": 27.0/56.0,
        })
    );
    for child in r["suites"].as_object().unwrap().values() {
        assert_eq!(child["suite"], "phase_1_adapter");
        assert_eq!(child["checks"], r["checks"]);
        assert_eq!(
            child["result"]["n_fixtures"],
            child["traces"].as_array().unwrap().len()
        );
    }
    let decode = || serde_json::from_value::<crate::protocol::Remote>(remote.clone()).unwrap();
    let validated = decode();
    validated.validate().unwrap();
    for kind in ["task_started", "task_completed"] {
        let tasks: Vec<_> = validated.events.iter().filter(|e| e.kind == kind).collect();
        assert_eq!(tasks.len(), 560);
        assert!(tasks.iter().all(|e| e.data["total"] == 560));
        assert!(tasks[..280].iter().all(|e| e.data["arm"] == "baseline"));
        assert!(tasks[280..].iter().all(|e| e.data["arm"] == "candidate"));
    }
    verify_legacy_full_comparison(validated);
    for (path, value) in [
        ("/primary/suite", json!("train_v6")),
        ("/primary/n", json!(280)),
        ("/passed", json!(true)),
        ("/checks/candidate_model/digest", json!(pin.digest)),
        ("/suites/heldout/checks/before/residency", json!("warm")),
        ("/suites/train_v3/config/fixtures_dir", json!("other")),
        ("/suites/train_v5/traces/0/candidate_score", json!(0.0)),
        ("/suites/train_v6/traces/0/candidate_score", json!(0.0)),
        ("/family_summary/reasoning/wins", json!(0)),
    ] {
        let mut altered = decode();
        *altered.report.pointer_mut(path).unwrap() = value;
        assert!(altered.validate().is_err(), "accepted {path}");
    }
    for (key, value) in [
        ("reasoning", json!("private")),
        ("response", json!("private")),
    ] {
        let mut altered = decode();
        altered.report["suites"]["train"]["result"][key] = value;
        assert!(altered.validate().is_err());
    }
    let mut altered = decode();
    altered.report["p_value"] = json!(0.01);
    assert!(altered.validate().is_err());
}

fn verify_legacy_full_comparison(mut archived: crate::protocol::Remote) {
    archived_profile(&mut archived, 8192);
    archived.report["suites"]
        .as_object_mut()
        .unwrap()
        .remove("train_v6");
    for family in archived.report["family_summary"]
        .as_object_mut()
        .unwrap()
        .values_mut()
    {
        *family = json!({
            "wins": 17, "losses": 1, "ties": 28,
            "baseline_rate": 1.0/46.0, "candidate_rate": 17.0/46.0,
        });
    }
    // An eight-set report with a nine-set journal is incomplete.
    assert!(archived.validate().is_err());
    archived.events.retain(|e| {
        !e.data["task"]
            .as_str()
            .is_some_and(|id| id.starts_with("train-v6-"))
    });
    archived.run.last_seq = archived.events.len() as u32;
    for (i, event) in archived.events.iter_mut().enumerate() {
        event.seq = i as u32 + 1;
        if matches!(event.kind.as_str(), "task_started" | "task_completed") {
            event.data["total"] = json!(460);
        }
    }
    archived.validate().unwrap();
}

// This test-only HTTP client and Python fixture cannot be selected in the app.
// No Tailscale reconfiguration, Keychain write, persistent report or live model.
fn contract(args: &[&str]) -> (Fixture, Link) {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .canonicalize()
        .unwrap();
    let mut server = Fixture(
        Command::new(root.join(".venv/bin/python"))
            .current_dir(&root)
            .env("PYTHONPATH", "services/lab-agent:src:tests:.")
            .args(["-u", "apps/lab/src-tauri/tests/contract.py"])
            .args(args)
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
            .retry(reqwest::retry::never())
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
    (server, link)
}

#[test]
#[ignore = "requires the Python test environment at the repository root"]
fn private_agent_mixture_contract() {
    let (_server, link) = contract(&["--mol"]);
    let dir = workdir();
    let mut db = Archive::open(dir.path()).unwrap();
    let health = link.health().unwrap();
    assert_eq!(health.family_approvals.as_ref().unwrap().len(), 5);
    let pin = Expected {
        commit: health.commit,
        digest: health.digest,
    };
    archive_comparison_run(&link, &mut db, &pin, settings(Suite::Diagnostic));
    let remote = run_adapter_comparison(&link, &mut db, &pin, Suite::Phase1AdapterFull);
    let decode = || serde_json::from_value::<crate::protocol::Remote>(remote.clone()).unwrap();
    let validated = decode();
    validated.validate().unwrap();
    let mut previous = decode();
    archived_profile(&mut previous, 32768);
    previous.validate().unwrap();
    let suites = &validated.report["suites"];
    assert_eq!(suites.as_object().unwrap().len(), 11);
    let mut changed = decode();
    let oracle = "phase_1_adapter_mol_oracle";
    let row = &mut changed.report["suites"][oracle]["traces"][0];
    let reason = json!("model_error:provider_timeout");
    row["candidate_error"] = reason.clone();
    let id = &row["id"];
    let completion = changed
        .events
        .iter_mut()
        .find(|event| {
            event.kind == "task_completed"
                && event.data["mol_suite"] == oracle
                && event.data["task"] == *id
        })
        .unwrap();
    assert_eq!(completion.data["error"], "incorrect_reasoning");
    completion.data["error"] = reason;
    changed.validate().unwrap();
    changed.report["suites"][oracle]["traces"][0]["baseline_error"] =
        json!("model_error:provider_timeout");
    assert!(changed.validate().is_err());
    assert_eq!(
        validated.report["passed"],
        suites["heldout_ext"]["result"]["passed"]
    );
    for name in ["phase_1_adapter_mol_oracle", "phase_1_adapter_mol_router"] {
        assert_eq!(suites[name]["result"]["n_fixtures"], 40);
        assert_eq!(
            suites[name]["result"]["family_deltas"]
                .as_object()
                .unwrap()
                .len(),
            5
        );
    }
    let tasks: Vec<_> = validated
        .events
        .iter()
        .filter(|e| e.kind == "task_started")
        .collect();
    assert_eq!(tasks.len(), 640);
    assert!(tasks[..560]
        .iter()
        .all(|e| e.data.get("mol_suite").is_none()));
    assert!(tasks[560..].iter().all(|e| e.data["mol_suite"].is_string()));
    for (path, value) in [
        (
            "/phase_1_adapter_mol_oracle/checks/family_models/0/digest",
            json!("f".repeat(64)),
        ),
        (
            "/phase_1_adapter_mol_oracle/result/family_deltas/reasoning",
            json!("private"),
        ),
        (
            "/phase_1_adapter_mol_oracle/traces/0/candidate_model",
            json!("wrong:tag"),
        ),
        (
            "/phase_1_adapter_mol_router/traces/0/baseline_score",
            json!(2.0),
        ),
        (
            "/phase_1_adapter_mol_router/traces/0/routing_predicted",
            json!("other"),
        ),
        (
            "/phase_1_adapter_mol_router/result/routing_accuracy",
            json!(-1),
        ),
    ] {
        let mut changed = decode();
        *changed.report["suites"].pointer_mut(path).unwrap() = value;
        assert!(changed.validate().is_err(), "accepted {path}");
    }
    let mut changed = decode();
    let task = changed
        .events
        .iter_mut()
        .find(|e| e.data.get("mol_suite").is_some())
        .unwrap();
    task.data["routing_predicted"] = json!("base");
    assert!(changed.validate().is_err());
}

#[test]
#[ignore = "requires the Python test environment at the repository root"]
fn private_agent_contract() {
    let (_server, link) = contract(&[]);
    let dir = workdir();
    {
        let db = Archive::open(dir.path()).unwrap();
        let initial = link.idle_checkout(&db).unwrap();
        let attempt = "d".repeat(32);
        link.update_checkout(&initial.commit, &attempt).unwrap();
        link.confirm_attempt(&initial.commit, &attempt).unwrap();
        assert!(link.confirm_attempt(&"b".repeat(40), &attempt).is_err());
        assert!(link
            .confirm_attempt(&initial.commit, &"a".repeat(32))
            .is_err());
        let wrong = Expected {
            commit: initial.commit,
            digest: "0".repeat(64),
        };
        assert!(link
            .start(settings(Suite::Compatibility), &db, Some(&wrong))
            .is_err());
        let config = settings(Suite::Ifeval);
        assert!(!link.health().unwrap().allows(&config));
        assert!(link.start(config.clone(), &db, None).is_err());
        assert!(link.submit(&"a".repeat(32), &config, None).is_err());
        assert!(link.health().unwrap().latest.is_none());
    }
    let health = link.health().unwrap();
    assert_eq!(health.report_v, Some(1));
    let expected = Expected {
        commit: health.commit,
        digest: health.digest,
    };
    let wrong = Expected {
        commit: expected.commit.clone(),
        digest: "0".repeat(64),
    };
    assert!(link
        .submit(
            &"e".repeat(32),
            &settings(Suite::Compatibility),
            Some(&wrong)
        )
        .is_err());
    assert!(link.health().unwrap().latest.is_none());
    let mut count = 0;
    let mut group = None;
    let mut standalone = std::collections::HashSet::new();
    for (suite, conf, repeats) in [
        (Suite::Compatibility, "baseline", 1),
        (Suite::Diagnostic, "baseline", 1),
        (Suite::Phase1Adapter, "baseline", 1),
        (Suite::Phase1Adapter, "heldout", 1),
        (Suite::Phase1Adapter, "heldout_ext", 1),
        (Suite::Phase1Adapter, "train", 1),
        (Suite::Phase1Adapter, "train_v2", 1),
        (Suite::Phase1Adapter, "train_v3", 1),
        (Suite::Phase1Adapter, "train_v4", 1),
        (Suite::Phase1Adapter, "train_v5", 1),
        (Suite::Phase1Adapter, "train_v6", 1),
        (Suite::Qualification, "baseline", 1),
        (Suite::Qualification, "heldout", 1),
        (Suite::Ifeval, "baseline", 1),
        (Suite::MmluPro, "baseline", 1),
        (Suite::Ifeval, "baseline", 2),
        (Suite::MmluPro, "baseline", 2),
    ] {
        let mut config = settings(suite);
        config.configuration = conf.into();
        if suite.landscape() || suite == Suite::Phase1Adapter {
            config.repeats = repeats;
            assert!(link.health().unwrap().allows(&config));
        }
        let mut db = Archive::open(dir.path()).unwrap();
        let start = link.start(config.clone(), &db, Some(&expected)).unwrap();
        assert_eq!(
            link.submit(&start.id, &config, Some(&expected)).unwrap().id,
            start.id
        );
        let mut after = 0;
        let mut restarted = false;
        let mut saved = None;
        // The first compatibility run includes the real offline simulations.
        for _ in 0..2000 {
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
        let batch = group.get_or_insert_with(|| id.clone());
        // A report batch can contain only one run of each suite.
        if repeats == 1 && (suite != Suite::Phase1Adapter || conf == "baseline") {
            db.group_run(&id, batch).unwrap();
            db.group_run(&id, batch).unwrap();
            assert!(db.group_run(&id, &"0".repeat(64)).is_err());
        } else {
            assert!(db.group_run(&id, batch).is_err());
            standalone.insert(id.clone());
        }
        let entries = serde_json::to_value(db.list().unwrap()).unwrap();
        for entry in entries.as_array().unwrap() {
            assert_eq!(entry["digest"], expected.digest);
            if standalone.contains(entry["id"].as_str().unwrap()) {
                assert!(entry["batch"].is_null());
            } else {
                assert_eq!(entry["batch"], *batch);
            }
        }
        let loaded = serde_json::to_value(db.load(&id).unwrap()).unwrap();
        assert_eq!(loaded["remote"]["run"]["id"], start.id);
        assert_eq!(loaded["report"].is_object(), suite == Suite::Qualification);
        count += 1;
        assert_eq!(db.list().unwrap().len(), count);
        if suite == Suite::Compatibility {
            let mut archived: crate::protocol::Remote =
                serde_json::from_value(loaded["remote"].clone()).unwrap();
            for key in ["cognitive", "reasoning_candidate", "longitudinal"] {
                assert!(archived.report["simulations"][key]["tasks"].is_u64());
            }
            archived.report["simulations"]["cognitive"]["tasks"] = json!(0);
            assert!(archived.validate().is_err());
            archived
                .report
                .as_object_mut()
                .unwrap()
                .remove("simulations");
            archived.validate().unwrap(); // Older Agents.
        }
        if suite == Suite::Qualification && conf == "baseline" {
            verify_qualification_history(db, dir.path(), &id, &loaded);
        } else if suite.landscape() {
            verify_landscape_history(&db, &loaded, &config);
            let mut db = db;
            let mut cursor = 0;
            loop {
                let replay = link.sync(&mut db, &start.id, cursor).unwrap();
                assert!(!replay.events.is_empty());
                cursor += replay.events.len() as u32;
                if cursor == replay.run.last_seq {
                    assert_eq!(replay.archived.as_deref(), Some(id.as_str()));
                    break;
                }
                assert!(replay.archived.is_none());
            }
            assert_eq!(serde_json::to_value(db.load(&id).unwrap()).unwrap(), loaded);
            assert_eq!(
                link.submit(&start.id, &config, Some(&expected))
                    .unwrap()
                    .status,
                "succeeded"
            );
        } else if suite == Suite::Phase1Adapter {
            let report = &loaded["remote"]["report"];
            verify_adapter_batches(&loaded["remote"]);
            let (fixtures_dir, count) = match conf {
                "baseline" => ("benchmarks/phase_1_adapter/fixtures", 10),
                "heldout" => ("benchmarks/phase_1_adapter/fixtures_heldout", 10),
                "heldout_ext" => ("benchmarks/phase_1_adapter/fixtures_heldout_ext", 30),
                "train" => ("benchmarks/phase_1_adapter/fixtures_train", 10),
                "train_v2" => ("benchmarks/phase_1_adapter/fixtures_train_v2", 30),
                "train_v3" => ("benchmarks/phase_1_adapter/fixtures_train_v3", 40),
                "train_v4" => ("benchmarks/phase_1_adapter/fixtures_train_v4", 40),
                "train_v5" => ("benchmarks/phase_1_adapter/fixtures_train_v5", 60),
                "train_v6" => ("benchmarks/phase_1_adapter/fixtures_train_v6", 50),
                _ => unreachable!(),
            };
            assert_eq!(report["suite"], "phase_1_adapter");
            assert_eq!(
                report["config"],
                json!({
                    "baseline_model": config.model,
                    "candidate_model": config.model,
                    "fixtures_dir": fixtures_dir
                })
            );
            assert_eq!(report["traces"].as_array().unwrap().len(), count);
            assert_eq!(report["result"]["n_fixtures"], count);
            assert_eq!(report["result"]["delta"], 0.0);
            assert_eq!(report["result"]["passed"], false);

            let mut remote: crate::protocol::Remote =
                serde_json::from_value(loaded["remote"].clone()).unwrap();
            remote.validate().unwrap();
            remote.run.settings.configuration = if conf == "heldout" {
                "baseline".into()
            } else {
                "heldout".into()
            };
            assert!(remote.validate().is_err());
            remote.run.settings.configuration = conf.into();
            remote.report["result"]["response"] = json!("private");
            assert!(remote.validate().is_err());
            remote.report["result"] = report["result"].clone();
            remote.report["traces"][0]["candidate_latency_ms"] = json!(-1);
            assert!(remote.validate().is_err());
        }
        if suite.landscape() || suite == Suite::Phase1Adapter {
            // No header: a Phase B client must not receive a new enum or field.
            let legacy: Health = link
                .client
                .get(format!("{}/health", link.origin))
                .bearer_auth(link.token.as_ref().unwrap())
                .send()
                .unwrap()
                .json()
                .unwrap();
            assert!(legacy.valid() && legacy.latest.is_none() && !legacy.allows(&config));
        }
    }
    let mut db = Archive::open(dir.path()).unwrap();
    verify_adapter_comparison(&link, &mut db, &expected);
    verify_full_comparison(&link, &mut db, &expected);
    count += 2;
    let start = link
        .start(settings(Suite::Compatibility), &db, None)
        .unwrap();
    assert!(link.idle_checkout(&db).is_err());
    assert!(link
        .start(settings(Suite::Compatibility), &db, None)
        .is_err());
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

#[test]
fn phase_f_requires_reviewed_profiles_and_negotiation() {
    let mut message = json!({
        "v":1, "report_v":1, "platform":"Windows", "python":"3.11", "commit":"c".repeat(40),
        "model":"qwen3.5:9b-q4_K_M", "digest":"d".repeat(64), "contexts":[8192],
        "suites":["compatibility","diagnostic","qualification","ifeval","mmlu_pro",
                  "assistant_pilot","assistant_matched","phase_f"],
        "landscape":{"v":1,"ready":true}, "research":true, "phase_f":true
    });
    let parse = |v: &Value| serde_json::from_value::<Health>(v.clone()).unwrap();
    let mut s = settings(Suite::PhaseF);
    let health = parse(&message);
    assert!(health.valid() && !health.allows(&s));
    for profile in [
        "heldout",
        "quick:all:0:all:practical:standard:trace:final",
        "full:all:5:all:practical:standard:trace",
        "quick:planning:1:all:practical:standard:trace",
        "capability:all:0:all:practical:standard:trace",
        "ablation:all:0:strong:practical:standard:trace",
        "regression:all:0:memory:practical:standard:trace",
        "quick:all:0:all:practical:unbounded:summary",
        "full:all:1:core:equal_budget:compact:raw",
    ] {
        s.configuration = profile.into();
        assert!(!health.allows(&s));
    }
    for profile in [
        "quick:all:0:all:practical:standard:trace",
        "ablation:all:4:context:equal_budget:compact:summary",
        "capability:tools:2:core:practical:standard:trace",
    ] {
        s.configuration = profile.into();
        for n in 0..=3 {
            s.repeats = n;
            assert_eq!(health.allows(&s), (1..=2).contains(&n));
        }
    }
    s.repeats = 2;
    s.seed = 1;
    assert!(!health.allows(&s));
    s.seed = 313;
    message["landscape"]["ready"] = json!(false);
    assert!(!parse(&message).allows(&s));
    message["landscape"]["ready"] = json!(true);
    message["phase_f"] = json!(false);
    assert!(!parse(&message).valid() && !parse(&message).allows(&s));
}
