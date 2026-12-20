//! Closed smoke-v1 reports from the paired agent. The manifest selects no
//! executable code. Its complete contents must match a known local preset.
use super::{Checks, Snapshot};
use crate::protocol::{Event, Remote, Suite};
use serde::{de::DeserializeOwned, Serialize};
use serde_json::{json, Value};

const ADAPTERS: &str = include_str!("../../../../../benchmarks/standardized/manifests.json");

fn cases(suite: Suite) -> &'static [(&'static str, &'static str)] {
    match suite {
        Suite::Ifeval => &[
            ("ifeval_1001", "punctuation"),
            ("ifeval_1005", "detectable_content"),
            ("ifeval_1012", "combination"),
            ("ifeval_1094", "detectable_format"),
        ],
        Suite::MmluPro => &[
            ("mmlu_pro_2", "math"),
            ("mmlu_pro_4", "math"),
            ("mmlu_pro_12", "physics"),
            ("mmlu_pro_13", "physics"),
        ],
        _ => &[],
    }
}

// Applied to each page before persistence or IPC, including failed runs.
pub(crate) fn event_allowed(e: &Event) -> bool {
    let d = &e.data;
    if d.get("task").is_some()
        && !((d["task"] == "warmup" && d["scored"] == false)
            || (d["scored"] == true && (d["arm"] == "bare" || d["arm"] == "full")))
    {
        return false;
    }
    let restricted = |extra: &[&str]| {
        d["restricted"] == true
            && d.as_object().is_some_and(|obj| {
                obj.keys().all(|key| {
                    matches!(
                        key.as_str(),
                        "task" | "arm" | "repeat" | "scored" | "lane" | "restricted"
                    ) || extra.contains(&key.as_str())
                })
            })
    };
    match e.kind.as_str() {
        "task_started" | "response" => restricted(&[]),
        "prompt_submitted" => {
            restricted(&[
                "tools",
                "model_round",
                "input_bound_bytes",
                "context_budget",
                "background_bytes",
                "tool_result_bytes",
                "truncation_allowed",
            ]) && d["tools"] == json!([])
        }
        "tool_proposed" | "tool_executed" | "tool_verified" => false,
        "task_completed" => d["tool_calls"] == 0,
        "run_completed" => d.get("execution_status").is_some(),
        _ => true,
    }
}

pub(super) fn fields(value: &Value, keys: &[&str]) -> bool {
    value
        .as_object()
        .is_some_and(|obj| obj.len() == keys.len() && keys.iter().all(|key| obj.contains_key(*key)))
}

// Reuse qualification's typed measurements. Round-tripping rejects both
// omitted counters and extra fields before the original JSON is archived.
fn projection<T: DeserializeOwned + Serialize>(value: &Value) -> Option<T> {
    let typed = T::deserialize(value).ok()?;
    (serde_json::to_value(&typed).ok()? == *value).then_some(typed)
}

pub(super) fn environment(remote: &Remote) -> bool {
    let c = &remote.report["checks"];
    let Some(checks) = projection::<Checks>(c) else {
        return false;
    };
    let Some(gpu) = &checks.gpu_before else {
        return false;
    };
    let Some(ram) = &checks.system_before else {
        return false;
    };
    let Some(warmup) = &checks.warmup else {
        return false;
    };
    let has = |kind: &str, matches: &dyn Fn(&Value) -> bool| {
        let mut events = remote.events.iter().filter(|e| e.kind == kind);
        events.next().is_some_and(|e| matches(&e.data)) && events.next().is_none()
    };
    checks.valid()
        && checks.version.as_deref().is_some_and(|v| !v.is_empty())
        && checks.before.as_ref().is_some_and(|p| {
            p.residency == "cold"
                || (p.placement.as_deref() == Some("gpu")
                    && p.size == p.size_vram
                    && p.size
                        .is_some_and(|n| n <= (u64::from(gpu.total_mib - gpu.free_mib) + 1) << 20))
        })
        && checks.model.is_some()
        && (15000..=16384).contains(&gpu.total_mib)
        && gpu.free_mib > 0
        && ram.available_bytes > 0
        && !warmup.timing.rounds.is_empty()
        && remote.events.iter().any(|e| {
            e.kind == "task_completed"
                && e.data["task"] == "warmup"
                && e.data["scored"] == false
                && e.data["status"] == "succeeded"
                && e.data["elapsed_ns"] == warmup.timing.elapsed_ns
        })
        && snapshot(&c["resident"], c)
        && has("model_identity", &|d| {
            d["advertised_context"].as_u64().is_some_and(|n| n >= 8192)
                && c["model"]
                    .as_object()
                    .is_some_and(|m| m.iter().all(|(k, v)| d[k] == *v))
        })
        && has("environment_validated", &|d| {
            d["gpu"] == c["gpu_before"]
                && d["version"] == c["version"]
                && d["before"] == c["before"]
        })
}

fn snapshot(v: &Value, checks: &Value) -> bool {
    let Some(sample) = projection::<Snapshot>(v) else {
        return false;
    };
    let gpu = &sample.gpu;
    let p = &sample.provider;
    sample.valid()
        && gpu.free_mib > 0
        && checks["gpu_before"]["driver"] == gpu.driver
        && checks["gpu_before"]["total_mib"] == gpu.total_mib
        && checks["system_before"]["total_bytes"] == sample.system.total_bytes
        && sample.system.available_bytes > 0
        && p.placement.as_deref() == Some("gpu")
        && p.context_length == Some(8192)
        && p.size == p.size_vram
        && p.size
            .is_some_and(|n| n <= (u64::from(gpu.total_mib - gpu.free_mib) + 1) << 20)
}

fn call_valid(call: &Value) -> bool {
    const COUNTERS: [&str; 6] = [
        "input_tokens",
        "output_tokens",
        "duration_ns",
        "eval_ns",
        "load_ns",
        "prompt_eval_ns",
    ];
    let completed = call["completed"] == true;
    call["completed"].is_boolean()
        && call
            .as_object()
            .is_some_and(|c| c.len() == COUNTERS.len() + 1)
        && COUNTERS.iter().all(|k| {
            call.get(*k)
                .is_some_and(|v| v.is_null() || (completed && v.is_u64()))
        })
        && call["input_tokens"].as_u64().is_none_or(|n| n <= 6144)
        && call["output_tokens"].as_u64().is_none_or(|n| n <= 2048)
}

fn usage_allowed(calls: &[Value], arm: &str, succeeded: bool) -> bool {
    if calls.len() > (if arm == "bare" { 1 } else { 2 }) || (succeeded && calls.is_empty()) {
        return false;
    }
    let mut remaining = 2048;
    for (i, call) in calls.iter().enumerate() {
        let output = call["output_tokens"].as_u64();
        if !call_valid(call)
            || (succeeded && call["completed"] != true)
            || output.is_some_and(|n| n > remaining)
            || (i + 1 < calls.len() && output.is_none_or(|n| n == remaining))
        {
            return false;
        }
        remaining -= output.unwrap_or(0);
    }
    true
}

fn valid_row(row: &Value, suite: Suite, index: usize, checks: &Value) -> bool {
    let tasks = cases(suite);
    let task = index / 2 % tasks.len();
    let trial = index / (tasks.len() * 2);
    let arm = ["bare", "full"][(index + task + trial) % 2];
    let Some(calls) = row["calls"].as_array() else {
        return false;
    };
    let Some(elapsed) = row["elapsed_ns"].as_u64() else {
        return false;
    };
    let s = &row["scores"];
    let ok = row["status"] == "succeeded";
    fields(
        row,
        &[
            "arm",
            "repeat",
            "task",
            "category",
            "status",
            "error",
            "elapsed_ns",
            "first_token_ns",
            "first_visible_ns",
            "before",
            "after",
            "scores",
            "calls",
        ],
    ) && row["task"] == tasks[task].0
        && row["category"] == tasks[task].1
        && row["arm"] == arm
        && row["repeat"] == trial + 1
        && matches!(
            row["status"].as_str(),
            Some("succeeded" | "failed" | "blocked" | "cancelled")
        )
        // Mirror benchmarks.landscape.TURN_ERRORS. Infrastructure failures
        // cannot masquerade as a completed smoke schedule.
        && (row["error"].is_null()
            || (!ok
                && matches!(
                    row["error"].as_str(),
                    Some(
                        "empty_response"
                            | "output_limit"
                            | "context_limit"
                            | "generation_limit"
                            | "invalid_tool_call"
                            | "step_limit"
                            | "missing_calculation"
                            | "unverified_calculation"
                            | "missing_comparison"
                            | "wrong_comparison"
                            | "unverified_action"
                            | "hidden_content"
                            | "missing_usage"
                    )
                )))
        && ["first_token_ns", "first_visible_ns"]
            .iter()
            .all(|&k| row[k].is_null() || row[k].as_u64().is_some_and(|n| n <= elapsed))
        && snapshot(&row["before"], checks)
        && snapshot(&row["after"], checks)
        && (!ok || row["first_visible_ns"].is_u64())
        && row["first_visible_ns"]
            .as_u64()
            .is_none_or(|n| row["first_token_ns"].as_u64().is_some_and(|t| t <= n))
        && usage_allowed(calls, arm, ok)
        && fields(s, &["strict", "loose", "correct"])
        && if !ok {
            s == &json!({"strict":null, "loose":null, "correct":null})
        } else if suite == Suite::Ifeval {
            s["strict"].is_boolean()
                && s["loose"].is_boolean()
                && !(s["strict"] == true && s["loose"] == false)
                && s["correct"].is_null()
        } else {
            s["strict"].is_null() && s["loose"].is_null() && s["correct"].is_boolean()
        }
}

fn totals_match(calls: &[Value], d: &Value) -> bool {
    let total = |key: &str| -> Option<u64> {
        if calls.is_empty() {
            return None;
        }
        calls.iter().map(|call| call[key].as_u64()).sum()
    };
    let input = total("input_tokens");
    let output = total("output_tokens");
    let combined = input.zip(output).map(|(a, b)| a + b);
    d["input_tokens"] == json!(input)
        && d["output_tokens"] == json!(output)
        && d["total_tokens"] == json!(combined)
}

// Reconcile each attempted generation, including unfinished requests. Compare
// Ollama duration with total_ns, never with the host's elapsed_ns timer.
fn trace_matches(events: &[Event], rows: &[Value], primary: &str) -> bool {
    let mut timeline = events.iter().filter(|e| {
        e.data["scored"] == true
            && matches!(
                e.kind.as_str(),
                "task_started"
                    | "resources"
                    | "prompt_submitted"
                    | "generation_started"
                    | "generation_completed"
                    | "evaluation"
                    | "task_completed"
            )
    });
    for row in rows {
        let mut next = |kind: &str| {
            timeline
                .next()
                .filter(|e| {
                    e.kind == kind
                        && ["task", "arm", "repeat"]
                            .iter()
                            .all(|&k| e.data[k] == row[k])
                })
                .map(|e| &e.data)
        };
        let sampled = |d: &Value, when: &str| {
            d["when"] == when
                && ["gpu", "provider", "system"]
                    .iter()
                    .all(|&k| d[k] == row[when][k])
        };
        if next("task_started").is_none()
            || !next("resources").is_some_and(|d| sampled(d, "before"))
        {
            return false;
        }
        let Some(calls) = row["calls"].as_array() else {
            return false;
        };
        for (i, call) in calls.iter().enumerate() {
            if !next("prompt_submitted")
                .is_some_and(|d| d["model_round"] == i + 1 && d["truncation_allowed"] == false)
                || !next("generation_started").is_some_and(|d| d["model_round"] == i + 1)
            {
                return false;
            }
            if call["completed"] == true
                && !next("generation_completed").is_some_and(|d| {
                    d["model_round"] == i + 1
                        && d["total_ns"] == call["duration_ns"]
                        && [
                            "input_tokens",
                            "output_tokens",
                            "eval_ns",
                            "load_ns",
                            "prompt_eval_ns",
                        ]
                        .iter()
                        .all(|&k| d[k] == call[k])
                })
            {
                return false;
            }
        }
        let scores = &row["scores"];
        let mut expected = scores.clone();
        if let Some(obj) = expected.as_object_mut() {
            obj.retain(|_, v| !v.is_null());
        }
        if !next("resources").is_some_and(|d| sampled(d, "after"))
            || !next("evaluation")
                .is_some_and(|d| d["scores"] == expected && d["correct"] == scores[primary])
            || !next("task_completed").is_some_and(|d| {
                d["correct"] == scores[primary]
                    && totals_match(calls, d)
                    && [
                        "status",
                        "error",
                        "elapsed_ns",
                        "first_token_ns",
                        "first_visible_ns",
                    ]
                    .iter()
                    .all(|&k| d[k] == row[k])
            })
        {
            return false;
        }
    }
    timeline.next().is_none()
}

pub(crate) fn valid(remote: &Remote) -> bool {
    let r = &remote.report;
    let s = &remote.run.settings;
    let Some(rows) = r["rows"].as_array() else {
        return false;
    };
    let Some(last) = remote.events.last() else {
        return false;
    };
    let Ok(adapters) = serde_json::from_str::<Value>(ADAPTERS) else {
        return false;
    };
    let adapter = &adapters[s.label()];
    let manifest = json!({
        "v":1, "commit":remote.run.commit, "adapter":adapter, "arms":["bare","full"],
        "tools":false, "retrieval":false, "context":s.context, "output_tokens":2048,
        "input_bound_bytes":6144, "output_byte_policy":"remaining_output_tokens_per_call",
        "bare_max_calls":1,
        "max_calls":2, "seconds":180, "temperature":null, "top_p":null, "thinking":false,
        "order":"paired-alternating", "controller":"metacognitive"
    });
    let primary = if s.suite == Suite::Ifeval {
        "strict"
    } else {
        "correct"
    };
    let successes = rows
        .iter()
        .filter(|row| row["status"] == "succeeded")
        .count();
    let misses = rows
        .iter()
        .filter(|row| row["scores"][primary] == false)
        .count();
    let expected = cases(s.suite).len() * 2 * usize::from(s.repeats);
    fields(
        r,
        &[
            "scope", "platform", "utc", "checks", "complete", "seed", "repeats", "suite",
            "manifest", "rows",
        ],
    ) && remote.run.error.is_none()
        && r["suite"] == s.label()
        && r["seed"] == s.seed
        && r["repeats"] == s.repeats
        && r["complete"] == true
        && adapter.is_object()
        && r["manifest"] == manifest
        && rows.len() == expected
        && environment(remote)
        && rows
            .iter()
            .enumerate()
            .all(|(i, row)| valid_row(row, s.suite, i, &r["checks"]))
        && trace_matches(&remote.events, rows, primary)
        && last.data["execution_status"] == "completed"
        && last.data["outcomes"]
            == json!({
                "scheduled":expected, "captured":expected, "runtime_successes":successes,
                "runtime_failures":expected - successes, "evaluation_misses":misses,
            })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn calls_share_output_budget_and_missing_usage_stays_unknown() {
        let call = json!({"completed":true,"input_tokens":20,"output_tokens":1024,
            "duration_ns":null,"load_ns":null,"eval_ns":null,"prompt_eval_ns":null});
        let mut pair = [call.clone(), call];
        assert!(!usage_allowed(&pair, "bare", true));
        assert!(usage_allowed(&pair, "full", true));
        let mut expected = json!({"input_tokens":40, "output_tokens":2048, "total_tokens":2088});
        assert!(totals_match(&pair, &expected));
        pair[1]["output_tokens"] = json!(1025);
        assert!(!usage_allowed(&pair, "full", true));
        pair[1]["output_tokens"] = Value::Null;
        assert!(!totals_match(&pair, &expected));
        expected["output_tokens"] = Value::Null;
        expected["total_tokens"] = Value::Null;
        assert!(totals_match(&pair, &expected));
        pair.reverse();
        assert!(!usage_allowed(&pair, "full", true));
    }
}
