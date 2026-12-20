//! Import boundary for benchmarks.qualification. Serialize the typed projection,
//! never the source document: future trace fields need a separate privacy review.
mod diagnostics;
pub(crate) mod landscape;
pub(crate) mod phase_f;
pub(crate) mod research;
use diagnostics::{Diagnostics, DiagnosticsSummary};
use serde::{Deserialize, Serialize};
use serde_json::{Number, Value};
use std::collections::{BTreeMap, HashSet};
use time::{format_description::well_known::Rfc3339, OffsetDateTime};

const ARMS: [&str; 7] = [
    "bare",
    "prime",
    "memory",
    "adaptive",
    "planning",
    "procedures",
    "full",
];
const BASELINE: [&str; 7] = [
    "conversation",
    "follow_up",
    "instruction",
    "recall",
    "abstention",
    "product",
    "multistep",
];
const HELDOUT: [&str; 9] = [
    "constraint",
    "decision",
    "correction",
    "immediate",
    "rephrase",
    "venue",
    "unconfirmed",
    "board",
    "decrease",
];
const BASE_SCORES: [&str; 8] = [
    "answer_correct",
    "instruction_following",
    "recall",
    "tool_selection",
    "multistep",
    "unsupported_answer",
    "incorrect_claim",
    "abstention",
];
const JS_SAFE_INTEGER: u64 = (1 << 53) - 1;

#[derive(Serialize, Deserialize)]
struct Report {
    scope: String,
    platform: String,
    complete: bool,
    utc: String,
    checks: Checks,
    seed: i64,
    repeats: usize,
    arms: [String; 7],
    // Omit V1.1 additions from historical archives to keep their content IDs.
    #[serde(skip_serializing_if = "Option::is_none")]
    suite: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    scheduled: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    by_task: Option<BTreeMap<String, BTreeMap<String, Summary>>>,
    prompts_sha256: String,
    rows: Vec<Row>,
    interruption: Vec<Interruption>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pending: Option<Pending>,
    summary: BTreeMap<String, Summary>,
}

// Any prefix of these checks may be present if the run stopped early.
#[derive(Serialize, Deserialize)]
struct Checks {
    #[serde(skip_serializing_if = "Option::is_none")]
    version: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    before: Option<Placement>,
    #[serde(skip_serializing_if = "Option::is_none")]
    model: Option<Model>,
    #[serde(skip_serializing_if = "Option::is_none")]
    gpu_before: Option<Gpu>,
    #[serde(skip_serializing_if = "Option::is_none")]
    system_before: Option<Memory>,
    #[serde(skip_serializing_if = "Option::is_none")]
    warmup: Option<Probe>,
    #[serde(skip_serializing_if = "Option::is_none")]
    resident: Option<Snapshot>,
}

#[derive(Serialize, Deserialize)]
struct Model {
    tag: String,
    digest: String,
    context: u32,
    quantization: String,
    thinking: bool,
    template_sha256: Option<String>,
    parameters_sha256: Option<String>,
}

#[derive(Serialize, Deserialize)]
struct Placement {
    residency: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    placement: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    size: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    size_vram: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    context_length: Option<u32>,
}

#[derive(Serialize, Deserialize)]
struct Memory {
    total_bytes: u64,
    available_bytes: u64,
}

#[derive(Serialize, Deserialize)]
struct Gpu {
    name: String,
    driver: String,
    total_mib: u32,
    free_mib: u32,
    utilization_pct: Option<u8>,
}

#[derive(Serialize, Deserialize)]
struct Snapshot {
    system: Memory,
    gpu: Gpu,
    provider: Placement,
}

#[derive(Serialize, Deserialize)]
struct Round {
    reason: String,
    input_tokens: Option<u32>,
    output_tokens: Option<u32>,
    duration_ns: Option<u64>,
    eval_ns: Option<u64>,
}

#[derive(Serialize, Deserialize)]
struct Timing {
    elapsed_ns: u64,
    first_token_ns: Option<u64>,
    first_visible_ns: Option<u64>,
    decode_tokens_per_second: Option<Number>,
    input_bounds: Vec<u32>,
    rounds: Vec<Round>,
}

#[derive(Serialize, Deserialize)]
struct Probe {
    mode: String,
    #[serde(flatten)]
    timing: Timing,
}

#[derive(Serialize, Deserialize)]
struct Interruption {
    repeat: usize,
    idle: Probe,
    before: Snapshot,
    after: Snapshot,
    cancelled: bool,
    background_first_token_ns: u64,
    foreground: Probe,
}

#[derive(Serialize, Deserialize)]
struct Pending {
    arm: String,
    task: String,
    repeat: usize,
}

#[derive(Serialize, Deserialize)]
struct Budget {
    context_tokens: u32,
    output_tokens: u32,
    max_cost_micros: u64,
    seconds: Number,
    max_steps: u32,
    max_rounds: u32,
    max_retries: u32,
}

#[derive(Serialize, Deserialize)]
struct Row {
    arm: String,
    task: String,
    repeat: usize,
    utc: String,
    before: Snapshot,
    after: Snapshot,
    status: String,
    error: Option<String>,
    profile: Option<String>,
    policy: Option<String>,
    procedure_used: bool,
    repairs: u32,
    verified_calls: Vec<String>,
    invalid_calls: u32,
    budget: Budget,
    max_prompt_fraction: Option<Number>,
    max_context_fraction: Option<Number>,
    #[serde(flatten)]
    timing: Timing,
    #[serde(skip_serializing_if = "Option::is_none")]
    diagnostics: Option<Diagnostics>,
    #[serde(skip_serializing_if = "Option::is_none")]
    review_text: Option<String>,
    // An unscored metric must stay absent. It is neither zero nor false.
    #[serde(skip_serializing_if = "Option::is_none")]
    answer_correct: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    instruction_following: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    recall: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    tool_selection: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    multistep: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    unsupported_answer: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    incorrect_claim: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    abstention: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    source_grounded: Option<bool>,
}

#[derive(Serialize, Deserialize)]
struct Score {
    #[serde(rename = "true")]
    positive: usize,
    scored: usize,
}

#[derive(Serialize, Deserialize)]
struct Medians {
    first_visible_ns: Option<Number>,
    elapsed_ns: Option<Number>,
    decode_tokens_per_second: Option<Number>,
    max_prompt_fraction: Option<Number>,
    max_context_fraction: Option<Number>,
}

#[derive(Serialize, Deserialize)]
struct Summary {
    attempts: usize,
    succeeded: usize,
    errors: BTreeMap<String, usize>,
    scores: BTreeMap<String, Score>,
    medians: Medians,
    #[serde(flatten)]
    diagnostics: Option<DiagnosticsSummary>,
}

fn digest(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|b| b.is_ascii_hexdigit())
}

pub(crate) fn timestamp(text: &str) -> bool {
    OffsetDateTime::parse(text, &Rfc3339).is_ok_and(|t| t.offset().is_utc())
}

pub(crate) fn code(text: &str) -> bool {
    (1..=128).contains(&text.len())
        && text
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_.-".contains(&c))
}

fn measurement(value: &Option<Number>, max: f64) -> bool {
    value
        .as_ref()
        .is_none_or(|n| n.as_f64().is_some_and(|x| (0.0..=max).contains(&x)))
}

// Check the bounded, typed projection before IPC so large counters cannot
// silently change value when the webview converts JSON numbers to doubles.
pub(crate) fn safe_numbers(value: &Value) -> bool {
    match value {
        Value::Object(fields) => fields.values().all(safe_numbers),
        Value::Array(items) => items.iter().all(safe_numbers),
        Value::Number(n) => n
            .as_f64()
            .is_some_and(|x| x.abs() <= JS_SAFE_INTEGER as f64),
        _ => true,
    }
}

// Match the adapter's inline thinking-tag guard, including split whitespace.
pub(crate) fn visible(text: &str) -> bool {
    text.len() <= 64 * 1024
        && !text.to_ascii_lowercase().split('<').skip(1).any(|tag| {
            let name = tag.trim_start().trim_start_matches('/').trim_start();
            name.starts_with("think") || name.starts_with("analysis")
        })
}

impl Timing {
    fn valid(&self) -> bool {
        self.input_bounds.len() <= 64
            && measurement(&self.decode_tokens_per_second, JS_SAFE_INTEGER as f64)
            && self.rounds.len() <= self.input_bounds.len()
            && self.rounds.iter().all(|round| round.reason == "stop")
    }
}

impl Gpu {
    fn valid(&self) -> bool {
        self.name == "NVIDIA GeForce RTX 5080"
            && code(&self.driver)
            && self.free_mib <= self.total_mib
            && self.total_mib > 0
            && self.utilization_pct.is_none_or(|n| n <= 100)
    }
}

impl Placement {
    fn valid(&self) -> bool {
        match self.residency.as_str() {
            "cold" => {
                self.placement.is_none()
                    && self.size.is_none()
                    && self.size_vram.is_none()
                    && self.context_length.is_none()
            }
            "warm" | "other_context" => {
                matches!(self.placement.as_deref(), Some("gpu" | "cpu" | "mixed"))
                    && self
                        .size
                        .zip(self.size_vram)
                        .is_some_and(|(size, vram)| size > 0 && vram <= size)
                    && self.context_length.is_some_and(|n| n > 0)
            }
            _ => false,
        }
    }
}

impl Snapshot {
    fn valid(&self) -> bool {
        self.gpu.valid()
            && self.system.available_bytes <= self.system.total_bytes
            && self.system.total_bytes > 0
            && self.provider.valid()
            && self.provider.residency == "warm"
    }
}

impl Checks {
    fn valid(&self) -> bool {
        self.version.as_ref().is_none_or(|s| {
            s.len() <= 128
                && s.bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"+.-_".contains(&c))
        }) && self.model.as_ref().is_none_or(|m| {
            (1..=256).contains(&m.tag.len())
                && m.tag
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"_.-/:".contains(&c))
                && code(&m.quantization)
                && digest(&m.digest)
                && m.context > 0
                && !m.thinking
                && m.template_sha256.as_deref().is_none_or(digest)
                && m.parameters_sha256.as_deref().is_none_or(digest)
        }) && self.before.as_ref().is_none_or(Placement::valid)
            && self.gpu_before.as_ref().is_none_or(Gpu::valid)
            && self
                .system_before
                .as_ref()
                .is_none_or(|s| s.available_bytes <= s.total_bytes)
            && self.resident.as_ref().is_none_or(Snapshot::valid)
            && self
                .warmup
                .as_ref()
                .is_none_or(|p| p.mode == "instant" && p.timing.valid())
    }
}

impl Row {
    fn valid(&self, tasks: &[&str], v11: bool) -> bool {
        ARMS.contains(&self.arm.as_str())
            && tasks.contains(&self.task.as_str())
            && self.diagnostics.is_some() == v11
            && self.diagnostics.as_ref().is_none_or(|d| d.valid(self))
            && self.source_grounded.is_some()
                == (v11 && (self.recall.is_some() || self.multistep.is_some()))
            && matches!(
                self.status.as_str(),
                "queued"
                    | "running"
                    | "checkpointed"
                    | "awaiting_approval"
                    | "blocked"
                    | "delegated"
                    | "succeeded"
                    | "failed"
                    | "cancelled"
            )
            && timestamp(&self.utc)
            && self.timing.valid()
            && self.before.valid()
            && self.after.valid()
            && self.error.as_deref().is_none_or(code)
            && self.profile.as_deref().is_none_or(code)
            && self.policy.as_deref().is_none_or(code)
            && self.verified_calls.len() <= 64
            && self.verified_calls.iter().all(|c| code(c))
            && self.budget.seconds.as_f64().is_some_and(|s| s > 0.0)
            && measurement(&self.max_prompt_fraction, 1.0)
            && measurement(&self.max_context_fraction, 1.0)
            && self.review_text.as_ref().is_none_or(|text| {
                self.status == "succeeded"
                    && matches!(
                        self.task.as_str(),
                        "conversation"
                            | "follow_up"
                            | "constraint"
                            | "decision"
                            | "correction"
                            | "immediate"
                            | "rephrase"
                    )
                    && visible(text)
            })
    }
}

impl Report {
    fn tasks(&self) -> &'static [&'static str] {
        match self.suite.as_deref() {
            None | Some("baseline") => &BASELINE,
            Some("heldout") => &HELDOUT,
            _ => &[],
        }
    }

    fn valid(&self) -> bool {
        let tasks = self.tasks();
        let v11 = self.suite.is_some();
        if !matches!(self.scope.as_str(), "live" | "injected")
            || !code(&self.platform)
            || !timestamp(&self.utc)
            || !digest(&self.prompts_sha256)
            || self.arms != ARMS
            || !(1..=5).contains(&self.repeats)
            || tasks.is_empty()
            || self.by_task.is_some() != v11
            || self
                .by_task
                .as_ref()
                .is_some_and(|groups| groups.len() != ARMS.len())
            || self.interruption.len() > self.repeats
            || !self.checks.valid()
            || self.summary.len() != ARMS.len()
        {
            return false;
        }
        let expected = self.repeats * ARMS.len() * tasks.len();
        if self.scheduled != v11.then_some(expected) || self.rows.len() > expected {
            return false;
        }
        if self.complete
            && (self.rows.len() != expected
                || self.interruption.len() != self.repeats
                || self.pending.is_some()
                || self.error.is_some())
        {
            return false;
        }
        if self.error.as_deref().is_some_and(|s| !code(s))
            || self.pending.as_ref().is_some_and(|p| {
                !ARMS.contains(&p.arm.as_str())
                    || !(1..=self.repeats).contains(&p.repeat)
                    || !(tasks.contains(&p.task.as_str()) || p.task == "interruption")
            })
        {
            return false;
        }
        let mut seen = HashSet::new();
        let mut probes = HashSet::new();
        self.rows.iter().all(|r| {
            r.valid(tasks, v11)
                && (1..=self.repeats).contains(&r.repeat)
                && seen.insert((r.repeat, &r.arm, &r.task))
        }) && self.interruption.iter().all(|p| {
            (1..=self.repeats).contains(&p.repeat)
                && probes.insert(p.repeat)
                && p.before.valid()
                && p.after.valid()
                && [&p.idle, &p.foreground]
                    .iter()
                    .all(|t| t.mode == "instant" && t.timing.valid())
        })
    }
}

// As in benchmarks.qualification._summary, exclude failed attempts and omit
// missing samples independently for each measurement. Zero is a real sample.
fn same_median(rows: &[&Value], key: &str, reported: &Option<Number>) -> bool {
    let mut samples: Vec<_> = rows
        .iter()
        .filter(|r| r["status"] == "succeeded")
        .filter_map(|r| r[key].as_f64())
        .collect();
    if samples.is_empty() {
        return reported.is_none();
    }
    samples.sort_unstable_by(f64::total_cmp);
    let n = samples.len();
    let expected = (samples[(n - 1) / 2] + samples[n / 2]) / 2.0;
    reported
        .as_ref()
        .and_then(Number::as_f64)
        .is_some_and(|actual| (actual - expected).abs() <= 4.0 * f64::EPSILON * expected.abs())
}

// Cross-check reported aggregates without rescoring answers.
fn consistent(report: &Report, rows: &[Value]) -> bool {
    ARMS.iter().all(|&arm| {
        let attempts: Vec<_> = report
            .rows
            .iter()
            .zip(rows)
            .filter(|(row, _)| row.arm == arm)
            .collect();
        let v11 = report.suite.is_some();
        report
            .summary
            .get(arm)
            .is_some_and(|s| s.matches(&attempts, v11))
            && report.by_task.as_ref().is_none_or(|groups| {
                let Some(group) = groups.get(arm) else {
                    return false;
                };
                let tasks = report.tasks();
                group.len() == tasks.len()
                    && tasks.iter().all(|&task| {
                        let subset: Vec<_> = attempts
                            .iter()
                            .copied()
                            .filter(|(row, _)| row.task == task)
                            .collect();
                        group.get(task).is_some_and(|s| s.matches(&subset, v11))
                    })
            })
    })
}

impl Summary {
    fn matches(&self, group: &[(&Row, &Value)], v11: bool) -> bool {
        let (records, attempts): (Vec<_>, Vec<_>) = group.iter().copied().unzip();
        let medians = &self.medians;
        let mut errors = BTreeMap::new();
        let mut succeeded = 0;
        for row in &records {
            if row.status == "succeeded" {
                succeeded += 1;
            } else {
                *errors
                    .entry(row.error.as_ref().unwrap_or(&row.status).clone())
                    .or_insert(0) += 1;
            }
        }
        let mut metrics = BASE_SCORES
            .into_iter()
            .chain(v11.then_some("source_grounded"));
        self.attempts == attempts.len()
            && self.succeeded == succeeded
            && self.errors == errors
            && self.diagnostics.is_some() == v11
            && self
                .diagnostics
                .as_ref()
                .is_none_or(|d| d.matches(&records))
            && measurement(&medians.max_prompt_fraction, 1.0)
            && measurement(&medians.max_context_fraction, 1.0)
            && same_median(
                &attempts,
                "max_prompt_fraction",
                &medians.max_prompt_fraction,
            )
            && same_median(
                &attempts,
                "max_context_fraction",
                &medians.max_context_fraction,
            )
            && same_median(&attempts, "first_visible_ns", &medians.first_visible_ns)
            && same_median(&attempts, "elapsed_ns", &medians.elapsed_ns)
            && same_median(
                &attempts,
                "decode_tokens_per_second",
                &medians.decode_tokens_per_second,
            )
            && self.scores.len() == BASE_SCORES.len() + usize::from(v11)
            && metrics.all(|metric| {
                let Some(score) = self.scores.get(metric) else {
                    return false;
                };
                score.scored == attempts.iter().filter(|r| r[metric].is_boolean()).count()
                    && score.positive == attempts.iter().filter(|r| r[metric] == true).count()
            })
    }
}

pub(crate) fn normalize(bytes: &[u8]) -> Result<Value, &'static str> {
    const INVALID: &str = "Choose a JSON report produced by benchmarks.qualification.";
    let report: Report = serde_json::from_slice(bytes).map_err(|_| INVALID)?;
    if !report.valid() {
        return Err("Invalid qualification metadata, task schedule or measurements.");
    }
    let normalized = serde_json::to_value(&report).map_err(|_| INVALID)?;
    if !safe_numbers(&normalized) {
        return Err("A qualification value exceeds the supported numeric range.");
    }
    if !consistent(&report, normalized["rows"].as_array().ok_or(INVALID)?) {
        return Err("The qualification summary does not match its task results.");
    }
    Ok(normalized)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fixture() -> Value {
        serde_json::from_slice(include_bytes!("../../fixtures/qualification.json")).unwrap()
    }

    fn baseline_v11() -> Value {
        serde_json::from_slice(include_bytes!("../../fixtures/baseline-v11.json")).unwrap()
    }

    fn import(value: &Value) -> Result<Value, &'static str> {
        normalize(&serde_json::to_vec(value).unwrap())
    }

    #[test]
    fn injected_report_round_trips_including_unscored_and_false() {
        let source = fixture();
        let result = import(&source).unwrap();
        assert_eq!(result, source);
        assert_eq!(result["rows"].as_array().unwrap().len(), 49);
        assert_eq!(import(&result).unwrap(), result);
    }

    #[test]
    fn v11_preserves_diagnostics_without_private_extensions() {
        let expected = baseline_v11();
        let mut source = expected.clone();
        let change = source["rows"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|row| row["task"] == "multistep" && row["arm"] == "full")
            .unwrap();
        assert!(change["source_grounded"].is_boolean());
        let trace = &mut change["diagnostics"];
        assert!(trace["steps"][1]["verified_result"].is_number());
        trace["steps"][1]["arguments"] = json!({"token": "secret"});
        trace["proposals"][0]["raw_text"] = json!("private");
        trace["candidate_checks"][0]["answer_key"] = json!("private");
        trace["reasoning"] = json!("private");
        assert_eq!(import(&source).unwrap(), expected);
        assert_eq!(import(&expected).unwrap(), expected);
    }

    #[test]
    fn v11_rejects_inconsistent_schedules_receipts_and_task_summaries() {
        let source = baseline_v11();
        let task = source["rows"]
            .as_array()
            .unwrap()
            .iter()
            .position(|row| row["task"] == "multistep" && row["arm"] == "full")
            .unwrap();
        let mut forged = source.clone();
        forged["rows"][task]["diagnostics"]["steps"][1]["execution"] = json!(false);
        assert!(import(&forged).is_err());
        let mut leaked = source.clone();
        leaked["rows"][task]["diagnostics"]["steps"][0]["verified_result"] = json!(17);
        assert!(import(&leaked).is_err());
        for (path, invalid) in [
            ("/scheduled", json!(63)),
            ("/suite", json!("heldout")),
            ("/by_task/full/multistep/attempts", json!(0)),
            ("/by_task/full/multistep/tools/verified", json!(0)),
            (
                "/by_task/full/multistep/scores/source_grounded/scored",
                json!(0),
            ),
            ("/summary/full/reviewable_turns", json!(0)),
            (
                "/summary/full/sampled_resources/max_device_used_mib",
                json!(0),
            ),
            ("/summary/full/failure_categories", json!({"turn_failed":1})),
        ] {
            let mut bad = source.clone();
            *bad.pointer_mut(path).unwrap() = invalid;
            assert!(import(&bad).is_err(), "{path}");
        }
    }

    #[test]
    fn medians_ignore_failures_and_missing_measurements_but_include_zero() {
        let rows = [
            json!({"status":"succeeded","rate":0.0}),
            json!({"status":"failed","rate":888.0}),
            json!({"status":"succeeded","rate":null}),
            json!({"status":"succeeded","rate":0.6}),
        ];
        let attempts: Vec<_> = rows.iter().collect();
        assert!(same_median(&attempts, "rate", &Number::from_f64(0.1 + 0.2)));
        assert!(!same_median(&attempts, "rate", &Number::from_f64(0.6)));
        assert!(!same_median(&attempts, "rate", &None));
        assert!(same_median(&attempts[1..3], "rate", &None));
        assert!(!same_median(&attempts[1..3], "rate", &Some(0.into())));
    }

    #[test]
    fn ignores_private_fields_including_nested_traces() {
        let expected = fixture();
        let mut source = expected.clone();
        source["credential"] = json!("omitted");
        source["checks"]["model"]["api_key"] = json!("omitted");
        source["rows"][0]["prompt"] = json!("omitted");
        source["rows"][0]["rounds"][0]["thinking"] = json!("omitted");
        source["interruption"][0]["idle"]["tool_arguments"] = json!({"token": "omitted"});
        assert_eq!(import(&source).unwrap(), expected);
    }

    #[test]
    fn early_failure_without_observations_is_readable() {
        let mut source = fixture();
        clear_observations(&mut source);
        assert_eq!(import(&source).unwrap(), source);
    }

    #[test]
    fn heldout_interruption_has_nine_tasks_per_arm_and_trial() {
        // Exercise the held-out shape without bundling its responses or labels.
        let mut source = baseline_v11();
        clear_observations(&mut source);
        source["suite"] = json!("heldout");
        source["repeats"] = json!(5);
        source["scheduled"] = json!(315);
        source["prompts_sha256"] = json!("a".repeat(64));
        source["error"] = json!("digest_mismatch");
        source["pending"] = json!({"arm":"full", "repeat":1, "task":"constraint"});
        for arm in ARMS {
            let summary = &mut source["summary"][arm];
            summary["tools"] = json!({"proposed":0, "executed":0, "execution_failed":0, "verified":0, "invalid":0});
            summary["reviewable_turns"] = json!(0);
            summary["failure_categories"] = json!({});
            summary["sampled_resources"] =
                json!({"max_device_used_mib":null, "min_available_ram_bytes":null});
            let by_task: BTreeMap<_, _> = HELDOUT.iter().map(|task| (*task, &*summary)).collect();
            source["by_task"][arm] = json!(by_task);
        }
        assert_eq!(import(&source).unwrap(), source);
        source["pending"]["task"] = json!("conversation");
        assert!(import(&source).is_err());
    }

    fn clear_observations(source: &mut Value) {
        source["complete"] = json!(false);
        source["checks"] = json!({});
        source["error"] = json!("windows_required");
        source["rows"] = json!([]);
        source["interruption"] = json!([]);
        for summary in source["summary"].as_object_mut().unwrap().values_mut() {
            summary["attempts"] = json!(0);
            summary["succeeded"] = json!(0);
            summary["errors"] = json!({});
            for score in summary["scores"].as_object_mut().unwrap().values_mut() {
                *score = json!({"true": 0, "scored": 0});
            }
            for median in summary["medians"].as_object_mut().unwrap().values_mut() {
                *median = Value::Null;
            }
        }
    }

    #[test]
    fn rejects_invalid_measurements_schedules_and_counts() {
        let source = fixture();
        for (path, invalid) in [
            ("/scope", json!("other")),
            ("/seed", json!(JS_SAFE_INTEGER + 1)),
            ("/rows/0/rounds/0/duration_ns", json!(JS_SAFE_INTEGER + 1)),
            ("/utc", json!("2025-14-83T82:99:99Z")),
            ("/rows/0/repeat", json!(8)),
            ("/rows/0/elapsed_ns", json!(-1)),
            ("/rows/0/max_context_fraction", json!(1.2)),
            ("/rows/0/before/gpu/utilization_pct", json!(101)),
            ("/rows/0/verified_calls", json!([{"token": "secret"}])),
            ("/rows/0/review_text", json!("<think>hidden</think>")),
            ("/rows/0/review_text", json!("<  AnALYsis>hidden")),
            ("/rows/1", source["rows"][0].clone()),
            ("/summary/bare/scores/answer_correct/scored", json!(50)),
            ("/summary/full/medians/elapsed_ns", json!(0)),
            ("/summary/full/medians/max_context_fraction", Value::Null),
        ] {
            let mut bad = source.clone();
            *bad.pointer_mut(path).unwrap() = invalid;
            assert!(import(&bad).is_err(), "{path}");
        }
    }
}
