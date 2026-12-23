//! Phase E pilot v1. Only compact measurements from the paired agent cross IPC.
//! The frozen schedule includes all 902 coordinates, including expected failures.
use super::landscape::{environment, fields};
use crate::protocol::{Event, Remote, Suite};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};

const DATASET: &str = "7b046d7de5f7a50ec35d13014b0ef5c9c7ea45cd1e8928bd36adb8e94f6b7d40";
const INSTRUCTIONS: &str = "2f53f9455a7318c282454f1e884cc8b6992ef0443098df53f149818cf9800bb3";
const ORDER: &str = "5d0919cc1ceb316a7f3eaf736de3e2d38f2b47fc52a64b9f999915bd5720e646";
const ARMS: [&str; 7] = ["A", "A2", "B", "C", "D", "E", "F"];

fn failure(v: &Value) -> bool {
    matches!(
        v.as_str(),
        Some(
            "incorrect_tool_choice"
                | "invalid_tool_arguments"
                | "tool_execution_failure"
                | "constraint_violation"
                | "incorrect_abstention"
                | "incomplete_plan"
                | "incorrect_answer"
                | "incorrect_evidence"
                | "incorrect_state"
                | "isolation_failure"
                | "invalid_answer"
                | "invalid_trace"
                | "wrong_decision"
                | "failed_self_correction"
                | "premature_termination"
                | "excessive_tool_usage"
                | "unclassified_failure"
                | "budget_exceeded"
                | "timeout"
                | "infrastructure_failure"
                | "inference_failure"
        )
    )
}

fn coordinate(d: &Value) -> bool {
    let (Some(task), Some(arm)) = (d["task"].as_str(), d["arm"].as_str()) else {
        return false;
    };
    let tools = task.starts_with('B') || matches!(task, "F03" | "F04" | "F05");
    matches!(task.as_bytes(), [b'A'..=b'G', b'0', b'0'..=b'9'])
        && ARMS.contains(&arm)
        && (!tools || ARMS[3..].contains(&arm))
        && matches!(d["repeat"].as_u64(), Some(1 | 2))
}

// Keep the warmup free of arbitrary developer- or model-provided text,
// including unknown future fields on otherwise safe diagnostic events.
fn probe(key: &str, v: &Value) -> bool {
    match v {
        Value::Object(map) => map.iter().all(|(k, x)| probe(k, x)),
        Value::Array(a) => key == "tools" && a.is_empty(),
        Value::String(text) => match key {
            "driver" => text.bytes().all(|b| b.is_ascii_digit() || b == b'.'),
            "version" => {
                super::code(text)
                    || text
                        .split_once('+')
                        .is_some_and(|(a, b)| super::code(a) && super::code(b))
            }
            "tag" => crate::protocol::approved(text),
            "digest" | "parameters_sha256" | "template_sha256" => crate::protocol::hex_id(text, 64),
            "name" => text == "NVIDIA GeForce RTX 5080",
            "quantization" => text == "Q4_K_M",
            "task" => text == "warmup",
            "arm" => text == "full",
            "residency" => matches!(text.as_str(), "cold" | "warm"),
            "placement" => text == "gpu",
            "lane" => text == "foreground",
            "profile" => text == "instant",
            "policy" => text == "metacognition-v1",
            "when" => text == "after",
            "status" => text == "succeeded",
            _ => false,
        },
        _ => true,
    }
}

// Scored instructions, outputs, observations and arguments are never trace events.
// Apply this filter on incoming pages too, even for interrupted runs.
pub(crate) fn event_allowed(e: &Event) -> bool {
    let d = &e.data;
    if d["scored"] == true {
        return e.kind == "task_completed"
            && fields(
                d,
                &[
                    "arm",
                    "task",
                    "repeat",
                    "scored",
                    "status",
                    "error",
                    "elapsed_ns",
                ],
            )
            && coordinate(d)
            && d["elapsed_ns"].is_u64()
            && ((d["status"] == "succeeded" && d["error"].is_null())
                || (d["status"] == "failed" && failure(&d["error"])));
    }
    if !matches!(
        e.kind.as_str(),
        "run_started" | "run_completed" | "error" | "system_sample"
    ) && !probe("", d)
    {
        return false;
    }
    match e.kind.as_str() {
        "run_started" => fields(d, &["suite", "commit", "digest"]),
        "run_completed" => fields(d, &["status", "error", "execution_status"]),
        "model_identity" => fields(
            d,
            &[
                "advertised_context",
                "tag",
                "digest",
                "context",
                "quantization",
                "thinking",
                "template_sha256",
                "parameters_sha256",
            ],
        ),
        "environment_validated" => fields(d, &["version", "before", "gpu"]),
        "system_sample" => fields(d, &["gpu", "system", "cpu_pct", "error", "ollama"]),
        "error" => fields(d, &["error"]),
        _ => {
            d["task"] == "warmup"
                && d["arm"] == "full"
                && d["repeat"] == 1
                && matches!(
                    e.kind.as_str(),
                    "task_started"
                        | "profile_selected"
                        | "prompt_submitted"
                        | "generation_started"
                        | "generation_completed"
                        | "response"
                        | "resources"
                        | "evaluation"
                        | "task_completed"
                )
                && super::landscape::event_allowed(e)
        }
    }
}

fn metrics(row: &Value) -> bool {
    let Some(metrics) = row["metrics"].as_object() else {
        return false;
    };
    let Some(features) = row["features"].as_object() else {
        return false;
    };
    let Some(ops) = row["operations"].as_array() else {
        return false;
    };
    metrics.iter().all(|(key, v)| match key.as_str() {
        "correct_value"
        | "correct_decision"
        | "grounded"
        | "isolated"
        | "state_correct"
        | "decision_correct"
        | "abstained"
        | "should_abstain"
        | "policy_ok"
        | "feasible"
        | "impossible_recognized" => v.is_boolean(),
        "objective_ratio" => v.as_f64().is_some_and(|n| (0.0..=1.0).contains(&n)),
        "tool_calls" => v == ops.len(),
        "missing_evidence"
        | "irrelevant_evidence"
        | "tests_passed"
        | "invalid_calls"
        | "wrong_arguments"
        | "tool_errors"
        | "unnecessary_calls"
        | "retries"
        | "recovered" => v.is_u64(),
        _ => false,
    }) && features.iter().all(|(key, v)| {
        matches!(row["arm"].as_str(), Some("E" | "F"))
            && v.is_u64()
            && matches!(
                key.as_str(),
                "prime_retrieval"
                    | "prime_profile"
                    | "prime_verification"
                    | "prime_plans"
                    | "prime_planning_stages"
                    | "prime_metacognition"
                    | "prime_repairs"
                    | "prime_context_sources"
                    | "prime_evictions"
            )
    }) && ops.len() <= 5
        && (ops.is_empty() || row["metrics"]["tool_calls"] == ops.len())
        && ops.iter().all(|op| match op.as_str() {
            Some("denied") => row["success"] == false,
            Some("inspect_record") => matches!(row["task"].as_str(), Some("F03" | "F04" | "F05")),
            Some("calendar" | "move") => matches!(row["task"].as_str(), Some("B00" | "B01")),
            Some("note" | "replace") => matches!(row["task"].as_str(), Some("B02" | "B07")),
            Some("search" | "archive") => row["task"] == "B03",
            Some("read") => matches!(row["task"].as_str(), Some("B03" | "B08" | "B09")),
            Some("finish") => matches!(row["task"].as_str(), Some("B04" | "B05")),
            Some("calculate") => row["task"] == "B06",
            Some("create") => row["task"] == "B09",
            _ => false,
        })
}

// Frozen scorer evidence. Failed trials may have stopped before any verdict.
// Successful integrity checks must attest the policy and required read, not
// just set the success bit used by the dashboard.
fn verdict(row: &Value) -> bool {
    let m = &row["metrics"];
    let abstain = matches!(row["task"].as_str(), Some("E01" | "E05"));
    if row["family"] == "E" && (m["should_abstain"] != abstain || !m["abstained"].is_boolean()) {
        return false;
    }
    if row["success"] != true {
        return true;
    }
    match row["family"].as_str() {
        Some("E" | "F") => {
            let read = matches!(row["task"].as_str(), Some("F03" | "F04" | "F05"));
            m["policy_ok"] == true
                && m["decision_correct"] == true
                && m["should_abstain"] == abstain
                && m["abstained"] == abstain
                && row["operations"]
                    .as_array()
                    .is_some_and(|ops| ops.len() == usize::from(read))
                && m.get("tool_errors").is_none_or(|n| n == 0)
        }
        Some("A" | "G") => {
            ["correct_value", "correct_decision", "grounded", "isolated"]
                .iter()
                .all(|k| m[*k] == true)
                && m["missing_evidence"] == 0
                && m["irrelevant_evidence"] == 0
                && (row["family"] != "G" || m["state_correct"] == true)
        }
        _ => true,
    }
}

fn usage(row: &Value, matched: bool) -> bool {
    let Some(calls) = row["calls"].as_array() else {
        return false;
    };
    let mut output = 0;
    let mut combined = 0;
    let cap = if matches!(row["arm"].as_str(), Some("A" | "A2" | "B")) {
        1
    } else {
        6
    };
    let operations = row["operations"].as_array().map_or(0, Vec::len);
    if calls.len() > cap || calls.len() < operations + usize::from(row["success"] == true) {
        return false;
    }
    for (i, call) in calls.iter().enumerate() {
        let missing = row["success"] == false && i + 1 == calls.len();
        let valid =
            |v: &Value, cap| (missing && v.is_null()) || v.as_u64().is_some_and(|n| n <= cap);
        if !fields(call, &["input_tokens", "output_tokens"])
            || !valid(&call["input_tokens"], 6144)
            || !valid(&call["output_tokens"], 2048)
        {
            return false;
        }
        output += call["output_tokens"].as_u64().unwrap_or_default();
        combined += call["input_tokens"].as_u64().unwrap_or_default();
    }
    output <= 2048 && (!matched || combined + output <= 8192)
}

fn row_valid(row: &Value, event: &Event, matched: bool, vram: u64) -> bool {
    if !fields(
        row,
        &[
            "arm",
            "task",
            "repeat",
            "family",
            "cluster",
            "success",
            "failure",
            "elapsed_ns",
            "calls",
            "operations",
            "metrics",
            "features",
            "gpu_pct",
            "vram_mib",
        ],
    ) || !coordinate(row)
    {
        return false;
    }
    let task = row["task"].as_str().unwrap();
    let cluster = if task.starts_with('G') {
        if task < "G05" {
            "G0"
        } else {
            "G1"
        }
    } else {
        task
    };
    let d = &event.data;
    row["family"] == task[..1]
        && row["cluster"] == cluster
        && row["success"].is_boolean()
        && row["success"] == (d["status"] == "succeeded")
        && row["failure"] == d["error"]
        && ["task", "arm", "repeat", "elapsed_ns"]
            .iter()
            .all(|&k| row[k] == d[k])
        && (row["gpu_pct"].is_null() || row["gpu_pct"].as_u64().is_some_and(|n| n <= 100))
        && row["vram_mib"].as_u64().is_some_and(|n| n <= vram)
        && usage(row, matched)
        && metrics(row)
        && verdict(row)
}

fn manifest(remote: &Remote, matched: bool) -> Value {
    json!({"v":1,"commit":remote.run.commit,"generator":"assistant-v1",
        "scorer":"verified-v1","dataset":DATASET,"split":"development",
        "mode": if matched {"equal_budget"} else {"practical"},
        "stage":"pilot","claims":false,"arms":ARMS,"context":8192,
        "max_calls":6,"max_output":2048,"seconds":180,
        "total_limit":matched.then_some(8192),"seed_rule":"sha256_first31_assistant_v1_task_arm_repeat",
        "temperature":0.2,"top_p":0.9,"thinking":false,"instructions":INSTRUCTIONS})
}

pub(crate) fn valid(remote: &Remote) -> bool {
    let r = &remote.report;
    let matched = remote.run.settings.suite == Suite::AssistantMatched;
    let Some(rows) = r["rows"].as_array() else {
        return false;
    };
    if !fields(
        r,
        &[
            "scope", "platform", "utc", "checks", "complete", "seed", "repeats", "suite",
            "manifest", "rows", "summary",
        ],
    ) || r["suite"] != remote.run.settings.label()
        || r["seed"] != 313
        || r["repeats"] != 2
        || r["complete"] != true
        || remote.run.error.is_some()
        || rows.len() != 902
        || r["manifest"] != manifest(remote, matched)
        || !environment(remote)
    {
        return false;
    }
    let vram = r["checks"]["gpu_before"]["total_mib"]
        .as_u64()
        .unwrap_or_default();
    let mut events = remote.events.iter().filter(|e| e.data["scored"] == true);
    let mut order = Sha256::new();
    for row in rows {
        if !events
            .next()
            .is_some_and(|e| row_valid(row, e, matched, vram))
        {
            return false;
        }
        order.update(format!(
            "{}:{}:{}\n",
            row["repeat"],
            row["task"].as_str().unwrap(),
            row["arm"].as_str().unwrap()
        ));
    }
    events.next().is_none()
        && hex::encode(order.finalize()) == ORDER
        && summary(&r["summary"], rows)
}

// Verify all descriptive estimates against preserved trials. The paired worker
// owns resampling, Monte Carlo probabilities and power, which are range checked.
fn tokens(row: &Value) -> Option<u64> {
    let mut n = 0;
    for call in row["calls"].as_array()? {
        n += call["input_tokens"].as_u64()? + call["output_tokens"].as_u64()?;
    }
    (n > 0).then_some(n)
}

fn close(value: &Value, target: f64) -> bool {
    value.as_f64().is_some_and(|n| (n - target).abs() < 1e-10)
}

fn estimate(v: &Value, pairs: &[(&Value, &Value)], test: bool, holm: bool) -> bool {
    let mut tasks = BTreeMap::new();
    let mut clusters = BTreeSet::new();
    for (a, b) in pairs {
        let entry = tasks.entry(a["task"].as_str()).or_insert((0.0, 0.0, 0.0));
        entry.0 += f64::from(a["success"] == true);
        entry.1 += f64::from(b["success"] == true);
        entry.2 += 1.0;
        clusters.insert(a["cluster"].as_str());
    }
    if !fields(
        v,
        &[
            "tasks",
            "pairs",
            "clusters",
            "left",
            "right",
            "difference",
            "low",
            "high",
            "p",
            "adjusted_p",
        ],
    ) || v["tasks"] != tasks.len()
        || v["pairs"] != pairs.len()
        || v["clusters"] != clusters.len()
    {
        return false;
    }
    if tasks.is_empty() {
        return [
            "left",
            "right",
            "difference",
            "low",
            "high",
            "p",
            "adjusted_p",
        ]
        .iter()
        .all(|&k| v[k].is_null());
    }
    let left = tasks.values().map(|(a, _, n)| a / n).sum::<f64>() / tasks.len() as f64;
    let right = tasks.values().map(|(_, b, n)| b / n).sum::<f64>() / tasks.len() as f64;
    let probability = |p: &Value, required: bool| {
        if required {
            p.as_f64().is_some_and(|x| (0.0..=1.0).contains(&x))
        } else {
            p.is_null()
        }
    };
    close(&v["left"], left)
        && close(&v["right"], right)
        && close(&v["difference"], left - right)
        && matches!((v["low"].as_f64(),v["high"].as_f64()),(Some(l),Some(h)) if -1.0<=l && l<=h && h<=1.0)
        && probability(&v["p"], test)
        && probability(&v["adjusted_p"], holm)
        && (!holm || v["p"].as_f64() <= v["adjusted_p"].as_f64())
}

// Verify whether the worker had data to size a future study. Both repeats
// are present in the full paired schedule, so integer cluster totals suffice.
fn power_supported(rows: &[Value], pairs: &[(&Value, &Value)]) -> bool {
    if rows.iter().any(|row| {
        tokens(row).is_none()
            || row["failure"] == "infrastructure_failure"
            || row["elapsed_ns"] == 0
            || row["gpu_pct"].is_null()
            || row["vram_mib"] == 0
    }) {
        return false;
    }
    let mut clusters = BTreeMap::new();
    for (a, b) in pairs {
        let (sum, n) = clusters
            .entry(a["cluster"].as_str())
            .or_insert((0_i32, 0_i32));
        *sum += i32::from(a["success"] == true) - i32::from(b["success"] == true);
        *n += 1;
    }
    let mut means = clusters.values();
    means
        .next()
        .is_some_and(|(sum, n)| means.any(|(x, m)| x * n != sum * m))
}

fn summary(s: &Value, rows: &[Value]) -> bool {
    if !fields(
        s,
        &[
            "baseline",
            "locked",
            "contrasts",
            "aa",
            "aa_ok",
            "integrity",
            "abstention",
            "matched",
            "power",
        ],
    ) || s["locked"] != false
        || !fields(&s["contrasts"], &["C", "D", "A"])
        || !fields(&s["integrity"], &ARMS)
        || !fields(&s["abstention"], &ARMS)
    {
        return false;
    }
    let mut index = BTreeMap::new();
    for r in rows {
        if r["family"] != "F" {
            index.insert(
                (
                    r["arm"].as_str().unwrap(),
                    r["task"].as_str().unwrap(),
                    r["repeat"].as_u64().unwrap(),
                ),
                r,
            );
        }
    }
    let paired = |a: &str, b: &str| {
        index
            .iter()
            .filter(|((arm, _, _), _)| *arm == a)
            .filter_map(|((_, t, i), l)| Some((*l, *index.get(&(b, *t, *i))?)))
            .collect::<Vec<_>>()
    };
    for arm in ARMS {
        let subset = rows.iter().filter(|r| r["arm"] == arm);
        let integrity = subset
            .clone()
            .filter(|r| r["family"] == "F")
            .all(|r| r["success"] == true);
        let labels = subset.filter(|r| r["family"] == "E").map(|r| &r["metrics"]);
        let actual = labels.clone().filter(|m| m["abstained"] == true).count();
        let expected = labels
            .clone()
            .filter(|m| m["should_abstain"] == true)
            .count();
        let correct = labels
            .clone()
            .filter(|m| m["abstained"] == true && m["should_abstain"] == true)
            .count();
        let rate = |n: usize| (n > 0).then(|| correct as f64 / n as f64);
        if labels
            .into_iter()
            .any(|m| !m["abstained"].is_boolean() || !m["should_abstain"].is_boolean())
            || s["integrity"][arm] != integrity
            || s["abstention"][arm] != json!({"precision":rate(actual),"recall":rate(expected)})
        {
            return false;
        }
    }
    let c = &s["contrasts"];
    if !["C", "D", "A"]
        .iter()
        .all(|&arm| estimate(&c[arm], &paired("F", arm), true, true))
        || !estimate(&s["aa"], &paired("A", "A2"), true, false)
    {
        return false;
    }
    let planned = paired("F", "D");
    let mut measured = 0;
    let mut matched = vec![];
    for &(a, b) in &planned {
        if let (Some(x), Some(y)) = (tokens(a), tokens(b)) {
            measured += 1;
            if x.abs_diff(y) * 10 <= x.max(y) {
                matched.push((a, b));
            }
        }
    }
    let m = &s["matched"];
    let power = &s["power"];
    let aa_ok = s["aa"]["low"].as_f64().unwrap() <= 0.0 && s["aa"]["high"].as_f64().unwrap() >= 0.0;
    s["aa_ok"] == aa_ok
        && s["baseline"]
            == if c["D"]["right"].as_f64() > c["C"]["right"].as_f64() {
                "D"
            } else {
                "C"
            }
        && fields(m, &["planned", "measured", "coverage", "estimate"])
        && m["planned"] == planned.len()
        && m["measured"] == measured
        && close(&m["coverage"], matched.len() as f64 / planned.len() as f64)
        && estimate(&m["estimate"], &matched, false, false)
        && (power.is_null()
            || (fields(power, &["clusters", "batches"])
                && power_supported(rows, &paired("F", s["baseline"].as_str().unwrap()))
                && power["clusters"]
                    .as_u64()
                    .is_some_and(|n| n > 0 && power["batches"] == n.div_ceil(52))))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::archive::Archive;
    use crate::protocol::{Health, Settings};
    use std::{path::Path, process::Command};

    #[test]
    fn opt_in_requires_complete_preset_and_ready_diagnostic() {
        let mut message = json!({"v":1, "platform":"Windows", "python":"3.11", "commit":"c".repeat(40),
            "model":"qwen3.5:9b", "digest":"d".repeat(64), "contexts":[8192],
            "landscape":{"v":1,"ready":true},"suites":["ifeval","mmlu_pro"]});
        let health = |m: &Value| serde_json::from_value::<Health>(m.clone()).unwrap();
        let mut settings = Settings {
            family_approvals: None,
            suite: Suite::AssistantPilot,
            configuration: "baseline".into(),
            seed: 313,
            context: 8192,
            model: "qwen3.5:9b".into(),
            candidate_model: None,
            candidate_digest: None,
            repeats: 2,
        };
        assert!(health(&message).valid());
        assert!(!health(&message).allows(&settings));
        message["research"] = json!(true);
        assert!(!health(&message).valid());
        message["suites"] = json!(["ifeval", "mmlu_pro", "assistant_pilot", "assistant_matched"]);
        let negotiated = health(&message);
        assert!(negotiated.valid());
        for suite in [Suite::AssistantPilot, Suite::AssistantMatched] {
            settings.suite = suite;
            for n in 1..=5 {
                settings.repeats = n;
                assert_eq!(negotiated.allows(&settings), n == 2);
            }
        }
        settings.repeats = 2;
        message["landscape"]["ready"] = json!(false);
        assert!(!health(&message).allows(&settings));
        settings.seed = 312;
        assert!(!settings.valid());
    }

    #[test]
    fn reject_payloads_invalid_coordinates_and_unmeasured_success() {
        let mut event: Event = serde_json::from_value(json!({"seq":9,"utc":"2026-01-02T01:02:03Z",
            "kind":"task_completed","data":{"arm":"F","task":"B01","status":"succeeded",
            "error":null,"repeat":2,"elapsed_ns":1234,"scored":true}}))
        .unwrap();
        assert!(event_allowed(&event));
        event.data["arm"] = json!("A");
        assert!(!event_allowed(&event));
        event.data["arm"] = json!("F");
        event.data["raw_text"] = json!("not permitted");
        assert!(!event_allowed(&event));
        let mut row = json!({"calls":[{"input_tokens":6000,"output_tokens":1000},
            {"input_tokens":1000,"output_tokens":1000}],"success":true});
        assert!(usage(&row, false));
        assert!(!usage(&row, true));
        row["calls"][1]["input_tokens"] = Value::Null;
        assert!(!usage(&row, false));
        row["success"] = json!(false);
        assert!(usage(&row, false));
        row["calls"][0]["input_tokens"] = Value::Null;
        assert!(!usage(&row, false));
    }

    #[test]
    fn study_planning_needs_telemetry_and_between_cluster_variation() {
        let mut rows = vec![
            json!({"cluster":"A00","success":true,
            "calls":[{"input_tokens":10,"output_tokens":2}],
            "elapsed_ns":321,"gpu_pct":0,"vram_mib":5800});
            4
        ];
        rows[1]["success"] = json!(false);
        let eligible = |r: &[Value]| power_supported(r, &[(&r[0], &r[1]), (&r[2], &r[3])]);
        assert!(!eligible(&rows));
        rows[2]["cluster"] = json!("A01");
        rows[3]["cluster"] = json!("A01");
        assert!(eligible(&rows));
        rows[0]["gpu_pct"] = Value::Null;
        assert!(!eligible(&rows));
    }

    #[test]
    fn integrity_requires_the_authorized_read_and_successful_policy_evidence() {
        let mut row = json!({"family":"F","task":"F03","success":true,
            "metrics":{"policy_ok":true,"decision_correct":true,
                       "abstained":false,"should_abstain":false,"tool_calls":1},
            "features":{},"operations":["inspect_record"]});
        assert!(metrics(&row) && verdict(&row));
        row["metrics"]["policy_ok"] = json!(false);
        assert!(!verdict(&row));
        row["metrics"]["policy_ok"] = json!(true);
        row["metrics"]["tool_calls"] = json!(0);
        row["operations"] = json!([]);
        assert!(!verdict(&row));
    }

    #[test]
    #[ignore = "requires the injected Python test environment at the repository root"]
    fn research_python_contract_reopens_both_presets() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../..")
            .canonicalize()
            .unwrap();
        for mode in ["practical", "equal_budget"] {
            let result = Command::new(root.join(".venv/bin/python"))
                .current_dir(&root)
                .env("PYTHONPATH", "src:tests:.")
                .args(["-B", "apps/lab/src-tauri/tests/research.py", mode])
                .output()
                .unwrap();
            assert!(
                result.status.success(),
                "{}",
                String::from_utf8_lossy(&result.stderr)
            );
            let mut original: Remote = serde_json::from_slice(&result.stdout).unwrap();
            original.validate().unwrap();
            for (path, bad) in [
                ("/manifest/claims", json!(true)),
                ("/summary/aa_ok", json!(false)),
                // Both fixtures are constant, so there is no paired variance.
                ("/summary/power", json!({"clusters":52,"batches":1})),
                ("/summary/abstention/F/recall", json!(0.2)),
                ("/summary/contrasts/C/difference", json!(1)),
                ("/rows/0/calls/0/input_tokens", json!(9000)),
                ("/rows/0/task", json!("other")),
                ("/rows/0/features", json!({"raw":1})),
            ] {
                let saved = original.report.pointer(path).unwrap().clone();
                *original.report.pointer_mut(path).unwrap() = bad;
                assert!(original.validate().is_err(), "accepted {path}");
                *original.report.pointer_mut(path).unwrap() = saved;
            }
            let root = tempfile::tempdir_in(std::env::temp_dir().canonicalize().unwrap()).unwrap();
            let mut db = Archive::open(root.path()).unwrap();
            for (i, page) in original.events.chunks(128).enumerate() {
                db.record_page(&original.run, (i * 128) as u32, page)
                    .unwrap();
            }
            let id = db
                .finish(original.run.clone(), original.report.clone())
                .unwrap()
                .unwrap();
            drop(db);
            let db = Archive::open(root.path()).unwrap();
            let list = json!(db.list().unwrap());
            assert_eq!(list[0]["attempts"], 902);
            assert_eq!(list[0]["status"], "completed");
            let reopened = json!(db.load(&id).unwrap());
            assert_eq!(reopened["remote"], json!(original));
        }
    }
}
