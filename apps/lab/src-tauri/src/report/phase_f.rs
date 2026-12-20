//! Phase F is a development-only protocol. Never infer its schema from a file
//! supplied by the worker. The public catalog pins each allowed ordered run.
use super::landscape::{environment, fields};
use crate::protocol::{Event, Remote};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::sync::LazyLock;

mod estimates;

static CATALOG: LazyLock<Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("phase_f_v1.json")).expect("checked-in development catalog")
});

fn vocabulary(key: &str, item: &Value) -> bool {
    CATALOG[key]
        .as_array()
        .is_some_and(|words| words.contains(item))
}

fn shape(key: &str, item: &Value) -> bool {
    CATALOG[key].as_array().is_some_and(|names| {
        item.as_object().is_some_and(|obj| {
            obj.len() == names.len()
                && names
                    .iter()
                    .all(|name| obj.contains_key(name.as_str().unwrap()))
        })
    })
}

fn known_arm(arm: &Value) -> bool {
    CATALOG["panels"]["all"].as_array().unwrap().contains(arm)
        || arm
            .as_str()
            .and_then(|s| s.strip_prefix("without_"))
            .is_some_and(|component| {
                matches!(
                    component,
                    "memory"
                        | "metacognition"
                        | "planning"
                        | "verification"
                        | "adaptive"
                        | "context"
                        | "recovery"
                        | "tools"
                )
            })
}

pub(crate) fn event_allowed(e: &Event) -> bool {
    let d = &e.data;
    if d["scored"] != true {
        return super::research::event_allowed(e);
    }
    if !known_arm(&d["arm"])
        || !d["task"].as_str().is_some_and(|id| {
            CATALOG["tasks"]
                .get(id)
                .is_some_and(|t| t["family"] == d["family"])
        })
        || !d["total"].as_u64().is_some_and(|n| (1..=1600).contains(&n))
    {
        return false;
    }
    match e.kind.as_str() {
        "task_started" => {
            fields(
                d,
                &[
                    "task",
                    "arm",
                    "family",
                    "total",
                    "repeat",
                    "scored",
                    "restricted",
                ],
            ) && d["restricted"] == true
        }
        "task_completed" => {
            fields(
                d,
                &[
                    "task",
                    "arm",
                    "family",
                    "total",
                    "repeat",
                    "scored",
                    "missing",
                    "gpu_pct",
                    "vram_mib",
                    "status",
                    "error",
                    "elapsed_ns",
                ],
            ) && d["elapsed_ns"].is_u64()
                && d["missing"].is_boolean()
                && d["vram_mib"].as_u64().is_some_and(|n| n <= 32768)
                && (d["gpu_pct"].is_null() || d["gpu_pct"].as_u64().is_some_and(|n| n <= 100))
                && ((d["status"] == "succeeded" && d["error"].is_null())
                    || (d["status"] == "failed" && vocabulary("failures", &d["error"])))
        }
        _ => false,
    }
}

fn method(remote: &Remote) -> Option<(&'static Value, bool)> {
    let s = &remote.run.settings;
    let parts: Vec<_> = s.configuration.split(':').collect();
    let [preset, family, level, panel, mode, budget, depth] = parts[..] else {
        return None;
    };
    let selection = format!("{preset}:{family}:{level}");
    let schedule = format!("{selection}:{panel}:{}", s.repeats);
    let mut m = CATALOG["base"].clone();
    m["commit"] = json!(remote.run.commit);
    m["dataset"] = CATALOG["datasets"].get(&selection)?.clone();
    m["configuration"] = json!(s.configuration);
    m["arms"] = CATALOG["panels"]
        .get(panel)
        .cloned()
        .unwrap_or_else(|| json!(["F", format!("without_{panel}")]));
    m["mode"] = json!(mode);
    if mode == "equal_budget" {
        m["total_limit"] = json!(8192);
    }
    if budget == "compact" {
        m["max_calls"] = json!(4);
        m["max_output"] = json!(1024);
    }
    if m != remote.report["manifest"] {
        return None;
    }
    Some((CATALOG["orders"].get(&schedule)?, depth == "trace"))
}

fn usage(r: &Value, m: &Value) -> Option<bool> {
    let calls = r["calls"].as_array()?;
    let limit = if matches!(r["arm"].as_str()?, "A" | "A2" | "B") {
        1
    } else {
        m["max_calls"].as_u64()?
    };
    if calls.len() as u64 > limit {
        return None;
    }
    let max = m["max_output"].as_u64()?;
    let matched = !m["total_limit"].is_null();
    let (mut total, mut output, mut elapsed) = (0u64, 0u64, 0u64);
    let mut known = true;
    for (i, c) in calls.iter().enumerate() {
        let cap = c["output_cap"].as_u64()?;
        let input = c["input_bound"].as_u64()?;
        let bytes = c["output_bytes"].as_u64()?;
        if !shape("call", c)
            || cap == 0
            || output + cap > max
            || input > 8192 - max
            || (matched && total + input + cap > 8192)
            || [
                "input_tokens",
                "output_tokens",
                "duration_ns",
                "eval_ns",
                "prompt_eval_ns",
                "load_ns",
            ]
            .iter()
            .any(|k| !c[*k].is_null() && !c[*k].is_u64())
        {
            return None;
        }
        elapsed += c["elapsed_ns"].as_u64()?;
        if c["completed"].as_bool()? {
            let x = c["input_tokens"].as_u64()?;
            let y = c["output_tokens"].as_u64()?;
            total += x + y;
            output += y;
            if !c["error"].is_null()
                || x > 8192 - max
                || y > cap
                || bytes > cap
                || (matched && total > 8192)
            {
                return None;
            }
        } else {
            if i + 1 != calls.len() || !vocabulary("errors", &c["error"]) || r["success"] == true {
                return None;
            }
            known = c["input_tokens"].is_u64() && c["output_tokens"].is_u64();
        }
    }
    (elapsed <= r["elapsed_ns"].as_u64()?).then_some(known)
}

fn observations(r: &Value, m: &Value, t: &Value, trace: bool) -> Option<()> {
    let modules = r["modules"].as_array()?;
    let metrics = &r["metrics"];
    let ops = r["operations"].as_array()?;
    let count = metrics["tool_calls"].as_u64()?;
    let errors = metrics["tool_errors"].as_u64()?;
    let success = r["success"] == true;
    if !vocabulary("strategies", &r["strategy"])
        || !modules.iter().all(|v| vocabulary("modules", v))
        || modules.windows(2).any(|p| p[0].as_str() >= p[1].as_str())
        || errors > count
        || count > metrics["proposed_operations"].as_u64()?
        || count >= m["max_calls"].as_u64()?
        || (r["calls"].as_array()?.len() as u64) < count + u64::from(success)
        || (!trace && (!ops.is_empty() || !modules.is_empty()))
        || (trace
            && (ops.len() as u64 != count
                || ops.iter().filter(|op| op["ok"] == false).count() as u64 != errors))
    {
        return None;
    }
    for (k, v) in metrics.as_object()? {
        if !(vocabulary("counts", &json!(k)) && v.is_u64()
            || vocabulary("flags", &json!(k)) && v.is_boolean()
            || k == "absolute_error"
                && v.as_f64()
                    .is_some_and(|x| (0.0..9007199254740992.0).contains(&x)))
        {
            return None;
        }
    }
    for op in ops {
        let ok = op["ok"].as_bool()?;
        if !fields(op, &["ok", "op", "error"])
            || !(t["tools"].as_array()?.contains(&op["op"])
                || op["op"] == "denied" && op["error"] == "not_allowed")
            || (if ok {
                !op["error"].is_null()
            } else {
                !vocabulary("op_errors", &op["error"])
            })
            || (matches!(op["error"].as_str(), Some("denied" | "not_allowed"))
                && r["failure"] != "authorization_violation")
        {
            return None;
        }
    }
    if success
        && (metrics["grounded"] != true
            || metrics["missing_evidence"] != 0
            || metrics["irrelevant_evidence"] != 0
            || metrics["plan_feasible"] == false
            || metrics["tests_passed"] != metrics["tests_total"])
    {
        return None;
    }
    Some(())
}

fn row(
    r: &Value,
    start: &Event,
    end: &Event,
    total: usize,
    report: &Value,
    trace: bool,
) -> Option<()> {
    let t = CATALOG["tasks"].get(r["task"].as_str()?)?;
    let m = &report["manifest"];
    let event = &end.data;
    let success = &r["success"];
    let error = &r["failure"];
    let unknown = matches!(
        error.as_str(),
        Some("inference_failure" | "missing_telemetry" | "infrastructure_interruption")
    );
    let missing = unknown
        || !usage(r, m)?
        || r["gpu_pct"].is_null()
        || r["vram_mib"] == 0
        || r["elapsed_ns"] == 0;
    if !shape("row", r)
        || start.kind != "task_started"
        || end.kind != "task_completed"
        || ["task", "family", "arm", "repeat"]
            .iter()
            .any(|k| r[*k] != start.data[*k] || r[*k] != event[*k])
        || ["cluster", "family", "variant", "parameters", "difficulty"]
            .iter()
            .any(|k| r[*k] != t[*k])
        || ["gpu_pct", "vram_mib", "elapsed_ns", "missing"]
            .iter()
            .any(|k| r[*k] != event[*k])
        || start.data["total"] != total
        || event["total"] != total
        || event["error"] != *error
        || (!success.is_boolean() && !success.is_null())
        || success.is_null() != unknown
        || (success == true) != (event["status"] == "succeeded")
        || r["missing"] != missing
        || !r["integrity"].is_boolean()
        || (success == true && r["integrity"] != true)
        || (error == "authorization_violation" && r["integrity"] != false)
        || r["vram_mib"].as_u64()? > report["checks"]["gpu_before"]["total_mib"].as_u64()?
    {
        return None;
    }
    observations(r, m, t, trace)
}

pub(crate) fn valid(remote: &Remote) -> bool {
    let r = &remote.report;
    let Some(rows) = r["rows"].as_array() else {
        return false;
    };
    let Some((expected, trace)) = method(remote) else {
        return false;
    };
    if !fields(
        r,
        &[
            "scope", "platform", "utc", "complete", "checks", "suite", "seed", "repeats",
            "manifest", "rows", "summary",
        ],
    ) || r["complete"] != true
        || r["suite"] != "phase_f"
        || r["seed"] != 313
        || r["repeats"] != remote.run.settings.repeats
        || remote.run.error.is_some()
        || rows.is_empty()
        || rows.len() > 1600
        || !environment(remote)
    {
        return false;
    }
    let mut events = remote.events.iter().filter(|e| e.data["scored"] == true);
    let mut order = Sha256::new();
    for trial in rows {
        let (Some(start), Some(end)) = (events.next(), events.next()) else {
            return false;
        };
        if row(trial, start, end, rows.len(), r, trace).is_none() {
            return false;
        }
        order.update(format!(
            "{}:{}:{}\n",
            trial["repeat"],
            trial["task"].as_str().unwrap(),
            trial["arm"].as_str().unwrap()
        ));
    }
    events.next().is_none()
        && expected == &hex::encode(order.finalize())
        && estimates::summary(&r["summary"], rows)
}

#[cfg(test)]
mod tests;
